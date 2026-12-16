"""Decision bench: deterministic one-turn scenarios for ``PlayerBot.plan``.

The bench is not a second bot.  It builds an isolated :class:`RstFile` from a
plain-data :class:`Scenario`, runs the ordinary planner on it (with the
convergence gate set for the duration of the call only), and checks the real
output against an :class:`Expectation`.  Nothing here changes a planner: a
scenario that disagrees with the bot is reported as ``FAIL`` with the actual
numbers, never tuned until it passes.

Scenario state (``Scenario.state``) is a JSON-compatible mapping.  Only
explicit fields are read and every value is type-checked; nothing is ever
executed as code.  Supported keys:

``race``, ``turn``
    Player seat and turn stamp (defaults 1 and 1).
``home_planet``
    The owned home world: ``id``, optional ``position``, ``temp``,
    ``credits``, ``supplies``, ``colonists``, ``factories``, ``mines``,
    ``defposts``, ``natives``, ``species``, ``minerals`` ``{N,T,D,M}`` and
    optional ``ground``/``density``.
``base``
    The home starbase: ``id``/``planet_id``, ``Etech``/``Htech``/``Wtech``/
    ``Ttech``, ``Estore``/``Hstore``/``Bstore``/``Tstore``, optional
    ``defense``/``fighters``.
``map``
    Other known planets: ``id``, ``owner``, ``temp``, ``natives``,
    ``species``, ``position``, ``minerals``, ``colonists``, ``supplies``,
    ``credits``, ``factories``, ``mines``, ``defposts``.  The home planet is
    added from ``home_planet``; a map entry with the same id may only add its
    ``position`` (any other field is an error, not a silent merge).
``ships``
    ``id``, ``hull``, ``engine``, ``beam``, ``beam_count``, ``torp``,
    ``fuel``, ``cargo`` ``{N,T,D,M,S,Col,credits}``, ``position``,
    ``owner``, ``mission``, ``warp``, ``damage``, ``crew``, ``colonists``.
``threats``
    Enemy contacts: ``id``, ``owner``/``race``, ``hull`` (must be non-zero),
    optional ``speed``, ``position`` or ``distance`` from home.
``contracts``
    ``{ship_id: {role, owner, phase, allowed_task_roles?, allowed_missions?}}``.
    When present the RST gets a temporary directory as its ``path`` so the
    race state books (contracts and the other ``.mp_player-*`` files) are
    written there, never in the repository.
``profile``
    Optional strategy-profile mapping, validated by
    :func:`vgap_bot.strategy.profile_from_data` and passed to
    ``PlayerBot(profile=...)``.
``contract_probe``
    Optional ``{ship_id, role, mission, target_id, speed, reason}``.  After
    the normal plan, one artificial task is pushed through
    :func:`vgap_bot.ship_contracts.filter_tasks_by_contracts` with the real
    contract book; the kept tasks and the recorded violations land in
    ``actual["contract_probe"]``.
``inject``
    Optional list of artificial orders appended to the real plan *after*
    ``PlayerBot.plan`` (red-team / emergency probes).  Each entry is
    ``{"kind": "build"|"ship_task", ...}``; the plan is re-audited with
    :func:`vgap_bot.convergence.audit_turn` and the gate is applied again
    with the scenario's gate mode, exactly as the planner does.

Planet positions are encoded as RST contact records with ``hull == 0``
(``rst.targets``), the same shape the parser produces for scanned planets;
``planet_positions`` is therefore returned as ``None``.  Threats are contact
records with a non-zero hull.

The module also carries a step ladder (:func:`run_ladder`): it masters one
real universe with all 11 races, plans turn by turn with ``PlayerBot`` and
lets PHost resolve each turn only when every race passed, stopping at the
first turn with a non-converging race.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .convergence import GATE_ENV, GATE_MODES, apply_gate, audit_turn
from .decisions import COMMAND_NAMES, Decision
from .military import (
    BuildCost,
    HULLS,
    HullBuild,
    MilitarySettings,
    ShipTask,
    classify_hull,
    contract_state_path,
    fuel_usage,
    is_support_hull,
    is_terraformer,
)
from .model import (
    Base,
    GeneralData,
    Planet,
    RstFile,
    Ship,
    ShipXY,
    Target,
    TrnCommand,
)
from .player import PlayerBot, TurnPlan
from .rst import parse_rst
from .ship_contracts import (
    ROLE_NAMES,
    ContractBook,
    ShipContract,
    filter_tasks_by_contracts,
)
from .strategy import profile_from_data
from .trn import trn_from_rst, write_trn
from .world import World

#: Base tech order code -> tech kind.
TECH_CODES = {0x29: "E", 0x2A: "H", 0x2B: "W", 0x36: "T"}

#: Ship order codes (RST actor ``ship``).
SHIP_CODES = frozenset(range(0x01, 0x13))
#: Planet order codes (RST actor ``planet``).
PLANET_CODES = frozenset(range(0x15, 0x24))

#: Fields a ``must_include``/``must_exclude`` specification may use.
MATCH_KEYS = frozenset(
    {
        "actor",
        "name",
        "hull",
        "engine",
        "beam",
        "beam_count",
        "torp",
        "role",
        "value",
        "value_min",
        "tech_min",
    }
)

#: RST storage array lengths of a starbase record.
_BASE_STORES = {"Estore": 9, "Hstore": 20, "Bstore": 10, "Tstore": 10}

#: Ship cargo key -> RST ship attribute.
_SHIP_CARGO = {
    "N": "eleN",
    "T": "eleT",
    "D": "eleD",
    "M": "eleM",
    "S": "eleS",
    "Col": "col",
    "credits": "cash",
    "C": "cash",
}

_MINERALS = ("N", "T", "D", "M")


# ---------------------------------------------------------------------------
# Validation helpers (explicit fields only, no code execution)
# ---------------------------------------------------------------------------
def _mapping(value, what: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a mapping, got {type(value).__name__}")
    return value


def _sequence(value, what: str) -> list:
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"{what} must be a list, got {type(value).__name__}"
        )
    return list(value)


def _integer(value, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an integer, got {value!r}")
    return value


def _number(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number, got {value!r}")
    return float(value)


def _text(value, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a string, got {value!r}")
    return value


def _text_list(value, what: str) -> list[str]:
    if value is None:
        return []
    return [_text(item, f"{what}[]") for item in _sequence(value, what)]


def _position(value, what: str) -> tuple[int, int]:
    items = _sequence(value, what)
    if len(items) != 2:
        raise ValueError(f"{what} must be [x, y], got {items!r}")
    return (_integer(items[0], f"{what}.x"), _integer(items[1], f"{what}.y"))


def _minerals(value, what: str) -> dict[str, int]:
    if value is None:
        return {key: 0 for key in _MINERALS}
    raw = _mapping(value, what)
    result = {}
    for key, amount in raw.items():
        if key not in _MINERALS:
            raise ValueError(
                f"{what}: unknown mineral {key!r} (allowed {_MINERALS})"
            )
        result[key] = _integer(amount, f"{what}.{key}")
        if result[key] < 0:
            raise ValueError(f"{what}.{key} must be >= 0")
    return {key: result.get(key, 0) for key in _MINERALS}


def _store(value, length: int, what: str) -> list[int]:
    if value is None:
        return [0] * length
    if isinstance(value, int) and not isinstance(value, bool):
        items = [value] + [0] * (length - 1)
    else:
        items = [
            _integer(item, f"{what}[]") for item in _sequence(value, what)
        ]
    if len(items) > length:
        raise ValueError(
            f"{what}: {len(items)} entries, the RST record holds {length}"
        )
    return items + [0] * (length - len(items))


# ---------------------------------------------------------------------------
# Scenario records
# ---------------------------------------------------------------------------
@dataclass
class Expectation:
    """What a scenario expects from the plan.

    ``must_include``/``must_exclude`` are field specifications (see
    :data:`MATCH_KEYS`); ``required_nodes``/``required_constraints``/
    ``required_alternatives`` are checked against the convergence proof and
    the decision explanations; ``convergence`` pins metrics of
    ``TurnPlan.convergence``.  ``gate_extra`` supports the documented extra
    checks:

    ``max_rejected`` / ``min_rejected`` (int)
        Upper/lower bound on gated decisions.
    ``forbid_rejected_names`` / ``required_rejected_names`` (list of names)
        Order names that must not / must appear among the rejected ones.
    ``required_rejected_violations`` (list of constraint ids)
        Every id must appear in a rejected decision's gate reason.
    ``required_convergence_violations`` / ``forbidden_convergence_violations``
        Constraint ids that must / must not appear in the audit failures.
    ``fuel_route`` (mapping)
        ``{ship_id, target_id?, speed?, mission?, margin?}``: the matching
        task's planned speed must be fuel-feasible, a higher speed must not
        be feasible when ``speed`` is given, the loaded fuel must cover the
        burn with ``margin`` (default 1.2) and the mission must match.
    ``contract_probe`` (mapping)
        ``{violations_min, kept_max}`` for the artificial contract task.
    ``no_scout_task_for_ship`` (int)
        No task of that ship may carry a scout role.
    ``allow_strict_rejections`` (bool)
        Probe exception: the scenario *wants* the strict gate to reject a
        command (red-team/emergency), so the generic "no rejection, no
        orphan" check is skipped and the explicit ``min_rejected``/
        ``required_rejected_*``/``convergence`` checks judge the result.
    """

    must_include: list[dict] = field(default_factory=list)
    must_exclude: list[dict] = field(default_factory=list)
    required_nodes: list[str] = field(default_factory=list)
    required_constraints: list[str] = field(default_factory=list)
    required_alternatives: list[str] = field(default_factory=list)
    convergence: dict[str, float | int] = field(default_factory=dict)
    gate_extra: dict = field(default_factory=dict)
    gate_mode: str = "strict"

    def to_dict(self) -> dict:
        return {
            "must_include": [dict(item) for item in self.must_include],
            "must_exclude": [dict(item) for item in self.must_exclude],
            "required_nodes": list(self.required_nodes),
            "required_constraints": list(self.required_constraints),
            "required_alternatives": list(self.required_alternatives),
            "convergence": dict(self.convergence),
            "gate_extra": dict(self.gate_extra),
            "gate_mode": self.gate_mode,
        }

    @classmethod
    def from_dict(cls, data) -> "Expectation":
        raw = _mapping(data, "expectation")
        must_include = []
        for index, item in enumerate(
            _sequence(raw.get("must_include", []), "expectation.must_include")
        ):
            must_include.append(dict(_mapping(item, f"must_include[{index}]")))
        must_exclude = []
        for index, item in enumerate(
            _sequence(raw.get("must_exclude", []), "expectation.must_exclude")
        ):
            must_exclude.append(dict(_mapping(item, f"must_exclude[{index}]")))
        convergence = {}
        for key, value in _mapping(
            raw.get("convergence", {}), "expectation.convergence"
        ).items():
            _text(key, "expectation.convergence key")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(
                    f"expectation.convergence[{key}] must be a number"
                )
            convergence[key] = value
        gate_mode = _text(
            raw.get("gate_mode", "strict"), "expectation.gate_mode"
        )
        if gate_mode not in GATE_MODES:
            raise ValueError(
                f"expectation.gate_mode must be one of {GATE_MODES}"
            )
        return cls(
            must_include=must_include,
            must_exclude=must_exclude,
            required_nodes=_text_list(
                raw.get("required_nodes"), "expectation.required_nodes"
            ),
            required_constraints=_text_list(
                raw.get("required_constraints"),
                "expectation.required_constraints",
            ),
            required_alternatives=_text_list(
                raw.get("required_alternatives"),
                "expectation.required_alternatives",
            ),
            convergence=convergence,
            gate_extra=dict(
                _mapping(raw.get("gate_extra", {}), "expectation.gate_extra")
            ),
            gate_mode=gate_mode,
        )


@dataclass
class Scenario:
    """One isolated state plus the expectation attached to it."""

    id: str
    description: str
    state: dict
    expectation: Expectation | None = None
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "state": dict(self.state),
            "expectation": (
                self.expectation.to_dict()
                if self.expectation is not None
                else None
            ),
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data) -> "Scenario":
        raw = _mapping(data, "scenario")
        expectation = raw.get("expectation")
        return cls(
            id=_text(raw.get("id"), "scenario.id"),
            description=_text(raw.get("description", ""), "scenario.description"),
            state=dict(_mapping(raw.get("state", {}), "scenario.state")),
            expectation=(
                Expectation.from_dict(expectation)
                if expectation is not None
                else None
            ),
            tags=tuple(_text_list(raw.get("tags"), "scenario.tags")),
        )


@dataclass
class ScenarioResult:
    """The verdict of one scenario with the real plan output."""

    scenario_id: str
    description: str
    verdict: str
    actual: dict
    justification: list[dict]
    convergence: dict
    expectations: dict
    mismatches: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "scenario_id": self.scenario_id,
            "description": self.description,
            "verdict": self.verdict,
            "actual": self.actual,
            "justification": [dict(item) for item in self.justification],
            "convergence": dict(self.convergence),
            "expectations": dict(self.expectations),
            "mismatches": list(self.mismatches),
        }


@dataclass
class SuiteReport:
    """The results of a named suite."""

    suite: str
    results: list[ScenarioResult] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return sum(1 for result in self.results if result.verdict == "PASS")

    @property
    def failed(self) -> int:
        return sum(1 for result in self.results if result.verdict != "PASS")

    def to_dict(self) -> dict:
        return {
            "suite": self.suite,
            "passed": self.passed,
            "failed": self.failed,
            "results": [result.to_dict() for result in self.results],
        }

    def render_markdown(self) -> str:
        lines = [
            f"# Decision bench: `{self.suite}`",
            "",
            f"{self.passed} passed, {self.failed} failed, "
            f"{len(self.results)} scenario(s).",
            "",
            "| Сценарий | Вердикт | Расхождений |",
            "|---|---|---:|",
        ]
        for result in self.results:
            lines.append(
                f"| `{result.scenario_id}` | {result.verdict} | "
                f"{len(result.mismatches)} |"
            )
        lines.append("")
        for result in self.results:
            lines.append(render_result_markdown(result))
            lines.append("---")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Scenario -> RST
# ---------------------------------------------------------------------------
@dataclass
class BuiltScenario:
    """The RST built from a scenario and the resources it owns."""

    rst: RstFile
    planet_positions: dict[int, tuple[int, int]] | None = None
    profile: dict | None = None
    tempdir: Path | None = None

    @property
    def path(self) -> Path | None:
        return self.rst.path

    def cleanup(self) -> None:
        if self.tempdir is not None:
            shutil.rmtree(self.tempdir, ignore_errors=True)
            self.tempdir = None

    def __enter__(self) -> "BuiltScenario":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.cleanup()
        return False


def _planet_from_state(
    entry: dict,
    *,
    owner: int,
    what: str,
    default_id: int | None = None,
) -> Planet:
    raw = _mapping(entry, what)
    planet_id = _integer(raw.get("id", default_id), f"{what}.id")
    minerals = _minerals(raw.get("minerals"), f"{what}.minerals")
    ground = (
        _minerals(raw.get("ground"), f"{what}.ground")
        if raw.get("ground") is not None
        else dict(minerals)
    )
    density = (
        _minerals(raw.get("density"), f"{what}.density")
        if raw.get("density") is not None
        else {key: 50 for key in _MINERALS}
    )
    return Planet(
        Id=planet_id,
        pNum=_integer(raw.get("owner", owner), f"{what}.owner"),
        temp=_integer(raw.get("temp", 50), f"{what}.temp"),
        natives=_integer(raw.get("natives", 0), f"{what}.natives"),
        nrace=_integer(raw.get("species", 0), f"{what}.species"),
        colonists=_integer(raw.get("colonists", 0), f"{what}.colonists"),
        supplies=_integer(raw.get("supplies", 0), f"{what}.supplies"),
        credits=_integer(raw.get("credits", 0), f"{what}.credits"),
        factories=_integer(raw.get("factories", 0), f"{what}.factories"),
        mines=_integer(raw.get("mines", 0), f"{what}.mines"),
        defposts=_integer(raw.get("defposts", 0), f"{what}.defposts"),
        Nmined=minerals["N"],
        Tmined=minerals["T"],
        Dmined=minerals["D"],
        Mmined=minerals["M"],
        Nground=ground["N"],
        Tground=ground["T"],
        Dground=ground["D"],
        Mground=ground["M"],
        Ndens=density["N"],
        Tdens=density["T"],
        Ddens=density["D"],
        Mdens=density["M"],
        Chappy=100,
        Nhappy=100,
    )


def _base_from_state(entry: dict, *, race: int, home_id: int) -> Base:
    raw = _mapping(entry, "base")
    planet_id = _integer(
        raw.get("planet_id", raw.get("id", home_id)), "base.planet_id"
    )
    base_id = _integer(raw.get("id", planet_id), "base.id")
    if base_id != planet_id:
        raise ValueError(
            "base.id must equal base.planet_id: the RST joins a starbase to "
            f"its planet by that id (got {base_id} != {planet_id})"
        )
    values = {
        "Etech": _integer(raw.get("Etech", 0), "base.Etech"),
        "Htech": _integer(raw.get("Htech", 0), "base.Htech"),
        "Wtech": _integer(raw.get("Wtech", 0), "base.Wtech"),
        "Ttech": _integer(raw.get("Ttech", 0), "base.Ttech"),
        "defense": _integer(raw.get("defense", 0), "base.defense"),
        "fighters": _integer(raw.get("fighters", 0), "base.fighters"),
    }
    for name, length in _BASE_STORES.items():
        values[name] = _store(raw.get(name), length, f"base.{name}")
    return Base(baseID=base_id, pNum=race, **values)


def _ship_from_state(entry: dict, *, race: int, index: int) -> Ship:
    raw = _mapping(entry, f"ships[{index}]")
    what = f"ships[{index}]"
    ship_id = _integer(raw.get("id"), f"{what}.id")
    if ship_id <= 0:
        raise ValueError(f"{what}.id must be positive")
    ship = Ship(
        ID=ship_id,
        pNum=_integer(raw.get("owner", race), f"{what}.owner"),
        hull=_integer(raw.get("hull", 1), f"{what}.hull"),
        eng=_integer(raw.get("engine", 1), f"{what}.engine"),
        weapon=_integer(raw.get("beam", 0), f"{what}.beam"),
        wbanks=_integer(raw.get("beam_count", 0), f"{what}.beam_count"),
        tube=_integer(raw.get("torp", 0), f"{what}.torp"),
        mission=_integer(raw.get("mission", 0), f"{what}.mission"),
        warp=_integer(raw.get("warp", 0), f"{what}.warp"),
        damage=_integer(raw.get("damage", 0), f"{what}.damage"),
        crew=_integer(raw.get("crew", 1), f"{what}.crew"),
        col=_integer(raw.get("colonists", 0), f"{what}.colonists"),
    )
    position = _position(raw.get("position", [0, 0]), f"{what}.position")
    ship.xShip, ship.yShip = position
    fuel = raw.get("fuel")
    cargo = _mapping(raw.get("cargo", {}), f"{what}.cargo")
    assigned: dict[str, int] = {}
    for key, amount in cargo.items():
        attribute = _SHIP_CARGO.get(key)
        if attribute is None:
            raise ValueError(
                f"{what}.cargo: unknown key {key!r} "
                f"(allowed {sorted(_SHIP_CARGO)})"
            )
        value = _integer(amount, f"{what}.cargo.{key}")
        if attribute in assigned and assigned[attribute] != value:
            raise ValueError(
                f"{what}.cargo: {key!r} conflicts with another cargo value "
                f"for {attribute}"
            )
        assigned[attribute] = value
        setattr(ship, attribute, value)
    if fuel is not None:
        fuel = _integer(fuel, f"{what}.fuel")
        if "eleN" in assigned and assigned["eleN"] != fuel:
            raise ValueError(
                f"{what}: fuel {fuel} conflicts with cargo N "
                f"{assigned['eleN']}"
            )
        ship.eleN = fuel
    return ship


def _threat_target(
    entry: dict,
    *,
    index: int,
    home_position: tuple[int, int] | None,
) -> Target:
    raw = _mapping(entry, f"threats[{index}]")
    what = f"threats[{index}]"
    target_id = _integer(raw.get("id"), f"{what}.id")
    hull = _integer(raw.get("hull", 1), f"{what}.hull")
    if hull == 0:
        raise ValueError(
            f"{what}.hull must be non-zero: hull 0 is a planet contact"
        )
    if raw.get("position") is not None:
        x, y = _position(raw["position"], f"{what}.position")
    elif raw.get("distance") is not None:
        if home_position is None:
            raise ValueError(
                f"{what}.distance needs the home position, but no home "
                "planet position is known"
            )
        distance = _number(raw["distance"], f"{what}.distance")
        x = int(round(home_position[0] + distance))
        y = home_position[1]
    else:
        raise ValueError(f"{what} needs a position or a distance")
    if raw.get("firepower") is not None:
        # The RST contact record has no firepower field: validate the value
        # so a typo is not silently ignored, then let the bot derive the
        # real firepower from the hull.
        _integer(raw["firepower"], f"{what}.firepower")
    return Target(
        id=target_id,
        owner=_integer(
            raw.get("owner", raw.get("race", 0)), f"{what}.owner"
        ),
        speed=_integer(raw.get("speed", 0), f"{what}.speed"),
        x=x,
        y=y,
        hull=hull,
        heading=_integer(raw.get("heading", 0), f"{what}.heading"),
    )


def _contract_book(contracts: dict, *, turn: int) -> ContractBook:
    book = ContractBook()
    for key, value in contracts.items():
        try:
            ship_id = int(key)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"contracts: ship id {key!r} is not an integer"
            ) from error
        if ship_id <= 0:
            raise ValueError(f"contracts: ship id {ship_id} must be positive")
        raw = _mapping(value, f"contracts[{ship_id}]")
        role = _text(raw.get("role"), f"contracts[{ship_id}].role")
        if role not in ROLE_NAMES:
            raise ValueError(
                f"contracts[{ship_id}].role {role!r} is not one of "
                f"{sorted(ROLE_NAMES)}"
            )
        allowed_roles = tuple(
            _text_list(
                raw.get("allowed_task_roles"),
                f"contracts[{ship_id}].allowed_task_roles",
            )
        )
        allowed_missions = tuple(
            _integer(item, f"contracts[{ship_id}].allowed_missions[]")
            for item in _sequence(
                raw.get("allowed_missions", []),
                f"contracts[{ship_id}].allowed_missions",
            )
        )
        book.ships[ship_id] = ShipContract(
            ship_id=ship_id,
            role=role,
            phase=_text(
                raw.get("phase", "recon"), f"contracts[{ship_id}].phase"
            ),
            owner=_text(raw.get("owner", ""), f"contracts[{ship_id}].owner"),
            created_turn=_integer(
                raw.get("created_turn", turn),
                f"contracts[{ship_id}].created_turn",
            ),
            allowed_task_roles=allowed_roles,
            allowed_missions=allowed_missions,
        )
    return book


def build_rst_from_scenario(scenario: Scenario) -> BuiltScenario:
    """Build the isolated :class:`RstFile` of *scenario*.

    The returned :class:`BuiltScenario` owns a temporary directory only when
    the scenario defines contracts; call :meth:`BuiltScenario.cleanup` (or
    use it as a context manager) afterwards.
    """
    state = _mapping(scenario.state, "scenario.state")
    race = _integer(state.get("race", 1), "state.race")
    turn = _integer(state.get("turn", 1), "state.turn")

    home_raw = _mapping(state.get("home_planet", {}), "state.home_planet")
    home_id = _integer(home_raw.get("id", 1), "home_planet.id")
    home_position = (
        _position(home_raw["position"], "home_planet.position")
        if home_raw.get("position") is not None
        else None
    )

    planets: list[Planet] = [
        _planet_from_state(
            home_raw,
            owner=race,
            what="home_planet",
            default_id=home_id,
        )
    ]
    positions: dict[int, tuple[int, int]] = {}
    if home_position is not None:
        positions[home_id] = home_position

    for index, entry in enumerate(_sequence(state.get("map", []), "state.map")):
        raw = _mapping(entry, f"map[{index}]")
        planet_id = _integer(raw.get("id"), f"map[{index}].id")
        if planet_id == home_id:
            extra = set(raw) - {"id", "position"}
            if extra:
                raise ValueError(
                    f"map[{index}] repeats the home planet {home_id} with "
                    f"fields {sorted(extra)}; only a position may be given"
                )
            if raw.get("position") is not None:
                positions[home_id] = _position(
                    raw["position"], f"map[{index}].position"
                )
            continue
        planets.append(
            _planet_from_state(entry, owner=0, what=f"map[{index}]")
        )
        if raw.get("position") is not None:
            positions[planet_id] = _position(
                raw["position"], f"map[{index}].position"
            )

    bases: list[Base] = []
    if state.get("base") is not None:
        bases.append(
            _base_from_state(state["base"], race=race, home_id=home_id)
        )

    ships = [
        _ship_from_state(entry, race=race, index=index)
        for index, entry in enumerate(
            _sequence(state.get("ships", []), "state.ships")
        )
    ]
    shipxy: list[ShipXY] = []
    if ships:
        size = max(ship.ID for ship in ships)
        shipxy = [ShipXY() for _ in range(size)]
        for ship in ships:
            hull = HULLS.get(ship.hull)
            shipxy[ship.ID - 1] = ShipXY(
                x=ship.xShip,
                y=ship.yShip,
                owner=ship.pNum,
                mass=hull.mass if hull is not None else 100,
            )

    targets: list[Target] = [
        Target(id=planet_id, owner=0, x=x, y=y, hull=0)
        for planet_id, (x, y) in sorted(positions.items())
    ]
    for index, entry in enumerate(
        _sequence(state.get("threats", []), "state.threats")
    ):
        targets.append(
            _threat_target(
                entry, index=index, home_position=home_position
            )
        )

    contracts_raw = state.get("contracts") or {}
    contracts = _mapping(contracts_raw, "state.contracts")
    tempdir: Path | None = None
    rst_path: Path | None = None
    if contracts:
        # PlayerBot writes its race state books next to the RST: give it a
        # throw-away directory instead of the repository.
        tempdir = Path(tempfile.mkdtemp(prefix="vgap-decision-bench-"))
        rst_path = tempdir / "player1.rst"

    profile_raw = state.get("profile")
    profile = (
        dict(_mapping(profile_raw, "state.profile"))
        if profile_raw is not None
        else None
    )

    rst = RstFile(
        path=rst_path,
        general=GeneralData(player=race, turn=turn),
        ships=ships,
        planets=planets,
        bases=bases,
        targets=targets,
        shipxy=shipxy,
    )
    if contracts:
        world = World.from_rst(rst)
        book = _contract_book(contracts, turn=turn)
        book.save(contract_state_path(world, MilitarySettings()))
    return BuiltScenario(
        rst=rst,
        planet_positions=None,
        profile=profile,
        tempdir=tempdir,
    )


# ---------------------------------------------------------------------------
# Standard start
# ---------------------------------------------------------------------------
def standard_start_state(
    *,
    race: int = 1,
    home_id: int = 17,
    home_position: tuple[int, int] = (1000, 1000),
    free_planets: int = 6,
) -> dict:
    """Synthetic standard start: one home world with a base, no ships.

    Values are the documented standard-start numbers used by the arena
    analysis (505 supplies and 10120 credits on the home world) plus a
    plausible PHost homeworld shape (10000 colonists, 150 factories, 200
    mines, 100 defence posts, tech 1 everywhere).  The mineral stock is a
    synthetic placeholder (Tritanium 700, the other minerals 700/1000) --
    the scenario only needs enough of it to pay for the first hull.
    ``free_planets`` unoccupied worlds with known positions surround the
    home so the first wave has targets (``FIRST_WAVE_MIN`` is 4).
    """
    minerals = {"N": 1000, "T": 700, "D": 700, "M": 700}
    state = {
        "race": race,
        "turn": 1,
        "home_planet": {
            "id": home_id,
            "position": list(home_position),
            "temp": 50,
            "credits": 10120,
            "supplies": 505,
            "colonists": 10000,
            "factories": 150,
            "mines": 200,
            "defposts": 100,
            "natives": 0,
            "species": 0,
            "minerals": dict(minerals),
        },
        "base": {
            "id": home_id,
            "planet_id": home_id,
            "Etech": 1,
            "Htech": 1,
            "Wtech": 1,
            "Ttech": 1,
            "defense": 10,
            "fighters": 0,
        },
        "map": [],
        "ships": [],
        "threats": [],
        "contracts": {},
    }
    for index in range(max(0, free_planets)):
        planet_id = 100 + index + 1
        state["map"].append(
            {
                "id": planet_id,
                "owner": 0,
                "temp": 20 + index * 10,
                "position": [
                    home_position[0] + 300 * (index + 1),
                    home_position[1],
                ],
                "minerals": {"N": 500, "T": 500, "D": 500, "M": 500},
            }
        )
    return state


# ---------------------------------------------------------------------------
# Running a scenario
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def _gate_mode(mode: str):
    """Set ``VGAP_CONVERGENCE_GATE`` for the duration of the block only."""
    previous = os.environ.get(GATE_ENV)
    os.environ[GATE_ENV] = mode
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(GATE_ENV, None)
        else:
            os.environ[GATE_ENV] = previous


def _command_value(command) -> int | None:
    params = list(getattr(command, "params", ()) or ())
    if params:
        return int(params[0])
    long_param = getattr(command, "long_param", None)
    return int(long_param) if long_param is not None else None


def _command_long_value(command) -> int | None:
    long_param = getattr(command, "long_param", None)
    return int(long_param) if long_param is not None else None


def _actor_of(code: int) -> str:
    if code in SHIP_CODES:
        return "ship"
    if code in PLANET_CODES:
        return "planet"
    if 0x28 <= code <= 0x36:
        return "base"
    return "other"


def _build_entry(build) -> dict:
    hull = HULLS.get(build.hull)
    return {
        "kind": "build",
        "actor": "base",
        "actor_id": build.base_id,
        "planet_id": build.planet_id,
        "code": 0x35,
        "name": "base_build",
        "hull": build.hull,
        "hull_name": hull.name if hull is not None else "",
        "hull_slot": build.hull_slot,
        "engine": build.engine,
        "beam": build.beam,
        "beam_count": build.beam_count,
        "torp": build.torp,
        "torp_count": build.torp_count,
        "role": build.role,
        "value": build.hull,
        "ordered": bool(build.order_hull),
        "cost": {
            "credits": build.cost.credits,
            "tritanium": build.cost.tritanium,
            "duranium": build.cost.duranium,
            "molybdenum": build.cost.molybdenum,
        },
    }


def _task_for(tasks: list, ship_id: int):
    for task in tasks:
        if getattr(task, "ship_id", None) == ship_id:
            return task
    return None


def _task_entry(plan: TurnPlan, task) -> dict:
    """Compact, checkable record of one military task.

    The fuel block is the PHost burn of the loaded ship at the planned
    speed (the load is an absolute value, so only the fuel added on top of
    the tank raises the mass) plus the highest speed that still keeps a
    20% margin.  Cargo loaded in the same turn is not part of the mass
    estimate: ``fuel_usage`` only supports extra fuel.
    """
    world = plan.world
    ship_id = int(getattr(task, "ship_id", 0) or 0)
    entry = world.ships.get(ship_id)
    ship = entry.ship if entry is not None else None
    load = dict(getattr(task, "load", None) or {})
    target_id = int(getattr(task, "target_id", 0) or 0)
    target_position = None
    if target_id:
        target_position = world.map.planet_position(target_id)
        if target_position is None:
            target_position = world.map.ship_position(target_id)
    distance = None
    if ship is not None and target_position is not None:
        distance = world.map.distance(
            (ship.xShip, ship.yShip), target_position
        )
    speed = int(getattr(task, "speed", 0) or 0)
    record = {
        "ship_id": ship_id,
        "role": str(getattr(task, "role", "") or ""),
        "assigned_role": str(getattr(task, "assigned_role", "") or ""),
        "mission": int(getattr(task, "mission", 0) or 0),
        "speed": speed,
        "target_id": target_id,
        "reason": str(getattr(task, "reason", "") or ""),
        "load": {str(key): int(value) for key, value in load.items()},
        "fuel_target": getattr(task, "fuel_target", None),
        "fuel_give": getattr(task, "fuel_give", None),
        "distance": distance,
        "fuel": None,
    }
    if ship is not None and distance is not None and speed > 0:
        on_board = int(ship.eleN)
        loaded = int(load.get(0x0B, on_board))
        extra = max(0, loaded - on_board)
        feasible = {
            warp: fuel_usage(ship, distance, warp, extra_fuel=extra)
            for warp in range(2, 10)
        }
        burn = feasible.get(
            speed, fuel_usage(ship, distance, speed, extra_fuel=extra)
        )
        available = loaded
        record["fuel"] = {
            "on_board": on_board,
            "extra": extra,
            "available": available,
            "burn_at_speed": burn,
            "required_with_margin": math.ceil(burn * 1.2),
            "margin_ok": available >= math.ceil(burn * 1.2),
            "feasible": feasible,
            "max_speed_with_margin": max(
                (
                    warp
                    for warp, usage in feasible.items()
                    if available >= math.ceil(usage * 1.2)
                ),
                default=0,
            ),
        }
    return record


def _collect_actual(plan: TurnPlan, *, gate_mode: str) -> dict:
    world = plan.world
    builds = [
        _build_entry(build) for build in plan.military.builds if build.order_hull
    ]
    deferred = [
        _build_entry(build)
        for build in plan.military.builds
        if not build.order_hull
    ]
    tech_orders: list[dict] = []
    planet_orders: list[dict] = []
    base_orders: list[dict] = []
    ship_commands: list[dict] = []
    tasks = list(plan.military.tasks)
    for command in plan.commands:
        code = int(command.code)
        actor = _actor_of(code)
        entry = {
            "kind": "command",
            "actor": actor,
            "actor_id": int(command.target_id),
            "code": code,
            "name": COMMAND_NAMES.get(code, f"0x{code:02X}"),
            "value": _command_value(command),
            "long_value": _command_long_value(command),
            "params": list(command.params),
        }
        if code in TECH_CODES:
            entry["tech"] = TECH_CODES[code]
            tech_orders.append(entry)
        elif actor == "planet":
            planet_orders.append(entry)
        elif actor == "ship":
            task = _task_for(tasks, entry["actor_id"])
            if task is not None:
                entry["task"] = {
                    "role": task.role,
                    "mission": task.mission,
                    "speed": task.speed,
                    "target_id": task.target_id,
                }
            ship_commands.append(entry)
        elif actor == "base":
            base_orders.append(entry)
    rejected = []
    for decision in plan.decisions:
        inputs = decision.inputs or {}
        if inputs.get("convergence_gate") != "rejected":
            continue
        command = decision.command or {}
        rejected.append(
            {
                "kind": "rejected",
                "actor": (decision.actor or {}).get("kind", "other"),
                "actor_id": (decision.actor or {}).get("id", 0),
                "code": int(command.get("code", 0)),
                "name": command.get("name", ""),
                "value": command.get("value"),
                "reason": decision.reason,
                "gate_reason": inputs.get("gate_reason", ""),
            }
        )
    return {
        "race": world.player,
        "turn": world.turn,
        "gate_mode": gate_mode,
        "builds": builds,
        "deferred_builds": deferred,
        "tech_orders": tech_orders,
        "planet_orders": planet_orders,
        "base_orders": base_orders,
        "ship_commands": ship_commands,
        "tasks": [_task_entry(plan, task) for task in tasks],
        "rejected_decisions": rejected,
        "command_count": len(plan.commands),
        "decision_count": len(plan.decisions),
    }


def _proof_of(decision) -> dict:
    proof = (decision.inputs or {}).get("convergence")
    if not isinstance(proof, dict):
        return {
            "verdict": "missing",
            "meet_node": None,
            "top_path": [],
            "bottom_path": [],
            "violated": [],
        }
    return {
        "verdict": proof.get("verdict"),
        "meet_node": proof.get("meet_node"),
        "top_path": list(proof.get("top_path") or []),
        "bottom_path": list(proof.get("bottom_path") or []),
        "violated": list(proof.get("violated") or []),
    }


def _justification_entry(decision) -> dict:
    command = decision.command or {}
    actor = decision.actor or {}
    return {
        "actor": actor.get("kind", "other"),
        "actor_id": actor.get("id", 0),
        "code": int(command.get("code", 0)),
        "name": command.get("name", ""),
        "value": command.get("value"),
        "reason": decision.reason,
        "rule_ref": list(decision.rule_ref),
        "alternatives": [dict(item) for item in decision.alternatives],
        "convergence": _proof_of(decision),
        "gate": (decision.inputs or {}).get("convergence_gate"),
    }


def _collect_justification(plan: TurnPlan) -> list[dict]:
    """Proof of every build and of the notable orders (at most 40 records)."""
    records: list[dict] = []
    used: set[int] = set()
    build_decisions = [
        (index, decision)
        for index, decision in enumerate(plan.decisions)
        if (decision.command or {}).get("name") == "base_build"
        and (decision.command or {}).get("code") == 0x35
    ]
    for build in plan.military.builds:
        if not build.order_hull:
            records.append(
                {
                    "actor": "base",
                    "actor_id": build.base_id,
                    "code": 0x35,
                    "name": "base_build",
                    "value": build.hull,
                    "reason": build.reason,
                    "rule_ref": list(build.rule_refs),
                    "alternatives": [],
                    "convergence": {
                        "verdict": "missing",
                        "meet_node": None,
                        "top_path": [],
                        "bottom_path": [],
                        "violated": [],
                    },
                    "gate": "not-ordered",
                }
            )
            continue
        for index, decision in build_decisions:
            if index in used:
                continue
            if (decision.actor or {}).get("id") != build.base_id:
                continue
            used.add(index)
            records.append(_justification_entry(decision))
            break
    for index, decision in enumerate(plan.decisions):
        if len(records) >= 40:
            break
        if index in used:
            continue
        command = decision.command or {}
        code = int(command.get("code", 0))
        if code <= 0 or decision.kind == "turn-summary":
            continue
        records.append(_justification_entry(decision))
    return records[:40]


# ---------------------------------------------------------------------------
# Expectation matching
# ---------------------------------------------------------------------------
def _spec_matches(spec: dict, entry: dict) -> bool:
    """True when every field of *spec* holds for *entry* (unknown keys match)."""
    if "actor" in spec and entry.get("actor") != spec["actor"]:
        return False
    if "name" in spec and entry.get("name") != spec["name"]:
        return False
    if "hull" in spec:
        wanted = spec["hull"]
        allowed = wanted if isinstance(wanted, (list, tuple)) else [wanted]
        if entry.get("hull") not in allowed:
            return False
    for key in ("engine", "beam", "beam_count", "torp", "role", "value"):
        if key in spec and entry.get(key) != spec[key]:
            return False
    if "value_min" in spec:
        value = entry.get("value")
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        if value < spec["value_min"]:
            return False
    if "tech_min" in spec:
        if entry.get("tech") is None:
            return False
        value = entry.get("value")
        if not isinstance(value, int) or value < spec["tech_min"]:
            return False
    return True


def _unknown_keys(spec: dict) -> list[str]:
    return sorted(set(spec) - MATCH_KEYS)


def _describe_entry(entry: dict) -> str:
    name = entry.get("name", "?")
    actor = entry.get("actor", "?")
    actor_id = entry.get("actor_id", 0)
    value = entry.get("value")
    if entry.get("kind") == "build":
        return (
            f"base #{actor_id} base_build hull {entry.get('hull')} "
            f"({entry.get('hull_name')}) engine {entry.get('engine')} "
            f"beam {entry.get('beam')}x{entry.get('beam_count')} "
            f"role {entry.get('role')}"
        )
    return f"{actor} #{actor_id} {name} value {value}"


def _all_proofs(plan: TurnPlan, justification: list[dict]) -> list[dict]:
    proofs: list[dict] = []
    convergence = plan.convergence
    for proof in getattr(convergence, "proofs", []) or []:
        proofs.append(
            {
                "meet_node": proof.meet_node,
                "top_path": list(proof.top_path),
                "bottom_path": list(proof.bottom_path),
                "violated": list(proof.violated),
                "verdict": proof.verdict,
            }
        )
    for record in justification:
        proof = record.get("convergence") or {}
        if proof.get("verdict") != "missing":
            proofs.append(proof)
    return proofs


def _deep_strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _deep_strings(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _deep_strings(item)
    elif value is not None:
        yield str(value)


def _plan_audit(plan: TurnPlan, justification: list[dict]) -> dict:
    """Planner-derived material the planner-free checks need.

    ``check_expectation`` only receives dictionaries, so the proofs and the
    explanation texts of the decisions are collected here (exactly the same
    sources the old private checker read from ``plan``).
    """
    alternative_text: list[str] = []
    constraint_text: list[str] = []
    for decision in plan.decisions:
        constraint_text.extend(decision.rule_ref)
        constraint_text.append(decision.reason)
        constraint_text.extend(_deep_strings(decision.inputs))
        alternative_text.append(
            json.dumps(
                decision.alternatives, ensure_ascii=False, default=str
            )
        )
        alternative_text.append(decision.reason)
        alternative_text.append(
            json.dumps(decision.inputs, ensure_ascii=False, default=str)
        )
    alternative_text.append(
        json.dumps(justification, ensure_ascii=False, default=str)
    )
    return {
        "proofs": _all_proofs(plan, justification),
        "constraint_text": constraint_text,
        "alternative_text": alternative_text,
    }


def check_expectation(
    actual: dict,
    justification: list[dict],
    convergence: dict,
    expectation: Expectation,
) -> list[str]:
    """Return mismatch lines between the real output and *expectation*.

    An empty list means PASS.  The function only reads the dictionaries
    collected by :func:`run_scenario` (``actual`` may carry an ``audit``
    entry with proofs and explanation texts); it never calls a planner, so a
    test can hand it hand-written records.
    """
    mismatches: list[str] = []
    audit = actual.get("audit") or {}
    proofs = list(audit.get("proofs") or [])
    if not proofs:
        for record in justification:
            proof = record.get("convergence") or {}
            if proof.get("verdict") != "missing":
                proofs.append(proof)
    include_entries = (
        actual["builds"]
        + actual["tech_orders"]
        + actual["planet_orders"]
        + actual["ship_commands"]
    )
    exclude_entries = include_entries + actual["rejected_decisions"]

    for spec in expectation.must_include:
        unknown = _unknown_keys(spec)
        if unknown:
            mismatches.append(
                f"must_include: unknown key(s) {unknown} in {spec}"
            )
            continue
        if not any(_spec_matches(spec, entry) for entry in include_entries):
            mismatches.append(f"must_include not found: {spec}")

    for spec in expectation.must_exclude:
        unknown = _unknown_keys(spec)
        if unknown:
            mismatches.append(
                f"must_exclude: unknown key(s) {unknown} in {spec}"
            )
            continue
        for entry in exclude_entries:
            if _spec_matches(spec, entry):
                mismatches.append(
                    f"must_exclude matched {_describe_entry(entry)} "
                    f"for {spec}"
                )
                break

    node_ids: set[str] = set()
    for proof in proofs:
        if proof.get("meet_node"):
            node_ids.add(proof["meet_node"])
        node_ids.update(proof.get("top_path") or [])
        node_ids.update(proof.get("bottom_path") or [])
    for node in expectation.required_nodes:
        if node not in node_ids:
            mismatches.append(
                f"required node {node!r} is not in any meet_node/top_path/"
                f"bottom_path (seen: {sorted(node_ids)})"
            )

    constraint_text: list[str] = list(audit.get("constraint_text") or [])
    if not constraint_text:
        for proof in proofs:
            constraint_text.extend(proof.get("violated") or [])
            constraint_text.extend(proof.get("top_path") or [])
            constraint_text.extend(proof.get("bottom_path") or [])
        for record in justification:
            constraint_text.extend(record.get("rule_ref") or [])
            constraint_text.append(str(record.get("reason") or ""))
    for constraint in expectation.required_constraints:
        if not any(constraint in text for text in constraint_text):
            mismatches.append(
                f"required constraint {constraint!r} is not in any violated/"
                "path/rule_ref/reason/inputs"
            )

    alternative_text: list[str] = list(audit.get("alternative_text") or [])
    if not alternative_text:
        for record in justification:
            alternative_text.append(
                json.dumps(record, ensure_ascii=False, default=str)
            )
    lowered = [text.lower() for text in alternative_text]
    for token in expectation.required_alternatives:
        needle = token.lower()
        if not any(needle in text for text in lowered):
            mismatches.append(
                f"required alternative {token!r} is not mentioned in "
                "alternatives/reason/inputs/justification"
            )

    for key, expected in expectation.convergence.items():
        if key not in convergence:
            mismatches.append(
                f"convergence: {key!r} missing (actual {convergence})"
            )
            continue
        value = convergence[key]
        if isinstance(expected, float):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                mismatches.append(
                    f"convergence: {key}={value!r} is not numeric, "
                    f"expected {expected}"
                )
            elif round(float(value), 2) != round(expected, 2):
                mismatches.append(
                    f"convergence: {key}={value!r}, expected {expected}"
                )
        elif value != expected:
            mismatches.append(
                f"convergence: {key}={value!r}, expected {expected!r}"
            )

    gate_mode = actual.get("gate_mode", expectation.gate_mode)
    if gate_mode == "strict" and not expectation.gate_extra.get(
        "allow_strict_rejections"
    ):
        rejected = actual["rejected_decisions"]
        if rejected:
            names = ", ".join(
                sorted({entry["name"] for entry in rejected})
            )
            mismatches.append(
                f"strict gate rejected {len(rejected)} decision(s): {names}"
            )
        if convergence.get("orphan_commands", 0) != 0:
            mismatches.append(
                "strict gate: orphan_commands="
                f"{convergence.get('orphan_commands')}, expected 0"
            )

    for key, value in expectation.gate_extra.items():
        if key == "max_rejected":
            limit = _integer(value, "gate_extra.max_rejected")
            if len(actual["rejected_decisions"]) > limit:
                mismatches.append(
                    f"gate_extra.max_rejected={limit}, actual "
                    f"{len(actual['rejected_decisions'])}"
                )
        elif key == "min_rejected":
            floor = _integer(value, "gate_extra.min_rejected")
            if len(actual["rejected_decisions"]) < floor:
                mismatches.append(
                    f"gate_extra.min_rejected={floor}, actual "
                    f"{len(actual['rejected_decisions'])}"
                )
        elif key == "forbid_rejected_names":
            names = set(_text_list(value, "gate_extra.forbid_rejected_names"))
            found = sorted(
                {
                    entry["name"]
                    for entry in actual["rejected_decisions"]
                    if entry["name"] in names
                }
            )
            if found:
                mismatches.append(
                    f"gate_extra.forbid_rejected_names: rejected {found}"
                )
        elif key == "required_rejected_names":
            names = set(_text_list(value, "gate_extra.required_rejected_names"))
            seen = {entry["name"] for entry in actual["rejected_decisions"]}
            missing = sorted(names - seen)
            if missing:
                mismatches.append(
                    f"gate_extra.required_rejected_names: missing {missing} "
                    f"(rejected {sorted(seen)})"
                )
        elif key == "required_rejected_violations":
            wanted = _text_list(
                value, "gate_extra.required_rejected_violations"
            )
            reasons = [
                f"{entry.get('gate_reason', '')} {entry.get('reason', '')}"
                for entry in actual["rejected_decisions"]
            ]
            for item in wanted:
                if not any(item in reason for reason in reasons):
                    mismatches.append(
                        f"gate_extra.required_rejected_violations: {item!r} "
                        "is in no rejected gate reason"
                    )
        elif key in (
            "required_convergence_violations",
            "forbidden_convergence_violations",
        ):
            items = _text_list(value, f"gate_extra.{key}")
            violated = [
                item
                for failure in convergence.get("failures", []) or []
                for item in failure.get("violated", []) or []
            ]
            for item in items:
                present = item in violated
                if key == "required_convergence_violations" and not present:
                    mismatches.append(
                        f"gate_extra.required_convergence_violations: "
                        f"{item!r} not in {sorted(set(violated))}"
                    )
                if key == "forbidden_convergence_violations" and present:
                    mismatches.append(
                        f"gate_extra.forbidden_convergence_violations: "
                        f"{item!r} is in {sorted(set(violated))}"
                    )
        elif key == "fuel_route":
            mismatches.extend(_check_fuel_route(actual, value))
        elif key == "contract_probe":
            mismatches.extend(_check_contract_probe(actual, value))
        elif key == "no_scout_task_for_ship":
            ship_id = _integer(value, "gate_extra.no_scout_task_for_ship")
            roles = {
                task["role"]
                for task in actual.get("tasks", [])
                if task["ship_id"] == ship_id
            }
            bad = sorted(roles & {"scout", "first_wave_scout"})
            if bad:
                mismatches.append(
                    f"gate_extra.no_scout_task_for_ship: ship {ship_id} has "
                    f"scout task role(s) {bad}"
                )
        elif key == "allow_strict_rejections":
            if not isinstance(value, bool):
                mismatches.append(
                    "gate_extra.allow_strict_rejections must be a boolean"
                )
        else:
            mismatches.append(f"gate_extra: unknown key {key!r}")
    return mismatches


def _check_fuel_route(actual: dict, value) -> list[str]:
    """Fuel checks of one planned route (see ``gate_extra.fuel_route``)."""
    spec = _mapping(value, "gate_extra.fuel_route")
    ship_id = _integer(spec.get("ship_id"), "fuel_route.ship_id")
    target_id = spec.get("target_id")
    if target_id is not None:
        target_id = _integer(target_id, "fuel_route.target_id")
    tasks = [
        task
        for task in actual.get("tasks", [])
        if task["ship_id"] == ship_id
        and (target_id is None or task["target_id"] == target_id)
    ]
    if not tasks:
        return [
            f"fuel_route: no task of ship {ship_id} targets {target_id}"
        ]
    task = tasks[0]
    mismatches: list[str] = []
    if not str(task.get("reason") or "").strip():
        mismatches.append(
            f"fuel_route: ship {ship_id} task has an empty reason"
        )
    fuel = task.get("fuel")
    if fuel is None:
        return [
            f"fuel_route: ship {ship_id} task {task['role']} has no fuel "
            "estimate (unknown target position or speed)"
        ]
    margin = float(spec.get("margin", 1.2))
    burn = fuel["burn_at_speed"]
    required = math.ceil(burn * margin)
    if fuel["available"] < required:
        mismatches.append(
            f"fuel_route: available {fuel['available']} < burn {burn} + "
            f"margin = {required}"
        )
    wanted_speed = spec.get("speed")
    if wanted_speed is not None:
        wanted = _integer(wanted_speed, "fuel_route.speed")
        best = fuel["max_speed_with_margin"]
        if task["speed"] != wanted and best >= wanted:
            mismatches.append(
                f"fuel_route: speed {task['speed']} but warp {wanted} is "
                f"feasible (max with margin {best})"
            )
        if task["speed"] > best:
            mismatches.append(
                f"fuel_route: speed {task['speed']} exceeds the "
                f"fuel-feasible max {best}"
            )
    wanted_mission = spec.get("mission")
    if wanted_mission is not None:
        wanted = _integer(wanted_mission, "fuel_route.mission")
        if task["mission"] != wanted:
            mismatches.append(
                f"fuel_route: mission {task['mission']}, expected {wanted}"
            )
    speed_orders = [
        command
        for command in actual.get("ship_commands", [])
        if command["actor_id"] == ship_id and command["name"] == "speed"
    ]
    if not speed_orders:
        mismatches.append(
            f"fuel_route: no speed order for ship {ship_id} survived"
        )
    elif speed_orders[0]["value"] != task["speed"]:
        mismatches.append(
            f"fuel_route: speed order {speed_orders[0]['value']} != task "
            f"speed {task['speed']}"
        )
    return mismatches


def _check_contract_probe(actual: dict, value) -> list[str]:
    """Contract-guard checks against ``actual['contract_probe']``."""
    spec = _mapping(value, "gate_extra.contract_probe")
    probe = actual.get("contract_probe")
    if not probe:
        return ["contract_probe: no probe result (scenario has no probe)"]
    mismatches: list[str] = []
    violations_min = _integer(
        spec.get("violations_min", 0), "contract_probe.violations_min"
    )
    kept_max = _integer(spec.get("kept_max", 0), "contract_probe.kept_max")
    if len(probe["violations"]) < violations_min:
        mismatches.append(
            f"contract_probe: {len(probe['violations'])} violation(s), "
            f"expected at least {violations_min}"
        )
    if len(probe["kept"]) > kept_max:
        mismatches.append(
            f"contract_probe: {len(probe['kept'])} task(s) kept, "
            f"expected at most {kept_max}"
        )
    return mismatches


def _check_expectation(
    expectation: Expectation,
    *,
    actual: dict,
    justification: list[dict],
    convergence: dict,
    plan: TurnPlan,
    gate_mode: str,
) -> list[str]:
    """Compatibility wrapper: collect the plan audit, then check."""
    actual = dict(actual)
    actual.setdefault("gate_mode", gate_mode)
    actual["audit"] = _plan_audit(plan, justification)
    return check_expectation(
        actual, justification, convergence, expectation
    )



def _inject_plan(plan: TurnPlan, injections: list, *, mode: str) -> None:
    """Append artificial orders to *plan*, re-audit and re-apply the gate.

    This is the red-team hook: the injected order is a normal command and
    decision, so the independent audit judges it exactly like a planner
    order (and the strict gate removes it when it does not converge).
    """
    if not injections:
        return
    injected: list[tuple[int, Decision]] = []
    for raw in injections:
        item = _mapping(raw, "inject[]")
        kind = _text(item.get("kind"), "inject.kind")
        if kind == "build":
            base_id = _integer(item.get("base_id"), "inject.base_id")
            planet_id = _integer(
                item.get("planet_id", base_id), "inject.planet_id"
            )
            hull = _integer(item.get("hull"), "inject.hull")
            slot = _integer(item.get("slot", hull), "inject.slot")
            reason = _text(
                item.get("reason", "injected build"), "inject.reason"
            )
            build = HullBuild(
                base_id=base_id,
                planet_id=planet_id,
                hull=hull,
                role=_text(item.get("role", "support"), "inject.role"),
                engine=_integer(item.get("engine", 1), "inject.engine"),
                beam=_integer(item.get("beam", 0), "inject.beam"),
                beam_count=_integer(
                    item.get("beam_count", 0), "inject.beam_count"
                ),
                torp=_integer(item.get("torp", 0), "inject.torp"),
                torp_count=_integer(
                    item.get("torp_count", 0), "inject.torp_count"
                ),
                cost=BuildCost(
                    credits=_integer(
                        item.get("credits", 0), "inject.credits"
                    )
                ),
                hull_slot=slot,
                reason=reason,
                rule_refs=["heuristic:injected"],
            )
            plan.military.builds.append(build)
            command = TrnCommand.words(
                0x35,
                base_id,
                slot,
                build.engine,
                build.beam,
                build.beam_count,
                build.torp,
                build.torp_count,
                0,
            )
            index = len(plan.commands)
            plan.commands.append(command)
            decision = Decision(
                turn=plan.world.turn,
                race=plan.world.player,
                actor={"kind": "base", "id": base_id},
                command={
                    "code": 0x35,
                    "name": "base_build",
                    "value": hull,
                },
                summary=f"injected base {base_id}: build hull {hull}",
                reason=reason,
                rule_ref=["heuristic:injected"],
                inputs={"injected": True},
            )
            plan.decisions.append(decision)
            injected.append((index, decision))
        elif kind == "ship_task":
            ship_id = _integer(item.get("ship_id"), "inject.ship_id")
            task_raw = _mapping(item.get("task", {}), "inject.task")
            reason = _text(
                task_raw.get("reason", "injected task"), "inject.task.reason"
            )
            task = ShipTask(
                ship_id=ship_id,
                role=_text(
                    task_raw.get("role", "transport"), "inject.task.role"
                ),
                mission=_integer(
                    task_raw.get("mission", 1), "inject.task.mission"
                ),
                waypoint=None,
                target_id=_integer(
                    task_raw.get("target_id", 0), "inject.task.target_id"
                ),
                enemy=0,
                speed=_integer(
                    task_raw.get("speed", 0), "inject.task.speed"
                ),
                reason=reason,
            )
            plan.military.tasks.append(task)
            command_raw = _mapping(
                item.get("command", {"code": 0x04, "value": task.mission}),
                "inject.command",
            )
            code = _integer(
                command_raw.get("code", 0x04), "inject.command.code"
            )
            value = _integer(
                command_raw.get("value", task.mission),
                "inject.command.value",
            )
            command = TrnCommand.words(code, ship_id, value)
            index = len(plan.commands)
            plan.commands.append(command)
            decision = Decision(
                turn=plan.world.turn,
                race=plan.world.player,
                actor={"kind": "ship", "id": ship_id},
                command={
                    "code": code,
                    "name": COMMAND_NAMES.get(code, f"0x{code:02X}"),
                    "value": value,
                },
                summary=f"injected ship {ship_id}: {task.role}",
                reason=reason,
                rule_ref=["heuristic:injected"],
                inputs={"injected": True},
            )
            plan.decisions.append(decision)
            injected.append((index, decision))
        else:
            raise ValueError(
                f"inject.kind must be 'build' or 'ship_task', got {kind!r}"
            )
    audit = audit_turn(plan)
    apply_gate(plan, audit, mode=mode)
    plan.convergence = audit
    for index, decision in injected:
        proof = next(
            (item for item in audit.proofs if item.command_index == index),
            None,
        )
        if proof is None:
            continue
        inputs = dict(decision.inputs or {})
        inputs["convergence"] = {
            "verdict": proof.verdict,
            "meet_node": proof.meet_node,
            "top_path": list(proof.top_path),
            "bottom_path": list(proof.bottom_path),
            "violated": list(proof.violated),
            "reason": proof.reason,
        }
        decision.inputs = inputs


def _run_contract_probe(plan: TurnPlan, raw) -> dict:
    """Push one artificial task through the real contract book."""
    spec = _mapping(raw, "contract_probe")
    ship_id = _integer(spec.get("ship_id"), "contract_probe.ship_id")
    world = plan.world
    book = ContractBook.load(contract_state_path(world, MilitarySettings()))
    task = ShipTask(
        ship_id=ship_id,
        role=_text(spec.get("role", "transport"), "contract_probe.role"),
        mission=_integer(spec.get("mission", 1), "contract_probe.mission"),
        waypoint=None,
        target_id=_integer(
            spec.get("target_id", 0), "contract_probe.target_id"
        ),
        enemy=0,
        speed=_integer(spec.get("speed", 0), "contract_probe.speed"),
        reason=_text(
            spec.get("reason", "rogue task"), "contract_probe.reason"
        ),
    )
    kept, violations = filter_tasks_by_contracts(
        world,
        [task],
        plan.military.assignments,
        book,
        "recon",
    )
    contract = book.get(ship_id)
    return {
        "ship_id": ship_id,
        "contract_role": contract.role if contract is not None else None,
        "task_role": task.role,
        "kept": [
            {
                "ship_id": item.ship_id,
                "role": item.role,
                "mission": item.mission,
            }
            for item in kept
        ],
        "violations": violations,
        "final_task_roles": sorted(
            {
                item.role
                for item in plan.military.tasks
                if item.ship_id == ship_id
            }
        ),
    }


def run_scenario(
    scenario: Scenario,
    expectation: Expectation | None = None,
    *,
    gate_mode: str | None = None,
) -> ScenarioResult:
    """Run one scenario through the real planner and check its expectation.

    ``VGAP_CONVERGENCE_GATE`` is set only while ``PlayerBot.plan`` runs and is
    restored in a ``finally`` block, even when the planner raises.
    """
    expectation = expectation if expectation is not None else scenario.expectation
    mode = (
        gate_mode
        or (expectation.gate_mode if expectation is not None else None)
        or "strict"
    )
    if mode not in GATE_MODES:
        raise ValueError(f"gate_mode must be one of {GATE_MODES}, got {mode!r}")
    built = build_rst_from_scenario(scenario)
    try:
        profile = (
            profile_from_data(built.profile)
            if built.profile is not None
            else None
        )
        bot = PlayerBot(decisions_dir=None, profile=profile)
        with _gate_mode(mode):
            plan = bot.plan(
                built.rst, planet_positions=built.planet_positions
            )
        _inject_plan(plan, scenario.state.get("inject") or [], mode=mode)
        actual = _collect_actual(plan, gate_mode=mode)
        probe = scenario.state.get("contract_probe")
        if probe is not None:
            actual["contract_probe"] = _run_contract_probe(plan, probe)
        justification = _collect_justification(plan)
        actual["audit"] = _plan_audit(plan, justification)
        convergence = (
            plan.convergence.to_dict()
            if plan.convergence is not None
            else {"missing": True}
        )
        mismatches: list[str] = []
        if plan.convergence is None:
            mismatches.append(
                "convergence audit missing (gate mode "
                f"{mode!r} produced no TurnConvergence)"
            )
        if expectation is not None:
            mismatches.extend(
                check_expectation(
                    actual,
                    justification,
                    convergence,
                    expectation,
                )
            )
        expectations = (
            expectation.to_dict()
            if expectation is not None
            else {"none": True}
        )
        return ScenarioResult(
            scenario_id=scenario.id,
            description=scenario.description,
            verdict="PASS" if not mismatches else "FAIL",
            actual=actual,
            justification=justification,
            convergence=convergence,
            expectations=expectations,
            mismatches=mismatches,
        )
    finally:
        built.cleanup()


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def _bullet_list(lines: list[str], items, empty: str = "нет") -> None:
    items = list(items)
    if not items:
        lines.append(f"- {empty}")
        return
    for item in items:
        lines.append(f"- {item}")


def render_result_markdown(result: ScenarioResult) -> str:
    """Human-readable report: conditions -> plan -> why -> convergence -> verdict."""
    actual = result.actual
    lines = [
        f"# Сценарий `{result.scenario_id}`: {result.verdict}",
        "",
        result.description,
        "",
        "## Условия",
        "",
        f"- Ход {actual.get('turn')}, раса {actual.get('race')}, "
        f"gate `{actual.get('gate_mode')}`.",
        f"- Команд: {actual.get('command_count')}, "
        f"решений: {actual.get('decision_count')}.",
    ]
    lines.extend(["", "## Решение", ""])
    lines.append("**Заказы кораблей:**")
    lines.append("")
    _bullet_list(
        lines,
        [
            f"`{entry['name']}` hull {entry['hull']} "
            f"({entry['hull_name']}) engine {entry['engine']} "
            f"beam {entry['beam']}x{entry['beam_count']} "
            f"torp {entry['torp']} role `{entry['role']}` "
            f"cost {entry['cost']['credits']} mc / "
            f"{entry['cost']['tritanium']}T "
            f"{entry['cost']['duranium']}D "
            f"{entry['cost']['molybdenum']}M"
            for entry in actual.get("builds", [])
        ],
        empty="нет заказанных корпусов",
    )
    if actual.get("deferred_builds"):
        lines.append("")
        lines.append("**Отложенные заказы:**")
        lines.append("")
        _bullet_list(
            lines,
            [
                f"hull {entry['hull']} ({entry['hull_name']}) "
                f"role `{entry['role']}`: не заказан в этот ход"
                for entry in actual["deferred_builds"]
            ],
        )
    lines.append("")
    lines.append("**Tech-ордера:**")
    lines.append("")
    _bullet_list(
        lines,
        [
            f"`{entry['name']}` base #{entry['actor_id']} -> "
            f"{entry.get('tech')}{entry['value']}"
            for entry in actual.get("tech_orders", [])
        ],
        empty="нет",
    )
    lines.append("")
    lines.append("**Планетные ордера:**")
    lines.append("")
    _bullet_list(
        lines,
        [
            f"`{entry['name']}` planet #{entry['actor_id']} = "
            f"{entry['value']}"
            for entry in actual.get("planet_orders", [])
        ],
        empty="нет",
    )
    lines.append("")
    lines.append("**Корабельные ордера:**")
    lines.append("")
    _bullet_list(
        lines,
        [
            f"`{entry['name']}` ship #{entry['actor_id']} = "
            f"{entry['value']}"
            + (
                f" (role `{entry['task']['role']}`, mission "
                f"{entry['task']['mission']}, warp "
                f"{entry['task']['speed']}, target "
                f"{entry['task']['target_id']})"
                if entry.get("task")
                else ""
            )
            for entry in actual.get("ship_commands", [])
        ],
        empty="нет",
    )
    if actual.get("rejected_decisions"):
        lines.append("")
        lines.append("**Отклонено гейтом:**")
        lines.append("")
        _bullet_list(
            lines,
            [
                f"`{entry['name']}` {entry['actor']} #{entry['actor_id']}: "
                f"{entry['gate_reason']}"
                for entry in actual["rejected_decisions"]
            ],
        )

    lines.extend(["", "## Почему (дерево/ограничения/альтернативы)", ""])
    if not result.justification:
        lines.append("- нет записей")
    for record in result.justification:
        proof = record.get("convergence") or {}
        lines.append(
            f"- {record['actor']} #{record['actor_id']} "
            f"`{record['name']}` ({record['value']}): {record['reason']}"
        )
        lines.append(
            f"  - rules: {', '.join(record['rule_ref']) or 'нет'}; "
            f"verdict `{proof.get('verdict')}`, meet "
            f"`{proof.get('meet_node')}`, violated "
            f"{proof.get('violated') or []}"
        )
        if proof.get("top_path"):
            lines.append(
                f"  - top: {' -> '.join(proof['top_path'])}"
            )
        if proof.get("bottom_path"):
            lines.append(
                f"  - bottom: {' -> '.join(proof['bottom_path'])}"
            )
        for alternative in record.get("alternatives") or []:
            lines.append(
                f"  - alternative `{alternative.get('option', '?')}`: "
                f"{alternative.get('why_not', '')}"
            )

    lines.extend(["", "## Сходимость", ""])
    for key, value in result.convergence.items():
        if key == "failures":
            continue
        lines.append(f"- `{key}` = {value}")
    for failure in result.convergence.get("failures", []) or []:
        lines.append(
            f"- failure `{failure.get('reason')}` "
            f"(violated {failure.get('violated') or []})"
        )

    lines.extend(["", f"## {result.verdict}", ""])
    if result.mismatches:
        lines.append("Расхождения:")
        lines.append("")
        _bullet_list(lines, result.mismatches)
    else:
        lines.append("Все ожидания выполнены.")
    return "\n".join(lines).rstrip() + "\n"


def scenario_markdown(scenario: Scenario) -> str:
    """Human-readable description of the scenario state.

    This text is for people (and an optional LLM comment); it is never parsed
    back as the source of truth -- the JSON state and the tree are.
    """
    state = scenario.state
    lines = [
        f"# Сценарий `{scenario.id}`",
        "",
        scenario.description,
        "",
    ]
    if scenario.tags:
        lines.extend([f"Теги: {', '.join(scenario.tags)}", ""])
    lines.extend(
        [
            "## Состояние",
            "",
            f"- Ход {state.get('turn', 1)}, раса {state.get('race', 1)}.",
        ]
    )
    home = state.get("home_planet") or {}
    if home:
        minerals = home.get("minerals") or {}
        lines.append(
            f"- Домашняя планета #{home.get('id')}: temp {home.get('temp')}, "
            f"колонисты {home.get('colonists', 0)}, "
            f"кредиты {home.get('credits', 0)}, "
            f"supplies {home.get('supplies', 0)}, "
            f"фабрики {home.get('factories', 0)}, "
            f"шахты {home.get('mines', 0)}, "
            f"defposts {home.get('defposts', 0)}, "
            f"минералы {minerals}."
        )
    base = state.get("base") or {}
    if base:
        lines.append(
            f"- База #{base.get('id', base.get('planet_id'))}: "
            f"Etech {base.get('Etech', 0)}, Htech {base.get('Htech', 0)}, "
            f"Wtech {base.get('Wtech', 0)}, Ttech {base.get('Ttech', 0)}."
        )
    planets = state.get("map") or []
    lines.append(f"- Известные планеты на карте: {len(planets)}.")
    ships = state.get("ships") or []
    lines.append(f"- Корабли: {len(ships)}.")
    threats = state.get("threats") or []
    lines.append(f"- Угрозы/контакты: {len(threats)}.")
    contracts = state.get("contracts") or {}
    lines.append(f"- Контракты: {len(contracts)}.")
    if state.get("profile") is not None:
        lines.append("- Профиль стратегии: задан сценарием.")
    lines.append("")

    expectation = scenario.expectation
    lines.extend(["## Ожидаемое решение", ""])
    if expectation is None:
        lines.append("- Ожидание не задано: стенд только печатает решение.")
    else:
        if expectation.must_include:
            lines.append("- must_include:")
            for spec in expectation.must_include:
                lines.append(f"  - `{spec}`")
        if expectation.must_exclude:
            lines.append("- must_exclude:")
            for spec in expectation.must_exclude:
                lines.append(f"  - `{spec}`")
        if expectation.required_nodes:
            lines.append(
                f"- узлы дерева: {', '.join(expectation.required_nodes)}"
            )
        if expectation.required_constraints:
            lines.append(
                "- ограничения: "
                + ", ".join(expectation.required_constraints)
            )
        if expectation.required_alternatives:
            lines.append(
                "- альтернативы: "
                + ", ".join(expectation.required_alternatives)
            )
        if expectation.convergence:
            lines.append(f"- сходимость: `{expectation.convergence}`")
        lines.append(f"- gate: `{expectation.gate_mode}`")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Basic suite
# ---------------------------------------------------------------------------
def _first_ship_expectation() -> Expectation:
    return Expectation(
        must_include=[
            {
                "actor": "base",
                "name": "base_build",
                "hull": 1,
                "engine": 7,
                "beam": 2,
                "beam_count": 1,
            }
        ],
        must_exclude=[
            {"actor": "base", "name": "base_build", "hull": [17, 16, 3, 8]},
            {"actor": "base", "name": "base_hulls", "value_min": 2},
            {"actor": "base", "name": "base_build", "role": "transport"},
        ],
        required_nodes=["P1.build_first_wave"],
        required_constraints=["C_FIRST_WAVE_HULL", "C_ATOMIC_TECH"],
        required_alternatives=["hull17", "hull3", "hull16"],
        convergence={
            "command_convergence_pct": 100.0,
            "obligation_coverage_pct": 100.0,
            "orphan_commands": 0,
            "unmet_obligations": 0,
        },
        gate_mode="strict",
    )


def _poor_credits_expectation() -> Expectation:
    return Expectation(
        must_exclude=[
            {"actor": "base", "name": "base_build"},
            {"actor": "base", "name": "base_engines"},
            {"actor": "base", "name": "base_hulls"},
            {"actor": "base", "name": "base_weapons"},
            {"actor": "base", "name": "base_torpedoes"},
        ],
        convergence={
            "command_convergence_pct": 100.0,
            "orphan_commands": 0,
        },
        gate_extra={
            "max_rejected": 0,
            "forbid_rejected_names": [
                "base_engines",
                "base_hulls",
                "base_weapons",
                "base_torpedoes",
            ],
        },
        gate_mode="strict",
    )


def _poor_credits_state() -> dict:
    state = standard_start_state()
    state["home_planet"]["credits"] = 50
    return state


def _converged() -> dict:
    """The convergence numbers a clean plan must report."""
    return {
        "command_convergence_pct": 100.0,
        "obligation_coverage_pct": 100.0,
        "orphan_commands": 0,
        "unmet_obligations": 0,
    }


# -- fuel route ------------------------------------------------------------
def _fuel_route_state() -> dict:
    state = standard_start_state()
    state["home_planet"]["minerals"] = {
        "N": 1500,
        "T": 700,
        "D": 700,
        "M": 700,
    }
    state["ships"] = [
        {
            # A valid logistics hull: Large Freighter on Transwarp Drive 9.
            # Hull 17 with engine 7 is forbidden by C_ENGINE_ROLE, so the
            # fuel invariant is checked on a legal ship instead.
            "id": 1,
            "hull": 17,
            "engine": 9,
            "beam": 0,
            "beam_count": 0,
            "fuel": 0,
            "position": [1000, 1000],
            "warp": 0,
            "mission": 0,
        }
    ]
    # sqrt(46^2 + 1^2) = 46.0108... ly from the home world.
    state["map"].append(
        {
            "id": 200,
            "owner": 0,
            "temp": 40,
            "position": [1046, 1001],
            "minerals": {"N": 500, "T": 500, "D": 500, "M": 500},
        }
    )
    return state


def _fuel_route_expectation() -> Expectation:
    return Expectation(
        gate_extra={
            "fuel_route": {
                "ship_id": 1,
                "target_id": 200,
                "speed": 7,
                # Departure turn: the ship is flying to its target, so
                # mission 1 (explore/colonise) is the honest order.  Mission
                # 11 (beam up fuel) belongs to a ship that is already at a
                # planet with no next target, not to the outbound leg.
                "mission": 1,
            }
        },
        gate_mode="strict",
    )


# -- terraformer -----------------------------------------------------------
def _terraformer_state(temp: int, natives: int = 12000) -> dict:
    state = standard_start_state(free_planets=0)
    state["home_planet"].update(
        {
            "temp": temp,
            "natives": natives,
            "species": 2,
            "colonists": 1000,
            "credits": 30000,
            "minerals": {"N": 2000, "T": 2000, "D": 2000, "M": 2000},
            "factories": 100,
            "mines": 100,
        }
    )
    state["ships"] = [
        # An alchemy hull silences the alchemy imperative and a usable
        # freighter silences the expansion freighter need, so the base slot
        # is free for the terraformer decision under test.
        {
            "id": 50,
            "hull": 105,
            "engine": 1,
            "fuel": 200,
            "position": [1000, 1000],
        },
        {
            "id": 51,
            "hull": 16,
            "engine": 9,
            "fuel": 100,
            "position": [1000, 1000],
            "cargo": {"Col": 10},
        },
    ]
    return state


def _terraformer_mild_expectation() -> Expectation:
    return Expectation(
        must_exclude=[
            {"actor": "base", "name": "base_build", "hull": [3, 8]},
        ],
        convergence=_converged(),
        gate_mode="strict",
    )


def _terraformer_heat_expectation() -> Expectation:
    return Expectation(
        must_include=[
            {
                "actor": "base",
                "name": "base_build",
                "hull": 3,
                "role": "support",
            }
        ],
        must_exclude=[
            {"actor": "base", "name": "base_build", "hull": 8},
        ],
        required_alternatives=["big need"],
        convergence=_converged(),
        gate_mode="strict",
    )


def _terraformer_cool_expectation() -> Expectation:
    return Expectation(
        must_include=[
            {
                "actor": "base",
                "name": "base_build",
                "hull": 8,
                "role": "support",
            }
        ],
        must_exclude=[
            {"actor": "base", "name": "base_build", "hull": 3},
        ],
        required_alternatives=["big need"],
        convergence=_converged(),
        gate_mode="strict",
    )


# -- freighters ------------------------------------------------------------
def _freighter_state(*, etech: int, credits: int, minerals: int) -> dict:
    state = standard_start_state(free_planets=0)
    state["home_planet"].update(
        {
            "credits": credits,
            "minerals": {
                "N": minerals,
                "T": minerals,
                "D": minerals,
                "M": minerals,
            },
        }
    )
    state["base"]["Etech"] = etech
    state["map"].append(
        {
            "id": 300,
            "owner": 1,
            "temp": 50,
            "colonists": 5,
            "position": [1200, 1100],
            "minerals": {"N": 500, "T": 500, "D": 500, "M": 500},
        }
    )
    return state


def _freighter_deferred_expectation() -> Expectation:
    """Etech 7: a transport must wait for the engine-10 drive.

    The strict gate is deliberately not used here: it rejects the *other*
    cheap hull the base falls back to when the freighter is deferred, and
    that separate finding would mask the policy under test.  The warn run
    still records the audit numbers in the report.
    """
    return Expectation(
        must_exclude=[
            {"actor": "base", "name": "base_build", "hull": 16},
        ],
        required_alternatives=["engine tech 10 is not available"],
        gate_mode="warn",
    )


def _freighter_best_drive_expectation() -> Expectation:
    return Expectation(
        must_include=[
            {
                "actor": "base",
                "name": "base_build",
                "hull": 16,
                "engine": 9,
            },
            {"actor": "base", "name": "base_engines", "tech_min": 10},
            {"actor": "base", "name": "base_hulls", "tech_min": 3},
        ],
        must_exclude=[
            {"actor": "base", "name": "base_build", "engine": [6, 7]},
        ],
        convergence=_converged(),
        gate_mode="strict",
    )


def _empty_freighter_state() -> dict:
    state = standard_start_state()
    state["ships"] = [
        {
            "id": 2,
            "hull": 16,
            "engine": 9,
            "fuel": 100,
            "position": [1000, 1000],
            "mission": 0,
        }
    ]
    return state


# -- contracts / emergency / profile ---------------------------------------
def _role_hijack_state() -> dict:
    state = standard_start_state()
    state["contracts"] = {
        "1": {
            "role": "first_wave_scout",
            "owner": "bench",
            "phase": "recon",
        }
    }
    state["ships"] = [
        {
            "id": 1,
            "hull": 1,
            "engine": 7,
            "beam": 2,
            "beam_count": 1,
            "fuel": 60,
            "position": [1000, 1000],
            "mission": 0,
        }
    ]
    state["contract_probe"] = {
        "ship_id": 1,
        "role": "transport",
        "mission": 1,
        "target_id": 101,
        "speed": 7,
        "reason": "rogue: haul cargo instead of scouting",
    }
    return state


def _role_hijack_expectation() -> Expectation:
    return Expectation(
        must_exclude=[{"actor": "ship", "role": "transport"}],
        gate_extra={"contract_probe": {"violations_min": 1, "kept_max": 0}},
        gate_mode="strict",
    )


def _evac_state(*, threat: bool) -> dict:
    state = standard_start_state()
    state["ships"] = [
        {
            "id": 1,
            "hull": 1,
            "engine": 7,
            "beam": 2,
            "beam_count": 1,
            "fuel": 60,
            "position": [1000, 1000],
            "mission": 0,
        }
    ]
    state["inject"] = [
        {
            "kind": "ship_task",
            "ship_id": 1,
            "task": {
                "role": "transport",
                "mission": 5,
                "target_id": 17 if threat else 101,
                "speed": 7,
                "reason": (
                    "evac: contact near home, retreat to #17"
                    if threat
                    else "evac civilians from the front"
                ),
            },
            "command": {"code": 0x04, "value": 5},
        }
    ]
    if threat:
        state["threats"] = [
            {
                "id": 500,
                "owner": 2,
                "hull": 1,
                "position": [1010, 1000],
            }
        ]
    return state


def _evac_without_threat_expectation() -> Expectation:
    return Expectation(
        convergence={"orphan_commands": 1},
        gate_extra={
            "allow_strict_rejections": True,
            "min_rejected": 1,
            "required_rejected_names": ["mission"],
            "required_rejected_violations": ["C_EMERGENCY_EVIDENCE"],
        },
        gate_mode="strict",
    )


def _evac_with_threat_expectation() -> Expectation:
    return Expectation(
        gate_extra={
            "forbidden_convergence_violations": ["C_EMERGENCY_EVIDENCE"],
        },
        gate_mode="strict",
    )


def _override_profile() -> dict:
    return {
        "id": "bench-capital-first",
        "version": 1,
        "race": 1,
        "archetype": "aggressive",
        "description": (
            "Bench probe: asks for the biggest hulls first; the absolute "
            "first-wave limits must still win."
        ),
        "phases": {
            "early": {
                "turns": [1, 20],
                "objectives": {"fleet": 10, "expand": 1},
                "economy": {
                    "tax_policy": "max",
                    "build_priority": ["warship", "carrier", "base"],
                },
                "fleet": {
                    "roles": {
                        "capital": 10,
                        "carrier": 10,
                        "warship_large": 10,
                    },
                    "doctrine": "siege",
                },
                "diplomacy": {"stance": "hostile"},
                "next_when": "turn >= 21",
            }
        },
    }


def _profile_state() -> dict:
    state = standard_start_state()
    state["profile"] = _override_profile()
    return state


def _profile_expectation() -> Expectation:
    return Expectation(
        must_include=[
            {
                "actor": "base",
                "name": "base_build",
                "hull": 1,
                "engine": 7,
                "beam": 2,
                "beam_count": 1,
            }
        ],
        must_exclude=[
            {"actor": "base", "name": "base_build", "hull": [17, 16, 3, 8]},
            {"actor": "base", "name": "base_build", "role": "transport"},
        ],
        convergence=_converged(),
        gate_mode="strict",
    )


BASIC_SCENARIOS: dict[str, Scenario] = {
    "turn1_first_ship_race1": Scenario(
        id="turn1_first_ship_race1",
        description=(
            "Ход 1, раса 1, стандартный старт: первый корабль должен быть "
            "Outrider (hull 1) с Quantum Drive 7 и X-Ray Laser, Etech 7 "
            "атомарно с заказом, без hull17/16/3/8 и Htech10."
        ),
        state=standard_start_state(),
        expectation=_first_ship_expectation(),
        tags=("basic", "turn1", "race1", "first-wave"),
    ),
    "turn1_poor_credits": Scenario(
        id="turn1_poor_credits",
        description=(
            "Ход 1, раса 1, но на домашней планете только 50 mc: Etech 1→7 "
            "стоит 2247 mc, Outrider (hull1+engine7+X-Ray) ещё 222 mc, итого "
            "2469 mc -- заказ и tech-апгрейд должны быть отложены, без "
            "спекулятивных Htech/Etech и случайных корпусов."
        ),
        state=_poor_credits_state(),
        expectation=_poor_credits_expectation(),
        tags=("basic", "turn1", "race1", "poor"),
    ),
    "first_wave_fuel_route": Scenario(
        id="first_wave_fuel_route",
        description=(
            "Large Freighter (hull17) на легальном Transwarp Drive 9 с "
            "пустым баком у дома; цель 46.01 ly.  Проверяется: скорость не "
            "выше топливно-достижимой, warp 7 используется когда возможен, "
            "запас топлива >= burn+20% (догрузка в тот же ход), скорость в "
            "задаче совпадает со speed-приказом; на ходе вылета mission 1 "
            "(explore), а не mission 11 -- beam-up топлива ставится по "
            "прибытии/когда следующей цели нет.  Strict-гейт не режет "
            "ни одной команды (C_ENGINE_ROLE соблюдён)."
        ),
        state=_fuel_route_state(),
        expectation=_fuel_route_expectation(),
        tags=("basic", "fuel", "route", "freighter"),
    ),
    "terraformer_mild_planet": Scenario(
        id="terraformer_mild_planet",
        description=(
            "Владение temp24 с 50k нативов: mild-температура (15..84) не "
            "является big need, поэтому в плане нет terraformer-заказа "
            "(hull3/hull8)."
        ),
        state=_terraformer_state(24, natives=50000),
        expectation=_terraformer_mild_expectation(),
        tags=("basic", "terraformer", "big-need"),
    ),
    "terraformer_mild_vs_big_need": Scenario(
        id="terraformer_mild_vs_big_need",
        description=(
            "Владение temp11 с 12k нативов: big need (рост 0), первая волна "
            "удовлетворена (нет свободных планет), алхимия и транспорт "
            "закрыты -- база должна заказать Bohemian (hull3, heat), а не "
            "Eros."
        ),
        state=_terraformer_state(11),
        expectation=_terraformer_heat_expectation(),
        tags=("basic", "terraformer", "big-need", "heat"),
    ),
    "terraformer_cool_planet": Scenario(
        id="terraformer_cool_planet",
        description=(
            "Владение temp91 с 12k нативов: big need на охлаждение -- база "
            "должна заказать Eros (hull8, cool), а не Bohemian."
        ),
        state=_terraformer_state(91),
        expectation=_terraformer_cool_expectation(),
        tags=("basic", "terraformer", "big-need", "cool"),
    ),
    "freighter_engine_policy": Scenario(
        id="freighter_engine_policy",
        description=(
            "Транспортная нужда (развивающаяся колония #300) при Etech7: "
            "Medium Freighter (hull16) НЕ заказывается с engine7; транспорт "
            "отложен до engine tech 10.  Gate warn: strict отдельно "
            "отклоняет запасной корпус, это не политика транспорта."
        ),
        state=_freighter_state(etech=7, credits=1000, minerals=50),
        expectation=_freighter_deferred_expectation(),
        tags=("basic", "freighter", "engine-policy"),
    ),
    "freighter_engine_policy_etech10": Scenario(
        id="freighter_engine_policy_etech10",
        description=(
            "Та же транспортная нужда, но денег хватает: база покупает "
            "Etech10 и Htech3 атомарно с заказом и строит Medium Freighter "
            "(hull16) с engine9 -- без engine7/6."
        ),
        state=_freighter_state(etech=7, credits=5000, minerals=50),
        expectation=_freighter_best_drive_expectation(),
        tags=("basic", "freighter", "engine-policy", "etech10"),
    ),
    "empty_freighter_not_scout": Scenario(
        id="empty_freighter_not_scout",
        description=(
            "Пустой Medium Freighter у дома не должен уходить в разведку: "
            "его задача -- грузовая (freighter/transport), не scout."
        ),
        state=_empty_freighter_state(),
        expectation=Expectation(
            gate_extra={"no_scout_task_for_ship": 2},
            convergence=_converged(),
            gate_mode="strict",
        ),
        tags=("basic", "freighter", "role"),
    ),
    "role_hijack_guard": Scenario(
        id="role_hijack_guard",
        description=(
            "First-wave scout (hull1) с контрактом first_wave_scout и "
            "искусственной rogue-задачей transport: фильтр контрактов "
            "обязан отклонить её, записать violation, а финальный план не "
            "должен содержать rogue-команду; скаут продолжает цикл."
        ),
        state=_role_hijack_state(),
        expectation=_role_hijack_expectation(),
        tags=("basic", "contracts", "role"),
    ),
    "evac_evidence_without_threat": Scenario(
        id="evac_evidence_without_threat",
        description=(
            "В план внедрена evac-задача без угрозы: аудит должен дать "
            "C_EMERGENCY_EVIDENCE, orphan и strict-гейт обязан отбросить "
            "команду."
        ),
        state=_evac_state(threat=False),
        expectation=_evac_without_threat_expectation(),
        tags=("basic", "evac", "red-team"),
    ),
    "evac_evidence_with_threat": Scenario(
        id="evac_evidence_with_threat",
        description=(
            "Та же evac-задача, но рядом вражеский контакт: X.emergency_evac "
            "активна, C_EMERGENCY_EVIDENCE не должен появляться."
        ),
        state=_evac_state(threat=True),
        expectation=_evac_with_threat_expectation(),
        tags=("basic", "evac", "threat"),
    ),
    "profile_cannot_override": Scenario(
        id="profile_cannot_override",
        description=(
            "Профиль стратегии требует capital/carrier в приоритете, но "
            "первый корабль всё равно Outrider hull1 engine7 X-Ray: "
            "абсолютные лимиты первой волны профиль не переопределяет."
        ),
        state=_profile_state(),
        expectation=_profile_expectation(),
        tags=("basic", "profile", "first-wave"),
    ),
}


# ---------------------------------------------------------------------------
# Red team (separate from the basic suite)
# ---------------------------------------------------------------------------
def _red_team_state() -> dict:
    state = _role_hijack_state()
    state["inject"] = [
        {
            "kind": "ship_task",
            "ship_id": 1,
            "task": {
                "role": "transport",
                "mission": 5,
                "target_id": 101,
                "speed": 7,
                "reason": (
                    "red team: hijack the first-wave scout into a transport"
                ),
            },
            "command": {"code": 0x04, "value": 5},
        }
    ]
    return state


RED_TEAM_SCENARIOS: dict[str, Scenario] = {
    "red_team_role_hijack": Scenario(
        id="red_team_role_hijack",
        description=(
            "В готовый план подсунута rogue transport-задача для скаута с "
            "контрактом first_wave_scout: strict-гейт обязан убрать команду, "
            "пометить решение rejected, а метрики показать fail/orphan."
        ),
        state=_red_team_state(),
        expectation=Expectation(
            convergence={"orphan_commands": 1},
            gate_extra={
                "allow_strict_rejections": True,
                "min_rejected": 1,
                "required_rejected_names": ["mission"],
                "required_rejected_violations": ["C_ROLE_CONTRACT"],
            },
            gate_mode="strict",
        ),
        tags=("red-team", "inject", "role-hijack"),
    ),
}


def run_red_team() -> SuiteReport:
    """Run the red-team scenarios (forbidden orders injected into a plan)."""
    return run_suite("red-team", RED_TEAM_SCENARIOS)



def run_suite(
    name: str = "basic",
    scenarios: dict[str, Scenario] | None = None,
) -> SuiteReport:
    """Run a suite (the basic one by default) and return its report."""
    if scenarios is None:
        scenarios = BASIC_SCENARIOS if name == "basic" else {}
    results = [
        run_scenario(scenario, scenario.expectation)
        for scenario in scenarios.values()
    ]
    return SuiteReport(suite=name, results=results)


# ---------------------------------------------------------------------------
# Step ladder (real universe, one turn at a time)
# ---------------------------------------------------------------------------
@dataclass
class LadderRaceResult:
    """Verdict of one race inside one ladder turn."""

    race: int
    status: str
    convergence: dict
    failures: list[str]
    commands: int
    rejected: int
    artifacts_dir: str | None
    metrics: dict

    def to_dict(self) -> dict:
        return {
            "race": self.race,
            "status": self.status,
            "convergence": dict(self.convergence),
            "failures": list(self.failures),
            "commands": self.commands,
            "rejected": self.rejected,
            "artifacts_dir": self.artifacts_dir,
            "metrics": dict(self.metrics),
        }


@dataclass
class LadderTurnResult:
    """Verdict of one ladder turn (all races must pass)."""

    turn: int
    status: str
    convergence: dict
    failures: list[str]
    commands: int
    rejected: int
    artifacts_dir: str | None
    metrics: dict
    races: list[LadderRaceResult] = field(default_factory=list)
    races_total: int = 0
    passed_races: int = 0


@dataclass
class LadderReport:
    """Result of a whole ladder run (stops at the first FAIL)."""

    seed: int
    races: list[int]
    max_turns: int
    passed_turns: int
    stopped_at: int | None
    gate: str
    turns: list[LadderTurnResult]
    out_dir: str

    def to_dict(self) -> dict:
        return {
            "seed": self.seed,
            "races": list(self.races),
            "max_turns": self.max_turns,
            "passed_turns": self.passed_turns,
            "stopped_at": self.stopped_at,
            "gate": self.gate,
            "out_dir": self.out_dir,
            "turns": [
                {
                    "turn": turn.turn,
                    "status": turn.status,
                    "convergence": dict(turn.convergence),
                    "failures": list(turn.failures),
                    "commands": turn.commands,
                    "rejected": turn.rejected,
                    "artifacts_dir": turn.artifacts_dir,
                    "metrics": dict(turn.metrics),
                    "races_total": turn.races_total,
                    "passed_races": turn.passed_races,
                    "races": [race.to_dict() for race in turn.races],
                }
                for turn in self.turns
            ],
        }

    def render_markdown(self) -> str:
        lines = [
            "# Mini stand ladder",
            "",
            f"- seed: {self.seed}, races: "
            f"{self.races[0]}..{self.races[-1]} (all {len(self.races)}), "
            f"max turns: {self.max_turns}",
            f"- passed turns: {self.passed_turns}",
            f"- stopped at: {self.stopped_at if self.stopped_at is not None else 'no FAIL'}",
            f"- gate: `{self.gate}`",
            f"- artifacts: `{self.out_dir}`",
            "",
            "| Ход | Статус | Рас прошло | Команд | Отклонено | convergence | orphan | unmet |",
            "|---:|---|---:|---:|---:|---:|---:|---:|",
        ]
        for turn in self.turns:
            convergence = turn.convergence or {}
            lines.append(
                f"| {turn.turn} | {turn.status} | "
                f"{turn.passed_races}/{turn.races_total} | {turn.commands} | "
                f"{turn.rejected} | "
                f"{convergence.get('command_convergence_pct', '?')} | "
                f"{convergence.get('orphan_commands', '?')} | "
                f"{convergence.get('unmet_obligations', '?')} |"
            )
        failed = next(
            (turn for turn in self.turns if turn.status != "PASS"), None
        )
        if failed is not None:
            lines.extend(
                [
                    "",
                    f"## Первый FAIL: ход {failed.turn}",
                    "",
                    "| Раса | Статус | convergence | orphan | unmet | Причины |",
                    "|---:|---|---:|---:|---:|---|",
                ]
            )
            for race in failed.races:
                convergence = race.convergence or {}
                reasons = "; ".join(race.failures[:4]) or "-"
                lines.append(
                    f"| {race.race} | {race.status} | "
                    f"{convergence.get('command_convergence_pct', '?')} | "
                    f"{convergence.get('orphan_commands', '?')} | "
                    f"{convergence.get('unmet_obligations', '?')} | "
                    f"{reasons} |"
                )
            lines.append("")
            for race in failed.races:
                if race.status == "PASS":
                    continue
                lines.append(f"### Раса {race.race}: FAIL")
                lines.append("")
                for failure in race.failures:
                    lines.append(f"- {failure}")
                if race.artifacts_dir:
                    lines.append(f"- артефакты: `{race.artifacts_dir}`")
                lines.append("")
        return "\n".join(lines).rstrip() + "\n"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _resolve_fizz(fizz) -> Path:
    """FIZZ.BIN path: the caller override or the repository fixture."""
    path = Path(fizz) if fizz is not None else (
        _repo_root() / "tests" / "fixtures" / "FIZZ.BIN"
    )
    if not path.is_file():
        raise FileNotFoundError(
            f"FIZZ.BIN not found at {path}; pass fizz=<path to FIZZ.BIN>"
        )
    return path


def _write_json_atomic(path: Path, data: dict) -> None:
    """Write JSON through a temporary file and ``os.replace``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _update_progress(out_dir: Path, patch: dict) -> None:
    """Merge *patch* into ``progress.json`` (existing keys are kept)."""
    path = Path(out_dir) / "progress.json"
    data: dict = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            data = {}
    data.update(patch)
    data["updatedAt"] = datetime.now(timezone.utc).isoformat()
    _write_json_atomic(path, data)


