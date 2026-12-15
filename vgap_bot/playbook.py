"""StrategyPlaybook layer: load, validate, fuzz and compile playbooks.

A StrategyPlaybook is the knowledge layer above
:class:`vgap_bot.strategy.StrategyProfile` (see
``arena/analysis/strategy-sources/PLAYBOOK-SCHEMA.md``): rules with conditions,
policy effects, action bindings, probes and provenance.  This module is the
Stage 3A seed of that layer:

* data model and strict JSON loader (:class:`PlaybookBundle`);
* validation levels L0-L3 plus a deterministic L4 fuzz check;
* a conservative compiler to :class:`StrategyProfile`;
* a CLI: ``python -m vgap_bot.playbook validate FILE``.

Nothing here is wired into the turn loop: a playbook never changes how the
bot plays a match.  The compiler is an offline bridge that maps only the
effects the current ``StrategyProfile`` can express and reports everything
else as ``planned``.

Forward compatibility: the schema is a draft, so every model keeps unknown
keys in its ``extra`` mapping instead of rejecting the file.  Validation
reports them as warnings, so a newer document can be read without losing
data and without silently pretending the extension is understood.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import military, strategy
from .economy import EconomySettings
from .military import MilitarySettings
from .strategy import (
    ARCHETYPES,
    BUILD_ITEMS,
    COLONIZE_MODES,
    DOCTRINES,
    FLEET_ROLES,
    METRICS,
    OBJECTIVES,
    PROFILES_DIR,
    STANCES,
    TAX_POLICIES,
    TECH_BIASES,
    Counter,
    DiplomacyPolicy,
    EconomyPolicy,
    FleetPolicy,
    Phase,
    StrategyError,
    StrategyProfile,
    parse_expression,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
FORMAT = "strategy-playbook/1"

RULE_KINDS = (
    "mechanic",
    "strategic",
    "tactical",
    "economic",
    "diplomatic",
    "pitfall",
)
CONFIDENCES = ("high", "medium", "low")
STATUSES = ("confirmed", "probable", "disputed", "obsolete", "hypothesis")
FEATURE_TYPES = ("int", "float", "bool", "string")
FEATURE_SOURCES = ("rst", "trn", "decisions", "host-log", "config", "context")
FEATURE_AVAILABILITY = ("global", "planet", "ship", "target")
IMPLEMENTATION_STATUS = ("implemented", "planned")
POLICY_TYPES = ("int", "float", "percent", "bool", "enum", "list", "string")
ACTION_KINDS = (
    "planner",
    "mission",
    "policy",
    "hull_phase",
    "probe",
    "base_fcode",
    "abstract",
)
COUNTER_MODES = ("merge", "replace", "disable")
#: How a rule's policy effects address the merged state: ``global`` is the
#: single empire-wide target map, ``object`` keys the effects by the object
#: (ship/planet/...) the rule fired on.
TARGET_SCOPES = ("global", "object")
SCOPE_RANK = {
    "global": 0,
    "race": 1,
    "phase": 2,
    "diplomacy": 3,
    "fleet": 4,
    "planet": 5,
    "ship": 5,
    "target": 5,
}
EXPECTED_OPS = (">=", "<=", "==", "!=", ">", "<")
TEST_KINDS = ("unit", "negative", "fuzz", "coverage", "trace", "scenario")

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RULE_ID = re.compile(r"^PB-[A-Z]{2,6}-[A-Z]{2,6}-\d{3}$")
_ENTITY_ID = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$")
_TARGET_ID = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_*]+)+$")
_RANGE = re.compile(r"^(\d+)\.\.(\d+)$")
_MINIMUM = re.compile(r"^>=(\d+)$")

_EXPR_KEYWORDS = {"and", "or", "not", "in", "true", "false"}

#: Quoted string literal of an expression (same syntax as the tokenizer).
_STRING_LITERAL = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')


def _without_strings(text: str) -> str:
    """*text* with string literals blanked out.

    Scans for identifiers (feature names, metrics) must not look inside a
    quoted value: ``planet_native_type == "avian"`` mentions no feature
    called ``avian``.
    """
    return _STRING_LITERAL.sub(" ", text)


_PLAYBOOK_REQUIRED = (
    "id",
    "version",
    "archetype",
    "doctrine",
    "phases",
    "rules",
    "provenance",
)
_PLAYBOOK_KEYS = {
    "format",
    "id",
    "version",
    "race",
    "general",
    "archetype",
    "doctrine",
    "description",
    "extends_profile",
    "context",
    "phases",
    "policies",
    "rules",
    "counters",
    "overrides",
    "tests",
    "provenance",
}
_BUNDLE_REGISTRY_KEYS = {
    "source_registry",
    "feature_vocabulary",
    "policy_vocabulary",
    "action_bindings",
    "probe_registry",
    "probe_gaps",
}

#: Policy targets the current ``StrategyProfile`` can express.
_PROFILE_TARGETS = {
    "economy.tax_policy",
    "economy.build_priority",
    "economy.colonize",
    "expansion.mode",
    "fleet.doctrine",
    "diplomacy.stance",
}

#: Enum targets checked against the real ``vgap_bot.strategy`` vocabularies.
_BOUND_ENUMS = {
    "economy.tax_policy": TAX_POLICIES,
    "economy.colonize": COLONIZE_MODES,
    "expansion.mode": COLONIZE_MODES,
    "fleet.doctrine": DOCTRINES,
    "diplomacy.stance": STANCES,
    "tech.bias": TECH_BIASES,
}

#: Object feature -> rule scopes where it can be evaluated.
_FEATURE_SCOPES = {
    "planet": {"planet", "target"},
    "ship": {"ship", "fleet"},
    "target": {"target", "ship"},
}

_MISSING = object()


class PlaybookError(ValueError):
    """A playbook file is missing, malformed or has a wrong type."""


# ---------------------------------------------------------------------------
# Small type helpers
# ---------------------------------------------------------------------------
def _mapping(value: Any, what: str) -> dict:
    if not isinstance(value, dict):
        raise PlaybookError(
            f"{what} must be an object, got {type(value).__name__}"
        )
    return value


def _require(data: Mapping, key: str, what: str) -> Any:
    if key not in data:
        raise PlaybookError(f"{what}: missing required key '{key}'")
    return data[key]


def _string(value: Any, what: str, *, non_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise PlaybookError(
            f"{what} must be a string, got {type(value).__name__}"
        )
    if non_empty and not value.strip():
        raise PlaybookError(f"{what} must be a non-empty string")
    return value


def _optional_string(value: Any, what: str) -> str | None:
    if value is None:
        return None
    return _string(value, what, non_empty=False)


def _integer(
    value: Any,
    what: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PlaybookError(f"{what} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise PlaybookError(f"{what} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise PlaybookError(f"{what} must be <= {maximum}, got {value}")
    return value


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PlaybookError(f"{what} must be a number, got {value!r}")
    return float(value)


def _boolean(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise PlaybookError(f"{what} must be a boolean, got {value!r}")
    return value


def _sequence(value: Any, what: str) -> list:
    if not isinstance(value, list):
        raise PlaybookError(f"{what} must be a list, got {type(value).__name__}")
    return value


def _string_list(value: Any, what: str) -> tuple[str, ...]:
    items = _sequence(value, what)
    return tuple(
        _string(item, f"{what}[{index}]")
        for index, item in enumerate(items)
    )


def _enum(value: Any, what: str, allowed: Iterable[str]) -> str:
    allowed = tuple(allowed)
    if value not in allowed:
        raise PlaybookError(
            f"{what} must be one of {', '.join(allowed)}, got {value!r}"
        )
    return value


def _extra(data: Mapping, known: set[str]) -> dict:
    """Unknown keys, preserved verbatim for forward compatibility."""
    return {key: value for key, value in data.items() if key not in known}


def _add_unique(registry: dict, key: str, value: Any, what: str) -> None:
    if key in registry and registry[key] != value:
        raise PlaybookError(
            f"conflicting definitions of {what} '{key}' in the loaded files"
        )
    registry[key] = value


# ---------------------------------------------------------------------------
# Expressions: the strategy grammar plus playbook features
# ---------------------------------------------------------------------------
class _FeatureParser(strategy._Parser):
    """The existing expression grammar with extra playbook feature names.

    ``vgap_bot.strategy.parse_expression`` rejects identifiers outside
    :data:`vgap_bot.strategy.METRICS`.  A playbook declares more features, so
    this subclass accepts exactly the declared names as extra metric
    primaries and leaves the rest of the grammar untouched.
    """

    def __init__(self, text: str, features: Iterable[str]):
        super().__init__(text)
        self.features = frozenset(features)

    def _primary(self):
        token = self._peek()
        if (
            token is not None
            and token not in METRICS
            and token not in _EXPR_KEYWORDS
            and token in self.features
            and _IDENT.fullmatch(token)
        ):
            self._next()
            return strategy.Metric(token)
        return super()._primary()


def parse_feature_expression(text: str, features: Iterable[str]) -> strategy.Expr:
    """Parse *text* with the strategy grammar and *features* as metrics."""
    if not isinstance(text, str) or not text.strip():
        raise PlaybookError("expression must be a non-empty string")
    known = set(features) | set(METRICS) | _EXPR_KEYWORDS
    for token in re.findall(
        r"[A-Za-z_][A-Za-z0-9_]*", _without_strings(text)
    ):
        if token not in known:
            raise PlaybookError(
                f"unknown feature '{token}' (not in the feature vocabulary)"
            )
    try:
        return _FeatureParser(text, features).parse()
    except StrategyError as error:
        raise PlaybookError(str(error)) from error


def _count_comparisons(expr: strategy.Expr | None) -> int:
    if expr is None:
        return 0
    if isinstance(expr, strategy.Compare):
        return 1 + _count_comparisons(expr.left) + _count_comparisons(
            expr.right
        )
    if isinstance(expr, (strategy.And, strategy.Or)):
        return _count_comparisons(expr.left) + _count_comparisons(expr.right)
    if isinstance(expr, (strategy.Not, strategy.Truthy)):
        return _count_comparisons(expr.value)
    if isinstance(expr, strategy.ListExpr):
        return sum(_count_comparisons(item) for item in expr.items)
    return 0


def _conjuncts(expr: strategy.Expr) -> list[strategy.Expr]:
    if isinstance(expr, strategy.And):
        return _conjuncts(expr.left) + _conjuncts(expr.right)
    return [expr]


def _comparison(expr: strategy.Expr):
    """``(metric, op, literal)`` for a simple ``metric <op> literal``."""
    if not isinstance(expr, strategy.Compare):
        return None
    if not isinstance(expr.left, strategy.Metric):
        return None
    if not isinstance(expr.right, strategy.Literal):
        return None
    return expr.left.name, expr.op, expr.right.value


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceRef:
    """One entry of the source registry."""

    id: str
    origin: str = ""
    path: str = ""
    author: str = ""
    date: str = ""
    rights: str = ""
    notes: str = ""
    extra: dict = field(default_factory=dict)

    _KEYS = {"origin", "path", "author", "date", "rights", "notes"}

    @classmethod
    def from_data(cls, source_id: str, data: Any) -> "SourceRef":
        what = f"source '{source_id}'"
        data = _mapping(data, what)
        return cls(
            id=source_id,
            origin=_optional_string(data.get("origin"), f"{what}.origin") or "",
            path=_optional_string(data.get("path"), f"{what}.path") or "",
            author=_optional_string(data.get("author"), f"{what}.author") or "",
            date=_optional_string(data.get("date"), f"{what}.date") or "",
            rights=_optional_string(data.get("rights"), f"{what}.rights") or "",
            notes=_optional_string(data.get("notes"), f"{what}.notes") or "",
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class Provenance:
    """Document-level provenance of a playbook."""

    authors: tuple[str, ...]
    date: str
    method: str
    source_registry: tuple[str, ...]
    rights: str
    confidence: str
    extra: dict = field(default_factory=dict)

    _KEYS = {
        "authors",
        "date",
        "method",
        "source_registry",
        "rights",
        "confidence",
    }

    @classmethod
    def from_data(cls, data: Any, what: str) -> "Provenance":
        data = _mapping(data, what)
        authors = _string_list(
            _require(data, "authors", what), f"{what}.authors"
        )
        if not authors:
            raise PlaybookError(f"{what}.authors must not be empty")
        return cls(
            authors=authors,
            date=_string(_require(data, "date", what), f"{what}.date"),
            method=_string(_require(data, "method", what), f"{what}.method"),
            source_registry=_string_list(
                data.get("source_registry", []),
                f"{what}.source_registry",
            ),
            rights=_string(_require(data, "rights", what), f"{what}.rights"),
            confidence=_enum(
                _require(data, "confidence", what),
                f"{what}.confidence",
                CONFIDENCES,
            ),
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class RuleProvenance:
    """Confidence/mechanics metadata of one rule, counter or override."""

    confidence: str
    status: str
    mechanics_dependent: bool
    checked_against: tuple[str, ...] = ()
    extraction: str | None = None
    extra: dict = field(default_factory=dict)

    _KEYS = {
        "confidence",
        "status",
        "mechanics_dependent",
        "checked_against",
        "extraction",
    }

    @classmethod
    def from_data(cls, data: Any, what: str) -> "RuleProvenance":
        data = _mapping(data, what)
        return cls(
            confidence=_enum(
                _require(data, "confidence", what),
                f"{what}.confidence",
                CONFIDENCES,
            ),
            status=_enum(
                _require(data, "status", what),
                f"{what}.status",
                STATUSES,
            ),
            mechanics_dependent=_boolean(
                _require(data, "mechanics_dependent", what),
                f"{what}.mechanics_dependent",
            ),
            checked_against=_string_list(
                data.get("checked_against", []),
                f"{what}.checked_against",
            ),
            extraction=_optional_string(
                data.get("extraction"), f"{what}.extraction"
            ),
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class FeatureSpec:
    """One declared condition feature."""

    id: str
    type: str
    source: str
    availability: str = "global"
    status: str = "planned"
    unit: str | None = None
    description: str = ""
    extra: dict = field(default_factory=dict)

    _KEYS = {
        "type",
        "source",
        "availability",
        "status",
        "unit",
        "description",
    }

    @classmethod
    def from_data(
        cls, feature_id: str, data: Any, *, core: bool = False
    ) -> "FeatureSpec":
        what = f"feature '{feature_id}'"
        data = _mapping(data, what)
        return cls(
            id=feature_id,
            type=_enum(
                _require(data, "type", what), f"{what}.type", FEATURE_TYPES
            ),
            source=_enum(
                _require(data, "source", what),
                f"{what}.source",
                FEATURE_SOURCES,
            ),
            availability=_enum(
                data.get("availability", "global"),
                f"{what}.availability",
                FEATURE_AVAILABILITY,
            ),
            status=_enum(
                data.get("status", "implemented" if core else "planned"),
                f"{what}.status",
                IMPLEMENTATION_STATUS,
            ),
            unit=_optional_string(data.get("unit"), f"{what}.unit"),
            description=_optional_string(
                data.get("description"), f"{what}.description"
            )
            or "",
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class PolicyTarget:
    """One declared policy effect target."""

    id: str
    type: str
    domain: str
    values: Any = None
    bound_to: str | None = None
    status: str = "planned"
    extra: dict = field(default_factory=dict)

    _KEYS = {"id", "type", "domain", "values", "bound_to", "status"}

    @classmethod
    def from_data(cls, entry: Any) -> "PolicyTarget":
        entry = _mapping(entry, "policy target")
        target_id = _string(
            _require(entry, "id", "policy target"), "policy target.id"
        )
        what = f"policy target '{target_id}'"
        return cls(
            id=target_id,
            type=_enum(
                _require(entry, "type", what), f"{what}.type", POLICY_TYPES
            ),
            domain=_string(
                _require(entry, "domain", what), f"{what}.domain"
            ),
            values=entry.get("values"),
            bound_to=_optional_string(
                entry.get("bound_to"), f"{what}.bound_to"
            ),
            status=_enum(
                entry.get("status", "planned"),
                f"{what}.status",
                IMPLEMENTATION_STATUS,
            ),
            extra=_extra(entry, cls._KEYS),
        )


@dataclass(frozen=True)
class ActionBinding:
    """One abstract action id bound to a concrete bot concept."""

    id: str
    kind: str
    status: str
    # ``extra`` must come before ``field``: the attribute named ``field``
    # shadows ``dataclasses.field`` in the class body.
    extra: dict = field(default_factory=dict)
    planner: str | None = None
    field: str | None = None
    value: Any = None
    const: str | None = None
    target: str | None = None
    description: str = ""
    notes: str = ""

    _KEYS = {
        "kind",
        "status",
        "planner",
        "field",
        "value",
        "const",
        "target",
        "description",
        "notes",
    }

    @classmethod
    def from_data(cls, action_id: str, data: Any) -> "ActionBinding":
        what = f"action '{action_id}'"
        data = _mapping(data, what)
        return cls(
            id=action_id,
            kind=_enum(
                _require(data, "kind", what), f"{what}.kind", ACTION_KINDS
            ),
            status=_enum(
                _require(data, "status", what),
                f"{what}.status",
                IMPLEMENTATION_STATUS,
            ),
            planner=_optional_string(data.get("planner"), f"{what}.planner"),
            field=_optional_string(data.get("field"), f"{what}.field"),
            value=data.get("value"),
            const=_optional_string(data.get("const"), f"{what}.const"),
            target=_optional_string(data.get("target"), f"{what}.target"),
            description=_optional_string(
                data.get("description"), f"{what}.description"
            )
            or "",
            notes=_optional_string(data.get("notes"), f"{what}.notes") or "",
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class ProbeRef:
    """One probe of the probe registry."""

    id: str
    unit: str = ""
    source: str = ""
    status: str = "planned"
    definition: str = ""
    extra: dict = field(default_factory=dict)

    _KEYS = {"unit", "source", "status", "definition"}

    @classmethod
    def from_data(cls, probe_id: str, data: Any) -> "ProbeRef":
        what = f"probe '{probe_id}'"
        data = _mapping(data, what)
        return cls(
            id=probe_id,
            unit=_optional_string(data.get("unit"), f"{what}.unit") or "",
            source=_optional_string(data.get("source"), f"{what}.source")
            or "",
            status=_enum(
                data.get("status", "planned"),
                f"{what}.status",
                IMPLEMENTATION_STATUS,
            ),
            definition=_optional_string(
                data.get("definition"), f"{what}.definition"
            )
            or "",
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class Expected:
    """One expected observation of a rule: probe or metric, op, value."""

    op: str
    value: Any
    probe: str | None = None
    metric: str | None = None
    within_turns: tuple[int, int] | None = None
    extra: dict = field(default_factory=dict)

    _KEYS = {"probe", "metric", "op", "value", "within_turns"}

    @classmethod
    def from_data(cls, data: Any, what: str) -> "Expected":
        data = _mapping(data, what)
        probe = _optional_string(data.get("probe"), f"{what}.probe")
        metric = _optional_string(data.get("metric"), f"{what}.metric")
        if (probe is None) == (metric is None):
            raise PlaybookError(
                f"{what}: exactly one of 'probe' or 'metric' is required"
            )
        if "value" not in data:
            raise PlaybookError(f"{what}: missing required key 'value'")
        within = data.get("within_turns")
        turns: tuple[int, int] | None = None
        if within is not None:
            items = _sequence(within, f"{what}.within_turns")
            if len(items) != 2:
                raise PlaybookError(
                    f"{what}.within_turns must be [start, end]"
                )
            start = _integer(items[0], f"{what}.within_turns[0]", minimum=0)
            end = _integer(items[1], f"{what}.within_turns[1]", minimum=0)
            if end < start:
                raise PlaybookError(
                    f"{what}.within_turns must satisfy start <= end"
                )
            turns = (start, end)
        return cls(
            op=_enum(
                _require(data, "op", what), f"{what}.op", EXPECTED_OPS
            ),
            value=data["value"],
            probe=probe,
            metric=metric,
            within_turns=turns,
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class RuleThen:
    """The effects of a rule."""

    set: dict = field(default_factory=dict)
    add: dict = field(default_factory=dict)
    append: dict = field(default_factory=dict)
    remove: dict = field(default_factory=dict)
    actions: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict)

    _KEYS = {"set", "add", "append", "remove", "actions"}

    @classmethod
    def from_data(cls, data: Any, what: str) -> "RuleThen":
        data = _mapping(data, what)
        then = cls(
            set=_mapping(data.get("set", {}), f"{what}.set"),
            add=_mapping(data.get("add", {}), f"{what}.add"),
            append=_mapping(data.get("append", {}), f"{what}.append"),
            remove=_mapping(data.get("remove", {}), f"{what}.remove"),
            actions=_string_list(data.get("actions", []), f"{what}.actions"),
            extra=_extra(data, cls._KEYS),
        )
        if not (
            then.set
            or then.add
            or then.append
            or then.remove
            or then.actions
        ):
            raise PlaybookError(
                f"{what}: at least one of set/add/append/remove/actions "
                "must be non-empty"
            )
        return then

    def targets(self) -> dict[str, Any]:
        """Every policy target mentioned by the effect maps."""
        merged: dict[str, Any] = {}
        for effect in (self.set, self.add, self.append, self.remove):
            merged.update(effect)
        return merged


@dataclass(frozen=True)
class PlaybookRule:
    """One strategy rule."""

    id: str
    kind: str
    title: str
    when: str
    unless: str | None
    then: RuleThen
    expected: tuple[Expected, ...]
    priority: int
    scope: str
    provenance: RuleProvenance
    source: tuple[str, ...] = ()
    for_turns: int | None = None
    cooldown: int | None = None
    probes: tuple[str, ...] = ()
    no_probe_reason: str | None = None
    objectives: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    conflicts_with: tuple[str, ...] = ()
    notes: str = ""
    target_scope: str = "global"
    extra: dict = field(default_factory=dict)

    _KEYS = {
        "id",
        "kind",
        "title",
        "when",
        "unless",
        "then",
        "expected",
        "priority",
        "scope",
        "target_scope",
        "for_turns",
        "cooldown",
        "probes",
        "no_probe_reason",
        "objectives",
        "source",
        "provenance",
        "tags",
        "conflicts_with",
        "notes",
    }

    @classmethod
    def from_data(cls, data: Any, where: str) -> "PlaybookRule":
        data = _mapping(data, where)
        rule_id = _string(_require(data, "id", where), f"{where}.id")
        what = f"{where}/{rule_id}"
        if not _RULE_ID.fullmatch(rule_id):
            raise PlaybookError(
                f"{what}: rule id must look like PB-<RACE|GEN>-<DOMAIN>-<NNN>"
            )
        if "unless" not in data:
            raise PlaybookError(f"{what}: missing required key 'unless'")
        expected = tuple(
            Expected.from_data(item, f"{what}.expected[{index}]")
            for index, item in enumerate(
                _sequence(_require(data, "expected", what), f"{what}.expected")
            )
        )
        return cls(
            id=rule_id,
            kind=_enum(
                _require(data, "kind", what), f"{what}.kind", RULE_KINDS
            ),
            title=_string(_require(data, "title", what), f"{what}.title"),
            when=_string(_require(data, "when", what), f"{what}.when"),
            unless=_optional_string(data["unless"], f"{what}.unless"),
            then=RuleThen.from_data(
                _require(data, "then", what), f"{what}.then"
            ),
            expected=expected,
            priority=_integer(
                _require(data, "priority", what),
                f"{what}.priority",
                minimum=0,
                maximum=999,
            ),
            scope=_string(_require(data, "scope", what), f"{what}.scope"),
            provenance=RuleProvenance.from_data(
                _require(data, "provenance", what), f"{what}.provenance"
            ),
            source=_string_list(data.get("source", []), f"{what}.source"),
            for_turns=(
                _integer(data["for_turns"], f"{what}.for_turns", minimum=1)
                if "for_turns" in data
                else None
            ),
            cooldown=(
                _integer(data["cooldown"], f"{what}.cooldown", minimum=0)
                if "cooldown" in data
                else None
            ),
            probes=_string_list(data.get("probes", []), f"{what}.probes"),
            no_probe_reason=_optional_string(
                data.get("no_probe_reason"), f"{what}.no_probe_reason"
            ),
            objectives=_string_list(
                data.get("objectives", []), f"{what}.objectives"
            ),
            tags=_string_list(data.get("tags", []), f"{what}.tags"),
            conflicts_with=_string_list(
                data.get("conflicts_with", []), f"{what}.conflicts_with"
            ),
            notes=_optional_string(data.get("notes"), f"{what}.notes") or "",
            target_scope=_enum(
                data.get("target_scope", "global"),
                f"{what}.target_scope",
                TARGET_SCOPES,
            ),
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class CounterRule:
    """A counter or override that applies on top of phases/rules."""

    id: str
    when: str
    priority: int
    applies_to: str = "all"
    mode: str = "merge"
    unless: str | None = None
    set: dict = field(default_factory=dict)
    add: dict = field(default_factory=dict)
    append: dict = field(default_factory=dict)
    remove: dict = field(default_factory=dict)
    actions: tuple[str, ...] = ()
    source: tuple[str, ...] = ()
    provenance: RuleProvenance | None = None
    notes: str = ""
    extra: dict = field(default_factory=dict)

    _KEYS = {
        "id",
        "when",
        "unless",
        "priority",
        "applies_to",
        "mode",
        "set",
        "add",
        "append",
        "remove",
        "actions",
        "source",
        "provenance",
        "notes",
    }

    @classmethod
    def from_data(cls, data: Any, where: str) -> "CounterRule":
        data = _mapping(data, where)
        counter_id = _string(_require(data, "id", where), f"{where}.id")
        what = f"{where}/{counter_id}"
        if not _ENTITY_ID.fullmatch(counter_id):
            raise PlaybookError(
                f"{what}: counter/override id must be upper-case with dashes"
            )
        return cls(
            id=counter_id,
            when=_string(_require(data, "when", what), f"{what}.when"),
            priority=_integer(
                _require(data, "priority", what),
                f"{what}.priority",
                minimum=0,
                maximum=999,
            ),
            applies_to=_string(
                data.get("applies_to", "all"), f"{what}.applies_to"
            ),
            mode=_enum(
                data.get("mode", "merge"), f"{what}.mode", COUNTER_MODES
            ),
            unless=_optional_string(data.get("unless"), f"{what}.unless"),
            set=_mapping(data.get("set", {}), f"{what}.set"),
            add=_mapping(data.get("add", {}), f"{what}.add"),
            append=_mapping(data.get("append", {}), f"{what}.append"),
            remove=_mapping(data.get("remove", {}), f"{what}.remove"),
            actions=_string_list(
                data.get("actions", []), f"{what}.actions"
            ),
            source=_string_list(data.get("source", []), f"{what}.source"),
            provenance=(
                RuleProvenance.from_data(
                    data["provenance"], f"{what}.provenance"
                )
                if data.get("provenance") is not None
                else None
            ),
            notes=_optional_string(data.get("notes"), f"{what}.notes") or "",
            extra=_extra(data, cls._KEYS),
        )

    def targets(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for effect in (self.set, self.add, self.append, self.remove):
            merged.update(effect)
        return merged


@dataclass(frozen=True)
class Doctrine:
    """Natural-language doctrine of a playbook."""

    id: str
    title: str
    text: str
    principles: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict)

    _KEYS = {"id", "title", "text", "principles"}

    @classmethod
    def from_data(cls, data: Any, what: str) -> "Doctrine":
        data = _mapping(data, what)
        return cls(
            id=_string(_require(data, "id", what), f"{what}.id"),
            title=_string(_require(data, "title", what), f"{what}.title"),
            text=_string(_require(data, "text", what), f"{what}.text"),
            principles=_string_list(
                data.get("principles", []), f"{what}.principles"
            ),
            extra=_extra(data, cls._KEYS),
        )


@dataclass(frozen=True)
class PhaseSpec:
    """One phase of a playbook."""

    name: str
    turns: tuple[int, int] | None = None
    exit_when: str | None = None
    objectives: dict[str, float] = field(default_factory=dict)
    objective_metrics: dict[str, tuple[str, ...]] = field(
        default_factory=dict
    )
    policies: dict[str, Any] = field(default_factory=dict)
    coverage: dict[str, Any] = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

    _KEYS = {
        "turns",
        "exit_when",
        "next_when",
        "objectives",
        "objective_metrics",
        "policies",
        "coverage",
    }
    _NAMES = ("early", "mid", "late")

    @classmethod
    def from_data(cls, name: str, data: Any) -> "PhaseSpec":
        what = f"phase '{name}'"
        if name not in cls._NAMES:
            raise PlaybookError(
                f"{what}: phase name must be one of {', '.join(cls._NAMES)}"
            )
        data = _mapping(data, what)
        turns = data.get("turns")
        parsed_turns: tuple[int, int] | None = None
        if turns is not None:
            items = _sequence(turns, f"{what}.turns")
            if len(items) != 2:
                raise PlaybookError(f"{what}.turns must be [start, end]")
            start = _integer(items[0], f"{what}.turns[0]", minimum=0)
            end = _integer(items[1], f"{what}.turns[1]", minimum=0)
            if end < start:
                raise PlaybookError(
                    f"{what}.turns must satisfy start <= end"
                )
            parsed_turns = (start, end)
        exit_when = data.get("exit_when", data.get("next_when"))
        if (
            data.get("exit_when") is not None
            and data.get("next_when") is not None
            and data["exit_when"] != data["next_when"]
        ):
            raise PlaybookError(
                f"{what}: exit_when and next_when disagree; use one alias"
            )
        objectives = _mapping(data.get("objectives", {}), f"{what}.objectives")
        parsed_objectives: dict[str, float] = {}
        for key, value in objectives.items():
            parsed_objectives[key] = _number(
                value, f"{what}.objectives.{key}"
            )
        metrics = _mapping(
            data.get("objective_metrics", {}), f"{what}.objective_metrics"
        )
        parsed_metrics = {
            key: _string_list(value, f"{what}.objective_metrics.{key}")
            for key, value in metrics.items()
        }
        return cls(
            name=name,
            turns=parsed_turns,
            exit_when=_optional_string(exit_when, f"{what}.exit_when"),
            objectives=parsed_objectives,
            objective_metrics=parsed_metrics,
            policies=_mapping(data.get("policies", {}), f"{what}.policies"),
            coverage=_mapping(
                data.get("coverage", {}), f"{what}.coverage"
            ),
            extra=_extra(data, cls._KEYS),
        )


@dataclass
class Playbook:
    """One StrategyPlaybook."""

    id: str
    version: int
    archetype: str
    doctrine: Doctrine
    phases: dict[str, PhaseSpec]
    rules: tuple[PlaybookRule, ...]
    provenance: Provenance
    race: int | None = None
    general: bool = False
    format: str = FORMAT
    description: str = ""
    extends_profile: str | None = None
    context: dict = field(default_factory=dict)
    policies: dict = field(default_factory=dict)
    counters: tuple[CounterRule, ...] = ()
    overrides: tuple[CounterRule, ...] = ()
    tests: tuple[dict, ...] = ()
    extra: dict = field(default_factory=dict)

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.id for rule in self.rules)

    def rule(self, rule_id: str) -> PlaybookRule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    @classmethod
    def from_data(cls, data: Any, *, path: Path | None = None) -> "Playbook":
        where = str(path) if path is not None else "playbook"
        data = _mapping(data, where)
        for key in _PLAYBOOK_REQUIRED:
            _require(data, key, where)
        playbook_id = _string(data["id"], f"{where}.id")
        what = f"{where} ('{playbook_id}')"
        if any(character.isspace() for character in playbook_id):
            raise PlaybookError(
                f"{what}: playbook id must not contain spaces"
            )
        fmt = data.get("format", FORMAT)
        if fmt != FORMAT:
            raise PlaybookError(
                f"{what}: format must be '{FORMAT}', got {fmt!r}"
            )
        race = data.get("race")
        if race is not None:
            race = _integer(race, f"{what}.race", minimum=1, maximum=11)
        general = _boolean(data.get("general", False), f"{what}.general")
        if (race is not None) == general:
            raise PlaybookError(
                f"{what}: exactly one of 'race' and 'general: true' is required"
            )
        phases_data = _mapping(data["phases"], f"{what}.phases")
        if not phases_data:
            raise PlaybookError(f"{what}: phases must not be empty")
        phases = {
            name: PhaseSpec.from_data(name, value)
            for name, value in phases_data.items()
        }
        rules = tuple(
            PlaybookRule.from_data(item, f"{what}.rules[{index}]")
            for index, item in enumerate(
                _sequence(data["rules"], f"{what}.rules")
            )
        )
        counters = tuple(
            CounterRule.from_data(item, f"{what}.counters[{index}]")
            for index, item in enumerate(
                _sequence(data.get("counters", []), f"{what}.counters")
            )
        )
        overrides = tuple(
            CounterRule.from_data(item, f"{what}.overrides[{index}]")
            for index, item in enumerate(
                _sequence(data.get("overrides", []), f"{what}.overrides")
            )
        )
        tests = tuple(
            _mapping(item, f"{what}.tests[{index}]")
            for index, item in enumerate(
                _sequence(data.get("tests", []), f"{what}.tests")
            )
        )
        return cls(
            id=playbook_id,
            version=_integer(
                data["version"], f"{what}.version", minimum=1
            ),
            archetype=_enum(
                data["archetype"], f"{what}.archetype", ARCHETYPES
            ),
            doctrine=Doctrine.from_data(data["doctrine"], f"{what}.doctrine"),
            phases=phases,
            rules=rules,
            provenance=Provenance.from_data(
                data["provenance"], f"{what}.provenance"
            ),
            race=race,
            general=general,
            format=fmt,
            description=_optional_string(
                data.get("description"), f"{what}.description"
            )
            or "",
            extends_profile=_optional_string(
                data.get("extends_profile"), f"{what}.extends_profile"
            ),
            context=_mapping(data.get("context", {}), f"{what}.context"),
            policies=_mapping(
                data.get("policies", {}), f"{what}.policies"
            ),
            counters=counters,
            overrides=overrides,
            tests=tests,
            extra=_extra(data, _PLAYBOOK_KEYS),
        )


@dataclass
class PlaybookBundle:
    """A loaded corpus: playbooks plus the shared vocabularies."""

    playbooks: list[Playbook] = field(default_factory=list)
    source_registry: dict[str, SourceRef] = field(default_factory=dict)
    feature_vocabulary: dict[str, FeatureSpec] = field(default_factory=dict)
    core_features: frozenset[str] = frozenset()
    policy_vocabulary: dict[str, PolicyTarget] = field(default_factory=dict)
    action_bindings: dict[str, ActionBinding] = field(default_factory=dict)
    probe_registry: dict[str, ProbeRef] = field(default_factory=dict)
    probe_gaps: list[dict] = field(default_factory=list)
    format: str = FORMAT
    extra: dict = field(default_factory=dict)

    @property
    def rules(self) -> list[PlaybookRule]:
        return [rule for playbook in self.playbooks for rule in playbook.rules]

    @property
    def rule_count(self) -> int:
        return sum(len(playbook.rules) for playbook in self.playbooks)

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.id for rule in self.rules)

    def find_rule(self, rule_id: str) -> PlaybookRule | None:
        return next((rule for rule in self.rules if rule.id == rule_id), None)

    def features_for(self, availability: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                spec.id
                for spec in self.feature_vocabulary.values()
                if spec.availability == availability
            )
        )

    def find_playbook(self, playbook_id: str) -> Playbook | None:
        return next(
            (pb for pb in self.playbooks if pb.id == playbook_id), None
        )


def scope_rank(scope: str) -> int:
    """Ordering rank of a rule scope (schema section 9)."""
    if scope.startswith("phase:"):
        return SCOPE_RANK["phase"]
    return SCOPE_RANK.get(scope, 6)


def rule_specificity(
    rule: PlaybookRule, features: Iterable[str]
) -> int:
    """Number of comparisons in ``when`` plus one for a non-empty ``unless``."""
    score = _count_comparisons(
        parse_feature_expression(rule.when, features)
    )
    if rule.unless:
        score += 1
    return score


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def _read_document(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise PlaybookError(f"{path}: file not found")
    if not path.is_file():
        raise PlaybookError(f"{path}: not a regular file")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise PlaybookError(f"{path}: cannot read: {error}") from error
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as error:
            raise PlaybookError(
                f"{path}: YAML needs PyYAML, which is not installed; "
                "use a JSON playbook"
            ) from error
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise PlaybookError(f"{path}: invalid YAML: {error}") from error
    else:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise PlaybookError(
                f"{path}: invalid JSON at line {error.lineno}, "
                f"column {error.colno}: {error.msg}"
            ) from error
    return _mapping(data, str(path))


def _parse_feature_vocabulary(
    data: Any,
) -> tuple[dict[str, FeatureSpec], frozenset[str]]:
    data = _mapping(data, "feature_vocabulary")
    specs: dict[str, FeatureSpec] = {}
    core_ids: set[str] = set()
    if "core" in data or "extended" in data:
        groups = (
            (_mapping(data.get("core", {}), "feature_vocabulary.core"), True),
            (
                _mapping(
                    data.get("extended", {}), "feature_vocabulary.extended"
                ),
                False,
            ),
        )
    else:
        groups = ((data, False),)
    for group, is_core in groups:
        for name, entry in group.items():
            core = is_core or name in METRICS
            spec = FeatureSpec.from_data(name, entry, core=core)
            _add_unique(specs, name, spec, "feature")
            if core:
                core_ids.add(name)
    return specs, frozenset(core_ids)


def _parse_policy_vocabulary(data: Any) -> dict[str, PolicyTarget]:
    targets: dict[str, PolicyTarget] = {}
    if isinstance(data, list):
        entries = [_mapping(item, "policy target") for item in data]
    elif isinstance(data, dict):
        entries = [
            {"id": key, **(_mapping(value, f"policy target '{key}'"))}
            for key, value in data.items()
        ]
    else:
        raise PlaybookError("policy_vocabulary must be a list or an object")
    for entry in entries:
        target = PolicyTarget.from_data(entry)
        _add_unique(targets, target.id, target, "policy target")
    return targets


def _parse_action_bindings(data: Any) -> dict[str, ActionBinding]:
    data = _mapping(data, "action_bindings")
    bindings: dict[str, ActionBinding] = {}
    for action_id, value in data.items():
        binding = ActionBinding.from_data(action_id, value)
        _add_unique(bindings, action_id, binding, "action")
    return bindings


def _parse_probe_registry(data: Any) -> dict[str, ProbeRef]:
    data = _mapping(data, "probe_registry")
    probes: dict[str, ProbeRef] = {}
    for probe_id, value in data.items():
        probe = ProbeRef.from_data(probe_id, value)
        _add_unique(probes, probe_id, probe, "probe")
    return probes


def _parse_source_registry(data: Any) -> dict[str, SourceRef]:
    data = _mapping(data, "source_registry")
    sources: dict[str, SourceRef] = {}
    for source_id, value in data.items():
        source = SourceRef.from_data(source_id, value)
        _add_unique(sources, source_id, source, "source")
    return sources


def playbooks_from_data(
    data: Any, *, path: Path | None = None
) -> PlaybookBundle:
    """Parse one document (bundle or single playbook) into a bundle."""
    where = str(path) if path is not None else "document"
    data = _mapping(data, where)
    registries = {
        key: value
        for key, value in data.items()
        if key in _BUNDLE_REGISTRY_KEYS
    }
    if "playbooks" in data:
        entries = _sequence(data["playbooks"], f"{where}.playbooks")
        metadata = {
            key: value
            for key, value in data.items()
            if key not in _BUNDLE_REGISTRY_KEYS and key != "playbooks"
        }
    else:
        entries = [
            {
                key: value
                for key, value in data.items()
                if key not in _BUNDLE_REGISTRY_KEYS
            }
        ]
        metadata = {}
    if not entries:
        raise PlaybookError(f"{where}: no playbooks")
    playbooks = [
        Playbook.from_data(entry, path=path) for entry in entries
    ]
    features, core_ids = _parse_feature_vocabulary(
        registries.get("feature_vocabulary", {})
    )
    fmt = metadata.get("format", FORMAT)
    if fmt != FORMAT:
        raise PlaybookError(
            f"{where}: format must be '{FORMAT}', got {fmt!r}"
        )
    return PlaybookBundle(
        playbooks=playbooks,
        source_registry=_parse_source_registry(
            registries.get("source_registry", {})
        ),
        feature_vocabulary=features,
        core_features=core_ids,
        policy_vocabulary=_parse_policy_vocabulary(
            registries.get("policy_vocabulary", [])
        ),
        action_bindings=_parse_action_bindings(
            registries.get("action_bindings", {})
        ),
        probe_registry=_parse_probe_registry(
            registries.get("probe_registry", {})
        ),
        probe_gaps=[
            _mapping(item, f"{where}.probe_gaps[{index}]")
            for index, item in enumerate(
                _sequence(
                    registries.get("probe_gaps", []),
                    f"{where}.probe_gaps",
                )
            )
        ],
        format=fmt,
        extra=metadata,
    )


def load_playbooks(path_or_list: Any) -> PlaybookBundle:
    """Load one file or a list of files into a merged :class:`PlaybookBundle`."""
    if isinstance(path_or_list, (str, Path)):
        paths = [Path(path_or_list)]
    else:
        try:
            paths = [Path(item) for item in path_or_list]
        except TypeError as error:
            raise PlaybookError(
                "load_playbooks expects a path or a list of paths"
            ) from error
    if not paths:
        raise PlaybookError("load_playbooks needs at least one path")
    merged: PlaybookBundle | None = None
    for path in paths:
        bundle = playbooks_from_data(_read_document(path), path=path)
        if merged is None:
            merged = bundle
            continue
        _merge_bundle(merged, bundle, path)
    assert merged is not None
    return merged


def load_playbook(path: str | Path) -> Playbook:
    """Load exactly one playbook from *path* (a bundle may hold one)."""
    where = str(path)
    data = _read_document(Path(path))
    if "playbooks" in data:
        entries = _sequence(data["playbooks"], f"{where}.playbooks")
        if len(entries) != 1:
            raise PlaybookError(
                f"{where}: expected exactly one playbook, got {len(entries)}"
            )
        bundle = playbooks_from_data(data, path=Path(path))
    else:
        bundle = playbooks_from_data(data, path=Path(path))
    return bundle.playbooks[0]


def _merge_bundle(
    target: PlaybookBundle, other: PlaybookBundle, path: Path
) -> None:
    for registry_name in (
        "source_registry",
        "feature_vocabulary",
        "policy_vocabulary",
        "action_bindings",
        "probe_registry",
    ):
        target_registry = getattr(target, registry_name)
        for key, value in getattr(other, registry_name).items():
            _add_unique(target_registry, key, value, registry_name)
    target.core_features = target.core_features | other.core_features
    target.playbooks.extend(other.playbooks)
    target.probe_gaps.extend(other.probe_gaps)
    for key, value in other.extra.items():
        target.extra.setdefault(key, value)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Diagnostic:
    """One validation finding."""

    level: str
    severity: str
    message: str
    where: str = ""

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "severity": self.severity,
            "where": self.where,
            "message": self.message,
        }

    def __str__(self) -> str:
        prefix = f"{self.where}: " if self.where else ""
        return f"{self.severity.upper()} [{self.level}] {prefix}{self.message}"


@dataclass
class ValidationReport:
    """Errors and warnings of L0-L3 validation."""

    errors: list[Diagnostic] = field(default_factory=list)
    warnings: list[Diagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, level: str, message: str, where: str = "") -> None:
        self.errors.append(Diagnostic(level, "error", message, where))

    def warning(self, level: str, message: str, where: str = "") -> None:
        self.warnings.append(Diagnostic(level, "warning", message, where))

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": [item.to_dict() for item in self.errors],
            "warnings": [item.to_dict() for item in self.warnings],
        }


def _profile_ids() -> set[str]:
    ids: set[str] = set()
    if not PROFILES_DIR.is_dir():
        return ids
    for path in sorted(PROFILES_DIR.iterdir()):
        if path.suffix.lower() not in (".json", ".yaml", ".yml"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if path.suffix.lower() == ".json":
                data = json.loads(text)
            else:
                import yaml  # type: ignore

                data = yaml.safe_load(text)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            ids.add(data["id"])
    return ids


def _range_of(values: Any) -> tuple[int, int] | None:
    if not isinstance(values, str):
        return None
    match = _RANGE.fullmatch(values)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = _MINIMUM.fullmatch(values)
    if match:
        return int(match.group(1)), 10**9
    return None


def _target_declared(
    vocabulary: Mapping[str, PolicyTarget], target: str
) -> PolicyTarget | None:
    if target in vocabulary:
        return vocabulary[target]
    if "." in target:
        wildcard = target.rsplit(".", 1)[0] + ".*"
        if wildcard in vocabulary:
            return vocabulary[wildcard]
    return None


def _check_target_value(
    target: str,
    value: Any,
    vocabulary: Mapping[str, PolicyTarget],
    report: ValidationReport,
    where: str,
) -> None:
    spec = _target_declared(vocabulary, target)
    if spec is None:
        report.error("L0", f"unknown policy target '{target}'", where)
        return
    expected = _BOUND_ENUMS.get(spec.id, _BOUND_ENUMS.get(target))
    if spec.type in ("int", "percent"):
        if isinstance(value, bool) or not isinstance(value, int):
            report.error(
                "L0", f"'{target}' expects an integer, got {value!r}", where
            )
            return
        bounds = _range_of(spec.values)
        if bounds and not bounds[0] <= value <= bounds[1]:
            report.error(
                "L0",
                f"'{target}' value {value} outside {bounds[0]}..{bounds[1]}",
                where,
            )
    elif spec.type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            report.error(
                "L0", f"'{target}' expects a number, got {value!r}", where
            )
    elif spec.type == "bool":
        if not isinstance(value, bool):
            report.error(
                "L0", f"'{target}' expects a boolean, got {value!r}", where
            )
    elif spec.type == "list":
        if not isinstance(value, list):
            report.error(
                "L0", f"'{target}' expects a list, got {value!r}", where
            )
        elif spec.id == "economy.build_priority":
            for item in value:
                if item not in BUILD_ITEMS:
                    report.error(
                        "L0",
                        f"'{target}': unknown build item '{item}'",
                        where,
                    )
    elif spec.type == "enum":
        if expected is not None:
            if value not in expected:
                report.error(
                    "L0",
                    f"'{target}' value {value!r} not in {expected}",
                    where,
                )
        elif isinstance(spec.values, list) and value not in spec.values:
            report.error(
                "L0",
                f"'{target}' value {value!r} not in {spec.values}",
                where,
            )
    elif spec.type == "string":
        if not isinstance(value, str):
            report.error(
                "L0", f"'{target}' expects a string, got {value!r}", where
            )
    if spec.id == "fleet.roles.*" and target.startswith("fleet.roles."):
        role = target.split(".", 2)[2]
        if role not in FLEET_ROLES:
            report.warning(
                "L1",
                f"fleet role '{role}' is not in "
                "vgap_bot.strategy.FLEET_ROLES (not compilable)",
                where,
            )


def _check_expression(
    text: str,
    features: Iterable[str],
    report: ValidationReport,
    where: str,
    label: str,
) -> strategy.Expr | None:
    try:
        return parse_feature_expression(text, features)
    except PlaybookError as error:
        report.error("L0", f"{label}: {error}", where)
        return None


def _check_expression_sanity(
    expr: strategy.Expr | None,
    report: ValidationReport,
    where: str,
    label: str,
) -> None:
    if expr is None:
        return
    if not strategy.expression_metrics(expr):
        try:
            value = expr.evaluate({})
        except (StrategyError, TypeError):
            value = _MISSING
        if value is True:
            report.warning(
                "L3", f"{label} is always true (tautology)", where
            )
        elif value is False:
            report.warning("L3", f"{label} can never fire", where)
    constraints: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for part in _conjuncts(expr):
        parsed = _comparison(part)
        if parsed is not None:
            constraints[parsed[0]].append((parsed[1], parsed[2]))
    for metric, items in constraints.items():
        lower: tuple[Any, bool] | None = None
        upper: tuple[Any, bool] | None = None
        equal: list[Any] = []
        for op, value in items:
            if op in (">", ">="):
                candidate = (value, op == ">")
                if lower is None or candidate[0] > lower[0] or (
                    candidate[0] == lower[0] and candidate[1]
                ):
                    lower = candidate
            elif op in ("<", "<="):
                candidate = (value, op == "<")
                if upper is None or candidate[0] < upper[0] or (
                    candidate[0] == upper[0] and candidate[1]
                ):
                    upper = candidate
            elif op == "==":
                equal.append(value)
        contradiction = False
        if lower and upper:
            contradiction = lower[0] > upper[0] or (
                lower[0] == upper[0] and (lower[1] or upper[1])
            )
        if len(set(equal)) > 1:
            contradiction = True
        for value in equal:
            if lower and value < lower[0]:
                contradiction = True
            if upper and value > upper[0]:
                contradiction = True
        if contradiction:
            report.warning(
                "L3",
                f"{label} has contradictory bounds for '{metric}'",
                where,
            )


def _check_phases(
    playbook: Playbook,
    features: Iterable[str],
    vocabulary: Mapping[str, PolicyTarget],
    report: ValidationReport,
) -> None:
    where = f"{playbook.id}/phases"
    expected = 1
    saw_open = False
    phases = list(playbook.phases.values())
    for index, phase in enumerate(phases):
        if phase.turns is None:
            if saw_open:
                report.error(
                    "L1", f"phase '{phase.name}': two open-ended phases", where
                )
            saw_open = True
            if index != len(phases) - 1:
                report.error(
                    "L1",
                    f"phase '{phase.name}': an open-ended phase must be last",
                    where,
                )
        else:
            if saw_open:
                report.error(
                    "L1",
                    f"phase '{phase.name}' has turns after an open-ended "
                    "phase",
                    where,
                )
            start, end = phase.turns
            if start != expected:
                report.error(
                    "L1",
                    f"phase '{phase.name}' starts at {start}, expected "
                    f"{expected} (phases must cover the game without gaps)",
                    where,
                )
            expected = end + 1
        if phase.exit_when:
            expr = _check_expression(
                phase.exit_when,
                features,
                report,
                where,
                f"phase '{phase.name}'.exit_when",
            )
            _check_expression_sanity(
                expr, report, where, f"phase '{phase.name}'.exit_when"
            )
        for name, value in phase.objectives.items():
            if name not in OBJECTIVES:
                report.error(
                    "L1",
                    f"phase '{phase.name}': unknown objective '{name}'",
                    where,
                )
            if not 0 <= value <= 10:
                report.error(
                    "L1",
                    f"phase '{phase.name}': objective '{name}' must be "
                    f"within 0..10, got {value}",
                    where,
                )
        for name, metrics in phase.objective_metrics.items():
            if name not in phase.objectives:
                report.error(
                    "L2",
                    f"phase '{phase.name}': objective_metrics for "
                    f"undeclared objective '{name}'",
                    where,
                )
            for metric in metrics:
                if metric not in set(features) and metric not in METRICS:
                    report.error(
                        "L0",
                        f"phase '{phase.name}': objective metric "
                        f"'{metric}' is not a declared feature",
                        where,
                    )
        for domain, values in phase.policies.items():
            if not isinstance(values, dict):
                report.error(
                    "L0",
                    f"phase '{phase.name}': policies.{domain} must be an "
                    "object",
                    where,
                )
                continue
            for target, value in _iter_policy_pairs(domain, values):
                _check_target_value(
                    target, value, vocabulary, report, where
                )
        status = phase.coverage.get("status")
        if status == "stub":
            report.warning(
                "L3",
                f"phase '{phase.name}' is a stub (no rules in v0)",
                where,
            )
        elif status is not None and status not in (
            "pilot",
            "stub",
            "complete",
        ):
            report.warning(
                "L3",
                f"phase '{phase.name}': unknown coverage status "
                f"'{status}'",
                where,
            )
    if phases and not saw_open:
        report.warning(
            "L1",
            "the last phase is closed; turns beyond it have no phase",
            where,
        )


def validate_playbooks(
    bundle: PlaybookBundle,
    *,
    probe_names: Iterable[str] | None = None,
) -> ValidationReport:
    """Validate L0-L3 of every loaded playbook.

    ``probe_names`` optionally supplies the real probe registry of
    ``bots/tools/pattern_probes.py`` so an ``implemented`` probe that does
    not exist there is reported.
    """
    report = ValidationReport()
    features = set(bundle.feature_vocabulary)
    probe_names = set(probe_names) if probe_names is not None else None

    # -- vocabularies ----------------------------------------------------
    for name in sorted(features):
        spec = bundle.feature_vocabulary[name]
        if not _IDENT.fullmatch(name):
            report.error(
                "L0", f"feature '{name}' is not a valid identifier"
            )
        if name in _EXPR_KEYWORDS:
            report.error(
                "L0", f"feature '{name}' collides with an expression keyword"
            )
        if spec.extra:
            report.warning(
                "L0",
                f"feature '{name}': unknown key(s) preserved: "
                f"{', '.join(sorted(spec.extra))}",
            )
    for metric in METRICS:
        if metric not in features:
            report.warning(
                "L0",
                f"core metric '{metric}' is missing from the feature "
                "vocabulary",
            )
    for name in sorted(bundle.core_features - set(METRICS)):
        report.warning(
            "L0",
            f"core feature '{name}' is not a vgap_bot.strategy metric",
        )

    for target in bundle.policy_vocabulary.values():
        if not _TARGET_ID.fullmatch(target.id):
            report.error(
                "L0", f"policy target '{target.id}' has an invalid id"
            )
        expected = _BOUND_ENUMS.get(target.id)
        if expected is not None and isinstance(target.values, list):
            unknown = [
                value for value in target.values if value not in expected
            ]
            if unknown:
                report.error(
                    "L0",
                    f"policy target '{target.id}' declares values outside "
                    f"{expected}: {unknown}",
                )
        if target.id == "fleet.roles.*" and isinstance(target.values, list):
            unknown = [
                value for value in target.values if value not in FLEET_ROLES
            ]
            if unknown:
                report.error(
                    "L0",
                    f"policy target '{target.id}' declares unknown fleet "
                    f"roles: {unknown}",
                )

    for binding in bundle.action_bindings.values():
        where = f"action '{binding.id}'"
        if binding.kind == "mission" and binding.status == "implemented":
            constant = (
                getattr(military, binding.const, None)
                if binding.const
                else None
            )
            if not isinstance(constant, int):
                report.error(
                    "L0",
                    f"{where}: mission constant '{binding.const}' does not "
                    "exist in vgap_bot.military",
                )
            elif binding.value != constant:
                report.error(
                    "L0",
                    f"{where}: value {binding.value!r} does not match "
                    f"{binding.const}={constant}",
                )
        if binding.kind == "planner" and binding.status == "implemented":
            if not binding.planner or not binding.field:
                report.error(
                    "L0", f"{where}: planner binding needs planner and field"
                )
            elif binding.planner in ("military", "economy"):
                owner = (
                    MilitarySettings
                    if binding.planner == "military"
                    else EconomySettings
                )
                names = {item.name for item in fields(owner)}
                if binding.field not in names:
                    report.warning(
                        "L0",
                        f"{where}: {binding.planner} has no settings field "
                        f"'{binding.field}' (binding is optimistic)",
                    )
        if binding.kind == "policy" and binding.target:
            if _target_declared(bundle.policy_vocabulary, binding.target) is None:
                report.error(
                    "L0",
                    f"{where}: unknown policy target '{binding.target}'",
                )

    for probe in bundle.probe_registry.values():
        if probe.status == "implemented" and probe_names is not None:
            if probe.id not in probe_names:
                report.error(
                    "L0",
                    f"probe '{probe.id}' is marked implemented but missing "
                    "from bots/tools/pattern_probes.py",
                )

    # -- ids across the whole corpus --------------------------------------
    playbook_ids: dict[str, Playbook] = {}
    rule_index: dict[str, tuple[Playbook, PlaybookRule]] = {}
    counter_index: dict[str, tuple[Playbook, CounterRule]] = {}
    for playbook in bundle.playbooks:
        if playbook.id in playbook_ids:
            report.error(
                "L0", f"duplicate playbook id '{playbook.id}'"
            )
        playbook_ids[playbook.id] = playbook
        for rule in playbook.rules:
            if rule.id in rule_index:
                report.error(
                    "L0",
                    f"duplicate rule id '{rule.id}' "
                    f"({rule_index[rule.id][0].id} and {playbook.id})",
                )
            else:
                rule_index[rule.id] = (playbook, rule)
        for item in (*playbook.counters, *playbook.overrides):
            if item.id in counter_index:
                report.error(
                    "L0",
                    f"duplicate counter/override id '{item.id}' "
                    f"({counter_index[item.id][0].id} and {playbook.id})",
                )
            else:
                counter_index[item.id] = (playbook, item)

    profile_ids = _profile_ids()

    # -- per playbook ----------------------------------------------------
    for playbook in bundle.playbooks:
        where = f"playbook '{playbook.id}'"
        if playbook.archetype not in ARCHETYPES:
            report.error(
                "L1", f"unknown archetype '{playbook.archetype}'", where
            )
        if playbook.extends_profile and playbook.extends_profile not in (
            profile_ids
        ):
            report.error(
                "L1",
                f"extends_profile '{playbook.extends_profile}' does not "
                "exist in vgap_bot/profiles",
                where,
            )
        if playbook.extra:
            report.warning(
                "L0",
                f"unknown key(s) preserved: "
                f"{', '.join(sorted(playbook.extra))}",
                where,
            )
        for source in playbook.provenance.source_registry:
            if source not in bundle.source_registry:
                report.warning(
                    "L2",
                    f"provenance source '{source}' is not in the source "
                    "registry",
                    where,
                )
        _check_phases(playbook, features, bundle.policy_vocabulary, report)

        if not playbook.rules:
            report.warning("L2", "playbook has no rules", where)
        for rule in playbook.rules:
            rule_where = f"{playbook.id}/{rule.id}"
            if rule.extra:
                report.warning(
                    "L0",
                    f"unknown key(s) preserved: "
                    f"{', '.join(sorted(rule.extra))}",
                    rule_where,
                )
            when_expr = _check_expression(
                rule.when, features, report, rule_where, "when"
            )
            _check_expression_sanity(when_expr, report, rule_where, "when")
            if rule.unless is not None:
                unless_expr = _check_expression(
                    rule.unless, features, report, rule_where, "unless"
                )
                _check_expression_sanity(
                    unless_expr, report, rule_where, "unless"
                )
                if rule.unless == rule.when:
                    report.warning(
                        "L3",
                        "unless is identical to when (rule can never fire)",
                        rule_where,
                    )
            if rule.scope.startswith("phase:"):
                name = rule.scope.split(":", 1)[1]
                if name not in playbook.phases:
                    report.error(
                        "L1",
                        f"scope references unknown phase '{name}'",
                        rule_where,
                    )
            elif rule.scope not in SCOPE_RANK:
                report.error(
                    "L1", f"unknown scope '{rule.scope}'", rule_where
                )
            if rule.target_scope == "object" and rule.scope == "global":
                report.error(
                    "L1",
                    "target_scope 'object' needs an object rule scope, "
                    "not 'global'",
                    rule_where,
                )
            if not rule.source:
                report.error("L2", "rule has no source", rule_where)
            for source in rule.source:
                if source not in bundle.source_registry:
                    report.error(
                        "L2",
                        f"unknown source '{source}'",
                        rule_where,
                    )
            seen_targets: set[str] = set()
            for target, value in rule.then.targets().items():
                if target in seen_targets:
                    report.error(
                        "L0",
                        f"target '{target}' appears in more than one effect",
                        rule_where,
                    )
                seen_targets.add(target)
                _check_target_value(
                    target, value, bundle.policy_vocabulary, report,
                    rule_where,
                )
            for action in rule.then.actions:
                if action not in bundle.action_bindings:
                    report.error(
                        "L0", f"unknown action '{action}'", rule_where
                    )
            for probe in rule.probes:
                if probe not in bundle.probe_registry:
                    report.error(
                        "L0", f"unknown probe '{probe}'", rule_where
                    )
            for expected in rule.expected:
                if (
                    expected.probe is not None
                    and expected.probe not in bundle.probe_registry
                ):
                    report.error(
                        "L0",
                        f"expected references unknown probe "
                        f"'{expected.probe}'",
                        rule_where,
                    )
                if (
                    expected.metric is not None
                    and expected.metric not in features
                ):
                    report.error(
                        "L0",
                        f"expected references unknown metric "
                        f"'{expected.metric}'",
                        rule_where,
                    )
            if not rule.probes and not rule.no_probe_reason:
                report.error(
                    "L2",
                    "rule has no probe and no no_probe_reason",
                    rule_where,
                )
            if not rule.expected and not rule.no_probe_reason:
                report.error(
                    "L2",
                    "rule has no expected observation and no "
                    "no_probe_reason",
                    rule_where,
                )
            for objective in rule.objectives:
                if objective not in OBJECTIVES:
                    report.error(
                        "L1",
                        f"unknown objective '{objective}'",
                        rule_where,
                    )
            for other in rule.conflicts_with:
                if other not in rule_index:
                    report.error(
                        "L2",
                        f"conflicts_with unknown rule '{other}'",
                        rule_where,
                    )

        for item in (*playbook.counters, *playbook.overrides):
            item_where = f"{playbook.id}/{item.id}"
            if item.extra:
                report.warning(
                    "L0",
                    f"unknown key(s) preserved: "
                    f"{', '.join(sorted(item.extra))}",
                    item_where,
                )
            when_expr = _check_expression(
                item.when, features, report, item_where, "when"
            )
            _check_expression_sanity(when_expr, report, item_where, "when")
            if item.unless is not None:
                unless_expr = _check_expression(
                    item.unless, features, report, item_where, "unless"
                )
                _check_expression_sanity(
                    unless_expr, report, item_where, "unless"
                )
            if item.applies_to == "all":
                if item.mode != "merge":
                    report.error(
                        "L2",
                        f"mode '{item.mode}' needs applies_to rule:<id> "
                        "or phase:<name>",
                        item_where,
                    )
            elif item.applies_to.startswith("phase:"):
                name = item.applies_to.split(":", 1)[1]
                if name not in playbook.phases:
                    report.error(
                        "L2", f"unknown phase '{name}'", item_where
                    )
            elif item.applies_to.startswith("rule:"):
                rid = item.applies_to.split(":", 1)[1]
                if rid not in rule_index:
                    report.error(
                        "L2", f"unknown rule '{rid}'", item_where
                    )
            else:
                report.error(
                    "L0",
                    f"invalid applies_to '{item.applies_to}'",
                    item_where,
                )
            if item.mode == "disable" and (item.set or item.actions):
                report.warning(
                    "L2",
                    "mode 'disable' ignores set/actions",
                    item_where,
                )
            for target, value in item.targets().items():
                _check_target_value(
                    target, value, bundle.policy_vocabulary, report,
                    item_where,
                )
            for action in item.actions:
                if action not in bundle.action_bindings:
                    report.error(
                        "L0", f"unknown action '{action}'", item_where
                    )
            if not item.source:
                report.error("L2", "counter has no source", item_where)
            for source in item.source:
                if source not in bundle.source_registry:
                    report.error(
                        "L2", f"unknown source '{source}'", item_where
                    )
            if item.priority < 300:
                report.warning(
                    "L3",
                    f"counter priority {item.priority} is below the "
                    "counters range 300-399",
                    item_where,
                )
            if item.id.startswith("OV-") and item.priority < 400:
                report.warning(
                    "L3",
                    f"override priority {item.priority} is below the "
                    "overrides range 400-499",
                    item_where,
                )

    # -- cross-playbook conflict references ------------------------------
    for playbook in bundle.playbooks:
        for rule in playbook.rules:
            for other_id in rule.conflicts_with:
                entry = rule_index.get(other_id)
                if entry is None:
                    continue
                other_playbook, other = entry
                if other_playbook is not playbook:
                    report.warning(
                        "L3",
                        f"cross-playbook conflict {rule.id} <-> {other_id} "
                        f"(layering general+race is not defined yet; "
                        f"priorities {rule.priority} vs {other.priority})",
                        f"playbook '{playbook.id}'",
                    )
                elif rule.priority == other.priority:
                    report.error(
                        "L3",
                        f"explicit conflict {rule.id} <-> {other_id} has "
                        "equal priorities and no override",
                        f"playbook '{playbook.id}'",
                    )

    # -- reverse traceability -------------------------------------------
    used_actions = {
        action
        for playbook in bundle.playbooks
        for item in (*playbook.rules, *playbook.counters, *playbook.overrides)
        for action in getattr(item, "then", item).actions
    }
    unused_actions = sorted(set(bundle.action_bindings) - used_actions)
    if unused_actions:
        report.warning(
            "L2",
            f"{len(unused_actions)} action binding(s) not used by any rule: "
            f"{', '.join(unused_actions)}",
        )
    used_probes = {
        probe
        for rule in bundle.rules
        for probe in rule.probes
    } | {
        expected.probe
        for rule in bundle.rules
        for expected in rule.expected
        if expected.probe
    }
    unused_probes = sorted(set(bundle.probe_registry) - used_probes)
    if unused_probes:
        report.warning(
            "L2",
            f"{len(unused_probes)} probe(s) not used by any rule: "
            f"{', '.join(unused_probes)}",
        )
    return report


def _iter_policy_pairs(prefix: str, value: Any) -> Iterable[tuple[str, Any]]:
    """Flatten ``{domain: {key: value}}`` into ``domain.key[.sub]`` pairs."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_policy_pairs(f"{prefix}.{key}", item)
    else:
        yield prefix, value


