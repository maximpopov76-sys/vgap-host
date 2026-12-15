"""Turn-chain diagnostics.

The host workspace writes an append-only trail to ``turn_chain.log`` so a
turn can be followed from the RST the client receives to the RST the host
generates next turn:

* which ships arrived in a new RST (and for which turn);
* which build commands the client actually wrote into its TRN;
* which ships appeared after the host ran the turn.

The log is deliberately human-readable: it is meant to be read while a
game is being debugged, not parsed by the application.
"""

from __future__ import annotations

import json
import logging
import os
import re
import struct
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import formats as F

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CHAIN_LOG = Path(os.environ.get("VGAP_CHAIN_LOG", PROJECT_ROOT / "turn_chain.log"))

TRN_HEADER = struct.Struct("<hI18sBBh")
TRN_OFFSETS = 29
VER_MARKERS = (b"VER3.5", b"VER3.501", b"VER3.500")
_TIMESTAMP_RE = re.compile(rb"\d{2}-\d{2}-\d{4}\d{2}:\d{2}:\d{2}")

BUILD_OP = 0x35

# Opcode -> mnemonic (subset of make_turn/TRN_STRU.C, enough for a readable log).
TRN_COMMANDS = {
    0x01: "SetSFCod",
    0x02: "Set_Warp",
    0x03: "SetSWtPt",
    0x04: "SetSMiss",
    0x05: "SetSPEnm",
    0x06: "SetS_Tow",
    0x07: "SetSName",
    0x08: "UnldCarg",
    0x09: "TrspCarg",
    0x0A: "SetItcpt",
    0x15: "SetPFCod",
    0x16: "SetPMins",
    0x17: "SetPFacs",
    0x18: "SetPDefs",
    0x1A: "SetPTrit",
    0x1B: "SetPDura",
    0x1C: "SetPMoly",
    0x1D: "SetPClns",
    0x1E: "SetPSupp",
    0x1F: "SetPMone",
    0x20: "SetColTx",
    0x21: "SetNatTx",
    0x22: "Build_SB",
    0x28: "SetBDefs",
    0x29: "SetEngTL",
    0x2A: "SetHulTL",
    0x2B: "SetWepTL",
    0x2C: "SetEngSt",
    0x2D: "SetHulSt",
    0x2E: "SetWepSt",
    0x2F: "SetTLcSt",
    0x30: "SetTrpSt",
    0x31: "SetBFtrs",
    0x32: "ShipInDc",
    0x33: "OperInDc",
    0x34: "SetBMiss",
    0x35: "BuildShp",
    0x36: "SetTrpTL",
    0x3C: "Send_Msg",
    0x3D: "SetNewPw",
}

_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Spec files
# ---------------------------------------------------------------------------
def _clean_name(raw: bytes) -> str:
    text = raw.decode("latin1", errors="replace")
    text = text.replace("\x00", " ").strip()
    return " ".join(text.split())


