"""XYPlan universe type 1 - Random (usual).

All 500 planets are free: X and Y are independent uniform integers in
``[1001..2999]``.  Homeworlds follow the common ring rule (nearest planet to
the ring points, planets are never moved).
"""

from __future__ import annotations

from . import base

TYPE_NUMBER = 1
TYPE_NAME_EN = "Random"
TYPE_NAME_RU = "Случайная"
ADVANCED: tuple[base.AdvancedField, ...] = ()


def generate(ctx: base.TypeContext) -> base.TypeMap:
    points = base.uniform_field(ctx.rng, base.N_PLANETS)
    return base.TypeMap(points=[(float(x), float(y)) for x, y in points])