# ---------------------------------------------------------------------------
# Deterministic fuzz check (L4)
# ---------------------------------------------------------------------------
_FUZZ_RANGES = {
    "turn": lambda rng: rng.randint(1, 120),
    "race": lambda rng: rng.randint(1, 11),
    "neighbor_race": lambda rng: rng.randint(0, 11),
    "threat_level": lambda rng: rng.randint(0, 5),
    "tech_avg": lambda rng: round(rng.uniform(1, 10), 2),
    "esb": lambda rng: rng.choice([0, 25, 50, 75, 100]),
    "ship_limit_pct": lambda rng: round(rng.random(), 3),
    "minerals_ratio": lambda rng: round(rng.random(), 3),
    "enemy_fleet_ratio": lambda rng: round(rng.uniform(0, 3), 2),
    "fleet_fuel_ratio": lambda rng: round(rng.random(), 3),
    "money": lambda rng: rng.choice([0, 100, 500, 1000, 5000, 20000]),
    "population": lambda rng: rng.choice(
        [0, 1_000, 100_000, 1_000_000, 10_000_000]
    ),
    "firepower": lambda rng: rng.randint(0, 500),
    "score": lambda rng: rng.randint(0, 5000),
    "planet_happiness": lambda rng: rng.randint(0, 100),
    "planet_climate": lambda rng: rng.randint(0, 100),
    "planet_population": lambda rng: rng.choice(
        [0, 1_000, 500_000, 1_000_000, 5_000_000]
    ),
    "planet_defense": lambda rng: rng.randint(0, 100),
    "planet_factories": lambda rng: rng.randint(0, 100),
    "planet_mines": lambda rng: rng.randint(0, 100),
    "planet_mineral_total": lambda rng: rng.randint(0, 2000),
    "planet_natives_population": lambda rng: rng.randint(0, 5000),
    "empire_factories_ratio": lambda rng: round(rng.random(), 3),
    "empire_mines_ratio": lambda rng: round(rng.random(), 3),
    "ship_cargo_capacity": lambda rng: rng.randint(0, 300),
    "ship_max_warp": lambda rng: rng.randint(1, 10),
    "base_idle_turns": lambda rng: rng.randint(0, 6),
}


