"""Unit and integration tests for ``vgap_bot.convergence``.

The unit tests use synthetic turn plans built from the real dataclasses
(``World``, ``EconomyPlan``, ``MilitaryPlan``, ``ShipTask``, ``HullBuild``)
and only the ``TurnPlan`` container / decision records are
``SimpleNamespace`` doubles, exactly as the convergence audit reads them.
The integration tests run the real ``PlayerBot`` on a private copy of
``games/G1`` (the source game directory is only read) in the ``warn``,
``strict`` and ``off`` gate modes.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vgap_bot import strategy_tree as st
from vgap_bot.convergence import (
    C_ATOMIC_TECH,
    C_EMERGENCY_EVIDENCE,
    C_ENGINE_ROLE,
    C_FIRST_WAVE_HULL,
    C_NO_EMPTY_FREIGHTER_SCOUT,
    C_ROLE_CONTRACT,
    C_TERRAFORMER_BIG_NEED,
    ConvergenceProof,
    TurnConvergence,
    active_phase,
    apply_gate,
    audit_turn,
    convergence_mode,
    derive_obligations,
)
from vgap_bot.decisions import TURN_SUMMARY_KIND
from vgap_bot.economy import EconomyPlan, PlanetPlan, ShipPlan
from vgap_bot.expansion import ExpansionPlan
from vgap_bot.military import BuildCost, HullBuild, MilitaryPlan, ShipTask, Threat
from vgap_bot.model import Base, Planet, RstFile, Ship, TrnCommand
from vgap_bot.player import PlayerBot
from vgap_bot.rst import parse_rst
from vgap_bot.ship_contracts import ContractBook, ShipContract
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"

#: The eight audit numbers copied into the turn-summary inputs.
CONVERGENCE_SUMMARY_KEYS = (
    "commands_total",
    "commands_converged",
    "command_convergence_pct",
    "obligations_required",
    "obligations_fulfilled",
    "obligation_coverage_pct",
    "orphan_commands",
    "unmet_obligations",
)

# ---------------------------------------------------------------------------
# Synthetic records (same shapes as tests/test_bot_military.py helpers)
# ---------------------------------------------------------------------------


def make_planet(pid: int = 1, owner: int = 1, **kwargs) -> WorldPlanet:
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    kwargs.setdefault("temp", 50)
    return WorldPlanet(planet=Planet(**kwargs), position=(100, 100))


def make_ship(ship_id: int = 1, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 100)
    kwargs.setdefault("yShip", 100)
    return Ship(**kwargs)


def make_base(base_id: int = 1, owner: int = 1, **kwargs) -> Base:
    kwargs.setdefault("baseID", base_id)
    kwargs.setdefault("pNum", owner)
    return Base(**kwargs)


def make_world(
    planets=(),
    ships=(),
    bases=(),
    *,
    player: int = 1,
    turn: int = 1,
    target_positions=None,
) -> World:
    planets = list(planets)
    ships = list(ships)
    bases = list(bases)
    return World(
        player=player,
        turn=turn,
        rst=RstFile(),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={base.baseID: base for base in bases},
        map=GameMap(target_positions=target_positions or {}),
    )


def decision(
    actor_kind: str,
    actor_id: int,
    code: int,
    value=None,
    *,
    kind: str = "decision",
    reason: str = "",
) -> SimpleNamespace:
    """The subset of ``vgap_bot.decisions.Decision`` the audit reads."""
    return SimpleNamespace(
        kind=kind,
        actor={"kind": actor_kind, "id": actor_id},
        command={"code": code, "name": f"0x{code:02X}", "value": value},
        inputs={},
        task={},
        reason=reason,
        summary=reason,
    )


def first_wave_build(
    hull: int = 1,
    engine: int = 7,
    beam: int = 2,
    role: str = "first_wave_scout",
    base_id: int = 1,
) -> HullBuild:
    return HullBuild(
        base_id=base_id,
        planet_id=base_id,
        hull=hull,
        role=role,
        engine=engine,
        beam=beam,
        beam_count=1,
        torp=0,
        torp_count=0,
        cost=BuildCost(),
    )


def scout_task(
    ship_id: int = 1,
    role: str = "first_wave_scout",
    mission: int = 1,
    reason: str = "first wave scout sweep",
) -> ShipTask:
    return ShipTask(
        ship_id=ship_id,
        role=role,
        mission=mission,
        waypoint=(10, 0),
        target_id=10,
        enemy=0,
        speed=5,
        reason=reason,
    )


def make_turn_plan() -> SimpleNamespace:
    """A valid s6004-like turn 1: recon, base build, scout, planet economy."""
    world = make_world(
        planets=[make_planet(1, supplies=100)],
        ships=[
            make_ship(1, hull=1, eng=7, eleN=100),  # Outrider scout
            make_ship(2, hull=17, eng=9, eleN=100, eleT=10),  # Large Freighter
        ],
        bases=[make_base(1, Etech=6, Htech=1, Wtech=1, Ttech=1)],
        # Four unoccupied planets with known positions -> first wave needed.
        target_positions={
            10: (10, 10),
            11: (20, 20),
            12: (30, 30),
            13: (40, 40),
        },
    )
    military = MilitaryPlan(
        builds=[first_wave_build()],
        tasks=[scout_task()],
        assignments={},
    )
    economy = EconomyPlan(
        planets=[
            PlanetPlan(
                planet_id=1,
                factories=10,
                mines=10,
                defposts=0,
                colonist_tax=0,
                native_tax=0,
            )
        ],
        ships=[ShipPlan(ship_id=2, unload_planet=1, unload={"T": 10})],
    )
    commands = [
        TrnCommand.words(0x35, 1, 1, 7, 2, 0, 0, 0, 0),  # base build
        TrnCommand.words(0x29, 1, 7),  # engine tech
        TrnCommand.words(0x02, 1, 5),  # scout speed
        TrnCommand.words(0x03, 1, 10, 0),  # scout waypoint
        TrnCommand.words(0x04, 1, 1),  # scout mission
        TrnCommand.words(0x16, 1, 10),  # planet factories
        TrnCommand.words(0x17, 1, 10),  # planet mines
        TrnCommand.words(0x10, 2, 5),  # cargo load (bookkeeping pair)
        TrnCommand.words(0x11, 2, 5),  # cargo unload (bookkeeping pair)
    ]
    decisions = [
        decision("base", 1, 0x35, None, reason="build first wave"),
        decision("base", 1, 0x29, 7, reason="X-Ray tech"),
        decision("ship", 1, 0x02, 5, reason="scout speed"),
        decision("ship", 1, 0x03, 10, reason="scout waypoint"),
        decision("ship", 1, 0x04, 1, reason="scout mission"),
        decision("planet", 1, 0x16, 10, reason="factories"),
        decision("planet", 1, 0x17, 10, reason="mines"),
        decision("ship", 2, 0x10, 5, kind="bookkeeping", reason="cargo load"),
        decision("ship", 2, 0x11, 5, kind="bookkeeping", reason="cargo unload"),
    ]
    return SimpleNamespace(
        world=world,
        economy=economy,
        military=military,
        expansion=ExpansionPlan(),
        commands=commands,
        decisions=decisions,
    )


def proof_for(conv, *, code: int, actor_kind: str, actor_id: int):
    matches = [
        proof
        for proof in conv.proofs
        if proof.code == code
        and proof.actor.get("kind") == actor_kind
        and proof.actor.get("id") == actor_id
    ]
    if not matches:
        raise AssertionError(
            f"no proof for 0x{code:02X} {actor_kind} {actor_id}"
        )
    return matches[0]


def add_ship(plan, ship) -> None:
    plan.world.ships[ship.ID] = WorldShip(ship)


def add_command(plan, command, record) -> None:
    plan.commands.append(command)
    plan.decisions.append(record)


def add_big_need_pair(plan) -> None:
    """Two owned big-need worlds: #2 needs cooling, #4 needs heating."""
    plan.world.planets[2] = make_planet(
        Id=2, owner=1, temp=96, natives=53873, nrace=1
    )
    plan.world.planets[4] = make_planet(
        Id=4, owner=1, temp=5, natives=53873, nrace=1
    )


