"""Tim's score (the standard VGA Planets score) for arena matches.

The formula is the classic four-component score that VPA, PHost and every
client display::

    score = planets * 10 + capital_ships * 10 + freighters * 1 + bases * 120

Sources (all agree):

* VPA ``SCORES.PAS`` -- ``CalcScore`` with ``kP=10, kC=10, kF=1, kB=120``
  (``/home/max/Coding/VPA/vpa.src/VPA/SCORES.PAS:26-33``).
* PHost ``formulas.html#score`` -- planets*10 + capital ships*10 +
  freighters + starbases*120 (``/home/max/DOS_F/!HOSTS/PHOST/phost4/doc/HTML``).
* VPA help ``score.htm`` -- 1 per freighter, 10 per battleship, 10 per
  planet, 120 per starbase.

The four components are stored per race in the RST general section
(``general.scores``, 11 races x 4 words) and in the VPA database turn header
(``bots.tools.vpadb.Turn.scores``).  This module reads both, computes the
score and can cross-check the result against PHost's ``score.log``.

CLI::

    python -m bots.arena.score db clients/PL1_G1/VPA4.DB
    python -m bots.arena.score db VPA4.DB --turn 43 --json
    python -m bots.arena.score rst games/G1/player4.rst
    python -m bots.arena.score check VPA4.DB --score-log games/G1/score.log
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from bots.tools.vpadb import Score, Turn, VpaDB, VpaDbError
from vgap_bot.rst import RstFile, parse_rst

__all__ = [
    "WEIGHT_PLANETS",
    "WEIGHT_COMBAT_SHIPS",
    "WEIGHT_FREIGHTERS",
    "WEIGHT_BASES",
    "RACE_COUNT",
    "RaceScore",
    "ScoreLogRow",
    "tim_score",
    "scores_from_turn",
    "scores_from_vpadb",
    "scores_from_rst",
    "read_race_names",
    "parse_score_log",
    "check_against_score_log",
    "total_score",
    "team_total",
    "main",
]

#: Weights from VPA ``CalcScore`` / PHost ``formulas.html#score``.
WEIGHT_PLANETS = 10
WEIGHT_COMBAT_SHIPS = 10
WEIGHT_FREIGHTERS = 1
WEIGHT_BASES = 120

#: VGA Planets always reports scores for eleven races.
RACE_COUNT = 11

#: ``RACE.NM`` layout used by VPA: 11 names of 30 bytes, then 11 of 20.
_RACE_NAMES_OFFSET = 11 * 30
_RACE_NAME_SIZE = 20


# ---------------------------------------------------------------------------
# the formula
# ---------------------------------------------------------------------------

def _component(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} must not be negative, got {value}")
    return value


def tim_score(
    planets: int = 0,
    combat_ships: int = 0,
    freighters: int = 0,
    bases: int = 0,
) -> int:
    """Return Tim's score for one race.

    ``combat_ships`` counts capital ships (a ship with at least one weapon),
    ``freighters`` any ship without weapons, and ``bases`` starbases.

    Components must be non-negative integers.  A race that has been
    eliminated (all zeros) scores ``0``; a race without starbases simply gets
    no base points.
    """
    planets = _component("planets", planets)
    combat_ships = _component("combat_ships", combat_ships)
    freighters = _component("freighters", freighters)
    bases = _component("bases", bases)
    return (
        planets * WEIGHT_PLANETS
        + combat_ships * WEIGHT_COMBAT_SHIPS
        + freighters * WEIGHT_FREIGHTERS
        + bases * WEIGHT_BASES
    )


# ---------------------------------------------------------------------------
# one race's score
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RaceScore:
    """The four score components of one race plus an optional name."""

    race: int
    planets: int = 0
    combat_ships: int = 0
    freighters: int = 0
    bases: int = 0
    name: str = ""

    @property
    def total(self) -> int:
        """Tim's score for this race."""
        return tim_score(
            self.planets, self.combat_ships, self.freighters, self.bases
        )

    @property
    def components(self) -> tuple[int, int, int, int]:
        return (self.planets, self.combat_ships, self.freighters, self.bases)

    def as_dict(self) -> dict[str, object]:
        return {
            "race": self.race,
            "name": self.name,
            "planets": self.planets,
            "combat_ships": self.combat_ships,
            "freighters": self.freighters,
            "bases": self.bases,
            "score": self.total,
        }

    @classmethod
    def from_components(
        cls, race: int, components: Sequence[int], name: str = ""
    ) -> "RaceScore":
        if len(components) != 4:
            raise ValueError(
                f"race {race}: expected 4 components, got {len(components)}"
            )
        planets, combat_ships, freighters, bases = components
        return cls(race, planets, combat_ships, freighters, bases, name)

    @classmethod
    def from_vpadb(cls, race: int, score: Score, name: str = "") -> "RaceScore":
        return cls(
            race,
            score.planets,
            score.combat_ships,
            score.freighters,
            score.bases,
            name,
        )


def total_score(scores: Iterable[RaceScore]) -> int:
    """Sum of Tim's score over all given races."""
    return sum(race.total for race in scores)


