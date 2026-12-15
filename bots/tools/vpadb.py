"""Reader for VPA client databases (``VPA*.DB``) and ``UTIL*.DAT`` streams.

The format is a VPA-specific binary container documented in
``bots/research/vpa-db-schema/REPORT.md`` (derived from the Borland Pascal
sources in ``vpa.src``):

* ``VPA*.DB``: 14-byte magic ``VPA Database\\r\\n`` + 1 version byte (6),
  followed by ``TURN`` blocks.  A ``TURN`` block is a 116-byte header
  (tag, size, number, 18-byte stamp, 11x4 int16 scores) plus ``size`` bytes of
  tagged data blocks.  A data block is a 10-byte header
  (tag[4], size:uint32, number:uint16) plus ``size`` bytes of payload.
* ``UTIL*.DAT``: a stream of ``rtype:int16 + rsize:uint16 + payload`` records
  (types 0..57, see ``VPA/UTILFMT.PAS``).

Navigation is always done with the on-disk ``size``/``count`` values; the
record-size constants below are only used to *check* the data.  Unknown tags
and record types are skipped by their declared size.

CLI examples::

    python -m bots.tools.vpadb dump VPA3.DB --jsonl out.jsonl
    python -m bots.tools.vpadb dump VPA3.DB --records
    python -m bots.tools.vpadb stats /tmp/opencode/vpadb
    python -m bots.tools.vpadb util UTIL3.DAT --jsonl util.jsonl
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

__all__ = [
    "VpaDbError",
    "VpaDB",
    "Turn",
    "Block",
    "Record",
    "Message",
    "UtilRecord",
    "UtilStream",
    "parse_util",
    "DB_MAGIC",
    "DB_VERSION",
    "TAG_SIZES",
    "UTIL_TYPE_NAMES",
    "decode_message",
    "db_stats",
]

DB_MAGIC = b"VPA Database\r\n"
DB_VERSION = 6
DB_HEAD_LEN = 15
TURN_HEADER_SIZE = 116
DBLOCK_HEADER_SIZE = 10

#: Expected bytes per entity record (id:int16 + record).  These are checks
#: only: the parser trusts the block's own ``size``/``number``.
TAG_SIZES: dict[str, int] = {
    "PLAN": 89,
    "BASE": 156,
    "SHIP": 123,
    "MINE": 16,
    "IONS": 22,
    "UFOS": 90,
    "WORM": 12,
}

#: Sanity ranges for entity ids (higher bound is inclusive).
ID_RANGES: dict[str, tuple[int, int]] = {
    "PLAN": (1, 500),
    "BASE": (1, 500),
    "SHIP": (1, 999),
    "MINE": (1, 500),
    "IONS": (1, 50),
    "UFOS": (1, 100),
    "WORM": (0, 199),
}

#: Tags the writer knows about; used only by the opt-in recovery scan.
KNOWN_TAGS: frozenset[str] = frozenset(
    set(TAG_SIZES)
    | {"EPLN", "NPLN", "XYPL", "MARK", "IMSG", "OMSG", "MSGO", "VCRS",
       "PBPS", "PASS", "VERS", "PHST", "PEXP", "SEXP", "BLDQ", "SCOR", "REFS"}
)


class VpaDbError(ValueError):
    """Raised when the container structure or a block boundary is invalid."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _u16(buf: bytes | memoryview, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _i16(buf: bytes | memoryview, off: int) -> int:
    return struct.unpack_from("<h", buf, off)[0]


