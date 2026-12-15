"""RuleEngine v0: which playbook rules fire and what they would emit.

This is the pure evaluation layer between the playbook data
(:mod:`vgap_bot.playbook`) and the future shadow/enforce gate.  It reads a
turn context (via :class:`vgap_bot.playbook_features.FeatureProvider`), walks
the general and race playbooks that apply, and returns a structured trace:

* fired rules with ``emitted_by``, effects, policy targets, actions,
  expected observations, probes and sources;
* counters and overrides that were applied, ignored or skipped;
* the merged policy targets with every contribution and the losing ones;
* conflicts (equal-priority collisions, explicit ``conflicts_with``);
* unresolved features and rules skipped by phase/for_turns/cooldown;
* planned or unsupported effects (policy targets and actions whose binding
  is not implemented yet).

It never touches the world or a ship.  Applying the result is the job of a
later gate; this module only computes and traces.

State book
----------
``for_turns`` and ``cooldown`` need memory between turns.  The engine takes a
:class:`RuleEngineState` (one record per ``rule@object``) and updates it in
place; it can be saved/loaded as JSON next to the result file::

    state = RuleEngineState.load(path)
    result = RuleEngine(playbook_bundle).step(context, state)
    state.save()

Semantics of the gates (documented because the schema only names them):

* ``for_turns`` is hysteresis: the condition must hold N consecutive turns
  before the rule activates; once active it stays active while the condition
  holds (effects are recomputed every turn).
* ``cooldown`` applies to *reactivation*: after the rule was active, it must
  stay inactive for N turns (``turn - last_active > cooldown``) before it can
  activate again.  A continuously active rule is not interrupted.
* Re-running the same turn with the same state is idempotent: streaks do not
  grow twice and ``fired_count`` is not incremented again.

Layering of general + race
-------------------------
All applicable playbooks are merged into one pool and ordered by the schema
key ``(priority, scope_rank, specificity, id)``.  A general rule and a race
rule therefore compete by priority, not by file order.  The documented pair
``PB-FED-ECO-003 <-> PB-GEN-ECO-001`` is reported as a *resolved* explicit
conflict (300 vs 130, Federation wins) even though v0 they set different
targets; an explicit conflict without a priority difference is reported as
unresolved (the id is still the deterministic tie-break).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import strategy
from .playbook import (
    CounterRule,
    Playbook,
    PlaybookBundle,
    PlaybookError,
    PlaybookRule,
    load_playbooks,
    parse_feature_expression,
    rule_specificity,
    scope_rank,
)
from .playbook_features import (
    CORE_FEATURES,
    FeatureContext,
    FeatureObject,
    FeatureProvider,
)

STATE_VERSION = 1

#: Default state book name next to the result file (player number appended).
STATE_NAME = ".mp_player-playbook-state.json"

#: Scopes evaluated once for the whole empire (no object iteration).
GLOBAL_SCOPES = frozenset({"global", "race", "diplomacy", "fleet"})

_UNSET = object()


class RuleEngineError(ValueError):
    """A rule or its expression cannot be evaluated."""


# ---------------------------------------------------------------------------
# Type helpers
# ---------------------------------------------------------------------------
def _jsonable(value: Any) -> Any:
    """JSON-safe copy with deterministic mapping order."""
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_jsonable(item) for item in value), key=repr)
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _jsonable(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    return value


def _comparison_count(expr: strategy.Expr | None) -> int:
    """Number of comparisons in *expr* (same score as the schema)."""
    if expr is None:
        return 0
    if isinstance(expr, strategy.Compare):
        return (
            1
            + _comparison_count(expr.left)
            + _comparison_count(expr.right)
        )
    if isinstance(expr, (strategy.And, strategy.Or)):
        return _comparison_count(expr.left) + _comparison_count(expr.right)
    if isinstance(expr, (strategy.Not, strategy.Truthy)):
        return _comparison_count(expr.value)
    if isinstance(expr, strategy.ListExpr):
        return sum(_comparison_count(item) for item in expr.items)
    return 0


def _effect_maps(source: Any) -> dict[str, Any]:
    """Normalise a rule/counter into ``set/add/append/remove/actions``."""
    then = getattr(source, "then", None)
    holder = then if then is not None else source
    return {
        "set": dict(holder.set),
        "add": dict(holder.add),
        "append": dict(holder.append),
        "remove": dict(holder.remove),
        "actions": list(holder.actions),
    }


def _target_spec(vocabulary: Mapping[str, Any], target: str):
    if target in vocabulary:
        return vocabulary[target]
    if "." in target:
        wildcard = target.rsplit(".", 1)[0] + ".*"
        return vocabulary.get(wildcard)
    return None


def _loser_reason(winner: dict, loser: dict) -> str:
    if winner["priority"] != loser["priority"]:
        return "priority"
    if winner["scope_rank"] != loser["scope_rank"]:
        return "scope"
    if winner["specificity"] != loser["specificity"]:
        return "specificity"
    return "id"


# ---------------------------------------------------------------------------
# State book
# ---------------------------------------------------------------------------
@dataclass
class RuleStateRecord:
    """Cross-turn memory of one ``rule@object`` pair."""

    streak: int = 0
    active: bool = False
    last_active: int | None = None
    fired_count: int = 0

    def to_json(self) -> dict:
        return {
            "streak": self.streak,
            "active": self.active,
            "last_active": self.last_active,
            "fired_count": self.fired_count,
        }

    @classmethod
    def from_json(cls, data: Any) -> "RuleStateRecord":
        if not isinstance(data, dict):
            return cls()
        try:
            streak = max(0, int(data.get("streak", 0)))
            last_active = data.get("last_active")
            last_active = (
                int(last_active) if last_active is not None else None
            )
            fired_count = max(0, int(data.get("fired_count", 0)))
        except (TypeError, ValueError):
            return cls()
        return cls(
            streak=streak,
            active=bool(data.get("active", False)),
            last_active=last_active,
            fired_count=fired_count,
        )


@dataclass
class RuleEngineState:
    """State book of the RuleEngine (one record per ``rule@object``)."""

    version: int = STATE_VERSION
    turn: int = 0
    phase: str = ""
    rules: dict[str, RuleStateRecord] = field(default_factory=dict)
    path: Path | None = field(default=None, repr=False)

    def reset(self) -> None:
        self.turn = 0
        self.phase = ""
        self.rules.clear()

    def record(self, key: str) -> RuleStateRecord:
        return self.rules.get(key) or RuleStateRecord()

    def to_json(self) -> dict:
        return {
            "version": self.version,
            "turn": self.turn,
            "phase": self.phase,
            "rules": {
                key: self.rules[key].to_json() for key in sorted(self.rules)
            },
        }

    @classmethod
    def from_json(
        cls, data: Any, *, path: Path | None = None
    ) -> "RuleEngineState":
        if not isinstance(data, dict):
            return cls(path=path)
        try:
            turn = max(0, int(data.get("turn", 0)))
        except (TypeError, ValueError):
            turn = 0
        rules_data = data.get("rules")
        rules: dict[str, RuleStateRecord] = {}
        if isinstance(rules_data, dict):
            for key, value in rules_data.items():
                if isinstance(key, str):
                    rules[key] = RuleStateRecord.from_json(value)
        phase = data.get("phase")
        return cls(
            turn=turn,
            phase=phase if isinstance(phase, str) else "",
            rules=rules,
            path=path,
        )

    @classmethod
    def load(cls, path: str | Path | None) -> "RuleEngineState":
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


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------
@dataclass
class RuleEngineResult:
    """Everything one :meth:`RuleEngine.step` computed."""

    turn: int = 0
    race: int | None = None
    phase: str = ""
    playbooks: list[str] = field(default_factory=list)
    fired: list[dict] = field(default_factory=list)
    counters: list[dict] = field(default_factory=list)
    overrides: list[dict] = field(default_factory=list)
    disabled: list[dict] = field(default_factory=list)
    replaced: list[dict] = field(default_factory=list)
    targets: dict[str, dict] = field(default_factory=dict)
    object_targets: dict[str, dict[str, dict]] = field(default_factory=dict)
    conflicts: list[dict] = field(default_factory=list)
    unresolved: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    planned: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    state: dict = field(default_factory=dict)

    @property
    def fired_ids(self) -> list[str]:
        return sorted({entry["rule_id"] for entry in self.fired})

    def policy(self) -> dict[str, Any]:
        """Winning value of every target (``None`` when removed)."""
        return {
            name: record.get("value")
            for name, record in self.targets.items()
            if not record.get("removed")
        }

    def object_policy(
        self, object_key: str | None = None
    ) -> dict[str, Any]:
        """Winning values of the per-object targets.

        Without *object_key* the whole map ``{object: {target: value}}`` is
        returned; with it only that object's ``{target: value}``.  Removed
        targets are omitted, exactly like :meth:`policy`.
        """
        if object_key is None:
            return {
                key: {
                    name: record.get("value")
                    for name, record in records.items()
                    if not record.get("removed")
                }
                for key, records in self.object_targets.items()
            }
        records = self.object_targets.get(object_key, {})
        return {
            name: record.get("value")
            for name, record in records.items()
            if not record.get("removed")
        }

    @property
    def object_policies(self) -> dict[str, dict[str, Any]]:
        """``object_policy()`` as a property: object -> target -> value."""
        return self.object_policy()

    def to_dict(self) -> dict:
        return {
            "turn": self.turn,
            "race": self.race,
            "phase": self.phase,
            "playbooks": list(self.playbooks),
            "fired": list(self.fired),
            "counters": list(self.counters),
            "overrides": list(self.overrides),
            "disabled": list(self.disabled),
            "replaced": list(self.replaced),
            "targets": {
                name: self.targets[name] for name in sorted(self.targets)
            },
            "object_targets": {
                key: {
                    name: self.object_targets[key][name]
                    for name in sorted(self.object_targets[key])
                }
                for key in sorted(self.object_targets)
            },
            "policy": self.policy(),
            "object_policy": self.object_policies,
            "conflicts": list(self.conflicts),
            "unresolved": list(self.unresolved),
            "skipped": list(self.skipped),
            "planned": list(self.planned),
            "actions": list(self.actions),
            "trace": list(self.trace),
            "notes": list(self.notes),
            "state": dict(self.state),
        }


@dataclass
class _TargetValue:
    """Merged value of one policy target while rules are applied."""

    value: Any = _UNSET
    contributions: list[dict] = field(default_factory=list)
    losers: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class RuleEngine:
    """Evaluate a :class:`PlaybookBundle` against one turn context."""

    def __init__(
        self,
        bundle: PlaybookBundle | Playbook | Iterable[Playbook],
    ):
        self.bundle = _as_bundle(bundle)
        self.features = frozenset(self.bundle.feature_vocabulary) | CORE_FEATURES
        self._expressions: dict[
            tuple[str, str], strategy.Expr | PlaybookError
        ] = {}
        self._specificity: dict[str, int] = {}

    # -- expressions -----------------------------------------------------
    def _parse(self, owner: str, text: str) -> strategy.Expr:
        key = (owner, text)
        if key not in self._expressions:
            try:
                self._expressions[key] = parse_feature_expression(
                    text, self.features
                )
            except PlaybookError as error:
                self._expressions[key] = error
        value = self._expressions[key]
        if isinstance(value, PlaybookError):
            raise value
        return value

    def _rule_specificity(self, rule: PlaybookRule) -> int:
        if rule.id not in self._specificity:
            self._specificity[rule.id] = rule_specificity(
                rule, self.features
            )
        return self._specificity[rule.id]

    def _modifier_specificity(self, item: CounterRule) -> int:
        score = _comparison_count(self._parse(item.id, item.when))
        if item.unless:
            score += 1
        return score

    # -- playbook selection ---------------------------------------------
    def applicable_playbooks(
        self, race: int | None
    ) -> tuple[list[Playbook], list[str]]:
        """General playbooks plus the race playbook of *race*."""
        notes: list[str] = []
        selected = [
            playbook
            for playbook in self.bundle.playbooks
            if playbook.general
            or (race is not None and playbook.race == race)
        ]
        if race is None:
            notes.append(
                "race is unknown: only general playbooks are evaluated"
            )
        elif not any(
            playbook.race == race for playbook in self.bundle.playbooks
        ):
            notes.append(
                f"no playbook for race {race}: only general playbooks are "
                "evaluated"
            )
        return selected, notes

    # -- state helpers ---------------------------------------------------
    @staticmethod
    def _advance(
        previous: RuleStateRecord,
        *,
        candidate: bool,
        for_turns: int,
        cooldown: int,
        turn: int,
        same_turn: bool,
    ) -> tuple[RuleStateRecord, str | None, bool]:
        """Next record, a gate reason, and whether the rule activated."""
        if not candidate:
            return (
                RuleStateRecord(
                    streak=0,
                    active=False,
                    last_active=previous.last_active,
                    fired_count=previous.fired_count,
                ),
                None,
                False,
            )
        streak = (
            max(1, previous.streak)
            if same_turn
            else previous.streak + 1
        )
        streak = min(streak, for_turns)
        if streak < for_turns:
            return (
                RuleStateRecord(
                    streak=streak,
                    active=False,
                    last_active=previous.last_active,
                    fired_count=previous.fired_count,
                ),
                "for_turns",
                False,
            )
        if previous.active:
            return (
                RuleStateRecord(
                    streak=streak,
                    active=True,
                    last_active=turn,
                    fired_count=previous.fired_count,
                ),
                None,
                False,
            )
        if (
            previous.last_active is not None
            and turn - previous.last_active <= cooldown
        ):
            return (
                RuleStateRecord(
                    streak=streak,
                    active=False,
                    last_active=previous.last_active,
                    fired_count=previous.fired_count,
                ),
                "cooldown",
                False,
            )
        return (
            RuleStateRecord(
                streak=streak,
                active=True,
                last_active=turn,
                fired_count=previous.fired_count + 1,
            ),
            None,
            True,
        )

    @staticmethod
    def _deactivate(
        state: RuleEngineState, key: str
    ) -> None:
        previous = state.rules.get(key)
        if previous is None:
            return
        if previous.streak or previous.active:
            state.rules[key] = RuleStateRecord(
                streak=0,
                active=False,
                last_active=previous.last_active,
                fired_count=previous.fired_count,
            )

    # -- main entry point ------------------------------------------------
    def step(
        self,
        context: FeatureProvider | FeatureContext | None = None,
        state: RuleEngineState | None = None,
    ) -> RuleEngineResult:
        """Evaluate one turn; *state* is updated in place."""
        if isinstance(context, FeatureProvider):
            provider = context
        else:
            provider = FeatureProvider(self.bundle, context)
        state = state if state is not None else RuleEngineState()
        turn = provider.turn
        if state.turn > turn:
            state.reset()
        same_turn = state.turn == turn and turn > 0
        race = provider.race
        phase = provider.phase_name
        playbooks, notes = self.applicable_playbooks(race)
        result = RuleEngineResult(
            turn=turn,
            race=race,
            phase=phase,
            playbooks=[playbook.id for playbook in playbooks],
            notes=notes,
        )
        evaluated: set[str] = set()
        trace: dict[str, dict] = {}
        entries: list[dict] = []

        # -- base rules --------------------------------------------------
        for playbook in playbooks:
            for rule in playbook.rules:
                summary = trace.setdefault(
                    rule.id,
                    {
                        "rule": rule.id,
                        "playbook": playbook.id,
                        "scope": rule.scope,
                        "objects": 0,
                        "matched": 0,
                        "fired": 0,
                        "unresolved": 0,
                        "disabled": False,
                        "replaced": False,
                    },
                )
                if rule.scope.startswith("phase:"):
                    wanted = rule.scope.split(":", 1)[1]
                    if wanted != phase:
                        result.skipped.append(
                            {
                                "rule": rule.id,
                                "reason": "phase",
                                "detail": (
                                    f"rule phase {wanted!r}, active "
                                    f"phase {phase or '<none>'!r}"
                                ),
                            }
                        )
                        continue
                if (
                    rule.scope in GLOBAL_SCOPES
                    or rule.scope.startswith("phase:")
                ):
                    objects: list[FeatureObject | None] = [None]
                else:
                    objects = list(provider.objects(rule.scope))
                if not objects:
                    result.skipped.append(
                        {
                            "rule": rule.id,
                            "reason": "no-objects",
                            "detail": f"no {rule.scope} objects in context",
                        }
                    )
                    continue
                for obj in objects:
                    summary["objects"] += 1
                    object_key = obj.key if obj is not None else ""
                    key = (
                        f"{rule.id}@{object_key}"
                        if object_key
                        else rule.id
                    )
                    evaluated.add(key)
                    object_dict = obj.to_dict() if obj is not None else None
                    try:
                        when_expr = self._parse(rule.id, rule.when)
                    except PlaybookError as error:
                        result.unresolved.append(
                            {
                                "kind": "rule",
                                "rule": rule.id,
                                "object": object_dict,
                                "features": {"<expression>": str(error)},
                            }
                        )
                        summary["unresolved"] += 1
                        self._deactivate(state, key)
                        continue
                    value, missing = provider.evaluate(when_expr, obj)
                    if missing:
                        result.unresolved.append(
                            {
                                "kind": "rule",
                                "rule": rule.id,
                                "object": object_dict,
                                "features": dict(missing),
                            }
                        )
                        summary["unresolved"] += 1
                        self._deactivate(state, key)
                        continue
                    if not value:
                        self._deactivate(state, key)
                        continue
                    if rule.unless:
                        try:
                            unless_expr = self._parse(
                                rule.id + ":unless", rule.unless
                            )
                        except PlaybookError as error:
                            result.unresolved.append(
                                {
                                    "kind": "rule",
                                    "rule": rule.id,
                                    "object": object_dict,
                                    "features": {
                                        "<unless>": str(error)
                                    },
                                }
                            )
                            summary["unresolved"] += 1
                            self._deactivate(state, key)
                            continue
                        unless_value, unless_missing = provider.evaluate(
                            unless_expr, obj
                        )
                        if unless_missing:
                            result.unresolved.append(
                                {
                                    "kind": "rule",
                                    "rule": rule.id,
                                    "object": object_dict,
                                    "features": dict(unless_missing),
                                }
                            )
                            summary["unresolved"] += 1
                            self._deactivate(state, key)
                            continue
                        if unless_value:
                            self._deactivate(state, key)
                            continue
                    summary["matched"] += 1
                    previous = state.record(key)
                    for_turns = max(1, rule.for_turns or 1)
                    cooldown = max(0, rule.cooldown or 0)
                    record, gate, _activated = self._advance(
                        previous,
                        candidate=True,
                        for_turns=for_turns,
                        cooldown=cooldown,
                        turn=turn,
                        same_turn=same_turn,
                    )
                    state.rules[key] = record
                    if gate is not None:
                        result.skipped.append(
                            {
                                "rule": rule.id,
                                "object": object_dict,
                                "reason": gate,
                                "detail": (
                                    f"streak {record.streak}/{for_turns}"
                                    if gate == "for_turns"
                                    else (
                                        f"last active at turn "
                                        f"{record.last_active}, cooldown "
                                        f"{cooldown}"
                                    )
                                ),
                            }
                        )
                        continue
                    summary["fired"] += 1
                    entries.append(
                        {
                            "rule": rule,
                            "playbook": playbook,
                            "object": obj,
                            "object_dict": object_dict,
                            "object_key": object_key,
                            "state_key": key,
                            "streak": record.streak,
                            "for_turns": for_turns,
                            "cooldown": cooldown,
                            "fired_count": record.fired_count,
                        }
                    )
        # Rules that were not evaluated this turn (phase/race changed) lose
        # their streak but keep the cooldown history.
        for key in list(state.rules):
            if key in evaluated:
                continue
            record = state.rules[key]
            if record.streak or record.active:
                state.rules[key] = RuleStateRecord(
                    streak=0,
                    active=False,
                    last_active=record.last_active,
                    fired_count=record.fired_count,
                )

        # -- counters and overrides -------------------------------------
        modifiers = self._evaluate_modifiers(provider, playbooks, result)
        plan = self._plan_modifiers(modifiers, entries, phase, result)

        # -- emissions ---------------------------------------------------
        emissions = self._emissions(entries, plan, result, modifiers)
        emissions.sort(key=self._emission_key)
        self._merge(emissions, result)

        # -- explicit conflicts ------------------------------------------
        self._explicit_conflicts(entries, result)

        result.trace = [trace[key] for key in sorted(trace)]
        state.turn = turn
        state.phase = phase
        result.state = state.to_json()
        return result

    # -- modifiers (counters/overrides) ---------------------------------
    def _evaluate_modifiers(
        self,
        provider: FeatureProvider,
        playbooks: list[Playbook],
        result: RuleEngineResult,
    ) -> list[dict]:
        items: list[tuple[str, Playbook, CounterRule]] = []
        for playbook in playbooks:
            for counter in playbook.counters:
                items.append(("counter", playbook, counter))
            for override in playbook.overrides:
                items.append(("override", playbook, override))
        items.sort(key=lambda entry: (entry[2].priority, entry[2].id))
        active: list[dict] = []
        for kind, playbook, item in items:
            try:
                when_expr = self._parse(item.id, item.when)
            except PlaybookError as error:
                result.unresolved.append(
                    {
                        "kind": kind,
                        "rule": item.id,
                        "object": None,
                        "features": {"<expression>": str(error)},
                    }
                )
                continue
            value, missing = provider.evaluate(when_expr)
            if missing:
                result.unresolved.append(
                    {
                        "kind": kind,
                        "rule": item.id,
                        "object": None,
                        "features": dict(missing),
                    }
                )
                continue
            if not value:
                continue
            if item.unless:
                try:
                    unless_expr = self._parse(
                        item.id + ":unless", item.unless
                    )
                except PlaybookError as error:
                    result.unresolved.append(
                        {
                            "kind": kind,
                            "rule": item.id,
                            "object": None,
                            "features": {"<unless>": str(error)},
                        }
                    )
                    continue
                unless_value, unless_missing = provider.evaluate(unless_expr)
                if unless_missing:
                    result.unresolved.append(
                        {
                            "kind": kind,
                            "rule": item.id,
                            "object": None,
                            "features": dict(unless_missing),
                        }
                    )
                    continue
                if unless_value:
                    continue
            active.append(
                {
                    "kind": kind,
                    "playbook": playbook,
                    "item": item,
                    "specificity": self._modifier_specificity(item),
                }
            )
        return active

    def _plan_modifiers(
        self,
        modifiers: list[dict],
        entries: list[dict],
        phase: str,
        result: RuleEngineResult,
    ) -> dict:
        active_rules = {entry["rule"].id for entry in entries}
        rules: dict[str, dict] = {}
        phase_plan = {
            "disabled": False,
            "replace": None,
            "merge": [],
        }
        counters: list[dict] = []
        for modifier in modifiers:
            kind = modifier["kind"]
            playbook = modifier["playbook"]
            item = modifier["item"]
            record = {
                "id": item.id,
                "kind": kind,
                "playbook": playbook.id,
                "priority": item.priority,
                "applies_to": item.applies_to,
                "mode": item.mode,
                "when": item.when,
                "unless": item.unless,
                "effect": _effect_maps(item),
                "source": list(item.source),
                "status": "applied",
            }
            if item.applies_to == "all":
                counters.append(record)
                continue
            if item.applies_to.startswith("phase:"):
                name = item.applies_to.split(":", 1)[1]
                if name != phase:
                    record["status"] = "phase-inactive"
                    record["reason"] = (
                        f"phase {name!r} is not active ({phase or '<none>'!r})"
                    )
                elif item.mode == "disable":
                    phase_plan["disabled"] = True
                    phase_plan["replace"] = None
                    phase_plan["merge"].clear()
                elif item.mode == "replace":
                    phase_plan["disabled"] = False
                    phase_plan["replace"] = modifier
                    phase_plan["merge"].clear()
                else:
                    if not phase_plan["disabled"]:
                        phase_plan["merge"].append(modifier)
                result.overrides.append(record)
                continue
            if not item.applies_to.startswith("rule:"):
                record["status"] = "invalid"
                record["reason"] = (
                    f"applies_to {item.applies_to!r} is neither "
                    "'all', 'phase:<name>' nor 'rule:<id>'"
                )
                result.overrides.append(record)
                continue
            rule_id = item.applies_to.split(":", 1)[1]
            if rule_id not in active_rules:
                record["status"] = "target-inactive"
                record["reason"] = f"rule {rule_id} did not fire this turn"
                result.overrides.append(record)
                continue
            plan = rules.setdefault(
                rule_id,
                {
                    "disabled": False,
                    "disabled_by": None,
                    "replace": None,
                    "merge": [],
                },
            )
            if item.mode == "disable":
                plan["disabled"] = True
                plan["disabled_by"] = item.id
                plan["replace"] = None
                plan["merge"].clear()
            elif item.mode == "replace":
                plan["disabled"] = False
                plan["disabled_by"] = None
                plan["replace"] = modifier
                plan["merge"].clear()
            else:
                if plan["disabled"]:
                    record["status"] = "ignored"
                    record["reason"] = "target is disabled by a higher rule"
                else:
                    plan["merge"].append(modifier)
            result.overrides.append(record)
        result.counters = counters
        return {"rules": rules, "phase": phase_plan}

    # -- emission ordering ----------------------------------------------
    @staticmethod
    def _emission_key(emission: dict) -> tuple:
        return (
            emission["priority"],
            emission["scope_rank"],
            emission["specificity"],
            emission["id"],
            emission["object_key"],
            emission["sequence"],
        )

    def _emissions(
        self,
        entries: list[dict],
        plan: dict,
        result: RuleEngineResult,
        modifiers: list[dict],
    ) -> list[dict]:
        emissions: list[dict] = []
        sequence = 0
        entries.sort(
            key=lambda entry: (
                entry["rule"].priority,
                scope_rank(entry["rule"].scope),
                self._rule_specificity(entry["rule"]),
                entry["rule"].id,
                entry["object_key"],
            )
        )
        groups: dict[str, list[dict]] = {}
        order: list[str] = []
        for entry in entries:
            rule_id = entry["rule"].id
            if rule_id not in groups:
                groups[rule_id] = []
                order.append(rule_id)
            groups[rule_id].append(entry)
        rule_plan = plan["rules"]
        for rule_id in order:
            group = groups[rule_id]
            rule = group[0]["rule"]
            playbook = group[0]["playbook"]
            target_plan = rule_plan.get(rule_id, {})
            if target_plan.get("disabled"):
                result.disabled.append(
                    {
                        "rule": rule_id,
                        "playbook": playbook.id,
                        "objects": [
                            entry["object_dict"] for entry in group
                        ],
                        "by": target_plan.get("disabled_by") or rule_id,
                    }
                )
                continue
            replace = target_plan.get("replace")
            object_keys = [
                entry["object_key"] for entry in group if entry["object_key"]
            ]
            if replace is not None:
                item = replace["item"]
                emissions.append(
                    self._modifier_emission(
                        replace,
                        sequence,
                        scope_rank=scope_rank(rule.scope),
                        target_rule=rule_id,
                        object_keys=object_keys,
                    )
                )
                sequence += 1
                result.replaced.append(
                    {
                        "rule": rule_id,
                        "playbook": playbook.id,
                        "objects": [
                            entry["object_dict"] for entry in group
                        ],
                        "by": item.id,
                        "mode": item.mode,
                    }
                )
            else:
                for entry in group:
                    emissions.append(
                        {
                            "id": entry["rule"].id,
                            "kind": "rule",
                            "playbook": entry["playbook"].id,
                            "effects": _effect_maps(entry["rule"]),
                            "priority": entry["rule"].priority,
                            "scope_rank": scope_rank(entry["rule"].scope),
                            "specificity": self._rule_specificity(
                                entry["rule"]
                            ),
                            "object_key": entry["object_key"],
                            "object": entry["object_dict"],
                            "chain": [
                                f"playbook:{entry['playbook'].id}",
                                f"rule:{entry['rule'].id}",
                            ],
                            "target_rule": None,
                            "sequence": sequence,
                            "entry": entry,
                        }
                    )
                    sequence += 1
            for merge in target_plan.get("merge", []):
                emissions.append(
                    self._modifier_emission(
                        merge,
                        sequence,
                        scope_rank=scope_rank(rule.scope),
                        target_rule=rule_id,
                        object_keys=object_keys,
                    )
                )
                sequence += 1

        for counter in result.counters:
            modifier = next(
                (
                    item
                    for item in modifiers
                    if item["item"].id == counter["id"]
                ),
                None,
            )
            if modifier is not None:
                emissions.append(
                    self._modifier_emission(
                        modifier, sequence, scope_rank=0
                    )
                )
                sequence += 1

        phase_plan = plan["phase"]
        if phase_plan.get("replace") is not None:
            modifier = phase_plan["replace"]
            emissions = [
                emission
                for emission in emissions
                if not (
                    emission["kind"] == "rule"
                    and emission["entry"]["rule"].scope
                    == f"phase:{modifier['item'].applies_to.split(':', 1)[1]}"
                )
            ]
            emissions.append(
                self._modifier_emission(modifier, sequence, scope_rank=2)
            )
            sequence += 1
        for merge in phase_plan.get("merge", []):
            emissions.append(
                self._modifier_emission(merge, sequence, scope_rank=2)
            )
            sequence += 1
        return emissions

    def _modifier_emission(
        self,
        modifier: dict,
        sequence: int,
        *,
        scope_rank: int,
        target_rule: str | None = None,
        object_keys: list[str] | None = None,
    ) -> dict:
        item = modifier["item"]
        chain = [
            f"playbook:{modifier['playbook'].id}",
            f"{modifier['kind']}:{item.id}",
        ]
        if target_rule:
            chain.insert(1, f"rule:{target_rule}")
        return {
            "id": item.id,
            "kind": modifier["kind"],
            "playbook": modifier["playbook"].id,
            "effects": _effect_maps(item),
            "priority": item.priority,
            "scope_rank": scope_rank,
            "specificity": modifier["specificity"],
            "object_key": "",
            "object_keys": list(object_keys or ()),
            "object": None,
            "chain": chain,
            "target_rule": target_rule,
            "sequence": sequence,
            "entry": None,
        }

    # -- effect merging --------------------------------------------------
    def _merge(
        self, emissions: list[dict], result: RuleEngineResult
    ) -> None:
        targets: dict[str, _TargetValue] = {}
        object_targets: dict[str, dict[str, _TargetValue]] = {}
        conflicts: dict[tuple, dict] = {}
        # Object keys a rule fired on this turn: a merge/replace override of
        # that rule applies to the same objects, not to the empire.
        rule_objects: dict[str, list[str]] = {}
        for emission in emissions:
            entry = emission.get("entry")
            if entry is None:
                continue
            keys = rule_objects.setdefault(entry["rule"].id, [])
            object_key = self._emission_object_key(emission, result)
            if object_key not in keys:
                keys.append(object_key)
        for emission in emissions:
            buckets = self._target_buckets(emission, result, rule_objects)
            for kind in ("set", "add", "append", "remove"):
                for target, value in emission["effects"][kind].items():
                    for bucket in buckets:
                        if bucket is None:
                            self._apply(
                                targets,
                                conflicts,
                                emission,
                                kind,
                                target,
                                value,
                            )
                        else:
                            self._apply(
                                object_targets.setdefault(bucket, {}),
                                conflicts,
                                emission,
                                kind,
                                target,
                                value,
                                object_key=bucket,
                            )
            for action in emission["effects"]["actions"]:
                self._record_action(result, emission, action)
        for target in sorted(targets):
            record = self._target_record(target, targets[target])
            result.targets[target] = record
            self._record_planned_policy(result, target, record)
        for object_key in sorted(object_targets):
            records: dict[str, dict] = {}
            result.object_targets[object_key] = records
            for target in sorted(object_targets[object_key]):
                record = self._target_record(
                    target, object_targets[object_key][target]
                )
                records[target] = record
                self._record_planned_policy(
                    result, target, record, object_key=object_key
                )
        result.conflicts.extend(
            conflicts[key] for key in sorted(conflicts, key=repr)
        )
        # Fired entries: one per effective base rule/object.
        for emission in emissions:
            entry = emission.get("entry")
            if entry is None:
                continue
            rule: PlaybookRule = entry["rule"]
            playbook: Playbook = entry["playbook"]
            result.fired.append(
                self._fired_entry(emission, entry, rule, playbook)
            )

    @staticmethod
    def _emission_object_key(
        emission: dict, result: RuleEngineResult
    ) -> str:
        """Stable object key of an emission (``kind:id`` or ``empire:N``)."""
        key = emission.get("object_key")
        if key:
            return str(key)
        obj = emission.get("object")
        if isinstance(obj, dict) and obj.get("kind"):
            return f"{obj['kind']}:{obj.get('id')}"
        race = result.race if result.race is not None else 0
        return f"empire:{race}"

    def _target_buckets(
        self,
        emission: dict,
        result: RuleEngineResult,
        rule_objects: dict[str, list[str]],
    ) -> tuple[str | None, ...]:
        """Where an emission's effects go: ``(None,)`` means global targets.

        ``target_scope: object`` rules (and merge/replace overrides addressed
        at them) are keyed by the object they fired on; everything else keeps
        the single global map.  A rule with an object target but a scope that
        is evaluated once (fleet/race/diplomacy/phase) uses the empire key.
        """
        rule = None
        entry = emission.get("entry")
        if entry is not None:
            rule = entry["rule"]
        elif emission.get("target_rule"):
            try:
                rule = self._rule_by_id(emission["target_rule"])
            except RuleEngineError:
                rule = None
        if rule is None or rule.target_scope != "object":
            return (None,)
        key = emission.get("object_key")
        if key:
            return (str(key),)
        objects = (
            list(emission.get("object_keys") or ())
            or rule_objects.get(rule.id)
            or []
        )
        if len(objects) > 1:
            return tuple(objects)
        if objects:
            return (objects[0],)
        return (self._emission_object_key(emission, result),)

    def _target_record(self, target: str, merged: _TargetValue) -> dict:
        spec = _target_spec(self.bundle.policy_vocabulary, target)
        contributions = merged.contributions
        last_set = max(
            (
                index
                for index, item in enumerate(contributions)
                if item["kind"] == "set"
            ),
            default=0,
        )
        chain: list[str] = []
        for item in contributions[last_set:]:
            if item["rule"] not in chain:
                chain.append(item["rule"])
        return {
            "value": (
                None if merged.value is _UNSET else _jsonable(merged.value)
            ),
            "removed": merged.value is _UNSET,
            "emitted_by": chain,
            "winner": contributions[-1]["rule"] if contributions else None,
            "status": spec.status if spec is not None else "unsupported",
            "bound_to": spec.bound_to if spec is not None else None,
            "domain": (
                spec.domain if spec is not None else target.split(".", 1)[0]
            ),
            "contributions": contributions,
            "losers": merged.losers,
        }

    @staticmethod
    def _record_planned_policy(
        result: RuleEngineResult,
        target: str,
        record: dict,
        *,
        object_key: str | None = None,
    ) -> None:
        if record["status"] == "implemented":
            return
        item = {
            "kind": "policy",
            "target": target,
            "value": record["value"],
            "status": record["status"],
            "emitted_by": list(record["emitted_by"]),
        }
        if object_key is not None:
            item["object"] = object_key
        result.planned.append(item)

    def _apply(
        self,
        targets: dict[str, _TargetValue],
        conflicts: dict[tuple, dict],
        emission: dict,
        kind: str,
        target: str,
        value: Any,
        *,
        object_key: str | None = None,
    ) -> None:
        current = targets.setdefault(target, _TargetValue())
        contribution = {
            "rule": emission["id"],
            "emitted_by": list(emission["chain"]),
            "kind": kind,
            "value": _jsonable(value),
            "priority": emission["priority"],
            "scope_rank": emission["scope_rank"],
            "specificity": emission["specificity"],
            "object": emission["object"],
        }
        if object_key is not None:
            contribution["object_key"] = object_key
        current.contributions.append(contribution)
        if kind == "set":
            if current.value is not _UNSET and current.value != value:
                previous = next(
                    (
                        item
                        for item in reversed(current.contributions[:-1])
                        if item["kind"] == "set"
                    ),
                    None,
                )
                if previous is not None:
                    current.losers.append(
                        {
                            "rule": previous["rule"],
                            "target": target,
                            "value": previous["value"],
                            "reason": _loser_reason(
                                contribution, previous
                            ),
                            "winner": contribution["rule"],
                        }
                    )
                    if (
                        previous["priority"],
                        previous["scope_rank"],
                        previous["specificity"],
                    ) == (
                        contribution["priority"],
                        contribution["scope_rank"],
                        contribution["specificity"],
                    ):
                        rules = sorted(
                            (previous["rule"], contribution["rule"])
                        )
                        key = ("equal", target, tuple(rules), object_key)
                        conflict = {
                            "kind": "equal-key",
                            "target": target,
                            "rules": rules,
                            "values": [
                                previous["value"],
                                contribution["value"],
                            ],
                            "priority": contribution["priority"],
                            "scope_rank": contribution["scope_rank"],
                            "specificity": contribution["specificity"],
                            "resolved_by": "id",
                            "winner": contribution["rule"],
                        }
                        if object_key is not None:
                            conflict["object"] = object_key
                        conflicts.setdefault(key, conflict)
            current.value = value
        elif kind == "add":
            if current.value is _UNSET:
                current.value = value
            elif (
                isinstance(current.value, (int, float))
                and not isinstance(current.value, bool)
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                current.value = current.value + value
            else:
                self._type_conflict(
                    conflicts, target, contribution, current, object_key
                )
        elif kind == "append":
            items = value if isinstance(value, list) else [value]
            if current.value is _UNSET:
                current.value = []
            if isinstance(current.value, list):
                for item in items:
                    if item not in current.value:
                        current.value.append(item)
            else:
                self._type_conflict(
                    conflicts, target, contribution, current, object_key
                )
        elif kind == "remove":
            items = value if isinstance(value, list) else [value]
            if current.value is _UNSET:
                return
            if isinstance(current.value, list):
                current.value = [
                    item for item in current.value if item not in items
                ]
            elif current.value in items:
                current.value = _UNSET

    @staticmethod
    def _type_conflict(
        conflicts: dict[tuple, dict],
        target: str,
        contribution: dict,
        current: _TargetValue,
        object_key: str | None = None,
    ) -> None:
        key = ("type", target, contribution["rule"], object_key)
        record = {
            "kind": "type",
            "target": target,
            "rules": [contribution["rule"]],
            "values": [current.value, contribution["value"]],
            "resolved_by": None,
            "winner": None,
            "note": (
                f"{contribution['kind']} cannot be applied to "
                f"{type(current.value).__name__}"
            ),
        }
        if object_key is not None:
            record["object"] = object_key
        conflicts.setdefault(key, record)

    def _record_action(
        self, result: RuleEngineResult, emission: dict, action: str
    ) -> None:
        binding = self.bundle.action_bindings.get(action)
        status = binding.status if binding is not None else "unbound"
        record = {
            "action": action,
            "rule": emission["id"],
            "emitted_by": list(emission["chain"]),
            "binding_kind": binding.kind if binding is not None else None,
            "status": status,
            "planned": status != "implemented",
            "planner": binding.planner if binding is not None else None,
            "field": binding.field if binding is not None else None,
        }
        result.actions.append(record)
        if record["planned"]:
            result.planned.append(
                {
                    "kind": "action",
                    "action": action,
                    "status": status,
                    "emitted_by": list(emission["chain"]),
                }
            )

    def _fired_entry(
        self,
        emission: dict,
        entry: dict,
        rule: PlaybookRule,
        playbook: Playbook,
    ) -> dict:
        targets = []
        for target, value in rule.then.targets().items():
            spec = _target_spec(self.bundle.policy_vocabulary, target)
            targets.append(
                {
                    "id": target,
                    "value": _jsonable(value),
                    "status": spec.status if spec is not None else "unsupported",
                    "bound_to": spec.bound_to if spec is not None else None,
                }
            )
        actions = []
        for action in rule.then.actions:
            binding = self.bundle.action_bindings.get(action)
            actions.append(
                {
                    "id": action,
                    "kind": binding.kind if binding is not None else None,
                    "status": (
                        binding.status if binding is not None else "unbound"
                    ),
                    "planned": (
                        binding is None or binding.status != "implemented"
                    ),
                }
            )
        return {
            "rule_id": rule.id,
            "playbook": playbook.id,
            "object": entry["object_dict"],
            "emitted_by": list(emission["chain"]),
            "priority": rule.priority,
            "scope": rule.scope,
            "target_scope": rule.target_scope,
            "scope_rank": scope_rank(rule.scope),
            "specificity": self._rule_specificity(rule),
            "when": rule.when,
            "unless": rule.unless,
            "effect": _effect_maps(rule.then),
            "policy_targets": targets,
            "actions": actions,
            "expected": [
                {
                    "probe": item.probe,
                    "metric": item.metric,
                    "op": item.op,
                    "value": _jsonable(item.value),
                    "within_turns": (
                        list(item.within_turns)
                        if item.within_turns is not None
                        else None
                    ),
                }
                for item in rule.expected
            ],
            "probes": list(rule.probes),
            "source": list(rule.source),
            "streak": entry["streak"],
            "for_turns": entry["for_turns"],
            "cooldown": entry["cooldown"],
            "fired_count": entry["fired_count"],
        }

    # -- explicit conflicts ---------------------------------------------
    def _explicit_conflicts(
        self, entries: list[dict], result: RuleEngineResult
    ) -> None:
        keys: dict[str, tuple] = {}
        for entry in entries:
            rule = entry["rule"]
            key = (
                rule.priority,
                scope_rank(rule.scope),
                self._rule_specificity(rule),
                rule.id,
                entry["object_key"],
            )
            if rule.id not in keys or key < keys[rule.id]:
                keys[rule.id] = key
        active = set(keys)
        disabled = {item["rule"] for item in result.disabled}
        replaced = {item["rule"] for item in result.replaced}
        seen: set[tuple[str, str]] = set()
        for entry in entries:
            rule = entry["rule"]
            for other_id in rule.conflicts_with:
                if other_id == rule.id:
                    continue
                pair = tuple(sorted((rule.id, other_id)))
                if pair in seen or other_id not in active:
                    continue
                seen.add(pair)
                other_key = keys[other_id]
                # Ascending order: the greater key is applied later and wins.
                winner = (
                    rule.id if keys[rule.id] >= other_key else other_id
                )
                if rule.priority != self._rule_by_id(other_id).priority:
                    resolved_by: str | None = "priority"
                elif rule.id in disabled or rule.id in replaced:
                    resolved_by = "override"
                elif other_id in disabled or other_id in replaced:
                    resolved_by = "override"
                else:
                    resolved_by = None
                both_targets = sorted(
                    set(rule.then.targets())
                    & set(self._rule_by_id(other_id).then.targets())
                )
                result.conflicts.append(
                    {
                        "kind": "declared",
                        "rules": list(pair),
                        "targets": both_targets,
                        "resolved_by": resolved_by,
                        "winner": winner,
                        "priority": {
                            rule.id: rule.priority,
                            other_id: self._rule_by_id(other_id).priority,
                        },
                        "note": (
                            "cross-playbook conflict"
                            if self._playbook_of(rule.id)
                            != self._playbook_of(other_id)
                            else "same-playbook conflict"
                        ),
                    }
                )

    def _rule_by_id(self, rule_id: str) -> PlaybookRule:
        for playbook in self.bundle.playbooks:
            for rule in playbook.rules:
                if rule.id == rule_id:
                    return rule
        raise RuleEngineError(f"unknown rule '{rule_id}'")

    def _playbook_of(self, rule_id: str) -> str:
        for playbook in self.bundle.playbooks:
            if any(rule.id == rule_id for rule in playbook.rules):
                return playbook.id
        return ""


# ---------------------------------------------------------------------------
# Convenience
# ---------------------------------------------------------------------------
def _as_bundle(
    source: PlaybookBundle | Playbook | Iterable[Playbook],
) -> PlaybookBundle:
    """Accept a bundle, one playbook or a list of playbooks.

    A bare playbook carries no shared vocabularies, so only the core metrics
    are known to its expressions; load a bundle when the rules use extended
    features or policy targets.
    """
    if isinstance(source, PlaybookBundle):
        return source
    if isinstance(source, Playbook):
        return PlaybookBundle(playbooks=[source])
    if isinstance(source, (list, tuple)):
        playbooks = list(source)
        if all(isinstance(item, Playbook) for item in playbooks):
            return PlaybookBundle(playbooks=playbooks)
    raise RuleEngineError(
        "RuleEngine expects a PlaybookBundle, a Playbook or a list of "
        f"Playbooks, got {type(source).__name__}"
    )


def run_playbooks(
    bundle: PlaybookBundle | Playbook | Iterable[Playbook],
    context: FeatureContext | None = None,
    state: RuleEngineState | None = None,
) -> RuleEngineResult:
    """One-shot :meth:`RuleEngine.step` for callers that keep no engine."""
    return RuleEngine(bundle).step(context, state)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_feature_overrides(items: Iterable[str]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for item in items:
        if "=" not in item:
            raise RuleEngineError(
                f"--feature expects NAME=VALUE, got {item!r}"
            )
        name, raw = item.split("=", 1)
        name = name.strip()
        if not name:
            raise RuleEngineError(f"--feature has an empty name: {item!r}")
        try:
            values[name] = json.loads(raw)
        except json.JSONDecodeError:
            values[name] = raw
    return values


def _context_from_args(args: argparse.Namespace) -> FeatureContext:
    from .rst import parse_rst
    from .strategy import (
        PHASE_STATE_METRIC,
        StrategyEngine,
        load_profile,
        world_metrics,
    )
    from .world import World

    world = None
    rst = None
    if args.rst:
        rst = parse_rst(args.rst)
        world = World.from_rst(rst)
    race = args.race
    if race is None and world is not None:
        race = world.player
    strategy_state = None
    if (
        getattr(args, "strategy", "auto") == "auto"
        and world is not None
        and race is not None
    ):
        profile = load_profile(race)
        if profile is not None:
            metrics = world_metrics(world)
            # Never write the phase book from a read-only debug run.
            metrics.pop(PHASE_STATE_METRIC, None)
            engine = StrategyEngine(profile, next_when_turns=1)
            strategy_state = engine.effective(metrics)
    host_is_phost = None
    if getattr(args, "host_type", None) == "phost":
        host_is_phost = True
    elif getattr(args, "host_type", None) == "host":
        host_is_phost = False
    return FeatureContext(
        world=world,
        rst=rst,
        strategy=strategy_state,
        turn=args.turn,
        race=race,
        phase=args.phase,
        overrides=_parse_feature_overrides(args.feature),
        host_is_phost=host_is_phost,
        esb=args.esb,
        base_idle_turns=args.base_idle_turns,
    )


def _print_text(
    snapshot: dict,
    result: RuleEngineResult,
) -> None:
    print(
        f"playbooks: {', '.join(result.playbooks) or '<none>'}; "
        f"race {result.race if result.race is not None else '?'}, "
        f"turn {result.turn}, phase {result.phase or '?'}"
    )
    print(
        f"features: {len(snapshot['values'])} resolved, "
        f"{len(snapshot['missing'])} missing"
    )
    for name in sorted(snapshot["missing"]):
        print(f"  missing {name}: {snapshot['missing'][name]}")
    print(
        f"fired: {len(result.fired)} rule/object(s) "
        f"({len(result.fired_ids)} rule(s))"
    )
    for rule_id in result.fired_ids:
        print(f"  {rule_id}")
    print(f"targets: {len(result.targets)}")
    for name in sorted(result.targets):
        record = result.targets[name]
        print(
            f"  {name} = {record['value']!r} "
            f"({record['status']}, by {', '.join(record['emitted_by'])})"
        )
    if result.object_targets:
        print(f"object targets: {len(result.object_targets)} object(s)")
        for object_key in sorted(result.object_targets):
            records = result.object_targets[object_key]
            for name in sorted(records):
                record = records[name]
                print(
                    f"  {object_key} {name} = {record['value']!r} "
                    f"({record['status']}, by "
                    f"{', '.join(record['emitted_by'])})"
                )
    for counter in result.counters:
        print(
            f"counter {counter['id']}: {counter['status']} "
            f"({counter['applies_to']}/{counter['mode']})"
        )
    for override in result.overrides:
        print(
            f"override {override['id']}: {override['status']} "
            f"({override['applies_to']}/{override['mode']})"
        )
    for conflict in result.conflicts:
        print(
            f"conflict {conflict['kind']}: {conflict['rules']} "
            f"resolved_by={conflict['resolved_by']} "
            f"winner={conflict['winner']}"
        )
    print(
        f"unresolved: {len(result.unresolved)}; "
        f"skipped: {len(result.skipped)}; "
        f"planned: {len(result.planned)}"
    )
    for note in result.notes:
        print(f"note: {note}")


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vgap_bot.rule_engine",
        description=(
            "Evaluate a playbook bundle against an RST or synthetic context "
            "and print the fired rules, merged targets and trace."
        ),
    )
    parser.add_argument(
        "--bundle",
        required=True,
        help="playbook bundle JSON/YAML",
    )
    parser.add_argument("--rst", help="result file of the turn")
    parser.add_argument("--race", type=int, help="race/player number")
    parser.add_argument("--turn", type=int, help="turn override")
    parser.add_argument(
        "--phase", choices=("early", "mid", "late"), help="phase override"
    )
    parser.add_argument(
        "--feature",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="explicit feature value (repeatable)",
    )
    parser.add_argument("--esb", type=int, help="Engine Shield Bonus")
    parser.add_argument(
        "--host-type",
        choices=("host", "phost"),
        help="host type for host_is_phost",
    )
    parser.add_argument(
        "--base-idle-turns",
        type=int,
        help="idle turns of every base (decision log/state book)",
    )
    parser.add_argument(
        "--strategy",
        choices=("auto", "none"),
        default="auto",
        help="build a StrategyState from the race profile (default: auto)",
    )
    parser.add_argument(
        "--state",
        help=f"state book to read (default name: {STATE_NAME})",
    )
    parser.add_argument(
        "--save-state",
        action="store_true",
        help="write the updated state book back",
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="JSON output"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    try:
        bundle = load_playbooks(args.bundle)
        context = _context_from_args(args)
    except (PlaybookError, RuleEngineError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    state = RuleEngineState.load(args.state)
    result = RuleEngine(bundle).step(context, state)
    if args.save_state:
        if state.path is None and args.state is None:
            print(
                "error: --save-state needs --state PATH",
                file=sys.stderr,
            )
            return 2
        state.save(args.state)
    provider = FeatureProvider(bundle, context)
    snapshot = provider.snapshot()
    if args.as_json:
        print(
            json.dumps(
                {"features": snapshot, "engine": result.to_dict()},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        _print_text(snapshot, result)
    return 0


__all__ = [
    "GLOBAL_SCOPES",
    "RuleEngine",
    "RuleEngineError",
    "RuleEngineResult",
    "RuleEngineState",
    "RuleStateRecord",
    "STATE_NAME",
    "STATE_VERSION",
    "main",
    "run_playbooks",
]


if __name__ == "__main__":
    raise SystemExit(main())
