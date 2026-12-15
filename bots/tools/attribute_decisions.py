"""Attribute decision-log records to their later in-game outcomes.

A decision says *what the bot wanted*; only a later turn says whether it
worked.  This tool joins the JSONL decision logs (see
:mod:`vgap_bot.decisions`) with a state history read from ``VPA*.DB`` client
databases (or an RST archive) and classifies every decision as
``success``/``failure``/``neutral`` with explicit criteria and evidence.

State index
    Every turn of every database is merged into one :class:`StateIndex`.
    Ships, planets and bases are keyed by id; when several databases know an
    entity, the view of its owner wins over a contact view, and the
    all-seeing player 1 database wins over an ordinary contact view.

Attribution units
    The three to eight records a ship gets in one turn (speed, waypoint,
    mission, intercept, ...) are one intent: they are grouped and classified
    once.  Planet and base orders are independent and stay one unit per
    record.  Rule statistics credit each distinct ``rule_ref`` of a unit
    once, so a rule is not counted three times for one movement.

Outcome criteria (documented again in the generated report)
    ship with a waypoint
        *success* when the ship arrives (distance <= 3) or gets closer;
        *failure* when it is lost (destroyed/captured) or does not move with
        warp > 0; *neutral* when warp is 0 or the horizon has no future turn.
    ship with mission 9 (Hissssss)
        the planet under the ship is the target: keeping it (and its
        colonists) is success, losing it is failure.
    planet
        a structure order succeeds when the target value is reached, fails
        when nothing grows, and is neutral when it improves but misses the
        target; losing the planet is always failure.
    base
        a defence/component order succeeds when the stored value grows (or
        reaches the target), a build order when the build queue changes or a
        new ship appears, a mission when the order is observed.

The module is standard-library only.

CLI example::

    python -m bots.tools.attribute_decisions bot-logs/G1 \\
        --db clients/PL1_G1/VPA1.DB clients/PL1_G1/VPA7.DB \\
        --json bots/rules/outcomes/rule-stats.json \\
        --md bots/research/decision-attribution/REPORT.md
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from vgap_bot.decisions import make_decision_id

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

#: A ship counts as arrived when it is this close to the waypoint.
ARRIVAL_RADIUS = 3.0

#: Planet structure commands and the VPA/RST field they change.
STRUCTURE_FIELDS = {
    "factories": "factories",
    "mines": "mines",
    "defense": "defense",
}

#: Tax commands and the applied-tax field of the next turn.
TAX_FIELDS = {"colonist_tax": "Ctax", "native_tax": "Ntax"}

#: Cargo commands and the planet/stock field that should grow.
CARGO_FIELDS = {
    "cargo_colonists": "colonists",
    "cargo_supplies": "supplies",
    "cargo_credits": "funds",
    "cargo_neutronium": "N",
    "cargo_tritanium": "T",
    "cargo_duranium": "D",
    "cargo_molybdenum": "M",
}

#: Base component orders and the (tech level, stored parts) fields.
BASE_COMPONENTS = {
    "base_engine_store": ("El", "cEl"),
    "base_engines": ("El", "cEl"),
    "base_hull_store": ("Hl", "cHl"),
    "base_hulls": ("Hl", "cHl"),
    "base_beam_store": ("Wl", "cWl"),
    "base_weapons": ("Wl", "cWl"),
    "base_torp_store": ("Tl", "cTl"),
    "base_torpedoes": ("Tl", "cTl"),
}

ENTITY_KINDS = {
    "SHIP": "ship",
    "PLAN": "planet",
    "BASE": "base",
}

#: RST ship/planet fields are a subset of the VPA ones; this maps them.
RST_PLANET_FIELDS = (
    "factories", "mines", "colonists", "supplies", "Ctax", "Ntax",
    "N", "T", "D", "M",
)

LABELS = ("success", "failure", "neutral")


# ---------------------------------------------------------------------------
# state index
# ---------------------------------------------------------------------------

@dataclass
class TurnState:
    """One turn of the merged galaxy state."""

    turn: int
    ships: dict[int, dict] = field(default_factory=dict)
    planets: dict[int, dict] = field(default_factory=dict)
    bases: dict[int, dict] = field(default_factory=dict)
    planet_xy: dict[int, tuple[int, int]] = field(default_factory=dict)

    def entities(self, kind: str) -> dict[int, dict]:
        if kind == "ship":
            return self.ships
        if kind == "planet":
            return self.planets
        if kind == "base":
            return self.bases
        return {}


class StateIndex:
    """Merged per-turn state built from one or more databases."""

    def __init__(self) -> None:
        self.turns: dict[int, TurnState] = {}
        self._priority: dict[tuple[int, str, int], int] = {}

    def ensure(self, turn: int) -> TurnState:
        if turn not in self.turns:
            self.turns[turn] = TurnState(turn)
        return self.turns[turn]

    def put(self, turn: int, kind: str, entity_id: int, fields: dict,
            priority: int) -> None:
        state = self.ensure(turn)
        key = (turn, kind, int(entity_id))
        if key in self._priority and priority < self._priority[key]:
            return
        state.entities(kind)[int(entity_id)] = dict(fields)
        self._priority[key] = priority

    def turn(self, number: int) -> TurnState | None:
        return self.turns.get(number)

    def future(self, turn: int, horizon: int) -> list[TurnState]:
        return [
            self.turns[number]
            for number in range(turn + 1, turn + horizon + 1)
            if number in self.turns
        ]

    @property
    def numbers(self) -> list[int]:
        return sorted(self.turns)


def _iter_files(paths, suffix: str | None = None):
    for item in paths:
        path = Path(item)
        if path.is_dir():
            for child in sorted(path.rglob("*")):
                if child.is_file() and (
                    suffix is None or child.suffix.upper() == suffix.upper()
                ):
                    yield child
        elif path.is_file():
            yield path


def _player_number(path: Path) -> int | None:
    match = re.match(r"VPA(\d+)\.DB$", path.name, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _priority(player: int | None, owner) -> int:
    if player is None:
        return 1
    if isinstance(owner, int) and owner == player:
        return 3
    if player == 1:
        return 2
    return 1


def load_vpa_databases(paths):
    """Parse ``VPA*.DB`` files/directories into a :class:`StateIndex`.

    Returns ``(index, files, errors)``.  A broken database is reported in
    *errors* instead of aborting the whole run.
    """
    from bots.tools.vpadb import VpaDB, VpaDbError

    index = StateIndex()
    files: list[str] = []
    errors: list[dict] = []
    candidates: list[Path] = []
    for item in paths:
        path = Path(item)
        if path.is_dir():
            candidates.extend(
                child
                for child in sorted(path.rglob("*"))
                if child.is_file()
                and re.match(r"VPA\d+\.DB$", child.name, re.IGNORECASE)
            )
        else:
            candidates.append(path)
    for path in candidates:
        try:
            db = VpaDB(path, full_arrays=True)
            db.parse()
        except (VpaDbError, OSError) as exc:
            errors.append({"file": str(path), "error": str(exc)})
            continue
        player = _player_number(path)
        for turn in db.turns:
            for block in turn.blocks:
                if block.tag == "XYPL":
                    coords = block.data.get("coords") or []
                    state = index.ensure(turn.number)
                    for offset, pair in enumerate(coords):
                        state.planet_xy.setdefault(
                            offset + 1, (int(pair[0]), int(pair[1]))
                        )
                    continue
                kind = ENTITY_KINDS.get(block.tag)
                if kind is None:
                    continue
                for record in block.records:
                    owner = record.fields.get("owner")
                    index.put(
                        turn.number,
                        kind,
                        record.id,
                        record.fields,
                        _priority(player, owner),
                    )
        files.append(str(path))
    return index, files, errors


def load_rst_archive(paths):
    """Build a :class:`StateIndex` from ``*.rst`` files (read-only).

    The turn number comes from ``general.turn``; several players' files for
    the same turn are merged with the same owner-first priority as the VPA
    databases.  RST files carry no planet coordinates, so
    :attr:`TurnState.planet_xy` stays empty for this source.
    """
    from vgap_bot import parse_rst

    index = StateIndex()
    files: list[str] = []
    errors: list[dict] = []
    for path in _iter_files(paths, ".rst"):
        try:
            rst = parse_rst(path)
        except (OSError, ValueError) as exc:
            errors.append({"file": str(path), "error": str(exc)})
            continue
        turn = int(rst.general.turn or 0)
        player = int(rst.general.player or 0) or None
        for ship in rst.ships:
            index.put(
                turn,
                "ship",
                ship.ID,
                {
                    "owner": ship.pNum,
                    "x": ship.xShip,
                    "y": ship.yShip,
                    "warp": ship.warp,
                    "mission": ship.mission,
                    "hull": ship.hull,
                    "damage": ship.damage,
                },
                _priority(player, ship.pNum),
            )
        for planet in rst.planets:
            fields = {"owner": planet.pNum, "defense": planet.defposts}
            for name in RST_PLANET_FIELDS:
                fields[name] = getattr(planet, name, 0)
            index.put(
                turn, "planet", planet.Id, fields,
                _priority(player, planet.pNum),
            )
        for base in rst.bases:
            index.put(
                turn,
                "base",
                base.baseID,
                {
                    "owner": base.pNum,
                    "defense": base.defense,
                    "El": base.Etech,
                    "Hl": base.Htech,
                    "Wl": base.Wtech,
                    "Tl": base.Ttech,
                    "fighters": base.fighters,
                    "order": base.mission,
                    "cHl": base.buildhull,
                },
                _priority(player, base.pNum),
            )
        files.append(str(path))
    return index, files, errors


# ---------------------------------------------------------------------------
# decision loading
# ---------------------------------------------------------------------------

def discover_jsonl(paths):
    """Every ``*.jsonl`` file under *paths*, sorted."""
    return [str(path) for path in _iter_files(paths, ".jsonl")]


def load_decisions(paths):
    """Read JSONL decisions and fill in ``decision_id`` where it is missing.

    Old logs (written before the field existed) get the same id the writer
    would have produced: a per ``(turn, race, actor)`` counter in file order.
    Returns ``(records, files, errors)``.
    """
    files = discover_jsonl(paths)
    records: list[dict] = []
    errors: list[dict] = []
    sequences: Counter = Counter()
    for name in files:
        try:
            lines = Path(name).read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            errors.append({"file": name, "line": 0, "error": str(exc)})
            continue
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(
                    {"file": name, "line": number, "error": str(exc)}
                )
                continue
            if not isinstance(record, dict):
                errors.append(
                    {
                        "file": name,
                        "line": number,
                        "error": "record is not a JSON object",
                    }
                )
                continue
            actor = record.get("actor") or {}
            key = (
                record.get("turn"),
                record.get("race"),
                actor.get("kind"),
                actor.get("id"),
            )
            if not record.get("decision_id"):
                sequences[key] += 1
                record["decision_id"] = make_decision_id(
                    record.get("turn", 0),
                    record.get("race", 0),
                    actor,
                    sequences[key],
                )
            record["_source"] = name
            records.append(record)
    return records, files, errors


# ---------------------------------------------------------------------------
# small record helpers
# ---------------------------------------------------------------------------

def _actor(record):
    value = record.get("actor")
    return value if isinstance(value, dict) else {}


def _command(record):
    value = record.get("command")
    return value if isinstance(value, dict) else {}


def _inputs(record):
    value = record.get("inputs")
    return value if isinstance(value, dict) else {}


def _as_int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _position(fields):
    if not fields:
        return None
    x, y = fields.get("x"), fields.get("y")
    if isinstance(x, int) and isinstance(y, int):
        return (x, y)
    return None


def _distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _owner(fields):
    return (fields or {}).get("owner")


# ---------------------------------------------------------------------------
# outcome record
# ---------------------------------------------------------------------------

@dataclass
class Outcome:
    """Classification of one attribution unit."""

    label: str = "neutral"          # success | failure | neutral
    status: str = "unknown"         # short machine-readable kind
    attributed: bool = False       # was the actor found in the state index?
    reason: str = ""
    evidence: dict = field(default_factory=dict)

    def to_dict(self):
        return {
            "label": self.label,
            "status": self.status,
            "attributed": self.attributed,
            "reason": self.reason,
            "evidence": self.evidence,
        }


@dataclass
class UnitOutcome:
    """One attributed decision or ship intent."""

    decision_id: str
    intent_id: str
    turn: int
    race: int
    phase: str
    actor_kind: str
    actor_id: int
    commands: list[str]
    rule_refs: list[str]
    outcome: Outcome

    @property
    def label(self):
        return self.outcome.label

    @property
    def attributed(self):
        return self.outcome.attributed

    def to_dict(self):
        data = {
            "decision_id": self.decision_id,
            "intent_id": self.intent_id,
            "turn": self.turn,
            "race": self.race,
            "phase": self.phase,
            "actor": {"kind": self.actor_kind, "id": self.actor_id},
            "commands": list(self.commands),
            "rule_ref": list(self.rule_refs),
        }
        data.update(self.outcome.to_dict())
        return data


def _unattributed(status, reason):
    return Outcome("neutral", status, False, reason)


def _neutral(status, reason, evidence=None):
    return Outcome("neutral", status, True, reason, evidence or {})


def _success(status, reason, evidence=None):
    return Outcome("success", status, True, reason, evidence or {})


def _failure(status, reason, evidence=None):
    return Outcome("failure", status, True, reason, evidence or {})


# ---------------------------------------------------------------------------
# ship attribution
# ---------------------------------------------------------------------------

def _merge_ship(records):
    """One intent out of the records a ship got in a turn."""
    waypoint = warp = mission = intercept = None
    for record in records:
        inputs = _inputs(record)
        if inputs.get("waypoint") is not None:
            waypoint = tuple(inputs["waypoint"])
        if inputs.get("warp") is not None:
            warp = inputs["warp"]
        if inputs.get("mission") is not None:
            mission = inputs["mission"]
        command = _command(record)
        name = command.get("name")
        if name == "speed" and _as_int(command.get("value")) is not None:
            warp = command["value"]
        elif name == "mission" and _as_int(command.get("value")) is not None:
            mission = command["value"]
        elif name == "intercept":
            intercept = _as_int(command.get("value"))
    return {
        "waypoint": waypoint,
        "warp": _as_int(warp),
        "mission": _as_int(mission),
        "intercept": intercept,
    }


def _resolve_ship_target(intent, baseline, state):
    """Where the ship was sent: ``((x, y), kind, id)`` or ``(None, None, None)``."""
    if intent.get("waypoint") is not None:
        return tuple(intent["waypoint"]), "waypoint", None
    intercept = intent.get("intercept")
    if intercept:
        other = state.ships.get(intercept)
        position = _position(other)
        if position:
            return position, f"ship{intercept}", intercept
    if intent.get("mission") == 9:
        position = _position(baseline)
        if position:
            nearest = None
            best = None
            for planet_id, coords in state.planet_xy.items():
                distance = _distance(position, coords)
                if best is None or distance < best:
                    best, nearest = distance, planet_id
            if nearest is not None and best is not None and best <= ARRIVAL_RADIUS:
                return (
                    state.planet_xy[nearest],
                    "planet",
                    nearest,
                )
    return None, None, None


def _planet_target_outcome(planet_id, baseline_planet, futures, race,
                           ship_lost):
    """Outcome of a mission aimed at one planet (Hisss / colonisation)."""
    samples = []
    lost_turn = None
    for state in futures:
        planet = state.planets.get(planet_id)
        if planet is None:
            lost_turn = state.turn
            break
        samples.append((state.turn, planet))
        if _owner(planet) not in (None, race):
            lost_turn = state.turn
            break
    evidence = {
        "planet": planet_id,
        "planet_owner_before": _owner(baseline_planet),
        "planet_owner_after": _owner(samples[-1][1]) if samples else None,
        "lost_turn": lost_turn,
        "ship_lost_turn": ship_lost,
    }
    if lost_turn is not None:
        return _failure(
            "planet-lost",
            f"planet #{planet_id} changed owner at turn {lost_turn}",
            evidence,
        )
    if ship_lost is not None:
        return _failure(
            "ship-lost",
            f"ship was lost at turn {ship_lost}",
            evidence,
        )
    if not samples:
        return _neutral("no-planet-samples", "planet disappeared", evidence)
    final = samples[-1][1]
    if _owner(baseline_planet) == race:
        before = baseline_planet.get("colonists") or 0
        after = final.get("colonists") or 0
        evidence.update({"colonists_before": before, "colonists_after": after})
        if after >= before * 0.9:
            return _success(
                "colony-kept",
                f"planet kept; colonists {before} -> {after}",
                evidence,
            )
        return _failure(
            "colony-shrunk",
            f"planet kept but colonists fell {before} -> {after}",
            evidence,
        )
    if _owner(final) == race:
        return _success("planet-captured", f"planet #{planet_id} is ours now",
                        evidence)
    return _neutral(
        "planet-unchanged",
        f"planet #{planet_id} still belongs to {_owner(final)}",
        evidence,
    )


def _ship_outcome(intent, baseline, state, index, horizon, race, ship_id):
    if _owner(baseline) not in (None, race):
        return _unattributed(
            "foreign-ship",
            f"ship belongs to race {_owner(baseline)}, not {race}",
        )
    futures = index.future(state.turn, horizon)
    if not futures:
        return _unattributed(
            "no-future", f"no state after turn {state.turn}"
        )
    samples = []
    ship_lost = None
    for future in futures:
        record = future.ships.get(ship_id)
        if record is None or _owner(record) != race:
            ship_lost = future.turn
            break
        samples.append((future.turn, record))

    target, target_kind, target_id = _resolve_ship_target(
        intent, baseline, state
    )
    evidence = {
        "ship": ship_id,
        "warp": intent.get("warp"),
        "mission": intent.get("mission"),
        "target": list(target) if target else None,
        "target_kind": target_kind,
        "ship_lost_turn": ship_lost,
        "turns_seen": [turn for turn, _ in samples],
    }

    if target_kind == "planet":
        baseline_planet = state.planets.get(target_id)
        if baseline_planet is None:
            return _neutral(
                "no-planet", f"planet #{target_id} not in the state", evidence
            )
        return _planet_target_outcome(
            target_id, baseline_planet, futures, race, ship_lost
        )

    if target is not None:
        start = _position(baseline)
        if start is None:
            return _neutral("no-position", "ship has no position", evidence)
        initial = _distance(start, target)
        distances = [
            _distance(_position(record), target)
            for _, record in samples
            if _position(record) is not None
        ]
        arrived = next(
            (turn for turn, record in samples
             if _position(record) is not None
             and _distance(_position(record), target) <= ARRIVAL_RADIUS),
            None,
        )
        closest = min(distances) if distances else initial
        evidence.update(
            {
                "distance_start": round(initial, 2),
                "distance_closest": round(closest, 2),
                "arrived_turn": arrived,
            }
        )
        if initial <= ARRIVAL_RADIUS:
            if intent.get("warp") == 0:
                return _neutral("already-there-warp0",
                                "ship is already at the target with warp 0",
                                evidence)
            return _success("already-there", "ship is already at the target",
                            evidence)
        if arrived is not None:
            return _success("arrived", f"arrived at turn {arrived}", evidence)
        if ship_lost is not None:
            return _failure("ship-lost", f"ship lost at turn {ship_lost}",
                            evidence)
        if closest < initial - 0.5:
            return _success("moving", f"distance {initial:.0f} -> {closest:.0f}",
                            evidence)
        if intent.get("warp") == 0:
            return _neutral("warp-zero", "warp 0: no movement expected",
                            evidence)
        return _failure(
            "no-progress",
            f"warp {intent.get('warp')} but distance stayed {initial:.0f}",
            evidence,
        )

    if ship_lost is not None:
        return _failure("ship-lost", f"ship lost at turn {ship_lost}",
                        evidence)
    return _neutral(
        "no-target",
        "no waypoint/intercept/planet target; ship survived the horizon",
        evidence,
    )


# ---------------------------------------------------------------------------
# planet attribution
# ---------------------------------------------------------------------------

def _planet_samples(pid, futures, race):
    samples = []
    lost_turn = None
    for state in futures:
        planet = state.planets.get(pid)
        if planet is None:
            lost_turn = state.turn
            break
        if _owner(planet) not in (None, race):
            lost_turn = state.turn
            break
        samples.append((state.turn, planet))
    return samples, lost_turn


def _planet_outcome(record, baseline, state, index, horizon, race):
    pid = record["actor"]["id"]
    command = _command(record)
    name = command.get("name") or "?"
    value = _as_int(command.get("value"))
    target_input = _inputs(record).get("target")
    target = value if value is not None else _as_int(target_input)
    futures = index.future(state.turn, horizon)
    if not futures:
        return _unattributed("no-future",
                             f"no state after turn {state.turn}")
    samples, lost_turn = _planet_samples(pid, futures, race)
    evidence = {
        "planet": pid,
        "command": name,
        "target": target,
        "lost_turn": lost_turn,
    }
    if lost_turn is not None:
        return _failure("planet-lost",
                        f"planet #{pid} changed owner at turn {lost_turn}",
                        evidence)
    if not samples:
        return _failure("planet-gone", f"planet #{pid} disappeared", evidence)

    if name in STRUCTURE_FIELDS:
        fieldname = STRUCTURE_FIELDS[name]
        before = baseline.get(fieldname) or 0
        peak = max(planet.get(fieldname) or 0 for _, planet in samples)
        evidence.update({"field": fieldname, "before": before, "peak": peak})
        if target is not None and peak >= target:
            return _success("target-reached",
                            f"{fieldname} {before} -> {peak} (target {target})",
                            evidence)
        if peak > before:
            return _neutral(
                "improved-below-target",
                f"{fieldname} {before} -> {peak}, target {target}", evidence)
        if target is not None and target <= before:
            return _neutral("already-at-target",
                            f"{fieldname} is already {before} >= {target}",
                            evidence)
        return _failure("no-growth",
                        f"{fieldname} stayed at {before}", evidence)

    if name in TAX_FIELDS:
        fieldname = TAX_FIELDS[name]
        applied = any(
            (planet.get(fieldname) or 0) == target for _, planet in samples
        )
        before = baseline.get("colonists") or 0
        after = samples[-1][1].get("colonists") or 0
        evidence.update(
            {
                "field": fieldname,
                "applied": applied,
                "colonists_before": before,
                "colonists_after": after,
            }
        )
        if applied and after >= before:
            return _success("tax-applied",
                            f"{fieldname}={target}; colonists {before}->{after}",
                            evidence)
        if applied:
            return _failure(
                "tax-but-shrunk",
                f"{fieldname}={target} but colonists {before}->{after}",
                evidence)
        if after >= before * 1.02:
            return _neutral("colony-grew-tax-unseen",
                            f"colony grew {before}->{after} but {fieldname} "
                            f"never reached {target}", evidence)
        return _failure("tax-not-applied",
                        f"{fieldname} never reached {target}", evidence)

    if name in CARGO_FIELDS:
        fieldname = CARGO_FIELDS[name]
        before = baseline.get(fieldname) or 0
        peak = max(planet.get(fieldname) or 0 for _, planet in samples)
        evidence.update({"field": fieldname, "before": before, "peak": peak})
        if peak > before:
            return _success("cargo-delivered",
                            f"{fieldname} {before} -> {peak}", evidence)
        return _neutral("cargo-not-visible",
                        f"{fieldname} stayed at {before}", evidence)

    if name == "planet_fcode":
        return _neutral("fcode",
                        "friendly code has no direct state metric", evidence)
    return _neutral("no-metric",
                    f"command {name} has no outcome metric", evidence)


# ---------------------------------------------------------------------------
# base attribution
# ---------------------------------------------------------------------------

def _base_outcome(record, baseline, state, index, horizon, race):
    bid = record["actor"]["id"]
    command = _command(record)
    name = command.get("name") or "?"
    value = _as_int(command.get("value"))
    futures = index.future(state.turn, horizon)
    if not futures:
        return _unattributed("no-future",
                             f"no state after turn {state.turn}")
    samples = []
    lost_turn = None
    for future in futures:
        base = future.bases.get(bid)
        if base is None or _owner(base) not in (None, race):
            lost_turn = future.turn
            break
        samples.append((future.turn, base))
    evidence = {"base": bid, "command": name, "target": value,
                "lost_turn": lost_turn}
    if lost_turn is not None:
        return _failure("base-lost",
                        f"base #{bid} gone/changed owner at turn {lost_turn}",
                        evidence)
    if not samples:
        return _failure("base-gone", f"base #{bid} disappeared", evidence)

    if name == "base_defense":
        before = baseline.get("defense") or 0
        peak = max(base.get("defense") or 0 for _, base in samples)
        evidence.update({"before": before, "peak": peak})
        if value is not None and peak >= value:
            return _success("target-reached",
                            f"defense {before} -> {peak} (target {value})",
                            evidence)
        if peak > before:
            return _neutral("improved-below-target",
                            f"defense {before} -> {peak}, target {value}",
                            evidence)
        return _failure("no-growth", f"defense stayed at {before}", evidence)

    if name == "base_mission":
        before = baseline.get("order")
        seen = any((base.get("order") or 0) == value for _, base in samples)
        evidence.update({"order_before": before,
                         "orders": [base.get("order") for _, base in samples]})
        if seen:
            return _success("mission-applied", f"order {value} observed",
                            evidence)
        return _neutral("mission-not-seen", f"order {value} not observed",
                        evidence)

    if name == "base_build":
        before = baseline.get("order")
        changed = any(base.get("order") != before for _, base in samples)
        coords = state.planet_xy.get(bid)
        new_ship = False
        if coords is not None:
            known = set(state.ships)
            for future in futures:
                for ship_id, ship in future.ships.items():
                    if (
                        ship_id not in known
                        and _owner(ship) == race
                        and _position(ship) == coords
                    ):
                        new_ship = True
                        break
        evidence.update({"order_before": before, "order_changed": changed,
                         "new_ship": new_ship})
        if changed or new_ship:
            return _success("build-started",
                            "build queue changed or a new ship appeared",
                            evidence)
        return _neutral("build-not-seen",
                        "no build queue change and no new ship", evidence)

    if name in BASE_COMPONENTS:
        tech, stored = BASE_COMPONENTS[name]
        before = (baseline.get(tech) or 0) + (baseline.get(stored) or 0)
        peak = max(
            (base.get(tech) or 0) + (base.get(stored) or 0)
            for _, base in samples
        )
        evidence.update({"fields": [tech, stored], "before": before,
                         "peak": peak})
        if peak > before:
            return _success("component-built",
                            f"{tech}+{stored} {before} -> {peak}", evidence)
        return _neutral("component-not-seen",
                        f"{tech}+{stored} stayed at {before}", evidence)

    return _neutral("no-metric",
                    f"command {name} has no outcome metric", evidence)


# ---------------------------------------------------------------------------
# unit building
# ---------------------------------------------------------------------------

def _phases(records):
    phases = {}
    for record in records:
        if _command(record).get("name") != "strategy":
            continue
        phase = _inputs(record).get("phase")
        if phase:
            phases[(record.get("turn"), record.get("race"))] = phase
    return phases


def _phase(phases, turn, race):
    return phases.get((turn, race), "unknown")


def build_units(records, index, horizon=5):
    """Group records into attribution units and classify each one."""
    phases = _phases(records)
    groups: dict[tuple, list] = {}
    for record in records:
        actor = _actor(record)
        kind = actor.get("kind") or "?"
        if kind == "ship":
            key = ("ship", record.get("turn"), record.get("race"),
                   actor.get("id"), record.get("_source"))
        else:
            key = ("record", record.get("decision_id"),
                   record.get("_source"))
        groups.setdefault(key, []).append(record)

    units: list[UnitOutcome] = []
    for key, group in groups.items():
        first = group[0]
        turn = first.get("turn", 0)
        race = first.get("race", 0)
        actor = _actor(first)
        kind = actor.get("kind") or "?"
        actor_id = actor.get("id", 0)
        state = index.turn(turn)
        refs = sorted(
            {reference for record in group
             for reference in (record.get("rule_ref") or [])}
        )
        commands = sorted(
            {_command(record).get("name") or "?"
             for record in group}
        )
        intent_id = (
            f"t{turn}-r{race}-{kind}{actor_id}"
            if kind == "ship"
            else str(first.get("decision_id"))
        )
        if state is None:
            outcome = _unattributed(
                "no-state", f"no state for turn {turn}"
            )
        elif kind == "ship":
            baseline = state.ships.get(actor_id)
            if baseline is None:
                outcome = _unattributed(
                    "missing-baseline",
                    f"ship #{actor_id} not in the state of turn {turn}",
                )
            else:
                outcome = _ship_outcome(
                    _merge_ship(group), baseline, state, index, horizon, race,
                    actor_id,
                )
        elif kind == "planet":
            baseline = state.planets.get(actor_id)
            if baseline is None:
                outcome = _unattributed(
                    "missing-baseline",
                    f"planet #{actor_id} not in the state of turn {turn}",
                )
            elif _owner(baseline) not in (None, race):
                outcome = _unattributed(
                    "foreign-planet",
                    f"planet #{actor_id} belongs to race "
                    f"{_owner(baseline)}, not {race}",
                )
            else:
                outcome = _planet_outcome(
                    first, baseline, state, index, horizon, race
                )
        elif kind == "base":
            baseline = state.bases.get(actor_id)
            if baseline is None:
                outcome = _unattributed(
                    "missing-baseline",
                    f"base #{actor_id} not in the state of turn {turn}",
                )
            elif _owner(baseline) not in (None, race):
                outcome = _unattributed(
                    "foreign-base",
                    f"base #{actor_id} belongs to race "
                    f"{_owner(baseline)}, not {race}",
                )
            else:
                outcome = _base_outcome(
                    first, baseline, state, index, horizon, race
                )
        else:
            outcome = _unattributed(
                "no-observable-target",
                f"actor kind {kind!r} has no state target",
            )
        units.append(
            UnitOutcome(
                decision_id=str(first.get("decision_id")),
                intent_id=intent_id,
                turn=turn,
                race=race,
                phase=_phase(phases, turn, race),
                actor_kind=kind,
                actor_id=actor_id if isinstance(actor_id, int) else 0,
                commands=commands,
                rule_refs=refs,
                outcome=outcome,
            )
        )
    units.sort(key=lambda unit: (unit.turn, unit.race, unit.intent_id))
    return units


# ---------------------------------------------------------------------------
# statistics
# ---------------------------------------------------------------------------

def _rate(success, failure, alpha=1.0):
    """Laplace-smoothed success rate (neutral outcomes are excluded)."""
    return (success + alpha) / (success + failure + 2 * alpha)


def _summary(counter):
    success = counter.get("success", 0)
    failure = counter.get("failure", 0)
    neutral = counter.get("neutral", 0)
    attempts = counter.get("attempts", success + failure + neutral)
    return {
        "attempts": attempts,
        "success": success,
        "failure": failure,
        "neutral": neutral,
        "decided": success + failure,
        "success_rate": round(_rate(success, failure), 4),
        "success_rate_raw": (
            round(success / (success + failure), 4)
            if success + failure
            else None
        ),
    }


def aggregate(units, *, decisions=0, sources=None):
    """Totals, per race/phase breakdowns and per-rule statistics."""
    totals = Counter()
    reasons = Counter()
    by_race = defaultdict(Counter)
    by_phase = defaultdict(Counter)
    by_kind = defaultdict(Counter)
    rules = defaultdict(lambda: {
        "attempts": 0,
        "success": 0,
        "failure": 0,
        "neutral": 0,
        "by_race": defaultdict(Counter),
        "by_phase": defaultdict(Counter),
    })
    for unit in units:
        totals["units"] += 1
        totals[unit.label] += 1
        if unit.attributed:
            totals["attributed"] += 1
        else:
            totals["unattributed"] += 1
            reasons[unit.outcome.status] += 1
        by_race[unit.race][unit.label] += 1
        by_race[unit.race]["units"] += 1
        by_phase[unit.phase][unit.label] += 1
        by_phase[unit.phase]["units"] += 1
        by_kind[unit.actor_kind][unit.label] += 1
        by_kind[unit.actor_kind]["units"] += 1
        if not unit.attributed:
            continue
        for reference in unit.rule_refs:
            entry = rules[reference]
            entry["attempts"] += 1
            entry[unit.label] += 1
            entry["by_race"][unit.race][unit.label] += 1
            entry["by_race"][unit.race]["attempts"] += 1
            entry["by_phase"][unit.phase][unit.label] += 1
            entry["by_phase"][unit.phase]["attempts"] += 1

    rule_rows = {}
    for reference, entry in rules.items():
        row = {
            "attempts": entry["attempts"],
            "success": entry["success"],
            "failure": entry["failure"],
            "neutral": entry["neutral"],
            "decided": entry["success"] + entry["failure"],
            "success_rate": round(
                _rate(entry["success"], entry["failure"]), 4
            ),
            "success_rate_raw": (
                round(entry["success"] / (entry["success"] + entry["failure"]), 4)
                if entry["success"] + entry["failure"]
                else None
            ),
            "by_race": {
                str(race): _summary(counter)
                for race, counter in sorted(entry["by_race"].items())
            },
            "by_phase": {
                phase: _summary(counter)
                for phase, counter in sorted(entry["by_phase"].items())
            },
        }
        rule_rows[reference] = row
    rule_rows = dict(
        sorted(rule_rows.items(),
               key=lambda item: (-item[1]["attempts"], item[0]))
    )

    result = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "sources": dict(sources or {}),
        "totals": {
            "decisions": decisions,
            "units": totals["units"],
            "attributed": totals["attributed"],
            "unattributed": totals["unattributed"],
            "unattributed_rate": (
                round(totals["unattributed"] / totals["units"], 4)
                if totals["units"]
                else None
            ),
            "success": totals["success"],
            "failure": totals["failure"],
            "neutral": totals["neutral"],
            "success_rate": round(
                _rate(totals["success"], totals["failure"]), 4
            ),
            "unattributed_reasons": dict(
                sorted(reasons.items(), key=lambda item: (-item[1], item[0]))
            ),
        },
        "by_race": {
            str(race): _summary(counter)
            for race, counter in sorted(by_race.items())
        },
        "by_phase": {
            phase: _summary(counter)
            for phase, counter in sorted(by_phase.items())
        },
        "by_actor_kind": {
            kind: _summary(counter)
            for kind, counter in sorted(by_kind.items())
        },
        "rules": rule_rows,
    }
    return result


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def run(log_paths, db_paths=(), rst_paths=(), horizon=5):
    """Load everything, attribute the decisions and aggregate the results."""
    records, log_files, log_errors = load_decisions(log_paths)
    index = StateIndex()
    db_files: list[str] = []
    db_errors: list[dict] = []
    if db_paths:
        index, db_files, db_errors = load_vpa_databases(db_paths)
    rst_files: list[str] = []
    rst_errors: list[dict] = []
    if rst_paths:
        rst_index, rst_files, rst_errors = load_rst_archive(rst_paths)
        # RST states fill only the turns/entities the databases do not have.
        for turn, state in rst_index.turns.items():
            merged = index.ensure(turn)
            for kind in ("ships", "planets", "bases", "planet_xy"):
                target = getattr(merged, kind)
                for key, value in getattr(state, kind).items():
                    target.setdefault(key, value)
    units = build_units(records, index, horizon)
    log_turns = sorted(
        {record.get("turn") for record in records
         if isinstance(record.get("turn"), int)}
    )
    result = aggregate(
        units,
        decisions=len(records),
        sources={
            "logs": log_files,
            "databases": db_files,
            "rst": rst_files,
            "horizon": horizon,
            "state_turns": index.numbers,
            "log_turns": log_turns,
            "errors": log_errors + db_errors + rst_errors,
        },
    )
    return units, result


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def _rule_table(rows, limit):
    lines = [
        "| rule | attempts | success | failure | neutral | success rate |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for reference, row in rows[:limit]:
        lines.append(
            f"| `{reference}` | {row['attempts']} | {row['success']} | "
            f"{row['failure']} | {row['neutral']} | "
            f"{row['success_rate']:.3f} |"
        )
    return lines


def _breakdown_table(counter):
    lines = [
        "| key | units | success | failure | neutral | success rate |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, row in counter.items():
        lines.append(
            f"| {key} | {row['attempts']} | {row['success']} | "
            f"{row['failure']} | {row['neutral']} | "
            f"{row['success_rate']:.3f} |"
        )
    return lines


def render_markdown(result, *, min_attempts=20, min_decided=5, top=15,
                    worst=10):
    """Human-readable report for one aggregated result."""
    totals = result["totals"]
    sources = result["sources"]
    rules = list(result["rules"].items())
    eligible = [
        (reference, row) for reference, row in rules
        if row["attempts"] >= min_attempts
        and row["decided"] >= min_decided
    ]
    best = sorted(
        eligible,
        key=lambda item: (-item[1]["success_rate"],
                          -item[1]["decided"], item[0]),
    )
    worst_rows = sorted(
        eligible,
        key=lambda item: (item[1]["success_rate"],
                          -item[1]["decided"], item[0]),
    )

    lines = [
        "# Атрибуция решений бота к исходам · G1",
        "",
        f"Сгенерировано: {result['generated']}. Инструмент: "
        "`bots/tools/attribute_decisions.py` (только стандартная библиотека).",
        "",
        "## 1. Что проанализировано",
        "",
        f"- JSONL-файлов решений: **{len(sources.get('logs') or [])}**",
        f"- VPA-баз: **{len(sources.get('databases') or [])}**"
        + (f" ({', '.join('`' + Path(p).name + '`' for p in sources['databases'])})"
           if sources.get("databases") else ""),
    ]
    if sources.get("rst"):
        lines.append(f"- RST-файлов: **{len(sources['rst'])}**")
    state_turns = sources.get("state_turns") or []
    log_turns = sources.get("log_turns") or []
    lines += [
        f"- Ходов в индексе состояния: **{len(state_turns)}**"
        + (f" ({state_turns[0]}..{state_turns[-1]})" if state_turns else ""),
        f"- Ходов в логах решений: **{len(log_turns)}**"
        + (f" ({log_turns[0]}..{log_turns[-1]})" if log_turns else ""),
        f"- Горизонт отслеживания: **H = {sources.get('horizon')}** ходов",
        f"- Ошибок разбора: **{len(sources.get('errors') or [])}**",
        f"- Записей решений: **{totals['decisions']}**",
        f"- Единиц атрибуции (корабль-намерение или отдельный приказ): "
        f"**{totals['units']}**",
        "",
        "Корабельные приказы одного корабля за ход (speed, waypoint, mission, "
        "intercept, ...) объединяются в одно намерение: иначе один манёвр "
        "считался бы 3–8 раз. Планетные и базовые приказы независимы и "
        "остаются по одной записи.",
        "",
        "## 2. Покрытие",
        "",
        "| Показатель | Значение |",
        "|---|---:|",
        f"| атрибутировано | **{totals['attributed']}** |",
        f"| не атрибутировано | **{totals['unattributed']}** "
        f"({(totals['unattributed_rate'] or 0) * 100:.1f}%) |",
        f"| success | {totals['success']} |",
        f"| failure | {totals['failure']} |",
        f"| neutral | {totals['neutral']} |",
        f"| success rate (Laplace) | {totals['success_rate']:.3f} |",
        "",
    ]
    reasons = totals.get("unattributed_reasons") or {}
    if reasons:
        lines += ["| Причина неатрибуции | Единиц |", "|---|---:|"]
        for reason, count in reasons.items():
            lines.append(f"| `{reason}` | {count} |")
        lines.append("")

    lines += ["## 3. Распределение исходов", "", "### По типу актора", ""]
    lines += _breakdown_table(result["by_actor_kind"])
    lines += ["", "### По расам", ""]
    lines += _breakdown_table(result["by_race"])
    lines += ["", "### По фазам", ""]
    lines += _breakdown_table(result["by_phase"])

    lines += [
        "",
        "## 4. Правила по success rate",
        "",
        f"Учитываются правила с минимум **{min_attempts}** попытками и "
        f"**{min_decided}** решёнными исходами (success+failure). "
        "Success rate — сглаживание Лапласа `(S+1)/(S+F+2)` по исходам "
        "success/failure (neutral не входит в знаменатель, но показан).",
        "",
        f"### Топ-{top} по успеху",
        "",
    ]
    lines += _rule_table(best, top) if best else ["Нет правил с достаточным числом попыток."]
    lines += ["", f"### Худшие {worst}", ""]
    lines += _rule_table(worst_rows, worst) if worst_rows else ["Нет данных."]

    lines += [
        "",
        "## 5. Ограничения",
        "",
        "- VPA-база даёт снимок состояния на начало хода. Решения хода `t` "
        "сравниваются с ходами `t+1 .. t+H`; для хода 1 нет базового снимка "
        "(база начинается с хода 2), для последних ходов нет будущего.",
        "- Если нумерация ходов логов и базы расходится, актор не находится "
        "в состоянии (`missing-baseline`) или исход относится к другому "
        "ходу; причины неатрибуции перечислены в разделе 2.",
        "- Использован полный обзор игрока 1; контактные снимки других "
        "клиентов могут быть неполными, поэтому при слиянии побеждает вид "
        "владельца сущности, затем обзор игрока 1.",
        "- Эмпирические критерии успеха описаны в docstring модуля: "
        "движение к waypoint считается успехом даже без прибытия; миссия "
        "Hissssss оценивается по сохранению планеты и колонистов.",
        "- Базовые метрики (очередь постройки, компоненты) видны в VPA-базе "
        "не всегда: часть приказов остаётся `neutral`.",
        "- Стратегические приказы (`actor.kind = empire`) не имеют прямого "
        "состояния-цели и честно считаются неатрибутированными.",
        "- Связь «правило → исход» корреляционная: успех не доказывает, что "
        "правило верно, а провал может зависеть от внешних причин.",
        "",
        "## 6. Повторный прогон",
        "",
        "```bash",
        "python -m bots.tools.attribute_decisions bot-logs/G1 \\",
        "    --db clients/PL1_G1/VPA1.DB clients/PL1_G1/VPA7.DB \\",
        "    --horizon 5 \\",
        "    --json bots/rules/outcomes/rule-stats.json \\",
        "    --md bots/research/decision-attribution/REPORT.md",
        "```",
    ]
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="attribute_decisions",
        description=(
            "Join JSONL decision logs with VPA database (or RST) state "
            "history and score rules by their later outcomes."
        ),
    )
    parser.add_argument(
        "logs", nargs="+",
        help="JSONL file or directory with decision logs",
    )
    parser.add_argument(
        "--db", dest="databases", nargs="+", default=[],
        help="VPA*.DB files or directories",
    )
    parser.add_argument(
        "--rst", dest="rst_paths", nargs="+", default=[],
        help="RST files or directories (alternative state source)",
    )
    parser.add_argument(
        "--horizon", type=int, default=5,
        help="turns to follow after a decision (default: 5)",
    )
    parser.add_argument("--json", dest="json_path", default=None,
                        help="write rule statistics here")
    parser.add_argument("--md", dest="md_path", default=None,
                        help="write the Markdown report here")
    parser.add_argument("--outcomes", default=None,
                        help="optional JSONL with one line per unit outcome")
    parser.add_argument("--min-attempts", type=int, default=20,
                        help="minimum attempts for the ranked rule tables")
    parser.add_argument("--min-decided", type=int, default=5,
                        help="minimum success+failure outcomes for the tables")
    parser.add_argument("--top", type=int, default=15,
                        help="rows in the best-rules table")
    return parser


def _write(text, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not args.databases and not args.rst_paths:
        print("error: pass --db VPA*.DB or --rst DIR", file=sys.stderr)
        return 2
    units, result = run(
        args.logs,
        db_paths=args.databases,
        rst_paths=args.rst_paths,
        horizon=args.horizon,
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    markdown = render_markdown(
        result,
        min_attempts=args.min_attempts,
        min_decided=args.min_decided,
        top=args.top,
    )
    wrote = False
    if args.json_path:
        _write(payload, args.json_path)
        wrote = True
    if args.md_path:
        _write(markdown, args.md_path)
        wrote = True
    if args.outcomes:
        _write(
            "".join(
                json.dumps(unit.to_dict(), ensure_ascii=False) + "\n"
                for unit in units
            ),
            args.outcomes,
        )
        wrote = True
    if not wrote:
        sys.stdout.write(markdown)
    for error in result["sources"].get("errors") or []:
        where = error.get("file", "?")
        line = f":{error['line']}" if error.get("line") else ""
        print(f"warning: {where}{line}: {error.get('error')}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
