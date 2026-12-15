"""Tests for the decision-log analyzer (``bots.tools.analyze_decisions``).

Every detector is exercised twice: on a synthetic record set that should
trigger it and on one that should not.  No game data is needed.
Run with::

    python -m unittest tests.test_analyze_decisions -v
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bots.tools import analyze_decisions as ad


def rec(
    turn=1,
    race=1,
    kind="ship",
    ident=1,
    code=2,
    name="speed",
    value=3,
    rule_ref=("heuristic:campaign",),
    confidence=0.5,
    inputs=None,
    alternatives=None,
    summary="synthetic",
    record_kind=None,
):
    record = {
        "turn": turn,
        "race": race,
        "actor": {"kind": kind, "id": ident},
        "command": {"code": code, "name": name, "value": value},
        "summary": summary,
        "reason": "because",
        "rule_ref": list(rule_ref),
        "inputs": dict(inputs or {}),
        "alternatives": list(alternatives or []),
        "confidence": confidence,
    }
    if record_kind is not None:
        record["kind"] = record_kind
    return record


def finding(report, ident):
    for item in report.findings:
        if item.id == ident:
            return item
    return None


def run(records, **kwargs):
    return ad.analyze(records, files=1, **kwargs)


class LoadingTests(unittest.TestCase):
    def test_discover_filters_by_turn_and_loads_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "G1"
            (root / "turn001").mkdir(parents=True)
            (root / "turn062").mkdir(parents=True)
            (root / "turn001" / "race1.jsonl").write_text(
                json.dumps(rec(turn=1)) + "\n", encoding="utf-8"
            )
            (root / "turn062" / "race2.jsonl").write_text(
                json.dumps(rec(turn=62, race=2)) + "\n\n", encoding="utf-8"
            )
            everything = ad.discover_jsonl(root)
            self.assertEqual(len(everything), 2)
            only_62 = ad.discover_jsonl(root, turn=62)
            self.assertEqual([path.parent.name for path in only_62], ["turn062"])

            records, errors = ad.load_records(only_62)
            self.assertEqual(errors, [])
            self.assertEqual([record["turn"] for record in records], [62])
            self.assertEqual(records[0]["_source"], str(only_62[0]))

    def test_malformed_lines_are_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "race1.jsonl"
            path.write_text(
                json.dumps(rec()) + "\nnot json\n[1, 2]\n", encoding="utf-8"
            )
            records, errors = ad.load_records([path])
            self.assertEqual(len(records), 1)
            self.assertEqual(len(errors), 2)
            self.assertTrue(all(error["file"] == str(path) for error in errors))

    def test_discover_missing_root_is_empty(self):
        self.assertEqual(ad.discover_jsonl("/does/not/exist"), [])


class AggregateTests(unittest.TestCase):
    def test_counts_by_prefix_command_actor_and_confidence(self):
        records = [
            rec(name="mission", rule_ref=["expert:E1", "heuristic:campaign"],
                confidence=0.5),
            rec(ident=2, kind="planet", name="mines",
                rule_ref=["mech:cost"], confidence=0.8),
        ]
        aggregates = ad.aggregate(records)
        prefixes = {row["key"]: row["count"] for row in aggregates["by_rule_prefix"]}
        self.assertEqual(
            prefixes, {"expert": 1, "heuristic": 1, "mech": 1}
        )
        commands = {row["key"]: row["count"] for row in aggregates["by_command"]}
        self.assertEqual(commands, {"mission": 1, "mines": 1})
        actors = {row["key"]: row["count"] for row in aggregates["by_actor_kind"]}
        self.assertEqual(actors, {"ship": 1, "planet": 1})
        confidence = {
            row["key"]: row["count"] for row in aggregates["by_confidence"]
        }
        self.assertEqual(confidence, {"0.50": 1, "0.80": 1})


class WaypointTests(unittest.TestCase):
    def test_waypoint_without_speed_fires(self):
        records = [
            rec(name="waypoint", inputs={"waypoint": [10, 20], "warp": 3})
        ]
        report = run(records)
        item = finding(report, "waypoint_without_speed")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)
        self.assertEqual(item.severity, "high")

    def test_waypoint_with_speed_does_not_fire(self):
        records = [
            rec(name="waypoint", inputs={"waypoint": [10, 20], "warp": 3}),
            rec(name="speed", value=3, inputs={"waypoint": [10, 20], "warp": 3}),
        ]
        self.assertIsNone(
            finding(run(records), "waypoint_without_speed")
        )

    def test_speed_zero_with_waypoint_fires(self):
        records = [
            rec(name="waypoint", inputs={"waypoint": [10, 20], "warp": 0}),
            rec(name="speed", value=0, inputs={"waypoint": [10, 20], "warp": 0}),
        ]
        item = finding(run(records), "speed_zero_with_waypoint")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)

    def test_speed_nonzero_with_waypoint_does_not_fire(self):
        records = [
            rec(name="waypoint", inputs={"waypoint": [10, 20], "warp": 4}),
            rec(name="speed", value=4, inputs={"waypoint": [10, 20], "warp": 4}),
        ]
        self.assertIsNone(
            finding(run(records), "speed_zero_with_waypoint")
        )

    def test_waypoint_null_is_not_a_waypoint(self):
        records = [
            rec(name="speed", value=0, inputs={"waypoint": None, "warp": 0})
        ]
        report = run(records)
        self.assertIsNone(finding(report, "waypoint_without_speed"))
        self.assertIsNone(finding(report, "speed_zero_with_waypoint"))


class FuelTests(unittest.TestCase):
    def test_fuel_mission_without_fuel_fires(self):
        records = [
            rec(name="mission", code=4, value=4, inputs={"fuel": 0}),
            rec(ident=2, name="mission", code=4, value=8, inputs={"fuel": 0}),
        ]
        item = finding(run(records), "fuel_mission_without_fuel")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 2)

    def test_fuel_mission_with_fuel_does_not_fire(self):
        records = [rec(name="mission", code=4, value=4, inputs={"fuel": 50})]
        self.assertIsNone(
            finding(run(records), "fuel_mission_without_fuel")
        )

    def test_non_fuel_mission_is_ignored(self):
        records = [rec(name="mission", code=4, value=1, inputs={"fuel": 0})]
        self.assertIsNone(
            finding(run(records), "fuel_mission_without_fuel")
        )

    def test_mission9_without_fuel_fires(self):
        records = [rec(name="mission", code=4, value=9, inputs={"fuel": 0})]
        item = finding(run(records), "mission9_without_fuel")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)

    def test_mission9_with_fuel_does_not_fire(self):
        records = [rec(name="mission", code=4, value=9, inputs={"fuel": 20})]
        self.assertIsNone(finding(run(records), "mission9_without_fuel"))

    def test_missing_fuel_is_reported_as_info_not_as_zero(self):
        records = [rec(name="mission", code=4, value=9, inputs={})]
        report = run(records)
        self.assertIsNone(finding(report, "fuel_mission_without_fuel"))
        self.assertIsNone(finding(report, "mission9_without_fuel"))
        item = finding(report, "fuel_not_logged")
        self.assertIsNotNone(item)
        self.assertEqual(item.severity, "info")
        self.assertEqual(item.count, 1)


class FleetTests(unittest.TestCase):
    def test_crowded_waypoint_fires_at_threshold(self):
        records = [
            rec(ident=ident, name="waypoint",
                inputs={"waypoint": [5, 5], "warp": 2})
            for ident in range(1, 6)
        ]
        item = finding(run(records), "crowded_waypoint")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)
        self.assertEqual(item.details["largest"], 5)

    def test_crowded_waypoint_below_threshold_does_not_fire(self):
        records = [
            rec(ident=ident, name="waypoint",
                inputs={"waypoint": [5, 5], "warp": 2})
            for ident in range(1, 5)
        ]
        self.assertIsNone(finding(run(records), "crowded_waypoint"))

    def test_same_ship_counted_once(self):
        records = [
            rec(ident=1, name="waypoint", inputs={"waypoint": [5, 5]}),
            rec(ident=1, name="mission", code=4, value=1,
                inputs={"waypoint": [5, 5]}),
        ] + [
            rec(ident=ident, name="waypoint", inputs={"waypoint": [5, 5]})
            for ident in range(2, 5)
        ]
        self.assertIsNone(finding(run(records), "crowded_waypoint"))

    def test_single_vector_fires(self):
        records = [
            rec(ident=ident, name="waypoint",
                inputs={"waypoint": [ident, 1], "warp": 3, "mission": 1})
            for ident in range(1, 6)
        ]
        item = finding(run(records), "single_vector_fleet")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)

    def test_mixed_vector_does_not_fire(self):
        records = [
            rec(ident=ident, name="waypoint",
                inputs={"waypoint": [ident, 1], "warp": 3,
                        "mission": 1 if ident % 2 else 4})
            for ident in range(1, 6)
        ]
        self.assertIsNone(finding(run(records), "single_vector_fleet"))


class RuleSourceTests(unittest.TestCase):
    def test_heuristic_only_fires(self):
        records = [
            rec(rule_ref=["heuristic:campaign", "heuristic:combat"]),
            rec(ident=2, rule_ref=["heuristic:hold"]),
        ]
        item = finding(run(records), "heuristic_only")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 2)

    def test_external_source_does_not_fire(self):
        records = [
            rec(rule_ref=["heuristic:campaign", "expert:E1"]),
            rec(ident=2, rule_ref=["mech:fuel"]),
        ]
        self.assertIsNone(finding(run(records), "heuristic_only"))


class RecordKindTests(unittest.TestCase):
    def test_record_kind_defaults_to_decision(self):
        self.assertEqual(ad.record_kind(rec()), "decision")
        self.assertEqual(
            ad.record_kind(rec(record_kind="bookkeeping")), "bookkeeping"
        )
        self.assertEqual(
            ad.record_kind(rec(record_kind="turn-summary")), "turn-summary"
        )
        # Unknown or malformed values are read as ordinary decisions.
        self.assertEqual(ad.record_kind(rec(record_kind="noise")), "decision")

    def test_turn_summary_is_not_parsed_by_detectors(self):
        # This record would fire heuristic_only if it were a decision.
        record = rec(
            record_kind="turn-summary",
            rule_ref=["heuristic:campaign"],
            confidence=0.5,
        )
        report = run([record])
        self.assertEqual(report.findings, [])
        kinds = {
            row["key"]: row["count"]
            for row in report.aggregates["by_kind"]
        }
        self.assertEqual(kinds, {"turn-summary": 1})

    def test_bookkeeping_is_not_counted_as_heuristic_only(self):
        records = [
            rec(record_kind="bookkeeping", rule_ref=["heuristic:friendly-code"]),
            rec(
                ident=2,
                record_kind="bookkeeping",
                rule_ref=["heuristic:hold-production"],
            ),
            rec(ident=3, record_kind="decision", rule_ref=["heuristic:campaign"]),
        ]
        item = finding(run(records), "heuristic_only")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)

    def test_only_bookkeeping_does_not_fire_heuristic_only(self):
        records = [
            rec(record_kind="bookkeeping", rule_ref=["heuristic:hold"]),
        ]
        self.assertIsNone(finding(run(records), "heuristic_only"))

    def test_aggregate_counts_record_kinds(self):
        aggregates = ad.aggregate(
            [rec(), rec(record_kind="bookkeeping"),
             rec(record_kind="bookkeeping")]
        )
        kinds = {row["key"]: row["count"] for row in aggregates["by_kind"]}
        self.assertEqual(kinds, {"decision": 1, "bookkeeping": 2})


class RepeatTests(unittest.TestCase):
    def test_low_confidence_repeat_fires(self):
        records = [rec(turn=turn, confidence=0.5) for turn in (1, 2, 3)]
        item = finding(run(records), "low_confidence_repeat")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)
        self.assertEqual(item.details["most_turns"], 3)

    def test_two_turns_do_not_fire(self):
        records = [rec(turn=turn, confidence=0.5) for turn in (1, 2)]
        self.assertIsNone(finding(run(records), "low_confidence_repeat"))

    def test_high_confidence_does_not_fire(self):
        records = [rec(turn=turn, confidence=0.9) for turn in (1, 2, 3)]
        self.assertIsNone(finding(run(records), "low_confidence_repeat"))

    def test_two_different_ships_do_not_merge_into_one_repeat(self):
        # FIX-102: same command/rule/value from different actors must not
        # be reported as one actor repeating it for many turns.
        records = [
            rec(turn=1, ident=5, confidence=0.5),
            rec(turn=2, ident=5, confidence=0.5),
            rec(turn=3, ident=6, confidence=0.5),
            rec(turn=4, ident=6, confidence=0.5),
        ]
        report = run(records)
        self.assertIsNone(finding(report, "low_confidence_repeat"))
        # The class-wide habit is reported separately, with both actors.
        item = finding(report, "low_confidence_class_repeat")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)
        self.assertEqual(item.details["most_actors"], 2)
        self.assertEqual(
            sorted(item.examples[0]["actors"]), ["ship#5", "ship#6"]
        )

    def test_one_ship_many_turns_is_actor_repeat_not_class(self):
        # FIX-102: one actor over many turns fires the per-actor detector
        # (with its id) and must not fire the class detector.
        records = [rec(turn=turn, ident=5, confidence=0.5) for turn in (1, 2, 3)]
        report = run(records)
        item = finding(report, "low_confidence_repeat")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)
        self.assertEqual(item.examples[0]["actor_id"], 5)
        self.assertIsNone(finding(report, "low_confidence_class_repeat"))

    def test_different_command_breaks_the_repeat(self):
        records = [
            rec(turn=1, name="speed"),
            rec(turn=2, name="mission"),
            rec(turn=3, name="speed"),
        ]
        self.assertIsNone(finding(run(records), "low_confidence_repeat"))


class AlternativesTests(unittest.TestCase):
    def test_changed_target_without_alternatives_fires(self):
        records = [
            rec(kind="planet", name="factories", code=23, value=5,
                rule_ref=["expert:E0", "heuristic:factory-first"],
                inputs={"target": 5, "current": 4})
        ]
        item = finding(run(records), "missing_alternatives")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)

    def test_recorded_alternatives_do_not_fire(self):
        records = [
            rec(kind="planet", name="factories", code=23, value=5,
                inputs={"target": 5, "current": 4},
                alternatives=[{"option": "hold", "why_not": "growth wins"}])
        ]
        self.assertIsNone(finding(run(records), "missing_alternatives"))

    def test_old_log_without_alternatives_key_is_read(self):
        # FIX-103: pre-alternatives logs (no "alternatives"/"decision_id"
        # keys at all) must still load and analyze.
        record = rec(
            kind="planet", name="colonist_tax", code=32, value=5,
            rule_ref=["mech:chappy", "heuristic:tax-policy"],
            inputs={"target": 5, "current": 3},
        )
        del record["alternatives"]
        report = run([record])
        item = finding(report, "missing_alternatives")
        self.assertIsNotNone(item)
        self.assertEqual(item.count, 1)

    def test_no_choice_evidence_does_not_fire(self):
        records = [
            rec(kind="planet", name="mines", code=22, value=10,
                rule_ref=["heuristic:hold-production"],
                inputs={"target": 10, "current": 10})
        ]
        self.assertIsNone(finding(run(records), "missing_alternatives"))

    def test_ranking_heuristic_is_choice_evidence(self):
        records = [
            rec(name="primary_enemy", code=5, value=3,
                rule_ref=["heuristic:target-ranking"])
        ]
        self.assertIsNotNone(finding(run(records), "missing_alternatives"))


class ReportTests(unittest.TestCase):
    def test_findings_are_ranked_by_severity_then_count(self):
        records = [
            rec(name="mission", code=4, value=9, inputs={"fuel": 0}),
            rec(ident=2, name="mission", code=4, value=4, inputs={"fuel": 0}),
            rec(ident=3, rule_ref=["heuristic:hold"]),
        ]
        report = run(records)
        severities = [item.severity for item in report.findings]
        self.assertEqual(severities[0], "high")
        self.assertEqual(severities, sorted(
            severities, key=lambda value: -ad.SEVERITY_SCORES[value]
        ))

    def test_json_and_markdown_rendering(self):
        records = [
            rec(name="waypoint", inputs={"waypoint": [1, 2], "warp": 0}),
            rec(name="speed", value=0, inputs={"waypoint": [1, 2], "warp": 0}),
        ]
        report = run(records, turn=7)
        payload = report.to_dict()
        self.assertEqual(payload["sources"]["records"], 2)
        self.assertEqual(payload["sources"]["turn"], 7)
        self.assertTrue(payload["findings"])
        markdown = report.to_markdown()
        self.assertIn("# Decision log analysis", markdown)
        self.assertIn("## Findings (ranked)", markdown)
        self.assertIn("speed_zero_with_waypoint", markdown)


if __name__ == "__main__":
    unittest.main()
