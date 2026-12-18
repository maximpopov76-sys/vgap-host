#!/usr/bin/env python3
"""Tests for the native Q runtime environment (environment.py).

Real game data is read from the legacy HOST sample when it is present on this
machine; those tests skip instead of failing elsewhere.  Every scratch copy
lives under ``/tmp/opencode/theq_env``.
"""

from __future__ import annotations

import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from . import environment as E
    from . import hostdata as H
except ImportError:  # direct execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import environment as E  # type: ignore[no-redef]
    import hostdata as H  # type: ignore[no-redef]

SCRATCH = Path("/tmp/opencode/theq_env")
LEGACY_GAME = Path("/home/max/DOS_F/PHOST025/MH-001")
QPLAYER = Path("/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q")
SNAPSHOT = Path("/tmp/opencode/theq_work/runq/mem_full.bin")
SNAPSHOT_DGROUP = 0x1A410

HOST_FILES = (
    "PDATA.HST", "BDATA.HST", "SHIP.HST", "MINES.HST",
    "XYPLAN.HST", "XYPLAN.DAT", "HULLSPEC.DAT", "ENGSPEC.DAT",
    "BEAMSPEC.DAT", "TORPSPEC.DAT", "TRUEHULL.DAT", "RACE.NM",
    "GREY.HST", "HCONFIG.HST", "NEXTTURN.HST", "PLAYER10.QM",
)


def scratch_dir(name: str) -> Path:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=name + "-", dir=SCRATCH))


def make_module(
    *,
    pages: int = 50,
    allowed: bytes | None = None,
    title: bytes = b"TEST MODULE",
    version: int = 0x18,
) -> bytes:
    allowed = b"\x01" * 11 if allowed is None else allowed
    return (
        b"QSCR"
        + bytes([version, 0, 0, 0, 0])
        + bytes([len(title)])
        + title
        + allowed
        + bytes([pages])
    )


class ScopedTestCase(unittest.TestCase):
    """A test case with scratch directories removed afterwards."""

    def scratch(self, name: str) -> Path:
        path = scratch_dir(name)
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def copy_host(self, *, with_memo: bool = True) -> Path:
        target = self.scratch("host")
        for name in HOST_FILES:
            if name == "PLAYER10.QM" and not with_memo:
                continue
            source = H.find_file(LEGACY_GAME, name)
            if source is not None:
                shutil.copy2(source, target / source.name)
        return target


# ---------------------------------------------------------------------------
# Race argument parsing
# ---------------------------------------------------------------------------


class RaceArgumentTests(unittest.TestCase):
    def test_aggressive_and_defensive_lists(self):
        selection = E.parse_race_arguments("/s1-2A")
        self.assertEqual(selection.counts[:2], [1, 1])
        self.assertEqual(selection.counts[9], 1)
        self.assertEqual(selection.plan, [(1, 1), (2, 0), (10, 0)])
        self.assertEqual(selection.s_flag, 1)
        self.assertEqual(selection.aggressive_flag, 0)
        self.assertEqual(selection.mode(1), 1)
        self.assertEqual(selection.mode(2), 0)
        self.assertEqual(selection.races, [1, 2, 10])

    def test_letters_and_invalid_characters(self):
        selection = E.parse_race_arguments("aX3")
        self.assertEqual(selection.counts[9], 1)
        self.assertEqual(selection.counts[2], 1)
        self.assertEqual(selection.invalid, ["X"])

    def test_duplicates_count(self):
        selection = E.parse_race_arguments("11")
        self.assertEqual(selection.counts[0], 2)
        self.assertEqual(selection.plan, [(1, 1), (1, 1)])

    def test_leading_slash_only(self):
        self.assertEqual(E.parse_race_arguments("/1").counts[0], 1)
        self.assertEqual(E.parse_race_arguments("//1").invalid, ["/"])

    def test_uppercase(self):
        self.assertEqual(E.parse_race_arguments("b").counts[10], 1)


# ---------------------------------------------------------------------------
# Module header
# ---------------------------------------------------------------------------