def _random_feature_value(
    name: str, spec: FeatureSpec, rng: random.Random
) -> Any:
    ranged = _FUZZ_RANGES.get(name)
    if ranged is not None:
        return ranged(rng)
    if spec.type == "bool":
        return rng.random() < 0.5
    if spec.type == "float":
        return round(rng.random(), 3)
    if spec.type == "int":
        if name.endswith("_count") or name.startswith("fleet_"):
            return rng.randint(0, 6)
        if name.endswith("_pct"):
            return rng.randint(0, 100)
        return rng.randint(0, 10)
    return "value"


def _sample_metrics(
    bundle: PlaybookBundle, rng: random.Random
) -> dict[str, Any]:
    """One deterministic pseudo-world with the L4 invariants."""
    turn = rng.randint(1, 120)
    values: dict[str, Any] = {
        "turn": turn,
        "in_early": turn <= 20,
        "in_mid": 20 < turn <= 60,
        "in_late": turn > 60,
    }
    for name in bundle.features_for("global"):
        if name in values:
            continue
        values[name] = _random_feature_value(
            name, bundle.feature_vocabulary[name], rng
        )
    bases = values.get("bases")
    if isinstance(bases, int):
        values["planets_owned"] = max(
            values.get("planets_owned", 0), bases
        )
        values["has_base"] = bases >= 1
    ship_count = values.get("ship_count")
    if isinstance(ship_count, int):
        values["fleet_dry_count"] = min(
            values.get("fleet_dry_count", 0), ship_count
        )
    for availability in ("planet", "ship", "target"):
        for name in bundle.features_for(availability):
            values[name] = _random_feature_value(
                name, bundle.feature_vocabulary[name], rng
            )
    return values


