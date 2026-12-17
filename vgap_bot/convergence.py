"""Independent convergence audit of the two rule trees.

The corpus model (``ATTENTION.md`` sections 4, 7, 8 and
``RULES-CONSISTENCY-AUDIT.md`` sections 3-4) says every real TRN command must
have a path down from the top goal and an independent path back up to the
same node::

    top_down_obligation(command) == bottom_up_ascent(command)

This module implements the check without trusting ``rule_ref`` labels:

* :func:`derive_obligations` walks the active phase top-down and lists the
  obligations of the turn (first wave, scout cycle, home economy, big-need
  terraforming, logistics, defence, emergency evacuation, bookkeeping);
* :func:`audit_turn` walks every decision bottom-up, maps it to a task/build/
  planet order, checks the hard constraints and compares the reached node
  with the active obligations;
* :func:`apply_gate` optionally removes non-convergent commands in the
  ``strict`` mode (``VGAP_CONVERGENCE_GATE``).

Nothing here changes the planners.  The module is meant to be called from
``PlayerBot._plan`` after ``build_commands``/``ensure_command_decisions`` and
before the TRN is written.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

#: Environment variable selecting the gate mode.
GATE_ENV = "VGAP_CONVERGENCE_GATE"

#: Allowed gate modes: audit only, log only, or remove failing commands.
GATE_MODES = ("off", "warn", "strict")

PHASE_RECON = "recon"
PHASE_COLONIZATION = "colonization"
PHASE_LOGISTICS = "logistics"

PHASES = (PHASE_RECON, PHASE_COLONIZATION, PHASE_LOGISTICS)

#: Phase name -> upper node of the strategy tree.
PHASE_NODES = {
    PHASE_RECON: "P1_recon",
    PHASE_COLONIZATION: "P2_colonization",
    PHASE_LOGISTICS: "P3_logistics",
}

#: Obligation id -> (strategy tree node name, readable node id).
OBLIGATION_NODES = {
    "P1.build_first_wave": ("O_P1_BUILD_FIRST_WAVE", "P1.build_first_wave"),
    "P1.scout_cycle": ("O_P1_SCOUT_CYCLE", "P1.scout_cycle"),
    "P1.home_economy": ("O_P1_HOME_ECONOMY", "P1.home_economy"),
    "P2.terraformer_big_need": (
        "O_P2_TERRAFORMER_BIG_NEED",
        "P2.terraformer_big_need",
    ),
    "P3.logistics_routes": ("O_P3_LOGISTICS_ROUTES", "P3.logistics_routes"),
    "P4.fleet_defense": ("O_P4_FLEET_DEFENSE", "P4.fleet_defense"),
    "X.emergency_evac": ("X_EMERGENCY_EVAC", "X.emergency_evac"),
    "E.bookkeeping": ("O_E_BOOKKEEPING", "E.bookkeeping"),
}

#: Constraint ids used by the ascent checks.
C_FIRST_WAVE_HULL = "C_FIRST_WAVE_HULL"
C_ROLE_CONTRACT = "C_ROLE_CONTRACT"
C_ENGINE_ROLE = "C_ENGINE_ROLE"
C_FUEL_MARGIN = "C_FUEL_MARGIN"
C_TERRAFORMER_BIG_NEED = "C_TERRAFORMER_BIG_NEED"
C_NO_EMPTY_FREIGHTER_SCOUT = "C_NO_EMPTY_FREIGHTER_SCOUT"
C_ATOMIC_TECH = "C_ATOMIC_TECH"
C_EMERGENCY_EVIDENCE = "C_EMERGENCY_EVIDENCE"

#: Violations that mean "this command does not belong to the branch at all"
#: (a ban/authority failure), so the proof is reported as an orphan rather
#: than as a command that merely failed a feasibility check.
ORPHAN_CONSTRAINTS = frozenset(
    {
        C_FIRST_WAVE_HULL,
        C_ROLE_CONTRACT,
        C_ENGINE_ROLE,
        C_TERRAFORMER_BIG_NEED,
        C_NO_EMPTY_FREIGHTER_SCOUT,
        C_ATOMIC_TECH,
        C_EMERGENCY_EVIDENCE,
        "C_AUTHORITY",
        "C_ATOMIC_BUILD",
    }
)

#: TRN order codes grouped by the object they address.
SHIP_CODES = frozenset(range(0x01, 0x13))
PLANET_CODES = frozenset(range(0x15, 0x24))
BASE_CODES = frozenset(range(0x28, 0x37))

CMD_FCODE = 0x01
CMD_SPEED = 0x02
CMD_WAYPOINT = 0x03
CMD_MISSION = 0x04
CMD_BASE_DEFENSE = 0x28
CMD_BASE_BUILD = 0x35

#: Base tech order code -> tech kind.
TECH_CODES = {0x29: "E", 0x2A: "H", 0x2B: "W", 0x36: "T"}
#: Base component store order code -> tech kind.
STORE_CODES = {0x2C: "E", 0x2D: "H", 0x2E: "B", 0x2F: "T"}

#: Ship orders that move a ship (used for the fuel check).
MOVEMENT_CODES = frozenset({CMD_SPEED, CMD_WAYPOINT, CMD_MISSION, 0x0A})

#: Task roles of combat/defence.
COMBAT_ROLES = frozenset(
    {
        "attacker",
        "defender",
        "escort",
        "interceptor",
        "sweeper",
        "minelayer",
        "warship",
        "combat",
    }
)

#: Task roles of freight/logistics.
FREIGHTER_ROLES = frozenset(
    {"freighter", "logistics", "transport", "tanker", "colonizer"}
)

SCOUT_ROLES = frozenset({"first_wave_scout", "scout"})

#: Fallback node ids when ``strategy_tree`` is not importable yet.
_NODE_FALLBACK = {
    name: readable for name, readable in OBLIGATION_NODES.values()
}


# ---------------------------------------------------------------------------
# Public records
# ---------------------------------------------------------------------------
@dataclass
class ConvergenceProof:
    """One command's two-tree proof.

    ``top_path`` is the active downward path, ``bottom_path`` the independent
    upward path, ``meet_node`` the node both reach (``None`` when the command
    is an orphan).  ``violated`` lists the hard constraints it breaks.
    """

    command_index: int | None = None
    actor: dict = field(default_factory=dict)
    code: int = 0
    verdict: str = "fail"
    top_path: list[str] = field(default_factory=list)
    bottom_path: list[str] = field(default_factory=list)
    meet_node: str | None = None
    violated: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass
class TurnConvergence:
    """Aggregated convergence metrics of one turn."""

    commands_total: int = 0
    commands_converged: int = 0
    command_convergence_pct: float = 100.0
    obligations_required: int = 0
    obligations_fulfilled: int = 0
    obligation_coverage_pct: float = 100.0
    orphan_commands: int = 0
    unmet_obligations: int = 0
    failures: list[dict] = field(default_factory=list)
    proofs: list[ConvergenceProof] = field(default_factory=list)
    #: Active obligations that were neither fulfilled nor deferred, with
    #: their top-down reason (so an artifact names the unmet rule).
    unmet_details: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Compact payload for ``turn_summary``/decision inputs.

        The per-command proofs are deliberately left out: they are large and
        live in the decision log.  Failures are kept because they explain the
        ratio.
        """
        return {
            "commands_total": self.commands_total,
            "commands_converged": self.commands_converged,
            "command_convergence_pct": self.command_convergence_pct,
            "obligations_required": self.obligations_required,
            "obligations_fulfilled": self.obligations_fulfilled,
            "obligation_coverage_pct": self.obligation_coverage_pct,
            "orphan_commands": self.orphan_commands,
            "unmet_obligations": self.unmet_obligations,
            "unmet": [
                {
                    "id": item.get("id"),
                    "node_id": item.get("node_id"),
                    "reason": item.get("reason"),
                }
                for item in self.unmet_details
            ],
            "failures": [dict(item) for item in self.failures],
        }


# ---------------------------------------------------------------------------
# Small generic helpers (dict or object records)
# ---------------------------------------------------------------------------
def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Read *name* from a mapping or an attribute-bearing object."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _set(obj: Any, name: str, value: Any) -> None:
    """Write *name* to a mapping or an object."""
    if obj is None:
        return
    if isinstance(obj, dict):
        obj[name] = value
        return
    try:
        setattr(obj, name, value)
    except (AttributeError, TypeError):
        pass


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _lower(value: Any) -> str:
    return _as_str(value).strip().lower()