def add_terraformer(
    plan,
    target_id: int,
    *,
    waypoint=(20, 0),
    reason: str | None = None,
) -> None:
    """Ship 3 is a terraformer flying to *target_id* (speed order only)."""
    add_ship(plan, make_ship(3, hull=3, eng=7, eleN=100))
    plan.military.tasks.append(
        ShipTask(
            ship_id=3,
            role="terraformer",
            mission=1,
            waypoint=waypoint,
            target_id=target_id,
            enemy=0,
            speed=5,
            reason=reason or f"idle: terraformer: fly to planet #{target_id}",
        )
    )
    add_command(
        plan,
        TrnCommand.words(0x02, 3, 5),
        decision("ship", 3, 0x02, 5, reason="terraform speed"),
    )


def obligations_by_id(plan, phase: str = "recon") -> dict:
    return {
        item["id"]: item
        for item in derive_obligations(
            plan.world,
            plan.economy,
            plan.military,
            plan.expansion,
            phase,
            {},
        )
    }


# ---------------------------------------------------------------------------
# Strategy tree
# ---------------------------------------------------------------------------


def mutated_tree(*changes) -> dict:
    """A copy of the real catalog with ``(node_id, fields)`` replacements."""
    nodes = dict(st.NODES)
    for node_id, fields in changes:
        nodes[node_id] = replace(nodes[node_id], **fields)
    return nodes


class StrategyTreeTests(unittest.TestCase):
    def test_real_catalog_is_valid(self):
        self.assertEqual(st.validate_tree(), [])
        self.assertEqual(st.tree_conflicts(), [])

    def test_path_to_root(self):
        self.assertEqual(
            st.path_to_root(st.O_P1_SCOUT_CYCLE),
            ("P1.scout_cycle", "P1_recon", "G0"),
        )

    def test_missing_parent_is_reported(self):
        nodes = mutated_tree(
            (st.O_P1_SCOUT_CYCLE, {"parent": "P9_missing"})
        )
        errors = st.validate_tree(nodes)
        self.assertTrue(errors)
        self.assertTrue(any("missing parent" in error for error in errors))

    def test_cycle_between_two_phases_is_reported(self):
        nodes = mutated_tree(
            (st.P1_RECON, {"parent": st.X_EMERGENCY_EVAC}),
            (st.X_EMERGENCY_EVAC, {"parent": st.P1_RECON}),
        )
        errors = st.validate_tree(nodes)
        self.assertTrue(any(error.startswith("cycle") for error in errors), errors)

    def test_obligation_phase_must_match_parent(self):
        nodes = mutated_tree(
            (st.O_P1_SCOUT_CYCLE, {"phase": st.P2_COLONIZATION})
        )
        errors = st.validate_tree(nodes)
        self.assertTrue(
            any("parent phase" in error for error in errors), errors
        )

    def test_sibling_obligations_need_unique_priority(self):
        shared = st.NODES[st.O_P1_BUILD_FIRST_WAVE].priority
        nodes = mutated_tree((st.O_P1_SCOUT_CYCLE, {"priority": shared}))
        errors = st.validate_tree(nodes)
        self.assertTrue(
            any("priority conflict" in error for error in errors), errors
        )

    def test_invalid_kind_is_reported(self):
        nodes = mutated_tree((st.O_P1_SCOUT_CYCLE, {"kind": "banana"}))
        errors = st.validate_tree(nodes)
        self.assertTrue(
            any("invalid kind" in error for error in errors), errors
        )

    def test_tree_conflicts_checks_constraint_placement(self):
        # validate_tree only sees a valid path to G0; tree_conflicts knows a
        # global constraint must hang directly under the root.
        nodes = mutated_tree((st.C_ENGINE_ROLE, {"parent": st.P1_RECON}))
        self.assertEqual(st.validate_tree(nodes), [])
        conflicts = st.tree_conflicts(nodes)
        self.assertTrue(
            any("global constraint must hang under" in item for item in conflicts),
            conflicts,
        )

    def test_assert_valid_tree_raises_value_error(self):
        nodes = mutated_tree(
            (st.O_P1_SCOUT_CYCLE, {"parent": "P9_missing"})
        )
        with self.assertRaises(ValueError) as caught:
            st.assert_valid_tree(nodes)
        self.assertIn("invalid strategy tree", str(caught.exception))


# ---------------------------------------------------------------------------
# TurnConvergence payload
# ---------------------------------------------------------------------------


class TurnConvergencePayloadTests(unittest.TestCase):
    def test_to_dict_has_eight_metrics_and_failures_without_proofs(self):
        convergence = TurnConvergence(
            commands_total=2,
            commands_converged=1,
            command_convergence_pct=50.0,
            obligations_required=3,
            obligations_fulfilled=2,
            obligation_coverage_pct=66.67,
            orphan_commands=1,
            unmet_obligations=1,
            failures=[{"reason": "orphan"}],
            proofs=[ConvergenceProof(command_index=0, verdict="pass")],
        )
        payload = convergence.to_dict()
        self.assertEqual(
            set(payload),
            {
                "commands_total",
                "commands_converged",
                "command_convergence_pct",
                "obligations_required",
                "obligations_fulfilled",
                "obligation_coverage_pct",
                "orphan_commands",
                "unmet_obligations",
                "unmet",
                "failures",
            },
        )
        self.assertEqual(len(payload), 10)
        self.assertNotIn("proofs", payload)
        self.assertEqual(payload["failures"], [{"reason": "orphan"}])
        self.assertEqual(payload["unmet"], [])


# ---------------------------------------------------------------------------
# Audit of the valid plan
# ---------------------------------------------------------------------------


class AuditValidPlanTests(unittest.TestCase):
    def test_valid_plan_fully_converges(self):
        plan = make_turn_plan()
        self.assertEqual(
            active_phase(plan.world, plan.economy, plan.military), "recon"
        )
        convergence = audit_turn(plan, contracts={})
        # Actual numbers of the synthetic s6004-like plan: 9 commands,
        # 4 required obligations (first wave, scout cycle, home economy,
        # bookkeeping), all fulfilled.
        self.assertEqual(convergence.commands_total, 9)
        self.assertEqual(convergence.commands_converged, 9)
        self.assertEqual(convergence.command_convergence_pct, 100.0)
        self.assertEqual(convergence.obligations_required, 4)
        self.assertEqual(convergence.obligations_fulfilled, 4)
        self.assertEqual(convergence.obligation_coverage_pct, 100.0)
        self.assertEqual(convergence.orphan_commands, 0)
        self.assertEqual(convergence.unmet_obligations, 0)
        self.assertEqual(convergence.failures, [])

    def test_every_pass_proof_meets_an_active_obligation(self):
        plan = make_turn_plan()
        convergence = audit_turn(plan, contracts={})
        obligations = derive_obligations(
            plan.world,
            plan.economy,
            plan.military,
            plan.expansion,
            "recon",
            {},
        )
        active_nodes = {
            item["node_id"]
            for item in obligations
            if item["required"] and not item["deferred"]
        }
        passing = [
            proof for proof in convergence.proofs if proof.verdict == "pass"
        ]
        self.assertEqual(len(passing), convergence.commands_total)
        for proof in passing:
            self.assertIsNotNone(proof.meet_node, proof)
            self.assertIn(proof.meet_node, active_nodes, proof)


# ---------------------------------------------------------------------------
# Synthetic bad cases
# ---------------------------------------------------------------------------


