"""Tests for the bot economy: planner units and a PHost sandbox run.

The sandbox is a fresh universe mastered in a temporary directory (see
``bot_sandbox``), so the test never reads a live game.  Player 1 plays ten
turns with :class:`vgap_bot.player.PlayerBot`, and the test checks that the
empire does not degrade: population and structures grow while the mineral
wealth is only ever consumed, never created.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_sandbox import FIZZ, prepare_sandbox  # noqa: E402

from vgap_bot import PlayerBot, World, parse_rst, read_trn, trn_from_rst, write_trn
from vgap_bot.economy import (
    CARGO_CREDITS,
    CARGO_D,
    CARGO_SUPPLIES,
    BASE_COST_CREDITS,
    DEFAULT_MAX_PLANETARY_INCOME,
    MIN_TAXABLE_COLONIST_CLANS,
    TAX_MARGIN_MAX_HAPPINESS,
    AlchemyGoal,
    EconomySettings,
    EconomyPlan,
    PlanetPlan,
    ShipPlan,
    build_cargo_plan,
    choose_base_sites,
    choose_colonist_tax,
    choose_colony_targets,
    choose_fallback_hull,
    choose_native_tax,
    colonist_tax_income,
    fleet_fuel_scarce,
    fleet_fuel_state,
    hisser_capacity,
    hisser_count,
    hisser_gain,
    max_planetary_income,
    native_tax_income,
    plan_base,
    plan_economy,
    plan_ships,
    planet_tax_income,
    planet_value,
    production_targets,
    read_max_planetary_income,
    tax_margin,
    _pay_for_builds,
    _tech_cost,
)
from vgap_bot.military import (
    ENGINES,
    HULLS,
    MISSION_GATHER_SUPPLIES,
    BuildCost,
    HullBuild,
    MilitaryPlan,
    MilitarySettings,
    is_terraformer,
    plan_military,
)
from vgap_bot.model import Base, Planet, RstFile, Ship, TrnCommand
from vgap_bot.player import (
    _PLANET_CARGO_CODES,
    TurnPlan,
    _defense_alternatives,
    _factory_alternatives,
    _fill_alchemy_hub,
    _merge_planet_cargo,
    _mine_alternatives,
    _prefer_scout_engine,
    _tax_alternatives,
    planet_commands,
    ship_commands,
    turn_summary,
)
from vgap_bot.world import (
    GameMap,
    WorldPlanet,
    WorldShip,
    climate_population_limit,
    max_defense,
    max_factories,
    max_mines,
)

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"
G1_RST = G1 / "player1.rst"


# ---------------------------------------------------------------------------
# Synthetic helpers
# ---------------------------------------------------------------------------
def make_planet(**kwargs) -> WorldPlanet:
    kwargs.setdefault("pNum", 1)
    kwargs.setdefault("Id", 1)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    kwargs.setdefault("temp", 50)
    return WorldPlanet(planet=Planet(**kwargs))


def make_world(planets=(), ships=(), targets=None) -> World:
    planets = list(planets)
    ships = list(ships)
    return World(
        player=1,
        turn=1,
        rst=RstFile(),
        planets={p.id: p for p in planets},
        ships={s.ID: WorldShip(s) for s in ships},
        map=GameMap(target_positions=targets or {}),
    )


def make_ship(ship_id: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", 1)
    return Ship(**kwargs)


# ---------------------------------------------------------------------------
# Fleet fuel audit
# ---------------------------------------------------------------------------
class FleetFuelTests(unittest.TestCase):
    def test_dry_share_marks_a_fleet_fuel_starved(self):
        ships = [make_ship(1, eleN=0), make_ship(2, eleN=0)] + [
            make_ship(ship_id, eleN=100) for ship_id in range(3, 6)
        ]
        world = make_world(ships=ships)
        self.assertEqual(fleet_fuel_state(world), (2, 5))
        self.assertTrue(fleet_fuel_scarce(world))

    def test_small_or_fuelled_fleets_are_not_starved(self):
        # A single dry starting scout is not a reason to stop building.
        self.assertFalse(
            fleet_fuel_scarce(
                make_world(ships=[make_ship(1, eleN=0)])
            )
        )
        # One dry ship is normal even in a bigger fleet.
        ships = [make_ship(1, eleN=0)] + [
            make_ship(ship_id, eleN=100) for ship_id in range(2, 7)
        ]
        self.assertFalse(fleet_fuel_scarce(make_world(ships=ships)))
        # An all-dry fleet is scarce again.
        self.assertTrue(
            fleet_fuel_scarce(
                make_world(
                    ships=[
                        make_ship(ship_id, eleN=0) for ship_id in range(1, 5)
                    ]
                )
            )
        )


# ---------------------------------------------------------------------------
# Growth limits
# ---------------------------------------------------------------------------
class GrowthLimitTests(unittest.TestCase):
    def test_structure_caps_small_colonies(self):
        self.assertEqual(max_factories(50), 50)
        self.assertEqual(max_mines(50), 50)
        self.assertEqual(max_defense(50), 50)

    def test_structure_caps_large_colonies(self):
        # PHost: F = 100+sqrt(C-100), M = 200+sqrt(C-200), DP = 50+sqrt(C-50)
        self.assertEqual(max_factories(10000), 199)
        self.assertEqual(max_mines(10000), 298)
        self.assertEqual(max_defense(10000), 149)

    def test_caps_never_negative(self):
        for value in (-100, 0, 1):
            self.assertGreaterEqual(max_factories(value), 0)
            self.assertGreaterEqual(max_mines(value), 0)
            self.assertGreaterEqual(max_defense(value), 0)

    def test_climate_limit_curve(self):
        peak = climate_population_limit(50)
        self.assertEqual(peak, 10_000_000)
        self.assertEqual(climate_population_limit(0), 300)
        self.assertEqual(climate_population_limit(100), 100)
        self.assertGreater(climate_population_limit(30), climate_population_limit(5))
        self.assertGreater(climate_population_limit(50), climate_population_limit(90))


# ---------------------------------------------------------------------------
# Taxes
# ---------------------------------------------------------------------------
class TaxPolicyTests(unittest.TestCase):
    def test_happy_colony_gets_tax_raised(self):
        planet = make_planet(colonists=20000, Ctax=0, Chappy=100)
        self.assertGreater(choose_colonist_tax(planet, EconomySettings()), 0)

    def test_sad_colony_gets_tax_lowered(self):
        planet = make_planet(colonists=20000, Ctax=50, Chappy=30)
        self.assertLessEqual(choose_colonist_tax(planet, EconomySettings()), 40)

    def test_tax_raise_is_gradual(self):
        planet = make_planet(colonists=20000, Ctax=0, Chappy=100)
        settings = EconomySettings(max_tax_step=3)
        self.assertLessEqual(choose_colonist_tax(planet, settings), 3)

    def test_tiny_colony_is_not_taxed(self):
        planet = make_planet(colonists=10, Ctax=20)
        self.assertEqual(choose_colonist_tax(planet, EconomySettings()), 0)

    def test_native_tax_has_no_population_threshold(self):
        # The one-million threshold belongs to the colonists only.  Natives
        # are taxed by the happiness balance of the PHost formula, however
        # small the population (user rule: no artificial native threshold).
        settings = EconomySettings()
        planet = make_planet(natives=50, nrace=2, Ntax=0, Nhappy=100)
        self.assertGreater(choose_native_tax(planet, settings), 0)
        # The colonist threshold itself is unchanged.
        tiny = make_planet(colonists=50, Ctax=0, Chappy=100)
        self.assertEqual(choose_colonist_tax(tiny, settings), 0)

    def test_tax_starts_only_at_one_million_colonists(self):
        # The RST stores clans and one clan is 100 colonists: the threshold
        # is 10,000 clans.  Below it the tax stays 0 for maximum growth.
        settings = EconomySettings()
        below = make_planet(
            colonists=MIN_TAXABLE_COLONIST_CLANS - 1, Ctax=0, Chappy=100
        )
        at = make_planet(
            colonists=MIN_TAXABLE_COLONIST_CLANS, Ctax=0, Chappy=100
        )
        self.assertEqual(choose_colonist_tax(below, settings), 0)
        self.assertGreater(choose_colonist_tax(at, settings), 0)

    def test_amorphous_natives_are_not_taxed(self):
        planet = make_planet(natives=5000, nrace=5, Ntax=0)
        self.assertEqual(choose_native_tax(planet, EconomySettings()), 0)

    def test_natives_are_taxed(self):
        planet = make_planet(natives=5000, nrace=2, Ntax=0, Nhappy=100)
        self.assertGreater(choose_native_tax(planet, EconomySettings()), 0)

    def test_max_policy_margin_is_negative_only_above_60(self):
        # Happiness > 60 is the only place where a one point drop is safe:
        # at 60 or below the max policy aims for a flat change instead.
        self.assertEqual(tax_margin("max", 60), 0.0)
        self.assertEqual(tax_margin("max", 61), -1.0)
        self.assertEqual(tax_margin("growth", 10), 2.0)
        self.assertEqual(tax_margin("balanced", 100), 0.0)

    def test_max_policy_taxes_harder_only_when_happiness_allows_it(self):
        settings = EconomySettings(tax_policy="max", max_tax_step=100)
        calm = make_planet(colonists=10000, Chappy=80)
        strained = make_planet(colonists=10000, Chappy=50)
        self.assertGreater(
            choose_colonist_tax(calm, settings),
            choose_colonist_tax(strained, settings),
        )

    def test_colonist_tax_target_is_ignored_above_the_threshold(self):
        # A/B 07 (R5): PB-GEN-ECO-003 is scoped to planet_population < 1M.
        # Its target must never zero the tax of a large colony.
        planet = make_planet(colonists=20000, Ctax=0, Chappy=100)
        base = choose_colonist_tax(planet, EconomySettings())
        self.assertGreater(base, 0)
        for target in (None, 0, 1, 100):
            self.assertEqual(
                choose_colonist_tax(
                    planet, EconomySettings(colonist_tax_target=target)
                ),
                base,
                target,
            )

    def test_colonist_tax_target_threshold_boundary(self):
        # Exactly one million colonists (10,000 clans) is above the guard:
        # only strictly smaller colonies are covered by the target.
        at_threshold = make_planet(
            colonists=MIN_TAXABLE_COLONIST_CLANS, Ctax=0, Chappy=100
        )
        below = make_planet(
            colonists=MIN_TAXABLE_COLONIST_CLANS - 1, Ctax=20, Chappy=100
        )
        base = choose_colonist_tax(at_threshold, EconomySettings())
        self.assertGreater(base, 0)
        self.assertEqual(
            choose_colonist_tax(
                at_threshold, EconomySettings(colonist_tax_target=0)
            ),
            base,
        )
        for target in (None, 0, 6, 100):
            self.assertEqual(
                choose_colonist_tax(
                    below, EconomySettings(colonist_tax_target=target)
                ),
                0,
                target,
            )

    def test_native_tax_target_caps_but_never_raises(self):
        planet = make_planet(natives=5000, nrace=2, Ntax=0, Nhappy=100)
        base = choose_native_tax(planet, EconomySettings())
        self.assertGreater(base, 0)
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=None)
            ),
            base,
        )
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=0)
            ),
            0,
        )
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=1)
            ),
            min(base, 1),
        )
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=100)
            ),
            base,
        )

    def test_native_tax_target_keeps_exemptions_and_income_cap(self):
        # No natives and amorphous natives are decided before the cap.
        empty = make_planet(colonists=20000)
        amorphous = make_planet(natives=5000, nrace=5, Ntax=0, Nhappy=100)
        for target in (0, 6, 100):
            settings = EconomySettings(native_tax_target=target)
            self.assertEqual(choose_native_tax(empty, settings), 0)
            self.assertEqual(choose_native_tax(amorphous, settings), 0)
        # MaxPlanetaryIncome still lowers the rate first; the cap only
        # lowers it further, never raises it.
        rich = make_planet(natives=500_000, nrace=2, Ntax=0, Nhappy=100)
        income_capped = choose_native_tax(rich, EconomySettings(), limit=100)
        capped = choose_native_tax(
            rich, EconomySettings(native_tax_target=6), limit=100
        )
        self.assertLessEqual(capped, 6)
        self.assertLessEqual(capped, income_capped)

    def test_native_tax_target_boundary_is_inclusive(self):
        planet = make_planet(natives=5000, nrace=2, Ntax=0, Nhappy=100)
        base = choose_native_tax(planet, EconomySettings())
        self.assertGreater(base, 1)
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=base)
            ),
            base,
        )
        self.assertEqual(
            choose_native_tax(
                planet, EconomySettings(native_tax_target=base - 1)
            ),
            base - 1,
        )

    def test_tax_target_does_not_bypass_the_population_threshold(self):
        tiny = make_planet(colonists=10, Ctax=20)
        self.assertEqual(
            choose_colonist_tax(
                tiny, EconomySettings(colonist_tax_target=100)
            ),
            0,
        )

    def test_plan_economy_uses_tax_targets(self):
        planet = make_planet(
            Id=5,
            colonists=20000,
            Ctax=0,
            Chappy=100,
            natives=5000,
            nrace=2,
            Ntax=0,
            Nhappy=100,
        )
        world = make_world([planet])
        default = plan_economy(world).planet(5)
        targeted = plan_economy(
            world,
            EconomySettings(colonist_tax_target=0, native_tax_target=1),
        ).planet(5)
        # The colonist target is a small-colony guard: a >1M colony keeps
        # its tax.  The native target is a real cap.
        self.assertEqual(targeted.colonist_tax, default.colonist_tax)
        self.assertGreater(default.colonist_tax, 0)
        self.assertLessEqual(targeted.native_tax, 1)
        self.assertGreater(default.native_tax, 0)


class TaxReasonTests(unittest.TestCase):
    def test_positive_delta_is_not_reported_as_negative(self):
        # At tax 3 the predicted change is still positive (+6.6): the
        # alternative may not print "(< 0)" or claim a happiness loss.
        planet = make_planet(colonists=10000, Ctax=3, Chappy=80)
        why = _tax_alternatives(planet, 2, 3, policy="growth")[0]["why_not"]
        self.assertNotIn("(< 0)", why)
        self.assertNotIn("losing happiness", why)
        self.assertIn("growth margin", why)

    def test_negative_delta_states_the_expected_loss(self):
        planet = make_planet(colonists=10000, Ctax=50, Chappy=80)
        why = _tax_alternatives(planet, 40, 50, policy="max")[0]["why_not"]
        self.assertIn("losing happiness", why)
        self.assertIn("max margin -1.0", why)
        self.assertIn("expected -31.0", why)

    def test_max_margin_is_neutral_at_low_happiness(self):
        planet = make_planet(colonists=10000, Ctax=50, Chappy=40)
        why = _tax_alternatives(planet, 40, 50, policy="max")[0]["why_not"]
        self.assertIn("max margin +0.0", why)


def colonist_income(planet: WorldPlanet, tax: int) -> int:
    """PHost colonist tax income in MC (TAX_RATE 100%)."""
    if tax <= 0 or planet.happiness < 30:
        return 0
    return (planet.colonists * tax * 5 + 2500) // 5000


class HisserTaxTests(unittest.TestCase):
    """Expert rule E6: every fuelled Hissssss ship allows +5 tax."""

    def test_one_hisser_adds_five(self):
        planet = make_planet(colonists=20000, Ctax=0, Chappy=100)
        settings = EconomySettings()
        base = choose_colonist_tax(planet, settings)
        self.assertEqual(choose_colonist_tax(planet, settings, 1), base + 5)

    def test_two_hissers_add_ten(self):
        planet = make_planet(colonists=20000, Ctax=0, Chappy=100)
        settings = EconomySettings()
        base = choose_colonist_tax(planet, settings)
        self.assertEqual(choose_colonist_tax(planet, settings, 2), base + 10)

    def test_native_tax_also_benefits(self):
        planet = make_planet(natives=5000, nrace=2, Ntax=0, Nhappy=100)
        settings = EconomySettings()
        base = choose_native_tax(planet, settings)
        self.assertEqual(choose_native_tax(planet, settings, 1), base + 5)
        self.assertEqual(choose_native_tax(planet, settings, 2), base + 10)

    def test_hisser_planet_keeps_paying_income(self):
        # A million colonists make the base formula so pessimistic that it
        # would set the tax to zero; a hisser must keep the planet earning.
        planet = make_planet(
            Id=5, colonists=1_000_000, Ctax=0, Chappy=100
        )
        self.assertEqual(choose_colonist_tax(planet, EconomySettings()), 0)
        tax = choose_colonist_tax(planet, EconomySettings(), 1)
        self.assertGreater(tax, 0)
        self.assertGreater(colonist_income(planet, tax), 0)

    def test_many_hissers_do_not_wreck_happiness(self):
        # Happiness is capped at 100 before tax, so a naive +5*H would allow
        # tax 100 and leave CHAPPY below 30, where no tax is collected.
        planet = make_planet(
            Id=5, colonists=1_000_000, Ctax=0, Chappy=100
        )
        tax = choose_colonist_tax(planet, EconomySettings(), 50)
        self.assertGreater(tax, 0)
        self.assertLess(tax, 100)
        # Base happiness change at a million colonists is 0; the projected
        # happiness after tax must stay above PHost's income threshold.
        self.assertGreaterEqual(100 - tax * 0.8, 40)
        self.assertGreater(colonist_income(planet, tax), 0)

    def test_no_hissers_keeps_the_old_behaviour(self):
        planet = make_planet(colonists=1000, Ctax=0, Chappy=100)
        world = make_world([planet])
        plan = plan_economy(world)
        self.assertEqual(
            plan.planet(planet.id).colonist_tax,
            choose_colonist_tax(planet, EconomySettings()),
        )

    def test_fuelled_hissers_over_the_planet_are_counted(self):
        planet = make_planet(Id=5, colonists=20000, Ctax=0, Chappy=100)
        hiss = Ship(
            ID=1, pNum=1, mission=9, eleN=10, xShip=100, yShip=100
        )
        world = make_world([planet], [hiss], targets={5: (100, 100)})
        self.assertEqual(hisser_count(world, planet), 1)
        plan = plan_economy(world)
        self.assertEqual(
            plan.planet(5).colonist_tax,
            choose_colonist_tax(planet, EconomySettings()) + 5,
        )

    def test_dry_or_unrelated_ships_do_not_count(self):
        planet = make_planet(Id=5, colonists=1000)
        dry = Ship(ID=1, pNum=1, mission=9, eleN=0, xShip=100, yShip=100)
        other = Ship(ID=2, pNum=1, mission=4, eleN=90, xShip=100, yShip=100)
        elsewhere = Ship(
            ID=3, pNum=1, mission=9, eleN=90, xShip=200, yShip=200
        )
        world = make_world(
            [planet], [dry, other, elsewhere], targets={5: (100, 100)}
        )
        self.assertEqual(hisser_count(world, planet), 0)
        self.assertEqual(
            plan_economy(world).planet(5).colonist_tax,
            choose_colonist_tax(planet, EconomySettings()),
        )


# ---------------------------------------------------------------------------
# Income cap (E8)
# ---------------------------------------------------------------------------
class IncomeCapTests(unittest.TestCase):
    def test_pconfig_value_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pconfig.src"
            path.write_text(
                "# comment\n  MaxPlanetaryIncome = 7000\n", encoding="latin1"
            )
            self.assertEqual(read_max_planetary_income(path), 7000)
            self.assertEqual(max_planetary_income(tmp), 7000)
            self.assertEqual(max_planetary_income(path), 7000)

    def test_arrayized_value_uses_the_player_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pconfig.src"
            path.write_text(
                "  MaxPlanetaryIncome = 7000,9000\n", encoding="latin1"
            )
            self.assertEqual(read_max_planetary_income(path), 7000)
            self.assertEqual(
                read_max_planetary_income(path, player=2), 9000
            )
            self.assertEqual(max_planetary_income(tmp, player=2), 9000)
            # A player beyond the array falls back to the first entry.
            self.assertEqual(
                read_max_planetary_income(path, player=5), 7000
            )

    def test_missing_key_uses_the_phost_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pconfig.src"
            path.write_text("  ShipLimit = 500\n", encoding="latin1")
            self.assertIsNone(read_max_planetary_income(path))
            self.assertEqual(
                max_planetary_income(tmp), DEFAULT_MAX_PLANETARY_INCOME
            )

    def test_g1_game_has_no_key_so_default_5000_applies(self):
        # G1's pconfig.src does not set MaxPlanetaryIncome; host.log warns
        # and PHost uses 5000.  The 8000 in assets/phost/pconfig.src is the
        # PLIST 3.2 ship-list setting, not the game's configuration.
        if not (G1 / "pconfig.src").exists():
            self.skipTest("G1 game not available")
        self.assertIsNone(
            read_max_planetary_income(G1 / "pconfig.src")
        )
        self.assertEqual(max_planetary_income(G1), 5000)

    def test_income_formula_matches_phost(self):
        planet = make_planet(colonists=1000)
        self.assertEqual(colonist_tax_income(planet, 5), 5)
        self.assertEqual(colonist_tax_income(planet, 0), 0)
        natives = make_planet(
            colonists=1000, natives=10000, nrace=2, Ngov=5
        )
        # Natives_due = Round(10000*5*10/5000) = 100 -> 100 MC.
        self.assertEqual(native_tax_income(natives, 10), 100)
        self.assertEqual(
            planet_tax_income(planet, 5, 10), 5 + native_tax_income(
                planet, 10
            )
        )

    def test_tax_is_capped_at_max_income(self):
        planet = make_planet(colonists=1_000_000, Ctax=0, Chappy=100)
        settings = EconomySettings()
        uncapped = choose_colonist_tax(planet, settings, 20)
        capped = choose_colonist_tax(planet, settings, 20, limit=5000)
        self.assertLess(capped, uncapped)
        self.assertEqual(colonist_tax_income(planet, capped), 5000)

    def test_more_hissers_do_not_raise_a_capped_tax(self):
        # More hissers must not raise the tax once the income is capped:
        # that would only cost happiness.
        planet = make_planet(colonists=1_000_000, Chappy=100)
        settings = EconomySettings()
        taxes = {
            choose_colonist_tax(planet, settings, h, limit=5000)
            for h in range(1, 10)
        }
        self.assertEqual(len(taxes), 1)
        self.assertEqual(taxes.pop(), 5)

    def test_native_tax_shares_the_planet_cap(self):
        planet = make_planet(
            colonists=500_000,
            natives=100_000,
            nrace=2,
            Ngov=5,
            Chappy=100,
            Nhappy=100,
        )
        settings = EconomySettings()
        colonist = 9  # 4500 MC, leaves room under the 5000 cap
        uncapped = choose_native_tax(planet, settings, 2)
        native = choose_native_tax(
            planet, settings, 2, limit=5000, colonist_tax=colonist
        )
        self.assertLess(native, uncapped)
        self.assertEqual(
            planet_tax_income(planet, colonist, native), 5000
        )
        self.assertEqual(
            planet_tax_income(planet, colonist, native, limit=5000), 5000
        )

    def test_native_tax_is_zero_when_colonists_fill_the_cap(self):
        planet = make_planet(
            colonists=1_000_000,
            natives=100_000,
            nrace=2,
            Ngov=5,
            Chappy=100,
            Nhappy=100,
        )
        settings = EconomySettings()
        # A colonist rate of 9 already makes 9000 MC on a million clans, so
        # the shared 5000 MC cap leaves no room for the native tax.  (The
        # old test used the colonist rate the policy picked -- 0 for a
        # million colonists -- and expected natives to be zeroed by the old
        # government-less native formula; with the PHost government term the
        # natives do earn 300 MC, so the cap has to be filled honestly.)
        colonist = 9
        self.assertGreaterEqual(colonist_tax_income(planet, colonist), 5000)
        native = choose_native_tax(
            planet, settings, limit=5000, colonist_tax=colonist
        )
        self.assertEqual(native, 0)

    def test_hisser_gain_drops_to_zero_at_the_cap(self):
        planet = make_planet(colonists=1_000_000, Chappy=50)
        self.assertGreater(hisser_gain(planet, 0, limit=5000), 0)
        self.assertEqual(hisser_gain(planet, 1, limit=5000), 0)
        self.assertEqual(hisser_capacity(planet, 1, limit=5000), 0)

    def test_hisser_gain_stays_positive_below_the_cap(self):
        planet = make_planet(colonists=20000, Chappy=90)
        self.assertGreater(hisser_gain(planet, 0, limit=5000), 0)
        self.assertGreater(hisser_capacity(planet, 0, limit=5000), 0)


class ProductionTests(unittest.TestCase):
    def test_factories_come_first(self):
        planet = make_planet(colonists=1000)
        factories, mines, defposts = production_targets(
            planet, value=100.0, settings=EconomySettings()
        )
        self.assertEqual(factories, planet.factory_cap)
        self.assertEqual(mines, planet.mines)
        self.assertEqual(defposts, planet.defposts)

    def test_mines_come_after_factories(self):
        planet = make_planet(colonists=1000, factories=130)
        factories, mines, defposts = production_targets(
            planet, value=100.0, settings=EconomySettings()
        )
        self.assertEqual(factories, planet.factory_cap)
        self.assertEqual(mines, planet.mine_cap)
        self.assertEqual(defposts, planet.defposts)

    def test_defense_comes_last(self):
        planet = make_planet(colonists=1000, factories=130, mines=228)
        planet.base = Base(baseID=1, pNum=1)
        factories, mines, defposts = production_targets(
            planet, value=100.0, settings=EconomySettings(), phase3=True
        )
        self.assertEqual((factories, mines), (130, 228))
        self.assertEqual(defposts, planet.defense_cap)

    def test_cheap_planet_keeps_defense_low(self):
        planet = make_planet(colonists=5000, factories=207, mines=270)
        factories, mines, defposts = production_targets(
            planet, value=0.0, settings=EconomySettings()
        )
        self.assertLessEqual(defposts, max(50, planet.defposts))


class DefenseModeTests(unittest.TestCase):
    """Stage 4C: per-planet ``defense.dp_mode`` object target."""

    @staticmethod
    def defense_phase_planet(**kwargs) -> WorldPlanet:
        return make_planet(
            Id=17, colonists=1000, factories=130, mines=228, **kwargs
        )

    def test_empty_mapping_keeps_the_classic_targets(self):
        planet = self.defense_phase_planet()
        classic = production_targets(
            planet, value=100.0, settings=EconomySettings()
        )
        empty = production_targets(
            planet, value=100.0, settings=EconomySettings(planet_dp_mode={})
        )
        other_planet = production_targets(
            planet,
            value=100.0,
            settings=EconomySettings(planet_dp_mode={999: "max"}),
        )
        self.assertEqual(classic, empty)
        self.assertEqual(classic, other_planet)

    def test_max_builds_to_the_cap_in_the_defense_phase(self):
        planet = self.defense_phase_planet()
        classic = production_targets(
            planet, value=0.0, settings=EconomySettings(), phase3=True
        )
        capped = production_targets(
            planet,
            value=0.0,
            settings=EconomySettings(planet_dp_mode={17: "max"}),
            phase3=True,
        )
        # Below the value threshold the classic rule keeps 50 posts; the
        # mode bypasses that gating and asks for the whole cap.
        self.assertEqual(classic[2], min(planet.defense_cap, max(0, 50)))
        self.assertEqual(capped[2], planet.defense_cap)
        self.assertEqual(classic[:2], capped[:2])

    def test_max_does_not_jump_before_the_defense_phase(self):
        planet = make_planet(Id=17, colonists=1000)
        classic = production_targets(
            planet, value=0.0, settings=EconomySettings(), phase3=True
        )
        capped = production_targets(
            planet,
            value=0.0,
            settings=EconomySettings(planet_dp_mode={17: "max"}),
            phase3=True,
        )
        self.assertEqual(classic, capped)

    def test_minimum_keeps_one_post(self):
        growing = make_planet(Id=17, colonists=1000)
        self.assertEqual(
            production_targets(
                growing, value=0.0, settings=EconomySettings(), phase3=True
            )[2],
            0,
        )
        self.assertEqual(
            production_targets(
                growing,
                value=0.0,
                settings=EconomySettings(planet_dp_mode={17: "minimum"}),
                phase3=True,
            )[2],
            1,
        )
        # Never lowers the classic target and never exceeds the cap.
        done = self.defense_phase_planet()
        classic = production_targets(
            done, value=0.0, settings=EconomySettings(), phase3=True
        )
        minimum = production_targets(
            done,
            value=0.0,
            settings=EconomySettings(planet_dp_mode={17: "minimum"}),
            phase3=True,
        )
        self.assertEqual(minimum[2], classic[2])
        # No population means no defense cap: no post is requested.
        empty = make_planet(Id=18, colonists=0)
        self.assertEqual(
            production_targets(
                empty,
                value=0.0,
                settings=EconomySettings(planet_dp_mode={18: "minimum"}),
            )[2],
            0,
        )

    def test_breakpoints_is_ignored(self):
        planet = self.defense_phase_planet()
        classic = production_targets(
            planet, value=0.0, settings=EconomySettings()
        )
        breakpoints = production_targets(
            planet,
            value=0.0,
            settings=EconomySettings(planet_dp_mode={17: "breakpoints"}),
        )
        self.assertEqual(classic, breakpoints)

    def test_settings_are_not_mutated(self):
        settings = EconomySettings(planet_dp_mode={17: "max"})
        production_targets(
            self.defense_phase_planet(), value=0.0, settings=settings
        )
        self.assertEqual(settings.planet_dp_mode, {17: "max"})

    def test_plan_economy_uses_the_mode(self):
        # Small world below the value threshold: the classic rule asks for
        # 50 posts, the max mode for the whole cap.  The stores pay for both.
        home = make_planet(Id=1, colonists=10000)
        planet = make_planet(
            Id=17,
            colonists=500,
            factories=120,
            mines=217,
            supplies=500,
            credits=1000,
        )
        world = make_world([home, planet])
        classic = plan_economy(world, EconomySettings(), immediate_threat=True, phase3=True).planet(17)
        capped = plan_economy(
            world, EconomySettings(planet_dp_mode={17: "max"}), immediate_threat=True, phase3=True
        ).planet(17)
        self.assertEqual(classic.defposts, 50)
        self.assertEqual(capped.defposts, planet.defense_cap)
        self.assertGreater(capped.defposts, classic.defposts)


class ColonyProductionTests(unittest.TestCase):
    """A delivered wave-2 package turns into structures on the next turns."""

    def test_delivered_supplies_and_credits_build_factories_then_mines(self):
        colony = make_planet(
            Id=1,
            colonists=100,
            supplies=100,
            credits=700,
            factories=0,
            mines=0,
            temp=50,
        )
        world = make_world([colony])
        plan = plan_economy(world)
        pp = plan.planet(1)
        self.assertIsNotNone(pp)
        # 100 factories eat the 100 supplies and 300 mc.
        self.assertEqual(pp.factories, 100)
        self.assertEqual(pp.mines, 0)
        self.assertEqual(pp.cargo[CARGO_SUPPLIES], 0)
        self.assertEqual(pp.cargo[CARGO_CREDITS], 400)

        # Next turn the factories make 100 supplies; the 400 mc left pay
        # for the 100 mines.
        colony.planet.factories = 100
        colony.planet.supplies = 100
        colony.planet.credits = 400
        plan = plan_economy(world)
        pp = plan.planet(1)
        self.assertEqual(pp.factories, 100)
        self.assertEqual(pp.mines, 100)
        self.assertEqual(pp.cargo[CARGO_SUPPLIES], 0)
        self.assertEqual(pp.cargo[CARGO_CREDITS], 0)

    def test_no_orders_without_the_delivered_package(self):
        colony = make_planet(
            Id=1, colonists=100, supplies=0, credits=0, factories=0, mines=0
        )
        plan = plan_economy(make_world([colony]))
        pp = plan.planet(1)
        self.assertEqual((pp.factories, pp.mines), (0, 0))


class ProductionAlternativeTests(unittest.TestCase):
    def test_factory_reason_names_resources_only_when_short(self):
        rich = make_planet(
            colonists=1000, factories=10, supplies=505, credits=10120
        )
        why = _factory_alternatives(rich, 10)[0]["why_not"]
        self.assertNotIn("short", why)
        self.assertNotIn("below a further", why)
        self.assertIn("can pay", why)

        poor = make_planet(
            colonists=1000, factories=10, supplies=0, credits=12
        )
        why = _factory_alternatives(poor, 10)[0]["why_not"]
        self.assertIn("short", why)
        self.assertIn("0 supplies (needs 1)", why)

    def test_mine_reason_names_resources_only_when_short(self):
        rich = make_planet(
            colonists=1000, factories=130, mines=10,
            supplies=505, credits=10120,
        )
        why = _mine_alternatives(rich, 10)[0]["why_not"]
        self.assertNotIn("short", why)
        self.assertNotIn("below a further", why)
        self.assertIn("can pay", why)

        poor = make_planet(
            colonists=1000, factories=130, mines=10,
            supplies=5, credits=0,
        )
        why = _mine_alternatives(poor, 10)[0]["why_not"]
        self.assertIn("short", why)
        self.assertIn("0 credits (needs 4)", why)
        self.assertNotIn("5 supplies (needs 1)", why)

    def test_defense_reason_is_value_or_industry_not_resources(self):
        done = make_planet(
            colonists=5000, factories=170, mines=270, defposts=0,
            supplies=500, credits=5000,
        )
        why = _defense_alternatives(done, 0, 0.0)[0]["why_not"]
        self.assertNotIn("short", why)
        self.assertIn("planet value", why)

        growing = make_planet(
            colonists=1000, factories=0, mines=0,
            supplies=500, credits=500,
        )
        why = _defense_alternatives(growing, 0, 0.0)[0]["why_not"]
        self.assertNotIn("short", why)
        self.assertIn("industry first", why)

        poor = make_planet(
            colonists=1000, factories=130, mines=228, defposts=0,
            supplies=0, credits=5,
        )
        why = _defense_alternatives(poor, 0, 0.0)[0]["why_not"]
        self.assertIn("short", why)
        self.assertIn("0 supplies (needs 1)", why)
        self.assertIn("5 credits (needs 10)", why)


# ---------------------------------------------------------------------------
# Planet evaluation and logistics
# ---------------------------------------------------------------------------
class PlanetValueTests(unittest.TestCase):
    def test_rich_world_beats_poor_world(self):
        rich = make_planet(
            Nground=9000, Tground=9000, Dground=9000, Mground=9000,
            Mmined=800, factories=250, credits=3000, supplies=2500,
            natives=20000, nrace=2, temp=50,
        )
        poor = make_planet(temp=5)
        self.assertGreater(planet_value(rich), planet_value(poor))

    def test_good_climate_is_preferred(self):
        temperate = make_planet(temp=50)
        frozen = make_planet(temp=5)
        self.assertGreater(planet_value(temperate), planet_value(frozen))

    def test_amorphous_natives_lower_value(self):
        good = make_planet(natives=5000, nrace=6)
        bad = make_planet(natives=5000, nrace=5)
        self.assertGreater(planet_value(good), planet_value(bad))


class CargoPlanTests(unittest.TestCase):
    def test_supply_and_demand(self):
        rich = make_planet(
            Id=1, supplies=1200, Tmined=800, Nmined=10, Dmined=10,
            Mmined=10, colonists=100,
        )
        poor = make_planet(
            Id=2, supplies=10, Tmined=10, Nmined=10, Dmined=10,
            Mmined=10, colonists=100,
        )
        world = make_world([rich, poor])
        supply, demand = build_cargo_plan(world, EconomySettings())
        self.assertEqual(len(supply), 1)
        self.assertEqual(supply[0].planet_id, 1)
        self.assertEqual(supply[0].supplies, 1100)
        self.assertEqual(supply[0].tritanium, 500)
        poor_demand = [entry for entry in demand if entry.planet_id == 2]
        self.assertEqual(len(poor_demand), 1)
        self.assertEqual(poor_demand[0].tritanium, 290)
        self.assertEqual(poor_demand[0].supplies, 90)

    def test_a_short_base_asks_for_credits(self):
        # The base pays builds from its own planet stock: a rich colony
        # exports the surplus while the base asks for what it lacks.
        base = make_planet(Id=1, credits=100)
        base.base = Base(baseID=1, pNum=1)
        rich = make_planet(Id=2, credits=5000)
        world = make_world([base, rich])
        settings = EconomySettings()
        supply, demand = build_cargo_plan(world, settings)
        base_demand = next(entry for entry in demand if entry.planet_id == 1)
        self.assertEqual(
            base_demand.credits,
            settings.credit_reserve + BASE_COST_CREDITS - 100,
        )
        rich_supply = next(entry for entry in supply if entry.planet_id == 2)
        self.assertEqual(rich_supply.credits, 5000 - settings.credit_reserve)

    def test_empty_lists_for_balanced_planet(self):
        planet = make_planet(
            supplies=100, Nmined=300, Tmined=300, Dmined=300, Mmined=300,
        )
        world = make_world([planet])
        supply, demand = build_cargo_plan(world, EconomySettings())
        # Colonists room still creates demand on an empty world.
        self.assertTrue(all(entry.planet_id == planet.id for entry in supply + demand))
        self.assertFalse(any(entry.supplies for entry in demand))


class ColonyTargetTests(unittest.TestCase):
    def test_owned_planets_are_excluded(self):
        owned = make_planet(Id=1)
        world = make_world([owned])
        self.assertEqual(choose_colony_targets(world, EconomySettings()), [])

    def test_good_unowned_planet_is_a_target(self):
        free = make_planet(Id=2, pNum=0, temp=50, Mground=8000)
        world = make_world([free])
        targets = choose_colony_targets(world, EconomySettings())
        self.assertEqual([t.planet_id for t in targets], [2])

    def test_bad_climate_is_rejected(self):
        frozen = make_planet(Id=2, pNum=0, temp=100)
        world = make_world([frozen])
        self.assertEqual(choose_colony_targets(world, EconomySettings()), [])

    def test_amorphous_native_world_is_rejected(self):
        hostile = make_planet(Id=2, pNum=0, temp=50, natives=5000, nrace=5)
        world = make_world([hostile])
        self.assertEqual(choose_colony_targets(world, EconomySettings()), [])

    def test_known_distance_lowers_score(self):
        free = make_planet(Id=2, pNum=0, temp=50, Mground=8000)
        ship = Ship(ID=1, pNum=1, xShip=0, yShip=0)
        near = make_world([free], [ship], targets={2: (10, 10)})
        far = make_world([free], [ship], targets={2: (2000, 2000)})
        near_score = choose_colony_targets(near, EconomySettings())[0].score
        far_score = choose_colony_targets(far, EconomySettings())[0].score
        self.assertGreater(near_score, far_score)


# ---------------------------------------------------------------------------
# Turn assembly
# ---------------------------------------------------------------------------
class TurnAssemblyTests(unittest.TestCase):
    def test_commands_only_target_owned_objects(self):
        rst = parse_rst(G1_RST)
        player = rst.general.player
        owned_ships = {s.ID for s in rst.ships if s.pNum == player}
        owned_planets = {p.Id for p in rst.planets if p.pNum == player}
        owned_bases = {b.baseID for b in rst.bases if b.pNum == player}
        trn = PlayerBot().make_turn(rst)
        for command in trn.commands:
            if command.code < 0x15:
                self.assertIn(command.target_id, owned_ships)
            elif command.code < 0x28:
                self.assertIn(command.target_id, owned_planets)
            else:
                self.assertIn(command.target_id, owned_bases)

    def test_planet_cargo_orders_are_unique(self):
        """Two planners may not write the same planet cargo twice.

        The orders are absolute and last-wins, so a duplicate silently erased
        the other planner's transfer and PHost flagged the turn RED.
        """
        rst = parse_rst(G1_RST)
        trn = PlayerBot().make_turn(rst)
        seen: set[tuple[int, int]] = set()
        for command in trn.commands:
            if command.code not in _PLANET_CARGO_CODES:
                continue
            key = (command.target_id, command.code)
            self.assertNotIn(key, seen)
            seen.add(key)

    def test_one_ship_order_per_ship(self):
        """FIX-05: a ship gets at most one mission/speed/waypoint order.

        Two planners used to write the same hull and the last TRN order
        silently cancelled the first (a hold was overridden by a move).
        """
        rst = parse_rst(G1_RST)
        trn = PlayerBot().make_turn(rst)
        seen: set[tuple[int, int]] = set()
        for command in trn.commands:
            if command.code not in (0x02, 0x03, 0x04):
                continue
            key = (command.target_id, command.code)
            self.assertNotIn(key, seen)
            seen.add(key)

    def test_cargo_ledger_adds_transfer_and_subtracts_build(self):
        """The merged order is the RST stock plus every payment and transfer."""
        planet = make_planet(
            Id=7, Tmined=1000, Dmined=1000, Mmined=1000,
            supplies=500, credits=3000, colonists=100,
        )
        ship = Ship(ID=9, pNum=1, xShip=100, yShip=100, eleT=10)
        world = make_world([planet], [ship], targets={7: (100, 100)})
        economy = EconomyPlan(planets=[PlanetPlan(
            planet_id=7, factories=0, mines=0, defposts=0,
            colonist_tax=0, native_tax=0, cargo={0x1A: 800},
        )])
        build = MilitaryPlan(builds=[
            SimpleNamespace(planet_id=7, cargo={0x1A: 700})
        ])
        plan = TurnPlan(world=world, economy=economy, military=build)
        commands = [
            TrnCommand.words(0x0C, 9, 5),
            TrnCommand.long(0x1A, 7, 805),
        ]
        merged = [command for command in _merge_planet_cargo(plan, commands)
                  if command.code == 0x1A]
        self.assertEqual(len(merged), 1)
        # 1000 in the RST, the economy pays 200, the base build pays 100 and
        # the freighter beams down 5 kt.
        self.assertEqual(merged[0].target_id, 7)
        self.assertEqual(int.from_bytes(merged[0].payload[:4], "little"), 705)

    def test_cargo_ledger_skips_free_planet_transfers(self):
        """A colony ship landing on a free world gets no planet order."""
        home = make_planet(Id=1)
        target = make_planet(Id=2, pNum=0, colonists=0, supplies=0)
        ship = Ship(ID=9, pNum=1, xShip=500, yShip=500, eleS=50, col=30)
        world = make_world([home, target], [ship], targets={2: (500, 500)})
        plan = TurnPlan(world=world, economy=EconomyPlan())
        commands = [
            TrnCommand.words(0x0F, 9, 0),
            TrnCommand.words(0x10, 9, 0),
        ]
        self.assertEqual(_merge_planet_cargo(plan, commands), commands)

    def test_cargo_ledger_caps_ship_loads_at_planet_stock(self):
        """Two hulls may not load more supplies than the planet holds.

        PHost creates ("materializes") the missing cargo, rejects the turn
        with a Red Alert and the colony loses the whole turn's growth.  The
        planet order is also a dump value that PHost may apply before the
        loads, so the loads are capped at half the stock: the order then
        still holds as much as the ships take.
        """
        planet = make_planet(Id=7, supplies=150)
        first = Ship(ID=9, pNum=1, xShip=100, yShip=100, eleS=0)
        second = Ship(ID=10, pNum=1, xShip=100, yShip=100, eleS=0)
        world = make_world(
            [planet], [first, second], targets={7: (100, 100)}
        )
        economy = EconomyPlan(planets=[PlanetPlan(
            planet_id=7, factories=0, mines=0, defposts=0,
            colonist_tax=0, native_tax=0, cargo={0x1E: 150},
        )])
        plan = TurnPlan(world=world, economy=economy)
        commands = [
            TrnCommand.words(0x0F, 9, 100),
            TrnCommand.long(0x1E, 7, 50),
            TrnCommand.words(0x0F, 10, 100),
        ]
        merged = _merge_planet_cargo(plan, commands)
        loads = [cmd.params[0] for cmd in merged if cmd.code == 0x0F]
        planet_orders = [cmd for cmd in merged if cmd.code == 0x1E]
        self.assertEqual(len(planet_orders), 1)
        planet_value = int.from_bytes(planet_orders[0].payload[:4], "little")
        self.assertEqual(planet_value, 75)
        self.assertEqual(sum(loads), 75)
        # Whatever PHost does first (dump the order or load the ships), the
        # planet never has to create cargo.
        self.assertGreaterEqual(planet_value, sum(loads))

    def test_cargo_ledger_keeps_half_the_stock_for_a_full_load(self):
        """Loading the whole stock used to leave the planet order at zero.

        PHost applies the planet order before the load in some turns, so
        the ship then finds nothing and the host reports the cargo as
        vanished/materialized (Red Alert, turn ignored).  The load is cut
        instead, and the order for the stock it would have consumed is not
        written at all.
        """
        planet = make_planet(Id=7, Nmined=1)
        ship = Ship(ID=9, pNum=1, xShip=100, yShip=100, eleN=135)
        world = make_world([planet], [ship], targets={7: (100, 100)})
        plan = TurnPlan(world=world, economy=EconomyPlan())
        commands = [
            TrnCommand.words(0x0B, 9, 136),
            TrnCommand.long(0x19, 7, 0),
        ]
        merged = _merge_planet_cargo(plan, commands)
        fuel = next(cmd for cmd in merged if cmd.code == 0x0B)
        self.assertEqual(fuel.params[0], 135)
        self.assertFalse(any(cmd.code == 0x19 for cmd in merged))

    def test_turn_roundtrips_through_disk(self):
        import tempfile

        rst = parse_rst(G1_RST)
        trn = PlayerBot().make_turn(rst)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player1.trn"
            write_trn(path, trn, share_ids=False)
            back = read_trn(path)
        self.assertEqual(back.commands, trn.commands)
        self.assertEqual(back.header.player, rst.general.player)

    def test_builds_are_paid_from_planet_cargo(self):
        rst = parse_rst(G1_RST)
        world = World.from_rst(rst)
        plan = plan_economy(world)
        for planet_plan in plan.planets:
            planet = world.planet(planet_plan.planet_id)
            if planet_plan.factories > planet.factories:
                self.assertIn(CARGO_SUPPLIES, planet_plan.cargo)
                self.assertIn(CARGO_CREDITS, planet_plan.cargo)
                self.assertLess(planet_plan.cargo[CARGO_SUPPLIES], planet.supplies)
                self.assertLess(planet_plan.cargo[CARGO_CREDITS], planet.credits)

    def test_no_cargo_orders_without_builds(self):
        rst = parse_rst(G1_RST)
        world = World.from_rst(rst)
        planet = world.owned_planets[0]
        planet.planet.supplies = 0
        planet.planet.credits = 0
        plan = plan_economy(world)
        pp = plan.planet(planet.id)
        self.assertEqual(pp.factories, planet.factories)
        self.assertNotIn(CARGO_SUPPLIES, pp.cargo)


class TurnSummaryTests(unittest.TestCase):
    """The per-turn summary is derived from the final orders, not guessed."""

    def summary_plan(self):
        planet = make_planet(
            Id=1, colonists=1000, factories=1, mines=0, defposts=0,
            supplies=500, credits=5000,
        )
        world = make_world([planet])
        economy = EconomyPlan(planets=[PlanetPlan(
            planet_id=1, factories=2, mines=1, defposts=1,
            colonist_tax=5, native_tax=0,
        )])
        plan = TurnPlan(world=world, economy=economy)
        plan.commands = planet_commands(economy, world=world)
        return plan

    def test_counts_follow_the_planet_orders(self):
        plan = self.summary_plan()
        summary = turn_summary(plan)
        factory_orders = [
            command for command in plan.commands if command.code == 0x17
        ]
        # One factory is ordered (1 -> 2): the number of factory orders that
        # build equals factories_built.
        self.assertEqual(len(factory_orders), 1)
        self.assertEqual(
            summary.inputs["factories_built"], len(factory_orders)
        )
        self.assertEqual(summary.inputs["mines_built"], 1)
        self.assertEqual(summary.inputs["defense_built"], 1)
        self.assertEqual(summary.kind, "turn-summary")
        self.assertEqual(summary.rule_ref, ["mech:turn-summary"])

    def test_summary_does_not_change_the_orders(self):
        plan = self.summary_plan()
        before = list(plan.commands)
        turn_summary(plan)
        self.assertEqual(plan.commands, before)


class BaseSpendingTests(unittest.TestCase):
    def test_base_defense_and_tech_are_paid(self):
        planet = make_planet(colonists=5000, credits=5000, Dmined=1000)
        planet.base = Base(
            baseID=1, pNum=1, defense=10, Htech=3, Wtech=1, Ttech=1, Etech=1
        )
        world = make_world([planet])
        plan = plan_economy(world, immediate_threat=True)
        base_plan = plan.bases[0]
        # P4: no speculative tech; base defence and structures are paid.
        self.assertEqual(base_plan.tech, {})
        self.assertIsNotNone(base_plan.defense)
        planet_plan = plan.planet(1)
        self.assertLess(planet_plan.cargo[CARGO_CREDITS], 5000)
        self.assertIn(CARGO_D, planet_plan.cargo)

    def test_poor_base_spends_nothing(self):
        planet = make_planet(colonists=1000, credits=100, Dmined=10)
        planet.base = Base(baseID=1, pNum=1, defense=10, Htech=2)
        world = make_world([planet])
        plan = plan_economy(world)
        self.assertEqual(plan.bases[0].tech, {})
        self.assertIsNone(plan.bases[0].defense)
        self.assertEqual(plan.planet(1).cargo, {})

    def test_base_does_not_buy_engine_tech_speculatively(self):
        # P4: Etech 7 is bought only atomically with a scout build in
        # plan_military; the economy pass leaves base tech orders empty.
        planet = make_planet(colonists=5000, credits=10000, Dmined=1000)
        planet.base = Base(
            baseID=1, pNum=1, Htech=10, Wtech=1, Ttech=1, Etech=1
        )
        world = make_world([planet])
        plan = plan_economy(world)
        self.assertEqual(plan.bases[0].tech, {})

    def test_new_base_is_requested_and_paid(self):
        planet = make_planet(
            colonists=100,
            credits=2000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
            Mground=9000,
        )
        world = make_world([planet])
        plan = plan_economy(world)
        planet_plan = plan.planet(1)
        self.assertTrue(planet_plan.build_base)
        self.assertEqual(planet_plan.cargo[CARGO_CREDITS], 2000 - 900)
        self.assertEqual(planet_plan.cargo[0x1A], 1000 - 402)
        self.assertEqual(planet_plan.cargo[0x1B], 1000 - 120)
        self.assertEqual(planet_plan.cargo[0x1C], 1000 - 340)

    def test_cancelled_base_names_what_ate_the_credits(self):
        # The planet was a base site, but after paying for its structures
        # (or tech) it cannot afford the base any more: the cancellation is
        # recorded with the missing inputs instead of being silent.
        planet = make_planet(
            colonists=1000,
            credits=500,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
        )
        plan = PlanetPlan(
            planet_id=1,
            factories=planet.factories,
            mines=planet.mines,
            defposts=planet.defposts,
            colonist_tax=0,
            native_tax=0,
            build_base=True,
        )
        _pay_for_builds(planet, plan, None)
        self.assertFalse(plan.build_base)
        reason = " ".join(plan.reasons)
        self.assertIn("base cancelled", reason)
        self.assertIn(f"credits 500/{BASE_COST_CREDITS}", reason)

    def test_surplus_credits_lower_the_base_value_floor(self):
        # One base and a six-figure treasury: a mid-value world that can
        # already pay is a better sink than another turn of hoarding.
        home = make_planet(Id=1, credits=50_000)
        home.base = Base(baseID=1, pNum=1)
        candidate = make_planet(
            Id=2,
            credits=2000,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
        )
        world = make_world([home, candidate])
        values = {1: 1000.0, 2: 300.0}
        tight = EconomySettings(surplus_base_credits=10**9)
        notes: list[str] = []
        self.assertEqual(
            choose_base_sites(world, values, tight, notes=notes), set()
        )
        self.assertTrue(any("below the 500 bar" in note for note in notes))
        rich = EconomySettings(surplus_base_credits=10_000)
        self.assertEqual(
            choose_base_sites(world, values, rich), {2}
        )

    def test_base_site_rejection_names_the_bottleneck(self):
        poor = make_planet(
            Id=2, credits=100, Tmined=1000, Dmined=1000, Mmined=1000
        )
        no_tritanium = make_planet(
            Id=3, credits=5000, Tmined=0, Dmined=1000, Mmined=1000
        )
        world = make_world([poor, no_tritanium])
        values = {2: 900.0, 3: 900.0}
        notes: list[str] = []
        choose_base_sites(world, values, EconomySettings(), notes=notes)
        joined = " ".join(notes)
        self.assertIn(f"credits 100/{BASE_COST_CREDITS}", joined)
        self.assertIn("T 0/402", joined)

    def test_base_tech_jump_is_not_bought_speculatively(self):
        planet = make_planet(colonists=5000, credits=50_000, Dmined=1000)
        planet.base = Base(
            baseID=1, pNum=1, defense=100, Htech=1, Wtech=1, Ttech=1, Etech=7
        )
        plan = plan_base(planet, 2000.0, EconomySettings())
        self.assertEqual(plan.tech, {})

    def test_hoarding_reason_is_attached_to_the_richest_planet(self):
        home = make_planet(Id=1, colonists=5000, credits=50_000)
        home.base = Base(baseID=1, pNum=1)
        # Valuable enough to be a base site, but it cannot pay for one:
        # the reason must name the missing credits, not stay silent.
        poor = make_planet(
            Id=2, credits=0, Tmined=500, Mmined=500, Mground=2000
        )
        world = make_world([home, poor])
        plan = plan_economy(world)
        reasons = " ".join(plan.planet(1).reasons)
        self.assertIn("keeps 50000 mc at one base", reasons)
        self.assertIn("cannot pay a base", reasons)
        self.assertIn(f"credits 0/{BASE_COST_CREDITS}", reasons)


class FallbackHullTests(unittest.TestCase):
    """User rule: an alchemy hub that cannot pay builds the cheapest hull."""

    @staticmethod
    def _hull(**kwargs):
        defaults = dict(
            name="hull",
            tech=1,
            cost=10,
            ele_t=1,
            ele_d=1,
            ele_m=1,
            cargo=70,
            weapon=0,
            torp=0,
            bays=0,
        )
        defaults.update(kwargs)
        return SimpleNamespace(**defaults)

    def test_cheapest_useful_hull_wins(self):
        hulls = {
            1: self._hull(name="small", cost=10, cargo=70),
            2: self._hull(name="medium", cost=65, cargo=200),
            3: self._hull(name="warship", cost=1, weapon=1),
            4: self._hull(name="huge", cost=5, cargo=1200),
        }
        choice = choose_fallback_hull(hulls, [1, 2, 3, 4], max_hull_tech=3)
        self.assertIsNotNone(choice)
        self.assertEqual(choice.hull_id, 1)
        self.assertEqual(choice.cargo, 70)
        self.assertIn("cheapest useful hull", choice.reason)

    def test_hull_tech_gates_the_choice(self):
        hulls = {
            1: self._hull(cost=50, cargo=70),
            2: self._hull(tech=3, cost=1, cargo=200),
        }
        self.assertEqual(
            choose_fallback_hull(hulls, [1, 2], max_hull_tech=1).hull_id, 1
        )
        self.assertEqual(
            choose_fallback_hull(hulls, [1, 2], max_hull_tech=3).hull_id, 2
        )

    def test_unarmed_hull_beats_a_cheaper_warship(self):
        hulls = {
            1: self._hull(weapon=1, cost=1),
            2: self._hull(cost=50),
        }
        self.assertEqual(
            choose_fallback_hull(hulls, [1, 2], max_hull_tech=10).hull_id, 2
        )

    def test_warship_is_only_the_last_resort(self):
        # A race with no unarmed hull at the current tech still builds
        # something instead of skipping the turn.
        hulls = {1: self._hull(weapon=1, cost=1)}
        choice = choose_fallback_hull(hulls, [1], max_hull_tech=10)
        self.assertIsNotNone(choice)
        self.assertEqual(choice.hull_id, 1)

    def test_nothing_legal_returns_none(self):
        hulls = {1: self._hull(tech=5)}
        self.assertIsNone(
            choose_fallback_hull(hulls, [1], max_hull_tech=1)
        )


class AlchemyHubBuildOrderTests(unittest.TestCase):
    """User rule: the alchemy imperative never leaves the hub idle."""

    def _world(self):
        home = make_planet(
            Id=5,
            pNum=3,
            colonists=1000,
            supplies=0,
            credits=100,
            Tmined=100,
            Dmined=100,
            Mmined=100,
        )
        home.base = Base(
            baseID=5, pNum=3, Htech=1, Etech=1, Wtech=1, Ttech=1
        )
        # Ten engines and eight beams are already stored, so the hub has no
        # alchemy part left to order: the imperative can only idle.
        home.base.Estore = [10] + [0] * 8
        home.base.Bstore = [0, 8] + [0] * 8
        world = make_world([home], [])
        world.player = 3
        world.bases[5] = home.base
        world.planets[5].position = (100, 100)
        world.map.planet_positions[5] = (100, 100)
        return world

    @staticmethod
    def _goal() -> AlchemyGoal:
        return AlchemyGoal(
            hull_id=105,
            hull_tech=10,
            deadline=20,
            hub_planet_id=5,
            hub_base_id=5,
            htech=1,
            turn=1,
        )

    def test_hub_builds_an_allowed_freighter_instead_of_idling(self):
        # Early phase: with no first wave, freighter mission or terraformer
        # need the hub does not freeze -- it builds an allowed colonisation
        # freighter (never a random warship) while Merlin is unaffordable.
        from vgap_bot.military import is_early_freighter

        world = self._world()
        goal = self._goal()
        settings = MilitarySettings()
        economy = plan_economy(world, alchemy=goal)
        military = plan_military(world, economy, settings, goal)

        _fill_alchemy_hub(world, economy, military, goal, settings)

        self.assertTrue(military.builds, "the hub must not idle")
        self.assertTrue(
            all(is_early_freighter(b.hull, 3) for b in military.builds),
            [b.hull for b in military.builds],
        )

    def test_no_build_when_builds_are_disabled(self):
        world = self._world()
        goal = self._goal()
        settings = MilitarySettings(max_builds=0)
        economy = plan_economy(world, alchemy=goal)
        military = plan_military(world, economy, settings, goal)
        _fill_alchemy_hub(world, economy, military, goal, settings)
        self.assertEqual(military.builds, [])


class AlchemyHubEconomyTests(unittest.TestCase):
    """User rule: Merlin must not freeze the hub's industry."""

    def _world(self, *, credits: int = 5000, htech: int = 1):
        home = make_planet(
            Id=5,
            pNum=3,
            colonists=20000,
            supplies=5000,
            credits=credits,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
        )
        home.base = Base(
            baseID=5, pNum=3, Htech=htech, Etech=1, Wtech=1, Ttech=1
        )
        world = make_world([home], [])
        world.player = 3
        world.bases[5] = home.base
        world.planets[5].position = (100, 100)
        world.map.planet_positions[5] = (100, 100)
        return world

    @staticmethod
    def _goal(htech: int = 1) -> AlchemyGoal:
        return AlchemyGoal(
            hull_id=105,
            hull_tech=10,
            deadline=20,
            hub_planet_id=5,
            hub_base_id=5,
            htech=htech,
            turn=1,
        )

    def test_hub_keeps_growing_factories_under_the_imperative(self):
        plan = plan_economy(self._world(), alchemy=self._goal())
        planet = plan.planet(5)
        self.assertGreater(planet.factories, 0)
        self.assertIn("factories", planet.reasons)

    def test_hub_buys_tech_from_the_surplus(self):
        # P4: no speculative Htech/Etech rush without an actual build this turn.
        world = self._world(credits=100_000, htech=9)
        plan = plan_economy(world, alchemy=self._goal(htech=9))
        planet = plan.planet(5)
        base = next(b for b in plan.bases if b.planet_id == 5)
        self.assertGreater(planet.factories, 0)
        self.assertNotIn(0x2A, base.tech)

    def test_hub_buys_the_engine_floor_under_the_imperative(self):
        # P4: no speculative Etech/Htech rush; tech must be atomic with build.
        world = self._world(credits=100_000, htech=1)
        plan = plan_economy(world, alchemy=self._goal())
        base = next(b for b in plan.bases if b.planet_id == 5)
        self.assertNotIn(0x29, base.tech)
        self.assertNotIn(0x2A, base.tech)

    def test_structures_are_paid_before_the_hub_tech(self):
        # 1000 mc cannot cover both the factories and the 900 mc Htech
        # 9 -> 10 jump: the industry is paid first, tech waits for surplus.
        world = self._world(credits=1000, htech=9)
        plan = plan_economy(world, alchemy=self._goal(htech=9))
        planet = plan.planet(5)
        base = next(b for b in plan.bases if b.planet_id == 5)
        self.assertGreater(planet.factories, 0)
        self.assertNotIn(0x2A, base.tech)


