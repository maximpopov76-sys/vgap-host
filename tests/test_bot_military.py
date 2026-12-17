"""Tests for the military planner: threats, counters, tasks and a sandbox run.

The sandbox is a fresh universe mastered in a temporary directory (see
``bot_sandbox``), so the test never reads a live game.  Player 1 plays ten
turns with :class:`vgap_bot.player.PlayerBot`, and the test checks that the
military planner builds armed ships, issues combat tasks and never gets a
turn rejected.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from unittest import mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_sandbox import FIZZ, prepare_sandbox  # noqa: E402

from vgap_bot import PlayerBot, World, parse_rst, write_trn
from vgap_bot import hull_roles
from vgap_bot.ship_contracts import (
    ContractBook,
    PHASE_RECON,
    ROLE_ALCHEMY,
    ROLE_FIRST_WAVE_SCOUT,
    ROLE_FREIGHTER,
    ROLE_OTHER,
    ROLE_SCOUT,
    ROLE_TERRAFORMER,
    ShipContract,
    active_phase,
    contract_allows_task,
    ensure_contracts,
)
from vgap_bot.military import (
    _first_wave_hull,
    BASE_MISSION_UNLOAD_FREIGHTERS,
    CARGO_CREDITS,
    CARGO_D,
    CARGO_M,
    CARGO_T,
    CREDIT_HAUL_MIN,
    CMD_INTERCEPT,
    CMD_MISSION,
    CMD_PRIMARY_ENEMY,
    CMD_SPEED,
    CMD_TOW,
    CMD_FUEL,
    FUEL_QUEUE_LIMIT,
    FUEL_WAIT_LIMIT,
    FUEL_PLANET_RESERVE,
    FIRST_WAVE_COLONISTS,
    FIRST_WAVE_MAX,
    FIRST_WAVE_MIN,
    HISS_MAX_PER_TARGET,
    HULLS,
    BEAMS,
    INTERCEPT_MAX_TURNS,
    MAX_INTERCEPTORS_PER_THREAT,
    MAX_SHIPS_PER_WAYPOINT,
    MIN_MOVING_WARP,
    PARKED_TURN_LIMIT,
    PLANET_CARGO_N,
    PINGPONG_BAN_TURNS,
    PINGPONG_HOLD_LIMIT,
    PINGPONG_HOLD_TURNS,
    PINGPONG_STRIKE_LIMIT,
    ROTATION_ATTEMPT_LIMIT,
    TANKER_FUEL_MARGIN,
    TANKER_MIN_DELIVERY,
    TANKER_MIN_FUEL,
    TANKER_MIN_TANK,
    TANKER_STALL_LIMIT,
    MISSION_COLONIZE,
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    MISSION_INTERCEPT,
    MISSION_KILL,
    MISSION_LAY_MINES,
    MISSION_MINE_SWEEP,
    MISSION_CLOAK,
    MISSION_SENSOR_SWEEP,
    MISSION_SPECIAL,
    MISSION_TOW,
    RACE_HULLS,
    ROLE_FLIP_LIMIT,
    ROLE_HOLD_TURNS,
    SENSOR_SWEEP_BLOCK_TURNS,
    SENSOR_SWEEP_TURN_LIMIT,
    TANKER_PAIR_ETA_LIMIT,
    Campaign,
    BuildCost,
    FleetComposition,
    ForceBalance,
    FuelWaitBook,
    HullBuild,
    MilitaryPlan,
    MilitarySettings,
    ParkingBook,
    ParkingRecord,
    PrimaryEnemyBook,
    RecycleOrder,
    RoleAssignment,
    RoleHistoryBook,
    RoleRecord,
    ScoutBook,
    ScoutRecord,
    ShipTask,
    alchemy_goal,
    allocate_roles,
    assess_balance,
    assess_threats,
    assign_tasks,
    build_commands,
    cap_waypoint_groups,
    classify_fleet,
    classify_ship,
    combat_task_allowed,
    contract_state_path,
    counter_composition,
    credit_haul_tasks,
    diversify_fleet,
    drop_banned_scout_targets,
    emergency_evac_tasks,
    enemy_hulls,
    immediate_threats,
    enforce_waypoint_limit,
    escalate_fuel_waits,
    fuel_load_tasks,
    fuel_state_path,
    fuel_usage,
    first_wave_need,
    first_wave_size,
    first_wave_tasks,
    hisss_tasks,
    idle_tasks,
    infer_race,
    intercept_reach,
    buildable_hulls,
    own_race,
    own_race_candidates,
    plan_campaigns,
    plan_builds,
    plan_military,
    military_commands,
    planet_can_refuel,
    planet_refuel_refusal,
    plan_fuel_tankers,
    plan_recycling,
    plan_tanker_tows,
    terraform_target,
    parking_state_path,
    race_candidates,
    recycle_commands,
    refuel_base_ids,
    stabilize_primary_enemies,
    stabilize_roles,
    stabilize_waypoint_history,
    rotate_parked_tasks,
    task_commands,
    task_is_deliberate,
    task_rank,
    trip_fuel,
    unload_freighter_base_ids,
    waypoint_state_path,
    WaypointHistoryBook,
    WaypointRecord,
    _arrival_unload_task,
    _arbitrate_tasks,
    _dedupe_tasks,
    _enforce_fuel_budget,
    _expansion_speed,
    _finalize_tasks,
    _first_wave_build,
    _fuel_for_trip,
    _hold_is_justified,
    _ledger_facts,
    _nearest_fuel_planet,
    _one_way_reach_warp,
    _pick_scout_beam,
    _resolve_stall,
    _rotation_budget_spent,
    _scout_drive,
    _tanker_delivery_plan,
    _task_fuel_budget,
    _travel_warp,
    expansion_tasks,
    fuel_mining_rate,
    fuel_potential,
    fuel_source_note,
    plan_leg_fuel,
)
from vgap_bot.economy import (
    BASE_COST_CREDITS,
    Cargo,
    EconomyPlan,
    ShipPlan,
    _tech_cost,
    plan_economy,
)
from vgap_bot.expansion import (
    PLANET_CARGO_CREDITS,
    SHIP_CARGO_CREDITS,
    SHIP_CARGO_FUEL,
    ExpansionPlan,
    FreighterNeed,
    RecallOrder,
    RouteLeg,
    ScoutRoute,
)
from vgap_bot.model import Base, Planet, RstFile, Ship, Target, Vcr, VcrObject
from vgap_bot.task_ledger import STALL_EVENTS, FuelBudget, ShipIntent, TaskLedger
from vgap_bot.player import (
    TurnPlan,
    _merge_planet_cargo,
    build_commands as build_turn_commands,
)
from vgap_bot.trn import trn_from_rst
from vgap_bot.world import (
    GameMap,
    WorldPlanet,
    WorldShip,
    read_xyplan_positions,
)

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "assets" / "specs"
TRUEHULL = SPECS / "TRUEHULL.DAT"
HULLSPEC = SPECS / "HULLSPEC.DAT"


# ---------------------------------------------------------------------------
# Synthetic helpers
# ---------------------------------------------------------------------------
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


def make_target(
    target_id: int = 100,
    owner: int = 2,
    hull: int = 1,
    x: int = 120,
    y: int = 100,
) -> Target:
    return Target(
        id=target_id, owner=owner, hull=hull, x=x, y=y, speed=5, heading=0
    )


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


def make_base(pid: int = 1, owner: int = 1, **kwargs) -> Base:
    kwargs.setdefault("baseID", pid)
    kwargs.setdefault("pNum", owner)
    return Base(**kwargs)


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


def make_hull_profile(
    root,
    hulls: dict[int, bytes],
    engines: list[bytes],
    rows: dict[int, list[int]],
):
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


def profile_engines() -> list[bytes]:
    """Nine engines; engine 4 burns least at warp 9, the others much more."""
    return [
        profile_engine_record(
            f"ENGINE {engine}",
            tech=engine,
            cost=engine * 10,
            fuel=(
                100, 400, 900, 1600, 2500, 3600, 4900, 6400,
                1000 if engine == 4 else 8000,
            ),
        )
        for engine in range(1, 10)
    ]


# ---------------------------------------------------------------------------
# Race inference
# ---------------------------------------------------------------------------
class RaceInferenceTests(unittest.TestCase):
    def test_unique_hull_pins_race(self):
        # Robots' Cat's Paw, Crystals' Opal, Birds' Swift Heart,
        # Privateers' BR4.
        self.assertEqual(infer_race([81]), 9)
        self.assertEqual(infer_race([66]), 7)
        self.assertEqual(infer_race([27]), 3)
        self.assertEqual(infer_race([44]), 5)

    def test_shared_hull_falls_back_to_seat(self):
        # Hull 17 (large freighter) is shared by most races.
        self.assertIn(2, race_candidates([17]))
        self.assertEqual(infer_race([17], seat=2), 2)

    def test_no_evidence_is_unknown(self):
        self.assertEqual(infer_race([]), 0)
        self.assertEqual(race_candidates([]), [])

    def test_own_race_candidates_from_owned_hulls(self):
        world = make_world(
            ships=[make_ship(1, hull=1), make_ship(2, hull=17)]
        )
        candidates = own_race_candidates(world)
        self.assertIn(1, candidates)
        self.assertIn(5, candidates)

    def test_captured_hull_keeps_the_seat_as_own_race(self):
        # Hull 15 (Small DSF) is not in race 1's truehull row, so the fleet
        # alone points at the Privateers.  The seat must win, or the bot
        # builds Privateer hulls and PHost rejects the order.
        world = make_world(ships=[
            make_ship(1, hull=1),
            make_ship(2, hull=15),
            make_ship(3, hull=105),
        ])
        self.assertNotIn(1, own_race_candidates(world))
        self.assertEqual(own_race(world), 1)
        hulls = buildable_hulls(world)
        self.assertIn(1, hulls)
        self.assertNotIn(38, hulls)  # Privateer D3 Thorn


# ---------------------------------------------------------------------------
# Ship roles
# ---------------------------------------------------------------------------
class ShipRoleTests(unittest.TestCase):
    def test_carrier_role(self):
        role = classify_ship(make_ship(hull=19, bays=6, wbanks=4))
        self.assertEqual(role.role, "carrier")
        self.assertTrue(role.can_carry)

    def test_minelayer_role_needs_tubes_and_fuel(self):
        role = classify_ship(make_ship(hull=11, tube=8, wbanks=1, fish=10))
        self.assertEqual(role.role, "minelayer")
        self.assertTrue(role.can_mine)
        dry = classify_ship(make_ship(hull=11, tube=8, wbanks=1, fish=0))
        self.assertFalse(dry.can_mine)

    def test_freighter_is_not_a_warship(self):
        role = classify_ship(make_ship(hull=17))
        self.assertIn(role.role, ("freighter", "transport"))
        self.assertFalse(role.warship)

    def test_armed_ship_is_a_warship(self):
        role = classify_ship(make_ship(hull=2, wbanks=4, tube=2))
        self.assertTrue(role.warship)
        self.assertGreaterEqual(role.firepower, 8)
        self.assertTrue(role.can_sweep)

    def test_fleet_classification(self):
        roles = classify_fleet(
            [make_ship(1, hull=1), make_ship(2, hull=17)]
        )
        self.assertEqual(len(roles), 2)


# ---------------------------------------------------------------------------
# Threats
# ---------------------------------------------------------------------------
class ThreatTests(unittest.TestCase):
    def test_enemy_contact_is_identified(self):
        world = make_world(
            ships=[make_ship(1, hull=2)],
            targets=[make_target(100, owner=2, hull=13, x=110, y=110)],
        )
        threats = assess_threats(world)
        self.assertEqual(len(threats), 1)
        threat = threats[0]
        self.assertEqual(threat.target_id, 100)
        self.assertEqual(threat.owner, 2)
        # FIX-15: the owner names the race; the Missouri hull is Federation
        # but the contact belongs to race 2.
        self.assertEqual(threat.race, 2)
        self.assertEqual(threat.kind, "ship")
        self.assertAlmostEqual(threat.distance, 14.142, places=2)
        self.assertGreaterEqual(threat.severity, 2)

    def test_own_and_neutral_contacts_are_ignored(self):
        world = make_world(
            targets=[
                make_target(1, owner=1, hull=2),
                make_target(2, owner=0, hull=2),
            ]
        )
        self.assertEqual(assess_threats(world), [])

    def test_enemy_planet_is_a_planet_threat(self):
        world = make_world(
            ships=[make_ship(1, hull=2)],
            targets=[make_target(50, owner=3, hull=0, x=110, y=100)],
        )
        threat = assess_threats(world)[0]
        self.assertEqual(threat.kind, "planet")

    def test_owner_names_the_race_not_the_hull(self):
        # FIX-15: the Missouri is a Federation hull, but the contact
        # belongs to race 2 -- the owner wins over hull inference.
        world = make_world(targets=[make_target(50, owner=2, hull=13)])
        threat = assess_threats(world)[0]
        self.assertEqual(threat.race, 2)
        self.assertEqual(threat.race_name, "Lizard Alliance")

    def test_vcr_hulls_help_race_inference(self):
        world = make_world(targets=[make_target(50, owner=2, hull=0)])
        world.rst.vcrs = [Vcr(rship=VcrObject(owner=2, hull=66))]
        self.assertIn(66, enemy_hulls(world))
        self.assertEqual(infer_race(enemy_hulls(world)), 7)

    def test_closer_contact_ranks_first(self):
        world = make_world(
            ships=[make_ship(1, hull=2)],
            targets=[
                make_target(1, owner=2, hull=2, x=300, y=100),
                make_target(2, owner=2, hull=2, x=105, y=100),
            ],
        )
        threats = assess_threats(world)
        self.assertEqual(threats[0].target_id, 2)


class EmergencyEvacTests(unittest.TestCase):
    """Officer override: an immediate armed threat evacuates vulnerable ships."""

    def _world(self, *, targets=True, fuel: int = 100) -> World:
        home = replace(
            make_planet(1), position=(100, 100), base=make_base(1)
        )
        outpost = replace(make_planet(2), position=(180, 100))
        return make_world(
            planets=[home, outpost],
            ships=[
                make_ship(
                    10, hull=15, eng=7, eleN=fuel, xShip=150, yShip=100
                )
            ],
            targets=(
                [make_target(100, owner=2, hull=1, x=190, y=100)]
                if targets
                else []
            ),
        )

    def _evac(self, world: World):
        threats = assess_threats(world)
        roles = classify_fleet(entry.ship for entry in world.owned_ships)
        return emergency_evac_tasks(world, roles, threats, [])

    def test_unarmed_freighter_evacuates_from_immediate_threat(self):
        world = self._world()
        tasks = self._evac(world)
        self.assertEqual([task.ship_id for task in tasks], [10])
        evac = tasks[0]
        self.assertTrue(evac.reason.startswith("evac: "))
        # Evidence: contact id, owner race, distance from the threatened ship.
        self.assertIn("#100", evac.reason)
        self.assertIn("Lizard Alliance", evac.reason)
        self.assertIn("40.0 ly from ship #10", evac.reason)
        # Destination: the safe hub, never the outpost 10 ly from the enemy.
        self.assertEqual(evac.target_id, 1)
        self.assertEqual(evac.waypoint, (100, 100))
        self.assertGreater(evac.speed, 0)
        self.assertEqual(evac.mission, MISSION_EXPLORE)
        self.assertEqual(evac.owner, "emergency")
        self.assertIn("expert:emergency-evac", evac.rule_refs)
        self.assertIn("mech:threat-evidence", evac.rule_refs)

    def test_armed_first_wave_scout_evacuates_instead_of_warship_skip(self):
        # The first wave is an armed scout (one beam), not a fleet combat
        # hull: it must fly away from a stronger contact, not be skipped by
        # the ``warship`` property.
        home = replace(
            make_planet(1), position=(100, 100), base=make_base(1)
        )
        world = make_world(
            planets=[home],
            ships=[
                make_ship(
                    17, hull=1, eng=7, wbanks=1, eleN=100,
                    xShip=150, yShip=100,
                )
            ],
            targets=[make_target(100, owner=2, hull=1, x=190, y=100)],
        )
        roles = classify_fleet(entry.ship for entry in world.owned_ships)
        self.assertTrue(roles[0].warship)  # armed scout by firepower
        tasks = emergency_evac_tasks(
            world, roles, assess_threats(world), []
        )
        self.assertEqual([task.ship_id for task in tasks], [17])
        evac = tasks[0]
        self.assertTrue(evac.reason.startswith("evac: "))
        self.assertEqual(evac.owner, "emergency")
        self.assertEqual(evac.load, {})
        self.assertEqual(evac.unload, {})
        self.assertEqual(evac.mission, MISSION_EXPLORE)
        # The first-wave contract still accepts the temporary flight.
        contract = ShipContract(
            ship_id=17,
            role=ROLE_FIRST_WAVE_SCOUT,
            phase="recon",
            owner="recon",
            created_turn=1,
            allowed_task_roles=("scout",),
            allowed_missions=(MISSION_EXPLORE,),
        )
        self.assertTrue(contract_allows_task(contract, evac, {}, world))

    def test_no_threat_means_no_evacuation(self):
        self.assertEqual(self._evac(self._world(targets=False)), [])

    def test_unarmed_contact_is_not_an_evac_trigger(self):
        world = self._world(targets=False)
        world.rst.targets = [
            make_target(100, owner=9, hull=15, x=190, y=100)
        ]
        threats = assess_threats(world)
        self.assertEqual(immediate_threats(threats), [])
        self.assertEqual(self._evac(world), [])

    def test_warship_is_left_to_the_combat_branch(self):
        home = replace(make_planet(1), position=(100, 100))
        world = make_world(
            planets=[home],
            ships=[
                make_ship(
                    20,
                    hull=13,
                    wbanks=8,
                    tube=6,
                    eleN=260,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, owner=2, hull=1, x=190, y=100)],
        )
        roles = classify_fleet(entry.ship for entry in world.owned_ships)
        self.assertTrue(roles[0].warship)
        self.assertEqual(
            emergency_evac_tasks(world, roles, assess_threats(world), []), []
        )

    def test_dry_ship_cannot_evac_without_fuel(self):
        self.assertEqual(self._evac(self._world(fuel=0)), [])

    def test_dry_armed_scout_holds_intercept_instead_of_silent_idle(self):
        # No fuel for a retreat, but an armed hull in the immediate band
        # still answers with mission 8 and the primary enemy.
        home = replace(make_planet(1), position=(100, 100))
        world = make_world(
            planets=[home],
            ships=[
                make_ship(
                    17, hull=1, eng=7, wbanks=1, eleN=0,
                    xShip=150, yShip=100,
                )
            ],
            targets=[make_target(100, owner=2, hull=1, x=190, y=100)],
        )
        [hold] = self._evac(world)
        self.assertEqual(hold.ship_id, 17)
        self.assertEqual(hold.mission, MISSION_INTERCEPT)
        self.assertEqual(hold.target_id, 100)
        self.assertEqual(hold.enemy, 2)
        self.assertEqual(hold.target_owner, 2)
        self.assertEqual(hold.speed, 0)
        self.assertIsNone(hold.waypoint)
        self.assertTrue(hold.reason.startswith("intercept: "))

    def test_evac_flight_is_compatible_with_every_contract_role(self):
        world = self._world()
        evac = self._evac(world)[0]
        contracts = (
            (ROLE_FREIGHTER, ("freighter", "logistics", "transport"), ()),
            (ROLE_FIRST_WAVE_SCOUT, ("scout",), (MISSION_EXPLORE,)),
            (ROLE_SCOUT, ("scout",), (MISSION_EXPLORE,)),
            (ROLE_TERRAFORMER, ("support",), (MISSION_EXPLORE,)),
            (ROLE_ALCHEMY, ("alchemy", "support"), (MISSION_GATHER_FUEL,)),
        )
        for role, allowed_roles, allowed_missions in contracts:
            with self.subTest(role=role):
                contract = ShipContract(
                    ship_id=10,
                    role=role,
                    phase="logistics",
                    owner="test",
                    created_turn=1,
                    allowed_task_roles=allowed_roles,
                    allowed_missions=allowed_missions,
                )
                self.assertTrue(
                    contract_allows_task(contract, evac, {}, world)
                )

    def test_contract_still_rejects_a_rogue_non_evac_task(self):
        world = self._world()
        contract = ShipContract(
            ship_id=10,
            role=ROLE_FIRST_WAVE_SCOUT,
            phase="recon",
            owner="recon",
            created_turn=1,
            allowed_task_roles=("scout",),
            allowed_missions=(MISSION_EXPLORE,),
        )
        rogue = ShipTask(
            ship_id=10,
            role="transport",
            mission=MISSION_SENSOR_SWEEP,
            waypoint=None,
            target_id=101,
            enemy=0,
            speed=7,
            reason="rogue: haul cargo instead of scouting",
        )
        self.assertFalse(contract_allows_task(contract, rogue, {}, world))

    def test_plan_military_keeps_the_evac_over_the_normal_task(self):
        world = self._world()
        plan = plan_military(world)
        own = [task for task in plan.tasks if task.ship_id == 10]
        self.assertEqual(len(own), 1, own)
        self.assertTrue(own[0].reason.startswith("evac: "))
        self.assertGreater(own[0].speed, 0)


# ---------------------------------------------------------------------------
# Balance and counter-composition
# ---------------------------------------------------------------------------
class BalanceTests(unittest.TestCase):
    def test_no_contacts_is_patrol(self):
        world = make_world(ships=[make_ship(1, hull=2)])
        roles = classify_fleet([make_ship(1, hull=2)])
        balance = assess_balance(world, roles, [])
        self.assertEqual(balance.stance, "patrol")

    def test_weak_fleet_defends(self):
        world = make_world(
            ships=[make_ship(1, hull=17)],
            targets=[make_target(1, hull=13)],
        )
        roles = classify_fleet([make_ship(1, hull=17)])
        balance = assess_balance(world, roles, assess_threats(world))
        self.assertEqual(balance.stance, "defend")

    def test_strong_fleet_attacks(self):
        world = make_world(
            ships=[make_ship(1, hull=13, wbanks=8, tube=6)],
            targets=[make_target(1, hull=1)],
        )
        roles = classify_fleet([make_ship(1, hull=13, wbanks=8, tube=6)])
        balance = assess_balance(world, roles, assess_threats(world))
        self.assertEqual(balance.stance, "attack")


class CompositionTests(unittest.TestCase):
    def test_robots_ask_for_sweepers(self):
        mix = counter_composition(9, {"carrier", "minelayer"}, "raid")
        self.assertGreaterEqual(mix.wanted.get("sweeper", 0), 2)
        self.assertGreaterEqual(mix.wanted.get("carrier", 0), 1)
        self.assertTrue(any("Robots" in reason for reason in mix.reasons))

    def test_crystals_ask_for_sweepers_and_minelayers(self):
        mix = counter_composition(7, set(), "patrol")
        self.assertGreaterEqual(mix.wanted.get("sweeper", 0), 2)
        self.assertGreaterEqual(mix.wanted.get("minelayer", 0), 1)

    def test_cloakers_ask_for_escorts(self):
        mix = counter_composition(3, set(), "raid")
        self.assertGreaterEqual(mix.wanted.get("escort", 0), 2)
        self.assertTrue(any("cloak" in reason.lower() for reason in mix.reasons))

    def test_privateers_ask_for_crew_heavy_ships(self):
        mix = counter_composition(5, set(), "raid")
        self.assertGreaterEqual(mix.wanted.get("capital", 0), 1)

    def test_no_race_still_returns_a_baseline(self):
        mix = counter_composition(0, set(), "patrol")
        self.assertTrue(mix.wanted)


# ---------------------------------------------------------------------------
# Campaigns and tasks
# ---------------------------------------------------------------------------
class CampaignTests(unittest.TestCase):
    def test_no_contacts_explore(self):
        world = make_world(ships=[make_ship(1, hull=2)])
        roles = classify_fleet([make_ship(1, hull=2)])
        balance = assess_balance(world, roles, [])
        mix = counter_composition(0, set(), balance.stance)
        campaigns = plan_campaigns(world, [], balance, mix)
        kinds = [campaign.kind for campaign in campaigns]
        self.assertIn("explore", kinds)

    def test_threat_produces_defend_and_intercept(self):
        world = make_world(
            ships=[make_ship(1, hull=2, wbanks=4, tube=2)],
            targets=[make_target(100, owner=2, hull=2)],
        )
        roles = classify_fleet([make_ship(1, hull=2, wbanks=4, tube=2)])
        threats = assess_threats(world)
        balance = assess_balance(world, roles, threats)
        mix = counter_composition(1, {"cruiser"}, balance.stance)
        campaigns = plan_campaigns(world, threats, balance, mix)
        kinds = {campaign.kind for campaign in campaigns}
        self.assertIn("defend", kinds)
        self.assertIn("intercept", kinds)


class TaskTests(unittest.TestCase):
    def test_defend_task_targets_enemy(self):
        world = make_world(
            ships=[make_ship(1, hull=2, wbanks=4, tube=2, eleN=200)],
            targets=[make_target(100, owner=2, hull=2)],
        )
        plan = plan_military(world)
        self.assertTrue(plan.tasks)
        task = plan.tasks[0]
        self.assertEqual(task.enemy, 2)
        self.assertIn(task.mission, (MISSION_KILL, MISSION_INTERCEPT))
        self.assertIsNotNone(task.waypoint)

    def test_strong_ship_intercepts(self):
        world = make_world(
            ships=[make_ship(1, hull=13, wbanks=8, tube=6, eleN=260)],
            targets=[make_target(100, owner=2, hull=1)],
        )
        plan = plan_military(world)
        missions = {task.mission for task in plan.tasks}
        self.assertIn(MISSION_INTERCEPT, missions)
        intercept = next(
            task for task in plan.tasks if task.mission == MISSION_INTERCEPT
        )
        self.assertEqual(intercept.target_id, 100)
        self.assertEqual(intercept.waypoint, (120, 100))

    def test_minelayer_lays_mines(self):
        # Fast engine: the 70 ly leg must be payable at the turn-minimal
        # warp (fuel policy: no slowdown to save fuel).
        ship = make_ship(
            1, hull=11, tube=8, wbanks=1, fish=10, eng=9, eleN=160
        )
        role = classify_ship(ship)
        world = make_world(ships=[ship])
        campaign = Campaign(
            kind="mine",
            priority=40,
            target_id=1,
            position=(50, 50),
            owner=0,
            role="minelayer",
        )
        from vgap_bot.military import assign_tasks

        tasks = assign_tasks(world, [campaign], [role])
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].mission, MISSION_LAY_MINES)
        self.assertEqual(tasks[0].waypoint, (50, 50))

    def test_sweeper_clears_mines(self):
        # A sweeper needs fuel for its mission (a dry ship is sent to refuel).
        ship = make_ship(1, hull=9, wbanks=4, eleN=100)
        role = classify_ship(ship)
        world = make_world(ships=[ship])
        campaign = Campaign(
            kind="sweep",
            priority=60,
            target_id=5,
            position=(60, 60),
            role="sweeper",
        )
        from vgap_bot.military import assign_tasks

        tasks = assign_tasks(world, [campaign], [role])
        self.assertEqual(tasks[0].mission, MISSION_MINE_SWEEP)

    def test_explore_without_targets(self):
        # At the map centre the patrol point is 300 ly away; 100 kt is
        # enough for a warp-2 hop there.
        ship = make_ship(
            1, hull=1, wbanks=1, eleN=100, xShip=2000, yShip=2000
        )
        world = make_world(ships=[ship])
        plan = plan_military(world)
        self.assertTrue(plan.tasks)
        self.assertEqual(plan.tasks[0].mission, MISSION_EXPLORE)
        self.assertNotEqual(plan.tasks[0].speed, 1)

    def test_loaded_colony_ship_is_left_alone(self):
        ship = make_ship(1, hull=1, col=10, mission=6)
        world = make_world(ships=[ship])
        plan = plan_military(world)
        self.assertEqual(plan.tasks, [])


# ---------------------------------------------------------------------------
# Fuel (E1)
# ---------------------------------------------------------------------------
class FuelTests(unittest.TestCase):
    def test_fuel_usage_matches_the_phost_formula(self):
        # Hull 17 has mass 130. At warp 6, engine 2 burns 21600:
        # Trunc((ERnd(130/10) * 100 * 21600) / (10000 * 36)) = 78.
        ship = make_ship(1, hull=17, eng=2, eleN=0)
        self.assertEqual(fuel_usage(ship, 100, 6), 78)
        # Cargo and fuel are part of the mass.
        ship.eleN = 600
        self.assertGreater(fuel_usage(ship, 100, 6), 78)

    def test_fuel_usage_grows_with_warp_and_distance(self):
        ship = make_ship(1, hull=13, eng=4, eleN=100)
        self.assertGreater(fuel_usage(ship, 100, 9), fuel_usage(ship, 100, 6))
        self.assertGreater(fuel_usage(ship, 200, 6), fuel_usage(ship, 100, 6))
        self.assertEqual(fuel_usage(ship, 0, 6), 0)
        self.assertEqual(fuel_usage(ship, 100, 0), 0)

    def test_trip_fuel_reserves_the_return_path(self):
        ship = make_ship(1, hull=17, eng=2, eleN=0)
        one_way, with_reserve = trip_fuel(ship, 100, 6)
        self.assertEqual(one_way, 78)
        self.assertGreater(with_reserve, one_way)

    def test_dry_ship_at_own_planet_gathers_fuel(self):
        planet = make_planet(Id=5, Nmined=500)
        ship = make_ship(1, hull=15, xShip=100, yShip=100, eleN=0)
        world = make_world([planet], [ship], target_positions={5: (100, 100)})
        campaign = Campaign(
            kind="explore", priority=20, position=(400, 400), role="scout"
        )
        tasks = assign_tasks(world, [campaign], [classify_ship(ship)])
        self.assertEqual(tasks[0].mission, MISSION_GATHER_FUEL)
        self.assertIsNone(tasks[0].waypoint)
        self.assertEqual(tasks[0].speed, 0)

    def test_dry_ship_on_non_own_planet_beams_up_fuel(self):
        foreign = make_planet(Id=99, owner=2, Nmined=200)
        ship = make_ship(1, hull=15, xShip=300, yShip=300, eleN=0)
        world = make_world([foreign], [ship], target_positions={99: (300, 300)})
        tasks = idle_tasks(world, None)
        self.assertTrue(tasks)
        self.assertEqual(tasks[0].mission, MISSION_GATHER_FUEL)
        self.assertIsNone(tasks[0].waypoint)
        self.assertEqual(tasks[0].speed, 0)
        self.assertIn("beam up fuel", tasks[0].reason)

    def test_fuelled_ship_keeps_its_waypoint(self):
        planet = make_planet(Id=5, Nmined=500)
        ship = make_ship(1, hull=15, xShip=100, yShip=100, eleN=200)
        world = make_world([planet], [ship], target_positions={5: (100, 100)})
        campaign = Campaign(
            kind="explore", priority=20, position=(180, 100), role="scout"
        )
        tasks = assign_tasks(world, [campaign], [classify_ship(ship)])
        self.assertEqual(tasks[0].waypoint, (180, 100))
        self.assertGreater(tasks[0].speed, 0)

    def test_fuel_limits_the_chosen_warp(self):
        planet = make_planet(Id=5, Nmined=0)
        dry = make_ship(1, hull=17, eleN=50, xShip=100, yShip=100)
        world = make_world([planet], [dry], target_positions={5: (100, 100)})
        campaign = Campaign(
            kind="explore", priority=20, position=(200, 100), role="scout"
        )
        low = assign_tasks(world, [campaign], [classify_ship(dry)])[0]
        # 50 kt cannot pay for any warp that covers 100 ly in the minimum
        # two turns; warp 1 is forbidden and slowing down is not allowed.
        self.assertEqual(low.speed, 0)
        dry.eleN = 600
        high = assign_tasks(world, [campaign], [classify_ship(dry)])[0]
        # Warps 8 and 9 both need two turns; warp 8 is the cheaper one.
        self.assertEqual(high.speed, 8)
        self.assertGreater(high.speed, low.speed)

    def test_warp_one_is_never_used_for_movement(self):
        planet = make_planet(Id=5, Nmined=0)
        ship = make_ship(1, hull=17, eleN=40, xShip=100, yShip=100)
        world = make_world([planet], [ship], target_positions={5: (100, 100)})
        campaign = Campaign(
            kind="explore", priority=20, position=(300, 100), role="scout"
        )
        task = assign_tasks(world, [campaign], [classify_ship(ship)])[0]
        self.assertNotEqual(task.speed, 1)
        self.assertIn(task.speed, (0, *range(MIN_MOVING_WARP, 10)))

    def test_minimal_warp_that_reaches_the_target(self):
        ship = make_ship(1, hull=17, eleN=600, xShip=100, yShip=100)
        world = make_world([], [ship])
        campaign = Campaign(
            kind="explore", priority=20, position=(110, 100), role="scout"
        )
        task = assign_tasks(world, [campaign], [classify_ship(ship)])[0]
        # distance 10: warp 3 covers only 9, warp 4 covers 16.
        self.assertEqual(task.speed, 4)

    def test_distant_target_gets_progress_warp(self):
        ship = make_ship(1, hull=17, eleN=5000, xShip=100, yShip=100)
        world = make_world([], [ship])
        campaign = Campaign(
            kind="explore", priority=20, position=(200, 100), role="scout"
        )
        task = assign_tasks(world, [campaign], [classify_ship(ship)])[0]
        self.assertGreaterEqual(task.speed, MIN_MOVING_WARP)
        self.assertNotEqual(task.speed, 1)

    def test_ship_without_fuel_source_does_not_move(self):
        ship = make_ship(1, hull=15, xShip=100, yShip=100, eleN=0)
        world = make_world([], [ship])
        campaign = Campaign(
            kind="explore", priority=20, position=(400, 400), role="scout"
        )
        tasks = assign_tasks(world, [campaign], [classify_ship(ship)])
        self.assertIsNone(tasks[0].waypoint)
        self.assertEqual(tasks[0].speed, 0)

    def test_planet_reserve_is_waived_only_on_the_fuel_wait_path(self):
        # 500 kt is below the expansion reserve: role allocation keeps it,
        # but a dry ship on the fuel-wait path may take the last neutronium
        # so it can move again.
        planet = make_planet(Id=5, Nmined=500)
        dry = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        fuelled = make_ship(2, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [planet], [dry], target_positions={5: (100, 100)}
        )
        self.assertFalse(planet_can_refuel(world, planet, dry))
        self.assertTrue(
            planet_can_refuel(world, planet, dry, waive_reserve=True)
        )
        # A ship that still has fuel never gets the waiver.
        self.assertFalse(
            planet_can_refuel(world, planet, fuelled, waive_reserve=True)
        )
        tasks = idle_tasks(world)
        # At an own world the idle pass no longer beams fuel with mission 11:
        # with no reachable leg it keeps a useful mission 1 hold, and it never
        # loads a full tank blindly.
        self.assertNotEqual(tasks[0].mission, MISSION_GATHER_FUEL)
        self.assertEqual(tasks[0].mission, MISSION_EXPLORE)
        self.assertEqual(tasks[0].load, {})
        self.assertIn("mission-11", tasks[0].reason)
        # An explicit paired load may still spend the stock.
        self.assertTrue(planet_can_refuel(world, planet, paired_loads={5}))
        self.assertTrue(
            planet_can_refuel(world, planet, fuelled, paired_loads={5})
        )
        planet.planet.Nmined = 1000
        self.assertTrue(planet_can_refuel(world, planet, fuelled))

    def test_dry_ship_names_the_nearest_source_while_waiting(self):
        planet = make_planet(Id=5, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (300, 100)}
        )
        task = idle_tasks(world)[0]
        # A dry ship that cannot reach the source is not re-parked on
        # mission 11: it takes a useful non-combat post and the reason
        # names the source.  It must not promise a tanker queue that may
        # have no tanker at all.
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        # The idle pass keeps the ship's real role (a Small Freighter is not
        # relabelled a scout) and only a real scout may sweep: the dry
        # freighter holds in space.
        self.assertEqual(task.role, "freighter")
        self.assertEqual(task.mission, 0)
        self.assertNotIn("tanker queue may deliver", task.reason)
        self.assertIn("nearest fuel source #5", task.reason)

    def test_ship_at_an_exhausted_world_moves_to_another_source(self):
        # The world under the ship cannot refuel it: instead of garrisoning
        # there for the match, fly to the nearest reachable source.
        home = make_planet(Id=5, owner=1, Nmined=0)
        source = make_planet(Id=6, owner=1, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [home, source],
            [ship],
            target_positions={5: (100, 100), 6: (160, 100)},
        )
        task = idle_tasks(world)[0]
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertEqual(task.waypoint, (160, 100))
        self.assertIn("#5 cannot refuel", task.reason)
        self.assertIn("source #6", task.reason)

    def test_fuel_queue_caps_ships_per_planet(self):
        planet = make_planet(Id=5, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        self.assertTrue(planet_can_refuel(world, planet))
        self.assertFalse(
            planet_can_refuel(
                world, planet, queue={5: FUEL_QUEUE_LIMIT}
            )
        )
        self.assertTrue(
            planet_can_refuel(
                world, planet, queue={5: FUEL_QUEUE_LIMIT - 1}
            )
        )

    def test_small_tank_ship_does_not_wait_for_a_full_tank(self):
        # 180 of 200 kt already pays for the trip and its reserve: the ship
        # must move instead of sitting on mission 11 until the tank is full.
        planet = make_planet(Id=5, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=180, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        campaign = Campaign(
            kind="explore", priority=20, position=(120, 100), role="scout"
        )
        task = assign_tasks(world, [campaign], [classify_ship(ship)])[0]
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIsNotNone(task.waypoint)


class FuelSourceLoadTests(unittest.TestCase):
    """A hold at a fuelled source loads with paired orders, not just waits."""

    @staticmethod
    def _hold(ship_id: int = 1) -> ShipTask:
        return ShipTask(
            ship_id=ship_id,
            role="refuel",
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="idle: refuel at 5",
        )

    def test_source_hold_gets_paired_load_orders(self):
        planet = make_planet(Id=5, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        # The idle pass no longer issues a mission-11 hold at an own world;
        # fuel_load_tasks still pairs an explicit fuel hold with 0x0B/0x19.
        tasks = fuel_load_tasks(world, [self._hold()])
        task = tasks[0]
        tank = HULLS[15].fuel
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertEqual(task.load[SHIP_CARGO_FUEL], tank)
        self.assertEqual(task.planet_load[PLANET_CARGO_N], 5000 - tank)
        self.assertEqual(task.load_planet, 5)
        self.assertIn("loading", task.reason)
        codes = [command.code for command in task_commands(tasks)]
        self.assertIn(CMD_FUEL, codes)
        self.assertIn(PLANET_CARGO_N, codes)

    def test_a_planet_load_has_no_pair_fields(self):
        planet = make_planet(Id=5, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        tasks = fuel_load_tasks(world, [self._hold()])
        task = tasks[0]
        self.assertEqual((task.pair_id, task.pair_role), ("", ""))
        self.assertIsNone(task.fuel_give)
        self.assertIsNone(task.fuel_target)
        commands = task_commands(
            tasks,
            turn=1,
            race=1,
            ledger=TaskLedger(mode="enforce", turn=1),
        )
        codes = [command.code for command in commands]
        self.assertIn(CMD_FUEL, codes)
        self.assertIn(PLANET_CARGO_N, codes)

    def test_hold_on_an_unmineable_core_names_no_mines(self):
        # Surface 0 and no mines: the core potential never becomes fuel, so
        # the hold must say that instead of promising a future load.
        planet = make_planet(Id=5, Nmined=0, Nground=50000, Ndens=80)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        task = fuel_load_tasks(world, [self._hold()])[0]
        self.assertEqual(task.load, {})
        self.assertIn("surface 0 kt", task.reason)
        self.assertIn("no mines", task.reason)

    def test_two_ships_share_one_planet_stock(self):
        planet = make_planet(Id=5, Nmined=300)
        first = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        second = make_ship(2, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [first, second],
            target_positions={5: (100, 100)},
        )
        tasks = fuel_load_tasks(
            world, [self._hold(1), self._hold(2)]
        )
        first_load = tasks[0].load[SHIP_CARGO_FUEL] - first.eleN
        second_load = (
            tasks[1].load[SHIP_CARGO_FUEL] - second.eleN
            if tasks[1].load
            else 0
        )
        self.assertGreater(first_load, 0)
        self.assertLessEqual(first_load + second_load, 300)
        self.assertEqual(tasks[0].planet_load[PLANET_CARGO_N], 300 - first_load)
        if second_load:
            self.assertEqual(tasks[1].planet_load[PLANET_CARGO_N], 0)

    def test_dry_ship_may_take_the_last_neutronium(self):
        planet = make_planet(Id=5, Nmined=500)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        task = fuel_load_tasks(world, [self._hold()])[0]
        self.assertIn(SHIP_CARGO_FUEL, task.load)
        self.assertEqual(
            task.planet_load[PLANET_CARGO_N]
            + (task.load[SHIP_CARGO_FUEL] - ship.eleN),
            500,
        )

    def test_fuelled_ship_takes_the_reserve_when_that_is_all(self):
        # The expansion reserve must not keep a ship parked next to the
        # only neutronium it was sent for (source-hold-no-load): when the
        # reserve is the sole reason the hold cannot load, it is waived.
        planet = make_planet(Id=5, Nmined=500)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        task = fuel_load_tasks(world, [self._hold()])[0]
        self.assertIn(SHIP_CARGO_FUEL, task.load)
        self.assertEqual(task.load[SHIP_CARGO_FUEL], 200)
        self.assertIn("reserve 0 kt waived", task.reason)

    def test_fuelled_ship_keeps_the_reserve_when_stock_is_above_it(self):
        # With more than the reserve on the surface the ship loads only
        # the surplus: the expansion stock stays untouched.
        planet = make_planet(Id=5, Nmined=1100)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        task = fuel_load_tasks(world, [self._hold()])[0]
        self.assertEqual(task.load[SHIP_CARGO_FUEL] - ship.eleN, 100)
        self.assertEqual(
            task.planet_load[PLANET_CARGO_N], FUEL_PLANET_RESERVE
        )
        self.assertIn(f"reserve {FUEL_PLANET_RESERVE} kt", task.reason)

    def test_queue_full_is_named(self):
        planet = make_planet(Id=5, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        refusal = planet_refuel_refusal(
            world, planet, ship, queue={5: FUEL_QUEUE_LIMIT}
        )
        self.assertIn("fuel queue full", refusal)
        self.assertIn(f"{FUEL_QUEUE_LIMIT}/{FUEL_QUEUE_LIMIT}", refusal)

    def test_empty_source_reason_names_surface_potential_queue_owner(self):
        # "reserve 1000 kt" alone hid why the planet gave nothing: the
        # reason now carries the surface, the core potential, the queue
        # and the planet owner.
        planet = make_planet(Id=5, Nmined=0, Nground=0)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        task = fuel_load_tasks(world, [self._hold()], queue={5: 2})[0]
        self.assertEqual(task.load, {})
        self.assertIn("surface 0 kt", task.reason)
        self.assertIn("core potential 0 kt", task.reason)
        self.assertIn(f"queue 2/{FUEL_QUEUE_LIMIT}", task.reason)
        self.assertIn("owner #1", task.reason)


class TravelWarpTests(unittest.TestCase):
    """User rule: fewest turns first, then the smallest warp."""

    def test_equal_turns_keep_the_smaller_warp(self):
        ship = make_ship(1, hull=15, eleN=5000)
        # 90 ly: warp 7, 8 and 9 all need two turns; warp 7 burns least.
        self.assertEqual(_travel_warp(ship, 90, urgent=False), 7)
        # 64 ly: warp 8 reaches it in one turn, warp 9 is no faster.
        self.assertEqual(_travel_warp(ship, 64, urgent=False), 8)
        # 10 ly: warp 4 covers 16 ly in one turn; warp 3 needs two.
        self.assertEqual(_travel_warp(ship, 10, urgent=False), 4)

    def test_unpayable_min_turn_warp_is_not_lowered(self):
        # User rule: never lower the warp to save fuel when that adds turns.
        # 100 ly needs 2 turns (warp 8 or 9); 100 kt pays neither (104/117),
        # so the ship holds instead of falling back to warp 7 (3 turns).
        ship = make_ship(1, hull=15, eleN=100)
        self.assertEqual(_travel_warp(ship, 100, urgent=True), 0)
        # With enough fuel for the cheaper equal-turn warp, warp 8 wins.
        ship.eleN = 120
        self.assertEqual(_travel_warp(ship, 100, urgent=True), 8)

    def test_empty_tank_never_moves(self):
        ship = make_ship(1, hull=15, eleN=0)
        self.assertEqual(_travel_warp(ship, 100, urgent=True), 0)


class FuelPotentialTests(unittest.TestCase):
    """User rule: a rich core is fuel potential, not a dead planet."""

    def test_core_raises_the_potential(self):
        rich = make_planet(Id=5, Nmined=0, Nground=50000, Ndens=80, mines=100)
        poor = make_planet(Id=6, Nmined=0, Nground=100, Ndens=10, mines=100)
        self.assertGreater(fuel_potential(rich), fuel_potential(poor))
        self.assertGreaterEqual(fuel_potential(rich), 1000)
        self.assertGreater(fuel_mining_rate(rich), fuel_mining_rate(poor))

    def test_core_only_planet_can_refuel(self):
        rich = make_planet(Id=5, Nmined=0, Nground=50000, Ndens=80, mines=100)
        poor = make_planet(Id=6, Nmined=0, Nground=100, Ndens=10, mines=100)
        ship = make_ship(1, hull=15, eleN=0)
        world = make_world([rich, poor], [ship])
        self.assertTrue(planet_can_refuel(world, rich, ship))
        self.assertFalse(planet_can_refuel(world, poor, ship))

    def test_core_without_mines_is_not_a_refuel_source(self):
        # A rich core is only fuel when a mine extracts it: with no mines the
        # ship would wait forever (source-hold-no-load).
        planet = make_planet(Id=5, Nmined=0, Nground=50000, Ndens=80)
        ship = make_ship(1, hull=15, eleN=0)
        world = make_world([planet], [ship])
        self.assertFalse(planet_can_refuel(world, planet, ship))
        refusal = planet_refuel_refusal(world, planet, ship)
        self.assertIn("not mined", refusal)
        self.assertIn("no mines", refusal)

    def test_core_with_mines_is_still_a_source(self):
        planet = make_planet(
            Id=5, Nmined=0, Nground=50000, Ndens=80, mines=10
        )
        ship = make_ship(1, hull=15, eleN=0)
        world = make_world([planet], [ship])
        self.assertTrue(planet_can_refuel(world, planet, ship))
        self.assertIn("kt/turn", planet_refuel_refusal(world, planet, ship))

    def test_nearest_source_weighs_mining_readiness(self):
        # A is closer but its thin core needs ~1000 turns; B is farther but
        # its dense core reaches the reserve in a few turns.
        near = make_planet(
            Id=5, Nmined=0, Nground=2000, Ndens=50, mines=1
        )
        near.position = (150, 100)
        far = make_planet(
            Id=6, Nmined=0, Nground=50000, Ndens=80, mines=100
        )
        far.position = (300, 100)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world([near, far], [ship])
        source = _nearest_fuel_planet(world, (100, 100), ship=ship)
        self.assertIsNotNone(source)
        self.assertEqual(source[1].id, 6)
        self.assertIn("potential", fuel_source_note(source[1]))


class ScoutFuelMarginTests(unittest.TestCase):
    """User rule: a scout carries at least 20 % more than the one-way burn."""

    def test_fuel_for_trip_adds_the_scout_margin(self):
        ship = make_ship(1, hull=17, eleN=0)
        one_way = fuel_usage(ship, 100, 7)
        wanted = _fuel_for_trip(ship, 100, 7, margin=0.2)
        self.assertGreater(wanted, one_way)
        self.assertGreaterEqual(wanted * 5, one_way * 6)

    def test_expansion_one_way_load_has_the_margin(self):
        home = make_planet(Id=5, owner=1, Nmined=5000)
        ship = make_ship(1, hull=17, eleN=0, xShip=100, yShip=100)
        world = make_world([home], [ship])
        warp, target = _expansion_speed(
            world, ship, 100, home, one_way=True
        )
        self.assertGreater(warp, 0)
        usage, _reserve = trip_fuel(ship, 100, warp)
        self.assertGreaterEqual(target, usage + usage // 5)


class ExpansionRouteFuelConsistencyTests(unittest.TestCase):
    def test_route_speed_matches_reason_after_load_mass(self):
        # s6004 hull17 case through expansion route: should keep warp 7 and
        # include actual warp / margin info; speed must match reason.
        home = make_planet(Id=5, owner=1, Nmined=5000)
        home.position = (2162, 2497)
        target = make_planet(Id=205, owner=0)
        target.position = (2193, 2531)
        ship = make_ship(1, hull=17, eng=7, eleN=0, xShip=2162, yShip=2497)
        world = make_world([home, target], [ship], target_positions={205: (2193, 2531), 5: (2162, 2497)})
        route = SimpleNamespace(
            ship_id=1,
            reason='route test',
            first_leg=SimpleNamespace(planet_id=205, position=(2193, 2531), distance=46.01),
        )
        plan = SimpleNamespace(colonizations=[], drops=[], routes=[route], recalls=[])
        tasks = expansion_tasks(world, plan, None)
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.speed, 7)
        self.assertIn('warp 7', task.reason.lower())
        # target fuel must cover loaded burn at warp 7
        target_fuel = task.load.get(0x0B, ship.eleN)
        self.assertGreaterEqual(target_fuel, fuel_usage(ship, 46.01, 7, extra_fuel=max(0, target_fuel-ship.eleN)))
        self.assertGreaterEqual(target_fuel, 9)


class MultiTurnFuelTests(unittest.TestCase):
    """User rule: plan the destination state, not only this turn."""

    def test_refuel_at_destination_lowers_the_load(self):
        home = make_planet(Id=5, owner=1, Nmined=5000)
        rich = make_planet(Id=17, owner=1, Nmined=5000, temp=50)
        dry = make_planet(Id=18, owner=1, Nmined=0, Nground=0, temp=50)
        ship = make_ship(1, hull=17, eleN=0, xShip=100, yShip=100)
        world = make_world([home, rich, dry], [ship])
        with_refuel = plan_leg_fuel(world, ship, 20, rich, home=home)
        without = plan_leg_fuel(world, ship, 20, dry, home=home)
        self.assertTrue(with_refuel.refuel)
        self.assertFalse(without.refuel)
        self.assertLess(with_refuel.fuel_target, without.fuel_target)
        self.assertIn("refuel there", with_refuel.reason)
        self.assertIn("way back", without.reason)
        self.assertIn("one-way", with_refuel.reason)

    def test_s6004_neutral_one_way_has_margin_and_loaded_mass(self):
        # s6004 case: hull 17 (130kt), engine 7, fuel 0, distance 46.01 ly.
        # One-way burn by empty mass is 6 kt, but loaded burn is 7 kt.
        # P2 requires +20% margin and target covering loaded burn.
        home = make_planet(Id=5, owner=1, Nmined=5000)
        target = make_planet(Id=205, owner=0, Nmined=0, Nground=0, temp=50)
        ship = make_ship(1, hull=17, eng=7, eleN=0, xShip=2162, yShip=2497)
        world = make_world([home, target], [ship], target_positions={205: (2193, 2531)})
        plan = plan_leg_fuel(world, ship, 46.01, target, home=home)
        self.assertEqual(plan.warp, 7)
        loaded_burn = fuel_usage(ship, 46.01, 7, extra_fuel=max(0, plan.fuel_target - ship.eleN))
        self.assertGreaterEqual(plan.fuel_target, loaded_burn)
        self.assertGreaterEqual(plan.fuel_target, 9)  # 7 burn + >=2 margin
        self.assertIn('+20%', plan.reason)
        self.assertIn('warp 7', plan.reason)
        # Safety: no arrival at zero.
        self.assertGreater(plan.fuel_target - loaded_burn, 0)


class TerraformerTests(unittest.TestCase):
    """User rule: terraformers serve big-need planets only (growth-blocking)."""

    def _world(self):
        cold = make_planet(Id=17, owner=1, temp=10, natives=20000, nrace=1)
        cold.position = (300, 100)
        hot = make_planet(Id=18, owner=1, temp=90, natives=20000, nrace=1)
        hot.position = (400, 100)
        ideal = make_planet(Id=19, owner=1, temp=50)
        ideal.position = (200, 100)
        world = make_world(
            [cold, hot, ideal],
            [make_ship(1, hull=3, eleN=100, xShip=100, yShip=100)],
            target_positions={17: (300, 100), 18: (400, 100), 19: (200, 100)},
        )
        return world

    def test_heater_targets_a_cold_planet(self):
        target = terraform_target(self._world(), 3, 1, (100, 100))
        self.assertIsNotNone(target)
        self.assertEqual(target.id, 17)

    def test_cooler_targets_a_hot_planet(self):
        target = terraform_target(self._world(), 8, 1, (100, 100))
        self.assertIsNotNone(target)
        self.assertEqual(target.id, 18)

    def test_planet_at_50_degrees_is_not_a_target(self):
        ideal = make_planet(Id=19, owner=1, temp=50)
        ideal.position = (200, 100)
        world = make_world(
            [ideal],
            [make_ship(1, hull=3, eleN=100)],
            target_positions={19: (200, 100)},
        )
        self.assertIsNone(terraform_target(world, 3, 1, (100, 100)))

    def test_mild_off_optimum_planet_is_not_a_target(self):
        mild = make_planet(Id=17, owner=1, temp=20, natives=20000, nrace=1)
        mild.position = (300, 100)
        world = make_world(
            [mild],
            [make_ship(1, hull=3, eleN=100, xShip=100, yShip=100)],
            target_positions={17: (300, 100)},
        )
        self.assertIsNone(terraform_target(world, 3, 1, (100, 100)))

    def test_role_routes_the_terraformer_to_big_need_planet(self):
        world = self._world()
        roles = classify_fleet([ship.ship for ship in world.owned_ships])
        assignment = allocate_roles(
            world, roles, [], assess_balance(world, roles, [])
        )[1]
        self.assertEqual(assignment.role, "support")
        self.assertEqual(assignment.target_id, 17)
        self.assertEqual(assignment.target_position, (300, 100))
        self.assertIn("planet #17 temp 10 -> 50", assignment.reason)


class TankerTowTests(unittest.TestCase):
    """User rule: a tanker tugs a weak ship instead of waiting forever."""

    def _world(self):
        weak = make_ship(
            1, hull=105, eng=1, eleN=100, xShip=200, yShip=100
        )
        tug = make_ship(2, hull=17, eng=7, eleN=600, xShip=200, yShip=100)
        world = make_world(
            [], [weak, tug], target_positions={17: (300, 100)}
        )
        goal = ShipTask(
            ship_id=1,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=(300, 100),
            target_id=17,
            enemy=0,
            speed=2,
            reason="Merlin with engine 1 heads for the new centre",
        )
        return world, goal

    def test_tanker_tows_a_weak_engined_ship_to_its_goal(self):
        world, goal = self._world()
        result = plan_tanker_tows(world, [goal], FuelWaitBook(), turn=5)
        tug = next(task for task in result if task.ship_id == 2)
        towed = next(task for task in result if task.ship_id == 1)
        self.assertEqual(tug.mission, MISSION_TOW)
        self.assertEqual(tug.tow, 1)
        self.assertEqual(tug.waypoint, (300, 100))
        self.assertGreater(tug.speed, 1)
        self.assertIn("tow #1", tug.reason)
        self.assertIn("logistics centre #17", tug.reason)
        self.assertEqual(towed.speed, 0)
        self.assertIsNone(towed.waypoint)
        self.assertIn("towed by tanker #2", towed.reason)
        commands = task_commands(result)
        tow = next(command for command in commands if command.code == CMD_TOW)
        self.assertEqual(tow.target_id, 2)
        self.assertEqual(tow.params[0], 1)

    def test_tow_pair_carries_matching_identity_on_both_sides(self):
        world, goal = self._world()
        result = plan_tanker_tows(world, [goal], FuelWaitBook(), turn=5)
        tug = next(task for task in result if task.ship_id == 2)
        towed = next(task for task in result if task.ship_id == 1)
        self.assertTrue(tug.pair_id)
        self.assertEqual(tug.pair_id, towed.pair_id)
        self.assertEqual(tug.pair_id, "P0-1-2")
        self.assertEqual(tug.pair_role, "tug")
        self.assertEqual(towed.pair_role, "towed")
        ledger = TaskLedger(mode="enforce", turn=5)
        self.assertEqual(
            _ledger_facts(world, tug, ledger).pair_id,
            _ledger_facts(world, towed, ledger).pair_id,
        )
        self.assertTrue(_ledger_facts(world, tug, ledger).is_pair)
        self.assertTrue(_ledger_facts(world, towed, ledger).is_pair)

    def test_valid_tow_pair_survives_reconcile_and_split_cancels_both(self):
        world, goal = self._world()
        planned = plan_tanker_tows(world, [goal], FuelWaitBook(), turn=5)
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.begin_turn(world, {}, turn=5)
        tasks = _dedupe_tasks(planned, ledger=ledger)
        kept = ledger.reconcile(
            world,
            tasks,
            facts_of=lambda task: _ledger_facts(world, task, ledger),
            resolve=lambda task, intent: _resolve_stall(
                world, task, intent
            ),
            turn=5,
            hold_is_justified=lambda task, intent: _hold_is_justified(
                world, task, intent
            ),
            target_exists=lambda facts: True,
            event_of=lambda task: "",
        )
        self.assertEqual({task.ship_id for task in kept}, {1, 2})
        ledger.pair_grace = 0
        tug = next(task for task in kept if task.ship_id == 2)
        # The towed half is gone (released): the pair is really split.
        ledger.ships[1].status = "released"
        split = ledger.reconcile(
            world,
            [tug],
            facts_of=lambda task: _ledger_facts(world, task, ledger),
            resolve=lambda task, intent: _resolve_stall(
                world, task, intent
            ),
            turn=6,
            hold_is_justified=lambda task, intent: _hold_is_justified(
                world, task, intent
            ),
            target_exists=lambda facts: True,
            event_of=lambda task: "",
        )
        self.assertEqual(split, [])
        self.assertEqual(ledger.ships[1].status, "released")
        self.assertEqual(ledger.ships[2].status, "released")

    def test_a_paired_ship_is_not_towed(self):
        world, goal = self._world()
        goal = replace(goal, pair_id="P-other", pair_role="receiver")
        result = plan_tanker_tows(
            world,
            [goal],
            FuelWaitBook(),
            turn=5,
            ledger=TaskLedger(mode="enforce", turn=5),
        )
        self.assertFalse(
            any(task.ship_id == 2 and task.tow for task in result)
        )

    def test_a_tug_in_a_pair_is_not_reused(self):
        world, goal = self._world()
        tug_task = ShipTask(
            ship_id=2,
            role="logistics",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="other pair",
            pair_id="P-other",
            pair_role="giver",
        )
        result = plan_tanker_tows(
            world,
            [goal, tug_task],
            FuelWaitBook(),
            turn=5,
            ledger=TaskLedger(mode="enforce", turn=5),
        )
        self.assertEqual(
            next(task for task in result if task.ship_id == 2).pair_id,
            "P-other",
        )
        self.assertNotIn(
            "towed by tanker",
            next(task for task in result if task.ship_id == 1).reason,
        )

    def test_tow_order_waits_for_rendezvous(self):
        # The host applies the tow order at once and refuses it while the
        # hulls are apart: the tug must fly a normal rendezvous leg first.
        weak = make_ship(
            1, hull=105, eng=1, eleN=100, xShip=260, yShip=100
        )
        tug = make_ship(2, hull=17, eng=7, eleN=600, xShip=200, yShip=100)
        world = make_world(
            [], [weak, tug], target_positions={17: (300, 100)}
        )
        goal = ShipTask(
            ship_id=1,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=(300, 100),
            target_id=17,
            enemy=0,
            speed=2,
            reason="Merlin with engine 1 heads for the new centre",
        )
        result = plan_tanker_tows(world, [goal], FuelWaitBook(), turn=5)
        tug_task = next(task for task in result if task.ship_id == 2)
        towed_task = next(task for task in result if task.ship_id == 1)
        self.assertNotEqual(tug_task.mission, MISSION_TOW)
        self.assertEqual(tug_task.tow, 0)
        self.assertEqual(tug_task.waypoint, (260, 100))
        self.assertIn("leg to rendezvous", tug_task.reason)
        self.assertIn("(200, 100)", tug_task.reason)
        self.assertIn("(260, 100)", tug_task.reason)
        self.assertIn("rendezvous", towed_task.reason)
        self.assertFalse(
            any(
                command.code == CMD_TOW
                for command in task_commands(result)
            )
        )

    def test_adjacent_hulls_are_not_colocated_for_the_tow(self):
        # Distance 1 is still "different coordinates" for the host.
        weak = make_ship(
            1, hull=105, eng=1, eleN=100, xShip=201, yShip=100
        )
        tug = make_ship(2, hull=17, eng=7, eleN=600, xShip=200, yShip=100)
        world = make_world(
            [], [weak, tug], target_positions={17: (300, 100)}
        )
        goal = ShipTask(
            ship_id=1,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=(300, 100),
            target_id=17,
            enemy=0,
            speed=2,
            reason="weak ship heads for the centre",
        )
        result = plan_tanker_tows(world, [goal], FuelWaitBook(), turn=5)
        tug_task = next(task for task in result if task.ship_id == 2)
        self.assertNotEqual(tug_task.mission, MISSION_TOW)
        self.assertEqual(tug_task.tow, 0)

    def test_separated_running_tow_returns_to_the_rendezvous_leg(self):
        # A tow order already issued but no longer co-located must not stay
        # mission 7: the host would delete it and flag Yellow Alert.
        towed = make_ship(
            1, hull=105, eng=1, eleN=100, xShip=260, yShip=100
        )
        tug = make_ship(
            2,
            hull=17,
            eng=7,
            eleN=600,
            xShip=200,
            yShip=100,
            mission=MISSION_TOW,
            tow=1,
        )
        world = make_world(
            [], [tug, towed], target_positions={17: (300, 100)}
        )
        task = ShipTask(
            ship_id=2,
            role="logistics",
            mission=MISSION_TOW,
            waypoint=(300, 100),
            target_id=17,
            enemy=0,
            speed=3,
            reason="tow #1 to the centre",
            tow=1,
            logistics=True,
        )
        result = plan_tanker_tows(world, [task], FuelWaitBook(), turn=5)
        tug_task = next(task for task in result if task.ship_id == 2)
        self.assertNotEqual(tug_task.mission, MISSION_TOW)
        self.assertEqual(tug_task.tow, 0)
        self.assertEqual(tug_task.waypoint, (260, 100))
        self.assertIn("leg to rendezvous", tug_task.reason)

    def test_stranded_ship_without_a_tanker_does_not_wait_forever(self):
        planet = make_planet(Id=5, Nmined=0)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT})
        waiting = ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="no fuel: waiting for a tanker",
        )
        result = plan_fuel_tankers(world, [waiting], book, turn=6)[0]
        self.assertNotEqual(result.mission, MISSION_GATHER_FUEL)
        self.assertEqual(result.speed, 0)
        self.assertIn("write the wait off", result.reason)


class FuelWaitTests(unittest.TestCase):
    """FIX-01: a mission 11 wait is counted and escalated, never terminal."""

    def _waiting_task(self) -> ShipTask:
        return ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="no fuel: waiting for a tanker",
        )

    def test_escalation_keeps_a_freighter_contract_role(self):
        """A dry freighter is never relabelled a scout by the rotation."""
        ship = make_ship(1, hull=16, eleN=0, xShip=100, yShip=100)
        world = make_world([], [ship])
        book = FuelWaitBook(
            waits={1: FUEL_WAIT_LIMIT - 1}, written={1: ("scout", 1)}
        )
        contract = ShipContract(
            ship_id=1,
            role=ROLE_FREIGHTER,
            phase="logistics",
            owner="logistics",
            created_turn=0,
            allowed_task_roles=("freighter", "logistics", "transport"),
        )
        result = escalate_fuel_waits(
            world, [self._waiting_task()], book, contracts={1: contract}
        )[0]
        self.assertNotEqual(result.role, "scout")
        self.assertIn(result.role, ("tanker", "garrison"))
        self.assertTrue(contract_allows_task(contract, result))
        self.assertEqual(book.written[1][0], result.role)

    def test_dry_terraformer_fuel_wait_keeps_contract_support_role(self):
        """A dry terraformer waits/loads fuel as support, not refuel/scout."""
        planet = make_planet(Id=5, Nmined=0)
        planet.position = (100, 100)
        ship = make_ship(1, hull=3, eleN=0, xShip=100, yShip=100)
        world = make_world([planet], [ship], target_positions={5: (100, 100)})
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT - 1}, written={1: ("scout", 1)})
        contract = ShipContract(
            ship_id=1,
            role=ROLE_TERRAFORMER,
            phase="support",
            owner="terraform",
            created_turn=0,
            allowed_task_roles=("support",),
            allowed_missions=(1, 11),
        )
        result = escalate_fuel_waits(
            world, [self._waiting_task()], book, contracts={1: contract}
        )[0]
        self.assertEqual(result.role, "support")
        self.assertTrue(contract_allows_task(contract, result))

    def test_resolve_stall_terraformer_loads_fuel_as_support(self):
        """_resolve_stall emits a contract-legal fuel load for a terraformer."""
        planet = make_planet(Id=5, Nmined=5000)
        planet.position = (100, 100)
        ship = make_ship(1, hull=3, eleN=0, xShip=100, yShip=100)
        world = make_world([planet], [ship], target_positions={5: (100, 100)})
        contract = ShipContract(
            ship_id=1,
            role=ROLE_TERRAFORMER,
            phase="support",
            owner="terraform",
            created_turn=0,
            allowed_task_roles=("support",),
            allowed_missions=(1, 11),
        )
        task = self._waiting_task()
        resolved = _resolve_stall(world, task, contract=contract)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.role, "support")
        self.assertEqual(resolved.mission, MISSION_GATHER_FUEL)
        self.assertGreater(resolved.load.get(11, 0), 0)
        self.assertIn(25, resolved.planet_load)
        self.assertTrue(contract_allows_task(contract, resolved, world=world))

    def test_wait_counter_escalates_after_limit(self):
        planet = make_planet(Id=5, Nmined=0)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        book = FuelWaitBook()
        task = self._waiting_task()
        for turn in range(1, FUEL_WAIT_LIMIT):
            result = escalate_fuel_waits(world, [task], book)
            self.assertEqual(result[0].mission, MISSION_GATHER_FUEL)
            self.assertEqual(book.waits[1], turn)
        result = escalate_fuel_waits(world, [task], book)
        self.assertEqual(result[0].mission, MISSION_EXPLORE)
        self.assertIn("write the wait off", result[0].reason)
        # A non-waiting task clears the counter for the next episode.  The
        # ship is still dry here, so it is still waiting (that is the point
        # of the dry-hold counter); with fuel on board the hold ends.
        world.ships[1].ship.eleN = 100
        escalate_fuel_waits(world, [result[0]], book)
        self.assertNotIn(1, book.waits)

    def test_wait_escalation_tries_another_source(self):
        dry = make_planet(Id=5, Nmined=0)
        fuel = make_planet(Id=6, Nmined=5000)
        # A fast engine keeps the 200 ly leg payable at the turn-minimal
        # warp (fuel policy: no turn-increasing slowdown).
        ship = make_ship(1, hull=15, eng=9, eleN=200, xShip=100, yShip=100)
        world = make_world(
            [dry, fuel],
            [ship],
            target_positions={5: (100, 100), 6: (300, 100)},
        )
        book = FuelWaitBook(
            waits={1: FUEL_WAIT_LIMIT - 1}, sources={1: 5}
        )
        result = escalate_fuel_waits(world, [self._waiting_task()], book)[0]
        self.assertEqual(result.mission, MISSION_GATHER_FUEL)
        self.assertEqual(result.waypoint, (300, 100))
        self.assertGreater(result.speed, 0)
        self.assertIn("another source", result.reason)

    def test_dry_wait_names_the_unreachable_source(self):
        # A dry ship cannot fly to the source: the order changes to a
        # useful non-combat role instead of repeating mission 11, and the
        # reason still names the source and the distance.
        dry = make_planet(Id=5, Nmined=0)
        fuel = make_planet(Id=6, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [dry, fuel],
            [ship],
            target_positions={5: (100, 100), 6: (400, 100)},
        )
        book = FuelWaitBook(
            waits={1: FUEL_WAIT_LIMIT - 1}, sources={1: 5}
        )
        result = escalate_fuel_waits(world, [self._waiting_task()], book)[0]
        self.assertNotEqual(result.mission, MISSION_GATHER_FUEL)
        self.assertEqual(result.speed, 0)
        self.assertIsNone(result.waypoint)
        self.assertNotEqual(result.role, "refuel")
        self.assertIn("nearest source #6", result.reason)
        self.assertIn("write the wait off", result.reason)
        self.assertIn("role", result.reason)

    def test_dry_ship_at_a_low_reserve_world_stops_waiting(self):
        # The own world no longer keeps the 1000 kt reserve for a dry ship:
        # the wait is over, the ship may load the last neutronium.
        planet = make_planet(Id=5, Nmined=500)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        book = FuelWaitBook(
            waits={1: FUEL_WAIT_LIMIT - 1}, sources={1: 5}
        )
        result = escalate_fuel_waits(world, [self._waiting_task()], book)[0]
        self.assertEqual(result.mission, MISSION_GATHER_FUEL)
        self.assertNotIn(1, book.waits)

    def test_dry_ship_searches_a_low_reserve_source_regardless_of_eleN(self):
        # assign_tasks: the only source is below the 1000 kt expansion
        # reserve.  A dry ship must still find and name it -- the search
        # does not depend on eleN, only the movement does.
        planet = make_planet(Id=5, Nmined=500)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (400, 100)}
        )
        campaign = Campaign(
            kind="explore", priority=20, position=(500, 100), role="scout"
        )
        task = assign_tasks(world, [campaign], [classify_ship(ship)])[0]
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn("nearest fuel source #5", task.reason)

    def test_fuel_wait_book_round_trips_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fuel-wait.json"
            book = FuelWaitBook(waits={3: 2}, sources={3: 7})
            book.save(path)
            loaded = FuelWaitBook.load(path)
            self.assertEqual(loaded.waits, {3: 2})
            self.assertEqual(loaded.sources, {3: 7})
            book.save(path)
            self.assertTrue(
                path.with_name(path.name + ".bak").exists()
            )

    def test_escalated_dry_wait_defends_without_mission_11(self):
        # A dry ship at an own planet that cannot refuel it (reserve) must
        # not stay on mission 11: after the limit it garrisons the planet.
        planet = make_planet(Id=5, Nmined=0)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        book = FuelWaitBook(
            waits={1: FUEL_WAIT_LIMIT - 1}, sources={1: 5}
        )
        result = escalate_fuel_waits(
            world, [self._waiting_task()], book
        )[0]
        self.assertEqual(result.mission, MISSION_EXPLORE)
        self.assertEqual(result.target_id, 5)
        self.assertEqual(result.speed, 0)
        self.assertIsNone(result.waypoint)
        self.assertIn("defending #5", result.reason)
        self.assertIn("write the wait off", result.reason)
        self.assertEqual(book.waits[1], FUEL_WAIT_LIMIT)

    def test_escalated_space_wait_conserves_with_a_real_counter(self):
        # A dry ship in deep space cannot be moved by any order; keep one
        # conservation order and do not fake the counter: it keeps counting.
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([], [ship])
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT - 1})
        result = escalate_fuel_waits(
            world, [self._waiting_task()], book
        )[0]
        self.assertEqual(result.mission, MISSION_EXPLORE)
        self.assertEqual(result.speed, 0)
        self.assertIsNone(result.waypoint)
        self.assertIn("conserving", result.reason)
        self.assertEqual(book.waits[1], FUEL_WAIT_LIMIT)
        again = escalate_fuel_waits(
            world, [self._waiting_task()], book
        )[0]
        self.assertEqual(again.mission, MISSION_EXPLORE)
        # The reason names the real wait, not a value capped at the limit.
        self.assertEqual(book.waits[1], FUEL_WAIT_LIMIT + 1)
        self.assertIn(f"waited {FUEL_WAIT_LIMIT + 1} turns", again.reason)

    def test_escalated_wait_is_never_reissued_as_mission_11(self):
        # A hold restored from an old state file must not bring the
        # terminal mission 11 back after the escalation broke it.
        ship = make_ship(1, hull=1, wbanks=1, eleN=300)
        world = make_world([], [ship], turn=4)
        task = ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_EXPLORE,
            waypoint=(100, 200),
            target_id=0,
            enemy=0,
            speed=3,
            reason="planner move",
        )
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="100,200",
                    prior="300,100",
                    hold_key="300,100",
                    hold_mission=MISSION_GATHER_FUEL,
                    hold_position=(300, 100),
                    hold_speed=3,
                    hold_until=9,
                    hold_role="refuel",
                    hold_since=1,
                )
            }
        )
        result = stabilize_waypoint_history(world, [task], book, turn=4)[0]
        self.assertNotEqual(result.mission, MISSION_GATHER_FUEL)
        self.assertEqual(result.waypoint, (300, 100))

    def test_dry_space_wait_is_not_parked_on_mission_11(self):
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([], [ship])
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            FuelWaitBook(waits={1: FUEL_WAIT_LIMIT}).save(
                fuel_state_path(world)
            )
            plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn(task.role, ("defender", "scout", "escort"))
        self.assertIn("write the wait off", task.reason)
        self.assertNotIn("tanker queue may deliver", task.reason)

    def test_dry_hold_counter_keeps_counting_after_the_first_rotation(self):
        # After the rotation the task is mission 1, not mission 11: the old
        # counter reset to "dry 0 turns" every turn.  It must keep growing.
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([], [ship])
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT - 1})
        hold = ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="idle: dry scout holds in space",
        )
        first = escalate_fuel_waits(world, [hold], book)[0]
        self.assertIn("conserving", first.reason)
        self.assertEqual(book.waits[1], FUEL_WAIT_LIMIT)
        second = escalate_fuel_waits(world, [first], book)[0]
        self.assertEqual(book.waits[1], FUEL_WAIT_LIMIT + 1)
        # The write-off is re-applied every turn: the counter keeps growing
        # and the chosen role stays stable instead of rotating each turn.
        self.assertNotEqual(second.reason, first.reason)
        self.assertIn(
            f"waited {FUEL_WAIT_LIMIT + 1} turns", second.reason
        )
        self.assertIn("escort", second.reason)

    def test_a_towed_dry_ship_is_not_counted_as_a_dead_end(self):
        towed = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        tug = make_ship(
            2, hull=17, eleN=100, xShip=100, yShip=100, tow=1
        )
        world = make_world([], [tug, towed])
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT})
        hold = ShipTask(
            ship_id=1,
            role="logistics",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="towed by tanker #2 to the centre",
        )
        result = escalate_fuel_waits(world, [hold], book)[0]
        self.assertNotIn(1, book.waits)
        self.assertEqual(result.reason, hold.reason)

    def test_fuel_state_path_is_per_race(self):
        world = make_world([], [], player=3)
        world.rst.path = Path("/tmp/game/player3.rst")
        self.assertEqual(
            fuel_state_path(world).name, ".mp_player-fuel-wait-3.json"
        )
        # A custom name without .json is still race-suffixed: all eleven
        # races share one directory in self-play.
        settings = MilitarySettings(fuel_state_name="fuel-wait")
        self.assertEqual(
            fuel_state_path(world, settings).name, "fuel-wait-3"
        )
        world.player = 4
        self.assertEqual(
            fuel_state_path(world).name, ".mp_player-fuel-wait-4.json"
        )
        self.assertEqual(
            waypoint_state_path(world).name, ".mp_player-waypoints-4.json"
        )


class FuelTankerTests(unittest.TestCase):
    """The tanker queue: deliver fuel instead of a terminal mission-11 wait."""

    def _world(
        self,
        *,
        receiver_at: tuple[int, int] = (130, 100),
        tanker_at: tuple[int, int] = (120, 100),
        tanker_fuel: int = 600,
    ):
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(
            1,
            hull=15,
            eleN=0,
            xShip=receiver_at[0],
            yShip=receiver_at[1],
        )
        tanker = make_ship(
            2,
            hull=17,
            eleN=tanker_fuel,
            xShip=tanker_at[0],
            yShip=tanker_at[1],
        )
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (140, 100)},
        )
        return world, receiver, tanker

    @staticmethod
    def _waiting() -> ShipTask:
        return ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="no fuel: waiting for a tanker",
        )

    def test_dry_ship_gets_a_tanker_instead_of_a_terminal_wait(self):
        world, _receiver, _tanker = self._world()
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker = next(task for task in tasks if task.ship_id == 2)
        receiver = next(task for task in tasks if task.ship_id == 1)
        self.assertGreater(tanker.speed, 0)
        self.assertEqual(tanker.waypoint, (130, 100))
        self.assertEqual(book.tankers, {2: 1})
        self.assertEqual(book.targets, {1: 2})
        self.assertEqual(book.tanker_home, {2: 5})
        self.assertIn("tanker #2", receiver.reason)
        self.assertEqual(receiver.mission, MISSION_GATHER_FUEL)
        self.assertEqual(receiver.speed, 0)

    def test_receiver_half_keeps_its_hull_role_not_a_rotation_label(self):
        """The fuel receiver is not a scout, whatever the rotation wrote.

        ``escalate_fuel_waits`` may rotate a long-dry hull into ``scout`` to
        escape a dead end.  The tanker half must relabel the receiver by its
        hull role so a freighter contract keeps the legitimate mission-11
        fuel operation.
        """
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=16, eleN=0, xShip=110, yShip=100)
        tanker = make_ship(2, hull=17, eleN=200, xShip=130, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (140, 100)},
        )
        book = FuelWaitBook()
        # The rotation book already wrote the foreign scout label.
        book.written[1] = ("scout", 1)
        waiting = replace(self._waiting(), role="scout")
        tasks = plan_fuel_tankers(world, [waiting], book, turn=5)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(receiver_task.role, "transport")
        self.assertNotEqual(receiver_task.role, "scout")
        contract = ShipContract(
            ship_id=1,
            role=ROLE_FREIGHTER,
            phase="logistics",
            owner="logistics",
            created_turn=0,
            allowed_task_roles=("freighter", "logistics", "transport"),
        )
        assignments = {
            1: RoleAssignment(
                ship_id=1, role="refuel", priority=1, reason="dry in space"
            )
        }
        self.assertTrue(
            contract_allows_task(contract, receiver_task, assignments)
        )

    def test_tanker_transfers_fuel_with_paired_absolute_values(self):
        world, receiver, tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(tanker_task.speed, 0)
        self.assertIsNotNone(tanker_task.fuel_give)
        amount = tanker.eleN - tanker_task.fuel_give
        self.assertGreater(amount, 0)
        self.assertEqual(receiver_task.fuel_target, receiver.eleN + amount)
        # The two absolute values are balanced: no fuel is created.
        self.assertEqual(
            tanker_task.fuel_give + receiver_task.fuel_target,
            tanker.eleN + receiver.eleN,
        )
        commands = task_commands(tasks)
        # A 0x09 unload-to-ship is refused between ships of one player.
        self.assertFalse(any(command.code == 0x09 for command in commands))
        fuel = {
            command.target_id: command.params[0]
            for command in commands
            if command.code == CMD_FUEL
        }
        self.assertEqual(fuel[2], tanker_task.fuel_give)
        self.assertEqual(fuel[1], receiver_task.fuel_target)

    def test_tanker_pair_carries_matching_identity_on_both_halves(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(tanker_task.owner, "tanker")
        self.assertEqual(receiver_task.owner, "tanker")
        self.assertTrue(tanker_task.pair_id)
        self.assertEqual(tanker_task.pair_id, receiver_task.pair_id)
        self.assertEqual(tanker_task.pair_id, "P1-2")
        self.assertEqual(tanker_task.pair_role, "giver")
        self.assertEqual(receiver_task.pair_role, "receiver")
        ledger = TaskLedger(mode="enforce", turn=5)
        tanker_facts = _ledger_facts(world, tanker_task, ledger)
        receiver_facts = _ledger_facts(world, receiver_task, ledger)
        self.assertEqual(tanker_facts.pair_id, receiver_facts.pair_id)
        self.assertTrue(tanker_facts.is_pair)
        self.assertTrue(receiver_facts.is_pair)
        self.assertEqual(tanker_facts.fuel_give, tanker_task.fuel_give)
        self.assertEqual(receiver_facts.fuel_target, receiver_task.fuel_target)

    def test_en_route_tanker_pair_keeps_its_id(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(120, 100)
        )
        book = FuelWaitBook()
        first = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        # A book reset must not rename the pair: the id is the composition.
        book.tanker_since[2] = 99
        second = plan_fuel_tankers(world, first, book, turn=6)
        ids = {
            task.ship_id: task.pair_id
            for task in second
            if task.ship_id in (1, 2)
        }
        self.assertTrue(ids[1])
        self.assertEqual(ids[1], ids[2])
        self.assertEqual(ids[1], "P1-2")

    def test_an_established_pair_is_held_across_turns(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(120, 100)
        )
        book = FuelWaitBook()
        ledger = TaskLedger(mode="enforce", turn=5)
        tasks = plan_fuel_tankers(
            world, [self._waiting()], book, turn=5, ledger=ledger
        )
        pair_id = next(
            task.pair_id for task in tasks if task.ship_id == 1
        )
        for turn in range(6, 11):
            world.turn = turn
            tasks = plan_fuel_tankers(
                world, tasks, book, turn=turn, ledger=ledger
            )
            receiver = next(
                (task for task in tasks if task.ship_id == 1), None
            )
            self.assertIsNotNone(receiver)
            self.assertEqual(receiver.pair_id, pair_id)
            self.assertEqual(book.targets.get(1), 2)

    def test_a_dropped_pair_clears_both_halves(self):
        world, receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        book = FuelWaitBook()
        ledger = TaskLedger(mode="enforce", turn=5)
        tasks = plan_fuel_tankers(
            world, [self._waiting()], book, turn=5, ledger=ledger
        )
        receiver.eleN = TANKER_MIN_FUEL  # no longer needs a delivery
        world.turn = 6
        tasks = plan_fuel_tankers(
            world, tasks, book, turn=6, ledger=ledger
        )
        self.assertNotIn(1, book.targets)
        halves = [
            task
            for task in tasks
            if task.ship_id in (1, 2)
            and (
                task.pair_id
                or task.fuel_give is not None
                or task.fuel_target is not None
            )
        ]
        self.assertEqual(halves, [])

    def test_paired_transfer_is_emitted_in_enforce(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        commands = task_commands(
            tasks, turn=5, race=1, ledger=TaskLedger(mode="enforce", turn=5)
        )
        self.assertEqual(
            len([command for command in commands if command.code == CMD_FUEL]),
            2,
        )

    def test_an_occupied_tanker_is_not_assigned_again(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        occupied = ShipTask(
            ship_id=2,
            role="logistics",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=9,
            enemy=0,
            speed=0,
            reason="other pair",
            pair_id="P-other",
            pair_role="giver",
        )
        result = plan_fuel_tankers(
            world,
            [self._waiting(), occupied],
            FuelWaitBook(),
            turn=5,
            ledger=TaskLedger(mode="enforce", turn=5),
        )
        tanker = next(task for task in result if task.ship_id == 2)
        receiver = next(task for task in result if task.ship_id == 1)
        self.assertEqual(tanker.pair_id, "P-other")
        self.assertIsNone(receiver.fuel_target)

    def test_an_occupied_receiver_is_not_assigned_again(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        waiting = replace(
            self._waiting(), pair_id="P-other", pair_role="receiver"
        )
        result = plan_fuel_tankers(
            world,
            [waiting],
            FuelWaitBook(),
            turn=5,
            ledger=TaskLedger(mode="enforce", turn=5),
        )
        receiver = next(task for task in result if task.ship_id == 1)
        self.assertEqual(receiver.pair_id, "P-other")
        self.assertIsNone(receiver.fuel_target)

    def test_no_transfer_when_ships_are_apart(self):
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(120, 100)
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        for task in tasks:
            self.assertIsNone(task.fuel_give)
            self.assertIsNone(task.fuel_target)
        commands = task_commands(tasks)
        self.assertFalse(
            any(command.code == CMD_FUEL for command in commands)
        )

    def test_no_transfer_without_spare_fuel(self):
        # The tanker also pays for the trip back to a fuel source, so a
        # nearly dry hull cannot deliver anything.
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100),
            tanker_at=(130, 100),
            tanker_fuel=TANKER_MIN_FUEL,
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        for task in tasks:
            self.assertIsNone(task.fuel_give)
            self.assertIsNone(task.fuel_target)

    def test_no_transfer_to_a_fuelled_receiver(self):
        world, receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        receiver.eleN = 200  # the tank has no room left worth a delivery
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        for task in tasks:
            self.assertIsNone(task.fuel_give)
            self.assertIsNone(task.fuel_target)

    def test_delivery_is_capped_by_the_receiver_tank(self):
        world, receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        receiver.hull = 8  # small tank: the delivery must fit exactly
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(
            receiver_task.fuel_target - receiver.eleN,
            HULLS[8].fuel,
        )
        self.assertEqual(
            tanker_task.fuel_give + receiver_task.fuel_target,
            HULLS[17].fuel,
        )

    def test_tanker_returns_to_its_source_after_a_delivery(self):
        world, receiver, _tanker = self._world(
            receiver_at=(130, 100), tanker_at=(130, 100)
        )
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        receiver.eleN = 200  # the host applied the transfer
        tasks = plan_fuel_tankers(world, tasks, book, turn=6)
        tanker = next(task for task in tasks if task.ship_id == 2)
        self.assertEqual(tanker.mission, MISSION_GATHER_FUEL)
        self.assertEqual(tanker.waypoint, (140, 100))
        self.assertGreater(tanker.speed, 0)
        self.assertIn("returns to fuel source #5", tanker.reason)

    def test_no_tanker_means_no_endless_wait(self):
        # No freighter and no usable source: the escalation parks the ship in
        # defence, and the tanker pass has nothing to add.
        planet = make_planet(Id=5, Nmined=0)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        book = FuelWaitBook(
            waits={1: FUEL_WAIT_LIMIT - 1}, sources={1: 5}
        )
        result = escalate_fuel_waits(
            world, [self._waiting()], book
        )[0]
        self.assertEqual(result.mission, MISSION_EXPLORE)
        self.assertNotEqual(result.mission, MISSION_GATHER_FUEL)
        self.assertIn("write the wait off", result.reason)
        tasks = plan_fuel_tankers(world, [result], book, turn=6)
        self.assertEqual(tasks[0].mission, MISSION_EXPLORE)
        self.assertEqual(tasks[0].speed, 0)

    def test_plan_military_runs_the_tanker_queue(self):
        world, _receiver, _tanker = self._world()
        plan = plan_military(world)
        tanker = next(task for task in plan.tasks if task.ship_id == 2)
        receiver = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(tanker.waypoint, (130, 100))
        self.assertGreater(tanker.speed, 0)
        self.assertIn("tanker #2", receiver.reason)

    def test_marginal_delivery_is_refused(self):
        # A tiny handout costs the tanker more than it gives: with barely
        # more than the minimum fuel the return leg eats the spare.
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100),
            tanker_at=(130, 100),
            tanker_fuel=15,
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        for task in tasks:
            self.assertIsNone(task.fuel_give)
            self.assertIsNone(task.fuel_target)

    def test_one_way_delivery_is_assigned_when_the_return_is_unaffordable(self):
        # 10 ly to the receiver, 160 ly back to the source: the tanker can
        # make the drop but not the round trip.  The receiver cannot refuel
        # otherwise, so the one-way run must be assigned instead of refused.
        world, _receiver, _tanker = self._world(
            receiver_at=(300, 100), tanker_at=(290, 100)
        )
        world.ships[2].ship.eleN = 40
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertGreater(tanker_task.speed, 0)
        self.assertEqual(book.tankers, {2: 1})
        self.assertIn("tanker #2", receiver_task.reason)
        self.assertIn(" kt)", receiver_task.reason)

    def test_one_way_refusal_names_fuel_and_the_return(self):
        # Too far and too dry even for a one-way run: the refusal says what
        # was missing instead of a blanket "no tanker".
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=300, yShip=100)
        tanker = make_ship(2, hull=17, eleN=20, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (140, 100)},
        )
        why: list[str] = []
        plan = _tanker_delivery_plan(
            world, tanker, receiver, (300, 100), why=why
        )
        self.assertIsNone(plan)
        joined = " ".join(why)
        self.assertIn("not enough fuel", joined)
        self.assertIn("one-way needs", joined)
        self.assertIn("return needs", joined)

    def test_new_pair_eta_is_limited_but_a_patient_receiver_takes_it(self):
        # 40 ly: the only affordable one-way warp arrives in 5 turns, one
        # over the new-pair horizon.  A receiver that already waited past the
        # escalation limit still takes the long trip.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=140, yShip=100)
        tanker = make_ship(2, hull=17, eleN=40, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (180, 100)},
        )
        fresh = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        self.assertIn(
            f"ETA 5 turns (limit {TANKER_PAIR_ETA_LIMIT})",
            next(task for task in fresh if task.ship_id == 1).reason,
        )
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT})
        patient = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker_task = next(task for task in patient if task.ship_id == 2)
        receiver_task = next(task for task in patient if task.ship_id == 1)
        self.assertGreater(tanker_task.speed, 0)
        self.assertIn("reviewed in", receiver_task.reason)

    def test_distant_delivery_beyond_the_assignment_is_refused(self):
        # 200 ly at warp 4 is 13 turns: the assignment would expire before
        # the tanker arrives, so the fuel is not promised.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=300, yShip=100)
        tanker = make_ship(2, hull=17, eleN=600, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (300, 100)},
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        for task in tasks:
            self.assertIsNone(task.fuel_give)
            self.assertIsNone(task.fuel_target)

    def test_delivery_without_a_return_source_goes_one_way(self):
        # No fuel planet: the old code refused the pair.  The tanker can
        # still hand fuel over one-way, keeping TANKER_MIN_FUEL.
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        tanker = make_ship(2, hull=17, eleN=600, xShip=130, yShip=100)
        world = make_world([], [receiver, tanker])
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertIsNotNone(tanker_task.fuel_give)
        self.assertIsNotNone(receiver_task.fuel_target)
        self.assertGreaterEqual(
            tanker_task.fuel_give, TANKER_MIN_FUEL
        )

    def test_a_small_source_is_usable_for_a_tanker(self):
        planet = make_planet(Id=5, Nmined=500, Nground=0)
        world = make_world([planet], [])
        # Expansion keeps its 1000 kt reserve ...
        self.assertFalse(planet_can_refuel(world, planet))
        # ... a tanker run may take the last fuel.
        self.assertTrue(
            planet_can_refuel(world, planet, waive_reserve=True)
        )

    def test_a_low_source_still_tanks(self):
        planet = make_planet(Id=5, Nmined=500)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        tanker = make_ship(2, hull=17, eleN=600, xShip=130, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (140, 100)},
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        self.assertIsNotNone(receiver_task.fuel_target)
        self.assertIsNotNone(tanker_task.fuel_give)

    def test_travel_reason_names_the_real_return_source(self):
        world, _receiver, _tanker = self._world()
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        tanker = next(task for task in tasks if task.ship_id == 2)
        receiver = next(task for task in tasks if task.ship_id == 1)
        self.assertIn("refuel at #5", tanker.reason)
        self.assertNotIn("#?", tanker.reason)
        self.assertIn("tanker #2", receiver.reason)
        # The promised delivery is worth the trip, not a 1-2 kt handout.
        amount = int(receiver.reason.split(" kt)")[0].split(", ")[-1])
        self.assertGreaterEqual(amount, TANKER_MIN_DELIVERY)

    def test_tanker_goes_to_the_longest_waiting_dry_ship(self):
        planet = make_planet(Id=5, Nmined=5000)
        first = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        tanker = make_ship(2, hull=17, eleN=600, xShip=120, yShip=100)
        patient = make_ship(3, hull=15, eleN=0, xShip=140, yShip=100)
        world = make_world(
            [planet],
            [first, tanker, patient],
            target_positions={5: (150, 100)},
        )
        book = FuelWaitBook(waits={1: 2, 3: 9})
        tasks = [
            replace(self._waiting(), ship_id=1),
            replace(self._waiting(), ship_id=3),
        ]
        result = plan_fuel_tankers(world, tasks, book, turn=5)
        self.assertEqual(book.targets, {3: 2})
        receiver = next(task for task in result if task.ship_id == 3)
        self.assertIn("tanker #2", receiver.reason)

    def test_a_parked_garrison_freighter_can_become_a_tanker(self):
        world, _receiver, _tanker = self._world()
        garrison = ShipTask(
            ship_id=2,
            role="freighter",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=5,
            enemy=0,
            speed=0,
            reason="idle: garrison planet #5",
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting(), garrison], FuelWaitBook(), turn=5
        )
        tanker = next(task for task in tasks if task.ship_id == 2)
        self.assertGreater(tanker.speed, 0)

    def test_long_trip_is_allowed_for_a_long_waiting_receiver(self):
        # 223 ly at the affordable warp is more than the assignment age, but
        # the receiver already waited past the escalation limit: refusing
        # the pair means it never refuels.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=300, yShip=200)
        tanker = make_ship(2, hull=17, eleN=600, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (300, 100)},
        )
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT})
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        self.assertGreater(tanker_task.speed, 0)
        self.assertEqual(tanker_task.waypoint, (300, 200))
        self.assertEqual(book.tankers, {2: 1})

    def test_long_trip_pair_is_kept_on_the_next_turn(self):
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=300, yShip=200)
        tanker = make_ship(2, hull=17, eleN=600, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (300, 100)},
        )
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT})
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tasks = plan_fuel_tankers(world, tasks, book, turn=6)
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        self.assertEqual(tanker_task.waypoint, (300, 200))
        self.assertGreater(tanker_task.speed, 0)
        self.assertEqual(book.tankers, {2: 1})

    def test_refusal_reason_names_the_missing_tanker(self):
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        world = make_world(
            [planet], [receiver], target_positions={5: (140, 100)}
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        # Any hull with fuel may tank now, so the old "no cargo hull"
        # wording is gone: the reason names the missing fuel instead of a
        # blanket refusal.
        self.assertIn("no hull with fuel", tasks[0].reason)

    def test_a_warship_with_hold_and_fuel_can_tank(self):
        # Fuel sits mostly on warships: a battleship with a cargo bay is a
        # legal tanker, not only a freighter.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        warship = make_ship(
            2, hull=13, wbanks=8, tube=6, eleN=200, xShip=120, yShip=100
        )
        world = make_world(
            [planet],
            [receiver, warship],
            target_positions={5: (140, 100)},
        )
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        tanker = next(task for task in tasks if task.ship_id == 2)
        self.assertGreater(tanker.speed, 0)
        self.assertEqual(tanker.waypoint, (130, 100))
        self.assertEqual(book.tankers, {2: 1})

    def test_a_moving_warship_is_not_taken_from_its_mission(self):
        # Any hull may tank, but a warship under way keeps its order: only
        # a standing warship is spare.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        warship = make_ship(
            2, hull=13, wbanks=8, tube=6, eleN=200, xShip=120, yShip=100
        )
        world = make_world(
            [planet],
            [receiver, warship],
            target_positions={5: (140, 100)},
        )
        moving = ShipTask(
            ship_id=2,
            role="defender",
            mission=MISSION_EXPLORE,
            waypoint=(300, 300),
            target_id=0,
            enemy=0,
            speed=4,
            reason="defend the frontier",
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting(), moving], FuelWaitBook(), turn=5
        )
        tanker = next(task for task in tasks if task.ship_id == 2)
        self.assertEqual(tanker.waypoint, (300, 300))
        self.assertIsNone(tanker.fuel_give)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertIn("warship is under way", receiver_task.reason)

    def test_a_hull_without_cargo_space_can_still_tank(self):
        # 0x0B moves fuel between fuel tanks, not through a cargo bay.  An
        # Outrider (40 kt cargo, 260 kt tank) is a legal tanker, and the
        # reason no longer claims a missing hold.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        small_hold = make_ship(
            2, hull=1, wbanks=1, eleN=100, xShip=120, yShip=100
        )
        world = make_world(
            [planet],
            [receiver, small_hold],
            target_positions={5: (140, 100)},
        )
        book = FuelWaitBook()
        tasks = plan_fuel_tankers(
            world, [self._waiting()], book, turn=5
        )
        self.assertEqual(book.tankers, {2: 1})
        tanker_task = next(task for task in tasks if task.ship_id == 2)
        self.assertEqual(tanker_task.waypoint, (130, 100))
        self.assertNotIn("hold for fuel", tasks[0].reason)

    def test_refusal_reason_names_the_eta(self):
        # 200 ly is more than a dozen turns at the warp the tanker can
        # afford: the pair is refused with the ETA, not a generic message.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=300, yShip=100)
        tanker = make_ship(2, hull=17, eleN=600, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (300, 200)},
        )
        why: list[str] = []
        plan = _tanker_delivery_plan(
            world,
            tanker,
            receiver,
            (300, 100),
            max_turns=TANKER_PAIR_ETA_LIMIT,
            why=why,
        )
        self.assertIsNone(plan)
        self.assertIn("ETA", " ".join(why))

    def test_refusal_reason_names_the_spare_fuel_reserve(self):
        # At the receiver already, but 15 kt is eaten by the return leg and
        # the margin: the reason says the spare fuel is too small.
        world, receiver, tanker = self._world(
            receiver_at=(130, 100),
            tanker_at=(130, 100),
            tanker_fuel=15,
        )
        why: list[str] = []
        plan = _tanker_delivery_plan(
            world, tanker, receiver, (130, 100), why=why
        )
        self.assertIsNone(plan)
        self.assertIn("spare after the return trip", " ".join(why))

    def test_refusal_reason_names_one_way_and_return_need(self):
        # Not enough fuel even for the outbound leg: the reason shows the
        # one-way need, the return need and the reserve, not a blanket
        # "no tanker".
        world, _receiver, _tanker = self._world(
            receiver_at=(130, 100),
            tanker_at=(120, 100),
            tanker_fuel=TANKER_MIN_FUEL + 1,
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        self.assertIn("not enough fuel for the trip", tasks[0].reason)
        self.assertIn("one-way needs", tasks[0].reason)
        self.assertIn("return needs", tasks[0].reason)
        self.assertIn("reserve", tasks[0].reason)

    def test_refusal_does_not_contradict_a_sufficient_tank(self):
        # The tank covers the one-way leg: the reason names the margin and
        # the minimum delivery instead of pretending the leg is unpayable.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=300, yShip=100)
        tanker = make_ship(2, hull=17, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (300, 100)},
        )
        why: list[str] = []
        plan = _tanker_delivery_plan(
            world, tanker, receiver, (300, 100), why=why
        )
        self.assertIsNone(plan)
        joined = " ".join(why)
        self.assertIn("covers one-way needs", joined)
        self.assertIn(f"margin {TANKER_FUEL_MARGIN}", joined)
        self.assertIn(f"min delivery {TANKER_MIN_DELIVERY}", joined)

    def test_repeated_refusal_is_not_printed_twice(self):
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        first = make_ship(2, hull=17, eleN=15, xShip=120, yShip=100)
        second = make_ship(3, hull=17, eleN=15, xShip=120, yShip=100)
        world = make_world(
            [planet],
            [receiver, first, second],
            target_positions={5: (140, 100)},
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], FuelWaitBook(), turn=5
        )
        reason = next(task for task in tasks if task.ship_id == 1).reason
        self.assertIn("no tanker:", reason)
        self.assertNotIn("x2", reason)

    def test_tanker_assignment_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fuel-wait.json"
            book = FuelWaitBook(
                tankers={2: 1},
                targets={1: 2},
                tanker_home={2: 5},
                tanker_since={2: 4},
            )
            book.save(path)
            loaded = FuelWaitBook.load(path)
            self.assertEqual(loaded.tankers, {2: 1})
            self.assertEqual(loaded.targets, {1: 2})
            self.assertEqual(loaded.tanker_home, {2: 5})
            self.assertEqual(loaded.tanker_since, {2: 4})


# ---------------------------------------------------------------------------
# Fuel dead end: the wait must be counted across planner rewrites, a pair
# that never arrives must not erase it, and the rescue must reach the hull
# ---------------------------------------------------------------------------
class FuelDeadEndTests(unittest.TestCase):
    """The fuel-dead-end pattern: a dry ship held for dozens of turns."""

    @staticmethod
    def _waiting() -> ShipTask:
        return ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="no fuel: waiting for a tanker",
        )

    def _pair_world(self, receiver_fuel: int = 0):
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(
            1, hull=15, eleN=receiver_fuel, xShip=130, yShip=100
        )
        tanker = make_ship(2, hull=17, eleN=600, xShip=120, yShip=100)
        world = make_world(
            [planet],
            [receiver, tanker],
            target_positions={5: (140, 100)},
        )
        return world, receiver, tanker

    def test_tanker_assignment_does_not_reset_the_wait_counter(self):
        # The old code popped the counter when a pair was assigned, so a
        # pair that never delivered erased the proof of the dead end and
        # the escalation restarted from zero every turn.
        world, _receiver, _tanker = self._pair_world()
        book = FuelWaitBook(waits={1: 3}, sources={1: 5})
        tasks = plan_fuel_tankers(
            world, [self._waiting()], book, turn=5
        )
        self.assertEqual(book.tankers, {2: 1})
        self.assertEqual(book.waits.get(1), 3)
        # The receiver is not queueing at a planet while a tanker is en route.
        self.assertEqual(book.queue().get(5, 0), 0)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertIn("tanker #2", receiver_task.reason)

    def test_stalled_pair_is_cancelled_and_the_tanker_banned(self):
        # ETA ~1 repeated with no movement (the tanker is stuck under a live
        # tow field): after TANKER_STALL_LIMIT reviews the pair ends.
        world, _receiver, _tanker = self._pair_world()
        book = FuelWaitBook(
            waits={1: 4},
            tankers={2: 1},
            targets={1: 2},
            tanker_home={2: 5},
            tanker_since={2: 1},
            pair_distance={2: 10.0},
            pair_stall={2: TANKER_STALL_LIMIT - 1},
        )
        tasks = plan_fuel_tankers(
            world, [self._waiting()], book, turn=5
        )
        self.assertEqual(book.tankers, {})
        self.assertEqual(book.targets, {})
        self.assertGreater(book.tanker_ban.get(2, 0), 5)
        self.assertNotIn(2, book.pair_distance)
        self.assertNotIn(2, book.pair_stall)
        receiver_task = next(task for task in tasks if task.ship_id == 1)
        self.assertIn("tanker recently failed a delivery", receiver_task.reason)

    def test_tanker_pair_that_closes_the_distance_is_kept(self):
        world, _receiver, _tanker = self._pair_world()
        world.ships[2].ship.xShip = 100
        book = FuelWaitBook(
            waits={1: 4},
            tankers={2: 1},
            targets={1: 2},
            tanker_home={2: 5},
            tanker_since={2: 1},
            pair_distance={2: 60.0},
            pair_stall={2: TANKER_STALL_LIMIT - 1},
        )
        plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        self.assertEqual(book.tankers, {2: 1})
        self.assertEqual(book.pair_distance[2], 30.0)
        self.assertEqual(book.pair_stall[2], 0)

    def test_write_off_rotates_the_role_each_wait_block(self):
        # The wait no longer depends on the task mission: it is rewritten
        # every turn past the limit, with a role that rotates once per
        # FUEL_WAIT_LIMIT turns instead of never.
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([], [ship])
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT - 1})
        task = self._waiting()
        roles = []
        for _ in range(FUEL_WAIT_LIMIT + 1):
            task = escalate_fuel_waits(world, [task], book)[0]
            self.assertIn("write the wait off", task.reason)
            if task.role not in roles:
                roles.append(task.role)
        self.assertGreaterEqual(len(roles), 2)

    def test_dry_ship_in_space_gets_a_tow_goal(self):
        # The only rescue that can move a dry hull is a tow.  The write-off
        # gives it a goal (nearest source) so the tow planner can find it.
        dry = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        tug = make_ship(2, hull=17, eng=7, eleN=600, xShip=100, yShip=100)
        source = make_planet(Id=6, Nmined=5000)
        # 100 ly: the tow leg must be payable at the turn-minimal warp
        # (fuel policy: no turn-increasing slowdown).
        world = make_world(
            [source], [dry, tug], target_positions={6: (200, 100)}
        )
        book = FuelWaitBook(waits={1: FUEL_WAIT_LIMIT})
        written = escalate_fuel_waits(world, [self._waiting()], book)[0]
        self.assertEqual(written.target_id, 6)
        result = plan_tanker_tows(world, [written], book, turn=6)
        tug_task = next(task for task in result if task.ship_id == 2)
        self.assertEqual(tug_task.tow, 1)
        self.assertEqual(tug_task.waypoint, (200, 100))
        self.assertEqual(tug_task.mission, MISSION_TOW)

    def test_dedicated_fuel_carrier_can_tank(self):
        # The Neutronic Fuel Carrier has a 900 kt fuel tank and a 2 kt cargo
        # hold.  A cargo-based tanker test excluded exactly the hull built
        # for the job.
        planet = make_planet(Id=5, Nmined=5000)
        receiver = make_ship(1, hull=15, eleN=0, xShip=130, yShip=100)
        carrier = make_ship(2, hull=14, eleN=100, xShip=120, yShip=100)
        self.assertLess(HULLS[14].cargo, TANKER_MIN_TANK)
        self.assertGreaterEqual(HULLS[14].fuel, TANKER_MIN_TANK)
        world = make_world(
            [planet],
            [receiver, carrier],
            target_positions={5: (140, 100)},
        )
        book = FuelWaitBook()
        plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        self.assertEqual(book.tankers, {2: 1})

    def test_low_fuel_ship_is_rescued_by_a_tanker(self):
        # A hull with 2 kt cannot pay for any move (every leg wants a return
        # reserve), so it is as stranded as a dry one and must be rescued.
        world, _receiver, _tanker = self._pair_world(receiver_fuel=2)
        book = FuelWaitBook()
        plan_fuel_tankers(world, [self._waiting()], book, turn=5)
        self.assertEqual(book.tankers, {2: 1})


# ---------------------------------------------------------------------------
# Lizards: Hissssss (E3)
# ---------------------------------------------------------------------------
class HisssTests(unittest.TestCase):
    def _lizard_world(self, *, hull: int = 21, fuel: int = 120) -> World:
        planet = make_planet(Id=82, owner=2)
        ship = make_ship(
            1, owner=2, hull=hull, wbanks=4, xShip=100, yShip=100, eleN=fuel
        )
        return make_world(
            [planet], [ship], player=2, target_positions={82: (100, 100)}
        )

    def test_lizard_warship_at_planet_gets_mission_9(self):
        world = self._lizard_world()
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_SPECIAL)

    def test_hisss_is_not_overwritten_by_explore(self):
        world = self._lizard_world()
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        hisss = hisss_tasks(world, roles, [])
        self.assertEqual({task.ship_id for task in hisss}, {1})
        self.assertTrue(all(task.mission == MISSION_SPECIAL for task in hisss))

    def test_intercept_keeps_precedence_over_hisss(self):
        planet = make_planet(Id=82, owner=2)
        ship = make_ship(
            1, owner=2, hull=23, wbanks=10, tube=5, eleN=490, xShip=100, yShip=100
        )
        world = make_world(
            [planet],
            [ship],
            targets=[make_target(100, owner=3, hull=1, x=110, y=100)],
            player=2,
            target_positions={82: (100, 100)},
        )
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_INTERCEPT)

    def test_non_lizard_warship_gets_no_hisss(self):
        planet = make_planet(Id=15, owner=1)
        ship = make_ship(1, owner=1, hull=13, wbanks=8, eleN=260)
        world = make_world(
            [planet], [ship], player=1, target_positions={15: (100, 100)}
        )
        self.assertFalse(
            any(task.mission == MISSION_SPECIAL for task in plan_military(world).tasks)
        )

    def test_empty_tank_never_gets_mission_9(self):
        world = self._lizard_world(fuel=0)
        plan = plan_military(world)
        self.assertFalse(
            any(task.mission == MISSION_SPECIAL for task in plan.tasks)
        )

    def test_dry_ship_at_fuelled_home_loads_fuel_before_hisss(self):
        # The home world has neutronium above the reserve, so the ship can
        # refuel there.
        world = self._lizard_world(fuel=0)
        world.planets[82].planet.Nmined = 1000
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIsNone(task.waypoint)
        self.assertEqual(task.speed, 0)

    def test_one_kt_is_enough_for_hisss(self):
        world = self._lizard_world(fuel=1)
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_SPECIAL)


class HisserRedistributionTests(unittest.TestCase):
    """Expert rule E9: extra hissers move to planets that still need them."""

    def _world(
        self,
        *,
        source_happy=100,
        target_happy=50,
        with_target=True,
        hissers=1,
    ):
        source = make_planet(
            Id=1, owner=2, colonists=1_000_000, Chappy=source_happy, temp=50
        )
        planets = [source]
        positions = {1: (100, 100)}
        if with_target:
            target = make_planet(
                Id=2, owner=2, colonists=1_000_000, Chappy=target_happy, temp=50
            )
            planets.append(target)
            positions[2] = (300, 100)
        ships = [
            make_ship(
                ship_id,
                owner=2,
                hull=21,
                wbanks=4,
                # Fast engine: the 200 ly relocation must be payable at the
                # turn-minimal warp (fuel policy: no slowdown to save fuel).
                eng=9,
                xShip=100,
                yShip=100,
                eleN=400,
                mission=MISSION_SPECIAL,
            )
            for ship_id in range(1, hissers + 1)
        ]
        return make_world(
            planets, ships, player=2, target_positions=positions
        )

    def test_surplus_hisser_gets_a_new_target(self):
        world = self._world()
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_SPECIAL)
        self.assertEqual(task.waypoint, (300, 100))
        self.assertEqual(task.target_id, 2)
        self.assertGreater(task.speed, 0)
        self.assertNotEqual(task.speed, 1)

    def test_hissers_are_not_taken_from_a_needed_planet(self):
        world = self._world(source_happy=90)
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_SPECIAL)
        self.assertIsNone(task.waypoint)

    def test_surplus_hisser_stays_without_a_target(self):
        world = self._world(with_target=False)
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        task = next(task for task in tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_SPECIAL)
        self.assertIsNone(task.waypoint)

    def test_limit_decides_whether_a_hisser_is_surplus(self):
        # Two hissers on a 90-happiness world: with the 5000 cap the second
        # one adds no income and moves; without a cap it is still useful.
        world = self._world(source_happy=90, hissers=2)
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        capped = hisss_tasks(world, roles, [], limit=5000)
        uncapped = hisss_tasks(world, roles, [], limit=10_000_000)
        self.assertTrue(any(task.waypoint for task in capped))
        self.assertFalse(any(task.waypoint for task in uncapped))

    def test_surplus_hissers_spread_over_targets(self):
        source = make_planet(
            Id=1, owner=2, colonists=1_000_000, Chappy=100, temp=50
        )
        first = make_planet(
            Id=2, owner=2, colonists=1_000_000, Chappy=50, temp=50
        )
        second = make_planet(
            Id=3, owner=2, colonists=1_000_000, Chappy=50, temp=50
        )
        ships = [
            make_ship(
                1, owner=2, hull=21, wbanks=4, eng=9,
                xShip=100, yShip=100, eleN=400, mission=MISSION_SPECIAL,
            ),
            make_ship(
                2, owner=2, hull=21, wbanks=4, eng=9,
                xShip=100, yShip=100, eleN=400, mission=MISSION_SPECIAL,
            ),
        ]
        world = make_world(
            [source, first, second],
            ships,
            player=2,
            target_positions={1: (100, 100), 2: (300, 100), 3: (100, 300)},
        )
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        targets = {
            task.target_id for task in tasks if task.target_id
        }
        self.assertEqual(targets, {2, 3})


class HisserSaturationTests(unittest.TestCase):
    """Hiss is limited by real income and by the hull's other job."""

    def test_support_hull_never_hisses(self):
        planet = make_planet(
            Id=82, owner=2, colonists=1_000_000, Chappy=50, temp=50
        )
        ship = make_ship(
            1, owner=2, hull=105, eleN=300, xShip=100, yShip=100
        )
        world = make_world(
            [planet],
            [ship],
            player=2,
            target_positions={82: (100, 100)},
        )
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        self.assertEqual(hisss_tasks(world, roles, []), [])

    def test_new_hisser_is_refused_on_a_saturated_planet(self):
        planet = make_planet(
            Id=1, owner=2, colonists=1_000_000, Chappy=100, temp=50
        )
        already = make_ship(
            1,
            owner=2,
            hull=21,
            wbanks=4,
            eleN=400,
            xShip=100,
            yShip=100,
            mission=MISSION_SPECIAL,
        )
        fresh = make_ship(
            2,
            owner=2,
            hull=21,
            wbanks=4,
            eleN=400,
            xShip=100,
            yShip=100,
        )
        world = make_world(
            [planet],
            [already, fresh],
            player=2,
            target_positions={1: (100, 100)},
        )
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        ids = {task.ship_id for task in tasks}
        self.assertIn(1, ids)  # the ship already hissing keeps its mission
        self.assertNotIn(2, ids)  # no income left for another one

    def test_relocation_is_capped_per_target(self):
        source = make_planet(
            Id=1, owner=2, colonists=1_000_000, Chappy=100, temp=50
        )
        target = make_planet(
            Id=2, owner=2, colonists=100_000, Chappy=50, temp=50
        )
        ships = [
            make_ship(
                ship_id,
                owner=2,
                hull=21,
                wbanks=4,
                eng=9,
                xShip=100,
                yShip=100,
                eleN=400,
                mission=MISSION_SPECIAL,
            )
            for ship_id in range(1, 6)
        ]
        world = make_world(
            [source, target],
            ships,
            player=2,
            target_positions={1: (100, 100), 2: (300, 100)},
        )
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        moved = [task for task in tasks if task.waypoint is not None]
        self.assertEqual(len(moved), HISS_MAX_PER_TARGET)
        self.assertTrue(
            all(task.target_id == 2 for task in moved)
        )



