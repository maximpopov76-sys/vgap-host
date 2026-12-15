"""Tests for the (State, Action) normalizer (``bots.tools.vpa_normalize``).

Unit tests build synthetic :class:`vpa_normalize.Snapshot` structures (and one
small synthetic VPA database) so no game data is needed.  The integration test
runs only when ``VPANORM_BASES_DIR`` points at a directory with real
``VPA*.DB`` files, for example an unpacked copy of the DOS_F collection.
"""

from __future__ import annotations

import json
import os
import struct
import unittest
from pathlib import Path

from bots.tools import vpa_normalize as vn
from bots.tools import vpadb


# ---------------------------------------------------------------------------
# synthetic snapshots
# ---------------------------------------------------------------------------

def planet(owner: int = 1, *, when: int = 1, mines: int = 0,
           factories: int = 0, defense: int = 0, Ctax: int = 0,
           Ntax: int = 0, build: int = 0, funds: int = 0,
           colonists: int = 0) -> dict:
    return {
        "when": when, "owner": owner, "mines": mines,
        "factories": factories, "defense": defense, "Ctax": Ctax,
        "Ntax": Ntax, "build": build, "funds": funds,
        "colonists": colonists,
    }


def ship(owner: int = 1, *, when: int = 1, x: int = 10, y: int = 10,
         wx: int = -1, wy: int = -1, warp: int = 0, mission: int = 0,
         fuel: int = 100, hull: int = 1, name: str = "Ship",
         T: int = 0, D: int = 0, M: int = 0, Sup: int = 0,
         colonists: int = 0, CN: int = 0, TN: int = 0) -> dict:
    return {
        "when": when, "owner": owner, "x": x, "y": y, "wx": wx, "wy": wy,
        "warp": warp, "mission": mission, "fuel": fuel, "hull": hull,
        "name": name, "T": T, "D": D, "M": M, "Sup": Sup,
        "colonists": colonists, "CN": CN, "TN": TN,
    }


def base(owner: int = 1, *, when: int = 1, defense: int = 0,
         fighters: int = 0, El: int = 5, Hl: int = 5, Wl: int = 5,
         Tl: int = 5, cHl: int = 0, order: int = 0) -> dict:
    return {
        "when": when, "owner": owner, "defense": defense,
        "fighters": fighters, "El": El, "Hl": Hl, "Wl": Wl, "Tl": Tl,
        "cHl": cHl, "order": order,
    }


def snap(turn: int, *, race: int = 1, planets: dict | None = None,
         ships: dict | None = None, bases: dict | None = None,
         score: dict | None = None, has_planets: bool = True,
         has_ships: bool = True, has_bases: bool = True) -> vn.Snapshot:
    return vn.Snapshot(
        turn=turn, stamp=f"01-01-2000{turn:02d}:00:00", race=race,
        planets=planets or {}, ships=ships or {}, bases=bases or {},
        score=score, has_planets=has_planets, has_ships=has_ships,
        has_bases=has_bases)


def types(actions: list[dict]) -> list[str]:
    return [a["type"] for a in actions]


def by_type(actions: list[dict]) -> dict[str, dict]:
    return {a["type"]: a for a in actions}


# ---------------------------------------------------------------------------
# planet actions
# ---------------------------------------------------------------------------

class PlanetActionTests(unittest.TestCase):
    def test_build_and_lose_structures(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(mines=10, factories=5, defense=2)}),
            snap(2, planets={1: planet(when=2, mines=15, factories=4, defense=2)}))
        got = by_type(actions)
        self.assertEqual(got["build_mines"]["delta"], 5)
        self.assertEqual(got["lose_factories"]["delta"], -1)
        self.assertNotIn("build_defense", got)

    def test_unknown_fields_are_ignored(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(when=1, mines=-1)}),
            snap(2, planets={1: planet(when=2, mines=7)}))
        self.assertEqual(actions, [])

    def test_stale_snapshot_is_ignored(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(when=5, mines=10)}),
            snap(2, planets={1: planet(when=5, mines=99)}))
        self.assertEqual(actions, [])

    def test_tax_and_build_order(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(when=1, Ctax=0, Ntax=3, build=1)}),
            snap(2, planets={1: planet(when=2, Ctax=10, Ntax=3, build=2)}))
        got = by_type(actions)
        self.assertEqual(got["set_tax"]["delta"], {"from": 0, "to": 10})
        self.assertEqual(got["set_planet_build"]["delta"],
                         {"from": 1, "to": 2})
        self.assertNotIn("set_native_tax", got)

    def test_colonization_and_loss(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(owner=0), 2: planet(owner=1)}),
            snap(2, planets={1: planet(owner=1, when=2),
                             2: planet(owner=2, when=2)}))
        got = by_type(actions)
        self.assertEqual(got["colonize"]["delta"], {"from": 0, "to": 1})
        self.assertEqual(got["planet_lost"]["delta"], {"from": 1, "to": 2})

    def test_planet_absent_from_one_snapshot(self):
        actions = vn.diff_snapshots(
            snap(1, planets={}),
            snap(2, planets={7: planet(owner=1)}))
        self.assertEqual(types(actions), ["colonize"])
        self.assertEqual(actions[0]["delta"], {"from": None, "to": 1})

        actions = vn.diff_snapshots(
            snap(3, planets={7: planet(owner=1)}),
            snap(4, planets={}))
        self.assertEqual(types(actions), ["planet_lost"])
        self.assertEqual(actions[0]["delta"], {"from": 1, "to": None})

    def test_missing_planet_block_is_not_a_mass_loss(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(owner=1)}),
            snap(2, planets={}, has_planets=False))
        self.assertEqual(actions, [])

    def test_unconfirmed_owner_change(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(owner=-1)}),
            snap(2, planets={1: planet(owner=1, when=2)}))
        self.assertEqual(types(actions), ["colonize_unconfirmed"])

    def test_foreign_owner_change_is_observed(self):
        actions = vn.diff_snapshots(
            snap(1, planets={1: planet(owner=2)}),
            snap(2, planets={1: planet(owner=3, when=2)}))
        self.assertEqual(types(actions), ["foreign_owner_change"])


