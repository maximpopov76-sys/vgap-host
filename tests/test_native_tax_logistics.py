"""Native-tax policy and rich-native-colony logistics.

The probe ``17_dec_001_50t_early_romulus`` showed planet #7 (owner 1,
temp 11, natives 53k-89k, Ngov 8, NHAPPY 100) with ``Ntax=0`` for 41 turns
and only a few hundred colonists: the old native happiness formula ignored
the native government number, so the growth policy's +2 margin asked for a
zero tax, and the logistics loop stopped after the first 100-colonist
bootstrap.  These tests pin the PHost formula, the stable maximum
sustainable rate, the colonist saturation target and the recurring cargo
runs to such a credit centre.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vgap_bot import World
from vgap_bot.economy import (
    EconomySettings,
    MIN_TAXABLE_COLONIST_CLANS,
    choose_colonist_tax,
    choose_native_tax,
    native_happiness_delta,
    native_tax_colonist_need,
    native_tax_colonist_target,
    native_tax_due,
    native_tax_income,
    native_tax_income_potential,
)
from vgap_bot.expansion import (
    EARLY_PHASE_2,
    ExpansionSettings,
    early_colonisation_package,
    phase2_development_package,
    plan_expansion,
)
from vgap_bot.model import Base, Planet, RstFile, Ship
from vgap_bot.world import GameMap, WorldPlanet, WorldShip


def make_planet(pid: int = 1, owner: int = 0, **kwargs) -> WorldPlanet:
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("temp", 50)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    return WorldPlanet(planet=Planet(**kwargs))


def romulus_planet(**kwargs) -> WorldPlanet:
    """Planet #7 of the probe: rich silicoids, strong government."""
    values = dict(
        owner=1,
        temp=11,
        natives=57_000,
        nrace=9,
        Ngov=8,
        Nhappy=100,
        colonists=100,
        factories=111,
        mines=210,
        Ctax=0,
        Ntax=0,
        Chappy=100,
        supplies=200,
    )
    values.update(kwargs)
    return make_planet(7, **values)


def make_ship(ship_id: int = 10, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 1000)
    kwargs.setdefault("yShip", 1000)
    return Ship(**kwargs)


def make_world(
    planets=(),
    ships=(),
    *,
    player: int = 1,
    positions: dict[int, tuple[int, int]] | None = None,
) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=player,
        turn=1,
        rst=RstFile(),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={
            planet.id: planet.base
            for planet in planets
            if planet.base is not None
        },
        map=GameMap(planet_positions=positions or {}),
    )


class NativeTaxPolicyTests(unittest.TestCase):
    def test_rich_native_planet_gets_a_positive_tax(self):
        planet = romulus_planet()
        settings = EconomySettings(max_tax_step=100)
        tax = choose_native_tax(planet, settings)
        self.assertGreater(tax, 0)
        # User rule: the maximum rate with NHAPPY change >= 0.
        self.assertGreaterEqual(native_happiness_delta(planet, tax), 0)
        self.assertLess(native_happiness_delta(planet, tax + 1), 0)
        self.assertGreater(native_tax_income(planet, tax), 0)

    def test_government_number_raises_the_sustainable_tax(self):
        weak = romulus_planet(Ngov=1)
        strong = romulus_planet(Ngov=8)
        settings = EconomySettings(max_tax_step=100)
        self.assertGreater(
            choose_native_tax(strong, settings),
            choose_native_tax(weak, settings),
        )

    def test_avian_bonus_is_counted(self):
        avian = romulus_planet(nrace=4)
        other = romulus_planet(nrace=9)
        settings = EconomySettings(max_tax_step=100)
        self.assertGreaterEqual(
            choose_native_tax(avian, settings),
            choose_native_tax(other, settings),
        )

    def test_amorphous_natives_stay_untaxed(self):
        planet = romulus_planet(nrace=5)
        self.assertEqual(choose_native_tax(planet, EconomySettings()), 0)
        self.assertEqual(native_tax_colonist_target(planet), 0)
        self.assertEqual(native_tax_income_potential(planet), 0)

    def test_no_natives_stay_untaxed(self):
        planet = make_planet(2, owner=1, colonists=20_000)
        self.assertEqual(choose_native_tax(planet, EconomySettings()), 0)
        self.assertEqual(native_tax_income(planet, 5), 0)

    def test_colonist_tax_stays_zero_below_one_million(self):
        planet = romulus_planet()
        self.assertLess(planet.colonists, MIN_TAXABLE_COLONIST_CLANS)
        self.assertEqual(choose_colonist_tax(planet, EconomySettings()), 0)

    def test_explicit_native_tax_target_still_caps(self):
        planet = romulus_planet()
        capped = choose_native_tax(
            planet, EconomySettings(native_tax_target=2, max_tax_step=100)
        )
        self.assertLessEqual(capped, 2)
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=0)
            ),
            0,
        )

    def test_target_does_not_oscillate_when_structures_grow(self):
        # The probe raised the tax and dropped it again as factories and
        # mines grew.  The maximum sustainable rate is monotone in the
        # structures, so after a decrease it must not bounce back up.
        planet = romulus_planet(Ntax=0)
        settings = EconomySettings(max_tax_step=100)
        rates = []
        for extra in (0, 40, 120, 260):
            planet.planet.factories = 111 + extra
            planet.planet.mines = 210 + extra
            rate = choose_native_tax(planet, settings)
            rates.append(rate)
            planet.planet.Ntax = rate
        self.assertEqual(rates, sorted(rates, reverse=True))
        self.assertGreater(rates[0], 0)
        self.assertEqual(
            choose_native_tax(planet, settings), rates[-1]
        )

    def test_max_policy_keeps_its_negative_margin_above_happy_target(self):
        # The aggressive ``max`` playbook policy is an explicit override: it
        # may still aim one happiness point lower when happiness is safely
        # above the target, while growth/balanced never do.
        planet = romulus_planet(Nhappy=61)
        default = EconomySettings(tax_policy="max", max_tax_step=100)
        stricter = EconomySettings(
            tax_policy="max", max_tax_step=100, happy_target=62
        )
        self.assertGreater(
            choose_native_tax(planet, default),
            choose_native_tax(planet, stricter),
        )
        growth = EconomySettings(max_tax_step=100)
        tax = choose_native_tax(planet, growth)
        self.assertGreaterEqual(native_happiness_delta(planet, tax), 0)