class IdleTests(unittest.TestCase):
    def test_ship_in_space_with_fuel_gets_a_moving_task(self):
        home = make_planet(Id=5, owner=1)
        # Fast engine: the 100 ly leg must be payable at the turn-minimal
        # warp (fuel policy: no slowdown to save fuel).
        ship = make_ship(
            1, hull=13, wbanks=8, eng=9, eleN=300, xShip=100, yShip=100
        )
        world = make_world(
            [home], [ship], target_positions={5: (200, 100)}
        )
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertNotEqual(task.mission, 0)
        self.assertIsNotNone(task.waypoint)
        self.assertGreaterEqual(task.speed, MIN_MOVING_WARP)

    def test_freighter_in_space_is_not_left_idle(self):
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=17, eleN=300, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (1000, 1000)}
        )
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        self.assertNotEqual(tasks[0].mission, 0)

    def test_towed_and_towing_ships_are_left_alone(self):
        tug = make_ship(1, hull=13, wbanks=8, eleN=300, mission=7, tow=2)
        towed = make_ship(2, hull=17, eleN=300)
        world = make_world([], [tug, towed])
        self.assertEqual(idle_tasks(world), [])

    def test_loading_ship_is_left_alone(self):
        planet = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=17, eleN=100, eleT=10, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        economy = EconomyPlan(
            ships=[
                ShipPlan(
                    ship_id=1,
                    unload_planet=5,
                    unload={"T": 10},
                )
            ]
        )
        self.assertEqual(idle_tasks(world, economy), [])

    def test_empty_freighter_does_not_scout_unknown_planets(self):
        """Exploration is a scout job: an empty transport holds instead.

        The idle pass used to send any hull to the nearest unknown planet;
        for a freighter that is exactly the banned empty-scout cycle
        (C_NO_EMPTY_FREIGHTER_SCOUT).
        """
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=16, eleN=260, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        world.map.planet_positions = {10: (180, 100)}
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        self.assertIsNone(tasks[0].waypoint)
        self.assertEqual(tasks[0].speed, 0)
        self.assertNotIn("scout planet", tasks[0].reason)
        self.assertNotIn("idle: patrol", tasks[0].reason)

    def test_scout_at_home_explores_instead_of_defending_in_place(self):
        # FIX-101: a fueled scout sitting on its own planet must get the
        # unknown-planet move, not "defend" the planet under it (distance
        # 0 -> warp 0 forever).
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=1, wbanks=1, eleN=260, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        world.map.planet_positions = {10: (180, 100)}
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].waypoint, (180, 100))
        self.assertGreaterEqual(tasks[0].speed, MIN_MOVING_WARP)
        self.assertIn("scout planet #10", tasks[0].reason)

    def test_fueled_ship_moves_toward_patrol_when_centre_unreachable(self):
        # FIX-101: an unreachable patrol point must become a reachable
        # step toward it, not a stationary hold with fuel in the tank.
        # With no own world known there is no return reserve to keep.
        ship = make_ship(
            1, hull=1, wbanks=1, eng=9, eleN=300, xShip=100, yShip=100
        )
        world = make_world([], [ship])
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        self.assertIsNotNone(tasks[0].waypoint)
        self.assertGreaterEqual(tasks[0].speed, MIN_MOVING_WARP)
        self.assertIn("patrol toward", tasks[0].reason)

    def test_patrol_does_not_burn_the_last_tank(self):
        # FIX-07: with barely enough fuel for one hop and no way back the
        # patrol must hold instead of stranding the ship.
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=1, wbanks=1, eleN=200, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (1000, 1000)}
        )
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        self.assertIsNone(tasks[0].waypoint)
        self.assertEqual(tasks[0].speed, 0)

    def test_stationary_intercept_is_replaced_by_a_move(self):
        # FIX-101: mission 8 at warp 0 never reaches the target; the idle
        # pass must not treat it as a deliberate stay.
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=1, wbanks=1, eleN=260, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        world.map.planet_positions = {10: (180, 100)}
        stale = ShipTask(
            ship_id=1,
            role="scout",
            mission=MISSION_INTERCEPT,
            waypoint=None,
            target_id=99,
            enemy=2,
            speed=0,
            reason="intercept Lizard ship #99",
        )
        tasks = idle_tasks(world, tasks=[stale])
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].waypoint, (180, 100))
        self.assertGreaterEqual(tasks[0].speed, MIN_MOVING_WARP)

    def test_garrison_reason_is_concrete_when_nowhere_to_go(self):
        # FIX-101: when a ship truly cannot move, the stay reason names
        # the planet and the fuel constraint instead of a generic hold.
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=13, wbanks=8, eleN=50, xShip=0, yShip=0)
        world = make_world([home], [ship], target_positions={5: (0, 0)})
        world.map.max_x = 0
        world.map.max_y = 0
        tasks = idle_tasks(world)
        self.assertEqual(len(tasks), 1)
        self.assertIsNone(tasks[0].waypoint)
        self.assertNotEqual(tasks[0].mission, 0)
        self.assertIn("garrison planet #5", tasks[0].reason)
        self.assertIn("fuel 50", tasks[0].reason)

    def test_idle_tasks_never_use_warp_one(self):
        home = make_planet(Id=5, owner=1)
        ships = [
            make_ship(1, hull=13, wbanks=8, eleN=300, xShip=100, yShip=100),
            make_ship(2, hull=17, eleN=300, xShip=200, yShip=100),
        ]
        world = make_world(
            [home], ships, target_positions={5: (1000, 1000)}
        )
        for task in idle_tasks(world):
            self.assertNotEqual(task.speed, 1)


