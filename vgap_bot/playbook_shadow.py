"""Shadow wiring of the StrategyPlaybook layer into :class:`PlayerBot`.

Stage 3C evaluates the playbook rules next to the normal planners and logs
what they *would* do, without touching a single order.  The mode is resolved
as ``argument > $VGAP_PLAYBOOK_MODE > "off"``; only ``shadow`` does any work,
and an unknown value falls back to ``off`` (the same policy as the TaskLedger
intent mode).  The bundle is resolved as
``argument > $VGAP_PLAYBOOK_BUNDLE > arena/analysis/strategy-sources/playbooks-v0.json``.

In shadow mode:

* :class:`~vgap_bot.playbook_features.FeatureContext` is built from the real
  turn (``World``, ``RstFile``, ``StrategyState``, ``military.tasks``,
  turn/race) plus explicit external values passed by the caller
  (``host_is_phost``, ``esb``, ``base_idle_turns``,
  ``own_minefield_near_path``, ``overrides``);
* :meth:`vgap_bot.rule_engine.RuleEngine.step` runs with a state book kept
  between turns next to the RST (``.mp_player-playbook-<race>.json``, race
  specific like the other ``.mp_player-*`` books); without an RST path no
  file is written;
* the outcome becomes one ``bookkeeping`` :class:`~vgap_bot.decisions.Decision`
  (actor ``empire``, command ``playbook-shadow``) whose ``rule_ref`` are the
  fired rule ids and whose ``inputs`` carry the compact trace.

Failures of loading, validating or running the playbook are caught: the
shadow layer is an experiment and must never stop the TRN generation.  The
decision then records the error and the turn continues with the normal
orders.  This module imports only the standard library at import time; the
bot modules are imported lazily inside the shadow path, so ``off`` costs
nothing.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

#: Modes understood by the shadow layer (``enforce`` is a later stage).
MODES = ("off", "shadow")

#: Environment variables read when the argument is omitted.
MODE_ENV = "VGAP_PLAYBOOK_MODE"
BUNDLE_ENV = "VGAP_PLAYBOOK_BUNDLE"

#: Default corpus, relative to the repository root.
DEFAULT_BUNDLE = (
    Path("arena") / "analysis" / "strategy-sources" / "playbooks-v0.json"
)

#: State book name; ``military.race_state_path`` appends the race number.
STATE_NAME = ".mp_player-playbook.json"

#: Command metadata of the bookkeeping record (no TRN order is written).
SHADOW_COMMAND = {"code": 0, "name": "playbook-shadow"}

#: Explicit external values accepted from ``PlayerBot(playbook_context=...)``.
CONTEXT_KEYS = (
    "host_is_phost",
    "esb",
    "base_idle_turns",
    "own_minefield_near_path",
    "overrides",
    "actor",
    "phase",
    "turn",
    "race",
)


# ---------------------------------------------------------------------------
# Mode and bundle resolution
# ---------------------------------------------------------------------------
def normalize_mode(value: Any) -> str:
    """A known mode, or ``off`` for an empty/unknown value."""
    text = str(value or "").strip().lower()
    return text if text in MODES else "off"


def resolve_mode(value: str | None = None) -> str:
    """``value > $VGAP_PLAYBOOK_MODE > off`` (unknown values mean off)."""
    if value is not None:
        return normalize_mode(value)
    return normalize_mode(os.environ.get(MODE_ENV))


def default_bundle_path() -> Path:
    """The v0 corpus of this repository."""
    return Path(__file__).resolve().parents[1] / DEFAULT_BUNDLE


def resolve_bundle(value: str | Path | None = None) -> Path:
    """``value > $VGAP_PLAYBOOK_BUNDLE > repo default``."""
    if value is not None and str(value).strip():
        return Path(value)
    env = os.environ.get(BUNDLE_ENV)
    if env is not None and str(env).strip():
        return Path(env)
    return default_bundle_path()


def state_path(world: Any) -> Path | None:
    """Per-race state book next to the RST, or ``None`` without a path."""
    rst = getattr(world, "rst", None)
    if rst is None or getattr(rst, "path", None) is None:
        return None
    from .military import race_state_path

    return race_state_path(world, STATE_NAME)


# ---------------------------------------------------------------------------
# Shadow evaluation
# ---------------------------------------------------------------------------
def _feature_context(
    *,
    world: Any,
    rst: Any,
    strategy: Any,
    tasks: Any,
    values: dict | None,
) -> Any:
    """FeatureContext of the real turn plus the explicit external values."""
    from .playbook_features import FeatureContext

    options: dict[str, Any] = {"turn": world.turn, "race": world.player}
    for key in CONTEXT_KEYS:
        if values and key in values and values[key] is not None:
            options[key] = values[key]
    return FeatureContext(
        world=world,
        rst=rst,
        strategy=strategy,
        tasks=tasks or (),
        **options,
    )


def _short(text: Any, limit: int = 160) -> str:
    value = " ".join(str(text).split())
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def _summarize(result: Any) -> dict:
    """Compact, deterministic and JSON-safe trace of a RuleEngineResult."""
    fired_ids = list(result.fired_ids)
    emitted_by: dict[str, list[str]] = {}
    for entry in result.fired:
        chain = emitted_by.setdefault(entry["rule_id"], [])
        for step in entry.get("emitted_by") or ():
            if step not in chain:
                chain.append(step)
    emitted_by = {
        rule_id: sorted(chain)
        for rule_id, chain in sorted(emitted_by.items())
    }
    policy = {
        target: value for target, value in sorted(result.policy().items())
    }
    targets = {
        name: {
            "value": record.get("value"),
            "winner": record.get("winner"),
            "emitted_by": list(record.get("emitted_by") or ()),
        }
        for name, record in sorted(result.targets.items())
    }
    conflicts = [
        {
            "kind": item.get("kind"),
            "target": item.get("target"),
            "rules": list(item.get("rules") or ()),
            "winner": item.get("winner"),
            "resolved_by": item.get("resolved_by"),
        }
        for item in result.conflicts
    ]
    unresolved: dict[str, list[str]] = {}
    for item in result.unresolved:
        rule_id = str(item.get("rule") or "?")
        names = unresolved.setdefault(rule_id, [])
        for name in sorted(item.get("features") or {}):
            if name not in names:
                names.append(name)
    unresolved = {
        rule_id: sorted(names) for rule_id, names in sorted(unresolved.items())
    }
    return {
        "turn": result.turn,
        "race": result.race,
        "phase": result.phase,
        "playbooks": list(result.playbooks),
        "fired": fired_ids,
        "emitted_by": emitted_by,
        "policy": policy,
        "targets": targets,
        "conflicts": conflicts,
        "unresolved": unresolved,
        "counts": {
            "fired": len(result.fired),
            "fired_rules": len(fired_ids),
            "unresolved": len(result.unresolved),
            "unresolved_rules": len(unresolved),
            "conflicts": len(result.conflicts),
            "skipped": len(result.skipped),
            "planned": len(result.planned),
            "actions": len(result.actions),
            "targets": len(result.targets),
            "counters": len(result.counters),
            "overrides": len(result.overrides),
        },
    }


def _payload(
    *,
    bundle: Path,
    state: Path | None,
    result: Any,
    error: str | None,
) -> dict:
    payload: dict[str, Any] = {
        "mode": "shadow",
        "bundle": str(bundle),
        "state_path": str(state) if state is not None else None,
        "fired": [],
        "emitted_by": {},
        "policy": {},
        "targets": {},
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
            "counters": 0,
            "overrides": 0,
        },
        "error": error,
    }
    if result is not None:
        payload.update(_summarize(result))
    return payload


def _decision(world: Any, payload: dict) -> Any:
    from .decisions import BOOKKEEPING_KIND, Decision

    error = payload.get("error")
    fired = list(payload.get("fired") or ())
    if error:
        rule_ref = ["bot:playbook-shadow-error"]
    elif fired:
        rule_ref = [f"bot:playbook:{rule_id}" for rule_id in fired]
    else:
        rule_ref = ["bot:playbook-shadow"]
    counts = payload.get("counts") or {}
    if error:
        reason = f"shadow playbook error: {_short(error)}"
    else:
        conflicts = int(counts.get("conflicts", 0))
        reason = (
            f"shadow playbook: {len(fired)} fired, "
            f"{counts.get('unresolved', 0)} unresolved, "
            f"{conflicts} conflict{'s' if conflicts != 1 else ''}"
        )
    return Decision(
        turn=int(world.turn),
        race=int(world.player),
        actor={"kind": "empire", "id": int(world.player)},
        command=dict(SHADOW_COMMAND),
        summary="playbook shadow (bookkeeping)",
        reason=reason,
        rule_ref=rule_ref,
        inputs=payload,
        confidence=0.5,
        kind=BOOKKEEPING_KIND,
    )


def run_shadow(
    turn: Any,
    *,
    rst: Any = None,
    strategy: Any = None,
    mode: str | None = None,
    bundle: str | Path | None = None,
    context: dict | None = None,
) -> dict | None:
    """Evaluate the playbook in shadow mode and log it on *turn*.

    Returns the logged payload (also stored by the caller in
    ``TurnPlan.playbook_shadow``) or ``None`` when the mode is ``off``.  No
    error escapes: a broken corpus or state book becomes an ``error`` entry
    of the bookkeeping decision and the turn keeps its normal orders.
    """
    if resolve_mode(mode) != "shadow":
        return None
    world = turn.world
    if rst is None:
        rst = getattr(world, "rst", None)
    bundle_path = resolve_bundle(bundle)
    book_path = state_path(world)
    result = None
    error: str | None = None
    try:
        from .playbook import load_playbooks, validate_playbooks
        from .rule_engine import RuleEngine, RuleEngineState

        loaded = load_playbooks(bundle_path)
        report = validate_playbooks(loaded)
        if report.errors:
            details = "; ".join(str(item) for item in report.errors[:3])
            raise ValueError(f"validation: {details}")
        feature_context = _feature_context(
            world=world,
            rst=rst,
            strategy=strategy,
            tasks=getattr(getattr(turn, "military", None), "tasks", ()),
            values=context,
        )
        book = RuleEngineState.load(book_path)
        result = RuleEngine(loaded).step(feature_context, book)
        if book_path is not None:
            book.save(book_path)
    except Exception as exc:  # noqa: BLE001 - shadow must never break a turn
        error = f"{type(exc).__name__}: {exc}"
    payload = _payload(
        bundle=bundle_path, state=book_path, result=result, error=error
    )
    decisions = getattr(turn, "decisions", None)
    if decisions is not None:
        decisions.append(_decision(world, payload))
    return payload


__all__ = [
    "BUNDLE_ENV",
    "CONTEXT_KEYS",
    "DEFAULT_BUNDLE",
    "MODES",
    "MODE_ENV",
    "SHADOW_COMMAND",
    "STATE_NAME",
    "default_bundle_path",
    "normalize_mode",
    "resolve_bundle",
    "resolve_mode",
    "run_shadow",
    "state_path",
]
