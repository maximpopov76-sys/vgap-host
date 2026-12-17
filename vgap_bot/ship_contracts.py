"""Ship role contracts: one fixed role/goal per ship, kept in a state book.

The contracts are the L1 layer of the rules model (``ATTENTION.md`` §3.6 and
``arena/analysis/RULES-CONSISTENCY-AUDIT.md`` §4): a planner may only work
with ships whose contract allows its task, and a role changes only through
an explicit, logged transition.  The book is an atomically written JSON file
next to the RST, like :class:`vgap_bot.military.RoleHistoryBook`.

This module must not import :mod:`vgap_bot.military` or
:mod:`vgap_bot.expansion` at module level: ``military`` imports this module,
so those imports are done lazily inside the functions that need them.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

# ---------------------------------------------------------------------------
# Missions (values mirrored from vgap_bot.military to avoid an import cycle)
# ---------------------------------------------------------------------------
MISSION_EXPLORE = 1
MISSION_SENSOR_SWEEP = 5
#: Lizard racial mission (Hissssss), mirrored from ``military.MISSION_SPECIAL``.
MISSION_SPECIAL = 9
MISSION_GATHER_FUEL = 11
MISSION_GATHER_SUPPLIES = 15

#: Private mirrors of the other mission ids used by the contract checks.
_MISSION_KILL = 4
_MISSION_COLONIZE = 6
_MISSION_TOW = 7
_MISSION_INTERCEPT = 8

#: Cargo slot ids mirrored from military/expansion (a module-level import of
#: either would be a cycle): the ship fuel hold (0x0B) and the planet fuel
#: stock (0x19 = N on the planet).  They identify the legitimate first-wave
#: fuel beam-up, never a cargo run.
SHIP_CARGO_FUEL = 0x0B
PLANET_CARGO_N = 0x19
#: Ship colonist hold and planet colonist stock, mirrored the same way
#: (``expansion.SHIP_CARGO_COLONISTS`` / ``military.PLANET_CARGO_COLONISTS``).
#: They identify the first-wave colony cycle, never a general cargo run.
SHIP_CARGO_COLONISTS = 0x10
PLANET_CARGO_COLONISTS = 0x1D

# ---------------------------------------------------------------------------
# Contract vocabulary
# ---------------------------------------------------------------------------
ROLE_FIRST_WAVE_SCOUT = "first_wave_scout"
#: Persistent scout role after the first wave: same guarded scout/colony
#: cycle, no longer tied to the recon phase.
ROLE_SCOUT = "scout"
ROLE_TERRAFORMER = "terraformer"
ROLE_FREIGHTER = "freighter"
ROLE_ALCHEMY = "alchemy"
ROLE_OTHER = "other"

ROLE_NAMES = frozenset(
    {
        ROLE_FIRST_WAVE_SCOUT,
        ROLE_SCOUT,
        ROLE_TERRAFORMER,
        ROLE_FREIGHTER,
        ROLE_ALCHEMY,
        ROLE_OTHER,
    }
)

PHASE_RECON = "recon"
PHASE_COLONIZATION = "colonization"
PHASE_LOGISTICS = "logistics"

#: Phase stored on support contracts (terraformer/alchemy).  It is a phase
#: value, not an owner, so it is kept separate from OWNER_SUPPORT.
_PHASE_SUPPORT = "support"

OWNER_RECON = "recon"
OWNER_TERRAFORM = "terraform"
OWNER_LOGISTICS = "logistics"
OWNER_SUPPORT = "support"

#: A planet counts as developed for :func:`active_phase` once it has this
#: many colonists or a starbase.
DEVELOPED_MIN_COLONISTS = 100
#: Owned planets needed before the colonization phase gives way to logistics.
LOGISTICS_MIN_OWNED = 3
#: Developed owned planets needed for the logistics phase.
LOGISTICS_MIN_DEVELOPED = 2

#: Roles that fight (or directly support a fight).  A contract never lets a
#: ship be pulled into one of them by a planner.
_COMBAT_TASK_ROLES = frozenset(
    {
        "attacker",
        "defender",
        "escort",
        "hisser",
        "interceptor",
        "minelayer",
        "sweeper",
    }
)

_FIRST_WAVE_FORBIDDEN_ROLES = frozenset(
    {
        "transport",
        "freighter",
        "logistics",
        "tanker",
        "defender",
        "escort",
        "attacker",
        "interceptor",
        "colonizer",
        "refuel",
    }
)

#: Task roles a first-wave or persistent scout may never carry, whatever the
#: allocator label says: the assignment must not launder a foreign task.
#: The sole exception is the real mission-11 fuel cycle (see
#: :func:`contract_allows_task`).
_SCOUT_HARD_FORBIDDEN_ROLES = frozenset(
    {
        "transport",
        "freighter",
        "logistics",
        "tanker",
        "escort",
        "defender",
        "attacker",
        "interceptor",
        "colonizer",
    }
)

_TERRAFORMER_FORBIDDEN_ROLES = frozenset(
    {
        "freighter",
        "transport",
        "colonizer",
        "logistics",
        "tanker",
        "defender",
        "escort",
        "attacker",
        "interceptor",
        "scout",
    }
)

#: Labels a real first-wave colony cycle may carry.  The allocator calls the
#: colonist-carrying wave scout ``colonizer`` (or ``logistics``); the cycle
#: itself is a scout job, so only these labels are accepted and transport/
#: freighter/tanker/combat labels stay banned.
_FIRST_WAVE_COLONIST_ROLES = frozenset(
    {"colonizer", "scout", "support", "logistics", "refuel", "garrison"}
)

#: Labels a dry alchemy hull may carry while it simply waits for fuel at
#: warp 0 (no cargo transfer, no tow).  A moving mission 11 still needs the
#: full fuel-op evidence.
_ALCHEMY_HOLD_ROLES = frozenset(
    {"refuel", "support", "garrison", "scout", "alchemy"}
)

#: Labels a dry freighter may carry while it waits for a tanker at warp 0.
#: ``scout`` is deliberately absent: an empty freighter is never a scout.
_FREIGHTER_DRY_HOLD_ROLES = frozenset(
    {"refuel", "support", "garrison", "logistics", "freighter", "transport"}
)

#: Labels a dry scout may carry while it holds station at warp 0 waiting for
#: fuel (mission 11, no cargo transfer, no tow).  A moving mission 11 still
#: needs the full first-wave fuel evidence.
_SCOUT_DRY_HOLD_ROLES = frozenset({"refuel", "support", "garrison"})


# ---------------------------------------------------------------------------
# Coercion helpers: a broken state file or a weird task must never crash
# ---------------------------------------------------------------------------
def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_text(value) -> str:
    return "" if value is None else str(value)


def _as_str_tuple(value) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)):
        value = (value,)
    try:
        items = list(value)
    except TypeError:
        return ()
    result = []
    for item in items:
        if item is None:
            continue
        text = str(item)
        if text:
            result.append(text)
    return tuple(result)


def _as_int_tuple(value) -> tuple[int, ...]:
    if value is None:
        return ()
    if isinstance(value, (int, str)):
        value = (value,)
    try:
        items = list(value)
    except TypeError:
        return ()
    result = []
    for item in items:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return tuple(result)


def _as_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    return bool(value)


# ---------------------------------------------------------------------------
# One ship contract
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShipContract:
    """The fixed role, phase and task permissions of one ship.

    An empty ``allowed_task_roles``/``allowed_missions`` means "the general
    rules apply, no role-specific ban"; the role checks of
    :func:`contract_allows_task` still run for every known role.
    """

    ship_id: int
    role: str
    phase: str
    owner: str
    created_turn: int
    allowed_task_roles: tuple[str, ...] = ()
    allowed_missions: tuple[int, ...] = ()
    immutable: bool = True
    target_id: int | None = None
    note: str = ""

    def to_json(self) -> dict:
        return {
            "ship_id": self.ship_id,
            "role": self.role,
            "phase": self.phase,
            "owner": self.owner,
            "created_turn": self.created_turn,
            "allowed_task_roles": list(self.allowed_task_roles),
            "allowed_missions": list(self.allowed_missions),
            "immutable": self.immutable,
            "target_id": self.target_id,
            "note": self.note,
        }

    @classmethod
    def from_json(cls, data) -> "ShipContract":
        if not isinstance(data, Mapping):
            raise ValueError("ship contract must be a JSON object")
        target = data.get("target_id")
        target_id = None if target is None else _as_int(target, 0)
        if target_id == 0:
            target_id = None
        return cls(
            ship_id=_as_int(data.get("ship_id"), 0),
            role=_as_text(data.get("role")),
            phase=_as_text(data.get("phase")),
            owner=_as_text(data.get("owner")),
            created_turn=max(0, _as_int(data.get("created_turn"), 0)),
            allowed_task_roles=_as_str_tuple(data.get("allowed_task_roles")),
            allowed_missions=_as_int_tuple(data.get("allowed_missions")),
            immutable=_as_bool(data.get("immutable"), True),
            target_id=target_id,
            note=_as_text(data.get("note")),
        )


def _history_entry(entry) -> dict | None:
    if not isinstance(entry, Mapping):
        return None
    return {
        "from_role": _as_text(entry.get("from_role")),
        "to_role": _as_text(entry.get("to_role")),
        "turn": _as_int(entry.get("turn"), 0),
        "reason": _as_text(entry.get("reason")),
        "rule_ref": _as_text(entry.get("rule_ref")),
    }


# ---------------------------------------------------------------------------
# The per-race contract book
# ---------------------------------------------------------------------------
@dataclass
class ContractBook:
    """All contracts of one race plus their transition history.

    ``ships`` maps a ship id to its contract, ``history`` keeps the explicit
    role transitions (``from_role``/``to_role``/``turn``/``reason``/
    ``rule_ref``) so a changed role can always be explained.
    """

    ships: dict[int, ShipContract] = field(default_factory=dict)
    history: dict[int, list[dict]] = field(default_factory=dict)
    path: Path | None = None

    def to_json(self) -> dict:
        return {
            "ships": {
                str(ship_id): contract.to_json()
                for ship_id, contract in sorted(self.ships.items())
            },
            "history": {
                str(ship_id): [dict(entry) for entry in entries]
                for ship_id, entries in sorted(self.history.items())
            },
        }

    @classmethod
    def from_json(cls, data, *, path: Path | None = None) -> "ContractBook":
        ships: dict[int, ShipContract] = {}
        history: dict[int, list[dict]] = {}
        if isinstance(data, Mapping):
            raw_ships = data.get("ships")
            if isinstance(raw_ships, Mapping):
                for key, item in raw_ships.items():
                    ship_id = _as_int(key, 0)
                    if ship_id <= 0 or not isinstance(item, Mapping):
                        continue
                    try:
                        contract = ShipContract.from_json(item)
                    except (TypeError, ValueError):
                        continue
                    if contract.ship_id <= 0:
                        contract = replace(contract, ship_id=ship_id)
                    if contract.role not in ROLE_NAMES:
                        continue
                    ships[contract.ship_id] = contract
            raw_history = data.get("history")
            if isinstance(raw_history, Mapping):
                for key, entries in raw_history.items():
                    ship_id = _as_int(key, 0)
                    if ship_id <= 0 or not isinstance(entries, list):
                        continue
                    cleaned = [
                        entry
                        for entry in (_history_entry(item) for item in entries)
                        if entry is not None
                    ]
                    if cleaned:
                        history[ship_id] = cleaned
        return cls(ships=ships, history=history, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "ContractBook":
        """Read the book, falling back to ``.bak`` when the file is broken."""
        if path is None:
            return cls()
        path = Path(path)
        for candidate in (path, path.with_name(path.name + ".bak")):
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            return cls.from_json(data, path=path)
        return cls(path=path)

    def save(self, path: str | Path | None = None) -> Path | None:
        """Atomically write the book (keeping the previous file as ``.bak``).

        Without a destination (argument and ``self.path`` both empty) nothing
        is created and ``None`` is returned.
        """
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
        temporary.write_text(
            json.dumps(self.to_json(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, destination)
        self.path = destination
        return destination

    def get(self, ship_id: int) -> ShipContract | None:
        return self.ships.get(ship_id)


# ---------------------------------------------------------------------------
# Phase selection
# ---------------------------------------------------------------------------
def _is_developed(planet) -> bool:
    return bool(
        getattr(planet, "has_base", False)
        or getattr(planet, "colonists", 0) >= DEVELOPED_MIN_COLONISTS
    )


def active_phase(world) -> str:
    """The phase the empire is in, from the world alone (deterministic).

    Thresholds (documented on purpose, they are policy, not mechanics):

    * ``recon`` while :func:`vgap_bot.military.first_wave_need` is positive
      (the first wave still has unoccupied planets to find);
    * ``colonization`` while fewer than :data:`LOGISTICS_MIN_OWNED` (3)
      planets are owned or fewer than :data:`LOGISTICS_MIN_DEVELOPED` (2) of
      them are developed -- a planet is developed with a starbase or at
      least :data:`DEVELOPED_MIN_COLONISTS` (100) colonists;
    * ``logistics`` otherwise.

    ``first_wave_need`` is imported inside the function: military imports
    this module, a module-level import would be a cycle.
    """
    if world is None:
        return PHASE_RECON
    from .military import first_wave_need

    if first_wave_need(world) > 0:
        return PHASE_RECON
    owned = list(getattr(world, "owned_planets", ()) or ())
    developed = sum(1 for planet in owned if _is_developed(planet))
    if len(owned) < LOGISTICS_MIN_OWNED or developed < LOGISTICS_MIN_DEVELOPED:
        return PHASE_COLONIZATION
    return PHASE_LOGISTICS


# ---------------------------------------------------------------------------
# Contract creation
# ---------------------------------------------------------------------------
def _contract_for_role(
    role: str, phase: str, *, note: str = ""
) -> tuple[str, str, tuple[str, ...], tuple[int, ...], str]:
    """(phase, owner, allowed_task_roles, allowed_missions, note) of a role."""
    if role == ROLE_FIRST_WAVE_SCOUT:
        return (
            PHASE_RECON,
            OWNER_RECON,
            ("scout",),
            (MISSION_EXPLORE, MISSION_SENSOR_SWEEP, MISSION_GATHER_FUEL),
            note or "first-wave cheap armed scout",
        )
    if role == ROLE_SCOUT:
        return (
            phase or PHASE_COLONIZATION,
            OWNER_RECON,
            ("scout",),
            (MISSION_EXPLORE, MISSION_SENSOR_SWEEP, MISSION_GATHER_FUEL),
            note or "scout: recon/colony cycle only",
        )
    if role == ROLE_TERRAFORMER:
        return (
            _PHASE_SUPPORT,
            OWNER_TERRAFORM,
            ("support",),
            (MISSION_EXPLORE, MISSION_GATHER_FUEL),
            note or "big-need terraform only, no cargo/colonize",
        )
    if role == ROLE_FREIGHTER:
        return (
            PHASE_LOGISTICS,
            OWNER_LOGISTICS,
            ("freighter", "logistics", "transport"),
            (),
            note or "cargo/logistics only, no empty scout cycle",
        )
    if role == ROLE_ALCHEMY:
        return (
            _PHASE_SUPPORT,
            OWNER_SUPPORT,
            ("alchemy", "support"),
            (MISSION_GATHER_FUEL, MISSION_GATHER_SUPPLIES),
            note or "alchemy/hold/fuel/supplies only",
        )
    return (phase or PHASE_COLONIZATION, OWNER_SUPPORT, (), (), note)


def ensure_contracts(world, book: ContractBook, phase: str) -> None:
    """Give every owned ship without a contract one, from hull and phase.

    An existing contract is never rewritten: the role is stable between
    turns and only :func:`transition_contract` may change it.

    Classification priority (first match wins):

    1. first-wave scout -- only in the ``recon`` phase; a light hull
       (``0 < cargo <= 200``, ``mass <= LIGHT_SCOUT_MASS``) with at most one
       beam and no torpedo launchers or fighter bays (``weapon <= 1``,
       ``torp == 0``, ``bays == 0``), never a support/terraformer/alchemy/
       refinery or transport-class hull; its contract always stores
       ``phase="recon"``;
    2. terraformer (``is_terraformer``);
    3. alchemy/refinery (``FUNC_ALCHEMY``/``FUNC_REFINERY``);
    4. transport-class (``classify_hull == "transport"`` or big unarmed
       cargo hull);
    5. everything else -- ``other``, no role-specific restriction.

    The hull-function tables, ``HULLS`` and ``LIGHT_SCOUT_MASS`` are imported
    lazily: military imports this module, a module-level import is a cycle.
    """
    if world is None or book is None:
        return
    from .expansion import LIGHT_SCOUT_MASS
    from .military import (
        FUNC_ALCHEMY,
        FUNC_REFINERY,
        HULLS,
        classify_hull,
        hull_has_function,
        is_support_hull,
        is_terraformer,
    )

    turn = _as_int(getattr(world, "turn", 0), 0)
    for entry in getattr(world, "owned_ships", ()) or ():
        ship = getattr(entry, "ship", entry)
        ship_id = _as_int(getattr(ship, "ID", 0), 0)
        if ship_id <= 0 or ship_id in book.ships:
            continue
        hull = _as_int(getattr(ship, "hull", 0), 0)
        race = _as_int(getattr(ship, "pNum", 0), 0) or _as_int(
            getattr(world, "player", 0), 0
        )
        spec = HULLS.get(hull)
        terraformer = is_terraformer(hull, race)
        alchemy = hull_has_function(
            hull, FUNC_ALCHEMY, race
        ) or hull_has_function(hull, FUNC_REFINERY, race)
        support = is_support_hull(hull, race)
        first_wave = (
            phase == PHASE_RECON
            and spec is not None
            and not terraformer
            and not alchemy
            and not support
            and 0 < spec.cargo <= 200
            and spec.mass <= LIGHT_SCOUT_MASS
            and spec.weapon <= 1
            and spec.torp == 0
            and spec.bays == 0
            and classify_hull(hull) != "transport"
        )
        if first_wave:
            role = ROLE_FIRST_WAVE_SCOUT
        elif terraformer:
            role = ROLE_TERRAFORMER
        elif alchemy:
            role = ROLE_ALCHEMY
        elif spec is not None and (
            classify_hull(hull) == "transport"
            or (spec.cargo >= 200 and spec.firepower == 0)
        ):
            role = ROLE_FREIGHTER
        else:
            role = ROLE_OTHER
        contract_phase, owner, allowed_roles, allowed_missions, note = (
            _contract_for_role(role, phase)
        )
        book.ships[ship_id] = ShipContract(
            ship_id=ship_id,
            role=role,
            phase=contract_phase,
            owner=owner,
            created_turn=turn,
            allowed_task_roles=allowed_roles,
            allowed_missions=allowed_missions,
            note=note,
        )


# ---------------------------------------------------------------------------
# Task checks
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _TaskView:
    ship_id: int = 0
    role: str = ""
    assigned_role: str = ""
    mission: int = 0
    speed: int | None = None
    reason: str = ""
    target_id: int = 0
    load: object = None
    unload: object = None
    planet_load: object = None
    fuel_give: object = None
    fuel_target: object = None
    tow: int = 0
    owner: str = ""
    pair_id: str = ""
    pair_role: str = ""
    enemy: int = 0

    @property
    def has_cargo(self) -> bool:
        return bool(self.load or self.unload or self.planet_load)


def _task_get(task, name, default=None):
    if isinstance(task, Mapping):
        return task.get(name, default)
    return getattr(task, name, default)


def _task_view(task) -> _TaskView:
    speed = _task_get(task, "speed", None)
    return _TaskView(
        ship_id=_as_int(_task_get(task, "ship_id", 0), 0),
        role=_as_text(_task_get(task, "role", "")),
        assigned_role=_as_text(_task_get(task, "assigned_role", "")),
        mission=_as_int(_task_get(task, "mission", 0), 0),
        speed=None if speed is None else _as_int(speed, 0),
        reason=_as_text(_task_get(task, "reason", "")).lower(),
        target_id=_as_int(_task_get(task, "target_id", 0), 0),
        enemy=_as_int(_task_get(task, "enemy", 0), 0),
        load=_task_get(task, "load", None),
        unload=_task_get(task, "unload", None),
        planet_load=_task_get(task, "planet_load", None),
        fuel_give=_task_get(task, "fuel_give", None),
        fuel_target=_task_get(task, "fuel_target", None),
        tow=_as_int(_task_get(task, "tow", _task_get(task, "tow_id", 0)), 0),
        owner=_as_text(_task_get(task, "owner", "")).lower(),
        pair_id=_as_text(_task_get(task, "pair_id", "")),
        pair_role=_as_text(_task_get(task, "pair_role", "")).lower(),
    )


def _role_of(entry) -> str:
    if entry is None:
        return ""
    if isinstance(entry, str):
        return entry
    if isinstance(entry, Mapping):
        return _as_text(entry.get("role", ""))
    return _as_text(getattr(entry, "role", ""))


def _role_candidates(
    contract: ShipContract, view: _TaskView, assignments
) -> tuple[str, ...]:
    """Every role that may describe the task, in priority order, unique.

    The allocator (``assignments[ship_id].role``) is only one opinion: a
    first-wave scout may be labelled ``logistics``/``refuel`` there while the
    task itself is a legitimate ``scout`` cycle, and a terraformer/freighter
    may be labelled ``colonizer`` while the task is support/transport.  The
    contract check therefore tries all of them and accepts the task when at
    least one candidate passes.
    """
    roles: list[str] = []
    if isinstance(assignments, Mapping):
        entry = assignments.get(contract.ship_id)
        if entry is None:
            entry = assignments.get(str(contract.ship_id))
        roles.append(_role_of(entry))
    roles.append(view.assigned_role)
    roles.append(view.role)
    seen: set[str] = set()
    unique: list[str] = []
    for role in roles:
        if role and role not in seen:
            seen.add(role)
            unique.append(role)
    return tuple(unique)


def _target_is_unowned(world, target_id: int) -> bool:
    if world is None or target_id <= 0:
        return False
    try:
        planet = world.planet(target_id)
    except Exception:  # noqa: BLE001 - a test double may lack planet()
        return False
    return planet is not None and getattr(planet, "owner", 0) == 0


def _cargo_keys(value) -> set[int] | None:
    """Integer keys of a cargo mapping, or ``None`` when it is not one."""
    if value is None:
        return set()
    if not isinstance(value, Mapping):
        return None
    keys: set[int] = set()
    for key in value:
        try:
            keys.add(int(key))
        except (TypeError, ValueError):
            return None
    return keys


_CARGO_SLOT_ALIASES = {
    "COL": SHIP_CARGO_COLONISTS,
    "COLONIST": SHIP_CARGO_COLONISTS,
    "COLONISTS": SHIP_CARGO_COLONISTS,
    "F": SHIP_CARGO_FUEL,
    "FUEL": SHIP_CARGO_FUEL,
    "N": PLANET_CARGO_N,
}


def _cargo_slot_keys(value) -> set[int] | None:
    """Cargo slot ids of a mapping, resolving the short TRN aliases.

    ``{"Col": 1}`` is the colonist unload a TRN order uses; the contract
    check must see the same slot id as ``{0x10: 1}``.  An unknown key returns
    ``None`` so a weird task is rejected rather than guessed.
    """
    if value is None:
        return set()
    if not isinstance(value, Mapping):
        return None
    keys: set[int] = set()
    for key in value:
        try:
            keys.add(int(key))
            continue
        except (TypeError, ValueError):
            pass
        alias = _CARGO_SLOT_ALIASES.get(str(key).upper())
        if alias is None:
            return None
        keys.add(alias)
    return keys


def _ship_colonists(world, ship_id: int) -> int | None:
    """Colonists on board *ship_id*, or ``None`` when the world cannot say."""
    if world is None:
        return None
    ships = getattr(world, "ships", None)
    if not isinstance(ships, Mapping):
        return None
    entry = ships.get(ship_id)
    if entry is None:
        entry = ships.get(str(ship_id))
    if entry is None:
        return None
    ship = getattr(entry, "ship", entry)
    return _as_int(getattr(ship, "col", 0), 0)


def _mission11_fuel_only(view: _TaskView) -> bool:
    """True for a narrow mission-11 fuel operation (no cargo/tow/colonize).

    The ship tank (0x0B) and the planet fuel stock (N) are the only cargo
    slots allowed.  Evidence of a real fuel op is a tanker pair role, a fuel
    give/target field, or an explicit fuel load order.  An empty mission-11
    hold with no fuel evidence is not accepted (it would be a general pass).
    """
    if view.mission not in (MISSION_GATHER_FUEL, MISSION_EXPLORE):
        return False
    if view.tow or view.unload:
        return False
    reason = view.reason
    if "explore" in reason or "colonize" in reason or "cargo" in reason:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    return (
        view.pair_role in ("giver", "receiver")
        or view.fuel_give is not None
        or view.fuel_target is not None
        or bool(load_keys)
    )


def _freighter_fuel_op(view: _TaskView) -> bool:
    """True for a legitimate mission-11 fuel operation of a freighter.

    Receiving or handing over fuel is logistics, not a foreign role: the
    tanker planner pairs a dry hull with a fuelled one (``pair_role``
    ``receiver``/``giver``) and a ship at a source loads fuel into the ship
    tank (0x0B) from the planet stock (0x19).  Only that exact hold use is
    accepted: mission 11, no tow, no unload, no explore/colonize cycle and no
    non-fuel cargo slots.  An empty mission-11 hold with a scout label stays
    a violation (the narrow check is not a general scout pass).
    """
    return _mission11_fuel_only(view)


def _terraformer_fuel_op(view: _TaskView) -> bool:
    """True for a legitimate mission-11 fuel operation of a terraformer.

    A dry terraformer may load/wait/receive fuel so it can resume its
    big-need terraform cycle; that is logistics support, not a role change.
    The same narrow evidence as a freighter fuel op is required: mission 11,
    no tow/unload, no explore/colonize/cargo, fuel-slot cargo only (0x0B /
    planet N), and proof via pair/fuel_target/fuel_give/load.
    """
    return _mission11_fuel_only(view)


def _first_wave_fuel_cycle(view: _TaskView) -> bool:
    """True for the allowed mission-11 fuel beam-up of the first wave.

    ``military.fuel_load_tasks`` prepares the scout's fuel before a Hissssss
    attack (ATTENTION.md §3.1): it loads fuel into the ship hold
    (:data:`SHIP_CARGO_FUEL`) from the planet stock (:data:`PLANET_CARGO_N`)
    with no unload and no tanker/tow fields.  That is a permitted use of the
    hold, not a cargo run against the enemy, so only those exact slots and a
    reason naming the fuel load are accepted.
    """
    if view.mission != MISSION_GATHER_FUEL:
        return False
    if view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is not None or view.tow:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    reason = view.reason
    return "fuel" in reason and ("load" in reason or "loading" in reason)


def _first_wave_cargo_cycle(view: _TaskView, role: str) -> bool:
    """True for the allowed scout-coloniser cargo cycle of the first wave.

    :func:`vgap_bot.military.first_wave_tasks` loads a hold of colonists at
    home, drops exactly one on a free planet and beams fuel (missions 1 and
    11).  Those cargo fields are the permitted use of the hold, not a
    cargo/unload run against the enemy, so they are accepted only for the
    ``scout`` role (or ``support`` while beaming fuel) and only when the
    reason names the cycle.  Tanker and tow fields are never part of it.
    """
    if role != "scout" and not (
        role == "support" and view.mission == MISSION_GATHER_FUEL
    ):
        return False
    if view.mission not in (MISSION_EXPLORE, MISSION_GATHER_FUEL):
        return False
    if _first_wave_fuel_cycle(view):
        return True
    reason = view.reason
    # A scout may load only the fuel of its leg (0x0B + planet 0x19) and
    # still fly mission 1: that is the same permitted hold use, not a cargo
    # run.  Any other slot or an unload keeps it a violation.
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if (
        not view.unload
        and not view.tow
        and load_keys is not None
        and planet_keys is not None
        and load_keys.issubset({SHIP_CARGO_FUEL})
        and planet_keys.issubset({PLANET_CARGO_N})
        and (load_keys or planet_keys)
        and "fuel" in reason
        and ("load" in reason or "margin" in reason or "warp" in reason)
    ):
        return True
    if reason.startswith("first wave"):
        return True
    if "beam up fuel" in reason or "drop 1 colonist" in reason:
        return True
    return "load" in reason and "colonists at" in reason


def _first_wave_idle_refuel(view: _TaskView, role: str) -> bool:
    """True for the legitimate mission-11 idle refuel of a first-wave scout.

    ``idle_tasks`` marks a dry scout sitting on its own fuelled planet as
    ``refuel``/``freighter`` while the task itself is only the allowed idle
    beam of fuel (``idle: load fuel at <planet>``).  That is the same
    permitted hold use as :func:`_first_wave_fuel_cycle`, so it is accepted
    whatever role the planner put on it -- but only with mission 11, a reason
    naming the fuel load, fuel-only cargo and no tanker/tow fields.  The
    ``first wave`` reasons are handled by :func:`_first_wave_cargo_cycle`.
    """
    if view.mission != MISSION_GATHER_FUEL:
        return False
    reason = view.reason.lower()
    if "first wave" in reason or "first-wave" in reason:
        return False
    if not (
        "load fuel at" in reason
        or "gather fuel" in reason
        or "refuel at" in reason
    ):
        return False
    if view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is not None or view.tow:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    return role in ("refuel", "freighter", "scout", "support")


def _scout_dry_hold(view: _TaskView, role: str) -> bool:
    """True for a dry scout waiting at warp 0 for a tanker (mission 11).

    ``idle_tasks``/the tanker pass leave a dry hull on a planet with an empty
    tank and mission 11 at speed 0 (``dry: waiting for tanker ...``, ``no
    tanker can reach: write the wait off``): it neither moves nor transfers
    cargo, it only waits to be refuelled.  That is the same legal stationary
    fuel wait already accepted for a freighter/alchemy hull, not a scout or
    cargo job.

    Only the wait reasons are accepted and only fuel slots may appear in the
    hold.  A moving mission 11 without first-wave fuel evidence, a
    tow/unload, an explore/colonize/cargo reason, a non-fuel cargo slot or a
    combat/transport label stays forbidden.
    """
    if role not in _SCOUT_DRY_HOLD_ROLES:
        return False
    if view.mission != MISSION_GATHER_FUEL:
        return False
    if view.speed != 0:
        return False
    if view.tow or view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is not None:
        return False
    reason = view.reason
    if "first wave" in reason or "first-wave" in reason:
        return False
    if not (
        "dry" in reason
        or "waiting for tanker" in reason
        or "write the wait off" in reason
        or "no tanker" in reason
    ):
        return False
    if "explore" in reason or "colonize" in reason or "cargo" in reason:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    return True


def _scout_fuel_receiver(view: _TaskView, role: str) -> bool:
    """True for the receiver half of a tanker pair on a scout contract.

    The tanker pass hands fuel to a dry hull at warp 0: mission 11 with the
    absolute ``fuel_target``, an empty hold, no tow/unload and no cargo.
    That is the same legal fuel wait :func:`_scout_dry_hold` accepts, only
    completed by the tanker.  Rejecting it would drop the receiver and leave
    the giver's paired order unmatched.  The scout label is allowed here
    because the contract itself is a scout; a combat, cargo or first-wave
    task with the same fields is still rejected by the other checks.
    """
    if role not in _SCOUT_DRY_HOLD_ROLES | {"scout"}:
        return False
    if view.mission != MISSION_GATHER_FUEL:
        return False
    if view.speed != 0:
        return False
    if view.tow or view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is None:
        return False
    if view.pair_role != "receiver":
        return False
    reason = view.reason
    if "first wave" in reason or "first-wave" in reason:
        return False
    if "dry" not in reason or "tanker" not in reason:
        return False
    if "explore" in reason or "colonize" in reason or "cargo" in reason:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    return True


def _scout_fuel_flight(
    view: _TaskView, role: str, world=None
) -> bool:
    """True for a one-way flight to a fuel source on a scout contract.

    The rotation sends a low-fuel scout to an own fuelled world with mission
    11 and a waypoint.  It carries no cargo but fuel slots, tows nothing and
    unloads nothing: that is support travel, not a cargo or combat task.  The
    target must be an own world when the world can resolve it.
    """
    if role not in ("refuel", "support", "scout", "garrison"):
        return False
    if view.mission != MISSION_GATHER_FUEL:
        return False
    if view.speed is None or view.speed <= 0:
        return False
    if view.tow or view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is not None:
        return False
    reason = view.reason
    if "first wave" in reason or "first-wave" in reason:
        return False
    if "fuel" not in reason:
        return False
    if "explore" in reason or "colonize" in reason or "cargo" in reason:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    if world is not None and view.target_id > 0:
        try:
            planet = world.planet(view.target_id)
        except Exception:  # noqa: BLE001 - a test double may lack planet()
            planet = None
        if planet is not None:
            owner = _as_int(
                getattr(planet, "owner", getattr(planet, "pNum", 0)), 0
            )
            player = _as_int(getattr(world, "player", 0), 0)
            if owner != player:
                return False
    return True


def _scout_hisss_allows(view: _TaskView, role: str) -> bool:
    """True for the Lizard Hissssss mission of a scout.

    Hisss (mission 9) is the Lizards' economic racial mission, not a role
    change: it parks a fuelled ship over a planet to raise its income
    (expert rule E3).  It carries no cargo, no tanker fields and no tow, so
    it is accepted for ``scout``/``hisser`` only; a transport, cargo or
    combat task with a Hisss reason is still rejected by the other checks.
    """
    if view.mission != MISSION_SPECIAL:
        return False
    if "hisss" not in view.reason:
        return False
    if view.has_cargo:
        return False
    if view.fuel_give is not None or view.fuel_target is not None or view.tow:
        return False
    return role in ("scout", "hisser")


def _first_wave_colonist_cycle(
    view: _TaskView, role: str, world
) -> bool:
    """True for the first-wave colony cycle, whatever label it carries.

    :func:`vgap_bot.military.first_wave_tasks` loads a hold of colonists,
    drops exactly one on a free planet and beams fuel (missions 1 and 11).
    The allocator labels the hull ``colonizer`` (it is carrying colonists),
    which used to hit :data:`_FIRST_WAVE_FORBIDDEN_ROLES` before the cargo
    cycle was checked.  Only the real cycle passes: missions 1/11 (never a
    sweep or a combat mission), no tow/tanker fields, colonist/fuel cargo
    slots only, and for the field-less ``carry`` leg the ship record must
    really hold colonists.
    """
    if role not in _FIRST_WAVE_COLONIST_ROLES:
        return False
    if view.mission not in (MISSION_EXPLORE, MISSION_GATHER_FUEL):
        return False
    if view.tow or view.fuel_give is not None or view.fuel_target is not None:
        return False
    reason = view.reason
    load_keys = _cargo_slot_keys(view.load)
    planet_keys = _cargo_slot_keys(view.planet_load)
    unload_keys = _cargo_slot_keys(view.unload)
    if load_keys is None or planet_keys is None or unload_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_COLONISTS, SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_COLONISTS, PLANET_CARGO_N}):
        return False
    if not unload_keys.issubset({SHIP_CARGO_COLONISTS}):
        return False
    if "first wave" in reason or "first-wave" in reason:
        if "colon" not in reason:
            return False
        if view.mission == MISSION_GATHER_FUEL:
            # The only colonist use of mission 11 is the one-colonist drop
            # that turns into the fuel beam-up; a bare load is a cargo run.
            return (
                unload_keys == {SHIP_CARGO_COLONISTS}
                and "drop 1 colonist" in reason
            )
        colonist_fields = bool(
            load_keys & {SHIP_CARGO_COLONISTS}
            or planet_keys & {PLANET_CARGO_COLONISTS}
        )
        if colonist_fields:
            return "load" in reason and "colonists at" in reason
        # The carry leg has no cargo fields: the hold was loaded earlier.
        # The reason names the colonists, the ship record must confirm them.
        if not ("carry" in reason and view.target_id > 0):
            return False
        colonists = _ship_colonists(world, view.ship_id)
        return colonists is not None and colonists > 0
    # Without the first-wave wording only a real colony delivery passes: the
    # scout lands colonists it actually carries on an own world (paired
    # absolute 0x10 debit + 0x08 unload).  A foreign target, another cargo
    # type or a ship without colonists stays a violation.
    if view.mission != MISSION_EXPLORE:
        return False
    if unload_keys != {SHIP_CARGO_COLONISTS}:
        return False
    if world is not None and view.target_id > 0:
        try:
            target = world.planet(view.target_id)
        except Exception:  # noqa: BLE001 - a test double may lack planet()
            target = None
        if target is not None:
            owner = _as_int(
                getattr(target, "owner", getattr(target, "pNum", 0)), 0
            )
            player = _as_int(getattr(world, "player", 0), 0)
            if owner not in (0, player):
                # Colonists only go to a free world (claim) or our own
                # colony (reinforcement), never to another race's planet.
                return False
    colonists = _ship_colonists(world, view.ship_id)
    if colonists is None or colonists <= 0:
        return False
    return "unload" in reason and ("colon" in reason or "suppl" in reason)


def _scout_intercept_cycle(view: _TaskView, role: str) -> bool:
    """True for an armed scout's intercept of a visible enemy ship.

    User rule: a scout that sees an enemy ship sets mission 8 (INTERCEPT)
    and Primary Enemy (0x05) to the contact's race (owner).  The evidence
    is the mission, a positive target and enemy, and a reason that names the
    intercept and the contact.  The hold may only carry the leg fuel
    (ship 0x0B + planet 0x19); a cargo run, an unload or a tow is not an
    intercept.
    """
    if role not in ("scout", "first_wave_scout", "interceptor"):
        return False
    if view.mission != _MISSION_INTERCEPT:
        return False
    if view.target_id <= 0 or view.enemy <= 0:
        return False
    if (
        view.tow
        or view.unload
        or view.fuel_give is not None
        or view.fuel_target is not None
    ):
        return False
    reason = view.reason
    if "intercept" not in reason:
        return False
    if "enemy" not in reason and "contact" not in reason:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    return True


def _first_wave_allows(
    contract: ShipContract, view: _TaskView, role: str, world=None
) -> bool:
    if _scout_hisss_allows(view, role):
        return True
    if _scout_intercept_cycle(view, role):
        # A visible enemy turns an armed scout into a fighter: mission 8
        # with the primary enemy is its legal answer, not a role change.
        return True
    if _first_wave_idle_refuel(view, role):
        return True
    if _scout_dry_hold(view, role):
        # A parked mission-11 fuel wait moves nowhere and transfers nothing:
        # it is support holding, not a scout or cargo task.
        return True
    if _scout_fuel_receiver(view, role):
        # The same wait completed by the tanker: keep the receiver so the
        # giver's paired fuel order stays balanced.
        return True
    if _scout_fuel_flight(view, role, world):
        # A one-way leg to an own fuel source is the same support travel,
        # not a cargo run: no unload, no tow, fuel slots only.
        return True
    # The real colony cycle is a scout job whatever label the allocator put
    # on it (colonizer/logistics); it is checked before the forbidden table.
    if _first_wave_colonist_cycle(view, role, world):
        return True
    if role in _FIRST_WAVE_FORBIDDEN_ROLES:
        return False
    if view.mission in (_MISSION_KILL, _MISSION_INTERCEPT, _MISSION_TOW):
        return False
    if view.fuel_give is not None or view.fuel_target is not None or view.tow:
        return False
    if view.has_cargo and not _first_wave_cargo_cycle(view, role):
        return False
    if view.mission not in (
        MISSION_EXPLORE,
        MISSION_SENSOR_SWEEP,
        MISSION_GATHER_FUEL,
        0,
    ):
        return False
    if role == "support":
        # Support travel/refuel is tolerated; cargo and colonisation are not.
        if view.mission not in (MISSION_EXPLORE, MISSION_GATHER_FUEL):
            return False
        reason = view.reason
        if "colonize" in reason or "cargo" in reason or "unload" in reason:
            return False
        return True
    if role == "scout" and view.mission == MISSION_SENSOR_SWEEP:
        # Sensor sweep is a real scout recon mission (no cargo/tow/colonize).
        reason = view.reason
        if "colonize" in reason or "cargo" in reason or "unload" in reason:
            return False
        return True
    if role and role not in contract.allowed_task_roles:
        return False
    return True


def _terraformer_allows(
    contract: ShipContract, view: _TaskView, role: str, world
) -> bool:
    if role in _TERRAFORMER_FORBIDDEN_ROLES and not _terraformer_fuel_op(view):
        return False
    if _terraformer_fuel_op(view):
        # A proven mission-11 fuel op is support logistics, not a role change.
        # The planner may label it refuel/scout while loading/waiting/receiving
        # fuel; the evidence (fuel-only slots, no tow/unload/explore/colonize,
        # pair/fuel_target/fuel_give/load) is the gate, not the label.
        if role in _COMBAT_TASK_ROLES or role in {
            "freighter",
            "transport",
            "colonizer",
            "logistics",
            "tanker",
            "attacker",
            "interceptor",
            "defender",
            "escort",
        }:
            return False
        allowed = set(contract.allowed_task_roles) | {"support", "refuel", "garrison", "scout"}
        if role and role not in allowed:
            return False
        # Mission 1 is the travel leg of the same fuel operation (the hull
        # may carry fuel for a long reposition); the evidence above already
        # ruled out explore/colonize/cargo abuse.
        return view.mission in (MISSION_GATHER_FUEL, MISSION_EXPLORE)
    allowed = set(contract.allowed_task_roles)
    if view.mission == 0:
        allowed.add("garrison")
    if role and role not in allowed:
        return False
    if view.mission == _MISSION_COLONIZE:
        return False
    if view.has_cargo:
        return False
    reason = view.reason
    if "colonize" in reason or "cargo" in reason:
        return False
    if "unowned" in reason and "explore" in reason:
        return False
    if view.mission not in (MISSION_EXPLORE, MISSION_GATHER_FUEL, 0):
        return False
    if view.mission == MISSION_EXPLORE and _target_is_unowned(world, view.target_id):
        return False
    return True


def _freighter_dry_hold(view: _TaskView, role: str) -> bool:
    """True for a dry freighter waiting at warp 0 for fuel.

    ``idle_tasks``/the tanker pass leave a dry hull on a hold (``idle: dry
    defender at ...``, ``dry: waiting for tanker ...``, ``write the wait
    off ...``) with mission 1/0/11 and speed 0.  That is support holding,
    not a cargo or scout job: the hull does not move, carries no cargo but
    fuel, and never tows/unloads.  A moving explore leg under the same
    reason, or a ``scout`` label, stays a violation.
    """
    if role not in _FREIGHTER_DRY_HOLD_ROLES:
        return False
    if view.mission not in (0, MISSION_EXPLORE, MISSION_GATHER_FUEL):
        return False
    if view.speed != 0:
        return False
    if view.tow or view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is not None:
        return False
    reason = view.reason
    if "first wave" in reason or "first-wave" in reason:
        return False
    if not (
        "dry" in reason
        or "waiting for tanker" in reason
        or "write the wait off" in reason
    ):
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset({SHIP_CARGO_FUEL}):
        return False
    if not planet_keys.issubset({PLANET_CARGO_N}):
        return False
    return True


def _freighter_allows(contract: ShipContract, view: _TaskView, role: str) -> bool:
    if role in _COMBAT_TASK_ROLES:
        return False
    if view.mission in (_MISSION_KILL, _MISSION_INTERCEPT):
        return False
    if view.tow:
        # A freighter contract is cargo/logistics, not a tug job.
        return False
    reason = view.reason
    if "first wave" in reason or "first-wave" in reason:
        return False
    cargo = view.has_cargo
    colonist = (
        "coloniz" in reason
        or "colonist" in reason
        or ("carrying" in reason and "colonists" in reason)
    )
    # An empty freighter never runs an explore-sector cycle, whatever role
    # the allocator put on it: cargo or a colonist reason makes it legit.
    if "explore sector" in reason and not cargo and not colonist:
        return False
    # A colony flight of a coloniser/logistics/transport is legitimate even
    # without cargo fields: the reason names the colonists it carries.
    if (
        role in ("colonizer", "logistics", "transport")
        and view.mission in (MISSION_EXPLORE, _MISSION_COLONIZE)
        and (cargo or colonist)
    ):
        return True
    if role == "scout" and view.mission == MISSION_EXPLORE and not cargo:
        return False
    if view.mission == _MISSION_COLONIZE and not cargo:
        return False
    # A mission-11 fuel transfer is the freighter's own logistics work, even
    # when a rotation left a foreign label on the hull: the tanker pair or the
    # fuel-only cargo slots are the evidence, never the label alone.
    if _freighter_fuel_op(view):
        return True
    # A dry hold at warp 0 (waiting for a tanker / written-off wait) is
    # support, not a scout or cargo run; a moving leg is not.
    if _freighter_dry_hold(view, role):
        return True
    allowed = set(contract.allowed_task_roles) | {"tanker", "garrison"}
    if role and role not in allowed:
        return False
    return True


_ALCHEMY_SUPPLY_KEYS = frozenset({0x0F, 0x1E})


def _alchemy_supplies_only(view: _TaskView) -> bool:
    """True when cargo fields carry only supplies for alchemy conversion.

    The alchemy hull may load/keep supplies at its own world to convert
    them; any other cargo (minerals, colonists, fuel transfer fields used as
    transport) is not part of that role.
    """
    if view.unload:
        # Unloading is handled by the alchemy cargo pass, not by a contract
        # task that moves cargo elsewhere.
        return False

    def keys(value):
        if value is None:
            return set()
        if not isinstance(value, Mapping):
            return None
        out = set()
        for key in value:
            try:
                out.add(int(key))
            except (TypeError, ValueError):
                text = str(key).upper()
                if text in {"S", "SUPPLIES"}:
                    out.add(0x0F)
                else:
                    return None
        return out

    load_keys = keys(view.load)
    planet_keys = keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    if not load_keys.issubset(_ALCHEMY_SUPPLY_KEYS):
        return False
    if not planet_keys.issubset(_ALCHEMY_SUPPLY_KEYS | {0x1E}):
        return False
    # Must be an actual supplies operation, not an empty/no-op disguised.
    return bool(load_keys or planet_keys)


def _alchemy_fuel_op(view: _TaskView) -> bool:
    """True for a legitimate mission-11 fuel operation of an alchemy ship.

    A dry alchemy hull may load/wait/receive fuel so it can resume its own
    supplies-conversion cycle; that is logistics support, not a role change.
    The same narrow evidence as other mission-11 fuel ops is required:
    mission 11, no tow/unload, no explore/colonize/cargo reason, fuel-slot
    cargo only (ship 0x0B / planet N), and proof via pair/fuel_target/
    fuel_give/load.
    """
    return _mission11_fuel_only(view)


def _alchemy_fuel_hold(view: _TaskView, role: str) -> bool:
    """True for a stationary mission-11 fuel wait of an alchemy hull.

    The hull parks on its own world with an empty tank and no tanker pair
    yet: the task is only ``mission 11, warp 0`` (no load/give/target), so
    :func:`_mission11_fuel_only` has no evidence and used to reject it.
    Waiting still is not a role change: it neither moves nor transfers
    cargo.  A moving mission 11, a tow/unload, an explore/colonize/cargo
    reason or a non-fuel cargo slot stays forbidden.
    """
    if view.mission != MISSION_GATHER_FUEL:
        return False
    if view.speed != 0:
        return False
    if view.tow or view.unload:
        return False
    if view.fuel_give is not None or view.fuel_target is not None:
        return False
    reason = view.reason
    if "explore" in reason or "colonize" in reason or "cargo" in reason:
        return False
    load_keys = _cargo_keys(view.load)
    planet_keys = _cargo_keys(view.planet_load)
    if load_keys is None or planet_keys is None:
        return False
    fuel_only = load_keys.issubset({SHIP_CARGO_FUEL}) and planet_keys.issubset(
        {PLANET_CARGO_N}
    )
    supplies_only = load_keys.issubset({0x0F}) and planet_keys.issubset(
        {0x0F, 0x1E}
    )
    if not (fuel_only or supplies_only):
        # A mixed hold (fuel and supplies in one mission-11 load) is a cargo
        # transfer, not a wait.
        return False
    return role in _ALCHEMY_HOLD_ROLES


def _alchemy_allows(contract: ShipContract, view: _TaskView, role: str) -> bool:
    if role in _COMBAT_TASK_ROLES:
        return False
    if view.mission not in (MISSION_GATHER_FUEL, MISSION_GATHER_SUPPLIES, 0):
        return False
    if view.tow:
        return False
    if _alchemy_fuel_hold(view, role):
        # A warp-0 mission-11 wait uses no hold and moves nowhere: it is the
        # hull's own refuel hold, not a cargo or combat task.
        return True
    if _alchemy_fuel_op(view):
        # A proven mission-11 fuel op is logistics support for the hull's own
        # alchemy cycle. The label may be refuel/support/scout/garrison; the
        # fuel-only evidence is the gate, not the label.
        if role in {
            "freighter",
            "transport",
            "colonizer",
            "logistics",
            "tanker",
            "attacker",
            "interceptor",
            "defender",
            "escort",
            "hisser",
            "minelayer",
            "sweeper",
        }:
            return False
        allowed = set(contract.allowed_task_roles) | {
            "support",
            "refuel",
            "garrison",
            "scout",
            "alchemy",
        }
        if role and role not in allowed:
            return False
        return True
    if view.has_cargo:
        # Alchemy converts supplies on its own world; allow only supply cargo.
        if view.mission != MISSION_GATHER_SUPPLIES or not _alchemy_supplies_only(view):
            return False
    allowed = set(contract.allowed_task_roles)
    if view.mission == 0:
        allowed.add("garrison")
    if role and role not in allowed:
        return False
    # Gather-supplies is the alchemy conversion cycle, not exploration.
    if view.mission == MISSION_GATHER_SUPPLIES:
        reason = view.reason
        if "colonize" in reason or "transport" in reason:
            return False
    return True


def _is_evac_flight(view: _TaskView, world) -> bool:
    """A temporary officer evacuation, legal for every contract role.

    The reason must name the evacuation, the hold must not be abused as a
    cargo/tanker/tow run and the destination must be an own planet when it can
    be resolved.  Whether the threat really exists is the convergence audit's
    job (``C_EMERGENCY_EVIDENCE``): a rogue evac without a threat stays an
    orphan there, not here.
    """
    reason = view.reason
    if "evac" not in reason and "evacuat" not in reason:
        return False
    if view.has_cargo or view.tow:
        return False
    if view.fuel_give is not None or view.fuel_target is not None:
        return False
    if view.target_id <= 0:
        return False
    if world is not None:
        try:
            planet = world.planet(view.target_id)
        except Exception:  # noqa: BLE001 - a test double may lack planet()
            planet = None
        if planet is not None:
            player = _as_int(getattr(world, "player", 0), 0)
            owner = _as_int(
                getattr(planet, "owner", getattr(planet, "pNum", 0)), 0
            )
            if owner != player:
                return False
    return True


def contract_allows_task(
    contract: ShipContract | None, task, assignments=None, world=None
) -> bool:
    """True when *task* is compatible with *contract* (pure function).

    ``None`` (no contract) allows everything.  The task is checked against
    every role candidate, in order: ``assignments[ship_id].role``,
    ``task.assigned_role``, ``task.role`` (duplicates removed).  A role
    specific check runs for each candidate and the task is allowed when at
    least one candidate passes -- the allocator may label a legitimate
    first-wave/colony/terraform task with another role, while the hard bans
    inside each check still reject combat, tanker/tow, cargo and colonize
    abuse.  An unknown contract role rejects the task; a weird task object
    never raises, it is rejected.
    """
    if contract is None:
        return True
    if not isinstance(contract, ShipContract):
        return False
    try:
        view = _task_view(task)
        if _is_evac_flight(view, world):
            # The officer directive suspends the contract for one flight, it
            # does not change it: the ship keeps its role and returns to it
            # as soon as the threat is gone.
            return True
        if contract.role == ROLE_OTHER:
            # No role-specific ban; global upper rules are enforced elsewhere.
            return True
        if contract.role in (ROLE_FIRST_WAVE_SCOUT, ROLE_SCOUT):
            # The allocator label never launders a foreign task: a scout
            # contract may not carry a transport/freighter/combat role.  The
            # only exceptions are the real mission-11 fuel cycle, which
            # military labels ``freighter`` on a scout, and the first-wave
            # colony cycle, which it labels ``colonizer``.
            if view.role in _SCOUT_HARD_FORBIDDEN_ROLES:
                fuel_cycle = view.mission == MISSION_GATHER_FUEL and (
                    _first_wave_idle_refuel(view, view.role)
                    or _first_wave_fuel_cycle(view)
                )
                colonist_cycle = _first_wave_colonist_cycle(
                    view, view.role, world
                )
                if not fuel_cycle and not colonist_cycle:
                    return False
        roles = _role_candidates(contract, view, assignments) or ("",)
        for role in roles:
            if contract.role in (ROLE_FIRST_WAVE_SCOUT, ROLE_SCOUT):
                allowed = _first_wave_allows(contract, view, role, world)
            elif contract.role == ROLE_TERRAFORMER:
                allowed = _terraformer_allows(contract, view, role, world)
            elif contract.role == ROLE_FREIGHTER:
                allowed = _freighter_allows(contract, view, role)
            elif contract.role == ROLE_ALCHEMY:
                allowed = _alchemy_allows(contract, view, role)
            else:
                return False
            if allowed:
                return True
        return False
    except Exception:  # noqa: BLE001 - a weird task must never stop the planner
        return False


def filter_tasks_by_contracts(
    world, tasks, assignments, book: ContractBook, phase: str
) -> tuple[list, list[dict]]:
    """Split *tasks* into (allowed, violations), keeping the input order.

    A violation has exactly the keys ``ship_id``, ``contract_role``,
    ``task_role``, ``mission`` and ``reason``.  ``task_role`` is the first
    role candidate; the reason names every candidate because none of them is
    allowed.  Ships without a contract and ``other`` contracts are always
    allowed.  ``world`` may be ``None`` and ``phase`` is accepted for the
    caller's bookkeeping (it does not change the per-contract rules).
    """
    kept: list = []
    violations: list[dict] = []
    assignments_map = assignments if isinstance(assignments, Mapping) else {}
    for task in tasks or ():
        view = _task_view(task)
        contract = book.get(view.ship_id) if book is not None else None
        if contract is None or contract.role == ROLE_OTHER:
            kept.append(task)
            continue
        if contract_allows_task(contract, task, assignments_map, world):
            kept.append(task)
            continue
        candidates = _role_candidates(contract, view, assignments_map) or ("",)
        task_role = candidates[0]
        violations.append(
            {
                "ship_id": view.ship_id,
                "contract_role": contract.role,
                "task_role": task_role,
                "mission": view.mission,
                "reason": (
                    f"contract {contract.role} forbids role "
                    f"'{task_role}'/mission {view.mission} "
                    f"(roles={','.join(candidates)})"
                ),
            }
        )
    return kept, violations


# ---------------------------------------------------------------------------
# Explicit role transitions
# ---------------------------------------------------------------------------
#: The only allowed role changes (L1 explicit transitions).  A contract is
#: immutable otherwise; ``other`` is the reserve role everything may return
#: to and the only role that may be specialised again.  A first-wave scout
#: must pass through :data:`ROLE_SCOUT` -- the stage cannot be skipped -- and
#: ``scout -> other`` only happens through an explicit call; nothing in this
#: module transitions automatically.
ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    ROLE_FIRST_WAVE_SCOUT: (ROLE_SCOUT,),
    ROLE_SCOUT: (ROLE_OTHER,),
    ROLE_TERRAFORMER: (ROLE_OTHER,),
    ROLE_FREIGHTER: (ROLE_OTHER,),
    ROLE_ALCHEMY: (ROLE_OTHER,),
    ROLE_OTHER: (
        ROLE_FIRST_WAVE_SCOUT,
        ROLE_SCOUT,
        ROLE_TERRAFORMER,
        ROLE_FREIGHTER,
        ROLE_ALCHEMY,
    ),
}


def transition_contract(
    book: ContractBook,
    ship_id: int,
    to_role: str,
    *,
    turn: int,
    reason: str,
    rule_ref: str = "L1:explicit-transition",
    phase: str | None = None,
) -> ShipContract | None:
    """Explicitly move one ship to *to_role*, logging the transition.

    Returns the new contract, or ``None`` (book untouched) when the ship has
    no contract or the change is not in :data:`ALLOWED_TRANSITIONS`.

    ``phase`` is the phase stored on the new contract.  When it is omitted
    the phase comes from :func:`_contract_for_role` applied to the current
    phase of the contract; a caller moving ``first_wave_scout -> scout``
    passes the current ``active_phase`` (colonization/logistics) so a stale
    ``recon`` phase does not stick.  The original ``created_turn`` is kept
    and the reason is written to ``note`` and to ``book.history[ship_id]``.
    """
    if book is None:
        return None
    current = book.get(ship_id)
    if current is None or to_role not in ROLE_NAMES:
        return None
    if to_role not in ALLOWED_TRANSITIONS.get(current.role, ()):
        return None
    contract_phase, owner, allowed_roles, allowed_missions, note = (
        _contract_for_role(
            to_role,
            current.phase if phase is None else phase,
            note=_as_text(reason),
        )
    )
    updated = replace(
        current,
        role=to_role,
        phase=contract_phase,
        owner=owner,
        allowed_task_roles=allowed_roles,
        allowed_missions=allowed_missions,
        note=note,
    )
    book.ships[ship_id] = updated
    book.history.setdefault(ship_id, []).append(
        {
            "from_role": current.role,
            "to_role": to_role,
            "turn": _as_int(turn, 0),
            "reason": _as_text(reason),
            "rule_ref": _as_text(rule_ref),
        }
    )
    return updated
