"""Apply a player's TRN orders to the client ``*.DAT`` files before ``VPA /B``.

VPA builds a turn of ``VPA*.DB`` from the game data files it reads at start-up
(``PDATAn.DAT``, ``BDATAn.DAT``, ``SHIPn.DAT``), never from a TRN: a TRN is
only written (``RST_TRN.PAS:MakeTRN``), there is no importer.  The ``*.DIS``
files are the snapshot "as received" that VPA diffs against when it writes a
TRN, plus a little bookkeeping for supplies and fighters in transit
(``VPAINIT.PAS`` ``RWMode`` block); changing them does not touch the database
(verified experimentally: a BDATA.DIS edit leaves VPA1.DB byte-identical).

The orders in a TRN, on the other hand, address exactly the fields of the
``.DAT`` records: a ship waypoint is ``wx/wy``, a base build order is
``mission``/``cHl``/``cBn``, a planet build flag is ``build``.  Patching those
fields and running ``VPA /B`` makes VPA write the orders into the standard
``PLAN``/``BASE``/``SHIP`` blocks of the turn (``SaveData`` in
``VPAEXIT.PAS``), so the actions become visible to every reader of the
database, not only to a custom ``ORDR`` decoder.

CLI::

    python -m bots.tools.vpa_dat_orders <client-dir> <playerN.trn>
    python -m bots.tools.vpa_dat_orders <client-dir> <turns-dir> --turn 24
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vgap_bot.trn import TrnFile, read_trn  # noqa: E402

__all__ = [
    "DatError",
    "DatFile",
    "ORDER_FIELDS",
    "apply_trn",
    "apply_turn",
    "main",
]

#: Per entity kind: file name template, on-disk record size and id offset.
DAT_LAYOUTS: dict[str, tuple[str, int, int]] = {
    # kind: (file name, record size, offset of the object id in the record)
    "planet": ("PDATA{race}.DAT", 85, 2),   # owner(2) id(2) ...
    "base": ("BDATA{race}.DAT", 156, 0),     # id(2) owner(2) ...
    "ship": ("SHIP{race}.DAT", 107, 0),      # id(2) owner(2) ...
}

#: Every .DAT file ends with the 10-byte host tail after the records.
TAIL_SIZE = 10


class DatError(ValueError):
    """A ``.DAT`` file or a TRN order cannot be applied."""


@dataclass
class DatFile:
    """One ``PDATA/BDATA/SHIP`` file: count, records by id, trailing bytes."""

    path: Path
    kind: str
    record_size: int
    id_offset: int
    records: dict[int, bytearray] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    tail: bytes = b""

    @classmethod
    def read(cls, path: str | Path, kind: str) -> "DatFile":
        path = Path(path)
        _, record_size, id_offset = DAT_LAYOUTS[kind]
        raw = path.read_bytes()
        if len(raw) < 2:
            raise DatError(f"{path}: shorter than the record count")
        count = struct.unpack_from("<h", raw, 0)[0]
        if count < 0:
            raise DatError(f"{path}: negative record count {count}")
        end = 2 + count * record_size
        if end > len(raw):
            raise DatError(
                f"{path}: {count} records of {record_size} bytes need {end} "
                f"bytes, file has {len(raw)}"
            )
        dat = cls(path, kind, record_size, id_offset, tail=raw[end:])
        for index in range(count):
            start = 2 + index * record_size
            record = bytearray(raw[start:start + record_size])
            rid = struct.unpack_from("<h", record, id_offset)[0]
            dat.records[rid] = record
            dat.order.append(rid)
        return dat

    def write(self, path: str | Path | None = None) -> None:
        target = Path(path) if path is not None else self.path
        data = bytearray(struct.pack("<h", len(self.order)))
        for rid in self.order:
            data += self.records[rid]
        data += self.tail
        target.write_bytes(bytes(data))

    def get(self, rid: int) -> bytearray | None:
        return self.records.get(rid)


#: TRN order code -> (entity kind, [(offset, width) in the .DAT record]).
#: A width of 1/2/3/4 copies that many payload bytes; the last entry with an
#: empty payload list is the "flag" form (code 0x22 has no payload).
ORDER_FIELDS: dict[int, tuple[str, list[tuple[int, int]]]] = {
    # ships
    0x01: ("ship", [(4, 3)]),                       # friendly code
    0x02: ("ship", [(7, 2)]),                       # warp
    0x03: ("ship", [(9, 2), (11, 2)]),              # waypoint x, y
    0x04: ("ship", [(33, 2)]),                      # mission
    0x05: ("ship", [(35, 2)]),                      # primary enemy
    0x06: ("ship", [(37, 2)]),                      # tow ship
    0x07: ("ship", [(45, 20)]),                     # name
    0x08: ("ship", [(75, 2), (77, 2), (79, 2), (81, 2), (83, 2), (85, 2), (87, 2)]),
    0x09: ("ship", [(89, 2), (91, 2), (93, 2), (95, 2), (97, 2), (99, 2), (101, 2)]),
    0x0A: ("ship", [(103, 2)]),                     # intercept target
    0x0B: ("ship", [(65, 2)]),                      # fuel
    0x0C: ("ship", [(67, 2)]),                      # neutronium
    0x0D: ("ship", [(69, 2)]),                      # tritanium
    0x0E: ("ship", [(71, 2)]),                      # duranium
    0x0F: ("ship", [(73, 2)]),                      # molybdenum
    0x10: ("ship", [(43, 2)]),                      # colonists
    0x11: ("ship", [(29, 2)]),                      # torpedo fighters
    0x12: ("ship", [(105, 2)]),                     # credits
    # planets
    0x15: ("planet", [(4, 3)]),                     # friendly code
    0x16: ("planet", [(7, 2)]),                     # mines
    0x17: ("planet", [(9, 2)]),                     # factories
    0x18: ("planet", [(11, 2)]),                    # defense posts
    0x19: ("planet", [(13, 4)]),                    # neutronium
    0x1A: ("planet", [(17, 4)]),                    # tritanium
    0x1B: ("planet", [(21, 4)]),                    # duranium
    0x1C: ("planet", [(25, 4)]),                    # molybdenum
    0x1D: ("planet", [(29, 4)]),                    # colonists
    0x1E: ("planet", [(33, 4)]),                    # supplies
    0x1F: ("planet", [(37, 4)]),                    # funds
    0x20: ("planet", [(65, 2)]),                    # colonist tax
    0x21: ("planet", [(67, 2)]),                    # native tax
    0x22: ("planet", [(83, 2)]),                    # build starbase (flag)
    # bases
    0x28: ("base", [(4, 2)]),                       # defense
    0x29: ("base", [(8, 2)]),                       # engine tech
    0x2A: ("base", [(10, 2)]),                      # hull tech
    0x2B: ("base", [(12, 2)]),                      # weapon tech
    0x2C: ("base", [(16 + 2 * i, 2) for i in range(9)]),    # engine store
    0x2D: ("base", [(34 + 2 * i, 2) for i in range(20)]),   # hull store
    0x2E: ("base", [(74 + 2 * i, 2) for i in range(10)]),   # beam store
    0x2F: ("base", [(94 + 2 * i, 2) for i in range(10)]),   # torpedo store
    0x30: ("base", [(114 + 2 * i, 2) for i in range(10)]),  # torpedoes
    0x31: ("base", [(134, 2)]),                     # fighters
    0x32: ("base", [(136, 2)]),                     # build ship id
    0x33: ("base", [(138, 2)]),                     # build action
    0x34: ("base", [(140, 2)]),                     # mission
    0x35: ("base", [(142, 2), (144, 2), (146, 2), (148, 2), (150, 2),
                    (152, 2), (154, 2)]),
    0x36: ("base", [(14, 2)]),                      # torpedo tech
}

#: Orders that carry no state for the database (messages, password).
IGNORED_CODES = frozenset({0x3C, 0x3D})


def _apply_fields(record: bytearray, fields: list[tuple[int, int]],
                  payload: bytes) -> int:
    """Copy *payload* into *record*; return how many fields were written."""
    written = 0
    position = 0
    for offset, width in fields:
        if position + width > len(payload):
            break
        record[offset:offset + width] = payload[position:position + width]
        position += width
        written += 1
    return written


def apply_trn(
    trn: TrnFile,
    client_dir: str | Path,
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Patch the race's ``.DAT`` files with every order in *trn*.

    Returns counters ``{"planet", "base", "ship", "missing", "ignored"}``:
    how many orders were applied per kind, how many addressed an object the
    race does not have in its ``.DAT`` file, and how many were ignored
    (messages, password).  The files are rewritten only when something
    changed and *dry_run* is false.
    """
    client_dir = Path(client_dir)
    race = int(trn.header.player)
    counters = {"planet": 0, "base": 0, "ship": 0, "missing": 0, "ignored": 0}

    files: dict[str, DatFile] = {}
    for kind, (template, _size, _id_offset) in DAT_LAYOUTS.items():
        path = client_dir / template.format(race=race)
        if path.is_file():
            files[kind] = DatFile.read(path, kind)

    dirty: set[str] = set()
    for command in trn.commands:
        code = int(command.code)
        if code in IGNORED_CODES:
            counters["ignored"] += 1
            continue
        spec = ORDER_FIELDS.get(code)
        if spec is None:
            counters["ignored"] += 1
            continue
        kind, fields = spec
        dat = files.get(kind)
        record = dat.get(int(command.target_id)) if dat is not None else None
        if record is None:
            counters["missing"] += 1
            continue
        payload = bytes(command.payload)
        if code == 0x22 and not payload:       # "build starbase" is a flag
            payload = (1).to_bytes(2, "little")
        if _apply_fields(record, fields, payload):
            counters[kind] += 1
            dirty.add(kind)

    if not dry_run:
        for kind in sorted(dirty):
            files[kind].write()
    return counters


