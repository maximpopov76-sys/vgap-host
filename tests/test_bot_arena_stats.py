"""Unit tests for the arena statistics producer (resilience sidebar)."""

from __future__ import annotations

import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bots.tools import arena_stats
from bots.tools.arena_stats import (
    FIELDS,
    average_rows,
    backfill,
    build_display,
    match_record,
    migrate_legacy,
    run_block,
    update_live,
)
from bots.tools.bot_metrics import RaceMetrics


def seat(**overrides):
    row = {
        "planets": 7,
        "bases": 2,
        "ships": 12,
        "factories": 634,
        "mines": 556,
        "mined": 54300,
        "alchemists": 1,
        "dry": 3,
        "score": 767,
    }
    row.update(overrides)
    return row


def record(
    match_id: str,
    *,
    mp,
    run="series-a",
    duration=60.0,
    started="2026-12-13T10:00:00",
    turn=20,
    turns=20,
):
    return {
        "matchId": match_id,
        "run": run,
        "seed": 1,
        "turns": turns,
        "started": started,
        "duration": duration,
        "finished": True,
        "turn": turn,
        "mp": mp,
    }


def first_line(document):
    return document["layout"][0]


def tables(document):
    return [node for node in document["layout"] if node.get("type") == "table"]


def table(document):
    found = tables(document)
    if len(found) != 1:
        raise AssertionError(f"expected one table, got {len(found)}")
    return found[0]


