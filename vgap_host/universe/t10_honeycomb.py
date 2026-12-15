"""XYPlan universe type 10 - Honeycomb.

Planets live on a regular hexagonal lattice: hexagons with side
``segment_length``, the whole lattice rotated by ``pitch`` degrees.  Lines of
the three wall families are spaced ``L*sqrt(3)/2`` apart; vertices are the
intersections of families A and B with ``(k - m) mod 3 != 0`` (the remaining
intersections are hexagon centres) and edges join vertices one lattice step
apart (length ``L``).

The lattice is built with a generous margin (two edge lengths around the
field), every edge crossing the field is clipped to it and **all** of them
carry planets: 500 planets are shared out over the clipped edges in
proportion to the visible length (at least one per edge whenever there are no
more edges than planets).  Along an edge ``t ~ U[t0, t1]``, across it
``N(0, 8)`` ly.  Homeworlds are wall planets chosen pairwise at least
``min_distance`` apart.

Overlays: every clipped lattice edge as a ``"honeycomb"`` segment.
"""

from __future__ import annotations

import math

from . import base

TYPE_NUMBER = 10
TYPE_NAME_EN = "Honeycomb"
TYPE_NAME_RU = "Соты"

SEGMENT = 180.0
PITCH = 10.0
MIN_DISTANCE = 400.0

EDGE_SCATTER_SD = 8.0
MAX_CROSS = 19.0  # reject cross-track offsets beyond 20 ly

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "segment_length", "Honeycomb segment length, ly",
        "Длина стенки соты, ly", "float",
        SEGMENT, 20.0, 1000.0,
    ),
    base.AdvancedField(
        "pitch", "Honeycomb pitch, degree", "Поворот решётки, °", "float",
        PITCH, 0.0, 360.0,
    ),
    base.AdvancedField(
        "min_distance", "Minimal distance, ly",
        "Минимальное расстояние между домами, ly", "float",
        MIN_DISTANCE, 0.0, 3000.0,
    ),
)


# ---------------------------------------------------------------------------
# Lattice
# ---------------------------------------------------------------------------
def _normals(pitch: float) -> list[base.Point]:
    """Unit normals of the three wall families (120 degrees apart)."""
    result = []
    for k in range(3):
        angle = math.radians(pitch + 90.0 + 120.0 * k)
        result.append((math.cos(angle), math.sin(angle)))
    return result


def build_lattice(
    off_a: float,
    off_b: float,
    pitch: float = PITCH,
    segment: float = SEGMENT,
    lo: int = base.FIELD_MIN,
    hi: int = base.FIELD_MAX,
    margin: float | None = None,
) -> tuple[list[base.Point], list[tuple[int, int]], list[base.Point]]:
    """Honeycomb around the field: (vertices, edges, hexagon centres).

    Lines of family ``f`` are ``n_f . p = off_f + k_f * d`` with
    ``d = L*sqrt(3)/2``; ``off_c = -(off_a + off_b)`` keeps the vertices
    consistent.  Edges are vertex index pairs of length ``L``.  ``margin`` is
    the extra reach beyond the field in ly (default ``2*L``), so the lattice
    is always generated well past the field border.
    """
    length = float(segment)
    d = length * math.sqrt(3.0) / 2.0
    (n0x, n0y), (n1x, n1y), _ = _normals(pitch)
    offs = [off_a % d, off_b % d, (-off_a - off_b) % d]

    corners = [(x, y) for x in (lo, hi) for y in (lo, hi)]
    ka = [(x * n0x + y * n0y - offs[0]) / d for x, y in corners]
    mb = [(x * n1x + y * n1y - offs[1]) / d for x, y in corners]
    if margin is None:
        margin = 2.0 * length
    extra = int(math.ceil(max(0.0, margin) / d)) + 1
    k_lo, k_hi = math.floor(min(ka)) - extra, math.ceil(max(ka)) + extra
    m_lo, m_hi = math.floor(min(mb)) - extra, math.ceil(max(mb)) + extra

    det = n0x * n1y - n0y * n1x  # sin(120 degrees), never zero
    index: dict[tuple[int, int], int] = {}
    vertices: list[base.Point] = []
    centres: list[base.Point] = []
    for k in range(k_lo, k_hi + 1):
        for m in range(m_lo, m_hi + 1):
            rhs0 = offs[0] + k * d
            rhs1 = offs[1] + m * d
            px = (rhs0 * n1y - rhs1 * n0y) / det
            py = (n0x * rhs1 - n1x * rhs0) / det
            if (k - m) % 3 == 0:
                centres.append((px, py))
            else:
                index[(k, m)] = len(vertices)
                vertices.append((px, py))

    edges: list[tuple[int, int]] = []
    for (k, m), i in index.items():
        for dk, dm in ((1, 0), (0, 1), (1, -1)):
            j = index.get((k + dk, m + dm))
            if j is not None:
                edges.append((i, j))
    return vertices, edges, centres


