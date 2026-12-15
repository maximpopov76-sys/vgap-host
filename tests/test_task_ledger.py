"""Tests for the persistent task ledger (``vgap_bot/task_ledger.py``).

The ledger is tested without ``military.py``: a small frozen ``FakeTask``
plays the role of ``ShipTask`` and ``TaskFacts.from_task`` is the facts
callback.  The property test drives 500 deterministic random sequences and
checks the invariants I1/I2/I4/I5 plus byte-identical determinism.
"""

from __future__ import annotations

import json
import random
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from vgap_bot.task_ledger import (
    COMPACT_AFTER_EMPTY_TURNS,
    EVENTS,
    EVENT_LIMIT,
    HISTORY_LIMIT,
    OWNER_PRIORITY,
    FuelBudget,
    ShipIntent,
    TaskFacts,
    TaskLedger,
    game_key_for,
    is_pair_task,
    owner_priority,
    pair_id_for,
    role_owner,
)


@dataclass(frozen=True)
class FakeTask:
    """Minimal stand-in for ``military.ShipTask``."""

    ship_id: int
    mission: int = 0
    target_id: int = 0
    waypoint: tuple[int, int] | None = None
    speed: int = 0
    role: str = ""
    owner: str = ""
    reason: str = ""
    pair_id: str = ""
    pair_role: str = ""
    tow_id: int = 0
    fuel: FuelBudget | None = None
    task_id: str = ""
    rank: int = 0
    event: str = ""
    load: dict = field(default_factory=dict)
    fuel_give: int | None = None
    fuel_target: int | None = None


def facts_of(task):
    return TaskFacts.from_task(task)


def world(ship_ids=(1, 2, 3, 4), planets=(), turn=1):
    return SimpleNamespace(
        turn=turn,
        ships={ship_id: object() for ship_id in ship_ids},
        planets={planet_id: object() for planet_id in planets},
        player=9,
        map=SimpleNamespace(max_x=5000, max_y=5000),
        owned_planets=[],
    )


def fuel(out=10, back=8, available=4, on_board=None, load=0, margin=0):
    budget = FuelBudget.compute(
        out, back, available, margin=margin, on_board=0, load=load
    )
    if on_board is None:
        on_board = budget.required + 5
    return FuelBudget.compute(
        out,
        back,
        available,
        margin=margin,
        on_board=on_board,
        load=load,
    )


# ---------------------------------------------------------------------------
# Fuel budget
# ---------------------------------------------------------------------------
class FuelBudgetTests(unittest.TestCase):
    def test_formula_examples(self):
        self.assertEqual(
            (FuelBudget(100, 100, 50).reserve, FuelBudget(100, 100, 50).required),
            (50, 150),
        )
        self.assertEqual(
            (FuelBudget(100, 100, 0).reserve, FuelBudget(100, 100, 0).required),
            (100, 200),
        )
        self.assertEqual(
            (FuelBudget(100, 100, 200).reserve, FuelBudget(100, 100, 200).required),
            (0, 100),
        )

    def test_margin_and_consistency(self):
        budget = FuelBudget.compute(100, 100, 50, margin=10)
        self.assertEqual(budget.required, 160)
        self.assertTrue(budget.is_consistent())
        budget.required = 1
        self.assertFalse(budget.is_consistent())
        self.assertEqual(budget.recompute().required, 160)

    def test_shortfall_and_hard_short(self):
        budget = FuelBudget.compute(100, 10, 0, on_board=90, load=5)
        self.assertTrue(budget.hard_short)
        self.assertEqual(budget.shortfall, 15)
        budget.on_board = 105
        self.assertFalse(budget.hard_short)
        self.assertEqual(budget.shortfall, 0)

    def test_hard_short_counts_the_load(self):
        # 411: 4 kt on board, 46 kt loaded this turn, 49 kt for the leg.
        budget = FuelBudget.compute(49, 10, 0, on_board=4, load=46)
        self.assertEqual(budget.departure_fuel, 50)
        self.assertFalse(budget.hard_short)
        budget.load = 0
        self.assertEqual(budget.departure_fuel, 4)
        self.assertTrue(budget.hard_short)

    def test_json_roundtrip(self):
        budget = FuelBudget.compute(
            64,
            41,
            50,
            margin=3,
            on_board=30,
            load=34,
            source_planet_id=17,
            basis="known-surface",
        )
        again = FuelBudget.from_json(json.loads(json.dumps(budget.to_json())))
        self.assertEqual(budget, again)
        self.assertEqual(again.basis, "known-surface")

    def test_unknown_basis_is_dropped(self):
        budget = FuelBudget.from_json({"out": 1, "basis": "made-up"})
        self.assertEqual(budget.basis, "")

    def test_task_record_keys(self):
        record = FuelBudget.compute(1, 2, 3, on_board=4, load=5).task_record()
        self.assertEqual(
            sorted(record),
            [
                "available",
                "back",
                "load",
                "on_board",
                "out",
                "required",
                "reserve",
            ],
        )


# ---------------------------------------------------------------------------
# ShipIntent
# ---------------------------------------------------------------------------
class ShipIntentTests(unittest.TestCase):
    def make_intent(self):
        return ShipIntent(
            task_id="T9-411-0118",
            ship_id=411,
            owner="tanker",
            role="logistics",
            assigned_role="logistics",
            mission=11,
            target_id=233,
            target_kind="ship",
            waypoint=(1203, 887),
            status="active",
            event="pair_assigned",
            created_turn=44,
            updated_turn=47,
            deadline_turn=49,
            attempts=2,
            pair_id="P9-411-233",
            pair_role="giver",
            tow_id=0,
            fuel=fuel(),
            reason="tanker run to #233",
            preempted_by="",
            prior_task_id="",
            prior_owner="",
            last_position=(1203, 887),
            last_fuel=30,
            history=[{"turn": 44, "event": "assigned"}],
        )

    def test_json_roundtrip(self):
        intent = self.make_intent()
        again = ShipIntent.from_json(411, json.loads(json.dumps(intent.to_json())))
        self.assertEqual(intent, again)
        self.assertEqual(again.waypoint, (1203, 887))

    def test_unknown_status_drops_the_record(self):
        intent = self.make_intent()
        data = intent.to_json()
        data["status"] = "exploded"
        self.assertIsNone(ShipIntent.from_json(411, data))

    def test_unknown_event_is_cleared(self):
        intent = self.make_intent()
        data = intent.to_json()
        data["event"] = "exploded"
        again = ShipIntent.from_json(411, data)
        self.assertEqual(again.event, "")

    def test_history_is_capped(self):
        intent = ShipIntent(ship_id=1)
        for index in range(12):
            intent.push_history({"turn": index, "event": "assigned"})
        self.assertEqual(len(intent.history), HISTORY_LIMIT)
        self.assertEqual(intent.history[0]["turn"], 4)
        self.assertEqual(intent.history[-1]["turn"], 11)

    def test_history_entries_are_json_safe(self):
        intent = ShipIntent(ship_id=1)
        intent.push_history({"waypoint": (1, 2), "banned": {"1,2": 3}})
        self.assertEqual(intent.history[0]["waypoint"], [1, 2])

    def test_event_vocabulary(self):
        for name in (
            "assigned",
            "preempted",
            "rotated",
            "handoff",
            "pair_assigned",
            "pair_split",
            "fuel_short",
        ):
            self.assertIn(name, EVENTS)

    def test_task_record(self):
        record = self.make_intent().task_record()
        self.assertEqual(record["task_id"], "T9-411-0118")
        self.assertEqual(record["owner"], "tanker")
        self.assertEqual(record["deadline_turn"], 49)
        self.assertEqual(record["pair_role"], "giver")
        self.assertEqual(record["pair_strikes"], 0)
        self.assertFalse(record["pending_split"])
        self.assertEqual(record["waypoint"], [1203, 887])
        self.assertEqual(record["mission"], 11)
        self.assertEqual(record["target_id"], 233)
        self.assertEqual(record["target_kind"], "ship")
        self.assertIn("fuel_budget", record)
        self.assertEqual(
            ShipIntent(ship_id=1).task_record()["fuel_budget"]["required"], 0
        )

    def test_task_record_pending_split(self):
        intent = self.make_intent()
        intent.pair_strikes = 2
        record = intent.task_record()
        self.assertTrue(record["pending_split"])
        self.assertEqual(record["pair_strikes"], 2)


