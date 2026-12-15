"""Tests for the ship-list library (``vgap_host.shiplists``).

All packages are built in temporary directories from the always-present
``assets/specs`` files; nothing here depends on ``shiplists/`` or DOS_F.
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_host import shiplists

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "specs"
DAT_FILES = (
    "HULLSPEC.DAT",
    "ENGSPEC.DAT",
    "BEAMSPEC.DAT",
    "TORPSPEC.DAT",
    "TRUEHULL.DAT",
)


class ShipListTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vgap_shiplists_")
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "shiplists"
        self.root.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_package(self, name: str = "demo") -> Path:
        package = self.root / name
        package.mkdir()
        for filename in DAT_FILES:
            shutil.copy2(ASSETS / filename, package / filename)
        return package

    def truehull(self) -> bytes:
        return (ASSETS / "TRUEHULL.DAT").read_bytes()


class LibraryTests(ShipListTestCase):
    def test_list_sorts_by_name_then_id(self) -> None:
        b = self.make_package("b-pkg")
        a = self.make_package("a-pkg")
        self.make_package("c-pkg")  # no metadata: name == id
        (self.root / "empty").mkdir()  # not a package
        shiplists.write_metadata(a, {"name": "Zeta"})
        shiplists.write_metadata(b, {"name": "Alpha"})

        infos = shiplists.list_shiplists(self.root)

        self.assertEqual([info.id for info in infos], ["b-pkg", "c-pkg", "a-pkg"])
        self.assertEqual(infos[0].name, "Alpha")
        self.assertEqual(infos[1].name, "c-pkg")
        self.assertTrue(all(info.valid for info in infos))

    def test_get_shiplist_reads_metadata(self) -> None:
        package = self.make_package("demo")
        shiplists.write_metadata(
            package,
            {
                "format": 1,
                "id": "demo",
                "name": "Demo list",
                "version": "1.2",
                "author": "Tester",
                "era": "PHost 4",
                "description": "desc",
                "source": "unit-test",
                "combat": "alternative",
            },
        )

        info = shiplists.get_shiplist("demo", self.root)

        self.assertEqual(info.id, "demo")
        self.assertEqual(info.name, "Demo list")
        self.assertEqual(info.version, "1.2")
        self.assertEqual(info.author, "Tester")
        self.assertEqual(info.era, "PHost 4")
        self.assertEqual(info.description, "desc")
        self.assertEqual(info.source, "unit-test")
        self.assertEqual(info.combat, "alternative")
        self.assertEqual(info.path, package.resolve())
        self.assertIn("HULLSPEC.DAT", info.files)

    def test_get_shiplist_rejects_traversal_and_absolute_paths(self) -> None:
        self.make_package("demo")
        for bad in ("../x", "/etc", "a/../b", "A-PKG", ".hidden", "x\\y", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    shiplists.get_shiplist(bad, self.root)

    def test_get_shiplist_rejects_symlink_outside_root(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        shutil.copy2(ASSETS / "HULLSPEC.DAT", outside / "HULLSPEC.DAT")
        (self.root / "sneaky").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            shiplists.get_shiplist("sneaky", self.root)

    def test_get_shiplist_missing(self) -> None:
        with self.assertRaises(ValueError):
            shiplists.get_shiplist("missing", self.root)

    def test_shiplists_root_uses_workspace_override(self) -> None:
        with mock.patch.dict(os.environ, {"VGAP_SHIPLISTS_DIR": str(self.root)}):
            self.assertEqual(shiplists.shiplists_root(), self.root.resolve())


class ValidationTests(ShipListTestCase):
    def test_valid_package(self) -> None:
        errors, warnings = shiplists.validate_package(self.make_package())
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_missing_required_file(self) -> None:
        package = self.make_package()
        (package / "HULLSPEC.DAT").unlink()
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("hullspec.dat" in e for e in errors), errors)

    def test_wrong_required_size(self) -> None:
        package = self.make_package()
        (package / "ENGSPEC.DAT").write_bytes(b"\x00" * 10)
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("engspec.dat" in e for e in errors), errors)

    def test_truehull_940_is_only_a_warning(self) -> None:
        package = self.make_package()
        (package / "TRUEHULL.DAT").write_bytes(self.truehull() + b"\x00" * 500)
        errors, warnings = shiplists.validate_package(package)
        self.assertEqual(errors, [])
        self.assertTrue(any("truehull.dat" in w for w in warnings), warnings)

    def test_truehull_value_out_of_range_is_an_error(self) -> None:
        package = self.make_package()
        data = bytearray(self.truehull()[:440])
        struct.pack_into("<H", data, 0, 200)
        (package / "TRUEHULL.DAT").write_bytes(bytes(data))
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("truehull.dat" in e for e in errors), errors)

    def test_truehull_too_short(self) -> None:
        package = self.make_package()
        (package / "TRUEHULL.DAT").write_bytes(self.truehull()[:100])
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("truehull.dat" in e for e in errors), errors)

    def test_empty_race_block_warns(self) -> None:
        package = self.make_package()
        data = bytearray(self.truehull()[:440])
        data[0:40] = b"\x00" * 40  # race 1 has no hulls
        (package / "TRUEHULL.DAT").write_bytes(bytes(data))
        _, warnings = shiplists.validate_package(package)
        self.assertTrue(any("расы 1" in w for w in warnings), warnings)

    def test_race_nm_size(self) -> None:
        package = self.make_package()
        (package / "RACE.NM").write_bytes(b"x" * 10)
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("race.nm" in e for e in errors), errors)

    def test_shiplist_without_sections(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_text("Hull = 1\n", encoding="utf-8")
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("%-секции" in e for e in errors), errors)

    def test_shiplist_init_clear_warns(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_text(
            "% HULLFUNC\nInit = Clear\n", encoding="utf-8"
        )
        errors, warnings = shiplists.validate_package(package)
        self.assertEqual(errors, [])
        self.assertTrue(any("Clear" in w for w in warnings), warnings)
        self.assertTrue(any("% PHOST" in w for w in warnings), warnings)

    def test_shiplist_hullfunc_without_init_warns(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_text(
            "% PHOST\n% HULLFUNC\nHull = 1\nFunction = 16\n",
            encoding="utf-8",
        )
        _, warnings = shiplists.validate_package(package)
        self.assertTrue(any("Init" in w for w in warnings), warnings)

    def test_hullfunc_ranges(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_text(
            "Init = Default\nHull = 200\nFunction = 99999\n",
            encoding="utf-8",
        )
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("Hull = 200" in e for e in errors), errors)
        self.assertTrue(any("Function = 99999" in e for e in errors), errors)

    def test_hullfunc_action_before_hull_and_function(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_text(
            "RacesAllowed = +\nHull = 1\nPlayersAllowed = 1\n",
            encoding="utf-8",
        )
        errors, _ = shiplists.validate_package(package)
        self.assertTrue(any("Racesallowed" in e for e in errors), errors)
        self.assertTrue(any("Playersallowed" in e for e in errors), errors)

    def test_pconfig_warnings(self) -> None:
        package = self.make_package()
        (package / "pconfig.src").write_text(
            "% PHOST\n"
            "AllowIncompatibleConfiguration = Yes\n"
            "MapTruehullByPlayerRace = Yes\n"
            "PlayerRace = 1,2,12\n",
            encoding="utf-8",
        )
        _, warnings = shiplists.validate_package(package)
        self.assertTrue(
            any("AllowIncompatibleConfiguration" in w for w in warnings), warnings
        )
        self.assertTrue(
            any("MapTruehullByPlayerRace" in w for w in warnings), warnings
        )
        self.assertTrue(any("PlayerRace = 12" in w for w in warnings), warnings)

    def test_ignored_files_warn(self) -> None:
        package = self.make_package()
        for name in ("XYPLAN.DAT", "HCONFIG.HST", "PATH.DAT", "HULLFUNC.DAT"):
            (package / name).write_bytes(b"x")
        _, warnings = shiplists.validate_package(package)
        for name in ("XYPLAN.DAT", "HCONFIG.HST", "PATH.DAT", "HULLFUNC.DAT"):
            self.assertTrue(any(name in w for w in warnings), (name, warnings))


class ClientHullfuncTests(ShipListTestCase):
    def test_from_hullfunc_file_removes_level_and_keeps_encoding(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_bytes(
            "# Комментарий\n"
            "Init = Default\n"
            "Hull = 1\n"
            "Function = 16\n"
            "Level = 3\n"
            "RacesAllowed = +\n".encode("cp1251")
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertNotIn(b"Level", data)
        self.assertIn("Комментарий".encode("cp1251"), data)
        self.assertIn(b"RacesAllowed = +", data)

    def test_dos_line_endings_are_normalised(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_bytes(
            b"Init = Default\r\n"
            b"Hull = *\r\n"
            b"Function = 14\r\n"
            b"RacesAllowed = +\r\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertNotIn(b"\r", data)
        self.assertNotIn(b"Hull = *", data)
        self.assertIn(b"Hull = 1\n", data)
        self.assertIn(b"Hull = 105\n", data)

    def test_shiplist_section_dos_line_endings_are_normalised(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_bytes(
            b"% HULLFUNC\r\n"
            b"Hull = *\r\n"
            b"Function = 14\r\n"
            b"% OTHER\r\n"
            b"Foo = Bar\r\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertNotIn(b"\r", data)
        self.assertNotIn(b"Hull = *", data)
        self.assertIn(b"Hull = 105\n", data)
        self.assertNotIn(b"Foo = Bar", data)

    def test_wildcard_expands_to_every_hull(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_bytes(
            b"Function = 14\n"
            b"Hull = *\n"
            b"RacesAllowed = +\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertNotIn(b"Hull = *", data)
        self.assertEqual(data.count(b"Hull = "), 105)
        self.assertEqual(data.count(b"RacesAllowed = +"), 105)
        self.assertIn(b"Hull = 1\n", data)
        self.assertIn(b"Hull = 105\n", data)

    def test_wildcard_keeps_comments_and_later_blocks(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_bytes(
            b"# header\n"
            b"Function = 14\n"
            b"  Hull = *   # every hull\n"
            b"    RacesAllowed = +1\n"
            b"\n"
            b"# after wildcard\n"
            b"Function = 7\n"
            b"  Hull = 5\n"
            b"    RacesAllowed = +\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertIn(b"# header\n", data)
        self.assertIn(b"# after wildcard\n", data)
        self.assertIn(b"# every hull\n", data)
        self.assertEqual(data.count(b"RacesAllowed = +1"), 105)
        self.assertIn(
            b"Function = 7\n  Hull = 5\n    RacesAllowed = +\n", data
        )

    def test_multiple_wildcards_expand(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_bytes(
            b"Function = 14\nHull = *\nRacesAllowed = +\n"
            b"Function = 16\nHull = *\nRacesAllowed = +2\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertEqual(data.count(b"Hull = "), 210)
        self.assertEqual(data.count(b"RacesAllowed = +\n"), 105)
        self.assertEqual(data.count(b"RacesAllowed = +2\n"), 105)

    def test_wildcard_expansion_is_idempotent(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_bytes(
            b"Function = 14\nHull = *\nRacesAllowed = +\n"
        )
        first = shiplists.client_hullfunc_bytes(package)
        self.assertIsNotNone(first)
        assert first is not None
        (package / "hullfunc.txt").write_bytes(first)

        self.assertEqual(shiplists.client_hullfunc_bytes(package), first)

    def test_without_wildcard_is_unchanged(self) -> None:
        package = self.make_package()
        source = (
            b"# comment\n"
            b"Function = 7\n"
            b"Hull = 5\n"
            b"RacesAllowed = +\n"
            b"Hull = 1,2,3\n"
            b"RacesAllowed = +2\n"
        )
        (package / "hullfunc.txt").write_bytes(source)

        self.assertEqual(shiplists.client_hullfunc_bytes(package), source)

    def test_hull_count_comes_from_hullspec(self) -> None:
        package = self.make_package()
        (package / "HULLSPEC.DAT").write_bytes(b"\x00" * (7 * 60))
        (package / "hullfunc.txt").write_bytes(
            b"Hull = *\nRacesAllowed = +\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertEqual(data.count(b"Hull = "), 7)
        self.assertIn(b"Hull = 7\n", data)
        self.assertNotIn(b"Hull = 8\n", data)

    def test_missing_hullspec_defaults_to_105(self) -> None:
        package = self.make_package()
        (package / "HULLSPEC.DAT").unlink()
        (package / "hullfunc.txt").write_bytes(
            b"Hull = *\nRacesAllowed = +\n"
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertEqual(data.count(b"Hull = "), 105)

    def test_from_shiplist_section(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_text(
            "% PHOST\n"
            "AllowAlternativeCombat = Yes\n"
            "% HULLFUNC\n"
            "Init = Default\n"
            "Hull = 1\n"
            "Function = 16\n"
            "level = 9\n"
            "RacesAllowed = +\n"
            "% OTHER\n"
            "Foo = Bar\n",
            encoding="utf-8",
        )

        data = shiplists.client_hullfunc_bytes(package)

        self.assertIsNotNone(data)
        assert data is not None
        self.assertTrue(data.startswith(b"Init = Default"))
        self.assertNotIn(b"level", data.lower())
        self.assertNotIn(b"% HULLFUNC", data)
        self.assertNotIn(b"Foo = Bar", data)

    def test_hullfunc_file_wins_over_shiplist(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_text("Hull = 1\n", encoding="utf-8")
        (package / "shiplist.txt").write_text(
            "% HULLFUNC\nHull = 2\n", encoding="utf-8"
        )
        self.assertEqual(shiplists.client_hullfunc_bytes(package), b"Hull = 1\n")

    def test_empty_result_is_none(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_text("Level = 1\n\n", encoding="utf-8")
        self.assertIsNone(shiplists.client_hullfunc_bytes(package))

    def test_no_hullfunc_source(self) -> None:
        self.assertIsNone(shiplists.client_hullfunc_bytes(self.make_package()))


class InstallTests(ShipListTestCase):
    def _rich_package(self) -> Path:
        package = self.make_package()
        (package / "RACE.NM").write_bytes((ASSETS / "RACE.NM").read_bytes())
        (package / "PLANET.NM").write_bytes((ASSETS / "PLANET.NM").read_bytes())
        (package / "pconfig.src").write_text("% PHOST\n", encoding="utf-8")
        (package / "XYPLAN.DAT").write_bytes((ASSETS / "XYPLAN.DAT").read_bytes())
        (package / "TRUEHULL.DAT").write_bytes(self.truehull() + b"\x00" * 500)
        (package / "shiplist.txt").write_text(
            "% PHOST\n"
            "% HULLFUNC\n"
            "Init = Default\n"
            "Hull = 1\n"
            "Function = 16\n"
            "Level = 2\n"
            "RacesAllowed = +\n",
            encoding="utf-8",
        )
        return package

    def test_install_copies_and_normalises(self) -> None:
        package = self._rich_package()
        game = self.tmp / "game"

        manifest = shiplists.install_shiplist(package, game)

        for name in (
            "hullspec.dat",
            "engspec.dat",
            "beamspec.dat",
            "torpspec.dat",
            "truehull.dat",
            "race.nm",
            "planet.nm",
            "shiplist.txt",
            "pconfig.src",
            "hullfunc.txt",
        ):
            self.assertTrue((game / name).is_file(), name)
        self.assertEqual(len((game / "truehull.dat").read_bytes()), 440)
        self.assertFalse((game / "xyplan.dat").exists())
        self.assertTrue(manifest["hullfunc_for_client"])
        self.assertTrue(
            any("XYPLAN.DAT" in warning for warning in manifest["warnings"]),
            manifest["warnings"],
        )
        self.assertNotIn("Level", (game / "hullfunc.txt").read_text())
        self.assertEqual((game / "pconfig.src").read_text(), "% PHOST\n")

    def test_install_accepts_info_id_and_path(self) -> None:
        self.make_package("demo")
        info = shiplists.get_shiplist("demo", self.root)
        with mock.patch.dict(os.environ, {"VGAP_SHIPLISTS_DIR": str(self.root)}):
            by_id = shiplists.install_shiplist("demo", self.tmp / "by-id")
        by_info = shiplists.install_shiplist(info, self.tmp / "by-info")
        by_path = shiplists.install_shiplist(
            self.root / "demo", self.tmp / "by-path"
        )
        self.assertEqual(by_id["files"], by_info["files"])
        self.assertEqual(by_id["files"], by_path["files"])

    def test_install_hullfunc_only_package(self) -> None:
        package = self.make_package()
        (package / "hullfunc.txt").write_text("Init = Default\n", encoding="utf-8")
        manifest = shiplists.install_shiplist(package, self.tmp / "game")
        self.assertTrue((self.tmp / "game" / "hullfunc.txt").is_file())
        self.assertFalse((self.tmp / "game" / "shiplist.txt").exists())
        self.assertTrue(manifest["hullfunc_for_client"])

    def test_install_keeps_hullfunc_when_shiplist_also_present(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_text(
            "% PHOST\n"
            "% HULLFUNC\n"
            "Init = Default\n"
            "Hull = 1\n"
            "Function = 16\n"
            "RacesAllowed = +\n",
            encoding="utf-8",
        )
        (package / "hullfunc.txt").write_text(
            "Init = Default\n"
            "Hull = 2\n"
            "Function = 7\n"
            "Level = 3\n"
            "RacesAllowed = +\n",
            encoding="utf-8",
        )

        game = self.tmp / "game"
        manifest = shiplists.install_shiplist(package, game)

        self.assertTrue((game / "shiplist.txt").is_file())
        self.assertTrue((game / "hullfunc.txt").is_file())
        self.assertIn("hullfunc.txt", manifest["files"])
        self.assertTrue(manifest["hullfunc_for_client"])
        hullfunc = (game / "hullfunc.txt").read_text(encoding="utf-8")
        self.assertIn("Hull = 2", hullfunc)
        self.assertNotIn("Level", hullfunc)

    def test_install_shiplist_without_hullfunc_section_creates_no_hullfunc(self) -> None:
        package = self.make_package()
        (package / "shiplist.txt").write_text(
            "% PHOST\nAllowAlternativeCombat = Yes\n", encoding="utf-8"
        )

        game = self.tmp / "game"
        manifest = shiplists.install_shiplist(package, game)

        self.assertTrue((game / "shiplist.txt").is_file())
        self.assertFalse((game / "hullfunc.txt").exists())
        self.assertNotIn("hullfunc.txt", manifest["files"])
        self.assertFalse(manifest["hullfunc_for_client"])

    def test_install_missing_package(self) -> None:
        with self.assertRaises(ValueError):
            shiplists.install_shiplist(self.tmp / "nope", self.tmp / "game")


class MetadataTests(ShipListTestCase):
    def test_roundtrip_and_missing(self) -> None:
        package = self.make_package()
        self.assertEqual(shiplists.read_metadata(package), {})
        data = {"format": 1, "id": "demo", "name": "Демо"}
        written = shiplists.write_metadata(package, data)
        self.assertEqual(written, package / "shiplist.json")
        self.assertEqual(shiplists.read_metadata(package), data)
        self.assertEqual(shiplists.read_metadata(written), data)
        stored = json.loads(written.read_text(encoding="utf-8"))
        self.assertEqual(stored, data)

    def test_broken_json_is_empty(self) -> None:
        package = self.make_package()
        (package / "shiplist.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(shiplists.read_metadata(package), {})


if __name__ == "__main__":
    unittest.main()
