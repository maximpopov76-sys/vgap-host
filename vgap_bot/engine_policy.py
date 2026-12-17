"""Pure engine-selection policy for VPA/PHost ship lists."""

from __future__ import annotations

from typing import Mapping, Sequence

MERLIN_ENGINE_ID = 1
MERLIN_ENGINE = MERLIN_ENGINE_ID

PHASE_RATIO_LIMITS = {1: 5.5, 2: 2.0, 3: 1.0}

DEFAULT_MIN_CRUISE_WARP = {
    "scout": 8,
    "colonizer": 8,
    "tug": 8,
    "transport": 9,
    "freighter": 9,
    "tanker": 9,
    "warship": 9,
    "medium_freighter": 9,
    "combat": 9,
    "carrier": 9,
}
MIN_CRUISE_WARP = DEFAULT_MIN_CRUISE_WARP

BASE_TECH_COST = 100


def _norm_role(role):
    return str(role).strip().lower().replace("-", "_").replace(" ", "_")


def _get(obj, *names):
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return None
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return None


def _tech(spec):
    value = _get(spec, "tech", "tech_level", "Tech")
    return int(value or 0)


def _cost(spec):
    value = _get(spec, "cost", "mc", "price")
    return int(value or 0)


def _minerals(spec):
    variants = (
        ("t", "d", "m"),
        ("trit", "dura", "moly"),
        ("tritanium", "duranium", "molybdenum"),
        ("T", "D", "M"),
    )
    for a, b, c in variants:
        va = _get(spec, a)
        vb = _get(spec, b)
        vc = _get(spec, c)
        if va is not None and vb is not None and vc is not None:
            return int(va or 0) + int(vb or 0) + int(vc or 0)
    return 0


def _fuel_for(fuel, engine_id):
    if isinstance(fuel, Mapping):
        if engine_id in fuel:
            return fuel[engine_id]
        try:
            if str(engine_id) in fuel:
                return fuel[str(engine_id)]
        except Exception:
            pass
        try:
            if int(engine_id) in fuel:
                return fuel[int(engine_id)]
        except (TypeError, ValueError):
            pass
        return None
    if isinstance(fuel, Sequence) and not isinstance(fuel, (str, bytes)):
        try:
            idx = int(engine_id) - 1
            if 0 <= idx < len(fuel):
                item = fuel[idx]
                if isinstance(item, Sequence) and not isinstance(item, (str, bytes)):
                    return item
        except (TypeError, ValueError):
            pass
    return None


def _all_fuel(fuel):
    if isinstance(fuel, Mapping):
        return dict(fuel)
    if isinstance(fuel, Sequence) and not isinstance(fuel, (str, bytes)):
        result = {}
        for idx, item in enumerate(fuel):
            if isinstance(item, Sequence) and not isinstance(item, (str, bytes)):
                result[idx + 1] = item
        return result
    return {}


def _engines_mapping(engines):
    if isinstance(engines, Mapping):
        return dict(engines)
    if isinstance(engines, Sequence) and not isinstance(engines, (str, bytes)):
        return {idx + 1: item for idx, item in enumerate(engines)}
    return {}


def min_cruise_warp(role, *, floors=None):
    merged = dict(DEFAULT_MIN_CRUISE_WARP)
    if floors:
        merged.update({str(k): int(v) for k, v in floors.items()})
    key = _norm_role(role)
    if key in merged:
        return int(merged[key])
    if "freighter" in key or "transport" in key or "tanker" in key:
        return int(merged.get("transport", 9))
    if "scout" in key or "colonizer" in key or "coloniser" in key:
        return int(merged.get("scout", 8))
    if "tug" in key:
        return int(merged.get("tug", 8))
    if "war" in key or "combat" in key:
        return int(merged.get("warship", 9))
    if "merlin" in key or "alchemy" in key:
        return 1
    return 9


def phase_ratio_limit(phase):
    if isinstance(phase, bool):
        raise ValueError("phase must not be bool")
    if isinstance(phase, int):
        if phase in PHASE_RATIO_LIMITS:
            return PHASE_RATIO_LIMITS[phase]
        return float(phase)
    if isinstance(phase, float):
        if phase in (1.0, 2.0, 3.0):
            return PHASE_RATIO_LIMITS[int(phase)]
        return float(phase)
    if isinstance(phase, str):
        s = phase.strip().lower().replace(" ", "").replace("-", "_")
        for prefix in ("phase_", "phase", "r_", "r", "p_"):
            if s.startswith(prefix):
                rest = s[len(prefix) :].lstrip("_")
                if rest:
                    s = rest
                    break
        if s.isdigit():
            n = int(s)
            if n in PHASE_RATIO_LIMITS:
                return PHASE_RATIO_LIMITS[n]
            return float(n)
    if isinstance(phase, Mapping) and "ratio" in phase:
        return float(phase["ratio"])
    raise ValueError("unknown phase %r" % (phase,))


