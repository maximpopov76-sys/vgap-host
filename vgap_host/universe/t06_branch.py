"""XYPlan universe type 6 - Branch.

``branches_quantity`` rays leave the centre and bend by
``branch_angle * angle_multiple`` degrees over their length.  Planets are
uniform along a ray (``r ~ U[0, ring + 100]``) with a uniform transverse
scatter ``U[-45, +45]``.  ``planets_per_branch`` planets in total go to the
rays; the rest sit in a central disc.
"""

from __future__ import annotations

import math

from . import base

TYPE_NUMBER = 6
TYPE_NAME_EN = "Branch"
TYPE_NAME_RU = "Ветви"

BRANCHES = 11
BRANCH_ANGLE = 30.0
ANGLE_MULTIPLE = 2.0
PLANETS_PER_BRANCH = base.N_PLANETS
ARM_WIDTH = 45.0  # half range of the uniform transverse offset
ANGLE_JITTER_DEG = 4.0  # sd of the initial branch angle
CENTER_DISK_RADIUS = 100.0

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "branches_quantity", "Branches quantity", "Количество лучей",
        "int", BRANCHES, 1, base.N_PLANETS,
    ),
    base.AdvancedField(
        "branch_angle", "Branch angle", "Угол луча, °",
        "float", BRANCH_ANGLE, -360.0, 360.0,
    ),
    base.AdvancedField(
        "angle_multiple", "Angle multiple", "Множитель угла",
        "float", ANGLE_MULTIPLE, 0.0, 10.0,
    ),
    base.AdvancedField(
        "planets_per_branch", "Planets per branches", "Планет в лучах",
        "int", PLANETS_PER_BRANCH, 0, base.N_PLANETS,
    ),
)


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    branches = ctx.options.int("branches_quantity", BRANCHES)
    if branches <= 0:
        raise ValueError("количество лучей должно быть положительным")
    bend = math.radians(
        ctx.options.float("branch_angle", BRANCH_ANGLE)
        * ctx.options.float("angle_multiple", ANGLE_MULTIPLE)
    )
    in_rays = min(
        ctx.options.int("planets_per_branch", PLANETS_PER_BRANCH),
        base.N_PLANETS,
    )
    in_center = base.N_PLANETS - in_rays

    arm_length = float(ctx.ring_size) + 100.0
    cx, cy = float(base.CENTER[0]), float(base.CENTER[1])

    phase = rng.uniform(0.0, 2.0 * math.pi)
    sector = 2.0 * math.pi / branches
    angles = [
        phase
        + k * sector
        + math.radians(rng.gauss(0.0, ANGLE_JITTER_DEG))
        for k in range(branches)
    ]

    counts = base.split_evenly(in_rays, branches)
    points: list[base.Point] = []
    for k in range(branches):
        for _ in range(counts[k]):
            r = rng.uniform(0.0, arm_length)
            theta = angles[k] + bend * (r / arm_length)
            offset = rng.uniform(-ARM_WIDTH, ARM_WIDTH)
            points.append(
                (
                    cx + r * math.cos(theta) - offset * math.sin(theta),
                    cy + r * math.sin(theta) + offset * math.cos(theta),
                )
            )

    if in_center:
        points.extend(
            base.disc(rng, (cx, cy), CENTER_DISK_RADIUS, in_center)
        )
    return base.TypeMap(points=points)
