"""Tests for choosing a prepared XYPlan map when mastering a universe.

Covers the map library API (``/api/map/list``, ``/api/map/thumbnail``) and
``create_universe(map_path=...)``: the selected map must be copied into the
game directory *before* coordinates are read, and its JSON homes must win over
the master settings (but lose to an explicit ``homes`` argument).
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient

    from web.backend import app as web_app
    from vgap_host import formats as F
    from vgap_host import mapgen
    from vgap_host.master import DEFAULT_HOMEWORLDS, create_universe
except ModuleNotFoundError:  # pragma: no cover - depends on the environment
    TestClient = None
    web_app = None


def write_map(
    folder: Path,
    name: str,
    *,
    universe_type: int = 1,
    seed: int = 7,
    homes: list[int] | None = None,
    png: bool = True,
) -> tuple[Path, list[int]]:
    """Write a generator-style map pair and return (dat path, JSON homes)."""
    result = mapgen.generate(
        mapgen.MapSpec(universe_type=universe_type, seed=seed)
    )
    folder.mkdir(parents=True, exist_ok=True)
    dat_path = folder / f"{name}.dat"
    mapgen.write_xyplan_dat(dat_path, result.entries)
    payload_homes = [home + 1 for home in result.homes] if homes is None else homes
    metadata = {
        "format": 1,
        "universe_type": result.universe_type,
        "settings": result.settings,
        "homes": payload_homes,
    }
    (folder / f"{name}.json").write_text(
        json.dumps(metadata, ensure_ascii=False), encoding="utf-8"
    )
    if png:
        mapgen.render_map_png(
            folder / f"{name}.png", result.visible, result.homes, size=64
        )
    return dat_path, payload_homes


class CreateUniverseMapTests(unittest.TestCase):
    """The core mastering logic, without the web layer."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vgap_map_master_")
        self.base = Path(self._tmp.name)
        self.maps_root = self.base / "maps"
        self.game = self.base / "game"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_selected_map_is_copied_before_coordinates_are_read(self) -> None:
        dat_path, homes = write_map(self.maps_root / "Random", "chosen", seed=9)
        coords = F.read_xyplan(dat_path)

        info = create_universe(
            self.game,
            seed=1,
            map_path=dat_path,
            maps_root=self.maps_root,
            force=True,
        )

        self.assertEqual(info.homes, homes)
        self.assertEqual((self.game / "xyplan.dat").read_bytes(), dat_path.read_bytes())

        planets = F.read_planet_file(self.game / "pdata.hst")
        for race, home in enumerate(homes, start=1):
            self.assertEqual(planets[home - 1].pNum, race, f"planet {home}")

        # Ships are placed at the home coordinates read from XYPLAN.DAT.  If
        # the map were copied after the read, they would sit on the asset map.
        ships = F.read_ship_file(self.game / "ship.hst")
        for race, home in enumerate(homes, start=1):
            x, y, _owner = coords[home - 1]
            for ship in ships[(race - 1) * 2:race * 2]:
                self.assertEqual((ship.xShip, ship.yShip), (x, y), f"race {race}")

    def test_map_homes_win_over_default_homes(self) -> None:
        dat_path, homes = write_map(self.maps_root / "Circle", "homes", universe_type=3)
        default_homes = list(reversed(DEFAULT_HOMEWORLDS))
        self.assertNotEqual(homes, default_homes)

        info = create_universe(
            self.game,
            map_path=dat_path,
            maps_root=self.maps_root,
            default_homes=default_homes,
        )

        self.assertEqual(info.homes, homes)

    def test_explicit_homes_win_over_map_homes(self) -> None:
        dat_path, homes = write_map(self.maps_root / "Random", "explicit")
        explicit = list(reversed(DEFAULT_HOMEWORLDS))
        self.assertNotEqual(homes, explicit)

        info = create_universe(
            self.game,
            homes=explicit,
            map_path=dat_path,
            maps_root=self.maps_root,
        )

        self.assertEqual(info.homes, explicit)

    def test_broken_map_json_falls_back_to_default_homes(self) -> None:
        dat_path, _homes = write_map(self.maps_root / "Random", "broken")
        dat_path.with_suffix(".json").write_text("{not json", encoding="utf-8")
        default_homes = list(reversed(DEFAULT_HOMEWORLDS))

        info = create_universe(
            self.game,
            map_path=dat_path,
            maps_root=self.maps_root,
            default_homes=default_homes,
        )

        self.assertEqual(info.homes, default_homes)
        self.assertEqual((self.game / "xyplan.dat").read_bytes(), dat_path.read_bytes())

    def test_map_outside_maps_root_is_rejected(self) -> None:
        outside, _homes = write_map(self.base / "outside", "evil")
        with self.assertRaises(ValueError):
            create_universe(
                self.game, map_path=outside, maps_root=self.maps_root
            )
        self.assertFalse(self.game.exists())

    def test_map_must_exist_and_be_dat(self) -> None:
        self.maps_root.mkdir(parents=True)
        missing = self.maps_root / "missing.dat"
        with self.assertRaises(FileNotFoundError):
            create_universe(
                self.game, map_path=missing, maps_root=self.maps_root
            )

        not_dat = self.maps_root / "map.json"
        not_dat.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            create_universe(
                self.game, map_path=not_dat, maps_root=self.maps_root
            )


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class MapLibraryApiTests(unittest.TestCase):
    """``/api/map/*`` and ``POST /api/master`` against a temporary workspace."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_map_selection_")
        base = Path(cls._tmp.name)
        cls.games_root = base / "games"
        cls.clients_root = base / "clients"
        cls.maps_root = base / "maps"
        for name, value in (
            ("VGAP_GAMES_DIR", cls.games_root),
            ("VGAP_CLIENTS_DIR", cls.clients_root),
            ("VGAP_MAPS_DIR", cls.maps_root),
            ("VGAP_WORKSPACE_FILE", base / "workspace.json"),
            ("VGAP_LOG_FILE", base / "test.log"),
        ):
            os.environ[name] = str(value)
        cls.module = importlib.reload(web_app)
        cls.client = TestClient(cls.module.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        for name in (
            "VGAP_GAMES_DIR",
            "VGAP_CLIENTS_DIR",
            "VGAP_MAPS_DIR",
            "VGAP_WORKSPACE_FILE",
            "VGAP_LOG_FILE",
        ):
            os.environ.pop(name, None)

    def test_01_list_reports_pairs_and_skips_broken_json(self) -> None:
        library = self.maps_root / "library"
        older, older_homes = write_map(library / "Random", "older", seed=1)
        newer, _newer_homes = write_map(
            library / "Circle", "newer", universe_type=3, seed=2, png=False
        )
        os.utime(older, (1_000_000_000, 1_000_000_000))
        os.utime(newer, (2_000_000_000, 2_000_000_000))

        broken = library / "Random" / "broken.dat"
        broken.write_bytes(older.read_bytes())
        (library / "Random" / "broken.json").write_text("{not json", encoding="utf-8")
        orphan = library / "Random" / "orphan.dat"
        orphan.write_bytes(older.read_bytes())

        response = self.client.get("/api/map/list")
        self.assertEqual(response.status_code, 200, response.text)
        items = response.json()
        self.assertEqual([item["name"] for item in items], ["newer", "older"])
        by_name = {item["name"]: item for item in items}

        older_item = by_name["older"]
        for key in (
            "name",
            "path",
            "json_path",
            "png_path",
            "universe_type",
            "type_name",
            "homes",
            "home_points",
            "size",
            "mtime",
        ):
            self.assertIn(key, older_item)
        self.assertEqual(older_item["path"], str(older))
        self.assertEqual(older_item["json_path"], str(older.with_suffix(".json")))
        self.assertEqual(older_item["png_path"], str(older.with_suffix(".png")))
        self.assertEqual(older_item["universe_type"], 1)
        self.assertEqual(older_item["type_name"], "Случайная")
        self.assertEqual(older_item["homes"], older_homes)
        self.assertEqual(older_item["size"], older.stat().st_size)
        self.assertEqual(len(older_item["home_points"]), 11)
        coords = F.read_xyplan(older)
        self.assertEqual(
            older_item["home_points"][0],
            [coords[older_homes[0] - 1][0], coords[older_homes[0] - 1][1]],
        )

        newer_item = by_name["newer"]
        # A map without a PNG is rendered on demand when the list is served.
        self.assertEqual(newer_item["png_path"], str(newer.with_suffix(".png")))
        self.assertTrue(newer.with_suffix(".png").is_file())
        self.assertEqual(newer_item["universe_type"], 3)
        self.assertEqual(newer_item["type_name"], "Кольцо")

    def test_02_thumbnail_serves_only_png_inside_maps_root(self) -> None:
        dat_path, _homes = write_map(self.maps_root / "Thumbs", "thumb", seed=3)
        png_path = dat_path.with_suffix(".png")
        self.assertTrue(png_path.is_file())

        response = self.client.get(
            "/api/map/thumbnail", params={"path": str(png_path)}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG\r\n\x1a\n"))

        outside = Path(self._tmp.name) / "outside.png"
        outside.write_bytes(png_path.read_bytes())
        response = self.client.get(
            "/api/map/thumbnail", params={"path": str(outside)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        # ``..`` is resolved before the containment check.
        escape = self.maps_root / ".." / "outside.png"
        response = self.client.get(
            "/api/map/thumbnail", params={"path": str(escape)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        response = self.client.get(
            "/api/map/thumbnail", params={"path": str(dat_path)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        response = self.client.get(
            "/api/map/thumbnail",
            params={"path": str(dat_path.with_suffix(".missing.png"))},
        )
        self.assertEqual(response.status_code, 404, response.text)

    def test_03_master_copies_selected_map(self) -> None:
        dat_path, homes = write_map(
            self.maps_root / "Spiral", "master-map", universe_type=2, seed=11
        )
        settings_homes = list(reversed(DEFAULT_HOMEWORLDS))
        saved = self.client.put(
            "/api/master/settings",
            json={
                "seed": 1,
                "races": 11,
                "planets_per_race": 5,
                "homes": settings_homes,
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)

        response = self.client.post(
            "/api/master", json={"name": "mapped", "map": str(dat_path)}
        )
        self.assertEqual(response.status_code, 201, response.text)
        game = self.games_root / "mapped"
        self.assertEqual((game / "xyplan.dat").read_bytes(), dat_path.read_bytes())
        planets = F.read_planet_file(game / "pdata.hst")
        for race, home in enumerate(homes, start=1):
            self.assertEqual(planets[home - 1].pNum, race, f"planet {home}")

        # An explicit homes list beats the map JSON.
        explicit = list(DEFAULT_HOMEWORLDS)
        self.assertNotEqual(explicit, homes)
        response = self.client.post(
            "/api/master",
            json={"name": "explicit-homes", "map": str(dat_path), "homes": explicit},
        )
        self.assertEqual(response.status_code, 201, response.text)
        planets = F.read_planet_file(
            self.games_root / "explicit-homes" / "pdata.hst"
        )
        for race, home in enumerate(explicit, start=1):
            self.assertEqual(planets[home - 1].pNum, race, f"planet {home}")

        outside, _homes = write_map(Path(self._tmp.name) / "outside", "evil")
        response = self.client.post(
            "/api/master", json={"name": "bad-map", "map": str(outside)}
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertFalse((self.games_root / "bad-map").exists())

    def test_04_points_returns_all_planets_and_homes(self) -> None:
        dat_path, homes = write_map(self.maps_root / "Points", "all-points", seed=5)

        response = self.client.get(
            "/api/map/points", params={"path": str(dat_path)}
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(len(payload["points"]), 500)
        self.assertLessEqual(len(payload["homes"]), 11)
        self.assertEqual(len(payload["homes"]), len(homes))

        coords = F.read_xyplan(dat_path)
        self.assertEqual(payload["points"][0], [coords[0][0], coords[0][1]])
        self.assertEqual(
            payload["homes"][0],
            [coords[homes[0] - 1][0], coords[homes[0] - 1][1]],
        )

        # Без JSON дома не вычисляются, но все точки .dat остаются доступны.
        orphan = self.maps_root / "Points" / "orphan.dat"
        orphan.write_bytes(dat_path.read_bytes())
        response = self.client.get("/api/map/points", params={"path": str(orphan)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["homes"], [])
        self.assertEqual(len(response.json()["points"]), 500)

        # Битый .dat (слишком короткий) отклоняется.
        broken = self.maps_root / "Points" / "broken.dat"
        broken.write_bytes(b"\x00" * 10)
        response = self.client.get(
            "/api/map/points", params={"path": str(broken)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        # Путь вне maps_root (в том числе через ..) отклоняется.
        outside = Path(self._tmp.name) / "outside.dat"
        outside.write_bytes(dat_path.read_bytes())
        response = self.client.get(
            "/api/map/points", params={"path": str(outside)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        escape = self.maps_root / ".." / "outside.dat"
        response = self.client.get(
            "/api/map/points", params={"path": str(escape)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        # Не-.dat файл отклоняется даже внутри maps_root.
        response = self.client.get(
            "/api/map/points",
            params={"path": str(dat_path.with_suffix(".json"))},
        )
        self.assertEqual(response.status_code, 400, response.text)


if __name__ == "__main__":
    unittest.main()