def _out_of_scope(bundle: PlaybookBundle, rule: PlaybookRule) -> list[str]:
    features = set(bundle.feature_vocabulary)
    issues: list[str] = []
    for text in (rule.when, rule.unless or ""):
        for token in re.findall(
            r"[A-Za-z_][A-Za-z0-9_]*", _without_strings(text)
        ):
            if token not in features:
                continue
            availability = bundle.feature_vocabulary[token].availability
            allowed = _FEATURE_SCOPES.get(availability)
            if allowed is not None and rule.scope not in allowed:
                issues.append(
                    f"{rule.id}: feature '{token}' is {availability}-scoped "
                    f"but rule scope is '{rule.scope}'"
                )
    return issues


@dataclass
class FuzzReport:
    """Result of the deterministic L4 sample run."""

    seed: int
    samples: int
    histogram: dict[str, int] = field(default_factory=dict)
    conflicts: list[dict] = field(default_factory=list)
    unbound_actions: list[str] = field(default_factory=list)
    actions_without_rule: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    fired_but_no_effect: list[str] = field(default_factory=list)
    always_fired: list[str] = field(default_factory=list)
    never_fired: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return not (
            self.conflicts
            or self.unbound_actions
            or self.out_of_scope
            or self.fired_but_no_effect
        )

    def to_dict(self) -> dict:
        return {
            "seed": self.seed,
            "samples": self.samples,
            "accepted": self.accepted,
            "rules": {
                "fired": len(self.histogram),
                "never_fired": list(self.never_fired),
                "always_fired": list(self.always_fired),
            },
            "conflicts": list(self.conflicts),
            "unbound_actions": list(self.unbound_actions),
            "actions_without_rule": list(self.actions_without_rule),
            "out_of_scope": list(self.out_of_scope),
            "fired_but_no_effect": list(self.fired_but_no_effect),
            "histogram": dict(self.histogram),
        }


