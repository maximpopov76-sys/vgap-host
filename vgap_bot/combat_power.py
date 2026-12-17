"""Combat power of hulls, fleets and planet targets.

The estimate is deliberately simple and data driven: the hull, beam and
torpedo tables of :mod:`vgap_bot.military` (or a caller supplied copy) are
turned into one comparable number.

Formula (``combat-v1``)::

    beam_power  = max_{spec.tech <= hull.tech} (spec.kill + spec.expl) / 16
    torp_power  = max_{spec.tech <= hull.tech} (spec.kill + spec.damage) / 16
    offense     = weapon*beam_power + torp*torp_power + bays*(bay_power/16)
    durability  = (max(1, mass)/100)**0.75 * (1 + 0.04*(hull.tech-1))
    ship_power  = offense * durability * special_factor

16 is the X-Ray Laser normalizer of the standard beam list: a hull that can
only mount the X-Ray Laser has ``beam_power == 1.0``.  When no component is
available at the hull's tech level the normalizer itself is used as the
fallback, so the rating stays ``1.0`` instead of becoming zero.

An unarmed hull (no beam slots, no torpedo tubes, no fighter bays) has ship
power 0: mass is durability, never a weapon.  Economic support hulls
(alchemy, refinery, terraformer) keep their guns but are scaled by
:attr:`CombatPolicy.special_support` because they are not warships.

The planet weights in :data:`PLANET_THREAT_WEIGHTS` are a provisional
estimate of a planet's defensive strength, not a VCR model; callers may pass
their own weights to :func:`threat_power`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Any, Iterable, Mapping

from .hullfunc import ECONOMY_FUNCTIONS, TERRAFORM_FUNCTIONS

#: Version string of the weight set, stored in :meth:`CombatPolicy.weights`.
COMBAT_POLICY_VERSION = "combat-v1"

#: Roles that mark a hull as an economic support ship.  The numeric value is
#: the nominal discount; :attr:`CombatPolicy.special_support` is the value
#: actually applied, so a game can tune it.
SPECIAL_ROLE_FACTORS: dict[str, float] = {
    "alchemy": 0.3,
    "advanced_refinery": 0.3,
    "refinery": 0.3,
    "terraformer": 0.3,
    "terraform": 0.3,
}

#: Provisional weights of a planet's defensive strength: base defence points,
#: fighters and defence posts.  This is an estimate for force comparison, not
#: a combat resolution model; :func:`threat_power` accepts an override.
PLANET_THREAT_WEIGHTS: dict[str, float] = {
    "base_defense": 1.0,
    "fighters": 3.0,
    "defposts": 0.05,
}


@dataclass(frozen=True)
class CombatPolicy:
    """Tunable weights of the combat power formula (``combat-v1``)."""

    beam_norm: float = 16.0
    torp_norm: float = 16.0
    bay_power: float = 24.0
    mass_scale: float = 100.0
    mass_exp: float = 0.75
    tech_bonus: float = 0.04
    special_support: float = 0.3
    defend_ratio: float = 1.5
    avoid_ratio: float = 0.75

    def weights(self) -> dict[str, float | str]:
        """JSON-serializable weight set (field order is stable)."""
        return {
            "version": COMBAT_POLICY_VERSION,
            "beam_norm": self.beam_norm,
            "torp_norm": self.torp_norm,
            "bay_power": self.bay_power,
            "mass_scale": self.mass_scale,
            "mass_exp": self.mass_exp,
            "tech_bonus": self.tech_bonus,
            "special_support": self.special_support,
            "defend_ratio": self.defend_ratio,
            "avoid_ratio": self.avoid_ratio,
        }

    def as_dict(self) -> dict[str, float | str]:
        """Alias of :meth:`weights`."""
        return self.weights()

    @classmethod
    def from_weights(cls, weights: Mapping[str, Any]) -> "CombatPolicy":
        """Build a policy from a weights mapping.

        Unknown keys (including ``version``) are ignored, so a stored weight
        set from another policy version can still be loaded field by field.
        """
        known = {entry.name for entry in fields(cls)}
        values = {key: float(value) for key, value in weights.items() if key in known}
        return cls(**values)


# ---------------------------------------------------------------------------
# Ship list access (lazy: military owns mutable global tables)
# ---------------------------------------------------------------------------
def _military():
    """The military module, imported on first use to keep this module pure."""
    from . import military

    return military


def _hull_spec(hull: Any, hulls: Mapping[int, Any] | None = None) -> Any:
    """Resolve a hull id against *hulls* (or the current military table)."""
    if isinstance(hull, int):
        table = hulls if hulls is not None else _military().HULLS
        return table.get(hull)
    return hull


def _spec_values(specs: Any) -> tuple:
    """Component specs as a tuple: accepts a mapping, an iterable or one spec."""
    if specs is None:
        return ()
    if isinstance(specs, Mapping):
        return tuple(specs.values())
    if hasattr(specs, "tech"):
        return (specs,)
    try:
        return tuple(specs)
    except TypeError:
        return ()


def _spec_tech(spec: Any) -> int:
    try:
        return int(getattr(spec, "tech", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _spec_attack(spec: Any, *, torpedo: bool = False) -> float:
    """kill + damage of one component.

    Beam specs carry ``kill``/``expl``.  Torpedo specs may carry either
    ``kill``/``damage`` (a future parser) or ``kill``/``expl`` (the current
    :class:`vgap_bot.military.ComponentSpec`), so the damage field falls back
    to ``expl``.
    """
    kill = float(getattr(spec, "kill", 0) or 0)
    if torpedo:
        damage = getattr(spec, "damage", None)
        if damage is None:
            damage = getattr(spec, "expl", 0)
    else:
        damage = getattr(spec, "expl", 0)
    return kill + float(damage or 0)


def _component_rating(
    hull_tech: int,
    specs: Any,
    norm: float,
    *,
    torpedo: bool = False,
) -> float:
    """Best usable component attack divided by *norm* (1.0 as fallback)."""
    if norm <= 0:
        return 0.0
    best: float | None = None
    for spec in _spec_values(specs):
        if _spec_tech(spec) > hull_tech:
            continue
        attack = _spec_attack(spec, torpedo=torpedo)
        if best is None or attack > best:
            best = attack
    if best is None:
        best = float(norm)
    return best / float(norm)


# ---------------------------------------------------------------------------
# Ratings
# ---------------------------------------------------------------------------
def beam_rating(
    hull: Any, beams: Any = None, policy: CombatPolicy | None = None
) -> float:
    """Beam rating of *hull*: best beam at its tech, divided by the norm.

    *hull* may be a hull id or a hull spec object with ``tech``.
    *beams* defaults to :data:`vgap_bot.military.BEAMS`.
    """
    policy = policy or CombatPolicy()
    spec = _hull_spec(hull)
    if spec is None:
        return 0.0
    if beams is None:
        beams = _military().BEAMS
    return _component_rating(
        int(getattr(spec, "tech", 0) or 0), beams, policy.beam_norm
    )


def torp_rating(
    hull: Any, torps: Any = None, policy: CombatPolicy | None = None
) -> float:
    """Torpedo rating of *hull*: best torpedo at its tech, over the norm.

    *hull* may be a hull id or a hull spec object with ``tech``.
    *torps* defaults to :data:`vgap_bot.military.TORPS`.
    """
    policy = policy or CombatPolicy()
    spec = _hull_spec(hull)
    if spec is None:
        return 0.0
    if torps is None:
        torps = _military().TORPS
    return _component_rating(
        int(getattr(spec, "tech", 0) or 0),
        torps,
        policy.torp_norm,
        torpedo=True,
    )


def _support_role(role: str) -> str:
    """Normalized support role of *role* or an empty string."""
    text = str(role or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not text:
        return ""
    for key in SPECIAL_ROLE_FACTORS:
        if key in text:
            return key
    return ""


def special_factor(
    role: str = "",
    functions: Iterable[int] = (),
    policy: CombatPolicy | None = None,
) -> float:
    """Combat discount of a support hull: 1.0 normally, the support factor
    for alchemy/refinery/terraformer hulls."""
    policy = policy or CombatPolicy()
    if _support_role(role):
        return policy.special_support
    if set(functions) & (ECONOMY_FUNCTIONS | TERRAFORM_FUNCTIONS):
        return policy.special_support
    return 1.0


def _durability(spec: Any, policy: CombatPolicy) -> float:
    mass = float(getattr(spec, "mass", 0) or 0)
    tech = float(getattr(spec, "tech", 1) or 1)
    return (max(1.0, mass) / policy.mass_scale) ** policy.mass_exp * (
        1.0 + policy.tech_bonus * (tech - 1.0)
    )


def ship_power(
    hull_id: Any,
    *,
    hulls: Mapping[int, Any] | None = None,
    beams: Any = None,
    torps: Any = None,
    role: str = "",
    policy: CombatPolicy | None = None,
) -> float:
    """Combat power of one hull.

    The hull, beam and torpedo tables default to the current
    :mod:`vgap_bot.military` ship list; passing them keeps the call
    independent of the mutable globals.  *role* names a support role (for
    example ``"alchemy"``) when the hull functions of the current list are
    not the right source.
    """
    policy = policy or CombatPolicy()
    spec = _hull_spec(hull_id, hulls)
    if spec is None:
        return 0.0

    weapon = int(getattr(spec, "weapon", 0) or 0)
    torp = int(getattr(spec, "torp", 0) or 0)
    bays = int(getattr(spec, "bays", 0) or 0)
    if weapon == 0 and torp == 0 and bays == 0:
        return 0.0

    offense = 0.0
    if weapon:
        offense += weapon * beam_rating(spec, beams, policy)
    if torp:
        offense += torp * torp_rating(spec, torps, policy)
    if bays:
        bay_rating = policy.bay_power / policy.beam_norm if policy.beam_norm else 0.0
        offense += bays * bay_rating

    functions = getattr(spec, "functions", None)
    if functions is None:
        hull_key = getattr(spec, "id", hull_id)
        if role or not isinstance(hull_key, int):
            functions = ()
        else:
            functions = _military().hull_functions(hull_key)

    return offense * _durability(spec, policy) * special_factor(role, functions, policy)


# ---------------------------------------------------------------------------
# Targets, fleets and decisions
# ---------------------------------------------------------------------------
def _field(target: Any, name: str, default: Any = None) -> Any:
    """Read *name* from a mapping or an object (never returns ``None``)."""
    if isinstance(target, Mapping):
        value = target.get(name, default)
    else:
        value = getattr(target, name, default)
    return default if value is None else value


def _planet_defense(target: Any) -> tuple[float, float, float]:
    """(base defence, fighters, defence posts) of a planet-like target."""
    base = _field(target, "base", None)
    defense = _field(target, "defense", None)
    if defense is None and base is not None:
        defense = _field(base, "defense", 0)
    fighters = _field(target, "fighters", None)
    if fighters is None and base is not None:
        fighters = _field(base, "fighters", 0)
    defposts = _field(target, "defposts", None)
    if defposts is None:
        planet = _field(target, "planet", None)
        defposts = _field(planet, "defposts", 0) if planet is not None else 0
    return float(defense or 0), float(fighters or 0), float(defposts or 0)


def threat_power(
    target: Any,
    *,
    hulls: Mapping[int, Any] | None = None,
    beams: Any = None,
    torps: Any = None,
    role: str = "",
    policy: CombatPolicy | None = None,
    weights: Mapping[str, float] | None = None,
) -> float:
    """Combat power of a target contact.

    A ship target (``hull > 0``) is rated with :func:`ship_power`.  A planet
    target (``hull == 0``) is a defensive estimate from its base defence,
    fighters and defence posts with :data:`PLANET_THREAT_WEIGHTS` (or the
    *weights* override); a target without those fields is worth 0.
    """
    policy = policy or CombatPolicy()
    hull = int(_field(target, "hull", 0) or 0)
    if hull > 0:
        return ship_power(
            hull,
            hulls=hulls,
            beams=beams,
            torps=torps,
            role=role,
            policy=policy,
        )

    table = dict(PLANET_THREAT_WEIGHTS)
    if weights:
        table.update(
            {key: float(value) for key, value in weights.items() if key in table}
        )
    defense, fighters, defposts = _planet_defense(target)
    return (
        table["base_defense"] * defense
        + table["fighters"] * fighters
        + table["defposts"] * defposts
    )


def _hull_id(item: Any) -> int:
    """Hull id of a ship id, hull spec, ship record or mapping."""
    if isinstance(item, int):
        return item
    for name in ("hull", "hull_id", "id"):
        value = _field(item, name, None)
        if value is not None:
            return int(value)
    return 0


def fleet_power(
    ship_ids_or_specs: Iterable[Any],
    *,
    hulls: Mapping[int, Any] | None = None,
    beams: Any = None,
    torps: Any = None,
    policy: CombatPolicy | None = None,
) -> float:
    """Sum of :func:`ship_power` over ship ids or ship/spec records."""
    total = 0.0
    for item in ship_ids_or_specs:
        hull_id = _hull_id(item)
        if hull_id <= 0:
            continue
        role = "" if isinstance(item, int) else str(_field(item, "role", "") or "")
        total += ship_power(
            hull_id,
            hulls=hulls,
            beams=beams,
            torps=torps,
            role=role,
            policy=policy,
        )
    return total


def force_ratio(friendly_power: float, enemy_power: float) -> float:
    """Friendly/enemy power ratio.

    A non-positive enemy power means there is nothing to fight: the ratio is
    infinite when we have power and 1.0 when both sides are empty.
    """
    friendly = max(0.0, float(friendly_power))
    enemy = max(0.0, float(enemy_power))
    if enemy <= 0.0:
        return math.inf if friendly > 0.0 else 1.0
    return friendly / enemy


def evac_decision(
    friendly_power: float,
    enemy_power: float,
    policy: CombatPolicy | None = None,
) -> str:
    """What to do with the local force: ``defend``, ``avoid`` or ``evac``.

    Thresholds: defend at a ratio of at least ``defend_ratio`` (1.5), evac
    below ``avoid_ratio`` (0.75), avoid in between.
    """
    policy = policy or CombatPolicy()
    ratio = force_ratio(friendly_power, enemy_power)
    if ratio >= policy.defend_ratio:
        return "defend"
    if ratio < policy.avoid_ratio:
        return "evac"
    return "avoid"


__all__ = [
    "COMBAT_POLICY_VERSION",
    "PLANET_THREAT_WEIGHTS",
    "SPECIAL_ROLE_FACTORS",
    "CombatPolicy",
    "beam_rating",
    "evac_decision",
    "fleet_power",
    "force_ratio",
    "ship_power",
    "special_factor",
    "threat_power",
    "torp_rating",
]
