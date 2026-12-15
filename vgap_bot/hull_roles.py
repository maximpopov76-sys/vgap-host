"""Hull roles derived from the game's own ship list.

A ship list is not only a table of hulls: it decides what the empire can
build and therefore how the bot should play.  This module reads the three
files that describe a ship list -- ``hullspec.dat``, ``engspec.dat`` and
``truehull.dat`` -- plus the optional ``HULLFUNC.TXT`` and turns them into a
:class:`HullProfile`: one record per hull with its stats, the races that may
build it and the special hull functions, and a multi-role analysis on top.

Nothing here is keyed on a hull number or a hull name.  A custom ship list
may move a hull to another slot, rename it or drop it; the profile is built
from the files of the current game and every query answers from that data.

Roles
-----
A hull can have several roles at once -- a big hold on a cheap hull is a
scout *and* a transport, an armed hull with cargo space is a combat ship
*and* a freighter.  :meth:`HullProfile.roles` returns ``role -> score``
with scores in ``0..1``:

``scout``
    Long legs, light mass, cheap: explores and carries a little cargo.
``colonizer``
    Cargo space plus range: can drop colonists on a new world.
``transport``
    The hold is the point: minerals, supplies and colonists (the freighter
    role).
``tanker``
    A big fuel tank: refuels other ships.
``combat``
    Weapons (beams, torpedo tubes, fighter bays) and technology.
``carrier``
    The hull has fighter bays (a HULLSPEC property).
``alchemy``, ``refinery``, ``tow``, ``cloaker``
    The hull function is assigned to the hull in ``HULLFUNC.TXT`` (or by the
    PHost defaults when the file is absent).
``fuel-efficient``
    Low fuel burn per light year with the best engine the hull can mount.

Scores are relative to the ship list being analysed: every attribute is
ranked inside the list, so a hold is "big" when it is big *in this list*
and the same hull can score differently in two games.  Capability roles
(carrier, alchemy, refinery, tow, cloaker) are binary: the data either
grants the ability or it does not.  Graded roles are documented weighted
geometric means of those ranks; see :data:`ROLE_FACTORS`.

Phases
------
Strategy code should not name hulls.  It names a *phase* and asks which
roles that phase needs (:func:`roles_needed`) and which hulls of the
current profile provide them best (:func:`hulls_for_phase`)::

    profile = load_profile(world)
    for choice in hulls_for_phase(
        "initial-expansion", profile=profile, race=world.player
    ):
        ...  # choice.hull_id, choice.roles, choice.engine

Planner integration
-------------------
* :mod:`vgap_bot.military` -- after building/loading the profile, ask
  ``profile.roles(ship.hull)`` for ``combat``/``carrier``/``cloaker``/``tow``
  and ``hulls_for_phase("war")`` when a starbase may build a warship.
  ``profile.recommended_engine(hull, "combat", max_tech=base.Etech)`` picks
  the engine that fits the base's engine tech.
* :mod:`vgap_bot.expansion` -- ``hulls_for_phase("initial-expansion")`` for
  the first wave and ``hulls_for_phase("expansion")`` later; a hull that has
  both ``scout`` and ``colonizer`` can be sent alone, one that has only one
  of them needs a partner.
* :mod:`vgap_bot.economy` -- ``hulls_for_phase("logistics")`` for cargo
  hulls, ``hulls_for_phase("economy")`` for alchemy/refinery ships and
  ``profile.roles(hull)["tanker"]`` to pick a fuel carrier.

The profile never depends on the turn, the player's economy or the map, so
it is computed once per ship list and cached.  The cache key is an MD5
fingerprint of the three binary files (plus a digest of the parsed hull
functions, so editing ``HULLFUNC.TXT`` also invalidates it).  The first call
-- normally on turn 1 -- writes ``hull-profile.json`` next to the RST (or a
per-fingerprint file in the global cache when there is no RST path), and
every later turn reads it back instead of re-analysing the list.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .hullfunc import (
    CLOAK_FUNCTIONS,
    FUNC_ADVANCED_REFINERY,
    FUNC_ALCHEMY,
    FUNC_LEVEL2_TOW,
    FUNC_REFINERY,
    FUNC_TOW,
    find_hullfunc,
    load_hullfunc,
)
from .model import RstFile
from .world import World

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------
#: Schema version of the JSON cache.  Bump it when the payload changes.
SCHEMA_VERSION = 1

#: Name of the cache file written next to the RST.
CACHE_FILE_NAME = "hull-profile.json"

#: Every role the profile can report, in a stable order.
ROLES: tuple[str, ...] = (
    "scout",
    "colonizer",
    "transport",
    "tanker",
    "combat",
    "carrier",
    "alchemy",
    "refinery",
    "tow",
    "cloaker",
    "fuel-efficient",
)

#: Default cutoff of :meth:`HullProfile.roles`.  Every attribute is ranked
#: inside the list and floored at :data:`PERCENTILE_FLOOR`, so the median
#: hull has ~0.625 per factor: 0.6 keeps roles that are at least average in
#: every attribute they need.  Callers may pass ``min_score=0`` to see all.
ROLE_MIN_SCORE = 0.6

#: Role weights of the graded roles (each table sums to 1).  The factors are
#: rank-normalised hull attributes of the current list, never game constants:
#:
#: ``cargo``     percentile of the hold
#: ``fuel``      percentile of the fuel tank
#: ``power``     percentile of the firepower
#: ``light``     percentile of the mass, inverted (lighter is better)
#: ``cheap``     percentile of the cost, inverted (cheaper is better)
#: ``tech``      percentile of the hull tech level
#: ``efficiency`` percentile of the fuel burn per light year, inverted
ROLE_FACTORS: dict[str, dict[str, float]] = {
    "scout": {
        "efficiency": 0.35,
        "fuel": 0.25,
        "light": 0.25,
        "cheap": 0.15,
    },
    "colonizer": {
        "cargo": 0.45,
        "efficiency": 0.20,
        "fuel": 0.20,
        "cheap": 0.15,
    },
    "transport": {
        "cargo": 0.60,
        "fuel": 0.15,
        "efficiency": 0.10,
        "cheap": 0.15,
    },
    "tanker": {
        "fuel": 0.80,
        "efficiency": 0.20,
    },
    "combat": {
        "power": 0.70,
        "tech": 0.30,
    },
    "fuel-efficient": {
        "efficiency": 0.70,
        "fuel": 0.30,
    },
}

#: Warp a role normally flies at.  It only decides which engine fuel value
#: :meth:`HullProfile.engine_choices` compares -- the engine data itself
#: comes from ``engspec.dat``.
ROLE_CRUISE_WARP: dict[str, int] = {
    "scout": 9,
    "colonizer": 6,
    "transport": 6,
    "tanker": 6,
    "combat": 9,
    "carrier": 9,
    "alchemy": 4,
    "refinery": 4,
    "tow": 4,
    "cloaker": 6,
    "fuel-efficient": 6,
}

#: Strategy phases and the roles they need.  The order is priority order:
#: the first role is the one a hull should provide best.
PHASE_ROLES: dict[str, tuple[str, ...]] = {
    "initial-recon": ("scout",),
    "initial-expansion": ("scout", "colonizer"),
    "expansion": ("colonizer", "transport"),
    "logistics": ("transport", "tanker"),
    "war": ("combat", "carrier", "cloaker"),
    "economy": ("transport", "alchemy", "refinery"),
    "towing": ("tow",),
    "fuel": ("tanker", "fuel-efficient"),
}

#: All known phase names.
PHASES: tuple[str, ...] = tuple(PHASE_ROLES)

_SHIPLIST_FILES = ("hullspec.dat", "engspec.dat", "truehull.dat")


class HullProfileError(ValueError):
    """The ship list is missing or cannot be parsed."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class EngineSpec:
    """One engine from ``engspec.dat`` (name, cost, mass and fuel table)."""

    id: int
    name: str
    tech: int
    cost: int
    t: int
    d: int
    m: int
    fuel: tuple[int, ...]

    def fuel_at(self, warp: int) -> int:
        """Fuel factor for *warp* (PHost indexes the table by warp - 1)."""
        if not self.fuel:
            return 0
        warp = max(1, min(len(self.fuel), int(warp)))
        return self.fuel[warp - 1]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "tech": self.tech,
            "cost": self.cost,
            "t": self.t,
            "d": self.d,
            "m": self.m,
            "fuel": list(self.fuel),
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> "EngineSpec":
        return cls(
            id=int(data["id"]),
            name=str(data["name"]),
            tech=int(data["tech"]),
            cost=int(data["cost"]),
            t=int(data["t"]),
            d=int(data["d"]),
            m=int(data["m"]),
            fuel=tuple(int(value) for value in data["fuel"]),
        )