class TerraformerBuildOrderTests(unittest.TestCase):
    """P3: terraformer only for big need (rich natives + growth-impossible temp)."""

    def _world(self, temp: int = 11, *, natives: int = 82996, species: int = 1,
               credits: int = 50000, first_wave_done: bool = True):
        home = make_planet(
            Id=5,
            pNum=1,
            colonists=20000,
            supplies=5000,
            credits=credits,
            Nmined=5000,
            Tmined=5000,
            Dmined=5000,
            Mmined=5000,
            temp=temp,
            natives=natives,
        )
        home.planet.nrace = species
        home.position = (100, 100)
        home.base = Base(
            baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10
        )
        home.base.Hstore = [0] * 20
        ships = [make_ship(2, hull=105, xShip=100, yShip=100, eleN=100)]
        if first_wave_done:
            # Mark first wave as satisfied (6 suitable scouts present).
            for i in range(6):
                ships.append(make_ship(10 + i, hull=1, xShip=100, yShip=100, eleN=100))
        world = make_world([home], ships)
        world.bases[5] = home.base
        world.map.planet_positions[5] = (100, 100)
        return world

    def test_no_terraformer_for_mild_cold_rich_natives(self):
        # temp 24 is mild (growth possible) => no big need.
        world = self._world(24, natives=50000)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertFalse(
            any(is_terraformer(build.hull, 1) for build in military.builds)
        )

    def test_terraformer_for_extreme_cold_rich_natives(self):
        world = self._world(11, natives=82996)  # growth 0, rich natives
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertTrue(military.builds)
        build = military.builds[0]
        self.assertTrue(is_terraformer(build.hull, 1))
        self.assertEqual(build.hull, 3)  # Bohemian heater

    def test_terraformer_for_extreme_hot_rich_natives(self):
        world = self._world(91, natives=79172)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertTrue(military.builds)
        build = military.builds[0]
        self.assertTrue(is_terraformer(build.hull, 1))
        self.assertEqual(build.hull, 8)  # Eros cooler

    def test_no_terraformer_for_hot_but_growth_possible(self):
        # temp 83 is still within 15..84 => no need.
        world = self._world(83, natives=41195)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertFalse(
            any(is_terraformer(build.hull, 1) for build in military.builds)
        )

    def test_no_terraformer_for_amorphous_natives(self):
        # Species 5 (amorphous) is explicitly excluded from the big need.
        world = self._world(11, natives=82996, species=5)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertFalse(
            any(is_terraformer(build.hull, 1) for build in military.builds)
        )

    def test_no_terraformer_for_extreme_temp_poor_natives(self):
        world = self._world(11, natives=100)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertFalse(
            any(is_terraformer(build.hull, 1) for build in military.builds)
        )

    def test_no_terraformer_before_first_wave_done(self):
        # No first-wave scouts present but unknown planets nearby => first wave needed.
        home = make_planet(
            Id=5, pNum=1, colonists=20000, supplies=5000, credits=50000,
            Nmined=5000, Tmined=5000, Dmined=5000, Mmined=5000,
            temp=11, natives=82996,
        )
        home.planet.species = 1
        home.position = (1000, 1000)
        home.base = Base(baseID=5, pNum=1, Etech=10, Htech=10, Wtech=10, Ttech=10)
        home.base.Hstore = [0] * 20
        others = []
        positions = {5: (1000, 1000)}
        for i in range(10):
            p = make_planet(Id=10 + i)
            p.planet.pNum = 0
            p.position = (1100 + i * 10, 1000)
            others.append(p)
            positions[10 + i] = p.position
        world = make_world([home] + others, [make_ship(2, hull=105, xShip=1000, yShip=1000, eleN=100)],
                           targets=positions)
        world.bases[5] = home.base
        world.map.planet_positions[5] = (1000, 1000)
        from vgap_bot.military import first_wave_need
        self.assertGreater(first_wave_need(world), 0)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertFalse(any(is_terraformer(build.hull, 1) for build in military.builds))

    def test_no_terraformer_hoard_when_not_payable(self):
        # Not enough credits to pay terraformer build -> no build, no tech spend.
        world = self._world(11, natives=82996, credits=0)
        economy = plan_economy(world)
        military = plan_military(world, economy)
        self.assertFalse(
            any(is_terraformer(build.hull, 1) for build in military.builds)
        )
        # no tech orders (economy also has no speculative tech now)
        for bp in economy.bases:
            self.assertEqual(bp.tech, {})


