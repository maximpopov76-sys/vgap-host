"""Tests for the decision log: schema, validation, files and coverage.

The coverage test plans real turns from ``games/G1`` (read-only) and checks
that every TRN order the bot would send has a :class:`Decision` with a
non-empty reason and a rule source from the allowed list.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from vgap_bot import PlayerBot, parse_rst
from vgap_bot.cli import build_parser
from vgap_bot.decisions import (
    BOOKKEEPING_KIND,
    DECISION_KIND,
    REQUIRED_FIELDS,
    RULE_PREFIXES,
    TURN_SUMMARY_KIND,
    Decision,
    DecisionError,
    DecisionLog,
    RepeatBook,
    command_actor,
    command_name,
    decision_for_command,
    normalize_rule_ref,
    repeat_signature,
    repeat_state_path,
    validate_rule_ref,
)
from vgap_bot.economy import EconomyPlan, PlanetPlan, ShipPlan
from vgap_bot.military import (
    MISSION_SPECIAL,
    ShipTask,
    classify_fleet,
    hisss_tasks,
    task_commands,
)
from vgap_bot.model import Planet, RstFile, Ship
from vgap_bot.player import (
    build_commands,
    planet_commands,
    ship_commands,
)
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"


def make_decision(**overrides) -> Decision:
    data = {
        "turn": 40,
        "race": 2,
        "actor": {"kind": "ship", "id": 123},
        "command": {"code": 0x04, "name": "mission", "value": 9},
        "summary": "Hissssss at planet 45",
        "reason": "Lizards always use Hisss at a planet",
        "rule_ref": ["expert:E3", "race:liz-aggressive-v1"],
        "inputs": {"fuel": 120, "mission": 0, "at_planet": True},
        "alternatives": [{"option": "defend", "why_not": "no threat"}],
        "confidence": 0.9,
    }
    data.update(overrides)
    return Decision(**data)


def make_world(ships=(), planets=()) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=2,
        turn=1,
        rst=RstFile(),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        map=GameMap(),
    )


# ---------------------------------------------------------------------------
# Rule references
# ---------------------------------------------------------------------------
class RuleReferenceTests(unittest.TestCase):
    def test_every_documented_prefix_is_accepted(self):
        examples = {
            "expert": "expert:E1",
            "mined": "mined:race-2#12",
            "bot": "bot:romulus#fuelCheck",
            "race": "race:liz-aggressive-v1",
            "mech": "mech:fuel",
            "heuristic": "heuristic:factory-first",
        }
        self.assertEqual(set(examples), set(RULE_PREFIXES))
        for reference in examples.values():
            self.assertEqual(validate_rule_ref(reference), reference)

    def test_bad_references_are_rejected(self):
        for reference in ("", "E1", "unknown:E1", "expert:", ":"):
            with self.subTest(reference=reference):
                with self.assertRaises(DecisionError):
                    validate_rule_ref(reference)

    def test_normalize_accepts_a_string_or_a_list(self):
        self.assertEqual(normalize_rule_ref("expert:E1"), ["expert:E1"])
        self.assertEqual(
            normalize_rule_ref(["mech:fuel", "race:liz-aggressive-v1"]),
            ["mech:fuel", "race:liz-aggressive-v1"],
        )


# ---------------------------------------------------------------------------
# Decision schema and validation
# ---------------------------------------------------------------------------
class DecisionSchemaTests(unittest.TestCase):
    def test_to_dict_has_the_documented_shape(self):
        data = make_decision().to_dict()
        self.assertEqual(
            list(data),
            [
                "turn",
                "race",
                "timestamp",
                "actor",
                "command",
                "summary",
                "reason",
                "rule_ref",
                "inputs",
                "alternatives",
                "confidence",
                "kind",
            ],
        )
        self.assertEqual(data["turn"], 40)
        self.assertEqual(data["race"], 2)
        self.assertEqual(data["actor"], {"kind": "ship", "id": 123})
        self.assertEqual(data["command"]["code"], 0x04)
        self.assertEqual(data["rule_ref"], ["expert:E3", "race:liz-aggressive-v1"])
        json.dumps(data)  # must be JSON serializable

    def test_defaults_and_normalization(self):
        decision = Decision(
            turn=1,
            race=1,
            actor="empire",
            command=0x04,
            reason="test",
            rule_ref="heuristic:test",
        )
        self.assertTrue(decision.timestamp)
        self.assertEqual(decision.actor, {"kind": "empire", "id": 0})
        self.assertEqual(
            decision.command, {"code": 0x04, "name": "mission"}
        )
        self.assertEqual(decision.rule_ref, ["heuristic:test"])
        self.assertEqual(decision.confidence, 0.5)
        decision.validate()

    def test_each_required_field_is_enforced(self):
        self.assertEqual(
            REQUIRED_FIELDS,
            ("turn", "race", "actor", "command", "reason", "rule_ref"),
        )
        bad = [
            {"turn": "1"},
            {"turn": -1},
            {"race": "2"},
            {"race": 12},
            {"actor": {}},
            {"actor": {"kind": ""}},
            {"command": {}},
            {"command": {"code": 4}},
            {"reason": ""},
            {"reason": "   "},
            {"rule_ref": []},
            {"rule_ref": ["nonsense"]},
        ]
        for overrides in bad:
            with self.subTest(overrides=overrides):
                with self.assertRaises(DecisionError):
                    make_decision(**overrides).validate()

    def test_confidence_must_be_a_probability(self):
        for value in (-0.1, 1.1, "high"):
            with self.subTest(value=value):
                with self.assertRaises(DecisionError):
                    make_decision(confidence=value).validate()

    def test_inputs_and_alternatives_are_checked(self):
        with self.assertRaises(DecisionError):
            make_decision(inputs=["fuel"]).validate()
        with self.assertRaises(DecisionError):
            make_decision(alternatives=["defend"]).validate()

    def test_unknown_rule_prefix_is_rejected(self):
        with self.assertRaises(DecisionError):
            make_decision(rule_ref=["wishful:thinking"]).validate()

    def test_command_name_and_actor_helpers(self):
        self.assertEqual(command_name(0x04), "mission")
        self.assertEqual(command_name(0x7777), "0x7777")
        self.assertEqual(command_actor(0x04, 7), {"kind": "ship", "id": 7})
        self.assertEqual(
            command_actor(0x17, 3), {"kind": "planet", "id": 3}
        )
        self.assertEqual(command_actor(0x35, 5), {"kind": "base", "id": 5})

    def test_task_is_optional_and_keeps_the_old_shape(self):
        decision = make_decision()
        self.assertEqual(decision.task, {})
        self.assertNotIn("task", decision.to_dict())
        self.assertEqual(
            list(decision.to_dict()),
            [
                "turn",
                "race",
                "timestamp",
                "actor",
                "command",
                "summary",
                "reason",
                "rule_ref",
                "inputs",
                "alternatives",
                "confidence",
                "kind",
            ],
        )

    def test_task_is_written_read_and_preserves_unknown_keys(self):
        task = {
            "task_id": "T2-123-0007",
            "owner": "tanker",
            "status": "active",
            "event": "pair_assigned",
            "prior_task_id": "",
            "prior_owner": "",
            "preempted_by": "",
            "deadline_turn": 49,
            "assigned_role": "logistics",
            "pair_id": "P2-123-233",
            "fuel_budget": {
                "out": 64,
                "back": 41,
                "available": 50,
                "reserve": 0,
                "required": 64,
                "on_board": 30,
                "load": 34,
            },
            "custom_key": {"kept": True},
        }
        decision = make_decision(task=task)
        data = decision.to_dict()
        self.assertEqual(data["task"], task)
        self.assertEqual(Decision(**data).task, task)

    def test_old_log_without_task_reads_as_empty(self):
        old = make_decision().to_dict()
        self.assertNotIn("task", old)
        self.assertEqual(Decision(**old).task, {})

    def test_task_types_are_validated(self):
        bad = [
            {"task": ["task_id"]},
            {"task": "T1-1-1"},
            {"task": {"task_id": 7}},
            {"task": {"owner": []}},
            {"task": {"status": None}},
            {"task": {"event": 3}},
            {"task": {"fuel_budget": ["out"]}},
            {"task": {"fuel_budget": {"out": "64"}}},
            {"task": {"fuel_budget": {"out": True}}},
        ]
        for overrides in bad:
            with self.subTest(overrides=overrides):
                with self.assertRaises(DecisionError):
                    make_decision(**overrides).validate()
        # Values of event/status are not restricted to a fixed list.
        make_decision(
            task={
                "status": "some-new-status",
                "event": "some-new-event",
                "unknown": "kept",
            }
        ).validate()

    def test_decision_for_command_passes_task(self):
        command = SimpleNamespace(code=0x04, target_id=7, params=[9])
        task = {"task_id": "T1-7-1", "owner": "combat"}
        decision = decision_for_command(
            command,
            turn=1,
            race=1,
            summary="attack",
            reason="enemy in range",
            rule_ref="expert:E1",
            task=task,
        )
        self.assertEqual(decision.task, task)
        plain = decision_for_command(
            command,
            turn=1,
            race=1,
            summary="attack",
            reason="enemy in range",
            rule_ref="expert:E1",
        )
        self.assertEqual(plain.task, {})


# ---------------------------------------------------------------------------
# DecisionLog files
# ---------------------------------------------------------------------------
class DecisionLogTests(unittest.TestCase):
    def test_records_can_be_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = DecisionLog(Path(tmp), game="G1")
            log.record(make_decision(turn=1, race=1))
            log.record(make_decision(turn=1, race=2))
            log.record(make_decision(turn=2, race=1))
            self.assertEqual(log.count, 3)
            self.assertEqual(log.turns, [1, 2])
            self.assertEqual(len(log.records(turn=1)), 2)
            self.assertEqual(len(log.records(race=1)), 2)
            self.assertEqual(len(log.records(turn=2, race=1)), 1)
            log.clear()
            self.assertEqual(log.count, 0)

    def test_writes_jsonl_markdown_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bot-logs"
            log = DecisionLog(root, game="G1")
            first = make_decision(turn=40, race=2)
            second = make_decision(
                turn=40,
                race=2,
                command={"code": 0x03, "name": "waypoint", "value": 100},
                reason="move to the colony target",
                rule_ref=["expert:E1", "mech:fuel"],
                confidence=0.7,
            )
            log.record(first)
            log.record(second)
            written = log.write()

            turn_dir = root / "G1" / "turn040"
            jsonl = turn_dir / "race2.jsonl"
            markdown = turn_dir / "race2.md"
            index = turn_dir / "index.md"
            self.assertEqual(
                set(written), {jsonl, markdown, index}
            )
            lines = jsonl.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0]), first.to_dict())
            self.assertEqual(json.loads(lines[1]), second.to_dict())

            text = markdown.read_text(encoding="utf-8")
            self.assertIn("# Turn 40 · race 2", text)
            self.assertIn("Lizards always use Hisss", text)
            self.assertIn("expert:E3", text)
            self.assertIn("move to the colony target", text)

            summary = index.read_text(encoding="utf-8")
            self.assertIn("# Turn 40", summary)
            self.assertIn("| 2 | 2 |", summary)
            self.assertIn("race2.jsonl", summary)

    def test_disabled_log_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bot-logs"
            for log in (
                DecisionLog(root, enabled=False),
                DecisionLog(None),
            ):
                log.record(make_decision())
                self.assertEqual(log.count, 0)
                self.assertEqual(log.write(), [])
            self.assertFalse(root.exists())

    def test_turn_number_is_zero_padded(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = DecisionLog(Path(tmp) / "logs", game="X")
            log.record(make_decision(turn=7, race=1))
            log.write()
            self.assertTrue(
                (Path(tmp) / "logs" / "X" / "turn007" / "race1.jsonl").exists()
            )


# ---------------------------------------------------------------------------
# Kinds and repeat deduplication
# ---------------------------------------------------------------------------
class DecisionKindTests(unittest.TestCase):
    def test_kind_defaults_to_decision(self):
        decision = make_decision()
        self.assertEqual(decision.kind, DECISION_KIND)
        self.assertEqual(decision.to_dict()["kind"], DECISION_KIND)

    def test_bookkeeping_kind_is_written_and_old_logs_still_read(self):
        decision = make_decision(kind=BOOKKEEPING_KIND)
        self.assertEqual(decision.to_dict()["kind"], BOOKKEEPING_KIND)
        old = decision.to_dict()
        del old["kind"]
        # A log written before the field existed loads as a real decision.
        self.assertEqual(Decision(**old).kind, DECISION_KIND)

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(DecisionError):
            make_decision(kind="noise").validate()

    def test_repeat_signature_ignores_task(self):
        first = make_decision(
            kind=BOOKKEEPING_KIND,
            task={"task_id": "T1-1-1", "owner": "combat", "status": "active"},
        )
        second = make_decision(
            kind=BOOKKEEPING_KIND,
            task={
                "task_id": "T1-1-2",
                "owner": "tanker",
                "status": "preempted",
                "event": "preempted",
            },
        )
        without = make_decision(kind=BOOKKEEPING_KIND)
        self.assertEqual(repeat_signature(first), repeat_signature(second))
        self.assertEqual(repeat_signature(first), repeat_signature(without))
        # The repeat book therefore treats them as one streak.
        book = RepeatBook()
        self.assertTrue(book.should_record(first))
        book.remember(first)
        self.assertFalse(book.should_record(make_decision(
            turn=first.turn,
            kind=BOOKKEEPING_KIND,
            task={"task_id": "T1-1-2", "owner": "tanker"},
        )))

    def test_repeat_book_collapses_only_bookkeeping(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = DecisionLog(
                Path(tmp), game="G1", repeat_book=RepeatBook()
            )
            for turn in (1, 2, 3):
                log.record(
                    make_decision(
                        turn=turn,
                        race=1,
                        kind=BOOKKEEPING_KIND,
                        reason="hold position",
                    )
                )
            self.assertEqual(log.count, 1)
            self.assertEqual(log.suppressed, 2)
            # A real decision is written on every turn, even when identical.
            for turn in (1, 2, 3):
                log.record(
                    make_decision(
                        turn=turn,
                        race=1,
                        actor={"kind": "ship", "id": 7},
                        reason="hold position",
                    )
                )
            self.assertEqual(log.count, 4)
            written = log.write()
            lines = [
                line
                for path in written
                if path.name == "race1.jsonl"
                for line in path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(lines), 4)
            markdown = (
                Path(tmp) / "G1" / "turn002" / "race1.md"
            ).read_text(encoding="utf-8")
            self.assertIn(
                "1 repeated bookkeeping record(s) collapsed", markdown
            )
            first_markdown = (
                Path(tmp) / "G1" / "turn001" / "race1.md"
            ).read_text(encoding="utf-8")
            self.assertIn("**Kind:** bookkeeping", first_markdown)

    def test_repeat_book_logs_a_resumed_hold_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = DecisionLog(
                Path(tmp), game="G1", repeat_book=RepeatBook()
            )
            for turn in (1, 2, 5):
                log.record(
                    make_decision(
                        turn=turn,
                        kind=BOOKKEEPING_KIND,
                        reason="hold position",
                    )
                )
            # 1 and 2 are one streak; the hold at 5 resumed after a gap.
            self.assertEqual(log.count, 2)

    def test_repeat_book_round_trips_and_prunes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".mp_player-decision-repeats-1.json"
            book = RepeatBook()
            log = DecisionLog(
                Path(tmp) / "logs", game="G1", repeat_book=book
            )
            log.record(
                make_decision(
                    turn=4, kind=BOOKKEEPING_KIND, reason="hold position"
                )
            )
            book.prune(4)
            self.assertEqual(book.save(path), path)
            loaded = RepeatBook.load(path)
            self.assertEqual(loaded.last, book.last)
            loaded.prune(9)
            self.assertEqual(loaded.last, {})

    def test_repeat_state_path_is_per_race(self):
        rst = Path("/tmp/game/player1.rst")
        self.assertEqual(
            repeat_state_path(rst, 3).name,
            ".mp_player-decision-repeats-3.json",
        )
        self.assertEqual(
            repeat_state_path(rst, 3).parent, Path("/tmp/game")
        )
        self.assertIsNone(repeat_state_path(None, 1))

    def test_dedup_does_not_change_trn_orders(self):
        plan = EconomyPlan(
            planets=[
                PlanetPlan(
                    planet_id=1,
                    factories=3,
                    mines=2,
                    defposts=1,
                    colonist_tax=5,
                    native_tax=0,
                    friendly_code=b"123",
                )
            ],
            ships=[ShipPlan(ship_id=5, unload_planet=1, hold=True)],
        )
        plain = planet_commands(plan) + ship_commands(plan)
        with tempfile.TemporaryDirectory() as tmp:
            log = DecisionLog(
                Path(tmp), game="G1", repeat_book=RepeatBook()
            )
            first_decisions: list[Decision] = []
            first = planet_commands(
                plan, decisions=first_decisions, turn=1, race=1
            ) + ship_commands(
                plan, decisions=first_decisions, turn=1, race=1
            )
            log.extend(first_decisions)
            second_decisions: list[Decision] = []
            second = planet_commands(
                plan, decisions=second_decisions, turn=2, race=1
            ) + ship_commands(
                plan, decisions=second_decisions, turn=2, race=1
            )
            log.extend(second_decisions)
            # The log collapses the repeated bookkeeping...
            self.assertGreater(log.suppressed, 0)
            # ...but the orders are exactly the same with and without it.
            self.assertEqual(first, second)
            self.assertEqual(first, plain)


# ---------------------------------------------------------------------------
# Turn summary
# ---------------------------------------------------------------------------
class TurnSummaryTests(unittest.TestCase):
    """One aggregate metric record per turn and race (``turn-summary``)."""

    @staticmethod
    def planned():
        rst = parse_rst(G1 / "player1.rst")
        return PlayerBot(decisions_dir=None).plan(rst)

    def summary(self, turn):
        summaries = [
            decision
            for decision in turn.decisions
            if decision.kind == TURN_SUMMARY_KIND
        ]
        self.assertEqual(len(summaries), 1)
        return summaries[0]

    def test_one_summary_per_turn_with_a_valid_schema(self):
        turn = self.planned()
        summary = self.summary(turn)
        summary.validate()
        self.assertEqual(summary.turn, turn.world.turn)
        self.assertEqual(summary.race, turn.world.player)
        self.assertEqual(summary.command["name"], "turn-summary")
        self.assertEqual(summary.rule_ref, ["mech:turn-summary"])
        self.assertTrue(summary.reason.startswith("turn summary: "))
        self.assertEqual(
            summary.actor, {"kind": "empire", "id": turn.world.player}
        )
        # The summary is a log record, never a TRN order.
        self.assertFalse(
            any(command.code == 0 for command in turn.commands)
        )
        self.assertEqual(
            set(summary.inputs),
            {
                "factories_built",
                "mines_built",
                "defense_built",
                "ships_built",
                "base_builds",
                "planets_colonized",
                "colonists_sent",
                "dry_ships",
                "warships",
                "freighters",
                "credits",
                "supplies",
                "fuel_on_ships",
                "tech_levels",
                # L1 contract violations dropped by plan_military.
                "contract_violations",
                "contract_violation_details",
                # Two-tree convergence audit (default ``warn`` mode).
                "commands_total",
                "commands_converged",
                "command_convergence_pct",
                "obligations_required",
                "obligations_fulfilled",
                "obligation_coverage_pct",
                "orphan_commands",
                "unmet_obligations",
            },
        )

    def test_convergence_audit_reaches_the_summary_and_the_commands(self):
        turn = self.planned()
        self.assertIsNotNone(turn.convergence)
        inputs = self.summary(turn).inputs
        self.assertEqual(
            inputs["commands_total"],
            len(turn.convergence.proofs),
        )
        self.assertLessEqual(
            inputs["commands_converged"], inputs["commands_total"]
        )
        self.assertLessEqual(
            inputs["orphan_commands"],
            inputs["commands_total"] - inputs["commands_converged"],
        )
        proofs = [
            decision.inputs["convergence"]
            for decision in turn.decisions
            if decision.kind != TURN_SUMMARY_KIND
            and decision.command.get("code")
            and isinstance(decision.inputs, dict)
            and isinstance(decision.inputs.get("convergence"), dict)
        ]
        self.assertTrue(proofs)
        for proof in proofs:
            self.assertIn(proof.get("verdict"), {"pass", "fail"})
            self.assertIsInstance(proof.get("top_path"), list)
            self.assertIsInstance(proof.get("bottom_path"), list)
            self.assertIsInstance(proof.get("violated"), list)

    def test_build_counts_match_the_final_orders(self):
        turn = self.planned()
        inputs = self.summary(turn).inputs
        for code, attribute, key in (
            (0x17, "factories", "factories_built"),
            (0x16, "mines", "mines_built"),
            (0x18, "defposts", "defense_built"),
        ):
            built = 0
            increasing = 0
            for command in turn.commands:
                if command.code != code:
                    continue
                planet = turn.world.planet(command.target_id)
                current = int(getattr(planet, attribute))
                if command.params[0] > current:
                    built += command.params[0] - current
                    increasing += 1
            self.assertEqual(inputs[key], built)
            # One order per planet is written even for a hold; every
            # increasing order is one of them.
            self.assertLessEqual(
                increasing,
                sum(1 for command in turn.commands if command.code == code),
            )
        self.assertEqual(
            inputs["base_builds"],
            sum(1 for command in turn.commands if command.code == 0x35),
        )
        self.assertEqual(
            sum(inputs["ships_built"].values()), inputs["base_builds"]
        )

    def test_stock_fuel_and_tech_match_the_final_orders(self):
        turn = self.planned()
        inputs = self.summary(turn).inputs
        cargo = {}
        for planet in turn.world.owned_planets:
            cargo[(planet.id, 0x1F)] = int(planet.credits)
            cargo[(planet.id, 0x1E)] = int(planet.supplies)
        fuel = {
            entry.id: int(entry.ship.eleN)
            for entry in turn.world.owned_ships
        }
        tech = {
            str(base.baseID): {
                "hulls": base.Htech,
                "weapons": base.Wtech,
                "torpedoes": base.Ttech,
                "engines": base.Etech,
            }
            for base in turn.world.owned_bases
        }
        tech_names = {
            0x29: "engines",
            0x2A: "hulls",
            0x2B: "weapons",
            0x36: "torpedoes",
        }
        for command in turn.commands:
            if command.code in (0x1F, 0x1E):
                cargo[(command.target_id, command.code)] = (
                    int.from_bytes(command.payload[:4], "little")
                )
            elif command.code == 0x0B:
                fuel[command.target_id] = command.params[0]
            elif command.code in tech_names:
                tech[str(command.target_id)][tech_names[command.code]] = (
                    command.params[0]
                )
        self.assertEqual(
            inputs["credits"],
            sum(
                value
                for (_, code), value in cargo.items()
                if code == 0x1F
            ),
        )
        self.assertEqual(
            inputs["supplies"],
            sum(
                value
                for (_, code), value in cargo.items()
                if code == 0x1E
            ),
        )
        self.assertEqual(inputs["fuel_on_ships"], sum(fuel.values()))
        self.assertEqual(inputs["tech_levels"], tech)

    def test_fleet_counts_match_the_owned_ships(self):
        turn = self.planned()
        inputs = self.summary(turn).inputs
        owned = turn.world.owned_ships
        self.assertEqual(
            inputs["dry_ships"],
            sum(1 for entry in owned if entry.ship.eleN < 1),
        )
        self.assertEqual(
            inputs["warships"] + inputs["freighters"], len(owned)
        )

    def test_summary_does_not_change_the_trn_orders(self):
        turn = self.planned()
        self.summary(turn)
        self.assertEqual(
            turn.commands, build_commands(turn, decisions=None)
        )

    def test_summary_is_written_once_and_never_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rst_path = root / "player1.rst"
            rst_path.write_bytes((G1 / "player1.rst").read_bytes())
            bot = PlayerBot(decisions_dir=root / "bot-logs")
            bot.play_file(rst_path, root / "player1.trn")
            jsonl = next(
                (root / "bot-logs").glob("*/turn*/race1.jsonl")
            )
            records = [
                json.loads(line)
                for line in jsonl.read_text(encoding="utf-8").splitlines()
            ]
            summaries = [
                record
                for record in records
                if record["kind"] == TURN_SUMMARY_KIND
            ]
            self.assertEqual(len(summaries), 1)

            # The repeat book collapses bookkeeping, never the summary.
            log = DecisionLog(
                root / "logs", game="G1", repeat_book=RepeatBook()
            )
            for turn_number in (1, 2):
                log.record(
                    Decision(
                        turn=turn_number,
                        race=1,
                        actor={"kind": "empire", "id": 1},
                        command={"code": 0, "name": "turn-summary"},
                        reason="turn summary: 0 factories",
                        rule_ref=["mech:turn-summary"],
                        kind=TURN_SUMMARY_KIND,
                    )
                )
            self.assertEqual(log.count, 2)
            self.assertEqual(log.suppressed, 0)


# ---------------------------------------------------------------------------
# Planner coverage
# ---------------------------------------------------------------------------
class CommandCoverageTests(unittest.TestCase):
    def test_every_command_of_every_race_has_a_reason(self):
        races = sorted(
            int(path.stem[len("player"):])
            for path in G1.glob("player*.rst")
        )
        self.assertGreaterEqual(len(races), 10)
        for race in races:
            with self.subTest(race=race):
                rst = parse_rst(G1 / f"player{race}.rst")
                turn = PlayerBot(decisions_dir=None).plan(rst)
                self.assertGreater(len(turn.commands), 0)
                self.assertGreaterEqual(
                    len(turn.decisions), len(turn.commands)
                )
                # Every command is covered, duplicates included.
                available: dict[tuple[int, int], int] = {}
                for decision in turn.decisions:
                    key = (
                        decision.command.get("code"),
                        decision.actor.get("id"),
                    )
                    available[key] = available.get(key, 0) + 1
                for command in turn.commands:
                    key = (command.code, command.target_id)
                    self.assertGreater(
                        available.get(key, 0),
                        0,
                        f"race {race}: command 0x{command.code:02X} "
                        f"#{command.target_id} has no decision",
                    )
                    available[key] -= 1
                for decision in turn.decisions:
                    decision.validate()
                    self.assertTrue(decision.reason.strip())
                    self.assertTrue(decision.rule_ref)
                    for reference in decision.rule_ref:
                        validate_rule_ref(reference)

    def test_key_economy_commands_are_explained(self):
        rst = parse_rst(G1 / "player1.rst")
        turn = PlayerBot(decisions_dir=None).plan(rst)
        by_code = {
            decision.command["code"]: decision
            for decision in turn.decisions
        }
        self.assertIn(0x17, by_code)  # factories
        self.assertIn("heuristic:factory-first", by_code[0x17].rule_ref)
        self.assertIn(0x20, by_code)  # colonist tax
        self.assertIn("mech:chappy", by_code[0x20].rule_ref)
        self.assertIn("expert:E8", by_code[0x20].rule_ref)
        self.assertIn(0x21, by_code)  # native tax
        self.assertIn("mech:nhappy", by_code[0x21].rule_ref)
        self.assertIn("expert:E8", by_code[0x21].rule_ref)
        fcode = next(
            decision
            for decision in turn.decisions
            if decision.command["code"] == 0x15
        )
        self.assertIn("mech:friendly-code", fcode.rule_ref)
        self.assertEqual(fcode.kind, BOOKKEEPING_KIND)

    def test_hisss_decisions_cite_the_expert_rule(self):
        planet = WorldPlanet(
            planet=Planet(Id=1, pNum=2, temp=50, colonists=1000)
        )
        planet.position = (100, 100)
        ship = Ship(
            ID=1,
            pNum=2,
            hull=22,
            wbanks=4,
            tube=3,
            xShip=100,
            yShip=100,
            eleN=50,
        )
        world = make_world([ship], [planet])
        roles = classify_fleet(entry.ship for entry in world.owned_ships)
        tasks = hisss_tasks(world, roles, [])
        self.assertTrue(tasks)
        self.assertEqual(tasks[0].mission, MISSION_SPECIAL)
        decisions = []
        commands = task_commands(
            tasks, decisions=decisions, turn=1, race=2
        )
        self.assertEqual(len(decisions), len(commands))
        mission = next(
            decision
            for decision in decisions
            if decision.command["code"] == 0x04
        )
        self.assertIn("expert:E3", mission.rule_ref)
        self.assertIn("race:liz-aggressive-v1", mission.rule_ref)

    def test_fuel_and_movement_decisions_cite_the_fuel_sources(self):
        task = type(
            "Task",
            (),
            {
                "ship_id": 1,
                "role": "capital",
                "mission": 1,
                "waypoint": (100, 100),
                "target_id": 0,
                "enemy": 0,
                "speed": 2,
                "reason": "defend the home world",
            },
        )()
        decisions = []
        commands = task_commands(
            [task], decisions=decisions, turn=1, race=1
        )
        self.assertEqual(len(decisions), len(commands))
        for decision in decisions:
            self.assertIn("expert:E1", decision.rule_ref)
            self.assertIn("mech:fuel", decision.rule_ref)

    def test_ship_decisions_log_fuel_and_an_alternative(self):
        task = ShipTask(
            ship_id=5,
            role="escort",
            mission=1,
            waypoint=(300, 200),
            target_id=0,
            enemy=0,
            speed=4,
            reason="scout the next sector",
            fuel=42,
        )
        decisions = []
        task_commands([task], decisions=decisions, turn=1, race=1)
        self.assertTrue(decisions)
        for decision in decisions:
            self.assertEqual(decision.inputs.get("fuel"), 42)
            self.assertTrue(decision.alternatives)
            self.assertTrue(decision.alternatives[0].get("why_not"))
        mission = next(d for d in decisions if d.command["name"] == "mission")
        self.assertTrue(mission.alternatives)

    def test_warp_zero_writes_a_waypoint_clear(self):
        task = ShipTask(
            ship_id=5,
            role="escort",
            mission=11,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="wait for a tanker",
            fuel=0,
            clear_waypoint=True,
        )
        decisions = []
        commands = task_commands([task], decisions=decisions, turn=1, race=1)
        waypoint = next(
            command for command in commands if command.code == 0x03
        )
        self.assertEqual(waypoint.params, [0, 0])
        record = next(d for d in decisions if d.command["code"] == 0x03)
        self.assertIsNone(record.inputs["waypoint"])

    def test_strategy_context_is_recorded(self):
        rst = parse_rst(G1 / "player2.rst")
        turn = PlayerBot(decisions_dir=None).plan(rst)
        strategy = next(
            decision
            for decision in turn.decisions
            if decision.command["name"] == "strategy"
        )
        self.assertIn("race:liz-aggressive-v1", strategy.rule_ref)
        self.assertEqual(strategy.actor, {"kind": "empire", "id": 2})


# ---------------------------------------------------------------------------
# PlayerBot and CLI integration
# ---------------------------------------------------------------------------
class PlayerBotDecisionTests(unittest.TestCase):
    def test_play_file_writes_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bot = PlayerBot(decisions_dir=root / "bot-logs")
            trn_path = root / "player1.trn"
            bot.play_file(G1 / "player1.rst", trn_path)
            self.assertTrue(trn_path.exists())
            game_dir = root / "bot-logs" / "G1"
            self.assertTrue(game_dir.is_dir())
            turns = sorted(game_dir.glob("turn*"))
            self.assertEqual(len(turns), 1)
            self.assertTrue((turns[0] / "race1.jsonl").exists())
            self.assertTrue((turns[0] / "race1.md").exists())
            self.assertTrue((turns[0] / "index.md").exists())

    def test_logging_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bot = PlayerBot(decisions_dir=None)
            trn_path = root / "player1.trn"
            bot.play_file(G1 / "player1.rst", trn_path)
            self.assertTrue(trn_path.exists())
            self.assertEqual(list(root.glob("bot-logs*")), [])

    def test_cli_has_the_decisions_option(self):
        parser = build_parser()
        args = parser.parse_args(
            ["play", "player1.rst", "player1.trn", "--decisions-dir", "logs"]
        )
        self.assertEqual(args.decisions_dir, Path("logs"))
        self.assertTrue(args.decisions)
        args = parser.parse_args(
            ["play", "player1.rst", "player1.trn", "--no-decisions"]
        )
        self.assertFalse(args.decisions)

    def test_cli_has_the_allies_option(self):
        parser = build_parser()
        args = parser.parse_args(
            ["play", "player1.rst", "player1.trn", "--allies", "1,2,5"]
        )
        self.assertEqual(args.allies, frozenset({1, 2, 5}))
        # Without the option nothing is friendly: single-player behaviour.
        args = parser.parse_args(["play", "player1.rst", "player1.trn"])
        self.assertEqual(args.allies, frozenset())


if __name__ == "__main__":
    unittest.main()