# ---------------------------------------------------------------------------
# Geometry inside the field
# ---------------------------------------------------------------------------
def _segment_interval(
    a: base.Point,
    u: base.Point,
    length: float,
    lo: int = base.COORD_MIN,
    hi: int = base.COORD_MAX,
) -> tuple[float, float]:
    """Parameter range [t0, t1] of ``a + t*u`` (t in [0, length]) inside the field."""
    t0, t1 = 0.0, float(length)
    for axis in (0, 1):
        if abs(u[axis]) < 1e-12:
            if not (lo <= a[axis] <= hi):
                return 0.0, -1.0
        else:
            ta = (lo - a[axis]) / u[axis]
            tb = (hi - a[axis]) / u[axis]
            t0 = max(t0, min(ta, tb))
            t1 = min(t1, max(ta, tb))
    return t0, t1


def _cross_range(
    p0: base.Point,
    perp: base.Point,
    lo: int = base.COORD_MIN,
    hi: int = base.COORD_MAX,
) -> tuple[float, float]:
    """Cross-track range keeping ``p0 + c*perp`` inside the field."""
    cmin, cmax = -math.inf, math.inf
    for axis in (0, 1):
        if abs(perp[axis]) > 1e-12:
            ca = (lo - p0[axis]) / perp[axis]
            cb = (hi - p0[axis]) / perp[axis]
            cmin = max(cmin, min(ca, cb))
            cmax = min(cmax, max(ca, cb))
    return cmin, cmax


def clip_edges(
    vertices: list[base.Point],
    edges: list[tuple[int, int]],
    lo: int = base.FIELD_MIN,
    hi: int = base.FIELD_MAX,
) -> list[dict]:
    """Every lattice edge crossing the field, clipped to it.

    Each entry carries the edge endpoints, the unit direction, the normal and
    the parameter interval inside the field (``f0..f1``) and inside the planet
    range (``t0..t1``).
    """
    clipped: list[dict] = []
    for index, (i, j) in enumerate(edges):
        a = vertices[i]
        b = vertices[j]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length <= 0.0:
            continue
        u = (dx / length, dy / length)
        perp = (-u[1], u[0])
        f0, f1 = _segment_interval(a, u, length, lo=lo, hi=hi)
        if f1 - f0 <= 1e-9:
            continue
        t0, t1 = _segment_interval(
            a, u, length, lo=base.COORD_MIN, hi=base.COORD_MAX
        )
        if t1 <= t0:  # the edge only grazes the 1-ly border strip
            mid = max(0.0, min(length, 0.5 * (f0 + f1)))
            t0 = t1 = mid
        clipped.append(
            {
                "edge": index,
                "a": a,
                "u": u,
                "perp": perp,
                "length": length,
                "f0": f0,
                "f1": f1,
                "t0": t0,
                "t1": t1,
            }
        )
    return clipped


# ---------------------------------------------------------------------------
# Planet distribution over the edges
# ---------------------------------------------------------------------------
def _spread_key(index: int) -> int:
    """Deterministic pseudo-random key used to break ties between equal edges."""
    value = (index * 2654435761) & 0xFFFFFFFF
    value ^= value >> 16
    return value


def allocate_counts(weights: list[float], total: int) -> list[int]:
    """Share ``total`` planets out over edges, proportionally to the weights.

    When there are no more edges than planets every edge gets at least one,
    the rest is proportional to the visible length.  With more edges than
    planets the longest edges win (largest remainder), and equal-length edges
    are tie-broken by a spread pseudo-random key, so the planets do not bunch
    up in one corner of the figure.
    """
    n = len(weights)
    if n == 0:
        raise ValueError("в поле нет рёбер сот")
    counts = [0] * n
    remaining = int(total)
    if n <= remaining:
        counts = [1] * n
        remaining -= n
    if remaining <= 0:
        return counts
    weight_sum = sum(max(0.0, w) for w in weights)
    if weight_sum <= 0.0:
        for i in range(remaining):
            counts[i % n] += 1
        return counts
    raw = [max(0.0, w) * remaining / weight_sum for w in weights]
    floors = [int(math.floor(value)) for value in raw]
    counts = [c + f for c, f in zip(counts, floors)]
    left = remaining - sum(floors)
    order = sorted(
        range(n),
        key=lambda i: (raw[i] - floors[i], _spread_key(i)),
        reverse=True,
    )
    for i in order[:left]:
        counts[i] += 1
    return counts