def team_total(scores: Iterable[RaceScore], races: Iterable[int]) -> int:
    """Sum of Tim's score over a subset of races (e.g. one bot's races)."""
    wanted = set(races)
    return sum(race.total for race in scores if race.race in wanted)


# ---------------------------------------------------------------------------
# readers
# ---------------------------------------------------------------------------

def read_race_names(path: str | Path) -> list[str]:
    """Read the eleven race names from ``RACE.NM`` (VPA layout)."""
    raw = Path(path).read_bytes()
    names: list[str] = []
    for index in range(RACE_COUNT):
        start = _RACE_NAMES_OFFSET + index * _RACE_NAME_SIZE
        if start + _RACE_NAME_SIZE > len(raw):
            break
        segment = raw[start:start + _RACE_NAME_SIZE].split(b"\x00", 1)[0]
        names.append(segment.decode("cp866", "replace").rstrip())
    return names


def _name_for(names: Sequence[str] | None, race: int) -> str:
    if names and 1 <= race <= len(names):
        return names[race - 1]
    return ""


def scores_from_turn(
    turn: Turn, names: Sequence[str] | None = None
) -> list[RaceScore]:
    """Extract the eleven race scores from a parsed VPA turn header."""
    return [
        RaceScore.from_vpadb(race, score, _name_for(names, race))
        for race, score in enumerate(turn.scores, start=1)
    ]


def scores_from_vpadb(
    path: str | Path,
    turn: int | None = None,
    names: Sequence[str] | None = None,
) -> tuple[int, list[RaceScore]]:
    """Read a VPA database and return ``(turn_number, race_scores)``.

    Without ``turn`` the last turn in the database is used.
    """
    db = VpaDB(path)
    db.parse()
    if not db.turns:
        raise ValueError(f"{path}: database contains no turns")
    if turn is None:
        chosen = db.turns[-1]
    else:
        matches = [item for item in db.turns if item.number == turn]
        if not matches:
            available = f"{db.turns[0].number}..{db.turns[-1].number}"
            raise ValueError(f"{path}: no turn {turn} (available {available})")
        chosen = matches[0]
    return chosen.number, scores_from_turn(chosen, names)


def scores_from_rst(
    rst: RstFile, names: Sequence[str] | None = None
) -> list[RaceScore]:
    """Extract the eleven race scores from a parsed RST general section."""
    values = list(rst.general.scores)
    if len(values) < RACE_COUNT * 4:
        raise ValueError(
            f"RST has {len(values)} score words, expected {RACE_COUNT * 4}"
        )
    return [
        RaceScore.from_components(
            race, values[(race - 1) * 4:race * 4], _name_for(names, race)
        )
        for race in range(1, RACE_COUNT + 1)
    ]


# ---------------------------------------------------------------------------
# PHost score.log cross-check
# ---------------------------------------------------------------------------

#: ``RACE  SCORE  PLANETS  BASES  CAPITAL SHIPS  FREIGHTERS``
_SCORE_LOG_RE = re.compile(
    r"^\s*(\S.*?)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$"
)


@dataclass(frozen=True)
class ScoreLogRow:
    """One race line of PHost's ``score.log``."""

    name: str
    score: int
    planets: int
    bases: int
    capital_ships: int
    freighters: int

    @property
    def components(self) -> tuple[int, int, int, int]:
        # Same order as RaceScore: planets, combat_ships, freighters, bases.
        return (self.planets, self.capital_ships, self.freighters, self.bases)

    @property
    def computed(self) -> int:
        return tim_score(
            self.planets, self.capital_ships, self.freighters, self.bases
        )


def parse_score_log(path: str | Path) -> list[ScoreLogRow]:
    """Parse the data lines of PHost's ``score.log``."""
    rows: list[ScoreLogRow] = []
    text = Path(path).read_text(encoding="latin-1")
    for line in text.splitlines():
        match = _SCORE_LOG_RE.match(line)
        if not match:
            continue
        name = match.group(1).strip()
        score, planets, bases, capital, freighters = (
            int(value) for value in match.groups()[1:]
        )
        rows.append(
            ScoreLogRow(name, score, planets, bases, capital, freighters)
        )
    return rows


