"""Contract regressions from the second strict probe of seed 1001.

Three real planner outputs were counted as contract violations although they
are the hull's own job:

* an alchemy hull waiting for fuel at warp 0 (mission 11, no cargo, no
  tanker pair yet),
* a first-wave scout carrying colonists, labelled ``colonizer`` by the
  allocator,
* a dry freighter holding at warp 0 for a tanker.

Each legal case is paired with its abuse analogue: a moving mission 11, a
cargo/sweep/combat task with colonists, a moving explore leg under the same
``dry`` reason.  The general bans (transport/colonize/tow/combat/foreign
cargo) must stay in force.
"""

import unittest
from dataclasses import replace

from tests.test_bot_military import make_planet, make_ship, make_world
from vgap_bot import military
from vgap_bot.ship_contracts import (
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    MISSION_SENSOR_SWEEP,
    OWNER_LOGISTICS,
    OWNER_RECON,
    OWNER_SUPPORT,
    PHASE_COLONIZATION,
    PHASE_LOGISTICS,
    ROLE_ALCHEMY,
    ROLE_FIRST_WAVE_SCOUT,
    ROLE_FREIGHTER,
    ROLE_SCOUT,
    ContractBook,
    ShipContract,
    contract_allows_task,
    filter_tasks_by_contracts,
)

MISSION_KILL = military.MISSION_KILL
SHIP_FUEL = 0x0B
PLANET_FUEL = 0x19
SHIP_COLONISTS = 0x10
PLANET_COLONISTS = 0x1D


def make_task(ship_id: int = 1, role: str = "scout", mission: int = 0, **kwargs):
    kwargs.setdefault("waypoint", None)
    kwargs.setdefault("target_id", 0)
    kwargs.setdefault("enemy", 0)
    kwargs.setdefault("speed", 0)
    kwargs.setdefault("reason", "")
    return military.ShipTask(
        ship_id=ship_id, role=role, mission=mission, **kwargs
    )


def scout_contract(ship_id: int = 1) -> ShipContract:
    return ShipContract(
        ship_id=ship_id,
        role=ROLE_SCOUT,
        phase=PHASE_COLONIZATION,
        owner=OWNER_RECON,
        created_turn=0,
        allowed_task_roles=("scout",),
        allowed_missions=(
            MISSION_EXPLORE,
            MISSION_SENSOR_SWEEP,
            MISSION_GATHER_FUEL,
        ),
    )


def alchemy_contract(ship_id: int = 224) -> ShipContract:
    return ShipContract(
        ship_id=ship_id,
        role=ROLE_ALCHEMY,
        phase="support",
        owner=OWNER_SUPPORT,
        created_turn=8,
        allowed_task_roles=("alchemy", "support"),
        allowed_missions=(MISSION_GATHER_FUEL, 15),
    )


def freighter_contract(ship_id: int = 10) -> ShipContract:
    return ShipContract(
        ship_id=ship_id,
        role=ROLE_FREIGHTER,
        phase=PHASE_LOGISTICS,
        owner=OWNER_LOGISTICS,
        created_turn=4,
        allowed_task_roles=("freighter", "logistics", "transport"),
        allowed_missions=(),
    )


class AlchemyFuelHoldTest(unittest.TestCase):
    """A parked alchemy hull waiting for fuel is not a role change."""

    def test_warp0_mission11_hold_is_kept(self):
        contract = alchemy_contract()
        task = make_task(
            ship_id=224,
            role="refuel",
            mission=MISSION_GATHER_FUEL,
            speed=0,
            reason="idle: dry at own planet, hold for fuel",
        )
        self.assertTrue(contract_allows_task(contract, task))
        book = ContractBook()
        book.ships[224] = contract
        kept, violations = filter_tasks_by_contracts(
            None, [task], {}, book, PHASE_LOGISTICS
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])

    def test_warp0_hold_may_carry_fuel_or_supplies_only(self):
        contract = alchemy_contract()
        for cargo in (
            {"load": {SHIP_FUEL: 120}},
            {"load": {SHIP_FUEL: 120}, "planet_load": {PLANET_FUEL: 500}},
            {"load": {0x0F: 100}, "planet_load": {0x1E: 300}},
        ):
            task = make_task(
                ship_id=224,
                role="support",
                mission=MISSION_GATHER_FUEL,
                speed=0,
                reason="alchemy hold for conversion",
                **cargo,
            )
            self.assertTrue(
                contract_allows_task(contract, task),
                f"hold with {cargo} was rejected",
            )

    def test_moving_mission11_without_evidence_is_rejected(self):
        contract = alchemy_contract()
        task = make_task(
            ship_id=224,
            role="refuel",
            mission=MISSION_GATHER_FUEL,
            speed=7,
            reason="idle: dry at own planet, hold for fuel",
        )
        self.assertFalse(contract_allows_task(contract, task))

    def test_hold_with_foreign_cargo_tow_or_explore_reason_is_rejected(self):
        contract = alchemy_contract()
        rejected = [
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                speed=0,
                load={SHIP_COLONISTS: 10},
                reason="alchemy hold",
            ),
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                speed=0,
                tow=5,
                reason="alchemy hold",
            ),
            make_task(
                ship_id=224,
                role="refuel",
                mission=MISSION_GATHER_FUEL,
                speed=0,
                reason="explore sector on the way",
            ),
            make_task(
                ship_id=224,
                role="transport",
                mission=MISSION_GATHER_FUEL,
                speed=0,
                reason="alchemy hold",
            ),
        ]
        for task in rejected:
            self.assertFalse(contract_allows_task(contract, task), task)


