"""Enforce wiring of the StrategyPlaybook layer into :class:`PlayerBot`.

Stage 4A applies the *whitelisted* policy targets of the playbook rules to
the planner settings **before** ``alchemy``/``plan_economy``/``plan_military``
run.  It is strictly opt-in: ``mode = off | shadow | enforce`` (default
``off``), resolved as ``argument > $VGAP_PLAYBOOK_MODE > off`` by
:func:`vgap_bot.playbook_shadow.resolve_mode`; an unknown value means
``off``.  ``off`` imports nothing and does nothing, ``shadow`` keeps the
post-plan bookkeeping of Stage 3C, and ``enforce`` is this pre-plan pass.

In enforce mode:

1. :class:`~vgap_bot.playbook_features.FeatureContext` is built from the
   real turn (``World``, ``RstFile``, ``StrategyState``, turn/race, no ship
   tasks yet) plus the external values of
   :func:`vgap_bot.playbook_shadow.resolve_context` (explicit context,
   environment, ``pconfig.src``);
2. the bundle is loaded/validated and
   :meth:`vgap_bot.rule_engine.RuleEngine.step` runs once with the state
   book ``.mp_player-playbook-<race>.json`` next to the RST (no path means
   no state file);
3. only the whitelist below is written to working copies of the settings --
   the caller's ``EconomySettings``/``MilitarySettings`` are never mutated::

       economy.tax_policy              -> EconomySettings.tax_policy
       economy.credit_reserve          -> EconomySettings.credit_reserve
       fleet.doctrine                  -> MilitarySettings.doctrine
       fleet.roles.<role>              -> MilitarySettings.role_bias[role]
       logistics.dry_streak_limit      -> MilitarySettings.fuel_wait_limit

       economy.factory_target         -> EconomySettings.factory_target
       economy.mine_target            -> EconomySettings.mine_target
       economy.happy_target           -> EconomySettings.happy_target
       economy.colonist_tax_target    -> EconomySettings.colonist_tax_target
       economy.native_tax_target      -> EconomySettings.native_tax_target
       fleet.preferred_warship        -> MilitarySettings.preferred_warship

   and, from the object-aware targets (``target_scope: object``) only::

       planet:<id>:defense.dp_mode     -> EconomySettings.planet_dp_mode[id]

   ``factory_target`` maps ``"max"`` to ``None`` (population cap) and
   ``"none"`` to ``0``; ``mine_target`` accepts a non-negative integer.
   ``happy_target`` is an integer 0..100 (the ``max`` tax margin threshold).
   ``colonist_tax_target``/``native_tax_target`` are integers 0..100 that cap
   the rate the happiness/income policy chose (they never raise it).
   ``preferred_warship`` is a non-empty hull name (matched case-insensitively
   against the hull names of the standard list).
   ``fleet.roles.*`` accepts the roles ``plan_military`` really consumes
   (the ones :meth:`StrategyState.military_settings` keeps); the conceptual
   ``warship_*`` names are mapped through ``strategy.ROLE_TO_PLANNER`` and
   support roles (freighter, tanker, ...) are skipped with a reason.  Role
   counts are added to the existing bias, like the strategy profile does.

   Stage 4E adds a post-plan pass for ship object targets.  After
   ``plan_military`` the playbook is evaluated again with the real
   ``ShipTask`` list; the engine's same-turn handling keeps a rule from
   counting twice, and the post-plan pass saves the final state.  Only::

       ship:<id>:logistics.fuel_margin_pct
       ship:<id>:logistics.round_trip_when_no_refuel

   are consumed; they adjust the paired planet fuel load of that ship's
   moving task (see :func:`vgap_bot.military.apply_ship_fuel_policies`).
   Other ship targets are recorded in ``skipped_ship`` with a reason.

An optional rule-level allowlist (``VGAP_PLAYBOOK_RULES``, R3) narrows the
bundle itself before the engine runs: comma/semicolon-separated rule ids
and ``fnmatch`` patterns such as ``PB-GEN-DEF-*`` (``rules=`` argument wins
over the environment; unset/blank means every rule, like
:func:`resolve_allowed_targets`).  Disallowed rules never reach the engine,
so they cannot fire, emit targets or touch the state book.  Counters and
overrides are kept only when their own id matches the allowlist or they
target (``rule:<id>``) an allowed rule, so modifiers of allowed rules keep
working.  The payload records ``rules_filter``/``rules_allowed``/
``rules_skipped`` and the corresponding counts.

Every other policy target is recorded in ``skipped`` with a reason (object
targets in ``skipped_object``).  The outcome becomes one ``bookkeeping``
:class:`~vgap_bot.decisions.Decision` (actor ``empire``, command
``playbook-enforce``) and the JSON-safe payload is stored in
``TurnPlan.playbook_enforce``.  In enforce mode the post-plan shadow run is
not called: it would do a second ``step`` for the same turn.

Loading, validation, engine, state and application errors are caught: the
turn falls back to the untouched settings and continues with an error
record.  This module imports only the standard library at import time; the
bot modules are imported lazily inside the enforce path, so ``off`` costs
nothing.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, replace
from typing import Any, Mapping

#: Command metadata of the bookkeeping record (no TRN order is written).
ENFORCE_COMMAND = {"code": 0, "name": "playbook-enforce"}

#: Optional comma/space separated target filter for experiments, e.g.
#: ``VGAP_PLAYBOOK_TARGETS=economy.tax_policy,fleet.roles.*``.
TARGETS_ENV = "VGAP_PLAYBOOK_TARGETS"

#: Optional rule-level allowlist for experiments (R3), e.g.
#: ``VGAP_PLAYBOOK_RULES=PB-GEN-LOG-003,PB-GEN-DEF-*``.  Comma/semicolon
#: separated rule ids and ``fnmatch`` patterns (``*`` anywhere).
RULES_ENV = "VGAP_PLAYBOOK_RULES"

#: Prefix of the role policy targets.
ROLE_PREFIX = "fleet.roles."

#: Policy targets with a direct lever on the planner settings.
WHITELIST = (
    "economy.tax_policy",
    "economy.credit_reserve",
    "economy.factory_target",
    "economy.mine_target",
    "economy.happy_target",
    "economy.colonist_tax_target",
    "economy.native_tax_target",
    "fleet.doctrine",
    ROLE_PREFIX + "<role>",
    "logistics.dry_streak_limit",
    "fleet.preferred_warship",
)

#: Roles ``plan_military`` really consumes: the ones
#: :meth:`StrategyState.military_settings` keeps (support roles are dropped
#: there, so a playbook target for them would have no effect).
PLANNER_ROLES = frozenset(
    {"escort", "cruiser", "capital", "carrier", "minelayer", "sweeper", "scout"}
)

#: Object kind the economy planner consumes (``planet:<id>``).
PLANET_KIND = "planet"
PLANET_PREFIX = PLANET_KIND + ":"

#: Object-scoped policy targets with a direct lever on the settings.
OBJECT_WHITELIST = ("defense.dp_mode",)

#: Object kind consumed by the post-plan ship logistics consumer.
SHIP_KIND = "ship"
SHIP_PREFIX = SHIP_KIND + ":"

#: Ship-scoped policy targets consumed after planning with real tasks.
SHIP_WHITELIST = (
    "logistics.fuel_margin_pct",
    "logistics.round_trip_when_no_refuel",
)


@dataclass(frozen=True)
class EnforceOutcome:
    """Result of one enforce pass.

    ``payload`` is the JSON-safe trace (also stored in
    ``TurnPlan.playbook_enforce``), ``economy``/``military`` are the working
    copies the planners must use, and ``decision`` is the bookkeeping record.
    ``state``/``book_path`` are the pre-plan state book kept as a fallback
    when the post-plan pass fails.
    """

    payload: dict
    economy: Any
    military: Any
    decision: Any
    state: Any = None
    book_path: Any = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _int_value(value: Any) -> int | None:
    """A real JSON integer, or ``None`` (booleans and floats are rejected)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _reason_list(values) -> str:
    return ", ".join(str(value) for value in values)