def _place_on_edge(
    rng,
    a: base.Point,
    u: base.Point,
    perp: base.Point,
    t0: float,
    t1: float,
    taken: set[base.IntPoint],
) -> base.IntPoint:
    """One planet on the edge, unique, inside the field."""
    if t1 < t0:
        t0 = t1 = max(0.0, 0.5 * (t0 + t1))
    span = max(0.0, t1 - t0)

    def candidate(t: float) -> base.IntPoint:
        p0 = (a[0] + t * u[0], a[1] + t * u[1])
        cmin, cmax = _cross_range(p0, perp)
        if cmin > cmax:
            cmin = cmax = 0.0
        cross = rng.gauss(0.0, EDGE_SCATTER_SD)
        cross = max(-MAX_CROSS, min(MAX_CROSS, cross))
        cross = max(cmin, min(cmax, cross))
        return (
            base.clamp(base.round_half_up(p0[0] + cross * perp[0])),
            base.clamp(base.round_half_up(p0[1] + cross * perp[1])),
        )

    for _attempt in range(200):
        q = candidate(rng.uniform(t0, t1) if span > 0.0 else t0)
        if q not in taken:
            return q
    # Extremely dense edge: sweep it deterministically for a free cell.
    steps = max(2, int(span) + 2)
    for step in range(steps):
        t = t0 + span * step / (steps - 1)
        q = candidate(t)
        if q not in taken:
            return q
    raise RuntimeError("не удалось разместить планету на ребре соты")


# ---------------------------------------------------------------------------
# Homeworlds
# ---------------------------------------------------------------------------
def _pick_homeworlds(
    points: list[base.IntPoint],
    count: int,
    min_dist: float,
    rng,
) -> list[int]:
    """Greedy farthest-point choice with a pairwise distance >= min_dist."""
    if count <= 0:
        return []
    if count > len(points):
        raise ValueError("родных миров больше, чем планет")
    chosen = [rng.randrange(len(points))]
    in_chosen = {chosen[0]}
    while len(chosen) < count:
        best, best_dist = -1, -1.0
        for index, (x, y) in enumerate(points):
            if index in in_chosen:
                continue
            nearest = min(
                math.hypot(x - points[c][0], y - points[c][1]) for c in chosen
            )
            if nearest > best_dist:
                best_dist, best = nearest, index
        if best < 0 or best_dist < min_dist:
            raise ValueError(
                "не удалось выбрать родные миры с заданным минимальным расстоянием"
            )
        chosen.append(best)
        in_chosen.add(best)
    return chosen


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
def generate_details(
    ctx: base.TypeContext,
) -> tuple[base.TypeMap, dict]:
    """Generate the map plus the lattice/occupancy details (used by tests)."""
    rng = ctx.rng
    length = ctx.options.float("segment_length", SEGMENT)
    pitch = ctx.options.float("pitch", PITCH)
    min_dist = ctx.options.float("min_distance", MIN_DISTANCE)

    d = length * math.sqrt(3.0) / 2.0
    off_a = rng.uniform(0.0, d)
    off_b = rng.uniform(0.0, d)
    vertices, edges, centres = build_lattice(
        off_a, off_b, pitch=pitch, segment=length
    )
    clipped = clip_edges(vertices, edges)
    if not clipped:
        raise ValueError("слишком длинная стенка соты: в поле нет рёбер")

    weights = [max(0.0, item["f1"] - item["f0"]) for item in clipped]
    counts_list = allocate_counts(weights, base.N_PLANETS)

    points: list[base.IntPoint] = []
    taken: set[base.IntPoint] = set()
    for item, count in zip(clipped, counts_list):
        if count <= 0:
            continue
        for _ in range(count):
            q = _place_on_edge(
                rng,
                item["a"],
                item["u"],
                item["perp"],
                item["t0"],
                item["t1"],
                taken,
            )
            taken.add(q)
            points.append(q)

    if len(points) != base.N_PLANETS:  # defensive: allocation is exact
        raise RuntimeError(
            f"соты дали {len(points)} планет вместо {base.N_PLANETS}"
        )

    homes = _pick_homeworlds(points, ctx.players, min_dist, rng)

    overlays = [
        {
            "kind": "segment",
            "x1": item["a"][0] + item["f0"] * item["u"][0],
            "y1": item["a"][1] + item["f0"] * item["u"][1],
            "x2": item["a"][0] + item["f1"] * item["u"][0],
            "y2": item["a"][1] + item["f1"] * item["u"][1],
            "role": "honeycomb",
        }
        for item in clipped
    ]

    counts = {
        item["edge"]: count
        for item, count in zip(clipped, counts_list)
        if count > 0
    }
    details = {
        "vertices": vertices,
        "edges": edges,
        "centres": centres,
        "offsets": (off_a, off_b),
        "clipped": clipped,
        "counts": counts,
        "occupied": list(counts),
        "free": 0,
    }
    tmap = base.TypeMap(points=points, home_indices=homes, overlays=overlays)
    return tmap, details


def generate(ctx: base.TypeContext) -> base.TypeMap:
    tmap, _details = generate_details(ctx)
    return tmap
