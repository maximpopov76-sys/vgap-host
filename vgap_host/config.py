"""Compatibility reader/writer for the old ``VGAP.INI`` file."""

from __future__ import annotations

import configparser
from dataclasses import dataclass
from pathlib import Path


@dataclass
class GameEntry:
    name: str
    race: int
    game_dir: Path
    host_dir: Path


class HostConfig:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.parser = configparser.ConfigParser(interpolation=None)
        self.parser.optionxform = str  # preserve original option names
        if self.path.exists():
            with self.path.open("r", encoding="cp1251", errors="replace") as fh:
                self.parser.read_file(fh)

    def games(self) -> list[GameEntry]:
        result: list[GameEntry] = []
        if not self.parser.has_section("Games"):
            return result
        for index in range(21):
            name = self.parser.get("Games", f"Name{index}", fallback="").strip()
            if not name:
                continue
            race_raw = self.parser.get("Games", f"Race{index}", fallback="1")
            try:
                race = int(race_raw)
            except ValueError:
                race = 1
            result.append(
                GameEntry(
                    name=name,
                    race=race,
                    game_dir=Path(self.parser.get("Games", f"Game{index}", fallback="")),
                    host_dir=Path(self.parser.get("Games", f"Host{index}", fallback="")),
                )
            )
        return result

    def sections(self) -> list[str]:
        return self.parser.sections()

    def get_section(self, name: str) -> dict[str, str]:
        if not self.parser.has_section(name):
            return {}
        return dict(self.parser.items(name))

    def save(self) -> None:
        with self.path.open("w", encoding="cp1251", errors="replace", newline="\r\n") as fh:
            self.parser.write(fh)
