"""Persistent per-ship intent ledger for the military planner.

The ledger is the one snapshot of *what a ship is doing across turns*:
:class:`ShipIntent` keeps the stable task id, the owner (the planner pass
that won the hull), the mission/target/waypoint, the status and the fuel
budget, so a later pass cannot silently overwrite a task without leaving a
trace.  It replaces nothing on its own: the old books keep being written and
the ledger is fed by them on the first run (:meth:`TaskLedger.bootstrap_from_books`).

The module deliberately does not import :mod:`vgap_bot.military` (which
imports the ledger).  Everything the ledger needs to know about a
``ShipTask`` arrives through :class:`TaskFacts`, built either by the caller
(``facts_of`` callback) or from the task attributes.  Arbitration policy
that lives in ``military.py`` (rank, "is this hold justified", "does this
target still exist") is passed in the same way.

Layout of the file is one JSON object (``sort_keys=True``, compact
separators, no timestamp or random value), written atomically as ``.tmp`` +
``os.replace`` with the previous file kept as ``.bak``.  A broken main file
falls back to ``.bak`` and then to an empty ledger.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

#: File format version.  A file with another version is ignored (empty
#: ledger) instead of being half-read.
VERSION = 1

#: Transitions kept per ship (ring, newest last).
HISTORY_LIMIT = 8

#: Global events kept in the ledger (ring, oldest dropped first).
EVENT_LIMIT = 500

#: Turns without owned ships before the file is compacted to an empty ledger.
COMPACT_AFTER_EMPTY_TURNS = 3

#: Fixed status vocabulary of :attr:`ShipIntent.status`.
STATUSES = (
    "active",
    "blocked",
    "preempted",
    "rotated",
    "handoff",
    "written_off",
    "completed",
    "recycled",
    "released",
)

#: Fixed event vocabulary.  The first block is the lifecycle documented for
#: ``Decision.task.event``; the second block is ledger-internal bookkeeping
#: (migration, arbitration, finalizer records).
EVENTS = (
    "assigned",
    "preempted",
    "rotated",
    "handoff",
    "written_off",
    "blocked",
    "expired",
    "completed",
    "recycled",
    "released",
    "pair_assigned",
    "pair_cancelled",
    "pair_restored",
    "tow_assigned",
    "tow_released",
    "fuel_short",
    "pair_split",
    "hold_unjustified",
    "rotation_no_exit",
    "reason_mismatch",
    "duplicate_task",
    "task_id_reuse",
    # ledger-internal transitions
    "migrated",
    "leg_advanced",
    "contended",
    "mutation",
    "downgrade",
    "dropped",
    "finalized",
    "claimed",
)

#: Events that mark a stalled task segment.  A deadline on one of them is
#: final: after the grace the segment is resolved or written off instead of
#: being restored forever (mutation -> restore -> mutation).
STALL_EVENTS = frozenset(
    {
        "mutation",
        "downgrade",
        "pair_split",
    }
)

#: Events that are only logged.  ``reconcile`` never changes a task, a
#: status or a deadline because of them (I3 hold and I6 rotation were the
#: biggest behavioural part of enforce in candidate-v5).
LOG_ONLY_EVENTS = frozenset(
    {"hold_unjustified", "rotation_no_exit", "rotated", "handoff"}
)

#: Policy priority of the planner pass that owns a task (spec section 3.8).
#: ``task_rank`` in ``military.py`` is the command class; when the two
#: disagree this table wins.
OWNER_PRIORITY = {
    "combat": 100,
    # Officer emergency directive (evacuation): above every ordinary planner,
    # below an actual fight.
    "emergency": 99,
    "intercept": 95,
    "tow": 90,
    "tanker": 88,
    "hiss": 80,
    "first_wave": 75,
    "colony": 70,
    "expansion": 65,
    "logistics": 60,
    "scout": 55,
    "defense": 50,
    "economy": 45,
    "parking": 20,
    "idle": 10,
    "recycle": 5,
}

#: Rollout modes of the reconcile gate.
TASK_MODES = ("off", "shadow", "enforce")

#: Allowed :attr:`FuelBudget.basis` values ("" = unknown/legacy).
FUEL_BASES = (
    "known-surface",
    "projected-mining",
    "unknown-optimistic",
    "dry",
)

#: Keys of the compact fuel record used in ``Decision.task``.
FUEL_KEYS = (
    "out",
    "back",
    "available",
    "reserve",
    "required",
    "on_board",
    "load",
)

#: Keys of the ``Decision.task`` record (all optional except the core).
TASK_KEYS = (
    "task_id",
    "owner",
    "status",
    "event",
    "prior_task_id",
    "prior_owner",
    "preempted_by",
    "deadline_turn",
    "assigned_role",
    "pair_id",
    "fuel_budget",
)

#: Roles -> default owner, used when a task does not carry an owner and for
#: the migration of the role history book.
ROLE_OWNERS = {
    "scout": "scout",
    "colonizer": "colony",
    "logistics": "logistics",
    "defender": "combat",
    "escort": "combat",
    "attacker": "combat",
    "interceptor": "intercept",
    "sweeper": "combat",
    "minelayer": "combat",
    "support": "defense",
    "hisser": "hiss",
    "refuel": "tanker",
    "garrison": "defense",
}

#: Migration sources in increasing priority: the later book overwrites the
#: fields of the earlier one.  ``fuel`` appears twice: the wait counters are
#: low priority, the tanker pair is above the role history (spec 2.4).
LEGACY_ALIASES = {
    "roles": ("roles", "role_history", "role_history_book", "role_book"),
    "parking": ("parking", "parking_book"),
    "waypoints": (
        "waypoints",
        "waypoint_history",
        "waypoint_history_book",
    ),
    "fuel": ("fuel", "fuel_wait", "fuel_wait_book", "fuel_book"),
    "scouts": ("scouts", "scout", "scout_book"),
}

#: Books the first increment does not import (RouteBook is only available
#: later, PhaseBook lives in ``strategy.py``).
LEGACY_MISSING = ("routes", "phase")

#: Pair lifecycle events kept in the history of an intent.
PAIR_EVENTS = frozenset(
    {"pair_assigned", "pair_split", "pair_cancelled", "pair_restored"}
)

#: Longest reason kept in a history entry.
_REASON_LIMIT = 160


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------
def _as_int(value, default: int = 0) -> int:
    """Best-effort integer, never raising on JSON junk."""
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_optional_int(value) -> int | None:
    """Integer or ``None`` (for the optional 0x0B fuel fields)."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _point(value) -> tuple[int, int] | None:
    """Parse a ``[x, y]`` pair, or ``None`` when it is malformed."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        return (int(value[0]), int(value[1]))
    except (TypeError, ValueError):
        return None


def _point_json(value: tuple[int, int] | None) -> list[int] | None:
    return list(value) if value is not None else None


def _parse_point_key(key: str) -> tuple[int, int] | None:
    """Parse the ``"x,y"`` keys used by the waypoint history book."""
    if not key:
        return None
    parts = str(key).split(",")
    if len(parts) != 2:
        return None
    try:
        return (int(parts[0]), int(parts[1]))
    except (TypeError, ValueError):
        return None


def _json_value(value):
    """Convert *value* to something ``json`` can write deterministically."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, (list, set, frozenset)):
        items = value if isinstance(value, (list, tuple)) else sorted(value)
        return [_json_value(item) for item in items]
    if isinstance(value, Mapping):
        return {
            str(key): _json_value(item)
            for key, item in value.items()
        }
    return str(value)


def _fact(source, name: str, default=None):
    """Read *name* from a mapping or an object attribute."""
    if source is None:
        return default
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def _short_reason(reason: str) -> str:
    reason = str(reason or "")
    if len(reason) <= _REASON_LIMIT:
        return reason
    return reason[: _REASON_LIMIT - 1] + "…"


def _with_identity(task, task_id: str, owner: str):
    """Copy *task* with a new ``task_id``/``owner`` (best effort).

    Works for a frozen dataclass (``ShipTask``), a dict or an object with
    writable attributes; returns the task unchanged when it has no such
    fields.
    """
    if task is None:
        return task
    if isinstance(task, Mapping):
        data = dict(task)
        data["task_id"] = task_id
        data["owner"] = owner
        return data
    try:
        return replace(task, task_id=task_id, owner=owner)
    except (TypeError, ValueError):
        return task


def role_owner(role: str) -> str:
    """Default owner of a human role name (empty when unknown)."""
    return ROLE_OWNERS.get(str(role or "").lower(), "")


def owner_priority(owner: str) -> int:
    """Priority of *owner*; unknown owners rank below every known one."""
    return OWNER_PRIORITY.get(str(owner or ""), 0)


def pair_id_for(turn: int, first: int, second: int) -> str:
    """Stable pair id for one pair composition.

    A pair must keep its id across turns and segments: the id is derived
    from the two ship ids only, never from the current turn or
    ``tanker_since``.  The order is normalised (``min``/``max``).

    Tow pairs keep the historical ``P0-{min}-{max}`` form (``turn == 0``):
    pattern probes use the ``P0-`` prefix to tell tows apart from fuel
    pairs.  Fuel/tanker pairs use ``P{min}-{max}``.
    """
    left, right = sorted((_as_int(first), _as_int(second)))
    if _as_int(turn) == 0:
        return f"P0-{left}-{right}"
    return f"P{left}-{right}"


#: Default intent status of a lifecycle event.
_EVENT_STATUS = {
    "assigned": "active",
    "claimed": "active",
    "leg_advanced": "active",
    "preempted": "preempted",
    "rotated": "rotated",
    "handoff": "handoff",
    "blocked": "blocked",
    "expired": "blocked",
    "pair_split": "blocked",
    "pair_cancelled": "blocked",
    "written_off": "written_off",
    "completed": "completed",
    "recycled": "recycled",
    "released": "released",
}


def _status_for(event: str) -> str:
    """Default intent status of a lifecycle event ("" when neutral)."""
    return _EVENT_STATUS.get(str(event or ""), "")


# ---------------------------------------------------------------------------
# Fuel budget
# ---------------------------------------------------------------------------
@dataclass
class FuelBudget:
    """What one leg needs and what the ship has.

    The rule is ``reserve = max(0, back - available)`` and
    ``required = out + reserve + margin``: fuel expected at the target pays
    for the way back, the rest must be on board before the leg starts.
    ``available`` is ``surface + min(core, fuel_mining_rate * eta)`` for a
    known planet, ``0`` for a known dry one and ``back`` for an unknown one
    (99 % surface, optimistic).
    """

    out: int = 0
    back: int = 0
    available: int = 0
    reserve: int = 0
    required: int = 0
    margin: int = 0
    on_board: int = 0
    load: int = 0
    source_planet_id: int = 0
    basis: str = ""

    def __post_init__(self) -> None:
        self.out = max(0, _as_int(self.out))
        self.back = max(0, _as_int(self.back))
        self.available = max(0, _as_int(self.available))
        self.margin = max(0, _as_int(self.margin))
        self.on_board = max(0, _as_int(self.on_board))
        self.load = max(0, _as_int(self.load))
        self.source_planet_id = max(0, _as_int(self.source_planet_id))
        if self.basis not in FUEL_BASES:
            self.basis = ""
        self.reserve = max(0, self.back - self.available)
        self.required = self.out + self.reserve + self.margin

    @classmethod
    def compute(
        cls,
        out: int,
        back: int,
        available: int,
        *,
        margin: int = 0,
        on_board: int = 0,
        load: int = 0,
        source_planet_id: int = 0,
        basis: str = "",
    ) -> "FuelBudget":
        """Build a budget with ``reserve``/``required`` derived."""
        return cls(
            out=out,
            back=back,
            available=available,
            margin=margin,
            on_board=on_board,
            load=load,
            source_planet_id=source_planet_id,
            basis=basis,
        )

    def recompute(self) -> "FuelBudget":
        """Re-derive ``reserve``/``required`` in place and return self."""
        self.reserve = max(0, self.back - self.available)
        self.required = self.out + self.reserve + self.margin
        return self

    def is_consistent(self) -> bool:
        """True when the stored reserve/required follow the formula."""
        return (
            self.reserve == max(0, self.back - self.available)
            and self.required == self.out + self.reserve + self.margin
        )

    @property
    def shortfall(self) -> int:
        """How much fuel is missing (``on_board + load`` vs ``required``)."""
        return max(0, self.required - self.departure_fuel)

    @property
    def departure_fuel(self) -> int:
        """Fuel available when the leg starts: on board + this turn's load.

        A 0x0B load happens before the ship departs, so it counts for the
        ``on_board < out`` check (a tanker with 4 kt on board that loads
        46 kt can fly a 49 kt leg).
        """
        return max(0, self.on_board) + max(0, self.load)

    @property
    def hard_short(self) -> bool:
        """True when even with this turn's load the target is unreachable."""
        return self.departure_fuel < self.out

    def to_json(self) -> dict:
        return {
            "out": self.out,
            "back": self.back,
            "available": self.available,
            "reserve": self.reserve,
            "required": self.required,
            "margin": self.margin,
            "on_board": self.on_board,
            "load": self.load,
            "source_planet_id": self.source_planet_id,
            "basis": self.basis,
        }

    @classmethod
    def from_json(cls, data) -> "FuelBudget":
        if isinstance(data, FuelBudget):
            return data
        if not isinstance(data, Mapping):
            return cls()
        basis = str(data.get("basis", "") or "")
        budget = cls(
            out=_as_int(data.get("out", 0)),
            back=_as_int(data.get("back", 0)),
            available=_as_int(data.get("available", 0)),
            margin=_as_int(data.get("margin", 0)),
            on_board=_as_int(data.get("on_board", 0)),
            load=_as_int(data.get("load", 0)),
            source_planet_id=_as_int(data.get("source_planet_id", 0)),
            basis=basis if basis in FUEL_BASES else "",
        )
        # Persisted reserve/required are derived; an old or hand-edited
        # file cannot make the in-memory budget inconsistent.
        return budget

    def task_record(self) -> dict:
        """Compact form used in ``Decision.task.fuel_budget``."""
        return {key: getattr(self, key) for key in FUEL_KEYS}


