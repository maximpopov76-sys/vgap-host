#!/usr/bin/env python3
"""Probe metrics for arena match archives: per race, per seat, per turn.

The arena probes compare several bots (or one bot playing every race) in
the same match.  This tool reads an archived match (``turns.tar.gz`` or a
live ``turns/`` directory), parses every ``playerN.rst`` of every turn and
produces one deterministic JSON document plus a Markdown report:

* ``races`` -- the metrics of the last archived RST of every race, the
  milestone turns (Merlin, 500 ships, first base, first colony) and a
  per-turn trajectory summary (optionally the full per-turn series);
* ``seats`` -- per-seat aggregates: total score, the official match score,
  the mean of every numeric metric over the seat's races and the milestone
  turns by race and averaged;
* ``timings`` -- stage timings from the match history (new arena writes
  ``history[*].stages``), the per-turn wall time, an optional log fallback
  parsed from ``logs/run.log``, external timings merged with
  ``--timings-json`` and the time this tool itself spent parsing.

Seat ownership is read from ``match.json``: the upcoming ``seats`` list
(``name``, ``driver``, ``races``) when present, otherwise the legacy
``races`` mapping (``mp`` / ``opponent``).  A one-seat match (a bot playing
all eleven races, ``opponent`` = ``self``) is supported too.

Usage::

    python -m bots.tools.probe_metrics arena/matches/18_dec_003_50t_idlefix_romulus
    python -m bots.tools.probe_metrics ARCHIVE --json-out /tmp/opencode/probe.json \\
        --md-out /tmp/opencode/probe.md
    python -m bots.tools.probe_metrics ARCHIVE --turns 20 --trajectory \\
        --timings-json /tmp/opencode/post_analysis.json --json

The RST is the client view of one race, so all numbers are per race.  The
last archived RST is usually the input of the final turn: the official
``match.json`` scores are one turn later (``scores.rst_turn``) and are
reported separately as ``official`` values, never mixed into the RST
averages.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tarfile
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from bots.arena.score import scores_from_rst
from vgap_bot.economy import fleet_fuel_state
from vgap_bot.hullfunc import (
    FUNC_ADVANCED_REFINERY,
    FUNC_ALCHEMY,
    FUNC_REFINERY,
    HullFunctions,
    find_hullfunc,
    load_hullfunc,
)
from vgap_bot.military import HULLS, RACE_NAMES, hull_has_function
from vgap_bot.rst import RstError, parse_rst_bytes
from vgap_bot.world import World

__all__ = [
    "MILESTONES",
    "MINERALS",
    "SCHEMA_VERSION",
    "SHIP_LIMIT",
    "TurnSource",
    "aggregate_stages",
    "build_timings",
    "collect",
    "flatten_numeric",
    "history_timings",
    "milestone_summary",
    "milestone_turns",
    "normalize_seat_list",
    "parse_log_timings",
    "race_metrics",
    "race_numbers",
    "read_match_meta",
    "render_markdown",
    "seat_aggregate",
    "seats_from_sources",
    "ship_kind",
    "trajectory_summary",
]

#: Version of the JSON document produced by :func:`collect`.
SCHEMA_VERSION = 1

#: Mineral letters in the order used by the planet records.
MINERALS = ("T", "D", "M", "N")

#: Number of ship slots in a standard game (PHost ``ShipLimit``).
SHIP_LIMIT = 500

#: Milestone keys reported per race and averaged per seat.
MILESTONES = (
    "merlin_turn",
    "ship_500_turn",
    "first_base_turn",
    "first_colony_turn",
)

#: Keys that describe the sample, not the empire, and are not averaged.
_NOT_AVERAGED = frozenset({"turn", "rst_turn"})

_RST_MEMBER_RE = re.compile(
    r"(?:^|/)turns/(?:t|turn)(\d+)/rst/player(\d+)\.rst$"
)
_SEAT_SECONDS_RE = re.compile(
    r"^\s*(?:\[[^\]]*\]\s*)?([A-Za-z][\w .-]*?):\s*rc=-?\d+\s*\(([0-9.]+)s\)\s*$"
)
_TURN_RATE_RE = re.compile(r"\|\s*([0-9.]+)s/turn")
_VPA_REPLAY_RE = re.compile(r"VPA replay finished in ([0-9.]+)s")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _mean(values: Iterable[float]) -> float | None:
    items = list(values)
    return sum(items) / len(items) if items else None


def _rounded(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(float(value), digits)


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _slug(text: Any) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return cleaned or "seat"


def race_numbers(value: Any) -> list[int]:
    """Race numbers from a list, an int or a range string like ``1-6,8``."""
    if value is None:
        return []
    if isinstance(value, bool):
        return []
    if isinstance(value, int):
        parts = [value]
    elif isinstance(value, str):
        parts = []
        for token in re.findall(r"\d+\s*-\s*\d+|\d+", value):
            if "-" in token:
                first, last = (int(part) for part in token.split("-", 1))
                step = 1 if last >= first else -1
                parts.extend(range(first, last + step, step))
            else:
                parts.append(int(token))
    elif isinstance(value, (list, tuple, set, frozenset)):
        parts = []
        for item in value:
            parts.extend(race_numbers(item))
    else:
        return []
    return sorted({item for item in parts if 1 <= item <= 11})


# ---------------------------------------------------------------------------
# reading turns (archive or live work directory)
# ---------------------------------------------------------------------------
class TurnSource:
    """Random access to ``turns/tNNN/rst/playerN.rst``.

    Works on an archived ``turns.tar.gz`` and on the live ``turns``
    directory of a work match.  Missing turns and missing races are simply
    absent from the index; callers decide how to report the gaps.
    """

    def __init__(self, match: str | Path):
        self.match = Path(match)
        self._tar: tarfile.TarFile | None = None
        self._members: dict[int, dict[int, Any]] = {}
        archive = self.match / "turns.tar.gz"
        if archive.is_file():
            self._tar = tarfile.open(archive, "r:gz")
            for member in self._tar.getmembers():
                if not member.isfile():
                    continue
                found = _RST_MEMBER_RE.search(member.name)
                if found is None:
                    continue
                turn, race = (int(part) for part in found.groups())
                self._members.setdefault(turn, {})[race] = member
        elif (self.match / "turns").is_dir():
            for path in sorted((self.match / "turns").glob("**/rst/player*.rst")):
                found = _RST_MEMBER_RE.search(path.as_posix())
                if found is None:
                    continue
                turn, race = (int(part) for part in found.groups())
                self._members.setdefault(turn, {})[race] = path
        else:
            raise FileNotFoundError(
                f"{self.match}: neither turns.tar.gz nor turns/ exists"
            )
        self._turns = sorted(self._members)

    def close(self) -> None:
        if self._tar is not None:
            self._tar.close()

    def __enter__(self) -> "TurnSource":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def available_turns(self) -> list[int]:
        return list(self._turns)

    def races_at(self, turn: int) -> list[int]:
        return sorted(self._members.get(turn, {}))

    def rst_bytes(self, turn: int, race: int) -> bytes | None:
        item = self._members.get(turn, {}).get(race)
        if item is None:
            return None
        if self._tar is not None:
            handle = self._tar.extractfile(item)
            return handle.read() if handle is not None else None
        try:
            return item.read_bytes()
        except OSError:
            return None

    def iter_turns(
        self, limit: int | None = None
    ) -> Iterator[tuple[int, dict[int, bytes]]]:
        for turn in self._turns:
            if limit is not None and turn > limit:
                break
            present = {
                race: raw
                for race in self._members[turn]
                if (raw := self.rst_bytes(turn, race)) is not None
            }
            if present:
                yield turn, present


# ---------------------------------------------------------------------------
# one race at one turn
# ---------------------------------------------------------------------------
def ship_kind(
    hull: int,
    race: int = 0,
    hull_funcs: HullFunctions | None = None,
) -> str:
    """Classify a hull as ``alchemy``, ``refinery``, ``warship`` or
    ``freighter``.

    Support hulls win over combat: a Merlin is an alchemy ship even though
    it carries weapons.  The four kinds partition every owned ship.  Hull
    functions come from *hull_funcs* when given (the archive's
    ``HULLFUNC.TXT``), otherwise from the standard table.
    """

    def has(function: int) -> bool:
        if hull_funcs is not None:
            return hull_funcs.has(hull, function, race)
        return hull_has_function(hull, function, race)

    if has(FUNC_ALCHEMY):
        return "alchemy"
    if has(FUNC_REFINERY) or has(FUNC_ADVANCED_REFINERY):
        return "refinery"
    spec = HULLS.get(hull)
    if spec is not None and (spec.weapon or spec.torp or spec.bays):
        return "warship"
    return "freighter"


def _tech_levels(world: World) -> dict[str, int]:
    """Highest engine/hull/weapon/torpedo tech over the owned bases."""
    tech = {"E": 0, "H": 0, "W": 0, "T": 0}
    for base in world.owned_bases:
        tech["E"] = max(tech["E"], int(base.Etech))
        tech["H"] = max(tech["H"], int(base.Htech))
        tech["W"] = max(tech["W"], int(base.Wtech))
        tech["T"] = max(tech["T"], int(base.Ttech))
    return tech


def race_metrics(
    world: World,
    race: int,
    hull_funcs: HullFunctions | None = None,
) -> dict[str, Any]:
    """Flat metric record of one race from one RST.

    Every value is an int except ``hull_counts`` (a nested mapping) and
    ``rst_turn``.  The record is the unit used by the final table, the
    per-turn trajectory and the seat averages.
    """
    owned = world.owned_planets
    metrics = world.metrics()

    mined = {name: sum(p.mined(name) for p in owned) for name in MINERALS}
    ground = {name: sum(p.ground(name) for p in owned) for name in MINERALS}
    mined_total = sum(mined.values())
    ground_total = sum(ground.values())

    kinds = {"alchemy": 0, "refinery": 0, "warship": 0, "freighter": 0}
    hull_counts: dict[int, int] = {}
    for entry in world.owned_ships:
        kinds[ship_kind(entry.hull, race, hull_funcs)] += 1
        hull_counts[entry.hull] = hull_counts.get(entry.hull, 0) + 1
    dry_ships, _owned_ships = fleet_fuel_state(world)

    tech = _tech_levels(world)
    base_defense = sum(int(base.defense) for base in world.owned_bases)

    try:
        race_score = next(
            (
                item
                for item in scores_from_rst(world.rst)
                if item.race == race
            ),
            None,
        )
    except (ValueError, IndexError):
        race_score = None

    return {
        "rst_turn": int(world.turn),
        "planets": metrics["planets"],
        "colonies": sum(1 for planet in owned if planet.colonists > 0),
        "bases": metrics["bases"],
        "factories": metrics["factories"],
        "mines": metrics["mines"],
        "defense_posts": metrics["defposts"],
        "supplies": metrics["supplies"],
        "credits": metrics["credits"],
        "colonists": metrics["colonists"],
        "natives": metrics["natives"],
        "population": metrics["population"],
        "mined_T": mined["T"],
        "mined_D": mined["D"],
        "mined_M": mined["M"],
        "mined_N": mined["N"],
        "mined_total": mined_total,
        "ground_T": ground["T"],
        "ground_D": ground["D"],
        "ground_M": ground["M"],
        "ground_N": ground["N"],
        "ground_total": ground_total,
        "mineral_wealth": ground_total + mined_total,
        "ships": metrics["ships"],
        "warships": kinds["warship"],
        "freighters": kinds["freighter"],
        "alchemy_ships": kinds["alchemy"],
        "refinery_ships": kinds["refinery"],
        "dry_ships": dry_ships,
        "tech_E": tech["E"],
        "tech_H": tech["H"],
        "tech_W": tech["W"],
        "tech_T": tech["T"],
        "tech_total": sum(tech.values()),
        "base_defense": base_defense,
        "score": race_score.total if race_score is not None else 0,
        "score_planets": race_score.planets if race_score else 0,
        "score_combat_ships": race_score.combat_ships if race_score else 0,
        "score_freighters": race_score.freighters if race_score else 0,
        "score_bases": race_score.bases if race_score else 0,
        "hull_counts": {
            str(hull): count for hull, count in sorted(hull_counts.items())
        },
    }


# ---------------------------------------------------------------------------
# trajectories and milestones
# ---------------------------------------------------------------------------
def trajectory_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """First/last/min/max/delta of every numeric series in *records*."""
    if not records:
        return {"turns": 0, "first_turn": None, "last_turn": None,
                "series": {}}
    keys: list[str] = []
    seen: set[str] = set()
    for record in records:
        for key, value in record.items():
            if key in _NOT_AVERAGED or not _is_number(value):
                continue
            if key not in seen:
                seen.add(key)
                keys.append(key)
    series: dict[str, Any] = {}
    for key in keys:
        values = [
            record[key]
            for record in records
            if _is_number(record.get(key))
        ]
        if not values:
            continue
        series[key] = {
            "first": values[0],
            "last": values[-1],
            "min": min(values),
            "max": max(values),
            "delta": values[-1] - values[0],
            "samples": len(values),
        }
    return {
        "turns": len(records),
        "first_turn": records[0].get("turn"),
        "last_turn": records[-1].get("turn"),
        "series": series,
    }


def milestone_turns(records: Sequence[dict[str, Any]]) -> dict[str, int | None]:
    """First turn of each milestone, ``None`` when it never happened."""

    def first(predicate: Any) -> int | None:
        for record in records:
            if predicate(record):
                turn = record.get("turn")
                return int(turn) if turn is not None else None
        return None

    return {
        "merlin_turn": first(lambda row: row.get("alchemy_ships", 0) >= 1),
        "ship_500_turn": first(lambda row: row.get("ships", 0) >= SHIP_LIMIT),
        "first_base_turn": first(lambda row: row.get("bases", 0) >= 1),
        "first_colony_turn": first(lambda row: row.get("colonies", 0) >= 1),
    }


def milestone_summary(
    entries: Sequence[dict[str, Any]], key: str
) -> dict[str, Any]:
    """Milestone *key* by race plus its mean over the races that reached it."""
    by_race = {
        str(entry["race"]): entry["milestones"].get(key) for entry in entries
    }
    values = [value for value in by_race.values() if value is not None]
    return {
        "by_race": by_race,
        "mean": _rounded(_mean(values)),
        "count": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
    }


def _final_record(
    records: Sequence[dict[str, Any]]
) -> dict[str, Any] | None:
    """Last record plus growth since the first archived turn."""
    if not records:
        return None
    first = records[0]
    final = dict(records[-1])
    for key in ("planets", "bases", "ships", "mined_total", "score"):
        start = first.get(key)
        last = final.get(key)
        if not _is_number(start) or not _is_number(last):
            continue
        final[f"{key}_start"] = start
        final[f"{key}_growth"] = last - start
    return final


# ---------------------------------------------------------------------------
# seats
# ---------------------------------------------------------------------------
def _merge_seats(seats: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge seats with the same name, keeping the first order and driver."""
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for seat in seats:
        name = seat["name"]
        if name not in merged:
            merged[name] = {
                "name": name,
                "driver": seat["driver"],
                "races": [],
            }
            order.append(name)
        merged[name]["races"] = sorted(
            set(merged[name]["races"]) | set(seat["races"])
        )
    return [merged[name] for name in order]


