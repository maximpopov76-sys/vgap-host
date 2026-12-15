"""I/O tests for the bot core: RST parsing and TRN writing/reading.

Every real ``player*.rst`` in ``games/G1`` and ``games/G2`` is parsed and
must satisfy its structural invariants.  A no-op TRN is then generated for
each RST, written to a temporary directory and read back unchanged.
Nothing under ``games/`` or ``clients/`` is modified.
"""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from vgap_bot import (
    TrnCommand,
    TrnFile,
    parse_rst,
    parse_rst_bytes,
    read_trn,
    trn_from_rst,
    write_trn,
)
from vgap_bot.model import (
    BASE_SIZE,
    GENERAL_DATA_SIZE,
    MESSAGE_HEADER_SIZE,
    PLANET_SIZE,
    SHIPXY_SIZE,
    SHIP_SIZE,
    TARGET_SIZE,
    VCR_OBJECT_SIZE,
    VCR_SIZE,
)
from vgap_bot.rst import RstError
from vgap_bot.trn import (
    FOOTER_SIZE,
    HEADER,
    align_turn_tokens,
    compute_checksum,
    find_fizz,
    parse_trn_bytes,
)
from vgap_host import formats as F

ROOT = Path(__file__).resolve().parents[1]
GAMES = ROOT / "games"
RST_FILES = sorted(GAMES.glob("G*/*.rst"))
CLIENT_DIR = ROOT / "clients" / "PL1_G1"
REAL_TRN = CLIENT_DIR / "PLAYER1.TRN"
FIZZ = CLIENT_DIR / "FIZZ.BIN"


def synthetic_rst(
    *,
    player: int = 1,
    turn: int = 7,
    extended: bool = False,
    kore: bytes = b"",
) -> bytes:
    """A minimal, self-contained RST image with known section contents.

    Sections hold one ship, two planets, one base and the general data.
    The extended (VER3.5) header is optional; when used, *kore* is appended
    and pointed at by the extra header field.
    """
    sections = {
        1: struct.pack("<H", 1) + F.Ship(ID=42, pNum=player, hull=1).pack(),
        2: struct.pack("<H", 0),
        3: struct.pack("<H", 2)
        + F.Planet(pNum=player, Id=10).pack()
        + F.Planet(pNum=0, Id=11).pack(),
        4: struct.pack("<H", 1) + F.Base(ID=10, pNum=player).pack(),
        5: struct.pack("<H", 0),
        6: struct.pack("<H", 0),
        7: struct.pack(
            "<18s44HH20s3iHH",
            b"12-01-202612:00:00",
            *([0] * 44),
            player,
            b" " * 20,
            0,
            0,
            0,
            turn,
            0,
        ),
        8: struct.pack("<H", 0),
    }
    cursor = 96 if extended else 32
    offsets = {}
    for section in range(1, 9):
        offsets[section] = cursor + 1
        cursor += len(sections[section])
    header = struct.pack("<8I", *(offsets[s] for s in range(1, 9)))
    if extended:
        header += struct.pack(
            "<6s2sIII11I",
            b"VER3.5",
            b"1.0",
            cursor + 1,
            0,
            0,
            *([0] * 11),
        )
    raw = header + b"".join(sections[s] for s in range(1, 9))
    return raw + (kore if extended else b"")


class RecordSizeTests(unittest.TestCase):
    def test_record_sizes(self):
        self.assertEqual(SHIP_SIZE, 107)
        self.assertEqual(PLANET_SIZE, 85)
        self.assertEqual(BASE_SIZE, 156)
        self.assertEqual(TARGET_SIZE, 34)
        self.assertEqual(VCR_OBJECT_SIZE, 42)
        self.assertEqual(VCR_SIZE, 100)
        self.assertEqual(MESSAGE_HEADER_SIZE, 6)
        self.assertEqual(SHIPXY_SIZE, 8)
        self.assertEqual(GENERAL_DATA_SIZE, 144)
        self.assertEqual(HEADER.size, 29)
        self.assertEqual(FOOTER_SIZE, 256)


