"""Tests for the rollout-mode metadata in match.json / panel.json (R9).

A baseline and a candidate of an A/B panel can share seeds, races and even
bot_version; without the ``modes`` snapshot their archives are impossible to
tell apart.  These tests keep the snapshot JSON-safe, deterministic and
backward compatible with archives written before the field existed.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bots.arena import run_match as arena
from bots.arena import run_panel as panel

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIZZ = FIXTURES / "FIZZ.BIN"
EMPTY = {key: "" for key in arena.MODE_FIELDS}
ENFORCE_ENV = {
    "VGAP_INTENT_MODE": "ENFORCE",
    "VGAP_PLAYBOOK_MODE": "enforce",
    "VGAP_PLAYBOOK_BUNDLE": "/tmp/strategy/playbooks-v0.json",
    "VGAP_PLAYBOOK_TARGETS": "fleet.roles.scout, economy.tax_policy",
    "VGAP_PLAYBOOK_RULES": "PB-GEN-LOG-003;PB-GEN-DEF-*",
}
ENFORCE_MODES = {
    "intent": "enforce",
    "playbook": "enforce",
    "playbook_bundle": "playbooks-v0.json",
    "playbook_targets": "economy.tax_policy,fleet.roles.scout",
    "playbook_rules": "PB-GEN-DEF-*,PB-GEN-LOG-003",
}


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def context(self) -> arena.MatchContext:
        work = self.tmp / "work"
        return arena.MatchContext(
            config=arena.MatchConfig(
                work_dir=work, out_dir=self.tmp / "out", turns=3
            ),
            match_id="m",
            work=work,
            archive=self.tmp / "out" / "m",
            game=work / "game",
            turns_dir=work / "turns",
            logs_dir=work / "logs",
            sandboxes=work / "sandboxes",
            state_path=work / "state.json",
            progress_path=work / "progress.json",
            fizz=FIZZ,
            client_template=None,
            vpa_dir=self.tmp / "vpa",
        )


class ModeSnapshotTests(unittest.TestCase):
    def test_unset_variables_are_empty_strings(self) -> None:
        self.assertEqual(arena.collect_modes({}), EMPTY)
        self.assertEqual(list(arena.collect_modes({})), list(arena.MODE_FIELDS))

    def test_values_are_normalized_and_json_safe(self) -> None:
        snapshot = arena.collect_modes(ENFORCE_ENV)
        self.assertEqual(snapshot, ENFORCE_MODES)
        self.assertTrue(all(isinstance(value, str) for value in snapshot.values()))
        json.dumps(snapshot)

    def test_target_and_rule_order_does_not_matter(self) -> None:
        first = arena.collect_modes(
            {"VGAP_PLAYBOOK_TARGETS": "b,a", "VGAP_PLAYBOOK_RULES": "R2,R1"}
        )
        second = arena.collect_modes(
            {"VGAP_PLAYBOOK_TARGETS": "a;b; a", "VGAP_PLAYBOOK_RULES": "R1;R2"}
        )
        self.assertEqual(first, second)

    def test_read_modes_of_an_old_document_is_empty(self) -> None:
        for document in ({}, None, {"modes": "junk"}, {"modes": []}):
            with self.subTest(document=document):
                self.assertEqual(arena.read_modes(document), EMPTY)

    def test_read_modes_fills_missing_keys_and_stringifies(self) -> None:
        result = arena.read_modes(
            {"modes": {"intent": None, "playbook": 5, "unknown": "x"}}
        )
        self.assertEqual(result["intent"], "")
        self.assertEqual(result["playbook"], "5")
        self.assertEqual(result["playbook_bundle"], "")
        self.assertEqual(len(result), len(arena.MODE_FIELDS))


class MatchJsonModesTests(TempDirTest):
    def test_env_is_recorded_in_match_json(self) -> None:
        with mock.patch.dict(os.environ, ENFORCE_ENV, clear=False):
            context = self.context()
            match = arena.build_match_json(
                context, arena.new_state(context), [], finished=False
            )
        self.assertEqual(match["modes"], ENFORCE_MODES)
        path = self.tmp / "match.json"
        arena.write_json(path, match)
        self.assertEqual(arena.read_json(path)["modes"], ENFORCE_MODES)

    def test_context_freezes_modes_when_env_changes_later(self) -> None:
        with mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": "enforce"}):
            context = self.context()
        with mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": "off"}):
            match = arena.build_match_json(
                context, arena.new_state(context), [], finished=False
            )
        self.assertEqual(match["modes"]["intent"], "enforce")

    def test_default_modes_are_empty(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            context = self.context()
            match = arena.build_match_json(
                context, arena.new_state(context), [], finished=False
            )
        self.assertEqual(match["modes"], EMPTY)
        self.assertIn("off", arena.build_report(context, match))

    def test_report_shows_the_recorded_modes(self) -> None:
        with mock.patch.dict(os.environ, ENFORCE_ENV, clear=False):
            context = self.context()
            match = arena.build_match_json(
                context, arena.new_state(context), [], finished=False
            )
        report = arena.build_report(context, match)
        self.assertIn("playbooks-v0.json", report)
        self.assertIn("fleet.roles.scout", report)


class PanelJsonModesTests(TempDirTest):
    def test_build_panel_records_both_panel_and_match_modes(self) -> None:
        config = panel.PanelConfig(label="p", seeds=(1, 2), out=self.tmp / "out")
        archives = config.matches_dir()
        old = archives / "m1"
        old.mkdir(parents=True)
        (old / "match.json").write_text(
            json.dumps({"bot_version": "v1", "scores": {"races": []}}),
            encoding="utf-8",
        )
        new = archives / "m2"
        new.mkdir(parents=True)
        (new / "match.json").write_text(
            json.dumps(
                {
                    "bot_version": "v1",
                    "modes": ENFORCE_MODES,
                    "scores": {"races": []},
                }
            ),
            encoding="utf-8",
        )
        summary = {
            "matches": [
                {"seed": 1, "match_id": "m1"},
                {"seed": 2, "match_id": "m2"},
            ]
        }
        document = panel.build_panel(
            config,
            summary,
            bot_version_value="v1",
            modes=ENFORCE_MODES,
            probe_fn=lambda _archive: {"probes": [], "errors": []},
        )
        self.assertEqual(document["modes"], ENFORCE_MODES)
        self.assertEqual(document["matches"][0]["modes"], EMPTY)
        self.assertEqual(document["matches"][1]["modes"], ENFORCE_MODES)
        arena.write_json(self.tmp / "panel.json", document)
        self.assertEqual(arena.read_json(self.tmp / "panel.json")["modes"], ENFORCE_MODES)

    def test_run_panel_writes_the_env_snapshot(self) -> None:
        version = {"value": "v-one"}

        def fake_runner(match_config, retries, log):
            from bots.arena.run_match import match_id

            archive = Path(match_config.out_dir) / match_id(match_config)
            archive.mkdir(parents=True, exist_ok=True)
            (archive / "match.json").write_text(
                json.dumps(
                    {
                        "bot_version": version["value"],
                        "modes": ENFORCE_MODES,
                        "scores": {"races": []},
                    }
                ),
                encoding="utf-8",
            )
            return 0

        def fake_probe(_archive: Path) -> dict:
            return {"probes": [], "errors": []}

        config = panel.PanelConfig(
            label="p",
            seeds=(1,),
            out=self.tmp / "out",
            work_dir=self.tmp / "work",
            reports=False,
        )
        with mock.patch.object(panel, "bot_version", lambda: version["value"]):
            with mock.patch.dict(os.environ, ENFORCE_ENV, clear=False):
                document = panel.run_panel(
                    config,
                    runner=fake_runner,
                    log=lambda _message: None,
                    probe_fn=fake_probe,
                )
        saved = arena.read_json(self.tmp / "out" / "panel.json")
        self.assertEqual(document["modes"], ENFORCE_MODES)
        self.assertEqual(saved["modes"], ENFORCE_MODES)


class CompareModesTests(unittest.TestCase):
    def doc(self, label: str, version: str, modes: dict | None) -> dict:
        document = {
            "label": label,
            "bot_version": version,
            "seeds": [1],
            "mode": dict(panel.CYCLE_MODE),
            "matches": [
                {
                    "seed": 1,
                    "match_id": "m1",
                    "mp": 10,
                    "opponent": 5,
                    "delta": 5,
                    "races": {},
                    "probes": {},
                }
            ],
        }
        if modes is not None:
            document["modes"] = modes
            document["matches"][0]["modes"] = modes
        return document

    def test_off_vs_enforce_is_reported_not_guarded(self) -> None:
        baseline = self.doc("base", "aaa", EMPTY)
        candidate = self.doc("cand", "bbb", ENFORCE_MODES)
        result = panel.compare_panels(baseline, candidate)
        self.assertEqual(result["modes"]["baseline"], EMPTY)
        self.assertEqual(result["modes"]["candidate"], ENFORCE_MODES)
        self.assertFalse(result["modes"]["same"])
        self.assertTrue(any("playbook" in item for item in result["warnings"]))
        text = panel.render_panel_report(result)
        self.assertIn("enforce", text)
        self.assertIn("fleet.roles.scout", text)

    def test_old_panels_without_modes_compare_and_render(self) -> None:
        result = panel.compare_panels(
            self.doc("base", "aaa", None), self.doc("cand", "bbb", None)
        )
        self.assertEqual(result["modes"]["baseline"], EMPTY)
        self.assertEqual(result["modes"]["candidate"], EMPTY)
        self.assertTrue(result["modes"]["same"])
        self.assertIn("off", panel.render_panel_report(result))


if __name__ == "__main__":
    unittest.main()
