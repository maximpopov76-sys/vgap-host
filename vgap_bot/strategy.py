"""Race strategy profiles and the engine that turns them into planner knobs.

A strategy is data, not code (see ``bots/STRATEGY-PROFILE.md``): a profile is
an ordered set of phases (early/mid/late) with objective weights, economic
policy, fleet roles and doctrine, plus conditional *counters* that override
the phase when a metric expression matches.

The engine has three jobs:

* load and strictly validate profiles (a broken profile stops the bot);
* pick the active phase from ``turns`` ranges and ``next_when`` expressions;
* merge the matching counters and expose the result as
  :class:`StrategyState`, which builds :class:`EconomySettings` and
  :class:`MilitarySettings` for the planners.

Profiles live in :data:`PROFILES_DIR` as JSON (YAML is accepted when PyYAML
is installed, but the bot never requires it).  Only the player's own RST is
used: :func:`world_metrics` builds every expression metric from
:class:`vgap_bot.world.World`.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

from .decisions import Decision
from .economy import EconomySettings
from .military import (
    MilitarySettings,
    assess_balance,
    assess_threats,
    classify_fleet,
)
from .world import World

# ---------------------------------------------------------------------------
# Vocabularies (fixed by STRATEGY-PROFILE.md)
# ---------------------------------------------------------------------------
ARCHETYPES = (
    "economic",
    "aggressive",
    "defensive",
    "capture",
    "stealth",
    "balanced",
)

OBJECTIVES = (
    "survive",
    "expand",
    "economy",
    "tech",
    "fleet",
    "defend",
    "deny",
    "capture",
    "diplomacy",
    "score",
)

TAX_POLICIES = ("growth", "balanced", "max")

BUILD_ITEMS = (
    "colony_freighter",
    "supply_freighter",
    "freighter",
    "factories",
    "mines",
    "defense",
    "base",
    "warship",
    "carrier",
    "minelayer",
    "sweeper",
    "scout",
    "tech",
)

COLONIZE_MODES = ("nearest", "best_utility", "minerals")

DOCTRINES = ("defend", "raid", "siege", "hunt", "sweep", "patrol")

STANCES = ("neutral", "friendly", "hostile")

TECH_BIASES = ("weapons", "engines", "hulls", "torpedoes", "defense", "economy")

#: Roles a profile may ask for.  The first group is what the military
#: planner itself uses; the second group is the conceptual vocabulary of the
#: strategy standard and is mapped onto it.
FLEET_ROLES = (
    "escort",
    "cruiser",
    "capital",
    "carrier",
    "minelayer",
    "sweeper",
    "scout",
    "freighter",
    "colony_freighter",
    "supply_freighter",
    "transport",
    "warship_small",
    "warship_medium",
    "warship_large",
)

#: Conceptual strategy role -> role understood by ``plan_military``.
ROLE_TO_PLANNER = {
    "warship_small": "escort",
    "warship_medium": "cruiser",
    "warship_large": "capital",
}

#: Metrics usable in ``when``/``next_when`` expressions.
METRICS = (
    "turn",
    "bases",
    "planets_owned",
    "population",
    "ship_count",
    "firepower",
    "score",
    "enemy_fleet_ratio",
    "neighbor_race",
    "threat_level",
    "has_base",
    "tech_avg",
    "money",
    "minerals_ratio",
)

#: Directory with the shipped race profiles.
PROFILES_DIR = Path(__file__).resolve().parent / "profiles"

#: Consecutive turns a ``next_when`` gate must hold before the phase moves.
#: One volatile turn (``enemy_fleet_ratio`` at a threshold) never advances.
PHASE_NEXT_WHEN_TURNS = 2

#: Cross-turn phase state next to the result file (the same pattern as the
#: expansion route book and the military fuel wait book).
PHASE_STATE_NAME = ".mp_player-phase.json"
PHASE_STATE_VERSION = 1

#: Metrics key carrying the phase state path from :func:`world_metrics` to
#: :meth:`StrategyEngine.select_phase`.  It is not an expression metric.
PHASE_STATE_METRIC = "phase_state_path"

_PHASE_KEYS = {"turns", "objectives", "economy", "fleet", "diplomacy", "next_when"}
_PROFILE_KEYS = {
    "id",
    "version",
    "race",
    "archetype",
    "description",
    "phases",
    "counters",
}
_ECONOMY_KEYS = {"tax_policy", "build_priority", "colonize"}
_FLEET_KEYS = {"roles", "doctrine"}
_DIPLOMACY_KEYS = {"stance"}
_COUNTER_KEYS = {"when", "then"}
_THEN_KEYS = {"objectives", "economy", "fleet", "diplomacy", "tech_bias"}


class StrategyError(ValueError):
    """A profile is malformed or an expression cannot be parsed."""


# ---------------------------------------------------------------------------
# Condition expressions
# ---------------------------------------------------------------------------
class Expr:
    """Base class of the tiny ``next_when``/``when`` expression language."""

    def evaluate(self, metrics: Mapping[str, Any]) -> Any:  # pragma: no cover
        raise NotImplementedError


@dataclass(frozen=True)
class Literal(Expr):
    value: Any

    def evaluate(self, metrics: Mapping[str, Any]) -> Any:
        return self.value


@dataclass(frozen=True)
class Metric(Expr):
    name: str

    def evaluate(self, metrics: Mapping[str, Any]) -> Any:
        if self.name not in metrics:
            raise StrategyError(f"metric '{self.name}' is not available")
        return metrics[self.name]


@dataclass(frozen=True)
class ListExpr(Expr):
    items: tuple[Expr, ...]

    def evaluate(self, metrics: Mapping[str, Any]) -> list:
        return [item.evaluate(metrics) for item in self.items]


@dataclass(frozen=True)
class Compare(Expr):
    op: str
    left: Expr
    right: Expr

    def evaluate(self, metrics: Mapping[str, Any]) -> bool:
        left = self.left.evaluate(metrics)
        right = self.right.evaluate(metrics)
        if self.op == "==":
            return left == right
        if self.op == "!=":
            return left != right
        if self.op == "<":
            return left < right
        if self.op == "<=":
            return left <= right
        if self.op == ">":
            return left > right
        if self.op == ">=":
            return left >= right
        if self.op == "in":
            return left in right
        if self.op == "not in":
            return left not in right
        raise StrategyError(f"unknown operator '{self.op}'")


@dataclass(frozen=True)
class Truthy(Expr):
    value: Expr

    def evaluate(self, metrics: Mapping[str, Any]) -> bool:
        return bool(self.value.evaluate(metrics))


@dataclass(frozen=True)
class Not(Expr):
    value: Expr

    def evaluate(self, metrics: Mapping[str, Any]) -> bool:
        return not bool(self.value.evaluate(metrics))


@dataclass(frozen=True)
class And(Expr):
    left: Expr
    right: Expr

    def evaluate(self, metrics: Mapping[str, Any]) -> bool:
        return bool(self.left.evaluate(metrics)) and bool(
            self.right.evaluate(metrics)
        )


@dataclass(frozen=True)
class Or(Expr):
    left: Expr
    right: Expr

    def evaluate(self, metrics: Mapping[str, Any]) -> bool:
        return bool(self.left.evaluate(metrics)) or bool(
            self.right.evaluate(metrics)
        )


_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<number>\d+(?:\.\d+)?)|"
    r"(?P<string>\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')|"
    r"(?P<ident>[A-Za-z_][A-Za-z0-9_]*)|"
    r"(?P<op><=|>=|==|!=|[<>(),\[\]])|"
    r"(?P<bad>\S)"
    r")"
)
_COMPARE_OPS = {"<", "<=", ">", ">=", "==", "!="}

#: Escape sequences understood inside a string literal.
_STRING_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    '"': '"',
    "'": "'",
}


def _unquote(token: str) -> str:
    """Body of a quoted string token, with backslash escapes resolved."""
    return re.sub(
        r"\\(.)",
        lambda match: _STRING_ESCAPES.get(match.group(1), match.group(1)),
        token[1:-1],
    )


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            break
        position = match.end()
        if match.group("bad"):
            raise StrategyError(
                f"unexpected character {match.group('bad')!r} in {text!r}"
            )
        tokens.append(
            match.group("number")
            or match.group("string")
            or match.group("ident")
            or match.group("op")
        )
    return tokens


class _Parser:
    """Recursive descent parser: or/and/not/comparison/primary."""

    def __init__(self, text: str):
        self.text = text
        self.tokens = _tokenize(text)
        self.index = 0

    # -- token helpers ---------------------------------------------------
    def _peek(self, offset: int = 0) -> str | None:
        position = self.index + offset
        return self.tokens[position] if position < len(self.tokens) else None

    def _next(self) -> str:
        token = self._peek()
        if token is None:
            raise StrategyError(f"unexpected end of expression {self.text!r}")
        self.index += 1
        return token

    def _match(self, token: str) -> bool:
        if self._peek() == token:
            self.index += 1
            return True
        return False

    def _expect(self, token: str) -> None:
        if not self._match(token):
            raise StrategyError(
                f"expected {token!r} in expression {self.text!r}, "
                f"got {self._peek()!r}"
            )

    # -- grammar ---------------------------------------------------------
    def parse(self) -> Expr:
        expression = self._or()
        if self._peek() is not None:
            raise StrategyError(
                f"trailing token {self._peek()!r} in expression {self.text!r}"
            )
        return expression

    def _or(self) -> Expr:
        expression = self._and()
        while self._match("or"):
            expression = Or(expression, self._and())
        return expression

    def _and(self) -> Expr:
        expression = self._not()
        while self._match("and"):
            expression = And(expression, self._not())
        return expression

    def _not(self) -> Expr:
        if self._match("not"):
            return Not(self._not())
        return self._comparison()

    def _comparison(self) -> Expr:
        left = self._primary()
        token = self._peek()
        if token in _COMPARE_OPS:
            self._next()
            return Compare(token, left, self._primary())
        if token == "in":
            self._next()
            return Compare("in", left, self._primary())
        if token == "not" and self._peek(1) == "in":
            self._next()
            self._next()
            return Compare("not in", left, self._primary())
        return Truthy(left)

    def _primary(self) -> Expr:
        token = self._next()
        if token == "(":
            expression = self._or()
            self._expect(")")
            return expression
        if token == "[":
            items: list[Expr] = []
            if not self._match("]"):
                items.append(self._primary())
                while self._match(","):
                    items.append(self._primary())
                self._expect("]")
            return ListExpr(tuple(items))
        if token[:1] in ("'", '"'):
            return Literal(_unquote(token))
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            value: Any = float(token) if "." in token else int(token)
            return Literal(value)
        if token in ("true", "false"):
            return Literal(token == "true")
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token):
            if token not in METRICS:
                raise StrategyError(
                    f"unknown metric '{token}' in expression {self.text!r}; "
                    f"known: {', '.join(METRICS)}"
                )
            return Metric(token)
        raise StrategyError(
            f"unexpected token {token!r} in expression {self.text!r}"
        )


def parse_expression(text: str) -> Expr:
    """Parse a ``when``/``next_when`` expression.

    Grammar: comparisons (``== != < <= > >= in "not in"``), ``and``, ``or``,
    ``not``, parentheses, ``[..]`` lists, numbers, ``true``/``false`` and
    quoted string literals (``"avian"`` or ``'avian'``).  Identifiers must be
    one of :data:`METRICS`; anything else is a :class:`StrategyError`.
    """
    if not isinstance(text, str) or not text.strip():
        raise StrategyError("expression must be a non-empty string")
    return _Parser(text).parse()


def expression_metrics(expr: Expr | None) -> tuple[str, ...]:
    """Metric names referenced by *expr*, in order of first appearance.

    The decision log uses this to name the concrete metric behind a
    ``next_when`` gate instead of repeating the generic expression text.
    """
    names: list[str] = []

    def walk(node: Expr | None) -> None:
        if node is None:
            return
        if isinstance(node, Metric):
            if node.name not in names:
                names.append(node.name)
        elif isinstance(node, Compare):
            walk(node.left)
            walk(node.right)
        elif isinstance(node, (And, Or)):
            walk(node.left)
            walk(node.right)
        elif isinstance(node, (Not, Truthy)):
            walk(node.value)
        elif isinstance(node, ListExpr):
            for item in node.items:
                walk(item)

    walk(expr)
    return tuple(names)


def _metric_values(
    metrics: Mapping[str, Any], names: tuple[str, ...]
) -> str:
    """``name=value`` for the metrics of *names* present in *metrics*."""
    return ", ".join(
        f"{name}={metrics[name]}" for name in names if name in metrics
    )


# ---------------------------------------------------------------------------
# Profile data classes
# ---------------------------------------------------------------------------
@dataclass
class EconomyPolicy:
    tax_policy: str | None = None
    build_priority: tuple[str, ...] = ()
    colonize: str | None = None


@dataclass
class FleetPolicy:
    roles: dict[str, int] = field(default_factory=dict)
    doctrine: str | None = None


@dataclass
class DiplomacyPolicy:
    stance: str | None = None


@dataclass
class Phase:
    """One phase of a profile (early, mid or late)."""

    name: str
    turns: tuple[int, int] | None = None
    objectives: dict[str, float] = field(default_factory=dict)
    economy: EconomyPolicy = field(default_factory=EconomyPolicy)
    fleet: FleetPolicy = field(default_factory=FleetPolicy)
    diplomacy: DiplomacyPolicy = field(default_factory=DiplomacyPolicy)
    next_when: str | None = None
    next_when_expr: Expr | None = None


@dataclass
class Counter:
    """A condition that overrides part of the active phase."""

    when: str
    when_expr: Expr
    objectives: dict[str, float] = field(default_factory=dict)
    economy: EconomyPolicy = field(default_factory=EconomyPolicy)
    fleet: FleetPolicy = field(default_factory=FleetPolicy)
    diplomacy: DiplomacyPolicy = field(default_factory=DiplomacyPolicy)
    tech_bias: str | None = None


@dataclass
class StrategyProfile:
    """A validated race strategy."""

    id: str
    version: int
    race: int
    archetype: str
    phases: dict[str, Phase] = field(default_factory=dict)
    description: str = ""
    counters: list[Counter] = field(default_factory=list)
    path: Path | None = None

    @property
    def phase_list(self) -> list[Phase]:
        return list(self.phases.values())

    def validate(self) -> "StrategyProfile":
        """:meth:`validate` that returns the profile, for fluent loading."""
        _validate_profile(self)
        return self


@dataclass
class StrategyState:
    """The merged phase + counters for one turn."""

    profile: StrategyProfile
    phase: Phase
    counters: tuple[Counter, ...] = ()
    objectives: dict[str, float] = field(default_factory=dict)
    economy: EconomyPolicy = field(default_factory=EconomyPolicy)
    fleet: FleetPolicy = field(default_factory=FleetPolicy)
    diplomacy: DiplomacyPolicy = field(default_factory=DiplomacyPolicy)
    tech_bias: str | None = None
    #: World metrics the engine selected this state from (empty for states
    #: built by hand); used to explain rejected phases in the decision log.
    metrics: dict[str, Any] = field(default_factory=dict)
    #: Why the engine selected the phase (None for states built by hand).
    choice: "PhaseChoice | None" = None

    @property
    def archetype(self) -> str:
        return self.profile.archetype

    @property
    def race(self) -> int:
        return self.profile.race

    @property
    def doctrine(self) -> str:
        return self.fleet.doctrine or "patrol"

    @property
    def tax_policy(self) -> str:
        return self.economy.tax_policy or "growth"

    @property
    def build_priority(self) -> tuple[str, ...]:
        return self.economy.build_priority

    def normalized_objectives(self) -> dict[str, float]:
        """Objective weights scaled to sum to 1 (empty when all are zero)."""
        total = sum(self.objectives.values())
        if total <= 0:
            return {}
        return {
            name: value / total for name, value in self.objectives.items()
        }

    def decision(self, *, turn: int) -> Decision:
        """A decision record explaining the strategy context of the turn.

        The strategy does not write a TRN order itself, but every planner
        setting (tax policy, doctrine, fleet roles) comes from it, so the
        log keeps one entry that ties the turn to the race profile and its
        active phase/counters.
        """
        references = [
            f"race:{self.profile.id}",
            f"heuristic:strategy-{self.phase.name}",
        ]
        if self.doctrine:
            references.append(f"heuristic:doctrine-{self.doctrine}")
        for counter in self.counters:
            references.append("heuristic:counter-active")
            break
        metrics = self.metrics or {}
        metric_text = ", ".join(
            f"{key}={metrics[key]}"
            for key in (
                "turn", "bases", "planets_owned", "has_base",
                "threat_level", "enemy_fleet_ratio", "population", "money",
            )
            if key in metrics
        )
        alternatives: list[dict] = []
        phases = self.profile.phase_list
        index = next(
            (i for i, phase in enumerate(phases) if phase is self.phase), -1
        )
        choice = self.choice
        if index > 0:
            previous = phases[index - 1]
            detail = f"phase {previous.name} is already superseded"
            if previous.turns is not None and turn > previous.turns[1]:
                detail += f" (its turn range {previous.turns} has passed)"
            if previous.next_when:
                detail += f" and its next_when {previous.next_when!r} led here"
                if choice is not None and choice.gate_phase == previous.name:
                    detail += (
                        f" ({previous.next_when} held "
                        f"{choice.required} turn(s)"
                    )
                    fired = _metric_values(
                        metrics, expression_metrics(previous.next_when_expr)
                    )
                    if fired:
                        detail += f": {fired}"
                    detail += ")"
            if metric_text:
                detail += f"; metrics: {metric_text}"
            alternatives.append(
                {"option": f"stay in phase {previous.name}", "why_not": detail}
            )
        if 0 <= index < len(phases) - 1:
            following = phases[index + 1]
            if self.phase.next_when:
                detail = (
                    f"{self.phase.name}.next_when "
                    f"{self.phase.next_when!r}"
                )
                if (
                    choice is not None
                    and choice.gate_phase == self.phase.name
                    and choice.required > 1
                    and choice.streak
                ):
                    detail += (
                        f" held {choice.streak} of "
                        f"{choice.required} turns"
                    )
                else:
                    detail += " is not met"
                fired = _metric_values(
                    metrics, expression_metrics(self.phase.next_when_expr)
                )
                if fired:
                    detail += f" ({fired})"
            elif following.turns is not None:
                detail = (
                    f"phase {following.name} covers turns "
                    f"{following.turns}, now turn {turn}"
                )
            else:
                detail = f"phase {following.name} is the open-ended catch-all"
            if metric_text:
                detail += f"; metrics: {metric_text}"
            alternatives.append(
                {"option": f"advance to phase {following.name}", "why_not": detail}
            )
        base_doctrine = self.phase.fleet.doctrine
        if (
            base_doctrine
            and self.doctrine != base_doctrine
            and any(c.fleet.doctrine == self.doctrine for c in self.counters)
        ):
            triggers = [
                c.when for c in self.counters if c.fleet.doctrine == self.doctrine
            ]
            detail = f"counter(s) {triggers} matched and override it"
            if metric_text:
                detail += f"; metrics: {metric_text}"
            alternatives.append(
                {
                    "option": f"keep doctrine {base_doctrine}",
                    "why_not": detail,
                }
            )
        if not alternatives:
            alternatives.append(
                {
                    "option": f"no phase choice (only {self.phase.name})",
                    "why_not": (
                        "the profile defines a single phase; the turn "
                        f"policy comes from its objectives/counters "
                        f"({len(self.counters)} active)"
                        + (f"; metrics: {metric_text}" if metric_text else "")
                    ),
                }
            )
        inputs = {
            "phase": self.phase.name,
            "doctrine": self.doctrine,
            "tax_policy": self.tax_policy,
            "counters": len(self.counters),
        }
        if metric_text:
            inputs["metrics"] = metric_text
        return Decision(
            turn=turn,
            race=self.race,
            actor={"kind": "empire", "id": self.race},
            command={
                "code": 0,
                "name": "strategy",
                "value": self.phase.name,
            },
            summary=(
                f"strategy {self.profile.id}: phase {self.phase.name}, "
                f"doctrine {self.doctrine}, tax {self.tax_policy}"
            ),
            reason=(
                "the race profile selects this phase from the world "
                "metrics and its counters; the merged policy tunes the "
                "economy and military planners for the turn"
            ),
            rule_ref=references,
            inputs=inputs,
            alternatives=alternatives,
            confidence=0.7,
        )

    # -- planner parameters ---------------------------------------------
    def economy_settings(
        self, base: EconomySettings | None = None
    ) -> EconomySettings:
        """Apply the profile to a copy of *base* (defaults when omitted).

        ``tax_policy`` comes straight from the phase/counters.  The
        ``build_priority`` list and the objective weights tune the remaining
        thresholds: an early base or defence priority lowers the reserves,
        an expansion priority asks for more colony targets, and a fleet or
        tech priority frees credits for the military.
        """
        settings = base or EconomySettings()
        settings = replace(settings, tax_policy=self.tax_policy)
        rank = {
            item: index for index, item in enumerate(self.economy.build_priority)
        }
        weights = self.normalized_objectives()

        def early(item: str, limit: int = 3) -> bool:
            return rank.get(item, 99) < limit

        if early("base"):
            settings = replace(
                settings,
                base_reserve=max(200, settings.base_reserve - 400),
                max_new_bases=max(settings.max_new_bases, 2),
            )
        if early("defense") or weights.get("defend", 0) >= 0.2:
            settings = replace(
                settings,
                defense_value_threshold=min(
                    settings.defense_value_threshold, 150.0
                ),
            )
        if (
            early("colony_freighter")
            or early("colonize")
            or weights.get("expand", 0) >= 0.2
        ):
            settings = replace(
                settings, colony_targets=settings.colony_targets + 2
            )
        if early("supply_freighter"):
            settings = replace(
                settings, supply_reserve=settings.supply_reserve + 50
            )
        if early("warship") or weights.get("fleet", 0) >= 0.2:
            settings = replace(
                settings,
                credit_reserve=max(100, settings.credit_reserve - 200),
            )
        if early("tech") or weights.get("tech", 0) >= 0.2:
            settings = replace(
                settings, base_reserve=max(200, settings.base_reserve - 200)
            )
        if early("mines"):
            settings = replace(
                settings,
                mineral_reserve=max(100, settings.mineral_reserve - 100),
            )
        return settings

    def military_settings(
        self, base: MilitarySettings | None = None
    ) -> MilitarySettings:
        """Apply doctrine, fleet roles and fleet weight to *base*."""
        settings = base or MilitarySettings()
        weights = self.normalized_objectives()
        max_builds = settings.max_builds
        # An explicit 0 disables builds and is never raised by a profile.
        if max_builds > 0 and (
            weights.get("fleet", 0) >= 0.25
            or self.objectives.get("fleet", 0) >= 7
        ):
            max_builds = max(max_builds, 2)
        roles: dict[str, int] = {}
        for role, count in self.fleet.roles.items():
            planner_role = ROLE_TO_PLANNER.get(role, role)
            if planner_role in (
                "escort",
                "cruiser",
                "capital",
                "carrier",
                "minelayer",
                "sweeper",
                "scout",
            ):
                roles[planner_role] = roles.get(planner_role, 0) + count
        return replace(
            settings,
            max_builds=max_builds,
            doctrine=self.doctrine,
            role_bias=roles,
        )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, what: str) -> dict:
    if not isinstance(value, dict):
        raise StrategyError(f"{what} must be a mapping, got {type(value).__name__}")
    return value


def _check_keys(data: Mapping, allowed: set[str], what: str) -> None:
    unknown = set(data) - allowed
    if unknown:
        raise StrategyError(
            f"{what}: unknown key(s) {', '.join(sorted(unknown))}"
        )


def _check_int(value: Any, what: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StrategyError(f"{what} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise StrategyError(f"{what} must be >= {minimum}, got {value}")
    return value


def _parse_objectives(data: Any, what: str) -> dict[str, float]:
    objectives: dict[str, float] = {}
    for name, value in _require_mapping(data, what).items():
        if name not in OBJECTIVES:
            raise StrategyError(
                f"{what}: unknown objective '{name}'; "
                f"known: {', '.join(OBJECTIVES)}"
            )
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise StrategyError(f"{what}.{name} must be a number 0..10")
        if not 0 <= value <= 10:
            raise StrategyError(f"{what}.{name} must be within 0..10")
        objectives[name] = value
    return objectives


def _parse_economy(data: Any, what: str) -> EconomyPolicy:
    data = _require_mapping(data, what)
    _check_keys(data, _ECONOMY_KEYS, what)
    policy = EconomyPolicy()
    if "tax_policy" in data:
        if data["tax_policy"] not in TAX_POLICIES:
            raise StrategyError(
                f"{what}.tax_policy must be one of {TAX_POLICIES}"
            )
        policy.tax_policy = data["tax_policy"]
    if "build_priority" in data:
        priority = data["build_priority"]
        if not isinstance(priority, list):
            raise StrategyError(f"{what}.build_priority must be a list")
        for item in priority:
            if item not in BUILD_ITEMS:
                raise StrategyError(
                    f"{what}.build_priority: unknown item '{item}'"
                )
        if len(set(priority)) != len(priority):
            raise StrategyError(f"{what}.build_priority has duplicates")
        policy.build_priority = tuple(priority)
    if "colonize" in data:
        if data["colonize"] not in COLONIZE_MODES:
            raise StrategyError(
                f"{what}.colonize must be one of {COLONIZE_MODES}"
            )
        policy.colonize = data["colonize"]
    return policy


def _parse_fleet(data: Any, what: str) -> FleetPolicy:
    data = _require_mapping(data, what)
    _check_keys(data, _FLEET_KEYS, what)
    policy = FleetPolicy()
    if "roles" in data:
        roles = _require_mapping(data["roles"], f"{what}.roles")
        for role, count in roles.items():
            if role not in FLEET_ROLES:
                raise StrategyError(
                    f"{what}.roles: unknown role '{role}'"
                )
            policy.roles[role] = _check_int(
                count, f"{what}.roles.{role}", minimum=0
            )
    if "doctrine" in data:
        if data["doctrine"] not in DOCTRINES:
            raise StrategyError(
                f"{what}.doctrine must be one of {DOCTRINES}"
            )
        policy.doctrine = data["doctrine"]
    return policy


def _parse_diplomacy(data: Any, what: str) -> DiplomacyPolicy:
    data = _require_mapping(data, what)
    _check_keys(data, _DIPLOMACY_KEYS, what)
    policy = DiplomacyPolicy()
    if "stance" in data:
        if data["stance"] not in STANCES:
            raise StrategyError(f"{what}.stance must be one of {STANCES}")
        policy.stance = data["stance"]
    return policy


def _parse_phase(name: str, data: Any) -> Phase:
    what = f"phase '{name}'"
    data = _require_mapping(data, what)
    _check_keys(data, _PHASE_KEYS, what)
    phase = Phase(name=name)
    if "turns" in data:
        turns = data["turns"]
        if (
            not isinstance(turns, (list, tuple))
            or len(turns) != 2
            or any(isinstance(t, bool) or not isinstance(t, int) for t in turns)
        ):
            raise StrategyError(f"{what}.turns must be [start, end] integers")
        start, end = turns
        if start < 0 or end < start:
            raise StrategyError(
                f"{what}.turns must satisfy 0 <= start <= end, got {turns}"
            )
        phase.turns = (start, end)
    if "objectives" in data:
        phase.objectives = _parse_objectives(
            data["objectives"], f"{what}.objectives"
        )
    if "economy" in data:
        phase.economy = _parse_economy(data["economy"], f"{what}.economy")
    if "fleet" in data:
        phase.fleet = _parse_fleet(data["fleet"], f"{what}.fleet")
    if "diplomacy" in data:
        phase.diplomacy = _parse_diplomacy(
            data["diplomacy"], f"{what}.diplomacy"
        )
    if "next_when" in data:
        phase.next_when = data["next_when"]
        phase.next_when_expr = parse_expression(phase.next_when)
    return phase


def _parse_counter(data: Any, index: int) -> Counter:
    what = f"counter {index + 1}"
    data = _require_mapping(data, what)
    _check_keys(data, _COUNTER_KEYS, what)
    if "when" not in data:
        raise StrategyError(f"{what}: missing 'when'")
    if "then" not in data:
        raise StrategyError(f"{what}: missing 'then'")
    counter = Counter(
        when=data["when"], when_expr=parse_expression(data["when"])
    )
    then = _require_mapping(data["then"], f"{what}.then")
    _check_keys(then, _THEN_KEYS, f"{what}.then")
    if "objectives" in then:
        counter.objectives = _parse_objectives(
            then["objectives"], f"{what}.then.objectives"
        )
    if "economy" in then:
        counter.economy = _parse_economy(
            then["economy"], f"{what}.then.economy"
        )
    if "fleet" in then:
        counter.fleet = _parse_fleet(then["fleet"], f"{what}.then.fleet")
    if "diplomacy" in then:
        counter.diplomacy = _parse_diplomacy(
            then["diplomacy"], f"{what}.then.diplomacy"
        )
    if "tech_bias" in then:
        if then["tech_bias"] not in TECH_BIASES:
            raise StrategyError(
                f"{what}.then.tech_bias must be one of {TECH_BIASES}"
            )
        counter.tech_bias = then["tech_bias"]
    return counter


def _validate_profile(profile: StrategyProfile) -> None:
    if not isinstance(profile.id, str) or not profile.id.strip():
        raise StrategyError("profile id must be a non-empty string")
    if any(char.isspace() for char in profile.id):
        raise StrategyError(f"profile id {profile.id!r} must not contain spaces")
    _check_int(profile.version, "version", minimum=1)
    _check_int(profile.race, "race", minimum=1)
    if not 1 <= profile.race <= 11:
        raise StrategyError(f"race must be within 1..11, got {profile.race}")
    if profile.archetype not in ARCHETYPES:
        raise StrategyError(
            f"archetype must be one of {ARCHETYPES}, got {profile.archetype!r}"
        )
    if not isinstance(profile.description, str):
        raise StrategyError("description must be a string")
    if not profile.phases:
        raise StrategyError("profile needs at least one phase")

    phases = profile.phase_list
    for phase in phases:
        for name, value in phase.objectives.items():
            if name not in OBJECTIVES or not 0 <= value <= 10:
                raise StrategyError(
                    f"phase '{phase.name}': invalid objective {name}={value}"
                )

    # Ranged phases must cover the game from turn 1 without gaps; a phase
    # without turns may only be the final catch-all.
    saw_open = False
    expected = 1
    for phase in phases:
        if phase.turns is None:
            saw_open = True
            continue
        if saw_open:
            raise StrategyError(
                f"phase '{phase.name}' has turns after an open-ended phase"
            )
        start, end = phase.turns
        if start != expected:
            raise StrategyError(
                f"phase '{phase.name}' starts at {start}, expected {expected} "
                "(phases must cover the game without gaps)"
            )
        expected = end + 1


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def _profile_paths(directory: str | Path | None = None) -> list[Path]:
    directory = Path(directory) if directory else PROFILES_DIR
    if not directory.is_dir():
        return []
    paths = [
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in (".json", ".yaml", ".yml")
    ]
    return sorted(paths, key=lambda path: path.name)


def _read_profile_data(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise StrategyError(f"{path}: invalid JSON: {error}") from error
    else:
        try:
            import yaml  # type: ignore
        except ImportError as error:
            raise StrategyError(
                f"{path}: YAML needs PyYAML, which is not installed; "
                "use a JSON profile"
            ) from error
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise StrategyError(f"{path}: invalid YAML: {error}") from error
    return _require_mapping(data, str(path))


def profile_from_data(
    data: Mapping[str, Any], path: Path | None = None
) -> StrategyProfile:
    """Build and validate a profile from parsed JSON/YAML data."""
    data = _require_mapping(data, str(path) if path else "profile")
    _check_keys(data, _PROFILE_KEYS, str(path) if path else "profile")
    for key in ("id", "version", "race", "archetype", "phases"):
        if key not in data:
            raise StrategyError(
                f"{path or 'profile'}: missing required key '{key}'"
            )
    phases_data = _require_mapping(data["phases"], "phases")
    phases = {
        name: _parse_phase(name, value)
        for name, value in phases_data.items()
    }
    counters_data = data.get("counters", [])
    if not isinstance(counters_data, list):
        raise StrategyError("counters must be a list")
    profile = StrategyProfile(
        id=data["id"],
        version=data["version"],
        race=data["race"],
        archetype=data["archetype"],
        description=data.get("description", ""),
        phases=phases,
        counters=[
            _parse_counter(counter, index)
            for index, counter in enumerate(counters_data)
        ],
        path=path,
    )
    profile.validate()
    return profile


def load_profiles(
    directory: str | Path | None = None,
) -> dict[int, StrategyProfile]:
    """Load every profile in *directory*, keyed by race.

    Duplicate ids or two profiles for one race are an error: the bot must
    never silently pick one of them.
    """
    profiles: dict[int, StrategyProfile] = {}
    ids: set[str] = set()
    for path in _profile_paths(directory):
        profile = profile_from_data(_read_profile_data(path), path)
        if profile.id in ids:
            raise StrategyError(f"duplicate profile id '{profile.id}'")
        ids.add(profile.id)
        if profile.race in profiles:
            raise StrategyError(
                f"two profiles for race {profile.race}: "
                f"{profiles[profile.race].id} and {profile.id}"
            )
        profiles[profile.race] = profile
    return profiles


def load_profile(
    race: int, directory: str | Path | None = None
) -> StrategyProfile | None:
    """Profile of *race* (1..11), or ``None`` when it is not defined."""
    if not 1 <= race <= 11:
        return None
    for path in _profile_paths(directory):
        data = _read_profile_data(path)
        if data.get("race") == race:
            return profile_from_data(data, path)
    return None


# ---------------------------------------------------------------------------
# World metrics
# ---------------------------------------------------------------------------
def world_metrics(world: World) -> dict[str, Any]:
    """Every metric usable in expressions, computed from one RST.

    ``score`` is this player's entry of the RST score table (0 when the
    table is shorter).  ``minerals_ratio`` is the share of known minerals
    that has already been mined (0 = untouched, 1 = exhausted).
    ``enemy_fleet_ratio`` is our firepower over the nearest enemy's and is
    0 when no enemy is known.  ``threat_level`` maps the worst contact
    severity (0..3) to 0..5.

    When the RST has a path, the result also carries the phase state path
    (:data:`PHASE_STATE_METRIC`) so :class:`StrategyEngine` can remember the
    reached phase between turns; expressions cannot reference that key.
    """
    owned = world.owned_planets
    bases = world.owned_bases
    mined = sum(planet.mined_total for planet in owned)
    ground = sum(planet.ground_total for planet in owned)
    techs = [
        level
        for base in bases
        for level in (base.Etech, base.Htech, base.Wtech, base.Ttech)
    ]
    scores = world.rst.general.scores
    player = world.player

    metrics: dict[str, Any] = {
        "turn": world.turn,
        "bases": len(bases),
        "planets_owned": len(owned),
        "population": sum(planet.population for planet in owned),
        "ship_count": len(world.owned_ships),
        "firepower": sum(
            ship.ship.wbanks + 2 * ship.ship.tube + 3 * ship.ship.bays
            for ship in world.owned_ships
        ),
        "score": scores[player - 1] if 1 <= player <= len(scores) else 0,
        "money": sum(planet.credits for planet in owned),
        "has_base": 1 if bases else 0,
        "tech_avg": (sum(techs) / len(techs)) if techs else 0.0,
        "minerals_ratio": mined / max(1, mined + ground),
    }

    threats = assess_threats(world)
    roles = classify_fleet(ship.ship for ship in world.owned_ships)
    balance = assess_balance(world, roles, threats)
    # With no contact there is no enemy fleet to compare with: report 0 so
    # that "enemy_fleet_ratio > 1.x" does not trigger on an empty galaxy.
    metrics["enemy_fleet_ratio"] = balance.ratio if threats else 0.0
    metrics["neighbor_race"] = threats[0].race if threats else 0
    worst = max((threat.severity for threat in threats), default=0)
    metrics["threat_level"] = min(5, 2 * worst)
    state_path = phase_state_path(world)
    if state_path is not None:
        metrics[PHASE_STATE_METRIC] = str(state_path)
    return metrics


# ---------------------------------------------------------------------------
# Cross-turn phase state
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PhaseChoice:
    """Why :meth:`StrategyEngine.select_phase` picked the phase of a turn."""

    index: int
    turns_index: int
    reason: str  # "turns" | "held" | "next-when"
    gate: str | None = None
    gate_phase: str | None = None
    streak: int = 0
    required: int = 0


@dataclass
class PhaseBook:
    """The phase a race already reached, persisted between turns.

    The engine is rebuilt every turn, so the hysteresis needs a small state
    file next to the result file (the same pattern as the expansion route
    book and the military fuel wait book): the highest phase reached is
    never undone, and a ``next_when`` gate must hold for several turns
    before the phase moves on.  Loading never fails: a missing, corrupt or
    half-written file is treated as empty and the ``.bak`` copy is tried
    next.
    """

    phase: str = ""
    streak: int = 0
    gate: str = ""
    gate_phase: str = ""
    turn: int = 0
    path: Path | None = None

    def reset(self) -> None:
        self.phase = ""
        self.streak = 0
        self.gate = ""
        self.gate_phase = ""

    def to_json(self) -> dict:
        return {
            "version": PHASE_STATE_VERSION,
            "turn": self.turn,
            "phase": self.phase,
            "streak": self.streak,
            "gate": self.gate,
            "gate_phase": self.gate_phase,
        }

    @classmethod
    def from_json(cls, data: Any, *, path: Path | None = None) -> "PhaseBook":
        if not isinstance(data, dict):
            return cls(path=path)
        try:
            turn = max(0, int(data.get("turn", 0)))
            streak = max(0, int(data.get("streak", 0)))
        except (TypeError, ValueError):
            turn, streak = 0, 0
        phase = data.get("phase")
        gate = data.get("gate")
        gate_phase = data.get("gate_phase")
        return cls(
            phase=phase if isinstance(phase, str) else "",
            streak=streak,
            gate=gate if isinstance(gate, str) else "",
            gate_phase=gate_phase if isinstance(gate_phase, str) else "",
            turn=turn,
            path=path,
        )

    @classmethod
    def load(cls, path: str | Path | None) -> "PhaseBook":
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
        """Atomically write the book (keeping the previous file as ``.bak``)."""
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


def phase_state_path(world: World) -> Path | None:
    """Where the phase state of *world* lives (next to the result file).

    The player number is part of the name so several races sharing one game
    directory never overwrite each other's phase history:
    ``.mp_player-phase.json`` becomes ``.mp_player-phase-3.json`` for
    player 3.
    """
    if world.rst.path is None:
        return None
    name = PHASE_STATE_NAME
    if name.endswith(".json"):
        name = f"{name[:-5]}-{world.player}.json"
    return Path(world.rst.path).parent / name


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class StrategyEngine:
    """Select a phase, apply counters and expose planner parameters."""

    def __init__(
        self,
        profile: StrategyProfile,
        *,
        next_when_turns: int = PHASE_NEXT_WHEN_TURNS,
        state_path: str | Path | None = None,
    ):
        self.profile = profile.validate()
        #: How many turns in a row a ``next_when`` gate must hold.
        self.next_when_turns = max(1, int(next_when_turns))
        #: Explicit phase state file; ``world_metrics`` supplies it per turn.
        self.state_path = Path(state_path) if state_path else None
        self._book = PhaseBook()
        self._book_loaded = False
        #: Why the last :meth:`select_phase` call picked its phase.
        self.last_choice: PhaseChoice | None = None

    # -- phase selection -------------------------------------------------
    @staticmethod
    def _turns_index(phases: list[Phase], turn: int) -> int:
        """Phase the ``turns`` ranges alone assign to *turn*."""
        index = 0
        ranged: list[int] = []
        for position, phase in enumerate(phases):
            if phase.turns is None:
                continue
            ranged.append(position)
            start, end = phase.turns
            if start <= turn <= end:
                index = position
                break
            if turn > end:
                index = position
        # Past the last ranged phase the open-ended catch-all takes over.
        if (
            ranged
            and turn > phases[ranged[-1]].turns[1]
            and ranged[-1] + 1 < len(phases)
        ):
            index = ranged[-1] + 1
        return index

    def _phase_book(self, metrics: Mapping[str, Any]) -> PhaseBook:
        """Phase state for *metrics*: the file path when given, else memory."""
        path = self.state_path
        raw = metrics.get(PHASE_STATE_METRIC)
        if raw:
            path = Path(str(raw))
        if not self._book_loaded or (
            path is not None and path != self._book.path
        ):
            self._book = PhaseBook.load(path)
            self._book_loaded = True
        return self._book

    def _save_book(self, book: PhaseBook) -> None:
        if book.path is None:
            return
        try:
            book.save()
        except OSError:
            # A read-only game directory must not stop the turn.
            pass

    def select_phase(self, metrics: Mapping[str, Any]) -> Phase:
        """Active phase for *metrics*.

        ``turns`` ranges pick the starting phase (the last range that has
        begun wins, so a late turn beyond every range reaches the final
        phase) and are a floor: the phase never drops below them.  Then
        ``next_when`` is followed forward, but only after the gate held for
        :attr:`next_when_turns` consecutive turns, and the highest phase
        reached is remembered in :class:`PhaseBook`, so a volatile metric
        cannot move the phase back.
        """
        phases = self.profile.phase_list
        turn = int(metrics.get("turn", 0))
        turns_index = self._turns_index(phases, turn)
        book = self._phase_book(metrics)
        names = [phase.name for phase in phases]
        if book.turn > turn or (book.phase and book.phase not in names):
            book.reset()
        index = turns_index
        remembered = names.index(book.phase) if book.phase in names else None
        if remembered is not None and remembered > index:
            index = remembered
        reason = "turns" if index == turns_index else "held"
        gate_phase = phases[index]
        gate = gate_phase.next_when if index + 1 < len(phases) else None
        expr = gate_phase.next_when_expr if gate is not None else None

        if self.next_when_turns <= 1:
            # Compatibility mode: re-evaluate the gate on every call and
            # chain through all true gates, exactly like the first version.
            while index + 1 < len(phases):
                phase = phases[index]
                if (
                    phase.next_when_expr is None
                    or not phase.next_when_expr.evaluate(metrics)
                ):
                    break
                index += 1
                reason = "next-when"
            book.phase = phases[index].name
            book.streak = 0
            book.gate = ""
            book.gate_phase = ""
            book.turn = turn
        else:
            if book.turn != turn:
                if expr is not None and expr.evaluate(metrics):
                    same_gate = (
                        book.gate_phase == gate_phase.name
                        and book.gate == (gate or "")
                    )
                    book.streak = book.streak + 1 if same_gate else 1
                else:
                    book.streak = 0
                book.gate = gate or ""
                book.gate_phase = gate_phase.name if gate is not None else ""
                book.turn = turn
            if index + 1 < len(phases) and book.streak >= self.next_when_turns:
                index += 1
                reason = "next-when"
                book.streak = 0
                book.gate = ""
                book.gate_phase = ""
            book.phase = phases[index].name

        self._save_book(book)
        self.last_choice = PhaseChoice(
            index=index,
            turns_index=turns_index,
            reason=reason,
            gate=gate,
            gate_phase=gate_phase.name if gate is not None else None,
            streak=book.streak,
            required=self.next_when_turns,
        )
        return phases[index]

    def active_counters(self, metrics: Mapping[str, Any]) -> list[Counter]:
        return [
            counter
            for counter in self.profile.counters
            if counter.when_expr.evaluate(metrics)
        ]

    # -- merged state ----------------------------------------------------
    def effective(self, metrics: Mapping[str, Any]) -> StrategyState:
        """Phase plus every matching counter (last match wins per field)."""
        phase = self.select_phase(metrics)
        counters = self.active_counters(metrics)

        objectives = dict(phase.objectives)
        economy = replace(phase.economy)
        fleet = FleetPolicy(
            roles=dict(phase.fleet.roles), doctrine=phase.fleet.doctrine
        )
        diplomacy = replace(phase.diplomacy)
        tech_bias: str | None = None

        for counter in counters:
            objectives.update(counter.objectives)
            if counter.economy.tax_policy is not None:
                economy.tax_policy = counter.economy.tax_policy
            if counter.economy.build_priority:
                economy.build_priority = counter.economy.build_priority
            if counter.economy.colonize is not None:
                economy.colonize = counter.economy.colonize
            fleet.roles.update(counter.fleet.roles)
            if counter.fleet.doctrine is not None:
                fleet.doctrine = counter.fleet.doctrine
            if counter.diplomacy.stance is not None:
                diplomacy.stance = counter.diplomacy.stance
            if counter.tech_bias is not None:
                tech_bias = counter.tech_bias

        return StrategyState(
            profile=self.profile,
            phase=phase,
            counters=tuple(counters),
            objectives=objectives,
            economy=economy,
            fleet=fleet,
            diplomacy=diplomacy,
            tech_bias=tech_bias,
            metrics=dict(metrics),
            choice=self.last_choice,
        )


__all__ = [
    "ARCHETYPES",
    "BUILD_ITEMS",
    "COLONIZE_MODES",
    "Counter",
    "DOCTRINES",
    "DiplomacyPolicy",
    "EconomyPolicy",
    "FLEET_ROLES",
    "FleetPolicy",
    "METRICS",
    "OBJECTIVES",
    "PHASE_NEXT_WHEN_TURNS",
    "PHASE_STATE_METRIC",
    "PHASE_STATE_NAME",
    "PROFILES_DIR",
    "Phase",
    "PhaseBook",
    "PhaseChoice",
    "ROLE_TO_PLANNER",
    "STANCES",
    "StrategyEngine",
    "StrategyError",
    "StrategyProfile",
    "StrategyState",
    "TAX_POLICIES",
    "TECH_BIASES",
    "expression_metrics",
    "load_profile",
    "load_profiles",
    "parse_expression",
    "phase_state_path",
    "profile_from_data",
    "world_metrics",
]
