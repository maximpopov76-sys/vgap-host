"""Tests for the ship role contracts (state book, phase and task guards)."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from tests.test_bot_military import make_planet, make_ship, make_world
from vgap_bot import military, ship_contracts
from vgap_bot.ship_contracts import (
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    MISSION_GATHER_SUPPLIES,
    MISSION_SENSOR_SWEEP,
    MISSION_SPECIAL,
    OWNER_LOGISTICS,
    OWNER_RECON,
    OWNER_TERRAFORM,
    PHASE_COLONIZATION,
    PHASE_LOGISTICS,
    PHASE_RECON,
    PLANET_CARGO_N,
    ROLE_ALCHEMY,
    ROLE_FIRST_WAVE_SCOUT,
    ROLE_FREIGHTER,
    ROLE_OTHER,
    ROLE_SCOUT,
    ROLE_TERRAFORMER,
    SHIP_CARGO_FUEL,
    ContractBook,
    ShipContract,
    active_phase,
    contract_allows_task,
    ensure_contracts,
    filter_tasks_by_contracts,
    transition_contract,
)


def make_task(
    ship_id: int = 1,
    role: str = "scout",
    mission: int = 0,
    **kwargs,
) -> military.ShipTask:
    """Small ShipTask factory: only the fields a test cares about."""
    kwargs.setdefault("waypoint", None)
    kwargs.setdefault("target_id", 0)
    kwargs.setdefault("enemy", 0)
    kwargs.setdefault("speed", 0)
    kwargs.setdefault("reason", "")
    return military.ShipTask(
        ship_id=ship_id, role=role, mission=mission, **kwargs
    )


def first_wave_fixture():
    """(world, book, first-wave contract of ship 1, its first real task)."""
    home_position = (1000, 1000)
    targets = {
        10: (1200, 1000),
        11: (1100, 1173),
        12: (900, 1173),
        13: (800, 1000),
        14: (900, 827),
        15: (1100, 827),
    }
    home = make_planet(
        Id=5,
        owner=1,
        colonists=5000,
        supplies=1000,
        credits=5000,
        Nmined=500,
    )
    home.position = home_position
    ship = make_ship(
        1,
        hull=1,
        # Fast engine: the 200-300 ly wave legs must be payable at the
        # turn-minimal warp (fuel policy: no slowdown to save fuel).
        eng=9,
        xShip=home_position[0],
        yShip=home_position[1],
        eleN=300,
        col=0,
    )
    world = make_world(
        [home], [ship], target_positions={5: home_position, **targets}
    )
    book = ContractBook()
    ensure_contracts(world, book, PHASE_RECON)
    tasks = military.first_wave_tasks(world, scout_book=military.ScoutBook())
    return world, book, book.get(1), tasks[0]


class ContractBookTest(unittest.TestCase):
    def test_save_load_roundtrip_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ship-contracts.json"
            contract = ShipContract(
                ship_id=7,
                role=ROLE_FIRST_WAVE_SCOUT,
                phase=PHASE_RECON,
                owner=OWNER_RECON,
                created_turn=3,
                allowed_task_roles=("scout",),
                allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
                note="wave",
            )
            book = ContractBook()
            book.ships[7] = contract
            book.history[7] = [
                {
                    "from_role": ROLE_OTHER,
                    "to_role": ROLE_FIRST_WAVE_SCOUT,
                    "turn": 3,
                    "reason": "wave started",
                    "rule_ref": "L1:test",
                }
            ]
            self.assertEqual(book.save(path), path)
            # A second save keeps the first file as .bak.
            book.save(path)
            loaded = ContractBook.load(path)
            self.assertEqual(loaded.get(7), contract)
            self.assertEqual(loaded.get(7).created_turn, 3)
            self.assertEqual(loaded.history[7][0]["to_role"], ROLE_FIRST_WAVE_SCOUT)
            # Broken main file: load falls back to the backup.
            path.write_text("{broken", encoding="utf-8")
            recovered = ContractBook.load(path)
            self.assertEqual(recovered.get(7), contract)
            # No path: nothing is created and None is returned.
            self.assertIsNone(ContractBook().save(None))
            self.assertEqual(ContractBook.load(None), ContractBook())

    def test_from_json_skips_broken_records(self):
        book = ContractBook.from_json(
            {
                "ships": {
                    "1": {"ship_id": 1, "role": "unknown_role", "phase": "recon"},
                    "2": "not a dict",
                    "x": {"ship_id": 3, "role": ROLE_OTHER},
                    "4": {
                        "ship_id": 4,
                        "role": ROLE_FREIGHTER,
                        "phase": PHASE_LOGISTICS,
                        "owner": OWNER_LOGISTICS,
                        "created_turn": "bad",
                        "allowed_missions": [1, "x", 11],
                    },
                },
                "history": {"4": ["bad", {"from_role": "other", "to_role": "freighter"}]},
            }
        )
        self.assertEqual(sorted(book.ships), [4])
        self.assertEqual(book.get(4).created_turn, 0)
        self.assertEqual(book.get(4).allowed_missions, (1, 11))
        self.assertEqual(len(book.history[4]), 1)


class EnsureContractsTest(unittest.TestCase):
    def test_first_wave_scout_contract_and_rogue_tasks(self):
        world = make_world(
            planets=[make_planet(5, owner=0)],
            ships=[make_ship(1, 1, hull=1)],
            turn=2,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        contract = book.get(1)
        self.assertIsNotNone(contract)
        self.assertEqual(contract.role, ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(contract.phase, PHASE_RECON)
        self.assertEqual(contract.owner, OWNER_RECON)
        self.assertEqual(contract.created_turn, 2)
        self.assertEqual(contract.allowed_task_roles, ("scout",))
        self.assertEqual(
            contract.allowed_missions,
            (MISSION_EXPLORE, MISSION_SENSOR_SWEEP, MISSION_GATHER_FUEL),
        )

        rogue = make_task(
            role="transport",
            mission=military.MISSION_COLONIZE,
            target_id=5,
            load={0: 10},
            unload={"Col": 1},
            reason="cargo run",
        )
        scout_cycle = make_task(
            role="scout",
            mission=MISSION_EXPLORE,
            target_id=5,
            reason="own scout cycle to unowned",
        )
        fuel_cycle = make_task(
            role="scout",
            mission=MISSION_GATHER_FUEL,
            reason="idle dry beam-up",
        )
        tasks = [rogue, scout_cycle, fuel_cycle]
        kept, violations = filter_tasks_by_contracts(
            world, tasks, {}, book, PHASE_RECON
        )
        self.assertEqual(kept, [scout_cycle, fuel_cycle])
        self.assertEqual(len(violations), 1)
        violation = violations[0]
        self.assertEqual(
            set(violation),
            {"ship_id", "contract_role", "task_role", "mission", "reason"},
        )
        self.assertEqual(violation["ship_id"], 1)
        self.assertEqual(violation["contract_role"], ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(violation["task_role"], "transport")
        self.assertEqual(violation["mission"], military.MISSION_COLONIZE)
        # No contract -> everything is allowed, even with world=None.
        self.assertTrue(contract_allows_task(None, rogue))
        # A colonize mission is not a scout cycle, whatever the role says.
        self.assertFalse(
            contract_allows_task(
                contract,
                make_task(role="scout", mission=military.MISSION_COLONIZE),
            )
        )

    def test_terraformer_contract_blocks_cargo_and_colonize(self):
        world = make_world(
            planets=[make_planet(1, owner=1), make_planet(5, owner=0)],
            ships=[make_ship(3, 1, hull=3)],
            turn=5,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_COLONIZATION)
        contract = book.get(3)
        self.assertEqual(contract.role, ROLE_TERRAFORMER)
        self.assertEqual(contract.phase, "support")
        self.assertEqual(contract.owner, OWNER_TERRAFORM)
        self.assertEqual(contract.allowed_task_roles, ("support",))

        rejected = [
            make_task(
                role="colonizer",
                mission=military.MISSION_COLONIZE,
                target_id=5,
                load={"Col": 10},
                reason="colonize planet 5",
            ),
            make_task(role="freighter", load={"T": 5}, reason="cargo run"),
            make_task(
                role="support",
                mission=MISSION_EXPLORE,
                target_id=5,
                reason="explore sector to unowned",
            ),
        ]
        accepted = [
            make_task(
                role="support",
                mission=MISSION_EXPLORE,
                target_id=1,
                reason="fly to own terraform target",
            ),
            make_task(
                role="support",
                mission=MISSION_GATHER_FUEL,
                target_id=1,
                reason="beam fuel",
            ),
            make_task(role="support", mission=0, reason="idle garrison"),
        ]
        for task in rejected:
            self.assertFalse(contract_allows_task(contract, task, world=world))
        for task in accepted:
            self.assertTrue(contract_allows_task(contract, task, world=world))

    def test_terraformer_contract_allows_mission11_fuel_only_op(self):
        world = make_world(
            planets=[make_planet(1, owner=1), make_planet(5, owner=0)],
            ships=[make_ship(3, 1, hull=3, eleN=0)],
            turn=5,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_COLONIZATION)
        contract = book.get(3)
        self.assertEqual(contract.role, ROLE_TERRAFORMER)

        # Legitimate mission-11 fuel load at own planet (fuel-slot only).
        load_fuel = make_task(
            role="support",
            mission=MISSION_GATHER_FUEL,
            target_id=1,
            load={SHIP_CARGO_FUEL: 120},
            planet_load={PLANET_CARGO_N: 80},
            reason="idle: load fuel at #1",
        )
        self.assertTrue(contract_allows_task(contract, load_fuel, world=world))

        # Planner may mislabel as refuel/scout, but evidence is fuel-only.
        for bad_label in ("refuel", "scout"):
            self.assertTrue(
                contract_allows_task(
                    contract,
                    make_task(
                        role=bad_label,
                        mission=MISSION_GATHER_FUEL,
                        target_id=1,
                        load={SHIP_CARGO_FUEL: 120},
                        planet_load={PLANET_CARGO_N: 80},
                        reason="idle: load fuel at #1",
                    ),
                    world=world,
                ),
                bad_label,
            )

        # Receiver side of tanker pair (empty hold, proof by pair/fuel_target).
        receiver = make_task(
            role="support",
            mission=MISSION_GATHER_FUEL,
            pair_id="pair-1",
            pair_role="receiver",
            fuel_target=120,
            reason="dry: waiting for tanker #9",
        )
        self.assertTrue(contract_allows_task(contract, receiver, world=world))

        # Assignment label refuel but task role support passes (candidate check).
        self.assertTrue(
            contract_allows_task(
                contract,
                make_task(
                    role="support",
                    mission=MISSION_GATHER_FUEL,
                    target_id=1,
                    load={SHIP_CARGO_FUEL: 120},
                    planet_load={PLANET_CARGO_N: 80},
                    reason="idle: load fuel at #1",
                ),
                assignments={3: {"role": "refuel"}},
                world=world,
            )
        )

        # Non-fuel / abusive mission-11 or cargo cases remain violations.
        bad = [
            make_task(
                role="support",
                mission=MISSION_GATHER_FUEL,
                load={1: 10},
                reason="load colonists",
            ),
            make_task(
                role="support",
                mission=MISSION_GATHER_FUEL,
                load={SHIP_CARGO_FUEL: 120},
                planet_load={PLANET_CARGO_N: 80, 1: 5},
                reason="idle: load fuel at #1",
            ),
            make_task(
                role="support",
                mission=MISSION_GATHER_FUEL,
                load={SHIP_CARGO_FUEL: 120},
                planet_load={PLANET_CARGO_N: 80},
                reason="cargo run load fuel",
            ),
            make_task(
                role="support",
                mission=MISSION_GATHER_FUEL,
                load={SHIP_CARGO_FUEL: 120},
                planet_load={PLANET_CARGO_N: 80},
                tow=99,
                reason="idle: load fuel at #1",
            ),
            make_task(
                role="colonizer",
                mission=military.MISSION_COLONIZE,
                target_id=5,
                load={"Col": 10},
                reason="colonize planet 5",
            ),
            make_task(role="freighter", load={"T": 5}, reason="cargo run"),
            make_task(
                role="support",
                mission=MISSION_EXPLORE,
                target_id=5,
                reason="explore sector to unowned",
            ),
            make_task(
                role="attacker",
                mission=military.MISSION_KILL,
                target_id=5,
                reason="attack",
            ),
        ]
        for task in bad:
            self.assertFalse(
                contract_allows_task(contract, task, world=world),
                task.reason,
            )

    def test_freighter_contract_blocks_empty_scout_cycle(self):
        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        self.assertEqual(contract.role, ROLE_FREIGHTER)
        self.assertEqual(contract.phase, PHASE_LOGISTICS)
        self.assertEqual(contract.owner, OWNER_LOGISTICS)
        self.assertEqual(
            contract.allowed_task_roles, ("freighter", "logistics", "transport")
        )

        empty_explore = make_task(
            role="scout", mission=MISSION_EXPLORE, reason="explore sector"
        )
        self.assertFalse(contract_allows_task(contract, empty_explore))
        first_wave_cycle = make_task(
            role="freighter",
            mission=MISSION_EXPLORE,
            reason="first wave: explore sector",
        )
        self.assertFalse(contract_allows_task(contract, first_wave_cycle))
        colonize_empty = make_task(
            role="freighter", mission=military.MISSION_COLONIZE, reason="colonize"
        )
        self.assertFalse(contract_allows_task(contract, colonize_empty))
        interceptor = make_task(
            role="interceptor", mission=military.MISSION_INTERCEPT
        )
        self.assertFalse(contract_allows_task(contract, interceptor))

        cargo_colonize = make_task(
            role="freighter",
            mission=military.MISSION_COLONIZE,
            target_id=5,
            load={"Col": 30},
            reason="bring colonists",
        )
        logistics = make_task(role="logistics", mission=0, reason="haul route")
        tanker = make_task(
            role="tanker", mission=0, fuel_give=50, pair_role="giver"
        )
        for task in (cargo_colonize, logistics, tanker):
            self.assertTrue(contract_allows_task(contract, task))

    def test_freighter_colony_flight_with_colonists_is_allowed(self):
        # Real task from plan_military: the freighter is assigned to
        # colonize and flies with 100 colonists but no cargo fields; the
        # reason names the colony run, so the contract must keep it.
        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        self.assertEqual(contract.role, ROLE_FREIGHTER)
        task = make_task(
            ship_id=4,
            role="transport",
            mission=MISSION_EXPLORE,
            target_id=17,
            reason=(
                "idle: colonizer: carrying 100 colonists: colonize planet #17"
            ),
        )
        assignments = {
            4: military.RoleAssignment(
                ship_id=4,
                role="colonizer",
                priority=1,
                reason="colonize",
                target_id=17,
            )
        }
        self.assertTrue(contract_allows_task(contract, task, assignments))
        kept, violations = filter_tasks_by_contracts(
            world, [task], assignments, book, PHASE_LOGISTICS
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])

    def test_freighter_empty_explore_sector_is_a_violation(self):
        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        self.assertEqual(contract.role, ROLE_FREIGHTER)
        for task_role in ("transport", "scout"):
            task = make_task(
                ship_id=4,
                role=task_role,
                mission=MISSION_EXPLORE,
                reason="explore sector",
            )
            self.assertFalse(
                contract_allows_task(contract, task), f"{task_role} allowed"
            )
            kept, violations = filter_tasks_by_contracts(
                world, [task], {}, book, PHASE_LOGISTICS
            )
            self.assertEqual(kept, [])
            self.assertEqual(len(violations), 1)

    def test_freighter_dry_receiver_fuel_pair_is_allowed(self):
        """A mission-11 fuel receiver is logistics, not a foreign role.

        The tanker planner pairs a dry freighter with a fuelled hull; the
        task keeps a rotated ``scout`` label and the allocator says
        ``refuel``.  Neither label may turn the legitimate fuel transfer
        into a contract violation, and the task must survive the filter.
        """
        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        self.assertEqual(contract.role, ROLE_FREIGHTER)

        receiver = make_task(
            ship_id=4,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            pair_id="P12-32-224",
            pair_role="receiver",
            owner="tanker",
            reason="dry: waiting for tanker #32 (reviewed in 6 turns, ~6 turns, 26 kt)",
        )
        assignments = {
            4: military.RoleAssignment(
                ship_id=4, role="refuel", priority=1, reason="dry in space"
            )
        }
        self.assertTrue(contract_allows_task(contract, receiver, assignments))
        kept, violations = filter_tasks_by_contracts(
            world, [receiver], assignments, book, PHASE_LOGISTICS
        )
        self.assertEqual(kept, [receiver])
        self.assertEqual(violations, [])

        # The giver half and a plain fuel load at a source are the same
        # permitted hold use.
        giver = make_task(
            ship_id=4,
            role="transport",
            mission=MISSION_GATHER_FUEL,
            pair_role="giver",
            fuel_give=40,
            reason="tanker #4: hand 26 kt fuel to dry #32",
        )
        load = make_task(
            ship_id=4,
            role="transport",
            mission=MISSION_GATHER_FUEL,
            load={SHIP_CARGO_FUEL: 200},
            planet_load={PLANET_CARGO_N: 1840},
            reason="idle: load fuel at 73",
        )
        for task in (giver, load):
            self.assertTrue(contract_allows_task(contract, task))

    def test_freighter_expansion_cargo_mission_is_allowed(self):
        """The raw expansion mission answers like the task it becomes."""
        from vgap_bot.expansion import CargoMission, RecallOrder

        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        mission = CargoMission(
            ship_id=4,
            home_planet_id=1,
            target_planet_id=7,
            waypoint=(200, 100),
            colonists=1,
            secure=True,
            reason="secure planet #7 (minerals 19438 kt): 1 colonist(s)",
        )
        recall = RecallOrder(
            ship_id=4,
            home_planet_id=1,
            waypoint=(100, 100),
            distance=10.0,
            warp=5,
            load={0x0C: 20},
            reason="return home with cargo",
        )
        for task in (mission, recall):
            self.assertTrue(
                contract_allows_task(contract, task),
                f"denied {type(task).__name__}",
            )

    def test_freighter_fuel_allowance_does_not_launder_other_work(self):
        """Only the exact fuel operation is allowed, never a general pass."""
        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        rejected = [
            # An empty mission-11 hold with a scout label is still foreign.
            make_task(
                ship_id=4,
                role="scout",
                mission=MISSION_GATHER_FUEL,
                reason="explore sector",
            ),
            # Non-fuel cargo disguised as a fuel mission with a foreign label.
            make_task(
                ship_id=4,
                role="scout",
                mission=MISSION_GATHER_FUEL,
                pair_role="receiver",
                load={0x10: 100},
                reason="haul cargo",
            ),
            # Fuel fields do not excuse a tow or combat order.
            make_task(
                ship_id=4,
                role="transport",
                mission=MISSION_GATHER_FUEL,
                fuel_target=100,
                tow=5,
                reason="tow a hull",
            ),
            make_task(
                ship_id=4,
                role="attacker",
                mission=military.MISSION_KILL,
                fuel_target=100,
                reason="attack",
            ),
        ]
        for task in rejected:
            self.assertFalse(
                contract_allows_task(contract, task),
                f"allowed {task.role}/{task.mission}/{task.reason}",
            )
            kept, violations = filter_tasks_by_contracts(
                world, [task], {}, book, PHASE_LOGISTICS
            )
            self.assertEqual(kept, [])
            self.assertEqual(len(violations), 1)

    def test_real_first_wave_tasks_fit_the_scout_contract(self):
        # The real wave from military.first_wave_tasks: a hull-1 scout at
        # home loads a hold of colonists (mission 1), then drops one and
        # beams fuel (mission 11).  Both carry cargo fields and both are the
        # allowed cycle, so the first-wave contract must keep them.
        home_position = (1000, 1000)
        targets = {
            10: (1200, 1000),
            11: (1100, 1173),
            12: (900, 1173),
            13: (800, 1000),
            14: (900, 827),
            15: (1100, 827),
        }
        home = make_planet(
            Id=5,
            owner=1,
            colonists=5000,
            supplies=1000,
            credits=5000,
            Nmined=500,
        )
        home.position = home_position
        ship = make_ship(
            1, hull=1, eng=9, xShip=home_position[0],
            yShip=home_position[1], eleN=300, col=0,
        )
        world = make_world(
            [home], [ship], target_positions={5: home_position, **targets}
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        contract = book.get(1)
        self.assertIsNotNone(contract)
        self.assertEqual(contract.role, ROLE_FIRST_WAVE_SCOUT)

        scout_book = military.ScoutBook()
        tasks = military.first_wave_tasks(world, scout_book=scout_book)
        self.assertEqual(len(tasks), 1)
        loading = tasks[0]
        self.assertEqual(loading.ship_id, 1)
        self.assertEqual(loading.mission, MISSION_EXPLORE)
        self.assertTrue(loading.load)
        self.assertTrue(loading.planet_load)
        self.assertIn("load", loading.reason)
        self.assertTrue(contract_allows_task(contract, loading))
        kept, violations = filter_tasks_by_contracts(
            world, tasks, {}, book, PHASE_RECON
        )
        self.assertEqual(kept, tasks)
        self.assertEqual(violations, [])

        # Arrival: one colonist down and the fuel mission, still cargo.
        record = scout_book.entries[1]
        world.ships[1].ship.col = 40
        world.ships[1].ship.xShip = record.target_position[0]
        world.ships[1].ship.yShip = record.target_position[1]
        [dropping] = military.first_wave_tasks(world, scout_book=scout_book)
        self.assertEqual(dropping.mission, MISSION_GATHER_FUEL)
        self.assertEqual(dropping.unload, {"Col": 1})
        self.assertTrue(dropping.load)
        self.assertIn("drop 1 colonist", dropping.reason)
        self.assertTrue(contract_allows_task(contract, dropping))
        kept, violations = filter_tasks_by_contracts(
            world, [dropping], {}, book, PHASE_RECON
        )
        self.assertEqual(kept, [dropping])
        self.assertEqual(violations, [])

        # Rogue cargo runs are still forbidden, also with missions 1 and 11.
        for rogue_role in ("transport", "freighter", "tanker", "colonizer"):
            for mission in (MISSION_EXPLORE, MISSION_GATHER_FUEL):
                rogue = make_task(
                    role=rogue_role,
                    mission=mission,
                    target_id=10,
                    waypoint=targets[10],
                    load={0x10: 10},
                    unload={"Col": 1},
                    reason="cargo run to unowned planet",
                )
                self.assertFalse(
                    contract_allows_task(contract, rogue),
                    f"{rogue_role} cargo allowed with mission {mission}",
                )
                kept, violations = filter_tasks_by_contracts(
                    world, [rogue], {}, book, PHASE_RECON
                )
                self.assertEqual(kept, [])
                self.assertEqual(len(violations), 1)
        # A cargo hold without the first-wave reason is not the cycle.
        self.assertFalse(
            contract_allows_task(
                contract,
                make_task(
                    role="scout",
                    mission=MISSION_EXPLORE,
                    load={0x10: 10},
                    reason="haul colonists",
                ),
            )
        )
        # Tanker/tow fields are never part of the cycle, even with its reason.
        for extra in (
            {"fuel_give": 50},
            {"fuel_target": 50},
            {"tow": 7},
        ):
            self.assertFalse(
                contract_allows_task(
                    contract,
                    make_task(
                        role="scout",
                        mission=MISSION_GATHER_FUEL,
                        reason="first wave: beam up fuel",
                        **extra,
                    ),
                ),
                f"first wave allowed {extra}",
            )

    def test_real_terraformer_idle_tasks_fit_the_contract(self):
        # A terraformer in orbit of one own planet, assigned to the
        # off-optimum own planet next door: idle_tasks flies to it with an
        # empty hold (mission 1, target owned), which the contract allows.
        target_planet = make_planet(
            Id=1, owner=1, colonists=500, factories=10, temp=20
        )
        target_planet.position = (100, 100)
        here = make_planet(Id=2, owner=1, colonists=500, factories=10, temp=50)
        here.position = (400, 100)
        world = make_world(
            [target_planet, here],
            [make_ship(3, hull=3, xShip=400, yShip=100, eleN=300)],
            target_positions={1: (100, 100), 2: (400, 100)},
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_COLONIZATION)
        contract = book.get(3)
        self.assertIsNotNone(contract)
        self.assertEqual(contract.role, ROLE_TERRAFORMER)
        assignments = {
            3: military.RoleAssignment(
                ship_id=3,
                role="support",
                priority=1,
                reason="terraform",
                target_id=1,
                target_position=(100, 100),
            )
        }
        tasks = military.idle_tasks(world, assignments=assignments)
        [flying] = [task for task in tasks if task.ship_id == 3]
        self.assertIn("idle: support: terraform", flying.reason)
        self.assertEqual(flying.mission, 0)
        self.assertEqual(flying.target_id, 0)
        self.assertFalse(flying.load or flying.unload or flying.planet_load)
        self.assertTrue(
            contract_allows_task(contract, flying, assignments, world)
        )

        # Holding orbit over the target is also a mission-1 terraform task.
        world.ships[3].ship.xShip, world.ships[3].ship.yShip = 100, 100
        tasks = military.idle_tasks(world, assignments=assignments)
        [holding] = [task for task in tasks if task.ship_id == 3]
        self.assertIn("idle: support: terraform", holding.reason)
        self.assertTrue(
            contract_allows_task(contract, holding, assignments, world)
        )

    def test_assignments_override_task_role(self):
        world = make_world(ships=[make_ship(1, 1, hull=1)], turn=1)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        contract = book.get(1)
        task = make_task(role="refuel", mission=MISSION_EXPLORE)
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="scout", priority=1, reason="test"
            )
        }
        # The raw task role (refuel) is forbidden for a first-wave scout...
        self.assertFalse(contract_allows_task(contract, task))
        # ...but the allocator's role is a valid candidate.
        self.assertTrue(contract_allows_task(contract, task, assignments))

    def test_first_wave_checks_the_task_role_behind_a_logistics_label(self):
        # Real task from first_wave_tasks: the allocator may label the scout
        # ``logistics``/``refuel``, but the task itself is the allowed
        # mission-1 load cycle and must not be dropped.
        world, book, contract, loading = first_wave_fixture()
        self.assertEqual(contract.role, ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(loading.role, "scout")
        self.assertEqual(loading.mission, MISSION_EXPLORE)
        for allocator_role in ("logistics", "refuel"):
            assignments = {
                1: military.RoleAssignment(
                    ship_id=1,
                    role=allocator_role,
                    priority=1,
                    reason="allocator label",
                )
            }
            self.assertTrue(
                contract_allows_task(contract, loading, assignments, world),
                f"{allocator_role} hid the real first-wave task",
            )
            kept, violations = filter_tasks_by_contracts(
                world, [loading], assignments, book, PHASE_RECON
            )
            self.assertEqual(kept, [loading])
            self.assertEqual(violations, [])

        # A foreign task role is still rejected: the logistics assignment
        # must not launder a transport/tanker task.
        for task_role in ("transport", "tanker"):
            foreign = make_task(
                ship_id=1,
                role=task_role,
                mission=MISSION_EXPLORE,
                reason="cargo run",
                load={0x10: 10},
            )
            assignments = {
                1: military.RoleAssignment(
                    ship_id=1,
                    role="logistics",
                    priority=1,
                    reason="allocator label",
                )
            }
            self.assertFalse(
                contract_allows_task(contract, foreign, assignments, world),
                f"{task_role} allowed through the logistics assignment",
            )
            kept, violations = filter_tasks_by_contracts(
                world, [foreign], assignments, book, PHASE_RECON
            )
            self.assertEqual(kept, [])
            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0]["task_role"], "logistics")
            self.assertIn("roles=logistics", violations[0]["reason"])
            self.assertIn(task_role, violations[0]["reason"])

    def test_terraformer_checks_the_task_role_behind_a_colonizer_label(self):
        target = make_planet(
            Id=1, owner=1, colonists=500, factories=10, temp=20
        )
        target.position = (100, 100)
        here = make_planet(Id=2, owner=1, colonists=500, factories=10, temp=50)
        here.position = (400, 100)
        world = make_world(
            [target, here],
            [make_ship(3, hull=3, xShip=400, yShip=100, eleN=300)],
            target_positions={1: (100, 100), 2: (400, 100)},
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_COLONIZATION)
        contract = book.get(3)
        self.assertEqual(contract.role, ROLE_TERRAFORMER)
        assignments = {
            3: military.RoleAssignment(
                ship_id=3,
                role="colonizer",
                priority=1,
                reason="terraform",
                target_id=1,
                target_position=(100, 100),
            )
        }
        flying = make_task(
            ship_id=3,
            role="support",
            mission=MISSION_EXPLORE,
            target_id=1,
            waypoint=(100, 100),
            speed=5,
            reason="idle: terraformer: fly to planet #1 temp 20 -> 50",
        )
        self.assertTrue(
            contract_allows_task(contract, flying, assignments, world)
        )
        kept, violations = filter_tasks_by_contracts(
            world, [flying], assignments, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [flying])
        self.assertEqual(violations, [])

        # Colonize/cargo work stays forbidden for every candidate.
        rogue = make_task(
            ship_id=3,
            role="freighter",
            mission=MISSION_EXPLORE,
            target_id=5,
            reason="colonize planet #5",
        )
        self.assertFalse(
            contract_allows_task(contract, rogue, assignments, world)
        )
        kept, violations = filter_tasks_by_contracts(
            world, [rogue], assignments, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(violations), 1)
        self.assertIn("freighter", violations[0]["reason"])

    def test_first_wave_classification_is_narrowed(self):
        world = make_world(
            planets=[make_planet(5, owner=0)],
            ships=[
                make_ship(1, 2, hull=1),
                make_ship(2, 2, hull=15),
                make_ship(3, 2, hull=21),
                make_ship(4, 2, hull=24),
            ],
            player=2,
            turn=2,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        # Light hulls with <= 1 beam pass; the armed Lizard hulls do not.
        self.assertEqual(book.get(1).role, ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(book.get(2).role, ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(book.get(3).role, ROLE_OTHER)
        self.assertEqual(book.get(4).role, ROLE_OTHER)

    def test_combat_hulls_are_other_and_hisss_is_allowed(self):
        world = make_world(
            planets=[make_planet(5, owner=1)],
            ships=[make_ship(2, 2, hull=15), make_ship(3, 2, hull=21)],
            player=2,
            turn=2,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        hisss = make_task(
            ship_id=3,
            role="escort",
            mission=MISSION_SPECIAL,
            reason="Lizard Hissssss at planet #5: +10 credits/turn",
        )
        combat = make_task(
            ship_id=3, role="attacker", mission=military.MISSION_KILL
        )
        other = book.get(3)
        self.assertEqual(other.role, ROLE_OTHER)
        # ``other`` has no role-specific restriction at all.
        for task in (hisss, combat):
            self.assertTrue(contract_allows_task(other, task))
        # The first-wave hull 15 may still do its Hisss mission.
        hisss15 = make_task(
            ship_id=2,
            role="scout",
            mission=MISSION_SPECIAL,
            reason="Lizard Hissssss at planet #5: +10 credits/turn",
        )
        self.assertTrue(contract_allows_task(book.get(2), hisss15))

    def test_freighter_checks_every_role_candidate(self):
        world = make_world(ships=[make_ship(4, 1, hull=16)], turn=4)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(4)
        self.assertEqual(contract.role, ROLE_FREIGHTER)
        assignments = {
            4: military.RoleAssignment(
                ship_id=4,
                role="colonizer",
                priority=1,
                reason="colonize",
                target_id=17,
            )
        }
        colony = make_task(
            ship_id=4,
            role="transport",
            mission=MISSION_EXPLORE,
            target_id=17,
            reason=(
                "idle: colonizer: carrying 100 colonists: colonize planet #17"
            ),
        )
        self.assertTrue(contract_allows_task(contract, colony, assignments))
        kept, violations = filter_tasks_by_contracts(
            world, [colony], assignments, book, PHASE_LOGISTICS
        )
        self.assertEqual(kept, [colony])
        self.assertEqual(violations, [])

        empty = make_task(
            ship_id=4,
            role="scout",
            mission=MISSION_EXPLORE,
            reason="explore sector",
        )
        self.assertFalse(contract_allows_task(contract, empty, assignments))
        kept, violations = filter_tasks_by_contracts(
            world, [empty], assignments, book, PHASE_LOGISTICS
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["task_role"], "colonizer")
        self.assertIn("scout", violations[0]["reason"])


class ScoutContractTest(unittest.TestCase):
    """The persistent scout role keeps the first-wave style guard."""

    def _contract(self) -> ShipContract:
        return ShipContract(
            ship_id=1,
            role=ROLE_SCOUT,
            phase=PHASE_COLONIZATION,
            owner=OWNER_RECON,
            created_turn=0,
            allowed_task_roles=("scout",),
            allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
        )

    def _book(self) -> ContractBook:
        book = ContractBook()
        book.ships[1] = self._contract()
        return book

    def test_scout_contract_blocks_foreign_roles_combat_and_cargo(self):
        contract = self._contract()
        rejected = {
            "transport": make_task(
                role="transport",
                mission=MISSION_EXPLORE,
                load={0x10: 10},
                reason="cargo run",
            ),
            "escort": make_task(role="escort", mission=0),
            "defender": make_task(role="defender", mission=0),
            "cargo": make_task(
                role="scout",
                mission=MISSION_EXPLORE,
                load={0x10: 10},
                reason="haul cargo",
            ),
            "combat": make_task(
                role="scout", mission=military.MISSION_KILL, reason="attack"
            ),
            "tanker": make_task(
                role="tanker", mission=0, fuel_give=50, pair_role="giver"
            ),
            "hisss with cargo": make_task(
                role="scout",
                mission=MISSION_SPECIAL,
                load={0x10: 10},
                reason="Lizard Hissssss at planet #5",
            ),
        }
        for label, task in rejected.items():
            self.assertFalse(contract_allows_task(contract, task), label)
        book = self._book()
        kept, violations = filter_tasks_by_contracts(
            None, list(rejected.values()), {}, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(violations), len(rejected))

    def test_scout_contract_allows_wave_fuel_and_hisss(self):
        contract = self._contract()
        accepted = {
            "first wave colony cycle": make_task(
                role="scout",
                mission=MISSION_EXPLORE,
                load={0x10: 100},
                planet_load={"Col": 100},
                reason="first wave: load colonists at 5",
            ),
            "idle fuel": make_task(
                role="scout",
                mission=MISSION_GATHER_FUEL,
                load={SHIP_CARGO_FUEL: 200},
                planet_load={PLANET_CARGO_N: 1840},
                reason="idle: load fuel at 73",
            ),
            "hisss": make_task(
                role="scout",
                mission=MISSION_SPECIAL,
                reason="Lizard Hissssss at planet #5: +10 credits/turn",
            ),
            "hisss hisser": make_task(
                role="hisser",
                mission=MISSION_SPECIAL,
                reason="surplus Hissssss: planet #6 still gains +8",
            ),
        }
        for label, task in accepted.items():
            self.assertTrue(contract_allows_task(contract, task), label)

    def test_scout_contract_allows_first_wave_arrival_stop(self):
        # A persistent scout keeps the wave's drop-one/beam-fuel stop: the
        # colonist unload is the proof, the next planet is out of range.
        contract = self._contract()
        book = self._book()
        task = make_task(
            ship_id=1,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            target_id=205,
            load={0x10: 39},
            unload={"Col": 1},
            load_planet=205,
            reason=(
                "first wave: drop 1 colonist at #205, beam up fuel, "
                "next planet #340 (39 colonists left)"
            ),
        )
        self.assertTrue(contract_allows_task(contract, task))
        kept, violations = filter_tasks_by_contracts(
            None, [task], {}, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])

    def test_scout_dry_receiver_fuel_pair_is_allowed(self):
        # The tanker pass completes the dry wait with a fuel_target: the
        # receiver must survive, otherwise the giver's paired order is left
        # unmatched.
        contract = self._contract()
        book = self._book()
        receiver = make_task(
            ship_id=1,
            role="scout",
            mission=MISSION_GATHER_FUEL,
            owner="tanker",
            pair_id="P176-362",
            pair_role="receiver",
            fuel_target=12,
            reason="dry: tanker #176 hands 11 kt fuel over",
        )
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="scout", priority=1, reason="dry in space"
            )
        }
        self.assertTrue(contract_allows_task(contract, receiver, assignments))
        kept, violations = filter_tasks_by_contracts(
            None, [receiver], assignments, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [receiver])
        self.assertEqual(violations, [])

        # The receiver allowance is not a general mission-11 pass.
        rejected = [
            make_task(
                ship_id=1,
                role="scout",
                mission=MISSION_GATHER_FUEL,
                pair_role="receiver",
                fuel_target=12,
                unload={"Col": 1},
                reason="dry: tanker #176 hands 11 kt fuel over",
            ),
            make_task(
                ship_id=1,
                role="scout",
                mission=MISSION_GATHER_FUEL,
                pair_role="receiver",
                fuel_target=12,
                load={0x10: 100},
                reason="dry: tanker #176 hands 11 kt fuel over",
            ),
            make_task(
                ship_id=1,
                role="scout",
                mission=MISSION_GATHER_FUEL,
                pair_role="receiver",
                fuel_target=12,
                tow=7,
                reason="dry: tanker #176 hands 11 kt fuel over",
            ),
            make_task(
                ship_id=1,
                role="scout",
                mission=MISSION_GATHER_FUEL,
                pair_role="receiver",
                fuel_target=12,
                reason="tanker hands fuel over; haul cargo",
            ),
        ]
        for task in rejected:
            self.assertFalse(contract_allows_task(contract, task), task)

    def test_scout_one_way_fuel_flight_to_own_source_is_allowed(self):
        # A parked low-fuel scout rotating one-way to an own fuel source is
        # support travel, not a cargo run.
        contract = self._contract()
        planet = make_planet(Id=331, owner=1, Nmined=5000)
        ship = make_ship(1, hull=1, eleN=12, xShip=100, yShip=100)
        world = make_world(
            [planet], [ship], target_positions={331: (100, 100)}
        )
        task = make_task(
            ship_id=1,
            role="refuel",
            mission=MISSION_GATHER_FUEL,
            target_id=331,
            waypoint=(100, 100),
            speed=7,
            reason=(
                "parked 10 turns: rotate to fuel source #331 one-way at "
                "warp 7 (assigned role: refuel)"
            ),
        )
        self.assertTrue(contract_allows_task(contract, task, {}, world))
        # A foreign "source" is not a refuel stop, and a cargo unload is
        # never part of the fuel flight.
        foreign = make_planet(Id=331, owner=2, Nmined=5000)
        world.planets[331] = foreign
        self.assertFalse(contract_allows_task(contract, task, {}, world))
        world.planets[331] = planet
        cargo = replace(task, unload={"Col": 1})
        self.assertFalse(contract_allows_task(contract, cargo, {}, world))

    def test_scout_sensor_sweep_is_allowed_but_colonizer_mission5_is_not(self):
        contract = self._contract()
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="colonizer", priority=1, reason="allocator label"
            )
        }
        sweep = make_task(
            ship_id=1,
            role="scout",
            mission=military.MISSION_SENSOR_SWEEP,
            reason="idle: sensor sweep in place (no reachable destination)",
        )
        # Legitimate scout sweep stays allowed even if allocator mislabeled it.
        self.assertTrue(contract_allows_task(contract, sweep, assignments))

        denied = [
            make_task(
                ship_id=1,
                role="colonizer",
                mission=military.MISSION_SENSOR_SWEEP,
                reason="idle: sensor sweep in place",
            ),
            make_task(
                ship_id=1,
                role="scout",
                mission=military.MISSION_SENSOR_SWEEP,
                load={0x10: 10},
                reason="idle: sensor sweep in place",
            ),
            make_task(
                ship_id=1,
                role="scout",
                mission=military.MISSION_SENSOR_SWEEP,
                tow=7,
                reason="idle: sensor sweep in place",
            ),
        ]
        for task in denied:
            self.assertFalse(contract_allows_task(contract, task), task)

    def test_transport_task_is_not_laundered_by_a_scout_assignment(self):
        contract = self._contract()
        book = self._book()
        task = make_task(
            ship_id=1,
            role="transport",
            mission=military.MISSION_COLONIZE,
            load={16: 100},
            reason="cargo run",
        )
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="scout", priority=1, reason="label"
            )
        }
        self.assertFalse(contract_allows_task(contract, task, assignments))
        kept, violations = filter_tasks_by_contracts(
            None, [task], assignments, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["task_role"], "scout")

    def test_scout_task_survives_a_logistics_assignment(self):
        contract = self._contract()
        book = self._book()
        task = make_task(
            ship_id=1,
            role="scout",
            mission=MISSION_EXPLORE,
            load={16: 100},
            reason="first wave: load colonists at 5",
        )
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="logistics", priority=1, reason="label"
            )
        }
        self.assertTrue(contract_allows_task(contract, task, assignments))
        kept, violations = filter_tasks_by_contracts(
            None, [task], assignments, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])


class FirstWaveFuelContractTest(unittest.TestCase):
    """The mission-11 fuel beam-up of the first wave is not a cargo run."""

    def _contract_and_book(self):
        contract = ShipContract(
            ship_id=1,
            role=ROLE_FIRST_WAVE_SCOUT,
            phase=PHASE_RECON,
            owner=OWNER_RECON,
            created_turn=0,
            allowed_task_roles=("scout",),
            allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
        )
        book = ContractBook()
        book.ships[1] = contract
        return contract, book

    def _fuel_task(self, **overrides):
        fields = {
            "ship_id": 1,
            "role": "scout",
            "assigned_role": "refuel",
            "mission": MISSION_GATHER_FUEL,
            "target_id": 73,
            "load": {SHIP_CARGO_FUEL: 200},
            "planet_load": {PLANET_CARGO_N: 1840},
            "reason": "load fuel at 73 before Hissssss; loading 200 kt from #73",
        }
        fields.update(overrides)
        return make_task(**fields)

    def test_fuel_prep_task_is_kept(self):
        # military.fuel_load_tasks post-pass on a real first-wave scout:
        # role scout, allocator label refuel, mission 11, fuel-only cargo.
        contract, book = self._contract_and_book()
        task = self._fuel_task()
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="refuel", priority=1, reason="refuel before attack"
            )
        }
        self.assertTrue(contract_allows_task(contract, task, assignments))
        kept, violations = filter_tasks_by_contracts(
            None, [task], assignments, book, PHASE_RECON
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])

    def test_rogue_cargo_and_non_wave_role_are_rejected(self):
        contract, book = self._contract_and_book()
        # Colonist cargo with a reason that does not name the wave cycle.
        rogue = self._fuel_task(
            load={0x10: 100}, reason="haul cargo to the front"
        )
        self.assertFalse(contract_allows_task(contract, rogue))
        kept, violations = filter_tasks_by_contracts(
            None, [rogue], {}, book, PHASE_RECON
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(violations), 1)

        # Fuel-only cargo does not turn a transport into a first-wave scout.
        transport = self._fuel_task(role="transport", assigned_role="")
        self.assertFalse(contract_allows_task(contract, transport))
        kept, violations = filter_tasks_by_contracts(
            None, [transport], {}, book, PHASE_RECON
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(violations), 1)


class FirstWaveIdleRefuelContractTest(unittest.TestCase):
    """idle_tasks may label the idle mission-11 refuel refuel/freighter."""

    def _contract_and_book(self):
        contract = ShipContract(
            ship_id=1,
            role=ROLE_FIRST_WAVE_SCOUT,
            phase=PHASE_RECON,
            owner=OWNER_RECON,
            created_turn=0,
            allowed_task_roles=("scout",),
            allowed_missions=(MISSION_EXPLORE, MISSION_GATHER_FUEL),
        )
        book = ContractBook()
        book.ships[1] = contract
        return contract, book

    def _idle_refuel_task(self, **overrides):
        # Real idle_tasks output: a dry hull-15 scout (race 2) on its own
        # fuelled planet; the allocator labels it refuel, the task freighter.
        fields = {
            "ship_id": 1,
            "role": "freighter",
            "assigned_role": "",
            "mission": MISSION_GATHER_FUEL,
            "target_id": 73,
            "reason": "idle: load fuel at 73",
            "load": {},
            "unload": {},
            "planet_load": {},
            "fuel_give": None,
            "fuel_target": None,
            "tow": 0,
        }
        fields.update(overrides)
        return make_task(**fields)

    def test_idle_refuel_task_is_kept(self):
        contract, book = self._contract_and_book()
        task = self._idle_refuel_task()
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="refuel", priority=1, reason="idle refuel"
            )
        }
        self.assertTrue(contract_allows_task(contract, task, assignments))
        kept, violations = filter_tasks_by_contracts(
            None, [task], assignments, book, PHASE_RECON
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])

        # The fuel-only cargo variant of the same idle beam is also allowed.
        fuel = self._idle_refuel_task(
            load={SHIP_CARGO_FUEL: 200}, planet_load={PLANET_CARGO_N: 1840}
        )
        self.assertTrue(contract_allows_task(contract, fuel, assignments))

    def test_idle_refuel_does_not_launder_other_work(self):
        contract, book = self._contract_and_book()
        rejected = [
            self._idle_refuel_task(role="transport"),
            self._idle_refuel_task(role="tanker"),
            self._idle_refuel_task(mission=military.MISSION_SPECIAL),
            self._idle_refuel_task(reason="explore sector"),
        ]
        for task in rejected:
            self.assertFalse(
                contract_allows_task(contract, task),
                f"allowed {task.role}/{task.mission}/{task.reason}",
            )
            kept, violations = filter_tasks_by_contracts(
                None, [task], {}, book, PHASE_RECON
            )
            self.assertEqual(kept, [])
            self.assertEqual(len(violations), 1)


class ActivePhaseTest(unittest.TestCase):
    def test_phase_thresholds(self):
        recon_world = make_world(
            planets=[make_planet(planet_id, owner=0) for planet_id in (101, 102, 103, 104)],
            target_positions={
                101: (100, 100),
                102: (200, 100),
                103: (300, 100),
                104: (400, 100),
            },
            turn=2,
        )
        self.assertEqual(active_phase(recon_world), PHASE_RECON)

        one_colony = make_world(
            planets=[
                make_planet(1, owner=1, colonists=500, factories=10),
                make_planet(2, owner=1, colonists=500, factories=10),
            ]
        )
        self.assertEqual(active_phase(one_colony), PHASE_COLONIZATION)

        established = make_world(
            planets=[
                make_planet(1, owner=1, colonists=500, factories=10),
                make_planet(2, owner=1, colonists=500, factories=10),
                make_planet(3, owner=1, colonists=10),
            ]
        )
        self.assertEqual(active_phase(established), PHASE_LOGISTICS)

        weak_industry = make_world(
            planets=[
                make_planet(1, owner=1, colonists=500, factories=10),
                make_planet(2, owner=1, colonists=10),
                make_planet(3, owner=1, colonists=10),
            ]
        )
        self.assertEqual(active_phase(weak_industry), PHASE_COLONIZATION)



class AlchemyContractTest(unittest.TestCase):
    def _contract(self):
        return ShipContract(
            ship_id=224,
            role=ROLE_ALCHEMY,
            phase="support",
            owner="support",
            created_turn=8,
            allowed_task_roles=("alchemy", "support"),
            allowed_missions=(MISSION_GATHER_FUEL, MISSION_GATHER_SUPPLIES),
        )

    def test_gather_supplies_is_allowed_but_abuse_is_not(self):
        contract = self._contract()
        allowed = [
            make_task(ship_id=224, role="alchemy", mission=MISSION_GATHER_FUEL),
            make_task(ship_id=224, role="alchemy", mission=MISSION_GATHER_SUPPLIES),
            make_task(
                ship_id=224,
                role="support",
                mission=MISSION_GATHER_SUPPLIES,
                reason="alchemy 224: gather supplies",
            ),
            make_task(ship_id=224, role="alchemy", mission=0),
            make_task(
                ship_id=224,
                role="alchemy",
                mission=MISSION_GATHER_SUPPLIES,
                load={0x0F: 100},
                planet_load={0x1E: 200},
                reason="alchemy: load supplies",
            ),
            # A dry hull waiting at warp 0 is a support hold, not a role
            # change: mission 11 with no cargo and no tanker evidence.
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                reason="alchemy idle hold",
            ),
        ]
        for task in allowed:
            self.assertTrue(contract_allows_task(contract, task), task)

        denied = [
            make_task(
                ship_id=224,
                role="alchemy",
                mission=military.MISSION_COLONIZE,
                reason="colonize",
            ),
            make_task(
                ship_id=224,
                role="alchemy",
                mission=MISSION_GATHER_SUPPLIES,
                tow=5,
                reason="tow",
            ),
            make_task(
                ship_id=224,
                role="transport",
                mission=MISSION_GATHER_SUPPLIES,
                reason="transport supplies",
            ),
            make_task(
                ship_id=224,
                role="alchemy",
                mission=MISSION_GATHER_SUPPLIES,
                load={0x10: 50},
                reason="haul colonists",
            ),
            make_task(
                ship_id=224,
                role="alchemy",
                mission=MISSION_GATHER_SUPPLIES,
                unload={"S": 10},
                reason="unload",
            ),
            make_task(
                ship_id=224,
                role="alchemy",
                mission=MISSION_GATHER_SUPPLIES,
                load={0x1A: 10},
                reason="haul minerals",
            ),
            make_task(ship_id=224, role="attacker", mission=military.MISSION_KILL),
        ]
        for task in denied:
            self.assertFalse(contract_allows_task(contract, task), task)

    def test_fuel_op_is_allowed_but_fuel_abuse_is_not(self):
        contract = self._contract()
        allowed = [
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                load={0x0B: 120},
                reason="alchemy refuel: load fuel",
            ),
            make_task(
                ship_id=224,
                role="support",
                mission=MISSION_GATHER_FUEL,
                fuel_give=50,
                reason="alchemy refuel: receive fuel",
            ),
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                pair_role="receiver",
                pair_id="p1",
                reason="alchemy refuel: tanker pair",
            ),
        ]
        for task in allowed:
            self.assertTrue(contract_allows_task(contract, task), task)

        denied = [
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                load={0x0B: 120, 0x0F: 10},
                reason="alchemy refuel: load fuel",
            ),
            make_task(
                ship_id=224,
                role="transport",
                mission=MISSION_GATHER_FUEL,
                load={0x0B: 120},
                reason="alchemy refuel: load fuel",
            ),
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                load={0x0B: 120},
                tow=5,
                reason="alchemy refuel: load fuel",
            ),
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                load={0x0B: 120},
                reason="explore sector cargo refuel",
            ),
            # The same hold but moving: a mission-11 leg without fuel
            # evidence is not a wait.
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                speed=7,
                reason="alchemy idle hold",
            ),
            # A warp-0 hold never carries foreign cargo.
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                load={0x10: 10},
                reason="alchemy idle hold",
            ),
            make_task(
                ship_id=224,
                role="cruiser",
                mission=MISSION_GATHER_FUEL,
                load={0x0B: 120},
                reason="alchemy refuel: load fuel",
            ),
        ]
        for task in denied:
            self.assertFalse(contract_allows_task(contract, task), task)

    def test_ensure_contracts_sets_alchemy_gather_supplies(self):
        world = make_world(
            planets=[make_planet(1, owner=7)],
            ships=[make_ship(224, 7, hull=105)],
            player=7,
            turn=8,
        )
        book = ContractBook()
        ensure_contracts(world, book, PHASE_LOGISTICS)
        contract = book.get(224)
        self.assertIsNotNone(contract)
        self.assertEqual(contract.role, ROLE_ALCHEMY)
        self.assertIn(MISSION_GATHER_SUPPLIES, contract.allowed_missions)

class TransitionTest(unittest.TestCase):
    def test_role_changes_only_by_explicit_transition(self):
        world = make_world(ships=[make_ship(1, 1, hull=1)], turn=3)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        original = book.get(1)
        self.assertEqual(original.role, ROLE_FIRST_WAVE_SCOUT)

        # A forbidden transition changes nothing.
        self.assertIsNone(
            transition_contract(
                book, 1, ROLE_ALCHEMY, turn=4, reason="not allowed"
            )
        )
        self.assertEqual(book.get(1), original)
        self.assertNotIn(1, book.history)

        # The scout stage cannot be skipped.
        self.assertIsNone(
            transition_contract(
                book, 1, ROLE_OTHER, turn=4, reason="skip scout"
            )
        )
        self.assertEqual(book.get(1), original)
        self.assertNotIn(1, book.history)

        # ensure_contracts on the next turn keeps the old contract.
        next_turn = make_world(ships=[make_ship(1, 1, hull=1)], turn=4)
        ensure_contracts(next_turn, book, PHASE_RECON)
        self.assertEqual(book.get(1), original)

        # The declared first-wave -> scout transition works and is logged.
        scouted = transition_contract(
            book,
            1,
            ROLE_SCOUT,
            turn=5,
            reason="recon complete",
            rule_ref="L1:recon-complete",
            phase=PHASE_COLONIZATION,
        )
        self.assertIsNotNone(scouted)
        self.assertEqual(scouted.role, ROLE_SCOUT)
        self.assertEqual(scouted.phase, PHASE_COLONIZATION)
        self.assertEqual(scouted.created_turn, 3)
        self.assertEqual(scouted.note, "recon complete")
        entry = book.history[1][-1]
        self.assertEqual(entry["from_role"], ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(entry["to_role"], ROLE_SCOUT)
        self.assertEqual(entry["turn"], 5)
        self.assertEqual(entry["reason"], "recon complete")
        self.assertEqual(entry["rule_ref"], "L1:recon-complete")

        # Scout -> other is only ever an explicit call.
        moved = transition_contract(
            book, 1, ROLE_OTHER, turn=6, reason="role cycle done"
        )
        self.assertIsNotNone(moved)
        self.assertEqual(moved.role, ROLE_OTHER)

        # Other may specialise again; the reserve role is the only hub.
        cargo = transition_contract(
            book, 1, ROLE_FREIGHTER, turn=7, reason="now a hauler"
        )
        self.assertEqual(cargo.role, ROLE_FREIGHTER)
        self.assertEqual(cargo.created_turn, 3)
        self.assertIsNone(
            transition_contract(book, 99, ROLE_OTHER, turn=7, reason="ghost")
        )

    def test_first_wave_to_scout_transition_updates_phase_and_history(self):
        world = make_world(ships=[make_ship(1, 1, hull=1)], turn=3)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        original = book.get(1)
        self.assertEqual(original.role, ROLE_FIRST_WAVE_SCOUT)

        moved = transition_contract(
            book,
            1,
            ROLE_SCOUT,
            turn=9,
            reason="recon complete",
            rule_ref="L1:recon-complete",
            phase=PHASE_COLONIZATION,
        )
        self.assertIsNotNone(moved)
        self.assertEqual(moved.role, ROLE_SCOUT)
        self.assertEqual(moved.phase, PHASE_COLONIZATION)
        self.assertEqual(moved.owner, OWNER_RECON)
        self.assertEqual(moved.created_turn, original.created_turn)
        self.assertEqual(moved.allowed_task_roles, ("scout",))
        self.assertEqual(
            moved.allowed_missions,
            (MISSION_EXPLORE, MISSION_SENSOR_SWEEP, MISSION_GATHER_FUEL),
        )
        entry = book.history[1][-1]
        self.assertEqual(entry["from_role"], ROLE_FIRST_WAVE_SCOUT)
        self.assertEqual(entry["to_role"], ROLE_SCOUT)
        self.assertEqual(entry["turn"], 9)
        self.assertEqual(entry["rule_ref"], "L1:recon-complete")

        # ensure_contracts never rewrites an existing contract, so the
        # role survives the next turn even in another phase.
        next_turn = make_world(ships=[make_ship(1, 1, hull=1)], turn=10)
        ensure_contracts(next_turn, book, PHASE_LOGISTICS)
        self.assertEqual(book.get(1), moved)

    def test_first_wave_cannot_skip_the_scout_stage(self):
        world = make_world(ships=[make_ship(1, 1, hull=1)], turn=3)
        book = ContractBook()
        ensure_contracts(world, book, PHASE_RECON)
        original = book.get(1)
        self.assertIsNone(
            transition_contract(book, 1, ROLE_OTHER, turn=4, reason="skip")
        )
        self.assertEqual(book.get(1), original)
        self.assertNotIn(1, book.history)

        scout = transition_contract(
            book,
            1,
            ROLE_SCOUT,
            turn=5,
            reason="recon complete",
            phase=PHASE_COLONIZATION,
        )
        self.assertIsNotNone(scout)
        other = transition_contract(
            book, 1, ROLE_OTHER, turn=6, reason="explicit retire"
        )
        self.assertIsNotNone(other)
        self.assertEqual(other.role, ROLE_OTHER)
        # ``other`` is still unrestricted, whatever the task.
        combat = make_task(role="attacker", mission=military.MISSION_KILL)
        self.assertTrue(contract_allows_task(other, combat))

    def test_scout_without_phase_defaults_to_colonization(self):
        # A book entry without a phase (e.g. a minimal JSON file): the scout
        # contract falls back to colonization, never to recon.
        book = ContractBook.from_json(
            {"ships": {"1": {"ship_id": 1, "role": ROLE_OTHER}}}
        )
        self.assertEqual(book.get(1).phase, "")
        moved = transition_contract(
            book, 1, ROLE_SCOUT, turn=7, reason="become scout"
        )
        self.assertIsNotNone(moved)
        self.assertEqual(moved.phase, PHASE_COLONIZATION)
        self.assertNotEqual(moved.phase, PHASE_RECON)


class ImportSmokeTest(unittest.TestCase):
    def test_no_circular_import_and_mirrored_missions(self):
        # Both imports already happened at module level; the point is that
        # ship_contracts does not pull military/expansion into its namespace.
        self.assertNotIn("HULLS", vars(ship_contracts))
        self.assertNotIn("LIGHT_SCOUT_MASS", vars(ship_contracts))
        self.assertEqual(ship_contracts.MISSION_EXPLORE, military.MISSION_EXPLORE)
        self.assertEqual(
            ship_contracts.MISSION_GATHER_FUEL, military.MISSION_GATHER_FUEL
        )
        self.assertEqual(
            ship_contracts.MISSION_SPECIAL, military.MISSION_SPECIAL
        )


if __name__ == "__main__":
    unittest.main()
