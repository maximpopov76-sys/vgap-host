"""FastAPI backend for the local VGA Planets host workspace.

The web layer stays thin: game mechanics live in ``vgap_host``.  This module
exposes the workspace settings, host controls, client linking, universe
creation and map generation used by the Svelte frontend.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

# Make the repository root importable when uvicorn is started from anywhere.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vgap_host import __version__ as VGAP_VERSION
from vgap_host import backup as backup_mod
from vgap_host import formats as F
from vgap_host import linking
from vgap_host import mapgen
from vgap_host import master_settings as master_settings_mod
from vgap_host import shiplists as shiplists_mod
from vgap_host import turnlog
from vgap_host import workspace as workspace_mod
from vgap_host.logging_utils import get_logger
from vgap_host.master import create_universe
from vgap_host.phost import PhostEngine, PhostError
from bots.arena.score import RACE_COUNT, scores_from_turn, total_score
from bots.tools.vpadb import VpaDB
from vgap_bot import batch as bot_batch
from vgap_bot.military import MilitarySettings
from vgap_bot.player import PlayerBot
from vgap_bot.trn import find_fizz

WORKSPACE = workspace_mod.load_workspace()
GAMES_ROOT = WORKSPACE.games_root
CLIENTS_ROOT = WORKSPACE.clients_root
SHIPLISTS_ROOT = WORKSPACE.shiplists_root
FRONTEND_DIST = PROJECT_ROOT / "web" / "frontend" / "dist"
LOG_PATH = Path(os.environ.get("VGAP_LOG_FILE", PROJECT_ROOT / "host_vgap.log")).resolve()

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CLIENT_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MAX_TRN_SIZE = 2 * 1024 * 1024  # 2 MiB is far above any real TRN

# Viewer: where the orchestrator leaves its analysis artifacts.
ARENA_MATCHES_ROOT = PROJECT_ROOT / "arena" / "matches"
#: Launcher that copies an archive to the RAM disk and opens VPA in a terminal.
ARENA_VPA_LAUNCHER = PROJECT_ROOT / "scripts" / "open_arena_vpa.sh"
BOT_LOGS_ROOT = PROJECT_ROOT / "bot-logs"
BOTS_RESEARCH_ROOT = PROJECT_ROOT / "bots" / "research"
BOTS_OUTCOMES_ROOT = PROJECT_ROOT / "bots" / "rules" / "outcomes"
ORCH_FIXES_FILE = PROJECT_ROOT / "fixes_to_bot_orch.md"
VIEWER_LOG_LIMIT = 512 * 1024
VIEWER_LOG_SUFFIXES = {".md", ".jsonl", ".json", ".txt", ".log", ".csv"}


def _viewer_default_root() -> Path:
    """Starting archive for the Viewer tab.

    ``VGAP_VIEWER_ROOT`` wins (tests and custom archives).  Otherwise the
    arena match archive is preferred because it keeps a ``REPORT.md`` next to
    every ``VPA*.DB``; the client archive is the fallback.
    """
    override = os.environ.get("VGAP_VIEWER_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    if ARENA_MATCHES_ROOT.is_dir():
        return ARENA_MATCHES_ROOT.resolve()
    return CLIENTS_ROOT.resolve()


logger = get_logger(LOG_PATH)

app = FastAPI(title="VGA Planets Host", version="0.1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class CreateGameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    seed: int = 1
    races: int = Field(11, ge=1, le=11)
    planets_per_race: int = Field(5, ge=1, le=500)
    force: bool = False


class RunRequest(BaseModel):
    turns: int = Field(1, ge=1, le=100)
    confirm_missing: bool = False
    # Optional bot integration: races 1..11 played by vgap_bot before every
    # PHost turn.  combined_universe is the debug mode: after the turn every
    # RST is copied into the human client and VPA /B merges all races.
    bot_races: list[int] | None = None
    combined_universe: bool = False


class WorkspaceRequest(BaseModel):
    games_root: str | None = None
    clients_root: str | None = None
    maps_root: str | None = None
    vpa_bin: str | None = None
    vpa_dir: str | None = None
    shiplists_root: str | None = None


class RestoreRequest(BaseModel):
    backup: str


class LinkRequest(BaseModel):
    path: str
    game: str
    race: int | None = Field(None, ge=1, le=11)


class PathRequest(BaseModel):
    path: str


class LaunchRequest(BaseModel):
    path: str
    dry_run: bool = False
    env: dict[str, str] | None = None
    vpa_scale: int | str | None = None
    vpa_fullscreen: bool = False
    vpa_graph_backend: str | None = None
    vpa_graph_plugin_dir: str | None = None
    vpa_graph_debug: bool = False
    vpa_graph_dump: str | None = None


class ViewerLaunchRequest(BaseModel):
    path: str
    race: int = Field(..., ge=1, le=11)
    dry_run: bool = False


class DeployClientRequest(BaseModel):
    game: str = Field(..., min_length=1, max_length=64)
    race: int
    name: str | None = None
    force: bool = False
    run: bool = True


class MasterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    parent: str | None = None
    seed: int = 1
    races: int = Field(11, ge=1, le=11)
    planets_per_race: int = Field(5, ge=1, le=500)
    force: bool = False
    homes: list[int] | None = None
    map: str | None = None
    shiplist: str | None = None


class MasterSettings(BaseModel):
    seed: int
    races: int
    planets_per_race: int
    homes: list[int]


class MapPreviewRequest(BaseModel):
    universe_type: int = 1
    ring_size: int = 800
    players: int = 11
    seed: int = 1
    adjust_checksum: bool = True
    mix_numbers: bool = False
    advanced: dict[str, float | int | bool | str] = Field(default_factory=dict)


class MapGenerateRequest(MapPreviewRequest):
    name: str | None = Field(None, max_length=64)
    parent: str | None = None
    force: bool = False


class ApplyMapRequest(BaseModel):
    map: str = Field(..., min_length=1, max_length=64)
    parent: str | None = None
    game: str = Field(..., min_length=1, max_length=64)
    confirm: bool = False
    universe_type: int | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _validate_name(name: str) -> str:
    if not NAME_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail="Имя: только латиница, цифры, '-' и '_' (1..64 символов).",
        )
    return name


def _game_path(name: str) -> Path:
    _validate_name(name)
    path = (GAMES_ROOT / name).resolve()
    if GAMES_ROOT not in path.parents:
        raise HTTPException(status_code=400, detail="Некорректный путь игры.")
    if not path.is_dir():
        raise HTTPException(status_code=404, detail=f"Игра '{name}' не найдена.")
    return path


def _validate_client_name(name: str) -> str:
    if not CLIENT_NAME_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail="Имя клиентского каталога: только латиница, цифры, '-' и '_' (1..128).",
        )
    return name


def _validate_race(race: int) -> int:
    if not 1 <= race <= F.MAX_RACE_NUMBER:
        raise HTTPException(status_code=400, detail="Раса должна быть в диапазоне 1..11.")
    return race


def _turn(game: Path) -> int:
    path = game / F.FN_NEXTTURN_HST
    return F.read_turn_number(path) if path.exists() else 0


def _map_points(game: Path) -> list[list[int]]:
    path = game / F.FN_XYPLAN_DAT
    if not path.exists():
        return []
    try:
        coords = F.read_xyplan(path)
    except (OSError, ValueError):
        return []
    result: list[list[int]] = []
    for x, y, _owner in coords:
        if x > 6000 or y > 6000:  # hidden placeholder slot
            continue
        result.append([mapgen.wrap_coord(x), mapgen.wrap_coord(y)])
    return result


def _summary(game: Path) -> dict[str, Any]:
    players = []
    for race in range(1, F.MAX_RACE_NUMBER + 1):
        rst = linking.find_file(game, f"player{race}.rst")
        trn = linking.find_file(game, f"player{race}.trn")
        if rst or trn:
            players.append(
                {
                    "race": race,
                    "has_rst": bool(rst),
                    "has_trn": bool(trn),
                    "rst_size": rst.stat().st_size if rst else 0,
                    "trn_size": trn.stat().st_size if trn else 0,
                }
            )
    marker = linking.ensure_game_marker(game)
    shiplist = marker.get("shiplist")
    nextturn = game / F.FN_NEXTTURN_HST
    return {
        "name": game.name,
        "game_id": marker["game_id"],
        "shiplist": shiplist if isinstance(shiplist, dict) else None,
        "turn": _turn(game),
        "players": players,
        "map_points": _map_points(game),
        "backups": backup_mod.backup_entries(game),
        "updated": nextturn.stat().st_mtime
        if nextturn.exists()
        else game.stat().st_mtime,
    }


def _files(game: Path) -> list[dict[str, Any]]:
    names = [
        F.FN_PDATA_HST,
        F.FN_BDATA_HST,
        F.FN_SHIP_HST,
        F.FN_MINES_HST,
        F.FN_GEN_HST,
        "grey.hst",
        "shipxy.hst",
        "xyplan.hst",
        F.FN_LASTTURN_HST,
        F.FN_NEXTTURN_HST,
        linking.GAME_MARKER,
        "host.log",
    ]
    result = []
    for name in names:
        path = game / name
        result.append(
            {
                "name": name,
                "exists": path.exists(),
                "size": path.stat().st_size if path.exists() else 0,
            }
        )
    return result


def _log_tail(game: Path, lines: int = 60) -> str:
    path = game / "host.log"
    if not path.exists():
        return ""
    try:
        text = path.read_text(encoding="cp1251", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _archive_trns(game: Path, turn: int) -> list[str]:
    """Move consumed TRN files out of the game root."""
    archive = game / "trn"
    moved: list[str] = []
    for path in sorted(game.iterdir()):
        if not path.is_file() or not re.fullmatch(r"player\d+\.trn", path.name, re.I):
            continue
        archive.mkdir(exist_ok=True)
        target = archive / f"{path.stem.lower()}-turn{turn}.trn"
        counter = 1
        while target.exists():
            target = archive / f"{path.stem.lower()}-turn{turn}-{counter}.trn"
            counter += 1
        path.replace(target)
        moved.append(target.name)
    return moved


def _align_game_trns(game: Path) -> int:
    """Unify TRN footer tokens in *game* so PHost moves ships this turn.

    The bot writes a zero token while a human VPA client writes its own;
    with differing tokens PHost silently skips the movement phase of every
    race.  Runs at both assembly points (bot batch and plain client run),
    right before the host starts, and never blocks the turn: problems are
    logged at warning level and the host run goes ahead as before.
    """
    try:
        return bot_batch.align_game_trn_tokens(
            game, log=lambda message: logger.info("web: %s", message)
        )
    except (OSError, ValueError) as exc:
        logger.warning(
            "web: could not align TRN footer tokens in %s: %s", game, exc
        )
        return 0


def _detail(game: Path) -> dict[str, Any]:
    summary = _summary(game)
    summary.update(
        {
            "files": _files(game),
            "log_tail": _log_tail(game),
            "engine": "PHost 4.1h (Linux x64)",
        }
    )
    return summary


def _workspace_payload() -> dict[str, Any]:
    return {
        "games_root": str(WORKSPACE.games_root),
        "clients_root": str(WORKSPACE.clients_root),
        "maps_root": str(WORKSPACE.maps_root) if WORKSPACE.maps_root else None,
        "vpa_bin": str(WORKSPACE.vpa_bin) if WORKSPACE.vpa_bin else None,
        "vpa_dir": str(WORKSPACE.vpa_dir) if WORKSPACE.vpa_dir else None,
        "shiplists_root": (
            str(WORKSPACE.shiplists_root) if WORKSPACE.shiplists_root else None
        ),
    }


def _shiplists_root() -> Path:
    """Configured ship-list library, falling back to the module default."""
    if SHIPLISTS_ROOT is not None:
        return Path(SHIPLISTS_ROOT)
    return shiplists_mod.shiplists_root()


def _shiplist_payload(info: shiplists_mod.ShipListInfo) -> dict[str, Any]:
    return {
        "id": info.id,
        "name": info.name,
        "version": info.version,
        "author": info.author,
        "era": info.era,
        "description": info.description,
        "source": info.source,
        "combat": info.combat,
        "valid": info.valid,
        "errors": info.errors,
        "warnings": info.warnings,
        "files": info.files,
    }


def _client_path(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    if path != CLIENTS_ROOT and CLIENTS_ROOT not in path.parents:
        raise HTTPException(
            status_code=400,
            detail=f"Клиентский каталог должен лежать внутри {CLIENTS_ROOT}.",
        )
    if not path.is_dir():
        raise HTTPException(status_code=404, detail=f"Каталог не найден: {path}")
    return path


# ---------------------------------------------------------------------------
# Turn-chain log and automatic TRN hand-off
# ---------------------------------------------------------------------------
_CLIENT_WATCHERS: dict[str, threading.Event] = {}
_AUTO_LOCK = threading.Lock()
_AUTO_SEEN: set[tuple[str, str]] = set()


def _find_client_trn(client: Path, race: int | None = None) -> Path | None:
    if race:
        return linking.find_file(client, f"player{race}.trn")
    candidates = sorted(
        (
            entry
            for entry in client.iterdir()
            if entry.is_file()
            and entry.name.lower().startswith("player")
            and entry.suffix.lower() == ".trn"
        ),
        key=lambda entry: entry.name,
    )
    return candidates[0] if candidates else None


def _auto_copy_client_trn(
    client: Path, *, race: int | None = None, label: str = "авто"
) -> dict[str, Any] | None:
    """Copy a fresh client TRN to the linked host game, once per hash."""
    link = linking.read_client_link(client)
    if link is None:
        return None
    if race is None:
        race = link.get("race")
    if not race:
        return None
    race = int(race)
    host_dir = link.get("host_dir")
    if not host_dir or not Path(host_dir).is_dir():
        return None
    game = Path(host_dir)
    trn = _find_client_trn(client, race)
    if trn is None:
        return None
    digest = linking.sha256_file(trn)
    if link.get("auto_trn_sha256") == digest:
        return None
    try:
        fresh = linking.trn_is_fresh(trn, game)
    except (OSError, ValueError) as exc:
        logger.warning("web: cannot check TRN freshness for %s: %s", trn, exc)
        return None
    if not fresh:
        return None
    key = (str(client), digest)
    with _AUTO_LOCK:
        if key in _AUTO_SEEN:
            return None
        _AUTO_SEEN.add(key)
        try:
            result = linking.install_client_trn(client, race=race)
        except (linking.TrnInstallError, OSError) as exc:
            logger.warning("web: auto-copy TRN failed for %s: %s", client, exc)
            return None
    linking.mark_client_trn_copied(client, digest)
    logger.info(
        "web: auto-copied TRN %s -> %s (%d bytes)",
        result["source"],
        result["target"],
        result["size"],
    )
    turnlog.log_trn(
        result["target"],
        f"{label}: TRN скопирован на хост",
        spec_dir=game,
        race=race,
        logger=logger,
    )
    archived_rst = linking.archive_client_rst(client, race)
    if archived_rst is not None:
        logger.info("web: archived client RST %s -> %s", client, archived_rst)
    return result


def _start_trn_watcher(client: Path, race: int | None, initial: str | None) -> None:
    """Watch for the TRN VPA writes when the interactive client exits."""
    key = str(client)
    old = _CLIENT_WATCHERS.pop(key, None)
    if old is not None:
        old.set()
    stop = threading.Event()
    _CLIENT_WATCHERS[key] = stop
    initial_hash = initial

    def run() -> None:
        last = initial_hash
        deadline = time.monotonic() + 6 * 3600
        try:
            while not stop.wait(2.0):
                try:
                    if time.monotonic() > deadline:
                        break
                    trn = _find_client_trn(client, race)
                    if trn is None:
                        continue
                    try:
                        digest = linking.sha256_file(trn)
                    except OSError:
                        continue
                    if digest == last:
                        continue
                    # Let VPA finish flushing the file, then confirm the hash.
                    time.sleep(0.4)
                    try:
                        if linking.sha256_file(trn) != digest:
                            continue
                    except OSError:
                        continue
                    result = _auto_copy_client_trn(
                        client, race=race, label="клиент завершён"
                    )
                    # Only remember the hash once the copy ran without
                    # raising; a broken TRN must be retried, not skipped.
                    last = digest
                    if result is not None:
                        turnlog.log_client_state(
                            client, logger, label="клиент завершён"
                        )
                except Exception as exc:  # noqa: BLE001 - the watcher must survive
                    logger.warning(
                        "web: trn watcher error for %s: %s", client, exc
                    )
                    continue
        finally:
            _CLIENT_WATCHERS.pop(key, None)

    threading.Thread(target=run, daemon=True, name=f"trn-watch-{client.name}").start()


def _parent_path(value: str | None) -> Path:
    path = Path(value).expanduser().resolve() if value else GAMES_ROOT
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"Это не каталог: {path}")
    return path


# ---------------------------------------------------------------------------
# API — health and workspace
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "version": VGAP_VERSION,
        "games_root": str(GAMES_ROOT),
        "clients_root": str(CLIENTS_ROOT),
        "frontend_built": FRONTEND_DIST.exists(),
    }


@app.get("/api/workspace")
def get_workspace() -> dict[str, Any]:
    return _workspace_payload()


@app.put("/api/workspace")
def put_workspace(req: WorkspaceRequest) -> dict[str, Any]:
    global WORKSPACE, GAMES_ROOT, CLIENTS_ROOT, SHIPLISTS_ROOT
    try:
        WORKSPACE = workspace_mod.update_workspace(
            games_root=req.games_root or None,
            clients_root=req.clients_root or None,
            maps_root=req.maps_root or None,
            vpa_bin=req.vpa_bin or None,
            vpa_dir=req.vpa_dir or None,
            shiplists_root=req.shiplists_root or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    GAMES_ROOT = WORKSPACE.games_root
    CLIENTS_ROOT = WORKSPACE.clients_root
    SHIPLISTS_ROOT = WORKSPACE.shiplists_root
    return _workspace_payload()


@app.get("/api/shiplists")
def list_shiplists() -> dict[str, Any]:
    """Ship-list library: the root and one entry per package.

    A missing library directory is not an error: it simply yields an empty
    list, so a fresh workspace can be inspected before any package is imported.
    """
    root = _shiplists_root()
    return {
        "root": str(root),
        "shiplists": [
            _shiplist_payload(info) for info in shiplists_mod.list_shiplists(root)
        ],
    }


# ---------------------------------------------------------------------------
# API — host games
# ---------------------------------------------------------------------------
@app.get("/api/games")
def list_games() -> list[dict[str, Any]]:
    GAMES_ROOT.mkdir(parents=True, exist_ok=True)
    games = []
    for entry in sorted(GAMES_ROOT.iterdir()):
        if not entry.is_dir():
            continue
        if backup_mod.BACKUP_RE.match(entry.name):
            continue
        if not (entry / F.FN_PDATA_HST).exists():
            continue
        games.append(_summary(entry))
    return sorted(games, key=lambda item: item["name"].lower())


@app.post("/api/games", status_code=201)
def create_game(req: CreateGameRequest) -> dict[str, Any]:
    _validate_name(req.name)
    target = GAMES_ROOT / req.name
    if target.exists() and any(target.iterdir()) and not req.force:
        raise HTTPException(
            status_code=409,
            detail=f"Игра '{req.name}' уже существует. Укажите force=true для перезаписи.",
        )
    try:
        create_universe(
            target,
            seed=req.seed,
            races=req.races,
            planets_per_race=req.planets_per_race,
            force=req.force,
        )
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info(
        "web: created game %s (seed=%d, races=%d)", req.name, req.seed, req.races
    )
    return _detail(target)


@app.get("/api/games/{name}")
def get_game(name: str) -> dict[str, Any]:
    return _detail(_game_path(name))


@app.get("/api/games/{name}/clients")
def game_clients(name: str) -> dict[str, Any]:
    """Per-race launch state for the colour-coded Host buttons."""
    game = _game_path(name)
    return linking.game_client_races(game, CLIENTS_ROOT)


@app.delete("/api/games/{name}")
def delete_game(name: str, confirm: bool = Query(False)) -> dict[str, Any]:
    game = _game_path(name)
    if not confirm:
        raise HTTPException(status_code=400, detail="Удаление требует confirm=true.")
    prefix = game.name.lower() + ".bak"
    siblings = [
        entry
        for entry in game.parent.iterdir()
        if entry != game and entry.name.lower().startswith(prefix)
    ]
    shutil.rmtree(game)
    for sibling in siblings:
        if sibling.is_dir():
            shutil.rmtree(sibling, ignore_errors=True)
        else:
            try:
                sibling.unlink()
            except OSError:
                pass
    logger.info("web: deleted game %s (BAK: %d)", name, len(siblings))
    return {"ok": True, "deleted": name}


@app.post("/api/games/{name}/prepare")
def prepare_turn(name: str) -> dict[str, Any]:
    game = _game_path(name)
    return linking.prepare_turn(game, CLIENTS_ROOT)


def _validate_bot_races(bot_races: list[int] | None) -> list[int]:
    """Deduplicate and range-check the races the bot should play."""
    if not bot_races:
        return []
    races = sorted({int(race) for race in bot_races})
    bad = [race for race in races if not 1 <= race <= 11]
    if bad:
        raise HTTPException(
            status_code=400,
            detail=f"Некорректные расы бота: {bad} (допустимо 1..11).",
        )
    return races


def _client_for_race(game: Path, race: int) -> Path | None:
    """Linked client directory for one race, if any."""
    for client_dir, link in linking.find_clients_for_game(game, CLIENTS_ROOT):
        try:
            linked_race = int(link.get("race"))
        except (TypeError, ValueError):
            continue
        if linked_race == race:
            return client_dir
    return None


def _play_bot_races(game: Path, races: list[int]) -> dict[str, Any]:
    """Let ``vgap_bot`` write a TRN for every selected race.

    A failure is reported per race instead of aborting the whole turn, so the
    API response always says which race failed and why.
    """
    played: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    if not races:
        return {"races": [], "played": played, "errors": errors}
    settings = MilitarySettings()
    # Keep the per-command explanations with the game, not in the repository
    # root: a test or a throwaway game then cleans up after itself.
    decisions_dir = game / "bot-logs"
    for race in races:
        rst = linking.find_file(game, f"player{race}.rst")
        if rst is None:
            errors.append(
                {"race": race, "error": f"player{race}.rst отсутствует в {game}"}
            )
            continue
        client_dir = _client_for_race(game, race)
        fizz = find_fizz(client_dir) if client_dir is not None else None
        if fizz is None:
            fizz = find_fizz(game)
        trn = game / f"player{race}.trn"
        try:
            turn = PlayerBot(
                military_settings=settings,
                decisions_dir=decisions_dir,
            ).play_file(rst, trn, fizz_path=fizz)
        except Exception as exc:  # noqa: BLE001 - report, never fail silently
            logger.warning("web: bot race %d failed: %s", race, exc)
            errors.append(
                {"race": race, "error": f"{type(exc).__name__}: {exc}"}
            )
            continue
        played.append(
            {
                "race": race,
                "commands": len(turn.commands),
                "trn": str(trn),
            }
        )
        logger.info(
            "web: bot race %d wrote %s (%d commands)",
            race,
            trn,
            len(turn.commands),
        )
    return {"races": races, "played": played, "errors": errors}


def _pick_human_client(
    candidates: list[tuple[Path, dict[str, Any]]], bot_races: list[int]
) -> tuple[Path, dict[str, Any]] | None:
    """Pick the client directory of the human race.

    The human race is a linked race the bot does not play.  Exactly one such
    race wins; when there are several (or none) the fallback is race 1, or the
    smallest linked race when race 1 has no client.
    """
    linked: list[tuple[int, Path, dict[str, Any]]] = []
    for client_dir, link in candidates:
        try:
            race = int(link.get("race"))
        except (TypeError, ValueError):
            continue
        linked.append((race, client_dir, link))
    if not linked:
        return None
    bots = set(bot_races or [])
    humans = [item for item in linked if item[0] not in bots]
    if len(humans) == 1:
        _race, client_dir, link = humans[0]
        return client_dir, link
    linked.sort(key=lambda item: item[0])
    for _race, client_dir, link in linked:
        if _race == 1:
            return client_dir, link
    _race, client_dir, link = linked[0]
    return client_dir, link


def _human_universe_client(
    game: Path, bot_races: list[int]
) -> tuple[Path, dict[str, Any]] | None:
    return _pick_human_client(
        linking.find_clients_for_game(game, CLIENTS_ROOT), bot_races
    )


def _refresh_client_universe(
    game: Path, turn: int, bot_races: list[int]
) -> dict[str, Any]:
    """Debug mode: merge every race into the human client's VPA database.

    All fresh RSTs are copied into the human client directory (the client of a
    linked race the bot does not play, see ``_pick_human_client``), then VPA
    unpacks races 2..11 first and race 1 last so ``VPA1.DB`` holds every race.
    The generated TRNs are snapshotted and each ``VPA<n>.DB`` is checked to
    hold *turn*, including the merged PLAN/SHIP/BASE owners.
    """
    vpa_bin = WORKSPACE.vpa_bin
    vpa_dir = WORKSPACE.vpa_dir or (Path(vpa_bin).parent if vpa_bin else None)
    if vpa_bin is None or vpa_dir is None:
        return {
            "ok": False,
            "client": None,
            "races": [],
            "counters": {},
            "errors": ["VPA не настроен: укажите VPA в Settings."],
        }
    pair = _human_universe_client(game, bot_races)
    if pair is None:
        return {
            "ok": False,
            "client": None,
            "races": [],
            "counters": {},
            "errors": [f"Нет клиентского каталога, связанного с игрой {game.name}."],
        }
    client_dir, _link = pair
    # Debug mode: every fresh RST goes to the human client, not just its own.
    synced = bot_batch.sync_rst_to_client(game, client_dir)
    counters = {"vpa_ok": 0, "vpa_fail": 0}
    errors = bot_batch.refresh_client_db(
        client_dir,
        vpa_dir,
        client_dir / bot_batch.SNAPSHOT_DIR,
        turn,
        lambda message: logger.info("web: VPA %s", message),
        counters,
        races=None,
        continue_on_error=True,
        vpa_bin=vpa_bin,
    )
    return {
        "ok": not errors,
        "client": str(client_dir),
        "races": synced,
        "counters": counters,
        "errors": errors,
    }


def _ships_before(game: Path, report: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    """Snapshot the ships each participant has before the host runs."""
    before_ships: dict[int, list[dict[str, Any]]] = {}
    for item in report["races"]:
        race = item.get("race")
        if not race:
            continue
        rst = linking.find_file(game, f"player{race}.rst")
        if rst is not None:
            try:
                before_ships[int(race)] = turnlog.read_rst_ships(rst)
            except (OSError, ValueError, struct.error):
                pass
    return before_ships


def _sync_clients_from_host(game: Path) -> list[dict[str, Any]]:
    """Distribute the new RSTs; one broken client must not fail the turn."""
    synced: list[dict[str, Any]] = []
    for client_dir, link in linking.find_clients_for_game(game, CLIENTS_ROOT):
        race = link.get("race")
        try:
            result = linking.sync_client_from_host(
                client_dir, game, race=race, force=True
            )
        except (ValueError, FileNotFoundError, OSError) as exc:
            logger.warning("web: RST sync failed for %s: %s", client_dir, exc)
            synced.append(
                {
                    "client": str(client_dir),
                    "race": race,
                    "ok": False,
                    "error": str(exc),
                }
            )
            continue
        synced.append(
            {
                "client": str(client_dir),
                "race": result.get("race"),
                "turn": result.get("turn"),
                "updated": result.get("updated"),
                "copied": result.get("copied", []),
                "ok": True,
            }
        )
        turnlog.log_client_state(client_dir, logger, label="новый RST у клиента")
    return synced


def _run_batch_turns(game: Path, req: RunRequest) -> Any:
    """Bot -> PHost -> RST sync -> (optional) VPA, repeated ``turns`` times."""
    bot_races = _validate_bot_races(req.bot_races)
    engine = PhostEngine(game)
    before_all = engine.current_turn()
    after = before_all
    report: dict[str, Any] | None = None
    archived_all: list[str] = []
    installed_all: list[dict[str, Any]] = []
    synced_all: list[dict[str, Any]] = []
    bot_reports: list[dict[str, Any]] = []
    vpa_reports: list[dict[str, Any]] = []
    turn_results: list[dict[str, Any]] = []

    for index in range(req.turns):
        turn_before = engine.current_turn()
        bot_report = _play_bot_races(game, bot_races)
        bot_reports.append(bot_report)
        if bot_report["errors"]:
            logger.error(
                "web: bot failed for %s; turn not run", bot_report["errors"]
            )
            return JSONResponse(
                status_code=409,
                content={
                    "detail": (
                        "Бот не смог сыграть за некоторые расы; ход не "
                        "прокручен."
                    ),
                    "bot": bot_report,
                    "report": report,
                    "before": before_all,
                    "after": after,
                },
            )

        report = linking.prepare_turn(game, CLIENTS_ROOT)
        blocking = [
            item
            for item in report["races"]
            if item["status"] in ("stale", "invalid")
            or (item["status"] == "missing" and item.get("client"))
        ]
        # After the first turn the non-bot races have no new TRN by design:
        # only the bot submits orders on later turns.
        if blocking and not req.confirm_missing and index == 0:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": (
                        "Есть расы без свежего TRN. Подтвердите ход или "
                        "обновите файлы клиентов."
                    ),
                    "report": report,
                    "bot": bot_report,
                },
            )

        installed_all.extend(linking.apply_prepared_trns(game, report))
        _align_game_trns(game)
        before_ships = _ships_before(game, report)
        try:
            result = engine.run_turn()
        except PhostError as exc:
            logger.error("web: run failed for %s: %s", game.name, exc)
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        after = engine.current_turn()
        turnlog.log_host_run(
            game,
            [
                int(item["race"])
                for item in report["races"]
                if item.get("race")
            ],
            before_ships,
            before_turn=turn_before,
            after_turn=after,
            logger=logger,
        )
        turnlog.log_registrations(game, logger)
        archived_all.extend(_archive_trns(game, turn_before))
        linking.mark_trns_applied(report, CLIENTS_ROOT, game, report["turn"])
        synced_all.extend(_sync_clients_from_host(game))
        if req.combined_universe:
            # Debug mode only: copy every fresh RST into the human client and
            # let VPA merge all races (race 1 last).  In normal mode the bots
            # just play their races and every client receives its own RST.
            vpa_reports.append(_refresh_client_universe(game, after, bot_races))
        turn_results.append(
            {
                "turn": result.turn,
                "duration": round(result.duration, 3),
                "log_tail": result.log_tail,
            }
        )

    vpa_errors = [
        error for item in vpa_reports for error in item.get("errors", [])
    ]
    logger.info(
        "web: bot batch %d turn(s) for %s: %d -> %d (%d RST synced, "
        "%d VPA error(s))",
        req.turns,
        game.name,
        before_all,
        after,
        sum(1 for item in synced_all if item["ok"]),
        len(vpa_errors),
    )
    return {
        "ok": not vpa_errors,
        "before": before_all,
        "after": after,
        "archived": archived_all,
        "installed": installed_all,
        "synced": synced_all,
        "report": report,
        "turns": turn_results,
        "bot": bot_reports,
        "vpa": vpa_reports,
        "game": _detail(game),
    }


@app.post("/api/games/{name}/run")
def run_turns(name: str, req: RunRequest) -> Any:
    game = _game_path(name)
    # VPA is only needed for the debug "combined universe" mode; bots in the
    # normal mode never unpack RSTs.
    if req.combined_universe and WORKSPACE.vpa_bin is None:
        raise HTTPException(status_code=400, detail="Укажите VPA в Settings.")
    if req.bot_races or req.combined_universe:
        return _run_batch_turns(game, req)
    report = linking.prepare_turn(game, CLIENTS_ROOT)
    # Missing TRNs only block a race that actually has a linked client;
    # stale or broken TRNs always block.
    blocking = [
        item
        for item in report["races"]
        if item["status"] in ("stale", "invalid")
        or (item["status"] == "missing" and item.get("client"))
    ]
    if blocking and not req.confirm_missing:
        return JSONResponse(
            status_code=409,
            content={
                "detail": (
                    "Есть расы без свежего TRN. Подтвердите ход или обновите "
                    "файлы клиентов."
                ),
                "report": report,
            },
        )

    installed = linking.apply_prepared_trns(game, report)
    _align_game_trns(game)
    engine = PhostEngine(game)
    before = engine.current_turn()
    # Snapshot the ships each participant has before the host runs, so the
    # chain log can report exactly which ships the berths produced.
    before_ships = _ships_before(game, report)
    try:
        results = engine.run_turns(req.turns, logger=logger)
    except PhostError as exc:
        logger.error("web: run failed for %s: %s", name, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    after = engine.current_turn()
    turnlog.log_host_run(
        game,
        [int(item["race"]) for item in report["races"] if item.get("race")],
        before_ships,
        before_turn=before,
        after_turn=after,
        logger=logger,
    )
    turnlog.log_registrations(game, logger)
    archived = _archive_trns(game, before)
    linking.mark_trns_applied(report, CLIENTS_ROOT, game, report["turn"])
    # Distribute the new RSTs to every linked client directory.  One broken
    # client must not fail the turn that already ran.
    synced = _sync_clients_from_host(game)
    logger.info(
        "web: ran %d turn(s) for %s: %d -> %d (%d TRN archived, %d installed, %d RST synced)",
        req.turns, name, before, after, len(archived), len(installed),
        sum(1 for item in synced if item["ok"]),
    )
    return {
        "ok": True,
        "before": before,
        "after": after,
        "archived": archived,
        "installed": installed,
        "synced": synced,
        "report": report,
        "turns": [
            {
                "turn": item.turn,
                "duration": round(item.duration, 3),
                "log_tail": item.log_tail,
            }
            for item in results
        ],
        "game": _detail(game),
    }


@app.post("/api/games/{name}/backup")
def create_backup(name: str) -> dict[str, Any]:
    game = _game_path(name)
    try:
        result = backup_mod.create_backup(game)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info("web: backup %s -> %s", name, result["name"])
    return result


@app.get("/api/games/{name}/backups")
def list_backups(name: str) -> list[dict[str, Any]]:
    game = _game_path(name)
    result = backup_mod.backup_entries(game)
    for item in result:
        backup_dir = Path(item["path"])
        nextturn = backup_dir / F.FN_NEXTTURN_HST
        item["turn"] = F.read_turn_number(nextturn) if nextturn.exists() else 0
    return result


@app.post("/api/games/{name}/restore")
def restore_backup(name: str, req: RestoreRequest) -> dict[str, Any]:
    game = _game_path(name)
    try:
        result = backup_mod.restore_backup(game, req.backup)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info("web: restored %s from %s", name, req.backup)
    return {"ok": True, **result, "game": _detail(game)}


# ---------------------------------------------------------------------------
# API — client directories
# ---------------------------------------------------------------------------
@app.get("/api/clients")
def list_clients() -> list[dict[str, Any]]:
    CLIENTS_ROOT.mkdir(parents=True, exist_ok=True)
    return linking.list_clients(CLIENTS_ROOT)


@app.post("/api/clients/deploy", status_code=201)
def deploy_client(req: DeployClientRequest) -> Any:
    _validate_race(req.race)
    game = _game_path(req.game)
    if WORKSPACE.vpa_bin is None:
        raise HTTPException(status_code=400, detail="Укажите VPA в Settings.")

    name = (req.name or "").strip() or f"{game.name}-player{req.race}"
    _validate_client_name(name)
    client_dir = (CLIENTS_ROOT / name).resolve()
    if CLIENTS_ROOT not in client_dir.parents:
        raise HTTPException(
            status_code=400, detail="Некорректный путь клиентского каталога."
        )

    try:
        result = linking.deploy_client_directory(
            game,
            client_dir,
            req.race,
            vpa_bin=WORKSPACE.vpa_bin,
            vpa_dir=WORKSPACE.vpa_dir,
            force=req.force,
            run=req.run,
        )
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail=f"VPA не запустился: {exc}"
        ) from exc

    if not result["ready"]:
        return JSONResponse(
            status_code=400,
            content={
                "detail": (
                    f"VPA завершился с кодом {result['vpa']['exit_code']}. "
                    f"Хвост вывода: {result['vpa']['stdout_tail'] or '(пусто)'}"
                ),
                **result,
            },
        )
    logger.info(
        "web: deployed client %s for %s race %d", client_dir, game.name, req.race
    )
    return result


@app.get("/api/clients/detail")
def client_detail(path: str = Query(...)) -> dict[str, Any]:
    return linking.client_status(_client_path(path))


@app.post("/api/clients/install-trn")
def install_client_trn(req: PathRequest) -> dict[str, Any]:
    client = _client_path(req.path)
    try:
        result = linking.install_client_trn(client)
    except linking.TrnInstallError as exc:
        status = {"not_linked": 409, "no_game": 409, "no_trn": 404}.get(
            exc.reason, 400
        )
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    logger.info(
        "web: installed TRN %s -> %s (%d bytes, overwritten=%s)",
        result["source"],
        result["target"],
        result["size"],
        result["overwritten"],
    )
    link = linking.read_client_link(client)
    race = link.get("race") if link else None
    turnlog.log_trn(
        result["target"],
        "TRN установлен вручную",
        spec_dir=Path(result["target"]).parent,
        race=race,
        logger=logger,
    )
    linking.mark_client_trn_copied(client, result["sha256"])
    if race:
        archived_rst = linking.archive_client_rst(client, int(race))
        if archived_rst is not None:
            logger.info("web: archived client RST %s -> %s", client, archived_rst)
    return result


@app.post("/api/clients/link")
def link_client(req: LinkRequest) -> dict[str, Any]:
    client = _client_path(req.path)
    game = _game_path(req.game)
    marker = linking.ensure_game_marker(game)
    try:
        race = req.race or linking.detect_race(client)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    linking.write_client_link(
        client,
        game_id=marker["game_id"],
        host_dir=game,
        race=race,
    )
    logger.info("web: linked client %s to %s race %d", client, game.name, race)
    return linking.client_status(client)


@app.post("/api/clients/unlink")
def unlink_client(req: PathRequest) -> dict[str, Any]:
    client = _client_path(req.path)
    removed = linking.unlink_client(client)
    return {"ok": True, "removed": removed}


@app.delete("/api/clients")
def delete_client(path: str = Query(...), confirm: bool = Query(False)) -> dict[str, Any]:
    client = _client_path(path)
    if not confirm:
        raise HTTPException(status_code=400, detail="Удаление требует confirm=true.")
    if client == CLIENTS_ROOT.resolve():
        raise HTTPException(status_code=400, detail="Нельзя удалить корень клиентов.")
    stop = _CLIENT_WATCHERS.pop(str(client), None)
    if stop is not None:
        stop.set()
    try:
        linking.delete_client_directory(client, CLIENTS_ROOT)
    except (ValueError, FileNotFoundError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info("web: deleted client %s", client)
    return {"ok": True, "deleted": str(client)}


@app.post("/api/clients/autodetect")
def autodetect_client(req: PathRequest) -> dict[str, Any]:
    client = _client_path(req.path)
    try:
        race = linking.detect_race(client)
    except (ValueError, FileNotFoundError) as exc:
        return {"race": None, "candidates": [], "detail": str(exc)}
    candidates = linking.auto_detect_game(client, GAMES_ROOT, race=race)
    return {
        "race": race,
        "candidates": candidates,
        "suggested": candidates[0] if len(candidates) == 1 else None,
    }


@app.post("/api/clients/launch")
def launch_client(req: LaunchRequest) -> dict[str, Any]:
    client = _client_path(req.path)
    try:
        env = linking.normalize_vpa_env(req.env)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    link = linking.read_client_link(client)
    if link is None or not link.get("host_dir"):
        candidates = []
        try:
            race = linking.detect_race(client)
            candidates = linking.auto_detect_game(client, GAMES_ROOT, race=race)
        except (ValueError, FileNotFoundError):
            pass
        return JSONResponse(
            status_code=409,
            content={
                "detail": "Клиент не связан с игрой хоста.",
                "candidates": candidates,
            },
        )
    game = Path(link["host_dir"]).resolve()
    if not game.is_dir():
        return JSONResponse(
            status_code=409,
            content={
                "detail": f"Каталог игры из связи не найден: {game}",
                "candidates": [],
            },
        )
    env_options = {
        "vpa_scale": req.vpa_scale,
        "vpa_fullscreen": req.vpa_fullscreen,
        "vpa_graph_backend": req.vpa_graph_backend,
        "vpa_graph_plugin_dir": req.vpa_graph_plugin_dir,
        "vpa_graph_debug": req.vpa_graph_debug,
        "vpa_graph_dump": req.vpa_graph_dump,
    }
    try:
        sync = linking.sync_client_from_host(client, game, race=link.get("race"))
        turnlog.log_client_state(client, logger, label="перед запуском клиента")
        launch = linking.launch_client(
            client,
            vpa_bin=WORKSPACE.vpa_bin,
            vpa_dir=WORKSPACE.vpa_dir,
            race=link.get("race"),
            dry_run=req.dry_run,
            env_options=env_options,
            env=env,
        )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not req.dry_run:
        _start_trn_watcher(
            client, link.get("race"), launch.get("initial_trn_sha256")
        )
    logger.info("web: launched client %s (dry_run=%s)", client, req.dry_run)
    return {"ok": True, "sync": sync, "launch": launch}


# ---------------------------------------------------------------------------
# API — viewer (VPA databases, round reports, orchestrator logs)
# ---------------------------------------------------------------------------
def _viewer_path(value: str) -> Path:
    """Resolve a read-only viewer path; bad input is a clean 400."""
    try:
        return Path(value).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"Некорректный путь: {value}"
        ) from exc


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _viewer_within(path: Path, root: Path) -> Path:
    if not _within(path, root):
        raise HTTPException(
            status_code=400,
            detail=f"Путь должен находиться внутри {root}.",
        )
    return path


def _count_dbs(directory: Path) -> int:
    """Databases directly in *directory* or in its immediate subdirectories."""
    total = 0
    try:
        for entry in directory.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".db":
                total += 1
            elif entry.is_dir():
                try:
                    total += sum(
                        1
                        for item in entry.iterdir()
                        if item.is_file() and item.suffix.lower() == ".db"
                    )
                except OSError:
                    continue
    except OSError:
        return total
    return total


def _find_report(db: Path, root: Path) -> Path | None:
    """REPORT.md next to the database or in an ancestor up to the archive root."""
    current = db.parent
    while True:
        candidate = current / "REPORT.md"
        if candidate.is_file():
            return candidate
        if current == root or current.parent == current:
            return None
        current = current.parent


_MD_HEADING_RE = re.compile(r"^(#{1,6})\s")
_SCORES_HEADING_RE = re.compile(r"^#{1,6}\s+Scores by race\s*$", re.IGNORECASE)
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")


def _scores_section(text: str) -> list[str] | None:
    """Lines of the ``## Scores by race`` section, or None when absent."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        heading = _MD_HEADING_RE.match(stripped)
        if not heading or not _SCORES_HEADING_RE.match(stripped):
            continue
        level = len(heading.group(1))
        section: list[str] = []
        for candidate in lines[index + 1 :]:
            next_heading = _MD_HEADING_RE.match(candidate.strip())
            if next_heading and len(next_heading.group(1)) <= level:
                break
            section.append(candidate)
        return section
    return None