class ParkingRotationTests(unittest.TestCase):
    """A fallback task has a timeout: the ship rotates instead of parking."""

    @staticmethod
    def _parked(**kwargs) -> ShipTask:
        return ShipTask(
            ship_id=1,
            role=kwargs.pop("role", "scout"),
            mission=kwargs.pop("mission", MISSION_EXPLORE),
            waypoint=None,
            target_id=kwargs.pop("target_id", 0),
            enemy=0,
            speed=0,
            reason=kwargs.pop("reason", "idle: garrison planet #5"),
            **kwargs,
        )

    def test_parked_garrison_rotates_to_a_scout_target(self):
        home = make_planet(Id=5, owner=1)
        # Fast engine: the 200 ly rotation must be payable at the
        # turn-minimal warp (fuel policy: no slowdown to save fuel).
        ship = make_ship(
            1, hull=1, wbanks=1, eng=9, eleN=300, xShip=100, yShip=100
        )
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        world.map.planet_positions = {5: (100, 100), 10: (300, 100)}
        book = ParkingBook()
        task = self._parked()
        for turn in range(1, PARKED_TURN_LIMIT):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
            self.assertIsNone(task.waypoint)
            self.assertEqual(book.entries[1].turns, turn)
        world.turn = PARKED_TURN_LIMIT
        task = rotate_parked_tasks(
            world, [task], book, turn=PARKED_TURN_LIMIT
        )[0]
        self.assertEqual(task.waypoint, (300, 100))
        self.assertGreaterEqual(task.speed, MIN_MOVING_WARP)
        self.assertIn("rotate to scout planet #10", task.reason)
        self.assertEqual(book.entries[1].turns, 0)
        self.assertEqual(book.entries[1].rotations, 1)

    def test_support_reserve_rotates_to_another_own_world(self):
        home = make_planet(Id=5, owner=1)
        other = make_planet(Id=6, owner=1)
        ship = make_ship(1, hull=17, eleN=300, xShip=100, yShip=100)
        world = make_world(
            [home, other],
            [ship],
            target_positions={5: (100, 100), 6: (160, 100)},
        )
        book = ParkingBook()
        task = self._parked(
            role="freighter",
            reason="idle: support: terraformer reserved for a hull job",
        )
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertEqual(task.waypoint, (160, 100))
        self.assertIn("rotate to defend planet #6", task.reason)

    def test_unreachable_rotation_conserves_with_a_real_reason(self):
        ship = make_ship(1, hull=17, eleN=50, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        book = ParkingBook()
        task = self._parked(
            role="freighter", reason="idle: support: refinery reserved"
        )
        original = task.reason
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertEqual(task.speed, 0)
        self.assertIsNone(task.waypoint)
        self.assertNotEqual(task.reason, original)
        self.assertIn("no reachable", task.reason)
        self.assertIn("conserving in place", task.reason)
        self.assertIn("fuel 50", task.reason)
        # Even a no-move rotation changed the role, so it is counted: the
        # next timeout must not choose the same role again.
        self.assertGreaterEqual(book.entries[1].rotations, 1)

    def test_rotation_marks_rotated_only_when_it_moves(self):
        ship = make_ship(1, hull=17, eleN=100, xShip=100, yShip=100)
        world = make_world([], [ship])
        world.map.planet_positions = {10: (110, 100)}
        world.turn = 5
        task = self._parked()
        book = ParkingBook(
            entries={
                1: ParkingRecord(
                    key="1:0:scout", turns=PARKED_TURN_LIMIT, since=1
                )
            }
        )
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T5-1-0001", owner="parking"
        )
        events: dict[int, str] = {}
        rotated = rotate_parked_tasks(
            world,
            [task],
            book,
            turn=5,
            ledger=ledger,
            intent_events=events,
        )[0]
        self.assertEqual(rotated.waypoint, (110, 100))
        self.assertGreater(rotated.speed, 0)
        self.assertEqual(events.get(1), "rotated")

    def test_rotation_without_an_exit_is_marked_no_exit(self):
        ship = make_ship(1, hull=17, eleN=50, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        world.turn = 5
        task = self._parked(
            role="freighter", reason="idle: support: refinery reserved"
        )
        book = ParkingBook(
            entries={
                1: ParkingRecord(
                    key="1:0:freighter", turns=PARKED_TURN_LIMIT, since=1
                )
            }
        )
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T5-1-0001", owner="parking"
        )
        events: dict[int, str] = {}
        rotate_parked_tasks(
            world,
            [task],
            book,
            turn=5,
            ledger=ledger,
            intent_events=events,
        )
        self.assertEqual(events.get(1), "")
        self.assertEqual(ledger.ships[1].event, "rotation_no_exit")
        # A log event, not a deadline: T1 keeps it out of the expiry cycle.
        self.assertEqual(ledger.ships[1].deadline_turn, 0)

    def test_rotation_no_exit_is_not_rearmed_every_turn(self):
        ship = make_ship(1, hull=17, eleN=50, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        book = ParkingBook(
            entries={
                1: ParkingRecord(
                    key="1:0:freighter", turns=PARKED_TURN_LIMIT, since=1
                )
            }
        )
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T5-1-0001", owner="parking"
        )
        for turn in range(5, 10):
            world.turn = turn
            events: dict[int, str] = {}
            # The idle pass re-creates the same fallback every turn.
            rotate_parked_tasks(
                world,
                [
                    self._parked(
                        role="freighter",
                        reason="idle: support: refinery reserved",
                    )
                ],
                book,
                turn=turn,
                ledger=ledger,
                intent_events=events,
            )
            self.assertFalse(events.get(1))
        entries = [
            entry
            for entry in ledger.ships[1].history
            if entry.get("event") == "rotation_no_exit"
        ]
        self.assertEqual(len(entries), 1)
        self.assertGreaterEqual(
            book.entries[1].no_exit_attempts, ROTATION_ATTEMPT_LIMIT
        )

    def test_rotation_budget_is_per_segment(self):
        intent = ShipIntent(ship_id=1, task_id="T1-1-0001", created_turn=2)
        self.assertFalse(_rotation_budget_spent(intent))
        for turn in range(3, 3 + ROTATION_ATTEMPT_LIMIT):
            intent.history.append(
                {"turn": turn, "event": "rotation_no_exit"}
            )
        self.assertTrue(_rotation_budget_spent(intent))
        # A new segment starts a fresh budget.
        intent.created_turn = 9
        self.assertFalse(_rotation_budget_spent(intent))

    def test_a_moving_task_resets_the_parking_run(self):
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=1, wbanks=1, eleN=300, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        book = ParkingBook(
            entries={1: ParkingRecord(key="0:0:scout", turns=5, since=1)}
        )
        moving = self._parked()
        moving = replace(
            moving, mission=MISSION_EXPLORE, waypoint=(300, 100), speed=4
        )
        rotate_parked_tasks(world, [moving], book, turn=6)
        self.assertEqual(book.entries[1].turns, 0)
        self.assertEqual(book.entries[1].key, "")

    def test_dry_ship_rotation_changes_the_task_not_just_the_counter(self):
        home = make_planet(Id=5, owner=1)
        source = make_planet(Id=6, owner=1, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [home, source],
            [ship],
            target_positions={5: (100, 100), 6: (400, 400)},
        )
        book = ParkingBook()
        task = self._parked(target_id=5, reason="idle: garrison planet #5")
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        # The rotation ends in a useful non-combat post, not in another
        # refuel hold: the refuel role was the dead end of run-0006.
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn(task.role, ("defender", "scout", "escort"))
        self.assertIn("nearest source #6", task.reason)
        self.assertIn("no reachable fuel move", task.reason)
        # The rotation really happened (role changed), so it counts even
        # though a dry ship cannot fly: otherwise the next rotation picks
        # the same role again (rotation-no-exit).
        self.assertGreaterEqual(book.entries[1].rotations, 1)

    def test_dry_garrison_timeout_loads_at_its_own_world(self):
        home = make_planet(Id=5, owner=1, Nmined=500)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        book = ParkingBook()
        task = self._parked(target_id=5, reason="idle: garrison planet #5")
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn("loading the last fuel at #5", task.reason)
        # The hold is a real paired load, not another empty mission 11.
        self.assertIn(SHIP_CARGO_FUEL, task.load)
        self.assertIn(PLANET_CARGO_N, task.planet_load)
        self.assertEqual(task.load_planet, 5)

    def test_dry_space_rotation_picks_a_useful_role_not_refuel(self):
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([], [ship])
        book = ParkingBook()
        task = self._parked(role="scout", reason="idle: reserve in place")
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertNotEqual(task.role, "refuel")
        self.assertIn(task.role, ("defender", "scout", "escort"))
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn("no fuel source known", task.reason)

    def test_fuel_gather_hold_rotates_off_an_exhausted_source(self):
        # A mission-11 hold without a load is a fallback task: the source
        # gave nothing, so after the timeout the ship gets a real job
        # instead of repeating "refuel at #5" for the rest of the match.
        home = make_planet(Id=5, owner=1, Nmined=0)
        other = make_planet(Id=6, owner=1, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=100, xShip=100, yShip=100)
        world = make_world(
            [home, other],
            [ship],
            target_positions={5: (100, 100), 6: (400, 400)},
        )
        book = ParkingBook()
        task = self._parked(
            role="refuel",
            mission=MISSION_GATHER_FUEL,
            reason="idle: refuel at 5",
        )
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertNotEqual(task.role, "refuel")
        self.assertNotEqual(task.reason, "idle: refuel at 5")
        self.assertIn("parked 10 turns", task.reason)
        self.assertIn("nearest source #6", task.reason)
        self.assertEqual(book.entries[1].rotations, 1)

    def test_sensor_sweep_times_out_after_five_turns(self):
        home = make_planet(Id=5, owner=1)
        ship = make_ship(
            1, hull=1, wbanks=1, eleN=300, xShip=100, yShip=100
        )
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        book = ParkingBook()
        task = self._parked(
            role="scout",
            mission=MISSION_SENSOR_SWEEP,
            reason="idle: sensor sweep in place",
        )
        for turn in range(1, SENSOR_SWEEP_TURN_LIMIT):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
            self.assertEqual(task.mission, MISSION_SENSOR_SWEEP)
        world.turn = SENSOR_SWEEP_TURN_LIMIT
        task = rotate_parked_tasks(
            world, [task], book, turn=SENSOR_SWEEP_TURN_LIMIT
        )[0]
        # The timeout never rotates the sweep back into the same sweep.
        self.assertNotEqual(task.mission, MISSION_SENSOR_SWEEP)

    def test_reissued_sweep_is_rotated_again_not_reparked(self):
        # The idle pass re-creates the sweep every turn; after the timeout the
        # same task must not start a fresh 5-turn park.  The parking book
        # remembers it was rotated away from and rotates again at once.
        ship = make_ship(1, hull=17, eleN=2, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        world.map.planet_positions = {10: (100, 100)}
        book = ParkingBook()
        task = self._parked(
            role="colonizer",
            mission=MISSION_SENSOR_SWEEP,
            reason="idle: sensor sweep in place",
        )
        for turn in range(1, SENSOR_SWEEP_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertNotEqual(task.mission, MISSION_SENSOR_SWEEP)
        self.assertIn("5:0:colonizer", book.entries[1].avoid)
        rotations = book.entries[1].rotations
        reparked = self._parked(
            role="colonizer",
            mission=MISSION_SENSOR_SWEEP,
            reason="idle: sensor sweep in place",
        )
        world.turn = SENSOR_SWEEP_TURN_LIMIT + 1
        task = rotate_parked_tasks(
            world, [reparked], book, turn=world.turn
        )[0]
        self.assertNotEqual(task.mission, MISSION_SENSOR_SWEEP)
        self.assertGreater(book.entries[1].rotations, rotations)

    def test_sensor_sweep_cooldown_blocks_the_same_point(self):
        ship = make_ship(1, hull=17, eleN=2, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        world.map.planet_positions = {10: (100, 100)}
        first = idle_tasks(world)[0]
        self.assertEqual(first.mission, MISSION_SENSOR_SWEEP)
        book = ParkingBook(
            entries={
                1: ParkingRecord(
                    sweep_point="0,0",
                    sweep_block_until=SENSOR_SWEEP_BLOCK_TURNS,
                )
            }
        )
        blocked = idle_tasks(world, parking_book=book)[0]
        self.assertNotEqual(blocked.mission, MISSION_SENSOR_SWEEP)
        self.assertIn("cooldown", blocked.reason)

    def test_rotation_pins_the_new_role_in_the_history(self):
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        book = ParkingBook()
        role_book = RoleHistoryBook()
        task = self._parked(target_id=5, reason="idle: garrison planet #5")
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(
                world, [task], book, turn=turn, role_book=role_book
            )[0]
        record = role_book.entries[1]
        self.assertEqual(record.role, task.role)
        self.assertEqual(record.since, PARKED_TURN_LIMIT)

    def test_garrison_assignment_expires_into_a_useful_hold(self):
        home = make_planet(Id=5, owner=1)
        source = make_planet(Id=6, owner=1, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [home, source],
            [ship],
            target_positions={5: (100, 100), 6: (400, 400)},
        )
        assignment = RoleAssignment(
            ship_id=1,
            role="garrison",
            priority=1,
            reason="hold the home world",
            target_id=5,
        )
        book = ParkingBook()
        task = idle_tasks(world, assignments={1: assignment})[0]
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertIn("garrison planet #5", task.reason)
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        # After the timeout the ship leaves the garrison for a useful
        # non-combat role; the reason names the fuel source it cannot reach.
        self.assertNotEqual(task.role, "garrison")
        self.assertIn(task.role, ("defender", "scout", "escort"))
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn("nearest source #6", task.reason)

    def test_garrison_timeout_changes_the_role_not_only_the_counter(self):
        home = make_planet(Id=5, owner=1)
        source = make_planet(Id=6, owner=1, Nmined=5000)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [home, source],
            [ship],
            target_positions={5: (100, 100), 6: (400, 400)},
        )
        book = ParkingBook()
        task = self._parked(role="garrison", target_id=5)
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertNotEqual(task.role, "garrison")
        self.assertIn(task.role, ("defender", "scout", "escort"))
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIn("role garrison ->", task.reason)

    def test_dry_garrison_is_not_reissued_after_the_timeout(self):
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([home], [ship], target_positions={5: (100, 100)})
        assignment = RoleAssignment(
            ship_id=1,
            role="garrison",
            priority=1,
            reason="hold the home world",
            target_id=5,
        )
        book = ParkingBook()
        task = idle_tasks(world, assignments={1: assignment})[0]
        self.assertEqual(task.mission, MISSION_EXPLORE)
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        # The timeout leaves the garrison: the next idle pass keeps a useful
        # defender post instead of re-creating the same hold or a refuel wait.
        idle = idle_tasks(
            world, tasks=[task], assignments={1: assignment}
        )
        self.assertTrue(any(item.ship_id == 1 for item in idle))
        self.assertFalse(any(item.role == "garrison" for item in idle))
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertNotEqual(task.role, "garrison")

    def test_unreachable_rotation_changes_the_role(self):
        ship = make_ship(1, hull=17, eleN=50, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        book = ParkingBook()
        task = self._parked(
            role="freighter", reason="idle: support: refinery reserved"
        )
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        self.assertNotEqual(task.role, "freighter")
        self.assertIn("role freighter ->", task.reason)

    def test_rotation_pin_survives_the_next_idle_pass(self):
        # The idle pass rebuilds the fallback from the hull class; without
        # a pin the rotation is undone on the very next turn.
        ship = make_ship(1, hull=17, eleN=50, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        book = ParkingBook()
        task = self._parked(
            role="freighter", reason="idle: support: refinery reserved"
        )
        for turn in range(1, PARKED_TURN_LIMIT + 1):
            world.turn = turn
            task = rotate_parked_tasks(world, [task], book, turn=turn)[0]
        pin_role = book.entries[1].pin_role
        self.assertTrue(pin_role)
        self.assertNotEqual(pin_role, "freighter")
        world.turn = PARKED_TURN_LIMIT + 1
        idle = idle_tasks(world, parking_book=book)[0]
        self.assertEqual(idle.role, pin_role)
        self.assertIn("rotation hold", idle.reason)

    def test_rotated_point_is_not_swept_again(self):
        # The parking key is mission:target:role, so the same sweep comes
        # back under a new key.  The point itself is remembered.
        ship = make_ship(1, hull=17, eleN=2, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        world.map.planet_positions = {10: (100, 100)}
        book = ParkingBook(
            entries={1: ParkingRecord(avoid_points=["0,0"])}
        )
        task = idle_tasks(world, parking_book=book)[0]
        self.assertNotEqual(task.mission, MISSION_SENSOR_SWEEP)
        self.assertIn("cooldown", task.reason)

    def test_low_fuel_ship_flies_one_way_to_a_source(self):
        # A full trip needs a return reserve the tank cannot pay, so the old
        # code held in place until the ship was dry.  Reaching the source
        # one-way is progress: it refuels there.
        source = make_planet(Id=5, owner=1, Nmined=5000)
        ship = make_ship(1, hull=17, eng=2, eleN=20, xShip=0, yShip=0)
        world = make_world(
            [source], [ship], target_positions={5: (100, 0)}
        )
        task = idle_tasks(world)[0]
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertEqual(task.waypoint, (100, 0))
        self.assertGreaterEqual(task.speed, 2)
        self.assertIn("one-way", task.reason)

    def test_sensor_sweep_without_contacts_is_a_reserve(self):
        # A non-warship with nothing to sweep must not park on mission 5.
        ship = make_ship(1, hull=17, eleN=2, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        task = idle_tasks(world)[0]
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertIn("reserve in place", task.reason)
        self.assertNotIn("sensor sweep", task.reason)

    def test_sensor_sweep_is_kept_when_a_sector_is_near(self):
        # The same ship keeps the sweep when an unknown sector is in range
        # (it cannot reach it on 2 kt, but scanning it is still meaningful).
        ship = make_ship(1, hull=17, eleN=2, xShip=0, yShip=0)
        world = make_world([], [ship])
        world.map.max_x = 0
        world.map.max_y = 0
        world.map.planet_positions = {10: (100, 100)}
        task = idle_tasks(world)[0]
        self.assertEqual(task.mission, MISSION_SENSOR_SWEEP)
        self.assertIn("in range", task.reason)
        self.assertEqual(task.speed, 0)

    def test_parking_book_round_trips_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "parking.json"
            book = ParkingBook(
                entries={
                    3: ParkingRecord(
                        key="0:5:scout", turns=4, rotations=2, since=7
                    )
                }
            )
            book.save(path)
            loaded = ParkingBook.load(path)
            self.assertEqual(loaded.entries, book.entries)
            book.save(path)
            self.assertTrue(path.with_name(path.name + ".bak").exists())

    def test_parking_state_path_is_per_race(self):
        world = make_world([], [], player=3)
        world.rst.path = Path("/tmp/game/player3.rst")
        self.assertEqual(
            parking_state_path(world).name, ".mp_player-parking-3.json"
        )

    def test_plan_military_saves_the_parking_book(self):
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=13, wbanks=8, eleN=300, xShip=100, yShip=100)
        world = make_world(
            [home], [ship], target_positions={5: (100, 100)}
        )
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            plan_military(world)
            self.assertTrue(parking_state_path(world).exists())


class ScoutMemoryTests(unittest.TestCase):
    """FIX-10: a scout holds its target, remembers scans, breaks 2-cycles."""

    @staticmethod
    def _scout(**kwargs):
        kwargs.setdefault("hull", 1)
        kwargs.setdefault("wbanks", 1)
        # Fast engine: the 190-200 ly scout legs must be payable at the
        # turn-minimal warp (fuel policy: no slowdown to save fuel).
        kwargs.setdefault("eng", 9)
        kwargs.setdefault("eleN", 300)
        return make_ship(1, xShip=100, yShip=100, **kwargs)

    @staticmethod
    def _task(tasks):
        [task] = [task for task in tasks if task.ship_id == 1]
        return task

    def test_scout_holds_its_target_between_turns(self):
        world = make_world([], [self._scout()], turn=1)
        world.map.planet_positions = {10: (300, 100)}
        book = ScoutBook()
        first = self._task(idle_tasks(world, scout_book=book))
        self.assertEqual(first.waypoint, (300, 100))
        self.assertEqual(book.entries[1].target_id, 10)
        # A new unknown planet appears right next to the ship: without the
        # memory it wins as the nearest target and turns the scout around.
        world.turn = 2
        world.map.planet_positions[11] = (110, 100)
        second = self._task(idle_tasks(world, scout_book=book))
        self.assertEqual(second.waypoint, (300, 100))
        self.assertIn("held since turn 1", second.reason)
        self.assertIn("2 turns on target", second.reason)
        self.assertEqual(book.entries[1].target_id, 10)
        self.assertEqual(book.entries[1].turns, 2)

    def test_visited_planet_is_not_chosen_again(self):
        world = make_world([], [self._scout()], turn=3)
        world.map.planet_positions = {10: (110, 100), 11: (300, 100)}
        book = ScoutBook(visited={10})
        task = self._task(idle_tasks(world, scout_book=book))
        self.assertEqual(task.waypoint, (300, 100))
        self.assertEqual(book.entries[1].target_id, 11)

    def test_arrival_marks_the_planet_visited(self):
        world = make_world([], [self._scout()], turn=4)
        world.map.planet_positions = {10: (100, 100), 11: (300, 100)}
        book = ScoutBook(
            entries={1: ScoutRecord(target_id=10, since=3, turns=2)}
        )
        task = self._task(idle_tasks(world, scout_book=book))
        self.assertIn(10, book.visited)
        self.assertEqual(task.waypoint, (300, 100))
        self.assertEqual(book.entries[1].target_id, 11)
        self.assertIn("marked visited", task.reason)

    def test_two_position_cycle_forces_another_target(self):
        world = make_world([], [self._scout()], turn=5)
        world.map.planet_positions = {10: (300, 100), 11: (150, 100)}
        book = ScoutBook(
            entries={
                1: ScoutRecord(
                    target_id=10,
                    since=1,
                    turns=4,
                    position=(120, 100),
                    previous=(100, 100),
                )
            }
        )
        task = self._task(idle_tasks(world, scout_book=book))
        self.assertEqual(task.waypoint, (150, 100))
        self.assertEqual(book.entries[1].target_id, 11)
        self.assertIn("ping-pong", task.reason)

    def test_scout_book_round_trips_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scouts.json"
            book = ScoutBook(
                visited={10, 12},
                entries={
                    3: ScoutRecord(
                        target_id=10,
                        target_position=(300, 100),
                        since=5,
                        turns=2,
                        position=(120, 100),
                        previous=(100, 100),
                        mode="colonize",
                        direction=(100, 0),
                    )
                },
            )
            book.save(path)
            loaded = ScoutBook.load(path)
            self.assertEqual(loaded.visited, {10, 12})
            self.assertEqual(loaded.entries, book.entries)
            book.save(path)
            self.assertTrue(path.with_name(path.name + ".bak").exists())


class FirstWaveTests(unittest.TestCase):
    """Early strategy wave 1: tiny scout-colonizers, one colonist per planet."""

    HOME = (1000, 1000)
    TARGETS = {
        10: (1200, 1000),
        11: (1100, 1173),
        12: (900, 1173),
        13: (800, 1000),
        14: (900, 827),
        15: (1100, 827),
    }

    def _world(
        self,
        *,
        ship_col: int = 0,
        ship_position: tuple[int, int] = HOME,
        positions: dict[int, tuple[int, int]] | None = None,
    ) -> World:
        home = make_planet(
            Id=5,
            owner=1,
            colonists=5000,
            supplies=1000,
            credits=5000,
            Nmined=500,
        )
        home.position = self.HOME
        ship = make_ship(
            1,
            hull=1,
            # Fast engine: the 200-400 ly wave legs must be payable at the
            # turn-minimal warp (fuel policy: no slowdown to save fuel).
            eng=9,
            xShip=ship_position[0],
            yShip=ship_position[1],
            eleN=300,
            col=ship_col,
        )
        return make_world(
            [home],
            [ship],
            target_positions={
                5: self.HOME,
                **(positions if positions is not None else self.TARGETS),
            },
        )

    @staticmethod
    def _task(tasks):
        [task] = [task for task in tasks if task.ship_id == 1]
        return task

    def test_first_wave_is_four_to_six_ships(self):
        world = self._world()
        self.assertGreaterEqual(first_wave_size(world), FIRST_WAVE_MIN)
        self.assertLessEqual(first_wave_size(world), FIRST_WAVE_MAX)

    def test_first_wave_need_counts_the_missing_hulls(self):
        world = self._world()
        self.assertEqual(first_wave_need(world), FIRST_WAVE_MAX - 1)
        for ship_id in range(2, 2 + FIRST_WAVE_MAX):
            world.ships[ship_id] = WorldShip(
                make_ship(ship_id, hull=1, eleN=300)
            )
        self.assertEqual(first_wave_need(world), 0)

    def test_wave_loads_a_hold_of_colonists(self):
        world = self._world()
        book = ScoutBook()
        task = self._task(
            first_wave_tasks(world, scout_book=book, ship_ids=[1])
        )
        self.assertGreaterEqual(task.load[0x10], FIRST_WAVE_COLONISTS)
        self.assertEqual(task.load[0x10], HULLS[1].cargo)
        self.assertEqual(
            task.planet_load[0x1D], 5000 - HULLS[1].cargo
        )
        self.assertIn(f"{HULLS[1].cargo} planets", task.reason)
        self.assertEqual(book.entries[1].mode, "colonize")

    def test_two_ships_loading_from_home_share_the_planet_stock(self):
        world = self._world()
        world.ships[2] = WorldShip(
            make_ship(
                2, hull=1, eng=9, xShip=1000, yShip=1000, eleN=300, col=0
            )
        )
        book = ScoutBook()
        tasks = first_wave_tasks(
            world, scout_book=book, ship_ids=[1, 2]
        )
        self.assertEqual(len(tasks), 2)
        first = next(task for task in tasks if task.ship_id == 1)
        second = next(task for task in tasks if task.ship_id == 2)
        self.assertEqual(first.load[0x10], HULLS[1].cargo)
        self.assertEqual(second.load[0x10], HULLS[1].cargo)
        self.assertEqual(
            first.planet_load[0x1D], 5000 - HULLS[1].cargo
        )
        self.assertEqual(
            second.planet_load[0x1D], 5000 - 2 * HULLS[1].cargo
        )

    def test_arrival_drops_one_colonist_and_sets_fuel_mission(self):
        world = self._world(ship_col=40, ship_position=(1200, 1000))
        book = ScoutBook(
            entries={
                1: ScoutRecord(
                    target_id=10,
                    target_position=(1200, 1000),
                    mode="colonize",
                    direction=(100, 0),
                )
            }
        )
        task = self._task(
            first_wave_tasks(world, scout_book=book, ship_ids=[1])
        )
        self.assertEqual(task.unload, {"Col": 1})
        self.assertEqual(task.load[0x10], 39)
        self.assertEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertIsNotNone(task.waypoint)
        self.assertIn("beam up fuel", task.reason)
        self.assertIn("39 colonists left", task.reason)
        self.assertIn(10, book.visited)
        # The next planet drops one more: the hold is a per-planet budget.
        world.ships[1].ship.col = 39
        world.ships[1].ship.xShip, world.ships[1].ship.yShip = task.waypoint
        second = self._task(
            first_wave_tasks(world, scout_book=book, ship_ids=[1])
        )
        self.assertEqual(second.unload, {"Col": 1})
        self.assertEqual(second.load[0x10], 38)

    def test_next_planet_is_the_nearest_unoccupied_one(self):
        positions = {
            10: (1200, 1000),
            20: (1300, 1000),
            21: (1600, 1000),
            22: (800, 1000),
        }
        world = self._world(
            ship_col=40, ship_position=(1200, 1000), positions=positions
        )
        book = ScoutBook(
            entries={
                1: ScoutRecord(
                    target_id=10,
                    target_position=(1200, 1000),
                    mode="colonize",
                    direction=(100, 0),
                )
            }
        )
        task = self._task(
            first_wave_tasks(world, scout_book=book, ship_ids=[1])
        )
        self.assertEqual(task.waypoint, (1300, 1000))
        self.assertEqual(book.entries[1].target_id, 20)

    def test_ship_never_turns_home(self):
        world = self._world(ship_col=40, ship_position=(1200, 1000))
        book = ScoutBook(
            entries={
                1: ScoutRecord(
                    target_id=10,
                    target_position=(1200, 1000),
                    mode="colonize",
                    direction=(100, 0),
                )
            }
        )
        task = self._task(
            first_wave_tasks(world, scout_book=book, ship_ids=[1])
        )
        self.assertNotEqual(task.waypoint, self.HOME)
        # An empty hold keeps scouting outward instead of flying home.
        world.ships[1].ship.col = 0
        task = self._task(
            first_wave_tasks(world, scout_book=book, ship_ids=[1])
        )
        self.assertNotEqual(task.waypoint, self.HOME)


class ShipContractIntegrationTests(unittest.TestCase):
    """L1 contracts inside plan_military: rogue tasks dropped, book kept."""

    HOME = (1000, 1000)
    TARGETS = {
        10: (1200, 1000),
        11: (1100, 1173),
        12: (900, 1173),
        13: (800, 1000),
    }

    def _world(self, rst_dir: Path | None = None) -> World:
        home = make_planet(
            Id=5,
            owner=1,
            colonists=5000,
            supplies=1000,
            credits=5000,
            Nmined=500,
        )
        home.position = self.HOME
        ship = make_ship(
            1,
            hull=1,
            # Fast engine: the 200-300 ly wave legs must be payable at the
            # turn-minimal warp (fuel policy: no slowdown to save fuel).
            eng=9,
            xShip=self.HOME[0],
            yShip=self.HOME[1],
            eleN=300,
        )
        world = make_world(
            [home],
            [ship],
            target_positions={5: self.HOME, **self.TARGETS},
        )
        if rst_dir is not None:
            world.rst.path = Path(rst_dir) / "player1.rst"
        return world

    def test_legit_first_wave_task_survives_rogue_is_dropped(self):
        # assignment.role='logistics' is only the allocator's label for the
        # freighter hull: the task itself is the first-wave scout cycle
        # (task.role='scout', mission 1/11, reason 'first wave: ...'), so it
        # is legitimate and the contract must keep it.  Only a genuinely
        # foreign task (transport/tanker cargo or combat) is rogue.
        original = first_wave_tasks

        def first_wave_with_rogue(*args, **kwargs):
            tasks = list(original(*args, **kwargs))
            tasks.append(
                ShipTask(
                    ship_id=1,
                    role="transport",
                    mission=MISSION_EXPLORE,
                    waypoint=self.TARGETS[12],
                    target_id=12,
                    enemy=0,
                    speed=3,
                    reason="explore sector to unowned #12",
                )
            )
            return tasks

        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(Path(tmp))
            self.assertGreater(first_wave_need(world), 0)
            with mock.patch(
                "vgap_bot.military.first_wave_tasks",
                side_effect=first_wave_with_rogue,
            ):
                plan = plan_military(world, settings=MilitarySettings())
            # The allocator still offers a logistics job for the scout...
            self.assertEqual(plan.assignments[1].role, "logistics")
            # ...but that alone does not make the cycle rogue: it stays.
            own = [task for task in plan.tasks if task.ship_id == 1]
            self.assertEqual(len(own), 1, own)
            self.assertEqual(own[0].role, "scout")
            self.assertIn(own[0].mission, (1, 11))
            self.assertTrue(own[0].reason.startswith("first wave"), own[0].reason)
            # The injected transport explore task is dropped instead.
            self.assertFalse(
                any(task.role == "transport" for task in plan.tasks),
                plan.tasks,
            )
            violation = next(
                item
                for item in plan.contract_violations
                if item["ship_id"] == 1
                and item["contract_role"] == ROLE_FIRST_WAVE_SCOUT
            )
            self.assertEqual(violation["mission"], MISSION_EXPLORE)
            # task_role is the first role candidate (the allocator label);
            # the task's own role is listed in the reason.
            self.assertEqual(violation["task_role"], "logistics")
            self.assertIn("transport", violation["reason"])
            book = ContractBook.load(contract_state_path(world))
            self.assertEqual(book.get(1).role, ROLE_FIRST_WAVE_SCOUT)
            self.assertEqual(book.history, {})

    def test_contract_book_survives_between_planning_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(Path(tmp))
            path = contract_state_path(world)
            self.assertIsNotNone(path)
            plan_military(world, settings=MilitarySettings())
            self.assertTrue(path.exists())
            contract = ContractBook.load(path).get(1)
            self.assertIsNotNone(contract)
            self.assertEqual(contract.role, ROLE_FIRST_WAVE_SCOUT)
            self.assertEqual(contract.created_turn, world.turn)
            # The next turn reuses the same contract instead of re-creating.
            world.turn += 1
            plan_military(world, settings=MilitarySettings())
            self.assertEqual(ContractBook.load(path).get(1).created_turn, 1)

    def test_no_rst_path_writes_no_contract_file(self):
        world = self._world(None)
        self.assertIsNone(contract_state_path(world))
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.getcwd()
            os.chdir(tmp)
            try:
                plan_military(world, settings=MilitarySettings())
            finally:
                os.chdir(previous)
            self.assertEqual(list(Path(tmp).glob("*")), [])

    # -- settled empire: phase left recon, scout contract stays -------------

    def _settled_world(self, rst_dir: Path, ships) -> World:
        """3 owned planets (2 developed), no unoccupied target -> logistics."""
        home = make_planet(
            Id=5,
            owner=1,
            colonists=5000,
            supplies=1000,
            credits=5000,
            Nmined=500,
        )
        home.position = self.HOME
        colony = make_planet(Id=6, owner=1, colonists=500, Nmined=500)
        colony.position = self.TARGETS[10]
        outpost = make_planet(Id=7, owner=1, colonists=10, Nmined=500)
        outpost.position = self.TARGETS[11]
        world = make_world(
            [home, colony, outpost],
            ships,
            target_positions={
                5: self.HOME,
                6: self.TARGETS[10],
                7: self.TARGETS[11],
            },
        )
        world.rst.path = Path(rst_dir) / "player1.rst"
        return world

    def _save_first_wave_contracts(self, world: World, ship_ids) -> Path:
        book = ContractBook()
        for ship_id in ship_ids:
            book.ships[ship_id] = ShipContract(
                ship_id=ship_id,
                role=ROLE_FIRST_WAVE_SCOUT,
                phase=PHASE_RECON,
                owner="recon",
                created_turn=1,
                allowed_task_roles=("scout",),
                allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
            )
        path = contract_state_path(world)
        book.save(path)
        return path

    def test_scout_stays_under_contract_after_recon(self):
        # Once the phase leaves recon, a first-wave scout must NOT be released
        # to ``other``: it keeps the scout contract (recon/colonisation
        # cycle), so foreign transport/escort/defender tasks stay dropped.
        original = first_wave_tasks

        def first_wave_with_mixed_tasks(*args, **kwargs):
            tasks = list(original(*args, **kwargs))
            for ship_id, role in (
                (1, "transport"),
                (2, "escort"),
                (3, "defender"),
            ):
                # assigned_role='scout' is the OR-candidate trap: without the
                # hard task-role check the allocator label would launder a
                # foreign task.
                tasks.append(
                    ShipTask(
                        ship_id=ship_id,
                        role=role,
                        assigned_role="scout",
                        mission=MISSION_EXPLORE,
                        waypoint=self.TARGETS[12],
                        target_id=12,
                        enemy=0,
                        speed=3,
                        reason="explore sector to unowned #12",
                    )
                )
            tasks.append(
                ShipTask(
                    ship_id=4,
                    role="scout",
                    mission=MISSION_EXPLORE,
                    waypoint=self.TARGETS[12],
                    target_id=12,
                    enemy=0,
                    speed=3,
                    reason="first wave: explore sector",
                )
            )
            return tasks

        with tempfile.TemporaryDirectory() as tmp:
            ships = [
                make_ship(
                    ship_id,
                    hull=1,
                    xShip=self.HOME[0],
                    yShip=self.HOME[1],
                    eleN=0 if ship_id == 5 else 300,
                )
                for ship_id in (1, 2, 3, 4, 5)
            ]
            world = self._settled_world(Path(tmp), ships)
            self.assertEqual(active_phase(world), "logistics")
            path = self._save_first_wave_contracts(world, (1, 2, 3, 4, 5))
            with mock.patch(
                "vgap_bot.military.first_wave_tasks",
                side_effect=first_wave_with_mixed_tasks,
            ):
                plan = plan_military(world, settings=MilitarySettings())

            book = ContractBook.load(path)
            for ship_id in (1, 2, 3, 4, 5):
                contract = book.get(ship_id)
                self.assertEqual(contract.role, ROLE_SCOUT)
                self.assertEqual(contract.phase, active_phase(world))
                # The transition keeps the original creation turn.
                self.assertEqual(contract.created_turn, 1)
                history = book.history[ship_id]
                self.assertEqual(len(history), 1, history)
                self.assertEqual(
                    history[0]["from_role"], ROLE_FIRST_WAVE_SCOUT
                )
                self.assertEqual(history[0]["to_role"], ROLE_SCOUT)
                self.assertEqual(history[0]["rule_ref"], "L1:recon-complete")

            # Rogue tasks are dropped by the scout contract, not by dedupe:
            # each one is alone on its ship.
            for ship_id in (1, 2, 3):
                self.assertEqual(
                    [task for task in plan.tasks if task.ship_id == ship_id],
                    [],
                    plan.tasks,
                )
                self.assertTrue(
                    any(
                        violation["ship_id"] == ship_id
                        and violation["contract_role"] == ROLE_SCOUT
                        for violation in plan.contract_violations
                    ),
                    plan.contract_violations,
                )
            by_ship = {task.ship_id: task for task in plan.tasks}
            # The legitimate first-wave scout cycle survives.
            self.assertEqual(by_ship[4].role, "scout")
            self.assertEqual(by_ship[4].mission, MISSION_EXPLORE)
            self.assertTrue(
                by_ship[4].reason.startswith("first wave"), by_ship[4].reason
            )
            # ... and so does the idle hold of the dry scout, now with a
            # useful mission 1 instead of a mission-11 beam-up at home.
            self.assertEqual(by_ship[5].mission, MISSION_EXPLORE)
            self.assertEqual(by_ship[5].role, "scout")
            self.assertNotIn("load fuel at 5", by_ship[5].reason)

    def test_recon_contract_roles_by_hull(self):
        # Only a genuinely light armed scout is a first-wave hull: a race-2
        # combat hull (Reptile weapon 4, Serpent weapon 2) gets ``other`` in
        # recon, so its Lizard Hissssss (mission 9) is never blocked.
        world = make_world(
            [make_planet(Id=5, owner=2)],
            [
                make_ship(21, owner=2, hull=21),
                make_ship(24, owner=2, hull=24),
                make_ship(1, owner=2, hull=1),
                make_ship(15, owner=2, hull=15),
            ],
            player=2,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        self.assertEqual(book.get(21).role, ROLE_OTHER)
        self.assertEqual(book.get(24).role, ROLE_OTHER)
        self.assertEqual(book.get(1).role, ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(book.get(15).role, ROLE_FIRST_WAVE_SCOUT)
        hisss = ShipTask(
            ship_id=21,
            role="hisser",
            mission=MISSION_SPECIAL,
            waypoint=None,
            target_id=5,
            enemy=0,
            speed=0,
            reason="Hissssss: raise income of planet #5",
        )
        self.assertTrue(contract_allows_task(book.get(21), hisss))


@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
class SandboxFirstWaveDropTests(unittest.TestCase):
    """The drop-one cycle must balance against PHost, not just the planner.

    Runs the real commands through the host: the first wave drops exactly
    one colonist on a free world, and a loaded ship in orbit of an *own*
    planet unloads with the paired absolute orders (no 0x08 beam-down).
    Both turns must stay out of Red Alert with no materialized/vanished
    cargo.
    """

    def _start(self, tmp: str):
        from vgap_host import formats as F

        sandbox = Path(tmp) / "game"
        engine = prepare_sandbox(sandbox)
        rst = parse_rst(sandbox / "player1.rst")
        positions = read_xyplan_positions(sandbox / "xyplan.dat")
        home = next(p for p in rst.planets if p.pNum == 1)
        ship = next(
            s
            for s in rst.ships
            if s.pNum == 1 and (s.xShip, s.yShip) == positions[home.Id]
        )
        return sandbox, engine, rst, positions, home, ship, F

    def _clean(self, log: str) -> None:
        for word in (
            "materialized",
            "vanished",
            "Red Alert",
            "Turn ignored",
        ):
            self.assertNotIn(word, log)

    def test_first_wave_scout_drops_one_colonist(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_wave_") as tmp:
            sandbox, engine, rst, positions, home, ship, F = self._start(tmp)
            host_planets = F.read_planet_file(sandbox / "pdata.hst")
            target = next(
                p
                for p in host_planets
                if p.pNum == 0 and p.native == 0 and p.Id in positions
            )
            # Put the scout at the free world with a full 200-clan hold.
            host_ships = F.read_ship_file(sandbox / "ship.hst")
            host_ship = next(s for s in host_ships if s.ID == ship.ID)
            host_ship.hull = 16
            host_ship.col = 200
            host_ship.eleS = 0
            host_ship.eleN = 100
            host_ship.xShip, host_ship.yShip = positions[target.Id]
            F.write_ship_file(sandbox / "ship.hst", host_ships)
            ship.hull = 16
            ship.col = 200
            ship.eleS = 0
            ship.eleN = 100
            ship.xShip, ship.yShip = positions[target.Id]

            world = World.from_rst(rst, positions)
            [task] = [
                t
                for t in first_wave_tasks(
                    world, scout_book=ScoutBook(), ship_ids=[ship.ID]
                )
                if t.ship_id == ship.ID
            ]
            self.assertEqual(task.unload, {"Col": 1})
            self.assertEqual(task.load[0x10], 199)
            self.assertFalse(task.paired_unload)

            plan = TurnPlan(world=world, economy=EconomyPlan())
            commands = _merge_planet_cargo(plan, task_commands([task]))
            # A free world gets no absolute planet order: the 0x08
            # beam-down alone colonizes it.
            self.assertFalse(
                any(
                    c.code == 0x1D and c.target_id == target.Id
                    for c in commands
                )
            )
            trn = trn_from_rst(rst, include_commands=False)
            trn.commands = commands
            write_trn(
                sandbox / "player1.trn",
                trn,
                share_ids=False,
                fizz_path=FIZZ,
            )
            engine.run_turn()
            log = (sandbox / "host.log").read_text(errors="replace")
            self._clean(log)
            after_target = next(
                p
                for p in F.read_planet_file(sandbox / "pdata.hst")
                if p.Id == target.Id
            )
            after_ship = next(
                s
                for s in F.read_ship_file(sandbox / "ship.hst")
                if s.ID == ship.ID
            )
            self.assertEqual(after_target.pNum, 1)  # colonized
            self.assertEqual(after_target.eleC, 1)
            self.assertEqual(after_ship.col, 199)

    def test_own_planet_unload_uses_paired_orders(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_unload_") as tmp:
            sandbox, engine, rst, positions, home, ship, F = self._start(tmp)
            host_planets = F.read_planet_file(sandbox / "pdata.hst")
            host_home = next(p for p in host_planets if p.Id == home.Id)
            host_home.eleC = 10
            host_home.eleS = 0
            host_home.native = 0
            F.write_planet_file(sandbox / "pdata.hst", host_planets)
            host_ships = F.read_ship_file(sandbox / "ship.hst")
            host_ship = next(s for s in host_ships if s.ID == ship.ID)
            host_ship.hull = 16
            host_ship.col = 30
            host_ship.eleS = 0
            host_ship.eleN = 100
            F.write_ship_file(sandbox / "ship.hst", host_ships)
            home.colonists = 10
            home.supplies = 0
            ship.hull = 16
            ship.col = 30
            ship.eleS = 0
            ship.eleN = 100

            world = World.from_rst(rst, positions)
            task = _arrival_unload_task(
                world, classify_ship(ship), ship, home.Id
            )
            self.assertTrue(task.paired_unload)
            commands = task_commands([task])
            self.assertFalse(any(c.code == 0x08 for c in commands))

            plan = TurnPlan(world=world, economy=EconomyPlan())
            merged = _merge_planet_cargo(plan, commands)
            order = next(
                c
                for c in merged
                if c.code == 0x1D and c.target_id == home.Id
            )
            # Actual stock plus exactly the cargo the ship gives up.
            self.assertEqual(order.long_param, 10 + 30)
            trn = trn_from_rst(rst, include_commands=False)
            trn.commands = merged
            write_trn(
                sandbox / "player1.trn",
                trn,
                share_ids=False,
                fizz_path=FIZZ,
            )
            engine.run_turn()
            log = (sandbox / "host.log").read_text(errors="replace")
            self._clean(log)
            after_home = next(
                p
                for p in F.read_planet_file(sandbox / "pdata.hst")
                if p.Id == home.Id
            )
            after_ship = next(
                s
                for s in F.read_ship_file(sandbox / "ship.hst")
                if s.ID == ship.ID
            )
            self.assertEqual(after_ship.col, 0)
            self.assertGreaterEqual(after_home.eleC, 10 + 30)


@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
class SandboxUnpairedFuelLoadTests(unittest.TestCase):
    """A scout away from home must not order fuel out of thin air.

    Run-0006, turn 16: scout #306 orbited an *unowned* planet with 65 kt and
    was told ``0x0B = 14`` while its tank held 7.  PHost sets the absolute
    value, creates the missing 7 kt, flags ``player1.trn`` RED and ignores
    the whole turn -- the ship then repeats the same order forever.  A fuel
    load is only legal together with a planet order that debits the stock.
    """

    def test_route_leg_from_foreign_planet_does_not_load_fuel(self):
        from vgap_host import formats as F

        with tempfile.TemporaryDirectory(prefix="vgap_bot_fuel_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            rst = parse_rst(sandbox / "player1.rst")
            positions = read_xyplan_positions(sandbox / "xyplan.dat")
            home = next(p for p in rst.planets if p.pNum == 1)
            ship = next(
                s
                for s in rst.ships
                if s.pNum == 1 and (s.xShip, s.yShip) == positions[home.Id]
            )
            owned = {p.Id for p in rst.planets if p.pNum == 1}
            foreign = next(
                pid
                for pid, pos in positions.items()
                if pid not in owned and pos
            )
            destination = min(
                (
                    pid
                    for pid, pos in positions.items()
                    if pid != foreign and pos
                ),
                key=lambda pid: (
                    (positions[pid][0] - positions[foreign][0]) ** 2
                    + (positions[pid][1] - positions[foreign][1]) ** 2
                ),
            )
            host_planets = F.read_planet_file(sandbox / "pdata.hst")
            host_foreign = next(p for p in host_planets if p.Id == foreign)
            host_foreign.eleN = 65
            F.write_planet_file(sandbox / "pdata.hst", host_planets)
            host_ships = F.read_ship_file(sandbox / "ship.hst")
            host_ship = next(s for s in host_ships if s.ID == ship.ID)
            host_ship.hull = 17
            host_ship.eng = 7
            host_ship.eleN = 20
            host_ship.xShip, host_ship.yShip = positions[foreign]
            F.write_ship_file(sandbox / "ship.hst", host_ships)
            F.write_shipxy_file(sandbox / "shipxy.hst", host_ships)
            ship.hull = 17
            ship.eng = 7
            ship.eleN = 20
            ship.xShip, ship.yShip = positions[foreign]

            world = World.from_rst(rst, positions)
            route = ScoutRoute(
                ship_id=ship.ID,
                sector=1,
                legs=(
                    RouteLeg(
                        planet_id=destination,
                        position=positions[destination],
                        distance=world.map.distance(
                            positions[foreign], positions[destination]
                        ),
                        warp=7,
                        turns=1,
                    ),
                ),
                reason="regression: fuel at a foreign planet",
            )
            tasks = expansion_tasks(
                world, ExpansionPlan(routes=[route]), EconomyPlan()
            )
            task = next(t for t in tasks if t.ship_id == ship.ID)
            self.assertNotIn(0x0B, task.load)

            trn = trn_from_rst(rst, include_commands=False)
            trn.commands = task_commands([task])
            write_trn(
                sandbox / "player1.trn",
                trn,
                share_ids=False,
                fizz_path=FIZZ,
            )
            engine.run_turn()
            log = (sandbox / "host.log").read_text(errors="replace")
            for word in (
                "materialized",
                "vanished",
                "Red Alert",
                "Turn ignored",
            ):
                self.assertNotIn(word, log)
            after = next(
                s
                for s in F.read_ship_file(sandbox / "ship.hst")
                if s.ID == ship.ID
            )
            # The turn was applied: the scout burned fuel and left the planet.
            self.assertLess(after.eleN, 20)
            self.assertNotEqual(
                (after.xShip, after.yShip), positions[foreign]
            )


class FirstWaveHullSelectionTests(unittest.TestCase):
    def test_first_wave_hull_rejects_bohemian_and_large_freighter(self):
        self.assertFalse(_first_wave_hull(make_ship(1, hull=3, eleN=100)))
        self.assertFalse(_first_wave_hull(make_ship(1, hull=17, eleN=100)))
        self.assertFalse(_first_wave_hull(make_ship(1, hull=16, eleN=100)))
        self.assertFalse(_first_wave_hull(make_ship(1, hull=8, eleN=100)))

    def test_first_wave_hull_accepts_outrider(self):
        self.assertTrue(_first_wave_hull(make_ship(1, hull=1, eleN=100)))


class FirstWaveBuildTests(unittest.TestCase):
    """Wave 1 builds tiny cheap hulls with the scout drive."""

    def _world(self, *, etech: int = 7) -> World:
        home = make_planet(
            Id=5,
            owner=1,
            colonists=20000,
            supplies=5000,
            credits=50000,
            Nmined=5000,
            Tmined=5000,
            Dmined=5000,
            Mmined=5000,
        )
        home.position = (1000, 1000)
        home.base = make_base(
            5, Etech=etech, Htech=10, Wtech=10, Ttech=10
        )
        positions = {5: (1000, 1000)}
        for index in range(6):
            positions[10 + index] = (1200 + index * 50, 1000)
        # An owned alchemy ship keeps the support imperative quiet, so the
        # test isolates the first-wave build choice.
        return make_world(
            [home],
            [make_ship(2, hull=105, xShip=1000, yShip=1000, eleN=100)],
            target_positions=positions,
        )

    def test_medium_scout_build_gets_engine_tech_seven(self):
        world = self._world()
        builds = plan_builds(
            world, None, FleetComposition(), first_wave_need=1
        )
        self.assertEqual(len(builds), 1)
        build = builds[0]
        self.assertEqual(build.role, "scout")
        # P1: first wave picks cheapest small non-transport scout (Outrider),
        # not Medium Freighter (transport/cargo 200).
        self.assertEqual(build.hull, 1)
        self.assertEqual(build.engine, 7)
        self.assertIn("engine tech 7", build.reason)

    def test_first_wave_explains_every_rejected_hull(self):
        world = self._world()
        builds = plan_builds(
            world, None, FleetComposition(), first_wave_need=1
        )
        self.assertEqual(len(builds), 1)
        build = builds[0]
        options = {item["option"]: item for item in build.alternatives}
        self.assertTrue(
            any(option.startswith("hull17 ") for option in options), options
        )
        self.assertTrue(
            any(option.startswith("hull3 ") for option in options), options
        )
        self.assertTrue(
            any(option.startswith("hull16 ") for option in options), options
        )
        hull17 = next(
            item for key, item in options.items() if key.startswith("hull17 ")
        )
        self.assertIn("mass", hull17["why_not"])
        self.assertIn("cargo", hull17["why_not"])
        hull3 = next(
            item for key, item in options.items() if key.startswith("hull3 ")
        )
        self.assertIn("terraformer", hull3["why_not"])
        hull16 = next(
            item for key, item in options.items() if key.startswith("hull16 ")
        )
        self.assertIn("transport", hull16["why_not"])
        # The constraint ids come from the real checks, not a static list.
        self.assertIn("C_FIRST_WAVE_HULL", build.constraints)

    def test_first_wave_choice_follows_hull_properties_not_a_fixed_id(self):
        # Make the Outrider unaffordable and the Nocturne a legal tiny scout:
        # the planner must move to the new best hull instead of keeping
        # hull 1 because it is the Outrider.
        outrider = replace(HULLS[1], cost=1000)
        nocturne = replace(HULLS[2], tech=1, mass=90, cargo=50, weapon=1,
                           torp=0)
        world = self._world()
        with mock.patch.dict(HULLS, {1: outrider, 2: nocturne}):
            builds = plan_builds(
                world, None, FleetComposition(), first_wave_need=1
            )
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].hull, 2)
        self.assertTrue(
            any(
                item["option"].startswith("hull1 ")
                and "more expensive" in item["why_not"]
                for item in builds[0].alternatives
            ),
            builds[0].alternatives,
        )

    def test_first_wave_mass_limit_is_not_bypassed_by_a_fixed_hull(self):
        # Making the Outrider too heavy removes it from the wave by the same
        # general mass rule; the planner must not keep building hull 1.
        heavy = replace(HULLS[1], mass=130)
        tiny = replace(
            HULLS[2], tech=1, mass=90, cargo=50, weapon=1, torp=0
        )
        world = self._world()
        with mock.patch.dict(HULLS, {1: heavy, 2: tiny}):
            builds = plan_builds(
                world, None, FleetComposition(), first_wave_need=1
            )
        self.assertEqual(len(builds), 1)
        self.assertTrue(builds[0].order_hull)
        self.assertEqual(builds[0].hull, 2)
        self.assertTrue(
            any(
                item["option"].startswith("hull1 ")
                and "mass 130" in item["why_not"]
                for item in builds[0].alternatives
            ),
            builds[0].alternatives,
        )

    def test_first_wave_beam_follows_the_ship_list(self):
        self.assertEqual(_pick_scout_beam(1, [0] * 10), 2)
        # A stronger entry-level Laser changes the answer: no id is fixed.
        with mock.patch.dict(BEAMS, {1: replace(BEAMS[1], kill=5)}):
            self.assertEqual(_pick_scout_beam(1, [0] * 10), 1)
        # A pricier Laser is also the better beam by the documented rank.
        with mock.patch.dict(BEAMS, {1: replace(BEAMS[1], cost=3)}):
            self.assertEqual(_pick_scout_beam(1, [0] * 10), 1)
        # If X-Ray is no longer legal at Wtech 1, Laser is the only choice.
        with mock.patch.dict(BEAMS, {2: replace(BEAMS[2], tech=2)}):
            self.assertEqual(_pick_scout_beam(1, [0] * 10), 1)

    def test_hub_imperative_does_not_block_first_wave_scout(self):
        # P4: an active alchemy imperative must not suppress the first-wave
        # scout build that the current phase actually needs.
        home = make_planet(
            Id=5, owner=1, colonists=20000, supplies=5000, credits=50000,
            Nmined=5000, Tmined=5000, Dmined=100, Mmined=5000,
        )
        home.position = (1000, 1000)
        home.base = make_base(5, Etech=7, Htech=10, Wtech=10, Ttech=10)
        positions = {5: (1000, 1000)}
        for index in range(6):
            positions[10 + index] = (1200 + index * 50, 1000)
        world = make_world([home], [], target_positions=positions)
        goal = alchemy_goal(world)
        self.assertIsNotNone(goal)
        economy = plan_economy(world, alchemy=goal)
        plan = plan_military(world, economy, alchemy=goal)
        wave = next((b for b in plan.builds if "first wave" in b.reason), None)
        self.assertIsNotNone(wave, [b.reason for b in plan.builds])
        self.assertEqual(wave.hull, 1)
        self.assertEqual(wave.engine, 7)

    def test_scout_before_engine_tech_is_deferred_with_reason(self):
        world = self._world(etech=1)
        planet = world.owned_planets[0]
        wave = _first_wave_build(
            world, planet, None, FleetComposition(), buildable_hulls(world)
        )
        self.assertIsNotNone(wave)
        self.assertFalse(wave.order_hull)
        self.assertEqual(wave.engine, 0)
        self.assertIn("deferred", wave.reason)
        self.assertIn("engine tech 7", wave.reason)
        # The deferred wave emits no command: it must not replace a real
        # hull the base could build this turn.
        builds = plan_builds(
            world, None, FleetComposition(), first_wave_need=1
        )
        self.assertEqual(len(builds), 1)
        self.assertTrue(builds[0].order_hull)

    def test_race1_profile_picks_outrider_engine7(self):
        # Permanent repository fixture (the old s6004 archive was deleted by
        # user directive): the standard DAT set still describes race 1's
        # ship list, so the profile must pick the Outrider with engine 7 and
        # the X-Ray Laser, exactly as the VPA profile did.
        world = self._world(etech=7)
        world.race = 1
        profile = hull_roles.load_profile("assets/specs", use_cache=False)
        builds = plan_builds(
            world,
            None,
            FleetComposition(),
            first_wave_need=1,
            profile=profile,
        )
        self.assertEqual(len(builds), 1)
        build = builds[0]
        self.assertEqual(build.hull, 1)
        self.assertEqual(build.engine, 7)
        self.assertEqual(build.beam, 2)  # X-Ray Laser
        self.assertEqual(build.beam_count, 1)
        self.assertIn("OUTRIDER", build.reason.upper())


class FirstWaveProfileTests(unittest.TestCase):
    """The first-wave hull follows the ship-list profile, not a fixed id."""

    def _world(self) -> World:
        home = make_planet(
            Id=5,
            owner=1,
            colonists=20000,
            supplies=5000,
            credits=50000,
            Nmined=5000,
            Tmined=5000,
            Dmined=5000,
            Mmined=5000,
        )
        home.position = (1000, 1000)
        home.base = make_base(
            5, Etech=7, Htech=10, Wtech=10, Ttech=10
        )
        positions = {5: (1000, 1000)}
        for index in range(6):
            positions[10 + index] = (1200 + index * 50, 1000)
        # An owned alchemy hull keeps the support imperative quiet, so the
        # test isolates the first-wave build choice (same as the classic
        # FirstWaveBuildTests).
        return make_world(
            [home],
            [make_ship(2, hull=105, xShip=1000, yShip=1000, eleN=100)],
            target_positions=positions,
        )

    def test_profile_cannot_override_absolute_first_wave_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = make_hull_profile(
                tmp,
                {
                    # Valid small scout candidate but expensive.
                    16: profile_hull_record(
                        "MEDIUM FREIGHTER",
                        mass=60,
                        cargo=200,
                        fuel=100,
                        cost=500,
                        engines=1,
                    ),
                    # Profile would prefer this, but cargo>200 and big hull
                    # violates absolute first-wave limits.
                    18: profile_hull_record(
                        "PROFILE BIG SCOUT",
                        mass=40,
                        cargo=1200,
                        fuel=900,
                        cost=10,
                        engines=4,
                    ),
                },
                profile_engines(),
                {1: [16, 18]},
            )
            world = self._world()
            profiled = plan_builds(
                world,
                None,
                FleetComposition(),
                first_wave_need=1,
                profile=profile,
            )
        # P1: profile cannot bypass absolute limits; the transport (16)
        # and the cargo>200 hull (18) are both rejected, so the cheapest
        # legal first-wave hull from the base's truehull wins.
        self.assertEqual(profiled[0].hull, 1)
        self.assertEqual(profiled[0].engine, 7)
        self.assertIn("first wave", profiled[0].reason)

    def test_alchemy_hull_follows_the_profile(self):
        home = make_planet(Id=5, owner=1, colonists=1000)
        home.position = (1000, 1000)
        home.base = make_base(5, Htech=10)
        world = make_world([home], [])
        self.assertIsNotNone(alchemy_goal(world))
        with tempfile.TemporaryDirectory() as tmp:
            profile = make_hull_profile(
                tmp,
                {
                    16: profile_hull_record(
                        "ONLY FREIGHTER", cargo=200, fuel=200
                    ),
                },
                profile_engines(),
                {1: [16]},
            )
        # The profile has no alchemy hull: no imperative, no crash.
        self.assertIsNone(alchemy_goal(world, profile=profile))

    def test_profile_cannot_promote_large_freighter_over_outrider(self):
        # Reproduces s6004 shape: hull17/hull3/h16 present in profile, but P1
        # absolute limits must force cheap small scout (hull1 Outrider).
        home = make_planet(
            Id=5,
            owner=1,
            colonists=20000,
            supplies=5000,
            credits=50000,
            Nmined=5000,
            Tmined=5000,
            Dmined=5000,
            Mmined=5000,
        )
        home.position = (1000, 1000)
        home.base = make_base(5, Etech=7, Htech=10, Wtech=10, Ttech=10)
        positions = {5: (1000, 1000)}
        for index in range(6):
            positions[10 + index] = (1200 + index * 50, 1000)
        world = make_world(
            [home],
            [make_ship(2, hull=105, xShip=1000, yShip=1000, eleN=100)],
            target_positions=positions,
        )
        world.race = 1
        with tempfile.TemporaryDirectory() as tmp:
            profile = make_hull_profile(
                tmp,
                {
                    1: profile_hull_record(
                        "OUTRIDER", mass=75, cargo=40, fuel=260, cost=50, engines=1
                    ),
                    3: profile_hull_record(
                        "BOHEMIAN", mass=32, cargo=30, fuel=180, cost=40, engines=2
                    ),
                    16: profile_hull_record(
                        "MEDIUM FREIGHTER", mass=60, cargo=200, fuel=250, cost=65, engines=1
                    ),
                    17: profile_hull_record(
                        "LARGE FREIGHTER", mass=130, cargo=1200, fuel=600, cost=160, engines=2
                    ),
                },
                profile_engines(),
                {1: [1, 3, 16, 17]},
            )
            build = _first_wave_build(
                world,
                home,
                None,
                FleetComposition(),
                buildable_hulls(world),
                profile=profile,
            )
        self.assertIsNotNone(build)
        self.assertEqual(build.hull, 1)
        self.assertEqual(build.engine, 7)

    def test_plan_military_loads_the_profile_once(self):
        world = make_world([], [])
        with mock.patch.object(
            hull_roles,
            "load_profile",
            side_effect=hull_roles.HullProfileError("no ship list"),
        ) as load:
            plan_military(world, None, MilitarySettings(max_builds=0))
        self.assertEqual(load.call_count, 1)


class WaypointHistoryTests(unittest.TestCase):
    """FIX-13: a waypoint ban survives the turn, so no A-B-A-B."""

    @staticmethod
    def _world(turn: int = 1) -> World:
        # A fast engine keeps the long handoff legs payable at the
        # turn-minimal warp (fuel policy: no turn-increasing slowdown).
        return make_world(
            [], [make_ship(1, hull=1, wbanks=1, eng=9, eleN=300)], turn=turn
        )

    @staticmethod
    def _task(waypoint, *, mission=MISSION_EXPLORE, target_id=0) -> ShipTask:
        return ShipTask(
            ship_id=1,
            role="scout",
            mission=mission,
            waypoint=waypoint,
            target_id=target_id,
            enemy=0,
            speed=3,
            reason="test move",
        )

    def test_aba_bans_the_intermediate_waypoint(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        stabilize_waypoint_history(
            self._world(1), [self._task(a)], book, turn=1
        )
        stabilize_waypoint_history(
            self._world(2), [self._task(b)], book, turn=2
        )
        result = stabilize_waypoint_history(
            self._world(3), [self._task(a)], book, turn=3
        )[0]
        self.assertEqual(result.waypoint, a)
        self.assertIn("A-B-A ping-pong", result.reason)
        self.assertIn("100,200", book.entries[1].banned)
        # The next planner wants B again: the hold keeps A instead.
        held = stabilize_waypoint_history(
            self._world(4), [self._task(b)], book, turn=4
        )[0]
        self.assertEqual(held.waypoint, a)
        self.assertIn("held waypoint", held.reason)

    def test_ban_survives_after_the_hold_expires(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )
        # The hold is short, the ban is not: at turn 8 the planner asks for
        # B again and must still be refused.
        result = stabilize_waypoint_history(
            self._world(8), [self._task(b)], book, turn=8
        )[0]
        self.assertNotEqual(result.waypoint, b)
        self.assertIn("banned", result.reason)

    def test_hold_never_outlives_the_ban(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            result = stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )[0]
        record = book.entries[1]
        self.assertLessEqual(record.hold_until, record.banned["100,200"])
        self.assertEqual(record.hold_since, 3)
        self.assertEqual(record.hold_role, "scout")
        self.assertIn("holding", result.reason)
        self.assertIn("planner scout", result.reason)

    def test_expired_ban_is_rearmed_instead_of_letting_the_pair_back(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )
        first_expiry = book.entries[1].banned["100,200"]
        self.assertEqual(first_expiry, 3 + PINGPONG_BAN_TURNS)
        accepted = []
        for turn in range(4, first_expiry + 2):
            result = stabilize_waypoint_history(
                self._world(turn), [self._task(b)], book, turn=turn
            )[0]
            if result.waypoint == b:
                accepted.append(turn)
        # A-B-A-B is allowed once, but B never comes back: the expired ban
        # is re-armed with a doubled duration.
        self.assertEqual(accepted, [])
        self.assertGreater(book.entries[1].banned["100,200"], first_expiry)
        self.assertEqual(book.entries[1].strikes, 2)

    def test_hold_end_is_logged_once(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )
        ends = []
        for turn in range(4, 4 + PINGPONG_HOLD_TURNS + 2):
            result = stabilize_waypoint_history(
                self._world(turn), [self._task(b)], book, turn=turn
            )[0]
            if "hold over" in result.reason:
                ends.append(turn)
        self.assertEqual(len(ends), 1)
        self.assertEqual(book.entries[1].hold_key, "")

    def test_ban_doubles_when_the_expired_pair_returns(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )
        first = book.entries[1].banned["100,200"] - 3
        # Right after the ban expires the same pair is requested again:
        # the ban is re-armed with twice the duration.
        turn = first + 4
        stabilize_waypoint_history(
            self._world(turn), [self._task(b)], book, turn=turn
        )
        rearmed = book.entries[1].banned["100,200"] - turn
        self.assertEqual(rearmed, 2 * first)

    def test_second_ban_ends_the_hold(self):
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )
        expiry = book.entries[1].banned["100,200"]
        result = stabilize_waypoint_history(
            self._world(expiry), [self._task(b)], book, turn=expiry
        )[0]
        self.assertIn("handing the task to the defender", result.reason)
        self.assertNotIn("holding one turn", result.reason)
        self.assertEqual(book.entries[1].strikes, PINGPONG_STRIKE_LIMIT)
        self.assertEqual(book.entries[1].hold_key, "")

    def test_two_bans_hand_the_task_to_the_defender(self):
        b = (100, 200)
        home = make_planet(Id=5, owner=1)
        world = make_world(
            [home],
            [make_ship(1, hull=1, wbanks=1, eleN=300)],
            turn=6,
            target_positions={5: (400, 400)},
        )
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="100,200",
                    banned={"100,200": 3},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        result = stabilize_waypoint_history(
            world, [self._task(b)], book, turn=6
        )[0]
        self.assertEqual(result.speed, 0)
        self.assertIsNone(result.waypoint)
        self.assertEqual(result.target_id, 5)
        self.assertIn("handing the task to the defender", result.reason)
        self.assertEqual(book.entries[1].strikes, PINGPONG_STRIKE_LIMIT)
        self.assertEqual(book.entries[1].hold_key, "")

    def test_exhausted_bans_hand_off_while_the_ban_is_still_active(self):
        # Waiting out an active ban is what held ships for dozens of turns:
        # after the strikes are spent the task goes to the defender at once.
        b = (100, 200)
        world = self._world(6)
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="200,100",
                    banned={"100,200": 20},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        result = stabilize_waypoint_history(
            world, [self._task(b)], book, turn=6
        )[0]
        # The handoff is a real moving task now: with no own world it
        # patrols instead of holding at the current point.
        self.assertGreater(result.speed, 0)
        self.assertIsNotNone(result.waypoint)
        self.assertIn("handing the task to the defender", result.reason)
        self.assertNotIn("holding one turn", result.reason)
        self.assertEqual(book.entries[1].hold_key, "")
        # The next request for the banned point does not restart a hold.
        again = stabilize_waypoint_history(
            world, [self._task(b)], book, turn=7
        )[0]
        self.assertIn("handing the task to the defender", again.reason)
        self.assertNotIn("holding one turn", again.reason)
        self.assertEqual(book.entries[1].hold_key, "")

    def test_one_turn_holds_cannot_repeat_for_dozens_of_turns(self):
        # R2#344 was held 87 turns with a full tank because every turn
        # repeated a "holding one turn" order.  The hold counter ends that.
        b = (100, 200)
        world = self._world(1)
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="200,100",
                    banned={"100,200": 100},
                    strikes=1,
                )
            }
        )
        results = []
        for turn in range(1, PINGPONG_HOLD_LIMIT + 3):
            world.turn = turn
            results.append(
                stabilize_waypoint_history(
                    world, [self._task(b)], book, turn=turn
                )[0]
            )
        handed = [
            task
            for task in results
            if "handing the task to the defender" in task.reason
        ]
        self.assertTrue(handed)
        # At most the configured number of turns were spent holding.
        held = [
            task for task in results if "holding one turn" in task.reason
        ]
        self.assertLessEqual(len(held), PINGPONG_HOLD_LIMIT)
        # After the handoff no later turn goes back into a hold.
        self.assertFalse(
            any(
                "holding one turn" in task.reason
                for task in results[PINGPONG_HOLD_LIMIT:]
            )
        )
        self.assertEqual(book.entries[1].hold_key, "")

    def test_exhausted_pair_is_never_entered_again(self):
        a, b = (300, 100), (100, 200)
        home = make_planet(Id=5, owner=1)
        world = make_world(
            [home],
            [make_ship(1, hull=1, wbanks=1, eleN=300)],
            turn=10,
            target_positions={5: (400, 400)},
        )
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="100,200",
                    banned={"100,200": 3},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        first = stabilize_waypoint_history(
            world, [self._task(b)], book, turn=10
        )[0]
        self.assertIn("handing the task to the defender", first.reason)
        self.assertEqual(
            book.entries[1].exhausted, {"300,100", "100,200"}
        )
        # Even after the ban would have expired, both points are refused.
        for point in (a, b):
            again = stabilize_waypoint_history(
                world, [self._task(point)], book, turn=20
            )[0]
            self.assertEqual(again.speed, 0)
            self.assertIsNone(again.waypoint)
            self.assertIn("handing the task to the defender", again.reason)

    def test_defender_does_not_pick_an_exhausted_world(self):
        b, c = (100, 200), (300, 300)
        near = make_planet(Id=5, owner=1)
        far = make_planet(Id=6, owner=1)
        ship = make_ship(
            1, hull=1, wbanks=1, eleN=300, xShip=b[0], yShip=b[1]
        )
        world = make_world(
            [near, far],
            [ship],
            turn=6,
            target_positions={5: b, 6: c},
        )
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="100,200",
                    banned={"100,200": 3},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        result = stabilize_waypoint_history(
            world, [self._task(b)], book, turn=6
        )[0]
        # The nearest world is the ping-pong point itself: skip it.
        self.assertEqual(result.target_id, 6)

    def test_two_bans_pick_a_new_target_instead_of_the_same_point(self):
        b = (100, 200)
        home = make_planet(Id=5, owner=1)
        ship = make_ship(
            1, hull=1, wbanks=1, eleN=300, xShip=350, yShip=400
        )
        world = make_world(
            [home], [ship], turn=6, target_positions={5: (400, 400)}
        )
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="100,200",
                    banned={"100,200": 3},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        result = stabilize_waypoint_history(
            world, [self._task(b)], book, turn=6
        )[0]
        # The handoff is a real move to another world, not a stationary
        # task whose target id the garrison planner ignores.
        self.assertEqual(result.target_id, 5)
        self.assertEqual(result.waypoint, (400, 400))
        self.assertGreater(result.speed, 0)
        self.assertIn("new target planet #5", result.reason)

    def test_exhausted_pair_does_not_rearm_its_ban(self):
        b = (100, 200)
        world = self._world(6)
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="200,100",
                    banned={"100,200": 20},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        before = book.entries[1].banned["100,200"]
        reasons = []
        for turn in range(6, 26):
            world.turn = turn
            result = stabilize_waypoint_history(
                world, [self._task(b)], book, turn=turn
            )[0]
            reasons.append(result.reason)
        self.assertEqual(book.entries[1].banned["100,200"], before)
        self.assertFalse(any("re-armed" in reason for reason in reasons))

    def test_expired_ban_hands_off_without_rearming_the_pair(self):
        # The second expiry must not re-arm the same pair with a new hold:
        # the ship is handed to the defender (a third point), and the reason
        # never says "re-armed".
        a, b = (300, 100), (100, 200)
        book = WaypointHistoryBook()
        for turn, waypoint in ((1, a), (2, b), (3, a)):
            stabilize_waypoint_history(
                self._world(turn), [self._task(waypoint)], book, turn=turn
            )
        expiry = book.entries[1].banned["100,200"]
        result = stabilize_waypoint_history(
            self._world(expiry), [self._task(b)], book, turn=expiry
        )[0]
        self.assertIn("handing the task to the defender", result.reason)
        self.assertNotIn("re-armed", result.reason)
        self.assertEqual(book.entries[1].strikes, PINGPONG_STRIKE_LIMIT)

    def test_handoff_never_targets_the_current_world(self):
        # The nearest own world was the one under the ship, so the old
        # handoff ended as "already at the target, hold position".
        near = make_planet(Id=5, owner=1)
        far = make_planet(Id=6, owner=1)
        ship = make_ship(
            1, hull=1, wbanks=1, eng=9, eleN=300, xShip=100, yShip=100
        )
        world = make_world(
            [near, far],
            [ship],
            turn=6,
            target_positions={5: (100, 100), 6: (300, 300)},
        )
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="100,200",
                    banned={"100,200": 3},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        result = stabilize_waypoint_history(
            world, [self._task((100, 200))], book, turn=6
        )[0]
        self.assertEqual(result.target_id, 6)
        self.assertEqual(result.waypoint, (300, 300))
        self.assertGreater(result.speed, 0)
        self.assertNotIn("already at the target", result.reason)

    def test_handoff_without_another_world_patrols_instead_of_holding(self):
        # With no other own world the handoff must still produce a moving
        # task (patrol), not a hold at the current point.
        home = make_planet(Id=5, owner=1)
        ship = make_ship(
            1, hull=1, wbanks=1, eleN=300, xShip=100, yShip=100
        )
        world = make_world(
            [home],
            [ship],
            turn=6,
            target_positions={5: (100, 100)},
        )
        world.map.max_x = 1000
        world.map.max_y = 1000
        book = WaypointHistoryBook(
            entries={
                1: WaypointRecord(
                    last="300,100",
                    prior="100,200",
                    banned={"100,200": 3},
                    strikes=PINGPONG_STRIKE_LIMIT,
                )
            }
        )
        result = stabilize_waypoint_history(
            world, [self._task((100, 200))], book, turn=6
        )[0]
        self.assertIsNotNone(result.waypoint)
        self.assertGreater(result.speed, 0)
        self.assertNotIn("already at the target", result.reason)

    def test_scout_target_is_dropped_when_its_waypoint_is_banned(self):
        world = self._world(4)
        world.map.planet_positions[9] = (100, 200)
        scout_book = ScoutBook(
            entries={
                1: ScoutRecord(
                    target_id=9,
                    target_position=(100, 200),
                    since=1,
                    turns=2,
                    position=(100, 100),
                )
            }
        )
        waypoint_book = WaypointHistoryBook(
            entries={1: WaypointRecord(banned={"100,200": 20})}
        )
        drop_banned_scout_targets(world, waypoint_book, scout_book)
        self.assertNotIn(1, scout_book.entries)
        self.assertIn("banned ping-pong", scout_book.notes[1])

    def test_waypoint_book_round_trips_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "waypoints.json"
            book = WaypointHistoryBook(
                entries={
                    3: WaypointRecord(
                        last="300,100",
                        prior="100,200",
                        banned={"100,200": 12},
                        hold_key="300,100",
                        hold_mission=MISSION_EXPLORE,
                        hold_target=7,
                        hold_position=(300, 100),
                        hold_speed=4,
                        hold_until=9,
                        exhausted={"300,100", "100,200"},
                    )
                }
            )
            book.save(path)
            loaded = WaypointHistoryBook.load(path)
            self.assertEqual(loaded.entries, book.entries)
            book.save(path)
            self.assertTrue(path.with_name(path.name + ".bak").exists())


class PrimaryEnemyTests(unittest.TestCase):
    """FIX-02/FIX-04: combat missions need means and a matching enemy."""

    def _warship(self, **kwargs):
        kwargs.setdefault("hull", 13)
        kwargs.setdefault("wbanks", 8)
        kwargs.setdefault("tube", 6)
        kwargs.setdefault("eleN", 260)
        kwargs.setdefault("xShip", 100)
        kwargs.setdefault("yShip", 100)
        return make_ship(1, **kwargs)

    def test_dry_garrison_never_gets_kill(self):
        home = make_planet(Id=5, owner=1)
        ship = self._warship(eleN=0)
        world = make_world(
            [home],
            [ship],
            targets=[make_target(100, owner=2, hull=2, x=120, y=100)],
            target_positions={5: (100, 100)},
        )
        assignment = RoleAssignment(
            ship_id=1,
            role="garrison",
            priority=50,
            reason="test garrison",
            target_id=5,
        )
        tasks = idle_tasks(
            world,
            assignments={1: assignment},
            threats=assess_threats(world),
        )
        self.assertEqual(len(tasks), 1)
        self.assertNotEqual(tasks[0].mission, MISSION_KILL)
        self.assertEqual(tasks[0].enemy, 0)
        self.assertEqual(tasks[0].target_id, 0)

    def test_freighter_garrison_never_gets_kill(self):
        # A freighter is not a combat ship even when a contact sits at its
        # planet: the garrison branch must not turn it into a killer (its
        # contract forbids the combat mission).
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=16, eleN=1, xShip=100, yShip=100)
        world = make_world(
            [home],
            [ship],
            targets=[make_target(100, owner=2, hull=2, x=120, y=100)],
            target_positions={5: (100, 100)},
        )
        assignment = RoleAssignment(
            ship_id=1,
            role="garrison",
            priority=50,
            reason="test garrison",
            target_id=5,
        )
        tasks = idle_tasks(
            world,
            assignments={1: assignment},
            threats=assess_threats(world),
        )
        self.assertEqual(len(tasks), 1)
        self.assertNotEqual(tasks[0].mission, MISSION_KILL)

    def test_campaign_kill_without_fuel_is_downgraded(self):
        ship = self._warship(eleN=0)
        world = make_world(
            [],
            [ship],
            targets=[make_target(100, owner=2, hull=1, x=120, y=100)],
        )
        campaign = Campaign(
            kind="defend",
            priority=100,
            target_id=100,
            position=(100, 100),
            owner=2,
            role="escort",
            reason="defend the home world",
        )
        task = assign_tasks(
            world, [campaign], [classify_ship(ship)]
        )[0]
        self.assertNotEqual(task.mission, MISSION_KILL)
        self.assertEqual(task.enemy, 0)

    def test_contact_guard_requires_fuel_and_a_target(self):
        ship = self._warship()
        target = make_target(100, owner=2, hull=1, x=120, y=100)
        world = make_world([], [ship], targets=[target])
        self.assertTrue(combat_task_allowed(world, ship, 100, 2))
        self.assertFalse(combat_task_allowed(world, ship, 0, 0))
        self.assertFalse(combat_task_allowed(world, ship, 999, 0))
        dry = replace(ship, eleN=0)
        self.assertFalse(combat_task_allowed(world, dry, 100, 2))
        # A stationary order only counts a contact on the spot.
        self.assertFalse(
            combat_task_allowed(
                world, ship, 0, 2, engaged_only=True
            )
        )

    def test_primary_enemy_only_for_targeted_combat(self):
        def task(mission, enemy, target_id):
            return ShipTask(
                ship_id=1,
                role="escort",
                mission=mission,
                waypoint=None,
                target_id=target_id,
                enemy=enemy,
                speed=0,
                reason="test",
            )

        cases = [
            task(MISSION_EXPLORE, 2, 100),
            task(MISSION_GATHER_FUEL, 2, 100),
            task(MISSION_KILL, 2, 0),
            task(MISSION_INTERCEPT, 2, 0),
            task(MISSION_KILL, 2, 100),
        ]
        commands = task_commands(cases)
        enemy_commands = [
            command for command in commands if command.code == CMD_PRIMARY_ENEMY
        ]
        self.assertEqual(len(enemy_commands), 1)
        self.assertEqual(enemy_commands[0].target_id, 1)

    def test_primary_enemy_mismatch_is_warned(self):
        task = ShipTask(
            ship_id=1,
            role="cruiser",
            mission=MISSION_INTERCEPT,
            waypoint=(120, 100),
            target_id=100,
            enemy=5,
            target_owner=2,
            speed=3,
            reason="intercept #100",
        )
        decisions: list = []
        task_commands([task], decisions=decisions, turn=1, race=1)
        enemy_decision = next(
            decision
            for decision in decisions
            if decision.command["name"] == "primary_enemy"
        )
        self.assertIn("warning", enemy_decision.reason)
        self.assertEqual(enemy_decision.inputs["target_owner"], 2)

    def test_intercept_uses_target_owner_not_global_threat(self):
        ship = self._warship()
        world = make_world(
            [],
            [ship],
            targets=[make_target(100, owner=2, hull=1, x=120, y=100)],
        )
        campaign = Campaign(
            kind="intercept",
            priority=90,
            target_id=100,
            position=(120, 100),
            owner=11,
            role="cruiser",
            reason="intercept target #100",
        )
        task = assign_tasks(
            world, [campaign], [classify_ship(ship)]
        )[0]
        self.assertEqual(task.mission, MISSION_INTERCEPT)
        self.assertEqual(task.target_id, 100)
        self.assertEqual(task.enemy, 2)
        self.assertEqual(task.target_owner, 2)

    def test_idle_hold_ignores_a_distant_threat(self):
        home = make_planet(Id=5, owner=1)
        ship = self._warship(eleN=50, xShip=0, yShip=0)
        world = make_world(
            [home],
            [ship],
            targets=[make_target(100, owner=2, hull=2, x=3900, y=3900)],
            target_positions={5: (0, 0)},
        )
        world.map.max_x = 0
        world.map.max_y = 0
        tasks = idle_tasks(world, threats=assess_threats(world))
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].enemy, 0)
        self.assertNotEqual(tasks[0].mission, MISSION_KILL)

    def test_idle_interceptor_uses_target_owner(self):
        ship = self._warship()
        world = make_world(
            [],
            [ship],
            targets=[make_target(100, owner=2, hull=1, x=120, y=100)],
        )
        assignment = RoleAssignment(
            ship_id=1,
            role="interceptor",
            priority=85,
            reason="test intercept",
            target_id=100,
            target_position=(120, 100),
        )
        tasks = idle_tasks(
            world,
            assignments={1: assignment},
            threats=assess_threats(world),
        )
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].mission, MISSION_INTERCEPT)
        self.assertEqual(tasks[0].target_id, 100)
        self.assertEqual(tasks[0].enemy, 2)

    def test_primary_enemy_book_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "enemy.json"
            book = PrimaryEnemyBook()
            book.remember(1, 100, 2)
            book.save(path)
            loaded = PrimaryEnemyBook.load(path)
            self.assertEqual(loaded.entries, {1: (100, 2)})

    def test_primary_enemy_sticks_while_the_target_lives(self):
        ship = self._warship()
        first = make_target(100, owner=2, hull=1, x=120, y=100)
        second = make_target(200, owner=5, hull=2, x=140, y=100)
        world = make_world([], [ship], targets=[first, second])
        book = PrimaryEnemyBook()

        def intercept(target_id, enemy):
            return ShipTask(
                ship_id=1,
                role="cruiser",
                mission=MISSION_INTERCEPT,
                waypoint=(120, 100),
                target_id=target_id,
                enemy=enemy,
                speed=3,
                reason=f"intercept #{target_id}",
            )

        [kept] = stabilize_primary_enemies(
            world, [intercept(100, 2)], book
        )
        self.assertEqual((kept.target_id, kept.enemy), (100, 2))
        # The next turn ranks another contact higher: the live target wins.
        [kept] = stabilize_primary_enemies(
            world, [intercept(200, 5)], book
        )
        self.assertEqual((kept.target_id, kept.enemy), (100, 2))
        # Once the old target is gone the ship may switch.
        world.rst.targets = [second]
        [kept] = stabilize_primary_enemies(
            world, [intercept(200, 5)], book
        )
        self.assertEqual((kept.target_id, kept.enemy), (200, 5))