class ScoutEngineBuildTests(unittest.TestCase):
    """User rule: a light scout build gets engine 7 when it can be paid."""

    def _world(self, *, credits: int = 5000):
        planet = make_planet(
            Id=5,
            colonists=1000,
            credits=credits,
            Tmined=1000,
            Dmined=1000,
            Mmined=1000,
        )
        planet.base = Base(
            baseID=5, pNum=1, Etech=7, Htech=1, Wtech=1, Ttech=1
        )
        world = make_world([planet])
        world.bases[5] = planet.base
        return world

    @staticmethod
    def _scout_build() -> HullBuild:
        hull = HULLS[51]  # B200 probe: light, one engine
        engine = ENGINES[1]
        return HullBuild(
            base_id=5,
            planet_id=5,
            hull=hull.id,
            role="scout",
            engine=engine.tech,
            beam=0,
            beam_count=0,
            torp=0,
            torp_count=0,
            cost=BuildCost(
                tritanium=hull.ele_t + engine.t,
                duranium=hull.ele_d + engine.d,
                molybdenum=hull.ele_m + engine.m,
                credits=hull.cost + engine.cost,
            ),
        )

    def test_light_scout_build_gets_engine_tech_seven(self):
        build = self._scout_build()
        upgraded = _prefer_scout_engine(self._world(), EconomyPlan(), build)
        self.assertEqual(upgraded.engine, 7)
        self.assertIn("engine tech 7", upgraded.reason)
        self.assertIn(
            "heuristic:scout-engine", upgraded.rule_refs
        )

    def test_unaffordable_quantum_defers_scout(self):
        # P4: scout/colonizer must not be built below target drive (engine 7).
        build = self._scout_build()
        upgraded = _prefer_scout_engine(
            self._world(credits=100), EconomyPlan(), build
        )
        self.assertIsNone(upgraded)

    def test_no_usable_engine_defers_the_hull(self):
        # Nothing above the starting drive can be paid: defer the hull.
        build = self._scout_build()
        deferred = _prefer_scout_engine(
            self._world(credits=0), EconomyPlan(), build
        )
        self.assertIsNone(deferred)

    def test_transport_is_deferred_below_engine_tech_ten(self):
        # P4: transport/logistics require engine tech 10 (engine 9). No E7 fallback.
        build = replace(self._scout_build(), hull=16, role="transport")
        upgraded = _prefer_scout_engine(self._world(), EconomyPlan(), build)
        self.assertIsNone(upgraded)

    def test_transport_at_engine_tech_ten_gets_the_top_drive(self):
        build = replace(self._scout_build(), hull=16, role="transport")
        world = self._world()
        world.bases[5].Etech = 10
        upgraded = _prefer_scout_engine(world, EconomyPlan(), build)
        self.assertEqual(upgraded.engine, max(ENGINES))

    def test_large_freighter_gets_the_logistics_drive(self):
        # Hull 17 (large freighter) has a 1200 kt hold.  Even when the
        # expansion plan calls it a colonizer, the dominant role is
        # transport: engine tech 10 means engine 9, not the scout drive 7.
        build = replace(self._scout_build(), hull=17, role="colonizer")
        world = self._world()
        world.bases[5].Etech = 10
        upgraded = _prefer_scout_engine(world, EconomyPlan(), build)
        self.assertEqual(upgraded.engine, 9)
        self.assertIn("transport", upgraded.reason)
        self.assertNotIn("Quantum", upgraded.reason)

    def test_medium_freighter_colony_build_waits_for_engine_tech_ten(self):
        # Hull 16 (200 kt hold) is a transport even under a colonizer role:
        # at Etech 7 the hull is deferred, never built on Quantum Drive 7.
        build = replace(self._scout_build(), hull=16, role="colonizer")
        self.assertIsNone(
            _prefer_scout_engine(self._world(), EconomyPlan(), build)
        )

    def test_medium_freighter_colony_build_takes_transwarp_at_ten(self):
        build = replace(self._scout_build(), hull=16, role="colonizer")
        world = self._world()
        world.bases[5].Etech = 10
        upgraded = _prefer_scout_engine(world, EconomyPlan(), build)
        self.assertEqual(upgraded.engine, 9)
        self.assertIn("transport", upgraded.reason)


