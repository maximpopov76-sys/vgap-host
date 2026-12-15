"""Parser for VGA Planets result files (``playerN.rst``).

The RST is a small archive of eight sections.  The first 32 bytes are the
section pointers (1-based, as in the original DOS/Basic code); everything
else follows at the pointed offsets.  Modern clients also store a
``VER3.5`` signature and two extra pointers after the eight standard ones,
which is why the header can be 32 or 96 bytes long.  The parser only trusts
the extended fields when the signature really looks like a version string.

All reads are bounds-checked; a malformed file raises :class:`RstError`
instead of returning half-parsed data.
"""

from __future__ import annotations

import struct
from pathlib import Path

from .model import (
    BASE_SIZE,
    GENERAL_DATA_SIZE,
    MESSAGE_HEADER_SIZE,
    PLANET_SIZE,
    RST_EXTENDED_HEADER_SIZE,
    RST_HEADER_SIZE,
    RST_POINTER_COUNT,
    SHIP_SIZE,
    SHIPXY_SIZE,
    TARGET_SIZE,
    VCR_OBJECT_SIZE,
    VCR_SIZE,
    Base,
    GeneralData,
    Message,
    Planet,
    RstFile,
    RstHeader,
    Ship,
    ShipXY,
    Target,
    Vcr,
    VcrObject,
)

# ---------------------------------------------------------------------------
# Binary layouts
# ---------------------------------------------------------------------------
_RST_POINTERS = struct.Struct("<8I")
_RST_EXTENDED = struct.Struct("<6s2sIII11I")
_GENERAL = struct.Struct("<18s44HH20s3iHH")
_SHIP = struct.Struct(
    "<"
    "hh"     # ID, pNum
    "3s"     # friendly code
    "19h"    # warp, xWay, yWay, xShip, yShip, eng, hull, weapon,
             # wbanks, bays, tube, fish, tbanks, mission, enemy, tow,
             # damage, crew, col
    "20s"    # name
    "5h"     # eleN, eleT, eleD, eleM, eleS
    "6h"     # unN, unT, unD, unM, unCol, unS
    "h"      # unplanet
    "6h"     # transN, transT, transD, transM, transC, transS
    "hhh"    # transtarget, iTarget, cash
)
_PLANET = struct.Struct(
    "<"
    "hh"     # pNum, Id
    "3s"     # friendly code
    "hhh"    # mines, factories, defence posts
    "7i"     # eleN, eleT, eleD, eleM, eleC, eleS, money
    "4i"     # resN, resT, resD, resM
    "4h"     # easyN, easyT, easyD, easyM
    "5h"     # taxC, taxN, happinessC, happinessN, SPI
    "i"      # native population
    "hhh"    # species, climate, build starbase
)
_BASE = struct.Struct(
    "<"
    "8h"     # baseID, pNum, defense, damage, Etech, Htech, Wtech, Ttech
    "9h"     # Estore
    "20h"    # Hstore
    "10h"    # Bstore
    "10h"    # Tstore
    "10h"    # torps
    "11h"    # fighters, opID, op, mission, buildhull, Etype, Btype,
             # Bcount, Ttype, Tcount, zero
)
_TARGET = struct.Struct("<hhhhhhh20s")
_VCR_OBJECT = struct.Struct("<20sHHHBBBBHBBHHHH")
_VCR = struct.Struct("<6H")  # seed, sig, temp, ctyp, lmass, rmass
_VCR_TAIL = struct.Struct("<2H")  # left and right shields
_MESSAGE_HEADER = struct.Struct("<IH")
_SHIPXY = struct.Struct("<hhHH")

#: Sizes are part of the public format contract; fail loudly if a layout
#: above is edited incorrectly.
assert _SHIP.size == SHIP_SIZE
assert _PLANET.size == PLANET_SIZE
assert _BASE.size == BASE_SIZE
assert _TARGET.size == TARGET_SIZE
assert _VCR_OBJECT.size == VCR_OBJECT_SIZE
assert _VCR.size + 2 * _VCR_OBJECT.size + _VCR_TAIL.size == VCR_SIZE
assert _GENERAL.size == GENERAL_DATA_SIZE
assert _MESSAGE_HEADER.size == MESSAGE_HEADER_SIZE
assert _SHIPXY.size == SHIPXY_SIZE