# ---------------------------------------------------------------------------
# ship actions
# ---------------------------------------------------------------------------

class ShipActionTests(unittest.TestCase):
    def test_build_move_fuel_and_load(self):
        actions = vn.diff_snapshots(
            snap(1, ships={1: ship(x=10, y=10, fuel=100, when=1)}),
            snap(2, ships={1: ship(x=12, y=8, fuel=90, T=10, when=2),
                           2: ship(hull=7, name="New")}))
        got = {}
        for action in actions:
            got.setdefault(action["type"], []).append(action)
        self.assertEqual(got["build_ship"][0]["target"],
                         {"kind": "ship", "id": 2})
        move = got["move_ship"][0]["delta"]
        self.assertEqual((move["dx"], move["dy"]), (2, -2))
        self.assertEqual(got["fuel_change"][0]["delta"], -10)
        self.assertEqual(got["load_cargo"][0]["delta"], {"T": 10})

    def test_unload_and_transfer_cargo(self):
        actions = vn.diff_snapshots(
            snap(1, ships={1: ship(T=20, when=1), 2: ship(T=5, when=1)}),
            snap(2, ships={1: ship(T=5, D=3, when=2),
                           2: ship(T=0, when=2)}))
        got = by_type(actions)
        self.assertEqual(got["transfer_cargo"]["delta"], {"T": -15, "D": 3})
        self.assertEqual(got["unload_cargo"]["delta"], {"T": -5})

    def test_transfer_orders(self):
        actions = vn.diff_snapshots(
            snap(1, ships={1: ship(CN=0, when=1)}),
            snap(2, ships={1: ship(CN=5, when=2)}))
        self.assertEqual(types(actions), ["set_transfer_order"])
        self.assertEqual(actions[0]["delta"],
                         {"CN": {"from": 0, "to": 5}})

    def test_ship_lost_and_acquired(self):
        actions = vn.diff_snapshots(
            snap(1, ships={1: ship(owner=1), 2: ship(owner=2)}),
            snap(2, ships={1: ship(owner=2, when=2),
                           2: ship(owner=1, when=2)}))
        got = by_type(actions)
        self.assertEqual(got["ship_lost"]["target"]["id"], 1)
        self.assertEqual(got["ship_acquired"]["target"]["id"], 2)

    def test_stale_ship_snapshot_is_ignored(self):
        actions = vn.diff_snapshots(
            snap(1, ships={1: ship(when=4, x=1)}),
            snap(2, ships={1: ship(when=4, x=9)}))
        self.assertEqual(actions, [])


# ---------------------------------------------------------------------------
# base actions
# ---------------------------------------------------------------------------