def resolve_allowed_targets(value: Any = None) -> frozenset[str] | None:
    """Target filter from an argument or $VGAP_PLAYBOOK_TARGETS.

    ``None``/empty means the normal whitelist (no extra filter).  A string
    is split on commas/semicolons; any iterable of tokens is accepted.
    ``fleet.roles.*`` (or ``fleet.roles``) matches every role target.
    """
    if value is None:
        raw = os.environ.get(TARGETS_ENV)
        if raw is None or not str(raw).strip():
            return None
        value = str(raw)
    if isinstance(value, str):
        tokens = [
            token.strip()
            for token in value.replace(";", ",").split(",")
            if token.strip()
        ]
    else:
        tokens = [str(token).strip() for token in value if str(token).strip()]
    return frozenset(tokens) if tokens else frozenset()


def _target_allowed(target: str, allowed: frozenset[str] | None) -> bool:
    if allowed is None:
        return True
    for token in allowed:
        if token == target:
            return True
        if token.endswith(".*") and target.startswith(token[:-1]):
            return True
        if token == "fleet.roles" and target.startswith(ROLE_PREFIX):
            return True
    return False


def resolve_allowed_rules(value: Any = None) -> frozenset[str] | None:
    """Rule allowlist from an argument or $VGAP_PLAYBOOK_RULES.

    Analogue of :func:`resolve_allowed_targets`: an unset/blank environment
    value means ``None`` (every rule allowed, the backward-compatible
    default); a string is split on commas/semicolons and any iterable of
    tokens is accepted.  An explicitly empty string/iterable yields an
    empty frozenset (no rule allowed).  Tokens are exact rule ids or
    ``fnmatch`` patterns such as ``PB-GEN-*`` or ``PB-*-LOG-003``; tokens
    that match nothing simply allow nothing.
    """
    if value is None:
        raw = os.environ.get(RULES_ENV)
        if raw is None or not str(raw).strip():
            return None
        value = str(raw)
    if isinstance(value, str):
        tokens = [
            token.strip()
            for token in value.replace(";", ",").split(",")
            if token.strip()
        ]
    else:
        tokens = [str(token).strip() for token in value if str(token).strip()]
    return frozenset(tokens) if tokens else frozenset()


