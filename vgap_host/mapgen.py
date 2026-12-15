"""XYPlan map generator: public API, type dispatcher and file writers.

The generator produces the 500-record ``XYPLAN.DAT`` that PLANETS.EXE and
VPA expect, together with ``homes.lst``, map metadata and a PNG preview.
Coordinates live in the field ``[1000, 3000]`` (planets in ``[1001, 2999]``);
classic clients verify ``ΣX == 998681`` and ``ΣY == 1002633`` when
``adjust_checksum`` is on.

Universe types live in :mod:`vgap_host.universe` (one module per type) and are
imported lazily, so modules can be added without touching this file.
"""

from __future__ import annotations

import importlib
import json
import random
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .universe import base

TARGET_SUM_X = base.TARGET_SUM_X
TARGET_SUM_Y = base.TARGET_SUM_Y

WRAP_OFFSET = 1000
WRAP_SIZE = 2000
WRAP_END = WRAP_OFFSET + WRAP_SIZE  # 3000

CENTER = base.CENTER
N_PLANETS = base.N_PLANETS

#: Numbers and names of the 11 XYPlan universe types.  The name is also the
#: suffix of the module in ``vgap_host/universe`` (``t01_random`` ...).
TYPE_NAMES: dict[int, tuple[str, str]] = {
    1: ("Random", "Случайная"),
    2: ("Spiral", "Спираль"),
    3: ("Circle", "Кольцо"),
    4: ("Star clusters", "Звёздные скопления"),
    5: ("Artificial", "Искусственная"),
    6: ("Branch", "Ветви"),
    7: ("Domains", "Домены"),
    8: ("Cirrus", "Перистые облака"),
    9: ("Ripples", "Волны"),
    10: ("Honeycomb", "Соты"),
    11: ("Round dance", "Хоровод"),
}

_TYPE_MODULES = {
    1: "t01_random",
    2: "t02_spiral",
    3: "t03_circle",
    4: "t04_clusters",
    5: "t05_artificial",
    6: "t06_branch",
    7: "t07_domains",
    8: "t08_cirrus",
    9: "t09_ripples",
    10: "t10_honeycomb",
    11: "t11_rounddance",
}


# ---------------------------------------------------------------------------
# Public data model
# ---------------------------------------------------------------------------
@dataclass
class MapSpec:
    universe_type: int = 1
    seed: int = 1
    ring_size: int = 800
    players: int = 11
    adjust_checksum: bool = True
    mix_numbers: bool = False
    advanced: dict[str, float | int | bool] = field(default_factory=dict)

    def validate(self) -> None:
        if not isinstance(self.universe_type, int) or not 1 <= self.universe_type <= 11:
            raise ValueError(
                f"неизвестный тип вселенной: {self.universe_type!r} (ожидается 1..11)"
            )
        if not isinstance(self.seed, int) or self.seed < 0:
            raise ValueError("seed должен быть неотрицательным целым числом")
        if not isinstance(self.ring_size, int) or self.ring_size < 0:
            raise ValueError("ring size должен быть неотрицательным целым числом")
        if not isinstance(self.players, int) or not 1 <= self.players <= 11:
            raise ValueError("players quantity должен быть в диапазоне 1..11")
        if not isinstance(self.advanced, dict):
            raise ValueError("advanced должен быть словарём опций")


@dataclass
class MapResult:
    entries: list[tuple[int, int, int]]  # 500 records for xyplan.dat
    visible: list[tuple[int, int]]  # same points before mixing, formation order
    homes: list[int]  # 0-based indices into the final (mixed) entries
    universe_type: int
    settings: dict[str, Any]  # all used options (for the JSON metadata)
    checksum_mode: str  # "exact" | "none"
    sum_x: int
    sum_y: int
    overlays: list[dict[str, Any]] = field(default_factory=list)  # preview guides


# ---------------------------------------------------------------------------
# Type dispatch
# ---------------------------------------------------------------------------
def _import_type(universe_type: int):
    name = _TYPE_MODULES[universe_type]
    return importlib.import_module(f".universe.{name}", __package__)


