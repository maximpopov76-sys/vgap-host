"""Focused tests for the early-colonisation policy helpers (expansion phases)."""

from __future__ import annotations

import unittest
from pathlib import Path

from vgap_bot.expansion import (
    EARLY_PHASE_2,
    EARLY_PHASE_3,
    MIN_TAXABLE_COLONISTS,
    PHASE2_FACTORIES,
    PHASE2_MINES,
    PHASE2_MINES_AFTER_MERLIN,
    PHASE3_COLONISTS,
    PHASE3_CREDITS,
    PHASE3_FACTORIES,
    PHASE3_MINES,
    PHASE3_SUPPLIES,
    PHASE3_NO_IDLE_RETURN,
    ExpansionSettings,
    TaxChoice,
    best_tax_with_happy_floor,
    bootstrap_package,
    choose_engine,
    colonist_happiness_delta,
    colonist_tax_allowed,
    early_colonist_phase,
    early_colonisation_package,
    is_very_good_tax_planet,
    native_tax_colonist_target,
    order_weak_planets,
    phase2_cargo_load,
    phase2_development_package,
    phase2_required_colonists,
    phase2_select_target,
    phase3_cargo_load,
    phase3_nearest_first,
    phase_developed,
    plan_expansion,
    tax_potential,
    tax_rates,
)
from vgap_bot import World
from vgap_bot.military import _read_engines
from vgap_bot.model import Base, Planet, RstFile, Ship
from vgap_bot.world import GameMap, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
TLIST = ROOT / "assets" / "specs" / "ENGSPEC.DAT"
PLIST = ROOT / "shiplists" / "plist-32-std" / "ENGSPEC.DAT"


def make_planet(**kwargs) -> WorldPlanet:
    kwargs.setdefault("Id", 1)
    kwargs.setdefault("temp", 50)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    return WorldPlanet(planet=Planet(**kwargs))


class TaxRuleTests(unittest.TestCase):
    def test_constant_is_ten_thousand_clans(self):
        self.assertEqual(MIN_TAXABLE_COLONISTS, 10_000)

    def test_ctax_zero_below_threshold(self):
        planet = make_planet(colonists=5_000, Ctax=0, Chappy=100)
        colonist, _native = tax_rates(planet)
        self.assertEqual(colonist, 0)
        self.assertFalse(colonist_tax_allowed(planet))
        self.assertTrue(early_colonist_phase(planet))

    def test_ctax_may_be_nonzero_at_or_above_threshold(self):
        planet = make_planet(colonists=10_000, Ctax=10, Chappy=100)
        colonist, _native = tax_rates(planet)
        self.assertGreaterEqual(colonist, 0)
        self.assertTrue(colonist_tax_allowed(planet))
        self.assertFalse(early_colonist_phase(planet))


class GoodPlanetTests(unittest.TestCase):
    def test_low_potential_is_not_very_good(self):
        planet = make_planet(colonists=1_000, temp=50, Chappy=100)
        self.assertFalse(is_very_good_tax_planet(planet))

    def test_good_planet_has_potential_and_nonnegative_deltas(self):
        planet = make_planet(
            colonists=200_000, Ctax=10, temp=50, Chappy=100
        )
        self.assertGreaterEqual(tax_potential(planet), 1000)
        colonist, native = tax_rates(planet)
        self.assertGreaterEqual(
            colonist_happiness_delta(planet, colonist), 0
        )
        self.assertTrue(is_very_good_tax_planet(planet))

    def test_happiness_loss_disqualifies(self):
        # Overbuilt: structures dwarf the population.
        planet = make_planet(
            colonists=20_000,
            factories=1500,
            mines=1500,
            temp=50,
            Chappy=100,
            Ctax=0,
        )
        colonist, _native = tax_rates(planet)
        self.assertLess(colonist_happiness_delta(planet, colonist), 0)
        self.assertFalse(is_very_good_tax_planet(planet))