# ---------------------------------------------------------------------------
# Persistence, caps, prune and reset
# ---------------------------------------------------------------------------
class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.path = self.dir / ".mp_player-intents-9.json"

    def make_ledger(self, turn=47):
        ledger = TaskLedger(turn=turn, race=9, game_key="9:5000x5000")
        ledger.claim(
            FakeTask(
                411,
                11,
                233,
                (10, 10),
                5,
                "logistics",
                "tanker",
                "tanker run to #233",
                fuel=fuel(),
            ),
            turn=turn,
        )
        return ledger

    def test_save_load_roundtrip_and_determinism(self):
        ledger = self.make_ledger()
        ledger.save(self.path)
        first = self.path.read_bytes()
        again = TaskLedger.load(
            self.path, game_key=ledger.game_key, turn=47, race=9
        )
        self.assertEqual(again.ships[411].task_id, ledger.ships[411].task_id)
        again.save(self.path)
        self.assertEqual(first, self.path.read_bytes())
        text = first.decode()
        self.assertNotIn(", ", text)
        self.assertNotIn("timestamp", text)

    def test_bak_fallback(self):
        ledger = self.make_ledger()
        ledger.save(self.path)
        ledger.ships[411].reason = "newer"
        ledger.save(self.path)  # old file -> .bak
        self.path.write_text("{broken", encoding="utf-8")
        loaded = TaskLedger.load(self.path)
        self.assertIn(411, loaded.ships)
        self.assertEqual(loaded.ships[411].reason, "tanker run to #233")

    def test_broken_main_and_bak_give_empty_ledger(self):
        self.path.write_text("{broken", encoding="utf-8")
        (self.dir / (self.path.name + ".bak")).write_text("nope", encoding="utf-8")
        loaded = TaskLedger.load(self.path)
        self.assertEqual(loaded.ships, {})
        self.assertEqual(loaded.path, self.path)

    def test_version_mismatch_is_ignored(self):
        self.path.write_text(
            json.dumps({"version": 2, "ships": {"1": {"status": "active"}}}),
            encoding="utf-8",
        )
        self.assertEqual(TaskLedger.load(self.path).ships, {})

    def test_game_key_mismatch_resets(self):
        ledger = self.make_ledger()
        ledger.save(self.path)
        loaded = TaskLedger.load(self.path, game_key="9:4000x4000")
        self.assertEqual(loaded.ships, {})
        self.assertEqual(loaded.game_key, "9:4000x4000")

    def test_turn_regression_resets(self):
        ledger = self.make_ledger(turn=47)
        ledger.save(self.path)
        loaded = TaskLedger.load(self.path, turn=5)
        self.assertEqual(loaded.ships, {})
        self.assertEqual(loaded.turn, 5)

    def test_next_seq_is_repaired(self):
        data = self.make_ledger().to_json()
        data["next_seq"] = 0
        data["ships"]["411"]["task_id"] = "T9-411-0042"
        loaded = TaskLedger.from_json(data)
        self.assertEqual(loaded.next_seq, 43)
        self.assertEqual(loaded.ships[411].task_id, "T9-411-0042")

    def test_duplicate_task_ids_are_repaired(self):
        ledger = TaskLedger()
        for ship_id in (1, 2):
            ledger.claim(FakeTask(ship_id, 1, 0), turn=1)
        data = ledger.to_json()
        data["ships"]["2"]["task_id"] = data["ships"]["1"]["task_id"]
        loaded = TaskLedger.from_json(data)
        self.assertNotEqual(
            loaded.ships[1].task_id, loaded.ships[2].task_id
        )
        reuse = [
            entry
            for entry in loaded.events
            if entry["event"] == "task_id_reuse"
        ]
        self.assertTrue(reuse)
        self.assertEqual(reuse[-1]["used_by"], 1)
        self.assertEqual(
            reuse[-1]["requested"], loaded.ships[1].task_id
        )

    def test_events_are_capped(self):
        ledger = TaskLedger()
        for index in range(EVENT_LIMIT + 20):
            ledger._record_event(1, 1, "assigned", index=index)
        self.assertEqual(len(ledger.events), EVENT_LIMIT)
        self.assertEqual(ledger.events[-1]["index"], EVENT_LIMIT + 19)
        self.assertEqual(ledger.events[0]["index"], 20)

    def test_events_cap_on_load(self):
        data = self.make_ledger().to_json()
        data["events"] = [
            {"turn": 1, "ship": 1, "event": "assigned"} for _ in range(510)
        ]
        self.assertEqual(len(TaskLedger.from_json(data).events), EVENT_LIMIT)

    def test_unknown_events_are_dropped_on_load(self):
        data = self.make_ledger().to_json()
        data["events"] = [
            {"turn": 1, "ship": 1, "event": "assigned"},
            {"turn": 1, "ship": 1, "event": "nonsense"},
            "junk",
        ]
        loaded = TaskLedger.from_json(data)
        self.assertEqual(len(loaded.events), 1)

    def test_legacy_missing_roundtrip(self):
        ledger = self.make_ledger()
        ledger.legacy_missing = ["routes", "phase"]
        ledger.save(self.path)
        self.assertEqual(
            TaskLedger.load(self.path).legacy_missing, ["routes", "phase"]
        )

    def test_prune_releases_then_removes(self):
        ledger = TaskLedger(turn=5)
        ledger.claim(FakeTask(1, 1, 0), turn=5)
        ledger.claim(FakeTask(2, 1, 0), turn=5)
        removed = ledger.prune({2}, turn=5)
        self.assertEqual(removed, [])
        self.assertEqual(ledger.ships[1].status, "released")
        self.assertEqual(ledger.ships[1].event, "released")
        # The released intent is a tombstone for the grace turns, so a new
        # claim can carry its prior id.
        self.assertEqual(ledger.prune({2}, turn=6), [])
        self.assertIn(1, ledger.ships)
        self.assertEqual(ledger.prune({2}, turn=9), [1])
        self.assertNotIn(1, ledger.ships)

    def test_empty_game_compacts_after_three_turns(self):
        ledger = TaskLedger()
        ledger._record_event(1, 1, "assigned")
        for turn in range(1, COMPACT_AFTER_EMPTY_TURNS + 1):
            ledger.prune(set(), turn=turn)
        self.assertEqual(ledger.events, [])
        self.assertEqual(ledger.empty_turns, 0)

    def test_prune_same_turn_twice_counts_once(self):
        ledger = TaskLedger()
        ledger.prune(set(), turn=1)
        ledger.prune(set(), turn=1)
        self.assertEqual(ledger.empty_turns, 1)

    def test_begin_turn_reads_world_and_assignments(self):
        ledger = TaskLedger()
        ledger.claim(FakeTask(1, 1, 0), turn=1)
        role = SimpleNamespace(ship_id=1, role="scout")
        summary = ledger.begin_turn(world(ship_ids=(1,), turn=7), {1: role})
        self.assertEqual(summary["turn"], 7)
        self.assertEqual(ledger.ships[1].assigned_role, "scout")
        self.assertEqual(ledger.turn, 7)
        self.assertEqual(ledger.game_key, "9:5000x5000")

    def test_game_key_formula(self):
        owned = [SimpleNamespace(id=88), SimpleNamespace(id=5)]
        source = SimpleNamespace(
            player=9,
            map=SimpleNamespace(max_x=5000, max_y=4000),
            owned_planets=owned,
        )
        self.assertEqual(game_key_for(source), "9:5000x4000")
        self.assertEqual(game_key_for(None), "")
        self.assertEqual(game_key_for({"game_key": "x"}), "x")

    def test_game_key_ignores_owned_planets(self):
        source = SimpleNamespace(
            player=9,
            map=SimpleNamespace(max_x=5000, max_y=5000),
            owned_planets=[
                SimpleNamespace(id=88),
                SimpleNamespace(id=5),
            ],
        )
        key = game_key_for(source)
        source.owned_planets = [SimpleNamespace(id=88)]
        self.assertEqual(game_key_for(source), key)
        source.owned_planets = []
        self.assertEqual(game_key_for(source), key)


# ---------------------------------------------------------------------------
# Bootstrap from the legacy books
# ---------------------------------------------------------------------------
class BootstrapTests(unittest.TestCase):
    def test_each_book_alone(self):
        cases = {
            "roles": (
                {"ships": {"1": {"role": "scout", "since": 3, "target": 7}}},
                "scout",
                "scout",
            ),
            "parking": (
                {
                    "ships": {
                        "2": {
                            "key": "garrison@1,2",
                            "turns": 4,
                            "pin_role": "garrison",
                            "pin_target": 5,
                            "pin_until": 20,
                        }
                    }
                },
                "parking",
                "garrison",
            ),
            "waypoints": (
                {
                    "ships": {
                        "3": {
                            "last": "10,20",
                            "hold_mission": 1,
                            "hold_until": 30,
                        }
                    }
                },
                "defense",
                "defender",
            ),
            "fuel": (
                {"waits": {"4": {"turns": 2, "planet": 17}}},
                "logistics",
                "logistics",
            ),
            "scouts": (
                {"ships": {"5": {"target": 99, "mode": "scout", "turns": 2}}},
                "scout",
                "scout",
            ),
        }
        for source, (book, owner, role) in cases.items():
            with self.subTest(source=source):
                ledger = TaskLedger()
                imported = ledger.bootstrap_from_books(47, 9, {source: book})
                self.assertEqual(imported, 1)
                intent = next(iter(ledger.ships.values()))
                self.assertEqual(intent.owner, owner)
                self.assertEqual(intent.role, role)
                self.assertEqual(intent.event, "migrated")
                self.assertEqual(intent.history[0]["event"], "migrated")
                self.assertEqual(intent.history[0]["source"], source)
                self.assertIn("origin", intent.history[0])

    def test_tanker_pair_wins_and_creates_both_sides(self):
        legacy = {
            "roles": {
                "ships": {
                    "411": {"role": "logistics", "target": 1},
                    "233": {"role": "scout", "target": 2},
                }
            },
            "fuel": {
                "tankers": {"411": {"target": 233, "since": 44}},
            },
        }
        ledger = TaskLedger()
        self.assertEqual(ledger.bootstrap_from_books(47, 9, legacy), 2)
        giver = ledger.ships[411]
        receiver = ledger.ships[233]
        self.assertEqual(giver.owner, "tanker")
        self.assertEqual(giver.pair_role, "giver")
        self.assertEqual(giver.pair_id, receiver.pair_id)
        self.assertEqual(receiver.pair_role, "receiver")
        self.assertEqual(giver.target_id, 233)
        self.assertEqual(receiver.target_id, 411)
        self.assertEqual(giver.history[0]["source"], "fuel")

    def test_role_history_wins_over_parking(self):
        legacy = {
            "parking": {
                "ships": {
                    "1": {"pin_role": "garrison", "pin_target": 5, "turns": 4}
                }
            },
            "roles": {
                "ships": {"1": {"role": "attacker", "target": 9}}
            },
        }
        ledger = TaskLedger()
        ledger.bootstrap_from_books(10, 9, legacy)
        intent = ledger.ships[1]
        self.assertEqual(intent.owner, "combat")
        self.assertEqual(intent.role, "attacker")
        self.assertEqual(intent.target_id, 9)
        # The parking fields the role book does not carry are kept.
        self.assertEqual(intent.attempts, 4)
        self.assertEqual(intent.history[0]["source"], "roles")
        self.assertIn("parking", intent.history[0]["merged"])

    def test_objects_with_entries(self):
        book = SimpleNamespace(
            entries={
                7: SimpleNamespace(
                    role="defender", since=2, target_id=3, prior="", flips=0
                )
            }
        )
        ledger = TaskLedger()
        self.assertEqual(
            ledger.bootstrap_from_books(5, 9, {"roles": book}), 1
        )
        self.assertEqual(ledger.ships[7].owner, "combat")
        self.assertEqual(ledger.ships[7].created_turn, 2)

    def test_existing_intents_are_kept_unless_forced(self):
        ledger = TaskLedger()
        ledger.claim(FakeTask(1, 1, 0, role="scout"), turn=1)
        task_id = ledger.ships[1].task_id
        legacy = {"roles": {"ships": {"1": {"role": "attacker"}}}}
        self.assertEqual(ledger.bootstrap_from_books(2, 9, legacy), 0)
        self.assertEqual(ledger.ships[1].task_id, task_id)
        self.assertEqual(ledger.ships[1].role, "scout")
        self.assertEqual(
            ledger.bootstrap_from_books(2, 9, legacy, force=True), 1
        )
        self.assertEqual(ledger.ships[1].role, "attacker")
        self.assertNotEqual(ledger.ships[1].task_id, task_id)

    def test_legacy_missing_is_recorded(self):
        ledger = TaskLedger()
        ledger.bootstrap_from_books(1, 9, {})
        self.assertEqual(ledger.legacy_missing, ["routes", "phase"])

    def test_bootstrap_alias(self):
        ledger = TaskLedger()
        imported = ledger.bootstrap(
            3, 9, {"roles": {"ships": {"1": {"role": "scout"}}}}
        )
        self.assertEqual(imported, 1)
        self.assertIn(1, ledger.ships)


