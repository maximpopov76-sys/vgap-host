"""Shared contract and helpers for the XYPlan universe generators.

Every type module ``tNN_*.py`` exposes the same small interface::

    TYPE_NUMBER  : int                     # 1..11
    TYPE_NAME_EN : str
    TYPE_NAME_RU : str
    ADVANCED     : tuple[AdvancedField, ...]
    generate(ctx: TypeContext) -> TypeMap

``TypeMap.points`` holds exactly 500 points of the formation (float is fine,
``mapgen`` rounds at the end).  Homeworlds are either described by geometric
targets (``home_targets``: the nearest existing planet wins) or chosen by the
type itself (``home_indices``, 0-based indices into ``points``).  Optional
``overlays`` describe guide geometry for the preview (ring/domain/cluster
circles, honeycomb wall segments) as plain dictionaries.

The helpers here cover everything the types share: the planet field, discs,
rings, homeworld ring selection, advanced-option validation, rounding /
clamping / uniqueness, checksum adjustment and entry mixing.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Map geometry (XYPlan: field [1000, 3000], planets strictly inside it)
# ---------------------------------------------------------------------------
FIELD_MIN = 1000
FIELD_MAX = 3000
COORD_MIN = FIELD_MIN + 1  # 1001
COORD_MAX = FIELD_MAX - 1  # 2999
CENTER = (
    (FIELD_MIN + FIELD_MAX) // 2,
    (FIELD_MIN + FIELD_MAX) // 2,
)  # (2000, 2000)
N_PLANETS = 500

# Reference checksums of the XYPlan corpus ("Adjust checksum" = on).
TARGET_SUM_X = 998681
TARGET_SUM_Y = 1002633

Point = tuple[float, float]
IntPoint = tuple[int, int]


# ---------------------------------------------------------------------------
# Type contract
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AdvancedField:
    """One advanced option of a universe type (mirrors the XYPlan dialog)."""

    name: str  # API key, snake_case
    label_en: str  # XYPlan label
    label_ru: str  # label for our UI
    kind: str  # "int" | "float" | "bool" | "text"
    default: int | float | bool | str
    minimum: float | None = None
    maximum: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label_en": self.label_en,
            "label_ru": self.label_ru,
            "kind": self.kind,
            "default": self.default,
            "minimum": self.minimum,
            "maximum": self.maximum,
        }


@dataclass(frozen=True)
class Options:
    """Validated advanced options of one map (read through typed getters)."""

    values: Mapping[str, Any] = field(default_factory=dict)

    def get(self, name: str, default: Any = None) -> Any:
        return self.values.get(name, default)

    def int(self, name: str, default: int = 0) -> int:
        return int(self.values.get(name, default))

    def float(self, name: str, default: float = 0.0) -> float:
        return float(self.values.get(name, default))

    def bool(self, name: str, default: bool = False) -> bool:
        return bool(self.values.get(name, default))

    def text(self, name: str, default: str = "") -> str:
        value = self.values.get(name, default)
        return str(value)

    def __getitem__(self, name: str) -> Any:
        return self.values[name]

    def __contains__(self, name: str) -> bool:
        return name in self.values

    def as_dict(self) -> dict[str, Any]:
        return dict(self.values)


@dataclass
class TypeContext:
    """Everything a type generator may use."""

    rng: random.Random
    ring_size: int = 800
    players: int = 11
    options: Options = field(default_factory=Options)


@dataclass
class TypeMap:
    """Result of one type generator.

    ``overlays`` carries the optional guide geometry for the preview (rings,
    domain borders, honeycomb walls).  Every overlay is a plain dict:

    * ``{"kind": "circle", "x": float, "y": float, "r": float,
      "style": "solid" | "dashed", "role": str}``
    * ``{"kind": "segment", "x1": float, "y1": float,
      "x2": float, "y2": float, "role": str}``

    Roles used by the types: ``"cluster"``, ``"domain"``, ``"ripple"``,
    ``"congestion"``, ``"honeycomb"``.
    """

    points: list[Point]
    home_targets: list[Point] | None = None
    home_indices: list[int] | None = None
    overlays: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Uniform field / simple shapes
# ---------------------------------------------------------------------------
def uniform_field(
    rng: random.Random,
    count: int,
    exclude: Iterable[IntPoint] | None = None,
    lo: int = COORD_MIN,
    hi: int = COORD_MAX,
) -> list[IntPoint]:
    """``count`` unique uniform integer points in ``[lo, hi]^2``."""
    taken = {(int(x), int(y)) for x, y in (exclude or ())}
    points: list[IntPoint] = []
    attempts = 0
    limit = 1000 * count + 10_000
    while len(points) < count:
        attempts += 1
        if attempts > limit:
            raise RuntimeError("не удалось разместить свободные планеты в поле")
        point = (rng.randint(lo, hi), rng.randint(lo, hi))
        if point in taken:
            continue
        taken.add(point)
        points.append(point)
    return points


def disc(
    rng: random.Random,
    center: Point,
    radius: float,
    count: int,
) -> list[Point]:
    """``count`` points uniform inside a disc."""
    cx, cy = center
    points: list[Point] = []
    for _ in range(count):
        r = radius * math.sqrt(rng.random())
        angle = rng.uniform(0.0, 2.0 * math.pi)
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


def ring(
    rng: random.Random,
    count: int,
    radius: float,
    half_width: float = 0.0,
    jitter: float = 0.0,
    center: Point = (float(CENTER[0]), float(CENTER[1])),
) -> list[Point]:
    """``count`` points on a ring: radius + U(-half_width, half_width) + U(-jitter, jitter)."""
    cx, cy = center
    points: list[Point] = []
    for _ in range(count):
        angle = rng.uniform(0.0, 2.0 * math.pi)
        r = (
            radius
            + rng.uniform(-half_width, half_width)
            + rng.uniform(-jitter, jitter)
        )
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


def split_evenly(total: int, parts: int) -> list[int]:
    """Split ``total`` items into ``parts`` groups; the remainder goes first."""
    if parts <= 0:
        raise ValueError("число групп должно быть положительным")
    base, remainder = divmod(int(total), int(parts))
    counts = [base] * parts
    for index in range(remainder):
        counts[index] += 1
    return counts


# ---------------------------------------------------------------------------
# Homeworlds
# ---------------------------------------------------------------------------
def ring_targets(
    rng: random.Random,
    ring_size: float,
    players: int,
    center: Point = (float(CENTER[0]), float(CENTER[1])),
) -> list[Point]:
    """Geometric homeworld points: ring_size at phase + k*360/players."""
    phase = rng.uniform(0.0, 2.0 * math.pi)
    cx, cy = center
    return [
        (
            cx + ring_size * math.cos(phase + k * 2.0 * math.pi / players),
            cy + ring_size * math.sin(phase + k * 2.0 * math.pi / players),
        )
        for k in range(players)
    ]


def nearest_homes(points: Sequence[Point], targets: Sequence[Point]) -> list[int]:
    """For every target the nearest not-yet-used point (0-based index)."""
    used: set[int] = set()
    homes: list[int] = []
    for tx, ty in targets:
        best = -1
        best_d2 = math.inf
        for index, (x, y) in enumerate(points):
            if index in used:
                continue
            d2 = (x - tx) ** 2 + (y - ty) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best = index
        if best < 0:
            raise ValueError("не хватает планет для родных миров")
        used.add(best)
        homes.append(best)
    return homes


def ring_homes(
    rng: random.Random,
    points: Sequence[Point],
    ring_size: float,
    players: int,
    center: Point = (float(CENTER[0]), float(CENTER[1])),
) -> list[int]:
    """Homeworlds for the ring rule: nearest unused planet to each ring point."""
    return nearest_homes(points, ring_targets(rng, ring_size, players, center))


# ---------------------------------------------------------------------------
# Advanced options
# ---------------------------------------------------------------------------
def validate_advanced(
    fields: Sequence[AdvancedField],
    values: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Merge defaults, reject unknown names and out-of-range values."""
    specs = {item.name: item for item in fields}
    given = dict(values or {})
    unknown = sorted(set(given) - set(specs))
    if unknown:
        raise ValueError(
            "неизвестные опции для этого типа: " + ", ".join(unknown)
        )
    result: dict[str, Any] = {}
    for name, item in specs.items():
        raw = given.get(name, item.default)
        if item.kind == "bool":
            if isinstance(raw, bool):
                value: Any = raw
            elif raw in (0, 1):
                value = bool(raw)
            else:
                raise ValueError(f"опция {name}: ожидается true/false")
        elif item.kind == "int":
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError(f"опция {name}: ожидается целое число")
            if float(raw) != int(raw):
                raise ValueError(f"опция {name}: ожидается целое число")
            value = int(raw)
        elif item.kind == "float":
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError(f"опция {name}: ожидается число")
            value = float(raw)
        elif item.kind == "text":
            if not isinstance(raw, str):
                raise ValueError(f"опция {name}: ожидается строка")
            value = raw
        else:  # pragma: no cover - developer error in a type module
            raise ValueError(f"опция {name}: неизвестный вид {item.kind}")
        if item.kind in ("int", "float"):
            if item.minimum is not None and value < item.minimum:
                raise ValueError(
                    f"опция {name}: значение {value} меньше допустимого {item.minimum}"
                )
            if item.maximum is not None and value > item.maximum:
                raise ValueError(
                    f"опция {name}: значение {value} больше допустимого {item.maximum}"
                )
        result[name] = value
    return result


