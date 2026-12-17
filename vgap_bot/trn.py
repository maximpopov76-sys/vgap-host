"""Reader and writer for VGA Planets turn files (``playerN.trn``).

Layout (all little-endian)::

    header    29 bytes  player, command count, turn stamp, time checksum
    offsets  4 * N      one 1-based file offset per command
    commands  variable  code, target id, payload
    [extra]   variable  data some clients append after the last command
    footer   256 bytes  checksum, signature, 204-byte fizz, 44-byte tail

The checksum is the byte sum of everything before the footer plus
``time_checksum * 3 + 13``.  The 204-byte fizz block is copied from
``fizz.bin`` at offset 136; the final 44 bytes are a per-turn token.
Hosts do *not* ignore it: PHost silently skips the whole ship-movement
phase when the tokens of the submitted TRNs differ (probed in a seed-201
sandbox: one Romulus TRN, whose token differs per player, froze every
ship of every race for 40 arena turns while cargo transfers and ship
builds still applied).  :func:`align_turn_tokens` rewrites the token of
every file to a common value before a host run that assembles TRNs from
several producers.

The command payload has no self-describing type or length, so this module
keeps it as raw bytes.  :class:`~vgap_bot.model.TrnCommand` offers helpers
for the common encodings and :func:`commands_from_rst` builds a no-op turn
that echoes the state found in an RST.
"""

from __future__ import annotations

import struct
from pathlib import Path

from .model import (
    RstFile,
    TrnCommand,
    TrnFile,
    TrnFooter,
    TrnHeader,
)

HEADER = struct.Struct("<HI10s8sHHB")
COMMAND = struct.Struct("<HH")
FOOTER_SIZE = 256
FIZZ_OFFSET = 136
FIZZ_SIZE = 204
IDS_SIZE = 44

#: Offsets in the TRN header (kept in one place for readers of the format).
OFFSET_PLAYER = 0
OFFSET_COMMAND_COUNT = 2
OFFSET_TIMESTAMP = 6
OFFSET_TIME_CHECKSUM = 26

assert HEADER.size == 29


class TrnError(ValueError):
    """The TRN file is truncated or its offset table is inconsistent."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _stamp(timestamp: bytes) -> bytes:
    return bytes(timestamp)[:18].ljust(18, b"\x00")


#: Payload lengths of the standard orders.  The TRN format itself does not
#: store a length, but knowing the shape lets the reader separate a trailing
#: registration blob from the last command.  Unknown codes stay attached.
_CHAR_COMMANDS = {0x01: 3, 0x15: 3}
_WORD_COMMANDS = {
    0x02: 1, 0x03: 2, 0x04: 1, 0x05: 1, 0x06: 1, 0x08: 7, 0x09: 7,
    0x0A: 1, 0x0B: 1, 0x0C: 1, 0x0D: 1, 0x0E: 1, 0x0F: 1, 0x10: 1,
    0x11: 1, 0x12: 1,
    0x16: 1, 0x17: 1, 0x18: 1, 0x20: 1, 0x21: 1, 0x22: 0,
    0x28: 1, 0x29: 1, 0x2A: 1, 0x2B: 1, 0x2C: 9, 0x2D: 20, 0x2E: 10,
    0x2F: 10, 0x30: 10, 0x31: 1, 0x32: 1, 0x33: 1, 0x34: 1, 0x35: 7,
    0x36: 1,
}
_LONG_COMMANDS = {0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F}


def _payload_length(code: int, target_id: int) -> int | None:
    """Expected payload size of a known order, or ``None`` if unknown."""
    if code == 0x3C:  # message: sender, receiver, body
        return 4 + target_id
    if code == 0x3D:  # password-related order written by VPA
        return 10
    if code in _CHAR_COMMANDS:
        return _CHAR_COMMANDS[code]
    if code in _WORD_COMMANDS:
        return 2 * _WORD_COMMANDS[code]
    if code in _LONG_COMMANDS:
        return 4
    return None


def _fizz_bytes(source: bytes | str | Path | None) -> bytes:
    """Return 204 fizz bytes from raw data or from a ``fizz.bin`` file."""
    if source is None:
        return b"\x00" * FIZZ_SIZE
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)[:FIZZ_SIZE].ljust(FIZZ_SIZE, b"\x00")
    raw = Path(source).read_bytes()
    if len(raw) < FIZZ_OFFSET + FIZZ_SIZE:
        raise TrnError(
            f"fizz.bin слишком короткий: {len(raw)} байт, нужно "
            f"{FIZZ_OFFSET + FIZZ_SIZE}"
        )
    return raw[FIZZ_OFFSET:FIZZ_OFFSET + FIZZ_SIZE]


def find_fizz(directory: str | Path) -> Path | None:
    """Look for ``FIZZ.BIN`` in *directory* (case-insensitively)."""
    directory = Path(directory)
    if not directory.is_dir():
        return None
    for entry in directory.iterdir():
        if entry.is_file() and entry.name.lower() == "fizz.bin":
            return entry
    return None


def _peer_ids(directory: Path, timestamp: bytes, player: int) -> bytes | None:
    """Copy the 44-byte turn token from another player's TRN, as VPA does."""
    if not directory.is_dir():
        return None
    wanted = _stamp(timestamp)
    for entry in sorted(directory.iterdir()):
        if not entry.is_file() or entry.suffix.lower() != ".trn":
            continue
        if entry.name.lower() == f"player{player}.trn":
            continue
        try:
            raw = entry.read_bytes()
        except OSError:
            continue
        if len(raw) < HEADER.size + FOOTER_SIZE:
            continue
        if raw[OFFSET_TIMESTAMP:OFFSET_TIMESTAMP + 18] != wanted:
            continue
        return raw[-IDS_SIZE:]
    return None


