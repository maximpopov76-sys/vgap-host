"""Tests of the hull-role profile built from a ship list.

The fixtures are tiny synthetic ship lists written in the real ``.DAT``
layouts, so every expectation comes from data the test controls -- no hull
id or hull name of a real game is assumed anywhere.
"""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import vgap_bot.hull_roles as hull_roles
from vgap_bot.hull_roles import (
    CACHE_FILE_NAME,
    PHASE_ROLES,
    HullProfileError,
    hulls_for_phase,
    load_profile,
    recommended_engine,
    roles_needed,
    use_profile,
)
from vgap_bot.model import RstFile
from vgap_bot.world import World


# ---------------------------------------------------------------------------
# Synthetic .DAT files
# ---------------------------------------------------------------------------
def hull_record(
    name: str,
    *,
    mass: int = 100,
    tech: int = 5,
    cargo: int = 0,
    bays: int = 0,
    tubes: int = 0,
    beams: int = 0,
    engines: int = 2,
    cost: int = 100,
    t: int = 10,
    d: int = 10,
    m: int = 10,
    fuel: int = 100,
) -> bytes:
    """One 60-byte ``hullspec.dat`` record."""
    values = [
        0, 0, t, d, m, fuel, 0, engines, mass, tech, cargo, bays, tubes, beams, cost
    ]
    return name.encode("ascii")[:30].ljust(30, b"\0") + struct.pack("<15H", *values)


def engine_record(
    name: str,
    *,
    tech: int,
    cost: int = 10,
    fuel: tuple[int, ...] | None = None,
) -> bytes:
    """One 66-byte ``engspec.dat`` record."""
    values = fuel or (100, 400, 900, 1600, 2500, 3600, 4900, 6400, 8100)
    return (
        name.encode("ascii")[:20].ljust(20, b"\0")
        + struct.pack("<5H", cost, 1, 1, 1, tech)
        + struct.pack("<9I", *values)
    )


def truehull_bytes(rows: dict[int, list[int]]) -> bytes:
    """11 rows of 20 hull slots (40 bytes per race)."""
    raw = b""
    for race in range(1, 12):
        values = list(rows.get(race, []))[:20]
        values += [0] * (20 - len(values))
        raw += struct.pack("<20H", *values)
    return raw


def default_engines(count: int = 9) -> list[bytes]:
    """Engines 1..count; tech and warp-9 efficiency grow with the id."""
    return [
        engine_record(
            f"ENGINE {engine}",
            tech=engine,
            cost=engine * 10,
            fuel=(100, 400, 900, 1600, 2500, 3600, 4900, 6400, 100000 // engine),
        )
        for engine in range(1, count + 1)
    ]


def make_game(
    root: str | Path,
    hulls: list[bytes],
    *,
    engines: list[bytes] | None = None,
    rows: dict[int, list[int]] | None = None,
    hullfunc: str | None = None,
) -> Path:
    """Write a complete ship list into ``root/game`` and return the dir."""
    directory = Path(root) / "game"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "hullspec.dat").write_bytes(b"".join(hulls))
    (directory / "engspec.dat").write_bytes(
        b"".join(engines if engines is not None else default_engines())
    )
    (directory / "truehull.dat").write_bytes(
        truehull_bytes(
            rows if rows is not None else {1: list(range(1, len(hulls) + 1))}
        )
    )
    if hullfunc is not None:
        (directory / "hullfunc.txt").write_text(hullfunc)
    return directory


