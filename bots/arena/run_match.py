#!/usr/bin/env python3
"""Run one arena match between the panel bot and Romulus, The Q or itself.

The arena protocol from ``bots/ARENA.md`` in one command::

    create a fresh universe (seed, ship list)
      turn 1..N:
        stage every RST for the two seats
        mp seat   -> vgap_bot CLI  -> playerN.trn
        opp seat  -> Romulus (DOSBox) or vgap_bot -> playerN.trn
        collect TRNs, run PHost for exactly one turn
        save every RST and TRN of the turn (never overwrite a finished turn)
        score the races, print the progress line, update progress.json
        persist the resume state
      finalise:
        replay the saved RSTs through VPA (race 1 last) -> aggregated VPA1.DB
        apply the saved TRN orders to the client .DAT files and run race 1
        once more, so the database turn also holds the bot actions
        archive only: match.json, REPORT.md, metrics, ANALYSIS.md,
        turns.tar.gz, logs.tar.gz, reports/*.digest.md and one runnable
        vpa/ directory (single merged DB, no per-race copies)

Design notes
------------
* The match never touches ``games/`` or ``clients/``: the universe is
  mastered from scratch in the work directory and a client directory is
  *copied* (read-only source) when the VPA replay needs one.
* The work directory is tmpfs (``/mnt/vgap-arena-ram/vgap-arena`` by
  default) because a 100-turn match writes a lot of small files.  The
  mount also carries ``noswap``: a plain tmpfs may page under memory
  pressure and write the match to the swap file on the SSD.  Only the
  archive is synced to the SSD.
* Every finished turn is written through a temporary directory and renamed,
  so an interrupted save cannot leave a half turn behind.  A turn directory
  that belongs to an incomplete attempt is discarded on resume.
* A lock file in the archive directory makes a second process on the same
  match fail instead of corrupting the state.
* Standard library only, plus the existing project modules
  (``bots.arena.score``, ``vgap_bot.batch``, ``vgap_host``).

CLI
---
::

    python -m bots.arena.run_match --seed 42 --turns 100 --bot-races 1-6 \
        --opponent romulus --resume

``--out`` is the *parent* of the archive directory; the match id is derived
from seed, turns, opponent, race split and ship list, so the same command
finds the same match again for ``--resume``.  ``--archive-name`` replaces the
archive directory name (the probe convention, e.g.
``17_dec_001_50t_early_romulus``) while the scratch work directory stays
keyed by the match id.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import struct
import sys
import tarfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/arena/run_match.py``
    sys.path.insert(0, str(ROOT))

from bots.arena.score import (  # noqa: E402
    RaceScore,
    read_race_names,
    scores_from_rst,
    team_total,
)
from vgap_bot.batch import (  # noqa: E402
    find_file,
    normalize_client_passwords,
    read_turn_number,
    rst_files,
    run_command,
    tail,
    vpa_command,
    vpa_race_order,
)
from vgap_bot.rst import parse_rst  # noqa: E402
from vgap_bot.trn import align_turn_tokens  # noqa: E402
from vgap_host.master import create_universe  # noqa: E402
from vgap_host.phost import PhostEngine, PhostError  # noqa: E402

__all__ = [
    "ALL_RACES",
    "BOT_SEAT_INPUT_FILES",
    "DEFAULT_OUT_DIR",
    "DEFAULT_ROMQ",
    "DEFAULT_THEQ",
    "DEFAULT_WORK_DIR",
    "MatchConfig",
    "MatchContext",
    "MatchError",
    "SEAT_DRIVERS",
    "Seat",
    "THEQ_SEAT_INPUT_FILES",
    "align_collected_tokens",
    "archive_id",
    "archive_vpa_client",
    "MODE_ENV",
    "MODE_FIELDS",
    "PROGRESS_FORMAT",
    "collect_modes",
    "RunLog",
    "bot_version",
    "build_parser",
    "build_progress",
    "compress_races",
    "create_turns_archive",
    "estimate_eta",
    "format_duration",
    "format_progress",
    "init_game_from_template",
    "main",
    "match_id",
    "parse_extra_seat",
    "parse_extra_seats",
    "parse_races",
    "play_native_bot_seat",
    "play_theq_seat",
    "prepare_client",
    "read_modes",
    "reconcile_state",
    "replay_client_dir",
    "replay_turns",
    "romq_command",
    "romulus_command",
    "run_match",
    "save_initial_game_snapshot",
    "seat_plan",
    "seat_score_rows",
    "split_races",
    "stage_theq_game",
    "sync_client_game_data",
    "theq_command",
    "validate_archive_name",
    "validate_config",
    "VPA_MAX_GAME_PATH",
    "write_archive_analysis",
]

VERSION = "0.1"
STATE_VERSION = 1
ARCHIVE_FORMAT = 1

#: Schema of :func:`bot_version`; bump when what is hashed changes.
BOT_VERSION_FORMAT = 1


def bot_version(root: str | Path = ROOT) -> str:
    """SHA-256 of the bot source tree that played a match.

    ``match_id`` only encodes the match *configuration* (seed, turns,
    races, ship list), so two archives with the same id can come from
    different bot code.  This digest names the code: every file under
    ``vgap_bot/`` (the Python sources plus the shipped profiles) is hashed
    with its relative path, in sorted order, so a renamed or edited file
    changes the value and the result does not depend on the filesystem
    order.  Caches and byte-code are ignored.
    """
    base = Path(root) / "vgap_bot"
    digest = hashlib.sha256()
    digest.update(f"vgap-bot-version:{BOT_VERSION_FORMAT}\0".encode("ascii"))
    if not base.is_dir():
        return digest.hexdigest()
    files = [
        path
        for path in base.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix not in (".pyc", ".pyo")
    ]
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()

ALL_RACES: tuple[int, ...] = tuple(range(1, 12))
RACE_COUNT = len(ALL_RACES)

DEFAULT_WORK_DIR = Path(
    os.environ.get("VGAP_ARENA_WORK", "/mnt/vgap-arena-ram/vgap-arena")
)
DEFAULT_OUT_DIR = ROOT / "arena" / "matches"
DEFAULT_ROMULUS = (
    ROOT / "bots" / "tournament" / "romulus-native" / "run_romulus_native.sh"
)
#: The native The Q launcher.  It is developed separately; the arena only
#: builds the command line (or uses ``--theq-cmd``).
DEFAULT_THEQ = (
    ROOT / "bots" / "tournament" / "theq-native" / "run_theq_native.sh"
)
#: Native RomQ_bot launcher (arena builds the command line / uses --romq-cmd).
DEFAULT_ROMQ = (
    ROOT / "bots" / "tournament" / "romq-native" / "run_romq_native.sh"
)
#: Seat drivers understood by the arena.
SEAT_DRIVERS: tuple[str, ...] = ("mp", "romulus", "theq", "romq")
DEFAULT_VPA_DIR = ROOT / "VPA"

#: Example: ``[turn 042/100] mp=1234 rom=1100 Δ=+134 | ships 120/100 | 6.7s/turn ETA 06:30``
PROGRESS_FORMAT = (
    "[turn {turn:03d}/{turns}] mp={mp} {opp_label}={opp} Δ={delta:+d} | "
    "ships {mp_ships}/{opp_ships} | {seconds:.1f}s/turn ETA {eta}"
)

#: PHost messages that deserve a warning in the archive.  A Yellow Alert
#: deletes the player's commands just like a Red Alert, and a tow order with
#: different coordinates is exactly what caused it.
HOST_LOG_MARKERS = (
    "Red Alert",
    "Yellow Alert",
    "Turn ignored",
    "Invalid ship build",
    "without hulls",
    "same registered copy",
    "PHP Abyss",
    "Towing ship",
    "different coordinates",
)

#: A host warning that invalidates the whole match: PHost refused the turn
#: because two seats used one registered copy, so the result is not a game.
FATAL_HOST_MARKERS = ("same registered copy", "PHP Abyss")

#: Per-race mutable client files that must be removed before a clean replay.
_CLIENT_STATE_RE = re.compile(
    r"^(BDATA|CONTRL|CONTROL|GEN|MDATA|MESS|PDATA|SHIP|SHIPXY|TARGET|UTIL)"
    r"\d*\.(DAT|DIS)$",
    re.IGNORECASE,
)
_VPA_DB_RE = re.compile(r"^VPA.*\.DB$", re.IGNORECASE)
_PLAYER_FILE_RE = re.compile(r"^PLAYER\d+\.(RST|TRN)$", re.IGNORECASE)


class MatchError(RuntimeError):
    """A match cannot be created, resumed or advanced."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_races(value: str | int | list[int] | tuple[int, ...]) -> tuple[int, ...]:
    """Parse a race selection such as ``1-6,9`` into a sorted tuple.

    Accepts an int, a comma/space separated string with ranges, or an
    iterable of ints.  Every race must be in 1..11; duplicates collapse.
    """
    if isinstance(value, int):
        tokens = [str(value)]
    elif isinstance(value, str):
        value = re.sub(r"\s*-\s*", "-", value.strip())
        tokens = re.split(r"[,\s;]+", value)
    else:
        tokens = [str(item) for item in value]
    races: set[int] = set()
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            low_text, high_text = token.split("-", 1)
            try:
                low, high = int(low_text), int(high_text)
            except ValueError as exc:
                raise MatchError(f"bad race range {token!r}") from exc
            if low > high:
                raise MatchError(f"race range is reversed: {token!r}")
            races.update(range(low, high + 1))
        else:
            try:
                races.add(int(token))
            except ValueError as exc:
                raise MatchError(f"bad race number {token!r}") from exc
    if not races:
        raise MatchError("no races selected")
    bad = sorted(race for race in races if not 1 <= race <= RACE_COUNT)
    if bad:
        raise MatchError(f"races outside 1..{RACE_COUNT}: {bad}")
    return tuple(sorted(races))


def compress_races(races: tuple[int, ...] | list[int]) -> str:
    """``[1,2,3,5,6]`` -> ``1-3,5-6`` (used in the match id)."""
    ordered = sorted(set(int(race) for race in races))
    parts: list[str] = []
    start = previous = None
    for race in ordered:
        if start is None:
            start = previous = race
        elif race == previous + 1:
            previous = race
        else:
            parts.append(str(start) if start == previous else f"{start}-{previous}")
            start = previous = race
    if start is not None:
        parts.append(str(start) if start == previous else f"{start}-{previous}")
    return ",".join(parts)