def _ids_bytes(
    ids: bytes | None,
    trn: TrnFile,
    directory: Path,
    *,
    share_ids: bool,
) -> bytes:
    if ids is not None:
        return bytes(ids)[:IDS_SIZE].ljust(IDS_SIZE, b"\x00")
    if len(trn.footer.ids) == IDS_SIZE:
        return trn.footer.ids
    if share_ids:
        peer = _peer_ids(directory, trn.header.timestamp, trn.header.player)
        if peer is not None:
            return peer
    return b"\x00" * IDS_SIZE


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------
def encode_body(trn: TrnFile) -> bytes:
    """Serialize header, offset table, commands and trailing data."""
    commands = trn.commands
    stamp = _stamp(trn.header.timestamp)
    header = HEADER.pack(
        trn.header.player & 0xFFFF,
        len(commands),
        stamp[:10],
        stamp[10:18],
        trn.header.unused & 0xFFFF,
        trn.header.time_checksum & 0xFFFF,
        trn.header.unused2 & 0xFF,
    )
    offset = len(header) + 4 * len(commands) + 1  # offsets are 1-based
    offsets = bytearray()
    for command in commands:
        offsets += struct.pack("<I", offset)
        offset += command.size
    payload = b"".join(
        COMMAND.pack(command.code & 0xFFFF, command.target_id & 0xFFFF)
        + command.payload
        for command in commands
    )
    return header + bytes(offsets) + payload + trn.extra