def _u32(buf: bytes | memoryview, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def decode_cstr(raw: bytes, encoding: str = "cp866") -> str:
    """Decode a fixed-size Pascal ``array of char`` (NUL/space padded)."""
    raw = raw.split(b"\x00", 1)[0]
    return raw.decode(encoding, "replace").rstrip()


def decode_message(raw: bytes, encoding: str = "cp866") -> str:
    """Undo VPA message packing (``+13`` shift, ``26`` newline, ``23`` drop)."""
    out: list[str] = []
    cur = bytearray()
    for c in raw:
        if c == 26:
            out.append(cur.decode(encoding, "replace").rstrip())
            cur.clear()
        elif c == 23:
            continue
        else:
            cur.append((c - 13) & 0xFF)
    out.append(cur.decode(encoding, "replace").rstrip())
    text = "\n".join(out)
    return text.rstrip("\n")


# Field specs: (name, offset, struct char).  A list-valued spec is written as
# (name, offset, fmt, count) where fmt is a scalar struct char.
FieldSpec = tuple


def _decode_fields(raw: bytes | memoryview, specs: Sequence[FieldSpec],
                   encoding: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for spec in specs:
        name, off, fmt = spec[0], spec[1], spec[2]
        if fmt in ("s", "3s", "20s", "40s"):
            n = 1 if fmt == "s" else int(fmt[:-1])
            out[name] = decode_cstr(bytes(raw[off:off + n]), encoding)
        elif len(spec) == 4:
            count = spec[3]
            values = list(struct.unpack_from("<%d%s" % (count, fmt), raw, off))
            out[name] = values
        else:
            out[name] = struct.unpack_from("<" + fmt, raw, off)[0]
    return out


PLAN_FIELDS: tuple[FieldSpec, ...] = (
    ("when0", 0, "h"), ("when", 2, "h"), ("owner", 4, "h"),
    ("fcode", 6, "3s"), ("mines", 9, "h"), ("factories", 11, "h"),
    ("defense", 13, "h"),
    ("N", 15, "i"), ("T", 19, "i"), ("D", 23, "i"), ("M", 27, "i"),
    ("colonists", 31, "i"), ("supplies", 35, "i"), ("funds", 39, "i"),
    ("Nc", 43, "i"), ("Tc", 47, "i"), ("Dc", 51, "i"), ("Mc", 55, "i"),
    ("Nm", 59, "h"), ("Tm", 61, "h"), ("Dm", 63, "h"), ("Mm", 65, "h"),
    ("Ctax", 67, "h"), ("Ntax", 69, "h"), ("Cstat", 71, "h"),
    ("Nstat", 73, "h"), ("Ngovt", 75, "h"), ("natives", 77, "i"),
    ("Nrace", 81, "h"), ("climate", 83, "h"), ("build", 85, "h"),
)

BASE_FIELDS: tuple[FieldSpec, ...] = (
    ("owner", 0, "h"), ("defense", 2, "h"), ("damage", 4, "h"),
    ("El", 6, "h"), ("Hl", 8, "h"), ("Wl", 10, "h"), ("Tl", 12, "h"),
    ("EE", 14, "h", 9), ("HH", 32, "h", 20), ("WW", 72, "h", 10),
    ("LL", 92, "h", 10), ("TT", 112, "h", 10),
    ("fighters", 132, "h"), ("fShip", 134, "h"), ("fOp", 136, "h"),
    ("order", 138, "h"), ("cHl", 140, "h"), ("cEl", 142, "h"),
    ("cWl", 144, "h"), ("cWn", 146, "h"), ("cTl", 148, "h"),
    ("cTn", 150, "h"), ("cBn", 152, "h"),
)

SHIP_FIELDS: tuple[FieldSpec, ...] = (
    ("when", 0, "h"), ("owner", 2, "h"), ("fcode", 4, "3s"),
    ("warp", 7, "h"), ("wx", 9, "h"), ("wy", 11, "h"),
    ("x", 13, "h"), ("y", 15, "h"), ("El", 17, "h"), ("hull", 19, "h"),
    ("Wl", 21, "h"), ("weapons", 23, "h"), ("bays", 25, "h"),
    ("Tl", 27, "h"), ("TFnum", 29, "h"), ("launchers", 31, "h"),
    ("mission", 33, "h"), ("enemy", 35, "h"), ("tow_ship", 37, "h"),
    # ``colonists`` and ``credits`` are Pascal ``int`` (16-bit), not ``longint``;
    # reading them as 32-bit would overlap ``name``/``mass`` (see vpa.src SRec).
    ("damage", 39, "h"), ("crew", 41, "h"), ("colonists", 43, "h"),
    ("name", 45, "20s"), ("fuel", 65, "h"), ("T", 67, "h"),
    ("D", 69, "h"), ("M", 71, "h"), ("Sup", 73, "h"),
    ("CN", 75, "h"), ("CT", 77, "h"), ("CD", 79, "h"), ("CM", 81, "h"),
    ("CC", 83, "h"), ("CS", 85, "h"), ("CPl", 87, "h"),
    ("TN", 89, "h"), ("TT", 91, "h"), ("TD", 93, "h"), ("TM", 95, "h"),
    ("TC", 97, "h"), ("TS", 99, "h"), ("TSh", 101, "h"),
    ("intr_ship", 103, "h"), ("credits", 105, "h"),
    ("mass", 107, "h"), ("mass1", 109, "h"), ("mass2", 111, "h"),
    ("px1", 113, "h"), ("py1", 115, "h"), ("px2", 117, "h"),
    ("py2", 119, "h"),
)

MINE_FIELDS: tuple[FieldSpec, ...] = (
    ("when", 0, "h"), ("x", 2, "h"), ("y", 4, "h"), ("owner", 6, "h"),
    ("units", 8, "i"), ("web", 12, "h"),
)

ION_FIELDS: tuple[FieldSpec, ...] = (
    ("x", 0, "h"), ("y", 2, "h"), ("radius", 4, "h"), ("voltage", 6, "h"),
    ("heading", 8, "h"), ("warp", 10, "B"), ("grow", 11, "B"),
    ("px1", 12, "h"), ("py1", 14, "h"), ("px2", 16, "h"), ("py2", 18, "h"),
)

UFO_FIELDS: tuple[FieldSpec, ...] = (
    ("when", 0, "h"), ("color", 2, "h"), ("name", 4, "20s"),
    ("info1", 24, "20s"), ("info2", 44, "20s"),
    ("x", 64, "h"), ("y", 66, "h"), ("warp", 68, "h"),
    ("heading", 70, "h"), ("rangeP", 72, "h"), ("rangeS", 74, "h"),
    ("radius", 76, "h"), ("parent", 78, "h"),
    ("px1", 80, "h"), ("py1", 82, "h"), ("px2", 84, "h"), ("py2", 86, "h"),
)

WORM_FIELDS: tuple[FieldSpec, ...] = (
    ("when", 0, "h"), ("x", 2, "h"), ("y", 4, "h"),
    ("mass", 6, "h"), ("stable", 8, "h"),
)

ENTITY_FIELDS: dict[str, tuple[FieldSpec, ...]] = {
    "PLAN": PLAN_FIELDS,
    "BASE": BASE_FIELDS,
    "SHIP": SHIP_FIELDS,
    "MINE": MINE_FIELDS,
    "IONS": ION_FIELDS,
    "UFOS": UFO_FIELDS,
    "WORM": WORM_FIELDS,
}


# ---------------------------------------------------------------------------
# data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Score:
    """One race's entry in the turn score list (PCFB)."""

    planets: int
    combat_ships: int
    freighters: int
    bases: int


@dataclass
class Record:
    """An entity record (planet, base, ship, ...) inside a data block."""

    id: int
    raw: bytes
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Message:
    """A message header slot (incoming or outgoing)."""

    index: int
    offset: int
    length: int
    sender: int | None = None
    recipient: int | None = None
    valid: bool = False
    text: str = ""
    raw: bytes = b""


@dataclass
class Block:
    """A tagged data block inside a turn."""

    tag: str
    size: int
    number: int
    offset: int                       # payload offset in the file buffer
    records: list[Record] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Turn:
    """One ``TURN`` block."""

    number: int
    stamp: str
    raw_stamp: bytes
    scores: tuple[Score, ...]
    offset: int
    size: int
    blocks: list[Block] = field(default_factory=list)


@dataclass
class UtilRecord:
    index: int
    rtype: int
    rsize: int
    payload: bytes
    data: dict[str, Any] | None = None


@dataclass
class UtilStream:
    records: list[UtilRecord] = field(default_factory=list)
    size: int = 0
    remainder: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def type_counts(self) -> dict[int, int]:
        return dict(Counter(r.rtype for r in self.records))


# ---------------------------------------------------------------------------
# VPA database reader
# ---------------------------------------------------------------------------

class VpaDB:
    """Parse a ``VPA*.DB`` file.

    ``strict`` (default) raises :class:`VpaDbError` as soon as a declared
    boundary does not match the actual data.  Non-boundary anomalies
    (record-size mismatch, invalid message slot, id out of range, ...) are
    collected in :attr:`warnings`.
    """

    def __init__(self, source: str | Path | bytes, *, strict: bool = True,
                 encoding: str = "cp866", full_arrays: bool = False,
                 recover: bool = False):
        if isinstance(source, (bytes, bytearray, memoryview)):
            self.path: Path | None = None
            self.data = bytes(source)
        else:
            self.path = Path(source)
            self.data = self.path.read_bytes()
        self.strict = strict
        self.encoding = encoding
        self.full_arrays = full_arrays
        self.recover = recover
        self.version: int | None = None
        self.turns: list[Turn] = []
        self.warnings: list[str] = []
        self.warning_counts: Counter[str] = Counter()
        self.unknown_tags: Counter[str] = Counter()

    # -- diagnostics ------------------------------------------------------
    def _warn(self, kind: str, detail: str = "") -> None:
        self.warning_counts[kind] += 1
        if len(self.warnings) < 500:
            self.warnings.append(f"{kind}: {detail}" if detail else kind)

    def _fail(self, msg: str, offset: int | None = None) -> None:
        where = f" at offset {offset}" if offset is not None else ""
        raise VpaDbError(msg + where)

    # -- parsing ----------------------------------------------------------
    def parse(self) -> list[Turn]:
        b = self.data
        if len(b) < DB_HEAD_LEN:
            self._fail("file shorter than VPA database header", 0)
        if b[:14] != DB_MAGIC:
            self._fail("bad VPA database magic", 0)
        self.version = b[14]
        if self.version != DB_VERSION:
            self._fail(f"unsupported VPA database version {self.version}")

        pos = DB_HEAD_LEN
        prev_turn = 0
        turns: list[Turn] = []
        while pos < len(b):
            if b[pos:pos + 4] != b"TURN":
                self._fail(f"expected TURN tag, got {b[pos:pos + 4]!r}", pos)
            if pos + TURN_HEADER_SIZE > len(b):
                self._fail("truncated TURN header", pos)
            size = _u32(b, pos + 4)
            number = _u16(b, pos + 8)
            raw_stamp = b[pos + 10:pos + 28]
            scores = tuple(
                Score(*struct.unpack_from("<4h", b, pos + 28 + 8 * i))
                for i in range(11)
            )
            end = pos + TURN_HEADER_SIZE + size
            if end > len(b):
                self._fail(
                    f"TURN {number} claims {size} bytes, past end of file", pos)
            if number <= prev_turn:
                self._warn("turn-not-increasing",
                           f"turn {number} after {prev_turn}")
            prev_turn = number
            stamp = self._stamp(raw_stamp, number)
            turn = Turn(number, stamp, raw_stamp, scores, pos, size)
            self._parse_turn_blocks(turn)
            turns.append(turn)
            pos = end
        if pos != len(b):
            self._fail("trailing bytes after last TURN", pos)
        self.turns = turns
        return turns

    def _stamp(self, raw: bytes, number: int) -> str:
        if not raw or raw[0] == 0:
            return ""
        text = raw.decode("ascii", "replace").strip("\x00 ")
        # Expected: MM-DD-YYYYHH:MM:SS (18 chars).
        if len(text) != 18 or text[2] != "-" or text[5] != "-":
            self._warn("bad-stamp", f"turn {number}: {text!r}")
        return text

    def _parse_turn_blocks(self, turn: Turn) -> None:
        b = self.data
        q = turn.offset + TURN_HEADER_SIZE
        end = q + turn.size
        while q < end:
            if q + DBLOCK_HEADER_SIZE > end:
                q = self._recover_block(turn, q, end)
                if q is None:
                    self._fail(
                        f"truncated data-block header in TURN {turn.number}", q)
                continue
            tag_raw = b[q:q + 4]
            size = _u32(b, q + 4)
            number = _u16(b, q + 8)
            payload = q + DBLOCK_HEADER_SIZE
            bend = payload + size
            if bend > end:
                nxt = self._recover_block(turn, q, end)
                if nxt is None:
                    self._fail(
                        f"block {tag_raw!r} claims {size} bytes past TURN end", q)
                q = nxt
                continue
            tag = tag_raw.decode("ascii", "replace")
            block = Block(tag, size, number, payload)
            self._parse_block(block, turn.number)
            turn.blocks.append(block)
            q = bend
        if q != end:
            self._fail(f"TURN {turn.number} data does not end on boundary", q)

    def _recover_block(self, turn: Turn, q: int, end: int) -> int | None:
        """Opt-in: scan forward for a plausible block header.

        Returns the offset of the next plausible block, or ``None``.  A
        header is plausible when its tag is known, its declared size fits in
        the turn and the following tag is known (or the block ends the turn).
        """
        if not self.recover:
            return None
        b = self.data
        for r in range(q + 1, end - DBLOCK_HEADER_SIZE + 1):
            tag = b[r:r + 4].decode("ascii", "replace")
            if tag not in KNOWN_TAGS:
                continue
            size = _u32(b, r + 4)
            nxt = r + DBLOCK_HEADER_SIZE + size
            if nxt > end:
                continue
            if nxt == end or b[nxt:nxt + 4].decode(
                    "ascii", "replace") in KNOWN_TAGS:
                self._warn(
                    "recovered-block-scan",
                    f"turn {turn.number}: skipped {r - q} bytes at {q}")
                return r
        return None

    def _parse_block(self, block: Block, turn_number: int) -> None:
        tag = block.tag
        if tag in ENTITY_FIELDS:
            self._parse_entities(block, turn_number)
        elif tag == "EPLN":
            self._parse_epln(block)
        elif tag == "NPLN":
            self._parse_npln(block)
        elif tag == "XYPL":
            self._parse_xypl(block)
        elif tag == "MARK":
            self._parse_mark(block)
        elif tag == "IMSG":
            self._parse_messages(block, 6)
        elif tag == "OMSG":
            self._parse_messages(block, 10)
        elif tag == "MSGO":
            self._parse_msgo(block)
        elif tag == "VCRS":
            if block.number * 100 != block.size:
                self._warn("size-mismatch",
                           f"VCRS number={block.number} size={block.size} "
                           f"(expected {block.number * 100})")
            block.data = {"count": block.number}
        elif tag == "PEXP":
            self._parse_signed_bytes(block, 500)
        elif tag == "SEXP":
            self._parse_signed_bytes(block, 999)
        elif tag == "BLDQ":
            self._parse_bldq(block)
        elif tag == "PBPS":
            if block.size != 22:
                self._warn("size-mismatch",
                           f"PBPS size={block.size} (expected 22)")
            block.data = {
                "values": list(struct.unpack_from(
                    "<%dh" % (block.size // 2), self.data, block.offset)),
            }
        elif tag == "VERS":
            block.data = {"build": block.number}
        elif tag == "PHST":
            block.data = {
                "version": decode_cstr(
                    self.data[block.offset:block.offset + block.size],
                    self.encoding),
            }
        elif tag == "PASS":
            block.data = {"size": block.size}
        else:
            self.unknown_tags[tag] += 1

    # -- individual block parsers ----------------------------------------
    def _parse_entities(self, block: Block, turn_number: int) -> None:
        b = self.data
        expected = TAG_SIZES[block.tag]
        per = expected
        if block.number == 0:
            if block.size:
                self._warn("size-mismatch",
                           f"{block.tag} number=0 size={block.size}")
            return
        if block.number * expected != block.size:
            if block.size % block.number == 0:
                per = block.size // block.number
                self._warn(
                    "size-mismatch",
                    f"{block.tag} number={block.number} size={block.size} "
                    f"(expected {block.number * expected}, using {per})")
            else:
                per = block.size // block.number
                self._warn(
                    "size-not-divisible",
                    f"{block.tag} number={block.number} size={block.size}")
        specs = ENTITY_FIELDS[block.tag]
        lo, hi = ID_RANGES[block.tag]
        seen: set[int] = set()
        for i in range(block.number):
            off = block.offset + i * per
            if off + per > block.offset + block.size:
                break
            rid = _i16(b, off)
            raw = b[off + 2:off + per]
            rec = Record(rid, raw, _decode_fields(raw, specs, self.encoding))
            if rid in seen:
                self._warn("duplicate-id", f"{block.tag} id={rid} turn={turn_number}")
            seen.add(rid)
            if not (lo <= rid <= hi):
                self._warn("id-out-of-range",
                           f"{block.tag} id={rid} turn={turn_number}")
            block.records.append(rec)

    def _parse_epln(self, block: Block) -> None:
        b = self.data
        per = 4
        n = block.size // per
        if block.number != 500 or block.size != 2000:
            self._warn("size-mismatch",
                       f"EPLN number={block.number} size={block.size}")
        owners: Counter[int] = Counter()
        activity: Counter[int] = Counter()
        bases = 0
        entries = []
        for i in range(n):
            off = block.offset + i * per
            when = _i16(b, off)
            owner = b[off + 2]
            act = b[off + 3]
            owners[owner] += 1
            activity[act & 0x7F] += 1
            if act & 0x80:
                bases += 1
            if self.full_arrays:
                entries.append({"when": when, "owner": owner, "activity": act})
        block.data = {
            "count": n,
            "owners": dict(sorted(owners.items())),
            "activity": dict(sorted(activity.items())),
            "bases": bases,
        }
        if entries:
            block.data["entries"] = entries

    def _parse_npln(self, block: Block) -> None:
        b = self.data
        if block.number != 500 or block.size != 500:
            self._warn("size-mismatch",
                       f"NPLN number={block.number} size={block.size}")
        payload = b[block.offset:block.offset + block.size]
        block.data = {
            "count": len(payload),
            "nonzero": sum(1 for v in payload if v),
            "mask_counts": dict(sorted(Counter(payload).items())),
        }

    def _parse_xypl(self, block: Block) -> None:
        b = self.data
        if block.number != 500 or block.size != 2000:
            self._warn("size-mismatch",
                       f"XYPL number={block.number} size={block.size}")
        n = block.size // 4
        pairs = [list(struct.unpack_from("<2h", b, block.offset + i * 4))
                 for i in range(n)]
        block.data = {"count": n}
        if self.full_arrays:
            block.data["coords"] = pairs

    def _parse_mark(self, block: Block) -> None:
        b = self.data
        if block.size < block.number * 12:
            self._warn("size-mismatch",
                       f"MARK number={block.number} size={block.size}")
        text = b[block.offset + block.number * 12:block.offset + block.size]
        block.data = {
            "count": block.number,
            "text": text.decode(self.encoding, "replace"),
        }

    def _parse_messages(self, block: Block, header_size: int) -> None:
        b = self.data
        count = block.number
        if count * header_size > block.size:
            self._warn("size-mismatch",
                       f"{block.tag} number={count} size={block.size}")
            count = block.size // header_size
        data_start = block.offset + count * header_size
        data_end = block.offset + block.size
        for i in range(count):
            h = block.offset + i * header_size
            offset = _u32(b, h)
            length = _u16(b, h + 4)
            sender = recipient = None
            if header_size == 10:
                sender = _i16(b, h + 6)
                recipient = _i16(b, h + 8)
            start = block.offset + offset - 3
            valid = (
                length > 0
                and start >= data_start
                and start + length <= data_end
            )
            msg = Message(i, offset, length, sender, recipient, valid)
            if valid:
                msg.raw = b[start:start + length]
                msg.text = decode_message(msg.raw, self.encoding)
            else:
                self._warn("invalid-message-slot",
                           f"{block.tag} slot={i} offset={offset} "
                           f"length={length}")
            block.messages.append(msg)

    def _parse_msgo(self, block: Block) -> None:
        b = self.data
        if block.size != block.number * 4:
            self._warn("size-mismatch",
                       f"MSGO number={block.number} size={block.size}")
        n = min(block.number, block.size // 4)
        block.data = {
            "count": n,
            "offsets": list(struct.unpack_from("<%dI" % n, b, block.offset)),
        }

    def _parse_signed_bytes(self, block: Block, expected: int) -> None:
        payload = self.data[block.offset:block.offset + block.size]
        if block.size != expected:
            self._warn("size-mismatch",
                       f"{block.tag} size={block.size} (expected {expected})")
        values = struct.unpack("<%db" % len(payload), payload) if payload else ()
        block.data = {
            "count": len(payload),
            "nonzero": sum(1 for v in values if v),
            "min": min(values) if values else 0,
            "max": max(values) if values else 0,
        }
        if self.full_arrays:
            block.data["values"] = list(values)

    def _parse_bldq(self, block: Block) -> None:
        payload = self.data[block.offset:block.offset + block.size]
        if block.size != 1002:
            self._warn("size-mismatch",
                       f"BLDQ size={block.size} (expected 1002)")
        values = struct.unpack("<%dh" % (len(payload) // 2), payload[:len(payload) // 2 * 2])
        block.data = {
            "count": len(values),
            "nonzero": sum(1 for v in values if v),
        }
        if self.full_arrays:
            block.data["values"] = list(values)

    # -- convenience ------------------------------------------------------
    def iter_turns(self) -> Iterator[Turn]:
        if not self.turns:
            self.parse()
        return iter(self.turns)

    def summary(self) -> dict[str, Any]:
        if not self.turns:
            self.parse()
        return {
            "path": str(self.path) if self.path else None,
            "size": len(self.data),
            "version": self.version,
            "turns": len(self.turns),
            "first_turn": self.turns[0].number if self.turns else None,
            "last_turn": self.turns[-1].number if self.turns else None,
            "warnings": sum(self.warning_counts.values()),
            "warning_counts": dict(self.warning_counts),
            "unknown_tags": dict(self.unknown_tags),
        }


# ---------------------------------------------------------------------------
# UTIL*.DAT reader
# ---------------------------------------------------------------------------

# Names from VPA/UTILFMT.PAS (types 0..57; 27 and 34 are unused).
UTIL_TYPE_NAMES: dict[int, str] = {
    0: "minefield", 1: "explosion", 2: "mine-hit", 3: "dark-sense",
    4: "super-spy", 5: "explore", 6: "sensor", 7: "battle", 8: "meteor",
    9: "meteor", 10: "target", 11: "base", 12: "planet", 13: "control",
    14: "wormhole", 15: "worm-travel", 16: "recycle", 17: "ion-storm",
    18: "land-and-drop", 19: "surrender", 20: "ship-built", 21: "ship-trade",
    22: "alliance", 23: "bio-scan", 24: "glory", 25: "glory-damage",
    26: "boarding", 27: "unused", 28: "ground-combat", 29: "mines-explode",
    30: "end", 31: "mine-scoop", 32: "pillage", 33: "ufo", 34: "unused",
    35: "cloak-fail", 36: "loki", 37: "remote-control", 38: "pal",
    39: "build-queue", 40: "web-drain", 41: "native-flag", 42: "ufo-destroyed",
    43: "minefield-status", 44: "failure", 45: "planet-trade",
    46: "minefield-2", 47: "nonexistent-planets", 48: "pal-summary",
    49: "ship-score", 50: "planet-score", 51: "player-score",
    52: "ship-abilities", 53: "minefield-exploding", 54: "enemies",
    55: "production", 56: "repair", 57: "special-defense",
}


def _util_decode(rtype: int, payload: bytes, encoding: str) -> dict[str, Any] | None:
    """Decode a few well-known UTIL records.  Never used for navigation."""
    n = len(payload)
    try:
        if rtype == 13 and n >= 89:
            return {
                "timestamp": decode_cstr(payload[0:18], encoding),
                "turn": _i16(payload, 18),
                "player": _i16(payload, 20),
                "major": payload[22],
                "minor": payload[23],
                "digest": list(struct.unpack_from("<8i", payload, 24)),
                "game": decode_cstr(payload[56:88], encoding),
                "release": chr(payload[88]),
            }
        if rtype == 22:
            return {"bytes": list(payload)}
        if rtype == 30:
            return {"end": True}
        if rtype == 39:
            entries = []
            for off in range(0, n - 9, 10):
                bid, hull, qpos, prio = struct.unpack_from("<hhhi", payload, off)
                entries.append({"bid": bid, "hull": hull,
                                "qpos": qpos, "prio": prio})
            return {"entries": entries}
        if rtype == 43 and n >= 44:
            vals = list(struct.unpack_from("<22h", payload, 0))
            return {"limits": vals[:11], "counts": vals[11:22]}
        if rtype == 51 and n >= 102:
            return {
                "name": decode_cstr(payload[0:50], encoding),
                "id": _i16(payload, 50),
                "turnlimit": _i16(payload, 52),
                "scorelimit": struct.unpack_from("<i", payload, 54)[0],
                "scores": list(struct.unpack_from("<11i", payload, 58)),
            }
    except struct.error:  # pragma: no cover - guarded by length checks
        return None
    return None


def parse_util(source: str | Path | bytes, *, encoding: str = "cp866",
               strict: bool = True) -> UtilStream:
    """Parse a ``UTIL*.DAT`` record stream.

    Navigation is strictly ``rtype:int16 + rsize:uint16 + rsize bytes``.
    A truncated final record raises :class:`VpaDbError` when ``strict`` is
    true, otherwise it is reported via ``remainder``/warnings.
    """
    if isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
    else:
        data = Path(source).read_bytes()
    stream = UtilStream(size=len(data))
    pos = 0
    index = 0
    while pos + 4 <= len(data):
        rtype, rsize = struct.unpack_from("<hH", data, pos)
        end = pos + 4 + rsize
        if end > len(data):
            msg = (f"UTIL record {index} type {rtype} claims {rsize} bytes, "
                   f"past end ({len(data) - pos - 4} left)")
            if strict:
                raise VpaDbError(msg)
            stream.warnings.append(msg)
            break
        payload = data[pos + 4:end]
        stream.records.append(UtilRecord(
            index, rtype, rsize, payload,
            _util_decode(rtype, payload, encoding)))
        pos = end
        index += 1
    stream.remainder = len(data) - pos
    if stream.remainder:
        msg = f"{stream.remainder} trailing bytes in UTIL stream"
        if strict:
            raise VpaDbError(msg)
        stream.warnings.append(msg)
    return stream


# ---------------------------------------------------------------------------
# statistics
# ---------------------------------------------------------------------------

def db_stats(db: VpaDB) -> dict[str, Any]:
    """Aggregate counts over all turns of an already-parsed database."""
    if not db.turns:
        db.parse()
    counts: Counter[str] = Counter()
    for turn in db.turns:
        for block in turn.blocks:
            if block.tag in ENTITY_FIELDS:
                counts[block.tag] += len(block.records)
            elif block.tag in ("IMSG", "OMSG"):
                counts[block.tag] += sum(1 for m in block.messages if m.valid)
                counts[block.tag + "_slots"] += len(block.messages)
            elif block.tag == "MSGO":
                counts[block.tag] += block.data.get("count", 0)
            elif block.tag == "VCRS":
                counts[block.tag] += block.number
            elif block.tag == "MARK":
                counts[block.tag] += block.number
    bases = counts["BASE"]
    messages = counts["IMSG"] + counts["OMSG"]
    out = {
        "path": str(db.path) if db.path else None,
        "size": len(db.data),
        "version": db.version,
        "turns": len(db.turns),
        "first_turn": db.turns[0].number if db.turns else None,
        "last_turn": db.turns[-1].number if db.turns else None,
        "stamps": {
            "first": db.turns[0].stamp if db.turns else "",
            "last": db.turns[-1].stamp if db.turns else "",
        },
        "planets": counts["PLAN"],
        "bases": bases,
        "ships": counts["SHIP"],
        "mines": counts["MINE"],
        "ions": counts["IONS"],
        "ufos": counts["UFOS"],
        "worms": counts["WORM"],
        "messages_in": counts["IMSG"],
        "messages_out": counts["OMSG"],
        "message_slots_in": counts["IMSG_slots"],
        "message_slots_out": counts["OMSG_slots"],
        "message_objects": counts["MSGO"],
        "vcr_records": counts["VCRS"],
        "map_marks": counts["MARK"],
        "messages_per_base": round(messages / bases, 3) if bases else None,
        "warnings": sum(db.warning_counts.values()),
        "warning_counts": dict(db.warning_counts),
        "unknown_tags": dict(db.unknown_tags),
    }
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _iter_db_files(paths: Iterable[str]) -> Iterator[Path]:
    for item in paths:
        p = Path(item)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file():
                    yield child
        else:
            yield p


def _looks_like_db(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(14) == DB_MAGIC
    except OSError:
        return False


def _cmd_dump(args: argparse.Namespace) -> int:
    db = VpaDB(args.file, encoding=args.encoding,
               full_arrays=args.full_arrays, recover=args.recover)
    db.parse()
    out = open(args.jsonl, "w", encoding="utf-8") if args.jsonl not in (None, "-") else sys.stdout

    def emit(obj: dict[str, Any]) -> None:
        out.write(json.dumps(obj, ensure_ascii=False) + "\n")

    try:
        for turn in db.turns:
            emit({
                "type": "turn",
                "file": str(db.path) if db.path else None,
                "turn": turn.number,
                "stamp": turn.stamp,
                "scores": [s.__dict__ for s in turn.scores],
                "blocks": [
                    {"tag": bl.tag, "size": bl.size, "number": bl.number}
                    for bl in turn.blocks
                ],
            })
            if not args.records:
                continue
            for block in turn.blocks:
                for rec in block.records:
                    emit({
                        "type": block.tag.lower(),
                        "turn": turn.number,
                        "id": rec.id,
                        **rec.fields,
                    })
                for msg in block.messages:
                    emit({
                        "type": "message-in" if block.tag == "IMSG"
                                else "message-out",
                        "turn": turn.number,
                        "slot": msg.index,
                        "valid": msg.valid,
                        "from": msg.sender,
                        "to": msg.recipient,
                        "text": msg.text,
                    })
                if block.data and block.tag not in ENTITY_FIELDS:
                    emit({
                        "type": "block",
                        "turn": turn.number,
                        "tag": block.tag,
                        "size": block.size,
                        "number": block.number,
                        **block.data,
                    })
    finally:
        if out is not sys.stdout:
            out.close()
    return 0


def _cmd_util(args: argparse.Namespace) -> int:
    stream = parse_util(args.file, encoding=args.encoding,
                       strict=not args.lenient)
    out = open(args.jsonl, "w", encoding="utf-8") if args.jsonl not in (None, "-") else sys.stdout
    try:
        for rec in stream.records:
            line = {
                "type": "util",
                "index": rec.index,
                "rtype": rec.rtype,
                "name": UTIL_TYPE_NAMES.get(rec.rtype, "unknown"),
                "rsize": rec.rsize,
            }
            if rec.data:
                line.update(rec.data)
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
    finally:
        if out is not sys.stdout:
            out.close()
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    rows = []
    errors = []
    util_rows = []
    for path in _iter_db_files(args.paths):
        if not path.is_file():
            continue
        if _looks_like_db(path):
            db = VpaDB(path, encoding=args.encoding, strict=True,
                       recover=args.recover)
            try:
                db.parse()
            except VpaDbError as exc:
                errors.append({"path": str(path), "error": str(exc)})
                continue
            rows.append(db_stats(db))
        elif path.suffix.upper() == ".DAT" and path.name.upper().startswith("UTIL"):
            try:
                stream = parse_util(path, encoding=args.encoding, strict=True)
            except VpaDbError as exc:
                errors.append({"path": str(path), "error": str(exc)})
                continue
            control = next(
                (r.data for r in stream.records if r.rtype == 13 and r.data), {})
            util_rows.append({
                "path": str(path),
                "size": stream.size,
                "records": len(stream.records),
                "remainder": stream.remainder,
                "type_counts": {str(k): v for k, v in sorted(stream.type_counts.items())},
                "control": control,
            })
    result = {
        "databases": rows,
        "util": util_rows,
        "errors": errors,
        "totals": {
            "databases": len(rows),
            "turns": sum(r["turns"] for r in rows),
            "planets": sum(r["planets"] for r in rows),
            "bases": sum(r["bases"] for r in rows),
            "ships": sum(r["ships"] for r in rows),
            "mines": sum(r["mines"] for r in rows),
            "ions": sum(r["ions"] for r in rows),
            "ufos": sum(r["ufos"] for r in rows),
            "worms": sum(r["worms"] for r in rows),
            "messages_in": sum(r["messages_in"] for r in rows),
            "messages_out": sum(r["messages_out"] for r in rows),
            "message_objects": sum(r["message_objects"] for r in rows),
            "vcr_records": sum(r["vcr_records"] for r in rows),
            "map_marks": sum(r["map_marks"] for r in rows),
            "warnings": sum(r["warnings"] for r in rows),
            "errors": len(errors),
        },
    }
    if args.json:
        text = json.dumps(result, ensure_ascii=False, indent=2)
        if args.json == "-":
            print(text)
        else:
            Path(args.json).write_text(text + "\n", encoding="utf-8")
    else:
        for row in rows:
            print(
                f"{row['path']}: turns={row['turns']} "
                f"({row['first_turn']}..{row['last_turn']}) "
                f"planets={row['planets']} bases={row['bases']} "
                f"ships={row['ships']} msg={row['messages_in']}+{row['messages_out']} "
                f"warn={row['warnings']}")
        for row in util_rows:
            print(f"{row['path']}: util records={row['records']} "
                  f"remainder={row['remainder']} types={row['type_counts']}")
        for err in errors:
            print(f"ERROR {err['path']}: {err['error']}")
        t = result["totals"]
        print(
            f"TOTAL databases={t['databases']} turns={t['turns']} "
            f"planets={t['planets']} bases={t['bases']} ships={t['ships']} "
            f"messages={t['messages_in']}+{t['messages_out']} "
            f"warnings={t['warnings']} errors={t['errors']}")
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vpadb",
        description="Reader for VPA client databases (VPA*.DB) and UTIL*.DAT")
    sub = p.add_subparsers(dest="command", required=True)

    dump = sub.add_parser("dump", help="dump a VPA*.DB as JSONL")
    dump.add_argument("file")
    dump.add_argument("--jsonl", metavar="OUT", default="-",
                      help="output file ('-' for stdout)")
    dump.add_argument("--records", action="store_true",
                      help="also emit entity/message/block records")
    dump.add_argument("--full-arrays", action="store_true",
                      help="include full EPLN/XYPL/PEXP/SEXP/BLDQ arrays")
    dump.add_argument("--recover", action="store_true",
                      help="scan past corrupt block headers inside a turn")
    dump.add_argument("--encoding", default="cp866")
    dump.set_defaults(func=_cmd_dump)

    util = sub.add_parser("util", help="dump a UTIL*.DAT as JSONL")
    util.add_argument("file")
    util.add_argument("--jsonl", metavar="OUT", default="-")
    util.add_argument("--encoding", default="cp866")
    util.add_argument("--lenient", action="store_true",
                      help="report a truncated stream instead of failing")
    util.set_defaults(func=_cmd_util)

    stats = sub.add_parser("stats", help="statistics over DB/UTIL files or dirs")
    stats.add_argument("paths", nargs="+")
    stats.add_argument("--json", metavar="OUT", default=None,
                       help="write JSON report to OUT ('-' for stdout)")
    stats.add_argument("--recover", action="store_true",
                       help="scan past corrupt block headers inside a turn")
    stats.add_argument("--encoding", default="cp866")
    stats.set_defaults(func=_cmd_stats)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:  # e.g. ``... | head``
        try:
            sys.stdout.close()
        except OSError:
            pass
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
