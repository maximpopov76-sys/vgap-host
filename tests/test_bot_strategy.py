"""Tests for race strategies: profiles, phases, counters and planner knobs.

The integration test masters a fresh universe in a temporary directory (see
``bot_sandbox``) and has three bots -- Federation, Lizard and Crystal -- play
ten turns against PHost with their race profiles enabled.  No turn may be
rejected.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_sandbox import FIZZ, prepare_sandbox  # noqa: E402

from vgap_bot import (
    PlayerBot,
    World,
    parse_rst,
    trn_from_rst,
    write_trn,
)
from vgap_bot.economy import EconomySettings
from vgap_bot.military import (
    MilitarySettings,
    assess_balance,
    assess_threats,
    classify_fleet,
    counter_composition,
    plan_campaigns,
    plan_military,
)
from vgap_bot.model import Base, GeneralData, Planet, RstFile, Ship, Target
from vgap_bot.strategy import (
    ARCHETYPES,
    DOCTRINES,
    FLEET_ROLES,
    OBJECTIVES,
    PHASE_STATE_METRIC,
    PROFILES_DIR,
    PhaseBook,
    StrategyEngine,
    StrategyError,
    load_profile,
    load_profiles,
    parse_expression,
    profile_from_data,
    world_metrics,
)
from vgap_bot.world import GameMap, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"

#: The archetype each race profile is expected to follow.
EXPECTED_ARCHETYPES = {
    1: "economic",    # Federation
    2: "aggressive",  # Lizard
    3: "stealth",     # Birds
    4: "aggressive",  # Fascists
    5: "capture",     # Privateers
    6: "economic",    # Cyborg
    7: "defensive",   # Crystals
    8: "balanced",    # Evil Empire
    9: "defensive",   # Robots
    10: "defensive",  # Rebels
    11: "economic",   # Colonies
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def make_profile(
    *,
    phases=None,
    counters=None,
    **overrides,
) -> dict:
    """A small valid profile, with fields overridable for negative tests."""
    data = {
        "id": "test-profile-v1",
        "version": 1,
        "race": 1,
        "archetype": "balanced",
        "phases": phases
        if phases is not None
        else {"only": {"objectives": {"expand": 5}}},
        "counters": counters or [],
    }
    data.update(overrides)
    return data


def state_for(
    objectives=None,
    *,
    economy=None,
    fleet=None,
    metrics=None,
):
    phase = {"objectives": objectives or {}}
    if economy is not None:
        phase["economy"] = economy
    if fleet is not None:
        phase["fleet"] = fleet
    profile = profile_from_data(make_profile(phases={"only": phase}))
    return StrategyEngine(profile).effective(metrics or {"turn": 1})


def write_profile(directory: Path, name: str, data: dict) -> Path:
    path = directory / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def make_planet(pid: int = 1, owner: int = 1, **kwargs) -> WorldPlanet:
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    kwargs.setdefault("temp", 50)
    return WorldPlanet(planet=Planet(**kwargs))


def make_ship(ship_id: int = 1, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 100)
    kwargs.setdefault("yShip", 100)
    return Ship(**kwargs)


def make_target(
    target_id: int = 100,
    owner: int = 2,
    hull: int = 1,
    x: int = 120,
    y: int = 100,
) -> Target:
    return Target(id=target_id, owner=owner, hull=hull, x=x, y=y)


def make_world(planets=(), ships=(), targets=()) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=1,
        turn=1,
        rst=RstFile(targets=list(targets)),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        map=GameMap(),
    )


def make_rst(
    *,
    player: int = 1,
    turn: int = 1,
    ships=(),
    targets=(),
) -> RstFile:
    """A small self-contained RST: one owned planet and its starbase."""
    return RstFile(
        general=GeneralData(player=player, turn=turn),
        ships=list(ships),
        targets=list(targets),
        planets=[
            Planet(
                pNum=player,
                Id=1,
                colonists=1000,
                factories=10,
                mines=10,
                defposts=10,
                Chappy=100,
                Nhappy=100,
                temp=50,
                credits=1000,
                supplies=100,
            )
        ],
        bases=[
            Base(
                baseID=1,
                pNum=player,
                Etech=3,
                Htech=3,
                Wtech=3,
                Ttech=3,
            )
        ],
    )


def last_phase_turn(profile) -> int:
    """First turn past every ranged phase of *profile*."""
    return max(
        phase.turns[1]
        for phase in profile.phase_list
        if phase.turns is not None
    ) + 1


# ---------------------------------------------------------------------------
# The shipped profiles
# ---------------------------------------------------------------------------
class ProfileFileTests(unittest.TestCase):
    def test_all_eleven_profiles_load(self):
        profiles = load_profiles()
        self.assertEqual(len(profiles), 11)
        self.assertEqual(set(profiles), set(range(1, 12)))
        for race, profile in profiles.items():
            self.assertEqual(profile.race, race)
            self.assertEqual(profile.version, 1)
            self.assertIn(profile.archetype, ARCHETYPES)
            self.assertTrue(profile.phases)
            self.assertIn("early", profile.phases)
            self.assertIn("late", profile.phases)
            for phase in profile.phase_list:
                self.assertTrue(
                    set(phase.objectives) <= set(OBJECTIVES),
                    f"{profile.id}/{phase.name}: bad objectives",
                )
                if phase.fleet.doctrine is not None:
                    self.assertIn(phase.fleet.doctrine, DOCTRINES)
                self.assertTrue(
                    set(phase.fleet.roles) <= set(FLEET_ROLES),
                    f"{profile.id}/{phase.name}: bad roles",
                )

    def test_expected_archetypes(self):
        profiles = load_profiles()
        for race, archetype in EXPECTED_ARCHETYPES.items():
            self.assertEqual(
                profiles[race].archetype,
                archetype,
                f"race {race} should be {archetype}",
            )

    def test_each_race_has_its_own_profile(self):
        for race in range(1, 12):
            profile = load_profile(race)
            self.assertIsNotNone(profile)
            self.assertEqual(profile.race, race)
        self.assertIsNone(load_profile(0))
        self.assertIsNone(load_profile(12))

    def test_profiles_are_json(self):
        paths = sorted(path for path in PROFILES_DIR.iterdir() if path.is_file())
        self.assertEqual(len(paths), 11)
        self.assertTrue(all(path.suffix == ".json" for path in paths))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
class ValidationTests(unittest.TestCase):
    def check_invalid(self, data: dict) -> None:
        with self.assertRaises(StrategyError):
            profile_from_data(data)

    def test_bad_race(self):
        self.check_invalid(make_profile(race=0))
        self.check_invalid(make_profile(race=12))

    def test_bad_version(self):
        self.check_invalid(make_profile(version=0))
        self.check_invalid(make_profile(version="1"))

    def test_bad_archetype(self):
        self.check_invalid(make_profile(archetype="warlord"))

    def test_empty_id(self):
        self.check_invalid(make_profile(id=" "))
        self.check_invalid(make_profile(id="has space"))

    def test_unknown_objective(self):
        self.check_invalid(
            make_profile(phases={"only": {"objectives": {"conquer": 3}}})
        )

    def test_objective_out_of_range(self):
        self.check_invalid(
            make_profile(phases={"only": {"objectives": {"fleet": 11}}})
        )

    def test_bad_economy_values(self):
        self.check_invalid(
            make_profile(
                phases={"only": {"economy": {"tax_policy": "extreme"}}}
            )
        )
        self.check_invalid(
            make_profile(
                phases={"only": {"economy": {"build_priority": ["death_star"]}}}
            )
        )
        self.check_invalid(
            make_profile(
                phases={"only": {"economy": {"colonize": "random"}}}
            )
        )

    def test_bad_fleet_values(self):
        self.check_invalid(
            make_profile(phases={"only": {"fleet": {"roles": {"battlestar": 2}}}})
        )
        self.check_invalid(
            make_profile(phases={"only": {"fleet": {"doctrine": "berserk"}}})
        )
        self.check_invalid(
            make_profile(phases={"only": {"fleet": {"roles": {"escort": -1}}}})
        )

    def test_bad_expression(self):
        self.check_invalid(
            make_profile(phases={"only": {"next_when": "warpdrive >= 2"}})
        )
        self.check_invalid(
            make_profile(phases={"only": {"next_when": "turn >="}})
        )

    def test_unknown_key(self):
        self.check_invalid(make_profile(surprise=1))
        self.check_invalid(make_profile(phases={"only": {"magic": 1}}))

    def test_gap_between_phases(self):
        self.check_invalid(
            make_profile(
                phases={
                    "early": {"turns": [1, 10]},
                    "mid": {"turns": [12, 20]},
                }
            )
        )

    def test_overlap_between_phases(self):
        self.check_invalid(
            make_profile(
                phases={
                    "early": {"turns": [1, 10]},
                    "mid": {"turns": [10, 20]},
                }
            )
        )

    def test_phase_after_open_ended_phase(self):
        self.check_invalid(
            make_profile(
                phases={
                    "late": {},
                    "extra": {"turns": [30, 40]},
                }
            )
        )

    def test_bad_counter(self):
        self.check_invalid(
            make_profile(counters=[{"when": "turn >= 1"}])
        )
        self.check_invalid(
            make_profile(
                counters=[{"when": "turn >= 1", "then": {"magic": 1}}]
            )
        )
        self.check_invalid(
            make_profile(
                counters=[{"when": "turn >= 1", "then": {"tech_bias": "magic"}}]
            )
        )

    def test_missing_required_key(self):
        data = make_profile()
        del data["race"]
        self.check_invalid(data)

    def test_duplicate_race_profiles_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            write_profile(directory, "a.json", make_profile(id="a-v1"))
            write_profile(
                directory,
                "b.json",
                make_profile(id="b-v1", race=1),
            )
            with self.assertRaises(StrategyError):
                load_profiles(directory)

    def test_duplicate_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            write_profile(directory, "a.json", make_profile(id="same-v1", race=1))
            write_profile(
                directory,
                "b.json",
                make_profile(id="same-v1", race=2),
            )
            with self.assertRaises(StrategyError):
                load_profiles(directory)

    def test_invalid_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "broken.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(StrategyError):
                load_profiles(directory)


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------
class ExpressionTests(unittest.TestCase):
    def test_comparisons(self):
        expression = parse_expression("turn >= 20")
        self.assertTrue(expression.evaluate({"turn": 20}))
        self.assertFalse(expression.evaluate({"turn": 19}))
        self.assertTrue(parse_expression("turn == 5").evaluate({"turn": 5}))
        self.assertTrue(parse_expression("turn != 5").evaluate({"turn": 4}))

    def test_float_literal(self):
        expression = parse_expression("enemy_fleet_ratio > 1.5")
        self.assertTrue(expression.evaluate({"enemy_fleet_ratio": 1.6}))
        self.assertFalse(expression.evaluate({"enemy_fleet_ratio": 1.5}))

    def test_or(self):
        expression = parse_expression("bases >= 2 or turn >= 20")
        self.assertTrue(expression.evaluate({"bases": 2, "turn": 1}))
        self.assertTrue(expression.evaluate({"bases": 0, "turn": 20}))
        self.assertFalse(expression.evaluate({"bases": 0, "turn": 1}))

    def test_and_binds_tighter_than_or(self):
        expression = parse_expression(
            "turn >= 100 or turn >= 5 and bases >= 2"
        )
        self.assertFalse(expression.evaluate({"turn": 5, "bases": 0}))
        self.assertTrue(expression.evaluate({"turn": 5, "bases": 2}))

    def test_in_and_not_in(self):
        expression = parse_expression("neighbor_race in [3, 4]")
        self.assertTrue(expression.evaluate({"neighbor_race": 4}))
        self.assertFalse(expression.evaluate({"neighbor_race": 5}))
        other = parse_expression("turn not in [1, 2]")
        self.assertTrue(other.evaluate({"turn": 3}))
        self.assertFalse(other.evaluate({"turn": 2}))

    def test_not_and_parentheses(self):
        expression = parse_expression("not has_base")
        self.assertTrue(expression.evaluate({"has_base": 0}))
        self.assertFalse(expression.evaluate({"has_base": 1}))
        grouped = parse_expression("(turn >= 5 or bases >= 2) and money > 10")
        self.assertTrue(grouped.evaluate({"turn": 5, "bases": 0, "money": 11}))
        self.assertFalse(grouped.evaluate({"turn": 5, "bases": 0, "money": 0}))

    def test_unknown_metric_is_rejected(self):
        with self.assertRaises(StrategyError):
            parse_expression("warpdrive >= 2")

    def test_garbage_is_rejected(self):
        with self.assertRaises(StrategyError):
            parse_expression("turn >= ")
        with self.assertRaises(StrategyError):
            parse_expression("turn >= 1 extra")
        with self.assertRaises(StrategyError):
            parse_expression("")


# ---------------------------------------------------------------------------
# Phase selection
# ---------------------------------------------------------------------------
class PhaseTests(unittest.TestCase):
    def _engine(self, phases, counters=None, **kwargs) -> StrategyEngine:
        return StrategyEngine(
            profile_from_data(make_profile(phases=phases, counters=counters)),
            **kwargs,
        )

    def test_turns_select_the_phase(self):
        engine = self._engine(
            {
                "early": {"turns": [1, 20]},
                "mid": {"turns": [21, 60]},
                "late": {},
            }
        )
        self.assertEqual(engine.select_phase({"turn": 5}).name, "early")
        self.assertEqual(engine.select_phase({"turn": 30}).name, "mid")
        self.assertEqual(engine.select_phase({"turn": 90}).name, "late")

    def test_next_when_advances_early(self):
        engine = self._engine(
            {
                "early": {"turns": [1, 20], "next_when": "bases >= 2"},
                "mid": {"turns": [21, 60]},
                "late": {},
            },
            next_when_turns=1,
        )
        self.assertEqual(
            engine.select_phase({"turn": 5, "bases": 1}).name, "early"
        )
        self.assertEqual(
            engine.select_phase({"turn": 5, "bases": 2}).name, "mid"
        )

    def test_next_when_chains_forward(self):
        engine = self._engine(
            {
                "early": {"turns": [1, 10], "next_when": "turn >= 3"},
                "mid": {"turns": [11, 20], "next_when": "turn >= 5"},
                "late": {},
            },
            next_when_turns=1,
        )
        self.assertEqual(engine.select_phase({"turn": 1}).name, "early")
        self.assertEqual(engine.select_phase({"turn": 4}).name, "mid")
        self.assertEqual(engine.select_phase({"turn": 6}).name, "late")

    def test_next_when_never_leaves_the_last_phase(self):
        engine = self._engine(
            {
                "early": {"turns": [1, 10], "next_when": "turn >= 1"},
                "late": {},
            }
        )
        self.assertEqual(engine.select_phase({"turn": 99}).name, "late")

    def test_fed_profile_is_late_after_its_last_turn_range(self):
        profile = load_profile(1)
        world = World.from_rst(make_rst(turn=last_phase_turn(profile)))
        state = StrategyEngine(profile).effective(world_metrics(world))
        self.assertEqual(state.phase.name, profile.phase_list[-1].name)
        self.assertEqual(state.phase.name, "late")


class PhaseHysteresisTests(unittest.TestCase):
    """FIX-06: the phase never flaps back and a gate must hold K turns."""

    def _engine(self, phases, **kwargs) -> StrategyEngine:
        return StrategyEngine(
            profile_from_data(make_profile(phases=phases)), **kwargs
        )

    def _three_phases(self, early_gate="bases >= 1", mid_gate="bases >= 5"):
        return {
            "early": {"turns": [1, 20], "next_when": early_gate},
            "mid": {"turns": [21, 60], "next_when": mid_gate},
            "late": {},
        }

    def test_turns_range_is_a_floor(self):
        engine = self._engine(self._three_phases())
        self.assertEqual(engine.select_phase({"turn": 5, "bases": 0}).name, "early")
        # The mid range alone selects mid, whatever the gates did before.
        self.assertEqual(engine.select_phase({"turn": 25, "bases": 0}).name, "mid")
        self.assertEqual(engine.select_phase({"turn": 90, "bases": 0}).name, "late")

    def test_older_remembered_phase_never_beats_the_turns_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase.json"
            PhaseBook(phase="early", turn=5).save(path)
            engine = self._engine(self._three_phases())
            metrics = {
                "turn": 25,
                "bases": 0,
                PHASE_STATE_METRIC: str(path),
            }
            self.assertEqual(engine.select_phase(metrics).name, "mid")

    def test_next_when_requires_k_consecutive_turns(self):
        engine = self._engine(self._three_phases())
        self.assertEqual(engine.select_phase({"turn": 5, "bases": 1}).name, "early")
        # A missed turn resets the counter.
        self.assertEqual(engine.select_phase({"turn": 6, "bases": 0}).name, "early")
        self.assertEqual(engine.select_phase({"turn": 7, "bases": 1}).name, "early")
        self.assertEqual(engine.select_phase({"turn": 8, "bases": 1}).name, "mid")

    def test_phase_sequence_never_goes_back(self):
        engine = self._engine(self._three_phases())
        values = [1, 0, 1, 0, 1, 1, 0, 5, 0, 0, 5, 5]
        names = [
            engine.select_phase({"turn": turn, "bases": value}).name
            for turn, value in enumerate(values, start=1)
        ]
        order = ["early", "mid", "late"]
        ranks = [order.index(name) for name in names]
        self.assertEqual(ranks, sorted(ranks))
        # Explicitly no A -> B -> A on adjacent turns.
        for before, middle, after in zip(names, names[1:], names[2:]):
            self.assertFalse(before == after and before != middle)

    def test_phase_state_survives_a_new_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player1.rst"
            profile = profile_from_data(
                make_profile(phases=self._three_phases())
            )

            def metrics(turn: int) -> dict:
                rst = make_rst(turn=turn)
                rst.path = path
                return world_metrics(World.from_rst(rst))

            first = StrategyEngine(profile)
            self.assertEqual(first.select_phase(metrics(5)).name, "early")
            # A fresh engine is a new turn: the streak comes from the file.
            second = StrategyEngine(profile)
            self.assertEqual(second.select_phase(metrics(6)).name, "mid")
            third = StrategyEngine(profile)
            self.assertEqual(third.select_phase(metrics(7)).name, "mid")

    def test_a_new_game_resets_the_remembered_phase(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase.json"
            PhaseBook(phase="late", streak=2, turn=100).save(path)
            engine = self._engine(self._three_phases())
            metrics = {
                "turn": 1,
                "bases": 0,
                PHASE_STATE_METRIC: str(path),
            }
            self.assertEqual(engine.select_phase(metrics).name, "early")

    def test_corrupt_phase_state_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase.json"
            path.write_text("{not json", encoding="utf-8")
            engine = self._engine(self._three_phases())
            metrics = {
                "turn": 5,
                "bases": 1,
                PHASE_STATE_METRIC: str(path),
            }
            self.assertEqual(engine.select_phase(metrics).name, "early")

    def test_decision_names_the_gate_metric_that_fired(self):
        engine = self._engine(self._three_phases(early_gate="bases >= 2"))
        state = engine.effective({"turn": 5, "bases": 2})
        self.assertEqual(state.phase.name, "early")
        held = " ".join(
            alt["why_not"] for alt in state.decision(turn=5).alternatives
        )
        self.assertIn("held 1 of 2 turns", held)
        self.assertIn("bases=2", held)

        state = engine.effective({"turn": 6, "bases": 2})
        self.assertEqual(state.phase.name, "mid")
        advanced = " ".join(
            alt["why_not"] for alt in state.decision(turn=6).alternatives
        )
        self.assertIn("bases >= 2", advanced)
        self.assertIn("held 2 turn(s)", advanced)
        self.assertIn("bases=2", advanced)


class StrategyDecisionAlternativesTests(unittest.TestCase):
    """FIX-103: the strategy decision names the rejected neighbouring phase."""

    def test_next_phase_alternative_cites_its_gate_and_metrics(self):
        profile = profile_from_data(
            make_profile(
                phases={
                    "early": {
                        "turns": [1, 20],
                        "next_when": "planets_owned >= 3",
                        "objectives": {"expand": 5},
                    },
                    "mid": {"turns": [21, 60], "objectives": {"economy": 5}},
                    "late": {"objectives": {"fleet": 5}},
                }
            )
        )
        metrics = {"turn": 5, "planets_owned": 1, "bases": 0, "has_base": 0}
        state = StrategyEngine(profile).effective(metrics)
        self.assertEqual(state.phase.name, "early")
        decision = state.decision(turn=5)
        options = [alt["option"] for alt in decision.alternatives]
        self.assertTrue(any("advance to phase mid" in o for o in options))
        advance = next(
            alt for alt in decision.alternatives if "mid" in alt["option"]
        )
        self.assertIn("planets_owned >= 3", advance["why_not"])
        self.assertIn("planets_owned=1", advance["why_not"])

    def test_single_phase_profile_still_records_an_alternative(self):
        state = state_for(metrics={"turn": 1})
        decision = state.decision(turn=1)
        self.assertTrue(decision.alternatives)
        self.assertIn("why_not", decision.alternatives[0])
        self.assertTrue(decision.alternatives[0]["why_not"].strip())


# ---------------------------------------------------------------------------
# Counters
# ---------------------------------------------------------------------------
class CounterTests(unittest.TestCase):
    def test_race_counter_overrides_doctrine(self):
        engine = StrategyEngine(load_profile(1))
        metrics = {"turn": 4, "bases": 1, "neighbor_race": 3}
        state = engine.effective(metrics)
        self.assertEqual(state.doctrine, "hunt")
        self.assertEqual(state.tech_bias, "weapons")
        self.assertGreaterEqual(state.fleet.roles.get("escort", 0), 2)

    def test_mine_counter_adds_sweepers(self):
        engine = StrategyEngine(load_profile(1))
        state = engine.effective({"turn": 4, "bases": 1, "neighbor_race": 7})
        self.assertEqual(state.doctrine, "sweep")
        self.assertGreaterEqual(state.fleet.roles.get("sweeper", 0), 2)
        self.assertGreaterEqual(state.fleet.roles.get("minelayer", 0), 1)

    def test_no_neighbour_keeps_phase_doctrine(self):
        engine = StrategyEngine(load_profile(1))
        state = engine.effective({"turn": 4, "bases": 1, "neighbor_race": 0})
        self.assertEqual(state.doctrine, "defend")
        self.assertIsNone(state.tech_bias)

    def test_last_matching_counter_wins(self):
        engine = StrategyEngine(
            profile_from_data(
                make_profile(
                    phases={"only": {"fleet": {"doctrine": "defend"}}},
                    counters=[
                        {
                            "when": "turn >= 1",
                            "then": {"fleet": {"doctrine": "raid"}},
                        },
                        {
                            "when": "turn >= 2",
                            "then": {"fleet": {"doctrine": "siege"}},
                        },
                    ],
                )
            )
        )
        self.assertEqual(engine.effective({"turn": 1}).doctrine, "raid")
        self.assertEqual(engine.effective({"turn": 5}).doctrine, "siege")

    def test_counter_objectives_override_per_key(self):
        engine = StrategyEngine(
            profile_from_data(
                make_profile(
                    phases={"only": {"objectives": {"fleet": 2, "expand": 5}}},
                    counters=[
                        {
                            "when": "turn >= 1",
                            "then": {"objectives": {"fleet": 9}},
                        }
                    ],
                )
            )
        )
        state = engine.effective({"turn": 1})
        self.assertEqual(state.objectives["fleet"], 9)
        self.assertEqual(state.objectives["expand"], 5)


# ---------------------------------------------------------------------------
# Weights and planner parameters
# ---------------------------------------------------------------------------
class PlannerParameterTests(unittest.TestCase):
    def test_objectives_are_normalized(self):
        state = state_for({"expand": 3, "fleet": 1})
        weights = state.normalized_objectives()
        self.assertAlmostEqual(weights["expand"], 0.75)
        self.assertAlmostEqual(weights["fleet"], 0.25)
        self.assertAlmostEqual(sum(weights.values()), 1.0)

    def test_expand_weight_adds_colony_targets(self):
        low = state_for({"expand": 0}).economy_settings()
        high = state_for({"expand": 10}).economy_settings()
        self.assertEqual(low.colony_targets, EconomySettings().colony_targets)
        self.assertGreater(high.colony_targets, low.colony_targets)

    def test_defend_weight_lowers_defense_threshold(self):
        low = state_for({"defend": 0}).economy_settings()
        high = state_for({"defend": 10}).economy_settings()
        self.assertEqual(
            low.defense_value_threshold,
            EconomySettings().defense_value_threshold,
        )
        self.assertLess(high.defense_value_threshold, low.defense_value_threshold)

    def test_fleet_weight_raises_max_builds(self):
        low = state_for({"fleet": 0}).military_settings()
        high = state_for({"fleet": 10}).military_settings()
        self.assertEqual(low.max_builds, MilitarySettings().max_builds)
        self.assertGreaterEqual(high.max_builds, 2)

    def test_explicit_zero_builds_is_never_raised(self):
        state = state_for({"fleet": 10})
        settings = state.military_settings(MilitarySettings(max_builds=0))
        self.assertEqual(settings.max_builds, 0)

    def test_tax_policy_reaches_the_planner(self):
        state = state_for({}, economy={"tax_policy": "max"})
        self.assertEqual(state.tax_policy, "max")
        self.assertEqual(state.economy_settings().tax_policy, "max")

    def test_base_priority_lowers_the_reserve(self):
        plain = state_for({}).economy_settings()
        base_first = state_for(
            {}, economy={"build_priority": ["base", "factories"]}
        ).economy_settings()
        self.assertLess(base_first.base_reserve, plain.base_reserve)
        self.assertGreaterEqual(base_first.max_new_bases, 2)

    def test_roles_are_mapped_to_planner_roles(self):
        state = state_for(
            {}, fleet={"roles": {"warship_medium": 3, "sweeper": 1}}
        )
        settings = state.military_settings()
        self.assertEqual(settings.role_bias["cruiser"], 3)
        self.assertEqual(settings.role_bias["sweeper"], 1)
        self.assertEqual(settings.doctrine, "patrol")

    def test_doctrine_is_passed_to_military_settings(self):
        state = state_for({}, fleet={"doctrine": "hunt"})
        self.assertEqual(state.military_settings().doctrine, "hunt")


# ---------------------------------------------------------------------------
# Doctrine effect on campaigns
# ---------------------------------------------------------------------------
class DoctrineCampaignTests(unittest.TestCase):
    def _attack_world(self) -> World:
        planet = make_planet(Id=1, colonists=1000)
        planet.position = (100, 100)
        ship = make_ship(1, hull=13, wbanks=8, tube=6)
        target = make_target(50, owner=2, hull=0, x=120, y=100)
        return make_world([planet], [ship], [target])

    def _campaigns(self, world: World, doctrine: str):
        roles = classify_fleet(ship.ship for ship in world.owned_ships)
        threats = assess_threats(world)
        balance = assess_balance(world, roles, threats)
        composition = counter_composition(2, set(), balance.stance)
        return plan_campaigns(
            world, threats, balance, composition, doctrine=doctrine
        )

    def test_siege_doctrine_raises_attack_priority(self):
        world = self._attack_world()
        plain = {
            campaign.kind: campaign
            for campaign in self._campaigns(world, "")
        }
        siege = {
            campaign.kind: campaign
            for campaign in self._campaigns(world, "siege")
        }
        self.assertIn("attack_planet", plain)
        self.assertIn("attack_planet", siege)
        self.assertGreater(
            siege["attack_planet"].priority, plain["attack_planet"].priority
        )

    def test_defend_doctrine_adds_a_defend_campaign(self):
        world = self._attack_world()
        plain = {campaign.kind for campaign in self._campaigns(world, "")}
        defend = {campaign.kind for campaign in self._campaigns(world, "defend")}
        self.assertNotIn("defend", plain)  # the balance says attack
        self.assertIn("defend", defend)

    def test_sweep_doctrine_adds_sweeping_for_ship_threats(self):
        planet = make_planet(Id=1)
        planet.position = (100, 100)
        ship = make_ship(1, hull=13, wbanks=8, tube=6)
        target = make_target(51, owner=2, hull=1, x=110, y=100)
        world = make_world([planet], [ship], [target])
        plain = {campaign.kind for campaign in self._campaigns(world, "")}
        sweep = {campaign.kind for campaign in self._campaigns(world, "sweep")}
        self.assertNotIn("sweep", plain)
        self.assertIn("sweep", sweep)

    def test_role_bias_reaches_the_military_plan(self):
        world = self._attack_world()
        plan = plan_military(
            world,
            settings=MilitarySettings(
                role_bias={"sweeper": 2}, doctrine="sweep"
            ),
        )
        self.assertGreaterEqual(plan.composition.wanted.get("sweeper", 0), 2)
        self.assertTrue(
            any("strategy fleet roles" in reason for reason in plan.composition.reasons)
        )
        self.assertTrue(
            any("strategy doctrine" in reason for reason in plan.composition.reasons)
        )


# ---------------------------------------------------------------------------
# PlayerBot integration
# ---------------------------------------------------------------------------
class PlayerBotIntegrationTests(unittest.TestCase):
    def test_profile_follows_the_race_of_the_rst(self):
        for race in (1, 2, 7):
            rst = parse_rst(G1 / f"player{race}.rst")
            profile = PlayerBot().profile_for(rst)
            self.assertIsNotNone(profile)
            self.assertEqual(profile.race, race)

    def test_strategies_can_be_disabled(self):
        rst = parse_rst(G1 / "player1.rst")
        bot = PlayerBot(strategy=False)
        self.assertIsNone(bot.profile_for(rst))
        self.assertIsNone(bot.plan(rst).strategy)

    def test_explicit_profile_overrides_the_race(self):
        rst = parse_rst(G1 / "player2.rst")
        fed = load_profile(1)
        bot = PlayerBot(profile=fed)
        self.assertEqual(bot.profile_for(rst).id, fed.id)

    def test_turn_plan_exposes_the_strategy_state(self):
        profile = load_profile(1)
        rst = make_rst(turn=last_phase_turn(profile))
        plan = PlayerBot().plan(rst)
        self.assertIsNotNone(plan.strategy)
        self.assertEqual(plan.strategy.race, 1)
        self.assertEqual(plan.strategy.phase.name, profile.phase_list[-1].name)
        self.assertEqual(
            plan.strategy.doctrine, plan.strategy.phase.fleet.doctrine
        )
        self.assertTrue(plan.commands)

    def test_world_metrics_are_complete(self):
        rst = make_rst(turn=5)
        metrics = world_metrics(World.from_rst(rst))
        for name in (
            "turn", "bases", "planets_owned", "population", "ship_count",
            "firepower", "score", "enemy_fleet_ratio", "neighbor_race",
            "threat_level", "has_base", "tech_avg", "money", "minerals_ratio",
        ):
            self.assertIn(name, metrics)
        self.assertEqual(metrics["turn"], rst.general.turn)
        self.assertEqual(metrics["bases"], 1)
        self.assertEqual(metrics["planets_owned"], 1)
        self.assertEqual(metrics["has_base"], 1)
        # No targets means no contacts: the ratio is defined as zero.
        self.assertEqual(metrics["enemy_fleet_ratio"], 0.0)
        self.assertEqual(metrics["neighbor_race"], 0)
        self.assertEqual(metrics["threat_level"], 0)

    def test_world_metrics_see_a_contact(self):
        rst = make_rst(
            turn=5,
            ships=[
                Ship(ID=1, pNum=1, hull=13, wbanks=8, tube=6,
                     xShip=100, yShip=100)
            ],
            targets=[Target(id=100, owner=2, hull=13, x=120, y=100)],
        )
        metrics = world_metrics(World.from_rst(rst, {1: (100, 100)}))
        self.assertEqual(metrics["ship_count"], 1)
        self.assertGreater(metrics["firepower"], 0)
        self.assertNotEqual(metrics["neighbor_race"], 0)
        self.assertGreater(metrics["threat_level"], 0)
        self.assertGreater(metrics["enemy_fleet_ratio"], 0.0)


# ---------------------------------------------------------------------------
# Integration: three races, ten turns, one PHost sandbox
# ---------------------------------------------------------------------------
@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
class SandboxStrategyTests(unittest.TestCase):
    TURNS = 10
    RACES = (1, 2, 7)

    def test_three_races_play_ten_turns(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_strategy_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            # The strategy sandbox focuses on economy, taxes, phases and
            # fleet tasks; starbase builds are covered by test_bot_military.
            bots = {
                race: PlayerBot(
                    military_settings=MilitarySettings(max_builds=0)
                )
                for race in self.RACES
            }

            def metrics(race: int) -> dict[str, int]:
                return World.from_rst(
                    parse_rst(sandbox / f"player{race}.rst")
                ).metrics()

            history = {race: [metrics(race)] for race in self.RACES}
            phases: dict[int, set[str]] = {race: set() for race in self.RACES}
            doctrines: dict[int, set[str]] = {
                race: set() for race in self.RACES
            }

            for _ in range(self.TURNS):
                for race in self.RACES:
                    rst = parse_rst(sandbox / f"player{race}.rst")
                    turn = bots[race].plan(rst)
                    self.assertIsNotNone(turn.strategy)
                    self.assertEqual(turn.strategy.race, race)
                    phases[race].add(turn.strategy.phase.name)
                    doctrines[race].add(turn.strategy.doctrine)
                    trn = trn_from_rst(rst, include_commands=False)
                    trn.commands = turn.commands
                    write_trn(
                        sandbox / f"player{race}.trn",
                        trn,
                        share_ids=False,
                        fizz_path=FIZZ,
                    )
                engine.run_turn()
                log = (sandbox / "host.log").read_text(errors="replace")
                self.assertNotIn("hacked", log.lower())
                self.assertNotIn("Red Alert", log)
                self.assertNotIn("Turn ignored", log)
                for race in self.RACES:
                    history[race].append(metrics(race))

            for race in self.RACES:
                before, after = history[race][0], history[race][-1]
                print(
                    f"\n  strategy sandbox race {race}: "
                    f"{before} -> {after}; phases {sorted(phases[race])}; "
                    f"doctrines {sorted(doctrines[race])}"
                )
                self.assertEqual(
                    after["turn"], before["turn"] + self.TURNS
                )
                self.assertGreaterEqual(
                    after["population"], before["population"]
                )
                self.assertGreaterEqual(
                    after["structures"], before["structures"]
                )
                # Neutronium is also fuel; compare the industrial minerals
                # so refuelling does not look like an economic decline.
                self.assertGreaterEqual(
                    after["mined_industrial"], before["mined_industrial"]
                )

            # The Federation profile is economic, so its empire must grow.
            fed_before = history[1][0]
            fed_after = history[1][-1]
            self.assertGreater(
                fed_after["population"], fed_before["population"]
            )
            self.assertGreater(fed_after["mined"], fed_before["mined"])


if __name__ == "__main__":
    unittest.main()
