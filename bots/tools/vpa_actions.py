"""Persist bot orders from TRN files into an aggregated ``VPA*.DB``.

The aggregated database built by :mod:`bots.arena.run_match` is produced by
replaying every saved RST through VPA, so it contains the *state* of each
turn.  The actual *orders* the bot issued live in the ``playerN.trn`` files
and are lost: VPA has no command to import a TRN, and a second ``/B`` run does
nothing because no new RST is found (``NewTurn`` stays false).

VPA's database format tolerates unknown blocks and preserves them byte for
byte when a turn is rewritten (``VPAEXIT.PAS:64-96``), so this module appends
one ``ORDR`` block per turn.  The payload is a magic marker plus zlib-packed
JSON::

    {"turn": 24, "races": {"1": [order, ...], ...}}

Each order is ``{"kind", "id", "code", "command", "value"}`` as produced by
:mod:`vgap_bot.decisions` and :mod:`vgap_bot.trn`.  VPA itself ignores the
block; :func:`read_actions` and the web Viewer decode it.

CLI::

    python -m bots.tools.vpa_actions <match-dir>        # vpa/VPA1.DB + turns
    python -m bots.tools.vpa_actions <vpa1.db> --turns <dir|turns.tar.gz>
"""

from __future__ import annotations

import argparse
import io
import json
import re
import struct
import sys
import tarfile
import zlib
from pathlib import Path
from typing import Iterable

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bots.tools.vpadb import DB_HEAD_LEN, TURN_HEADER_SIZE, VpaDB  # noqa: E402
from vgap_bot.decisions import command_actor, command_name  # noqa: E402
from vgap_bot.trn import (  # noqa: E402
    _CHAR_COMMANDS,
    _LONG_COMMANDS,
    read_trn,
)

ACTION_TAG = b"ORDR"
ACTION_MAGIC = b"VPAORDR1\n"
ACTION_ENCODING = "utf-8"
ACTION_VERSION = 1

#: Orders that must not be copied verbatim (password-style client data).
SKIP_CODES = {0x3D}


class ActionError(ValueError):
    """The TRN or database cannot be extended with an action block."""


# ---------------------------------------------------------------------------
# TRN -> orders
# ---------------------------------------------------------------------------
def decode_command(code: int, target_id: int, payload: bytes) -> dict:
    """One TRN command as a JSON-friendly order record."""
    actor = command_actor(code, target_id)
    entry: dict = {
        "kind": actor["kind"],
        "id": actor["id"],
        "code": code,
        "command": command_name(code),
    }
    if code == 0x3C:  # message: sender, receiver, shifted body
        entry["value"] = payload[4:].decode("cp1251", errors="replace")[:200]
        return entry
    if code in _CHAR_COMMANDS:
        entry["value"] = payload.decode("cp1251", errors="replace")
        return entry
    if code in _LONG_COMMANDS:
        if len(payload) >= 4:
            entry["value"] = int.from_bytes(payload[:4], "little")
        else:
            entry["value"] = list(payload)
        return entry
    entry["value"] = [
        int.from_bytes(payload[index : index + 2], "little")
        for index in range(0, len(payload) - 1, 2)
    ]
    return entry


def trn_orders(path: str | Path | io.BytesIO) -> list[dict]:
    """Decode every order of one ``playerN.trn`` (file or in-memory)."""
    if isinstance(path, io.BytesIO):
        from vgap_bot.trn import parse_trn_bytes

        source = parse_trn_bytes(path.getvalue())
    else:
        source = read_trn(path)
    return [
        decode_command(command.code, command.target_id, command.payload)
        for command in source.commands
        if command.code not in SKIP_CODES
    ]


def _race_from_name(name: str) -> int | None:
    match = re.fullmatch(r"player(\d{1,2})\.trn", name, re.IGNORECASE)
    if not match:
        return None
    race = int(match.group(1))
    return race if 1 <= race <= 11 else None


