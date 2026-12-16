"""Regression tests for the 0x0B fuel-transfer halves (probe100, seed 1001).

A same-race ship-to-ship transfer is two absolute 0x0B values: the tanker's
decrease and the receiver's increase.  PHost nets them; one half alone is
materialized (or lost) fuel and drops the turn (``45 kt neutronium vanished
on ship 181``).  The pairing check must therefore run in every intent mode,
not only in the ledger ``enforce`` rollout, while a legitimate planet load
keeps its 0x0B (the 0x19 planet order is its other half).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vgap_bot.military import (
    CMD_FUEL,
    MISSION_EXPLORE,
    MISSION_GATHER_FUEL,
    PLANET_CARGO_N,
    ShipTask,
    task_commands,
)
from vgap_bot.model import Planet, RstFile, Ship
from vgap_bot.task_ledger import TaskLedger
from vgap_bot.world import GameMap, World, WorldPlanet, WorldShip


def make_planet(pid: int = 1, owner: int = 1, **kwargs) -> WorldPlanet:
    kwargs.setdefault("Id", pid)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("temp", 50)
    kwargs.setdefault("Chappy", 100)
    kwargs.setdefault("Nhappy", 100)
    return WorldPlanet(planet=Planet(**kwargs))


def make_ship(ship_id: int = 1, owner: int = 1, **kwargs) -> Ship:
    kwargs.setdefault("ID", ship_id)
    kwargs.setdefault("pNum", owner)
    kwargs.setdefault("xShip", 100)
    kwargs.setdefault("yShip", 100)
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


def task(
    ship_id: int,
    *,
    target_id: int = 0,
    fuel: int | None = None,
    fuel_give: int | None = None,
    fuel_target: int | None = None,
    load: dict[int, int] | None = None,
    planet_load: dict[int, int] | None = None,
    load_planet: int = 0,
    mission: int = MISSION_EXPLORE,
    reason: str = "task",
) -> ShipTask:
    return ShipTask(
        ship_id=ship_id,
        role="logistics",
        mission=mission,
        waypoint=None,
        target_id=target_id,
        enemy=0,
        speed=0,
        reason=reason,
        fuel=fuel,
        fuel_give=fuel_give,
        fuel_target=fuel_target,
        load=dict(load or {}),
        planet_load=dict(planet_load or {}),
        load_planet=load_planet,
    )


def fuel_orders(commands) -> dict[int, int]:
    return {
        command.target_id: command.params[0]
        for command in commands
        if command.code == CMD_FUEL
    }


class FuelHalfPairingTests(unittest.TestCase):
    def test_balanced_halves_emit_both_orders(self):
        giver = task(
            236, target_id=181, fuel=65, fuel_give=20, reason="hand fuel over"
        )
        receiver = task(
            181,
            mission=MISSION_GATHER_FUEL,
            fuel=0,
            fuel_target=45,
            reason="take fuel",
        )
        commands = task_commands([giver, receiver], decisions=[], turn=57, race=1)
        # 65 - 20 == 45 - 0: the two absolute values move the same fuel.
        self.assertEqual(fuel_orders(commands), {236: 20, 181: 45})

    def test_giver_without_receiver_emits_no_fuel_order(self):
        # The receiver's task was replaced by a plain hold without
        # fuel_target: the giving half must not reach the TRN alone.
        giver = task(
            236,
            target_id=181,
            fuel=65,
            fuel_give=20,
            load={CMD_FUEL: 20},
            reason="tanker #236: hand 45 kt fuel to dry #181",
        )
        hold = task(
            181,
            mission=MISSION_GATHER_FUEL,
            fuel=0,
            reason="hold: no paired transfer",
        )
        decisions: list = []
        commands = task_commands(
            [giver, hold], decisions=decisions, turn=57, race=1
        )
        self.assertEqual(fuel_orders(commands), {})
        self.assertFalse(
            any(
                decision.command.get("code") == CMD_FUEL
                for decision in decisions
            )
        )
        # No decision may claim the transfer was ordered.
        self.assertFalse(
            any(
                "giving half" in (decision.reason or "")
                for decision in decisions
            )
        )

    def test_receiver_without_giver_emits_no_fuel_order(self):
        receiver = task(
            181,
            mission=MISSION_GATHER_FUEL,
            fuel=0,
            fuel_target=45,
            load={CMD_FUEL: 45},
            reason="dry receiver",
        )
        decisions: list = []
        commands = task_commands(
            [receiver], decisions=decisions, turn=57, race=1
        )
        self.assertEqual(fuel_orders(commands), {})
        self.assertFalse(
            any(
                decision.command.get("code") == CMD_FUEL
                for decision in decisions
            )
        )

    def test_planet_load_with_explicit_planet_order_keeps_fuel(self):
        # A hull that still carries its pair fields but loads from a planet:
        # the 0x19 planet order is the other half, not a tanker.
        loader = task(
            1,
            target_id=0,
            fuel=20,
            fuel_target=120,
            load={CMD_FUEL: 120},
            planet_load={PLANET_CARGO_N: 880},
            load_planet=5,
            reason="load from #5",
        )
        commands = task_commands([loader], decisions=[], turn=10, race=1)
        self.assertEqual(fuel_orders(commands), {1: 120})
        self.assertTrue(any(c.code == PLANET_CARGO_N for c in commands))

    def test_planet_load_without_explicit_order_uses_world_stock(self):
        planet = make_planet(Id=5, owner=1, Nmined=1000)
        ship = make_ship(1, hull=15, eleN=20)
        world = make_world([planet], [ship], positions={5: (100, 100)})
        loader = task(
            1,
            fuel=20,
            fuel_target=120,
            load={CMD_FUEL: 120},
            load_planet=5,
            reason="load from #5",
        )
        commands = task_commands(
            [loader], decisions=[], turn=10, race=1, world=world
        )
        self.assertEqual(fuel_orders(commands), {1: 120})

    def test_planet_load_without_world_trusts_load_planet(self):
        loader = task(
            1,
            fuel=20,
            fuel_target=120,
            load_planet=5,
            reason="load from #5",
        )
        commands = task_commands([loader], decisions=[], turn=10, race=1)
        self.assertEqual(fuel_orders(commands), {1: 120})

    def test_planet_load_on_a_dry_planet_is_dropped(self):
        planet = make_planet(Id=5, owner=1, Nmined=0)
        ship = make_ship(1, hull=15, eleN=20)
        world = make_world([planet], [ship], positions={5: (100, 100)})
        loader = task(
            1,
            fuel=20,
            fuel_target=120,
            load={CMD_FUEL: 120},
            load_planet=5,
            reason="load from a dry #5",
        )
        commands = task_commands(
            [loader], decisions=[], turn=10, race=1, world=world
        )
        self.assertEqual(fuel_orders(commands), {})

    def test_giver_unloading_to_a_planet_is_not_a_transfer(self):
        unloader = task(
            1,
            fuel=100,
            fuel_give=50,
            load={CMD_FUEL: 50},
            planet_load={PLANET_CARGO_N: 1050},
            load_planet=5,
            reason="unload fuel to #5",
        )
        commands = task_commands([unloader], decisions=[], turn=10, race=1)
        self.assertEqual(fuel_orders(commands), {1: 50})

    def test_giver_unloading_to_a_planet_without_load_keeps_order(self):
        unloader = task(
            1,
            fuel=100,
            fuel_give=50,
            load_planet=5,
            reason="unload fuel to #5",
        )
        commands = task_commands([unloader], decisions=[], turn=10, race=1)
        self.assertEqual(fuel_orders(commands), {1: 50})

    def test_unbalanced_halves_emit_no_fuel_order(self):
        giver = task(236, target_id=181, fuel=100, fuel_give=80)
        receiver = task(
            181,
            mission=MISSION_GATHER_FUEL,
            fuel=0,
            fuel_target=100,
        )
        commands = task_commands(
            [giver, receiver], decisions=[], turn=57, race=1
        )
        # The giver loses 20, the receiver gains 100: not a transfer.
        self.assertEqual(fuel_orders(commands), {})

    def test_pairing_is_the_same_in_off_shadow_and_enforce(self):
        giver = task(236, target_id=181, fuel=65, fuel_give=20)
        receiver = task(
            181,
            mission=MISSION_GATHER_FUEL,
            fuel=0,
            fuel_target=45,
        )
        modes = (
            None,
            TaskLedger(mode="off", turn=5),
            TaskLedger(mode="shadow", turn=5),
            TaskLedger(mode="enforce", turn=5),
        )
        seen = []
        for ledger in modes:
            paired = fuel_orders(
                task_commands(
                    [giver, receiver],
                    decisions=[],
                    turn=5,
                    race=1,
                    ledger=ledger,
                )
            )
            lone = fuel_orders(
                task_commands(
                    [giver],
                    decisions=[],
                    turn=5,
                    race=1,
                    ledger=ledger,
                )
            )
            seen.append((paired, lone))
        self.assertEqual(
            seen,
            [({236: 20, 181: 45}, {})] * len(modes),
        )


if __name__ == "__main__":
    unittest.main()
