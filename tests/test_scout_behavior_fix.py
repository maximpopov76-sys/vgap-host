"""Focused regressions for the early-game scout fixes.

Three behaviours from the ``17_dec_001_50t_early_romulus`` probe are pinned
here:

* a dry, freshly built first-wave scout is dispatched in its first turn with
  only the fuel of the leg (never a mission-11 full tank at home);
* every first-wave ship keeps a unique target, so a follower never tails the
  leader's planet sequence;
* an armed scout that sees an enemy ship sets mission 8 (INTERCEPT) with the
  primary enemy (0x05) equal to the contact's owner, and the contract and the
  convergence audit accept that answer.

The earlier fixes (first-wave build window, Merlin phase gate, emergency
evacuation/hold, combat-power strength) get a small guard test each.
"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from vgap_bot.convergence import active_phase, audit_turn, derive_obligations
from vgap_bot.expansion import (
    EARLY_PHASE_2,
    EARLY_PHASE_3,
    EARLY_PHASE_LEGACY,
)
from vgap_bot.military import (
    HULLS,
    FleetComposition,
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    MISSION_INTERCEPT,
    MilitarySettings,
    ScoutBook,
    ScoutRecord,
    ShipTask,
    _first_wave_build,
    _first_wave_hull,
    classify_fleet,
    classify_ship,
    emergency_evac_tasks,
    expansion_early_phase,
    first_wave_need,
    first_wave_tasks,
    first_wave_window_open,
    hull_strength,
    idle_tasks,
    plan_military,
    task_commands,
)
from vgap_bot.model import Base, Planet, RstFile, Ship, Target
from vgap_bot.ship_contracts import (
    ROLE_FIRST_WAVE_SCOUT,
    ROLE_TERRAFORMER,
    ShipContract,
    contract_allows_task,
)
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip

HOME = (1000, 1000)
SECTOR = {
    10: (1200, 1000),
    11: (1100, 1173),
    12: (900, 1173),
    13: (800, 1000),
    14: (900, 827),
    15: (1100, 827),
}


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
    return Target(id=target_id, owner=owner, hull=hull, x=x, y=y)


def make_base(base_id: int = 1, owner: int = 1, **kwargs) -> Base:
    kwargs.setdefault("baseID", base_id)
    kwargs.setdefault("pNum", owner)
    return Base(**kwargs)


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


def wave_world(
    *,
    ship_fuel: int = 0,
    ship_id: int = 1,
    ship_col: int = 0,
    ship_position: tuple[int, int] = HOME,
    n_mined: int = 2000,
    targets=(),
) -> World:
    home = make_planet(
        Id=5,
        owner=1,
        colonists=5000,
        supplies=1000,
        credits=5000,
        Nmined=n_mined,
    )
    home.position = HOME
    home.base = make_base(5)
    ship = make_ship(
        ship_id,
        hull=1,
        eng=9,
        wbanks=1,
        xShip=ship_position[0],
        yShip=ship_position[1],
        eleN=ship_fuel,
        col=ship_col,
    )
    return make_world(
        [home],
        [ship],
        targets=targets,
        target_positions={5: HOME, **SECTOR},
    )


class FirstWaveDispatchTests(unittest.TestCase):
    def test_dry_scout_dispatches_in_its_first_turn_with_partial_fuel(self):
        world = wave_world(ship_fuel=0)
        book = ScoutBook()
        [task] = first_wave_tasks(world, scout_book=book, ship_ids=[1])
        tank = HULLS[1].fuel
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertGreaterEqual(task.speed, 2)
        self.assertIsNotNone(task.waypoint)
        self.assertEqual(task.load[0x10], HULLS[1].cargo)
        self.assertIn(0x0B, task.load)
        self.assertGreater(task.load[0x0B], 0)
        # The leg's burn plus margin, never the whole 260 kt tank.
        self.assertLess(task.load[0x0B], tank)
        self.assertIn(0x19, task.planet_load)
        self.assertIn(0x1D, task.planet_load)
        self.assertEqual(task.planet_load[0x19], 2000 - task.load[0x0B])

    def test_dispatch_is_not_hijacked_by_idle_refuel(self):
        world = wave_world(ship_fuel=0)
        book = ScoutBook()
        wave = first_wave_tasks(world, scout_book=book, ship_ids=[1])
        idle = idle_tasks(world, tasks=wave, scout_book=book, threats=())
        self.assertFalse([task for task in idle if task.ship_id == 1])

    def test_arrival_stop_with_colonists_is_not_hijacked_by_idle(self):
        # Probe 18_dec_001 (race1): Outrider #181 arrived at neutral #205
        # with 40 colonists and 2 kt.  The wave stop (mission 11: drop one
        # colonist, beam up the next leg's fuel) is real work and must
        # survive the idle pass even though no own planet refuels it there.
        neutral = (1100, 1000)
        far = (2000, 2000)
        home = make_planet(
            Id=5, owner=1, colonists=5000, Nmined=2000
        )
        home.position = HOME
        planet = make_planet(Id=205, owner=0)
        planet.position = neutral
        next_planet = make_planet(Id=340, owner=0)
        next_planet.position = far
        ship = make_ship(
            181,
            hull=1,
            eng=9,
            wbanks=1,
            xShip=neutral[0],
            yShip=neutral[1],
            eleN=2,
            col=40,
        )
        world = make_world(
            [home, planet, next_planet],
            [ship],
            target_positions={5: HOME, 205: neutral, 340: far},
            turn=3,
        )
        book = ScoutBook(
            entries={
                181: ScoutRecord(
                    target_id=205,
                    target_position=neutral,
                    mode="colonize",
                    direction=(100, 0),
                    since=1,
                    turns=2,
                    position=HOME,
                )
            }
        )
        wave = first_wave_tasks(world, scout_book=book, ship_ids=[181])
        [stop] = wave
        self.assertEqual(stop.mission, MISSION_GATHER_FUEL)
        self.assertIsNone(stop.waypoint)
        self.assertEqual(stop.speed, 0)
        self.assertTrue(stop.unload)
        # The next planet is out of fuel scope, which is exactly the stop
        # the idle pass used to replace with a generic hold.
        self.assertIn("next planet #340", stop.reason)
        idle = idle_tasks(world, tasks=wave, scout_book=book, threats=())
        self.assertFalse([task for task in idle if task.ship_id == 181])

    def test_plain_tanker_wait_still_gets_idle_handling(self):
        # Without cargo orders or a wave reason the mission-11 hold keeps
        # the old tank rule: a fuelled ship at an exhausted own world still
        # falls back to a garrison task.
        home = make_planet(Id=5, owner=1, Nmined=0)
        home.position = HOME
        ship = make_ship(1, hull=15, eleN=50, xShip=HOME[0], yShip=HOME[1])
        world = make_world([home], [ship], target_positions={5: HOME})
        wait = ShipTask(
            ship_id=1,
            role="logistics",
            mission=MISSION_GATHER_FUEL,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="dry: waiting for tanker #7",
        )
        [task] = idle_tasks(world, tasks=[wait], threats=())
        self.assertEqual(task.ship_id, 1)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertIn("garrison planet #5", task.reason)

    def test_idle_at_own_base_never_beams_fuel_with_mission11(self):
        planet = make_planet(Id=5, owner=1, Nmined=5000)
        planet.position = (100, 100)
        ship = make_ship(1, hull=15, eleN=0, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={5: (100, 100)}
        )
        [task] = idle_tasks(world)
        self.assertNotEqual(task.mission, MISSION_GATHER_FUEL)
        self.assertEqual(task.mission, MISSION_EXPLORE)
        self.assertEqual(task.load, {})


class FirstWaveTargetTests(unittest.TestCase):
    def _tailing_world(self):
        home = make_planet(
            Id=5,
            owner=1,
            colonists=5000,
            supplies=1000,
            credits=5000,
            Nmined=2000,
        )
        home.position = HOME
        positions = {
            5: HOME,
            205: (1100, 1000),
            340: (1050, 1150),
            36: (900, 1100),
            96: (1200, 1150),
            214: (800, 1200),
            368: (1250, 900),
            126: (950, 1300),
        }
        leader = make_ship(
            181,
            hull=1,
            eng=9,
            wbanks=1,
            xShip=1100,
            yShip=1000,
            eleN=200,
            col=39,
        )
        follower = make_ship(
            42,
            hull=1,
            eng=9,
            wbanks=1,
            xShip=HOME[0],
            yShip=HOME[1],
            eleN=200,
            col=0,
        )
        world = make_world(
            [home], [leader, follower], target_positions=positions
        )
        book = ScoutBook(
            entries={
                181: ScoutRecord(
                    target_id=205,
                    target_position=(1100, 1000),
                    mode="colonize",
                    direction=(100, 0),
                    since=3,
                    turns=2,
                    position=HOME,
                )
            }
        )
        return world, book

    def test_follower_does_not_take_the_leaders_target(self):
        world, book = self._tailing_world()
        tasks = first_wave_tasks(
            world, scout_book=book, ship_ids=[42, 181]
        )
        by_ship = {task.ship_id: task for task in tasks}
        self.assertIn(42, by_ship)
        self.assertNotEqual(by_ship[42].target_id, 205)
        self.assertNotEqual(
            by_ship[42].target_id, book.entries[181].target_id
        )
        self.assertNotEqual(by_ship[42].waypoint, by_ship[181].waypoint)

    def test_assignment_is_independent_of_id_order(self):
        results = []
        for ids in ([42, 181], [181, 42]):
            world, book = self._tailing_world()
            first_wave_tasks(world, scout_book=book, ship_ids=ids)
            results.append(
                {
                    ship_id: record.target_id
                    for ship_id, record in book.entries.items()
                    if ship_id in (42, 181)
                }
            )
        self.assertEqual(results[0], results[1])

    def test_duplicate_existing_records_are_split(self):
        world, book = self._tailing_world()
        book.entries[42] = ScoutRecord(
            target_id=205,
            target_position=(1100, 1000),
            mode="colonize",
            direction=(100, 0),
        )
        first_wave_tasks(world, scout_book=book, ship_ids=[42, 181])
        targets = [book.entries[42].target_id, book.entries[181].target_id]
        self.assertEqual(len(set(targets)), 2, targets)


class EnemyContactTests(unittest.TestCase):
    def test_enemy_contact_sets_intercept_and_primary_enemy(self):
        world = wave_world(
            ship_fuel=100,
            targets=[make_target(156, owner=5, hull=1, x=1080, y=1000)],
        )
        [task] = first_wave_tasks(
            world, scout_book=ScoutBook(), ship_ids=[1]
        )
        self.assertEqual(task.mission, MISSION_INTERCEPT)
        self.assertEqual(task.target_id, 156)
        self.assertEqual(task.enemy, 5)
        self.assertEqual(task.target_owner, 5)
        commands = task_commands([task], turn=1, race=1, world=world)
        by_code = {command.code: command.params for command in commands}
        self.assertEqual(by_code[0x04], [MISSION_INTERCEPT])
        self.assertEqual(by_code[0x05], [5])
        self.assertEqual(by_code[0x0A], [156])

    def test_same_position_contact_intercepts_at_warp_zero(self):
        world = wave_world(
            ship_fuel=100,
            targets=[make_target(156, owner=5, hull=1, x=HOME[0], y=HOME[1])],
        )
        [task] = first_wave_tasks(
            world, scout_book=ScoutBook(), ship_ids=[1]
        )
        self.assertEqual(task.mission, MISSION_INTERCEPT)
        self.assertEqual(task.speed, 0)
        self.assertIsNone(task.waypoint)
        commands = task_commands([task], turn=1, race=1, world=world)
        codes = [command.code for command in commands]
        self.assertIn(0x04, codes)
        self.assertIn(0x05, codes)

    def test_distant_enemy_does_not_steal_the_scout(self):
        # Beyond the intercept range the chase only burns the wave's fuel:
        # the ordinary scout cycle continues (a Lizard hisser keeps its job).
        world = wave_world(
            ship_fuel=100,
            targets=[make_target(156, owner=5, hull=1, x=1500, y=1000)],
        )
        [task] = first_wave_tasks(
            world, scout_book=ScoutBook(), ship_ids=[1]
        )
        self.assertNotEqual(task.mission, MISSION_INTERCEPT)

    def test_unarmed_scout_does_not_intercept(self):
        world = wave_world(
            ship_fuel=100,
            targets=[make_target(156, owner=5, hull=1, x=1080, y=1000)],
        )
        world.ships[1].ship.wbanks = 0
        [task] = first_wave_tasks(
            world, scout_book=ScoutBook(), ship_ids=[1]
        )
        self.assertNotEqual(task.mission, MISSION_INTERCEPT)

    def test_intercept_is_not_overwritten_by_evacuation(self):
        world = wave_world(
            ship_fuel=100,
            targets=[make_target(156, owner=5, hull=1, x=1050, y=1000)],
        )
        outpost = make_planet(Id=6, owner=1, colonists=100, Nmined=1000)
        outpost.position = (2000, 2000)
        world.planets[6] = outpost
        world.map.target_positions[6] = (2000, 2000)
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            plan = plan_military(world, settings=MilitarySettings())
        [own] = [task for task in plan.tasks if task.ship_id == 1]
        self.assertEqual(own.mission, MISSION_INTERCEPT)
        self.assertFalse(own.reason.startswith("evac:"))


class ContractConvergenceTests(unittest.TestCase):
    def _intercept_task(self, **overrides) -> ShipTask:
        values = dict(
            ship_id=1,
            role="scout",
            mission=MISSION_INTERCEPT,
            waypoint=(1080, 1000),
            target_id=156,
            enemy=5,
            target_owner=5,
            speed=7,
            reason=(
                "intercept: enemy Privateer Bands ship #156 (owner 5) at "
                "(1080,1000), 80.0 ly from ship #1"
            ),
            rule_refs=("heuristic:intercept", "mech:combat", "expert:E1"),
        )
        values.update(overrides)
        return ShipTask(**values)

    def test_first_wave_contract_allows_evidenced_intercept(self):
        contract = ShipContract(
            ship_id=1,
            role=ROLE_FIRST_WAVE_SCOUT,
            phase="recon",
            owner="recon",
            created_turn=1,
            allowed_task_roles=("scout",),
            allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
        )
        self.assertTrue(
            contract_allows_task(contract, self._intercept_task(), {}, None)
        )

    def test_contract_still_rejects_rogue_intercept(self):
        contract = ShipContract(
            ship_id=1,
            role=ROLE_FIRST_WAVE_SCOUT,
            phase="recon",
            owner="recon",
            created_turn=1,
            allowed_task_roles=("scout",),
        )
        rogue = self._intercept_task(
            target_id=0, enemy=0, reason="intercept something"
        )
        self.assertFalse(contract_allows_task(contract, rogue, {}, None))

    def test_terraformer_travel_fuel_is_allowed_but_cargo_is_not(self):
        contract = ShipContract(
            ship_id=35,
            role=ROLE_TERRAFORMER,
            phase="support",
            owner="terraform",
            created_turn=1,
            allowed_task_roles=("support",),
            allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
        )
        move = ShipTask(
            ship_id=35,
            role="support",
            mission=MISSION_EXPLORE,
            waypoint=(1992, 1499),
            target_id=0,
            enemy=0,
            speed=6,
            reason=(
                "idle: patrol toward (2000, 2000); load 11 kt fuel at #73 "
                "(route 33 ly at warp 6, not a full tank)"
            ),
            load={0x0B: 11},
            planet_load={0x19: 2948},
            load_planet=73,
        )
        self.assertTrue(contract_allows_task(contract, move, {}, None))
        cargo = replace(move, load={0x10: 5})
        self.assertFalse(contract_allows_task(contract, cargo, {}, None))

    def test_intercept_converges_to_fleet_defense_and_answers_evac(self):
        world = wave_world(
            ship_fuel=100,
            targets=[make_target(156, owner=5, hull=1, x=1080, y=1000)],
        )
        with tempfile.TemporaryDirectory() as tmp:
            world.rst.path = Path(tmp) / "player1.rst"
            plan = plan_military(world, settings=MilitarySettings())
        decisions: list = []
        commands = task_commands(
            plan.tasks,
            decisions=decisions,
            turn=1,
            race=1,
            world=world,
        )
        turn_plan = SimpleNamespace(
            world=world,
            economy=None,
            military=plan,
            expansion=plan.expansion,
            decisions=decisions,
            commands=commands,
        )
        phase = active_phase(world, None, plan)
        obligations = derive_obligations(
            world, None, plan, plan.expansion, phase, {}
        )
        by_id = {item["id"]: item for item in obligations}
        self.assertTrue(by_id["P4.fleet_defense"]["required"])
        self.assertTrue(by_id["P4.fleet_defense"]["fulfilled"])
        self.assertTrue(by_id["X.emergency_evac"]["fulfilled"])
        convergence = audit_turn(turn_plan, contracts={})
        self.assertEqual(convergence.orphan_commands, 0)
        own_proofs = [
            proof
            for proof in convergence.proofs
            if proof.actor.get("kind") == "ship"
            and proof.actor.get("id") == 1
        ]
        self.assertTrue(own_proofs)
        for proof in own_proofs:
            self.assertEqual(proof.verdict, "pass", proof.reason)


class FirstWaveHullWordingTests(unittest.TestCase):
    def test_rejection_reasons_state_the_beam_limit_explicitly(self):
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
        home.position = HOME
        home.base = make_base(5, Etech=7, Htech=10, Wtech=10, Ttech=10)
        world = make_world([home], [], target_positions={5: HOME})
        build = _first_wave_build(
            world, home, None, FleetComposition(), {1, 2, 3}
        )
        self.assertIsNotNone(build)
        # The policy is unchanged: the Outrider with one beam is the pick.
        self.assertEqual(build.hull, 1)
        why = {
            alternative["option"].split()[0]: alternative["why_not"]
            for alternative in build.alternatives
        }
        nocturne = why["hull2"]
        self.assertIn("allows at most 1 beam", nocturne)
        self.assertIn("4 beam slot(s)", nocturne)
        self.assertIn("2 torpedo tube(s)", nocturne)
        self.assertIn("0 bay(s)", nocturne)
        self.assertNotIn("beyond a light scout", nocturne)
        bohemian = why["hull3"]
        self.assertIn("terraformer", bohemian)
        self.assertIn("2 beam slot(s)", bohemian)


class EarlierFixGuards(unittest.TestCase):
    def test_first_wave_window_closes(self):
        world = wave_world()
        world.turn = 10
        self.assertTrue(first_wave_window_open(world))
        world.turn = 11
        self.assertFalse(first_wave_window_open(world))
        self.assertEqual(first_wave_need(world), 0)

    def test_merlin_phase_gate(self):
        world = wave_world()
        # The initial wave is still to be built: legacy one-colonist policy.
        self.assertEqual(
            expansion_early_phase(world), (EARLY_PHASE_LEGACY, False)
        )
        # No unoccupied target and no wave hull -> pre-Merlin phase 2.
        world.ships.clear()
        world.map.target_positions = {5: HOME}
        self.assertEqual(expansion_early_phase(world), (EARLY_PHASE_2, False))
        # An owned alchemy hull opens the Merlin phase.
        world.ships[9] = WorldShip(make_ship(9, hull=105, eleN=400))
        self.assertEqual(expansion_early_phase(world), (EARLY_PHASE_3, True))

    def test_unarmed_scout_still_evacuates(self):
        home = make_planet(Id=1, owner=1)
        home.position = (100, 100)
        home.base = make_base(1)
        outpost = make_planet(Id=2, owner=1)
        outpost.position = (400, 400)
        scout = make_ship(
            10, hull=1, eng=7, eleN=100, xShip=150, yShip=100
        )
        world = make_world(
            [home, outpost],
            [scout],
            targets=[make_target(100, owner=2, hull=1, x=190, y=100)],
            target_positions={1: (100, 100), 2: (400, 400)},
        )
        roles = classify_fleet(entry.ship for entry in world.owned_ships)
        from vgap_bot.military import assess_threats

        tasks = emergency_evac_tasks(
            world, roles, assess_threats(world), []
        )
        self.assertEqual([task.ship_id for task in tasks], [10])
        self.assertTrue(tasks[0].reason.startswith("evac: "))

    def test_combat_power_strength_is_used(self):
        # The Outrider is armed: its strength is positive and comes from the
        # combat-power rating (firepower fallback included).
        armed = make_ship(1, hull=1, wbanks=1)
        unarmed = make_ship(2, hull=1, wbanks=0)
        self.assertGreater(hull_strength(armed.hull, 1), 0)
        self.assertEqual(hull_strength(unarmed.hull, 0), 0)
        role = classify_ship(armed)
        self.assertTrue(role.warship)
        self.assertTrue(_first_wave_hull(armed))


if __name__ == "__main__":
    unittest.main()
