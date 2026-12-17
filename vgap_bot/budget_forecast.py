"""Deterministic multi-turn cash-flow forecasting for the early game.

Pure helpers for the phase before Merlin: better drive now, or reserve for the
next hull/tech?  Amounts are credits (MC), turns are 1-based.  During turn
``t`` we pay expenses, then the optional build, then receive ``income(t)`` at
the end of the turn (spendable from ``t + 1``).  Unpaid expenses are reported
as ``deficit``; negative cash is never hidden.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from . import engine_policy

BASE_TECH_COST = 100
MERLIN_TECH = 10

# Minimal TList drive table (assets/specs/ENGSPEC.DAT); fallback only.
DEFAULT_ENGINES = {
    7: {"tech": 7, "cost": 170},
    9: {"tech": 10, "cost": 300},
}


def _field(spec, name):
    if isinstance(spec, Mapping):
        return spec.get(name, 0)
    return getattr(spec, name, 0)


def _engine_spec(engines, engine_id):
    if isinstance(engines, Mapping):
        return engines.get(engine_id, engines.get(str(engine_id)))
    if isinstance(engines, Sequence) and not isinstance(engines, (str, bytes)):
        index = int(engine_id) - 1
        return engines[index] if 0 <= index < len(engines) else None
    return None


def _drive(engines, engine_id):
    spec = _engine_spec(engines, engine_id)
    if spec is None:
        raise KeyError("engine %r not found in engine specs" % (engine_id,))
    return int(_field(spec, "tech")), int(_field(spec, "cost"))


def _amount(value):
    """Sum one expense entry: number, event mapping or a sequence of those."""
    if value is None or isinstance(value, (str, bytes)):
        return 0
    if isinstance(value, Mapping):
        for key in ("cost", "mc", "credits", "amount"):
            if key in value:
                return int(value[key] or 0)
        skip = ("turn", "name", "role")
        return sum(_amount(v) for k, v in value.items() if k not in skip)
    if isinstance(value, Sequence):
        return sum(_amount(item) for item in value)
    return int(value)


def _turn_expenses(expenses_by_turn, turn):
    if not expenses_by_turn:
        return 0
    if isinstance(expenses_by_turn, Mapping):
        return _amount(expenses_by_turn.get(turn, expenses_by_turn.get(str(turn))))
    return sum(
        _amount(event)
        for event in expenses_by_turn
        if isinstance(event, Mapping) and int(event.get("turn", 0) or 0) == turn
    )


def _income(income_per_turn, turn):
    value = income_per_turn(turn) if callable(income_per_turn) else income_per_turn
    return int(value or 0)


def tech_entry_cost(current_htech, target_htech, base=BASE_TECH_COST):
    """MC needed to raise engine tech (0 when the target is already owned)."""
    return engine_policy._tech_upgrade_cost(current_htech, target_htech, base)


def tech_exit_cost(current_htech, target_htech):
    """MC recovered when giving up tech: VGA Planets refunds nothing."""
    return 0


def merlin_reserve_cost(
    current_htech=1,
    engine_id=1,
    engines_cost=1,
    h_tech=MERLIN_TECH,
    hull_mc=840,
    beams=8,
    beam_mc=1,
    n_engines=10,
):
    """Htech upgrade plus Merlin hull parts (``engines_cost`` per engine)."""
    htech = tech_entry_cost(current_htech, h_tech)
    build = int(hull_mc) + int(n_engines) * int(engines_cost) + int(beams) * int(beam_mc)
    return {
        "engine_id": int(engine_id), "htech": htech,
        "build": build, "total": htech + build,
    }


def ledger(start_credits, income_per_turn, expenses_by_turn=None, horizon=30):
    """Turn cash ledger: start/expenses/paid/deficit/income/end/affordable.

    ``income_per_turn`` is an int or callable; ``expenses_by_turn`` maps turns
    to credits, event mappings or lists of events.
    """
    balance = int(start_credits)
    rows = []
    for turn in range(1, int(horizon) + 1):
        start = balance
        due = _turn_expenses(expenses_by_turn, turn)
        paid = min(due, start) if start > 0 else 0
        income = _income(income_per_turn, turn)
        end = start - paid + income
        rows.append(
            {
                "turn": turn,
                "start": start,
                "expenses": due,
                "paid": paid,
                "deficit": due - paid,
                "income": income,
                "end": end,
                "affordable": due == paid,
            }
        )
        balance = end
    return rows


def earliest_affordable(
    start_credits,
    income_per_turn,
    cost,
    horizon=30,
    mandatory_events=None,
):
    """Earliest turn ``cost`` is payable after mandatory events (savings mode).

    Optional builds are skipped; an unpayable mandatory event returns ``None``.
    """
    balance = int(start_credits)
    for turn in range(1, int(horizon) + 1):
        due = _turn_expenses(mandatory_events, turn)
        if due > balance:
            return None
        balance -= due
        if balance >= int(cost):
            return turn
        balance += _income(income_per_turn, turn)
    return None


def engine_fleet_entry_cost(
    engines,
    fuel,
    current_etech,
    phase,
    role,
    count,
    required_warp,
    hull_mc,
    beam_mc,
    n_engines_per_hull=1,
    beams=1,
    etech_cap=10,
):
    """Cost of ``count`` hulls with the drive selected for role/phase.

    Selection happens at ``etech_cap``; tech cost upgrades from
    ``current_etech`` to the selected drive.
    """
    engine_id = engine_policy.select_engine(
        engines,
        fuel,
        etech_cap,
        phase,
        role,
        required_warp=required_warp,
        current_etech=current_etech,
        n_engines=n_engines_per_hull,
    )
    if not engine_id:
        raise ValueError("no eligible engine for role %r phase %r" % (role, phase))
    engine_tech, engine_cost = _drive(engines, engine_id)
    tech_cost = tech_entry_cost(current_etech, engine_tech)
    per_hull = (
        int(hull_mc) + int(n_engines_per_hull) * engine_cost + int(beams) * int(beam_mc)
    )
    fleet_cost = int(count) * per_hull
    return {
        "engine_id": int(engine_id),
        "engine_tech": engine_tech,
        "engine_cost": engine_cost,
        "tech_cost": tech_cost,
        "per_hull": per_hull,
        "fleet_cost": fleet_cost,
        "total": tech_cost + fleet_cost,
    }


def shortfall_and_delay(cost_cheap, cost_max, income_per_turn):
    """Net shortfall of the expensive plan and its payback time in turns."""
    shortfall = max(0, int(cost_max) - int(cost_cheap))
    income = int(income_per_turn or 0)
    if shortfall == 0:
        delay = 0
    elif income <= 0:
        delay = None
    else:
        delay = -(-shortfall // income)  # ceil
    return {"shortfall": shortfall, "delay_turns": delay}


def max_engine_merlin_delay(
    start_credits,
    income_per_turn,
    scouts=6,
    hull_mc=50,
    beam_mc=2,
    current_etech=1,
    cheap_engine_id=7,
    max_engine_id=9,
    engines=None,
    h_tech=MERLIN_TECH,
    merlin_hull_mc=840,
    merlin_beams=8,
    merlin_beam_mc=1,
    merlin_engines=10,
    merlin_engine_mc=1,
    horizon=30,
):
    """Compare six scouts on E7 with six scouts on E9 before Merlin.

    Both plans end with Merlin at Htech ``h_tech``.  E9 front-loads 2400 MC of
    tech and 780 MC of scout drives (3180), but the tech is shared with Merlin,
    so the net shortfall is 780 MC.  ``delay_turns`` is its payback time at
    ``income_per_turn`` (ceil(780/150) = 6 for s6004); ``cash_delay_turns``
    compares earliest_affordable turns and is 0 when start cash covers both.
    """
    engines = DEFAULT_ENGINES if engines is None else engines
    merlin_build = (
        int(merlin_hull_mc)
        + int(merlin_engines) * int(merlin_engine_mc)
        + int(merlin_beams) * int(merlin_beam_mc)
    )

    def plan(engine_id):
        engine_tech, engine_cost = _drive(engines, engine_id)
        scout_cost = int(hull_mc) + int(beam_mc) + engine_cost
        tech_cost = tech_entry_cost(current_etech, engine_tech)
        merlin_tech = tech_entry_cost(engine_tech, h_tech)
        scouts_cost = int(scouts) * scout_cost
        return {
            "engine_id": int(engine_id),
            "engine_tech": engine_tech,
            "engine_cost": engine_cost,
            "scout_cost": scout_cost,
            "tech_cost": tech_cost,
            "scouts_cost": scouts_cost,
            "merlin_tech_cost": merlin_tech,
            "merlin_build_cost": merlin_build,
            "total": tech_cost + scouts_cost + merlin_tech + merlin_build,
        }

    cheap = plan(cheap_engine_id)
    expensive = plan(max_engine_id)
    net = shortfall_and_delay(cheap["total"], expensive["total"], income_per_turn)
    upfront = (expensive["tech_cost"] - cheap["tech_cost"]) + (
        expensive["scouts_cost"] - cheap["scouts_cost"]
    )
    cheap_turn = earliest_affordable(
        start_credits, income_per_turn, cheap["total"], horizon
    )
    max_turn = earliest_affordable(
        start_credits, income_per_turn, expensive["total"], horizon
    )
    cash_delay = (
        max_turn - cheap_turn
        if cheap_turn is not None and max_turn is not None
        else None
    )
    return {
        "cheap": cheap,
        "max": expensive,
        "upfront_extra": upfront,
        "shortfall": net["shortfall"],
        "delay_turns": net["delay_turns"],
        "cash_delay_turns": cash_delay,
        "earliest_merlin_turn": {"cheap": cheap_turn, "max": max_turn},
    }
