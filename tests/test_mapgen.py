"""Tests for the XYPlan map generator core (universe types 1-6).

The tests check the laws from the passport (§14.5) by properties, not by
comparing to the DOS reference files: invariants (500 unique points, field,
checksums), the specific formation law of every type, seed determinism,
mixing and option validation.
"""

from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
import zlib
from collections import Counter
from pathlib import Path

from vgap_host import mapgen
from vgap_host.universe import base, t05_artificial

TYPES = range(1, 7)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def gen(
    universe_type: int = 1,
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


def components(pts: list[tuple[int, int]], threshold: float) -> list[int]:
    """Sizes of the connected components of the graph 'distance <= threshold'."""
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
    return sorted(Counter(find(i) for i in range(n)).values(), reverse=True)


def spiral_residuals(
    pts: list[tuple[int, int]], turns: float = 4.75, ring_size: float = 800.0
) -> list[float]:
    """Radial distance to the arm curve, winding number taken from the radius."""
    r_out = ring_size + 200.0
    pitch = r_out / turns
    residuals = []
    for x, y in pts:
        dx, dy = x - 2000.0, y - 2000.0
        r = math.hypot(dx, dy)
        if r < 60.0:  # winding number is ambiguous near the centre
            continue
        theta = math.degrees(math.atan2(dy, dx)) % 360.0
        k = round(((r_out - r) * 360.0 / pitch - theta) / 360.0)
        phi = theta + 360.0 * k
        residuals.append(r - (r_out - pitch / 360.0 * phi))
    return residuals


# ---------------------------------------------------------------------------
# Invariants shared by all types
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

    def test_checksum_is_not_adjusted_when_disabled(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                result = gen(universe_type, seed=3, adjust=False)
                self.assertEqual(result.checksum_mode, "none")
                self.assertEqual(result.sum_x, sum(x for x, _, _ in result.entries))
                self.assertEqual(result.sum_y, sum(y for _, y, _ in result.entries))
                # A random map hitting both sums exactly is practically impossible.
                self.assertNotEqual(
                    (result.sum_x, result.sum_y),
                    (mapgen.TARGET_SUM_X, mapgen.TARGET_SUM_Y),
                )

    def test_seed_determinism(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                first = gen(universe_type, seed=99)
                second = gen(universe_type, seed=99)
                other = gen(universe_type, seed=100)
                self.assertEqual(first.entries, second.entries)
                self.assertEqual(first.visible, second.visible)
                self.assertEqual(first.homes, second.homes)
                self.assertNotEqual(first.visible, other.visible)

    def test_mix_numbers_shuffles_entries_and_keeps_homes(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                plain = gen(universe_type, seed=5)
                mixed = gen(universe_type, seed=5, mix=True)
                self.assertEqual(plain.visible, mixed.visible)
                self.assertEqual(set(points(plain)), set(points(mixed)))
                self.assertNotEqual(points(plain), points(mixed))
                home_points_plain = {points(plain)[h] for h in plain.homes}
                home_points_mixed = {points(mixed)[h] for h in mixed.homes}
                self.assertEqual(home_points_plain, home_points_mixed)

    def test_homes_count_and_position(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                result = gen(universe_type, seed=11)
                self.assertEqual(len(result.homes), 11)
                self.assertEqual(len(set(result.homes)), 11)
                for home in result.homes:
                    self.assertGreaterEqual(home, 0)
                    self.assertLess(home, 500)
                    x, y = points(result)[home]
                    radius = math.hypot(x - 2000, y - 2000)
                    self.assertGreater(radius, 600)
                    self.assertLess(radius, 1000)

    def test_players_option_controls_home_count(self):
        for universe_type in TYPES:
            with self.subTest(type=universe_type):
                result = gen(universe_type, seed=2, players=3)
                self.assertEqual(len(result.homes), 3)
                self.assertEqual(len(set(result.homes)), 3)


# ---------------------------------------------------------------------------
# Type 1 - Random
# ---------------------------------------------------------------------------
class Type1RandomTests(unittest.TestCase):
    def test_points_cover_the_field_uniformly(self):
        pts = points(gen(1, seed=1, adjust=False))
        quadrants = Counter((x >= 2000, y >= 2000) for x, y in pts)
        self.assertEqual(len(quadrants), 4)
        for count in quadrants.values():
            self.assertGreater(count, 75)
            self.assertLess(count, 175)

    def test_has_no_advanced_options(self):
        catalog = {item["value"]: item for item in mapgen.type_catalog()}
        self.assertEqual(catalog[1]["advanced"], [])
        with self.assertRaises(ValueError):
            gen(1, advanced={"spiral_turns": 3.0})


# ---------------------------------------------------------------------------
# Type 2 - Spiral
# ---------------------------------------------------------------------------
class Type2SpiralTests(unittest.TestCase):
    def test_points_lie_on_the_arm(self):
        residuals = spiral_residuals(points(gen(2, seed=8, adjust=False)))
        self.assertGreater(len(residuals), 450)
        near = sum(1 for d in residuals if abs(d) <= 40.0) / len(residuals)
        self.assertGreater(near, 0.85)
        sd = math.sqrt(sum(d * d for d in residuals) / len(residuals))
        self.assertGreater(sd, 10.0)
        self.assertLess(sd, 30.0)

    def test_density_grows_towards_the_outer_edge(self):
        pts = points(gen(2, seed=8, adjust=False))
        inner = sum(1 for x, y in pts if math.hypot(x - 2000, y - 2000) < 500)
        self.assertGreater(500 - inner, inner * 1.3)

    def test_turns_option(self):
        catalog = {item["value"]: item for item in mapgen.type_catalog()}
        fields = {f["name"]: f for f in catalog[2]["advanced"]}
        self.assertEqual(fields["spiral_turns"]["default"], 4.75)
        short = gen(2, seed=1, advanced={"spiral_turns": 2.0})
        default = gen(2, seed=1)
        self.assertNotEqual(short.visible, default.visible)
        with self.assertRaises(ValueError):
            gen(2, advanced={"spiral_turns": 0.0})


# ---------------------------------------------------------------------------
# Type 3 - Circle
# ---------------------------------------------------------------------------
class Type3CircleTests(unittest.TestCase):
    def test_planets_in_the_ring_band(self):
        rs = radii(gen(3, seed=4, adjust=False))
        self.assertGreaterEqual(sum(1 for r in rs if 700 <= r <= 900), 250)
        core = sum(1 for r in rs if 725 <= r <= 875)
        self.assertGreaterEqual(core, 240)
        self.assertLessEqual(core, 350)

    def test_advanced_options_change_the_ring(self):
        rs = radii(
            gen(
                3,
                seed=4,
                adjust=False,
                advanced={
                    "min_radius": 400.0,
                    "max_radius": 500.0,
                    "planets_in_circle": 100,
                },
            )
        )
        core = sum(1 for r in rs if 375 <= r <= 525)
        self.assertGreaterEqual(core, 95)
        self.assertLess(core, 200)

    def test_validation(self):
        with self.assertRaises(ValueError):  # min > max
            gen(3, advanced={"min_radius": 900.0, "max_radius": 800.0})
        with self.assertRaises(ValueError):  # more planets than the map has
            gen(3, advanced={"planets_in_circle": 501})


# ---------------------------------------------------------------------------
# Type 4 - Star clusters
# ---------------------------------------------------------------------------
class Type4ClustersTests(unittest.TestCase):
    def test_five_dense_clusters(self):
        sizes = components(points(gen(4, seed=42, adjust=False)), 60.0)
        big = [size for size in sizes if size >= 15]
        self.assertEqual(len(big), 5)
        self.assertGreaterEqual(sum(big), 90)

    def test_cluster_centres_do_not_overlap(self):
        for seed in (7, 42, 99):
            with self.subTest(seed=seed):
                result = gen(4, seed=seed, adjust=False)
                centers = [(item["x"], item["y"]) for item in result.overlays]
                self.assertEqual(len(centers), 5)
                nearest = min(
                    math.dist(a, b)
                    for i, a in enumerate(centers)
                    for b in centers[i + 1:]
                )
                # Reference min is ~494 ly at R=100; >450 must hold.
                self.assertGreater(nearest, 450.0)
                self.assertGreater(nearest, 2 * 100.0)

    def test_centres_stay_one_radius_inside_the_field(self):
        radius = 100.0
        result = gen(4, seed=7, adjust=False)
        for item in result.overlays:
            self.assertGreaterEqual(item["x"], 1000.0 + radius)
            self.assertLessEqual(item["x"], 3000.0 - radius)
            self.assertGreaterEqual(item["y"], 1000.0 + radius)
            self.assertLessEqual(item["y"], 3000.0 - radius)

    def test_overlays_are_dashed_cluster_circles(self):
        result = gen(4, seed=3)
        self.assertEqual(len(result.overlays), 5)
        for item in result.overlays:
            self.assertEqual(item["kind"], "circle")
            self.assertEqual(item["style"], "dashed")
            self.assertEqual(item["role"], "cluster")
            self.assertEqual(item["r"], 100.0)

    def test_overlays_follow_the_options(self):
        result = gen(
            4,
            seed=3,
            advanced={"clusters_quantity": 3, "cluster_radius": 50.0},
        )
        self.assertEqual(len(result.overlays), 3)
        self.assertTrue(all(item["r"] == 50.0 for item in result.overlays))

    def test_cluster_options(self):
        sizes = components(
            points(
                gen(
                    4,
                    seed=42,
                    adjust=False,
                    advanced={"clusters_quantity": 1, "planets_per_cluster": 100},
                )
            ),
            60.0,
        )
        self.assertGreaterEqual(max(sizes), 60)

    def test_validation(self):
        with self.assertRaises(ValueError):  # 5 * 101 > 500
            gen(
                4,
                advanced={"clusters_quantity": 5, "planets_per_cluster": 101},
            )


# ---------------------------------------------------------------------------
# Type 5 - Artificial
# ---------------------------------------------------------------------------
class Type5ArtificialTests(unittest.TestCase):
    def test_text_raster_is_exact(self):
        expected = set(t05_artificial.text_points())
        self.assertEqual(len(expected), 91)
        pts = set(points(gen(5, seed=2, adjust=False)))
        self.assertTrue(expected <= pts)
        on_grid = {
            p
            for p in pts
            if 1475 <= p[0] <= 2525
            and 1925 <= p[1] <= 2135
            and (p[0] - 1475) % 30 == 0
            and (p[1] - 1925) % 30 == 0
        }
        self.assertEqual(on_grid, expected)

    def test_checksum_keeps_the_text_near_its_lattice(self):
        # Plan §4.1 shifts the whole map and then distributes the remainder by
        # +-1 moves, so after adjustment the text is only near its lattice;
        # the exact raster law is checked above with adjust_checksum=False.
        pts = points(gen(5, seed=2))
        residues_x = Counter(x % 30 for x, _ in pts)
        residues_y = Counter(y % 30 for _, y in pts)
        # 409 free points spread over 30 residues (~14 each); the 91 text
        # points pile up on one residue per axis.
        self.assertGreater(max(residues_x.values()), 40)
        self.assertGreater(max(residues_y.values()), 40)

    def test_default_text_is_the_reference_bitmap(self):
        expected = {
            (1475 + column * 30, 1925 + (7 - row) * 30)
            for row, line in enumerate(t05_artificial.TEXT)
            for column, char in enumerate(line)
            if char == "#"
        }
        self.assertEqual(len(expected), 91)
        self.assertEqual(t05_artificial.raster("Planets"), list(t05_artificial.TEXT))
        self.assertEqual(set(t05_artificial.text_points()), expected)

    def test_text_option_is_registered_and_used(self):
        catalog = {item["value"]: item for item in mapgen.type_catalog()}
        fields = {item["name"]: item for item in catalog[5]["advanced"]}
        self.assertEqual(fields["text"]["kind"], "text")
        self.assertEqual(fields["text"]["default"], "Planets")
        self.assertEqual(
            gen(5, seed=1, advanced={"text": "AB"}).settings["advanced"]["text"],
            "AB",
        )

    def test_custom_text_uses_the_font(self):
        default = set(t05_artificial.text_points())
        custom = set(t05_artificial.text_points("AB"))
        self.assertEqual(len(custom), 42)
        self.assertNotEqual(custom, default)
        pts = set(points(gen(5, seed=2, adjust=False, advanced={"text": "AB"})))
        self.assertEqual(len(pts), 500)
        self.assertTrue(custom <= pts)
        on_grid = {
            p
            for p in pts
            if 1850 <= p[0] <= 2150
            and 1925 <= p[1] <= 2135
            and (p[0] - 1850) % 30 == 0
            and (p[1] - 1925) % 30 == 0
        }
        self.assertEqual(on_grid, custom)

    def test_text_points_stay_inside_the_field(self):
        for caption in ("AB", "HELLO WORLD", "0123456789", "A.B", "Planets"):
            with self.subTest(text=caption):
                text = t05_artificial.text_points(caption)
                self.assertTrue(text)
                for x, y in text:
                    self.assertGreaterEqual(x, 1001)
                    self.assertLessEqual(x, 2999)
                    self.assertGreaterEqual(y, 1001)
                    self.assertLessEqual(y, 2999)
                for x, y in points(
                    gen(5, seed=4, adjust=False, advanced={"text": caption})
                ):
                    self.assertGreaterEqual(x, 1001)
                    self.assertLessEqual(x, 2999)
                    self.assertGreaterEqual(y, 1001)
                    self.assertLessEqual(y, 2999)

    def test_unsupported_character_is_rejected(self):
        with self.assertRaises(ValueError):
            t05_artificial.text_points("Planets!")
        with self.assertRaises(ValueError):
            gen(5, advanced={"text": "Ж"})

    def test_too_long_text_is_rejected(self):
        with self.assertRaises(ValueError):
            t05_artificial.text_points("W" * 60)
        with self.assertRaises(ValueError):
            gen(5, advanced={"text": "W" * 60})


# ---------------------------------------------------------------------------
# Type 6 - Branch
# ---------------------------------------------------------------------------
def unbend(
    pts: list[tuple[int, int]],
    bend_deg: float = 60.0,
    arm_length: float = 900.0,
    branches: int = 11,
) -> tuple[list[int], list[float], float, float]:
    """Assign every point to a branch: w = theta - bend*r/L clusters into B."""
    slope = math.radians(bend_deg) / arm_length
    ws, rs = [], []
    for x, y in pts:
        dx, dy = x - 2000, y - 2000
        r = math.hypot(dx, dy)
        ws.append(math.atan2(dy, dx) - slope * r)
        rs.append(r)
    total = sum(complex(math.cos(branches * w), math.sin(branches * w)) for w in ws)
    phase = math.atan2(total.imag, total.real) / branches
    sector = 2.0 * math.pi / branches
    ks = [round((w - phase) / sector) % branches for w in ws]
    return ks, rs, phase, sector


def branch_offsets(
    pts: list[tuple[int, int]],
    bend_deg: float = 60.0,
    arm_length: float = 900.0,
    branches: int = 11,
    r_min: float = 100.0,
) -> list[float]:
    """Perpendicular offsets to the rays, with a robust per-branch phase fit.

    Each branch has its own random initial angle (jitter sd 4 degrees), so the
    phase is estimated per branch from the median of ``theta - bend*r/L``.
    """
    def wrap(angle: float) -> float:
        return (angle + math.pi) % (2.0 * math.pi) - math.pi

    slope = math.radians(bend_deg) / arm_length
    rs, thetas = [], []
    for x, y in pts:
        dx, dy = x - 2000, y - 2000
        rs.append(math.hypot(dx, dy))
        thetas.append(math.atan2(dy, dx))
    ws = [thetas[i] - slope * rs[i] for i in range(len(pts))]

    total = sum(complex(math.cos(branches * w), math.sin(branches * w)) for w in ws)
    phase = math.atan2(total.imag, total.real) / branches
    sector = 2.0 * math.pi / branches
    ks = [round((w - phase) / sector) % branches for w in ws]
    phik = [phase + k * sector for k in range(branches)]
    for _ in range(4):
        for k in range(branches):
            deviations = sorted(
                wrap(ws[i] - phik[k])
                for i in range(len(ws))
                if ks[i] == k and rs[i] >= r_min
            )
            if deviations:
                phik[k] = (phik[k] + deviations[len(deviations) // 2]) % (2 * math.pi)
        ks = [
            min(range(branches), key=lambda k: abs(wrap(ws[i] - phik[k])))
            for i in range(len(ws))
        ]
    return [
        rs[i] * math.sin(thetas[i] - (phik[ks[i]] + slope * rs[i]))
        for i in range(len(pts))
        if rs[i] >= r_min
    ]


class Type6BranchTests(unittest.TestCase):
    def test_eleven_rays(self):
        ks, _, _, _ = unbend(points(gen(6, seed=6, adjust=False)))
        counts = Counter(ks)
        self.assertEqual(len(counts), 11)
        self.assertGreaterEqual(min(counts.values()), 30)
        self.assertEqual(sum(counts.values()), 500)

    def test_transverse_scatter_is_uniform_45(self):
        offsets = branch_offsets(points(gen(6, seed=6, adjust=False)))
        self.assertGreater(len(offsets), 400)
        sd = math.sqrt(sum(o * o for o in offsets) / len(offsets))
        # U[-45, 45] has sd 26; a sum of two such values would give ~36.7.
        self.assertGreater(sd, 18.0)
        self.assertLess(sd, 34.0)
        self.assertLessEqual(max(abs(o) for o in offsets), 75.0)

    def test_radial_distribution_is_uniform(self):
        rs = [math.hypot(x - 2000, y - 2000) for x, y in points(gen(6, seed=1, adjust=False))]
        self.assertLessEqual(max(rs), 950.0)
        near = sum(1 for r in rs if r < 450.0)
        self.assertGreater(near, 180)
        self.assertLess(near, 320)

    def test_surplus_planets_go_to_the_central_disc(self):
        rs = [
            math.hypot(x - 2000, y - 2000)
            for x, y in points(
                gen(6, seed=1, adjust=False, advanced={"planets_per_branch": 0})
            )
        ]
        self.assertLessEqual(max(rs), 102.0)

    def test_branches_option(self):
        ks, _, _, _ = unbend(
            points(gen(6, seed=1, adjust=False, advanced={"branches_quantity": 3})),
            branches=3,
        )
        counts = Counter(ks)
        self.assertEqual(len(counts), 3)
        for count in counts.values():
            self.assertGreater(count, 120)

    def test_validation(self):
        with self.assertRaises(ValueError):
            gen(6, advanced={"branches_quantity": 0})


# ---------------------------------------------------------------------------
# Validation of the public API
# ---------------------------------------------------------------------------
class ValidationTests(unittest.TestCase):
    def test_unknown_universe_type(self):
        for value in (0, 12, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mapgen.generate(mapgen.MapSpec(universe_type=value))

    def test_players_range(self):
        for value in (0, 12):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mapgen.generate(mapgen.MapSpec(players=value))

    def test_negative_seed(self):
        with self.assertRaises(ValueError):
            mapgen.generate(mapgen.MapSpec(seed=-1))

    def test_negative_ring_size(self):
        with self.assertRaises(ValueError):
            mapgen.generate(mapgen.MapSpec(ring_size=-1))

    def test_unknown_advanced_option(self):
        for universe_type in (1, 3, 6):
            with self.subTest(type=universe_type), self.assertRaises(ValueError):
                gen(universe_type, advanced={"bogus": 1})

    def test_advanced_range(self):
        cases = [
            (2, {"spiral_turns": 0.0}),
            (2, {"spiral_turns": 21.0}),
            (3, {"max_radius": 2001.0}),
            (4, {"cluster_radius": 0.0}),
            (6, {"branches_quantity": 0}),
            (6, {"angle_multiple": -1.0}),
        ]
        for universe_type, advanced in cases:
            with self.subTest(type=universe_type, advanced=advanced), \
                    self.assertRaises(ValueError):
                gen(universe_type, advanced=advanced)

    def test_text_advanced_field(self):
        field = base.AdvancedField(
            "caption", "Caption", "Надпись", "text", "Planets"
        )
        values = base.validate_advanced([field], {})
        self.assertEqual(values["caption"], "Planets")
        self.assertEqual(base.Options(values).text("caption"), "Planets")
        self.assertEqual(base.Options({}).text("caption", "Default"), "Default")
        self.assertEqual(
            base.validate_advanced([field], {"caption": "Hello"})["caption"],
            "Hello",
        )
        with self.assertRaises(ValueError):
            base.validate_advanced([field], {"caption": 5})


# ---------------------------------------------------------------------------
# Type catalog
# ---------------------------------------------------------------------------
class CatalogTests(unittest.TestCase):
    def test_all_types_are_listed(self):
        catalog = mapgen.type_catalog()
        self.assertEqual([item["value"] for item in catalog], list(range(1, 12)))
        for item in catalog:
            self.assertTrue(item["name_en"])
            self.assertTrue(item["name_ru"])
            self.assertIsInstance(item["advanced"], list)

    def test_advanced_defaults_match_xyplan(self):
        by_type = {
            item["value"]: {f["name"]: f for f in item["advanced"]}
            for item in mapgen.type_catalog()
        }
        self.assertEqual(by_type[1], {})
        self.assertEqual(by_type[2]["spiral_turns"]["default"], 4.75)
        self.assertEqual(by_type[3]["min_radius"]["default"], 750.0)
        self.assertEqual(by_type[3]["max_radius"]["default"], 850.0)
        self.assertEqual(by_type[3]["planets_in_circle"]["default"], 250)
        self.assertEqual(by_type[4]["clusters_quantity"]["default"], 5)
        self.assertEqual(by_type[4]["planets_per_cluster"]["default"], 20)
        self.assertEqual(by_type[4]["cluster_radius"]["default"], 100.0)
        self.assertEqual(by_type[5]["text"]["kind"], "text")
        self.assertEqual(by_type[5]["text"]["default"], "Planets")
        self.assertEqual(by_type[6]["branches_quantity"]["default"], 11)
        self.assertEqual(by_type[6]["branch_angle"]["default"], 30.0)
        self.assertEqual(by_type[6]["angle_multiple"]["default"], 2.0)
        self.assertEqual(by_type[6]["planets_per_branch"]["default"], 500)

    def test_defaults_are_used_when_options_are_omitted(self):
        result = gen(3)
        self.assertEqual(result.settings["advanced"]["min_radius"], 750.0)
        self.assertEqual(result.settings["advanced"]["planets_in_circle"], 250)


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------
def read_png(path: Path) -> tuple[int, int, bytes]:
    """Return (width, height, filtered RGB rows) of a PNG written by mapgen."""
    raw = path.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError("not a PNG")
    pos = 8
    width = height = None
    idat = bytearray()
    while pos < len(raw):
        length = struct.unpack_from(">I", raw, pos)[0]
        kind = raw[pos + 4 : pos + 8]
        data = raw[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            width, height = struct.unpack_from(">II", data)
        elif kind == b"IDAT":
            idat.extend(data)
        elif kind == b"IEND":
            break
        pos += 12 + length
    if width is None or height is None:
        raise AssertionError("no IHDR")
    return width, height, zlib.decompress(bytes(idat))


class OutputTests(unittest.TestCase):
    def test_wrap_coord_is_kept_for_the_backend(self):
        self.assertEqual(mapgen.wrap_coord(1000), 1000)
        self.assertEqual(mapgen.wrap_coord(1500), 1500)
        self.assertEqual(mapgen.wrap_coord(2999), 2999)
        self.assertEqual(mapgen.wrap_coord(3000), 1000)

    def test_write_xyplan_dat(self):
        result = gen(3, seed=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "xyplan.dat"
            mapgen.write_xyplan_dat(path, result.entries)
            self.assertEqual(path.stat().st_size, 3000)
            raw = path.read_bytes()
            for index in range(500):
                self.assertEqual(
                    struct.unpack_from("<HHH", raw, index * 6),
                    result.entries[index],
                )
        with self.assertRaises(ValueError):
            mapgen.write_xyplan_dat(Path("unused.dat"), result.entries[:499])

    def test_write_homes_lst(self):
        result = gen(4, seed=2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "homes.lst"
            mapgen.write_homes_lst(path, result.homes)
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\r\n"))
            lines = raw.decode("ascii").split("\r\n")
            self.assertEqual(lines[-1], "")
            self.assertEqual(
                [int(line) for line in lines[:-1]],
                [home + 1 for home in result.homes],
            )

    def test_write_metadata(self):
        result = gen(5, seed=8, mix=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".vgap-map.json"
            mapgen.write_metadata(path, result)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["format"], 1)
            self.assertEqual(payload["universe_type"], 5)
            self.assertEqual(payload["sum_x"], result.sum_x)
            self.assertEqual(payload["sum_y"], result.sum_y)
            self.assertEqual(payload["checksum_mode"], result.checksum_mode)
            self.assertEqual(payload["homes"], [home + 1 for home in result.homes])
            self.assertEqual(payload["settings"]["universe_type"], 5)
            self.assertTrue(payload["settings"]["mix_numbers"])

    def test_render_map_png_default_size_white_on_black(self):
        result = gen(1, seed=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.png"
            mapgen.render_map_png(path, result.visible, result.homes)
            width, height, raw = read_png(path)
        self.assertEqual((width, height), (mapgen.DEFAULT_PNG_SIZE, mapgen.DEFAULT_PNG_SIZE))
        stride = width * 3 + 1
        self.assertEqual(len(raw), stride * height)
        for row in range(height):
            self.assertEqual(raw[row * stride], 0)  # filter: none
        # Only black background and white points, no other colour.
        self.assertLessEqual(set(raw), {0, 255})
        white = raw.count(255) // 3
        self.assertGreater(white, len(result.visible) + len(result.homes))

    def test_render_map_png_more_planets_more_white(self):
        result = gen(2, seed=3)
        with tempfile.TemporaryDirectory() as tmp:
            sparse_path = Path(tmp) / "sparse.png"
            dense_path = Path(tmp) / "dense.png"
            mapgen.render_map_png(sparse_path, result.visible[:50], [], size=800)
            mapgen.render_map_png(dense_path, result.visible, [], size=800)
            _, _, sparse = read_png(sparse_path)
            _, _, dense = read_png(dense_path)
        self.assertGreater(dense.count(255), sparse.count(255))

    def test_render_map_png_projects_real_coordinates(self):
        size = 800
        last = size - 1
        visible = [(1500, 1500), (2500, 2500)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.png"
            mapgen.render_map_png(path, visible, [1], size=size)
            width, height, raw = read_png(path)
        self.assertEqual((width, height), (size, size))
        stride = width * 3 + 1

        def pixel(x: int, y: int) -> tuple[int, ...]:
            px = round((x - 1000) * last / 2000)
            py = last - round((y - 1000) * last / 2000)
            offset = py * stride + 1 + px * 3
            return tuple(raw[offset : offset + 3])

        def row_of(y: int) -> int:
            return last - round((y - 1000) * last / 2000)

        self.assertEqual(pixel(1500, 1500), (255, 255, 255))
        self.assertEqual(pixel(2500, 2500), (255, 255, 255))
        # Y grows upwards in the field but rows grow downwards in the image.
        self.assertLess(row_of(2500), row_of(1500))

        planet_px = round(500 * last / 2000)
        planet_py = last - planet_px
        home_px = round(1500 * last / 2000)
        home_py = last - home_px
        # Radii scale with image size: for size 800 planet=5, home=8.
        # Offset +6 is outside the planet disc but inside the home disc.
        planet_r = mapgen._png_radius(size, 170, 3)
        home_r = max(planet_r + 2, mapgen._png_radius(size, 96, 5))
        self.assertEqual((planet_r, home_r), (5, 8))
        offset = planet_py * stride + 1 + (planet_px + 6) * 3
        self.assertEqual(tuple(raw[offset : offset + 3]), (0, 0, 0))
        offset = home_py * stride + 1 + (home_px + 6) * 3
        self.assertEqual(tuple(raw[offset : offset + 3]), (255, 255, 255))

    def test_render_map_png_size_must_be_a_multiple_of_eight(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.png"
            for size in (0, 7, 100, 801):
                with self.subTest(size=size), self.assertRaises(ValueError):
                    mapgen.render_map_png(path, [(1500, 1500)], [], size=size)


if __name__ == "__main__":
    unittest.main()