def _items(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    return []


def _pct(part: int, whole: int) -> float:
    if whole <= 0:
        return 100.0
    return round(100.0 * part / whole, 2)


def _node_id(name: str) -> str:
    """Resolve a strategy-tree node name, with a readable fallback.

    ``strategy_tree`` is imported lazily: the natural-language tree is
    canonical and the code mirror may not exist yet.  This module must keep
    working (with readable node ids) either way.
    """
    fallback = _NODE_FALLBACK.get(name, name)
    try:
        from . import strategy_tree as st
    except Exception:  # noqa: BLE001 - optional code mirror
        return fallback
    value = getattr(st, name, None)
    if value is None:
        return fallback
    if isinstance(value, str):
        return value
    for attribute in ("id", "node_id", "name"):
        text = getattr(value, attribute, None)
        if isinstance(text, str) and text:
            return text
    return str(value)


def _obligation_node(obligation_id: str) -> str:
    name = OBLIGATION_NODES.get(obligation_id, (None, obligation_id))[0]
    if name is None:
        return obligation_id
    return _node_id(name)


def _tree_path(node_id: str) -> list[str]:
    """Real root-to-node path from the strategy tree (empty when unknown)."""
    try:
        from . import strategy_tree as st

        return list(reversed(st.path_to_root(node_id)))
    except Exception:  # noqa: BLE001 - unknown node or no code mirror
        return []


# ---------------------------------------------------------------------------
# Gate mode and phase
# ---------------------------------------------------------------------------
def convergence_mode() -> str:
    """Gate mode from ``VGAP_CONVERGENCE_GATE`` (``off|warn|strict``).

    ``warn`` is the default: the audit is always logged but never changes the
    commands unless the operator asks for ``strict``.
    """
    value = _lower(os.environ.get(GATE_ENV, "warn"))
    return value if value in GATE_MODES else "warn"


def _owned(world: Any, name: str) -> list:
    return _items(_get(world, name, None))


def _owned_planets(world: Any) -> list:
    """Owned planets from the list or, failing that, the planet mapping."""
    planets = _owned(world, "owned_planets")
    if planets:
        return planets
    raw = _get(world, "planets", None)
    if isinstance(raw, dict):
        values = list(raw.values())
    else:
        values = _items(raw)
    player = _as_int(_get(world, "player", 0))
    return [planet for planet in values if _planet_owner(planet) == player]


def _owned_bases(world: Any) -> list:
    """Owned starbases from the list or the base mapping."""
    bases = _owned(world, "owned_bases")
    if bases:
        return bases
    raw = _get(world, "bases", None)
    if isinstance(raw, dict):
        values = list(raw.values())
    else:
        values = _items(raw)
    player = _as_int(_get(world, "player", 0))
    return [
        base
        for base in values
        if _as_int(_get(base, "pNum", _get(base, "owner", 0))) == player
    ]


def _first_wave_need(world: Any) -> int:
    if world is None:
        return 0
    try:
        from .military import first_wave_need

        return max(0, _as_int(first_wave_need(world)))
    except Exception:  # noqa: BLE001 - a partial world has no wave count
        return 0


def active_phase(world, economy=None, military=None) -> str:
    """The active phase of the turn.

    ``recon`` while the first wave still needs hulls (or the contract phase
    says so), otherwise the phase from :mod:`vgap_bot.ship_contracts`
    (``colonization``/``logistics``).  A partial world without contracts
    falls back to a deterministic planet-count rule.
    """
    if world is None:
        return PHASE_RECON
    if _first_wave_need(world) > 0:
        return PHASE_RECON
    explicit = _lower(
        _get(military, "contract_phase", None)
        or _get(military, "phase", None)
    )
    if explicit == PHASE_RECON:
        return PHASE_RECON
    try:
        from .ship_contracts import active_phase as contract_phase

        phase = _lower(contract_phase(world))
        if phase in PHASES:
            return phase
    except Exception:  # noqa: BLE001 - optional contract layer
        pass
    if explicit in PHASES:
        return explicit
    owned = _owned(world, "owned_planets")
    return PHASE_COLONIZATION if len(owned) < 3 else PHASE_LOGISTICS


def _phase_node(phase: str) -> str:
    return PHASE_NODES.get(phase, PHASE_NODES[PHASE_RECON])


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------
def _contract_ships(contracts: Any) -> dict:
    """Ship id -> contract mapping from a book, a dict or a list."""
    if contracts is None:
        return {}
    ships = _get(contracts, "ships", None)
    if isinstance(ships, dict):
        return ships
    if isinstance(contracts, dict):
        return contracts
    items = _items(contracts)
    result: dict = {}
    for item in items:
        ship_id = _as_int(_get(item, "ship_id", 0))
        if ship_id > 0:
            result[ship_id] = item
    return result


def _contract_ship_owned(world: Any, contract: Any) -> bool:
    """True when the contract's ship is still an owned ship this turn.

    The contract book is persistent; a destroyed ship keeps its old entry
    forever.  Such a contract is not an active obligation -- requiring a task
    for a ship that no longer exists would fail every later turn.  A partial
    plan without ship records keeps the contract (nothing can be proven).
    """
    if world is None:
        return True
    ships = _get(world, "ships", None)
    if not ships:
        # A partial plan without ship records cannot prove the contract dead.
        return True
    ship_id = _as_int(_get(contract, "ship_id", 0))
    if ship_id <= 0:
        return False
    entry = _ship_entry(world, ship_id)
    if entry is None:
        return False
    record = _ship_record(entry)
    owner = _as_int(
        _get(record, "pNum", _get(entry, "owner", 0))
    )
    return owner == _as_int(_get(world, "player", 0))


def _contract_for(contracts: Any, ship_id: int) -> Any:
    ships = _contract_ships(contracts)
    if not ships:
        return None
    contract = ships.get(ship_id)
    if contract is None:
        contract = ships.get(str(ship_id))
    return contract


def _contract_allows(contracts, task, assignments, world) -> bool:
    contract = _contract_for(contracts, _as_int(_get(task, "ship_id", 0)))
    if contract is None:
        return True
    try:
        from .ship_contracts import ShipContract, contract_allows_task

        if isinstance(contract, ShipContract):
            return bool(
                contract_allows_task(contract, task, assignments, world)
            )
    except Exception:  # noqa: BLE001 - a weird task never stops the audit
        return True
    # A duck-typed contract (test double, old book): check the hard fields
    # it exposes instead of rejecting everything.
    role = _task_role(task)
    mission = _task_mission(task)
    allowed_roles = _items(_get(contract, "allowed_task_roles", None))
    allowed_missions = _items(_get(contract, "allowed_missions", None))
    if allowed_roles and role and role not in allowed_roles:
        return False
    if allowed_missions and mission and mission not in allowed_missions:
        return False
    return True


def _load_contracts(turn_plan: Any, contracts: Any) -> Any:
    """Contract book from the caller, the plan, or the persisted state."""
    if contracts is not None:
        return contracts
    military = _get(turn_plan, "military")
    for name in ("contracts", "contract_book"):
        value = _get(military, name, None)
        if value is not None:
            return value
    value = _get(turn_plan, "contracts", None)
    if value is not None:
        return value
    world = _get(turn_plan, "world")
    if world is None:
        return None
    try:
        from .military import MilitarySettings, contract_state_path
        from .ship_contracts import ContractBook

        path = contract_state_path(world, MilitarySettings())
        return ContractBook.load(path)
    except Exception:  # noqa: BLE001 - no RST path in a partial plan
        return None


# ---------------------------------------------------------------------------
# Task / build / planet helpers
# ---------------------------------------------------------------------------
def _task_reason(task: Any) -> str:
    return _lower(_get(task, "reason", ""))


def _task_role(task: Any) -> str:
    role = _lower(_get(task, "role", ""))
    if role:
        return role
    return _lower(_get(task, "assigned_role", ""))


def _task_owner(task: Any) -> str:
    return _lower(_get(task, "owner", ""))


def _task_mission(task: Any) -> int:
    return _as_int(_get(task, "mission", 0))


def _task_has_cargo(task: Any) -> bool:
    for name in ("load", "unload", "planet_load"):
        value = _get(task, name, None)
        if isinstance(value, dict) and any(_as_int(v) for v in value.values()):
            return True
    for name in ("colonists", "supplies", "credits", "tow"):
        if _as_int(_get(task, name, 0)):
            return True
    if _get(task, "fuel_give", None) is not None:
        return True
    if _get(task, "fuel_target", None) is not None:
        return True
    return False


def _is_terraform_task(task: Any) -> bool:
    role = _task_role(task)
    reason = _task_reason(task)
    if "terra" in role or "terraform" in reason:
        return True
    return "terraformer" in role


def _is_terraform_build(build: Any, world: Any = None) -> bool:
    role = _lower(_get(build, "role", ""))
    reason = _lower(_get(build, "reason", ""))
    if "terra" in role or "terraform" in reason:
        return True
    hull = _as_int(_get(build, "hull", 0))
    race = _as_int(_get(world, "player", 0))
    try:
        from .military import is_terraformer

        return bool(is_terraformer(hull, race))
    except Exception:  # noqa: BLE001
        return False


def _is_evac_task(task: Any) -> bool:
    reason = _task_reason(task)
    owner = _task_owner(task)
    role = _task_role(task)
    return (
        "evac" in reason
        or "evacuat" in reason
        or owner in ("emergency", "evac")
        or "evac" in role
    )


def _is_colonise_task(task: Any) -> bool:
    """A colony run: a colonizer role/owner and a planet target.

    Ship 339 carries ``role="transport"`` but ``assigned_role="colonizer"``
    and a ``colonise planet #N`` reason: that is a cargo transfer to a new
    colony, not an empty freighter exploring.  A real freighter explore task
    has no colonizer label and no colonise/colonize reason, so it is not
    matched here.
    """
    if _as_int(_get(task, "target_id", 0)) <= 0:
        return False
    labels = (
        _lower(_get(task, "role", "")),
        _lower(_get(task, "assigned_role", "")),
        _task_owner(task),
        _task_reason(task),
    )
    return any(
        "coloniz" in label or "colonis" in label for label in labels
    )


def _is_combat_task(task: Any) -> bool:
    role = _task_role(task)
    mission = _task_mission(task)
    if role in COMBAT_ROLES:
        return True
    return mission in (4, 8)  # kill / intercept


def _is_freighter_task(task: Any) -> bool:
    role = _task_role(task)
    reason = _task_reason(task)
    if role in SCOUT_ROLES or "first wave" in reason or "first-wave" in reason:
        return False
    if _is_terraform_task(task) or _is_evac_task(task) or _is_combat_task(task):
        return False
    if role in FREIGHTER_ROLES:
        return True
    if _task_has_cargo(task):
        return True
    return _as_int(_get(task, "tow", 0)) > 0


def _planet_id(record: Any) -> int:
    return _as_int(
        _get(record, "id", _get(record, "planet_id", _get(record, "Id", 0)))
    )


def _planet_temperature(planet: Any) -> int:
    return _as_int(
        _get(planet, "temperature", _get(planet, "temp", 0))
    )


def _planet_species(planet: Any) -> int:
    return _as_int(_get(planet, "species", _get(planet, "nrace", 0)))


def _planet_natives(planet: Any) -> int:
    return _as_int(_get(planet, "natives", 0))


def _planet_owner(planet: Any) -> int:
    return _as_int(_get(planet, "owner", _get(planet, "pNum", 0)))


def _threat_strength(threat: Any) -> float:
    """Combat strength of a contact: ``strength`` when set, else firepower.

    Mirrors :func:`vgap_bot.military.threat_strength`: an old Threat record
    or a test double without the field keeps its firepower estimate, and an
    unarmed contact is strength 0.
    """
    try:
        strength = float(_get(threat, "strength", 0) or 0)
    except (TypeError, ValueError):
        strength = 0.0
    if strength > 0:
        return strength
    return float(max(0, _as_int(_get(threat, "firepower", 0))))


def _strength_band(strength: float) -> int:
    """Base severity band of a strength (same bands as the military planner)."""
    try:
        from .military import strength_severity

        return int(strength_severity(strength))
    except Exception:  # noqa: BLE001 - partial import keeps the audit going
        return 0


def _needs_defense(threat: Any) -> bool:
    """True for a contact that really warrants a combat response.

    ``assess_threats`` gives every contact a severity from combat strength
    and distance.  An unarmed freighter close by is still not a military
    threat: strength 0 means nothing that can hurt a ship or a base.  An
    armed contact at severity 2+, a strength in the serious bands, or an
    enemy planet near an owned world does warrant one.
    """
    severity = _as_int(_get(threat, "severity", 0))
    strength = _threat_strength(threat)
    distance = _get(threat, "distance", None)
    kind = _lower(_get(threat, "kind", ""))
    if kind == "planet" and distance is not None and float(distance) <= 100:
        return True
    if strength <= 0:
        return False
    return severity >= 2 or _strength_band(strength) >= 2


def _big_need(planet: Any) -> bool:
    """Owned world with rich natives and a temperature where growth is 0."""
    if _planet_natives(planet) < 10000:
        return False
    if _planet_species(planet) == 5:
        return False
    temperature = _planet_temperature(planet)
    return temperature < 15 or temperature > 84


def _big_need_direction(planet: Any) -> str:
    return "heat" if _planet_temperature(planet) < 15 else "cool"


def _big_need_planets(world: Any) -> list:
    return [planet for planet in _owned_planets(world) if _big_need(planet)]


def _hull_spec(hull: int) -> Any:
    try:
        from .military import HULLS

        return HULLS.get(hull)
    except Exception:  # noqa: BLE001
        return None


def _hull_profile_ok(world: Any, hull: int, role: str = "") -> tuple[bool, str]:
    """First-wave hull limits (mass/cargo/weapons/kind), without engine/beam."""
    spec = _hull_spec(hull)
    if spec is None:
        return False, f"hull {hull} has no known specification"
    mass = _as_int(_get(spec, "mass", 0))
    cargo = _as_int(_get(spec, "cargo", 0))
    weapon = _as_int(_get(spec, "weapon", 0))
    torp = _as_int(_get(spec, "torp", 0))
    bays = _as_int(_get(spec, "bays", 0))
    if mass > 100:
        return False, f"hull {hull} mass {mass} exceeds the first-wave limit 100"
    if cargo <= 0 or cargo > 200:
        return False, f"hull {hull} cargo {cargo} is outside 1..200"
    if weapon > 1 or torp > 0 or bays > 0:
        return False, f"hull {hull} is armed beyond a light scout"
    text = _lower(role)
    if any(
        word in text
        for word in ("transport", "support", "terraformer", "alchemy", "refinery")
    ):
        return False, f"role {role!r} is not a first-wave scout"
    race = _as_int(_get(world, "player", 0))
    try:
        from .military import classify_hull, is_support_hull, is_terraformer

        if is_support_hull(hull, race) or is_terraformer(hull, race):
            return False, f"hull {hull} is a support/terraformer hull"
        if classify_hull(hull) == "transport":
            return False, f"hull {hull} is a transport"
    except Exception:  # noqa: BLE001
        pass
    return True, ""


def _build_first_wave_ok(world: Any, build: Any) -> tuple[bool, str]:
    """True for a real first-wave hull with engine 7 and the best legal beam."""
    hull = _as_int(_get(build, "hull", 0))
    role = _lower(_get(build, "role", ""))
    ok, why = _hull_profile_ok(world, hull, role)
    if not ok:
        return False, why
    engine = _as_int(_get(build, "engine", 0))
    if engine != 7:
        return False, f"hull {hull} uses engine {engine}, first wave needs 7"
    beam = _as_int(_get(build, "beam", 0))
    if not beam:
        return True, ""
    inputs = _get(build, "inputs", {}) or {}
    base_tech = _get(inputs, "base_tech", {}) or {}
    w_tech = _as_int(_get(base_tech, "W", 0))
    if w_tech <= 0:
        # A partial/test-double build has no tech context: only the beam's
        # existence can be checked.
        return True, ""
    try:
        from .military import BEAMS, _pick_scout_beam

        best = _pick_scout_beam(w_tech, [0] * 10)
    except Exception:  # noqa: BLE001 - optional ship-list layer
        return True, ""
    if best and beam != best:
        spec = BEAMS.get(beam)
        best_spec = BEAMS.get(best)
        return False, (
            f"hull {hull} carries beam {beam} "
            f"({spec.name if spec else '?'}), the strongest legal beam at "
            f"Wtech {w_tech} is {best} "
            f"({best_spec.name if best_spec else '?'})"
        )
    return True, ""


def _is_real_build(build: Any) -> bool:
    return bool(_get(build, "order_hull", True))


def _hull_is_logistics(hull: int) -> bool:
    """True for a transport/freighter hull (engine-9 rule scope)."""
    spec = _hull_spec(hull)
    if spec is None:
        return False
    try:
        from .military import classify_hull

        return classify_hull(hull) in ("transport", "freighter")
    except Exception:  # noqa: BLE001
        return _as_int(_get(spec, "cargo", 0)) >= 200


def _find_build(military: Any, base_id: int) -> Any:
    builds = _items(_get(military, "builds", None))
    for build in builds:
        if _as_int(_get(build, "base_id", 0)) == base_id:
            return build
    for build in builds:
        if _as_int(_get(build, "planet_id", 0)) == base_id:
            return build
    return None


def _tech_needed(base: Any, build: Any, kind: str) -> tuple[bool, int, int]:
    """(needed, target level, native level) for one tech order."""
    try:
        from .military import BEAMS, ENGINES, HULLS, TORPS
    except Exception:  # noqa: BLE001
        return False, 0, 0
    if kind == "E":
        spec = ENGINES.get(_as_int(_get(build, "engine", 0)))
        native = _as_int(_get(base, "Etech", 0))
    elif kind == "H":
        spec = HULLS.get(_as_int(_get(build, "hull", 0)))
        native = _as_int(_get(base, "Htech", 0))
    elif kind == "W":
        spec = BEAMS.get(_as_int(_get(build, "beam", 0)))
        native = _as_int(_get(base, "Wtech", 0))
    elif kind == "T":
        spec = TORPS.get(_as_int(_get(build, "torp", 0)))
        native = _as_int(_get(base, "Ttech", 0))
    else:
        return False, 0, 0
    if spec is None:
        return False, 0, native
    target = _as_int(_get(spec, "tech", 0))
    return target > native, target, native


def _base_for(world: Any, base_id: int) -> Any:
    if world is None:
        return None
    bases = _get(world, "bases", None)
    if isinstance(bases, dict):
        base = bases.get(base_id)
        if base is not None:
            return base
    for base in _owned(world, "owned_bases"):
        if _as_int(_get(base, "baseID", _get(base, "id", 0))) == base_id:
            return base
    return None


def _ship_entry(world: Any, ship_id: int) -> Any:
    if world is None:
        return None
    ships = _get(world, "ships", None)
    if isinstance(ships, dict):
        return ships.get(ship_id)
    for entry in _items(ships):
        if _as_int(_get(entry, "id", _get(entry, "ID", 0))) == ship_id:
            return entry
    return None


def _ship_record(entry: Any) -> Any:
    return _get(entry, "ship", entry)


def _ship_is_support_hull(entry: Any) -> bool:
    """True when an owned ship's hull has an alchemy/refinery function.

    Support hulls are driven by the economy, not by a military task, so a
    missing task is not a contract violation for them.  The check is done on
    the hull function (HULLFUNC), never on the hull number alone.
    """
    if entry is None:
        return False
    record = _ship_record(entry)
    try:
        from .military import is_alchemy_ship, is_refinery_ship

        if is_alchemy_ship(record) or is_refinery_ship(record):
            return True
    except Exception:  # noqa: BLE001 - partial ship record (dict/test double)
        pass
    spec = _hull_spec(_ship_hull(entry))
    try:
        return bool(spec.is_alchemy() or spec.is_refinery())
    except Exception:  # noqa: BLE001 - unknown hull has no functions
        return False


def _ship_engine(entry: Any) -> int:
    return _as_int(_get(_ship_record(entry), "eng", 0))


def _ship_hull(entry: Any) -> int:
    hull = _get(entry, "hull", None)
    if hull is not None:
        return _as_int(hull)
    return _as_int(_get(_ship_record(entry), "hull", 0))


def _ship_fuel(entry: Any) -> int:
    return _as_int(_get(_ship_record(entry), "eleN", 0))


def _ship_cargo(entry: Any) -> int:
    """Cargo really aboard an owned ship: hold, colonists and ordnance.

    ``eleN`` is the fuel tank, not cargo: a freighter with a full tank but an
    empty hold is still empty.  The RST stores the hold as ``eleS/eleT/eleD/
    eleM`` (supplies, tri, dur, mol), the colonists as ``col`` and the
    torpedoes as ``fish``; the ``un*``/``trans*`` fields are pending
    unload/transfer orders, not cargo.
    """
    record = _ship_record(entry)
    if record is None:
        return 0
    return sum(
        max(0, _as_int(_get(record, name, 0)))
        for name in ("col", "eleS", "eleT", "eleD", "eleM", "fish")
    )


def _collect_tasks(turn_plan: Any) -> list:
    """Mission-bearing tasks: military tasks and expansion missions."""
    military = _get(turn_plan, "military")
    expansion = _get(turn_plan, "expansion") or _get(military, "expansion")
    tasks = _items(_get(military, "tasks", None))
    tasks.extend(_items(_get(expansion, "missions", None)))
    tasks.extend(_items(_get(expansion, "recalls", None)))
    tasks.extend(_items(_get(expansion, "routes", None)))
    return tasks


def _tasks_for_ship(tasks: list, ship_id: int) -> list:
    return [
        task
        for task in tasks
        if _as_int(_get(task, "ship_id", 0)) == ship_id
    ]


def _one_task_per_ship(tasks: list) -> list:
    """The effective task of every ship: the first planned one wins.

    Plans can carry several candidate records for one hull (a military
    task plus an expansion route/recall the planner did not command this
    turn).  Judging every candidate as if it were an order double-counts
    one ship and can flag a leg that was never written.  The order of
    ``_collect_tasks`` is the planner precedence (military, missions,
    recalls, routes), matching the one-task-per-ship rule.
    """
    seen: set[int] = set()
    result: list = []
    for task in tasks:
        ship_id = _as_int(_get(task, "ship_id", 0))
        if ship_id and ship_id in seen:
            continue
        if ship_id:
            seen.add(ship_id)
        result.append(task)
    return result


def _has_threat_evidence(military: Any, world: Any = None) -> bool:
    """Threat/contact evidence for the emergency branch.

    A non-empty threat list is enough for the skeleton: the real planner
    enriches it with distance/ETA.  Without any contact the emergency node
    is not active and an evac command is an orphan.
    """
    if _items(_get(military, "threats", None)):
        return True
    if _items(_get(world, "enemy_ships", None)):
        return True
    return False


def _combat_task_justified(task: Any, world: Any = None) -> bool:
    """A combat task with real enemy evidence, not a rogue combat order.

    Mission 4/8 needs a positive target and primary enemy and a scout/
    intercept reason.  When the world can resolve the target, its owner
    must be the primary enemy.  A task without target/enemy -- or a combat
    label on an unrelated hull -- stays unjustified, so P4 is not opened by
    it and its own ascent still fails as an orphan.
    """
    if _task_mission(task) not in (4, 8):
        return False
    target_id = _as_int(_get(task, "target_id", 0))
    enemy = _as_int(_get(task, "enemy", 0))
    if target_id <= 0 or enemy <= 0:
        return False
    if _as_int(_get(task, "tow", 0)) > 0:
        return False
    role = _task_role(task)
    reason = _task_reason(task)
    if not (
        role in SCOUT_ROLES
        or "first wave" in reason
        or "first-wave" in reason
        or reason.startswith("intercept")
    ):
        return False
    if world is not None:
        planet = _planet_by_id(world, target_id)
        if planet is not None:
            return _planet_owner(planet) == enemy
        entry = _ship_entry(world, target_id)
        if entry is not None:
            record = _ship_record(entry)
            owner = _as_int(
                _get(record, "pNum", _get(entry, "owner", 0))
            )
            return owner == enemy
    return "enemy" in reason or "contact" in reason


def _defense_required(
    military: Any, phase: str, world: Any = None
) -> bool:
    """P4 is active/required: serious threat or justified combat task.

    Mirrors ``derive_obligations`` so base_defense and other defense commands
    ascend to P4 only when the defense branch is actually required this
    turn.  A justified scout intercept is a real defense response in every
    phase (the user rule sends a scout that sees an enemy into mission 8
    with the primary enemy); a rogue combat order still does not open P4.
    """
    threats = _items(_get(military, "threats", None))
    serious_threats = [threat for threat in threats if _needs_defense(threat)]
    tasks = _items(_get(military, "tasks", None))
    combat_tasks = [
        task for task in tasks if _combat_task_justified(task, world)
    ]
    return bool(serious_threats) or bool(combat_tasks)


def _has_armed_threat(military: Any) -> bool:
    """True when at least one contact can actually shoot (strength > 0)."""
    return any(
        _threat_strength(threat) > 0
        for threat in _items(_get(military, "threats", None))
    )


def _evac_destination_ok(task: Any, world: Any) -> bool:
    """The evacuation names an own planet as its destination."""
    target_id = _as_int(_get(task, "target_id", 0))
    if target_id <= 0:
        return False
    if world is None:
        # A partial plan has no planet records: the positive target is all
        # that can be checked.
        return True
    target = _planet_by_id(world, target_id)
    if target is None:
        return False
    return _planet_owner(target) == _as_int(_get(world, "player", 0))


def _evac_task_valid(task: Any, military: Any, world: Any) -> bool:
    """A real evacuation directive, not any task with the word ``evac``.

    Requires an evac reason, a real armed contact as evidence and an own
    planet as destination.  Without a threat the directive is an orphan
    (``C_EMERGENCY_EVIDENCE``), and a flight to a foreign world does not
    satisfy the emergency obligation.
    """
    if not _is_evac_task(task):
        return False
    reason = _task_reason(task)
    if "evac" not in reason and "evacuat" not in reason:
        return False
    if _task_mission(task) in (4, 8):  # kill / intercept are not a retreat
        return False
    if not _has_armed_threat(military):
        return False
    return _evac_destination_ok(task, world)


#: Map distance at which a contact is close enough to an owned ship or
#: planet to justify an evacuation directive.  These are the same proximity
#: bands ``military._threat_severity`` already uses (80 for ships, 100 for
#: planets), not a new guess.
IMMEDIATE_SHIP_THREAT_DISTANCE = 80
IMMEDIATE_PLANET_THREAT_DISTANCE = 100


def _immediate_threat(military: Any) -> bool:
    """A contact close enough to an owned planet/ship to warrant evacuation.

    ``Threat.distance`` is the distance to the nearest own ship or planet
    (``military.assess_threats``), so a small distance is the explicit
    "immediate" signal.  A contact without a known position has no distance
    and cannot prove immediacy; it stays an ordinary contact that
    ``P4.fleet_defense`` handles.
    """
    for threat in _items(_get(military, "threats", None)):
        distance = _get(threat, "distance", None)
        if distance is None:
            continue
        try:
            distance = float(distance)
        except (TypeError, ValueError):
            continue
        kind = _lower(_get(threat, "kind", ""))
        # An unarmed contact cannot hurt an owned ship or planet: it is a
        # contact to watch, not an evacuation trigger.
        if kind != "planet" and _threat_strength(threat) <= 0:
            continue
        limit = (
            IMMEDIATE_PLANET_THREAT_DISTANCE
            if kind == "planet"
            else IMMEDIATE_SHIP_THREAT_DISTANCE
        )
        if distance <= limit:
            return True
    return False


# ---------------------------------------------------------------------------
# Top-down obligations
# ---------------------------------------------------------------------------
def _obligation(
    obligation_id: str,
    *,
    required: bool,
    fulfilled: bool,
    deferred: bool = False,
    reason: str = "",
    **extra: Any,
) -> dict:
    record = {
        "id": obligation_id,
        "node_id": _obligation_node(obligation_id),
        "required": bool(required),
        "fulfilled": bool(fulfilled),
        "deferred": bool(deferred),
        "reason": reason,
    }
    record.update(extra)
    return record


def _any_base_resources(world: Any) -> bool:
    if world is None:
        return True
    planets = _owned_planets(world)
    if not planets:
        return False
    for planet in planets:
        if _as_int(_get(planet, "supplies", 0)) > 0:
            return True
        if _as_int(_get(planet, "credits", 0)) > 0:
            return True
    return False


def _terraform_target_id(record: Any) -> int:
    """The world a terraformer order serves (build or ship task)."""
    return (
        _as_int(_get(record, "target_planet_id", 0))
        or _as_int(_get(record, "target_id", 0))
        or _as_int(_get(record, "planet_id", 0))
    )


def _terraform_task_target_id(world: Any, task: Any) -> int:
    """Target planet of a terraformer task, falling back to its waypoint.

    Late planning passes (stabilize/rotation/spread) can drop ``target_id``
    from a task while the waypoint still points at the world.  The waypoint
    is resolved against the real world, never guessed from the reason.
    """
    target = _terraform_target_id(task)
    if target:
        return target
    if world is None:
        return 0
    point = _get(task, "waypoint", None)
    if point is None:
        return 0
    try:
        position = (int(point[0]), int(point[1]))
    except (TypeError, ValueError, IndexError, KeyError):
        return 0
    if position == (0, 0):
        # (0, 0) is the "clear the stale waypoint" sentinel, not a place.
        return 0
    lookup = getattr(world, "any_planet_at", None)
    if callable(lookup):
        try:
            planet_id = lookup(position)
        except Exception:  # noqa: BLE001 - partial world double
            planet_id = None
        if planet_id:
            return _as_int(planet_id)
    for planet in _owned_planets(world):
        known = _get(planet, "position", None)
        if not known:
            game_map = _get(world, "map", None)
            position_of = getattr(game_map, "planet_position", None)
            if callable(position_of):
                try:
                    known = position_of(_planet_id(planet))
                except Exception:  # noqa: BLE001 - partial map double
                    known = None
        if known is not None and tuple(known) == position:
            return _planet_id(planet)
    return 0


def _terraform_directions(
    world: Any, builds: list, tasks: list
) -> set[str]:
    covered: set[str] = set()
    for build in builds:
        if not _is_terraform_build(build, world):
            continue
        planet = _planet_by_id(world, _as_int(_get(build, "planet_id", 0)))
        if planet is not None:
            covered.add(_big_need_direction(planet))
        reason = _lower(_get(build, "reason", ""))
        if "heat" in reason or "warm" in reason:
            covered.add("heat")
        if "cool" in reason:
            covered.add("cool")
        hull = _as_int(_get(build, "hull", 0))
        if hull == 3:
            covered.add("heat")
        if hull == 8:
            covered.add("cool")
    for task in tasks:
        if not _is_terraform_task(task):
            continue
        target = _as_int(_get(task, "target_id", 0))
        planet = _planet_by_id(world, target)
        if planet is not None:
            covered.add(_big_need_direction(planet))
        reason = _task_reason(task)
        if "heat" in reason or "warm" in reason:
            covered.add("heat")
        if "cool" in reason:
            covered.add("cool")
    return covered


def _planet_by_id(world: Any, planet_id: int) -> Any:
    if world is None or planet_id <= 0:
        return None
    try:
        planet = world.planet(planet_id)
    except Exception:  # noqa: BLE001
        planet = None
    if planet is not None:
        return planet
    raw = _get(world, "planets", None)
    if isinstance(raw, dict):
        candidate = raw.get(planet_id)
        if candidate is not None:
            return candidate
    for candidate in _owned_planets(world):
        if _planet_id(candidate) == planet_id:
            return candidate
    return None


def derive_obligations(
    world, economy, military, expansion, phase: str, contracts
) -> list[dict]:
    """Active top-down obligations of one turn.

    Every record has ``id, node_id, required, fulfilled, deferred, reason``
    plus a few explanation fields.  ``required`` is the coverage denominator;
    ``deferred`` means "postponed by an upper rule" (not an unmet failure).
    """
    phase = _lower(phase)
    if phase not in PHASES:
        phase = active_phase(world, economy, military)
    planets = _owned_planets(world)
    bases = _owned_bases(world)
    builds = _items(_get(military, "builds", None))
    tasks = _items(_get(military, "tasks", None))
    missions = _items(_get(expansion, "missions", None))
    recalls = _items(_get(expansion, "recalls", None))
    routes = _items(_get(expansion, "routes", None))
    logistics = _items(_get(expansion, "logistics", None))
    economy_ships = _items(_get(economy, "ships", None))
    economy_ship_ids = {
        _as_int(_get(ship, "ship_id", 0)) for ship in economy_ships
    }
    assignments = _get(military, "assignments", {}) or {}
    all_tasks = _one_task_per_ship(tasks + missions + recalls + routes)
    contract_map = _contract_ships(contracts)
    obligations: list[dict] = []

    # -- P1.build_first_wave ------------------------------------------------
    need = _first_wave_need(world)
    first_wave_builds = [
        build
        for build in builds
        if _is_real_build(build) and _build_first_wave_ok(world, build)[0]
    ]
    can_pay = _any_base_resources(world) or any(
        _is_real_build(build) for build in builds
    )
    if need > 0 and bases and can_pay:
        required = True
        deferred = False
    elif need > 0:
        required = False
        deferred = True
    else:
        required = False
        deferred = False
    fulfilled = need <= 0 or bool(first_wave_builds)
    if fulfilled:
        build_reason = "first wave is complete or already ordered"
    elif not bases:
        build_reason = "no starbase can build the first wave"
    elif not _any_base_resources(world):
        build_reason = "no base has supplies/credits for a first-wave hull"
    else:
        ordered = [
            f"hull {_as_int(_get(b, 'hull', 0))} "
            f"engine {_as_int(_get(b, 'engine', 0))}"
            for b in builds
            if _is_real_build(b)
        ]
        build_reason = (
            f"{need} first-wave hull(s) needed, none ordered"
            + (f" (ordered: {', '.join(ordered)})" if ordered else "")
        )
    obligations.append(
        _obligation(
            "P1.build_first_wave",
            required=required,
            fulfilled=fulfilled,
            deferred=deferred,
            reason=build_reason,
            need=need,
            builds=len(first_wave_builds),
        )
    )

    # -- P1.scout_cycle -----------------------------------------------------
    scout_contracts = [
        contract
        for contract in contract_map.values()
        if _lower(_get(contract, "role", "")) in SCOUT_ROLES
        and _contract_ship_owned(world, contract)
    ]
    scout_tasks = [
        task
        for task in all_tasks
        if _task_role(task) in SCOUT_ROLES
        or "first wave" in _task_reason(task)
        or "beam up fuel" in _task_reason(task)
        or "load fuel at" in _task_reason(task)
    ]
    missing_scouts: list[int] = []
    for contract in scout_contracts:
        ship_id = _as_int(_get(contract, "ship_id", 0))
        candidates = _tasks_for_ship(all_tasks, ship_id)
        valid = [
            task
            for task in candidates
            if _contract_allows(contracts, task, assignments, world)
        ]
        if not valid:
            missing_scouts.append(ship_id)
    # With no contract book at all a scout task is still real work: do not
    # turn every first-wave order into an orphan just because the book is
    # missing from a partial plan/test double.
    scout_required = bool(scout_contracts or scout_tasks)
    scout_fulfilled = not missing_scouts
    if not scout_contracts and scout_tasks:
        scout_fulfilled = True
    obligations.append(
        _obligation(
            "P1.scout_cycle",
            required=scout_required,
            fulfilled=scout_fulfilled,
            deferred=not scout_required,
            reason=(
                "all contracted scouts have a contract-allowed task"
                if scout_required and scout_fulfilled
                else (
                    f"scouts without a valid task: {missing_scouts}"
                    if missing_scouts
                    else "no scout contract is active"
                )
            ),
            ships=len(scout_contracts),
            tasks=len(scout_tasks),
        )
    )

    # -- P1.home_economy ----------------------------------------------------
    economy_planets = _items(_get(economy, "planets", None))
    economy_bases = _items(_get(economy, "bases", None))
    home_required = bool(planets)
    home_fulfilled = not home_required or bool(economy_planets or economy_bases)
    obligations.append(
        _obligation(
            "P1.home_economy",
            required=home_required,
            fulfilled=home_fulfilled,
            deferred=not home_required,
            reason=(
                f"{len(economy_planets)} planet and {len(economy_bases)} "
                "base plans"
                if home_required
                else "no owned planet"
            ),
        )
    )

    # -- P2.terraformer_big_need -------------------------------------------
    big_need = _big_need_planets(world)
    need_directions = {_big_need_direction(planet) for planet in big_need}
    covered = _terraform_directions(world, builds, tasks)
    terra_required = bool(big_need)
    terra_fulfilled = need_directions.issubset(covered)
    # Terraforming is long-term work: it only gets the base when the current
    # phase has spare capacity (user rule).  An active first-wave, freighter
    # or logistics job is a higher obligation, so an uncovered big need is
    # deferred rather than unmet.  Deferral means "not obliged this turn",
    # not "forbidden": a terraformer already working a big-need world keeps
    # the branch active even in recon or next to a higher-priority job.
    higher_work = any(
        _is_real_build(build) and not _is_terraform_build(build, world)
        for build in builds
    ) or any(
        _is_freighter_task(task)
        or "first wave" in _task_reason(task)
        or "first-wave" in _task_reason(task)
        for task in all_tasks
    )
    big_need_ids = {_planet_id(planet) for planet in big_need}
    build_terra_work = any(
        _is_terraform_build(build, world)
        and _terraform_target_id(build) in big_need_ids
        for build in builds
    )
    task_terra_work = any(
        _is_terraform_task(task)
        and _terraform_task_target_id(world, task) in big_need_ids
        for task in all_tasks
    )
    terra_work = build_terra_work or task_terra_work
    # A base builds one hull per turn: when this turn already orders a
    # terraformer for one big-need direction, the other directions are
    # queued for the next turns, not an unmet obligation.  A terraformer
    # already flying (task) keeps the branch active (it is real work now).
    queued_by_build = build_terra_work and not task_terra_work
    obligations.append(
        _obligation(
            "P2.terraformer_big_need",
            required=terra_required,
            fulfilled=not terra_required or terra_fulfilled,
            deferred=(
                terra_required
                and not terra_fulfilled
                and (
                    queued_by_build
                    or (not terra_work and (phase == PHASE_RECON or higher_work))
                )
            ),
            reason=(
                "big need covered: " + ", ".join(sorted(need_directions))
                if terra_required and terra_fulfilled
                else (
                    "uncovered big need: "
                    + ", ".join(sorted(need_directions - covered))
                    + (
                        " (a terraformer build is queued this turn)"
                        if terra_required and queued_by_build
                        else ""
                    )
                    if terra_required
                    else "no owned planet needs terraforming"
                )
            ),
            directions=sorted(need_directions - covered),
        )
    )

    # -- P3.logistics_routes -----------------------------------------------
    freighter_contracts = [
        contract
        for contract in contract_map.values()
        if _lower(_get(contract, "role", "")) == "freighter"
        and _contract_ship_owned(world, contract)
    ]
    freighter_tasks = [task for task in all_tasks if _is_freighter_task(task)]
    # The logistics branch is active whenever there is freighter/logistics
    # work, in recon too: a logistics order ascends into this branch, so the
    # branch must be a real obligation.  The role/empty-freighter checks below
    # still decide whether it is fulfilled.
    logistics_work = bool(freighter_tasks or freighter_contracts or logistics)
    logistics_required = logistics_work
    logistics_problems: list[str] = []
    for contract in freighter_contracts:
        ship_id = _as_int(_get(contract, "ship_id", 0))
        candidates = _tasks_for_ship(all_tasks, ship_id)
        valid = [
            task
            for task in candidates
            if _contract_allows(contracts, task, assignments, world)
        ]
        if not valid:
            # An economy cargo transfer is real logistics work for the ship
            # even though it is not a military/expansion task.
            if ship_id not in economy_ship_ids:
                logistics_problems.append(f"freighter {ship_id} has no task")
    for task in freighter_tasks:
        ship_id = _as_int(_get(task, "ship_id", 0))
        if not _contract_allows(contracts, task, assignments, world):
            logistics_problems.append(f"task of ship {ship_id} breaks role")
        if _empty_freighter_scout(task, _ship_entry(world, ship_id), world):
            logistics_problems.append(
                f"ship {ship_id} explores empty as a freighter"
            )
    obligations.append(
        _obligation(
            "P3.logistics_routes",
            required=logistics_required,
            fulfilled=not logistics_problems,
            deferred=not logistics_required,
            reason=(
                "; ".join(logistics_problems)
                if logistics_problems
                else (
                    f"{len(freighter_tasks)} logistics task(s) are consistent"
                    if logistics_required
                    else "no freighter/logistics activity"
                )
            ),
            tasks=len(freighter_tasks),
        )
    )

    # -- P4.fleet_defense ---------------------------------------------------
    threats = _items(_get(military, "threats", None))
    serious_threats = [threat for threat in threats if _needs_defense(threat)]
    combat_tasks = [task for task in tasks if _is_combat_task(task)]
    warship_builds = [build for build in builds if _is_warship_build(build, world)]
    evac_tasks = [task for task in tasks if _is_evac_task(task)]
    valid_evac = [
        task for task in evac_tasks if _evac_task_valid(task, military, world)
    ]
    # An evacuation is a defense response only while the threat is immediate:
    # saving the fleet is then the achievable answer when no warship exists.
    evac_response = bool(valid_evac) and _immediate_threat(military)
    # Recon without a threat has no mandate for combat adventures; a combat
    # task there must ascend to an inactive P4 branch and fail.
    defense_required = _defense_required(military, phase, world)
    defense_fulfilled = (
        not serious_threats
        or bool(combat_tasks or warship_builds)
        or evac_response
    )
    if serious_threats and not (combat_tasks or warship_builds) and evac_response:
        defense_reason = (
            f"{len(serious_threats)} serious threat(s) of {len(threats)} "
            f"contact(s); no combat task or warship build: evacuation "
            f"response for {len(valid_evac)} immediate threat(s)"
        )
    else:
        defense_reason = (
            f"{len(serious_threats)} serious threat(s) of "
            f"{len(threats)} contact(s); "
            f"{len(combat_tasks)} combat task(s), "
            f"{len(warship_builds)} warship build(s)"
        )
    obligations.append(
        _obligation(
            "P4.fleet_defense",
            required=defense_required,
            fulfilled=defense_fulfilled,
            deferred=not defense_required,
            reason=defense_reason,
        )
    )

    # -- X.emergency_evac ---------------------------------------------------
    evidence = _has_threat_evidence(military, world)
    # An ordinary contact is P4's business.  Evacuation is only mandatory for
    # an immediate armed contact; a distant threat must not force one.  A
    # rogue evac task without that condition stays an orphan through ascent.
    emergency_required = (
        evidence
        and _immediate_threat(military)
        and bool(planets or _owned(world, "owned_ships"))
    )
    # An armed scout that intercepts the visible enemy (mission 8 with a real
    # target and primary enemy) answers the emergency as well: the user rule
    # asks for the fight, not a retreat.  A rogue intercept without evidence
    # does not count.
    intercept_response = any(
        _combat_task_justified(task, world)
        and _task_mission(task) == 8
        for task in tasks
    )
    obligations.append(
        _obligation(
            "X.emergency_evac",
            required=emergency_required,
            fulfilled=(
                bool(valid_evac)
                or intercept_response
                or not emergency_required
            ),
            deferred=not emergency_required,
            reason=(
                f"{len(valid_evac)} evacuation task(s) answer an immediate "
                "threat"
                if emergency_required and valid_evac
                else (
                    "immediate threat answered by an armed intercept"
                    if emergency_required and intercept_response
                    else (
                        "immediate threat but no valid evacuation directive"
                        if emergency_required
                        else (
                            "no immediate threat for the current contact(s)"
                            if evidence
                            else "no threat evidence"
                        )
                    )
                )
            ),
            evidence=evidence,
        )
    )

    # -- E.bookkeeping ------------------------------------------------------
    has_work = bool(
        economy_planets
        or economy_bases
        or _items(_get(economy, "ships", None))
        or tasks
        or builds
        or missions
        or recalls
    )
    obligations.append(
        _obligation(
            "E.bookkeeping",
            required=has_work,
            fulfilled=True,
            deferred=not has_work,
            reason=(
                "every mechanical order is attached to a plan"
                if has_work
                else "no commands this turn"
            ),
        )
    )
    return obligations


def _is_warship_build(build: Any, world: Any = None) -> bool:
    role = _lower(_get(build, "role", ""))
    if role in COMBAT_ROLES or "war" in role or "defen" in role:
        return True
    hull = _as_int(_get(build, "hull", 0))
    spec = _hull_spec(hull)
    if spec is None:
        return False
    firepower = _as_int(_get(spec, "weapon", 0)) + 2 * _as_int(
        _get(spec, "torp", 0)
    ) + 3 * _as_int(_get(spec, "bays", 0))
    return firepower >= 4 and _as_int(_get(spec, "mass", 0)) <= 400


def _is_idle_station(task: Any) -> bool:
    """A parked ship holding at a planet: no flight, no target, idle reason.

    The garrison/idle fallback of the planner sets ``mission=1`` (explore)
    with ``speed=0``, no waypoint and no target: the ship neither moves nor
    scouts.  The structural signs decide first (speed, waypoint, target); the
    reason is only an extra guard -- an explore-labelled task is never
    excused, and a bare task without an idle/hold/garrison reason stays
    suspicious.
    """
    if _as_int(_get(task, "speed", 0)) != 0:
        return False
    waypoint = _get(task, "waypoint", None)
    if waypoint is not None and tuple(waypoint) != (0, 0):
        return False
    delta = _get(task, "waypoint_delta", None)
    if delta is not None and tuple(delta) != (0, 0):
        return False
    if _as_int(_get(task, "target_id", 0)) != 0:
        return False
    reason = _task_reason(task)
    if "explore" in reason:
        return False
    return any(word in reason for word in ("idle", "garrison", "hold", "park"))


def _empty_freighter_scout(task: Any, entry: Any = None, world: Any = None) -> bool:
    """True for an empty freighter running an explore cycle.

    *entry* is the owned ship record (optional).  A task labelled ``scout`` is
    only rejected when the hull really is a freighter/transport: a genuine
    scout hull exploring is the normal scout cycle.  Without the ship record
    an explore task labelled ``scout`` is left alone (it cannot be proven to
    be a freighter).

    A colony run is never a scout cycle: the colonizer flies to its target
    planet with an empty hold and transfers cargo on arrival, even when its
    generic ``role`` is ``transport`` and its ``mission`` is 1.

    An idle/garrison hold is not a scout cycle either, even though the
    fallback orders ``mission=1`` to keep the ship's mission slot valid: with
    warp 0, no waypoint and no target the ship stays at its planet.

    *world* (optional) lets an empty logistics hull flying to one of its own
    worlds count as a cargo trip, not as exploration: mission 1 is also the
    travel mission of a route, and the destination ownership is real world
    data, not a self-reported task field.
    """
    role = _task_role(task)
    mission = _task_mission(task)
    reason = _task_reason(task)
    if _is_evac_task(task):
        # A retreat to a safe own world is not an empty scouting cycle.
        return False
    if _task_has_cargo(task):
        return False
    # "Empty" is a property of the real ship record, not only of the task's
    # self-reported cargo fields.  A freighter hauling colonists or minerals
    # (the idle logistics pass moves them with no load/unload field) is not
    # an empty hull exploring; the RST is the evidence.  Fuel (eleN) does
    # not count as cargo.
    if entry is not None and _ship_cargo(entry) > 0:
        return False
    # A tanker leg is logistics, not an empty explore cycle: the fuel is the
    # cargo and the task itself carries the logistics flag.
    if _get(task, "logistics", False):
        return False
    if _is_colonise_task(task):
        return False
    if mission == 1 and role in ("freighter", "transport", "logistics"):
        if _is_idle_station(task):
            return False
        if (
            _as_int(_get(task, "enemy", 0)) == 0
            and _logistics_move_to_own_world(task, world)
        ):
            return False
        return True
    if "explore" not in reason:
        return False
    if role in FREIGHTER_ROLES:
        return True
    if role in SCOUT_ROLES:
        if entry is None:
            return False
        return _hull_is_logistics(_ship_hull(entry))
    return False


_LOGISTICS_WORDS = (
    "logistics",
    "cargo",
    "haul",
    "supply",
    "supplies",
    "coloniz",
    "colonis",
    "unload",
    "pickup",
    "pick up",
)


def _logistics_move_to_own_world(task: Any, world: Any) -> bool:
    """An empty hull travelling to its own world on a named logistics run.

    Mission 1 is the travel mission of a route as well as exploration.  The
    destination is resolved from the task target or the waypoint against the
    real world (never from the reason alone), and at least one role/owner/
    reason label must name the cargo errand.  Anything else -- an unknown
    planet, a foreign or unowned world, a bare explore reason -- is not a
    logistics trip and stays subject to the empty-freighter ban.
    """
    if world is None:
        return False
    planet = _planet_by_id(world, _as_int(_get(task, "target_id", 0)))
    if planet is None:
        point = _get(task, "waypoint", None)
        if point is None:
            return False
        try:
            planet_id = world.any_planet_at(tuple(point))
        except Exception:  # noqa: BLE001 - partial world double
            planet_id = None
        planet = _planet_by_id(world, _as_int(planet_id, 0))
    if planet is None:
        return False
    owner = _as_int(_get(planet, "owner", _get(planet, "pNum", 0)))
    if owner == 0 or owner != _as_int(_get(world, "player", 0)):
        return False
    labels = [
        _lower(_get(task, "assigned_role", "")),
        _task_owner(task),
        _task_reason(task),
    ]
    role = _task_role(task)
    if role in ("logistics", "colonizer", "tanker"):
        labels.append(role)
    return any(word in label for label in labels for word in _LOGISTICS_WORDS)


# ---------------------------------------------------------------------------
# Bottom-up ascent
# ---------------------------------------------------------------------------
def _actor_kind(code: int) -> str:
    if code in SHIP_CODES:
        return "ship"
    if code in PLANET_CODES:
        return "planet"
    if code in BASE_CODES:
        return "base"
    return "other"


def _command_value(command: Any) -> Any:
    params = _get(command, "params", None)
    if params:
        return params[0]
    return _get(command, "long_param", None)


def _decision_command(decision: Any) -> dict:
    command = _get(decision, "command", {}) or {}
    return command if isinstance(command, dict) else {}


def _decision_actor(decision: Any) -> dict:
    actor = _get(decision, "actor", {}) or {}
    return actor if isinstance(actor, dict) else {}


def _decision_kind(decision: Any) -> str:
    return _lower(_get(decision, "kind", "decision")) or "decision"


def _is_command_decision(decision: Any) -> bool:
    """A decision that really stands for a TRN order."""
    if _decision_kind(decision) == "turn-summary":
        return False
    command = _decision_command(decision)
    code = _as_int(command.get("code", 0))
    if code <= 0:
        return False
    actor = _decision_actor(decision)
    if _lower(actor.get("kind", "")) == "turn-summary":
        return False
    return True


def _match_command_indices(commands: list, decisions: list) -> list:
    """Index in *commands* for every decision (``None`` when unmatched)."""
    entries = []
    for index, command in enumerate(commands):
        code = _as_int(_get(command, "code", 0))
        entries.append(
            (
                index,
                _actor_kind(code),
                _as_int(_get(command, "target_id", 0)),
                code,
                _command_value(command),
            )
        )
    used: set[int] = set()
    result: list[int | None] = []
    for decision in decisions:
        actor = _decision_actor(decision)
        command = _decision_command(decision)
        kind = _lower(actor.get("kind", ""))
        actor_id = _as_int(actor.get("id", 0))
        code = _as_int(command.get("code", 0))
        value = command.get("value")
        exact = None
        loose = None
        for entry in entries:
            index, e_kind, e_id, e_code, e_value = entry
            if index in used or e_kind != kind or e_id != actor_id:
                continue
            if e_code != code:
                continue
            if loose is None:
                loose = index
            if value is None or e_value == value:
                exact = index
                break
        chosen = exact if exact is not None else loose
        if chosen is not None:
            used.add(chosen)
        result.append(chosen)
    return result


def _obligation_map(obligations: list) -> dict:
    return {
        _as_str(obligation.get("id")): obligation
        for obligation in obligations
        if _as_str(obligation.get("id"))
    }


def _active_ids(obligations: list) -> set[str]:
    return {
        _as_str(obligation.get("id"))
        for obligation in obligations
        if obligation.get("required") and not obligation.get("deferred")
    }


def _task_obligation(task: Any) -> str:
    role = _task_role(task)
    reason = _task_reason(task)
    mission = _task_mission(task)
    if _is_terraform_task(task):
        return "P2.terraformer_big_need"
    if _is_evac_task(task):
        return "X.emergency_evac"
    if _is_combat_task(task):
        return "P4.fleet_defense"
    # The first-wave scout may be labelled freighter/refuel by the allocator
    # while it runs the colonist/beam-up cycle: its reason names the wave.
    if "first wave" in reason or "first-wave" in reason:
        return "P1.scout_cycle"
    if role in ("scout", "first_wave_scout", "refuel", "hisser"):
        return "P1.scout_cycle"
    if role in FREIGHTER_ROLES or _task_has_cargo(task):
        return "P3.logistics_routes"
    if mission in (1, 11):
        return "P1.scout_cycle"
    if mission == 0 and not reason:
        return "E.bookkeeping"
    if "hold" in reason or "park" in reason or "idle" in reason:
        return "E.bookkeeping"
    return "P1.home_economy"


def _first_wave_need_for_phase(world: Any, phase: str) -> bool:
    return phase == PHASE_RECON or _first_wave_need(world) > 0


def _tech_obligation(world: Any, build: Any, phase: str) -> str:
    # The phase obligation is the same for the hull and its tech orders: in
    # recon that is the first wave, even when the hull itself is wrong (the
    # constraint check then explains the divergence).
    if _first_wave_need_for_phase(world, phase):
        return "P1.build_first_wave"
    return "P1.home_economy"


def _proof(
    *,
    command_index: int | None,
    actor: dict,
    code: int,
    meet: str | None,
    violated: list[str],
    reason: str,
    active: set[str],
    phase: str,
    top_tail: str | None = None,
) -> ConvergenceProof:
    phase_node = _phase_node(phase)
    hard_ban = any(item in ORPHAN_CONSTRAINTS for item in violated)
    meet_node = _obligation_node(meet) if meet and not hard_ban else None
    top_id = top_tail or meet or (violated[0] if violated else "orphan")
    top_node = (
        _obligation_node(top_id)
        if top_id in OBLIGATION_NODES
        else top_id
    )
    bottom_id = violated[0] if violated else (meet or "orphan")
    bottom_node = (
        _obligation_node(bottom_id)
        if bottom_id in OBLIGATION_NODES
        else bottom_id
    )
    # The upward path is the real branch of the reached node, walked from the
    # node back to G0 (the reverse of the top-down path).  The active phase is
    # only a fallback for a node the tree does not know.
    bottom_path = list(reversed(_tree_path(bottom_node))) or [
        bottom_node,
        phase_node,
        "G0",
    ]
    # The downward path is the real path of the node it reaches, not the
    # active phase with the node glued on: a meet outside the active phase
    # (e.g. E.bookkeeping during recon) still has its own branch.
    top_key = _obligation_node(top_id) if top_id in OBLIGATION_NODES else top_node
    top_path = _tree_path(top_key) or ["G0", phase_node, top_node]
    pass_meet = meet is not None and meet in active
    verdict = "pass" if pass_meet and not violated else "fail"
    if not reason:
        if verdict == "pass":
            reason = f"command converges to {meet}"
        elif violated:
            reason = "; ".join(violated)
        elif meet is not None:
            reason = f"{meet} is not an active obligation this turn"
        else:
            reason = "orphan command: no active obligation accepts it"
    return ConvergenceProof(
        command_index=command_index,
        actor=dict(actor),
        code=code,
        verdict=verdict,
        top_path=top_path,
        bottom_path=bottom_path,
        meet_node=meet_node,
        violated=list(violated),
        reason=reason,
    )


def _check_build_constraints(
    world: Any,
    economy: Any,
    military: Any,
    build: Any,
    phase: str,
    violated: list[str],
    reasons: list[str],
) -> None:
    """Hard constraints of a hull order (first wave, engine, terraformer)."""
    if build is None:
        violated.append("C_ATOMIC_BUILD")
        reasons.append("build order without a planned HullBuild")
        return
    hull = _as_int(_get(build, "hull", 0))
    engine = _as_int(_get(build, "engine", 0))
    role = _lower(_get(build, "role", ""))
    if _first_wave_need_for_phase(world, phase):
        ok, why = _build_first_wave_ok(world, build)
        if not ok:
            violated.append(C_FIRST_WAVE_HULL)
            reasons.append(why)
    spec = _hull_spec(hull)
    cargo = _as_int(_get(spec, "cargo", 0)) if spec is not None else 0
    if engine and engine != 7 and (
        role in SCOUT_ROLES or "scout" in role
    ):
        violated.append(C_ENGINE_ROLE)
        reasons.append(f"scout hull {hull} uses engine {engine}, needs 7")
    if _hull_is_logistics(hull) and cargo >= 200 and engine and engine != 9:
        violated.append(C_ENGINE_ROLE)
        reasons.append(
            f"logistics hull {hull} (cargo {cargo}) uses engine {engine}, "
            "needs 9"
        )
    if _is_terraform_build(build, world):
        target_id = _as_int(_get(build, "target_planet_id", 0)) or _as_int(
            _get(build, "planet_id", 0)
        )
        target = _planet_by_id(world, target_id)
        if target is not None and not _big_need(target):
            violated.append(C_TERRAFORMER_BIG_NEED)
            reasons.append(
                f"terraformer ordered for planet {_planet_id(target)} "
                "without a big need"
            )


def _check_ship_constraints(
    turn_plan: Any,
    decision: Any,
    task: Any,
    code: int,
    value: Any,
    contracts: Any,
    violated: list[str],
    reasons: list[str],
) -> None:
    """Hard constraints of a ship order (role, engine, fuel, emergency)."""
    world = _get(turn_plan, "world")
    military = _get(turn_plan, "military")
    assignments = _get(military, "assignments", {}) or {}
    ship_id = _as_int(_get(task, "ship_id", 0)) if task is not None else _as_int(
        _get(_decision_actor(decision), "id", 0)
    )
    entry = _ship_entry(world, ship_id)
    contract = _contract_for(contracts, ship_id)
    contract_role = _lower(_get(contract, "role", ""))
    task_role = _task_role(task) if task is not None else ""

    if task is not None and contract is not None:
        if not _contract_allows(contracts, task, assignments, world):
            violated.append(C_ROLE_CONTRACT)
            reasons.append(
                f"ship {ship_id}: task {task_role or '?'} is not allowed "
                f"by contract {contract_role or '?'}"
            )
        ordered = _as_int(value)
        if code == CMD_MISSION and ordered:
            planned = _task_mission(task)
            if planned and planned != ordered:
                violated.append(C_ROLE_CONTRACT)
                reasons.append(
                    f"ship {ship_id}: mission order {ordered} differs "
                    f"from the planned {planned}"
                )
        elif code == CMD_SPEED and ordered:
            planned = _as_int(_get(task, "speed", 0))
            if planned and planned != ordered:
                violated.append(C_ROLE_CONTRACT)
                reasons.append(
                    f"ship {ship_id}: speed order {ordered} differs "
                    f"from the planned {planned}"
                )

    # C_ENGINE_ROLE is enforced for new builds only (_check_build_constraints).
    # Existing/legacy/trophy ships cannot be refitted in PHost, so their engine
    # must not be treated as a convergence violation.

    if task is not None and _empty_freighter_scout(task, entry, world):
        violated.append(C_NO_EMPTY_FREIGHTER_SCOUT)
        reasons.append(
            f"ship {ship_id}: empty freighter/transport runs a scout cycle"
        )

    if code in MOVEMENT_CODES and not (code == CMD_SPEED and _as_int(value) == 0):
        # The budget belongs to the real plan task, never to the intent
        # ledger's ``Decision.task``: the audit must be identical in the
        # off/shadow/enforce intent modes.  A task without a budget is
        # skipped instead of falling back to the ledger record.
        budget = _get(task, "fuel_budget", None)
        if isinstance(budget, dict):
            required = _as_int(budget.get("required", 0))
            on_board = _as_int(budget.get("on_board", 0))
            load = _as_int(budget.get("load", 0))
            if required > on_board + load:
                violated.append(C_FUEL_MARGIN)
                reasons.append(
                    f"ship {ship_id}: fuel required {required} > "
                    f"on board {on_board} + load {load}"
                )
        moving_by_order = code in (CMD_SPEED, CMD_WAYPOINT) and _as_int(
            value
        ) != 0
        if entry is not None and moving_by_order and _ship_fuel(entry) <= 0:
            load_fuel = False
            if task is not None:
                load = _get(task, "load", None)
                planet_load = _get(task, "planet_load", None)
                if isinstance(load, dict) and _as_int(load.get(0x0B, 0)):
                    load_fuel = True
                if isinstance(planet_load, dict) and _as_int(
                    planet_load.get(0x19, 0)
                ):
                    load_fuel = True
                if _get(task, "fuel_target", None) is not None:
                    load_fuel = True
            if not load_fuel:
                violated.append(C_FUEL_MARGIN)
                reasons.append(
                    f"ship {ship_id}: moving with an empty tank and no fuel load"
                )

    if task is not None and _is_terraform_task(task):
        target = _planet_by_id(world, _as_int(_get(task, "target_id", 0)))
        if target is not None and not _big_need(target):
            violated.append(C_TERRAFORMER_BIG_NEED)
            reasons.append(
                f"ship {ship_id}: terraform target "
                f"{_planet_id(target)} has no big need"
            )

    if task is not None and _is_evac_task(task):
        if not _has_threat_evidence(military, world):
            violated.append(C_EMERGENCY_EVIDENCE)
            reasons.append(
                f"ship {ship_id}: evacuation without threat evidence"
            )


def _ascend(
    decision: Any,
    command_index: int | None,
    turn_plan: Any,
    obligations: dict,
    active: set[str],
    phase: str,
    contracts: Any,
) -> ConvergenceProof:
    actor = _decision_actor(decision)
    command = _decision_command(decision)
    code = _as_int(command.get("code", 0))
    value = command.get("value")
    kind = _lower(actor.get("kind", "other"))
    actor_id = _as_int(actor.get("id", 0))
    world = _get(turn_plan, "world")
    military = _get(turn_plan, "military")
    economy = _get(turn_plan, "economy")
    violated: list[str] = []
    reasons: list[str] = []
    meet: str | None = None
    top_tail: str | None = None

    if kind == "base":
        base = _base_for(world, actor_id)
        if world is not None and base is None:
            violated.append("C_AUTHORITY")
            reasons.append(f"base {actor_id} is not owned")
        if code == CMD_BASE_BUILD:
            build = _find_build(military, actor_id)
            _check_build_constraints(
                world, economy, military, build, phase, violated, reasons
            )
            if build is not None:
                meet = _tech_obligation(world, build, phase)
                top_tail = "P1.build_first_wave" if (
                    _first_wave_need_for_phase(world, phase)
                ) else "P1.home_economy"
        elif code in TECH_CODES:
            build = _find_build(military, actor_id)
            needed = False
            target = 0
            native = 0
            if build is not None and _is_real_build(build):
                needed, target, native = _tech_needed(
                    base, build, TECH_CODES[code]
                )
            if build is not None and _first_wave_need_for_phase(world, phase):
                ok, why = _build_first_wave_ok(world, build)
                if not ok:
                    violated.append(C_FIRST_WAVE_HULL)
                    reasons.append(why)
            if build is None:
                violated.append(C_ATOMIC_TECH)
                reasons.append(
                    f"base {actor_id}: tech order without a build this turn"
                )
            elif not _is_real_build(build):
                violated.append(C_ATOMIC_TECH)
                reasons.append(
                    f"base {actor_id}: tech for a parts-only order"
                )
            elif not needed:
                violated.append(C_ATOMIC_TECH)
                reasons.append(
                    f"base {actor_id}: tech {TECH_CODES[code]} is not "
                    "required by the ordered hull"
                )
            else:
                requested = _as_int(value, 0)
                if requested and requested < target:
                    violated.append(C_ATOMIC_TECH)
                    reasons.append(
                        f"base {actor_id}: tech order {requested} is below "
                        f"the required {target}"
                    )
                elif requested and requested > target:
                    violated.append(C_ATOMIC_TECH)
                    reasons.append(
                        f"base {actor_id}: tech order {requested} over-buys "
                        f"the required {target}"
                    )
                meet = _tech_obligation(world, build, phase)
                top_tail = "P1.build_first_wave" if (
                    _first_wave_need_for_phase(world, phase)
                ) else "P1.home_economy"
        elif code in STORE_CODES:
            meet = "E.bookkeeping"
            top_tail = "E.bookkeeping"
        elif code == CMD_BASE_DEFENSE:
            if _defense_required(military, phase, world):
                meet = "P4.fleet_defense"
            else:
                meet = "P1.home_economy"
            top_tail = meet
        else:
            meet = "E.bookkeeping"
            top_tail = "E.bookkeeping"

    elif kind == "planet":
        planet = _planet_by_id(world, actor_id)
        player = _as_int(_get(world, "player", 0))
        if world is not None:
            if planet is None:
                violated.append("C_AUTHORITY")
                reasons.append(f"planet {actor_id} is unknown")
            elif _planet_owner(planet) != player:
                violated.append("C_AUTHORITY")
                reasons.append(f"planet {actor_id} is not owned")
        if code in (0x16, 0x17, 0x18, 0x22):
            meet = "P1.home_economy"
        elif code == 0x15:
            meet = "E.bookkeeping"
        else:
            meet = "E.bookkeeping"
        top_tail = meet

    elif kind == "ship":
        tasks = _collect_tasks(turn_plan)
        candidates = _tasks_for_ship(tasks, actor_id)
        economy_ships = {
            _as_int(_get(ship, "ship_id", 0)): ship
            for ship in _items(_get(economy, "ships", None))
        }
        task = _pick_task(candidates, code, value, contracts, turn_plan)
        if task is not None:
            meet = _task_obligation(task)
            top_tail = meet
            _check_ship_constraints(
                turn_plan,
                decision,
                task,
                code,
                value,
                contracts,
                violated,
                reasons,
            )
        elif actor_id in economy_ships:
            meet = "E.bookkeeping"
            top_tail = "E.bookkeeping"
        elif _is_bookkeeping_pattern(decision, code, value):
            meet = "E.bookkeeping"
            top_tail = "E.bookkeeping"
        elif _ship_is_support_hull(
            _ship_entry(world, actor_id)
        ) and _lower(
            _get(_contract_for(contracts, actor_id), "role", "")
        ) not in SCOUT_ROLES | FREIGHTER_ROLES:
            # An alchemy/refinery hull is run by the economy: with no planned
            # military task its order is bookkeeping, not a role contract
            # breach.  Scout/freighter contracts are still enforced above.
            meet = "E.bookkeeping"
            top_tail = "E.bookkeeping"
        else:
            violated.append(C_ROLE_CONTRACT)
            reasons.append(
                f"ship {actor_id}: order 0x{code:02X} has no planned task"
            )

    else:
        meet = "E.bookkeeping"
        top_tail = "E.bookkeeping"

    if meet is not None and meet not in obligations:
        # An ascent to a branch the turn never activated is still an orphan.
        reasons.append(f"{meet} is not part of this turn's obligation tree")
        meet = None

    reason = ""
    if violated:
        reason = "; ".join(reasons + violated)
    elif meet is not None and meet not in active:
        reason = f"{meet} is not active this turn"
    elif reasons:
        reason = "; ".join(reasons)
    return _proof(
        command_index=command_index,
        actor=actor,
        code=code,
        meet=meet,
        violated=violated,
        reason=reason,
        active=active,
        phase=phase,
        top_tail=top_tail,
    )


def _pick_task(
    candidates: list,
    code: int,
    value: Any,
    contracts: Any,
    turn_plan: Any,
) -> Any:
    if not candidates:
        return None
    world = _get(turn_plan, "world")
    military = _get(turn_plan, "military")
    assignments = _get(military, "assignments", {}) or {}

    def score(task: Any) -> tuple[int, int]:
        points = 0
        mission = _task_mission(task)
        speed = _as_int(_get(task, "speed", 0))
        if code == CMD_MISSION and mission == _as_int(value):
            points += 4
        if code == CMD_SPEED and speed == _as_int(value):
            points += 4
        if _contract_allows(contracts, task, assignments, world):
            points += 2
        if _task_role(task) not in ("", "economy"):
            points += 1
        return (points, -_as_int(_get(task, "ship_id", 0)))

    return max(candidates, key=score)


def _is_bookkeeping_pattern(decision: Any, code: int, value: Any) -> bool:
    reason = _lower(_get(decision, "reason", "")) + " " + _lower(
        _get(decision, "summary", "")
    )
    if _decision_kind(decision) == "bookkeeping":
        return True
    if code == CMD_FCODE and any(
        word in reason
        for word in ("cargo", "unload", "transfer", "build", "friendly code")
    ):
        return True
    if code in (0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12) and any(
        word in reason for word in ("cargo", "load", "unload", "fuel", "pay")
    ):
        return True
    if code in (CMD_SPEED, CMD_MISSION, CMD_WAYPOINT) and _as_int(value) == 0:
        if any(word in reason for word in ("hold", "park", "idle", "clear")):
            return True
    return False


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------
def audit_turn(turn_plan, contracts=None) -> TurnConvergence:
    """Audit every command of *turn_plan* against the two trees.

    Works after ``build_commands``/``ensure_command_decisions``: it reads the
    decisions and commands already on the plan and never calls a planner.
    *contracts* is an optional ``ContractBook`` (or ``{ship_id: contract}``);
    when omitted the book is taken from the plan or loaded from the race
    state next to the RST.
    """
    world = _get(turn_plan, "world")
    economy = _get(turn_plan, "economy")
    military = _get(turn_plan, "military")
    expansion = _get(turn_plan, "expansion") or _get(military, "expansion")
    phase = active_phase(world, economy, military)
    contract_book = _load_contracts(turn_plan, contracts)
    obligations = derive_obligations(
        world, economy, military, expansion, phase, contract_book
    )
    decisions = _items(_get(turn_plan, "decisions", None))
    commands = _items(_get(turn_plan, "commands", None))
    counted = [decision for decision in decisions if _is_command_decision(decision)]

    # Bookkeeping is an obligation exactly when there are commands to attach.
    if counted:
        bookkeeping = next(
            (
                obligation
                for obligation in obligations
                if obligation.get("id") == "E.bookkeeping"
            ),
            None,
        )
        if bookkeeping is None:
            obligations.append(
                _obligation(
                    "E.bookkeeping",
                    required=True,
                    fulfilled=True,
                    reason="commands exist and need bookkeeping attachment",
                )
            )
        else:
            bookkeeping["required"] = True
            bookkeeping["deferred"] = False

    obligation_by_id = _obligation_map(obligations)
    active = _active_ids(obligations)
    index_map = _match_command_indices(commands, counted)
    proofs = [
        _ascend(
            decision,
            index_map[position],
            turn_plan,
            obligation_by_id,
            active,
            phase,
            contract_book,
        )
        for position, decision in enumerate(counted)
    ]

    # A passing planet/base order proves the home economy is actually doing
    # planned work even when the economy plan object is partial (test double,
    # merged cargo pass).
    node_to_id = {
        _obligation_node(obligation_id): obligation_id
        for obligation_id in obligation_by_id
    }
    for proof in proofs:
        obligation_id = node_to_id.get(proof.meet_node or "")
        if (
            proof.verdict == "pass"
            and obligation_id == "P1.home_economy"
            and obligation_id in obligation_by_id
        ):
            obligation_by_id[obligation_id]["fulfilled"] = True

    # A bookkeeping order that failed its attachment leaves E.bookkeeping
    # unfulfilled even though the plan produced something.
    bookkeeping_failed = any(
        proof.verdict == "fail"
        and _decision_kind(counted[position]) == "bookkeeping"
        for position, proof in enumerate(proofs)
    )
    if bookkeeping_failed and "E.bookkeeping" in obligation_by_id:
        obligation_by_id["E.bookkeeping"]["fulfilled"] = False
        obligation_by_id["E.bookkeeping"]["reason"] = (
            "a bookkeeping order has no plan attachment"
        )

    converged = sum(1 for proof in proofs if proof.verdict == "pass")

    def _is_orphan(proof: ConvergenceProof) -> bool:
        if proof.verdict != "fail":
            return False
        if proof.meet_node is None:
            return True
        obligation_id = node_to_id.get(proof.meet_node)
        return (
            obligation_id is not None and obligation_id not in active
        )

    orphans = sum(1 for proof in proofs if _is_orphan(proof))
    required = [
        obligation
        for obligation in obligations
        if obligation.get("required") and not obligation.get("deferred")
    ]
    fulfilled = [item for item in required if item.get("fulfilled")]
    unmet = [
        item
        for item in required
        if not item.get("fulfilled") and not item.get("deferred")
    ]
    failures = [
        {
            "command_index": proof.command_index,
            "actor": dict(proof.actor),
            "code": proof.code,
            "meet_node": proof.meet_node,
            "violated": list(proof.violated),
            "reason": proof.reason,
        }
        for proof in proofs
        if proof.verdict == "fail"
    ]
    return TurnConvergence(
        commands_total=len(proofs),
        commands_converged=converged,
        command_convergence_pct=_pct(converged, len(proofs)),
        obligations_required=len(required),
        obligations_fulfilled=len(fulfilled),
        obligation_coverage_pct=_pct(len(fulfilled), len(required)),
        orphan_commands=orphans,
        unmet_obligations=len(unmet),
        failures=failures,
        proofs=proofs,
        unmet_details=[
            {
                "id": item.get("id"),
                "node_id": item.get("node_id"),
                "reason": item.get("reason"),
            }
            for item in unmet
        ],
    )


def _fuel_pair_partners(turn_plan: Any) -> dict[int, set[int]]:
    """Map ship_id -> partner ship_ids for paired ship-to-ship fuel transfers.

    Used by strict gate to drop the companion half of a rejected fuel pair so a
    lone 0x0B command cannot materialize/vanish fuel.
    """
    partners: dict[int, set[int]] = {}

    def link(a: int, b: int) -> None:
        if a <= 0 or b <= 0 or a == b:
            return
        partners.setdefault(a, set()).add(b)
        partners.setdefault(b, set()).add(a)

    military = _get(turn_plan, "military")
    tasks = _items(_get(military, "tasks", None))
    by_pair: dict[str, list[int]] = {}
    givers: dict[int, int] = {}
    for task in tasks:
        sid = _as_int(_get(task, "ship_id", 0))
        if sid <= 0:
            continue
        pair_id = _as_str(_get(task, "pair_id", ""))
        if pair_id:
            by_pair.setdefault(pair_id, []).append(sid)
        pair_role = _lower(_get(task, "pair_role", ""))
        target_id = _as_int(_get(task, "target_id", 0))
        if target_id > 0 and pair_role in (
            "giver",
            "receiver",
            "fuel_giver",
            "fuel_receiver",
        ):
            link(sid, target_id)
        fg = _get(task, "fuel_give", None)
        if isinstance(fg, dict):
            target = _as_int(
                fg.get("target_id", fg.get("ship_id", fg.get("id", 0)))
            )
            if target > 0:
                givers[sid] = target
                link(sid, target)
        ft = _get(task, "fuel_target", None)
        if isinstance(ft, dict):
            target = _as_int(
                ft.get("ship_id", ft.get("target_id", ft.get("id", 0)))
            )
            if target > 0:
                link(sid, target)
    for giver, target in givers.items():
        link(giver, target)
    for members in by_pair.values():
        uniq = list(dict.fromkeys(members))
        for i, a in enumerate(uniq):
            for b in uniq[i + 1 :]:
                link(a, b)

    # Intent ledger (if present) may carry the same pairing fields.
    ledger = _get(turn_plan, "intent_ledger", None)
    if ledger is None:
        ledger = _get(turn_plan, "ledger", None)
    ledger_ships = _items(_get(ledger, "ships", None)) if ledger is not None else []
    if not ledger_ships and isinstance(ledger, dict):
        ledger_ships = _items(ledger.get("ships"))
    by_pair_ledger: dict[str, list[int]] = {}
    for rec in ledger_ships:
        sid = _as_int(_get(rec, "ship_id", _get(rec, "id", 0)))
        if sid <= 0:
            continue
        pair_id = _as_str(_get(rec, "pair_id", ""))
        if pair_id:
            by_pair_ledger.setdefault(pair_id, []).append(sid)
        pair_role = _lower(_get(rec, "pair_role", ""))
        target_id = _as_int(_get(rec, "target_id", 0))
        if target_id > 0 and pair_role in (
            "giver",
            "receiver",
            "fuel_giver",
            "fuel_receiver",
        ):
            link(sid, target_id)
        fg = _get(rec, "fuel_give", None)
        if isinstance(fg, dict):
            target = _as_int(
                fg.get("target_id", fg.get("ship_id", fg.get("id", 0)))
            )
            if target > 0:
                link(sid, target)
        ft = _get(rec, "fuel_target", None)
        if isinstance(ft, dict):
            target = _as_int(
                ft.get("ship_id", ft.get("target_id", ft.get("id", 0)))
            )
            if target > 0:
                link(sid, target)
    for members in by_pair_ledger.values():
        uniq = list(dict.fromkeys(members))
        for i, a in enumerate(uniq):
            for b in uniq[i + 1 :]:
                link(a, b)
    return partners


def apply_gate(
    turn_plan,
    convergence: TurnConvergence,
    mode: str | None = None,
) -> TurnConvergence:
    """Remove commands whose proof failed when the mode is ``strict``.

    *turn_plan* is the turn plan namespace produced by ``PlayerBot._plan``:
    ``commands`` and ``decisions`` are updated in place.  Decisions whose
    command was removed are marked with
    ``inputs["convergence_gate"] = "rejected"`` and ``inputs["gate_reason"]``.
    The convergence numbers are not recomputed: they describe the audit of
    the plan as it was.
    """
    chosen = _lower(mode) if mode is not None else convergence_mode()
    if chosen != "strict":
        return convergence
    decisions = _items(_get(turn_plan, "decisions", None))
    commands = _items(_get(turn_plan, "commands", None))
    counted = [decision for decision in decisions if _is_command_decision(decision)]
    index_map = _match_command_indices(commands, counted)
    proofs = list(convergence.proofs)
    drop: set[int] = set()
    dropped_ships: set[int] = set()
    for position, proof in enumerate(proofs):
        if proof.verdict != "fail" or position >= len(counted):
            continue
        index = index_map[position] if position < len(index_map) else None
        if index is None:
            index = proof.command_index
        if index is not None:
            drop.add(index)
        decision = counted[position]
        actor = _decision_actor(decision)
        if _lower(actor.get("kind", "")) == "ship":
            ship_id = _as_int(actor.get("id", 0))
            if ship_id > 0:
                dropped_ships.add(ship_id)
        raw_inputs = _get(decision, "inputs", None)
        # Copy before writing: several decisions may share one dict, and the
        # rejection marker must not leak into their inputs.
        inputs = dict(raw_inputs) if isinstance(raw_inputs, dict) else {}
        inputs["convergence_gate"] = "rejected"
        inputs["gate_reason"] = proof.reason or "; ".join(proof.violated)
        _set(decision, "inputs", inputs)

    # Pair-closure: dropping one half of a ship-to-ship fuel transfer must drop
    # the companion half too, otherwise a lone 0x0B can materialize/vanish fuel.
    if dropped_ships:
        partners = _fuel_pair_partners(turn_plan)
        if partners:
            to_close: set[int] = set()
            queue = [sid for sid in dropped_ships if sid in partners]
            seen: set[int] = set()
            while queue:
                sid = queue.pop()
                if sid in seen:
                    continue
                seen.add(sid)
                for partner in partners.get(sid, set()):
                    if partner in seen:
                        continue
                    to_close.add(partner)
                    queue.append(partner)
            if to_close:
                for position, decision in enumerate(counted):
                    actor = _decision_actor(decision)
                    if _lower(actor.get("kind", "")) != "ship":
                        continue
                    ship_id = _as_int(actor.get("id", 0))
                    if ship_id not in to_close:
                        continue
                    index = (
                        index_map[position]
                        if position < len(index_map)
                        else None
                    )
                    if index is None:
                        index = proof.command_index if position < len(proofs) else None
                    if index is None:
                        continue
                    if index in drop:
                        continue
                    drop.add(index)
                    raw_inputs = _get(decision, "inputs", None)
                    inputs = (
                        dict(raw_inputs)
                        if isinstance(raw_inputs, dict)
                        else {}
                    )
                    if inputs.get("convergence_gate") != "rejected":
                        inputs["convergence_gate"] = "rejected"
                        inputs["gate_reason"] = (
                            f"companion fuel-transfer pair ship {ship_id} "
                            "rejected because paired command was dropped"
                        )
                        _set(decision, "inputs", inputs)

    if drop:
        kept = [
            command for index, command in enumerate(commands) if index not in drop
        ]
        _set(turn_plan, "commands", kept)
    return convergence

__all__ = [
    "ConvergenceProof",
    "TurnConvergence",
    "active_phase",
    "apply_gate",
    "audit_turn",
    "convergence_mode",
    "derive_obligations",
]
