"""Unit tests for the native The Q builtin provider (``builtins.py``)."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from bots.tournament.theq_native import environment as E
from bots.tournament.theq_native import hostdata as H
from bots.tournament.theq_native import qplayer as Q
from bots.tournament.theq_native.builtins import (
    INDEF,
    EnvMemoAdapter,
    TheQBuiltins,
    _val,
    div_s32,
    f32,
    round_x87,
    s16,
    s32,
    sqdist,
    u16,
    u32,
)

RACE = 10


class Harness:
    """A QEnvironment + Runtime wired like the runner does it."""

    def __init__(self, game_dir: Path):
        self.game_dir = game_dir
        self.env = E.QEnvironment(game_dir, race=RACE, registered=True)
        self.provider = TheQBuiltins(
            self.env, players_dir=game_dir, message_sink=lambda text: None
        )
        self.runtime = Q.Runtime(
            memo=EnvMemoAdapter(self.env),
            host=self.env,
            builtins=self.provider,
        )

    def call(self, builtin_id: int, *args):
        for value in args:
            self.runtime.push(value)
        return self.provider.call_builtin(builtin_id, self.runtime)


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


class BuiltinSmokeTests(unittest.TestCase):
    """Every builtin id runs, consumes its arguments and returns a value."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "QNAMES.TXT").write_bytes(
            b"[Adjectives]\r\nBold\r\nSneaky\r\n[Names]\r\nZorblax\r\n"
        )
        _write(self.dir / "GREY.HST", bytes(0x71E + 0x16))
        _write(self.dir / "VCR.HST", struct.pack("<H", 2) + bytes(200))
        _write(self.dir / "PLAYER10.QM", E.QM_MAGIC + bytes(3000))
        self.h = Harness(self.dir)

    def tearDown(self):
        self._tmp.cleanup()

    def test_every_builtin_id(self):
        calls = {
            0x01: (), 0x02: (), 0x03: (1,), 0x04: (1,), 0x05: (1, 1),
            0x06: (5, 3), 0x07: (5, 3), 0x08: (-5,), 0x09: (1, 6),
            0x0A: (99,), 0x0B: (4,), 0x0C: (-5, 3), 0x0D: (),
            0x0E: (b"QNAMES.TXT", b"Adjectives"),
            0x0F: (2,), 0x10: (b"hello",), 0x11: (),
            0x12: (0, 0, 3, 4), 0x13: (0, 0, 100, 1),
            0x14: (0, 0, 100, 1), 0x15: (0, 0, 100, 1),
            0x16: (0, 0), 0x17: (0, 0, 3, 0, 0, 4),
            0x18: (0, 0), 0x19: (0, 0, 10, 10),
            0x1A: (1, 0, 0, 10, 10, 50, 5, 5, 100),
            0x1B: (0x15,), 0x1C: (2,), 0x1D: (2, 10, 1),
            0x1E: (), 0x1F: (), 0x20: (), 0x21: (RACE,),
            0x22: (), 0x23: (), 0x24: (3,), 0x25: (0,),
            0x26: (1, 2), 0x27: (3, 1),
        }
        for builtin_id in sorted(calls):
            with self.subTest(builtin=hex(builtin_id)):
                result = self.h.call(builtin_id, *calls[builtin_id])
                self.assertIsInstance(result, (int, bytes))
                self.assertEqual(self.h.runtime.stack, [])

    def test_unknown_builtin_raises(self):
        with self.assertRaises(Q.UnsupportedBuiltinError):
            self.h.call(0x28)

    def test_call_func_uses_runtime_program(self):
        program = Q.Program(
            data=b"\x00",
            header=None,
            entry=0,
            instructions={
                0: Q.Instruction(
                    offset=0, end=1, record=1, stmt=Q.EofStmt()
                )
            },
        )
        self.h.runtime._program = program
        self.assertEqual(self.h.call(0x00, 0), 0)
        self.assertEqual(self.h.runtime.stack, [])