def fuzz_playbooks(
    bundle: PlaybookBundle, *, seed: int = 20261215, samples: int = 200
) -> FuzzReport:
    """Run the L4 structural fuzz check; the same seed gives the same report."""
    if samples < 1:
        raise PlaybookError("samples must be >= 1")
    rng = random.Random(seed)
    features = set(bundle.feature_vocabulary)
    parsed: dict[str, tuple[strategy.Expr | None, strategy.Expr | None]] = {}
    for rule in bundle.rules:
        try:
            when = parse_feature_expression(rule.when, features)
        except PlaybookError:
            when = None
        unless = None
        if rule.unless:
            try:
                unless = parse_feature_expression(rule.unless, features)
            except PlaybookError:
                unless = None
        parsed[rule.id] = (when, unless)

    specificities = {
        rule.id: _count_comparisons(parsed[rule.id][0])
        + (1 if parsed[rule.id][1] is not None else 0)
        for rule in bundle.rules
    }

    histogram: dict[str, int] = {rule.id: 0 for rule in bundle.rules}
    conflicts: dict[tuple[str, str, str], dict] = {}
    fired_without_effect: set[str] = set()
    for sample in range(samples):
        metrics = _sample_metrics(bundle, rng)
        fired: list[PlaybookRule] = []
        for rule in bundle.rules:
            when, unless = parsed[rule.id]
            if when is None:
                continue
            try:
                active = bool(when.evaluate(metrics))
                if active and unless is not None:
                    active = not bool(unless.evaluate(metrics))
            except StrategyError:
                continue
            if not active:
                continue
            histogram[rule.id] += 1
            fired.append(rule)
            if not (
                rule.then.set
                or rule.then.add
                or rule.then.append
                or rule.then.remove
                or rule.then.actions
            ):
                fired_without_effect.add(rule.id)
        groups: dict[
            tuple[str, str, tuple[int, int, int]],
            list[tuple[PlaybookRule, Any]],
        ] = defaultdict(list)
        for rule in fired:
            key = (
                rule.priority,
                scope_rank(rule.scope),
                specificities[rule.id],
            )
            for target, value in rule.then.set.items():
                # Object-scoped effects land in per-object maps at runtime,
                # so a global rule and an object rule never collide here.
                groups[(target, rule.target_scope, key)].append(
                    (rule, value)
                )
        for (target, target_scope, key), entries in sorted(groups.items()):
            if len(entries) < 2:
                continue
            if len({repr(value) for _, value in entries}) < 2:
                continue
            first, second = entries[0], entries[1]
            ids = sorted((first[0].id, second[0].id))
            record_key = (ids[0], ids[1], target, target_scope)
            record = conflicts.setdefault(
                record_key,
                {
                    "rules": ids,
                    "target": target,
                    "target_scope": target_scope,
                    "values": [first[1], second[1]],
                    "priority": key[0],
                    "scope_rank": key[1],
                    "specificity": key[2],
                    "samples": 0,
                    "first_sample": sample + 1,
                },
            )
            record["samples"] += 1
        fired_ids = {rule.id for rule in fired}
        for rule in fired:
            for other_id in rule.conflicts_with:
                other = bundle.find_rule(other_id)
                if (
                    other is not None
                    and other_id in fired_ids
                    and rule.priority == other.priority
                    and rule.id < other.id
                ):
                    key = (rule.id, other.id, "<explicit>")
                    record = conflicts.setdefault(
                        key,
                        {
                            "rules": [rule.id, other.id],
                            "target": "<explicit>",
                            "values": [],
                            "priority": rule.priority,
                            "samples": 0,
                            "first_sample": sample + 1,
                        },
                    )
                    record["samples"] += 1

    used_actions = {
        action
        for rule in bundle.rules
        for action in rule.then.actions
    } | {
        action
        for playbook in bundle.playbooks
        for item in (*playbook.counters, *playbook.overrides)
        for action in item.actions
    }
    report = FuzzReport(
        seed=seed,
        samples=samples,
        histogram=histogram,
        conflicts=[
            conflicts[key] for key in sorted(conflicts)
        ],
        unbound_actions=sorted(used_actions - set(bundle.action_bindings)),
        actions_without_rule=sorted(
            set(bundle.action_bindings) - used_actions
        ),
        out_of_scope=[
            issue
            for playbook in bundle.playbooks
            for rule in playbook.rules
            for issue in _out_of_scope(bundle, rule)
        ],
        fired_but_no_effect=sorted(fired_without_effect),
        always_fired=sorted(
            rule_id
            for rule_id, count in histogram.items()
            if samples > 0 and count == samples
        ),
        never_fired=sorted(
            rule_id for rule_id, count in histogram.items() if count == 0
        ),
    )
    return report


