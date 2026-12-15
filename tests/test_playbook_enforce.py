"""Tests for the Stage 4A playbook enforce gate (``vgap_bot.playbook_enforce``).

Every RST is copied to a temporary directory first: enforce mode keeps its
state book next to the result file, so ``games/`` must stay clean.  The key
guarantees checked here are that ``off``/``shadow`` are unchanged, that only
whitelisted targets are applied, and that a broken corpus falls back to the
off commands.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_bot.cli import build_parser, main
from vgap_bot.decisions import BOOKKEEPING_KIND, Decision
from vgap_bot.economy import EconomySettings, plan_economy
from vgap_bot.military import MilitarySettings
from vgap_bot.player import PlayerBot
from vgap_bot.model import Planet, RstFile, Ship
from vgap_bot.playbook import load_playbooks
from vgap_bot.playbook_enforce import (
    OBJECT_WHITELIST,
    RULES_ENV,
    SHIP_WHITELIST,
    ROLE_PREFIX,
    TARGETS_ENV,
    WHITELIST,
    _filter_bundle_by_rules,
    apply_object_policy,
    apply_policy,
    apply_ship_policy,
    resolve_allowed_rules,
    resolve_allowed_targets,
    run_enforce,
    run_enforce_post_plan,
)
from vgap_bot.military import (
    PLANET_CARGO_N,
    ShipTask,
    apply_ship_fuel_policies,
    fuel_tank,
    fuel_usage,
)
from vgap_bot.world import GameMap, WorldPlanet, WorldShip
from vgap_bot.playbook_shadow import (
    MODE_ENV,
    MODES,
    normalize_mode,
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
    """What must not change on errors: code, recipient and raw payload."""
    return [
        (command.code, command.target_id, bytes(command.payload))
        for command in commands
    ]


def enforce_records(turn) -> list[Decision]:
    return [
        decision
        for decision in turn.decisions
        if decision.command.get("name") == "playbook-enforce"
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
    """Patch out the playbook mode/target/rule variables for one test."""
    return mock.patch.dict(
        "os.environ",
        {MODE_ENV: "", TARGETS_ENV: "", RULES_ENV: ""},
        clear=False,
    )


def synthetic_ship_world(
    *, ship_id: int = 10, eleN: int = 0, hull: int = 17, surface: int = 5000
):
    planet = WorldPlanet(
        planet=Planet(Id=5, pNum=1, Nmined=surface, Nground=0)
    )
    ship = Ship(
        ID=ship_id,
        pNum=1,
        hull=hull,
        eng=1,
        xShip=100,
        yShip=100,
        eleN=eleN,
    )
    return World(
        player=1,
        turn=1,
        rst=RstFile(),
        planets={5: planet},
        ships={ship_id: WorldShip(ship)},
        map=GameMap(),
    )


def synthetic_fuel_task(
    *, ship_id: int = 10, float_fuel: int = 60, surface_left: int = 4940
):
    return ShipTask(
        ship_id=ship_id,
        role="scout",
        mission=1,
        waypoint=(150, 100),
        target_id=5,
        enemy=0,
        speed=7,
        reason="test move",
        load={0x0B: float_fuel},
        planet_load={PLANET_CARGO_N: surface_left},
        load_planet=5,
    )


# ---------------------------------------------------------------------------
# Mode resolution: enforce is opt-in and unknown values stay off
# ---------------------------------------------------------------------------
class ResolutionTests(unittest.TestCase):
    def test_enforce_is_a_known_mode(self):
        self.assertIn("enforce", MODES)
        self.assertEqual(normalize_mode("enforce"), "enforce")
        self.assertEqual(normalize_mode(" ENFORCE "), "enforce")
        self.assertEqual(normalize_mode("banana"), "off")

    def test_argument_beats_environment(self):
        with mock.patch.dict(
            "os.environ", {MODE_ENV: "enforce"}, clear=False
        ):
            self.assertEqual(resolve_mode(), "enforce")
            self.assertEqual(resolve_mode("off"), "off")
            self.assertEqual(resolve_mode("shadow"), "shadow")

    def test_run_enforce_ignores_other_modes(self):
        world = mock.Mock()
        self.assertIsNone(run_enforce(world, mode="off"))
        self.assertIsNone(run_enforce(world, mode="shadow"))

    def test_cli_accepts_enforce(self):
        parser = build_parser()
        args = parser.parse_args(
            ["play", "a.rst", "b.trn", "--playbook-mode", "enforce"]
        )
        self.assertEqual(args.playbook_mode, "enforce")
        default = parser.parse_args(["play", "a.rst", "b.trn"])
        self.assertIsNone(default.playbook_mode)

    def test_cli_accepts_playbook_rules(self):
        parser = build_parser()
        args = parser.parse_args(
            [
                "play",
                "a.rst",
                "b.trn",
                "--playbook-rules",
                "PB-GEN-LOG-003,PB-GEN-DEF-*",
            ]
        )
        self.assertEqual(
            args.playbook_rules, "PB-GEN-LOG-003,PB-GEN-DEF-*"
        )
        default = parser.parse_args(["play", "a.rst", "b.trn"])
        self.assertIsNone(default.playbook_rules)


# ---------------------------------------------------------------------------
# No cross-talk: each mode runs only its own layer
# ---------------------------------------------------------------------------
class NoCrossTalkTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)

    def test_off_runs_neither_layer(self):
        with clean_env():
            turn = PlayerBot(decisions_dir=None).plan(self.rst)
        self.assertIsNone(turn.playbook_shadow)
        self.assertIsNone(turn.playbook_enforce)
        self.assertEqual(state_files(self.directory), [])

    def test_shadow_runs_only_shadow(self):
        with clean_env():
            turn = PlayerBot(
                decisions_dir=None, playbook_mode="shadow"
            ).plan(self.rst)
        self.assertIsNotNone(turn.playbook_shadow)
        self.assertIsNone(turn.playbook_enforce)
        self.assertEqual(enforce_records(turn), [])

    def test_enforce_runs_only_enforce(self):
        with clean_env():
            turn = PlayerBot(
                decisions_dir=None, playbook_mode="enforce"
            ).plan(self.rst)
        self.assertIsNone(turn.playbook_shadow)
        self.assertIsNotNone(turn.playbook_enforce)
        self.assertEqual(shadow_records(turn), [])


# ---------------------------------------------------------------------------
# Enforce on a real RST: payload, whitelist, one bookkeeping record
# ---------------------------------------------------------------------------
class EnforceOnRealRstTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        with clean_env():
            self.off = PlayerBot(decisions_dir=None).plan(self.rst)
        self.bot = PlayerBot(decisions_dir=None, playbook_mode="enforce")
        self.before = (
            self.bot.settings,
            self.bot.military_settings,
            dict(self.bot.military_settings.role_bias),
        )
        with clean_env():
            self.turn = self.bot.plan(self.rst)

    def record(self) -> Decision:
        records = enforce_records(self.turn)
        self.assertEqual(len(records), 1)
        return records[0]

    def test_payload_is_json_and_has_no_error(self):
        payload = self.turn.playbook_enforce
        self.assertIsInstance(payload, dict)
        json.dumps(payload)
        self.assertIsNone(payload["error"])
        self.assertEqual(payload["mode"], "enforce")
        self.assertTrue(payload["fired"])
        for key in (
            "bundle",
            "state_path",
            "emitted_by",
            "policy",
            "targets",
            "applied",
            "skipped",
            "applied_object",
            "skipped_object",
            "applied_ship",
            "skipped_ship",
            "post_plan_error",
            "rules_filter",
            "rules_allowed",
            "rules_skipped",
            "conflicts",
            "unresolved",
            "counts",
        ):
            self.assertIn(key, payload)
        self.assertIsNone(payload["post_plan_error"])

    def test_applied_targets_are_whitelisted(self):
        payload = self.turn.playbook_enforce
        self.assertTrue(payload["applied"])
        for target, change in payload["applied"].items():
            self.assertTrue(
                target in WHITELIST or target.startswith(ROLE_PREFIX), target
            )
            self.assertEqual(
                set(change),
                {"old", "new", "changed", "winner", "emitted_by"},
            )
            self.assertTrue(change["winner"])
            self.assertEqual(
                change["changed"], change["old"] != change["new"]
            )
        self.assertIn("fleet.doctrine", payload["applied"])
        self.assertIn("logistics.dry_streak_limit", payload["applied"])
        self.assertIn("fleet.roles.minelayer", payload["applied"])
        # PB-GEN-ECO-004 sets the native tax cap on G1.
        self.assertIn("economy.native_tax_target", payload["applied"])
        self.assertEqual(
            payload["applied"]["economy.native_tax_target"]["new"], 6
        )
        # Targets without a settings field are recorded with a reason.
        self.assertIn("defense.dp_mode", payload["skipped"])
        for reason in payload["skipped"].values():
            self.assertTrue(reason)

    def test_one_valid_bookkeeping_record(self):
        decision = self.record()
        decision.validate()
        self.assertEqual(decision.kind, BOOKKEEPING_KIND)
        self.assertEqual(
            decision.actor, {"kind": "empire", "id": self.turn.world.player}
        )
        self.assertEqual(
            decision.command, {"code": 0, "name": "playbook-enforce"}
        )
        self.assertEqual(decision.turn, self.turn.world.turn)
        self.assertEqual(decision.race, self.turn.world.player)
        self.assertTrue(decision.reason.startswith("enforce playbook:"))
        self.assertEqual(
            decision.rule_ref,
            [
                f"bot:playbook:{rule_id}"
                for rule_id in self.turn.playbook_enforce["fired"]
            ],
        )
        self.assertEqual(decision.inputs, self.turn.playbook_enforce)

    def test_settings_are_not_mutated(self):
        settings, military, roles = self.before
        self.assertEqual(self.bot.settings, settings)
        self.assertEqual(self.bot.military_settings, military)
        self.assertEqual(self.bot.military_settings.role_bias, roles)

    def test_applied_settings_reach_the_military_planner(self):
        applied = self.turn.playbook_enforce["applied"]
        doctrine = applied["fleet.doctrine"]["new"]
        self.assertIn(
            f"strategy doctrine: {doctrine}",
            self.turn.military.composition.reasons,
        )
        before = self.off.military.composition.wanted.get("minelayer", 0)
        after = self.turn.military.composition.wanted.get("minelayer", 0)
        self.assertEqual(
            after, applied["fleet.roles.minelayer"]["new"]
        )
        self.assertGreater(after, before)

    def test_economy_policy_targets_are_applied_and_reach_plan_economy(self):
        # G1/player1.rst is turn 65 (late). PB-GEN-ECO-001/PB-FED-ECO-001 are
        # early-phase rules, so model the same RST at an early turn to exercise
        # the real pre-plan mapping on this fixture.
        early_dir = self.directory / "early"
        early_dir.mkdir(exist_ok=True)
        early_rst = copy_rst(G1 / "player1.rst", early_dir)
        early_world = World.from_rst(early_rst)
        early_world.rst.turn = 5
        early_world.turn = 5

        with clean_env():
            outcome = run_enforce(
                early_world,
                rst=early_rst,
                settings=EconomySettings(),
                mode="enforce",
                context={"host_is_phost": True},
            )
        payload = outcome.payload
        applied = payload["applied"]

        # PB-GEN-ECO-001: factory_target "max" -> None, mine_target 50.
        self.assertIn("economy.factory_target", applied)
        factory = applied["economy.factory_target"]
        self.assertEqual(factory["old"], None)
        self.assertEqual(factory["new"], None)
        self.assertFalse(factory["changed"])
        self.assertEqual(factory["winner"], "PB-GEN-ECO-001")

        self.assertIn("economy.mine_target", applied)
        mine = applied["economy.mine_target"]
        self.assertEqual(mine["old"], None)
        self.assertEqual(mine["new"], 50)
        self.assertTrue(mine["changed"])
        self.assertEqual(mine["winner"], "PB-GEN-ECO-001")

        # PB-FED-ECO-001: happy_target 62 (and tax_policy balanced).
        self.assertIn("economy.happy_target", applied)
        happy = applied["economy.happy_target"]
        self.assertEqual(happy["old"], 60)
        self.assertEqual(happy["new"], 62)
        self.assertTrue(happy["changed"])
        self.assertEqual(happy["winner"], "PB-FED-ECO-001")

        self.assertIsNone(outcome.economy.factory_target)
        self.assertEqual(outcome.economy.mine_target, 50)
        self.assertEqual(outcome.economy.happy_target, 62)

        # Settings reach the economy planner (mine cap respected; "max"
        # factory target leaves the population cap unchanged).
        off_plan = plan_economy(early_world, settings=EconomySettings())
        enforced_plan = plan_economy(early_world, settings=outcome.economy)
        off_by_id = {p.planet_id: p for p in off_plan.planets}
        enf_by_id = {p.planet_id: p for p in enforced_plan.planets}
        self.assertEqual(set(off_by_id), set(enf_by_id))
        for pid, off_p in off_by_id.items():
            enf_p = enf_by_id[pid]
            current = early_world.planet(pid)
            if current.mines <= 50:
                self.assertLessEqual(enf_p.mines, 50)
            else:
                self.assertEqual(enf_p.mines, current.mines)
            self.assertEqual(enf_p.factories, off_p.factories)

        # Off/shadow commands are unchanged (enforce is opt-in).
        with clean_env():
            off_again = PlayerBot(decisions_dir=None).plan(self.rst)
            shadow = PlayerBot(
                decisions_dir=None, playbook_mode="shadow"
            ).plan(self.rst)
        self.assertEqual(
            command_signature(off_again.commands),
            command_signature(self.off.commands),
        )
        self.assertEqual(
            command_signature(shadow.commands),
            command_signature(self.off.commands),
        )


# ---------------------------------------------------------------------------
# State book: written next to the RST, idempotent, skipped without a path
# ---------------------------------------------------------------------------
class EnforceStateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)

    def enforce(self, rst=None):
        with clean_env():
            return PlayerBot(
                decisions_dir=None, playbook_mode="enforce"
            ).plan(rst or self.rst)

    def test_state_book_is_written_and_idempotent(self):
        first = self.enforce()
        path = (
            self.directory
            / f".mp_player-playbook-{first.world.player}.json"
        )
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["turn"], first.world.turn)
        self.assertTrue(data["rules"])
        second = self.enforce()
        for key in ("fired", "counts", "applied", "skipped"):
            self.assertEqual(
                second.playbook_enforce[key],
                first.playbook_enforce[key],
                key,
            )

    def test_a_pathless_rst_writes_no_state(self):
        rst = parse_rst_bytes((G1 / "player1.rst").read_bytes())
        self.assertIsNone(rst.path)
        turn = self.enforce(rst)
        record = enforce_records(turn)[0]
        self.assertIsNone(record.inputs["state_path"])
        self.assertIsNotNone(turn.playbook_enforce)


# ---------------------------------------------------------------------------
# Errors fall back to the off commands and are logged, never raised
# ---------------------------------------------------------------------------
class EnforceErrorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        with clean_env():
            self.off = PlayerBot(decisions_dir=None).plan(self.rst)

    def enforce(self, bundle):
        with clean_env():
            return PlayerBot(
                decisions_dir=None,
                playbook_mode="enforce",
                playbook_bundle=bundle,
            ).plan(self.rst)

    def assert_error(self, turn) -> Decision:
        records = enforce_records(turn)
        self.assertEqual(len(records), 1)
        decision = records[0]
        decision.validate()
        self.assertEqual(decision.rule_ref, ["bot:playbook-enforce-error"])
        self.assertTrue(decision.reason.startswith("enforce playbook error:"))
        self.assertTrue(decision.inputs["error"])
        self.assertEqual(decision.inputs["fired"], [])
        self.assertEqual(decision.inputs["applied"], {})
        self.assertEqual(decision.inputs["skipped"], {})
        self.assertEqual(decision.inputs["applied_object"], {})
        self.assertEqual(decision.inputs["skipped_object"], {})
        self.assertEqual(
            command_signature(turn.commands),
            command_signature(self.off.commands),
        )
        json.dumps(decision.inputs)
        return decision

    def test_missing_bundle_is_logged_not_raised(self):
        turn = self.enforce(self.directory / "missing.json")
        self.assert_error(turn)
        self.assertEqual(state_files(self.directory), [])

    def test_broken_json_is_logged_not_raised(self):
        broken = self.directory / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        self.assert_error(self.enforce(broken))


# ---------------------------------------------------------------------------
# Whitelist application (synthetic policy, no bundle needed)
# ---------------------------------------------------------------------------
class ApplyPolicyTests(unittest.TestCase):
    def test_whitelisted_targets_are_applied(self):
        economy, military, applied, skipped = apply_policy(
            {
                "economy.tax_policy": "balanced",
                "economy.credit_reserve": 120,
                "fleet.doctrine": "siege",
                "logistics.dry_streak_limit": 5,
                "fleet.roles.escort": 2,
                "fleet.roles.warship_small": 1,
                "fleet.roles.scout": 1,
            },
            EconomySettings(tax_policy="growth", credit_reserve=500),
            MilitarySettings(),
        )
        self.assertEqual(skipped, {})
        self.assertEqual(economy.tax_policy, "balanced")
        self.assertEqual(economy.credit_reserve, 120)
        self.assertEqual(military.doctrine, "siege")
        self.assertEqual(military.fuel_wait_limit, 5)
        self.assertEqual(military.role_bias, {"escort": 3, "scout": 1})
        self.assertEqual(
            set(applied),
            {
                "economy.tax_policy",
                "economy.credit_reserve",
                "fleet.doctrine",
                "logistics.dry_streak_limit",
                "fleet.roles.escort",
                "fleet.roles.warship_small",
                "fleet.roles.scout",
            },
        )
        self.assertEqual(applied["fleet.roles.escort"]["old"], 0)
        self.assertEqual(applied["fleet.roles.warship_small"]["new"], 3)

    def test_unsupported_and_invalid_targets_are_skipped(self):
        economy, military, applied, skipped = apply_policy(
            {
                "economy.colony_kit_clans": 20,
                "economy.tax_policy": "banana",
                "economy.credit_reserve": -1,
                "fleet.doctrine": "banana",
                "logistics.dry_streak_limit": "many",
                "fleet.roles.tanker": 1,
                "fleet.roles.freighter": 2,
            },
            EconomySettings(),
            MilitarySettings(),
        )
        self.assertEqual(applied, {})
        self.assertEqual(
            set(skipped),
            {
                "economy.colony_kit_clans",
                "economy.tax_policy",
                "economy.credit_reserve",
                "fleet.doctrine",
                "logistics.dry_streak_limit",
                "fleet.roles.tanker",
                "fleet.roles.freighter",
            },
        )
        self.assertIn("not enforced", skipped["economy.colony_kit_clans"])
        self.assertIn("invalid", skipped["economy.tax_policy"])
        self.assertIn("invalid", skipped["economy.credit_reserve"])
        self.assertIn("invalid", skipped["fleet.doctrine"])
        self.assertIn("invalid", skipped["logistics.dry_streak_limit"])
        self.assertIn("not used by plan_military", skipped["fleet.roles.tanker"])
        self.assertIn(
            "not used by plan_military", skipped["fleet.roles.freighter"]
        )
        self.assertEqual(economy, EconomySettings())
        self.assertEqual(military, MilitarySettings())

    def test_factory_mine_happy_targets_are_applied(self):
        economy, _military, applied, skipped = apply_policy(
            {
                "economy.factory_target": "max",
                "economy.mine_target": 50,
                "economy.happy_target": 62,
            },
            EconomySettings(),
            MilitarySettings(),
        )
        self.assertEqual(skipped, {})
        self.assertIsNone(economy.factory_target)
        self.assertEqual(economy.mine_target, 50)
        self.assertEqual(economy.happy_target, 62)
        self.assertEqual(applied["economy.factory_target"]["old"], None)
        self.assertEqual(applied["economy.factory_target"]["new"], None)
        self.assertFalse(applied["economy.factory_target"]["changed"])
        self.assertEqual(applied["economy.mine_target"]["old"], None)
        self.assertEqual(applied["economy.mine_target"]["new"], 50)
        self.assertTrue(applied["economy.mine_target"]["changed"])
        self.assertEqual(applied["economy.happy_target"]["new"], 62)

    def test_tax_targets_are_applied_as_caps(self):
        economy, _military, applied, skipped = apply_policy(
            {
                "economy.colonist_tax_target": 0,
                "economy.native_tax_target": 6,
            },
            EconomySettings(),
            MilitarySettings(),
        )
        self.assertEqual(skipped, {})
        self.assertEqual(economy.colonist_tax_target, 0)
        self.assertEqual(economy.native_tax_target, 6)
        self.assertEqual(applied["economy.colonist_tax_target"]["old"], None)
        self.assertEqual(applied["economy.colonist_tax_target"]["new"], 0)
        self.assertTrue(applied["economy.colonist_tax_target"]["changed"])
        self.assertTrue(applied["economy.native_tax_target"]["changed"])

    def test_tax_targets_reject_invalid_values(self):
        before = EconomySettings(
            colonist_tax_target=5, native_tax_target=5
        )
        economy, _military, applied, skipped = apply_policy(
            {
                "economy.colonist_tax_target": 101,
                "economy.native_tax_target": -1,
            },
            before,
            MilitarySettings(),
        )
        self.assertEqual(applied, {})
        self.assertIn("invalid", skipped["economy.colonist_tax_target"])
        self.assertIn("invalid", skipped["economy.native_tax_target"])
        self.assertEqual(economy, before)

    def test_preferred_warship_is_applied(self):
        _economy, military, applied, skipped = apply_policy(
            {"fleet.preferred_warship": "diplomacy"},
            EconomySettings(),
            MilitarySettings(),
        )
        self.assertEqual(skipped, {})
        self.assertEqual(military.preferred_warship, "diplomacy")
        self.assertEqual(applied["fleet.preferred_warship"]["old"], "")
        self.assertEqual(applied["fleet.preferred_warship"]["new"], "diplomacy")
        self.assertTrue(applied["fleet.preferred_warship"]["changed"])

    def test_preferred_warship_rejects_empty_and_non_string(self):
        for value in ("", "   ", 12):
            _economy, military, applied, skipped = apply_policy(
                {"fleet.preferred_warship": value},
                EconomySettings(),
                MilitarySettings(),
            )
            self.assertEqual(applied, {}, value)
            self.assertIn("invalid", skipped["fleet.preferred_warship"])
            self.assertEqual(military.preferred_warship, "")

    def test_factory_target_none_and_invalid_values(self):
        economy, _military, applied, skipped = apply_policy(
            {
                "economy.factory_target": "none",
                "economy.mine_target": "max",
            },
            EconomySettings(factory_target=10, mine_target=10),
        )
        self.assertEqual(skipped, {})
        self.assertEqual(economy.factory_target, 0)
        self.assertIsNone(economy.mine_target)
        self.assertEqual(applied["economy.factory_target"]["new"], 0)
        self.assertEqual(applied["economy.mine_target"]["new"], None)

        economy2, _military2, applied2, skipped2 = apply_policy(
            {
                "economy.factory_target": -1,
                "economy.mine_target": "banana",
                "economy.happy_target": 101,
            },
            EconomySettings(),
            MilitarySettings(),
        )
        self.assertEqual(applied2, {})
        self.assertIn("invalid", skipped2["economy.factory_target"])
        self.assertIn("invalid", skipped2["economy.mine_target"])
        self.assertIn("invalid", skipped2["economy.happy_target"])
        self.assertEqual(economy2, EconomySettings())

    def test_new_targets_respect_target_filter(self):
        economy, _military, applied, skipped = apply_policy(
            {
                "economy.factory_target": "max",
                "economy.mine_target": 50,
                "economy.happy_target": 62,
            },
            EconomySettings(),
            MilitarySettings(),
            allowed_targets="economy.happy_target",
        )
        self.assertEqual(set(applied), {"economy.happy_target"})
        self.assertIn("economy.factory_target", skipped)
        self.assertIn("economy.mine_target", skipped)
        self.assertIsNone(economy.factory_target)
        self.assertIsNone(economy.mine_target)
        self.assertEqual(economy.happy_target, 62)

    def test_target_filter_applies_only_selected_targets(self):
        self.assertIsNone(resolve_allowed_targets())
        self.assertEqual(
            resolve_allowed_targets("economy.tax_policy, fleet.roles.*"),
            frozenset({"economy.tax_policy", "fleet.roles.*"}),
        )
        with mock.patch.dict(
            "os.environ", {TARGETS_ENV: "fleet.doctrine"}, clear=False
        ):
            self.assertEqual(
                resolve_allowed_targets(), frozenset({"fleet.doctrine"})
            )
        economy, military, applied, skipped = apply_policy(
            {
                "economy.tax_policy": "balanced",
                "fleet.doctrine": "siege",
                "fleet.roles.escort": 2,
                "fleet.roles.scout": 1,
                "logistics.dry_streak_limit": 3,
            },
            EconomySettings(),
            MilitarySettings(),
            allowed_targets="fleet.roles.*,economy.tax_policy",
        )
        self.assertEqual(economy.tax_policy, "balanced")
        self.assertEqual(military.doctrine, "")
        self.assertEqual(military.role_bias, {"escort": 2, "scout": 1})
        self.assertEqual(military.fuel_wait_limit, MilitarySettings().fuel_wait_limit)
        self.assertEqual(
            set(applied),
            {"economy.tax_policy", "fleet.roles.escort", "fleet.roles.scout"},
        )
        for target in (
            "fleet.doctrine",
            "logistics.dry_streak_limit",
        ):
            self.assertIn("target filter", skipped[target])

    def test_input_settings_are_not_mutated(self):
        settings = EconomySettings(
            colonist_tax_target=5, native_tax_target=7
        )
        military = MilitarySettings(
            role_bias={"escort": 1}, preferred_warship="thor"
        )
        apply_policy(
            {
                "economy.credit_reserve": 1,
                "economy.colonist_tax_target": 0,
                "economy.native_tax_target": 6,
                "fleet.roles.escort": 2,
                "fleet.preferred_warship": "diplomacy",
            },
            settings,
            military,
        )
        self.assertEqual(
            settings,
            EconomySettings(colonist_tax_target=5, native_tax_target=7),
        )
        self.assertEqual(military.role_bias, {"escort": 1})
        self.assertEqual(military.preferred_warship, "thor")
        self.assertEqual(military.doctrine, "")

    def test_applied_tax_policy_reaches_plan_economy(self):
        with tempfile.TemporaryDirectory() as tmp:
            rst = copy_rst(G1 / "player1.rst", tmp)
            world = World.from_rst(rst)
            economy, _military, _applied, _skipped = apply_policy(
                {"economy.tax_policy": "max"},
                EconomySettings(),
                MilitarySettings(),
            )
            plan = plan_economy(world, economy, None)
        self.assertEqual(plan.tax_policy, "max")


class ApplyObjectPolicyTests(unittest.TestCase):
    """Stage 4C: per-object targets go through the object whitelist."""

    def test_planet_dp_mode_is_applied(self):
        economy, applied, skipped = apply_object_policy(
            {"planet:17": {"defense.dp_mode": "max"}},
            EconomySettings(),
        )
        self.assertEqual(skipped, {})
        self.assertEqual(economy.planet_dp_mode, {17: "max"})
        entry = applied["planet:17:defense.dp_mode"]
        self.assertEqual(
            (entry["object"], entry["target"], entry["old"], entry["new"]),
            ("planet:17", "defense.dp_mode", None, "max"),
        )
        self.assertTrue(entry["changed"])
        self.assertIn("defense.dp_mode", OBJECT_WHITELIST)

    def test_unsupported_objects_and_targets_are_skipped(self):
        economy, applied, skipped = apply_object_policy(
            {
                "ship:108": {"logistics.fuel_margin_pct": 20},
                "planet:18": {
                    "economy.happy_target": 62,
                    "defense.dp_mode": "banana",
                },
                "planet:0": {"defense.dp_mode": "max"},
                "planet:x": {"defense.dp_mode": "max"},
            },
            EconomySettings(),
        )
        self.assertEqual(applied, {})
        self.assertEqual(economy.planet_dp_mode, {})
        self.assertIn(
            "only planet", skipped["ship:108:logistics.fuel_margin_pct"]
        )
        self.assertIn(
            "object whitelist", skipped["planet:18:economy.happy_target"]
        )
        self.assertIn("invalid", skipped["planet:18:defense.dp_mode"])
        self.assertIn("planet:0", skipped)
        self.assertIn("planet:x", skipped)

    def test_target_filter_is_respected(self):
        economy, applied, skipped = apply_object_policy(
            {"planet:17": {"defense.dp_mode": "max"}},
            EconomySettings(),
            allowed_targets="economy.tax_policy",
        )
        self.assertEqual(applied, {})
        self.assertEqual(economy.planet_dp_mode, {})
        self.assertIn("target filter", skipped["planet:17:defense.dp_mode"])
        economy, applied, _skipped = apply_object_policy(
            {"planet:17": {"defense.dp_mode": "minimum"}},
            EconomySettings(),
            allowed_targets="defense.*",
        )
        self.assertEqual(economy.planet_dp_mode, {17: "minimum"})
        self.assertIn("planet:17:defense.dp_mode", applied)

    def test_input_settings_are_not_mutated(self):
        settings = EconomySettings(planet_dp_mode={1: "minimum"})
        economy, _applied, _skipped = apply_object_policy(
            {"planet:17": {"defense.dp_mode": "max"}}, settings
        )
        self.assertEqual(settings.planet_dp_mode, {1: "minimum"})
        self.assertEqual(economy.planet_dp_mode, {1: "minimum", 17: "max"})
        self.assertIsNot(economy.planet_dp_mode, settings.planet_dp_mode)


class EnforceObjectOnRealRstTests(unittest.TestCase):
    """Stage 4C on G1: planet object targets reach the economy settings."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        self.world = World.from_rst(self.rst)

    def enforce(self, **kwargs):
        with clean_env():
            return run_enforce(
                self.world,
                rst=self.rst,
                settings=EconomySettings(),
                mode="enforce",
                context={"host_is_phost": True},
                **kwargs,
            )

    def test_planet_object_targets_reach_economy_settings(self):
        outcome = self.enforce()
        payload = outcome.payload
        json.dumps(payload)
        self.assertIsNone(payload["error"])
        # OV-GEN-01 replaces the HOST breakpoints with max; PB-GEN-DEF-002
        # asks for the one-post minimum on the other planets.
        planet_500 = payload["applied_object"]["planet:500:defense.dp_mode"]
        self.assertEqual(planet_500["new"], "max")
        self.assertEqual(planet_500["winner"], "OV-GEN-01")
        self.assertEqual(
            payload["applied_object"]["planet:111:defense.dp_mode"]["new"],
            "minimum",
        )
        self.assertEqual(outcome.economy.planet_dp_mode.get(500), "max")
        self.assertTrue(outcome.economy.planet_dp_mode)
        self.assertLessEqual(
            set(outcome.economy.planet_dp_mode.values()),
            {"minimum", "max", "breakpoints"},
        )
        # The global defense.dp_mode is still not enforced: only the
        # per-planet object target is consumed.
        self.assertIn("defense.dp_mode", payload["skipped"])
        counts = payload["counts"]
        self.assertEqual(
            counts["applied_object"], len(payload["applied_object"])
        )
        self.assertEqual(
            counts["object_targets_skipped"], len(payload["skipped_object"])
        )
        outcome.decision.validate()

    def test_target_filter_skips_object_targets(self):
        outcome = self.enforce(targets="economy.tax_policy")
        self.assertEqual(outcome.economy.planet_dp_mode, {})
        self.assertEqual(outcome.payload["applied_object"], {})
        reasons = outcome.payload["skipped_object"]
        self.assertTrue(reasons)
        for reason in reasons.values():
            self.assertIn("target filter", reason)

    def test_enforced_settings_reach_plan_economy(self):
        with clean_env():
            off = PlayerBot(decisions_dir=None).plan(self.rst)
            turn = PlayerBot(
                decisions_dir=None,
                playbook_mode="enforce",
                playbook_context={"host_is_phost": True},
            ).plan(self.rst)
        # Planet 459 has no defense posts and is still growing factories:
        # the minimum mode keeps one post, the classic rule keeps zero.
        self.assertEqual(off.economy.planet(459).defposts, 0)
        self.assertEqual(turn.economy.planet(459).defposts, 1)


