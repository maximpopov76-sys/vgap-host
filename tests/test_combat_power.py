"""Tests for the combat power estimate.

The hull and beam tables come from the real ``assets/specs`` files through the
:mod:`vgap_bot.military` readers.  Torpedo specs are still passed manually in
the rating tests so both accepted shapes stay covered (``kill``/``damage`` and
``kill``/``expl``); ``torpspec.dat`` now also keeps ``kill``/``damage`` (see
``tests/test_combat_integration.py``).
"""

from __future__ import annotations

import json
import math
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from vgap_bot import combat_power, military
from vgap_bot.combat_power import (
    COMBAT_POLICY_VERSION,
    PLANET_THREAT_WEIGHTS,
    CombatPolicy,
    beam_rating,
    evac_decision,
    fleet_power,
    force_ratio,
    ship_power,
    special_factor,
    threat_power,
    torp_rating,
)

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "specs"


@dataclass(frozen=True)
class ManualTorp:
    """Torpedo spec with the future parser fields (kill/damage)."""

    tech: int
    kill: int
    damage: int


#: Values of the real TORPSPEC.DAT records (kill/damage) for the components
#: the hulls can use: Proton torp at tech 2 (6+8) and Mark 5 at tech 6 (17+35).
MANUAL_TORPS = {
    2: ManualTorp(tech=2, kill=6, damage=8),
    7: ManualTorp(tech=6, kill=17, damage=35),
}


def _power(hull: int, ships) -> float:
    return ship_power(hull, hulls=ships.HULLS, beams=ships.BEAMS, torps=ships.TORPS)


class ShipListTestCase(unittest.TestCase):
    """Base class that loads the real ``assets/specs`` ship list per test."""

    def setUp(self):
        self._shiplist = military.shiplist_from(ASSETS)
        self._shiplist.__enter__()
        self.ships = military

    def tearDown(self):
        self._shiplist.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# Real hull/beam data
# ---------------------------------------------------------------------------
class RealShipListTests(ShipListTestCase):
    def test_outrider_power(self):
        power = _power(1, self.ships)
        self.assertAlmostEqual(power, 0.81, delta=0.01)
        self.assertEqual(round(power, 2), 0.81)

    def test_nocturne_power_with_real_beams_and_manual_torps(self):
        power = ship_power(
            2, hulls=self.ships.HULLS, beams=self.ships.BEAMS, torps=MANUAL_TORPS
        )
        self.assertAlmostEqual(power, 5.5, delta=0.1)

    def test_nebula_power_with_real_beams_and_manual_torps(self):
        power = ship_power(
            5, hulls=self.ships.HULLS, beams=self.ships.BEAMS, torps=MANUAL_TORPS
        )
        self.assertAlmostEqual(power, 50.0, delta=0.5)

    def test_small_freighter_has_zero_power(self):
        self.assertEqual(_power(15, self.ships), 0.0)

    def test_medium_freighter_has_zero_power(self):
        self.assertEqual(_power(16, self.ships), 0.0)

    def test_large_freighter_has_zero_power(self):
        self.assertEqual(_power(17, self.ships), 0.0)

    def test_refinery_hull_is_discounted(self):
        full = ship_power(
            104,
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
            policy=CombatPolicy(special_support=1.0),
        )
        discounted = _power(104, self.ships)
        self.assertGreater(full, 0)
        self.assertAlmostEqual(discounted / full, 0.3, places=9)

    def test_merlin_hull_is_discounted(self):
        full = ship_power(
            105,
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
            policy=CombatPolicy(special_support=1.0),
        )
        discounted = _power(105, self.ships)
        self.assertGreater(full, 0)
        self.assertAlmostEqual(discounted / full, 0.3, places=9)

    def test_role_marks_a_support_hull_without_hullfunc(self):
        plain = _power(1, self.ships)
        support = ship_power(
            1,
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
            role="alchemy",
        )
        self.assertAlmostEqual(support / plain, 0.3, places=9)

    def test_beam_rating_uses_best_beam_at_hull_tech(self):
        self.assertAlmostEqual(beam_rating(self.ships.HULLS[1], self.ships.BEAMS), 1.0)
        self.assertAlmostEqual(
            beam_rating(self.ships.HULLS[5], self.ships.BEAMS), 60 / 16
        )

    def test_threat_power_of_a_ship_target(self):
        target = SimpleNamespace(hull=1)
        power = threat_power(
            target,
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
        )
        self.assertAlmostEqual(power, _power(1, self.ships))

    def test_fleet_power_sums_hulls_and_ignores_unarmed(self):
        outrider = _power(1, self.ships)
        total = fleet_power(
            [1, 15, 16, 17],
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
        )
        self.assertAlmostEqual(total, outrider)
        doubled = fleet_power(
            [1, 1],
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
        )
        self.assertAlmostEqual(doubled, 2 * outrider)

    def test_fleet_power_accepts_specs_with_a_hull_attribute(self):
        item = SimpleNamespace(hull=1)
        power = fleet_power(
            [item],
            hulls=self.ships.HULLS,
            beams=self.ships.BEAMS,
            torps=self.ships.TORPS,
        )
        self.assertAlmostEqual(power, _power(1, self.ships))


