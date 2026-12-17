import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from bots.tools import decision_story


def _rec(turn, race, kind, actor_kind, actor_id, code, name, value, **kw):
    rec = {
        "turn": turn,
        "race": race,
        "kind": kind,
        "actor": {"kind": actor_kind, "id": actor_id},
        "command": {"code": code, "name": name, "value": value},
        "summary": kw.pop("summary", f"{actor_kind} #{actor_id}: {name}={value}"),
        "reason": kw.pop("reason", "test reason"),
        "rule_ref": kw.pop("rule_ref", ["expert:E1"]),
        "inputs": kw.pop("inputs", {}),
        "alternatives": kw.pop("alternatives", []),
        "confidence": kw.pop("confidence", 0.5),
        "decision_id": kw.pop("decision_id", f"t{turn}-r{race}-{actor_kind}{actor_id}-{code}"),
    }
    rec.update(kw)
    return rec


def _ship(id, x=100, y=200, warp=0, mission=0, fuel=0, hull=1, name="SCOUT", col=0, eleS=0, eleM=0, damage=0):
    return SimpleNamespace(ID=id, xShip=x, yShip=y, warp=warp, mission=mission, eleN=fuel,
                           hull=hull, name_text=name, col=col, eleS=eleS, eleM=eleM, eleT=0, eleD=0,
                           damage=damage, enemy=0)


def _planet(pid, owner=1, natives=0, nrace=0, Ngov=0, Ntax=0, Nhappy=100, colonists=0, Ctax=0, Chappy=100,
            factories=0, mines=0, defposts=0, supplies=0, credits=0):
    return SimpleNamespace(Id=pid, pNum=owner, natives=natives, nrace=nrace, Ngov=Ngov, Ntax=Ntax,
                           Nhappy=Nhappy, colonists=colonists, Ctax=Ctax, Chappy=Chappy,
                           factories=factories, mines=mines, defposts=defposts, supplies=supplies, credits=credits)


def _target(tid, owner, x, y, hull=1, name="ENEMY"):
    return SimpleNamespace(id=tid, owner=owner, x=x, y=y, hull=hull, name_text=name)


def _rst(ships=None, planets=None, bases=None, targets=None):
    return SimpleNamespace(ships=ships or [], planets=planets or [], bases=bases or [], targets=targets or [])


class FakeRstStore:
    def __init__(self, mapping):
        self.mapping = mapping  # (turn, race) -> rst

    def get(self, turn, race):
        return self.mapping.get((turn, race))