def _table_cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _table_alignment(cells: list[str]) -> list[str]:
    result = []
    for cell in cells:
        left = cell.startswith(":")
        right = cell.endswith(":")
        result.append(
            "center" if left and right else "right" if right else "left"
        )
    return result


def _format_table(rows: list[list[str]], align: list[str]) -> str:
    """Render rows as a monospace markdown table with aligned ``|``."""
    columns = max((len(row) for row in rows), default=0)
    widths = [0] * columns
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def render(cell: str, index: int) -> str:
        width = widths[index]
        mode = align[index] if index < len(align) else "left"
        if mode == "right":
            return cell.rjust(width)
        if mode == "center":
            return cell.center(width)
        return cell.ljust(width)

    lines: list[str] = []
    for row_index, row in enumerate(rows):
        padded = (row + [""] * columns)[:columns]
        row = " | ".join(render(cell, i) for i, cell in enumerate(padded))
        lines.append(f"| {row} |")
        if row_index == 0:
            lines.append("| " + " | ".join("-" * width for width in widths) + " |")
    return "\n".join(lines)


@app.get("/api/viewer/dirs")
def viewer_dirs(path: str | None = Query(None)) -> dict[str, Any]:
    """One archive level: sub-directories and ``*.db`` files.

    ``path`` defaults to :func:`_viewer_default_root`.  A directory's
    databases are listed both directly and one level down (arena matches keep
    theirs in ``vpa/VPA1.DB``), so a match directory shows its game file even
    though ``REPORT.md`` sits at the match root.  A missing directory is an
    empty tree, not an error.
    """
    root = _viewer_path(path) if path else _viewer_default_root()
    payload: dict[str, Any] = {
        "path": str(root),
        "exists": root.is_dir(),
        "dirs": [],
        "dbs": [],
        "report": False,
    }
    if not root.exists():
        return payload
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"Это не каталог: {root}")
    dirs: list[dict[str, Any]] = []
    dbs: list[dict[str, Any]] = []
    try:
        entries = sorted(root.iterdir(), key=lambda entry: entry.name.lower())
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail=f"Не удалось прочитать каталог: {exc}"
        ) from exc
    for entry in entries:
        try:
            resolved = entry.resolve()
        except OSError:
            continue
        # A symlink must not lead the listing outside the requested archive.
        if not _within(resolved, root):
            continue
        if resolved.is_dir():
            dirs.append(
                {
                    "name": entry.name,
                    "path": str(resolved),
                    "db_count": _count_dbs(resolved),
                    "has_report": (resolved / "REPORT.md").is_file(),
                }
            )
            dbs.extend(_nested_dbs(resolved, root, prefix=entry.name))
        elif resolved.is_file() and resolved.suffix.lower() == ".db":
            dbs.append(_db_entry(resolved, name=entry.name))
    payload["dirs"] = dirs
    payload["dbs"] = dbs
    payload["report"] = (root / "REPORT.md").is_file()
    return payload