class AuditBadCaseTests(unittest.TestCase):
    def test_large_freighter_as_first_wave_build_is_orphan(self):
        plan = make_turn_plan()
        plan.military.builds = [
            first_wave_build(hull=17, engine=9, beam=0, role="transport")
        ]
        plan.commands[0] = TrnCommand.words(0x35, 1, 9, 9, 0, 0, 0, 0, 0)
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x35, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_FIRST_WAVE_HULL, proof.violated)
        self.assertIsNone(proof.meet_node)
        self.assertGreaterEqual(convergence.orphan_commands, 1)

    def test_tech_order_without_build_is_atomic_tech(self):
        plan = make_turn_plan()
        plan.military.builds = []
        del plan.commands[0]
        del plan.decisions[0]
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x29, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_ATOMIC_TECH, proof.violated)
        self.assertIsNone(proof.meet_node)

    def test_terraformer_without_big_need_fails(self):
        with self.subTest(kind="task"):
            plan = make_turn_plan()
            add_ship(plan, make_ship(3, hull=3, eng=7, eleN=100))
            plan.military.tasks.append(
                ShipTask(
                    ship_id=3,
                    role="terraformer",
                    mission=1,
                    waypoint=(10, 0),
                    target_id=1,
                    enemy=0,
                    speed=5,
                    reason="terraform home",
                )
            )
            add_command(
                plan,
                TrnCommand.words(0x02, 3, 5),
                decision("ship", 3, 0x02, 5, reason="terraform speed"),
            )
            convergence = audit_turn(plan, contracts={})
            proof = proof_for(
                convergence, code=0x02, actor_kind="ship", actor_id=3
            )
            self.assertEqual(proof.verdict, "fail")
            self.assertIn(C_TERRAFORMER_BIG_NEED, proof.violated)

        with self.subTest(kind="build"):
            plan = make_turn_plan()
            plan.military.builds = [
                first_wave_build(hull=3, engine=7, beam=2, role="terraformer")
            ]
            convergence = audit_turn(plan, contracts={})
            proof = proof_for(
                convergence, code=0x35, actor_kind="base", actor_id=1
            )
            self.assertEqual(proof.verdict, "fail")
            self.assertIn(C_TERRAFORMER_BIG_NEED, proof.violated)

    def test_terraformer_build_for_remote_big_need_planet_passes(self):
        """Build base may differ from the big-need planet it serves."""
        plan = make_turn_plan()
        # Planet 1 is the build base (mild). Planet 2 is a real big-need world.
        plan.world.planets[2] = make_planet(
            Id=2, owner=1, temp=10, natives=53873, nrace=1
        )
        plan.military.builds = [
            replace(
                first_wave_build(hull=3, engine=7, beam=2, role="terraformer"),
                target_planet_id=2,
                reason=(
                    "Terraformer imperative/big need: planet #2 temp 10 -> 50; "
                    "build BOHEMIAN CLASS SURVEY SHIP"
                ),
            )
        ]
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x35, actor_kind="base", actor_id=1)
        self.assertNotIn(C_TERRAFORMER_BIG_NEED, proof.violated)

    def test_terraformer_build_targeting_mild_planet_still_fails(self):
        """A named target planet must itself be a big need."""
        plan = make_turn_plan()
        plan.world.planets[2] = make_planet(
            Id=2, owner=1, temp=23, natives=53873, nrace=1
        )
        plan.military.builds = [
            replace(
                first_wave_build(hull=3, engine=7, beam=2, role="terraformer"),
                target_planet_id=2,
                reason="Terraformer imperative/big need: planet #2 temp 23 -> 50",
            )
        ]
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x35, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_TERRAFORMER_BIG_NEED, proof.violated)

    def test_terraformer_work_keeps_big_need_active_with_higher_work(self):
        """Real terraformer work beats the deferral next to first-wave work."""
        plan = make_turn_plan()
        add_big_need_pair(plan)
        add_terraformer(plan, target_id=2)
        p2 = obligations_by_id(plan)["P2.terraformer_big_need"]
        self.assertTrue(p2["required"])
        self.assertFalse(p2["deferred"])
        # Only the cool direction is served: the obligation stays unmet.
        self.assertFalse(p2["fulfilled"])
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=3)
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.meet_node, "P2.terraformer_big_need")

    def test_big_need_without_terraformer_work_stays_deferred(self):
        """No terraformer order: first-wave work still defers P2."""
        plan = make_turn_plan()
        add_big_need_pair(plan)
        add_ship(plan, make_ship(3, hull=3, eng=7, eleN=100))
        add_command(
            plan,
            TrnCommand.words(0x02, 3, 5),
            decision("ship", 3, 0x02, 5, reason="terraform speed"),
        )
        p2 = obligations_by_id(plan)["P2.terraformer_big_need"]
        self.assertTrue(p2["required"])
        self.assertTrue(p2["deferred"])
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=3)
        self.assertEqual(proof.verdict, "fail")
        self.assertIsNone(proof.meet_node)
        self.assertGreaterEqual(convergence.orphan_commands, 1)

    def test_terraformer_work_in_recon_keeps_big_need_active(self):
        """Recon alone used to defer P2; terraformer work keeps it active."""
        plan = make_turn_plan()
        add_big_need_pair(plan)
        plan.military.builds = []
        plan.military.tasks = []
        add_terraformer(plan, target_id=2)
        p2 = obligations_by_id(plan)["P2.terraformer_big_need"]
        self.assertTrue(p2["required"])
        self.assertFalse(p2["deferred"])
        self.assertFalse(p2["fulfilled"])
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=3)
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.meet_node, "P2.terraformer_big_need")

    def test_recon_combat_task_still_fails_fleet_defense(self):
        """The P2 change must not weaken P4 in recon."""
        plan = make_turn_plan()
        add_ship(plan, make_ship(5, hull=10, eng=7, eleN=100))
        plan.military.tasks.append(
            ShipTask(
                ship_id=5,
                role="warship",
                mission=4,
                waypoint=(20, 0),
                target_id=11,
                enemy=2,
                speed=5,
                reason="kill the intruder",
            )
        )
        add_command(
            plan,
            TrnCommand.words(0x04, 5, 4),
            decision("ship", 5, 0x04, 4, reason="intercept"),
        )
        p4 = obligations_by_id(plan)["P4.fleet_defense"]
        self.assertFalse(p4["required"])
        self.assertTrue(p4["deferred"])
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x04, actor_kind="ship", actor_id=5)
        self.assertEqual(proof.verdict, "fail")
        self.assertEqual(proof.meet_node, "P4.fleet_defense")
        self.assertGreaterEqual(convergence.orphan_commands, 1)

    def test_terraformer_waypoint_resolves_big_need_target(self):
        """A task whose target_id was dropped still serves via its waypoint."""
        plan = make_turn_plan()
        plan.world.planets[347] = replace(
            make_planet(Id=347, owner=1, temp=96, natives=53873, nrace=1),
            position=(2050, 1410),
        )
        add_terraformer(
            plan,
            0,
            waypoint=(2050, 1410),
            reason=(
                "idle: support: terraformer hull (HULLFUNC): "
                "planet #347 temp 96 -> 50 for fastest growth"
            ),
        )
        p2 = obligations_by_id(plan)["P2.terraformer_big_need"]
        self.assertTrue(p2["required"])
        self.assertFalse(p2["deferred"])
        # The waypoint proves the ship's work, not the direction coverage.
        self.assertFalse(p2["fulfilled"])
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=3)
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.meet_node, "P2.terraformer_big_need")

    def test_terraformer_without_resolvable_target_stays_deferred(self):
        for label, waypoint in (
            ("waypoint elsewhere", (1000, 1000)),
            ("no waypoint", None),
        ):
            with self.subTest(label=label):
                plan = make_turn_plan()
                plan.world.planets[347] = replace(
                    make_planet(
                        Id=347, owner=1, temp=96, natives=53873, nrace=1
                    ),
                    position=(2050, 1410),
                )
                add_terraformer(
                    plan,
                    0,
                    waypoint=waypoint,
                    reason=(
                        "idle: support: terraformer hull (HULLFUNC): "
                        "planet #347 temp 96 -> 50 for fastest growth"
                    ),
                )
                p2 = obligations_by_id(plan)["P2.terraformer_big_need"]
                self.assertTrue(p2["required"])
                self.assertTrue(p2["deferred"])
                convergence = audit_turn(plan, contracts={})
                proof = proof_for(
                    convergence, code=0x02, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "fail")
                self.assertEqual(proof.meet_node, "P2.terraformer_big_need")
                self.assertGreaterEqual(convergence.orphan_commands, 1)

    def test_empty_freighter_exploring_is_rejected(self):
        plan = make_turn_plan()
        add_ship(plan, make_ship(3, hull=17, eng=9, eleN=100))
        plan.military.tasks.append(
            ShipTask(
                ship_id=3,
                role="freighter",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="explore frontier",
            )
        )
        add_command(
            plan,
            TrnCommand.words(0x02, 3, 5),
            decision("ship", 3, 0x02, 5, reason="explore speed"),
        )
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=3)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_NO_EMPTY_FREIGHTER_SCOUT, proof.violated)
        self.assertIsNone(proof.meet_node)

    def _add_moving_freighter(
        self,
        plan,
        *,
        reason="idle: logistics to 255",
        assigned_role="colonizer",
        target_id=0,
        waypoint=(20, 0),
        **ship_fields,
    ):
        """A loaded freighter moving to an own world, with speed/wp/mission."""
        fields = dict(hull=15, eng=9, eleN=5)
        fields.update(ship_fields)
        add_ship(plan, make_ship(3, **fields))
        task = ShipTask(
            ship_id=3,
            role="freighter",
            assigned_role=assigned_role,
            mission=1,
            waypoint=waypoint,
            target_id=target_id,
            enemy=0,
            speed=5,
            reason=reason,
        )
        plan.military.tasks.append(task)
        for code, words in ((0x02, (5,)), (0x03, waypoint), (0x04, (1,))):
            add_command(
                plan,
                TrnCommand.words(code, 3, *words),
                decision("ship", 3, code, words[0], reason=reason),
            )
        return task

    def test_loaded_freighter_is_not_an_empty_scout(self):
        """The RST cargo decides: 70 colonists on board are not "empty".

        The idle logistics pass moves a loaded hull with no load/unload task
        field; the audit must read the real ship record instead of trusting
        the self-reported task alone.
        """
        plan = make_turn_plan()
        self._add_moving_freighter(plan, col=70)
        convergence = audit_turn(plan, contracts={})
        for code in (0x02, 0x03, 0x04):
            with self.subTest(code=code):
                proof = proof_for(
                    convergence, code=code, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "pass", proof.reason)
                self.assertEqual(proof.violated, [])
                self.assertIsNotNone(proof.meet_node)

    def test_freighter_with_cargo_in_the_hold_is_not_empty(self):
        """Any real hold cargo (not fuel) makes the hull non-empty."""
        for field in ("eleS", "eleT", "eleD", "eleM"):
            with self.subTest(field=field):
                plan = make_turn_plan()
                self._add_moving_freighter(plan, **{field: 10})
                convergence = audit_turn(plan, contracts={})
                proof = proof_for(
                    convergence, code=0x02, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "pass", proof.reason)
                self.assertEqual(proof.violated, [])

    def test_empty_freighter_on_a_logistics_route_is_not_scouting(self):
        """A travel leg to an own colony is logistics, not exploration."""
        plan = make_turn_plan()
        colony = make_planet(7, owner=1)
        colony.position = (200, 100)
        plan.world.planets[7] = colony
        self._add_moving_freighter(
            plan,
            reason=(
                "idle: logistics: logistics route to colony #7 "
                "from home #1"
            ),
            assigned_role="logistics",
            target_id=7,
            waypoint=(200, 100),
        )
        convergence = audit_turn(plan, contracts={})
        for code in (0x02, 0x03, 0x04):
            with self.subTest(code=code):
                proof = proof_for(
                    convergence, code=code, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "pass", proof.reason)
                self.assertEqual(proof.violated, [])

    def test_empty_freighter_to_own_world_without_logistics_reason_is_rejected(self):
        """The destination alone does not excuse an explore cycle."""
        plan = make_turn_plan()
        colony = make_planet(7, owner=1)
        colony.position = (200, 100)
        plan.world.planets[7] = colony
        self._add_moving_freighter(
            plan,
            reason="explore sector near the home colony",
            assigned_role="",
            target_id=7,
            waypoint=(200, 100),
        )
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(
            convergence, code=0x02, actor_kind="ship", actor_id=3
        )
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_NO_EMPTY_FREIGHTER_SCOUT, proof.violated)

    def test_empty_freighter_with_fuel_only_is_still_rejected(self):
        """Fuel in the tank is not cargo: an empty hold stays a violation."""
        plan = make_turn_plan()
        self._add_moving_freighter(plan, eleN=100)
        convergence = audit_turn(plan, contracts={})
        for code in (0x02, 0x03, 0x04):
            with self.subTest(code=code):
                proof = proof_for(
                    convergence, code=code, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "fail")
                self.assertIn(C_NO_EMPTY_FREIGHTER_SCOUT, proof.violated)
                self.assertIsNone(proof.meet_node)

    def _add_garrison_freighter(self, plan, **overrides):
        fields = dict(
            ship_id=3,
            role="freighter",
            assigned_role="colonizer",
            mission=1,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason=(
                "idle: garrison planet #1: no reachable "
                "scout/logistics/patrol target on fuel 4; no contact at the "
                "planet: no primary enemy"
            ),
        )
        fields.update(overrides)
        add_ship(plan, make_ship(3, hull=17, eng=9, eleN=100))
        plan.military.tasks.append(ShipTask(**fields))
        add_command(
            plan,
            TrnCommand.words(0x02, 3, fields["speed"]),
            decision("ship", 3, 0x02, fields["speed"], reason=fields["reason"]),
        )
        add_command(
            plan,
            TrnCommand.words(0x04, 3, fields["mission"]),
            decision(
                "ship", 3, 0x04, fields["mission"], reason=fields["reason"]
            ),
        )

    def test_idle_garrison_freighter_is_not_an_empty_scout(self):
        """A parked garrison hold (mission 1, warp 0, no waypoint) converges.

        The fallback re-issues ``mission=1`` to keep the mission slot valid,
        but the ship does not fly and does not scout: the empty-freighter ban
        is about a real explore cycle, not an idle station.
        """
        plan = make_turn_plan()
        self._add_garrison_freighter(plan)
        convergence = audit_turn(plan, contracts={})
        for code, value in ((0x02, 0), (0x04, 1)):
            with self.subTest(code=code):
                proof = proof_for(
                    convergence, code=code, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "pass", proof.reason)
                self.assertEqual(proof.violated, [])
                self.assertIsNotNone(proof.meet_node)
                self.assertTrue(proof.top_path)
                self.assertTrue(proof.bottom_path)
        obligations = {
            item["id"]: item
            for item in derive_obligations(
                plan.world,
                plan.economy,
                plan.military,
                plan.expansion,
                active_phase(plan.world, plan.economy, plan.military),
                {},
            )
        }
        self.assertTrue(obligations["P3.logistics_routes"]["fulfilled"])

    def test_idle_reason_does_not_excuse_a_real_flight(self):
        """Structural signs win: waypoint/speed still make it a scout cycle."""
        plan = make_turn_plan()
        self._add_garrison_freighter(
            plan,
            waypoint=(20, 0),
            target_id=11,
            speed=5,
            assigned_role="",
        )
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(
            convergence, code=0x02, actor_kind="ship", actor_id=3
        )
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_NO_EMPTY_FREIGHTER_SCOUT, proof.violated)

    def test_explore_reason_without_movement_is_still_rejected(self):
        """Warp 0 alone is not an excuse when the reason names explore."""
        plan = make_turn_plan()
        self._add_garrison_freighter(
            plan, reason="explore the frontier from the garrison"
        )
        convergence = audit_turn(plan, contracts={})
        for code in (0x02, 0x04):
            with self.subTest(code=code):
                proof = proof_for(
                    convergence, code=code, actor_kind="ship", actor_id=3
                )
                self.assertEqual(proof.verdict, "fail")
                self.assertIn(C_NO_EMPTY_FREIGHTER_SCOUT, proof.violated)

    def test_colonizer_tanker_evac_and_cargo_runs_are_not_empty_scouts(self):
        """The narrowed check leaves the other freighter duties alone."""
        from vgap_bot.convergence import _empty_freighter_scout

        cases = {
            "colonizer": ShipTask(
                ship_id=3,
                role="transport",
                assigned_role="colonizer",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="colonise planet #11",
            ),
            "tanker": ShipTask(
                ship_id=3,
                role="tanker",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="tanker leg",
                logistics=True,
            ),
            "evac": ShipTask(
                ship_id=3,
                role="freighter",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="evacuate colony",
                owner="emergency",
            ),
            "cargo": ShipTask(
                ship_id=3,
                role="freighter",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="haul supplies",
                load={0x0B: 50},
            ),
        }
        for name, task in cases.items():
            with self.subTest(name=name):
                self.assertFalse(_empty_freighter_scout(task))

    def test_contract_role_violation_is_rejected(self):
        plan = make_turn_plan()
        plan.military.tasks.append(
            ShipTask(
                ship_id=2,
                role="freighter",
                mission=0,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="haul supplies",
            )
        )
        add_command(
            plan,
            TrnCommand.words(0x02, 2, 5),
            decision("ship", 2, 0x02, 5, reason="contract speed"),
        )
        book = ContractBook(
            ships={
                2: ShipContract(
                    ship_id=2,
                    role="first_wave_scout",
                    phase="P1_recon",
                    owner="military",
                    created_turn=1,
                    allowed_task_roles=("scout",),
                )
            }
        )
        convergence = audit_turn(plan, contracts=book)
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=2)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_ROLE_CONTRACT, proof.violated)

    def test_evac_without_threat_evidence_is_rejected(self):
        plan = make_turn_plan()
        add_ship(plan, make_ship(3, hull=16, eng=9, eleN=100))
        plan.military.tasks.append(
            ShipTask(
                ship_id=3,
                role="evac",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="evacuate colony",
                owner="emergency",
            )
        )
        add_command(
            plan,
            TrnCommand.words(0x02, 3, 5),
            decision("ship", 3, 0x02, 5, reason="evac speed"),
        )
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=3)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_EMERGENCY_EVIDENCE, proof.violated)
        self.assertIsNone(proof.meet_node)

    def test_first_wave_obligation_is_unmet_without_a_build(self):
        plan = make_turn_plan()
        plan.military.builds = []
        del plan.commands[0]
        del plan.decisions[0]
        convergence = audit_turn(plan, contracts={})
        self.assertGreaterEqual(convergence.unmet_obligations, 1)
        obligations = derive_obligations(
            plan.world,
            plan.economy,
            plan.military,
            plan.expansion,
            "recon",
            {},
        )
        first_wave = next(
            item for item in obligations if item["id"] == "P1.build_first_wave"
        )
        self.assertTrue(first_wave["required"])
        self.assertFalse(first_wave["fulfilled"])

    def test_contract_and_first_wave_hull_together(self):
        plan = make_turn_plan()
        plan.military.builds = [
            first_wave_build(
                hull=17, engine=9, beam=0, role="first_wave_scout"
            )
        ]
        plan.commands[0] = TrnCommand.words(0x35, 1, 9, 9, 0, 0, 0, 0, 0)
        plan.military.tasks.append(
            ShipTask(
                ship_id=2,
                role="scout",
                mission=1,
                waypoint=(20, 0),
                target_id=11,
                enemy=0,
                speed=5,
                reason="first wave scout sweep",
            )
        )
        add_command(
            plan,
            TrnCommand.words(0x02, 2, 5),
            decision("ship", 2, 0x02, 5, reason="scout speed"),
        )
        book = ContractBook(
            ships={
                2: ShipContract(
                    ship_id=2,
                    role="first_wave_scout",
                    phase="P1_recon",
                    owner="military",
                    created_turn=1,
                )
            }
        )
        convergence = audit_turn(plan, contracts=book)
        build_proof = proof_for(
            convergence, code=0x35, actor_kind="base", actor_id=1
        )
        self.assertEqual(build_proof.verdict, "fail")
        self.assertIn(C_FIRST_WAVE_HULL, build_proof.violated)
        ship_proof = proof_for(
            convergence, code=0x02, actor_kind="ship", actor_id=2
        )
        self.assertEqual(ship_proof.verdict, "fail")
        self.assertIn(C_ROLE_CONTRACT, ship_proof.violated)