def compute_checksum(trn: TrnFile) -> int:
    """The footer checksum a host expects for this turn."""
    return (
        trn.header.time_checksum * 3 + 13 + sum(encode_body(trn))
    ) & 0xFFFFFFFF


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def parse_trn_bytes(raw: bytes, path: Path | None = None) -> TrnFile:
    """Parse an in-memory TRN image."""
    if len(raw) < HEADER.size + FOOTER_SIZE:
        raise TrnError(
            f"TRN слишком короткий: {len(raw)} байт, минимум "
            f"{HEADER.size + FOOTER_SIZE}"
        )
    (
        player,
        command_count,
        date_raw,
        time_raw,
        unused,
        time_checksum,
        unused2,
    ) = HEADER.unpack_from(raw, 0)
    header = TrnHeader(
        player=player,
        command_count=command_count,
        timestamp=date_raw + time_raw,
        unused=unused,
        time_checksum=time_checksum,
        unused2=unused2,
    )

    footer_start = len(raw) - FOOTER_SIZE
    table_end = HEADER.size + command_count * 4
    if table_end > footer_start:
        raise TrnError(
            f"таблица смещений ({command_count} команд) не помещается в файл"
        )
    offsets = [
        struct.unpack_from("<I", raw, HEADER.size + index * 4)[0]
        for index in range(command_count)
    ]

    commands: list[TrnCommand] = []
    for index, offset in enumerate(offsets):
        start = offset - 1
        end = offsets[index + 1] - 1 if index + 1 < len(offsets) else footer_start
        if start < table_end or start + 4 > end or end > footer_start:
            raise TrnError(
                f"команда {index + 1}: неверное смещение {offset} "
                f"(следующая граница {end + 1})"
            )
        code, target_id = COMMAND.unpack_from(raw, start)
        commands.append(
            TrnCommand(code=code, target_id=target_id, payload=raw[start + 4:end])
        )

    # VPA appends registration data after the last command.  The format does
    # not store command lengths, but for a known order code the expected
    # payload size separates the two unambiguously.
    extra = b""
    if commands:
        expected = _payload_length(commands[-1].code, commands[-1].target_id)
        if expected is not None and len(commands[-1].payload) > expected:
            extra = commands[-1].payload[expected:]
            commands[-1].payload = commands[-1].payload[:expected]

    checksum, signature = struct.unpack_from("<II", raw, footer_start)
    fizz = raw[footer_start + 8:footer_start + 8 + FIZZ_SIZE]
    ids = raw[footer_start + 8 + FIZZ_SIZE:footer_start + FOOTER_SIZE]
    footer = TrnFooter(
        checksum=checksum, signature=signature, fizz=fizz, ids=ids
    )
    return TrnFile(
        path=path, header=header, commands=commands, footer=footer, extra=extra
    )


def read_trn(path: str | Path) -> TrnFile:
    """Read ``playerN.trn`` from *path*."""
    path = Path(path)
    return parse_trn_bytes(path.read_bytes(), path)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------
def write_trn(
    path: str | Path,
    trn: TrnFile,
    *,
    fizz: bytes | str | Path | None = None,
    fizz_path: str | Path | None = None,
    ids: bytes | None = None,
    signature: int | None = None,
    share_ids: bool = True,
) -> TrnFile:
    """Write *trn* and update its header/footer with the stored values.

    *fizz* may be raw bytes or a path; *fizz_path* names a ``fizz.bin``.
    When neither is given the footer already read from a file is reused,
    then ``fizz.bin`` next to the target, then a block of zeroes.  The
    function returns the same object with ``footer`` filled in.
    """
    path = Path(path)
    body = encode_body(trn)
    checksum = (
        trn.header.time_checksum * 3 + 13 + sum(body)
    ) & 0xFFFFFFFF

    if fizz is not None:
        fizz_data = _fizz_bytes(fizz)
    elif fizz_path is not None:
        fizz_data = _fizz_bytes(fizz_path)
    elif len(trn.footer.fizz) == FIZZ_SIZE:
        fizz_data = trn.footer.fizz
    else:
        local = find_fizz(path.parent)
        fizz_data = _fizz_bytes(local) if local is not None else b"\x00" * FIZZ_SIZE

    if signature is not None:
        sig = signature & 0xFFFFFFFF
    elif trn.path is not None:
        # Re-writing a file: keep its signature byte for byte.
        sig = trn.footer.signature
    else:
        # VPA happens to store the body length here; hosts do not check it.
        sig = len(body)

    ids_data = _ids_bytes(ids, trn, path.parent, share_ids=share_ids)

    footer = TrnFooter(
        checksum=checksum, signature=sig, fizz=fizz_data, ids=ids_data
    )
    raw = (
        body
        + struct.pack("<II", checksum, sig)
        + fizz_data
        + ids_data
    )
    path.write_bytes(raw)
    trn.path = path
    trn.header.command_count = len(trn.commands)
    trn.footer = footer
    return trn


