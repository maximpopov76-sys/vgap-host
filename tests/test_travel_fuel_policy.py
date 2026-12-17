import math
import unittest

from tests.test_bot_military import make_ship, make_planet
from vgap_bot.military import (
    _travel_warp,
    fuel_mining_rate,
    fuel_usage,
    optimal_warp,
    route_fuel,
)


class OptimalWarpTests(unittest.TestCase):
    def test_none_and_non_positive(self):
        self.assertEqual(optimal_warp(None), 0)
        self.assertEqual(optimal_warp(0), 0)
        self.assertEqual(optimal_warp(1), 0)

    def test_distances_1_to_81(self):
        for distance in range(2, 82):
            expected = 2
            for warp in range(2, 10):
                if warp * warp >= distance:
                    expected = warp
                    break
            self.assertEqual(
                optimal_warp(distance), expected, msg=f"distance={distance}"
            )

    def test_distances_82_to_200(self):
        for distance in range(82, 201):
            best = None
            for warp in range(2, 10):
                turns = math.ceil(distance / (warp * warp))
                key = (turns, warp)
                if best is None or key < best[0]:
                    best = (key, warp)
            self.assertEqual(
                optimal_warp(distance), best[1], msg=f"distance={distance}"
            )


class TravelWarpPolicyTests(unittest.TestCase):
    def test_never_returns_slower_than_minimal_to_save_fuel(self):
        ship = make_ship(1, hull=15, eleN=100)
        # 100 ly needs 2 turns at warp 8/9; neither is affordable with 100 kt.
        # The old code slowed down to warp 7 (3 turns) -- forbidden now.
        self.assertEqual(_travel_warp(ship, 100, urgent=True), 0)

    def test_equal_turns_keep_cheaper_warp(self):
        ship = make_ship(1, hull=15, eleN=5000)
        self.assertEqual(_travel_warp(ship, 90, urgent=False), 7)


class RouteFuelTests(unittest.TestCase):
    def test_unknown_target_adds_twenty_percent(self):
        ship = make_ship(1, hull=15, eleN=0)
        result = route_fuel(ship, 10, 4)
        burn = fuel_usage(ship, 10, 4)
        self.assertEqual(result, math.ceil(burn * 1.2))
        self.assertEqual(result.burn_back, 0)

    def test_unknown_never_less_than_one_way(self):
        ship = make_ship(1, hull=15, eleN=1000)
        result = route_fuel(ship, 10, 4)
        burn = fuel_usage(ship, 10, 4)
        self.assertGreaterEqual(result, burn)

    def test_known_round_trip_with_forecast(self):
        planet = make_planet(1, owner=1, Nmined=5, Nground=1000, mines=10, Ndens=50)
        ship = make_ship(1, hull=15, eleN=0)
        turns = 2
        result = route_fuel(ship, 10, 4, planet=planet, turns=turns)
        rate = fuel_mining_rate(planet)
        forecast = min(5 + rate * turns, planet.ground("N"))
        self.assertEqual(result.forecast, forecast)
        self.assertEqual(result.burn_back, result.burn_out)

    def test_known_mining_cap(self):
        ship = make_ship(1, hull=15, eleN=0)
        result = route_fuel(
            ship, 10, 4, surface_fuel=5, mining_rate=5, turns=2, core_reserve=6
        )
        self.assertEqual(result.forecast, 6)

    def test_known_minimum_outbound_plus_margin(self):
        ship = make_ship(1, hull=15, eleN=0)
        result = route_fuel(ship, 10, 4, surface_fuel=1000, mining_rate=0, turns=1)
        burn_out = fuel_usage(ship, 10, 4)
        self.assertGreaterEqual(result, burn_out + math.ceil(burn_out * 0.2))

    def test_fixed_point_mass_increase(self):
        # A large required load must keep the burn consistent with the
        # loaded fuel mass (no stale low-mass burn).
        ship = make_ship(1, hull=15, eleN=0)
        result = route_fuel(ship, 50, 9, surface_fuel=0, mining_rate=0, turns=1)
        extra = max(0, int(result) - 0)
        burn = fuel_usage(ship, 50, 9, extra_fuel=extra)
        self.assertLessEqual(burn, int(result))

    def test_return_params(self):
        ship = make_ship(1, hull=15, eleN=0)
        result = route_fuel(
            ship, 10, 4, return_distance=20, return_warp=5, surface_fuel=0,
            mining_rate=0, turns=1
        )
        self.assertGreaterEqual(result.burn_back, fuel_usage(ship, 20, 5))


if __name__ == "__main__":
    unittest.main()