def collect_from_directory(turns_dir: str | Path) -> dict[int, dict[int, list[dict]]]:
    """``{turn: {race: orders}}`` from ``turns/tNNN/trn/playerN.trn``."""
    root = Path(turns_dir)
    result: dict[int, dict[int, list[dict]]] = {}
    for turn_dir in sorted(root.glob("t[0-9][0-9][0-9]")):
        try:
            turn = int(turn_dir.name[1:])
        except ValueError:
            continue
        trn_dir = turn_dir / "trn"
        if not trn_dir.is_dir():
            continue
        races: dict[int, list[dict]] = {}
        for trn_path in sorted(trn_dir.glob("player*.trn")):
            race = _race_from_name(trn_path.name)
            if race is None:
                continue
            try:
                races[race] = trn_orders(trn_path)
            except (OSError, ValueError) as exc:
                raise ActionError(f"cannot read {trn_path}: {exc}") from exc
        if races:
            result[turn] = races
    return result


def collect_from_tarball(path: str | Path) -> dict[int, dict[int, list[dict]]]:
    """Same as :func:`collect_from_directory` for ``turns.tar.gz`` archives."""
    result: dict[int, dict[int, list[dict]]] = {}
    with tarfile.open(path, "r:*") as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            parts = Path(member.name).parts
            race = _race_from_name(parts[-1]) if parts else None
            if race is None or len(parts) < 2:
                continue
            turn_match = re.fullmatch(r"t(\d+)", parts[-3] if len(parts) >= 3 else "")
            if not turn_match:
                continue
            turn = int(turn_match.group(1))
            handle = archive.extractfile(member)
            if handle is None:
                continue
            try:
                orders = trn_orders(io.BytesIO(handle.read()))
            except (OSError, ValueError) as exc:
                raise ActionError(f"cannot read {member.name}: {exc}") from exc
            result.setdefault(turn, {})[race] = orders
    return result


# ---------------------------------------------------------------------------
# ORDR block payload
# ---------------------------------------------------------------------------
def encode_actions(payload: dict) -> bytes:
    body = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode(ACTION_ENCODING)
    return ACTION_MAGIC + zlib.compress(body, 9)


def decode_actions(raw: bytes) -> dict:
    if not raw.startswith(ACTION_MAGIC):
        raise ActionError("ORDR block has no action magic")
    try:
        body = zlib.decompress(raw[len(ACTION_MAGIC) :])
        return json.loads(body.decode(ACTION_ENCODING))
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ActionError(f"corrupt ORDR block: {exc}") from exc


def _dblock(tag: bytes, number: int, payload: bytes) -> bytes:
    if len(tag) != 4:
        raise ActionError(f"tag must be four bytes: {tag!r}")
    return tag + struct.pack("<Ih", len(payload), number & 0x7FFF) + payload


def _turn_bounds(raw: bytes) -> list[tuple[int, int, int]]:
    """``(offset, size, turn_number)`` of every TURN block, in file order."""
    turns: list[tuple[int, int, int]] = []
    pos = DB_HEAD_LEN
    while pos < len(raw):
        if raw[pos : pos + 4] != b"TURN":
            raise ActionError(f"expected TURN tag at {pos}")
        if pos + TURN_HEADER_SIZE > len(raw):
            raise ActionError("truncated TURN header")
        size = struct.unpack_from("<I", raw, pos + 4)[0]
        number = struct.unpack_from("<H", raw, pos + 8)[0]
        end = pos + TURN_HEADER_SIZE + size
        if end > len(raw):
            raise ActionError(f"TURN {number} runs past end of file")
        turns.append((pos, size, number))
        pos = end
    return turns