def _rule_allowed(rule_id: str, allowed: frozenset[str] | None) -> bool:
    if allowed is None:
        return True
    return any(
        fnmatch.fnmatchcase(str(rule_id), token) for token in allowed
    )


def _modifier_kept(item: Any, allowed: frozenset[str] | None) -> bool:
    """Whether a counter/override survives the rule allowlist.

    A modifier is kept when its own id matches the allowlist, or when it
    targets (``applies_to="rule:<id>"``) an allowed rule -- so the
    modifiers of allowed rules (e.g. ``OV-GEN-01`` for ``PB-GEN-DEF-001``)
    are not broken by filtering.  Global/phase modifiers whose own id does
    not match are dropped while a filter is active, so they cannot leak
    targets from rules the experiment did not select.
    """
    if allowed is None:
        return True
    if _rule_allowed(str(getattr(item, "id", "")), allowed):
        return True
    applies_to = str(getattr(item, "applies_to", "") or "")
    if applies_to.startswith("rule:"):
        return _rule_allowed(applies_to[len("rule:"):], allowed)
    return False


def _filter_bundle_by_rules(bundle: Any, allowed: frozenset[str] | None) -> Any:
    """Copy of *bundle* holding only the allowed rules (input untouched).

    Playbooks keep their identity/selection (general/race) even when all
    of their rules are filtered out; counters/overrides follow
    :func:`_modifier_kept`.  With no filter the bundle is returned as-is.
    """
    if allowed is None:
        return bundle
    playbooks = []
    for playbook in bundle.playbooks:
        playbooks.append(
            replace(
                playbook,
                rules=tuple(
                    rule
                    for rule in playbook.rules
                    if _rule_allowed(rule.id, allowed)
                ),
                counters=tuple(
                    item
                    for item in playbook.counters
                    if _modifier_kept(item, allowed)
                ),
                overrides=tuple(
                    item
                    for item in playbook.overrides
                    if _modifier_kept(item, allowed)
                ),
            )
        )
    return replace(bundle, playbooks=playbooks)


def _rule_filter_fields(
    bundle: Any, allowed: frozenset[str] | None
) -> tuple[list[str] | None, list[str], list[str]]:
    """``(patterns, allowed_ids, skipped_ids)`` of *bundle* under *allowed*."""
    patterns = None if allowed is None else sorted(allowed)
    all_ids = sorted(
        {rule.id for playbook in bundle.playbooks for rule in playbook.rules}
    )
    allowed_ids = [rule_id for rule_id in all_ids if _rule_allowed(rule_id, allowed)]
    skipped_ids = [
        rule_id for rule_id in all_ids if not _rule_allowed(rule_id, allowed)
    ]
    return patterns, allowed_ids, skipped_ids