class ArenaStatsTests(unittest.TestCase):
    def test_average_rows_only_our_bot(self):
        records = [
            record("a", mp=seat()),
            record("b", mp=seat(score=967, dry=1)),
        ]
        rows = average_rows(records)
        self.assertEqual([row["label"] for row in rows], ["MP"])
        self.assertEqual(rows[0]["score"], 867)
        self.assertEqual(rows[0]["dry"], 2)
        self.assertEqual(list(rows[0]), ["label", *FIELDS])

    def test_average_rows_ignore_records_without_mp_metrics(self):
        # Old records kept the opponent name under ``opponent``: never a row.
        rows = average_rows(
            [{"matchId": "old", "opponentName": "romulus", "opponent": "romulus"}]
        )
        self.assertEqual(rows, [])

    def test_run_block_idle_uses_the_last_match(self):
        block = run_block(
            [
                record(
                    "a", mp=seat(), run="run-0003", started="2026-12-13T10:00:00"
                ),
                record(
                    "b",
                    mp=seat(),
                    run="run-0004",
                    started="2026-12-13T11:00:00",
                    turn=37,
                    turns=100,
                ),
            ]
        )
        self.assertEqual(
            block,
            {"name": "run-0004", "turn": 37, "turns": 100, "active": False},
        )

    def test_run_block_without_records(self):
        self.assertEqual(
            run_block([]),
            {"name": "?", "turn": 0, "turns": 0, "active": False},
        )

    def _live_match(
        self, directory: Path, name: str, progress: dict, state: dict | None = None
    ) -> Path:
        work = directory / name
        work.mkdir(parents=True)
        (work / "progress.json").write_text(
            json.dumps(progress), encoding="utf-8"
        )
        if state is not None:
            (work / "state.json").write_text(
                json.dumps(state), encoding="utf-8"
            )
        return work

    def test_run_block_live_match_is_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._live_match(
                Path(tmp),
                "m1",
                {"turn": 37, "turns": 100},
                {
                    "config": {"series_name": "run-0004", "turns": 100},
                    "completed": 36,
                },
            )
            block = run_block([record("a", mp=seat())], work)
            self.assertEqual(
                block,
                {"name": "run-0004", "turn": 37, "turns": 100, "active": True},
            )

    def test_run_block_does_not_count_a_recorded_match_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._live_match(
                Path(tmp), "a", {"turn": 20, "turns": 20, "elapsed": 100.0}
            )
            block = run_block([record("a", mp=seat())], work)
            self.assertFalse(block["active"])
            self.assertEqual(block["turn"], 20)

    def test_build_display_is_a_schema_1_widget_with_only_mp(self):
        document = build_display(
            [
                record(
                    "a", mp=seat(), started="2026-12-13T10:00:00"
                ),
                record(
                    "b", mp=seat(), started="2026-12-13T11:00:00"
                ),
            ]
        )
        self.assertEqual(document["schema"], 1)
        self.assertEqual(document["id"], "vgap-arena")
        self.assertIn("updatedAt", document)
        self.assertTrue(document["layout"])
        self.assertLessEqual(len(document["layout"]), 80)
        self.assertNotIn("format", document)
        self.assertNotIn("averages", document)
        self.assertNotIn("last", document)
        self.assertNotIn("current", document)
        avg = table(document)
        self.assertEqual(len(tables(document)), 1)
        self.assertEqual(avg["header"][0], "")
        self.assertEqual(
            [row["cells"][0] for row in avg["rows"]], ["Avg", "Last"]
        )

    def test_run_line_blinks_only_for_an_active_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self._live_match(
                Path(tmp),
                "m1",
                {"turn": 37, "turns": 100},
                {
                    "config": {"series_name": "run-0004", "turns": 100},
                    "completed": 36,
                },
            )
            active = first_line(build_display([record("a", mp=seat())], work))
            idle = first_line(build_display([record("a", mp=seat())]))
        self.assertEqual(active["segments"][0]["text"], "run-0004")
        self.assertEqual(active["segments"][0]["role"], "orange")
        self.assertTrue(active["segments"][0]["blink"])
        self.assertEqual(
            active["segments"][1], {"text": " TURN:", "role": "muted"}
        )
        self.assertEqual(active["segments"][2]["text"], "37")
        self.assertEqual(active["segments"][2]["role"], "orange")
        self.assertEqual(idle["segments"][0]["text"], "series-a")
        self.assertNotIn("blink", idle["segments"][0])

    def test_average_table_headers_cells_roles_and_rounding(self):
        document = build_display(
            [
                record(
                    "a",
                    mp=seat(
                        planets=209.916,
                        bases=14.416,
                        ships=412.333,
                        mined=54321.5,
                        alchemists=11.25,
                        dry=94.333,
                        score=5955.25,
                    ),
                )
            ]
        )
        avg = table(document)
        self.assertEqual(
            avg["header"],
            ["", "PL", "BS", "SHP", "MND", "ALC", "DRY", "TimS"],
        )
        self.assertEqual(avg["widths"], [4, 3, 2, 3, 4, 3, 3, 4])
        self.assertLessEqual(
            sum(avg["widths"]) + len(avg["widths"]) - 1, 40
        )
        self.assertEqual(avg["align"][0], "left")
        self.assertTrue(all(item == "right" for item in avg["align"][1:]))
        row = avg["rows"][0]
        self.assertEqual(
            row["cells"],
            ["Avg", "210", "14", "412", "54.3", "11", "94", "5955"],
        )
        self.assertEqual(
            row["roles"],
            [
                "green",
                "green",
                "blue",
                "yellow",
                "purple",
                "orange",
                "red",
                "green",
            ],
        )

    def test_dry_ships_zero_is_green_and_positive_is_red(self):
        green = build_display([record("a", mp=seat(dry=0))])
        red = build_display([record("a", mp=seat(dry=3))])
        self.assertEqual(table(green)["rows"][0]["roles"][6], "green")
        self.assertEqual(table(red)["rows"][0]["roles"][6], "red")

    def test_last_table_and_match_id(self):
        document = build_display(
            [
                record(
                    "a", mp=seat(score=100), started="2026-12-13T10:00:00"
                ),
                record(
                    "b",
                    mp=seat(score=967, dry=1),
                    started="2026-12-13T11:00:00",
                ),
            ]
        )
        last = table(document)
        self.assertEqual(
            [row["cells"][0] for row in last["rows"]], ["Avg", "Last"]
        )
        self.assertEqual(last["rows"][1]["cells"][-1], "967↑")
        match = next(
            node for node in document["layout"] if node.get("kind") == "match"
        )
        self.assertEqual(match["items"][0]["label"], "match")
        self.assertEqual(match["items"][0]["value"], "b")
        self.assertEqual(match["items"][0]["role"], "muted")

    def test_mined_cell_is_megatons_in_four_characters(self):
        cases = {
            0: "0.0",
            None: "0.0",
            54300: "54.3",
            99949: "99.9",
            100000: "100",
            1234567: "1235",
        }
        for kt, text in cases.items():
            with self.subTest(kt=kt):
                cell = arena_stats._mined_cell(kt)
                self.assertEqual(cell, text)
                self.assertLessEqual(len(cell), 4)

    def test_last_row_arrows_and_widths(self):
        document = build_display(
            [
                record(
                    "a",
                    mp=seat(
                        planets=100,
                        bases=10,
                        ships=100,
                        mined=50000,
                        alchemists=1,
                        dry=0,
                        score=100,
                    ),
                    started="2026-12-13T10:00:00",
                ),
                record(
                    "b",
                    mp=seat(
                        planets=110,
                        bases=10,
                        ships=90,
                        mined=60000,
                        alchemists=1,
                        dry=1,
                        score=100,
                    ),
                    started="2026-12-13T11:00:00",
                ),
            ]
        )
        grid = table(document)
        self.assertEqual(
            grid["rows"][0]["cells"],
            ["Avg", "105", "10", "95", "55.0", "1", "0", "100"],
        )
        self.assertEqual(
            grid["rows"][1]["cells"],
            ["Last", "110↑", "10=", "90↓", "60.0↑", "1=", "1↑", "100="],
        )
        self.assertEqual(
            grid["rows"][1]["roles"],
            ["blue", "green", "muted", "red", "green", "muted", "green", "muted"],
        )
        self.assertEqual(grid["header"], ["", "PL", "BS", "SHP", "MND", "ALC", "DRY", "TimS"])
        self.assertEqual(grid["widths"], [4, 4, 3, 4, 5, 4, 4, 5])
        self.assertLessEqual(
            sum(grid["widths"]) + len(grid["widths"]) - 1, 40
        )

    def test_backfill_recomputes_metrics_and_keeps_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match = root / "m1"
            match.mkdir()
            (match / "match.json").write_text("{}", encoding="utf-8")
            registry = root / "registry.json"
            display = root / "widget.json"
            old = record("m1", mp=seat(mined=0))
            registry.write_text(json.dumps({"m1": old}), encoding="utf-8")
            fresh = dict(old)
            fresh["run"] = "different-series"
            fresh["mp"] = seat(mined=101126)
            with mock.patch.object(
                arena_stats, "match_record", return_value=fresh
            ):
                document = backfill([root], registry=registry, display=display)
            stored = json.loads(registry.read_text(encoding="utf-8"))
            self.assertEqual(stored["m1"]["mp"]["mined"], 101126)
            self.assertEqual(stored["m1"]["run"], "series-a")
            self.assertEqual(table(document)["rows"][0]["cells"][4], "101")

    def test_backfill_prefers_the_archive_of_the_recorded_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            off = root / "first" / "m1"
            enforce = root / "second" / "m1"
            off.mkdir(parents=True)
            enforce.mkdir(parents=True)
            (off / "match.json").write_text(
                json.dumps({"series": "panel-r5-off"}), encoding="utf-8"
            )
            # Series only in the live config, as old archives store it.
            (enforce / "match.json").write_text("{}", encoding="utf-8")
            (enforce / "state.json").write_text(
                json.dumps({"config": {"series_name": "panel-r5-enforce"}}),
                encoding="utf-8",
            )
            registry = root / "registry.json"
            display = root / "widget.json"
            old = record("m1", mp=seat(), run="panel-r5-enforce")
            registry.write_text(json.dumps({"m1": old}), encoding="utf-8")
            seen = []

            def fake_match_record(match):
                seen.append(Path(match))
                fresh = dict(old)
                fresh["mp"] = seat(mined=101126 if match == enforce else 5000)
                return fresh

            with mock.patch.object(
                arena_stats, "match_record", side_effect=fake_match_record
            ):
                backfill(
                    [root / "first", root / "second"],
                    registry=registry,
                    display=display,
                )
            self.assertEqual(seen, [enforce])
            stored = json.loads(registry.read_text(encoding="utf-8"))
            self.assertEqual(stored["m1"]["mp"]["mined"], 101126)
            self.assertEqual(stored["m1"]["run"], "panel-r5-enforce")

    def test_backfill_falls_back_to_root_order_without_a_series_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first" / "m1"
            second = root / "second" / "m1"
            first.mkdir(parents=True)
            second.mkdir(parents=True)
            (first / "match.json").write_text("{}", encoding="utf-8")
            (second / "match.json").write_text("{}", encoding="utf-8")
            registry = root / "registry.json"
            display = root / "widget.json"
            old = record("m1", mp=seat(), run="unknown-series")
            registry.write_text(json.dumps({"m1": old}), encoding="utf-8")
            seen = []

            def fake_match_record(match):
                seen.append(Path(match))
                return dict(old)

            with mock.patch.object(
                arena_stats, "match_record", side_effect=fake_match_record
            ):
                backfill(
                    [root / "first", root / "second"],
                    registry=registry,
                    display=display,
                )
            self.assertEqual(seen, [first])

    def test_old_record_without_mined_shows_zero(self):
        old = seat()
        del old["mined"]
        document = build_display([record("a", mp=old)])
        # label, planets, bases, ships, then MND
        self.assertEqual(table(document)["rows"][0]["cells"][4], "0.0")

    def test_table_without_last_has_only_the_avg_row(self):
        document = build_display(
            [
                record("a", mp=seat(), started="2026-12-13T10:00:00"),
                {"matchId": "b", "started": "2026-12-14T10:00:00"},
            ]
        )
        rows = table(document)["rows"]
        self.assertEqual([row["cells"][0] for row in rows], ["Avg"])

    def test_empty_registry_still_has_a_valid_layout(self):
        document = build_display([])
        self.assertEqual(document["schema"], 1)
        self.assertTrue(document["layout"])
        line = first_line(document)
        self.assertEqual(line["type"], "line")
        self.assertEqual(line["segments"][0]["text"], "?")
        self.assertEqual(line["segments"][2]["text"], "0")
        self.assertEqual(tables(document), [])

    def test_update_live_keeps_tables_and_changes_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = root / "registry.json"
            display = root / "widget.json"
            records = {"a": record("a", mp=seat())}
            registry.write_text(json.dumps(records), encoding="utf-8")
            work = self._live_match(
                root,
                "m1",
                {"turn": 37, "turns": 100},
                {"config": {"series_name": "run-0004", "turns": 100}},
            )
            with mock.patch.object(arena_stats, "REGISTRY_PATH", registry):
                before = build_display(list(records.values()))
                before["updatedAt"] = "2026-12-13T00:00:00+00:00"
                display.write_text(json.dumps(before), encoding="utf-8")
                after = update_live(work, display=display)
        self.assertNotEqual(after["updatedAt"], before["updatedAt"])
        self.assertEqual(tables(after), tables(before))
        self.assertEqual(first_line(after)["segments"][0]["text"], "run-0004")
        self.assertTrue(first_line(after)["segments"][0]["blink"])

    def test_update_live_rebuilds_a_legacy_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = root / "registry.json"
            display = root / "widget.json"
            registry.write_text(
                json.dumps({"a": record("a", mp=seat())}), encoding="utf-8"
            )
            display.write_text(
                json.dumps(
                    {
                        "format": 2,
                        "run": {"name": "old", "turn": 1},
                        "averages": {"matches": 1, "rows": []},
                    }
                ),
                encoding="utf-8",
            )
            work = self._live_match(root, "m1", {"turn": 5, "turns": 10})
            with mock.patch.object(arena_stats, "REGISTRY_PATH", registry):
                document = update_live(work, display=display)
        self.assertEqual(document["schema"], 1)
        self.assertNotIn("format", document)
        self.assertEqual(first_line(document)["segments"][0]["text"], "?")
        self.assertEqual(first_line(document)["segments"][2]["text"], "5")

    def test_migrate_legacy_keeps_all_matches_and_values(self):
        legacy = {
            "format": 2,
            "updatedAt": "2026-12-15T15:11:30+00:00",
            "run": {
                "name": "panel-playbook-enforce-nodry-3",
                "turn": 50,
                "turns": 50,
                "active": False,
            },
            "averages": {
                "matches": 12,
                "rows": [
                    {
                        "label": "MP",
                        "planets": 209.916666,
                        "bases": 14.416666,
                        "ships": 412.333333,
                        "factories": 5056.333333,
                        "mines": 5371.25,
                        "alchemists": 11.25,
                        "dry": 94.333333,
                        "score": 5955.25,
                    }
                ],
            },
            "last": {
                "matchId": "s6009-t50-self-r1-11-std",
                "rows": [
                    {
                        "label": "MP",
                        "planets": 205.0,
                        "bases": 12.0,
                        "ships": 390.0,
                        "factories": 4613.0,
                        "mines": 5125.0,
                        "alchemists": 11.0,
                        "dry": 77.0,
                        "score": 5068.0,
                    }
                ],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = Path(tmp) / "arena.json"
            widget_path = Path(tmp) / "widget.json"
            legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
            document = migrate_legacy(legacy_path, display=widget_path)
            on_disk = json.loads(widget_path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, document)
        self.assertEqual(document["schema"], 1)
        self.assertEqual(
            first_line(document)["segments"][0]["text"],
            "panel-playbook-enforce-nodry-3",
        )
        self.assertIn("matches: 12", json.dumps(document["layout"]))
        rows = table(document)["rows"]
        self.assertEqual(
            rows[0]["cells"],
            ["Avg", "210", "14", "412", "0.0", "11", "94", "5955"],
        )
        self.assertEqual(
            rows[1]["cells"],
            ["Last", "205↓", "12↓", "390↓", "0.0=", "11=", "77↓", "5068↓"],
        )
        match = next(
            node for node in document["layout"] if node.get("kind") == "match"
        )
        self.assertEqual(
            match["items"][0]["value"], "s6009-t50-self-r1-11-std"
        )

    # -- match_record: run name and dry ships ------------------------------
    def _archive(
        self,
        root: Path,
        *,
        match: dict,
        state: dict | None = None,
        logs: dict[str, str] | None = None,
        metrics: dict | None = None,
    ) -> Path:
        archive = root / "m1"
        archive.mkdir(parents=True)
        (archive / "match.json").write_text(json.dumps(match), encoding="utf-8")
        if state is not None:
            (archive / "state.json").write_text(
                json.dumps(state), encoding="utf-8"
            )
        if logs:
            with tarfile.open(archive / "logs.tar.gz", "w:gz") as tar:
                for name, text in logs.items():
                    data = text.encode()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        if metrics is not None:
            (archive / "metrics.json").write_text(
                json.dumps(metrics), encoding="utf-8"
            )
        return archive

    @staticmethod
    def _summary(dry: int) -> str:
        return (
            json.dumps(
                {
                    "kind": "turn-summary",
                    "command": {"name": "turn-summary"},
                    "inputs": {"dry_ships": dry},
                }
            )
            + "\n"
        )

    def test_match_record_reads_series_and_the_last_turn_summary_dry(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
                Path(tmp),
                match={
                    "series": "run-0004",
                    "turns_requested": 20,
                    "finished": True,
                    "races": {"mp": [1, 2]},
                },
                logs={
                    "decisions/mp/turn019/in/turn019/race1.jsonl": self._summary(9),
                    "decisions/mp/turn020/in/turn020/race1.jsonl": self._summary(2),
                    "decisions/mp/turn020/in/turn020/race2.jsonl": self._summary(3),
                },
            )
            rows = [
                RaceMetrics(
                    race=1,
                    turn=20,
                    planets=5,
                    bases=2,
                    ships=4,
                    factories=10,
                    mines=20,
                    mined=54300,
                    alchemy=1,
                    htech=7,
                    warships=9,
                    freighters=11,
                    score=100,
                )
            ]
            with mock.patch.object(arena_stats, "collect", return_value=rows):
                result = match_record(archive)
            self.assertEqual(result["run"], "run-0004")
            self.assertEqual(result["mp"]["dry"], 5)
            self.assertEqual(result["mp"]["planets"], 5)
            self.assertEqual(result["mp"]["score"], 100)
            self.assertEqual(result["mp"]["mined"], 54300)
            self.assertEqual(result["mp"]["factories"], 10)
            self.assertEqual(result["mp"]["htech"], 7)
            self.assertEqual(result["mp"]["warships"], 9)
            self.assertEqual(result["mp"]["freighters"], 11)
            self.assertTrue(set(FIELDS) <= set(result["mp"]))

    def test_match_record_uses_state_series_name_and_metrics_dry(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
                Path(tmp),
                match={"turns_requested": 20, "races": {"mp": [1]}},
                state={
                    "config": {"series_name": "run-0007", "bot_races": [1]},
                    "completed": 20,
                },
                metrics={
                    "snapshots": {
                        "20": [
                            {"race": 1, "dry": 4},
                            {"race": 2, "dry_ships": 1},
                        ]
                    }
                },
            )
            rows = [RaceMetrics(race=1, turn=20, planets=5)]
            with mock.patch.object(arena_stats, "collect", return_value=rows):
                result = match_record(archive)
            self.assertEqual(result["run"], "run-0007")
            self.assertEqual(result["mp"]["dry"], 5)

    def test_match_record_falls_back_to_the_series_directory_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            series = Path(tmp) / "series-1001-1010"
            series.mkdir()
            (series / "manifest.json").write_text("{}", encoding="utf-8")
            archive = self._archive(
                series, match={"turns_requested": 1, "races": {"mp": [1]}}
            )
            with mock.patch.object(arena_stats, "collect", return_value=[]):
                self.assertEqual(
                    match_record(archive)["run"], "series-1001-1010"
                )

    def test_match_record_without_a_name_is_a_question_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
                Path(tmp), match={"turns_requested": 1, "races": {"mp": [1]}}
            )
            with mock.patch.object(arena_stats, "collect", return_value=[]):
                self.assertEqual(match_record(archive)["run"], "?")


if __name__ == "__main__":
    unittest.main()
