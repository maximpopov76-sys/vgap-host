"""Tests for the playbook RuleEngine (``vgap_bot.rule_engine``).

Synthetic playbooks exercise ordering, gates, merging and overrides; the real
corpus is evaluated on a real RST and fuzzed deterministically.  Nothing here
starts PHost or applies a policy to the bot.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from vgap_bot.playbook import _sample_metrics, load_playbooks, playbooks_from_data
from vgap_bot.playbook_features import FeatureContext
from vgap_bot.rule_engine import (
    RuleEngine,
    RuleEngineError,
    RuleEngineState,
    RuleStateRecord,
)
from vgap_bot.rst import parse_rst
from vgap_bot.world import World

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"
PLAYBOOKS = ROOT / "arena" / "analysis" / "strategy-sources" / "playbooks-v0.json"

POLICIES = [
    {
        "id": "economy.tax_policy",
        "type": "enum",
        "domain": "economy",
        "values": ["growth", "balanced", "max"],
        "bound_to": "EconomySettings.tax_policy",
        "status": "implemented",
    },
    {
        "id": "fleet.doctrine",
        "type": "enum",
        "domain": "fleet",
        "values": ["defend", "raid", "siege", "hunt", "sweep", "patrol"],
        "bound_to": "MilitarySettings.doctrine",
        "status": "implemented",
    },
    {
        "id": "economy.build_priority",
        "type": "list",
        "domain": "economy",
        "bound_to": "EconomyPolicy.build_priority",
        "status": "implemented",
    },
    {
        "id": "defense.mine_policy",
        "type": "enum",
        "domain": "defense",
        "values": ["chokepoints"],
        "status": "planned",
    },
    {
        "id": "defense.dp_mode",
        "type": "enum",
        "domain": "defense",
        "values": ["none", "minimum", "breakpoints", "max"],
        "status": "planned",
    },
]

ACTIONS = {
    "build.ship_role": {
        "kind": "planner",
        "planner": "military",
        "field": "role_bias",
        "status": "implemented",
    },
    "mission.lay_mines": {
        "kind": "mission",
        "value": 3,
        "const": "MISSION_LAY_MINES",
        "status": "implemented",
    },
}

FEATURES = {
    "planet_owned": {
        "type": "bool",
        "source": "rst",
        "availability": "planet",
    },
    "planet_defense": {
        "type": "int",
        "source": "rst",
        "availability": "planet",
    },
}


def _provenance() -> dict:
    return {
        "confidence": "high",
        "status": "probable",
        "mechanics_dependent": False,
    }


def _rule(
    rule_id: str,
    *,
    when: str = "turn >= 1",
    unless: str | None = None,
    then: dict | None = None,
    priority: int = 100,
    scope: str = "global",
    target_scope: str | None = None,
    for_turns: int | None = None,
    cooldown: int | None = None,
    conflicts_with: tuple[str, ...] = (),
) -> dict:
    data = {
        "id": rule_id,
        "kind": "strategic",
        "title": rule_id,
        "when": when,
        "unless": unless,
        "then": then or {"set": {"economy.tax_policy": "growth"}},
        "expected": [{"metric": "turn", "op": ">=", "value": 1}],
        "priority": priority,
        "scope": scope,
        "source": ["TEST §1"],
        "provenance": _provenance(),
        "conflicts_with": list(conflicts_with),
        "no_probe_reason": "unit test",
    }
    if target_scope is not None:
        data["target_scope"] = target_scope
    if for_turns is not None:
        data["for_turns"] = for_turns
    if cooldown is not None:
        data["cooldown"] = cooldown
    return data


def _counter(
    counter_id: str,
    *,
    when: str = "turn >= 1",
    unless: str | None = None,
    priority: int = 350,
    applies_to: str = "all",
    mode: str = "merge",
    set: dict | None = None,
    add: dict | None = None,
    append: dict | None = None,
    remove: dict | None = None,
    actions: tuple[str, ...] = (),
) -> dict:
    return {
        "id": counter_id,
        "when": when,
        "unless": unless,
        "priority": priority,
        "applies_to": applies_to,
        "mode": mode,
        "set": set or {},
        "add": add or {},
        "append": append or {},
        "remove": remove or {},
        "actions": list(actions),
        "source": ["TEST §1"],
        "provenance": _provenance(),
    }


def make_bundle(
    rules=(),
    *,
    counters=(),
    overrides=(),
    policies=None,
    actions=None,
    features=None,
):
    document = {
        "format": "strategy-playbook/1",
        "source_registry": {"TEST §1": {"origin": "unit test"}},
        "feature_vocabulary": FEATURES if features is None else features,
        "policy_vocabulary": POLICIES if policies is None else policies,
        "action_bindings": ACTIONS if actions is None else actions,
        "probe_registry": {},
        "playbooks": [
            {
                "id": "test-playbook",
                "version": 1,
                "race": None,
                "general": True,
                "archetype": "balanced",
                "doctrine": {
                    "id": "test",
                    "title": "Test",
                    "text": "Synthetic rules for the engine tests.",
                },
                "phases": {
                    "early": {"turns": [1, 20]},
                    "mid": {"turns": [21, 60]},
                    "late": {},
                },
                "rules": list(rules),
                "counters": list(counters),
                "overrides": list(overrides),
                "provenance": {
                    "authors": ["unit test"],
                    "date": "2026-12-15",
                    "method": "synthetic",
                    "rights": "internal",
                    "confidence": "high",
                },
            }
        ],
    }
    return playbooks_from_data(document)


def context(*, turn: int = 5, race: int = 1, phase: str = "early", world=None, **features):
    return FeatureContext(
        world=world,
        turn=turn,
        race=race,
        phase=phase,
        overrides=features,
    )


class OrderingTest(unittest.TestCase):
    def test_priority_wins_and_is_traced(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    priority=100,
                    then={"set": {"economy.tax_policy": "growth"}},
                ),
                _rule(
                    "PB-TST-ECO-002",
                    priority=200,
                    then={"set": {"economy.tax_policy": "max"}},
                ),
            ]
        )
        result = RuleEngine(bundle).step(context())
        self.assertEqual(result.fired_ids, ["PB-TST-ECO-001", "PB-TST-ECO-002"])
        target = result.targets["economy.tax_policy"]
        self.assertEqual(target["value"], "max")
        self.assertEqual(target["emitted_by"], ["PB-TST-ECO-002"])
        self.assertEqual(target["losers"][0]["reason"], "priority")
        self.assertEqual(target["losers"][0]["rule"], "PB-TST-ECO-001")
        self.assertEqual(
            [item["rule"] for item in target["contributions"]],
            ["PB-TST-ECO-001", "PB-TST-ECO-002"],
        )

    def test_specificity_breaks_a_priority_tie(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    when="turn >= 1",
                    then={"set": {"economy.tax_policy": "growth"}},
                ),
                _rule(
                    "PB-TST-ECO-002",
                    when="turn >= 1 and money >= 0",
                    then={"set": {"economy.tax_policy": "max"}},
                ),
            ]
        )
        result = RuleEngine(bundle).step(context(money=10))
        target = result.targets["economy.tax_policy"]
        self.assertEqual(target["value"], "max")
        self.assertEqual(target["losers"][0]["reason"], "specificity")
        self.assertEqual(result.conflicts, [])

    def test_equal_key_collision_is_a_conflict(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    then={"set": {"economy.tax_policy": "growth"}},
                ),
                _rule(
                    "PB-TST-ECO-002",
                    then={"set": {"economy.tax_policy": "max"}},
                ),
            ]
        )
        result = RuleEngine(bundle).step(context())
        conflicts = [
            item for item in result.conflicts if item["kind"] == "equal-key"
        ]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["winner"], "PB-TST-ECO-002")
        self.assertEqual(result.targets["economy.tax_policy"]["value"], "max")

    def test_single_playbook_and_list_inputs(self) -> None:
        bundle = make_bundle([_rule("PB-TST-ECO-001")])
        playbook = bundle.playbooks[0]
        self.assertEqual(
            RuleEngine(playbook).step(context()).fired_ids,
            ["PB-TST-ECO-001"],
        )
        self.assertEqual(
            RuleEngine([playbook]).step(context()).fired_ids,
            ["PB-TST-ECO-001"],
        )
        with self.assertRaises(RuleEngineError):
            RuleEngine("not-a-playbook")  # type: ignore[arg-type]


class ConditionTest(unittest.TestCase):
    def test_unless_blocks(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    when="turn >= 1",
                    unless="threat_level >= 3",
                    then={"set": {"economy.tax_policy": "max"}},
                )
            ]
        )
        engine = RuleEngine(bundle)
        blocked = engine.step(context(threat_level=4))
        self.assertEqual(blocked.fired, [])
        allowed = engine.step(context(threat_level=2))
        self.assertEqual(allowed.fired_ids, ["PB-TST-ECO-001"])

    def test_unresolved_feature_does_not_fire(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    when="bases >= 1",
                    then={"set": {"economy.tax_policy": "max"}},
                )
            ]
        )
        result = RuleEngine(bundle).step(context())
        self.assertEqual(result.fired, [])
        self.assertEqual(result.unresolved[0]["rule"], "PB-TST-ECO-001")
        self.assertIn("bases", result.unresolved[0]["features"])

    def test_phase_scope(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    scope="phase:mid",
                    then={"set": {"economy.tax_policy": "max"}},
                )
            ]
        )
        engine = RuleEngine(bundle)
        early = engine.step(context(phase="early"))
        self.assertEqual(early.fired, [])
        self.assertEqual(early.skipped[0]["reason"], "phase")
        mid = engine.step(context(phase="mid"))
        self.assertEqual(mid.fired_ids, ["PB-TST-ECO-001"])

    def test_for_turns_hysteresis(self) -> None:
        bundle = make_bundle(
            [_rule("PB-TST-ECO-001", for_turns=2)]
        )
        engine = RuleEngine(bundle)
        state = RuleEngineState()
        fired: list[int] = []
        for turn in (1, 2, 3):
            result = engine.step(context(turn=turn), state)
            if result.fired:
                fired.append(turn)
            if turn == 1:
                self.assertEqual(result.skipped[0]["reason"], "for_turns")
        self.assertEqual(fired, [2, 3])
        record = state.record("PB-TST-ECO-001")
        self.assertEqual(record.fired_count, 1)
        self.assertTrue(record.active)

    def test_cooldown_blocks_reactivation(self) -> None:
        bundle = make_bundle(
            [_rule("PB-TST-ECO-001", when="money >= 10", cooldown=2)]
        )
        engine = RuleEngine(bundle)
        state = RuleEngineState()
        fired: list[int] = []
        for turn, money in ((1, 20), (2, 0), (3, 20), (4, 20)):
            result = engine.step(context(turn=turn, money=money), state)
            if result.fired:
                fired.append(turn)
            if turn == 3:
                self.assertEqual(result.skipped[0]["reason"], "cooldown")
        self.assertEqual(fired, [1, 4])
        self.assertEqual(state.record("PB-TST-ECO-001").fired_count, 2)

    def test_same_turn_is_idempotent(self) -> None:
        bundle = make_bundle([_rule("PB-TST-ECO-001")])
        engine = RuleEngine(bundle)
        state = RuleEngineState()
        first = engine.step(context(turn=5), state)
        second = engine.step(context(turn=5), state)
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(state.record("PB-TST-ECO-001").fired_count, 1)


class MergeTest(unittest.TestCase):
    def test_counter_merges_after_rules(self) -> None:
        bundle = make_bundle(
            [_rule("PB-TST-ECO-001", then={"set": {"economy.tax_policy": "growth"}})],
            counters=[
                _counter(
                    "C-TST-01",
                    priority=350,
                    set={"economy.tax_policy": "max"},
                )
            ],
        )
        result = RuleEngine(bundle).step(context())
        target = result.targets["economy.tax_policy"]
        self.assertEqual(target["value"], "max")
        self.assertEqual(
            [item["rule"] for item in target["contributions"]],
            ["PB-TST-ECO-001", "C-TST-01"],
        )
        self.assertEqual(result.counters[0]["id"], "C-TST-01")
        self.assertEqual(result.counters[0]["status"], "applied")

    def test_add_append_remove(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    then={
                        "set": {
                            "economy.build_priority": [
                                "base",
                                "warship",
                                "tech",
                            ]
                        }
                    },
                ),
                _rule(
                    "PB-TST-ECO-002",
                    priority=200,
                    when="turn >= 1",
                    then={
                        "append": {
                            "economy.build_priority": ["warship", "escort"]
                        },
                        "remove": {"economy.build_priority": ["tech"]},
                    },
                ),
            ]
        )
        result = RuleEngine(bundle).step(context())
        self.assertEqual(
            result.targets["economy.build_priority"]["value"],
            ["base", "warship", "escort"],
        )

    def test_override_replace(self) -> None:
        base = _rule(
            "PB-TST-ECO-001",
            then={"set": {"economy.tax_policy": "growth"}},
        )
        bundle = make_bundle(
            [base],
            overrides=[
                _counter(
                    "OV-TST-01",
                    priority=450,
                    applies_to="rule:PB-TST-ECO-001",
                    mode="replace",
                    set={"economy.tax_policy": "max"},
                )
            ],
        )
        result = RuleEngine(bundle).step(context())
        self.assertEqual(
            result.targets["economy.tax_policy"]["value"], "max"
        )
        self.assertEqual(result.replaced[0]["rule"], "PB-TST-ECO-001")
        self.assertEqual(result.replaced[0]["by"], "OV-TST-01")

    def test_override_disable(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    then={"set": {"fleet.doctrine": "raid"}},
                )
            ],
            overrides=[
                _counter(
                    "OV-TST-02",
                    priority=460,
                    applies_to="rule:PB-TST-ECO-001",
                    mode="disable",
                )
            ],
        )
        result = RuleEngine(bundle).step(context())
        self.assertNotIn("fleet.doctrine", result.targets)
        self.assertEqual(result.disabled[0]["rule"], "PB-TST-ECO-001")
        self.assertEqual(result.disabled[0]["by"], "OV-TST-02")

    def test_override_target_inactive(self) -> None:
        bundle = make_bundle(
            [_rule("PB-TST-ECO-001", when="turn >= 100")],
            overrides=[
                _counter(
                    "OV-TST-03",
                    applies_to="rule:PB-TST-ECO-001",
                    mode="merge",
                    set={"economy.tax_policy": "max"},
                )
            ],
        )
        result = RuleEngine(bundle).step(context())
        self.assertEqual(result.overrides[0]["status"], "target-inactive")


class ObjectTargetTest(unittest.TestCase):
    """``target_scope: object`` rules merge per object, not per empire."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.world = World.from_rst(parse_rst(G1 / "player1.rst"))

    @classmethod
    def context(cls, **features) -> FeatureContext:
        return FeatureContext(world=cls.world, overrides=features)

    def test_different_objects_do_not_conflict(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-DEF-001",
                    when="planet_defense >= 1",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "breakpoints"}},
                ),
                _rule(
                    "PB-TST-DEF-002",
                    when="planet_defense < 1",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "minimum"}},
                ),
            ]
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertEqual(result.targets, {})
        self.assertEqual(result.conflicts, [])
        values = {
            key: records["defense.dp_mode"]["value"]
            for key, records in result.object_targets.items()
        }
        self.assertTrue(values)
        self.assertIn("breakpoints", values.values())
        self.assertIn("minimum", values.values())
        for records in result.object_targets.values():
            record = records["defense.dp_mode"]
            self.assertEqual(len(record["emitted_by"]), 1)
            self.assertEqual(record["winner"], record["emitted_by"][0])
            self.assertEqual(record["status"], "planned")
        self.assertEqual(
            result.object_policy(),
            {
                key: {"defense.dp_mode": records["defense.dp_mode"]["value"]}
                for key, records in result.object_targets.items()
            },
        )
        payload = result.to_dict()
        self.assertEqual(payload, json.loads(json.dumps(payload)))

    def test_equal_key_conflict_is_per_object(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-DEF-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "breakpoints"}},
                ),
                _rule(
                    "PB-TST-DEF-002",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "minimum"}},
                ),
            ]
        )
        result = RuleEngine(bundle).step(self.context())
        equal = [item for item in result.conflicts if item["kind"] == "equal-key"]
        self.assertTrue(equal)
        self.assertEqual(len(equal), len(result.object_targets))
        self.assertTrue(
            all(item["object"] in result.object_targets for item in equal)
        )
        self.assertTrue(
            all(item["winner"] == "PB-TST-DEF-002" for item in equal)
        )

    def test_global_targets_are_not_mixed(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    then={"set": {"economy.tax_policy": "growth"}},
                ),
                _rule(
                    "PB-TST-ECO-002",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"economy.tax_policy": "max"}},
                ),
            ]
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertEqual(
            result.targets["economy.tax_policy"]["value"], "growth"
        )
        self.assertEqual(
            result.targets["economy.tax_policy"]["emitted_by"],
            ["PB-TST-ECO-001"],
        )
        object_values = {
            key: records["economy.tax_policy"]["value"]
            for key, records in result.object_targets.items()
        }
        self.assertTrue(object_values)
        self.assertEqual(set(object_values.values()), {"max"})
        self.assertEqual(result.conflicts, [])

    def test_actions_are_recorded_as_before(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-MIL-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"actions": ["build.ship_role"]},
                )
            ]
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertTrue(result.actions)
        self.assertTrue(
            all(item["action"] == "build.ship_role" for item in result.actions)
        )
        self.assertEqual(len(result.actions), len(result.fired))

    def test_add_append_remove_are_per_object(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={
                        "set": {
                            "economy.build_priority": ["base", "tech"]
                        }
                    },
                ),
                _rule(
                    "PB-TST-ECO-002",
                    priority=200,
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={
                        "append": {
                            "economy.build_priority": ["warship"]
                        },
                        "remove": {"economy.build_priority": ["tech"]},
                    },
                ),
            ]
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertTrue(result.object_targets)
        for records in result.object_targets.values():
            self.assertEqual(
                records["economy.build_priority"]["value"],
                ["base", "warship"],
            )

    def test_global_counter_does_not_enter_object_targets(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-ECO-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"economy.tax_policy": "growth"}},
                )
            ],
            counters=[
                _counter(
                    "C-TST-01",
                    priority=350,
                    set={"economy.tax_policy": "max"},
                )
            ],
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertEqual(
            result.targets["economy.tax_policy"]["value"], "max"
        )
        self.assertEqual(
            {
                records["economy.tax_policy"]["value"]
                for records in result.object_targets.values()
            },
            {"growth"},
        )

    def test_override_merge_lands_on_the_same_object(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-DEF-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "breakpoints"}},
                )
            ],
            overrides=[
                _counter(
                    "OV-TST-01",
                    priority=350,
                    applies_to="rule:PB-TST-DEF-001",
                    mode="merge",
                    set={"defense.dp_mode": "max"},
                )
            ],
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertTrue(result.object_targets)
        for records in result.object_targets.values():
            target = records["defense.dp_mode"]
            self.assertEqual(target["value"], "max")
            self.assertIn("OV-TST-01", target["emitted_by"])

    def test_override_replace_applies_to_every_object(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-DEF-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "breakpoints"}},
                )
            ],
            overrides=[
                _counter(
                    "OV-TST-02",
                    priority=450,
                    applies_to="rule:PB-TST-DEF-001",
                    mode="replace",
                    set={"defense.dp_mode": "max"},
                )
            ],
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertEqual(len(result.replaced), 1)
        values = {
            records["defense.dp_mode"]["value"]
            for records in result.object_targets.values()
        }
        self.assertEqual(values, {"max"})

    def test_override_disable_removes_object_targets(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-DEF-001",
                    when="planet_owned",
                    scope="planet",
                    target_scope="object",
                    then={"set": {"defense.dp_mode": "breakpoints"}},
                )
            ],
            overrides=[
                _counter(
                    "OV-TST-03",
                    priority=460,
                    applies_to="rule:PB-TST-DEF-001",
                    mode="disable",
                )
            ],
        )
        result = RuleEngine(bundle).step(self.context())
        self.assertEqual(result.object_targets, {})
        self.assertEqual(result.disabled[0]["rule"], "PB-TST-DEF-001")

    def test_global_evaluated_scope_uses_empire_key(self) -> None:
        bundle = make_bundle(
            [
                _rule(
                    "PB-TST-FLT-001",
                    scope="fleet",
                    target_scope="object",
                    then={"set": {"fleet.doctrine": "raid"}},
                )
            ]
        )
        result = RuleEngine(bundle).step(self.context())
        expected = f"empire:{self.world.player}"
        self.assertEqual(list(result.object_targets), [expected])
        self.assertEqual(
            result.object_policy(expected), {"fleet.doctrine": "raid"}
        )


class CrossPlaybookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_playbooks(PLAYBOOKS)

    def test_general_and_race_conflict_is_resolved_by_priority(self) -> None:
        result = RuleEngine(self.bundle).step(
            context(turn=5, race=1, ship_limit_pct=0.85)
        )
        self.assertIn("PB-FED-ECO-003", result.fired_ids)
        self.assertIn("PB-GEN-ECO-001", result.fired_ids)
        declared = [
            item
            for item in result.conflicts
            if item["kind"] == "declared"
            and set(item["rules"])
            == {"PB-FED-ECO-003", "PB-GEN-ECO-001"}
        ]
        self.assertEqual(len(declared), 1)
        self.assertEqual(declared[0]["resolved_by"], "priority")
        # Higher priority number is applied later and wins.
        self.assertEqual(declared[0]["winner"], "PB-FED-ECO-003")
        self.assertEqual(
            result.targets["economy.build_priority"]["emitted_by"],
            ["PB-FED-ECO-003"],
        )

    def test_real_corpus_runs_every_rule(self) -> None:
        world = World.from_rst(parse_rst(G1 / "player1.rst"))
        context_obj = FeatureContext(
            world=world,
            esb=75,
            host_is_phost=True,
            base_idle_turns=2,
            own_minefield_near_path=True,
        )
        result = RuleEngine(self.bundle).step(context_obj)
        self.assertEqual(len(result.trace), 40)
        self.assertEqual(
            {item["rule"] for item in result.trace},
            set(self.bundle.rule_ids),
        )
        for entry in result.unresolved:
            self.assertNotIn("<expression>", entry["features"])
        payload = result.to_dict()
        self.assertEqual(payload, json.loads(json.dumps(payload)))
        self.assertTrue(payload["fired"])
        # host_is_phost is supplied, so OV-GEN-01 replaces PB-GEN-DEF-001.
        self.assertTrue(
            any(
                item["rule"] == "PB-GEN-DEF-001"
                and item["by"] == "OV-GEN-01"
                for item in result.replaced
            ),
            result.replaced,
        )

    def test_real_corpus_object_targets_keep_equal_key_conflicts_apart(
        self,
    ) -> None:
        world = World.from_rst(parse_rst(G1 / "player1.rst"))
        result = RuleEngine(self.bundle).step(FeatureContext(world=world))
        equal = [
            item for item in result.conflicts if item["kind"] == "equal-key"
        ]
        # The two planet rules no longer collide: their defense.dp_mode is
        # keyed by the planet, not by the empire.
        self.assertFalse(
            any(
                set(item["rules"]) == {"PB-GEN-DEF-001", "PB-GEN-DEF-002"}
                for item in equal
            ),
            equal,
        )
        planet_targets = {
            key: records["defense.dp_mode"]["value"]
            for key, records in result.object_targets.items()
            if "defense.dp_mode" in records
        }
        self.assertTrue(planet_targets)
        self.assertTrue(
            all(key.startswith("planet:") for key in planet_targets)
        )
        self.assertIn("breakpoints", planet_targets.values())
        self.assertIn("minimum", planet_targets.values())
        # Global targets stay global: a global rule still sets dp_mode and
        # the object rules do not leak into it.
        self.assertIn("defense.dp_mode", result.targets)
        for rule_id in ("PB-GEN-DEF-001", "PB-GEN-DEF-002"):
            self.assertNotIn(
                rule_id, result.targets["defense.dp_mode"]["emitted_by"]
            )
        # JSON-safe and deterministic.
        payload = result.to_dict()
        self.assertEqual(payload, json.loads(json.dumps(payload)))
        self.assertEqual(payload["object_policy"], result.object_policies)

    def test_fuzz_500_seeds_is_deterministic(self) -> None:
        world = World.from_rst(parse_rst(G1 / "player1.rst"))
        engine = RuleEngine(self.bundle)
        for seed in range(500):
            rng = random.Random(seed)
            metrics = _sample_metrics(self.bundle, rng)
            context_obj = FeatureContext(
                world=world,
                turn=metrics.get("turn"),
                race=1,
                overrides=metrics,
            )
            first = engine.step(context_obj, RuleEngineState())
            second = engine.step(context_obj, RuleEngineState())
            self.assertEqual(first.to_dict(), second.to_dict(), seed)
            json.dumps(first.to_dict())