class InterceptReachTests(unittest.TestCase):
    """FIX-11: intercept the nearest reachable contacts, at most two."""

    def _warship(self, ship_id: int, x: int, *, fuel: int = 260) -> Ship:
        return make_ship(
            ship_id,
            hull=13,
            wbanks=8,
            tube=6,
            eleN=fuel,
            xShip=x,
            yShip=100,
        )

    def _world(self, ships, target_x: int, *, hull: int = 20) -> World:
        return make_world(
            [make_planet(Id=5, owner=1)],
            ships,
            targets=[
                make_target(100, owner=2, hull=hull, x=target_x, y=100)
            ],
            target_positions={5: (100, 100)},
        )

    def _attack_balance(self) -> ForceBalance:
        return ForceBalance(
            own_firepower=100,
            enemy_firepower=30,
            own_warships=5,
            enemy_contacts=1,
            ratio=3.0,
            stance="attack",
        )

    def _assignments(self, world: World):
        return allocate_roles(
            world,
            classify_fleet(ship.ship for ship in world.owned_ships),
            assess_threats(world),
            self._attack_balance(),
        )

    def test_far_contact_is_not_intercepted(self):
        # 800 ly away is ten turns even at warp 9, far beyond the limit.
        # The old code measured the threat's distance to the nearest own
        # world and sent every free ship after it.
        world = self._world([self._warship(1, 100)], 900)
        assignments = self._assignments(world)
        self.assertNotEqual(assignments[1].role, "interceptor")

    def test_nearest_two_interceptors_per_contact(self):
        ships = [
            self._warship(1, 100),
            self._warship(2, 110),
            self._warship(3, 120),
        ]
        world = self._world(ships, 150)
        assignments = self._assignments(world)
        interceptors = {
            ship_id
            for ship_id, assignment in assignments.items()
            if assignment.role == "interceptor"
        }
        # Distances to the contact: #3 30 ly, #2 40 ly, #1 50 ly.
        self.assertEqual(interceptors, {2, 3})
        self.assertLessEqual(
            len(interceptors), MAX_INTERCEPTORS_PER_THREAT
        )

    def test_reachable_contact_is_intercepted_with_distance_and_turns(self):
        world = self._world([self._warship(1, 100)], 120)
        assignment = self._assignments(world)[1]
        self.assertEqual(assignment.role, "interceptor")
        self.assertIn("20 ly", assignment.reason)
        self.assertIn("1 turns", assignment.reason)

    def test_intercept_reach_rejects_an_unreachable_target(self):
        ship = self._warship(1, 100)
        world = self._world([ship], 900)
        self.assertIsNone(intercept_reach(world, ship, (900, 100)))
        reach = intercept_reach(world, ship, (120, 100))
        self.assertIsNotNone(reach)
        self.assertEqual(reach[0], 20)
        self.assertLessEqual(reach[1], INTERCEPT_MAX_TURNS)

    def test_unreachable_intercept_campaign_gets_no_ship(self):
        ship = self._warship(1, 100)
        world = make_world(
            [],
            [ship],
            targets=[make_target(100, owner=2, hull=1, x=900, y=100)],
        )
        campaign = Campaign(
            kind="intercept",
            priority=90,
            target_id=100,
            position=(900, 100),
            owner=2,
            role="cruiser",
            reason="intercept target #100",
        )
        self.assertEqual(
            assign_tasks(world, [campaign], [classify_ship(ship)]), []
        )

    def test_unreachable_threat_defends_own_world(self):
        # The threat is far from the ship but near a distant colony: the
        # old defender branch chased the colony point instead of holding
        # the home world (FIX-12).
        world = make_world(
            [make_planet(Id=5, owner=1), make_planet(Id=6, owner=1)],
            [self._warship(1, 100)],
            targets=[make_target(100, owner=2, hull=20, x=900, y=100)],
            target_positions={5: (100, 100), 6: (890, 100)},
        )
        assignment = self._assignments(world)[1]
        self.assertEqual(assignment.role, "defender")
        self.assertEqual(assignment.target_position, (100, 100))
        self.assertIn("not reachable", assignment.reason)

    def test_held_defender_target_beyond_reach_is_not_chased(self):
        home = make_planet(Id=5, owner=1)
        world = make_world(
            [home],
            [self._warship(1, 100)],
            targets=[make_target(100, owner=2, hull=20, x=900, y=100)],
            target_positions={5: (100, 100)},
        )
        assignment = RoleAssignment(
            ship_id=1,
            role="defender",
            priority=85,
            reason="held defender",
            target_id=100,
            target_position=(900, 100),
        )
        task = idle_tasks(
            world,
            assignments={1: assignment},
            threats=assess_threats(world),
        )[0]
        self.assertNotEqual(task.waypoint, (900, 100))
        self.assertNotEqual(task.mission, MISSION_KILL)


