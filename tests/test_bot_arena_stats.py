"""Unit tests for the arena statistics producer (resilience sidebar)."""

from __future__ import annotations

import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bots.tools import arena_stats
from bots.tools.arena_stats import (
    FIELDS,
    average_rows,
    build_display,
    match_record,
    run_block,
)
from bots.tools.bot_metrics import RaceMetrics


def seat(**overrides):
    row = {
        "planets": 7,
        "bases": 2,
        "ships": 12,
        "factories": 634,
        "mines": 556,
        "alchemists": 1,
        "dry": 3,
        "score": 767,
    }
    row.update(overrides)
    return row


def record(
    match_id: str,
    *,
    mp,
    run="series-a",
    duration=60.0,
    started="2026-12-13T10:00:00",
    turn=20,
    turns=20,
):
    return {
        "matchId": match_id,
        "run": run,
        "seed": 1,
        "turns": turns,
        "started": started,
        "duration": duration,
        "finished": True,
        "turn": turn,
        "mp": mp,
    }


class ArenaStatsTests(unittest.TestCase):
    def test_average_rows_only_our_bot(self):
        records = [
            record("a", mp=seat()),
            record("b", mp=seat(score=967, dry=1)),
        ]
        rows = average_rows(records)
        self.assertEqual([row["label"] for row in rows], ["MP"])
        self.assertEqual(rows[0]["score"], 867)
        self.assertEqual(rows[0]["dry"], 2)
        self.assertEqual(list(rows[0]), ["label", *FIELDS])

    def test_average_rows_ignore_records_without_mp_metrics(self):
        # Old records kept the opponent name under ``opponent``: never a row.
        rows = average_rows(
            [{"matchId": "old", "opponentName": "romulus", "opponent": "romulus"}]
        )
        self.assertEqual(rows, [])

    def test_run_block_idle_uses_the_last_match(self):
        block = run_block(
            [
                record(
                    "a", mp=seat(), run="run-0003", started="2026-12-13T10:00:00"
                ),
                record(
                    "b",
                    mp=seat(),
                    run="run-0004",
                    started="2026-12-13T11:00:00",
                    turn=37,
                    turns=100,
                ),
            ]
        )
        self.assertEqual(
            block,
            {"name": "run-0004", "turn": 37, "turns": 100, "active": False},
        )

    def test_run_block_without_records(self):
        self.assertEqual(
            run_block([]),
            {"name": "?", "turn": 0, "turns": 0, "active": False},
        )

    def _live_match(
        self, directory: Path, name: str, progress: dict, state: dict | None = None
    ) -> Path:
        work = directory / name
        work.mkdir(parents=True)
        (work / "progress.json").write_text(
            json.dumps(progress), encoding="utf-8"
        )
        if state is not None:
            (work / "state.json").write_text(
                json.dumps(state), encoding="utf-8"
            )
        return work

    def test_run_block_live_match_is_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._live_match(
                Path(tmp),
                "m1",
                {"turn": 37, "turns": 100},
                {
                    "config": {"series_name": "run-0004", "turns": 100},
                    "completed": 36,
                },
            )
            block = run_block([record("a", mp=seat())], work)
            self.assertEqual(
                block,
                {"name": "run-0004", "turn": 37, "turns": 100, "active": True},
            )

    def test_run_block_does_not_count_a_recorded_match_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._live_match(
                Path(tmp), "a", {"turn": 20, "turns": 20, "elapsed": 100.0}
            )
            block = run_block([record("a", mp=seat())], work)
            self.assertFalse(block["active"])
            self.assertEqual(block["turn"], 20)

    def test_build_display_format_2_has_only_mp(self):
        document = build_display(
            [
                record(
                    "a", mp=seat(), started="2026-12-13T10:00:00"
                ),
                record(
                    "b", mp=seat(), started="2026-12-13T11:00:00"
                ),
            ]
        )
        self.assertEqual(document["format"], 2)
        self.assertNotIn("current", document)
        self.assertEqual(document["averages"]["matches"], 2)
        self.assertEqual(
            [row["label"] for row in document["averages"]["rows"]], ["MP"]
        )
        self.assertEqual(document["last"]["matchId"], "b")
        self.assertEqual(
            [row["label"] for row in document["last"]["rows"]], ["MP"]
        )
        self.assertNotIn("opponent", document["last"])
        self.assertEqual(document["run"]["name"], "series-a")
        self.assertFalse(document["run"]["active"])

    # -- match_record: run name and dry ships ------------------------------
    def _archive(
        self,
        root: Path,
        *,
        match: dict,
        state: dict | None = None,
        logs: dict[str, str] | None = None,
        metrics: dict | None = None,
    ) -> Path:
        archive = root / "m1"
        archive.mkdir(parents=True)
        (archive / "match.json").write_text(json.dumps(match), encoding="utf-8")
        if state is not None:
            (archive / "state.json").write_text(
                json.dumps(state), encoding="utf-8"
            )
        if logs:
            with tarfile.open(archive / "logs.tar.gz", "w:gz") as tar:
                for name, text in logs.items():
                    data = text.encode()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        if metrics is not None:
            (archive / "metrics.json").write_text(
                json.dumps(metrics), encoding="utf-8"
            )
        return archive

    @staticmethod
    def _summary(dry: int) -> str:
        return (
            json.dumps(
                {
                    "kind": "turn-summary",
                    "command": {"name": "turn-summary"},
                    "inputs": {"dry_ships": dry},
                }
            )
            + "\n"
        )

    def test_match_record_reads_series_and_the_last_turn_summary_dry(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
                Path(tmp),
                match={
                    "series": "run-0004",
                    "turns_requested": 20,
                    "finished": True,
                    "races": {"mp": [1, 2]},
                },
                logs={
                    "decisions/mp/turn019/in/turn019/race1.jsonl": self._summary(9),
                    "decisions/mp/turn020/in/turn020/race1.jsonl": self._summary(2),
                    "decisions/mp/turn020/in/turn020/race2.jsonl": self._summary(3),
                },
            )
            rows = [
                RaceMetrics(
                    race=1,
                    turn=20,
                    planets=5,
                    bases=2,
                    ships=4,
                    factories=10,
                    mines=20,
                    alchemy=1,
                    score=100,
                )
            ]
            with mock.patch.object(arena_stats, "collect", return_value=rows):
                result = match_record(archive)
            self.assertEqual(result["run"], "run-0004")
            self.assertEqual(result["mp"]["dry"], 5)
            self.assertEqual(result["mp"]["planets"], 5)
            self.assertEqual(result["mp"]["score"], 100)
            self.assertEqual(list(result["mp"]), list(FIELDS))

    def test_match_record_uses_state_series_name_and_metrics_dry(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
                Path(tmp),
                match={"turns_requested": 20, "races": {"mp": [1]}},
                state={
                    "config": {"series_name": "run-0007", "bot_races": [1]},
                    "completed": 20,
                },
                metrics={
                    "snapshots": {
                        "20": [
                            {"race": 1, "dry": 4},
                            {"race": 2, "dry_ships": 1},
                        ]
                    }
                },
            )
            rows = [RaceMetrics(race=1, turn=20, planets=5)]
            with mock.patch.object(arena_stats, "collect", return_value=rows):
                result = match_record(archive)
            self.assertEqual(result["run"], "run-0007")
            self.assertEqual(result["mp"]["dry"], 5)

    def test_match_record_falls_back_to_the_series_directory_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            series = Path(tmp) / "series-1001-1010"
            series.mkdir()
            (series / "manifest.json").write_text("{}", encoding="utf-8")
            archive = self._archive(
                series, match={"turns_requested": 1, "races": {"mp": [1]}}
            )
            with mock.patch.object(arena_stats, "collect", return_value=[]):
                self.assertEqual(
                    match_record(archive)["run"], "series-1001-1010"
                )

    def test_match_record_without_a_name_is_a_question_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
                Path(tmp), match={"turns_requested": 1, "races": {"mp": [1]}}
            )
            with mock.patch.object(arena_stats, "collect", return_value=[]):
                self.assertEqual(match_record(archive)["run"], "?")


if __name__ == "__main__":
    unittest.main()