class FreighterDryHoldTest(unittest.TestCase):
    """A dry freighter waiting for a tanker is support, not a scout."""

    def test_dry_wait_at_warp0_is_kept(self):
        contract = freighter_contract()
        for reason in (
            "dry: waiting for tanker #350 (reviewed in 12 turns, ~4 turns, 52 kt)",
            "dry 8 turns and no tanker can reach: write the wait off; waited 8 "
            "turns; role defender -> tanker; defend/merge at #7",
            "idle: dry defender at #7: no fuel left; nearest fuel source #9 at 12 ly",
        ):
            task = make_task(
                ship_id=10,
                role="refuel",
                mission=MISSION_EXPLORE,
                speed=0,
                reason=reason,
            )
            self.assertTrue(
                contract_allows_task(contract, task), f"hold rejected: {reason}"
            )

    def test_mission0_wait_is_kept(self):
        contract = freighter_contract()
        task = make_task(
            ship_id=10,
            role="garrison",
            mission=0,
            speed=0,
            reason="dry: waiting for tanker #350",
        )
        self.assertTrue(contract_allows_task(contract, task))

    def test_moving_explore_under_the_dry_reason_is_rejected(self):
        contract = freighter_contract()
        task = make_task(
            ship_id=10,
            role="refuel",
            mission=MISSION_EXPLORE,
            speed=6,
            waypoint=(1200, 1000),
            reason="dry: waiting for tanker #350",
        )
        self.assertFalse(contract_allows_task(contract, task))

    def test_empty_freighter_scout_is_still_rejected(self):
        contract = freighter_contract()
        task = make_task(
            ship_id=10,
            role="scout",
            mission=MISSION_EXPLORE,
            speed=0,
            reason="idle: scout planet #5",
        )
        self.assertFalse(contract_allows_task(contract, task))

    def test_dry_hold_with_foreign_cargo_is_rejected(self):
        contract = freighter_contract()
        task = make_task(
            ship_id=10,
            role="refuel",
            mission=MISSION_EXPLORE,
            speed=0,
            load={SHIP_COLONISTS: 10},
            reason="dry: waiting for tanker #350",
        )
        self.assertFalse(contract_allows_task(contract, task))