# ---------------------------------------------------------------------------
# Building a turn from an RST
# ---------------------------------------------------------------------------
def commands_from_rst(rst: RstFile) -> list[TrnCommand]:
    """Build a no-op turn that echoes the state in *rst*.

    Only objects owned by the RST's player are touched: the RST also lists
    planets and bases the player has merely scanned, and a host rejects
    orders for those.  The commands set every value back to what the RST
    already reports, so applying them changes nothing.
    """
    player = rst.general.player
    commands: list[TrnCommand] = []

    for ship in rst.ships:
        if ship.pNum != player:
            continue
        sid = ship.ID
        if ship.fcode and ship.fcode != b"\x00\x00\x00":
            commands.append(TrnCommand.chars(0x01, sid, ship.fcode))
        commands.append(TrnCommand.words(0x02, sid, ship.warp))
        commands.append(TrnCommand.words(0x03, sid, ship.xWay, ship.yWay))
        commands.append(TrnCommand.words(0x04, sid, ship.mission))
        commands.append(TrnCommand.words(0x05, sid, ship.enemy))
        commands.append(TrnCommand.words(0x06, sid, ship.tow))
        unload_planet = [
            ship.unN, ship.unT, ship.unD, ship.unM, ship.unCol,
            ship.unS, ship.unplanet,
        ]
        if any(unload_planet):
            commands.append(TrnCommand.words(0x08, sid, *unload_planet))
        unload_ship = [
            ship.transN, ship.transT, ship.transD, ship.transM,
            ship.transC, ship.transS, ship.transtarget,
        ]
        if any(unload_ship):
            commands.append(TrnCommand.words(0x09, sid, *unload_ship))
        commands.append(TrnCommand.words(0x0A, sid, ship.iTarget))
        commands.append(TrnCommand.words(0x0B, sid, ship.eleN))  # fuel
        commands.append(TrnCommand.words(0x0C, sid, ship.eleT))
        commands.append(TrnCommand.words(0x0D, sid, ship.eleD))
        commands.append(TrnCommand.words(0x0E, sid, ship.eleM))
        commands.append(TrnCommand.words(0x0F, sid, ship.eleS))
        commands.append(TrnCommand.words(0x10, sid, ship.col))
        commands.append(TrnCommand.words(0x11, sid, ship.fish))
        commands.append(TrnCommand.words(0x12, sid, ship.cash))

    for planet in rst.planets:
        if planet.pNum != player:
            continue
        pid = planet.Id
        if planet.fcode and planet.fcode != b"\x00\x00\x00":
            commands.append(TrnCommand.chars(0x15, pid, planet.fcode))
        commands.append(TrnCommand.words(0x16, pid, planet.mines))
        commands.append(TrnCommand.words(0x17, pid, planet.factories))
        commands.append(TrnCommand.words(0x18, pid, planet.defposts))
        commands.append(TrnCommand.long(0x19, pid, planet.Nmined))
        commands.append(TrnCommand.long(0x1A, pid, planet.Tmined))
        commands.append(TrnCommand.long(0x1B, pid, planet.Dmined))
        commands.append(TrnCommand.long(0x1C, pid, planet.Mmined))
        commands.append(TrnCommand.long(0x1D, pid, planet.colonists))
        commands.append(TrnCommand.long(0x1E, pid, planet.supplies))
        commands.append(TrnCommand.long(0x1F, pid, planet.credits))
        commands.append(TrnCommand.words(0x20, pid, planet.Ctax))
        commands.append(TrnCommand.words(0x21, pid, planet.Ntax))
        if planet.buildbase > 0:
            commands.append(TrnCommand(code=0x22, target_id=pid))

    for base in rst.bases:
        if base.pNum != player:
            continue
        bid = base.baseID
        commands.append(TrnCommand.words(0x28, bid, base.defense))
        commands.append(TrnCommand.words(0x29, bid, base.Etech))
        commands.append(TrnCommand.words(0x2A, bid, base.Htech))
        commands.append(TrnCommand.words(0x2B, bid, base.Wtech))
        commands.append(TrnCommand.words(0x2C, bid, *base.Estore))
        commands.append(TrnCommand.words(0x2D, bid, *base.Hstore))
        commands.append(TrnCommand.words(0x2E, bid, *base.Bstore))
        commands.append(TrnCommand.words(0x2F, bid, *base.Tstore))
        commands.append(TrnCommand.words(0x30, bid, *base.torps))
        # 0x31 is the number of fighters to BUILD this turn, not the
        # current count: sending base.fighters makes PHost build that many
        # every turn and fighters accumulate (1 -> 60).  Default to 0.
        commands.append(TrnCommand.words(0x31, bid, 0))
        commands.append(TrnCommand.words(0x32, bid, base.opID))
        commands.append(TrnCommand.words(0x33, bid, base.op))
        commands.append(TrnCommand.words(0x34, bid, base.mission))
        commands.append(
            TrnCommand.words(
                0x35, bid, base.buildhull, base.Etype, base.Btype,
                base.Bcount, base.Ttype, base.Tcount, 0,
            )
        )
        commands.append(TrnCommand.words(0x36, bid, base.Ttech))

    return commands