class RstError(ValueError):
    """The RST file is too short or one of its sections is out of bounds."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _u16(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<H", raw, offset)[0]


def _check(raw: bytes, offset: int, length: int, what: str) -> None:
    if offset < 0 or length < 0 or offset + length > len(raw):
        raise RstError(
            f"{what}: запись {offset}+{length} выходит за размер файла {len(raw)}"
        )


def _section_offset(header: RstHeader, section: int, size: int) -> int | None:
    offset = header.offset(section)
    if offset < 0 or offset >= size:
        return None
    return offset


def _decode_message(raw: bytes) -> str:
    plain = bytes((byte - 13) & 0xFF for byte in raw)
    return plain.decode("cp1251", errors="replace")


def _parse_header(raw: bytes) -> RstHeader:
    if len(raw) < RST_HEADER_SIZE:
        raise RstError(f"RST слишком короткий: {len(raw)} байт")
    header = RstHeader(sections=list(_RST_POINTERS.unpack_from(raw, 0)))
    if len(raw) < RST_EXTENDED_HEADER_SIZE:
        return header

    sig_raw, ver_raw, kore, leech, xufo, *extra = _RST_EXTENDED.unpack_from(
        raw, RST_HEADER_SIZE
    )
    # Only the extended header of a real VER3.5 RST starts with "VERx.y".
    if not sig_raw.startswith(b"VER") or not all(32 <= b < 127 for b in sig_raw):
        return header
    header.signature = sig_raw.decode("ascii", errors="replace").strip()
    header.version = ver_raw.decode("ascii", errors="replace").strip()
    header.kore_data = kore
    header.leech_data = leech
    header.xufo_data = xufo
    header.extra = list(extra)
    return header


# ---------------------------------------------------------------------------
# Section parsers
# ---------------------------------------------------------------------------
def _parse_ships(raw: bytes, offset: int) -> list[Ship]:
    _check(raw, offset, 2, "секция кораблей")
    count = _u16(raw, offset)
    _check(raw, offset + 2, count * SHIP_SIZE, "секция кораблей")
    return [
        Ship(*_SHIP.unpack_from(raw, offset + 2 + index * SHIP_SIZE))
        for index in range(count)
    ]


def _parse_targets(raw: bytes, offset: int) -> list[Target]:
    _check(raw, offset, 2, "секция целей")
    count = _u16(raw, offset)
    _check(raw, offset + 2, count * TARGET_SIZE, "секция целей")
    return [
        Target(*_TARGET.unpack_from(raw, offset + 2 + index * TARGET_SIZE))
        for index in range(count)
    ]


def _parse_planets(raw: bytes, offset: int) -> list[Planet]:
    _check(raw, offset, 2, "секция планет")
    count = _u16(raw, offset)
    _check(raw, offset + 2, count * PLANET_SIZE, "секция планет")
    return [
        Planet(*_PLANET.unpack_from(raw, offset + 2 + index * PLANET_SIZE))
        for index in range(count)
    ]


def _parse_bases(raw: bytes, offset: int) -> list[Base]:
    _check(raw, offset, 2, "секция баз")
    count = _u16(raw, offset)
    _check(raw, offset + 2, count * BASE_SIZE, "секция баз")
    result: list[Base] = []
    for index in range(count):
        values = _BASE.unpack_from(raw, offset + 2 + index * BASE_SIZE)
        base = Base()
        (
            base.baseID, base.pNum, base.defense, base.damage,
            base.Etech, base.Htech, base.Wtech, base.Ttech,
        ) = values[:8]
        pos = 8
        base.Estore = list(values[pos:pos + 9]); pos += 9
        base.Hstore = list(values[pos:pos + 20]); pos += 20
        base.Bstore = list(values[pos:pos + 10]); pos += 10
        base.Tstore = list(values[pos:pos + 10]); pos += 10
        base.torps = list(values[pos:pos + 10]); pos += 10
        (
            base.fighters, base.opID, base.op, base.mission, base.buildhull,
            base.Etype, base.Btype, base.Bcount, base.Ttype, base.Tcount,
            base.zero,
        ) = values[pos:pos + 11]
        result.append(base)
    return result


def _parse_messages(raw: bytes, offset: int) -> list[Message]:
    _check(raw, offset, 2, "секция сообщений")
    count = _u16(raw, offset)
    _check(raw, offset + 2, count * MESSAGE_HEADER_SIZE, "секция сообщений")
    messages: list[Message] = []
    for index in range(count):
        address, length = _MESSAGE_HEADER.unpack_from(
            raw, offset + 2 + index * MESSAGE_HEADER_SIZE
        )
        start = address - 1
        _check(raw, start, length, f"сообщение {index + 1}")
        body = raw[start:start + length]
        messages.append(
            Message(address=address, length=length, raw=body, text=_decode_message(body))
        )
    return messages


def _parse_shipxy(raw: bytes, offset: int, general_offset: int) -> list[ShipXY]:
    # VPA writes either 500 or 999 entries; the size of the gap before the
    # general section tells which one.  Never read past the file anyway.
    available = len(raw) - offset
    if general_offset > offset:
        available = min(available, general_offset - offset)
    count = 999 if available >= 999 * SHIPXY_SIZE else 500
    count = min(count, available // SHIPXY_SIZE)
    return [
        ShipXY(*_SHIPXY.unpack_from(raw, offset + index * SHIPXY_SIZE))
        for index in range(count)
    ]


def _parse_general(raw: bytes, offset: int) -> GeneralData:
    _check(raw, offset, GENERAL_DATA_SIZE, "секция общих данных")
    (
        timestamp, *rest
    ) = _GENERAL.unpack_from(raw, offset)
    scores = list(rest[:44])
    player = rest[44]
    password = rest[45]
    checksums = list(rest[46:49])
    turn = rest[49]
    time_checksum = rest[50]
    return GeneralData(
        timestamp=timestamp,
        scores=scores,
        player=player,
        password=password,
        checksums=checksums,
        turn=turn,
        time_checksum=time_checksum,
    )


def _parse_vcrs(raw: bytes, offset: int) -> list[Vcr]:
    _check(raw, offset, 2, "секция VCR")
    count = _u16(raw, offset)
    _check(raw, offset + 2, count * VCR_SIZE, "секция VCR")
    result: list[Vcr] = []
    for index in range(count):
        pos = offset + 2 + index * VCR_SIZE
        seed, sig, temp, ctyp, lmass, rmass = _VCR.unpack_from(raw, pos)
        pos += _VCR.size
        lship = VcrObject(*_VCR_OBJECT.unpack_from(raw, pos))
        pos += VCR_OBJECT_SIZE
        rship = VcrObject(*_VCR_OBJECT.unpack_from(raw, pos))
        pos += VCR_OBJECT_SIZE
        lshield, rshield = _VCR_TAIL.unpack_from(raw, pos)
        result.append(
            Vcr(
                seed=seed, sig=sig, temp=temp, ctyp=ctyp,
                lmass=lmass, rmass=rmass, lship=lship, rship=rship,
                lshield=lshield, rshield=rshield,
            )
        )
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def parse_rst_bytes(raw: bytes, path: Path | None = None) -> RstFile:
    """Parse an in-memory RST image."""
    header = _parse_header(raw)
    size = len(raw)

    general_offset = _section_offset(header, 7, size)
    if general_offset is None:
        raise RstError("RST не содержит секции общих данных (7)")
    general = _parse_general(raw, general_offset)

    def section(number: int) -> int | None:
        return _section_offset(header, number, size)

    offset = section(1)
    ships = _parse_ships(raw, offset) if offset is not None else []
    offset = section(2)
    targets = _parse_targets(raw, offset) if offset is not None else []
    offset = section(3)
    planets = _parse_planets(raw, offset) if offset is not None else []
    offset = section(4)
    bases = _parse_bases(raw, offset) if offset is not None else []
    offset = section(5)
    messages = _parse_messages(raw, offset) if offset is not None else []
    offset = section(6)
    shipxy = (
        _parse_shipxy(raw, offset, general_offset) if offset is not None else []
    )
    offset = section(8)
    vcrs = _parse_vcrs(raw, offset) if offset is not None else []

    kore: bytes | None = None
    leech: bytes | None = None
    if header.signature:
        kore_offset = header.kore_data - 1
        leech_offset = header.leech_data - 1 if header.leech_data else -1
        if 0 <= kore_offset < size:
            end = leech_offset if 0 <= leech_offset < size else size
            if end > kore_offset:
                kore = raw[kore_offset:end]
        if 0 <= leech_offset < size:
            _check(raw, leech_offset, 4, "секция leech")
            length = struct.unpack_from("<I", raw, leech_offset)[0]
            _check(raw, leech_offset + 4, length, "секция leech")
            leech = raw[leech_offset + 4:leech_offset + 4 + length]

    return RstFile(
        path=path,
        header=header,
        general=general,
        ships=ships,
        planets=planets,
        bases=bases,
        targets=targets,
        vcrs=vcrs,
        messages=messages,
        shipxy=shipxy,
        kore=kore,
        leech=leech,
    )


def parse_rst(path: str | Path) -> RstFile:
    """Parse ``playerN.rst`` from *path*."""
    path = Path(path)
    return parse_rst_bytes(path.read_bytes(), path)


# Keep the section count importable for tests that build fake headers.
__all__ = [
    "RST_POINTER_COUNT",
    "RstError",
    "parse_rst",
    "parse_rst_bytes",
]