def _type_module(universe_type: int):
    if universe_type not in _TYPE_MODULES:
        raise ValueError(
            f"неизвестный тип вселенной: {universe_type} (ожидается 1..11)"
        )
    try:
        return _import_type(universe_type)
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.rsplit(".", 1)[-1] == _TYPE_MODULES[universe_type]:
            raise ValueError(
                f"тип вселенной {universe_type} ещё не реализован"
            ) from exc
        raise


def type_catalog() -> list[dict[str, Any]]:
    """Description of all 11 types and their advanced options (for the UI)."""
    catalog: list[dict[str, Any]] = []
    for number in range(1, 12):
        name_en, name_ru = TYPE_NAMES[number]
        advanced: list[dict[str, Any]] = []
        try:
            module = _import_type(number)
        except ModuleNotFoundError:
            module = None
        if module is not None:
            name_en = module.TYPE_NAME_EN
            name_ru = module.TYPE_NAME_RU
            advanced = [item.to_dict() for item in module.ADVANCED]
        catalog.append(
            {
                "value": number,
                "name_en": name_en,
                "name_ru": name_ru,
                "advanced": advanced,
            }
        )
    return catalog


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
def wrap_coord(value: int) -> int:
    """Wrap a coordinate into the classic ``[1000, 3000)`` window."""
    return ((value - WRAP_OFFSET) % WRAP_SIZE) + WRAP_OFFSET


def _homeworlds(
    tmap: base.TypeMap,
    points: list[tuple[int, int]],
    spec: MapSpec,
    rng: random.Random,
) -> list[int]:
    if tmap.home_indices is not None:
        homes = [int(index) for index in tmap.home_indices]
        if len(homes) != spec.players or len(set(homes)) != len(homes):
            raise ValueError("генератор вернул некорректный список родных миров")
        if any(not 0 <= index < len(points) for index in homes):
            raise ValueError("индекс родного мира вне диапазона планет")
        return homes
    if tmap.home_targets is not None:
        return base.nearest_homes(points, tmap.home_targets)
    return base.ring_homes(rng, points, spec.ring_size, spec.players)


def generate(spec: MapSpec) -> MapResult:
    """Generate one 500-planet XYPlan map."""
    spec.validate()
    module = _type_module(spec.universe_type)
    advanced = base.validate_advanced(module.ADVANCED, spec.advanced)

    rng = random.Random(spec.seed)
    context = base.TypeContext(
        rng=rng,
        ring_size=spec.ring_size,
        players=spec.players,
        options=base.Options(advanced),
    )
    tmap = module.generate(context)
    if len(tmap.points) != N_PLANETS:
        raise ValueError(
            f"генератор типа {spec.universe_type} вернул "
            f"{len(tmap.points)} планет вместо {N_PLANETS}"
        )

    points = base.to_integers(tmap.points)
    points = base.make_unique(points, rng)
    if spec.adjust_checksum:
        before_shift = points
        points = base.adjust_checksum(points, rng)
        dx, dy = base.mean_shift(before_shift, points)
        overlays = base.shift_overlays(tmap.overlays, dx, dy)
        checksum_mode = "exact"
    else:
        overlays = [dict(overlay) for overlay in tmap.overlays]
        checksum_mode = "none"

    homes = _homeworlds(tmap, points, spec, rng)

    entries: list[tuple[int, int, int]] = [(x, y, 0) for x, y in points]
    visible = list(points)
    if spec.mix_numbers:
        entries, homes = base.mix_entries(entries, homes, rng)

    sum_x = sum(entry[0] for entry in entries)
    sum_y = sum(entry[1] for entry in entries)
    settings = {
        "universe_type": spec.universe_type,
        "type_name_en": module.TYPE_NAME_EN,
        "type_name_ru": module.TYPE_NAME_RU,
        "seed": spec.seed,
        "ring_size": spec.ring_size,
        "players": spec.players,
        "adjust_checksum": spec.adjust_checksum,
        "mix_numbers": spec.mix_numbers,
        "advanced": advanced,
    }
    return MapResult(
        entries=entries,
        visible=visible,
        homes=homes,
        universe_type=spec.universe_type,
        settings=settings,
        checksum_mode=checksum_mode,
        sum_x=sum_x,
        sum_y=sum_y,
        overlays=overlays,
    )


