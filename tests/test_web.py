"""Tests for the FastAPI web layer.

These tests need the optional web dependencies.  Run them with the project
virtual environment::

    .venv/bin/python -m unittest tests.test_web -v

They are skipped automatically when FastAPI is not installed, so the plain
``python3 -m unittest discover`` run used for the core package still passes.
"""

from __future__ import annotations

import importlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ASSETS = ROOT / "assets" / "specs"
SHIPLIST_DAT_FILES = (
    "HULLSPEC.DAT",
    "ENGSPEC.DAT",
    "BEAMSPEC.DAT",
    "TORPSPEC.DAT",
    "TRUEHULL.DAT",
)

try:
    from fastapi.testclient import TestClient

    from web.backend import app as web_app
    from vgap_host import formats as F
    from vgap_host import linking
    from vgap_host import shiplists
    from vgap_host.master import DEFAULT_HOMEWORLDS
except ModuleNotFoundError:  # pragma: no cover - depends on the environment
    TestClient = None
    web_app = None


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class WebApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_web_")
        cls.games_root = Path(cls._tmp.name) / "games"
        os.environ["VGAP_GAMES_DIR"] = str(cls.games_root)
        os.environ["VGAP_LOG_FILE"] = str(Path(cls._tmp.name) / "test.log")
        # Re-import so the module picks up the temporary games directory.
        module = importlib.reload(web_app)
        cls.module = module
        cls.client = TestClient(module.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        os.environ.pop("VGAP_GAMES_DIR", None)
        os.environ.pop("VGAP_LOG_FILE", None)

    # ------------------------------------------------------------------
    def test_01_health(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["version"], "0.1")
        self.assertEqual(body["games_root"], str(self.games_root.resolve()))

    def test_02_create_list_get(self) -> None:
        response = self.client.post(
            "/api/games",
            json={"name": "alpha", "seed": 7, "races": 11, "planets_per_race": 5},
        )
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        self.assertEqual(created["name"], "alpha")
        self.assertEqual(created["turn"], 0)
        # host.log appears with the first PHost run, everything else at once.
        self.assertTrue(
            all(item["exists"] for item in created["files"] if item["name"] != "host.log")
        )

        listed = self.client.get("/api/games")
        self.assertEqual([game["name"] for game in listed.json()], ["alpha"])

        detail = self.client.get("/api/games/alpha")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["turn"], 0)

        duplicate = self.client.post(
            "/api/games", json={"name": "alpha", "seed": 1}
        )
        self.assertEqual(duplicate.status_code, 409)

        bad_name = self.client.post("/api/games", json={"name": "../evil"})
        self.assertEqual(bad_name.status_code, 400)

        missing = self.client.get("/api/games/nope")
        self.assertEqual(missing.status_code, 404)

    def test_03_run_turn_and_bundle(self) -> None:
        response = self.client.post("/api/games/alpha/run", json={"turns": 1})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual((body["before"], body["after"]), (0, 1))
        players = body["game"]["players"]
        self.assertEqual(len(players), 11)
        self.assertTrue(all(player["has_rst"] for player in players))

        rst = self.client.get("/api/games/alpha/players/1/rst")
        self.assertEqual(rst.status_code, 200)
        self.assertGreater(len(rst.content), 1000)

        bundle = self.client.get("/api/games/alpha/players/1/bundle")
        self.assertEqual(bundle.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            names = archive.namelist()
        for required in ("player1.rst", "util1.dat", "pconfig.src"):
            self.assertIn(required, names)

        bad_race = self.client.get("/api/games/alpha/players/12/rst")
        self.assertEqual(bad_race.status_code, 400)

    def test_04_upload_trn(self) -> None:
        orders = b"\x00" * 64
        response = self.client.post(
            "/api/games/alpha/players/2/trn",
            files={"file": ("PLAYER2.TRN", orders, "application/octet-stream")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["size"], len(orders))
        self.assertTrue((self.games_root / "alpha" / "player2.trn").exists())

        detail = self.client.get("/api/games/alpha").json()
        player2 = next(p for p in detail["players"] if p["race"] == 2)
        self.assertTrue(player2["has_trn"])

        moved = self.module._archive_trns(self.games_root / "alpha", 1)
        self.assertEqual(moved, ["player2-turn1.trn"])
        self.assertFalse((self.games_root / "alpha" / "player2.trn").exists())
        detail = self.client.get("/api/games/alpha").json()
        player2 = next(p for p in detail["players"] if p["race"] == 2)
        self.assertFalse(player2["has_trn"])

        wrong_ext = self.client.post(
            "/api/games/alpha/players/2/trn",
            files={"file": ("orders.txt", b"nope", "text/plain")},
        )
        self.assertEqual(wrong_ext.status_code, 400)

        empty = self.client.post(
            "/api/games/alpha/players/2/trn",
            files={"file": ("PLAYER2.TRN", b"", "application/octet-stream")},
        )
        self.assertEqual(empty.status_code, 400)

        bad_race = self.client.post(
            "/api/games/alpha/players/13/trn",
            files={"file": ("PLAYER13.TRN", b"x", "application/octet-stream")},
        )
        self.assertEqual(bad_race.status_code, 400)

    def test_05_delete_requires_confirmation(self) -> None:
        self.assertEqual(self.client.delete("/api/games/alpha").status_code, 400)
        deleted = self.client.delete("/api/games/alpha?confirm=true")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get("/api/games/alpha").status_code, 404)
        self.assertEqual(self.client.get("/api/games").json(), [])

    def test_05b_delete_game_removes_bak_copies(self) -> None:
        game = self.games_root / "bak-victim"
        game.mkdir()
        (game / "nextturn.hst").write_bytes(b"x")
        bak = self.games_root / "bak-victim.BAK1"
        bak.mkdir()
        (bak / "old.txt").write_bytes(b"y")
        response = self.client.delete("/api/games/bak-victim?confirm=true")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(game.exists())
        self.assertFalse(bak.exists())


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class WorkspaceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_web_ws_")
        base = Path(cls._tmp.name)
        cls.games_root = base / "games"
        cls.clients_root = base / "clients"
        cls.shiplists_root = base / "shiplists"
        cls.games_root.mkdir()
        cls.clients_root.mkdir()
        cls.vpa_dir = base
        cls.fake_vpa = base / "fake_vpa.sh"
        cls.fake_vpa.write_text(
            "#!/bin/sh\necho \"fake VPA $@\"\nexit 0\n", encoding="utf-8"
        )
        cls.fake_vpa.chmod(0o755)
        cls.fail_vpa = base / "fail_vpa.sh"
        cls.fail_vpa.write_text(
            "#!/bin/sh\necho \"fake VPA failure $@\" >&2\nexit 1\n",
            encoding="utf-8",
        )
        cls.fail_vpa.chmod(0o755)
        os.environ["VGAP_GAMES_DIR"] = str(cls.games_root)
        os.environ["VGAP_CLIENTS_DIR"] = str(cls.clients_root)
        os.environ["VGAP_SHIPLISTS_DIR"] = str(cls.shiplists_root)
        os.environ["VGAP_WORKSPACE_FILE"] = str(base / "workspace.json")
        os.environ["VGAP_LOG_FILE"] = str(base / "test.log")
        os.environ["VPA_BIN"] = str(cls.fake_vpa)
        os.environ["VPA_DIR"] = str(cls.vpa_dir)
        module = importlib.reload(web_app)
        cls.module = module
        cls.client = TestClient(module.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        for name in (
            "VGAP_GAMES_DIR",
            "VGAP_CLIENTS_DIR",
            "VGAP_SHIPLISTS_DIR",
            "VGAP_WORKSPACE_FILE",
            "VGAP_LOG_FILE",
            "VPA_BIN",
            "VPA_DIR",
        ):
            os.environ.pop(name, None)

    def _make_shiplist(self, name: str = "demo") -> Path:
        """Build a small valid package from the always-present assets."""
        package = self.shiplists_root / name
        package.mkdir(parents=True, exist_ok=True)
        for filename in SHIPLIST_DAT_FILES:
            shutil.copy2(ASSETS / filename, package / filename)
        shiplists.write_metadata(
            package,
            {
                "format": 1,
                "id": name,
                "name": "Demo list",
                "version": "1.2",
                "author": "Tester",
                "era": "PHost 4",
                "description": "Fixture package",
                "source": "unit-test",
                "combat": "alternative",
            },
        )
        return package

    def test_01_workspace_roundtrip(self) -> None:
        body = self.client.get("/api/workspace").json()
        self.assertEqual(body["games_root"], str(self.games_root.resolve()))
        self.assertEqual(body["clients_root"], str(self.clients_root.resolve()))
        self.assertIn("maps_root", body)
        self.assertEqual(
            body["shiplists_root"], str(self.shiplists_root.resolve())
        )
        maps_root = Path(self._tmp.name) / "maps"
        response = self.client.put(
            "/api/workspace",
            json={
                "games_root": str(self.games_root),
                "clients_root": str(self.clients_root),
                "maps_root": str(maps_root),
                "shiplists_root": str(self.shiplists_root),
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["maps_root"], str(maps_root.resolve()))
        self.assertEqual(
            response.json()["shiplists_root"], str(self.shiplists_root.resolve())
        )
        self.assertTrue(maps_root.is_dir())
        self.assertTrue(self.shiplists_root.is_dir())
        workspace_file = Path(self._tmp.name) / "workspace.json"
        self.assertTrue(workspace_file.exists())
        stored = json.loads(workspace_file.read_text(encoding="utf-8"))
        self.assertEqual(stored["maps_root"], str(maps_root.resolve()))
        self.assertEqual(
            stored["shiplists_root"], str(self.shiplists_root.resolve())
        )
        self.assertEqual(
            self.client.get("/api/workspace").json()["maps_root"],
            str(maps_root.resolve()),
        )
        self.assertEqual(
            self.client.get("/api/workspace").json()["shiplists_root"],
            str(self.shiplists_root.resolve()),
        )

    def test_02_master_builds_turn_one(self) -> None:
        response = self.client.post(
            "/api/master",
            json={"name": "galaxy", "seed": 11, "races": 11, "planets_per_race": 5},
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["turn"], 1)
        self.assertEqual(len(body["players"]), 11)
        self.assertTrue(all(player["has_rst"] for player in body["players"]))
        self.assertIsNone(body["shiplist"])
        self.assertTrue((self.games_root / "galaxy" / ".vgap-game.json").exists())

    def test_02a_shiplists_endpoint(self) -> None:
        root = Path(self.client.get("/api/workspace").json()["shiplists_root"])
        self.assertEqual(root, self.shiplists_root.resolve())

        # An empty library is an empty list, not an error.
        empty = self.client.get("/api/shiplists")
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(Path(empty.json()["root"]), root)
        self.assertEqual(empty.json()["shiplists"], [])

        # A missing library directory is also just an empty list, not a 500.
        saved = self.module.SHIPLISTS_ROOT
        try:
            self.module.SHIPLISTS_ROOT = Path(self._tmp.name) / "absent-shiplists"
            missing = self.client.get("/api/shiplists")
        finally:
            self.module.SHIPLISTS_ROOT = saved
        self.assertEqual(missing.status_code, 200, missing.text)
        self.assertEqual(missing.json()["shiplists"], [])

        self._make_shiplist("demo")
        listing = self.client.get("/api/shiplists")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(len(listing.json()["shiplists"]), 1)
        item = listing.json()["shiplists"][0]
        self.assertEqual(item["id"], "demo")
        self.assertEqual(item["name"], "Demo list")
        self.assertEqual(item["version"], "1.2")
        self.assertEqual(item["author"], "Tester")
        self.assertEqual(item["era"], "PHost 4")
        self.assertEqual(item["source"], "unit-test")
        self.assertEqual(item["combat"], "alternative")
        self.assertTrue(item["valid"])
        self.assertEqual(item["errors"], [])
        self.assertIn("TRUEHULL.DAT", item["files"])

    def test_02b_master_with_shiplist(self) -> None:
        response = self.client.post(
            "/api/master",
            json={"name": "shiplist-galaxy", "seed": 3, "shiplist": "demo"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["shiplist"]["id"], "demo")
        marker = linking.read_game_marker(self.games_root / "shiplist-galaxy")
        self.assertEqual(marker["shiplist"]["id"], "demo")

    def test_02c_master_rejects_bad_shiplist(self) -> None:
        broken = self.shiplists_root / "broken"
        broken.mkdir(exist_ok=True)
        shiplists.write_metadata(broken, {"name": "Broken"})
        for index, bad in enumerate(
            ("does-not-exist", "../evil", "BadId", "broken")
        ):
            response = self.client.post(
                "/api/master",
                json={"name": f"bad-shiplist-{index}", "shiplist": bad},
            )
            self.assertEqual(response.status_code, 400, (bad, response.text))
            self.assertFalse((self.games_root / f"bad-shiplist-{index}").exists())

    def test_03a_bundle_uses_canonical_spec_names(self) -> None:
        game = self.games_root / "galaxy"
        (game / "hullfunc.txt").write_text(
            "Hull = 1\nFunction = 1\n", encoding="cp1251"
        )
        bundle = self.client.get("/api/games/galaxy/players/1/bundle")
        self.assertEqual(bundle.status_code, 200, bundle.text)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            names = archive.namelist()
        self.assertIn("HULLFUNC.TXT", names)
        self.assertNotIn("hullfunc.txt", names)
        self.assertIn("player1.rst", names)
        self.assertIn("pconfig.src", names)

    def test_03_backup_and_restore(self) -> None:
        backup = self.client.post("/api/games/galaxy/backup")
        self.assertEqual(backup.status_code, 200, backup.text)
        self.assertEqual(backup.json()["name"], "galaxy.BAK1")

        turn_file = self.games_root / "galaxy" / "nextturn.hst"
        original = turn_file.read_bytes()
        turn_file.write_bytes(b"\x02\x00")

        listed = self.client.get("/api/games/galaxy/backups").json()
        self.assertEqual([item["name"] for item in listed], ["galaxy.BAK1"])

        restored = self.client.post(
            "/api/games/galaxy/restore", json={"backup": "galaxy.BAK1"}
        )
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(turn_file.read_bytes(), original)
        self.assertEqual(restored.json()["game"]["turn"], 1)

    def test_04_map_preview_generate_and_apply(self) -> None:
        types = self.client.get("/api/map/types")
        self.assertEqual(types.status_code, 200, types.text)
        catalog = types.json()
        self.assertEqual([item["value"] for item in catalog], list(range(1, 12)))
        self.assertEqual(catalog[0]["name_en"], "Random")
        self.assertIsInstance(catalog[0]["advanced"], list)

        params = {"universe_type": 1, "seed": 5}
        preview = self.client.post("/api/map/preview", json=params)
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(body["universe_type"], 1)
        self.assertEqual(body["count"], 500)
        self.assertEqual(len(body["visible"]), 500)
        self.assertEqual(len(body["homes"]), 11)
        self.assertEqual(body["sum_x"], 998681)
        self.assertEqual(body["sum_y"], 1002633)
        self.assertEqual(body["checksum_mode"], "exact")
        self.assertEqual(body["settings"]["seed"], 5)

        circle = self.client.post(
            "/api/map/preview",
            json={
                "universe_type": 3,
                "seed": 7,
                "advanced": {
                    "min_radius": 750,
                    "max_radius": 850,
                    "planets_in_circle": 250,
                },
            },
        )
        self.assertEqual(circle.status_code, 200, circle.text)
        self.assertEqual(circle.json()["universe_type"], 3)

        unchecked = self.client.post(
            "/api/map/preview",
            json={"universe_type": 1, "adjust_checksum": False},
        )
        self.assertEqual(unchecked.status_code, 200, unchecked.text)
        self.assertEqual(unchecked.json()["checksum_mode"], "none")

        bad_type = self.client.post("/api/map/preview", json={"universe_type": 99})
        self.assertEqual(bad_type.status_code, 400, bad_type.text)

        bad_advanced = self.client.post(
            "/api/map/preview",
            json={"universe_type": 1, "advanced": {"nonsense": 1}},
        )
        self.assertEqual(bad_advanced.status_code, 400, bad_advanced.text)

        maps_root = self.games_root / "maps"

        generated = self.client.post(
            "/api/map/generate",
            json={**params, "name": "xyplan-map", "parent": str(maps_root)},
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        created = generated.json()
        self.assertEqual(created["name"], "xyplan-map")
        self.assertEqual(created["universe_type"], 1)
        self.assertEqual(created["type_folder"], "Random")
        self.assertEqual(created["count"], 500)
        type_dir = maps_root / "Random"
        dat_path = type_dir / "xyplan-map.dat"
        self.assertEqual(Path(created["path"]), dat_path.resolve())
        for suffix in (".dat", ".png", ".homes.lst", ".json"):
            self.assertTrue((type_dir / f"xyplan-map{suffix}").exists(), suffix)
        self.assertFalse((maps_root / "xyplan-map").exists())

        metadata = json.loads(
            (type_dir / "xyplan-map.json").read_text(encoding="utf-8")
        )
        self.assertEqual(metadata["name"], "xyplan-map")
        self.assertEqual(metadata["universe_type"], 1)
        self.assertEqual(metadata["settings"]["seed"], 5)
        self.assertEqual(metadata["sum_x"], 998681)
        self.assertEqual(metadata["sum_y"], 1002633)
        self.assertEqual(metadata["checksum_mode"], "exact")
        self.assertEqual(len(metadata["homes"]), 11)

        png = (type_dir / "xyplan-map.png").read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(struct.unpack_from(">II", png, 16), (1024, 1024))

        duplicate = self.client.post(
            "/api/map/generate",
            json={**params, "name": "xyplan-map", "parent": str(maps_root)},
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)

        forced = self.client.post(
            "/api/map/generate",
            json={
                **params,
                "name": "xyplan-map",
                "parent": str(maps_root),
                "force": True,
            },
        )
        self.assertEqual(forced.status_code, 201, forced.text)

        bad_name = self.client.post(
            "/api/map/generate",
            json={**params, "name": "../evil", "parent": str(maps_root)},
        )
        self.assertEqual(bad_name.status_code, 400, bad_name.text)

        # An empty name gets the first free xyplan_<Inc> in the type folder.
        first_auto = self.client.post(
            "/api/map/generate",
            json={"universe_type": 3, "seed": 1, "parent": str(maps_root)},
        )
        self.assertEqual(first_auto.status_code, 201, first_auto.text)
        self.assertEqual(first_auto.json()["name"], "xyplan_001")
        self.assertEqual(first_auto.json()["type_folder"], "Circle")
        second_auto = self.client.post(
            "/api/map/generate",
            json={"universe_type": 3, "seed": 2, "parent": str(maps_root)},
        )
        self.assertEqual(second_auto.status_code, 201, second_auto.text)
        self.assertEqual(second_auto.json()["name"], "xyplan_002")

        mapped = self.client.post(
            "/api/master",
            json={"name": "mapped", "seed": 3, "races": 11, "planets_per_race": 5},
        )
        self.assertEqual(mapped.status_code, 201, mapped.text)

        rejected = self.client.post(
            "/api/map/apply",
            json={"map": "xyplan-map", "game": "mapped", "parent": str(maps_root)},
        )
        self.assertEqual(rejected.status_code, 400)

        applied = self.client.post(
            "/api/map/apply",
            json={
                "map": "xyplan-map",
                "parent": str(maps_root),
                "game": "mapped",
                "confirm": True,
            },
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertTrue(applied.json()["safety_backup"].startswith("mapped.BAK"))
        self.assertEqual(Path(applied.json()["source"]), dat_path.resolve())
        detail = self.client.get("/api/games/mapped").json()
        self.assertEqual(len(detail["map_points"]), 500)

        # The old layout parent/<map>/xyplan.dat still applies.
        legacy_dir = maps_root / "legacy"
        legacy_dir.mkdir()
        (legacy_dir / "xyplan.dat").write_bytes(dat_path.read_bytes())
        legacy = self.client.post(
            "/api/map/apply",
            json={
                "map": "legacy",
                "parent": str(maps_root),
                "game": "mapped",
                "confirm": True,
            },
        )
        self.assertEqual(legacy.status_code, 200, legacy.text)
        self.assertEqual(
            Path(legacy.json()["source"]), (legacy_dir / "xyplan.dat").resolve()
        )

        # The same name in two type folders is ambiguous until universe_type is set.
        for universe_type in (1, 3):
            response = self.client.post(
                "/api/map/generate",
                json={
                    "universe_type": universe_type,
                    "seed": 4,
                    "name": "dup",
                    "parent": str(maps_root),
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
        ambiguous = self.client.post(
            "/api/map/apply",
            json={
                "map": "dup",
                "parent": str(maps_root),
                "game": "mapped",
                "confirm": True,
            },
        )
        self.assertEqual(ambiguous.status_code, 400, ambiguous.text)
        self.assertIn("universe_type", ambiguous.json()["detail"])
        resolved = self.client.post(
            "/api/map/apply",
            json={
                "map": "dup",
                "parent": str(maps_root),
                "game": "mapped",
                "confirm": True,
                "universe_type": 3,
            },
        )
        self.assertEqual(resolved.status_code, 200, resolved.text)
        self.assertEqual(
            Path(resolved.json()["source"]),
            (maps_root / "Circle" / "dup.dat").resolve(),
        )

        missing = self.client.post(
            "/api/map/apply",
            json={
                "map": "no-such-map",
                "parent": str(maps_root),
                "game": "mapped",
                "confirm": True,
            },
        )
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_04a_list_maps_regenerates_stale_png(self) -> None:
        maps_root = Path(self.client.get("/api/workspace").json()["maps_root"])
        maps_root.mkdir(parents=True, exist_ok=True)
        generated = self.client.post(
            "/api/map/generate",
            json={
                "universe_type": 1,
                "seed": 77,
                "name": "stale-thumb",
                "parent": str(maps_root),
            },
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        png_path = maps_root / "Random" / "stale-thumb.png"
        self.assertTrue(png_path.exists())

        # Simulate an old oversized PNG (3200x3200, dots-too-small era).
        old_header = (
            b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I", 13)
            + b"IHDR"
            + struct.pack(">II", 3200, 3200)
        )
        png_path.write_bytes(old_header + b"\x00" * 32)
        self.assertEqual(struct.unpack_from(">II", png_path.read_bytes(), 16), (3200, 3200))

        listed = self.client.get("/api/map/list")
        self.assertEqual(listed.status_code, 200, listed.text)
        items = {item["name"]: item for item in listed.json()}
        self.assertIn("stale-thumb", items)
        self.assertEqual(
            Path(items["stale-thumb"]["png_path"]).resolve(),
            png_path.resolve(),
        )

        png = png_path.read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(
            struct.unpack_from(">II", png, 16),
            (
                self.module.mapgen.DEFAULT_PNG_SIZE,
                self.module.mapgen.DEFAULT_PNG_SIZE,
            ),
        )

    def test_04b_map_overlays_and_home_points(self) -> None:
        # Star clusters: one dashed circle overlay per cluster, all floats.
        star = self.client.post(
            "/api/map/preview", json={"universe_type": 4, "seed": 3}
        )
        self.assertEqual(star.status_code, 200, star.text)
        star_body = star.json()
        cluster_circles = [
            item
            for item in star_body["overlays"]
            if item["kind"] == "circle" and item["role"] == "cluster"
        ]
        self.assertEqual(len(cluster_circles), 5)
        for item in star_body["overlays"]:
            self.assertEqual(item["kind"], "circle")
            for key in ("x", "y", "r"):
                self.assertIsInstance(item[key], float)
        self.assertIsInstance(json.dumps(star_body["overlays"]), str)
        self.assertEqual(len(star_body["home_points"]), 11)

        # Artificial: the text advanced option accepts strings.
        artificial = self.client.post(
            "/api/map/preview",
            json={"universe_type": 5, "advanced": {"text": "AB"}},
        )
        self.assertEqual(artificial.status_code, 200, artificial.text)
        artificial_body = artificial.json()
        self.assertEqual(artificial_body["count"], 500)
        self.assertEqual(len(artificial_body["homes"]), 11)
        self.assertEqual(artificial_body["sum_x"], 998681)
        self.assertEqual(artificial_body["sum_y"], 1002633)
        self.assertEqual(artificial_body["settings"]["advanced"]["text"], "AB")

        unknown_text = self.client.post(
            "/api/map/preview",
            json={"universe_type": 5, "advanced": {"nonsense": "AB"}},
        )
        self.assertEqual(unknown_text.status_code, 400, unknown_text.text)

        # Honeycomb: segment overlays for the cell walls.
        comb = self.client.post(
            "/api/map/preview", json={"universe_type": 10, "seed": 3}
        )
        self.assertEqual(comb.status_code, 200, comb.text)
        comb_overlays = comb.json()["overlays"]
        self.assertTrue(comb_overlays)
        self.assertTrue(all(item["kind"] == "segment" for item in comb_overlays))
        self.assertTrue(all(item["role"] == "honeycomb" for item in comb_overlays))
        self.assertIsInstance(json.dumps(comb_overlays), str)

        # Every type reports 11 home points inside the field.  Without mixing
        # entries keep the visible order, so home_points == visible[homes].
        for universe_type in range(1, 12):
            preview = self.client.post(
                "/api/map/preview",
                json={"universe_type": universe_type, "seed": 5},
            )
            self.assertEqual(preview.status_code, 200, (universe_type, preview.text))
            body = preview.json()
            self.assertEqual(len(body["home_points"]), 11, universe_type)
            for x, y in body["home_points"]:
                self.assertTrue(1001 <= x <= 2999, (universe_type, x))
                self.assertTrue(1001 <= y <= 2999, (universe_type, y))
            self.assertEqual(
                body["home_points"],
                [body["visible"][home] for home in body["homes"]],
                universe_type,
            )

        # With mix_numbers the home indices refer to the mixed entries, so
        # indexing the un-mixed visible list yields different coordinates.
        mixed = self.client.post(
            "/api/map/preview",
            json={"universe_type": 1, "seed": 5, "mix_numbers": True},
        )
        self.assertEqual(mixed.status_code, 200, mixed.text)
        mixed_body = mixed.json()
        self.assertEqual(len(mixed_body["home_points"]), 11)
        for x, y in mixed_body["home_points"]:
            self.assertTrue(1001 <= x <= 2999)
            self.assertTrue(1001 <= y <= 2999)
        self.assertNotEqual(
            mixed_body["home_points"],
            [mixed_body["visible"][home] for home in mixed_body["homes"]],
        )

        # Saved metadata carries the same geometry.
        maps_root = self.games_root / "maps_overlay"
        generated = self.client.post(
            "/api/map/generate",
            json={
                "universe_type": 4,
                "seed": 3,
                "name": "overlay-map",
                "parent": str(maps_root),
            },
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        created = generated.json()
        self.assertEqual(len(created["overlays"]), 5)
        self.assertEqual(len(created["home_points"]), 11)
        metadata = json.loads(
            (maps_root / "Star clusters" / "overlay-map.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(len(metadata["overlays"]), 5)
        self.assertEqual(len(metadata["home_points"]), 11)

    def test_05_client_linking_and_missing_confirmation(self) -> None:
        client_dir = self.clients_root / "race1"
        client_dir.mkdir()
        rst = self.games_root / "galaxy" / "player1.rst"
        (client_dir / "player1.rst").write_bytes(rst.read_bytes())

        clients = self.client.get("/api/clients").json()
        self.assertEqual([item["name"] for item in clients], ["race1"])

        detected = self.client.post(
            "/api/clients/autodetect", json={"path": str(client_dir)}
        )
        self.assertEqual(detected.status_code, 200, detected.text)
        self.assertEqual(detected.json()["race"], 1)
        self.assertIn(
            "galaxy",
            [candidate["name"] for candidate in detected.json()["candidates"]],
        )

        linked = self.client.post(
            "/api/clients/link",
            json={"path": str(client_dir), "game": "galaxy", "race": 1},
        )
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertTrue(linked.json()["linked"])

        blocked = self.client.post(
            "/api/games/galaxy/run", json={"turns": 1, "confirm_missing": False}
        )
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIn("report", blocked.json())

        forced = self.client.post(
            "/api/games/galaxy/run", json={"turns": 1, "confirm_missing": True}
        )
        self.assertEqual(forced.status_code, 200, forced.text)
        self.assertEqual(forced.json()["after"], 2)
        forced_body = forced.json()

        # The new host RST must reach every linked client directory.
        synced = forced_body["synced"]
        self.assertEqual(
            [item["client"] for item in synced], [str(client_dir.resolve())]
        )
        self.assertTrue(synced[0]["ok"])
        game_rst = (self.games_root / "galaxy" / "player1.rst").read_bytes()
        self.assertEqual((client_dir / "player1.rst").read_bytes(), game_rst)
        archived = list((client_dir / "RST-ARC").iterdir())
        self.assertEqual(len(archived), 1)
        self.assertNotEqual(archived[0].read_bytes(), game_rst)

        unlinked = self.client.post(
            "/api/clients/unlink", json={"path": str(client_dir)}
        )
        self.assertTrue(unlinked.json()["removed"])

    def test_06_deploy_client(self) -> None:
        # Without a configured VPA the request is rejected before any copying.
        saved_vpa = self.module.WORKSPACE.vpa_bin
        self.module.WORKSPACE.vpa_bin = None
        try:
            response = self.client.post(
                "/api/clients/deploy", json={"game": "galaxy", "race": 2}
            )
        finally:
            self.module.WORKSPACE.vpa_bin = saved_vpa
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("VPA", response.json()["detail"])

        # A game without an RST for the race -> 404.
        empty_game = self.games_root / "empty-game"
        empty_game.mkdir()
        response = self.client.post(
            "/api/clients/deploy", json={"game": "empty-game", "race": 1}
        )
        self.assertEqual(response.status_code, 404, response.text)
        self.assertFalse((self.clients_root / "empty-game-player1").exists())

        # Successful deploy with the fake VPA.
        response = self.client.post(
            "/api/clients/deploy",
            json={"game": "galaxy", "race": 2, "name": "deploy-race2"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["ready"])
        self.assertEqual(body["vpa"]["exit_code"], 0)
        self.assertIn("fake VPA", body["vpa"]["stdout_tail"])
        expected = {template.format(race=2) for template in linking.SPEC_FILES}
        self.assertEqual(set(body["copied"]) | set(body["missing"]), expected)
        self.assertFalse(set(body["copied"]) & set(body["missing"]))
        client_dir = self.clients_root / "deploy-race2"
        for name in ("player2.rst", "XYPLAN.DAT", "util2.dat", "pconfig.src"):
            self.assertTrue((client_dir / name).exists(), name)
        # The client copy carries the literal NOPASSWORD so VPA does not ask.
        decoded = linking._rst_password((client_dir / "player2.rst").read_bytes())
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded[1], "NOPASSWORD")
        marker = linking.read_client_link(client_dir)
        self.assertEqual(marker["race"], 2)
        self.assertTrue(marker["ready"])
        self.assertEqual(marker["host_turn"], 2)
        self.assertEqual(
            marker["deployed_from"], str((self.games_root / "galaxy").resolve())
        )

        # Deploying into an occupied directory needs force.
        response = self.client.post(
            "/api/clients/deploy",
            json={"game": "galaxy", "race": 2, "name": "deploy-race2"},
        )
        self.assertEqual(response.status_code, 409, response.text)
        response = self.client.post(
            "/api/clients/deploy",
            json={
                "game": "galaxy",
                "race": 2,
                "name": "deploy-race2",
                "force": True,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)

        # A failing VPA leaves the directory behind but marks it not ready.
        self.module.WORKSPACE.vpa_bin = self.fail_vpa
        try:
            response = self.client.post(
                "/api/clients/deploy",
                json={"game": "galaxy", "race": 3, "name": "deploy-fail"},
            )
        finally:
            self.module.WORKSPACE.vpa_bin = saved_vpa
        self.assertEqual(response.status_code, 400, response.text)
        failed = response.json()
        self.assertEqual(failed["vpa"]["exit_code"], 1)
        self.assertFalse(failed["ready"])
        self.assertIn("fake VPA failure", failed["vpa"]["stdout_tail"])
        self.assertTrue((self.clients_root / "deploy-fail" / "player3.rst").exists())
        self.assertFalse(
            linking.read_client_link(self.clients_root / "deploy-fail")["ready"]
        )

        # The client list exposes host turn and readiness.
        clients = {
            item["name"]: item for item in self.client.get("/api/clients").json()
        }
        deployed = clients["deploy-race2"]
        self.assertTrue(deployed["ready"])
        self.assertEqual(deployed["host_turn"], 2)
        self.assertFalse(clients["deploy-fail"]["ready"])

    def test_06b_install_trn(self) -> None:
        client_dir = self.clients_root / "deploy-race2"
        game = self.games_root / "galaxy"

        # No TRN in the client directory yet -> 404.
        response = self.client.post(
            "/api/clients/install-trn", json={"path": str(client_dir)}
        )
        self.assertEqual(response.status_code, 404, response.text)

        # Empty TRN -> 400.
        (client_dir / "PLAYER2.TRN").write_bytes(b"")
        response = self.client.post(
            "/api/clients/install-trn", json={"path": str(client_dir)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        # An existing host TRN is preserved as .bak before being replaced.
        pdata_before = (game / "pdata.hst").read_bytes()
        (game / "player2.trn").write_bytes(b"old host trn")
        new_trn = b"client orders " * 8
        (client_dir / "PLAYER2.TRN").write_bytes(new_trn)
        response = self.client.post(
            "/api/clients/install-trn", json={"path": str(client_dir)}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["target"], str(game / "player2.trn"))
        self.assertEqual(body["size"], len(new_trn))
        self.assertTrue(body["overwritten"])
        self.assertEqual((game / "player2.trn").read_bytes(), new_trn)
        self.assertEqual((game / "player2.trn.bak").read_bytes(), b"old host trn")
        self.assertEqual((game / "pdata.hst").read_bytes(), pdata_before)

        detail = self.client.get(
            "/api/clients/detail", params={"path": str(client_dir)}
        ).json()
        self.assertTrue(detail["has_trn"])
        self.assertEqual(detail["trn_size"], len(new_trn))

        # A client without a link -> 409.
        unlinked = self.clients_root / "trn-unlinked"
        unlinked.mkdir()
        (unlinked / "PLAYER1.TRN").write_bytes(b"x")
        response = self.client.post(
            "/api/clients/install-trn", json={"path": str(unlinked)}
        )
        self.assertEqual(response.status_code, 409, response.text)

        # A link to a game directory that no longer exists -> 409, no creation.
        ghost = self.clients_root / "trn-ghost"
        ghost.mkdir()
        missing_game = self.games_root / "missing-game"
        linking.write_client_link(
            ghost, game_id="ghost", host_dir=missing_game, race=1
        )
        (ghost / "player1.trn").write_bytes(b"x")
        response = self.client.post(
            "/api/clients/install-trn", json={"path": str(ghost)}
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertFalse(missing_game.exists())

    def test_06c_launch_rejects_unknown_env_key(self) -> None:
        client_dir = self.clients_root / "env-check"
        client_dir.mkdir()
        response = self.client.post(
            "/api/clients/launch",
            json={"path": str(client_dir), "env": {"VPA_NOPE": "1"}},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("VPA_NOPE", response.json()["detail"])

        # Invalid values for an allowed key are rejected the same way.
        response = self.client.post(
            "/api/clients/launch",
            json={"path": str(client_dir), "env": {"VPA_SCALE": "huge"}},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("VPA_SCALE", response.json()["detail"])

        # A valid env passes validation and reaches the link check.
        response = self.client.post(
            "/api/clients/launch",
            json={
                "path": str(client_dir),
                "env": {"VPA_SCALE": "2", "VPA_GRAPH_BACKEND": "x11"},
            },
        )
        self.assertEqual(response.status_code, 409, response.text)

    def test_07_master_settings(self) -> None:
        settings_path = Path(self._tmp.name) / "master.json"
        response = self.client.get("/api/master/settings")
        self.assertEqual(response.status_code, 200, response.text)
        defaults = response.json()
        self.assertEqual(defaults["homes"], list(DEFAULT_HOMEWORLDS))
        self.assertFalse(settings_path.exists())

        custom = {
            "seed": 123,
            "races": 11,
            "planets_per_race": 5,
            "homes": list(reversed(DEFAULT_HOMEWORLDS)),
        }
        response = self.client.put("/api/master/settings", json=custom)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), custom)
        self.assertTrue(settings_path.exists())
        stored = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["homes"], custom["homes"])
        self.assertEqual(self.client.get("/api/master/settings").json(), custom)

        for bad in (
            {**custom, "homes": custom["homes"][:10]},
            {**custom, "homes": [custom["homes"][0]] * 11},
            {**custom, "homes": [0] + custom["homes"][1:]},
            {**custom, "homes": [501] + custom["homes"][1:]},
        ):
            response = self.client.put("/api/master/settings", json=bad)
            self.assertEqual(response.status_code, 400, response.text)

        # POST /api/master without explicit fields uses the saved settings.
        created = self.client.post("/api/master", json={"name": "settings-galaxy"})
        self.assertEqual(created.status_code, 201, created.text)
        planets = F.read_planet_file(self.games_root / "settings-galaxy" / "pdata.hst")
        for race, home in enumerate(custom["homes"], start=1):
            self.assertEqual(planets[home - 1].pNum, race)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class ClientRacesApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_races_web_")
        base = Path(cls._tmp.name)
        cls.games_root = base / "games"
        cls.clients_root = base / "clients"
        cls.clients_root.mkdir(parents=True)
        os.environ["VGAP_GAMES_DIR"] = str(cls.games_root)
        os.environ["VGAP_CLIENTS_DIR"] = str(cls.clients_root)
        os.environ["VGAP_LOG_FILE"] = str(base / "test.log")
        cls.module = importlib.reload(web_app)
        cls.client = TestClient(cls.module.app)

        game = cls.games_root / "alpha"
        game.mkdir(parents=True)
        F.write_turn_hst(game / F.FN_LASTTURN_HST, turn=3)
        F.write_turn_hst(game / F.FN_NEXTTURN_HST, turn=3)
        linking.ensure_game_marker(game)
        (game / "player1.rst").write_bytes(b"rst")
        marker = linking.read_game_marker(game)
        linked = cls.clients_root / "linked"
        linked.mkdir()
        linking.write_client_link(
            linked, game_id=marker["game_id"], host_dir=game, race=1
        )
        (linked / "player1.rst").write_bytes(b"rst")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        for key in ("VGAP_GAMES_DIR", "VGAP_CLIENTS_DIR", "VGAP_LOG_FILE"):
            os.environ.pop(key, None)

    def test_races_are_coded_and_deployable(self) -> None:
        body = self.client.get("/api/games/alpha/clients").json()
        self.assertEqual(len(body["races"]), 11)
        race1 = next(item for item in body["races"] if item["race"] == 1)
        self.assertTrue(race1["linked"])
        self.assertEqual(race1["client_name"], "linked")
        self.assertIn(race1["state"], ("yellow", "green"))
        self.assertEqual(race1["deploy_name"], "PL1_alpha")
        race2 = next(item for item in body["races"] if item["race"] == 2)
        self.assertEqual(race2["state"], "gray")

    def test_delete_client_requires_confirmation(self) -> None:
        victim = self.clients_root / "victim"
        victim.mkdir()
        response = self.client.request(
            "DELETE", "/api/clients", params={"path": str(victim)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(victim.exists())

        response = self.client.request(
            "DELETE",
            "/api/clients",
            params={"path": str(victim), "confirm": "true"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(victim.exists())


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class ViewerDatabasesApiTests(unittest.TestCase):
    """The Tests tab: one flat list of every VPA database under a root."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vgap_dbs_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "archive"
        self.root.mkdir()
        (self.root / "REPORT.md").write_text("# round\n", encoding="utf-8")
        first = self.root / "clientA"
        first.mkdir()
        (first / "VPA1.DB").write_bytes(b"db-1")
        (first / "VPA12.DB").write_bytes(b"db-12")
        nested = first / "nested"
        nested.mkdir()
        (nested / "vpa3.db").write_bytes(b"db-3")
        second = self.root / "clientB"
        second.mkdir()
        (second / "VPA5.DB").write_bytes(b"db-5")
        (second / "notes.txt").write_text("not a db", encoding="utf-8")
        self.outside = Path(self._tmp.name) / "outside"
        self.outside.mkdir()
        (self.outside / "VPA9.DB").write_bytes(b"outside")
        try:
            (second / "VPA9.DB").symlink_to(self.outside / "VPA9.DB")
            self.has_symlink = True
        except OSError:  # pragma: no cover - filesystem without symlinks
            self.has_symlink = False
        self.client = TestClient(web_app.app)

    def scan(self, **params):
        response = self.client.get("/api/viewer/databases", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    @staticmethod
    def turn(number: int, scores: dict[int, tuple[int, int, int, int]]) -> bytes:
        """One ``TURN`` block: 116-byte header + 11x4 int16 scores."""
        values = [0] * 44
        for race, components in scores.items():
            offset = (race - 1) * 4
            values[offset:offset + 4] = list(components)
        stamp = b"12-14-202614:38:49"
        return (
            b"TURN"
            + struct.pack("<IH", 0, number)
            + stamp.ljust(18, b"\x00")
            + struct.pack("<44h", *values)
        )

    @classmethod
    def database(cls, *turns: bytes) -> bytes:
        return b"VPA Database\r\n\x06" + b"".join(turns)

    def add_database(self, relative: str, content: bytes) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_flat_scan_parses_races_and_reports(self) -> None:
        body = self.scan(path=str(self.root))
        self.assertTrue(body["exists"])
        self.assertEqual(body["path"], str(self.root.resolve()))
        names = sorted(item["name"] for item in body["databases"])
        expected = ["VPA1.DB", "VPA12.DB", "VPA5.DB", "vpa3.db"]
        if self.has_symlink:
            # A symlink leading outside the archive root is skipped.
            self.assertNotIn("VPA9.DB", names)
        self.assertEqual(names, expected)
        self.assertEqual(body["count"], len(expected))
        races = {
            item["name"]: item["race"] for item in body["databases"]
        }
        self.assertEqual(races["VPA1.DB"], 1)
        self.assertEqual(races["vpa3.db"], 3)
        self.assertEqual(races["VPA5.DB"], 5)
        # VPA12 is not a race of this game: 0 means "unknown".
        self.assertEqual(races["VPA12.DB"], 0)
        for item in body["databases"]:
            self.assertEqual(item["report"], str(self.root / "REPORT.md"))
            self.assertTrue(Path(item["directory"]).is_dir())
            self.assertGreater(item["size"], 0)

    def test_entries_carry_mtime_and_sortable_metrics(self) -> None:
        body = self.scan(path=str(self.root))
        for item in body["databases"]:
            self.assertIsInstance(item["mtime"], int)
            stat = Path(item["path"]).stat()
            self.assertEqual(item["mtime"], int(stat.st_mtime))
            # The Tests tab sorts by these fields; a broken DB has no metrics.
            self.assertIn("metrics", item)
            self.assertIn("metrics_error", item)
            if item["metrics"] is None:
                self.assertTrue(item["metrics_error"])
            else:
                self.assertIn("turns", item["metrics"])
                self.assertIn("mp", item["metrics"])
        ordered = sorted(body["databases"], key=lambda item: item["mtime"])
        self.assertEqual(
            [item["mtime"] for item in ordered],
            sorted(item["mtime"] for item in body["databases"]),
        )

    def test_metrics_from_valid_database(self) -> None:
        first = self.turn(1, {1: (1, 0, 0, 0)})
        last = self.turn(
            5,
            {
                1: (3, 2, 5, 1),   # 3*10 + 2*10 + 5 + 1*120 = 175
                2: (1, 0, 0, 0),   # 10
                11: (10, 0, 0, 2), # 100 + 240 = 340
            },
        )
        path = self.add_database("scored/VPA4.DB", self.database(first, last))
        body = self.scan(path=str(self.root))
        item = next(
            entry for entry in body["databases"] if entry["path"] == str(path.resolve())
        )
        self.assertIsNone(item["metrics_error"])
        metrics = item["metrics"]
        self.assertEqual(metrics["turns"], 2)
        self.assertEqual(metrics["first_turn"], 1)
        self.assertEqual(metrics["last_turn"], 5)
        self.assertEqual(metrics["mp"], 175 + 10 + 340)
        self.assertEqual(metrics["mp_per_race"], round(525 / 11))
        self.assertEqual(metrics["leader"], {"race": 11, "score": 340})
        self.assertEqual(len(metrics["scores"]), 11)
        race1 = metrics["scores"][0]
        self.assertEqual(
            race1,
            {
                "race": 1,
                "score": 175,
                "planets": 3,
                "bases": 1,
                "combat_ships": 2,
                "freighters": 5,
            },
        )

    def test_broken_database_has_no_metrics(self) -> None:
        body = self.scan(path=str(self.root))
        broken = next(
            item for item in body["databases"] if item["name"] == "VPA1.DB"
        )
        self.assertIsNone(broken["metrics"])
        self.assertIn("VpaDbError", broken["metrics_error"])

    def test_depth_prunes_nested_directories(self) -> None:
        body = self.scan(path=str(self.root), max_depth=1)
        names = {item["name"] for item in body["databases"]}
        self.assertIn("VPA1.DB", names)
        self.assertNotIn("vpa3.db", names)

    def test_missing_root_is_an_empty_list(self) -> None:
        body = self.scan(path=str(self.root / "nope"))
        self.assertFalse(body["exists"])
        self.assertEqual(body["databases"], [])
        self.assertEqual(body["count"], 0)

    def test_a_file_is_not_a_directory(self) -> None:
        response = self.client.get(
            "/api/viewer/databases", params={"path": str(self.root / "REPORT.md")}
        )
        self.assertEqual(response.status_code, 400)