def _db_entry(path: Path, *, name: str) -> dict[str, Any]:
    try:
        stat = path.stat()
    except OSError as exc:  # pragma: no cover - race with deletion
        raise HTTPException(
            status_code=400, detail=f"Не удалось прочитать базу: {exc}"
        ) from exc
    return {
        "name": name,
        "path": str(path),
        "directory": str(path.parent),
        "size": stat.st_size,
        "mtime": stat.st_mtime,
    }


def _nested_dbs(directory: Path, root: Path, *, prefix: str) -> list[dict[str, Any]]:
    """Databases directly in *directory*, named ``prefix/<file>``.

    The Viewer lists one archive level at a time: a match directory reports
    its ``vpa/VPA1.DB``, while the archive root reports the databases that sit
    in each game directory.
    """
    found: list[dict[str, Any]] = []
    try:
        files = sorted(
            (
                item
                for item in directory.iterdir()
                if item.is_file() and item.suffix.lower() == ".db"
            ),
            key=lambda item: item.name.lower(),
        )
    except OSError:
        return found
    for item in files:
        try:
            item_resolved = item.resolve()
        except OSError:
            continue
        if not _within(item_resolved, root):
            continue
        found.append(
            _db_entry(item_resolved, name=f"{prefix}/{item.name}")
        )
    return found