# ---------------------------------------------------------------------------
# Task facts: the only thing the ledger knows about a ShipTask
# ---------------------------------------------------------------------------
@dataclass
class TaskFacts:
    """Generic facts of one task, independent of ``military.ShipTask``."""

    ship_id: int = 0
    owner: str = ""
    role: str = ""
    assigned_role: str = ""
    mission: int = 0
    target_id: int = 0
    target_kind: str = ""
    waypoint: tuple[int, int] | None = None
    speed: int = 0
    pair_id: str = ""
    pair_role: str = ""
    tow_id: int = 0
    #: Absolute fuel after handing fuel to another ship (0x0B) -- the tanker
    #: half of a transfer.
    fuel_give: int | None = None
    #: Absolute fuel after receiving fuel (0x0B) -- the receiver half.
    fuel_target: int | None = None
    fuel: FuelBudget | None = None
    reason: str = ""
    rank: int = 0
    deliberate: bool | None = None
    deadline_turn: int = 0
    position: tuple[int, int] | None = None
    event: str = ""

    @property
    def is_pair(self) -> bool:
        """True when the facts describe one half of a tanker/tow pair."""
        return bool(
            self.pair_id
            or self.pair_role
            or self.fuel_give is not None
            or self.fuel_target is not None
        )

    @classmethod
    def from_mapping(cls, data: Mapping) -> "TaskFacts":
        """Read the keys a ``military._ledger_facts`` dict may carry."""
        if isinstance(data, TaskFacts):
            return data

        def first(*names, default=0):
            for name in names:
                if name in data and data[name] is not None:
                    return data[name]
            return default

        return cls(
            ship_id=_as_int(first("ship_id", "ship", "id")),
            owner=str(first("owner", default="") or ""),
            role=str(first("role", default="") or ""),
            assigned_role=str(first("assigned_role", default="") or ""),
            mission=_as_int(first("mission")),
            target_id=_as_int(first("target_id", "target")),
            target_kind=str(first("target_kind", default="") or ""),
            waypoint=_point(first("waypoint", default=None)),
            speed=_as_int(first("speed", "warp")),
            pair_id=str(first("pair_id", "pair", default="") or ""),
            pair_role=str(first("pair_role", default="") or ""),
            tow_id=_as_int(first("tow_id", "tow")),
            fuel_give=_as_optional_int(first("fuel_give", default=None)),
            fuel_target=_as_optional_int(first("fuel_target", default=None)),
            fuel=_fuel_from(first("fuel_budget", "fuel", default=None)),
            reason=str(first("reason", default="") or ""),
            rank=_as_int(first("rank", "task_rank")),
            deliberate=first("deliberate", default=None),
            deadline_turn=_as_int(first("deadline_turn", "deadline")),
            position=_point(first("position", "last_position", default=None)),
            event=str(first("event", default="") or ""),
        )

    @classmethod
    def from_task(cls, task) -> "TaskFacts":
        """Read facts from a task-like object (ShipTask or a test double)."""
        if task is None:
            return cls()
        if isinstance(task, TaskFacts):
            return task
        if isinstance(task, Mapping):
            return cls.from_mapping(task)
        fuel = _fuel_from(getattr(task, "fuel_budget", None))
        if fuel is None:
            fuel = _fuel_from(getattr(task, "fuel", None))
        return cls(
            ship_id=_as_int(getattr(task, "ship_id", 0)),
            owner=str(getattr(task, "owner", "") or ""),
            role=str(getattr(task, "role", "") or ""),
            assigned_role=str(getattr(task, "assigned_role", "") or ""),
            mission=_as_int(getattr(task, "mission", 0)),
            target_id=_as_int(getattr(task, "target_id", 0)),
            target_kind=str(getattr(task, "target_kind", "") or ""),
            waypoint=_point(getattr(task, "waypoint", None)),
            speed=_as_int(getattr(task, "speed", 0)),
            pair_id=str(getattr(task, "pair_id", "") or ""),
            pair_role=str(getattr(task, "pair_role", "") or ""),
            tow_id=_as_int(getattr(task, "tow_id", getattr(task, "tow", 0))),
            fuel_give=_as_optional_int(getattr(task, "fuel_give", None)),
            fuel_target=_as_optional_int(getattr(task, "fuel_target", None)),
            fuel=fuel,
            reason=str(getattr(task, "reason", "") or ""),
            rank=_as_int(getattr(task, "rank", 0)),
            deliberate=getattr(task, "deliberate", None),
            deadline_turn=_as_int(getattr(task, "deadline_turn", 0)),
            position=_point(
                getattr(task, "position", getattr(task, "last_position", None))
            ),
            event=str(getattr(task, "event", "") or ""),
        )


def _fuel_from(value) -> FuelBudget | None:
    """Coerce a FuelBudget, its JSON dict or a plain on-board number."""
    if value is None:
        return None
    if isinstance(value, FuelBudget):
        return value
    if isinstance(value, Mapping):
        return FuelBudget.from_json(value)
    return FuelBudget(on_board=_as_int(value))


# ---------------------------------------------------------------------------
# Ship intent
# ---------------------------------------------------------------------------
@dataclass
class ShipIntent:
    """One ship's current task segment plus how it got here."""

    task_id: str = ""
    ship_id: int = 0
    owner: str = ""
    role: str = ""
    assigned_role: str = ""
    mission: int = 0
    target_id: int = 0
    target_kind: str = ""
    waypoint: tuple[int, int] | None = None
    status: str = "active"
    event: str = ""
    created_turn: int = 0
    updated_turn: int = 0
    deadline_turn: int = 0
    attempts: int = 0
    pair_id: str = ""
    pair_role: str = ""
    #: Consecutive turns the pair was incomplete; reset when both halves
    #: are back.  Enforce cancels the pair only at ``pair_grace``.
    pair_strikes: int = 0
    tow_id: int = 0
    fuel: FuelBudget = field(default_factory=FuelBudget)
    reason: str = ""
    preempted_by: str = ""
    prior_task_id: str = ""
    prior_owner: str = ""
    last_position: tuple[int, int] | None = None
    last_fuel: int = 0
    history: list[dict] = field(default_factory=list)

    # -- identity -------------------------------------------------------
    def identity(
        self,
        owner: str | None = None,
        mission: int | None = None,
        target_id: int | None = None,
        pair_id: str | None = None,
        tow_id: int | None = None,
    ) -> tuple:
        """The tuple that decides whether a task is a continuation."""
        return (
            self.owner if owner is None else owner,
            self.mission if mission is None else mission,
            self.target_id if target_id is None else target_id,
            self.pair_id if pair_id is None else pair_id,
            self.tow_id if tow_id is None else tow_id,
        )

    def matches(self, facts: "TaskFacts") -> bool:
        """True when *facts* describe the same task segment."""
        return self.identity() == (
            facts.owner,
            facts.mission,
            facts.target_id,
            facts.pair_id,
            facts.tow_id,
        )

    # -- history --------------------------------------------------------
    def push_history(self, entry: Mapping) -> None:
        """Append one transition, keeping the newest :data:`HISTORY_LIMIT`."""
        self.history.append(
            {str(key): _json_value(value) for key, value in entry.items()}
        )
        if len(self.history) > HISTORY_LIMIT:
            del self.history[: len(self.history) - HISTORY_LIMIT]

    # -- persistence ----------------------------------------------------
    def to_json(self) -> dict:
        return {
            "task_id": self.task_id,
            "ship_id": self.ship_id,
            "owner": self.owner,
            "role": self.role,
            "assigned_role": self.assigned_role,
            "mission": self.mission,
            "target_id": self.target_id,
            "target_kind": self.target_kind,
            "waypoint": _point_json(self.waypoint),
            "status": self.status,
            "event": self.event,
            "created_turn": self.created_turn,
            "updated_turn": self.updated_turn,
            "deadline_turn": self.deadline_turn,
            "attempts": self.attempts,
            "pair_id": self.pair_id,
            "pair_role": self.pair_role,
            "pair_strikes": self.pair_strikes,
            "tow_id": self.tow_id,
            "fuel": self.fuel.to_json(),
            "reason": self.reason,
            "preempted_by": self.preempted_by,
            "prior_task_id": self.prior_task_id,
            "prior_owner": self.prior_owner,
            "last_position": _point_json(self.last_position),
            "last_fuel": self.last_fuel,
            "history": [dict(entry) for entry in self.history],
        }

    @classmethod
    def from_json(cls, ship_id: int, data: Mapping) -> "ShipIntent | None":
        """Read one entry; ``None`` when the status is unknown.

        A record with an unknown status is dropped as a whole (the same rule
        as ``RoleHistoryBook.from_json``); an unknown event is only reset to
        ``""`` because it is not part of the identity.
        """
        if not isinstance(data, Mapping):
            return None
        status = str(data.get("status", "active") or "active")
        if status not in STATUSES:
            return None
        event = str(data.get("event", "") or "")
        if event not in EVENTS:
            event = ""
        history = []
        raw_history = data.get("history")
        if isinstance(raw_history, list):
            history = [
                dict(entry)
                for entry in raw_history
                if isinstance(entry, Mapping)
            ][-HISTORY_LIMIT:]
        return cls(
            task_id=str(data.get("task_id", "") or ""),
            ship_id=ship_id,
            owner=str(data.get("owner", "") or ""),
            role=str(data.get("role", "") or ""),
            assigned_role=str(data.get("assigned_role", "") or ""),
            mission=_as_int(data.get("mission", 0)),
            target_id=_as_int(data.get("target_id", 0)),
            target_kind=str(data.get("target_kind", "") or ""),
            waypoint=_point(data.get("waypoint")),
            status=status,
            event=event,
            created_turn=max(0, _as_int(data.get("created_turn", 0))),
            updated_turn=max(0, _as_int(data.get("updated_turn", 0))),
            deadline_turn=max(0, _as_int(data.get("deadline_turn", 0))),
            attempts=max(0, _as_int(data.get("attempts", 0))),
            pair_id=str(data.get("pair_id", "") or ""),
            pair_role=str(data.get("pair_role", "") or ""),
            pair_strikes=max(0, _as_int(data.get("pair_strikes", 0))),
            tow_id=_as_int(data.get("tow_id", 0)),
            fuel=FuelBudget.from_json(data.get("fuel")),
            reason=str(data.get("reason", "") or ""),
            preempted_by=str(data.get("preempted_by", "") or ""),
            prior_task_id=str(data.get("prior_task_id", "") or ""),
            prior_owner=str(data.get("prior_owner", "") or ""),
            last_position=_point(data.get("last_position")),
            last_fuel=max(0, _as_int(data.get("last_fuel", 0))),
            history=history,
        )

    def last_pair_event(self) -> str:
        """Most recent pair lifecycle event in the history ("" if none)."""
        for entry in reversed(self.history):
            event = str(entry.get("event", "") or "")
            if event in PAIR_EVENTS:
                return event
        return ""

    def task_record(self) -> dict:
        """Decision-log view of this intent (``Decision.task`` payload).

        Compact, always-present fields are what pattern probes group on
        (pair state, waypoint, mission/target); optional prior ids are only
        written when they exist.
        """
        record = {
            "task_id": self.task_id,
            "owner": self.owner,
            "status": self.status,
            "event": self.event,
            "mission": self.mission,
            "target_id": self.target_id,
            "target_kind": self.target_kind,
            "waypoint": _point_json(self.waypoint),
            "pair_role": self.pair_role,
            "pair_strikes": self.pair_strikes,
            "pending_split": self.pair_strikes > 0,
            "last_pair_event": self.last_pair_event(),
            "tow_id": self.tow_id,
            "deadline_turn": self.deadline_turn,
        }
        for name in (
            "prior_task_id",
            "prior_owner",
            "preempted_by",
            "pair_id",
            "assigned_role",
        ):
            value = getattr(self, name)
            if value:
                record[name] = value
        record["fuel_budget"] = self.fuel.task_record()
        return record


# ---------------------------------------------------------------------------
# One arbitration outcome
# ---------------------------------------------------------------------------
@dataclass
class TaskChoice:
    """The winning task of one ship and the ledger identity it got."""

    task: Any
    ship_id: int
    task_id: str
    owner: str
    event: str
    facts: TaskFacts
    losers: list = field(default_factory=list)

    def applied(self):
        """The task with ``task_id``/``owner`` filled in, when possible.

        ``ShipTask`` is frozen, so the ledger returns the identity next to
        the task; a caller that wants the fields on the task itself can use
        :func:`dataclasses.replace` (or this helper, which does it when the
        task is a dataclass with those fields).
        """
        if self.task is None:
            return None
        try:
            from dataclasses import replace

            return replace(
                self.task, task_id=self.task_id, owner=self.owner
            )
        except (TypeError, ValueError):
            return self.task


# ---------------------------------------------------------------------------
# Legacy books
# ---------------------------------------------------------------------------
def _book_entries(book) -> Mapping:
    """The per-ship mapping of a book object or its raw JSON dict."""
    if book is None:
        return {}
    entries = getattr(book, "entries", None)
    if isinstance(entries, Mapping):
        return entries
    if isinstance(book, Mapping):
        ships = book.get("ships")
        if isinstance(ships, Mapping):
            return ships
        return book
    return {}


def _legacy_book(legacy, source: str):
    if legacy is None:
        return None
    for name in LEGACY_ALIASES[source]:
        if isinstance(legacy, Mapping):
            if name in legacy and legacy[name] is not None:
                return legacy[name]
        else:
            value = getattr(legacy, name, None)
            if value is not None:
                return value
    return None


def _role_candidates(book, turn: int):
    for key, record in _book_entries(book).items():
        ship_id = _as_int(key)
        role = str(_fact(record, "role", "") or "")
        if ship_id <= 0 or not role:
            continue
        target = _as_int(_fact(record, "target_id", _fact(record, "target", 0)))
        since = max(0, _as_int(_fact(record, "since", turn), turn))
        prior = str(_fact(record, "prior", "") or "")
        flips = max(0, _as_int(_fact(record, "flips", 0)))
        reserved = bool(_fact(record, "reserved", False))
        fields = {
            "owner": role_owner(role),
            "role": role,
            "target_id": target,
            "target_kind": "planet" if target else "",
            "created_turn": since,
            "reason": f"migrated role {role}",
        }
        origin = {
            "role": role,
            "target": target,
            "since": since,
            "prior": prior,
            "flips": flips,
            "reserved": reserved,
        }
        yield ship_id, fields, origin


def _parking_candidates(book, turn: int):
    for key, record in _book_entries(book).items():
        ship_id = _as_int(key)
        if ship_id <= 0:
            continue
        task_key = str(_fact(record, "key", "") or "")
        turns = max(0, _as_int(_fact(record, "turns", 0)))
        rotations = max(0, _as_int(_fact(record, "rotations", 0)))
        since = max(0, _as_int(_fact(record, "since", turn), turn))
        pin_role = str(_fact(record, "pin_role", "") or "")
        pin_mission = _as_int(_fact(record, "pin_mission", 0))
        pin_target = _as_int(_fact(record, "pin_target", 0))
        pin_waypoint = _point(_fact(record, "pin_waypoint", None))
        pin_until = max(0, _as_int(_fact(record, "pin_until", 0)))
        pin_reason = str(_fact(record, "pin_reason", "") or "")
        avoid_points = _fact(record, "avoid_points", []) or []
        fields = {
            "owner": "parking",
            "role": pin_role or "garrison",
            "mission": pin_mission,
            "target_id": pin_target,
            "target_kind": "planet" if pin_target else "",
            "waypoint": pin_waypoint,
            "deadline_turn": pin_until,
            "attempts": turns,
            "created_turn": since,
            "reason": f"migrated parking {task_key}".strip(),
        }
        origin = {
            "key": task_key,
            "turns": turns,
            "rotations": rotations,
            "since": since,
            "pin_until": pin_until,
            "pin_reason": pin_reason,
            "avoid_points": list(avoid_points)[-6:],
        }
        yield ship_id, fields, origin