class RoleHistoryTests(unittest.TestCase):
    """FIX-09: a role is sticky while its target lives and never ping-pongs."""

    def _warship(self):
        return make_ship(
            1, hull=13, wbanks=8, tube=6, eleN=260, xShip=100, yShip=100
        )

    def _assignment(self, role: str, target_id: int = 0) -> RoleAssignment:
        return RoleAssignment(
            ship_id=1,
            role=role,
            priority=60,
            reason=f"test {role}",
            target_id=target_id,
        )

    def test_role_held_while_target_valid(self):
        world = make_world(
            [],
            [self._warship()],
            targets=[make_target(100, owner=2, hull=1, x=120, y=100)],
            turn=5,
        )
        book = RoleHistoryBook()
        book.entries[1] = RoleRecord(
            role="interceptor", since=3, target_id=100, priority=85
        )
        result = stabilize_roles(
            world, {1: self._assignment("escort", 100)}, book
        )
        self.assertEqual(result[1].role, "interceptor")
        self.assertEqual(result[1].target_id, 100)
        self.assertIn("hold interceptor", result[1].reason)
        self.assertIn("still valid", result[1].reason)
        self.assertEqual(book.entries[1].role, "interceptor")

    def test_role_change_waits_for_the_cooldown(self):
        world = make_world(
            [],
            [self._warship()],
            targets=[make_target(100, owner=2, hull=1, x=120, y=100)],
            turn=3 + ROLE_HOLD_TURNS,
        )
        book = RoleHistoryBook()
        book.entries[1] = RoleRecord(
            role="interceptor", since=3, target_id=100, priority=85
        )
        result = stabilize_roles(
            world, {1: self._assignment("escort", 100)}, book
        )
        self.assertEqual(result[1].role, "escort")
        self.assertEqual(book.entries[1].role, "escort")
        self.assertEqual(book.entries[1].since, world.turn)

    def test_lost_target_allows_an_immediate_change(self):
        world = make_world([], [self._warship()], turn=4)
        book = RoleHistoryBook()
        book.entries[1] = RoleRecord(
            role="interceptor", since=3, target_id=100
        )
        result = stabilize_roles(
            world, {1: self._assignment("escort", 200)}, book
        )
        self.assertEqual(result[1].role, "escort")
        self.assertEqual(book.entries[1].target_id, 200)

    def test_defender_role_holds_at_an_own_world(self):
        home = make_planet(Id=5, owner=1)
        world = make_world(
            [home],
            [self._warship()],
            turn=5,
            target_positions={5: (100, 100)},
        )
        book = RoleHistoryBook()
        book.entries[1] = RoleRecord(
            role="defender", since=4, target_id=5, priority=60
        )
        result = stabilize_roles(
            world, {1: self._assignment("garrison", 5)}, book
        )
        self.assertEqual(result[1].role, "defender")
        self.assertIn("hold defender", result[1].reason)

    def test_ab_alternation_stops_at_the_limit(self):
        world = make_world([], [self._warship()], turn=10)
        book = RoleHistoryBook()
        book.entries[1] = RoleRecord(
            role="escort",
            since=7,
            prior="interceptor",
            flips=ROLE_FLIP_LIMIT,
        )
        # One more A->B flip: the more specialised role wins ...
        result = stabilize_roles(
            world, {1: self._assignment("interceptor")}, book
        )
        self.assertEqual(result[1].role, "interceptor")
        # ... and the pair does not alternate any more, even when the
        # cooldown would allow a change on every later turn.
        world.turn = 20
        for wanted in ("escort", "interceptor", "escort", "interceptor"):
            result = stabilize_roles(
                world, {1: self._assignment(wanted)}, book
            )
            self.assertEqual(result[1].role, "interceptor")

    def test_same_role_alternation_names_the_targets(self):
        # "escort <-> escort alternated" explained nothing: the targets show
        # what actually changed.
        world = make_world([], [self._warship()], turn=10)
        book = RoleHistoryBook()
        book.entries[1] = RoleRecord(
            role="defender",
            since=7,
            target_id=100,
            prior="escort",
            flips=ROLE_FLIP_LIMIT,
        )
        result = stabilize_roles(
            world, {1: self._assignment("escort", 200)}, book
        )
        self.assertEqual(result[1].role, "defender")
        self.assertIn("escort #100 <-> escort #200", result[1].reason)
        self.assertNotIn("escort <-> escort", result[1].reason)

    def test_role_history_round_trips_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "roles.json"
            book = RoleHistoryBook()
            book.entries[3] = RoleRecord(
                role="escort",
                since=7,
                target_id=100,
                priority=60,
                prior="interceptor",
                flips=2,
                reserved=True,
            )
            book.save(path)
            loaded = RoleHistoryBook.load(path)
            self.assertEqual(loaded.entries[3], book.entries[3])
            book.save(path)
            self.assertTrue(
                path.with_name(path.name + ".bak").exists()
            )


