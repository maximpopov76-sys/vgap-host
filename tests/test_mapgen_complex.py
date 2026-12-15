"""Tests for the XYPlan map generator core (universe types 7-11).

The tests check the laws from the passport (§14.5) by properties, not by
comparing to the DOS reference files: invariants (500 unique points, field,
checksums), the specific formation law of every type and option validation.
"""

from __future__ import annotations

import math
import random
import unittest
from collections import Counter

from vgap_host import mapgen
from vgap_host.universe import base, t08_cirrus, t09_ripples, t10_honeycomb

TYPES = range(7, 12)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def gen(
    universe_type: int = 7,
    seed: int = 42,
    *,
    adjust: bool = True,
    mix: bool = False,
    advanced: dict | None = None,
    ring_size: int = 800,
    players: int = 11,
) -> mapgen.MapResult:
    return mapgen.generate(
        mapgen.MapSpec(
            universe_type=universe_type,
            seed=seed,
            ring_size=ring_size,
            players=players,
            adjust_checksum=adjust,
            mix_numbers=mix,
            advanced=dict(advanced or {}),
        )
    )


def points(result: mapgen.MapResult) -> list[tuple[int, int]]:
    return [(x, y) for x, y, _ in result.entries]


def radii(result: mapgen.MapResult) -> list[float]:
    return [math.hypot(x - 2000, y - 2000) for x, y in points(result)]


def component_groups(
    pts: list[tuple[int, int]], threshold: float
) -> list[list[int]]:
    """Groups of indices of the graph 'distance <= threshold' components."""
    n = len(pts)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    limit = threshold * threshold
    for i in range(n):
        xi, yi = pts[i]
        for j in range(i + 1, n):
            xj, yj = pts[j]
            if (xi - xj) ** 2 + (yi - yj) ** 2 <= limit:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[ri] = rj
    groups: dict[int, list[int]] = {}
    for index in range(n):
        groups.setdefault(find(index), []).append(index)
    return list(groups.values())


def group_centers(
    pts: list[tuple[int, int]], groups: list[list[int]]
) -> list[tuple[float, float]]:
    return [
        (
            sum(pts[i][0] for i in group) / len(group),
            sum(pts[i][1] for i in group) / len(group),
        )
        for group in groups
    ]


def segment_distance(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
) -> float:
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def assert_overlays_shift_with_checksum(
    testcase: unittest.TestCase,
    universe_type: int,
    seed: int = 5,
    advanced: dict | None = None,
) -> None:
    """Overlays translate by the rounded mean shift of the adjusted planets."""
    plain = gen(universe_type, seed=seed, adjust=False, advanced=advanced)
    adjusted = gen(universe_type, seed=seed, adjust=True, advanced=advanced)
    testcase.assertEqual(len(plain.overlays), len(adjusted.overlays))
    mean_plain_x = sum(x for x, _ in plain.visible) / len(plain.visible)
    mean_plain_y = sum(y for _, y in plain.visible) / len(plain.visible)
    mean_adj_x = sum(x for x, _ in adjusted.visible) / len(adjusted.visible)
    mean_adj_y = sum(y for _, y in adjusted.visible) / len(adjusted.visible)
    dx = base.round_half_up(mean_adj_x - mean_plain_x)
    dy = base.round_half_up(mean_adj_y - mean_plain_y)
    for before, after in zip(plain.overlays, adjusted.overlays):
        testcase.assertEqual(before["kind"], after["kind"])
        if before["kind"] == "circle":
            testcase.assertAlmostEqual(after["x"] - before["x"], dx)
            testcase.assertAlmostEqual(after["y"] - before["y"], dy)
            testcase.assertEqual(after["r"], before["r"])
        else:
            testcase.assertAlmostEqual(after["x1"] - before["x1"], dx)
            testcase.assertAlmostEqual(after["y1"] - before["y1"], dy)
            testcase.assertAlmostEqual(after["x2"] - before["x2"], dx)
            testcase.assertAlmostEqual(after["y2"] - before["y2"], dy)


