"""Tests for the StrategyPlaybook layer (``vgap_bot.playbook``).

The real corpus (``arena/analysis/strategy-sources/playbooks-v0.json``) is
loaded and validated; synthetic cases mutate copies of it for every error
class of the schema.  Nothing here starts PHost or plays a match.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from vgap_bot.playbook import (
    FORMAT,
    PlaybookError,
    compile_playbook,
    fuzz_playbooks,
    load_playbook,
    load_playbooks,
    parse_feature_expression,
    playbooks_from_data,
    rule_specificity,
    scope_rank,
    validate_playbooks,
)

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOKS = ROOT / "arena" / "analysis" / "strategy-sources" / "playbooks-v0.json"


def real_data() -> dict:
    return json.loads(PLAYBOOKS.read_text(encoding="utf-8"))


def bundle_from(data: dict):
    return playbooks_from_data(data)


def minimal_playbook() -> dict:
    """A valid single-playbook document without shared vocabularies."""
    return real_data()["playbooks"][0]


class RealCorpusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_playbooks(PLAYBOOKS)

    def test_counts(self) -> None:
        self.assertEqual(len(self.bundle.playbooks), 2)
        self.assertEqual(
            [playbook.id for playbook in self.bundle.playbooks],
            ["gen-early-econ-v0", "fed-torp-refit-v0"],
        )
        self.assertEqual(self.bundle.rule_count, 40)
        self.assertEqual(len(self.bundle.feature_vocabulary), 66)
        self.assertEqual(len(self.bundle.policy_vocabulary), 33)
        self.assertEqual(len(self.bundle.action_bindings), 24)
        self.assertEqual(len(self.bundle.probe_registry), 39)

    def test_validation_is_clean(self) -> None:
        report = validate_playbooks(self.bundle)
        self.assertTrue(report.ok, [str(item) for item in report.errors])
        self.assertEqual(report.errors, [])
        messages = [item.message for item in report.warnings]
        self.assertTrue(
            any(
                "cross-playbook conflict PB-FED-ECO-003" in message
                for message in messages
            ),
            messages,
        )

    def test_fuzz_is_deterministic_and_clean(self) -> None:
        first = fuzz_playbooks(self.bundle, seed=20261215, samples=300)
        second = fuzz_playbooks(self.bundle, seed=20261215, samples=300)
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertTrue(first.accepted, first.to_dict())
        self.assertEqual(first.conflicts, [])
        self.assertEqual(first.unbound_actions, [])
        self.assertEqual(first.out_of_scope, [])
        self.assertEqual(first.fired_but_no_effect, [])

    def test_rule_ordering_helpers(self) -> None:
        rule = self.bundle.find_rule("PB-FED-MIL-004")
        assert rule is not None
        self.assertEqual(scope_rank("global"), 0)
        self.assertEqual(scope_rank("fleet"), 4)
        self.assertEqual(scope_rank("planet"), 5)
        self.assertGreater(
            rule_specificity(rule, self.bundle.feature_vocabulary), 0
        )

    def test_target_scope_is_parsed_and_defaults_to_global(self) -> None:
        object_ids = {
            rule.id
            for rule in self.bundle.rules
            if rule.target_scope == "object"
        }
        self.assertEqual(
            object_ids,
            {
                "PB-GEN-DEF-001",
                "PB-GEN-DEF-002",
                "PB-GEN-LOG-001",
                "PB-GEN-LOG-002",
            },
        )
        for rule in self.bundle.rules:
            self.assertIn(rule.target_scope, ("global", "object"))
            self.assertNotIn("target_scope", rule.extra)

    def test_compile_keeps_object_rules_planned(self) -> None:
        playbook = self.bundle.find_playbook("gen-early-econ-v0")
        assert playbook is not None
        compiled = compile_playbook(playbook, race=11)
        for rule_id in (
            "PB-GEN-DEF-001",
            "PB-GEN-DEF-002",
            "PB-GEN-LOG-001",
            "PB-GEN-LOG-002",
        ):
            self.assertNotIn(rule_id, compiled.compiled)
        self.assertTrue(
            any(
                "object-scoped targets" in item
                for item in compiled.planned
            ),
            compiled.planned,
        )

    def test_compile_federation(self) -> None:
        playbook = self.bundle.find_playbook("fed-torp-refit-v0")
        assert playbook is not None
        compiled = compile_playbook(playbook)
        profile = compiled.profile
        self.assertEqual(profile.id, "fed-torp-refit-v0")
        self.assertEqual(profile.race, 1)
        self.assertEqual(list(profile.phases), ["early", "mid", "late"])
        self.assertEqual(
            profile.phases["early"].objectives.get("expand"), 6
        )
        profile.validate()
        self.assertIn("PB-FED-MIL-003", compiled.compiled)
        self.assertIn("C-FED-01", compiled.compiled)
        self.assertTrue(compiled.planned)
        payload = compiled.to_dict()
        self.assertEqual(payload, json.loads(json.dumps(payload)))
        self.assertEqual(payload["base_profile"], "fed-economic-v1")

    def test_compile_general_needs_race(self) -> None:
        playbook = self.bundle.find_playbook("gen-early-econ-v0")
        assert playbook is not None
        with self.assertRaises(PlaybookError):
            compile_playbook(playbook)
        compiled = compile_playbook(playbook, race=11)
        self.assertEqual(compiled.profile.race, 11)
        self.assertEqual(
            compiled.profile.phases["early"].objectives.get("expand"), 6
        )
        compiled.profile.validate()


class LoaderTest(unittest.TestCase):
    def test_missing_file(self) -> None:
        with self.assertRaises(PlaybookError) as caught:
            load_playbooks(Path(tempfile.gettempdir()) / "nope-playbook.json")
        self.assertIn("file not found", str(caught.exception))

    def test_bad_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.json"
            path.write_text('{"playbooks": [}', encoding="utf-8")
            with self.assertRaises(PlaybookError) as caught:
                load_playbooks(path)
            self.assertIn("invalid JSON", str(caught.exception))

    def test_root_must_be_object(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "list.json"
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(PlaybookError) as caught:
                load_playbooks(path)
            self.assertIn("must be an object", str(caught.exception))

    def test_missing_required_rule_field(self) -> None:
        data = real_data()
        del data["playbooks"][0]["rules"][0]["when"]
        with self.assertRaises(PlaybookError) as caught:
            bundle_from(data)
        self.assertIn("missing required key 'when'", str(caught.exception))

    def test_wrong_rule_type(self) -> None:
        data = real_data()
        data["playbooks"][0]["rules"][0]["priority"] = "high"
        with self.assertRaises(PlaybookError) as caught:
            bundle_from(data)
        self.assertIn("priority must be an integer", str(caught.exception))

    def test_bad_rule_id(self) -> None:
        data = real_data()
        data["playbooks"][0]["rules"][0]["id"] = "rule-one"
        with self.assertRaises(PlaybookError) as caught:
            bundle_from(data)
        self.assertIn("rule id must look like", str(caught.exception))

    def test_race_and_general_are_exclusive(self) -> None:
        data = real_data()
        data["playbooks"][0]["race"] = 1
        data["playbooks"][0]["general"] = True
        with self.assertRaises(PlaybookError) as caught:
            bundle_from(data)
        self.assertIn("exactly one of 'race'", str(caught.exception))

    def test_bad_format(self) -> None:
        data = real_data()
        data["playbooks"][0]["format"] = "strategy-playbook/99"
        with self.assertRaises(PlaybookError) as caught:
            bundle_from(data)
        self.assertIn("format must be", str(caught.exception))

    def test_load_single_playbook_document(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "single.json"
            path.write_text(
                json.dumps(minimal_playbook()), encoding="utf-8"
            )
            playbook = load_playbook(path)
            self.assertEqual(playbook.id, "gen-early-econ-v0")

    def test_load_playbook_rejects_multi_bundle(self) -> None:
        with self.assertRaises(PlaybookError) as caught:
            load_playbook(PLAYBOOKS)
        self.assertIn("exactly one playbook", str(caught.exception))


class ValidationTest(unittest.TestCase):
    def report_for(self, mutate) -> tuple[object, list[str], list[str]]:
        data = real_data()
        mutate(data)
        bundle = bundle_from(data)
        report = validate_playbooks(bundle)
        return (
            bundle,
            [item.message for item in report.errors],
            [item.message for item in report.warnings],
        )

    def assert_error(self, mutate, needle: str) -> None:
        _, errors, _ = self.report_for(mutate)
        self.assertTrue(
            any(needle in message for message in errors),
            f"{needle!r} not in {errors}",
        )

    def test_unknown_feature(self) -> None:
        def mutate(data):
            data["playbooks"][0]["rules"][0]["when"] = "warp_drive > 3"

        self.assert_error(mutate, "unknown feature 'warp_drive'")

    def test_unknown_action(self) -> None:
        def mutate(data):
            data["playbooks"][0]["rules"][0]["then"]["actions"].append(
                "build.nope"
            )

        self.assert_error(mutate, "unknown action 'build.nope'")

    def test_unknown_probe(self) -> None:
        def mutate(data):
            data["playbooks"][0]["rules"][0]["probes"].append("nope_probe")

        self.assert_error(mutate, "unknown probe 'nope_probe'")

    def test_unknown_source(self) -> None:
        def mutate(data):
            data["playbooks"][0]["rules"][0]["source"].append("NOPE §1")

        self.assert_error(mutate, "unknown source 'NOPE §1'")

    def test_duplicate_rule_id(self) -> None:
        def mutate(data):
            rules = data["playbooks"][0]["rules"]
            rules[1]["id"] = rules[0]["id"]

        self.assert_error(mutate, "duplicate rule id")

    def test_duplicate_playbook_id(self) -> None:
        def mutate(data):
            data["playbooks"][1]["id"] = data["playbooks"][0]["id"]

        self.assert_error(mutate, "duplicate playbook id")

    def test_override_targets_unknown_rule(self) -> None:
        def mutate(data):
            data["playbooks"][0]["overrides"][0]["applies_to"] = "rule:NOPE-1"

        self.assert_error(mutate, "unknown rule 'NOPE-1'")

    def test_conflicts_with_unknown_rule(self) -> None:
        def mutate(data):
            data["playbooks"][0]["rules"][0]["conflicts_with"] = ["NOPE-1"]

        self.assert_error(mutate, "conflicts_with unknown rule 'NOPE-1'")

    def test_phase_gap(self) -> None:
        def mutate(data):
            data["playbooks"][0]["phases"]["mid"]["turns"] = [22, 60]

        self.assert_error(mutate, "phases must cover the game without gaps")

    def test_open_phase_must_be_last(self) -> None:
        def mutate(data):
            phases = data["playbooks"][0]["phases"]
            data["playbooks"][0]["phases"] = {
                "early": phases["early"],
                "late": phases["late"],
                "mid": phases["mid"],
            }

        self.assert_error(mutate, "turns after an open-ended phase")

    def test_objective_out_of_range(self) -> None:
        def mutate(data):
            data["playbooks"][0]["phases"]["early"]["objectives"][
                "expand"
            ] = 11

        self.assert_error(mutate, "must be within 0..10")

    def test_policy_enum_value(self) -> None:
        def mutate(data):
            data["playbooks"][0]["phases"]["early"]["policies"]["economy"][
                "tax_policy"
            ] = "wild"

        self.assert_error(mutate, "not in")

    def test_policy_value_type(self) -> None:
        def mutate(data):
            rule = data["playbooks"][0]["rules"][3]
            rule["then"]["set"]["economy.mine_target"] = "many"

        self.assert_error(mutate, "expects an integer")

    def test_mission_constant_mismatch(self) -> None:
        def mutate(data):
            data["action_bindings"]["mission.lay_mines"]["value"] = 99

        self.assert_error(mutate, "does not match")

    def test_implemented_probe_missing_from_code(self) -> None:
        bundle = load_playbooks(PLAYBOOKS)
        report = validate_playbooks(bundle, probe_names=[])
        messages = [item.message for item in report.errors]
        self.assertTrue(
            any("marked implemented but missing" in m for m in messages),
            messages,
        )

    def test_no_probe_and_no_reason(self) -> None:
        def mutate(data):
            rule = data["playbooks"][0]["rules"][0]
            rule["probes"] = []
            rule["expected"] = []
            rule.pop("no_probe_reason", None)

        self.assert_error(mutate, "no no_probe_reason")

    def test_unknown_target_scope_is_rejected(self) -> None:
        data = real_data()
        data["playbooks"][0]["rules"][0]["target_scope"] = "per-object"
        with self.assertRaises(PlaybookError) as caught:
            bundle_from(data)
        self.assertIn("target_scope must be one of", str(caught.exception))

    def test_object_target_scope_on_global_rule_is_an_error(self) -> None:
        def mutate(data):
            rule = next(
                rule
                for rule in data["playbooks"][0]["rules"]
                if rule["scope"] == "global"
            )
            rule["target_scope"] = "object"

        self.assert_error(
            mutate, "target_scope 'object' needs an object rule scope"
        )

    def test_object_target_scope_on_object_rules_is_clean(self) -> None:
        bundle = load_playbooks(PLAYBOOKS)
        report = validate_playbooks(bundle)
        self.assertFalse(
            [
                item
                for item in report.errors
                if "target_scope" in item.message
            ]
        )

    def test_unknown_extension_is_preserved(self) -> None:
        data = real_data()
        data["playbooks"][0]["rules"][0]["x_future"] = {"a": 1}
        bundle = bundle_from(data)
        self.assertEqual(
            bundle.playbooks[0].rules[0].extra,
            {"x_future": {"a": 1}},
        )
        report = validate_playbooks(bundle)
        self.assertTrue(
            any(
                "unknown key(s) preserved: x_future" in item.message
                for item in report.warnings
            )
        )

    def test_tautology_warning(self) -> None:
        _, _, warnings = self.report_for(
            lambda data: data["playbooks"][0]["rules"][0].update(
                {"when": "1 == 1"}
            )
        )
        self.assertTrue(
            any("always true" in message for message in warnings), warnings
        )

    def test_contradiction_warning(self) -> None:
        _, _, warnings = self.report_for(
            lambda data: data["playbooks"][0]["rules"][0].update(
                {"when": "turn < 5 and turn > 10"}
            )
        )
        self.assertTrue(
            any("contradictory bounds" in message for message in warnings),
            warnings,
        )


class ExpressionStringLiteralTest(unittest.TestCase):
    """Quoted string literals in the shared expression grammar."""

    FEATURES = ("planet_native_type", "planet_has_natives")

    def test_double_and_single_quotes(self) -> None:
        for text in (
            'planet_native_type == "avian"',
            "planet_native_type == 'avian'",
        ):
            with self.subTest(text=text):
                expr = parse_feature_expression(text, self.FEATURES)
                self.assertTrue(expr.evaluate({"planet_native_type": "avian"}))
                self.assertFalse(
                    expr.evaluate({"planet_native_type": "insectoid"})
                )

    def test_string_list_membership(self) -> None:
        expr = parse_feature_expression(
            'planet_native_type in ["humanoid", "silicoid"]', self.FEATURES
        )
        self.assertTrue(expr.evaluate({"planet_native_type": "humanoid"}))
        self.assertTrue(expr.evaluate({"planet_native_type": "silicoid"}))
        self.assertFalse(expr.evaluate({"planet_native_type": "avian"}))

    def test_quoted_text_is_not_a_feature_reference(self) -> None:
        # 'avian' is not declared as a feature: the quoted text is a value.
        expr = parse_feature_expression(
            'planet_native_type == "avian"', self.FEATURES
        )
        self.assertTrue(expr.evaluate({"planet_native_type": "avian"}))

    def test_escaped_quote(self) -> None:
        expr = parse_feature_expression(
            'planet_native_type == "a\\"b"', self.FEATURES
        )
        self.assertTrue(expr.evaluate({"planet_native_type": 'a"b'}))

    def test_unterminated_string_is_an_error(self) -> None:
        with self.assertRaises(PlaybookError):
            parse_feature_expression(
                'planet_native_type == "avian', self.FEATURES
            )

    def test_specificity_counts_a_string_comparison(self) -> None:
        data = real_data()
        rule = data["playbooks"][0]["rules"][0]
        rule["when"] = 'turn >= 1 and planet_native_type == "avian"'
        data["feature_vocabulary"]["extended"]["planet_native_type"] = {
            "type": "string",
            "source": "rst",
            "availability": "planet",
        }
        bundle = bundle_from(data)
        parsed = bundle.find_rule(rule["id"])
        assert parsed is not None
        expected = 2 + (1 if parsed.unless else 0)
        self.assertEqual(
            rule_specificity(parsed, bundle.feature_vocabulary), expected
        )


class FuzzTest(unittest.TestCase):
    def test_same_seed_same_report(self) -> None:
        bundle = load_playbooks(PLAYBOOKS)
        first = fuzz_playbooks(bundle, seed=7, samples=50)
        second = fuzz_playbooks(bundle, seed=7, samples=50)
        self.assertEqual(first.to_dict(), second.to_dict())

    def test_detects_equal_priority_conflict(self) -> None:
        data = real_data()
        rules = data["playbooks"][0]["rules"]
        first = copy.deepcopy(rules[0])
        second = copy.deepcopy(rules[0])
        first["id"] = "PB-GEN-EXP-901"
        second["id"] = "PB-GEN-EXP-902"
        first["when"] = "turn >= 1"
        second["when"] = "turn >= 1"
        first["priority"] = second["priority"] = 500
        first["scope"] = second["scope"] = "global"
        first["then"] = {"set": {"economy.tax_policy": "growth"}}
        second["then"] = {"set": {"economy.tax_policy": "max"}}
        rules.extend([first, second])
        report = fuzz_playbooks(bundle_from(data), seed=1, samples=20)
        self.assertTrue(report.conflicts, report.to_dict())

    def test_detects_unbound_action(self) -> None:
        data = real_data()
        data["playbooks"][0]["rules"][0]["then"]["actions"].append(
            "build.nope"
        )
        report = fuzz_playbooks(bundle_from(data), seed=1, samples=5)
        self.assertIn("build.nope", report.unbound_actions)

    def test_rejects_zero_samples(self) -> None:
        bundle = load_playbooks(PLAYBOOKS)
        with self.assertRaises(PlaybookError):
            fuzz_playbooks(bundle, samples=0)


class CliTest(unittest.TestCase):
    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess:
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(ROOT)
        return subprocess.run(
            [sys.executable, "-m", "vgap_bot.playbook", *arguments],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_validate_real_corpus(self) -> None:
        result = self.run_cli("validate", str(PLAYBOOKS))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OK: 0 error(s)", result.stdout)

    def test_validate_with_fuzz(self) -> None:
        result = self.run_cli(
            "validate", str(PLAYBOOKS), "--fuzz", "--samples", "50"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("fuzz seed=", result.stdout)

    def test_validate_broken_file_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.json"
            path.write_text("{not json", encoding="utf-8")
            result = self.run_cli("validate", str(path))
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid JSON", result.stderr)

    def test_validate_missing_file_exits_2(self) -> None:
        result = self.run_cli("validate", "/nonexistent/playbook.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("file not found", result.stderr)

    def test_compile_json(self) -> None:
        result = self.run_cli(
            "compile",
            str(PLAYBOOKS),
            "--playbook-id",
            "fed-torp-refit-v0",
            "--json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["profile"]["id"], "fed-torp-refit-v0")
        self.assertEqual(payload["profile"]["race"], 1)

    def test_compile_unknown_playbook_exits_2(self) -> None:
        result = self.run_cli(
            "compile", str(PLAYBOOKS), "--playbook-id", "nope-v0"
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)


class FormatTest(unittest.TestCase):
    def test_format_constant(self) -> None:
        self.assertEqual(real_data()["format"], FORMAT)


if __name__ == "__main__":
    unittest.main()
