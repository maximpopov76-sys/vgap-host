#!/usr/bin/env python3
"""Turn-20 metrics of one arena match, per bot race.

The self-improvement loop (``bots/bot_metrics/stats_try_N.md``) needs the
same numbers every try: mines, factories, supplies, mined minerals, credits,
alchemy/refinery ships, freighters and warships, plus the colonies founded
since turn 1.  This tool reads the archived RSTs of an arena match and
prints them as markdown or JSON.

The match may be a finished archive (``turns.tar.gz``) or a live work
directory (``turns/tNNN/rst/playerN.rst``).

Usage::

    python -m bots.tools.bot_metrics /mnt/vgap-arena-ram/vgap-arena/s301-t20-... \\
        --turn 20 --races 1-6
    python -m bots.tools.bot_metrics arena/matches/s101-... --json
"""

from __future__ import annotations

import argparse
import json
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

from bots.arena.score import scores_from_rst
from vgap_bot.hullfunc import FUNC_ALCHEMY, FUNC_ADVANCED_REFINERY, FUNC_REFINERY
from vgap_bot.military import HULLS, hull_has_function
from vgap_bot.rst import parse_rst
from vgap_bot.world import World

__all__ = [
    "RaceMetrics",
    "collect",
    "parse_races",
    "render_markdown",
]

MINERALS = ("T", "D", "M", "N")


@dataclass
class RaceMetrics:
    race: int
    turn: int
    planets: int = 0
    planets_start: int = 0
    bases: int = 0
    ships: int = 0
    factories: int = 0
    factories_start: int = 0
    mines: int = 0
    mines_start: int = 0
    supplies: int = 0
    credits: int = 0
    mined: int = 0
    mined_start: int = 0
    htech: int = 0
    alchemy: int = 0
    refinery: int = 0
    freighters: int = 0
    warships: int = 0
    score: int = 0
    detail: dict = field(default_factory=dict)

    @property
    def new_planets(self) -> int:
        return self.planets - self.planets_start

    def as_dict(self) -> dict:
        return {
            "race": self.race,
            "turn": self.turn,
            "planets": self.planets,
            "new_planets": self.new_planets,
            "bases": self.bases,
            "ships": self.ships,
            "factories": self.factories,
            "factories_growth": self.factories - self.factories_start,
            "mines": self.mines,
            "mines_growth": self.mines - self.mines_start,
            "supplies": self.supplies,
            "credits": self.credits,
            "mined": self.mined,
            "mined_growth": self.mined - self.mined_start,
            "htech": self.htech,
            "alchemy": self.alchemy,
            "refinery": self.refinery,
            "freighters": self.freighters,
            "warships": self.warships,
            "score": self.score,
        }


# ---------------------------------------------------------------------------
# reading turns (archive or live work directory)
# ---------------------------------------------------------------------------
class TurnSource:
    """Reads ``tNNN/rst/playerN.rst`` from a match archive or work dir."""

    def __init__(self, match: Path):
        self.match = match
        self._tar: tarfile.TarFile | None = None
        archive = match / "turns.tar.gz"
        if archive.is_file():
            self._tar = tarfile.open(archive, "r:gz")
        elif not (match / "turns").is_dir():
            raise FileNotFoundError(
                f"{match}: neither turns.tar.gz nor turns/ exists"
            )

    def close(self) -> None:
        if self._tar is not None:
            self._tar.close()

    def __enter__(self) -> "TurnSource":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def rst_bytes(self, turn: int, race: int) -> bytes | None:
        name = f"player{race}.rst"
        if self._tar is not None:
            member = f"turns/t{turn:03d}/rst/{name}"
            try:
                extracted = self._tar.extractfile(member)
            except KeyError:
                return None
            return extracted.read() if extracted is not None else None
        path = self.match / "turns" / f"t{turn:03d}" / "rst" / name
        return path.read_bytes() if path.is_file() else None

    def world(self, turn: int, race: int) -> World | None:
        raw = self.rst_bytes(turn, race)
        if raw is None:
            return None
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".rst") as handle:
            handle.write(raw)
            handle.flush()
            return World.from_rst(parse_rst(handle.name))


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------
def _ship_kind(hull: int) -> str:
    if hull_has_function(hull, FUNC_ALCHEMY):
        return "alchemy"
    if hull_has_function(hull, FUNC_REFINERY) or hull_has_function(
        hull, FUNC_ADVANCED_REFINERY
    ):
        return "refinery"
    spec = HULLS.get(hull)
    if spec is not None and (spec.weapon or spec.torp or spec.bays):
        return "warship"
    return "freighter"