# ---------------------------------------------------------------------------
# choose / claim lifecycle
# ---------------------------------------------------------------------------
class ChooseClaimTests(unittest.TestCase):
    def test_first_claim_gets_an_id(self):
        ledger = TaskLedger(turn=9)
        choice = ledger.claim(FakeTask(411, 11, 233, speed=5), turn=9)
        self.assertEqual(choice.task_id, "T9-411-0001")
        self.assertEqual(choice.event, "assigned")
        self.assertEqual(ledger.ships[411].status, "active")

    def test_continuation_keeps_the_id(self):
        ledger = TaskLedger(turn=9)
        first = ledger.claim(FakeTask(411, 11, 233, speed=5), turn=9)
        second = ledger.claim(FakeTask(411, 11, 233, speed=5), turn=10)
        self.assertEqual(first.task_id, second.task_id)
        self.assertEqual(second.event, "")

    def test_leg_advanced_on_new_waypoint(self):
        ledger = TaskLedger(turn=9)
        ledger.claim(FakeTask(411, 11, 233, (1, 1), 5), turn=9)
        choice = ledger.claim(FakeTask(411, 11, 233, (2, 2), 5), turn=10)
        self.assertEqual(choice.event, "leg_advanced")
        self.assertEqual(choice.task_id, "T9-411-0001")

    def test_preemption_records_prior_segment(self):
        ledger = TaskLedger(turn=9)
        first = ledger.claim(
            FakeTask(411, 11, 233, speed=5, owner="tanker"), turn=9
        )
        second = ledger.claim(
            FakeTask(411, 4, 77, speed=6, owner="combat"), turn=10
        )
        self.assertNotEqual(first.task_id, second.task_id)
        self.assertEqual(second.event, "preempted")
        intent = ledger.ships[411]
        self.assertEqual(intent.prior_task_id, first.task_id)
        self.assertEqual(intent.prior_owner, "tanker")
        self.assertEqual(intent.preempted_by, second.task_id)

    def test_choose_prefers_owner_priority(self):
        ledger = TaskLedger(turn=1)
        tasks = [
            FakeTask(1, 1, 0, owner="idle"),
            FakeTask(1, 4, 5, owner="combat"),
        ]
        choice = ledger.choose(tasks, facts_of=facts_of, turn=1)[0]
        self.assertEqual(choice.owner, "combat")
        self.assertEqual(choice.losers, [tasks[0]])

    def test_choose_prefers_deliberate_task(self):
        ledger = TaskLedger(turn=1)
        tasks = [
            FakeTask(1, 1, 0, owner="combat"),  # stationary fallback
            FakeTask(1, 1, 5, (3, 4), 5, owner="idle"),  # moving
        ]
        choice = ledger.choose(tasks, facts_of=facts_of, turn=1)[0]
        self.assertEqual(choice.owner, "idle")

    def test_choose_last_task_wins_a_full_tie(self):
        ledger = TaskLedger(turn=1)
        tasks = [
            FakeTask(1, 1, 0, owner="idle", reason="first"),
            FakeTask(1, 1, 0, owner="idle", reason="second"),
        ]
        choice = ledger.choose(tasks, facts_of=facts_of, turn=1)[0]
        self.assertEqual(choice.task.reason, "second")

    def test_choose_prefers_continuity(self):
        ledger = TaskLedger(turn=1)
        ledger.claim(FakeTask(1, 4, 5, owner="combat"), turn=1)
        tasks = [
            FakeTask(1, 1, 9, owner="combat"),
            FakeTask(1, 4, 5, owner="combat"),
        ]
        choice = ledger.choose(tasks, facts_of=facts_of, turn=2)[0]
        self.assertEqual(choice.task.target_id, 5)

    def test_choose_keeps_group_order(self):
        ledger = TaskLedger(turn=1)
        tasks = [
            FakeTask(3, 1, 0, owner="idle"),
            FakeTask(1, 1, 0, owner="idle"),
        ]
        choices = ledger.choose(tasks, facts_of=facts_of, turn=1)
        self.assertEqual([choice.ship_id for choice in choices], [3, 1])

    def test_losers_are_contended_events(self):
        ledger = TaskLedger(turn=1)
        ledger.choose(
            [
                FakeTask(1, 1, 0, owner="idle", reason="park"),
                FakeTask(1, 4, 5, owner="combat"),
            ],
            facts_of=facts_of,
            turn=1,
        )
        contended = [
            entry for entry in ledger.events if entry["event"] == "contended"
        ]
        self.assertEqual(len(contended), 1)
        self.assertEqual(contended[0]["owner"], "idle")
        self.assertEqual(contended[0]["priority"], OWNER_PRIORITY["idle"])
        self.assertEqual(contended[0]["reason"], "park")

    def test_applied_fills_the_task_identity(self):
        ledger = TaskLedger(turn=1)
        choice = ledger.choose(
            [FakeTask(1, 1, 0, owner="idle")], facts_of=facts_of, turn=1
        )[0]
        applied = choice.applied()
        self.assertEqual(applied.task_id, choice.task_id)
        self.assertEqual(applied.owner, "idle")

    def test_attempts_count_turns_without_progress(self):
        ledger = TaskLedger(turn=1)
        task = FakeTask(1, 1, 5, (1, 1), 5, owner="combat")
        ledger.claim(task, turn=1)
        for turn in (2, 3, 4):
            ledger.claim(task, turn=turn)
        self.assertEqual(ledger.ships[1].attempts, 3)
        ledger.claim(
            FakeTask(1, 1, 5, (2, 2), 5, owner="combat"), turn=5
        )
        self.assertEqual(ledger.ships[1].attempts, 0)

    def test_baseline_helpers(self):
        ledger = TaskLedger(turn=1)
        task = FakeTask(1, 1, 0, owner="idle")
        self.assertIsNone(ledger.baseline(1))
        ledger.set_baseline(1, task)
        self.assertIs(ledger.baseline(1), task)
        self.assertEqual(ledger.baseline_tasks(), {1: task})
        ledger.choose([task], facts_of=facts_of, turn=1)
        self.assertIs(ledger.baseline(1), task)
        ledger.clear_baseline()
        self.assertEqual(ledger.baseline_tasks(), {})

    def test_claim_infers_pair_role_from_fuel_halves(self):
        ledger = TaskLedger(turn=1)
        ledger.claim(
            FakeTask(1, 1, 2, owner="tanker", fuel_give=10), turn=1
        )
        ledger.claim(
            FakeTask(2, 11, 0, owner="logistics", fuel_target=20), turn=1
        )
        self.assertEqual(ledger.ships[1].pair_role, "giver")
        self.assertEqual(ledger.ships[2].pair_role, "receiver")

    def test_is_pair_task(self):
        self.assertTrue(is_pair_task(FakeTask(1, fuel_give=5)))
        self.assertTrue(is_pair_task(TaskFacts(pair_role="giver")))
        self.assertFalse(is_pair_task(FakeTask(1, mission=4, target_id=5)))

    def test_task_facts_reads_fuel_halves(self):
        facts = TaskFacts.from_mapping({"ship_id": 1, "fuel_give": 7})
        self.assertEqual(facts.fuel_give, 7)
        self.assertEqual(
            TaskFacts.from_task(FakeTask(2, fuel_target=9)).fuel_target, 9
        )

    def test_pair_id_for_is_stable(self):
        self.assertEqual(pair_id_for(1, 2, 1), "P1-2")
        self.assertEqual(pair_id_for(49, 2, 1), "P1-2")
        self.assertEqual(pair_id_for(0, 2, 1), "P0-1-2")
        # Tow keeps the P0- prefix that the probes use to exclude it.
        self.assertTrue(pair_id_for(0, 5, 9).startswith("P0-"))
        self.assertFalse(pair_id_for(7, 5, 9).startswith("P0-"))

    def test_claim_keeps_the_pair_deadline(self):
        ledger = TaskLedger(turn=1)
        pair = pair_id_for(1, 1, 2)
        first = FakeTask(
            1, 11, 2, owner="tanker", pair_id=pair, pair_role="giver"
        )
        ledger.claim(first, turn=1)
        self.assertEqual(ledger.ships[1].deadline_turn, 1 + 3)
        ledger.ships[1].deadline_turn = 7
        ledger.claim(first, turn=2)
        self.assertEqual(ledger.ships[1].deadline_turn, 7)
        new_pair = FakeTask(
            1, 11, 3, owner="tanker",
            pair_id=pair_id_for(2, 1, 3), pair_role="giver",
        )
        ledger.claim(new_pair, turn=3)
        self.assertEqual(ledger.ships[1].deadline_turn, 3 + 3)

    def test_owner_helpers(self):
        self.assertEqual(role_owner("interceptor"), "intercept")
        self.assertEqual(role_owner("refuel"), "tanker")
        self.assertEqual(role_owner("nonsense"), "")
        self.assertEqual(owner_priority("combat"), 100)
        self.assertEqual(owner_priority("nonsense"), 0)
        priorities = list(OWNER_PRIORITY.values())
        self.assertEqual(priorities, sorted(priorities, reverse=True))