class ShipOrderArbitrationTests(unittest.TestCase):
    """FIX-05: one mission/speed/waypoint per ship per turn."""

    @staticmethod
    def _task(ship_id=1, mission=MISSION_EXPLORE, speed=0, **kwargs):
        return ShipTask(
            ship_id=ship_id,
            role=kwargs.pop("role", "escort"),
            mission=mission,
            waypoint=kwargs.pop("waypoint", None),
            target_id=kwargs.pop("target_id", 0),
            enemy=kwargs.pop("enemy", 0),
            speed=speed,
            reason=kwargs.pop("reason", "test task"),
            **kwargs,
        )

    def test_priority_is_combat_refuel_cargo_hold(self):
        combat = self._task(mission=MISSION_KILL)
        refuel = self._task(mission=MISSION_GATHER_FUEL)
        cargo = self._task(mission=MISSION_COLONIZE)
        hold = self._task(mission=MISSION_EXPLORE)
        self.assertGreater(task_rank(combat), task_rank(refuel))
        self.assertGreater(task_rank(refuel), task_rank(cargo))
        self.assertGreater(task_rank(cargo), task_rank(hold))

    def test_hold_never_cancels_a_combat_order(self):
        hold = self._task(mission=MISSION_EXPLORE, speed=0)
        combat = self._task(
            mission=MISSION_KILL,
            speed=5,
            waypoint=(120, 100),
            target_id=100,
            enemy=2,
        )
        for tasks in ([hold, combat], [combat, hold]):
            commands = task_commands(tasks)
            missions = [
                command for command in commands if command.code == CMD_MISSION
            ]
            speeds = [
                command for command in commands if command.code == CMD_SPEED
            ]
            self.assertEqual(len(missions), 1)
            self.assertEqual(len(speeds), 1)
            self.assertEqual(missions[0].params[0], MISSION_KILL)
            self.assertEqual(speeds[0].params[0], 5)

    def test_priority_does_not_depend_on_input_order(self):
        combat = self._task(
            mission=MISSION_KILL, speed=4, waypoint=(120, 100),
            target_id=100, enemy=2,
        )
        refuel = self._task(mission=MISSION_GATHER_FUEL, speed=0)
        for tasks in ([refuel, combat], [combat, refuel]):
            commands = task_commands(tasks)
            mission = next(
                command for command in commands if command.code == CMD_MISSION
            )
            self.assertEqual(mission.params[0], MISSION_KILL)

    def test_losing_task_is_only_a_decision_alternative(self):
        hold = self._task(mission=MISSION_EXPLORE, speed=0)
        combat = self._task(
            mission=MISSION_KILL, speed=5, waypoint=(120, 100),
            target_id=100, enemy=2,
        )
        decisions: list = []
        task_commands(
            [hold, combat], decisions=decisions, turn=1, race=1
        )
        mission = next(
            decision
            for decision in decisions
            if decision.command["code"] == CMD_MISSION
        )
        self.assertTrue(
            any(
                "mission 1" in alternative["option"]
                for alternative in mission.alternatives
            )
        )

    def _world_with_planet(self, ship):
        planet = make_planet(Id=7)
        planet.position = (100, 100)
        return make_world([planet], [ship])

    def test_economy_hold_is_not_written_after_a_combat_task(self):
        ship = make_ship(9, hull=2, wbanks=4, tube=2, eleN=200)
        world = self._world_with_planet(ship)
        economy = EconomyPlan(
            ships=[
                ShipPlan(
                    ship_id=9,
                    unload_planet=7,
                    unload={"T": 10},
                )
            ]
        )
        military = MilitaryPlan(
            tasks=[
                ShipTask(
                    ship_id=9,
                    role="cruiser",
                    mission=MISSION_KILL,
                    waypoint=(120, 100),
                    target_id=100,
                    enemy=2,
                    speed=5,
                    reason="kill the contact",
                )
            ]
        )
        decisions: list = []
        commands = build_turn_commands(
            TurnPlan(world=world, economy=economy, military=military),
            decisions=decisions,
        )
        missions = [
            command
            for command in commands
            if command.code == CMD_MISSION and command.target_id == 9
        ]
        speeds = [
            command
            for command in commands
            if command.code == CMD_SPEED and command.target_id == 9
        ]
        self.assertEqual(len(missions), 1)
        self.assertEqual(len(speeds), 1)
        self.assertEqual(missions[0].params[0], MISSION_KILL)
        self.assertFalse(
            any(
                command.code == 0x08 and command.target_id == 9
                for command in commands
            )
        )
        mission = next(
            decision
            for decision in decisions
            if (decision.actor or {}).get("id") == 9
            and decision.command["code"] == CMD_MISSION
        )
        self.assertTrue(
            any(
                "unload T 10 at planet 7" in alternative["option"]
                for alternative in mission.alternatives
            )
        )

    def test_economy_cargo_outranks_a_military_hold_task(self):
        ship = make_ship(9, hull=17, eleT=50)
        world = self._world_with_planet(ship)
        economy = EconomyPlan(
            ships=[
                ShipPlan(
                    ship_id=9,
                    unload_planet=7,
                    unload={"T": 10},
                )
            ]
        )
        military = MilitaryPlan(
            tasks=[
                ShipTask(
                    ship_id=9,
                    role="freighter",
                    mission=MISSION_EXPLORE,
                    waypoint=None,
                    target_id=0,
                    enemy=0,
                    speed=0,
                    reason="nothing to do",
                )
            ]
        )
        decisions: list = []
        commands = build_turn_commands(
            TurnPlan(world=world, economy=economy, military=military),
            decisions=decisions,
        )
        missions = [
            command
            for command in commands
            if command.code == CMD_MISSION and command.target_id == 9
        ]
        self.assertEqual(len(missions), 1)
        self.assertEqual(missions[0].params[0], 0)
        mission = next(
            decision
            for decision in decisions
            if (decision.actor or {}).get("id") == 9
            and decision.command["code"] == CMD_MISSION
        )
        self.assertTrue(
            any(
                "mission 1 at warp 0" in alternative["option"]
                for alternative in mission.alternatives
            )
        )


class AllyTests(unittest.TestCase):
    """FIX-03/FIX-15: a teammate is never a threat or a combat target."""

    def _warship(self, **kwargs):
        kwargs.setdefault("hull", 13)
        kwargs.setdefault("wbanks", 8)
        kwargs.setdefault("tube", 6)
        kwargs.setdefault("eleN", 260)
        kwargs.setdefault("xShip", 100)
        kwargs.setdefault("yShip", 100)
        return make_ship(1, **kwargs)

    def test_is_friendly_covers_own_race_and_allies_only(self):
        world = make_world(player=1)
        world.allies = frozenset({3})
        self.assertTrue(world.is_friendly(1))
        self.assertTrue(world.is_friendly(3))
        self.assertFalse(world.is_friendly(2))
        self.assertFalse(world.is_friendly(0))

    def test_allied_ships_are_not_threats(self):
        world = make_world(
            ships=[make_ship(1, hull=2)],
            targets=[
                make_target(100, owner=2, hull=13, x=110, y=110),
                make_target(101, owner=3, hull=2, x=120, y=100),
                make_target(102, owner=4, hull=2, x=120, y=100),
            ],
        )
        world.allies = frozenset({2, 3})
        threats = assess_threats(world)
        self.assertEqual([threat.owner for threat in threats], [4])

    def test_allied_targets_are_never_intercepted_or_primary_enemy(self):
        world = make_world(
            [make_planet(1, owner=1)],
            [self._warship()],
            targets=[make_target(100, owner=2, hull=13, x=110, y=100)],
            target_positions={1: (100, 100)},
        )
        plan = plan_military(
            world, settings=MilitarySettings(allies=frozenset({2}))
        )
        self.assertEqual(plan.threats, [])
        self.assertFalse(
            any(campaign.kind == "intercept" for campaign in plan.campaigns)
        )
        self.assertFalse(any(task.enemy == 2 for task in plan.tasks))
        commands = task_commands(plan.tasks, race=1, allies=plan.allies)
        self.assertFalse(
            any(command.code == CMD_PRIMARY_ENEMY for command in commands)
        )
        self.assertFalse(
            any(command.code == CMD_INTERCEPT for command in commands)
        )

    def test_interceptor_assignment_to_an_ally_is_cancelled(self):
        world = make_world(
            [],
            [self._warship()],
            targets=[make_target(100, owner=2, hull=13, x=120, y=100)],
        )
        world.allies = frozenset({2})
        assignment = RoleAssignment(
            ship_id=1,
            role="interceptor",
            priority=85,
            reason="test intercept",
            target_id=100,
            target_position=(120, 100),
        )
        tasks = idle_tasks(
            world,
            assignments={1: assignment},
            threats=assess_threats(world),
        )
        self.assertEqual(len(tasks), 1)
        self.assertNotEqual(tasks[0].mission, MISSION_INTERCEPT)
        self.assertEqual(tasks[0].target_id, 0)
        self.assertEqual(tasks[0].enemy, 0)

    def test_primary_enemy_command_is_never_written_for_an_ally(self):
        task = ShipTask(
            ship_id=1,
            role="cruiser",
            mission=MISSION_INTERCEPT,
            waypoint=(120, 100),
            target_id=100,
            enemy=3,
            target_owner=3,
            speed=3,
            reason="intercept #100",
        )
        commands = task_commands(
            [task], race=1, allies=frozenset({3})
        )
        codes = [command.code for command in commands]
        self.assertNotIn(CMD_PRIMARY_ENEMY, codes)
        self.assertNotIn(CMD_INTERCEPT, codes)


class XyplanDiscoveryTests(unittest.TestCase):
    """FIX-101: staged RSTs (arena seat) carry no xyplan.dat next to them."""

    def test_finds_map_in_sibling_game_dir(self):
        import tempfile

        from vgap_bot.player import _xyplan_near_rst

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            staged = root / "sandboxes" / "mp" / "in"
            game.mkdir(parents=True)
            staged.mkdir(parents=True)
            (game / "xyplan.dat").write_bytes(b"")
            self.assertEqual(
                _xyplan_near_rst(staged / "player3.rst"),
                game / "xyplan.dat",
            )

    def test_prefers_map_next_to_rst(self):
        import tempfile

        from vgap_bot.player import _xyplan_near_rst

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            staged = root / "sandboxes" / "mp" / "in"
            game.mkdir(parents=True)
            staged.mkdir(parents=True)
            (game / "xyplan.dat").write_bytes(b"")
            (staged / "xyplan.dat").write_bytes(b"")
            self.assertEqual(
                _xyplan_near_rst(staged / "player3.rst"),
                staged / "xyplan.dat",
            )

    def test_ship_contact_is_not_a_planet_position(self):
        # An enemy ship contact may share its id with a planet (the match
        # s5004 collision: ship target 336 at (2368, 2210), planet 336 at
        # (2819, 2030)).  Treating the ship as the planet made a freighter in
        # deep space "orbit" planet 336 and unload its whole hold there.
        rst = RstFile(
            targets=[
                Target(
                    id=336, owner=5, x=2368, y=2210, hull=45, name=b"BR5 KAYE"
                ),
                Target(id=50, owner=3, x=110, y=100, hull=0),
            ]
        )
        positions = {336: (2819, 2030)}
        game_map = GameMap.from_rst(rst, positions)
        self.assertEqual(game_map.planet_position(336), (2819, 2030))
        # A hull-0 record is a real planet contact and stays usable.
        self.assertEqual(game_map.planet_position(50), (110, 100))
        world = World.from_rst(rst, positions)
        self.assertIsNone(world.any_planet_at((2368, 2210)))
        self.assertEqual(world.any_planet_at((2819, 2030)), 336)


class PlanetAlternativesTests(unittest.TestCase):
    """FIX-103: planet choices carry a substantive rejected alternative."""

    def test_planet_commands_record_alternatives(self):
        from vgap_bot.player import planet_commands

        planet = make_planet(
            Id=5,
            owner=1,
            colonists=5000,
            factories=10,
            supplies=500,
            credits=1000,
            temp=50,
            Ctax=1,
            natives=20000,
            nrace=1,
            Ntax=1,
        )
        world = make_world([planet], [])
        plan = plan_economy(world)
        decisions: list = []
        planet_commands(
            plan, decisions=decisions, turn=1, race=1, world=world
        )
        by_name = {}
        for decision in decisions:
            by_name.setdefault(decision.command.get("name"), []).append(decision)
        for name in (
            "colonist_tax",
            "native_tax",
            "factories",
            "mines",
            "defense",
        ):
            self.assertIn(name, by_name, name)
            for decision in by_name[name]:
                self.assertTrue(decision.alternatives, name)
                why = decision.alternatives[0].get("why_not", "")
                self.assertTrue(why.strip(), name)
        # The alternatives are planet-specific, not one copied sentence:
        # the tax ones price the happiness change at the rejected rate.
        tax_why = by_name["colonist_tax"][0].alternatives[0]["why_not"]
        self.assertIn("happiness", tax_why)
        factory_why = by_name["factories"][0].alternatives[0]["why_not"]
        self.assertIn("170", factory_why)  # cap for 5000 colonists


class FleetBalanceTests(unittest.TestCase):
    """FIX-BATCH-2: waypoint caps, role diversity and stale waypoints."""

    def _stack(self, count=8, mission=MISSION_EXPLORE):
        home = make_planet(Id=5, owner=1)
        ships = [
            make_ship(
                ship_id,
                hull=2,
                wbanks=4,
                tube=2,
                eleN=200,
                xShip=100,
                yShip=100,
            )
            for ship_id in range(1, count + 1)
        ]
        world = make_world([home], ships, target_positions={5: (100, 100)})
        tasks = [
            ShipTask(
                ship_id=ship_id,
                role="escort",
                mission=mission,
                waypoint=(900, 900),
                target_id=0,
                enemy=0,
                speed=3,
                reason="stacked order",
            )
            for ship_id in range(1, count + 1)
        ]
        return world, tasks

    def _truncated_stack(self):
        """A stack whose spread target is cut back onto a full point.

        FIX-08: the ships sit west of a fuel world (id 5) and of a farther
        world (id 6).  The fuel world is already full, so the surplus is
        sent to the farther world -- but with this fuel the leg is cut at
        the fuel world, i.e. different destinations collapse onto one point.
        World 7 is a free nearby target for the first spreads.
        """
        fuel = make_planet(Id=5, owner=1, Nmined=2000)
        near = make_planet(Id=7, owner=1)
        far = make_planet(Id=6, owner=1)
        ships = [
            make_ship(
                ship_id,
                hull=2,
                wbanks=4,
                tube=2,
                # A fast engine keeps the spread legs payable at the
                # turn-minimal warp (fuel policy: no turn-increasing
                # slowdown).
                eng=9,
                eleN=300,
                xShip=100,
                yShip=100,
            )
            for ship_id in range(1, 12)
        ]
        world = make_world(
            [fuel, near, far],
            ships,
            target_positions={
                5: (350, 100),
                7: (100, 400),
                6: (1100, 100),
            },
        )
        tasks = [
            ShipTask(
                ship_id=ship_id,
                role="escort",
                mission=MISSION_EXPLORE,
                waypoint=(900, 900),
                target_id=0,
                enemy=0,
                speed=3,
                reason="stacked order",
            )
            for ship_id in range(1, 9)
        ] + [
            ShipTask(
                ship_id=ship_id,
                role="escort",
                mission=MISSION_EXPLORE,
                waypoint=(350, 100),
                target_id=0,
                enemy=0,
                speed=2,
                reason="already there",
            )
            for ship_id in range(9, 12)
        ]
        return world, tasks

    def test_crowded_waypoint_is_capped(self):
        world, tasks = self._stack()
        capped = cap_waypoint_groups(world, tasks)
        counts = Counter(
            task.waypoint for task in capped if task.waypoint is not None
        )
        self.assertLessEqual(max(counts.values()), 3)

    def test_fuel_truncated_spread_keeps_the_waypoint_limit(self):
        world, tasks = self._truncated_stack()
        capped = cap_waypoint_groups(world, tasks)
        counts = Counter(
            task.waypoint for task in capped if task.waypoint is not None
        )
        self.assertLessEqual(
            max(counts.values()), MAX_SHIPS_PER_WAYPOINT
        )

    def test_spread_out_reason_only_on_a_free_final_waypoint(self):
        world, tasks = self._truncated_stack()
        capped = cap_waypoint_groups(world, tasks)
        counts = Counter(
            task.waypoint for task in capped if task.waypoint is not None
        )
        spread = [task for task in capped if "spread out" in task.reason]
        self.assertTrue(spread)
        for task in spread:
            self.assertNotEqual(task.waypoint, (900, 900))
            self.assertLessEqual(
                counts[task.waypoint], MAX_SHIPS_PER_WAYPOINT
            )

    def test_single_vector_fleet_is_split_into_roles(self):
        world, tasks = self._stack(count=6)
        world.map.planet_positions[9] = (140, 100)
        world.map.planet_positions[10] = (100, 140)
        diversified = diversify_fleet(world, tasks)
        vectors = {
            (task.speed, task.mission)
            for task in diversified
            if task.waypoint is not None and task.speed > 0
        }
        self.assertGreater(len(vectors), 1)

    def test_battle_stack_with_a_leader_stays_concentrated(self):
        world, tasks = self._stack(count=6, mission=MISSION_KILL)
        world.ships[1].ship.wbanks = 40  # clear firepower leader
        world.ships[2].ship.wbanks = 10
        diversified = diversify_fleet(world, tasks, threats=[])
        self.assertEqual(
            [task.mission for task in diversified],
            [MISSION_KILL] * len(tasks),
        )

    def test_defend_in_place_has_no_waypoint_at_warp_zero(self):
        planet = make_planet(Id=5, owner=1)
        ship = make_ship(
            1, hull=2, wbanks=4, tube=2, eleN=0, xShip=100, yShip=100
        )
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        campaign = Campaign(
            kind="defend",
            priority=100,
            position=(100, 100),
            owner=2,
            role="escort",
        )
        task = assign_tasks(world, [campaign], [classify_ship(ship)])[0]
        self.assertIsNone(task.waypoint)
        self.assertNotIn(task.mission, (MISSION_KILL, MISSION_INTERCEPT))

    def test_stationary_ship_is_not_retargeted_by_the_cap(self):
        home = make_planet(Id=5, owner=1)
        ships = [
            make_ship(i, hull=2, wbanks=4, tube=2, eleN=200)
            for i in range(1, 6)
        ]
        world = make_world([home], ships, target_positions={5: (100, 100)})
        tasks = [
            ShipTask(
                ship_id=ship_id,
                role="escort",
                mission=MISSION_EXPLORE,
                waypoint=(900, 900),
                target_id=0,
                enemy=0,
                speed=3 if ship_id < 5 else 0,
                reason="stacked order",
            )
            for ship_id in range(1, 6)
        ]
        capped = cap_waypoint_groups(world, tasks)
        stationary = next(task for task in capped if task.ship_id == 5)
        self.assertEqual(stationary.waypoint, (900, 900))
        self.assertEqual(stationary.speed, 0)

    def test_dry_ship_keeps_its_waypoint_in_the_cap(self):
        home = make_planet(Id=5, owner=1)
        ships = [
            make_ship(i, hull=2, wbanks=4, tube=2, eleN=200)
            for i in range(1, 5)
        ] + [make_ship(5, hull=2, wbanks=4, tube=2, eleN=0)]
        world = make_world([home], ships, target_positions={5: (100, 100)})
        tasks = [
            ShipTask(
                ship_id=ship_id,
                role="escort",
                mission=MISSION_EXPLORE,
                waypoint=(900, 900),
                target_id=0,
                enemy=0,
                speed=3,
                reason="stacked order",
            )
            for ship_id in range(1, 6)
        ]
        capped = cap_waypoint_groups(world, tasks)
        dry = next(task for task in capped if task.ship_id == 5)
        self.assertEqual(dry.waypoint, (900, 900))
        self.assertIn("tank is empty", dry.reason)
        self.assertFalse(
            any("no fuel to move" in task.reason for task in capped)
        )

    def test_post_pass_stack_is_capped_before_the_orders(self):
        # The history hold re-issues one waypoint for every ship; the final
        # limit must still hold after that pass.
        home = make_planet(Id=5, owner=1, Nmined=5000)
        ships = [
            make_ship(
                i, hull=2, wbanks=4, tube=2, eleN=300,
                xShip=100, yShip=100,
            )
            for i in range(1, 7)
        ]
        world = make_world([home], ships, target_positions={5: (100, 100)})
        book = WaypointHistoryBook(
            entries={
                i: WaypointRecord(
                    last="700,700",
                    prior="800,800",
                    hold_key="300,100",
                    hold_mission=MISSION_EXPLORE,
                    hold_position=(300, 100),
                    hold_speed=3,
                    hold_until=9,
                    hold_role="scout",
                    hold_since=1,
                )
                for i in range(1, 7)
            }
        )
        tasks = [
            ShipTask(
                ship_id=i,
                role="escort",
                mission=MISSION_EXPLORE,
                waypoint=(100, 200),
                target_id=0,
                enemy=0,
                speed=3,
                reason="planner move",
            )
            for i in range(1, 7)
        ]
        stacked = stabilize_waypoint_history(world, tasks, book, turn=4)
        self.assertEqual(
            len(
                [
                    task
                    for task in stacked
                    if task.waypoint == (300, 100)
                ]
            ),
            len(tasks),
        )
        capped = enforce_waypoint_limit(world, stacked)
        counts = Counter(
            task.waypoint for task in capped if task.waypoint is not None
        )
        self.assertLessEqual(max(counts.values()), MAX_SHIPS_PER_WAYPOINT)

    def test_plan_military_keeps_the_waypoint_limit(self):
        home = make_planet(Id=5, owner=1, Nmined=5000)
        ships = [
            make_ship(
                i, hull=1, wbanks=1,
                # A fast engine keeps the 200 ly leg payable at the
                # turn-minimal warp (fuel policy: no slowdown to save fuel).
                eng=9, eleN=300,
                xShip=100, yShip=100,
            )
            for i in range(1, 7)
        ]
        world = make_world([home], ships, target_positions={5: (100, 100)})
        world.map.planet_positions = {
            5: (100, 100),
            10: (400, 100),
            11: (500, 200),
            12: (300, 300),
            13: (600, 100),
        }
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            WaypointHistoryBook(
                entries={
                    i: WaypointRecord(
                        last="700,700",
                        prior="800,800",
                        hold_key="300,100",
                        hold_mission=MISSION_EXPLORE,
                        hold_position=(300, 100),
                        hold_speed=3,
                        hold_until=world.turn + 5,
                        hold_role="scout",
                        hold_since=1,
                    )
                    for i in range(1, 7)
                }
            ).save(waypoint_state_path(world))
            plan = plan_military(world)
        counts = Counter(
            task.waypoint for task in plan.tasks if task.waypoint is not None
        )
        self.assertTrue(counts)
        self.assertLessEqual(max(counts.values()), MAX_SHIPS_PER_WAYPOINT)
        self.assertTrue(
            any("held waypoint" in task.reason for task in plan.tasks)
        )

    def test_stale_waypoint_is_cleared_when_the_ship_holds(self):
        ship = make_ship(
            1,
            hull=15,
            eleN=0,
            xShip=100,
            yShip=100,
            xWay=20,
            yWay=-10,
        )
        world = make_world([], [ship])
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.speed, 0)
        self.assertIsNone(task.waypoint)
        self.assertTrue(task.clear_waypoint)
        self.assertEqual(task.fuel, 0)


