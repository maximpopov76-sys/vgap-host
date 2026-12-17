"""Tests for the pure engine-selection policy (``vgap_bot.engine_policy``)."""

from __future__ import annotations

import unittest
from pathlib import Path

from vgap_bot.military import _read_engines
import vgap_bot.engine_policy as engine_policy


TLIST = Path("assets/specs/ENGSPEC.DAT")
PLIST = Path("shiplists/plist-32-std/ENGSPEC.DAT")


class TestEnginePolicyTList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engines, cls.fuel = _read_engines(TLIST)

    def test_ratio9_engine7(self):
        self.assertAlmostEqual(engine_policy.ratio9(7, self.fuel), 5.296, places=3)

    def test_engine4_cap8_engine1_cap5(self):
        r1 = engine_policy.phase_ratio_limit(1)
        self.assertEqual(engine_policy.warp_cap(4, self.fuel, r1), 8)
        self.assertEqual(engine_policy.warp_cap(1, self.fuel, r1), 5)

    def test_scout_required_warp8_phase1_selects_engine4(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 1, "scout", required_warp=8
        )
        self.assertEqual(eid, 4)

    def test_scout_required_warp9_phase1_selects_engine7(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 1, "scout", required_warp=9
        )
        self.assertEqual(eid, 7)

    def test_phase2_transport_required_warp9_selects_engine9(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 2, "transport", required_warp=9
        )
        self.assertEqual(eid, 9)

    def test_phase3_selects_engine9(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 3, "transport", required_warp=9
        )
        self.assertEqual(eid, 9)


class TestEnginePolicyPList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engines, cls.fuel = _read_engines(PLIST)

    def test_phase1_selects_engine4(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 1, "scout", required_warp=8
        )
        self.assertEqual(eid, 4)

    def test_phase2_selects_engine7(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 2, "transport", required_warp=9, n_engines=2
        )
        self.assertEqual(eid, 7)

    def test_phase3_selects_engine9(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 3, "transport", required_warp=9
        )
        self.assertEqual(eid, 9)


class TestEnginePolicyBudget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engines, cls.fuel = _read_engines(TLIST)

    def test_impossible_max_cost_returns_falsy(self):
        eid = engine_policy.select_engine(
            self.engines, self.fuel, 10, 1, "scout", required_warp=9, max_cost=0
        )
        self.assertIn(eid, (0, None))
        self.assertFalse(eid)

    def test_budget_does_not_relax_floor(self):
        cands = engine_policy.eligible_engines(
            self.engines, self.fuel, 10, 1, "scout", required_warp=9, max_cost=10
        )
        self.assertEqual(cands, [])


class TestEnginePolicyEntryCost(unittest.TestCase):
    def test_fixed_point_arithmetic(self):
        spec = type("Spec", (), {"tech": 3, "cost": 5, "t": 1, "d": 2, "m": 3})()
        self.assertEqual(engine_policy.entry_cost(spec, 1, 2), 310)

    def test_phost_formula(self):
        self.assertEqual(engine_policy._tech_upgrade_cost(1, 3, 100), 300)


class TestEnginePolicyMerlin(unittest.TestCase):
    def test_merlin_constant(self):
        self.assertEqual(engine_policy.merlin_engine_id(), 1)
        self.assertEqual(engine_policy.MERLIN_ENGINE_ID, 1)


class TestEnginePolicyPhaseLimits(unittest.TestCase):
    def test_phase_limits(self):
        self.assertEqual(engine_policy.phase_ratio_limit(1), 5.5)
        self.assertEqual(engine_policy.phase_ratio_limit(2), 2.0)
        self.assertEqual(engine_policy.phase_ratio_limit(3), 1.0)
        self.assertEqual(engine_policy.phase_ratio_limit("phase2"), 2.0)


if __name__ == "__main__":
    unittest.main()