class EmergencyEvacConvergenceTests(unittest.TestCase):
    """X.emergency_evac and P4.fleet_defense judge a real evac directive."""

    @staticmethod
    def _world() -> World:
        home = make_planet(1, colonists=100)
        free = replace(make_planet(2, owner=0), position=(400, 100))
        return make_world(
            planets=[home, free],
            ships=[make_ship(10, hull=15, eng=7, eleN=100, xShip=150, yShip=100)],
        )

    @staticmethod
    def _threat() -> Threat:
        return Threat(
            target_id=100,
            owner=2,
            race=2,
            kind="ship",
            hull=1,
            firepower=1,
            position=(190, 100),
            distance=40.0,
            severity=2,
        )

    @staticmethod
    def _evac(target_id: int = 1) -> ShipTask:
        return ShipTask(
            ship_id=10,
            role="freighter",
            mission=1,
            waypoint=(100, 100),
            target_id=target_id,
            enemy=0,
            speed=7,
            reason=(
                "evac: contact #100 (Lizard Alliance, firepower 1) 40 ly "
                "from ship #10; retreat to own hub #1"
            ),
            owner="emergency",
            rule_refs=("expert:emergency-evac", "mech:threat-evidence"),
        )

    def _plan(self, *, threats, tasks) -> SimpleNamespace:
        world = self._world()
        commands = []
        decisions = []
        for task in tasks:
            commands.extend(
                [
                    TrnCommand.words(0x02, task.ship_id, task.speed),
                    TrnCommand.words(0x03, task.ship_id, *task.waypoint),
                    TrnCommand.words(0x04, task.ship_id, task.mission),
                ]
            )
            decisions.extend(
                [
                    decision("ship", task.ship_id, 0x02, task.speed),
                    decision("ship", task.ship_id, 0x03, task.waypoint[0]),
                    decision("ship", task.ship_id, 0x04, task.mission),
                ]
            )
        return SimpleNamespace(
            world=world,
            economy=None,
            military=MilitaryPlan(threats=list(threats), tasks=list(tasks)),
            expansion=ExpansionPlan(),
            commands=commands,
            decisions=decisions,
        )

    @staticmethod
    def _obligations(plan) -> dict:
        return {
            item["id"]: item
            for item in derive_obligations(
                plan.world,
                plan.economy,
                plan.military,
                plan.expansion,
                "recon",
                {},
            )
        }

    def test_evac_fulfils_emergency_and_defense(self):
        plan = self._plan(threats=[self._threat()], tasks=[self._evac()])
        obligations = self._obligations(plan)
        self.assertTrue(obligations["X.emergency_evac"]["required"])
        self.assertTrue(obligations["X.emergency_evac"]["fulfilled"])
        self.assertTrue(obligations["P4.fleet_defense"]["required"])
        self.assertTrue(obligations["P4.fleet_defense"]["fulfilled"])
        self.assertIn(
            "evacuation response",
            obligations["P4.fleet_defense"]["reason"],
        )
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x04, actor_kind="ship", actor_id=10)
        self.assertEqual(proof.verdict, "pass")
        self.assertEqual(proof.meet_node, st.X_EMERGENCY_EVAC)
        self.assertEqual(proof.top_path, ["G0", st.X_EMERGENCY_EVAC])
        self.assertEqual(proof.bottom_path, [st.X_EMERGENCY_EVAC, "G0"])
        self.assertEqual(proof.violated, [])

    def test_immediate_threat_without_evac_stays_unmet(self):
        plan = self._plan(threats=[self._threat()], tasks=[])
        obligations = self._obligations(plan)
        self.assertTrue(obligations["X.emergency_evac"]["required"])
        self.assertFalse(obligations["X.emergency_evac"]["fulfilled"])
        self.assertTrue(obligations["P4.fleet_defense"]["required"])
        self.assertFalse(obligations["P4.fleet_defense"]["fulfilled"])

    def test_rogue_evac_without_threat_is_orphan(self):
        plan = self._plan(threats=[], tasks=[self._evac()])
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(convergence, code=0x04, actor_kind="ship", actor_id=10)
        self.assertIn(C_EMERGENCY_EVIDENCE, proof.violated)
        self.assertIsNone(proof.meet_node)
        # Every order of the rogue flight (speed, waypoint, mission) is an
        # orphan: one orphan per command, none of them ascends.
        self.assertEqual(convergence.orphan_commands, len(plan.commands))

    def test_evac_to_a_foreign_planet_does_not_fulfil(self):
        plan = self._plan(
            threats=[self._threat()], tasks=[self._evac(target_id=2)]
        )
        obligations = self._obligations(plan)
        self.assertTrue(obligations["X.emergency_evac"]["required"])
        self.assertFalse(obligations["X.emergency_evac"]["fulfilled"])
        self.assertFalse(obligations["P4.fleet_defense"]["fulfilled"])
        convergence = audit_turn(plan, contracts={})
        self.assertGreaterEqual(convergence.unmet_obligations, 1)


