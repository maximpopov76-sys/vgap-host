"""Tests for the pure early-phase budget forecaster."""

from __future__ import annotations

import unittest
from pathlib import Path

from vgap_bot import budget_forecast as bf
from vgap_bot.military import _read_engines

TLIST = Path("assets/specs/ENGSPEC.DAT")
PLIST = Path("shiplists/plist-32-std/ENGSPEC.DAT")


class TestTechEntryExit(unittest.TestCase):
    def test_entry_matches_phost_formula(self):
        self.assertEqual(bf.tech_entry_cost(1, 7), 2100)
        self.assertEqual(bf.tech_entry_cost(1, 10), 4500)
        self.assertEqual(bf.tech_entry_cost(7, 10), 2400)

    def test_entry_is_free_when_tech_is_owned(self):
        self.assertEqual(bf.tech_entry_cost(10, 7), 0)
        self.assertEqual(bf.tech_entry_cost(10, 10), 0)

    def test_exit_refunds_nothing(self):
        self.assertEqual(bf.tech_exit_cost(10, 1), 0)
        self.assertEqual(bf.tech_exit_cost(1, 10), 0)


class TestMerlinReserve(unittest.TestCase):
    def test_first_merlin_engine1(self):
        r = bf.merlin_reserve_cost()
        self.assertEqual(r["htech"], 4500)
        self.assertEqual(r["build"], 858)
        self.assertEqual(r["total"], 5358)

    def test_merlin_engine9(self):
        r = bf.merlin_reserve_cost(engine_id=9, engines_cost=300)
        self.assertEqual(r["engine_id"], 9)
        self.assertEqual(r["htech"], 4500)
        self.assertEqual(r["build"], 3848)
        self.assertEqual(r["total"], 8348)


class TestLedger(unittest.TestCase):
    def test_income_arrives_after_spending(self):
        rows = bf.ledger(100, 10, {1: 50, 2: [20, 30]}, horizon=3)
        self.assertEqual([r["start"] for r in rows], [100, 60, 20])
        self.assertEqual([r["expenses"] for r in rows], [50, 50, 0])
        self.assertEqual([r["income"] for r in rows], [10, 10, 10])
        self.assertEqual([r["end"] for r in rows], [60, 20, 30])

    def test_callable_income(self):
        rows = bf.ledger(0, lambda turn: turn * 10, horizon=3)
        self.assertEqual([r["end"] for r in rows], [10, 30, 60])

    def test_deficit_is_reported_not_hidden(self):
        rows = bf.ledger(10, 0, {1: 50}, horizon=1)
        self.assertEqual(rows[0]["paid"], 10)
        self.assertEqual(rows[0]["deficit"], 40)
        self.assertEqual(rows[0]["end"], 0)
        self.assertFalse(rows[0]["affordable"])

    def test_event_mapping_is_summed(self):
        rows = bf.ledger(100, 0, {1: {"turn": 1, "hull": 30, "tech": 20}}, horizon=1)
        self.assertEqual(rows[0]["expenses"], 50)
        self.assertEqual(rows[0]["end"], 50)


class TestEarliestAffordable(unittest.TestCase):
    def test_savings_mode_with_mandatory_event(self):
        # t1: 0 -> 100; t2: pay 50, 50 -> 150; t3: 150 -> 250;
        # t4: 250 >= 250 and no mandatory left.
        turn = bf.earliest_affordable(
            0, 100, 250, horizon=10, mandatory_events={2: 50}
        )
        self.assertEqual(turn, 4)

    def test_none_when_horizon_is_too_short(self):
        self.assertIsNone(bf.earliest_affordable(0, 10, 100, horizon=5))

    def test_unpayable_mandatory_event_is_infeasible(self):
        self.assertIsNone(
            bf.earliest_affordable(0, 10, 1, horizon=5, mandatory_events={2: 100})
        )

    def test_cost_can_be_zero(self):
        self.assertEqual(bf.earliest_affordable(0, 0, 0, horizon=1), 1)