class BaseActionTests(unittest.TestCase):
    def test_build_and_upgrade_base(self):
        actions = vn.diff_snapshots(
            snap(1, bases={1: base(defense=10, fighters=5, El=5, cHl=0)}),
            snap(2, bases={1: base(when=2, defense=20, fighters=2, El=6,
                                   cHl=3)}))
        got = by_type(actions)
        self.assertEqual(got["build_base_defense"]["delta"], 10)
        self.assertEqual(got["lose_fighters"]["delta"], -3)
        self.assertEqual(got["base_tech_up"]["delta"],
                         {"field": "El", "from": 5, "to": 6})
        self.assertEqual(got["set_build_queue"]["delta"],
                         {"cHl": {"from": 0, "to": 3}})

    def test_new_and_lost_base(self):
        actions = vn.diff_snapshots(
            snap(1, bases={1: base(owner=1)}),
            snap(2, bases={2: base(owner=1)}))
        got = by_type(actions)
        self.assertEqual(got["build_base"]["target"]["id"], 2)
        self.assertEqual(got["base_lost"]["target"]["id"], 1)

    def test_tech_down_is_negative_stat(self):
        records = list(vn.normalize_turns(
            [_turn(1, base(El=6), tag="BASE"),
             _turn(2, base(El=5, when=2), tag="BASE")], 1))
        stats = vn.summarize(records)
        self.assertEqual(stats["negative_deltas"].get("base_tech_down"), 1)
        self.assertIn("base_tech_down.value",
                      stats["negative_fields"])


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------

class StateTests(unittest.TestCase):
    def test_state_only_own_entities_and_derived_values(self):
        s = snap(3, planets={1: planet(owner=1, funds=100),
                             2: planet(owner=2, funds=999),
                             3: planet(owner=-1)},
                 ships={1: ship(owner=1), 2: ship(owner=2)},
                 bases={1: base(owner=1, El=5), 2: base(owner=1, El=8),
                        3: base(owner=4)},
                 score={"planets": 1, "combat_ships": 2,
                        "freighters": 3, "bases": 4})
        state = vn.state_from_snapshot(s)
        self.assertEqual([p["id"] for p in state["planets"]], [1])
        self.assertEqual([p["id"] for p in state["ships"]], [1])
        self.assertEqual([b["id"] for b in state["bases"]], [1, 2])
        self.assertEqual(state["credits"], 100)
        self.assertEqual(state["tech"]["engines"], 8)
        self.assertEqual(state["contacts"],
                         {"planets": {"2": 1}, "ships": {"2": 1},
                          "bases": {"4": 1}})
        self.assertEqual(state["score"]["bases"], 4)

    def test_no_funds_or_bases_gives_none(self):
        state = vn.state_from_snapshot(
            snap(1, planets={1: planet(owner=1, funds=-1)}))
        self.assertIsNone(state["credits"])
        self.assertIsNone(state["tech"])


# ---------------------------------------------------------------------------
# driver details
# ---------------------------------------------------------------------------

class DriverTests(unittest.TestCase):
    def test_race_from_file_name(self):
        self.assertEqual(vn.load_race_from_name("VPA3.DB"), 3)
        self.assertEqual(vn.load_race_from_name("dir/vpa11.db"), 11)
        self.assertIsNone(vn.load_race_from_name("VPA6_LOC.DB"))

    def test_span_on_turn_gap(self):
        actions = vn.diff_snapshots(
            snap(5, planets={1: planet(mines=1)}),
            snap(8, planets={1: planet(when=8, mines=4)}))
        self.assertEqual(actions[0]["span"], 3)

    def test_first_turn_has_no_actions(self):
        records = list(vn.normalize_turns(
            [_turn(1, planet(owner=1))], 1))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["actions"], [])
        self.assertEqual(records[0]["meta"]["turn"], 1)
        self.assertEqual(records[0]["meta"]["race"], 1)

    def test_report_is_attached_to_every_record(self):
        records = list(vn.normalize_turns(
            [_turn(1), _turn(2)], 1, report="hello"))
        self.assertTrue(all(r["report_raw"] == "hello" for r in records))


# ---------------------------------------------------------------------------
# synthetic database end to end
# ---------------------------------------------------------------------------

MAGIC = b"VPA Database\r\n"
STAMP = b"01-02-200012:34:56"


def dblock(tag: bytes, number: int, payload: bytes) -> bytes:
    return tag + struct.pack("<IH", len(payload), number) + payload


def turn_bytes(number: int, blocks: tuple[bytes, ...] = (),
               scores: list[int] | None = None) -> bytes:
    payload = b"".join(blocks)
    score = scores if scores is not None else [0] * 44
    return (b"TURN" + struct.pack("<IH", len(payload), number)
            + STAMP.ljust(18, b"\x00") + struct.pack("<44h", *score)
            + payload)


def database(*turns: bytes) -> bytes:
    return MAGIC + b"\x06" + b"".join(turns)


def planet_rec(pid: int, *, owner: int = 1, when: int = 1, mines: int = 0,
               factories: int = 0, defense: int = 0, funds: int = 0,
               Ctax: int = 0) -> bytes:
    rec = bytearray(87)
    struct.pack_into("<h", rec, 2, when)
    struct.pack_into("<h", rec, 4, owner)
    struct.pack_into("<h", rec, 9, mines)
    struct.pack_into("<h", rec, 11, factories)
    struct.pack_into("<h", rec, 13, defense)
    struct.pack_into("<i", rec, 39, funds)
    struct.pack_into("<h", rec, 67, Ctax)
    return struct.pack("<h", pid) + bytes(rec)


