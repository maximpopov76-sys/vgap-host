"""Tests for the deterministic bot replay (``bots.tools.bot_replay``).

The fast tests build replay records by hand and never touch the arena
archives.  The one integration test replays a single turn of the checked-in
s6004 archive (skipped when the archive is absent) and compares two runs;
a full 50-turn replay is deliberately not part of the suite.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from bots.tools import bot_replay as replay

ROOT = Path(__file__).resolve().parents[1]
MATCH = ROOT / "arena/matches/s6004-t50-self-r1-11-std"
HAVE_ARCHIVE = (MATCH / "turns.tar.gz").is_file()
GOLDEN = ROOT / "arena/golden/s6004-r9-t43-50"
# The golden check replays the state books from turn 1 (50 bot processes,
# ~12 s): opt in instead of slowing every test run down.
SLOW_REPLAYS = os.environ.get("VGAP_REPLAY_SLOW") == "1"


def decision(
    actor_id: int,
    summary: str,
    *,
    code: int = 4,
    name: str = "mission",
    task: dict | None = None,
):
    record = {
        "turn": 43,
        "race": 9,
        "actor": {"kind": "ship", "id": actor_id},
        "command": {"code": code, "name": name},
        "summary": summary,
        "reason": "because",
    }
    if task is not None:
        record["task"] = task
    return record


def command(target: int, code: int, payload: str, *, name: str = "mission"):
    return {
        "target": target,
        "code": code,
        "name": name,
        "payload": payload,
        "params": [],
        "long_param": None,
        "index": 0,
    }


def make_replay(*, decisions=(), commands=(), turn: int = 43, race: int = 9):
    return replay.ReplayData(
        meta={
            "match": "demo",
            "races": [race],
            "turns": {"from": turn, "to": turn, "warmup_from": turn},
            "bot": {"hash": "0"},
            "inputs": {},
        },
        records={
            turn: {
                race: {
                    "decisions": list(decisions),
                    "commands": list(commands),
                }
            }
        },
    )


class NormalizationTests(unittest.TestCase):
    def test_decision_drops_volatile_fields(self):
        record = {
            "turn": 43,
            "race": 9,
            "timestamp": "2026-12-14T21:39:56",
            "decision_id": "t43-r9-ship1-1",
            "actor": {"kind": "ship", "id": 1},
            "command": {"code": 4, "name": "mission"},
            "summary": "mission 11",
        }
        normalized = replay.normalize_decision(record)
        self.assertNotIn("timestamp", normalized)
        self.assertNotIn("decision_id", normalized)
        self.assertEqual(normalized["summary"], "mission 11")

    def test_commands_are_grouped_per_target(self):
        class FakeCommand:
            def __init__(self, code, target, payload):
                self.code = code
                self.target_id = target
                self.payload = payload
                self.params = []
                self.long_param = None

        class FakeTrn:
            commands = [
                FakeCommand(4, 20, b"\x01"),
                FakeCommand(2, 10, b"\x05"),
                FakeCommand(4, 10, b"\x07"),
            ]

        normalized = replay.normalize_commands(FakeTrn())
        self.assertEqual([item["target"] for item in normalized], [10, 10, 20])
        self.assertEqual([item["index"] for item in normalized], [0, 1, 0])
        self.assertEqual(normalized[1]["payload"], "07")

    def test_parse_races(self):
        self.assertIsNone(replay.parse_races("all"))
        self.assertIsNone(replay.parse_races(None))
        self.assertEqual(replay.parse_races(9), [9])
        self.assertEqual(replay.parse_races("4,7,9"), [4, 7, 9])
        with self.assertRaises(replay.ReplayError):
            replay.parse_races("12")


class DiffTests(unittest.TestCase):
    def test_identical_replays_have_no_diff(self):
        left = make_replay(
            decisions=[decision(1, "a")],
            commands=[command(10, 4, "01")],
        )
        right = make_replay(
            decisions=[decision(1, "a")],
            commands=[command(10, 4, "01")],
        )
        report = replay.diff_results(left, right)
        self.assertTrue(report["identical"])
        self.assertEqual(report["turns"], {})

    def test_added_removed_and_changed_decisions(self):
        left = make_replay(
            decisions=[decision(1, "old"), decision(2, "same")]
        )
        right = make_replay(
            decisions=[decision(2, "same"), decision(3, "new")]
        )
        diff = replay.diff_results(left, right)["turns"]["43"]["9"]["decisions"]
        self.assertEqual(len(diff["removed"]), 1)
        self.assertEqual(diff["removed"][0]["summary"], "old")
        self.assertEqual(len(diff["added"]), 1)
        self.assertEqual(diff["added"][0]["summary"], "new")
        self.assertEqual(diff["changed"], [])

    def test_changed_decision_reports_the_field(self):
        left = make_replay(decisions=[decision(1, "before")])
        right = make_replay(decisions=[decision(1, "after")])
        diff = replay.diff_results(left, right)["turns"]["43"]["9"]["decisions"]
        self.assertEqual(len(diff["changed"]), 1)
        self.assertIn("summary", diff["changed"][0]["fields"])

    def test_reordering_independent_ships_is_not_a_difference(self):
        left = make_replay(
            commands=[command(10, 4, "01"), command(20, 2, "05")]
        )
        right = make_replay(
            commands=[command(20, 2, "05"), command(10, 4, "01")]
        )
        report = replay.diff_results(left, right)
        self.assertTrue(report["identical"], report)

    def test_changing_a_command_of_one_ship_is_a_difference(self):
        left = make_replay(commands=[command(10, 4, "01")])
        right = make_replay(commands=[command(10, 4, "05")])
        diff = replay.diff_results(left, right)["turns"]["43"]["9"]["commands"]
        self.assertEqual(len(diff["changed"]), 1)
        self.assertEqual(diff["changed"][0]["a"]["payload"], "01")
        self.assertEqual(diff["changed"][0]["b"]["payload"], "05")

    def test_format_diff_renders_the_changes(self):
        left = make_replay(commands=[command(10, 4, "01")])
        right = make_replay(commands=[command(10, 4, "05")])
        text = replay.format_diff(replay.diff_results(left, right))
        self.assertIn("turn 43 race 9", text)
        self.assertIn("target 10", text)


class TaskFieldTests(unittest.TestCase):
    """``Decision.task`` is kept in the records and diffed as its own field."""

    def test_normalize_decision_keeps_task(self):
        record = decision(
            1, "a", task={"task_id": "T9-1-0001", "owner": "combat"}
        )
        normalized = replay.normalize_decision(record)
        self.assertEqual(normalized["task"]["task_id"], "T9-1-0001")
        self.assertEqual(normalized["task"]["owner"], "combat")

    def test_task_only_change_is_reported_as_the_task_field(self):
        left = make_replay(decisions=[decision(1, "same")])
        right = make_replay(
            decisions=[decision(1, "same", task={"task_id": "T9-1-0001"})]
        )
        report = replay.diff_results(left, right)
        self.assertFalse(report["identical"])
        self.assertTrue(replay.task_only_diff(report))
        changed = report["turns"]["43"]["9"]["decisions"]["changed"]
        self.assertEqual([entry["fields"] for entry in changed], [["task"]])
        self.assertEqual(
            report["turns"]["43"]["9"]["commands"],
            {"added": [], "removed": [], "changed": []},
        )

    def test_rewritten_task_payload_is_still_task_only(self):
        left = make_replay(
            decisions=[decision(1, "same", task={"task_id": "T9-1-0001"})]
        )
        right = make_replay(
            decisions=[decision(1, "same", task={"task_id": "T9-1-0002"})]
        )
        self.assertTrue(replay.task_only_diff(replay.diff_results(left, right)))

    def test_other_decision_field_is_not_task_only(self):
        left = make_replay(
            decisions=[decision(1, "before", task={"task_id": "T9-1-0001"})]
        )
        right = make_replay(
            decisions=[decision(1, "after", task={"task_id": "T9-1-0001"})]
        )
        self.assertFalse(replay.task_only_diff(replay.diff_results(left, right)))

    def test_command_change_is_not_task_only(self):
        left = make_replay(commands=[command(10, 4, "01")])
        right = make_replay(commands=[command(10, 4, "05")])
        self.assertFalse(replay.task_only_diff(replay.diff_results(left, right)))

    def test_intent_mode_metadata_is_allowed(self):
        left = make_replay(decisions=[decision(1, "same")])
        right = make_replay(
            decisions=[decision(1, "same", task={"task_id": "T9-1-0001"})]
        )
        right.meta["intent_mode"] = "shadow"
        self.assertTrue(replay.task_only_diff(replay.diff_results(left, right)))

    def test_other_metadata_is_not_task_only(self):
        left = make_replay()
        right = make_replay()
        right.meta["bot"] = {"hash": "different"}
        self.assertFalse(replay.task_only_diff(replay.diff_results(left, right)))


class IntentModeTests(unittest.TestCase):
    def test_default_is_off(self):
        self.assertEqual(replay.resolve_intent_mode(None, environ={}), "off")

    def test_environment_is_used(self):
        self.assertEqual(
            replay.resolve_intent_mode(
                None, environ={"VGAP_INTENT_MODE": "shadow"}
            ),
            "shadow",
        )

    def test_explicit_value_wins_over_environment(self):
        self.assertEqual(
            replay.resolve_intent_mode(
                "off", environ={"VGAP_INTENT_MODE": "enforce"}
            ),
            "off",
        )

    def test_value_is_case_and_space_insensitive(self):
        self.assertEqual(
            replay.resolve_intent_mode(" ENFORCE ", environ={}), "enforce"
        )

    def test_unknown_mode_is_an_error(self):
        with self.assertRaises(replay.ReplayError):
            replay.resolve_intent_mode("fast", environ={})
        with self.assertRaises(replay.ReplayError):
            replay.resolve_intent_mode(
                None, environ={"VGAP_INTENT_MODE": "1"}
            )

    def test_manifest_intent_mode_is_optional(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            manifest_path = directory / "manifest.json"
            manifest_path.write_text(
                json.dumps({"format": 1, "name": "x", "match": "m"}),
                encoding="utf-8",
            )
            manifest = replay.load_manifest(directory)
            self.assertEqual(manifest.get("intent_mode", "off"), "off")
            manifest_path.write_text(
                json.dumps(
                    {
                        "format": 1,
                        "name": "x",
                        "match": "m",
                        "intent_mode": "shadow",
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                replay.load_manifest(directory)["intent_mode"], "shadow"
            )

    def test_diff_reports_an_intent_mode_change(self):
        left = make_replay()
        right = make_replay()
        right.meta["intent_mode"] = "shadow"
        report = replay.diff_results(left, right)
        self.assertEqual(report["metadata"]["intent_mode"], ("off", "shadow"))

    def test_diff_reads_a_missing_mode_as_off(self):
        report = replay.diff_results(make_replay(), make_replay())
        self.assertNotIn("intent_mode", report["metadata"])


class GoldenTests(unittest.TestCase):
    def meta(self, *, decisions_sha="a"):
        return {
            "turn_records": [
                {
                    "turn": 43,
                    "race": 9,
                    "decisions": 2,
                    "commands": 3,
                    "decisions_sha256": decisions_sha,
                    "commands_sha256": "b",
                }
            ],
            "counts": {"decisions": 2, "commands": 3},
        }

    def expected(self):
        return {
            "turns": self.meta()["turn_records"],
            "totals": {"decisions": 2, "commands": 3},
        }

    def test_matching_golden_has_no_problems(self):
        self.assertEqual(
            replay.check_golden(self.expected(), self.meta()), []
        )

    def test_changed_hash_is_reported(self):
        problems = replay.check_golden(
            self.expected(), self.meta(decisions_sha="c")
        )
        self.assertEqual(len(problems), 1)
        self.assertIn("decisions_sha256", problems[0])

    def test_missing_turn_is_reported(self):
        empty = {"turn_records": [], "counts": {"decisions": 0, "commands": 0}}
        problems = replay.check_golden(self.expected(), empty)
        self.assertTrue(any("missing from replay" in item for item in problems))

    @unittest.skipUnless(GOLDEN.is_dir(), "demo golden not available")
    def test_demo_golden_is_well_formed(self):
        manifest = replay.load_manifest(GOLDEN)
        self.assertEqual(replay.parse_races(manifest["race"]), [9])
        self.assertEqual(manifest.get("intent_mode", "off"), "off")
        expected = replay.load_expected(GOLDEN, manifest)
        self.assertEqual(
            [entry["turn"] for entry in expected["turns"]],
            list(range(43, 51)),
        )
        self.assertTrue(all(entry["race"] == 9 for entry in expected["turns"]))


class GoldenReplayTests(unittest.TestCase):
    @unittest.skipUnless(
        HAVE_ARCHIVE and GOLDEN.is_dir() and SLOW_REPLAYS,
        "slow golden replay disabled (set VGAP_REPLAY_SLOW=1)",
    )
    def test_golden_off_check_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = replay.main(
                    [
                        "--match",
                        str(MATCH),
                        "--check",
                        str(GOLDEN),
                        "--intent-mode",
                        "off",
                        "--scratch",
                        tmp,
                    ]
                )
            self.assertEqual(code, 0, stdout.getvalue())
            self.assertIn("OK", stdout.getvalue())


class ErrorTests(unittest.TestCase):
    def test_missing_archive_raises_a_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-such-match"
            with self.assertRaises(replay.ReplayError) as caught:
                replay.replay_match(
                    missing,
                    races=[9],
                    from_turn=1,
                    to_turn=1,
                    out=Path(tmp) / "out",
                )
            self.assertIn("not found", str(caught.exception))

    def test_missing_archive_cli_returns_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = replay.main(
                    [
                        "--match",
                        str(Path(tmp) / "no-such-match"),
                        "--race",
                        "9",
                        "--from-turn",
                        "1",
                        "--to-turn",
                        "1",
                        "--out",
                        str(Path(tmp) / "out"),
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("error:", stderr.getvalue())

    def test_output_inside_the_archive_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "archive"
            archive.mkdir()
            with self.assertRaises(replay.ReplayError):
                replay.prepare_out(archive / "replay", archive=archive)
            with self.assertRaises(replay.ReplayError):
                replay.prepare_out(Path(tmp), archive=archive)

    def test_non_replay_directory_needs_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "data"
            target.mkdir()
            (target / "keep.txt").write_text("x")
            with self.assertRaises(replay.ReplayError):
                replay.prepare_out(target)
            replay.prepare_out(target, force=True)
            self.assertTrue(target.is_dir())
            self.assertEqual(list(target.iterdir()), [])


class ReplayArchiveTests(unittest.TestCase):
    @unittest.skipUnless(HAVE_ARCHIVE, "s6004 arena archive not available")
    def test_one_turn_replay_is_deterministic(self):
        quiet = lambda message: None  # noqa: E731 - tiny test logger
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = replay.replay_match(
                MATCH,
                races=[9],
                from_turn=1,
                to_turn=1,
                warmup=False,
                out=root / "a",
                log=quiet,
            )
            second = replay.replay_match(
                MATCH,
                races=[9],
                from_turn=1,
                to_turn=1,
                warmup=False,
                out=root / "b",
                log=quiet,
            )
            self.assertEqual(first.meta, second.meta)
            self.assertEqual(
                (root / "a" / "replay.json").read_text(),
                (root / "b" / "replay.json").read_text(),
            )
            for name in (
                "decisions/turn001/race9.jsonl",
                "commands/turn001/race9.json",
            ):
                self.assertEqual(
                    (root / "a" / name).read_text(),
                    (root / "b" / name).read_text(),
                )

    @unittest.skipUnless(HAVE_ARCHIVE, "s6004 arena archive not available")
    def test_replay_does_not_write_into_the_archive(self):
        before = {
            path.relative_to(MATCH): path.stat().st_mtime_ns
            for path in MATCH.rglob("turns.tar.gz")
        }
        before_intents = sorted(MATCH.rglob(".mp_player-intents*"))
        with tempfile.TemporaryDirectory() as tmp:
            # Shadow writes the intent ledger, so this also proves it stays
            # in the replay state directory instead of the archive.
            replay.replay_match(
                MATCH,
                races=[9],
                from_turn=1,
                to_turn=1,
                warmup=False,
                out=Path(tmp) / "out",
                intent_mode="shadow",
                log=lambda message: None,
            )
        after = {
            path.relative_to(MATCH): path.stat().st_mtime_ns
            for path in MATCH.rglob("turns.tar.gz")
        }
        self.assertEqual(before, after)
        self.assertEqual(before_intents, sorted(MATCH.rglob(".mp_player-intents*")))


class ReplayLedgerTests(unittest.TestCase):
    """The intent ledger book is isolated in ``state/in`` and carried over."""

    def replay(self, out: Path, *, intent_mode: str | None):
        return replay.replay_match(
            MATCH,
            races=[9],
            from_turn=43,
            to_turn=44,
            warmup=False,
            out=out,
            intent_mode=intent_mode,
            log=lambda message: None,
        )

    @staticmethod
    def ledger(out: Path) -> dict:
        path = out / "state/in/.mp_player-intents-9.json"
        return json.loads(path.read_text(encoding="utf-8"))

    @unittest.skipUnless(HAVE_ARCHIVE, "s6004 arena archive not available")
    def test_shadow_keeps_commands_and_carries_the_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            off = self.replay(root / "off", intent_mode="off")
            shadow = self.replay(root / "shadow", intent_mode="shadow")
            # Shadow may only change the decisions (the added task field).
            self.assertEqual(off.meta["intent_mode"], "off")
            self.assertEqual(shadow.meta["intent_mode"], "shadow")
            self.assertEqual(
                [
                    (record["turn"], record["race"], record["commands"])
                    for record in off.meta["turn_records"]
                ],
                [
                    (record["turn"], record["race"], record["commands"])
                    for record in shadow.meta["turn_records"]
                ],
            )
            self.assertEqual(
                [record["commands_sha256"] for record in off.meta["turn_records"]],
                [
                    record["commands_sha256"]
                    for record in shadow.meta["turn_records"]
                ],
            )
            report = replay.diff_results(off, shadow)
            self.assertTrue(replay.task_only_diff(report), replay.format_diff(report))
            # Only the shadow creates the ledger, in the isolated state dir.
            self.assertFalse(
                (root / "off/state/in/.mp_player-intents-9.json").exists()
            )
            ledger = self.ledger(root / "shadow")
            self.assertEqual(ledger["turn"], 44)
            self.assertTrue(ledger["ships"])
            # Turn 44 still knows intents created at 43: the book was read
            # back between the two bot processes instead of being reset.
            self.assertTrue(
                any(
                    intent["created_turn"] < 44
                    for intent in ledger["ships"].values()
                ),
                "no intent survived from turn 43 to 44",
            )
            # A second shadow replay is byte-identical, ledger included.
            again = self.replay(root / "shadow-again", intent_mode="shadow")
            self.assertEqual(shadow.meta, again.meta)
            self.assertEqual(
                (root / "shadow/replay.json").read_text(encoding="utf-8"),
                (root / "shadow-again/replay.json").read_text(encoding="utf-8"),
            )
            self.assertEqual(ledger, self.ledger(root / "shadow-again"))

    @unittest.skipUnless(HAVE_ARCHIVE, "s6004 arena archive not available")
    def test_enforce_replay_completes_and_saves_the_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.replay(root / "enforce", intent_mode="enforce")
            self.assertEqual(result.meta["errors"], [])
            self.assertEqual(result.meta["intent_mode"], "enforce")
            self.assertEqual(len(result.meta["turn_records"]), 2)
            ledger = self.ledger(root / "enforce")
            self.assertEqual(ledger["turn"], 44)
            # replay.json is still well formed with the new meta field and
            # the decisions still validate their task payload.
            meta = json.loads(
                (root / "enforce/replay.json").read_text(encoding="utf-8")
            )
            self.assertEqual(meta["counts"], result.meta["counts"])
            decisions = [
                json.loads(line)
                for path in sorted(root.glob("enforce/decisions/turn*/race9.jsonl"))
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertTrue(any(record.get("task") for record in decisions))


if __name__ == "__main__":
    unittest.main()
