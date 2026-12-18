"""Tests for the probe metrics collector (``bots.tools.probe_metrics``).

The pure helpers are tested with synthetic records.  The archive test runs
read-only against ``arena/matches/18_dec_003_50t_idlefix_romulus`` when it
is present and cross-checks the RST metrics against ``metrics.json``
(snapshot 50) and the official totals against ``match.json``.

Note the turn offset: the archive stores the RSTs of turns 1..50 while
``match.json`` scores are from RST turn 51 (after the last turn was
resolved), so the official totals are intentionally larger than the RST
totals of the last archived turn.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bots.tools import probe_metrics as probe
from vgap_bot.hullfunc import default_hull_functions

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = (
    PROJECT_ROOT / "arena" / "matches" / "18_dec_003_50t_idlefix_romulus"
)


# ---------------------------------------------------------------------------
# seats
# ---------------------------------------------------------------------------
class SeatMappingTests(unittest.TestCase):
    def test_legacy_races_fallback(self) -> None:
        match = {
            "races": {"mp": [2, 1], "opponent": [3]},
            "opponent": "romulus",
        }
        seats, owner, warnings = probe.seats_from_sources(match)
        self.assertEqual([seat["name"] for seat in seats], ["mp", "romulus"])
        self.assertEqual(seats[0]["races"], [1, 2])
        self.assertEqual(seats[1]["races"], [3])
        self.assertEqual(owner, {1: "mp", 2: "mp", 3: "romulus"})
        self.assertEqual(warnings, [])

    def test_explicit_three_way_seats_win_over_races(self) -> None:
        match = {
            "seats": [
                {"name": "The Q", "driver": "theq", "races": [1, 2, 3, 4]},
                {"name": "Romulus", "driver": "romulus", "races": "5-8"},
                {"name": "mpBot", "driver": "mp", "races": [9, 10, 11]},
            ],
            "races": {"mp": [1], "opponent": [2]},
        }
        seats, owner, _ = probe.seats_from_sources(match)
        self.assertEqual(
            [seat["name"] for seat in seats], ["The Q", "Romulus", "mpBot"]
        )
        self.assertEqual(seats[1]["races"], [5, 6, 7, 8])
        self.assertEqual(owner[1], "The Q")
        self.assertEqual(owner[11], "mpBot")

    def test_seats_mapping_form(self) -> None:
        match = {
            "seats": {
                "The Q": {"driver": "theq", "races": [1, 2]},
                "mpBot": {"driver": "mp", "races": [3, 4]},
            }
        }
        seats, owner, _ = probe.seats_from_sources(match)
        self.assertEqual([seat["name"] for seat in seats], ["The Q", "mpBot"])
        self.assertEqual(owner[3], "mpBot")

    def test_single_seat_self_probe(self) -> None:
        match = {"opponent": "self", "races": {"mp": list(range(1, 12))}}
        seats, owner, _ = probe.seats_from_sources(match)
        self.assertEqual(len(seats), 1)
        self.assertEqual(seats[0]["races"], list(range(1, 12)))
        self.assertEqual(set(owner.values()), {"mp"})

    def test_duplicate_race_keeps_first_and_warns(self) -> None:
        match = {
            "seats": [
                {"name": "a", "races": [1, 2]},
                {"name": "b", "races": [2, 3]},
            ]
        }
        seats, owner, warnings = probe.seats_from_sources(match)
        self.assertEqual(owner[2], "a")
        self.assertEqual(seats[1]["races"], [3])
        self.assertTrue(warnings)

    def test_state_fallback(self) -> None:
        state = {"config": {"bot_races": [4, 5]}}
        seats, owner, _ = probe.seats_from_sources({}, state)
        self.assertEqual(seats[0]["races"], [4, 5])
        self.assertEqual(owner, {4: "mp", 5: "mp"})

    def test_progress_adds_opponent_to_state_seat(self) -> None:
        state = {"config": {"bot_races": [1, 2]}}
        progress = {
            "mp_races": [1, 2],
            "opponent_races": [3, 4],
            "opponent_name": "romulus",
        }
        seats, owner, _ = probe.seats_from_sources({}, state, progress)
        self.assertEqual(
            [(seat["name"], seat["races"]) for seat in seats],
            [("mp", [1, 2]), ("romulus", [3, 4])],
        )
        self.assertEqual(owner[4], "romulus")

    def test_race_number_ranges(self) -> None:
        self.assertEqual(probe.race_numbers("1-3, 6,9-8"), [1, 2, 3, 6, 8, 9])
        self.assertEqual(probe.race_numbers([1, "2-3", 12]), [1, 2, 3])


# ---------------------------------------------------------------------------
# metrics, trajectories, milestones
# ---------------------------------------------------------------------------
class MetricTests(unittest.TestCase):
    def test_ship_kind_partition(self) -> None:
        funcs = default_hull_functions(105)
        self.assertEqual(probe.ship_kind(105, hull_funcs=funcs), "alchemy")
        self.assertEqual(probe.ship_kind(104, hull_funcs=funcs), "refinery")
        self.assertEqual(probe.ship_kind(13, hull_funcs=funcs), "warship")
        self.assertEqual(probe.ship_kind(15, hull_funcs=funcs), "freighter")

    def test_trajectory_summary(self) -> None:
        records = [
            {"turn": 1, "rst_turn": 1, "planets": 1, "score": 10,
             "hull_counts": {"1": 1}},
            {"turn": 2, "rst_turn": 2, "planets": 4, "score": 30,
             "hull_counts": {"1": 2}},
        ]
        summary = probe.trajectory_summary(records)
        self.assertEqual(summary["turns"], 2)
        self.assertEqual(summary["first_turn"], 1)
        self.assertEqual(summary["last_turn"], 2)
        self.assertEqual(
            summary["series"]["planets"],
            {"first": 1, "last": 4, "min": 1, "max": 4, "delta": 3,
             "samples": 2},
        )
        self.assertNotIn("turn", summary["series"])
        self.assertNotIn("hull_counts", summary["series"])

    def test_trajectory_summary_handles_gaps(self) -> None:
        records = [
            {"turn": 1, "ships": 5},
            {"turn": 3, "ships": 15},
        ]
        summary = probe.trajectory_summary(records)
        self.assertEqual(summary["series"]["ships"]["samples"], 2)
        self.assertEqual(summary["series"]["ships"]["delta"], 10)

    def test_trajectory_summary_empty(self) -> None:
        self.assertEqual(
            probe.trajectory_summary([]),
            {"turns": 0, "first_turn": None, "last_turn": None, "series": {}},
        )

    def test_milestone_turns(self) -> None:
        records = [
            {"turn": 1, "alchemy_ships": 0, "ships": 5, "bases": 0,
             "colonies": 0},
            {"turn": 2, "alchemy_ships": 0, "ships": 9, "bases": 1,
             "colonies": 1},
            {"turn": 3, "alchemy_ships": 1, "ships": 20, "bases": 1,
             "colonies": 2},
            {"turn": 4, "alchemy_ships": 2, "ships": 500, "bases": 2,
             "colonies": 3},
        ]
        self.assertEqual(
            probe.milestone_turns(records),
            {
                "merlin_turn": 3,
                "ship_500_turn": 4,
                "first_base_turn": 2,
                "first_colony_turn": 2,
            },
        )

    def test_milestone_summary_averages_only_reached(self) -> None:
        entries = [
            {"race": 1, "milestones": {"merlin_turn": None}},
            {"race": 2, "milestones": {"merlin_turn": 10}},
            {"race": 3, "milestones": {"merlin_turn": 20}},
        ]
        summary = probe.milestone_summary(entries, "merlin_turn")
        self.assertEqual(summary["by_race"], {"1": None, "2": 10, "3": 20})
        self.assertEqual(summary["mean"], 15.0)
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["min"], 10)
        self.assertEqual(summary["max"], 20)

    def test_seat_aggregate(self) -> None:
        seat = {"name": "s", "driver": "d", "races": [1, 2]}
        entries = [
            {
                "race": 1,
                "final": {"score": 100, "planets": 2},
                "official": {"score": 110},
                "milestones": {"merlin_turn": 5},
            },
            {
                "race": 2,
                "final": {"score": 300, "planets": 4},
                "official": {"score": 330},
                "milestones": {"merlin_turn": None},
            },
        ]
        aggregate = probe.seat_aggregate(seat, entries)
        self.assertEqual(aggregate["score_total"], 400)
        self.assertEqual(aggregate["score_mean"], 200.0)
        self.assertEqual(aggregate["official_score_total"], 440)
        self.assertEqual(aggregate["official_score_source"], "races")
        self.assertEqual(aggregate["averages"]["planets"], 3.0)
        self.assertEqual(aggregate["milestones"]["merlin_turn"]["mean"], 5.0)
        self.assertEqual(aggregate["milestones"]["merlin_turn"]["count"], 1)

    def test_seat_aggregate_official_seat_rows_fallback(self) -> None:
        seat = {"name": "The Q", "driver": "theq", "races": [1, 2]}
        entries = [
            {"race": 1, "final": {"score": 10}, "official": None,
             "milestones": {}},
            {"race": 2, "final": {"score": 20}, "official": None,
             "milestones": {}},
        ]
        aggregate = probe.seat_aggregate(
            seat, entries, {"The Q": {"score": 35, "per_race": 17.5}}
        )
        self.assertEqual(aggregate["official_score_total"], 35)
        self.assertEqual(aggregate["official_score_mean"], 35.0)
        self.assertEqual(aggregate["official_score_source"], "seats")


# ---------------------------------------------------------------------------
# timings
# ---------------------------------------------------------------------------
class TimingTests(unittest.TestCase):
    def test_flatten_numeric_skips_bools_and_strings(self) -> None:
        flat = dict(
            probe.flatten_numeric(
                {"host": 0.5, "mp": {"play": 0.2, "name": "x"},
                 "ok": True}
            )
        )
        self.assertEqual(flat, {"host": 0.5, "mp.play": 0.2})

    def test_aggregate_stages(self) -> None:
        aggregate = probe.aggregate_stages(
            [("host", 0.5), ("host", 1.5), ("mp.play", 0.2)]
        )
        self.assertEqual(aggregate["host"]["total"], 2.0)
        self.assertEqual(aggregate["host"]["mean"], 1.0)
        self.assertEqual(aggregate["host"]["min"], 0.5)
        self.assertEqual(aggregate["host"]["max"], 1.5)
        self.assertEqual(aggregate["host"]["count"], 2)
        self.assertEqual(aggregate["mp.play"]["total"], 0.2)

    def test_history_timings(self) -> None:
        rows, stages = probe.history_timings(
            [
                {"turn": 1, "seconds": 2.0,
                 "stages": {"host": 0.5, "mp": {"play": 0.3}}},
                {"turn": 2, "seconds": 1.0,
                 "stages": {"host": 0.25, "mp": {"play": 0.1}}},
            ]
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["stages"]["host"], 0.5)
        self.assertEqual(stages["turn_total"]["total"], 3.0)
        self.assertEqual(stages["host"]["total"], 0.75)
        self.assertEqual(stages["mp.play"]["mean"], 0.2)

    def test_parse_log_timings(self) -> None:
        text = "\n".join(
            [
                "[2026-12-18 02:58:00]   mp seat: rc=0 (0.30s)",
                "[2026-12-18 02:58:00]   romulus: rc=0 (0.08s)",
                "[2026-12-18 02:58:00]   mp seat: rc=0 (0.20s)",
                "[2026-12-18 02:58:00] [turn 001/50] mp=673 rom=786 "
                "\u0394=-113 | ships 5/6 | 0.3s/turn ETA 00:16",
                "[2026-12-18 02:59:10] VPA replay finished in 37.4s",
            ]
        )
        stages = probe.parse_log_timings(text)
        self.assertAlmostEqual(stages["mp_seat"]["total"], 0.5)
        self.assertEqual(stages["mp_seat"]["count"], 2)
        self.assertAlmostEqual(stages["romulus"]["total"], 0.08)
        self.assertAlmostEqual(stages["turn_total_reported"]["total"], 0.3)
        self.assertAlmostEqual(stages["vpa_replay"]["total"], 37.4)

    def test_build_timings_merges_external(self) -> None:
        meta = {
            "history": [
                {"turn": 1, "seconds": 2.0,
                 "stages": {"host": 0.5, "mp": 0.25}},
            ],
            "durations": {"match_seconds": 2.0, "seconds_per_turn": 2.0},
        }
        timing = probe.build_timings(
            meta,
            external={"stages": {"digest": 1.25}},
            log_text="[x]   mp seat: rc=0 (0.30s)",
            analysis={"wall_seconds": 0.1},
        )
        self.assertEqual(timing["stages_source"], "history.stages")
        self.assertEqual(timing["stages"]["host"]["total"], 0.5)
        self.assertEqual(timing["totals"]["turn_seconds_total"], 2.0)
        self.assertEqual(
            timing["external_stages"]["digest"]["total"], 1.25
        )
        self.assertEqual(timing["log_fallback"]["stages"]["mp_seat"]["total"],
                         0.3)
        self.assertEqual(timing["analysis"]["wall_seconds"], 0.1)

    def test_build_timings_without_stages(self) -> None:
        timing = probe.build_timings(
            {"history": [{"turn": 1, "seconds": 0.5}], "durations": {}}
        )
        self.assertIsNone(timing["stages_source"])
        self.assertEqual(timing["stages"]["turn_total"]["total"], 0.5)
        self.assertIsNone(timing["log_fallback"])

    def test_stage_totals_fill_missing_history_stages(self) -> None:
        timing = probe.build_timings(
            {
                "history": [
                    {"turn": 1, "seconds": 1.0},
                    {"turn": 2, "seconds": 1.0},
                ],
                "durations": {},
                "turns_completed": 2,
                "stage_totals": {"host_seconds": 4.0, "seat_mp": 2.0},
            }
        )
        self.assertEqual(timing["stages_source"], "stage_totals")
        self.assertEqual(timing["stages"]["host_seconds"]["total"], 4.0)
        self.assertEqual(timing["stages"]["host_seconds"]["mean"], 2.0)
        self.assertEqual(timing["stage_totals"]["seat_mp"], 2.0)


# ---------------------------------------------------------------------------
# markdown
# ---------------------------------------------------------------------------
class MarkdownTests(unittest.TestCase):
    def test_render_minimal_document(self) -> None:
        document = {
            "meta": {
                "match_id": "x",
                "seed": 1,
                "opponent": "self",
                "turns_analyzed": 1,
                "first_turn": 1,
                "last_turn": 1,
                "turns_requested": 1,
                "turns_completed": 1,
                "official_rst_turn": None,
                "durations": {"match_seconds": 1.0,
                              "seconds_per_turn": 1.0},
            },
            "seats": [
                {
                    "name": "mp", "driver": "mp", "races": [1],
                    "race_count": 1, "score_total": 10, "score_mean": 10.0,
                    "official_score_total": 10,
                    "official_score_mean": 10.0,
                    "averages": {"planets": 1},
                    "milestones": {},
                }
            ],
            "races": {
                "1": {
                    "race": 1, "seat": "mp", "name": "Feds",
                    "final": {"score": 10}, "official": None,
                    "milestones": {},
                }
            },
            "timings": {"totals": {}, "stages": {}, "analysis": {},
                        "stages_source": None},
            "warnings": [],
        }
        text = probe.render_markdown(document)
        self.assertIn("# Probe metrics: x", text)
        self.assertIn("| mp | mp | 1 |", text)
        self.assertIn("_No stage timings recorded._", text)


# ---------------------------------------------------------------------------
# real archive (read-only)
# ---------------------------------------------------------------------------
@unittest.skipUnless(
    (ARCHIVE / "turns.tar.gz").is_file(), "arena archive is not available"
)
class RealArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.document = probe.collect(ARCHIVE)
        cls.match = json.loads((ARCHIVE / "match.json").read_text())
        snapshots = json.loads(
            (ARCHIVE / "metrics.json").read_text()
        )["snapshots"]
        cls.snapshot = {row["race"]: row for row in snapshots["50"]}

    def test_every_race_has_a_final_record(self) -> None:
        self.assertEqual(len(self.document["races"]), 11)
        for race, entry in self.document["races"].items():
            self.assertIsNotNone(entry["final"], f"race {race}")
            self.assertEqual(entry["final"]["turn"], 50)
            self.assertEqual(entry["missing_turns"], [])

    def test_final_metrics_match_snapshot_50(self) -> None:
        shared = {
            "planets": "planets",
            "bases": "bases",
            "ships": "ships",
            "factories": "factories",
            "mines": "mines",
            "supplies": "supplies",
            "credits": "credits",
            "mined_total": "mined",
            "score": "score",
            "tech_H": "htech",
            "alchemy_ships": "alchemy",
            "refinery_ships": "refinery",
            "freighters": "freighters",
            "warships": "warships",
        }
        for race, entry in self.document["races"].items():
            final = entry["final"]
            expected = self.snapshot[int(race)]
            for ours, theirs in shared.items():
                self.assertEqual(
                    final[ours],
                    expected[theirs],
                    f"race {race}: {ours} != snapshot {theirs}",
                )

    def test_mined_minerals_add_up(self) -> None:
        for race, entry in self.document["races"].items():
            final = entry["final"]
            self.assertEqual(
                final["mined_total"],
                final["mined_T"] + final["mined_D"]
                + final["mined_M"] + final["mined_N"],
                f"race {race}",
            )
            self.assertEqual(
                final["ships"],
                final["warships"] + final["freighters"]
                + final["alchemy_ships"] + final["refinery_ships"],
                f"race {race}",
            )

    def test_seat_totals_match_snapshot_and_official(self) -> None:
        seats = {seat["name"]: seat for seat in self.document["seats"]}
        scores = self.match["scores"]
        self.assertEqual(seats["mp"]["official_score_total"], scores["mp"])
        self.assertEqual(
            seats["romulus"]["official_score_total"], scores["opponent"]
        )
        for name, key in (("mp", "mp"), ("romulus", "opponent")):
            races = set(self.match["races"][key])
            expected = sum(
                row["score"]
                for race, row in self.snapshot.items()
                if race in races
            )
            self.assertEqual(seats[name]["score_total"], expected)

    def test_official_turn_warning(self) -> None:
        self.assertTrue(
            any(
                "RST turn 51" in warning
                for warning in self.document["warnings"]
            )
        )

    def test_turns_limit(self) -> None:
        document = probe.collect(ARCHIVE, turns_limit=2)
        self.assertEqual(document["meta"]["turns_analyzed"], 2)
        for entry in document["races"].values():
            self.assertEqual(entry["final"]["turn"], 2)
            self.assertEqual(entry["trajectory_summary"]["turns"], 2)

    def test_missing_turn_is_reported(self) -> None:
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with tarfile.open(ARCHIVE / "turns.tar.gz", "r:gz") as tar:
                for turn in (1, 3):
                    member = f"turns/t{turn:03d}/rst/player1.rst"
                    raw = tar.extractfile(member).read()
                    path = (
                        root / "turns" / f"t{turn:03d}" / "rst" / "player1.rst"
                    )
                    path.parent.mkdir(parents=True)
                    path.write_bytes(raw)
            (root / "match.json").write_text(
                json.dumps(
                    {"match_id": "gap", "races": {"mp": [1]}}
                )
            )
            document = probe.collect(root)
            self.assertEqual(
                document["races"]["1"]["missing_turns"], [2]
            )
            self.assertTrue(
                any(
                    "turns missing from the archive" in warning
                    for warning in document["warnings"]
                )
            )

    def test_cli_writes_json_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "probe.json"
            md_path = Path(tmp) / "probe.md"
            code = probe.main(
                [
                    str(ARCHIVE),
                    "--turns", "1",
                    "--json-out", str(json_path),
                    "--md-out", str(md_path),
                ]
            )
            self.assertEqual(code, 0)
            data = json.loads(json_path.read_text())
            self.assertEqual(data["meta"]["turns_analyzed"], 1)
            self.assertIn("# Probe metrics", md_path.read_text())

    def test_cli_json_stdout(self) -> None:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = probe.main(
                [str(ARCHIVE), "--turns", "1", "--json"]
            )
        self.assertEqual(code, 0)
        data = json.loads(buffer.getvalue())
        self.assertEqual(data["schema"], probe.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