# ---------------------------------------------------------------------------
# Rounding, clamping, uniqueness
# ---------------------------------------------------------------------------
def round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def clamp(value: int, lo: int = COORD_MIN, hi: int = COORD_MAX) -> int:
    return lo if value < lo else hi if value > hi else value


def to_integers(
    points: Iterable[Point],
    lo: int = COORD_MIN,
    hi: int = COORD_MAX,
) -> list[IntPoint]:
    """Round to integers and clamp into the planet field."""
    return [
        (clamp(round_half_up(x), lo, hi), clamp(round_half_up(y), lo, hi))
        for x, y in points
    ]


def make_unique(
    points: Sequence[IntPoint],
    rng: random.Random,
    lo: int = COORD_MIN,
    hi: int = COORD_MAX,
) -> list[IntPoint]:
    """Nudge duplicates apart so that all points are distinct."""
    result = list(points)
    seen: set[IntPoint] = set()
    for index, (x, y) in enumerate(result):
        if (x, y) not in seen:
            seen.add((x, y))
            continue
        placed = False
        for _ in range(200):
            nx = clamp(x + rng.randint(-3, 3), lo, hi)
            ny = clamp(y + rng.randint(-3, 3), lo, hi)
            if (nx, ny) not in seen:
                result[index] = (nx, ny)
                seen.add((nx, ny))
                placed = True
                break
        if placed:
            continue
        while True:  # extremely dense map: fall back to a fresh point
            candidate = (rng.randint(lo, hi), rng.randint(lo, hi))
            if candidate not in seen:
                result[index] = candidate
                seen.add(candidate)
                break
    return result


