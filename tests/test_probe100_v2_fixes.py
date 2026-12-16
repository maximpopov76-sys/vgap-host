"""Regression tests for the second round of probe100 strict-gate fixes.

Covers:
- C_NO_EMPTY_FREIGHTER_SCOUT: an empty freighter/transport never gets a
  scout/explore task from sector coverage, spread-out or fleet
  diversification; a loaded one may still be retargeted.
- C_TERRAFORMER_BIG_NEED: a terraformer hull is never built as a generic
  scout/transport/warship; the big-need imperative is its only build path
  and the recorded target must be the big-need planet.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vgap_bot.convergence import _empty_freighter_scout
from vgap_bot.military import (
    FleetComposition,
    MISSION_EXPLORE,
    MilitarySettings,
    ShipTask,
    _empty_logistics_ship,
    cap_waypoint_groups,
    diversify_fleet,
    is_terraformer,
    plan_builds,
    plan_military,
    terraformer_big_need,
)
from vgap_bot.model import Base, Planet, RstFile, Ship
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip


def make_planet(pid: int = 1, owner: int = 1, **kwargs) -> WorldPlanet:
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    kwargs.setdefault("temp", 50)
    return WorldPlanet(planet=Planet(**kwargs))


def make_ship(ship_id: int = 1, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 100)
    kwargs.setdefault("yShip", 100)
    return Ship(**kwargs)


def make_world(
    planets=(),
    ships=(),
    targets=(),
    *,
    player: int = 1,
    turn: int = 1,
    target_positions=None,
) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=player,
        turn=turn,
        rst=RstFile(targets=list(targets)),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={
            planet.id: planet.base
            for planet in planets
            if planet.base is not None
        },
        map=GameMap(target_positions=target_positions or {}),
    )


def task(ship_id: int, *, waypoint=(900, 900), reason="stacked order") -> ShipTask:
    return ShipTask(
        ship_id=ship_id,
        role="transport",
        mission=MISSION_EXPLORE,
        waypoint=waypoint,
        target_id=0,
        enemy=0,
        speed=5,
        reason=reason,
    )


class EmptyFreighterSpreadTests(unittest.TestCase):
    """An empty cargo hull is logistics even outside the idle pass."""

    def _mixed_world(self, *, loaded: bool = False) -> World:
        home = make_planet(Id=5, owner=1)
        home.position = (100, 100)
        other = make_planet(Id=6, owner=1)
        other.position = (200, 100)
        ships = [
            make_ship(index, hull=19, bays=6, eleN=300)
            for index in range(1, 4)
        ]
        for index in (4, 5):
            if loaded:
                ships.append(
                    make_ship(
                        index, hull=16, eleN=300, eleT=10, xShip=150, yShip=100
                    )
                )
            else:
                ships.append(
                    make_ship(index, hull=16, eleN=300, xShip=150, yShip=100)
                )
        world = make_world(
            [home, other],
            ships,
            target_positions={5: (100, 100), 6: (200, 100)},
        )
        world.map.planet_positions = {
            5: (100, 100),
            6: (200, 100),
            10: (500, 500),
            11: (600, 600),
        }
        return world

    def test_cap_waypoint_spreads_empty_transport_to_logistics(self):
        world = self._mixed_world()
        tasks = [task(index) for index in range(1, 6)]
        capped = cap_waypoint_groups(world, tasks)
        cargo = [item for item in capped if item.ship_id in (4, 5)]
        self.assertEqual(len(cargo), 2)
        for item in cargo:
            self.assertEqual(item.role, "logistics")
            self.assertIn(item.waypoint, ((100, 100), (200, 100)))
            self.assertNotIn("explore", item.reason.lower())
            self.assertFalse(
                _empty_freighter_scout(item, world.ships[item.ship_id], world)
            )

    def test_cap_waypoint_does_not_send_empty_transport_to_unknown(self):
        world = self._mixed_world()
        tasks = [task(index) for index in range(1, 6)]
        capped = cap_waypoint_groups(world, tasks)
        unknown = set(world.map.planet_positions.values()) - {
            (100, 100),
            (200, 100),
            (900, 900),
        }
        for item in capped:
            if item.ship_id in (4, 5):
                self.assertNotIn(item.waypoint, unknown)

    def test_diversify_keeps_empty_transport_on_logistics(self):
        world = self._mixed_world()
        tasks = [task(index, waypoint=(700, 700)) for index in range(1, 6)]
        diversified = diversify_fleet(world, tasks)
        cargo = [item for item in diversified if item.ship_id in (4, 5)]
        self.assertEqual(len(cargo), 2)
        for item in cargo:
            self.assertEqual(item.role, "logistics")
            self.assertIn(item.waypoint, ((100, 100), (200, 100)))
            self.assertFalse(
                _empty_freighter_scout(item, world.ships[item.ship_id], world)
            )

    def test_loaded_freighter_is_not_forced_into_the_empty_rule(self):
        for field in ("eleT", "col"):
            with self.subTest(field=field):
                world = self._mixed_world(loaded=(field == "eleT"))
                if field == "col":
                    world.ships[4].ship.col = 5
                    world.ships[5].ship.col = 5
                self.assertFalse(_empty_logistics_ship(world, 4))
                tasks = [
                    task(index, waypoint=(700, 700)) for index in range(1, 6)
                ]
                diversified = diversify_fleet(world, tasks)
                cargo = [
                    item for item in diversified if item.ship_id in (4, 5)
                ]
                for item in cargo:
                    self.assertNotIn(
                        "empty freighter/transport on a logistics run",
                        item.reason,
                    )


class CoverageSkipsEmptyFreighterTests(unittest.TestCase):
    """Sector coverage is a scout job, not a freighter job."""

    def _world(self) -> World:
        home = make_planet(
            Id=5, owner=1, colonists=5000, supplies=1000, credits=5000
        )
        home.position = (100, 100)
        home.base = Base(
            baseID=5, pNum=1, Htech=10, Etech=10, Wtech=10, Ttech=10
        )
        ships = [
            make_ship(index, hull=15, eleN=500, xShip=100 + index * 10)
            for index in range(1, 9)
        ]
        world = make_world(
            [home], ships, target_positions={5: (100, 100)}
        )
        world.map.planet_positions = {5: (100, 100)}
        for index, point in enumerate(
            (
                (200, 150),
                (220, 120),
                (180, 220),
                (260, 90),
                (150, 260),
                (300, 200),
                (120, 300),
                (90, 180),
                (250, 250),
                (140, 140),
            )
        ):
            world.map.planet_positions[20 + index] = point
        return world

    def test_empty_freighters_get_no_sector_route(self):
        world = self._world()
        plan = plan_military(
            world, settings=MilitarySettings(build_ships=False)
        )
        # Six of the eight hulls fly the first wave; the other two used to be
        # handed an "explore sector" route by the coverage fallback.
        routed = {route.ship_id for route in plan.expansion.routes}
        self.assertFalse(routed & {7, 8}, plan.expansion.routes)
        for item in plan.tasks:
            if item.ship_id in (7, 8):
                self.assertNotIn("explore sector", item.reason)


class TerraformerBuildTests(unittest.TestCase):
    """A terraformer hull is built only for the big-need imperative."""

    def _world(self, *, big_need: bool) -> World:
        home = make_planet(
            Id=15,
            owner=1,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            Nmined=5000,
            credits=5000,
            supplies=1000,
        )
        home.position = (100, 100)
        home.base = Base(
            baseID=15, pNum=1, Htech=10, Wtech=1, Ttech=1, Etech=10
        )
        planets = [home]
        positions = {15: (100, 100)}
        if big_need:
            target = make_planet(
                Id=7, owner=1, temp=10, natives=20000, nrace=1
            )
            target.position = (300, 100)
            planets.append(target)
            positions[7] = (300, 100)
        ships = [
            make_ship(1, hull=1, wbanks=1),
            # An owned alchemy ship keeps the support imperative quiet, so
            # the test isolates the terraformer decision.
            make_ship(2, hull=105, eleN=100),
        ]
        return make_world(planets, ships, target_positions=positions)

    def test_no_terraformer_build_without_big_need(self):
        world = self._world(big_need=False)
        builds = plan_builds(world, None, FleetComposition(), max_builds=1)
        self.assertTrue(builds)
        self.assertFalse(
            [build for build in builds if is_terraformer(build.hull, 1)],
            [build.reason for build in builds],
        )

    def test_terraformer_build_targets_the_big_need_planet(self):
        world = self._world(big_need=True)
        builds = plan_builds(world, None, FleetComposition(), max_builds=1)
        terraformers = [
            build for build in builds if is_terraformer(build.hull, 1)
        ]
        self.assertTrue(terraformers, [build.reason for build in builds])
        target = world.planet(7)
        self.assertTrue(terraformer_big_need(target))
        for build in terraformers:
            self.assertEqual(build.target_planet_id, 7)
            self.assertEqual(build.role, "support")
            self.assertIn("big need", build.reason)


if __name__ == "__main__":
    unittest.main()
