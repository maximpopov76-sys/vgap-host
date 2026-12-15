"""Host ↔ client linking, turn-file freshness and client synchronisation.

The design is deliberately file based: every game carries a stable
``.vgap-game.json`` marker and every client directory carries
``.vgap-client.json``.  Nothing here needs a database, and links survive
directory copies as long as the game marker travels with the game.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import formats as F
from .shiplists import _expand_hull_wildcards, _hull_count

GAME_MARKER = ".vgap-game.json"
CLIENT_MARKER = ".vgap-client.json"

TRN_RE = re.compile(r"^player(\d{1,2})\.trn$", re.I)
RST_RE = re.compile(r"^player(\d{1,2})\.rst$", re.I)
CLIENT_FILE_RE = re.compile(
    r"^(player|util|vpa)(\d{1,2})\.(rst|trn|dat|db)$", re.I
)

# The complete file set a client directory needs.  ``{race}`` is filled in
# per player.  This is the single source of truth for deployment, RST
# synchronisation and the player bundle download.
SPEC_FILES = (
    "player{race}.rst",
    "XYPLAN.DAT",
    "util{race}.dat",
    "pconfig.src",
    "mission.ini",
    "hullspec.dat",
    "HULLFUNC.TXT",
    "engspec.dat",
    "beamspec.dat",
    "torpspec.dat",
    "truehull.dat",
    "race.nm",
    "planet.nm",
    "storm.nm",
)

# These exist only in the game directory; assets are no substitute.
GAME_ONLY_SPEC = ("player{race}.rst", "util{race}.dat")

# Text specs where DOS line endings can break VPA's exact-match parser (for
# example ``Hull = *\r`` is not recognised as ``*``).  Everything else --
# RST, the binary .DAT specs and the fixed-size .nm name tables -- is copied
# byte for byte.
TEXT_SPEC_FILES = frozenset({"HULLFUNC.TXT", "pconfig.src", "mission.ini"})

ASSET_ROOT = Path(__file__).resolve().parent.parent / "assets"

# VPA needs these next to its binary / in the directory it runs from.
VPA_REQUIRED = ("PLANETS.EXE", "RESOURCE.PLN", "VPA.HLP", "DISTTABL.DAT")


# ---------------------------------------------------------------------------
# JSON markers
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def read_game_marker(game_dir: str | Path) -> dict[str, Any] | None:
    return _read_json(Path(game_dir) / GAME_MARKER)


def ensure_game_marker(game_dir: str | Path) -> dict[str, Any]:
    """Return the game marker, creating a stable UUID for older games."""
    game_dir = Path(game_dir).resolve()
    marker = read_game_marker(game_dir)
    if marker and marker.get("game_id"):
        return marker
    marker = {
        "format": 1,
        "game_id": str(uuid.uuid4()),
        "name": game_dir.name,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "master": "vgap_host",
    }
    _write_json(game_dir / GAME_MARKER, marker)
    return marker


def read_client_link(client_dir: str | Path) -> dict[str, Any] | None:
    return _read_json(Path(client_dir) / CLIENT_MARKER)


def write_client_link(
    client_dir: str | Path,
    *,
    game_id: str,
    host_dir: str | Path,
    race: int,
    **extra: Any,
) -> dict[str, Any]:
    client_dir = Path(client_dir).resolve()
    link = read_client_link(client_dir) or {"format": 1}
    link.update(
        {
            "format": 1,
            "game_id": game_id,
            "host_dir": str(Path(host_dir).resolve()),
            "race": int(race),
        }
    )
    link.update(extra)
    _write_json(client_dir / CLIENT_MARKER, link)
    return link


def unlink_client(client_dir: str | Path) -> bool:
    path = Path(client_dir) / CLIENT_MARKER
    if path.exists():
        path.unlink()
        return True
    return False


def mark_client_trn_copied(client_dir: str | Path, digest: str) -> None:
    """Remember the last TRN hash auto-copied for a client.

    This prevents the watchdog and the client tab from installing the same
    TRN twice.  It is separate from ``last_trn_sha256``, which records the
    TRN actually consumed by a host run.
    """
    client_dir = Path(client_dir).resolve()
    link = read_client_link(client_dir)
    if link is None:
        return
    link["auto_trn_sha256"] = digest
    _write_json(client_dir / CLIENT_MARKER, link)


# ---------------------------------------------------------------------------
# Small file helpers
# ---------------------------------------------------------------------------
def find_file(directory: Path, name: str) -> Path | None:
    """Case-insensitive lookup in one directory."""
    if not directory.is_dir():
        return None
    wanted = name.lower()
    for entry in directory.iterdir():
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_spec_file(target: Path, source: Path, filename: str) -> None:
    """Copy one spec file, normalising line endings for text specs.

    VPA compares values exactly, so a trailing ``\\r`` from a DOS file makes
    ``Hull = *`` invalid.  ``HULLFUNC.TXT`` additionally has its ``Hull = *``
    wildcard expanded into explicit per-hull blocks (VPA only accepts one hull
    per line); the hull count comes from the source directory's
    ``HULLSPEC.DAT``.  Binary specs must stay untouched.
    """
    raw = source.read_bytes()
    if filename in TEXT_SPEC_FILES:
        raw = raw.replace(b"\r\n", b"\n")
    if filename.upper() == "HULLFUNC.TXT":
        raw = _expand_hull_wildcards(raw, _hull_count(source.parent))
    target.write_bytes(raw)


# ---------------------------------------------------------------------------
# RST parsing
# ---------------------------------------------------------------------------
def read_rst_planets(rst_path: str | Path) -> list[tuple[int, int]]:
    """Return ``(player_id, planet_id)`` pairs from RST section 3."""
    raw = Path(rst_path).read_bytes()
    if len(raw) < 32:
        return []
    pointer = struct.unpack_from("<I", raw, 8)[0]
    if pointer == 0:
        return []
    offset = pointer - 1
    if offset < 0 or offset + 2 > len(raw):
        return []
    count = struct.unpack_from("<H", raw, offset)[0]
    result: list[tuple[int, int]] = []
    for index in range(count):
        start = offset + 2 + index * F.PLANET_STRUCT.size
        if start + F.PLANET_STRUCT.size > len(raw):
            break
        player, planet = struct.unpack_from("<HH", raw, start)
        result.append((int(player), int(planet)))
    return result


def rst_owned_planets(rst_path: str | Path, race: int | None = None) -> set[int]:
    owned: set[int] = set()
    for player, planet in read_rst_planets(rst_path):
        if player and (race is None or player == race):
            owned.add(planet)
    return owned


# VPA password blocks are 20 bytes: 10 bytes of value masked by the next
# 10 bytes.  In GEN<race>.DAT the block sits at an absolute offset.
GEN_PASSWORD_OFFSET = 0x6C
GEN_PASSWORD_MARKER = 0x8D


def _decode_password(data: bytes, offset: int) -> str | None:
    """Decode a 20-byte VPA password block at ``offset``.

    VPA computes ``value[i] - mask[9-i] + 32`` and stops at the first
    non-printable byte.  Returns ``None`` when the block does not fit.
    """
    if offset < 0 or offset + 20 > len(data):
        return None
    mask = data[offset + 10 : offset + 20]
    chars: list[str] = []
    for index in range(10):
        code = data[offset + index] - mask[9 - index] + 32
        if not 32 <= code <= 126:
            break
        chars.append(chr(code))
    return "".join(chars)


def _rst_password(data: bytes) -> tuple[int, str] | None:
    """Decode the player password stored in an RST, the way VPA does.

    The password is ten bytes at ``base + 108`` masked by the ten bytes
    that follow it, where ``base`` is the generation pointer from the
    32-byte header minus one.  Returns ``(base, password)`` or ``None``
    when the file is too short or the pointer is out of bounds.
    """
    if len(data) < 32:
        return None
    gen = struct.unpack_from("<I", data, 24)[0]
    base = gen - 1
    if base < 0 or base + 128 > len(data):
        return None
    password = _decode_password(data, base + 108)
    if password is None:
        return None
    return base, password


def _normalize_password_field(path: Path, base: int) -> bool:
    """Write ``NOPASSWORD`` into an empty 20-byte password block.

    ``base`` is the start of the surrounding structure, so the block
    lives at ``base + 108``.  VPA decrypts an empty field as ten spaces
    and then asks the player for a password; classic hosts write the
    literal ``NOPASSWORD`` instead.  Files that are too short, unreadable
    or carry a real password are left untouched and never raise.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if base < 0 or base + 128 > len(data):
        return False
    password = _decode_password(data, base + 108)
    if password is None or password.strip():
        return False
    try:
        path.write_bytes(
            data[: base + 108] + b"NOPASSWORD" + b" " * 10 + data[base + 128 :]
        )
    except OSError:
        return False
    return True