# ---------------------------------------------------------------------------
# Reconcile
# ---------------------------------------------------------------------------
class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.ledger = TaskLedger(turn=1)
        self.world = world(ship_ids=(1, 2, 3), planets=(5,), turn=1)

    def baselined(self, task):
        choice = self.ledger.choose(
            [task], facts_of=facts_of, turn=self.ledger.turn
        )[0]
        return choice

    def test_off_returns_the_input_untouched(self):
        task = FakeTask(1, 1, 5, speed=4, owner="combat")
        result = self.ledger.reconcile(
            self.world, [task], facts_of=facts_of, mode="off", turn=1
        )
        self.assertEqual(result, [task])
        self.assertEqual(self.ledger.events, [])
        self.assertEqual(self.ledger.ships, {})

    def test_default_mode_is_off(self):
        self.assertEqual(TaskLedger().mode, "off")
        task = FakeTask(1, 1, 5, (1, 1), 5, owner="combat")
        result = self.ledger.reconcile(
            self.world, [task], facts_of=facts_of, turn=1
        )
        self.assertEqual(result, [task])
        self.assertEqual(self.ledger.events, [])
        self.assertEqual(self.ledger.ships, {})

    def test_shadow_never_changes_tasks(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="combat", fuel=fuel())
        )
        final = FakeTask(1, 2, 5, None, 3, owner="idle", fuel=fuel())
        result = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="shadow", turn=1
        )
        self.assertEqual(result, [final])
        self.assertTrue(
            any(
                entry["event"] in ("downgrade", "mutation")
                for entry in self.ledger.events
            )
        )

    def test_enforce_keeps_the_post_pass_task(self):
        base = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        self.baselined(base)
        final = FakeTask(1, 1, 5, None, 0, owner="idle")
        result = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(result, [final])
        self.assertTrue(
            any(entry["event"] == "downgrade" for entry in self.ledger.events)
        )
        self.assertEqual(self.ledger.ships[1].deadline_turn, 1 + 3)

    def test_enforce_restores_a_dropped_task(self):
        base = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        self.baselined(base)
        result = self.ledger.reconcile(
            self.world, [], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(result, [base])
        self.assertTrue(
            any(entry["event"] == "dropped" for entry in self.ledger.events)
        )

    def test_dropped_for_a_gone_ship_is_released(self):
        self.baselined(FakeTask(1, 4, 5, (1, 1), 5, owner="combat"))
        self.ledger.reconcile(
            world(ship_ids=(2,), turn=1),
            [],
            facts_of=facts_of,
            mode="enforce",
            turn=1,
        )
        self.assertEqual(self.ledger.ships[1].status, "released")

    def test_rotated_and_handoff_are_event_only(self):
        self.baselined(FakeTask(1, 1, 5, (1, 1), 0, owner="defense"))
        for event in ("rotated", "handoff"):
            with self.subTest(event=event):
                self.ledger.ships[1].deadline_turn = 0
                final = FakeTask(
                    1, 2, 5, (2, 2), 3, owner="defense", event=event
                )
                result = self.ledger.reconcile(
                    self.world,
                    [final],
                    facts_of=facts_of,
                    mode="enforce",
                    turn=1,
                )
                self.assertEqual(result, [final])
                self.assertEqual(self.ledger.ships[1].deadline_turn, 0)
                self.assertTrue(
                    any(
                        entry["event"] == event
                        for entry in self.ledger.events
                    )
                )

    def test_target_gone_is_completed(self):
        self.baselined(FakeTask(1, 1, 99, (1, 1), 3, owner="combat"))
        final = FakeTask(1, 1, 99, (1, 1), 0, owner="combat")
        result = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(result, [final])
        self.assertTrue(
            any(entry["event"] == "completed" for entry in self.ledger.events)
        )

    def test_hold_unjustified_is_event_only_in_enforce(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9))
        )
        final = FakeTask(
            1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9)
        )
        resolved = FakeTask(1, 1, 5, (3, 3), 4, owner="defense")

        def resolve(task, intent):
            return resolved

        result = self.ledger.reconcile(
            self.world,
            [final],
            facts_of=facts_of,
            resolve=resolve,
            mode="enforce",
            turn=1,
        )
        self.assertEqual(result, [final])
        self.assertTrue(
            any(
                entry["event"] == "hold_unjustified"
                for entry in self.ledger.events
            )
        )
        intent = self.ledger.ships[1]
        self.assertEqual(intent.status, "active")
        self.assertEqual(intent.deadline_turn, 0)

    def test_hold_unjustified_does_not_block_or_set_a_deadline(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9))
        )
        final = FakeTask(
            1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9)
        )
        self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        intent = self.ledger.ships[1]
        self.assertEqual(intent.status, "active")
        self.assertEqual(intent.deadline_turn, 0)

    def test_justified_hold_is_not_a_violation(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9))
        )
        final = FakeTask(
            1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9)
        )
        self.ledger.reconcile(
            self.world,
            [final],
            facts_of=facts_of,
            mode="shadow",
            turn=1,
            hold_is_justified=lambda task, intent: True,
        )
        self.assertFalse(
            any(
                entry["event"] == "hold_unjustified"
                for entry in self.ledger.events
            )
        )

    def test_pair_split_cancels_both_sides_after_grace(self):
        pair = pair_id_for(1, 1, 2)
        first = FakeTask(
            1, 11, 2, (1, 1), 4,
            owner="tanker", pair_id=pair, pair_role="giver",
        )
        second = FakeTask(
            2, 11, 1, (1, 1), 4,
            owner="logistics", pair_id=pair, pair_role="receiver",
        )
        self.ledger.choose([first, second], facts_of=facts_of, turn=1)
        self.ledger.release(2, turn=1)
        # One incomplete turn is inside the grace: nothing is cancelled.
        pending = self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(pending, [first])
        self.assertEqual(self.ledger.ships[1].pair_strikes, 1)
        self.assertNotIn("pair_cancelled", [e["event"] for e in self.ledger.events])
        # The second consecutive turn cancels both halves.
        result = self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=2
        )
        self.assertEqual(result, [])
        self.assertEqual(self.ledger.ships[1].status, "released")
        self.assertEqual(self.ledger.ships[2].status, "released")
        self.assertTrue(
            any(
                entry["event"] == "pair_cancelled"
                for entry in self.ledger.events
            )
        )

    def test_pair_restored_resets_the_grace_counter(self):
        pair = pair_id_for(1, 1, 2)
        first = FakeTask(
            1, 11, 2, (1, 1), 4,
            owner="tanker", pair_id=pair, pair_role="giver",
        )
        second = FakeTask(
            2, 11, 1, (1, 1), 4,
            owner="logistics", pair_id=pair, pair_role="receiver",
        )
        self.ledger.choose([first, second], facts_of=facts_of, turn=1)
        self.ledger.release(2, turn=1)
        self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(self.ledger.ships[1].pair_strikes, 1)
        # Both halves back: the counter is reset.
        self.ledger.choose([first, second], facts_of=facts_of, turn=2)
        self.ledger.reconcile(
            self.world, [first, second], facts_of=facts_of,
            mode="enforce", turn=2,
        )
        self.assertEqual(self.ledger.ships[1].pair_strikes, 0)
        self.assertEqual(self.ledger.ships[2].pair_strikes, 0)
        self.ledger.release(2, turn=3)
        self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=3
        )
        self.assertEqual(self.ledger.ships[1].pair_strikes, 1)
        self.assertNotEqual(self.ledger.ships[1].status, "released")

    def test_duplicate_tasks_keep_one_in_enforce(self):
        best = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        worst = FakeTask(1, 1, 0, None, 0, owner="idle")
        result = self.ledger.reconcile(
            self.world,
            [worst, best],
            facts_of=facts_of,
            mode="enforce",
            turn=1,
        )
        self.assertEqual(result, [best])
        self.assertTrue(
            any(
                entry["event"] == "duplicate_task"
                for entry in self.ledger.events
            )
        )

    def test_duplicate_tasks_are_kept_in_shadow(self):
        tasks = [
            FakeTask(1, 4, 5, owner="combat"),
            FakeTask(1, 1, 0, owner="idle"),
        ]
        result = self.ledger.reconcile(
            self.world, tasks, facts_of=facts_of, mode="shadow", turn=1
        )
        self.assertEqual(result, tasks)

    def test_task_id_reuse_is_rejected_in_enforce(self):
        base = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        self.baselined(base)
        final = FakeTask(
            1, 1, 0, None, 0, owner="idle", task_id="T9-1-9999"
        )
        result = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(result, [base])
        self.assertTrue(
            any(
                entry["event"] == "task_id_reuse"
                for entry in self.ledger.events
            )
        )

    def test_deadline_expiry(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9))
        )
        self.ledger.ships[1].deadline_turn = 1
        self.ledger.ships[1].status = "blocked"
        final = FakeTask(
            1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9)
        )
        self.ledger.reconcile(
            self.world,
            [final],
            facts_of=facts_of,
            mode="shadow",
            turn=2,
        )
        self.assertTrue(
            any(entry["event"] == "expired" for entry in self.ledger.events)
        )


    def test_a_deadline_does_not_justify_a_hold(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9))
        )
        self.ledger.ships[1].deadline_turn = 10
        final = FakeTask(
            1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9)
        )
        self.ledger.reconcile(
            self.world,
            [final],
            facts_of=facts_of,
            mode="shadow",
            turn=1,
        )
        self.assertTrue(
            any(
                entry["event"] == "hold_unjustified"
                for entry in self.ledger.events
            )
        )

    def test_stationary_baseline_is_not_restored_over_real_task(self):
        base = FakeTask(1, 1, 5, None, 0, owner="defense")
        self.baselined(base)
        final = FakeTask(1, 2, 5, (3, 3), 4, owner="idle")
        result = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(result, [final])

    def test_cargo_hold_is_deliberate(self):
        ledger = TaskLedger(turn=1)
        cargo = FakeTask(
            1, 1, 5, None, 0, owner="logistics", load={"T": 10}
        )
        plain = FakeTask(1, 1, 0, None, 0, owner="combat")
        choice = ledger.choose([plain, cargo], facts_of=facts_of, turn=1)[0]
        self.assertEqual(choice.task, cargo)

    def test_mutation_and_downgrade_expire_after_grace(self):
        cases = {
            "mutation": FakeTask(1, 2, 5, (2, 2), 5, owner="combat"),
            "downgrade": FakeTask(1, 2, 5, (2, 2), 5, owner="idle"),
        }
        for name, final in cases.items():
            with self.subTest(name=name):
                self.ledger = TaskLedger(turn=1)
                base = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
                self.baselined(base)
                first = self.ledger.reconcile(
                    self.world,
                    [final],
                    facts_of=facts_of,
                    mode="enforce",
                    turn=1,
                )
                self.assertEqual(first, [final])
                self.assertEqual(self.ledger.ships[1].deadline_turn, 1 + 3)
                self.assertEqual(self.ledger.ships[1].event, name)
                second = self.ledger.reconcile(
                    self.world,
                    [final],
                    facts_of=facts_of,
                    mode="enforce",
                    turn=5,
                )
                self.assertEqual(second, [])
                self.assertEqual(self.ledger.ships[1].status, "written_off")
                self.assertEqual(self.ledger.ships[1].event, "expired")

    def test_rotation_no_exit_does_not_start_a_deadline_cycle(self):
        base = FakeTask(1, 1, 5, (1, 1), 0, owner="defense")
        self.baselined(base)
        final = FakeTask(
            1, 1, 5, (1, 1), 0, owner="defense", event="rotated"
        )
        first = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(first, [final])
        intent = self.ledger.ships[1]
        self.assertEqual(intent.event, "rotation_no_exit")
        # A log event: no new deadline, no blocked state.
        self.assertEqual(intent.deadline_turn, 0)
        self.assertEqual(intent.status, "active")
        second = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=5
        )
        self.assertEqual(second, [final])
        self.assertEqual(self.ledger.ships[1].deadline_turn, 0)
        self.assertEqual(self.ledger.ships[1].status, "active")

    def test_rotation_no_exit_does_not_revive_a_written_off_segment(self):
        self.baselined(FakeTask(1, 1, 5, (1, 1), 0, owner="defense"))
        hold = FakeTask(1, 1, 5, (1, 1), 0, owner="defense")
        # A rotated mark without a deadline is what verify flags (I6).
        self.ledger.mark(1, "rotated", deadline_turn=0, turn=1)
        problems = [
            item
            for item in self.ledger.verify([hold], facts_of=facts_of)
            if item["event"] == "rotation_no_exit"
        ]
        self.assertTrue(problems)
        # rotation_no_exit is a log event: it does not set or extend a
        # deadline.
        self.ledger.mark(1, "rotation_no_exit", turn=1)
        intent = self.ledger.ships[1]
        self.assertEqual(intent.deadline_turn, 0)
        self.ledger.mark(1, "rotation_no_exit", turn=2)
        self.assertEqual(intent.deadline_turn, 0)
        # A written-off segment stays written off.
        self.ledger.mark(
            1,
            "expired",
            status="written_off",
            deadline_turn=0,
            turn=2,
        )
        history = len(intent.history)
        self.ledger.mark(1, "rotation_no_exit", turn=3)
        self.assertEqual(intent.status, "written_off")
        self.assertEqual(len(intent.history), history)

    def test_log_only_hold_is_not_expired(self):
        self.baselined(
            FakeTask(1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9))
        )
        intent = self.ledger.ships[1]
        intent.status = "blocked"
        intent.event = "hold_unjustified"
        intent.deadline_turn = 1
        hold = FakeTask(
            1, 1, 5, None, 0, owner="defense", fuel=fuel(on_board=9)
        )
        self.ledger.reconcile(
            self.world, [hold], facts_of=facts_of, mode="enforce", turn=2
        )
        self.assertNotIn(
            "expired", [entry["event"] for entry in self.ledger.events]
        )
        self.assertNotEqual(self.ledger.ships[1].status, "written_off")
        self.assertEqual(self.ledger.ships[1].deadline_turn, 1)

    def test_log_only_rotation_is_not_expired(self):
        self.baselined(FakeTask(1, 1, 5, (1, 1), 0, owner="defense"))
        intent = self.ledger.ships[1]
        intent.status = "rotated"
        intent.event = "rotated"
        intent.deadline_turn = 1
        final = FakeTask(
            1, 2, 5, (2, 2), 3, owner="defense", event="rotated"
        )
        self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=2
        )
        self.assertNotIn(
            "expired", [entry["event"] for entry in self.ledger.events]
        )
        self.assertEqual(self.ledger.ships[1].deadline_turn, 1)

    def test_pair_half_is_not_overwritten_by_baseline(self):
        base = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        self.baselined(base)
        giver = FakeTask(1, 1, 2, None, 0, owner="tanker", fuel_give=10)
        receiver = FakeTask(
            2, 11, 0, None, 0, owner="logistics", fuel_target=20
        )
        result = self.ledger.reconcile(
            self.world,
            [giver, receiver],
            facts_of=facts_of,
            mode="enforce",
            turn=1,
        )
        self.assertIn(giver, result)
        self.assertNotIn(base, result)

    def test_split_fuel_pair_drops_both_halves_after_grace(self):
        giver = FakeTask(1, 1, 2, None, 0, owner="tanker", fuel_give=10)
        receiver = FakeTask(
            2, 11, 0, None, 0, owner="logistics", fuel_target=20
        )
        self.ledger.choose(
            [giver, receiver], facts_of=facts_of, turn=1
        )
        self.ledger.release(2, turn=1)
        pending = self.ledger.reconcile(
            self.world, [giver], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(pending, [giver])
        result = self.ledger.reconcile(
            self.world, [giver], facts_of=facts_of, mode="enforce", turn=2
        )
        self.assertEqual(result, [])
        self.assertEqual(self.ledger.ships[1].status, "released")
        self.assertEqual(self.ledger.ships[2].status, "released")

    def test_expired_pair_half_cancels_both(self):
        pair = pair_id_for(1, 1, 2)
        first = FakeTask(
            1, 11, 2, (1, 1), 4,
            owner="tanker", pair_id=pair, pair_role="giver",
        )
        second = FakeTask(
            2, 11, 1, (1, 1), 4,
            owner="logistics", pair_id=pair, pair_role="receiver",
        )
        self.ledger.choose([first, second], facts_of=facts_of, turn=1)
        self.ledger.ships[1].deadline_turn = 1
        self.ledger.ships[1].event = "mutation"
        result = self.ledger.reconcile(
            self.world,
            [first, second],
            facts_of=facts_of,
            mode="enforce",
            turn=2,
        )
        self.assertEqual(result, [])
        self.assertEqual(self.ledger.ships[1].status, "released")
        self.assertEqual(self.ledger.ships[2].status, "released")
        self.assertTrue(
            any(
                entry["event"] == "expired"
                for entry in self.ledger.events
            )
        )

    def test_normal_task_clears_pair_fields(self):
        pair = pair_id_for(1, 1, 2)
        base = FakeTask(
            1, 11, 2, (1, 1), 4,
            owner="tanker", pair_id=pair, pair_role="giver",
        )
        self.baselined(base)
        final = FakeTask(1, 4, 5, (2, 2), 5, owner="combat")
        self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(self.ledger.ships[1].pair_id, "")
        self.assertEqual(self.ledger.ships[1].pair_role, "")

    def test_expired_with_resolution_gets_a_finite_deadline(self):
        base = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        self.baselined(base)
        intent = self.ledger.ships[1]
        intent.deadline_turn = 1
        intent.status = "blocked"
        intent.event = "mutation"
        final = FakeTask(1, 2, 5, (2, 2), 0, owner="combat")
        resolved = FakeTask(1, 4, 5, (1, 1), 5, owner="combat")
        result = self.ledger.reconcile(
            self.world,
            [final],
            facts_of=facts_of,
            resolve=lambda task, intent: resolved,
            mode="enforce",
            turn=3,
        )
        self.assertEqual(result, [resolved])
        intent = self.ledger.ships[1]
        self.assertEqual(intent.status, "blocked")
        self.assertGreater(intent.deadline_turn, 0)

    def test_owner_change_starts_a_new_segment(self):
        base = FakeTask(1, 1, 5, (1, 1), 4, owner="scout")
        choice = self.baselined(base)
        final = FakeTask(
            1, 1, 5, (1, 1), 4, owner="tanker", task_id=choice.task_id
        )
        result = self.ledger.reconcile(
            self.world, [final], facts_of=facts_of, mode="enforce", turn=1
        )
        intent = self.ledger.ships[1]
        self.assertNotEqual(intent.task_id, choice.task_id)
        self.assertEqual(intent.prior_task_id, choice.task_id)
        self.assertEqual(intent.prior_owner, "scout")
        self.assertEqual(intent.owner, "tanker")
        self.assertEqual(result[0].task_id, intent.task_id)

    def test_active_waiting_half_is_not_a_split(self):
        pair = pair_id_for(1, 1, 2)
        first = FakeTask(
            1, 11, 2, (1, 1), 4,
            owner="tanker", pair_id=pair, pair_role="giver",
        )
        second = FakeTask(
            2, 11, 1, (1, 1), 4,
            owner="logistics", pair_id=pair, pair_role="receiver",
        )
        self.ledger.choose([first, second], facts_of=facts_of, turn=1)
        # The receiver has no task this turn but its intent is alive: the
        # pair is waiting, not split.
        result = self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=1
        )
        self.assertEqual(result, [first])
        self.assertEqual(self.ledger.ships[1].pair_strikes, 0)
        self.assertEqual(self.ledger.ships[2].pair_strikes, 0)
        self.assertNotIn(
            "pair_split", [entry["event"] for entry in self.ledger.events]
        )
        self.assertEqual(
            [
                item
                for item in self.ledger.verify([first], facts_of=facts_of)
                if item["invariant"] == "I5"
            ],
            [],
        )

    def test_new_pair_after_cancel_gets_full_grace(self):
        pair = pair_id_for(1, 1, 2)
        first = FakeTask(
            1, 11, 2, (1, 1), 4,
            owner="tanker", pair_id=pair, pair_role="giver",
        )
        second = FakeTask(
            2, 11, 1, (1, 1), 4,
            owner="logistics", pair_id=pair, pair_role="receiver",
        )
        self.ledger.choose([first, second], facts_of=facts_of, turn=1)
        self.ledger.release(2, turn=1)
        self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=1
        )
        self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=2
        )
        # The cancelled pair left no strikes or pair fields behind.
        self.assertEqual(self.ledger.ships[1].pair_id, "")
        self.assertEqual(self.ledger.ships[1].pair_role, "")
        self.assertEqual(self.ledger.ships[1].pair_strikes, 0)
        # The same two ships form a new pair: it must get the full grace.
        self.ledger.choose([first, second], facts_of=facts_of, turn=3)
        self.assertEqual(self.ledger.ships[1].pair_strikes, 0)
        self.ledger.release(2, turn=3)
        result = self.ledger.reconcile(
            self.world, [first], facts_of=facts_of, mode="enforce", turn=3
        )
        self.assertEqual(result, [first])
        self.assertEqual(self.ledger.ships[1].pair_strikes, 1)
        self.assertNotEqual(self.ledger.ships[1].status, "released")

    def test_pair_task_id_is_realigned(self):
        pair = pair_id_for(0, 1, 2)
        tug = FakeTask(
            1, 7, 0, None, 0, owner="tow", pair_id=pair, pair_role="tug"
        )
        towed = FakeTask(
            2, 7, 0, None, 0,
            owner="logistics", pair_id=pair, pair_role="towed",
        )
        self.ledger.choose([tug, towed], facts_of=facts_of, turn=1)
        intent_id = self.ledger.ships[1].task_id
        stale = FakeTask(
            1, 7, 0, None, 0, owner="tow", pair_id=pair,
            pair_role="tug", task_id="T0-1-0001",
        )
        result = self.ledger.reconcile(
            self.world,
            [stale, towed],
            facts_of=facts_of,
            mode="enforce",
            turn=1,
        )
        self.assertEqual(result[0].task_id, intent_id)
        self.ledger.choose([tug, towed], facts_of=facts_of, turn=2)
        self.assertFalse(
            any(
                entry["event"] == "task_id_reuse"
                for entry in self.ledger.events
            )
        )