def check_against_score_log(
    races: Sequence[RaceScore], rows: Sequence[ScoreLogRow]
) -> dict[str, object]:
    """Match score components of ``races`` against ``score.log`` rows.

    Matching is done on the component tuple, so it does not depend on the
    (abbreviated) names in ``score.log``.  Also verifies that every logged
    ``SCORE`` equals the formula applied to its own components.
    """
    pool = list(rows)
    matched: list[tuple[RaceScore, ScoreLogRow]] = []
    unmatched: list[RaceScore] = []
    for race in races:
        for position, row in enumerate(pool):
            if row.components == race.components:
                matched.append((race, row))
                pool.pop(position)
                break
        else:
            unmatched.append(race)
    bad_scores = [row for row in rows if row.score != row.computed]
    return {
        "ok": not unmatched and not pool and not bad_scores,
        "matched": matched,
        "unmatched_races": unmatched,
        "unmatched_log_rows": pool,
        "bad_log_scores": bad_scores,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _default_names(path: str | Path) -> list[str] | None:
    candidate = Path(path).parent / "RACE.NM"
    if candidate.is_file():
        return read_race_names(candidate)
    return None


def _print_table(header: str, races: Sequence[RaceScore]) -> None:
    print(header)
    print(
        f"{'#':>2}  {'Race':<18} {'Planets':>7} {'Bases':>5} "
        f"{'Warships':>8} {'Freight.':>8} {'Score':>6}"
    )
    for race in races:
        print(
            f"{race.race:>2}  {race.name[:18]:<18} {race.planets:>7} "
            f"{race.bases:>5} {race.combat_ships:>8} {race.freighters:>8} "
            f"{race.total:>6}"
        )
    print(
        f"{'':>2}  {'TOTAL':<18} "
        f"{sum(r.planets for r in races):>7} "
        f"{sum(r.bases for r in races):>5} "
        f"{sum(r.combat_ships for r in races):>8} "
        f"{sum(r.freighters for r in races):>8} "
        f"{total_score(races):>6}"
    )


def _emit(source: str, kind: str, payload: dict[str, object],
          as_json: bool) -> None:
    if as_json:
        print(json.dumps({"source": source, "kind": kind, **payload},
                         ensure_ascii=False, indent=2))


def _cmd_db(args: argparse.Namespace) -> int:
    names = read_race_names(args.names) if args.names else _default_names(args.file)
    number, races = scores_from_vpadb(args.file, args.turn, names)
    _emit(args.file, "vpadb", {
        "turn": number,
        "races": [race.as_dict() for race in races],
        "total": total_score(races),
    }, args.json)
    if not args.json:
        _print_table(f"{args.file}: turn {number}", races)
    return 0


def _cmd_rst(args: argparse.Namespace) -> int:
    names = read_race_names(args.names) if args.names else _default_names(args.file)
    rst = parse_rst(args.file)
    races = scores_from_rst(rst, names)
    _emit(args.file, "rst", {
        "turn": rst.general.turn,
        "player": rst.general.player,
        "races": [race.as_dict() for race in races],
        "total": total_score(races),
    }, args.json)
    if not args.json:
        _print_table(
            f"{args.file}: player {rst.general.player}, turn {rst.general.turn}",
            races,
        )
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    names = read_race_names(args.names) if args.names else _default_names(args.file)
    number, races = scores_from_vpadb(args.file, args.turn, names)
    rows = parse_score_log(args.score_log)
    result = check_against_score_log(races, rows)
    ok = bool(result["ok"])
    if args.json:
        print(json.dumps({
            "source": args.file,
            "score_log": args.score_log,
            "kind": "check",
            "turn": number,
            "ok": ok,
            "matched": [
                {"race": race.race, "name": race.name,
                 "score": race.total, "log_name": row.name}
                for race, row in result["matched"]
            ],
            "unmatched_races": [
                race.as_dict() for race in result["unmatched_races"]
            ],
            "unmatched_log_rows": [
                {"name": row.name, "score": row.score,
                 "components": list(row.components)}
                for row in result["unmatched_log_rows"]
            ],
            "bad_log_scores": [
                {"name": row.name, "score": row.score,
                 "computed": row.computed}
                for row in result["bad_log_scores"]
            ],
        }, ensure_ascii=False, indent=2))
    else:
        status = "OK" if ok else "MISMATCH"
        print(
            f"{args.file} turn {number} vs {args.score_log}: {status} "
            f"({len(result['matched'])}/{len(races)} races matched)"
        )
        for race, row in result["matched"]:
            print(
                f"  race {race.race:>2} {race.name[:18]:<18} "
                f"{race.total:>6} == {row.name} {row.score}"
            )
        for race in result["unmatched_races"]:
            print(f"  race {race.race:>2} {race.name[:18]:<18} "
                  f"{race.total:>6} has no score.log row")
        for row in result["unmatched_log_rows"]:
            print(f"  score.log row {row.name} {row.score} was not matched")
        for row in result["bad_log_scores"]:
            print(
                f"  score.log row {row.name}: stored {row.score} != "
                f"formula {row.computed}"
            )
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.arena.score",
        description="Tim's score for VGA Planets arena matches",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    db = sub.add_parser("db", help="score one turn of a VPA database")
    db.add_argument("file")
    db.add_argument("--turn", type=int, default=None,
                    help="turn number (default: last turn)")
    db.add_argument("--names", default=None,
                    help="RACE.NM path (default: next to the database)")
    db.add_argument("--json", action="store_true")
    db.set_defaults(func=_cmd_db)

    rst = sub.add_parser("rst", help="score a player RST")
    rst.add_argument("file")
    rst.add_argument("--names", default=None,
                     help="RACE.NM path (default: next to the RST)")
    rst.add_argument("--json", action="store_true")
    rst.set_defaults(func=_cmd_rst)

    check = sub.add_parser(
        "check", help="cross-check a VPA database turn against score.log")
    check.add_argument("file")
    check.add_argument("--score-log", required=True)
    check.add_argument("--turn", type=int, default=None)
    check.add_argument("--names", default=None)
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=_cmd_check)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, VpaDbError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