def ship_rec(sid: int, *, owner: int = 1, when: int = 1, x: int = 10,
             y: int = 10, fuel: int = 100, hull: int = 1,
             T: int = 0) -> bytes:
    rec = bytearray(121)
    struct.pack_into("<h", rec, 0, when)
    struct.pack_into("<h", rec, 2, owner)
    struct.pack_into("<h", rec, 13, x)
    struct.pack_into("<h", rec, 15, y)
    struct.pack_into("<h", rec, 19, hull)
    rec[45:49] = b"Test"
    struct.pack_into("<h", rec, 65, fuel)
    struct.pack_into("<h", rec, 67, T)
    return struct.pack("<h", sid) + bytes(rec)


def base_rec(bid: int, *, owner: int = 1, when: int = 1, defense: int = 0,
             fighters: int = 0, El: int = 5) -> bytes:
    rec = bytearray(154)
    struct.pack_into("<h", rec, 0, owner)
    struct.pack_into("<h", rec, 2, defense)
    struct.pack_into("<h", rec, 6, El)
    struct.pack_into("<h", rec, 132, fighters)
    return struct.pack("<h", bid) + bytes(rec)


class SyntheticDatabaseTests(unittest.TestCase):
    def test_normalize_two_turns(self):
        data = database(
            turn_bytes(1, (
                dblock(b"PLAN", 1, planet_rec(1, mines=10, funds=100)),
                dblock(b"SHIP", 1, ship_rec(1)),
                dblock(b"BASE", 1, base_rec(1, defense=5)),
            ), scores=[11, 12, 13, 14] + [0] * 40),
            turn_bytes(2, (
                dblock(b"PLAN", 1, planet_rec(
                    1, when=2, mines=12, funds=150, Ctax=10)),
                dblock(b"SHIP", 2, ship_rec(1, when=2, x=12, y=8,
                                            fuel=90, T=5)
                       + ship_rec(2, hull=7)),
                dblock(b"BASE", 1, base_rec(1, defense=10, fighters=3,
                                            El=6)),
            )),
        )
        records, stats = vn.normalize_db(data, race=1)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["actions"], [])
        self.assertEqual(records[0]["state"]["credits"], 100)
        self.assertEqual(records[0]["state"]["score"]["planets"], 11)
        actions = records[1]["actions"]
        got = by_type(actions)
        for typ in ("build_mines", "set_tax", "move_ship", "fuel_change",
                    "load_cargo", "build_ship", "build_base_defense",
                    "base_tech_up", "build_fighters"):
            self.assertIn(typ, got, actions)
        self.assertEqual(stats["turns"], 2)
        self.assertEqual(stats["actions"], len(actions))
        # every record must be JSON serializable
        json.dumps(records, ensure_ascii=False)


# ---------------------------------------------------------------------------
# helpers for turn objects used by unit tests
# ---------------------------------------------------------------------------

def _turn(number: int, *entity_fields: dict,
          tag: str = "PLAN") -> vpadb.Turn:
    records = [vpadb.Record(i + 1, b"", fields)
               for i, fields in enumerate(entity_fields)]
    block = vpadb.Block(tag, 89, len(records), 0, records=records)
    return vpadb.Turn(number, f"01-01-2000{number:02d}:00:00", b"",
                      tuple(vpadb.Score(0, 0, 0, 0) for _ in range(11)),
                      0, 0, [block])


# ---------------------------------------------------------------------------
# optional integration test on real data
# ---------------------------------------------------------------------------

class RealDataTests(unittest.TestCase):
    """Runs only when VPANORM_BASES_DIR points at real (unpacked) bases."""

    @unittest.skipUnless(os.environ.get("VPANORM_BASES_DIR"),
                         "VPANORM_BASES_DIR not set")
    def test_normalize_collection_sample(self):
        root = Path(os.environ["VPANORM_BASES_DIR"])
        dbs = sorted(root.rglob("VPA*.DB"))
        self.assertTrue(dbs, f"no VPA*.DB under {root}")
        for path in dbs[:5]:
            race = vn.load_race_from_name(path)
            if race is None:
                continue
            records, stats = vn.normalize_db(path, race, recover=True)
            self.assertTrue(records, path)
            self.assertEqual(stats["turns"], len(records), path)
            self.assertEqual(
                [r["meta"]["turn"] for r in records],
                sorted(r["meta"]["turn"] for r in records), path)
            for record in records:
                self.assertEqual(set(record),
                                 {"meta", "state", "actions"}, path)
                self.assertEqual(record["meta"]["race"], race)
                json.dumps(record, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