def _waypoint_candidates(book, turn: int):
    for key, record in _book_entries(book).items():
        ship_id = _as_int(key)
        if ship_id <= 0:
            continue
        last = str(_fact(record, "last", "") or "")
        prior = str(_fact(record, "prior", "") or "")
        hold_key = str(_fact(record, "hold_key", "") or "")
        hold_mission = _as_int(_fact(record, "hold_mission", 0))
        hold_target = _as_int(_fact(record, "hold_target", 0))
        hold_position = _point(_fact(record, "hold_position", None))
        hold_until = max(0, _as_int(_fact(record, "hold_until", 0)))
        hold_role = str(_fact(record, "hold_role", "") or "")
        hold_since = max(0, _as_int(_fact(record, "hold_since", turn), turn))
        held_turns = max(0, _as_int(_fact(record, "held_turns", 0)))
        strikes = max(0, _as_int(_fact(record, "strikes", 0)))
        banned = _fact(record, "banned", {}) or {}
        exhausted = _fact(record, "exhausted", []) or []
        fields = {
            "owner": "defense",
            "role": hold_role or "defender",
            "mission": hold_mission,
            "target_id": hold_target,
            "target_kind": "planet" if hold_target else "",
            "waypoint": hold_position or _parse_point_key(last),
            "deadline_turn": hold_until,
            "attempts": held_turns,
            "created_turn": hold_since,
            "reason": f"migrated waypoints {hold_key}".strip(),
        }
        origin = {
            "last": last,
            "prior": prior,
            "hold_key": hold_key,
            "hold_until": hold_until,
            "strikes": strikes,
            "banned": len(banned),
            "exhausted": sorted(str(item) for item in exhausted),
        }
        yield ship_id, fields, origin


def _fuel_wait_candidates(book, turn: int):
    waits = _fact(book, "waits", {}) or {}
    sources = _fact(book, "sources", {}) or {}
    if not isinstance(waits, Mapping):
        return
    for key, value in waits.items():
        ship_id = _as_int(key)
        if isinstance(value, Mapping):
            turns = max(0, _as_int(value.get("turns", 0)))
            inline_planet = _as_int(value.get("planet", 0))
        else:
            turns = max(0, _as_int(value))
            inline_planet = 0
        if ship_id <= 0 or turns <= 0:
            continue
        planet = inline_planet or _as_int(
            sources.get(key, sources.get(ship_id, 0))
            if isinstance(sources, Mapping)
            else 0
        )
        fields = {
            "owner": "logistics",
            "role": "logistics",
            "target_id": planet,
            "target_kind": "planet" if planet else "",
            "attempts": turns,
            "reason": "migrated fuel wait",
        }
        origin = {"waits": turns, "source": planet}
        yield ship_id, fields, origin


def _fuel_pair_candidates(book, turn: int):
    tankers = _fact(book, "tankers", {}) or {}
    homes = _fact(book, "tanker_home", {}) or {}
    since_map = _fact(book, "tanker_since", {}) or {}
    stall_map = _fact(book, "pair_stall", {}) or {}
    distance_map = _fact(book, "pair_distance", {}) or {}
    if not isinstance(tankers, Mapping):
        return
    for key, value in tankers.items():
        tanker_id = _as_int(key)
        if isinstance(value, Mapping):
            target_id = _as_int(value.get("target", 0))
            home = _as_int(value.get("home", 0))
            since = max(0, _as_int(value.get("since", turn), turn))
            stall = max(0, _as_int(value.get("stall", 0)))
            distance = value.get("distance", 0)
        else:
            target_id = _as_int(value)
            home = 0
            since = turn
            stall = 0
            distance = 0
        if tanker_id <= 0 or target_id <= 0:
            continue
        if not home and isinstance(homes, Mapping):
            home = _as_int(homes.get(key, 0))
        if since == turn and isinstance(since_map, Mapping):
            since = max(0, _as_int(since_map.get(key, turn), turn))
        if not stall and isinstance(stall_map, Mapping):
            stall = max(0, _as_int(stall_map.get(key, 0)))
        if not distance and isinstance(distance_map, Mapping):
            distance = distance_map.get(key, 0)
        pair_id = pair_id_for(since or turn, tanker_id, target_id)
        common = {
            "mission": 11,
            "target_kind": "ship",
            "pair_id": pair_id,
            "created_turn": since or turn,
            "attempts": stall,
        }
        origin = {
            "tanker": tanker_id,
            "target": target_id,
            "home": home,
            "since": since,
            "distance": distance,
            "stall": stall,
        }
        yield (
            tanker_id,
            {
                **common,
                "owner": "tanker",
                "role": "logistics",
                "target_id": target_id,
                "pair_role": "giver",
                "reason": f"migrated tanker pair #{target_id}",
            },
            origin,
        )
        yield (
            target_id,
            {
                **common,
                "owner": "logistics",
                "role": "logistics",
                "target_id": tanker_id,
                "pair_role": "receiver",
                "reason": f"migrated tanker pair #{tanker_id}",
            },
            origin,
        )


#: Migration passes in increasing priority (the last one wins a conflict).
_LEGACY_PASSES = (
    ("scouts", lambda book, turn: _scout_candidates(book, turn)),
    ("fuel", lambda book, turn: _fuel_wait_candidates(book, turn)),
    ("waypoints", lambda book, turn: _waypoint_candidates(book, turn)),
    ("parking", lambda book, turn: _parking_candidates(book, turn)),
    ("roles", lambda book, turn: _role_candidates(book, turn)),
    ("fuel", lambda book, turn: _fuel_pair_candidates(book, turn)),
)