def apply_policy(
    policy: Mapping[str, Any],
    settings: Any = None,
    military_settings: Any = None,
    *,
    winners: Mapping[str, Any] | None = None,
    emitted_by: Mapping[str, Any] | None = None,
    allowed_targets: Any = None,
) -> tuple[Any, Any, dict, dict]:
    """Apply the whitelisted *policy* to copies of the settings.

    Returns ``(economy, military, applied, skipped)``.  ``applied`` maps a
    target to ``{"old", "new", "changed", "winner", "emitted_by"}`` and
    ``skipped`` maps a target to a short reason.  The passed settings are
    never modified.
    """
    from dataclasses import replace

    from .economy import EconomySettings
    from .military import MilitarySettings
    from .strategy import DOCTRINES, ROLE_TO_PLANNER, TAX_POLICIES

    allowed = resolve_allowed_targets(allowed_targets)
    economy = replace(settings) if settings is not None else EconomySettings()
    if military_settings is not None:
        military = replace(military_settings)
    else:
        military = MilitarySettings()
    # ``replace`` copies the object but not the mutable role_bias mapping.
    military.role_bias = dict(military.role_bias or {})
    applied: dict[str, dict] = {}
    skipped: dict[str, str] = {}

    def record(target: str, old: Any, new: Any) -> None:
        applied[target] = {
            "old": old,
            "new": new,
            "changed": old != new,
            "winner": (winners or {}).get(target),
            "emitted_by": list((emitted_by or {}).get(target) or ()),
        }

    for target in sorted(policy):
        value = policy[target]
        if not _target_allowed(target, allowed):
            skipped[target] = (
                "target is disabled by the experiment target filter"
            )
            continue
        if target == "economy.tax_policy":
            if not isinstance(value, str) or value not in TAX_POLICIES:
                skipped[target] = (
                    f"invalid value {value!r}: expected one of "
                    f"{_reason_list(TAX_POLICIES)}"
                )
                continue
            old = economy.tax_policy
            economy = replace(economy, tax_policy=value)
            record(target, old, value)
        elif target == "economy.credit_reserve":
            number = _int_value(value)
            if number is None or number < 0:
                skipped[target] = (
                    f"invalid value {value!r}: expected an integer >= 0"
                )
                continue
            old = economy.credit_reserve
            economy = replace(economy, credit_reserve=number)
            record(target, old, number)
        elif target in ("economy.factory_target", "economy.mine_target"):
            if value == "max":
                new = None
            elif value == "none":
                new = 0
            else:
                number = _int_value(value)
                if number is None or number < 0:
                    skipped[target] = (
                        f"invalid value {value!r}: expected 'max', 'none', "
                        "or an integer >= 0"
                    )
                    continue
                new = number
            field = target.rsplit(".", 1)[1]
            old = getattr(economy, field)
            economy = replace(economy, **{field: new})
            record(target, old, new)
        elif target == "economy.happy_target":
            number = _int_value(value)
            if number is None or number < 0 or number > 100:
                skipped[target] = (
                    f"invalid value {value!r}: expected an integer 0..100"
                )
                continue
            old = economy.happy_target
            economy = replace(economy, happy_target=number)
            record(target, old, number)
        elif target in (
            "economy.colonist_tax_target",
            "economy.native_tax_target",
        ):
            number = _int_value(value)
            if number is None or number < 0 or number > 100:
                skipped[target] = (
                    f"invalid value {value!r}: expected an integer 0..100"
                )
                continue
            field = target.rsplit(".", 1)[1]
            old = getattr(economy, field)
            economy = replace(economy, **{field: number})
            record(target, old, number)
        elif target == "fleet.preferred_warship":
            if not isinstance(value, str) or not value.strip():
                skipped[target] = (
                    f"invalid value {value!r}: expected a non-empty hull name"
                )
                continue
            old = military.preferred_warship
            military = replace(military, preferred_warship=value)
            record(target, old, value)
        elif target == "fleet.doctrine":
            if not isinstance(value, str) or value not in DOCTRINES:
                skipped[target] = (
                    f"invalid value {value!r}: expected one of "
                    f"{_reason_list(DOCTRINES)}"
                )
                continue
            old = military.doctrine
            military = replace(military, doctrine=value)
            record(target, old, value)
        elif target == "logistics.dry_streak_limit":
            number = _int_value(value)
            if number is None or number < 0:
                skipped[target] = (
                    f"invalid value {value!r}: expected an integer >= 0"
                )
                continue
            old = military.fuel_wait_limit
            military = replace(military, fuel_wait_limit=number)
            record(target, old, number)
        elif target.startswith(ROLE_PREFIX):
            role = target[len(ROLE_PREFIX):]
            planner_role = ROLE_TO_PLANNER.get(role, role)
            if planner_role not in PLANNER_ROLES:
                skipped[target] = (
                    f"role {role!r} is not used by plan_military "
                    f"(supported: {_reason_list(sorted(PLANNER_ROLES))})"
                )
                continue
            number = _int_value(value)
            if number is None or number < 0:
                skipped[target] = (
                    f"invalid value {value!r}: expected an integer >= 0"
                )
                continue
            old = int(military.role_bias.get(planner_role, 0))
            military.role_bias[planner_role] = old + number
            record(target, old, military.role_bias[planner_role])
        else:
            skipped[target] = (
                "target is not enforced (not in the whitelist)"
            )
    return economy, military, applied, skipped


def apply_object_policy(
    object_policy: Mapping[str, Mapping[str, Any]] | None,
    settings: Any = None,
    *,
    winners: Mapping[str, Any] | None = None,
    emitted_by: Mapping[str, Any] | None = None,
    allowed_targets: Any = None,
) -> tuple[Any, dict, dict]:
    """Apply the whitelisted per-object targets to a copy of *settings*.

    *object_policy* is ``RuleEngineResult.object_policies``
    (``{object_key: {target: value}}``).  Returns ``(economy, applied,
    skipped)``: ``applied``/``skipped`` use ``<object>:<target>`` keys (an
    object-level error uses just the object key).  Only ``planet:<id>`` with
    ``defense.dp_mode`` is consumed in v0; ship objects and other targets are
    skipped with a reason.  The passed settings (and their
    ``planet_dp_mode`` mapping) are never modified.
    """
    from dataclasses import replace

    from .economy import DP_MODES, EconomySettings

    allowed = resolve_allowed_targets(allowed_targets)
    economy = replace(settings) if settings is not None else EconomySettings()
    # ``replace`` copies the dataclass but not the mutable mapping: work on
    # our own copy so the caller's ``planet_dp_mode`` stays untouched.
    modes = dict(economy.planet_dp_mode or {})
    applied: dict[str, dict] = {}
    skipped: dict[str, str] = {}

    for object_key in sorted(object_policy or {}):
        records = object_policy[object_key] or {}
        kind, _, raw_id = str(object_key).partition(":")
        planet_id = 0
        if kind == PLANET_KIND:
            try:
                planet_id = int(raw_id)
            except (TypeError, ValueError):
                planet_id = 0
            if planet_id <= 0:
                skipped[str(object_key)] = (
                    f"invalid planet object id {raw_id!r}"
                )
                continue
        for target in sorted(records):
            value = records[target]
            key = f"{object_key}:{target}"
            if kind != PLANET_KIND:
                skipped[key] = (
                    f"object kind {kind!r} is not consumed by the economy "
                    "planner (only planet:*)"
                )
                continue
            if not _target_allowed(target, allowed):
                skipped[key] = (
                    "target is disabled by the experiment target filter"
                )
                continue
            if target not in OBJECT_WHITELIST:
                skipped[key] = (
                    "target is not enforced (not in the object whitelist)"
                )
                continue
            if not isinstance(value, str) or value not in DP_MODES:
                skipped[key] = (
                    f"invalid value {value!r}: expected one of "
                    f"{_reason_list(DP_MODES)}"
                )
                continue
            old = modes.get(planet_id)
            modes[planet_id] = value
            applied[key] = {
                "object": str(object_key),
                "target": target,
                "old": old,
                "new": value,
                "changed": old != value,
                "winner": (winners or {}).get(key),
                "emitted_by": list((emitted_by or {}).get(key) or ()),
            }

    if modes != (economy.planet_dp_mode or {}):
        economy = replace(economy, planet_dp_mode=modes)
    return economy, applied, skipped