# ---------------------------------------------------------------------------
# Compiler: playbook -> StrategyProfile
# ---------------------------------------------------------------------------
@dataclass
class CompiledPlaybook:
    """A compiled profile plus what could not be compiled."""

    playbook_id: str
    profile: StrategyProfile
    compiled: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    base_profile_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "playbook": self.playbook_id,
            "base_profile": self.base_profile_id,
            "compiled": list(self.compiled),
            "planned": list(self.planned),
            "warnings": list(self.warnings),
            "profile": _profile_to_dict(self.profile),
        }


def _profile_to_dict(profile: StrategyProfile) -> dict:
    def economy(value: EconomyPolicy) -> dict:
        return {
            "tax_policy": value.tax_policy,
            "build_priority": list(value.build_priority),
            "colonize": value.colonize,
        }

    def fleet(value: FleetPolicy) -> dict:
        return {"roles": dict(value.roles), "doctrine": value.doctrine}

    def diplomacy(value: DiplomacyPolicy) -> dict:
        return {"stance": value.stance}

    return {
        "id": profile.id,
        "version": profile.version,
        "race": profile.race,
        "archetype": profile.archetype,
        "description": profile.description,
        "phases": {
            name: {
                "turns": list(phase.turns) if phase.turns else None,
                "objectives": dict(phase.objectives),
                "economy": economy(phase.economy),
                "fleet": fleet(phase.fleet),
                "diplomacy": diplomacy(phase.diplomacy),
                "next_when": phase.next_when,
            }
            for name, phase in profile.phases.items()
        },
        "counters": [
            {
                "when": counter.when,
                "objectives": dict(counter.objectives),
                "economy": economy(counter.economy),
                "fleet": fleet(counter.fleet),
                "diplomacy": diplomacy(counter.diplomacy),
                "tech_bias": counter.tech_bias,
            }
            for counter in profile.counters
        ],
    }