class RuleAllowlistResolutionTests(unittest.TestCase):
    """R3: ``resolve_allowed_rules`` mirrors the target filter."""

    def test_unset_or_blank_env_allows_everything(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop(RULES_ENV, None)
            self.assertIsNone(resolve_allowed_rules())
        with mock.patch.dict(
            "os.environ", {RULES_ENV: "  "}, clear=False
        ):
            self.assertIsNone(resolve_allowed_rules())

    def test_env_and_argument_parsing(self):
        with mock.patch.dict(
            "os.environ",
            {RULES_ENV: "PB-GEN-LOG-003; PB-GEN-DEF-*, PB-GEN-LOG-003"},
            clear=False,
        ):
            self.assertEqual(
                resolve_allowed_rules(),
                frozenset({"PB-GEN-LOG-003", "PB-GEN-DEF-*"}),
            )
        self.assertEqual(
            resolve_allowed_rules("PB-GEN-LOG-003, PB-*-DEF-002"),
            frozenset({"PB-GEN-LOG-003", "PB-*-DEF-002"}),
        )
        self.assertEqual(
            resolve_allowed_rules([" PB-GEN-LOG-003 ", "PB-GEN-DEF-*"]),
            frozenset({"PB-GEN-LOG-003", "PB-GEN-DEF-*"}),
        )

    def test_explicit_empty_and_invalid_tokens(self):
        # An explicitly empty argument is an empty allowlist (like the
        # target filter); tokens matching nothing allow nothing later.
        self.assertEqual(resolve_allowed_rules(""), frozenset())
        self.assertEqual(resolve_allowed_rules(" , ; "), frozenset())
        self.assertEqual(resolve_allowed_rules([]), frozenset())
        self.assertEqual(
            resolve_allowed_rules("banana,,PB-XXX-999"),
            frozenset({"banana", "PB-XXX-999"}),
        )

    def test_bundle_filter_copies_without_mutating_input(self):
        loaded = load_playbooks(PLAYBOOKS)
        self.assertIs(_filter_bundle_by_rules(loaded, None), loaded)
        filtered = _filter_bundle_by_rules(
            loaded, resolve_allowed_rules("PB-GEN-LOG-003")
        )
        self.assertEqual(loaded.rule_count, 40)
        self.assertEqual(filtered.rule_count, 1)
        # Playbook selection is preserved even for a fully filtered book.
        self.assertEqual(len(filtered.playbooks), 2)
        self.assertEqual(filtered.playbooks[1].rules, ())
        # Global counters do not survive a rule filter that excludes them.
        self.assertEqual(filtered.playbooks[0].counters, ())
        self.assertEqual(filtered.playbooks[0].overrides, ())
        # An override targeting an allowed rule is kept with its rule.
        defense = _filter_bundle_by_rules(
            loaded, resolve_allowed_rules("PB-GEN-DEF-*")
        )
        self.assertEqual(
            [item.id for item in defense.playbooks[0].overrides],
            ["OV-GEN-01"],
        )
        self.assertEqual(loaded.rule_count, 40)


class RuleAllowlistOnRealRstTests(unittest.TestCase):
    """R3 on G1/playbooks-v0: only allowlisted rules reach the engine."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        self.world = World.from_rst(self.rst)

    def enforce(self, **kwargs):
        with clean_env():
            return run_enforce(
                self.world,
                rst=self.rst,
                settings=EconomySettings(),
                military_settings=MilitarySettings(),
                mode="enforce",
                context={"host_is_phost": True},
                **kwargs,
            )

    def state_keys(self, outcome) -> list[str]:
        path = self.directory / ".mp_player-playbook-1.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        keys = sorted(data["rules"])
        self.assertEqual(keys, sorted(outcome.state.rules))
        return keys

    def test_without_filter_behavior_is_unchanged(self):
        outcome = self.enforce()
        payload = outcome.payload
        self.assertIsNone(payload["error"])
        self.assertIsNone(payload["rules_filter"])
        self.assertEqual(payload["rules_skipped"], [])
        self.assertIn("PB-GEN-LOG-003", payload["rules_allowed"])
        self.assertIn("PB-GEN-DEF-002", payload["rules_allowed"])
        self.assertEqual(payload["counts"]["rules_skipped"], 0)
        self.assertEqual(
            payload["counts"]["rules_total"],
            len(payload["rules_allowed"]),
        )
        self.assertIn("PB-GEN-LOG-003", payload["fired"])
        self.assertIn("logistics.dry_streak_limit", payload["applied"])

    def test_single_rule_allowlist_applies_only_that_rule(self):
        outcome = self.enforce(rules="PB-GEN-LOG-003")
        payload = outcome.payload
        json.dumps(payload)
        self.assertIsNone(payload["error"])
        self.assertEqual(payload["rules_filter"], ["PB-GEN-LOG-003"])
        self.assertEqual(payload["rules_allowed"], ["PB-GEN-LOG-003"])
        self.assertIn("PB-GEN-DEF-002", payload["rules_skipped"])
        self.assertIn("PB-FED-MIL-006", payload["rules_skipped"])
        self.assertEqual(payload["counts"]["rules_skipped"], 39)
        self.assertEqual(payload["fired"], ["PB-GEN-LOG-003"])
        self.assertEqual(
            set(payload["targets"]), {"logistics.dry_streak_limit"}
        )
        self.assertEqual(payload["object_targets"], {})
        self.assertEqual(
            set(payload["applied"]), {"logistics.dry_streak_limit"}
        )
        self.assertEqual(
            payload["applied"]["logistics.dry_streak_limit"]["winner"],
            "PB-GEN-LOG-003",
        )
        self.assertEqual(payload["applied_object"], {})
        self.assertEqual(self.state_keys(outcome), ["PB-GEN-LOG-003"])
        outcome.decision.validate()
        self.assertIn("39 rules skipped by rule filter", outcome.decision.reason)

    def test_glob_allowlist_keeps_overrides_of_allowed_rules(self):
        outcome = self.enforce(rules="PB-GEN-DEF-*")
        payload = outcome.payload
        self.assertIsNone(payload["error"])
        self.assertEqual(
            payload["rules_allowed"],
            [
                "PB-GEN-DEF-001",
                "PB-GEN-DEF-002",
                "PB-GEN-DEF-003",
                "PB-GEN-DEF-004",
            ],
        )
        self.assertEqual(
            payload["fired"], ["PB-GEN-DEF-002", "PB-GEN-DEF-003"]
        )
        self.assertNotIn("logistics.dry_streak_limit", payload["applied"])
        self.assertNotIn("logistics.dry_streak_limit", payload["targets"])
        self.assertEqual(payload["applied"], {})
        # OV-GEN-01 targets PB-GEN-DEF-001: it is kept with its rule and
        # still replaces planet 500's dp_mode with "max".
        winners = {
            entry["winner"] for entry in payload["applied_object"].values()
        }
        self.assertEqual(winners, {"OV-GEN-01", "PB-GEN-DEF-002"})
        self.assertEqual(
            payload["applied_object"]["planet:500:defense.dp_mode"]["new"],
            "max",
        )
        for key in self.state_keys(outcome):
            self.assertTrue(key.startswith("PB-GEN-DEF-"), key)

    def test_glob_inside_pattern_and_env_allowlist(self):
        outcome = self.enforce(rules="PB-*-LOG-003")
        self.assertEqual(outcome.payload["fired"], ["PB-GEN-LOG-003"])

    def test_env_allowlist(self):
        with clean_env():
            with mock.patch.dict(
                "os.environ", {RULES_ENV: "PB-GEN-LOG-003"}, clear=False
            ):
                outcome = run_enforce(
                    self.world,
                    rst=self.rst,
                    settings=EconomySettings(),
                    military_settings=MilitarySettings(),
                    mode="enforce",
                    context={"host_is_phost": True},
                )
        self.assertEqual(
            outcome.payload["rules_filter"], ["PB-GEN-LOG-003"]
        )
        self.assertEqual(outcome.payload["fired"], ["PB-GEN-LOG-003"])

    def test_invalid_tokens_allow_nothing_without_error(self):
        outcome = self.enforce(rules="banana,PB-XXX-999")
        payload = outcome.payload
        self.assertIsNone(payload["error"])
        self.assertEqual(payload["rules_allowed"], [])
        self.assertEqual(payload["counts"]["rules_skipped"], 40)
        self.assertEqual(payload["fired"], [])
        self.assertEqual(payload["targets"], {})
        self.assertEqual(payload["applied"], {})
        self.assertEqual(payload["applied_object"], {})
        self.assertEqual(self.state_keys(outcome), [])

    def test_playerbot_playbook_rules_reaches_both_passes(self):
        with clean_env():
            turn = PlayerBot(
                decisions_dir=None,
                playbook_mode="enforce",
                playbook_rules="PB-GEN-LOG-003",
            ).plan(self.rst)
        payload = turn.playbook_enforce
        self.assertEqual(payload["fired"], ["PB-GEN-LOG-003"])
        self.assertEqual(
            set(payload["applied"]), {"logistics.dry_streak_limit"}
        )
        self.assertEqual(payload["applied_ship"], {})
        self.assertEqual(payload["rules_allowed"], ["PB-GEN-LOG-003"])


def synthetic_ship_rule_bundle() -> dict:
    """Minimal valid bundle: one ship rule and one global LOG rule."""
    provenance = {
        "confidence": "high",
        "status": "probable",
        "mechanics_dependent": False,
    }

    def rule(rule_id, scope, then, target_scope=None):
        data = {
            "id": rule_id,
            "kind": "strategic",
            "title": rule_id,
            "when": "turn >= 1",
            "unless": None,
            "then": then,
            "expected": [{"metric": "turn", "op": ">=", "value": 1}],
            "priority": 100,
            "scope": scope,
            "source": ["TEST"],
            "provenance": provenance,
            "no_probe_reason": "unit test",
        }
        if target_scope is not None:
            data["target_scope"] = target_scope
        return data

    return {
        "format": "strategy-playbook/1",
        "source_registry": {"TEST": {"origin": "unit test"}},
        "feature_vocabulary": {
            "turn": {
                "type": "int",
                "source": "rst",
                "availability": "global",
                "status": "implemented",
            }
        },
        "policy_vocabulary": [
            {
                "id": "logistics.fuel_margin_pct",
                "type": "percent",
                "domain": "logistics",
                "values": "0..100",
                "status": "planned",
            },
            {
                "id": "logistics.round_trip_when_no_refuel",
                "type": "bool",
                "domain": "logistics",
                "values": [True, False],
                "status": "planned",
            },
            {
                "id": "logistics.dry_streak_limit",
                "type": "int",
                "domain": "logistics",
                "values": ">=0",
                "status": "implemented",
            },
        ],
        "action_bindings": {},
        "probe_registry": {},
        "playbooks": [
            {
                "id": "test-playbook",
                "version": 1,
                "general": True,
                "archetype": "balanced",
                "doctrine": {
                    "id": "test",
                    "title": "Test",
                    "text": "Synthetic rules for the allowlist tests.",
                },
                "phases": {
                    "early": {"turns": [1, 20]},
                    "mid": {"turns": [21, 60]},
                    "late": {},
                },
                "rules": [
                    rule(
                        "PB-GEN-LOG-001",
                        "ship",
                        {
                            "set": {
                                "logistics.fuel_margin_pct": 20,
                                "logistics.round_trip_when_no_refuel": False,
                            }
                        },
                        "object",
                    ),
                    rule(
                        "PB-GEN-LOG-003",
                        "fleet",
                        {"set": {"logistics.dry_streak_limit": 3}},
                    ),
                ],
                "provenance": {
                    "authors": ["unit test"],
                    "date": "2026-12-16",
                    "method": "synthetic",
                    "rights": "internal",
                    "confidence": "high",
                },
            }
        ],
    }


class RuleAllowlistShipPostPlanTests(unittest.TestCase):
    """R3 in the post-plan pass: a disallowed ship rule applies nothing."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bundle = Path(self._tmp.name) / "synthetic.json"
        self.bundle.write_text(
            json.dumps(synthetic_ship_rule_bundle()), encoding="utf-8"
        )
        self.world = synthetic_ship_world()

    def pre_plan(self, rules=None):
        with clean_env():
            return run_enforce(
                self.world,
                settings=EconomySettings(),
                military_settings=MilitarySettings(),
                mode="enforce",
                bundle=self.bundle,
                rules=rules,
            )

    def post_plan(self, outcome, rules=None):
        with clean_env():
            return run_enforce_post_plan(
                self.world,
                [synthetic_fuel_task()],
                mode="enforce",
                bundle=self.bundle,
                outcome=outcome,
                rules=rules,
            )

    def test_unfiltered_ship_rule_is_applied_post_plan(self):
        outcome = self.pre_plan()
        self.assertIsNone(outcome.payload["error"])
        tasks, decision = self.post_plan(outcome)
        self.assertIn(
            "ship:10:logistics.fuel_margin_pct",
            outcome.payload["applied_ship"],
        )
        entry = outcome.payload["applied_ship"][
            "ship:10:logistics.fuel_margin_pct"
        ]
        self.assertTrue(entry["changed"])
        self.assertEqual(tasks[0].load[0x0B], entry["new_fuel"])
        self.assertNotEqual(tasks[0].load[0x0B], 60)
        decision.validate()

    def test_disallowed_ship_rule_is_not_applied_post_plan(self):
        outcome = self.pre_plan(rules="PB-GEN-LOG-003")
        self.assertEqual(outcome.payload["fired"], ["PB-GEN-LOG-003"])
        self.assertEqual(
            sorted(outcome.state.rules), ["PB-GEN-LOG-003"]
        )
        tasks, _decision = self.post_plan(
            outcome, rules="PB-GEN-LOG-003"
        )
        payload = outcome.payload
        self.assertIsNone(payload["post_plan_error"])
        self.assertEqual(payload["fired"], ["PB-GEN-LOG-003"])
        self.assertEqual(payload["applied_ship"], {})
        self.assertEqual(payload["object_targets"], {})
        self.assertEqual(tasks[0].load[0x0B], 60)
        self.assertEqual(payload["rules_allowed"], ["PB-GEN-LOG-003"])
        self.assertEqual(payload["rules_skipped"], ["PB-GEN-LOG-001"])

    def test_post_plan_inherits_pre_plan_filter(self):
        outcome = self.pre_plan(rules="PB-GEN-LOG-003")
        tasks, _decision = self.post_plan(outcome)
        self.assertEqual(outcome.payload["applied_ship"], {})
        self.assertEqual(tasks[0].load[0x0B], 60)
        self.assertEqual(
            outcome.payload["rules_filter"], ["PB-GEN-LOG-003"]
        )

    def test_allowed_ship_rule_is_applied_post_plan(self):
        outcome = self.pre_plan(rules="PB-GEN-LOG-001")
        tasks, _decision = self.post_plan(
            outcome, rules="PB-GEN-LOG-001"
        )
        self.assertEqual(
            set(outcome.payload["applied_ship"]),
            {
                "ship:10:logistics.fuel_margin_pct",
                "ship:10:logistics.round_trip_when_no_refuel",
            },
        )
        entry = outcome.payload["applied_ship"][
            "ship:10:logistics.fuel_margin_pct"
        ]
        self.assertEqual(tasks[0].load[0x0B], entry["new_fuel"])
        self.assertNotEqual(tasks[0].load[0x0B], 60)
        self.assertEqual(outcome.payload["applied"], {})


class ShipFuelPolicyTests(unittest.TestCase):
    """Stage 4E: per-ship logistics policy adjusts paired fuel loads."""

    def test_margin_policy_changes_the_paired_load(self):
        world = synthetic_ship_world()
        ship = world.ships[10].ship
        task = synthetic_fuel_task()
        original_load = dict(task.load)
        original_planet = dict(task.planet_load)
        one_way = fuel_usage(ship, 50, 7)
        expected = one_way + max(1, -(-one_way * 20 // 100))
        tasks, outcomes = apply_ship_fuel_policies(
            world,
            [task],
            {10: {"margin_pct": 20, "round_trip": False}},
        )
        changed = tasks[0]
        self.assertTrue(outcomes[10]["changed"])
        self.assertEqual(changed.load[0x0B], min(fuel_tank(ship), expected))
        delta = changed.load[0x0B] - 60
        self.assertEqual(changed.planet_load[PLANET_CARGO_N], 4940 - delta)
        self.assertEqual(
            changed.load[0x0B] - 60,
            4940 - changed.planet_load[PLANET_CARGO_N],
        )
        self.assertIn("ship logistics policy", changed.reason)
        self.assertEqual(task.load, original_load)
        self.assertEqual(task.planet_load, original_planet)

    def test_round_trip_policy_keeps_the_way_back(self):
        world = synthetic_ship_world()
        task = synthetic_fuel_task()
        tasks, outcomes = apply_ship_fuel_policies(
            world,
            [task],
            {10: {"margin_pct": 0, "round_trip": True}},
        )
        self.assertTrue(outcomes[10]["changed"])
        self.assertGreater(tasks[0].load[0x0B], 60)
        self.assertIn("round_trip=True", tasks[0].reason)

    def test_ineligible_tasks_are_skipped(self):
        world = synthetic_ship_world()
        stationary = ShipTask(
            ship_id=10,
            role="scout",
            mission=1,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="hold",
        )
        tasks, outcomes = apply_ship_fuel_policies(
            world, [stationary], {10: {"margin_pct": 20, "round_trip": False}}
        )
        self.assertEqual(tasks, [stationary])
        self.assertEqual(outcomes[10]["status"], "skipped")
        no_load = ShipTask(
            ship_id=10,
            role="scout",
            mission=1,
            waypoint=(150, 100),
            target_id=5,
            enemy=0,
            speed=7,
            reason="move without load",
        )
        tasks, outcomes = apply_ship_fuel_policies(
            world, [no_load], {10: {"margin_pct": 20, "round_trip": False}}
        )
        self.assertEqual(tasks, [no_load])
        self.assertEqual(outcomes[10]["status"], "skipped")
        self.assertIn("paired planet fuel load", outcomes[10]["reason"])


class ApplyShipPolicyTests(unittest.TestCase):
    """Stage 4E: ship objects go through the ship whitelist and filter."""

    def test_valid_ship_targets_are_applied(self):
        world = synthetic_ship_world()
        task = synthetic_fuel_task()
        tasks, applied, skipped = apply_ship_policy(
            [task],
            {
                "planet:5": {"defense.dp_mode": "max"},
                "ship:10": {
                    "logistics.fuel_margin_pct": 20,
                    "logistics.round_trip_when_no_refuel": False,
                },
            },
            world=world,
            winners={
                "ship:10:logistics.fuel_margin_pct": "PB-GEN-LOG-001",
            },
            emitted_by={
                "ship:10:logistics.fuel_margin_pct": ["PB-GEN-LOG-001"],
            },
        )
        self.assertEqual(skipped, {})
        self.assertEqual(
            set(applied),
            {
                "ship:10:logistics.fuel_margin_pct",
                "ship:10:logistics.round_trip_when_no_refuel",
            },
        )
        entry = applied["ship:10:logistics.fuel_margin_pct"]
        self.assertEqual(entry["object"], "ship:10")
        self.assertEqual(entry["new"], 20)
        self.assertTrue(entry["changed"])
        self.assertEqual(entry["winner"], "PB-GEN-LOG-001")
        self.assertEqual(entry["emitted_by"], ["PB-GEN-LOG-001"])
        self.assertEqual(tasks[0].load[0x0B], entry["new_fuel"])
        self.assertIn("logistics.fuel_margin_pct", SHIP_WHITELIST)

    def test_invalid_and_unsupported_ship_targets_are_skipped(self):
        world = synthetic_ship_world()
        tasks, applied, skipped = apply_ship_policy(
            [synthetic_fuel_task()],
            {
                "ship:10": {
                    "logistics.fuel_margin_pct": 101,
                    "logistics.round_trip_when_no_refuel": "yes",
                    "logistics.dry_streak_limit": 3,
                },
                "ship:0": {"logistics.fuel_margin_pct": 20},
                "ship:x": {"logistics.fuel_margin_pct": 20},
                "ship:999": {"logistics.fuel_margin_pct": 20},
                "base:5": {"logistics.fuel_margin_pct": 20},
            },
            world=world,
        )
        self.assertEqual(applied, {})
        self.assertIn("invalid", skipped["ship:10:logistics.fuel_margin_pct"])
        self.assertIn(
            "invalid", skipped["ship:10:logistics.round_trip_when_no_refuel"]
        )
        self.assertIn(
            "ship whitelist", skipped["ship:10:logistics.dry_streak_limit"]
        )
        self.assertIn("ship:0", skipped)
        self.assertIn("ship:x", skipped)
        self.assertIn("no planned task", skipped["ship:999:logistics.fuel_margin_pct"])
        self.assertNotIn("base:5", skipped)
        self.assertEqual(tasks[0].load[0x0B], 60)

    def test_shipping_target_filter_and_skipped_task(self):
        world = synthetic_ship_world()
        tasks, applied, skipped = apply_ship_policy(
            [synthetic_fuel_task()],
            {"ship:10": {"logistics.fuel_margin_pct": 20}},
            world=world,
            allowed_targets="economy.tax_policy",
        )
        self.assertEqual(applied, {})
        self.assertIn("target filter", skipped["ship:10:logistics.fuel_margin_pct"])
        self.assertEqual(tasks[0].load[0x0B], 60)
        stationary = ShipTask(
            ship_id=10,
            role="scout",
            mission=1,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="hold",
        )
        tasks, applied, skipped = apply_ship_policy(
            [stationary],
            {"ship:10": {"logistics.fuel_margin_pct": 20}},
            world=world,
        )
        self.assertEqual(applied, {})
        self.assertEqual(tasks[0], stationary)
        self.assertIn("does not move", skipped["ship:10:logistics.fuel_margin_pct"])


class PrePlanStateSaveTests(unittest.TestCase):
    """Stage 4E: the caller decides who persists the state book."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        self.world = World.from_rst(self.rst)

    def enforce(self, **kwargs):
        with clean_env():
            return run_enforce(
                self.world,
                rst=self.rst,
                settings=EconomySettings(),
                military_settings=MilitarySettings(),
                mode="enforce",
                **kwargs,
            )

    def test_pre_plan_state_is_only_saved_when_asked(self):
        outcome = self.enforce(save_state=False)
        self.assertIsNotNone(outcome)
        self.assertEqual(state_files(self.directory), [])
        self.enforce()
        self.assertTrue(state_files(self.directory))


class PostPlanErrorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.rst = copy_rst(G1 / "player1.rst", self.directory)
        self.world = World.from_rst(self.rst)

    def test_broken_post_plan_bundle_is_logged_and_state_saved(self):
        outcome = run_enforce(
            self.world,
            rst=self.rst,
            settings=EconomySettings(),
            military_settings=MilitarySettings(),
            mode="enforce",
        )
        self.assertIsNotNone(outcome)
        task = synthetic_fuel_task()
        tasks, decision = run_enforce_post_plan(
            self.world,
            [task],
            rst=self.rst,
            mode="enforce",
            bundle=self.directory / "missing.json",
            outcome=outcome,
        )
        self.assertEqual(tasks, [task])
        self.assertTrue(outcome.payload["post_plan_error"])
        self.assertEqual(outcome.payload["applied_ship"], {})
        decision.validate()
        self.assertTrue(
            state_files(self.directory),
            "fallback must save the pre-plan state book",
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
        with clean_env():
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

    def test_play_with_enforce_mode(self):
        rst, logs, code = self.play(
            "enforce",
            "--playbook-mode",
            "enforce",
            "--playbook-bundle",
            str(PLAYBOOKS),
        )
        self.assertEqual(code, 0)
        self.assertTrue(rst.with_suffix(".trn").is_file())
        self.assertTrue(
            (rst.parent / ".mp_player-playbook-1.json").is_file()
        )
        enforce = [
            record
            for record in self.records(logs)
            if record["command"]["name"] == "playbook-enforce"
        ]
        self.assertEqual(len(enforce), 1)
        Decision(**enforce[0]).validate()
        self.assertEqual(
            [
                record
                for record in self.records(logs)
                if record["command"]["name"] == "playbook-shadow"
            ],
            [],
        )

    def test_play_with_playbook_rules_filter(self):
        rst, logs, code = self.play(
            "rules",
            "--playbook-mode",
            "enforce",
            "--playbook-bundle",
            str(PLAYBOOKS),
            "--playbook-rules",
            "PB-GEN-LOG-003",
        )
        self.assertEqual(code, 0)
        enforce = [
            record
            for record in self.records(logs)
            if record["command"]["name"] == "playbook-enforce"
        ]
        self.assertEqual(len(enforce), 1)
        inputs = enforce[0]["inputs"]
        self.assertEqual(inputs["rules_filter"], ["PB-GEN-LOG-003"])
        self.assertEqual(inputs["fired"], ["PB-GEN-LOG-003"])
        self.assertEqual(set(inputs["applied"]), {"logistics.dry_streak_limit"})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
