"""Tests for decision ids and the decision/outcome attribution tool.

The VPA database is built byte by byte with the helpers of
``tests/test_vpadb.py``; the decision logs are small synthetic JSONL files.
No real game data is needed.
"""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_vpadb import database, dblock, turn  # noqa: E402

from bots.tools import attribute_decisions as attribution  # noqa: E402
from vgap_bot.decisions import Decision, DecisionLog  # noqa: E402


# ---------------------------------------------------------------------------
# synthetic VPA records
# ---------------------------------------------------------------------------

def planet_record(pid, *, owner=2, factories=10, mines=5, defense=5,
                  colonists=1000, supplies=0, N=0, T=0, D=0, M=0,
                  funds=0, Ctax=0, Ntax=0):
    rec = bytearray(87)
    struct.pack_into("<h", rec, 0, 1)           # when0
    struct.pack_into("<h", rec, 2, 2)           # when
    struct.pack_into("<h", rec, 4, owner)
    rec[6:9] = b"123"
    struct.pack_into("<h", rec, 9, mines)
    struct.pack_into("<h", rec, 11, factories)
    struct.pack_into("<h", rec, 13, defense)
    struct.pack_into("<i", rec, 15, N)
    struct.pack_into("<i", rec, 19, T)
    struct.pack_into("<i", rec, 23, D)
    struct.pack_into("<i", rec, 27, M)
    struct.pack_into("<i", rec, 31, colonists)
    struct.pack_into("<i", rec, 35, supplies)
    struct.pack_into("<i", rec, 39, funds)
    struct.pack_into("<h", rec, 67, Ctax)
    struct.pack_into("<h", rec, 69, Ntax)
    struct.pack_into("<h", rec, 83, 50)         # climate
    return struct.pack("<h", pid) + bytes(rec)


def ship_record(sid, *, owner=2, x=100, y=100, warp=3, mission=1,
                hull=10):
    rec = bytearray(121)
    struct.pack_into("<h", rec, 2, owner)
    rec[4:7] = b"123"
    struct.pack_into("<h", rec, 7, warp)
    struct.pack_into("<h", rec, 13, x)
    struct.pack_into("<h", rec, 15, y)
    struct.pack_into("<h", rec, 19, hull)
    struct.pack_into("<h", rec, 33, mission)
    rec[45:49] = b"Test"
    return struct.pack("<h", sid) + bytes(rec)


def base_record(pid, *, owner=2, defense=5, order=0, El=1, Hl=1, Wl=1,
                Tl=1, cEl=0, cHl=0, cWl=0, cTl=0):
    rec = bytearray(154)
    struct.pack_into("<h", rec, 0, owner)
    struct.pack_into("<h", rec, 2, defense)
    struct.pack_into("<h", rec, 6, El)
    struct.pack_into("<h", rec, 8, Hl)
    struct.pack_into("<h", rec, 10, Wl)
    struct.pack_into("<h", rec, 12, Tl)
    struct.pack_into("<h", rec, 132, 0)         # fighters
    struct.pack_into("<h", rec, 138, order)
    struct.pack_into("<h", rec, 140, cHl)
    struct.pack_into("<h", rec, 142, cEl)
    struct.pack_into("<h", rec, 144, cWl)
    struct.pack_into("<h", rec, 148, cTl)
    return struct.pack("<h", pid) + bytes(rec)


def turn_state(number, *, planets=(), ships=(), bases=()):
    blocks = []
    if planets:
        blocks.append(dblock(
            b"PLAN", len(planets),
            b"".join(planet_record(entry[0], **entry[1]) for entry in planets),
        ))
    if bases:
        blocks.append(dblock(
            b"BASE", len(bases),
            b"".join(base_record(entry[0], **entry[1]) for entry in bases),
        ))
    if ships:
        blocks.append(dblock(b"SHIP", len(ships), b"".join(ships)))
    return turn(number, tuple(blocks))


