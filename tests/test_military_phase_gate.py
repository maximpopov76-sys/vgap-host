"""Focused tests for the early phase gate around the first alchemy ship.

Before the empire owns an alchemy hull only the one-time first wave and
unarmed colonisation freighters of at most 1000 kt may be ordered.  The hub
must keep building an allowed hull while Merlin is unaffordable instead of
freezing its base slot, the first wave is never re-ordered after its build
window, the alchemy hull itself takes the cheapest drive/beam, and the bans
are lifted once an alchemy ship exists.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tests.test_bot_military import make_base, make_planet, make_ship, make_world
from vgap_bot import expansion as expansion_rules
from vgap_bot.expansion import FreighterNeed
from vgap_bot.hullfunc import FUNC_ALCHEMY
from vgap_bot.military import (
    FIRST_WAVE_BUILD_WINDOW,
    FIRST_WAVE_MAX,
    FleetComposition,
    HULLS,
    _choose_build,
    alchemy_goal,
    buildable_hulls,
    expansion_early_phase,
    first_wave_need,
    first_wave_window_open,
    hull_has_function,
    is_early_freighter,
    is_medium_freighter,
    is_support_hull,
    is_terraformer,
    owns_alchemy_ship,
    plan_builds,
    plan_military,
)


def make_home_world(
    *,
    turn: int = 1,
    htech: int = 10,
    etech: int = 10,
    wtech: int = 10,
    duranium: int = 5000,
    credits: int = 50000,
    ships=(),
    targets: int = 0,
    hstore=None,
    estore=None,
    bstore=None,
    temp: int = 50,
    natives: int = 0,
):
    """One rich home world with a maxed base and optional planets targets."""
    home = make_planet(
        Id=5,
        owner=1,
        colonists=20000,
        supplies=5000,
        credits=credits,
        Nmined=5000,
        Tmined=5000,
        Dmined=duranium,
        Mmined=5000,
        temp=temp,
        natives=natives,
    )
    home.position = (1000, 1000)
    home.base = make_base(5, Etech=etech, Htech=htech, Wtech=wtech, Ttech=10)
    home.base.Hstore = list(hstore) if hstore is not None else [0] * 20
    home.base.Estore = list(estore) if estore is not None else [0] * 10
    home.base.Bstore = list(bstore) if bstore is not None else [0] * 10
    home.base.Tstore = [0] * 10
    positions = {5: (1000, 1000)}
    for index in range(targets):
        positions[10 + index] = (1200 + index * 50, 1000)
    world = make_world(
        [home], list(ships), target_positions=positions, turn=turn
    )
    world.map.planet_positions = positions
    return world


class EarlyPhaseHullTests(unittest.TestCase):
    def test_medium_freighter_is_identified_by_properties(self):
        self.assertTrue(is_medium_freighter(16, 1))
        self.assertTrue(is_early_freighter(16, 1))
        # The Large Freighter and the small hold are not the medium class.
        self.assertFalse(is_medium_freighter(17, 1))
        self.assertFalse(is_medium_freighter(15, 1))
        # A support hull is never a phase-2 freighter.
        self.assertFalse(is_medium_freighter(105, 1))
        self.assertFalse(is_early_freighter(105, 1))

    def test_choose_build_pre_merlin_picks_only_an_early_freighter(self):
        world = make_home_world(duranium=100)
        self.assertFalse(owns_alchemy_ship(world))
        build = _choose_build(
            world,
            world.planet(5),
            None,
            FleetComposition(),
            buildable_hulls(world),
            alchemy=alchemy_goal(world),
        )
        self.assertIsNotNone(build)
        hull = HULLS[build.hull]
        self.assertFalse(hull.weapon or hull.torp or hull.bays, build.hull)
        self.assertFalse(is_terraformer(build.hull, 1))
        self.assertFalse(is_support_hull(build.hull, 1))
        self.assertLessEqual(hull.cargo, 1000)
        self.assertTrue(is_early_freighter(build.hull, 1))

    def test_choose_build_pre_merlin_rejects_locked_hulls(self):
        world = make_home_world(duranium=100)
        planet = world.planet(5)
        # Armed warship, terraformer, refinery/support and Large Freighter.
        for hull_id in (12, 3, 104, 17):
            build = _choose_build(
                world, planet, None, FleetComposition(), {hull_id}
            )
            self.assertIsNone(build, f"pre-Merlin hull {hull_id} must be locked")

    def test_pre_merlin_freighter_need_never_orders_large_freighter(self):
        # Merlin unpayable (short duranium), a 1200 kt load requested: the
        # Large Freighter stays locked and the early freighter is ordered.
        world = make_home_world(duranium=100)
        need = FreighterNeed(
            cargo=1200,
            base_planet_id=5,
            target_planet_id=17,
            reason="big load",
            role="transport",
        )
        build = _choose_build(
            world,
            world.planet(5),
            None,
            FleetComposition(),
            buildable_hulls(world),
            freighter_need=need,
        )
        self.assertIsNotNone(build)
        self.assertLessEqual(HULLS[build.hull].cargo, 1000)
        self.assertTrue(is_early_freighter(build.hull, 1))

    def test_pre_merlin_big_need_does_not_build_terraformer(self):
        world = make_home_world(
            temp=11, natives=82996, duranium=5000
        )
        builds = plan_builds(world, None, FleetComposition())
        self.assertTrue(builds, "the base keeps working in the early phase")
        self.assertFalse(
            any(is_terraformer(build.hull, 1) for build in builds),
            [build.hull for build in builds],
        )


class HubNotIdleTests(unittest.TestCase):
    def test_hub_builds_every_turn_while_merlin_is_unaffordable(self):
        for turn in range(1, FIRST_WAVE_BUILD_WINDOW + 3):
            world = make_home_world(turn=turn, duranium=100)
            goal = alchemy_goal(world)
            self.assertIsNotNone(goal)
            builds = plan_builds(
                world, None, FleetComposition(), alchemy=goal
            )
            self.assertTrue(builds, f"turn {turn}: the hub must not idle")
            self.assertFalse(
                any(build.hull == goal.hull_id for build in builds),
                f"turn {turn}: Merlin is not payable",
            )
            self.assertTrue(
                all(is_early_freighter(b.hull, 1) for b in builds),
                [b.hull for b in builds],
            )

    def test_hub_still_builds_merlin_first_when_affordable(self):
        world = make_home_world()
        goal = alchemy_goal(world)
        builds = plan_builds(
            world, None, FleetComposition(), alchemy=goal
        )
        self.assertTrue(builds)
        self.assertEqual(builds[0].hull, goal.hull_id)


class FirstWaveWindowTests(unittest.TestCase):
    def test_window_opens_at_the_start_and_closes_after_the_limit(self):
        self.assertTrue(first_wave_window_open(make_home_world(turn=1)))
        self.assertTrue(
            first_wave_window_open(
                make_home_world(turn=FIRST_WAVE_BUILD_WINDOW)
            )
        )
        self.assertFalse(
            first_wave_window_open(
                make_home_world(turn=FIRST_WAVE_BUILD_WINDOW + 1)
            )
        )

    def test_no_first_wave_replacement_after_the_window(self):
        # Six colonisation targets but every first-wave scout died: after the
        # window the need is zero and no armed hull is re-ordered.
        world = make_home_world(
            turn=FIRST_WAVE_BUILD_WINDOW + 1,
            targets=6,
            etech=10,
            duranium=100,
        )
        self.assertEqual(first_wave_need(world), 0)
        builds = plan_builds(
            world,
            None,
            FleetComposition(),
            first_wave_need=FIRST_WAVE_MAX,
        )
        for build in builds:
            if hull_has_function(build.hull, FUNC_ALCHEMY, 1):
                # The alchemy imperative is still the top priority.
                continue
            spec = HULLS[build.hull]
            self.assertFalse(
                spec.weapon or spec.torp or spec.bays,
                f"turn {world.turn}: armed hull {build.hull} re-ordered",
            )

    def test_inside_the_window_the_missing_hulls_still_count(self):
        world = make_home_world(turn=1, targets=6, etech=10)
        self.assertEqual(first_wave_need(world), FIRST_WAVE_MAX)

    def test_first_wave_prefers_an_armed_scout(self):
        world = make_home_world(turn=1, targets=6, etech=7, htech=10)
        builds = plan_builds(
            world, None, FleetComposition(), first_wave_need=1
        )
        self.assertTrue(builds)
        spec = HULLS[builds[0].hull]
        self.assertTrue(spec.weapon, builds[0].hull)


class MerlinPartsTests(unittest.TestCase):
    def test_merlin_uses_engine1_and_beam1_despite_stored_advanced_parts(self):
        # The base stores Quantum/Transwarp drives and heavy beams: the
        # alchemy hull must still take the cheapest drive and beam.
        estore = [0] * 10
        estore[6] = 5  # engine 7
        estore[8] = 3  # engine 9
        bstore = [0] * 10
        bstore[7] = 4  # beam 8
        world = make_home_world(estore=estore, bstore=bstore)
        goal = alchemy_goal(world)
        self.assertIsNotNone(goal)
        build = _choose_build(
            world,
            world.planet(5),
            None,
            FleetComposition(),
            buildable_hulls(world),
            alchemy=goal,
        )
        self.assertIsNotNone(build)
        self.assertEqual(build.hull, goal.hull_id)
        self.assertEqual(build.engine, 1)
        self.assertEqual(build.beam, 1)
        self.assertNotIn(build.engine, (7, 9))
        self.assertTrue(
            hull_has_function(build.hull, FUNC_ALCHEMY, 1)
        )


class PostMerlinTests(unittest.TestCase):
    def _merlin_world(self):
        return make_home_world(
            ships=[make_ship(2, hull=105, eleN=100)]
        )

    def test_merlin_ship_lifts_the_early_bans(self):
        world = self._merlin_world()
        self.assertTrue(owns_alchemy_ship(world))
        build = _choose_build(
            world,
            world.planet(5),
            None,
            FleetComposition(),
            buildable_hulls(world),
        )
        self.assertIsNotNone(build)
        hull = HULLS[build.hull]
        self.assertTrue(hull.weapon or hull.torp or hull.bays)

    def test_large_freighter_is_allowed_after_merlin(self):
        world = self._merlin_world()
        build = _choose_build(
            world,
            world.planet(5),
            None,
            FleetComposition(),
            {17},
        )
        self.assertIsNotNone(build)
        self.assertEqual(build.hull, 17)


class ExpansionEarlyPhaseTests(unittest.TestCase):
    """``plan_military`` hands the right early phase to ``plan_expansion``."""

    def _settings_for(self, world, **kwargs):
        captured = {}
        original = expansion_rules.plan_expansion

        def spy(*args, **call_kwargs):
            captured["settings"] = call_kwargs.get("settings")
            return original(*args, **call_kwargs)

        with mock.patch.object(
            expansion_rules, "plan_expansion", side_effect=spy
        ):
            plan_military(world, None, **kwargs)
        self.assertIn("settings", captured)
        return captured["settings"]

    def test_first_wave_keeps_the_legacy_phase(self):
        world = make_home_world(turn=1, targets=6, etech=7)
        self.assertGreater(first_wave_need(world), 0)
        settings = self._settings_for(world)
        self.assertEqual(
            settings.early_phase, expansion_rules.EARLY_PHASE_LEGACY
        )
        self.assertFalse(settings.merlin)

    def test_pre_merlin_after_first_wave_is_phase_two(self):
        world = make_home_world(
            turn=FIRST_WAVE_BUILD_WINDOW + 1, targets=6
        )
        self.assertFalse(owns_alchemy_ship(world))
        self.assertEqual(first_wave_need(world), 0)
        settings = self._settings_for(world)
        self.assertEqual(settings.early_phase, expansion_rules.EARLY_PHASE_2)
        self.assertFalse(settings.merlin)

    def test_after_merlin_is_phase_three(self):
        world = make_home_world(
            ships=[make_ship(2, hull=105, eleN=100)]
        )
        self.assertTrue(owns_alchemy_ship(world))
        settings = self._settings_for(world)
        self.assertEqual(settings.early_phase, expansion_rules.EARLY_PHASE_3)
        self.assertTrue(settings.merlin)

    def test_caller_expansion_settings_are_preserved(self):
        world = make_home_world(
            turn=FIRST_WAVE_BUILD_WINDOW + 1, targets=6
        )
        custom = expansion_rules.ExpansionSettings(
            radius=123.0, max_scouts=3
        )
        settings = self._settings_for(world, expansion_settings=custom)
        self.assertEqual(settings.radius, 123.0)
        self.assertEqual(settings.max_scouts, 3)
        self.assertEqual(settings.early_phase, expansion_rules.EARLY_PHASE_2)

    def test_phase_helper_matches_the_gate(self):
        self.assertEqual(
            expansion_early_phase(make_home_world(turn=1, targets=6)),
            (expansion_rules.EARLY_PHASE_LEGACY, False),
        )
        self.assertEqual(
            expansion_early_phase(
                make_home_world(turn=FIRST_WAVE_BUILD_WINDOW + 1)
            ),
            (expansion_rules.EARLY_PHASE_2, False),
        )
        self.assertEqual(
            expansion_early_phase(
                make_home_world(ships=[make_ship(2, hull=105, eleN=100)])
            ),
            (expansion_rules.EARLY_PHASE_3, True),
        )


if __name__ == "__main__":
    unittest.main()
