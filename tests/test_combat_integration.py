"""Integration of the combat power estimate into threats and evacuation.

The hull, beam and torpedo tables come from the real ``assets/specs`` files
through the :mod:`vgap_bot.military` readers, so the strength values here are
the ones the bot uses in a real game directory.

Covered:

* ``torpspec.dat`` keeps ``kill``/``damage`` and the torpedo rating uses them;
* ``Threat.strength`` ordering and the immediate-threat filter;
* the force-ratio evacuation decision (strong warship stays, weak ships,
  armed scouts and outmatched warships retreat, hold when nothing is
  reachable);
* the convergence audit's strength view of a contact.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from vgap_bot import convergence, military
from vgap_bot.combat_power import evac_decision, ship_power, torp_rating
from vgap_bot.military import (
    BEAMS,
    HULLS,
    TORPS,
    ComponentSpec,
    Threat,
    assess_threats,
    classify_fleet,
    emergency_evac_tasks,
    hull_strength,
    immediate_threats,
    strength_severity,
)
from vgap_bot.model import Ship

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "specs"


# ---------------------------------------------------------------------------
# Synthetic world helpers (same shape as test_bot_military)
# ---------------------------------------------------------------------------
def make_planet(pid: int = 1, owner: int = 1, **kwargs):
    from vgap_bot.model import Planet
    from vgap_bot.world import WorldPlanet

    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    kwargs.setdefault("temp", 50)
    return WorldPlanet(planet=Planet(**kwargs))


def make_base(pid: int = 1, owner: int = 1, **kwargs):
    from vgap_bot.model import Base

    kwargs.setdefault("baseID", pid)
    kwargs.setdefault("pNum", owner)
    return Base(**kwargs)


def make_ship(ship_id: int = 1, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 100)
    kwargs.setdefault("yShip", 100)
    return Ship(**kwargs)


def make_target(target_id=100, owner=2, hull=1, x=120, y=100):
    from vgap_bot.model import Target

    return Target(id=target_id, owner=owner, hull=hull, x=x, y=y, speed=5, heading=0)


def make_world(planets=(), ships=(), targets=()):
    from vgap_bot.model import RstFile
    from vgap_bot.world import GameMap, World, WorldShip

    planets = list(planets)
    ships = list(ships)
    return World(
        player=1,
        turn=1,
        rst=RstFile(targets=list(targets)),
        planets={planet.id: planet for planet in planets},
        ships={ship.ID: WorldShip(ship) for ship in ships},
        bases={planet.id: planet.base for planet in planets if planet.base is not None},
        map=GameMap(),
    )


class ShipListTestCase(unittest.TestCase):
    """Load the real ``assets/specs`` ship list for every test."""

    def setUp(self):
        self._shiplist = military.shiplist_from(ASSETS)
        self._shiplist.__enter__()

    def tearDown(self):
        self._shiplist.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# 1. Real torpedo power from torpspec.dat
# ---------------------------------------------------------------------------
class TorpedoDataTests(ShipListTestCase):
    def test_torpspec_keeps_kill_and_damage(self):
        mark1 = TORPS[1]
        self.assertEqual((mark1.kill, mark1.damage), (4, 5))
        self.assertEqual(mark1.expl, 0)
        mark5 = TORPS[7]
        self.assertEqual((mark5.kill, mark5.damage), (17, 35))

    def test_beams_keep_kill_and_explosion(self):
        xray = BEAMS[2]
        self.assertEqual((xray.kill, xray.expl), (15, 1))
        self.assertEqual(xray.damage, 0)

    def test_torp_rating_uses_real_kill_plus_damage(self):
        # Hull tech 2: Proton torp (6 + 8) is the best usable launcher.
        self.assertAlmostEqual(torp_rating(HULLS[2]), 14 / 16)
        # Hull tech 6: Mark 5 (17 + 35).
        self.assertAlmostEqual(torp_rating(HULLS[5]), 52 / 16)

    def test_torp_rating_matches_a_manual_spec_with_the_same_numbers(self):
        manual = {2: SimpleNamespace(tech=2, kill=6, damage=8)}
        self.assertAlmostEqual(torp_rating(HULLS[2]), torp_rating(HULLS[2], manual))

    def test_component_spec_positional_compatibility(self):
        legacy = ComponentSpec(1, "x", 1, 1, 1, 0, 0, 5, 2)
        self.assertEqual((legacy.kill, legacy.expl, legacy.damage), (5, 2, 0))
        self.assertEqual(ComponentSpec(1, "x", 1, 1, 1, 0, 0).damage, 0)


# ---------------------------------------------------------------------------
# 2. Threat strength
# ---------------------------------------------------------------------------
class ThreatStrengthTests(ShipListTestCase):
    def test_strength_ordering_and_unarmed_freighter(self):
        world = make_world(
            targets=[
                make_target(1, hull=1),
                make_target(2, hull=2),
                make_target(3, hull=4),
                make_target(4, hull=5),
                make_target(5, hull=15),
            ]
        )
        strengths = {
            threat.target_id: threat.strength for threat in assess_threats(world)
        }
        self.assertLess(strengths[1], strengths[2])  # Outrider < Nocturne
        self.assertLess(strengths[2], strengths[3])  # Nocturne < Vendetta
        self.assertLess(strengths[3], strengths[4])  # Vendetta < Nebula
        self.assertEqual(strengths[5], 0.0)  # freighter is unarmed
        self.assertGreater(strengths[1], 0.0)

    def test_threat_without_strength_keeps_the_compat_default(self):
        threat = Threat(
            target_id=1,
            owner=2,
            race=2,
            kind="ship",
            hull=1,
            firepower=1,
            position=(10, 10),
            distance=5.0,
            severity=2,
        )
        self.assertEqual(threat.strength, 0.0)
        self.assertEqual(military.threat_strength(threat), 1.0)

    def test_armed_scout_nearby_is_severity_two(self):
        world = make_world(
            ships=[make_ship(1, hull=2, xShip=150, yShip=100)],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        threat = assess_threats(world)[0]
        self.assertAlmostEqual(threat.strength, ship_power(1), places=6)
        self.assertEqual(threat.severity, 2)

    def test_immediate_threats_skip_unarmed_hull_but_keep_armed_scout(self):
        world = make_world(
            ships=[make_ship(1, hull=2, xShip=150, yShip=100)],
            targets=[
                make_target(100, hull=15, x=190, y=100),  # unarmed freighter
                make_target(101, hull=1, x=195, y=100),  # armed scout
            ],
        )
        immediate = immediate_threats(assess_threats(world))
        self.assertEqual([threat.target_id for threat in immediate], [101])

    def test_strength_bands(self):
        self.assertEqual(strength_severity(0.0), 0)
        self.assertEqual(strength_severity(0.8), 0)
        self.assertEqual(strength_severity(2.0), 1)
        self.assertEqual(strength_severity(8.0), 2)
        self.assertEqual(strength_severity(25.0), 3)

    def test_unknown_hull_falls_back_to_firepower(self):
        self.assertEqual(hull_strength(999, 4), 4.0)

    def test_planet_contact_keeps_the_firepower_fallback(self):
        world = make_world(targets=[make_target(50, owner=3, hull=0)])
        threat = assess_threats(world)[0]
        self.assertEqual(threat.kind, "planet")
        self.assertGreater(threat.strength, 0.0)
        self.assertEqual(threat.strength, float(threat.firepower))


# ---------------------------------------------------------------------------
# 3. Force-ratio evacuation
# ---------------------------------------------------------------------------
class EvacForceTests(ShipListTestCase):
    def _home(self):
        return replace(make_planet(1), position=(100, 100), base=make_base(1))

    def _evac(self, world):
        threats = assess_threats(world)
        roles = classify_fleet(entry.ship for entry in world.owned_ships)
        return emergency_evac_tasks(world, roles, threats, [])

    def test_armed_scout_evacs_from_enemy_armed_scout(self):
        # Ladder contract: first-wave Outrider (0.8) against another armed
        # scout is not a fight it can win; it must still fly away.
        world = make_world(
            planets=[self._home()],
            ships=[
                make_ship(
                    10,
                    hull=1,
                    eng=7,
                    wbanks=1,
                    eleN=260,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        tasks = self._evac(world)
        self.assertEqual([task.ship_id for task in tasks], [10])
        self.assertTrue(tasks[0].reason.startswith("evac: "))
        self.assertEqual(tasks[0].owner, "emergency")

    def test_strong_warship_stays_against_weak_scout(self):
        world = make_world(
            planets=[self._home()],
            ships=[
                make_ship(
                    20,
                    hull=13,
                    eng=7,
                    wbanks=8,
                    tube=6,
                    eleN=260,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        self.assertEqual(self._evac(world), [])

    def test_defend_keeps_capital_but_still_evacs_freighter(self):
        world = make_world(
            planets=[self._home()],
            ships=[
                make_ship(
                    20,
                    hull=13,
                    eng=7,
                    wbanks=8,
                    tube=6,
                    eleN=260,
                    xShip=160,
                    yShip=100,
                ),
                make_ship(
                    10,
                    hull=15,
                    eng=7,
                    eleN=100,
                    xShip=150,
                    yShip=100,
                ),
            ],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        tasks = self._evac(world)
        self.assertEqual([task.ship_id for task in tasks], [10])

    def test_unarmed_freighter_evacs(self):
        world = make_world(
            planets=[self._home()],
            ships=[
                make_ship(
                    10,
                    hull=15,
                    eng=7,
                    eleN=100,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        tasks = self._evac(world)
        self.assertEqual([task.ship_id for task in tasks], [10])
        self.assertGreater(tasks[0].speed, 0)

    def test_weak_warship_evacs_from_strong_enemy(self):
        world = make_world(
            planets=[self._home()],
            ships=[
                make_ship(
                    30,
                    hull=2,
                    eng=7,
                    wbanks=4,
                    tube=2,
                    eleN=180,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, hull=13, x=190, y=100)],
        )
        tasks = self._evac(world)
        self.assertEqual([task.ship_id for task in tasks], [30])
        self.assertEqual(tasks[0].owner, "emergency")

    def test_hold_when_no_reachable_planet(self):
        # Safe world (140 ly from the contact) but 1 kt cannot pay the trip:
        # the honest answer is a hold/avoid directive, not silence.
        world = make_world(
            planets=[replace(make_planet(1), position=(50, 100))],
            ships=[
                make_ship(
                    10,
                    hull=15,
                    eng=7,
                    eleN=1,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        tasks = self._evac(world)
        self.assertEqual([task.ship_id for task in tasks], [10])
        hold = tasks[0]
        self.assertEqual(hold.speed, 0)
        self.assertIsNone(hold.waypoint)
        self.assertEqual(hold.target_id, 1)
        self.assertIn("hold and avoid", hold.reason)

    def test_zero_fuel_gets_no_directive(self):
        world = make_world(
            planets=[self._home()],
            ships=[
                make_ship(
                    10,
                    hull=15,
                    eng=7,
                    eleN=0,
                    xShip=150,
                    yShip=100,
                )
            ],
            targets=[make_target(100, hull=1, x=190, y=100)],
        )
        self.assertEqual(self._evac(world), [])

    def test_force_decision_thresholds_stay_combat_v1(self):
        self.assertEqual(evac_decision(150, 100), "defend")
        self.assertEqual(evac_decision(100, 100), "avoid")
        self.assertEqual(evac_decision(50, 100), "evac")


# ---------------------------------------------------------------------------
# 4. Convergence audit uses the same strength semantics
# ---------------------------------------------------------------------------
def _threat(**kwargs):
    values = {
        "target_id": 100,
        "owner": 2,
        "race": 2,
        "kind": "ship",
        "hull": 1,
        "firepower": 0,
        "position": (190, 100),
        "distance": 40.0,
        "severity": 0,
        "strength": 0.0,
    }
    values.update(kwargs)
    return SimpleNamespace(**values)


class ConvergenceStrengthTests(unittest.TestCase):
    def test_armed_scout_needs_defense(self):
        self.assertTrue(convergence._needs_defense(_threat(strength=0.8, severity=2)))

    def test_unarmed_freighter_does_not_need_defense(self):
        self.assertFalse(
            convergence._needs_defense(_threat(hull=15, strength=0.0, severity=2))
        )

    def test_strong_strength_is_serious_without_a_severity(self):
        self.assertTrue(
            convergence._needs_defense(
                _threat(strength=30.0, severity=0, distance=300.0)
            )
        )

    def test_immediate_threat_uses_strength(self):
        armed = SimpleNamespace(threats=[_threat(strength=0.8)])
        unarmed = SimpleNamespace(threats=[_threat(hull=15, strength=0.0)])
        self.assertTrue(convergence._immediate_threat(armed))
        self.assertFalse(convergence._immediate_threat(unarmed))

    def test_armed_threat_uses_strength(self):
        self.assertTrue(
            convergence._has_armed_threat(
                SimpleNamespace(threats=[_threat(strength=0.8)])
            )
        )
        self.assertFalse(
            convergence._has_armed_threat(
                SimpleNamespace(threats=[_threat(strength=0.0)])
            )
        )

    def test_evac_task_is_valid_for_a_strength_only_threat(self):
        from vgap_bot.military import MISSION_EXPLORE, ShipTask

        world = make_world(planets=[make_planet(1)])
        task = ShipTask(
            ship_id=10,
            role="scout",
            mission=MISSION_EXPLORE,
            waypoint=(100, 100),
            target_id=1,
            enemy=0,
            speed=7,
            reason="evac: contact near home; retreat to own planet #1",
            owner="emergency",
        )
        armed = SimpleNamespace(threats=[_threat(strength=0.8)])
        unarmed = SimpleNamespace(threats=[_threat(strength=0.0)])
        self.assertTrue(convergence._evac_task_valid(task, armed, world))
        self.assertFalse(convergence._evac_task_valid(task, unarmed, world))


if __name__ == "__main__":
    unittest.main()
