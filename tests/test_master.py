"""Tests for universe mastering, especially native governments."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from vgap_host import formats as F
from vgap_host.master import NATIVE_GOV_WEIGHTS, create_universe
from vgap_host.validate import validate_game

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "specs"
SHIP_DAT_FILES = (
    "HULLSPEC.DAT",
    "ENGSPEC.DAT",
    "BEAMSPEC.DAT",
    "TORPSPEC.DAT",
    "TRUEHULL.DAT",
)
GAME_DAT_NAMES = tuple(name.lower() for name in SHIP_DAT_FILES)


class NativeGovernmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_master_")
        cls.game = Path(cls._tmp.name) / "game"
        create_universe(cls.game, seed=42, force=True)
        cls.planets = F.read_planet_file(cls.game / "pdata.hst")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_weights_cover_governments_1_to_9(self) -> None:
        self.assertEqual(len(NATIVE_GOV_WEIGHTS), 9)

    def test_native_planets_have_government_and_species(self) -> None:
        with_natives = [p for p in self.planets if p.native > 0]
        without_natives = [p for p in self.planets if p.native == 0]
        self.assertTrue(with_natives)
        self.assertTrue(without_natives)
        for planet in with_natives:
            self.assertGreaterEqual(planet.SPI, 1, planet.Id)
            self.assertLessEqual(planet.SPI, 9, planet.Id)
            self.assertGreaterEqual(planet.species, 1, planet.Id)
            self.assertLessEqual(planet.species, 9, planet.Id)
        for planet in without_natives:
            self.assertEqual(planet.SPI, 0, planet.Id)
            self.assertEqual(planet.species, 0, planet.Id)

    def test_government_distribution_is_weighted(self) -> None:
        governments = [p.SPI for p in self.planets if p.native > 0]
        # Not all natives get the same government.
        self.assertGreater(len(set(governments)), 1)
        counts = {gov: governments.count(gov) for gov in range(1, 10)}
        # The extremes 1 and 9 have half the weight of 2..8, so together they
        # must be clearly rarer than the seven middle governments.
        self.assertLess(
            counts[1] + counts[9],
            sum(counts[gov] for gov in range(2, 9)),
        )

    def test_validator_flags_natives_without_government(self) -> None:
        planets = [F.Planet.unpack(p.pack()) for p in self.planets]
        native = next(p for p in planets if p.native > 0)
        native.SPI = 0
        with tempfile.TemporaryDirectory(prefix="vgap_master_bad_") as tmp:
            game = Path(tmp) / "game"
            game.mkdir()
            F.write_planet_file(game / "pdata.hst", planets)
            check = validate_game(game)
        self.assertFalse(check.ok)
        self.assertTrue(
            any("has natives but government 0" in problem for problem in check.problems),
            check.problems,
        )


class ShipListMasterTests(unittest.TestCase):
    """Ship-list integration in ``create_universe``.

    Packages are built in temporary directories from ``assets/specs``; the
    tests never depend on the runtime ``shiplists/`` library or DOS_F.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vgap_master_sl_")
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "shiplists"
        self.root.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_package(self, name: str = "demo") -> Path:
        package = self.root / name
        package.mkdir()
        for filename in SHIP_DAT_FILES:
            shutil.copy2(ASSETS / filename, package / filename)
        (package / "shiplist.txt").write_text(
            "% HULLFUNC\nInit = Default\n", encoding="utf-8"
        )
        (package / "pconfig.src").write_text(
            "% PHOST\nGameName = Test Package\n", encoding="utf-8"
        )
        # Must never be installed: the map section owns xyplan.dat.
        (package / "XYPLAN.DAT").write_bytes(b"\x99" * 3000)
        (package / "shiplist.json").write_text(
            json.dumps(
                {
                    "format": 1,
                    "id": name,
                    "name": "Demo Package",
                    "version": "9.9",
                }
            ),
            encoding="utf-8",
        )
        return package

    def test_universe_with_package_installs_its_files(self) -> None:
        package = self.make_package()
        game = self.tmp / "game"

        create_universe(
            game, seed=7, shiplist="demo", shiplists_root=self.root, force=True
        )

        for name in GAME_DAT_NAMES:
            self.assertTrue((game / name).is_file(), name)
        # TRUEHULL is truncated to the 11*20 hull table.
        self.assertEqual((game / "truehull.dat").stat().st_size, 440)
        self.assertEqual(
            (game / "truehull.dat").read_bytes(),
            (package / "TRUEHULL.DAT").read_bytes()[:440],
        )
        # The package pconfig.src wins over the built-in PHost default.
        self.assertIn(
            "Test Package",
            (game / "pconfig.src").read_text(encoding="utf-8", errors="replace"),
        )
        self.assertTrue((game / "shiplist.txt").is_file())
        # Dead ``shiplist/`` subdirectory is no longer copied; config stays.
        self.assertFalse((game / "shiplist").exists())
        self.assertTrue((game / "config").is_dir())
        # The package XYPLAN.DAT is ignored in favour of assets/specs.
        xyplan = (game / "xyplan.dat").read_bytes()
        self.assertNotEqual(xyplan, b"\x99" * 3000)
        self.assertEqual(xyplan, (ASSETS / "XYPLAN.DAT").read_bytes())

        marker = json.loads(
            (game / ".vgap-game.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            marker["shiplist"],
            {"id": "demo", "name": "Demo Package", "version": "9.9"},
        )

    def test_universe_without_package_uses_standard_files(self) -> None:
        game = self.tmp / "plain"

        create_universe(game, seed=7, force=True)

        marker = json.loads(
            (game / ".vgap-game.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("shiplist", marker)
        for filename in SHIP_DAT_FILES:
            self.assertEqual(
                (game / filename.lower()).read_bytes(),
                (ASSETS / filename).read_bytes(),
                filename,
            )
        self.assertFalse((game / "shiplist").exists())

    def test_unknown_or_invalid_shiplist_raises_value_error(self) -> None:
        game = self.tmp / "bad-game"

        with self.assertRaises(ValueError):
            create_universe(game, shiplist="missing", shiplists_root=self.root)
        self.assertFalse(game.exists())

        broken = self.root / "broken"
        broken.mkdir()
        shutil.copy2(ASSETS / "TRUEHULL.DAT", broken / "TRUEHULL.DAT")
        with self.assertRaises(ValueError):
            create_universe(game, shiplist="broken", shiplists_root=self.root)
        self.assertFalse(game.exists())


if __name__ == "__main__":
    unittest.main()