class FreighterTests(unittest.TestCase):
    def test_freighter_in_orbit_unloads(self):
        planet = make_planet(Id=5)
        ship = Ship(
            ID=7, pNum=1, xShip=100, yShip=100,
            eleT=10, eleD=5, eleS=20, col=3,
        )
        world = make_world([planet], [ship], targets={5: (100, 100)})
        world.planets[5].position = (100, 100)
        plans = plan_ships(world)
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0].unload_planet, 5)
        self.assertEqual(plans[0].unload["T"], 10)
        self.assertNotIn("N", plans[0].unload)  # fuel is kept

    def test_freighter_elsewhere_is_left_alone(self):
        planet = make_planet(Id=5)
        ship = Ship(ID=7, pNum=1, xShip=10, yShip=10, eleS=20)
        world = make_world([planet], [ship], targets={5: (100, 100)})
        world.planets[5].position = (100, 100)
        self.assertEqual(plan_ships(world), [])

    def test_ship_commands_shape(self):
        planet = make_planet(Id=5)
        ship = Ship(ID=7, pNum=1, xShip=100, yShip=100, eleS=20)
        world = make_world([planet], [ship], targets={5: (100, 100)})
        world.planets[5].position = (100, 100)
        plan = plan_economy(world)
        commands = ship_commands(plan)
        codes = [command.code for command in commands]
        self.assertEqual(codes, [0x02, 0x04, 0x08])
        self.assertEqual(commands[-1].target_id, 7)
        self.assertEqual(commands[-1].params[-1], 5)

    def test_fcode_order_only_when_cargo_is_really_beamed(self):
        # A scout with an empty hold must not get the "cargo transfer"
        # friendly-code order just because a plan lists an unload.
        planet = make_planet(Id=5)
        empty = Ship(ID=7, pNum=1, xShip=100, yShip=100, eleT=0, fcode=b"111")
        world = make_world([planet], [empty], targets={5: (100, 100)})
        world.planets[5].position = (100, 100)
        plan = EconomyPlan(ships=[
            ShipPlan(ship_id=7, unload_planet=5, unload={"T": 10})
        ])
        codes = [command.code for command in ship_commands(plan, world=world)]
        self.assertNotIn(0x01, codes)

        loaded = Ship(ID=7, pNum=1, xShip=100, yShip=100, eleT=10, fcode=b"111")
        world = make_world([planet], [loaded], targets={5: (100, 100)})
        world.planets[5].position = (100, 100)
        codes = [command.code for command in ship_commands(plan, world=world)]
        self.assertIn(0x01, codes)


