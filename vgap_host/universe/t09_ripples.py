"""XYPlan universe type 9 - Ripples.

Two planetary rings around the map centre plus free planets:
``internal_planets`` at ``internal_radius`` and ``external_planets`` at
``external_radius``, each ring being a band of +/-50 ly with an extra +/-25 ly
jitter; the remaining planets are free and uniform over the field.

Homeworlds are split between the two rings: ``n_in + n_out = players`` and the
proportion minimises ``|2*R_in*sin(pi/n_in) - 2*R_out*sin(pi/n_out)|`` so the
distances between neighbouring homeworlds are as equal as possible.  The
dialog's per-ring player counts are honoured when they add up to ``players``,
otherwise the equal-chord law decides.  Homeworlds are the nearest existing
planets to the geometric points; planets are never moved.

Overlays: the dashed inner ring (role ``"ripple"``) and the outer ring when
``external_radius`` differs from the viewer's ``ring_size``.
"""

from __future__ import annotations

import math

from . import base

TYPE_NUMBER = 9
TYPE_NAME_EN = "Ripples"
TYPE_NAME_RU = "Волны"

INTERNAL_RADIUS = 350.0
INTERNAL_PLANETS = 100
INTERNAL_PLAYERS = 3
EXTERNAL_RADIUS = 800.0
EXTERNAL_PLANETS = 250
EXTERNAL_PLAYERS = 8

BAND_HALF_WIDTH = 50.0
JITTER = 25.0

ADVANCED: tuple[base.AdvancedField, ...] = (
    base.AdvancedField(
        "internal_radius", "Internal circle radius, ly",
        "Радиус внутреннего кольца, ly", "float",
        INTERNAL_RADIUS, 1.0, 2000.0,
    ),
    base.AdvancedField(
        "internal_planets", "Planets in internal circle",
        "Планет во внутреннем кольце", "int",
        INTERNAL_PLANETS, 0, base.N_PLANETS,
    ),
    base.AdvancedField(
        "internal_players", "Players for internal circle",
        "Игроков на внутреннем кольце", "int",
        INTERNAL_PLAYERS, 1, 11,
    ),
    base.AdvancedField(
        "external_radius", "External circle radius, ly",
        "Радиус внешнего кольца, ly", "float",
        EXTERNAL_RADIUS, 1.0, 2000.0,
    ),
    base.AdvancedField(
        "external_planets", "Planets in external circle",
        "Планет во внешнем кольце", "int",
        EXTERNAL_PLANETS, 0, base.N_PLANETS,
    ),
    base.AdvancedField(
        "external_players", "Players for external circle",
        "Игроков на внешнем кольце", "int",
        EXTERNAL_PLAYERS, 1, 11,
    ),
)


def chord_split(players: int, r_in: float, r_out: float) -> tuple[int, int]:
    """Split homeworlds between the rings, equalising the chord distances."""
    if players <= 0:
        raise ValueError("количество игроков должно быть положительным")
    if players == 1:
        return 1, 0
    best = (1, players - 1)
    best_err: float | None = None
    for n_in in range(1, players):
        n_out = players - n_in
        err = abs(
            2.0 * r_in * math.sin(math.pi / n_in)
            - 2.0 * r_out * math.sin(math.pi / n_out)
        )
        if best_err is None or err < best_err:
            best_err = err
            best = (n_in, n_out)
    return best


def generate(ctx: base.TypeContext) -> base.TypeMap:
    rng = ctx.rng
    players = ctx.players
    r_in = ctx.options.float("internal_radius", INTERNAL_RADIUS)
    n_in = ctx.options.int("internal_planets", INTERNAL_PLANETS)
    p_in = ctx.options.int("internal_players", INTERNAL_PLAYERS)
    r_out = ctx.options.float("external_radius", EXTERNAL_RADIUS)
    n_out = ctx.options.int("external_planets", EXTERNAL_PLANETS)
    p_out = ctx.options.int("external_players", EXTERNAL_PLAYERS)

    if r_in >= r_out:
        raise ValueError("радиус внутреннего кольца должен быть меньше внешнего")
    if n_in + n_out > base.N_PLANETS:
        raise ValueError(
            f"планет в кольцах {n_in + n_out} больше {base.N_PLANETS}"
        )

    if players >= 2 and p_in + p_out == players:
        n_home_in, n_home_out = p_in, p_out
    else:
        n_home_in, n_home_out = chord_split(players, r_in, r_out)

    points: list[base.Point] = []
    points.extend(
        base.ring(
            rng, n_in, radius=r_in,
            half_width=BAND_HALF_WIDTH, jitter=JITTER,
        )
    )
    points.extend(
        base.ring(
            rng, n_out, radius=r_out,
            half_width=BAND_HALF_WIDTH, jitter=JITTER,
        )
    )
    points.extend(
        (float(x), float(y))
        for x, y in base.uniform_field(
            rng, base.N_PLANETS - n_in - n_out
        )
    )

    cx, cy = float(base.CENTER[0]), float(base.CENTER[1])
    targets: list[base.Point] = []
    for radius, count in ((r_in, n_home_in), (r_out, n_home_out)):
        if count <= 0:
            continue
        phase = rng.uniform(0.0, 2.0 * math.pi)
        for k in range(count):
            angle = phase + k * 2.0 * math.pi / count
            targets.append(
                (cx + radius * math.cos(angle), cy + radius * math.sin(angle))
            )
    overlays = [
        {
            "kind": "circle",
            "x": cx,
            "y": cy,
            "r": float(r_in),
            "style": "dashed",
            "role": "ripple",
        }
    ]
    if float(r_out) != float(ctx.ring_size):
        overlays.append(
            {
                "kind": "circle",
                "x": cx,
                "y": cy,
                "r": float(r_out),
                "style": "dashed",
                "role": "ripple",
            }
        )
    return base.TypeMap(points=points, home_targets=targets, overlays=overlays)