class FirstWaveColonistCycleTest(unittest.TestCase):
    """The real first-wave colony cycle is a scout job, not a cargo run."""

    def _world(self, colonists: int = 40):
        home = make_planet(Id=5, owner=1, colonists=5000)
        home.position = (1000, 1000)
        ship = make_ship(1, hull=1, xShip=1000, yShip=1000, col=colonists)
        return make_world([home], [ship], target_positions={5: (1000, 1000)})

    def test_carry_leg_with_real_colonists_is_kept(self):
        world = self._world(40)
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="colonizer",
            mission=MISSION_EXPLORE,
            speed=7,
            waypoint=(1200, 1000),
            target_id=340,
            reason="first wave: carry 40 colonists to planet #340 (1 per planet)",
        )
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="colonizer", priority=1, reason="carrying colonists"
            )
        }
        self.assertTrue(contract_allows_task(contract, task, assignments, world))
        book = ContractBook()
        book.ships[1] = contract
        kept, violations = filter_tasks_by_contracts(
            world, [task], assignments, book, PHASE_COLONIZATION
        )
        self.assertEqual(kept, [task])
        self.assertEqual(violations, [])

    def test_carry_leg_without_colonists_is_rejected(self):
        world = self._world(0)
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="colonizer",
            mission=MISSION_EXPLORE,
            speed=7,
            target_id=340,
            reason="first wave: carry 0 colonists to planet #340 (1 per planet)",
        )
        self.assertFalse(contract_allows_task(contract, task, {}, world))

    def test_carry_leg_with_foreign_cargo_is_rejected(self):
        world = self._world(40)
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="colonizer",
            mission=MISSION_EXPLORE,
            speed=7,
            target_id=340,
            load={0x1A: 10},  # tritanium
            reason="first wave: carry 40 colonists to planet #340 (1 per planet)",
        )
        self.assertFalse(contract_allows_task(contract, task, {}, world))

    def test_drop_leg_is_kept_but_a_bare_colonist_load_is_not(self):
        world = self._world(26)
        contract = scout_contract()
        drop = make_task(
            ship_id=1,
            role="colonizer",
            mission=MISSION_GATHER_FUEL,
            speed=5,
            target_id=238,
            load={SHIP_COLONISTS: 26},
            unload={"Col": 1},
            reason=(
                "first wave: drop 1 colonist at #238, beam up fuel, "
                "next planet #153 (26 colonists left)"
            ),
        )
        self.assertTrue(contract_allows_task(contract, drop, {}, world))
        bare_load = make_task(
            ship_id=1,
            role="colonizer",
            mission=MISSION_GATHER_FUEL,
            speed=5,
            load={SHIP_COLONISTS: 26},
            reason="first wave: load colonists at 5",
        )
        self.assertFalse(contract_allows_task(contract, bare_load, {}, world))

    def test_cargo_sweep_with_colonists_stays_rejected(self):
        world = self._world(40)
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="scout",
            mission=MISSION_SENSOR_SWEEP,
            speed=0,
            load={SHIP_COLONISTS: 10},
            reason="idle: sensor sweep in place",
        )
        assignments = {
            1: military.RoleAssignment(
                ship_id=1, role="colonizer", priority=1, reason="carrying colonists"
            )
        }
        self.assertFalse(contract_allows_task(contract, task, assignments, world))

    def test_combat_tow_and_transport_labels_are_not_laundered(self):
        world = self._world(40)
        contract = scout_contract()
        reason = "first wave: carry 40 colonists to planet #340 (1 per planet)"
        rejected = [
            make_task(
                ship_id=1,
                role="scout",
                mission=MISSION_KILL,
                speed=7,
                reason=reason,
            ),
            make_task(
                ship_id=1,
                role="scout",
                mission=MISSION_EXPLORE,
                speed=7,
                tow=7,
                reason=reason,
            ),
            make_task(
                ship_id=1,
                role="transport",
                mission=MISSION_EXPLORE,
                speed=7,
                target_id=340,
                reason=reason,
            ),
        ]
        for task in rejected:
            self.assertFalse(contract_allows_task(contract, task, {}, world), task)

    def test_carry_without_a_ship_record_is_not_guessed(self):
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="colonizer",
            mission=MISSION_EXPLORE,
            speed=7,
            target_id=340,
            reason="first wave: carry 40 colonists to planet #340 (1 per planet)",
        )
        self.assertFalse(contract_allows_task(contract, task, {}, None))


class ScoutDryHoldTest(unittest.TestCase):
    """A dry scout waiting at warp 0 for a tanker is support, not a scout job."""

    def _dry_hold(self, contract, reason: str, **kwargs):
        return make_task(
            ship_id=contract.ship_id,
            role=kwargs.pop("role", "refuel"),
            mission=MISSION_GATHER_FUEL,
            speed=0,
            reason=reason,
            **kwargs,
        )

    def test_dry_wait_mission11_warp0_is_kept(self):
        contracts = (
            scout_contract(),
            replace(scout_contract(), role=ROLE_FIRST_WAVE_SCOUT),
        )
        reasons = (
            "dry: waiting for tanker #236 (reviewed in 12 turns, ~4 turns, 52 kt)",
            "dry 8 turns and no tanker can reach: write the wait off",
            "idle: dry at own planet, no tanker in range",
        )
        for contract in contracts:
            for reason in reasons:
                task = self._dry_hold(contract, reason)
                self.assertTrue(
                    contract_allows_task(contract, task),
                    f"{contract.role}: hold rejected: {reason}",
                )

    def test_fuel_only_hold_is_kept(self):
        contract = scout_contract()
        task = self._dry_hold(
            contract,
            "dry: waiting for tanker #236",
            role="support",
            load={SHIP_FUEL: 20},
            planet_load={PLANET_FUEL: 120},
        )
        self.assertTrue(contract_allows_task(contract, task))

    def test_moving_mission11_without_evidence_is_rejected(self):
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="refuel",
            mission=MISSION_GATHER_FUEL,
            speed=7,
            waypoint=(1200, 1000),
            reason="dry: waiting for tanker #236",
        )
        self.assertFalse(contract_allows_task(contract, task))

    def test_mission11_with_foreign_cargo_is_rejected(self):
        contract = scout_contract()
        task = self._dry_hold(
            contract, "dry: waiting for tanker #236", load={SHIP_COLONISTS: 10}
        )
        self.assertFalse(contract_allows_task(contract, task))

    def test_combat_mission4_is_rejected(self):
        contract = scout_contract()
        task = make_task(
            ship_id=1,
            role="scout",
            mission=MISSION_KILL,
            speed=0,
            reason="dry: waiting for tanker #236",
        )
        self.assertFalse(contract_allows_task(contract, task))


if __name__ == "__main__":
    unittest.main()
