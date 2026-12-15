"""Tests for the fixed-seed panel runner (``bots.arena.run_panel``).

No arena match runs here: the series runner is faked and every panel
document is synthetic, so the pairing and the delta arithmetic are tested
without a universe, a host or a bot process.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from bots.arena import run_panel as panel
from bots.arena import run_match


def probe(value, unit="%", source="rst") -> dict:
    return {
        "probe": "dry_fleet_pct",
        "value": value,
        "unit": unit,
        "source": source,
        "details": {},
    }


def match(
    seed: int,
    *,
    mp: int,
    opponent: int,
    races: dict[int, int] | None = None,
    dry: float | None = None,
    match_id: str | None = None,
) -> dict:
    return {
        "seed": seed,
        "match_id": match_id or f"m{seed}",
        "mp": mp,
        "opponent": opponent,
        "delta": mp - opponent,
        "races": {str(race): total for race, total in (races or {}).items()},
        "probes": {} if dry is None else {"dry_fleet_pct": probe(dry)},
    }


def panel_doc(
    label: str,
    version: str,
    matches: list[dict],
    *,
    mode: dict | None = None,
) -> dict:
    return {
        "format": 1,
        "label": label,
        "bot_version": version,
        "seeds": [item["seed"] for item in matches],
        "mode": dict(panel.CYCLE_MODE if mode is None else mode),
        "matches": matches,
    }


class ComparePanelsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.baseline = panel_doc(
            "base",
            "aaa",
            [
                match(1, mp=100, opponent=50, races={1: 10, 2: 20}, dry=20.0),
                match(2, mp=80, opponent=70, races={1: 5, 2: 25}, dry=30.0),
                match(3, mp=10, opponent=10, races={}, dry=None),
            ],
        )
        self.candidate = panel_doc(
            "cand",
            "bbb",
            [
                match(1, mp=110, opponent=45, races={1: 12, 2: 18}, dry=18.0),
                match(2, mp=90, opponent=60, races={1: 6, 2: 24}, dry=31.0),
            ],
        )

    def test_pairs_only_common_seeds(self) -> None:
        result = panel.compare_panels(self.baseline, self.candidate)
        self.assertEqual(result["seeds"]["common"], [1, 2])
        self.assertEqual(result["seeds"]["only_baseline"], [3])
        self.assertEqual(result["seeds"]["only_candidate"], [])
        self.assertEqual([row["seed"] for row in result["scores"]["per_seed"]], [1, 2])

    def test_score_deltas(self) -> None:
        result = panel.compare_panels(self.baseline, self.candidate)
        first = result["scores"]["per_seed"][0]
        self.assertEqual(first["delta"], {"mp": 10, "opponent": -5, "delta": 15})
        totals = result["scores"]["totals"]
        self.assertEqual(totals["baseline"], {"mp": 180, "opponent": 120, "delta": 60})
        self.assertEqual(totals["candidate"], {"mp": 200, "opponent": 105, "delta": 95})
        self.assertEqual(totals["delta"], {"mp": 20, "opponent": -15, "delta": 35})
        self.assertEqual(result["scores"]["mean_per_seed"]["candidate"]["mp"], 100.0)

    def test_bot_version_change_is_reported_not_judged(self) -> None:
        result = panel.compare_panels(self.baseline, self.candidate)
        self.assertTrue(result["bot_version"]["changed"])
        with self.assertRaises(run_match.MatchError):
            panel.compare_panels(self.baseline, self.baseline)

    def test_same_bot_version_is_refused(self) -> None:
        same = panel_doc("cand", "aaa", [match(1, mp=1, opponent=0)])
        with self.assertRaisesRegex(run_match.MatchError, "same bot_version"):
            panel.compare_panels(self.baseline, same)

    def test_match_version_outside_the_panel_is_refused(self) -> None:
        candidate = panel_doc(
            "cand", "bbb", [dict(match(1, mp=1, opponent=0), bot_version="zzz")]
        )
        with self.assertRaisesRegex(run_match.MatchError, "match bot_version"):
            panel.compare_panels(self.baseline, candidate)

    def test_skipped_match_is_a_warning(self) -> None:
        candidate = panel_doc(
            "cand", "bbb", [dict(match(1, mp=1, opponent=0), skipped=True)]
        )
        result = panel.compare_panels(self.baseline, candidate)
        self.assertTrue(
            any("reused" in item for item in result["warnings"]), result["warnings"]
        )

    def test_mode_mismatch_is_refused(self) -> None:
        candidate = panel_doc(
            "cand",
            "bbb",
            [match(1, mp=1, opponent=0)],
            mode={**panel.CYCLE_MODE, "opponent": "romulus", "bot_race_count": 5},
        )
        with self.assertRaisesRegex(run_match.MatchError, "different modes"):
            panel.compare_panels(self.baseline, candidate)

    def test_missing_version_metadata_only_warns(self) -> None:
        baseline = panel_doc("base", None, [match(1, mp=1, opponent=0)])
        candidate = panel_doc("cand", "bbb", [match(1, mp=2, opponent=0)])
        result = panel.compare_panels(baseline, candidate)
        self.assertTrue(any("bot_version" in item for item in result["warnings"]))

    def test_probe_statistics(self) -> None:
        result = panel.compare_panels(self.baseline, self.candidate)
        row = result["probes"]["per_probe"][0]
        self.assertEqual(row["probe"], "dry_fleet_pct")
        self.assertEqual(row["n"], 2)
        self.assertEqual(row["baseline_mean"], 25.0)
        self.assertEqual(row["candidate_mean"], 24.5)
        self.assertEqual(row["delta_mean"], -0.5)
        self.assertEqual((row["up"], row["down"], row["same"]), (1, 1, 0))
        self.assertEqual(
            [item["delta"] for item in row["per_seed"]], [-2, 1]
        )

    def test_probe_with_none_values_is_skipped(self) -> None:
        baseline = panel_doc("b", "a", [match(1, mp=1, opponent=0, dry=None)])
        candidate = panel_doc("c", "b", [match(1, mp=2, opponent=0, dry=5.0)])
        result = panel.compare_panels(baseline, candidate)
        row = result["probes"]["per_probe"][0]
        self.assertEqual(row["n"], 0)
        self.assertIsNone(row["delta_mean"])

    def test_per_race_deltas(self) -> None:
        result = panel.compare_panels(self.baseline, self.candidate)
        rows = {
            (item["seed"], item["race"]): item
            for item in result["races"]["per_seed_race"]
        }
        self.assertEqual(rows[(1, 1)]["delta"], 2)
        self.assertEqual(rows[(1, 2)]["delta"], -2)
        summary = {item["race"]: item for item in result["races"]["per_race"]}
        self.assertEqual(summary[1]["delta_mean"], 1.5)
        self.assertEqual(summary[2]["delta_mean"], -1.5)


class RenderTest(unittest.TestCase):
    def test_report_has_numbers_and_no_verdict(self) -> None:
        baseline = panel_doc("base", "aaa", [match(1, mp=100, opponent=50, dry=20.0)])
        candidate = panel_doc("cand", "bbb", [match(1, mp=110, opponent=40, dry=18.0)])
        text = panel.render_panel_report(
            panel.compare_panels(baseline, candidate)
        )
        self.assertIn("`base` → `cand`", text)
        self.assertIn("aaa", text)
        self.assertIn("bbb", text)
        self.assertIn("dry_fleet_pct", text)
        self.assertIn("+10", text)
        lowered = text.lower()
        for word in ("патч принят", "patch accepted", "вердикт: ок"):
            self.assertNotIn(word, lowered)


class PanelDocumentTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_load_from_directory_and_file(self) -> None:
        document = panel_doc("p", "abc", [match(1, mp=1, opponent=0)])
        directory = self.root / "panel"
        directory.mkdir()
        (directory / "panel.json").write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(panel.load_panel(directory), document)
        self.assertEqual(panel.load_panel(directory / "panel.json"), document)
        with self.assertRaises(run_match.MatchError):
            panel.load_panel(self.root / "missing")

    def test_build_panel_collects_probe_reports(self) -> None:
        config = panel.PanelConfig(
            label="demo",
            seeds=(1, 2),
            out=self.root / "out",
        )
        archives = config.matches_dir()
        for seed in (1, 2):
            archive = archives / f"m{seed}"
            archive.mkdir(parents=True)
            (archive / "match.json").write_text(
                json.dumps(
                    {
                        "bot_version": "v1",
                        "scores": {"races": [{"race": 1, "total": seed * 10}]},
                    }
                ),
                encoding="utf-8",
            )
        summary = {
            "matches": [
                {"seed": 1, "match_id": "m1", "mp": 10, "opponent": 5, "delta": 5},
                {"seed": 2, "match_id": "m2", "mp": 20, "opponent": 8, "delta": 12},
            ],
            "totals": {"mp": 30, "opponent": 13, "delta": 17},
        }

        def fake_probe(_archive: Path) -> dict:
            return {
                "probes": [probe(12.5)],
                "errors": [],
            }

        document = panel.build_panel(
            config, summary, bot_version_value="v1", probe_fn=fake_probe
        )
        self.assertEqual(document["label"], "demo")
        self.assertEqual(document["bot_version"], "v1")
        self.assertEqual(len(document["matches"]), 2)
        self.assertEqual(
            document["matches"][0]["probes"]["dry_fleet_pct"]["value"], 12.5
        )
        self.assertEqual(document["matches"][0]["races"], {"1": 10})
        self.assertEqual(document["series"]["totals"]["mp"], 30)

    def test_series_config_maps_the_panel(self) -> None:
        config = panel.PanelConfig(
            label="p",
            seeds=(7, 8),
            turns=42,
            out=self.root / "out",
            vpa_replay=False,
        )
        series = panel.series_config(config)
        self.assertEqual(series.seeds, (7, 8))
        self.assertEqual(series.series_id, "panel-p")
        self.assertEqual(series.match.turns, 42)
        self.assertEqual(series.match.out_dir, config.matches_dir())
        self.assertFalse(series.match.vpa_replay)
        self.assertEqual(series.series_dir, config.series_out())

    def test_build_panel_refuses_a_match_of_another_version(self) -> None:
        config = panel.PanelConfig(label="demo", seeds=(1,), out=self.root / "out")
        archive = config.matches_dir() / "m1"
        archive.mkdir(parents=True)
        (archive / "match.json").write_text(
            json.dumps({"bot_version": "v2", "scores": {"races": []}}),
            encoding="utf-8",
        )
        summary = {"matches": [{"seed": 1, "match_id": "m1"}]}
        with self.assertRaisesRegex(run_match.MatchError, "bot_version"):
            panel.build_panel(
                config,
                summary,
                bot_version_value="v1",
                probe_fn=lambda _archive: {"probes": [], "errors": []},
            )


class DefaultModeTest(unittest.TestCase):
    """The bare panel must measure the current cycle-10x50 configuration."""

    def test_defaults_are_the_cycle_mode(self) -> None:
        config = panel.PanelConfig()
        self.assertEqual(config.mode(), panel.CYCLE_MODE)
        self.assertEqual(config.opponent, "self")
        self.assertEqual(config.bot_race_count, 11)
        self.assertIsNone(config.shiplist)
        self.assertEqual(
            (config.planets_per_race, config.ships_per_race), (1, 0)
        )
        panel.validate_panel_config(config)

    def test_default_match_ids_are_self_play_with_every_race(self) -> None:
        config = panel.PanelConfig(out=Path("/tmp/does-not-matter"), seeds=(6001,))
        rows = panel.planned_matches(config)
        self.assertEqual(rows[0]["match_id"], "s6001-t50-self-r1-11-std")
        self.assertEqual(rows[0]["mp_races"], list(range(1, 12)))

    def test_all_races_on_the_bot_seat_need_self_play(self) -> None:
        config = panel.PanelConfig(opponent="romulus", bot_race_count=11)
        with self.assertRaises(run_match.MatchError):
            panel.validate_panel_config(config)

    def test_romulus_mode_is_still_possible_when_explicit(self) -> None:
        config = panel.PanelConfig(opponent="romulus", bot_race_count=5)
        panel.validate_panel_config(config)
        self.assertNotEqual(config.mode(), panel.CYCLE_MODE)

    def test_cli_defaults_are_the_cycle_mode(self) -> None:
        args = panel.build_parser().parse_args([])
        config = panel.config_from_args(args)
        self.assertEqual(config.mode(), panel.CYCLE_MODE)


class ArchiveVersionTest(unittest.TestCase):
    """Existing archives of another bot version must not be reused."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.config = panel.PanelConfig(
            label="p",
            seeds=(1,),
            out=self.root / "out",
            work_dir=self.root / "work",
        )
        self.archive = panel.planned_matches(self.config)[0]["archive"]
        self.archive.mkdir(parents=True)

    def _write_match(self, version: str | None) -> None:
        payload = {"scores": {"races": []}}
        if version is not None:
            payload["bot_version"] = version
        (self.archive / "match.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    def test_other_version_is_refused(self) -> None:
        self._write_match("old")
        with self.assertRaisesRegex(run_match.MatchError, "do not belong"):
            panel.check_archive_versions(self.config, "new")

    def test_force_only_warns(self) -> None:
        self._write_match("old")
        messages: list[str] = []
        problems = panel.check_archive_versions(
            replace(self.config, force=True), "new", log=messages.append
        )
        self.assertEqual(len(problems), 1)
        self.assertTrue(any("--force" in item for item in messages))

    def test_same_version_is_allowed(self) -> None:
        self._write_match("same")
        self.assertEqual(panel.check_archive_versions(self.config, "same"), [])

    def test_archive_without_match_json_is_refused(self) -> None:
        (self.archive / "half-turn").mkdir()
        with self.assertRaisesRegex(run_match.MatchError, "without match.json"):
            panel.check_archive_versions(self.config, "new")


class BotVersionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_real_tree_is_stable_sha256(self) -> None:
        first = run_match.bot_version()
        second = run_match.bot_version()
        self.assertEqual(first, second)
        self.assertRegex(first, r"^[0-9a-f]{64}$")

    def test_content_and_path_both_matter(self) -> None:
        bot = self.root / "vgap_bot"
        bot.mkdir()
        (bot / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
        first = run_match.bot_version(self.root)
        (bot / "a.py").write_text("VALUE = 2\n", encoding="utf-8")
        second = run_match.bot_version(self.root)
        self.assertNotEqual(first, second)
        (bot / "a.py").rename(bot / "b.py")
        third = run_match.bot_version(self.root)
        self.assertNotEqual(second, third)

    def test_bytecode_is_ignored(self) -> None:
        bot = self.root / "vgap_bot"
        cache = bot / "__pycache__"
        cache.mkdir(parents=True)
        (bot / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
        first = run_match.bot_version(self.root)
        (cache / "a.cpython-312.pyc").write_bytes(b"junk")
        self.assertEqual(first, run_match.bot_version(self.root))

    def test_match_json_carries_the_version_without_changing_the_id(self) -> None:
        work = self.root / "work"
        config = run_match.MatchConfig(
            work_dir=work, out_dir=self.root / "out", turns=5
        )
        identifier = run_match.match_id(config)
        context = run_match.MatchContext(
            config=config,
            match_id=identifier,
            work=work,
            archive=self.root / "out" / identifier,
            game=work / "game",
            turns_dir=work / "turns",
            logs_dir=work / "logs",
            sandboxes=work / "sandboxes",
            state_path=work / "state.json",
            progress_path=work / "progress.json",
            fizz=self.root / "fizz.bin",
            client_template=None,
            vpa_dir=self.root / "vpa",
        )
        match = run_match.build_match_json(context, {"completed": 0}, [], finished=False)
        self.assertRegex(match["bot_version"], r"^[0-9a-f]{64}$")
        self.assertEqual(match["match_id"], identifier)
        self.assertEqual(match["match_id"], "s1-t5-romulus-r1-6-std")


class RunPanelTest(unittest.TestCase):
    """The runner orchestration with a fake series runner, no real match."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.version = {"value": "v-one"}

    def _fake_runner(self):
        from bots.arena.run_match import match_id

        def runner(match_config, retries, log):
            archive = Path(match_config.out_dir) / match_id(match_config)
            archive.mkdir(parents=True, exist_ok=True)
            (archive / "match.json").write_text(
                json.dumps(
                    {
                        "bot_version": self.version["value"],
                        "scores": {
                            "races": [
                                {"race": race, "total": 10 * race}
                                for race in match_config.bot_races
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            return 0

        return runner

    def _fake_probe(self, _archive: Path) -> dict:
        return {"probes": [probe(7.5)], "errors": []}

    def _config(self, label: str, baseline: Path | None = None) -> panel.PanelConfig:
        return panel.PanelConfig(
            label=label,
            seeds=(1, 2),
            turns=3,
            out=self.root / label,
            baseline=baseline,
            work_dir=self.root / "work",
            reports=False,
        )

    def test_run_panel_writes_documents_and_comparison(self) -> None:
        with mock.patch.object(
            panel, "bot_version", lambda: self.version["value"]
        ):
            first = panel.run_panel(
                self._config("baseline"),
                runner=self._fake_runner(),
                log=lambda _message: None,
                probe_fn=self._fake_probe,
            )
            self.assertEqual(first["label"], "baseline")
            self.assertEqual([item["seed"] for item in first["matches"]], [1, 2])
            self.assertEqual(
                first["matches"][0]["probes"]["dry_fleet_pct"]["value"], 7.5
            )
            self.assertTrue((self.root / "baseline" / panel.PANEL_JSON).exists())
            self.assertTrue((self.root / "baseline" / panel.SUMMARY_JSON).exists())

            self.version["value"] = "v-two"
            second = panel.run_panel(
                self._config("candidate", baseline=self.root / "baseline"),
                runner=self._fake_runner(),
                log=lambda _message: None,
                probe_fn=self._fake_probe,
            )
        self.assertEqual(second["label"], "candidate")
        self.assertTrue((self.root / "candidate" / panel.REPORT_JSON).exists())
        report = (self.root / "candidate" / panel.REPORT_MD).read_text(
            encoding="utf-8"
        )
        self.assertIn("baseline", report)
        self.assertIn("candidate", report)
        self.assertIn("self", report)

    def test_rerun_of_the_same_out_reuses_archives_with_a_warning(self) -> None:
        with mock.patch.object(
            panel, "bot_version", lambda: self.version["value"]
        ):
            panel.run_panel(
                self._config("repeat"),
                runner=self._fake_runner(),
                log=lambda _message: None,
                probe_fn=self._fake_probe,
            )
            again = panel.run_panel(
                self._config("repeat"),
                runner=self._fake_runner(),
                log=lambda _message: None,
                probe_fn=self._fake_probe,
            )
        self.assertTrue(again["warnings"])
        self.assertTrue(all(item["reused"] for item in again["matches"]))

    def test_same_version_baseline_is_refused(self) -> None:
        with mock.patch.object(
            panel, "bot_version", lambda: self.version["value"]
        ):
            panel.run_panel(
                self._config("base"),
                runner=self._fake_runner(),
                log=lambda _message: None,
                probe_fn=self._fake_probe,
            )
            with self.assertRaisesRegex(run_match.MatchError, "same bot_version"):
                panel.run_panel(
                    self._config("cand", baseline=self.root / "base"),
                    runner=self._fake_runner(),
                    log=lambda _message: None,
                    probe_fn=self._fake_probe,
                )


if __name__ == "__main__":
    unittest.main()