class NativeTaxIncomeTests(unittest.TestCase):
    def test_due_matches_phost_formula(self):
        planet = make_planet(
            1, owner=1, colonists=1000, natives=10_000, nrace=2, Ngov=5
        )
        # Natives_due = Round(10000 * 5 * 10 / 5000) = 100.
        self.assertEqual(native_tax_due(planet, 10), 100)
        self.assertEqual(native_tax_income(planet, 10), 100)

    def test_income_grows_with_colonists_until_saturation(self):
        planet = romulus_planet(colonists=0)
        tax = choose_native_tax(
            planet, EconomySettings(max_tax_step=100)
        )
        due = native_tax_due(planet, tax)
        incomes = []
        for colonists in (0, 100, due // 2, due, due * 2):
            planet.planet.colonists = colonists
            incomes.append(native_tax_income(planet, tax))
        self.assertEqual(incomes, sorted(incomes))
        self.assertGreater(incomes[-1], incomes[0])
        self.assertEqual(incomes[3], incomes[4])
        self.assertEqual(
            incomes[3],
            native_tax_income_potential(planet, native_tax=tax),
        )

    def test_colonist_target_saturates_due_not_capacity(self):
        planet = romulus_planet()
        target = native_tax_colonist_target(planet)
        tax = choose_native_tax(planet, EconomySettings())
        self.assertEqual(target, native_tax_due(planet, tax))
        self.assertLess(target, planet.colonist_capacity)
        self.assertEqual(
            native_tax_colonist_need(planet), max(0, target - 100)
        )

    def test_colonist_target_is_bounded_by_capacity(self):
        # At temperature 0 the climate limit is only 300 clans; with a high
        # native tax the due amount is larger, so the target is the cap.
        planet = romulus_planet(temp=0)
        settings = EconomySettings(max_tax_step=100)
        self.assertEqual(planet.colonist_capacity, 300)
        self.assertGreater(
            native_tax_due(planet, choose_native_tax(planet, settings)),
            planet.colonist_capacity,
        )
        self.assertEqual(
            native_tax_colonist_target(planet, settings),
            planet.colonist_capacity,
        )

    def test_potential_uses_the_saturation_target(self):
        planet = romulus_planet()
        tax = choose_native_tax(planet, EconomySettings())
        now = native_tax_income(planet, tax)
        potential = native_tax_income_potential(planet)
        self.assertGreater(potential, now)

    def test_income_limit_is_shared(self):
        planet = romulus_planet()
        capped = native_tax_income_potential(planet, limit=50)
        self.assertLessEqual(capped, 50)


class Phase2CargoTests(unittest.TestCase):
    def test_native_credit_centre_gets_more_than_bootstrap(self):
        planet = romulus_planet(factories=0, mines=0, supplies=0)
        settings = ExpansionSettings(early_phase=EARLY_PHASE_2)
        package = early_colonisation_package(
            planet, settings, ship_cargo=1000
        )
        self.assertGreater(package.colonists, 100)
        self.assertGreater(package.supplies, 0)
        self.assertEqual(package.credits, 0)

    def test_repeated_runs_reach_the_native_target(self):
        planet = romulus_planet(factories=0, mines=0, supplies=0)
        settings = ExpansionSettings(early_phase=EARLY_PHASE_2)
        target = native_tax_colonist_target(planet)
        self.assertGreater(target, 100)
        delivered = 0
        for _ in range(30):
            package = phase2_development_package(
                planet, settings, ship_cargo=1000, colonists_available=1000
            )
            if package.colonists <= 0:
                break
            planet.planet.colonists += package.colonists
            delivered += package.colonists
        self.assertGreater(delivered, 100)
        self.assertGreaterEqual(planet.colonists, target)

    def test_phase2_never_loads_credits(self):
        for planet in (
            romulus_planet(),
            romulus_planet(factories=0, mines=0, supplies=0),
            make_planet(3, owner=1, temp=50),
        ):
            package = early_colonisation_package(
                planet,
                ExpansionSettings(early_phase=EARLY_PHASE_2),
                ship_cargo=1000,
            )
            self.assertEqual(package.credits, 0)


class RichNativeColonyLogisticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / ".mp_player-routes.json"
        self.home = make_planet(
            1,
            owner=1,
            colonists=5000,
            supplies=5000,
            credits=5000,
            temp=50,
        )
        self.home.position = (1000, 1000)
        self.home.base = Base(baseID=1, pNum=1)
        self.colony = romulus_planet()
        self.colony.position = (1050, 1000)
        self.freighter = make_ship(
            10, hull=16, xShip=1000, yShip=1000, eleN=80
        )
        self.world = make_world(
            [self.home, self.colony],
            [self.freighter],
            positions={1: (1000, 1000), 7: (1050, 1000)},
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_developed_native_colony_gets_recurring_colonist_loads(self):
        # The tax policy has already set a rate: the native tax target is the
        # saturation point of that rate, well above the 100 bootstrap.
        self.colony.planet.Ntax = 5
        plan = plan_expansion(
            self.world,
            settings=ExpansionSettings(early_phase=EARLY_PHASE_2),
            hull_cargo=lambda hull: 300,
            state_path=self.path,
        )
        self.assertEqual([route.planet_id for route in plan.logistics], [7])
        run = next(m for m in plan.missions if m.logistics)
        self.assertEqual(run.target_planet_id, 7)
        self.assertGreater(run.colonists, 100)
        self.assertEqual(run.credits, 0)

        # Deliver, return the freighter home, and repeat: the route must keep
        # sending colonist batches until the native tax saturates.
        target = native_tax_colonist_target(self.colony)
        plan.route_book.save(plan.state_path)
        delivered = 0
        for _ in range(20):
            mission = next(
                (m for m in plan.missions if m.logistics), None
            )
            if mission is not None:
                self.assertEqual(mission.credits, 0)
                self.colony.planet.colonists += mission.colonists
                delivered += mission.colonists
            if self.colony.colonists >= target:
                break
            self.freighter.xShip, self.freighter.yShip = 1050, 1000
            back = plan_expansion(
                self.world,
                settings=ExpansionSettings(early_phase=EARLY_PHASE_2),
                hull_cargo=lambda hull: 300,
                state_path=self.path,
            )
            self.assertTrue(back.recalls)
            self.freighter.xShip, self.freighter.yShip = 1000, 1000
            plan = plan_expansion(
                self.world,
                settings=ExpansionSettings(early_phase=EARLY_PHASE_2),
                hull_cargo=lambda hull: 300,
                state_path=self.path,
            )
        self.assertGreater(delivered, 100)
        self.assertGreaterEqual(self.colony.colonists, target)

    def test_phase2_bootstrap_mission_has_no_credits(self):
        self.colony.planet.factories = 0
        self.colony.planet.mines = 0
        self.colony.planet.supplies = 0
        self.colony.planet.credits = 0
        self.colony.planet.colonists = 10
        plan = plan_expansion(
            self.world,
            settings=ExpansionSettings(early_phase=EARLY_PHASE_2),
            hull_cargo=lambda hull: 1000,
            state_path=self.path,
        )
        run = next(
            m for m in plan.missions if m.target_planet_id == 7
        )
        self.assertEqual(run.credits, 0)
        self.assertGreater(run.colonists, 0)


if __name__ == "__main__":
    unittest.main()
