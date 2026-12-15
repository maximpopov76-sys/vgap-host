"""Tests for the structured iteration report (``iteration_report``).

Hermetic: a synthetic series directory, match archive and analysis pool in a
temporary directory, no game database is opened.
"""

from __future__ import annotations

import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from bots.tools import iteration_report


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        data if isinstance(data, str) else json.dumps(data, ensure_ascii=False),
        encoding="utf-8",
    )


def _write_logs(archive: Path, rows: list[dict]) -> None:
    payload = ("\n".join(json.dumps(row) for row in rows) + "\n").encode("utf-8")
    info = tarfile.TarInfo("logs/decisions/mp/turn001/in/turn001/race1.jsonl")
    info.size = len(payload)
    archive.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive / "logs.tar.gz", "w:gz") as tar:
        tar.addfile(info, io.BytesIO(payload))


class BuildReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.matches = self.tmp / "matches"
        self.archive = self.matches / "s3007-t100-self-r1-11-std"
        match = {
            "seed": 3007,
            "turns_completed": 100,
            "turns_requested": 100,
            "started": "2026-12-14T10:00:00",
            "finished_at": "2026-12-14T10:10:00",
            "duration_seconds": 600.0,
            "vpa_replay_seconds": 60.0,
            "history": [{"turn": 1, "seconds": 2.0}, {"turn": 2, "seconds": 4.0}],
            "warnings": [
                {"turn": 82, "message": "host.log: WARNING: player5.trn : Red Alert!"},
                {"turn": 82, "message": "host.log: Turn ignored."},
                {"turn": 91, "message": "host.log: WARNING: player5.trn : Red Alert!"},
                {"turn": 91, "message": "host.log: Turn ignored."},
                {"turn": 91,
                 "message": "host.log: WARNING: 10 credits vanished on planet 235!"},
                {"turn": 92, "message": "host.log: WARNING: player1.trn : Yellow Alert!"},
                {"turn": 92, "message": "host.log: 10 credits materialized on ship 372."},
            ],
        }
        _write(self.archive / "match.json", match)
        snapshots = {
            "20": [
                {"race": race, "planets": 3, "ships": 10, "bases": 1,
                 "factories": 100, "mines": 200, "alchemy": 0, "score": 100}
                for race in range(1, 12)
            ],
            "100": [
                {"race": race, "planets": 4 + (race == 1), "ships": 20 + race,
                 "bases": 2, "factories": 200, "mines": 300,
                 "alchemy": 1 if race <= 2 else 0,
                 "score": 2000 - 100 * (race - 1)}
                for race in range(1, 12)
            ],
        }
        _write(self.archive / "metrics.json", {"turn": 100, "snapshots": snapshots})
        _write_logs(
            self.archive,
            [
                {"kind": "decision", "race": 1, "turn": 1,
                 "rule_ref": ["expert:E3", "heuristic:x"], "confidence": 0.9},
                {"kind": "decision", "race": 1, "turn": 2,
                 "rule_ref": ["heuristic:y"], "confidence": 0.4},
                {"kind": "decision", "race": 2, "turn": 2,
                 "rule_ref": [], "confidence": 0.6},
                {"kind": "turn-summary", "race": 1, "turn": 2,
                 "inputs": {"factories_built": 2}},
            ],
        )
        self.series = self.tmp / "series" / "iter-0007"
        _write(
            self.series / "summary.json",
            {
                "matches": [
                    {
                        "match_id": self.archive.name,
                        "seed": 3007,
                        "started": "2026-12-14T10:00:00",
                        "duration_seconds": 600.0,
                        "vpa_replay_seconds": 60.0,
                        "digest_seconds": 12.5,
                        "mp": 5000,
                    }
                ]
            },
        )
        self.analysis = self.tmp / "analysis" / "iter-0007"
        pool = [
            {"match": self.archive.name, "race": 1, "severity": "high",
             "pattern_hint": "fuel-wait-terminal"},
            {"match": self.archive.name, "race": 2, "severity": "medium",
             "pattern_hint": "pingpong"},
        ]
        _write(self.analysis / "pool.jsonl",
               "\n".join(json.dumps(row) for row in pool) + "\n")
        _write(
            self.analysis / "patterns.md",
            "# patterns\n\n## [high] fuel-wait-terminal\n\n## [medium] pingpong\n",
        )
        self.previous = self.tmp / "analysis" / "iter-0006" / "patterns.md"
        _write(
            self.previous,
            "# patterns\n\n## [high] fuel-wait-terminal\n\n## [low] old-noise\n",
        )

    def test_report_has_every_section(self):
        text = iteration_report.build_report(
            self.series,
            matches_root=self.matches,
            analysis_dir=self.analysis,
            previous=[self.previous],
        )
        for heading in (
            "# Итерация 7",
            "## 1. Прогон",
            "## 2. Распределение времени",
            "## 3. Паттерны и ошибки по расам",
            "## 4. Планеты по расам",
            "## 5. Корабли по расам",
            "## 6. Базы по расам",
            "## 7. Фабрики по расам",
            "## 8. Шахты по расам",
            "## 9. Tim's score на 100-м ходу",
            "## 10. Динамика и выводы",
        ):
            self.assertIn(heading, text)

    def test_timings_and_patterns_are_filled(self):
        text = iteration_report.build_report(
            self.series,
            matches_root=self.matches,
            analysis_dir=self.analysis,
            previous=[self.previous],
        )
        self.assertIn("всего: **10м 00с**", text)
        self.assertIn("Работа ботов (ходы)", text)
        self.assertIn("2.00/3.00/4.00 с", text)
        self.assertIn("12.5 с", text)
        self.assertIn("1м 00с", text)  # replay
        self.assertIn("| 1 | 1 | 1 | 0 | 0 |", text)  # pool row for race 1
        self.assertIn("Исчезли (1): `old-noise`", text)
        self.assertIn("Остались (1): `fuel-wait-terminal`", text)

    def test_missing_analysis_is_stated(self):
        text = iteration_report.build_report(
            self.series, matches_root=self.matches, analysis_dir=None
        )
        self.assertIn("Анализ этой итерации ещё не проводился", text)
        self.assertIn("Предыдущих анализов нет", text)

    def _report(self) -> str:
        return iteration_report.build_report(
            self.series,
            matches_root=self.matches,
            analysis_dir=self.analysis,
            previous=[self.previous],
        )

    def test_title_prints_seed_and_match_count(self):
        self.assertIn("# Итерация 7 · seed 3007 · 1 матч", self._report())

    def test_host_warnings_are_summarised(self):
        text = self._report()
        self.assertIn("**Предупреждения хоста**", text)
        self.assertIn("| 2 | 1 | 2 | 1 | 1 |", text)
        self.assertIn("`WARNING: player5.trn : Red Alert!` (Red Alert) @ T82, T91", text)
        self.assertIn("`Turn ignored.` (Turn ignored) @ T82, T91", text)
        self.assertIn("(cargo vanished) @ T91", text)
        self.assertIn("`WARNING: player1.trn : Yellow Alert!` (Yellow Alert) @ T92", text)
        self.assertIn("`10 credits materialized on ship 372.` (materialized) @ T92", text)

    def test_rule_coverage_and_confidence(self):
        text = self._report()
        self.assertIn(
            "Покрытие правил (решения из логов): **3**; "
            "с expert/mech/bot/race **33%**, только heuristic **33%**, "
            "без ссылок **33%**",
            text,
        )
        self.assertIn("<0.5 **33%**", text)
        self.assertIn("0.5-0.7 **33%**", text)
        self.assertIn(">=0.9 **33%**", text)

    def test_analysis_efficiency(self):
        text = self._report()
        self.assertIn("Пул: **2** записей (high 1 · medium 1 · low 0)", text)
        self.assertIn(
            "Паттернов: **2**; из предыдущих повторяются **1**, новые **1**", text
        )

    def test_top3_marker_and_score_gap(self):
        text = self._report()
        self.assertEqual(text.count("✓"), 3)
        self.assertIn("Коэффициент разрыва по score (топ-3/остальные): **1.41**", text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
