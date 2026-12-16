"""Regression tests for probe100 fuel-planning fixes.

These tests do not depend on /tmp probe archives; they build minimal
in-memory worlds.
"""

from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vgap_bot.economy import plan_economy
from vgap_bot.expansion import CargoMission, ExpansionPlan
from vgap_bot.military import (
    MISSION_EXPLORE,
    expansion_tasks,
    fuel_usage,
)
from vgap_bot.model import Base, Planet, RstFile, Ship
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip


def make_planet(pid: int = 1, owner: int = 0, **kwargs) -> WorldPlanet:
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("temp", 50)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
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
    *,
    player: int = 1,
    positions: dict[int, tuple[int, int]] | None = None,
) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=player,
        turn=1,
        rst=RstFile(),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={
            planet.id: planet.base
            for planet in planets
            if planet.base is not None
        },
        map=GameMap(planet_positions=positions or {}),
    )


class BootstrapCargoFuelTests(unittest.TestCase):
    def _mission_world(self, *, home_n: int = 586, ship_n: int = 0):
        home = make_planet(
            Id=17,
            owner=1,
            colonists=5000,
            supplies=2000,
            credits=3000,
            Nmined=home_n,
            temp=50,
        )
        home.base = Base(baseID=17, pNum=1)
        target = make_planet(Id=304, owner=1, temp=50)
        ship = make_ship(
            350,
            owner=1,
            hull=16,
            eng=9,
            eleN=ship_n,
            xShip=100,
            yShip=100,
        )
        world = make_world(
            [home, target],
            [ship],
            player=1,
            positions={17: (100, 100), 304: (193, 100)},
        )
        world.planets[17].position = (100, 100)
        world.planets[304].position = (193, 100)
        return world, ship

    def test_bootstrap_freighter_loads_fuel_for_loaded_mass(self):
        world, ship = self._mission_world(home_n=586, ship_n=0)
        plan = ExpansionPlan(
            missions=[
                CargoMission(
                    ship_id=350,
                    home_planet_id=17,
                    target_planet_id=304,
                    waypoint=(193, 100),
                    colonists=100,
                    supplies=100,
                    credits=0,
                    develop=True,
                    reason="bootstrap run to colony #304",
                )
            ]
        )
        tasks = expansion_tasks(world, plan, plan_economy(world))
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertGreater(task.speed, 0)
        self.assertEqual(task.mission, MISSION_EXPLORE)

        target_fuel = task.load.get(0x0B, ship.eleN)
        loaded = replace(ship, col=100, eleS=100)
        burn = fuel_usage(loaded, 93, task.speed, extra_fuel=target_fuel)
        self.assertGreaterEqual(target_fuel, burn + (burn + 4) // 5)
        # Old broken calculation gave 11 kt for empty mass at warp 7.
        self.assertGreaterEqual(target_fuel, 20)
        # Speed must be payable with the actual fuel on board.
        self.assertLessEqual(burn, target_fuel)

    def test_bootstrap_freighter_waits_instead_of_flying_dry(self):
        world, _ship = self._mission_world(home_n=5, ship_n=0)
        plan = ExpansionPlan(
            missions=[
                CargoMission(
                    ship_id=350,
                    home_planet_id=17,
                    target_planet_id=304,
                    waypoint=(193, 100),
                    colonists=100,
                    supplies=100,
                    credits=0,
                    develop=True,
                    reason="bootstrap run to colony #304",
                )
            ]
        )
        tasks = expansion_tasks(world, plan, plan_economy(world))
        # No moving task with insufficient fuel for loaded trip is allowed.
        for task in tasks:
            if task.speed <= 0:
                continue
            loaded = replace(world.ships[350].ship, col=100, eleS=100)
            target_fuel = task.load.get(0x0B, world.ships[350].ship.eleN)
            burn = fuel_usage(
                loaded, 93, task.speed, extra_fuel=target_fuel
            )
            self.assertLessEqual(burn, target_fuel)
        moving = [t for t in tasks if t.speed > 0]
        self.assertEqual(moving, [])

    def test_recall_with_mineral_cargo_accounts_for_mass(self):
        home = make_planet(Id=17, owner=1, Nmined=586, temp=50)
        home.base = Base(baseID=17, pNum=1)
        world = make_world(
            [home],
            [
                make_ship(
                    350,
                    owner=1,
                    hull=16,
                    eng=9,
                    eleN=0,
                    xShip=100,
                    yShip=100,
                )
            ],
            player=1,
            positions={17: (100, 100)},
        )
        world.planets[17].position = (100, 100)
        # Recall carries duranium cargo (massful) back home.
        plan = ExpansionPlan(
            recalls=[
                type(
                    "Recall",
                    (),
                    {
                        "ship_id": 350,
                        "home_planet_id": 17,
                        "waypoint": (100, 100),
                        "distance": 93.2,
                        "reason": "recall cargo",
                        "load_planet_id": 17,
                        "load": {0x0D: 200},
                        "planet_load": {},
                    },
                )()
            ]
        )
        tasks = expansion_tasks(world, plan, plan_economy(world))
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertGreater(task.speed, 0)
        loaded = replace(world.ships[350].ship, eleD=200)
        target_fuel = task.load.get(0x0B, world.ships[350].ship.eleN)
        burn = fuel_usage(loaded, 93.2, task.speed, extra_fuel=target_fuel)
        self.assertGreaterEqual(target_fuel, burn + (burn + 4) // 5)
        # Must be more than empty-mass old calculation (11 kt).
        self.assertGreaterEqual(target_fuel, 20)


if __name__ == "__main__":
    unittest.main()