def normalize_seat_list(raw: Any) -> list[dict[str, Any]]:
    """Normalize the ``seats`` field to ``[{name, driver, races}]``.

    Accepts the planned list form (``[{"name", "driver", "races"}]``), a
    mapping ``name -> {driver, races}``, a mapping ``name -> races`` and a
    nested ``{"seats": ...}`` document.  Invalid entries are dropped.
    """
    items: list[dict[str, Any]] = []
    if isinstance(raw, Mapping):
        if "seats" in raw:
            return normalize_seat_list(raw["seats"])
        for name, entry in raw.items():
            if isinstance(entry, Mapping):
                item = dict(entry)
                item.setdefault("name", name)
            elif isinstance(entry, (list, tuple, set, str, int)):
                item = {"name": name, "races": entry}
            else:
                continue
            items.append(item)
    elif isinstance(raw, (list, tuple)):
        for index, entry in enumerate(raw, 1):
            if isinstance(entry, Mapping):
                item = dict(entry)
            elif isinstance(entry, (list, tuple, set, str, int)):
                item = {"races": entry}
            else:
                continue
            item.setdefault("name", f"seat{index}")
            items.append(item)

    seats: list[dict[str, Any]] = []
    for item in items:
        name = str(
            item.get("name") or item.get("seat") or item.get("id") or ""
        ).strip()
        driver = str(
            item.get("driver")
            or item.get("bot")
            or item.get("model")
            or name
        ).strip()
        races = race_numbers(
            item.get("races", item.get("race", item.get("players")))
        )
        if not races:
            continue
        if not name:
            name = driver or "seat"
        if not driver:
            driver = name
        seats.append({"name": name, "driver": driver, "races": races})
    return _merge_seats(seats)