def _raw_blocks(data: bytes) -> list[tuple[bytes, bytes]]:
    """``(tag, raw_block_bytes)`` for the data area of one turn."""
    blocks: list[tuple[bytes, bytes]] = []
    pos = 0
    while pos < len(data):
        if pos + 10 > len(data):
            raise ActionError("truncated data block header")
        tag = data[pos : pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        total = 10 + size
        if pos + total > len(data):
            raise ActionError(f"data block {tag!r} runs past the turn")
        blocks.append((tag, data[pos : pos + total]))
        pos += total
    return blocks


def merge_actions(
    db_path: str | Path,
    turns: dict[int, dict[int, list[dict]]],
    *,
    replace: bool = False,
) -> dict[int, int]:
    """Append an ``ORDR`` block to every turn that has collected orders.

    The database is rebuilt turn by turn, so the TURN sizes and all later
    offsets stay consistent.  Other blocks are copied byte for byte.  Returns
    ``{turn: number_of_orders}`` for the blocks written.  Existing ``ORDR``
    blocks are kept unless *replace* is true.
    """
    path = Path(db_path)
    raw = path.read_bytes()
    bounds = _turn_bounds(raw)
    output = bytearray(raw[:DB_HEAD_LEN])
    written: dict[int, int] = {}
    changed = False
    for offset, size, number in bounds:
        header = bytearray(raw[offset : offset + TURN_HEADER_SIZE])
        data = raw[offset + TURN_HEADER_SIZE : offset + TURN_HEADER_SIZE + size]
        blocks = _raw_blocks(data)
        had_action = any(tag == ACTION_TAG for tag, _ in blocks)
        kept = [
            block
            for tag, block in blocks
            if not replace or tag != ACTION_TAG
        ]
        races = turns.get(number)
        dirty = False
        if races and (replace or not had_action):
            payload = {
                "version": ACTION_VERSION,
                "turn": number,
                "races": {
                    str(race): orders for race, orders in sorted(races.items())
                },
            }
            count = sum(map(len, races.values()))
            kept.append(_dblock(ACTION_TAG, count, encode_actions(payload)))
            written[number] = count
            dirty = True
        if len(kept) != len(blocks):
            dirty = True
        if dirty:
            data = b"".join(kept)
            struct.pack_into("<I", header, 4, len(data))
            changed = True
        output += header
        output += data
    if changed:
        path.write_bytes(bytes(output))
    return written


# ---------------------------------------------------------------------------
# Reading back
# ---------------------------------------------------------------------------
def read_actions(
    db_path: str | Path, *, race: int | None = None
) -> dict[int, dict]:
    """``{turn: payload}`` from every ``ORDR`` block of a VPA database."""
    database = VpaDB(db_path)
    database.parse()
    result: dict[int, dict] = {}
    for turn in database.turns:
        for block in turn.blocks:
            if block.tag != ACTION_TAG.decode("latin-1"):
                continue
            raw = database.data[block.offset : block.offset + block.size]
            payload = decode_actions(bytes(raw))
            if race is not None:
                payload = {
                    "version": payload.get("version"),
                    "turn": payload.get("turn", turn.number),
                    "races": {
                        key: value
                        for key, value in payload.get("races", {}).items()
                        if int(key) == race
                    },
                }
            result[turn.number] = payload
    return result


def read_actions_summary(
    db_path: str | Path,
    *,
    race: int | None = None,
    limit: int | None = 10,
) -> dict:
    """A compact per-turn summary used by the web Viewer."""
    actions = read_actions(db_path, race=race)
    turns: list[dict] = []
    for number in sorted(actions, reverse=True):
        payload = actions[number]
        races: dict[str, int] = {
            key: len(value) for key, value in payload.get("races", {}).items()
        }
        turns.append({"turn": number, "counts": races, "total": sum(races.values())})
    if limit is not None:
        turns = turns[:limit]
    return {
        "path": str(db_path),
        "race": race,
        "turns": turns,
        "actions": {str(number): actions[number] for number in sorted(actions)},
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _find_match_parts(match_dir: Path) -> tuple[Path, Path] | None:
    db = match_dir / "vpa" / "VPA1.DB"
    if not db.is_file():
        candidates = sorted(match_dir.glob("**/VPA*.DB"))
        if not candidates:
            return None
        db = candidates[0]
    turns = match_dir / "turns"
    if turns.is_dir():
        return db, turns
    archive = match_dir / "turns.tar.gz"
    if archive.is_file():
        return db, archive
    return None


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="match directory or a VPA*.DB file")
    parser.add_argument("--turns", default=None, help="turns directory or turns.tar.gz")
    parser.add_argument("--replace", action="store_true", help="rewrite existing ORDR blocks")
    args = parser.parse_args(list(argv) if argv is not None else None)

    path = Path(args.path)
    if path.is_dir():
        parts = _find_match_parts(path)
        if parts is None:
            parser.error(f"no vpa/VPA1.DB and turns archive under {path}")
        db_path, turns_path = parts
    else:
        db_path = path
        if not args.turns:
            parser.error("--turns is required when the path is a database file")
        turns_path = Path(args.turns)

    if turns_path.is_dir():
        collected = collect_from_directory(turns_path)
    else:
        collected = collect_from_tarball(turns_path)
    written = merge_actions(db_path, collected, replace=args.replace)
    print(f"{db_path}: wrote {len(written)} turn(s), {sum(written.values())} order(s)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
