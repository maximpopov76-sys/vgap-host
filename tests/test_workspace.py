"""Tests for workspace settings (``config/workspace.json``)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_host import workspace


class WorkspaceSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vgap_workspace_")
        self.base = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "VGAP_WORKSPACE_FILE": str(self.base / "workspace.json"),
                "VGAP_GAMES_DIR": str(self.base / "games"),
                "VGAP_CLIENTS_DIR": str(self.base / "clients"),
            },
            clear=False,
        )
        self._env.start()
        for name in ("VGAP_MAPS_DIR", "VPA_BIN", "VPA_DIR", "VGAP_SHIPLISTS_DIR"):
            os.environ.pop(name, None)

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_maps_root_defaults_to_none(self) -> None:
        self.assertIsNone(workspace.load_workspace().maps_root)

    def test_maps_root_env_override(self) -> None:
        maps = self.base / "maps-env"
        with mock.patch.dict(os.environ, {"VGAP_MAPS_DIR": str(maps)}):
            self.assertEqual(workspace.load_workspace().maps_root, maps.resolve())

    def test_maps_root_save_load_roundtrip(self) -> None:
        maps = self.base / "maps"
        updated = workspace.update_workspace(maps_root=maps)
        self.assertEqual(updated.maps_root, maps.resolve())
        self.assertTrue(maps.is_dir())
        stored = json.loads(
            (self.base / "workspace.json").read_text(encoding="utf-8")
        )
        self.assertEqual(stored["maps_root"], str(maps.resolve()))
        self.assertEqual(workspace.load_workspace().maps_root, maps.resolve())

    def test_file_maps_root_is_ignored_when_env_is_set(self) -> None:
        env_maps = self.base / "maps-env"
        path = self.base / "workspace.json"
        path.write_text(
            json.dumps({"maps_root": str(self.base / "maps-file")}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"VGAP_MAPS_DIR": str(env_maps)}):
            self.assertEqual(workspace.load_workspace().maps_root, env_maps.resolve())

    def test_shiplists_root_defaults_to_project_directory(self) -> None:
        self.assertEqual(
            workspace.load_workspace().shiplists_root,
            (workspace.PROJECT_ROOT / "shiplists").resolve(),
        )

    def test_shiplists_root_env_override(self) -> None:
        shiplists = self.base / "shiplists-env"
        with mock.patch.dict(os.environ, {"VGAP_SHIPLISTS_DIR": str(shiplists)}):
            self.assertEqual(
                workspace.load_workspace().shiplists_root, shiplists.resolve()
            )

    def test_shiplists_root_save_load_roundtrip(self) -> None:
        shiplists = self.base / "shiplists"
        updated = workspace.update_workspace(shiplists_root=shiplists)
        self.assertEqual(updated.shiplists_root, shiplists.resolve())
        self.assertTrue(shiplists.is_dir())
        stored = json.loads(
            (self.base / "workspace.json").read_text(encoding="utf-8")
        )
        self.assertEqual(stored["shiplists_root"], str(shiplists.resolve()))
        self.assertEqual(
            workspace.load_workspace().shiplists_root, shiplists.resolve()
        )
        self.assertIn("shiplists_root", workspace.load_workspace().to_dict())

    def test_file_shiplists_root_is_ignored_when_env_is_set(self) -> None:
        env_shiplists = self.base / "shiplists-env"
        path = self.base / "workspace.json"
        path.write_text(
            json.dumps({"shiplists_root": str(self.base / "shiplists-file")}),
            encoding="utf-8",
        )
        with mock.patch.dict(
            os.environ, {"VGAP_SHIPLISTS_DIR": str(env_shiplists)}
        ):
            self.assertEqual(
                workspace.load_workspace().shiplists_root,
                env_shiplists.resolve(),
            )


if __name__ == "__main__":
    unittest.main()
