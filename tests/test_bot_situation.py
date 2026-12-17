"""Tests for the situation assessment and role allocator (FIX-106).

The pipeline is assessment -> one unambiguous role per ship -> task.  These
tests pin the hierarchy: refuel before everything on a dry tank, support
hulls (alchemy/refinery by HULLFUNC) reserved, a warship under a severe
local threat becomes defender/interceptor, a fueled scout with no threat
stays a scout, and a cargo ship on a route is logistics.  The allocator
must cover every owned ship exactly once.
"""

from __future__ import annotations

import json
import unittest

from vgap_bot.expansion import ExpansionPlan, LogisticsRoute
from vgap_bot.military import (
    HULLS,
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    MISSION_INTERCEPT,
    ROLE_NAMES,
    allocate_roles,
    assess_balance,
    assess_situation,
    assess_threats,
    classify_fleet,
    plan_military,
    task_commands,
)
from vgap_bot.model import Planet, RstFile, Ship, Target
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


def make_target(target_id=100, owner=2, hull=1, x=120, y=100) -> Target:
    return Target(
        id=target_id, owner=owner, hull=hull, x=x, y=y, speed=5, heading=0
    )


def make_world(planets=(), ships=(), targets=(), *, player=1, positions=None):
    planets = list(planets)
    ships = list(ships)
    world = World(
        player=player,
        turn=1,
        rst=RstFile(targets=list(targets)),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={
            planet.id: planet.base
            for planet in planets
            if planet.base is not None
        },
        map=GameMap(target_positions=positions or {}),
    )
    return world


def allocate(world):
    """Run the assess -> allocate pipeline exactly as plan_military does."""
    roles = classify_fleet(ship.ship for ship in world.owned_ships)
    threats = assess_threats(world)
    balance = assess_balance(world, roles, threats)
    situation = assess_situation(world, roles, threats, balance)
    return allocate_roles(world, roles, threats, balance, situation), situation


