"""Persistent settings for the universe master (``config/master.json``).

The master panel lets the administrator tune the defaults used by
``POST /api/master``.  Settings live next to the workspace file so tests can
redirect everything with ``VGAP_WORKSPACE_FILE``; ``VGAP_MASTER_SETTINGS_FILE``
overrides the location explicitly when needed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .master import DEFAULT_HOMEWORLDS
from .workspace import workspace_file

HOMES_COUNT = 11
MIN_HOME = 1
MAX_HOME = 500


def master_settings_file() -> Path:
    override = os.environ.get("VGAP_MASTER_SETTINGS_FILE")
    if override:
        return Path(override).expanduser().resolve()
    return (workspace_file().parent / "master.json").resolve()


def default_settings() -> dict[str, Any]:
    return {
        "seed": 1,
        "races": 11,
        "planets_per_race": 5,
        "homes": list(DEFAULT_HOMEWORLDS),
    }


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field}: ожидается целое число, получено {value!r}")
    return value


def validate_master_settings(data: Any) -> dict[str, Any]:
    """Validate a settings mapping and return a normalised copy.

    Raises ``ValueError`` with a human-readable Russian message.
    """
    if not isinstance(data, dict):
        raise ValueError("настройки мастера: ожидается объект JSON")
    merged = default_settings()
    merged.update({key: data[key] for key in merged if key in data})

    seed = _as_int(merged["seed"], "seed")
    races = _as_int(merged["races"], "races")
    if not 1 <= races <= 11:
        raise ValueError(f"races: должно быть в диапазоне 1..11, получено {races}")
    planets_per_race = _as_int(merged["planets_per_race"], "planets_per_race")
    if not 1 <= planets_per_race <= 500:
        raise ValueError(
            "planets_per_race: должно быть в диапазоне 1..500, "
            f"получено {planets_per_race}"
        )

    homes = merged["homes"]
    if not isinstance(homes, (list, tuple)) or len(homes) != HOMES_COUNT:
        raise ValueError(
            f"homes: нужно ровно {HOMES_COUNT} номеров планет, "
            f"получено {len(homes) if isinstance(homes, (list, tuple)) else homes!r}"
        )
    normalised: list[int] = []
    for value in homes:
        home = _as_int(value, "homes")
        if not MIN_HOME <= home <= MAX_HOME:
            raise ValueError(
                f"homes: планета {home} вне диапазона {MIN_HOME}..{MAX_HOME}"
            )
        normalised.append(home)
    if len(set(normalised)) != len(normalised):
        duplicates = sorted({h for h in normalised if normalised.count(h) > 1})
        raise ValueError(
            "homes: планеты не должны повторяться: " + ", ".join(map(str, duplicates))
        )

    return {
        "seed": seed,
        "races": races,
        "planets_per_race": planets_per_race,
        "homes": normalised,
    }


def load_master_settings() -> dict[str, Any]:
    """Read saved settings; a missing or broken file falls back to defaults."""
    path = master_settings_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_settings()
    try:
        return validate_master_settings(data)
    except ValueError:
        return default_settings()


def save_master_settings(settings: Any) -> dict[str, Any]:
    """Validate and persist settings, returning the normalised payload."""
    data = validate_master_settings(settings)
    path = master_settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return data