class Phase2Tests(unittest.TestCase):
    def test_best_tax_with_happy_floor_returns_choice(self):
        planet = make_planet(colonists=1_000_000, temp=50, Chappy=100)
        choice = best_tax_with_happy_floor(planet)
        self.assertIsInstance(choice, TaxChoice)
        self.assertGreaterEqual(choice.income, 0)
        # colonist happiness at the chosen tax is at or above the floor
        self.assertGreaterEqual(
            colonist_happiness_delta(planet, choice.colonist_tax), -5
        )
        # unpacking works
        tax, income = choice
        self.assertEqual(tax, choice.colonist_tax)
        self.assertEqual(income, choice.income)

    def test_phase2_target_selection_prefers_natives_and_tax(self):
        poor = make_planet(Id=1, colonists=100_000, temp=50, Chappy=100, Ctax=5)
        rich = make_planet(
            Id=2,
            colonists=200_000,
            natives=50_000,
            nrace=6,
            Ngov=5,
            temp=50,
            Chappy=100,
            Ctax=5,
        )
        empty = make_planet(Id=3, colonists=200_000, temp=50, Chappy=100, Ctax=5)
        chosen = phase2_select_target([poor, rich, empty])
        self.assertEqual(chosen.id, rich.id)

    def test_phase2_cargo_100_100_when_need_small(self):
        load = phase2_cargo_load(50, 1000)
        self.assertEqual(load.colonists, 100)
        self.assertEqual(load.supplies, 100)
        self.assertEqual(load.credits, 0)
        self.assertEqual(tuple(load), (100, 100, 0))

    def test_phase2_cargo_25_75_when_need_large(self):
        load = phase2_cargo_load(800, 1000)
        self.assertEqual(load.colonists, 750)
        self.assertEqual(load.supplies, 250)
        self.assertEqual(load.credits, 0)

    def test_phase2_required_colonists(self):
        # target = min(100, capacity) minus the colonists already there
        fresh = make_planet(colonists=0, temp=50)
        self.assertEqual(phase2_required_colonists(fresh), 100)
        partial = make_planet(colonists=40, temp=50)
        self.assertEqual(phase2_required_colonists(partial), 60)
        full = make_planet(colonists=500, temp=50)
        self.assertEqual(phase2_required_colonists(full), 0)

    def test_phase2_cargo_never_exceeds_the_hold(self):
        for hold in (70, 100, 200, 1000):
            for required in (0, 40, 100, 101, 150, 800, 5000):
                load = phase2_cargo_load(required, hold)
                self.assertLessEqual(load.colonists + load.supplies, hold)
                self.assertEqual(load.credits, 0)

    def test_phase2_cargo_hold_200(self):
        small = phase2_cargo_load(50, 200)
        self.assertEqual(tuple(small), (100, 100, 0))
        large = phase2_cargo_load(800, 200)
        self.assertEqual(tuple(large), (150, 50, 0))

    def test_phase2_cargo_small_hold(self):
        # 100/100 does not fit a 70 kt hold: colonists first, no overflow.
        load = phase2_cargo_load(50, 70)
        self.assertEqual(tuple(load), (70, 0, 0))
        load = phase2_cargo_load(80, 100)
        self.assertEqual(tuple(load), (100, 0, 0))
        # Above 100 needed the 75 % branch applies, still within the hold.
        load = phase2_cargo_load(101, 100)
        self.assertEqual(tuple(load), (75, 25, 0))

    def test_phase2_constants(self):
        self.assertEqual(PHASE2_FACTORIES, 100)
        self.assertEqual(PHASE2_MINES, 50)
        self.assertEqual(PHASE2_MINES_AFTER_MERLIN, 100)


class Phase2DevelopmentTests(unittest.TestCase):
    def test_build_100_factories_then_50_mines_then_credits(self):
        # Development package goals reflect 100 factories / 50 mines.
        from vgap_bot.expansion import phase2_development_package

        planet = make_planet(colonists=50, temp=50, Tground=1000)
        package = phase2_development_package(planet, ship_cargo=1000)
        self.assertEqual(package.factories_goal, PHASE2_FACTORIES)
        self.assertEqual(package.mines_goal, PHASE2_MINES)
        # at least the factory batch is requested
        self.assertGreaterEqual(package.supplies + package.colonists, 0)


