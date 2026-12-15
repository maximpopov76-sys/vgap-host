"""Dataclass models for VGA Planets RST and TRN files.

The on-disk records are little-endian and have no padding.  Fixed-width
character fields are kept as :class:`bytes` so that a parse/write cycle does
not lose information (ship and planet names in particular may use any DOS
code page).  Helper properties decode them as text when a human-readable
value is wanted.

Only the record *shapes* live here; the binary codecs are in
:mod:`vgap_bot.rst` and :mod:`vgap_bot.trn`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Record sizes (verified against the Pascal/C sources)
# ---------------------------------------------------------------------------
SHIP_SIZE = 107
PLANET_SIZE = 85
BASE_SIZE = 156
TARGET_SIZE = 34
VCR_OBJECT_SIZE = 42
VCR_SIZE = 100
MESSAGE_HEADER_SIZE = 6
SHIPXY_SIZE = 8
GENERAL_DATA_SIZE = 144

RST_POINTER_COUNT = 8
RST_HEADER_SIZE = 32
RST_EXTENDED_HEADER_SIZE = 96


def decode_text(raw: bytes, encoding: str = "cp1251") -> str:
    """Decode a NUL/space padded DOS string."""
    return raw.split(b"\x00", 1)[0].decode(encoding, errors="replace").strip()


# ---------------------------------------------------------------------------
# RST
# ---------------------------------------------------------------------------
@dataclass
class RstHeader:
    """The eight section pointers and the optional VER3.5 metadata.

    ``sections`` holds the pointers exactly as stored: they are 1-based
    file offsets (as in the original Basic/DOS code), so section *i* starts
    at ``sections[i] - 1``.
    """

    sections: list[int] = field(default_factory=lambda: [0] * RST_POINTER_COUNT)
    signature: str = ""
    version: str = ""
    kore_data: int = 0
    leech_data: int = 0
    xufo_data: int = 0
    extra: list[int] = field(default_factory=list)

    def offset(self, section: int) -> int:
        """Zero-based offset of 1-based section *section* (1..8)."""
        pointer = self.sections[section - 1]
        return pointer - 1 if pointer else -1


@dataclass
class GeneralData:
    """Section 7: turn stamp, scores, race, password and checksums."""

    timestamp: bytes = b""
    scores: list[int] = field(default_factory=lambda: [0] * 44)
    player: int = 0
    password: bytes = b""
    checksums: list[int] = field(default_factory=lambda: [0, 0, 0])
    turn: int = 0
    time_checksum: int = 0
    #: PHost's ShipLimit.  The RST does not carry it; callers may fill it
    #: from the game configuration, otherwise the standard 500 applies.
    ship_limit: int = 500

    @property
    def date_text(self) -> str:
        return self.timestamp[:10].decode("ascii", errors="replace")

    @property
    def time_text(self) -> str:
        return self.timestamp[10:18].decode("ascii", errors="replace")


@dataclass
class Ship:
    """One 107-byte ship record from RST section 1."""

    ID: int = 0
    pNum: int = 0
    fcode: bytes = b"000"
    warp: int = 0
    xWay: int = 0
    yWay: int = 0
    xShip: int = 0
    yShip: int = 0
    eng: int = 1
    hull: int = 1
    weapon: int = 0
    wbanks: int = 0
    bays: int = 0
    tube: int = 0
    fish: int = 0
    tbanks: int = 0
    mission: int = 0
    enemy: int = 0
    tow: int = 0
    damage: int = 0
    crew: int = 1
    col: int = 0
    name: bytes = b""
    eleN: int = 0
    eleT: int = 0
    eleD: int = 0
    eleM: int = 0
    eleS: int = 0
    unN: int = 0
    unT: int = 0
    unD: int = 0
    unM: int = 0
    unCol: int = 0
    unS: int = 0
    unplanet: int = 0
    transN: int = 0
    transT: int = 0
    transD: int = 0
    transM: int = 0
    transC: int = 0
    transS: int = 0
    transtarget: int = 0
    iTarget: int = 0
    cash: int = 0

    @property
    def name_text(self) -> str:
        return decode_text(self.name)


@dataclass
class Planet:
    """One 85-byte planet record from RST section 3."""

    pNum: int = 0
    Id: int = 0
    fcode: bytes = b"000"
    mines: int = 0
    factories: int = 0
    defposts: int = 0
    Nmined: int = 0
    Tmined: int = 0
    Dmined: int = 0
    Mmined: int = 0
    colonists: int = 0
    supplies: int = 0
    credits: int = 0
    Nground: int = 0
    Tground: int = 0
    Dground: int = 0
    Mground: int = 0
    Ndens: int = 0
    Tdens: int = 0
    Ddens: int = 0
    Mdens: int = 0
    Ctax: int = 0
    Ntax: int = 0
    Chappy: int = 0
    Nhappy: int = 0
    Ngov: int = 0
    natives: int = 0
    nrace: int = 0
    temp: int = 0
    buildbase: int = 0


@dataclass
class Base:
    """One 156-byte starbase record from RST section 4."""

    baseID: int = 0
    pNum: int = 0
    defense: int = 0
    damage: int = 0
    Etech: int = 0
    Htech: int = 0
    Wtech: int = 0
    Ttech: int = 0
    Estore: list[int] = field(default_factory=lambda: [0] * 9)
    Hstore: list[int] = field(default_factory=lambda: [0] * 20)
    Bstore: list[int] = field(default_factory=lambda: [0] * 10)
    Tstore: list[int] = field(default_factory=lambda: [0] * 10)
    torps: list[int] = field(default_factory=lambda: [0] * 10)
    fighters: int = 0
    opID: int = 0
    op: int = 0
    mission: int = 0
    buildhull: int = 0
    Etype: int = 0
    Btype: int = 0
    Bcount: int = 0
    Ttype: int = 0
    Tcount: int = 0
    zero: int = 0


@dataclass
class Target:
    """One 34-byte target record from RST section 2."""

    id: int = 0
    owner: int = 0
    speed: int = 0
    x: int = 0
    y: int = 0
    hull: int = 0
    heading: int = 0
    name: bytes = b""

    @property
    def name_text(self) -> str:
        return decode_text(self.name)


@dataclass
class VcrObject:
    """One vessel inside a VCR record."""

    name: bytes = b""
    dam: int = 0
    crew: int = 0
    id: int = 0
    owner: int = 0
    phown: int = 0
    pic: int = 0
    hull: int = 0
    beamt: int = 0
    beamc: int = 0
    pxp: int = 0
    fbays: int = 0
    torpt: int = 0
    fish: int = 0
    torpc: int = 0

    @property
    def name_text(self) -> str:
        return decode_text(self.name)


@dataclass
class Vcr:
    """One 100-byte combat record from RST section 8."""

    seed: int = 0
    sig: int = 0
    temp: int = 0
    ctyp: int = 0
    lmass: int = 0
    rmass: int = 0
    lship: VcrObject = field(default_factory=VcrObject)
    rship: VcrObject = field(default_factory=VcrObject)
    lshield: int = 0
    rshield: int = 0


@dataclass
class Message:
    """One inbox message from RST section 5.

    ``raw`` is the encoded text as stored in the RST (every byte is the
    plaintext byte plus 13).  ``text`` is the decoded body.
    """

    address: int = 0
    length: int = 0
    raw: bytes = b""
    text: str = ""


@dataclass
class ShipXY:
    """One 8-byte entry of RST section 6 (position and mass)."""

    x: int = 0
    y: int = 0
    owner: int = 0
    mass: int = 0


@dataclass
class RstFile:
    """A fully parsed ``playerN.rst``."""

    path: Path | None = None
    header: RstHeader = field(default_factory=RstHeader)
    general: GeneralData = field(default_factory=GeneralData)
    ships: list[Ship] = field(default_factory=list)
    planets: list[Planet] = field(default_factory=list)
    bases: list[Base] = field(default_factory=list)
    targets: list[Target] = field(default_factory=list)
    vcrs: list[Vcr] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)
    shipxy: list[ShipXY] = field(default_factory=list)
    # VER3.5 extra payloads (sections outside the eight standard pointers).
    kore: bytes | None = None
    leech: bytes | None = None


# ---------------------------------------------------------------------------
# TRN
# ---------------------------------------------------------------------------
@dataclass
class TrnHeader:
    """The 29-byte TRN header."""

    player: int = 0
    command_count: int = 0
    timestamp: bytes = b""
    unused: int = 0
    time_checksum: int = 0
    unused2: int = 0

    @property
    def date_text(self) -> str:
        return self.timestamp[:10].decode("ascii", errors="replace")

    @property
    def time_text(self) -> str:
        return self.timestamp[10:18].decode("ascii", errors="replace")


@dataclass
class TrnCommand:
    """One order in a TRN file.

    A command is ``code`` + ``target_id`` + ``payload``.  The payload is
    kept as raw bytes: the TRN format does not store a parameter type or
    count, so decoding it depends on the command code.  The helper
    constructors below build the common encodings and :attr:`params`
    decodes a payload made of little-endian words.
    """

    code: int
    target_id: int
    payload: bytes = b""

    @property
    def size(self) -> int:
        """Total on-disk size, including the four-byte command header."""
        return 4 + len(self.payload)

    @property
    def params(self) -> list[int]:
        """The payload decoded as little-endian unsigned words."""
        count = len(self.payload) // 2
        return [
            int.from_bytes(self.payload[i * 2 : i * 2 + 2], "little")
            for i in range(count)
        ]

    @property
    def long_param(self) -> int | None:
        if len(self.payload) < 4:
            return None
        return int.from_bytes(self.payload[:4], "little")

    # -- constructors ---------------------------------------------------
    @classmethod
    def chars(cls, code: int, target_id: int, values: bytes | str) -> "TrnCommand":
        raw = values.encode("cp1251") if isinstance(values, str) else bytes(values)
        return cls(code=code, target_id=target_id, payload=raw)

    @classmethod
    def words(cls, code: int, target_id: int, *values: int) -> "TrnCommand":
        payload = b"".join((v & 0xFFFF).to_bytes(2, "little") for v in values)
        return cls(code=code, target_id=target_id, payload=payload)

    @classmethod
    def long(cls, code: int, target_id: int, value: int) -> "TrnCommand":
        return cls(
            code=code,
            target_id=target_id,
            payload=(value & 0xFFFFFFFF).to_bytes(4, "little"),
        )

    @classmethod
    def message(cls, sender: int, receiver: int, text: str | bytes) -> "TrnCommand":
        """A ``$3C`` message order.

        The body is stored with every byte shifted by 13, exactly like RST
        messages.  ``target_id`` is the body length, as written by both VPA
        and Romulus.
        """
        raw = text.encode("cp1251") if isinstance(text, str) else bytes(text)
        encoded = bytes((byte + 13) & 0xFF for byte in raw)
        payload = (
            (sender & 0xFFFF).to_bytes(2, "little")
            + (receiver & 0xFFFF).to_bytes(2, "little")
            + encoded
        )
        return cls(code=0x3C, target_id=len(raw), payload=payload)

    @property
    def message_text(self) -> str | None:
        """Decode a ``$3C`` payload, or return ``None`` for other orders."""
        if self.code != 0x3C or len(self.payload) < 4:
            return None
        raw = bytes((byte - 13) & 0xFF for byte in self.payload[4:])
        return raw.decode("cp1251", errors="replace")


@dataclass
class TrnFooter:
    """The 256-byte TRN trailer."""

    checksum: int = 0
    signature: int = 0
    fizz: bytes = b""
    ids: bytes = b""


@dataclass
class TrnFile:
    """A parsed ``playerN.trn``."""

    path: Path | None = None
    header: TrnHeader = field(default_factory=TrnHeader)
    commands: list[TrnCommand] = field(default_factory=list)
    footer: TrnFooter = field(default_factory=TrnFooter)
    # Bytes between the last command and the footer.  VPA appends WinPlan
    # registration data here; a normal turn leaves it empty.
    extra: bytes = b""
