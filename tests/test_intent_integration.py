"""Integration tests for the TaskLedger wiring in ``player.py`` (T4).

No PHost: synthetic worlds cover the economy preemption/claim/release hooks,
the pair fuel reservation in ``_merge_planet_cargo``, the turn-summary
aggregate and the task metadata of the safety-net decisions.  One real RST
(``games/G1`` copied to a temporary directory) covers the late ledger save,
the unchanged commands in shadow and the memory between two turns.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vgap_bot.economy import EconomyPlan, EconomySettings, ShipPlan, plan_economy
from vgap_bot.military import (
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    MISSION_KILL,
    MilitaryPlan,
    MilitarySettings,
    ShipTask,
    plan_military,
)
from vgap_bot.model import Planet, RstFile, Ship, TrnCommand
from vgap_bot.player import (
    PlayerBot,
    TurnPlan,
    _enforce_paired_fuel,
    _merge_planet_cargo,
    _save_intent_ledger,
    build_commands,
    ensure_command_decisions,
    turn_summary,
)
from vgap_bot.rst import parse_rst
from vgap_bot.task_ledger import ShipIntent, TaskLedger
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"


# ---------------------------------------------------------------------------
# Synthetic helpers (same shapes as tests/test_bot_military.py)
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


def make_world(
    planets=(),
    ships=(),
    *,
    player: int = 1,
    turn: int = 1,
    targets=None,
) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=player,
        turn=turn,
        rst=RstFile(),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={},
        map=GameMap(target_positions=targets or {}),
    )


def intent_file(directory: Path, race: int = 1) -> Path:
    return directory / f".mp_player-intents-{race}.json"


# ---------------------------------------------------------------------------
# Economy arbitration hooks in build_commands
# ---------------------------------------------------------------------------
class EconomyPreemptionTests(unittest.TestCase):
    """Economy taking a military hold from the ledger point of view."""

    def _plan(self, ledger=None) -> TurnPlan:
        planet = make_planet(Id=7, Tmined=0)
        ship = make_ship(9, hull=17, eleT=50)
        world = make_world([planet], [ship], targets={7: (100, 100)})
        economy = EconomyPlan(
            ships=[
                ShipPlan(ship_id=9, unload_planet=7, unload={"T": 10})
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
        if ledger is not None:
            military.ledger = ledger
        return TurnPlan(world=world, economy=economy, military=military)

    def test_preemption_is_recorded_and_commands_are_unchanged(self):
        baseline = build_commands(self._plan())
        ledger = TaskLedger(mode="shadow", turn=1, next_seq=100)
        ledger.ships[9] = ShipIntent(
            ship_id=9,
            task_id="T1-9-0099",
            owner="idle",
            mission=MISSION_EXPLORE,
            status="active",
        )
        commands = build_commands(self._plan(ledger))
        # Shadow: the economy still wins exactly like without a ledger.
        self.assertEqual(commands, baseline)
        intent = ledger.ships[9]
        self.assertEqual(intent.owner, "economy")
        self.assertEqual(intent.event, "preempted")
        self.assertEqual(intent.prior_task_id, "T1-9-0099")
        self.assertEqual(intent.prior_owner, "idle")
        # T1 semantics: ``by`` alone means "owner:economy" is the winner;
        # passing the losing task id here would name the loser as winner.
        self.assertEqual(intent.preempted_by, "owner:economy")
        self.assertEqual(intent.history[-1]["event"], "preempted")
        self.assertTrue(
            any(entry["event"] == "preempted" for entry in ledger.events)
        )

    def test_economy_mission_decision_carries_the_task_record(self):
        ledger = TaskLedger(mode="shadow", turn=1, next_seq=100)
        decisions: list = []
        build_commands(self._plan(ledger), decisions=decisions)
        mission = next(
            decision
            for decision in decisions
            if (decision.actor or {}).get("id") == 9
            and decision.command["code"] == 0x04
        )
        self.assertEqual(mission.task["owner"], "economy")
        self.assertEqual(mission.task["event"], "preempted")
        self.assertEqual(mission.task["status"], "preempted")

    def test_off_mode_records_nothing(self):
        ledger = TaskLedger(mode="off", turn=1)
        before = json.dumps(ledger.to_json(), sort_keys=True)
        commands = build_commands(self._plan(ledger))
        self.assertTrue(commands)
        self.assertEqual(json.dumps(ledger.to_json(), sort_keys=True), before)
        self.assertEqual(ledger.events, [])


class EconomyClaimReleaseTests(unittest.TestCase):
    """``owner=economy`` is persisted for orders without a military task."""

    def _plan(
        self,
        ledger: TaskLedger,
        *,
        ships,
        economy_ships,
        tasks=(),
    ) -> TurnPlan:
        world = make_world(
            [make_planet(Id=7)], ships, targets={7: (100, 100)}
        )
        return TurnPlan(
            world=world,
            economy=EconomyPlan(ships=list(economy_ships)),
            military=MilitaryPlan(tasks=list(tasks), ledger=ledger),
        )

    def test_economy_order_without_military_task_is_claimed(self):
        ledger = TaskLedger(mode="shadow", turn=3)
        plan = self._plan(
            ledger,
            ships=[make_ship(9, hull=17, eleT=50)],
            economy_ships=[
                ShipPlan(ship_id=9, unload_planet=7, unload={"T": 10})
            ],
        )
        build_commands(plan)
        intent = ledger.ships[9]
        self.assertEqual(intent.owner, "economy")
        self.assertEqual(intent.status, "active")
        self.assertEqual(intent.target_id, 7)
        # A second call in the same turn is a no-op (no event-ring spam).
        history = len(intent.history)
        events = len(ledger.events)
        build_commands(plan)
        self.assertEqual(len(intent.history), history)
        self.assertEqual(len(ledger.events), events)

    def test_economy_intent_without_an_order_is_released(self):
        ledger = TaskLedger(mode="shadow", turn=3)
        ledger.ships[8] = ShipIntent(
            ship_id=8, task_id="T3-8-0001", owner="economy", status="active"
        )
        plan = self._plan(
            ledger,
            ships=[make_ship(9, hull=17, eleT=50)],
            economy_ships=[
                ShipPlan(ship_id=9, unload_planet=7, unload={"T": 10})
            ],
        )
        build_commands(plan)
        self.assertEqual(ledger.ships[8].status, "released")
        self.assertEqual(ledger.ships[8].event, "released")

    def test_military_task_is_not_claimed_by_economy(self):
        ledger = TaskLedger(mode="shadow", turn=3)
        plan = self._plan(
            ledger,
            ships=[make_ship(9, hull=2, wbanks=4, tube=2, eleN=200)],
            economy_ships=[
                ShipPlan(ship_id=9, unload_planet=7, unload={"T": 10})
            ],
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
            ],
        )
        build_commands(plan)
        self.assertNotEqual(
            getattr(ledger.ships.get(9), "owner", ""), "economy"
        )


# ---------------------------------------------------------------------------
# Pair fuel reservation in _merge_planet_cargo
# ---------------------------------------------------------------------------
class PairFuelReservationTests(unittest.TestCase):
    """A balanced ship-to-ship pair keeps its fuel only in enforce."""

    def _loads(self, mode: str) -> dict[int, int]:
        planet = make_planet(Id=7, Nmined=60)
        receiver = make_ship(10, eleN=0)
        giver = make_ship(11, eleN=100)
        other = make_ship(9, eleN=0)
        world = make_world(
            [planet], [receiver, giver, other], targets={7: (100, 100)}
        )
        military = MilitaryPlan()
        if mode != "off":
            ledger = TaskLedger(mode=mode, turn=1)
            ledger.ships[10] = ShipIntent(
                ship_id=10,
                task_id="T1-10-0001",
                owner="tanker",
                pair_id="P1-10-11",
                pair_role="receiver",
            )
            ledger.ships[11] = ShipIntent(
                ship_id=11,
                task_id="T1-11-0002",
                owner="tanker",
                pair_id="P1-10-11",
                pair_role="giver",
            )
            military.ledger = ledger
        plan = TurnPlan(
            world=world, economy=EconomyPlan(), military=military
        )
        commands = [
            TrnCommand.words(0x02, 10, 5),
            TrnCommand.words(0x03, 10, 10, 10),
            TrnCommand.words(0x04, 10, 11),
            TrnCommand.words(0x0B, 10, 50),  # receiver: +50
            TrnCommand.words(0x0B, 11, 50),  # giver: -50
            TrnCommand.words(0x0B, 9, 50),   # plain planet load
        ]
        merged = _merge_planet_cargo(plan, commands)
        # No mission/speed/waypoint is ever changed by the trim (I7).
        for command in merged:
            if command.code in (0x02, 0x03, 0x04):
                self.assertIn(command, commands)
        return {
            command.target_id: command.params[0]
            for command in merged
            if command.code == 0x0B
        }

    def test_off_trims_the_pair_like_before(self):
        self.assertEqual(self._loads("off"), {9: 30, 10: 0, 11: 50})

    def test_shadow_keeps_the_old_trim(self):
        self.assertEqual(self._loads("shadow"), {9: 30, 10: 0, 11: 50})

    def test_enforce_reserves_the_balanced_pair(self):
        # The receiver is not counted as a planet load and is never
        # trimmed; the plain load absorbs the excess instead.
        self.assertEqual(self._loads("enforce"), {9: 30, 10: 50, 11: 50})

    def _receiver_loads(
        self, mode: str, *, from_task: bool = False
    ) -> dict[int, int]:
        planet = make_planet(Id=7, Nmined=100)
        receiver = make_ship(10, eleN=0)
        giver = make_ship(11, eleN=100)
        other = make_ship(9, eleN=0)
        world = make_world(
            [planet], [receiver, giver, other], targets={7: (100, 100)}
        )
        military = MilitaryPlan()
        if from_task:
            # T3 writes the pair identity on the task itself.
            military.tasks = [
                ShipTask(
                    ship_id=10,
                    role="tanker",
                    mission=MISSION_GATHER_FUEL,
                    waypoint=None,
                    target_id=0,
                    enemy=0,
                    speed=0,
                    reason="dry hold",
                    pair_id="P1-10-11",
                    pair_role="receiver",
                    fuel_target=50,
                )
            ]
        if mode != "off":
            ledger = TaskLedger(mode=mode, turn=1)
            if not from_task:
                ledger.ships[10] = ShipIntent(
                    ship_id=10,
                    task_id="T1-10-0001",
                    owner="tanker",
                    pair_id="P1-10-11",
                    pair_role="receiver",
                )
            ledger.ships[11] = ShipIntent(
                ship_id=11,
                task_id="T1-11-0002",
                owner="tanker",
                pair_id="P1-10-11",
                pair_role="giver",
            )
            military.ledger = ledger
        plan = TurnPlan(
            world=world, economy=EconomyPlan(), military=military
        )
        commands = [
            TrnCommand.words(0x0B, 10, 50),
            TrnCommand.words(0x0B, 11, 50),
            TrnCommand.words(0x0B, 9, 50),
        ]
        merged = _merge_planet_cargo(plan, commands)
        return {
            command.target_id: command.params[0]
            for command in merged
            if command.code == 0x0B
        }

    def test_enforce_never_trims_a_balanced_half(self):
        # The receiving half of a balanced 0x0B transfer is not a planet
        # load: it is not counted against the stock and never trimmed.
        self.assertEqual(
            self._receiver_loads("off"), {9: 50, 10: 0, 11: 50}
        )
        self.assertEqual(
            self._receiver_loads("shadow"), {9: 50, 10: 0, 11: 50}
        )
        self.assertEqual(
            self._receiver_loads("enforce"), {9: 50, 10: 50, 11: 50}
        )

    def test_enforce_reads_the_pair_from_the_task(self):
        self.assertEqual(
            self._receiver_loads("shadow", from_task=True),
            {9: 50, 10: 0, 11: 50},
        )
        self.assertEqual(
            self._receiver_loads("enforce", from_task=True),
            {9: 50, 10: 50, 11: 50},
        )


# ---------------------------------------------------------------------------
# Pair halves never move the planet fuel order in enforce
# ---------------------------------------------------------------------------
class PairPlanetOrderTests(unittest.TestCase):
    """A ship-to-ship 0x0B transfer must not create a phantom 0x19 dump.

    The final cargo ledger applies the halves one by one with a clamp; when
    the receiver came first, the clamp dropped the tanker's negative value
    and the giver then dumped ``gave`` on a planet that got nothing.
    """

    def _merge(
        self, mode: str, commands, ships, pairs, stock: int = 0
    ) -> list[TrnCommand]:
        world = make_world(
            [make_planet(Id=7, Nmined=stock)],
            ships,
            targets={7: (100, 100)},
        )
        military = MilitaryPlan()
        if mode != "off":
            ledger = TaskLedger(mode=mode, turn=1)
            for ship_id, (pair_id, role) in pairs.items():
                ledger.ships[ship_id] = ShipIntent(
                    ship_id=ship_id,
                    task_id=f"T1-{ship_id}-0001",
                    owner="tanker",
                    pair_id=pair_id,
                    pair_role=role,
                )
            military.ledger = ledger
        plan = TurnPlan(
            world=world, economy=EconomyPlan(), military=military
        )
        return _merge_planet_cargo(plan, commands)

    @staticmethod
    def _planet_order(merged, planet_id: int = 7, code: int = 0x19):
        for command in merged:
            if command.code == code and command.target_id == planet_id:
                return int.from_bytes(command.payload[:4], "little")
        return None

    @staticmethod
    def _fuel(merged) -> dict[int, int]:
        return {
            command.target_id: command.params[0]
            for command in merged
            if command.code == 0x0B
        }

    def test_enforce_pair_does_not_book_a_planet_order(self):
        # Giver first: the pair is still a ship-to-ship transfer.
        merged = self._merge(
            "enforce",
            [
                TrnCommand.words(0x0B, 9, 0),
                TrnCommand.words(0x0B, 10, 100),
            ],
            [make_ship(9, eleN=100), make_ship(10, eleN=0)],
            {9: ("P1-9-10", "giver"), 10: ("P1-9-10", "receiver")},
        )
        self.assertIsNone(self._planet_order(merged))

    def test_pair_tagged_planet_load_keeps_its_planet_order(self):
        # The 0x0B is a load from the planet, not a transfer: the hull only
        # carries a stale pair tag.  Dropping it used to remove the 0x19 and
        # PHost materialized the fuel (s6001 t25 ship #39).
        merged = self._merge(
            "enforce",
            [TrnCommand.words(0x0B, 10, 35)],
            [make_ship(10, eleN=7)],
            {10: ("P1-10-11", "receiver")},
            stock=28,
        )
        self.assertIsNotNone(self._planet_order(merged))
        load = self._fuel(merged)[10] - 7
        self.assertLessEqual(load, 28)
        self.assertEqual(self._planet_order(merged), 28 - load)

    def test_stale_pair_after_split_is_a_planet_load(self):
        world = make_world(
            [make_planet(Id=7, Nmined=28)],
            [make_ship(10, eleN=7)],
            targets={7: (100, 100)},
        )
        ledger = TaskLedger(mode="enforce", turn=1)
        ledger.ships[10] = ShipIntent(
            ship_id=10,
            task_id="T1-10-0001",
            owner="tanker",
            pair_id="P1-10-11",
            pair_role="receiver",
            status="blocked",
            event="pair_split",
        )
        plan = TurnPlan(
            world=world,
            economy=EconomyPlan(),
            military=MilitaryPlan(ledger=ledger),
        )
        merged = _merge_planet_cargo(
            plan, [TrnCommand.words(0x0B, 10, 35)]
        )
        order = self._planet_order(merged)
        self.assertIsNotNone(order)
        self.assertLessEqual(self._fuel(merged)[10] - 7, 28)
        self.assertEqual(order, 28 - (self._fuel(merged)[10] - 7))

    def test_mixed_pair_transfer_and_pair_tagged_load(self):
        # One real ship-to-ship pair plus a planet load on a hull with a
        # stale pair tag: only the planet load moves the 0x19.
        merged = self._merge(
            "enforce",
            [
                TrnCommand.words(0x0B, 10, 50),  # balanced receiver
                TrnCommand.words(0x0B, 11, 50),  # balanced giver
                TrnCommand.words(0x0B, 12, 30),  # planet load, stale tag
            ],
            [
                make_ship(10, eleN=0),
                make_ship(11, eleN=100),
                make_ship(12, eleN=0),
            ],
            {
                10: ("P1-10-11", "receiver"),
                11: ("P1-10-11", "giver"),
                12: ("P1-12-13", "receiver"),
            },
            stock=100,
        )
        self.assertEqual(self._planet_order(merged), 100 - 30)
        self.assertEqual(
            self._fuel(merged), {10: 50, 11: 50, 12: 30}
        )

    def test_enforce_receiver_first_creates_no_planet_order(self):
        merged = self._merge(
            "enforce",
            [
                TrnCommand.words(0x0B, 10, 100),  # receiver first
                TrnCommand.words(0x0B, 9, 0),     # giver
            ],
            [make_ship(9, eleN=100), make_ship(10, eleN=0)],
            {9: ("P1-9-10", "giver"), 10: ("P1-9-10", "receiver")},
        )
        self.assertIsNone(self._planet_order(merged))
        self.assertEqual(self._fuel(merged), {10: 100, 9: 0})

    def test_plain_unload_still_writes_the_planet_order(self):
        # Control: a non-pair ship giving fuel to the planet keeps its 0x19.
        for mode in ("off", "enforce"):
            with self.subTest(mode=mode):
                merged = self._merge(
                    mode,
                    [TrnCommand.words(0x0B, 9, 0)],
                    [make_ship(9, eleN=100)],
                    {},
                )
                self.assertEqual(self._planet_order(merged), 100)

    def test_two_pairs_in_any_order_create_no_planet_order(self):
        merged = self._merge(
            "enforce",
            [
                TrnCommand.words(0x0B, 10, 100),  # pair A receiver first
                TrnCommand.words(0x0B, 9, 0),     # pair A giver
                TrnCommand.words(0x0B, 12, 0),    # pair B giver first
                TrnCommand.words(0x0B, 11, 100),  # pair B receiver
            ],
            [
                make_ship(9, eleN=100),
                make_ship(10, eleN=0),
                make_ship(11, eleN=0),
                make_ship(12, eleN=100),
            ],
            {
                9: ("P1-9-10", "giver"),
                10: ("P1-9-10", "receiver"),
                11: ("P1-11-12", "receiver"),
                12: ("P1-11-12", "giver"),
            },
        )
        self.assertIsNone(self._planet_order(merged))
        self.assertEqual(
            self._fuel(merged), {10: 100, 9: 0, 12: 0, 11: 100}
        )

    def test_off_and_shadow_keep_the_old_order_dependent_result(self):
        for mode in ("off", "shadow"):
            with self.subTest(mode=mode):
                merged = self._merge(
                    mode,
                    [
                        TrnCommand.words(0x0B, 10, 100),
                        TrnCommand.words(0x0B, 9, 0),
                    ],
                    [make_ship(9, eleN=100), make_ship(10, eleN=0)],
                    {
                        9: ("P1-9-10", "giver"),
                        10: ("P1-9-10", "receiver"),
                    },
                )
                self.assertEqual(self._planet_order(merged), 100)

    def test_enforce_aggregates_mixed_loads_and_unloads(self):
        # Stock 0: ship 10 takes 100, ship 9 gives 100.  The aggregate is
        # order-independent and never above stock + incoming (100).
        results = []
        for commands in (
            [TrnCommand.words(0x0B, 10, 100), TrnCommand.words(0x0B, 9, 0)],
            [TrnCommand.words(0x0B, 9, 0), TrnCommand.words(0x0B, 10, 100)],
        ):
            merged = self._merge(
                "enforce",
                commands,
                [make_ship(9, eleN=100), make_ship(10, eleN=0)],
                {},
            )
            order = self._planet_order(merged)
            self.assertIsNotNone(order)
            self.assertLessEqual(order, 0 + 100)
            results.append((order, self._fuel(merged)))
        self.assertEqual(results[0], results[1])  # order-independent

    def test_enforce_planet_order_is_bounded_by_stock_plus_incoming(self):
        # Stock 10, a ship brings 100, another takes 20: the order is the
        # same whatever the command order and never exceeds 10 + 100.
        orders = []
        for commands in (
            [TrnCommand.words(0x0B, 9, 0), TrnCommand.words(0x0B, 10, 20)],
            [TrnCommand.words(0x0B, 10, 20), TrnCommand.words(0x0B, 9, 0)],
        ):
            merged = self._merge(
                "enforce",
                commands,
                [make_ship(9, eleN=100), make_ship(10, eleN=0)],
                {},
                stock=10,
            )
            order = self._planet_order(merged)
            self.assertLessEqual(order, 10 + 100)
            orders.append(order)
        self.assertEqual(orders[0], orders[1])

    def test_enforce_keeps_a_normal_unload_order(self):
        # Stock 100, the ship gives 40: the planet order is 140, not the
        # stock (the cap is an upper bound, not a clamp to the RST value).
        merged = self._merge(
            "enforce",
            [TrnCommand.words(0x0B, 9, 0)],
            [make_ship(9, eleN=40)],
            {},
            stock=100,
        )
        self.assertEqual(self._planet_order(merged), 140)


# ---------------------------------------------------------------------------
# Economy never takes one half of a pair in enforce
# ---------------------------------------------------------------------------
class PairEconomyProtectionTests(unittest.TestCase):
    """The economy offer loses against a pair half in enforce."""

    def _plan(self, ledger=None) -> TurnPlan:
        planet = make_planet(Id=7, Tmined=0)
        giver = make_ship(9, hull=17, eleT=50)
        receiver = make_ship(10, hull=17, eleN=10)
        world = make_world(
            [planet], [giver, receiver], targets={7: (100, 100)}
        )
        economy = EconomyPlan(
            ships=[
                ShipPlan(ship_id=9, unload_planet=7, unload={"T": 10})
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
                    reason="tanker hold",
                    pair_id="P1-9-10",
                    pair_role="giver",
                ),
                ShipTask(
                    ship_id=10,
                    role="freighter",
                    mission=MISSION_GATHER_FUEL,
                    waypoint=None,
                    target_id=0,
                    enemy=0,
                    speed=0,
                    reason="dry hold",
                    pair_id="P1-9-10",
                    pair_role="receiver",
                    fuel_target=40,
                ),
            ]
        )
        if ledger is not None:
            military.ledger = ledger
        return TurnPlan(world=world, economy=economy, military=military)

    @staticmethod
    def _mission(commands, ship_id: int) -> int:
        return next(
            command.params[0]
            for command in commands
            if command.code == 0x04 and command.target_id == ship_id
        )

    def test_shadow_keeps_the_old_override_and_records_it(self):
        baseline = build_commands(self._plan())
        ledger = TaskLedger(mode="shadow", turn=1, next_seq=2)
        ledger.ships[9] = ShipIntent(
            ship_id=9,
            task_id="T1-9-0001",
            owner="tanker",
            pair_id="P1-9-10",
            pair_role="giver",
        )
        commands = build_commands(self._plan(ledger))
        self.assertEqual(commands, baseline)
        self.assertEqual(self._mission(commands, 9), 0)  # economy hold won
        self.assertEqual(ledger.ships[9].owner, "economy")
        self.assertEqual(ledger.ships[9].event, "preempted")
        self.assertEqual(ledger.ships[9].pair_id, "P1-9-10")
        self.assertEqual(ledger.ships[9].prior_task_id, "T1-9-0001")

    def test_economy_decisions_carry_the_current_pair_record(self):
        ledger = TaskLedger(mode="shadow", turn=1)
        ledger.ships[9] = ShipIntent(
            ship_id=9,
            task_id="T1-9-0001",
            owner="economy",
            pair_id="P1-9-10",
            pair_role="giver",
        )
        decisions: list = []
        build_commands(self._plan(ledger), decisions=decisions)
        mission = next(
            decision
            for decision in decisions
            if (decision.actor or {}).get("id") == 9
            and decision.command["code"] == 0x04
        )
        self.assertEqual(mission.task.get("pair_id"), "P1-9-10")
        self.assertEqual(mission.task.get("owner"), "economy")

    def test_enforce_keeps_the_pair_half(self):
        ledger = TaskLedger(mode="enforce", turn=1)
        commands = build_commands(self._plan(ledger))
        self.assertEqual(self._mission(commands, 9), MISSION_EXPLORE)
        intent = ledger.ships.get(9)
        self.assertNotEqual(getattr(intent, "owner", ""), "economy")


# ---------------------------------------------------------------------------
# Final guard: a lone half of a 0x0B transfer is put back in enforce
# ---------------------------------------------------------------------------
class PairedFuelGuardTests(unittest.TestCase):
    def _plan(self, ledger, tasks) -> TurnPlan:
        world = make_world(
            [make_planet(Id=7)],
            [make_ship(9, eleN=100), make_ship(10, eleN=10)],
            targets={7: (100, 100)},
        )
        return TurnPlan(
            world=world,
            economy=EconomyPlan(),
            military=MilitaryPlan(tasks=list(tasks), ledger=ledger),
        )

    @staticmethod
    def _task(ship_id: int, **kwargs) -> ShipTask:
        values = {
            "ship_id": ship_id,
            "role": "logistics",
            "mission": MISSION_EXPLORE,
            "waypoint": None,
            "target_id": 0,
            "enemy": 0,
            "speed": 0,
            "reason": "pair",
        }
        values.update(kwargs)
        return ShipTask(**values)

    def test_lone_receiver_is_restored_in_enforce(self):
        ledger = TaskLedger(mode="enforce", turn=1)
        ledger.ships[9] = ShipIntent(
            ship_id=9,
            task_id="T1-9-0001",
            owner="tanker",
            pair_id="P1-9-10",
            pair_role="giver",
        )
        ledger.ships[10] = ShipIntent(
            ship_id=10,
            task_id="T1-10-0002",
            owner="tanker",
            pair_id="P1-9-10",
            pair_role="receiver",
        )
        plan = self._plan(
            ledger,
            [
                self._task(
                    10,
                    pair_id="P1-9-10",
                    pair_role="receiver",
                    fuel_target=40,
                )
            ],
        )
        commands = [TrnCommand.words(0x0B, 10, 40)]
        result = _enforce_paired_fuel(plan, commands)
        self.assertEqual(result[0].params[0], 10)  # back to the RST tank
        # The pair is only marked as pending, never released here.
        for ship_id in (9, 10):
            intent = ledger.ships[ship_id]
            self.assertNotEqual(intent.status, "released")
            self.assertEqual(intent.status, "blocked")
            self.assertEqual(intent.event, "pair_split")
            self.assertEqual(
                intent.deadline_turn, plan.world.turn + ledger.pair_grace
            )
        self.assertFalse(
            any(entry.get("event") == "pair_cancelled" for entry in ledger.events)
        )

    def test_balanced_transfer_survives(self):
        ledger = TaskLedger(mode="enforce", turn=1)
        plan = self._plan(
            ledger,
            [
                self._task(9, fuel_give=60, target_id=10),
                self._task(10, fuel_target=50),
            ],
        )
        commands = [
            TrnCommand.words(0x0B, 9, 60),
            TrnCommand.words(0x0B, 10, 50),
        ]
        result = _enforce_paired_fuel(plan, commands)
        self.assertEqual([command.params[0] for command in result], [60, 50])

    def test_pair_load_without_planet_source_is_restored(self):
        ledger = TaskLedger(mode="enforce", turn=1)
        ledger.ships[10] = ShipIntent(
            ship_id=10,
            task_id="T1-10-0001",
            owner="tanker",
            pair_id="P1-10-11",
            pair_role="receiver",
        )
        plan = self._plan(
            ledger,
            [self._task(10, pair_id="P1-10-11", pair_role="receiver")],
        )
        # Planet 7 has no fuel (Nmined=0): the +18 cannot come from anywhere.
        commands = [TrnCommand.words(0x0B, 10, 28)]
        result = _enforce_paired_fuel(plan, commands)
        self.assertEqual(result[0].params[0], 10)  # back to the RST tank
        intent = ledger.ships[10]
        self.assertNotEqual(intent.status, "released")
        self.assertEqual(intent.status, "blocked")
        self.assertEqual(intent.event, "pair_split")
        self.assertEqual(
            intent.deadline_turn, plan.world.turn + ledger.pair_grace
        )

    def test_pair_load_with_planet_source_survives(self):
        ledger = TaskLedger(mode="enforce", turn=1)
        ledger.ships[10] = ShipIntent(
            ship_id=10,
            task_id="T1-10-0001",
            owner="tanker",
            pair_id="P1-10-11",
            pair_role="receiver",
        )
        world = make_world(
            [make_planet(Id=7, Nmined=28)],
            [make_ship(10, eleN=0)],
            targets={7: (100, 100)},
        )
        plan = TurnPlan(
            world=world,
            economy=EconomyPlan(),
            military=MilitaryPlan(
                tasks=[
                    self._task(10, pair_id="P1-10-11", pair_role="receiver")
                ],
                ledger=ledger,
            ),
        )
        commands = [TrnCommand.words(0x0B, 10, 28)]
        result = _enforce_paired_fuel(plan, commands)
        self.assertEqual(result[0].params[0], 28)
        self.assertNotEqual(ledger.ships[10].event, "pair_split")

    def test_off_and_shadow_are_untouched(self):
        for mode in ("off", "shadow"):
            with self.subTest(mode=mode):
                ledger = (
                    None if mode == "off" else TaskLedger(mode=mode, turn=1)
                )
                plan = self._plan(
                    ledger, [self._task(10, fuel_target=40)]
                )
                commands = [TrnCommand.words(0x0B, 10, 40)]
                result = _enforce_paired_fuel(plan, commands)
                self.assertEqual(result[0].params[0], 40)


# ---------------------------------------------------------------------------
# Turn summary aggregate
# ---------------------------------------------------------------------------
class TurnSummaryLedgerTests(unittest.TestCase):
    def _plan(self, ledger=None, turn: int = 4) -> TurnPlan:
        planet = make_planet(
            Id=1,
            colonists=1000,
            factories=1,
            supplies=500,
            credits=5000,
        )
        world = make_world([planet], turn=turn)
        military = MilitaryPlan()
        if ledger is not None:
            military.ledger = ledger
        return TurnPlan(world=world, economy=EconomyPlan(), military=military)

    def _ledger(self, mode: str = "shadow") -> TaskLedger:
        ledger = TaskLedger(mode=mode, turn=4)
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T4-1-0001", owner="combat", status="active"
        )
        ledger.ships[2] = ShipIntent(
            ship_id=2,
            task_id="T4-2-0002",
            owner="tanker",
            status="blocked",
            deadline_turn=7,
        )
        ledger.ships[3] = ShipIntent(
            ship_id=3,
            task_id="T4-3-0003",
            owner="tanker",
            status="active",
            pair_id="P4-3-4",
        )
        world = SimpleNamespace(
            turn=4, ships={1: object(), 2: object(), 3: object()}, planets={}
        )
        task = ShipTask(
            ship_id=3,
            role="tanker",
            mission=11,
            waypoint=(1, 1),
            target_id=4,
            enemy=0,
            speed=5,
            reason="tanker run",
            pair_id="P4-3-4",
            pair_role="giver",
        )
        # Shadow reconcile records a pair_split violation for the lonely pair.
        ledger.reconcile(world, [task])
        return ledger

    def test_summary_carries_the_census_and_violations(self):
        ledger = self._ledger()
        summary = turn_summary(self._plan(ledger))
        self.assertEqual(summary.task["active"], 1)
        self.assertGreaterEqual(summary.task["blocked"], 1)
        self.assertGreaterEqual(summary.task["violations"]["pair_split"], 1)
        # The aggregate survives validation and the JSON shape.
        summary.validate()
        self.assertIn("task", summary.to_dict())

    def test_off_summary_is_unchanged(self):
        summary = turn_summary(self._plan())
        self.assertEqual(summary.task, {})
        self.assertNotIn("task", summary.to_dict())


# ---------------------------------------------------------------------------
# Safety-net decisions
# ---------------------------------------------------------------------------
class EnsureCommandDecisionsTests(unittest.TestCase):
    def _turn(self, ledger=None) -> TurnPlan:
        world = make_world(
            [make_planet(Id=7)],
            [make_ship(9, eleN=100)],
            targets={7: (100, 100)},
        )
        military = MilitaryPlan()
        if ledger is not None:
            military.ledger = ledger
        turn = TurnPlan(world=world, economy=EconomyPlan(), military=military)
        turn.commands = [TrnCommand.words(0x02, 9, 0)]
        return turn

    def test_fallback_decision_carries_the_task_record(self):
        ledger = TaskLedger(mode="shadow", turn=1)
        ledger.ships[9] = ShipIntent(
            ship_id=9, task_id="T1-9-0001", owner="combat", status="active"
        )
        turn = self._turn(ledger)
        ensure_command_decisions(turn)
        [decision] = turn.decisions
        self.assertEqual(decision.task["task_id"], "T1-9-0001")
        self.assertEqual(decision.task["owner"], "combat")

    def test_fallback_decision_has_no_task_without_a_ledger(self):
        turn = self._turn()
        ensure_command_decisions(turn)
        [decision] = turn.decisions
        self.assertEqual(decision.task, {})


# ---------------------------------------------------------------------------
# Violation flow: plan_military -> turn_summary -> drain/save
# ---------------------------------------------------------------------------
class ViolationFlowTests(unittest.TestCase):
    """Reconcile violations reach the summary and are drained exactly once.

    A lonely ship with fuel and nothing to do is the smallest real planner
    input that produces an unjustified hold: ``reconcile`` records the event
    in the ring and keeps the problem on the ledger, ``turn_summary`` reports
    it, and the late drain must not write the same event a second time.
    """

    def _plan(self, directory: Path, mode: str) -> TurnPlan:
        planet = make_planet(
            Id=7,
            colonists=1000,
            factories=10,
            mines=10,
            supplies=500,
            credits=2000,
            Tmined=100,
        )
        ship = make_ship(9, hull=1, eleN=100)
        world = make_world(
            [planet], [ship], targets={7: (100, 100)}, turn=3
        )
        world.rst.path = directory / "player1.rst"
        economy = plan_economy(world, EconomySettings())
        military = plan_military(
            world, economy, MilitarySettings(intent_mode=mode)
        )
        return TurnPlan(world=world, economy=economy, military=military)

    @staticmethod
    def _keys(ledger) -> list[tuple]:
        return [
            (entry.get("ship"), entry.get("event"))
            for entry in ledger.events
        ]

    def test_violations_survive_and_are_recorded_once(self):
        for mode in ("shadow", "enforce"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                plan = self._plan(directory, mode)
                ledger = plan.military.ledger
                self.assertIsNotNone(ledger)
                # Still available after plan_military (T3 no longer drains).
                violations = ledger.violations()
                self.assertTrue(violations)
                self.assertTrue(
                    any(item["event"] == "hold_unjustified"
                        for item in violations)
                )
                # reconcile already wrote the event (twice in enforce, where
                # the explicit hold record and the generic event both fire).
                self.assertGreaterEqual(
                    self._keys(ledger).count((9, "hold_unjustified")), 1
                )
                # The summary reports it once, not twice (census + drain).
                summary = turn_summary(plan)
                self.assertEqual(
                    summary.task["violations"].get("hold_unjustified"), 1
                )
                path = _save_intent_ledger(ledger)
                self.assertEqual(path, intent_file(directory))
                self.assertEqual(ledger.violations(), [])
                self.assertEqual(
                    self._keys(ledger).count((9, "hold_unjustified")), 1
                )
                saved = json.loads(path.read_text())
                self.assertEqual(
                    [
                        (entry.get("ship"), entry.get("event"))
                        for entry in saved["events"]
                    ].count((9, "hold_unjustified")),
                    1,
                )

    def test_off_has_no_ledger_and_no_summary_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            plan = self._plan(directory, "off")
            self.assertIsNone(plan.military.ledger)
            self.assertEqual(turn_summary(plan).task, {})
            self.assertIsNone(_save_intent_ledger(plan.military.ledger))
            self.assertFalse(intent_file(directory).exists())


# ---------------------------------------------------------------------------
# Late save and memory between turns on a real RST
# ---------------------------------------------------------------------------
@unittest.skipUnless(G1.is_dir(), "G1 game fixture not available")
class LedgerSaveTests(unittest.TestCase):
    """The ledger is written after the final commands, never in ``off``."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _plan(self, directory: Path, mode: str) -> TurnPlan:
        rst_path = directory / "player1.rst"
        rst_path.write_bytes((G1 / "player1.rst").read_bytes())
        bot = PlayerBot(
            military_settings=MilitarySettings(intent_mode=mode),
            strategy=False,
            decisions_dir=None,
        )
        return bot.plan(parse_rst(rst_path))

    def test_off_creates_no_intent_file_and_shadow_saves_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            off_dir = root / "off"
            shadow_dir = root / "shadow"
            off_dir.mkdir()
            shadow_dir.mkdir()
            off_turn = self._plan(off_dir, "off")
            shadow_turn = self._plan(shadow_dir, "shadow")
            self.assertFalse(intent_file(off_dir).exists())
            self.assertTrue(intent_file(shadow_dir).exists())
            # Shadow changes the log, never the orders.
            self.assertEqual(off_turn.commands, shadow_turn.commands)
            data = json.loads(intent_file(shadow_dir).read_text())
            self.assertEqual(data["version"], 1)
            self.assertTrue(data["ships"])

    def test_enforce_saves_the_ledger_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self._plan(directory, "enforce")
            self.assertTrue(intent_file(directory).exists())

    def test_second_turn_loads_the_saved_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self._plan(directory, "shadow")
            path = intent_file(directory)
            data = json.loads(path.read_text())
            data["ships"]["999"] = ShipIntent(
                ship_id=999,
                task_id="T1-999-0500",
                owner="idle",
                status="active",
            ).to_json()
            data["next_seq"] = 501
            path.write_text(json.dumps(data))
            self._plan(directory, "shadow")
            after = json.loads(path.read_text())
            # A loaded ledger keeps the sentinel; a fresh one would have
            # overwritten the file after bootstrapping from the books.
            self.assertIn("999", after["ships"])
            self.assertGreaterEqual(after["next_seq"], 501)


if __name__ == "__main__":
    unittest.main()