# ---------------------------------------------------------------------------
# Gate modes
# ---------------------------------------------------------------------------


class GateTests(unittest.TestCase):
    @staticmethod
    def plan_with_one_bad_command() -> SimpleNamespace:
        plan = make_turn_plan()
        add_ship(plan, make_ship(4, hull=2, eng=7, eleN=100))
        # Insert in the middle so the order of the survivors is meaningful.
        plan.commands.insert(4, TrnCommand.words(0x02, 4, 5))
        plan.decisions.insert(
            4, decision("ship", 4, 0x02, 5, reason="stray speed")
        )
        return plan

    def test_off_and_warn_do_not_change_commands(self):
        for mode in ("off", "warn"):
            with self.subTest(mode=mode):
                plan = self.plan_with_one_bad_command()
                convergence = audit_gate_plan(plan)
                before = list(plan.commands)
                apply_gate(plan, convergence, mode=mode)
                self.assertEqual(plan.commands, before)
                self.assertNotIn(
                    "convergence_gate", plan.decisions[4].inputs
                )

    def test_strict_drops_the_failing_command_and_keeps_order(self):
        plan = self.plan_with_one_bad_command()
        convergence = audit_gate_plan(plan)
        bad = plan.commands[4]
        before = list(plan.commands)
        apply_gate(plan, convergence, mode="strict")
        self.assertNotIn(bad, plan.commands)
        self.assertEqual(
            plan.commands, before[:4] + before[5:]
        )
        self.assertEqual(
            [(item.code, item.target_id) for item in plan.commands],
            [(item.code, item.target_id) for item in before[:4] + before[5:]],
        )
        inputs = plan.decisions[4].inputs
        self.assertEqual(inputs["convergence_gate"], "rejected")
        self.assertTrue(inputs["gate_reason"])

    def test_strict_keeps_converged_commands(self):
        plan = self.plan_with_one_bad_command()
        convergence = audit_gate_plan(plan)
        apply_gate(plan, convergence, mode="strict")
        survivor_codes = [item.code for item in plan.commands]
        self.assertEqual(
            survivor_codes,
            [0x35, 0x29, 0x02, 0x03, 0x04, 0x16, 0x17, 0x10, 0x11],
        )

    def test_strict_rejection_does_not_leak_through_shared_inputs(self):
        shared: dict = {}
        passing = SimpleNamespace(
            kind="decision",
            actor={"kind": "ship", "id": 1},
            command={"code": 0x02, "value": 5},
            inputs=shared,
        )
        failing = SimpleNamespace(
            kind="decision",
            actor={"kind": "ship", "id": 2},
            command={"code": 0x02, "value": 5},
            inputs=shared,
        )
        commands = [
            TrnCommand.words(0x02, 1, 5),
            TrnCommand.words(0x02, 2, 5),
        ]
        plan = SimpleNamespace(
            commands=list(commands), decisions=[passing, failing]
        )
        convergence = TurnConvergence(
            commands_total=2,
            commands_converged=1,
            command_convergence_pct=50.0,
            proofs=[
                ConvergenceProof(
                    command_index=0,
                    actor={"kind": "ship", "id": 1},
                    code=0x02,
                    verdict="pass",
                ),
                ConvergenceProof(
                    command_index=1,
                    actor={"kind": "ship", "id": 2},
                    code=0x02,
                    verdict="fail",
                    violated=[C_ROLE_CONTRACT],
                    reason="no planned task",
                ),
            ],
        )
        apply_gate(plan, convergence, mode="strict")
        self.assertEqual(failing.inputs["convergence_gate"], "rejected")
        self.assertTrue(failing.inputs["gate_reason"])
        self.assertNotIn("convergence_gate", passing.inputs)
        self.assertNotIn("convergence_gate", shared)
        self.assertIsNot(passing.inputs, failing.inputs)
        self.assertIs(passing.inputs, shared)
        self.assertEqual(plan.commands, [commands[0]])