class ModuleHeaderTests(unittest.TestCase):
    def test_defaults_without_a_module(self):
        env = E.QEnvironment(race=1)
        self.assertEqual(env.memo_pages, 50)
        self.assertEqual(env.body_offset, 0x21)
        self.assertEqual(env.allowed_races, (1,) * 11)

    def test_header_fields(self):
        header = E.parse_module_header(make_module(pages=7))
        self.assertEqual(header.magic, b"QSCR")
        self.assertEqual(header.title, b"TEST MODULE")
        self.assertEqual(header.memo_pages, 7)
        self.assertEqual(header.allowed_races, (1,) * 11)
        self.assertEqual(header.body_offset, len(b"TEST MODULE") + 0x16)

    def test_bad_magic(self):
        with self.assertRaises(E.ModuleFormatError):
            E.parse_module_header(b"XXXX" + bytes(30))

    def test_bad_version(self):
        with self.assertRaises(E.ModuleFormatError):
            E.parse_module_header(make_module(version=0x16))

    def test_truncated_title(self):
        data = b"QSCR" + bytes([0x18, 0, 0, 0, 0, 0x10]) + b"short"
        with self.assertRaises(E.ModuleFormatError):
            E.parse_module_header(data)

    def test_memo_pages_are_clamped(self):
        env = E.QEnvironment(module_data=make_module(pages=0xFF), race=1)
        self.assertEqual(env.memo_pages, E.MEMO_PAGES_MAX)
        self.assertTrue(any("MEMO pages" in w for w in env.warnings))

    def test_allowed_mask(self):
        allowed = bytes([0] + [1] * 10)
        with self.assertRaises(E.ScriptNotForRace):
            E.QEnvironment(module_data=make_module(allowed=allowed), race=1)
        env = E.QEnvironment(module_data=make_module(allowed=allowed), race=2)
        self.assertEqual(env.allowed_races[0], 0)
        self.assertEqual(env.allowed_races[1], 1)


# ---------------------------------------------------------------------------
# Race guards and selection
# ---------------------------------------------------------------------------


class RaceGuardTests(ScopedTestCase):
    def test_shareware_races(self):
        for race in (1, 2, 10, 11):
            E.QEnvironment(race=race)
        for race in (3, 4, 5, 6, 7, 8, 9):
            with self.assertRaises(E.RaceNotSupported):
                E.QEnvironment(race=race)
            E.QEnvironment(race=race, registered=True)

    def test_registered_flag_global(self):
        self.assertEqual(E.QEnvironment(race=1).globals[E.G_REGISTERED], 0)
        self.assertEqual(
            E.QEnvironment(race=1, registered=True).globals[E.G_REGISTERED], 1
        )

    def test_invalid_race(self):
        for race in (0, 12, -1):
            with self.assertRaises(E.RaceArgumentError):
                E.QEnvironment(race=race)

    def test_race_spec_must_select_race(self):
        with self.assertRaises(E.RaceArgumentError):
            E.QEnvironment(race=2, race_spec="1")

    def test_race_spec_flags(self):
        env = E.QEnvironment(race=2, race_spec="/s1-2")
        self.assertEqual(env.globals[E.G_AGGRESSIVE], 0)
        self.assertEqual(env.globals[E.G_S_FLAG], 1)
        self.assertEqual(env.selected_counts[1], 1)
        env = E.QEnvironment(race=1, race_spec="/s1-2")
        self.assertEqual(env.globals[E.G_AGGRESSIVE], 1)

    def test_race_plan_skips_existing_trn(self):
        directory = self.scratch("plan")
        env = E.QEnvironment(directory, race=10, race_spec="a")
        self.assertEqual(env.race_plan(), [10])
        (directory / "PLAYER10.TRN").write_bytes(b"")
        self.assertEqual(env.race_plan(), [])

    def test_explicit_flag_override(self):
        env = E.QEnvironment(race=2, race_spec="2", aggressive=True, s_flag=1)
        self.assertEqual(env.globals[E.G_AGGRESSIVE], 1)
        self.assertEqual(env.globals[E.G_S_FLAG], 1)


# ---------------------------------------------------------------------------
# RNG
# ---------------------------------------------------------------------------


