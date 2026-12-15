"""Tests for the web Viewer tab API (VPA databases, REPORT.md, logs)."""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient

    from web.backend import app as web_app
except ModuleNotFoundError:  # pragma: no cover - depends on the environment
    TestClient = None
    web_app = None


REPORT_TEXT = """# Match report

## Result

- mp 1127 vs opponent 1063

## Scores by race

| Race | Seat | Score | Planets | Bases | Warships | Freighters |
| ---: | :--- | ----: | ------: | ----: | -------: | ---------: |
| 1 | mp | 234 | 3 | 1 | 8 | 4 |
| 11 | opp | 90 | 2 | 0 | 1 | 12 |

## Archive

- turns.tar.gz
"""


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class ViewerApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_viewer_")
        base = Path(cls._tmp.name)
        cls.base = base
        cls.clients_root = base / "clients"
        cls.clients_root.mkdir()
        os.environ["VGAP_GAMES_DIR"] = str(base / "games")
        os.environ["VGAP_CLIENTS_DIR"] = str(cls.clients_root)
        os.environ["VGAP_VIEWER_ROOT"] = str(cls.clients_root)
        os.environ["VGAP_LOG_FILE"] = str(base / "test.log")
        cls.module = importlib.reload(web_app)
        cls.client = TestClient(cls.module.app)

        archive = cls.clients_root / "archive"
        game = archive / "G1"
        game.mkdir(parents=True)
        (game / "VPA1.DB").write_bytes(b"x" * 128)
        (game / "VPA2.DB").write_bytes(b"y" * 64)
        (game / "REPORT.md").write_text(REPORT_TEXT, encoding="utf-8")
        (archive / "empty").mkdir()
        cls.archive = archive
        cls.game = game

        cls.bot_logs = base / "bot-logs"
        turn = cls.bot_logs / "G1" / "turn001"
        turn.mkdir(parents=True)
        (turn / "index.md").write_text("# Turn 1\n", encoding="utf-8")
        (turn / "race1.md").write_text("# race 1\n", encoding="utf-8")
        (turn / "race1.jsonl").write_text('{"a": 1}\n', encoding="utf-8")
        cls.research = base / "research"
        (cls.research / "demo").mkdir(parents=True)
        (cls.research / "demo" / "REPORT.md").write_text(
            "# research\n", encoding="utf-8"
        )
        cls.outcomes = base / "outcomes"
        cls.outcomes.mkdir()
        (cls.outcomes / "rule-stats.json").write_text("{}\n", encoding="utf-8")
        cls.fixes = base / "fixes_to_bot_orch.md"
        cls.fixes.write_text(
            "# Журнал оркестратора\n\n"
            "## FIX-001\n\n"
            "Источник: `bot-logs/G1/turn001/race1.md`\n"
            "Бот расы 1 не построил колонизатор.\n\n"
            "## FIX-002\n\n"
            "Источник: `bot-logs/G2/turn050/race5.md`\n"
            "Гонка 5 не росла.\n\n"
            "## FIX-003\n\n"
            "Общее правило: всегда проверять топливо перед прыжком.\n\n"
            "## FIX-004\n\n"
            "Источник: `arena/matches/match-nested/vpa/VPA1.DB`, раса 3.\n"
            "Бот расы 3 не построил базу.\n",
            encoding="utf-8",
        )
        cls._saved = (
            cls.module.BOT_LOGS_ROOT,
            cls.module.BOTS_RESEARCH_ROOT,
            cls.module.BOTS_OUTCOMES_ROOT,
            cls.module.ORCH_FIXES_FILE,
        )
        cls.module.BOT_LOGS_ROOT = cls.bot_logs
        cls.module.BOTS_RESEARCH_ROOT = cls.research
        cls.module.BOTS_OUTCOMES_ROOT = cls.outcomes
        cls.module.ORCH_FIXES_FILE = cls.fixes

    @classmethod
    def tearDownClass(cls) -> None:
        (
            cls.module.BOT_LOGS_ROOT,
            cls.module.BOTS_RESEARCH_ROOT,
            cls.module.BOTS_OUTCOMES_ROOT,
            cls.module.ORCH_FIXES_FILE,
        ) = cls._saved
        cls._tmp.cleanup()
        for name in (
            "VGAP_GAMES_DIR",
            "VGAP_CLIENTS_DIR",
            "VGAP_VIEWER_ROOT",
            "VGAP_LOG_FILE",
        ):
            os.environ.pop(name, None)

    # -- listing ------------------------------------------------------
    def test_01_dirs_default_is_clients_root(self) -> None:
        body = self.client.get("/api/viewer/dirs").json()
        self.assertEqual(body["path"], str(self.clients_root.resolve()))
        self.assertTrue(body["exists"])
        names = {item["name"] for item in body["dirs"]}
        self.assertEqual(names, {"archive"})
        self.assertEqual(body["dbs"], [])

        archive = self.client.get(
            "/api/viewer/dirs", params={"path": str(self.archive)}
        ).json()
        by_name = {item["name"]: item for item in archive["dirs"]}
        self.assertEqual(by_name["G1"]["db_count"], 2)
        self.assertTrue(by_name["G1"]["has_report"])
        self.assertFalse(by_name["empty"]["has_report"])

        game = self.client.get(
            "/api/viewer/dirs", params={"path": str(self.game)}
        ).json()
        self.assertEqual([item["name"] for item in game["dbs"]], ["VPA1.DB", "VPA2.DB"])
        self.assertEqual(game["dbs"][0]["directory"], str(self.game.resolve()))
        self.assertTrue(game["report"])

    def test_02_missing_path_is_empty_tree(self) -> None:
        missing = self.base / "does-not-exist"
        response = self.client.get("/api/viewer/dirs", params={"path": str(missing)})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["exists"])
        self.assertEqual(body["dirs"], [])
        self.assertEqual(body["dbs"], [])
        self.assertFalse(missing.exists())

    def test_03_symlink_escape_is_not_listed(self) -> None:
        outside = self.base / "outside"
        outside.mkdir(exist_ok=True)
        link = self.archive / "link-out"
        try:
            if link.exists() or link.is_symlink():
                link.unlink()
            os.symlink(outside, link)
        except OSError as exc:  # pragma: no cover - filesystem without symlinks
            self.skipTest(f"symlinks unavailable: {exc}")
        try:
            body = self.client.get(
                "/api/viewer/dirs", params={"path": str(self.archive)}
            ).json()
            self.assertNotIn("link-out", {item["name"] for item in body["dirs"]})
        finally:
            link.unlink(missing_ok=True)

    def test_05b_nested_databases_are_listed(self) -> None:
        """Arena matches keep the game in ``vpa/VPA1.DB`` below the root."""
        match = self.archive / "match-nested"
        (match / "vpa").mkdir(parents=True)
        (match / "vpa" / "VPA1.DB").write_bytes(b"n" * 32)
        (match / "REPORT.md").write_text(REPORT_TEXT, encoding="utf-8")

        listing = self.client.get(
            "/api/viewer/dirs", params={"path": str(self.archive)}
        ).json()
        by_name = {item["name"]: item for item in listing["dirs"]}
        self.assertEqual(by_name["match-nested"]["db_count"], 1)
        # The archive level lists game databases that sit directly in a match.
        self.assertIn("G1/VPA1.DB", {item["name"] for item in listing["dbs"]})

        inside = self.client.get(
            "/api/viewer/dirs", params={"path": str(match)}
        ).json()
        self.assertEqual(
            [item["name"] for item in inside["dbs"]], ["vpa/VPA1.DB"]
        )
        self.assertTrue(inside["report"])

        # A database under vpa/ still belongs to the match directory, so the
        # orchestrator journal is filtered by the match name.
        verdict = self.client.get(
            "/api/viewer/orchestrator",
            params={"path": str(match / "vpa" / "VPA1.DB"), "race": 3},
        ).json()
        self.assertEqual(verdict["game"], "match-nested")
        self.assertIn("FIX-004", [entry["title"] for entry in verdict["entries"]])
        self.assertNotIn("FIX-001", [entry["title"] for entry in verdict["entries"]])

    # -- orchestrator verdicts ---------------------------------------
    def test_05c_orchestrator_filters_by_game_and_race(self) -> None:
        body = self.client.get(
            "/api/viewer/orchestrator",
            params={"path": str(self.game / "VPA1.DB"), "race": 1},
        ).json()
        self.assertTrue(body["found"])
        titles = [entry["title"] for entry in body["entries"]]
        # FIX-001 is about G1/race1; FIX-002 is about another game (G2) and
        # must not leak in; FIX-003 is global and always applies.
        self.assertEqual(titles, ["FIX-001", "FIX-003"])
        self.assertIn("FIX-001", body["text"])
        self.assertIn("раса 1", body["text"])

        other = self.client.get(
            "/api/viewer/orchestrator",
            params={"path": str(self.game), "race": 5},
        ).json()
        # Only the global block remains: FIX-001 is tied to race 1.
        self.assertEqual([entry["title"] for entry in other["entries"]], ["FIX-003"])

        missing = self.client.get(
            "/api/viewer/orchestrator",
            params={"path": str(self.archive / "empty"), "race": 2},
        ).json()
        # The global rule applies to every game and every race.
        self.assertTrue(missing["found"])
        self.assertEqual([entry["title"] for entry in missing["entries"]], ["FIX-003"])

    def test_05d_orchestrator_without_journal_is_explicit(self) -> None:
        saved = self.module.ORCH_FIXES_FILE
        self.module.ORCH_FIXES_FILE = self.base / "absent.md"
        try:
            body = self.client.get(
                "/api/viewer/orchestrator", params={"path": str(self.game)}
            ).json()
        finally:
            self.module.ORCH_FIXES_FILE = saved
        self.assertFalse(body["found"])
        self.assertIn("не найден", body["message"])

    # -- REPORT.md ----------------------------------------------------
    def test_04_report_table_is_aligned(self) -> None:
        response = self.client.get(
            "/api/viewer/report",
            params={"path": str(self.game / "VPA1.DB"), "root": str(self.archive)},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["found"])
        self.assertTrue(body["has_section"])
        self.assertEqual(body["report"], str((self.game / "REPORT.md").resolve()))
        self.assertEqual(body["headers"][0], "Race")
        self.assertEqual(body["rows"][0]["Score"], "234")
        self.assertEqual(body["rows"][1]["Freighters"], "12")

        lines = body["table"].splitlines()
        self.assertGreaterEqual(len(lines), 4)
        # Every row has its '|' at the same columns: even vertical lines.
        positions = [
            {index for index, char in enumerate(line) if char == "|"}
            for line in lines
        ]
        self.assertTrue(all(item == positions[0] for item in positions))
        # Numbers are right aligned, text is left aligned.
        self.assertIn("|    1 | mp   |", body["table"])

    def test_05_report_found_above_database(self) -> None:
        nested = self.archive / "nested" / "sub"
        nested.mkdir(parents=True)
        (nested / "VPA7.DB").write_bytes(b"z")
        (self.archive / "nested" / "REPORT.md").write_text(
            "## Scores by race\n\n| Race | Score |\n| ---: | ---: |\n| 7 | 10 |\n",
            encoding="utf-8",
        )
        body = self.client.get(
            "/api/viewer/report",
            params={"path": str(nested / "VPA7.DB"), "root": str(self.archive)},
        ).json()
        self.assertTrue(body["found"])
        self.assertEqual(
            body["report"], str((self.archive / "nested" / "REPORT.md").resolve())
        )
        self.assertEqual(body["table"].splitlines()[-1], "|    7 |    10 |")

    def test_06_report_missing_and_outside_root(self) -> None:
        empty_db = self.archive / "empty" / "VPA9.DB"
        empty_db.write_bytes(b"q")
        body = self.client.get(
            "/api/viewer/report",
            params={"path": str(empty_db), "root": str(self.archive)},
        ).json()
        self.assertFalse(body["found"])
        self.assertFalse(body["has_section"])
        self.assertIn("REPORT.md", body["message"])

        outside = self.client.get(
            "/api/viewer/report",
            params={
                "path": str(self.game / "VPA1.DB"),
                "root": str(self.archive / "empty"),
            },
        )
        self.assertEqual(outside.status_code, 400, outside.text)

        missing = self.client.get(
            "/api/viewer/report",
            params={"path": str(self.archive / "nope.db"), "root": str(self.archive)},
        )
        self.assertEqual(missing.status_code, 404, missing.text)

    # -- orchestrator logs -------------------------------------------
    def test_07_logs_candidates_for_game_and_race(self) -> None:
        response = self.client.get(
            "/api/viewer/logs",
            params={"path": str(self.game / "VPA1.DB"), "race": 1},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["game_log_found"])
        self.assertEqual(body["matched"], [str((self.bot_logs / "G1").resolve())])
        kinds = {item["kind"] for item in body["candidates"]}
        self.assertTrue(
            {"turn", "bot", "jsonl", "research", "orchestrator", "rules"} <= kinds
        )
        bot = [item for item in body["candidates"] if item["kind"] == "bot"]
        self.assertEqual([item["race"] for item in bot], [1])
        self.assertEqual(bot[0]["turn"], 1)

        other_race = self.client.get(
            "/api/viewer/logs",
            params={"path": str(self.game), "race": 5},
        ).json()
        self.assertFalse(
            [
                item
                for item in other_race["candidates"]
                if item["kind"] in ("bot", "jsonl")
            ]
        )

    def test_08_logs_without_game_log_is_explicit(self) -> None:
        body = self.client.get(
            "/api/viewer/logs",
            params={"path": str(self.archive / "empty"), "race": 1},
        ).json()
        self.assertFalse(body["game_log_found"])
        self.assertIn("не найден", body["message"])
        self.assertTrue(body["candidates"])  # project-wide artifacts still listed

    def test_09_log_read(self) -> None:
        candidate = (self.bot_logs / "G1" / "turn001" / "race1.md").resolve()
        body = self.client.get(
            "/api/viewer/log", params={"path": str(candidate)}
        ).json()
        self.assertEqual(body["path"], str(candidate))
        self.assertIn("race 1", body["content"])
        self.assertFalse(body["truncated"])

        outside = self.base / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        response = self.client.get("/api/viewer/log", params={"path": str(outside)})
        self.assertEqual(response.status_code, 400, response.text)

        wrong_suffix = self.bot_logs / "G1" / "turn001" / "image.png"
        wrong_suffix.write_bytes(b"\x89PNG")
        response = self.client.get(
            "/api/viewer/log", params={"path": str(wrong_suffix)}
        )
        self.assertEqual(response.status_code, 400, response.text)

        response = self.client.get(
            "/api/viewer/log", params={"path": str(self.bot_logs / "nope.md")}
        )
        self.assertEqual(response.status_code, 404, response.text)

    # -- launch -------------------------------------------------------
    def test_10_launch_reuses_linking_launch_client(self) -> None:
        canned = {"ok": True, "dry_run": True, "command": ["vpa", "3", str(self.game)]}
        with mock.patch.object(
            self.module.linking, "launch_client", return_value=canned
        ) as launch:
            response = self.client.post(
                "/api/viewer/launch",
                json={"path": str(self.game), "race": 3, "dry_run": True},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["race"], 3)
        self.assertEqual(body["path"], str(self.game.resolve()))
        launch.assert_called_once()
        kwargs = launch.call_args.kwargs
        self.assertEqual(kwargs["race"], 3)
        self.assertTrue(kwargs["dry_run"])

    def test_11_launch_validation(self) -> None:
        for race in (0, 12):
            response = self.client.post(
                "/api/viewer/launch", json={"path": str(self.game), "race": race}
            )
            self.assertEqual(response.status_code, 422, (race, response.text))

        response = self.client.post(
            "/api/viewer/launch",
            json={"path": str(self.base / "absent"), "race": 1},
        )
        self.assertEqual(response.status_code, 404, response.text)

        saved = self.module.WORKSPACE.vpa_bin
        self.module.WORKSPACE.vpa_bin = None
        try:
            response = self.client.post(
                "/api/viewer/launch", json={"path": str(self.game), "race": 1}
            )
        finally:
            self.module.WORKSPACE.vpa_bin = saved
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("VPA", response.json()["detail"])

    def test_12_launch_archive_uses_ram_copy_launcher(self) -> None:
        # An archive VPA dir has a database and PLANET.NM.  VPA cannot run on
        # its long path and must not write into the archive, so the viewer
        # delegates to scripts/open_arena_vpa.sh (RAM copy + terminal).
        archive = self.base / "arena-archive"
        archive.mkdir()
        (archive / "VPA1.DB").write_bytes(b"x" * 64)
        (archive / "PLANET.NM").write_text("names", encoding="utf-8")
        with mock.patch.object(self.module.subprocess, "Popen") as popen:
            response = self.client.post(
                "/api/viewer/launch",
                json={"path": str(archive), "race": 1, "dry_run": True},
            )
            popen.assert_not_called()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["launch"]["delegated"])
        self.assertEqual(
            body["launch"]["command"],
            [str(self.module.ARENA_VPA_LAUNCHER), str(archive.resolve()), "1"],
        )
        with mock.patch.object(self.module.subprocess, "Popen") as popen:
            response = self.client.post(
                "/api/viewer/launch",
                json={"path": str(archive), "race": 2, "dry_run": False},
            )
            popen.assert_called_once()
        self.assertEqual(response.status_code, 200, response.text)
        command = popen.call_args.args[0]
        self.assertEqual(command[0], str(self.module.ARENA_VPA_LAUNCHER))
        self.assertEqual(command[2], "2")


if __name__ == "__main__":
    unittest.main()