#: Default depth of the Tests tab scan (the root itself is depth 0).
DB_SCAN_DEPTH = 4

#: ``VPA<N>.DB`` -- the race is the number in the name.
_VPA_DB_RE = re.compile(r"^VPA(\d{1,3})\.DB$", re.IGNORECASE)

#: Metrics cache: path -> (size, mtime, metrics, error).  A database is
#: re-parsed only when its size or mtime changes.
_DB_METRICS_CACHE: dict[str, tuple[int, int, dict[str, Any] | None, str | None]] = {}
_DB_METRICS_CACHE_LIMIT = 1024


def _db_metrics(
    path: Path, size: int, mtime: int
) -> tuple[dict[str, Any] | None, str | None]:
    """Score metrics for one VPA database, cached by path+size+mtime.

    A broken or unreadable database is not an error for the whole scan:
    ``(None, "<reason>")`` is returned and the Tests tab shows ``—``.
    """
    key = str(path)
    cached = _DB_METRICS_CACHE.get(key)
    if cached is not None and cached[0] == size and cached[1] == mtime:
        return cached[2], cached[3]
    metrics: dict[str, Any] | None = None
    error: str | None = None
    try:
        db = VpaDB(path)
        db.parse()
        if not db.turns:
            raise ValueError("в базе нет ходов")
        last = db.turns[-1]
        scores = scores_from_turn(last)
        mp = total_score(scores)
        leader = max(scores, key=lambda item: item.total)
        metrics = {
            "turns": len(db.turns),
            "first_turn": db.turns[0].number,
            "last_turn": last.number,
            "mp": mp,
            "mp_per_race": round(mp / RACE_COUNT),
            "leader": {"race": leader.race, "score": leader.total},
            "scores": [
                {
                    "race": item.race,
                    "score": item.total,
                    "planets": item.planets,
                    "bases": item.bases,
                    "combat_ships": item.combat_ships,
                    "freighters": item.freighters,
                }
                for item in scores
            ],
        }
    except (OSError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    if len(_DB_METRICS_CACHE) >= _DB_METRICS_CACHE_LIMIT and key not in _DB_METRICS_CACHE:
        _DB_METRICS_CACHE.clear()
    _DB_METRICS_CACHE[key] = (size, mtime, metrics, error)
    return metrics, error


def _viewer_ship_config(record, race: int) -> dict[str, Any]:
    """One ship's identity and armament for the Viewer details panel."""
    from vgap_bot.military import BEAMS, ENGINES, HULLS, TORPS

    from bots.tools.probe_metrics import ship_kind

    f = record.fields
    hull = int(f.get("hull", 0) or 0)
    engine = int(f.get("El", 0) or 0)
    weapons = int(f.get("weapons", 0) or 0)
    beam_id = int(f.get("Wl", 0) or 0)
    launchers = int(f.get("launchers", 0) or 0)
    torp_id = int(f.get("Tl", 0) or 0)
    tfnum = int(f.get("TFnum", 0) or 0)
    bays = int(f.get("bays", 0) or 0)
    name = str(f.get("name", "") or "").strip()
    kind = ship_kind(hull, race)

    hull_name = HULLS[hull].name if hull in HULLS else (name or f"Hull {hull}")
    if engine in ENGINES:
        engine_name = ENGINES[engine].name
    elif engine:
        engine_name = f"Engine {engine}"
    else:
        engine_name = "—"

    parts: list[str] = []
    if weapons > 0:
        beam_name = (
            BEAMS[beam_id].name
            if beam_id in BEAMS
            else (f"Beam {beam_id}" if beam_id else "—")
        )
        parts.append(f"{weapons}× {beam_name}")
    if launchers > 0:
        torp_name = (
            TORPS[torp_id].name
            if torp_id in TORPS
            else (f"Torp {torp_id}" if torp_id else "—")
        )
        ammo = f" ({tfnum})" if tfnum > 0 else ""
        parts.append(f"{launchers}× {torp_name} tube{ammo}")
    if bays > 0:
        parts.append(f"{bays} fighter bays")

    return {
        "id": int(record.id),
        "name": name,
        "hull_id": hull,
        "hull": hull_name,
        "engine_id": engine,
        "engine": engine_name,
        "weapons": weapons,
        "beam_id": beam_id,
        "beam": BEAMS[beam_id].name if beam_id in BEAMS else None,
        "launchers": launchers,
        "torp_id": torp_id,
        "torp": TORPS[torp_id].name if torp_id in TORPS else None,
        "torpedo_ammo": tfnum,
        "fighter_bays": bays,
        "armament": "; ".join(parts) if parts else "—",
        "kind": kind,
        "civilian_type": kind if kind != "warship" else None,
    }


def _viewer_race_details(turn: Any, race: int) -> dict[str, Any]:
    """Per-race metrics derived from the last VPA turn."""
    from bots.tools.probe_metrics import ship_kind

    plans = [
        r
        for b in turn.blocks
        if b.tag == "PLAN"
        for r in b.records
        if int(r.fields.get("owner", 0) or 0) == race
        and int(r.fields.get("when", -1) or -1) == int(turn.number)
    ]
    bases = [
        r
        for b in turn.blocks
        if b.tag == "BASE"
        for r in b.records
        if int(r.fields.get("owner", 0) or 0) == race
    ]
    ships = [
        r
        for b in turn.blocks
        if b.tag == "SHIP"
        for r in b.records
        if int(r.fields.get("owner", 0) or 0) == race
        and int(r.fields.get("when", -1) or -1) == int(turn.number)
    ]

    def psum(field: str) -> int:
        return sum(int(r.fields.get(field, 0) or 0) for r in plans)

    def bsum(field: str) -> int:
        return sum(int(r.fields.get(field, 0) or 0) for r in bases)

    def ssum(field: str) -> int:
        return sum(int(r.fields.get(field, 0) or 0) for r in ships)

    mined = {
        "neutronium": psum("N"),
        "tritanium": psum("T"),
        "duranium": psum("D"),
        "molybdenum": psum("M"),
    }
    mined["total"] = sum(mined.values())
    ground = {
        "neutronium": psum("Nc"),
        "tritanium": psum("Tc"),
        "duranium": psum("Dc"),
        "molybdenum": psum("Mc"),
    }
    ground["total"] = sum(ground.values())

    kind_counts = {"warship": 0, "freighter": 0, "alchemy": 0, "refinery": 0}
    for rec in ships:
        kind = ship_kind(int(rec.fields.get("hull", 0) or 0), race)
        kind_counts[kind] = kind_counts.get(kind, 0) + 1

    score_item = next(
        (item for item in scores_from_turn(turn) if item.race == race),
        None,
    )
    if score_item is None:
        planets_count = len(plans)
        bases_count = len(bases)
        combat = (
            kind_counts["warship"]
            + kind_counts["alchemy"]
            + kind_counts["refinery"]
        )
        freighters = kind_counts["freighter"]
        score_value = (
            planets_count * 10 + combat * 10 + freighters + bases_count * 120
        )
    else:
        planets_count = score_item.planets
        bases_count = score_item.bases
        combat = score_item.combat_ships
        freighters = score_item.freighters
        score_value = score_item.total

    supplies_planets = psum("supplies")
    supplies_ships = ssum("Sup")
    credits_planets = psum("funds")
    credits_ships = ssum("credits")
    military = kind_counts["warship"]
    civilian = len(ships) - military

    return {
        "race": race,
        "score": score_value,
        "planets": planets_count,
        "bases": bases_count,
        "combat_ships": combat,
        "freighters": freighters,
        "colonies": sum(
            1 for r in plans if int(r.fields.get("colonists", 0) or 0) > 0
        ),
        "factories": psum("factories"),
        "mines": psum("mines"),
        "defense_posts": psum("defense"),
        "supplies_planets": supplies_planets,
        "supplies_ships": supplies_ships,
        "supplies_total": supplies_planets + supplies_ships,
        "credits_planets": credits_planets,
        "credits_ships": credits_ships,
        "credits_total": credits_planets + credits_ships,
        "colonists": psum("colonists"),
        "natives": psum("natives"),
        "population": psum("colonists") + psum("natives"),
        "tech": {
            "e": max((int(r.fields.get("El", 0) or 0) for r in bases), default=0),
            "h": max((int(r.fields.get("Hl", 0) or 0) for r in bases), default=0),
            "w": max((int(r.fields.get("Wl", 0) or 0) for r in bases), default=0),
            "t": max((int(r.fields.get("Tl", 0) or 0) for r in bases), default=0),
        },
        "base_defense": bsum("defense"),
        "base_fighters": bsum("fighters"),
        "mined": mined,
        "ground": ground,
        "ships_total": len(ships),
        "military_ships": military,
        "civilian_ships": civilian,
        "warship_ships": kind_counts["warship"],
        "freighter_ships": kind_counts["freighter"],
        "alchemy_ships": kind_counts["alchemy"],
        "refinery_ships": kind_counts["refinery"],
    }


def _viewer_database_payload(db_path: Path, selected_race: int) -> dict[str, Any]:
    """Detailed metrics + ship list for one VPA database."""
    db = VpaDB(db_path)
    db.parse()
    if not db.turns:
        raise ValueError("в базе нет ходов")
    last = db.turns[-1]

    races = [_viewer_race_details(last, race) for race in range(1, RACE_COUNT + 1)]
    selected = next((item for item in races if item["race"] == selected_race), None)
    if selected is None:
        selected = races[0]
        selected_race = int(selected["race"])

    ships = [
        r
        for b in last.blocks
        if b.tag == "SHIP"
        for r in b.records
        if int(r.fields.get("owner", 0) or 0) == selected_race
        and int(r.fields.get("when", -1) or -1) == int(last.number)
    ]
    configs = [_viewer_ship_config(rec, selected_race) for rec in ships]
    military = [item for item in configs if item["kind"] == "warship"]
    civilian = [item for item in configs if item["kind"] != "warship"]
    military.sort(key=lambda item: (item["hull_id"], item["id"]))
    civilian.sort(key=lambda item: (item["kind"], item["hull_id"], item["id"]))

    totals = {
        "races": RACE_COUNT,
        "mined": {
            key: sum(int(item["mined"][key]) for item in races)
            for key in ("neutronium", "tritanium", "duranium", "molybdenum", "total")
        },
        "ground": {
            key: sum(int(item["ground"][key]) for item in races)
            for key in ("neutronium", "tritanium", "duranium", "molybdenum", "total")
        },
        "supplies_total": sum(int(item["supplies_total"]) for item in races),
        "credits_total": sum(int(item["credits_total"]) for item in races),
        "ships_total": sum(int(item["ships_total"]) for item in races),
    }

    return {
        "path": str(db_path),
        "name": db_path.name,
        "directory": str(db_path.parent),
        "race": selected_race,
        "last_turn": int(last.number),
        "races": races,
        "selected": selected,
        "ships": {
            "race": selected_race,
            "military": military,
            "civilian": civilian,
            "counts": {
                "total": len(configs),
                "military": len(military),
                "civilian": len(civilian),
                "warship": sum(1 for i in configs if i["kind"] == "warship"),
                "freighter": sum(1 for i in configs if i["kind"] == "freighter"),
                "alchemy": sum(1 for i in configs if i["kind"] == "alchemy"),
                "refinery": sum(1 for i in configs if i["kind"] == "refinery"),
            },
        },
        "totals": totals,
    }


def _race_from_db_name(name: str) -> int:
    """Race encoded in a ``VPA<N>.DB`` name (0 when unknown/out of range)."""
    match = _VPA_DB_RE.match(name)
    if not match:
        return 0
    race = int(match.group(1))
    return race if 1 <= race <= F.MAX_RACE_NUMBER else 0


def _scan_databases(root: Path, max_depth: int) -> list[dict[str, Any]]:
    """Every ``VPA*.DB`` under *root* as one flat, sorted list.

    Symlinks that lead outside *root* are skipped (the archive is read-only
    viewing) and a directory that cannot be read is simply skipped.  Each
    entry carries the race parsed from the name, the size/mtime, the nearest
    ``REPORT.md`` up to *root* and the score metrics of the database itself
    (``metrics`` is ``None`` with a ``metrics_error`` when unreadable).
    """
    found: list[dict[str, Any]] = []
    base_depth = len(root.parts)
    try:
        walker = os.walk(root, followlinks=False)
        for dirpath, dirnames, filenames in walker:
            current = Path(dirpath)
            depth = len(current.parts) - base_depth
            if depth >= max_depth:
                dirnames[:] = []
            dirnames.sort(key=str.lower)
            for name in sorted(filenames, key=str.lower):
                if not _VPA_DB_RE.match(name):
                    continue
                try:
                    resolved = (current / name).resolve()
                    if not _within(resolved, root) or not resolved.is_file():
                        continue
                    stat = resolved.stat()
                except OSError:
                    continue
                report = _find_report(resolved, root)
                metrics, metrics_error = _db_metrics(
                    resolved, stat.st_size, int(stat.st_mtime)
                )
                found.append(
                    {
                        "name": name,
                        "path": str(resolved),
                        "directory": str(current.resolve()),
                        "size": stat.st_size,
                        "mtime": int(stat.st_mtime),
                        "race": _race_from_db_name(name),
                        "report": str(report) if report else None,
                        "metrics": metrics,
                        "metrics_error": metrics_error,
                    }
                )
    except OSError:  # pragma: no cover - unreadable root
        pass
    found.sort(key=lambda item: (item["path"].lower(), item["name"].lower()))
    return found


@app.get("/api/viewer/databases")
def viewer_databases(
    path: str | None = Query(None),
    max_depth: int = Query(DB_SCAN_DEPTH, ge=1, le=12),
) -> dict[str, Any]:
    """Flat list of every VPA database under an archive root.

    The Tests tab uses this to show all available ``VPA*.DB`` at once with
    the race parsed from the name, the modification time, the score metrics
    of the latest turn and the buttons that open the report or launch VPA.
    A missing directory is an empty list, not an error.
    """
    root = _viewer_path(path) if path else _viewer_default_root()
    payload: dict[str, Any] = {
        "path": str(root),
        "exists": root.is_dir(),
        "max_depth": max_depth,
        "databases": [],
        "count": 0,
    }
    if not root.exists():
        return payload
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"Это не каталог: {root}")
    databases = _scan_databases(root, max_depth)
    payload["databases"] = databases
    payload["count"] = len(databases)
    return payload


