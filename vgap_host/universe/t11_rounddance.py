"""XYPlan universe type 11 - Round dance.

Homeworlds stand on the ring ``ring_size`` around the map centre (equal
angles); around every homeworld there is a dense congestion of
``planets_per_congestion`` planets uniform inside a disc of
``congestion_radius`` (the homeworld itself counts as one of them).  The
remaining planets are free and uniform over the field.  Homeworlds are the
nearest planets to the ring points, which are the congestion centres.

Overlays: one dashed circle of ``congestion_radius`` around every congestion
centre (role ``"congestion"``).
"""

from __future__ import annotations

from . import base

TYPE_NUMBER = 11
TYPE_NAME_EN = "Round dance"
TYPE_NAME_RU = "Хоровод"

PER_CONGESTION = 30
CONGESTION_RADIUS = 100.0

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "planets_per_congestion", "Planets per congestion",
        "Планет в скоплении", "int",
        PER_CONGESTION, 1, base.N_PLANETS,
    ),
    base.AdvancedField(
        "congestion_radius", "Congestion radius, ly",
        "Радиус скопления, ly", "float",
        CONGESTION_RADIUS, 1.0, 500.0,
    ),
)


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    players = ctx.players
    per_congestion = ctx.options.int("planets_per_congestion", PER_CONGESTION)
    radius = ctx.options.float("congestion_radius", CONGESTION_RADIUS)

    total = players * per_congestion
    if total > base.N_PLANETS:
        raise ValueError(
            f"игроков × планет в скоплении = {total} больше {base.N_PLANETS}"
        )

    targets = base.ring_targets(rng, float(ctx.ring_size), players)
    points: list[base.Point] = []
    for tx, ty in targets:
        points.append((tx, ty))
        if per_congestion > 1:
            points.extend(base.disc(rng, (tx, ty), radius, per_congestion - 1))
    points.extend(
        (float(x), float(y))
        for x, y in base.uniform_field(rng, base.N_PLANETS - total)
    )
    overlays = [
        {
            "kind": "circle",
            "x": float(tx),
            "y": float(ty),
            "r": float(radius),
            "style": "dashed",
            "role": "congestion",
        }
        for tx, ty in targets
    ]
    return base.TypeMap(points=points, home_targets=targets, overlays=overlays)
