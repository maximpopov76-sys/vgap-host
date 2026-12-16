"""Tests for ``vgap_bot.decision_bench``.

The matching, rendering and RST-building tests use hand-written records in
exactly the shapes ``run_scenario`` collects.  The planner tests run the real
``PlayerBot`` on the synthetic standard start.  The ladder test keeps
``run_ladder`` itself real and replaces only the per-turn step and the PHost
engine, so the stop-at-first-FAIL behaviour is what is exercised.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_bot.convergence import apply_gate, audit_turn
from vgap_bot.decision_bench import (
    BASIC_SCENARIOS,
    Expectation,
    LadderRaceResult,
    LadderTurnResult,
    Scenario,
    ScenarioResult,
    _turn1_failures,
    build_rst_from_scenario,
    check_expectation,
    render_result_markdown,
    run_ladder,
    run_scenario,
    scenario_markdown,
    standard_start_state,
)
from vgap_bot.military import MilitarySettings, contract_state_path
from vgap_bot.model import TrnCommand
from vgap_bot.player import PlayerBot
from vgap_bot.world import World

#: Any inline HTML tag (the reports must be plain Markdown).
HTML_TAG = re.compile(r"<[A-Za-z/][^>]*>")


def make_actual(**overrides) -> dict:
    """The minimum plan record ``check_expectation`` reads.

    ``gate_mode`` defaults to ``warn`` so the generic strict-gate checks do
    not add noise to the matching tests.
    """
    actual = {
        "builds": [],
        "tech_orders": [],
        "planet_orders": [],
        "ship_commands": [],
        "rejected_decisions": [],
        "gate_mode": "warn",
    }
    actual.update(overrides)
    return actual


@contextlib.contextmanager
def real_plan():
    """A real ``PlayerBot.plan`` of the standard start, cleaned up after."""
    built = build_rst_from_scenario(
        Scenario(id="red-team", description="", state=standard_start_state())
    )
    try:
        with mock.patch.dict(
            os.environ, {"VGAP_CONVERGENCE_GATE": "warn"}
        ):
            plan = PlayerBot(decisions_dir=None).plan(built.rst)
        yield plan
    finally:
        built.cleanup()


# ---------------------------------------------------------------------------
# Expectation matching
# ---------------------------------------------------------------------------
class ExpectationMatchingTests(unittest.TestCase):
    def test_must_include_found_and_missing(self):
        actual = make_actual(
            ship_commands=[
                {"actor": "ship", "name": "mission", "role": "scout", "value": 1}
            ]
        )
        found = Expectation(
            must_include=[
                {"actor": "ship", "name": "mission", "role": "scout"}
            ]
        )
        self.assertEqual(check_expectation(actual, [], {}, found), [])

        missing = Expectation(
            must_include=[
                {"actor": "ship", "name": "mission", "role": "transport"}
            ]
        )
        mismatches = check_expectation(actual, [], {}, missing)
        self.assertTrue(
            any("must_include not found" in item for item in mismatches),
            mismatches,
        )

    def test_must_exclude_catches_forbidden_command(self):
        actual = make_actual(
            builds=[
                {
                    "kind": "build",
                    "actor": "base",
                    "actor_id": 17,
                    "name": "base_build",
                    "hull": 16,
                }
            ]
        )
        expectation = Expectation(
            must_exclude=[
                {"actor": "base", "name": "base_build", "hull": [17, 16, 3, 8]}
            ]
        )
        mismatches = check_expectation(actual, [], {}, expectation)
        self.assertTrue(
            any("must_exclude matched" in item for item in mismatches),
            mismatches,
        )
        self.assertTrue(any("base_build" in item for item in mismatches))

    def test_must_exclude_catches_rejected_decision(self):
        actual = make_actual(
            rejected_decisions=[
                {
                    "kind": "rejected",
                    "actor": "base",
                    "actor_id": 17,
                    "name": "base_build",
                    "hull": 3,
                }
            ]
        )
        expectation = Expectation(
            must_exclude=[{"actor": "base", "name": "base_build", "hull": 3}]
        )
        mismatches = check_expectation(actual, [], {}, expectation)
        self.assertTrue(
            any("must_exclude matched" in item for item in mismatches),
            mismatches,
        )

    def test_hull_list_matches_any_entry(self):
        with self.subTest(hull=16, listed=True):
            actual = make_actual(
                builds=[
                    {
                        "kind": "build",
                        "actor": "base",
                        "name": "base_build",
                        "hull": 16,
                    }
                ]
            )
            expectation = Expectation(
                must_exclude=[
                    {
                        "actor": "base",
                        "name": "base_build",
                        "hull": [17, 16, 3, 8],
                    }
                ]
            )
            self.assertTrue(check_expectation(actual, [], {}, expectation))
        with self.subTest(hull=16, listed=False):
            actual = make_actual(
                builds=[
                    {
                        "kind": "build",
                        "actor": "base",
                        "name": "base_build",
                        "hull": 16,
                    }
                ]
            )
            expectation = Expectation(
                must_exclude=[
                    {"actor": "base", "name": "base_build", "hull": [17, 3]}
                ]
            )
            self.assertEqual(check_expectation(actual, [], {}, expectation), [])

    def test_required_nodes_searches_meet_top_and_bottom(self):
        actual = make_actual(
            audit={
                "proofs": [
                    {
                        "meet_node": "P1.build_first_wave",
                        "top_path": ["G0", "P1_recon"],
                        "bottom_path": ["P1_recon", "P1.build_first_wave"],
                        "violated": [],
                    }
                ]
            }
        )
        # One id per source: meet_node, top_path and bottom_path.
        found = Expectation(
            required_nodes=["P1.build_first_wave", "G0", "P1_recon"]
        )
        self.assertEqual(check_expectation(actual, [], {}, found), [])

        missing = Expectation(required_nodes=["X.emergency_evac"])
        mismatches = check_expectation(actual, [], {}, missing)
        self.assertTrue(
            any("required node" in item for item in mismatches), mismatches
        )

    def test_required_constraints_searches_violated_rule_ref_reason_inputs(self):
        with self.subTest(source="violated"):
            actual = make_actual(
                audit={
                    "proofs": [
                        {
                            "meet_node": None,
                            "top_path": [],
                            "bottom_path": [],
                            "violated": ["C_ATOMIC_TECH"],
                        }
                    ]
                }
            )
            expectation = Expectation(
                required_constraints=["C_ATOMIC_TECH"]
            )
            self.assertEqual(check_expectation(actual, [], {}, expectation), [])

        with self.subTest(source="rule_ref/reason"):
            justification = [
                {
                    "rule_ref": ["C_ROLE_CONTRACT"],
                    "reason": "the evac needs C_EMERGENCY_EVIDENCE",
                }
            ]
            expectation = Expectation(
                required_constraints=[
                    "C_ROLE_CONTRACT",
                    "C_EMERGENCY_EVIDENCE",
                ]
            )
            self.assertEqual(
                check_expectation(make_actual(), justification, {}, expectation),
                [],
            )

        with self.subTest(source="inputs"):
            # _plan_audit flattens decision inputs into constraint_text.
            actual = make_actual(
                audit={
                    "proofs": [],
                    "constraint_text": ["note from inputs: C_FIRST_WAVE_HULL"],
                }
            )
            expectation = Expectation(
                required_constraints=["C_FIRST_WAVE_HULL"]
            )
            self.assertEqual(check_expectation(actual, [], {}, expectation), [])

        mismatches = check_expectation(
            make_actual(), [], {}, Expectation(required_constraints=["C_NOPE"])
        )
        self.assertTrue(
            any("required constraint" in item for item in mismatches),
            mismatches,
        )

    def test_required_alternatives_searches_alternatives_and_reason(self):
        with self.subTest(source="audit alternative_text"):
            actual = make_actual(
                audit={"proofs": [], "alternative_text": ["hull17 too heavy"]}
            )
            expectation = Expectation(required_alternatives=["hull17"])
            self.assertEqual(check_expectation(actual, [], {}, expectation), [])

        with self.subTest(source="justification"):
            justification = [
                {
                    "alternatives": [
                        {"option": "hull3", "why_not": "no big need"}
                    ],
                    "reason": "hull16 is too big for the first wave",
                }
            ]
            expectation = Expectation(
                required_alternatives=["hull3", "hull16"]
            )
            self.assertEqual(
                check_expectation(make_actual(), justification, {}, expectation),
                [],
            )

        mismatches = check_expectation(
            make_actual(), [], {}, Expectation(required_alternatives=["hull8"])
        )
        self.assertTrue(
            any("required alternative" in item for item in mismatches),
            mismatches,
        )

    def test_convergence_exact_mismatch_and_missing_key(self):
        convergence = {
            "command_convergence_pct": 100.0,
            "orphan_commands": 0,
        }
        exact = Expectation(
            convergence={
                "command_convergence_pct": 100.0,
                "orphan_commands": 0,
            }
        )
        self.assertEqual(
            check_expectation(make_actual(), [], convergence, exact), []
        )

        wrong = Expectation(convergence={"command_convergence_pct": 99.0})
        mismatches = check_expectation(make_actual(), [], convergence, wrong)
        self.assertTrue(
            any(
                "convergence: command_convergence_pct=100.0, expected 99.0"
                in item
                for item in mismatches
            ),
            mismatches,
        )

        missing = Expectation(convergence={"unmet_obligations": 0})
        mismatches = check_expectation(make_actual(), [], convergence, missing)
        self.assertTrue(
            any("'unmet_obligations' missing" in item for item in mismatches),
            mismatches,
        )

    def test_unknown_include_key_is_a_mismatch_not_a_silent_pass(self):
        for kind in ("must_include", "must_exclude"):
            with self.subTest(kind=kind):
                expectation = Expectation(**{kind: [{"actor": "base", "hul": 17}]})
                mismatches = check_expectation(make_actual(), [], {}, expectation)
                self.assertTrue(mismatches)
                self.assertTrue(
                    any("unknown key" in item for item in mismatches),
                    mismatches,
                )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def demo_result(*, verdict="PASS", mismatches=()) -> ScenarioResult:
    actual = {
        "race": 1,
        "turn": 3,
        "gate_mode": "strict",
        "command_count": 2,
        "decision_count": 2,
        "builds": [
            {
                "kind": "build",
                "actor": "base",
                "actor_id": 17,
                "name": "base_build",
                "hull": 1,
                "hull_name": "Outrider",
                "engine": 7,
                "beam": 2,
                "beam_count": 1,
                "torp": 0,
                "role": "scout",
                "cost": {
                    "credits": 222,
                    "tritanium": 10,
                    "duranium": 20,
                    "molybdenum": 30,
                },
            }
        ],
        "deferred_builds": [
            {
                "kind": "build",
                "actor": "base",
                "actor_id": 17,
                "name": "base_build",
                "hull": 16,
                "hull_name": "Medium Freighter",
                "role": "transport",
            }
        ],
        "tech_orders": [
            {
                "kind": "command",
                "actor": "base",
                "actor_id": 17,
                "name": "base_engines",
                "tech": "E",
                "value": 7,
            }
        ],
        "planet_orders": [
            {
                "kind": "command",
                "actor": "planet",
                "actor_id": 17,
                "name": "factories",
                "value": 10,
            }
        ],
        "ship_commands": [
            {
                "kind": "command",
                "actor": "ship",
                "actor_id": 5,
                "name": "mission",
                "value": 1,
                "task": {
                    "role": "scout",
                    "mission": 1,
                    "speed": 7,
                    "target_id": 101,
                },
            }
        ],
        "rejected_decisions": [
            {
                "kind": "rejected",
                "actor": "base",
                "actor_id": 17,
                "name": "base_hulls",
                "reason": "tech without build",
                "gate_reason": "C_ATOMIC_TECH",
            }
        ],
    }
    justification = [
        {
            "actor": "base",
            "actor_id": 17,
            "name": "base_build",
            "value": 1,
            "reason": "first wave",
            "rule_ref": ["P1.build_first_wave"],
            "alternatives": [{"option": "hull17", "why_not": "too heavy"}],
            "convergence": {
                "verdict": "pass",
                "meet_node": "P1.build_first_wave",
                "top_path": ["G0", "P1_recon"],
                "bottom_path": ["P1.build_first_wave"],
                "violated": [],
            },
            "gate": "accepted",
        }
    ]
    convergence = {
        "command_convergence_pct": 100.0,
        "orphan_commands": 0,
        "failures": [
            {"reason": "orphan mission", "violated": ["C_ROLE_CONTRACT"]}
        ],
    }
    return ScenarioResult(
        scenario_id="demo",
        description="Demo scenario.",
        verdict=verdict,
        actual=actual,
        justification=justification,
        convergence=convergence,
        expectations={"none": True},
        mismatches=list(mismatches),
    )


class RenderingTests(unittest.TestCase):
    def test_result_markdown_has_sections_and_key_numbers(self):
        text = render_result_markdown(demo_result())
        for section in (
            "# Сценарий `demo`: PASS",
            "## Условия",
            "## Решение",
            "## Почему (дерево/ограничения/альтернативы)",
            "## Сходимость",
            "## PASS",
        ):
            self.assertIn(section, text)
        self.assertIn("Ход 3, раса 1, gate `strict`", text)
        self.assertIn("Команд: 2, решений: 2", text)
        self.assertIn("cost 222 mc / 10T 20D 30M", text)
        self.assertIn("hull 16 (Medium Freighter) role `transport`", text)
        self.assertIn("`base_engines` base #17 -> E7", text)
        self.assertIn("`factories` planet #17 = 10", text)
        self.assertIn(
            "`mission` ship #5 = 1 (role `scout`, mission 1, warp 7, "
            "target 101)",
            text,
        )
        self.assertIn("`base_hulls` base #17: C_ATOMIC_TECH", text)
        self.assertIn("alternative `hull17`: too heavy", text)
        self.assertIn("`command_convergence_pct` = 100.0", text)
        self.assertIn(
            "failure `orphan mission` (violated ['C_ROLE_CONTRACT'])", text
        )
        self.assertIn("Все ожидания выполнены.", text)
        self.assertIsNone(HTML_TAG.search(text), "rendered HTML tag")

    def test_result_markdown_fail_lists_mismatches(self):
        text = render_result_markdown(
            demo_result(
                verdict="FAIL",
                mismatches=["must_include not found: {'hull': 17}"],
            )
        )
        self.assertIn("# Сценарий `demo`: FAIL", text)
        self.assertIn("## FAIL", text)
        self.assertIn("Расхождения:", text)
        self.assertIn("- must_include not found", text)
        self.assertIsNone(HTML_TAG.search(text), "rendered HTML tag")

    def test_scenario_markdown_describes_state_and_expectation(self):
        scenario = Scenario(
            id="demo-state",
            description="Standard start probe.",
            state=standard_start_state(),
            expectation=Expectation(
                must_include=[{"actor": "base", "name": "base_build"}],
                must_exclude=[{"hull": 17}],
                required_nodes=["P1.build_first_wave"],
                required_constraints=["C_FIRST_WAVE_HULL"],
                required_alternatives=["hull17"],
                convergence={"orphan_commands": 0},
            ),
            tags=("basic", "turn1"),
        )
        text = scenario_markdown(scenario)
        self.assertIn("# Сценарий `demo-state`", text)
        self.assertIn("Standard start probe.", text)
        self.assertIn("Теги: basic, turn1", text)
        self.assertIn("## Состояние", text)
        self.assertIn("Ход 1, раса 1.", text)
        self.assertIn("Домашняя планета #17", text)
        self.assertIn("кредиты 10120", text)
        self.assertIn("supplies 505", text)
        self.assertIn("База #17", text)
        self.assertIn("Известные планеты на карте: 6.", text)
        self.assertIn("Корабли: 0.", text)
        self.assertIn("## Ожидаемое решение", text)
        self.assertIn("must_include", text)
        self.assertIn("узлы дерева: P1.build_first_wave", text)
        self.assertIn("gate: `strict`", text)
        self.assertIsNone(HTML_TAG.search(text), "rendered HTML tag")


# ---------------------------------------------------------------------------
# Scenario -> RST
# ---------------------------------------------------------------------------
class BuildRstTests(unittest.TestCase):
    def test_plain_scenario_populates_rst_records(self):
        state = {
            "race": 2,
            "turn": 7,
            "home_planet": {
                "id": 17,
                "position": [1000, 1000],
                "temp": 55,
                "credits": 123,
                "supplies": 45,
                "colonists": 900,
                "factories": 3,
                "mines": 4,
                "defposts": 5,
                "minerals": {"N": 10, "T": 20, "D": 30, "M": 40},
            },
            "base": {
                "id": 17,
                "planet_id": 17,
                "Etech": 2,
                "Htech": 3,
                "Wtech": 4,
                "Ttech": 5,
            },
            "map": [
                {"id": 50, "temp": 20, "position": [1100, 1000]},
                {"id": 51, "temp": 80, "position": [900, 1000]},
            ],
            "ships": [
                {
                    "id": 1,
                    "hull": 1,
                    "engine": 7,
                    "owner": 2,
                    "position": [1000, 1001],
                    "cargo": {"N": 12},
                },
                {"id": 2, "hull": 16, "engine": 9, "position": [1000, 999]},
            ],
        }
        built = build_rst_from_scenario(
            Scenario(id="rst", description="", state=state)
        )
        self.addCleanup(built.cleanup)
        rst = built.rst
        self.assertIsNone(built.planet_positions)
        self.assertIsNone(rst.path)

        self.assertEqual((rst.general.player, rst.general.turn), (2, 7))

        home = next(planet for planet in rst.planets if planet.Id == 17)
        self.assertEqual(home.pNum, 2)
        self.assertEqual(home.temp, 55)
        base = rst.bases[0]
        self.assertEqual((base.baseID, base.pNum), (17, 2))
        self.assertEqual(base.Etech, 2)

        map_planet = next(planet for planet in rst.planets if planet.Id == 50)
        self.assertEqual(map_planet.pNum, 0)
        self.assertEqual(
            sorted(planet.Id for planet in rst.planets), [17, 50, 51]
        )

        positions = {
            target.id: (target.x, target.y)
            for target in rst.targets
            if target.hull == 0
        }
        self.assertEqual(
            positions,
            {17: (1000, 1000), 50: (1100, 1000), 51: (900, 1000)},
        )

        ships = {ship.ID: ship for ship in rst.ships}
        self.assertEqual(ships[1].pNum, 2)
        # No explicit owner: the scenario race is used.
        self.assertEqual(ships[2].pNum, 2)
        self.assertEqual((ships[1].xShip, ships[1].yShip), (1000, 1001))
        self.assertEqual(ships[1].eleN, 12)
        self.assertEqual(rst.shipxy[0].owner, 2)
        self.assertEqual((rst.shipxy[0].x, rst.shipxy[0].y), (1000, 1001))
        self.assertEqual(rst.shipxy[1].owner, 2)

    def test_contracts_create_a_temp_sidecar_and_point_rst_path_there(self):
        state = {
            "race": 1,
            "turn": 3,
            "home_planet": {"id": 17},
            "ships": [{"id": 1, "hull": 1}],
            "contracts": {
                "1": {"role": "scout", "owner": "bench", "phase": "recon"}
            },
        }
        built = build_rst_from_scenario(
            Scenario(id="contracts", description="", state=state)
        )
        self.addCleanup(built.cleanup)
        self.assertIsNotNone(built.tempdir)
        self.assertIsNotNone(built.rst.path)
        self.assertEqual(built.rst.path.parent, built.tempdir)
        self.assertTrue(
            str(built.rst.path).startswith(tempfile.gettempdir()),
            built.rst.path,
        )
        sidecar = contract_state_path(
            World.from_rst(built.rst), MilitarySettings()
        )
        self.assertIsNotNone(sidecar)
        self.assertEqual(sidecar.parent, built.tempdir)
        self.assertTrue(sidecar.is_file(), sidecar)

        tempdir = built.tempdir
        built.cleanup()
        self.assertFalse(tempdir.exists())


# ---------------------------------------------------------------------------
# The real basic scenario
# ---------------------------------------------------------------------------
class RealScenarioTests(unittest.TestCase):
    def test_turn1_first_ship_race1_passes(self):
        scenario = BASIC_SCENARIOS["turn1_first_ship_race1"]
        result = run_scenario(scenario, scenario.expectation)
        self.assertEqual(result.verdict, "PASS", "\n".join(result.mismatches))

    def test_evac_scenarios_stay_pass(self):
        for name in ("evac_evidence_without_threat", "evac_evidence_with_threat"):
            with self.subTest(name):
                scenario = BASIC_SCENARIOS[name]
                result = run_scenario(scenario, scenario.expectation)
                self.assertEqual(
                    result.verdict, "PASS", "\n".join(result.mismatches)
                )
                if name == "evac_evidence_with_threat":
                    unmet = {
                        item["id"]
                        for item in result.convergence.get("unmet", [])
                    }
                    self.assertNotIn("X.emergency_evac", unmet)
                    self.assertNotIn("P4.fleet_defense", unmet)
                else:
                    reasons = " ".join(
                        entry.get("gate_reason", "")
                        for entry in result.actual["rejected_decisions"]
                    )
                    self.assertIn("C_EMERGENCY_EVIDENCE", reasons)


# ---------------------------------------------------------------------------
# Red team on a real plan
# ---------------------------------------------------------------------------
class RedTeamTests(unittest.TestCase):
    def test_hull17_build_is_audited_failed_and_gated_out(self):
        with real_plan() as plan:
            for build in plan.military.builds:
                if build.order_hull:
                    build.hull = 17
                    build.engine = 9
                    build.beam = 0
                    build.beam_count = 0
                    build.role = "transport"
            planned = [command for command in plan.commands if command.code == 0x35]
            self.assertEqual(len(planned), 1)
            injected = TrnCommand.words(0x35, 17, 17, 9, 0, 0, 0, 0, 0)
            plan.commands[plan.commands.index(planned[0])] = injected
            decision = next(
                item
                for item in plan.decisions
                if (item.command or {}).get("name") == "base_build"
            )

            audit = audit_turn(plan)
            proof = next(item for item in audit.proofs if item.code == 0x35)
            self.assertEqual(proof.verdict, "fail")
            self.assertIn("C_FIRST_WAVE_HULL", proof.violated)
            self.assertGreaterEqual(audit.orphan_commands, 1)

            apply_gate(plan, audit, mode="strict")
            self.assertNotIn(injected, plan.commands)
            self.assertEqual(
                decision.inputs.get("convergence_gate"), "rejected"
            )
            self.assertIn(
                "C_FIRST_WAVE_HULL", decision.inputs.get("gate_reason", "")
            )

    def test_tech_order_without_build_is_audited_failed_and_gated_out(self):
        with real_plan() as plan:
            plan.military.builds = []
            plan.commands = [
                command for command in plan.commands if command.code != 0x35
            ]
            decision = next(
                item
                for item in plan.decisions
                if (item.command or {}).get("name") == "base_engines"
            )

            audit = audit_turn(plan)
            proof = next(item for item in audit.proofs if item.code == 0x29)
            self.assertEqual(proof.verdict, "fail")
            self.assertIn("C_ATOMIC_TECH", proof.violated)

            apply_gate(plan, audit, mode="strict")
            self.assertNotIn(0x29, [command.code for command in plan.commands])
            self.assertEqual(
                decision.inputs.get("convergence_gate"), "rejected"
            )
            self.assertIn(
                "C_ATOMIC_TECH", decision.inputs.get("gate_reason", "")
            )


# ---------------------------------------------------------------------------
# Turn-1 ladder policy is general, not race-1 specific
# ---------------------------------------------------------------------------
class TurnOnePolicyTests(unittest.TestCase):
    def _actual(self, **overrides) -> dict:
        actual = {
            "race": 2,
            "builds": [
                {
                    "hull": 1,
                    "engine": 7,
                    "beam": 2,
                    "beam_count": 1,
                    "role": "scout",
                }
            ],
            "deferred_builds": [],
            "base_orders": [{"name": "base_build"}],
            "tech_orders": [],
        }
        actual.update(overrides)
        return actual

    def test_any_race_with_a_valid_first_wave_scout_passes(self):
        # The same rule is used for race 1 and race 2: no hardcoded
        # Outrider/race-1 list.
        self.assertEqual(_turn1_failures(self._actual()), [])
        self.assertEqual(
            _turn1_failures(self._actual(race=1)), []
        )

    def test_transport_build_fails_the_first_wave_rule(self):
        failures = _turn1_failures(
            self._actual(
                builds=[
                    {
                        "hull": 16,
                        "engine": 9,
                        "beam": 0,
                        "beam_count": 0,
                        "role": "transport",
                    }
                ]
            )
        )
        self.assertTrue(
            any("transport" in item for item in failures), failures
        )

    def test_documented_deferral_is_allowed(self):
        failures = _turn1_failures(
            self._actual(
                builds=[],
                deferred_builds=[{"hull": 16, "engine": 0}],
                base_orders=[],
            )
        )
        self.assertEqual(failures, [])

    def test_tech_without_a_build_fails(self):
        failures = _turn1_failures(
            self._actual(
                builds=[],
                base_orders=[],
                tech_orders=[{"name": "base_engines", "tech": "E", "value": 7}],
            )
        )
        self.assertTrue(
            any("tech ordered without" in item for item in failures),
            failures,
        )


# ---------------------------------------------------------------------------
# Ladder: real run_ladder, mocked per-turn step and PHost
# ---------------------------------------------------------------------------
class _FakeEngine:
    """Counts host advances and reports the current turn."""

    def __init__(self, game_dir):
        self.game_dir = game_dir
        self.turn = 0
        self.run_calls = 0

    def run_turn(self):
        self.run_calls += 1
        self.turn += 1

    def current_turn(self):
        return self.turn


class LadderTests(unittest.TestCase):
    """``run_ladder`` with turn 1 PASS and turn 2 FAIL.

    Only the per-turn step, ``create_universe`` and the PHost engine are
    replaced.  The fake step mirrors the real one: a PASS turn submits its
    TRN and advances the host, a FAIL turn does neither.
    """

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        cls.out_dir = root / "out"
        cls.out_dir.mkdir()
        cls.game_dir = root / "game"
        cls.game_dir.mkdir()
        fizz = root / "FIZZ.BIN"
        fizz.write_bytes(b"")

        cls.readme_text = "# Ladder notes\n\nKeep this file.\n"
        (cls.out_dir / "README.md").write_text(
            cls.readme_text, encoding="utf-8"
        )
        cls.progress_seed = {"schema": "mini-stand/1", "note": "keep me"}
        (cls.out_dir / "progress.json").write_text(
            json.dumps(cls.progress_seed), encoding="utf-8"
        )

        cls.engine = _FakeEngine(cls.game_dir)
        cls.played: list[int] = []
        cls.races_seen: list[tuple[int, ...]] = []

        def fake_play(
            engine,
            game_dir,
            *,
            races,
            turn,
            strict,
            fizz,
            out_dir,
            bot_factory=PlayerBot,
        ):
            cls.played.append(turn)
            cls.races_seen.append(tuple(races))
            race_results = [
                LadderRaceResult(
                    race=number,
                    status="PASS",
                    convergence={"command_convergence_pct": 100.0},
                    failures=[],
                    commands=1,
                    rejected=0,
                    artifacts_dir=None,
                    metrics={"command_convergence_pct": 100.0},
                )
                for number in races
            ]
            if turn == 2:
                # A single failing race blocks the whole turn.
                race_results[1] = LadderRaceResult(
                    race=races[1],
                    status="FAIL",
                    convergence={
                        "command_convergence_pct": 50.0,
                        "orphan_commands": 1,
                    },
                    failures=[f"race {races[1]} does not converge"],
                    commands=1,
                    rejected=1,
                    artifacts_dir=None,
                    metrics={
                        "command_convergence_pct": 50.0,
                        "orphan_commands": 1,
                    },
                )
                return LadderTurnResult(
                    turn=turn,
                    status="FAIL",
                    convergence={
                        "command_convergence_pct": 50.0,
                        "orphan_commands": 1,
                    },
                    failures=[f"race {races[1]} does not converge"],
                    commands=1,
                    rejected=1,
                    artifacts_dir=None,
                    metrics={
                        "command_convergence_pct": 50.0,
                        "orphan_commands": 1,
                    },
                    races=race_results,
                    races_total=len(races),
                    passed_races=len(races) - 1,
                )
            # A PASS turn submits its TRN and advances the host.
            engine.run_turn()
            return LadderTurnResult(
                turn=turn,
                status="PASS",
                convergence={
                    "command_convergence_pct": 100.0,
                    "orphan_commands": 0,
                },
                failures=[],
                commands=2,
                rejected=0,
                artifacts_dir=None,
                metrics={"command_convergence_pct": 100.0},
                races=race_results,
                races_total=len(races),
                passed_races=len(races),
            )

        patches = [
            mock.patch(
                "vgap_bot.decision_bench._play_ladder_turn", side_effect=fake_play
            ),
            mock.patch("vgap_host.master.create_universe"),
            mock.patch(
                "vgap_host.phost.PhostEngine", return_value=cls.engine
            ),
        ]
        for patch in patches:
            patch.start()
            cls.addClassCleanup(patch.stop)
        cls.report = run_ladder(
            max_turns=5,
            out_dir=cls.out_dir,
            game_dir=cls.game_dir,
            fizz=fizz,
        )

    def test_gate_blocks_at_turn_2_and_no_later_turn_is_played(self):
        self.assertEqual(self.report.gate, "blocked_at_turn_2")
        self.assertEqual(self.report.passed_turns, 1)
        self.assertEqual(self.report.stopped_at, 2)
        self.assertEqual(
            [turn.status for turn in self.report.turns], ["PASS", "FAIL"]
        )
        # Only turns 1 and 2 were attempted, never turn 3.
        self.assertEqual(self.played, [1, 2])
        # Every turn plans all 11 races.
        self.assertEqual(self.report.races, list(range(1, 12)))
        self.assertTrue(
            all(races == tuple(range(1, 12)) for races in self.races_seen),
            self.races_seen,
        )
        # One failing race is enough to block the whole turn.
        self.assertEqual(self.report.turns[1].races_total, 11)
        self.assertEqual(self.report.turns[1].passed_races, 10)
        # run_turn: warm-up + the PASS turn; not the FAIL turn.
        self.assertEqual(self.engine.run_calls, 2)
        self.assertEqual(self.engine.current_turn(), 2)

    def test_progress_json_keeps_seed_keys_and_records_the_fail(self):
        progress = json.loads(
            (self.out_dir / "progress.json").read_text(encoding="utf-8")
        )
        self.assertEqual(progress["schema"], self.progress_seed["schema"])
        self.assertEqual(progress["note"], self.progress_seed["note"])
        self.assertEqual(progress["gate"], "blocked_at_turn_2")
        self.assertEqual(progress["current_turn"], 2)
        self.assertEqual(progress["passed_turns"], 1)
        self.assertEqual(progress["last_turn"]["turn"], 2)
        self.assertEqual(progress["last_turn"]["status"], "FAIL")
        self.assertEqual(progress["races_total"], 11)
        self.assertEqual(progress["passed_races_current_turn"], 10)

    def test_readme_in_out_dir_is_not_overwritten(self):
        self.assertEqual(
            (self.out_dir / "README.md").read_text(encoding="utf-8"),
            self.readme_text,
        )


if __name__ == "__main__":
    unittest.main()