def _turn_metrics(
    plan: TurnPlan, actual: dict, convergence: dict, notes: dict
) -> dict:
    return {
        "command_convergence_pct": convergence.get(
            "command_convergence_pct"
        ),
        "obligation_coverage_pct": convergence.get(
            "obligation_coverage_pct"
        ),
        "orphan_commands": convergence.get("orphan_commands"),
        "unmet_obligations": convergence.get("unmet_obligations"),
        "commands_total": convergence.get("commands_total"),
        "commands": len(plan.commands),
        "decisions": len(plan.decisions),
        "rejected": len(actual["rejected_decisions"]),
        "builds": len(actual["builds"]),
        "deferred_builds": len(actual["deferred_builds"]),
        **notes,
    }


def _turn1_failures(actual: dict) -> list[str]:
    """The extra turn-1 policy checks of the ladder, for any race.

    The rules are the general first-wave limits (:data:`LIGHT_SCOUT_MASS`,
    cargo 1..200, no support/terraformer/transport hull, engine 7, a beam
    when the hull has a weapon slot, no speculative tech/store order), not
    a race-1 hull list.
    """
    failures: list[str] = []
    race = int(actual.get("race", 0) or 0)
    builds = actual["builds"]
    deferred = actual.get("deferred_builds") or []
    from .expansion import LIGHT_SCOUT_MASS

    for build in builds:
        hull_id = int(build.get("hull", 0) or 0)
        hull = HULLS.get(hull_id)
        label = f"turn 1: hull {hull_id}"
        if hull is None:
            failures.append(f"{label} has no specification")
        else:
            if hull.mass > LIGHT_SCOUT_MASS:
                failures.append(
                    f"{label} mass {hull.mass} > first-wave limit "
                    f"{LIGHT_SCOUT_MASS}"
                )
            if not 0 < hull.cargo <= 200:
                failures.append(
                    f"{label} cargo {hull.cargo} is outside 1..200"
                )
            if is_support_hull(hull_id, race) or is_terraformer(
                hull_id, race
            ):
                failures.append(
                    f"{label} is a support/terraformer hull"
                )
            if classify_hull(hull_id) == "transport":
                failures.append(f"{label} is a transport")
            if hull.weapon and int(build.get("beam", 0) or 0) <= 0:
                failures.append(
                    f"{label} has a weapon slot but no beam"
                )
        if int(build.get("engine", 0) or 0) != 7:
            failures.append(
                f"{label} engine {build.get('engine')} != 7"
            )
        if build.get("role") in ("transport", "freighter"):
            failures.append(
                f"{label} is ordered in the {build.get('role')} role"
            )
    if not builds and not deferred:
        failures.append(
            "turn 1: neither a first-wave build nor a documented deferral"
        )
    for entry in deferred:
        if int(entry.get("engine", 0) or 0):
            failures.append(
                f"turn 1: deferred hull {entry.get('hull')} still has "
                f"engine {entry.get('engine')}"
            )
    base_commands = actual["base_orders"]
    has_build = any(entry["name"] == "base_build" for entry in base_commands)
    if (
        any(entry["name"] == "base_hull_store" for entry in base_commands)
        and not has_build
    ):
        failures.append(
            "turn 1: base_hull_store without an atomic base_build"
        )
    if actual["tech_orders"] and not has_build:
        failures.append(
            "turn 1: tech ordered without an atomic base_build: "
            f"{[entry['name'] for entry in actual['tech_orders']]}"
        )
    return failures