def read_truehull(path: str | Path) -> list[list[int]]:
    """Return 11 race hull lists (20 slot values each, 1-based hull ids)."""
    raw = Path(path).read_bytes()
    races: list[list[int]] = []
    for race in range(11):
        start = race * 40
        row = [
            struct.unpack_from("<H", raw, start + slot * 2)[0]
            for slot in range(min(20, max(0, (len(raw) - start) // 2)))
        ]
        races.append(row)
    return races


def read_hullspec(path: str | Path) -> dict[int, dict[str, Any]]:
    """Parse ``hullspec.dat`` (105 records, 60 bytes each)."""
    raw = Path(path).read_bytes()
    result: dict[int, dict[str, Any]] = {}
    for index in range(min(105, len(raw) // 60)):
        record = raw[index * 60 : (index + 1) * 60]
        values = struct.unpack("<15H", record[30:60])
        result[index + 1] = {
            "name": _clean_name(record[:30]),
            "pic": values[0],
            "T": values[2],
            "D": values[3],
            "M": values[4],
            "engines": values[7],
            "tech": values[9],
            "cost": values[14],
        }
    return result


def read_engspec(path: str | Path) -> dict[int, dict[str, Any]]:
    """Parse ``engspec.dat`` (9 records, 66 bytes each)."""
    raw = Path(path).read_bytes()
    result: dict[int, dict[str, Any]] = {}
    for index in range(min(9, len(raw) // 66)):
        record = raw[index * 66 : (index + 1) * 66]
        cost, trit, dura, moly, tech = struct.unpack("<5H", record[20:30])
        result[index + 1] = {
            "name": _clean_name(record[:20]),
            "cost": cost,
            "T": trit,
            "D": dura,
            "M": moly,
            "tech": tech,
        }
    return result


def read_beamspec(path: str | Path) -> dict[int, dict[str, Any]]:
    raw = Path(path).read_bytes()
    result: dict[int, dict[str, Any]] = {}
    for index in range(min(10, len(raw) // 36)):
        record = raw[index * 36 : (index + 1) * 36]
        cost, trit, dura, moly, _mass, tech, kill, expl = struct.unpack(
            "<8H", record[20:36]
        )
        result[index + 1] = {
            "name": _clean_name(record[:20]),
            "cost": cost,
            "T": trit,
            "D": dura,
            "M": moly,
            "tech": tech,
            "kill": kill,
            "expl": expl,
        }
    return result


def read_torpspec(path: str | Path) -> dict[int, dict[str, Any]]:
    """Best-effort parse of ``torpspec.dat`` (10 records, 47 bytes each)."""
    raw = Path(path).read_bytes()
    result: dict[int, dict[str, Any]] = {}
    for index in range(min(10, len(raw) // 47)):
        record = raw[index * 47 : (index + 1) * 47]
        values = struct.unpack("<5H", record[20:30])
        result[index + 1] = {
            "name": _clean_name(record[:20]),
            "cost": values[0],
            "T": values[1],
            "D": values[2],
            "M": values[3],
            "tech": values[4],
        }
    return result


# ---------------------------------------------------------------------------
# TRN parsing
# ---------------------------------------------------------------------------
@dataclass
class BuildOrder:
    base_id: int
    hull_slot: int
    engine: int
    beam: int
    beam_count: int
    torp: int
    torp_count: int
    bays: int

    @property
    def has_hull(self) -> bool:
        return self.hull_slot > 0


def _command_end(raw: bytes) -> int:
    positions = [raw.find(marker) for marker in VER_MARKERS]
    positions = [pos for pos in positions if pos > 0]
    return min(positions) if positions else len(raw)


def read_trn(path: str | Path) -> dict[str, Any]:
    """Parse a VPA/PHost TRN into header, commands and build orders."""
    raw = Path(path).read_bytes()
    if len(raw) < TRN_HEADER.size:
        raise ValueError(f"{path}: слишком короткий TRN ({len(raw)} байт)")
    player, nc, stamp_raw, msgr, res1, checksum = TRN_HEADER.unpack_from(raw, 0)
    stamp = stamp_raw.decode("ascii", errors="ignore").strip("\x00 ")
    end = _command_end(raw)

    starts: list[int] = []
    for index in range(nc):
        pos = TRN_OFFSETS + index * 4
        if pos + 4 > len(raw):
            break
        offset = struct.unpack_from("<I", raw, pos)[0]
        start = offset - 1
        if 0 <= start < len(raw):
            starts.append(start)
    # Defensive: real clients write monotonic offsets, but a broken file
    # should still be logged instead of crashing the host run.
    starts = sorted(dict.fromkeys(starts))

    commands: list[dict[str, Any]] = []
    builds: list[BuildOrder] = []
    for index, start in enumerate(starts):
        stop = starts[index + 1] if index + 1 < len(starts) else end
        stop = min(stop, len(raw))
        if start + 4 > stop:
            continue
        op, ident = struct.unpack_from("<HH", raw, start)
        payload = raw[start + 4 : max(start + 4, stop)]
        command = {
            "op": op,
            "name": TRN_COMMANDS.get(op, f"0x{op:02x}"),
            "id": ident,
            "payload": payload,
            "length": len(payload),
        }
        commands.append(command)
        if op == BUILD_OP and len(payload) >= 14:
            hull, engine, beam, beam_n, torp, torp_n, bays = struct.unpack(
                "<7h", payload[:14]
            )
            builds.append(
                BuildOrder(
                    base_id=ident,
                    hull_slot=hull,
                    engine=engine,
                    beam=beam,
                    beam_count=beam_n,
                    torp=torp,
                    torp_count=torp_n,
                    bays=bays,
                )
            )

    return {
        "path": str(path),
        "size": len(raw),
        "player": player,
        "nc": nc,
        "timestamp": stamp,
        "checksum": checksum,
        "commands": commands,
        "builds": builds,
        "command_area_end": end,
    }


# ---------------------------------------------------------------------------
# RST parsing (ships live in section 1)
# ---------------------------------------------------------------------------
def rst_timestamp(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    # The RST stamp lives at the start of one of the pointer sections; its
    # absolute position depends on the number of ships/planets.  Scanning
    # for the 18-byte ASCII stamp is robust across turn sizes.
    match = _TIMESTAMP_RE.search(raw)
    if match:
        return match.group(0).decode("ascii")
    candidates = [0, len(raw) - 146]
    for offset in candidates:
        if 0 <= offset <= len(raw) - 18:
            text = raw[offset : offset + 18].decode("ascii", errors="ignore")
            text = text.strip("\x00 ")
            if len(text) == 17 and text[2] == "-" and text[13] == ":":
                return text
    return "?"


def read_rst_ships(path: str | Path) -> list[dict[str, Any]]:
    raw = Path(path).read_bytes()
    if len(raw) < 32:
        return []
    pointer = struct.unpack_from("<I", raw, 0)[0]
    offset = pointer - 1
    if offset < 0 or offset + 2 > len(raw):
        return []
    count = struct.unpack_from("<H", raw, offset)[0]
    ships: list[dict[str, Any]] = []
    for index in range(count):
        start = offset + 2 + index * F.SHIP_STRUCT.size
        if start + F.SHIP_STRUCT.size > len(raw):
            break
        ship = F.Ship.unpack(raw[start : start + F.SHIP_STRUCT.size])
        ships.append(
            {
                "id": ship.ID,
                "owner": ship.pNum,
                "hull": ship.hull,
                "engine": ship.eng,
                "x": ship.xShip,
                "y": ship.yShip,
                "name": _clean_name(ship.nm),
                "fcode": ship.fCode.decode("latin1", errors="replace"),
            }
        )
    return ships


# ---------------------------------------------------------------------------
# Human-readable descriptions
# ---------------------------------------------------------------------------
class _Specs:
    def __init__(self, directory: str | Path | None) -> None:
        directory = Path(directory) if directory else None
        self.hulls = self._load(read_hullspec, directory, "hullspec.dat")
        self.engines = self._load(read_engspec, directory, "engspec.dat")
        self.beams = self._load(read_beamspec, directory, "beamspec.dat")
        self.torps = self._load(read_torpspec, directory, "torpspec.dat")
        self.truehull = self._load_truehull(directory)

    @staticmethod
    def _load(reader, directory: Path | None, name: str):
        if directory is None:
            return {}
        candidate = _find_file(directory, name)
        if candidate is None:
            return {}
        try:
            return reader(candidate)
        except OSError:
            return {}

    @staticmethod
    def _load_truehull(directory: Path | None) -> list[list[int]]:
        if directory is None:
            return []
        candidate = _find_file(directory, "truehull.dat")
        if candidate is None:
            return []
        try:
            return read_truehull(candidate)
        except OSError:
            return []


def _find_file(directory: Path, name: str) -> Path | None:
    direct = directory / name
    if direct.exists():
        return direct
    wanted = name.casefold()
    try:
        for entry in directory.iterdir():
            if entry.name.casefold() == wanted:
                return entry
    except OSError:
        pass
    return None


def describe_build(
    order: BuildOrder, race: int, specs: _Specs
) -> str:
    parts: list[str] = [f"BuildShp base {order.base_id}"]
    hull_id = None
    if 1 <= race <= len(specs.truehull) and order.hull_slot > 0:
        row = specs.truehull[race - 1]
        if order.hull_slot <= len(row):
            hull_id = row[order.hull_slot - 1]
    hull = specs.hulls.get(hull_id) if hull_id else None
    if hull:
        parts.append(
            f"hull slot {order.hull_slot} -> #{hull_id} {hull['name']} "
            f"(tech {hull['tech']}, T{hull['T']} D{hull['D']} M{hull['M']})"
        )
    else:
        parts.append(f"hull slot {order.hull_slot} -> #{hull_id}")

    engine = specs.engines.get(order.engine)
    if engine:
        parts.append(
            f"engine {order.engine} {engine['name']} "
            f"(tech {engine['tech']}, T{engine['T']} D{engine['D']} M{engine['M']})"
        )
    elif order.engine:
        parts.append(f"engine {order.engine}")

    if order.beam_count and order.beam:
        beam = specs.beams.get(order.beam)
        label = beam["name"] if beam else f"#{order.beam}"
        parts.append(f"beams {order.beam_count}x {label}")

    if order.torp_count and order.torp:
        torp = specs.torps.get(order.torp)
        label = torp["name"] if torp else f"#{order.torp}"
        parts.append(f"torps {order.torp_count}x {label}")

    if hull and engine:
        total_t = hull["T"] + engine["T"]
        total_d = hull["D"] + engine["D"]
        total_m = hull["M"] + engine["M"]
        total_c = hull["cost"] + engine["cost"]
        parts.append(f"total T{total_t} D{total_d} M{total_m} mc{total_c}")
    return "; ".join(parts)


def describe_trn(
    path: str | Path,
    spec_dir: str | Path | None = None,
    race: int | None = None,
) -> dict[str, Any]:
    trn = read_trn(path)
    actual_race = int(race) if race else int(trn["player"])
    specs = _Specs(spec_dir)
    descriptions = [describe_build(order, actual_race, specs) for order in trn["builds"]]
    trn["race"] = actual_race
    trn["build_descriptions"] = descriptions
    return trn


def describe_rst(path: str | Path, spec_dir: str | Path | None = None) -> dict[str, Any]:
    specs = _Specs(spec_dir)
    ships = read_rst_ships(path)
    return {
        "path": str(path),
        "timestamp": rst_timestamp(path),
        "ships": ships,
        "descriptions": [
            f"ID {ship['id']} hull {ship['hull']}"
            + (
                f" {specs.hulls[ship['hull']]['name']}"
                if ship["hull"] in specs.hulls
                else ""
            )
            + f" eng {ship['engine']} at ({ship['x']},{ship['y']})"
            for ship in ships
        ],
    }


# ---------------------------------------------------------------------------
# Emitting the chain log
# ---------------------------------------------------------------------------
def emit(line: str, logger: logging.Logger | None = None) -> None:
    """Append one line to the dedicated chain log and the main host log."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = f"{stamp}  {line}"
    with _LOCK:
        try:
            CHAIN_LOG.parent.mkdir(parents=True, exist_ok=True)
            with CHAIN_LOG.open("a", encoding="utf-8") as handle:
                handle.write(text + "\n")
        except OSError:
            pass
    if logger is not None:
        logger.info("CHAIN %s", line)


def log_rst(path: str | Path, label: str, logger: logging.Logger | None = None) -> None:
    try:
        info = describe_rst(path, Path(path).parent)
    except (OSError, ValueError, struct.error) as exc:
        emit(f"{label}: не удалось разобрать RST {path}: {exc}", logger)
        return
    ships = info["ships"]
    owned = [ship for ship in ships if ship["owner"]]
    emit(
        f"{label}: RST ход {info['timestamp']}, кораблей {len(ships)} "
        f"(с владельцем {len(owned)}): "
        + ("; ".join(info["descriptions"]) if info["descriptions"] else "(нет)"),
        logger,
    )


def log_trn(
    path: str | Path,
    label: str,
    spec_dir: str | Path | None = None,
    race: int | None = None,
    logger: logging.Logger | None = None,
) -> None:
    try:
        info = describe_trn(path, spec_dir or Path(path).parent, race)
    except (OSError, ValueError, struct.error) as exc:
        emit(f"{label}: не удалось разобрать TRN {path}: {exc}", logger)
        return
    if info["build_descriptions"]:
        build_text = " | ".join(info["build_descriptions"])
    else:
        build_text = "НЕТ КОМАНДЫ BuildShp (постройки нет)"
    emit(
        f"{label}: TRN игрока {info['race']}, ход {info['timestamp']}, "
        f"команд {info['nc']}, {build_text}",
        logger,
    )


def log_client_state(
    client_dir: str | Path,
    logger: logging.Logger | None = None,
    *,
    label: str = "client",
) -> dict[str, Any]:
    """Log RST/TRN of a client directory once per distinct file hash."""
    client = Path(client_dir)
    state_path = client / ".vgap-chain.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}

    result: dict[str, Any] = {"rst": None, "trn": None}
    rst = _find_file(client, "player1.rst")
    # Prefer the RST matching the client's race when it can be detected.
    candidates = sorted(
        (entry for entry in client.iterdir() if entry.name.lower().startswith("player") and entry.suffix.lower() == ".rst"),
        key=lambda entry: entry.name,
    ) if client.exists() else []
    if candidates:
        rst = candidates[0]

    if rst is not None:
        digest = _sha256(rst)
        if state.get("rst") != digest:
            try:
                info = describe_rst(rst, client)
                emit(
                    f"{label}: получен RST {rst.name} ход {info['timestamp']}: "
                    + ("; ".join(info["descriptions"]) if info["descriptions"] else "(кораблей нет)"),
                    logger,
                )
                result["rst"] = info
            except (OSError, ValueError, struct.error) as exc:
                emit(f"{label}: не удалось разобрать {rst}: {exc}", logger)
            state["rst"] = digest

    trn_candidates = sorted(
        (entry for entry in client.iterdir() if entry.name.lower().startswith("player") and entry.suffix.lower() == ".trn"),
        key=lambda entry: entry.name,
    ) if client.exists() else []
    trn = trn_candidates[0] if trn_candidates else None
    if trn is not None:
        digest = _sha256(trn)
        if state.get("trn") != digest:
            try:
                info = describe_trn(trn, client)
                if info["build_descriptions"]:
                    build_text = " | ".join(info["build_descriptions"])
                else:
                    build_text = "НЕТ КОМАНДЫ BuildShp"
                emit(
                    f"{label}: TRN {trn.name} игрока {info['race']} ход "
                    f"{info['timestamp']}: {build_text}",
                    logger,
                )
                result["trn"] = info
            except (OSError, ValueError, struct.error) as exc:
                emit(f"{label}: не удалось разобрать {trn}: {exc}", logger)
            state["trn"] = digest

    try:
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return result


def log_registrations(game_dir: str | Path, logger: logging.Logger | None = None) -> None:
    path = Path(game_dir) / "reg.log"
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="latin1", errors="replace")
    except OSError:
        return
    entries: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("Player ") and current:
            entries.append(" / ".join(current))
            current = [line.strip()]
        elif line.strip():
            current.append(line.strip())
    if current:
        entries.append(" / ".join(current))
    if entries:
        emit("PHost reg.log: " + " || ".join(entries), logger)


def log_host_run(
    game_dir: str | Path,
    races: Iterable[int],
    before: dict[int, list[dict[str, Any]]],
    *,
    before_turn: int,
    after_turn: int,
    logger: logging.Logger | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Log RST ship deltas for every race and return the new ship lists."""
    game = Path(game_dir)
    after: dict[int, list[dict[str, Any]]] = {}
    specs = _Specs(game)
    for race in races:
        path = _find_file(game, f"player{race}.rst")
        if path is None:
            continue
        ships = read_rst_ships(path)
        after[race] = ships
        old = before.get(race, [])
        old_ids = {ship["id"] for ship in old}
        new_ships = [ship for ship in ships if ship["id"] not in old_ids]
        if new_ships:
            described = []
            for ship in new_ships:
                hull = specs.hulls.get(ship["hull"])
                described.append(
                    f"ID {ship['id']} hull {ship['hull']}"
                    + (f" {hull['name']}" if hull else "")
                    + f" eng {ship['engine']} ({ship['x']},{ship['y']})"
                )
            emit(
                f"ход {before_turn}->{after_turn} игрок {race}: новых кораблей "
                f"{len(new_ships)}: " + "; ".join(described),
                logger,
            )
        else:
            emit(
                f"ход {before_turn}->{after_turn} игрок {race}: новых кораблей "
                f"НЕТ (было {len(old)}, стало {len(ships)})",
                logger,
            )
    return after


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
