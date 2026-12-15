"""XYPlan universe type 3 - Circle.

``planets_in_circle`` planets sit in a ring: uniform angle and radius
``(min + max) / 2 + U[-(max-min)/2, +(max-min)/2] + U[-25, +25]``.  The rest
are free planets uniform over the field.
"""

from __future__ import annotations

from . import base

TYPE_NUMBER = 3
TYPE_NAME_EN = "Circle"
TYPE_NAME_RU = "Кольцо"

MIN_RADIUS = 750.0
MAX_RADIUS = 850.0
PLANETS_IN_CIRCLE = 250
JITTER = 25.0  # extra radial jitter on top of the band

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "min_radius", "Min radius", "Минимальный радиус, ly", "float",
        MIN_RADIUS, 0.0, 2000.0,
    ),
    base.AdvancedField(
        "max_radius", "Max radius", "Максимальный радиус, ly", "float",
        MAX_RADIUS, 0.0, 2000.0,
    ),
    base.AdvancedField(
        "planets_in_circle", "Planets in circle", "Планет в кольце", "int",
        PLANETS_IN_CIRCLE, 0, base.N_PLANETS,
    ),
)


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    r_min = ctx.options.float("min_radius", MIN_RADIUS)
    r_max = ctx.options.float("max_radius", MAX_RADIUS)
    in_circle = ctx.options.int("planets_in_circle", PLANETS_IN_CIRCLE)
    if r_min > r_max:
        raise ValueError("минимальный радиус кольца больше максимального")
    if not 0 <= in_circle <= base.N_PLANETS:
        raise ValueError(
            f"планет в кольце должно быть 0..{base.N_PLANETS}, задано {in_circle}"
        )

    points = base.ring(
        rng,
        in_circle,
        radius=(r_min + r_max) / 2.0,
        half_width=(r_max - r_min) / 2.0,
        jitter=JITTER,
    )
    points.extend(base.uniform_field(rng, base.N_PLANETS - in_circle))
    return base.TypeMap(points=points)