@dataclass(frozen=True)
class HullInfo:
    """One hull of the ship list with its functions and race availability."""

    id: int
    name: str
    mass: int
    tech: int
    cargo: int
    bays: int
    tubes: int
    beams: int
    engines: int
    cost: int
    t: int
    d: int
    m: int
    fuel: int
    #: 1-based race/player seats whose TRUEHULL row contains this hull.
    races: tuple[int, ...] = ()
    #: ``(function id, race mask)`` pairs from HULLFUNC.TXT.
    functions: tuple[tuple[int, int], ...] = ()

    @property
    def firepower(self) -> int:
        """Romulus-style firepower: beams + 2*tubes + 3*bays."""
        return self.beams + 2 * self.tubes + 3 * self.bays

    def function_ids(self, race: int = 0) -> frozenset[int]:
        """Functions available to *race* (0 = every race)."""
        return frozenset(
            function
            for function, mask in self.functions
            if mask and (race <= 0 or mask & (1 << race))
        )

    def has_function(self, function: int, race: int = 0) -> bool:
        return function in self.function_ids(race)

    def has_any(self, functions: Iterable[int], race: int = 0) -> bool:
        present = self.function_ids(race)
        return any(function in present for function in functions)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "mass": self.mass,
            "tech": self.tech,
            "cargo": self.cargo,
            "bays": self.bays,
            "tubes": self.tubes,
            "beams": self.beams,
            "engines": self.engines,
            "cost": self.cost,
            "t": self.t,
            "d": self.d,
            "m": self.m,
            "fuel": self.fuel,
            "races": list(self.races),
            "functions": [list(entry) for entry in self.functions],
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> "HullInfo":
        return cls(
            id=int(data["id"]),
            name=str(data["name"]),
            mass=int(data["mass"]),
            tech=int(data["tech"]),
            cargo=int(data["cargo"]),
            bays=int(data["bays"]),
            tubes=int(data["tubes"]),
            beams=int(data["beams"]),
            engines=int(data["engines"]),
            cost=int(data["cost"]),
            t=int(data["t"]),
            d=int(data["d"]),
            m=int(data["m"]),
            fuel=int(data["fuel"]),
            races=tuple(int(race) for race in data.get("races", ())),
            functions=tuple(
                (int(function), int(mask))
                for function, mask in data.get("functions", ())
            ),
        )