# ---------------------------------------------------------------------------
# Ratings
# ---------------------------------------------------------------------------
class RatingTests(unittest.TestCase):
    def test_special_factor_defaults_to_one(self):
        self.assertEqual(special_factor(), 1.0)
        self.assertEqual(special_factor("combat"), 1.0)

    def test_beam_rating_falls_back_to_the_normalizer(self):
        hull = SimpleNamespace(tech=1)
        self.assertAlmostEqual(beam_rating(hull, {}), 1.0)

    def test_component_rating_ignores_specs_above_hull_tech(self):
        hull = SimpleNamespace(tech=1)
        specs = {
            1: SimpleNamespace(tech=1, kill=16, expl=0),
            2: SimpleNamespace(tech=5, kill=100, expl=100),
        }
        self.assertAlmostEqual(beam_rating(hull, specs), 1.0)

    def test_torp_rating_prefers_damage_and_falls_back_to_expl(self):
        hull = SimpleNamespace(tech=5)
        with_damage = SimpleNamespace(tech=5, kill=10, damage=6, expl=1)
        with_expl = SimpleNamespace(tech=5, kill=10, expl=6)
        self.assertAlmostEqual(torp_rating(hull, {1: with_damage}), 1.0)
        self.assertAlmostEqual(torp_rating(hull, {1: with_expl}), 1.0)

    def test_bays_are_weapon_power(self):
        carrier = SimpleNamespace(mass=100, tech=1, weapon=0, torp=0, bays=1)
        self.assertAlmostEqual(
            ship_power(carrier, hulls={9: carrier}, beams={}, torps={}), 1.5
        )

    def test_mass_alone_is_not_a_weapon(self):
        heavy = SimpleNamespace(mass=10000, tech=1, weapon=0, torp=0, bays=0)
        self.assertEqual(ship_power(heavy, hulls={9: heavy}, beams={}, torps={}), 0.0)


# ---------------------------------------------------------------------------
# Threat power
# ---------------------------------------------------------------------------
class ThreatTests(unittest.TestCase):
    def test_threat_power_of_a_planet_target(self):
        target = {"hull": 0, "defense": 10, "fighters": 2, "defposts": 100}
        expected = (
            PLANET_THREAT_WEIGHTS["base_defense"] * 10
            + PLANET_THREAT_WEIGHTS["fighters"] * 2
            + PLANET_THREAT_WEIGHTS["defposts"] * 100
        )
        self.assertAlmostEqual(threat_power(target), expected)
        self.assertAlmostEqual(expected, 21.0)

    def test_threat_power_reads_base_and_planet_fields(self):
        target = SimpleNamespace(
            planet=SimpleNamespace(defposts=100),
            base=SimpleNamespace(defense=10, fighters=2),
        )
        self.assertAlmostEqual(threat_power(target), 21.0)

    def test_threat_power_accepts_weight_overrides(self):
        target = {"hull": 0, "defense": 10, "fighters": 2, "defposts": 100}
        self.assertAlmostEqual(
            threat_power(target, weights={"fighters": 0.0, "defposts": 0.0}),
            10.0,
        )

    def test_threat_power_of_an_empty_planet_target_is_zero(self):
        self.assertEqual(threat_power({"hull": 0}), 0.0)


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------
class DecisionTests(unittest.TestCase):
    def test_force_ratio(self):
        self.assertAlmostEqual(force_ratio(150, 100), 1.5)
        self.assertEqual(force_ratio(0, 100), 0.0)
        self.assertTrue(math.isinf(force_ratio(1, 0)))

    def test_evac_defends_at_ratio_1_5(self):
        self.assertEqual(evac_decision(150, 100), "defend")

    def test_evac_avoids_just_below_defend(self):
        self.assertEqual(evac_decision(149, 100), "avoid")

    def test_evac_avoids_at_avoid_threshold(self):
        self.assertEqual(evac_decision(75, 100), "avoid")

    def test_evac_evacuates_just_below_avoid(self):
        self.assertEqual(evac_decision(74, 100), "evac")

    def test_evac_evacuates_with_no_friendly_power(self):
        self.assertEqual(evac_decision(0, 100), "evac")

    def test_evac_defends_without_enemy_power(self):
        self.assertEqual(evac_decision(10, 0), "defend")

    def test_evac_decision_uses_policy_thresholds(self):
        policy = CombatPolicy(defend_ratio=3.0, avoid_ratio=1.0)
        self.assertEqual(evac_decision(250, 100, policy), "avoid")
        self.assertEqual(evac_decision(300, 100, policy), "defend")
        self.assertEqual(evac_decision(90, 100, policy), "evac")


# ---------------------------------------------------------------------------
# Policy weights
# ---------------------------------------------------------------------------
class PolicyTests(unittest.TestCase):
    def test_policy_weights_are_stable_and_json_serialisable(self):
        expected = {
            "version": COMBAT_POLICY_VERSION,
            "beam_norm": 16.0,
            "torp_norm": 16.0,
            "bay_power": 24.0,
            "mass_scale": 100.0,
            "mass_exp": 0.75,
            "tech_bonus": 0.04,
            "special_support": 0.3,
            "defend_ratio": 1.5,
            "avoid_ratio": 0.75,
        }
        policy = CombatPolicy()
        self.assertEqual(COMBAT_POLICY_VERSION, "combat-v1")
        self.assertEqual(policy.weights(), expected)
        self.assertEqual(policy.as_dict(), expected)
        self.assertEqual(list(policy.weights()), list(expected))
        self.assertEqual(json.loads(json.dumps(policy.weights())), expected)

    def test_policy_from_weights_ignores_unknown_keys(self):
        policy = CombatPolicy.from_weights(
            {
                "version": "combat-v1",
                "beam_norm": 8,
                "defend_ratio": 2,
                "unknown": 1,
            }
        )
        self.assertEqual(policy.beam_norm, 8.0)
        self.assertEqual(policy.defend_ratio, 2.0)
        self.assertEqual(CombatPolicy.from_weights({}), CombatPolicy())

    def test_module_exports_policy_helpers(self):
        self.assertIs(combat_power.CombatPolicy, CombatPolicy)
        self.assertIn("CombatPolicy", combat_power.__all__)


if __name__ == "__main__":
    unittest.main()