def _scout_candidates(book, turn: int):
    for key, record in _book_entries(book).items():
        ship_id = _as_int(key)
        if ship_id <= 0:
            continue
        target = _as_int(_fact(record, "target_id", _fact(record, "target", 0)))
        mode = str(_fact(record, "mode", "scout") or "scout")
        since = max(0, _as_int(_fact(record, "since", turn), turn))
        turns = max(0, _as_int(_fact(record, "turns", 0)))
        fields = {
            "owner": "scout",
            "role": "scout",
            "target_id": target,
            "target_kind": "planet" if target else "",
            "attempts": turns,
            "created_turn": since,
            "reason": f"migrated scout {mode}".strip(),
        }
        origin = {"target": target, "mode": mode, "since": since, "turns": turns}
        yield ship_id, fields, origin


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------
@dataclass
class TaskLedger:
    """Persistent intent of every ship plus the arbitration rules.

    Only the fields above ``path`` are written; the ``_`` fields are memory
    of the current turn (the task chosen by ``_dedupe_tasks``, role
    assignments, ...).  ``mode``/``hold_grace``/``pair_grace`` mirror the
    ``MilitarySettings`` knobs and are not persisted either.
    """

    version: int = VERSION
    turn: int = 0
    race: int = 0
    game_key: str = ""
    next_seq: int = 0
    ships: dict[int, ShipIntent] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    path: Path | None = None
    #: Books that were not part of the migration (always routes/phase in
    #: the first increment, plus any source the caller did not provide).
    legacy_missing: list[str] = field(default_factory=list)
    #: Turns in a row without owned ships; at three the file is compacted.
    empty_turns: int = 0
    # -- memory only, never saved --------------------------------------
    #: Rollout mode of the reconcile gate (mirrors MilitarySettings).
    #: Defaults to the safe ``off``: creating a ledger directly must not
    #: silently enable shadow behaviour.
    mode: str = "off"
    hold_grace: int = 3
    pair_grace: int = 2
    #: Turns a released/written-off intent is kept as a tombstone so the next
    #: claim can carry ``prior_task_id``/``prior_owner``.
    release_grace: int = 3
    _baseline: dict[int, Any] = field(
        default_factory=dict, repr=False, compare=False
    )
    _assignments: dict[int, str] = field(
        default_factory=dict, repr=False, compare=False
    )
    _live_ships: set[int] | None = field(
        default=None, repr=False, compare=False
    )
    _last_prune_turn: int = field(default=-1, repr=False, compare=False)
    _last_choices: list[TaskChoice] = field(
        default_factory=list, repr=False, compare=False
    )
    _violations: list[dict] = field(
        default_factory=list, repr=False, compare=False
    )
    _pair_grace_seen: dict[str, int] = field(
        default_factory=dict, repr=False, compare=False
    )

    # -- persistence ----------------------------------------------------
    @classmethod
    def load(
        cls,
        path: str | Path | None,
        *,
        game_key: str = "",
        turn: int | None = None,
        race: int | None = None,
        version: int = VERSION,
    ) -> "TaskLedger":
        """Read the ledger, falling back to ``.bak`` and then to empty.

        ``game_key``/``turn``/``race`` are optional checks: a ledger of
        another game, or one from the future (``turn`` went backwards in the
        same directory), is reset instead of being trusted.
        """
        if path is None:
            return cls()
        path = Path(path)
        for candidate in (path, path.with_name(path.name + ".bak")):
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if _as_int(data.get("version", 0)) != version:
                continue
            ledger = cls.from_json(data, path=path, version=version)
            if race is not None and ledger.race <= 0:
                ledger.race = _as_int(race)
            ledger.check_game(game_key, turn)
            return ledger
        return cls(path=path, race=_as_int(race) if race is not None else 0)

    @classmethod
    def from_json(
        cls, data, *, path: Path | None = None, version: int = VERSION
    ) -> "TaskLedger":
        """Tolerant reader: junk entries are dropped, never raised."""
        ledger = cls(path=path)
        if not isinstance(data, Mapping):
            return ledger
        if _as_int(data.get("version", 0)) != version:
            return ledger
        ledger.version = version
        ledger.turn = max(0, _as_int(data.get("turn", 0)))
        ledger.race = _as_int(data.get("race", 0))
        ledger.game_key = str(data.get("game_key", "") or "")
        ledger.next_seq = max(0, _as_int(data.get("next_seq", 0)))
        raw_ships = data.get("ships")
        if isinstance(raw_ships, Mapping):
            for key, item in raw_ships.items():
                ship_id = _as_int(key)
                if ship_id <= 0 or not isinstance(item, Mapping):
                    continue
                intent = ShipIntent.from_json(ship_id, item)
                if intent is not None:
                    ledger.ships[ship_id] = intent
        raw_events = data.get("events")
        if isinstance(raw_events, list):
            for item in raw_events:
                if not isinstance(item, Mapping):
                    continue
                event = str(item.get("event", "") or "")
                if event not in EVENTS:
                    continue
                ledger.events.append(
                    {str(key): _json_value(value) for key, value in item.items()}
                )
        if len(ledger.events) > EVENT_LIMIT:
            del ledger.events[: len(ledger.events) - EVENT_LIMIT]
        raw_missing = data.get("legacy_missing")
        if isinstance(raw_missing, list):
            ledger.legacy_missing = [
                str(item) for item in raw_missing if item
            ]
        ledger.empty_turns = max(0, _as_int(data.get("empty_turns", 0)))
        ledger._repair_ships()
        return ledger

    def to_json(self) -> dict:
        data = {
            "version": VERSION,
            "turn": self.turn,
            "race": self.race,
            "game_key": self.game_key,
            "next_seq": self.next_seq,
            "ships": {
                str(ship_id): intent.to_json()
                for ship_id, intent in sorted(self.ships.items())
            },
            "events": [dict(entry) for entry in self.events],
        }
        if self.legacy_missing:
            data["legacy_missing"] = list(self.legacy_missing)
        if self.empty_turns:
            data["empty_turns"] = self.empty_turns
        return data

    def dumps(self) -> str:
        """Deterministic compact JSON (no timestamp, no random value)."""
        return (
            json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))
            + "\n"
        )

    def save(self, path: str | Path | None = None) -> Path | None:
        """Atomically write the ledger (the previous file becomes ``.bak``)."""
        destination = Path(path) if path is not None else self.path
        if destination is None:
            return None
        destination.parent.mkdir(parents=True, exist_ok=True)
        backup = destination.with_name(destination.name + ".bak")
        if destination.exists():
            try:
                os.replace(destination, backup)
            except OSError:
                pass
        temporary = destination.with_name(destination.name + ".tmp")
        temporary.write_text(self.dumps(), encoding="utf-8")
        os.replace(temporary, destination)
        self.path = destination
        return destination

    def _repair_ships(self) -> None:
        """Fill missing task ids, break duplicates and fix ``next_seq``.

        A duplicate id is a real reuse (two intents of different ships own
        the same segment): the later ship gets a fresh id and the repair is
        written to the event ring instead of being silent.
        """
        seen: dict[str, int] = {}
        highest = 0
        for ship_id in sorted(self.ships):
            intent = self.ships[ship_id]
            intent.ship_id = ship_id
            if not intent.task_id:
                intent.task_id = self._new_task_id(
                    ship_id, intent.updated_turn
                )
            elif intent.task_id in seen:
                requested = intent.task_id
                used_by = seen[requested]
                intent.task_id = self._new_task_id(
                    ship_id, intent.updated_turn
                )
                self._record_event(
                    intent.updated_turn,
                    ship_id,
                    "task_id_reuse",
                    requested=requested,
                    used_by=used_by,
                    repaired=intent.task_id,
                )
            seen[intent.task_id] = ship_id
            seq = _task_seq(intent.task_id)
            if seq > highest:
                highest = seq
        if highest >= self.next_seq:
            self.next_seq = highest + 1

    # -- game identity / reset -----------------------------------------
    def check_game(self, game_key: str = "", turn: int | None = None) -> bool:
        """Reset on another game or a turn that went backwards; True if reset."""
        reset = False
        if self.game_key and game_key and self.game_key != game_key:
            reset = True
        if turn is not None and self.turn and _as_int(turn) < self.turn:
            reset = True
        if reset:
            self.reset(
                turn=_as_int(turn) if turn is not None else 0,
                game_key=game_key,
            )
            return True
        if game_key:
            self.game_key = game_key
        if turn is not None and _as_int(turn) > self.turn:
            self.turn = _as_int(turn)
        return False

    def reset(
        self,
        *,
        turn: int = 0,
        race: int | None = None,
        game_key: str = "",
    ) -> None:
        """Drop all state (new game in the same directory)."""
        self.turn = max(0, _as_int(turn))
        if race is not None:
            self.race = _as_int(race)
        self.game_key = str(game_key or "")
        self.next_seq = 0
        self.ships.clear()
        self.events.clear()
        self.legacy_missing = []
        self.empty_turns = 0
        self.clear_baseline()
        self._assignments.clear()
        self._live_ships = None
        self._last_prune_turn = -1
        self._last_choices.clear()
        self._violations.clear()
        self._pair_grace_seen.clear()

    # -- per-turn entry -------------------------------------------------
    def begin_turn(
        self,
        world_facts=None,
        assignments=None,
        turn: int | None = None,
        *,
        game_key: str = "",
    ) -> dict:
        """Start a turn: reset check, assignments, prune of vanished ships.

        *world_facts* may be a :class:`vgap_bot.world.World`, a mapping with
        ``turn``/``game_key``/``ships`` or ``None``.  *assignments* is the
        ``ship_id -> RoleAssignment`` mapping of ``allocate_roles``.
        """
        if turn is None:
            turn = _fact(world_facts, "turn", self.turn)
        turn = max(0, _as_int(turn, self.turn))
        if self.race <= 0:
            self.race = _as_int(_fact(world_facts, "player", 0))
        key = game_key or str(_fact(world_facts, "game_key", "") or "")
        if not key:
            key = game_key_for(world_facts, self.race or None)
        was_reset = self.check_game(key, turn)
        self.turn = turn
        self.clear_baseline()
        self._last_choices.clear()
        self._assignments.clear()
        if isinstance(assignments, Mapping):
            items = assignments.items()
        else:
            items = (
                (_fact(item, "ship_id", 0), item)
                for item in (assignments or ())
            )
        for ship_id, assignment in items:
            ship_id = _as_int(ship_id)
            if ship_id <= 0:
                continue
            role = str(_fact(assignment, "role", "") or "")
            self._assignments[ship_id] = role
            intent = self.ships.get(ship_id)
            if intent is not None and role:
                intent.assigned_role = role
        ship_ids = _ship_ids(world_facts)
        if ship_ids is not None:
            self.prune(ship_ids, turn=turn)
        return {
            "turn": turn,
            "reset": was_reset,
            "ships": len(self.ships),
            "assignments": len(self._assignments),
        }

    def prune(self, ships=None, turn: int | None = None) -> list[int]:
        """Release ships that vanished; drop a release after its grace.

        Tracked ships that are no longer in the RST get ``event="released"``
        and stay :attr:`release_grace` turns as a tombstone (so the next
        claim can carry ``prior_task_id``/``prior_owner`` instead of
        starting from nothing), then are removed.  With no ships for
        :data:`COMPACT_AFTER_EMPTY_TURNS` turns in a row the event ring is
        compacted too.
        """
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        if ships is not None:
            ids = _ship_ids(ships)
            if ids is not None:
                self._live_ships = set(ids)
        ids = self._live_ships
        if ids is None:
            return []
        removed: list[int] = []
        for ship_id in sorted(self.ships):
            intent = self.ships[ship_id]
            if intent.status in (
                "released",
                "written_off",
            ) and turn > intent.updated_turn + self.release_grace:
                removed.append(ship_id)
                del self.ships[ship_id]
                continue
            if ship_id in ids:
                continue
            if intent.status not in ("released", "written_off"):
                intent.status = "released"
                intent.event = "released"
                intent.updated_turn = turn
                intent.push_history({"turn": turn, "event": "released"})
                self._record_event(turn, ship_id, "released", task_id=intent.task_id)
        if not ids:
            if turn != self._last_prune_turn:
                self._last_prune_turn = turn
                self.empty_turns += 1
            if self.empty_turns >= COMPACT_AFTER_EMPTY_TURNS:
                self.events.clear()
                self.empty_turns = 0
        else:
            self.empty_turns = 0
        return removed

    # -- ids ------------------------------------------------------------
    def _new_task_id(self, ship_id: int, turn: int) -> str:
        if self.next_seq < 1:
            self.next_seq = 1
        sequence = self.next_seq
        self.next_seq += 1
        return f"T{_as_int(turn)}-{_as_int(ship_id)}-{sequence:04d}"

    # -- events ---------------------------------------------------------
    def _record_event(self, turn: int, ship_id: int, event: str, **extra) -> dict | None:
        if event not in EVENTS:
            return None
        entry = {"turn": _as_int(turn), "ship": _as_int(ship_id), "event": event}
        for key in sorted(extra):
            value = extra[key]
            if value is None or value == "":
                continue
            entry[str(key)] = _json_value(value)
        self.events.append(entry)
        if len(self.events) > EVENT_LIMIT:
            del self.events[: len(self.events) - EVENT_LIMIT]
        return entry

    def recent_events(self, ship_id: int | None = None, limit: int = 20) -> list[dict]:
        """Newest events first, optionally only for one ship."""
        items = [
            entry
            for entry in self.events
            if ship_id is None or entry.get("ship") == ship_id
        ]
        return list(reversed(items[-max(0, limit):] if limit else items))

    # -- baseline (memory of the deduped task) ---------------------------
    def set_baseline(self, ship_id: int, task) -> None:
        """Remember *task* as the deduped baseline of *ship_id*.

        ``reconcile`` compares the post-pass list against this task; it is
        memory only and never written to disk.  ``choose`` calls it for its
        winners, a caller that arbitrates itself can call it directly
        instead of mutating ``_baseline``.
        """
        ship_id = _as_int(ship_id)
        if ship_id <= 0:
            return
        self._baseline[ship_id] = task

    def baseline(self, ship_id: int):
        """The remembered baseline task of *ship_id*, or ``None``."""
        return self._baseline.get(_as_int(ship_id))

    def baseline_tasks(self) -> dict[int, Any]:
        """Copy of the per-ship baseline mapping."""
        return dict(self._baseline)

    def clear_baseline(self) -> None:
        """Forget every baseline task (start of a turn or after reconcile)."""
        self._baseline.clear()

    # -- facts ----------------------------------------------------------
    def _facts(self, task, facts_of=None) -> TaskFacts:
        raw = facts_of(task) if facts_of is not None else task
        facts = TaskFacts.from_task(raw)
        if facts.ship_id <= 0:
            facts.ship_id = _as_int(getattr(task, "ship_id", 0))
        if not facts.owner:
            facts.owner = _as_int_owner(task)
        if not facts.role:
            facts.role = str(getattr(task, "role", "") or "")
        return facts

    def _facts_of_task(self, task, facts_of=None) -> TaskFacts:
        return self._facts(task, facts_of)

    @staticmethod
    def _owner(facts: TaskFacts, task, prior: ShipIntent | None) -> str:
        owner = facts.owner or _as_int_owner(task)
        if not owner and prior is not None:
            owner = prior.owner
        return owner

    @staticmethod
    def _deliberate(task, facts: TaskFacts) -> bool:
        """Default "is this a real task" rule (spec 3.3).

        A stationary task that merely names a mission and a target is *not*
        deliberate: that rule made a baseline hold win over real work.  The
        military planner passes its own ``task_is_deliberate`` when it has
        more context (a justified hold, colonize/special missions).
        """
        if facts.deliberate is not None:
            return bool(facts.deliberate)
        if facts.speed > 0 or facts.waypoint is not None:
            return True
        if facts.is_pair or facts.tow_id:
            return True
        if getattr(task, "logistics", False):
            return True
        for name in ("load", "planet_load", "unload"):
            if getattr(task, name, None):
                return True
        role = (facts.role or "").lower()
        if any(
            word in role
            for word in (
                "colon",
                "hiss",
                "combat",
                "intercept",
                "attack",
                "special",
            )
        ):
            return True
        return False

    # -- arbitration ----------------------------------------------------
    def choose(
        self,
        tasks: Sequence,
        *,
        facts_of: Callable | None = None,
        owner_of: Callable | None = None,
        rank_of: Callable | None = None,
        deliberate_of: Callable | None = None,
        turn: int | None = None,
        claim: bool = True,
    ) -> list[TaskChoice]:
        """Group *tasks* by ship and let the best one win (spec 3.3).

        The key is ``(deliberate, owner_priority, rank, matches_prior,
        index)``: a real task beats a fallback one, the owner table beats the
        command rank, continuity beats a fresh identity and the last task
        wins a full tie (the old "last planner wins" behaviour).  The winner
        goes through :meth:`claim`, which assigns the stable ``task_id``.
        """
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        groups: dict[
            int, list[tuple[int, Any, TaskFacts, str, int, bool, bool]]
        ] = {}
        order: list[int] = []
        for index, task in enumerate(tasks):
            facts = self._facts(task, facts_of)
            ship_id = facts.ship_id or _as_int(getattr(task, "ship_id", 0))
            if ship_id <= 0:
                continue
            facts.ship_id = ship_id
            prior = self.ships.get(ship_id)
            owner = facts.owner
            if not owner and owner_of is not None:
                owner = str(owner_of(task) or "")
            if not owner:
                owner = _as_int_owner(task)
            if not owner and prior is not None:
                owner = prior.owner
            rank = facts.rank
            if not rank and rank_of is not None:
                rank = _as_int(rank_of(task))
            deliberate = self._deliberate(task, facts)
            if deliberate_of is not None:
                deliberate = bool(deliberate_of(task))
            continuity = False
            if prior is not None:
                probe_pair = facts.pair_id or prior.pair_id
                continuity = prior.identity() == (
                    owner,
                    facts.mission,
                    facts.target_id,
                    probe_pair,
                    facts.tow_id,
                )
            if ship_id not in groups:
                groups[ship_id] = []
                order.append(ship_id)
            groups[ship_id].append(
                (index, task, facts, owner, rank, bool(deliberate), continuity)
            )
        choices: list[TaskChoice] = []
        for ship_id in order:
            candidates = groups[ship_id]
            winner = max(
                candidates,
                key=lambda item: (
                    item[5],  # deliberate
                    owner_priority(item[3]),
                    item[4],  # rank
                    item[6],  # matches_prior
                    item[0],  # index: last wins a full tie
                ),
            )
            losers = [item[1] for item in candidates if item is not winner]
            facts = winner[2]
            facts.owner = winner[3]
            if claim:
                choice = self.claim(
                    winner[1],
                    losers,
                    facts=facts,
                    turn=turn,
                )
            else:
                choice = TaskChoice(
                    task=winner[1],
                    ship_id=ship_id,
                    task_id="",
                    owner=winner[3],
                    event="",
                    facts=facts,
                    losers=losers,
                )
            self.set_baseline(ship_id, winner[1])
            choices.append(choice)
        self._last_choices = choices
        return choices

    def choose_tasks(self, tasks: Sequence, **kwargs) -> list:
        """Convenience: the winners with ``task_id``/``owner`` applied."""
        return [choice.applied() for choice in self.choose(tasks, **kwargs)]

    def claim(
        self,
        task,
        losers: Sequence = (),
        *,
        facts: TaskFacts | None = None,
        turn: int | None = None,
        reason: str = "",
    ) -> TaskChoice:
        """Give *task* its stable identity and update the ship intent.

        Same ``(owner, mission, target_id, pair_id, tow_id)`` as the prior
        intent keeps the ``task_id`` (event ``leg_advanced`` when only the
        waypoint moved); anything else starts a new segment with
        ``event="preempted"`` and the prior ids recorded.  Losers of the
        arbitration are written to the event ring as ``contended``.
        """
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        facts = facts if facts is not None else self._facts(task)
        ship_id = facts.ship_id or _as_int(getattr(task, "ship_id", 0))
        if ship_id <= 0:
            return TaskChoice(task, 0, "", "", "", facts, list(losers))
        prior = self.ships.get(ship_id)
        owner = self._owner(facts, task, prior)
        mission = facts.mission
        target = facts.target_id
        tow_id = facts.tow_id or (prior.tow_id if prior is not None else 0)
        continuation_pair = facts.pair_id or (
            prior.pair_id if prior is not None else ""
        )
        identity = (owner, mission, target, continuation_pair, tow_id)
        same = prior is not None and prior.identity() == identity
        pair_changed = bool(
            prior is not None
            and prior.pair_id
            and not same
            and prior.status != "released"
            and (
                (facts.pair_id and facts.pair_id != prior.pair_id)
                or (
                    not facts.pair_id
                    and (
                        mission != prior.mission
                        or target != prior.target_id
                        or tow_id != prior.tow_id
                    )
                )
            )
        )
        if pair_changed:
            # A half pair is never left running: preempting one side
            # cancels the other one too (I5).
            self.cancel_pair(
                prior.pair_id,
                turn=turn,
                event="pair_split",
                reason="pair split by preemption",
            )
        if prior is None:
            task_id = self._new_task_id(ship_id, turn)
            event = "assigned"
            created = turn
            status = "active"
            prior_task_id = ""
            prior_owner = ""
            preempted_by = ""
        elif same:
            task_id = prior.task_id
            event = ""
            if facts.waypoint != prior.waypoint and facts.waypoint is not None:
                event = "leg_advanced"
            created = prior.created_turn
            status = prior.status if prior.status in ("active", "blocked") else "active"
            prior_task_id = prior.prior_task_id
            prior_owner = prior.prior_owner
            preempted_by = prior.preempted_by
        else:
            task_id = self._new_task_id(ship_id, turn)
            event = "preempted"
            created = turn
            status = "active"
            prior_task_id = prior.task_id
            prior_owner = prior.owner
            preempted_by = task_id
        intent = prior if prior is not None else ShipIntent(ship_id=ship_id)
        position = facts.position
        if position is None:
            position = prior.last_position if prior is not None else None
        fuel_now = (
            facts.fuel.on_board
            if facts.fuel is not None
            else (prior.last_fuel if prior is not None else 0)
        )
        if prior is None or not same:
            attempts = 0
        elif prior.updated_turn == turn:
            attempts = prior.attempts
        elif (
            position == prior.last_position
            and fuel_now == prior.last_fuel
            and target == prior.target_id
            and facts.waypoint == prior.waypoint
        ):
            attempts = prior.attempts + 1
        else:
            attempts = 0
        intent.task_id = task_id
        intent.ship_id = ship_id
        intent.owner = owner
        intent.role = facts.role or (prior.role if same else "")
        intent.assigned_role = (
            facts.assigned_role
            or self._assignments.get(ship_id, "")
            or (prior.assigned_role if same else "")
        )
        intent.mission = mission
        intent.target_id = target
        intent.target_kind = facts.target_kind or (
            prior.target_kind if same else ""
        )
        intent.waypoint = facts.waypoint
        intent.status = status
        intent.event = event
        intent.created_turn = created
        intent.updated_turn = turn
        new_pair_id = facts.pair_id if pair_changed else continuation_pair
        prior_deadline = prior.deadline_turn if prior is not None else 0
        same_pair = bool(
            prior is not None
            and prior.pair_id
            and new_pair_id == prior.pair_id
            and not pair_changed
        )
        if facts.deadline_turn:
            intent.deadline_turn = (
                prior_deadline or facts.deadline_turn
                if same_pair
                else facts.deadline_turn
            )
        elif same_pair:
            # The pair continues: keep its deadline instead of restarting
            # the expiry clock every turn.
            intent.deadline_turn = prior_deadline
        elif new_pair_id and new_pair_id != (
            prior.pair_id if prior is not None else ""
        ):
            # A new pair gets one finite first deadline.
            intent.deadline_turn = turn + self.hold_grace
        elif not same:
            intent.deadline_turn = 0
        intent.attempts = attempts
        intent.pair_id = new_pair_id
        pair_role = facts.pair_role
        if not pair_role and facts.fuel_give is not None:
            pair_role = "giver"
        elif not pair_role and facts.fuel_target is not None:
            pair_role = "receiver"
        intent.pair_role = pair_role or (
            prior.pair_role if prior is not None and not pair_changed else ""
        )
        intent.tow_id = tow_id
        if facts.fuel is not None:
            intent.fuel = facts.fuel
        elif not same:
            intent.fuel = FuelBudget()
        intent.reason = (
            facts.reason
            or reason
            or (prior.reason if same and prior is not None else "")
        )
        intent.preempted_by = preempted_by
        intent.prior_task_id = prior_task_id
        intent.prior_owner = prior_owner
        intent.last_position = position
        intent.last_fuel = fuel_now
        if event:
            entry = {
                "turn": turn,
                "event": event,
                "owner": owner,
                "task_id": task_id,
            }
            if mission:
                entry["mission"] = mission
            if target:
                entry["target"] = target
            if facts.waypoint is not None:
                entry["waypoint"] = facts.waypoint
            if facts.speed:
                entry["speed"] = facts.speed
            if event == "preempted" and prior is not None:
                entry["prior_task_id"] = prior.task_id
                entry["prior_owner"] = prior.owner
            if event == "leg_advanced" and prior is not None:
                entry["prior_waypoint"] = prior.waypoint
            intent.push_history(entry)
            self._record_event(
                turn, ship_id, event, task_id=task_id, owner=owner
            )
        for loser in losers:
            loser_facts = self._facts(loser)
            loser_owner = loser_facts.owner or _as_int_owner(loser)
            self._record_event(
                turn,
                ship_id,
                "contended",
                owner=loser_owner,
                priority=owner_priority(loser_owner),
                reason=_short_reason(loser_facts.reason),
                winner=task_id,
            )
        self.ships[ship_id] = intent
        return TaskChoice(
            task=task,
            ship_id=ship_id,
            task_id=task_id,
            owner=owner,
            event=event,
            facts=facts,
            losers=list(losers),
        )

    # -- reconcile ------------------------------------------------------
    def reconcile(
        self,
        world,
        tasks: Sequence,
        *,
        facts_of: Callable | None = None,
        resolve: Callable | None = None,
        turn: int | None = None,
        mode: str | None = None,
        hold_is_justified: Callable | None = None,
        target_exists: Callable | None = None,
        event_of: Callable | None = None,
    ) -> list:
        """Check the post-pass task list against the baseline (spec 3.4).

        ``shadow`` only records events and returns the input untouched;
        ``enforce`` also returns corrected tasks (restored baseline,
        resolved stall or cancelled pair).  The ledger never mutates the
        task objects themselves.
        """
        mode = self.mode if mode is None else mode
        if mode not in TASK_MODES:
            mode = "shadow"
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        task_list = list(tasks)
        self._violations = []
        if mode == "off":
            return task_list
        by_ship: dict[int, list] = {}
        order: list[int] = []
        for task in task_list:
            ship_id = _as_int(getattr(task, "ship_id", 0))
            if ship_id <= 0:
                continue
            if ship_id not in by_ship:
                order.append(ship_id)
                by_ship[ship_id] = []
            by_ship[ship_id].append(task)
        # I1: one task per ship.  Shadow keeps every task; enforce keeps
        # only the best one and writes the duplicate event.
        for ship_id in order:
            group = by_ship[ship_id]
            if len(group) < 2:
                continue
            winner = self._best_task(group, facts_of)
            self._violation(
                "I1", ship_id, "duplicate_task", f"{len(group)} tasks",
                turn=turn,
            )
            self._record_event(turn, ship_id, "duplicate_task", count=len(group))
            if mode == "enforce":
                by_ship[ship_id] = [winner]
        chosen: dict[int, Any] = {}
        # Pair halves are checked on the final list itself (pair_id and/or
        # the 0x0B fuel_give/fuel_target fields), not only on the intent.
        pair_groups = self._pair_groups(by_ship, facts_of)
        split_by_ship: dict[int, str] = {}
        split_strikes: dict[str, int] = {}
        for key, entry in pair_groups.items():
            if entry["complete"]:
                self._pair_restored(entry, turn)
                continue
            split_strikes[key] = self._pair_grace_exceeded(entry, turn)
            for other_id in entry["ships"]:
                split_by_ship[other_id] = key
        reported_pairs: set[str] = set()
        cancelled_ships: set[int] = set()
        targets = list(order) + sorted(
            set(self.baseline_tasks()) - set(order)
        )
        for ship_id in targets:
            if ship_id in cancelled_ships:
                continue
            group = by_ship.get(ship_id) or []
            final = self._best_task(group, facts_of) if group else None
            base = self.baseline(ship_id)
            intent = self.ships.get(ship_id)
            if intent is not None and intent.status in (
                "released",
                "written_off",
            ):
                # A cancelled pair (or an economy release) is not revived
                # by another pass in the same turn.
                continue
            split_key = split_by_ship.get(ship_id)
            if split_key:
                entry = pair_groups[split_key]
                if split_key not in reported_pairs:
                    reported_pairs.add(split_key)
                    self._violation(
                        "I5", ship_id, "pair_split", split_key, turn=turn
                    )
                    self._record_event(
                        turn,
                        ship_id,
                        "pair_split",
                        pair_id=entry["pair_id"],
                        ships=sorted(entry["ships"]),
                    )
                if mode == "enforce" and (
                    split_strikes.get(split_key, 0) >= self.pair_grace
                ):
                    self._cancel_pair_entry(
                        entry,
                        turn,
                        chosen,
                        cancelled_ships,
                        event="pair_cancelled",
                    )
                    continue
                if intent is not None and final is not None:
                    final = self._accept(
                        intent,
                        final,
                        self._facts_of_task(final, facts_of),
                        turn,
                        "pair_split",
                        deadline=intent.deadline_turn
                        or turn + self.pair_grace,
                    )
                    final_id = str(getattr(final, "task_id", "") or "")
                    if final_id and final_id != intent.task_id:
                        final = _with_identity(
                            final, intent.task_id, intent.owner
                        )
                    chosen[ship_id] = final
                for other_id in sorted(entry["ships"]):
                    if other_id == ship_id:
                        continue
                    other = self.ships.get(other_id)
                    if other is None or other.status in (
                        "released",
                        "written_off",
                    ):
                        continue
                    self.mark(
                        other_id,
                        "pair_split",
                        deadline_turn=other.deadline_turn
                        or turn + self.pair_grace,
                        turn=turn,
                    )
                continue
            if final is None:
                if base is None:
                    continue
                base_facts = self._facts_of_task(base, facts_of)
                if not self._ship_alive(world, ship_id):
                    self._record_event(turn, ship_id, "released")
                    if intent is not None:
                        intent.status = "released"
                        intent.event = "released"
                        intent.updated_turn = turn
                        intent.push_history({"turn": turn, "event": "released"})
                    continue
                if base_facts.is_pair:
                    pair_entry = next(
                        (
                            entry
                            for entry in pair_groups.values()
                            if ship_id in entry["ships"]
                        ),
                        None,
                    )
                    if pair_entry is not None and pair_entry["complete"]:
                        # The other half is only waiting/in flight.
                        continue
                    # A missing half is never restored alone.
                    if mode != "enforce":
                        self._record_event(
                            turn,
                            ship_id,
                            "pair_split",
                            pair_id=base_facts.pair_id,
                        )
                    elif base_facts.pair_id:
                        self.cancel_pair(
                            base_facts.pair_id,
                            turn=turn,
                            event="pair_split",
                        )
                    elif intent is not None:
                        self.release(
                            ship_id,
                            turn=turn,
                            event="pair_split",
                            reason="pair half dropped",
                        )
                    continue
                self._violation(
                    "I1",
                    ship_id,
                    "dropped",
                    "baseline task disappeared",
                    turn=turn,
                )
                self._record_event(
                    turn,
                    ship_id,
                    "dropped",
                    task_id=intent.task_id if intent is not None else "",
                )
                if (
                    mode == "enforce"
                    and intent is not None
                    and self._deliberate(base, base_facts)
                ):
                    chosen[ship_id] = self._accept(
                        intent,
                        base,
                        base_facts,
                        turn,
                        "dropped",
                        status="blocked",
                        deadline=turn + self.hold_grace,
                    )
                continue
            facts = self._facts_of_task(final, facts_of)
            if intent is None:
                self.claim(final, facts=facts, turn=turn)
                chosen[ship_id] = final
                continue
            base_facts = (
                self._facts_of_task(base, facts_of) if base is not None else None
            )
            event = ""
            violation = ""
            deadline = 0
            stalled = intent.event in STALL_EVENTS
            if (
                intent.deadline_turn
                and turn > intent.deadline_turn
                and intent.event not in LOG_ONLY_EVENTS
                and (
                    intent.status in ("blocked", "handoff", "rotated")
                    or stalled
                )
            ):
                # A mutation/rotation/hold cycle is finite: after the grace
                # the segment is written off (or resolved) instead of being
                # restored forever.
                self._violation(
                    "I3",
                    ship_id,
                    "expired",
                    f"deadline {intent.deadline_turn}",
                    turn=turn,
                )
                self.mark(
                    ship_id,
                    "expired",
                    status="written_off",
                    deadline_turn=0,
                    turn=turn,
                )
                pair_key = next(
                    (
                        key
                        for key, entry in pair_groups.items()
                        if ship_id in entry["ships"]
                    ),
                    "",
                )
                if pair_key:
                    # An expired half takes its partner with it.
                    if mode == "enforce":
                        self._cancel_pair_entry(
                            pair_groups[pair_key],
                            turn,
                            chosen,
                            cancelled_ships,
                        )
                    continue
                resolved = self._resolve(resolve, final, intent)
                if mode == "enforce" and resolved is not None:
                    resolved_facts = self._facts_of_task(resolved, facts_of)
                    chosen[ship_id] = self._accept(
                        intent,
                        resolved,
                        resolved_facts,
                        turn,
                        "blocked",
                        deadline=turn + self.hold_grace,
                    )
                elif mode == "enforce":
                    chosen.pop(ship_id, None)
                else:
                    chosen[ship_id] = final
                continue
            if base_facts is not None and _same_task(facts, base_facts):
                event = event or ""
            elif (
                base_facts is not None
                and facts.mission == base_facts.mission
                and facts.target_id == base_facts.target_id
                and facts.waypoint != base_facts.waypoint
            ):
                event = event or "leg_advanced"
            elif base_facts is not None and not self._target_ok(
                world, facts, target_exists
            ):
                event = event or "completed"
            else:
                hint = str(facts.event or "")
                if event_of is not None:
                    hint = str(event_of(final) or hint)
                if hint not in EVENTS:
                    hint = ""
                same_owner = (
                    base_facts is not None
                    and facts.owner == base_facts.owner
                )
                higher = base_facts is not None and owner_priority(
                    facts.owner
                ) > owner_priority(base_facts.owner)
                if base_facts is not None and hint in ("rotated", "handoff"):
                    same_point = (
                        facts.target_id == base_facts.target_id
                        and facts.waypoint == base_facts.waypoint
                    )
                    if same_point:
                        violation = "rotation_no_exit"
                        event = "rotation_no_exit"
                        self._violation(
                            "I6",
                            ship_id,
                            "rotation_no_exit",
                            "same target/waypoint",
                            turn=turn,
                        )
                    else:
                        event = hint
                elif higher:
                    event = event or "preempted"
                elif hint == "preempted":
                    event = event or "preempted"
                else:
                    violation = "mutation" if same_owner else "downgrade"
                    event = event or violation
            rotation_hint = str(facts.event or "")
            if event_of is not None:
                rotation_hint = str(event_of(final) or rotation_hint)
            if (
                base_facts is not None
                and rotation_hint in ("rotated", "handoff")
                and facts.target_id == base_facts.target_id
                and facts.waypoint == base_facts.waypoint
            ):
                # A rotation that lands on the same point is not an exit.
                # It is a log event: it neither starts nor extends a
                # deadline cycle (the segment keeps its existing deadline).
                violation = "rotation_no_exit"
                event = "rotation_no_exit"
                deadline = intent.deadline_turn
                self._violation(
                    "I6",
                    ship_id,
                    "rotation_no_exit",
                    "same target/waypoint",
                    turn=turn,
                )
            # I3: hold at warp 0 with fuel on board and no justification.
            if (
                facts.speed <= 0
                and facts.waypoint is None
                and self._fuel_on_board(facts) >= 1
                and violation != "pair_split"
            ):
                justified = self._hold_justified(
                    final, intent, hold_is_justified
                )
                if not justified:
                    violation = "hold_unjustified"
                    self._violation(
                        "I3",
                        ship_id,
                        "hold_unjustified",
                        "no reason/deadline",
                        turn=turn,
                    )
                    # Event only: no resolve, no blocked status and no
                    # deadline (candidate-v5: I3 was the biggest
                    # behavioural perturbator of enforce).
                    event = "hold_unjustified"
            # I2: a new task id without a recorded prior segment.
            final_task_id = str(getattr(final, "task_id", "") or "")
            pair_involved = facts.is_pair or (
                base_facts is not None and base_facts.is_pair
            )
            if final_task_id and intent.task_id and final_task_id != intent.task_id:
                if pair_involved:
                    # A rewritten pair half keeps the ledger's segment id:
                    # leaving an old id here would make the next claim build
                    # a segment from it and report task_id_reuse.
                    final = _with_identity(
                        final,
                        intent.task_id,
                        intent.owner or facts.owner,
                    )
                else:
                    violation = "task_id_reuse"
                    event = "task_id_reuse"
                    self._violation(
                        "I2",
                        ship_id,
                        "task_id_reuse",
                        f"{intent.task_id}->{final_task_id}",
                        turn=turn,
                    )
                    if mode == "enforce" and base is not None:
                        final = base
                        facts = base_facts or self._facts_of_task(
                            base, facts_of
                        )
            if event:
                self._record_event(
                    turn,
                    ship_id,
                    event,
                    task_id=intent.task_id,
                    owner=facts.owner,
                )
            if violation in ("mutation", "downgrade"):
                # The post-pass owns the task now: keep its result and only
                # bound the segment with a deadline.  Restoring the baseline
                # here undid real tanker/combat/scout work (candidate-v4
                # diagnostic: 14 % of all command changes).
                deadline = deadline or intent.deadline_turn or (
                    turn + self.hold_grace
                )
            final = self._accept(
                intent,
                final,
                facts,
                turn,
                event,
                deadline=deadline,
            )
            chosen[ship_id] = final
        if mode == "shadow":
            return task_list
        result: list = []
        for ship_id in order:
            if ship_id in chosen:
                result.append(chosen[ship_id])
        for ship_id in sorted(chosen):
            if ship_id not in by_ship:
                result.append(chosen[ship_id])
        return result

    def _best_task(self, group, facts_of=None):
        return max(
            group,
            key=lambda task: (
                owner_priority(self._facts_of_task(task, facts_of).owner),
                self._deliberate(task, self._facts_of_task(task, facts_of)),
                _as_int(getattr(task, "speed", 0)),
            ),
        )

    def _pair_groups(
        self, by_ship: Mapping, facts_of=None
    ) -> dict[str, dict]:
        """Group final tasks that are halves of the same pair.

        A pair is identified by ``pair_id`` when the task carries one, and
        otherwise by the real 0x0B transfer: the giver's ``target_id`` is
        the receiver, which must carry ``fuel_target``.  Each group has
        ``kind``, ``pair_id``, ``ships`` (both intended sides), ``halves``
        (ship -> role), ``present`` and ``complete`` (both halves present).
        """
        cache: dict[int, TaskFacts] = {}

        def facts(ship_id: int) -> TaskFacts:
            if ship_id not in cache:
                group = by_ship.get(ship_id) or []
                cache[ship_id] = (
                    self._facts_of_task(group[0], facts_of)
                    if group
                    else TaskFacts()
                )
            return cache[ship_id]

        groups: dict[str, dict] = {}

        def group(key: str, kind: str, pair_id: str = "") -> dict:
            return groups.setdefault(
                key,
                {
                    "kind": kind,
                    "pair_id": pair_id,
                    "ships": set(),
                    "halves": {},
                },
            )

        giver_by_target: dict[int, int] = {}
        for ship_id in sorted(by_ship):
            item = facts(ship_id)
            if item.pair_id:
                entry = group("id:" + item.pair_id, "id", item.pair_id)
                entry["ships"].add(ship_id)
                if item.pair_role:
                    entry["halves"][ship_id] = item.pair_role
            elif item.fuel_give is not None and item.target_id > 0:
                giver_by_target[item.target_id] = ship_id
        for ship_id in sorted(by_ship):
            item = facts(ship_id)
            if item.pair_id:
                continue
            if item.fuel_target is not None:
                giver = giver_by_target.get(ship_id)
                if giver is None:
                    entry = group(f"recv:{ship_id}", "fuel")
                    entry["ships"].add(ship_id)
                    entry["halves"][ship_id] = "receiver"
                else:
                    entry = group(f"fuel:{giver}:{ship_id}", "fuel")
                    entry["ships"].update((giver, ship_id))
                    entry["halves"][giver] = "giver"
                    entry["halves"][ship_id] = "receiver"
            elif item.fuel_give is not None:
                entry = group(f"fuel:{ship_id}:{item.target_id}", "fuel")
                entry["ships"].add(ship_id)
                entry["halves"][ship_id] = "giver"
                if item.target_id > 0:
                    entry["ships"].add(item.target_id)
        known = set(by_ship)
        active_statuses = {"active", "blocked", "handoff", "rotated"}
        for entry in groups.values():
            if entry["pair_id"]:
                # Intents may remember a pair whose task was dropped this
                # turn; both sides still count for the grace counter.
                for other_id, intent in self.ships.items():
                    if intent.status in ("released", "written_off"):
                        continue
                    if intent.pair_id == entry["pair_id"]:
                        entry["ships"].add(other_id)
            entry["present"] = {
                ship_id for ship_id in entry["ships"] if ship_id in known
            }
            # A half without a task but with a live intent is waiting, not
            # split (the giver may be in flight).  Only a released/vanished
            # half counts as really missing.
            waiting: set[int] = set()
            for ship_id in entry["ships"]:
                if ship_id in known:
                    continue
                intent = self.ships.get(ship_id)
                if intent is None or intent.status not in active_statuses:
                    continue
                waiting.add(ship_id)
                role = str(intent.pair_role or "")
                if role:
                    entry["halves"].setdefault(ship_id, role)
            entry["waiting"] = waiting
            covered = known | waiting
            if entry["kind"] == "fuel":
                # A transfer needs both the giver and the receiver half.
                entry["complete"] = (
                    entry["ships"] <= covered
                    and len(entry["halves"]) >= 2
                )
            else:
                entry["complete"] = (
                    len(entry["ships"]) >= 2 and entry["ships"] <= covered
                )
        return groups

    def drop_pair_tasks(
        self,
        tasks: Sequence,
        pair_id: str = "",
        *,
        ships: Sequence[int] = (),
        facts_of: Callable | None = None,
    ) -> list:
        """Remove both halves of a pair from a final task list.

        *ships* takes precedence (e.g. the ids returned by
        :meth:`cancel_pair`); otherwise every task of *pair_id* is dropped.
        T3 uses it after cancelling a split pair: ``ids = ledger.cancel_pair
        (pair_id); tasks = ledger.drop_pair_tasks(tasks, ships=ids)``.
        """
        drop = {_as_int(ship_id) for ship_id in ships}
        if not drop and pair_id:
            for task in tasks:
                facts = self._facts_of_task(task, facts_of)
                if facts.pair_id == pair_id:
                    drop.add(facts.ship_id)
        if not drop:
            return list(tasks)
        return [
            task
            for task in tasks
            if _as_int(getattr(task, "ship_id", 0)) not in drop
        ]

    def _cancel_pair_entry(
        self,
        entry: Mapping,
        turn: int,
        chosen: dict,
        cancelled_ships: set[int],
        *,
        event: str = "pair_split",
    ) -> None:
        """Drop and cancel both sides of one pair group (enforce)."""
        for other_id in sorted(entry.get("ships", ())):
            cancelled_ships.add(other_id)
            chosen.pop(other_id, None)
        pair_id = str(entry.get("pair_id", "") or "")
        if pair_id:
            self.cancel_pair(pair_id, turn=turn, event=event)
        else:
            for other_id in sorted(entry.get("ships", ())):
                self.release(
                    other_id,
                    turn=turn,
                    event=event,
                    reason="pair split",
                )

    def _pair_strikes(self, entry: Mapping) -> int:
        """Smallest split counter of the intents that belong to a pair."""
        values = [
            self.ships[ship_id].pair_strikes
            for ship_id in entry.get("ships", ())
            if ship_id in self.ships
            and self.ships[ship_id].status not in ("released", "written_off")
        ]
        return min(values) if values else 0

    def _pair_grace_exceeded(self, entry: Mapping, turn: int) -> int:
        """Bump the split counter of a pair once per turn; return it.

        A pair is cancelled in enforce only when both sides stayed
        incomplete for ``pair_grace`` consecutive turns.  The counter lives
        on the intents so it survives save/load and is reset by
        :meth:`_pair_restored` as soon as both halves are back.
        """
        marker = str(entry.get("pair_id", "") or "") or ",".join(
            str(ship_id) for ship_id in sorted(entry.get("ships", ()))
        )
        if self._pair_grace_seen.get(marker) != turn:
            self._pair_grace_seen[marker] = turn
            for ship_id in sorted(entry.get("ships", ())):
                intent = self.ships.get(ship_id)
                if intent is None or intent.status in (
                    "released",
                    "written_off",
                ):
                    continue
                intent.pair_strikes = min(intent.pair_strikes + 1, 999)
        return self._pair_strikes(entry)

    def _pair_restored(self, entry: Mapping, turn: int) -> None:
        """Reset the split counter when the pair is complete again."""
        for ship_id in sorted(entry.get("ships", ())):
            intent = self.ships.get(ship_id)
            if intent is None:
                continue
            intent.pair_strikes = 0
            if intent.event == "pair_split" and intent.status == "blocked":
                intent.status = "active"
                intent.event = ""
                intent.deadline_turn = 0
                intent.push_history(
                    {
                        "turn": turn,
                        "event": "pair_restored",
                        "pair_id": str(entry.get("pair_id", "") or ""),
                        "task_id": intent.task_id,
                    }
                )

    def _ship_alive(self, world, ship_id: int) -> bool:
        ids = _ship_ids(world)
        if ids is None:
            return True
        return ship_id in ids

    def _target_ok(self, world, facts: TaskFacts, callback=None) -> bool:
        if callback is not None:
            return bool(callback(facts))
        if facts.target_id <= 0 or world is None:
            return True
        planets = getattr(world, "planets", None)
        ships = getattr(world, "ships", None)
        if planets is None and ships is None:
            return True
        if planets is not None and facts.target_id in planets:
            return True
        if ships is not None and facts.target_id in ships:
            return True
        return False

    @staticmethod
    def _fuel_on_board(facts: TaskFacts) -> int:
        return facts.fuel.on_board if facts.fuel is not None else 0

    def _hold_justified(
        self, task, intent: ShipIntent | None, callback=None
    ) -> bool:
        if callback is not None:
            try:
                return bool(callback(task, intent))
            except TypeError:
                return bool(callback(task))
        facts = self._facts(task)
        if facts.pair_id or facts.pair_role or facts.tow_id:
            return True
        if facts.fuel is not None and facts.fuel.load:
            return True
        for name in ("load", "planet_load", "unload", "fuel_give", "fuel_target"):
            if getattr(task, name, None):
                return True
        return False

    @staticmethod
    def _resolve(resolve, task, intent):
        if resolve is None:
            return None
        try:
            return resolve(task, intent)
        except TypeError:
            return resolve(task)

    #: Events that end a segment and therefore clear its deadline.
    _TERMINAL_DEADLINE_EVENTS = frozenset(
        {
            "assigned",
            "preempted",
            "completed",
            "released",
            "recycled",
            "expired",
            "written_off",
        }
    )

    def _bounded_deadline(
        self,
        intent: ShipIntent,
        turn: int,
        requested: int = 0,
        *,
        event: str = "",
    ) -> int:
        """Deadline of the intent; an existing one is never moved.

        The treadmill in candidate-v4 came from ``mark(blocked,
        deadline=turn+3)`` every turn: the deadline moved forward and expiry
        never fired.  An existing deadline is kept, a terminal event clears
        it, and only a segment without one gets a new deadline.
        """
        if event in LOG_ONLY_EVENTS:
            # I3/I6 are telemetry only: never set, move or clear a deadline.
            return intent.deadline_turn
        if event in self._TERMINAL_DEADLINE_EVENTS:
            return requested if _as_int(requested) > 0 else 0
        if intent.deadline_turn > 0:
            return intent.deadline_turn
        requested = _as_int(requested)
        if requested > 0:
            return requested
        if event in STALL_EVENTS or event == "blocked":
            return turn + self.hold_grace
        return 0

    def _accept(
        self,
        intent: ShipIntent,
        task,
        facts: TaskFacts,
        turn: int,
        event: str = "",
        *,
        status: str = "",
        deadline: int = 0,
    ) -> Any:
        """Write the accepted task into the intent (never the task itself).

        Returns the task to use downstream.  A changed owner starts a new
        segment (I2: owner is part of the identity), and a task carrying the
        old id is returned with the new one.
        """
        progress = (
            facts.target_id != intent.target_id
            or facts.waypoint != intent.waypoint
            or self._fuel_on_board(facts) != intent.last_fuel
            or (
                facts.position is not None
                and facts.position != intent.last_position
            )
        )
        if intent.updated_turn == turn:
            pass
        elif progress:
            intent.attempts = 0
        else:
            intent.attempts += 1
        old_target = intent.target_id
        old_mission = intent.mission
        old_waypoint = intent.waypoint
        old_owner = intent.owner
        old_task_id = intent.task_id
        owner_changed = bool(
            facts.owner and old_owner and facts.owner != old_owner
        )
        if owner_changed:
            intent.prior_task_id = old_task_id
            intent.prior_owner = old_owner
            intent.task_id = self._new_task_id(intent.ship_id, turn)
            intent.preempted_by = intent.task_id
            if event not in (
                "completed",
                "released",
                "recycled",
                "written_off",
                "expired",
                "mutation",
                "downgrade",
                "hold_unjustified",
                "pair_split",
                "rotation_no_exit",
            ):
                event = "preempted"
        if facts.owner:
            intent.owner = facts.owner
        if facts.role:
            intent.role = facts.role
        if facts.assigned_role:
            intent.assigned_role = facts.assigned_role
        elif intent.ship_id in self._assignments:
            intent.assigned_role = self._assignments[intent.ship_id]
        intent.mission = facts.mission
        intent.target_id = facts.target_id
        if facts.target_kind:
            intent.target_kind = facts.target_kind
        intent.waypoint = facts.waypoint
        if facts.is_pair:
            if facts.pair_id:
                intent.pair_id = facts.pair_id
            if facts.pair_role:
                intent.pair_role = facts.pair_role
            elif facts.fuel_give is not None:
                intent.pair_role = "giver"
            elif facts.fuel_target is not None:
                intent.pair_role = "receiver"
        else:
            intent.pair_id = ""
            intent.pair_role = ""
        if facts.tow_id:
            intent.tow_id = facts.tow_id
        if facts.fuel is not None:
            intent.fuel = facts.fuel
            intent.last_fuel = facts.fuel.on_board
        if facts.reason:
            intent.reason = facts.reason
        if facts.position is not None:
            intent.last_position = facts.position
        intent.updated_turn = turn
        intent.deadline_turn = self._bounded_deadline(
            intent, turn, requested=deadline, event=event
        )
        if event:
            intent.event = event if event in EVENTS else ""
            if event in LOG_ONLY_EVENTS:
                # I3/I6: record the event, keep status and task untouched.
                pass
            elif event == "expired":
                intent.status = "written_off"
            elif event in ("blocked", "pair_split"):
                intent.status = "blocked"
            elif event == "completed":
                intent.status = "completed"
            elif event == "released":
                intent.status = "released"
            elif event in ("rotated", "handoff"):
                intent.status = event
            elif event in ("assigned", "preempted", "leg_advanced"):
                intent.status = "active"
            elif status:
                intent.status = status
            entry = {
                "turn": turn,
                "event": intent.event,
                "task_id": intent.task_id,
            }
            if facts.owner:
                entry["owner"] = facts.owner
            if facts.waypoint is not None:
                entry["waypoint"] = facts.waypoint
            if event in ("mutation", "downgrade"):
                entry["prior_target"] = old_target
                entry["prior_mission"] = old_mission
                entry["prior_waypoint"] = _point_json(old_waypoint)
            if event == "preempted" or owner_changed:
                # Owner is part of the identity: record the prior owner and,
                # when the segment really changed, the prior task id.
                entry["prior_owner"] = old_owner
                if old_task_id and old_task_id != intent.task_id:
                    entry["prior_task_id"] = old_task_id
            intent.push_history(entry)
        elif status:
            intent.status = status
            if status in ("blocked", "handoff", "rotated") and (
                not intent.deadline_turn
            ):
                intent.deadline_turn = turn + self.hold_grace
        if owner_changed and getattr(task, "task_id", ""):
            return _with_identity(task, intent.task_id, intent.owner)
        return task

    # -- public intent transitions -------------------------------------
    def mark(
        self,
        ship_id: int,
        event: str,
        *,
        status: str = "",
        deadline_turn: int | None = None,
        reason: str = "",
        turn: int | None = None,
        task_id: str = "",
        extra: Mapping | None = None,
    ) -> "ShipIntent | None":
        """Record one transition on an intent (history + event ring).

        This is the public replacement for mutating ``intent.status``/
        ``intent.event``/``intent.deadline_turn`` from ``military.py``.
        *event* must be in :data:`EVENTS`; *status* defaults from the event
        (``blocked``/``hold_unjustified``/``expired``/``pair_split`` ->
        ``blocked``, ``rotated``/``handoff`` -> the event, terminal events ->
        their status, other events keep the current status).
        ``deadline_turn`` is only used when the intent has no deadline yet:
        an existing deadline is never moved (a later request is ignored), a
        terminal event clears it, and a stall event without one gets
        ``turn + hold_grace``.  The call is idempotent: repeating the same
        ``(turn, event, status, deadline, task_id, reason)`` writes neither a
        second history entry nor a second event.
        """
        intent = self.ships.get(_as_int(ship_id))
        if intent is None or event not in EVENTS:
            return None
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        new_status = status or _status_for(event) or intent.status
        if new_status not in STATUSES:
            new_status = intent.status
        if intent.status == "written_off" and event not in (
            "expired",
            "released",
            "written_off",
        ):
            # A written-off segment is terminal for this turn: a late log
            # event (e.g. rotation_no_exit from the verify path) must not
            # revive it.
            return intent
        deadline = self._bounded_deadline(
            intent,
            turn,
            requested=0 if deadline_turn is None else _as_int(deadline_turn),
            event=event,
        )
        entry: dict = {}
        if extra:
            entry.update(
                {str(key): _json_value(value) for key, value in extra.items()}
            )
        entry.update(
            {
                "turn": turn,
                "event": event,
                "task_id": task_id or intent.task_id,
                "status": new_status,
                "deadline": deadline,
            }
        )
        if reason:
            entry["reason"] = _short_reason(reason)
        if intent.history and intent.history[-1] == entry:
            return intent
        intent.status = new_status
        intent.event = event
        intent.deadline_turn = deadline
        intent.updated_turn = turn
        if reason:
            intent.reason = _short_reason(reason)
        intent.push_history(entry)
        self._record_event(
            turn,
            intent.ship_id,
            event,
            task_id=entry["task_id"],
            status=new_status,
            deadline=deadline or None,
        )
        return intent

    def update_fuel(
        self,
        ship_id: int,
        fuel,
        *,
        turn: int | None = None,
        event: str = "",
        reason: str = "",
    ) -> "ShipIntent | None":
        """Replace the fuel budget of an intent with the final one.

        ``_task_fuel_budget`` (at claim time) runs before
        ``_enforce_fuel_budget``/``_finalize_tasks``; a budget computed for
        the old warp/waypoint makes :meth:`verify` report a false
        ``fuel_short``.  T3 calls this after lowering the warp or clearing
        the waypoint, with the final :class:`FuelBudget` (a mapping or an
        on-board int are accepted too).  An optional *event* is recorded in
        the history and the event ring.
        """
        intent = self.ships.get(_as_int(ship_id))
        if intent is None:
            return None
        budget = _fuel_from(fuel)
        if budget is None:
            return intent
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        if (
            budget == intent.fuel
            and not event
            and not reason
        ):
            return intent
        intent.fuel = budget
        intent.last_fuel = budget.on_board
        intent.updated_turn = turn
        if reason:
            intent.reason = _short_reason(reason)
        if event and event in EVENTS:
            intent.event = event
            intent.push_history(
                {
                    "turn": turn,
                    "event": event,
                    "task_id": intent.task_id,
                    "fuel": budget.task_record(),
                }
            )
            self._record_event(
                turn,
                intent.ship_id,
                event,
                task_id=intent.task_id,
                required=budget.required,
                on_board=budget.on_board,
            )
        return intent

    # -- finalizer / economy helpers -----------------------------------
    def record_finalize(
        self,
        ship_id: int,
        field_name: str,
        old,
        new,
        why: str = "",
        *,
        turn: int | None = None,
        grace: int | None = None,
    ) -> dict | None:
        """Record a speed/waypoint change made by ``_finalize_tasks``.

        A speed that drops to zero with fuel on board marks the intent
        ``blocked`` and gives it a deadline (I3); the caller still owns the
        reason suffix of the task.
        """
        intent = self.ships.get(ship_id)
        if intent is None:
            return None
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        entry = {
            "turn": turn,
            "event": "finalized",
            "task_id": intent.task_id,
            "field": str(field_name),
            "old": _json_value(old),
            "new": _json_value(new),
        }
        if why:
            entry["why"] = _short_reason(why)
        intent.push_history(entry)
        field_name = str(field_name)
        if field_name == "waypoint":
            intent.waypoint = _point(new)
        elif field_name == "mission":
            intent.mission = _as_int(new)
        elif field_name == "target":
            intent.target_id = _as_int(new)
        elif field_name == "speed":
            new_speed = _as_int(new)
            if new_speed <= 0 and _as_int(old) > 0 and intent.fuel.on_board >= 1:
                intent.status = "blocked"
                intent.event = "blocked"
                if not intent.deadline_turn:
                    intent.deadline_turn = turn + (
                        self.hold_grace if grace is None else _as_int(grace)
                    )
        intent.updated_turn = turn
        return entry

    def preempt(
        self,
        ship_id: int,
        *,
        by: str = "",
        task_id: str = "",
        turn: int | None = None,
        reason: str = "",
    ) -> ShipIntent | None:
        """Record that another subsystem (economy) took the ship.

        ``by`` is an owner name (``"economy"``) and becomes
        ``preempted_by="owner:economy"``; a concrete winning task id may be
        passed instead.
        """
        ship_id = _as_int(ship_id)
        if ship_id <= 0:
            return None
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        intent = self.ships.get(ship_id)
        if intent is None:
            intent = ShipIntent(
                ship_id=ship_id,
                task_id=self._new_task_id(ship_id, turn),
                created_turn=turn,
            )
            self.ships[ship_id] = intent
        prior_task = intent.task_id
        prior_owner = intent.owner
        winner = task_id or (f"owner:{by}" if by else "")
        intent.prior_task_id = prior_task
        intent.prior_owner = prior_owner
        intent.preempted_by = winner
        intent.task_id = self._new_task_id(ship_id, turn)
        intent.event = "preempted"
        intent.status = "preempted"
        intent.updated_turn = turn
        if by:
            intent.owner = by
        if reason:
            intent.reason = reason
        intent.push_history(
            {
                "turn": turn,
                "event": "preempted",
                "owner": intent.owner,
                "task_id": intent.task_id,
                "prior_task_id": prior_task,
                "prior_owner": prior_owner,
                "preempted_by": winner,
            }
        )
        self._record_event(
            turn,
            ship_id,
            "preempted",
            task_id=intent.task_id,
            owner=intent.owner,
            preempted_by=winner,
        )
        return intent

    def claim_economy(
        self,
        ship_id: int,
        *,
        turn: int | None = None,
        mission: int = 0,
        target_id: int = 0,
        reason: str = "",
        task_id: str = "",
    ) -> ShipIntent:
        """Persist ``owner=economy`` so idle cannot take the hull back.

        *task_id* is the id of the economy command when the caller already
        has one: it is adopted when it is unique and ``next_seq`` is raised
        so a later military id cannot collide with it.  A requested id that
        another ship already owns is refused (event ``task_id_reuse``) and
        the current/new id is kept.  Repeating the call in the same turn is
        idempotent: no second history entry or event.
        """
        ship_id = _as_int(ship_id)
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        mission = _as_int(mission)
        target_id = _as_int(target_id)
        intent = self.ships.get(ship_id)
        if intent is None:
            intent = ShipIntent(ship_id=ship_id, created_turn=turn)
            self.ships[ship_id] = intent
            event = "assigned"
        else:
            event = "claimed"
        old_task = intent.task_id
        old_owner = intent.owner
        wanted = str(task_id or "")
        if wanted:
            used_by = next(
                (
                    other.ship_id
                    for other in self.ships.values()
                    if other is not intent and other.task_id == wanted
                ),
                0,
            )
            if used_by:
                self._record_event(
                    turn,
                    ship_id,
                    "task_id_reuse",
                    requested=wanted,
                    used_by=used_by,
                )
                wanted = ""
            else:
                intent.task_id = wanted
                if _task_seq(wanted) >= self.next_seq:
                    self.next_seq = _task_seq(wanted) + 1
        if not intent.task_id:
            intent.task_id = self._new_task_id(ship_id, turn)
        if (
            intent.updated_turn == turn
            and intent.owner == "economy"
            and intent.task_id == old_task
            and intent.mission == mission
            and intent.target_id == target_id
        ):
            return intent
        if intent.pair_id and intent.status != "released":
            # The economy takes one hull, never half a pair.
            self.cancel_pair(
                intent.pair_id,
                turn=turn,
                reason="economy claimed the hull",
            )
        changed = old_task and old_task != intent.task_id
        if changed:
            intent.prior_task_id = old_task
            intent.prior_owner = old_owner
            intent.preempted_by = intent.task_id
        intent.owner = "economy"
        intent.role = "logistics"
        intent.mission = mission
        intent.target_id = target_id
        intent.target_kind = "planet" if target_id else ""
        intent.pair_id = ""
        intent.pair_role = ""
        intent.tow_id = 0
        intent.status = "active"
        intent.event = event
        intent.updated_turn = turn
        intent.deadline_turn = 0
        if reason:
            intent.reason = reason
        entry = {
            "turn": turn,
            "event": event,
            "owner": "economy",
            "task_id": intent.task_id,
        }
        if changed:
            entry["prior_task_id"] = old_task
            entry["prior_owner"] = old_owner
        intent.push_history(entry)
        self._record_event(
            turn, ship_id, event, task_id=intent.task_id, owner="economy"
        )
        return intent

    def release(
        self,
        ship_id: int,
        *,
        turn: int | None = None,
        reason: str = "",
        event: str = "released",
    ) -> ShipIntent | None:
        """Mark the intent released; :meth:`prune` drops it next turn."""
        intent = self.ships.get(_as_int(ship_id))
        if intent is None:
            return None
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        intent.status = "released"
        intent.event = event if event in EVENTS else "released"
        intent.updated_turn = turn
        if reason:
            intent.reason = _short_reason(reason)
        intent.push_history(
            {
                "turn": turn,
                "event": intent.event,
                "task_id": intent.task_id,
            }
        )
        self._record_event(
            turn, intent.ship_id, intent.event, task_id=intent.task_id
        )
        return intent

    def cancel_pair(
        self,
        pair_id: str,
        *,
        turn: int | None = None,
        reason: str = "",
        event: str = "pair_cancelled",
    ) -> list[int]:
        """Cancel both sides of a pair (never leave one side running)."""
        pair_id = str(pair_id or "")
        if not pair_id:
            return []
        turn = self.turn if turn is None else _as_int(turn, self.turn)
        cancelled: list[int] = []
        for ship_id in sorted(self.ships):
            intent = self.ships[ship_id]
            if intent.pair_id != pair_id:
                continue
            intent.status = "released"
            intent.event = event if event in EVENTS else "pair_cancelled"
            intent.updated_turn = turn
            if reason:
                intent.reason = _short_reason(reason)
            intent.push_history(
                {
                    "turn": turn,
                    "event": intent.event,
                    "pair_id": pair_id,
                    "task_id": intent.task_id,
                }
            )
            self._record_event(
                turn,
                ship_id,
                intent.event,
                pair_id=pair_id,
                task_id=intent.task_id,
            )
            # The cancelled pair is over: keeping the fields would make the
            # next pair of the same ships inherit the old strikes and be
            # cancelled on its first incomplete turn.
            intent.pair_id = ""
            intent.pair_role = ""
            intent.pair_strikes = 0
            cancelled.append(ship_id)
        if cancelled:
            # Make the cancellation visible to turn_summary/probes even
            # though the cancelled ships usually get no command.
            self._violation(
                "I5",
                cancelled[0],
                str(event or "pair_cancelled"),
                pair_id,
                turn=turn,
            )
        return cancelled

    def task_record(self, ship_id: int) -> dict:
        """``Decision.task`` payload of one ship (empty when unknown).

        Besides the intent fields it carries the pair grace used by the
        reconcile gate, so probes can tell a pending split from an expired
        one.
        """
        intent = self.ships.get(_as_int(ship_id))
        if intent is None:
            return {}
        record = intent.task_record()
        record["pair_grace"] = self.pair_grace
        return record

    # -- verification ---------------------------------------------------
    def verify(
        self,
        tasks: Sequence = (),
        *,
        facts_of: Callable | None = None,
        hold_is_justified: Callable | None = None,
        reason_check: Callable | None = None,
    ) -> list[dict]:
        """Check invariants I1-I8 and return one dict per violation."""
        problems: list[dict] = []

        def add(invariant: str, ship_id: int, event: str, detail: str = "") -> None:
            problems.append(
                {
                    "invariant": invariant,
                    "ship": _as_int(ship_id),
                    "event": event,
                    "detail": detail,
                }
            )

        counts: dict[int, int] = {}
        for task in tasks:
            ship_id = _as_int(getattr(task, "ship_id", 0))
            counts[ship_id] = counts.get(ship_id, 0) + 1
        for ship_id, count in sorted(counts.items()):
            if ship_id > 0 and count > 1:
                add("I1", ship_id, "duplicate_task", f"{count} tasks")
        covered_pairs: set[int] = set()
        if tasks:
            by_ship: dict[int, list] = {}
            for task in tasks:
                ship_id = _as_int(getattr(task, "ship_id", 0))
                if ship_id > 0:
                    by_ship.setdefault(ship_id, []).append(task)
            for key, entry in self._pair_groups(by_ship, facts_of).items():
                covered_pairs |= set(entry["ships"])
                if not entry["complete"]:
                    strikes = self._pair_strikes(entry)
                    if 0 < strikes < self.pair_grace:
                        # Transient split inside the grace window.
                        continue
                    add(
                        "I5",
                        min(entry["ships"] or {0}),
                        "pair_split",
                        key,
                    )
                    continue
                roles = set(entry["halves"].values())
                anchor = min(entry["present"] or {0})
                if "giver" in roles and "receiver" not in roles:
                    add("I5", anchor, "pair_split", key)
                if "receiver" in roles and "giver" not in roles:
                    add("I5", anchor, "pair_split", key)
                if "tug" in roles and "towed" not in roles:
                    add("I5", anchor, "pair_split", key)
                if "towed" in roles and "tug" not in roles:
                    add("I5", anchor, "pair_split", key)
        owners_of_id: dict[str, int] = {}
        for ship_id, intent in sorted(self.ships.items()):
            if intent.task_id:
                other = owners_of_id.get(intent.task_id)
                if other is not None and other != ship_id:
                    add(
                        "I2",
                        ship_id,
                        "task_id_reuse",
                        f"{intent.task_id} also on ship {other}",
                    )
                else:
                    owners_of_id[intent.task_id] = ship_id
            seen = ""
            for entry in intent.history:
                current = str(entry.get("task_id", "") or "")
                if (
                    seen
                    and current
                    and current != seen
                    and not entry.get("prior_task_id")
                ):
                    add(
                        "I2",
                        ship_id,
                        "task_id_reuse",
                        f"{seen}->{current}",
                    )
                if current:
                    seen = current
            if intent.status == "blocked" and not intent.deadline_turn:
                add("I3", ship_id, "blocked", "without deadline")
            fuel = intent.fuel
            if fuel.reserve != max(0, fuel.back - fuel.available):
                add("I4", ship_id, "fuel_budget", "reserve mismatch")
            if fuel.required != fuel.out + fuel.reserve + fuel.margin:
                add("I4", ship_id, "fuel_budget", "required mismatch")
            if fuel.hard_short:
                add("I4", ship_id, "fuel_short", "on_board+load < out")
            elif fuel.shortfall:
                add(
                    "I4",
                    ship_id,
                    "fuel_short",
                    f"missing {fuel.shortfall}",
                )
            if intent.event in (
                "rotated",
                "handoff",
                "rotation_no_exit",
            ) and not intent.deadline_turn:
                add("I6", ship_id, "rotation_no_exit", "no deadline")
            points = [
                (entry.get("waypoint"), entry.get("target"))
                for entry in intent.history
                if entry.get("event") in ("rotated", "handoff")
            ]
            if points:
                last = points[-1]
                previous = [
                    (entry.get("waypoint"), entry.get("target"))
                    for entry in intent.history
                    if entry.get("event") not in ("rotated", "handoff")
                ]
                if previous and last == previous[-1]:
                    add("I6", ship_id, "rotation_no_exit", "same point")
            for entry in intent.history:
                if entry.get("event") == "finalized" and entry.get("field") in (
                    "mission",
                    "target",
                ):
                    add(
                        "I7",
                        ship_id,
                        "finalize_override",
                        f"{entry.get('field')} changed",
                    )
            if reason_check is not None:
                mismatch = reason_check(intent) or ""
                if mismatch:
                    add("I8", ship_id, "reason_mismatch", str(mismatch))
            numbers = re.findall(r"#(\d+)", intent.reason or "")
            if (
                intent.target_id
                and numbers
                and str(intent.target_id) not in numbers
            ):
                add(
                    "I8",
                    ship_id,
                    "reason_mismatch",
                    f"reason names #{numbers[0]}",
                )
        for task in tasks:
            facts = self._facts_of_task(task, facts_of)
            if (
                facts.speed <= 0
                and facts.waypoint is None
                and self._fuel_on_board(facts) >= 1
                and not self._hold_justified(
                    task, self.ships.get(facts.ship_id), hold_is_justified
                )
            ):
                add("I3", facts.ship_id, "hold_unjustified")
        pairs: dict[str, list[ShipIntent]] = {}
        for intent in self.ships.values():
            if intent.ship_id in covered_pairs:
                continue
            if intent.pair_id and intent.status not in (
                "released",
                "written_off",
            ):
                pairs.setdefault(intent.pair_id, []).append(intent)
        for pair_id, members in sorted(pairs.items()):
            if len(members) < 2:
                add("I5", members[0].ship_id, "pair_split", pair_id)
                continue
            roles = {member.pair_role for member in members}
            if "giver" in roles and "receiver" not in roles:
                add("I5", members[0].ship_id, "pair_split", pair_id)
            if "receiver" in roles and "giver" not in roles:
                add("I5", members[0].ship_id, "pair_split", pair_id)
            if "tug" in roles and "towed" not in roles:
                add("I5", members[0].ship_id, "pair_split", pair_id)
            if "towed" in roles and "tug" not in roles:
                add("I5", members[0].ship_id, "pair_split", pair_id)
        return problems

    def _violation(
        self,
        invariant: str,
        ship_id: int,
        event: str,
        detail: str = "",
        turn: int | None = None,
    ) -> dict:
        entry = {
            "turn": self.turn if turn is None else _as_int(turn),
            "invariant": invariant,
            "ship": _as_int(ship_id),
            "event": event,
            "detail": detail,
        }
        for existing in self._violations:
            if existing == entry:
                return existing
        self._violations.append(entry)
        return entry

    def violations(self) -> list[dict]:
        """Copy of the violations recorded since the last drain.

        ``reconcile`` clears the list at its start and fills it with the
        problems of this turn (I1/I2/I3/I5 depending on the mode).  They are
        memory only: use :meth:`drain_violations` to consume them.
        """
        return [dict(item) for item in self._violations]

    def drain_violations(self, *, record: bool = False) -> list[dict]:
        """Return and clear the recorded violations.

        With ``record=True`` every item is also written to the persisted
        event ring (event name plus ``invariant``/``detail``), so a later
        analysis can see it after the process ended.  T3 can call
        ``ledger.drain_violations(record=True)`` at the end of the turn and
        merge the returned list into ``turn_summary``.
        """
        items = self._violations
        self._violations = []
        if record:
            for item in items:
                self._record_event(
                    _as_int(item.get("turn", self.turn)),
                    _as_int(item.get("ship", 0)),
                    str(item.get("event", "") or ""),
                    invariant=str(item.get("invariant", "") or ""),
                    detail=str(item.get("detail", "") or ""),
                )
        return items

    # -- reporting ------------------------------------------------------
    def census(self) -> dict:
        """Status counts and violation events of the current ledger."""
        counts = {status: 0 for status in STATUSES}
        violations: dict[str, int] = {}
        violation_events = {
            "fuel_short",
            "pair_split",
            "pair_cancelled",
            "hold_unjustified",
            "rotation_no_exit",
            "reason_mismatch",
            "duplicate_task",
            "task_id_reuse",
        }
        for intent in self.ships.values():
            if intent.status in counts:
                counts[intent.status] += 1
            if intent.event in violation_events:
                violations[intent.event] = violations.get(intent.event, 0) + 1
        summary = {key: value for key, value in counts.items() if value}
        summary["violations"] = violations
        return summary

    # -- migration ------------------------------------------------------
    def bootstrap_from_books(
        self,
        turn: int,
        race: int = 0,
        legacy=None,
        *,
        force: bool = False,
    ) -> int:
        """Import intents from the five legacy books (spec 2.4).

        *legacy* is a mapping (or an object) holding the already loaded
        ``RoleHistoryBook``, ``ParkingBook``, ``WaypointHistoryBook``,
        ``FuelWaitBook`` and ``ScoutBook`` (raw JSON dicts work too).
        Sources are merged in increasing priority -- scout < fuel wait <
        waypoint < parking < role history < tanker pair -- so the highest
        one wins a conflict.  Existing intents are kept unless *force*.
        Returns the number of imported ships.
        """
        turn = max(0, _as_int(turn))
        race = _as_int(race)
        if race and self.race <= 0:
            self.race = race
        if turn > self.turn:
            self.turn = turn
        merged: dict[int, dict] = {}
        for source, build in _LEGACY_PASSES:
            book = _legacy_book(legacy, source)
            if book is None:
                continue
            for ship_id, fields, origin in build(book, turn):
                ship_id = _as_int(ship_id)
                if ship_id <= 0:
                    continue
                slot = merged.setdefault(
                    ship_id,
                    {
                        "fields": {},
                        "sources": [],
                        "origins": {},
                        "winner": "",
                    },
                )
                slot["fields"].update(fields)
                slot["winner"] = source
                if source not in slot["sources"]:
                    slot["sources"].append(source)
                slot["origins"][source] = _json_value(origin)
        imported = 0
        for ship_id in sorted(merged):
            if ship_id in self.ships and not force:
                continue
            slot = merged[ship_id]
            fields = dict(slot["fields"])
            winner = slot["winner"]
            history = {
                "turn": turn,
                "event": "migrated",
                "source": winner,
                "origin": slot["origins"][winner],
            }
            others = [item for item in slot["sources"] if item != winner]
            if others:
                history["merged"] = others
            intent = ShipIntent(
                task_id=self._new_task_id(ship_id, turn),
                ship_id=ship_id,
                owner=str(fields.get("owner", "") or ""),
                role=str(fields.get("role", "") or ""),
                mission=_as_int(fields.get("mission", 0)),
                target_id=_as_int(fields.get("target_id", 0)),
                target_kind=str(fields.get("target_kind", "") or ""),
                waypoint=_point(fields.get("waypoint")),
                status="active",
                event="migrated",
                created_turn=max(0, _as_int(fields.get("created_turn", turn), turn)),
                updated_turn=turn,
                deadline_turn=max(0, _as_int(fields.get("deadline_turn", 0))),
                attempts=max(0, _as_int(fields.get("attempts", 0))),
                pair_id=str(fields.get("pair_id", "") or ""),
                pair_role=str(fields.get("pair_role", "") or ""),
                tow_id=_as_int(fields.get("tow_id", 0)),
                reason=str(fields.get("reason", "") or ""),
            )
            intent.push_history(history)
            self.ships[ship_id] = intent
            imported += 1
        self.legacy_missing = list(LEGACY_MISSING)
        return imported

    def bootstrap(
        self,
        turn: int,
        race: int = 0,
        legacy=None,
        *,
        force: bool = False,
    ) -> int:
        """Alias of :meth:`bootstrap_from_books` (short spec name)."""
        return self.bootstrap_from_books(
            turn, race, legacy, force=force
        )