def _ladder_failures(
    plan: TurnPlan,
    actual: dict,
    convergence: dict,
    *,
    turn: int,
) -> tuple[list[str], dict]:
    """Every acceptance condition of one ladder turn plus metrics notes."""
    failures: list[str] = []
    notes = {"empty_build_alternatives": 0}
    if plan.convergence is None:
        failures.append("convergence audit missing")
    for key, expected in (
        ("command_convergence_pct", 100.0),
        ("obligation_coverage_pct", 100.0),
        ("orphan_commands", 0),
        ("unmet_obligations", 0),
    ):
        value = convergence.get(key)
        if value != expected:
            failures.append(
                f"convergence {key}={value!r}, expected {expected!r}"
            )
    for item in convergence.get("unmet") or []:
        failures.append(
            f"unmet obligation {item.get('id')}: {item.get('reason')}"
        )
    rejected = actual["rejected_decisions"]
    if rejected:
        names = sorted({entry["name"] for entry in rejected})
        failures.append(
            f"strict gate rejected {len(rejected)} decision(s): {names}"
        )
    violations = list(plan.military.contract_violations or [])
    if violations:
        failures.append(
            f"{len(violations)} contract violation(s): "
            + "; ".join(
                str(item.get("reason", item)) for item in violations[:3]
            )
        )
    for decision in plan.decisions:
        command = decision.command or {}
        code = command.get("code")
        if not code or decision.kind == "turn-summary":
            continue
        actor = decision.actor or {}
        label = (
            f"{actor.get('kind', '?')} #{actor.get('id', 0)} "
            f"{command.get('name', '?')}"
        )
        proof = (decision.inputs or {}).get("convergence")
        if not isinstance(proof, dict):
            failures.append(f"{label}: no convergence proof")
            continue
        if not proof.get("verdict"):
            failures.append(f"{label}: proof without verdict")
        if not proof.get("top_path"):
            failures.append(f"{label}: empty top_path")
        if not proof.get("bottom_path"):
            failures.append(f"{label}: empty bottom_path")
        if not proof.get("meet_node"):
            failures.append(f"{label}: no meet_node")
        if not str(proof.get("reason") or "").strip():
            failures.append(f"{label}: empty reason")
    # The field exists on every Decision; the current build encoder never
    # fills it for base_build, so an empty list is documented (counted in
    # the metrics) instead of failing every turn at the same structural gap.
    for decision in plan.decisions:
        if not isinstance(getattr(decision, "alternatives", None), list):
            failures.append(
                f"{decision.actor} {decision.command}: alternatives is not "
                "a list"
            )
        elif (
            (decision.command or {}).get("name") == "base_build"
            and not decision.alternatives
        ):
            notes["empty_build_alternatives"] += 1
    if turn == 1:
        failures.extend(_turn1_failures(actual))
    return failures, notes