class RstParsingTests(unittest.TestCase):
    def test_real_rst_files_exist(self):
        self.assertGreater(len(RST_FILES), 0, f"no RST files under {GAMES}")

    def test_every_real_rst_parses(self):
        """All sections of every real RST stay inside the file."""
        for path in RST_FILES:
            with self.subTest(rst=path.name, game=path.parent.name):
                size = path.stat().st_size
                rst = parse_rst(path)
                self.assertEqual(len(rst.header.sections), 8)
                for pointer in rst.header.sections:
                    self.assertGreaterEqual(pointer, 1)
                    self.assertLessEqual(pointer, size)
                self.assertTrue(1 <= rst.general.player <= 11)
                self.assertEqual(len(rst.general.timestamp), 18)
                self.assertEqual(len(rst.general.scores), 44)
                self.assertEqual(len(rst.general.checksums), 3)
                self.assertEqual(len(rst.general.password), 20)
                for message in rst.messages:
                    self.assertEqual(len(message.raw), message.length)
                    self.assertEqual(len(message.text), message.length)
                self.assertEqual(len(rst.shipxy), 999)
                for ship in rst.ships:
                    self.assertLessEqual(ship.ID, 500)
                for planet in rst.planets:
                    self.assertLessEqual(planet.Id, 500)

    def test_section_counts_match_raw_pointers(self):
        """Parsed list lengths equal the uint16 counts in the raw file."""
        layouts = {
            1: (SHIP_SIZE, "ships"),
            2: (TARGET_SIZE, "targets"),
            3: (PLANET_SIZE, "planets"),
            4: (BASE_SIZE, "bases"),
        }
        for path in RST_FILES:
            raw = path.read_bytes()
            rst = parse_rst(path)
            for section, (record_size, attr) in layouts.items():
                offset = rst.header.offset(section)
                count = struct.unpack_from("<H", raw, offset)[0]
                self.assertEqual(count, len(getattr(rst, attr)), path.name)
                self.assertLessEqual(offset + 2 + count * record_size, len(raw))
            offset = rst.header.offset(8)
            count = struct.unpack_from("<H", raw, offset)[0]
            self.assertEqual(count, len(rst.vcrs), path.name)

    def test_known_players(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player1.rst"
            path.write_bytes(
                synthetic_rst(
                    player=1, turn=7, extended=True, kore=b"KORE"
                )
            )
            g1 = parse_rst(path)
            self.assertEqual(g1.general.player, 1)
            self.assertEqual(g1.general.turn, 7)
            self.assertEqual(
                (len(g1.ships), len(g1.planets), len(g1.bases)),
                (1, 2, 1),
            )
            self.assertEqual(g1.header.signature, "VER3.5")
            self.assertIsNotNone(g1.kore)

            plain = Path(tmp) / "player2.rst"
            plain.write_bytes(synthetic_rst(player=2, turn=3))
            g2 = parse_rst(plain)
            self.assertEqual(g2.general.player, 2)
            self.assertEqual(g2.general.turn, 3)
            self.assertEqual(
                (len(g2.ships), len(g2.planets), len(g2.bases)),
                (1, 2, 1),
            )
            self.assertEqual(g2.header.signature, "")
            self.assertIsNone(g2.kore)
            self.assertIsNone(g2.leech)

    def test_plain_rst_has_no_extended_header(self):
        rst = parse_rst(GAMES / "G2" / "player2.rst")
        self.assertEqual(rst.header.signature, "")
        self.assertIsNone(rst.kore)
        self.assertIsNone(rst.leech)

    def test_truncated_rst_raises(self):
        with self.assertRaises(RstError):
            parse_rst_bytes(b"\x00" * 8)

    def test_section_out_of_bounds_raises(self):
        raw = bytearray(32)
        struct.pack_into("<I", raw, 24, 33)  # general section right after header
        struct.pack_into("<I", raw, 0, 10_000)  # ships far outside the file
        with self.assertRaises(RstError):
            parse_rst_bytes(bytes(raw))


class TrnCommandTests(unittest.TestCase):
    def test_word_command(self):
        command = TrnCommand.words(0x03, 42, 10, 20)
        self.assertEqual(command.code, 0x03)
        self.assertEqual(command.target_id, 42)
        self.assertEqual(command.params, [10, 20])
        self.assertEqual(command.size, 8)

    def test_long_command(self):
        command = TrnCommand.long(0x19, 7, 123456)
        self.assertEqual(command.long_param, 123456)
        self.assertEqual(len(command.payload), 4)

    def test_char_command(self):
        command = TrnCommand.chars(0x01, 5, "abc")
        self.assertEqual(command.payload, b"abc")

    def test_message_command_roundtrip(self):
        command = TrnCommand.message(1, 4, "hello")
        self.assertEqual(command.code, 0x3C)
        self.assertEqual(command.target_id, 5)
        self.assertEqual(command.message_text, "hello")
        self.assertEqual(command.payload[:2], b"\x01\x00")
        self.assertEqual(command.payload[2:4], b"\x04\x00")


class TrnRoundTripTests(unittest.TestCase):
    def _write(self, trn: TrnFile, directory: Path, name: str = "player.trn") -> Path:
        path = directory / name
        write_trn(
            path,
            trn,
            fizz_path=FIZZ if FIZZ.exists() else None,
            share_ids=False,
        )
        return path

    def test_roundtrip_every_rst(self):
        total_commands = 0
        for rst_path in RST_FILES:
            with self.subTest(rst=rst_path.name, game=rst_path.parent.name):
                rst = parse_rst(rst_path)
                trn = trn_from_rst(rst)
                self.assertGreater(len(trn.commands), 0)
                self.assertEqual(trn.header.player, rst.general.player)
                self.assertEqual(trn.header.timestamp, rst.general.timestamp)
                self.assertEqual(
                    trn.header.time_checksum, rst.general.time_checksum
                )
                with tempfile.TemporaryDirectory() as tmp:
                    path = self._write(trn, Path(tmp))
                    back = read_trn(path)
                self.assertEqual(back.header.player, trn.header.player)
                self.assertEqual(back.header.timestamp, trn.header.timestamp)
                self.assertEqual(
                    back.header.time_checksum, trn.header.time_checksum
                )
                self.assertEqual(back.header.command_count, len(trn.commands))
                self.assertEqual(back.commands, trn.commands)
                self.assertEqual(back.extra, b"")
                self.assertEqual(back.footer.checksum, compute_checksum(back))
                self.assertEqual(len(back.footer.fizz), 204)
                self.assertEqual(len(back.footer.ids), 44)
                total_commands += len(trn.commands)
        self.assertGreater(total_commands, 0)

    def test_header_and_offset_table_layout(self):
        rst = parse_rst(GAMES / "G1" / "player1.rst")
        trn = trn_from_rst(rst)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(trn, Path(tmp))
            raw = path.read_bytes()
        count = struct.unpack_from("<I", raw, 2)[0]
        self.assertEqual(count, len(trn.commands))
        self.assertEqual(struct.unpack_from("<H", raw, 0)[0], rst.general.player)
        first = struct.unpack_from("<I", raw, 29)[0]
        self.assertEqual(first, 29 + 4 * count + 1)
        previous = first
        for index in range(1, count):
            current = struct.unpack_from("<I", raw, 29 + index * 4)[0]
            self.assertGreater(current, previous)
            previous = current

    def test_commands_only_target_owned_objects(self):
        rst = parse_rst(GAMES / "G1" / "player1.rst")
        player = rst.general.player
        owned_ships = {s.ID for s in rst.ships if s.pNum == player}
        owned_planets = {p.Id for p in rst.planets if p.pNum == player}
        owned_bases = {b.baseID for b in rst.bases if b.pNum == player}
        for command in trn_from_rst(rst).commands:
            if command.code < 0x15:
                self.assertIn(command.target_id, owned_ships)
            elif command.code < 0x28:
                self.assertIn(command.target_id, owned_planets)
            else:
                self.assertIn(command.target_id, owned_bases)

    def test_extra_data_is_preserved(self):
        rst = parse_rst(GAMES / "G1" / "player1.rst")
        trn = trn_from_rst(rst)
        trn.extra = b"registration blob"
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(trn, Path(tmp))
            back = read_trn(path)
        self.assertEqual(back.extra, b"registration blob")
        self.assertEqual(back.footer.checksum, compute_checksum(back))

    def test_align_turn_tokens_unifies_mismatched_tokens(self):
        # Seed 201 arena: the bot seat writes a zero footer token while
        # Romulus writes its own per-player token.  PHost silently
        # skips ship movement for the whole turn when the tokens of
        # the submitted TRNs differ, so assembling TRNs from several
        # producers must align them (vgap_bot.trn.align_turn_tokens).
        rst = parse_rst(GAMES / "G1" / "player1.rst")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            paths = []
            for player, token in ((1, b"\x00" * 44), (2, b"\x4b\x35" + b"\x00" * 42)):
                trn = trn_from_rst(rst)
                trn.header.player = player
                path = directory / f"player{player}.trn"
                write_trn(path, trn, ids=token, share_ids=False)
                paths.append(path)
            before = [read_trn(path) for path in paths]
            self.assertNotEqual(before[0].footer.ids, before[1].footer.ids)

            rewritten = align_turn_tokens(paths)

            self.assertEqual(rewritten, 1)
            after = [read_trn(path) for path in paths]
            self.assertEqual(after[0].footer.ids, after[1].footer.ids)
            self.assertEqual(after[0].footer.ids, before[0].footer.ids)
            # Commands, signature, fizz and checksum survive the rewrite.
            for old, new in zip(before, after):
                self.assertEqual(new.commands, old.commands)
                self.assertEqual(new.footer.signature, old.footer.signature)
                self.assertEqual(new.footer.fizz, old.footer.fizz)
                self.assertEqual(new.footer.checksum, compute_checksum(new))
            # Already aligned: a second pass rewrites nothing.
            self.assertEqual(align_turn_tokens(paths), 0)

    @unittest.skipUnless(FIZZ.exists(), "client FIZZ.BIN not available")
    def test_fizz_block_comes_from_fizz_bin(self):
        rst = parse_rst(GAMES / "G1" / "player1.rst")
        trn = trn_from_rst(rst)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(trn, Path(tmp))
            back = read_trn(path)
        expected = FIZZ.read_bytes()[136:340]
        self.assertEqual(back.footer.fizz, expected)

    @unittest.skipUnless(REAL_TRN.exists(), "client PLAYER1.TRN not available")
    def test_real_trn_parses_and_rewrites_identically(self):
        trn = read_trn(REAL_TRN)
        self.assertEqual(trn.header.player, 1)
        self.assertGreater(len(trn.commands), 0)
        self.assertEqual(trn.footer.checksum, compute_checksum(trn))
        # VPA appends registration data after the last message command.
        self.assertGreater(len(trn.extra), 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player1.trn"
            write_trn(path, trn)
            self.assertEqual(path.read_bytes(), REAL_TRN.read_bytes())

    def test_bad_offset_table_raises(self):
        raw = bytearray(HEADER.size + FOOTER_SIZE)
        struct.pack_into("<HI", raw, 0, 1, 1)
        struct.pack_into("<I", raw, HEADER.size, 5)  # points into the header
        with self.assertRaises(Exception):
            parse_trn_bytes(bytes(raw))

    def test_find_fizz(self):
        if FIZZ.exists():
            self.assertIsNotNone(find_fizz(CLIENT_DIR))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(find_fizz(Path(tmp)))


if __name__ == "__main__":
    unittest.main()