def apply_ship_policy(
    tasks: Any,
    object_policy: Mapping[str, Mapping[str, Any]] | None,
    *,
    world: Any,
    winners: Mapping[str, Any] | None = None,
    emitted_by: Mapping[str, Any] | None = None,
    allowed_targets: Any = None,
) -> tuple[list, dict, dict]:
    """Apply ship-scoped logistics targets to planned tasks (Stage 4E).

    Returns ``(tasks, applied, skipped)``.  Only ``ship:<id>`` objects with
    ``logistics.fuel_margin_pct`` (int 0..100) or
    ``logistics.round_trip_when_no_refuel`` (bool) are consumed.  The tasks
    are not mutated; changed tasks come back via ``dataclasses.replace``.
    Non-ship objects in *object_policy* are ignored (they belong to the
    pre-plan planet consumer).
    """
    from .military import apply_ship_fuel_policies

    allowed = resolve_allowed_targets(allowed_targets)
    approved: list[tuple[str, str, Any, int]] = []
    per_ship: dict[int, dict[str, Any]] = {}
    applied: dict[str, dict] = {}
    skipped: dict[str, str] = {}

    for object_key in sorted(object_policy or {}):
        records = object_policy[object_key] or {}
        kind, _, raw_id = str(object_key).partition(":")
        if kind != SHIP_KIND:
            continue
        try:
            ship_id = int(raw_id)
        except (TypeError, ValueError):
            ship_id = 0
        if ship_id <= 0:
            skipped[str(object_key)] = f"invalid ship object id {raw_id!r}"
            continue
        for target in sorted(records):
            value = records[target]
            key = f"{object_key}:{target}"
            if not _target_allowed(target, allowed):
                skipped[key] = (
                    "target is disabled by the experiment target filter"
                )
                continue
            if target not in SHIP_WHITELIST:
                skipped[key] = (
                    "target is not enforced (not in the ship whitelist)"
                )
                continue
            if target == "logistics.fuel_margin_pct":
                number = _int_value(value)
                if number is None or number < 0 or number > 100:
                    skipped[key] = (
                        f"invalid value {value!r}: expected an integer 0..100"
                    )
                    continue
            else:
                if not isinstance(value, bool):
                    skipped[key] = (
                        f"invalid value {value!r}: expected a bool"
                    )
                    continue
            per_ship.setdefault(ship_id, {})[target] = value
            approved.append((key, target, value, ship_id))

    policies = {
        ship_id: {
            "margin_pct": int(
                values.get("logistics.fuel_margin_pct", 0)
            ),
            "round_trip": bool(
                values.get("logistics.round_trip_when_no_refuel", False)
            ),
        }
        for ship_id, values in per_ship.items()
    }
    new_tasks, outcomes = apply_ship_fuel_policies(
        world, list(tasks or ()), policies
    )
    for key, target, value, ship_id in approved:
        outcome = outcomes.get(ship_id)
        if outcome is None:
            skipped[key] = f"no planned task for ship {ship_id}"
            continue
        if outcome.get("status") != "applied":
            skipped[key] = str(
                outcome.get("reason", "task is not eligible for fuel policy")
            )
            continue
        entry = {
            "object": SHIP_PREFIX + str(ship_id),
            "target": target,
            "old": None,
            "new": value,
            "changed": bool(outcome.get("changed")),
            "winner": (winners or {}).get(key),
            "emitted_by": list((emitted_by or {}).get(key) or ()),
            "ship_id": ship_id,
            "task_id": outcome.get("task_id", ""),
            "old_fuel": outcome.get("old_fuel"),
            "new_fuel": outcome.get("new_fuel"),
            "desired": outcome.get("desired"),
        }
        applied[key] = entry
    return new_tasks, applied, skipped


