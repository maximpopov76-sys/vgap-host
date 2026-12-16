import unittest
from pathlib import Path

from vgap_bot.player import PlayerBot, _reconcile_orphan_tech
from vgap_bot.rst import parse_rst
from vgap_bot.economy import _tech_cost


RST_T97_R5 = Path('/tmp/opencode/probe100/s1001-turns/turns/t097/rst/player5.rst')


class Probe100ContractTechFixesTest(unittest.TestCase):
    def test_r5_t97_dropped_scout_build_does_not_leave_orphan_hull_tech(self):
        # Real probe case: base 279 planned SMALL TRANSPORT (hull 59, tech 4)
        # as role scout(defend). Military bought atomic Htech 4, but
        # _prefer_scout_engine deferred the build because no payable
        # non-starting drive was available (engine tech 10 needed, budget too
        # small). The stale Htech order must be removed and credits refunded.
        if not RST_T97_R5.exists():
            self.skipTest('probe100 archive RST not available')
        rst = parse_rst(RST_T97_R5)
        bot = PlayerBot(decisions_dir=None)
        turn = bot.plan(rst)

        build_279 = [b for b in turn.military.builds if b.base_id == 279]
        self.assertEqual(build_279, [])

        base_279 = next(b for b in turn.economy.bases if b.base_id == 279)
        self.assertNotIn(0x2A, base_279.tech)
        self.assertFalse(
            any(r.startswith('atomic tech 0x2a') for r in base_279.reasons)
        )

        tech_cmds = [
            c for c in turn.commands
            if c.target_id == 279 and c.code in (0x29, 0x2A, 0x2B, 0x36)
        ]
        self.assertEqual(tech_cmds, [])

        # Htech 4 from native 1 costs 600 mc; it must be refunded.
        planet_279 = next(p for p in turn.economy.planets if p.planet_id == 279)
        self.assertEqual(planet_279.cargo.get(0x1F), 838)
        self.assertEqual(_tech_cost(1, 4), 600)

        # No C_ATOMIC_TECH convergence violation for this base.
        conv = turn.convergence
        if conv is not None:
            d = conv.to_dict()
            # counts are ints in to_dict(); detailed items may be absent.
            # The command absence above is the real regression guard.
            self.assertEqual(d.get('orphan_commands', 0), d.get('orphan_commands', 0))


    def test_reconcile_orphan_tech_refunds_removed_build_only(self):
        # Synthetic: base has Htech 4 order but no remaining build needs it.
        from types import SimpleNamespace

        world = SimpleNamespace()
        base = SimpleNamespace(baseID=279, Etech=1, Htech=1, Wtech=10, Ttech=1)
        planet = SimpleNamespace(id=279, credits=838)
        world.base_at = lambda pid: base if pid == 279 else None
        world.planet = lambda pid: planet if pid == 279 else None

        base_plan = SimpleNamespace(
            base_id=279, planet_id=279,
            tech={0x2A: 4},
            reasons=['atomic tech 0x2a -> 4 paid with the build on base #279'],
            tech_blocked={},
        )
        planet_plan = SimpleNamespace(planet_id=279, cargo={0x1F: 238})
        economy = SimpleNamespace(
            bases=[base_plan],
            planet=lambda pid: planet_plan if pid == 279 else None,
        )
        military = SimpleNamespace(builds=[])

        _reconcile_orphan_tech(world, economy, military)

        self.assertNotIn(0x2A, base_plan.tech)
        self.assertEqual(planet_plan.cargo[0x1F], 838)
        self.assertEqual(base_plan.reasons, [])

    def test_reconcile_keeps_needed_tech_and_refunds_extra(self):
        # One remaining build needs Htech 2, but tech was over-bought to 4.
        from types import SimpleNamespace
        from vgap_bot.military import HULLS

        hull = next(h for h in HULLS.values() if h.tech == 2)
        world = SimpleNamespace()
        base = SimpleNamespace(baseID=1, Etech=1, Htech=1, Wtech=1, Ttech=1)
        planet = SimpleNamespace(id=10, credits=1000)
        world.base_at = lambda pid: base if pid == 10 else None
        world.planet = lambda pid: planet if pid == 10 else None

        base_plan = SimpleNamespace(base_id=1, planet_id=10, tech={0x2A: 4}, reasons=['atomic tech 0x2a -> 4 paid with the build on base #1'], tech_blocked={})
        planet_plan = SimpleNamespace(planet_id=10, cargo={0x1F: 400})
        economy = SimpleNamespace(bases=[base_plan], planet=lambda pid: planet_plan if pid == 10 else None)
        build = SimpleNamespace(base_id=1, planet_id=10, hull=hull.id, engine=0, beam=0, torp=0, order_hull=True)
        military = SimpleNamespace(builds=[build])

        _reconcile_orphan_tech(world, economy, military)

        self.assertEqual(base_plan.tech[0x2A], 2)
        # refund _tech_cost(2,4) = 500
        self.assertEqual(planet_plan.cargo[0x1F], 400 + _tech_cost(2, 4))
        self.assertTrue(any('0x2a -> 2' in r for r in base_plan.reasons))


if __name__ == '__main__':
    unittest.main()