def seats_from_sources(
    match: Mapping[str, Any] | None = None,
    state: Mapping[str, Any] | None = None,
    progress: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[int, str], list[str]]:
    """Seat mapping from ``match.json`` with a legacy fallback.

    Priority: the ``seats`` list, then the ``races`` mapping (``mp`` /
    ``opponent``), then ``state.config.bot_races``, then the race lists of
    ``progress.json``.  A race claimed by two different seats stays with
    the first seat and produces a warning.
    """
    match = match or {}
    state = state or {}
    progress = progress or {}
    warnings: list[str] = []

    seats = normalize_seat_list(match.get("seats")) if "seats" in match else []

    if not seats:
        races = match.get("races")
        opponent = str(match.get("opponent") or "").strip()
        if isinstance(races, Mapping) and races:
            for key, value in races.items():
                numbers = race_numbers(value)
                if not numbers:
                    continue
                if key in ("mp", "self", "bot", "main"):
                    name, driver = "mp", "mp"
                elif key == "opponent":
                    name = opponent or "opponent"
                    if name.lower() in ("self", "none"):
                        name = "opponent"
                    driver = name
                else:
                    name = str(key)
                    driver = name
                seats.append(
                    {"name": name, "driver": driver, "races": numbers}
                )

    if not seats:
        config = state.get("config") or {}
        numbers = race_numbers(config.get("bot_races"))
        if numbers:
            seats = [{"name": "mp", "driver": "mp", "races": numbers}]

    if not seats:
        mp_races = race_numbers(progress.get("mp_races"))
        if mp_races:
            seats = [{"name": "mp", "driver": "mp", "races": mp_races}]

    # progress.json can still name the opponent when only one side was
    # recovered from state.json.
    covered = {race for seat in seats for race in seat["races"]}
    opponent_races = [
        race
        for race in race_numbers(progress.get("opponent_races"))
        if race not in covered
    ]
    if opponent_races:
        name = str(progress.get("opponent_name") or "opponent").strip()
        if name.lower() in ("self", "none"):
            name = "opponent"
        seats.append(
            {"name": name, "driver": name, "races": opponent_races}
        )

    seats = _merge_seats(seats)
    owner: dict[int, str] = {}
    clean: list[dict[str, Any]] = []
    for seat in seats:
        kept: list[int] = []
        for race in seat["races"]:
            if race in owner:
                warnings.append(
                    f"race {race} is listed by both {owner[race]!r} and "
                    f"{seat['name']!r}; keeping {owner[race]!r}"
                )
            else:
                owner[race] = seat["name"]
                kept.append(race)
        if kept:
            clean.append({**seat, "races": kept})
    return clean, owner, warnings


