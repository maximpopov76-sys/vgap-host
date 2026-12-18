#!/usr/bin/env python3
"""Tests for the legacy HOST codec and differ (hostdata.py).

Real game data is read from the arena/PHost samples when they are present
on this machine; the tests skip instead of failing elsewhere.  All scratch
copies live under ``/tmp/opencode/theq_bridge``.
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
    from . import hostdata as H
except ImportError:  # direct execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hostdata as H  # type: ignore[no-redef]

SCRATCH = Path("/tmp/opencode/theq_bridge")

ARENA_GAME = Path(
    "/mnt/vgap-arena-ram/vgap-arena/"
    "s1001-t50-romulus-r2,5,7,9-10-std/game"
)
LEGACY_GAME = Path("/home/max/DOS_F/PHOST025/MH-001")
Q_OUTPUT = Path("/tmp/opencode/theq_work/vroot/GAME2")


def scratch_dir(name: str) -> Path:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=name + "-", dir=SCRATCH))


class LayoutTests(unittest.TestCase):
    def test_record_sizes(self):
        self.assertEqual(H.RECORD_SIZES["planet"], 85)
        self.assertEqual(H.RECORD_SIZES["base"], 156)
        self.assertEqual(H.RECORD_SIZES["ship"], 107)
        self.assertEqual(H.RECORD_SIZES["mine"], 12)
        self.assertEqual(H.RECORD_SIZES["xyplan"], 6)
        self.assertEqual(H.PLANET_LAYOUT.size, 85)
        self.assertEqual(H.BASE_LAYOUT.size, 156)
        self.assertEqual(H.SHIP_LAYOUT.size, 107)

    def test_known_offsets(self):
        # These are the raw offsets The Q's entity builtins address.
        self.assertEqual(H.PLANET_FIELD_OFFSETS["pNum"], 0)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["Id"], 2)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["fCode"], 4)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["mines"], 7)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["factories"], 9)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["SDI"], 11)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["taxC"], 65)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["taxN"], 67)
        self.assertEqual(H.PLANET_FIELD_OFFSETS["bStarbase"], 83)

        self.assertEqual(H.BASE_FIELD_OFFSETS["ID"], 0)
        self.assertEqual(H.BASE_FIELD_OFFSETS["pNum"], 2)
        self.assertEqual(H.BASE_FIELD_OFFSETS["techH"], 10)
        self.assertEqual(H.BASE_FIELD_OFFSETS["storeE"], 16)
        self.assertEqual(H.BASE_FIELD_OFFSETS["storeE[9]"], 32)
        self.assertEqual(H.BASE_FIELD_OFFSETS["storeH"], 34)
        self.assertEqual(H.BASE_FIELD_OFFSETS["storeW"], 74)
        self.assertEqual(H.BASE_FIELD_OFFSETS["storeT"], 94)
        self.assertEqual(H.BASE_FIELD_OFFSETS["storeTorps"], 114)
        self.assertEqual(H.BASE_FIELD_OFFSETS["makeshipH"], 142)
        self.assertEqual(H.BASE_FIELD_OFFSETS["makeshipFc"], 154)

        self.assertEqual(H.SHIP_FIELD_OFFSETS["ID"], 0)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["pNum"], 2)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["fCode"], 4)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["warp"], 7)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["xWay"], 9)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["yWay"], 11)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["mission"], 33)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["enemy"], 35)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["unplanet"], 87)
        self.assertEqual(H.SHIP_FIELD_OFFSETS["cash"], 105)

    def test_offsets_match_packed_bytes(self):
        for layout, offsets in (
            (H.PLANET_LAYOUT, H.PLANET_FIELD_OFFSETS),
            (H.BASE_LAYOUT, H.BASE_FIELD_OFFSETS),
            (H.SHIP_LAYOUT, H.SHIP_FIELD_OFFSETS),
        ):
            values: list = []
            for spec in layout.fields:
                if spec.is_text:
                    values.append(b"\x00" * spec.element_size)
                else:
                    values.extend([0] * spec.count)
            raw = layout.pack(values)
            for name, offset in offsets.items():
                base = name.split("[")[0]
                if base != name:
                    element = int(name.split("[")[1].rstrip("]"))
                else:
                    element = None
                spec = layout.field(base)
                if spec.is_text:
                    continue
                expected = offset
                actual = layout.offset_of(base, element)
                self.assertEqual(expected, actual, name)
                self.assertLess(actual, len(raw))

    def test_blank_arrays_are_packable(self):
        for file_layout in H.FILE_LAYOUTS.values():
            array = H.RecordArray.blank(file_layout)
            raw = array.to_bytes()
            self.assertEqual(len(raw), file_layout.size)
            if file_layout.header_size:
                self.assertEqual(array.count_word, 500)

    def test_names_match_vgap_host_formats(self):
        # vgap_host/formats.py is the project's reference layout: our
        # independently built field maps must agree with its dataclasses.
        from vgap_host import formats as F

        for layout, dataclass in (
            (H.PLANET_LAYOUT, F.Planet),
            (H.BASE_LAYOUT, F.Base),
            (H.SHIP_LAYOUT, F.Ship),
        ):
            self.assertEqual(
                layout.field_names(),
                list(dataclass.__dataclass_fields__),
                layout.name,
            )


class RoundTripTests(unittest.TestCase):
    def _roundtrip(self, source: Path, names: list[str]) -> None:
        data = H.HostData.load(source)
        target = scratch_dir("roundtrip")
        try:
            data.save(target)
            for name in names:
                original = H.find_file(source, name)
                written = H.find_file(target, name)
                self.assertIsNotNone(original, name)
                self.assertIsNotNone(written, name)
                self.assertEqual(
                    original.read_bytes(),
                    written.read_bytes(),
                    f"{name} did not round-trip byte for byte",
                )
        finally:
            shutil.rmtree(target, ignore_errors=True)

    @unittest.skipUnless(ARENA_GAME.is_dir(), "arena game directory missing")
    def test_arena_game_roundtrip(self):
        self._roundtrip(
            ARENA_GAME,
            [
                "pdata.hst", "bdata.hst", "ship.hst", "mines.hst",
                "xyplan.dat", "hullspec.dat", "engspec.dat", "beamspec.dat",
                "torpspec.dat", "truehull.dat", "race.nm", "planet.nm",
                "grey.hst", "hconfig.hst", "nextturn.hst",
                "mess.old", "messpnt.old",
            ],
        )

    @unittest.skipUnless(ARENA_GAME.is_dir(), "arena game directory missing")
    def test_spec_records(self):
        data = H.HostData.load(ARENA_GAME)
        hulls = data.spec_records("HULLSPEC.DAT")
        self.assertEqual(len(hulls), 105)
        self.assertEqual(len(hulls[0]), 60)
        engines = data.spec_records("ENGSPEC.DAT")
        self.assertEqual(len(engines), 9)
        self.assertEqual(len(engines[0]), 66)
        self.assertEqual(len(data.truehull()), 440)

    @unittest.skipUnless(LEGACY_GAME.is_dir(), "legacy HOST game missing")
    def test_legacy_headers_and_roundtrip(self):
        data = H.HostData.load(LEGACY_GAME)
        # Old HOST files carry a zero count word; BDATA ends with the turn.
        self.assertEqual(data.planets.count_word, 0)
        self.assertEqual(data.bases.count_word, 0)
        self.assertEqual(data.ships.count_word, 0)
        self.assertEqual(data.bases.trailer, struct.pack("<H", 20))
        self._roundtrip(
            LEGACY_GAME,
            [
                "PDATA.HST", "BDATA.HST", "SHIP.HST", "MINES.HST",
                "XYPLAN.DAT", "RACE.NM", "GREY.HST", "HCONFIG.HST",
                "NEXTTURN.HST", "mess.old", "messpnt.old",
            ],
        )

    @unittest.skipUnless(Q_OUTPUT.is_dir(), "The Q output sample missing")
    def test_q_output_roundtrip(self):
        # GAME2 uses XYPLAN.HST and carries MESS.TMP/MESSPNT.TMP: both the
        # legacy XY alias and the message bytes must survive a save.
        self._roundtrip(
            Q_OUTPUT,
            [
                "PDATA.HST", "BDATA.HST", "SHIP.HST", "MINES.HST",
                "XYPLAN.HST", "MESS.TMP", "MESSPNT.TMP",
            ],
        )

    @unittest.skipUnless(ARENA_GAME.is_dir(), "arena game directory missing")
    def test_names_and_turn(self):
        data = H.HostData.load(ARENA_GAME)
        self.assertEqual(len(data.race_names), 11)
        self.assertEqual(data.race_names[0], "Fed")
        self.assertEqual(data.race_names[9], "Rebel")
        self.assertEqual(len(data.planet_names), 500)
        self.assertGreater(data.turn_number(), 0)

    @unittest.skipUnless(ARENA_GAME.is_dir(), "arena game directory missing")
    def test_xyplan_and_planet_lookup(self):
        data = H.HostData.load(ARENA_GAME)
        x = data.field("xyplan", 0, "x")
        y = data.field("xyplan", 0, "y")
        self.assertEqual(data.planet_at(x, y), 0)


class DiffTests(unittest.TestCase):
    @unittest.skipUnless(
        LEGACY_GAME.is_dir() and Q_OUTPUT.is_dir(),
        "The Q output sample missing",
    )
    def test_real_q_output_diff(self):
        base = H.HostData.load(LEGACY_GAME)
        q = H.HostData.load(Q_OUTPUT)
        diff = base.diff(q)

        def find(entity: str, record_id: int, name: str):
            for change in diff.entity(entity):
                if change.record_id == record_id and change.field == name:
                    return change
            return None

        factories = find("planet", 195, "factories")
        self.assertIsNotNone(factories)
        self.assertEqual((factories.old, factories.new), (288, 309))
        self.assertEqual(factories.offset, H.PLANET_FIELD_OFFSETS["factories"])

        store = find("base", 195, "storeE[9]")
        self.assertIsNotNone(store)
        self.assertEqual((store.old, store.new), (0, 1))
        self.assertEqual(store.offset, H.BASE_FIELD_OFFSETS["storeE[9]"])

        waypoint = find("ship", 39, "xWay")
        self.assertIsNotNone(waypoint)
        self.assertEqual((waypoint.old, waypoint.new), (0, 61))

        # Q zeroes factories on planets it does not own: the diff must see
        # it (the bridge filters it), so this guards the raw layer.
        unowned = find("planet", 61, "factories")
        self.assertIsNotNone(unowned)
        self.assertEqual((unowned.old, unowned.new), (5, 0))

    @unittest.skipUnless(
        LEGACY_GAME.is_dir() and Q_OUTPUT.is_dir(),
        "The Q output sample missing",
    )
    def test_diff_summary_and_copy(self):
        base = H.HostData.load(LEGACY_GAME)
        q = H.HostData.load(Q_OUTPUT)
        diff = base.diff(q)
        self.assertTrue(diff)
        self.assertIn("planet:", diff.summary())
        clone = base.copy()
        self.assertFalse(base.diff(clone))
        clone.set_field("planet", 194, "factories", 999)
        self.assertTrue(base.diff(clone))

    @unittest.skipUnless(
        LEGACY_GAME.is_dir() and Q_OUTPUT.is_dir(),
        "The Q output sample missing",
    )
    def test_messages_from_q_output(self):
        messages = H.read_messages(Q_OUTPUT)
        self.assertEqual(len(messages), 10)
        self.assertEqual(
            [message.recipient for message in messages],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 11],
        )
        first = messages[0]
        self.assertTrue(first.text.startswith("(-r1000)<<< Sub Space"))
        self.assertTrue(first.body.startswith("In the interests"))


if __name__ == "__main__":
    unittest.main()