class PreferredWarshipTests(unittest.TestCase):
    """``fleet.preferred_warship`` puts a named armed hull first."""

    def _world(self) -> World:
        home = make_planet(
            Id=5,
            owner=1,
            colonists=20000,
            supplies=5000,
            credits=50000,
            Nmined=5000,
            Tmined=5000,
            Dmined=5000,
            Mmined=5000,
            temp=50,
        )
        home.position = (100, 100)
        home.base = make_base(5, Etech=10, Htech=10, Wtech=10, Ttech=10)
        home.base.Hstore = [0] * 20
        # An owned alchemy hull keeps the support imperative quiet, so the
        # test isolates the preferred-warship order.
        world = make_world(
            [home],
            [make_ship(2, hull=105, xShip=100, yShip=100, eleN=100)],
            player=1,
        )
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        return world

    def test_empty_preference_keeps_the_classic_choice(self):
        world = self._world()
        plain = plan_builds(world, None, FleetComposition(), max_builds=1)
        empty = plan_builds(
            world,
            None,
            FleetComposition(),
            max_builds=1,
            preferred_warship="",
        )
        self.assertTrue(plain)
        self.assertEqual(
            [build.hull for build in plain], [build.hull for build in empty]
        )

    def test_preferred_hull_wins_when_buildable(self):
        world = self._world()
        plain = plan_builds(world, None, FleetComposition(), max_builds=1)
        self.assertNotEqual(plain[0].hull, 12)
        preferred = plan_builds(
            world,
            None,
            FleetComposition(),
            max_builds=1,
            preferred_warship="diplomacy",
        )
        self.assertEqual(preferred[0].hull, 12)
        # Case-insensitive substring of the hull name.
        again = plan_builds(
            world,
            None,
            FleetComposition(),
            max_builds=1,
            preferred_warship="DIPLOMACY CLASS",
        )
        self.assertEqual(again[0].hull, 12)

    def test_unknown_preference_changes_nothing(self):
        world = self._world()
        plain = plan_builds(world, None, FleetComposition(), max_builds=1)
        unknown = plan_builds(
            world,
            None,
            FleetComposition(),
            max_builds=1,
            preferred_warship="no such hull",
        )
        self.assertEqual(
            [build.hull for build in plain],
            [build.hull for build in unknown],
        )

    def test_plan_military_passes_the_preference(self):
        world = self._world()
        plan = plan_military(
            world,
            None,
            MilitarySettings(max_builds=1, preferred_warship="diplomacy"),
        )
        self.assertTrue(plan.builds)
        self.assertEqual(plan.builds[0].hull, 12)


class BuildTests(unittest.TestCase):

    def _rich_world(self) -> World:
        planet = make_planet(
            Id=15,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
            supplies=1000,
        )
        planet.base = make_base(
            15, Htech=6, Wtech=6, Ttech=6, Etech=6
        )
        return make_world(
            [planet],
            ships=[
                make_ship(1, hull=2, wbanks=4, tube=2),
                # An owned alchemy hull lifts the early-phase build gate:
                # these tests exercise the normal (post-Merlin) warship
                # ordering, not the early phase.
                make_ship(2, hull=105, eleN=100),
            ],
        )

    def test_warship_is_ordered_at_a_base(self):
        world = self._rich_world()
        plan = plan_military(world)
        self.assertTrue(plan.builds)
        build = plan.builds[0]
        self.assertIn(build.hull, RACE_HULLS[1])
        spec = HULLS[build.hull]
        self.assertTrue(spec.weapon or spec.torp or spec.bays)
        self.assertGreater(build.cost.credits, 0)

    def test_fuel_starved_fleet_builds_no_warship(self):
        planet = make_planet(
            Id=15,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
            supplies=1000,
        )
        planet.base = make_base(
            15, Htech=6, Wtech=6, Ttech=6, Etech=6
        )
        ships = [make_ship(1, hull=2, wbanks=4, tube=2)]
        for index in range(2, 7):
            ships.append(
                make_ship(
                    index, hull=15, eleN=0, xShip=500 + index * 10, yShip=500
                )
            )
        world = make_world([planet], ships)
        plan = plan_military(world)
        self.assertTrue(plan.builds)
        spec = HULLS[plan.builds[0].hull]
        self.assertFalse(spec.weapon or spec.torp or spec.bays)
        self.assertIn("fleet fuel is scarce", plan.builds[0].reason)

    def test_build_pays_from_planet_cargo(self):
        world = self._rich_world()
        planet = world.planet(15)
        plan = plan_military(world)
        build = plan.builds[0]
        self.assertEqual(
            build.cargo[CARGO_CREDITS],
            planet.credits - build.cost.credits,
        )
        self.assertEqual(
            build.cargo[CARGO_T], planet.mined("T") - build.cost.tritanium
        )
        self.assertEqual(
            build.cargo[CARGO_D], planet.mined("D") - build.cost.duranium
        )
        self.assertEqual(
            build.cargo[CARGO_M], planet.mined("M") - build.cost.molybdenum
        )

    def test_poor_planet_builds_nothing(self):
        planet = make_planet(Id=15, colonists=1000, credits=0)
        planet.base = make_base(15, Htech=6, Wtech=6, Ttech=6, Etech=6)
        world = make_world(
            [planet], ships=[make_ship(1, hull=2, wbanks=4, tube=2)]
        )
        self.assertEqual(plan_military(world).builds, [])

    def test_cheapest_valid_hull_fills_the_base(self):
        # 2 kt of molybdenum is only enough for the cheapest freighter;
        # the base must still build something rather than skip the turn.
        planet = make_planet(
            Id=82,
            owner=2,
            colonists=1000,
            Tmined=20,
            Dmined=20,
            Mmined=4,
            credits=20,
            supplies=100,
        )
        planet.base = make_base(
            82, owner=2, Htech=1, Wtech=1, Ttech=1, Etech=1
        )
        world = make_world(
            [planet], ships=[make_ship(1, owner=2, hull=15)], player=2
        )
        builds = plan_military(world).builds
        self.assertEqual(len(builds), 1)
        self.assertIn(builds[0].hull, RACE_HULLS[2])
        self.assertEqual(builds[0].hull, 15)

    def test_ship_limit_stops_building(self):
        world = self._rich_world()
        world.rst.general.ship_limit = len(world.owned_ships)
        self.assertEqual(world.ship_slots_left, 0)
        self.assertEqual(plan_military(world).builds, [])

    def test_every_base_builds_while_slots_remain(self):
        planets = []
        for pid in (15, 16):
            planet = make_planet(
                Id=pid,
                colonists=5000,
                Tmined=1000,
                Dmined=1000,
                Mmined=1000,
                credits=5000,
                supplies=1000,
            )
            planet.base = make_base(
                pid, Htech=6, Wtech=6, Ttech=6, Etech=6
            )
            planets.append(planet)
        world = make_world(
            planets, ships=[make_ship(1, hull=2, wbanks=4, tube=2)]
        )
        builds = plan_military(world).builds
        self.assertEqual(len(builds), 2)
        self.assertEqual(
            {build.base_id for build in builds}, {15, 16}
        )

    def test_build_commands_shape(self):
        world = self._rich_world()
        plan = plan_military(world)
        build = plan.builds[0]
        commands = build_commands([build])
        codes = [command.code for command in commands]
        self.assertIn(0x2D, codes)
        self.assertIn(0x35, codes)
        self.assertIn(CARGO_CREDITS, codes)
        for command in commands:
            if command.code in (0x2C, 0x2D, 0x2E, 0x2F, 0x35):
                self.assertEqual(command.target_id, build.base_id)
            else:
                self.assertEqual(command.target_id, build.planet_id)
        order = next(command for command in commands if command.code == 0x35)
        self.assertEqual(order.params[0], build.hull_slot)

    def test_hull_parts_use_truehull_slot(self):
        # Race 2 can build hull 24, but it is truehull slot 2 -- TRN orders
        # address hulls by slot, so slot 2 must be filled, not slot 24.
        planet = make_planet(
            Id=82,
            owner=2,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
        )
        planet.base = make_base(
            82, owner=2, Htech=1, Wtech=1, Ttech=1, Etech=1
        )
        world = make_world(
            [planet],
            ships=[
                make_ship(1, owner=2, hull=15),
                make_ship(2, owner=2, hull=105),
            ],
            player=2,
        )
        builds = plan_military(world).builds
        self.assertEqual(len(builds), 1)
        build = builds[0]
        self.assertEqual(build.hull, 24)
        self.assertEqual(build.hull_slot, 2)
        self.assertEqual(RACE_HULLS[2][build.hull_slot - 1], build.hull)
        self.assertEqual(build.hstore, [0, 1] + [0] * 18)
        self.assertEqual(build.estore, [1] + [0] * 8)
        order = next(
            command
            for command in build_commands(builds)
            if command.code == 0x35
        )
        self.assertEqual(order.params[0], build.hull_slot)

    def test_beam_and_torp_storage_hold_counts_not_ids(self):
        # Hull 103 mounts 4 beams and 4 tubes.  A tech-1 base can only build
        # type-1 parts, and storage is indexed by part id with counts.
        planet = make_planet(
            Id=415,
            owner=10,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
        )
        planet.base = make_base(
            415, owner=10, Htech=1, Wtech=1, Ttech=1, Etech=1
        )
        world = make_world(
            [planet],
            ships=[
                make_ship(1, owner=10, hull=15),
                make_ship(2, owner=10, hull=105),
            ],
            player=10,
        )
        build = plan_military(world).builds[0]
        self.assertEqual(build.hull, 103)
        self.assertEqual(build.hull_slot, 3)
        self.assertEqual(build.beam_count, 4)
        self.assertIn(build.beam, (1, 2))  # both are tech-1 beams
        self.assertEqual(build.bstore[build.beam - 1], 4)
        self.assertEqual(sum(build.bstore), 4)
        self.assertEqual((build.torp, build.torp_count), (1, 4))
        self.assertEqual(build.tstore, [4] + [0] * 9)

    def test_stored_parts_are_reused_not_reordered(self):
        # The base already has the hull (slot 2), engine 1 and two lasers.
        planet = make_planet(
            Id=82,
            owner=2,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
        )
        planet.base = make_base(
            82,
            owner=2,
            Htech=1,
            Wtech=1,
            Ttech=1,
            Etech=1,
            Hstore=[0, 1] + [0] * 18,
            Estore=[1] + [0] * 8,
            Bstore=[2] + [0] * 9,
        )
        world = make_world(
            [planet],
            ships=[
                make_ship(1, owner=2, hull=15),
                make_ship(2, owner=2, hull=105),
            ],
            player=2,
        )
        build = plan_military(world).builds[0]
        self.assertEqual(build.hull, 24)
        self.assertEqual(build.cost.credits, 0)
        self.assertEqual(build.cost.tritanium, 0)
        self.assertEqual(build.hstore, [])
        self.assertEqual(build.estore, [])
        self.assertEqual(build.bstore, [])

    def test_hull_tech_above_base_is_skipped(self):
        planet = make_planet(
            Id=82,
            owner=2,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
        )
        planet.base = make_base(
            82, owner=2, Htech=0, Wtech=10, Ttech=10, Etech=10
        )
        world = make_world(
            [planet], ships=[make_ship(1, owner=2, hull=15)], player=2
        )
        self.assertEqual(plan_military(world).builds, [])

    def test_disabled_settings_plan_nothing(self):
        world = self._rich_world()
        plan = plan_military(world, settings=MilitarySettings(enabled=False))
        self.assertEqual(plan.builds, [])
        self.assertEqual(plan.tasks, [])


# ---------------------------------------------------------------------------
# Starbase missions: unload freighters by default, refuel when needed
# ---------------------------------------------------------------------------
class FleetCapTests(unittest.TestCase):
    """At the ship limit the worst parked hulls are recycled, not kept."""

    def _capped_world(self, *, ship_limit=2, dry_cargo=0, second_fuel=300):
        planet = make_planet(Id=5, owner=1, Nmined=0)
        planet.base = make_base(5)
        dry = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        dry.col = dry_cargo
        keeper = make_ship(
            2, hull=13, wbanks=8, eleN=second_fuel, xShip=120, yShip=100
        )
        world = make_world(
            [planet], [dry, keeper], target_positions={5: (100, 100)}
        )
        world.rst.general.ship_limit = ship_limit
        return world, dry

    @staticmethod
    def _garrison(ship_id: int = 1) -> ShipTask:
        return ShipTask(
            ship_id=ship_id,
            role="garrison",
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=5,
            enemy=0,
            speed=0,
            reason="idle: garrison planet #5",
        )

    def test_fleet_at_cap_recycles_a_dry_parked_hull(self):
        world, _dry = self._capped_world()
        book = ParkingBook(entries={1: ParkingRecord(turns=12)})
        orders = plan_recycling(world, [self._garrison()], book)
        self.assertEqual([order.ship_id for order in orders], [1])
        self.assertIn("fleet 2/2", orders[0].reason)
        self.assertIn("#1", orders[0].reason)
        self.assertIn("parked 12 turns", orders[0].reason)
        self.assertEqual(orders[0].base_id, 5)

    def test_no_recycling_below_the_cap(self):
        world, _dry = self._capped_world(ship_limit=500)
        self.assertEqual(plan_recycling(world, [self._garrison()]), [])

    def test_cargo_and_moving_hulls_are_not_recycled(self):
        world, _dry = self._capped_world(dry_cargo=20)
        self.assertEqual(plan_recycling(world, [self._garrison()]), [])
        world, _dry = self._capped_world()
        moving = replace(self._garrison(), speed=4, waypoint=(300, 100))
        self.assertEqual(plan_recycling(world, [moving]), [])

    def test_ship_at_a_refuelling_world_is_not_recycled(self):
        planet = make_planet(Id=5, owner=1, Nmined=5000)
        planet.base = make_base(5)
        dry = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [dry], target_positions={5: (100, 100)}
        )
        world.rst.general.ship_limit = 1
        self.assertEqual(plan_recycling(world, [self._garrison()]), [])

    def test_recycle_order_emits_shipyard_commands(self):
        order = RecycleOrder(
            base_id=5, planet_id=5, ship_id=1, reason="fleet full"
        )
        commands = recycle_commands([order])
        self.assertEqual(
            [command.code for command in commands], [0x32, 0x33]
        )
        self.assertEqual(
            {command.target_id for command in commands}, {5}
        )
        self.assertEqual(commands[0].params, [1])
        self.assertEqual(commands[1].params, [2])

    def test_plan_military_recycles_at_the_cap(self):
        world, _dry = self._capped_world(second_fuel=0)
        plan = plan_military(world)
        self.assertTrue(plan.recycles)
        self.assertEqual(plan.recycles[0].ship_id, 1)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.speed, 0)
        self.assertIn("recycle", task.reason)
        codes = [command.code for command in military_commands(plan)]
        self.assertIn(0x32, codes)
        self.assertIn(0x33, codes)

    def test_build_reason_names_the_fleet_size(self):
        planet = make_planet(
            Id=15,
            colonists=5000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            credits=5000,
            supplies=1000,
        )
        planet.base = make_base(
            15, Htech=6, Wtech=6, Ttech=6, Etech=6
        )
        world = make_world(
            [planet], ships=[make_ship(1, hull=2, wbanks=4, tube=2)]
        )
        plan = plan_military(world)
        self.assertTrue(plan.builds)
        self.assertIn("fleet 1/500 ships", plan.builds[0].reason)


class BaseMissionTests(unittest.TestCase):
    def test_base_defaults_to_unload_freighters(self):
        planet = make_planet(1)
        planet.base = make_base(11)
        world = make_world([planet])
        self.assertEqual(unload_freighter_base_ids(world), [11])
        commands = military_commands(MilitaryPlan(unload_bases=[11]))
        missions = [command for command in commands if command.code == 0x34]
        self.assertEqual(len(missions), 1)
        self.assertEqual(
            missions[0].params, [BASE_MISSION_UNLOAD_FREIGHTERS]
        )

    def test_refuel_base_mission_is_no_longer_planned(self):
        # The base is an unload station now: even a refuel list on the plan
        # emits no mission 1 (user rule).
        commands = military_commands(
            MilitaryPlan(refuel_bases=[11], unload_bases=[])
        )
        self.assertEqual(
            [command for command in commands if command.code == 0x34], []
        )

    def test_dry_ship_does_not_take_the_base_off_unload(self):
        planet = make_planet(1, Nmined=1500)
        planet.base = make_base(11)
        planet.position = (100, 100)
        world = make_world([planet], [make_ship(1, hull=1, eleN=0)])
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            plan = plan_military(world)
        self.assertEqual(plan.refuel_bases, [])
        self.assertEqual(plan.unload_bases, [11])

    def test_dry_ship_takes_the_last_neutronium_of_its_base(self):
        # Below the expansion reserve the base still refuels a dry ship:
        # the reserve must not hold it.  A partly fuelled ship alone keeps
        # the reserve for expansion.
        planet = make_planet(1, Nmined=500)
        planet.base = make_base(11)
        planet.position = (100, 100)
        dry = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world([planet], [dry])
        self.assertEqual(refuel_base_ids(world), [11])
        dry.eleN = 100
        self.assertEqual(refuel_base_ids(world), [])

    def test_dry_ship_at_low_reserve_base_holds_without_mission11(self):
        # End to end: the 1000 kt reserve must not hold a dry ship in a
        # mission-11 beam-up at its own base.  With no reachable leg the idle
        # pass keeps a useful mission 1 hold and never loads a full tank; the
        # base still runs its unload mission.
        planet = make_planet(
            Id=5, owner=1, Nmined=500, colonists=5000, supplies=1000
        )
        planet.base = make_base(11)
        planet.position = (100, 100)
        dry = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [dry], target_positions={5: (100, 100)}
        )
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertIsNone(task.waypoint)
        self.assertEqual(task.load, {})
        self.assertEqual(plan.refuel_bases, [])
        self.assertEqual(plan.unload_bases, [11])

    def test_unload_mission_does_not_cancel_a_build(self):
        build = HullBuild(
            base_id=11,
            planet_id=1,
            hull=1,
            role="warship",
            engine=1,
            beam=0,
            beam_count=0,
            torp=0,
            torp_count=0,
            cost=BuildCost(),
            hull_slot=1,
        )
        commands = military_commands(
            MilitaryPlan(builds=[build], unload_bases=[11])
        )
        mission = [
            command for command in commands if command.code == 0x34
        ][0]
        self.assertEqual(mission.params, [BASE_MISSION_UNLOAD_FREIGHTERS])
        self.assertTrue(any(command.code == 0x35 for command in commands))


# ---------------------------------------------------------------------------
# Expansion: exploration and colonisation (E4)
# ---------------------------------------------------------------------------
class ExpansionTests(unittest.TestCase):
    def test_scout_flies_to_an_unknown_map_planet(self):
        # A fast engine keeps the 283 ly leg payable at the turn-minimal
        # warp (fuel policy: no turn-increasing slowdown).
        ship = make_ship(1, hull=1, wbanks=1, eng=9, eleN=260)
        world = make_world([], [ship])
        world.map.planet_positions = {10: (300, 300)}
        plan = plan_military(world)
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.waypoint, (300, 300))

    def test_loaded_colony_ship_gets_a_colony_mission(self):
        target = make_planet(Id=17, pNum=0, temp=50)
        ship = make_ship(
            1, hull=17, eng=9, xShip=100, yShip=100, eleN=600, col=100
        )
        world = make_world(
            [target], [ship], target_positions={17: (300, 300)}
        )
        world.planets[17].position = (300, 300)
        economy = plan_economy(world)
        self.assertTrue(economy.colony_targets)
        plan = plan_military(world, economy)
        # Travel is mission 1 with a waypoint; mission 6 would scrap the
        # ship on arrival (FIX-107).  The claim is the cargo transfer.
        task = next(task for task in plan.tasks if task.ship_id == 1)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.waypoint, (300, 300))

    def test_arrived_colony_ship_unloads_by_transfer(self):
        # FIX-107: a ship already in orbit of the target unloads with the
        # 0x08 order plus paired ship debits -- not mission 6 (which
        # scraps the ship) and not silent planet-cargo setting (which
        # PHost ignores for a planet that is not ours yet).
        home = make_planet(Id=5, owner=1, colonists=5000, supplies=2000,
                           credits=3000, Nmined=500)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10)
        target = make_planet(Id=17, pNum=0, temp=50)
        ship = make_ship(1, hull=17, xShip=300, yShip=300, eleN=600,
                         col=50, eleS=20, fcode=b"999")
        world = make_world(
            [home, target], [ship],
            target_positions={5: (100, 100), 17: (300, 300)},
        )
        world.planets[17].position = (300, 300)
        world.planets[5].position = (100, 100)
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        task = next(t for t in plan.tasks if t.ship_id == 1)
        self.assertEqual(task.unload, {"Col": 50, "S": 20})
        self.assertEqual(task.load_planet, 17)
        self.assertEqual(task.load.get(0x10), 0)  # colonists debited
        self.assertEqual(task.load.get(0x0F), 0)  # supplies debited
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.speed, 0)

    def test_dry_freighter_at_home_still_launches(self):
        # FIX-107: a dry freighter at a fuelled home was assigned
        # "refuel" by the allocator and its cargo mission dropped.
        home = make_planet(Id=5, owner=1, colonists=5000, supplies=2000,
                           credits=3000, Nmined=500, temp=50)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10)
        target = make_planet(Id=17, pNum=0, temp=50, natives=10000, nrace=1,
                             Tground=1000)
        ship = make_ship(1, hull=17, xShip=100, yShip=100, eleN=0, col=0)
        world = make_world(
            [home, target], [ship],
            target_positions={5: (100, 100), 17: (150, 100)},
        )
        world.planets[5].position = (100, 100)
        world.planets[17].position = (150, 100)
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        task = next(t for t in plan.tasks if t.ship_id == 1)
        self.assertEqual(task.waypoint, (150, 100))
        self.assertGreater(task.load.get(0x10, 0), 0)
        self.assertEqual(plan.assignments[1].role, "colonizer")

    def test_wave2_freighter_at_home_loads_the_phase2_package(self):
        home = make_planet(
            Id=5, owner=1, colonists=5000, supplies=2000, credits=3000,
            Nmined=500, temp=50,
        )
        home.base = Base(
            baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10
        )
        colony = make_planet(
            Id=7, owner=1, colonists=10, supplies=0, credits=0,
            factories=0, mines=0, temp=50, Tground=2000,
        )
        ship = make_ship(1, hull=16, xShip=100, yShip=100, eleN=100)
        world = make_world(
            [home, colony], [ship],
            target_positions={5: (100, 100), 7: (130, 100)},
        )
        world.planets[5].position = (100, 100)
        world.planets[7].position = (130, 100)
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        task = next(t for t in plan.tasks if t.ship_id == 1)
        self.assertEqual(task.waypoint, (130, 100))
        self.assertGreaterEqual(task.load.get(0x0F, 0), 100)  # supplies
        self.assertGreater(task.load.get(0x10, 0), 0)  # colonists
        # Phase 2 (pre-Merlin) never loads credits.
        self.assertEqual(task.load.get(0x12, 0), 0)

    def test_wave2_route_unloads_at_its_owned_colony(self):
        home = make_planet(
            Id=5, owner=1, colonists=5000, supplies=2000, credits=3000,
            Nmined=500, temp=50,
        )
        home.base = Base(
            baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10
        )
        colony = make_planet(
            Id=7, owner=1, colonists=10, supplies=0, credits=0,
            factories=0, mines=0, temp=50, Tground=2000,
        )
        ship = make_ship(
            1, hull=16, xShip=130, yShip=100, eleN=100, col=50, eleS=20
        )
        world = make_world(
            [home, colony], [ship],
            target_positions={5: (100, 100), 7: (130, 100)},
        )
        world.planets[5].position = (100, 100)
        world.planets[7].position = (130, 100)
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        task = next(t for t in plan.tasks if t.ship_id == 1)
        self.assertEqual(task.target_id, 7)
        self.assertEqual(task.unload, {"Col": 50, "S": 20})

    def test_alchemy_imperative_builds_the_alchemy_hull(self):
        # FIX-108/NOW-4: with Htech 10 and no alchemy ship in the fleet,
        # the base builds the HULLFUNC alchemy hull before warships.
        from vgap_bot.hullfunc import FUNC_ALCHEMY
        from vgap_bot.military import hull_has_function

        home = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=5000, Mmined=5000, temp=50)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10,
                         Ttech=10)
        home.base.Hstore = [0] * 20
        world = make_world([home], [], player=1)
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        self.assertTrue(plan.builds)
        self.assertTrue(
            any(hull_has_function(b.hull, FUNC_ALCHEMY, 1)
                for b in plan.builds),
            f"expected an alchemy hull build, got {[b.hull for b in plan.builds]}",
        )

    def test_alchemy_imperative_survives_past_turn_40(self):
        # Seed 201 arena: Htech reached 10 but the stockpile was short
        # of the Merlin's duranium at the old turn-40 deadline; after
        # it the hub built warships every turn, spent the stockpile
        # and never ordered the alchemy hull.  Saving now continues
        # past turn 40, and a stocked hub still builds at once.
        from vgap_bot.hullfunc import FUNC_ALCHEMY
        from vgap_bot.military import hull_has_function

        rich = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=5000, Mmined=5000, temp=50)
        rich.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10,
                         Ttech=10)
        rich.base.Hstore = [0] * 20
        world = make_world([rich], [], player=1, turn=41)
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        self.assertTrue(
            any(hull_has_function(b.hull, FUNC_ALCHEMY, 1)
                for b in plan.builds),
            f"turn 41 with resources must build Alchemy, got "
            f"{[b.hull for b in plan.builds]}",
        )

        # Short of duranium at turn 41 the hub does not build Merlin, but it
        # also does not idle: the allowed early freighter keeps the slot.
        from vgap_bot.military import is_early_freighter

        poor = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=100, Mmined=5000, temp=50)
        poor.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10,
                         Ttech=10)
        poor.base.Hstore = [0] * 20
        world = make_world([poor], [], player=1, turn=41)
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        self.assertFalse(any(b.hull == 105 for b in plan.builds))
        self.assertTrue(plan.builds, "the hub must not idle waiting for Merlin")
        self.assertTrue(
            all(is_early_freighter(b.hull, 1) for b in plan.builds),
            [b.hull for b in plan.builds],
        )

    def test_large_freighter_never_gets_the_scout_drive(self):
        # A 1200 kt hold is the logistics loop: the drive comes from the
        # transport role even if the plan called the hull a colonizer.
        engine, note = _scout_drive(HULLS[17], 10, role="colonizer")
        self.assertEqual(engine, 9)
        self.assertIn("transport", note)
        # A small hold keeps the Quantum Drive 7 scout sweet spot.
        engine, note = _scout_drive(HULLS[15], 10, role="colonizer")
        self.assertEqual(engine, 7)
        self.assertIn("colonizer", note)

    def test_medium_freighter_waits_for_transwarp(self):
        # Hull 16 (200 kt) is transport-class: at Etech 7 it is deferred
        # with a reason, at Etech 10 it gets engine 9.
        engine, note = _scout_drive(HULLS[16], 7, role="colonizer")
        self.assertEqual(engine, 0)
        self.assertIn("deferred", note)
        self.assertIn("engine tech 10", note)
        engine, note = _scout_drive(HULLS[16], 10, role="colonizer")
        self.assertEqual(engine, 9)
        self.assertIn("transport", note)

    def test_alchemy_hub_builds_allowed_freighter_when_merlin_is_unaffordable(self):
        # Early phase: Merlin is short on duranium, but the hub must not
        # freeze -- it builds the allowed colonisation freighter instead of
        # saving forever.
        from vgap_bot.military import is_early_freighter

        home = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=100, Mmined=5000, temp=50)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10,
                         Ttech=10)
        home.base.Hstore = [0] * 20
        home.base.Estore = [10] + [0] * 9
        home.base.Bstore = [0, 8] + [0] * 8
        world = make_world([home], [], player=1)
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        goal = alchemy_goal(world)
        self.assertIsNotNone(goal)
        economy = plan_economy(world, alchemy=goal)
        plan = plan_military(world, economy, alchemy=goal)
        self.assertTrue(plan.builds, "the hub must not idle waiting for Merlin")
        build = plan.builds[0]
        self.assertNotEqual(build.hull, 105)
        self.assertTrue(is_early_freighter(build.hull, 1), build.hull)
        self.assertTrue(build.order_hull)

    def test_hub_builds_allowed_freighter_instead_of_merlin_parts(self):
        # Early phase: with no phase obligation and Merlin unpayable the hub
        # does not buy Merlin parts, but it also does not idle: the allowed
        # early freighter keeps the base slot.
        from vgap_bot.military import is_early_freighter

        home = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=100, Mmined=5000, temp=50)
        home.base = make_base(5, Etech=1, Htech=1, Wtech=10, Ttech=10)
        home.base.Hstore = [0] * 20
        world = make_world([home], [], player=1)
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        goal = alchemy_goal(world)
        self.assertIsNotNone(goal)
        economy = plan_economy(world, alchemy=goal)
        plan = plan_military(world, economy, alchemy=goal)
        self.assertTrue(plan.builds, "the hub must not idle waiting for Merlin")
        self.assertFalse(any(build.hull == 105 for build in plan.builds))
        self.assertTrue(
            all(is_early_freighter(build.hull, 1) for build in plan.builds),
            [build.hull for build in plan.builds],
        )
        # No speculative Merlin engine/beam is bought or stored.
        self.assertFalse(any(build.engine >= 7 for build in plan.builds))
        self.assertFalse(any(build.beam >= 3 for build in plan.builds))

    def test_only_the_hub_orders_the_alchemy_hull(self):
        # Two bases at Htech 10 and no alchemy ship: without the hub limit
        # both order a Merlin in the same turn.
        from vgap_bot.hullfunc import FUNC_ALCHEMY
        from vgap_bot.military import _alchemy_hub, hull_has_function

        home = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=5000, Mmined=5000, temp=50)
        home.base = make_base(5, Etech=10, Htech=10, Wtech=10, Ttech=10)
        home.base.Hstore = [0] * 20
        far = make_planet(Id=7, owner=1, colonists=20000, supplies=4000,
                          credits=40000, Nmined=5000, Tmined=5000,
                          Dmined=5000, Mmined=5000, temp=50)
        far.base = make_base(7, Etech=10, Htech=10, Wtech=10, Ttech=10)
        far.base.Hstore = [0] * 20
        world = make_world([home, far], [], player=1)
        world.planets[5].position = (100, 100)
        world.planets[7].position = (3000, 3000)
        world.map.planet_positions = {5: (100, 100), 7: (3000, 3000)}
        builds = plan_builds(
            world, None, FleetComposition(), max_builds=2
        )
        alchemy = [
            build
            for build in builds
            if hull_has_function(build.hull, FUNC_ALCHEMY, 1)
        ]
        self.assertEqual(len(alchemy), 1, [b.hull for b in builds])
        self.assertEqual(alchemy[0].planet_id, _alchemy_hub(world).id)

    def test_alchemy_present_suppresses_the_imperative(self):
        from vgap_bot.hullfunc import FUNC_ALCHEMY
        from vgap_bot.military import hull_has_function

        home = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=5000, Mmined=5000, temp=50)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10,
                         Ttech=10)
        existing = next(
            hull_id for hull_id, spec in HULLS.items()
            if hull_has_function(hull_id, FUNC_ALCHEMY, 1)
        )
        ship = make_ship(1, hull=existing, xShip=100, yShip=100, eleN=100)
        world = make_world([home], [ship], player=1)
        world.planets[5].position = (100, 100)
        world.map.planet_positions = {5: (100, 100)}
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        self.assertFalse(
            any(hull_has_function(b.hull, FUNC_ALCHEMY, 1)
                for b in plan.builds)
        )

    def test_tech_upgrade_and_build_share_the_turn(self):
        # P4: Etech 7 is bought only together with the Outrider build that
        # needs it; the tech cost is charged before the build is priced.
        home = make_planet(Id=5, owner=1, colonists=20000, supplies=5000,
                           credits=50000, Nmined=5000, Tmined=5000,
                           Dmined=5000, Mmined=5000, temp=50)
        home.base = Base(baseID=5, pNum=1, Etech=1, Htech=10, Wtech=10,
                         Ttech=10)
        positions = {5: (1000, 1000)}
        for index in range(6):
            positions[10 + index] = (1200 + index * 50, 1000)
        others = []
        for planet_id in range(10, 16):
            other = make_planet(Id=planet_id, pNum=0, temp=50)
            other.position = positions[planet_id]
            others.append(other)
        world = make_world(
            [home] + others,
            [make_ship(2, hull=105, xShip=1000, yShip=1000, eleN=100)],
            target_positions=positions,
        )
        world.planets[5].position = (1000, 1000)
        world.bases[5] = home.base
        world.map.planet_positions = positions
        from vgap_bot.military import first_wave_need
        self.assertGreater(first_wave_need(world), 0)
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        self.assertEqual(economy.bases[0].tech.get(0x29), 7)
        wave = next((b for b in plan.builds if "first wave" in b.reason), None)
        self.assertIsNotNone(wave, [b.reason for b in plan.builds])
        self.assertEqual(wave.hull, 1)
        self.assertEqual(wave.engine, 7)
        # The planet's cargo order pays tech first; the build is priced
        # against what is left (no free hull materialized).
        declared = economy.planet(5).cargo.get(CARGO_CREDITS, home.credits)
        self.assertLess(declared, home.credits)

    def test_arrived_carrier_on_fumes_unloads_instead_of_refuelling(self):
        # FIX-107: a coloniser reaches its planet with 2 kt left; the
        # allocator's nearly-dry refuel step used to claim it and the
        # colony gate refused it, so it sat with its colonists forever.
        home = make_planet(Id=5, owner=1, colonists=5000, supplies=2000,
                           credits=3000, Nmined=500)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10)
        target = make_planet(Id=17, pNum=0, temp=50)
        ship = make_ship(1, hull=17, xShip=300, yShip=300, eleN=2, col=1)
        world = make_world(
            [home, target], [ship],
            target_positions={5: (100, 100), 17: (300, 300)},
        )
        world.planets[5].position = (100, 100)
        world.planets[17].position = (300, 300)
        economy = plan_economy(world)
        plan = plan_military(world, economy)
        task = next(t for t in plan.tasks if t.ship_id == 1)
        self.assertEqual(task.unload.get("Col"), 1)
        self.assertEqual(task.load.get(0x10), 0)

    def test_colonists_are_not_unloaded_at_home(self):
        target = make_planet(Id=17, pNum=0, temp=50)
        home = make_planet(Id=5, owner=1)
        ship = make_ship(1, hull=17, xShip=100, yShip=100, eleN=600, col=100)
        world = make_world(
            [target, home],
            [ship],
            target_positions={17: (300, 300), 5: (100, 100)},
        )
        world.planets[17].position = (300, 300)
        economy = plan_economy(world)
        for ship_plan in economy.ships:
            if ship_plan.ship_id == 1:
                self.assertNotIn("Col", ship_plan.unload)


class AtomicTechP4Tests(unittest.TestCase):
    """P4: tech is bought only together with a build that actually uses it."""

    def _world(
        self, *, temp: int = 50, natives: int = 0, species: int = 1,
        scouts: int = 6, alchemy_ship: bool = False, targets: int = 0,
    ) -> World:
        home = make_planet(
            Id=5, owner=1, colonists=20000, supplies=5000, credits=50000,
            Nmined=5000, Tmined=5000, Dmined=5000, Mmined=5000,
            temp=temp, natives=natives,
        )
        home.planet.nrace = species
        home.position = (1000, 1000)
        home.base = make_base(5, Etech=1, Htech=1, Wtech=1, Ttech=1)
        home.base.Hstore = [0] * 20
        home.base.Estore = [0] * 10
        home.base.Bstore = [0] * 10
        home.base.Tstore = [0] * 10
        fleet: list[Ship] = []
        if alchemy_ship:
            fleet.append(
                make_ship(2, hull=105, xShip=1000, yShip=1000, eleN=100)
            )
        fleet.extend(
            make_ship(10 + i, hull=1, xShip=1000, yShip=1000, eleN=100)
            for i in range(scouts)
        )
        positions = {5: (1000, 1000)}
        world = make_world([home], fleet, target_positions=positions)
        for i in range(targets):
            planet = make_planet(Id=30 + i, pNum=0, temp=50)
            positions[planet.id] = (1200 + i * 50, 1000)
            world.planets[planet.id] = planet
        world.map.planet_positions = positions
        return world

    def _plan(self, world: World, cargo: int, *, freighter=None):
        economy = plan_economy(world)
        economy.planet(5).cargo[CARGO_CREDITS] = cargo
        expansion = ExpansionPlan(freighter=freighter)
        with mock.patch(
            "vgap_bot.military.expansion_rules.plan_expansion",
            return_value=expansion,
        ):
            plan = plan_military(world, economy)
        return economy, plan

    def test_freighter_buys_hull_and_engine_tech_atomically(self):
        # hull16 needs Htech 3, engine9 needs Etech 10: both are bought in
        # the same turn as the freighter, charged once from the stock.
        world = self._world()
        need = FreighterNeed(
            cargo=200, base_planet_id=5, target_planet_id=17,
            reason="no freighter", role="transport",
        )
        economy, plan = self._plan(world, 10_000, freighter=need)
        self.assertEqual(economy.bases[0].tech, {0x29: 10, 0x2A: 3})
        freight = next(b for b in plan.builds if b.hull == 16)
        self.assertTrue(freight.order_hull)
        self.assertEqual(freight.engine, 9)
        # Single Etech charge: 1->10, not 1->7 + 1->10.
        charged = 10_000 - economy.planet(5).cargo[CARGO_CREDITS]
        self.assertEqual(
            charged, _tech_cost(1, 10) + _tech_cost(1, 3)
        )
        self.assertNotEqual(
            charged, _tech_cost(1, 7) + _tech_cost(1, 10)
        )

    def test_freighter_without_enough_credits_defers_transwarp(self):
        # Tech + Transwarp engine + hull together must fit.  With only 5000 mc
        # the 4800 mc of Etech 10 plus the hull do not, so the E10 drive is
        # never bought for the requested freighter.  A transport without its
        # engine-10 drive is not built on a cheap/starting drive either: the
        # plan keeps a deferred HullBuild record with the reason instead.
        world = self._world()
        need = FreighterNeed(
            cargo=200, base_planet_id=5, target_planet_id=17,
            reason="no freighter", role="transport",
        )
        economy, plan = self._plan(world, 5000, freighter=need)
        self.assertNotIn(0x29, economy.bases[0].tech)
        # A deferred HullBuild is a record, not an order: no freighter
        # command at all (neither Transwarp nor a cheap drive).
        self.assertFalse(any(b.hull == 16 and b.order_hull for b in plan.builds))
        deferred = [
            b for b in plan.builds if b.hull == 16 and not b.order_hull
        ]
        self.assertEqual(len(deferred), 1, plan.builds)
        self.assertEqual(deferred[0].engine, 0)
        self.assertIn("engine tech 10 is not available", deferred[0].reason)
        # No tech and no credits are spent on a hull that is not ordered.
        self.assertEqual(economy.planet(5).cargo[CARGO_CREDITS], 5000)

    def test_first_wave_and_freighter_do_not_double_charge_etech(self):
        # Both phases are pending; the first wave wins the slot and pays
        # Etech 1->7 exactly once (never 7 then 10 from the same stock).
        world = self._world(scouts=0, targets=6)
        need = FreighterNeed(
            cargo=200, base_planet_id=5, target_planet_id=17,
            reason="no freighter", role="transport",
        )
        economy, plan = self._plan(world, 10_000, freighter=need)
        self.assertEqual(economy.bases[0].tech, {0x29: 7})
        self.assertEqual(
            10_000 - economy.planet(5).cargo[CARGO_CREDITS],
            _tech_cost(1, 7),
        )
        self.assertTrue(any(b.hull == 1 for b in plan.builds))

    def test_terraformer_buys_hull_tech_atomically(self):
        # Extreme cold + rich natives on an owned world: Bohemian (Htech 3)
        # is built and the exact 300 mc hull tech is charged once.
        world = self._world(temp=11, natives=82996, alchemy_ship=True)
        economy, plan = self._plan(world, 10_000)
        self.assertEqual(economy.bases[0].tech, {0x2A: 3})
        terra = next(b for b in plan.builds if b.hull == 3)
        self.assertTrue(terra.order_hull)
        self.assertEqual(
            10_000 - economy.planet(5).cargo[CARGO_CREDITS],
            _tech_cost(1, 3),
        )

    def test_terraformer_without_enough_credits_buys_no_tech(self):
        world = self._world(temp=11, natives=82996, alchemy_ship=True)
        economy, plan = self._plan(world, 100)
        self.assertEqual(economy.bases[0].tech, {})
        self.assertFalse(any(b.hull == 3 for b in plan.builds))
        self.assertEqual(economy.planet(5).cargo[CARGO_CREDITS], 100)

    def test_alchemy_hub_turn_one_buys_no_merlin_parts_or_tech(self):
        # Turn 1, first wave unfinished: the hub waits for phase 1 instead
        # of speculatively buying Merlin engines/beams or Htech 10.
        world = self._world(scouts=0, targets=6)
        goal = alchemy_goal(world)
        self.assertIsNotNone(goal)
        economy = plan_economy(world, alchemy=goal)
        economy.planet(5).cargo[CARGO_CREDITS] = 50_000
        plan = plan_military(world, economy, alchemy=goal)
        # The only tech bought is Etech 7 for the phase-1 scout; no Merlin
        # hull tech (Htech 10) and no speculative parts.
        self.assertEqual(economy.bases[0].tech, {0x29: 7})
        self.assertFalse(
            any(b.hull == 105 or "Merlin" in b.reason for b in plan.builds)
        )
        # Only the phase-1 scout's engine7 is stored, never Merlin parts.
        self.assertTrue(all(b.hull == 1 for b in plan.builds))
        self.assertFalse(
            any(b.engine >= 10 or b.beam >= 8 for b in plan.builds)
        )


