"""Tests for the rule extractor (``bots.tools.rule_extract``).

All tests build small synthetic JSONL records, so no game data is needed.
Run with::

    python -m unittest tests.test_rule_extract -v
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from bots.tools import rule_extract as rx


# ---------------------------------------------------------------------------
# synthetic records
# ---------------------------------------------------------------------------

def action(typ: str, *, target: str = "planet", ident: int = 1,
           delta: object = 1) -> dict:
    return {"type": typ, "target": {"kind": target, "id": ident},
            "delta": delta}


def planet(ident: int = 1, *, ctax: int = 5) -> dict:
    return {"id": ident, "Ctax": ctax}


def ship(ident: int = 1) -> dict:
    return {"id": ident}


def base(ident: int = 1) -> dict:
    return {"id": ident}


def record(turn: int, actions: list[dict] | None = None, *,
           source: str = "game1", race: int = 1,
           planets: list[dict] | None = None,
           ships: list[dict] | None = None,
           bases: list[dict] | None = None,
           credits: int = 0,
           contacts: dict | None = None,
           score: dict | None = None,
           report: str | None = None) -> dict:
    rec = {
        "meta": {"source_db": source, "race": race, "turn": turn,
                 "timestamp": None},
        "state": {
            "credits": credits,
            "tech": None,
            "planets": planets or [],
            "ships": ships or [],
            "bases": bases or [],
            "contacts": contacts or {"planets": {}, "ships": {}, "bases": {}},
            "score": score,
        },
        "actions": [dict(a, turn=turn) for a in (actions or [])],
    }
    if report is not None:
        rec["report_raw"] = report
    return rec


def write_jsonl(path: Path, records: list[dict]) -> Path:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8")
    return path


def small_game(source: str = "game1", race: int = 1) -> list[dict]:
    """Four turns with expansion, builds, combat and a tax change."""
    return [
        record(1, [action("colonize"), action("build_mines"),
                   action("move_ship", target="ship")],
               source=source, race=race,
               planets=[planet(1)], ships=[ship(1)], bases=[base(1)],
               credits=100, contacts={"planets": {"2": 1}, "ships": {"2": 3},
                                      "bases": {}}),
        record(2, [action("build_factories"), action("build_ship",
                                                    target="ship"),
                   action("ship_lost", target="ship")],
               source=source, race=race,
               planets=[planet(1), planet(2)], ships=[ship(1), ship(2)],
               bases=[base(1)], credits=120),
        record(3, [action("colonize"), action("set_tax", delta={"from": 5,
                                                               "to": 8}),
                   action("lose_mines", delta=-3)],
               source=source, race=race,
               planets=[planet(1), planet(2), planet(3)],
               ships=[ship(1), ship(2), ship(3)], bases=[base(1)],
               credits=140),
        record(4, [action("build_defense"), action("move_ship",
                                                  target="ship")],
               source=source, race=race,
               planets=[planet(1), planet(2), planet(3)],
               ships=[ship(1), ship(2), ship(3), ship(4)], bases=[base(1)],
               credits=160),
    ]


# ---------------------------------------------------------------------------
# action classification and loading
# ---------------------------------------------------------------------------

class ActionClassificationTests(unittest.TestCase):
    def test_player_actions(self):
        for typ in ("build_mines", "move_ship", "colonize", "build_ship",
                    "ship_acquired", "set_tax"):
            self.assertTrue(rx.is_player_action(typ), typ)

    def test_outcomes_are_not_actions(self):
        for typ in ("lose_mines", "lose_factories", "lose_fighters",
                    "foreign_owner_change", "planet_lost", "ship_lost",
                    "base_lost", "base_tech_down"):
            self.assertFalse(rx.is_player_action(typ), typ)


class LoadingTests(unittest.TestCase):
    def test_load_jsonl_skips_blank_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            path.write_text(
                json.dumps(record(1)) + "\n\n" + json.dumps(record(2)) + "\n",
                encoding="utf-8")
            records = rx.load_jsonl(path)
            self.assertEqual([r["meta"]["turn"] for r in records], [1, 2])

    def test_load_jsonl_reports_line_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.jsonl"
            path.write_text("{not json}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"bad\.jsonl:1"):
                rx.load_jsonl(path)

    def test_load_records_strips_report_and_tags_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_jsonl(Path(tmp) / "a.jsonl",
                               [record(1, report="long otchet text")])
            records = rx.load_records([path])
            self.assertEqual(len(records), 1)
            self.assertNotIn("report_raw", records[0])
            self.assertEqual(records[0]["_source_file"], str(path))

    def test_load_records_reads_directories_sorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_jsonl(root / "b.jsonl", [record(2)])
            write_jsonl(root / "a.jsonl", [record(1)])
            records = rx.load_records([root])
            self.assertEqual([r["meta"]["turn"] for r in records], [1, 2])


class GroupingTests(unittest.TestCase):
    def test_groups_by_source_and_race(self):
        records = [
            record(2, source="a", race=1),
            record(1, source="a", race=1),
            record(1, source="b", race=2),
        ]
        games = rx.group_games(records)
        self.assertEqual(len(games), 2)
        self.assertEqual(games[0].key, "a#race1")
        self.assertEqual(games[0].turns, [1, 2])  # sorted
        self.assertEqual(games[1].race, 2)


# ---------------------------------------------------------------------------
# phases and features
# ---------------------------------------------------------------------------

class PhaseTests(unittest.TestCase):
    def game(self, n: int = 9) -> rx.Game:
        records = [record(t) for t in range(1, n + 1)]
        return rx.group_games(records)[0]

    def test_turn_thirds(self):
        phases = rx.assign_turn_phases(self.game(9))
        self.assertEqual(phases[1], "early")
        self.assertEqual(phases[3], "early")
        self.assertEqual(phases[4], "mid")
        self.assertEqual(phases[6], "mid")
        self.assertEqual(phases[7], "late")
        self.assertEqual(phases[9], "late")

    def test_state_mode_uses_development(self):
        records = [
            record(1, planets=[], bases=[]),
            record(2, planets=[planet(1)], bases=[]),
            record(3, planets=[planet(1), planet(2)], bases=[base(1)]),
            record(4, planets=[planet(i) for i in range(1, 5)],
                   bases=[base(1), base(2)]),
        ]
        game = rx.group_games(records)[0]
        phases = rx.assign_turn_phases(game, mode="state")
        self.assertEqual(phases[1], "early")
        self.assertEqual(phases[4], "late")


class FeatureTests(unittest.TestCase):
    def test_turn_features(self):
        rec = record(
            5, [action("build_mines"), action("lose_mines", delta=-2),
                action("move_ship", target="ship"),
                action("foreign_owner_change")],
            planets=[planet(1, ctax=4), planet(2, ctax=8)],
            ships=[ship(1), ship(2)],
            contacts={"planets": {"2": 1}, "ships": {"3": 4, "4": 2},
                      "bases": {}},
            credits=999)
        game = rx.group_games([rec])[0]
        turn = rx.extract_turn_features(game)[0]
        self.assertEqual(turn.n_actions, 2)     # build_mines + move_ship
        self.assertEqual(turn.n_outcomes, 2)    # lose_mines + foreign change
        self.assertEqual(turn.build_actions, 1)
        self.assertEqual(turn.planets, 2)
        self.assertEqual(turn.ships, 2)
        self.assertEqual(turn.credits, 999)
        self.assertEqual(turn.contact_ships, 6)
        self.assertEqual(turn.mean_tax, 6.0)
        self.assertEqual(turn.action_counts["lose_mines"], 1)

    def test_game_features(self):
        game = rx.group_games(small_game())[0]
        feature = rx.extract_game_features(game)
        self.assertEqual(feature.turns, 4)
        self.assertEqual(feature.expansion, 2)
        self.assertEqual(feature.losses, 2)   # ship_lost + lose_mines
        self.assertEqual(feature.ships_built, 1)
        self.assertEqual(feature.ships_lost, 1)
        self.assertEqual(feature.fleet_growth, 3)  # 4 ships - 1 ship
        self.assertEqual(feature.tax_changes, 1)
        self.assertEqual(feature.planets_start, 1)
        self.assertEqual(feature.planets_end, 3)
        self.assertAlmostEqual(sum(feature.build_priority.values()), 1.0)
        self.assertEqual(set(feature.style_raw), set(rx.STYLE_DIMENSIONS))
        self.assertGreater(feature.expansion_pace, 0)
        self.assertIn(feature.tax_policy, ("growth", "balanced", "max"))

    def test_signals_are_shares(self):
        raw = {
            "g1": {"aggressive": 3.0, "economic": 1.0,
                   "defensive": 0.0, "capture": 0.0},
            "g2": {"aggressive": 0.0, "economic": 0.0,
                   "defensive": 0.0, "capture": 0.0},
        }
        signals = rx._normalize_signals(raw)
        self.assertAlmostEqual(sum(signals["g1"].values()), 1.0)
        self.assertAlmostEqual(signals["g1"]["aggressive"], 0.75)
        # no actions -> equal shares, never a division error
        self.assertAlmostEqual(signals["g2"]["aggressive"], 0.25)


# ---------------------------------------------------------------------------
# clustering
# ---------------------------------------------------------------------------

class ClusteringTests(unittest.TestCase):
    def test_classify_style_threshold(self):
        self.assertEqual(
            rx.classify_style({"aggressive": 0.9, "economic": 0.1,
                               "defensive": 0.0, "capture": 0.0}),
            "aggressive")
        self.assertEqual(
            rx.classify_style({"aggressive": 0.3, "economic": 0.3,
                               "defensive": 0.2, "capture": 0.2}),
            "balanced")
        # ties resolve to the first dimension in STYLE_DIMENSIONS
        self.assertEqual(
            rx.classify_style({"aggressive": 0.4, "economic": 0.4,
                               "defensive": 0.1, "capture": 0.1},
                              threshold=0.3),
            "aggressive")

    def test_kmeans_separates_two_groups(self):
        points = [[0.0, 0.0], [0.1, 0.05], [10.0, 10.0], [10.2, 9.8]]
        assignments, centroids = rx.kmeans(points, 2)
        self.assertEqual(assignments[0], assignments[1])
        self.assertEqual(assignments[2], assignments[3])
        self.assertNotEqual(assignments[0], assignments[2])
        self.assertEqual(len(centroids), 2)

    def test_kmeans_handles_duplicate_points(self):
        points = [[1.0, 1.0], [1.0, 1.0], [1.0, 1.0]]
        assignments, centroids = rx.kmeans(points, 4)
        self.assertEqual(assignments, [0, 0, 0])
        self.assertEqual(len(centroids), 1)  # no empty/duplicate centroids

    def test_cluster_games_thresholds(self):
        records = small_game("g1", race=1) + small_game("g2", race=2)
        features = [rx.extract_game_features(g)
                    for g in rx.group_games(records)]
        signals = rx._normalize_signals({f.key: f.style_raw for f in features})
        labels, info = rx.cluster_games(features, signals,
                                       method="thresholds")
        self.assertEqual(set(labels), {f.key for f in features})
        self.assertEqual(info["method"], "thresholds")
        self.assertEqual(sum(len(c["games"]) for c in info["clusters"]),
                         len(features))


# ---------------------------------------------------------------------------
# n-grams and associations
# ---------------------------------------------------------------------------

class PatternEventTests(unittest.TestCase):
    def test_ngram_events_respect_max_gap(self):
        seq = [(1, "a"), (1, "b"), (2, "c"), (5, "d")]
        bigrams = [gram for gram, _ in rx.ngram_events(seq, 2, max_gap=1)]
        self.assertEqual(bigrams, [("a", "b"), ("b", "c")])
        trigrams = [gram for gram, _ in rx.ngram_events(seq, 3, max_gap=1)]
        self.assertEqual(trigrams, [("a", "b", "c")])
        unigrams = [gram for gram, _ in rx.ngram_events(seq, 1)]
        self.assertEqual(len(unigrams), 4)

    def test_association_events_are_turn_level(self):
        seq = [(1, "a"), (1, "b"), (2, "a"), (3, "c")]
        pairs, starts = rx.association_events(seq, window=2)
        counts = {}
        for pair, _turn in pairs:
            counts[pair] = counts.get(pair, 0) + 1
        # a@1 -> b (same turn) and c (turn 3); a@2 -> c
        self.assertEqual(counts[("a", "b")], 1)
        self.assertEqual(counts[("a", "c")], 2)
        self.assertEqual(counts[("b", "c")], 1)
        # one start per (turn, action)
        self.assertEqual(starts.count(("a", 1)), 1)
        self.assertEqual(starts.count(("a", 2)), 1)
        self.assertEqual(starts.count(("b", 1)), 1)

    def test_association_dedupes_b_within_window(self):
        seq = [(1, "a"), (2, "b"), (3, "b")]
        pairs, _ = rx.association_events(seq, window=3)
        self.assertEqual([p for p, _ in pairs], [("a", "b")])


class PatternMiningTests(unittest.TestCase):
    def test_mine_patterns_groups(self):
        records = small_game("g1", race=1) + small_game("g2", race=2)
        games = rx.group_games(records)
        clusters = {games[0].key: "aggressive", games[1].key: "economic"}
        patterns = rx.mine_patterns(
            games, clusters, min_occurrences=1, min_confidence=0.0,
            min_lift=0.0)
        self.assertIn("1:Federation", patterns["by_race"])
        self.assertIn("2:Lizards", patterns["by_race"])
        self.assertIn("aggressive", patterns["by_cluster"])
        self.assertIn("economic", patterns["by_cluster"])
        self.assertTrue(set(patterns["by_phase"]) <= set(rx.PHASES))
        self.assertTrue(patterns["overall"])
        sample = patterns["overall"][0]
        for key in ("kind", "items", "phase", "occurrences", "games"):
            self.assertIn(key, sample)

    def test_loss_records_never_appear_in_patterns(self):
        records = [
            record(1, [action("build_mines"), action("lose_mines")]),
            record(2, [action("move_ship", target="ship"),
                       action("foreign_owner_change")]),
        ]
        games = rx.group_games(records)
        patterns = rx.mine_patterns(
            games, {games[0].key: "balanced"},
            min_occurrences=1, min_confidence=0.0, min_lift=0.0)
        items = [item for p in patterns["overall"] for item in p["items"]]
        self.assertNotIn("lose_mines", items)
        self.assertNotIn("foreign_owner_change", items)
        self.assertIn("build_mines", items)


# ---------------------------------------------------------------------------
# end-to-end: report, cards, outputs, CLI
# ---------------------------------------------------------------------------

class EndToEndTests(unittest.TestCase):
    def config(self) -> rx.ExtractConfig:
        return rx.ExtractConfig(min_occurrences=1, min_confidence=0.0,
                                min_lift=0.0, k=2, top=5, card_top=3)

    def test_extract_rules_report_shape(self):
        records = small_game("g1", race=1) + small_game("g2", race=6)
        report, cards = rx.extract_rules(records, config=self.config())
        self.assertEqual(report["schema"], "rule-extraction-report/v0")
        self.assertEqual(report["dataset"]["games"], 2)
        self.assertEqual(report["dataset"]["turns"], 8)
        self.assertGreater(report["dataset"]["player_actions"], 0)
        self.assertIn("overall", report["patterns"])
        self.assertIn("ngrams", report["patterns"]["overall"])
        self.assertIn("associations", report["patterns"]["overall"])
        self.assertTrue(cards)

    def test_cards_follow_strategy_profile_shape(self):
        records = small_game("g1", race=1)
        _report, cards = rx.extract_rules(records, config=self.config())
        card = cards[0]
        for key in ("id", "version", "archetype", "scope", "support",
                    "signals", "objectives", "priorities", "phases"):
            self.assertIn(key, card)
        self.assertEqual(card["version"], 0)
        self.assertTrue(card["draft"])
        self.assertEqual(set(card["phases"]), set(rx.PHASES))
        self.assertTrue(all(0 <= w <= 10
                            for w in card["objectives"].values()))
        rules = [rule for phase in card["phases"].values()
                 for rule in phase["rules"]]
        self.assertTrue(rules)
        for rule in rules:
            self.assertIn("phase", rule)
            self.assertIn("then", rule)

    def test_write_outputs(self):
        records = small_game("g1", race=1)
        report, cards = rx.extract_rules(records, config=self.config())
        with tempfile.TemporaryDirectory() as tmp:
            paths = rx.write_outputs(report, cards, tmp)
            for name in ("report", "cards", "markdown"):
                self.assertTrue(paths[name].is_file(), name)
            self.assertEqual(json.loads(paths["report"].read_text(
                encoding="utf-8"))["schema"],
                "rule-extraction-report/v0")
            self.assertIsInstance(json.loads(paths["cards"].read_text(
                encoding="utf-8")), list)
            self.assertIn("# Rule extraction digest",
                          paths["markdown"].read_text(encoding="utf-8"))

    def test_cli_stdout_is_combined_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_jsonl(Path(tmp) / "a.jsonl", small_game())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = rx.main([str(path), "--min-occurrences", "1",
                                "--min-confidence", "0", "--min-lift", "0",
                                "--k", "1"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertIn("report", payload)
            self.assertIn("cards", payload)

    def test_cli_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_jsonl(Path(tmp) / "a.jsonl", small_game())
            out_dir = Path(tmp) / "out"
            with contextlib.redirect_stderr(io.StringIO()):
                code = rx.main([str(path), "--out-dir", str(out_dir),
                                "--min-occurrences", "1",
                                "--min-confidence", "0",
                                "--min-lift", "0", "--k", "1",
                                "--cards-scope", "cluster"])
            self.assertEqual(code, 0)
            self.assertTrue((out_dir / "report.json").is_file())
            self.assertTrue((out_dir / "cards.json").is_file())
            self.assertTrue((out_dir / "report.md").is_file())
            cards = json.loads((out_dir / "cards.json").read_text(
                encoding="utf-8"))
            self.assertTrue(cards)
            self.assertTrue(all(c["scope"]["type"] == "cluster"
                                for c in cards))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
