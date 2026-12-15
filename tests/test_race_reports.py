"""Tests for the per-race decision report builder (``bots.tools.race_reports``).

Hermetic: synthetic decision logs in a temporary archive, no VPA or bot run.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bots.tools import race_reports


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


def _decision(turn: int, race: int, ship: int, *, reason: str = "hold") -> dict:
    return {
        "turn": turn,
        "race": race,
        "timestamp": "2026-12-14T00:00:00",
        "actor": {"kind": "ship", "id": ship},
        "command": {"code": "0x04", "name": "mission", "value": 9},
        "summary": f"ship {ship} at planet 45",
        "reason": reason,
        "rule_ref": ["expert:E3"],
        "inputs": {"fuel": 100},
        "alternatives": [{"option": "defend", "why_not": "no threat"}],
        "confidence": 0.9,
    }


class ReportTests(TempDirTest):
    def _archive(self, races=(2, 6)) -> Path:
        archive = self.tmp / "s1001-t2-romulus-r2,6-std"
        archive.mkdir()
        (archive / "match.json").write_text(
            json.dumps({"races": {"mp": list(races), "opponent": [1, 3]}}),
            encoding="utf-8",
        )
        for race in races:
            for turn in (1, 2):
                nested = (
                    archive
                    / "logs"
                    / "decisions"
                    / "mp"
                    / f"turn{turn:03d}"
                    / "in"
                    / f"turn{turn:03d}"
                )
                nested.mkdir(parents=True, exist_ok=True)
                records = [
                    _decision(turn, race, ship)
                    for ship in (turn, turn + 10)
                ]
                (nested / f"race{race}.jsonl").write_text(
                    "\n".join(json.dumps(record) for record in records) + "\n",
                    encoding="utf-8",
                )
        return archive

    def test_race_files_are_found_when_nested(self):
        archive = self._archive()
        root = race_reports.decisions_root(archive)
        files = race_reports.race_files(root, 2)
        self.assertEqual(len(files), 2)
        self.assertTrue(all(path.name == "race2.jsonl" for path in files))

    def test_builds_one_report_per_played_race(self):
        archive = self._archive()
        written = race_reports.build_reports(
            archive, out_dir=self.tmp / "reports", log=lambda message: None
        )
        self.assertEqual(
            [path.name for path in written], ["race2.md", "race6.md"]
        )
        text = (self.tmp / "reports" / "race2.md").read_text(encoding="utf-8")
        self.assertIn("# Race 2 decision report", text)
        self.assertIn("Decisions: **4**", text)
        self.assertIn("Turns covered: **1–2**", text)
        self.assertIn("mission=9", text)
        self.assertIn("refs: expert:E3", text)
        self.assertIn("alt: defend (no threat)", text)

    def test_explicit_races_limit_the_reports(self):
        archive = self._archive()
        written = race_reports.build_reports(
            archive,
            out_dir=self.tmp / "reports",
            races=(6,),
            log=lambda message: None,
        )
        self.assertEqual([path.name for path in written], ["race6.md"])

    def test_opponent_races_are_not_reported(self):
        archive = self._archive(races=(2,))
        written = race_reports.build_reports(
            archive, out_dir=self.tmp / "reports", log=lambda message: None
        )
        self.assertEqual([path.name for path in written], ["race2.md"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