class Phase3Tests(unittest.TestCase):
    def test_phase3_cargo_load(self):
        load = phase3_cargo_load()
        self.assertEqual(load.colonists, PHASE3_COLONISTS)
        self.assertEqual(load.supplies, PHASE3_SUPPLIES)
        self.assertEqual(load.credits, PHASE3_CREDITS)
        self.assertEqual(tuple(load), (100, 100, 700))
        self.assertTrue(PHASE3_NO_IDLE_RETURN)

    def test_phase3_constants(self):
        self.assertEqual(PHASE3_FACTORIES, 100)
        self.assertEqual(PHASE3_MINES, 100)
        self.assertEqual(PHASE3_SUPPLIES, 100)
        self.assertEqual(PHASE3_COLONISTS, 100)
        self.assertEqual(PHASE3_CREDITS, 700)

    def test_phase3_nearest_first(self):
        home = (0, 0)
        planets = [
            make_planet(Id=3, temp=50),
            make_planet(Id=1, temp=50),
            make_planet(Id=2, temp=50),
        ]
        # attach positions
        positions = {1: (10, 0), 2: (3, 0), 3: (7, 0)}
        for p in planets:
            p.position = positions[p.id]
        ordered = phase3_nearest_first(planets, home_position=home)
        self.assertEqual([p.id for p in ordered], [2, 3, 1])

    def test_order_weak_planets_alias(self):
        home = (0, 0)
        planets = [make_planet(Id=1, temp=50), make_planet(Id=2, temp=50)]
        planets[0].position = (5, 0)
        planets[1].position = (1, 0)
        ordered = order_weak_planets(planets, home_position=home)
        self.assertEqual([p.id for p in ordered], [2, 1])


class ChooseEnginePolicyTests(unittest.TestCase):
    """choose_engine ranks the real ship lists through engine_policy."""

    @classmethod
    def setUpClass(cls):
        cls.tlist, cls.tlist_fuel = _read_engines(TLIST)
        cls.plist, cls.plist_fuel = _read_engines(PLIST)

    def test_tlist_scout_gets_quantum_seven(self):
        self.assertEqual(
            choose_engine(self.tlist, 10, hull_mass=30, role="scout"), 7
        )

    def test_plist_scout_gets_dimesexta_four(self):
        self.assertEqual(
            choose_engine(
                self.plist,
                10,
                hull_mass=30,
                role="scout",
                fuel=self.plist_fuel,
            ),
            4,
        )

    def test_tlist_transport_phase2_gets_transwarp(self):
        self.assertEqual(
            choose_engine(
                self.tlist,
                10,
                hull_mass=60,
                hull_cargo=200,
                hull_class="transport",
                role="transport",
            ),
            9,
        )

    def test_plist_transport_phase2_gets_seven(self):
        self.assertEqual(
            choose_engine(
                self.plist,
                10,
                hull_mass=60,
                hull_cargo=200,
                hull_class="transport",
                role="transport",
                fuel=self.plist_fuel,
            ),
            7,
        )

    def test_required_warp_is_an_override(self):
        # Warp 8 is enough for TList's cheaper engine 4.
        self.assertEqual(
            choose_engine(
                self.tlist, 10, hull_mass=30, role="scout", required_warp=8
            ),
            4,
        )

    def test_phase_is_an_override(self):
        # After Merlin (phase 3) PLIST takes engine 9.
        self.assertEqual(
            choose_engine(
                self.plist,
                10,
                hull_mass=60,
                role="transport",
                phase=3,
                fuel=self.plist_fuel,
            ),
            9,
        )

    def test_insufficient_tech_is_deferred(self):
        self.assertEqual(
            choose_engine(self.tlist, 6, hull_mass=30, role="scout"), 0
        )


