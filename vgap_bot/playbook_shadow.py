"""Shadow wiring of the StrategyPlaybook layer into :class:`PlayerBot`.

Stage 3C evaluates the playbook rules next to the normal planners and logs
what they *would* do, without touching a single order.  The mode is resolved
as ``argument > $VGAP_PLAYBOOK_MODE > "off"``; ``shadow`` does the post-plan
bookkeeping described here (``enforce`` is the pre-plan pass of
:mod:`vgap_bot.playbook_enforce`), and an unknown value falls back to ``off``
(the same policy as the TaskLedger intent mode).  The bundle is resolved as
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

#: Modes understood by the playbook layer.  ``enforce`` is handled by
#: :mod:`vgap_bot.playbook_enforce`; :func:`run_shadow` ignores it.
MODES = ("off", "shadow", "enforce")

#: Environment variables read when the argument is omitted.
MODE_ENV = "VGAP_PLAYBOOK_MODE"
BUNDLE_ENV = "VGAP_PLAYBOOK_BUNDLE"

#: Optional external feature values.  A JSON file holds the full mapping
#: (e.g. ``base_idle_turns`` or ``own_minefield_near_path``); the scalar
#: variables override the auto-detected ``pconfig.src`` values.
CONTEXT_JSON_ENV = "VGAP_PLAYBOOK_CONTEXT_JSON"
HOST_IS_PHOST_ENV = "VGAP_PLAYBOOK_HOST_IS_PHOST"
HOST_TYPE_ENV = "VGAP_PLAYBOOK_HOST_TYPE"
ESB_ENV = "VGAP_PLAYBOOK_ESB"

#: ``pconfig.src`` assignments used for the two match-config features.
PCONFIG_NAME = "pconfig.src"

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
# External feature values (pconfig.src, environment, explicit context)
# ---------------------------------------------------------------------------
def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in ("1", "yes", "true", "on", "phost"):
        return True
    if text in ("0", "no", "false", "off", "host"):
        return False
    return None


def _pconfig_path(world: Any) -> Path | None:
    rst = getattr(world, "rst", None)
    path = getattr(rst, "path", None) if rst is not None else None
    if path is None:
        return None
    candidate = Path(path).parent / PCONFIG_NAME
    return candidate if candidate.is_file() else None


def read_pconfig(path: str | Path) -> dict[str, Any]:
    """Extract ``host_is_phost`` and ``esb`` from a PHost ``pconfig.src``.

    ``% PHOST`` marks the PHost section (``% HOST`` is the HOST section).
    Engine Shield Bonus is active only when ``AllowEngineShieldBonus`` is
    enabled; a missing or unreadable file/key yields an empty mapping rather
    than a guessed default.
    """
    values: dict[str, Any] = {}
    try:
        text = Path(path).read_text(encoding="latin1", errors="replace")
    except OSError:
        return values
    assignments: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("%"):
            header = line.lstrip("%").strip().upper()
            if header == "PHOST":
                values["host_is_phost"] = True
            elif header == "HOST":
                values["host_is_phost"] = False
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        assignments[key.strip().lower()] = value.strip()
    if "host_is_phost" not in values:
        # A file with PHost-only keys but no explicit header is still PHost.
        phost_keys = {
            "allowengineshieldbonus",
            "engineshieldbonusrate",
            "emodengineshieldbonusrate",
        }
        if any(key in phost_keys for key in assignments):
            values["host_is_phost"] = True
    allow = _parse_bool(assignments.get("allowengineshieldbonus"))
    if allow is False:
        values["esb"] = 0
    elif allow is True:
        rate = assignments.get("engineshieldbonusrate")
        if rate is not None:
            try:
                values["esb"] = max(
                    0, int(str(rate).split(",")[0].strip())
                )
            except (TypeError, ValueError):
                pass
    return values


def _env_context() -> dict[str, Any]:
    values: dict[str, Any] = {}
    context_json = os.environ.get(CONTEXT_JSON_ENV)
    if context_json and str(context_json).strip():
        import json

        loaded = json.loads(Path(context_json).read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(
                f"{CONTEXT_JSON_ENV} must contain a JSON object"
            )
        values.update(loaded)
    host = os.environ.get(HOST_IS_PHOST_ENV)
    if host is not None and str(host).strip():
        parsed = _parse_bool(host)
        if parsed is not None:
            values["host_is_phost"] = parsed
    host_type = os.environ.get(HOST_TYPE_ENV)
    if host_type is not None and str(host_type).strip():
        parsed = _parse_bool(host_type)
        if parsed is not None:
            values["host_is_phost"] = parsed
    esb = os.environ.get(ESB_ENV)
    if esb is not None and str(esb).strip():
        try:
            values["esb"] = max(0, int(str(esb).strip()))
        except ValueError:
            pass
    return values


def resolve_context(
    world: Any, explicit: dict | None = None
) -> dict[str, Any]:
    """Feature values from explicit context, env and :func:`read_pconfig`.

    Precedence: explicit ``playbook_context`` > environment
    (``VGAP_PLAYBOOK_CONTEXT_JSON`` / scalar vars) > ``pconfig.src`` next to
    the RST.  Only keys actually present are returned; missing values stay
    unresolved instead of being guessed.
    """
    values: dict[str, Any] = {}
    pconfig = _pconfig_path(world)
    if pconfig is not None:
        values.update(read_pconfig(pconfig))
    values.update(_env_context())
    if explicit:
        values.update(
            {key: value for key, value in explicit.items() if value is not None}
        )
    return values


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
    object_targets = {
        object_key: {
            target: {
                "value": record.get("value"),
                "winner": record.get("winner"),
                "emitted_by": list(record.get("emitted_by") or ()),
            }
            for target, record in sorted(records.items())
        }
        for object_key, records in sorted(result.object_targets.items())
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
        "object_targets": object_targets,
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
            "object_targets": sum(
                len(records) for records in result.object_targets.values()
            ),
            "objects": len(result.object_targets),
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
        "object_targets": {},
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
            values=resolve_context(world, context),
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
    "CONTEXT_JSON_ENV",
    "CONTEXT_KEYS",
    "DEFAULT_BUNDLE",
    "ESB_ENV",
    "HOST_IS_PHOST_ENV",
    "HOST_TYPE_ENV",
    "MODES",
    "MODE_ENV",
    "PCONFIG_NAME",
    "SHADOW_COMMAND",
    "STATE_NAME",
    "default_bundle_path",
    "normalize_mode",
    "read_pconfig",
    "resolve_bundle",
    "resolve_context",
    "resolve_mode",
    "run_shadow",
    "state_path",
]
