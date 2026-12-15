"""Tests for the playbook FeatureProvider (``vgap_bot.playbook_features``).

The real corpus and a real RST (``games/G1``) are used where possible; the
rest is synthetic.  Nothing here starts PHost or changes the world.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from vgap_bot import hull_roles, military
from vgap_bot.expansion import SHIP_CARGO_COLONISTS, SHIP_CARGO_SUPPLIES
from vgap_bot.model import Planet, RstFile, Ship
from vgap_bot.playbook import load_playbooks, parse_feature_expression
from vgap_bot.playbook_features import (
    CORE_FEATURES,
    STATIC_MISSING,
    FeatureContext,
    FeatureObject,
    FeatureProvider,
    FeatureUnavailable,
    UnknownFeature,
)
from vgap_bot.rst import parse_rst
from vgap_bot.strategy import METRICS, world_metrics
from vgap_bot.world import World

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"
PLAYBOOKS = ROOT / "arena" / "analysis" / "strategy-sources" / "playbooks-v0.json"


class FeatureProviderRealRstTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_playbooks(PLAYBOOKS)
        cls.rst: RstFile = parse_rst(G1 / "player1.rst")
        cls.world = World.from_rst(cls.rst)
        cls.provider = FeatureProvider(
            cls.bundle, FeatureContext(world=cls.world)
        )

    def test_core_metrics_match_world_metrics(self) -> None:
        expected = world_metrics(self.world)
        for name in METRICS:
            self.assertEqual(
                self.provider.resolve(name), expected[name], name
            )

    def test_core_features_are_the_strategy_metrics(self) -> None:
        self.assertEqual(CORE_FEATURES, frozenset(METRICS))

    def test_global_snapshot_lists_only_global_features(self) -> None:
        snapshot = self.provider.snapshot()
        self.assertNotIn("planet_population", snapshot["values"])
        self.assertNotIn("role_scout", snapshot["values"])
        self.assertNotIn("planet_population", snapshot["missing"])
        self.assertIn("turn", snapshot["values"])
        self.assertEqual(snapshot["values"]["race"], self.world.player)

    def test_static_missing_features_are_reported(self) -> None:
        snapshot = self.provider.snapshot()
        for name in ("esb", "host_is_phost"):
            self.assertIn(name, snapshot["missing"])
        self.assertIn("match setting", snapshot["missing"]["esb"])
        self.assertIn("host type", snapshot["missing"]["host_is_phost"])
        # The six role features are no longer static gaps.
        for name in (
            "fleet_colony_freighter_count",
            "fleet_supply_freighter_count",
            "fleet_tanker_count",
        ):
            self.assertIn(name, snapshot["values"])
            self.assertNotIn(name, snapshot["missing"])
            self.assertNotIn(name, STATIC_MISSING)

    def test_object_scope_missing_features_have_reasons(self) -> None:
        planet = next(
            item
            for item in self.world.planets.values()
            if not item.has_base
        )
        planet_obj = FeatureObject("planet", planet.id, planet)
        # No base means nothing can be idle: the value is exactly 0.
        self.assertEqual(
            self.provider.resolve("base_idle_turns", planet_obj), 0
        )
        base = self.world.owned_bases[0]
        with_base = self.world.planets[base.baseID]
        with self.assertRaises(FeatureUnavailable):
            self.provider.resolve(
                "base_idle_turns",
                FeatureObject("planet", with_base.id, with_base),
            )
        ship = self.provider.objects("ship")[0]
        ship_missing = self.provider.snapshot(ship)["missing"]
        self.assertIn("own_minefield_near_path", ship_missing)
        for name in (
            "role_colony_freighter",
            "role_supply_freighter",
            "role_tanker",
        ):
            self.assertNotIn(name, ship_missing)
            self.assertNotIn(name, STATIC_MISSING)
        # The v0 gaps left are exactly the statically documented ones.
        self.assertEqual(len(STATIC_MISSING), 4)

    def test_planet_object_features(self) -> None:
        planet = self.world.owned_planets[0]
        obj = FeatureObject("planet", planet.id, planet)
        self.assertEqual(
            self.provider.resolve("planet_population", obj), planet.population
        )
        self.assertTrue(self.provider.resolve("planet_owned", obj))
        self.assertEqual(
            self.provider.resolve("planet_climate", obj), planet.temperature
        )
        self.assertEqual(
            self.provider.resolve("planet_happiness", obj), planet.happiness
        )
        self.assertEqual(
            self.provider.resolve("planet_mineral_total", obj),
            planet.mineral_wealth,
        )
        self.assertEqual(
            self.provider.resolve("planet_has_base", obj), planet.has_base
        )
        self.assertEqual(
            self.provider.resolve("planet_has_natives", obj),
            planet.natives > 0,
        )
        # A planet object is a planet target.
        self.assertTrue(self.provider.resolve("target_is_planet", obj))

    def test_ship_object_features(self) -> None:
        entry = self.world.owned_ships[0]
        obj = FeatureObject("ship", entry.id, entry)
        role = military.classify_ship(entry.ship)
        self.assertEqual(
            self.provider.resolve("role_scout", obj),
            role.role == "scout",
        )
        self.assertEqual(
            self.provider.resolve("role_freighter", obj),
            role.role in ("freighter", "transport"),
        )
        self.assertEqual(
            self.provider.resolve("role_terraform", obj), role.terraforms
        )
        self.assertEqual(
            self.provider.resolve("ship_cargo_capacity", obj), role.cargo
        )
        self.assertEqual(
            self.provider.resolve("ship_max_warp", obj),
            min(9, max(0, entry.ship.eng)),
        )

    def test_target_object_features(self) -> None:
        for target in self.provider.objects("target"):
            record = target.actor
            self.assertEqual(
                self.provider.resolve("target_is_planet", target),
                record.hull == 0,
            )
            if record.hull == 0 and self.world.planet(record.id) is not None:
                planet = self.world.planet(record.id)
                self.assertEqual(
                    self.provider.resolve("target_has_fuel", target),
                    planet.mined("N") > 0,
                )
            elif record.hull != 0:
                self.assertFalse(
                    self.provider.resolve("target_has_fuel", target)
                )

    def test_context_actor_is_the_default_object(self) -> None:
        planet = self.world.owned_planets[0]
        provider = FeatureProvider(
            self.bundle,
            FeatureContext(world=self.world, actor=planet),
        )
        self.assertEqual(
            provider.resolve("planet_population"), planet.population
        )
        snapshot = provider.snapshot()
        self.assertIn("planet_population", snapshot["values"])

    def test_unknown_feature_raises(self) -> None:
        with self.assertRaises(UnknownFeature) as caught:
            self.provider.resolve("warp_drive")
        self.assertIn("unknown feature", str(caught.exception))

    def test_object_feature_without_object_raises(self) -> None:
        with self.assertRaises(FeatureUnavailable) as caught:
            self.provider.resolve("planet_population")
        self.assertIn("no object", caught.exception.reason)

    def test_wrong_object_scope_raises(self) -> None:
        empire = FeatureObject("empire", self.world.player)
        with self.assertRaises(FeatureUnavailable) as caught:
            self.provider.resolve("planet_population", empire)
        self.assertIn("planet feature", caught.exception.reason)
        with self.assertRaises(FeatureUnavailable):
            self.provider.resolve("role_scout", empire)

    def test_base_object_features(self) -> None:
        bases = self.provider.objects("base")
        self.assertTrue(bases)
        base = bases[0]
        self.assertEqual(
            self.provider.resolve("planet_has_base", base),
            base.actor.pNum == self.world.player,
        )
        with self.assertRaises(FeatureUnavailable):
            self.provider.resolve("base_idle_turns", base)
        # A planet without an owned base has nothing idle.
        planet = self.world.owned_planets[0]
        planet_obj = FeatureObject("planet", planet.id, planet)
        if not planet.has_base:
            self.assertEqual(
                self.provider.resolve("base_idle_turns", planet_obj), 0
            )

    def test_determinism(self) -> None:
        other = FeatureProvider(self.bundle, FeatureContext(world=self.world))
        self.assertEqual(
            self.provider.snapshot(), other.snapshot()
        )
        self.assertEqual(
            [item.to_dict() for item in self.provider.objects("planet")],
            [item.to_dict() for item in other.objects("planet")],
        )

    def test_rst_only_context_builds_the_world(self) -> None:
        provider = FeatureProvider(
            self.bundle, FeatureContext(rst=self.rst)
        )
        self.assertEqual(provider.resolve("turn"), self.world.turn)
        self.assertEqual(provider.resolve("race"), self.world.player)
        self.assertEqual(
            provider.resolve("planets_owned"),
            len(self.world.owned_planets),
        )


class FeatureProviderStrategyContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from vgap_bot.strategy import Phase, StrategyProfile

        cls.bundle = load_playbooks(PLAYBOOKS)
        cls.rst = parse_rst(G1 / "player1.rst")
        cls.profile = StrategyProfile(
            id="test-profile",
            version=1,
            race=1,
            archetype="balanced",
            phases={
                "early": Phase(name="early", turns=(1, 20)),
                "mid": Phase(name="mid", turns=(21, 60)),
                "late": Phase(name="late"),
            },
        )

    def _state(self, doctrine: str = "hunt"):
        from vgap_bot.strategy import (
            FleetPolicy,
            StrategyState,
        )

        return StrategyState(
            profile=self.profile,
            phase=self.profile.phases["early"],
            fleet=FleetPolicy(doctrine=doctrine),
            metrics={"turn": 5, "bases": 2, "money": 1234},
        )

    def test_phase_and_doctrine_come_from_the_state(self) -> None:
        from vgap_bot.playbook_features import FeatureProvider

        provider = FeatureProvider(
            self.bundle,
            FeatureContext(rst=self.rst, strategy=self._state("hunt")),
        )
        self.assertEqual(provider.phase_name, "early")
        self.assertTrue(provider.resolve("in_early"))
        self.assertFalse(provider.resolve("in_mid"))
        self.assertTrue(provider.resolve("doctrine_is_offensive"))
        defensive = FeatureProvider(
            self.bundle,
            FeatureContext(rst=self.rst, strategy=self._state("defend")),
        )
        self.assertFalse(defensive.resolve("doctrine_is_offensive"))

    def test_strategy_metrics_are_a_fallback_without_a_world(self) -> None:
        from vgap_bot.playbook_features import FeatureProvider

        provider = FeatureProvider(
            self.bundle,
            FeatureContext(strategy=self._state()),
        )
        self.assertEqual(provider.resolve("turn"), 5)
        self.assertEqual(provider.resolve("bases"), 2)
        self.assertEqual(provider.resolve("money"), 1234)


class FeatureProviderOverridesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_playbooks(PLAYBOOKS)
        cls.world = World.from_rst(parse_rst(G1 / "player1.rst"))

    def test_explicit_overrides_win(self) -> None:
        provider = FeatureProvider(
            self.bundle,
            FeatureContext(
                world=self.world,
                esb=75,
                host_is_phost=True,
                overrides={"threat_level": 5},
            ),
        )
        self.assertEqual(provider.resolve("esb"), 75)
        self.assertTrue(provider.resolve("host_is_phost"))
        self.assertEqual(provider.resolve("threat_level"), 5)

    def test_state_book_features(self) -> None:
        base = self.world.owned_bases[0]
        planet = self.world.planets[base.baseID]
        ship = self.world.owned_ships[0]
        provider = FeatureProvider(
            self.bundle,
            FeatureContext(
                world=self.world,
                base_idle_turns={planet.id: 3},
                own_minefield_near_path={ship.id: True},
            ),
        )
        planet_obj = FeatureObject("planet", planet.id, planet)
        ship_obj = FeatureObject("ship", ship.id, ship)
        self.assertEqual(
            provider.resolve("base_idle_turns", planet_obj), 3
        )
        self.assertTrue(
            provider.resolve("own_minefield_near_path", ship_obj)
        )

    def test_ship_task_supplies_role_and_target(self) -> None:
        from vgap_bot.military import ShipTask

        ship = self.world.owned_ships[0]
        target = (
            self.world.rst.targets[0] if self.world.rst.targets else None
        )
        task = ShipTask(
            ship_id=ship.id,
            role="scout",
            mission=0,
            waypoint=None,
            target_id=target.id if target is not None else 0,
            enemy=0,
            speed=0,
            reason="unit test",
        )
        provider = FeatureProvider(
            self.bundle, FeatureContext(world=self.world, tasks=[task])
        )
        obj = FeatureObject("ship", ship.id, ship)
        self.assertTrue(provider.resolve("role_scout", obj))
        if target is not None:
            self.assertEqual(
                provider.resolve("target_is_planet", obj),
                target.hull == 0,
            )


class FeatureProviderNativeTypeTest(unittest.TestCase):
    """planet_native_type maps Planet.nrace to a stable name."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_playbooks(PLAYBOOKS)

    def _planet_provider(self, nrace: int, natives: int = 0, owner: int = 1):
        planet = Planet(Id=42, pNum=owner, nrace=nrace, natives=natives)
        rst = RstFile()
        rst.general.player = 1
        rst.general.turn = 10
        rst.planets = [planet]
        world = World.from_rst(rst)
        provider = FeatureProvider(self.bundle, FeatureContext(world=world))
        obj = FeatureObject("planet", 42, world.planets[42])
        return provider, obj

    def test_all_known_codes(self) -> None:
        expected = {
            0: "none",
            1: "humanoid",
            2: "bovinoid",
            3: "reptilian",
            4: "avian",
            5: "amorphous",
            6: "insectoid",
            7: "amphibian",
            8: "ghipsoldal",
            9: "silicoid",
        }
        for code, name in expected.items():
            with self.subTest(code=code):
                provider, obj = self._planet_provider(code, natives=100)
                self.assertEqual(provider.resolve("planet_native_type", obj), name)

    def test_planet_without_natives_is_none(self) -> None:
        provider, obj = self._planet_provider(0, natives=0)
        self.assertEqual(provider.resolve("planet_native_type", obj), "none")
        # species 0 is an exact value, not "unavailable"
        snapshot = provider.snapshot(obj)
        self.assertNotIn("planet_native_type", snapshot["missing"])
        self.assertEqual(snapshot["values"]["planet_native_type"], "none")

    def test_unknown_code_is_unavailable(self) -> None:
        for code in (-1, 10, 99):
            with self.subTest(code=code):
                provider, obj = self._planet_provider(code, natives=100)
                with self.assertRaises(FeatureUnavailable) as caught:
                    provider.resolve("planet_native_type", obj)
                self.assertEqual(caught.exception.feature, "planet_native_type")
                self.assertIn(str(code), caught.exception.reason)
                self.assertIn("0..9", caught.exception.reason)

    def test_global_context_without_planet_is_unavailable(self) -> None:
        provider = FeatureProvider(self.bundle, FeatureContext())
        with self.assertRaises(FeatureUnavailable) as caught:
            provider.resolve("planet_native_type")
        self.assertIn("no object", caught.exception.reason)

    def test_wrong_scope_is_unavailable(self) -> None:
        ship = Ship(ID=7, pNum=1, hull=105)
        rst = RstFile()
        rst.general.player = 1
        rst.general.turn = 1
        rst.ships = [ship]
        world = World.from_rst(rst)
        provider = FeatureProvider(self.bundle, FeatureContext(world=world))
        ship_obj = FeatureObject("ship", 7, world.ships[7])
        with self.assertRaises(FeatureUnavailable) as caught:
            provider.resolve("planet_native_type", ship_obj)
        self.assertIn("planet feature", caught.exception.reason)

    def test_string_literal_comparison_resolves(self) -> None:
        provider, obj = self._planet_provider(4, natives=100)
        expr = parse_feature_expression(
            'planet_native_type == "avian"', self.bundle.feature_vocabulary
        )
        value, missing = provider.evaluate(expr, obj)
        self.assertEqual(missing, {})
        self.assertTrue(value)

    def test_determinism(self) -> None:
        provider, obj = self._planet_provider(6, natives=5000)
        first = provider.snapshot(obj)
        second = FeatureProvider(
            self.bundle,
            FeatureContext(world=provider._world_or_none()),
        ).snapshot(FeatureObject("planet", 42, provider._world_or_none().planets[42]))
        self.assertEqual(first["values"]["planet_native_type"], "insectoid")
        self.assertEqual(
            first["values"]["planet_native_type"],
            second["values"]["planet_native_type"],
        )

    def test_real_g1_native_types_are_known(self) -> None:
        rst = parse_rst(G1 / "player1.rst")
        world = World.from_rst(rst)
        provider = FeatureProvider(self.bundle, FeatureContext(world=world))
        known = {
            "none",
            "humanoid",
            "bovinoid",
            "reptilian",
            "avian",
            "amorphous",
            "insectoid",
            "amphibian",
            "ghipsoldal",
            "silicoid",
        }
        seen: set[str] = set()
        for planet in world.planets.values():
            obj = FeatureObject("planet", planet.id, planet)
            value = provider.resolve("planet_native_type", obj)
            self.assertIn(value, known)
            seen.add(value)
            if planet.natives <= 0:
                # species 0 is the common no-natives case; but don't
                # over-constrain exotic data: only assert "known string".
                pass
        # Sanity: we saw at least one known type from real data.
        self.assertTrue(seen)