class AlchemyShipTests(unittest.TestCase):
    """PHost alchemy: gather supplies and steer the conversion by fcode."""

    def _commands(self, planet, military=None, decisions=None, fcode=b"000"):
        ship = make_ship(
            9, hull=105, xShip=100, yShip=100, eleS=50, fcode=fcode
        )
        world = make_world([planet], [ship], targets={planet.id: (100, 100)})
        world.planets[planet.id].position = (100, 100)
        plan = EconomyPlan(mineral_reserve=300)
        return ship_commands(
            plan,
            world=world,
            military=military,
            decisions=decisions,
        )

    @staticmethod
    def _fcodes(commands):
        return [command.payload for command in commands if command.code == 0x01]

    @staticmethod
    def _missions(commands):
        return [
            command.params[0] for command in commands if command.code == 0x04
        ]

    def test_alchemy_ship_gathers_supplies_instead_of_holding(self):
        commands = self._commands(
            make_planet(Id=1, Tmined=400, Dmined=400, Mmined=400)
        )
        self.assertIn(MISSION_GATHER_SUPPLIES, self._missions(commands))
        self.assertNotIn(0, self._missions(commands))

    def test_alchemy_fcode_produces_the_scarce_mineral(self):
        cases = [
            ({"Tmined": 50, "Dmined": 500, "Mmined": 500}, b"alt"),
            ({"Tmined": 500, "Dmined": 50, "Mmined": 500}, b"ald"),
            ({"Tmined": 500, "Dmined": 500, "Mmined": 50}, b"alm"),
        ]
        for cargo, expected in cases:
            with self.subTest(expected=expected):
                commands = self._commands(make_planet(Id=1, **cargo))
                self.assertEqual(self._fcodes(commands), [expected])

    def test_alchemy_fcode_skips_the_surplus_mineral(self):
        # PHost's negative codes: the third letter is the mineral NOT
        # produced, so the other two are restored evenly.
        cases = [
            ({"Tmined": 1000, "Dmined": 100, "Mmined": 100}, b"nat"),
            ({"Tmined": 100, "Dmined": 1000, "Mmined": 100}, b"nad"),
            ({"Tmined": 100, "Dmined": 100, "Mmined": 1000}, b"nam"),
        ]
        for cargo, expected in cases:
            with self.subTest(expected=expected):
                commands = self._commands(make_planet(Id=1, **cargo))
                self.assertEqual(self._fcodes(commands), [expected])

    def test_alchemy_fcode_produces_the_mineral_a_build_consumes(self):
        planet = make_planet(Id=1, Tmined=350, Dmined=500, Mmined=500)
        build = SimpleNamespace(
            planet_id=1,
            hull=105,
            cost=SimpleNamespace(
                tritanium=100, duranium=0, molybdenum=0
            ),
        )
        decisions = []
        commands = self._commands(
            planet,
            MilitaryPlan(builds=[build]),
            decisions=decisions,
        )
        self.assertEqual(self._fcodes(commands), [b"alt"])
        reason = next(
            decision.reason
            for decision in decisions
            if decision.command.get("code") == 0x01
        )
        self.assertIn("tritanium", reason)
        self.assertIn("build", reason)

    def test_alchemy_fcode_is_left_alone_on_a_balanced_planet(self):
        commands = self._commands(
            make_planet(Id=1, Tmined=1000, Dmined=1000, Mmined=1000)
        )
        self.assertEqual(self._fcodes(commands), [])