@app.get("/api/viewer/report")
def viewer_report(
    path: str = Query(...), root: str | None = Query(None)
) -> dict[str, Any]:
    """The ``Scores by race`` table of REPORT.md for one VPA database."""
    db = _viewer_path(path)
    archive = _viewer_path(root) if root else db.parent
    _viewer_within(db, archive)
    if not archive.is_dir():
        raise HTTPException(status_code=400, detail=f"Это не каталог: {archive}")
    if not db.is_file():
        raise HTTPException(status_code=404, detail=f"Файл не найден: {db}")
    report_path = _find_report(db, archive)
    payload: dict[str, Any] = {
        "path": str(db),
        "root": str(archive),
        "report": str(report_path) if report_path else None,
        "found": report_path is not None,
        "section": "Scores by race",
        "has_section": False,
        "headers": [],
        "rows": [],
        "table": "",
        "message": None,
    }
    if report_path is None:
        payload["message"] = (
            "REPORT.md не найден рядом с базой или выше до корня архива."
        )
        return payload
    try:
        text = report_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        payload["message"] = f"Не удалось прочитать REPORT.md: {exc}"
        return payload
    section = _scores_section(text)
    if section is None:
        payload["message"] = "В REPORT.md нет секции «Scores by race»."
        return payload
    payload["has_section"] = True
    table_lines = [line for line in section if line.strip().startswith("|")]
    if not table_lines:
        payload["message"] = "В секции «Scores by race» нет markdown-таблицы."
        return payload
    align: list[str] = []
    rows: list[list[str]] = []
    for row in (_table_cells(line) for line in table_lines):
        if row and any(row) and all(
            _SEPARATOR_CELL_RE.match(cell) for cell in row if cell
        ):
            align = _table_alignment(row)
            continue
        rows.append(row)
    if len(rows) < 2:
        payload["message"] = "Таблица пуста."
        return payload
    headers = rows[0]
    payload["headers"] = headers
    payload["rows"] = [
        {
            headers[index] if index < len(headers) else f"col{index + 1}": cell
            for index, cell in enumerate(row)
        }
        for row in rows[1:]
    ]
    payload["table"] = _format_table(rows, align)
    return payload


