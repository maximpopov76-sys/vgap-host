"""XYPlan universe type 8 - Cirrus.

The map is 100 identical 5-planet stamps ("clouds"): the glyph shape is fixed
(no rotation, no mirroring) and only the anchor position is random.  Stamps
keep a minimum separation so different clouds never merge.  There are no free
planets; homeworlds follow the common ring rule.
"""

from __future__ import annotations

from . import base

TYPE_NUMBER = 8
TYPE_NAME_EN = "Cirrus"
TYPE_NAME_RU = "Перистые облака"

STAMPS = 100
#: Offsets of the five stamp planets from its anchor (the same for all stamps).
GLYPH: tuple[base.IntPoint, ...] = (
    (-23, -13),
    (-3, -9),
    (-3, 3),
    (13, -1),
    (17, 19),
)
ANCHOR_MARGIN = 40  # keeps the whole stamp inside the field
#: Minimal distance between planets of different stamps (inside one stamp the
#: longest pair is ~20.4 ly, so clouds stay separate up to 25 ly).
STAMP_SEPARATION = 32.0

ADVANCED: tuple[base.AdvancedField, ...] = ()


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    lo = float(base.FIELD_MIN + ANCHOR_MARGIN)
    hi = float(base.FIELD_MAX - ANCHOR_MARGIN)
    limit = STAMP_SEPARATION * STAMP_SEPARATION
    points: list[base.Point] = []
    for _stamp in range(STAMPS):
        while True:
            ax = rng.uniform(lo, hi)
            ay = rng.uniform(lo, hi)
            stamp = [(ax + dx, ay + dy) for dx, dy in GLYPH]
            if all(
                (sx - px) ** 2 + (sy - py) ** 2 >= limit
                for sx, sy in stamp
                for px, py in points
            ):
                break
        points.extend(stamp)
    return base.TypeMap(points=points)
