"""The bot must use the game's own ship list (whatever PLIST G1 uses).

The built-in tables in :mod:`vgap_bot.military` are a fallback for a game
directory without ``.DAT`` files.  When the files are present, the hull ids,
truehull slots, tech levels, prices and component masses have to come from
the game, otherwise the bot orders parts the PHost base cannot build and
pays the wrong price (the host then reports "materialized" minerals and a
Red Alert).
"""

from __future__ import annotations

import unittest
from pathlib import Path

from vgap_bot.economy import EconomySettings, plan_economy
from vgap_bot.military import (
    BEAMS,
    ENGINES,
    HULLS,
    RACE_HULLS,
    TORPS,
    load_shiplist,
    plan_military,
    reset_shiplist,
    shiplist_from,
)
from vgap_bot.model import Base, Planet, RstFile, Ship
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "games" / "G1"
HAS_G1_LIST = (G1 / "hullspec.dat").exists() and (G1 / "truehull.dat").exists()


# ---------------------------------------------------------------------------
# Synthetic helpers (kept local so the file is independent of other tests)
# ---------------------------------------------------------------------------
def make_planet(pid: int = 1, owner: int = 1, **kwargs) -> WorldPlanet:
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    kwargs.setdefault("temp", 50)
    return WorldPlanet(planet=Planet(**kwargs))


def make_base(pid: int = 1, owner: int = 1, **kwargs) -> Base:
    kwargs.setdefault("baseID", pid)
    kwargs.setdefault("pNum", owner)
    return Base(**kwargs)


def make_ship(ship_id: int = 1, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 100)
    kwargs.setdefault("yShip", 100)
    return Ship(**kwargs)


def make_world(planets=(), ships=(), *, player: int = 1) -> World:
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
        map=GameMap(),
    )


# ---------------------------------------------------------------------------
# Loading the game's .DAT files
# ---------------------------------------------------------------------------
@unittest.skipUnless(HAS_G1_LIST, "G1 ship list files not available")
class GameShipListTests(unittest.TestCase):
    def test_game_ship_list_is_loaded(self):
        from vgap_host.turnlog import read_engspec, read_truehull

        builtin_hull = HULLS[59]
        self.assertTrue(load_shiplist(G1))
        try:
            # Slots come from TRUEHULL.DAT (the game may use any ship list,
            # so compare against the file instead of a hard-coded hull id).
            truehull = read_truehull(G1 / "truehull.dat")
            self.assertEqual(
                tuple(h for h in RACE_HULLS[2] if h),
                tuple(h for h in truehull[1] if h),
            )
            self.assertEqual(
                tuple(h for h in RACE_HULLS[3] if h),
                tuple(h for h in truehull[2] if h),
            )
            # Stats/prices come from HULLSPEC.DAT.
            hull = HULLS[59]
            self.assertEqual(hull.name, "SIRIUS CYBERNETICS FREIGHTER")
            self.assertEqual(
                (
                    hull.tech,
                    hull.cost,
                    hull.ele_t,
                    hull.ele_d,
                    hull.ele_m,
                    hull.engines,
                    hull.mass,
                    hull.cargo,
                ),
                (1, 75, 15, 25, 10, 1, 30, 250),
            )
            # Components come from ENGSPEC/BEAMSPEC/TORPSPEC.DAT.
            engine = read_engspec(G1 / "engspec.dat")[1]
            self.assertEqual(
                (ENGINES[1].tech, ENGINES[1].cost),
                (engine["tech"], engine["cost"]),
            )
            self.assertEqual(TORPS[1].name, "Space Rocket")
            self.assertEqual(TORPS[1].cost, 20)  # launcher, not torpedo
        finally:
            reset_shiplist()
        self.assertEqual(HULLS[59], builtin_hull)

    def test_missing_ship_list_keeps_the_builtin_tables(self):
        before = (HULLS[59], RACE_HULLS[2], ENGINES[1], BEAMS[1], TORPS[1])
        self.assertFalse(load_shiplist(Path("/tmp/opencode/no-such-game")))
        self.assertEqual(
            (HULLS[59], RACE_HULLS[2], ENGINES[1], BEAMS[1], TORPS[1]), before
        )

    def test_shiplist_context_restores_the_previous_tables(self):
        before = (HULLS[59], RACE_HULLS[2])
        with shiplist_from(G1) as loaded:
            self.assertTrue(loaded)
            self.assertEqual(HULLS[59].name, "SIRIUS CYBERNETICS FREIGHTER")
            self.assertNotEqual((HULLS[59], RACE_HULLS[2]), before)
        self.assertEqual((HULLS[59], RACE_HULLS[2]), before)