def _normalize_rst_password(path: Path) -> bool:
    """Normalize the password field of a client RST."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError:
        return False
    decoded = _rst_password(data)
    if decoded is None:
        return False
    return _normalize_password_field(path, decoded[0])


def _normalize_gen_password(path: Path) -> bool:
    """Normalize the password field of a client ``GEN<race>.DAT``.

    VPA reads the password from GEN when the unpacked data already
    exists, so patching the RST alone is not enough.  Marker 13 means the
    password uses VPA's alternative encoding (each byte minus 50); such
    files are left alone.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < GEN_PASSWORD_MARKER + 2:
        return False
    if struct.unpack_from("<H", data, GEN_PASSWORD_MARKER)[0] == 13:
        return False
    return _normalize_password_field(path, 0)


def _normalize_client_passwords(client_dir: Path, race: int) -> None:
    """Drop password prompts for the client copies of RST and GEN."""
    rst = find_file(client_dir, f"player{race}.rst")
    if rst is not None:
        _normalize_rst_password(rst)
    gen = find_file(client_dir, f"GEN{race}.DAT")
    if gen is not None:
        _normalize_gen_password(gen)


def detect_race(client_dir: str | Path) -> int:
    """Find the race of a client directory without guessing silently."""
    client_dir = Path(client_dir).resolve()
    if not client_dir.is_dir():
        raise FileNotFoundError(f"клиентский каталог не найден: {client_dir}")

    preference = {"rst": 0, "trn": 1, "db": 2, "dat": 3}
    candidates: list[tuple[int, int]] = []
    for entry in client_dir.iterdir():
        if not entry.is_file():
            continue
        match = CLIENT_FILE_RE.match(entry.name)
        if not match:
            continue
        kind, number = match.group(1).lower(), int(match.group(2))
        if kind == "player":
            ext = match.group(3).lower()
            rank = preference.get(ext, 9)
        elif kind == "vpa":
            rank = preference["db"]
        else:  # util
            rank = preference["dat"]
        if 1 <= number <= F.MAX_RACE_NUMBER:
            candidates.append((rank, number))
    distinct = sorted({number for _, number in candidates})
    if len(distinct) > 1:
        raise ValueError(
            f"в {client_dir} найдены файлы нескольких рас ({', '.join(map(str, distinct))}); "
            "укажите расу вручную"
        )
    if candidates:
        candidates.sort()
        return candidates[0][1]

    # Fall back to the owner field of the first RST planet record.
    for entry in sorted(client_dir.glob("*.rst")):
        players = [player for player, _ in read_rst_planets(entry) if player]
        if players:
            return max(set(players), key=players.count)
    for entry in sorted(client_dir.glob("*.RST")):
        players = [player for player, _ in read_rst_planets(entry) if player]
        if players:
            return max(set(players), key=players.count)
    raise ValueError(
        f"не удалось определить расу в {client_dir}: нет PLAYERx.RST/TRN/UTILx.DAT"
    )


# ---------------------------------------------------------------------------
# Turn timestamps
# ---------------------------------------------------------------------------
def _parse_turn_timestamp(date_raw: bytes, time_raw: bytes) -> datetime | None:
    date_text = date_raw.decode("ascii", errors="ignore").strip(" \x00")
    time_text = time_raw.decode("ascii", errors="ignore").strip(" \x00")
    if not date_text or not time_text:
        return None
    try:
        return datetime.strptime(f"{date_text} {time_text}", "%m-%d-%Y %H:%M:%S")
    except ValueError:
        return None


def read_lastturn_timestamp(game_dir: str | Path) -> datetime | None:
    path = Path(game_dir) / F.FN_LASTTURN_HST
    if not path.exists():
        return None
    raw = path.read_bytes()
    if len(raw) < 18:
        return None
    return _parse_turn_timestamp(raw[0:10], raw[10:18])