def _log_roots() -> list[Path]:
    roots = [
        PROJECT_ROOT,
        BOT_LOGS_ROOT,
        BOTS_RESEARCH_ROOT,
        BOTS_OUTCOMES_ROOT,
    ]
    unique: list[Path] = []
    for root in roots:
        resolved = root.resolve()
        if resolved not in unique:
            unique.append(resolved)
    return unique


def _log_path(value: str) -> Path:
    target = _viewer_path(value)
    if not any(_within(target, root) for root in _log_roots()):
        raise HTTPException(
            status_code=400,
            detail="Лог должен лежать внутри проекта (bot-logs, bots/research, ...).",
        )
    return target


def _log_candidate(
    path: Path,
    kind: str,
    label: str,
    *,
    race: int | None = None,
    turn: int | None = None,
) -> dict[str, Any] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return {
        "path": str(path.resolve()),
        "name": path.name,
        "kind": kind,
        "label": label,
        "race": race,
        "turn": turn,
        "size": stat.st_size,
        "mtime": stat.st_mtime,
    }


def _log_game_matches(game_dir: Path) -> list[Path]:
    """bot-logs/<game> directories matching a game directory name."""
    if not BOT_LOGS_ROOT.is_dir():
        return []
    name = game_dir.name.lower()
    matches: list[Path] = []
    try:
        entries = sorted(BOT_LOGS_ROOT.iterdir(), key=lambda entry: entry.name.lower())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir():
            continue
        candidate = entry.name.lower()
        if (
            candidate == name
            or name.endswith("_" + candidate)
            or candidate.endswith("_" + name)
        ):
            matches.append(entry.resolve())
    return matches


@app.get("/api/viewer/logs")
def viewer_logs(
    path: str = Query(...), race: int | None = Query(None)
) -> dict[str, Any]:
    """Orchestrator/bot analysis artifacts relevant to one game and race."""
    target = _viewer_path(path)
    if race is not None:
        _validate_race(race)
    game_dir = _viewer_game_dir(target)
    matches = _log_game_matches(game_dir)
    candidates: list[dict[str, Any]] = []
    for game_log in matches:
        try:
            turns = sorted(
                (
                    entry
                    for entry in game_log.iterdir()
                    if entry.is_dir() and re.fullmatch(r"turn\d+", entry.name)
                ),
                key=lambda entry: int(entry.name[4:]),
                reverse=True,
            )
        except OSError:
            continue
        for turn_dir in turns:
            turn = int(turn_dir.name[4:])
            index = _log_candidate(
                turn_dir / "index.md", "turn", f"Сводка хода {turn}", turn=turn
            )
            if index is not None:
                candidates.append(index)
            if race is not None:
                race_files = [
                    (turn_dir / f"race{race}.md", "bot", "Анализ бота"),
                    (turn_dir / f"race{race}.jsonl", "jsonl", "Decision-лог"),
                ]
            else:
                race_files = [
                    (path, "bot" if path.suffix == ".md" else "jsonl", "Раса")
                    for path in sorted(
                        turn_dir.glob("race*.*"),
                        key=lambda item: (
                            int(re.sub(r"\D", "", item.stem) or 0),
                            item.suffix,
                        ),
                    )
                ]
            for file_path, kind, label in race_files:
                file_race = re.sub(r"\D", "", file_path.stem)
                item = _log_candidate(
                    file_path,
                    kind,
                    f"{label} {file_race}, ход {turn}".strip(),
                    race=int(file_race) if file_race else None,
                    turn=turn,
                )
                if item is not None:
                    candidates.append(item)

    if BOTS_RESEARCH_ROOT.is_dir():
        for report in sorted(BOTS_RESEARCH_ROOT.glob("*/REPORT.md")):
            item = _log_candidate(
                report, "research", f"Исследование: {report.parent.name}"
            )
            if item is not None:
                candidates.append(item)
    item = _log_candidate(
        ORCH_FIXES_FILE, "orchestrator", "Журнал оркестратора: fixes_to_bot_orch.md"
    )
    if item is not None:
        candidates.append(item)
    item = _log_candidate(
        BOTS_OUTCOMES_ROOT / "rule-stats.json", "rules", "Статистика правил"
    )
    if item is not None:
        candidates.append(item)

    payload = {
        "path": str(target),
        "game": game_dir.name,
        "race": race,
        "matched": [str(match) for match in matches],
        "game_log_found": bool(matches),
        "candidates": candidates,
        "message": None,
    }
    if not matches:
        payload["message"] = (
            f"Лог оркестратора для игры «{game_dir.name}» не найден "
            f"в {BOT_LOGS_ROOT}."
        )
    return payload


_ORCH_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
_ORCH_RACE_RE = re.compile(
    r"(?:race|рас[аыуе]?|раса|расы)\s*[-_#]?\s*(\d{1,2})", re.IGNORECASE
)
_ORCH_GAME_PATH_RE = re.compile(
    r"(?:arena/)?matches/([A-Za-z0-9_.*?\[\]-]+)"
    r"|(?:bot-logs|games)/([A-Za-z0-9_.*?\[\]-]+)",
    re.IGNORECASE,
)


def _viewer_game_dir(target: Path) -> Path:
    """The game directory of a database.

    Arena matches keep their database in ``<match>/vpa/VPA1.DB``; the game
    name is the match directory, not the ``vpa`` container.
    """
    game_dir = target if target.is_dir() else target.parent
    if game_dir.name.lower() == "vpa" and game_dir.parent != game_dir:
        return game_dir.parent
    return game_dir


def _orchestrator_blocks(text: str) -> list[tuple[str, str]]:
    """Split ``fixes_to_bot_orch.md`` into ``(title, markdown)`` sections."""
    blocks: list[tuple[str, str]] = []
    title: str | None = None
    lines: list[str] = []
    for line in text.splitlines():
        heading = _ORCH_HEADING_RE.match(line)
        if heading:
            if title is not None:
                blocks.append((title, "\n".join(lines).strip()))
            title = heading.group(1)
            lines = [line]
        elif title is not None:
            lines.append(line)
    if title is not None:
        blocks.append((title, "\n".join(lines).strip()))
    return blocks


def _orchestrator_races(block: str) -> list[int]:
    seen: list[int] = []
    for match in _ORCH_RACE_RE.finditer(block):
        try:
            race = int(match.group(1))
        except ValueError:
            continue
        if 1 <= race <= 11 and race not in seen:
            seen.append(race)
    return seen


def _orchestrator_games(block: str) -> list[str]:
    names: list[str] = []
    for match in _ORCH_GAME_PATH_RE.finditer(block):
        name = next((group for group in match.groups() if group), None)
        if name and name not in names:
            names.append(name.rstrip(".,;:"))
    return names


def _mentions_game(block: str, game: str) -> bool:
    """True when *block* explicitly names *game* (path, glob or whole word)."""
    import fnmatch

    known = {name.lower() for name in _orchestrator_games(block)}
    lowered = game.lower()
    if lowered in known:
        return True
    if any(
        any(char in pattern for char in "*?[")
        and fnmatch.fnmatchcase(lowered, pattern)
        for pattern in known
    ):
        return True
    pattern = rf"(?<![A-Za-z0-9]){re.escape(game)}(?![A-Za-z0-9])"
    return re.search(pattern, block, re.IGNORECASE) is not None


@app.get("/api/viewer/orchestrator")
def viewer_orchestrator(
    path: str = Query(...), race: int | None = Query(None)
) -> dict[str, Any]:
    """Orchestrator verdicts that concern one game and (optionally) one bot.

    ``fixes_to_bot_orch.md`` is the journal where the orchestrator records
    every mismatch between a bot action and its rule.  Each FIX block names
    its source (``bot-logs/G1/turn062/race7.md``), so it can be filtered by
    the selected game directory and race.  Blocks without an explicit game or
    race are global and are always shown.
    """
    target = _viewer_path(path)
    if race is not None:
        _validate_race(race)
    game_dir = _viewer_game_dir(target)
    game = game_dir.name
    payload: dict[str, Any] = {
        "path": str(target),
        "game": game,
        "race": race,
        "source": str(ORCH_FIXES_FILE),
        "found": False,
        "entries": [],
        "text": "",
        "message": None,
    }
    if not ORCH_FIXES_FILE.is_file():
        payload["message"] = (
            f"Журнал оркестратора не найден: {ORCH_FIXES_FILE}."
        )
        return payload
    try:
        text = ORCH_FIXES_FILE.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        payload["message"] = f"Не удалось прочитать журнал: {exc}"
        return payload
    entries: list[dict[str, Any]] = []
    for title, block in _orchestrator_blocks(text):
        races = _orchestrator_races(block)
        games = _orchestrator_games(block)
        # A block about another explicit game does not apply here.
        if games and not _mentions_game(block, game):
            continue
        if races and race is not None and race not in races:
            continue
        entries.append(
            {
                "title": title,
                "races": races,
                "games": games,
                "markdown": block,
            }
        )
    payload["found"] = bool(entries)
    payload["entries"] = entries
    if entries:
        header = f"# Заключение оркестратора: {game}"
        if race is not None:
            header += f" · раса {race}"
        body = "\n\n".join(entry["markdown"] for entry in entries)
        payload["text"] = f"{header}\n\n{body}\n"
    else:
        where = f"игру «{game}»"
        if race is not None:
            where += f" и расу {race}"
        payload["message"] = (
            f"В журнале оркестратора нет записей про {where}."
        )
    return payload


@app.get("/api/viewer/log")
def viewer_log(path: str = Query(...)) -> dict[str, Any]:
    """Read one orchestrator/bot log file (bounded, text only)."""
    target = _log_path(path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Файл не найден: {target}")
    if target.suffix.lower() not in VIEWER_LOG_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail="Ожидается текстовый лог (.md, .jsonl, .json, .txt, .log).",
        )
    try:
        stat = target.stat()
        with target.open("rb") as handle:
            raw = handle.read(VIEWER_LOG_LIMIT + 1)
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail=f"Не удалось прочитать лог: {exc}"
        ) from exc
    truncated = len(raw) > VIEWER_LOG_LIMIT
    raw = raw[:VIEWER_LOG_LIMIT]
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        content = raw.decode("cp1251", errors="replace")
    return {
        "path": str(target),
        "size": stat.st_size,
        "truncated": truncated,
        "content": content,
    }


def _read_json_file(path: Path) -> tuple[Any, str | None]:
    """Read a JSON file; return (data, error_message)."""
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except OSError as exc:
        return None, f"Не удалось прочитать {path.name}: {exc}"
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"Битый JSON {path.name}: {exc}"