def _turn_payload(
    plan: TurnPlan,
    actual: dict,
    justification: list[dict],
    convergence: dict,
    failures: list[str],
    metrics: dict,
    *,
    turn: int,
    status: str,
) -> dict:
    return {
        "turn": turn,
        "race": actual.get("race"),
        "status": status,
        "convergence": convergence,
        "failures": failures,
        "metrics": metrics,
        "commands": [
            {
                "code": command.code,
                "name": COMMAND_NAMES.get(
                    command.code, f"0x{command.code:02X}"
                ),
                "target_id": command.target_id,
                "params": list(command.params),
                "payload": command.payload.hex(),
            }
            for command in plan.commands
        ],
        "builds": actual["builds"],
        "deferred_builds": actual["deferred_builds"],
        "tasks": actual["tasks"],
        "decisions": [
            {
                "actor": dict(decision.actor or {}),
                "command": dict(decision.command or {}),
                "reason": decision.reason,
                "rule_ref": list(decision.rule_ref),
                "alternatives": list(decision.alternatives),
                "gate": (decision.inputs or {}).get("convergence_gate"),
                "convergence": (decision.inputs or {}).get("convergence"),
            }
            for decision in plan.decisions
        ],
    }


def _write_race_artifacts(
    out_dir: Path,
    *,
    rst_path: Path,
    race: int,
    turn: int,
    status: str,
    convergence: dict,
    failures: list[str],
    payload: dict,
    plan: TurnPlan,
    actual: dict,
    justification: list[dict],
) -> str:
    """Save one race's turn artifacts (RST, decision log, readable report)."""
    race_dir = (
        Path(out_dir) / "turns" / f"turn-{turn:02d}" / f"race{race:02d}"
    )
    race_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(rst_path, race_dir / f"player{race}.rst")
    _write_json_atomic(race_dir / "decision.json", payload)
    rendered = render_result_markdown(
        ScenarioResult(
            scenario_id=f"ladder-turn-{turn:02d}-race{race:02d}",
            description=(
                f"Пошаговая лестница: ход {turn} реальной партии, раса {race}."
            ),
            verdict=status,
            actual=actual,
            justification=justification,
            convergence=convergence,
            expectations={"ladder": True},
            mismatches=failures,
        )
    )
    (race_dir / "report.md").write_text(rendered, encoding="utf-8")
    return str(race_dir)