def _turn_stamp_at(data: bytes, offset: int) -> datetime | None:
    """Parse an 18-byte ASCII date+time stamp at ``offset``."""
    if offset < 0 or offset + 18 > len(data):
        return None
    return _parse_turn_timestamp(data[offset : offset + 10], data[offset + 10 : offset + 18])


def rst_turn_timestamp(path: str | Path) -> datetime | None:
    """Return the turn stamp embedded in an RST.

    Some RST variants start with the 18-byte ASCII stamp, but a real PHost
    RST starts with binary section pointers: the stamp (date 10 bytes +
    time 8 bytes) sits exactly 146 bytes before EOF.
    """
    raw = Path(path).read_bytes()
    stamp = _turn_stamp_at(raw, 0)
    if stamp is not None:
        return stamp
    return _turn_stamp_at(raw, len(raw) - 146)


def gen_turn_timestamp(path: str | Path) -> datetime | None:
    """Return the turn stamp at the start of ``GEN<race>.DAT``.

    VPA copies the RST stamp into the beginning of GEN when it unpacks a
    turn, so GEN tells us which turn the client data was unpacked from.
    """
    raw = Path(path).read_bytes()
    return _turn_stamp_at(raw, 0)


def client_has_new_turn(
    rst: str | Path | None, gen: str | Path | None
) -> bool:
    """Whether the client RST is newer than the unpacked GEN data."""
    if rst is None:
        return False
    if gen is None:
        # Nothing unpacked yet: the RST is all the client has.
        return True
    try:
        rst_stamp = rst_turn_timestamp(rst)
        gen_stamp = gen_turn_timestamp(gen)
    except OSError:
        return False
    if rst_stamp is not None and gen_stamp is not None:
        return rst_stamp > gen_stamp
    # Unparseable stamps: fall back to the raw 18-byte ASCII comparison.
    try:
        return Path(rst).read_bytes()[:18] > Path(gen).read_bytes()[:18]
    except OSError:
        return False


def read_trn_header(path: str | Path) -> dict[str, Any]:
    raw = Path(path).read_bytes()
    if len(raw) < 28:
        raise ValueError(f"TRN слишком короткий: {path}")
    return {
        "player": struct.unpack_from("<H", raw, 0)[0],
        "commands": struct.unpack_from("<I", raw, 2)[0],
        "timestamp": _parse_turn_timestamp(raw[6:16], raw[16:24]),
        "checksum": struct.unpack_from("<H", raw, 26)[0],
    }


def trn_is_fresh(trn_path: str | Path, game_dir: str | Path) -> bool:
    header = read_trn_header(trn_path)
    timestamp = header["timestamp"]
    if timestamp is None:
        return False
    lastturn = read_lastturn_timestamp(game_dir)
    if lastturn is None:
        return True
    # A TRN inherits the timestamp of the RST it was made from, and the RST
    # carries the moment ``lastturn.hst`` was written.  The TRN for the
    # current turn therefore has exactly the same stamp as lastturn, so
    # only ``<`` means stale; ``>=`` accepts the current turn and anything
    # newer.
    return timestamp >= lastturn


# ---------------------------------------------------------------------------
# Client discovery and status
# ---------------------------------------------------------------------------
def find_clients_for_game(
    game_dir: str | Path, clients_root: str | Path
) -> list[tuple[Path, dict[str, Any]]]:
    game_dir = Path(game_dir).resolve()
    marker = ensure_game_marker(game_dir)
    game_id = marker["game_id"]
    clients_root = Path(clients_root)
    result: list[tuple[Path, dict[str, Any]]] = []
    if not clients_root.is_dir():
        return result
    for entry in sorted(clients_root.iterdir()):
        if not entry.is_dir():
            continue
        link = read_client_link(entry)
        if not link:
            continue
        same_id = link.get("game_id") == game_id
        host_dir = link.get("host_dir")
        same_path = False
        if host_dir:
            try:
                same_path = Path(host_dir).resolve() == game_dir
            except OSError:
                same_path = False
        if same_id or same_path:
            result.append((entry.resolve(), link))
    return result


def client_status(client_dir: str | Path) -> dict[str, Any]:
    client_dir = Path(client_dir).resolve()
    link = read_client_link(client_dir)
    race: int | None = None
    try:
        race = detect_race(client_dir)
    except (ValueError, FileNotFoundError):
        race = None
    game_dir = Path(link["host_dir"]).resolve() if link and link.get("host_dir") else None
    host_turn = None
    if game_dir and (game_dir / F.FN_NEXTTURN_HST).exists():
        host_turn = F.read_turn_number(game_dir / F.FN_NEXTTURN_HST)
    resolved_race = race or (link.get("race") if link else None)
    rst = find_file(client_dir, f"player{resolved_race}.rst") if resolved_race else None
    trn = find_file(client_dir, f"player{resolved_race}.trn") if resolved_race else None
    gen = find_file(client_dir, f"GEN{resolved_race}.DAT") if resolved_race else None
    return {
        "path": str(client_dir),
        "name": client_dir.name,
        "race": resolved_race,
        "linked": bool(link and game_dir and game_dir.is_dir()),
        "game_id": link.get("game_id") if link else None,
        "host_dir": str(game_dir) if game_dir else None,
        "host_turn": host_turn,
        "turn": host_turn,
        "new_turn": client_has_new_turn(rst, gen),
        "ready": bool(link.get("ready", False)) if link else False,
        "last_turn_installed": link.get("last_turn_installed") if link else None,
        "has_rst": bool(rst),
        "has_trn": bool(trn),
        "trn_size": trn.stat().st_size if trn else 0,
    }


def list_clients(clients_root: str | Path) -> list[dict[str, Any]]:
    clients_root = Path(clients_root)
    result: list[dict[str, Any]] = []
    if not clients_root.is_dir():
        return result
    for entry in sorted(clients_root.iterdir()):
        if not entry.is_dir():
            continue
        has_marker = (entry / CLIENT_MARKER).exists()
        has_player_files = any(
            CLIENT_FILE_RE.match(child.name)
            for child in entry.iterdir()
            if child.is_file()
        )
        if not (has_marker or has_player_files):
            continue
        result.append(client_status(entry))
    return result


