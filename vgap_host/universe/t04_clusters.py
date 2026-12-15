"""XYPlan universe type 4 - Star clusters.

``clusters_quantity`` clusters of ``planets_per_cluster`` planets each: the
cluster centres are spread over the field with Mitchell's best-candidate
algorithm (``CANDIDATES = 100`` random candidates per centre, keep the one
farthest from the centres already placed), so the centres never crowd
together.  The planets are uniform inside a disc of ``cluster_radius``; the
remaining planets are free and uniform.

Overlays: one dashed circle of ``cluster_radius`` around every centre
(role ``"cluster"``).
"""

from __future__ import annotations

import math

from . import base

TYPE_NUMBER = 4
TYPE_NAME_EN = "Star clusters"
TYPE_NAME_RU = "Звёздные скопления"

CLUSTERS = 5
PER_CLUSTER = 20
CLUSTER_RADIUS = 100.0

#: Mitchell best-candidate: how many random candidates compete per centre.
CANDIDATES = 100

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "clusters_quantity", "Clusters quantity", "Количество кластеров",
        "int", CLUSTERS, 0, base.N_PLANETS,
    ),
    base.AdvancedField(
        "planets_per_cluster", "Planets per cluster", "Планет в кластере",
        "int", PER_CLUSTER, 0, base.N_PLANETS,
    ),
    base.AdvancedField(
        "cluster_radius", "Cluster size (radius)", "Радиус кластера, ly",
        "float", CLUSTER_RADIUS, 1.0, 500.0,
    ),
)


def place_centers(
    rng,
    count: int,
    radius: float,
    candidates: int = CANDIDATES,
) -> list[base.Point]:
    """Best-candidate cluster centres in ``[1000+R, 3000-R]^2``."""
    if count <= 0:
        return []
    lo = float(base.FIELD_MIN) + radius
    hi = float(base.FIELD_MAX) - radius
    if hi < lo:
        lo = hi = (float(base.FIELD_MIN) + float(base.FIELD_MAX)) / 2.0
    centers: list[base.Point] = [(rng.uniform(lo, hi), rng.uniform(lo, hi))]
    for _ in range(1, count):
        best = (rng.uniform(lo, hi), rng.uniform(lo, hi))
        best_score = -1.0
        for _candidate in range(max(1, candidates)):
            point = (rng.uniform(lo, hi), rng.uniform(lo, hi))
            nearest = min(
                math.hypot(point[0] - cx, point[1] - cy) for cx, cy in centers
            )
            if nearest > best_score:
                best_score = nearest
                best = point
        centers.append(best)
    return centers


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    clusters = ctx.options.int("clusters_quantity", CLUSTERS)
    per_cluster = ctx.options.int("planets_per_cluster", PER_CLUSTER)
    radius = ctx.options.float("cluster_radius", CLUSTER_RADIUS)

    in_clusters = clusters * per_cluster
    if in_clusters > base.N_PLANETS:
        raise ValueError(
            f"кластеров × планет в кластере = {in_clusters} больше "
            f"{base.N_PLANETS}"
        )

    centers = place_centers(rng, clusters, radius)
    points: list[base.Point] = []
    for centre in centers:
        points.extend(base.disc(rng, centre, radius, per_cluster))

    points.extend(base.uniform_field(rng, base.N_PLANETS - in_clusters))
    overlays = [
        {
            "kind": "circle",
            "x": float(cx),
            "y": float(cy),
            "r": float(radius),
            "style": "dashed",
            "role": "cluster",
        }
        for cx, cy in centers
    ]
    return base.TypeMap(points=points, overlays=overlays)