def _race_metrics(
    source: TurnSource, race: int, turn: int, start_turn: int
) -> RaceMetrics:
    world = source.world(turn, race)
    if world is None:
        raise ValueError(f"race {race}: no RST at turn {turn}")
    start = source.world(start_turn, race)
    metrics = world.metrics()
    result = RaceMetrics(
        race=race,
        turn=turn,
        planets=metrics["planets"],
        planets_start=(start.metrics()["planets"] if start else metrics["planets"]),
        bases=metrics["bases"],
        ships=metrics["ships"],
        factories=metrics["factories"],
        factories_start=(
            start.metrics()["factories"] if start else metrics["factories"]
        ),
        mines=metrics["mines"],
        mines_start=start.metrics()["mines"] if start else metrics["mines"],
        supplies=metrics["supplies"],
        credits=metrics["credits"],
        mined=metrics["mined"],
        mined_start=start.metrics()["mined"] if start else metrics["mined"],
        htech=max((base.Htech for base in world.bases.values()), default=0),
        score=next(
            (
                race_score.total
                for race_score in scores_from_rst(world.rst)
                if race_score.race == race
            ),
            0,
        ),
    )
    for ship in world.owned_ships:
        kind = _ship_kind(ship.hull)
        if kind == "alchemy":
            result.alchemy += 1
        elif kind == "refinery":
            result.refinery += 1
        elif kind == "warship":
            result.warships += 1
        else:
            result.freighters += 1
    result.detail = {
        mineral: sum(planet.mined(mineral) for planet in world.owned_planets)
        for mineral in MINERALS
    }
    return result


def parse_races(text: str) -> list[int]:
    races: list[int] = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            first, last = part.split("-", 1)
            races.extend(range(int(first), int(last) + 1))
        else:
            races.append(int(part))
    return sorted(set(races))


def collect(
    match: Path,
    *,
    turn: int = 20,
    start_turn: int = 1,
    races: list[int] | None = None,
) -> list[RaceMetrics]:
    with TurnSource(match) as source:
        available = races or list(range(1, 12))
        result = []
        for race in available:
            try:
                result.append(_race_metrics(source, race, turn, start_turn))
            except ValueError:
                continue
        return result


# ---------------------------------------------------------------------------
# markdown
# ---------------------------------------------------------------------------
def _sign(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def render_markdown(rows: list[RaceMetrics], match: Path, turn: int) -> str:
    lines = [
        f"Источник: `{match}`",
        "",
        f"К ходу {turn} получено:",
        "",
    ]
    for row in rows:
        lines.append(
            f"бот {row.race} (раса {row.race}) — "
            f"шахт {row.mines} ({_sign(row.mines - row.mines_start)}), "
            f"фабрик {row.factories} "
            f"({_sign(row.factories - row.factories_start)}), "
            f"supplies {row.supplies}, "
            f"добыто ресурсов {row.mined}, "
            f"credits {row.credits}, "
            f"алхимиков {row.alchemy}, "
            f"грузовиков {row.freighters}, "
            f"военных кораблей {row.warships}, "
            f"планет {row.planets} "
            f"({_sign(row.new_planets)} новых), "
            f"Htech {row.htech}"
        )
    lines += [
        "",
        "| Раса | Планеты | Новые | Шахты | Фабрики | Supplies | "
        "Добыто | Credits | Htech | Алхимик | Грузовики | Военные |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row.race} | {row.planets} | {_sign(row.new_planets)} | "
            f"{row.mines} | {row.factories} | {row.supplies} | "
            f"{row.mined} | {row.credits} | {row.htech} | "
            f"{row.alchemy} | {row.freighters} | {row.warships} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.bot_metrics",
        description="Turn-N metrics of one arena match per race",
    )
    parser.add_argument("match", type=Path, help="match archive or work dir")
    parser.add_argument("--turn", type=int, default=20)
    parser.add_argument("--start-turn", type=int, default=1)
    parser.add_argument("--races", default="1-11")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        rows = collect(
            args.match,
            turn=args.turn,
            start_turn=args.start_turn,
            races=parse_races(args.races),
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([row.as_dict() for row in rows], indent=2))
    else:
        print(render_markdown(rows, args.match, args.turn))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