def _load_base_profile(profile_id: str | None) -> StrategyProfile | None:
    if not profile_id or not PROFILES_DIR.is_dir():
        return None
    for path in sorted(PROFILES_DIR.iterdir()):
        if path.suffix.lower() not in (".json", ".yaml", ".yml"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if path.suffix.lower() == ".json":
                data = json.loads(text)
            else:
                import yaml  # type: ignore

                data = yaml.safe_load(text)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("id") == profile_id:
            return strategy.profile_from_data(data, path)
    return None


def _core_only(expr: str) -> bool:
    for token in re.findall(
        r"[A-Za-z_][A-Za-z0-9_]*", _without_strings(expr)
    ):
        if token in _EXPR_KEYWORDS:
            continue
        if token not in METRICS:
            return False
    return True


def _apply_target(
    target: str,
    value: Any,
    economy: EconomyPolicy,
    fleet: FleetPolicy,
    diplomacy: DiplomacyPolicy,
    *,
    allow_tech_bias: bool,
) -> tuple[bool, str | None]:
    """Apply one target to profile policies; returns (mapped, tech_bias)."""
    if target == "economy.tax_policy":
        economy.tax_policy = value
        return True, None
    if target == "economy.build_priority":
        if not isinstance(value, list):
            return False, None
        economy.build_priority = tuple(value)
        return True, None
    if target in ("economy.colonize", "expansion.mode"):
        economy.colonize = value
        return True, None
    if target == "fleet.doctrine":
        fleet.doctrine = value
        return True, None
    if target.startswith("fleet.roles."):
        role = target.split(".", 2)[2]
        if role not in FLEET_ROLES or isinstance(value, bool):
            return False, None
        if not isinstance(value, int):
            return False, None
        fleet.roles[role] = value
        return True, None
    if target == "diplomacy.stance":
        diplomacy.stance = value
        return True, None
    if target == "tech.bias" and allow_tech_bias:
        return True, value
    return False, None


def _apply_policy_pairs(
    domain: str,
    values: Any,
    economy: EconomyPolicy,
    fleet: FleetPolicy,
    diplomacy: DiplomacyPolicy,
    *,
    planned: list[str],
    source: str,
    allow_tech_bias: bool,
) -> None:
    if not isinstance(values, dict):
        return
    for target, value in _iter_policy_pairs(domain, values):
        mapped, _ = _apply_target(
            target,
            value,
            economy,
            fleet,
            diplomacy,
            allow_tech_bias=allow_tech_bias,
        )
        if not mapped:
            planned.append(f"{source}: {target} (no StrategyProfile field)")


def _rule_counter(
    rule: PlaybookRule,
    planned: list[str],
) -> tuple[int, Counter] | None:
    if rule.target_scope == "object":
        planned.append(
            f"rule {rule.id}: object-scoped targets (no StrategyProfile "
            "field; kept for the RuleEngine)"
        )
        return None
    economy = EconomyPolicy()
    fleet = FleetPolicy()
    diplomacy = DiplomacyPolicy()
    tech_bias: str | None = None
    mapped = 0
    for target, value in rule.then.set.items():
        applied, bias = _apply_target(
            target,
            value,
            economy,
            fleet,
            diplomacy,
            allow_tech_bias=True,
        )
        if applied:
            mapped += 1
            if bias is not None:
                tech_bias = bias
        else:
            planned.append(
                f"rule {rule.id}: {target} (no StrategyProfile field)"
            )
    for action in rule.then.actions:
        planned.append(
            f"rule {rule.id}: action {action} (planner action, not a "
            "profile field)"
        )
    if not mapped:
        return None
    if rule.for_turns or rule.cooldown:
        planned.append(
            f"rule {rule.id}: for_turns/cooldown (RuleEngine state, not "
            "representable in StrategyProfile)"
        )
        return None
    if not _core_only(rule.when) or (
        rule.unless and not _core_only(rule.unless)
    ):
        planned.append(
            f"rule {rule.id}: when/unless use features outside "
            "vgap_bot.strategy.METRICS"
        )
        return None
    when = rule.when
    if rule.unless:
        when = f"({rule.when}) and not ({rule.unless})"
    try:
        when_expr = parse_expression(when)
    except StrategyError as error:
        planned.append(f"rule {rule.id}: cannot parse when: {error}")
        return None
    return rule.priority, Counter(
        when=when,
        when_expr=when_expr,
        economy=economy,
        fleet=fleet,
        diplomacy=diplomacy,
        tech_bias=tech_bias,
    )


def _counter_rule_counter(
    item: CounterRule,
    planned: list[str],
) -> tuple[int, Counter] | None:
    if item.applies_to != "all" or item.mode != "merge":
        planned.append(
            f"counter {item.id}: applies_to '{item.applies_to}' / mode "
            f"'{item.mode}' (StrategyProfile has no addressed counters)"
        )
        return None
    economy = EconomyPolicy()
    fleet = FleetPolicy()
    diplomacy = DiplomacyPolicy()
    tech_bias: str | None = None
    mapped = 0
    for target, value in item.set.items():
        applied, bias = _apply_target(
            target,
            value,
            economy,
            fleet,
            diplomacy,
            allow_tech_bias=True,
        )
        if applied:
            mapped += 1
            if bias is not None:
                tech_bias = bias
        else:
            planned.append(
                f"counter {item.id}: {target} (no StrategyProfile field)"
            )
    for action in item.actions:
        planned.append(
            f"counter {item.id}: action {action} (planner action, not a "
            "profile field)"
        )
    if not mapped:
        return None
    if not _core_only(item.when) or (
        item.unless and not _core_only(item.unless)
    ):
        planned.append(
            f"counter {item.id}: when/unless use features outside "
            "vgap_bot.strategy.METRICS"
        )
        return None
    when = item.when
    if item.unless:
        when = f"({item.when}) and not ({item.unless})"
    try:
        when_expr = parse_expression(when)
    except StrategyError as error:
        planned.append(f"counter {item.id}: cannot parse when: {error}")
        return None
    return item.priority, Counter(
        when=when,
        when_expr=when_expr,
        economy=economy,
        fleet=fleet,
        diplomacy=diplomacy,
        tech_bias=tech_bias,
    )


def compile_playbook(
    playbook: Playbook, *, race: int | None = None
) -> CompiledPlaybook:
    """Compile *playbook* into a :class:`StrategyProfile`.

    Only effects the current profile can express are compiled: phase
    objectives/turns/next_when, the economy/fleet/diplomacy policy fields and
    counters (or rules) whose condition uses core metrics only.  Everything
    else is listed in ``planned``.  A general playbook needs an explicit
    *race* because ``StrategyProfile`` is always race-bound.
    """
    if playbook.general and race is None:
        raise PlaybookError(
            f"playbook '{playbook.id}' is general; pass race= to compile it"
        )
    if race is not None and not 1 <= race <= 11:
        raise PlaybookError(f"race must be within 1..11, got {race}")
    effective_race = playbook.race if playbook.race is not None else race
    assert effective_race is not None
    planned: list[str] = []
    warnings: list[str] = []
    compiled: list[str] = []

    base = _load_base_profile(playbook.extends_profile)
    if playbook.extends_profile and base is None:
        warnings.append(
            f"extends_profile '{playbook.extends_profile}' not found; "
            "compiling from the playbook alone"
        )

    names = list(playbook.phases)
    if base is not None:
        for name in base.phases:
            if name not in names:
                names.append(name)
    phases: dict[str, Phase] = {}
    for name in names:
        source = playbook.phases.get(name)
        base_phase = base.phases.get(name) if base is not None else None
        phase = Phase(name=name)
        if base_phase is not None:
            phase.turns = base_phase.turns
            phase.objectives = dict(base_phase.objectives)
            phase.economy = replace(base_phase.economy)
            phase.fleet = FleetPolicy(
                roles=dict(base_phase.fleet.roles),
                doctrine=base_phase.fleet.doctrine,
            )
            phase.diplomacy = replace(base_phase.diplomacy)
            phase.next_when = base_phase.next_when
        if source is not None:
            if source.turns is not None:
                phase.turns = source.turns
            phase.objectives.update(source.objectives)
            for domain in (
                "economy",
                "fleet",
                "expansion",
                "defense",
                "logistics",
                "diplomacy",
            ):
                _apply_policy_pairs(
                    domain,
                    playbook.policies.get(domain, {}),
                    phase.economy,
                    phase.fleet,
                    phase.diplomacy,
                    planned=planned,
                    source=f"phase {name} default",
                    allow_tech_bias=False,
                )
                _apply_policy_pairs(
                    domain,
                    source.policies.get(domain, {}),
                    phase.economy,
                    phase.fleet,
                    phase.diplomacy,
                    planned=planned,
                    source=f"phase {name}",
                    allow_tech_bias=False,
                )
            if source.exit_when:
                if _core_only(source.exit_when):
                    phase.next_when = source.exit_when
                else:
                    warnings.append(
                        f"phase {name}: exit_when uses extended features; "
                        f"kept {phase.next_when!r} instead"
                    )
        if phase.next_when:
            try:
                phase.next_when_expr = parse_expression(phase.next_when)
            except StrategyError as error:
                warnings.append(
                    f"phase {name}: next_when {phase.next_when!r} is not "
                    f"usable by StrategyProfile: {error}"
                )
                phase.next_when = None
                phase.next_when_expr = None
        phases[name] = phase

    counters: list[tuple[int, str, Counter]] = []
    if base is not None:
        counters.extend(
            (0, f"base-{index}", counter)
            for index, counter in enumerate(base.counters)
        )
    for rule in playbook.rules:
        result = _rule_counter(rule, planned)
        if result is not None:
            priority, counter = result
            counters.append((priority, rule.id, counter))
            compiled.append(rule.id)
    for item in playbook.counters:
        result = _counter_rule_counter(item, planned)
        if result is not None:
            priority, counter = result
            counters.append((priority, item.id, counter))
            compiled.append(item.id)
    for item in playbook.overrides:
        planned.append(
            f"override {item.id}: StrategyProfile has no override layer"
        )
    counters.sort(key=lambda entry: (entry[0], entry[1]))

    profile = StrategyProfile(
        id=playbook.id,
        version=playbook.version,
        race=effective_race,
        archetype=playbook.archetype,
        description=playbook.description,
        phases=phases,
        counters=[counter for _, _, counter in counters],
    )
    try:
        profile.validate()
    except StrategyError as error:
        raise PlaybookError(
            f"playbook '{playbook.id}' does not compile to a valid "
            f"StrategyProfile: {error}"
        ) from error
    return CompiledPlaybook(
        playbook_id=playbook.id,
        profile=profile,
        compiled=compiled,
        planned=planned,
        warnings=warnings,
        base_profile_id=playbook.extends_profile,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_report(
    report: ValidationReport,
    *,
    bundle: PlaybookBundle,
    fuzz: FuzzReport | None,
    as_json: bool,
) -> None:
    payload = {
        "playbooks": len(bundle.playbooks),
        "rules": bundle.rule_count,
        "validation": report.to_dict(),
    }
    if fuzz is not None:
        payload["fuzz"] = fuzz.to_dict()
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    print(
        f"{len(bundle.playbooks)} playbook(s), {bundle.rule_count} rule(s), "
        f"{len(bundle.feature_vocabulary)} feature(s), "
        f"{len(bundle.policy_vocabulary)} policy target(s), "
        f"{len(bundle.action_bindings)} action(s), "
        f"{len(bundle.probe_registry)} probe(s)"
    )
    summary = (
        f"{len(report.errors)} error(s), {len(report.warnings)} warning(s)"
    )
    print(("OK: " if report.ok else "FAILED: ") + summary)
    for diagnostic in report.errors:
        print(diagnostic)
    for diagnostic in report.warnings:
        print(diagnostic)
    if fuzz is not None:
        print(
            f"fuzz seed={fuzz.seed} samples={fuzz.samples}: "
            f"{len(fuzz.histogram)} rule(s) fired, "
            f"{len(fuzz.never_fired)} never fired, "
            f"{len(fuzz.always_fired)} always fired, "
            f"{len(fuzz.conflicts)} conflict(s), "
            f"{len(fuzz.unbound_actions)} unbound action(s), "
            f"{len(fuzz.out_of_scope)} out-of-scope feature(s)"
        )


def _command_validate(args: argparse.Namespace) -> int:
    try:
        bundle = load_playbooks(args.paths)
    except PlaybookError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    report = validate_playbooks(bundle)
    fuzz = (
        fuzz_playbooks(bundle, seed=args.seed, samples=args.samples)
        if args.fuzz
        else None
    )
    _print_report(report, bundle=bundle, fuzz=fuzz, as_json=args.as_json)
    if not report.ok:
        return 2
    if args.strict and report.warnings:
        return 2
    return 0


def _command_compile(args: argparse.Namespace) -> int:
    try:
        bundle = load_playbooks(args.path)
    except PlaybookError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    playbook = bundle.find_playbook(args.playbook_id)
    if playbook is None:
        print(
            f"error: playbook '{args.playbook_id}' not found",
            file=sys.stderr,
        )
        return 2
    try:
        compiled = compile_playbook(playbook, race=args.race)
    except PlaybookError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(compiled.to_dict(), indent=2, ensure_ascii=False))
        return 0
    profile = compiled.profile
    print(
        f"compiled {compiled.playbook_id} -> profile '{profile.id}' "
        f"(race {profile.race}, {len(profile.phases)} phase(s), "
        f"{len(profile.counters)} counter(s))"
    )
    if compiled.base_profile_id:
        print(f"base profile: {compiled.base_profile_id}")
    print(f"compiled rules/counters: {len(compiled.compiled)}")
    print(f"planned effects: {len(compiled.planned)}")
    for warning in compiled.warnings:
        print(f"WARNING: {warning}")
    for planned in compiled.planned:
        print(f"  planned: {planned}")
    return 0


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vgap_bot.playbook",
        description="Load, validate and compile StrategyPlaybook files.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser(
        "validate", help="validate one or more playbook files"
    )
    validate.add_argument("paths", nargs="+")
    validate.add_argument(
        "--fuzz", action="store_true", help="also run the L4 fuzz check"
    )
    validate.add_argument("--seed", type=int, default=20261215)
    validate.add_argument("--samples", type=int, default=200)
    validate.add_argument(
        "--strict", action="store_true", help="warnings also exit with 2"
    )
    validate.add_argument(
        "--json", action="store_true", dest="as_json", help="JSON output"
    )
    validate.set_defaults(handler=_command_validate)

    compile_parser = subparsers.add_parser(
        "compile", help="compile one playbook into a StrategyProfile"
    )
    compile_parser.add_argument("path")
    compile_parser.add_argument("--playbook-id", required=True)
    compile_parser.add_argument(
        "--race", type=int, default=None, help="race for a general playbook"
    )
    compile_parser.add_argument(
        "--json", action="store_true", dest="as_json", help="JSON output"
    )
    compile_parser.set_defaults(handler=_command_compile)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    return args.handler(args)


__all__ = [
    "ACTION_KINDS",
    "ActionBinding",
    "COUNTER_MODES",
    "CompiledPlaybook",
    "CounterRule",
    "Diagnostic",
    "Doctrine",
    "EXPECTED_OPS",
    "Expected",
    "FEATURE_AVAILABILITY",
    "FEATURE_SOURCES",
    "FEATURE_TYPES",
    "FORMAT",
    "FeatureSpec",
    "FuzzReport",
    "IMPLEMENTATION_STATUS",
    "POLICY_TYPES",
    "Playbook",
    "PlaybookBundle",
    "PlaybookError",
    "PlaybookRule",
    "PolicyTarget",
    "ProbeRef",
    "Provenance",
    "RULE_KINDS",
    "RuleProvenance",
    "RuleThen",
    "SCOPE_RANK",
    "SourceRef",
    "STATUSES",
    "TARGET_SCOPES",
    "ValidationReport",
    "compile_playbook",
    "fuzz_playbooks",
    "load_playbook",
    "load_playbooks",
    "main",
    "parse_feature_expression",
    "playbooks_from_data",
    "rule_specificity",
    "scope_rank",
    "validate_playbooks",
]


if __name__ == "__main__":
    raise SystemExit(main())
