"""Tests for the ``play-many`` CLI subcommand.

The bot itself is replaced by a marker-writing stub, so no RST/DAT file or
PHost is needed: the tests cover the argparse surface, the sequential and
the forked-pool paths, the deterministic per-race reporting and the failure
exit code.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_bot import cli
from vgap_bot.decisions import Decision


class PlayManyParserTests(unittest.TestCase):
    def test_defaults(self):
        args = cli.build_parser().parse_args(
            ["play-many", "--in-dir", "in", "--out-dir", "out"]
        )
        self.assertIsNone(args.races)  # auto-discover
        self.assertEqual(args.workers, 0)  # auto
        self.assertTrue(args.ship_builds)
        self.assertTrue(args.decisions)
        self.assertIsNone(args.fizz)
        self.assertEqual(args.allies, frozenset())
        self.assertEqual(args.decisions_dir, Path("bot-logs"))
        self.assertIsNone(args.intent_mode)
        self.assertIsNone(args.playbook_mode)

    def test_explicit_options(self):
        args = cli.build_parser().parse_args(
            [
                "play-many",
                "--in-dir", "in",
                "--out-dir", "out",
                "--races", "1,2,5",
                "--workers", "3",
                "--fizz", "FIZZ.BIN",
                "--allies", "1,2",
                "--no-decisions",
                "--no-ship-builds",
                "--intent-mode", "shadow",
                "--playbook-mode", "enforce",
                "--playbook-bundle", "book.json",
                "--playbook-rules", "PB-GEN-LOG-003",
            ]
        )
        self.assertEqual(args.races, (1, 2, 5))
        self.assertEqual(args.workers, 3)
        self.assertEqual(args.fizz, Path("FIZZ.BIN"))
        self.assertEqual(args.allies, frozenset({1, 2}))
        self.assertFalse(args.decisions)
        self.assertFalse(args.ship_builds)
        self.assertEqual(args.intent_mode, "shadow")
        self.assertEqual(args.playbook_mode, "enforce")
        self.assertEqual(args.playbook_bundle, Path("book.json"))
        self.assertEqual(args.playbook_rules, "PB-GEN-LOG-003")

    def test_race_ranges_are_expanded(self):
        args = cli.build_parser().parse_args(
            [
                "play-many", "--in-dir", "in", "--out-dir", "out",
                "--races", "1-3,5",
            ]
        )
        self.assertEqual(args.races, (1, 2, 3, 5))

    def test_invalid_races_and_workers_are_rejected(self):
        for values in (
            ["--races", "0"],
            ["--races", "12"],
            ["--races", "5-3"],
            ["--races", "x"],
            ["--workers", "-1"],
            ["--workers", "x"],
        ):
            with self.subTest(values=values):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        cli.build_parser().parse_args(
                            [
                                "play-many", "--in-dir", "in",
                                "--out-dir", "out", *values,
                            ]
                        )


class PlayManyRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.in_dir = self.tmp / "in"
        self.out_dir = self.tmp / "out"
        self.in_dir.mkdir()
        for race in (1, 3):
            (self.in_dir / f"player{race}.rst").write_bytes(b"rst")

    def _stub(self, codes: dict[int, int] | None = None):
        codes = codes or {}

        def fake_play(rst, trn, fizz, **kwargs):
            race = int(Path(rst).stem.replace("player", ""))
            Path(trn).write_text(f"race {race}\n", encoding="utf-8")
            print(f"played {Path(rst).name} -> {Path(trn).name}")
            return codes.get(race, 0)

        return fake_play

    def _run(self, workers: int, codes: dict[int, int] | None = None):
        output = io.StringIO()
        with mock.patch.object(cli, "_play", self._stub(codes)):
            with contextlib.redirect_stdout(output):
                code = cli._play_many(
                    self.in_dir,
                    self.out_dir,
                    fizz=None,
                    decisions_dir=None,
                    workers=workers,
                )
        return code, output.getvalue()

    def test_sequential_discovers_races_and_writes_every_trn(self):
        code, output = self._run(workers=1)
        self.assertEqual(code, 0)
        self.assertEqual(
            sorted(entry.name for entry in self.out_dir.iterdir()),
            ["player1.trn", "player3.trn"],
        )
        self.assertEqual(
            output.splitlines(),
            [
                "played player1.rst -> player1.trn",
                "played player3.rst -> player3.trn",
            ],
        )

    def test_forked_pool_matches_the_sequential_result_in_race_order(self):
        code, output = self._run(workers=2)
        self.assertEqual(code, 0)
        self.assertEqual(
            sorted(entry.name for entry in self.out_dir.iterdir()),
            ["player1.trn", "player3.trn"],
        )
        # map() reports in job order even though the races finish unordered.
        self.assertEqual(
            output.splitlines(),
            [
                "played player1.rst -> player1.trn",
                "played player3.rst -> player3.trn",
            ],
        )

    def test_one_failed_race_returns_nonzero(self):
        code, _ = self._run(workers=1, codes={3: 5})
        self.assertEqual(code, 1)
        # The successful race still wrote its TRN.
        self.assertTrue((self.out_dir / "player1.trn").exists())

    def test_explicit_race_selection_skips_other_rsts(self):
        with mock.patch.object(cli, "_play", self._stub()):
            code = cli._play_many(
                self.in_dir,
                self.out_dir,
                races=(3,),
                fizz=None,
                decisions_dir=None,
                workers=1,
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            [entry.name for entry in self.out_dir.iterdir()], ["player3.trn"]
        )

    def test_missing_rst_for_a_requested_race_is_an_error(self):
        code = cli._play_many(
            self.in_dir,
            self.out_dir,
            races=(1, 2),
            fizz=None,
            decisions_dir=None,
            workers=1,
        )
        self.assertEqual(code, 2)
        self.assertFalse(self.out_dir.exists())

    def test_index_is_rebuilt_from_the_highest_race(self):
        root = self.tmp / "decisions"
        turn_dir = root / self.in_dir.name / "turn007"
        turn_dir.mkdir(parents=True)
        for race in (1, 4):
            record = Decision(
                turn=7,
                race=race,
                actor={"kind": "planet", "id": 1},
                command={"code": 21, "name": "planet_fcode"},
                reason="test record",
                rule_ref=[f"heuristic:race-{race}"],
            )
            (turn_dir / f"race{race}.jsonl").write_text(
                json.dumps(record.to_dict()) + "\n", encoding="utf-8"
            )

        cli._restore_sequential_index(root, self.in_dir, (1, 4))

        index = (turn_dir / "index.md").read_text(encoding="utf-8")
        # The old sequential loop ended with the highest race's index.
        rows = [line for line in index.splitlines() if line.startswith("| ")]
        self.assertTrue(any(row.startswith("| 4 |") for row in rows))
        self.assertFalse(any(row.startswith("| 1 |") for row in rows))

    def test_worker_count_defaults_and_caps(self):
        self.assertEqual(cli._worker_count(0, 1), 1)
        self.assertEqual(cli._worker_count(0, 5), min(5, cli.os.cpu_count() or 1))
        self.assertEqual(cli._worker_count(1, 5), 1)
        self.assertEqual(cli._worker_count(3, 5), 3)
        self.assertEqual(cli._worker_count(8, 5), 5)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