# ---------------------------------------------------------------------------
# File output
# ---------------------------------------------------------------------------
_XYPLAN_RECORD = struct.Struct("<HHH")


def write_xyplan_dat(path: str | Path, entries: list[tuple[int, int, int]]) -> None:
    if len(entries) != N_PLANETS:
        raise ValueError(f"ожидается {N_PLANETS} записей, получено {len(entries)}")
    data = b"".join(
        _XYPLAN_RECORD.pack(int(x), int(y), int(owner)) for x, y, owner in entries
    )
    Path(path).write_bytes(data)


def write_homes_lst(path: str | Path, homes: list[int]) -> None:
    """Write homeworld indices 1-based, one per line, CRLF (as XYPlan does)."""
    data = "".join(f"{int(home) + 1}\r\n" for home in homes)
    Path(path).write_bytes(data.encode("ascii"))


def write_metadata(path: str | Path, result: MapResult) -> None:
    payload = {
        "format": 1,
        "universe_type": result.universe_type,
        "settings": result.settings,
        "checksum_mode": result.checksum_mode,
        "sum_x": result.sum_x,
        "sum_y": result.sum_y,
        "homes": [home + 1 for home in result.homes],
    }
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# --- minimal PNG writer (stdlib: struct + zlib) ----------------------------
def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PLANET_RGB = (255, 255, 255)
_HOME_RGB = (255, 255, 255)
DEFAULT_PNG_SIZE = 1024


def _png_radius(size: int, divisor: int, minimum: int) -> int:
    """Scale a marker radius with image size so it stays visible in thumbnails."""
    return max(minimum, round(size / divisor))


def _map_pixel(x: int, y: int, size: int) -> tuple[int, int]:
    """Project field coordinates onto a pixel; Y grows upwards in the field."""
    last = size - 1
    px = round((int(x) - WRAP_OFFSET) * last / WRAP_SIZE)
    py = last - round((int(y) - WRAP_OFFSET) * last / WRAP_SIZE)
    return min(last, max(0, px)), min(last, max(0, py))


def _fill_disc(
    raw: bytearray,
    size: int,
    cx: int,
    cy: int,
    radius: int,
    rgb: tuple[int, int, int],
) -> None:
    """Paint a filled circle into an RGB buffer that has a filter byte per row."""
    stride = size * 3 + 1
    color = bytes(rgb)
    limit = radius * radius
    for dy in range(-radius, radius + 1):
        y = cy + dy
        if not 0 <= y < size:
            continue
        row = y * stride + 1
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy > limit:
                continue
            x = cx + dx
            if 0 <= x < size:
                offset = row + x * 3
                raw[offset : offset + 3] = color


def render_map_png(
    path: str | Path,
    visible: list[tuple[int, int]],
    homes: list[int],
    size: int = DEFAULT_PNG_SIZE,
) -> None:
    """Write the map as a square RGB PNG drawn from the real coordinates.

    Planets and home worlds are white discs on black. Radii scale with the
    image size so points remain visible in small thumbnails while staying
    separate on a full-size map.
    """
    if not isinstance(size, int) or size < 8 or size % 8:
        raise ValueError(
            "размер картинки должен быть целым, не меньше 8 и делиться на 8"
        )
    planet_r = _png_radius(size, 170, 3)
    home_r = max(planet_r + 2, _png_radius(size, 96, 5))
    stride = size * 3 + 1
    raw = bytearray(stride * size)  # filter byte 0 + black pixels
    for x, y in visible:
        px, py = _map_pixel(x, y, size)
        _fill_disc(raw, size, px, py, planet_r, _PLANET_RGB)
    for home in homes:
        x, y = visible[home]
        px, py = _map_pixel(x, y, size)
        _fill_disc(raw, size, px, py, home_r, _HOME_RGB)

    png = _PNG_SIGNATURE
    png += _png_chunk(
        b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    )
    png += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += _png_chunk(b"IEND", b"")
    Path(path).write_bytes(png)