def game_client_races(
    game_dir: str | Path, clients_root: str | Path
) -> dict[str, Any]:
    """Return the launch state of all 11 races for one host game.

    ``state`` is the colour used by the Host tab:

    * ``gray``   — no client directory is linked to this race;
    * ``yellow`` — a new turn is waiting in the client: an RST is present and
      there is no TRN for the current host turn yet;
    * ``green``  — the client has a TRN and no new RST is waiting (after VPA
      exits the RST is archived and the TRN is ready for the host).

    ``trn_status`` separately reports the TRN in the *host* directory.
    """
    game_dir = Path(game_dir).resolve()
    nextturn = game_dir / F.FN_NEXTTURN_HST
    current_turn = F.read_turn_number(nextturn) if nextturn.exists() else 0
    lastturn = read_lastturn_timestamp(game_dir)

    linked: dict[int, tuple[Path, dict[str, Any]]] = {}
    for client_dir, link in find_clients_for_game(game_dir, clients_root):
        race = link.get("race")
        if not race:
            try:
                race = detect_race(client_dir)
            except (ValueError, FileNotFoundError):
                race = None
        try:
            race = int(race)
        except (TypeError, ValueError):
            continue
        if 1 <= race <= F.MAX_RACE_NUMBER:
            linked.setdefault(race, (client_dir.resolve(), link))

    races: list[dict[str, Any]] = []
    for race in range(1, F.MAX_RACE_NUMBER + 1):
        trn = find_file(game_dir, f"player{race}.trn")
        trn_status = "missing"
        timestamp = None
        if trn is not None:
            try:
                timestamp = read_trn_header(trn)["timestamp"]
            except (OSError, ValueError):
                timestamp = None
            if timestamp is None:
                trn_status = "invalid"
            elif lastturn is not None and timestamp < lastturn:
                trn_status = "stale"
            else:
                trn_status = "fresh"

        entry: dict[str, Any] = {
            "race": race,
            "linked": race in linked,
            "client": None,
            "client_name": None,
            "has_rst": False,
            "has_trn": False,
            "new_rst": False,
            "host_trn": str(trn) if trn else None,
            "trn_status": trn_status,
            "trn_timestamp": timestamp.isoformat(sep=" ") if timestamp else None,
            "deploy_name": f"PL{race}_{game_dir.name}",
        }
        if race in linked:
            client_dir, _link = linked[race]
            status = client_status(client_dir)
            new_rst = bool(status.get("new_turn"))
            has_rst = bool(status.get("has_rst"))
            has_trn = bool(status.get("has_trn"))
            # A TRN made from the current turn is stamped like ``lastturn``.
            # While VPA is open (and after it exits) the RST may briefly be
            # gone or already archived, but the TRN is what matters:
            #   RST waiting + no TRN for this turn -> yellow
            #   TRN present (current or already consumed) -> green
            trn_fresh = False
            client_trn = find_file(client_dir, f"player{race}.trn")
            if client_trn is not None:
                try:
                    trn_fresh = trn_is_fresh(client_trn, game_dir)
                except (OSError, ValueError):
                    trn_fresh = False
            if has_rst and not trn_fresh:
                state = "yellow"
            elif has_trn:
                state = "green"
            else:
                state = "yellow"
            entry.update(
                {
                    "client": str(client_dir),
                    "client_name": client_dir.name,
                    "has_rst": has_rst,
                    "has_trn": has_trn,
                    "new_rst": new_rst,
                }
            )
        else:
            state = "gray"
        entry["state"] = state
        races.append(entry)

    return {"game": game_dir.name, "turn": current_turn, "races": races}


def delete_client_directory(
    client_dir: str | Path, clients_root: str | Path
) -> bool:
    """Remove a client directory, never the clients root itself."""
    client_dir = Path(client_dir).resolve()
    clients_root = Path(clients_root).resolve()
    if client_dir == clients_root or clients_root not in client_dir.parents:
        raise ValueError(f"нельзя удалить каталог вне {clients_root}: {client_dir}")
    if not client_dir.is_dir():
        raise FileNotFoundError(f"каталог не найден: {client_dir}")
    shutil.rmtree(client_dir)
    return True


# ---------------------------------------------------------------------------
# Auto-detection by RST ownership
# ---------------------------------------------------------------------------
def auto_detect_game(
    client_dir: str | Path,
    games_root: str | Path,
    *,
    race: int | None = None,
) -> list[dict[str, Any]]:
    client_dir = Path(client_dir).resolve()
    if race is None:
        try:
            race = detect_race(client_dir)
        except (ValueError, FileNotFoundError):
            return []
    rst = find_file(client_dir, f"player{race}.rst")
    if rst is None:
        return []
    owned = rst_owned_planets(rst, race)
    if not owned:
        return []

    candidates: list[dict[str, Any]] = []
    for game_dir in sorted(Path(games_root).iterdir()):
        if not game_dir.is_dir():
            continue
        pdata = game_dir / F.FN_PDATA_HST
        if not pdata.exists():
            continue
        try:
            planets = F.read_planet_file(pdata)
        except (OSError, ValueError):
            continue
        host_owned = {p.Id for p in planets if p.pNum == race}
        if not host_owned:
            continue
        intersection = len(owned & host_owned)
        union = len(owned | host_owned)
        score = intersection / union if union else 0.0
        # The fixed homeworld alone is not enough: every standard game has it.
        if intersection >= 2 and score >= 0.4:
            marker = ensure_game_marker(game_dir)
            candidates.append(
                {
                    "name": game_dir.name,
                    "path": str(game_dir.resolve()),
                    "game_id": marker["game_id"],
                    "race": race,
                    "score": round(score, 3),
                    "intersection": intersection,
                    "host_planets": len(host_owned),
                }
            )
    candidates.sort(key=lambda item: (-item["score"], item["name"].lower()))
    return candidates