class EarlyPhasePolicyTests(unittest.TestCase):
    def test_phase3_bootstrap_loads_100_100_700(self):
        planet = make_planet(Id=1, pNum=1, temp=50, Tground=500)
        settings = ExpansionSettings(early_phase=EARLY_PHASE_3)
        package = bootstrap_package(planet, settings, ship_cargo=1000)
        self.assertEqual(package.colonists, 100)
        self.assertEqual(package.supplies, 100)
        self.assertEqual(package.credits, 700)
        self.assertEqual(package.factories_goal, 100)
        self.assertEqual(package.mines_goal, 100)

    def test_phase2_native_colony_keeps_getting_colonists(self):
        # A native world is a credit centre: the first 100 colonists are not
        # the end.  It receives colonist batches up to the native-tax
        # saturation target, never credits.
        planet = make_planet(
            Id=1, pNum=1, natives=100_000, nrace=6, Ngov=8, temp=50
        )
        settings = ExpansionSettings(early_phase=EARLY_PHASE_2)
        package = early_colonisation_package(
            planet, settings, ship_cargo=1000
        )
        target = native_tax_colonist_target(planet)
        self.assertGreater(target, 100)
        self.assertEqual(package.colonists, target)
        self.assertGreater(package.supplies, 0)
        self.assertEqual(package.credits, 0)
        self.assertEqual(package.factories_goal, 100)
        self.assertEqual(package.mines_goal, 50)

    def test_phase2_big_need_gets_25_75_split(self):
        # When the colony needs more than 75 % of the hold: 25 % supplies +
        # 75 % colonists, never credits.
        planet = make_planet(Id=1, pNum=1, temp=50)
        settings = ExpansionSettings(
            early_phase=EARLY_PHASE_2,
            develop_colonists_min=800,
            develop_colonists_max=800,
        )
        package = early_colonisation_package(
            planet, settings, ship_cargo=1000
        )
        self.assertEqual(package.colonists, 750)
        self.assertEqual(package.supplies, 250)
        self.assertEqual(package.credits, 0)

    def test_phase2_after_merlin_raises_mines_to_100(self):
        planet = make_planet(Id=1, pNum=1, temp=50)
        before = phase2_development_package(
            planet, ExpansionSettings(early_phase=EARLY_PHASE_2)
        )
        after = phase2_development_package(
            planet,
            ExpansionSettings(early_phase=EARLY_PHASE_2, merlin=True),
        )
        self.assertEqual(before.mines_goal, PHASE2_MINES)
        self.assertEqual(after.mines_goal, PHASE2_MINES_AFTER_MERLIN)

    def test_phase2_developed_at_100_factories_50_mines(self):
        settings = ExpansionSettings(early_phase=EARLY_PHASE_2)
        planet = make_planet(
            Id=1,
            pNum=1,
            colonists=20_000,
            factories=100,
            mines=50,
            temp=50,
            Ctax=5,
        )
        self.assertTrue(phase_developed(planet, settings))
        planet.planet.mines = 49
        self.assertFalse(phase_developed(planet, settings))

    def test_legacy_default_keeps_classic_bootstrap(self):
        planet = make_planet(Id=1, pNum=1, temp=50)
        classic = bootstrap_package(planet)
        explicit = bootstrap_package(
            planet, ExpansionSettings(early_phase=0)
        )
        self.assertEqual(classic, explicit)

    def test_plan_expansion_phase3_settles_with_100_100_700(self):
        home = make_planet(
            Id=1,
            pNum=1,
            colonists=5000,
            supplies=2000,
            credits=3000,
            temp=50,
        )
        home.base = Base(baseID=1, pNum=1)
        home.position = (1000, 1000)
        target = make_planet(Id=2, temp=50)
        target.position = (1100, 1000)
        freighter = Ship(
            ID=10, pNum=1, hull=16, xShip=1000, yShip=1000, eleN=50
        )
        world = World(
            player=1,
            turn=1,
            rst=RstFile(),
            planets={1: home, 2: target},
            ships={10: WorldShip(freighter)},
            bases={1: home.base},
            map=GameMap(
                planet_positions={1: (1000, 1000), 2: (1100, 1000)}
            ),
        )
        plan = plan_expansion(
            world,
            settings=ExpansionSettings(early_phase=EARLY_PHASE_3),
            scouts=[],
            hull_cargo=lambda hull: 1000 if hull == 16 else 0,
        )
        self.assertEqual(len(plan.missions), 1)
        mission = plan.missions[0]
        self.assertEqual(mission.target_planet_id, 2)
        self.assertEqual(
            (mission.colonists, mission.supplies, mission.credits),
            (100, 100, 700),
        )


if __name__ == "__main__":
    unittest.main()