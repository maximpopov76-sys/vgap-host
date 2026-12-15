"""Tests for the arena series runner (``bots.arena.run_series``).

Hermetic: a fake match runner writes ``match.json`` archives, no universe is
mastered and no VPA/Romulus process is started.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bots.arena import run_match as arena
from bots.arena import run_series as series


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


class RacePickTests(unittest.TestCase):
    def test_pick_is_reproducible_and_sized(self):
        first = series.pick_races(1001, 5)
        self.assertEqual(first, series.pick_races(1001, 5))
        self.assertEqual(len(first), 5)
        self.assertEqual(len(set(first)), 5)
        self.assertTrue(all(1 <= race <= 11 for race in first))
        self.assertEqual(tuple(sorted(first)), first)

    def test_pick_differs_between_seeds(self):
        picks = {series.pick_races(seed, 5) for seed in range(1001, 1011)}
        self.assertGreater(len(picks), 1)

    def test_pick_rejects_bad_count(self):
        with self.assertRaises(arena.MatchError):
            series.pick_races(1, 0)
        with self.assertRaises(arena.MatchError):
            series.pick_races(1, 12)


class SeriesRunTests(TempDirTest):
    def _config(self, **kwargs) -> series.SeriesConfig:
        defaults = dict(
            seeds=(1001, 1002),
            bot_race_count=5,
            series_dir=self.tmp / "series",
            reports=False,
            retries=0,
            match=arena.MatchConfig(
                turns=3,
                work_dir=self.tmp / "work",
                out_dir=self.tmp / "out",
                require_ram_work=False,
            ),
        )
        defaults.update(kwargs)
        return series.SeriesConfig(**defaults)

    def _fake_runner(self, calls: list, *, code: int = 0):
        def runner(config, retries, log):
            calls.append(config)
            archive = Path(config.out_dir) / arena.match_id(config)
            archive.mkdir(parents=True, exist_ok=True)
            opponent = [
                race
                for race in range(1, 12)
                if race not in config.bot_races
            ]
            arena.write_json(
                archive / "match.json",
                {
                    "seed": config.seed,
                    "scores": {"mp": 10, "opponent": 4},
                    "races": {
                        "mp": list(config.bot_races),
                        "opponent": opponent,
                    },
                    "turns_completed": config.turns,
                    "turns_requested": config.turns,
                    "duration_seconds": 1.0,
                },
            )
            return code

        return runner

    def test_runs_every_seed_once_and_writes_summary(self):
        calls: list = []
        summary = series.run_series(
            self._config(), runner=self._fake_runner(calls), log=lambda message: None
        )
        self.assertEqual([config.seed for config in calls], [1001, 1002])
        identifier = self._config().identifier()
        for config in calls:
            self.assertEqual(len(config.bot_races), 5)
            # The series name reaches run_match for the sidebar "run" block.
            self.assertEqual(config.series_name, identifier)
        self.assertEqual(summary["totals"]["matches"], 2)
        self.assertEqual(summary["totals"]["mp"], 20)
        self.assertEqual(summary["totals"]["opponent"], 8)
        self.assertEqual(summary["totals"]["wins"], 2)
        directory = Path(self._config().series_dir) / self._config().identifier()
        self.assertTrue((directory / series.SUMMARY_JSON).is_file())
        self.assertTrue((directory / series.SUMMARY_MD).is_file())
        self.assertTrue((directory / series.MANIFEST_JSON).is_file())

    def test_existing_archive_is_skipped(self):
        calls: list = []
        runner = self._fake_runner(calls)
        config = self._config()
        series.run_series(config, runner=runner, log=lambda message: None)
        calls.clear()
        summary = series.run_series(config, runner=runner, log=lambda message: None)
        self.assertEqual(calls, [])
        self.assertTrue(all(record["skipped"] for record in summary["matches"]))

    def test_failed_match_does_not_stop_the_series(self):
        calls: list = []

        def runner(config, retries, log):
            calls.append(config)
            if config.seed == 1001:
                raise arena.MatchError("boom")
            return self._fake_runner([])(config, retries, log)

        summary = series.run_series(
            self._config(), runner=runner, log=lambda message: None
        )
        self.assertEqual([config.seed for config in calls], [1001, 1002])
        self.assertEqual(summary["totals"]["matches"], 2)
        failed = [record for record in summary["matches"] if record["error"]]
        self.assertEqual(len(failed), 1)
        self.assertIn("boom", failed[0]["error"])

    def test_markdown_renders_totals(self):
        calls: list = []
        summary = series.run_series(
            self._config(), runner=self._fake_runner(calls), log=lambda message: None
        )
        markdown = series.render_markdown(summary)
        self.assertIn("# Arena series summary", markdown)
        self.assertIn("s1001", markdown)
        self.assertIn("2W 0L 0T", markdown)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