def _payload(
    *,
    bundle: Any,
    state: Any,
    result: Any,
    applied: dict,
    skipped: dict,
    applied_object: dict,
    skipped_object: dict,
    error: str | None,
    rules_filter: Any = None,
    rules_allowed: Any = (),
    rules_skipped: Any = (),
) -> dict:
    """Deterministic, JSON-safe trace of one enforce pass."""
    from .playbook_shadow import _summarize

    rules_filter_list = (
        None if rules_filter is None else [str(item) for item in rules_filter]
    )
    rules_allowed_list = [str(item) for item in (rules_allowed or ())]
    rules_skipped_list = [str(item) for item in (rules_skipped or ())]

    payload: dict[str, Any] = {
        "mode": "enforce",
        "bundle": str(bundle),
        "state_path": str(state) if state is not None else None,
        "fired": [],
        "emitted_by": {},
        "policy": {},
        "targets": {},
        "object_targets": {},
        "applied": dict(applied),
        "skipped": dict(skipped),
        "applied_object": dict(applied_object),
        "skipped_object": dict(skipped_object),
        "applied_ship": {},
        "skipped_ship": {},
        "post_plan_error": None,
        "rules_filter": rules_filter_list,
        "rules_allowed": rules_allowed_list,
        "rules_skipped": rules_skipped_list,
        "conflicts": [],
        "unresolved": {},
        "counts": {
            "fired": 0,
            "fired_rules": 0,
            "unresolved": 0,
            "unresolved_rules": 0,
            "conflicts": 0,
            "skipped": 0,
            "planned": 0,
            "actions": 0,
            "targets": 0,
            "object_targets": 0,
            "objects": 0,
            "counters": 0,
            "overrides": 0,
            "applied": len(applied),
            "targets_skipped": len(skipped),
            "applied_object": len(applied_object),
            "object_targets_skipped": len(skipped_object),
            "applied_ship": 0,
            "ship_targets_skipped": 0,
            "rules_allowed": len(rules_allowed_list),
            "rules_skipped": len(rules_skipped_list),
            "rules_total": len(rules_allowed_list) + len(rules_skipped_list),
        },
        "error": error,
    }
    if result is not None:
        payload.update(_summarize(result))
        payload["applied"] = dict(applied)
        payload["skipped"] = dict(skipped)
        payload["applied_object"] = dict(applied_object)
        payload["skipped_object"] = dict(skipped_object)
        payload["applied_ship"] = {}
        payload["skipped_ship"] = {}
        payload["counts"]["applied"] = len(applied)
        payload["counts"]["targets_skipped"] = len(skipped)
        payload["counts"]["applied_object"] = len(applied_object)
        payload["counts"]["object_targets_skipped"] = len(skipped_object)
        payload["counts"]["applied_ship"] = 0
        payload["counts"]["ship_targets_skipped"] = 0
        payload["counts"]["rules_allowed"] = len(rules_allowed_list)
        payload["counts"]["rules_skipped"] = len(rules_skipped_list)
        payload["counts"]["rules_total"] = (
            len(rules_allowed_list) + len(rules_skipped_list)
        )
    return payload


def _decision(world: Any, payload: dict) -> Any:
    from .decisions import BOOKKEEPING_KIND, Decision
    from .playbook_shadow import _short

    error = payload.get("error")
    fired = list(payload.get("fired") or ())
    if error:
        rule_ref = ["bot:playbook-enforce-error"]
    elif fired:
        rule_ref = [f"bot:playbook:{rule_id}" for rule_id in fired]
    else:
        rule_ref = ["bot:playbook-enforce"]
    counts = payload.get("counts") or {}
    if error:
        reason = f"enforce playbook error: {_short(error)}"
    else:
        conflicts = int(counts.get("conflicts", 0))
        reason = (
            f"enforce playbook: {len(fired)} fired, "
            f"{counts.get('applied', 0)} applied, "
            f"{counts.get('targets_skipped', 0)} skipped, "
            f"{counts.get('unresolved', 0)} unresolved, "
            f"{conflicts} conflict{'s' if conflicts != 1 else ''}"
        )
        applied_object = int(counts.get("applied_object", 0))
        skipped_object = int(counts.get("object_targets_skipped", 0))
        if applied_object or skipped_object:
            reason += (
                f", {applied_object} object applied, "
                f"{skipped_object} object skipped"
            )
        applied_ship = int(counts.get("applied_ship", 0))
        skipped_ship = int(counts.get("ship_targets_skipped", 0))
        if applied_ship or skipped_ship:
            reason += (
                f", {applied_ship} ship applied, "
                f"{skipped_ship} ship skipped"
            )
        rules_skipped = int(counts.get("rules_skipped", 0))
        if rules_skipped:
            reason += (
                f", {rules_skipped} rule{'s' if rules_skipped != 1 else ''} "
                "skipped by rule filter"
            )
    return Decision(
        turn=int(world.turn),
        race=int(world.player),
        actor={"kind": "empire", "id": int(world.player)},
        command=dict(ENFORCE_COMMAND),
        summary="playbook enforce (bookkeeping)",
        reason=reason,
        rule_ref=rule_ref,
        inputs=payload,
        confidence=0.5,
        kind=BOOKKEEPING_KIND,
    )