class TestEngineFleetEntryCostTList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engines, cls.fuel = _read_engines(TLIST)

    def test_phase1_scout_uses_engine7(self):
        r = bf.engine_fleet_entry_cost(
            self.engines,
            self.fuel,
            1,
            1,
            "scout",
            6,
            required_warp=9,
            hull_mc=50,
            beam_mc=2,
        )
        self.assertEqual(r["engine_id"], 7)
        self.assertEqual(r["per_hull"], 222)
        self.assertEqual(r["tech_cost"], 2100)
        self.assertEqual(r["fleet_cost"], 1332)
        self.assertEqual(r["total"], 3432)

    def test_phase2_transport_uses_engine9(self):
        r = bf.engine_fleet_entry_cost(
            self.engines,
            self.fuel,
            1,
            2,
            "transport",
            6,
            required_warp=9,
            hull_mc=50,
            beam_mc=2,
        )
        self.assertEqual(r["engine_id"], 9)
        self.assertEqual(r["per_hull"], 352)
        self.assertEqual(r["tech_cost"], 4500)
        self.assertEqual(r["fleet_cost"], 2112)
        self.assertEqual(r["total"], 6612)


class TestEngineFleetEntryCostPList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engines, cls.fuel = _read_engines(PLIST)

    def test_phase1_scout_uses_engine4(self):
        r = bf.engine_fleet_entry_cost(
            self.engines,
            self.fuel,
            1,
            1,
            "scout",
            6,
            required_warp=8,
            hull_mc=50,
            beam_mc=2,
        )
        self.assertEqual(r["engine_id"], 4)
        self.assertEqual(r["per_hull"], 132)
        self.assertEqual(r["tech_cost"], 1000)

    def test_phase2_transport_uses_engine7(self):
        r = bf.engine_fleet_entry_cost(
            self.engines,
            self.fuel,
            1,
            2,
            "transport",
            6,
            required_warp=9,
            hull_mc=50,
            beam_mc=2,
            n_engines_per_hull=2,
        )
        self.assertEqual(r["engine_id"], 7)


class TestMaxEngineMerlinDelay(unittest.TestCase):
    """s6004 race 1 scenario: 10120 MC at home, ~150 MC income per turn."""

    @classmethod
    def setUpClass(cls):
        cls.r = bf.max_engine_merlin_delay(10120, 150)

    def test_scout_costs(self):
        self.assertEqual(self.r["cheap"]["scout_cost"], 222)
        self.assertEqual(self.r["max"]["scout_cost"], 352)

    def test_tech_costs(self):
        self.assertEqual(self.r["cheap"]["tech_cost"], 2100)
        self.assertEqual(self.r["max"]["tech_cost"], 4500)

    def test_shared_merlin_tech(self):
        self.assertEqual(self.r["cheap"]["merlin_tech_cost"], 2400)
        self.assertEqual(self.r["max"]["merlin_tech_cost"], 0)
        self.assertEqual(self.r["cheap"]["merlin_build_cost"], 858)

    def test_upfront_extra_is_3180(self):
        # 2400 more tech + 6 * 130 more for the scout drives
        self.assertEqual(self.r["upfront_extra"], 3180)

    def test_net_shortfall_and_delay(self):
        self.assertEqual(self.r["shortfall"], 780)
        # 780 / 150 = 5.2 -> 6 income events, i.e. the "5-8 turns" figure
        self.assertEqual(self.r["delay_turns"], 6)

    def test_start_cash_covers_both_plans_immediately(self):
        self.assertEqual(
            self.r["earliest_merlin_turn"], {"cheap": 1, "max": 1}
        )
        self.assertEqual(self.r["cash_delay_turns"], 0)

    def test_shortfall_helper(self):
        self.assertEqual(
            bf.shortfall_and_delay(6690, 7470, 150),
            {"shortfall": 780, "delay_turns": 6},
        )
        self.assertEqual(
            bf.shortfall_and_delay(7470, 6690, 150),
            {"shortfall": 0, "delay_turns": 0},
        )
        self.assertEqual(
            bf.shortfall_and_delay(0, 100, 0),
            {"shortfall": 100, "delay_turns": None},
        )


if __name__ == "__main__":
    unittest.main()