class SituationAllocatorTests(unittest.TestCase):
    def test_safe_situation_fueled_scout_is_scout(self):
        home = make_planet(Id=5, owner=1, Nmined=500)
        ship = make_ship(1, hull=1, wbanks=1, eleN=260)
        world = make_world(
            [home], [ship], positions={5: (100, 100)}
        )
        world.map.planet_positions = {10: (180, 100)}
        assignments, situation = allocate(world)
        self.assertEqual(situation.mode, "safe")
        self.assertEqual(situation.threat_level, 0)
        self.assertEqual(situation.ship(1).fuel, 260)
        self.assertEqual(
            situation.ship(1).reachable_scout_target, (10, (180, 100))
        )
        self.assertEqual(assignments[1].role, "scout")
        self.assertIn("scout", assignments[1].reason)

        # Integration: the scout flies to the unknown planet, it is not
        # parked in a home defence while the situation is safe.
        plan = plan_military(world)
        self.assertEqual(plan.assignments[1].role, "scout")
        self.assertEqual(plan.situation.mode, "safe")
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.waypoint, (180, 100))
        self.assertGreater(task.speed, 0)
        self.assertEqual(task.assigned_role, "scout")
        self.assertEqual(task.situation["mode"], "safe")
        self.assertEqual(task.situation["fuel"], 260)

    def test_threat_nearby_warship_intercepts_when_winning(self):
        ship = make_ship(1, hull=13, wbanks=8, tube=6, eleN=260)
        world = make_world(
            [], [ship], targets=[make_target(100, owner=2, hull=1)]
        )
        assignments, situation = allocate(world)
        self.assertIn(situation.mode, ("contested", "emergency"))
        self.assertGreaterEqual(situation.threat_level, 2)
        self.assertEqual(assignments[1].role, "interceptor")
        self.assertEqual(assignments[1].target_id, 100)

        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_INTERCEPT)
        self.assertEqual(task.target_id, 100)

    def test_threat_nearby_weak_warship_defends(self):
        ship = make_ship(1, hull=2, wbanks=4, tube=2, eleN=180)
        world = make_world(
            [], [ship], targets=[make_target(100, owner=2, hull=13)]
        )
        assignments, situation = allocate(world)
        self.assertEqual(situation.mode, "emergency")
        self.assertEqual(assignments[1].role, "defender")
        self.assertIn("local threat", assignments[1].reason)

    def test_low_fuel_is_refuel(self):
        home = make_planet(Id=5, owner=1, Nmined=1500)
        ship = make_ship(1, hull=1, wbanks=1, eleN=0)
        world = make_world([home], [ship], positions={5: (100, 100)})
        assignments, _situation = allocate(world)
        self.assertEqual(assignments[1].role, "refuel")
        self.assertTrue(assignments[1].reserved)
        self.assertIn("fuel 0", assignments[1].reason)

        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        # A mission-11 beam-up is only legal at a neutral/unowned world.  At
        # home the refuel role now keeps a useful mission 1 hold (and loads
        # fuel only for a real leg), never a full tank.
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.assigned_role, "refuel")
        self.assertNotEqual(task.load.get(0x0B, 0), HULLS[1].fuel)

    def test_low_fuel_warship_reserves_the_last_neutronium(self):
        # Below the reserve a dry non-expansion ship must not drink the
        # stock colony ships need (seed 407: loaded transports stuck).
        home = make_planet(Id=5, owner=1, Nmined=500)
        ship = make_ship(1, hull=1, wbanks=1, eleN=0)
        world = make_world([home], [ship], positions={5: (100, 100)})
        assignments, _situation = allocate(world)
        self.assertEqual(assignments[1].role, "garrison")
        self.assertIn("reserve", assignments[1].reason)

    def test_support_hulls_are_support_not_freighters(self):
        home = make_planet(Id=5, owner=1, Nmined=500, colonists=5000)
        target = make_planet(Id=17, owner=0, temp=50)
        # Hull 105 is the Merlin (Alchemy) and hull 104 the Neutronium
        # Refinery in the standard HULLFUNC defaults.
        merlin = make_ship(1, hull=105, wbanks=8, eleN=450)
        refinery = make_ship(2, hull=104, wbanks=6, eleN=800)
        world = make_world(
            [home, target],
            [merlin, refinery],
            positions={5: (100, 100), 17: (300, 300)},
        )
        assignments, _ = allocate(world)
        for ship_id in (1, 2):
            self.assertEqual(assignments[ship_id].role, "support")
            self.assertTrue(assignments[ship_id].reserved)
            self.assertNotIn(
                assignments[ship_id].role, ("colonizer", "logistics")
            )

        # Integration: expansion must not spend them as cargo hulls even
        # though both have large holds.
        plan = plan_military(world)
        used = {m.ship_id for m in plan.expansion.missions}
        used |= {r.ship_id for r in plan.expansion.recalls}
        used |= {r.ship_id for r in plan.expansion.routes}
        self.assertTrue(used.isdisjoint({1, 2}))
        for task in plan.tasks:
            if task.ship_id in (1, 2):
                self.assertNotEqual(task.mission, 6)  # colonize

    def test_cargo_ship_is_logistics(self):
        home = make_planet(Id=5, owner=1, Nmined=500)
        ship = make_ship(1, hull=17, eleN=600, eleT=100, xShip=200, yShip=100)
        world = make_world([home], [ship], positions={5: (100, 100)})
        assignments, _ = allocate(world)
        self.assertEqual(assignments[1].role, "logistics")
        self.assertEqual(assignments[1].target_id, 5)
        self.assertEqual(assignments[1].target_position, (100, 100))

    def test_ship_on_logistics_route_stays_logistics(self):
        home = make_planet(Id=5, owner=1, Nmined=500)
        colony = make_planet(Id=9, owner=1, Nmined=500)
        ship = make_ship(1, hull=17, eleN=600, eleS=50, xShip=300, yShip=100)
        world = make_world(
            [home, colony],
            [ship],
            positions={5: (100, 100), 9: (300, 100)},
        )
        expansion = ExpansionPlan(
            logistics=[
                LogisticsRoute(
                    planet_id=9, home_planet_id=5, ship_id=1
                )
            ]
        )
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        threats = assess_threats(world)
        balance = assess_balance(world, roles, threats)
        situation = assess_situation(
            world, roles, threats, balance, expansion=expansion
        )
        assignments = allocate_roles(
            world, roles, threats, balance, situation, expansion=expansion
        )
        self.assertEqual(assignments[1].role, "logistics")
        # At the colony the route job is to fly home and reload.
        self.assertEqual(assignments[1].target_id, 5)
        self.assertEqual(situation.logistics_routes, 1)

    def test_allocator_covers_every_owned_ship_once(self):
        home = make_planet(Id=5, owner=1, Nmined=1500, colonists=5000)
        ships = [
            make_ship(1, hull=1, wbanks=1, eleN=260),                # scout
            make_ship(2, hull=13, wbanks=8, tube=6, eleN=260),       # warship
            make_ship(3, hull=17, eleN=600, eleT=100, xShip=200, yShip=100),
            make_ship(4, hull=16, eleN=0),                           # dry
            make_ship(5, hull=105, wbanks=8, eleN=450),              # support
            make_ship(6, hull=17, eleN=600, xShip=400, yShip=400),   # freighter
            make_ship(7, hull=17, eleN=600, col=100, xShip=150, yShip=150),
        ]
        world = make_world([home], ships, positions={5: (100, 100)})
        world.map.planet_positions = {10: (180, 100)}
        assignments, situation = allocate(world)
        owned_ids = {ship.ID for ship in ships}
        self.assertEqual(set(assignments), owned_ids)
        self.assertEqual(len(assignments), len(owned_ids))
        for assignment in assignments.values():
            self.assertIn(assignment.role, ROLE_NAMES)
            self.assertIsInstance(assignment.priority, int)
            self.assertTrue(assignment.reason.strip())
        # Spot-check the hierarchy inside the mixed fleet.
        self.assertEqual(assignments[1].role, "scout")
        self.assertEqual(assignments[4].role, "refuel")
        self.assertEqual(assignments[5].role, "support")
        self.assertEqual(assignments[3].role, "logistics")

        plan = plan_military(world)
        self.assertEqual(set(plan.assignments), owned_ids)
        self.assertEqual(plan.situation.owned_ships, len(owned_ids))
        self.assertEqual(plan.situation.ship_slots_left, 500 - len(owned_ids))

    def test_lizard_warship_at_planet_is_hisser(self):
        planet = make_planet(Id=82, owner=2, Nmined=500)
        ship = make_ship(
            1, owner=2, hull=21, wbanks=4, eleN=120
        )
        world = make_world(
            [planet], [ship], player=2, positions={82: (100, 100)}
        )
        assignments, _ = allocate(world)
        self.assertEqual(assignments[1].role, "hisser")
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, 9)  # Hissssss (E3)
        self.assertEqual(task.assigned_role, "hisser")

    def test_decisions_carry_situation_and_assigned_role(self):
        home = make_planet(Id=5, owner=1, Nmined=500)
        ship = make_ship(1, hull=1, wbanks=1, eleN=260)
        world = make_world([home], [ship], positions={5: (100, 100)})
        world.map.planet_positions = {10: (180, 100)}
        plan = plan_military(world)
        decisions: list = []
        task_commands(
            plan.tasks, decisions=decisions, turn=1, race=1
        )
        self.assertTrue(decisions)
        for decision in decisions:
            self.assertEqual(decision.inputs.get("assigned_role"), "scout")
            situation = decision.inputs.get("situation")
            self.assertIsNotNone(situation)
            self.assertEqual(situation["mode"], "safe")
            self.assertEqual(situation["fuel"], 260)
            self.assertIn("threat_level", situation)
            self.assertIn("assigned role: scout", decision.reason)
            # Backward compatible schema: the whole record stays JSON.
            json.dumps(decision.to_dict())


if __name__ == "__main__":
    unittest.main()
