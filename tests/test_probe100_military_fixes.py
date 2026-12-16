"""Regression tests for probe100 military fixes.

Covers:
- C_NO_EMPTY_FREIGHTER_SCOUT: empty freighter/transport must not scout.
- C_TERRAFORMER_BIG_NEED: terraformers only target big-need planets and
  must not be handed off/rotated to mild planets.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vgap_bot.model import Planet, RstFile, Ship
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip
from vgap_bot.military import (
    MISSION_EXPLORE,
    ParkingRecord,
    WaypointHistoryBook,
    WaypointRecord,
    _default_defense_task,
    _pingpong_handoff,
    _rotation_task,
    classify_fleet,
    idle_tasks,
    stabilize_waypoint_history,
    terraform_target,
)
from vgap_bot.military import ShipTask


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


class EmptyFreighterScoutRegressionTests(unittest.TestCase):
    def _world(self, hull: int) -> World:
        home = make_planet(Id=5, owner=1)
        home.position = (100, 100)
        ship = make_ship(1, hull=hull, eleN=260, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100), 10: (180, 100)}
        )
        world.map.planet_positions = {5: (100, 100), 10: (180, 100)}
        return world

    def test_empty_freighter_with_unknown_planet_stays_logistics(self):
        world = self._world(hull=59)  # classified as freighter
        roles = classify_fleet([s.ship for s in world.owned_ships])
        self.assertEqual(roles[0].role, "freighter")
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertNotIn("scout planet", task.reason.lower())
        self.assertNotIn("explore", task.reason.lower())
        # must not be a scout task
        self.assertNotEqual(task.role, "scout")
        # should remain logistics/garrison-like, not exploration
        self.assertIn(task.role, ("logistics", "freighter", "transport", "garrison", "defender", "support"))

    def test_empty_transport_with_unknown_planet_stays_logistics(self):
        world = self._world(hull=16)  # classified as transport
        roles = classify_fleet([s.ship for s in world.owned_ships])
        self.assertEqual(roles[0].role, "transport")
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertNotIn("scout planet", task.reason.lower())
        self.assertNotIn("explore", task.reason.lower())
        # must not be a scout task
        self.assertNotEqual(task.role, "scout")
        # should remain logistics/garrison-like, not exploration
        self.assertIn(task.role, ("logistics", "freighter", "transport", "garrison", "defender", "support"))


class TerraformTargetBigNeedTests(unittest.TestCase):
    def test_returns_none_when_only_mild_off_optimum(self):
        mild = make_planet(Id=7, owner=1, temp=20, natives=20000, nrace=1)
        mild.position = (200, 100)
        world = make_world([mild], [], target_positions={7: (200, 100)})
        self.assertIsNone(terraform_target(world, 3, 1, (100, 100)))

    def test_selects_big_need_when_big_need_and_mild_exist(self):
        mild = make_planet(Id=304, owner=1, temp=79, natives=20000, nrace=1)
        mild.position = (150, 100)
        big = make_planet(Id=7, owner=1, temp=13, natives=20000, nrace=1)
        big.position = (300, 100)
        world = make_world(
            [mild, big], [], target_positions={304: (150, 100), 7: (300, 100)}
        )
        target = terraform_target(world, 3, 1, (100, 100))
        self.assertIsNotNone(target)
        self.assertEqual(target.id, 7)


class TerraformerHandoffRegressionTests(unittest.TestCase):
    def _terraformer_world(self):
        # Mild planet 304 (should NEVER be chosen) and big-need planet 7.
        mild = make_planet(Id=304, owner=1, temp=79, natives=20000, nrace=1)
        mild.position = (150, 100)
        big = make_planet(Id=7, owner=1, temp=13, natives=20000, nrace=1)
        big.position = (300, 100)
        ship = make_ship(137, hull=3, eleN=200, xShip=300, yShip=100)
        world = make_world(
            [mild, big],
            [ship],
            target_positions={304: (150, 100), 7: (300, 100)},
        )
        return world, ship

    def test_default_defense_task_terraformer_picks_big_need_not_mild(self):
        world, ship = self._terraformer_world()
        # Move ship away so big-need planet is a real move target.
        ship = make_ship(137, hull=3, eleN=200, xShip=100, yShip=100)
        world = make_world(
            [p for p in world.planets.values()],
            [ship],
            target_positions={304: (150, 100), 7: (300, 100)},
        )
        task = ShipTask(
            ship_id=137,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="terraformer needs new target",
        )
        moved = _default_defense_task(
            world, ship, task, "ping-pong: terraform fallback"
        )
        self.assertEqual(moved.target_id, 7)
        self.assertNotEqual(moved.target_id, 304)
        self.assertIn("big-need", moved.reason)

    def test_default_defense_task_terraformer_at_big_need_holds_not_mild(self):
        world, ship = self._terraformer_world()  # ship already at #7
        task = ShipTask(
            ship_id=137,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="terraformer needs new target",
        )
        moved = _default_defense_task(
            world, ship, task, "ping-pong: terraform fallback"
        )
        # Already at big-need planet #7: hold in place, no mild detour.
        self.assertNotEqual(moved.target_id, 304)
        self.assertIn(moved.target_id, (0, 7))
        self.assertNotIn("#304", moved.reason)

    def test_default_defense_task_terraformer_holds_when_no_big_need(self):
        mild = make_planet(Id=304, owner=1, temp=79, natives=20000, nrace=1)
        mild.position = (150, 100)
        ship = make_ship(137, hull=3, eleN=200, xShip=300, yShip=100)
        world = make_world([mild], [ship], target_positions={304: (150, 100)})
        task = ShipTask(
            ship_id=137,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="terraformer needs new target",
        )
        moved = _default_defense_task(
            world, ship, task, "ping-pong: terraform fallback"
        )
        self.assertEqual(moved.target_id, 0)
        self.assertIsNone(moved.waypoint)
        self.assertEqual(moved.speed, 0)
        self.assertNotIn("#304", moved.reason)

    def test_pingpong_handoff_terraformer_does_not_target_mild(self):
        world, ship = self._terraformer_world()
        task = ShipTask(
            ship_id=137,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=(300, 100),
            target_id=7,
            enemy=0,
            speed=4,
            reason="terraformer pingpong",
        )
        record = WaypointRecord(last="300:100", prior="150:100")
        moved = _pingpong_handoff(
            world, ship, task, record, "A-B-A ping-pong"
        )
        self.assertNotEqual(moved.target_id, 304)
        # must go to big-need or hold
        self.assertTrue(moved.target_id == 7 or moved.target_id == 0)

    def test_stabilize_waypoint_history_handoff_terraformer_not_mild(self):
        world, ship = self._terraformer_world()
        task = ShipTask(
            ship_id=137,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=(150, 100),
            target_id=304,
            enemy=0,
            speed=4,
            reason="terraformer pingpong",
        )
        book = WaypointHistoryBook()
        book.entries[137] = WaypointRecord(
            last="300,100",
            prior="150,100",
            strikes=2,
        )
        # This is an A-B-A return to 150,100 after strikes exhausted -> handoff
        result = stabilize_waypoint_history(world, [task], book, turn=10)
        self.assertEqual(len(result), 1)
        moved = result[0]
        self.assertNotEqual(moved.target_id, 304)
        self.assertTrue(moved.target_id == 7 or moved.target_id == 0)

    def test_rotation_terraformer_does_not_target_mild(self):
        world, ship = self._terraformer_world()
        task = ShipTask(
            ship_id=137,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="terraformer parked",
        )
        record = ParkingRecord(key="k", since=1, turns=10)
        rotated = _rotation_task(
            world,
            [task],
            ship,
            task,
            record,
            threats=(),
            one_way=False,
            contract=None,
        )
        self.assertNotEqual(rotated.target_id, 304)
        # Should not patrol/defend mild planet; big-need or hold are ok.
        self.assertTrue(rotated.target_id in (0, 7))


if __name__ == "__main__":
    unittest.main()