def _mini_stand_reports(root: Path) -> list[dict[str, Any]]:
    """Markdown reports available inside a mini-stand root (inside root only)."""
    candidates: list[tuple[str, str, Path]] = []
    ladder_md = root / "runs" / "latest-ladder.md"
    if ladder_md.is_file():
        candidates.append(("runs/latest-ladder.md", "Сводка лестницы", ladder_md))
    latest_md = root / "runs" / "latest.md"
    if latest_md.is_file():
        candidates.append(("runs/latest.md", "Последний отчёт", latest_md))
    turns_dir = root / "turns"
    if turns_dir.is_dir():
        turn_reports: list[tuple[int, Path]] = []
        try:
            for entry in turns_dir.iterdir():
                match = re.fullmatch(r"turn-(\d+)", entry.name)
                if not match:
                    continue
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                report = entry / "report.md"
                if report.is_file():
                    turn_reports.append((int(match.group(1)), report))
        except OSError:
            turn_reports = []
        for turn, report in sorted(turn_reports, key=lambda item: item[0]):
            candidates.append(
                (f"turns/turn-{turn:02d}/report.md", f"Ход {turn}", report)
            )
    reports: list[dict[str, Any]] = []
    for name, label, file_path in candidates:
        try:
            resolved = file_path.resolve()
        except OSError:
            continue
        if not _within(resolved, root):
            continue
        try:
            stat = resolved.stat()
        except OSError:
            continue
        reports.append(
            {
                "name": name,
                "label": label,
                "path": str(resolved),
                "mtime": int(stat.st_mtime),
                "size": stat.st_size,
            }
        )
    return reports


@app.get("/api/viewer/mini-stand")
def viewer_mini_stand(path: str | None = Query(None)) -> dict[str, Any]:
    """Read-only mini-stand (decision bench) progress for the Tests tab.

    ``path`` may point to the mini-stand directory itself or to a parent
    directory that contains ``mini-stand/`` (e.g. ``arena/matches``).
    Returns ``exists=false`` (no 500) when no mini-stand is found.
    """
    candidate = _viewer_path(path) if path else _viewer_default_root()
    project_root = PROJECT_ROOT.resolve()

    def looks_like(root: Path) -> bool:
        return (root / "progress.json").is_file() or (
            root / "runs" / "latest-ladder.json"
        ).is_file()

    mini: Path | None = None
    tried: list[Path] = []
    for probe in (candidate, candidate / "mini-stand"):
        tried.append(probe)
        try:
            resolved = probe.resolve()
        except OSError:
            continue
        if not _within(resolved, project_root):
            continue
        if looks_like(resolved):
            mini = resolved
            break
    if mini is None:
        shown = tried[-1] if tried else candidate
        try:
            shown = shown.resolve()
        except OSError:
            pass
        return {
            "path": str(shown),
            "exists": False,
            "progress": None,
            "ladder": None,
            "reports": [],
            "message": f"Мини-стенд не найден: {shown}",
        }

    messages: list[str] = []
    progress = None
    progress_path = mini / "progress.json"
    if progress_path.is_file():
        try:
            resolved_progress = progress_path.resolve()
        except OSError:
            resolved_progress = None
        if resolved_progress is not None and _within(resolved_progress, mini):
            progress, err = _read_json_file(resolved_progress)
            if err:
                messages.append(err)

    ladder = None
    ladder_path = mini / "runs" / "latest-ladder.json"
    if ladder_path.is_file():
        try:
            resolved_ladder = ladder_path.resolve()
        except OSError:
            resolved_ladder = None
        if resolved_ladder is not None and _within(resolved_ladder, mini):
            raw, err = _read_json_file(resolved_ladder)
            if err:
                messages.append(err)
            elif isinstance(raw, dict):
                turns: list[dict[str, Any]] = []
                for item in raw.get("turns") or []:
                    if not isinstance(item, dict):
                        continue
                    conv = item.get("convergence")
                    if not isinstance(conv, dict):
                        conv = {}
                    turns.append(
                        {
                            "turn": item.get("turn"),
                            "status": item.get("status"),
                            "commands": item.get("commands"),
                            "rejected": item.get("rejected"),
                            "races_total": item.get("races_total"),
                            "passed_races": item.get("passed_races"),
                            "convergence": {
                                "command_convergence_pct": conv.get(
                                    "command_convergence_pct"
                                ),
                                "obligation_coverage_pct": conv.get(
                                    "obligation_coverage_pct"
                                ),
                                "orphan_commands": conv.get("orphan_commands"),
                                "unmet_obligations": conv.get("unmet_obligations"),
                            },
                            "failures": (
                                item.get("failures")
                                if isinstance(item.get("failures"), list)
                                else []
                            ),
                        }
                    )
                ladder = {
                    "seed": raw.get("seed"),
                    "races": raw.get("races"),
                    "max_turns": raw.get("max_turns"),
                    "passed_turns": raw.get("passed_turns"),
                    "stopped_at": raw.get("stopped_at"),
                    "gate": raw.get("gate"),
                    "turns": turns,
                }
    return {
        "path": str(mini),
        "exists": True,
        "progress": progress,
        "ladder": ladder,
        "reports": _mini_stand_reports(mini),
        "message": "; ".join(messages) if messages else None,
    }


def _is_vpa_viewer_dir(directory: Path) -> bool:
    """Whether *directory* is a runnable VPA game dir (DB + PLANET.NM)."""
    try:
        entries = [entry for entry in directory.iterdir() if entry.is_file()]
    except OSError:
        return False
    has_db = any(
        entry.name.upper().startswith("VPA") and entry.suffix.upper() == ".DB"
        for entry in entries
    )
    has_names = any(entry.name.upper() == "PLANET.NM" for entry in entries)
    return has_db and has_names


def _launch_vpa_archive(
    directory: Path, race: int, dry_run: bool
) -> dict[str, Any]:
    """Open an archived database through ``scripts/open_arena_vpa.sh``.

    Two reasons not to run VPA on the archive path directly:

    * VPA refuses game directories longer than 66 characters and exits 0
      without doing anything, while every archive path is longer;
    * VPA updates ``VPAx.DB`` and writes INI/TRN files, and archives are
      immutable.

    The launcher copies the directory to the RAM disk, opens VPA in a
    terminal, and removes the copy when the client exits.  It is started
    detached: the HTTP request must not stay open for the whole session.
    """
    command = [str(ARENA_VPA_LAUNCHER), str(directory), str(race)]
    if not dry_run:
        process = subprocess.Popen(  # noqa: S603 - local admin tool
            command,
            cwd=str(PROJECT_ROOT),
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        threading.Thread(target=process.wait, daemon=True).start()
    return {
        "ok": True,
        "dry_run": dry_run,
        "command": command,
        "prep_command": command,
        "terminal_command": command,
        "race": race,
        "env": {},
        "needs_unpack": False,
        "prep": {"exit_code": 0, "log_tail": ""},
        "message": (
            ""
            if dry_run
            else "VPA открыт в терминале на RAM-копии архива "
            "(архив не изменяется)"
        ),
        "delegated": True,
    }


@app.get("/api/viewer/database")
def viewer_database(
    path: str = Query(...),
    race: int | None = Query(None, ge=1, le=F.MAX_RACE_NUMBER),
) -> dict[str, Any]:
    """Detailed metrics and ship list for one VPA database."""
    db_path = _viewer_path(path)
    if not db_path.is_file():
        raise HTTPException(status_code=404, detail=f"Файл не найден: {db_path}")
    if db_path.suffix.lower() != ".db":
        raise HTTPException(status_code=400, detail=f"Это не VPA база: {db_path}")
    selected_race = race or _race_from_db_name(db_path.name) or 1
    if not (1 <= selected_race <= F.MAX_RACE_NUMBER):
        selected_race = 1
    try:
        return _viewer_database_payload(db_path, selected_race)
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"Не удалось прочитать базу: {exc}"
        ) from exc


@app.post("/api/viewer/launch")
def viewer_launch(req: ViewerLaunchRequest) -> dict[str, Any]:
    """Run ``vpa N <path>`` for an archived database directory."""
    directory = _viewer_path(req.path)
    race = _validate_race(req.race)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail=f"Каталог не найден: {directory}")
    try:
        if _is_vpa_viewer_dir(directory):
            launch = _launch_vpa_archive(directory, race, req.dry_run)
        else:
            launch = linking.launch_client(
                directory,
                vpa_bin=WORKSPACE.vpa_bin,
                vpa_dir=WORKSPACE.vpa_dir,
                race=race,
                dry_run=req.dry_run,
            )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info(
        "web: viewer launch %s race %d (dry_run=%s)",
        directory,
        race,
        req.dry_run,
    )
    return {
        "ok": True,
        "path": str(directory),
        "race": race,
        "launch": launch,
    }


# ---------------------------------------------------------------------------
# API — universe master
# ---------------------------------------------------------------------------
@app.get("/api/master/settings")
def get_master_settings() -> dict[str, Any]:
    return master_settings_mod.load_master_settings()