@dataclass(frozen=True)
class HullChoice:
    """A hull suggested for a phase, with the roles that matched."""

    hull_id: int
    name: str
    score: float
    roles: tuple[tuple[str, float], ...]
    engine: int | None = None

    def role_score(self, role: str) -> float:
        for name, score in self.roles:
            if name == role:
                return score
        return 0.0

    @property
    def role_names(self) -> tuple[str, ...]:
        return tuple(role for role, _score in self.roles)


@dataclass(frozen=True)
class HullProfile:
    """The analysed ship list.

    Build it with :func:`load_profile`; the constructor is public mainly for
    cache round-trips (:meth:`from_dict`).
    """

    fingerprint: str
    hullfunc_digest: str
    source: str | None
    hulls: Mapping[int, HullInfo]
    engines: Mapping[int, EngineSpec]
    race_hulls: Mapping[int, tuple[int, ...]]
    #: Hull id -> normalised attribute factors (see :func:`_compute_factors`).
    factors: Mapping[int, Mapping[str, float]]

    # -- lookups --------------------------------------------------------
    def hull(self, hull_id: int) -> HullInfo | None:
        return self.hulls.get(int(hull_id))

    def engine(self, engine_id: int) -> EngineSpec | None:
        return self.engines.get(int(engine_id))

    def races_for(self, hull_id: int) -> tuple[int, ...]:
        hull = self.hull(hull_id)
        return hull.races if hull is not None else ()

    def can_build(self, hull_id: int, race: int) -> bool:
        """True when *race* has the hull in its TRUEHULL row."""
        hull = self.hull(hull_id)
        if hull is None:
            return False
        if race <= 0:
            return bool(hull.races)
        return race in hull.races

    # -- role queries ---------------------------------------------------
    def roles(
        self,
        hull_id: int,
        *,
        race: int = 0,
        min_score: float | None = None,
    ) -> dict[str, float]:
        """``role -> score`` of one hull.

        A hull can appear under several roles at once (multi-role); the
        scores are independent, not shares of one budget.

        *race* filters hull functions by their race mask (0 = all races);
        *min_score* defaults to :data:`ROLE_MIN_SCORE`.
        """
        hull = self.hull(hull_id)
        if hull is None:
            return {}
        threshold = ROLE_MIN_SCORE if min_score is None else float(min_score)
        result: dict[str, float] = {}
        for role in ROLES:
            score = self.role_score(hull_id, role, race=race)
            if score >= threshold:
                result[role] = round(score, 6)
        return result

    def role_score(self, hull_id: int, role: str, *, race: int = 0) -> float:
        """Unfiltered score of one role (0 when the hull cannot do it)."""
        hull = self.hull(hull_id)
        if hull is None or role not in ROLES:
            return 0.0
        return _role_score(
            hull,
            role,
            self.factors.get(hull.id, {}),
            race=race,
        )

    # -- engines --------------------------------------------------------
    def engine_choices(
        self,
        hull_id: int,
        role: str,
        *,
        max_tech: int | None = None,
        max_cost: int | None = None,
    ) -> tuple[tuple[int, int], ...]:
        """``(engine id, fuel at the role's cruise warp)``, best first.

        Only engines the hull can mount (``hull.engines`` slots) and that
        exist in ``engspec.dat`` are considered.  *max_tech* / *max_cost*
        let the caller restrict the list to what the empire can build;
        with neither, every mountable engine is ranked.
        """
        hull = self.hull(hull_id)
        if hull is None:
            return ()
        warp = ROLE_CRUISE_WARP.get(role, 6)
        candidates: list[tuple[int, int]] = []
        for engine in self.engines.values():
            if engine.id > hull.engines:
                continue
            if max_tech is not None and engine.tech > max_tech:
                continue
            if max_cost is not None and engine.cost > max_cost:
                continue
            candidates.append((engine.id, engine.fuel_at(warp)))
        # Cheapest burn first; on a tie the higher engine id wins because it
        # is at least as good at the other warps (e.g. Quantum Drive 7 over
        # Nova Drive 5 at warp 2).
        candidates.sort(key=lambda item: (item[1], -item[0]))
        return tuple(candidates)

    def recommended_engine(
        self,
        hull_id: int,
        role: str,
        *,
        max_tech: int | None = None,
        max_cost: int | None = None,
    ) -> int | None:
        """Best engine for *role*, or ``None`` when the hull has none."""
        choices = self.engine_choices(
            hull_id, role, max_tech=max_tech, max_cost=max_cost
        )
        return choices[0][0] if choices else None

    # -- serialisation --------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "fingerprint": self.fingerprint,
            "hullfunc_digest": self.hullfunc_digest,
            "source": self.source,
            "hulls": {
                str(hull_id): hull.to_dict()
                for hull_id, hull in sorted(self.hulls.items())
            },
            "engines": {
                str(engine_id): engine.to_dict()
                for engine_id, engine in sorted(self.engines.items())
            },
            "race_hulls": {
                str(race): list(hulls)
                for race, hulls in sorted(self.race_hulls.items())
            },
            "factors": {
                str(hull_id): dict(values)
                for hull_id, values in sorted(self.factors.items())
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> "HullProfile":
        return cls(
            fingerprint=str(data["fingerprint"]),
            hullfunc_digest=str(data["hullfunc_digest"]),
            source=data.get("source"),
            hulls={
                int(hull_id): HullInfo.from_dict(entry)
                for hull_id, entry in data["hulls"].items()
            },
            engines={
                int(engine_id): EngineSpec.from_dict(entry)
                for engine_id, entry in data["engines"].items()
            },
            race_hulls={
                int(race): tuple(int(hull) for hull in hulls)
                for race, hulls in data.get("race_hulls", {}).items()
            },
            factors={
                int(hull_id): {
                    str(name): float(value)
                    for name, value in values.items()
                }
                for hull_id, values in data.get("factors", {}).items()
            },
        )


# ---------------------------------------------------------------------------
# Role model
# ---------------------------------------------------------------------------
def _burn_scaled(hull: HullInfo, engines: Mapping[int, EngineSpec]) -> int:
    """Mass-scaled fuel burn per light year with the hull's best engine.

    Uses the PHost fuel formula's shape: ``mass/10 * engine fuel factor /
    warp^2``.  The engine factor comes from ``engspec.dat``; the best
    (lowest) warp of each engine is compared, warp 1 is skipped because
    every engine burns the same there.
    """
    available = [engine for engine in engines.values() if engine.id <= hull.engines]
    if not available:
        return 0
    coefficients = [
        engine.fuel_at(warp) * 1000 // (warp * warp)
        for engine in available
        for warp in range(2, 10)
        if engine.fuel_at(warp) > 0
    ]
    if not coefficients:
        return 0
    mass10 = max(1, (hull.mass + 5) // 10)
    return mass10 * min(coefficients)


def _percentiles(values: Mapping[int, float]) -> dict[int, float]:
    """Rank-based ``0..1`` position of every value (ties share a rank).

    ``0`` is the smallest value of the list, ``1`` the largest.  Ranking
    instead of dividing by the maximum keeps the analysis honest for
    skewed lists (one super-freighter does not turn every other hold into
    "almost nothing") and is still pure ship-list data.
    """
    count = len(values)
    if count <= 1:
        return {key: 1.0 for key in values}
    ordered = sorted(values.items(), key=lambda item: item[1])
    result: dict[int, float] = {}
    index = 0
    while index < count:
        last = index
        while last + 1 < count and ordered[last + 1][1] == ordered[index][1]:
            last += 1
        position = (index + last) / 2 / (count - 1)
        for slot in range(index, last + 1):
            result[ordered[slot][0]] = position
        index = last + 1
    return result


#: A percentile is mapped to ``FLOOR + (1 - FLOOR) * percentile`` before it
#: enters a role.  Without the floor the worst hull of the list would have a
#: zero factor and the geometric mean would zero the whole role (a freighter
#: with the smallest hold would stop being a transport at all).
PERCENTILE_FLOOR = 0.25


def _ranked(
    percentiles: Mapping[int, float], *, inverse: bool = False
) -> dict[int, float]:
    """Apply :data:`PERCENTILE_FLOOR` to a percentile map."""
    if len(percentiles) <= 1:
        # A lone hull is the best *and* the worst of its list; do not turn
        # that into "worst" for the inverted factors.
        return {hull_id: 1.0 for hull_id in percentiles}
    result: dict[int, float] = {}
    for hull_id, value in percentiles.items():
        position = 1.0 - value if inverse else value
        result[hull_id] = PERCENTILE_FLOOR + (1.0 - PERCENTILE_FLOOR) * position
    return result


def _compute_factors(
    hulls: Mapping[int, HullInfo], engines: Mapping[int, EngineSpec]
) -> dict[int, dict[str, float]]:
    """Normalised attribute table of the whole ship list.

    Every attribute is ranked inside the list, so the profile always
    describes *this* shiplist: a role score never depends on an absolute
    number baked into the bot.
    """
    raw: dict[str, dict[int, float]] = {
        "cargo": {},
        "fuel": {},
        "power": {},
        "mass": {},
        "cost": {},
        "tech": {},
        "burn": {},
    }
    for hull_id, hull in hulls.items():
        raw["cargo"][hull_id] = float(hull.cargo)
        raw["fuel"][hull_id] = float(hull.fuel)
        raw["power"][hull_id] = float(hull.firepower)
        raw["mass"][hull_id] = float(hull.mass)
        raw["cost"][hull_id] = float(hull.cost)
        raw["tech"][hull_id] = float(hull.tech)
        raw["burn"][hull_id] = float(_burn_scaled(hull, engines))

    ranked = {
        "cargo": _ranked(_percentiles(raw["cargo"])),
        "fuel": _ranked(_percentiles(raw["fuel"])),
        "power": _ranked(_percentiles(raw["power"])),
        "light": _ranked(_percentiles(raw["mass"]), inverse=True),
        "cheap": _ranked(_percentiles(raw["cost"]), inverse=True),
        "tech": _ranked(_percentiles(raw["tech"])),
        "efficiency": _ranked(_percentiles(raw["burn"]), inverse=True),
    }
    return {
        hull_id: {name: values[hull_id] for name, values in ranked.items()}
        for hull_id in hulls
    }


def _role_score(
    hull: HullInfo,
    role: str,
    factors: Mapping[str, float],
    *,
    race: int = 0,
) -> float:
    """Score of one role for one hull (see the module docstring)."""
    if role == "alchemy":
        return 1.0 if hull.has_function(FUNC_ALCHEMY, race) else 0.0
    if role == "refinery":
        return (
            1.0
            if hull.has_any((FUNC_REFINERY, FUNC_ADVANCED_REFINERY), race)
            else 0.0
        )
    if role == "tow":
        return 1.0 if hull.has_any((FUNC_TOW, FUNC_LEVEL2_TOW), race) else 0.0
    if role == "cloaker":
        return 1.0 if hull.has_any(CLOAK_FUNCTIONS, race) else 0.0
    if role == "carrier":
        return 1.0 if hull.bays > 0 else 0.0

    # Hard requirements of the graded roles: a role without its raw
    # capability is not a weak role, it is no role at all.
    if role in ("colonizer", "transport") and hull.cargo <= 0:
        return 0.0
    if role in ("tanker", "fuel-efficient") and hull.fuel <= 0:
        return 0.0
    if role == "combat" and hull.firepower <= 0:
        return 0.0
    if role == "scout" and hull.fuel <= 0:
        return 0.0

    weights = ROLE_FACTORS.get(role)
    if not weights:
        return 0.0
    # Weighted geometric mean: a weak factor cannot be hidden by a strong
    # one.  The factors are already floored, so no role collapses to zero
    # just because the hull is the worst of the list in one attribute.
    score = 1.0
    for name, weight in weights.items():
        value = max(factors.get(name, PERCENTILE_FLOOR), 1e-9)
        score *= value ** weight
    return score


# ---------------------------------------------------------------------------
# Reading the .DAT files
# ---------------------------------------------------------------------------
def _find_file(directory: Path, name: str) -> Path | None:
    """Case-insensitive lookup of *name* in *directory*."""
    wanted = name.lower()
    try:
        entries = list(directory.iterdir())
    except OSError:
        return None
    for entry in entries:
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def _ship_name(raw: bytes) -> str:
    text = raw.decode("latin1", errors="replace").replace("\x00", " ")
    return " ".join(text.split())


def _read_hullspec(raw: bytes) -> dict[int, HullInfo]:
    """Parse ``hullspec.dat``: 30 name bytes + 15 little-endian words.

    Word order (the layout :mod:`vgap_bot.military` and VPA use):
    ``T, D, M, fuel, ?, engines, mass, tech, cargo, bays, tubes, beams,
    cost`` at indices 2..14.
    """
    hulls: dict[int, HullInfo] = {}
    for index in range(len(raw) // 60):
        record = raw[index * 60 : (index + 1) * 60]
        name = _ship_name(record[:30])
        if not name:
            continue
        values = struct.unpack("<15H", record[30:60])
        hulls[index + 1] = HullInfo(
            id=index + 1,
            name=name,
            mass=values[8],
            tech=values[9],
            cargo=values[10],
            bays=values[11],
            tubes=values[12],
            beams=values[13],
            engines=values[7],
            cost=values[14],
            t=values[2],
            d=values[3],
            m=values[4],
            fuel=values[5],
        )
    return hulls


def _read_engines(raw: bytes) -> dict[int, EngineSpec]:
    """Parse ``engspec.dat``: 20 name bytes, 5 words, 9 fuel values."""
    engines: dict[int, EngineSpec] = {}
    for index in range(len(raw) // 66):
        record = raw[index * 66 : (index + 1) * 66]
        name = _ship_name(record[:20])
        if not name:
            continue
        cost, trit, dura, moly, tech = struct.unpack_from("<5H", record, 20)
        engines[index + 1] = EngineSpec(
            id=index + 1,
            name=name,
            tech=tech,
            cost=cost,
            t=trit,
            d=dura,
            m=moly,
            fuel=struct.unpack_from("<9I", record, 30),
        )
    return engines


def _read_truehull(raw: bytes) -> dict[int, tuple[int, ...]]:
    """Parse ``truehull.dat``: 11 rows of 20 1-based hull slots."""
    races: dict[int, tuple[int, ...]] = {}
    for race in range(1, 12):
        start = (race - 1) * 40
        if start + 40 > len(raw):
            break
        races[race] = struct.unpack_from("<20H", raw, start)
    return races


def _race_rows(
    race_hulls: Mapping[int, tuple[int, ...]]
) -> dict[int, list[int]]:
    """Hull id -> races that may build it, from the TRUEHULL rows."""
    result: dict[int, list[int]] = {}
    for race, row in race_hulls.items():
        for hull_id in row:
            if hull_id:
                result.setdefault(hull_id, []).append(race)
    return result


def _hullfunc_digest(directory: Path) -> str:
    """Digest of ``HULLFUNC.TXT`` for cache invalidation.

    The raw file is hashed (``default`` when it is absent) so a cache hit
    never has to parse hull functions -- the MD5 of the three ``.DAT`` files
    already covers the hull names a ``Hull = NAME`` line refers to.
    """
    path = find_hullfunc(directory)
    if path is None:
        return "default"
    try:
        return hashlib.md5(path.read_bytes()).hexdigest()
    except OSError:
        return "unreadable"


# ---------------------------------------------------------------------------
# Building a profile
# ---------------------------------------------------------------------------
def _build_profile(
    directory: Path,
    raw: Mapping[str, bytes],
    hullfunc_digest: str,
    source: str | None,
) -> HullProfile:
    """Analyse one ship list (the expensive step the cache avoids)."""
    hulls = _read_hullspec(raw["hullspec.dat"])
    if not hulls:
        raise HullProfileError(f"{directory}: hullspec.dat has no hulls")
    engines = _read_engines(raw["engspec.dat"])
    if not engines:
        raise HullProfileError(f"{directory}: engspec.dat has no engines")
    race_hulls = _read_truehull(raw["truehull.dat"])
    rows = _race_rows(race_hulls)
    functions = load_hullfunc(
        directory,
        hull_count=max(hulls),
        hull_names={hull_id: hull.name for hull_id, hull in hulls.items()},
    )

    enriched: dict[int, HullInfo] = {}
    for hull_id, hull in hulls.items():
        entries = tuple(
            (function, functions.race_mask(hull_id, function))
            for function in functions.functions(hull_id)
        )
        enriched[hull_id] = HullInfo(
            id=hull.id,
            name=hull.name,
            mass=hull.mass,
            tech=hull.tech,
            cargo=hull.cargo,
            bays=hull.bays,
            tubes=hull.tubes,
            beams=hull.beams,
            engines=hull.engines,
            cost=hull.cost,
            t=hull.t,
            d=hull.d,
            m=hull.m,
            fuel=hull.fuel,
            races=tuple(sorted(rows.get(hull_id, ()))),
            functions=entries,
        )

    fingerprint = hashlib.md5(
        raw["hullspec.dat"] + raw["engspec.dat"] + raw["truehull.dat"]
    ).hexdigest()
    return HullProfile(
        fingerprint=fingerprint,
        hullfunc_digest=hullfunc_digest,
        source=source,
        hulls=enriched,
        engines=engines,
        race_hulls=race_hulls,
        factors=_compute_factors(enriched, engines),
    )


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def global_cache_dir() -> Path:
    """Per-user cache directory used when the RST has no path."""
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base) if base else Path.home() / ".cache"
    return root / "vgap_bot" / "hull-profiles"


def _cache_path_for(
    fingerprint: str,
    rst_directory: Path | None,
    explicit: str | Path | None,
) -> Path:
    if explicit is not None:
        return Path(explicit)
    if rst_directory is not None:
        return rst_directory / CACHE_FILE_NAME
    return global_cache_dir() / f"{fingerprint}.json"


def _read_cache(
    path: Path, fingerprint: str, hullfunc_digest: str
) -> HullProfile | None:
    """Cached profile for this ship list, or ``None`` when stale/broken."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != SCHEMA_VERSION:
        return None
    if data.get("fingerprint") != fingerprint:
        return None
    if data.get("hullfunc_digest") != hullfunc_digest:
        return None
    try:
        return HullProfile.from_dict(data)
    except (KeyError, TypeError, ValueError):
        return None


def _write_cache(path: Path, profile: HullProfile, turn: int | None) -> bool:
    """Atomically write the profile; a cache failure never breaks the bot."""
    payload = {
        "schema": SCHEMA_VERSION,
        "created_turn": turn,
        **profile.to_dict(),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            dir=path.parent, prefix=path.name, suffix=".tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, indent=1, sort_keys=True)
                stream.write("\n")
            os.replace(temporary, path)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            return False
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# Public loading API
# ---------------------------------------------------------------------------
_CURRENT_PROFILE: HullProfile | None = None


def current_profile() -> HullProfile | None:
    """The profile set by the last :func:`load_profile` (may be ``None``)."""
    return _CURRENT_PROFILE


def use_profile(profile: HullProfile | None) -> None:
    """Make *profile* the default of :func:`hull_roles` and friends."""
    global _CURRENT_PROFILE
    _CURRENT_PROFILE = profile


def _source_directory(
    source: World | RstFile | str | Path | None, override: str | Path | None
) -> Path:
    if override is not None:
        path = Path(override)
        return path if path.is_dir() else path.parent
    if isinstance(source, World):
        path = source.rst.path
    elif isinstance(source, RstFile):
        path = source.path
    elif isinstance(source, (str, Path)):
        path = Path(source)
    elif source is None:
        raise HullProfileError(
            "load_profile needs a World, an RstFile, a game directory or a "
            "shiplist directory"
        )
    else:
        raise TypeError(f"unsupported profile source: {type(source)!r}")
    if path is None:
        raise HullProfileError(
            "the RST has no path; pass directory= or a shiplist directory"
        )
    return path if path.is_dir() else path.parent


def _source_turn(source: World | RstFile | str | Path | None) -> int | None:
    if isinstance(source, World):
        return int(source.turn)
    if isinstance(source, RstFile):
        return int(source.general.turn)
    return None


def _rst_directory(
    source: World | RstFile | str | Path | None
) -> Path | None:
    """Directory of the RST when the source has one (cache location)."""
    if isinstance(source, World):
        path = source.rst.path
    elif isinstance(source, RstFile):
        path = source.path
    elif isinstance(source, (str, Path)):
        path = Path(source)
        if path.suffix.lower() != ".rst":
            return None
    else:
        return None
    return path.parent if path is not None else None


def load_profile(
    source: World | RstFile | str | Path | None = None,
    *,
    directory: str | Path | None = None,
    cache_path: str | Path | None = None,
    use_cache: bool = True,
    refresh: bool = False,
) -> HullProfile:
    """Load (or build and cache) the profile of a ship list.

    *source* may be a :class:`~vgap_bot.world.World`, an
    :class:`~vgap_bot.model.RstFile`, a game directory or a path to one of
    the ship-list files.  *directory* overrides where the ``.DAT`` files are
    read from (useful for an RST without a path).

    Cache behaviour is turn-independent by design: the profile describes
    the ship list, not the game state.  The first call -- normally the turn
    1 initialisation -- writes ``hull-profile.json`` next to the RST (or a
    per-fingerprint file under :func:`global_cache_dir` when there is no RST
    path); every later turn reads it back.  When the fingerprint of
    ``hullspec.dat`` + ``engspec.dat`` + ``truehull.dat`` (or the digest of
    ``HULLFUNC.TXT``) changed, the cache is stale and the list is analysed
    again.  ``refresh=True`` forces that rebuild; ``use_cache=False`` skips
    both reading and writing.
    """
    game_directory = _source_directory(source, directory)
    raw: dict[str, bytes] = {}
    for name in _SHIPLIST_FILES:
        path = _find_file(game_directory, name)
        if path is None:
            raise HullProfileError(f"{game_directory}: {name} not found")
        try:
            raw[name] = path.read_bytes()
        except OSError as error:
            raise HullProfileError(f"{path}: {error}") from error

    hullfunc_digest = _hullfunc_digest(game_directory)
    fingerprint = hashlib.md5(
        raw["hullspec.dat"] + raw["engspec.dat"] + raw["truehull.dat"]
    ).hexdigest()

    rst_directory = _rst_directory(source)
    target = _cache_path_for(fingerprint, rst_directory, cache_path)
    if use_cache and not refresh:
        cached = _read_cache(target, fingerprint, hullfunc_digest)
        if cached is not None:
            use_profile(cached)
            return cached

    profile = _build_profile(
        game_directory,
        raw,
        hullfunc_digest,
        str(game_directory),
    )
    if use_cache:
        _write_cache(target, profile, _source_turn(source))
    use_profile(profile)
    return profile


def try_load_profile(
    source: World | RstFile | str | Path | None = None,
    *,
    directory: str | Path | None = None,
    use_cache: bool = True,
) -> HullProfile | None:
    """Like :func:`load_profile`, but ``None`` when the ship list is unusable.

    The planners use this wrapper for their fallback: a game without the
    ``.DAT`` files, an unreadable file or a broken cache keeps the built-in
    behaviour instead of failing the whole turn.
    """
    try:
        return load_profile(source, directory=directory, use_cache=use_cache)
    except (HullProfileError, OSError, TypeError, ValueError, struct.error):
        return None


# ---------------------------------------------------------------------------
# Module-level query helpers (the documented planner API)
# ---------------------------------------------------------------------------
def _require_profile(profile: HullProfile | None) -> HullProfile:
    resolved = profile if profile is not None else _CURRENT_PROFILE
    if resolved is None:
        raise HullProfileError(
            "no hull profile loaded; call load_profile(world) first"
        )
    return resolved


def hull_roles(
    hull_id: int,
    *,
    profile: HullProfile | None = None,
    race: int = 0,
    min_score: float | None = None,
) -> dict[str, float]:
    """``role -> score`` of *hull_id* in *profile* (default: last loaded)."""
    return _require_profile(profile).roles(
        hull_id, race=race, min_score=min_score
    )


def recommended_engine(
    hull_id: int,
    role: str,
    *,
    profile: HullProfile | None = None,
    max_tech: int | None = None,
    max_cost: int | None = None,
) -> int | None:
    """Best engine of *hull_id* for *role* in *profile*."""
    return _require_profile(profile).recommended_engine(
        hull_id, role, max_tech=max_tech, max_cost=max_cost
    )


def roles_needed(phase: str) -> tuple[str, ...]:
    """Roles a strategy phase needs, in priority order.

    This is the only place that maps phases to roles; hull selection never
    mentions a hull id or a hull name.  Unknown phases raise ``ValueError``
    with the known list.
    """
    try:
        return PHASE_ROLES[phase]
    except KeyError:
        raise ValueError(
            f"unknown phase {phase!r}; known phases: {', '.join(PHASES)}"
        ) from None


def hulls_for_phase(
    phase: str,
    *,
    profile: HullProfile | None = None,
    race: int = 0,
    limit: int | None = None,
    min_score: float | None = None,
    max_tech: int | None = None,
    require_race: bool = True,
) -> list[HullChoice]:
    """Hulls of *profile* that fit *phase*, best first.

    A hull is a candidate when at least one role of the phase is present in
    its :meth:`HullProfile.roles` map.  The choice score is the mean of the
    matched role scores over *all* roles the phase needs, so a hull that
    covers two needed roles outranks one that covers only one.  With
    *race* > 0 and *require_race* only hulls in that race's TRUEHULL row are
    considered.  Ties are broken by hull cost and then by id.

    The function never names a hull: removing a hull from the ship list or
    moving it to another slot changes the result through the profile only.
    """
    resolved = _require_profile(profile)
    needed = roles_needed(phase)
    choices: list[HullChoice] = []
    for hull_id in sorted(resolved.hulls):
        hull = resolved.hulls[hull_id]
        if race > 0 and require_race and not resolved.can_build(hull_id, race):
            continue
        role_map = resolved.roles(hull_id, race=race, min_score=min_score)
        matched = tuple(
            (role, role_map[role]) for role in needed if role in role_map
        )
        if not matched:
            continue
        score = sum(value for _role, value in matched) / len(needed)
        best_role = max(matched, key=lambda item: item[1])[0]
        choices.append(
            HullChoice(
                hull_id=hull_id,
                name=hull.name,
                score=round(score, 6),
                roles=matched,
                engine=resolved.recommended_engine(
                    hull_id, best_role, max_tech=max_tech
                ),
            )
        )
    choices.sort(
        key=lambda choice: (
            -choice.score,
            resolved.hulls[choice.hull_id].cost,
            choice.hull_id,
        )
    )
    return choices[:limit] if limit is not None else choices


__all__ = [
    "CACHE_FILE_NAME",
    "EngineSpec",
    "HullChoice",
    "HullInfo",
    "HullProfile",
    "HullProfileError",
    "PHASES",
    "PHASE_ROLES",
    "ROLES",
    "ROLE_CRUISE_WARP",
    "ROLE_FACTORS",
    "ROLE_MIN_SCORE",
    "SCHEMA_VERSION",
    "current_profile",
    "global_cache_dir",
    "hull_roles",
    "hulls_for_phase",
    "load_profile",
    "recommended_engine",
    "roles_needed",
    "try_load_profile",
    "use_profile",
]