# ---------------------------------------------------------------------------
# Enforce pass
# ---------------------------------------------------------------------------
def run_enforce(
    world: Any,
    *,
    rst: Any = None,
    strategy: Any = None,
    settings: Any = None,
    military_settings: Any = None,
    mode: str | None = None,
    bundle: str | Any | None = None,
    context: dict | None = None,
    tasks: Any = (),
    targets: Any = None,
    rules: Any = None,
    save_state: bool = True,
) -> EnforceOutcome | None:
    """Run the pre-plan enforce pass, or ``None`` when the mode is not enforce.

    *rules* is the rule-level allowlist (see :func:`resolve_allowed_rules`);
    ``None`` reads ``$VGAP_PLAYBOOK_RULES``.  The full bundle is validated
    first, then a filtered copy is handed to the engine, so disallowed
    rules cannot fire, emit targets or touch the state book.

    No error escapes: a broken corpus or state book becomes an ``error`` entry
    of the bookkeeping decision and the caller keeps its original settings.
    """
    from .playbook_shadow import (
        _feature_context,
        resolve_bundle,
        resolve_context,
        resolve_mode,
        state_path,
    )

    if resolve_mode(mode) != "enforce":
        return None
    from .economy import EconomySettings
    from .military import MilitarySettings

    base_economy = settings if settings is not None else EconomySettings()
    base_military = (
        military_settings if military_settings is not None else MilitarySettings()
    )
    if rst is None:
        rst = getattr(world, "rst", None)
    bundle_path = resolve_bundle(bundle)
    book_path = state_path(world)
    result = None
    error: str | None = None
    economy, military = base_economy, base_military
    applied: dict = {}
    skipped: dict = {}
    applied_object: dict = {}
    skipped_object: dict = {}
    book = None
    rules_filter: list[str] | None = None
    rules_allowed_ids: list[str] = []
    rules_skipped_ids: list[str] = []
    try:
        from .playbook import load_playbooks, validate_playbooks
        from .rule_engine import RuleEngine, RuleEngineState

        allowed_rules = resolve_allowed_rules(rules)
        rules_filter = (
            None if allowed_rules is None else sorted(allowed_rules)
        )
        loaded = load_playbooks(bundle_path)
        report = validate_playbooks(loaded)
        if report.errors:
            details = "; ".join(str(item) for item in report.errors[:3])
            raise ValueError(f"validation: {details}")
        # The allowlist is an experiment filter on the validated corpus:
        # filter a copy of the bundle so disallowed rules behave as if
        # they were not there (no firing, no state-book entries).
        rules_filter, rules_allowed_ids, rules_skipped_ids = (
            _rule_filter_fields(loaded, allowed_rules)
        )
        filtered = _filter_bundle_by_rules(loaded, allowed_rules)
        feature_context = _feature_context(
            world=world,
            rst=rst,
            strategy=strategy,
            tasks=tasks or (),
            values=resolve_context(world, context),
        )
        book = RuleEngineState.load(book_path)
        result = RuleEngine(filtered).step(feature_context, book)
        if book_path is not None and save_state:
            # A caller that only uses the pre-plan pass persists its state
            # here.  PlayerBot passes save_state=False: the post-plan pass
            # (Stage 4E) evaluates again with the real tasks and saves the
            # final state, so a task-dependent rule deactivated by the
            # task-less pre-plan evaluation must not block its own
            # re-activation through the cooldown check.
            book.save(book_path)
        winners = {
            target: record.get("winner")
            for target, record in result.targets.items()
        }
        emitted = {
            target: list(record.get("emitted_by") or ())
            for target, record in result.targets.items()
        }
        economy, military, applied, skipped = apply_policy(
            result.policy(),
            base_economy,
            base_military,
            winners=winners,
            emitted_by=emitted,
            allowed_targets=targets,
        )
        # Stage 4C: planet object-aware targets.  Ship objects are deferred
        # to the post-plan pass (Stage 4E) where real tasks exist.
        planet_policies = {
            object_key: records
            for object_key, records in result.object_policies.items()
            if str(object_key).startswith(PLANET_PREFIX)
        }
        object_winners = {
            f"{object_key}:{target}": record.get("winner")
            for object_key, records in result.object_targets.items()
            if str(object_key).startswith(PLANET_PREFIX)
            for target, record in records.items()
        }
        object_emitted = {
            f"{object_key}:{target}": list(record.get("emitted_by") or ())
            for object_key, records in result.object_targets.items()
            if str(object_key).startswith(PLANET_PREFIX)
            for target, record in records.items()
        }
        economy, applied_object, skipped_object = apply_object_policy(
            planet_policies,
            economy,
            winners=object_winners,
            emitted_by=object_emitted,
            allowed_targets=targets,
        )
    except Exception as exc:  # noqa: BLE001 - enforce must never break a turn
        error = f"{type(exc).__name__}: {exc}"
        economy, military = base_economy, base_military
        applied, skipped = {}, {}
        applied_object, skipped_object = {}, {}
        book = None
    payload = _payload(
        bundle=bundle_path,
        state=book_path,
        result=result,
        applied=applied,
        skipped=skipped,
        applied_object=applied_object,
        skipped_object=skipped_object,
        error=error,
        rules_filter=rules_filter,
        rules_allowed=rules_allowed_ids,
        rules_skipped=rules_skipped_ids,
    )
    return EnforceOutcome(
        payload=payload,
        economy=economy,
        military=military,
        decision=_decision(world, payload),
        state=book if error is None else None,
        book_path=book_path,
    )


