"""Tests for the expansion planner (expert E4/E5/E7).

Unit tests cover sector coverage, target ranking, freighter sizing and the
cargo/colony orders.  The integration test copies ``games/G1`` into
``/tmp/opencode/expansion`` (the live game is read-only), lets the bot play
ten turns for races 2..11 and checks with PHost that the scouts really
spread out, planets were found and more than one colony was founded.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from vgap_bot import PlayerBot, World, parse_rst
from vgap_bot import hull_roles
from vgap_bot.expansion import (
    COLONY_CREDIT,
    COLONY_RESOURCE,
    HAUL_CREDIT_RESERVE,
    PLANET_CARGO_CREDITS,
    SHIP_CARGO_CREDITS,
    RouteBook,
    _hauler_load,
    bootstrap_need,
    bootstrap_package,
    choose_engine,
    choose_freighter_hull,
    colony_role,
    colony_value,
    coverage_targets,
    development_package,
    is_developed,
    plan_coverage,
    plan_expansion,
    rank_targets,
    route_state_path,
    tax_potential,
    turns_at_warp,
    warp_for_distance,
)
from vgap_bot.military import (
    ENGINES,
    HULLS,
    MilitarySettings,
    fuel_usage,
    plan_leg_fuel,
    plan_military,
)
from vgap_bot.model import Base, Planet, RstFile, Ship
from vgap_bot.trn import trn_from_rst, read_trn, write_trn
from vgap_bot.world import GameMap, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"
#: The integration sandbox requested for the expansion run.
SANDBOX = Path(os.environ.get("VGAP_EXPANSION_SANDBOX", "/tmp/opencode/expansion"))


# ---------------------------------------------------------------------------
# Synthetic helpers
# ---------------------------------------------------------------------------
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
    kwargs.setdefault("xShip", 2000)
    kwargs.setdefault("yShip", 2000)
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


def with_position(planet: WorldPlanet, position: tuple[int, int]) -> WorldPlanet:
    planet.position = position
    return planet


# ---------------------------------------------------------------------------
# Synthetic ship list for the hull-role profile
# ---------------------------------------------------------------------------
def profile_hull_record(
    name: str,
    *,
    mass: int = 100,
    tech: int = 1,
    cargo: int = 0,
    bays: int = 0,
    tubes: int = 0,
    beams: int = 0,
    engines: int = 2,
    cost: int = 100,
    fuel: int = 100,
) -> bytes:
    """One 60-byte ``hullspec.dat`` record (same layout as the game)."""
    values = [
        0, 0, 10, 10, 10, fuel, 0, engines, mass, tech, cargo, bays, tubes,
        beams, cost,
    ]
    return name.encode("ascii")[:30].ljust(30, b"\0") + struct.pack(
        "<15H", *values
    )


def profile_engine_record(
    name: str, *, tech: int, cost: int = 10, fuel: tuple[int, ...]
) -> bytes:
    """One 66-byte ``engspec.dat`` record."""
    return (
        name.encode("ascii")[:20].ljust(20, b"\0")
        + struct.pack("<5H", cost, 1, 1, 1, tech)
        + struct.pack("<9I", *fuel)
    )


def make_hull_profile(root, hulls, engines, rows):
    """Write a synthetic ship list and return its loaded hull profile."""
    directory = Path(root) / "game"
    directory.mkdir(parents=True, exist_ok=True)
    count = max(hulls) if hulls else 0
    (directory / "hullspec.dat").write_bytes(
        b"".join(hulls.get(index, b"\0" * 60) for index in range(1, count + 1))
    )
    (directory / "engspec.dat").write_bytes(b"".join(engines))
    truehull = b""
    for race in range(1, 12):
        values = list(rows.get(race, []))[:20]
        values += [0] * (20 - len(values))
        truehull += struct.pack("<20H", *values)
    (directory / "truehull.dat").write_bytes(truehull)
    return hull_roles.load_profile(directory, use_cache=False)


# ---------------------------------------------------------------------------
# E5: warp and turns
# ---------------------------------------------------------------------------
class WarpRuleTests(unittest.TestCase):
    def test_expert_examples(self):
        self.assertEqual(warp_for_distance(64), 8)
        self.assertEqual(warp_for_distance(70), 9)
        self.assertEqual(warp_for_distance(90), 7)
        self.assertEqual(warp_for_distance(5), 3)
        self.assertEqual(warp_for_distance(162), 9)

    def test_minimum_warp_and_stillness(self):
        self.assertEqual(warp_for_distance(1), 0)
        self.assertEqual(warp_for_distance(2), 2)  # never warp 1
        self.assertEqual(warp_for_distance(None), 0)

    def test_turns_at_warp(self):
        self.assertEqual(turns_at_warp(81, 9), 1)
        self.assertEqual(turns_at_warp(82, 9), 2)
        self.assertEqual(turns_at_warp(162, 9), 2)
        self.assertEqual(turns_at_warp(90, 7), 2)


# ---------------------------------------------------------------------------
# Multi-turn fuel load (user rule: minimum to neutral, reserve to dry)
# ---------------------------------------------------------------------------
class MultiTurnFuelRuleTests(unittest.TestCase):
    """The fuel load follows what the destination can give back."""

    def _world(self):
        home = with_position(
            make_planet(5, owner=1, Nmined=5000), (1000, 1000)
        )
        ship = make_ship(10, hull=17, eleN=0, xShip=1000, yShip=1000)
        return make_world([home], [ship]), ship, home

    def _one_way(self, ship, plan) -> int:
        return fuel_usage(ship, 100, plan.warp)

    def _burn(self, ship, plan) -> int:
        """One-way burn with the planned fuel load actually on board."""
        return fuel_usage(
            ship,
            100,
            plan.warp,
            extra_fuel=max(0, plan.fuel_target - ship.eleN),
        )

    def _margin(self, plan) -> int:
        match = re.search(r"margin (\d+) kt \(\+20%\)", plan.reason)
        self.assertIsNotNone(match, plan.reason)
        return int(match.group(1))

    def test_unscouted_target_takes_the_one_way_burn_with_margin(self):
        world, ship, home = self._world()
        plan = plan_leg_fuel(world, ship, 100, None, home=home)
        self.assertGreater(plan.warp, 0)
        burn = self._burn(ship, plan)
        self.assertLessEqual(burn, plan.fuel_target)
        self.assertGreaterEqual(plan.fuel_target, burn + self._margin(plan))
        self.assertIn("one-way", plan.reason)
        self.assertNotIn("way back", plan.reason)
        self.assertIn("+20%", plan.reason)

    def test_neutral_target_is_treated_like_an_unscouted_one(self):
        world, ship, home = self._world()
        neutral = with_position(
            make_planet(17, owner=0, Nmined=5000), (1100, 1000)
        )
        world.planets[neutral.id] = neutral
        plan = plan_leg_fuel(world, ship, 100, neutral, home=home)
        # Neutral worlds still get the mass-aware one-way +20 % margin.
        self.assertGreater(plan.warp, 0)
        self.assertLessEqual(self._burn(ship, plan), plan.fuel_target)
        self.assertIn("neutral #17", plan.reason)
        self.assertIn("+20%", plan.reason)
        self.assertNotIn("way back", plan.reason)

    def test_known_target_that_can_refuel_takes_one_way_plus_20_percent(self):
        world, ship, home = self._world()
        rich = with_position(
            make_planet(17, owner=1, Nmined=5000), (1100, 1000)
        )
        world.planets[rich.id] = rich
        plan = plan_leg_fuel(world, ship, 100, rich, home=home)
        self.assertTrue(plan.refuel)
        burn = self._burn(ship, plan)
        self.assertLessEqual(burn, plan.fuel_target)
        self.assertGreaterEqual(plan.fuel_target, burn + self._margin(plan))
        self.assertIn(
            f"margin {self._margin(plan)} kt (+20%)", plan.reason
        )

    def test_known_target_without_refuel_keeps_the_way_back(self):
        world, ship, home = self._world()
        dry = with_position(
            make_planet(18, owner=1, Nmined=0, Nground=0), (1100, 1000)
        )
        world.planets[dry.id] = dry
        plan = plan_leg_fuel(world, ship, 100, dry, home=home)
        self.assertFalse(plan.refuel)
        burn = self._burn(ship, plan)
        self.assertLessEqual(burn, plan.fuel_target)
        self.assertGreaterEqual(plan.fuel_target, 2 * burn)
        self.assertIn("way back", plan.reason)


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------
class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.home = with_position(make_planet(1, owner=1), (2000, 2000))
        positions = {1: (2000, 2000)}
        planets = [self.home]
        for index in range(30):
            angle = 2 * math.pi * index / 30
            position = (
                int(2000 + 100 * math.cos(angle)),
                int(2000 + 100 * math.sin(angle)),
            )
            planet = make_planet(10 + index)
            planet.position = position
            positions[planet.id] = position
            planets.append(planet)
        # Outside the 162 ly radius: never scouted in this plan.
        far = make_planet(999)
        far.position = (2300, 2000)
        positions[999] = far.position
        planets.append(far)
        # Unscanned planets live only on the client map (FIX-107): a real
        # RST lists a world only while an own ship orbits it, and those
        # scanned worlds are excluded from coverage.
        self.world = make_world([self.home], positions=positions)
        self.scouts = [101, 102, 103]
        for ship_id in self.scouts:
            self.world.ships[ship_id] = WorldShip(
                make_ship(ship_id, hull=15, eleN=200)
            )

    def test_all_planets_inside_radius_are_covered_exactly_once(self):
        routes = plan_coverage(self.world, self.scouts)
        covered = [
            planet_id for route in routes for planet_id in route.planet_ids
        ]
        inside = {
            planet_id
            for planet_id, _position, _distance in coverage_targets(
                self.world
            )
        }
        self.assertEqual(len(routes), 3)
        self.assertEqual(len(covered), len(set(covered)))
        self.assertEqual(set(covered), inside)
        self.assertNotIn(999, covered)

    def test_each_scout_gets_its_own_sector_and_vector(self):
        routes = plan_coverage(self.world, self.scouts)
        self.assertEqual(
            [route.sector for route in routes], [0, 1, 2]
        )
        self.assertEqual(
            len({route.ship_id for route in routes}), len(routes)
        )
        bearings = []
        for route in routes:
            first = route.first_leg
            self.assertIsNotNone(first)
            dx = first.position[0] - 2000
            dy = first.position[1] - 2000
            bearings.append(math.degrees(math.atan2(dy, dx)) % 360)
        for index, left in enumerate(bearings):
            for right in bearings[index + 1 :]:
                difference = abs(left - right) % 360
                self.assertGreater(
                    min(difference, 360 - difference),
                    30,
                    f"scouts fly too close: {bearings}",
                )

    def test_coverage_anchors_on_home_hub_not_scattered_average(self):
        # FIX-101 (seed 101): extra starting planets are scattered over
        # the map; averaging them puts the coverage centre hundreds of
        # light-years from every scout and its first legs unreachable.
        hub = with_position(
            make_planet(1, owner=1, colonists=10000), (1000, 1000)
        )
        hub.base = Base(baseID=1, pNum=1)
        far_owned = with_position(make_planet(2, owner=1), (3000, 3000))
        near = make_planet(3)
        near.position = (1050, 1000)
        # Planet 3 is unscanned: map position only, no RST record.
        world = make_world(
            [hub, far_owned],
            positions={1: (1000, 1000), 2: (3000, 3000), 3: (1050, 1000)},
        )
        world.ships[101] = WorldShip(
            make_ship(101, hull=15, eleN=200, xShip=1000, yShip=1000)
        )
        routes = plan_coverage(world, [101])
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].first_leg.planet_id, 3)
        self.assertAlmostEqual(routes[0].first_leg.distance, 50.0)

    def test_routes_are_ordered_by_distance(self):
        routes = plan_coverage(self.world, self.scouts)
        for route in routes:
            self.assertGreaterEqual(len(route.legs), 1)
            self.assertTrue(all(leg.warp >= 2 for leg in route.legs))
            self.assertTrue(all(leg.turns >= 1 for leg in route.legs))

    def test_scanned_planets_are_not_covered_again(self):
        # FIX-107: a world already in the RST (a scout is in orbit) must
        # not be assigned to another scout; coverage is for unscanned
        # map planets only.
        scanned = make_planet(500)
        scanned.position = (2050, 2000)
        self.world.planets[500] = scanned
        covered = [
            pid for pid, _pos, _dist in coverage_targets(self.world)
        ]
        self.assertNotIn(500, covered)

    def test_nearest_scout_gets_the_sector(self):
        # FIX-107: sector assignment follows the scouts' physical
        # positions, so a scout already inside a sector keeps it.
        west = WorldShip(make_ship(201, hull=15, eleN=200, xShip=1900, yShip=2000))
        east = WorldShip(make_ship(202, hull=15, eleN=200, xShip=2100, yShip=2000))
        self.world.ships[201] = west
        self.world.ships[202] = east
        routes = plan_coverage(self.world, [201, 202])
        west_first = {r.ship_id: r.first_leg.position[0] for r in routes}
        self.assertLess(west_first[201], 2000)
        self.assertGreater(west_first[202], 2000)


# ---------------------------------------------------------------------------
# Target ranking
# ---------------------------------------------------------------------------
class TargetRankingTests(unittest.TestCase):
    def setUp(self):
        self.home = with_position(make_planet(1, owner=1, colonists=5000), (1000, 1000))
        self.home.base = Base(baseID=1, pNum=1)
        planets = [
            self.home,
            # rich native world: best
            make_planet(
                2, natives=60_000, nrace=6, temp=50, Nground=1000, Mground=2000
            ),
            # mineral world without natives
            make_planet(3, temp=40, Tground=4000, Dground=3000),
            # empty but temperate
            make_planet(4, temp=50),
            # amorphous natives: settlers would be eaten
            make_planet(5, natives=50_000, nrace=5, temp=50),
            # hostile climate: no room for a colony
            make_planet(6, temp=0),
        ]
        positions = {planet.id: (1000 + 50 * planet.id, 1000) for planet in planets}
        self.world = make_world(planets, positions=positions)

    def test_natives_and_minerals_outrank_empty_worlds(self):
        targets = rank_targets(self.world)
        by_id = {target.planet_id: target for target in targets}
        self.assertIn(2, by_id)
        self.assertIn(3, by_id)
        self.assertIn(4, by_id)
        self.assertNotIn(5, by_id)
        self.assertNotIn(6, by_id)
        self.assertGreater(by_id[2].score, by_id[3].score)
        self.assertGreater(by_id[3].score, by_id[4].score)
        self.assertEqual(targets[0].planet_id, 2)

    def test_developing_colony_stays_on_the_list(self):
        colony = with_position(
            make_planet(7, owner=1, colonists=40, supplies=10, temp=50),
            (900, 900),
        )
        self.world.planets[7] = colony
        targets = rank_targets(self.world)
        developing = [target for target in targets if target.developing]
        self.assertEqual([target.planet_id for target in developing], [7])
        self.assertGreater(developing[0].colonist_need, 0)

    def test_far_developing_colony_does_not_block_a_free_world(self):
        # FIX-107 (seed 201): a scattered starting world ~800 ly from the
        # hub is developing but unreachable on one tank; it used to head
        # the list every turn and starve reachable claims.
        far = with_position(
            make_planet(7, owner=1, colonists=40, supplies=10, temp=50),
            (3000, 1000),
        )
        self.world.planets[7] = far
        self.world.map.planet_positions[7] = (3000, 1000)
        targets = rank_targets(self.world)
        developing = [t.planet_id for t in targets if t.developing]
        self.assertIn(7, developing)
        self.assertLess(targets.index(
            next(t for t in targets if t.planet_id == 2)
        ), targets.index(next(t for t in targets if t.planet_id == 7)))

    def test_productive_colony_is_dropped(self):
        colony = with_position(
            make_planet(
                8,
                owner=1,
                colonists=20000,
                supplies=200,
                factories=120,
                mines=120,
                temp=50,
            ),
            (900, 900),
        )
        self.world.planets[8] = colony
        self.assertNotIn(
            8, [target.planet_id for target in rank_targets(self.world)]
        )


# ---------------------------------------------------------------------------
# Freighter sizing
# ---------------------------------------------------------------------------
class FreighterHullTests(unittest.TestCase):
    def setUp(self):
        self.hulls = {
            1: SimpleNamespace(cargo=70),
            2: SimpleNamespace(cargo=200),
            3: SimpleNamespace(cargo=1200),
            4: SimpleNamespace(cargo=900),
        }

    def test_small_then_medium_then_large(self):
        allowed = [1, 2, 3, 4]
        self.assertEqual(choose_freighter_hull(self.hulls, allowed, 50), 1)
        self.assertEqual(choose_freighter_hull(self.hulls, allowed, 150), 2)
        self.assertEqual(choose_freighter_hull(self.hulls, allowed, 500), 4)

    def test_never_above_one_thousand(self):
        self.assertIsNone(
            choose_freighter_hull(self.hulls, [1, 2, 3], 1100)
        )
        self.assertIsNone(
            choose_freighter_hull(self.hulls, [1, 3], 150)
        )

    def test_respects_the_race_hull_list(self):
        self.assertEqual(
            choose_freighter_hull(self.hulls, [1, 4], 150), 4
        )


class ScoutEngineTests(unittest.TestCase):
    """User rule: a light scout gets Quantum Drive 7, never a luxury drive."""

    def test_light_scout_gets_quantum_seven(self):
        self.assertEqual(
            choose_engine(ENGINES, 7, hull_mass=30, hull_engines=1), 7
        )

    def test_light_scout_keeps_the_cheapest_before_tech_seven(self):
        self.assertEqual(
            choose_engine(ENGINES, 6, hull_mass=30, hull_engines=1), 1
        )

    def test_light_scout_never_gets_a_luxury_drive(self):
        # Tech 10 allows engines 8/9 but they cost 200/300 mc: a light
        # scout stays on engine 7 (the warp-9 fuel sweet spot).
        self.assertEqual(
            choose_engine(ENGINES, 10, hull_mass=24, hull_engines=1), 7
        )

    def test_heavy_hull_gets_the_cheapest_drive(self):
        self.assertEqual(
            choose_engine(ENGINES, 10, hull_mass=920, hull_engines=10), 1
        )

    def test_large_hold_never_gets_the_scout_drive(self):
        # A 1200 kt freighter is the logistics loop even when the plan
        # calls it a colonizer or a scout: at engine tech 10 it gets the
        # Transwarp drive (engine 9), never Quantum Drive 7 (user rule).
        for role in ("colonizer", "scout"):
            self.assertEqual(
                choose_engine(
                    ENGINES,
                    10,
                    hull_mass=130,
                    hull_engines=2,
                    hull_cargo=1200,
                    role=role,
                ),
                9,
            )

    def test_small_hold_keeps_the_scout_drive(self):
        # Below ~200 kt the early scouting/colonisation role still owns the
        # drive: Quantum Drive 7, not the luxury Transwarp.
        self.assertEqual(
            choose_engine(
                ENGINES,
                10,
                hull_mass=30,
                hull_engines=1,
                hull_cargo=70,
                role="colonizer",
            ),
            7,
        )

    def test_medium_freighter_colony_run_is_deferred_below_engine_ten(self):
        # Hull 16 (Medium Freighter, 200 kt hold) is transport-class even
        # when the expansion plan calls it a colonizer: engine tech 10 is a
        # hard precondition, so at Etech 7 it is deferred, never engine 7.
        self.assertEqual(
            choose_engine(
                ENGINES,
                7,
                hull_mass=60,
                hull_engines=1,
                hull_cargo=200,
                role="colonizer",
                hull_class="transport",
            ),
            0,
        )

    def test_medium_freighter_gets_transwarp_at_engine_ten(self):
        self.assertEqual(
            choose_engine(
                ENGINES,
                10,
                hull_mass=60,
                hull_engines=1,
                hull_cargo=200,
                role="colonizer",
                hull_class="transport",
            ),
            9,
        )

    def test_small_freighter_keeps_the_scout_drive(self):
        # Hull 15 (Small Freighter, 70 kt) is the early colonisation hull:
        # its small hold keeps Quantum Drive 7.
        self.assertEqual(
            choose_engine(
                ENGINES,
                7,
                hull_mass=30,
                hull_engines=1,
                hull_cargo=70,
                role="colonizer",
                hull_class="freighter",
            ),
            7,
        )

    def test_armed_cargo_hull_is_not_turned_into_a_transport(self):
        # Cargo alone must not downgrade an armed hull to the logistics role.
        self.assertEqual(
            choose_engine(
                ENGINES,
                10,
                hull_mass=170,
                hull_engines=2,
                hull_cargo=350,
                role="scout",
                hull_firepower=4,
            ),
            7,
        )

    def test_medium_scout_gets_quantum_seven(self):
        # A medium freighter (mass 60) flying colonists is a scout too.
        self.assertEqual(
            choose_engine(
                ENGINES, 7, hull_mass=60, hull_engines=1, scout=True
            ),
            7,
        )

    def test_scout_before_tech_seven_is_deferred(self):
        # Below engine tech 7 only the starting drive exists: no ship.
        self.assertEqual(
            choose_engine(
                ENGINES, 6, hull_mass=60, hull_engines=1, scout=True
            ),
            0,
        )

    def test_no_engine_at_zero_tech(self):
        self.assertEqual(
            choose_engine(ENGINES, 0, hull_mass=30, hull_engines=1), 0
        )


class ProfileSelectionTests(unittest.TestCase):
    """The hull-role profile drives the hull and engine choice by role."""

    @staticmethod
    def _engines():
        # Warp 9: engine 2 burns least; warp 6: engine 3 burns least.
        return [
            profile_engine_record(
                f"ENGINE {engine}",
                tech=engine,
                cost=engine * 10,
                fuel=(
                    100,
                    400,
                    900,
                    1600,
                    2500,
                    1000 if engine == 3 else 5000,
                    4900,
                    6400,
                    9000
                    if engine == 1
                    else (1000 if engine == 2 else 5000),
                ),
            )
            for engine in range(1, 10)
        ]

    def test_engine_comes_from_the_profile_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = make_hull_profile(
                tmp,
                {
                    1: profile_hull_record(
                        "LIGHT SCOUT",
                        mass=30,
                        cargo=50,
                        fuel=300,
                        engines=3,
                    )
                },
                self._engines(),
                {1: [1]},
            )
        # The profile still ranks engines on its own (fuel at the role's
        # cruise warp), but P4 requires engine tech 10 for transports: a
        # transport at Etech 7 is deferred, never given engine 7/6.
        self.assertEqual(
            hull_roles.recommended_engine(1, "scout", profile=profile), 2
        )
        self.assertEqual(
            hull_roles.recommended_engine(1, "transport", profile=profile), 3
        )
        self.assertEqual(
            choose_engine(
                ENGINES,
                7,
                hull_mass=30,
                hull_engines=3,
                scout=True,
                hull_id=1,
                profile=profile,
            ),
            7,
        )
        self.assertEqual(
            choose_engine(
                ENGINES,
                7,
                hull_mass=30,
                hull_engines=3,
                hull_id=1,
                role="transport",
                profile=profile,
            ),
            0,
        )
        # Fallback without the profile: the old fixed scout sweet spot.
        self.assertEqual(
            choose_engine(
                ENGINES, 7, hull_mass=30, hull_engines=3, scout=True
            ),
            7,
        )

    def test_profile_breaks_ties_between_engines_of_the_same_tech(self):
        # Two drives at engine tech 7: the profile's lower warp-9 burn wins.
        engines = [
            profile_engine_record(
                f"ENGINE {engine}",
                tech=7 if engine in (2, 7) else engine,
                cost=engine * 10,
                fuel=(100, 400, 900, 1600, 2500, 3700, 5000, 7000,
                      1000 if engine == 2 else 9000),
            )
            for engine in range(1, 10)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            profile = make_hull_profile(
                tmp,
                {
                    1: profile_hull_record(
                        "LIGHT SCOUT", mass=30, cargo=50, fuel=300, engines=3
                    )
                },
                engines,
                {1: [1]},
            )
        self.assertEqual(
            choose_engine(
                profile.engines,
                7,
                hull_mass=30,
                hull_engines=3,
                scout=True,
                hull_id=1,
                profile=profile,
            ),
            2,
        )

    def test_freighter_hull_follows_the_profile(self):
        hulls = {
            1: SimpleNamespace(cargo=70, weapon=0, torp=0, bays=0),
            2: SimpleNamespace(cargo=500, weapon=0, torp=0, bays=0),
            3: SimpleNamespace(cargo=900, weapon=0, torp=0, bays=0),
        }
        allowed = [1, 2, 3]
        with (
            tempfile.TemporaryDirectory() as first,
            tempfile.TemporaryDirectory() as second,
        ):
            profile_a = make_hull_profile(
                first,
                {
                    1: profile_hull_record(
                        "SMALL COURIER", mass=60, cargo=70, fuel=100,
                        cost=500,
                    ),
                    2: profile_hull_record(
                        "HAULER", mass=50, cargo=500, fuel=900, cost=10
                    ),
                    3: profile_hull_record(
                        "WEAK SHUTTLE", mass=500, cargo=900, fuel=10,
                        cost=900,
                    ),
                },
                self._engines(),
                {1: [1, 2, 3]},
            )
            profile_b = make_hull_profile(
                second,
                {
                    1: profile_hull_record(
                        "SMALL COURIER", mass=60, cargo=70, fuel=100,
                        cost=500,
                    ),
                    3: profile_hull_record(
                        "HAULER", mass=50, cargo=900, fuel=900, cost=10
                    ),
                },
                self._engines(),
                {1: [1, 3]},
            )
        # Fallback without a profile: the smallest useful hull wins.
        self.assertEqual(choose_freighter_hull(hulls, allowed, 50), 1)
        # The profile ranks its own transport hull first.
        self.assertEqual(
            choose_freighter_hull(hulls, allowed, 50, profile=profile_a), 2
        )
        # Another ship list moves the transport to hull 3: no id is fixed.
        self.assertEqual(
            choose_freighter_hull(hulls, allowed, 50, profile=profile_b), 3
        )


# ---------------------------------------------------------------------------
# Loading and sending
# ---------------------------------------------------------------------------
class CargoMissionTests(unittest.TestCase):
    def setUp(self):
        self.home = with_position(
            make_planet(
                1,
                owner=1,
                colonists=5000,
                supplies=2000,
                credits=3000,
                Nmined=500,
                temp=50,
            ),
            (1000, 1000),
        )
        self.home.base = Base(baseID=1, pNum=1)
        self.home.planet.fcode = b"123"
        self.target = with_position(
            make_planet(
                2,
                natives=40_000,
                nrace=2,
                temp=50,
                Tground=2000,
                Dground=1000,
            ),
            (1100, 1000),
        )
        self.freighter = make_ship(
            10, hull=16, eng=9, xShip=1000, yShip=1000, eleN=50,
            fcode=b"999",
        )
        self.world = make_world(
            [self.home, self.target],
            [self.freighter],
            positions={1: (1000, 1000), 2: (1100, 1000)},
        )

    def test_mission_loads_cargo_at_home_and_targets_the_best_planet(self):
        plan = plan_expansion(
            self.world,
            scouts=[],
            hull_cargo=lambda hull: 200 if hull == 16 else 0,
        )
        self.assertEqual(len(plan.missions), 1)
        mission = plan.missions[0]
        self.assertEqual(mission.ship_id, 10)
        self.assertEqual(mission.target_planet_id, 2)
        # A free world is claimed with a single colonist (E10 step 1).
        self.assertTrue(mission.secure)
        self.assertEqual(mission.colonists, 1)
        self.assertEqual(mission.supplies, 0)
        self.assertEqual(mission.credits, 0)
        self.assertIsNone(plan.freighter)

    def test_commands_load_send_and_are_explained(self):
        military = plan_military(self.world, None, MilitarySettings())
        commands = military.tasks
        task = next(task for task in commands if task.ship_id == 10)
        # Travel uses mission 1, not 6: PHost's colonize mission
        # disassembles the ship on arrival (FIX-107).  The claim happens
        # by cargo transfer when the ship gets there.
        self.assertEqual(task.mission, 1)
        self.assertEqual(task.waypoint, (1100, 1000))
        # The TRN waypoint is a delta from the ship, not an absolute point.
        self.assertEqual(task.waypoint_delta, (100, 0))
        self.assertIn(0x10, task.load)  # colonists
        self.assertIn(0x0F, task.load)  # supplies of the phase-2 package
        self.assertNotIn(0x12, task.load)  # phase 2 never loads credits
        self.assertTrue(
            any(ref == "expert:E7" for ref in task.rule_refs)
        )

    def test_freighter_is_built_when_the_fleet_has_none(self):
        world = make_world(
            [self.home, self.target],
            [],
            positions={1: (1000, 1000), 2: (1100, 1000)},
        )
        self.home.base.Htech = 10
        self.home.base.Etech = 10
        self.home.planet.credits = 5000
        self.home.planet.Tmined = 1000
        self.home.planet.Dmined = 1000
        self.home.planet.Mmined = 1000
        plan = plan_expansion(world, hull_cargo=lambda hull: 200)
        self.assertIsNotNone(plan.freighter)
        self.assertEqual(plan.freighter.cargo, 200)
        military = plan_military(world, None, MilitarySettings())
        self.assertTrue(military.builds)
        build = military.builds[0]
        self.assertIn(build.role, ("freighter", "transport", "colonizer"))
        self.assertGreaterEqual(HULLS[build.hull].cargo, 150)
        self.assertIn("expert:E7", build.rule_refs)


# ---------------------------------------------------------------------------
# Resupply of a developing colony
# ---------------------------------------------------------------------------
class DevelopmentTests(unittest.TestCase):
    def test_developing_colony_is_resupplied(self):
        home = with_position(
            make_planet(
                1, owner=1, colonists=5000, supplies=2000, credits=2000
            ),
            (1000, 1000),
        )
        home.base = Base(baseID=1, pNum=1)
        colony = with_position(
            make_planet(
                2,
                owner=1,
                colonists=100,
                supplies=10,
                factories=2,
                temp=50,
            ),
            (1050, 1000),
        )
        freighter = make_ship(10, hull=16, xShip=1000, yShip=1000, eleN=80)
        world = make_world(
            [home, colony],
            [freighter],
            positions={1: (1000, 1000), 2: (1050, 1000)},
        )
        plan = plan_expansion(world, hull_cargo=lambda hull: 200)
        self.assertEqual(len(plan.missions), 1)
        mission = plan.missions[0]
        self.assertTrue(mission.develop)
        self.assertEqual(mission.target_planet_id, 2)
        self.assertGreater(mission.supplies, 0)


# ---------------------------------------------------------------------------
# E10: development package
# ---------------------------------------------------------------------------
class DevelopmentPackageTests(unittest.TestCase):
    def test_poor_resources_get_fewer_mines_and_less_credits(self):
        poor = make_planet(1, Tground=100, temp=50)
        rich = make_planet(2, Tground=4000, Dground=2000, temp=50)
        pp = development_package(poor, ship_cargo=1000)
        pr = development_package(rich, ship_cargo=1000)
        self.assertEqual(pp.mines_goal, 100)
        self.assertEqual(pr.mines_goal, 200)
        self.assertLess(pp.credits, pr.credits)
        self.assertLessEqual(pp.supplies, pr.supplies)
        self.assertLessEqual(pp.colonists, pr.colonists)

    def test_natives_do_not_need_money_but_take_it_when_home_can_spare(self):
        planet = make_planet(1, natives=50_000, nrace=6, Tground=100, temp=50)
        poor = development_package(planet, credits_available=50)
        rich = development_package(planet, credits_available=5000)
        self.assertEqual(poor.credits, 0)
        self.assertGreater(rich.credits, 0)

    def test_bovinoids_get_the_rest_of_the_hold_as_supplies(self):
        bov = make_planet(1, natives=50_000, nrace=2, Tground=100, temp=50)
        human = make_planet(2, natives=50_000, nrace=1, Tground=100, temp=50)
        pb = development_package(bov, ship_cargo=500)
        ph = development_package(human, ship_cargo=500)
        self.assertGreater(pb.supplies, ph.supplies)
        self.assertEqual(pb.supplies, 500 - pb.colonists)

    def test_package_is_capped_by_hold_and_home_stock(self):
        rich = make_planet(1, Tground=4000, temp=50)
        small = development_package(rich, ship_cargo=150)
        self.assertEqual(small.colonists + small.supplies, 150)
        self.assertEqual(small.supplies, 0)
        few = development_package(
            rich, ship_cargo=1000, colonists_available=10
        )
        self.assertEqual(few.colonists, 10)
        no_supplies = development_package(
            rich, ship_cargo=1000, supplies_available=30
        )
        self.assertEqual(no_supplies.supplies, 30)

    def test_package_brings_only_what_the_colony_still_needs(self):
        # FIX-107: colonists/supplies/credits are sized by the remaining
        # gap to the goal, not re-sent in full every run.
        colony = make_planet(
            1, colonists=190, supplies=290, factories=100, mines=190,
            temp=50, Tground=4000,
        )
        package = development_package(colony, ship_cargo=1000)
        self.assertEqual(package.colonists, 10)
        self.assertLessEqual(package.supplies, 10)
        self.assertEqual(package.credits, 40)  # 10 mines left * 4 mc

    def test_empty_when_nothing_is_available(self):
        planet = make_planet(1, Tground=4000, temp=50)
        package = development_package(
            planet,
            ship_cargo=1000,
            colonists_available=0,
            supplies_available=0,
            credits_available=0,
        )
        self.assertTrue(package.empty)


# ---------------------------------------------------------------------------
# Wave 2: bootstrap package for a new colony
# ---------------------------------------------------------------------------
class BootstrapPackageTests(unittest.TestCase):
    def test_colony_role_credit_for_natives_resource_for_minerals(self):
        natives = make_planet(1, natives=50_000, nrace=6, temp=50)
        minerals = make_planet(2, Tground=4000, Dground=2000, temp=50)
        empty = make_planet(3, temp=50)
        self.assertEqual(colony_role(natives), COLONY_CREDIT)
        self.assertEqual(colony_role(minerals), COLONY_RESOURCE)
        self.assertGreater(colony_value(natives), colony_value(minerals))
        self.assertGreater(colony_value(minerals), colony_value(empty))

    def test_minimum_is_100_supplies_700_mc_and_100_colonists(self):
        planet = make_planet(1, temp=50)
        self.assertEqual(
            bootstrap_need(planet), (100, 100, 700)
        )
        package = bootstrap_package(planet, ship_cargo=200)
        self.assertEqual(package.supplies, 100)
        self.assertEqual(package.colonists, 100)
        self.assertEqual(package.credits, 700)

    def test_credit_center_fills_the_hold_with_colonists(self):
        planet = make_planet(1, natives=50_000, nrace=6, temp=50)
        package = bootstrap_package(planet, ship_cargo=400)
        self.assertEqual(package.supplies, 100)
        self.assertEqual(package.colonists, 300)

    def test_credit_center_gets_no_money_from_a_poor_hub(self):
        planet = make_planet(1, natives=50_000, nrace=6, temp=50)
        package = bootstrap_package(
            planet, ship_cargo=200, credits_available=50
        )
        self.assertEqual(package.credits, 0)

    def test_resource_center_takes_partial_money_and_spare_supplies(self):
        planet = make_planet(1, Tground=4000, temp=50)
        package = bootstrap_package(
            planet, ship_cargo=400, credits_available=250
        )
        self.assertEqual(package.credits, 250)
        self.assertEqual(package.supplies, 200)
        self.assertEqual(package.colonists, 100)

    def test_nothing_left_when_colony_is_complete(self):
        planet = make_planet(
            1,
            colonists=100,
            supplies=200,
            credits=900,
            factories=100,
            mines=100,
            temp=50,
        )
        self.assertEqual(bootstrap_need(planet), (0, 0, 0))
        self.assertTrue(
            bootstrap_package(planet, ship_cargo=1000).empty
        )


# ---------------------------------------------------------------------------
# E10: the developed criterion
# ---------------------------------------------------------------------------
class DevelopedCriterionTests(unittest.TestCase):
    def developed_planet(self, **kwargs) -> WorldPlanet:
        values = dict(
            owner=1,
            colonists=20000,
            factories=120,
            mines=120,
            supplies=200,
            temp=50,
        )
        values.update(kwargs)
        return make_planet(1, **values)

    def test_full_colony_is_developed(self):
        self.assertTrue(is_developed(self.developed_planet()))

    def test_needs_100_factories_and_mines(self):
        self.assertFalse(is_developed(self.developed_planet(factories=99)))
        self.assertFalse(is_developed(self.developed_planet(mines=99)))

    def test_needs_colonists_to_run_the_structures(self):
        self.assertFalse(is_developed(self.developed_planet(colonists=50)))

    def test_needs_sustainable_happiness(self):
        # Overbuilt: the structures dwarf the population, so the PHost
        # happiness formula turns negative even without tax.
        self.assertFalse(
            is_developed(self.developed_planet(factories=1500, mines=1500))
        )

    def test_tax_potential_grows_with_the_colony(self):
        small = self.developed_planet(colonists=10000)
        big = self.developed_planet(colonists=20000)
        self.assertGreaterEqual(tax_potential(big), tax_potential(small))


# ---------------------------------------------------------------------------
# E10: cross-turn route book
# ---------------------------------------------------------------------------
class RouteBookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / ".mp_player-routes.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_round_trip(self):
        book = RouteBook()
        book.assign(5, 1, 10, turn=3)
        book.turn = 3
        book.save(self.path)
        loaded = RouteBook.load(self.path)
        self.assertEqual(set(loaded.routes), {5})
        route = loaded.routes[5]
        self.assertEqual(
            (route.home_planet_id, route.ship_id, route.assigned_turn),
            (1, 10, 3),
        )
        self.assertEqual(loaded.turn, 3)

    def test_missing_and_garbage_files_are_empty(self):
        self.assertEqual(RouteBook.load(self.path).routes, {})
        self.path.write_text("this is not json", encoding="utf-8")
        self.assertEqual(RouteBook.load(self.path).routes, {})

    def test_corrupt_primary_falls_back_to_the_backup(self):
        book = RouteBook()
        book.assign(5, 1, 10, turn=1)
        book.save(self.path)
        book.assign(5, 1, 11, turn=2)
        book.save(self.path)  # the previous file becomes .bak
        self.path.write_text("{broken", encoding="utf-8")
        loaded = RouteBook.load(self.path)
        self.assertEqual(loaded.routes[5].ship_id, 10)

    def test_wrong_types_are_skipped(self):
        self.path.write_text(
            '{"routes": {"x": {"home": 1, "ship": 10}, '
            '"7": {"home": "no"}}}',
            encoding="utf-8",
        )
        self.assertEqual(RouteBook.load(self.path).routes, {})

    def test_state_path_is_per_player(self):
        world = make_world(player=3)
        world.rst.path = self.path
        self.assertEqual(
            route_state_path(world).name, ".mp_player-routes-3.json"
        )


# ---------------------------------------------------------------------------
# E10: logistics routes between turns
# ---------------------------------------------------------------------------
class LogisticsRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / ".mp_player-routes.json"
        self.home = with_position(
            make_planet(
                1,
                owner=1,
                colonists=5000,
                supplies=2000,
                credits=3000,
                temp=50,
            ),
            (1000, 1000),
        )
        self.home.base = Base(baseID=1, pNum=1)
        self.colony = with_position(
            make_planet(
                2,
                owner=1,
                colonists=20000,
                supplies=200,
                factories=120,
                mines=120,
                temp=50,
                Tground=2000,
            ),
            (1050, 1000),
        )
        self.freighter = make_ship(
            10, hull=16, xShip=1000, yShip=1000, eleN=80
        )
        self.world = make_world(
            [self.home, self.colony],
            [self.freighter],
            positions={1: (1000, 1000), 2: (1050, 1000)},
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_developed_colony_gets_a_route_and_a_supply_run(self):
        plan = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        self.assertEqual([r.planet_id for r in plan.logistics], [2])
        self.assertEqual(plan.logistics[0].ship_id, 10)
        run = next(m for m in plan.missions if m.logistics)
        self.assertEqual(run.target_planet_id, 2)
        self.assertGreater(run.supplies, 0)

    def test_route_is_saved_and_reused_next_turn(self):
        first = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        first.route_book.save(first.state_path)
        second = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        self.assertEqual([r.ship_id for r in second.logistics], [10])
        self.assertEqual(
            second.route_book.routes[2].assigned_turn,
            first.route_book.routes[2].assigned_turn,
        )

    def test_route_is_dropped_when_the_colony_needs_nothing(self):
        book = RouteBook()
        book.assign(2, 1, 10, turn=1)
        book.save(self.path)
        # Overbuilt: the structures dwarf the population, so supplies no
        # longer help and there is nothing left to deliver.
        self.colony.planet.factories = 1500
        self.colony.planet.mines = 1500
        plan = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        self.assertEqual(plan.logistics, [])
        self.assertEqual(plan.route_book.routes, {})

    def test_empty_colony_gets_a_bootstrap_route_and_cargo(self):
        self.colony.planet.factories = 0
        self.colony.planet.mines = 0
        self.colony.planet.supplies = 0
        self.colony.planet.credits = 0
        self.colony.planet.colonists = 10
        plan = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        self.assertEqual([r.planet_id for r in plan.logistics], [2])
        self.assertEqual(plan.logistics[0].ship_id, 10)
        run = next(m for m in plan.missions if m.logistics)
        self.assertEqual(run.target_planet_id, 2)
        self.assertGreaterEqual(run.supplies, 100)
        self.assertGreater(run.colonists, 0)
        self.assertEqual(run.credits, 700)

    def test_route_loops_back_for_the_next_load(self):
        self.colony.planet.factories = 0
        self.colony.planet.mines = 0
        self.colony.planet.supplies = 0
        self.colony.planet.credits = 0
        self.colony.planet.colonists = 10
        first = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        first.route_book.save(first.state_path)
        # The delivered freighter is now in orbit of the colony: it must be
        # sent home instead of standing there.
        self.freighter.xShip, self.freighter.yShip = 1050, 1000
        second = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        recall = next(r for r in second.recalls if r.ship_id == 10)
        self.assertEqual(recall.home_planet_id, 1)
        # Back at home, the loop loads it again.
        self.freighter.xShip, self.freighter.yShip = 1000, 1000
        third = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        run = next(m for m in third.missions if m.logistics)
        self.assertEqual(run.target_planet_id, 2)
        self.assertGreaterEqual(run.supplies, 100)

    def test_bootstrap_colony_keeps_the_money_it_still_needs(self):
        book = RouteBook()
        book.assign(2, 1, 10, turn=1)
        book.save(self.path)
        self.freighter.xShip, self.freighter.yShip = 1050, 1000
        self.colony.planet.factories = 0
        self.colony.planet.mines = 0
        self.colony.planet.supplies = 0
        self.colony.planet.colonists = 10
        self.colony.planet.credits = 700
        plan = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        recall = next(r for r in plan.recalls if r.ship_id == 10)
        self.assertNotIn(SHIP_CARGO_CREDITS, recall.load)

    def test_colony_outside_two_turn_radius_is_not_served(self):
        self.colony.position = (1300, 1000)
        self.world.map.planet_positions[2] = (1300, 1000)
        self.colony.planet.factories = 0
        self.colony.planet.mines = 0
        self.colony.planet.supplies = 0
        self.colony.planet.credits = 0
        self.colony.planet.colonists = 10
        plan = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        self.assertEqual(plan.logistics, [])

    def test_returning_freighter_hauls_colony_credits_home(self):
        # Cash needs no hold: the colony keeps a reserve, the rest goes to
        # the base that can actually spend it.
        self.colony.planet.credits = 3000
        ship = WorldShip(self.freighter)
        load, planet_load = _hauler_load(
            self.colony, ship, lambda hull: 200
        )
        hauled = 3000 - HAUL_CREDIT_RESERVE
        self.assertEqual(load[SHIP_CARGO_CREDITS], ship.ship.cash + hauled)
        self.assertEqual(
            planet_load[PLANET_CARGO_CREDITS], HAUL_CREDIT_RESERVE
        )

    def test_route_freighter_is_not_used_for_another_mission(self):
        free = with_position(
            make_planet(3, temp=50, Tground=100), (980, 1000)
        )
        self.world.planets[3] = free
        self.world.map.planet_positions[3] = (980, 1000)
        book = RouteBook()
        book.assign(2, 1, 10, turn=1)
        book.save(self.path)
        plan = plan_expansion(
            self.world,
            hull_cargo=lambda hull: 200,
            state_path=self.path,
        )
        for mission in plan.missions:
            self.assertEqual(mission.ship_id, 10)
            self.assertTrue(mission.logistics)


# ---------------------------------------------------------------------------
# Integration: ten turns in the G1 sandbox
# ---------------------------------------------------------------------------
def _g1_turn_files_available() -> bool:
    """The sandbox starts from the submitted TRNs of races 2..11.

    ``games/G1`` is a live game directory: once PHost has processed a turn,
    the TRNs are consumed and the sandbox cannot be prepared any more.
    """
    return G1.exists() and (G1 / "phost").exists() and all(
        (G1 / f"player{race}.trn").exists() for race in range(2, 12)
    )


@unittest.skipUnless(_g1_turn_files_available(), "G1 sandbox not available")
class SandboxExpansionTests(unittest.TestCase):
    TURNS = 10
    RACES = tuple(range(2, 12))

    def _world(self, directory: Path, race: int) -> World:
        from vgap_bot.world import read_xyplan_positions

        return World.from_rst(
            parse_rst(directory / f"player{race}.rst"),
            read_xyplan_positions(directory / "xyplan.dat"),
        )

    def test_scouts_spread_and_colonies_are_founded(self):
        from vgap_host.phost import PhostEngine

        if SANDBOX.exists():
            shutil.rmtree(SANDBOX)
        shutil.copytree(G1, SANDBOX)
        # Player 1 is a live client turn in G1; this run only plays 2..11.
        (SANDBOX / "player1.trn").unlink(missing_ok=True)
        fizz = {
            race: read_trn(SANDBOX / f"player{race}.trn").footer.fizz
            for race in self.RACES
        }
        engine = PhostEngine(SANDBOX)
        bot = PlayerBot(decisions_dir=None)

        start = {race: self._world(SANDBOX, race) for race in self.RACES}
        first_routes: dict[int, list[tuple[int, int]]] = {}
        for turn in range(self.TURNS):
            for race in self.RACES:
                rst = parse_rst(SANDBOX / f"player{race}.rst")
                plan = bot.plan(rst)
                if turn == 0 and plan.expansion is not None:
                    first_routes[race] = [
                        route.first_leg.position
                        for route in plan.expansion.routes
                        if route.first_leg is not None
                    ]
                trn = trn_from_rst(rst, include_commands=False)
                trn.commands = plan.commands
                write_trn(
                    SANDBOX / f"player{race}.trn",
                    trn,
                    fizz=fizz[race],
                    share_ids=False,
                )
            engine.run_turn()
            log = (SANDBOX / "host.log").read_text(errors="replace")
            self.assertNotIn("Red Alert", log)
            self.assertNotIn("Turn ignored", log)
            self.assertNotIn("materialized", log.lower())

        final = {race: self._world(SANDBOX, race) for race in self.RACES}
        known_before = sum(len(world.planets) for world in start.values())
        known_after = sum(len(world.planets) for world in final.values())
        colonies = sum(
            len(final[race].owned_planets) - len(start[race].owned_planets)
            for race in self.RACES
        )

        # Every scout of a race has its own first waypoint ...
        for race, route_points in first_routes.items():
            if len(route_points) < 3:
                continue
            self.assertEqual(
                len(set(route_points)),
                len(route_points),
                f"race {race}: scouts share a vector: {route_points}",
            )
        # ... and at least one race spreads over a wide arc.
        best_spread = 0.0
        for race, route_points in first_routes.items():
            if len(route_points) < 4:
                continue
            center = start[race].owned_planets
            if not center:
                continue
            cx = sum(p.position[0] for p in center if p.position) / len(
                [p for p in center if p.position]
            )
            cy = sum(p.position[1] for p in center if p.position) / len(
                [p for p in center if p.position]
            )
            bearings = [
                math.degrees(math.atan2(y - cy, x - cx)) % 360
                for x, y in route_points
            ]
            spread = max(bearings) - min(bearings)
            best_spread = max(best_spread, min(spread, 360 - spread))

        print(
            f"\n  expansion sandbox after {self.TURNS} turns: "
            f"known planets {known_before} -> {known_after}, "
            f"new colonies {colonies}, "
            f"best scout spread {best_spread:.0f} deg, "
            f"sandbox {SANDBOX}"
        )
        self.assertGreater(known_after, known_before)
        self.assertGreater(colonies, 1)
        self.assertGreater(best_spread, 90)


if __name__ == "__main__":
    unittest.main()
