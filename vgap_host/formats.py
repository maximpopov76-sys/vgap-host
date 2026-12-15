"""Binary data formats used by VGA Planets host/turn files.

The original Delphi sources (``Vgap_cns.pas`` / ``Vgap_tps.pas``) used
non-packed records and relied on the Borland compiler's record layout.
All on-disk records in this game are little-endian and have no padding, so
we describe them with :mod:`struct` and verify every record size here.

Only the record layouts needed by the Linux host runner are implemented.
The module is intentionally dependency-free and can be used as a reference
when porting other units of the original project.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Universe constants (see Vgap_cns.pas)
# ---------------------------------------------------------------------------
MAX_PLANET_NUMBER = 500
MAX_SHIP_NUMBER = 500
MAX_MINES_NUMBER = 500
MAX_RACE_NUMBER = 11
MAX_HULL_NUMBER = 105
MAX_STORM_NUMBER = 50
MAX_UFO_NUMBER = 100
MAX_MAP_X_SIZE = 4000
MAX_MAP_Y_SIZE = 4000

LONG_RACE_NAME_LENGTH = 30
MIDDLE_RACE_NAME_LENGTH = 20
SHORT_RACE_NAME_LENGTH = 12

# Common file names (case-insensitive in DOS, case-sensitive on Linux).
FN_XYPLAN_DAT = "xyplan.dat"
FN_XYPLAN_HST = "xyplan.hst"
FN_BDATA_HST = "bdata.hst"
FN_BDATA_DAT = "bdata%d.dat"
FN_BDATA_DIS = "bdata%d.dis"
FN_PDATA_HST = "pdata.hst"
FN_PDATA_DAT = "pdata%d.dat"
FN_PDATA_DIS = "pdata%d.dis"
FN_SHIP_HST = "ship.hst"
FN_PSHIP_DAT = "ship%d.dat"
FN_PSHIP_DIS = "ship%d.dis"
FN_TARGET_DAT = "target%d.dat"
FN_MINES_HST = "mines.hst"
FN_RACE_NM = "race.nm"
FN_SHIPXY_DAT = "shipxy%d.dat"
FN_KORE_DAT = "kore%d.dat"
FN_MESS_DAT = "mdata%d.dat"
FN_GEN_HST = "gen.hst"
FN_GEN_DAT = "gen%d.dat"
FN_NEXTTURN_HST = "nextturn.hst"
FN_LASTTURN_HST = "lastturn.hst"
FN_HCONFIG_HST = "hconfig.hst"
FN_GRAY_HST = "grey.hst"
FN_SHIPXY_HST = "shipxy.hst"
FN_REFDATA_HST = "refdata.hst"
FN_UFO_HST = "ufo.hst"
FN_MINEST_HST = "mines.hst"
FN_INIT_TMP = "init.tmp"

# ---------------------------------------------------------------------------
# Record structures
# ---------------------------------------------------------------------------
# PLANTYPE: 85 bytes
PLANET_STRUCT = struct.Struct(
    "<"          # little endian
    "hh"         # pNum, Id
    "3s"         # friendly code
    "hhh"        # mines, factories, SDI
    "7i"         # eleN, eleT, eleD, eleM, eleC, eleS, money
    "4i"         # resN, resT, resD, resM
    "4h"         # easyN, easyT, easyD, easyM
    "5h"         # taxC, taxN, happinessC, happinessN, SPI
    "i"          # native population
    "hhh"        # species, climate, bStarbase
)

# BASETYPE: 156 bytes
BASE_STRUCT = struct.Struct(
    "<"
    "8h"         # ID, pNum, defense, damage, techE, techH, techW, techT
    "9h"         # storeE[1..9]
    "20h"        # storeH[1..20]
    "10h"        # storeW[1..10]
    "10h"        # storeT[1..10]
    "10h"        # storeTorps[1..10]
    "11h"        # storeF and build/work fields
)

# SHIPTYPE: 107 bytes
SHIP_STRUCT = struct.Struct(
    "<"
    "hh"         # ID, pNum
    "3s"         # friendly code
    "19h"        # warp, xWay, yWay, xShip, yShip, eng, hull, weapon,
                 # wbanks, bays, tube, torp, tbanks, mission, enemy, tow,
                 # damage, crew, col
    "20s"        # name
    "5h"         # eleN, eleT, eleD, eleM, eleS
    "6h"         # unN, unT, unD, unM, unCol, unS
    "h"          # unplanet
    "6h"         # transN, transT, transD, transM, transC, transS
    "hhh"        # transtarget, iTarget, cash
)

# MINESTYPE: 12 bytes
MINE_STRUCT = struct.Struct("<hhhih")

# XY_PLAN_DAT_RECORD: 6 bytes
XYPLAN_RECORD = struct.Struct("<hhh")

# SHIPXY entry: 8 bytes
SHIPXY_RECORD = struct.Struct("<hhh h")

# T_STORM_DATA: 16 bytes
STORM_STRUCT = struct.Struct("<6Hi")

# T_GEN_HST_DATA: 288 bytes (the layout used by PHost and the classic host)
GEN_HST_STRUCT = struct.Struct("<46s 11H 110s 110s")
# T_GREY_HST: 500 words + 50 storms + 11 PBP + 11 alliances
GREY_HST_SIZE = (500 * 2) + (MAX_STORM_NUMBER * STORM_STRUCT.size) + (11 * 2) + (11 * 2)

assert PLANET_STRUCT.size == 85, PLANET_STRUCT.size
assert BASE_STRUCT.size == 156, BASE_STRUCT.size
assert SHIP_STRUCT.size == 107, SHIP_STRUCT.size
assert MINE_STRUCT.size == 12, MINE_STRUCT.size
assert GEN_HST_STRUCT.size == 288, GEN_HST_STRUCT.size
assert GREY_HST_SIZE == 1844, GREY_HST_SIZE


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def pad_bytes(text: str | bytes, size: int) -> bytes:
    """Return exactly *size* bytes, padded with NULs or truncated."""
    raw = text.encode("cp1251", errors="replace") if isinstance(text, str) else text
    return raw[:size].ljust(size, b"\x00")


def decode_cstr(raw: bytes) -> str:
    """Decode a NUL/space padded DOS string."""
    raw = raw.split(b"\x00", 1)[0]
    return raw.decode("cp1251", errors="replace").strip()


def write_word(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<H", data, offset, value & 0xFFFF)


def read_word(data: bytes, offset: int = 0) -> int:
    return struct.unpack_from("<H", data, offset)[0]


# ---------------------------------------------------------------------------
# High-level records
# ---------------------------------------------------------------------------
@dataclass
class Planet:
    pNum: int = 0
    Id: int = 0
    fCode: bytes = b"000"
    mines: int = 0
    factories: int = 0
    SDI: int = 0
    eleN: int = 0
    eleT: int = 0
    eleD: int = 0
    eleM: int = 0
    eleC: int = 0
    eleS: int = 0
    money: int = 0
    resN: int = 0
    resT: int = 0
    resD: int = 0
    resM: int = 0
    easyN: int = 0
    easyT: int = 0
    easyD: int = 0
    easyM: int = 0
    taxC: int = 0
    taxN: int = 0
    happinessC: int = 80
    happinessN: int = 80
    SPI: int = 0
    native: int = 0
    species: int = 0
    climate: int = 0
    bStarbase: int = 0

    def pack(self) -> bytes:
        return PLANET_STRUCT.pack(
            self.pNum, self.Id, pad_bytes(self.fCode, 3),
            self.mines, self.factories, self.SDI,
            self.eleN, self.eleT, self.eleD, self.eleM,
            self.eleC, self.eleS, self.money,
            self.resN, self.resT, self.resD, self.resM,
            self.easyN, self.easyT, self.easyD, self.easyM,
            self.taxC, self.taxN, self.happinessC, self.happinessN, self.SPI,
            self.native, self.species, self.climate, self.bStarbase,
        )

    @classmethod
    def unpack(cls, raw: bytes) -> "Planet":
        vals = PLANET_STRUCT.unpack_from(raw)
        return cls(*vals)


@dataclass
class Base:
    ID: int = 0
    pNum: int = 0
    defense: int = 0
    damage: int = 0
    techE: int = 0
    techH: int = 0
    techW: int = 0
    techT: int = 0
    storeE: list[int] = field(default_factory=lambda: [0] * 9)
    storeH: list[int] = field(default_factory=lambda: [0] * 20)
    storeW: list[int] = field(default_factory=lambda: [0] * 10)
    storeT: list[int] = field(default_factory=lambda: [0] * 10)
    storeTorps: list[int] = field(default_factory=lambda: [0] * 10)
    storeF: int = 0
    workonshipID: int = 0
    workonshipAction: int = 0
    mission: int = 0
    makeshipH: int = 0
    makeshipE: int = 0
    makeshipW: int = 0
    makeshipWc: int = 0
    makeshipT: int = 0
    makeshipTc: int = 0
    makeshipFc: int = 0

    def pack(self) -> bytes:
        return BASE_STRUCT.pack(
            self.ID, self.pNum, self.defense, self.damage,
            self.techE, self.techH, self.techW, self.techT,
            *self.storeE, *self.storeH, *self.storeW,
            *self.storeT, *self.storeTorps,
            self.storeF, self.workonshipID, self.workonshipAction,
            self.mission, self.makeshipH, self.makeshipE, self.makeshipW,
            self.makeshipWc, self.makeshipT, self.makeshipTc, self.makeshipFc,
        )

    @classmethod
    def unpack(cls, raw: bytes) -> "Base":
        v = BASE_STRUCT.unpack_from(raw)
        i = 0
        obj = cls()
        obj.ID, obj.pNum, obj.defense, obj.damage, obj.techE, obj.techH, obj.techW, obj.techT = v[:8]
        i = 8
        obj.storeE = list(v[i:i + 9]); i += 9
        obj.storeH = list(v[i:i + 20]); i += 20
        obj.storeW = list(v[i:i + 10]); i += 10
        obj.storeT = list(v[i:i + 10]); i += 10
        obj.storeTorps = list(v[i:i + 10]); i += 10
        (obj.storeF, obj.workonshipID, obj.workonshipAction, obj.mission,
         obj.makeshipH, obj.makeshipE, obj.makeshipW, obj.makeshipWc,
         obj.makeshipT, obj.makeshipTc, obj.makeshipFc) = v[i:i + 11]
        return obj


@dataclass
class Ship:
    ID: int = 0
    pNum: int = 0
    fCode: bytes = b"000"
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
    torp: int = 0
    tbanks: int = 0
    mission: int = 0
    enemy: int = 0
    tow: int = 0
    damage: int = 0
    crew: int = 1
    col: int = 0
    nm: bytes = b""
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

    def pack(self) -> bytes:
        return SHIP_STRUCT.pack(
            self.ID, self.pNum, pad_bytes(self.fCode, 3),
            self.warp, self.xWay, self.yWay, self.xShip, self.yShip,
            self.eng, self.hull, self.weapon, self.wbanks, self.bays,
            self.tube, self.torp, self.tbanks, self.mission, self.enemy,
            self.tow, self.damage, self.crew, self.col,
            pad_bytes(self.nm, 20),
            self.eleN, self.eleT, self.eleD, self.eleM, self.eleS,
            self.unN, self.unT, self.unD, self.unM, self.unCol, self.unS,
            self.unplanet,
            self.transN, self.transT, self.transD, self.transM,
            self.transC, self.transS,
            self.transtarget, self.iTarget, self.cash,
        )

    @classmethod
    def unpack(cls, raw: bytes) -> "Ship":
        vals = SHIP_STRUCT.unpack_from(raw)
        obj = cls()
        (obj.ID, obj.pNum, obj.fCode, obj.warp, obj.xWay, obj.yWay,
         obj.xShip, obj.yShip, obj.eng, obj.hull, obj.weapon, obj.wbanks,
         obj.bays, obj.tube, obj.torp, obj.tbanks, obj.mission, obj.enemy,
         obj.tow, obj.damage, obj.crew, obj.col, obj.nm,
         obj.eleN, obj.eleT, obj.eleD, obj.eleM, obj.eleS,
         obj.unN, obj.unT, obj.unD, obj.unM, obj.unCol, obj.unS,
         obj.unplanet, obj.transN, obj.transT, obj.transD, obj.transM,
         obj.transC, obj.transS, obj.transtarget, obj.iTarget, obj.cash) = vals
        return obj


@dataclass
class Mine:
    X: int = 0
    Y: int = 0
    R: int = 0
    Z: int = 0
    W: int = 0

    def pack(self) -> bytes:
        return MINE_STRUCT.pack(self.X, self.Y, self.R, self.Z, self.W)

    @classmethod
    def unpack(cls, raw: bytes) -> "Mine":
        return cls(*MINE_STRUCT.unpack_from(raw))


# ---------------------------------------------------------------------------
# File-level codecs
# ---------------------------------------------------------------------------
def write_planet_file(path: Path, planets: list[Planet]) -> None:
    if len(planets) != MAX_PLANET_NUMBER:
        raise ValueError(f"expected {MAX_PLANET_NUMBER} planets, got {len(planets)}")
    data = bytearray(struct.pack("<H", MAX_PLANET_NUMBER))
    for p in planets:
        data += p.pack()
    path.write_bytes(data)


def read_planet_file(path: Path) -> list[Planet]:
    raw = path.read_bytes()
    count = read_word(raw, 0)
    if count != MAX_PLANET_NUMBER:
        raise ValueError(f"{path}: expected 500 planets, header says {count}")
    return [Planet.unpack(raw[2 + i * PLANET_STRUCT.size:]) for i in range(MAX_PLANET_NUMBER)]


def write_base_file(path: Path, bases: list[Base]) -> None:
    if len(bases) != MAX_PLANET_NUMBER:
        raise ValueError(f"expected {MAX_PLANET_NUMBER} bases, got {len(bases)}")
    data = bytearray(struct.pack("<H", MAX_PLANET_NUMBER))
    for b in bases:
        data += b.pack()
    data += struct.pack("<H", 0)  # turn number (classic host trailing word)
    path.write_bytes(data)


def read_base_file(path: Path) -> list[Base]:
    raw = path.read_bytes()
    count = read_word(raw, 0)
    if count != MAX_PLANET_NUMBER:
        raise ValueError(f"{path}: expected 500 bases, header says {count}")
    return [Base.unpack(raw[2 + i * BASE_STRUCT.size:]) for i in range(MAX_PLANET_NUMBER)]


def write_ship_file(path: Path, ships: list[Ship]) -> None:
    if len(ships) != MAX_SHIP_NUMBER:
        raise ValueError(f"expected {MAX_SHIP_NUMBER} ships, got {len(ships)}")
    data = bytearray(struct.pack("<H", MAX_SHIP_NUMBER))
    for s in ships:
        data += s.pack()
    path.write_bytes(data)


def read_ship_file(path: Path) -> list[Ship]:
    raw = path.read_bytes()
    count = read_word(raw, 0)
    if count not in (0, MAX_SHIP_NUMBER):
        raise ValueError(f"{path}: unexpected ship count {count}")
    return [Ship.unpack(raw[2 + i * SHIP_STRUCT.size:]) for i in range(MAX_SHIP_NUMBER)]


def write_mine_file(path: Path, mines: list[Mine]) -> None:
    if len(mines) != MAX_MINES_NUMBER:
        raise ValueError(f"expected {MAX_MINES_NUMBER} minefields, got {len(mines)}")
    path.write_bytes(b"".join(m.pack() for m in mines))


def write_shipxy_file(path: Path, ships: list[Ship], masses: list[int] | None = None) -> None:
    masses = masses or [1] * MAX_SHIP_NUMBER
    data = bytearray()
    for i in range(MAX_SHIP_NUMBER):
        s = ships[i]
        if s.pNum:
            data += SHIPXY_RECORD.pack(s.xShip, s.yShip, s.pNum, masses[i])
        else:
            data += SHIPXY_RECORD.pack(0, 0, 0, 0)
    path.write_bytes(data)


def write_gen_hst(path: Path, races_present: list[int] | None = None) -> None:
    races_present = races_present or [1] * MAX_RACE_NUMBER
    zeros = b"\x00" * 46
    present = list(races_present)
    selfgen = bytes(110)
    path.write_bytes(GEN_HST_STRUCT.pack(zeros, *present, selfgen, selfgen))


def write_grey_hst(path: Path) -> None:
    data = bytearray(GREY_HST_SIZE)
    path.write_bytes(data)


def write_turn_hst(path: Path, turn: int = 0, timestamp: bytes | None = None) -> None:
    ts = timestamp or b"\x00" * 18
    data = bytearray(ts[:18].ljust(18, b"\x00"))
    data += struct.pack("<H", turn & 0xFFFF)
    path.write_bytes(data)


def read_turn_number(path: Path) -> int:
    raw = path.read_bytes()
    if len(raw) < 20:
        return 0
    return read_word(raw, 18)


def read_xyplan(path: Path) -> list[tuple[int, int, int]]:
    raw = path.read_bytes()
    return [XYPLAN_RECORD.unpack_from(raw, i * 6) for i in range(MAX_PLANET_NUMBER)]


def write_xyplan_hst(path: Path, coords: list[tuple[int, int, int]]) -> None:
    if len(coords) != MAX_PLANET_NUMBER:
        raise ValueError(f"expected {MAX_PLANET_NUMBER} coordinates, got {len(coords)}")
    path.write_bytes(b"".join(XYPLAN_RECORD.pack(*c) for c in coords))


def read_planet_names(path: Path) -> list[str]:
    raw = path.read_bytes()
    names = []
    for i in range(MAX_PLANET_NUMBER):
        chunk = raw[i * MIDDLE_RACE_NAME_LENGTH:(i + 1) * MIDDLE_RACE_NAME_LENGTH]
        names.append(decode_cstr(chunk))
    return names


def read_race_names(path: Path) -> list[str]:
    raw = path.read_bytes()
    names = []
    for i in range(MAX_RACE_NUMBER):
        names.append(decode_cstr(raw[i * SHORT_RACE_NAME_LENGTH:(i + 1) * SHORT_RACE_NAME_LENGTH]))
    return names