def run_enforce_post_plan(
    world: Any,
    tasks: Any,
    *,
    rst: Any = None,
    strategy: Any = None,
    mode: str | None = None,
    bundle: str | Any | None = None,
    context: dict | None = None,
    outcome: EnforceOutcome | None = None,
    targets: Any = None,
    rules: Any = None,
) -> tuple[list, Any]:
    """Post-plan stage of enforce: consume ship logistics object targets.

    Evaluates the playbook with the planned ``ShipTask`` list, applies the
    ship fuel policy to the tasks and commits the state book (one real state
    transition per turn; the pre-plan pass only used a working copy).  The
    payload of *outcome* is updated in place with the final evaluation trace
    and ``applied_ship``/``skipped_ship``.  Returns ``(tasks, decision)``;
    errors never escape and keep the planned tasks unchanged.

    *rules* is the same rule-level allowlist as in :func:`run_enforce`;
    when it is omitted and the environment defines none, the filter
    recorded by the pre-plan pass in the payload is reused, so both passes
    of a turn evaluate the same rule set.
    """
    from .playbook_shadow import (
        _feature_context,
        _summarize,
        resolve_bundle,
        resolve_context,
        resolve_mode,
        state_path,
    )

    planned = list(tasks or ())
    if resolve_mode(mode) != "enforce" or outcome is None:
        return planned, None
    payload = outcome.payload
    if payload.get("error"):
        return planned, None
    book_path = outcome.book_path
    if book_path is None:
        book_path = state_path(world)
    rst = rst if rst is not None else getattr(world, "rst", None)
    try:
        from .playbook import load_playbooks, validate_playbooks
        from .rule_engine import RuleEngine, RuleEngineState

        allowed_rules = resolve_allowed_rules(rules)
        if allowed_rules is None and rules is None:
            inherited = payload.get("rules_filter")
            if isinstance(inherited, list):
                allowed_rules = frozenset(str(item) for item in inherited)
        bundle_path = resolve_bundle(bundle)
        loaded = load_playbooks(bundle_path)
        report = validate_playbooks(loaded)
        if report.errors:
            details = "; ".join(str(item) for item in report.errors[:3])
            raise ValueError(f"validation: {details}")
        post_rules_filter, post_rules_allowed, post_rules_skipped = (
            _rule_filter_fields(loaded, allowed_rules)
        )
        filtered = _filter_bundle_by_rules(loaded, allowed_rules)
        feature_context = _feature_context(
            world=world,
            rst=rst,
            strategy=strategy,
            tasks=planned,
            values=resolve_context(world, context),
        )
        book = (
            RuleEngineState.load(book_path)
            if book_path is not None
            else RuleEngineState()
        )
        result = RuleEngine(filtered).step(feature_context, book)
        if book_path is not None:
            book.save(book_path)
        object_winners = {
            f"{object_key}:{target}": record.get("winner")
            for object_key, records in result.object_targets.items()
            for target, record in records.items()
        }
        object_emitted = {
            f"{object_key}:{target}": list(record.get("emitted_by") or ())
            for object_key, records in result.object_targets.items()
            for target, record in records.items()
        }
        planned, applied_ship, skipped_ship = apply_ship_policy(
            planned,
            result.object_policies,
            world=world,
            winners=object_winners,
            emitted_by=object_emitted,
            allowed_targets=targets,
        )
        summary = _summarize(result)
        for key in (
            "fired",
            "emitted_by",
            "policy",
            "targets",
            "object_targets",
            "conflicts",
            "unresolved",
        ):
            payload[key] = summary[key]
        counts = dict(summary["counts"])
        counts.update(
            {
                "applied": len(payload.get("applied") or {}),
                "targets_skipped": len(payload.get("skipped") or {}),
                "applied_object": len(payload.get("applied_object") or {}),
                "object_targets_skipped": len(
                    payload.get("skipped_object") or {}
                ),
                "applied_ship": len(applied_ship),
                "ship_targets_skipped": len(skipped_ship),
                "rules_allowed": len(post_rules_allowed),
                "rules_skipped": len(post_rules_skipped),
                "rules_total": len(post_rules_allowed)
                + len(post_rules_skipped),
            }
        )
        payload["counts"] = counts
        payload["applied_ship"] = applied_ship
        payload["skipped_ship"] = skipped_ship
        payload["rules_filter"] = post_rules_filter
        payload["rules_allowed"] = post_rules_allowed
        payload["rules_skipped"] = post_rules_skipped
        payload["post_plan_error"] = None
    except Exception as exc:  # noqa: BLE001 - post-plan must never break a turn
        payload["post_plan_error"] = f"{type(exc).__name__}: {exc}"
        if outcome.state is not None and book_path is not None:
            try:
                outcome.state.save(book_path)
            except Exception:  # noqa: BLE001
                pass
    return planned, _decision(world, payload)


__all__ = [
    "ENFORCE_COMMAND",
    "EnforceOutcome",
    "OBJECT_WHITELIST",
    "PLANET_KIND",
    "PLANET_PREFIX",
    "PLANNER_ROLES",
    "ROLE_PREFIX",
    "SHIP_KIND",
    "SHIP_PREFIX",
    "RULES_ENV",
    "SHIP_WHITELIST",
    "TARGETS_ENV",
    "WHITELIST",
    "apply_object_policy",
    "apply_policy",
    "apply_ship_policy",
    "resolve_allowed_rules",
    "resolve_allowed_targets",
    "run_enforce",
    "run_enforce_post_plan",
]