def split_races(
    bot_races: tuple[int, ...] | list[int], opponent: str = "romulus"
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Split the eleven races into the ``mp`` seat and the opponent seat.

    The two sets are disjoint and their union is always 1..11.  Both seats
    must be non-empty: a match needs two players.  This is the legacy
    two-seat view; :func:`seat_plan` is the full model that also knows
    about extra seats.
    """
    if opponent not in ("romulus", "theq", "romq", "self"):
        raise MatchError(f"unknown opponent: {opponent!r}")
    mp = tuple(sorted(set(int(race) for race in bot_races)))
    if not mp:
        raise MatchError("bot races must not be empty")
    # In self-play one process can drive every race: there is no separate
    # opponent seat to leave races for.  Against Romulus/The Q the opponent
    # seat must stay non-empty (it cannot play zero races).
    if len(mp) >= RACE_COUNT and opponent != "self":
        raise MatchError(
            f"bot races must leave at least one race for the opponent, got {mp}"
        )
    bad = [race for race in mp if not 1 <= race <= RACE_COUNT]
    if bad:
        raise MatchError(f"races outside 1..{RACE_COUNT}: {bad}")
    opponent_races = tuple(race for race in ALL_RACES if race not in mp)
    return mp, opponent_races


@dataclass(frozen=True)
class Seat:
    """One player seat of a match: who plays it and which races it owns."""

    name: str
    driver: str
    races: tuple[int, ...]

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "driver": self.driver,
            "races": list(self.races),
        }


def parse_extra_seat(value: str) -> tuple[str, tuple[int, ...]]:
    """Parse ``DRIVER:RACES`` (``romulus:2,4`` or ``theq:6-9``).

    ``self`` is an alias for the ``mp`` driver, so a match can field a second
    copy of our bot as an extra seat.
    """
    if not isinstance(value, str) or ":" not in value:
        raise MatchError(f"extra seat must be DRIVER:RACES, got {value!r}")
    driver, _, races_text = value.partition(":")
    driver = driver.strip().lower()
    driver = {"self": "mp", "bot": "mp"}.get(driver, driver)
    if driver not in SEAT_DRIVERS:
        raise MatchError(
            f"unknown extra seat driver {driver!r} "
            f"(choose from {', '.join(SEAT_DRIVERS)})"
        )
    races = parse_races(races_text)
    return driver, races


def parse_extra_seats(
    values: tuple[str, ...] | list[str] | None,
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """Parse every ``--extra-seat`` value, keeping command-line order."""
    return tuple(parse_extra_seat(value) for value in (values or ()))


def seat_plan(config: MatchConfig) -> tuple[Seat, ...]:
    """The seats of a match: mp, the primary opponent and the extra seats.

    Every seat owns a non-empty set of races (except the legacy all-race
    self-play, where the primary opponent owns nothing), the sets are
    pairwise disjoint and together cover 1..11.  The primary opponent gets
    whatever mp and the extra seats leave over, so
    ``--opponent theq --bot-races 1-5`` puts The Q on races 6-11.
    """
    mp_races = parse_races(config.bot_races)
    extras = parse_extra_seats(config.extra_seats)
    mp_driver = getattr(config, "mp_driver", "mp")
    if mp_driver not in SEAT_DRIVERS:
        raise MatchError(
            f"unknown mp driver {mp_driver!r} (choose from mp, romulus, romq)"
        )
    primary_driver = mp_driver if config.opponent == "self" else config.opponent
    if primary_driver not in SEAT_DRIVERS:
        raise MatchError(
            f"unknown opponent {config.opponent!r} "
            f"(choose from {', '.join(SEAT_DRIVERS + ('self',))})"
        )
    primary_name = "opp" if config.opponent == "self" else config.opponent

    used = set(mp_races)
    names = {"mp", primary_name}
    extra_seats: list[Seat] = []
    for driver, races in extras:
        overlap = sorted(used & set(races))
        if overlap:
            raise MatchError(
                f"extra seat {driver}:{compress_races(races)} reuses race(s) "
                f"{overlap} already assigned"
            )
        used.update(races)
        base = driver
        name = base
        suffix = 2
        while name in names:
            name = f"{base}{suffix}"
            suffix += 1
        names.add(name)
        extra_seats.append(Seat(name=name, driver=driver, races=races))

    primary_races = tuple(race for race in ALL_RACES if race not in used)
    if not primary_races and (config.opponent != "self" or extras):
        raise MatchError(
            "the primary opponent seat has no races left; "
            "give it at least one race"
        )
    if not mp_races:
        raise MatchError("bot races must not be empty")

    seats = [
        Seat(name="mp", driver=mp_driver, races=mp_races),
        Seat(name=primary_name, driver=primary_driver, races=primary_races),
        *extra_seats,
    ]
    seen: set[int] = set()
    for seat in seats:
        overlap = seen & set(seat.races)
        if overlap:
            raise MatchError(
                f"race(s) {sorted(overlap)} assigned to more than one seat"
            )
        seen.update(seat.races)
    missing = sorted(set(ALL_RACES) - seen)
    if missing:
        raise MatchError(f"races without a seat: {missing}")
    return tuple(seats)


# ---------------------------------------------------------------------------
# Progress / ETA
# ---------------------------------------------------------------------------
def estimate_eta(elapsed: float, completed: int, total: int) -> float | None:
    """Linear ETA from the average turn time; ``None`` before the first turn."""
    if completed <= 0:
        return None
    per_turn = elapsed / completed
    return per_turn * max(0, total - completed)


def format_duration(seconds: float | None) -> str:
    """``390`` -> ``06:30``; hours are added only when needed."""
    if seconds is None:
        return "--:--"
    total = int(round(max(0.0, seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_progress(
    *,
    turn: int,
    turns: int,
    mp_score: int,
    opponent_score: int,
    mp_ships: int,
    opponent_ships: int,
    seconds_per_turn: float,
    eta: float | None,
    opponent_label: str = "rom",
) -> str:
    """The one-line progress report shown after every resolved turn."""
    return PROGRESS_FORMAT.format(
        turn=turn,
        turns=turns,
        mp=mp_score,
        opp_label=opponent_label,
        opp=opponent_score,
        delta=mp_score - opponent_score,
        mp_ships=mp_ships,
        opp_ships=opponent_ships,
        seconds=seconds_per_turn,
        eta=format_duration(eta),
    )


def _ships(scores: list[RaceScore], races: tuple[int, ...]) -> int:
    wanted = set(races)
    return sum(
        race.combat_ships + race.freighters
        for race in scores
        if race.race in wanted
    )


def seat_score_rows(
    scores: list[RaceScore], seats: tuple[Seat, ...] | list[Seat]
) -> list[dict]:
    """Per-seat score summary shared by progress.json and match.json."""
    rows: list[dict] = []
    for seat in seats:
        score = int(team_total(scores, seat.races)) if seat.races else 0
        rows.append(
            {
                "name": seat.name,
                "driver": seat.driver,
                "races": list(seat.races),
                "score": score,
                "per_race": (
                    round(score / len(seat.races), 2) if seat.races else 0
                ),
                "ships": _ships(scores, seat.races) if seat.races else 0,
            }
        )
    return rows


def build_progress(
    *,
    turn: int,
    turns: int,
    scores: list[RaceScore],
    mp_races: tuple[int, ...],
    opponent_races: tuple[int, ...],
    elapsed: float,
    opponent: str = "romulus",
    seats: list[dict] | None = None,
) -> dict:
    """Everything printed and stored in ``progress.json`` for one turn.

    ``mp``/``opponent`` keep the legacy two-team view (mp against everyone
    else); ``seats`` adds the per-seat scores of a multi-seat match.
    """
    mp_score = team_total(scores, mp_races)
    opponent_score = team_total(scores, opponent_races)
    per_turn = elapsed / turn if turn else 0.0
    eta = estimate_eta(elapsed, turn, turns)
    progress = {
        "turn": int(turn),
        "turns": int(turns),
        "mp": int(mp_score),
        "opponent": int(opponent_score),
        "delta": int(mp_score - opponent_score),
        "mp_ships": _ships(scores, mp_races),
        "opponent_ships": _ships(scores, opponent_races),
        "mp_races": list(mp_races),
        "opponent_races": list(opponent_races),
        "opponent_name": opponent,
        "elapsed": round(float(elapsed), 3),
        "seconds_per_turn": round(per_turn, 3),
        "eta": None if eta is None else round(eta, 3),
        "races": [race.as_dict() for race in scores],
        "updated": now_iso(),
    }
    if seats is not None:
        progress["seats"] = seats
    return progress


def _progress_line(progress: dict) -> str:
    labels = {"romulus": "rom", "theq": "theq", "romq": "romq"}
    return format_progress(
        turn=progress["turn"],
        turns=progress["turns"],
        mp_score=progress["mp"],
        opponent_score=progress["opponent"],
        mp_ships=progress["mp_ships"],
        opponent_ships=progress["opponent_ships"],
        seconds_per_turn=progress["seconds_per_turn"],
        eta=progress["eta"],
        opponent_label=labels.get(progress.get("opponent_name"), "opp"),
    )


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def write_json(path: str | Path, data: dict) -> None:
    """Write JSON atomically (temporary file + rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def read_json(path: str | Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def md5_file(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def file_fingerprints(directory: Path, names: list[str]) -> dict[str, str]:
    """md5 of ``pconfig.src`` and the ship/spec ``.DAT`` files."""
    result: dict[str, str] = {}
    for name in names:
        path = find_file(directory, name)
        if path is not None:
            result[path.name] = md5_file(path)
    return result


def clear_player_files(directory: Path, suffix: str) -> list[Path]:
    """Remove ``playerN.<suffix>`` files regardless of case."""
    removed: list[Path] = []
    pattern = re.compile(rf"^PLAYER\d+\.{suffix}$", re.IGNORECASE)
    if not directory.is_dir():
        return removed
    for entry in directory.iterdir():
        if entry.is_file() and pattern.match(entry.name):
            entry.unlink()
            removed.append(entry)
    return removed


def _rmtree(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def match_lock(directory: str | Path):
    """Exclusive, non-blocking lock for one match.

    The lock lives in the archive directory so every process that targets
    the same match id agrees on it, even when ``--work-dir`` differs.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ".lock"
    handle = path.open("a+", encoding="utf-8")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise MatchError(
                f"another process holds the match lock: {path}"
            ) from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        yield path
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass
class MatchConfig:
    seed: int = 1
    turns: int = 100
    bot_races: tuple[int, ...] = (1, 2, 3, 4, 5, 6)
    opponent: str = "romulus"
    #: Driver of the primary ``mp`` seat (``mp``, ``romulus`` or ``romq``).
    #: ``bot_races`` names this seat's races regardless of driver.
    mp_driver: str = "mp"
    #: Extra seats as ``DRIVER:RACES`` strings (``romulus:2,4`` or
    #: ``theq:6-9``); the primary opponent gets the remaining races.
    extra_seats: tuple[str, ...] = ()
    #: Series identifier of the run this match belongs to (sidebar "run").
    series_name: str | None = None
    #: Explicit archive directory name (the probe convention, e.g.
    #: ``17_dec_001_50t_early_romulus``).  ``None`` keeps :func:`match_id`;
    #: the scratch work directory is always keyed by the match id.
    archive_name: str | None = None
    shiplist: str | None = None
    work_dir: Path = DEFAULT_WORK_DIR
    out_dir: Path = DEFAULT_OUT_DIR
    romulus_cmd: str | None = None
    #: Override the The Q launcher; supports ``{game}``, ``{sandbox}`` and
    #: ``{fizz}`` placeholders like :func:`romulus_command`.
    theq_cmd: str | None = None
    #: Override the RomQ launcher; supports {game},{sandbox},{fizz} placeholders.
    romq_cmd: str | None = None
    #: Copy a fresh mastered+warm-up game directory here before turn 1.
    save_initial_game: Path | None = None
    #: Start from this prepared game directory (turn 1 RSTs) instead of mastering.
    init_from: Path | None = None
    vpa_replay: bool = True
    resume: bool = False
    force: bool = False
    bot_timeout: float = 300.0
    #: Workers of the bot seat's ``play-many`` call: 0 = auto
    #: (min(cpu_count, races)), 1 = sequential.  Not part of ``match_id``:
    #: the worker count changes speed, never the played result.
    bot_workers: int = 0
    romulus_timeout: float = 900.0
    theq_timeout: float = 900.0
    #: A fair arena start: one home world with its starbase, no ships.
    planets_per_race: int = 1
    ships_per_race: int = 0
    #: The default work directory must be a tmpfs mounted with ``noswap``.
    #: Explicit ``--work-dir`` values (tests, experiments) are not checked.
    require_ram_work: bool = False

    def as_dict(self) -> dict:
        data = {
            "seed": self.seed,
            "turns": self.turns,
            "bot_races": list(self.bot_races),
            "opponent": self.opponent,
            "series_name": self.series_name,
            "archive_name": self.archive_name,
            "shiplist": self.shiplist,
            "work_dir": str(self.work_dir),
            "out_dir": str(self.out_dir),
            "romulus_cmd": self.romulus_cmd,
            "vpa_replay": self.vpa_replay,
            "bot_workers": self.bot_workers,
        }
        # Optional fields stay out of the document when unused, so the saved
        # configuration of a plain two-seat match is byte-identical to the
        # one older archives carry.
        if self.mp_driver != "mp":
            data["mp_driver"] = self.mp_driver
        if self.extra_seats:
            data["extra_seats"] = list(self.extra_seats)
        if self.theq_cmd:
            data["theq_cmd"] = self.theq_cmd
        if self.romq_cmd:
            data["romq_cmd"] = self.romq_cmd
        if self.save_initial_game is not None:
            data["save_initial_game"] = str(self.save_initial_game)
        if self.init_from is not None:
            data["init_from"] = str(self.init_from)
        return data


def validate_config(config: MatchConfig, root: Path = ROOT) -> MatchConfig:
    """Reject impossible or dangerous configurations."""
    if isinstance(config.turns, bool) or not isinstance(config.turns, int):
        raise MatchError("turns must be an integer")
    if config.turns <= 0:
        raise MatchError(f"turns must be positive, got {config.turns}")
    if config.turns > 10000:
        raise MatchError(f"turns looks unreasonable: {config.turns}")
    if isinstance(config.seed, bool) or not isinstance(config.seed, int):
        raise MatchError("seed must be an integer")
    if config.seed < 0:
        raise MatchError(f"seed must not be negative, got {config.seed}")
    if config.opponent not in ("romulus", "theq", "romq", "self"):
        raise MatchError(
            f"opponent must be 'romulus', 'theq', 'romq' or 'self', "
            f"got {config.opponent!r}"
        )
    if config.mp_driver not in ("mp", "romulus", "romq"):
        raise MatchError(
            f"mp_driver must be 'mp', 'romulus' or 'romq', got {config.mp_driver!r}"
        )
    if config.opponent == "self" and config.mp_driver != "mp":
        raise MatchError(
            "opponent 'self' is only supported with the default mp driver"
        )
    if isinstance(config.bot_workers, bool) or not isinstance(
        config.bot_workers, int
    ):
        raise MatchError("bot_workers must be an integer")
    if config.bot_workers < 0:
        raise MatchError(
            f"bot_workers must be >= 0 (0 = auto), got {config.bot_workers}"
        )
    if config.theq_timeout <= 0:
        raise MatchError(
            f"theq_timeout must be positive, got {config.theq_timeout}"
        )
    if config.romulus_timeout <= 0:
        raise MatchError(
            f"romulus_timeout must be positive, got {config.romulus_timeout}"
        )
    races = parse_races(config.bot_races)
    # Validates the extra seats and the full 1..11 partition.
    config.extra_seats = tuple(
        f"{driver}:{compress_races(assigned)}"
        for driver, assigned in parse_extra_seats(config.extra_seats)
    )
    config.bot_races = races
    seat_plan(config)
    if config.archive_name is not None:
        config.archive_name = validate_archive_name(config.archive_name)
    if config.init_from is not None:
        config.init_from = Path(config.init_from).expanduser().resolve()
        if not config.init_from.is_dir():
            raise MatchError(f"--init-from directory does not exist: {config.init_from}")
    if config.save_initial_game is not None:
        config.save_initial_game = Path(config.save_initial_game).expanduser().resolve()

    work = Path(config.work_dir).expanduser().resolve()
    out = Path(config.out_dir).expanduser().resolve()
    for label, path in (("--work-dir", work), ("--out", out)):
        for forbidden in (root / "games", root / "clients"):
            forbidden = forbidden.resolve()
            if path == forbidden or forbidden in path.parents:
                raise MatchError(
                    f"{label} must not point inside {forbidden}: {path}"
                )
    config.work_dir = work
    config.out_dir = out
    config.bot_races = races
    if config.require_ram_work:
        _require_noswap_tmpfs(work)
    return config


def _mount_info(path: Path) -> tuple[str, set[str]]:
    """Filesystem type and options of the mount that contains *path*.

    ``/proc/self/mountinfo`` is authoritative and needs no extra tooling.
    The longest matching mount point wins, so a nested tmpfs is not hidden
    by its parent disk filesystem.
    """
    target = str(Path(path).resolve())
    best = ("", set(), -1)
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as handle:
            for line in handle:
                left, separator, right = line.partition(" - ")
                if not separator:
                    continue
                fields = left.split()
                if len(fields) < 6:
                    continue
                mount_point = fields[4].replace("\\040", " ")
                prefix = mount_point.rstrip("/") + "/"
                if target != mount_point and not target.startswith(prefix):
                    continue
                if len(mount_point) <= best[2]:
                    continue
                right_fields = right.split()
                fstype = right_fields[0] if right_fields else "unknown"
                options = set(fields[5].split(","))
                if len(right_fields) > 2:
                    options.update(right_fields[2].split(","))
                best = (fstype, options, len(mount_point))
    except OSError:
        return "", set()
    return best[0], best[1]


def _require_noswap_tmpfs(path: Path) -> None:
    """Fail unless *path* is on a tmpfs mounted with ``noswap``.

    The whole point of the arena work directory is to spare the SSD.  A
    plain tmpfs is allowed to page under memory pressure, so the default
    mount uses the Linux 6.4 ``noswap`` option.  Silently falling back to
    the project disk would defeat the guarantee, hence the hard error.
    """
    fstype, options = _mount_info(path)
    if fstype != "tmpfs":
        raise MatchError(
            f"work directory {path} is not on tmpfs "
            f"(found {fstype or 'unknown'}); mount the RAM disk first "
            "(see arena/README.md, scripts/setup_vgap_ram.sh)"
        )
    if "noswap" not in options:
        raise MatchError(
            f"tmpfs {path} is mounted without noswap; its pages may be "
            "written to the swap file. Remount the RAM disk with noswap "
            "(see arena/README.md, scripts/setup_vgap_ram.sh)"
        )


def match_id(config: MatchConfig) -> str:
    """Stable, readable id: same configuration -> same match directory."""
    shiplist = "std"
    if config.shiplist:
        shiplist = re.sub(r"[^a-z0-9._-]+", "-", config.shiplist.lower()).strip("-")
    identifier = (
        f"s{config.seed}-t{config.turns}-{config.opponent}"
        f"-r{compress_races(config.bot_races)}-{shiplist or 'std'}"
    )
    mp_driver = getattr(config, "mp_driver", "mp")
    if mp_driver != "mp":
        identifier += f"-mpd{mp_driver}"
    # Extra seats only extend the id when they are used, so the id (and the
    # work directory) of every existing two-seat match stays identical.
    extras = parse_extra_seats(config.extra_seats)
    if extras:
        identifier += "-x" + "+".join(
            f"{driver}-{compress_races(races)}" for driver, races in extras
        )
    return identifier


def validate_archive_name(name: str) -> str:
    """Reject an archive name that is not one safe path component.

    The archive name is user supplied (a probe name such as
    ``17_dec_001_50t_early_romulus``), so it must never be able to escape
    ``--out`` or collide with a parent/current directory.
    """
    if not isinstance(name, str):
        raise MatchError(
            f"archive name must be a string, got {type(name).__name__}"
        )
    if not name.strip():
        raise MatchError("archive name must not be empty")
    if name != name.strip():
        raise MatchError(
            f"archive name must not have surrounding whitespace: {name!r}"
        )
    if name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise MatchError(
            f"archive name must be a single path component: {name!r}"
        )
    if any(ord(char) < 32 for char in name):
        raise MatchError(
            f"archive name must not contain control characters: {name!r}"
        )
    return name


def archive_id(config: MatchConfig) -> str:
    """Directory name of the archive: explicit probe name or match id.

    ``archive_name`` only renames the durable archive; :func:`match_id` keeps
    naming the scratch work directory and the configuration identity, so two
    runs of the same configuration still find the same resume state.
    """
    if config.archive_name:
        return validate_archive_name(config.archive_name)
    return match_id(config)


# ---------------------------------------------------------------------------
# Environment modes recorded in match.json / panel.json
# ---------------------------------------------------------------------------
#: Rollout switches the arena process passes to the bot subprocesses.  They
#: are not part of ``match_id`` (two A/B arms use the same seeds), so without
#: this snapshot an ``off``/``enforce`` comparison cannot be reproduced from
#: the archive alone.  Keys are the JSON ``modes`` fields; values are the
#: environment variables read at match/panel time.
MODE_ENV: dict[str, str] = {
    "intent": "VGAP_INTENT_MODE",
    "playbook": "VGAP_PLAYBOOK_MODE",
    "playbook_bundle": "VGAP_PLAYBOOK_BUNDLE",
    "playbook_targets": "VGAP_PLAYBOOK_TARGETS",
    "playbook_rules": "VGAP_PLAYBOOK_RULES",
}
MODE_FIELDS: tuple[str, ...] = tuple(MODE_ENV)


def _mode_tokens(value: str) -> str:
    """Comma/semicolon list -> sorted, unique, comma-joined tokens."""
    tokens = {
        token.strip()
        for token in value.replace(";", ",").split(",")
        if token.strip()
    }
    return ",".join(sorted(tokens))


def collect_modes(env=None) -> dict[str, str]:
    """JSON-safe snapshot of the rollout environment.

    Unset/blank variables become ``""`` (the effective default is ``off``).
    Mode names are lower-cased, a bundle is reduced to its basename and the
    target/rule filters to a sorted token list, so two runs with the same
    selection produce byte-identical metadata.  ``env`` defaults to
    ``os.environ``; passing a mapping makes the snapshot testable.
    """
    source = os.environ if env is None else env
    modes: dict[str, str] = {}
    for key, variable in MODE_ENV.items():
        raw = source.get(variable)
        text = "" if raw is None else str(raw).strip()
        if key in ("intent", "playbook"):
            text = text.lower()
        elif key == "playbook_bundle" and text:
            text = Path(text).name or text
        elif key in ("playbook_targets", "playbook_rules"):
            text = _mode_tokens(text)
        modes[key] = text
    return modes


def read_modes(document: dict | None) -> dict[str, str]:
    """The ``modes`` of a match/panel document; old documents read empty."""
    saved = (document or {}).get("modes")
    if not isinstance(saved, dict):
        return {key: "" for key in MODE_FIELDS}
    result: dict[str, str] = {}
    for key in MODE_FIELDS:
        value = saved.get(key)
        result[key] = "" if value is None else str(value)
    return result


@dataclass
class MatchContext:
    config: MatchConfig
    match_id: str
    work: Path
    archive: Path
    game: Path
    turns_dir: Path
    logs_dir: Path
    sandboxes: Path
    state_path: Path
    progress_path: Path
    fizz: Path
    client_template: Path | None
    vpa_dir: Path
    #: Rollout env captured when the match context is created; written to
    #: match.json at the end even if the environment changes later on.
    modes: dict[str, str] = field(default_factory=collect_modes)

    @property
    def vpa_bin(self) -> Path:
        return self.vpa_dir / "VPA"

    @property
    def mp_races(self) -> tuple[int, ...]:
        return split_races(self.config.bot_races, self.config.opponent)[0]

    @property
    def opponent_races(self) -> tuple[int, ...]:
        return split_races(self.config.bot_races, self.config.opponent)[1]

    @property
    def seats(self) -> tuple[Seat, ...]:
        """Every seat of the match (mp, primary opponent, extra seats)."""
        return seat_plan(self.config)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
class RunLog:
    """Timestamped log to stdout and an optional file."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self._handle = None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self.path.open("a", encoding="utf-8")

    def log(self, message: str) -> None:
        line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
        print(line, flush=True)
        if self._handle is not None:
            self._handle.write(line + "\n")
            self._handle.flush()

    __call__ = log

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
def new_state(context: MatchContext) -> dict:
    return {
        "version": STATE_VERSION,
        "match_id": context.match_id,
        "config": context.config.as_dict(),
        "started": now_iso(),
        "updated": now_iso(),
        "completed": 0,
        "elapsed": 0.0,
        "history": [],
        "errors": [],
        "warnings": [],
    }


def reconcile_state(state: dict, actual_turn: int, turns: int) -> tuple[dict, list[str]]:
    """Make the saved state agree with the game directory.

    ``actual_turn`` is ``nextturn.hst`` (the turn that will be played next).
    A crash between PHost and the state update can leave the game one or more
    turns ahead; that is accepted with a warning (the missing turn archives
    cannot be reconstructed).  A game *behind* the state is an error.
    """
    warnings: list[str] = []
    state = dict(state)
    completed = int(state.get("completed", 0))
    expected = completed + 1
    if actual_turn == expected:
        pass
    elif actual_turn > expected:
        gap = actual_turn - expected
        warnings.append(
            f"game is {gap} turn(s) ahead of the saved state "
            f"({completed} completed, next turn {actual_turn}); "
            "history/elapsed for the missing turn(s) cannot be reconstructed"
        )
        completed = min(actual_turn - 1, turns)
    else:
        raise MatchError(
            f"game directory is behind the saved state: next turn "
            f"{actual_turn}, state expects {expected}"
        )
    state["completed"] = completed
    return state, warnings


def append_error(state: dict, message: str, *, turn: int | None = None) -> None:
    state.setdefault("errors", []).append(
        {"turn": turn, "at": now_iso(), "message": message}
    )
    if len(state["errors"]) > 500:
        del state["errors"][:-500]


def append_warning(state: dict, message: str, *, turn: int | None = None) -> None:
    state.setdefault("warnings", []).append(
        {"turn": turn, "at": now_iso(), "message": message}
    )
    if len(state["warnings"]) > 500:
        del state["warnings"][:-500]


# ---------------------------------------------------------------------------
# Scoring snapshot
# ---------------------------------------------------------------------------
def snapshot_from_game(
    game_dir: str | Path, names: list[str] | None = None
) -> tuple[list[RaceScore], int]:
    """Read the eleven race scores from any RST in the game directory."""
    sources = rst_files(game_dir)
    if not sources:
        raise MatchError(f"no playerN.rst in {game_dir}")
    race = 1 if 1 in sources else min(sources)
    rst = parse_rst(sources[race])
    return scores_from_rst(rst, names), rst.general.turn


# ---------------------------------------------------------------------------
# Commands for the two seats
# ---------------------------------------------------------------------------
def romulus_command(
    config: MatchConfig,
    staging: Path,
    sandbox: Path,
    fizz: Path | None = None,
) -> list[str]:
    """Build the Romulus invocation.

    ``--romulus-cmd`` may use the ``{game}``, ``{sandbox}`` and ``{fizz}``
    placeholders, which keeps a mocked launcher (tests, a future native
    build) independent of the directory layout.
    """
    if config.romulus_cmd:
        parts = shlex.split(config.romulus_cmd)
        replacements = {
            "{game}": str(staging),
            "{sandbox}": str(sandbox),
            "{fizz}": str(fizz) if fizz is not None else "",
        }
        for key, value in replacements.items():
            parts = [part.replace(key, value) for part in parts]
        return parts
    return [
        str(DEFAULT_ROMULUS),
        "-g",
        str(staging),
        "-s",
        str(sandbox),
        "-k",
    ]


def romq_command(
    config: MatchConfig,
    staging: Path,
    sandbox: Path,
    fizz: Path | None = None,
) -> list[str]:
    """Build the RomQ native invocation (same interface as Romulus)."""
    if config.romq_cmd:
        parts = shlex.split(config.romq_cmd)
        replacements = {
            "{game}": str(staging),
            "{sandbox}": str(sandbox),
            "{fizz}": str(fizz) if fizz is not None else "",
        }
        for key, value in replacements.items():
            parts = [part.replace(key, value) for part in parts]
        return parts
    return [
        str(DEFAULT_ROMQ),
        "-g",
        str(staging),
        "-s",
        str(sandbox),
        "-k",
    ]


def native_seat_command(
    config: MatchConfig,
    driver: str,
    staging: Path,
    sandbox: Path,
    fizz: Path | None = None,
) -> list[str]:
    if driver == "romulus":
        return romulus_command(config, staging, sandbox, fizz)
    if driver == "romq":
        return romq_command(config, staging, sandbox, fizz)
    raise MatchError(f"no native command for driver {driver!r}")


def _bot_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


#: Optional game-directory inputs the bot reads from the RST's own directory
#: (``vgap_bot.PlayerBot.plan``): the five ship-list DATs plus ``hullfunc.txt``
#: drive ``shiplist_from``, ``pconfig.src`` drives the MaxPlanetaryIncome cap.
#: ``xyplan.dat`` is not optional: planet coordinates are not in the RST.
BOT_SEAT_INPUT_FILES = (
    "pconfig.src",
    "hullspec.dat",
    "truehull.dat",
    "engspec.dat",
    "beamspec.dat",
    "torpspec.dat",
    "hullfunc.txt",
)

#: Host-side data The Q reads (or rewrites) in its game directory.  The
#: staging copy is refreshed every turn; the persistent QM state lives in the
#: seat's work directory instead.
THEQ_SEAT_INPUT_FILES = (
    "pdata.hst",
    "bdata.hst",
    "ship.hst",
    "mines.hst",
    "xyplan.dat",
    "xyplan.hst",
    "race.nm",
    "planet.nm",
    "grey.hst",
    "hconfig.hst",
    "nextturn.hst",
    "lastturn.hst",
    "gen.hst",
    "hullspec.dat",
    "engspec.dat",
    "beamspec.dat",
    "torpspec.dat",
    "truehull.dat",
    "hullfunc.txt",
    "pconfig.src",
)


def stage_rst(game_dir: Path, target: Path, races: tuple[int, ...]) -> list[int]:
    """Copy the given races' RSTs and the bot's game-dir inputs to a sandbox.

    A proper seat hands the bot an RST next to the game files it reads:
    ``xyplan.dat`` (planet coordinates), the ship-list DATs and ``pconfig.src``
    (see :data:`BOT_SEAT_INPUT_FILES`).  Staging only the RST left the arena
    seat blind -- no map at all until FIX-101 taught the bot to hunt for
    ``xyplan.dat`` in ancestor directories -- and silently on the built-in
    ship list / default income cap.  ``xyplan.dat`` is therefore required
    (same error as the Romulus seat); the optional inputs are copied when the
    game has them, so a missing one behaves exactly like a proper seat
    without it.  Only the staged copies are overwritten: bot state written
    next to the RST (the expansion route book) survives between turns.
    """
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob("player*.rst"):
        old.unlink()
    xyplan = find_file(game_dir, "xyplan.dat")
    if xyplan is None:
        raise MatchError(f"missing xyplan.dat in {game_dir}")
    staged: list[int] = []
    for race in races:
        source = find_file(game_dir, f"player{race}.rst")
        if source is None:
            raise MatchError(f"missing RST for race {race} in {game_dir}")
        shutil.copy2(source, target / f"player{race}.rst")
        staged.append(race)
    shutil.copy2(xyplan, target / "xyplan.dat")
    for name in BOT_SEAT_INPUT_FILES:
        source = find_file(game_dir, name)
        if source is not None:
            shutil.copy2(source, target / name)
    return staged


def play_bot_seat(
    context: MatchContext,
    races: tuple[int, ...],
    seat_dir: Path,
    turn: int,
    log,
    *,
    label: str = "mp",
    run_command_fn=run_command,
) -> float:
    """Play one seat with the vgap_bot CLI; return the elapsed seconds."""
    in_dir = seat_dir / "in"
    out_dir = seat_dir / "out"
    decisions = seat_dir / "decisions" / f"turn{turn:03d}"
    out_dir.mkdir(parents=True, exist_ok=True)
    decisions.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("player*.trn"):
        old.unlink()
    staged = stage_rst(context.game, in_dir, races)
    workers = context.config.bot_workers
    log(
        f"  {label} seat races {staged}: play-many "
        f"(workers={workers or 'auto'})"
    )
    started = time.monotonic()
    # One bot process per seat/turn instead of one per race: it imports the
    # bot once and runs the races in a forked pool (or sequentially).
    command = [
        sys.executable,
        "-m",
        "vgap_bot",
        "play-many",
        "--in-dir",
        str(in_dir),
        "--out-dir",
        str(out_dir),
        "--races",
        ",".join(str(race) for race in staged),
        "--decisions-dir",
        str(decisions),
    ]
    if context.fizz is not None:
        command += ["--fizz", str(context.fizz)]
    if workers:
        command += ["--workers", str(workers)]
    # FIX-03: tell the bot its team.  Every race of the seat gets the whole
    # team composition; the bot drops its own race.  In all-race self-play
    # every race is its own player ("all against all"), so there is no team
    # to pass.
    if len(races) < RACE_COUNT:
        command += ["--allies", ",".join(str(race) for race in races)]
    code, output, seconds = run_command_fn(
        command,
        cwd=ROOT,
        env=_bot_env(),
        timeout=context.config.bot_timeout,
    )
    for line in (output or "").splitlines():
        if line.strip():
            log(f"    {line.strip()}")
    if code != 0:
        raise MatchError(
            f"vgap_bot play-many failed for races {list(staged)} "
            f"(rc={code}, {seconds:.1f}s):\n{tail(output, 8)}"
        )
    log(f"  {label} seat: rc=0 ({seconds:.2f}s)")
    return time.monotonic() - started


def play_native_bot_seat(
    context: MatchContext,
    seat_name: str,
    driver: str,
    races: tuple[int, ...],
    turn: int,
    log,
    *,
    run_command_fn=run_command,
) -> float:
    """Play one native bot seat (romulus/romq) via its wrapper.

    Staging is recreated each turn (only this seat's RSTs + xyplan.dat). The
    persistent work directory keeps -k state and receives produced TRNs.
    """
    seat = context.sandboxes / seat_name
    staging = seat / "game"
    sandbox = seat / "work"
    _rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    sandbox.mkdir(parents=True, exist_ok=True)
    # Do not clean sandbox/work: wrappers use -k and may keep state.
    for race in races:
        source = find_file(context.game, f"player{race}.rst")
        if source is None:
            raise MatchError(f"missing RST for race {race} in {context.game}")
        shutil.copy2(source, staging / f"player{race}.rst")
    xyplan = find_file(context.game, "xyplan.dat")
    if xyplan is None:
        raise MatchError(f"missing xyplan.dat in {context.game}")
    shutil.copy2(xyplan, staging / "xyplan.dat")

    command = native_seat_command(context.config, driver, staging, sandbox, context.fizz)
    timeout = context.config.romulus_timeout
    if driver == "romq" and getattr(context.config, "romq_timeout", None):
        timeout = context.config.romq_timeout
    log(f"  {seat_name} seat races {list(races)}: {' '.join(command)}")
    started = time.monotonic()
    code, output, seconds = run_command_fn(
        command,
        cwd=ROOT,
        timeout=timeout,
    )
    context.logs_dir.mkdir(parents=True, exist_ok=True)
    (context.logs_dir / f"{seat_name}-turn{turn:03d}.log").write_text(
        output or "", encoding="utf-8", errors="replace"
    )
    if code != 0:
        label = "Romulus" if driver == "romulus" else "RomQ"
        raise MatchError(
            f"{label} ({seat_name}) failed (rc={code}, {seconds:.1f}s):\n"
            f"{tail(output, 12)}"
        )
    log(f"  {seat_name}: rc=0 ({seconds:.2f}s)")
    return time.monotonic() - started


def play_romulus_seat(
    context: MatchContext,
    turn: int,
    log,
    *,
    races: tuple[int, ...] | None = None,
    seat_name: str = "romulus",
    run_command_fn=run_command,
) -> float:
    """Play one Romulus seat inside DOSBox; returns the elapsed seconds."""
    races = context.opponent_races if races is None else races
    return play_native_bot_seat(
        context,
        seat_name,
        "romulus",
        tuple(races),
        turn,
        log,
        run_command_fn=run_command_fn,
    )


def theq_command(
    config: MatchConfig,
    staging: Path,
    sandbox: Path,
    fizz: Path | None = None,
    races: tuple[int, ...] | list[int] = (),
) -> list[str]:
    """Build the native The Q invocation.

    ``races`` is the list of races this seat owns; the runner needs it to
    know which players to play (staging contains every RST).  ``--theq-cmd``
    may use the ``{game}``, ``{sandbox}``, ``{fizz}`` and ``{races}``
    placeholders (like :func:`romulus_command`, plus the race list), so tests
    and alternative native builds can point at a mock launcher.
    """
    race_list = ",".join(str(int(race)) for race in races)
    if config.theq_cmd:
        parts = shlex.split(config.theq_cmd)
        replacements = {
            "{game}": str(staging),
            "{sandbox}": str(sandbox),
            "{fizz}": str(fizz) if fizz is not None else "",
            "{races}": race_list,
        }
        for key, value in replacements.items():
            parts = [part.replace(key, value) for part in parts]
        return parts
    return [
        str(DEFAULT_THEQ),
        "-g",
        str(staging),
        "-s",
        str(sandbox),
        "-k",
        "-r",
        race_list,
    ] + (["-f", str(fizz)] if fizz is not None else [])


def stage_theq_game(game_dir: Path, staging: Path) -> dict:
    """Refresh the staging copy The Q reads; return what was staged.

    The staging directory is recreated every turn, so nothing from the
    previous turn (above all an old ``playerN.trn``) leaks into the next run.
    Host data files are copied under their canonical lower-case name -- the
    native runner is expected to look files up case-insensitively, like
    PHost.  The persistent QM state is kept in the work directory instead.
    """
    game_dir = Path(game_dir)
    _rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    rsts: list[int] = []
    for race, source in sorted(rst_files(game_dir).items()):
        shutil.copy2(source, staging / f"player{race}.rst")
        rsts.append(race)
    trns: list[int] = []
    if game_dir.is_dir():
        for entry in sorted(game_dir.iterdir()):
            match = _PLAYER_FILE_RE.match(entry.name)
            if not (entry.is_file() and match and entry.suffix.lower() == ".trn"):
                continue
            race = int(re.search(r"\d+", entry.name).group())
            shutil.copy2(entry, staging / f"player{race}.trn")
            trns.append(race)
    missing: list[str] = []
    for name in THEQ_SEAT_INPUT_FILES:
        source = find_file(game_dir, name)
        if source is None:
            missing.append(name)
            continue
        shutil.copy2(source, staging / name.lower())
    config_dir = game_dir / "config"
    if config_dir.is_dir():
        shutil.copytree(config_dir, staging / "config", dirs_exist_ok=True)
    return {"rst": rsts, "trn": trns, "missing": missing}


def play_theq_seat(
    context: MatchContext,
    seat_name: str,
    races: tuple[int, ...],
    turn: int,
    log,
    run_command_fn=run_command,
) -> float:
    """Play one The Q seat; returns the elapsed seconds.

    The Q is a host-side program: it reads the host data (``*.hst``) and keeps
    its memory in ``playerN.qm`` between turns.  Every turn gets a fresh
    staging copy while the work directory (QM state) persists (``-k``).
    """
    seat = context.sandboxes / seat_name
    staging = seat / "game"
    workdir = seat / "work"
    workdir.mkdir(parents=True, exist_ok=True)
    staged = stage_theq_game(context.game, staging)
    # A TRN left over from the previous turn must never be collected as this
    # turn's output.
    clear_player_files(workdir, "trn")
    if staged["missing"]:
        log(
            f"  {seat_name}: missing host inputs "
            f"{', '.join(staged['missing'])}"
        )
    command = theq_command(
        context.config, staging, workdir, context.fizz, races
    )
    log(f"  {seat_name} seat races {list(races)}: {' '.join(command)}")
    started = time.monotonic()
    code, output, seconds = run_command_fn(
        command,
        cwd=ROOT,
        timeout=context.config.theq_timeout,
    )
    context.logs_dir.mkdir(parents=True, exist_ok=True)
    (context.logs_dir / f"{seat_name}-turn{turn:03d}.log").write_text(
        output or "", encoding="utf-8", errors="replace"
    )
    if code != 0:
        raise MatchError(
            f"The Q ({seat_name}) failed (rc={code}, {seconds:.1f}s):\n"
            f"{tail(output, 12)}"
        )
    log(f"  {seat_name}: rc=0 ({seconds:.2f}s)")
    return time.monotonic() - started


def collect_trn(source: Path, game_dir: Path, races: tuple[int, ...]) -> list[int]:
    """Copy ``playerN.trn`` from a seat sandbox into the game directory."""
    collected: list[int] = []
    for race in races:
        trn = find_file(source, f"player{race}.trn")
        if trn is None:
            raise MatchError(f"seat produced no TRN for race {race} in {source}")
        shutil.copy2(trn, game_dir / f"player{race}.trn")
        collected.append(race)
    return collected


def align_collected_tokens(
    game_dir: Path, races: tuple[int, ...], log
) -> int:
    """Give every collected TRN of this turn the same footer token.

    PHost silently skips the whole ship-movement phase when the 44-byte
    footer tokens of the submitted TRNs differ.  The two arena seats
    produce different tokens (the bot writes a zero token, Romulus
    writes its own token per player), so assembling their TRNs into one
    game directory without alignment froze every ship of every race
    while cargo transfers and builds still applied (seed 201, race 9
    ship 18: warp 7/8 with a waypoint for 40 turns, never moving).
    Aligning the tokens here -- the assembly step that mixes the seats
    -- is the staging fix; a single-producer game already shares one
    token and is returned unchanged.
    """
    paths = [game_dir / f"player{race}.trn" for race in races]
    rewritten = align_turn_tokens(paths)
    if rewritten:
        log(
            f"  aligned footer tokens of {rewritten}/{len(paths)} TRN(s) "
            "so PHost moves ships this turn"
        )
    return rewritten


# ---------------------------------------------------------------------------
# Turn archive
# ---------------------------------------------------------------------------
def save_turn_inputs(
    context: MatchContext,
    turn: int,
    races: tuple[int, ...],
    *,
    overwrite_stale: bool = False,
) -> Path:
    """Save the RSTs and TRNs of one turn to ``turns/tNNN/`` atomically.

    A finished turn is never overwritten.  ``overwrite_stale`` is used on
    resume for a turn directory that belongs to an interrupted attempt
    (turn > completed), which is discarded and written again.
    """
    turn_dir = context.turns_dir / f"t{turn:03d}"
    if turn_dir.exists():
        if not overwrite_stale:
            return turn_dir
        shutil.rmtree(turn_dir)
    temporary = turn_dir.with_name(turn_dir.name + ".tmp")
    if temporary.exists():
        shutil.rmtree(temporary)
    (temporary / "rst").mkdir(parents=True)
    (temporary / "trn").mkdir(parents=True)
    for race in races:
        rst = find_file(context.game, f"player{race}.rst")
        if rst is not None:
            shutil.copy2(rst, temporary / "rst" / f"player{race}.rst")
        trn = find_file(context.game, f"player{race}.trn")
        if trn is not None:
            shutil.copy2(trn, temporary / "trn" / f"player{race}.trn")
    temporary.rename(turn_dir)
    return turn_dir


def save_final_rst(context: MatchContext) -> Path:
    # Deliberately outside turns/: the archive stores it as a sibling of the
    # turn directories instead of duplicating it inside them.
    target = context.work / "final-rst"
    target.mkdir(parents=True, exist_ok=True)
    sources = rst_files(context.game)
    for race, source in sorted(sources.items()):
        destination = target / f"player{race}.rst"
        if not destination.exists():
            shutil.copy2(source, destination)
    return target


def create_turns_archive(turns_dir: Path, destination: Path) -> Path:
    """Compress the saved turns into ``turns.tar.gz``.

    The final RSTs are the last turn's ``turns/tNNN/rst`` files, so they are
    not stored twice.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with tarfile.open(temporary, "w:gz") as archive:
        if turns_dir.is_dir():
            archive.add(turns_dir, arcname="turns")
    temporary.replace(destination)
    return destination


def create_tree_archive(
    trees: dict[str, Path], destination: Path
) -> Path:
    """Compress several directories into one tar.gz (built on RAM)."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with tarfile.open(temporary, "w:gz") as archive:
        for arcname, source in trees.items():
            if source is not None and Path(source).is_dir():
                archive.add(source, arcname=arcname)
    temporary.replace(destination)
    return destination


def scan_host_log(text: str) -> list[str]:
    """Return the suspicious PHost lines of one host.log chunk."""
    findings: list[str] = []
    seen: set[str] = set()
    for line in (text or "").splitlines():
        lowered = line.lower()
        marker = next((m for m in HOST_LOG_MARKERS if m.lower() in lowered), None)
        if marker is None:
            continue
        stripped = line.strip()
        if stripped in seen:
            continue
        seen.add(stripped)
        findings.append(stripped)
    return findings


def fatal_host_finding(finding: str) -> bool:
    """True for a host warning that makes the whole match invalid."""
    lowered = finding.lower()
    return any(marker.lower() in lowered for marker in FATAL_HOST_MARKERS)


# ---------------------------------------------------------------------------
# VPA replay
# ---------------------------------------------------------------------------
def client_template() -> Path:
    """Find a client directory to copy for the VPA replay.

    ``VGAP_ARENA_CLIENT`` wins; otherwise the first client under the
    workspace ``clients_root`` that has a ``FIZZ.BIN``.  The directory is
    only ever read, never modified.
    """
    override = os.environ.get("VGAP_ARENA_CLIENT")
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_dir():
            raise MatchError(f"VGAP_ARENA_CLIENT is not a directory: {path}")
        return path
    from vgap_host.workspace import load_workspace

    root = load_workspace().clients_root
    if root.is_dir():
        for candidate in sorted(root.iterdir()):
            if candidate.is_dir() and find_file(candidate, "FIZZ.BIN") is not None:
                return candidate.resolve()
    raise MatchError(
        f"no VPA client template with FIZZ.BIN found under {root}; "
        "set VGAP_ARENA_CLIENT"
    )


def fizz_path() -> Path:
    """Locate ``FIZZ.BIN`` (client registration data used to sign TRNs).

    ``VGAP_ARENA_FIZZ`` wins; otherwise it is read from the client template.
    The file is only read, never changed.
    """
    override = os.environ.get("VGAP_ARENA_FIZZ")
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_file():
            raise MatchError(f"VGAP_ARENA_FIZZ is not a file: {path}")
        return path
    template = client_template()
    fizz = find_file(template, "FIZZ.BIN")
    if fizz is None:  # pragma: no cover - client_template guarantees it
        raise MatchError(f"FIZZ.BIN not found in client template {template}")
    return fizz


#: VPA refuses game directories longer than this many characters (and exits
#: with code 0, writing nothing at all).  The arena match id is long, so the
#: replay client never lives under ``<match-id>/client``.
VPA_MAX_GAME_PATH = 66

#: Static files VPA reads from the game directory (verified with strace).
#: The client template carries copies from a different game, so they must be
#: replaced by this universe's files -- above all XYPLAN.DAT: with a foreign
#: map the client draws planets in one place and ships in another.
VPA_GAME_FILES = (
    "xyplan.dat",
    "planet.nm",
    "race.nm",
    "storm.nm",
    "hullspec.dat",
    "beamspec.dat",
    "engspec.dat",
    "torpspec.dat",
    "truehull.dat",
    "hullfunc.txt",
    "pconfig.src",
)


def sync_client_game_data(game: Path, client: Path) -> list[str]:
    """Copy this universe's static files over the client template's copies.

    Files are matched case-insensitively on both sides and overwritten under
    the name the client already uses (VPA asks for ``XYPLAN.DAT`` in upper
    case); a file the client does not have is added under its game name.
    Returns the list of replaced names.
    """
    copied: list[str] = []
    for name in VPA_GAME_FILES:
        source = find_file(game, name)
        if source is None:
            continue
        target = find_file(client, name)
        if target is None:
            target = Path(client) / source.name
        shutil.copy2(source, target)
        copied.append(name)
    return copied


def replay_client_dir(work_dir: str | Path, identifier: str) -> Path:
    """A short, unique directory for the VPA replay client.

    VPA silently does nothing when the game directory is longer than
    :data:`VPA_MAX_GAME_PATH` characters, and the RAM work path plus a match
    id plus ``/client`` easily exceeds it.  The replay client therefore
    lives next to the match directory under a short name hashed from the
    (unique) match id.
    """
    digest = hashlib.sha1(str(identifier).encode("utf-8")).hexdigest()[:10]
    return Path(work_dir) / f"vpa-{digest}"


def prepare_client(template: Path, destination: Path) -> Path:
    """Copy a client and strip every piece of previous game state."""
    destination = Path(destination)
    _rmtree(destination)
    shutil.copytree(template, destination)
    for entry in list(destination.iterdir()):
        if entry.is_dir() and entry.name.upper() == "TRN-SNAPSHOT":
            shutil.rmtree(entry)
            continue
        if not entry.is_file():
            continue
        if (
            _VPA_DB_RE.match(entry.name)
            or _PLAYER_FILE_RE.match(entry.name)
            or _CLIENT_STATE_RE.match(entry.name)
        ):
            entry.unlink()
    return destination


def _client_file(directory: Path, name: str) -> Path | None:
    return find_file(directory, name)


#: RST header: little-endian 32-bit 1-based offset of the general section.
_RST_GENERAL_POINTER = 24
#: VPA ``TimeStamp``: 18 characters, ``MM-DD-YYYYHH:MM:SS``.
_VPA_STAMP_SIZE = 18
_VPA_STAMP_FORMAT = "%m-%d-%Y%H:%M:%S"


def _rst_stamp(path: Path) -> bytes | None:
    """Read the 18-byte host stamp from an RST (``None`` when malformed)."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if len(data) < _RST_GENERAL_POINTER + 4:
        return None
    offset = struct.unpack_from("<I", data, _RST_GENERAL_POINTER)[0] - 1
    if offset < 0 or offset + _VPA_STAMP_SIZE > len(data):
        return None
    return data[offset : offset + _VPA_STAMP_SIZE]


def _set_rst_stamp(path: Path, stamp: bytes) -> bool:
    """Overwrite the host stamp of an RST copy; return whether it changed."""
    path = Path(path)
    try:
        data = bytearray(path.read_bytes())
    except OSError:
        return False
    if len(data) < _RST_GENERAL_POINTER + 4:
        return False
    offset = struct.unpack_from("<I", data, _RST_GENERAL_POINTER)[0] - 1
    if offset < 0 or offset + _VPA_STAMP_SIZE > len(data):
        return False
    new = bytes(stamp[:_VPA_STAMP_SIZE]).ljust(_VPA_STAMP_SIZE, b"\x00")
    old = bytes(data[offset : offset + _VPA_STAMP_SIZE])
    if old == new:
        return False
    data[offset : offset + _VPA_STAMP_SIZE] = new
    try:
        path.write_bytes(data)
    except OSError:
        return False
    return True


def _gen_stamp(path: Path) -> bytes | None:
    """Read the 18-byte VPA timestamp from the start of a GEN file."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if len(data) < _VPA_STAMP_SIZE:
        return None
    stamp = bytes(data[:_VPA_STAMP_SIZE])
    try:
        datetime.strptime(stamp.decode("ascii"), _VPA_STAMP_FORMAT)
    except (UnicodeDecodeError, ValueError):
        return None
    return stamp


def _prepare_rst_for_vpa(client_dir: Path, race: int) -> dict[str, bool]:
    """Normalize one race's RST/GEN for VPA and align RST stamp to GEN.

    Idempotent. Missing/invalid/malformed files are skipped without raising.
    """
    changed = {"rst_stamp": False, "password": False}
    gen = _client_file(client_dir, f"GEN{race}.DAT")
    rst = _client_file(client_dir, f"player{race}.rst")
    if gen is not None and rst is not None:
        gen_stamp = _gen_stamp(gen)
        rst_stamp = _rst_stamp(rst)
        if (
            gen_stamp is not None
            and rst_stamp is not None
            and rst_stamp != gen_stamp
        ):
            changed["rst_stamp"] = _set_rst_stamp(rst, gen_stamp)
    # Normalize both RST and GEN (idempotent, no-op when already clean).
    before_rst = rst.read_bytes() if rst is not None and rst.is_file() else None
    before_gen = gen.read_bytes() if gen is not None and gen.is_file() else None
    try:
        normalize_client_passwords(client_dir, race)
    except OSError:
        # Best effort: malformed/unreadable files must not break archive/open.
        pass
    rst_after = _client_file(client_dir, f"player{race}.rst")
    gen_after = _client_file(client_dir, f"GEN{race}.DAT")
    after_rst = (
        rst_after.read_bytes()
        if rst_after is not None and rst_after.is_file()
        else None
    )
    after_gen = (
        gen_after.read_bytes()
        if gen_after is not None and gen_after.is_file()
        else None
    )
    changed["password"] = (before_rst != after_rst) or (before_gen != after_gen)
    return changed


def prepare_vpa_dir(
    client_dir: str | Path, *, races: list[int] | None = None
) -> dict[int, dict[str, bool]]:
    """Make a VPA client directory open without interactive prompts.

    For each race (all races with a GEN or RST when *races* is omitted):
    - normalize the RST/GEN password so VPA does not ask for a Fed password;
    - align PLAYERx.RST stamp with GENx.DAT stamp so VPA does not treat the
      RST as a new turn to unpack.

    Idempotent.  Malformed/missing files are skipped without raising.
    Returns a per-race summary of what changed.
    """
    client_dir = Path(client_dir)
    if races is None:
        found: set[int] = set()
        if client_dir.is_dir():
            for entry in client_dir.iterdir():
                if not entry.is_file():
                    continue
                match = re.match(
                    r"^(?:player|gen)(\d+)\.(?:rst|dat)$", entry.name, re.I
                )
                if match:
                    found.add(int(match.group(1)))
        races = sorted(found)
    summary: dict[int, dict[str, bool]] = {}
    for race in races:
        summary[int(race)] = _prepare_rst_for_vpa(client_dir, int(race))
    return summary


def _bump_stamp(previous: bytes) -> bytes:
    """A stamp that differs from *previous* (one second later when possible).

    VPA's ``CheckNewRST`` only unpacks an RST when its stamp differs from the
    stamp already stored in the GEN file.  The host writes both turns with a
    one-second resolution, so two fast turns can share a stamp; in that case
    the replay has to make the later turn distinguishable.
    """
    text = previous.decode("ascii", errors="replace").strip("\x00")
    try:
        moment = datetime.strptime(text, _VPA_STAMP_FORMAT)
    except ValueError:
        # Unparseable stamp: VPA only compares for equality, so flip the
        # last byte instead of pretending to know the date format.
        raw = bytearray(previous[:_VPA_STAMP_SIZE].ljust(_VPA_STAMP_SIZE, b"\x00"))
        raw[-1] ^= 1
        return bytes(raw)
    return (moment + timedelta(seconds=1)).strftime(_VPA_STAMP_FORMAT).encode("ascii")


def missing_turns(numbers: list[int], turn: int) -> list[int]:
    """Turns from 1..*turn* that are absent from *numbers* (in order, unique)."""
    seen = set(numbers)
    return [number for number in range(1, turn + 1) if number not in seen]


def _verify_vpa_database(path: Path, turn: int) -> list[str]:
    """Check that VPA1.DB holds every turn 1..*turn* and merged every race."""
    try:
        from bots.tools.vpadb import VpaDB
    except ImportError:  # pragma: no cover - the reader is part of the repo
        return []
    if not path.exists():
        return [f"VPA database missing after replay: {path}"]
    try:
        database = VpaDB(path)
        database.parse()
    except (OSError, ValueError) as exc:
        return [f"VPA database unreadable after replay: {path}: {exc}"]
    errors: list[str] = []
    numbers = [item.number for item in database.turns]
    missing = missing_turns(numbers, turn)
    if missing:
        extra = [number for number in numbers if number not in range(1, turn + 1)]
        detail = (
            f"{len(numbers)} turn(s) stored, missing {len(missing)}: "
            f"{missing[:12]}{'...' if len(missing) > 12 else ''}"
        )
        if extra:
            detail += f"; unexpected: {extra[:12]}"
        errors.append(f"VPA database is incomplete for turns 1..{turn}: {detail}")
        return errors
    # The merge check is only meaningful on the first turn: every race owns
    # its homeworld then.  Later a race may legitimately be eliminated and
    # disappear from the PLAN records.
    first = database.turns[0]
    owners: set[int] = set()
    for block in first.blocks:
        if block.tag != "PLAN":
            continue
        for record in block.records:
            owner = record.fields.get("owner")
            if owner is not None:
                owners.add(int(owner))
    if first.number == 1 and len(owners) < RACE_COUNT:
        errors.append(
            f"VPA1.DB merged {len(owners)}/{RACE_COUNT} races on turn 1 "
            f"(planet owners {sorted(owners)})"
        )
    return errors


def _run_vpa_race(
    race: int,
    turn: int,
    client_dir: Path,
    vpa_dir: Path,
    vpa_bin: Path,
    env: dict[str, str],
    *,
    run_command_fn=run_command,
    timeout: float = 120.0,
) -> str | None:
    """Run ``VPA <race> <client> /B``; return an error message or ``None``.

    VPA exits 0 even when it refuses to work (a too long game directory is
    the known case) or crashes, so the output is inspected as well.  A
    successful run removes the unpacked RST and the TRN VPA generated.
    """
    normalize_client_passwords(client_dir, race)
    code, output, _seconds = run_command_fn(
        vpa_command(race, client_dir.resolve(), vpa_bin),
        cwd=vpa_dir,
        env=env,
        timeout=timeout,
    )
    if code != 0:
        return f"turn {turn}: VPA race {race} rc={code}: {tail(output, 6)}"
    lowered = (output or "").lower()
    if "path too long" in lowered:
        return (
            f"turn {turn}: VPA rejected the game directory path: "
            f"{tail(output, 4)}"
        )
    if "access violation" in lowered or "unhandled exception" in lowered:
        return f"turn {turn}: VPA race {race} crashed: {tail(output, 4)}"
    leftover = _client_file(client_dir, f"player{race}.rst")
    if leftover is not None:
        leftover.unlink()
    generated = _client_file(client_dir, f"player{race}.trn")
    if generated is not None:
        generated.unlink()
    return None


def replay_turns(
    turns_dir: Path,
    completed: int,
    client_dir: Path,
    vpa_dir: Path,
    log,
    *,
    run_command_fn=run_command,
    timeout: float = 120.0,
) -> list[str]:
    """Feed the saved RSTs to VPA turn by turn (race 1 last in every turn).

    The first pass stores the RST state of the turn.  The saved TRN orders
    are then patched into the client ``.DAT`` files and race 1 runs once
    more, so the database turn also holds what the bots ordered (VPA cannot
    import a TRN, but it rewrites the turn when the data changed).
    """
    errors: list[str] = []
    vpa_dir = Path(vpa_dir)
    vpa_bin = vpa_dir / "VPA"
    client_dir = Path(client_dir)
    env = {**os.environ, "VPA_GRAPH_BACKEND": "dummy"}
    previous_stamp: bytes | None = None
    for turn in range(1, completed + 1):
        rst_dir = Path(turns_dir) / f"t{turn:03d}" / "rst"
        if not rst_dir.is_dir():
            errors.append(f"turn {turn}: no saved RST directory {rst_dir}")
            break
        available = sorted(rst_files(rst_dir))
        if not available:
            errors.append(f"turn {turn}: saved RST directory is empty")
            break
        for race in available:
            shutil.copy2(
                rst_dir / f"player{race}.rst", client_dir / f"player{race}.rst"
            )
        # VPA only unpacks an RST when its host stamp differs from the stamp
        # already in GEN.  The host stamp has one-second resolution, so two
        # fast turns can share it and the later turn would silently vanish.
        # Give every turn a stamp that differs from the previous one.
        copies = [client_dir / f"player{race}.rst" for race in available]
        stamps = [stamp for stamp in map(_rst_stamp, copies) if stamp]
        if stamps:
            stamp = max(stamps)
            if previous_stamp is not None and stamp <= previous_stamp:
                patched = _bump_stamp(previous_stamp)
                log(
                    f"  turn {turn:03d}: RST stamp {stamp!r} repeats the "
                    f"previous turn, replaying with {patched!r}"
                )
                stamp = patched
            for path in copies:
                _set_rst_stamp(path, stamp)
            previous_stamp = stamp
        order = vpa_race_order(available)
        log(f"  VPA replay turn {turn:03d}: races {order}")
        for race in order:
            error = _run_vpa_race(
                race, turn, client_dir, vpa_dir, vpa_bin, env,
                run_command_fn=run_command_fn, timeout=timeout,
            )
            if error:
                errors.append(error)
                break
        if errors:
            break
        # VPA cannot import a TRN: the first pass stored only the RST state.
        # The actions are in the saved TRN files, so patch every race's
        # .DAT files with its orders and run race 1 again: VPA sees changed
        # data (DataChg) and rewrites the turn with the orders in the
        # standard PLAN/BASE/SHIP blocks of VPA1.DB.
        trn_dir = Path(turns_dir) / f"t{turn:03d}" / "trn"
        if not trn_dir.is_dir():
            log(f"  turn {turn:03d}: no saved TRN directory, orders not applied")
            continue
        try:
            from bots.tools.vpa_dat_orders import apply_turn
        except ImportError as exc:  # pragma: no cover - part of the repo
            errors.append(f"cannot import the TRN order applier: {exc}")
            break
        try:
            applied = apply_turn(client_dir, turns_dir, turn)
        except (OSError, ValueError) as exc:
            errors.append(f"turn {turn}: cannot apply TRN orders: {exc}")
            break
        if not applied:
            log(f"  turn {turn:03d}: no TRN orders to apply")
            continue
        summary = ", ".join(
            f"race {race}: "
            f"{counters['planet'] + counters['base'] + counters['ship']}"
            f"/{counters['missing']} missing"
            for race, counters in sorted(applied.items())
        )
        log(f"  turn {turn:03d}: TRN orders applied to .DAT ({summary})")
        written = sum(
            counters["planet"] + counters["base"] + counters["ship"]
            for counters in applied.values()
        )
        if not written:
            log(f"  turn {turn:03d}: no TRN order matched the .DAT files")
            continue
        if 1 not in order:
            log(
                f"  turn {turn:03d}: race 1 is absent, the orders cannot be "
                f"stored in VPA1.DB"
            )
            continue
        log(f"  VPA replay turn {turn:03d}: race 1 again for the TRN orders")
        error = _run_vpa_race(
            1, turn, client_dir, vpa_dir, vpa_bin, env,
            run_command_fn=run_command_fn, timeout=timeout,
        )
        if error:
            errors.append(error)
            break
    if not errors:
        errors.extend(_verify_vpa_database(client_dir / "VPA1.DB", completed))
    if not errors:
        errors.extend(_store_trn_actions(turns_dir, client_dir / "VPA1.DB", log))
    return errors


def _store_trn_actions(turns_dir: Path, db_path: Path, log) -> list[str]:
    """Append the bot orders from the saved TRNs to the aggregated database.

    VPA can only import orders through the ``.DAT`` files (see
    ``replay_turns``), and even then it keeps only the fields it knows.  The
    ``ORDR`` block keeps every order verbatim inside the same ``VPA1.DB``
    (VPA preserves unknown blocks), so the archive has the applied orders in
    the standard blocks and each bot's exact orders in ``ORDR``.
    """
    try:
        from bots.tools.vpa_actions import collect_from_directory, merge_actions
    except ImportError as exc:  # pragma: no cover - part of the repo
        return [f"cannot import the TRN action store: {exc}"]
    try:
        collected = collect_from_directory(turns_dir)
        written = merge_actions(db_path, collected)
    except (OSError, ValueError) as exc:
        return [f"cannot store TRN actions in {db_path}: {exc}"]
    if written:
        log(
            f"  stored bot orders from TRN: {sum(written.values())} order(s) "
            f"in {len(written)} turn(s)"
        )
    return []


# ---------------------------------------------------------------------------
# match.json / REPORT.md
# ---------------------------------------------------------------------------
def race_names_from_game(game_dir: Path) -> list[str] | None:
    path = find_file(game_dir, "race.nm")
    if path is None:
        return None
    try:
        return read_race_names(path)
    except (OSError, ValueError):
        return None


def _versions(context: MatchContext) -> dict[str, str]:
    versions = {
        "run_match": VERSION,
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    with contextlib.suppress(ImportError):
        from vgap_host import __version__ as host_version

        versions["vgap_host"] = str(host_version)
    phost = context.game / "phost"
    if phost.is_file():
        versions["phost_md5"] = md5_file(phost)
    return versions


def build_match_json(
    context: MatchContext,
    state: dict,
    scores: list[RaceScore],
    *,
    finished: bool,
    rst_turn: int | None = None,
    vpa_errors: list[str] | None = None,
    fingerprints: dict[str, str] | None = None,
) -> dict:
    mp_races = context.mp_races
    opponent_races = context.opponent_races
    mp_score = team_total(scores, mp_races)
    opponent_score = team_total(scores, opponent_races)
    history = list(state.get("history", []))
    duration = float(state.get("elapsed", 0.0))
    seats = tuple(seat for seat in seat_plan(context.config) if seat.races)
    seat_rows = seat_score_rows(scores, seats)
    if len(seats) == 2:
        # Historical labels of the two-seat archives (mp vs opponent).
        owner = {
            race: "mp" if race in mp_races else "opponent" for race in ALL_RACES
        }
    else:
        owner = {race: seat.name for seat in seats for race in seat.races}
    return {
        "format": ARCHIVE_FORMAT,
        "match_id": context.match_id,
        "finished": finished,
        "seed": context.config.seed,
        "turns_requested": context.config.turns,
        "turns_completed": int(state.get("completed", 0)),
        "shiplist": context.config.shiplist,
        "opponent": context.config.opponent,
        "series": context.config.series_name,
        "modes": read_modes({"modes": getattr(context, "modes", None)}),
        "races": {
            "mp": list(mp_races),
            "opponent": list(opponent_races),
        },
        "seats": [seat.as_dict() for seat in seats],
        "scores": {
            "rst_turn": rst_turn,
            "mp": mp_score,
            "opponent": opponent_score,
            "delta": mp_score - opponent_score,
            "mp_per_race": round(mp_score / len(mp_races), 2) if mp_races else 0,
            "opponent_per_race": (
                round(opponent_score / len(opponent_races), 2)
                if opponent_races
                else 0
            ),
            "seats": seat_rows,
            "races": [
                {**race.as_dict(), "owner": owner.get(race.race, "?")}
                for race in scores
            ],
        },
        "history": history,
        "stage_totals": dict(state.get("stage_totals") or {}),
        "duration_seconds": round(duration, 3),
        "seconds_per_turn": (
            round(duration / state["completed"], 3)
            if state.get("completed")
            else None
        ),
        "started": state.get("started"),
        "finished_at": now_iso() if finished else None,
        "bot_version": bot_version(),
        "versions": _versions(context),
        "fingerprints_md5": fingerprints or {},
        "vpa_replay": context.config.vpa_replay,
        "vpa_replay_errors": vpa_errors or [],
        "errors": state.get("errors", []),
        "warnings": state.get("warnings", []),
        "work_dir": str(context.work),
        "archive_dir": str(context.archive),
    }


def _modes_line(modes: dict[str, str]) -> str:
    """One REPORT.md line naming the rollout env this match was played with."""

    def shown(key: str) -> str:
        value = modes.get(key, "")
        if key in ("intent", "playbook"):
            return value or "off"
        return value or "-"

    return (
        "- **Modes:** intent "
        f"`{shown('intent')}`, playbook `{shown('playbook')}`, "
        f"bundle `{shown('playbook_bundle')}`, "
        f"targets `{shown('playbook_targets')}`, "
        f"rules `{shown('playbook_rules')}`"
    )


def _race_table(
    scores: list[RaceScore],
    mp_races: tuple[int, ...],
    seat_names: dict[int, str] | None = None,
) -> str:
    lines = [
        "| Race | Seat | Score | Planets | Bases | Warships | Freighters |",
        "| ---: | :--- | ----: | ------: | ----: | -------: | ---------: |",
    ]
    for race in scores:
        if seat_names is not None:
            seat = seat_names.get(race.race, "?")
        else:
            seat = "mp" if race.race in mp_races else "opp"
        lines.append(
            f"| {race.race} | {seat} | {race.total} | {race.planets} | "
            f"{race.bases} | {race.combat_ships} | {race.freighters} |"
        )
    return "\n".join(lines)


def build_report(context: MatchContext, match: dict) -> str:
    scores = match["scores"]
    races = [
        RaceScore(
            item["race"],
            item["planets"],
            item["combat_ships"],
            item["freighters"],
            item["bases"],
            item.get("name", ""),
        )
        for item in scores["races"]
    ]
    duration = match["duration_seconds"]
    per_turn = match.get("seconds_per_turn")
    seats = match.get("seats") or []
    multi_seat = len(seats) > 2
    if multi_seat:
        races_line = "- **Seats:** " + "; ".join(
            f"{seat['name']} ({seat['driver']}) {seat['races']}"
            for seat in seats
        )
    else:
        races_line = (
            f"- **Races:** mp {match['races']['mp']} vs opponent "
            f"{match['races']['opponent']}"
        )
    seat_names = None
    if multi_seat:
        seat_names = {
            item["race"]: (
                "opp" if item.get("owner") == "opponent" else item.get("owner", "?")
            )
            for item in scores["races"]
        }
    lines = [
        f"# Arena match `{context.match_id}`",
        "",
        f"- **Seed:** {match['seed']}",
        f"- **Ship list:** {match['shiplist'] or 'standard'}",
        f"- **Opponent:** {match['opponent']}",
        f"- **Turns:** {match['turns_completed']}/{match['turns_requested']}",
        races_line,
        _modes_line(read_modes(match)),
        f"- **Duration:** {format_duration(duration)} "
        f"({per_turn:.1f}s/turn)" if per_turn else f"- **Duration:** {format_duration(duration)}",
        "",
        "## Result",
        "",
        f"- mp **{scores['mp']}** vs opponent **{scores['opponent']}** "
        f"(Δ {scores['delta']:+d})",
        f"- per race: mp {scores['mp_per_race']} / "
        f"opponent {scores['opponent_per_race']}",
    ]
    if multi_seat:
        for row in scores.get("seats") or []:
            lines.append(
                f"- {row['name']} ({row['driver']}) **{row['score']}** "
                f"on races {row['races']} "
                f"({row['per_race']}/race, {row['ships']} ships)"
            )
    lines += [
        "",
        "## Scores by race",
        "",
        _race_table(races, context.mp_races, seat_names),
        "",
        "## Archive",
        "",
        "- `turns.tar.gz` - every RST and TRN of every turn (plus final RSTs)",
        "- `turns/` - the same RST/TRN files unpacked, one directory per turn "
        "(the raw material for rebuilding an honest VPA database)",
        "- `final-rst/` - the final turn of every race",
        "- `vpa/` - ready-to-run VPA directory: `VPA1.DB` … `VPA11.DB` "
        "(aggregated databases), the final `PLAYERx.RST` files and all "
        "game data (`PLANET.NM`, `GENx.DAT`, `HULLFUNC.TXT`, …)",
        "- `metrics.json` / `ANALYSIS.md` - per-race metrics and the "
        "orchestrator verdict for this match",
        "- `logs/` - run log, PHost logs, Romulus/The Q logs, bot decision logs",
        "- `match.json` - machine readable result",
        "",
    ]
    if match.get("vpa_replay_errors"):
        lines += ["## VPA replay errors", ""]
        lines += [f"- {message}" for message in match["vpa_replay_errors"]]
        lines.append("")
    if match.get("errors"):
        lines += ["## Errors", ""]
        lines += [f"- {item['message']}" for item in match["errors"]]
        lines.append("")
    if match.get("warnings"):
        lines += ["## Warnings", ""]
        lines += [f"- {item['message']}" for item in match["warnings"]]
        lines.append("")
    lines += [
        "## Reproduce",
        "",
        "```bash",
        f"python -m bots.arena.run_match --seed {match['seed']} "
        f"--turns {match['turns_requested']} "
        f"--bot-races {compress_races(context.mp_races)} "
        f"--opponent {match['opponent']}"
        + "".join(
            f" --extra-seat {driver}:{compress_races(assigned)}"
            for driver, assigned in parse_extra_seats(
                context.config.extra_seats
            )
        )
        + (f" --shiplist {match['shiplist']}" if match["shiplist"] else "")
        + (
            f" --archive-name {context.config.archive_name}"
            if context.config.archive_name
            else ""
        )
        + " --resume",
        "```",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Archive
# ---------------------------------------------------------------------------
def _copy_tree(source: Path, destination: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, destination, dirs_exist_ok=True)


def archive_vpa_client(
    client_dir: Path,
    target: Path,
    *,
    final_rst: Path | None = None,
) -> Path:
    """Store a replay client as a ready-to-run VPA game directory.

    A bare ``VPA1.DB`` cannot be opened: the client also needs
    ``PLANET.NM``, the spec DATs, ``HULLFUNC.TXT`` and, for the current
    turn, ``PLAYERx.RST``.  The replay client already contains all of it,
    but removes the RSTs while running, so the final turn is added back
    from the archive's ``final-rst`` directory.  The whole directory is
    copied, including one database per race (``VPA1.DB`` … ``VPA11.DB``).
    """
    _rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(client_dir, target, dirs_exist_ok=True)
    # One database for the whole galaxy: VPA1.DB is the master view that
    # merged every race (race 1 is replayed last).  The ten per-race copies
    # are redundant for viewing and cost ~60 MB per match.
    for entry in target.iterdir():
        if (
            entry.is_file()
            and _VPA_DB_RE.match(entry.name)
            and entry.name.upper() != "VPA1.DB"
        ):
            entry.unlink()
        # TRNs are already stored in turns.tar.gz and VPA would overwrite
        # them on the next launch anyway.
        elif entry.is_file() and entry.suffix.lower() == ".trn":
            entry.unlink()
    if final_rst is not None and final_rst.is_dir():
        for race, source in sorted(rst_files(final_rst).items()):
            for stale in target.glob(
                f"[Pp][Ll][Aa][Yy][Ee][Rr]{race}.[Rr][Ss][Tt]"
            ):
                stale.unlink()
            shutil.copy2(source, target / f"PLAYER{race}.RST")
            # Align to replay GEN stamp and drop empty password prompts so VPA
            # opens the archived turn without "New RST" / password dialogs.
            _prepare_rst_for_vpa(target, race)
    return target


def _finding_lines(findings: list) -> list[str]:
    """Render host-log findings without raw dicts or repeated noise."""
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    for item in findings:
        if isinstance(item, dict):
            message = str(item.get("message") or json.dumps(item, ensure_ascii=False))
            turn = item.get("turn")
        else:
            message, turn = str(item), None
        if message not in grouped:
            grouped[message] = []
            order.append(message)
        if turn is not None:
            grouped[message].append(str(turn))
    lines = []
    for message in order:
        turns = list(dict.fromkeys(grouped[message]))
        suffix = f" (ходы: {', '.join(turns)})" if turns else ""
        lines.append(f"- {message}{suffix}")
    return lines


def write_archive_analysis(archive: Path, match: dict) -> None:
    """Store per-race metrics and an orchestrator summary in the archive.

    The archive is the only durable copy of a match: besides the VPA
    database it should answer "what did the bot achieve and was the turn
    accepted" without rerunning any tool.  ``metrics.json`` mirrors
    ``bots/bot_metrics`` for the turn-20 milestone and the final turn;
    ``ANALYSIS.md`` is the human-readable verdict.
    """
    from bots.tools.bot_metrics import collect

    turn = int(match.get("turns_completed") or 0)
    if turn <= 0:
        return
    snapshots: dict[int, list] = {}
    for milestone in (20, turn):
        if milestone <= 0 or milestone in snapshots:
            continue
        rows = collect(archive, turn=milestone, races=list(ALL_RACES))
        if rows:
            snapshots[milestone] = rows
    write_json(
        archive / "metrics.json",
        {
            "turn": turn,
            "snapshots": {
                str(number): [row.as_dict() for row in rows]
                for number, rows in snapshots.items()
            },
        },
    )
    if not snapshots:
        return

    header = [
        "| Раса | Планеты | Новые | Шахты | Фабрики | Supplies | "
        "Добыто | Credits | Htech | Алхимик | Военные |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    def table_for(rows: list) -> tuple[list[str], dict, list[int]]:
        table = list(header)
        for row in rows:
            table.append(
                f"| {row.race} | {row.planets} | {row.new_planets:+d} | "
                f"{row.mines} | {row.factories} | {row.supplies} | "
                f"{row.mined} | {row.credits} | {row.htech} | "
                f"{row.alchemy} | {row.warships} |"
            )
        totals = {
            "new_planets": sum(row.new_planets for row in rows),
            "mines": sum(row.mines for row in rows),
            "factories": sum(row.factories for row in rows),
            "alchemy": sum(row.alchemy for row in rows),
        }
        stalled = [row.race for row in rows if row.new_planets <= 0]
        return table, totals, stalled

    lines = [
        f"# Анализ матча `{match.get('match_id', archive.name)}`",
        "",
        "Метрики посчитаны из RST архива (`turns/` или `turns.tar.gz`); "
        "приказы ботов — из TRN.",
        "",
    ]
    for milestone, rows in sorted(snapshots.items()):
        table, totals, stalled = table_for(rows)
        title = "## Ход 20 — дедлайн алхимии" if milestone == 20 else f"## Ход {milestone} — итог"
        lines += [title, "", *table, "",]
        alchemy_ready = sum(1 for row in rows if row.alchemy > 0)
        if milestone == 20:
            lines.append(
                f"- алхимики к 20 ходу: **{alchemy_ready}/{len(rows)}** рас, "
                f"всего кораблей-алхимиков: **{totals['alchemy']}**."
            )
        lines.append(
            f"- новых планет: **{totals['new_planets']}**, шахт: "
            f"**{totals['mines']}**, фабрик: **{totals['factories']}**, "
            f"алхимиков: **{totals['alchemy']}**."
        )
        lines.append(
            f"- расы без новых планет: "
            f"{', '.join(map(str, stalled)) if stalled else 'нет'}."
        )
        lines.append("")

    findings = list(match.get("warnings") or []) + list(match.get("errors") or [])
    findings += list(match.get("vpa_replay_errors") or [])
    lines += [
        "## Вердикт",
        "",
        (
            "- хост принял все ходы: ошибок и предупреждений нет."
            if not findings
            else "\n".join(_finding_lines(findings))
        ),
        "",
        "## Дальше",
        "",
        "- решить, какие правила бота нарушены (см. "
        "`fixes_to_bot_orch.md`), и обновить `bots/bot_metrics/stats_try_N.md`;",
        "- запуск базы: `scripts/open_arena_vpa.sh "
        + str(archive.name)
        + " <раса>` (копия на RAM, архив не меняется).",
        "",
    ]
    (archive / "ANALYSIS.md").write_text("\n".join(lines), encoding="utf-8")


def sync_archive(
    context: MatchContext,
    match: dict,
    *,
    final_rst: Path | None,
    vpa_client: Path | None,
) -> None:
    archive = context.archive
    archive.mkdir(parents=True, exist_ok=True)
    # ``match.json`` is written last: its presence means the archive is
    # complete, so a crashed finalise is simply redone on resume.
    (archive / "REPORT.md").write_text(build_report(context, match), encoding="utf-8")
    if context.progress_path.exists():
        shutil.copy2(context.progress_path, archive / "progress.json")
    if context.state_path.exists():
        shutil.copy2(context.state_path, archive / "state.json")
    # Build the archives on the RAM disk and copy one finished file to the
    # SSD: the thousands of small RST/TRN/decision files must not be copied
    # one by one (slow and it wears the disk).
    staging = context.work / "_archive-staging"
    _rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    turns_tar = create_turns_archive(context.turns_dir, staging / "turns.tar.gz")
    log_trees: dict[str, Path] = {"logs": context.logs_dir}
    # Every seat contributes its private state: the bot's decisions, the
    # native players' sandboxes (Romulus ship files, The Q memory and logs).
    for seat in seat_plan(context.config):
        if not seat.races:
            continue
        sandbox = context.sandboxes / seat.name
        if seat.driver == "mp":
            log_trees[f"decisions/{seat.name}"] = sandbox / "decisions"
        else:
            log_trees[seat.name] = sandbox / "work"
    logs_tar = create_tree_archive(log_trees, staging / "logs.tar.gz")
    shutil.copy2(turns_tar, archive / "turns.tar.gz")
    shutil.copy2(logs_tar, archive / "logs.tar.gz")
    _rmtree(staging)
    if vpa_client is not None:
        archive_vpa_client(vpa_client, archive / "vpa", final_rst=final_rst)
    try:
        write_archive_analysis(archive, match)
    except Exception as exc:  # analysis must never lose a valid match
        (archive / "ANALYSIS.md").write_text(
            f"analysis failed: {exc}\n", encoding="utf-8"
        )
    write_json(archive / "match.json", match)


# ---------------------------------------------------------------------------
# The match
# ---------------------------------------------------------------------------
def _create_context(config: MatchConfig) -> MatchContext:
    # The work directory stays keyed by the configuration id: a probe name
    # only renames the durable archive, so resume and dedup are unchanged.
    identifier = match_id(config)
    archive_name = archive_id(config)
    work = Path(config.work_dir) / identifier
    archive = Path(config.out_dir) / archive_name
    if (
        work == archive
        or work in archive.parents
        or archive in work.parents
    ):
        raise MatchError(
            f"--work-dir and --out must not overlap: {work} vs {archive}"
        )
    fizz = fizz_path()
    template = client_template() if config.vpa_replay else None
    vpa_dir_raw = os.environ.get("VPA_DIR")
    vpa_dir = Path(vpa_dir_raw).expanduser().resolve() if vpa_dir_raw else DEFAULT_VPA_DIR
    return MatchContext(
        config=config,
        match_id=archive_name,
        work=work,
        archive=archive,
        game=work / "game",
        turns_dir=work / "turns",
        logs_dir=work / "logs",
        sandboxes=work / "sandboxes",
        state_path=work / "state.json",
        progress_path=work / "progress.json",
        fizz=fizz,
        client_template=template,
        vpa_dir=vpa_dir,
    )


def copy_game_dir(source: Path, destination: Path) -> None:
    source = Path(source)
    destination = Path(destination)
    if not source.is_dir():
        raise MatchError(f"game source is not a directory: {source}")
    if destination.exists():
        _rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)


def save_initial_game_snapshot(context: MatchContext, destination: Path, log) -> Path:
    destination = Path(destination)
    log(f"saving initial game snapshot to {destination}")
    copy_game_dir(context.game, destination)
    return destination


def init_game_from_template(context: MatchContext, source: Path, log) -> None:
    source = Path(source)
    if not source.is_dir():
        raise MatchError(f"--init-from directory does not exist: {source}")
    log(f"initialising game from {source} (skipping universe creation/warm-up)")
    copy_game_dir(source, context.game)
    actual = read_turn_number(context.game / "nextturn.hst")
    if actual != 1:
        raise MatchError(
            f"--init-from game must be at turn 1 (nextturn.hst==1), got {actual}"
        )
    if not rst_files(context.game):
        raise MatchError(f"--init-from game has no playerN.rst files: {source}")


def _create_universe(context: MatchContext, log) -> None:
    log(
        f"mastering a fresh universe in {context.game} "
        f"(seed={context.config.seed}, shiplist={context.config.shiplist or 'standard'})"
    )
    create_universe(
        context.game,
        seed=context.config.seed,
        shiplist=context.config.shiplist,
        planets_per_race=context.config.planets_per_race,
        ships_per_race=context.config.ships_per_race,
        force=True,
    )
    engine = PhostEngine(context.game)
    log("warm-up turn 0 -> 1 (generates the first RSTs)")
    engine.run_turn()
    if engine.current_turn() != 1:
        raise MatchError(
            f"warm-up did not reach turn 1 (next turn {engine.current_turn()})"
        )


def _seat_output_source(context: MatchContext, seat: Seat) -> Path:
    """Where a seat's TRNs end up: the bot's ``out`` or a native ``work``."""
    sandbox = context.sandboxes / seat.name
    return sandbox / "out" if seat.driver == "mp" else sandbox / "work"


def _play_seat(
    context: MatchContext,
    seat: Seat,
    turn: int,
    log,
    *,
    run_command_fn=run_command,
) -> float:
    """Run one seat's driver; returns its wall seconds."""
    if seat.driver == "mp":
        label = "opponent" if seat.name == "opp" else seat.name
        return play_bot_seat(
            context,
            seat.races,
            context.sandboxes / seat.name,
            turn,
            log,
            label=label,
            run_command_fn=run_command_fn,
        )
    if seat.driver in ("romulus", "romq"):
        return play_native_bot_seat(
            context,
            seat.name,
            seat.driver,
            seat.races,
            turn,
            log,
            run_command_fn=run_command_fn,
        )
    if seat.driver == "theq":
        return play_theq_seat(
            context,
            seat.name,
            seat.races,
            turn,
            log,
            run_command_fn=run_command_fn,
        )
    raise MatchError(f"seat {seat.name} has unknown driver {seat.driver!r}")


def _run_one_turn(
    context: MatchContext,
    state: dict,
    turn: int,
    log,
    *,
    run_command_fn=run_command,
    phost_factory=PhostEngine,
) -> dict:
    config = context.config
    started = time.monotonic()
    stages: dict[str, float] = {}
    clear_player_files(context.game, "trn")

    seats = tuple(seat for seat in seat_plan(config) if seat.races)
    context.sandboxes.mkdir(parents=True, exist_ok=True)

    seat_seconds: dict[str, float] = {}
    for seat in seats:
        seconds = _play_seat(
            context, seat, turn, log, run_command_fn=run_command_fn
        )
        seat_seconds[seat.name] = round(float(seconds), 3)
        stages[f"seat_{seat.name}"] = seat_seconds[seat.name]
    stages["play_seconds"] = round(sum(seat_seconds.values()), 3)

    collect_started = time.monotonic()
    for seat in seats:
        collect_trn(
            _seat_output_source(context, seat), context.game, seat.races
        )
    stages["collect_seconds"] = round(time.monotonic() - collect_started, 3)

    all_races = tuple(sorted(race for seat in seats for race in seat.races))
    align_started = time.monotonic()
    align_collected_tokens(context.game, all_races, log)
    stages["align_seconds"] = round(time.monotonic() - align_started, 3)

    save_started = time.monotonic()
    save_turn_inputs(context, turn, all_races, overwrite_stale=True)
    stages["save_seconds"] = round(time.monotonic() - save_started, 3)

    engine = phost_factory(context.game)
    before = engine.current_turn()
    log(f"  PHost: resolving turn {before} -> {before + 1}")
    host_started = time.monotonic()
    result = engine.run_turn()
    host_measured = time.monotonic() - host_started
    # PhostEngine.run_turn returns a TurnResult with its own duration; a
    # fake engine in tests may return nothing, so fall back to the wall clock.
    host_duration = getattr(result, "duration", None)
    if not isinstance(host_duration, (int, float)):
        host_duration = host_measured
    stages["host_seconds"] = round(float(host_duration), 3)
    after = engine.current_turn()
    if after != before + 1:
        raise MatchError(f"PHost did not advance by one turn: {before} -> {after}")

    snapshot_started = time.monotonic()
    host_log = context.game / "host.log"
    if host_log.exists():
        shutil.copy2(host_log, context.logs_dir / f"host-turn{turn:03d}.log")
        # Only scan what this turn appended; host.log grows over the match.
        offset = int(state.get("host_log_offset", 0))
        raw = host_log.read_bytes()
        if offset > len(raw):  # truncated or rotated
            offset = 0
        chunk = raw[offset:].decode("cp1251", errors="replace")
        state["host_log_offset"] = len(raw)
        for finding in scan_host_log(chunk):
            if fatal_host_finding(finding):
                # Two seats sharing one registration key: PHost ignores their
                # turns and the match cannot produce valid metrics.
                raise MatchError(f"turn {turn}: host.log: {finding}")
            append_warning(state, f"host.log: {finding}", turn=turn)

    names = race_names_from_game(context.game)
    scores, rst_turn = snapshot_from_game(context.game, names)
    stages["snapshot_seconds"] = round(time.monotonic() - snapshot_started, 3)

    turn_seconds = time.monotonic() - started
    elapsed = float(state.get("elapsed", 0.0)) + turn_seconds
    seat_rows = seat_score_rows(scores, seats)
    progress = build_progress(
        turn=turn,
        turns=config.turns,
        scores=scores,
        mp_races=context.mp_races,
        opponent_races=context.opponent_races,
        elapsed=elapsed,
        opponent=config.opponent,
        seats=seat_rows,
    )
    log(_progress_line(progress))
    write_json(context.progress_path, progress)
    _update_arena_sidebar(context)

    stages["total_seconds"] = round(time.monotonic() - started, 3)
    totals = state.setdefault("stage_totals", {})
    for key, value in stages.items():
        totals[key] = round(float(totals.get(key, 0.0)) + float(value), 3)

    state["completed"] = turn
    state["elapsed"] = round(elapsed, 3)
    state.setdefault("history", []).append(
        {
            "turn": turn,
            "mp": progress["mp"],
            "opponent": progress["opponent"],
            "mp_ships": progress["mp_ships"],
            "opponent_ships": progress["opponent_ships"],
            "seconds": round(turn_seconds, 3),
            "rst_turn": rst_turn,
            "stages": stages,
            "seats": seat_rows,
        }
    )
    return state


def _arena_stats_module():
    """The sidebar statistics producer, or ``None`` if unavailable.

    Stats are cosmetic: a missing or broken producer must never fail a
    match, so the import is lazy and guarded.
    """
    try:
        from bots.tools import arena_stats
    except Exception:  # pragma: no cover - defensive
        return None
    return arena_stats


def _update_arena_sidebar(context: MatchContext) -> None:
    stats = _arena_stats_module()
    if stats is None:
        return
    try:
        stats.update_live(context.work)
    except (OSError, ValueError):
        pass


def _record_arena_match(context: MatchContext) -> None:
    stats = _arena_stats_module()
    if stats is None:
        return
    try:
        stats.record_match(context.archive)
    except (OSError, ValueError):
        pass


def _finalise(
    context: MatchContext,
    state: dict,
    log,
    *,
    run_command_fn=run_command,
) -> dict:
    existing = read_json(context.archive / "match.json")
    if existing is not None and not context.config.force:
        if existing.get("vpa_replay_errors"):
            log("previous finalise had VPA errors; running it again")
        elif existing.get("turns_completed") != state.get("completed"):
            log("archive is older than the saved state; finalising again")
        else:
            log(f"archive already finalised: {context.archive}")
            return existing

    config = context.config
    completed = int(state.get("completed", 0))
    log(f"finalising: {completed} turn(s)")

    # The final turn's RSTs are already stored as turns/tNNN/rst: no
    # separate final-rst copy is made or archived.
    final_rst: Path | None = context.turns_dir / f"t{completed:03d}" / "rst"
    if not final_rst.is_dir():
        final_rst = None
    names = race_names_from_game(context.game)
    scores, rst_turn = snapshot_from_game(context.game, names)

    vpa_errors: list[str] = []
    vpa_client: Path | None = None
    vpa_seconds = 0.0
    if config.vpa_replay:
        log(f"VPA replay: {completed} turn(s) through {context.vpa_bin}")
        vpa_client = prepare_client(
            context.client_template,
            replay_client_dir(context.config.work_dir, context.match_id),
        )
        # The template is a client of another game: its map, names and ship
        # list must not leak into this universe's database.
        replaced = sync_client_game_data(context.game, vpa_client)
        log(f"  client game data: {', '.join(replaced) or '(none)'}")
        replay_started = time.monotonic()
        vpa_errors = replay_turns(
            context.turns_dir,
            completed,
            vpa_client,
            context.vpa_dir,
            log,
            run_command_fn=run_command_fn,
        )
        vpa_seconds = time.monotonic() - replay_started
        log(f"VPA replay finished in {vpa_seconds:.1f}s")
        for message in vpa_errors:
            log(f"VPA ERROR: {message}")
    else:
        log("VPA replay disabled (--no-vpa-replay)")

    fingerprints = file_fingerprints(
        context.game,
        [
            "pconfig.src",
            "beamspec.dat",
            "engspec.dat",
            "hullspec.dat",
            "torpspec.dat",
            "truehull.dat",
        ],
    )
    match = build_match_json(
        context,
        state,
        scores,
        finished=True,
        rst_turn=rst_turn,
        vpa_errors=vpa_errors,
        fingerprints=fingerprints,
    )
    # Phase timing for the iteration report: the replay is the "rebuild the
    # galaxy from RST/TRN" step, separate from playing the turns.
    match["vpa_replay_seconds"] = round(vpa_seconds, 3)
    sync_archive(
        context, match, final_rst=final_rst, vpa_client=vpa_client
    )
    if vpa_client is not None:
        # The archive has its own copy; the short replay dir is scratch.
        shutil.rmtree(vpa_client, ignore_errors=True)
    _record_arena_match(context)
    log(
        f"archive: {context.archive} "
        f"(mp {match['scores']['mp']} vs {match['scores']['opponent']})"
    )
    return match


def run_match(
    config: MatchConfig,
    *,
    run_command_fn=run_command,
    phost_factory=PhostEngine,
) -> int:
    """Run (or resume) one match; return the process exit code."""
    config = validate_config(config)
    context = _create_context(config)
    context.logs_dir.mkdir(parents=True, exist_ok=True)
    log = RunLog(context.logs_dir / "run.log")
    try:
        with match_lock(context.archive):
            log(f"match {context.match_id}")
            log(f"  work    : {context.work}")
            work_fstype, work_options = _mount_info(context.work)
            log(
                f"  work fs : {work_fstype or 'unknown'}"
                f"{' noswap' if 'noswap' in work_options else ''}"
            )
            log(f"  archive : {context.archive}")
            log(
                "  seats   : "
                + " | ".join(
                    f"{seat.name}={seat.driver}{list(seat.races)}"
                    for seat in context.seats
                    if seat.races
                )
            )

            if config.resume:
                state = read_json(context.state_path)
                if state is None:
                    raise MatchError(
                        f"nothing to resume: {context.state_path} is missing"
                    )
                saved = state.get("config", {})
                for key in (
                    "seed", "turns", "opponent", "archive_name", "extra_seats"
                ):
                    if saved.get(key) != config.as_dict().get(key):
                        raise MatchError(
                            f"resume configuration mismatch for {key}: "
                            f"saved {saved.get(key)!r}, requested "
                            f"{config.as_dict().get(key)!r}"
                        )
                if list(saved.get("bot_races", [])) != list(config.bot_races):
                    raise MatchError(
                        "resume configuration mismatch for bot_races: "
                        f"saved {saved.get('bot_races')}, "
                        f"requested {list(config.bot_races)}"
                    )
            else:
                # The lock file itself lives in the archive directory, so
                # "exists" must ignore it.
                archive_entries = (
                    [entry for entry in context.archive.iterdir() if entry.name != ".lock"]
                    if context.archive.is_dir()
                    else []
                )
                work_started = context.state_path.exists() or (
                    context.work / "game"
                ).exists()
                if archive_entries or work_started:
                    if not config.force:
                        raise MatchError(
                            f"match directory already exists: {context.archive}; "
                            "use --resume to continue or --force to start over"
                        )
                    log("--force: removing the old match")
                    _rmtree(context.work)
                    for entry in archive_entries:
                        _rmtree(entry)
                state = None

            if state is None:
                context.work.mkdir(parents=True, exist_ok=True)
                for sub in ("turns", "logs", "sandboxes"):
                    (context.work / sub).mkdir(parents=True, exist_ok=True)
                if config.init_from is not None:
                    init_game_from_template(context, config.init_from, log)
                else:
                    _create_universe(context, log)
                if config.save_initial_game is not None:
                    save_initial_game_snapshot(context, config.save_initial_game, log)
                state = new_state(context)
                write_json(context.state_path, state)
            else:
                if not context.game.is_dir():
                    raise MatchError(
                        f"cannot resume: game directory is gone: {context.game}"
                    )
                actual = read_turn_number(context.game / "nextturn.hst")
                state, warnings = reconcile_state(state, actual, config.turns)
                for warning in warnings:
                    append_warning(state, warning)
                    log(f"WARNING: {warning}")
                log(
                    f"resuming at turn {state['completed'] + 1} "
                    f"({state['completed']} completed)"
                )
                write_json(context.state_path, state)

            if int(state.get("completed", 0)) < config.turns:
                for turn in range(int(state["completed"]) + 1, config.turns + 1):
                    log(f"--- turn {turn}/{config.turns} ---")
                    state = _run_one_turn(
                        context,
                        state,
                        turn,
                        log,
                        run_command_fn=run_command_fn,
                        phost_factory=phost_factory,
                    )
                    write_json(context.state_path, state)
                    # Mirror the small state next to the archive so a lost
                    # tmpfs still leaves a readable match record.
                    write_json(context.archive / "state.json", state)
            else:
                log("all requested turns are already done")

            match = _finalise(context, state, log, run_command_fn=run_command_fn)
            if match.get("vpa_replay_errors"):
                return 1
            return 0
    except (MatchError, PhostError, OSError, ValueError) as exc:
        log(f"ERROR: {exc}")
        raise
    finally:
        log.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.arena.run_match",
        description=(
            "Run one arena match (11 races, two bots) in a scratch universe "
            "and archive the result."
        ),
    )
    parser.add_argument("--seed", type=int, default=1, help="universe seed")
    parser.add_argument(
        "--turns", type=int, default=100, help="number of turns to play"
    )
    parser.add_argument(
        "--bot-races",
        default="1-6",
        help="races played by the mp bot, e.g. '1-6' or '1,3,5,7' (default 1-6)",
    )
    parser.add_argument(
        "--opponent",
        choices=("romulus", "theq", "romq", "self"),
        default="romulus",
        help=(
            "who plays the primary opponent seat: Romulus in DOSBox, "
            "The Q (native), RomQ (native) or the same bot"
        ),
    )
    parser.add_argument(
        "--mp-driver",
        choices=("mp", "romulus", "romq"),
        default="mp",
        help="driver for the mp seat (default mp bot); --bot-races are its races",
    )
    parser.add_argument(
        "--extra-seat",
        dest="extra_seats",
        action="append",
        default=[],
        metavar="DRIVER:RACES",
        help=(
            "additional seat, repeatable, e.g. --extra-seat romulus:2,4,10,11 "
            "or --extra-seat theq:6-9 (driver: mp, romulus or theq); the "
            "primary opponent gets the remaining races"
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="parent directory of the archive (default arena/matches)",
    )
    parser.add_argument(
        "--archive-name",
        default=None,
        help=(
            "archive directory name instead of the derived match id "
            "(probe convention, e.g. 17_dec_001_50t_early_romulus); the "
            "scratch work directory stays keyed by the match id"
        ),
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help=(
            "scratch directory, must be a tmpfs mounted with noswap "
            "(default /mnt/vgap-arena-ram/vgap-arena, or $VGAP_ARENA_WORK)"
        ),
    )
    parser.add_argument(
        "--resume", action="store_true", help="continue an interrupted match"
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite an existing match"
    )
    parser.add_argument(
        "--no-vpa-replay",
        dest="vpa_replay",
        action="store_false",
        help="skip the post-match VPA replay",
    )
    parser.add_argument(
        "--romulus-cmd",
        default=None,
        help=(
            "override the Romulus launcher; supports {game}, {sandbox} and "
            "{fizz} placeholders (default: "
            "bots/tournament/romulus-native/run_romulus_native.sh)"
        ),
    )
    parser.add_argument(
        "--shiplist",
        default=None,
        help="ship-list package id installed into the new universe",
    )
    parser.add_argument(
        "--bot-timeout", type=float, default=300.0, help="seconds per bot call"
    )
    parser.add_argument(
        "--bot-workers",
        type=int,
        default=0,
        help=(
            "worker processes of the bot seat (default 0 = auto: "
            "min(cpu_count, races); 1 = sequential)"
        ),
    )
    parser.add_argument(
        "--romulus-timeout", type=float, default=900.0, help="seconds per Romulus run"
    )
    parser.add_argument(
        "--theq-cmd",
        default=None,
        help=(
            "override the The Q launcher; supports {game}, {sandbox} and "
            "{fizz} placeholders (default: "
            "bots/tournament/theq-native/run_theq_native.sh)"
        ),
    )
    parser.add_argument(
        "--theq-timeout", type=float, default=900.0, help="seconds per The Q run"
    )
    parser.add_argument(
        "--romq-cmd",
        default=None,
        help=(
            "override the RomQ launcher; supports {game}, {sandbox} and "
            "{fizz} placeholders (default: "
            "bots/tournament/romq-native/run_romq_native.sh)"
        ),
    )
    parser.add_argument(
        "--save-initial-game",
        type=Path,
        default=None,
        help="copy the mastered warm-up game (turn 1 start state) to this path",
    )
    parser.add_argument(
        "--init-from",
        type=Path,
        default=None,
        help="start from this prepared turn-1 game directory instead of mastering",
    )
    return parser


def config_from_args(args: argparse.Namespace) -> MatchConfig:
    return MatchConfig(
        seed=args.seed,
        turns=args.turns,
        bot_races=parse_races(args.bot_races),
        opponent=args.opponent,
        mp_driver=getattr(args, "mp_driver", "mp"),
        extra_seats=tuple(args.extra_seats or ()),
        archive_name=args.archive_name,
        shiplist=args.shiplist,
        work_dir=args.work_dir or DEFAULT_WORK_DIR,
        out_dir=args.out,
        romulus_cmd=args.romulus_cmd,
        theq_cmd=args.theq_cmd,
        romq_cmd=getattr(args, "romq_cmd", None),
        save_initial_game=getattr(args, "save_initial_game", None),
        init_from=getattr(args, "init_from", None),
        theq_timeout=args.theq_timeout,
        vpa_replay=args.vpa_replay,
        resume=args.resume,
        force=args.force,
        bot_timeout=args.bot_timeout,
        bot_workers=args.bot_workers,
        romulus_timeout=args.romulus_timeout,
        require_ram_work=args.work_dir is None,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = config_from_args(args)
        return run_match(config)
    except (MatchError, PhostError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