# ---------------------------------------------------------------------------
# Integration: play ten turns in a PHost sandbox
# ---------------------------------------------------------------------------
@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
# ---------------------------------------------------------------------------
# Base technology prices
# ---------------------------------------------------------------------------
class BaseTechCostTests(unittest.TestCase):
    """PHost charges ``N * BaseTechCost`` for the step N -> N+1."""

    def test_single_level_steps(self):
        self.assertEqual(_tech_cost(1, 2), 100)
        self.assertEqual(_tech_cost(2, 3), 200)
        self.assertEqual(_tech_cost(9, 10), 900)

    def test_multi_level_jump_is_the_sum_of_the_steps(self):
        self.assertEqual(_tech_cost(1, 10), 4500)
        self.assertEqual(_tech_cost(5, 7), 1100)
        self.assertEqual(
            _tech_cost(1, 10),
            sum(_tech_cost(level, level + 1) for level in range(1, 10)),
        )

    def test_no_purchase_for_same_or_lower_level(self):
        self.assertEqual(_tech_cost(5, 5), 0)
        self.assertEqual(_tech_cost(7, 3), 0)


class SandboxColonyProductionTests(unittest.TestCase):
    """A colony with a delivered package really builds structures.

    The logistics loop is unit-tested; here the wave-2 package is put
    straight into the host data and the bot's production orders must turn it
    into factories (then mines) in the real PHost.
    """

    def test_delivered_package_builds_factories_then_mines(self):
        from vgap_host import formats as F

        with tempfile.TemporaryDirectory(prefix="vgap_bot_grow_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            rst = parse_rst(sandbox / "player1.rst")
            home_ids = {base.baseID for base in rst.bases if base.pNum == 1}
            colony = next(
                planet
                for planet in rst.planets
                if planet.pNum == 1 and planet.Id not in home_ids
            )
            planets = F.read_planet_file(sandbox / "pdata.hst")
            host = next(p for p in planets if p.Id == colony.Id)
            host.eleC = max(host.eleC, 100)
            host.eleS = 100
            host.money = 700
            host.factories = 0
            host.mines = 0
            F.write_planet_file(sandbox / "pdata.hst", planets)

            # Let the next RST report the delivered stock.
            engine.run_turn()

            bot = PlayerBot(strategy=False, decisions_dir=None)
            # Factories first, then mines (the bootstrap priority), up to
            # four turns for population growth to raise the caps.
            for _ in range(4):
                rst = parse_rst(sandbox / "player1.rst")
                write_trn(
                    sandbox / "player1.trn",
                    bot.make_turn(rst),
                    share_ids=False,
                    fizz_path=FIZZ,
                )
                engine.run_turn()
            final = parse_rst(sandbox / "player1.rst")
            grown = next(p for p in final.planets if p.Id == colony.Id)
            self.assertGreaterEqual(grown.factories, 100)
            self.assertGreaterEqual(grown.mines, 100)
            log = (sandbox / "host.log").read_text(errors="replace")
            for word in ("materialized", "Red Alert", "Turn ignored"):
                self.assertNotIn(word, log)


class SandboxEconomyTests(unittest.TestCase):
    TURNS = 10

    def test_economy_grows_over_ten_turns(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_econ_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            bot = PlayerBot()

            def metrics() -> dict[str, int]:
                return World.from_rst(
                    parse_rst(sandbox / "player1.rst")
                ).metrics()

            history = [metrics()]
            for _ in range(self.TURNS):
                rst = parse_rst(sandbox / "player1.rst")
                trn = bot.make_turn(rst)
                write_trn(
                    sandbox / "player1.trn",
                    trn,
                    share_ids=False,
                    fizz_path=FIZZ,
                )
                engine.run_turn()
                log = (sandbox / "host.log").read_text(errors="replace")
                self.assertNotIn("hacked", log.lower())
                self.assertNotIn("Red Alert", log)
                self.assertNotIn("Turn ignored", log)
                history.append(metrics())

            before, after = history[0], history[-1]
            print(
                f"\n  sandbox metrics after {self.TURNS} turns: "
                f"{before} -> {after}"
            )

            self.assertEqual(after["turn"], before["turn"] + self.TURNS)
            self.assertGreaterEqual(after["planets"], before["planets"])
            self.assertGreater(after["population"], before["population"])
            self.assertGreaterEqual(after["structures"], before["structures"])
            # The bootstrap priority may send the next supplies to mines
            # instead of more factories, so factories only never shrink.
            self.assertGreaterEqual(after["factories"], before["factories"])
            self.assertGreater(after["mines"], before["mines"])
            self.assertGreater(after["mined_industrial"], 0)

            # Nothing may go backwards from turn to turn either.  A meteor
            # shower can destroy a handful of structures (host event, not a
            # bot order), so a small loss is tolerated; a real regression is
            # much larger.
            meteor_loss = 10
            for previous, current in zip(history, history[1:]):
                self.assertGreaterEqual(
                    current["population"], previous["population"]
                )
                self.assertGreaterEqual(
                    current["structures"] + meteor_loss,
                    previous["structures"],
                )


class SandboxCargoLedgerTests(unittest.TestCase):
    """A load that eats the whole planet stock must not overdraw it.

    PHost can apply the planet's absolute cargo order before the ship
    transfer.  The ledger caps a load at half the stock so the order always
    keeps as much as the ships take; the capped orders are then run through
    the real PHost to prove that nothing is reported as vanished or
    materialized.
    """

    def test_full_fuel_load_is_capped_and_host_accepts_it(self):
        from vgap_host import formats as F

        from vgap_bot.world import read_xyplan_positions

        with tempfile.TemporaryDirectory(prefix="vgap_bot_cargo_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            rst = parse_rst(sandbox / "player1.rst")
            positions = read_xyplan_positions(sandbox / "xyplan.dat")
            home = next(p for p in rst.planets if p.pNum == 1)
            ship = next(
                s for s in rst.ships
                if s.pNum == 1
                and (s.xShip, s.yShip) == positions[home.Id]
            )
            # Both sides of the transfer are at their limit: the planet has
            # exactly one kt and the ship wants one kt more.
            planets = F.read_planet_file(sandbox / "pdata.hst")
            host_planet = next(p for p in planets if p.Id == home.Id)
            host_planet.eleN = 1
            host_planet.mines = 0
            F.write_planet_file(sandbox / "pdata.hst", planets)
            ships = F.read_ship_file(sandbox / "ship.hst")
            host_ship = next(s for s in ships if s.ID == ship.ID)
            host_ship.eleN = 135
            F.write_ship_file(sandbox / "ship.hst", ships)

            home.Nmined = 1
            home.mines = 0
            ship.eleN = 135
            world = World.from_rst(rst, positions)
            plan = TurnPlan(world=world, economy=EconomyPlan())
            commands = [
                TrnCommand.words(0x02, ship.ID, 0),
                TrnCommand.words(0x04, ship.ID, 0),
                TrnCommand.words(0x0B, ship.ID, 136),
                TrnCommand.long(0x19, home.Id, 0),
            ]
            merged = _merge_planet_cargo(plan, commands)
            fuel = next(c for c in merged if c.code == 0x0B)
            self.assertEqual(fuel.params[0], 135)
            for command in merged:
                if command.code == 0x19:
                    self.assertGreaterEqual(command.long_param, 0)

            trn = trn_from_rst(rst, include_commands=False)
            trn.commands = merged
            write_trn(
                sandbox / "player1.trn",
                trn,
                share_ids=False,
                fizz_path=FIZZ,
            )
            engine.run_turn()
            log = (sandbox / "host.log").read_text(errors="replace")
            for word in (
                "vanished", "materialized", "Red Alert", "Turn ignored"
            ):
                self.assertNotIn(word, log)
            ships = F.read_ship_file(sandbox / "ship.hst")
            host_ship = next(s for s in ships if s.ID == ship.ID)
            self.assertGreaterEqual(host_ship.eleN, 0)


class ProductionTargetTests(unittest.TestCase):
    """Playbook policy targets for factory/mine caps."""

    def _planet(self, **kwargs):
        defaults = dict(
            colonists=5000,
            factories=100,
            mines=100,
            defposts=0,
            supplies=5000,
            credits=5000,
            Nmined=5000,
            Tmined=5000,
            Dmined=5000,
            Mmined=5000,
        )
        defaults.update(kwargs)
        return make_planet(**defaults)

    def test_default_none_keeps_population_cap(self):
        planet = self._planet(colonists=5000, factories=100, mines=100)
        settings = EconomySettings()
        self.assertIsNone(settings.factory_target)
        self.assertIsNone(settings.mine_target)
        self.assertEqual(
            production_targets(planet, value=100.0, settings=settings),
            production_targets(planet, value=100.0, settings=EconomySettings()),
        )

    def test_factory_target_caps_below_population_cap(self):
        planet = self._planet(colonists=10000, factories=0, mines=0)
        cap = planet.factory_cap
        settings = EconomySettings(factory_target=50)
        factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertEqual(factories, min(cap, 50))
        # Factories still below target cap, so mines/defense stay at current.
        self.assertEqual(mines, 0)

    def test_factory_target_reached_opens_mines(self):
        planet = self._planet(colonists=10000, factories=50, mines=0)
        settings = EconomySettings(factory_target=50)
        factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertEqual(factories, 50)
        self.assertEqual(mines, planet.mine_cap)

    def test_factory_target_none_means_max_population_cap(self):
        planet = self._planet(colonists=10000, factories=0, mines=0)
        settings = EconomySettings(factory_target=None)
        factories, _mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertEqual(factories, planet.factory_cap)

    def test_factory_target_zero_disables_building(self):
        planet = self._planet(colonists=10000, factories=0, mines=0)
        settings = EconomySettings(factory_target=0)
        factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertEqual(factories, 0)
        # factory cap is 0 and planet.factories >= 0, so mines phase opens.
        self.assertEqual(mines, planet.mine_cap)

    def test_mine_target_caps_below_population_cap(self):
        planet = self._planet(colonists=10000, factories=500, mines=0)
        settings = EconomySettings(mine_target=50)
        factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertEqual(factories, planet.factory_cap)
        self.assertEqual(mines, 50)

    def test_mine_target_100_is_a_ceiling(self):
        # The v1 draft uses the source's upper bound (100).  It is still a
        # ceiling: the population cap can be lower, and it never scraps.
        planet = self._planet(colonists=10000, factories=500, mines=0)
        settings = EconomySettings(mine_target=100)
        _factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertGreater(planet.mine_cap, 100)
        self.assertEqual(mines, 100)

        small = self._planet(colonists=50, factories=500, mines=0)
        _factories, small_mines, _defposts = production_targets(
            small, value=100.0, settings=settings
        )
        self.assertEqual(small_mines, small.mine_cap)
        self.assertLess(small.mine_cap, 100)

    def test_mine_target_zero(self):
        planet = self._planet(colonists=10000, factories=500, mines=0)
        settings = EconomySettings(mine_target=0)
        _factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        self.assertEqual(mines, 0)

    def test_current_above_target_does_not_scrap(self):
        planet = self._planet(colonists=10000, factories=200, mines=200)
        settings = EconomySettings(factory_target=50, mine_target=50)
        factories, mines, _defposts = production_targets(
            planet, value=100.0, settings=settings
        )
        # Requested target is capped (50), not current; no scrapping happens.
        self.assertEqual(factories, 50)
        self.assertEqual(mines, 50)
        base_plan = None
        plan_planet = PlanetPlan(
            planet_id=planet.id,
            factories=factories,
            mines=mines,
            defposts=planet.defposts,
            colonist_tax=0,
            native_tax=0,
        )
        _pay_for_builds(planet, plan_planet, base_plan)
        # _pay_for_builds never reduces existing structures.
        self.assertEqual(plan_planet.factories, 200)
        self.assertEqual(plan_planet.mines, 200)

    def test_bootstrap_respects_factory_target(self):
        # Colony without base: bootstrap wants 100 factories, but target is 20.
        planet = self._planet(colonists=5000, factories=20, mines=0, defposts=0)
        self.assertFalse(planet.has_base)
        settings = EconomySettings(factory_target=20)
        factories, mines, _defposts = production_targets(
            planet, value=10.0, settings=settings
        )
        # factory_cap becomes 20, so factories are at cap and bootstrap
        # "factories < factory_cap" is false; mines phase opens (capped by
        # mine cap/population).
        self.assertEqual(factories, 20)
        self.assertEqual(mines, planet.mine_cap)

    def test_bootstrap_respects_mine_target(self):
        planet = self._planet(colonists=5000, factories=100, mines=10, defposts=0)
        self.assertFalse(planet.has_base)
        settings = EconomySettings(mine_target=10)
        factories, mines, _defposts = production_targets(
            planet, value=10.0, settings=settings
        )
        # mine_target caps mines at 10; factories are not capped by mine_target.
        self.assertEqual(mines, 10)
        self.assertEqual(factories, planet.factory_cap)

    def test_mine_target_does_not_break_default(self):
        planet = self._planet(colonists=10000, factories=500, mines=0)
        default = production_targets(planet, value=100.0, settings=EconomySettings())
        explicit_none = production_targets(
            planet,
            value=100.0,
            settings=EconomySettings(factory_target=None, mine_target=None),
        )
        self.assertEqual(default, explicit_none)


class HappyTargetTests(unittest.TestCase):
    def test_default_boundary_is_60(self):
        self.assertEqual(tax_margin("max", 60), 0.0)
        self.assertEqual(tax_margin("max", 61), -1.0)

    def test_custom_happy_target_boundary(self):
        self.assertEqual(tax_margin("max", 62, happy_target=62), 0.0)
        self.assertEqual(tax_margin("max", 63, happy_target=62), -1.0)
        # 61 is above nothing when threshold is 62 -> neutral
        self.assertEqual(tax_margin("max", 61, happy_target=62), 0.0)

    def test_old_call_without_argument_keeps_behavior(self):
        for happiness in range(0, 101):
            self.assertEqual(
                tax_margin("max", happiness),
                tax_margin("max", happiness, happy_target=TAX_MARGIN_MAX_HAPPINESS),
            )

    def test_choose_colonist_tax_uses_settings_happy_target(self):
        planet = make_planet(colonists=10000, Ctax=0, Chappy=61)
        # With default 60, happiness 61 is "comfortable" => max can use -1 margin.
        default = EconomySettings(tax_policy="max", max_tax_step=100)
        # With happy_target 62, happiness 61 is not above threshold => neutral margin.
        stricter = EconomySettings(
            tax_policy="max", max_tax_step=100, happy_target=62
        )
        tax_default = choose_colonist_tax(planet, default)
        tax_stricter = choose_colonist_tax(planet, stricter)
        # Neutral margin (stricter) is more conservative than -1 margin.
        self.assertLessEqual(tax_stricter, tax_default)
        self.assertNotEqual(tax_stricter, tax_default)

    def test_choose_native_tax_uses_settings_happy_target(self):
        planet = make_planet(natives=5000, nrace=2, Ntax=0, Nhappy=61)
        default = EconomySettings(tax_policy="max", max_tax_step=100)
        stricter = EconomySettings(
            tax_policy="max", max_tax_step=100, happy_target=62
        )
        tax_default = choose_native_tax(planet, default)
        tax_stricter = choose_native_tax(planet, stricter)
        # Neutral margin (stricter) is more conservative than -1 margin.
        self.assertLessEqual(tax_stricter, tax_default)
        self.assertNotEqual(tax_stricter, tax_default)

    def test_plan_economy_uses_happy_target(self):
        base_planet = make_planet(
            pNum=1, colonists=10000, Ctax=50, Chappy=61
        )
        world = make_world(planets=[base_planet])
        default = plan_economy(
            world, settings=EconomySettings(tax_policy="max", max_tax_step=100)
        )
        stricter = plan_economy(
            world,
            settings=EconomySettings(
                tax_policy="max", max_tax_step=100, happy_target=62
            ),
        )
        self.assertGreaterEqual(
            stricter.planet(1).colonist_tax,
            default.planet(1).colonist_tax,
        )


class SandboxBaseTechTests(unittest.TestCase):
    """A base tech jump must be charged exactly once, with no lost credits.

    The bot declares the planet's remaining credits in the TRN; PHost
    compares that with what it actually charged and flags the turn
    YELLOW with "credits vanished" when the bot overpaid.  The control
    run repeats the same turn without the tech order and with the price
    added back to the declared credits: both runs must end with the same
    planet stock when the price is right.
    """

    def test_no_speculative_multi_level_jump(self):
        # P4: a tech jump is only bought with a build that needs it.  With
        # builds disabled the bot leaves Htech alone and the host turn is
        # clean (no vanished credits or materialized stock).
        with tempfile.TemporaryDirectory(prefix="vgap_bot_bt_") as tmp:
            sandbox = Path(tmp) / "tech"
            engine = prepare_sandbox(sandbox)
            bot = PlayerBot(
                military_settings=MilitarySettings(max_builds=0),
                strategy=False,
                decisions_dir=None,
            )
            rst = parse_rst(sandbox / "player1.rst")
            base = next(b for b in rst.bases if b.pNum == 1)
            self.assertEqual(base.Htech, 1)

            trn = bot.make_turn(rst)
            self.assertFalse(
                any(
                    c.code == 0x2A and c.target_id == base.baseID
                    for c in trn.commands
                )
            )
            write_trn(
                sandbox / "player1.trn",
                trn,
                share_ids=False,
                fizz_path=FIZZ,
            )
            engine.run_turn()
            log = (sandbox / "host.log").read_text(errors="replace")
            self.assertNotIn("vanished", log.lower())
            self.assertNotIn("materialized", log.lower())
            self.assertNotIn("Yellow Alert", log)
            self.assertNotIn("Red Alert", log)


if __name__ == "__main__":
    unittest.main()