@app.put("/api/master/settings")
def put_master_settings(req: MasterSettings) -> dict[str, Any]:
    try:
        return master_settings_mod.save_master_settings(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/master", status_code=201)
def master_universe(req: MasterRequest) -> dict[str, Any]:
    _validate_name(req.name)
    parent = _parent_path(req.parent)
    target = (parent / req.name).resolve()
    if target.exists() and any(target.iterdir()) and not req.force:
        raise HTTPException(
            status_code=409,
            detail=f"Каталог '{target}' не пуст. Укажите force=true для перезаписи.",
        )
    settings = master_settings_mod.load_master_settings()
    provided = req.model_fields_set
    seed = req.seed if "seed" in provided else settings["seed"]
    races = req.races if "races" in provided else settings["races"]
    planets_per_race = (
        req.planets_per_race
        if "planets_per_race" in provided
        else settings["planets_per_race"]
    )
    homes = req.homes if "homes" in provided else None
    if req.shiplist:
        # Validate here as well so a bad id is a clean 400 with the reason.
        try:
            package = shiplists_mod.get_shiplist(req.shiplist, _shiplists_root())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not package.valid:
            raise HTTPException(
                status_code=400,
                detail="ship-list невалиден: " + "; ".join(package.errors),
            )
    try:
        create_universe(
            target,
            seed=seed,
            races=races,
            planets_per_race=planets_per_race,
            homes=homes,
            default_homes=settings["homes"],
            map_path=req.map,
            maps_root=_maps_root(),
            force=req.force,
            shiplist=req.shiplist,
            shiplists_root=_shiplists_root(),
        )
        # The master produces a ready-to-play galaxy at turn 1: one clean PHost
        # pass generates the RST files for every race.
        engine = PhostEngine(target)
        engine.run_turns(1, logger=logger)
    except (
        FileExistsError,
        FileNotFoundError,
        ValueError,
        PhostError,
        struct.error,
    ) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info("web: mastered universe %s", target)
    return _detail(target)


# ---------------------------------------------------------------------------
# API — map generator
# ---------------------------------------------------------------------------
def _map_spec(req: MapPreviewRequest) -> mapgen.MapSpec:
    return mapgen.MapSpec(
        universe_type=req.universe_type,
        seed=req.seed,
        ring_size=req.ring_size,
        players=req.players,
        adjust_checksum=req.adjust_checksum,
        mix_numbers=req.mix_numbers,
        advanced=dict(req.advanced),
    )


def _home_points(result: mapgen.MapResult) -> list[list[int]]:
    """Coordinates of the home worlds in the final (possibly mixed) order.

    ``result.homes`` are indices into ``result.entries``; ``result.visible``
    keeps the pre-mix order, so its entries cannot be used with these indices
    when ``mix_numbers`` is on.
    """
    return [
        [result.entries[home][0], result.entries[home][1]] for home in result.homes
    ]


MAP_LIST_LIMIT = 500


def _maps_root() -> Path:
    """Root of the shared map library (games root when unset)."""
    root = WORKSPACE.maps_root or GAMES_ROOT
    return Path(root).resolve()


def _map_metadata(json_path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _png_ihdr_size(path: Path) -> int | None:
    """Return the PNG width from IHDR, or None when unreadable/invalid."""
    try:
        with path.open("rb") as handle:
            header = handle.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    try:
        width = struct.unpack(">I", header[16:20])[0]
    except struct.error:
        return None
    return width


def _ensure_map_png(dat_path: Path, metadata: dict) -> Path | None:
    """Regenerate a stale/missing map PNG. Never raises."""
    target = dat_path.with_suffix(".png")
    try:
        needs_regen = True
        if target.is_file():
            width = _png_ihdr_size(target)
            if width == mapgen.DEFAULT_PNG_SIZE:
                needs_regen = False
        if not needs_regen:
            return target

        coords = F.read_xyplan(dat_path)
        visible = [(x, y) for x, y, _owner in coords]
        raw_homes = metadata.get("homes")
        homes: list[int] = []
        if isinstance(raw_homes, list):
            for home in raw_homes:
                if isinstance(home, bool) or not isinstance(home, int):
                    continue
                idx = home - 1
                if 0 <= idx < len(visible):
                    homes.append(idx)
        mapgen.render_map_png(target, visible, homes)
        return target if target.is_file() else None
    except (OSError, ValueError, struct.error, TypeError):
        return target if target.exists() else None


def _map_home_points(dat_path: Path, homes: list[int]) -> list[list[int]]:
    try:
        coords = F.read_xyplan(dat_path)
    except (OSError, ValueError, struct.error):
        return []
    points: list[list[int]] = []
    for home in homes:
        if (
            isinstance(home, int)
            and not isinstance(home, bool)
            and 1 <= home <= len(coords)
        ):
            points.append([coords[home - 1][0], coords[home - 1][1]])
    return points


@app.get("/api/map/list")
def list_maps() -> list[dict[str, Any]]:
    """All ready maps (``<name>.dat`` + ``<name>.json``) in the map library."""
    root = _maps_root()
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for dat_path in root.rglob("*.dat"):
        if not dat_path.is_file():
            continue
        json_path = dat_path.with_suffix(".json")
        if not json_path.is_file():
            continue
        metadata = _map_metadata(json_path)
        if metadata is None:  # broken JSON: not a usable map
            continue
        try:
            stat = dat_path.stat()
        except OSError:
            continue
        settings = metadata.get("settings")
        if not isinstance(settings, dict):
            settings = {}
        universe_type = metadata.get(
            "universe_type", settings.get("universe_type", 1)
        )
        if (
            isinstance(universe_type, bool)
            or not isinstance(universe_type, int)
            or universe_type not in mapgen.TYPE_NAMES
        ):
            universe_type = 1
        type_name = mapgen.TYPE_NAMES[universe_type][1]
        if isinstance(settings.get("type_name_ru"), str):
            type_name = settings["type_name_ru"]
        raw_homes = metadata.get("homes")
        homes = (
            [h for h in raw_homes if isinstance(h, int) and not isinstance(h, bool)]
            if isinstance(raw_homes, list)
            else []
        )
        home_points = metadata.get("home_points")
        if not isinstance(home_points, list):
            home_points = _map_home_points(dat_path, homes)
        png_path = _ensure_map_png(dat_path, metadata)
        items.append(
            {
                "name": dat_path.stem,
                "path": str(dat_path),
                "json_path": str(json_path),
                "png_path": str(png_path) if png_path and png_path.is_file() else None,
                "universe_type": universe_type,
                "type_name": type_name,
                "homes": homes,
                "home_points": home_points,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            }
        )
    items.sort(key=lambda item: item["mtime"], reverse=True)
    return items[:MAP_LIST_LIMIT]


@app.get("/api/map/thumbnail")
def map_thumbnail(path: str = Query(...)) -> FileResponse:
    """Serve a map PNG, but only from inside the map library."""
    root = _maps_root()
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(status_code=400, detail="Некорректный путь карты.")
    if target != root and root not in target.parents:
        raise HTTPException(
            status_code=400,
            detail=f"Файл карты должен лежать внутри {root}.",
        )
    if target.suffix.lower() != ".png":
        raise HTTPException(status_code=400, detail="Ожидается PNG-файл карты.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Файл не найден: {target}")
    return FileResponse(target, media_type="image/png")


@app.get("/api/map/points")
def map_points(path: str = Query(...)) -> dict[str, Any]:
    """All 500 planet coordinates of a map ``.dat`` plus its home worlds.

    The ``.dat`` is the only complete source of coordinates: the JSON metadata
    may carry ``home_points``/``overlays`` for the preview, but never all 500
    points. Homes are resolved through the sibling JSON when it exists.
    """
    root = _maps_root()
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(status_code=400, detail="Некорректный путь карты.")
    if target != root and root not in target.parents:
        raise HTTPException(
            status_code=400,
            detail=f"Файл карты должен лежать внутри {root}.",
        )
    if target.suffix.lower() != ".dat":
        raise HTTPException(status_code=400, detail="Ожидается .dat файл карты.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Файл не найден: {target}")
    try:
        coords = F.read_xyplan(target)
    except (OSError, ValueError, struct.error) as exc:
        raise HTTPException(
            status_code=400, detail=f"Некорректная карта: {exc}"
        ) from exc

    metadata = _map_metadata(target.with_suffix(".json")) or {}
    raw_homes = metadata.get("homes")
    homes = _map_home_points(target, raw_homes if isinstance(raw_homes, list) else [])
    return {
        "points": [[x, y] for x, y, _owner in coords],
        "homes": homes,
    }


@app.get("/api/map/types")
def map_types() -> list[dict[str, Any]]:
    return mapgen.type_catalog()


@app.post("/api/map/preview")
def preview_map(req: MapPreviewRequest) -> dict[str, Any]:
    spec = _map_spec(req)
    try:
        result = mapgen.generate(spec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "visible": result.visible,
        "homes": result.homes,
        "home_points": _home_points(result),
        "overlays": result.overlays,
        "count": len(result.entries),
        "sum_x": result.sum_x,
        "sum_y": result.sum_y,
        "checksum_mode": result.checksum_mode,
        "universe_type": result.universe_type,
        "settings": result.settings,
    }


def _map_type_folder(parent: Path, universe_type: int) -> Path:
    return parent / mapgen.TYPE_NAMES[universe_type][0]


def _map_stems(folder: Path) -> set[str]:
    if not folder.is_dir():
        return set()
    return {item.stem for item in folder.iterdir() if item.is_file()}


def _auto_map_name(folder: Path) -> str:
    used = _map_stems(folder)
    for inc in range(1, 1000):
        candidate = f"xyplan_{inc:03d}"
        if candidate not in used:
            return candidate
    raise HTTPException(
        status_code=400,
        detail=f"В папке '{folder.name}' заняты все имена xyplan_001..xyplan_999.",
    )


def _find_map_dat(parent: Path, name: str, universe_type: int | None) -> Path:
    candidates: list[Path] = []
    legacy = parent / name / F.FN_XYPLAN_DAT
    if legacy.exists():
        candidates.append(legacy)
    numbers = (
        [universe_type] if universe_type is not None else list(mapgen.TYPE_NAMES)
    )
    for number in numbers:
        path = parent / mapgen.TYPE_NAMES[number][0] / f"{name}.dat"
        if path.exists():
            candidates.append(path)
    if not candidates:
        raise HTTPException(
            status_code=404, detail=f"Карта '{name}' не найдена в {parent}."
        )
    if len(candidates) > 1:
        listing = ", ".join(str(path) for path in candidates)
        raise HTTPException(
            status_code=400,
            detail=(
                f"Найдено несколько карт с именем '{name}': {listing}. "
                "Укажите universe_type, чтобы выбрать тип."
            ),
        )
    return candidates[0]


@app.post("/api/map/generate", status_code=201)
def generate_map(req: MapGenerateRequest) -> dict[str, Any]:
    if req.universe_type not in mapgen.TYPE_NAMES:
        raise HTTPException(
            status_code=400,
            detail=f"неизвестный тип вселенной: {req.universe_type!r} (ожидается 1..11)",
        )
    spec = _map_spec(req)
    parent = _parent_path(req.parent)
    folder = _map_type_folder(parent, req.universe_type)
    folder.mkdir(parents=True, exist_ok=True)

    name = (req.name or "").strip()
    if name:
        _validate_name(name)
    else:
        name = _auto_map_name(folder)

    existing = sorted(folder.glob(f"{name}.*"))
    if existing and not req.force:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Карта '{name}' уже существует в '{folder.name}': "
                f"{', '.join(path.name for path in existing)}. "
                "Укажите force=true для перезаписи."
            ),
        )

    try:
        result = mapgen.generate(spec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    dat_path = folder / f"{name}.dat"
    mapgen.write_xyplan_dat(dat_path, result.entries)
    mapgen.write_homes_lst(folder / f"{name}.homes.lst", result.homes)
    meta_path = folder / f"{name}.json"
    mapgen.write_metadata(meta_path, result)
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    metadata["name"] = name
    metadata["universe_type"] = result.universe_type
    metadata["overlays"] = result.overlays
    metadata["home_points"] = _home_points(result)
    meta_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    mapgen.render_map_png(folder / f"{name}.png", result.visible, result.homes)
    logger.info(
        "web: generated map %s (type %d, %d planets)",
        dat_path,
        result.universe_type,
        len(result.entries),
    )
    return {
        "ok": True,
        "name": name,
        "universe_type": result.universe_type,
        "type_folder": folder.name,
        "path": str(dat_path),
        "count": len(result.entries),
        "sum_x": result.sum_x,
        "sum_y": result.sum_y,
        "checksum_mode": result.checksum_mode,
        "settings": result.settings,
        "overlays": result.overlays,
        "home_points": _home_points(result),
    }


@app.post("/api/map/apply")
def apply_map(req: ApplyMapRequest) -> dict[str, Any]:
    if not req.confirm:
        raise HTTPException(
            status_code=400,
            detail="Изменение карты существующей игры требует подтверждения (confirm=true).",
        )
    _validate_name(req.map)
    if req.universe_type is not None and req.universe_type not in mapgen.TYPE_NAMES:
        raise HTTPException(
            status_code=400,
            detail="universe_type должен быть в диапазоне 1..11.",
        )
    source = _find_map_dat(_parent_path(req.parent), req.map, req.universe_type)
    try:
        coords = F.read_xyplan(source)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Некорректная карта: {exc}") from exc
    game = _game_path(req.game)
    safety = backup_mod.create_backup(game)
    shutil.copyfile(source, game / F.FN_XYPLAN_DAT)
    F.write_xyplan_hst(game / F.FN_XYPLAN_HST, coords)
    logger.info(
        "web: applied map %s to %s (safety backup %s)",
        source, game, safety["name"],
    )
    return {
        "ok": True,
        "map": req.map,
        "source": str(source),
        "game": game.name,
        "safety_backup": safety["name"],
        "game_detail": _detail(game),
    }


# ---------------------------------------------------------------------------
# API — player files (unchanged MVP endpoints)
# ---------------------------------------------------------------------------
@app.get("/api/games/{name}/players/{race}/rst")
def download_rst(name: str, race: int) -> FileResponse:
    game = _game_path(name)
    _validate_race(race)
    path = game / f"player{race}.rst"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"player{race}.rst ещё не создан.")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{name}-player{race}.rst",
    )


@app.get("/api/games/{name}/players/{race}/bundle")
def download_bundle(name: str, race: int) -> StreamingResponse:
    """ZIP with everything the VPA client needs for one player."""
    game = _game_path(name)
    _validate_race(race)
    rst = game / f"player{race}.rst"
    if not rst.exists():
        raise HTTPException(status_code=404, detail=f"player{race}.rst ещё не создан.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for template in linking.SPEC_FILES:
            # The archive member keeps the canonical SPEC_FILES name
            # (e.g. HULLFUNC.TXT) even when the source file is lower case.
            arcname = template.format(race=race)
            path = linking.find_file(game, arcname)
            if path is not None and path.exists():
                archive.write(path, arcname=arcname)
    buffer.seek(0)
    filename = f"{name}-player{race}.zip"
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/games/{name}/players/{race}/trn")
async def upload_trn(name: str, race: int, file: UploadFile = File(...)) -> dict[str, Any]:
    game = _game_path(name)
    _validate_race(race)
    if not (file.filename or "").lower().endswith(".trn"):
        raise HTTPException(status_code=400, detail="Ожидается файл .trn")
    raw = await file.read(MAX_TRN_SIZE + 1)
    if len(raw) > MAX_TRN_SIZE:
        raise HTTPException(status_code=413, detail="TRN слишком большой.")
    if not raw:
        raise HTTPException(status_code=400, detail="Пустой TRN.")
    target = game / f"player{race}.trn"
    target.write_bytes(raw)
    # Some clients write PLAYERx.TRN in upper case. Keep only the canonical name
    # so PHost and the UI cannot disagree about which file is current.
    for old in (game / f"PLAYER{race}.TRN", game / f"Player{race}.Trn"):
        if old.exists() and old != target:
            old.unlink()
    logger.info("web: uploaded TRN for %s race %d (%d bytes)", name, race, len(raw))
    return {"ok": True, "race": race, "size": len(raw), "game": _summary(game)}


# ---------------------------------------------------------------------------
# Static frontend (built by Vite)
# ---------------------------------------------------------------------------
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
else:
    @app.get("/")
    def frontend_missing() -> JSONResponse:
        return JSONResponse(
            {
                "message": "Frontend не собран. Выполните: cd web/frontend && npm install && npm run build",
                "api": "/api/games",
            }
        )
