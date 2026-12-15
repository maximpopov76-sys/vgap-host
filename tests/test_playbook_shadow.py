"""Tests for the Stage 3C playbook shadow wiring (``vgap_bot.playbook_shadow``).

Every RST is copied to a temporary directory first: shadow mode keeps its
state book next to the result file, so ``games/`` must stay clean.  The key
guarantee checked here is that shadow mode never changes the generated
orders and that ``off`` (the default) changes nothing at all.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_bot.cli import main
from vgap_bot.decisions import BOOKKEEPING_KIND, Decision
from vgap_bot.player import PlayerBot
from vgap_bot.playbook_shadow import (
    BUNDLE_ENV,
    CONTEXT_JSON_ENV,
    ESB_ENV,
    HOST_IS_PHOST_ENV,
    HOST_TYPE_ENV,
    MODE_ENV,
    default_bundle_path,
    normalize_mode,
    read_pconfig,
    resolve_bundle,
    resolve_context,
    resolve_mode,
)
from vgap_bot.rst import parse_rst, parse_rst_bytes
from vgap_bot.world import World

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"
PLAYBOOKS = (
    ROOT / "arena" / "analysis" / "strategy-sources" / "playbooks-v0.json"
)
STATE_GLOB = ".mp_player-playbook*"


def command_signature(commands) -> list[tuple[int, int, bytes]]:
    """What must not change: code, recipient and raw payload of every order."""
    return [
        (command.code, command.target_id, bytes(command.payload))
        for command in commands
    ]


def shadow_records(turn) -> list[Decision]:
    return [
        decision
        for decision in turn.decisions
        if decision.command.get("name") == "playbook-shadow"
    ]


def state_files(directory) -> list[Path]:
    return sorted(Path(directory).glob(STATE_GLOB))


def copy_rst(source: Path, directory: str | Path):
    """Parse a private copy of *source* so state books land in *directory*."""
    target = Path(directory) / source.name
    shutil.copyfile(source, target)
    return parse_rst(target)


def clean_env():
    """Patch out every playbook environment variable for one test."""
    return mock.patch.dict(
        "os.environ",
        {
            MODE_ENV: "",
            BUNDLE_ENV: "",
            CONTEXT_JSON_ENV: "",
            HOST_IS_PHOST_ENV: "",
            HOST_TYPE_ENV: "",
            ESB_ENV: "",
        },
        clear=False,
    )


# ---------------------------------------------------------------------------
# Mode and bundle resolution
# ---------------------------------------------------------------------------
class ResolutionTests(unittest.TestCase):
    def test_unknown_modes_mean_off(self):
        self.assertEqual(normalize_mode(None), "off")
        self.assertEqual(normalize_mode(""), "off")
        self.assertEqual(normalize_mode("banana"), "off")
        self.assertEqual(normalize_mode(" SHADOW "), "shadow")

    def test_argument_beats_environment(self):
        with mock.patch.dict(
            "os.environ", {MODE_ENV: "shadow"}, clear=False
        ):
            self.assertEqual(resolve_mode(), "shadow")
            self.assertEqual(resolve_mode("off"), "off")

    def test_unknown_environment_mode_is_off(self):
        with mock.patch.dict(
            "os.environ", {MODE_ENV: "enforce-ish"}, clear=False
        ):
            self.assertEqual(resolve_mode(), "off")

    def test_bundle_resolution(self):
        self.assertEqual(resolve_bundle(), default_bundle_path())
        self.assertTrue(default_bundle_path().is_file())
        with mock.patch.dict(
            "os.environ", {BUNDLE_ENV: "/tmp/from-env.json"}, clear=False
        ):
            self.assertEqual(
                resolve_bundle(), Path("/tmp/from-env.json")
            )
            self.assertEqual(
                resolve_bundle("other.json"), Path("other.json")
            )


# ---------------------------------------------------------------------------
# off: no bundle, no state book, no decision
# ---------------------------------------------------------------------------
class OffModeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)

    def test_off_is_the_default_and_changes_nothing(self):
        with clean_env():
            turn = PlayerBot(decisions_dir=None).plan(self.rst)
        self.assertIsNone(turn.playbook_shadow)
        self.assertEqual(shadow_records(turn), [])
        self.assertEqual(state_files(self.directory), [])

    def test_off_does_not_load_the_bundle(self):
        # A missing corpus would fail if it were loaded; off must ignore it.
        with mock.patch.dict(
            "os.environ",
            {MODE_ENV: "", BUNDLE_ENV: str(self.directory / "missing.json")},
            clear=False,
        ):
            turn = PlayerBot(decisions_dir=None).plan(self.rst)
        self.assertEqual(shadow_records(turn), [])
        self.assertEqual(state_files(self.directory), [])


# ---------------------------------------------------------------------------
# shadow on a real RST: orders unchanged, one traceable bookkeeping record
# ---------------------------------------------------------------------------
class ShadowModeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        with clean_env():
            self.off = PlayerBot(decisions_dir=None).plan(self.rst)
            self.on = PlayerBot(
                decisions_dir=None, playbook_mode="shadow"
            ).plan(self.rst)

    def record(self, turn=None) -> Decision:
        records = shadow_records(turn or self.on)
        self.assertEqual(len(records), 1)
        return records[0]

    def test_commands_are_identical(self):
        self.assertEqual(
            command_signature(self.on.commands),
            command_signature(self.off.commands),
        )

    def test_one_valid_bookkeeping_record(self):
        decision = self.record()
        decision.validate()
        self.assertEqual(decision.kind, BOOKKEEPING_KIND)
        self.assertEqual(
            decision.actor, {"kind": "empire", "id": self.on.world.player}
        )
        self.assertEqual(
            decision.command, {"code": 0, "name": "playbook-shadow"}
        )
        self.assertEqual(decision.turn, self.on.world.turn)
        self.assertEqual(decision.race, self.on.world.player)
        self.assertTrue(decision.rule_ref)
        for reference in decision.rule_ref:
            self.assertTrue(reference.startswith("bot:playbook"))
        self.assertTrue(decision.reason.startswith("shadow playbook:"))
        inputs = decision.inputs
        self.assertEqual(inputs["mode"], "shadow")
        self.assertIsNone(inputs["error"])
        self.assertTrue(inputs["fired"])
        self.assertTrue(inputs["unresolved"])
        for key in (
            "emitted_by",
            "policy",
            "targets",
            "object_targets",
            "conflicts",
            "counts",
        ):
            self.assertIn(key, inputs)
        self.assertEqual(
            inputs["fired"], sorted(inputs["fired"])
        )
        self.assertEqual(
            decision.rule_ref,
            [f"bot:playbook:{rule_id}" for rule_id in inputs["fired"]],
        )
        json.dumps(inputs)

    def test_object_targets_are_summarised_separately(self):
        decision = self.record()
        inputs = decision.inputs
        self.assertIn("object_targets", inputs)
        self.assertTrue(inputs["object_targets"])
        for object_key, records in inputs["object_targets"].items():
            self.assertIn(":", object_key)
            for record in records.values():
                self.assertEqual(
                    set(record), {"value", "winner", "emitted_by"}
                )
        self.assertGreater(inputs["counts"]["object_targets"], 0)
        self.assertGreater(inputs["counts"]["objects"], 0)
        # The global dp_mode winner is never one of the object-scoped rules.
        global_dp = inputs["targets"].get("defense.dp_mode") or {}
        self.assertNotIn(
            global_dp.get("winner"),
            {"PB-GEN-DEF-001", "PB-GEN-DEF-002"},
        )
        json.dumps(inputs)

    def test_turn_plan_keeps_the_payload(self):
        self.assertIsInstance(self.on.playbook_shadow, dict)
        self.assertEqual(self.on.playbook_shadow, self.record().inputs)
        json.dumps(self.on.playbook_shadow)
        self.assertIsNone(self.off.playbook_shadow)

    def test_state_book_is_written_next_to_the_rst(self):
        path = self.directory / f".mp_player-playbook-{self.on.world.player}.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["turn"], self.on.world.turn)
        self.assertTrue(data["rules"])

    def test_second_run_with_the_state_book_is_idempotent(self):
        path = self.directory / f".mp_player-playbook-{self.on.world.player}.json"
        first = json.loads(path.read_text(encoding="utf-8"))
        with clean_env():
            again = PlayerBot(
                decisions_dir=None, playbook_mode="shadow"
            ).plan(self.rst)
        second = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(second["turn"], first["turn"])
        self.assertEqual(second["rules"], first["rules"])
        self.assertEqual(
            self.record(again).inputs["fired"],
            self.record().inputs["fired"],
        )
        self.assertEqual(
            self.record(again).inputs["counts"],
            self.record().inputs["counts"],
        )

    def test_external_context_values_resolve_features(self):
        with clean_env():
            turn = PlayerBot(
                decisions_dir=None,
                playbook_mode="shadow",
                playbook_context={"host_is_phost": True, "esb": 0},
            ).plan(self.rst)
        decision = self.record(turn)
        missing = {
            name
            for names in decision.inputs["unresolved"].values()
            for name in names
        }
        self.assertNotIn("host_is_phost", missing)
        self.assertNotIn("esb", missing)

    def test_a_pathless_rst_writes_no_state(self):
        rst = parse_rst_bytes((G1 / "player1.rst").read_bytes())
        self.assertIsNone(rst.path)
        with clean_env():
            turn = PlayerBot(
                decisions_dir=None, playbook_mode="shadow"
            ).plan(rst)
        decision = self.record(turn)
        self.assertIsNone(decision.inputs["state_path"])
        self.assertIsNotNone(turn.playbook_shadow)


# ---------------------------------------------------------------------------
# External context: pconfig.src, environment variables, explicit values
# ---------------------------------------------------------------------------
class ExternalContextTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)

    def test_read_pconfig_detects_phost_and_esb(self):
        values = read_pconfig(G1 / "pconfig.src")
        self.assertEqual(values["host_is_phost"], True)
        self.assertEqual(values["esb"], 20)

    def test_read_pconfig_handles_host_and_disabled_esb(self):
        path = self.directory / "pconfig.src"
        path.write_text(
            "% HOST\nAllowEngineShieldBonus = No\n"
            "EngineShieldBonusRate = 50\n",
            encoding="utf-8",
        )
        values = read_pconfig(path)
        self.assertEqual(values["host_is_phost"], False)
        self.assertEqual(values["esb"], 0)

    def test_read_pconfig_missing_or_ambiguous_is_empty(self):
        self.assertEqual(read_pconfig(self.directory / "missing.src"), {})
        path = self.directory / "pconfig.src"
        path.write_text("BeamHitBonus = 12\n", encoding="utf-8")
        self.assertEqual(read_pconfig(path), {})

    def test_resolve_context_precedence(self):
        rst = copy_rst(G1 / "player1.rst", self.directory)
        shutil.copyfile(G1 / "pconfig.src", self.directory / "pconfig.src")
        context_json = self.directory / "context.json"
        context_json.write_text(
            json.dumps(
                {
                    "base_idle_turns": {"1": 3},
                    "own_minefield_near_path": {"7": True},
                    "esb": 75,
                }
            ),
            encoding="utf-8",
        )
        world = World.from_rst(rst)
        with clean_env(), mock.patch.dict(
            "os.environ",
            {
                CONTEXT_JSON_ENV: str(context_json),
                HOST_TYPE_ENV: "host",
                ESB_ENV: "10",
            },
            clear=False,
        ):
            values = resolve_context(world, {"esb": 0})
        self.assertIs(values["host_is_phost"], False)
        self.assertEqual(values["esb"], 0)
        self.assertEqual(values["base_idle_turns"], {"1": 3})
        self.assertEqual(values["own_minefield_near_path"], {"7": True})
        with clean_env():
            auto = resolve_context(world)
        self.assertEqual(auto["host_is_phost"], True)
        self.assertEqual(auto["esb"], 20)

    def test_shadow_reads_pconfig_next_to_rst(self):
        rst = copy_rst(G1 / "player1.rst", self.directory)
        shutil.copyfile(G1 / "pconfig.src", self.directory / "pconfig.src")
        with clean_env():
            turn = PlayerBot(
                decisions_dir=None, playbook_mode="shadow"
            ).plan(rst)
        decision = shadow_records(turn)[0]
        missing = {
            name
            for names in decision.inputs["unresolved"].values()
            for name in names
        }
        self.assertNotIn("host_is_phost", missing)
        self.assertNotIn("esb", missing)
        self.assertEqual(decision.inputs["error"], None)
        json.dumps(decision.inputs)


# ---------------------------------------------------------------------------
# Errors in the experimental layer never stop the turn
# ---------------------------------------------------------------------------
class ShadowErrorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        with clean_env():
            self.off = PlayerBot(decisions_dir=None).plan(self.rst)

    def shadow(self, bundle):
        with clean_env():
            return PlayerBot(
                decisions_dir=None,
                playbook_mode="shadow",
                playbook_bundle=bundle,
            ).plan(self.rst)

    def assert_error(self, turn) -> Decision:
        records = shadow_records(turn)
        self.assertEqual(len(records), 1)
        decision = records[0]
        decision.validate()
        self.assertEqual(decision.rule_ref, ["bot:playbook-shadow-error"])
        self.assertTrue(decision.reason.startswith("shadow playbook error:"))
        self.assertTrue(decision.inputs["error"])
        self.assertEqual(decision.inputs["fired"], [])
        self.assertEqual(
            command_signature(turn.commands),
            command_signature(self.off.commands),
        )
        json.dumps(decision.inputs)
        return decision

    def test_missing_bundle_is_logged_not_raised(self):
        turn = self.shadow(self.directory / "missing.json")
        self.assert_error(turn)
        self.assertEqual(state_files(self.directory), [])

    def test_broken_json_is_logged_not_raised(self):
        broken = self.directory / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        self.assert_error(self.shadow(broken))


# ---------------------------------------------------------------------------
# Environment variables and their priority
# ---------------------------------------------------------------------------
class ShadowEnvTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)

    def plan(self, **kwargs):
        return PlayerBot(decisions_dir=None, **kwargs).plan(self.rst)

    def test_env_enables_shadow(self):
        with mock.patch.dict(
            "os.environ", {MODE_ENV: "shadow"}, clear=False
        ):
            turn = self.plan()
        self.assertEqual(len(shadow_records(turn)), 1)
        self.assertIsNotNone(turn.playbook_shadow)

    def test_argument_off_wins_over_env(self):
        with mock.patch.dict(
            "os.environ", {MODE_ENV: "shadow"}, clear=False
        ):
            turn = self.plan(playbook_mode="off")
        self.assertEqual(shadow_records(turn), [])
        self.assertEqual(state_files(self.directory), [])

    def test_unknown_env_mode_is_off(self):
        with mock.patch.dict(
            "os.environ", {MODE_ENV: "enforce-ish"}, clear=False
        ):
            turn = self.plan()
        self.assertEqual(shadow_records(turn), [])

    def test_bundle_env_and_argument_priority(self):
        broken = self.directory / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        with mock.patch.dict(
            "os.environ",
            {MODE_ENV: "shadow", BUNDLE_ENV: str(broken)},
            clear=False,
        ):
            failed = self.plan()
            rescued = self.plan(playbook_bundle=PLAYBOOKS)
        self.assertEqual(
            shadow_records(failed)[0].rule_ref,
            ["bot:playbook-shadow-error"],
        )
        self.assertTrue(shadow_records(rescued)[0].rule_ref[0].startswith(
            "bot:playbook:"
        ))


# ---------------------------------------------------------------------------
# General + race playbooks are merged on a real race
# ---------------------------------------------------------------------------
class ShadowRaceMergeTests(unittest.TestCase):
    def test_general_only_race_still_evaluates(self):
        with tempfile.TemporaryDirectory() as tmp:
            rst = copy_rst(G1 / "player2.rst", tmp)
            with clean_env():
                off = PlayerBot(decisions_dir=None).plan(rst)
                on = PlayerBot(
                    decisions_dir=None, playbook_mode="shadow"
                ).plan(rst)
            self.assertEqual(
                command_signature(on.commands),
                command_signature(off.commands),
            )
            records = shadow_records(on)
            self.assertEqual(len(records), 1)
            decision = records[0]
            decision.validate()
            self.assertEqual(decision.inputs["playbooks"], ["gen-early-econ-v0"])
            self.assertTrue(decision.inputs["fired"])
            self.assertTrue(
                all(
                    rule_id.startswith("PB-GEN-")
                    for rule_id in decision.inputs["fired"]
                )
            )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)

    def play(self, name: str, *extra: str) -> tuple[Path, Path, int]:
        game = self.directory / name
        game.mkdir()
        rst = game / "player1.rst"
        shutil.copyfile(G1 / "player1.rst", rst)
        trn = game / "player1.trn"
        logs = game / "logs"
        code = main(
            [
                "play",
                str(rst),
                str(trn),
                "--decisions-dir",
                str(logs),
                *extra,
            ]
        )
        return rst, logs, code

    def records(self, logs: Path) -> list[dict]:
        files = sorted(logs.glob("**/*.jsonl"))
        self.assertTrue(files)
        return [
            json.loads(line)
            for path in files
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_play_with_shadow_mode(self):
        with clean_env():
            rst, logs, code = self.play(
                "shadow",
                "--playbook-mode",
                "shadow",
                "--playbook-bundle",
                str(PLAYBOOKS),
            )
        self.assertEqual(code, 0)
        self.assertTrue(rst.with_suffix(".trn").is_file())
        self.assertTrue(
            (rst.parent / ".mp_player-playbook-1.json").is_file()
        )
        shadow = [
            record
            for record in self.records(logs)
            if record["command"]["name"] == "playbook-shadow"
        ]
        self.assertEqual(len(shadow), 1)
        decision = Decision(**shadow[0])
        decision.validate()
        self.assertEqual(decision.kind, BOOKKEEPING_KIND)

    def test_play_without_the_flag_stays_off(self):
        with clean_env():
            rst, logs, code = self.play("off")
        self.assertEqual(code, 0)
        self.assertFalse(
            (rst.parent / ".mp_player-playbook-1.json").exists()
        )
        self.assertEqual(
            [
                record
                for record in self.records(logs)
                if record["command"]["name"] == "playbook-shadow"
            ],
            [],
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