# ---------------------------------------------------------------------------
# The built-in ship list against the canonical DAT assets
# ---------------------------------------------------------------------------
@unittest.skipUnless(
    TRUEHULL.exists() and HULLSPEC.exists(),
    "ship-list assets not available",
)
class GameDataTests(unittest.TestCase):
    def test_builtin_tables_match_asset_dat_files(self):
        from vgap_host.turnlog import read_hullspec, read_truehull

        truehull = read_truehull(TRUEHULL)
        for race, hulls in RACE_HULLS.items():
            self.assertEqual(
                tuple(h for h in truehull[race - 1] if h), hulls, race
            )

        specs = read_hullspec(HULLSPEC)
        for hull_id, hull in HULLS.items():
            dat = specs[hull_id]
            self.assertEqual(
                (
                    hull.tech,
                    hull.cost,
                    hull.ele_t,
                    hull.ele_d,
                    hull.ele_m,
                    hull.engines,
                ),
                (
                    dat["tech"],
                    dat["cost"],
                    dat["T"],
                    dat["D"],
                    dat["M"],
                    dat["engines"],
                ),
                hull_id,
            )


# ---------------------------------------------------------------------------
# Integration: ten turns in a PHost sandbox
# ---------------------------------------------------------------------------
@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
class SandboxMilitaryTests(unittest.TestCase):
    TURNS = 10

    def test_military_builds_and_tasks_over_ten_turns(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_mil_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            bot = PlayerBot()

            builds = []
            tasks = 0
            new_ships: list[int] = []
            turn_numbers: list[int] = []
            for _ in range(self.TURNS):
                rst = parse_rst(sandbox / "player1.rst")
                turn_numbers.append(rst.general.turn)
                before = {ship.ID for ship in rst.ships}
                plan = bot.plan(rst)
                builds.extend(plan.military.builds)
                tasks += len(plan.military.tasks)

                trn = trn_from_rst(rst, include_commands=False)
                trn.commands = plan.commands
                write_trn(
                    sandbox / "player1.trn",
                    trn,
                    share_ids=False,
                    fizz_path=FIZZ,
                )
                engine.run_turn()

                log = (sandbox / "host.log").read_text(errors="replace")
                self.assertNotIn("hacked", log.lower())
                self.assertNotIn("Red Alert", log)
                self.assertNotIn("Turn ignored", log)

                after_rst = parse_rst(sandbox / "player1.rst")
                new_ships.extend(
                    ship.hull
                    for ship in after_rst.ships
                    if ship.ID not in before
                )

            final = parse_rst(sandbox / "player1.rst")
            print(
                f"\n  military sandbox: turns {turn_numbers[0]}.."
                f"{final.general.turn}, planned builds {len(builds)}, "
                f"new hulls {new_ships}, tasks {tasks}"
            )

            self.assertEqual(
                final.general.turn, turn_numbers[0] + self.TURNS
            )
            self.assertGreaterEqual(tasks, 1)
            # P4: builds are phase-driven only -- first-wave scouts and the
            # concrete freighter mission.  No speculative Merlin parts and
            # no unrelated warships bought with accumulated stock.
            self.assertTrue(
                all(
                    b.hull in (1, 15, 16, 17, 105)
                    for b in builds
                    if b.hull in HULLS
                ),
                f"unexpected builds: {[b.hull for b in builds]}",
            )
            self.assertFalse(
                any(b.engine >= 10 and b.hull != 105 for b in builds)
            )
            final_bases = list(final.bases)
            self.assertTrue(final_bases, "base disappeared")
            # Htech 3 (hull16) and Etech 10 (engine9) are bought atomically
            # with the freighter builds, never speculatively ahead of them.
            self.assertEqual(final_bases[0].Htech, 3)
            self.assertEqual(final_bases[0].Etech, 10)


@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
class SandboxAllRacesTests(unittest.TestCase):
    """Races 2..11 play three turns together against PHost (E1-E3)."""

    # Five turns: the Lizards now scout/expand for the first turns
    # (FIX-107) and the first Hisss tasks appear on turn 4 (seed 123).
    TURNS = 5
    RACES = tuple(range(2, 12))

    def test_ten_races_build_move_and_hiss(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_all_races_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            bot = PlayerBot()

            planned = 0
            saved = 0
            moved = 0
            fueled = 0
            warp_one = 0
            hisss_dry = 0
            idle = 0
            for _ in range(self.TURNS):
                before: dict[int, dict[int, tuple[int, int]]] = {}
                for race in self.RACES:
                    rst = parse_rst(sandbox / f"player{race}.rst")
                    before[race] = {
                        ship.ID: (ship.xShip, ship.yShip)
                        for ship in rst.ships
                        if ship.pNum == race
                    }
                    plan = bot.plan(rst)
                    self.assertTrue(
                        plan.military.builds or alchemy_goal(plan.world),
                        f"race {race} skipped a base turn",
                    )
                    if not plan.military.builds and alchemy_goal(plan.world):
                        saved += 1
                    planned += len(plan.military.builds)

                    # Movement invariants from the expert rules: no warp 1,
                    # no Hisss without fuel, no idle ship in space.
                    mission: dict[int, int] = {}
                    speed: dict[int, int] = {}
                    for command in plan.commands:
                        if command.code == 0x04:
                            mission[command.target_id] = command.params[0]
                        elif command.code == 0x02:
                            speed[command.target_id] = command.params[0]
                    race_warp_one = 0
                    race_hisss_dry = 0
                    race_idle = 0
                    for ship in rst.ships:
                        if ship.pNum != race:
                            continue
                        current_speed = speed.get(ship.ID, 0)
                        current_mission = mission.get(ship.ID, 0)
                        if current_speed == 1:
                            race_warp_one += 1
                        if current_mission == 9 and ship.eleN < 1:
                            race_hisss_dry += 1
                        at_home = plan.world.own_planet_at(
                            (ship.xShip, ship.yShip)
                        )
                        busy = ship.tow or ship.mission in (
                            MISSION_COLONIZE,
                            MISSION_TOW,
                            MISSION_SPECIAL,
                            MISSION_CLOAK,
                        )
                        if at_home is None and ship.eleN > 0 and not busy:
                            if current_mission == 0 and current_speed == 0:
                                race_idle += 1
                    warp_one += race_warp_one
                    hisss_dry += race_hisss_dry
                    idle += race_idle
                    self.assertEqual(
                        race_warp_one, 0, f"race {race} ordered warp 1"
                    )
                    self.assertEqual(
                        race_hisss_dry,
                        0,
                        f"race {race} ordered Hisss without fuel",
                    )
                    self.assertEqual(
                        race_idle,
                        0,
                        f"race {race} left a fuelled ship idle",
                    )
                    trn = trn_from_rst(rst, include_commands=False)
                    trn.commands = plan.commands
                    write_trn(
                        sandbox / f"player{race}.trn",
                        trn,
                        share_ids=False,
                        fizz_path=FIZZ,
                    )
                engine.run_turn()
                log = (sandbox / "host.log").read_text(errors="replace")
                self.assertNotIn("Red Alert", log)
                self.assertNotIn("Turn ignored", log)
                self.assertNotIn("Invalid ship build", log)
                for race in self.RACES:
                    after = parse_rst(sandbox / f"player{race}.rst")
                    own = {
                        ship.ID: ship
                        for ship in after.ships
                        if ship.pNum == race
                    }
                    moved += sum(
                        1
                        for ship_id, position in before[race].items()
                        if ship_id in own
                        and (own[ship_id].xShip, own[ship_id].yShip)
                        != position
                    )
                    fueled += sum(
                        1 for ship in own.values() if ship.eleN > 0
                    )

            final = parse_rst(sandbox / "player2.rst")
            hisss = sum(
                1
                for ship in final.ships
                if ship.pNum == 2 and ship.mission == MISSION_SPECIAL
            )
            print(
                f"\n  all-races sandbox: builds {planned}, "
                f"imperative saves {saved}, "
                f"ships moved {moved}, ships with fuel {fueled}, "
                f"Lizard Hisss {hisss}"
            )
            # Every race-turn either ordered something or deliberately
            # saved the hub for the alchemy hull.
            self.assertEqual(planned + saved, self.TURNS * len(self.RACES))
            self.assertGreater(moved, 0)
            self.assertGreater(fueled, 0)
            # The Lizard racial mission must be in use; the exact number
            # depends on how many warships the empire owns this turn.
            self.assertGreaterEqual(hisss, 1)


class ExpansionCreditHaulTests(unittest.TestCase):
    """A returning logistics freighter brings colony credits to the base."""

    def test_recall_carries_colony_credits_in_paired_orders(self):
        home = make_planet(Id=1, owner=1, credits=0)
        colony = make_planet(Id=2, owner=1, credits=5000)
        ship = make_ship(10, hull=16, eleN=200, xShip=200, yShip=100)
        world = make_world(
            [home, colony],
            [ship],
            target_positions={1: (100, 100), 2: (200, 100)},
        )
        recall = RecallOrder(
            ship_id=10,
            home_planet_id=1,
            waypoint=(100, 100),
            distance=50,
            warp=7,
            load_planet_id=2,
            load={SHIP_CARGO_CREDITS: 4500},
            planet_load={PLANET_CARGO_CREDITS: 500},
            reason="logistics: freighter #10 returns to #1 for the next run",
        )
        tasks = expansion_tasks(
            world, ExpansionPlan(recalls=[recall]), EconomyPlan()
        )
        task = next(t for t in tasks if t.ship_id == 10)
        self.assertEqual(task.load[SHIP_CARGO_CREDITS], 4500)
        self.assertEqual(task.planet_load[PLANET_CARGO_CREDITS], 500)
        codes = [command.code for command in task_commands(tasks)]
        self.assertIn(SHIP_CARGO_CREDITS, codes)
        self.assertIn(PLANET_CARGO_CREDITS, codes)


class CreditHaulTests(unittest.TestCase):
    """Surplus colony credits are carried to the base that spends them."""

    def test_credit_haul_loads_with_paired_orders(self):
        base = make_planet(Id=1, owner=1, credits=100)
        base.base = make_base(1)
        rich = make_planet(Id=2, owner=1, credits=10_000)
        # Full tank: the 100 ly leg must be payable at the turn-minimal
        # warp (fuel policy: no turn-increasing slowdown).
        ship = make_ship(7, hull=17, eleN=600, xShip=200, yShip=100)
        world = make_world(
            [base, rich],
            [ship],
            target_positions={1: (100, 100), 2: (200, 100)},
        )
        economy = EconomyPlan(
            supply=[Cargo(planet_id=2, credits=9500)],
            demand=[Cargo(planet_id=1, credits=900)],
        )
        tasks = credit_haul_tasks(world, [], economy)
        task = next(item for item in tasks if item.ship_id == 7)
        self.assertEqual(task.load[SHIP_CARGO_CREDITS], 900)
        self.assertEqual(task.planet_load[PLANET_CARGO_CREDITS], 9100)
        self.assertEqual(task.waypoint, (100, 100))
        self.assertEqual(task.target_id, 1)
        self.assertIn("credit haul", task.reason)
        codes = [command.code for command in task_commands(tasks)]
        self.assertIn(SHIP_CARGO_CREDITS, codes)
        self.assertIn(PLANET_CARGO_CREDITS, codes)

    def test_credit_drop_at_the_base(self):
        base = make_planet(Id=1, owner=1, credits=1000)
        base.base = make_base(1)
        ship = make_ship(7, hull=17, xShip=100, yShip=100, cash=500)
        world = make_world(
            [base], [ship], target_positions={1: (100, 100)}
        )
        tasks = credit_haul_tasks(world, [], EconomyPlan())
        task = next(item for item in tasks if item.ship_id == 7)
        self.assertEqual(task.load[SHIP_CARGO_CREDITS], 0)
        self.assertEqual(task.planet_load[PLANET_CARGO_CREDITS], 1500)
        self.assertEqual(task.speed, 0)
        self.assertIn("credit drop", task.reason)

    def test_no_haul_below_the_minimum(self):
        base = make_planet(Id=1, owner=1, credits=0)
        base.base = make_base(1)
        rich = make_planet(Id=2, owner=1, credits=600)
        ship = make_ship(7, hull=17, eleN=200, xShip=200, yShip=100)
        world = make_world(
            [base, rich],
            [ship],
            target_positions={1: (100, 100), 2: (200, 100)},
        )
        economy = EconomyPlan(
            supply=[Cargo(planet_id=2, credits=CREDIT_HAUL_MIN - 1)],
            demand=[Cargo(planet_id=1, credits=BASE_COST_CREDITS)],
        )
        tasks = credit_haul_tasks(world, [], economy)
        self.assertFalse(any(item.ship_id == 7 for item in tasks))


class TaskLedgerWiringTests(unittest.TestCase):
    """T3: the TaskLedger/ShipIntent gate in the military pipeline."""

    @staticmethod
    def _task(
        ship_id: int = 1,
        role: str = "scout",
        mission: int = MISSION_EXPLORE,
        waypoint=(200, 100),
        target_id: int = 0,
        speed: int = 5,
        reason: str = "task",
        **kwargs,
    ) -> ShipTask:
        return ShipTask(
            ship_id=ship_id,
            role=role,
            mission=mission,
            waypoint=waypoint,
            target_id=target_id,
            enemy=kwargs.pop("enemy", 0),
            speed=speed,
            reason=reason,
            **kwargs,
        )

    def test_ship_task_identity_fields_are_optional(self):
        # The old positional call keeps working: the two new fields are at
        # the end and have defaults.
        legacy = ShipTask(
            1, "scout", MISSION_EXPLORE, (120, 100), 0, 0, 5, "go"
        )
        self.assertEqual((legacy.task_id, legacy.owner), ("", ""))
        labeled = replace(legacy, task_id="T1-1-0001", owner="scout")
        self.assertEqual(labeled.task_id, "T1-1-0001")
        self.assertEqual(labeled.owner, "scout")
        self.assertEqual(labeled.mission, MISSION_EXPLORE)

    def test_dedupe_without_ledger_keeps_the_last_winner(self):
        combat = self._task(
            role="defender",
            mission=MISSION_KILL,
            waypoint=None,
            target_id=100,
            speed=0,
            reason="combat hold",
            enemy=2,
        )
        idle = self._task(role="scout", reason="idle move")
        self.assertIs(_dedupe_tasks([combat, idle])[0], idle)

    def test_dedupe_shadow_keeps_the_old_winner_and_claims_it(self):
        combat = self._task(
            role="defender",
            mission=MISSION_KILL,
            waypoint=None,
            target_id=100,
            speed=0,
            reason="combat hold",
        )
        idle = self._task(role="scout", reason="idle move")
        ledger = TaskLedger(mode="shadow", turn=7)
        result = _dedupe_tasks([combat, idle], ledger=ledger)
        self.assertEqual(result[0].mission, MISSION_EXPLORE)
        self.assertTrue(result[0].task_id)
        self.assertEqual(result[0].task_id, ledger.ships[1].task_id)
        self.assertTrue(
            any(event["event"] == "contended" for event in ledger.events)
        )

    def test_arbitration_owner_priority_only_in_enforce(self):
        # Equal command rank: the old rule keeps the later task, the owner
        # table in enforce prefers the combat hull.
        warship = self._task(
            role="warship",
            assigned_role="defender",
            mission=MISSION_SPECIAL,
            waypoint=None,
            target_id=5,
            speed=0,
            reason="defend the planet",
        )
        idle = self._task(role="scout", reason="idle move")
        plain, _ = _arbitrate_tasks([warship, idle])
        shadow, _ = _arbitrate_tasks(
            [warship, idle], ledger=TaskLedger(mode="shadow", turn=3)
        )
        enforce, _ = _arbitrate_tasks(
            [warship, idle], ledger=TaskLedger(mode="enforce", turn=3)
        )
        self.assertIs(plain[0], idle)
        self.assertIs(shadow[0], idle)
        self.assertIs(enforce[0], warship)
        # Same rule for the documented Hissssss exception: old rank keeps
        # cargo, the owner table prefers the hisser.
        hiss = self._task(
            role="hisser",
            mission=MISSION_SPECIAL,
            waypoint=None,
            target_id=1,
            speed=0,
            reason="hiss the planet",
        )
        cargo = self._task(
            role="logistics",
            mission=MISSION_EXPLORE,
            load={SHIP_CARGO_CREDITS: 100},
            reason="haul cargo",
        )
        shadow, _ = _arbitrate_tasks(
            [hiss, cargo], ledger=TaskLedger(mode="shadow", turn=3)
        )
        enforce, _ = _arbitrate_tasks(
            [hiss, cargo], ledger=TaskLedger(mode="enforce", turn=3)
        )
        self.assertEqual(shadow[0].mission, cargo.mission)
        self.assertEqual(enforce[0].mission, MISSION_SPECIAL)

        def commands(ledger=None):
            return [
                (command.code, command.target_id, command.payload)
                for command in task_commands(
                    [warship, idle], turn=3, race=1, ledger=ledger
                )
            ]

        self.assertEqual(commands(), commands(TaskLedger(mode="shadow", turn=3)))

    def test_fuel_short_is_report_only_and_still_visible(self):
        world = make_world(ships=[make_ship(1, hull=2, eleN=1)])
        world.turn = 5
        task = self._task(waypoint=(3000, 3000), speed=9, reason="far leg")
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(
            ship_id=1,
            task_id="T5-1-0001",
            owner="scout",
            fuel=FuelBudget(out=100, on_board=1),
        )
        result = _enforce_fuel_budget(world, [task], ledger)[0]
        # Report-only: the command keeps its warp and waypoint.
        self.assertEqual(result.speed, 9)
        self.assertEqual(result.waypoint, (3000, 3000))
        # The intent budget is refreshed, so the real short is still seen.
        self.assertTrue(ledger.ships[1].fuel.hard_short)
        self.assertTrue(
            [
                problem
                for problem in ledger.verify([])
                if problem["invariant"] == "I4"
                and problem["ship"] == 1
            ]
        )

    def test_plan_military_keeps_violations_for_the_turn_summary(self):
        world = make_world(ships=[make_ship(1, hull=17, eleN=50)])
        plan = plan_military(
            world, settings=MilitarySettings(intent_mode="shadow")
        )
        ledger = plan.ledger
        self.assertIsNotNone(ledger)
        problems = ledger.violations()
        self.assertTrue(problems)
        # The verify problem is not written a second time when reconcile
        # already recorded the same (turn, ship, event).
        self.assertEqual(
            len(
                [
                    entry
                    for entry in ledger.events
                    if entry.get("event") == "hold_unjustified"
                    and entry.get("ship") == 1
                    and entry.get("turn") == world.turn
                ]
            ),
            1,
        )
        self.assertEqual(ledger.drain_violations(), problems)
        self.assertEqual(ledger.drain_violations(), [])

    def test_enforce_cancels_a_split_tanker_pair(self):
        world = make_world(
            ships=[
                make_ship(1, hull=17, eleN=100),
                make_ship(2, hull=17, eleN=0),
            ]
        )
        world.turn = 5
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T5-1-0001", owner="tanker",
            pair_id="P5-1-2", pair_role="giver",
        )
        ledger.ships[2] = ShipIntent(
            ship_id=2, task_id="T5-2-0002", owner="tanker",
            pair_id="P5-1-2", pair_role="receiver",
        )
        # The receiver half is gone for good: the pair is really split
        # (a live intent without a task is "waiting", not a split).
        ledger.ships[2].status = "released"
        giver = self._task(
            ship_id=1,
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=2,
            speed=0,
            fuel_give=60,
            owner="tanker",
            pair_id="P5-1-2",
            pair_role="giver",
            reason="give fuel",
        )
        result = ledger.reconcile(
            world,
            [giver],
            facts_of=lambda task: _ledger_facts(world, task, ledger),
            turn=5,
        )
        # The first incomplete turn is a pending split: keep the half and
        # arm its deadline (pair_grace) instead of cancelling at once.
        self.assertEqual([task.ship_id for task in result], [1])
        self.assertEqual(ledger.ships[1].event, "pair_split")
        self.assertGreater(ledger.ships[1].deadline_turn, 0)
        result = ledger.reconcile(
            world,
            [giver],
            facts_of=lambda task: _ledger_facts(world, task, ledger),
            turn=6,
        )
        # After the grace both halves are cancelled together.
        self.assertEqual(result, [])
        self.assertEqual(ledger.ships[1].status, "released")
        self.assertEqual(ledger.ships[2].status, "released")

    def test_dedupe_enforce_prefers_stationary_combat_over_moving_idle(self):
        combat = self._task(
            role="warship",
            assigned_role="attacker",
            mission=MISSION_KILL,
            waypoint=None,
            target_id=100,
            speed=0,
            reason="combat hold",
        )
        idle = self._task(role="scout", reason="idle move")
        ledger = TaskLedger(mode="enforce", turn=7)
        result = _dedupe_tasks([combat, idle], ledger=ledger)
        self.assertEqual(result[0].mission, MISSION_KILL)
        self.assertEqual(result[0].owner, "combat")

    def test_dedupe_enforce_prefers_hisser_over_cargo(self):
        hiss = self._task(
            role="hisser",
            mission=MISSION_SPECIAL,
            waypoint=None,
            target_id=1,
            speed=0,
            reason="hiss the planet",
        )
        cargo = self._task(
            role="logistics",
            mission=MISSION_EXPLORE,
            load={SHIP_CARGO_CREDITS: 100},
            reason="haul cargo",
        )
        # Cargo is last, so the old last-wins rule would keep it.
        ledger = TaskLedger(mode="enforce", turn=7)
        result = _dedupe_tasks([hiss, cargo], ledger=ledger)
        self.assertEqual(result[0].mission, MISSION_SPECIAL)
        self.assertEqual(result[0].owner, "hiss")

    def test_dedupe_enforce_never_overwrites_a_pair_or_tow(self):
        tanker = self._task(
            ship_id=1,
            role="logistics",
            mission=MISSION_GATHER_FUEL,
            target_id=2,
            fuel_give=20,
            owner="tanker",
            reason="tanker delivery",
        )
        idle = self._task(ship_id=1, role="scout", reason="idle move")
        tow = self._task(
            ship_id=2,
            role="logistics",
            mission=MISSION_TOW,
            tow=3,
            owner="tow",
            reason="tow the weak ship",
        )
        idle2 = self._task(ship_id=2, role="scout", reason="idle move")
        ledger = TaskLedger(mode="enforce", turn=7)
        result = _dedupe_tasks([tanker, idle, tow, idle2], ledger=ledger)
        self.assertEqual(result[0].owner, "tanker")
        self.assertEqual(result[1].owner, "tow")

    def test_task_fuel_budget_follows_the_reserve_formula(self):
        world = make_world(
            planets=[make_planet(100, owner=2, Nmined=50)],
            ships=[make_ship(1, hull=2, eleN=100)],
        )
        world.map.planet_positions[100] = (200, 100)
        task = self._task(
            role="attacker",
            mission=MISSION_KILL,
            target_id=100,
            enemy=2,
        )
        ship = world.ships[1].ship
        with mock.patch(
            "vgap_bot.military.fuel_usage", return_value=100
        ), mock.patch("vgap_bot.military._return_reserve", return_value=100):
            known = _task_fuel_budget(world, task, ship)
            world.planets[100] = make_planet(
                100, owner=2, Nmined=0, Nground=0
            )
            dry = _task_fuel_budget(world, task, ship)
            world.planets[100] = make_planet(100, owner=2, Nmined=200)
            rich = _task_fuel_budget(world, task, ship)
            unscouted = _task_fuel_budget(
                world, replace(task, target_id=999, waypoint=(300, 300)), ship
            )
        self.assertEqual((known.out, known.back, known.available), (100, 100, 50))
        self.assertEqual((known.reserve, known.required), (50, 150))
        self.assertEqual(known.basis, "known-surface")
        self.assertEqual((dry.available, dry.reserve, dry.required), (0, 100, 200))
        self.assertEqual(dry.basis, "dry")
        self.assertEqual((rich.available, rich.reserve, rich.required), (200, 0, 100))
        self.assertEqual(
            (unscouted.available, unscouted.reserve, unscouted.required),
            (100, 0, 100),
        )
        self.assertEqual(unscouted.basis, "unknown-optimistic")

    def test_hold_is_justified_needs_a_real_reason(self):
        world = make_world(ships=[make_ship(1, hull=2, eleN=100)])
        hold = self._task(waypoint=None, speed=0, reason="park")
        self.assertFalse(_hold_is_justified(world, hold))
        # A deadline or a defender label alone must not renew a hold forever.
        self.assertFalse(
            _hold_is_justified(world, hold, ShipIntent(ship_id=1, deadline_turn=9))
        )
        self.assertFalse(
            _hold_is_justified(
                world, replace(hold, role="defender", target_id=1)
            )
        )
        # Real payloads and pairs are justified.
        self.assertTrue(
            _hold_is_justified(world, replace(hold, load={0x0B: 10}))
        )
        self.assertTrue(
            _hold_is_justified(
                world, hold, ShipIntent(ship_id=1, pair_id="P1-1-2")
            )
        )

    def test_resolve_stall_gives_a_fuelled_hold_a_real_load(self):
        world = make_world(
            planets=[make_planet(1, owner=1, Nmined=200)],
            ships=[make_ship(1, hull=2, eleN=100)],
        )
        world.map.planet_positions[1] = (100, 100)
        hold = self._task(waypoint=None, speed=0, reason="park")
        resolved = _resolve_stall(world, hold, None)
        self.assertIsNotNone(resolved)
        self.assertTrue(resolved.load)
        self.assertEqual(resolved.load_planet, 1)
        self.assertIn("ledger:", resolved.reason)
        # At a dry own world with nowhere to go: no stationary "defence"
        # forever, the caller gets None and blocks the segment.
        dry_world = make_world(
            planets=[make_planet(2, owner=1, Nmined=0)],
            ships=[make_ship(1, hull=2, eleN=100)],
        )
        dry_world.map.planet_positions[2] = (100, 100)
        self.assertIsNone(_resolve_stall(dry_world, hold, None))
        empty = make_world(ships=[make_ship(1, hull=2, eleN=100)])
        self.assertIsNone(_resolve_stall(empty, hold, None))

    def test_resolve_stall_never_turns_a_hold_into_movement(self):
        # A low-fuel ship with a far fuel source: the old code sent it
        # one-way and it landed dry.  Loads-only returns None instead.
        source = make_planet(2, owner=1, Nmined=5000)
        world = make_world(
            [source],
            [make_ship(1, hull=2, eleN=5, xShip=100, yShip=100)],
        )
        world.map.planet_positions[2] = (2000, 2000)
        hold = self._task(waypoint=None, speed=0, reason="garrison #1")
        self.assertIsNone(_resolve_stall(world, hold, None))

    def test_a_garrison_hold_needs_a_finite_deadline(self):
        planet = make_planet(1, owner=1)
        world = make_world(
            [planet],
            [make_ship(1, hull=2, eleN=100, xShip=100, yShip=100)],
        )
        world.map.planet_positions[1] = (100, 100)
        hold = self._task(
            role="garrison", waypoint=None, speed=0, reason="garrison"
        )
        self.assertFalse(_hold_is_justified(world, hold))
        self.assertTrue(
            _hold_is_justified(
                world,
                hold,
                ShipIntent(ship_id=1, deadline_turn=world.turn + 2),
            )
        )

    def test_finalize_does_not_extend_a_blocked_deadline(self):
        world = make_world(ships=[make_ship(1, hull=2, eleN=100)])
        world.turn = 4
        task = self._task(waypoint=None, speed=0, reason="idle")
        ledger = TaskLedger(mode="enforce", turn=4)
        ledger.ships[1] = ShipIntent(ship_id=1, task_id="T4-1-0001")
        _finalize_tasks(world, [task], ledger=ledger)
        deadline = ledger.ships[1].deadline_turn
        self.assertEqual(deadline, 7)
        for turn in (5, 6, 8):
            world.turn = turn
            _finalize_tasks(world, [task], ledger=ledger)
            # Never a new treadmill deadline, even after expiry.
            self.assertEqual(ledger.ships[1].deadline_turn, deadline)

    def test_resolve_stall_leaves_pair_halves_alone(self):
        world = make_world(ships=[make_ship(1, hull=17, eleN=100)])
        pair = self._task(
            mission=MISSION_EXPLORE,
            waypoint=None,
            speed=0,
            fuel_give=50,
            pair_id="P1-1-2",
            pair_role="giver",
            reason="pair",
        )
        self.assertIsNone(_resolve_stall(world, pair, None))

    def test_finalize_marks_a_hold_blocked_but_keeps_mission_and_target(self):
        world = make_world(ships=[make_ship(1, hull=2, eleN=100)])
        world.turn = 4
        task = self._task(
            mission=MISSION_KILL,
            waypoint=(200, 100),
            target_id=42,
            speed=0,
            reason="idle hold",
        )
        ledger = TaskLedger(mode="enforce", turn=4, hold_grace=3)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T4-1-0001", owner="combat"
        )
        result = _finalize_tasks(world, [task], ledger=ledger)[0]
        self.assertEqual(result.mission, MISSION_KILL)
        self.assertEqual(result.target_id, 42)
        self.assertEqual(result.speed, 0)
        self.assertIsNone(result.waypoint)
        self.assertIn(
            "ledger: hold without a task, deadline turn 7", result.reason
        )
        self.assertEqual(ledger.ships[1].status, "blocked")
        self.assertEqual(ledger.ships[1].deadline_turn, 7)
        self.assertTrue(
            any(
                entry.get("event") == "finalized"
                for entry in ledger.ships[1].history
            )
        )

    def test_finalize_names_a_dry_hold_and_a_stale_waypoint(self):
        world = make_world(
            ships=[make_ship(1, hull=2, eleN=0, xWay=5, yWay=5)]
        )
        world.turn = 2
        task = self._task(waypoint=(200, 100), speed=5, reason="scout")
        ledger = TaskLedger(mode="enforce", turn=2)
        ledger.ships[1] = ShipIntent(ship_id=1, task_id="T2-1-0001")
        result = _finalize_tasks(world, [task], ledger=ledger)[0]
        self.assertEqual(result.speed, 0)
        self.assertIsNone(result.waypoint)
        self.assertIn("hold: no fuel for the leg", result.reason)
        self.assertIn("stale waypoint cleared at warp 0", result.reason)

    def test_fuel_short_keeps_the_leg_but_records_it(self):
        world = make_world(ships=[make_ship(1, hull=2, eleN=1)])
        world.turn = 5
        task = self._task(waypoint=(3000, 3000), speed=9, reason="far leg")
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(ship_id=1, task_id="T5-1-0001")
        result = _enforce_fuel_budget(world, [task], ledger)[0]
        self.assertIs(result, task)
        self.assertEqual(result.speed, 9)
        self.assertEqual(result.waypoint, (3000, 3000))
        self.assertTrue(
            any(
                entry.get("event") == "fuel_short"
                for entry in ledger.ships[1].history
            )
        )

    def test_fuel_short_counts_this_turns_load(self):
        world = make_world(ships=[make_ship(1, hull=2, eleN=4)])
        world.turn = 5
        task = self._task(waypoint=(3000, 3000), speed=9, reason="far leg")
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(ship_id=1, task_id="T5-1-0001")
        loaded = FuelBudget(out=49, on_board=4, load=46)
        with mock.patch(
            "vgap_bot.military._task_fuel_budget", return_value=loaded
        ):
            result = _enforce_fuel_budget(world, [task], ledger)[0]
        # 4 kt on board + 46 kt loaded this turn pay the 49 kt leg.
        self.assertIs(result, task)
        short = FuelBudget(out=49, on_board=4)
        with mock.patch(
            "vgap_bot.military._task_fuel_budget", return_value=short
        ):
            result = _enforce_fuel_budget(world, [task], ledger)[0]
        # Report-only: the short leg is kept, the ledger names it.
        self.assertIs(result, task)
        self.assertEqual(result.speed, 9)
        self.assertEqual(result.waypoint, (3000, 3000))

    def test_one_way_reach_warp_counts_extra_fuel(self):
        ship = make_ship(1, hull=2, eleN=4)
        self.assertEqual(_one_way_reach_warp(ship, 40.0), 0)
        self.assertGreater(
            _one_way_reach_warp(ship, 40.0, extra_fuel=46), 0
        )

    def test_deliberate_does_not_trust_mission_and_target(self):
        hold = self._task(
            mission=MISSION_KILL,
            waypoint=None,
            target_id=100,
            speed=0,
            reason="hold",
        )
        self.assertFalse(task_is_deliberate(hold))
        self.assertTrue(task_is_deliberate(replace(hold, speed=2)))
        self.assertTrue(
            task_is_deliberate(replace(hold, assigned_role="attacker"))
        )

    def test_a_lone_fuel_half_is_not_emitted(self):
        ledger = TaskLedger(mode="enforce", turn=5)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T5-1-0001", owner="tanker"
        )
        receiver = self._task(
            ship_id=1,
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            speed=0,
            fuel_target=80,
            reason="dry receiver",
        )
        commands = task_commands(
            [receiver], turn=5, race=1, ledger=ledger
        )
        self.assertFalse(any(command.code == CMD_FUEL for command in commands))
        ledger.ships[2] = ShipIntent(
            ship_id=2, task_id="T5-2-0002", owner="tanker"
        )
        giver = self._task(
            ship_id=2,
            mission=MISSION_EXPLORE,
            waypoint=None,
            target_id=1,
            speed=0,
            fuel_give=30,
            reason="lonely giver",
        )
        commands = task_commands([giver], turn=5, race=1, ledger=ledger)
        self.assertFalse(any(command.code == CMD_FUEL for command in commands))

    def test_plan_military_modes(self):
        world = make_world(
            planets=[make_planet(1, owner=1, Nmined=200)],
            ships=[
                make_ship(1, hull=2, wbanks=4, tube=2, eleN=200),
                make_ship(2, hull=17, eleN=50),
            ],
            targets=[make_target(100, owner=2, hull=2)],
        )
        world.map.planet_positions[1] = (100, 100)

        def core(plan):
            return [
                (
                    task.ship_id,
                    task.mission,
                    task.speed,
                    task.waypoint,
                    task.target_id,
                    task.enemy,
                )
                for task in plan.tasks
            ]

        off = plan_military(world)
        self.assertIsNone(off.ledger)
        self.assertTrue(all(not task.task_id for task in off.tasks))
        shadow = plan_military(
            world, settings=MilitarySettings(intent_mode="shadow")
        )
        self.assertIsNotNone(shadow.ledger)
        self.assertEqual(shadow.ledger.mode, "shadow")
        self.assertEqual(core(shadow), core(off))
        self.assertTrue(all(task.task_id for task in shadow.tasks))
        self.assertEqual(military_commands(off), military_commands(shadow))
        enforce = plan_military(
            world, settings=MilitarySettings(intent_mode="enforce")
        )
        self.assertEqual(enforce.ledger.mode, "enforce")
        self.assertEqual(
            len({task.ship_id for task in enforce.tasks}),
            len(enforce.tasks),
        )
        for task in enforce.tasks:
            entry = world.ships.get(task.ship_id)
            if (
                entry is not None
                and task.speed == 0
                and task.waypoint is None
                and entry.ship.eleN >= 1
            ):
                self.assertTrue(
                    "ledger:" in task.reason
                    or "hold:" in task.reason
                    or _hold_is_justified(
                        world, task, enforce.ledger.ships.get(task.ship_id)
                    )
                )

    def test_stall_events_always_get_a_deadline(self):
        world = make_world(ships=[make_ship(1, hull=17, eleN=50)])
        plan = plan_military(
            world, settings=MilitarySettings(intent_mode="enforce")
        )
        blocked = [
            intent
            for intent in plan.ledger.ships.values()
            if intent.status == "blocked" or intent.event in STALL_EVENTS
        ]
        self.assertTrue(blocked)
        for intent in blocked:
            self.assertGreater(intent.deadline_turn, 0)

    def test_vgap_intent_mode_overrides_settings(self):
        world = make_world(
            planets=[make_planet(1, owner=1, Nmined=200)],
            ships=[make_ship(1, hull=2, eleN=100)],
        )
        with mock.patch.dict("os.environ", {"VGAP_INTENT_MODE": "shadow"}):
            plan = plan_military(world)
        self.assertEqual(plan.ledger.mode, "shadow")
        with mock.patch.dict("os.environ", {"VGAP_INTENT_MODE": "bogus"}):
            plan = plan_military(world)
        self.assertIsNone(plan.ledger)

    def test_plan_military_bootstraps_a_broken_ledger_from_old_books(self):
        with tempfile.TemporaryDirectory() as tmp:
            rst = Path(tmp) / "player1.rst"
            rst.write_text("", encoding="utf-8")
            world = make_world(ships=[make_ship(1, hull=2, eleN=100)])
            world.rst.path = rst
            (Path(tmp) / ".mp_player-intents-1.json").write_text(
                "{broken", encoding="utf-8"
            )
            (Path(tmp) / ".mp_player-roles-1.json").write_text(
                json.dumps(
                    {
                        "ships": {
                            "1": {
                                "role": "scout",
                                "since": 3,
                                "target": 5,
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            plan = plan_military(
                world, settings=MilitarySettings(intent_mode="shadow")
            )
            self.assertIsNotNone(plan.ledger)
            intent = plan.ledger.ships.get(1)
            self.assertIsNotNone(intent)
            self.assertTrue(
                any(
                    entry.get("event") == "migrated"
                    for entry in intent.history
                )
            )


if __name__ == "__main__":
    unittest.main()
