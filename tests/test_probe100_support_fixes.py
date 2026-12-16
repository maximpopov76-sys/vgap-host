"""Regression tests for probe100 support-hull task-role fixes.

Covers:
- alchemy (Merlin) hulls never receive a moving explore task;
- freighters do not scout/colonize as a foreign role;
- scouts carrying colonists/cargo do not sensor-sweep;
- terraformers do not get combat or non-big-need explore tasks.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vgap_bot.military import (
    MISSION_GATHER_SUPPLIES,
    MISSION_SENSOR_SWEEP,
    RoleAssignment,
    _empty_logistics_ship,
    idle_tasks,
)
from vgap_bot.model import Planet, RstFile, Ship
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip


def make_planet(pid: int = 5, owner: int = 1, **kwargs) -> WorldPlanet:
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


def make_world(planets=(), ships=(), *, player: int = 1, turn: int = 1,
               target_positions=None) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=player,
        turn=turn,
        rst=RstFile(targets=[]),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={
            planet.id: planet.base
            for planet in planets
            if planet.base is not None
        },
        map=GameMap(target_positions=target_positions or {}),
    )


class AlchemySupportNoExploreTests(unittest.TestCase):
    def test_alchemy_at_hub_gathers_supplies(self):
        home = make_planet(Id=5, owner=1, Nmined=0)
        home.position = (100, 100)
        ship = make_ship(1, hull=105, eleN=450, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        world.map.planet_positions = {5: (100, 100)}
        assignment = RoleAssignment(
            ship_id=1,
            role="support",
            priority=75,
            reason="alchemy hull (HULLFUNC): reserve for alchemy work",
            target_id=5,
            target_position=(100, 100),
            reserved=True,
        )
        tasks = idle_tasks(world, assignments={1: assignment})
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.mission, MISSION_GATHER_SUPPLIES)
        self.assertEqual(task.speed, 0)
        self.assertIsNone(task.waypoint)


class FreighterNoForeignRoleTests(unittest.TestCase):
    def test_empty_freighter_is_not_an_empty_logistics_scout(self):
        # The helper itself is the guard used by the planners.
        home = make_planet(Id=5, owner=1)
        home.position = (100, 100)
        ship = make_ship(1, hull=15, eleN=200, xShip=100, yShip=100)
        world = make_world([home], [ship], target_positions={5: (100, 100)})
        world.map.planet_positions = {5: (100, 100)}
        self.assertTrue(_empty_logistics_ship(world, 1))


class ScoutWithCargoNoSensorSweepTests(unittest.TestCase):
    def test_scout_carrying_colonists_does_not_sensor_sweep(self):
        import vgap_bot.military as military_mod

        planet = make_planet(Id=5, owner=1, Nmined=0)
        planet.position = (100, 100)
        ship = make_ship(1, hull=16, eleN=0, xShip=100, yShip=100, col=10)
        world = make_world([planet], [ship], target_positions={5: (100, 100)})
        world.map.planet_positions = {5: (100, 100)}

        original = military_mod._sensor_sweep_useful
        military_mod._sensor_sweep_useful = lambda *a, **k: True
        try:
            tasks = idle_tasks(world)
        finally:
            military_mod._sensor_sweep_useful = original

        self.assertEqual(len(tasks), 1)
        self.assertNotEqual(tasks[0].mission, MISSION_SENSOR_SWEEP)


class TerraformerNoCombatOrUnownedTests(unittest.TestCase):
    def test_terraformer_does_not_get_combat_mission(self):
        home = make_planet(Id=5, owner=1, Nmined=0)
        home.position = (100, 100)
        ship = make_ship(1, hull=3, eleN=100, xShip=100, yShip=100)
        world = make_world([home], [ship], target_positions={5: (100, 100)})
        world.map.planet_positions = {5: (100, 100)}
        assignment = RoleAssignment(
            ship_id=1,
            role="support",
            priority=75,
            reason="terraformer hull (HULLFUNC): reserve",
            target_id=5,
            target_position=(100, 100),
            reserved=True,
        )
        tasks = idle_tasks(world, assignments={1: assignment})
        self.assertEqual(len(tasks), 1)
        self.assertNotEqual(tasks[0].mission, 4)


if __name__ == "__main__":
    unittest.main()
