"""Legacy VGA Planets HOST file reader/writer and field-level differ.

The Q (``Q.EXE``/``QPLAYER.Q``) is a host-side AI: it edits the HOST data
files in place instead of writing a ``playerN.trn``.  To turn those edits
into host orders again, we need a dependency-light codec for the legacy
files that keeps every byte outside the records intact and exposes the
record fields by name *and* by byte offset (The Q's builtins address raw
record offsets).

Files handled here (all little-endian, no padding):

===========  ======  ===============================================
file         size    record
===========  ======  ===============================================
PDATA.HST    2+500*85   planet   (:data:`PLANET_LAYOUT`)
BDATA.HST    2+500*156  base     (:data:`BASE_LAYOUT`) + trailing word
SHIP.HST     2+500*107  ship     (:data:`SHIP_LAYOUT`)
MINES.HST    500*12     minefield(:data:`MINE_LAYOUT`)
XYPLAN.DAT   500*6      x, y, owner (:data:`XYPLAN_LAYOUT`)
===========  ======  ===============================================

The two-byte count in front of PDATA/BDATA/SHIP is *not* trustworthy in
old games: PHost writes 500, but the DOS-era files (and The Q's own
output) often carry 0.  :class:`RecordArray` accepts both and writes the
original word back, so a load/save cycle is byte-identical.

Also read (as raw payloads, with small parsers where useful):
HULLSPEC/ENGSPEC/BEAMSPEC/TORPSPEC.DAT, TRUEHULL.DAT, RACE.NM,
PLANET.NM, GREY.HST, HCONFIG.HST, NEXTTURN.HST and the MESS/MESSPNT
message pair.

The record layouts come from :mod:`vgap_host.formats`; the field maps
here are built from the same struct order and are asserted against the
documented record sizes, so a layout change cannot silently shift The
Q's raw field offsets.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Sequence

MAX_PLANETS = 500
MAX_BASES = 500
MAX_SHIPS = 500
MAX_MINES = 500

# ---------------------------------------------------------------------------
# Record layouts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldSpec:
    """One named field inside a fixed-size record.

    ``count`` is the number of elements (1 for scalars, 9 for ``storeE``);
    ``flat_index`` is the position of the first element in the tuple
    returned by ``struct.unpack``.  Array fields are exposed element-wise
    as ``name[1] .. name[count]`` by :meth:`RecordLayout.offset_map`.
    """

    name: str
    offset: int
    code: str
    count: int
    flat_index: int

    @property
    def element_size(self) -> int:
        return struct.calcsize("<" + self.code)

    @property
    def size(self) -> int:
        return self.element_size * self.count

    @property
    def is_array(self) -> bool:
        return self.count > 1

    @property
    def is_text(self) -> bool:
        return self.code.endswith("s")


def _value_count(code: str, count: int) -> int:
    """Number of tuple entries struct.unpack returns for this group."""
    return 1 if code.endswith("s") else count


@dataclass(frozen=True)
class RecordLayout:
    """A fixed-size record: name, struct format and named fields."""

    name: str
    size: int
    fields: tuple[FieldSpec, ...]
    struct_format: str
    _struct: struct.Struct = field(init=False, repr=False, compare=False)
    _by_name: dict[str, FieldSpec] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )

    def __post_init__(self) -> None:
        codec = struct.Struct(self.struct_format)
        if codec.size != self.size:  # pragma: no cover - construction bug
            raise AssertionError(
                f"{self.name}: struct size {codec.size} != layout size {self.size}"
            )
        object.__setattr__(self, "_struct", codec)
        object.__setattr__(self, "_by_name", {f.name: f for f in self.fields})

    # -- values ---------------------------------------------------------
    def unpack(self, raw: bytes, offset: int = 0) -> tuple:
        return self._struct.unpack_from(raw, offset)

    def pack(self, values: Sequence) -> bytes:
        return self._struct.pack(*values)

    def field(self, name: str) -> FieldSpec:
        try:
            return self._by_name[name]
        except KeyError as exc:
            raise KeyError(f"{self.name}: unknown field {name!r}") from exc

    def value(self, record: Sequence, name: str, element: int | None = None):
        """Field value of *record*; arrays return a list unless *element*."""
        spec = self.field(name)
        start = spec.flat_index
        if spec.is_text:
            return record[start]
        if element is not None:
            if not 1 <= element <= spec.count:
                raise IndexError(
                    f"{self.name}.{name}: element {element} outside "
                    f"1..{spec.count}"
                )
            return record[start + element - 1]
        values = list(record[start:start + spec.count])
        return values[0] if spec.count == 1 else values

    def set_value(
        self, record: list, name: str, value, element: int | None = None
    ) -> None:
        spec = self.field(name)
        start = spec.flat_index
        if spec.is_text:
            record[start] = value
        elif element is not None:
            record[start + element - 1] = value
        elif spec.count == 1:
            record[start] = value
        else:
            values = list(value)
            if len(values) != spec.count:
                raise ValueError(
                    f"{self.name}.{name}: expected {spec.count} values, "
                    f"got {len(values)}"
                )
            record[start:start + spec.count] = values

    # -- offsets --------------------------------------------------------
    def offset_of(self, name: str, element: int | None = None) -> int:
        """Byte offset of a field (or one array element) in the record."""
        spec = self.field(name)
        if element is None:
            return spec.offset
        if not 1 <= element <= spec.count:
            raise IndexError(
                f"{self.name}.{name}: element {element} outside 1..{spec.count}"
            )
        return spec.offset + (element - 1) * spec.element_size

    def offset_map(self, *, expand_arrays: bool = True) -> dict[str, int]:
        """``name -> byte offset`` (arrays optionally expanded element-wise)."""
        result: dict[str, int] = {}
        for spec in self.fields:
            result[spec.name] = spec.offset
            if expand_arrays and spec.is_array and not spec.is_text:
                for index in range(1, spec.count + 1):
                    result[f"{spec.name}[{index}]"] = (
                        spec.offset + (index - 1) * spec.element_size
                    )
        return result

    def field_names(self, *, expand_arrays: bool = False) -> list[str]:
        names: list[str] = []
        for spec in self.fields:
            if expand_arrays and spec.is_array and not spec.is_text:
                names.extend(f"{spec.name}[{i}]" for i in range(1, spec.count + 1))
            else:
                names.append(spec.name)
        return names


def _make_layout(name: str, groups: Iterable[tuple[str, str, int]]) -> RecordLayout:
    """Build a :class:`RecordLayout` from ``(name, struct code, count)``."""
    fields: list[FieldSpec] = []
    parts: list[str] = []
    offset = 0
    flat = 0
    for field_name, code, count in groups:
        codec = struct.Struct("<" + code)
        fields.append(
            FieldSpec(
                name=field_name,
                offset=offset,
                code=code,
                count=count,
                flat_index=flat,
            )
        )
        parts.append(f"{count}{code}" if count != 1 else code)
        offset += codec.size * count
        flat += _value_count(code, count)
    return RecordLayout(
        name=name,
        size=offset,
        fields=tuple(fields),
        struct_format="<" + "".join(parts),
    )


#: PDATA.HST planet record (85 bytes).  The names match
#: :class:`vgap_host.formats.Planet`.
PLANET_LAYOUT = _make_layout(
    "planet",
    [
        ("pNum", "h", 1),
        ("Id", "h", 1),
        ("fCode", "3s", 1),
        ("mines", "h", 1),
        ("factories", "h", 1),
        ("SDI", "h", 1),
        ("eleN", "i", 1),
        ("eleT", "i", 1),
        ("eleD", "i", 1),
        ("eleM", "i", 1),
        ("eleC", "i", 1),
        ("eleS", "i", 1),
        ("money", "i", 1),
        ("resN", "i", 1),
        ("resT", "i", 1),
        ("resD", "i", 1),
        ("resM", "i", 1),
        ("easyN", "h", 1),
        ("easyT", "h", 1),
        ("easyD", "h", 1),
        ("easyM", "h", 1),
        ("taxC", "h", 1),
        ("taxN", "h", 1),
        ("happinessC", "h", 1),
        ("happinessN", "h", 1),
        ("SPI", "h", 1),
        ("native", "i", 1),
        ("species", "h", 1),
        ("climate", "h", 1),
        ("bStarbase", "h", 1),
    ],
)

#: BDATA.HST starbase record (156 bytes).
BASE_LAYOUT = _make_layout(
    "base",
    [
        ("ID", "h", 1),
        ("pNum", "h", 1),
        ("defense", "h", 1),
        ("damage", "h", 1),
        ("techE", "h", 1),
        ("techH", "h", 1),
        ("techW", "h", 1),
        ("techT", "h", 1),
        ("storeE", "h", 9),
        ("storeH", "h", 20),
        ("storeW", "h", 10),
        ("storeT", "h", 10),
        ("storeTorps", "h", 10),
        ("storeF", "h", 1),
        ("workonshipID", "h", 1),
        ("workonshipAction", "h", 1),
        ("mission", "h", 1),
        ("makeshipH", "h", 1),
        ("makeshipE", "h", 1),
        ("makeshipW", "h", 1),
        ("makeshipWc", "h", 1),
        ("makeshipT", "h", 1),
        ("makeshipTc", "h", 1),
        ("makeshipFc", "h", 1),
    ],
)

#: SHIP.HST ship record (107 bytes).
SHIP_LAYOUT = _make_layout(
    "ship",
    [
        ("ID", "h", 1),
        ("pNum", "h", 1),
        ("fCode", "3s", 1),
        ("warp", "h", 1),
        ("xWay", "h", 1),
        ("yWay", "h", 1),
        ("xShip", "h", 1),
        ("yShip", "h", 1),
        ("eng", "h", 1),
        ("hull", "h", 1),
        ("weapon", "h", 1),
        ("wbanks", "h", 1),
        ("bays", "h", 1),
        ("tube", "h", 1),
        ("torp", "h", 1),
        ("tbanks", "h", 1),
        ("mission", "h", 1),
        ("enemy", "h", 1),
        ("tow", "h", 1),
        ("damage", "h", 1),
        ("crew", "h", 1),
        ("col", "h", 1),
        ("nm", "20s", 1),
        ("eleN", "h", 1),
        ("eleT", "h", 1),
        ("eleD", "h", 1),
        ("eleM", "h", 1),
        ("eleS", "h", 1),
        ("unN", "h", 1),
        ("unT", "h", 1),
        ("unD", "h", 1),
        ("unM", "h", 1),
        ("unCol", "h", 1),
        ("unS", "h", 1),
        ("unplanet", "h", 1),
        ("transN", "h", 1),
        ("transT", "h", 1),
        ("transD", "h", 1),
        ("transM", "h", 1),
        ("transC", "h", 1),
        ("transS", "h", 1),
        ("transtarget", "h", 1),
        ("iTarget", "h", 1),
        ("cash", "h", 1),
    ],
)

#: MINES.HST minefield record (12 bytes).
MINE_LAYOUT = _make_layout(
    "mine",
    [("X", "h", 1), ("Y", "h", 1), ("R", "h", 1), ("Z", "i", 1), ("W", "h", 1)],
)

#: XYPLAN.DAT/HST record (6 bytes): x, y, owner.
XYPLAN_LAYOUT = _make_layout(
    "xyplan", [("x", "h", 1), ("y", "h", 1), ("pNum", "h", 1)]
)

# -- public offset maps (The Q addresses records by raw byte offset) -------
PLANET_FIELD_OFFSETS = PLANET_LAYOUT.offset_map()
BASE_FIELD_OFFSETS = BASE_LAYOUT.offset_map()
SHIP_FIELD_OFFSETS = SHIP_LAYOUT.offset_map()
MINE_FIELD_OFFSETS = MINE_LAYOUT.offset_map()
XYPLAN_FIELD_OFFSETS = XYPLAN_LAYOUT.offset_map()

RECORD_SIZES = {
    "planet": PLANET_LAYOUT.size,
    "base": BASE_LAYOUT.size,
    "ship": SHIP_LAYOUT.size,
    "mine": MINE_LAYOUT.size,
    "xyplan": XYPLAN_LAYOUT.size,
}

#: Identity field of each entity (target id used by TRN orders).
IDENTITY_FIELDS = {
    "planet": "Id",
    "base": "ID",
    "ship": "ID",
    "mine": "X",
    "xyplan": "x",
}

#: Owner field of each entity (``None`` when the entity has no owner).
OWNER_FIELDS = {
    "planet": "pNum",
    "base": "pNum",
    "ship": "pNum",
    "mine": None,
    "xyplan": "pNum",
}


class HostDataError(ValueError):
    """A HOST file is truncated or has an unexpected size."""


# ---------------------------------------------------------------------------
# File layouts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FileLayout:
    """On-disk framing of one record array."""

    key: str
    filename: str
    record: RecordLayout
    count: int
    header_size: int = 0
    trailer_size: int = 0

    @property
    def body_size(self) -> int:
        return self.count * self.record.size

    @property
    def size(self) -> int:
        return self.header_size + self.body_size + self.trailer_size

    def aliases(self) -> tuple[str, ...]:
        if self.key == "xyplan":
            return ("xyplan.dat", "xyplan.hst")
        return (self.filename,)


FILE_LAYOUTS: dict[str, FileLayout] = {
    "planets": FileLayout("planets", "PDATA.HST", PLANET_LAYOUT, MAX_PLANETS, 2, 0),
    "bases": FileLayout("bases", "BDATA.HST", BASE_LAYOUT, MAX_BASES, 2, 2),
    "ships": FileLayout("ships", "SHIP.HST", SHIP_LAYOUT, MAX_SHIPS, 2, 0),
    "mines": FileLayout("mines", "MINES.HST", MINE_LAYOUT, MAX_MINES, 0, 0),
    "xyplan": FileLayout("xyplan", "XYPLAN.DAT", XYPLAN_LAYOUT, MAX_PLANETS, 0, 0),
}

#: Spec files: name -> (record size, number of records).  The Q keeps its
#: own copies with 60/66/36/38-byte records; the DOS/PHost files on disk are
#: 60/66/36/47 bytes (TORPSPEC.DAT is 47 bytes per record, The Q reads the
#: first 38 bytes of each).
SPEC_FILES: dict[str, tuple[int, int]] = {
    "HULLSPEC.DAT": (60, 105),
    "ENGSPEC.DAT": (66, 9),
    "BEAMSPEC.DAT": (36, 10),
    "TORPSPEC.DAT": (47, 10),
}
TRUEHULL_DAT = "TRUEHULL.DAT"
RACE_NM = "RACE.NM"
PLANET_NM = "PLANET.NM"
GREY_HST = "GREY.HST"
HCONFIG_HST = "HCONFIG.HST"
NEXTTURN_HST = "NEXTTURN.HST"

#: PLANET.NM is 500 middle names of 20 bytes.
PLANET_NM_RECORD = 20


def find_file(directory: str | Path, name: str) -> Path | None:
    """Case-insensitive file lookup (DOS names on a case-sensitive FS)."""
    directory = Path(directory)
    direct = directory / name
    if direct.exists():
        return direct
    wanted = name.casefold()
    try:
        for entry in directory.iterdir():
            if entry.is_file() and entry.name.casefold() == wanted:
                return entry
    except OSError:
        return None
    return None


# ---------------------------------------------------------------------------
# Record arrays
# ---------------------------------------------------------------------------


@dataclass
class RecordArray:
    """500 fixed-size records plus the exact header/trailer bytes.

    ``header`` and ``trailer`` are kept verbatim, so the legacy count word
    (0 or 500) and BDATA's trailing turn word survive a save unchanged.
    """

    layout: RecordLayout
    records: list[tuple]
    header: bytes = b""
    trailer: bytes = b""
    source: Path | None = None

    # -- construction ---------------------------------------------------
    @classmethod
    def from_bytes(
        cls,
        raw: bytes,
        file_layout: FileLayout,
        *,
        source: Path | None = None,
    ) -> "RecordArray":
        if len(raw) < file_layout.header_size + file_layout.body_size:
            raise HostDataError(
                f"{file_layout.filename}: {len(raw)} bytes, need at least "
                f"{file_layout.header_size + file_layout.body_size}"
            )
        end = file_layout.header_size + file_layout.body_size
        header = raw[: file_layout.header_size]
        trailer = raw[end:]  # includes the declared trailer and any extra
        records = [
            file_layout.record.unpack(
                raw, file_layout.header_size + i * file_layout.record.size
            )
            for i in range(file_layout.count)
        ]
        # ``trailer`` keeps the declared trailer plus any extra bytes, so an
        # unexpected file variant still round-trips.
        return cls(
            layout=file_layout.record,
            records=records,
            header=header,
            trailer=trailer,
            source=source,
        )

    @classmethod
    def load(cls, path: str | Path, file_layout: FileLayout) -> "RecordArray":
        path = Path(path)
        return cls.from_bytes(path.read_bytes(), file_layout, source=path)

    @classmethod
    def blank(
        cls,
        file_layout: FileLayout,
        *,
        count_word: int | None = 500,
    ) -> "RecordArray":
        header = b""
        if file_layout.header_size:
            word = file_layout.count if count_word is None else count_word
            header = struct.pack("<H", word & 0xFFFF)
        header = header.ljust(file_layout.header_size, b"\x00")
        trailer = b"\x00" * file_layout.trailer_size
        values: list = []
        for spec in file_layout.record.fields:
            if spec.is_text:
                values.append(b"\x00" * spec.element_size)
            else:
                values.extend([0] * spec.count)
        record = tuple(values)
        return cls(
            layout=file_layout.record,
            records=[record] * file_layout.count,
            header=header,
            trailer=trailer,
        )

    # -- values ---------------------------------------------------------
    @property
    def count_word(self) -> int | None:
        if len(self.header) < 2:
            return None
        return struct.unpack_from("<H", self.header, 0)[0]

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, index: int) -> tuple:
        return self.records[index]

    def __iter__(self) -> Iterator[tuple]:
        return iter(self.records)

    def field(self, index: int, name: str, element: int | None = None):
        return self.layout.value(self.records[index], name, element)

    def owner(self, index: int) -> int:
        field_name = OWNER_FIELDS.get(self.layout.name)
        if field_name is None:
            return 0
        return int(self.layout.value(self.records[index], field_name))

    def record_id(self, index: int) -> int:
        field_name = IDENTITY_FIELDS.get(self.layout.name)
        if field_name is None:
            return 0
        return int(self.layout.value(self.records[index], field_name))

    def find_by_id(self, record_id: int) -> int | None:
        for index in range(len(self.records)):
            if self.record_id(index) == record_id:
                return index
        return None

    def set_field(
        self, index: int, name: str, value, element: int | None = None
    ) -> None:
        record = list(self.records[index])
        self.layout.set_value(record, name, value, element)
        self.records[index] = tuple(record)

    # -- serialisation --------------------------------------------------
    def to_bytes(self) -> bytes:
        body = bytearray()
        for record in self.records:
            body += self.layout.pack(record)
        return bytes(self.header) + bytes(body) + bytes(self.trailer)

    def save(self, path: str | Path) -> None:
        Path(path).write_bytes(self.to_bytes())

    def copy(self) -> "RecordArray":
        return RecordArray(
            layout=self.layout,
            records=[tuple(record) for record in self.records],
            header=bytes(self.header),
            trailer=bytes(self.trailer),
            source=self.source,
        )


# ---------------------------------------------------------------------------
# Messages (MESS/MESSPNT)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HostMessage:
    """One host message as stored in MESS.TMP/MESSPNT.TMP.

    ``raw`` is the +13 encoded on-disk body; ``text`` is decoded;
    ``body`` strips the ``(-rNNNN)<<< Sub Space Message >>> ...`` header,
    which the host regenerates from the TRN sender/receiver fields.
    """

    recipient: int
    offset: int
    raw: bytes
    text: str
    body: str

    def as_dict(self) -> dict:
        return {
            "recipient": self.recipient,
            "offset": self.offset,
            "text": self.text,
        }


#: Pointer record of MESSPNT: length word, recipient, 32-bit file offset.
#: The length word is unreliable (The Q writes the sender race there for the
#: first record), so the offset is authoritative.
MESSPNT_RECORD = struct.Struct("<HHI")

#: Every byte of a MESS body is the plaintext byte plus 13.
MESSAGE_SHIFT = 13


def decode_message(raw: bytes) -> str:
    return bytes((byte - MESSAGE_SHIFT) & 0xFF for byte in raw).decode(
        "cp1251", errors="replace"
    )


def encode_message(text: str | bytes) -> bytes:
    raw = text.encode("cp1251") if isinstance(text, str) else bytes(text)
    return bytes((byte + MESSAGE_SHIFT) & 0xFF for byte in raw)


def _message_body(text: str) -> str:
    """Drop the client-visible envelope header from a host message."""
    marker = "\r\r"
    head, separator, rest = text.partition(marker)
    if separator and head.lstrip().startswith("(-") and "Message" in head:
        return rest
    return text


def parse_messages(mess: bytes, messpnt: bytes) -> list[HostMessage]:
    """Split a MESS/MESSPNT pair using the pointer offsets.

    The pointer entries are 8-byte ``<length:u16, recipient:u16,
    offset:u32>`` records (1-based offsets).  The length word cannot be
    trusted, but the offsets are monotonic, so message *i* runs from
    ``offset[i]-1`` to ``offset[i+1]-1`` (last one to EOF).
    """
    starts: list[tuple[int, int]] = []
    for position in range(0, len(messpnt) - MESSPNT_RECORD.size + 1, MESSPNT_RECORD.size):
        _length, recipient, offset = MESSPNT_RECORD.unpack_from(messpnt, position)
        if offset <= 0 or offset > len(mess) + 1:
            continue
        starts.append((offset - 1, recipient))
    starts.sort()
    filtered: list[tuple[int, int]] = []
    for start, recipient in starts:
        if filtered and start <= filtered[-1][0]:
            continue
        filtered.append((start, recipient))
    starts = filtered
    messages: list[HostMessage] = []
    for index, (start, recipient) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(mess)
        raw = mess[start:end]
        text = decode_message(raw)
        messages.append(
            HostMessage(
                recipient=recipient,
                offset=start,
                raw=raw,
                text=text,
                body=_message_body(text),
            )
        )
    return messages


def message_files(
    directory: str | Path,
) -> tuple[Path | None, Path | None]:
    """Locate the message body/pointer files (case-insensitively)."""
    directory = Path(directory)
    mess = (
        find_file(directory, "MESS.TMP")
        or find_file(directory, "MESS.DAT")
        or find_file(directory, "MESS.OLD")
    )
    pointer = (
        find_file(directory, "MESSPNT.TMP")
        or find_file(directory, "MESSPNT.DAT")
        or find_file(directory, "MESSPNT.OLD")
    )
    return mess, pointer


def read_messages(directory: str | Path) -> list[HostMessage]:
    """Read MESS.TMP/MESSPNT.TMP (or MESS.DAT/MESSPNT.DAT) if present."""
    mess, pointer = message_files(directory)
    if mess is None or pointer is None:
        return []
    return parse_messages(mess.read_bytes(), pointer.read_bytes())


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldChange:
    """One field difference between a base and a modified record."""

    entity: str
    index: int
    record_id: int
    field: str
    old: object
    new: object
    offset: int

    @property
    def delta(self) -> int | None:
        if isinstance(self.old, int) and isinstance(self.new, int):
            return self.new - self.old
        return None

    def describe(self) -> str:
        return (
            f"{self.entity}[{self.index}] id={self.record_id} "
            f"{self.field}: {self.old!r} -> {self.new!r}"
        )


@dataclass
class HostDiff:
    """Field-level diff of two :class:`HostData` snapshots."""

    changes: dict[str, list[FieldChange]] = field(default_factory=dict)
    messages_added: list[HostMessage] = field(default_factory=list)
    messages_removed: list[HostMessage] = field(default_factory=list)

    def add(self, entity: str, change: FieldChange) -> None:
        self.changes.setdefault(entity, []).append(change)

    def entity(self, name: str) -> list[FieldChange]:
        return self.changes.get(name, [])

    def all_changes(self) -> list[FieldChange]:
        result: list[FieldChange] = []
        for name in self.changes:
            result.extend(self.changes[name])
        return result

    def changed_fields(self, entity: str | None = None) -> set[str]:
        source = self.all_changes() if entity is None else self.entity(entity)
        return {change.field for change in source}

    def __bool__(self) -> bool:
        return bool(self.changes or self.messages_added or self.messages_removed)

    def summary(self) -> str:
        parts = [
            f"{entity}:{len(changes)}"
            for entity, changes in self.changes.items()
            if changes
        ]
        if self.messages_added:
            parts.append(f"messages+{len(self.messages_added)}")
        if self.messages_removed:
            parts.append(f"messages-{len(self.messages_removed)}")
        return " ".join(parts) if parts else "no changes"


def diff_arrays(
    old: RecordArray, new: RecordArray, entity: str
) -> list[FieldChange]:
    """Compare two record arrays field by field (arrays element-wise)."""
    if old.layout is not new.layout:
        raise ValueError(f"{entity}: record layouts differ")
    layout = old.layout
    changes: list[FieldChange] = []
    for index in range(min(len(old), len(new))):
        before = old.records[index]
        after = new.records[index]
        record_id = old.record_id(index)
        for spec in layout.fields:
            if spec.is_text:
                old_value = before[spec.flat_index]
                new_value = after[spec.flat_index]
                if old_value != new_value:
                    changes.append(
                        FieldChange(
                            entity, index, record_id, spec.name,
                            old_value, new_value, spec.offset,
                        )
                    )
                continue
            start = spec.flat_index
            for element in range(spec.count):
                old_value = before[start + element]
                new_value = after[start + element]
                if old_value == new_value:
                    continue
                name = (
                    spec.name
                    if spec.count == 1
                    else f"{spec.name}[{element + 1}]"
                )
                changes.append(
                    FieldChange(
                        entity,
                        index,
                        record_id,
                        name,
                        old_value,
                        new_value,
                        spec.offset + element * spec.element_size,
                    )
                )
    return changes


def _message_key(message: HostMessage) -> tuple[int, str]:
    return (message.recipient, message.body)


# ---------------------------------------------------------------------------
# HostData
# ---------------------------------------------------------------------------


@dataclass
class HostData:
    """A directory's worth of HOST data, loadable and writable losslessly."""

    directory: Path | None = None
    planets: RecordArray | None = None
    bases: RecordArray | None = None
    ships: RecordArray | None = None
    mines: RecordArray | None = None
    xyplan: RecordArray | None = None
    messages: list[HostMessage] = field(default_factory=list)
    race_names: list[str] = field(default_factory=list)
    planet_names: list[str] = field(default_factory=list)
    specs: dict[str, bytes] = field(default_factory=dict)
    raw_files: dict[str, bytes] = field(default_factory=dict)
    source_names: dict[str, str] = field(default_factory=dict)

    # -- loading --------------------------------------------------------
    @classmethod
    def load(
        cls,
        directory: str | Path,
        *,
        core: Sequence[str] = ("planets", "bases", "ships", "mines", "xyplan"),
        extras: Sequence[str] = (
            "specs", "race_names", "planet_names", "grey", "hconfig",
            "nextturn", "messages",
        ),
        allow_missing: bool = False,
    ) -> "HostData":
        directory = Path(directory)
        if not directory.is_dir():
            raise HostDataError(f"not a directory: {directory}")
        data = cls(directory=directory)
        for key in core:
            file_layout = FILE_LAYOUTS[key]
            path = None
            for alias in file_layout.aliases():
                path = find_file(directory, alias)
                if path is not None:
                    break
            if path is None:
                if allow_missing:
                    continue
                raise HostDataError(
                    f"{directory}: missing {file_layout.filename}"
                )
            setattr(data, key, RecordArray.load(path, file_layout))
            data.source_names[key] = path.name

        if "specs" in extras:
            for name in SPEC_FILES:
                path = find_file(directory, name)
                if path is not None:
                    data.specs[name] = path.read_bytes()
                    data.source_names[name] = path.name
            truehull = find_file(directory, TRUEHULL_DAT)
            if truehull is not None:
                data.raw_files[TRUEHULL_DAT] = truehull.read_bytes()
                data.source_names[TRUEHULL_DAT] = truehull.name
        if "race_names" in extras:
            path = find_file(directory, RACE_NM)
            if path is not None:
                data.race_names = read_race_names(path)
                data.raw_files[RACE_NM] = path.read_bytes()
                data.source_names[RACE_NM] = path.name
        if "planet_names" in extras:
            path = find_file(directory, PLANET_NM)
            if path is not None:
                data.planet_names = read_planet_names(path)
                data.raw_files[PLANET_NM] = path.read_bytes()
                data.source_names[PLANET_NM] = path.name
        for logical_name, filename in (
            ("grey", GREY_HST),
            ("hconfig", HCONFIG_HST),
            ("nextturn", NEXTTURN_HST),
        ):
            if logical_name not in extras:
                continue
            path = find_file(directory, filename)
            if path is not None:
                data.raw_files[filename] = path.read_bytes()
                data.source_names[logical_name] = path.name
        if "messages" in extras:
            mess, pointer = message_files(directory)
            if mess is not None and pointer is not None:
                data.messages = parse_messages(
                    mess.read_bytes(), pointer.read_bytes()
                )
                # Keep the bytes too, so save() is lossless for messages.
                data.raw_files[mess.name] = mess.read_bytes()
                data.raw_files[pointer.name] = pointer.read_bytes()
        return data

    # -- convenience ----------------------------------------------------
    def array(self, entity: str) -> RecordArray:
        aliases = {
            "planet": "planets",
            "base": "bases",
            "ship": "ships",
            "mine": "mines",
            "xyplan": "xyplan",
            "xy": "xyplan",
        }
        key = aliases.get(entity, entity)
        value = getattr(self, key, None)
        if value is None:
            raise HostDataError(f"{self.directory}: {entity} data not loaded")
        return value

    def field(
        self, entity: str, index: int, name: str, element: int | None = None
    ):
        return self.array(entity).field(index, name, element)

    def set_field(
        self,
        entity: str,
        index: int,
        name: str,
        value,
        element: int | None = None,
    ) -> None:
        self.array(entity).set_field(index, name, value, element)

    def owner(self, entity: str, index: int) -> int:
        return self.array(entity).owner(index)

    def record_id(self, entity: str, index: int) -> int:
        return self.array(entity).record_id(index)

    def turn_number(self) -> int:
        raw = self.raw_files.get(NEXTTURN_HST)
        if raw is None or len(raw) < 20:
            return 0
        return struct.unpack_from("<H", raw, 18)[0]

    def spec_records(self, name: str) -> list[bytes]:
        """Split a loaded spec file into its fixed-size records."""
        raw = self.specs.get(name)
        if raw is None:
            return []
        record_size, _count = SPEC_FILES[name]
        return [
            record
            for record in split_records(raw, record_size)
            if len(record) == record_size
        ]

    def truehull(self) -> bytes:
        return self.raw_files.get(TRUEHULL_DAT, b"")

    def planet_at(self, x: int, y: int) -> int | None:
        """Index of the planet whose map position is (x, y), if any."""
        for index in range(len(self.array("xyplan"))):
            if (
                self.field("xyplan", index, "x") == x
                and self.field("xyplan", index, "y") == y
            ):
                return index
        return None

    # -- diff / copy ----------------------------------------------------
    def diff(self, other: "HostData") -> HostDiff:
        result = HostDiff()
        for entity, key in (
            ("planet", "planets"),
            ("base", "bases"),
            ("ship", "ships"),
            ("mine", "mines"),
            ("xyplan", "xyplan"),
        ):
            old = getattr(self, key)
            new = getattr(other, key)
            if old is None or new is None:
                continue
            for change in diff_arrays(old, new, entity):
                result.add(entity, change)
        old_messages = {_message_key(message): message for message in self.messages}
        new_messages = {_message_key(message): message for message in other.messages}
        result.messages_added = [
            message for key, message in new_messages.items() if key not in old_messages
        ]
        result.messages_removed = [
            message for key, message in old_messages.items() if key not in new_messages
        ]
        return result

    def copy(self) -> "HostData":
        return HostData(
            directory=self.directory,
            planets=self.planets.copy() if self.planets else None,
            bases=self.bases.copy() if self.bases else None,
            ships=self.ships.copy() if self.ships else None,
            mines=self.mines.copy() if self.mines else None,
            xyplan=self.xyplan.copy() if self.xyplan else None,
            messages=list(self.messages),
            race_names=list(self.race_names),
            planet_names=list(self.planet_names),
            specs=dict(self.specs),
            raw_files=dict(self.raw_files),
            source_names=dict(self.source_names),
        )

    # -- saving ---------------------------------------------------------
    def save(self, directory: str | Path, *, include_raw: bool = True) -> None:
        """Write every loaded file; untouched files keep their exact bytes."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        for key, file_layout in FILE_LAYOUTS.items():
            array = getattr(self, key, None)
            if array is None:
                continue
            name = self.source_names.get(key, file_layout.filename)
            array.save(directory / name)
        if include_raw:
            for name, raw in self.raw_files.items():
                target = self.source_names.get(name, name)
                (directory / target).write_bytes(raw)
            for name, raw in self.specs.items():
                target = self.source_names.get(name, name)
                (directory / target).write_bytes(raw)


# ---------------------------------------------------------------------------
# Spec/name helpers
# ---------------------------------------------------------------------------


def split_records(raw: bytes, record_size: int) -> list[bytes]:
    """Split *raw* into fixed records, returning a short tail as-is."""
    records = [
        raw[offset:offset + record_size]
        for offset in range(0, len(raw) - record_size + 1, record_size)
    ]
    tail = raw[len(records) * record_size:]
    if tail:
        records.append(tail)
    return records


def read_race_names(path: str | Path) -> list[str]:
    """RACE.NM: eleven long names, then eleven middle, then eleven short.

    The file is a stream of three name tables (30, 20 and 12 bytes per
    race), not one 62-byte record per race; the short table is what
    clients show in ship and planet lists.
    """
    raw = Path(path).read_bytes()
    base = 11 * (30 + 20)  # start of the short names
    names: list[str] = []
    for index in range(11):
        chunk = raw[base + index * 12:base + (index + 1) * 12]
        if not chunk:
            break
        names.append(
            chunk.split(b"\x00", 1)[0].decode("cp1251", errors="replace").strip()
        )
    return names


def read_planet_names(path: str | Path) -> list[str]:
    """PLANET.NM: 500 middle names of 20 bytes."""
    raw = Path(path).read_bytes()
    names: list[str] = []
    for index in range(MAX_PLANETS):
        chunk = raw[index * PLANET_NM_RECORD:(index + 1) * PLANET_NM_RECORD]
        if not chunk:
            break
        names.append(
            chunk.split(b"\x00", 1)[0].decode("cp1251", errors="replace").strip()
        )
    return names


def read_grey_words(path: str | Path) -> list[int]:
    """First 500 words of GREY.HST (planet->race mapping)."""
    raw = Path(path).read_bytes()
    return [
        struct.unpack_from("<H", raw, index * 2)[0]
        for index in range(min(MAX_PLANETS, len(raw) // 2))
    ]


def read_nextturn(path: str | Path) -> int:
    """Turn number stored in NEXTTURN.HST (word at offset 18)."""
    raw = Path(path).read_bytes()
    if len(raw) < 20:
        return 0
    return struct.unpack_from("<H", raw, 18)[0]


__all__ = [
    "BASE_FIELD_OFFSETS",
    "BASE_LAYOUT",
    "FieldChange",
    "FieldSpec",
    "FILE_LAYOUTS",
    "FileLayout",
    "HCONFIG_HST",
    "GREY_HST",
    "HostData",
    "HostDataError",
    "HostDiff",
    "HostMessage",
    "IDENTITY_FIELDS",
    "MESSAGE_SHIFT",
    "MESSPNT_RECORD",
    "MINE_FIELD_OFFSETS",
    "MINE_LAYOUT",
    "NEXTTURN_HST",
    "OWNER_FIELDS",
    "PLANET_FIELD_OFFSETS",
    "PLANET_LAYOUT",
    "PLANET_NM",
    "RACE_NM",
    "RECORD_SIZES",
    "RecordArray",
    "RecordLayout",
    "SHIP_FIELD_OFFSETS",
    "SHIP_LAYOUT",
    "SPEC_FILES",
    "TRUEHULL_DAT",
    "XYPLAN_FIELD_OFFSETS",
    "XYPLAN_LAYOUT",
    "decode_message",
    "diff_arrays",
    "encode_message",
    "find_file",
    "message_files",
    "parse_messages",
    "read_grey_words",
    "read_messages",
    "read_nextturn",
    "read_planet_names",
    "read_race_names",
    "split_records",
]