# ---------------------------------------------------------------------------
# TRN preparation
# ---------------------------------------------------------------------------
def prepare_turn(game_dir: str | Path, clients_root: str | Path) -> dict[str, Any]:
    """Inspect the host's TRN files for every race 1..11.

    The TRN is always read from the game directory of the host; client
    directories are only used to attach the linked client to its race.
    """
    game_dir = Path(game_dir).resolve()
    marker = ensure_game_marker(game_dir)
    nextturn = game_dir / F.FN_NEXTTURN_HST
    current_turn = F.read_turn_number(nextturn) if nextturn.exists() else 0
    lastturn = read_lastturn_timestamp(game_dir)

    client_by_race: dict[int, Path] = {}
    for client_dir, link in find_clients_for_game(game_dir, clients_root):
        race = link.get("race")
        if not race:
            try:
                race = detect_race(client_dir)
            except (ValueError, FileNotFoundError):
                race = None
        if race is not None:
            try:
                race = int(race)
            except (TypeError, ValueError):
                race = None
        if race and 1 <= race <= F.MAX_RACE_NUMBER:
            client_by_race.setdefault(race, client_dir)

    races: list[dict[str, Any]] = []
    for race in range(1, F.MAX_RACE_NUMBER + 1):
        trn = find_file(game_dir, f"player{race}.trn")
        timestamp = None
        digest = None
        status = "missing"
        if trn is not None:
            digest = sha256_file(trn)
            try:
                timestamp = read_trn_header(trn)["timestamp"]
            except (OSError, ValueError):
                timestamp = None
            if timestamp is None:
                status = "invalid"
            elif lastturn is not None and timestamp < lastturn:
                status = "stale"
            else:
                # Equality is a fresh TRN: the TRN inherits the RST stamp,
                # and the RST has exactly the lastturn timestamp.
                status = "fresh"
        races.append(
            {
                "race": race,
                "status": status,
                "trn": str(trn) if trn else None,
                "timestamp": timestamp.isoformat(sep=" ") if timestamp else None,
                "sha256": digest,
                "client": str(client_by_race[race]) if race in client_by_race else None,
            }
        )

    counts = {
        status: sum(1 for item in races if item["status"] == status)
        for status in ("fresh", "missing", "stale", "invalid")
    }
    blocking = [
        item
        for item in races
        if item["status"] in ("stale", "invalid")
        or (item["status"] == "missing" and item["client"])
    ]
    return {
        "game": game_dir.name,
        "game_id": marker["game_id"],
        "turn": current_turn,
        "lastturn": lastturn.isoformat(sep=" ") if lastturn else None,
        "races": races,
        "counts": counts,
        "ready": not blocking,
    }


def _archive_trn(game_dir: Path, race: int, turn: int) -> Path | None:
    source = find_file(game_dir, f"player{race}.trn")
    if source is None:
        return None
    archive = game_dir / "trn"
    archive.mkdir(exist_ok=True)
    target = archive / f"player{race}-turn{turn}.trn"
    counter = 1
    while target.exists():
        target = archive / f"player{race}-turn{turn}-{counter}.trn"
        counter += 1
    source.replace(target)
    return target


def apply_prepared_trns(game_dir: str | Path, report: dict[str, Any]) -> list[dict[str, Any]]:
    game_dir = Path(game_dir).resolve()
    turn = report.get("turn", 0)
    installed: list[dict[str, Any]] = []
    for item in report.get("races", []):
        if item.get("status") != "fresh" or not item.get("trn"):
            continue
        race = item.get("race")
        if not race:
            continue
        source = Path(item["trn"])
        target = game_dir / f"player{race}.trn"
        # The report reads TRNs from the host directory itself.  Never
        # archive or overwrite a file that is already the target: doing so
        # would move the current turn orders away before PHost runs.
        if source.resolve() == target.resolve():
            continue
        existing = find_file(game_dir, target.name)
        if existing is not None:
            try:
                if source.samefile(existing):
                    continue
            except OSError:
                pass
        _archive_trn(game_dir, race, turn)
        target.write_bytes(source.read_bytes())
        installed.append(
            {
                "race": race,
                "client": item.get("client"),
                "target": str(target),
                "sha256": item.get("sha256"),
            }
        )
    return installed


def mark_trns_applied(
    report: dict[str, Any], clients_root: str | Path, game_dir: str | Path, turn: int
) -> None:
    """Remember which host TRN was consumed, per linked client."""
    for item in report.get("races", []):
        if item.get("status") != "fresh" or not item.get("client"):
            continue
        client_dir = Path(item["client"])
        link = read_client_link(client_dir)
        if not link:
            continue
        link["last_trn_sha256"] = item.get("sha256")
        link["last_trn_turn"] = turn
        _write_json(client_dir / CLIENT_MARKER, link)


# A real TRN is a few KiB; the bounds only reject empty or absurd files.
TRN_MIN_SIZE = 1
TRN_MAX_SIZE = 2 * 1024 * 1024


class TrnInstallError(Exception):
    """Client TRN installation failed.

    ``reason`` is one of ``not_linked``, ``no_game``, ``no_trn`` or
    ``size``; the web layer maps it to the matching HTTP status.
    """

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


def install_client_trn(
    client_dir: str | Path, *, race: int | None = None
) -> dict[str, Any]:
    """Copy a client's ``PLAYERx.TRN`` into its linked host game directory.

    The TRN is looked up case-insensitively and stored under the canonical
    lower-case name.  An existing host TRN (whatever its case) is preserved
    as ``player<race>.trn.bak`` before it is overwritten.  The game
    directory is never created: a missing one is an error.

    Raises :class:`TrnInstallError` with a ``reason`` of ``not_linked``,
    ``no_game``, ``no_trn`` or ``size``.
    """
    client_dir = Path(client_dir).resolve()
    link = read_client_link(client_dir)
    if link is None:
        raise TrnInstallError(
            f"{client_dir} не связан с игрой хоста", "not_linked"
        )
    host_dir = link.get("host_dir")
    game_dir = Path(host_dir).resolve() if host_dir else None
    if game_dir is None or not game_dir.is_dir():
        raise TrnInstallError(
            f"каталог игры хоста не найден: {host_dir or '—'}", "no_game"
        )

    if race is None:
        race = link.get("race")
    if not race:
        try:
            race = detect_race(client_dir)
        except (ValueError, FileNotFoundError) as exc:
            raise TrnInstallError(
                f"не удалось определить расу клиента: {exc}", "no_trn"
            ) from exc
    race = int(race)

    source = find_file(client_dir, f"player{race}.trn")
    if source is None:
        raise TrnInstallError(
            f"player{race}.trn не найден в {client_dir}", "no_trn"
        )
    size = source.stat().st_size
    if not TRN_MIN_SIZE <= size <= TRN_MAX_SIZE:
        raise TrnInstallError(
            f"player{race}.trn имеет недопустимый размер: {size} байт "
            f"(ожидается 1..{TRN_MAX_SIZE})",
            "size",
        )

    target = game_dir / f"player{race}.trn"
    existing = find_file(game_dir, target.name)
    overwritten = existing is not None
    if existing is not None:
        shutil.copy2(existing, game_dir / f"{target.name}.bak")
    shutil.copy2(source, target)
    if existing is not None and existing != target:
        # Keep a single, canonically named TRN in the game directory.
        existing.unlink()

    return {
        "ok": True,
        "source": str(source),
        "target": str(target),
        "size": size,
        "sha256": sha256_file(source),
        "overwritten": overwritten,
    }