# ---------------------------------------------------------------------------
# Module helpers that need the ledger
# ---------------------------------------------------------------------------
def _task_seq(task_id: str) -> int:
    tail = str(task_id or "").rsplit("-", 1)[-1]
    return _as_int(tail)


def _as_int_owner(task) -> str:
    """Owner of a task: its own field, else its role."""
    owner = str(getattr(task, "owner", "") or "")
    if owner:
        return owner
    return role_owner(str(getattr(task, "role", "") or ""))


def _same_task(left: TaskFacts, right: TaskFacts) -> bool:
    return (
        left.mission == right.mission
        and left.target_id == right.target_id
        and left.waypoint == right.waypoint
        and left.speed == right.speed
        and left.owner == right.owner
    )


def is_pair_task(task) -> bool:
    """True when *task* (or a :class:`TaskFacts`) is one half of a pair.

    Pair halves are recognised by ``pair_id``/``pair_role`` or by the real
    0x0B transfer fields ``fuel_give``/``fuel_target``.
    """
    facts = task if isinstance(task, TaskFacts) else TaskFacts.from_task(task)
    return facts.is_pair


def _task_signature(facts: TaskFacts) -> tuple:
    return (
        facts.owner,
        facts.mission,
        facts.target_id,
        facts.waypoint,
        facts.speed,
    )