# ---------------------------------------------------------------------------
# Checksum adjustment (plan §4.1: global shift, clamp, +-1 remainder)
# ---------------------------------------------------------------------------
def _shift_axis_to_sum(
    points: list[IntPoint],
    axis: int,
    target: int,
    rng: random.Random,
    lo: int,
    hi: int,
) -> list[IntPoint]:
    pts = list(points)
    n = len(pts)
    occupied = set(pts)

    delta = target - sum(point[axis] for point in pts)
    if delta:
        base = int(delta / n)  # trunc towards zero
        if base:
            order = list(range(n))
            rng.shuffle(order)
            for index in order:
                point = pts[index]
                value = min(hi, max(lo, point[axis] + base))
                if value == point[axis]:
                    continue
                moved = (
                    (value, point[1]) if axis == 0 else (point[0], value)
                )
                if moved in occupied:
                    continue
                occupied.discard(point)
                occupied.add(moved)
                pts[index] = moved

    guard = 0
    while True:
        delta = target - sum(point[axis] for point in pts)
        if delta == 0:
            break
        step = 1 if delta > 0 else -1
        moved_count = 0
        order = list(range(n))
        rng.shuffle(order)
        for index in order:
            if delta == 0:
                break
            point = pts[index]
            value = point[axis] + step
            if not lo <= value <= hi:
                continue
            moved = (value, point[1]) if axis == 0 else (point[0], value)
            if moved in occupied:
                continue
            occupied.discard(point)
            occupied.add(moved)
            pts[index] = moved
            delta -= step
            moved_count += 1
        guard += 1
        if moved_count == 0 or guard > 10_000:
            raise RuntimeError(
                "не удалось подогнать контрольную сумму в пределах поля"
            )
    return pts


def adjust_checksum(
    points: Sequence[IntPoint],
    rng: random.Random,
    target_x: int = TARGET_SUM_X,
    target_y: int = TARGET_SUM_Y,
    lo: int = COORD_MIN,
    hi: int = COORD_MAX,
) -> list[IntPoint]:
    """Bring the map to the reference sums, keeping it unique and in the field."""
    pts = make_unique(to_integers(points, lo, hi), rng, lo, hi)
    pts = _shift_axis_to_sum(pts, 0, target_x, rng, lo, hi)
    pts = _shift_axis_to_sum(pts, 1, target_y, rng, lo, hi)
    return pts


def mean_shift(
    before: Sequence[IntPoint],
    after: Sequence[IntPoint],
) -> IntPoint:
    """Rounded average movement from ``before`` to ``after`` (per axis)."""
    if not before or len(before) != len(after):
        return 0, 0
    n = len(before)
    dx = sum(p[0] for p in after) / n - sum(p[0] for p in before) / n
    dy = sum(p[1] for p in after) / n - sum(p[1] for p in before) / n
    return round_half_up(dx), round_half_up(dy)


def shift_overlays(
    overlays: Iterable[dict[str, Any]],
    dx: float = 0.0,
    dy: float = 0.0,
) -> list[dict[str, Any]]:
    """Translate circle/segment overlays by ``(dx, dy)`` (copies, no mutation)."""
    shifted: list[dict[str, Any]] = []
    for overlay in overlays:
        item = dict(overlay)
        kind = item.get("kind")
        if kind == "circle":
            item["x"] = float(item["x"]) + dx
            item["y"] = float(item["y"]) + dy
        elif kind == "segment":
            item["x1"] = float(item["x1"]) + dx
            item["y1"] = float(item["y1"]) + dy
            item["x2"] = float(item["x2"]) + dx
            item["y2"] = float(item["y2"]) + dy
        shifted.append(item)
    return shifted


# ---------------------------------------------------------------------------
# Mixing entries
# ---------------------------------------------------------------------------
def mix_entries(
    entries: Sequence[Any],
    homes: Sequence[int],
    rng: random.Random,
) -> tuple[list[Any], list[int]]:
    """Shuffle entries; home indices follow their entries to the new positions."""
    order = list(range(len(entries)))
    rng.shuffle(order)
    mixed = [entries[index] for index in order]
    position = {old: new for new, old in enumerate(order)}
    return mixed, [position[home] for home in homes]