class BuiltinValueTests(unittest.TestCase):
    """Hand-computed values for the arithmetic and HOST builtins."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.h = Harness(self.dir)
        self.env = self.h.env

    def tearDown(self):
        self._tmp.cleanup()

    def test_min_max_abs(self):
        self.assertEqual(self.h.call(0x06, 5, -3), -3)
        self.assertEqual(self.h.call(0x07, 5, -3), 5)
        self.assertEqual(self.h.call(0x08, -5), 5)
        self.assertEqual(self.h.call(0x08, -0x80000000), -0x80000000)

    def test_sqrt_and_sin(self):
        self.assertEqual(self.h.call(0x0A, 99), 10)
        self.assertEqual(self.h.call(0x0A, -1), INDEF)
        self.assertEqual(self.h.call(0x0B, 4), 13)
        self.assertEqual(self.h.call(0x0B, 12345), -99)

    def test_distance_x10(self):
        self.assertEqual(self.h.call(0x12, 0, 0, 3, 4), 50)
        self.assertEqual(self.h.call(0x12, 64, 211, 0, 0), 2205)

    def test_triangle(self):
        self.assertEqual(self.h.call(0x17, 0, 0, 1, 0, 1, 1), 0)
        self.assertEqual(self.h.call(0x17, 0, 0, 3, 0, 0, 4), 1)

    def test_mission_group(self):
        self.assertEqual(self.h.call(0x1B, 0x15), 1)
        self.assertEqual(self.h.call(0x1B, 0x17), 0)
        self.assertEqual(self.h.call(0x1B, 0x26), 1)

    def test_obj_accessors_and_rec40(self):
        struct.pack_into("<hh", self.env.xyplan, 0, 123, -45)
        self.assertEqual(self.h.call(0x03, 1), 123)
        self.assertEqual(self.h.call(0x04, 1), -45)
        struct.pack_into("<h", self.env.truehull, 0, 77)
        self.assertEqual(self.h.call(0x05, 1, 1), 77)

    def test_int_to_str_and_back(self):
        text = self.h.call(0x0C, -12345, 20)
        self.assertEqual(text, b"00000000000000-12345")  # 20 chars
        # Val cannot parse the zero-padded form (the sign is no longer first).
        self.assertEqual(self.h.call(0x0D), 0)
        self.assertEqual(self.h.call(0x0C, -12345, 0), b"-12345")
        self.assertEqual(self.h.call(0x0D), -12345)
        self.assertEqual(self.h.call(0x0C, 7, 3), b"007")

    def test_str_to_int_val_semantics(self):
        self.assertEqual(_val(b"2147483647"), 2147483647)
        self.assertEqual(_val(b"2147483648"), 0)
        self.assertEqual(_val(b"$ffffffff"), -1)
        self.assertEqual(_val(b"$100000000"), 0)
        self.assertEqual(_val(b"123abc"), 0)
        self.assertEqual(_val(b"  +42"), 42)
        self.assertEqual(_val(b"123  "), 0)
        self.assertEqual(_val(b"-2147483648"), -2147483648)

    def test_race_id_and_turn(self):
        self.env.globals[E.G_RACE] = RACE
        self.env.set_global_u16(E.G_TURN, 0x8001)
        self.assertEqual(self.h.call(0x01), RACE)
        self.assertEqual(self.h.call(0x02), -0x7FFF)

    def test_race_name_and_relation(self):
        offset = E.G_RACE_NAME_TABLE + RACE * 30
        self.env.globals[offset:offset + 30] = (
            b"The Rebel Confederation     "[:30]
        )
        self.assertEqual(self.h.call(0x21, RACE), b"The Rebel Confederation")
        self.env.set_global_u16(E.G_RELATION_WORDS + RACE * 2, 1 << 2)
        self.assertEqual(self.h.call(0x24, 3), 1)
        self.assertEqual(self.h.call(0x24, 4), 0)
        self.assertEqual(self.h.call(0x24, RACE), 1)

    def test_flags_and_table(self):
        self.env.globals[E.G_REGISTERED] = 1
        self.env.globals[E.G_AGGRESSIVE] = 1
        self.env.globals[E.G_S_FLAG] = 1
        self.env.globals[0x235] = 0xAB
        self.assertEqual(self.h.call(0x20), 1)
        self.assertEqual(self.h.call(0x22), 1)
        self.assertEqual(self.h.call(0x23), 1)
        self.assertEqual(self.h.call(0x25, 0), 0xAB)

    def test_memo_clear(self):
        self.env.write_memo(2, 1, 1234)
        self.h.call(0x1C, 2)
        self.assertEqual(bytes(self.env.memo_page(2)), bytes(1000))
        self.assertEqual(self.env.globals[E.G_MEMO_DIRTY], 1)

    def test_memo_load_from_player_qm(self):
        page = bytes(range(100)) * 10
        data = E.QM_MAGIC + page + b"\x22" * 1000
        _write(self.dir / "PLAYER10.QM", data)
        self.assertEqual(self.h.call(0x1D, 2, 10, 1), 1)
        self.assertEqual(bytes(self.env.memo_page(2)), page)
        self.assertEqual(self.h.call(0x1D, 2, 10, 9), 0)

    def test_vcr_read(self):
        records = b"".join(bytes([index]) * 100 for index in range(1, 4))
        _write(self.dir / "VCR.HST", struct.pack("<H", 3) + records)
        self.assertEqual(self.h.call(0x26, 2, 3), 1)
        self.assertEqual(bytes(self.env.memo_page(3)[:100]), b"\x02" * 100)
        self.assertEqual(self.h.call(0x26, 4, 3), 0)

    def test_set_relation_saves_grey(self):
        _write(self.dir / "GREY.HST", bytes(0x71E + 0x16))
        self.h.call(0x27, 3, 1)
        # The current race (10) relation word is table word 9 (offset 18).
        self.assertEqual(self.env.relations[18] & 0x04, 0x04)
        raw = (self.dir / "GREY.HST").read_bytes()
        self.assertEqual(raw[0x71E + 18] & 0x04, 0x04)

    def test_nearest_planet(self):
        for index in range(500):  # unset records sit at (0,0); move them away
            struct.pack_into("<hh", self.env.xyplan, index * 6, 1000, 1000)
        struct.pack_into("<hh", self.env.xyplan, 0, 0, 0)
        struct.pack_into("<hh", self.env.xyplan, 6, 10, 0)
        self.assertEqual(self.h.call(0x13, 0, 0, 100, 1), 1)
        self.assertEqual(self.h.call(0x13, 0, 0, 100, 2), 2)
        self.assertEqual(self.h.call(0x13, 0, 0, 5, 1), 1)
        self.assertEqual(self.h.call(0x13, 0, 0, 100, 3), 0)

    def test_nearest_cache_reuse_and_invalidation(self):
        for index in range(500):
            struct.pack_into("<hh", self.env.xyplan, index * 6, 1000, 1000)
        struct.pack_into("<hh", self.env.xyplan, 0, 10, 0)
        struct.pack_into("<hh", self.env.xyplan, 6, 20, 0)
        provider = self.h.provider
        self.assertEqual(self.h.call(0x13, 0, 0, 500, 1), 1)
        self.assertEqual(self.h.call(0x13, 0, 0, 500, 2), 2)
        self.assertEqual(provider.nearest_cache_hits, 1)
        # Direct mutation of XYPLAN is noticed despite the cache.
        struct.pack_into("<hh", self.env.xyplan, 6, 5, 0)
        self.assertEqual(self.h.call(0x13, 0, 0, 500, 1), 2)

        # Ship cache: reuse for n=1/n=2, invalidate after write_entity.
        struct.pack_into("<h", self.env.ships, 13, 100)
        struct.pack_into("<h", self.env.ships, 15, 0)
        struct.pack_into("<H", self.env.ships, 2, 1)
        struct.pack_into("<h", self.env.ships, 107 + 13, 50)
        struct.pack_into("<h", self.env.ships, 107 + 15, 0)
        struct.pack_into("<H", self.env.ships, 107 + 2, 1)
        self.assertEqual(self.h.call(0x14, 0, 0, 30000, 1), 2)
        self.assertEqual(self.h.call(0x14, 0, 0, 30000, 2), 1)
        self.assertEqual(provider.nearest_cache_hits, 2)
        self.env.write_entity(7, 1, 13, 2, None, 10)
        self.assertEqual(self.h.call(0x14, 0, 0, 30000, 1), 1)
        self.assertEqual(self.h.call(0x14, 0, 0, 30000, 2), 2)

        # Mine cache: direct mutation of X/Y invalidates as well.
        struct.pack_into("<hhH", self.env.mines, 0, 100, 0, 1)
        struct.pack_into("<hhH", self.env.mines, 12, 50, 0, 1)
        self.assertEqual(self.h.call(0x15, 0, 0, 30000, 1), 2)
        self.assertEqual(self.h.call(0x15, 0, 0, 30000, 2), 1)
        struct.pack_into("<h", self.env.mines, 0, 10)
        self.assertEqual(self.h.call(0x15, 0, 0, 30000, 1), 1)

    def test_min_dist_x10(self):
        # One enemy planet at (30, 40): distance 50 -> 500 when x10.
        self.env.planets[0] = 1  # owner race 1, not allied with race 10
        struct.pack_into("<hh", self.env.xyplan, 0, 30, 40)
        self.assertEqual(self.h.call(0x16, 0, 0), 500)

    def test_mine_radius(self):
        base = 0
        struct.pack_into("<hhh i", self.env.mines, base, 50, 50, 1, 100)
        self.assertEqual(self.h.call(0x18, 52, 50), 1)
        self.assertEqual(self.h.call(0x18, 200, 50), 0)
        # Own/allied mines are not processed (race 10 relation to itself).
        struct.pack_into("<h", self.env.mines, base + 4, RACE)
        self.assertEqual(self.h.call(0x18, 52, 50), 0)

    def test_line_mines(self):
        struct.pack_into("<hhh i", self.env.mines, 0, 50, 50, 1, 10)
        self.assertEqual(self.h.call(0x19, 0, 50, 100, 50), 1)
        # A stale root of 0.0 is kept when the discriminant is negative, so a
        # segment that does not contain 0 never reports the mine.
        self.assertEqual(self.h.call(0x19, 1000, 1000, 1100, 1000), 0)
        self.assertEqual(self.h.call(0x19, 5, 5, 5, 5), 0)

    def test_waypoint_writes_relative_delta(self):
        struct.pack_into("<h", self.env.ships, 13, 100)
        struct.pack_into("<h", self.env.ships, 15, 100)
        # Reference values (builtins_ref.b1a_waypoint): point (0, 100).
        accepted = self.h.call(
            0x1A, 1, 0, 0, 100, 100, 1000, 50, 50, 10000
        )
        self.assertEqual(accepted, 1)
        x_way = struct.unpack_from("<H", self.env.ships, 9)[0]
        y_way = struct.unpack_from("<H", self.env.ships, 11)[0]
        self.assertEqual(x_way, 65436)  # (0 - 100) as a word
        self.assertEqual(y_way, 0)
        self.assertEqual(self.env.globals[E.G_DIRTY_SHIPS], 1)

    def test_message_begin_append_flush(self):
        _write(self.dir / "MESS.TMP", b"")
        _write(self.dir / "MESSPNT.TMP", b"")
        self.h.call(0x0F, 2)
        self.h.call(0x10, b"hello~world")
        self.h.call(0x11)
        mess = (self.dir / "MESS.TMP").read_bytes()
        pointer = (self.dir / "MESSPNT.TMP").read_bytes()
        count = struct.unpack_from("<H", pointer, 0)[0]
        self.assertEqual(count, 1)
        written, recipient, offset = struct.unpack_from("<HHI", pointer, 2)
        self.assertEqual(recipient, 2)
        raw = mess[offset - 1:offset - 1 + written]
        text = H.decode_message(raw)
        self.assertIn("(-r2000)<<< Sub Space Message >>>", text)
        self.assertIn("hello", text)
        self.assertIn("world", text)


class PrimitiveTests(unittest.TestCase):
    def test_32_bit_helpers(self):
        self.assertEqual(s32(0xFFFFFFFF), -1)
        self.assertEqual(u32(-1), 0xFFFFFFFF)
        self.assertEqual(s16(0xFFFF), -1)
        self.assertEqual(u16(-1), 0xFFFF)
        self.assertEqual(div_s32(-7, 2), -3)
        self.assertEqual(div_s32(7, -2), -3)

    def test_round_x87(self):
        self.assertEqual(round_x87(2.5), 2)  # nearest-even
        self.assertEqual(round_x87(3.5), 4)
        self.assertEqual(round_x87(1e30), INDEF)
        self.assertEqual(round_x87(float("nan")), INDEF)

    def test_sqdist_wraps(self):
        self.assertEqual(sqdist(0, 0, 3, 4), 25)
        self.assertEqual(sqdist(0, 0, 0x7FFF, 0x7FFF),
                         s32(u32(0x7FFF * 0x7FFF) * 2))

    def test_f32(self):
        self.assertEqual(f32(1.5), 1.5)
        self.assertEqual(f32(0.1), struct.unpack("<f", struct.pack("<f", 0.1))[0])


if __name__ == "__main__":
    unittest.main()