class FeatureProviderRoleTest(unittest.TestCase):
    """Colony/supply/tanker roles from tasks, cargo and the hull profile."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_playbooks(PLAYBOOKS)
        # Built from the game's own ship list, never written to the cache.
        cls.profile = hull_roles.load_profile(G1, use_cache=False)

    @classmethod
    def tearDownClass(cls) -> None:
        hull_roles.use_profile(None)

    def _world(self, ships):
        rst = RstFile()
        rst.general.player = 1
        rst.general.turn = 5
        rst.ships = list(ships)
        return World.from_rst(rst)

    def _provider(self, ships, tasks=()):
        return FeatureProvider(
            self.bundle,
            FeatureContext(
                world=self._world(ships),
                hull_profile=self.profile,
                tasks=list(tasks),
            ),
        )

    @staticmethod
    def _task(ship_id: int, **values):
        base = dict(
            ship_id=ship_id,
            role="freighter",
            mission=military.MISSION_EXPLORE,
            waypoint=None,
            target_id=0,
            enemy=0,
            speed=0,
            reason="unit test",
        )
        base.update(values)
        return military.ShipTask(**base)

    def test_fuel_carrier_hull_is_a_tanker(self) -> None:
        # Hull 14 is the Neutronic Fuel Carrier in the standard list: big
        # tank, tiny hold, no weapons.
        provider = self._provider([Ship(ID=1, pNum=1, hull=14)])
        obj = FeatureObject("ship", 1)
        self.assertTrue(provider.resolve("role_tanker", obj))
        self.assertEqual(provider.resolve("fleet_tanker_count"), 1)

    def test_tanker_pair_giver_is_a_tanker_but_receiver_is_not(self) -> None:
        ships = [Ship(ID=1, pNum=1, hull=17), Ship(ID=2, pNum=1, hull=17)]
        tasks = [
            self._task(1, pair_role="giver", fuel_give=10),
            self._task(2, pair_role="receiver", fuel_target=10),
        ]
        provider = self._provider(ships, tasks)
        self.assertTrue(
            provider.resolve("role_tanker", FeatureObject("ship", 1))
        )
        self.assertFalse(
            provider.resolve("role_tanker", FeatureObject("ship", 2))
        )
        self.assertEqual(provider.resolve("fleet_tanker_count"), 1)

    def test_colony_freighter_from_task_cargo(self) -> None:
        ship = Ship(ID=1, pNum=1, hull=17)
        provider = self._provider(
            [ship], [self._task(1, load={SHIP_CARGO_COLONISTS: 10})]
        )
        obj = FeatureObject("ship", 1)
        self.assertTrue(provider.resolve("role_colony_freighter", obj))
        self.assertFalse(provider.resolve("role_supply_freighter", obj))
        self.assertEqual(provider.resolve("fleet_colony_freighter_count"), 1)
        self.assertEqual(provider.resolve("fleet_supply_freighter_count"), 0)

    def test_supply_freighter_from_every_cargo_slot(self) -> None:
        ship = Ship(ID=1, pNum=1, hull=17)
        cases = (
            {"load": {SHIP_CARGO_SUPPLIES: 5}},
            {"planet_load": {military.PLANET_CARGO_SUPPLIES: 5}},
            {"unload": {"S": 2}},
        )
        for values in cases:
            provider = self._provider([ship], [self._task(1, **values)])
            obj = FeatureObject("ship", 1)
            self.assertTrue(
                provider.resolve("role_supply_freighter", obj), values
            )
            self.assertFalse(
                provider.resolve("role_colony_freighter", obj), values
            )
            self.assertEqual(
                provider.resolve("fleet_supply_freighter_count"), 1
            )

    def test_a_run_can_be_both_colony_and_supply(self) -> None:
        ship = Ship(ID=1, pNum=1, hull=17)
        provider = self._provider(
            [ship],
            [
                self._task(
                    1,
                    load={SHIP_CARGO_COLONISTS: 3, SHIP_CARGO_SUPPLIES: 4},
                    unload={"Col": 1},
                )
            ],
        )
        obj = FeatureObject("ship", 1)
        self.assertTrue(provider.resolve("role_colony_freighter", obj))
        self.assertTrue(provider.resolve("role_supply_freighter", obj))

    def test_on_board_cargo_classifies_without_a_task(self) -> None:
        ships = [
            Ship(ID=1, pNum=1, hull=17, col=100),
            Ship(ID=2, pNum=1, hull=17, eleS=50),
            Ship(ID=3, pNum=1, hull=17),
        ]
        provider = self._provider(ships)
        self.assertTrue(
            provider.resolve("role_colony_freighter", FeatureObject("ship", 1))
        )
        self.assertTrue(
            provider.resolve("role_supply_freighter", FeatureObject("ship", 2))
        )
        # An empty freighter is not in either cargo role: exact False.
        self.assertFalse(
            provider.resolve("role_colony_freighter", FeatureObject("ship", 3))
        )
        self.assertFalse(
            provider.resolve("role_supply_freighter", FeatureObject("ship", 3))
        )

    def test_counts_agree_with_ship_features(self) -> None:
        ships = [
            Ship(ID=1, pNum=1, hull=14),
            Ship(ID=2, pNum=1, hull=17),
            Ship(ID=3, pNum=1, hull=17),
        ]
        tasks = [
            self._task(2, load={SHIP_CARGO_COLONISTS: 1}),
            self._task(3, load={SHIP_CARGO_SUPPLIES: 1}),
        ]
        provider = self._provider(ships, tasks)
        objects = provider.objects("ship")
        for feature, count_name in (
            ("role_colony_freighter", "fleet_colony_freighter_count"),
            ("role_supply_freighter", "fleet_supply_freighter_count"),
            ("role_tanker", "fleet_tanker_count"),
        ):
            expected = sum(
                1 for obj in objects if provider.resolve(feature, obj)
            )
            self.assertEqual(provider.resolve(count_name), expected, feature)

    def test_counts_need_a_world(self) -> None:
        provider = FeatureProvider(self.bundle, FeatureContext())
        with self.assertRaises(FeatureUnavailable) as caught:
            provider.resolve("fleet_tanker_count")
        self.assertIn("no World", caught.exception.reason)

    def test_roles_need_a_ship_object(self) -> None:
        provider = self._provider([Ship(ID=1, pNum=1, hull=17)])
        with self.assertRaises(FeatureUnavailable):
            provider.resolve("role_tanker", FeatureObject("planet", 1))
        with self.assertRaises(FeatureUnavailable):
            provider.resolve("role_tanker", FeatureObject("ship", 999))

    def test_determinism(self) -> None:
        ships = [Ship(ID=1, pNum=1, hull=14), Ship(ID=2, pNum=1, hull=17)]
        tasks = [self._task(2, pair_role="giver", fuel_give=3)]
        first = self._provider(ships, tasks)
        second = self._provider(ships, tasks)
        obj = FeatureObject("ship", 2)
        self.assertEqual(first.snapshot(obj), second.snapshot(obj))
        self.assertEqual(
            first.resolve("fleet_tanker_count"),
            second.resolve("fleet_tanker_count"),
        )


if __name__ == "__main__":
    unittest.main()
