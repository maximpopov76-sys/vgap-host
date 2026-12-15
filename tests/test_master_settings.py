"""Tests for persistent master settings (``config/master.json``)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_host import formats as F
from vgap_host import master_settings
from vgap_host.master import DEFAULT_HOMEWORLDS, create_universe, validate_homes


class MasterSettingsFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vgap_master_")
        self.base = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"VGAP_WORKSPACE_FILE": str(self.base / "workspace.json")},
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_defaults_when_file_is_missing(self) -> None:
        settings = master_settings.load_master_settings()
        self.assertEqual(settings["seed"], 1)
        self.assertEqual(settings["races"], 11)
        self.assertEqual(settings["planets_per_race"], 5)
        self.assertEqual(settings["homes"], DEFAULT_HOMEWORLDS)

    def test_save_load_roundtrip(self) -> None:
        payload = {
            "seed": 7,
            "races": 5,
            "planets_per_race": 3,
            "homes": list(range(1, 12)),
        }
        self.assertEqual(master_settings.save_master_settings(payload), payload)
        path = self.base / "master.json"
        self.assertTrue(path.exists())
        self.assertEqual(master_settings.load_master_settings(), payload)

    def test_file_follows_workspace_file(self) -> None:
        self.assertEqual(
            master_settings.master_settings_file(),
            (self.base / "master.json").resolve(),
        )

    def test_file_env_override(self) -> None:
        custom = self.base / "elsewhere" / "settings.json"
        with mock.patch.dict(
            os.environ, {"VGAP_MASTER_SETTINGS_FILE": str(custom)}
        ):
            self.assertEqual(
                master_settings.master_settings_file(), custom.resolve()
            )

    def test_corrupt_file_falls_back_to_defaults(self) -> None:
        path = self.base / "master.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(
            master_settings.load_master_settings(),
            master_settings.default_settings(),
        )
        path.write_text(json.dumps({"homes": [1, 2]}), encoding="utf-8")
        self.assertEqual(
            master_settings.load_master_settings(),
            master_settings.default_settings(),
        )


class ValidateMasterSettingsTests(unittest.TestCase):
    def valid(self) -> dict:
        return {
            "seed": 42,
            "races": 11,
            "planets_per_race": 5,
            "homes": list(DEFAULT_HOMEWORLDS),
        }

    def test_valid_payload(self) -> None:
        self.assertEqual(
            master_settings.validate_master_settings(self.valid()), self.valid()
        )

    def test_partial_payload_uses_defaults(self) -> None:
        result = master_settings.validate_master_settings({"seed": 9})
        self.assertEqual(result["seed"], 9)
        self.assertEqual(result["homes"], DEFAULT_HOMEWORLDS)

    def test_rejects_wrong_home_count(self) -> None:
        for homes in ([], list(range(1, 11)), list(range(1, 13))):
            with self.assertRaises(ValueError):
                master_settings.validate_master_settings(
                    {**self.valid(), "homes": homes}
                )

    def test_rejects_duplicate_homes(self) -> None:
        homes = list(DEFAULT_HOMEWORLDS)
        homes[1] = homes[0]
        with self.assertRaises(ValueError) as ctx:
            master_settings.validate_master_settings(
                {**self.valid(), "homes": homes}
            )
        self.assertIn("повтор", str(ctx.exception))

    def test_rejects_out_of_range_homes(self) -> None:
        for bad in (0, 501, -1):
            homes = list(DEFAULT_HOMEWORLDS)
            homes[0] = bad
            with self.assertRaises(ValueError):
                master_settings.validate_master_settings(
                    {**self.valid(), "homes": homes}
                )

    def test_rejects_non_integer_values(self) -> None:
        for payload in (
            {**self.valid(), "seed": "1"},
            {**self.valid(), "races": True},
            {**self.valid(), "homes": ["1"] + list(DEFAULT_HOMEWORLDS[1:])},
        ):
            with self.assertRaises(ValueError):
                master_settings.validate_master_settings(payload)


class CreateUniverseHomesTests(unittest.TestCase):
    def test_custom_homes_are_used(self) -> None:
        custom = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110]
        self.assertEqual(validate_homes(custom), custom)
        with tempfile.TemporaryDirectory(prefix="vgap_homes_") as tmp:
            info = create_universe(Path(tmp) / "game", seed=3, homes=custom)
            self.assertEqual(info.homes, custom)
            planets = F.read_planet_file(Path(tmp) / "game" / "pdata.hst")
            for race, home in enumerate(custom, start=1):
                self.assertEqual(planets[home - 1].pNum, race)

    def test_invalid_homes_are_rejected_before_writing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="vgap_homes_") as tmp:
            target = Path(tmp) / "game"
            for bad in (
                [1] * 11,
                list(range(1, 11)),
                [0] + list(range(2, 12)),
                [1, 2, 3],
            ):
                with self.assertRaises(ValueError):
                    create_universe(target, homes=bad)
                self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