class RandomTests(unittest.TestCase):
    def test_default_seed(self):
        env = E.QEnvironment(race=1)
        self.assertEqual(env.seed_value, E.DEFAULT_SEED)
        self.assertEqual(env.globals[E.G_RNG_LO: E.G_RNG_LO + 4],
                         b"\x00\x0c\x00\x00")

    def test_seed_forms(self):
        env = E.QEnvironment(race=1, seed=(0x1234, 0x5678))
        self.assertEqual(env.seed_value, 0x56781234)
        env.set_seed(0xDEADBEEF)
        self.assertEqual(env.seed_value, 0xDEADBEEF)
        env.set_seed("time")  # must not raise
        self.assertIsInstance(env.seed_value, int)

    def test_deterministic_sequence(self):
        one = E.QEnvironment(race=1, seed=0x01020304)
        two = E.QEnvironment(race=1, seed=0x01020304)
        sequence_one = [one.next_random32() for _ in range(20)]
        sequence_two = [two.next_random32() for _ in range(20)]
        self.assertEqual(sequence_one, sequence_two)
        self.assertEqual(len(set(sequence_one)), len(sequence_one))
        self.assertNotEqual(one.seed_value, 0x01020304)

    def test_random_range_bounds(self):
        env = E.QEnvironment(race=1, seed=1)
        self.assertEqual(env.random_range(5, 5), 5)
        self.assertEqual(env.random_range(-3, -3), -3)
        for _ in range(200):
            value = env.random_range(1, 6)
            self.assertGreaterEqual(value, 1)
            self.assertLessEqual(value, 6)

    def test_random_range_wraps_16_bit_span(self):
        # hi - lo + 1 is computed as a 16-bit value, like Q.EXE.
        env = E.QEnvironment(race=1, seed=1)
        value = env.random_range(0, 0xFFFF)
        self.assertGreaterEqual(value, 0)
        self.assertLessEqual(value, 0xFFFF)


# ---------------------------------------------------------------------------
# MEMO
# ---------------------------------------------------------------------------