# ---------------------------------------------------------------------------
# Finalizer, economy helpers, records
# ---------------------------------------------------------------------------
class FinalizeEconomyTests(unittest.TestCase):
    def setUp(self):
        self.ledger = TaskLedger(turn=4)
        self.ledger.claim(
            FakeTask(1, 1, 5, (1, 1), 5, owner="combat", fuel=fuel(on_board=9)),
            turn=4,
        )

    def test_record_finalize_blocks_zero_speed_with_fuel(self):
        entry = self.ledger.record_finalize(1, "speed", 5, 0, "no engines")
        self.assertEqual(entry["event"], "finalized")
        intent = self.ledger.ships[1]
        self.assertEqual(intent.status, "blocked")
        self.assertEqual(intent.deadline_turn, 4 + 3)
        self.assertEqual(intent.history[-1]["field"], "speed")

    def test_record_finalize_without_fuel_does_not_block(self):
        self.ledger.ships[1].fuel = FuelBudget(on_board=0)
        self.ledger.record_finalize(1, "speed", 5, 0)
        self.assertEqual(self.ledger.ships[1].status, "active")

    def test_record_finalize_waypoint(self):
        self.ledger.record_finalize(1, "waypoint", (1, 1), (2, 2))
        self.assertEqual(self.ledger.ships[1].waypoint, (2, 2))

    def test_record_finalize_unknown_ship(self):
        self.assertIsNone(self.ledger.record_finalize(77, "speed", 1, 0))

    def test_preempt(self):
        intent = self.ledger.preempt(1, by="economy", turn=4)
        self.assertEqual(intent.owner, "economy")
        self.assertEqual(intent.preempted_by, "owner:economy")
        self.assertEqual(intent.event, "preempted")
        self.assertTrue(intent.prior_task_id)

    def test_claim_economy_creates_and_keeps(self):
        intent = self.ledger.claim_economy(7, turn=4, reason="haul")
        self.assertEqual(intent.owner, "economy")
        self.assertEqual(intent.task_id, "T4-7-0002")
        same = self.ledger.claim_economy(7, turn=5, reason="haul")
        self.assertEqual(same.task_id, intent.task_id)
        self.assertEqual(same.event, "claimed")

    def test_claim_economy_uses_the_requested_task_id(self):
        intent = self.ledger.claim_economy(7, turn=4, task_id="T4-7-0042")
        self.assertEqual(intent.task_id, "T4-7-0042")
        self.assertGreaterEqual(self.ledger.next_seq, 43)
        history = len(intent.history)
        events = len(self.ledger.events)
        again = self.ledger.claim_economy(7, turn=4, task_id="T4-7-0042")
        self.assertIs(again, intent)
        self.assertEqual(len(intent.history), history)
        self.assertEqual(len(self.ledger.events), events)

    def test_claim_economy_task_id_replaces_a_military_segment(self):
        old = self.ledger.ships[1].task_id
        intent = self.ledger.claim_economy(1, turn=4, task_id="T4-1-0099")
        self.assertEqual(intent.task_id, "T4-1-0099")
        self.assertEqual(intent.prior_task_id, old)
        self.assertEqual(intent.prior_owner, "combat")
        self.assertEqual(intent.history[-1]["prior_task_id"], old)

    def test_claim_economy_refuses_a_used_task_id(self):
        used = self.ledger.ships[1].task_id
        intent = self.ledger.claim_economy(7, turn=4, task_id=used)
        self.assertNotEqual(intent.task_id, used)
        self.assertTrue(
            any(
                entry["event"] == "task_id_reuse"
                for entry in self.ledger.events
            )
        )

    def test_mark_records_event_and_is_idempotent(self):
        intent = self.ledger.mark(
            1, "blocked", deadline_turn=7, reason="hold"
        )
        self.assertEqual(intent.status, "blocked")
        self.assertEqual(intent.event, "blocked")
        self.assertEqual(intent.deadline_turn, 7)
        self.assertEqual(intent.reason, "hold")
        self.assertEqual(intent.history[-1]["event"], "blocked")
        events = len(self.ledger.events)
        history = len(intent.history)
        again = self.ledger.mark(
            1, "blocked", deadline_turn=7, reason="hold"
        )
        self.assertIs(again, intent)
        self.assertEqual(len(self.ledger.events), events)
        self.assertEqual(len(intent.history), history)

    def test_mark_rotated_handoff_is_log_only(self):
        for event in ("rotated", "handoff"):
            intent = self.ledger.mark(1, event, deadline_turn=6)
            self.assertEqual(intent.status, event)
            self.assertEqual(intent.event, event)
            # I6: a rotation never sets or moves a deadline.
            self.assertEqual(intent.deadline_turn, 0)
        cleared = self.ledger.mark(1, "assigned", deadline_turn=0)
        self.assertEqual(cleared.deadline_turn, 0)
        self.assertEqual(cleared.status, "active")

    def test_mark_unknown_event_or_ship(self):
        self.assertIsNone(self.ledger.mark(1, "nonsense"))
        self.assertIsNone(self.ledger.mark(99, "blocked"))

    def test_update_fuel_clears_a_false_short(self):
        self.ledger.ships[1].fuel = FuelBudget.compute(
            100, 10, 0, on_board=10
        )
        self.assertIn(
            "I4", [item["invariant"] for item in self.ledger.verify()]
        )
        self.ledger.update_fuel(
            1, FuelBudget.compute(10, 5, 0, on_board=20), turn=4
        )
        self.assertEqual(
            [
                item
                for item in self.ledger.verify()
                if item["invariant"] == "I4"
            ],
            [],
        )
        self.ledger.update_fuel(
            1,
            {"out": 100, "back": 10, "available": 0, "on_board": 10},
            turn=5,
        )
        self.assertIn(
            "fuel_short",
            [item["event"] for item in self.ledger.verify()],
        )

    def test_update_fuel_records_an_event(self):
        intent = self.ledger.update_fuel(
            1,
            FuelBudget.compute(1, 1, 1, on_board=5),
            event="fuel_short",
        )
        self.assertEqual(intent.event, "fuel_short")
        self.assertEqual(intent.history[-1]["event"], "fuel_short")
        self.assertTrue(
            any(entry["event"] == "fuel_short" for entry in self.ledger.events)
        )
        self.assertIsNone(self.ledger.update_fuel(99, FuelBudget()))

    def test_violations_are_public_and_drainable(self):
        tasks = [
            FakeTask(1, owner="idle"),
            FakeTask(1, owner="combat"),
        ]
        self.ledger.reconcile(
            None, tasks, facts_of=facts_of, mode="shadow", turn=4
        )
        items = self.ledger.violations()
        self.assertTrue(items)
        self.assertEqual(items[0]["invariant"], "I1")
        self.assertEqual(self.ledger.violations(), items)
        drained = self.ledger.drain_violations()
        self.assertEqual(drained, items)
        self.assertEqual(self.ledger.violations(), [])

    def test_drain_violations_can_record_events(self):
        tasks = [
            FakeTask(1, owner="idle"),
            FakeTask(1, owner="combat"),
        ]
        self.ledger.reconcile(
            None, tasks, facts_of=facts_of, mode="shadow", turn=4
        )
        count = len(self.ledger.events)
        drained = self.ledger.drain_violations(record=True)
        self.assertEqual(len(self.ledger.events), count + len(drained))
        self.assertTrue(
            any(
                entry.get("invariant") == "I1"
                for entry in self.ledger.events
            )
        )

    def test_release_marks_and_prunes(self):
        self.ledger.release(1, turn=4, reason="no mission")
        self.assertEqual(self.ledger.ships[1].status, "released")
        self.assertEqual(self.ledger.prune((1,), turn=4), [])
        self.assertEqual(self.ledger.prune((1,), turn=5), [])
        self.assertIn(1, self.ledger.ships)
        self.assertEqual(self.ledger.prune((1,), turn=8), [1])

    def test_cancel_pair(self):
        pair = pair_id_for(4, 1, 2)
        self.ledger.claim(
            FakeTask(2, 11, 1, owner="logistics", pair_id=pair,
                     pair_role="receiver"),
            turn=4,
        )
        self.ledger.ships[1].pair_id = pair
        self.ledger.ships[1].pair_role = "giver"
        cancelled = self.ledger.cancel_pair(pair, turn=4)
        self.assertEqual(cancelled, [1, 2])
        self.assertEqual(self.ledger.ships[2].event, "pair_cancelled")
        for ship_id in (1, 2):
            self.assertEqual(self.ledger.ships[ship_id].pair_id, "")
            self.assertEqual(self.ledger.ships[ship_id].pair_role, "")
            self.assertEqual(self.ledger.ships[ship_id].pair_strikes, 0)

    def test_deadline_is_not_extended_each_turn(self):
        ledger = TaskLedger(turn=1)
        task = FakeTask(
            1, 1, 5, (1, 1), 3, owner="combat", fuel=fuel(on_board=9)
        )
        ledger.claim(task, turn=1)
        for turn in range(1, 11):
            ledger.mark(1, "blocked", deadline_turn=turn + 3, turn=turn)
        intent = ledger.ships[1]
        self.assertEqual(intent.deadline_turn, 1 + 3)
        result = ledger.reconcile(
            None, [task], facts_of=facts_of, mode="enforce", turn=5
        )
        self.assertEqual(result, [])
        self.assertEqual(intent.status, "written_off")
        # A new segment starts a new clock.
        ledger.claim(FakeTask(1, 4, 9, (2, 2), 4, owner="combat"), turn=10)
        ledger.mark(1, "blocked", deadline_turn=13, turn=10)
        self.assertEqual(ledger.ships[1].deadline_turn, 10 + 3)

    def test_mark_blocked_and_pair_split_get_deadlines(self):
        for event in ("blocked", "pair_split"):
            self.ledger.ships[1].deadline_turn = 0
            intent = self.ledger.mark(1, event, turn=4)
            self.assertEqual(intent.deadline_turn, 4 + 3)
        self.ledger.ships[1].deadline_turn = 20
        self.ledger.mark(1, "blocked", turn=5)
        self.assertEqual(self.ledger.ships[1].deadline_turn, 20)

    def test_release_then_new_task_carries_the_prior_segment(self):
        old = self.ledger.ships[1].task_id
        self.ledger.release(1, turn=4)
        self.assertEqual(self.ledger.prune((1,), turn=5), [])
        choice = self.ledger.claim(
            FakeTask(1, 1, 9, (2, 2), 4, owner="idle"), turn=5
        )
        self.assertEqual(choice.event, "preempted")
        self.assertEqual(self.ledger.ships[1].prior_task_id, old)
        self.assertEqual(self.ledger.ships[1].prior_owner, "combat")

    def test_pair_cancel_is_visible_in_telemetry(self):
        pair = pair_id_for(4, 1, 2)
        self.ledger.claim(
            FakeTask(
                2, 11, 1, owner="logistics", pair_id=pair,
                pair_role="receiver",
            ),
            turn=4,
        )
        self.ledger.ships[1].pair_id = pair
        self.ledger.ships[1].pair_role = "giver"
        self.ledger.cancel_pair(pair, turn=4)
        record = self.ledger.task_record(1)
        self.assertEqual(record["event"], "pair_cancelled")
        self.assertEqual(record["last_pair_event"], "pair_cancelled")
        self.assertNotIn("pair_id", record)
        summary = self.ledger.census()
        self.assertGreaterEqual(
            summary["violations"].get("pair_cancelled", 0), 1
        )
        self.assertTrue(
            any(
                item["event"] == "pair_cancelled"
                for item in self.ledger.violations()
            )
        )

    def test_task_record(self):
        record = self.ledger.task_record(1)
        self.assertEqual(record["owner"], "combat")
        self.assertEqual(record["pair_grace"], 2)
        self.assertEqual(record["pair_strikes"], 0)
        self.assertFalse(record["pending_split"])
        self.assertIn("fuel_budget", record)
        self.assertEqual(self.ledger.task_record(99), {})

    def test_task_record_validates_as_a_decision_payload(self):
        import json as json_module

        from vgap_bot.decisions import Decision

        record = self.ledger.task_record(1)
        json_module.dumps(record)
        decision = Decision(
            turn=4,
            race=9,
            actor={"kind": "ship", "id": 1},
            command={"code": 4, "name": "mission", "value": 1},
            reason="test",
            rule_ref=["mech:fuel"],
            task=record,
        )
        decision.validate()

    def test_drop_pair_tasks(self):
        pair = pair_id_for(4, 1, 2)
        first = FakeTask(
            1, 11, 2, owner="tanker", pair_id=pair, pair_role="giver"
        )
        second = FakeTask(
            2, 11, 1, owner="logistics", pair_id=pair,
            pair_role="receiver",
        )
        other = FakeTask(3, 4, 5)
        self.ledger.claim(first, turn=4)
        self.ledger.claim(second, turn=4)
        ids = self.ledger.cancel_pair(pair, turn=4)
        self.assertEqual(ids, [1, 2])
        self.assertEqual(
            self.ledger.drop_pair_tasks([first, second, other], ships=ids),
            [other],
        )
        self.assertEqual(
            self.ledger.drop_pair_tasks([first, second, other], pair),
            [other],
        )

    def test_census(self):
        self.ledger.ships[1].event = "fuel_short"
        summary = self.ledger.census()
        self.assertEqual(summary["active"], 1)
        self.assertEqual(summary["violations"], {"fuel_short": 1})


