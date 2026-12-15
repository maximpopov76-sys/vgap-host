"""Tests for the playbook shadow report (``bots.tools.playbook_shadow_report``).

Everything here is synthetic JSONL: the tool is a pure aggregation over
decision records, so no arena archive is needed and the tests stay fast.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from bots.tools import playbook_shadow_report as report


def shadow_record(
    turn: int,
    race: int,
    *,
    fired=(),
    unresolved=None,
    conflicts=(),
    policy=None,
    targets=None,
    counts=None,
    error=None,
    kind: str = "bookkeeping",
    command: str = "playbook-shadow",
    mode: str = "shadow",
):
    """One decision record shaped like ``playbook_shadow._decision``."""
    inputs = {
        "mode": mode,
        "fired": list(fired),
        "unresolved": dict(unresolved or {}),
        "conflicts": [dict(item) for item in conflicts],
        "policy": dict(policy or {}),
        "targets": {
            name: dict(record) for name, record in (targets or {}).items()
        },
        "counts": dict(counts or {"fired": len(fired)}),
        "error": error,
    }
    return {
        "turn": turn,
        "race": race,
        "kind": kind,
        "actor": {"kind": "empire", "id": race},
        "command": {"code": 0, "name": command},
        "summary": "playbook shadow (bookkeeping)",
        "reason": "shadow playbook",
        "rule_ref": [f"bot:playbook:{rule}" for rule in fired],
        "inputs": inputs,
        "confidence": 0.5,
    }


def decision_record(turn: int, race: int):
    return {
        "turn": turn,
        "race": race,
        "kind": "decision",
        "actor": {"kind": "ship", "id": 7},
        "command": {"code": 4, "name": "mission"},
        "summary": "mission 11",
        "reason": "because",
        "inputs": {},
    }


def turn_summary(turn: int, race: int):
    return {
        "turn": turn,
        "race": race,
        "kind": "turn-summary",
        "command": {"code": 0, "name": "turn-summary"},
        "inputs": {"ships": 3},
    }


def write_jsonl(path: Path, records, *, trailing_blank: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        for record in records
    )
    if trailing_blank:
        text += "\n"
    path.write_text(text, encoding="utf-8")
    return path


class DiscoveryTests(unittest.TestCase):
    def test_single_file_and_directory_are_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            one = write_jsonl(root / "logs" / "race1.jsonl", [shadow_record(1, 1)])
            files, missing = report.discover_jsonl([one, root / "logs"])
            self.assertEqual(missing, [])
            self.assertEqual(files, [one])

    def test_decisions_tree_wins_over_raw_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = shadow_record(1, 1, fired=["A"])
            write_jsonl(root / "decisions" / "turn001" / "race1.jsonl", [record])
            write_jsonl(
                root / "raw-decisions" / "turn001" / "race1.jsonl", [record]
            )
            files, _missing = report.discover_jsonl([root])
            self.assertEqual(len(files), 1)
            self.assertIn("decisions", files[0].parts)
            self.assertNotIn("raw-decisions", files[0].parts)

    def test_raw_decisions_is_used_when_it_is_all_there_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = write_jsonl(
                root / "raw-decisions" / "turn001" / "race1.jsonl",
                [shadow_record(1, 1)],
            )
            files, _missing = report.discover_jsonl([root])
            self.assertEqual(files, [raw])

    def test_missing_paths_are_returned(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            files, absent = report.discover_jsonl([missing])
            self.assertEqual(files, [])
            self.assertEqual(absent, [missing])


class SelectionTests(unittest.TestCase):
    def report(self, records):
        return report.build_report(records)

    def test_only_bookkeeping_shadow_records_are_read(self):
        result = self.report(
            [
                shadow_record(1, 1, fired=["A"]),
                shadow_record(1, 1, fired=["B"], kind="decision"),
                shadow_record(1, 1, fired=["C"], command="other", mode="off"),
                decision_record(1, 1),
                turn_summary(1, 1),
            ]
        )
        self.assertEqual(result["sources"]["shadow_records"], 1)
        self.assertEqual(result["turns"][0]["fired"]["unique"], ["A"])

    def test_inputs_mode_identifies_older_records(self):
        result = self.report(
            [shadow_record(1, 1, fired=["A"], command="renamed")]
        )
        self.assertEqual(result["sources"]["shadow_records"], 1)

    def test_records_without_inputs_are_ignored(self):
        broken = shadow_record(1, 1, fired=["A"])
        broken["inputs"] = None
        result = self.report([broken])
        self.assertEqual(result["sources"]["shadow_records"], 0)
        self.assertEqual(result["turns"], [])


class AggregationTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            shadow_record(
                1,
                1,
                fired=["PB-A", "PB-B"],
                unresolved={"PB-R1": ["feature_f"], "PB-R2": ["feature_f", "feature_g"]},
                conflicts=[
                    {
                        "kind": "equal_key",
                        "target": "defense.dp_mode",
                        "rules": ["PB-A", "PB-B"],
                        "winner": "PB-B",
                        "resolved_by": "id",
                    }
                ],
                policy={"defense.dp_mode": "max"},
                targets={
                    "defense.dp_mode": {"value": "max", "winner": "PB-B"}
                },
                counts={"fired": 3, "unresolved": 2, "conflicts": 1},
            ),
            shadow_record(
                1,
                2,
                fired=["PB-A"],
                unresolved={"PB-R1": ["feature_f"]},
                targets={"economy.tax_policy": {"value": "growth", "winner": "PB-A"}},
                policy={"economy.tax_policy": "growth"},
            ),
            shadow_record(
                2,
                1,
                fired=["PB-B", "PB-C"],
                counts={"fired": 4},
                error="ValueError: boom",
            ),
        ]

    def test_per_turn_entries_are_sorted_and_merged(self):
        result = report.build_report(self.records)
        keys = [(entry["turn"], entry["race"]) for entry in result["turns"]]
        self.assertEqual(keys, [(1, 1), (1, 2), (2, 1)])
        first = result["turns"][0]
        self.assertEqual(first["fired"]["unique"], ["PB-A", "PB-B"])
        self.assertEqual(first["fired"]["total"], 3)
        self.assertEqual(first["unresolved"], {"PB-R1": ["feature_f"], "PB-R2": ["feature_f", "feature_g"]})
        self.assertEqual(len(first["conflicts"]), 1)
        self.assertEqual(
            first["targets"]["defense.dp_mode"],
            {"value": "max", "winner": "PB-B"},
        )

    def test_totals_rank_rules_and_features(self):
        totals = report.build_report(self.records)["totals"]
        self.assertEqual(totals["turns"], 3)
        self.assertEqual(totals["fired"], {"unique": 3, "total": 8})
        self.assertEqual(
            totals["rules"],
            [
                {"rule": "PB-A", "turns": 2},
                {"rule": "PB-B", "turns": 2},
                {"rule": "PB-C", "turns": 1},
            ],
        )
        features = {
            item["feature"]: (item["turns"], item["rules"])
            for item in totals["unresolved_features"]
        }
        # feature_f appears in two rules of one turn but counts one turn.
        self.assertEqual(features["feature_f"], (2, ["PB-R1", "PB-R2"]))
        self.assertEqual(features["feature_g"], (1, ["PB-R2"]))

    def test_totals_keep_conflicts_policy_and_errors(self):
        totals = report.build_report(self.records)["totals"]
        self.assertEqual(totals["conflicts"][0]["turns"], 1)
        self.assertEqual(totals["conflicts"][0]["winner"], "PB-B")
        pairs = {
            (item["target"], item["value"], item["winner"]): item["turns"]
            for item in totals["policy"]
        }
        self.assertEqual(pairs[("defense.dp_mode", "max", "PB-B")], 1)
        self.assertEqual(pairs[("economy.tax_policy", "growth", "PB-A")], 1)
        self.assertEqual(
            totals["errors"],
            [{"turn": 2, "race": 1, "error": "ValueError: boom"}],
        )

    def test_multiple_records_of_one_turn_merge(self):
        result = report.build_report(
            [
                shadow_record(1, 1, fired=["A"], counts={"fired": 2}),
                shadow_record(1, 1, fired=["B"], counts={"fired": 1}),
            ]
        )
        entry = result["turns"][0]
        self.assertEqual(entry["records"], 2)
        self.assertEqual(entry["fired"], {"unique": ["A", "B"], "total": 3})

    def test_top_limits_ranked_lists(self):
        totals = report.build_report(self.records, top=1)["totals"]
        self.assertEqual(len(totals["rules"]), 1)
        self.assertEqual(len(totals["unresolved_features"]), 1)


class EmptyAndOldLogsTests(unittest.TestCase):
    def test_empty_input_is_an_empty_summary(self):
        result = report.build_report([])
        self.assertEqual(result["turns"], [])
        self.assertEqual(result["sources"]["shadow_records"], 0)
        self.assertEqual(result["totals"]["fired"], {"unique": 0, "total": 0})
        self.assertIn("No playbook-shadow records", report.render_markdown(result))

    def test_old_logs_without_shadow_are_not_an_error(self):
        result = report.build_report(
            [decision_record(1, 1), turn_summary(1, 1)]
        )
        self.assertEqual(result["turns"], [])
        self.assertEqual(result["sources"]["records"], 2)
        self.assertEqual(result["sources"]["shadow_records"], 0)

    def test_malformed_lines_are_reported_and_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "race1.jsonl"
            path.write_text(
                json.dumps(shadow_record(1, 1, fired=["A"])) + "\n"
                + "{not json\n"
                + "[1, 2]\n",
                encoding="utf-8",
            )
            files, _missing = report.discover_jsonl([path])
            records, errors = report.load_records(files)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0]["line"], 2)


class MarkdownTests(unittest.TestCase):
    def test_markdown_has_the_main_sections(self):
        records = [
            shadow_record(
                1,
                1,
                fired=["PB-A"],
                unresolved={"PB-R1": ["feature_f"]},
                targets={"t": {"value": 1, "winner": "PB-A"}},
                policy={"t": 1},
            ),
            shadow_record(2, 1, fired=["PB-B"], error="boom"),
        ]
        text = report.render_markdown(report.build_report(records, top=5))
        for needle in (
            "# Playbook shadow report",
            "## Rules",
            "## Unresolved features",
            "## Policy winners",
            "## Errors",
            "## Per turn",
            "| 1 | 1 |",
        ):
            self.assertIn(needle, text)
        self.assertIn("`feature_f`", text)

    def test_markdown_is_deterministic(self):
        records = [shadow_record(2, 2), shadow_record(1, 1)]
        first = report.render_markdown(report.build_report(records))
        second = report.render_markdown(report.build_report(list(reversed(records))))
        self.assertEqual(first, second)


class DeterminismTests(unittest.TestCase):
    def test_same_records_give_the_same_json(self):
        records = [
            shadow_record(2, 1, fired=["B", "A"], unresolved={"R": ["f"]}),
            shadow_record(1, 3, fired=["C"]),
            decision_record(1, 1),
        ]

        def dump(items):
            result = report.build_report(items)
            return json.dumps(result, sort_keys=True)

        self.assertEqual(dump(records), dump(list(reversed(records))))

    def test_json_round_trip(self):
        result = report.build_report([shadow_record(1, 1, fired=["A"])])
        again = json.loads(json.dumps(result))
        self.assertEqual(again, result)


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.logs = self.root / "logs"
        write_jsonl(
            self.logs / "turn001" / "race1.jsonl",
            [shadow_record(1, 1, fired=["PB-A", "PB-B"])],
        )
        write_jsonl(
            self.logs / "turn002" / "race1.jsonl",
            [shadow_record(2, 1, fired=["PB-A"])],
        )

    def test_json_and_markdown_are_written(self):
        json_path = self.root / "out" / "report.json"
        md_path = self.root / "out" / "report.md"
        code = report.main(
            [str(self.logs), "--json", str(json_path), "--md", str(md_path)]
        )
        self.assertEqual(code, 0)
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["sources"]["shadow_records"], 2)
        self.assertEqual(payload["totals"]["rules"][0], {"rule": "PB-A", "turns": 2})
        self.assertIn("# Playbook shadow report", md_path.read_text(encoding="utf-8"))

    def test_default_output_is_markdown_on_stdout(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = report.main([str(self.logs)])
        self.assertEqual(code, 0)
        self.assertIn("Playbook shadow report", stdout.getvalue())

    def test_logs_without_shadow_exit_zero(self):
        old = self.root / "old"
        write_jsonl(old / "turn001" / "race1.jsonl", [decision_record(1, 1)])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = report.main([str(old)])
        self.assertEqual(code, 0)
        self.assertIn("No playbook-shadow records", stdout.getvalue())

    def test_missing_path_is_an_error(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = report.main([str(self.root / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("not found", stderr.getvalue())

    def test_directory_without_jsonl_is_an_error(self):
        empty = self.root / "empty"
        empty.mkdir()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = report.main([str(empty)])
        self.assertEqual(code, 2)
        self.assertIn("no decision logs", stderr.getvalue())

    def test_bad_top_is_an_error(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = report.main([str(self.logs), "--top", "0"])
        self.assertEqual(code, 2)
        self.assertIn("--top", stderr.getvalue())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