def _averages(records: Sequence[dict[str, Any]]) -> dict[str, float]:
    """Mean of every numeric metric over *records*, rounded to 6 digits."""
    keys: list[str] = []
    seen: set[str] = set()
    for record in records:
        for key, value in record.items():
            if key in _NOT_AVERAGED or not _is_number(value):
                continue
            if key not in seen:
                seen.add(key)
                keys.append(key)
    result: dict[str, float] = {}
    for key in keys:
        values = [
            record[key]
            for record in records
            if _is_number(record.get(key))
        ]
        mean = _mean(values)
        if mean is not None:
            result[key] = float(_rounded(mean))
    return result


def seat_aggregate(
    seat: Mapping[str, Any],
    entries: Sequence[dict[str, Any]],
    official_seats: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate one seat over its race entries.

    ``averages`` are per-race means of the final metrics; ``score_total``
    and ``official_score_total`` are sums.  Milestones average only over
    the races that reached them (``count`` says how many).

    Official scores come from the per-race ``scores.races`` when present,
    otherwise from the per-seat ``scores.seats`` row of the same name.
    """
    finals = [entry["final"] for entry in entries if entry["final"]]
    scores = [final["score"] for final in finals if _is_number(
        final.get("score"))]
    race_official_scores = [
        entry["official"]["score"]
        for entry in entries
        if entry.get("official")
        and _is_number(entry["official"].get("score"))
    ]
    official_source = "races" if race_official_scores else None
    official_scores = list(race_official_scores)
    if not official_scores and official_seats:
        row = official_seats.get(seat["name"])
        if isinstance(row, Mapping) and _is_number(row.get("score")):
            official_scores = [row["score"]]
            official_source = "seats"
    return {
        "name": seat["name"],
        "driver": seat["driver"],
        "races": list(seat["races"]),
        "race_count": len(entries),
        "races_with_metrics": len(finals),
        "score_total": sum(scores),
        "score_mean": _rounded(_mean(scores)),
        "official_score_total": sum(official_scores),
        "official_score_mean": _rounded(_mean(official_scores)),
        "official_score_source": official_source,
        "averages": _averages(finals),
        "milestones": {
            key: milestone_summary(entries, key) for key in MILESTONES
        },
    }


# ---------------------------------------------------------------------------
# timings
# ---------------------------------------------------------------------------
def flatten_numeric(value: Any, prefix: str = "") -> Iterator[tuple[str, float]]:
    """Yield ``(dotted.key, float)`` for every numeric leaf of *value*."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        if prefix:
            yield prefix, float(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            yield from flatten_numeric(item, name)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            name = f"{prefix}[{index}]" if prefix else f"[{index}]"
            yield from flatten_numeric(item, name)


def aggregate_stages(
    pairs: Iterable[tuple[str, float]]
) -> dict[str, dict[str, float | int]]:
    """Group numeric stage samples into total/mean/min/max/count."""
    grouped: dict[str, list[float]] = {}
    for key, value in pairs:
        grouped.setdefault(key, []).append(float(value))
    result: dict[str, dict[str, float | int]] = {}
    for key in sorted(grouped):
        values = grouped[key]
        result[key] = {
            "total": _rounded(sum(values)),
            "mean": _rounded(_mean(values)),
            "min": _rounded(min(values)),
            "max": _rounded(max(values)),
            "count": len(values),
        }
    return result


def history_timings(history: Any) -> tuple[list[dict[str, Any]], dict]:
    """Per-turn rows and stage aggregates from ``history``.

    ``history[*].seconds`` is the wall time of a turn (aggregated as
    ``turn_total``).  A new arena may add ``history[*].stages`` with host,
    seat, collect, align, save and total timings; every numeric leaf is
    aggregated under its dotted name.
    """
    rows: list[dict[str, Any]] = []
    pairs: list[tuple[str, float]] = []
    for entry in history or []:
        if not isinstance(entry, Mapping):
            continue
        row: dict[str, Any] = {"turn": _as_int(entry.get("turn"))}
        seconds = _as_float(entry.get("seconds"))
        if seconds is not None:
            row["seconds"] = seconds
            pairs.append(("turn_total", seconds))
        stages = entry.get("stages")
        if isinstance(stages, (Mapping, list, tuple)):
            row["stages"] = stages
            pairs.extend(flatten_numeric(stages))
        rows.append(row)
    return rows, aggregate_stages(pairs)


def parse_log_timings(text: str) -> dict[str, dict]:
    """Stage timings parsed from the arena ``run.log`` text.

    Recognized lines: ``<seat>: rc=0 (1.23s)`` per seat, the per-turn
    ``| 0.4s/turn`` rate and ``VPA replay finished in 37.4s``.
    """
    pairs: list[tuple[str, float]] = []
    for line in text.splitlines():
        found = _SEAT_SECONDS_RE.match(line)
        if found is not None:
            pairs.append((_slug(found.group(1)), float(found.group(2))))
        found = _TURN_RATE_RE.search(line)
        if found is not None:
            pairs.append(("turn_total_reported", float(found.group(1))))
        found = _VPA_REPLAY_RE.search(line)
        if found is not None:
            pairs.append(("vpa_replay", float(found.group(1))))
    return aggregate_stages(pairs)


def read_run_log(match: Path) -> tuple[str | None, str | None]:
    """Text and source name of ``run.log`` (logs archive first, then dir)."""
    archive = match / "logs.tar.gz"
    if archive.is_file():
        try:
            with tarfile.open(archive, "r:gz") as tar:
                for member in tar:
                    if not member.isfile():
                        continue
                    if not member.name.endswith("run.log"):
                        continue
                    handle = tar.extractfile(member)
                    if handle is None:
                        continue
                    return handle.read().decode("utf-8", "replace"), member.name
        except (OSError, tarfile.TarError):
            return None, None
    path = match / "logs" / "run.log"
    if path.is_file():
        try:
            return path.read_text(encoding="utf-8", errors="replace"), str(
                path
            )
        except OSError:
            return None, None
    return None, None


def _external_pairs(data: Any) -> list[tuple[str, float]]:
    if isinstance(data, Mapping) and "stages" in data:
        return list(flatten_numeric(data["stages"]))
    return list(flatten_numeric(data))


def build_timings(
    meta: Mapping[str, Any],
    *,
    external: Any = None,
    log_text: str | None = None,
    log_source: str | None = None,
    analysis: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Timing section: history stages, log fallback, external, analysis."""
    per_turn, stages = history_timings(meta.get("history"))
    turn_seconds = [
        row["seconds"] for row in per_turn if _is_number(row.get("seconds"))
    ]
    durations = meta.get("durations") or {}
    totals = {
        "elapsed": durations.get("match_seconds"),
        "seconds_per_turn": durations.get("seconds_per_turn"),
        "turn_seconds_total": _rounded(sum(turn_seconds)),
        "turn_seconds_mean": _rounded(_mean(turn_seconds)),
        "turn_seconds_min": _rounded(min(turn_seconds)) if turn_seconds else None,
        "turn_seconds_max": _rounded(max(turn_seconds)) if turn_seconds else None,
        "turns": len(turn_seconds),
    }
    log_fallback = None
    if log_text is not None:
        parsed = parse_log_timings(log_text)
        if parsed:
            log_fallback = {"source": log_source, "stages": parsed}
    external_stages = (
        aggregate_stages(_external_pairs(external))
        if external is not None
        else {}
    )
    stage_totals = meta.get("stage_totals") or {}
    has_stages = any(
        isinstance(row.get("stages"), (Mapping, list, tuple))
        for row in per_turn
    )
    stages_source = "history.stages" if has_stages else None
    if stage_totals and not has_stages:
        turns = len(turn_seconds) or _as_int(meta.get("turns_completed")) or 1
        for key, value in sorted(stage_totals.items()):
            if key in stages:
                continue
            stages[key] = {
                "total": _rounded(value),
                "mean": _rounded(value / turns),
                "min": None,
                "max": None,
                "count": 1,
            }
        stages_source = "stage_totals"
    return {
        "stages_source": stages_source,
        "stages": stages,
        "stage_totals": dict(sorted(stage_totals.items())),
        "per_turn": per_turn,
        "totals": totals,
        "log_fallback": log_fallback,
        "external": external,
        "external_stages": external_stages,
        "analysis": dict(analysis or {}),
    }


# ---------------------------------------------------------------------------
# match metadata
# ---------------------------------------------------------------------------
def _has_stages(history: Any) -> bool:
    return any(
        isinstance(entry, Mapping) and "stages" in entry
        for entry in history or []
    )


def read_match_meta(match: str | Path) -> dict[str, Any]:
    """Metadata of one match directory (tolerant of missing files)."""
    match = Path(match)
    match_json = _load_json(match / "match.json") or {}
    state = _load_json(match / "state.json") or {}
    progress = _load_json(match / "progress.json") or {}
    if not isinstance(match_json, Mapping):
        match_json = {}
    if not isinstance(state, Mapping):
        state = {}
    if not isinstance(progress, Mapping):
        progress = {}

    config = state.get("config") if isinstance(state.get("config"), Mapping) else {}
    scores = match_json.get("scores") if isinstance(
        match_json.get("scores"), Mapping) else {}

    official: dict[int, dict[str, Any]] = {}
    for item in scores.get("races") or []:
        if not isinstance(item, Mapping):
            continue
        race = _as_int(item.get("race"))
        if race is None:
            continue
        official[race] = {
            "name": item.get("name"),
            "planets": _as_int(item.get("planets")),
            "combat_ships": _as_int(item.get("combat_ships")),
            "freighters": _as_int(item.get("freighters")),
            "bases": _as_int(item.get("bases")),
            "score": _as_int(item.get("score")),
            "owner": item.get("owner"),
        }

    official_seats: dict[str, dict[str, Any]] = {}
    for item in scores.get("seats") or []:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        official_seats[name] = {
            "driver": item.get("driver"),
            "races": race_numbers(item.get("races")),
            "score": _as_int(item.get("score")),
            "per_race": _as_float(item.get("per_race")),
            "ships": _as_int(item.get("ships")),
        }

    race_names: dict[int, str] = {
        race: RACE_NAMES.get(race, "") for race in range(1, 12)
    }
    for race, item in official.items():
        if item.get("name"):
            race_names[race] = str(item["name"])

    seats, race_owner, warnings = seats_from_sources(
        match_json, state, progress
    )

    state_history = state.get("history")
    match_history = match_json.get("history")
    if _has_stages(state_history) or not _has_stages(match_history):
        history = state_history if isinstance(state_history, list) else []
    else:
        history = match_history
    if not history and isinstance(match_history, list):
        history = match_history

    duration = _as_float(match_json.get("duration_seconds"))
    if duration is None:
        duration = _as_float(progress.get("elapsed"))
    if duration is None:
        duration = _as_float(state.get("elapsed"))

    turns_completed = _as_int(match_json.get("turns_completed"))
    if turns_completed is None:
        turns_completed = _as_int(state.get("completed"))
    if turns_completed is None:
        turns_completed = _as_int(progress.get("turn"))

    seconds_per_turn = _as_float(match_json.get("seconds_per_turn"))
    if seconds_per_turn is None:
        seconds_per_turn = _as_float(progress.get("seconds_per_turn"))
    if seconds_per_turn is None and duration and turns_completed:
        seconds_per_turn = duration / turns_completed

    turns_requested = _as_int(match_json.get("turns_requested"))
    if turns_requested is None:
        turns_requested = _as_int(config.get("turns"))

    stage_totals: dict[str, float] = {}
    for source in (match_json.get("stage_totals"), state.get("stage_totals")):
        if not isinstance(source, Mapping):
            continue
        for key, value in source.items():
            number = _as_float(value)
            if number is not None:
                stage_totals[str(key)] = number

    match_seed = _as_int(match_json.get("seed"))
    return {
        "match_id": (
            match_json.get("match_id")
            or state.get("match_id")
            or match.name
        ),
        "seed": match_seed if match_seed is not None
        else _as_int(config.get("seed")),
        "opponent": (
            match_json.get("opponent")
            or config.get("opponent")
            or progress.get("opponent_name")
        ),
        "series": match_json.get("series"),
        "finished": match_json.get("finished"),
        "turns_requested": turns_requested,
        "turns_completed": turns_completed,
        "official_rst_turn": _as_int(scores.get("rst_turn")),
        "durations": {
            "match_seconds": _rounded(duration, 3),
            "seconds_per_turn": _rounded(seconds_per_turn, 3),
            "started": match_json.get("started") or state.get("started"),
            "finished_at": match_json.get("finished_at")
            or state.get("updated"),
        },
        "seats": seats,
        "race_owner": race_owner,
        "race_names": race_names,
        "official": official,
        "official_seats": official_seats,
        "stage_totals": stage_totals,
        "history": history,
        "warnings": warnings,
    }


def _archive_hull_funcs(match: Path) -> HullFunctions | None:
    """Hull functions of the archive's shiplist when it ships HULLFUNC.TXT."""
    for directory in (match / "vpa", match / "game", match):
        if not directory.is_dir() or find_hullfunc(directory) is None:
            continue
        try:
            return load_hullfunc(directory)
        except (OSError, ValueError):
            continue
    return None


# ---------------------------------------------------------------------------
# collect
# ---------------------------------------------------------------------------
def collect(
    match: str | Path,
    *,
    turns_limit: int | None = None,
    trajectory: bool = False,
    timings_json: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze one match archive and return the probe metrics document."""
    match = Path(match)
    meta = read_match_meta(match)
    hull_funcs = _archive_hull_funcs(match)

    records: dict[int, list[dict[str, Any]]] = {}
    parse_errors: list[str] = []
    turn_mismatches: list[str] = []
    rst_files = 0
    parse_seconds = 0.0
    model_seconds = 0.0
    analyzed_turns: list[int] = []

    with TurnSource(match) as source:
        started = time.perf_counter()
        for turn, rst_map in source.iter_turns(turns_limit):
            analyzed_turns.append(turn)
            for race, raw in sorted(rst_map.items()):
                first = time.perf_counter()
                try:
                    rst = parse_rst_bytes(raw)
                except (RstError, ValueError) as exc:
                    parse_errors.append(
                        f"turn {turn} race {race}: {exc}"
                    )
                    continue
                second = time.perf_counter()
                world = World.from_rst(rst)
                record = race_metrics(world, race, hull_funcs)
                third = time.perf_counter()
                parse_seconds += second - first
                model_seconds += third - second
                rst_files += 1
                if record["rst_turn"] != turn:
                    turn_mismatches.append(
                        f"turn {turn} race {race}: RST says "
                        f"{record['rst_turn']}"
                    )
                record = {"turn": turn, **record}
                records.setdefault(race, []).append(record)
        wall_seconds = time.perf_counter() - started

    if not analyzed_turns:
        raise ValueError(f"{match}: no RST turns to analyze")

    first_turn, last_turn = analyzed_turns[0], analyzed_turns[-1]
    expected_turns = list(range(first_turn, last_turn + 1))
    races = sorted(
        set(records) | {race for race in meta["race_owner"]}
    )

    entries: dict[int, dict[str, Any]] = {}
    for race in races:
        rows = records.get(race, [])
        seen_turns = {row["turn"] for row in rows}
        entries[race] = {
            "race": race,
            "name": meta["race_names"].get(race, ""),
            "seat": meta["race_owner"].get(race, "unassigned"),
            "first_turn": rows[0]["turn"] if rows else None,
            "last_turn": rows[-1]["turn"] if rows else None,
            "turns_available": len(rows),
            "missing_turns": [
                turn for turn in expected_turns if turn not in seen_turns
            ],
            "final": _final_record(rows),
            "official": meta["official"].get(race),
            "milestones": milestone_turns(rows),
            "trajectory_summary": trajectory_summary(rows),
        }
        if trajectory:
            entries[race]["trajectory"] = rows

    seats = list(meta["seats"])
    covered = {race for seat in seats for race in seat["races"]}
    uncovered = [race for race in races if race not in covered]
    if uncovered:
        seats.append(
            {"name": "unassigned", "driver": "unassigned", "races": uncovered}
        )
        for race in uncovered:
            meta["race_owner"][race] = "unassigned"
    for race, entry in entries.items():
        entry["seat"] = meta["race_owner"].get(race, "unassigned")

    seat_docs = [
        seat_aggregate(
            seat,
            [entries[race] for race in seat["races"] if race in entries],
            meta["official_seats"],
        )
        for seat in seats
    ]

    external = None
    if timings_json is not None:
        external = _load_json(Path(timings_json))
        if external is None:
            raise ValueError(f"{timings_json}: not a readable JSON file")

    log_text, log_source = read_run_log(match)

    warnings = list(meta["warnings"])
    missing = sorted(set(expected_turns) - set(analyzed_turns))
    if missing:
        warnings.append(
            "turns missing from the archive: "
            + ", ".join(str(turn) for turn in missing[:20])
            + (" ..." if len(missing) > 20 else "")
        )
    for race, entry in entries.items():
        if entry["missing_turns"]:
            warnings.append(
                f"race {race}: no RST at {len(entry['missing_turns'])} "
                f"turn(s) (first {entry['missing_turns'][0]})"
            )
    if turn_mismatches:
        warnings.append(
            f"{len(turn_mismatches)} RST(s) report a different turn than "
            f"their archive directory (e.g. {turn_mismatches[0]})"
        )
    official_turn = meta["official_rst_turn"]
    if official_turn is not None and official_turn > last_turn:
        warnings.append(
            f"match.json scores are from RST turn {official_turn} but the "
            f"analyzed RSTs end at turn {last_turn}: official scores are one "
            f"turn later than the RST metrics"
        )
    warnings.extend(parse_errors)
    warnings = list(dict.fromkeys(warnings))

    analysis = {
        "wall_seconds": _rounded(wall_seconds),
        "rst_parse_seconds": _rounded(parse_seconds),
        "world_and_metrics_seconds": _rounded(model_seconds),
        "archive_io_seconds": _rounded(
            max(0.0, wall_seconds - parse_seconds - model_seconds)
        ),
        "turns": len(analyzed_turns),
        "rst_files": rst_files,
        "races": len(races),
    }

    document = {
        "schema": SCHEMA_VERSION,
        "meta": {
            "match_id": meta["match_id"],
            "seed": meta["seed"],
            "opponent": meta["opponent"],
            "series": meta["series"],
            "finished": meta["finished"],
            "turns_requested": meta["turns_requested"],
            "turns_completed": meta["turns_completed"],
            "turns_analyzed": len(analyzed_turns),
            "first_turn": first_turn,
            "last_turn": last_turn,
            "official_rst_turn": official_turn,
            "durations": meta["durations"],
            "seats": [
                {
                    "name": seat["name"],
                    "driver": seat["driver"],
                    "races": list(seat["races"]),
                }
                for seat in seats
            ],
            "race_owner": {
                str(race): owner
                for race, owner in sorted(meta["race_owner"].items())
            },
        },
        "seats": seat_docs,
        "races": {
            str(race): entries[race] for race in sorted(entries)
        },
        "timings": build_timings(
            meta,
            external=external,
            log_text=log_text,
            log_source=log_source,
            analysis=analysis,
        ),
        "warnings": warnings,
    }
    return document


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 0) -> str:
    if value is None:
        return "\u2013"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}f}" if digits else f"{value:.1f}"
    return str(value)


def _avg(seat: Mapping[str, Any], key: str) -> Any:
    return (seat.get("averages") or {}).get(key)


def _milestone_avg(seat: Mapping[str, Any], key: str) -> Any:
    return ((seat.get("milestones") or {}).get(key) or {}).get("mean")


def _milestone_count(seat: Mapping[str, Any], key: str) -> int:
    return ((seat.get("milestones") or {}).get(key) or {}).get("count", 0)


def _table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return lines


def _stage_table(stages: Mapping[str, Mapping[str, Any]]) -> list[str]:
    if not stages:
        return ["_No stage timings recorded._"]
    return _table(
        ("Stage", "Total s", "Mean s", "Min s", "Max s", "Samples"),
        (
            (
                f"`{name}`",
                _fmt(stage.get("total"), 3),
                _fmt(stage.get("mean"), 3),
                _fmt(stage.get("min"), 3),
                _fmt(stage.get("max"), 3),
                _fmt(stage.get("count")),
            )
            for name, stage in stages.items()
        ),
    )


def render_markdown(document: Mapping[str, Any]) -> str:
    """Human report of a :func:`collect` document."""
    meta = document.get("meta") or {}
    seats = document.get("seats") or []
    races = document.get("races") or {}
    timing = document.get("timings") or {}
    durations = meta.get("durations") or {}

    lines = [f"# Probe metrics: {meta.get('match_id')}", ""]
    lines += [
        f"- Seed: {_fmt(meta.get('seed'))}",
        f"- Opponent: {_fmt(meta.get('opponent'))}",
        f"- Turns analyzed: {_fmt(meta.get('turns_analyzed'))} "
        f"({_fmt(meta.get('first_turn'))}..{_fmt(meta.get('last_turn'))}; "
        f"requested {_fmt(meta.get('turns_requested'))}, "
        f"completed {_fmt(meta.get('turns_completed'))})",
        f"- Duration: {_fmt(durations.get('match_seconds'), 1)} s "
        f"({_fmt(durations.get('seconds_per_turn'), 3)} s/turn)",
    ]
    if meta.get("official_rst_turn") is not None:
        lines.append(
            f"- Official scores: RST turn {meta['official_rst_turn']} "
            "(match.json; one turn after the archived RSTs)"
        )
    lines.append("")

    lines += ["## Seats", ""]
    lines += _table(
        ("Seat", "Driver", "Races", "Count", "RST score \u03a3",
         "RST score avg", "Official \u03a3", "Official avg"),
        (
            (
                seat.get("name"),
                seat.get("driver"),
                ",".join(str(race) for race in seat.get("races") or []),
                _fmt(seat.get("race_count")),
                _fmt(seat.get("score_total")),
                _fmt(seat.get("score_mean"), 1),
                _fmt(seat.get("official_score_total")),
                _fmt(seat.get("official_score_mean"), 1),
            )
            for seat in seats
        ),
    )
    lines += ["", "### Seat averages (per race)", ""]
    lines += _table(
        ("Seat", "Planets", "Bases", "Ships", "War", "Freight", "Alch",
         "Refin", "Dry", "Factories", "Mines", "Defense", "Supplies",
         "Credits", "Mined", "Pop", "Tech H"),
        (
            (
                seat.get("name"),
                _fmt(_avg(seat, "planets"), 1),
                _fmt(_avg(seat, "bases"), 1),
                _fmt(_avg(seat, "ships"), 1),
                _fmt(_avg(seat, "warships"), 1),
                _fmt(_avg(seat, "freighters"), 1),
                _fmt(_avg(seat, "alchemy_ships"), 1),
                _fmt(_avg(seat, "refinery_ships"), 1),
                _fmt(_avg(seat, "dry_ships"), 1),
                _fmt(_avg(seat, "factories"), 1),
                _fmt(_avg(seat, "mines"), 1),
                _fmt(_avg(seat, "defense_posts"), 1),
                _fmt(_avg(seat, "supplies"), 1),
                _fmt(_avg(seat, "credits"), 1),
                _fmt(_avg(seat, "mined_total"), 1),
                _fmt(_avg(seat, "population"), 1),
                _fmt(_avg(seat, "tech_H"), 2),
            )
            for seat in seats
        ),
    )
    lines += ["", "### Seat milestones", ""]
    lines += _table(
        ("Seat", "Merlin turn", "500-ship turn", "First base", "First colony"),
        (
            (
                seat.get("name"),
                f"{_fmt(_milestone_avg(seat, 'merlin_turn'), 1)} "
                f"({_milestone_count(seat, 'merlin_turn')})",
                f"{_fmt(_milestone_avg(seat, 'ship_500_turn'), 1)} "
                f"({_milestone_count(seat, 'ship_500_turn')})",
                f"{_fmt(_milestone_avg(seat, 'first_base_turn'), 1)} "
                f"({_milestone_count(seat, 'first_base_turn')})",
                f"{_fmt(_milestone_avg(seat, 'first_colony_turn'), 1)} "
                f"({_milestone_count(seat, 'first_colony_turn')})",
            )
            for seat in seats
        ),
    )
    lines.append("")

    lines += ["## Races", "", "### Economy at the last archived RST", ""]
    rows = []
    for race, entry in races.items():
        final = entry.get("final") or {}
        official = entry.get("official") or {}
        rows.append(
            (
                race,
                entry.get("seat"),
                entry.get("name"),
                _fmt(final.get("score")),
                _fmt(official.get("score")),
                _fmt(final.get("planets")),
                _fmt(final.get("colonies")),
                _fmt(final.get("bases")),
                _fmt(final.get("factories")),
                _fmt(final.get("mines")),
                _fmt(final.get("defense_posts")),
                _fmt(final.get("supplies")),
                _fmt(final.get("credits")),
                _fmt(final.get("mined_T")),
                _fmt(final.get("mined_D")),
                _fmt(final.get("mined_M")),
                _fmt(final.get("mined_N")),
                _fmt(final.get("mined_total")),
                _fmt(final.get("population")),
            )
        )
    lines += _table(
        ("Race", "Seat", "Name", "RST score", "Official", "Planets",
         "Colonies", "Bases", "Factories", "Mines", "Defense", "Supplies",
         "Credits", "Mined T", "Mined D", "Mined M", "Mined N", "Mined \u03a3",
         "Population"),
        rows,
    )
    lines += ["", "### Fleet, tech and milestones", ""]
    rows = []
    for race, entry in races.items():
        final = entry.get("final") or {}
        milestones = entry.get("milestones") or {}
        rows.append(
            (
                race,
                entry.get("seat"),
                _fmt(final.get("ships")),
                _fmt(final.get("warships")),
                _fmt(final.get("freighters")),
                _fmt(final.get("alchemy_ships")),
                _fmt(final.get("refinery_ships")),
                _fmt(final.get("dry_ships")),
                "/".join(
                    _fmt(final.get(key))
                    for key in ("tech_E", "tech_H", "tech_W", "tech_T")
                ),
                _fmt(milestones.get("merlin_turn")),
                _fmt(milestones.get("ship_500_turn")),
                _fmt(milestones.get("first_base_turn")),
                _fmt(milestones.get("first_colony_turn")),
            )
        )
    lines += _table(
        ("Race", "Seat", "Ships", "War", "Freight", "Alch", "Refin",
         "Dry", "Tech E/H/W/T", "Merlin", "500 ships", "First base",
         "First colony"),
        rows,
    )
    lines.append("")

    lines += ["## Timings", ""]
    totals = timing.get("totals") or {}
    stage_source = timing.get("stages_source")
    lines += [
        f"- Elapsed: {_fmt(totals.get('elapsed'), 1)} s "
        f"({_fmt(totals.get('seconds_per_turn'), 3)} s/turn)",
        f"- Sum of turn seconds: "
        f"{_fmt(totals.get('turn_seconds_total'), 1)} s over "
        f"{_fmt(totals.get('turns'))} turns "
        f"(mean {_fmt(totals.get('turn_seconds_mean'), 3)} s, "
        f"min {_fmt(totals.get('turn_seconds_min'), 3)}, "
        f"max {_fmt(totals.get('turn_seconds_max'), 3)})",
        "- Stage source: "
        + (f"`{stage_source}`" if stage_source
           else "history seconds only (no stages)"),
    ]
    analysis = timing.get("analysis") or {}
    if analysis:
        lines.append(
            "- This tool: "
            f"{_fmt(analysis.get('wall_seconds'), 2)} s total = "
            f"{_fmt(analysis.get('rst_parse_seconds'), 2)} s RST parse + "
            f"{_fmt(analysis.get('world_and_metrics_seconds'), 2)} s "
            "world/metrics + "
            f"{_fmt(analysis.get('archive_io_seconds'), 2)} s archive/IO "
            f"({_fmt(analysis.get('rst_files'))} RSTs, "
            f"{_fmt(analysis.get('turns'))} turns)"
        )
    lines += ["", "### History stages", ""]
    lines += _stage_table(timing.get("stages") or {})

    log_fallback = timing.get("log_fallback")
    if log_fallback:
        lines += ["", "### run.log fallback", ""]
        lines.append(f"Source: `{log_fallback.get('source')}`")
        lines.append("")
        lines += _stage_table(log_fallback.get("stages") or {})

    if timing.get("external") is not None:
        lines += ["", "### External timings", ""]
        lines.append("```json")
        lines.append(
            json.dumps(
                timing["external"], indent=2, ensure_ascii=False,
                sort_keys=True,
            )
        )
        lines.append("```")
        external_stages = timing.get("external_stages") or {}
        if external_stages:
            lines += ["", "### External stages", ""]
            lines += _stage_table(external_stages)

    warnings = document.get("warnings") or []
    if warnings:
        lines += ["", "## Warnings", ""]
        lines += [f"- {warning}" for warning in warnings]
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _json_text(document: Mapping[str, Any]) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.probe_metrics",
        description=(
            "Per-race, per-seat and per-turn probe metrics of an arena "
            "match archive"
        ),
    )
    parser.add_argument("archive", type=Path, help="match archive directory")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    parser.add_argument(
        "--turns",
        type=int,
        default=None,
        help="analyze only turns up to this number",
    )
    parser.add_argument(
        "--trajectory",
        action="store_true",
        help="store the full per-turn series of every race",
    )
    parser.add_argument(
        "--timings-json",
        type=Path,
        default=None,
        help="external timings JSON merged into the timings section",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print JSON instead of Markdown",
    )
    args = parser.parse_args(argv)

    try:
        document = collect(
            args.archive,
            turns_limit=args.turns,
            trajectory=args.trajectory,
            timings_json=args.timings_json,
        )
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    json_text = _json_text(document)
    markdown_text = render_markdown(document)
    if args.json_out is not None:
        _write(args.json_out, json_text)
    if args.md_out is not None:
        _write(args.md_out, markdown_text)
    if args.json:
        print(json_text, end="")
    elif args.json_out is None and args.md_out is None:
        print(markdown_text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