# ---------------------------------------------------------------------------
# verify (I1-I8)
# ---------------------------------------------------------------------------
class VerifyTests(unittest.TestCase):
    def test_clean_ledger(self):
        ledger = TaskLedger(turn=1)
        ledger.claim(
            FakeTask(1, 1, 5, (1, 1), 3, owner="combat", fuel=fuel()),
            turn=1,
        )
        self.assertEqual(ledger.verify(), [])

    def test_i1_duplicate_task(self):
        ledger = TaskLedger()
        problems = ledger.verify([FakeTask(1), FakeTask(1)])
        self.assertIn("I1", [item["invariant"] for item in problems])

    def test_i2_preempt_without_prior(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T1-1-0002", owner="idle",
            status="active", event="preempted",
        )
        ledger.ships[1].history = [
            {"turn": 1, "event": "assigned", "task_id": "T1-1-0001"},
            {"turn": 2, "event": "preempted", "task_id": "T1-1-0002"},
        ]
        self.assertIn("I2", [item["invariant"] for item in ledger.verify()])

    def test_i2_owner_change_without_id_change_is_not_reuse(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, task_id="T1-1-0001", owner="tanker",
            status="active", event="preempted",
        )
        ledger.ships[1].history = [
            {"turn": 1, "event": "assigned", "task_id": "T1-1-0001"},
            {
                "turn": 2,
                "event": "preempted",
                "task_id": "T1-1-0001",
                "prior_owner": "scout",
            },
        ]
        self.assertNotIn(
            "I2", [item["invariant"] for item in ledger.verify()]
        )

    def test_i2_same_task_id_on_two_ships(self):
        ledger = TaskLedger()
        for ship_id in (1, 2):
            ledger.ships[ship_id] = ShipIntent(
                ship_id=ship_id, task_id="T1-1-0001", status="active"
            )
        problems = [
            item
            for item in ledger.verify()
            if item["invariant"] == "I2"
        ]
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["ship"], 2)

    def test_i3_blocked_without_deadline(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(ship_id=1, status="blocked")
        self.assertIn("I3", [item["invariant"] for item in ledger.verify()])

    def test_i3_hold_with_fuel(self):
        ledger = TaskLedger()
        task = FakeTask(1, 1, 5, None, 0, fuel=fuel(on_board=5))
        self.assertIn(
            "I3", [item["invariant"] for item in ledger.verify([task])]
        )

    def test_i4_tampered_budget(self):
        ledger = TaskLedger()
        intent = ShipIntent(ship_id=1, fuel=FuelBudget(10, 10, 0))
        intent.fuel.required = 1
        ledger.ships[1] = intent
        self.assertIn("I4", [item["invariant"] for item in ledger.verify()])

    def test_i4_fuel_short(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, fuel=FuelBudget.compute(100, 10, 0, on_board=10)
        )
        problems = ledger.verify()
        self.assertIn("fuel_short", [item["event"] for item in problems])

    def test_i4_load_covers_the_leg(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1,
            fuel=FuelBudget.compute(49, 0, 0, on_board=4, load=46),
        )
        self.assertNotIn(
            "fuel_short", [item["event"] for item in ledger.verify()]
        )
        ledger.ships[1].fuel.load = 0
        self.assertIn(
            "fuel_short", [item["event"] for item in ledger.verify()]
        )

    def test_i5_split_pair(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, pair_id="P1-1-2", pair_role="giver", owner="tanker"
        )
        self.assertIn("I5", [item["invariant"] for item in ledger.verify()])

    def test_i5_fuel_halves(self):
        ledger = TaskLedger()
        giver = FakeTask(1, 1, 2, owner="tanker", fuel_give=10)
        receiver = FakeTask(2, 11, 0, owner="logistics", fuel_target=20)
        self.assertEqual(
            [
                item
                for item in ledger.verify([giver, receiver])
                if item["invariant"] == "I5"
            ],
            [],
        )
        self.assertIn(
            "I5",
            [item["invariant"] for item in ledger.verify([giver])],
        )

    def test_i5_complete_pair_is_clean(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, pair_id="P1-1-2", pair_role="giver", owner="tanker"
        )
        ledger.ships[2] = ShipIntent(
            ship_id=2, pair_id="P1-1-2", pair_role="receiver",
            owner="logistics",
        )
        self.assertEqual(ledger.verify(), [])

    def test_i5_tow_pair(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, pair_id="P1-1-2", pair_role="tug", owner="tow"
        )
        ledger.ships[2] = ShipIntent(
            ship_id=2, pair_id="P1-1-2", pair_role="towed",
            owner="logistics",
        )
        self.assertEqual(ledger.verify(), [])
        ledger.ships[2].pair_role = "giver"
        self.assertIn("I5", [item["invariant"] for item in ledger.verify()])

    def test_i6_rotation_without_deadline(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, status="rotated", event="rotated"
        )
        self.assertIn("I6", [item["invariant"] for item in ledger.verify()])

    def test_i7_finalizer_changed_mission(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(ship_id=1)
        ledger.record_finalize(1, "mission", 1, 4)
        self.assertIn("I7", [item["invariant"] for item in ledger.verify()])

    def test_i8_reason_target_mismatch(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(
            ship_id=1, target_id=5, reason="run to #7"
        )
        self.assertIn("I8", [item["invariant"] for item in ledger.verify()])

    def test_i8_callback(self):
        ledger = TaskLedger()
        ledger.ships[1] = ShipIntent(ship_id=1)
        problems = ledger.verify(
            reason_check=lambda intent: "wrong wording"
        )
        self.assertIn("I8", [item["invariant"] for item in problems])


# ---------------------------------------------------------------------------
# Property test: 500 deterministic sequences
# ---------------------------------------------------------------------------
class PropertyTests(unittest.TestCase):
    OWNERS = (
        "combat",
        "intercept",
        "tow",
        "tanker",
        "hiss",
        "first_wave",
        "colony",
        "expansion",
        "logistics",
        "scout",
        "defense",
        "economy",
        "parking",
        "idle",
        "recycle",
    )

    def random_task(self, rng, ship_id):
        out = rng.randint(0, 40)
        back = rng.randint(0, 40)
        available = rng.randint(0, 40)
        margin = rng.choice((0, 0, 5))
        planned = FuelBudget.compute(
            out, back, available, margin=margin
        )
        budget = FuelBudget.compute(
            out,
            back,
            available,
            margin=margin,
            on_board=planned.required + rng.randint(0, 20),
            load=rng.randint(0, 20),
            basis=rng.choice(("known-surface", "dry", "unknown-optimistic")),
        )
        return FakeTask(
            ship_id=ship_id,
            mission=rng.randint(0, 11),
            target_id=rng.choice((0, 1, 2, 3, 4, 5)),
            waypoint=rng.choice((None, (1, 1), (2, 2), (3, 3))),
            speed=rng.randint(0, 6),
            role=rng.choice(("logistics", "scout", "attacker", "garrison")),
            owner=rng.choice(self.OWNERS),
            reason=f"step {rng.randint(0, 9)}",
            fuel=budget,
            rank=rng.randint(0, 3),
        )

    def random_round(self, rng, turn):
        tasks = []
        pair_id = pair_id_for(1, 1, 2)
        has_pair = rng.random() < 0.5
        pair_kind = rng.choice(("id", "fuel"))
        for ship_id in (1, 2):
            if has_pair and pair_kind == "id":
                tasks.append(
                    FakeTask(
                        ship_id,
                        11,
                        2 if ship_id == 1 else 1,
                        (1, 1),
                        4,
                        "logistics",
                        "tanker" if ship_id == 1 else "logistics",
                        "pair",
                        pair_id,
                        "giver" if ship_id == 1 else "receiver",
                        fuel=FuelBudget.compute(20, 10, 5, on_board=40),
                    )
                )
            elif has_pair:
                tasks.append(
                    FakeTask(
                        ship_id,
                        1 if ship_id == 1 else 11,
                        2 if ship_id == 1 else 0,
                        None,
                        0,
                        "logistics",
                        "tanker" if ship_id == 1 else "logistics",
                        "fuel pair",
                        fuel_give=30 if ship_id == 1 else None,
                        fuel_target=50 if ship_id == 2 else None,
                        fuel=FuelBudget.compute(20, 10, 5, on_board=40),
                    )
                )
            if rng.random() < 0.5:
                tasks.append(
                    FakeTask(
                        ship_id,
                        rng.randint(0, 3),
                        0,
                        None,
                        0,
                        "garrison",
                        rng.choice(("idle", "parking")),
                        "fallback",
                        fuel=FuelBudget.compute(5, 5, 5, on_board=20),
                    )
                )
        for ship_id in (3, 4, 5):
            for _ in range(rng.randint(0, 2)):
                tasks.append(self.random_task(rng, ship_id))
        rng.shuffle(tasks)
        return tasks, turn

    def run_sequence(self, rounds):
        ledger = TaskLedger(turn=0)
        snapshots = []
        world = SimpleNamespace(
            ships={index: object() for index in range(1, 8)},
            planets={},
            turn=0,
        )
        for tasks, turn in rounds:
            world.turn = turn
            before = {
                ship_id: (
                    intent.task_id,
                    intent.owner,
                    intent.identity(),
                )
                for ship_id, intent in ledger.ships.items()
            }
            choices = ledger.choose(tasks, facts_of=facts_of, turn=turn)
            # I1: exactly one choice per ship.
            ship_ids = [choice.ship_id for choice in choices]
            self.assertEqual(len(ship_ids), len(set(ship_ids)))
            # I2: an id only changes with a recorded prior segment.
            for choice in choices:
                intent = ledger.ships[choice.ship_id]
                old = before.get(choice.ship_id)
                if old is not None and old[2] == intent.identity():
                    self.assertEqual(old[0], intent.task_id)
                if old is not None and old[0] != intent.task_id:
                    self.assertEqual(intent.prior_task_id, old[0])
                    self.assertEqual(intent.event, "preempted")
            problems = ledger.verify()
            self.assertEqual(
                [item for item in problems if item["invariant"] == "I4"],
                [],
                f"I4 at turn {turn}",
            )
            # I5 is a reconcile invariant (spec 3.4): a split pair is only
            # visible once the post-pass list is checked against the
            # baseline, so the property runs the enforce gate too.
            winners = [choice.task for choice in choices]
            fixed = ledger.reconcile(
                world,
                winners,
                facts_of=facts_of,
                mode="enforce",
                turn=turn,
            )
            problems = ledger.verify(fixed)
            for invariant in ("I1", "I2", "I4", "I5"):
                failing = [
                    item
                    for item in problems
                    if item["invariant"] == invariant
                ]
                self.assertEqual(
                    failing, [], f"{invariant} at turn {turn}"
                )
            snapshots.append(ledger.dumps())
        return ledger, snapshots

    def test_five_hundred_deterministic_sequences(self):
        rng = random.Random(1234)
        for case in range(500):
            rounds = [
                self.random_round(rng, turn)
                for turn in range(1, rng.randint(2, 7))
            ]
            first, snapshots = self.run_sequence(rounds)
            second, again = self.run_sequence(rounds)
            self.assertEqual(snapshots, again, f"case {case} is not deterministic")
            self.assertEqual(first.dumps(), second.dumps())


if __name__ == "__main__":
    unittest.main()