class MemoTests(ScopedTestCase):
    @unittest.skipUnless(LEGACY_GAME.is_dir(), "legacy HOST game missing")
    def test_load_save_roundtrip(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        self.assertTrue(env.load_memo())
        original = (directory / "PLAYER10.QM").read_bytes()
        self.assertEqual(
            bytes(env.memo[1000:1000 + 50000]), original[5:]
        )
        env.write_memo(1, 1, 0x1234)
        self.assertEqual(env.read_memo(1, 1), 0x1234)
        self.assertEqual(env.globals[E.G_MEMO_DIRTY], 1)
        written = env.save_memo()
        self.assertEqual(written, directory / "PLAYER10.QM")
        self.assertEqual(env.globals[E.G_MEMO_DIRTY], 0)
        raw = (directory / "PLAYER10.QM").read_bytes()
        self.assertEqual(raw[:5], E.QM_MAGIC)
        self.assertEqual(len(raw), 5 + env.memo_pages * 1000)
        reloaded = E.QEnvironment(directory, race=10)
        self.assertTrue(reloaded.load_memo())
        self.assertEqual(reloaded.read_memo(1, 1), 0x1234)

    @unittest.skipUnless(LEGACY_GAME.is_dir(), "legacy HOST game missing")
    def test_last_page_roundtrip_through_qm(self):
        # [0x354] is the inclusive last page: page 50 is the 50th .QM page.
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        self.assertTrue(env.load_memo())
        last = env.memo_pages
        self.assertEqual(last, 50)
        env.write_memo(last, 1, 0x1234)
        env.save_memo()
        raw = (directory / "PLAYER10.QM").read_bytes()
        self.assertEqual(
            raw[5 + (last - 1) * 1000:5 + (last - 1) * 1000 + 2],
            struct.pack("<H", 0x1234),
        )
        reloaded = E.QEnvironment(directory, race=10)
        self.assertTrue(reloaded.load_memo())
        self.assertEqual(reloaded.read_memo(last, 1), 0x1234)

    def test_untouched_memo_is_not_saved(self):
        env = E.QEnvironment(race=1)
        self.assertIsNone(env.save_memo())

    def test_load_zeroes_all_pages_first(self):
        directory = self.scratch("memo-short")
        env = E.QEnvironment(directory, race=1, allow_missing=True)
        env.memo[1000] = 0xAA
        env.memo[1000 + 1000] = 0xBB
        env.memo[1000 + 2000] = 0xCC
        (directory / "PLAYER1.QM").write_bytes(
            E.QM_MAGIC + b"\x11" * 1000
        )
        self.assertTrue(env.load_memo())
        self.assertEqual(env.memo[1000], 0x11)
        self.assertEqual(env.memo[2000], 0)
        self.assertEqual(env.memo[3000], 0)

    def test_invalid_magic(self):
        directory = self.scratch("memo-bad")
        env = E.QEnvironment(directory, race=1)
        (directory / "PLAYER1.QM").write_bytes(b"XXXXX" + b"\x01" * 500)
        self.assertFalse(env.load_memo())
        self.assertTrue(
            any("invalid" in warning for warning in env.warnings)
        )
        self.assertEqual(set(env.memo[1000:2000]), {0})

    def test_missing_memo(self):
        directory = self.scratch("memo-missing")
        env = E.QEnvironment(directory, race=1)
        self.assertFalse(env.load_memo())
        self.assertTrue(env.warnings)

    def test_memo_bounds(self):
        # The validator at 0x333c accepts 0 <= page <= [0x354] inclusive.
        env = E.QEnvironment(race=1)
        self.assertEqual(env.memo_pages, 50)
        for page in (0, 1, 50):
            self.assertEqual(env.read_memo(page, 1), 0)
            self.assertEqual(len(env.memo_page(page)), 1000)
        for page in (-1, 51):
            with self.assertRaises(E.QEnvironmentError):
                env.read_memo(page, 1)
            with self.assertRaises(E.QEnvironmentError):
                env.memo_page(page)
        for item in (0, 501):
            with self.assertRaises(E.QEnvironmentError):
                env.read_memo(0, item)
        with self.assertRaises(E.QEnvironmentError):
            env.write_memo(51, 1, 1)

    def test_zero_page_count_allows_only_page_zero(self):
        env = E.QEnvironment(race=1, memo_pages=0)
        self.assertEqual(env.read_memo(0, 1), 0)
        with self.assertRaises(E.QEnvironmentError):
            env.read_memo(1, 1)


# ---------------------------------------------------------------------------
# HOST data
# ---------------------------------------------------------------------------


@unittest.skipUnless(LEGACY_GAME.is_dir(), "legacy HOST game missing")
class HostTests(ScopedTestCase):
    def test_array_dimensions(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        self.assertEqual(len(env.planets), 500 * 85)
        self.assertEqual(len(env.bases1), 250 * 156)
        self.assertEqual(len(env.bases2), 250 * 156)
        self.assertEqual(len(env.ships), 500 * 107)
        self.assertEqual(len(env.mines), 500 * 12)
        self.assertEqual(len(env.xyplan), 500 * 6)
        self.assertEqual(len(env.hullspec), 105 * 60)
        self.assertEqual(len(env.engspec), 9 * 66)
        self.assertEqual(len(env.beamspec), 10 * 36)
        self.assertEqual(len(env.torpspec), 10 * 38)
        self.assertEqual(len(env.truehull), 440)
        self.assertEqual(len(env.memo), 65000)

    def test_file_to_array_mapping(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)

        def raw(name: str) -> bytes:
            path = H.find_file(LEGACY_GAME, name)
            return path.read_bytes() if path else b""

        self.assertEqual(bytes(env.planets), raw("PDATA.HST")[2:2 + 42500])
        bdata = raw("BDATA.HST")
        self.assertEqual(bytes(env.bases1), bdata[2:2 + 39000])
        self.assertEqual(bytes(env.bases2), bdata[2 + 39000:2 + 78000])
        self.assertEqual(bytes(env.ships), raw("SHIP.HST")[2:2 + 53500])
        self.assertEqual(bytes(env.mines), raw("MINES.HST")[:6000])
        self.assertEqual(bytes(env.xyplan), raw("XYPLAN.HST")[:3000])
        self.assertEqual(bytes(env.hullspec), raw("HULLSPEC.DAT")[:6300])
        self.assertEqual(bytes(env.engspec), raw("ENGSPEC.DAT")[:594])
        self.assertEqual(bytes(env.beamspec), raw("BEAMSPEC.DAT")[:360])
        self.assertEqual(bytes(env.torpspec), raw("TORPSPEC.DAT")[:380])
        self.assertEqual(bytes(env.truehull), raw("TRUEHULL.DAT")[:440])

    def test_hconfig_and_turn(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        hconfig = H.find_file(LEGACY_GAME, "HCONFIG.HST").read_bytes()
        self.assertEqual(bytes(env.hconfig[:len(hconfig)]), hconfig)
        self.assertEqual(set(env.hconfig[len(hconfig):]), {0})
        self.assertEqual(env.turn, 20)

    def test_race_names(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        self.assertEqual(env.race_name(1), "The Solar Federation")
        self.assertEqual(len(env.race_name(11)) > 0, True)

    def test_relations_self_bit_and_save(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        grey = (directory / "GREY.HST").read_bytes()
        self.assertEqual(env.relations, grey[0x71E:0x734])
        self.assertEqual(env.race_relation(0), 1)
        self.assertEqual(env.race_relation(10), 1)
        env.set_race_relation(3, 1, save=False)
        self.assertEqual(env.race_relation(3), 1)
        env.set_race_relation(3, 0, save=False)
        self.assertEqual(env.race_relation(3), 0)
        env.set_race_relation(3, 1)
        updated = (directory / "GREY.HST").read_bytes()
        self.assertEqual(updated[:0x71E], grey[:0x71E])
        self.assertEqual(updated[0x734:], grey[0x734:])
        word = struct.unpack_from("<H", updated, 0x71E + 2 * 9)[0]
        self.assertTrue(word & (1 << 2))

    def test_entity_mapping(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)

        def raw(name: str) -> bytes:
            return H.find_file(LEGACY_GAME, name).read_bytes()

        pdata = raw("PDATA.HST")
        bdata = raw("BDATA.HST")
        ships = raw("SHIP.HST")
        self.assertEqual(env.entity_record(5, 1), pdata[2:2 + 85])
        self.assertEqual(env.entity_record(6, 1), bdata[2:2 + 156])
        self.assertEqual(
            env.entity_record(6, 251), bdata[2 + 39000:2 + 39000 + 156]
        )
        self.assertEqual(env.entity_record(7, 1), ships[2:2 + 107])
        self.assertEqual(
            env.read_entity(5, 1, 4, 1, 3), pdata[2 + 4:2 + 4 + 3]
        )
        self.assertEqual(
            env.read_entity(6, 251, 0, 2),
            struct.unpack_from("<h", bdata, 2 + 39000)[0],
        )

    def test_next_entity(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        for index in range(500):
            struct.pack_into("<h", env.ships, index * 107 + 2, 0)
        struct.pack_into("<h", env.ships, 4 * 107 + 2, 42)
        self.assertEqual(env.next_entity(7, 4), 5)
        self.assertEqual(env.next_entity(7, 5), 501)
        for index in range(500):
            struct.pack_into("<h", env.bases1, index * 156 + 2, 0) if index < 250 \
                else struct.pack_into("<h", env.bases2, (index - 250) * 156 + 2, 0)
        struct.pack_into("<h", env.bases2, (260 - 251) * 156 + 2, 7)
        self.assertEqual(env.next_entity(6, 259), 260)
        for index in range(500):
            struct.pack_into("<h", env.mines, index * 12 + 4, 0)
        struct.pack_into("<h", env.mines, 2 * 12 + 4, 1)
        self.assertEqual(env.next_entity(8, 2), 3)

    def test_next_entity_rejects_other_kinds(self):
        env = E.QEnvironment(race=1)
        for kind in (5, 9, 12):
            with self.assertRaises(E.QEnvironmentError):
                env.next_entity(kind, 0)
        self.assertEqual(env.next_entity(7, 500), 501)

    def test_entity_bounds(self):
        env = E.QEnvironment(race=1)
        self.assertEqual(env.read_entity(5, 1, 0, 2), 0)
        for kind, index in ((5, 0), (5, 501), (6, 501), (13, 1)):
            with self.assertRaises(E.QEnvironmentError):
                env.read_entity(kind, index, 0, 2)
        with self.assertRaises(E.QEnvironmentError):
            env.read_entity(5, 500, 85, 2)
        # Record boundaries are not enforced (Q uses pointer arithmetic), but
        # the end of the whole array is.
        with self.assertRaises(E.QEnvironmentError):
            env.read_entity(5, 500, 84, 3)
        self.assertEqual(env.read_entity(5, 1, 84, 2), 0)

    def test_save_host_unchanged_is_identical(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        names = ("PDATA.HST", "BDATA.HST", "SHIP.HST", "MINES.HST")
        original = {name: (directory / name).read_bytes() for name in names}
        written = env.save_host(force=True)
        self.assertEqual(sorted(written), sorted(names))
        for name in names:
            self.assertEqual((directory / name).read_bytes(), original[name])

    def test_write_entity_marks_dirty_and_persists(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        env.write_entity(5, 1, 9, 2, None, 12345)  # factories
        env.write_entity(5, 2, 4, 1, 3, b"ZZZ")  # friendly code
        self.assertTrue(env.dirty_flags["planets"])
        self.assertFalse(env.dirty_flags["ships"])
        self.assertEqual(env.save_host(), ["PDATA.HST"])
        data = H.HostData.load(directory)
        self.assertEqual(data.field("planet", 0, "factories"), 12345)
        self.assertEqual(data.field("planet", 1, "fCode"), b"ZZZ")

    def test_write_entity_base_sets_bdata_flag(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        env.write_entity(6, 251, 0, 2, None, 7)
        self.assertTrue(env.dirty_flags["bases"])
        self.assertEqual(env.save_host(), ["BDATA.HST"])
        data = H.HostData.load(directory)
        self.assertEqual(data.field("base", 250, "ID"), 7)

    def test_read_entity_does_not_mark_dirty(self):
        directory = self.copy_host()
        env = E.QEnvironment(directory, race=10)
        env.read_entity(7, 1, 0, 2)
        self.assertFalse(any(env.dirty_flags.values()))


# ---------------------------------------------------------------------------
# Missing files and safe defaults
# ---------------------------------------------------------------------------


class MissingFileTests(ScopedTestCase):
    def test_empty_directory_keeps_zero_arrays(self):
        directory = self.scratch("empty")
        env = E.QEnvironment(directory, race=1, allow_missing=True)
        self.assertEqual(set(env.planets), {0})
        self.assertEqual(set(env.ships), {0})
        self.assertTrue(env.warnings)
        self.assertEqual(env.save_host(force=True), [])
        self.assertEqual(list(directory.iterdir()), [])

    def test_missing_directory(self):
        directory = SCRATCH / "does-not-exist"
        env = E.QEnvironment(directory, race=1, allow_missing=True)
        self.assertEqual(set(env.planets), {0})
        with self.assertRaises(H.HostDataError):
            E.QEnvironment(directory, race=1, allow_missing=False)

    @unittest.skipUnless(LEGACY_GAME.is_dir(), "legacy HOST game missing")
    def test_truncated_nextturn(self):
        cases = {
            10: 0,
            18: 0,
            19: 7,
            20: 20,
        }
        for size, expected in cases.items():
            directory = self.scratch("nextturn-%d" % size)
            raw = bytearray(20)
            raw[0x12] = 0x14 if size == 20 else 0x07
            if size == 20:
                raw[0x13] = 0
            (directory / "NEXTTURN.HST").write_bytes(bytes(raw[:size]))
            env = E.QEnvironment(directory, race=1)
            self.assertEqual(env.turn, expected, "size %d" % size)
            # The environment never rewrites NEXTTURN.HST.
            self.assertEqual(
                (directory / "NEXTTURN.HST").read_bytes(), bytes(raw[:size])
            )

    @unittest.skipUnless(LEGACY_GAME.is_dir(), "legacy HOST game missing")
    def test_turn_word_at_offset_18(self):
        directory = self.scratch("nextturn")
        raw = bytearray(20)
        struct.pack_into("<H", raw, 18, 123)
        (directory / "NEXTTURN.HST").write_bytes(raw)
        env = E.QEnvironment(directory, race=1)
        self.assertEqual(env.turn, 123)


# ---------------------------------------------------------------------------
# Runtime snapshot checks (real Q run, optional)
# ---------------------------------------------------------------------------


@unittest.skipUnless(
    LEGACY_GAME.is_dir() and QPLAYER.is_file() and SNAPSHOT.is_file(),
    "runtime snapshot, QPLAYER.Q or legacy game missing",
)
class SnapshotTests(ScopedTestCase):
    def setUp(self):
        self.memory = SNAPSHOT.read_bytes()
        if self.memory[SNAPSHOT_DGROUP + 0x350: SNAPSHOT_DGROUP + 0x354] != b"QSCR":
            self.skipTest("snapshot DGROUP base changed")
        self.directory = self.copy_host()
        # [0xdd] is the first byte of the 5-byte registration code (nonzero
        # when Q.REG was accepted), not a plain 0/1 flag.  The snapshot run had
        # a registration code, so compare the boolean meaning.
        self.env = E.QEnvironment(
            self.directory,
            module_path=QPLAYER,
            race=10,
            race_spec="a",
            registered=True,
        )

    def snapshot(self, offset: int, length: int) -> bytes:
        return self.memory[
            SNAPSHOT_DGROUP + offset:SNAPSHOT_DGROUP + offset + length
        ]

    def test_key_globals(self):
        env = self.env
        self.assertEqual(env.memo_pages, self.snapshot(E.G_MEMO_PAGES, 1)[0])
        self.assertEqual(env.turn, struct.unpack("<H", self.snapshot(E.G_TURN, 2))[0])
        self.assertEqual(env.body_offset, struct.unpack("<I", self.snapshot(E.G_BODY_OFFSET, 4))[0])
        self.assertEqual(env.race, self.snapshot(E.G_RACE, 1)[0])
        self.assertEqual(
            env.globals[E.G_AGGRESSIVE], self.snapshot(E.G_AGGRESSIVE, 1)[0]
        )
        self.assertEqual(
            env.globals[E.G_S_FLAG], self.snapshot(E.G_S_FLAG, 1)[0]
        )
        self.assertEqual(
            bool(env.globals[E.G_REGISTERED]),
            bool(self.snapshot(E.G_REGISTERED, 1)[0]),
        )
        self.assertEqual(
            bytes(env.globals[E.G_SUB_SIZES: E.G_SUB_SIZES + 4]),
            self.snapshot(E.G_SUB_SIZES, 4),
        )
        self.assertEqual(
            bytes(env.globals[E.G_ALLOWED_RACES: E.G_ALLOWED_RACES + 11]),
            self.snapshot(E.G_ALLOWED_RACES, 11),
        )
        self.assertEqual(
            tuple(env.selected_counts),
            struct.unpack("<11B", self.snapshot(E.G_RACE_COUNTS, 11)),
        )

    def test_relation_table_matches(self):
        self.assertEqual(
            self.env.relations, self.snapshot(E.G_RELATIONS, 22)
        )

    def test_race_names_match(self):
        self.assertEqual(
            bytes(self.env.globals[E.G_RACE_NAMES: E.G_RACE_NAMES + 330]),
            self.snapshot(E.G_RACE_NAMES, 330),
        )

    def test_base_split_far_pointers(self):
        low = struct.unpack("<HH", self.snapshot(0x5A, 4))
        high = struct.unpack("<HH", self.snapshot(0x5E, 4))
        first = (low[1] << 4) + low[0]
        second = (high[1] << 4) + high[0]
        self.assertEqual(second - first, 39000)

    def test_memo_last_page_mapping(self):
        # The snapshot's [0x354] = 50 is an inclusive last page: MEMO page 50
        # holds the 50th .QM page (file page index 49) and page 51 (still
        # inside the 65-page allocation) is past the end of the file.
        pointer = struct.unpack("<HH", self.snapshot(0x82, 4))
        memo_base = (pointer[1] << 4) + pointer[0]
        memo = self.memory[memo_base:memo_base + E.MEMO_TOTAL_BYTES]
        qm = H.find_file(LEGACY_GAME, "PLAYER10.QM").read_bytes()
        last = self.env.memo_pages
        self.assertEqual(
            memo[last * 1000:(last + 1) * 1000],
            qm[5 + (last - 1) * 1000:5 + last * 1000],
        )
        self.assertNotEqual(memo[last * 1000:(last + 1) * 1000], bytes(1000))
        self.assertEqual(memo[(last + 1) * 1000:(last + 2) * 1000], bytes(1000))
        hconfig = H.find_file(LEGACY_GAME, "HCONFIG.HST").read_bytes()
        self.assertEqual(memo[:len(hconfig)], hconfig)


if __name__ == "__main__":
    unittest.main()