# ---------------------------------------------------------------------------
# A turn-1 base has tech 1: only tech-1 orders may be sent
# ---------------------------------------------------------------------------
@unittest.skipUnless(HAS_G1_LIST, "G1 ship list files not available")
class LowTechBaseTests(unittest.TestCase):
    def _world(self, *, minerals: int = 1000) -> World:
        planet = make_planet(
            Id=125,
            owner=2,
            colonists=5000,
            Tmined=minerals,
            Dmined=minerals,
            Mmined=minerals,
            credits=10121,
            supplies=1000,
        )
        planet.base = make_base(
            125, owner=2, Htech=1, Wtech=1, Ttech=1, Etech=1
        )
        return make_world(
            [planet], [make_ship(1, owner=2, hull=98)], player=2
        )

    def test_build_and_tech_upgrade_share_the_turn(self):
        # FIX-108: PHost buys tech before it builds -- the base docs give
        # the sequence (tech, parts, build order, all in one turn) and
        # sandbox probes confirm a build at the newly bought tech level
        # with no Red Alert.  The old "never mix" rule cancelled the
        # upgrade whenever a build fired, freezing tech at 1.  What must
        # hold is that every ordered part fits the *effective* tech
        # (current level plus this turn's upgrade).
        with shiplist_from(G1):
            world = self._world()
            economy = plan_economy(world, EconomySettings())
            plan = plan_military(world, economy)
            base_plan = economy.bases[0]
            self.assertTrue(base_plan.tech or plan.builds)
            effective = {"E": 1, "H": 1, "W": 1, "T": 1}
            for code, level in base_plan.tech.items():
                effective[{0x29: "E", 0x2A: "H", 0x2B: "W", 0x36: "T"}[code]] = level
            for build in plan.builds:
                self.assertLessEqual(HULLS[build.hull].tech, effective["H"])
                if build.engine:
                    self.assertLessEqual(
                        ENGINES[build.engine].tech, effective["E"]
                    )
                if build.beam:
                    self.assertLessEqual(BEAMS[build.beam].tech, effective["W"])
                if build.torp:
                    self.assertLessEqual(TORPS[build.torp].tech, effective["T"])

    def test_every_ordered_part_fits_the_current_base_tech(self):
        with shiplist_from(G1):
            world = self._world()
            base = world.base_at(125)
            for build in plan_military(world).builds:
                self.assertLessEqual(HULLS[build.hull].tech, base.Htech)
                if build.engine:
                    self.assertLessEqual(ENGINES[build.engine].tech, base.Etech)
                if build.beam:
                    self.assertLessEqual(BEAMS[build.beam].tech, base.Wtech)
                if build.torp:
                    self.assertLessEqual(TORPS[build.torp].tech, base.Ttech)

    def test_no_tech_upgrade_without_an_affordable_build(self):
        # P4: tech is never hoarded in advance; with no build this turn the
        # base keeps its credits instead of buying a level it cannot use.
        with shiplist_from(G1):
            world = self._world(minerals=0)
            economy = plan_economy(world, EconomySettings())
            plan = plan_military(world, economy)
            self.assertEqual(plan.builds, [])
            self.assertEqual(economy.bases[0].tech, {})


if __name__ == "__main__":
    unittest.main()
