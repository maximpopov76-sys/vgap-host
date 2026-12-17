"""Focused tests for base defense / defence-post / fighter build fixes."""

import unittest

from vgap_bot.economy import plan_base, plan_economy, production_targets
from vgap_bot.model import Base, GeneralData, RstFile
from vgap_bot.trn import commands_from_rst

# Reuse synthetic helpers from the economy test module.
from tests.test_bot_economy import make_planet, make_world


class EconomyDefenseFixTests(unittest.TestCase):
    def test_no_threat_base_defense_none(self):
        planet = make_planet(colonists=5000, credits=5000, Dmined=1000)
        planet.base = Base(baseID=1, pNum=1, defense=10, Htech=10, Wtech=10, Ttech=10, Etech=10)
        world = make_world([planet])
        plan = plan_economy(world)
        self.assertEqual(len(plan.bases), 1)
        self.assertIsNone(plan.bases[0].defense)

    def test_immediate_threat_base_defense_raised(self):
        planet = make_planet(colonists=5000, credits=5000, Dmined=1000)
        planet.base = Base(baseID=1, pNum=1, defense=10, Htech=10, Wtech=10, Ttech=10, Etech=10)
        world = make_world([planet])
        plan = plan_economy(world, immediate_threat=True)
        self.assertIsNotNone(plan.bases[0].defense)
        self.assertGreater(plan.bases[0].defense, planet.base.defense)

    def test_defposts_unchanged_without_phase3_including_homeworld(self):
        planet = make_planet(Id=1, colonists=1000, factories=130, mines=228)
        world = make_world([planet])
        plan = plan_economy(world)
        self.assertEqual(plan.planet(1).defposts, planet.defposts)

    def test_phase3_non_home_defposts_target_allowed(self):
        home = make_planet(Id=1, colonists=10000)
        planet = make_planet(Id=2, colonists=1000, factories=130, mines=228, supplies=500, credits=1000)
        planet.base = Base(baseID=2, pNum=1)
        world = make_world([home, planet])
        plan = plan_economy(world, phase3=True)
        self.assertEqual(plan.planet(2).defposts, planet.defense_cap)

        # Direct production_targets call (non-home) also allows the target.
        factories, mines, defposts = production_targets(
            planet, value=100.0, settings=__import__("vgap_bot.economy", fromlist=["EconomySettings"]).EconomySettings(),
            phase3=True, homeworld=False,
        )
        self.assertEqual(defposts, planet.defense_cap)

    def test_homeworld_never_raises_defposts(self):
        home = make_planet(Id=1, colonists=10000, factories=130, mines=228)
        home.base = Base(baseID=1, pNum=1)
        colony = make_planet(Id=2, colonists=1000)
        world = make_world([home, colony])
        plan = plan_economy(world, phase3=True)
        self.assertEqual(plan.planet(1).defposts, home.defposts)

    def test_plan_base_no_threat_reason(self):
        planet = make_planet(colonists=5000, credits=5000, Dmined=1000)
        planet.base = Base(baseID=1, pNum=1, defense=10)
        bp = plan_base(planet, 2000.0, __import__("vgap_bot.economy", fromlist=["EconomySettings"]).EconomySettings())
        self.assertIsNone(bp.defense)
        self.assertIn("no immediate threat: keep base defense", bp.reasons)

    def test_trn_0x31_zero_for_one_fighter(self):
        rst = RstFile()
        rst.general = GeneralData(player=1)
        rst.bases = [Base(baseID=1, pNum=1, fighters=1)]
        cmds = commands_from_rst(rst)
        fighter_cmds = [c for c in cmds if c.code == 0x31]
        self.assertEqual(len(fighter_cmds), 1)
        self.assertEqual(fighter_cmds[0].params[0], 0)

    def test_trn_0x31_zero_for_sixty_fighters(self):
        rst = RstFile()
        rst.general = GeneralData(player=1)
        rst.bases = [Base(baseID=1, pNum=1, fighters=60)]
        cmds = commands_from_rst(rst)
        fighter_cmds = [c for c in cmds if c.code == 0x31]
        self.assertEqual(len(fighter_cmds), 1)
        self.assertEqual(fighter_cmds[0].params[0], 0)


if __name__ == "__main__":
    import unittest

    unittest.main()
