"""Game directory backups.

Backups are sibling directories named ``<game>.BAK<N>``.  They never appear
in the game list and can be restored with an automatic safety backup of the
current state.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

BACKUP_RE = re.compile(r"^(?P<game>.+)\.BAK(?P<number>\d+)$")


def _validate_game(game_dir: str | Path) -> Path:
    game_dir = Path(game_dir).resolve()
    if not game_dir.is_dir():
        raise FileNotFoundError(f"каталог игры не найден: {game_dir}")
    return game_dir


def backup_entries(game_dir: str | Path) -> list[dict[str, object]]:
    game_dir = _validate_game(game_dir)
    result: list[dict[str, object]] = []
    for entry in game_dir.parent.iterdir():
        if not entry.is_dir():
            continue
        match = BACKUP_RE.match(entry.name)
        if not match or match.group("game") != game_dir.name:
            continue
        result.append(
            {
                "name": entry.name,
                "path": str(entry),
                "number": int(match.group("number")),
                "updated": entry.stat().st_mtime,
            }
        )
    result.sort(key=lambda item: int(item["number"]))
    return result


def next_backup_path(game_dir: str | Path) -> Path:
    game_dir = _validate_game(game_dir)
    numbers = [int(item["number"]) for item in backup_entries(game_dir)]
    number = max(numbers, default=0) + 1
    return game_dir.parent / f"{game_dir.name}.BAK{number}"


def create_backup(game_dir: str | Path) -> dict[str, object]:
    game_dir = _validate_game(game_dir)
    target = next_backup_path(game_dir)
    shutil.copytree(game_dir, target)
    return {
        "name": target.name,
        "path": str(target),
        "number": int(BACKUP_RE.match(target.name).group("number")),  # type: ignore[union-attr]
        "updated": target.stat().st_mtime,
    }


def restore_backup(game_dir: str | Path, backup_name: str) -> dict[str, object]:
    game_dir = _validate_game(game_dir)
    if not BACKUP_RE.match(backup_name) or not backup_name.startswith(game_dir.name + ".BAK"):
        raise ValueError(f"некорректное имя бэкапа: {backup_name}")
    backup_dir = game_dir.parent / backup_name
    if not backup_dir.is_dir():
        raise FileNotFoundError(f"бэкап не найден: {backup_dir}")

    safety = create_backup(game_dir)
    staging = game_dir.parent / f".{game_dir.name}.restore"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        shutil.copytree(backup_dir, staging)
        shutil.rmtree(game_dir)
        staging.rename(game_dir)
    except Exception:
        # Try to leave the original game usable.
        if not game_dir.exists() and staging.exists():
            staging.rename(game_dir)
        elif staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return {
        "restored": backup_name,
        "safety_backup": safety["name"],
    }