# ---------------------------------------------------------------------------
# Invariants shared by types 7..11
# ---------------------------------------------------------------------------
class CommonInvariantTests(unittest.TestCase):
    def test_500_unique_points_inside_the_field(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                result = gen(universe_type, seed=7)
                pts = points(result)
                self.assertEqual(len(result.entries), 500)
                self.assertEqual(len(result.visible), 500)
                self.assertEqual(len(set(pts)), 500)
                self.assertEqual(set(result.visible), set(pts))
                for x, y in pts:
                    self.assertGreaterEqual(x, 1001)
                    self.assertLessEqual(x, 2999)
                    self.assertGreaterEqual(y, 1001)
                    self.assertLessEqual(y, 2999)

    def test_checksum_is_exact_when_adjusting(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                result = gen(universe_type, seed=3)
                self.assertEqual(result.checksum_mode, "exact")
                self.assertEqual(result.sum_x, mapgen.TARGET_SUM_X)
                self.assertEqual(result.sum_y, mapgen.TARGET_SUM_Y)
                self.assertEqual(
                    sum(x for x, _, _ in result.entries), mapgen.TARGET_SUM_X
                )
                self.assertEqual(
                    sum(y for _, y, _ in result.entries), mapgen.TARGET_SUM_Y
                )

    def test_eleven_homes(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                result = gen(universe_type, seed=11)
                self.assertEqual(len(result.homes), 11)
                self.assertEqual(len(set(result.homes)), 11)
                for home in result.homes:
                    self.assertGreaterEqual(home, 0)
                    self.assertLess(home, 500)

    def test_seed_determinism(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                first = gen(universe_type, seed=99)
                second = gen(universe_type, seed=99)
                other = gen(universe_type, seed=100)
                self.assertEqual(first.entries, second.entries)
                self.assertEqual(first.homes, second.homes)
                self.assertNotEqual(first.visible, other.visible)


# ---------------------------------------------------------------------------
# Type 7 - Domains
# ---------------------------------------------------------------------------
class Type7DomainsTests(unittest.TestCase):
    def _domains(self) -> tuple[list[tuple[int, int]], list[list[int]]]:
        pts = points(gen(7))
        groups = [
            group for group in component_groups(pts, 60.0) if len(group) >= 20
        ]
        return pts, groups

    def test_eleven_dense_domains(self):
        _, groups = self._domains()
        self.assertEqual(len(groups), 11)
        for group in groups:
            self.assertGreaterEqual(len(group), 22)
            self.assertLessEqual(len(group), 32)

    def test_no_free_planets_inside_domains(self):
        pts, groups = self._domains()
        self.assertEqual(len(groups), 11)
        for cx, cy in group_centers(pts, groups):
            inside = sum(
                1 for x, y in pts if math.hypot(x - cx, y - cy) <= 100.0
            )
            # 25 planets of the domain; more would mean free planets inside.
            self.assertGreaterEqual(inside, 20)
            self.assertLessEqual(inside, 32)

    def test_overlays_are_domain_circles(self):
        result = gen(7, seed=3, adjust=False)
        self.assertEqual(len(result.overlays), 11)
        for item in result.overlays:
            self.assertEqual(item["kind"], "circle")
            self.assertEqual(item["style"], "dashed")
            self.assertEqual(item["role"], "domain")
            self.assertEqual(item["r"], 100.0)

    def test_overlay_radius_is_an_option(self):
        result = gen(7, seed=3, advanced={"domain_radius": 80.0})
        self.assertEqual(len(result.overlays), 11)
        self.assertTrue(all(item["r"] == 80.0 for item in result.overlays))

    def test_overlays_shift_with_checksum(self):
        assert_overlays_shift_with_checksum(self, 7)


# ---------------------------------------------------------------------------
# Type 8 - Cirrus
# ---------------------------------------------------------------------------
class Type8CirrusTests(unittest.TestCase):
    def test_hundred_stamps_of_five(self):
        sizes = Counter(len(group) for group in component_groups(points(gen(8)), 25.0))
        self.assertEqual(sizes, Counter({5: 100}))

    def test_every_stamp_has_the_same_glyph(self):
        # Without the checksum fit the stamps are only rounded (deviation <= 1).
        pts = points(gen(8, adjust=False))
        glyph = t08_cirrus.GLYPH
        gx = min(dx for dx, _ in glyph)
        gy = min(dy for _, dy in glyph)
        reference = [(dx - gx, dy - gy) for dx, dy in glyph]
        groups = [g for g in component_groups(pts, 25.0) if len(g) == 5]
        self.assertEqual(len(groups), 100)
        for group in groups:
            stamp = [pts[i] for i in group]
            mx = min(x for x, _ in stamp)
            my = min(y for _, y in stamp)
            aligned = [(x - mx, y - my) for x, y in stamp]
            for px, py in aligned:
                nearest = min(
                    math.hypot(px - rx, py - ry) for rx, ry in reference
                )
                self.assertLess(nearest, 2.0)


# ---------------------------------------------------------------------------
# Type 9 - Ripples
# ---------------------------------------------------------------------------
class Type9RipplesTests(unittest.TestCase):
    def test_two_ring_bands(self):
        rs = radii(gen(9, adjust=False))
        inner = sum(1 for r in rs if 300.0 <= r <= 420.0)
        outer = sum(1 for r in rs if 725.0 <= r <= 875.0)
        self.assertGreaterEqual(inner, 70)
        self.assertLessEqual(inner, 120)
        self.assertGreaterEqual(outer, 250)
        self.assertLessEqual(outer, 305)

    def test_equal_chord_split(self):
        self.assertEqual(t09_ripples.chord_split(11, 350.0, 800.0), (3, 8))

        def error(n_in: int) -> float:
            n_out = 11 - n_in
            return abs(
                2.0 * 350.0 * math.sin(math.pi / n_in)
                - 2.0 * 800.0 * math.sin(math.pi / n_out)
            )

        best = error(3)
        for n_in in range(1, 11):
            self.assertLessEqual(best, error(n_in) + 1e-9)

    def test_ring_radii_are_options(self):
        rs = radii(
            gen(
                9,
                adjust=False,
                advanced={"internal_radius": 200.0, "external_radius": 600.0},
            )
        )
        self.assertGreaterEqual(sum(1 for r in rs if 150.0 <= r <= 250.0), 60)
        self.assertGreaterEqual(sum(1 for r in rs if 525.0 <= r <= 675.0), 220)

    def test_overlays_show_internal_ring_once(self):
        # external_radius == ring_size: the viewer ring already draws it.
        result = gen(9, seed=3, adjust=False)
        self.assertEqual(len(result.overlays), 1)
        item = result.overlays[0]
        self.assertEqual(item["kind"], "circle")
        self.assertEqual(item["style"], "dashed")
        self.assertEqual(item["role"], "ripple")
        self.assertEqual(item["r"], 350.0)
        self.assertEqual((item["x"], item["y"]), (2000.0, 2000.0))

    def test_overlays_add_external_ring_when_it_differs(self):
        result = gen(
            9,
            seed=3,
            adjust=False,
            advanced={"internal_radius": 200.0, "external_radius": 600.0},
        )
        self.assertEqual([item["r"] for item in result.overlays], [200.0, 600.0])
        self.assertTrue(all(item["role"] == "ripple" for item in result.overlays))

    def test_overlays_shift_with_checksum(self):
        assert_overlays_shift_with_checksum(self, 9)


# ---------------------------------------------------------------------------
# Type 10 - Honeycomb
# ---------------------------------------------------------------------------
class Type10HoneycombTests(unittest.TestCase):
    @staticmethod
    def details(seed: int = 42, advanced: dict | None = None):
        rng = random.Random(seed)
        options = base.Options(
            base.validate_advanced(t10_honeycomb.ADVANCED, advanced or {})
        )
        ctx = base.TypeContext(
            rng=rng, ring_size=800, players=11, options=options
        )
        return t10_honeycomb.generate_details(ctx)

    def test_lattice_cells_and_spacing(self):
        _, _, centres = t10_honeycomb.build_lattice(0.0, 0.0)
        inside = [
            c for c in centres if 1000 <= c[0] <= 3000 and 1000 <= c[1] <= 3000
        ]
        self.assertGreaterEqual(len(inside), 42)
        self.assertLessEqual(len(inside), 49)
        expected = t10_honeycomb.SEGMENT * math.sqrt(3.0)
        for i, a in enumerate(inside):
            nearest = min(
                math.dist(a, b) for j, b in enumerate(inside) if j != i
            )
            self.assertAlmostEqual(nearest, expected, delta=0.5)

    def test_every_vertex_inside_the_field_has_degree_three(self):
        _, details = self.details()
        vertices, edges = details["vertices"], details["edges"]
        degree: Counter = Counter()
        for i, j in edges:
            degree[i] += 1
            degree[j] += 1
            self.assertAlmostEqual(
                math.dist(vertices[i], vertices[j]), 180.0, delta=4.0
            )
        inside = [
            index for index in degree
            if 1000 <= vertices[index][0] <= 3000
            and 1000 <= vertices[index][1] <= 3000
        ]
        self.assertGreaterEqual(len(inside), 80)
        for index in inside:
            self.assertEqual(degree[index], 3)

    def test_hexagon_cells_inside_the_field(self):
        _, details = self.details()
        inside = [
            c for c in details["centres"]
            if 1000 <= c[0] <= 3000 and 1000 <= c[1] <= 3000
        ]
        self.assertGreaterEqual(len(inside), 42)
        self.assertLessEqual(len(inside), 49)

    def test_all_planets_lie_near_a_wall(self):
        tmap, details = self.details()
        self.assertEqual(len(tmap.points), 500)
        vertices, edges = details["vertices"], details["edges"]
        for p in tmap.points:
            nearest = min(
                segment_distance(p, vertices[i], vertices[j])
                for i, j in edges
            )
            self.assertLessEqual(nearest, 20.0)

    def test_every_wall_carries_planets(self):
        tmap, details = self.details()
        counts = details["counts"]
        self.assertTrue(counts)
        self.assertGreaterEqual(len(details["clipped"]), 120)
        # No wall is skipped: every edge crossing the field is populated.
        self.assertEqual(len(counts), len(details["clipped"]))
        self.assertGreaterEqual(min(counts.values()), 1)
        self.assertLessEqual(max(counts.values()), 6)
        self.assertEqual(sum(counts.values()), 500)
        self.assertEqual(len(tmap.points), 500)
        self.assertEqual(len(set(tmap.points)), 500)

    def test_overlays_are_clipped_wall_segments(self):
        result = gen(10, seed=42, adjust=False)
        self.assertTrue(result.overlays)
        for item in result.overlays:
            self.assertEqual(item["kind"], "segment")
            self.assertEqual(item["role"], "honeycomb")
            for key in ("x1", "y1", "x2", "y2"):
                self.assertGreaterEqual(item[key], 1000.0)
                self.assertLessEqual(item[key], 3000.0)
        for p in result.visible:
            nearest = min(
                segment_distance(
                    p, (item["x1"], item["y1"]), (item["x2"], item["y2"])
                )
                for item in result.overlays
            )
            self.assertLessEqual(nearest, 20.0)

    def test_overlays_shift_with_checksum(self):
        assert_overlays_shift_with_checksum(self, 10)

    def test_homeworlds_are_far_apart(self):
        tmap, _ = self.details()
        homes = tmap.home_indices
        self.assertIsNotNone(homes)
        self.assertEqual(len(homes), 11)
        self.assertEqual(len(set(homes)), 11)
        for i, a in enumerate(homes):
            for b in homes[i + 1:]:
                self.assertGreaterEqual(
                    math.dist(tmap.points[a], tmap.points[b]), 400.0
                )


# ---------------------------------------------------------------------------
# Type 11 - Round dance
# ---------------------------------------------------------------------------
class Type11RoundDanceTests(unittest.TestCase):
    def _congestions(self) -> list[list[int]]:
        pts = points(gen(11))
        return [
            group for group in component_groups(pts, 60.0) if len(group) >= 20
        ]

    def test_eleven_congestions(self):
        groups = self._congestions()
        self.assertEqual(len(groups), 11)
        for group in groups:
            self.assertGreaterEqual(len(group), 25)
            self.assertLessEqual(len(group), 40)

    def test_congestion_centres_on_the_home_ring(self):
        pts = points(gen(11))
        groups = [
            group for group in component_groups(pts, 60.0) if len(group) >= 20
        ]
        self.assertEqual(len(groups), 11)
        centers = group_centers(pts, groups)
        for cx, cy in centers:
            radius = math.hypot(cx - 2000, cy - 2000)
            self.assertGreaterEqual(radius, 750.0)
            self.assertLessEqual(radius, 850.0)
        angles = sorted(
            math.degrees(math.atan2(cy - 2000, cx - 2000)) % 360.0
            for cx, cy in centers
        )
        steps = [
            (angles[(i + 1) % len(angles)] - angles[i]) % 360.0
            for i in range(len(angles))
        ]
        for step in steps:
            self.assertAlmostEqual(step, 360.0 / 11, delta=3.0)

    def test_overlays_are_congestion_circles(self):
        result = gen(11, seed=3, adjust=False)
        self.assertEqual(len(result.overlays), 11)
        for item in result.overlays:
            self.assertEqual(item["kind"], "circle")
            self.assertEqual(item["style"], "dashed")
            self.assertEqual(item["role"], "congestion")
            self.assertEqual(item["r"], 100.0)
            radius = math.hypot(item["x"] - 2000.0, item["y"] - 2000.0)
            self.assertAlmostEqual(radius, 800.0, delta=1.0)

    def test_overlay_radius_and_count_follow_the_options(self):
        result = gen(
            11,
            seed=3,
            players=3,
            advanced={"congestion_radius": 60.0},
        )
        self.assertEqual(len(result.overlays), 3)
        self.assertTrue(all(item["r"] == 60.0 for item in result.overlays))

    def test_overlays_shift_with_checksum(self):
        assert_overlays_shift_with_checksum(self, 11)


# ---------------------------------------------------------------------------
# Validation of advanced options
# ---------------------------------------------------------------------------
class ValidationTests(unittest.TestCase):
    def test_invalid_advanced_values(self):
        cases = [
            (7, {"min_distance": 500.0, "max_distance": 400.0}),
            (8, {"bogus": 1}),
            (9, {"internal_radius": 900.0, "external_radius": 800.0}),
            (9, {"internal_planets": 300, "external_planets": 250}),
            (10, {"pitch": -1.0}),
            (10, {"segment_length": 5.0}),
            (11, {"planets_per_congestion": 46}),
            (11, {"congestion_radius": 0.0}),
        ]
        for universe_type, advanced in cases:
            with self.subTest(type=universe_type, advanced=advanced), \
                    self.assertRaises(ValueError):
                gen(universe_type, advanced=advanced)


# ---------------------------------------------------------------------------
# Type catalog
# ---------------------------------------------------------------------------
class CatalogTests(unittest.TestCase):
    def test_advanced_defaults_match_xyplan(self):
        by_type = {
            item["value"]: {f["name"]: f for f in item["advanced"]}
            for item in mapgen.type_catalog()
        }
        self.assertEqual(by_type[8], {})
        self.assertTrue(by_type[7]["exclude_case_planets"]["default"])
        self.assertEqual(by_type[7]["planets_per_domain"]["default"], 25)
        self.assertEqual(by_type[7]["domain_radius"]["default"], 100.0)
        self.assertEqual(by_type[7]["min_distance"]["default"], 350.0)
        self.assertEqual(by_type[7]["max_distance"]["default"], 450.0)
        self.assertEqual(by_type[9]["internal_radius"]["default"], 350.0)
        self.assertEqual(by_type[9]["internal_planets"]["default"], 100)
        self.assertEqual(by_type[9]["internal_players"]["default"], 3)
        self.assertEqual(by_type[9]["external_radius"]["default"], 800.0)
        self.assertEqual(by_type[9]["external_planets"]["default"], 250)
        self.assertEqual(by_type[9]["external_players"]["default"], 8)
        self.assertEqual(by_type[10]["segment_length"]["default"], 180.0)
        self.assertEqual(by_type[10]["pitch"]["default"], 10.0)
        self.assertEqual(by_type[10]["min_distance"]["default"], 400.0)
        self.assertEqual(by_type[11]["planets_per_congestion"]["default"], 30)
        self.assertEqual(by_type[11]["congestion_radius"]["default"], 100.0)

    def test_defaults_are_used_when_options_are_omitted(self):
        result = gen(10)
        self.assertEqual(result.settings["advanced"]["segment_length"], 180.0)
        self.assertEqual(result.settings["advanced"]["pitch"], 10.0)


if __name__ == "__main__":
    unittest.main()