# ---------------------------------------------------------------------------
# synthetic decision logs
# ---------------------------------------------------------------------------

def decision(turn_number, race, kind, actor_id, command, value=None,
             rule_ref=("heuristic:test",), inputs=None):
    return {
        "turn": turn_number,
        "race": race,
        "timestamp": "2026-12-12T00:00:00",
        "actor": {"kind": kind, "id": actor_id},
        "command": {"code": 0, "name": command, "value": value},
        "summary": f"{kind} {actor_id}: {command}",
        "reason": "synthetic test decision",
        "rule_ref": list(rule_ref),
        "inputs": dict(inputs or {}),
        "alternatives": [],
        "confidence": 0.5,
    }


def write_logs(root, by_turn_race):
    root = Path(root)
    for (turn_number, race), records in by_turn_race.items():
        directory = root / f"turn{turn_number:03d}"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"race{race}.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )


class AttributionCase(unittest.TestCase):
    """Three turns of one small galaxy shared by most tests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "VPA2.DB"
        self.db.write_bytes(
            database(
                turn_state(
                    1,
                    planets=[
                        (10, dict(owner=2, factories=10)),
                        (20, dict(owner=2, factories=10)),
                    ],
                    bases=[(10, dict(owner=2, defense=5))],
                    ships=[ship_record(100, x=100, y=100),
                           ship_record(101, x=200, y=100)],
                ),
                turn_state(
                    2,
                    planets=[
                        (10, dict(owner=2, factories=12)),
                        (20, dict(owner=2, factories=12)),
                    ],
                    bases=[(10, dict(owner=2, defense=7))],
                    ships=[ship_record(100, x=108, y=100),
                           ship_record(101, x=208, y=100)],
                ),
                turn_state(
                    3,
                    planets=[
                        (10, dict(owner=2, factories=14)),
                        (20, dict(owner=3, factories=20)),
                    ],
                    bases=[(10, dict(owner=2, defense=8))],
                    ships=[ship_record(101, x=216, y=100)],
                ),
            )
        )
        self.logs = self.root / "logs"
        write_logs(
            self.logs,
            {
                (1, 2): [
                    decision(1, 2, "empire", 2, "strategy", "early",
                             rule_ref=["race:test"],
                             inputs={"phase": "early"}),
                    decision(1, 2, "ship", 100, "speed", 4,
                             rule_ref=["heuristic:move"],
                             inputs={"mission": 1, "warp": 4,
                                     "waypoint": [120, 100]}),
                    decision(1, 2, "ship", 100, "waypoint", 120,
                             rule_ref=["heuristic:move"],
                             inputs={"mission": 1, "warp": 4,
                                     "waypoint": [120, 100]}),
                    decision(1, 2, "ship", 100, "mission", 1,
                             rule_ref=["heuristic:move"],
                             inputs={"mission": 1, "warp": 4,
                                     "waypoint": [120, 100]}),
                    decision(1, 2, "ship", 101, "waypoint", 220,
                             rule_ref=["heuristic:progress"],
                             inputs={"mission": 1, "warp": 4,
                                     "waypoint": [220, 100]}),
                    decision(1, 2, "planet", 10, "factories", 12,
                             rule_ref=["heuristic:factory"]),
                    decision(1, 2, "base", 10, "base_defense", 7,
                             rule_ref=["heuristic:defense"]),
                    decision(1, 2, "ship", 999, "speed", 1,
                             rule_ref=["heuristic:ghost"],
                             inputs={"waypoint": [1, 1]}),
                ],
                (3, 2): [
                    decision(3, 2, "ship", 101, "waypoint", 230,
                             rule_ref=["heuristic:late"],
                             inputs={"waypoint": [230, 100]}),
                ],
            },
        )

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, horizon=2):
        return attribution.run(
            [str(self.logs)], db_paths=[str(self.db)], horizon=horizon
        )

    def units_by_intent(self, units):
        return {unit.intent_id: unit for unit in units}


# ---------------------------------------------------------------------------
# decision_id
# ---------------------------------------------------------------------------

class DecisionIdTests(unittest.TestCase):
    def test_log_writes_stable_unique_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = DecisionLog(Path(tmp), game="G1")
            first = Decision(turn=4, race=2, actor={"kind": "ship", "id": 7},
                             command=0x02, reason="a", rule_ref="heuristic:a")
            second = Decision(turn=4, race=2, actor={"kind": "ship", "id": 7},
                              command=0x04, reason="b", rule_ref="heuristic:b")
            other = Decision(turn=4, race=2, actor={"kind": "planet", "id": 7},
                             command=0x17, reason="c", rule_ref="heuristic:c")
            for record in (first, second, other):
                log.record(record)
            log.write()
            lines = (
                Path(tmp) / "G1" / "turn004" / "race2.jsonl"
            ).read_text(encoding="utf-8").splitlines()
            ids = [json.loads(line)["decision_id"] for line in lines]
            self.assertEqual(
                ids,
                ["t4-r2-ship7-1", "t4-r2-ship7-2", "t4-r2-planet7-1"],
            )
            self.assertEqual(len(ids), len(set(ids)))

    def test_unrecorded_decision_keeps_the_old_schema(self):
        record = Decision(turn=1, race=1, actor={"kind": "ship", "id": 1},
                          command=0x02, reason="x", rule_ref="heuristic:x")
        self.assertEqual(record.decision_id, "")
        self.assertNotIn("decision_id", record.to_dict())


# ---------------------------------------------------------------------------
# attribution
# ---------------------------------------------------------------------------

class ShipAttributionTests(AttributionCase):
    def test_ship_commands_are_one_intent(self):
        units, _ = self.run_tool()
        by_intent = self.units_by_intent(units)
        intent = by_intent["t1-r2-ship100"]
        self.assertEqual(
            intent.commands, ["mission", "speed", "waypoint"]
        )
        self.assertEqual(intent.rule_refs, ["heuristic:move"])
        self.assertEqual(intent.phase, "early")

    def test_ship_lost_after_moving_is_failure(self):
        units, _ = self.run_tool()
        intent = self.units_by_intent(units)["t1-r2-ship100"]
        self.assertTrue(intent.attributed)
        self.assertEqual(intent.label, "failure")
        self.assertEqual(intent.outcome.status, "ship-lost")
        self.assertEqual(intent.outcome.evidence["ship_lost_turn"], 3)

    def test_ship_moving_toward_the_target_is_success(self):
        units, _ = self.run_tool()
        intent = self.units_by_intent(units)["t1-r2-ship101"]
        self.assertEqual(intent.label, "success")
        self.assertEqual(intent.outcome.status, "moving")
        self.assertLess(
            intent.outcome.evidence["distance_closest"],
            intent.outcome.evidence["distance_start"],
        )


class PlanetAndBaseAttributionTests(AttributionCase):
    def test_planet_structure_reaches_target(self):
        units, _ = self.run_tool()
        planet_units = [unit for unit in units if unit.actor_kind == "planet"]
        self.assertEqual(len(planet_units), 1)
        self.assertEqual(planet_units[0].label, "success")
        self.assertEqual(planet_units[0].outcome.status, "target-reached")

    def test_planet_lost_is_failure(self):
        # factories 10 -> 20 but the owner changes: the colony is lost.
        records = [
            decision(1, 2, "planet", 20, "factories", 20,
                     rule_ref=["heuristic:factory"]),
        ]
        write_logs(self.root / "lost", {(1, 2): records})
        units = attribution.build_units(
            attribution.load_decisions([str(self.root / "lost")])[0],
            attribution.load_vpa_databases([str(self.db)])[0],
            horizon=2,
        )
        self.assertEqual(units[0].label, "failure")
        self.assertEqual(units[0].outcome.status, "planet-lost")

    def test_base_defense_reaches_target(self):
        units, _ = self.run_tool()
        base_units = [unit for unit in units if unit.actor_kind == "base"]
        self.assertEqual(len(base_units), 1)
        self.assertEqual(base_units[0].label, "success")
        self.assertEqual(base_units[0].outcome.status, "target-reached")


class UnattributedTests(AttributionCase):
    def test_missing_actor_and_no_observable_target(self):
        units, result = self.run_tool()
        by_intent = self.units_by_intent(units)
        self.assertFalse(by_intent["t1-r2-ship999"].attributed)
        self.assertEqual(
            by_intent["t1-r2-ship999"].outcome.status, "missing-baseline"
        )
        empire = next(unit for unit in units if unit.actor_kind == "empire")
        self.assertFalse(empire.attributed)
        self.assertEqual(empire.outcome.status, "no-observable-target")
        totals = result["totals"]
        self.assertEqual(totals["unattributed"], 3)
        self.assertEqual(
            totals["unattributed_reasons"],
            {"missing-baseline": 1, "no-observable-target": 1,
             "no-future": 1},
        )

    def test_last_turn_has_no_future(self):
        units, _ = self.run_tool()
        late = self.units_by_intent(units)["t3-r2-ship101"]
        self.assertFalse(late.attributed)
        self.assertEqual(late.outcome.status, "no-future")


class StatisticsTests(AttributionCase):
    def test_rule_stats_use_laplace_and_keep_breakdowns(self):
        _, result = self.run_tool()
        rules = result["rules"]
        factory = rules["heuristic:factory"]
        self.assertEqual(factory["attempts"], 1)
        self.assertEqual(factory["success"], 1)
        self.assertEqual(factory["failure"], 0)
        self.assertEqual(factory["success_rate"], 0.6667)  # (1+1)/(1+0+2)
        self.assertEqual(factory["by_race"]["2"]["attempts"], 1)
        self.assertEqual(factory["by_phase"]["early"]["success"], 1)

        move = rules["heuristic:move"]
        self.assertEqual(move["attempts"], 1)
        self.assertEqual(move["failure"], 1)
        self.assertEqual(move["success_rate"], 0.3333)    # (0+1)/(0+1+2)

    def test_neutral_outcomes_are_attempts_but_not_in_the_rate(self):
        records = [
            decision(1, 2, "planet", 10, "planet_fcode", 123,
                     rule_ref=["heuristic:fcode"]),
        ]
        write_logs(self.root / "neutral", {(1, 2): records})
        _, result = attribution.run(
            [str(self.root / "neutral")], db_paths=[str(self.db)], horizon=2
        )
        row = result["rules"]["heuristic:fcode"]
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["neutral"], 1)
        self.assertEqual(row["decided"], 0)
        self.assertEqual(row["success_rate"], 0.5)        # (0+1)/(0+0+2)
        self.assertIsNone(row["success_rate_raw"])


class CliTests(AttributionCase):
    def test_cli_writes_json_markdown_and_outcomes(self):
        json_path = self.root / "out" / "rule-stats.json"
        md_path = self.root / "out" / "REPORT.md"
        outcomes = self.root / "out" / "outcomes.jsonl"
        code = attribution.main([
            str(self.logs),
            "--db", str(self.db),
            "--horizon", "2",
            "--json", str(json_path),
            "--md", str(md_path),
            "--outcomes", str(outcomes),
        ])
        self.assertEqual(code, 0)
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertIn("totals", payload)
        self.assertIn("rules", payload)
        self.assertEqual(payload["sources"]["horizon"], 2)
        self.assertEqual(
            len(outcomes.read_text(encoding="utf-8").splitlines()),
            payload["totals"]["units"],
        )
        report = md_path.read_text(encoding="utf-8")
        self.assertIn("# Атрибуция решений", report)
        self.assertIn("## 2. Покрытие", report)
        self.assertIn("## 5. Ограничения", report)
        self.assertIn("Лапласа", report)


if __name__ == "__main__":
    unittest.main()