def _turn_trns(turns_dir: Path, turn: int) -> list[Path]:
    directory = turns_dir / f"t{turn:03d}" / "trn"
    if not directory.is_dir():
        raise DatError(f"{turns_dir}: no TRN directory for turn {turn}")
    return sorted(directory.glob("player*.trn"))


def apply_turn(
    client_dir: str | Path,
    turns_dir: str | Path,
    turn: int,
    *,
    dry_run: bool = False,
) -> dict[int, dict[str, int]]:
    """Apply every saved TRN of *turn* to its race's ``.DAT`` files."""
    result: dict[int, dict[str, int]] = {}
    for path in _turn_trns(Path(turns_dir), turn):
        trn = read_trn(path)
        result[int(trn.header.player)] = apply_trn(trn, client_dir, dry_run=dry_run)
    return result


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client_dir",
                        help="VPA game directory with PDATA/BDATA/SHIP files")
    parser.add_argument("orders", help="playerN.trn or a turns directory")
    parser.add_argument("--turn", type=int, default=None,
                        help="turn number when orders is a turns directory")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would change, write nothing")
    args = parser.parse_args(list(argv) if argv is not None else None)

    orders = Path(args.orders)
    if orders.is_dir():
        if args.turn is None:
            parser.error("--turn is required when orders is a turns directory")
        result = apply_turn(args.client_dir, orders, args.turn, dry_run=args.dry_run)
        for race, counters in sorted(result.items()):
            print(f"race {race}: {counters}")
        return 0

    trn = read_trn(orders)
    counters = apply_trn(trn, args.client_dir, dry_run=args.dry_run)
    print(f"race {trn.header.player}: {counters}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