def trn_from_rst(rst: RstFile, *, include_commands: bool = True) -> TrnFile:
    """Create a TRN for the RST's player, optionally with no-op orders."""
    header = TrnHeader(
        player=rst.general.player,
        command_count=0,
        timestamp=rst.general.timestamp,
        time_checksum=rst.general.time_checksum,
    )
    commands = commands_from_rst(rst) if include_commands else []
    return TrnFile(header=header, commands=commands, footer=TrnFooter())


def align_turn_tokens(
    paths,
    *,
    token: bytes | None = None,
) -> int:
    """Give every TRN in *paths* the same 44-byte footer token.

    PHost requires the footer tokens of all TRNs submitted for one turn
    to be identical: with a token mismatch it still processes cargo,
    builds and planets, but no ship of any race moves -- and the host
    log carries no warning for it.  A single client normally achieves
    this by copying the token from another player's TRN of the turn
    (:func:`_peer_ids`); a harness that assembles TRNs from different
    producers (the arena seat: this bot writes a zero token, Romulus
    writes its own per-player token) must align them explicitly.

    The token defaults to the first file's token.  Files already
    carrying it are left untouched.  Returns how many files were
    rewritten.  Rewriting goes through :func:`write_trn`, which keeps
    the signature and fizz block of each file and recomputes the same
    body checksum (the token lives in the footer, outside the summed
    body), so commands, header and registration data are preserved.
    """
    paths = [Path(path) for path in paths]
    if len(paths) < 2:
        return 0
    trns = [read_trn(path) for path in paths]
    if token is None:
        token = bytes(trns[0].footer.ids)[:IDS_SIZE].ljust(IDS_SIZE, b"\x00")
    else:
        token = bytes(token)[:IDS_SIZE].ljust(IDS_SIZE, b"\x00")
    rewritten = 0
    for path, trn in zip(paths, trns):
        if bytes(trn.footer.ids)[:IDS_SIZE] == token:
            continue
        write_trn(path, trn, ids=token, share_ids=False)
        rewritten += 1
    return rewritten


__all__ = [
    "COMMAND",
    "FOOTER_SIZE",
    "align_turn_tokens",
    "HEADER",
    "TrnError",
    "commands_from_rst",
    "compute_checksum",
    "encode_body",
    "find_fizz",
    "parse_trn_bytes",
    "read_trn",
    "trn_from_rst",
    "write_trn",
]