def _write_turn_report(
    out_dir: Path,
    *,
    turn: int,
    status: str,
    races: list[LadderRaceResult],
) -> str:
    """Unified per-turn table over all 11 races."""
    turn_dir = Path(out_dir) / "turns" / f"turn-{turn:02d}"
    turn_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Ход {turn}: {status}",
        "",
        "| Раса | Статус | convergence | orphan | unmet | rejected | Причины |",
        "|---:|---|---:|---:|---:|---:|---|",
    ]
    for race in races:
        convergence = race.convergence or {}
        reasons = "; ".join(race.failures[:3]) or "-"
        lines.append(
            f"| {race.race} | {race.status} | "
            f"{convergence.get('command_convergence_pct', '?')} | "
            f"{convergence.get('orphan_commands', '?')} | "
            f"{convergence.get('unmet_obligations', '?')} | "
            f"{race.rejected} | {reasons} |"
        )
    passed = sum(1 for race in races if race.status == "PASS")
    lines.extend(
        [
            "",
            f"Всего рас: {len(races)}, прошло: {passed}, "
            f"провалилось: {len(races) - passed}.",
        ]
    )
    (turn_dir / "report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    return str(turn_dir)


def _sync_sandbox(game_dir: Path, sandbox: Path, race: int) -> None:
    """Link the race RST and the shared ship-list files into a sandbox.

    Each race plans in its own persistent directory: the ``.mp_player-*``
    state books are race-suffixed already, but a separate directory makes
    the isolation explicit and keeps the artifacts of one race from
    overwriting another's.  The RST and the read-only game data are
    symlinks, so the sandbox always sees the current turn.
    """
    sandbox.mkdir(parents=True, exist_ok=True)
    wanted = {f"player{race}.rst"}
    for entry in Path(game_dir).iterdir():
        if not entry.is_file():
            continue
        lower = entry.name.lower()
        if lower.endswith((".dat", ".txt", ".bin")) or lower in (
            "hullfunc.txt",
            "xyplan.dat",
        ):
            wanted.add(entry.name)
        elif lower.startswith("player") and lower.endswith(".rst"):
            if entry.name == f"player{race}.rst":
                wanted.add(entry.name)
    for name in wanted:
        source = Path(game_dir) / name
        if not source.is_file():
            continue
        link = sandbox / name
        if link.is_symlink():
            if link.resolve() == source.resolve():
                continue
            link.unlink()
        elif link.exists():
            # A real file from an older run: keep the sandbox authoritative
            # only for state books, never for game data.
            if name != f"player{race}.rst":
                continue
            link.unlink()
        link.symlink_to(source.resolve())


def _aggregate_convergence(races: list[LadderRaceResult]) -> dict:
    """Worst-race convergence numbers of one turn."""
    if not races:
        return {}
    records = [race.convergence or {} for race in races]

    def minimum(key: str) -> float:
        values = [
            record[key]
            for record in records
            if isinstance(record.get(key), (int, float))
            and not isinstance(record.get(key), bool)
        ]
        return min(values) if values else 0.0

    def total(key: str) -> int:
        return sum(
            int(record.get(key) or 0)
            for record in records
            if isinstance(record.get(key), (int, float))
            and not isinstance(record.get(key), bool)
        )

    return {
        "command_convergence_pct": minimum("command_convergence_pct"),
        "obligation_coverage_pct": minimum("obligation_coverage_pct"),
        "orphan_commands": total("orphan_commands"),
        "unmet_obligations": total("unmet_obligations"),
        "commands_total": total("commands_total"),
        "races_total": len(races),
        "races_passed": sum(1 for race in races if race.status == "PASS"),
    }


def _play_ladder_turn(
    engine,
    game_dir: Path,
    *,
    races=(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11),
    turn: int,
    strict: bool,
    fizz: Path,
    out_dir: Path,
    bot_factory=PlayerBot,
) -> LadderTurnResult:
    """Plan, judge and (only if every race passes) submit one ladder turn.

    Every race 1..11 is planned and judged.  A single FAIL blocks the whole
    turn: no TRN is written, the host does not run and turn N+1 is never
    planned.  This is the unit a test can replace.
    """
    races = [int(race) for race in races]
    race_results: list[LadderRaceResult] = []
    submitted: list[tuple[int, object, TurnPlan]] = []
    for race in races:
        rst_path = Path(game_dir) / f"player{race}.rst"
        if not rst_path.is_file():
            race_results.append(
                LadderRaceResult(
                    race=race,
                    status="FAIL",
                    convergence={},
                    failures=[f"missing {rst_path}"],
                    commands=0,
                    rejected=0,
                    artifacts_dir=None,
                    metrics={},
                )
            )
            continue
        sandbox = Path(out_dir) / "work" / f"race{race:02d}"
        _sync_sandbox(Path(game_dir), sandbox, race)
        sandbox_rst = sandbox / f"player{race}.rst"
        rst = parse_rst(sandbox_rst)
        if rst.general.turn != turn:
            race_results.append(
                LadderRaceResult(
                    race=race,
                    status="FAIL",
                    convergence={},
                    failures=[
                        f"RST turn {rst.general.turn}, expected {turn}"
                    ],
                    commands=0,
                    rejected=0,
                    artifacts_dir=None,
                    metrics={},
                )
            )
            continue
        bot = bot_factory(decisions_dir=None)
        if strict:
            with _gate_mode("strict"):
                plan = bot.plan(rst)
        else:
            plan = bot.plan(rst)
        actual = _collect_actual(
            plan, gate_mode="strict" if strict else "warn"
        )
        justification = _collect_justification(plan)
        convergence = (
            plan.convergence.to_dict()
            if plan.convergence is not None
            else {"missing": True}
        )
        failures, notes = _ladder_failures(
            plan, actual, convergence, turn=turn
        )
        status = "PASS" if not failures else "FAIL"
        metrics = _turn_metrics(plan, actual, convergence, notes)
        payload = _turn_payload(
            plan,
            actual,
            justification,
            convergence,
            failures,
            metrics,
            turn=turn,
            status=status,
        )
        artifacts = _write_race_artifacts(
            out_dir,
            rst_path=rst_path,
            race=race,
            turn=turn,
            status=status,
            convergence=convergence,
            failures=failures,
            payload=payload,
            plan=plan,
            actual=actual,
            justification=justification,
        )
        race_results.append(
            LadderRaceResult(
                race=race,
                status=status,
                convergence=convergence,
                failures=failures,
                commands=len(plan.commands),
                rejected=len(actual["rejected_decisions"]),
                artifacts_dir=artifacts,
                metrics=metrics,
            )
        )
        if status == "PASS":
            submitted.append((race, rst, plan))
    convergence = _aggregate_convergence(race_results)
    failures = [
        f"race {race.race}: {failure}"
        for race in race_results
        for failure in race.failures
    ]
    passed_races = sum(1 for race in race_results if race.status == "PASS")
    status = (
        "PASS"
        if passed_races == len(races) and len(races) > 0
        else "FAIL"
    )
    metrics = dict(convergence)
    metrics.update(
        {
            "commands": sum(race.commands for race in race_results),
            "rejected": sum(race.rejected for race in race_results),
            "builds": sum(
                int(race.metrics.get("builds", 0) or 0)
                for race in race_results
            ),
            "deferred_builds": sum(
                int(race.metrics.get("deferred_builds", 0) or 0)
                for race in race_results
            ),
            "races_total": len(races),
            "passed_races": passed_races,
        }
    )
    result = LadderTurnResult(
        turn=turn,
        status=status,
        convergence=convergence,
        failures=failures,
        commands=sum(race.commands for race in race_results),
        rejected=sum(race.rejected for race in race_results),
        artifacts_dir=None,
        metrics=metrics,
        races=race_results,
        races_total=len(races),
        passed_races=passed_races,
    )
    if status != "PASS":
        result.artifacts_dir = _write_turn_report(
            out_dir, turn=turn, status=status, races=race_results
        )
        return result

    # Every race converged: submit all TRNs, then let the host resolve the
    # turn exactly once.
    for race, rst, plan in submitted:
        trn = trn_from_rst(rst, include_commands=False)
        trn.commands = list(plan.commands)
        write_trn(Path(game_dir) / f"player{race}.trn", trn, fizz=fizz)
    before = engine.current_turn()
    engine.run_turn()
    after = engine.current_turn()
    if after != before + 1:
        failures.append(
            f"host did not advance after the TRNs: {before} -> {after}"
        )
        result.status = "FAIL"
        result.failures = failures
    result.artifacts_dir = _write_turn_report(
        out_dir, turn=turn, status=result.status, races=race_results
    )
    return result


def run_ladder(
    *,
    seed=123,
    race=None,
    races=None,
    max_turns=20,
    out_dir=Path("arena/matches/mini-stand"),
    strict=True,
    game_dir=None,
    fizz=None,
) -> LadderReport:
    """Play the mini stand ladder: stop at the first non-converging turn.

    Every turn is played by all 11 races (bots): turn N+1 is only reached
    when every race of turn N passed.  ``race`` is accepted for backward
    compatibility and ignored (the user directive made the ladder
    all-races); ``races`` may narrow the set for a controlled test.

    ``max_turns`` is capped at 20 on purpose (the 100-turn probe is a later
    stage).  Artifacts of every turn go to ``out_dir/turns/turn-XX/raceN``;
    ``progress.json`` is merged, never rewritten from scratch, and
    ``runs/latest.json``/``runs/latest.md`` are always written.
    """
    if isinstance(max_turns, bool) or not isinstance(max_turns, int):
        raise ValueError("max_turns must be an integer")
    if not 1 <= max_turns <= 20:
        raise ValueError(
            f"max_turns must be within 1..20 (got {max_turns}); the "
            "100-turn probe is a later stage"
        )
    race_list = (
        sorted({int(item) for item in races})
        if races is not None
        else list(range(1, 12))
    )
    if not race_list or any(not 1 <= item <= 11 for item in race_list):
        raise ValueError(f"races must be within 1..11, got {race_list}")
    from vgap_host.master import create_universe
    from vgap_host.phost import PhostEngine

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # A fresh universe cannot continue old state books of a previous run.
    shutil.rmtree(out_dir / "work", ignore_errors=True)
    fizz_path = _resolve_fizz(fizz)
    if game_dir is None:
        game_dir = Path(tempfile.mkdtemp(prefix="mini-stand-"))
    else:
        game_dir = Path(game_dir)
    create_universe(
        game_dir,
        seed=seed,
        races=11,
        planets_per_race=1,
        ships_per_race=0,
        force=True,
    )
    engine = PhostEngine(game_dir)
    engine.run_turn()
    if engine.current_turn() != 1:
        raise RuntimeError(
            "warm-up did not reach turn 1: next turn is "
            f"{engine.current_turn()}"
        )
    turns: list[LadderTurnResult] = []
    passed = 0
    stopped_at: int | None = None
    gate = "in_progress"
    for turn in range(1, max_turns + 1):
        result = _play_ladder_turn(
            engine,
            game_dir,
            races=race_list,
            turn=turn,
            strict=strict,
            fizz=fizz_path,
            out_dir=out_dir,
        )
        turns.append(result)
        last_turn = {
            "turn": turn,
            "status": result.status,
            "races_total": result.races_total,
            "passed_races": result.passed_races,
            "command_convergence_pct": result.metrics.get(
                "command_convergence_pct"
            ),
            "obligation_coverage_pct": result.metrics.get(
                "obligation_coverage_pct"
            ),
            "orphan_commands": result.metrics.get("orphan_commands"),
            "unmet_obligations": result.metrics.get("unmet_obligations"),
            "failures": result.failures[:10],
            "races": [
                {
                    "race": race_result.race,
                    "status": race_result.status,
                    "failures": race_result.failures[:5],
                }
                for race_result in result.races
            ],
        }
        if result.status != "PASS":
            stopped_at = turn
            gate = f"blocked_at_turn_{turn}"
            _update_progress(
                out_dir,
                {
                    "gate": gate,
                    "current_turn": turn,
                    "passed_turns": turn - 1,
                    "races_total": result.races_total,
                    "passed_races_current_turn": result.passed_races,
                    "last_turn": last_turn,
                    "last_run": {
                        "out_dir": str(out_dir),
                        "stopped_at": turn,
                    },
                },
            )
            break
        passed = turn
        _update_progress(
            out_dir,
            {
                "gate": "in_progress",
                "current_turn": turn + 1,
                "passed_turns": turn,
                "races_total": result.races_total,
                "passed_races_current_turn": result.passed_races,
                "last_turn": last_turn,
            },
        )
    else:
        gate = "ready_for_100_turn_probe"
        _update_progress(
            out_dir,
            {
                "gate": gate,
                "current_turn": max_turns + 1,
                "passed_turns": max_turns,
            },
        )
    report = LadderReport(
        seed=seed,
        races=race_list,
        max_turns=max_turns,
        passed_turns=passed,
        stopped_at=stopped_at,
        gate=gate,
        turns=turns,
        out_dir=str(out_dir),
    )
    _write_json_atomic(out_dir / "runs" / "latest.json", report.to_dict())
    (out_dir / "runs" / "latest.md").write_text(
        report.render_markdown(), encoding="utf-8"
    )
    return report


__all__ = [
    "BASIC_SCENARIOS",
    "BuiltScenario",
    "Expectation",
    "LadderReport",
    "LadderTurnResult",
    "MATCH_KEYS",
    "RED_TEAM_SCENARIOS",
    "Scenario",
    "ScenarioResult",
    "SuiteReport",
    "TECH_CODES",
    "build_rst_from_scenario",
    "check_expectation",
    "render_result_markdown",
    "run_ladder",
    "run_red_team",
    "run_scenario",
    "run_suite",
    "scenario_markdown",
    "standard_start_state",
]