def _ship_ids(source) -> set[int] | None:
    """Ship ids of a World, a mapping or an iterable; ``None`` if unknown."""
    if source is None:
        return None
    if isinstance(source, Mapping):
        for key in ("ships", "ship_ids", "owned_ships"):
            if key in source:
                return _ship_ids(source[key])
        try:
            return {int(key) for key in source}
        except (TypeError, ValueError):
            return None
    if isinstance(source, (set, frozenset, list, tuple)):
        ids: set[int] = set()
        for item in source:
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                ids.add(item)
                continue
            ship_id = _as_int(
                _fact(item, "id", _fact(item, "ship_id", 0))
            )
            if ship_id > 0:
                ids.add(ship_id)
        return ids
    ships = getattr(source, "ships", None)
    if ships is not None:
        return _ship_ids(ships)
    owned = getattr(source, "owned_ships", None)
    if owned is not None:
        return _ship_ids(owned)
    return None


def game_key_for(world, race: int | None = None) -> str:
    """``"{race}:{max_x}x{max_y}"`` of a world.

    The key must stay stable for the whole game: it deliberately does not
    contain the home planet (capturing or losing a planet with a lower id
    would reset the ledger and lose task ids, pairs and history).  Returns
    ``""`` when the world does not expose a map: an empty key never triggers
    a reset, it just leaves the stored key alone.
    """
    if world is None:
        return ""
    explicit = _fact(world, "game_key", "")
    if explicit:
        return str(explicit)
    race_value = _as_int(
        race
        if race is not None
        else _fact(world, "player", _fact(world, "race", 0))
    )
    game_map = _fact(world, "map", None)
    max_x = _as_int(_fact(game_map, "max_x", _fact(world, "max_x", 0)))
    max_y = _as_int(_fact(game_map, "max_y", _fact(world, "max_y", 0)))
    if not max_x or not max_y:
        return ""
    return f"{race_value}:{max_x}x{max_y}"


__all__ = [
    "COMPACT_AFTER_EMPTY_TURNS",
    "EVENTS",
    "EVENT_LIMIT",
    "FUEL_BASES",
    "FUEL_KEYS",
    "FuelBudget",
    "HISTORY_LIMIT",
    "LEGACY_MISSING",
    "LOG_ONLY_EVENTS",
    "OWNER_PRIORITY",
    "PAIR_EVENTS",
    "STATUSES",
    "STALL_EVENTS",
    "ShipIntent",
    "TASK_KEYS",
    "TASK_MODES",
    "TaskChoice",
    "TaskFacts",
    "TaskLedger",
    "VERSION",
    "game_key_for",
    "is_pair_task",
    "owner_priority",
    "pair_id_for",
    "role_owner",
]
