"""Golden StrategyPlaybook v1-draft shadow summary of the s6004 archive.

The fixture ``arena/golden/playbook-shadow-v1-s6004-r1-t1-5`` pins the
normalized shadow payload of race 1, turns 1-5 with the v1 draft bundle
(``playbooks-v1-draft.json``): fired rules, unresolved features, conflicts,
policy/targets winners and counts.  It runs the real replay (five bot
processes, ~3 s) twice and checks that both runs agree, which also proves
the summary is deterministic.  The archive-backed test is skipped when the
match archive is absent.  The v0 fixture in ``tests.test_playbook_golden``
is unchanged and keeps pinning the v0 bundle.

Refresh the expectations after an intended change::

    VGAP_PLAYBOOK_V1_GOLDEN_UPDATE=1 PYTHONPATH=. .venv/bin/python -m unittest \\
        tests.test_playbook_v1_golden -q
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bots.tools import bot_replay
from bots.tools import playbook_shadow_report as shadow_report

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "arena/golden/playbook-shadow-v1-s6004-r1-t1-5"
MATCH = ROOT / "arena/matches/s6004-t50-self-r1-11-std"
BUNDLE = ROOT / "arena/analysis/strategy-sources/playbooks-v1-draft.json"
HAVE_ARCHIVE = (MATCH / "turns.tar.gz").is_file()
UPDATE = os.environ.get("VGAP_PLAYBOOK_V1_GOLDEN_UPDATE") == "1"

#: The playbook context is pinned so a shell variable cannot leak into the
#: golden; pconfig.src from the archive still provides host_is_phost/esb.
ENV = {
    "VGAP_PLAYBOOK_MODE": "shadow",
    "VGAP_PLAYBOOK_BUNDLE": str(BUNDLE),
    "VGAP_PLAYBOOK_CONTEXT_JSON": "",
    "VGAP_PLAYBOOK_HOST_IS_PHOST": "",
    "VGAP_PLAYBOOK_HOST_TYPE": "",
    "VGAP_PLAYBOOK_ESB": "",
}

#: New v1 rules that fire for race 1 (Fed) on turns 1-5 of the archive.
NEW_RULES_RACE1 = {
    "PB-GEN-ECO-101",
    "PB-GEN-EXP-101",
    "PB-GEN-NAT-102",
    "PB-GEN-NAT-103",
}

#: Race playbooks that must not fire for race 1 (playbook is race-scoped).
FOREIGN_RACE_PREFIXES = ("PB-BRG-", "PB-CRY-", "PB-ROB-", "PB-EMP-")


def load_manifest() -> dict:
    return json.loads((GOLDEN / "manifest.json").read_text(encoding="utf-8"))


def load_expected() -> dict:
    return json.loads((GOLDEN / "expected.json").read_text(encoding="utf-8"))


def golden_turns(report: dict) -> list[dict]:
    """The stable part of the report: no paths, state books or timestamps."""
    return [
        {
            "turn": entry["turn"],
            "race": entry["race"],
            "fired": entry["fired"]["unique"],
            "unresolved": entry["unresolved"],
            "conflicts": entry["conflicts"],
            "policy": entry["policy"],
            "targets": {
                name: {
                    "value": record.get("value"),
                    "winner": record.get("winner"),
                }
                for name, record in entry["targets"].items()
            },
            "object_targets": {
                object_key: {
                    target: {
                        "value": record.get("value"),
                        "winner": record.get("winner"),
                    }
                    for target, record in records.items()
                }
                for object_key, records in entry["object_targets"].items()
            },
            "counts": entry["counts"],
            "errors": entry["errors"],
        }
        for entry in report["turns"]
    ]


def run_shadow_replay(out: Path, scratch: Path):
    """Replay turns 1-5 of race 1 with the v1 shadow playbook enabled."""
    with mock.patch.dict(os.environ, ENV, clear=False):
        return bot_replay.replay_match(
            MATCH,
            races=[1],
            from_turn=1,
            to_turn=5,
            warmup=True,
            out=out,
            scratch=scratch,
            intent_mode="off",
            timeout=120,
            log=lambda message: None,
        )


def shadow_summary(out: Path) -> list[dict]:
    return golden_turns(shadow_report.report_from_paths([out]))


class FixtureTests(unittest.TestCase):
    """Checks that need no archive."""

    def test_manifest_describes_the_shadow_run(self):
        manifest = load_manifest()
        self.assertEqual(manifest["format"], 1)
        self.assertEqual(manifest["name"], "playbook-shadow-v1-s6004-r1-t1-5")
        self.assertEqual(manifest["playbook_mode"], "shadow")
        self.assertEqual(manifest["race"], [1])
        self.assertEqual((manifest["from_turn"], manifest["to_turn"]), (1, 5))
        self.assertTrue(manifest["warmup"])
        self.assertEqual(
            manifest["playbook_bundle"],
            "arena/analysis/strategy-sources/playbooks-v1-draft.json",
        )
        self.assertTrue((ROOT / manifest["playbook_bundle"]).is_file())

    def test_expected_is_normalized_and_complete(self):
        if UPDATE:
            self.skipTest("expected.json is being refreshed")
        expected = load_expected()
        self.assertEqual(
            [turn["turn"] for turn in expected["turns"]], [1, 2, 3, 4, 5]
        )
        text = json.dumps(expected["turns"], sort_keys=True)
        for forbidden in ("/home/", "state_path", "timestamp", "bundle"):
            self.assertNotIn(forbidden, text)
        fired_all: set[str] = set()
        for turn in expected["turns"]:
            self.assertEqual(turn["race"], 1)
            self.assertEqual(turn["fired"], sorted(set(turn["fired"])))
            self.assertTrue(turn["fired"])
            self.assertEqual(turn["errors"], [])
            self.assertIn("counts", turn)
            self.assertIn("targets", turn)
            fired_all.update(turn["fired"])
        # The v1-only rules reachable for race 1 are pinned by the fixture.
        self.assertTrue(NEW_RULES_RACE1 <= fired_all)
        # Race-scoped v1 playbooks (Borg/Crystal/Robot/Empire) stay out.
        for rule in fired_all:
            self.assertFalse(
                rule.startswith(FOREIGN_RACE_PREFIXES),
                f"foreign race rule in race-1 golden: {rule}",
            )


class GoldenShadowTests(unittest.TestCase):
    @unittest.skipUnless(HAVE_ARCHIVE, "s6004 arena archive not available")
    def test_shadow_summary_is_expected_and_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = run_shadow_replay(root / "a", root)
            second = run_shadow_replay(root / "b", root)
            first_turns = shadow_summary(root / "a")
            second_turns = shadow_summary(root / "b")
        # Two independent replays agree: the summary has no volatile data.
        self.assertEqual(first_turns, second_turns)
        if UPDATE:
            expected = load_expected()
            expected["turns"] = first_turns
            (GOLDEN / "expected.json").write_text(
                json.dumps(expected, ensure_ascii=False, sort_keys=True, indent=2)
                + "\n",
                encoding="utf-8",
            )
            return
        self.assertEqual(first_turns, load_expected()["turns"])
        # Shadow logs but never changes orders: the TRN streams are equal.
        self.assertEqual(
            [record["commands_sha256"] for record in first.meta["turn_records"]],
            [record["commands_sha256"] for record in second.meta["turn_records"]],
        )
        self.assertEqual(first.meta["errors"], [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