class GateModeTests(unittest.TestCase):
    def test_default_and_unknown_modes_are_warn(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VGAP_CONVERGENCE_GATE", None)
            self.assertEqual(convergence_mode(), "warn")
        with mock.patch.dict(
            os.environ, {"VGAP_CONVERGENCE_GATE": "banana"}
        ):
            self.assertEqual(convergence_mode(), "warn")
        for mode in ("off", "warn", "strict"):
            with self.subTest(mode=mode), mock.patch.dict(
                os.environ, {"VGAP_CONVERGENCE_GATE": mode}
            ):
                self.assertEqual(convergence_mode(), mode)


def audit_gate_plan(plan):
    convergence = audit_turn(plan, contracts={})
    proof = proof_for(convergence, code=0x02, actor_kind="ship", actor_id=4)
    assert proof.verdict == "fail", proof
    return convergence


# ---------------------------------------------------------------------------
# Integration: the real PlayerBot on a private copy of G1
# ---------------------------------------------------------------------------


def summary_decision(turn):
    summaries = [
        decision
        for decision in turn.decisions
        if decision.kind == TURN_SUMMARY_KIND
    ]
    if len(summaries) != 1:
        raise AssertionError(f"expected one turn-summary, got {len(summaries)}")
    return summaries[0]


def command_decisions(turn):
    return [
        decision
        for decision in turn.decisions
        if decision.kind != TURN_SUMMARY_KIND
        and isinstance(decision.command, dict)
        and decision.command.get("code")
    ]


class G1ConvergenceIntegrationTests(unittest.TestCase):
    """Real ``PlayerBot`` runs on a private copy of ``games/G1``.

    G1 is a live game directory, so the source is only read: every gate mode
    plans in its own temporary copy and the state books the planner writes
    stay there.  One plan takes about a second, so the plans are cached on
    the class instead of being rebuilt by every test.  The strict filtering
    itself is checked on the warn plan with one injected violation (the
    audit/gate pair is exercised directly).
    """

    plans: dict = {}

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        for mode in ("warn", "off"):
            game = root / mode
            shutil.copytree(G1, game)
            rst = parse_rst(game / "player1.rst")
            with mock.patch.dict(
                os.environ, {"VGAP_CONVERGENCE_GATE": mode}, clear=False
            ):
                cls.plans[mode] = PlayerBot(decisions_dir=None).plan(rst)

    def plan(self, mode):
        return self.plans[mode]

    def test_warn_summary_matches_the_convergence_payload(self):
        turn = self.plan("warn")
        self.assertIsNotNone(turn.convergence)
        payload = turn.convergence.to_dict()
        inputs = summary_decision(turn).inputs
        for key in CONVERGENCE_SUMMARY_KEYS:
            self.assertIn(key, inputs)
            self.assertEqual(inputs[key], payload[key], key)

    def test_warn_command_decisions_carry_their_proof(self):
        turn = self.plan("warn")
        decisions = command_decisions(turn)
        self.assertTrue(decisions)
        for decision in decisions:
            self.assertIsInstance(decision.inputs, dict)
            proof = decision.inputs.get("convergence")
            self.assertIsInstance(proof, dict, decision.command)
            self.assertIn(proof.get("verdict"), {"pass", "fail"})
            for key in ("top_path", "bottom_path", "violated"):
                self.assertIsInstance(proof.get(key), list, key)

    def test_off_disables_the_audit_and_the_summary_keys(self):
        turn = self.plan("off")
        self.assertIsNone(turn.convergence)
        inputs = summary_decision(turn).inputs
        for key in CONVERGENCE_SUMMARY_KEYS:
            self.assertNotIn(key, inputs)

    def test_strict_drops_commands_and_marks_only_failed_proofs(self):
        warn = self.plan("warn")
        # The real G1 plan no longer carries a violated command: the turn-65
        # first-wave replacement that strict used to drop is gone by design.
        # Inject one genuine violation instead -- a speed order for a ship
        # with no planned task -- and run the real audit/gate on the G1 plan.
        world = replace(
            warn.world,
            ships={
                **warn.world.ships,
                999: WorldShip(make_ship(999, hull=2, eng=7, eleN=100)),
            },
        )
        plan = SimpleNamespace(
            world=world,
            economy=warn.economy,
            military=warn.military,
            expansion=warn.expansion,
            commands=list(warn.commands),
            decisions=list(warn.decisions),
        )
        bad = TrnCommand.words(0x02, 999, 5)
        bad_decision = decision("ship", 999, 0x02, 5, reason="stray speed")
        plan.commands.append(bad)
        plan.decisions.append(bad_decision)
        before = list(plan.commands)
        convergence = audit_turn(plan, contracts={})
        bad_proof = proof_for(
            convergence, code=0x02, actor_kind="ship", actor_id=999
        )
        self.assertEqual(bad_proof.verdict, "fail")
        bad_decision.inputs = {
            "convergence": {
                "verdict": bad_proof.verdict,
                "meet_node": bad_proof.meet_node,
                "top_path": list(bad_proof.top_path),
                "bottom_path": list(bad_proof.bottom_path),
                "violated": list(bad_proof.violated),
                "reason": bad_proof.reason,
            }
        }
        apply_gate(plan, convergence, mode="strict")
        self.assertNotIn(bad, plan.commands)
        self.assertEqual(plan.commands, before[:-1])
        rejected = [
            item
            for item in plan.decisions
            if isinstance(item.inputs, dict)
            and item.inputs.get("convergence_gate") == "rejected"
        ]
        self.assertEqual(rejected, [bad_decision])
        for item in rejected:
            self.assertTrue(item.inputs.get("gate_reason"))
        failed = [
            proof
            for proof in convergence.proofs
            if proof.verdict == "fail"
        ]
        self.assertTrue(failed)
        self.assertLessEqual(len(rejected), len(failed))
        for item in rejected:
            proof = item.inputs.get("convergence") or {}
            self.assertEqual(proof.get("verdict"), "fail")


class BaseDefenseConvergenceTests(unittest.TestCase):
    def test_recon_ordinary_contact_base_defense_meets_home_economy(self):
        """Recon + ordinary (non-serious) contact: base_defense is home economy."""
        plan = make_turn_plan()
        # Ordinary contact: no firepower, not serious.
        plan.military.threats = [
            Threat(
                target_id=99,
                owner=2,
                race=2,
                kind="ship",
                hull=16,
                firepower=0,
                position=(120, 120),
                distance=30.0,
                severity=1,
            )
        ]
        add_command(
            plan,
            TrnCommand.words(0x28, 1, 20),
            decision("base", 1, 0x28, 20, reason="base defense"),
        )
        conv = audit_turn(plan, contracts={})
        proof = proof_for(conv, code=0x28, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.meet_node, "P1.home_economy")
        self.assertEqual(proof.violated, [])

    def test_serious_threat_base_defense_meets_fleet_defense(self):
        """Serious threat makes P4 required: base_defense ascends to P4."""
        plan = make_turn_plan()
        plan.military.threats = [
            Threat(
                target_id=99,
                owner=2,
                race=2,
                kind="ship",
                hull=10,
                firepower=200,
                position=(120, 120),
                distance=30.0,
                severity=3,
            )
        ]
        add_command(
            plan,
            TrnCommand.words(0x28, 1, 20),
            decision("base", 1, 0x28, 20, reason="base defense"),
        )
        conv = audit_turn(plan, contracts={})
        proof = proof_for(conv, code=0x28, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.meet_node, "P4.fleet_defense")
        self.assertEqual(proof.violated, [])

    def test_no_threat_base_defense_meets_home_economy(self):
        """No threat evidence: base_defense is home economy."""
        plan = make_turn_plan()
        plan.military.threats = []
        add_command(
            plan,
            TrnCommand.words(0x28, 1, 20),
            decision("base", 1, 0x28, 20, reason="base defense"),
        )
        conv = audit_turn(plan, contracts={})
        proof = proof_for(conv, code=0x28, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.meet_node, "P1.home_economy")
        self.assertEqual(proof.violated, [])


class EngineRoleConstraintTests(unittest.TestCase):
    def test_new_build_hull17_engine7_violates_engine_role(self):
        """New logistics build with wrong engine is rejected by C_ENGINE_ROLE."""
        plan = make_turn_plan()
        # Replace build with a logistics hull using engine 7 (forbidden for new builds).
        plan.military.builds = [
            HullBuild(
                base_id=1,
                planet_id=1,
                hull=17,  # Large Freighter
                role="freighter",
                engine=7,
                beam=0,
                beam_count=0,
                torp=0,
                torp_count=0,
                cost=BuildCost(),
            )
        ]
        # Make base build command match this build.
        plan.commands = [
            TrnCommand.words(0x35, 1, 17, 7, 0, 0, 0, 0, 0),
        ]
        plan.decisions = [
            decision("base", 1, 0x35, None, reason="build freighter"),
        ]
        conv = audit_turn(plan, contracts={})
        proof = proof_for(conv, code=0x35, actor_kind="base", actor_id=1)
        self.assertEqual(proof.verdict, "fail")
        self.assertIn(C_ENGINE_ROLE, proof.violated)

    def test_existing_legacy_freighter_engine6_not_engine_role_violation(self):
        """Existing legacy/trophy ship cannot be refitted; no C_ENGINE_ROLE."""
        plan = make_turn_plan()
        # hull 16 = Medium Freighter (legacy engine 6 is common for trophy ships)
        ship = make_ship(10, hull=16, eng=6, eleN=200, eleT=0, eleD=0, eleM=0, eleS=0)
        add_ship(plan, ship)
        task = ShipTask(
            ship_id=10,
            role="freighter",
            mission=0,
            waypoint=(100, 100),
            target_id=1,
            enemy=0,
            speed=0,
            reason="hold at home",
        )
        plan.military.tasks.append(task)
        add_command(
            plan,
            TrnCommand.words(0x02, 10, 0),
            decision("ship", 10, 0x02, 0, reason="hold at home"),
        )
        conv = audit_turn(plan, contracts={})
        proof = proof_for(conv, code=0x02, actor_kind="ship", actor_id=10)
        self.assertNotIn(C_ENGINE_ROLE, proof.violated)

    def test_existing_scout_contract_engine6_not_engine_role_violation(self):
        """Existing scout with non-7 engine is not a C_ENGINE_ROLE violation."""
        plan = make_turn_plan()
        ship = make_ship(11, hull=1, eng=6, eleN=100)
        add_ship(plan, ship)
        task = ShipTask(
            ship_id=11,
            role="scout",
            mission=1,
            waypoint=(10, 0),
            target_id=10,
            enemy=0,
            speed=5,
            reason="scout sweep",
        )
        plan.military.tasks.append(task)
        contract = ShipContract(
            ship_id=11,
            role="scout",
            phase="P1_recon",
            owner="military",
            created_turn=1,
        )
        add_command(
            plan,
            TrnCommand.words(0x02, 11, 5),
            decision("ship", 11, 0x02, 5, reason="scout speed"),
        )
        conv = audit_turn(plan, contracts={11: contract})
        proof = proof_for(conv, code=0x02, actor_kind="ship", actor_id=11)
        self.assertNotIn(C_ENGINE_ROLE, proof.violated)


class FuelPairGateTests(unittest.TestCase):
    def test_strict_drops_companion_when_one_half_fails(self):
        """If one half of a fuel pair is rejected, strict drops the other half too."""
        plan = make_turn_plan()
        # Two ships in a fuel transfer pair.
        giver = make_ship(356, hull=16, eng=9, eleN=100)
        receiver = make_ship(43, hull=16, eng=9, eleN=0)
        add_ship(plan, giver)
        add_ship(plan, receiver)
        giver_task = ShipTask(
            ship_id=356,
            role="freighter",
            mission=0,
            waypoint=(100, 100),
            target_id=43,
            enemy=0,
            speed=0,
            reason="fuel transfer giver",
            fuel_give={"target_id": 43, "amount": 23},
            pair_id="fuelpair-43-356",
            pair_role="giver",
        )
        receiver_task = ShipTask(
            ship_id=43,
            role="freighter",
            mission=0,
            waypoint=(100, 100),
            target_id=356,
            enemy=0,
            speed=0,
            reason="fuel transfer receiver",
            fuel_target={"ship_id": 356},
            pair_id="fuelpair-43-356",
            pair_role="receiver",
        )
        plan.military.tasks.extend([giver_task, receiver_task])

        # giver command will be made failing by giving it no matching task?
        # Easier: add commands and then force one proof to fail via contract mismatch.
        # Use a direct audit+gate on crafted decisions.
        # Receiver command (0x0B fuel unload/load style) - should be dropped as companion.
        add_command(
            plan,
            TrnCommand.words(0x0B, 356, 23),
            decision("ship", 356, 0x0B, 23, reason="give fuel"),
        )
        add_command(
            plan,
            TrnCommand.words(0x0B, 43, 23),
            decision("ship", 43, 0x0B, 23, reason="receive fuel"),
        )
        # Make giver fail by adding a conflicting contract that disallows this task.
        # Simpler: use a contract for giver that requires different role.
        bad_contracts = {
            356: ShipContract(
                ship_id=356,
                role="scout",
                phase="P1_recon",
                owner="military",
                created_turn=1,
            ),
        }
        conv = audit_turn(plan, contracts=bad_contracts)
        giver_proof = proof_for(conv, code=0x0B, actor_kind="ship", actor_id=356)
        self.assertEqual(giver_proof.verdict, "fail")

        result = apply_gate(plan, conv, mode="strict")
        self.assertIs(result, conv)
        # Both 0x0B commands removed.
        remaining_0b = [c for c in plan.commands if c.code == 0x0B]
        self.assertEqual(remaining_0b, [])
        # Both decisions marked rejected.
        rejected = [
            d for d in plan.decisions
            if isinstance(getattr(d, "inputs", None), dict)
            and d.inputs.get("convergence_gate") == "rejected"
            and d.actor.get("kind") == "ship"
            and d.actor.get("id") in (356, 43)
        ]
        self.assertEqual(len(rejected), 2)
        reasons = {d.actor["id"]: d.inputs.get("gate_reason", "") for d in rejected}
        self.assertIn("companion", reasons[43].lower())

    def test_strict_pair_without_pair_id_uses_fuel_give_target(self):
        """Pair closure works without pair_id (fuel_give/fuel_target link)."""
        plan = make_turn_plan()
        giver = make_ship(356, hull=16, eng=9, eleN=100)
        receiver = make_ship(43, hull=16, eng=9, eleN=0)
        add_ship(plan, giver)
        add_ship(plan, receiver)
        giver_task = ShipTask(
            ship_id=356,
            role="freighter",
            mission=0,
            waypoint=(100, 100),
            target_id=43,
            enemy=0,
            speed=0,
            reason="fuel transfer giver",
            fuel_give={"target_id": 43, "amount": 23},
        )
        receiver_task = ShipTask(
            ship_id=43,
            role="freighter",
            mission=0,
            waypoint=(100, 100),
            target_id=356,
            enemy=0,
            speed=0,
            reason="fuel transfer receiver",
            fuel_target=True,
        )
        plan.military.tasks.extend([giver_task, receiver_task])
        add_command(
            plan,
            TrnCommand.words(0x0B, 356, 23),
            decision("ship", 356, 0x0B, 23, reason="give fuel"),
        )
        add_command(
            plan,
            TrnCommand.words(0x0B, 43, 23),
            decision("ship", 43, 0x0B, 23, reason="receive fuel"),
        )
        bad_contracts = {
            356: ShipContract(
                ship_id=356,
                role="scout",
                phase="P1_recon",
                owner="military",
                created_turn=1,
            ),
        }
        conv = audit_turn(plan, contracts=bad_contracts)
        apply_gate(plan, conv, mode="strict")
        remaining_0b = [c for c in plan.commands if c.code == 0x0B]
        self.assertEqual(remaining_0b, [])

    def test_strict_unrelated_commands_not_dropped(self):
        """Unrelated ship commands survive pair-closure."""
        plan = make_turn_plan()
        giver = make_ship(356, hull=16, eng=9, eleN=100)
        receiver = make_ship(43, hull=16, eng=9, eleN=0)
        other = make_ship(77, hull=1, eng=7, eleN=100)
        add_ship(plan, giver)
        add_ship(plan, receiver)
        add_ship(plan, other)
        plan.military.tasks.extend([
            ShipTask(
                ship_id=356, role="freighter", mission=0,
                waypoint=(100, 100), target_id=43, enemy=0, speed=0,
                reason="fuel transfer giver",
                fuel_give={"target_id": 43, "amount": 23},
                pair_id="p1", pair_role="giver",
            ),
            ShipTask(
                ship_id=43, role="freighter", mission=0,
                waypoint=(100, 100), target_id=356, enemy=0, speed=0,
                reason="fuel transfer receiver",
                fuel_target={"ship_id": 356},
                pair_id="p1", pair_role="receiver",
            ),
            scout_task(ship_id=77),
        ])
        add_command(plan, TrnCommand.words(0x0B, 356, 23),
                    decision("ship", 356, 0x0B, 23, reason="give fuel"))
        add_command(plan, TrnCommand.words(0x0B, 43, 23),
                    decision("ship", 43, 0x0B, 23, reason="receive fuel"))
        add_command(plan, TrnCommand.words(0x02, 77, 5),
                    decision("ship", 77, 0x02, 5, reason="scout speed"))
        bad_contracts = {
            356: ShipContract(
                ship_id=356,
                role="scout",
                phase="P1_recon",
                owner="military",
                created_turn=1,
            ),
        }
        conv = audit_turn(plan, contracts=bad_contracts)
        apply_gate(plan, conv, mode="strict")
        codes_ships = [(c.code, c.target_id) for c in plan.commands]
        self.assertIn((0x02, 77), codes_ships)
        self.assertNotIn((0x0B, 356), codes_ships)
        self.assertNotIn((0x0B, 43), codes_ships)

    def test_warn_mode_does_not_drop_pair(self):
        """Warn/off modes must not remove companion commands."""
        plan = make_turn_plan()
        giver = make_ship(356, hull=16, eng=9, eleN=100)
        receiver = make_ship(43, hull=16, eng=9, eleN=0)
        add_ship(plan, giver)
        add_ship(plan, receiver)
        plan.military.tasks.extend([
            ShipTask(
                ship_id=356, role="freighter", mission=0,
                waypoint=(100, 100), target_id=43, enemy=0, speed=0,
                reason="fuel transfer giver",
                fuel_give={"target_id": 43, "amount": 23},
                pair_id="p1", pair_role="giver",
            ),
            ShipTask(
                ship_id=43, role="freighter", mission=0,
                waypoint=(100, 100), target_id=356, enemy=0, speed=0,
                reason="fuel transfer receiver",
                fuel_target={"ship_id": 356},
                pair_id="p1", pair_role="receiver",
            ),
        ])
        add_command(plan, TrnCommand.words(0x0B, 356, 23),
                    decision("ship", 356, 0x0B, 23, reason="give fuel"))
        add_command(plan, TrnCommand.words(0x0B, 43, 23),
                    decision("ship", 43, 0x0B, 23, reason="receive fuel"))
        bad_contracts = {
            356: ShipContract(
                ship_id=356,
                role="scout",
                phase="P1_recon",
                owner="military",
                created_turn=1,
            ),
        }
        conv = audit_turn(plan, contracts=bad_contracts)
        before = list(plan.commands)
        apply_gate(plan, conv, mode="warn")
        self.assertEqual(plan.commands, before)
        apply_gate(plan, conv, mode="off")
        self.assertEqual(plan.commands, before)


# ---------------------------------------------------------------------------
# Regression: a real scout hull exploring is a legal scout cycle
# ---------------------------------------------------------------------------


class ScoutHullRegressionTests(unittest.TestCase):
    def test_real_scout_explore_task_is_not_an_empty_freighter(self):
        """A real scout hull exploring must converge.

        ``convergence._empty_freighter_scout`` decides by hull as well as by
        role: only a freighter/transport hull running an explore cycle is
        rejected.  The planner's normal scout task ("scout hull with fuel
        ...: explore planet #N", role ``scout``) is the legal explore branch
        of the scout cycle and must not become an orphan.
        """
        plan = make_turn_plan()
        plan.military.tasks = [
            ShipTask(
                ship_id=1,
                role="scout",
                mission=1,
                waypoint=(10, 0),
                target_id=10,
                enemy=0,
                speed=5,
                reason=(
                    "scout hull with fuel 100 kt and no local threat: "
                    "explore planet #10"
                ),
            )
        ]
        convergence = audit_turn(plan, contracts={})
        proof = proof_for(
            convergence, code=0x02, actor_kind="ship", actor_id=1
        )
        self.assertEqual(proof.verdict, "pass", proof.reason)
        self.assertEqual(proof.violated, [])


if __name__ == "__main__":
    unittest.main()