class StateTest(unittest.TestCase):
    def test_state_roundtrip_and_json(self) -> None:
        state = RuleEngineState(
            turn=7,
            phase="mid",
            rules={
                "PB-TST-ECO-001@planet:3": RuleStateRecord(
                    streak=2,
                    active=True,
                    last_active=7,
                    fired_count=4,
                )
            },
        )
        payload = state.to_json()
        self.assertEqual(payload, json.loads(json.dumps(payload)))
        restored = RuleEngineState.from_json(payload)
        self.assertEqual(restored.to_json(), payload)

    def test_state_file_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            state = RuleEngineState(turn=3)
            state.rules["PB-TST-ECO-001"] = RuleStateRecord(
                streak=1, active=True, last_active=3, fired_count=1
            )
            saved = state.save(path)
            self.assertEqual(saved, path)
            state.save(path)  # the previous file becomes .bak
            loaded = RuleEngineState.load(path)
            self.assertEqual(loaded.to_json(), state.to_json())
            # A broken file falls back to .bak.
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(
                RuleEngineState.load(path).turn, state.turn
            )

    def test_turn_going_backwards_resets(self) -> None:
        bundle = make_bundle([_rule("PB-TST-ECO-001", for_turns=2)])
        engine = RuleEngine(bundle)
        state = RuleEngineState()
        engine.step(context(turn=10), state)
        self.assertEqual(state.turn, 10)
        engine.step(context(turn=2), state)
        self.assertEqual(state.turn, 2)
        self.assertEqual(state.record("PB-TST-ECO-001").streak, 1)


class CliTest(unittest.TestCase):
    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess:
        environment = {"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}
        return subprocess.run(
            [sys.executable, "-m", "vgap_bot.rule_engine", *arguments],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_json_run_on_real_rst(self) -> None:
        result = self.run_cli(
            "--bundle",
            str(PLAYBOOKS),
            "--rst",
            str(G1 / "player1.rst"),
            "--race",
            "1",
            "--json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["engine"]["turn"], 65)
        self.assertIn("turn", payload["features"]["values"])
        self.assertTrue(payload["engine"]["playbooks"])

    def test_feature_override_and_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "state.json"
            result = self.run_cli(
                "--bundle",
                str(PLAYBOOKS),
                "--turn",
                "5",
                "--race",
                "1",
                "--phase",
                "early",
                "--feature",
                "ship_limit_pct=0.85",
                "--esb",
                "75",
                "--state",
                str(state_path),
                "--save-state",
                "--json",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(state_path.exists())
            payload = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["turn"], 5)

    def test_bad_feature_exits_2(self) -> None:
        result = self.run_cli(
            "--bundle", str(PLAYBOOKS), "--feature", "broken"
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("NAME=VALUE", result.stderr)


if __name__ == "__main__":
    unittest.main()
