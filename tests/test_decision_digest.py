"""Tests for the deterministic decision-log digest (``decision_digest``).

Hermetic: synthetic JSONL records in a temporary directory, no bot run.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bots.tools import decision_digest as digest


def record(
    turn: int,
    race: int,
    *,
    actor: str = "ship",
    actor_id: int = 1,
    command: str = "mission",
    value=9,
    reason: str = "Hisss at planet 45",
    refs=("expert:E3",),
    confidence: float = 0.9,
) -> dict:
    return {
        "turn": turn,
        "race": race,
        "actor": {"kind": actor, "id": actor_id},
        "command": {"name": command, "value": value},
        "summary": f"ship {actor_id}",
        "reason": reason,
        "rule_ref": list(refs),
        "alternatives": [],
        "confidence": confidence,
    }


class SignatureTests(unittest.TestCase):
    def test_numbers_are_collapsed(self):
        self.assertEqual(
            digest.normalize_text("planet 45: mines 300 -> 301"),
            "planet N: mines N -> N",
        )

    def test_id_values_collapse_but_missions_stay_distinct(self):
        waypoint_a = record(1, 1, command="waypoint", value=100)
        waypoint_b = record(1, 1, command="waypoint", value=200)
        self.assertEqual(digest.signature(waypoint_a), digest.signature(waypoint_b))
        mission_a = record(1, 1, command="mission", value=4)
        mission_b = record(1, 1, command="mission", value=9)
        self.assertNotEqual(digest.signature(mission_a), digest.signature(mission_b))

    def test_production_levels_collapse(self):
        mine_a = record(1, 1, command="mines", value=300, reason="grow mining: mines 299 -> 300")
        mine_b = record(2, 1, command="mines", value=301, reason="grow mining: mines 300 -> 301")
        self.assertEqual(digest.signature(mine_a), digest.signature(mine_b))

    def test_reason_template_groups_same_mechanism(self):
        first = record(1, 1, actor_id=5, reason="ship 5 has no fuel")
        second = record(2, 2, actor_id=87, reason="ship 87 has no fuel")
        self.assertEqual(digest.signature(first), digest.signature(second))

    def test_task_only_difference_does_not_split_a_group(self):
        without = record(1, 1)
        first = record(1, 1)
        first["task"] = {
            "task_id": "T1-1-1",
            "owner": "combat",
            "status": "active",
            "event": "assigned",
        }
        second = record(1, 1)
        second["task"] = {
            "task_id": "T1-1-2",
            "owner": "tanker",
            "status": "blocked",
            "event": "preempted",
            "fuel_budget": {"out": 10, "required": 12},
        }
        self.assertEqual(digest.signature(without), digest.signature(first))
        self.assertEqual(digest.signature(first), digest.signature(second))
        groups = digest.group_records([first, second, without])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].count, 3)


class GroupTests(unittest.TestCase):
    def test_groups_count_turns_and_races(self):
        records = [
            record(1, 1),
            record(2, 1),
            record(3, 2),
            record(1, 2, command="speed", value=0, reason="hold"),
        ]
        groups = digest.group_records(records)
        self.assertEqual(len(groups), 2)
        mission = next(group for group in groups if group.command == "mission")
        self.assertEqual(mission.count, 3)
        self.assertEqual((mission.first_turn, mission.last_turn), (1, 3))
        self.assertEqual(mission.races, {1, 2})

    def test_risk_ranks_heuristic_low_confidence_first(self):
        records = [
            record(1, 1, command="mines", value=300, reason="hold", refs=("heuristic:hold",)),
            record(1, 1, command="mission", value=9, refs=("heuristic:guess",), confidence=0.3),
        ]
        groups = digest.group_records(records)
        ranked = sorted(groups, key=lambda group: -digest.risk_score(group))
        self.assertEqual(ranked[0].command, "mission")

    def test_turn_summary_is_context_not_risk(self):
        summary = record(
            1, 1, command="turn-summary", value=None,
            reason="turn summary: 3 factories", refs=("mech:turn-summary",),
            confidence=1.0,
        )
        summary["kind"] = "turn-summary"
        groups = digest.group_records([summary, record(1, 1)])
        by_command = {group.command: group for group in groups}
        self.assertLess(
            digest.risk_score(by_command["turn-summary"]),
            digest.risk_score(by_command["mission"]),
        )

    def test_render_digest_keeps_the_limit(self):
        groups = digest.group_records([record(turn, 1) for turn in range(1, 21)])
        text = digest.render_digest("m1", groups, total=20, limit=1)
        self.assertIn("Kept: **1**", text)
        self.assertIn("×20", text)


class CoverageTests(unittest.TestCase):
    def test_splits_strong_heuristic_and_no_refs(self):
        records = [
            record(1, 1, refs=("expert:E3", "heuristic:x"), confidence=0.9),
            record(2, 1, refs=("mech:m1",), confidence=0.7),
            record(3, 1, refs=("heuristic:y",), confidence=0.4),
            record(4, 2, refs=(), confidence=0.6),
            record(5, 2, refs=("race:r1", "bot:b1"), confidence=0.2),
        ]
        coverage = digest.coverage_stats(digest.group_records(records))
        self.assertEqual(coverage["decisions"], 5)
        self.assertEqual(coverage["strong"], 3)
        self.assertEqual(coverage["heuristic_only"], 1)
        self.assertEqual(coverage["no_refs"], 1)
        self.assertEqual(coverage["other"], 0)
        self.assertEqual(coverage["by_prefix"]["heuristic"], 2)
        self.assertEqual(coverage["by_prefix"]["expert"], 1)

    def test_confidence_buckets_are_weighted(self):
        records = [
            record(1, 1, confidence=0.2),
            record(2, 1, confidence=0.5),
            record(3, 1, confidence=0.8),
            record(4, 1, confidence=1.0),
        ]
        coverage = digest.coverage_stats(digest.group_records(records))
        self.assertEqual(coverage["confidence"]["<0.5"], 1)
        self.assertEqual(coverage["confidence"]["0.5-0.7"], 1)
        self.assertEqual(coverage["confidence"]["0.7-0.9"], 1)
        self.assertEqual(coverage["confidence"][">=0.9"], 1)

    def test_turn_summary_is_not_a_decision(self):
        summary = record(
            1, 1, command="turn-summary", value=None,
            reason="turn summary", refs=("mech:turn-summary",), confidence=1.0,
        )
        summary["kind"] = "turn-summary"
        coverage = digest.coverage_stats(
            digest.group_records([summary, record(1, 1)])
        )
        self.assertEqual(coverage["decisions"], 1)
        self.assertEqual(coverage["strong"], 1)

    def test_render_digest_shows_coverage(self):
        groups = digest.group_records(
            [
                record(1, 1, refs=("expert:E3",), confidence=0.9),
                record(2, 1, refs=("heuristic:x",), confidence=0.4),
            ]
        )
        text = digest.render_digest("m1", groups, total=2, limit=10)
        self.assertIn("Rule coverage", text)
        self.assertIn("heuristic only", text)
        self.assertIn("Rule refs:", text)
        self.assertIn("Confidence:", text)
        self.assertIn("0.5-0.7", text)


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _tree(self) -> Path:
        root = self.tmp / "decisions"
        for race in (2, 5):
            for turn in (1, 2):
                nested = root / f"turn{turn:03d}" / "in" / f"turn{turn:03d}"
                nested.mkdir(parents=True, exist_ok=True)
                rows = [record(turn, race), record(turn, race, command="speed", value=7)]
                (nested / f"race{race}.jsonl").write_text(
                    "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
                )
        return root

    def test_builds_one_digest_per_race_and_a_merged_one(self):
        written = digest.build_digests(
            self._tree(),
            out_dir=self.tmp / "out",
            match_id="match-1",
            log=lambda message: None,
        )
        names = [path.name for path in written]
        self.assertEqual(names, ["race2.digest.md", "race5.digest.md", "PATTERNS.digest.md"])
        text = (self.tmp / "out" / "race2.digest.md").read_text(encoding="utf-8")
        self.assertIn("Decision digest: `match-1` · race 2", text)
        self.assertIn("Records: **4**", text)

    def test_missing_logs_raise(self):
        with self.assertRaises(FileNotFoundError):
            digest.build_digests(self.tmp / "nothing", log=lambda message: None)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