def ratio9(engine_id, fuel):
    allf = _all_fuel(fuel)
    ef = _fuel_for(fuel, engine_id)
    if ef is None or len(ef) < 9:
        return float("inf")
    numerator = float(ef[8])
    values = [
        seq[8] for seq in allf.values() if isinstance(seq, Sequence) and len(seq) >= 9
    ]
    if not values:
        return float("inf")
    denom = min(float(v) for v in values)
    if denom == 0:
        return float("inf")
    return numerator / denom


def efficiency_ratio(engine_id, fuel, warp=9):
    allf = _all_fuel(fuel)
    ef = _fuel_for(fuel, engine_id)
    if ef is None or len(ef) < warp:
        return float("inf")
    numerator = float(ef[warp - 1])
    values = [
        seq[warp - 1]
        for seq in allf.values()
        if isinstance(seq, Sequence) and len(seq) >= warp
    ]
    if not values:
        return float("inf")
    denom = min(float(v) for v in values)
    if denom == 0:
        return float("inf")
    return numerator / denom


def warp_cap(engine_id, fuel, limit):
    R = limit
    if isinstance(limit, str):
        try:
            R = float(limit)
        except ValueError:
            try:
                R = phase_ratio_limit(limit)
            except ValueError:
                R = limit
    try:
        R = float(R)
    except (TypeError, ValueError):
        pass
    allf = _all_fuel(fuel)
    ef = _fuel_for(fuel, engine_id)
    if ef is None:
        return 0
    ef = list(ef)
    cap = 0
    for W in range(2, 10):
        idx = W - 1
        if idx >= len(ef):
            break
        col = [
            seq[idx]
            for seq in allf.values()
            if isinstance(seq, Sequence) and len(seq) > idx
        ]
        if not col:
            break
        denom = min(float(v) for v in col)
        if denom == 0:
            continue
        fuel_e = float(ef[idx])
        ratio = fuel_e / denom
        if ratio <= float(R):
            cap = W
    return cap


def _tech_upgrade_cost(current_etech, new_tech, base=BASE_TECH_COST):
    old = int(current_etech or 0)
    new = int(new_tech or 0)
    if new <= old:
        return 0
    return base * ((new - 1) * new - (old - 1) * old) // 2


def entry_cost(*args, **kwargs):
    engines = kwargs.get("engines")
    fuel = kwargs.get("fuel")
    engine = kwargs.get("engine")
    engine_id = kwargs.get("engine_id")
    current_etech = kwargs.get(
        "current_etech", kwargs.get("etech", kwargs.get("tech", kwargs.get("current")))
    )
    n_engines = kwargs.get("n_engines", kwargs.get("count", 1))
    base = kwargs.get(
        "base_tech_cost",
        kwargs.get("tech_cost_base", kwargs.get("BaseTechCost", BASE_TECH_COST)),
    )

    positional = list(args)
    if positional and engine is None and engine_id is None and engines is None:
        first = positional[0]
        if not isinstance(first, Mapping) and not (
            isinstance(first, Sequence) and not isinstance(first, (str, bytes))
        ):
            engine = first
            positional = positional[1:]
        elif (
            isinstance(first, Mapping)
            and "tech" in first
            and "cost" in first
            and len(first) < 20
        ):
            engine = first
            positional = positional[1:]

    if (
        engines is None
        and len(positional) >= 1
        and isinstance(positional[0], Mapping)
        and not (
            isinstance(positional[0], Sequence)
            and not isinstance(positional[0], (str, bytes))
        )
    ):
        engines = positional.pop(0)

    if fuel is None and len(positional) >= 1 and isinstance(positional[0], Mapping):
        sample = None
        if positional[0]:
            try:
                sample = next(iter(positional[0].values()))
            except Exception:
                sample = None
        if isinstance(sample, Sequence) and not isinstance(sample, (str, bytes)):
            fuel = positional.pop(0)

    if engine_id is None and engine is None and positional:
        first = positional[0]
        if (
            isinstance(first, Mapping)
            and "tech" in first
            and "cost" in first
            and len(first) < 20
        ):
            engine = positional.pop(0)
        else:
            try:
                engine_id = int(first)
                positional.pop(0)
            except (TypeError, ValueError):
                pass

    if current_etech is None and positional:
        try:
            current_etech = int(positional.pop(0))
        except (TypeError, ValueError):
            pass
    if len(positional) >= 1:
        try:
            n_engines = int(positional.pop(0))
        except (TypeError, ValueError):
            pass

    if engine is None and engine_id is not None:
        emap = _engines_mapping(engines) if engines is not None else {}
        if engine_id in emap:
            engine = emap[engine_id]
        else:
            # try int key
            try:
                if int(engine_id) in emap:
                    engine = emap[int(engine_id)]
            except (TypeError, ValueError):
                pass
    if (
        engine is None
        and engines is not None
        and not isinstance(engines, Mapping)
        and not isinstance(engines, Sequence)
    ):
        engine = engines
    if engine is None:
        return 0

    new_tech = _tech(engine)
    cost = _cost(engine)
    if current_etech is None:
        current_etech = 0
    upgrade = _tech_upgrade_cost(current_etech, new_tech, int(base or BASE_TECH_COST))
    return int(upgrade) + int(n_engines or 1) * int(cost)