class DecisionStoryTests(unittest.TestCase):
    def test_translate_command_mission_and_fuel(self):
        self.assertIn("beam up fuel", decision_story.translate_command({"code": 0x04, "name": "mission", "value": 11}))
        self.assertIn("warp", decision_story.translate_command({"code": 0x02, "name": "speed", "value": 7}))
        self.assertIn("260", decision_story.translate_command({"code": 0x0B, "name": "cargo_neutronium", "value": 260}))
        self.assertIn("колонист", decision_story.translate_command({"code": 0x10, "name": "cargo_colonists", "value": 40}))

    def test_render_chain_compact(self):
        rec = _rec(2, 1, "decision", "ship", 181, 0x04, "mission", 11,
                   rule_ref=["expert:E1", "mech:fuel"],
                   inputs={"assigned_role": "refuel", "convergence": {
                       "verdict": "pass", "meet_node": "P1.scout_cycle",
                       "top_path": ["G0", "P1_recon", "P1.scout_cycle"],
                       "bottom_path": ["P1.scout_cycle", "P1_recon", "G0"],
                       "violated": [], "reason": "ok"}})
        chain = decision_story.render_chain_compact(rec)
        self.assertIn("роль=refuel", chain)
        self.assertIn("P1.scout_cycle", chain)
        self.assertIn("G0", chain)
        self.assertIn("вердикт=pass", chain)

    def test_grouping_chronological(self):
        records = [
            _rec(2, 1, "decision", "ship", 2, 0x02, "speed", 0),
            _rec(1, 1, "decision", "ship", 1, 0x02, "speed", 5),
            _rec(2, 1, "decision", "ship", 2, 0x04, "mission", 11),
            _rec(2, 1, "decision", "planet", 7, 0x21, "native_tax", 0),
        ]
        blocks = decision_story.group_by_turn_actor(records)
        keys = [(b["turn"], b["actor"][0], b["actor"][1], len(b["records"])) for b in blocks]
        self.assertEqual(keys, [(1, "ship", 1, 1), (2, "ship", 2, 2), (2, "planet", 7, 1)])

    def test_flag_mission11_own_planet_idle_full_tank(self):
        recs = [
            _rec(2, 1, "decision", "ship", 181, 0x0B, "cargo_neutronium", 260,
                 summary="scout #181: load 0x0B = 260",
                 reason="idle: load fuel at 17 (assigned role: refuel)",
                 inputs={"assigned_role": "refuel", "situation": {"at_own_planet": True},
                         "convergence": {"verdict": "pass", "meet_node": "P1.scout_cycle", "top_path":["G0","P1_recon","P1.scout_cycle"], "bottom_path":["P1.scout_cycle","P1_recon","G0"], "violated":[]}}),
            _rec(2, 1, "decision", "ship", 181, 0x02, "speed", 0,
                 summary="scout #181: warp 0", reason="idle: load fuel at 17 (assigned role: refuel)",
                 inputs={"assigned_role": "refuel", "situation": {"at_own_planet": True},
                         "convergence": {"verdict": "pass", "meet_node": "P1.scout_cycle", "top_path":["G0","P1_recon","P1.scout_cycle"], "bottom_path":["P1.scout_cycle","P1_recon","G0"], "violated":[]}}),
            _rec(2, 1, "decision", "ship", 181, 0x04, "mission", 11,
                 summary="scout #181: mission 11", reason="idle: load fuel at 17 (assigned role: refuel)",
                 inputs={"assigned_role": "refuel", "situation": {"at_own_planet": True},
                         "convergence": {"verdict": "pass", "meet_node": "P1.scout_cycle", "top_path":["G0","P1_recon","P1.scout_cycle"], "bottom_path":["P1.scout_cycle","P1_recon","G0"], "violated":[]}}),
        ]
        rst_store = FakeRstStore({
            (2, 1): _rst(ships=[_ship(181, x=2162, y=2497, warp=0, mission=0, fuel=0, hull=1, name="OUTRIDER")]),
            (3, 1): _rst(ships=[_ship(181, x=2162, y=2497, warp=0, mission=11, fuel=260, hull=1, name="OUTRIDER")]),
        })
        flags = decision_story.detect_flags(recs, race=1, rst_store=rst_store)
        codes = [f["code"] for f in flags]
        self.assertIn("mission11_own_planet_idle", codes)
        msg = [f["message"] for f in flags if f["code"] == "mission11_own_planet_idle"][0]
        self.assertIn("260/260", msg)
        self.assertIn("beam-up", msg.lower())

    def test_flag_tailing_duplicate_route(self):
        recs = []
        # ship 181 visits planets 205 then 340
        for turn, planet, wp in ((3, 205, 31), (4, 340, 30)):
            recs += [
                _rec(turn, 1, "decision", "ship", 181, 0x02, "speed", 7, summary="scout #181: warp 7", reason=f"first wave: fly to #{planet} (assigned role: scout)", inputs={"assigned_role":"scout","situation":{"at_own_planet":False}}),
                _rec(turn, 1, "decision", "ship", 181, 0x03, "waypoint", wp, summary=f"scout #181: waypoint ({wp}, 1)", reason=f"first wave: fly to #{planet} (assigned role: scout)", inputs={"assigned_role":"scout","situation":{"at_own_planet":False}}),
            ]
        # ship 42 follows the same two planets one turn later
        for turn, planet, wp in ((4, 205, 31), (5, 340, 30)):
            recs += [
                _rec(turn, 1, "decision", "ship", 42, 0x02, "speed", 7, summary="scout #42: warp 7", reason=f"first wave: fly to #{planet} (assigned role: scout)", inputs={"assigned_role":"scout","situation":{"at_own_planet":False}}),
                _rec(turn, 1, "decision", "ship", 42, 0x03, "waypoint", wp, summary=f"scout #42: waypoint ({wp}, 1)", reason=f"first wave: fly to #{planet} (assigned role: scout)", inputs={"assigned_role":"scout","situation":{"at_own_planet":False}}),
            ]
        flags = decision_story.detect_flags(recs, race=1, rst_store=FakeRstStore({}))
        tail = [f for f in flags if f["code"] == "tailing_duplicate_route"]
        self.assertTrue(tail)
        self.assertIn("#42", tail[0]["message"])
        self.assertIn("#181", tail[0]["message"])
        self.assertIn("#205", tail[0]["message"])

    def test_flag_enemy_contact_ignored(self):
        recs = [
            _rec(9, 1, "decision", "ship", 37, 0x08, "unload", 0, summary="scout #37: unload to planet 60", reason="first wave (assigned role: colonizer)", inputs={"assigned_role":"colonizer","situation":{"at_own_planet":False}}),
            _rec(9, 1, "decision", "ship", 37, 0x02, "speed", 7, summary="scout #37: warp 7", reason="fly", inputs={"assigned_role":"colonizer","situation":{"at_own_planet":False}}),
            _rec(9, 1, "decision", "ship", 37, 0x04, "mission", 11, summary="scout #37: mission 11", reason="beam up fuel", inputs={"assigned_role":"colonizer","situation":{"at_own_planet":False}}),
        ]
        rst_store = FakeRstStore({
            (9, 1): _rst(
                ships=[_ship(37, x=2282, y=2454, warp=8, mission=11, fuel=194)],
                targets=[_target(156, owner=5, x=2282, y=2454, name="OUTRIDER CLASS SCOUT")],
            ),
        })
        flags = decision_story.detect_flags(recs, race=1, rst_store=rst_store)
        enemy = [f for f in flags if f["code"] == "enemy_contact_ignored"]
        self.assertTrue(enemy)
        self.assertIn("0.0 ly", enemy[0]["message"])
        self.assertIn("OUTRIDER", enemy[0]["message"])

    def test_enemy_contact_ignored_skips_allies(self):
        recs = [
            _rec(9, 1, "decision", "ship", 37, 0x02, "speed", 7,
                 summary="scout #37: warp 7", reason="fly",
                 inputs={"assigned_role": "colonizer",
                         "situation": {"at_own_planet": False}}),
            _rec(9, 1, "decision", "ship", 37, 0x04, "mission", 11,
                 summary="scout #37: mission 11", reason="beam up fuel",
                 inputs={"assigned_role": "colonizer",
                         "situation": {"at_own_planet": False}}),
        ]
        rst_store = FakeRstStore({
            (9, 1): _rst(
                ships=[_ship(37, x=2282, y=2454, warp=8, mission=11, fuel=194)],
                targets=[
                    _target(156, owner=5, x=2282, y=2454, name="OUTRIDER CLASS SCOUT"),
                    _target(200, owner=6, x=2290, y=2454, name="QUIETUS"),
                ],
            ),
        })
        # without allies the foreign owner is reported (old behaviour)
        plain = decision_story.detect_flags(recs, race=1, rst_store=rst_store)
        plain_enemy = [f for f in plain if f["code"] == "enemy_contact_ignored"]
        self.assertEqual(len(plain_enemy), 1)
        self.assertIn("#156", plain_enemy[0]["message"])
        # race 1 is on the mp team {1,2,5,7,9}: owner 5 is friendly
        flags = decision_story.detect_flags(
            recs, race=1, rst_store=rst_store, allies={2, 5, 7, 9}
        )
        enemy = [f for f in flags if f["code"] == "enemy_contact_ignored"]
        self.assertEqual(len(enemy), 1)
        self.assertIn("#200", enemy[0]["message"])
        self.assertIn("QUIETUS", enemy[0]["message"])
        self.assertNotIn("#156", enemy[0]["message"])

    def test_load_race_allies_from_match_json(self):
        with tempfile.TemporaryDirectory() as td:
            archive = Path(td) / "archive"
            archive.mkdir()
            (archive / "match.json").write_text(
                json.dumps(
                    {
                        "races": {
                            "mp": [1, 2, 5, 7, 9],
                            "opponent": [3, 4, 6, 8, 10, 11],
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                decision_story.load_race_allies(archive, 1), {2, 5, 7, 9}
            )
            self.assertEqual(
                decision_story.load_race_allies(archive, 6), {3, 4, 8, 10, 11}
            )
            # source may be a nested logs/decisions dir: search parents
            nested = archive / "logs" / "decisions" / "mp"
            nested.mkdir(parents=True)
            self.assertEqual(
                decision_story.load_race_allies(nested, 1), {2, 5, 7, 9}
            )

    def test_load_race_allies_missing_or_malformed(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(decision_story.load_race_allies(Path(td), 1), set())
            archive = Path(td) / "bad"
            archive.mkdir()
            (archive / "match.json").write_text("{not json", encoding="utf-8")
            self.assertEqual(decision_story.load_race_allies(archive, 1), set())
            (archive / "match.json").write_text(
                json.dumps({"races": {"mp": "oops"}}), encoding="utf-8"
            )
            self.assertEqual(decision_story.load_race_allies(archive, 1), set())

    def test_flag_native_tax_zero_streak(self):
        recs = []
        for turn in range(7, 11):
            recs.append(_rec(turn, 1, "decision", "planet", 7, 0x21, "native_tax", 0,
                             summary="planet 7: native tax = 0",
                             reason="set the native tax that keeps NHAPPY non-negative"))
        rst_store = FakeRstStore({
            (9, 1): _rst(planets=[_planet(7, owner=1, natives=57835, nrace=9, Ngov=8, Ntax=0, Nhappy=100, colonists=1, Ctax=0)]),
        })
        flags = decision_story.detect_flags(recs, race=1, rst_store=rst_store)
        nt = [f for f in flags if f["code"] == "native_tax_zero_streak"]
        self.assertTrue(nt)
        self.assertIn("T7", nt[0]["message"])
        self.assertIn("натив", nt[0]["message"].lower())
        self.assertIn("логистика", nt[0]["message"].lower())

    def test_render_story_no_rst(self):
        recs = [
            _rec(1, 1, "decision", "ship", 1, 0x02, "speed", 7,
                 summary="scout #1: warp 7", reason="go explore",
                 inputs={"assigned_role":"scout","convergence":{"verdict":"pass","meet_node":"P1.scout_cycle","top_path":["G0","P1_recon","P1.scout_cycle"],"bottom_path":["P1.scout_cycle","P1_recon","G0"],"violated":[]}}),
        ]
        md = decision_story.render_race_story(Path("/tmp/fake"), 1, recs, rst_store=None)
        self.assertIn("Хронологическая история решений", md)
        self.assertIn("Корабль #1", md)
        self.assertIn("P1.scout_cycle", md)
        self.assertIn("ветка:", md.lower())

    def test_render_story_with_rst_before_after(self):
        recs = [
            _rec(2, 1, "decision", "ship", 181, 0x02, "speed", 0,
                 summary="scout #181: warp 0", reason="idle refuel",
                 inputs={"assigned_role":"refuel","situation":{"at_own_planet":True},
                         "convergence":{"verdict":"pass","meet_node":"P1.scout_cycle","top_path":["G0","P1_recon","P1.scout_cycle"],"bottom_path":["P1.scout_cycle","P1_recon","G0"],"violated":[]}}),
        ]
        rst_store = FakeRstStore({
            (2, 1): _rst(ships=[_ship(181, x=2162, y=2497, warp=0, mission=0, fuel=0)]),
            (3, 1): _rst(ships=[_ship(181, x=2162, y=2497, warp=0, mission=11, fuel=260)]),
        })
        md = decision_story.render_race_story(Path("/tmp/fake"), 1, recs, rst_store=rst_store)
        self.assertIn("RST:", md)
        self.assertIn("fuel 0→260", md)

    def test_alternatives_are_labelled_rejected_candidates(self):
        recs = [
            _rec(
                1, 1, "decision", "base", 17, 0x35, "base_build", 1,
                decision_id="t1-r1-base17-35",
                alternatives=[
                    {
                        "option": "hull2 NOCTURNE CLASS DESTROYER",
                        "why_not": (
                            "first-wave light armed scout allows at most 1 "
                            "beam and no torpedoes/bays; hull has 4 beam "
                            "slot(s), 2 torpedo tube(s), 0 bay(s)"
                        ),
                    }
                ],
            )
        ]
        compact = decision_story.render_race_story(Path("/tmp/fake"), 1, recs)
        self.assertIn("Отклонённые кандидаты (не приказ):", compact)
        self.assertNotIn("Альтернативы:", compact)
        self.assertIn("[t1-r1-base17-35]", compact)
        verbose = decision_story.render_race_story(
            Path("/tmp/fake"), 1, recs, verbose=True
        )
        self.assertIn("Отклонённые кандидаты (не приказ):", verbose)
        self.assertIn("`t1-r1-base17-35`", verbose)

    def test_cli_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "decisions" / "mp" / "turn001" / "in" / "turn001"
            root.mkdir(parents=True)
            rec = _rec(1, 1, "decision", "ship", 1, 0x02, "speed", 7,
                       summary="scout #1: warp 7", reason="go",
                       inputs={"assigned_role":"scout","convergence":{"verdict":"pass","meet_node":"P1.scout_cycle","top_path":["G0","P1_recon","P1.scout_cycle"],"bottom_path":["P1.scout_cycle","P1_recon","G0"],"violated":[]}})
            (root / "race1.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            out = Path(td) / "out"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = decision_story.main([str(Path(td) / "decisions"), "--race", "1", "--out-dir", str(out)])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "race1.story.md").exists())
            text = (out / "race1.story.md").read_text(encoding="utf-8")
            self.assertIn("Корабль #1", text)
            self.assertIn("Сводка по дереву правил", text)


    def test_native_tax_not_flagged_for_zero_natives_or_unowned(self):
        records = []
        for planet_id in (205, 304):
            for turn in range(5, 10):
                records.append(
                    _rec(
                        turn, 1, "decision", "planet", planet_id,
                        0x21, "native_tax", 0,
                        summary=f"planet {planet_id}: native tax = 0",
                        reason="set the native tax that keeps NHAPPY non-negative",
                    )
                )
        rst_store = FakeRstStore(
            {
                (7, 1): _rst(
                    planets=[
                        _planet(205, owner=1, natives=0, Ntax=0, Nhappy=100, colonists=1),
                        _planet(304, owner=4, natives=91128, Ntax=0, Nhappy=100, colonists=1),
                    ]
                )
            }
        )
        flags = decision_story.detect_flags(records, race=1, rst_store=rst_store)
        self.assertFalse(
            [flag for flag in flags if flag["code"] == "native_tax_zero_streak"]
        )

    def test_tailing_ignores_freighters(self):
        records = []
        for ship_id in (40, 153):
            for turn in (5, 6, 7):
                records.append(
                    _rec(
                        turn, 1, "decision", "ship", ship_id,
                        0x03, "waypoint", 17,
                        summary=f"freighter #{ship_id}: waypoint (1, 1)",
                        reason="carry supplies to #17 (assigned role: logistics)",
                        inputs={"assigned_role": "logistics"},
                    )
                )
        rst_store = FakeRstStore(
            {
                (5, 1): _rst(
                    ships=[
                        _ship(40, hull=15, name="SMALL DEEP SPACE FREIGHTER"),
                        _ship(153, hull=15, name="SMALL DEEP SPACE FREIGHTER"),
                    ]
                )
            }
        )
        flags = decision_story.detect_flags(records, race=1, rst_store=rst_store)
        self.assertFalse(
            [
                flag
                for flag in flags
                if flag["code"]
                in ("tailing_duplicate_route", "duplicate_target_same_turn")
            ]
        )

    def test_enemy_contact_excludes_transports(self):
        records = []
        for ship_id, role in ((40, "logistics"), (181, "scout")):
            for code, name, value, reason in (
                (0x02, "speed", 7, "fly"),
                (0x04, "mission", 1, "explore"),
            ):
                records.append(
                    _rec(
                        9, 1, "decision", "ship", ship_id, code, name, value,
                        summary=f"#{ship_id}: {name}={value}",
                        reason=reason,
                        inputs={
                            "assigned_role": role,
                            "situation": {"at_own_planet": False},
                        },
                    )
                )
        rst_store = FakeRstStore(
            {
                (9, 1): _rst(
                    ships=[
                        _ship(40, x=100, y=100, hull=15, name="SMALL DEEP SPACE FREIGHTER"),
                        _ship(181, x=100, y=100, hull=1, name="OUTRIDER CLASS SCOUT"),
                    ],
                    targets=[
                        _target(156, owner=5, x=110, y=100, hull=1, name="OUTRIDER CLASS SCOUT")
                    ],
                )
            }
        )
        flags = decision_story.detect_flags(records, race=1, rst_store=rst_store)
        enemy = [flag for flag in flags if flag["code"] == "enemy_contact_ignored"]
        self.assertEqual([flag["actor"]["id"] for flag in enemy], [181])

    def test_mission11_episodes_are_aggregated(self):
        records = []
        for turn in range(2, 6):
            for code, name, value in (
                (0x0B, "cargo_neutronium", 260),
                (0x02, "speed", 0),
                (0x04, "mission", 11),
            ):
                records.append(
                    _rec(
                        turn, 1, "decision", "ship", 181, code, name, value,
                        summary=f"scout #181: {name}={value}",
                        reason="idle: load fuel at 17 (assigned role: refuel)",
                        inputs={
                            "assigned_role": "refuel",
                            "situation": {"at_own_planet": True},
                        },
                    )
                )
        rst_store = FakeRstStore(
            {
                (2, 1): _rst(ships=[_ship(181, fuel=0, hull=1)]),
                (6, 1): _rst(ships=[_ship(181, fuel=260, mission=11, hull=1)]),
            }
        )
        flags = decision_story.detect_flags(records, race=1, rst_store=rst_store)
        mission = [
            flag for flag in flags if flag["code"] == "mission11_own_planet_idle"
        ]
        self.assertEqual(len(mission), 1)
        self.assertIn("T2–T5", mission[0]["message"])
        self.assertIn("4 ход", mission[0]["message"])

    def test_compact_mode_is_shorter_and_hides_repeats(self):
        records = []
        for turn in range(1, 4):
            records.append(
                _rec(
                    turn, 1, "decision", "planet", 7, 0x21, "native_tax", 0,
                    summary="planet 7: native tax = 0",
                    reason="set the native tax that keeps NHAPPY non-negative",
                )
            )
            records.append(
                _rec(
                    turn, 1, "decision", "ship", 1, 0x02, "speed", 7,
                    summary="scout #1: warp 7",
                    reason="fly",
                    inputs={"assigned_role": "scout"},
                )
            )
        compact = decision_story.render_race_story(Path("/tmp/fake"), 1, records)
        verbose = decision_story.render_race_story(
            Path("/tmp/fake"), 1, records, verbose=True
        )
        self.assertLess(len(compact.splitlines()), len(verbose.splitlines()))
        self.assertNotIn("#### Корабль", compact)
        self.assertIn("#### Корабль", verbose)
        self.assertEqual(compact.count("налог нативов 0"), 1)
        self.assertGreaterEqual(verbose.count("налог нативов = 0"), 3)


if __name__ == "__main__":
    unittest.main()
