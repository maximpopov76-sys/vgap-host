"""XYPlan universe type 7 - Domains.

Every player owns a dense domain: ``planets_per_domain`` planets uniform in a
disc of ``domain_radius`` around a random centre.  The centres are placed so
that the distance to the nearest other centre stays in
``[min_distance, max_distance]``.  The remaining planets are free and uniform
over the field; with ``exclude_case_planets`` they never fall inside a domain.
Homeworlds are the planets nearest to the domain centres (the planets are not
moved).

Overlays: one dashed circle of ``domain_radius`` around every domain centre
(role ``"domain"``).
"""

from __future__ import annotations

import math

from . import base

TYPE_NUMBER = 7
TYPE_NAME_EN = "Domains"
TYPE_NAME_RU = "Домены"

EXCLUDE_CASE_PLANETS = True
PER_DOMAIN = 25
DOMAIN_RADIUS = 100.0
MIN_DISTANCE = 350.0
MAX_DISTANCE = 450.0

_PLACEMENT_TRIES = 2000
_PLACEMENT_RESTARTS = 50

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "exclude_case_planets",
        "Exclude case planets into domains",
        "Исключать свободные планеты из доменов",
        "bool",
        EXCLUDE_CASE_PLANETS,
    ),
    base.AdvancedField(
        "planets_per_domain", "Planets per domain", "Планет в домене",
        "int", PER_DOMAIN, 0, base.N_PLANETS,
    ),
    base.AdvancedField(
        "domain_radius", "Domain size (radius), ly", "Радиус домена, ly",
        "float", DOMAIN_RADIUS, 1.0, 500.0,
    ),
    base.AdvancedField(
        "min_distance", "Minimal distance, ly", "Минимальное расстояние, ly",
        "float", MIN_DISTANCE, 0.0, 2000.0,
    ),
    base.AdvancedField(
        "max_distance", "Maximal distance, ly", "Максимальное расстояние, ly",
        "float", MAX_DISTANCE, 0.0, 2000.0,
    ),
)


def _place_centers(
    rng,
    count: int,
    radius: float,
    min_dist: float,
    max_dist: float,
) -> list[base.Point]:
    """Domain centres whose nearest-neighbour distance is in [min, max]."""
    lo = float(base.FIELD_MIN) + radius
    hi = float(base.FIELD_MAX) - radius
    for _restart in range(_PLACEMENT_RESTARTS):
        centers: list[base.Point] = []
        for _index in range(count):
            for _try in range(_PLACEMENT_TRIES):
                candidate = (rng.uniform(lo, hi), rng.uniform(lo, hi))
                if not centers:
                    centers.append(candidate)
                    break
                nearest = min(
                    math.hypot(candidate[0] - cx, candidate[1] - cy)
                    for cx, cy in centers
                )
                if min_dist <= nearest <= max_dist:
                    centers.append(candidate)
                    break
            else:
                break
        else:
            return centers
    raise ValueError(
        "не удалось разместить центры доменов: параметры расстояний слишком тесные"
    )


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    players = ctx.players
    exclude = ctx.options.bool("exclude_case_planets", EXCLUDE_CASE_PLANETS)
    per_domain = ctx.options.int("planets_per_domain", PER_DOMAIN)
    radius = ctx.options.float("domain_radius", DOMAIN_RADIUS)
    min_dist = ctx.options.float("min_distance", MIN_DISTANCE)
    max_dist = ctx.options.float("max_distance", MAX_DISTANCE)
    if min_dist > max_dist:
        raise ValueError("минимальное расстояние до домена больше максимального")

    # XYPlan 1.13 auto-corrects an over-full setting (documentation 1.8).
    capacity = base.N_PLANETS // max(players, 1)
    if per_domain > capacity:
        per_domain = capacity

    centers = _place_centers(rng, players, radius, min_dist, max_dist)

    points: list[base.Point] = []
    for center in centers:
        points.extend(base.disc(rng, center, radius, per_domain))

    n_free = base.N_PLANETS - players * per_domain
    taken = {(base.round_half_up(x), base.round_half_up(y)) for x, y in points}
    free: list[base.IntPoint] = []
    while len(free) < n_free:
        candidate = (
            rng.randint(base.COORD_MIN, base.COORD_MAX),
            rng.randint(base.COORD_MIN, base.COORD_MAX),
        )
        if candidate in taken:
            continue
        if exclude and any(
            math.hypot(candidate[0] - cx, candidate[1] - cy) < radius + 1.0
            for cx, cy in centers
        ):
            continue
        taken.add(candidate)
        free.append(candidate)

    points.extend((float(x), float(y)) for x, y in free)
    overlays = [
        {
            "kind": "circle",
            "x": float(cx),
            "y": float(cy),
            "r": float(radius),
            "style": "dashed",
            "role": "domain",
        }
        for cx, cy in centers
    ]
    return base.TypeMap(
        points=points,
        home_targets=[(float(x), float(y)) for x, y in centers],
        overlays=overlays,
    )
