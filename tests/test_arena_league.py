"""Tests for the arena league runner (``bots.arena.run_league``).

Hermetic: a fake match runner writes ``match.json`` archives, no universe is
mastered and no VPA/Romulus process is started.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from bots.arena import run_league as league
from bots.arena import run_match as arena


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


def _match_json(
    *,
    mp: int,
    opponent: int,
    mp_races: tuple[int, ...],
    opponent_races: tuple[int, ...],
    errors: list[str] | None = None,
    turns: int = 2,
    race_scores: list[dict] | None = None,
) -> dict:
    scores: dict = {"mp": mp, "opponent": opponent, "delta": mp - opponent}
    if race_scores is not None:
        # Per-race Tim's-score components, as in a real match.json
        # (scores.races[] with planets/combat_ships/freighters/bases).
        scores["races"] = race_scores
    return {
        "scores": scores,
        "races": {"mp": list(mp_races), "opponent": list(opponent_races)},
        "turns_completed": turns,
        "turns_requested": turns,
        "duration_seconds": 1.5,
        "vpa_replay_errors": list(errors or []),
    }


def _race_entry(
    race: int,
    *,
    owner: str,
    planets: int,
    bases: int,
    capital_ships: int,
    freighters: int,
    capital_key: str = "combat_ships",
) -> dict:
    return {
        "race": race,
        "owner": owner,
        "planets": planets,
        "bases": bases,
        capital_key: capital_ships,
        "freighters": freighters,
    }


def _config(tmp: Path, **overrides) -> league.LeagueConfig:
    match = arena.MatchConfig(
        turns=2,
        bot_races=(1, 2, 3, 4, 5, 6),
        out_dir=tmp / "out",
        work_dir=tmp / "work",
        romulus_cmd="fake-romulus",
    )
    values = {
        "seeds": (1,),
        "summary_dir": tmp / "summary",
        "match": match,
    }
    values.update(overrides)
    return league.LeagueConfig(**values)


# ---------------------------------------------------------------------------
# Seeds and mirror pairs
# ---------------------------------------------------------------------------

class SeedTests(unittest.TestCase):
    def test_parse_list_and_range(self):
        self.assertEqual(league.parse_seeds("42,43,44"), (42, 43, 44))
        self.assertEqual(league.parse_seeds("42-44"), (42, 43, 44))
        self.assertEqual(league.parse_seeds(" 44 42 42 "), (42, 44))
        self.assertEqual(league.parse_seeds(7), (7,))

    def test_parse_rejects_bad_values(self):
        for value in ("", "x", "-1", "5-3", "1,,x"):
            with self.assertRaises(arena.MatchError):
                league.parse_seeds(value)

    def test_mirror_pair_is_complement(self):
        first, second = league.mirror_race_sets("1-6")
        self.assertEqual(first, (1, 2, 3, 4, 5, 6))
        self.assertEqual(second, (7, 8, 9, 10, 11))
        self.assertEqual(set(first) | set(second), set(range(1, 12)))
        self.assertFalse(set(first) & set(second))


# ---------------------------------------------------------------------------
# Aggregation / markdown
# ---------------------------------------------------------------------------

class AggregateTests(unittest.TestCase):
    def _records(self) -> list[dict]:
        first = league._record_from_match(
            _match_json(mp=100, opponent=90, mp_races=(1, 2, 3, 4, 5, 6),
                        opponent_races=(7, 8, 9, 10, 11)),
            match_id_value="m1", seed=42, mp_races=(1, 2, 3, 4, 5, 6),
            opponent_races=(7, 8, 9, 10, 11), skipped=False, exit_code=0,
        )
        second = league._record_from_match(
            _match_json(mp=80, opponent=70, mp_races=(7, 8, 9, 10, 11),
                        opponent_races=(1, 2, 3, 4, 5, 6),
                        errors=["VPA database is incomplete"]),
            match_id_value="m2", seed=42, mp_races=(7, 8, 9, 10, 11),
            opponent_races=(1, 2, 3, 4, 5, 6), skipped=False, exit_code=1,
        )
        return [first, second]

    def test_totals_and_per_race_average(self):
        summary = league.aggregate(self._records())
        totals = summary["totals"]
        self.assertEqual(totals["matches"], 2)
        self.assertEqual(totals["mp"], 180)
        self.assertEqual(totals["opponent"], 160)
        self.assertEqual(totals["delta"], 20)
        self.assertEqual(totals["mp_per_race"], 16.36)       # 180 / 11 seats
        self.assertEqual(totals["opponent_per_race"], 14.55)  # 160 / 11 seats
        self.assertEqual(totals["wins"], 2)
        self.assertEqual(totals["replay_failed"], ["m2"])

    def test_pair_aggregates_both_mirrors(self):
        summary = league.aggregate(self._records())
        self.assertEqual(len(summary["pairs"]), 1)
        pair = summary["pairs"][0]
        self.assertEqual(pair["seed"], 42)
        self.assertEqual((pair["mp"], pair["opponent"], pair["delta"]),
                         (180, 160, 20))
        self.assertEqual(pair["verdict"], "mp")
        self.assertFalse(pair["replay_ok"])

    def test_markdown_has_tables_and_failure(self):
        text = league.render_markdown(league.aggregate(self._records()))
        self.assertIn("# Arena league summary", text)
        self.assertIn("| Seed | Match |", text)
        self.assertIn("## Team totals", text)
        self.assertIn("## Mirror pairs", text)
        self.assertIn("FAILED", text)
        self.assertIn("`m2`", text)


# ---------------------------------------------------------------------------
# Score components (planets / bases / ships)
# ---------------------------------------------------------------------------

class ComponentTests(unittest.TestCase):
    def _pair_records(self) -> list[dict]:
        # Match 1: mp races 1-2, opponent races 3-4.
        # race 1 uses the ``capital_ships`` alias for ``combat_ships``.
        first = league._record_from_match(
            _match_json(
                mp=313, opponent=244, mp_races=(1, 2), opponent_races=(3, 4),
                race_scores=[
                    _race_entry(1, owner="mp", planets=10, bases=1,
                                capital_ships=3, freighters=2,
                                capital_key="capital_ships"),
                    _race_entry(2, owner="mp", planets=5, bases=0,
                                capital_ships=1, freighters=1),
                    _race_entry(3, owner="opponent", planets=7, bases=1,
                                capital_ships=2, freighters=0),
                    _race_entry(4, owner="opponent", planets=3, bases=0,
                                capital_ships=0, freighters=4),
                ],
            ),
            match_id_value="c1", seed=7, mp_races=(1, 2),
            opponent_races=(3, 4), skipped=False, exit_code=0,
        )
        # Match 2 (mirror): mp races 3-4, opponent races 1-2, other numbers.
        second = league._record_from_match(
            _match_json(
                mp=273, opponent=253, mp_races=(3, 4), opponent_races=(1, 2),
                race_scores=[
                    _race_entry(3, owner="mp", planets=8, bases=1,
                                capital_ships=5, freighters=1),
                    _race_entry(4, owner="mp", planets=2, bases=0,
                                capital_ships=0, freighters=2),
                    _race_entry(1, owner="opponent", planets=6, bases=0,
                                capital_ships=2, freighters=3),
                    _race_entry(2, owner="opponent", planets=4, bases=1,
                                capital_ships=1, freighters=0),
                ],
            ),
            match_id_value="c2", seed=7, mp_races=(3, 4),
            opponent_races=(1, 2), skipped=False, exit_code=0,
        )
        return [first, second]

    def test_record_components_and_tim_formula(self):
        first, second = self._pair_records()
        self.assertEqual(
            (first["mp_planets"], first["mp_bases"], first["mp_capital_ships"],
             first["mp_freighters"], first["mp_ships"]),
            (15, 1, 4, 3, 7),
        )
        self.assertEqual(
            (first["opponent_planets"], first["opponent_bases"],
             first["opponent_capital_ships"], first["opponent_freighters"],
             first["opponent_ships"]),
            (10, 1, 2, 4, 6),
        )
        self.assertEqual(
            (second["mp_planets"], second["mp_bases"],
             second["mp_capital_ships"], second["mp_freighters"],
             second["mp_ships"]),
            (10, 1, 5, 3, 8),
        )
        self.assertEqual(
            (second["opponent_planets"], second["opponent_bases"],
             second["opponent_capital_ships"],
             second["opponent_freighters"], second["opponent_ships"]),
            (10, 1, 3, 3, 6),
        )
        # planets*10 + capital*10 + freighters + bases*120 == Tim's score,
        # and ships == capital + freighters, for both seats of both matches.
        for record in (first, second):
            for side in ("mp", "opponent"):
                self.assertEqual(
                    record[f"{side}_ships"],
                    record[f"{side}_capital_ships"]
                    + record[f"{side}_freighters"],
                )
                self.assertEqual(
                    record[side],
                    record[f"{side}_planets"] * 10
                    + record[f"{side}_capital_ships"] * 10
                    + record[f"{side}_freighters"]
                    + record[f"{side}_bases"] * 120,
                )

    def test_pair_and_totals_sum_components(self):
        summary = league.aggregate(self._pair_records())
        pair = summary["pairs"][0]
        self.assertEqual((pair["mp"], pair["opponent"]), (586, 497))
        self.assertEqual(
            (pair["mp_planets"], pair["opponent_planets"]), (25, 20))
        self.assertEqual((pair["mp_bases"], pair["opponent_bases"]), (2, 2))
        self.assertEqual(
            (pair["mp_capital_ships"], pair["opponent_capital_ships"]), (9, 5))
        self.assertEqual(
            (pair["mp_freighters"], pair["opponent_freighters"]), (6, 7))
        self.assertEqual((pair["mp_ships"], pair["opponent_ships"]), (15, 12))
        # Each side fielded 4 seats across the mirror pair (2 + 2).
        self.assertEqual(pair["mp_planets_per_race"], 6.25)       # 25 / 4
        self.assertEqual(pair["opponent_planets_per_race"], 5.0)   # 20 / 4
        self.assertEqual(pair["mp_bases_per_race"], 0.5)           # 2 / 4
        self.assertEqual(pair["mp_ships_per_race"], 3.75)          # 15 / 4
        self.assertEqual(pair["opponent_ships_per_race"], 3.0)     # 12 / 4
        totals = summary["totals"]
        for field in (
            "mp_planets", "opponent_planets", "mp_bases", "opponent_bases",
            "mp_capital_ships", "opponent_capital_ships", "mp_freighters",
            "opponent_freighters", "mp_ships", "opponent_ships",
            "mp_planets_per_race", "opponent_planets_per_race",
            "mp_bases_per_race", "opponent_bases_per_race",
            "mp_capital_ships_per_race", "opponent_capital_ships_per_race",
            "mp_freighters_per_race", "opponent_freighters_per_race",
            "mp_ships_per_race", "opponent_ships_per_race",
        ):
            self.assertEqual(totals[field], pair[field], field)

    def test_markdown_shows_components(self):
        text = league.render_markdown(league.aggregate(self._pair_records()))
        for header in (
            "mp planets", "opp planets", "mp bases", "opp bases",
            "mp ships", "opp ships",
        ):
            self.assertIn(header, text)
        self.assertIn("Ships = capital ships + freighters", text)
        self.assertIn(
            "| 7 | `c1` | 1-2 | 3-4 | 313 | 244 | 69 | 15 | 10 | 1 | 1 | "
            "7 | 6 |",
            text,
        )
        self.assertIn(
            "| 7 | 586 | 497 | +89 | 25 | 20 | 2 | 2 | 15 | 12 |", text
        )
        self.assertIn("capital 9 + freighters 6", text)

    def test_missing_components_in_old_match_json_do_not_crash(self):
        # An old match.json has scores but no scores.races at all.
        for match in (
            _match_json(mp=100, opponent=90, mp_races=(1, 2),
                        opponent_races=(3, 4)),
            None,
            {},
        ):
            record = league._record_from_match(
                match, match_id_value="old", seed=7, mp_races=(1, 2),
                opponent_races=(3, 4), skipped=False, exit_code=0,
            )
            for side in ("mp", "opponent"):
                for component in (
                    "planets", "bases", "capital_ships", "freighters", "ships",
                ):
                    self.assertIsNone(record[f"{side}_{component}"])
        summary = league.aggregate([
            league._record_from_match(
                _match_json(mp=100, opponent=90, mp_races=(1, 2),
                            opponent_races=(3, 4)),
                match_id_value="old", seed=7, mp_races=(1, 2),
                opponent_races=(3, 4), skipped=False, exit_code=0,
            )
        ])
        totals = summary["totals"]
        self.assertEqual(totals["mp"], 100)  # the score itself still counts
        for field in (
            "mp_planets", "opponent_planets", "mp_bases", "opponent_bases",
            "mp_ships", "opponent_ships", "mp_planets_per_race",
            "opponent_bases_per_race", "mp_ships_per_race",
        ):
            self.assertIsNone(totals[field], field)
            self.assertIsNone(summary["pairs"][0][field], field)
        text = league.render_markdown(summary)
        self.assertIn("| 7 | `old` | 1-2 | 3-4 | 100 | 90 | 10 | - | - |", text)

    def test_record_without_component_keys_does_not_crash(self):
        # A record persisted before the component fields existed.
        record = league._record_from_match(
            _match_json(mp=100, opponent=90, mp_races=(1, 2),
                        opponent_races=(3, 4)),
            match_id_value="legacy", seed=7, mp_races=(1, 2),
            opponent_races=(3, 4), skipped=False, exit_code=0,
        )
        for key in [k for k in record if "_planets" in k or "_bases" in k
                    or "_ships" in k or "_freighters" in k]:
            del record[key]
        summary = league.aggregate([record])
        self.assertIsNone(summary["totals"]["mp_planets"])
        self.assertIn("mp planets", league.render_markdown(summary))

    def test_partial_component_entry_is_unknown_not_zero(self):
        record = league._record_from_match(
            _match_json(
                mp=252, opponent=0, mp_races=(1,), opponent_races=(2,),
                race_scores=[
                    {  # no "planets" key for the mp race
                        "race": 1, "owner": "mp", "bases": 1,
                        "combat_ships": 3, "freighters": 2,
                    },
                    _race_entry(2, owner="opponent", planets=0, bases=0,
                                capital_ships=0, freighters=0),
                ],
            ),
            match_id_value="partial", seed=7, mp_races=(1,),
            opponent_races=(2,), skipped=False, exit_code=0,
        )
        self.assertIsNone(record["mp_planets"])
        self.assertEqual(record["mp_bases"], 1)
        self.assertEqual(record["mp_ships"], 5)
        self.assertEqual(record["opponent_planets"], 0)


# ---------------------------------------------------------------------------
# League runner: skip / continue
# ---------------------------------------------------------------------------

class RunLeagueTests(TempDirTest):
    def test_skips_existing_archives(self):
        config = _config(self.tmp)
        base = arena.validate_config(config.match)
        races = league.mirror_race_sets(base.bot_races)
        for index, race_set in enumerate(races):
            match = replace(base, seed=1, bot_races=race_set)
            archive = match.out_dir / arena.match_id(match)
            archive.mkdir(parents=True)
            (archive / "match.json").write_text(
                json.dumps(
                    _match_json(
                        mp=100 + index,
                        opponent=90,
                        mp_races=match.bot_races,
                        opponent_races=tuple(
                            race for race in range(1, 12)
                            if race not in match.bot_races
                        ),
                    )
                ),
                encoding="utf-8",
            )

        calls: list[arena.MatchConfig] = []

        def runner(match_config):
            calls.append(match_config)
            return 0

        summary = league.run_league(config, runner=runner, log=lambda _: None)
        self.assertEqual(calls, [])
        self.assertEqual(len(summary["matches"]), 2)
        self.assertTrue(all(item["skipped"] for item in summary["matches"]))
        self.assertEqual(summary["totals"]["mp"], 201)
        self.assertTrue((self.tmp / "summary" / league.SUMMARY_MD).exists())
        self.assertTrue((self.tmp / "summary" / league.SUMMARY_JSON).exists())

    def test_force_replays_existing_archive(self):
        config = _config(self.tmp, match=replace(
            _config(self.tmp).match, force=True
        ))
        base = arena.validate_config(config.match)
        match = replace(base, seed=1, bot_races=(1, 2, 3, 4, 5, 6))
        archive = match.out_dir / arena.match_id(match)
        archive.mkdir(parents=True)
        (archive / "match.json").write_text("{}", encoding="utf-8")
        calls: list[arena.MatchConfig] = []

        def runner(match_config):
            calls.append(match_config)
            target = match_config.out_dir / arena.match_id(match_config)
            target.mkdir(parents=True, exist_ok=True)
            (target / "match.json").write_text(
                json.dumps(
                    _match_json(
                        mp=10, opponent=5, mp_races=match_config.bot_races,
                        opponent_races=tuple(
                            race for race in range(1, 12)
                            if race not in match_config.bot_races
                        ),
                    )
                ),
                encoding="utf-8",
            )
            return 0

        league.run_league(config, runner=runner, log=lambda _: None)
        self.assertEqual(len(calls), 2)

    def test_continues_after_replay_error(self):
        config = _config(self.tmp)
        outcomes = iter(
            [
                (1, ["VPA database is incomplete for turns 1..2"]),
                (0, []),
            ]
        )
        calls: list[str] = []

        def runner(match_config):
            calls.append(arena.match_id(match_config))
            code, errors = next(outcomes)
            archive = match_config.out_dir / arena.match_id(match_config)
            archive.mkdir(parents=True, exist_ok=True)
            (archive / "match.json").write_text(
                json.dumps(
                    _match_json(
                        mp=10, opponent=5, mp_races=match_config.bot_races,
                        opponent_races=tuple(
                            race for race in range(1, 12)
                            if race not in match_config.bot_races
                        ),
                        errors=errors,
                    )
                ),
                encoding="utf-8",
            )
            return code

        summary = league.run_league(config, runner=runner, log=lambda _: None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(summary["matches"]), 2)
        self.assertEqual(summary["totals"]["replay_failed"], [calls[0]])
        self.assertFalse(summary["matches"][0]["replay_ok"])
        self.assertTrue(summary["matches"][1]["replay_ok"])
        self.assertFalse(summary["pairs"][0]["replay_ok"])

    def test_runner_exception_is_recorded_and_league_continues(self):
        config = _config(self.tmp)
        calls: list[str] = []

        def runner(match_config):
            calls.append(arena.match_id(match_config))
            if len(calls) == 1:
                raise arena.MatchError("boom")
            archive = match_config.out_dir / arena.match_id(match_config)
            archive.mkdir(parents=True, exist_ok=True)
            (archive / "match.json").write_text(
                json.dumps(
                    _match_json(
                        mp=10, opponent=5, mp_races=match_config.bot_races,
                        opponent_races=tuple(
                            race for race in range(1, 12)
                            if race not in match_config.bot_races
                        ),
                    )
                ),
                encoding="utf-8",
            )
            return 0

        summary = league.run_league(config, runner=runner, log=lambda _: None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(summary["matches"][0]["exit_code"], 2)
        self.assertEqual(summary["matches"][0]["error"], "boom")
        self.assertIsNone(summary["matches"][0]["replay_ok"])


# ---------------------------------------------------------------------------
# CLI / validation
# ---------------------------------------------------------------------------

class CliTests(TempDirTest):
    def test_parser_defaults(self):
        args = league.build_parser().parse_args([])
        self.assertEqual(args.seeds, "42,43,44")
        self.assertEqual(args.turns, 100)
        self.assertIn("run_romulus_native.sh", args.romulus_cmd)
        self.assertIn("-p all", args.romulus_cmd)

    def test_config_from_args(self):
        config = league.config_from_args(
            league.build_parser().parse_args(
                ["--seeds", "7-8", "--turns", "3", "--bot-races", "2-4",
                 "--summary-dir", str(self.tmp)]
            )
        )
        self.assertEqual(config.seeds, (7, 8))
        self.assertEqual(config.match.turns, 3)
        self.assertEqual(config.match.bot_races, (2, 3, 4))
        self.assertEqual(config.summary_dir, self.tmp)

    def test_main_rejects_bad_seeds(self):
        self.assertEqual(league.main(["--seeds", "x"]), 2)

    def test_rejects_out_inside_games(self):
        config = _config(self.tmp, match=replace(
            _config(self.tmp).match, out_dir=arena.ROOT / "games" / "league"
        ))
        with self.assertRaises(arena.MatchError):
            league.run_league(config, runner=lambda _: 0, log=lambda _: None)

    def test_rejects_summary_dir_inside_clients(self):
        config = _config(
            self.tmp, summary_dir=arena.ROOT / "clients" / "league"
        )
        with self.assertRaises(arena.MatchError):
            league.run_league(config, runner=lambda _: 0, log=lambda _: None)


if __name__ == "__main__":
    unittest.main()