# ---------------------------------------------------------------------------
# RST synchronisation
# ---------------------------------------------------------------------------
def sync_client_from_host(
    client_dir: str | Path,
    game_dir: str | Path,
    *,
    race: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    client_dir = Path(client_dir).resolve()
    game_dir = Path(game_dir).resolve()
    link = read_client_link(client_dir)
    if link is None:
        raise ValueError(f"{client_dir} не связан с игрой хоста")
    if race is None:
        race = link.get("race") or detect_race(client_dir)
    race = int(race)
    rst = game_dir / f"player{race}.rst"
    if not rst.exists():
        raise FileNotFoundError(
            f"player{race}.rst ещё не создан в {game_dir}; сначала прокрутите ход"
        )
    current_turn = F.read_turn_number(game_dir / F.FN_NEXTTURN_HST)
    rst_digest = sha256_file(rst)
    client_rst = find_file(client_dir, f"player{race}.rst")
    fresh_enough = (
        not force
        and link.get("last_turn_installed") == current_turn
        and link.get("last_rst_sha256") == rst_digest
    )
    if fresh_enough:
        return {
            "copied": [],
            "turn": current_turn,
            "race": race,
            "updated": False,
        }

    if client_rst is not None:
        archive_client_rst(client_dir, race)

    copied: list[str] = []
    for template in SPEC_FILES:
        filename = template.format(race=race)
        # Case-insensitive: the master may write ``hullfunc.txt`` while VPA
        # needs the canonical ``HULLFUNC.TXT`` name in the client directory.
        source = find_file(game_dir, filename)
        if source is None:
            continue
        target = client_dir / filename
        _write_spec_file(target, source, filename)
        copied.append(filename)

    link.update(
        {
            "race": race,
            "last_turn_installed": current_turn,
            "last_rst_sha256": rst_digest,
        }
    )
    _write_json(client_dir / CLIENT_MARKER, link)
    return {
        "copied": copied,
        "turn": current_turn,
        "race": race,
        "updated": True,
    }


def _rst_archive_target(client_dir: Path, rst: Path) -> Path:
    archive = client_dir / "RST-ARC"
    archive.mkdir(exist_ok=True)
    stem = rst.stem  # например "player1"
    counter = 1
    while (archive / f"{stem}_{counter}.DAT").exists():
        counter += 1
    return archive / f"{stem}_{counter}.DAT"


def copy_client_rst_to_archive(client_dir: str | Path, race: int) -> Path | None:
    """Скопировать RST клиента в RST-ARC, не удаляя оригинал."""
    client_dir = Path(client_dir).resolve()
    rst = find_file(client_dir, f"player{race}.rst")
    if rst is None:
        return None
    target = _rst_archive_target(client_dir, rst)
    shutil.copy2(rst, target)
    return target


def archive_client_rst(
    client_dir: str | Path, race: int, turn: int | None = None
) -> Path | None:
    """Move a consumed client RST into ``RST-ARC``.

    VPA only needs the RST to unpack a turn; afterwards it lives in GEN/DAT
    files.  Keeping the processed RST out of the client root makes the
    "new RST arrived" state unambiguous in the web panel.

    ``turn`` is accepted for compatibility with older callers; the archive
    file is named ``<stem>_<N>.DAT``.
    """
    client_dir = Path(client_dir).resolve()
    rst = find_file(client_dir, f"player{race}.rst")
    if rst is None:
        return None
    target = _rst_archive_target(client_dir, rst)
    rst.replace(target)
    return target


# ---------------------------------------------------------------------------
# VPA launch
# ---------------------------------------------------------------------------
# Preferred terminal emulators, tried in order.  ``gnome-terminal`` wants
# ``--`` before the command; every other one accepts ``-e``.
TERMINALS = (
    "x-terminal-emulator",
    "gnome-terminal",
    "xfce4-terminal",
    "mate-terminal",
    "konsole",
    "xterm",
    "kitty",
    "alacritty",
)


def normalize_vpa_env_options(options: dict[str, Any] | None = None) -> dict[str, str]:
    """Validate and normalize VPA_* env options for launch/subprocess.

    Accepted keys (all optional):
      - vpa_scale: int 1..800 or string ('1'..'800', 'fullscreen', 'full', 'max')
      - vpa_fullscreen: bool (wins over vpa_scale and sets VPA_SCALE=fullscreen)
      - vpa_graph_backend: 'auto' | 'x11' | 'wayland'
      - vpa_graph_plugin_dir: absolute path
      - vpa_graph_debug: bool
      - vpa_graph_dump: prefix string
    """
    if not options:
        return {}
    env: dict[str, str] = {}

    fullscreen = options.get("vpa_fullscreen") is True
    scale = options.get("vpa_scale")
    if fullscreen:
        env["VPA_SCALE"] = "fullscreen"
    elif scale is not None and str(scale).strip() != "":
        raw = str(scale).strip().lower()
        if raw in {"fullscreen", "full", "max"}:
            env["VPA_SCALE"] = raw
        else:
            try:
                n = int(raw)
            except ValueError as exc:
                raise ValueError(
                    f"VPA_SCALE должен быть числом 1..800 или fullscreen/full/max: {scale!r}"
                ) from exc
            if not 1 <= n <= 800:
                raise ValueError(f"VPA_SCALE вне диапазона 1..800: {n}")
            env["VPA_SCALE"] = str(n)

    backend = options.get("vpa_graph_backend")
    if backend is not None and str(backend).strip() != "":
        b = str(backend).strip().lower()
        if b not in {"auto", "x11", "wayland"}:
            raise ValueError(
                f"VPA_GRAPH_BACKEND должен быть auto/x11/wayland: {backend!r}"
            )
        if b != "auto":
            env["VPA_GRAPH_BACKEND"] = b

    plugin_dir = options.get("vpa_graph_plugin_dir")
    if plugin_dir is not None and str(plugin_dir).strip() != "":
        p = str(plugin_dir).strip()
        if not os.path.isabs(p):
            raise ValueError("VPA_GRAPH_PLUGIN_DIR должен быть абсолютным путём")
        env["VPA_GRAPH_PLUGIN_DIR"] = p

    if options.get("vpa_graph_debug") is True:
        env["VPA_GRAPH_DEBUG"] = "1"

    dump = options.get("vpa_graph_dump")
    if dump is not None and str(dump).strip() != "":
        d = str(dump).strip()
        if any(c in d for c in "\r\n\x00"):
            raise ValueError("VPA_GRAPH_DUMP содержит недопустимые символы")
        env["VPA_GRAPH_DUMP"] = d

    return env


# Raw VPA_* variables a client launch may set.  The web API accepts
# exactly these keys in ``LaunchRequest.env``; anything else is a mistake
# (a typo would silently do nothing), so it is rejected.
VPA_ENV_KEYS = (
    "VPA_SCALE",
    "VPA_GRAPH_BACKEND",
    "VPA_GRAPH_PLUGIN_DIR",
    "VPA_GRAPH_DEBUG",
    "VPA_GRAPH_DUMP",
)

_VPA_SCALE_RE = re.compile(r"^(?:\d+|full|fullscreen|max)$", re.I)


def normalize_vpa_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Validate a raw ``VPA_*`` environment mapping.

    Unknown keys raise :class:`ValueError` (the API maps that to 400).
    Accepted values:
      - ``VPA_SCALE``: digits or ``full``/``fullscreen``/``max``
      - ``VPA_GRAPH_BACKEND``: ``auto``/``x11``/``wayland``
      - ``VPA_GRAPH_DEBUG``: ``1``
      - ``VPA_GRAPH_PLUGIN_DIR`` / ``VPA_GRAPH_DUMP``: non-empty text
    """
    if not env:
        return {}
    result: dict[str, str] = {}
    for key, value in env.items():
        if key not in VPA_ENV_KEYS:
            raise ValueError(
                f"неизвестная переменная окружения VPA: {key!r}; "
                f"разрешены: {', '.join(VPA_ENV_KEYS)}"
            )
        text = "" if value is None else str(value).strip()
        if key == "VPA_SCALE":
            if not _VPA_SCALE_RE.match(text):
                raise ValueError(
                    f"VPA_SCALE должен быть числом, full, fullscreen или max: {value!r}"
                )
            result[key] = text.lower() if not text.isdigit() else text
        elif key == "VPA_GRAPH_BACKEND":
            backend = text.lower()
            if backend not in {"auto", "x11", "wayland"}:
                raise ValueError(
                    f"VPA_GRAPH_BACKEND должен быть auto/x11/wayland: {value!r}"
                )
            result[key] = backend
        elif key == "VPA_GRAPH_DEBUG":
            if text != "1":
                raise ValueError(f"VPA_GRAPH_DEBUG допускает только '1': {value!r}")
            result[key] = "1"
        else:
            if not text:
                raise ValueError(f"{key} не может быть пустым")
            if key == "VPA_GRAPH_DUMP" and any(c in text for c in "\r\n\x00"):
                raise ValueError("VPA_GRAPH_DUMP содержит недопустимые символы")
            result[key] = text
    return result


def _shell_env_prefix(env: dict[str, str]) -> str:
    if not env:
        return ""
    return "".join(f"export {k}={shlex.quote(v)}; " for k, v in env.items())


def _find_terminal() -> str:
    for name in TERMINALS:
        if shutil.which(name):
            return name
    raise FileNotFoundError(
        "не найден терминал; попробованы: " + ", ".join(TERMINALS)
    )


def _terminal_command(terminal: str, script: str) -> list[str]:
    inner = ["bash", "-c", script]
    if terminal == "gnome-terminal":
        return [terminal, "--", *inner]
    return [terminal, "-e", *inner]


def launch_client(
    client_dir: str | Path,
    *,
    vpa_bin: str | Path | None,
    vpa_dir: str | Path | None,
    race: int | None = None,
    dry_run: bool = False,
    env_options: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    client_dir = Path(client_dir).resolve()
    if race is None:
        race = detect_race(client_dir)
    race = int(race)
    if vpa_bin is None:
        raise FileNotFoundError("путь к VPA не задан в настройках")
    binary = Path(vpa_bin).resolve()
    if not binary.exists():
        raise FileNotFoundError(f"VPA не найден: {binary}")
    directory = Path(vpa_dir).resolve() if vpa_dir else binary.parent
    missing = [name for name in VPA_REQUIRED if not find_file(directory, name)]
    if missing:
        raise FileNotFoundError(
            "рядом с VPA не хватает файлов: " + ", ".join(missing)
        )

    # ``env_options`` is the older high-level form; ``env`` carries raw
    # VPA_* variables from the client tab and wins on conflicts.
    vpa_env = {
        **normalize_vpa_env_options(env_options),
        **normalize_vpa_env(env),
    }
    env_prefix = _shell_env_prefix(vpa_env)
    process_env = {**os.environ, **vpa_env}

    rst = find_file(client_dir, f"player{race}.rst")
    gen = find_file(client_dir, f"GEN{race}.DAT")
    needs_unpack = client_has_new_turn(rst, gen)

    command = [str(binary), str(race), str(client_dir)]
    # ``/B`` unpacks a new RST, refreshes the VPA database and exits, so it
    # runs before the interactive window and answers the "New RST file(s)
    # found! Unpack (y/n)?" prompt in advance.
    prep_command = [*command, "/B"]

    terminal = _find_terminal()
    # Interactive VPA asks for the player password on stdin, so it has to
    # run inside a terminal window: the window keeps stdin attached and
    # shows the GUI once the password is entered.
    script = (
        f"cd {shlex.quote(str(directory))} && "
        f"{env_prefix}"
        f"{shlex.quote(str(binary))} {shlex.quote(str(race))} "
        f"{shlex.quote(str(client_dir))}; "
        "ec=$?; if [ $ec -ne 0 ]; then echo; "
        'echo "VPA завершился, код $ec"; '
        'read -r -p "Enter для закрытия..."; fi'
    )
    terminal_command = _terminal_command(terminal, script)

    prep: dict[str, Any] = {"exit_code": None, "log_tail": ""}

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "command": command,
            "prep_command": prep_command,
            "terminal_command": terminal_command,
            "race": race,
            "env": vpa_env,
            "needs_unpack": needs_unpack,
            "prep": prep,
        }

    # An RST/GEN that was already sitting in the client directory may
    # still carry the empty password field that makes VPA ask for one.
    _normalize_client_passwords(client_dir, race)

    # Keep a copy of the RST before ``/B``: VPA deletes it after unpacking.
    archived_rst = copy_client_rst_to_archive(client_dir, race)

    output = ""
    try:
        process = subprocess.run(  # noqa: S603 - local admin tool
            prep_command,
            cwd=str(directory),
            env=process_env,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
        )
        exit_code = process.returncode
        output = (process.stdout or "") + (process.stderr or "")
    except subprocess.TimeoutExpired as exc:
        exit_code = -1
        for chunk in (exc.stdout, exc.stderr):
            if isinstance(chunk, bytes):
                output += chunk.decode(errors="replace")
            elif chunk:
                output += chunk
        output += "\n[launch] VPA /B не завершился за 120 секунд"
    tail = _tail_lines(output)
    prep = {"exit_code": exit_code, "log_tail": tail}
    if exit_code != 0:
        raise ValueError(
            f"VPA /B завершился с кодом {exit_code}: {tail or '(пусто)'}"
        )
    # The RST is unpacked into GEN/DAT and saved in RST-ARC, so drop the
    # client copy: a leftover RST would look like a new turn.  On a failed
    # ``/B`` the RST stays where it is (the archive copy already exists).
    rst_after = find_file(client_dir, f"player{race}.rst")
    if rst_after is not None:
        try:
            rst_after.unlink()
        except OSError:
            pass
    # /B may refresh files; normalize again before interactive launch.
    _normalize_client_passwords(client_dir, race)

    process = subprocess.Popen(  # noqa: S603 - local admin tool
        terminal_command,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=process_env,
    )
    # Reap the terminal in the background, otherwise finished launches
    # accumulate as zombie processes.
    threading.Thread(target=process.wait, daemon=True).start()
    # The interactive client rewrites its TRN when it exits.  Remember the
    # hash written right after unpacking, so the watchdog only reacts to a
    # genuinely new file, not to the empty TRN produced by ``/B``.
    trn = find_file(client_dir, f"player{race}.trn")
    initial_trn_sha256 = sha256_file(trn) if trn is not None else None
    return {
        "ok": True,
        "dry_run": False,
        "pid": process.pid,
        "command": command,
        "prep_command": prep_command,
        "terminal_command": terminal_command,
        "race": race,
        "env": vpa_env,
        "needs_unpack": needs_unpack,
        "prep": prep,
        "archived_rst": str(archived_rst) if archived_rst else None,
        "initial_trn_sha256": initial_trn_sha256,
    }


# ---------------------------------------------------------------------------
# Client directory deployment
# ---------------------------------------------------------------------------
def _tail_lines(text: str, lines: int = 40) -> str:
    return "\n".join(text.splitlines()[-lines:])


def _spec_source(game_dir: Path, template: str, filename: str) -> Path | None:
    """Game directory first, then ``assets/specs``, then ``assets/phost``."""
    if template in GAME_ONLY_SPEC:
        return find_file(game_dir, filename)
    for directory in (game_dir, ASSET_ROOT / "specs", ASSET_ROOT / "phost"):
        source = find_file(directory, filename)
        if source is not None:
            return source
    return None


def deploy_client_directory(
    game_dir: str | Path,
    client_dir: str | Path,
    race: int,
    vpa_bin: str | Path | None = None,
    vpa_dir: str | Path | None = None,
    force: bool = False,
    run: bool = True,
) -> dict[str, Any]:
    """Build a client directory from an RST and check it with ``vpa /B``.

    Raises ``ValueError`` when the game has no RST for the race (the API maps
    this to 404), ``FileExistsError`` when the target is occupied and
    ``force`` is false (409), and ``OSError`` when VPA cannot be started.
    """
    game_dir = Path(game_dir).resolve()
    client_dir = Path(client_dir).resolve()
    race = int(race)

    rst_name = f"player{race}.rst"
    if find_file(game_dir, rst_name) is None:
        raise ValueError(
            f"{rst_name} не найден в {game_dir}; сначала прокрутите ход хоста"
        )

    if client_dir.exists() and any(client_dir.iterdir()) and not force:
        raise FileExistsError(
            f"каталог клиента уже существует: {client_dir}; "
            "укажите force=true для перезаписи"
        )
    client_dir.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    missing: list[str] = []
    for template in SPEC_FILES:
        filename = template.format(race=race)
        source = _spec_source(game_dir, template, filename)
        if source is None:
            missing.append(filename)
            continue
        _write_spec_file(client_dir / filename, source, filename)
        copied.append(filename)

    marker = ensure_game_marker(game_dir)
    nextturn = game_dir / F.FN_NEXTTURN_HST
    host_turn = F.read_turn_number(nextturn) if nextturn.exists() else 0
    rst_digest = sha256_file(game_dir / rst_name)

    def write_marker(ready: bool) -> None:
        write_client_link(
            client_dir,
            game_id=marker["game_id"],
            host_dir=game_dir,
            race=race,
            deployed_from=str(game_dir),
            host_turn=host_turn,
            last_turn_installed=host_turn,
            last_rst_sha256=rst_digest,
            ready=ready,
        )

    write_marker(True)

    vpa: dict[str, Any] = {"command": None, "exit_code": None, "stdout_tail": ""}
    ready = True
    if run and vpa_bin is not None:
        command = [str(Path(vpa_bin).resolve()), str(race), str(client_dir), "/B"]
        cwd = str(Path(vpa_dir).resolve()) if vpa_dir else None
        output = ""
        try:
            process = subprocess.run(  # noqa: S603 - local admin tool
                command,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                timeout=120,
            )
            exit_code = process.returncode
            output = (process.stdout or "") + (process.stderr or "")
        except subprocess.TimeoutExpired as exc:
            exit_code = -1
            for chunk in (exc.stdout, exc.stderr):
                if isinstance(chunk, bytes):
                    output += chunk.decode(errors="replace")
                elif chunk:
                    output += chunk
            output += "\n[deploy] VPA не завершился за 120 секунд"
        vpa = {
            "command": command,
            "exit_code": exit_code,
            "stdout_tail": _tail_lines(output),
        }
        ready = exit_code == 0
        write_marker(ready)

    # Only the client copies are normalized; the RST and GEN files in
    # the game directory stay exactly as the host wrote them.
    _normalize_client_passwords(client_dir, race)

    return {
        "ok": ready,
        "path": str(client_dir),
        "name": client_dir.name,
        "copied": copied,
        "missing": missing,
        "vpa": vpa,
        "ready": ready,
    }
