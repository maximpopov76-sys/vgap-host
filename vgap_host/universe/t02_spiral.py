"""XYPlan universe type 2 - Spiral (one arm).

The arm is an Archimedean spiral::

    r(phi) = R_out - pitch/360 * phi,   phi in [0, turns * 360] degrees
    R_out  = ring_size + 200
    pitch  = R_out / turns

Planets are drawn along the arm with density proportional to ``r^0.6``
(rejection sampling on ``phi``).  The arm is almost tangent, so the
transverse scatter is applied to the **radius** (``r += N(0, 20)``): an
angular noise would smear planets along the arm instead of across it.
"""

from __future__ import annotations

import math

from . import base

TYPE_NUMBER = 2
TYPE_NAME_EN = "Spiral"
TYPE_NAME_RU = "Спираль"

TURNS = 4.75  # our own option (XYPlan does not expose it)
ARM_WIDTH_SD = 20.0  # ly, transverse scatter of the arm
DENSITY_EXP = 0.6  # radial density exponent

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "spiral_turns",
        "Turns",
        "Витков спирали",
        "float",
        TURNS,
        1.0,
        20.0,
    ),
)


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    turns = ctx.options.float("spiral_turns", TURNS)
    if turns <= 0:
        raise ValueError("число витков спирали должно быть положительным")

    r_out = float(ctx.ring_size) + 200.0
    pitch = r_out / turns
    phi_max = turns * 360.0

    # 1. phi with density ~ (r(phi)/R_out)^0.6 by rejection sampling.
    phis: list[float] = []
    while len(phis) < base.N_PLANETS:
        phi = rng.uniform(0.0, phi_max)
        r_model = r_out - pitch / 360.0 * phi
        accept = min(1.0, max(0.0, r_model / r_out)) ** DENSITY_EXP
        if rng.random() < accept:
            phis.append(phi)

    # 2. Transverse scatter by radius, then polar -> cartesian.
    cx, cy = float(base.CENTER[0]), float(base.CENTER[1])
    points: list[base.Point] = []
    for phi in phis:
        r_model = r_out - pitch / 360.0 * phi
        r = max(0.0, r_model + rng.gauss(0.0, ARM_WIDTH_SD))
        theta = math.radians(phi)
        points.append((cx + r * math.cos(theta), cy + r * math.sin(theta)))
    return base.TypeMap(points=points)