class _EngineIdList(list):
    """List that compares equal to a tuple with the same elements."""

    def __eq__(self, other):
        if isinstance(other, (list, tuple)):
            return list(self) == list(other)
        return super().__eq__(other)


def _eligible_list(
    engines, fuel, tech, phase, role, *, required_warp=None, max_cost=None, **kwargs
):
    emap = _engines_mapping(engines)
    floors = kwargs.get(
        "floors", kwargs.get("min_cruise_warp_map", kwargs.get("min_cruise_warp"))
    )
    merlin_id = kwargs.get(
        "merlin_engine_id", kwargs.get("merlin_id", MERLIN_ENGINE_ID)
    )

    role_norm = _norm_role(role)
    if "merlin" in role_norm or "alchemy" in role_norm:
        result = []
        spec = emap.get(merlin_id)
        if spec is not None and _tech(spec) <= int(tech):
            if max_cost is None or _cost(spec) <= int(max_cost):
                result.append(int(merlin_id))
        return result

    R = phase_ratio_limit(phase)
    floor_role = min_cruise_warp(
        role, floors=floors if isinstance(floors, Mapping) else None
    )
    effective_floor = max(int(floor_role), int(required_warp or 0))

    candidates = []
    for eid, spec in emap.items():
        if _tech(spec) > int(tech):
            continue
        if max_cost is not None and _cost(spec) > int(max_cost):
            continue
        cap = warp_cap(eid, fuel, R)
        if cap < effective_floor:
            continue
        candidates.append(int(eid))
    candidates.sort()
    return candidates


def eligible_engines(
    engines, fuel, tech, phase, role, *, required_warp=None, max_cost=None, **kwargs
):
    return _eligible_list(
        engines,
        fuel,
        tech,
        phase,
        role,
        required_warp=required_warp,
        max_cost=max_cost,
        **kwargs,
    )


def select_engine(
    engines,
    fuel,
    tech,
    phase,
    role,
    *,
    required_warp=None,
    max_cost=None,
    current_etech=None,
    etech=None,
    n_engines=1,
    **kwargs,
):
    if current_etech is None:
        current_etech = (
            etech
            if etech is not None
            else kwargs.get("current_etech", kwargs.get("etech", tech))
        )
    if n_engines is None:
        n_engines = kwargs.get("n_engines", 1)
    n_engines = int(n_engines or 1)
    floors = kwargs.get("floors", kwargs.get("min_cruise_warp_map"))
    merlin_id = kwargs.get(
        "merlin_engine_id", kwargs.get("merlin_id", MERLIN_ENGINE_ID)
    )

    emap = _engines_mapping(engines)
    extra = {
        k: v
        for k, v in kwargs.items()
        if k not in ("floors", "min_cruise_warp_map", "merlin_engine_id", "merlin_id")
    }
    eligible = eligible_engines(
        engines,
        fuel,
        tech,
        phase,
        role,
        required_warp=required_warp,
        max_cost=max_cost,
        floors=floors,
        merlin_engine_id=merlin_id,
        **extra,
    )
    if max_cost is not None:
        filtered = []
        for eid in eligible:
            ec = entry_cost(emap, eid, current_etech, n_engines)
            if ec <= int(max_cost):
                filtered.append(eid)
        eligible = filtered
    if not eligible:
        return 0

    def key(eid):
        spec = emap.get(eid)
        ec = entry_cost(emap, eid, current_etech, n_engines)
        minerals = _minerals(spec)
        r9 = ratio9(eid, fuel)
        return (ec, minerals, r9, eid)

    best = min(eligible, key=key)
    return int(best)


def merlin_engine_id():
    return MERLIN_ENGINE_ID