# ---------------------------------------------------------------------------
# Role model
# ---------------------------------------------------------------------------
class RoleModelTests(unittest.TestCase):
    def tearDown(self) -> None:
        use_profile(None)

    def test_multi_role_hull_is_scout_and_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [
                    hull_record(
                        "MULTI FREIGHTER",
                        mass=20,
                        cargo=500,
                        fuel=500,
                        engines=3,
                        cost=10,
                        tech=2,
                        beams=1,
                    ),
                    hull_record(
                        "HEAVY WARSHIP",
                        mass=500,
                        cargo=0,
                        fuel=200,
                        engines=4,
                        tubes=5,
                        beams=8,
                        cost=900,
                        tech=8,
                    ),
                    hull_record(
                        "BIG TANKER",
                        mass=100,
                        cargo=50,
                        fuel=900,
                        engines=2,
                        cost=200,
                    ),
                ],
            )
            profile = load_profile(directory, use_cache=False)
            roles = profile.roles(1)
            self.assertIn("scout", roles)
            self.assertIn("transport", roles)
            self.assertGreaterEqual(roles["scout"], hull_roles.ROLE_MIN_SCORE)
            self.assertGreaterEqual(roles["transport"], hull_roles.ROLE_MIN_SCORE)
            # The armed heavy hull is a combat ship, not a freighter.
            self.assertIn("combat", profile.roles(2))
            self.assertNotIn("transport", profile.roles(2))
            # The big tank is the tanker of this list.
            self.assertGreater(profile.roles(3)["tanker"], 0.8)
            self.assertGreater(
                profile.roles(3)["tanker"],
                profile.roles(1).get("tanker", 0.0),
            )

    def test_alchemy_hull_comes_from_hullfunc(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [
                    hull_record("FREIGHTER", cargo=200, fuel=200),
                    hull_record("ALCHEMY SHIP", cargo=100, fuel=300),
                ],
                hullfunc="Hull = 2\nFunction = Alchemy\nRacesAllowed = +\n",
            )
            profile = load_profile(directory, use_cache=False)
            self.assertEqual(profile.roles(2)["alchemy"], 1.0)
            self.assertNotIn("alchemy", profile.roles(1))

    def test_tanker_is_the_fuel_hull(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [
                    hull_record("SCOUT", mass=20, cargo=10, fuel=150, engines=1),
                    hull_record("TANKER", mass=90, cargo=20, fuel=900, engines=2),
                    hull_record("WARSHIP", mass=300, cargo=0, fuel=200, beams=6),
                ],
            )
            profile = load_profile(directory, use_cache=False)
            roles = profile.roles(2)
            self.assertIn("tanker", roles)
            self.assertGreater(roles["tanker"], 0.6)
            self.assertGreater(
                roles["tanker"], profile.roles(1).get("tanker", 0.0)
            )

    def test_race_availability_comes_from_truehull(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [hull_record("SHARED"), hull_record("ONE RACE")],
                rows={1: [1, 2], 3: [1]},
            )
            profile = load_profile(directory, use_cache=False)
            self.assertEqual(profile.races_for(1), (1, 3))
            self.assertEqual(profile.races_for(2), (1,))
            self.assertTrue(profile.can_build(1, 3))
            self.assertFalse(profile.can_build(2, 3))

    def test_engine_recommendation_respects_tech(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [hull_record("LIGHT HULL", mass=30, fuel=300, engines=9)],
            )
            profile = load_profile(directory, use_cache=False)
            # Warp-9 fuel falls with the engine id, so the fastest engine
            # the tech allows wins; Quantum Drive 7 at tech 7.
            self.assertEqual(
                recommended_engine(1, "scout", profile=profile, max_tech=7), 7
            )
            self.assertEqual(
                recommended_engine(1, "scout", profile=profile), 9
            )
            self.assertIsNone(
                recommended_engine(1, "scout", profile=profile, max_tech=0)
            )


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
class CacheTests(unittest.TestCase):
    def tearDown(self) -> None:
        use_profile(None)

    def test_cache_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [
                    hull_record("SCOUT", mass=20, fuel=300, engines=2),
                    hull_record("FREIGHTER", mass=80, cargo=600, fuel=300),
                ],
            )
            cache = Path(tmp) / "profile.json"
            first = load_profile(directory, cache_path=cache)
            self.assertTrue(cache.exists())
            payload = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(payload["fingerprint"], first.fingerprint)
            with mock.patch.object(
                hull_roles, "_build_profile", wraps=hull_roles._build_profile
            ) as build:
                second = load_profile(directory, cache_path=cache)
            build.assert_not_called()
            self.assertEqual(first, second)
            self.assertEqual(first.roles(2), second.roles(2))

    def test_fingerprint_change_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp, [hull_record("SCOUT", mass=20, fuel=300, engines=2)]
            )
            cache = Path(tmp) / "profile.json"
            first = load_profile(directory, cache_path=cache)
            # Changing a hull changes the MD5 of hullspec.dat.
            with (directory / "hullspec.dat").open("ab") as stream:
                stream.write(hull_record("NEW HULL", mass=90, cargo=300))
            with mock.patch.object(
                hull_roles, "_build_profile", wraps=hull_roles._build_profile
            ) as build:
                second = load_profile(directory, cache_path=cache)
            build.assert_called_once()
            self.assertNotEqual(first.fingerprint, second.fingerprint)
            self.assertEqual(len(second.hulls), 2)
            # The rewritten cache belongs to the new list.
            payload = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(payload["fingerprint"], second.fingerprint)

    def test_turn_one_writes_cache_and_turn_two_reads_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [
                    hull_record("SCOUT", mass=20, fuel=300, engines=2),
                    hull_record("FREIGHTER", mass=80, cargo=600, fuel=300),
                ],
            )
            rst_path = directory / "player1.rst"
            rst_path.write_bytes(b"")
            turn_one = World(
                player=1, turn=1, rst=RstFile(path=rst_path)
            )
            first = load_profile(turn_one)
            cache = directory / CACHE_FILE_NAME
            self.assertTrue(cache.exists())

            turn_two = World(
                player=1, turn=2, rst=RstFile(path=rst_path)
            )
            with mock.patch.object(
                hull_roles, "_build_profile", wraps=hull_roles._build_profile
            ) as build:
                second = load_profile(turn_two)
            build.assert_not_called()
            self.assertEqual(first, second)

            # A changed ship list invalidates the cache even on turn 2.
            with (directory / "hullspec.dat").open("ab") as stream:
                stream.write(hull_record("NEW HULL", mass=90, cargo=300))
            with mock.patch.object(
                hull_roles, "_build_profile", wraps=hull_roles._build_profile
            ) as build:
                third = load_profile(turn_two)
            build.assert_called_once()
            self.assertNotEqual(second.fingerprint, third.fingerprint)

    def test_missing_shiplist_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(HullProfileError):
                load_profile(tmp, use_cache=False)


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------
class PhaseTests(unittest.TestCase):
    def tearDown(self) -> None:
        use_profile(None)

    def test_roles_needed(self):
        self.assertEqual(roles_needed("initial-expansion"), ("scout", "colonizer"))
        self.assertIn("war", PHASE_ROLES)
        with self.assertRaises(ValueError):
            roles_needed("no-such-phase")

    def test_two_shiplists_choose_different_hulls(self):
        scout = hull_record("SCOUT", mass=20, cargo=20, fuel=300, engines=1)
        small = hull_record(
            "SMALL FREIGHTER", mass=40, cargo=100, fuel=200, engines=1, cost=60
        )
        medium = hull_record(
            "MEDIUM FREIGHTER", mass=80, cargo=300, fuel=300, engines=2
        )
        large = hull_record(
            "LARGE FREIGHTER", mass=150, cargo=1200, fuel=600, engines=4
        )
        warship = hull_record(
            "WARSHIP", mass=400, cargo=0, fuel=200, beams=6, cost=900
        )
        with (
            tempfile.TemporaryDirectory() as full,
            tempfile.TemporaryDirectory() as cut,
        ):
            profile_full = load_profile(
                make_game(full, [scout, small, medium, large, warship]),
                use_cache=False,
            )
            # Same list without the medium freighter, and the large one
            # moved to another hull id: selection must follow the data.
            profile_cut = load_profile(
                make_game(cut, [large, scout, small, warship]),
                use_cache=False,
            )
        choices_full = hulls_for_phase("logistics", profile=profile_full)
        choices_cut = hulls_for_phase("logistics", profile=profile_cut)
        names_full = {choice.name for choice in choices_full}
        names_cut = {choice.name for choice in choices_cut}
        self.assertIn("MEDIUM FREIGHTER", names_full)
        self.assertNotIn("MEDIUM FREIGHTER", names_cut)
        self.assertIn("LARGE FREIGHTER", names_full)
        self.assertIn("LARGE FREIGHTER", names_cut)
        # The large freighter sits at a different hull id in the two lists;
        # nothing in the selector knows either id.
        ids_full = {choice.name: choice.hull_id for choice in choices_full}
        ids_cut = {choice.name: choice.hull_id for choice in choices_cut}
        self.assertNotEqual(ids_full["LARGE FREIGHTER"], ids_cut["LARGE FREIGHTER"])
        for choice in choices_cut:
            hull = profile_cut.hulls[choice.hull_id]
            self.assertEqual(choice.name, hull.name)

    def test_race_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_game(
                tmp,
                [
                    hull_record("RACE ONE FREIGHTER", cargo=800, fuel=400),
                    hull_record("RACE TWO FREIGHTER", cargo=800, fuel=400),
                ],
                rows={1: [1], 2: [2]},
            )
            profile = load_profile(directory, use_cache=False)
            names = {
                choice.name
                for choice in hulls_for_phase(
                    "logistics", profile=profile, race=2
                )
            }
            self.assertEqual(names, {"RACE TWO FREIGHTER"})


if __name__ == "__main__":
    unittest.main()
