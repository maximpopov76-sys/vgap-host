"""Normalize a VPA client database into per-turn ``(State, Action)`` JSONL.

The raw ``VPA*.DB`` reader lives in :mod:`bots.tools.vpadb`.  This module adds
the semantic layer needed for rule distillation (see
``bots/research/RULE-DISTILLATION.md``): one JSON object per turn with the
player's state and the actions inferred from the difference to the previous
turn.

Input
-----
* a ``VPA*.DB`` file (race inferred from the file name ``VPA<n>.DB`` or given
  explicitly with ``--race``);
* optionally a text report (``otchet``/``.OTC``/...) for the same game.  It is
  copied verbatim into ``report_raw`` on every turn record.

Output record::

    {"meta": {"source_db": str, "race": int, "turn": int,
              "timestamp": str | null},
     "state": {"credits": int | null,
               "tech": {"engines", "hulls", "weapons", "torpedoes"} | null,
               "planets": [...], "ships": [...], "bases": [...],
               "contacts": {"planets", "ships", "bases"},
               "score": {"planets", "combat_ships", "freighters", "bases"}
                        | null},
     "actions": [{"type": str, "target": {"kind": str, "id": int},
                  "delta": ..., "turn": int, "span": int?}],
     "report_raw": str}          # only when a report was supplied

``state`` lists only entities owned by the player.  ``contacts`` counts
visible foreign entities by owner (useful for aggressive/defensive rules).
``credits`` is the sum of ``funds`` over owned planets (the VPA database has
no single treasury field); ``tech`` is the maximum tech level seen at an owned
starbase.  Unknown values are kept as ``-1`` (VPA's "unknown" marker).

Action catalogue
----------------
Planet actions (``target.kind == "planet"``):

``build_mines``, ``build_factories``, ``build_defense``
    Positive change of a structure count; ``delta`` is the integer change.
``lose_mines``, ``lose_factories``, ``lose_defense``
    Negative change (combat, capture, stale/corrected data).  These are the
    "impossible" deltas tracked by the statistics.
``set_tax``, ``set_native_tax``
    ``Ctax``/``Ntax`` changed; ``delta`` is ``{"from", "to"}``.
``set_planet_build``
    The planet build order changed; ``delta`` is ``{"from", "to"}``.
``colonize``
    Owner became the player's race; ``delta`` is ``{"from", "to"}`` (a side
    may be ``null`` when the record was absent from the adjacent snapshot).
``colonize_unconfirmed``
    Owner changed to the player's race from ``-1`` (unknown).
``planet_lost``
    Owner stopped being the player's race.
``foreign_owner_change``
    Owner changed between two known races (observed, not our action).

Ship actions (``target.kind == "ship"``):

``build_ship``
    A ship id owned by the player appeared.  Heuristic: VPA keeps all own
    ships, but a ship could also have been bought/traded for.
``ship_lost``
    A player-owned ship id disappeared or changed owner.
``ship_acquired`` / ``ship_acquired_unconfirmed``
    An existing id changed owner to the player (capture/trade; unconfirmed
    when the previous owner was unknown).
``move_ship``
    Position, waypoint, warp or mission changed.  ``delta`` contains
    ``dx/dy/from/to`` for the position, and optional ``waypoint``, ``warp``
    and ``mission`` entries (each ``{"from", "to"}``).
``fuel_change``
    Fuel changed; ``delta`` is the integer change (negative = consumed).
``load_cargo`` / ``unload_cargo`` / ``transfer_cargo``
    Cargo (``T/D/M/Sup/colonists``) changed.  ``delta`` maps each changed
    field to its integer change; the type classifies the sign pattern.
``set_transfer_order``
    Unload/jettison or transfer orders changed (``CN..CPl``/``TN..TSh``);
    ``delta`` maps each field to ``{"from", "to"}``.

Base actions (``target.kind == "base"``):

``build_base``
    A starbase id owned by the player appeared.
``base_lost``
    A player-owned starbase id disappeared or changed owner.
``base_captured`` / ``base_captured_unconfirmed``
    An existing base changed owner to the player (capture; unconfirmed when
    the previous owner was unknown).
``build_base_defense`` / ``lose_base_defense``
    Base defence changed (integer delta).
``build_fighters`` / ``lose_fighters``
    Base fighter count changed (integer delta).
``base_tech_up`` / ``base_tech_down``
    A base tech level changed; ``delta`` is
    ``{"field": "El"|"Hl"|"Wl"|"Tl", "from", "to"}``.  ``base_tech_down`` is
    tracked as a suspicious/impossible delta.
``set_build_queue``
    Base production queue changed; ``delta`` maps fields to ``{"from","to"}``.
``set_base_order``
    Base order/fighters-build flags changed.

Deltas are only computed when both sides are known (``>= 0``) and the record
was refreshed (same ``when`` stamp means a stale snapshot and is skipped).
Turns missing from the file are not invented: actions still diff consecutive
records, and ``span`` (number of turns between observations) is added when it
is not 1, so a rule miner can discount aggregated actions.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

try:  # package import (tests, ``python -m``)
    from . import vpadb
except ImportError:  # direct script execution
    import vpadb  # type: ignore[no-redef]

__all__ = [
    "Snapshot",
    "load_race_from_name",
    "snapshot_turn",
    "state_from_snapshot",
    "diff_snapshots",
    "normalize_turns",
    "normalize_db",
    "summarize",
    "main",
]

# ---------------------------------------------------------------------------
# field selections
# ---------------------------------------------------------------------------

#: Planet fields copied into ``state.planets``.
PLANET_STATE_FIELDS: tuple[str, ...] = (
    "owner", "mines", "factories", "defense", "colonists", "supplies", "funds",
    "Ctax", "Ntax", "natives", "Nrace", "climate", "build", "when",
    "N", "T", "D", "M",
)

#: Ship cargo fields (actual cargo, not transfer orders).
CARGO_FIELDS: tuple[str, ...] = ("T", "D", "M", "Sup", "colonists")

#: Ship unload/jettison + transfer order fields.
TRANSFER_FIELDS: tuple[str, ...] = (
    "CN", "CT", "CD", "CM", "CC", "CS", "CPl",
    "TN", "TT", "TD", "TM", "TC", "TS", "TSh",
)

#: Base production-queue fields.
BASE_QUEUE_FIELDS: tuple[str, ...] = (
    "cHl", "cEl", "cWl", "cWn", "cTl", "cTn", "cBn",
)

BASE_TECH_FIELDS: tuple[tuple[str, str], ...] = (
    ("El", "engines"), ("Hl", "hulls"),
    ("Wl", "weapons"), ("Tl", "torpedoes"),
)

STRUCTURE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("mines", "build_mines", "lose_mines"),
    ("factories", "build_factories", "lose_factories"),
    ("defense", "build_defense", "lose_defense"),
)

_OWNER_UNKNOWN = -1


# ---------------------------------------------------------------------------
# snapshots
# ---------------------------------------------------------------------------

@dataclass
class Snapshot:
    """One turn reduced to raw entity maps plus block-presence flags.

    ``planets``/``ships``/``bases`` map id -> decoded VPA fields and contain
    *all* known entities (not only the player's).  ``has_*`` is false when the
    corresponding block was absent from the turn, which prevents a missing
    block from being mistaken for "everything was lost".
    """

    turn: int
    stamp: str
    race: int
    planets: dict[int, dict[str, Any]]
    ships: dict[int, dict[str, Any]]
    bases: dict[int, dict[str, Any]]
    score: dict[str, int] | None = None
    has_planets: bool = True
    has_ships: bool = True
    has_bases: bool = True


def _records_by_id(turn: vpadb.Turn, tag: str) -> tuple[dict[int, dict[str, Any]], bool]:
    out: dict[int, dict[str, Any]] = {}
    present = False
    for block in turn.blocks:
        if block.tag != tag:
            continue
        present = True
        for rec in block.records:
            # Duplicate ids are already warned about by VpaDB; last one wins.
            out[rec.id] = rec.fields
    return out, present


def _score_for(turn: vpadb.Turn, race: int) -> dict[str, int] | None:
    if not 1 <= race <= len(turn.scores):
        return None
    s = turn.scores[race - 1]
    return {
        "planets": s.planets,
        "combat_ships": s.combat_ships,
        "freighters": s.freighters,
        "bases": s.bases,
    }


def snapshot_turn(turn: vpadb.Turn, race: int) -> Snapshot:
    """Reduce one parsed :class:`vpadb.Turn` to a :class:`Snapshot`."""
    planets, has_planets = _records_by_id(turn, "PLAN")
    ships, has_ships = _records_by_id(turn, "SHIP")
    bases, has_bases = _records_by_id(turn, "BASE")
    return Snapshot(
        turn=turn.number,
        stamp=turn.stamp,
        race=race,
        planets=planets,
        ships=ships,
        bases=bases,
        score=_score_for(turn, race),
        has_planets=has_planets,
        has_ships=has_ships,
        has_bases=has_bases,
    )


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------

def _planet_state(pid: int, fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": pid}
    for name in PLANET_STATE_FIELDS:
        out[name] = fields.get(name, _OWNER_UNKNOWN)
    return out


def _ship_state(sid: int, fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": sid,
        "hull": fields.get("hull", -1),
        "name": fields.get("name", ""),
        "x": fields.get("x", -1),
        "y": fields.get("y", -1),
        "wx": fields.get("wx", -1),
        "wy": fields.get("wy", -1),
        "warp": fields.get("warp", -1),
        "mission": fields.get("mission", -1),
        "fuel": fields.get("fuel", -1),
        "damage": fields.get("damage", -1),
        "crew": fields.get("crew", -1),
        "mass": fields.get("mass", -1),
        "when": fields.get("when", -1),
        "cargo": {name: fields.get(name, -1) for name in CARGO_FIELDS},
    }


def _base_state(bid: int, fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": bid,
        "owner": fields.get("owner", -1),
        "defense": fields.get("defense", -1),
        "fighters": fields.get("fighters", -1),
        "damage": fields.get("damage", -1),
        "order": fields.get("order", -1),
        "fShip": fields.get("fShip", -1),
        "fOp": fields.get("fOp", -1),
        "tech": {name: fields.get(name, -1) for name, _ in BASE_TECH_FIELDS},
        "queue": {name: fields.get(name, -1) for name in BASE_QUEUE_FIELDS},
    }


def _contacts(snap: Snapshot) -> dict[str, dict[str, int]]:
    counters: dict[str, Counter[int]] = {
        "planets": Counter(), "ships": Counter(), "bases": Counter(),
    }
    for kind, records in (("planets", snap.planets),
                          ("ships", snap.ships),
                          ("bases", snap.bases)):
        for fields in records.values():
            owner = fields.get("owner", _OWNER_UNKNOWN)
            if owner >= 0 and owner != snap.race:
                counters[kind][owner] += 1
    return {
        kind: {str(owner): n for owner, n in sorted(counter.items())}
        for kind, counter in counters.items()
    }


def state_from_snapshot(snap: Snapshot) -> dict[str, Any]:
    """Build the ``state`` object of a JSONL record from a snapshot."""
    race = snap.race
    planets = [_planet_state(pid, fields)
               for pid, fields in sorted(snap.planets.items())
               if fields.get("owner") == race]
    ships = [_ship_state(sid, fields)
             for sid, fields in sorted(snap.ships.items())
             if fields.get("owner") == race]
    bases = [_base_state(bid, fields)
             for bid, fields in sorted(snap.bases.items())
             if fields.get("owner") == race]

    funds = [p["funds"] for p in planets if p["funds"] >= 0]
    tech: dict[str, int] | None = None
    if bases:
        tech = {}
        for field, label in BASE_TECH_FIELDS:
            values = [b["tech"][field] for b in bases if b["tech"][field] >= 0]
            tech[label] = max(values) if values else -1

    return {
        "credits": sum(funds) if funds else None,
        "tech": tech,
        "planets": planets,
        "ships": ships,
        "bases": bases,
        "contacts": _contacts(snap),
        "score": snap.score,
    }


# ---------------------------------------------------------------------------
# action inference
# ---------------------------------------------------------------------------

def _action(typ: str, kind: str, ident: int, delta: Any,
            turn: int, span: int) -> dict[str, Any]:
    action: dict[str, Any] = {
        "type": typ,
        "target": {"kind": kind, "id": ident},
        "delta": delta,
        "turn": turn,
    }
    if span != 1:
        action["span"] = span
    return action


def _known_pair(a: Any, b: Any) -> bool:
    return isinstance(a, int) and isinstance(b, int) and a >= 0 and b >= 0


def _is_stale(prev: dict[str, Any], cur: dict[str, Any]) -> bool:
    """True when VPA repeated an older snapshot (same non-negative ``when``)."""
    when = prev.get("when", -1)
    return when >= 0 and when == cur.get("when", -1)


def _owner_delta(prev: dict[str, Any], cur: dict[str, Any]) -> tuple[int, int]:
    return (prev.get("owner", _OWNER_UNKNOWN), cur.get("owner", _OWNER_UNKNOWN))


def _owner_action(kind: str, ident: int, before: int | None, after: int | None,
                  race: int, turn: int, span: int) -> dict[str, Any] | None:
    """Classify an owner change for a planet/ship/base."""
    entity = kind
    if after == race and before != race:
        if entity == "planet":
            typ = "colonize" if before != _OWNER_UNKNOWN else "colonize_unconfirmed"
        elif entity == "ship":
            typ = ("ship_acquired" if before != _OWNER_UNKNOWN
                   else "ship_acquired_unconfirmed")
        else:
            typ = ("base_captured" if before != _OWNER_UNKNOWN
                   else "base_captured_unconfirmed")
        return _action(typ, kind, ident, {"from": before, "to": after}, turn, span)
    if before == race and after != race:
        typ = ("planet_lost" if entity == "planet"
               else "ship_lost" if entity == "ship" else "base_lost")
        return _action(typ, kind, ident, {"from": before, "to": after}, turn, span)
    if (before is not None and after is not None
            and before >= 0 and after >= 0 and before != after):
        return _action("foreign_owner_change", kind, ident,
                       {"from": before, "to": after}, turn, span)
    return None


def _diff_planets(prev: Snapshot, cur: Snapshot, span: int,
                  actions: list[dict[str, Any]]) -> None:
    if not (prev.has_planets and cur.has_planets):
        return
    race = cur.race
    for pid in sorted(set(prev.planets) | set(cur.planets)):
        p0 = prev.planets.get(pid)
        p1 = cur.planets.get(pid)
        if p0 is None or p1 is None:
            fields = p1 if p1 is not None else p0
            assert fields is not None
            if fields.get("owner") != race:
                continue
            if p1 is not None:
                action = _action("colonize", "planet", pid,
                                 {"from": None, "to": race}, cur.turn, span)
            else:
                action = _action("planet_lost", "planet", pid,
                                 {"from": race, "to": None}, cur.turn, span)
            actions.append(action)
            continue

        o0, o1 = _owner_delta(p0, p1)
        if o0 != o1:
            change = _owner_action("planet", pid, o0, o1, race,
                                   cur.turn, span)
            if change is not None:
                actions.append(change)

        if o0 != race or o1 != race or _is_stale(p0, p1):
            continue

        for field, build_type, lose_type in STRUCTURE_FIELDS:
            a, b = p0.get(field, -1), p1.get(field, -1)
            if _known_pair(a, b) and a != b:
                typ = build_type if b > a else lose_type
                actions.append(_action(typ, "planet", pid, b - a,
                                       cur.turn, span))
        for field, typ in (("Ctax", "set_tax"), ("Ntax", "set_native_tax")):
            a, b = p0.get(field, -1), p1.get(field, -1)
            if _known_pair(a, b) and a != b:
                actions.append(_action(typ, "planet", pid,
                                       {"from": a, "to": b}, cur.turn, span))
        a, b = p0.get("build", -1), p1.get("build", -1)
        if _known_pair(a, b) and a != b:
            actions.append(_action("set_planet_build", "planet", pid,
                                   {"from": a, "to": b}, cur.turn, span))


def _diff_ships(prev: Snapshot, cur: Snapshot, span: int,
                actions: list[dict[str, Any]]) -> None:
    if not (prev.has_ships and cur.has_ships):
        return
    race = cur.race
    for sid in sorted(set(prev.ships) | set(cur.ships)):
        s0 = prev.ships.get(sid)
        s1 = cur.ships.get(sid)

        if s0 is None or s1 is None:
            fields = s1 if s1 is not None else s0
            assert fields is not None
            if fields.get("owner") != race:
                continue
            if s1 is not None:
                actions.append(_action(
                    "build_ship", "ship", sid,
                    {"hull": s1.get("hull", -1), "name": s1.get("name", ""),
                     "x": s1.get("x", -1), "y": s1.get("y", -1)},
                    cur.turn, span))
            else:
                actions.append(_action("ship_lost", "ship", sid,
                                       {"from": race, "to": None},
                                       cur.turn, span))
            continue

        o0, o1 = _owner_delta(s0, s1)
        if o0 != o1:
            change = _owner_action("ship", sid, o0, o1, race, cur.turn, span)
            if change is not None:
                actions.append(change)
            if o0 == race or o1 == race:
                continue
        if o0 != race or o1 != race or _is_stale(s0, s1):
            continue

        move: dict[str, Any] = {}
        x0, y0 = s0.get("x", -1), s0.get("y", -1)
        x1, y1 = s1.get("x", -1), s1.get("y", -1)
        if _known_pair(x0, x1) and _known_pair(y0, y1) and (x0, y0) != (x1, y1):
            move.update({"dx": x1 - x0, "dy": y1 - y0,
                         "from": [x0, y0], "to": [x1, y1]})
        wp0 = (s0.get("wx", -1), s0.get("wy", -1))
        wp1 = (s1.get("wx", -1), s1.get("wy", -1))
        if wp0 != wp1:
            move["waypoint"] = {"from": list(wp0), "to": list(wp1)}
        for field in ("warp", "mission"):
            a, b = s0.get(field, -1), s1.get(field, -1)
            if _known_pair(a, b) and a != b:
                move[field] = {"from": a, "to": b}
        if move:
            actions.append(_action("move_ship", "ship", sid, move,
                                   cur.turn, span))

        a, b = s0.get("fuel", -1), s1.get("fuel", -1)
        if _known_pair(a, b) and a != b:
            actions.append(_action("fuel_change", "ship", sid, b - a,
                                   cur.turn, span))

        cargo = {
            name: s1.get(name, -1) - s0.get(name, -1)
            for name in CARGO_FIELDS
            if _known_pair(s0.get(name, -1), s1.get(name, -1))
            and s0.get(name) != s1.get(name)
        }
        if cargo:
            positive = any(v > 0 for v in cargo.values())
            negative = any(v < 0 for v in cargo.values())
            if positive and negative:
                typ = "transfer_cargo"
            elif positive:
                typ = "load_cargo"
            else:
                typ = "unload_cargo"
            actions.append(_action(typ, "ship", sid, cargo, cur.turn, span))

        orders = {
            name: {"from": s0.get(name), "to": s1.get(name)}
            for name in TRANSFER_FIELDS
            if _known_pair(s0.get(name, -1), s1.get(name, -1))
            and s0.get(name) != s1.get(name)
        }
        if orders:
            actions.append(_action("set_transfer_order", "ship", sid, orders,
                                   cur.turn, span))


def _diff_bases(prev: Snapshot, cur: Snapshot, span: int,
                actions: list[dict[str, Any]]) -> None:
    if not (prev.has_bases and cur.has_bases):
        return
    race = cur.race
    for bid in sorted(set(prev.bases) | set(cur.bases)):
        b0 = prev.bases.get(bid)
        b1 = cur.bases.get(bid)

        if b0 is None or b1 is None:
            fields = b1 if b1 is not None else b0
            assert fields is not None
            if fields.get("owner") != race:
                continue
            if b1 is not None:
                actions.append(_action(
                    "build_base", "base", bid,
                    {"defense": b1.get("defense", -1),
                     "fighters": b1.get("fighters", -1),
                     "tech": {name: b1.get(name, -1)
                              for name, _ in BASE_TECH_FIELDS}},
                    cur.turn, span))
            else:
                actions.append(_action("base_lost", "base", bid,
                                       {"from": race, "to": None},
                                       cur.turn, span))
            continue

        o0, o1 = _owner_delta(b0, b1)
        if o0 != o1:
            change = _owner_action("base", bid, o0, o1, race, cur.turn, span)
            if change is not None:
                actions.append(change)
            if o0 == race or o1 == race:
                continue
        if o0 != race or o1 != race or _is_stale(b0, b1):
            continue

        for field, build_type, lose_type in (
                ("defense", "build_base_defense", "lose_base_defense"),
                ("fighters", "build_fighters", "lose_fighters")):
            a, b = b0.get(field, -1), b1.get(field, -1)
            if _known_pair(a, b) and a != b:
                actions.append(_action(
                    build_type if b > a else lose_type,
                    "base", bid, b - a, cur.turn, span))

        for field, _label in BASE_TECH_FIELDS:
            a, b = b0.get(field, -1), b1.get(field, -1)
            if _known_pair(a, b) and a != b:
                actions.append(_action(
                    "base_tech_up" if b > a else "base_tech_down",
                    "base", bid, {"field": field, "from": a, "to": b},
                    cur.turn, span))

        queue = {
            name: {"from": b0.get(name), "to": b1.get(name)}
            for name in BASE_QUEUE_FIELDS
            if _known_pair(b0.get(name, -1), b1.get(name, -1))
            and b0.get(name) != b1.get(name)
        }
        if queue:
            actions.append(_action("set_build_queue", "base", bid, queue,
                                   cur.turn, span))

        order = {
            name: {"from": b0.get(name), "to": b1.get(name)}
            for name in ("order", "fShip", "fOp")
            if _known_pair(b0.get(name, -1), b1.get(name, -1))
            and b0.get(name) != b1.get(name)
        }
        if order:
            actions.append(_action("set_base_order", "base", bid, order,
                                   cur.turn, span))


def diff_snapshots(prev: Snapshot, cur: Snapshot) -> list[dict[str, Any]]:
    """Infer the actions between two consecutive turn snapshots."""
    span = cur.turn - prev.turn
    actions: list[dict[str, Any]] = []
    _diff_planets(prev, cur, span, actions)
    _diff_ships(prev, cur, span, actions)
    _diff_bases(prev, cur, span, actions)
    return actions


# ---------------------------------------------------------------------------
# driver
# ---------------------------------------------------------------------------

def load_race_from_name(path: str | Path) -> int | None:
    """Extract ``n`` from ``VPA<n>.DB`` (case-insensitive), else ``None``."""
    match = re.search(r"VPA(\d+)\.DB$", Path(path).name, re.IGNORECASE)
    return int(match.group(1)) if match else None


def normalize_turns(turns: Iterable[vpadb.Turn], race: int, *,
                    source_db: str | None = None,
                    report: str | None = None) -> Iterator[dict[str, Any]]:
    """Yield one JSONL-ready record per turn, diffing consecutive turns."""
    prev: Snapshot | None = None
    for turn in turns:
        cur = snapshot_turn(turn, race)
        actions = diff_snapshots(prev, cur) if prev is not None else []
        record: dict[str, Any] = {
            "meta": {
                "source_db": source_db,
                "race": race,
                "turn": turn.number,
                "timestamp": turn.stamp or None,
            },
            "state": state_from_snapshot(cur),
            "actions": actions,
        }
        if report is not None:
            record["report_raw"] = report
        yield record
        prev = cur


def normalize_db(source: str | Path | bytes, race: int | None = None, *,
                 report: str | None = None, encoding: str = "cp866",
                 recover: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse a database and return ``(records, statistics)``."""
    db = vpadb.VpaDB(source, encoding=encoding, recover=recover)
    db.parse()
    if race is None:
        race = load_race_from_name(db.path) if db.path is not None else None
    if race is None or not 1 <= race <= 11:
        raise ValueError(
            "cannot determine player race from the file name; pass race=1..11")
    records = list(normalize_turns(
        db.turns, race,
        source_db=str(db.path) if db.path is not None else None,
        report=report,
    ))
    return records, summarize(records, db)


def _delta_negatives(typ: str, delta: Any) -> list[str]:
    """Return names of negative components of an action delta."""
    out: list[str] = []
    if isinstance(delta, int):
        if delta < 0:
            out.append("value")
    elif isinstance(delta, dict):
        before, after = delta.get("from"), delta.get("to")
        if isinstance(before, int) and isinstance(after, int) \
                and after < before:
            out.append("value")
        for name, value in delta.items():
            if isinstance(value, int) and value < 0:
                out.append(name)
            elif isinstance(value, dict):
                before, after = value.get("from"), value.get("to")
                if isinstance(before, int) and isinstance(after, int) \
                        and after < before:
                    out.append(name)
    return out


def summarize(records: list[dict[str, Any]],
              db: vpadb.VpaDB | None = None) -> dict[str, Any]:
    """Aggregate action counts, negative deltas and state-entity ranges."""
    counts: Counter[str] = Counter()
    negative: Counter[str] = Counter()
    negative_fields: Counter[str] = Counter()
    spans: Counter[int] = Counter()
    planets: list[int] = []
    ships: list[int] = []
    bases: list[int] = []
    for record in records:
        state = record["state"]
        planets.append(len(state["planets"]))
        ships.append(len(state["ships"]))
        bases.append(len(state["bases"]))
        for action in record["actions"]:
            typ = action["type"]
            counts[typ] += 1
            if "span" in action:
                spans[int(action["span"])] += 1
            for name in _delta_negatives(typ, action["delta"]):
                negative[typ] += 1
                negative_fields[f"{typ}.{name}"] += 1

    def rng(values: list[int]) -> dict[str, int | None]:
        if not values:
            return {"min": None, "max": None, "last": None}
        return {"min": min(values), "max": max(values), "last": values[-1]}

    result: dict[str, Any] = {
        "turns": len(records),
        "actions": sum(counts.values()),
        "turns_with_actions": sum(1 for r in records if r["actions"]),
        "action_counts": dict(sorted(counts.items())),
        "negative_deltas": dict(sorted(negative.items())),
        "negative_fields": dict(sorted(negative_fields.items())),
        "spans": {str(k): v for k, v in sorted(spans.items())},
        "state_counts": {
            "planets": rng(planets),
            "ships": rng(ships),
            "bases": rng(bases),
        },
    }
    if db is not None:
        result["db"] = db.summary()
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vpa_normalize",
        description="Normalize VPA*.DB into per-turn (State, Action) JSONL")
    p.add_argument("db", help="VPA*.DB file")
    p.add_argument("-o", "--out", default="-",
                   help="output JSONL file ('-' for stdout)")
    p.add_argument("--race", type=int, default=None,
                   help="player race 1..11 (default: from VPA<n>.DB)")
    p.add_argument("--report", default=None,
                   help="optional text report (otchet) copied into report_raw")
    p.add_argument("--report-encoding", default="cp866",
                   help="encoding of --report (default cp866; use utf-8 for .OTC)")
    p.add_argument("--encoding", default="cp866",
                   help="encoding of VPA strings (default cp866)")
    p.add_argument("--recover", action="store_true",
                   help="recover past corrupt block headers inside a turn")
    p.add_argument("--stats", action="store_true",
                   help="print JSON statistics to stderr")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = None
    if args.report:
        report = Path(args.report).read_text(
            encoding=args.report_encoding, errors="replace")
    records, stats = normalize_db(
        args.db, args.race, report=report, encoding=args.encoding,
        recover=args.recover)
    out = (open(args.out, "w", encoding="utf-8")
           if args.out not in (None, "-") else sys.stdout)
    try:
        for record in records:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    finally:
        if out is not sys.stdout:
            out.close()
    if args.stats:
        json.dump(stats, sys.stderr, ensure_ascii=False, indent=2)
        sys.stderr.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
