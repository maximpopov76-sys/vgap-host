"""Early-game exploration, colonisation and development planning (E7).

The expert rules ask for three things in the opening phase:

* cheap fast ships fan out over **every** planet within two turns of the
  home cluster (``2 * 9^2 = 162`` ly at maximum warp), each scout on its own
  vector instead of the whole fleet flying one way (E5/E7);
* the planets the scouts find are ranked -- worlds with natives (tax base)
  or rich minerals first, empty worlds last;
* the best worlds are settled: a freighter of the smallest useful cargo
  size is built (small -> medium -> up to 1000 kt), loaded with colonists,
  supplies and money at the home planet and sent to the target; the new
  colony is resupplied until it is productive.

This module is pure strategy: it works on :class:`vgap_bot.world.World` and
never touches the host files.  Movement, fuel and TRN encoding stay in
:mod:`vgap_bot.military`; the hull table is passed in as a callable so the
planner does not depend on the ship-list globals of another module.

The same planner follows E10 once a colony exists: a free world is claimed
with one colonist, the next freighters bring a development package sized
from the planet's resources and natives, and a developed colony is tied to a
freighter on a logistics route that is kept between turns in a small JSON
file next to the result file.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .economy import (
    EconomySettings,
    choose_colonist_tax,
    choose_native_tax,
    native_happiness_delta,
    native_tax_colonist_need,
    native_tax_colonist_target,
    native_tax_income_potential,
    planet_tax_income,
    world_income_limit,
)
from . import hull_roles
from .world import World, WorldPlanet

#: E5: one turn at warp *w* covers ``w*w`` light years.
MAX_WARP = 9
MIN_MOVING_WARP = 2
#: E7: two turns at maximum warp.
TWO_TURN_RADIUS = 2 * MAX_WARP * MAX_WARP

#: Early-colonisation policy: colonist tax is zero below one million colonists
#: (1_000_000).  The RST stores clans and one clan is 100 colonists, so the
#: threshold is 10,000 clans -- the same guard as
#: ``economy.MIN_TAXABLE_COLONIST_CLANS``.  Applies to the expansion
#: planner's tax selection helpers.
MIN_TAXABLE_COLONISTS = 10_000
COLONIST_TAX_THRESHOLD = MIN_TAXABLE_COLONISTS
EARLY_COLONIST_TAX_THRESHOLD = MIN_TAXABLE_COLONISTS
ONE_MILLION_COLONISTS = MIN_TAXABLE_COLONISTS
CTAX_ZERO_THRESHOLD = MIN_TAXABLE_COLONISTS

#: Phase 2 (good natives): factories first, then mines.
PHASE2_FACTORIES = 100
PHASE2_MINES = 50
PHASE2_MINES_AFTER_MERLIN = 100
PHASE2_DEVELOPED_FACTORIES = PHASE2_FACTORIES
PHASE2_DEVELOPED_MINES = PHASE2_MINES

#: Phase 3 (bad natives / empty planet): load and development package.
PHASE3_FACTORIES = 100
PHASE3_MINES = 100
PHASE3_SUPPLIES = 100
PHASE3_COLONISTS = 100
PHASE3_CREDITS = 700
PHASE3_NO_IDLE_RETURN = True

#: Early-colonisation policy of :class:`ExpansionSettings.early_phase`.
#: ``LEGACY`` keeps the classic bootstrap; ``2`` is the pre-Merlin policy
#: (good natives, colonists first); ``3`` is the post-Merlin policy (weak
#: worlds, nearest first).
EARLY_PHASE_LEGACY = 0
EARLY_PHASE_2 = 2
EARLY_PHASE_3 = 3

#: Ship cargo orders (set the absolute value on board).
SHIP_CARGO_FUEL = 0x0B
SHIP_CARGO_T = 0x0C
SHIP_CARGO_D = 0x0D
SHIP_CARGO_M = 0x0E
SHIP_CARGO_SUPPLIES = 0x0F
SHIP_CARGO_COLONISTS = 0x10
SHIP_CARGO_CREDITS = 0x12

#: Planet cargo orders for the return leg of a logistics route.
PLANET_CARGO_T = 0x1A
PLANET_CARGO_D = 0x1B
PLANET_CARGO_M = 0x1C
PLANET_CARGO_CREDITS = 0x1F

#: Minerals a developed colony keeps before a returning freighter hauls the
#: surplus to the home hub (the alchemy hull and the ship builds need it).
HAUL_MINERAL_RESERVE = 100

#: Credits a developed colony keeps before a returning freighter takes the
#: surplus to the home hub.  Cash does not use the cargo hold, so a returning
#: route ship can always carry it; otherwise the treasury piles up on the
#: colonies while the base that could spend it stays poor
#: (credit-hoard-single-base).
HAUL_CREDIT_RESERVE = 500

#: Native species that make a planet a good tax base (VPC ``PCheck``).
NATIVE_VALUE = {
    1: 200,   # humanoid
    2: 900,   # bovinoid
    3: 200,   # reptilian
    4: 100,   # avian
    5: -300,  # amorphous: eats colonists
    6: 300,   # insectoid: double taxes
    7: 200,   # amphibious
    8: 200,   # ghipsoldal
    9: 200,   # silicoid
}

#: Native species whose planet wants as many supplies as the hold can carry.
BOVINOID_SPECIES = 2

#: E10: cost of one factory / mine (supplies, credits), as PHost charges it.
FACTORY_SUPPLY_COST = 1
FACTORY_CREDIT_COST = 3
MINE_SUPPLY_COST = 1
MINE_CREDIT_COST = 4

#: E10: a developed colony has at least this many factories and mines.
DEVELOPED_FACTORIES = 100
DEVELOPED_MINES = 100

#: Wave 2 bootstrap: the first 100 factories and 100 mines.  A colony needs
#: 100 supplies (the factories make the rest) and 700 mc (3 per factory,
#: 4 per mine); colonists raise the PHost caps that limit both.
BOOTSTRAP_FACTORIES = DEVELOPED_FACTORIES
BOOTSTRAP_MINES = DEVELOPED_MINES
BOOTSTRAP_SUPPLIES = 100
BOOTSTRAP_CREDITS = (
    BOOTSTRAP_FACTORIES * FACTORY_CREDIT_COST
    + BOOTSTRAP_MINES * MINE_CREDIT_COST
)

#: Roles of a wave-2 colony: a native tax base or a mining world.
COLONY_CREDIT = "credit"
COLONY_RESOURCE = "resource"

#: Name of the cross-turn route state next to the result file.
ROUTE_STATE_NAME = ".mp_player-routes.json"
ROUTE_STATE_VERSION = 1


# ---------------------------------------------------------------------------
# Settings and plan objects
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ExpansionSettings:
    """Knobs of the expansion planner."""

    radius: float = TWO_TURN_RADIUS
    max_scouts: int = 12
    max_routes: int = 12
    max_targets: int = 8
    min_colony_climate: int = 1000
    freighter_max_cargo: int = 1000
    min_freighter_cargo: int = 20
    home_colonist_reserve: int = 100
    home_supply_reserve: int = 100
    home_credit_reserve: int = 100
    # -- E10: development package --------------------------------------
    develop_factories: int = DEVELOPED_FACTORIES
    develop_mines: int = DEVELOPED_MINES
    develop_mines_rich: int = 200
    develop_colonists_min: int = 100
    develop_colonists_max: int = 200
    develop_supplies_max: int = 300
    develop_credits: int = 700
    #: Ground reserves above which a planet counts as rich / medium.
    rich_resources: int = 3000
    medium_resources: int = 1000
    #: One colonist is enough to claim a free world (E10 step 1).
    secure_colonists: int = 1
    #: Supplies a developed colony gets per logistics run.
    logistics_supplies: int = 100
    #: Cross-turn route state file name (next to the result file).
    route_state_name: str = ROUTE_STATE_NAME
    #: Score bonus of a colony that still needs supplies/colonists.
    develop_bonus: float = 60.0
    #: Early-colonisation policy: :data:`EARLY_PHASE_LEGACY` (0) keeps the
    #: classic bootstrap; :data:`EARLY_PHASE_2` (2) is the pre-Merlin policy
    #: for good native worlds (100 factories then 50 mines, 25/75 cargo split
    #: when the colony needs many colonists); :data:`EARLY_PHASE_3` (3) is
    #: the post-Merlin policy for weak/empty worlds (100/100/700, nearest
    #: first).  Any other value is treated as legacy.
    early_phase: int = EARLY_PHASE_LEGACY
    #: True when a Merlin (alchemy) hull already exists: after it phase 2
    #: raises its mines goal from 50 to 100.
    merlin: bool = False


@dataclass(frozen=True)
class RouteLeg:
    """One hop of a scout route."""

    planet_id: int
    position: tuple[int, int]
    distance: float
    warp: int
    turns: int


@dataclass(frozen=True)
class ScoutRoute:
    """All planets one scout is responsible for, in visiting order."""

    ship_id: int
    sector: int
    legs: tuple[RouteLeg, ...]
    reason: str = ""

    @property
    def first_leg(self) -> RouteLeg | None:
        return self.legs[0] if self.legs else None

    @property
    def planet_ids(self) -> tuple[int, ...]:
        return tuple(leg.planet_id for leg in self.legs)


@dataclass(frozen=True)
class ExpansionTarget:
    """A planet worth settling or developing, with the score that ranked it."""

    planet_id: int
    position: tuple[int, int] | None
    score: float
    natives: int = 0
    species: int = 0
    mineral_wealth: int = 0
    climate_limit: int = 0
    distance: float | None = None
    developing: bool = False
    colonist_need: int = 0
    supply_need: int = 0
    #: ``credit`` (native tax base) or ``resource`` (mining world).
    kind: str = ""
    reason: str = ""


@dataclass(frozen=True)
class CargoMission:
    """A freighter load at home and the colony it is sent to."""

    ship_id: int
    home_planet_id: int
    target_planet_id: int
    waypoint: tuple[int, int]
    colonists: int = 0
    supplies: int = 0
    credits: int = 0
    develop: bool = False
    #: Minimal claim: one colonist to make a free world ours (E10 step 1).
    secure: bool = False
    #: Regular supply run of an already developed colony (E10 step 3).
    logistics: bool = False
    reason: str = ""

    @property
    def role(self) -> str:
        """Task role of the run: ``expansion_tasks`` flies it as a freighter.

        The mission record and the TRN task it becomes must answer the same
        contract question; without this the raw mission looked like an
        unlabelled colonizer task while its own task was a legal freighter
        leg.
        """
        return "freighter"

    @property
    def load(self) -> dict[int, int]:
        """Absolute ship cargo values the TRN orders must set."""
        values: dict[int, int] = {}
        if self.colonists:
            values[SHIP_CARGO_COLONISTS] = self.colonists
        if self.supplies:
            values[SHIP_CARGO_SUPPLIES] = self.supplies
        if self.credits:
            values[SHIP_CARGO_CREDITS] = self.credits
        return values


@dataclass(frozen=True)
class RecallOrder:
    """A freighter sent home, optionally carrying cargo for the hub."""

    ship_id: int
    home_planet_id: int
    waypoint: tuple[int, int]
    distance: float
    warp: int
    turns: int = 1
    reason: str = ""
    #: Colony the cargo is loaded at (its cargo is debited too).
    load_planet_id: int = 0
    #: Absolute ship cargo values to set (mineral and credit loads).
    load: dict[int, int] = field(default_factory=dict)
    #: Absolute planet cargo values after the load.
    planet_load: dict[int, int] = field(default_factory=dict)

    @property
    def role(self) -> str:
        """Task role of the recall: ``expansion_tasks`` flies it home as a freighter."""
        return "freighter"


@dataclass(frozen=True)
class FreighterNeed:
    """A request to build a freighter with at least *cargo* hold."""

    cargo: int
    base_planet_id: int
    target_planet_id: int
    reason: str = ""
    #: ``colonizer`` for a free world, ``transport`` for a developed colony.
    role: str = "transport"


@dataclass
class ExpansionPlan:
    """Everything the expansion planner decided for one turn."""

    routes: list[ScoutRoute] = field(default_factory=list)
    targets: list[ExpansionTarget] = field(default_factory=list)
    missions: list[CargoMission] = field(default_factory=list)
    recalls: list[RecallOrder] = field(default_factory=list)
    freighter: FreighterNeed | None = None
    #: Persistent freighter <-> developed colony routes (E10 step 3).
    logistics: list[LogisticsRoute] = field(default_factory=list)
    route_book: RouteBook | None = None
    state_path: Path | None = None

    @property
    def covered_planets(self) -> tuple[int, ...]:
        return tuple(
            planet_id for route in self.routes for planet_id in route.planet_ids
        )


# ---------------------------------------------------------------------------
# Distance / warp (E5)
# ---------------------------------------------------------------------------
def warp_for_distance(distance: float | None, *, max_warp: int = MAX_WARP) -> int:
    """Smallest warp >= 2 that reaches the target in the best possible time.

    E5 measures the target time in turns at maximum warp,
    ``Tbest = ceil(d / 81)``, and then picks the cheapest warp that is no
    slower: 64 ly -> 8, 70 ly -> 9, 90 ly -> 7 (two turns at warp 7 are
    enough and cheaper than warp 9), 5 ly -> 3.  Returns 0 when the distance
    is not worth a move (``<= 1`` ly).
    """
    if distance is None or distance <= 1:
        return 0
    best_turns = max(1, int(math.ceil(distance / float(max_warp * max_warp))))
    for warp in range(MIN_MOVING_WARP, max_warp + 1):
        if int(math.ceil(distance / float(warp * warp))) <= best_turns:
            return warp
    return max_warp


def turns_at_warp(distance: float | None, warp: int) -> int:
    """Turns needed to fly *distance* at *warp* (``ceil(d / w^2)``)."""
    if distance is None or distance <= 0 or warp <= 0:
        return 0
    return int(math.ceil(distance / float(warp * warp)))


def home_positions(world: World) -> list[tuple[int, int]]:
    """Coordinates of every owned planet the client knows."""
    positions: list[tuple[int, int]] = []
    for planet in world.owned_planets:
        known = planet.position or world.map.planet_position(planet.id)
        if known is not None:
            positions.append(known)
    return positions


def home_center(world: World) -> tuple[float, float]:
    """Anchor of the home cluster coverage (map centre when unknown).

    The anchor is the logistics hub planet (base and population first, see
    :func:`_home_planet`), not the average of every owned planet.  In a
    fresh universe the extra starting planets are scattered over the whole
    map, so their average is empty space hundreds of light-years from any
    ship: coverage targets around it produced first legs a scout could not
    fly on a tank of fuel, the route was dropped and the ship fell back to
    idle defence at home (FIX-101, seed 101 race 3).
    """
    hub = _home_planet(world)
    if hub is not None:
        known = hub.position or world.map.planet_position(hub.id)
        if known is not None:
            return (float(known[0]), float(known[1]))
    positions = home_positions(world)
    if not positions:
        return (world.map.max_x / 2.0, world.map.max_y / 2.0)
    return (
        sum(x for x, _ in positions) / len(positions),
        sum(y for _, y in positions) / len(positions),
    )


def known_planet_positions(world: World) -> dict[int, tuple[int, int]]:
    """Every planet position the client knows: map, scans and RST planets.

    ``XYPLAN.DAT`` is the authoritative planet map; a scanned target may be
    a ship whose id happens to collide with a planet id, so it only fills
    ids the map does not have.
    """
    positions = dict(world.map.planet_positions)
    for target_id, position in world.map.target_positions.items():
        positions.setdefault(target_id, position)
    for planet_id, planet in world.planets.items():
        known = positions.get(planet_id) or planet.position
        if known is not None:
            positions[planet_id] = known
    return positions


def coverage_targets(
    world: World, radius: float = TWO_TURN_RADIUS
) -> list[tuple[int, tuple[int, int], float]]:
    """Planets inside *radius* of the home cluster, sorted by bearing.

    Owned planets are left out (they need no scouting).  The angle from the
    home centre is the primary key so a contiguous slice of the list is one
    angular sector.
    """
    center_x, center_y = home_center(world)
    owned = {planet.id for planet in world.owned_planets}
    targets: list[tuple[int, tuple[int, int], float]] = []
    for planet_id, position in known_planet_positions(world).items():
        if planet_id in owned:
            continue
        # A planet already in the RST (scanned: an own ship is in orbit, or
        # an enemy world we know) needs no scouting this turn.  Without this
        # every scout kept re-visiting the same scanned worlds while the
        # unscanned ones waited (FIX-107, seed 201): the scanned record only
        # lasts while a ship orbits, so the scout must move on and the cargo
        # planner gets its one-turn window to rank the world.
        if planet_id in world.planets:
            continue
        distance = world.map.distance((center_x, center_y), position)
        if distance <= radius:
            targets.append((planet_id, position, distance))
    targets.sort(
        key=lambda item: (
            math.atan2(item[1][1] - center_y, item[1][0] - center_x),
            item[2],
            item[0],
        )
    )
    return targets


# ---------------------------------------------------------------------------
# Scout coverage
# ---------------------------------------------------------------------------
def plan_coverage(
    world: World,
    scouts: Sequence[int],
    settings: ExpansionSettings | None = None,
) -> list[ScoutRoute]:
    """Split the radius into one angular sector per scout.

    Every planet inside :attr:`ExpansionSettings.radius` is assigned to
    exactly one sector, so the union of the routes is complete.  Sectors are
    contiguous slices after sorting by bearing, which makes the first
    waypoints point in different directions instead of the whole fleet
    chasing the same nearest planet (expert E7).

    Within a sector the planets are visited nearest-neighbour from the
    scout's current position.  Each leg carries the warp from E5 and the
    number of turns it takes.
    """
    settings = settings or ExpansionSettings()
    targets = coverage_targets(world, settings.radius)
    scout_ids = [ship_id for ship_id in scouts if ship_id in world.ships]
    if not targets or not scout_ids:
        return []
    sectors = min(len(scout_ids), len(targets), settings.max_routes)
    groups: list[list[tuple[int, tuple[int, int], float]]] = [
        [] for _ in range(sectors)
    ]
    for index, item in enumerate(targets):
        sector = min(sectors - 1, index * sectors // len(targets))
        groups[sector].append(item)

    # Assign sectors to the scouts physically nearest to them.  The old
    # ``scout_ids[sector]`` pairing reshuffled every turn (a newly built
    # ship lands at the end of the list, fuel levels change the order), so
    # a scout that had flown 100 ly into its sector was handed the opposite
    # sector and spent its fuel flying back across the cluster (FIX-107).
    anchors: list[tuple[int, tuple[int, int]]] = [
        (sector, min(group, key=lambda item: item[2])[1])
        for sector, group in enumerate(groups)
        if group
    ]
    sector_ship: dict[int, int] = {}
    idle_scouts = list(scout_ids)
    pending = list(anchors)
    while pending and idle_scouts:
        best = None
        for sector, anchor in pending:
            for ship_id in idle_scouts:
                dist = world.map.distance(
                    world.ships[ship_id].position, anchor
                )
                if best is None or (dist, ship_id, sector) < best[0]:
                    best = ((dist, ship_id, sector), sector, ship_id)
        _, sector, ship_id = best
        sector_ship[sector] = ship_id
        idle_scouts.remove(ship_id)
        pending = [item for item in pending if item[0] != sector]

    routes: list[ScoutRoute] = []
    for sector, group in enumerate(groups):
        if not group or sector not in sector_ship:
            continue
        ship_id = sector_ship[sector]
        current = world.ships[ship_id].position
        remaining = list(group)
        legs: list[RouteLeg] = []
        while remaining:
            remaining.sort(
                key=lambda item: (
                    world.map.distance(current, item[1]),
                    item[2],
                    item[0],
                )
            )
            planet_id, position, _home_distance = remaining.pop(0)
            distance = world.map.distance(current, position)
            warp = warp_for_distance(distance)
            legs.append(
                RouteLeg(
                    planet_id=planet_id,
                    position=position,
                    distance=distance,
                    warp=warp,
                    turns=turns_at_warp(distance, warp),
                )
            )
            current = position
        routes.append(
            ScoutRoute(
                ship_id=ship_id,
                sector=sector,
                legs=tuple(legs),
                reason=(
                    f"explore sector {sector}: {len(legs)} planet(s), "
                    f"first #{legs[0].planet_id} "
                    f"({legs[0].distance:.0f} ly, warp {legs[0].warp})"
                ),
            )
        )
    return routes


# ---------------------------------------------------------------------------
# Target ranking
# ---------------------------------------------------------------------------
def _species_value(species: int) -> int:
    return NATIVE_VALUE.get(species, 0)


def planet_target_score(
    planet: WorldPlanet, *, distance: float | None = None
) -> float:
    """How attractive a scanned planet is for colonisation.

    Natives (tax base) and minerals dominate the score; climate is a
    tie-breaker and distance a mild penalty, so an empty temperate world can
    never outrank a rich one just because it is closer.
    """
    score = 0.0
    climate = planet.colonist_capacity
    score += min(200.0, climate / 10000.0)

    natives = planet.natives
    if natives > 0:
        score += 80.0
        score += min(200.0, math.log10(max(1, natives)) * 60.0)
        score += _species_value(planet.species)
    wealth = planet.ground_total + planet.mined_total
    if wealth > 0:
        score += 40.0
        score += min(240.0, wealth / 20.0)

    temperature = planet.temperature
    if 15 <= temperature <= 85:
        score += 30.0
    if 35 < temperature < 65:
        score += 45.0

    if distance is not None:
        score -= distance / 50.0
    return score


def _home_planet(world: World) -> WorldPlanet | None:
    """The logistics hub: the best owned planet, base and population first."""
    owned = world.owned_planets
    if not owned:
        return None
    return max(
        owned,
        key=lambda planet: (
            1 if planet.has_base else 0,
            planet.colonists + planet.supplies,
            planet.id,
        ),
    )


# ---------------------------------------------------------------------------
# E10: development package and the "developed" criterion
# ---------------------------------------------------------------------------
def resource_grade(
    planet: WorldPlanet, settings: ExpansionSettings | None = None
) -> str:
    """``rich`` / ``medium`` / ``poor`` from the reserves in the ground."""
    settings = settings or ExpansionSettings()
    wealth = planet.ground_total
    if wealth >= settings.rich_resources:
        return "rich"
    if wealth >= settings.medium_resources:
        return "medium"
    return "poor"


def mines_goal(
    planet: WorldPlanet, settings: ExpansionSettings | None = None
) -> int:
    """Mines worth building: fewer on a resource-poor world (E10)."""
    settings = settings or ExpansionSettings()
    grade = resource_grade(planet, settings)
    if grade == "rich":
        return settings.develop_mines_rich
    if grade == "medium":
        return (settings.develop_mines + settings.develop_mines_rich) // 2
    return settings.develop_mines


def colonist_goal(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    *,
    mines: int | None = None,
) -> int:
    """Colonists a colony needs to run its factories and mines (E10).

    A native tax base also needs enough colonists to saturate its native
    tax income (``Min(Colonist_clans, Natives_due)``): the structural goal
    is raised to :func:`vgap_bot.economy.native_tax_colonist_target`, still
    bounded by the climate capacity.  Without natives the goal is exactly
    the old ``develop_colonists_*`` one.
    """
    settings = settings or ExpansionSettings()
    mines = mines_goal(planet, settings) if mines is None else mines
    wanted = max(settings.develop_factories, mines)
    wanted = max(
        settings.develop_colonists_min,
        min(settings.develop_colonists_max, wanted),
    )
    capacity = max(1, planet.colonist_capacity)
    return min(capacity, wanted)


@dataclass(frozen=True)
class DevelopmentPackage:
    """Cargo one development freighter should bring to a colony (E10)."""

    colonists: int = 0
    supplies: int = 0
    credits: int = 0
    factories_goal: int = 0
    mines_goal: int = 0
    grade: str = ""
    reason: str = ""

    @property
    def cargo(self) -> int:
        return self.colonists + self.supplies

    @property
    def empty(self) -> bool:
        return self.cargo == 0 and self.credits == 0


def development_package(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    *,
    ship_cargo: int = 1000,
    colonists_available: int = 10**9,
    supplies_available: int = 10**9,
    credits_available: int = 10**9,
) -> DevelopmentPackage:
    """Cargo of one development run, sized from the planet (E10 step 2).

    The base is 100 factories and 100-200 mines: a colonist count that can
    run them, one supply per structure and 3/4 mc per factory/mine.  A
    resource-poor world gets fewer mines, native worlds only take money when
    home can spare it, and bovinoids get the rest of the hold as supplies.
    Everything is capped by the ship's hold and by what home has.
    """
    settings = settings or ExpansionSettings()
    grade = resource_grade(planet, settings)
    factories = settings.develop_factories
    mines = mines_goal(planet, settings)
    # Bring only what the planet still needs (FIX-107): a starting world
    # that already carries 900 colonists and 100 factories was being sent
    # another full "goal" load every few turns (70 colonists + 1100 mc in
    # the seed-202 race-10 arena logs) while reachable free worlds starved.
    colonists = max(
        0, colonist_goal(planet, settings, mines=mines) - planet.colonists
    )
    supplies = max(
        0,
        min(settings.develop_supplies_max, factories + mines)
        - planet.supplies,
    )
    credits = (
        max(0, factories - planet.factories) * FACTORY_CREDIT_COST
        + max(0, mines - planet.mines) * MINE_CREDIT_COST
    )

    # Natives are a tax base of their own: money is optional, only bring it
    # when home can spare it (E10).
    if planet.natives > 0 and credits_available < settings.develop_credits:
        credits = 0

    hold = max(0, ship_cargo)
    colonists = min(colonists, hold, max(0, colonists_available))
    free = max(0, hold - colonists)
    if planet.species == BOVINOID_SPECIES:
        # Bovinoids produce supplies: fill the rest of the hold with them,
        # but only while the colony still needs supplies (FIX-107).
        supplies = (
            min(free, max(0, supplies_available))
            if supplies > 0
            else 0
        )
    else:
        supplies = min(supplies, free, max(0, supplies_available))
    credits = min(credits, max(0, credits_available))
    return DevelopmentPackage(
        colonists=colonists,
        supplies=supplies,
        credits=credits,
        factories_goal=factories,
        mines_goal=mines,
        grade=grade,
        reason=(
            f"{grade} resources: {factories} factories / {mines} mines -> "
            f"{colonists} colonists, {supplies} supplies, {credits} mc"
        ),
    )


def colony_role(
    planet: WorldPlanet, settings: ExpansionSettings | None = None
) -> str:
    """``credit`` for a native tax base, ``resource`` for a mining world.

    A native world with a useful species (not amorphous) pays taxes, so the
    wave-2 package only needs supplies and colonists there; a world without
    natives develops from its surface/core minerals and needs money too.
    """
    settings = settings or ExpansionSettings()
    if (
        planet.natives > 0
        and planet.species != 5
        and _species_value(planet.species) > 0
    ):
        return COLONY_CREDIT
    return COLONY_RESOURCE


def colony_value(
    planet: WorldPlanet, settings: ExpansionSettings | None = None
) -> float:
    """Wave-2 value of a colony: native tax base plus mineral wealth.

    Natives with a useful species make a credit centre; surface and core
    reserves make a resource centre.  Used to rank bootstrap colonies when
    there are fewer freighters than colonies.
    """
    value = 0.0
    natives = planet.natives
    if natives > 0 and planet.species != 5:
        value += 80.0
        value += min(200.0, math.log10(max(1, natives)) * 60.0)
        value += _species_value(planet.species)
    wealth = planet.ground_total + planet.mined_total
    if wealth > 0:
        value += min(240.0, wealth / 20.0)
    return value


def bootstrap_need(
    planet: WorldPlanet, settings: ExpansionSettings | None = None
) -> tuple[int, int, int]:
    """(colonists, supplies, credits) for the first 100 factories/100 mines.

    Colonists raise the PHost factory/mine caps; 100 supplies is enough for
    the first structure batch because the factories then produce one supply
    per factory each turn; the money is exactly 3 mc per factory and 4 mc
    per mine still missing.
    """
    settings = settings or ExpansionSettings()
    factories = settings.develop_factories
    mines = settings.develop_mines
    colonist_target = min(
        max(1, planet.colonist_capacity), max(factories, mines)
    )
    colonists = max(0, colonist_target - planet.colonists)
    supplies = max(
        0, min(settings.develop_supplies_max, factories) - planet.supplies
    )
    credits = (
        max(0, factories - planet.factories) * FACTORY_CREDIT_COST
        + max(0, mines - planet.mines) * MINE_CREDIT_COST
    )
    return colonists, supplies, credits


def bootstrap_package(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    *,
    ship_cargo: int = 1000,
    colonists_available: int = 10**9,
    supplies_available: int = 10**9,
    credits_available: int = 10**9,
) -> DevelopmentPackage:
    """Cargo of one wave-2 bootstrap run (100 factories / 100 mines).

    Supplies are loaded first (the minimum that starts production), then
    colonists up to the hold.  A credit centre gets money only when the hub
    can fully fund it: its natives pay the bills.  A resource centre takes
    every credit the hub can spare; the route loop brings the rest on the
    next run.

    With :attr:`ExpansionSettings.early_phase` set (2 pre-Merlin, 3 after)
    the early-colonisation policy replaces this package:
    :func:`early_colonisation_package`.
    """
    settings = settings or ExpansionSettings()
    if early_phase(settings) != EARLY_PHASE_LEGACY:
        return early_colonisation_package(
            planet,
            settings,
            ship_cargo=ship_cargo,
            colonists_available=colonists_available,
            supplies_available=supplies_available,
            credits_available=credits_available,
        )
    role = colony_role(planet, settings)
    colonists_need, supplies_need, credits_need = bootstrap_need(
        planet, settings
    )
    hold = max(0, ship_cargo)
    supplies = min(supplies_need, hold, max(0, supplies_available))
    free = max(0, hold - supplies)
    colonists = min(colonists_need, free, max(0, colonists_available))
    free -= colonists
    if role == COLONY_CREDIT:
        # A tax base grows with every colonist: the rest of the hold is
        # colonists (up to the climate limit), not more supplies.
        room = max(0, planet.colonist_capacity - planet.colonists - colonists)
        colonists += min(
            free, room, max(0, colonists_available - colonists)
        )
    else:
        # A mining world keeps building past the first 100/100: spare hold
        # is supplies for the next structures.
        extra = max(
            0,
            min(
                settings.develop_supplies_max,
                settings.develop_factories + settings.develop_mines,
            )
            - planet.supplies
            - supplies,
        )
        supplies += min(free, extra, max(0, supplies_available - supplies))
    credits = min(credits_need, max(0, credits_available))
    if role == COLONY_CREDIT and credits_available < credits_need:
        # Natives are the tax base: never starve the hub for cash.
        credits = 0
    return DevelopmentPackage(
        colonists=colonists,
        supplies=supplies,
        credits=credits,
        factories_goal=settings.develop_factories,
        mines_goal=settings.develop_mines,
        grade=resource_grade(planet, settings),
        reason=(
            f"{role} colony: bootstrap "
            f"{settings.develop_factories}/{settings.develop_mines} -> "
            f"{colonists} colonists, {supplies} supplies, {credits} mc"
        ),
    )


def colonist_happiness_delta(planet: WorldPlanet, tax: int) -> float:
    """PHost CHAPPY change for *tax* (same formula as economy.py)."""
    return (
        10
        - math.sqrt(max(0, planet.colonists) / 10000)
        - abs(planet.temperature - 50) / 100
        - (planet.mines + planet.factories) / 300
        - tax * 0.8
    )


# ``native_happiness_delta`` is imported from economy: one PHost formula
# (including the native government number and the Avian bonus) for both
# planners.


def colonist_tax_allowed(planet: WorldPlanet) -> bool:
    """True when *planet* is large enough to tax colonists (>= 1M people)."""
    return int(getattr(planet, "colonists", 0) or 0) >= MIN_TAXABLE_COLONISTS


def early_colonist_phase(planet: WorldPlanet) -> bool:
    """True below one million colonists, where Ctax stays 0."""
    return int(getattr(planet, "colonists", 0) or 0) < MIN_TAXABLE_COLONISTS


def colonist_tax_is_zero(planet: WorldPlanet) -> bool:
    return early_colonist_phase(planet)


def tax_rates(
    planet: WorldPlanet, *, income_limit: int | None = None
) -> tuple[int, int]:
    """(colonist, native) tax rates the happiness policy chooses."""
    settings = EconomySettings(tax_policy="balanced")
    if early_colonist_phase(planet):
        colonist = 0
    else:
        colonist = choose_colonist_tax(planet, settings, limit=income_limit)
    native = choose_native_tax(
        planet, settings, limit=income_limit, colonist_tax=colonist
    )
    return colonist, native


def tax_potential(
    planet: WorldPlanet, *, income_limit: int | None = None
) -> int:
    """Tax income the planet can sustain without losing happiness."""
    colonist, native = tax_rates(planet, income_limit=income_limit)
    return planet_tax_income(
        planet, colonist, native, limit=income_limit
    )


def is_very_good_tax_planet(
    planet: WorldPlanet, *, income_limit: int | None = None
) -> bool:
    """VERY GOOD tax planet: potential >= 1000 mc/turn, no happiness loss."""
    if tax_potential(planet, income_limit=income_limit) < 1000:
        return False
    colonist, native = tax_rates(planet, income_limit=income_limit)
    if colonist_happiness_delta(planet, colonist) < 0:
        return False
    if planet.natives > 0 and planet.species != 5:
        if native_happiness_delta(planet, native) < 0:
            return False
    return True


# Aliases for the good-planet definition.
is_good_tax_planet = is_very_good_tax_planet
very_good_tax_planet = is_very_good_tax_planet
is_very_good_planet = is_very_good_tax_planet
good_tax_planet = is_very_good_tax_planet


class TaxChoice(tuple):
    """Result of :func:`best_tax_with_happy_floor`: (tax, income)."""

    def __new__(
        cls,
        tax: int,
        income: int,
        *,
        colonist_tax: int | None = None,
        native_tax: int | None = None,
    ):
        obj = super().__new__(cls, (int(tax), int(income)))
        obj.colonist_tax = int(tax) if colonist_tax is None else int(colonist_tax)
        obj.native_tax = 0 if native_tax is None else int(native_tax)
        obj.tax = obj[0]
        obj.income = obj[1]
        return obj

    def __getitem__(self, index):
        return super().__getitem__(index)


def best_tax_with_happy_floor(
    planet: WorldPlanet,
    *,
    happy_floor: float = -5.0,
    native_floor: float = 0.0,
    income_limit: int | None = None,
) -> TaxChoice:
    """Maximum sustainable tax with colonist happiness >= *happy_floor*.

    Native happiness stays consistent (>= *native_floor*, default 0).  Returns
    a :class:`TaxChoice` (tax, income) where ``tax`` is the colonist tax rate.
    """
    best_c = 0
    for t in range(100, -1, -1):
        if colonist_happiness_delta(planet, t) < happy_floor:
            continue
        if income_limit is not None and planet_tax_income(
            planet, t, 0
        ) > income_limit:
            continue
        best_c = t
        break
    best_n = 0
    if getattr(planet, "natives", 0) > 0 and getattr(planet, "species", 0) != 5:
        for t in range(100, -1, -1):
            if native_happiness_delta(planet, t) < native_floor:
                continue
            if income_limit is not None and planet_tax_income(
                planet, best_c, t
            ) > income_limit:
                continue
            best_n = t
            break
    income = planet_tax_income(planet, best_c, best_n, limit=income_limit)
    return TaxChoice(best_c, income, colonist_tax=best_c, native_tax=best_n)


# Aliases for the tax-floor helper.
best_tax_with_floor = best_tax_with_happy_floor
max_tax_with_happy_floor = best_tax_with_happy_floor
sustainable_tax = best_tax_with_happy_floor
best_tax_floor = best_tax_with_happy_floor


def is_developed(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    *,
    income_limit: int | None = None,
) -> bool:
    """True when a colony can join the logistics chain (E10 step 3).

    Developed means 100+ factories, 100+ mines and enough colonists to run
    them while the maximum tax that keeps happiness from falling still
    yields income.
    """
    settings = settings or ExpansionSettings()
    if planet.factories < settings.develop_factories:
        return False
    if planet.mines < settings.develop_mines:
        return False
    if planet.colonists < min(
        settings.develop_colonists_min, planet.colonist_capacity
    ):
        return False
    colonist, native = tax_rates(planet, income_limit=income_limit)
    if planet.colonists > 0 and colonist_happiness_delta(planet, colonist) < 0:
        return False
    if (
        planet.natives > 0
        and planet.species != 5
        and native_happiness_delta(planet, native) < 0
    ):
        return False
    potential = tax_potential(planet, income_limit=income_limit)
    if potential > 0:
        return True
    # Early-phase colonies (colonist tax forced to 0) can still be developed
    # when their structures and happiness are in place.
    if early_colonist_phase(planet):
        return True
    return False


def development_need(
    planet: WorldPlanet, settings: ExpansionSettings
) -> tuple[int, int]:
    """(colonists, supplies) still missing before *planet* is developed."""
    mines = mines_goal(planet, settings)
    colonist_target = colonist_goal(planet, settings, mines=mines)
    supply_target = min(
        settings.develop_supplies_max,
        settings.develop_factories + mines,
    )
    return (
        max(0, colonist_target - planet.colonists),
        max(0, supply_target - planet.supplies),
    )


def rank_targets(
    world: World, settings: ExpansionSettings | None = None
) -> list[ExpansionTarget]:
    """Rank scanned planets: natives/minerals first, empty worlds last.

    Unowned worlds are colonisation targets.  Owned worlds other than the
    home hub are *developing* targets: they are kept in the list while they
    still need colonists or supplies, so the next freighter resupplies them
    instead of forgetting them.
    """
    settings = settings or ExpansionSettings()
    income_limit = world_income_limit(world)
    home = _home_planet(world)
    home_position = None
    if home is not None:
        home_position = home.position or world.map.planet_position(home.id)
    targets: list[ExpansionTarget] = []

    for planet in world.planets.values():
        position = planet.position or world.map.planet_position(planet.id)
        distance = (
            world.map.distance(home_position, position)
            if home_position is not None and position is not None
            else None
        )
        if planet.owner == world.player:
            if home is not None and planet.id == home.id:
                continue
            if is_developed(planet, settings, income_limit=income_limit):
                continue
            colonist_need, supply_need = development_need(planet, settings)
            role = colony_role(planet, settings)
            score = (
                settings.develop_bonus
                + min(200.0, colonist_need / 5.0)
                + min(100.0, supply_need / 10.0)
                + min(100.0, planet.factories / 2.0)
            )
            targets.append(
                ExpansionTarget(
                    planet_id=planet.id,
                    position=position,
                    score=score,
                    natives=planet.natives,
                    species=planet.species,
                    mineral_wealth=planet.mineral_wealth,
                    climate_limit=planet.colonist_capacity,
                    distance=distance,
                    developing=True,
                    colonist_need=colonist_need,
                    supply_need=supply_need,
                    kind=role,
                    reason=(
                        f"develop {role} colony #{planet.id}: needs "
                        f"{colonist_need} colonists / {supply_need} supplies"
                    ),
                )
            )
            continue
        if planet.owner != 0:
            continue  # somebody else's world
        if planet.species == 5:
            continue  # amorphous natives eat the settlers
        climate = planet.colonist_capacity
        if climate < settings.min_colony_climate:
            continue
        score = planet_target_score(planet, distance=distance)
        natives = planet.natives
        wealth = planet.mineral_wealth
        if natives > 0:
            reason = f"natives {natives} (species {planet.species})"
        elif wealth > 0:
            reason = f"minerals {wealth} kt"
        else:
            reason = "empty world with a good climate"
        targets.append(
            ExpansionTarget(
                planet_id=planet.id,
                position=position,
                score=score,
                natives=natives,
                species=planet.species,
                mineral_wealth=wealth,
                climate_limit=climate,
                distance=distance,
                reason=reason,
            )
        )
    # A colony that is already ours and needs supplies comes first: E10
    # develops a settled world before looking for the next one -- but only
    # inside the home cluster.  In a fresh universe the extra starting
    # worlds are scattered hundreds of light-years from the hub (seed 201:
    # race 3's planet 361 is ~800 ly away); a freighter on one tank cannot
    # reach them, the cargo mission was silently dropped every turn, and
    # reachable free worlds with score 1000+ never got a ship at all
    # (FIX-107).  Far developing worlds keep their place in the list, after
    # the unowned claims they used to block.
    def group(target) -> int:
        if not target.developing:
            return 1
        if target.distance is None or target.distance <= settings.radius:
            return 0
        return 2

    targets.sort(
        key=lambda target: (group(target), -target.score, target.planet_id)
    )
    return targets[: settings.max_targets]


# ---------------------------------------------------------------------------
# Freighter and scout engine selection
# ---------------------------------------------------------------------------
#: Hull mass at or below which a hull counts as a light scout (user rule).
LIGHT_SCOUT_MASS = 100

#: Cargo at or above which a hull is a logistics ship, whatever role the
#: profile or the expansion plan gave it (user rule: a 1000+ kt hold is the
#: logistics loop, never a scout).
LOGISTICS_CARGO = 1000

#: Cargo at or above which an unarmed hull is a transport even when the plan
#: calls it a colonizer/scout: Medium/Large Freighters (200/1200/2600 kt) are
#: the logistics loop and need the Transwarp drive, never the scout drive.
#: A small hold (Small Freighter, 70 kt) keeps the early scout drive.
TRANSPORT_CARGO = 200

#: Quantum Drive 7 is engine tech 7 in the standard list.  A scout or
#: colonizer below it cannot reach its targets, so the hull is deferred
#: rather than built on the starting drive (user rule).
SCOUT_ENGINE_TECH = 7
#: Transports and logistics hulls want the best drive the base can build
#: (engine tech 10 when the tech and the money are there).
LOGISTICS_ENGINE_TECH = 10
#: Engine tech each build role aims for.
ROLE_ENGINE_TECH: dict[str, int] = {
    "scout": SCOUT_ENGINE_TECH,
    "colonizer": SCOUT_ENGINE_TECH,
    "transport": LOGISTICS_ENGINE_TECH,
    "logistics": LOGISTICS_ENGINE_TECH,
    "freighter": LOGISTICS_ENGINE_TECH,
    "tanker": LOGISTICS_ENGINE_TECH,
}
#: Legacy engine id of the standard list's Quantum Drive 7.
SCOUT_ENGINE = 7

#: Early-colonisation engine policy (``vgap_bot.engine_policy``): the phase
#: each engine role is ranked in.  Scouts and colonisers fly in phase 1, the
#: cargo loop in phase 2, warships in phase 3.
ENGINE_ROLE_PHASE: dict[str, int] = {
    "scout": 1,
    "colonizer": 1,
    "transport": 2,
    "logistics": 2,
    "freighter": 2,
    "tanker": 2,
    "warship": 3,
}

#: Warp the early roles must reach: 9 is full speed and keeps the agreed
#: picks (TList scout -> Quantum 7, PLIST scout -> Dimesexta 4, TList
#: transport phase 2 -> Transwarp 9, PLIST transport phase 2 -> engine 7).
ENGINE_REQUIRED_WARP = 9

#: Roles the engine policy ranks; any other role keeps the old rule.
ENGINE_POLICY_ROLES = tuple(ENGINE_ROLE_PHASE)


def dominant_engine_role(
    role: str,
    *,
    cargo: int = 0,
    hull_class: str = "",
    firepower: int = 0,
) -> str:
    """Engine role of a hull after its hold and class are taken into account.

    A multi-role hull can be ranked as a scout by the profile and still be
    the logistics loop: a transport-class hull, a 1000+ kt hold, or an
    unarmed hull with a 200+ kt hold gets the logistics drive, never the
    scout drive (user rule).  A small hold keeps the role the caller gave
    it -- early scouting and colonisation stay on Quantum Drive 7 -- and an
    armed hull is never downgraded to a transport by its cargo alone.
    """
    if role not in ("scout", "colonizer"):
        return role
    if hull_class == "transport":
        return "transport"
    if cargo >= LOGISTICS_CARGO:
        return "transport"
    if cargo >= TRANSPORT_CARGO and firepower <= 0:
        return "transport"
    return role


def engine_fuel_table(
    engines: Mapping[int, object],
    profile: hull_roles.HullProfile | None = None,
    fuel: Mapping[int, Sequence[int]] | None = None,
):
    """Fuel table for the engine policy, or ``None`` when there is none.

    An explicit *fuel* wins.  With a *profile* whose engine table is the one
    being ranked, the profile's own fuel data is used (it describes exactly
    these engines).  Otherwise the live ``ENGINE_FUEL`` of
    :mod:`vgap_bot.military` is imported lazily: expansion is imported by
    military, so a module-level import would be a cycle.
    """
    if fuel:
        return fuel
    if profile is not None and engines is profile.engines:
        table = {
            engine_id: spec.fuel
            for engine_id, spec in profile.engines.items()
            if getattr(spec, "fuel", ())
        }
        if table:
            return table
    try:
        from . import military
    except ImportError:  # pragma: no cover - military always exists
        return None
    table = getattr(military, "ENGINE_FUEL", None)
    return table or None


def choose_engine(
    engines: Mapping[int, object],
    tech: int,
    *,
    hull_mass: int,
    hull_engines: int = 1,
    scout: bool = False,
    hull_id: int | None = None,
    role: str | None = None,
    hull_cargo: int = 0,
    hull_class: str = "",
    hull_firepower: int = 0,
    profile: hull_roles.HullProfile | None = None,
    fuel: Mapping[int, Sequence[int]] | None = None,
    phase: int | str | None = None,
    required_warp: int | None = None,
    current_etech: int | None = None,
    n_engines: int | None = None,
) -> int:
    """Engine for a new hull under the role rules, else the cheapest.

    A role with an engine target (:data:`ROLE_ENGINE_TECH`) gets the best
    drive at or below that tech: scouts and colonizers need engine tech
    :data:`SCOUT_ENGINE_TECH` (Quantum Drive 7 in the standard list) and are
    deferred (0) below it, transports/logistics take the highest drive the
    base can build.  A transport-class hull or a 200+ kt unarmed hold always
    counts as logistics even when the caller passed a scout/colonizer role
    (:func:`dominant_engine_role`).
    Engine tech 1 (the starting drive) is never handed to such a role: a
    ship that cannot move is worse than no ship (user rule).  With a
    *profile* its recommendation breaks ties among the legal drives.

    A role in :data:`ENGINE_POLICY_ROLES` is ranked by
    :func:`vgap_bot.engine_policy.select_engine`: the role's phase
    (:data:`ENGINE_ROLE_PHASE`, *phase* overrides it) and a required cruise
    warp (*required_warp*, default :data:`ENGINE_REQUIRED_WARP` = 9) decide
    which drives are eligible, and the cheapest entry cost among them wins.
    The fuel table is *fuel* when given, else the profile's own table (when
    the profile's engines are being ranked), else the live ``ENGINE_FUEL``
    of :mod:`vgap_bot.military` (lazy import).  Without a fuel table the old
    rule below ranks the role.  *current_etech* is the Etech the base has
    now (defaults to *tech*) and *n_engines* the number of engines of the
    hull (defaults to *hull_engines*); both only feed the entry cost.

    Without a role the old rule applies: engine :data:`SCOUT_ENGINE` for a
    light scout (mass <= :data:`LIGHT_SCOUT_MASS`), else the cheapest legal
    drive.  Returns 0 when the tech allows no usable engine.
    """
    valid = [
        engine_id
        for engine_id, spec in engines.items()
        if int(getattr(spec, "tech", 0) or 0) <= tech
    ]
    if not valid:
        return 0

    def engine_tech(engine_id: int) -> int:
        return int(getattr(engines[engine_id], "tech", 0) or 0)

    cheapest = min(
        valid,
        key=lambda engine_id: (
            int(getattr(engines[engine_id], "cost", 0) or 0),
            engine_id,
        ),
    )
    if not hull_cargo and profile is not None and hull_id is not None:
        info = profile.hull(hull_id)
        if info is not None:
            hull_cargo = int(info.cargo)
    wanted_role = dominant_engine_role(
        role or ("scout" if scout else ""),
        cargo=hull_cargo,
        hull_class=hull_class,
        firepower=hull_firepower,
    )
    target = ROLE_ENGINE_TECH.get(wanted_role)
    policy_phase = ENGINE_ROLE_PHASE.get(wanted_role)
    if policy_phase is not None:
        fuel_table = engine_fuel_table(engines, profile, fuel)
        if fuel_table:
            from . import engine_policy

            max_tech = tech if target is None else min(tech, target)
            selected = engine_policy.select_engine(
                engines,
                fuel_table,
                max_tech,
                policy_phase if phase is None else phase,
                wanted_role,
                required_warp=(
                    ENGINE_REQUIRED_WARP
                    if required_warp is None
                    else required_warp
                ),
                current_etech=tech if current_etech is None else current_etech,
                n_engines=(
                    hull_engines if n_engines is None else n_engines
                ) or 1,
            )
            # 0 means the tech or the warp floor allows no drive: the hull
            # is deferred exactly like the old target rule below.
            return int(selected) if selected > 0 else 0
    if target is not None:
        legal = [engine_id for engine_id in valid if engine_tech(engine_id) <= target]
        if not legal:
            return 0
        best_tech = max(engine_tech(engine_id) for engine_id in legal)
        if best_tech <= 1:
            # Only the starting drive exists: defer the hull.
            return 0
        # P4: scout/colonizer need tech 7; transport/logistics need tech 10.
        # Never build these roles below target drive (no engine 7/6 transport).
        if wanted_role in ("scout", "colonizer", "transport", "logistics", "freighter", "tanker") and best_tech < target:
            return 0
        candidates = [
            engine_id for engine_id in legal if engine_tech(engine_id) == best_tech
        ]
        if profile is not None and hull_id is not None:
            recommended = profile.recommended_engine(
                hull_id, wanted_role, max_tech=min(tech, target)
            )
            if recommended in candidates:
                return recommended
        # On a tie the higher engine id is the more advanced drive.
        return max(candidates)

    if profile is not None and hull_id is not None and wanted_role:
        recommended = profile.recommended_engine(
            hull_id, wanted_role, max_tech=tech
        )
        if recommended and recommended in valid:
            return recommended
    if (
        (scout or (hull_mass <= LIGHT_SCOUT_MASS and hull_engines <= 2))
        and SCOUT_ENGINE in valid
    ):
        return SCOUT_ENGINE
    return cheapest


def choose_freighter_hull(
    hulls: Mapping[int, object],
    allowed: Sequence[int],
    needed_cargo: int,
    *,
    max_cargo: int = 1000,
    profile: hull_roles.HullProfile | None = None,
    race: int = 0,
) -> int | None:
    """Smallest buildable hull with at least *needed_cargo* hold.

    The expert rule is small -> medium -> up to 1000 kt: the cheapest hull
    that fits is preferred, and nothing above *max_cargo* is ever ordered.

    With a *profile* the hulls the logistics phase ranks (their role is
    ``transport``) are considered first; the smallest hold among them wins,
    so a custom ship list that lacks the usual freighter moves the choice to
    its own transport hull.  Without a usable profile the plain cargo rule
    above is the fallback.
    """
    if needed_cargo <= 0:
        return None
    ranked: dict[int, int] = {}
    if profile is not None:
        try:
            choices = hull_roles.hulls_for_phase(
                "logistics", profile=profile, race=race
            )
        except (hull_roles.HullProfileError, ValueError):
            choices = []
        for index, choice in enumerate(choices):
            if choice.role_score("transport") > 0:
                ranked.setdefault(choice.hull_id, index)
    candidates: list[tuple[int, int, int]] = []
    for hull_id in allowed:
        spec = hulls.get(hull_id)
        cargo = int(getattr(spec, "cargo", 0) or 0)
        if not needed_cargo <= cargo <= max_cargo:
            continue
        # Never mistake a warship with a cargo hold for a freighter.
        if (
            getattr(spec, "weapon", 0)
            or getattr(spec, "torp", 0)
            or getattr(spec, "bays", 0)
        ):
            continue
        candidates.append((ranked.get(hull_id, len(ranked) + 1), cargo, hull_id))
    if not candidates:
        return None
    return min(candidates)[2]


def _hull_role_score(
    profile: hull_roles.HullProfile | None, hull_id: int, role: str
) -> float:
    """Role score of a hull, 0 without a profile (keeps the old order)."""
    if profile is None:
        return 0.0
    return profile.role_score(hull_id, role)



def _ship_cargo_used(ship) -> int:
    record = ship.ship
    return (
        record.col
        + record.eleS
        + record.eleT
        + record.eleD
        + record.eleM
        + record.fish
    )


def _hauler_load(
    planet: WorldPlanet,
    ship,
    hull_cargo: Callable[[int], int],
    *,
    credit_reserve: int = HAUL_CREDIT_RESERVE,
) -> tuple[dict[int, int], dict[int, int]]:
    """Cargo a returning route freighter takes home.

    Credits above *credit_reserve* go home first (cash needs no hold): the
    base that can spend them is there, not on the colony.  A bootstrap
    colony raises the reserve so the money it still needs for its first
    factories/mines stays on the planet.  The colony keeps
    :data:`HAUL_MINERAL_RESERVE` of each mineral; the free hold is filled
    in duranium-tritanium-molybdenum order because duranium is the
    scarcest input of the alchemy hull and most ship builds.  Returns
    ``(ship cargo values, planet cargo values)`` as absolute numbers for
    the paired TRN orders.
    """
    free = hull_cargo(ship.hull) - _ship_cargo_used(ship)
    load: dict[int, int] = {}
    planet_load: dict[int, int] = {}
    # Cash rides outside the hold: even a full freighter brings the
    # colony's surplus credits home to the base that can spend them.
    credits = max(0, planet.credits - credit_reserve)
    if credits > 0:
        load[SHIP_CARGO_CREDITS] = ship.ship.cash + credits
        planet_load[PLANET_CARGO_CREDITS] = planet.credits - credits
    if free <= 0:
        return load, planet_load
    for ship_code, planet_code, attr, mineral in (
        (SHIP_CARGO_D, PLANET_CARGO_D, "eleD", "D"),
        (SHIP_CARGO_T, PLANET_CARGO_T, "eleT", "T"),
        (SHIP_CARGO_M, PLANET_CARGO_M, "eleM", "M"),
    ):
        stock = planet.mined(mineral)
        take = min(free, max(0, stock - HAUL_MINERAL_RESERVE))
        if take <= 0:
            continue
        load[ship_code] = getattr(ship.ship, attr) + take
        planet_load[planet_code] = stock - take
        free -= take
        if free <= 0:
            break
    return load, planet_load


def plan_cargo(
    world: World,
    targets: Sequence[ExpansionTarget],
    settings: ExpansionSettings,
    *,
    hull_cargo: Callable[[int], int],
    reserved: Sequence[int] = (),
    profile: hull_roles.HullProfile | None = None,
) -> tuple[list[CargoMission], list[RecallOrder], FreighterNeed | None]:
    """Load a freighter at home and send it to the best target.

    When no freighter is in orbit the nearest empty one is recalled; if the
    fleet has none at all, a build request for the smallest useful cargo
    size is returned.  *reserved* ships are kept for another mission (the
    Lizard Hissssss or a logistics route) and are never loaded or recalled.
    With a *profile* a hull whose role is ``transport`` is preferred when
    two ships have the same free hold.
    """
    home = _home_planet(world)
    if home is None or not targets:
        return [], [], None
    home_position = home.position or world.map.planet_position(home.id)
    if home_position is None:
        return [], [], None
    kept = set(reserved)

    at_home = [
        ship
        for ship in world.owned_ships
        if hull_cargo(ship.hull) > 0
        and ship.position == home_position
        and ship.id not in kept
    ]
    at_home.sort(
        key=lambda ship: (
            -(hull_cargo(ship.hull) - _ship_cargo_used(ship)),
            -_hull_role_score(profile, ship.hull, "transport"),
            -ship.ship.eleN,
            ship.id,
        )
    )
    # Try the targets in ranked order: a colony whose package cannot be paid
    # this turn must not block the next one.  Targets beyond two coverage
    # radii (~324 ly) are tried only when no nearer claim can be paid: a
    # freighter on one tank cannot reach (or even start toward) a world
    # 800 ly away, and serving it first silently dropped the mission in
    # the translation to ship tasks every turn (FIX-107, seed 201 race 3).
    ordered_targets = sorted(
        targets,
        key=lambda target: (
            0
            if target.distance is None or target.distance <= 2 * settings.radius
            else 1
        ),
    )
    # A free world a loaded coloniser is already flying to (its RST
    # waypoint resolves to that planet) must not get a second ship every
    # turn: seed 201 race 1 launched a new 1-colonist freighter at planet
    # 205 on five consecutive turns while the first was still crawling
    # there on 14 kt of fuel (FIX-107).
    claimed: set[int] = set()
    for ship in world.owned_ships:
        record = ship.ship
        if record.col <= 0 or not (record.xWay or record.yWay):
            continue
        destination = (
            record.xShip + record.xWay,
            record.yShip + record.yWay,
        )
        pid = world.any_planet_at(destination)
        if pid is not None:
            claimed.add(pid)
    for target in ordered_targets:
        if target.position is None:
            continue
        if not target.developing and target.planet_id in claimed:
            continue
        target_planet = world.planet(target.planet_id)
        if target.developing and target_planet is None:
            continue
        for ship in at_home:
            capacity = hull_cargo(ship.hull)
            free = capacity - _ship_cargo_used(ship)
            if free < settings.min_freighter_cargo:
                continue
            if target.developing:
                package = development_package(
                    target_planet,
                    settings,
                    ship_cargo=free,
                    colonists_available=max(
                        0, home.colonists - settings.home_colonist_reserve
                    ),
                    supplies_available=max(
                        0, home.supplies - settings.home_supply_reserve
                    ),
                    credits_available=max(
                        0, home.credits - settings.home_credit_reserve
                    ),
                )
                if package.empty:
                    continue
                colonists = package.colonists
                supplies = package.supplies
                credits = package.credits
                secure = False
                reason = (
                    f"resupply planet #{target.planet_id} "
                    f"({package.reason})"
                )
            else:
                early = early_phase(settings)
                package = None
                if early != EARLY_PHASE_LEGACY and target_planet is not None:
                    package = early_colonisation_package(
                        target_planet,
                        settings,
                        ship_cargo=free,
                        colonists_available=max(
                            0, home.colonists - settings.home_colonist_reserve
                        ),
                        supplies_available=max(
                            0, home.supplies - settings.home_supply_reserve
                        ),
                        credits_available=max(
                            0, home.credits - settings.home_credit_reserve
                        ),
                    )
                if package is not None:
                    # Early-colonisation policy: settle with the phase
                    # package (phase 2 natives, phase 3 weak worlds) instead
                    # of the minimal one-colonist claim.
                    if package.empty:
                        continue
                    colonists = package.colonists
                    supplies = package.supplies
                    credits = package.credits
                    secure = False
                    reason = (
                        f"settle planet #{target.planet_id} in phase "
                        f"{early} ({package.reason})"
                    )
                else:
                    # E10 step 1: claim a free world with a single colonist.
                    # A ship that already carries colonists cannot make a
                    # minimal claim -- the colonize mission drops its whole
                    # load.
                    if ship.ship.col > 0:
                        continue
                    colonists = min(
                        settings.secure_colonists,
                        free,
                        max(
                            0,
                            home.colonists - settings.home_colonist_reserve,
                        ),
                    )
                    if colonists <= 0:
                        continue
                    supplies = 0
                    credits = 0
                    secure = True
                    reason = (
                        f"secure planet #{target.planet_id} "
                        f"({target.reason}): {colonists} colonist(s)"
                    )
            mission = CargoMission(
                ship_id=ship.id,
                home_planet_id=home.id,
                target_planet_id=target.planet_id,
                waypoint=target.position,
                colonists=ship.ship.col + colonists,
                supplies=ship.ship.eleS + supplies,
                credits=ship.ship.cash + credits,
                develop=target.developing,
                secure=secure,
                reason=reason,
            )
            return [mission], [], None

    # No freighter in orbit: recall the nearest empty one.  A freighter that
    # is already carrying cargo is left alone -- pulling it home would fight
    # its own colony run.
    recalls: list[RecallOrder] = []
    cargo_ships = [
        ship
        for ship in world.owned_ships
        if hull_cargo(ship.hull) > 0 and ship.id not in kept
    ]
    candidates = [
        ship
        for ship in cargo_ships
        if _ship_cargo_used(ship) == 0
        and ship.ship.col == 0
        and ship.position != home_position
    ]
    candidates.sort(
        key=lambda ship: (
            world.map.distance(ship.position, home_position),
            ship.id,
        )
    )
    if candidates:
        ship = candidates[0]
        distance = world.map.distance(ship.position, home_position)
        warp = warp_for_distance(distance)
        recalls.append(
            RecallOrder(
                ship_id=ship.id,
                home_planet_id=home.id,
                waypoint=home_position,
                distance=distance,
                warp=warp,
                turns=turns_at_warp(distance, warp),
                reason=(
                    f"recall freighter #{ship.id} to #{home.id} for cargo "
                    f"({distance:.0f} ly, warp {warp})"
                ),
            )
        )
        return [], recalls, None

    # A freighter already sits at home (maybe full) or is busy elsewhere:
    # unload/finish first next turn.  Tiny first-wave scouts are not
    # freighters for this purpose: with only those in the fleet the wave-2
    # loop still asks the base for a real transport.
    needed = min(
        settings.freighter_max_cargo,
        settings.develop_colonists_min + settings.develop_mines,
    )
    usable = [
        ship
        for ship in world.owned_ships
        if hull_cargo(ship.hull) >= needed and ship.id not in kept
    ]
    if (at_home or cargo_ships) and usable:
        return [], [], None

    # No freighter with a real hold: ask the base for one.
    if world.ship_slots_left > 0 and home.has_base:
        return (
            [],
            [],
            FreighterNeed(
                cargo=needed,
                base_planet_id=home.id,
                target_planet_id=target.planet_id,
                reason=(
                    f"no freighter for #{target.planet_id}; build the "
                    f"smallest hull with {needed} kt hold"
                ),
                role="transport" if target.developing else "colonizer",
            ),
        )
    return [], [], None


# ---------------------------------------------------------------------------
# E10 step 3: logistics routes, persisted between turns
# ---------------------------------------------------------------------------
@dataclass
class LogisticsRoute:
    """A freighter tied to one colony (bootstrap or developed)."""

    planet_id: int
    home_planet_id: int
    ship_id: int
    assigned_turn: int = 0
    last_turn: int = 0

    def to_json(self) -> dict[str, int]:
        return {
            "home": self.home_planet_id,
            "ship": self.ship_id,
            "since": self.assigned_turn,
            "last": self.last_turn,
        }

    @classmethod
    def from_json(
        cls, planet_id, data
    ) -> "LogisticsRoute | None":
        try:
            return cls(
                planet_id=int(planet_id),
                home_planet_id=int(data["home"]),
                ship_id=int(data["ship"]),
                assigned_turn=int(data.get("since", 0)),
                last_turn=int(data.get("last", 0)),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass
class RouteBook:
    """Freighter <-> colony routes, persisted as a small JSON file.

    The file lives next to the result file (``.mp_player-routes.json``) so a
    client keeps its assignments between turns.  Loading never fails: a
    missing, corrupt or half-written file is treated as an empty book, and
    an unreadable primary file falls back to the ``.bak`` copy saved before
    the last write.  Saving is atomic (write ``.tmp``, then rename).
    """

    routes: dict[int, LogisticsRoute] = field(default_factory=dict)
    turn: int = 0
    path: Path | None = None

    def route_for(self, planet_id: int) -> LogisticsRoute | None:
        return self.routes.get(planet_id)

    def ship_ids(self) -> set[int]:
        return {route.ship_id for route in self.routes.values()}

    def planet_ids(self) -> set[int]:
        return set(self.routes)

    def assign(
        self,
        planet_id: int,
        home_planet_id: int,
        ship_id: int,
        turn: int,
    ) -> LogisticsRoute:
        route = LogisticsRoute(
            planet_id=planet_id,
            home_planet_id=home_planet_id,
            ship_id=ship_id,
            assigned_turn=turn,
            last_turn=turn,
        )
        self.routes[planet_id] = route
        return route

    def prune(
        self, world: World, developed: set[int] | None = None
    ) -> None:
        """Drop routes whose colony or freighter is gone (or regressed)."""
        keep: dict[int, LogisticsRoute] = {}
        for planet_id, route in self.routes.items():
            planet = world.planet(planet_id)
            ship = world.ships.get(route.ship_id)
            if planet is None or planet.owner != world.player:
                continue
            if ship is None or ship.owner != world.player:
                continue
            if developed is not None and planet_id not in developed:
                continue
            keep[planet_id] = route
        self.routes = keep

    def to_json(self) -> dict:
        return {
            "version": ROUTE_STATE_VERSION,
            "turn": self.turn,
            "routes": {
                str(planet_id): route.to_json()
                for planet_id, route in sorted(self.routes.items())
            },
        }

    @classmethod
    def from_json(
        cls, data, *, path: Path | None = None
    ) -> "RouteBook":
        if not isinstance(data, dict):
            return cls(path=path)
        routes: dict[int, LogisticsRoute] = {}
        raw = data.get("routes")
        if isinstance(raw, dict):
            for key, item in raw.items():
                if not isinstance(item, dict):
                    continue
                route = LogisticsRoute.from_json(key, item)
                if (
                    route is not None
                    and route.planet_id > 0
                    and route.ship_id > 0
                ):
                    routes[route.planet_id] = route
        try:
            turn = int(data.get("turn", 0))
        except (TypeError, ValueError):
            turn = 0
        return cls(routes=routes, turn=turn, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "RouteBook":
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


def route_state_path(
    world: World, settings: ExpansionSettings | None = None
) -> Path | None:
    """Where the route book of *world* lives (next to the result file).

    The player number is part of the name so several races sharing one game
    directory (the test sandboxes do) never overwrite each other's routes:
    ``.mp_player-routes.json`` becomes ``.mp_player-routes-3.json`` for
    player 3.
    """
    if world.rst.path is None:
        return None
    settings = settings or ExpansionSettings()
    name = settings.route_state_name
    if name.endswith(".json"):
        name = f"{name[:-5]}-{world.player}.json"
    return Path(world.rst.path).parent / name


def plan_logistics(
    world: World,
    book: RouteBook,
    settings: ExpansionSettings,
    *,
    hull_cargo: Callable[[int], int],
    reserved: Sequence[int] = (),
    turn: int | None = None,
    profile: hull_roles.HullProfile | None = None,
) -> tuple[list[LogisticsRoute], list[CargoMission], list[RecallOrder]]:
    """Keep freighters on regular home <-> colony runs (E10, wave 2).

    Existing assignments are honoured first: a lost colony or freighter
    frees its route.  New routes go to colonies that are not developed yet
    (the wave-2 bootstrap: 100 factories/100 mines) before developed ones,
    so a freighter is never stuck topping up a productive colony while an
    empty one waits.  Only colonies inside the two-turn warp-9 radius are
    served: a freighter on one tank cannot reach further.  Every turn a
    route ship at home is loaded with the package its colony still needs
    (colonists, supplies, money), and a route ship at the colony is sent
    home to reload -- the loop.
    """
    turn = world.turn if turn is None else turn
    home = _home_planet(world)
    if home is None:
        book.prune(world)
        return [], [], []
    home_position = home.position or world.map.planet_position(home.id)
    income_limit = world_income_limit(world)
    developed = {
        planet.id
        for planet in world.owned_planets
        if planet.id != home.id
        and phase_developed(planet, settings, income_limit=income_limit)
    }
    bootstrap: dict[int, tuple[int, int, int]] = {}
    for planet in world.owned_planets:
        if planet.id == home.id or planet.id in developed:
            continue
        need = bootstrap_need(planet, settings)
        if any(need):
            bootstrap[planet.id] = need
    book.prune(world, developed | set(bootstrap))
    for route in book.routes.values():
        route.last_turn = turn

    def position_of(planet_id: int) -> tuple[int, int] | None:
        planet = world.planet(planet_id)
        if planet is None:
            return None
        return planet.position or world.map.planet_position(planet.id)

    def reachable(planet_id: int) -> bool:
        position = position_of(planet_id)
        if position is None or home_position is None:
            return False
        return world.map.distance(home_position, position) <= settings.radius

    kept = set(reserved) | book.ship_ids()

    def assign(planet_id: int) -> bool:
        position = position_of(planet_id)
        ships = [
            ship
            for ship in world.owned_ships
            if hull_cargo(ship.hull) > 0
            and ship.id not in kept
            and ship.position in (home_position, position)
        ]
        if not ships or position is None:
            return False
        ships.sort(
            key=lambda ship: (
                world.map.distance(ship.position, position),
                -_hull_role_score(profile, ship.hull, "transport"),
                -hull_cargo(ship.hull),
                ship.id,
            )
        )
        book.assign(planet_id, home.id, ships[0].id, turn)
        kept.add(ships[0].id)
        return True

    # Wave-2 priority: the emptiest colonies first.  No idle freighter is an
    # argument for taking one from a developed route only when it idles at
    # home with an empty hold -- a productive colony can wait a turn, an
    # empty one cannot (no credit hoarding while colonies are empty).
    def bootstrap_key(planet_id: int) -> tuple:
        planet = world.planet(planet_id)
        position = position_of(planet_id)
        distance = (
            world.map.distance(home_position, position)
            if home_position is not None and position is not None
            else 0.0
        )
        phase = early_phase(settings)
        if planet is not None and phase == EARLY_PHASE_3:
            # Weak worlds: develop nearest-first (no idle trips).
            return (
                distance,
                planet.factories + planet.mines,
                -colony_value(planet),
                planet_id,
            )
        if planet is not None and phase == EARLY_PHASE_2:
            # Good natives first, then the best sustainable tax.
            choice = best_tax_with_happy_floor(planet)
            return (
                0 if planet.natives > 0 else 1,
                -choice.income,
                distance,
                planet_id,
            )
        return (
            planet.factories + planet.mines if planet is not None else 0,
            -colony_value(planet) if planet is not None else 0.0,
            distance,
            planet_id,
        )

    order = sorted(bootstrap, key=bootstrap_key)
    for planet_id in order:
        if len(book.routes) >= settings.max_routes:
            break
        if planet_id in book.routes or not reachable(planet_id):
            continue
        if assign(planet_id):
            continue
        donor = None
        for route in sorted(
            book.routes.values(), key=lambda item: item.planet_id
        ):
            if route.planet_id not in developed or route.ship_id in reserved:
                continue
            ship = world.ships.get(route.ship_id)
            if (
                ship is not None
                and ship.position == home_position
                and _ship_cargo_used(ship) == 0
            ):
                donor = route
                break
        if donor is None:
            continue
        del book.routes[donor.planet_id]
        kept.discard(donor.ship_id)
        assign(planet_id)

    for planet_id in sorted(developed - book.planet_ids()):
        if len(book.routes) >= settings.max_routes:
            break
        if not reachable(planet_id):
            continue
        assign(planet_id)

    missions: list[CargoMission] = []
    recalls: list[RecallOrder] = []
    used_ships: set[int] = set()
    for route in sorted(book.routes.values(), key=lambda item: item.planet_id):
        if route.ship_id in used_ships:
            continue
        ship = world.ships.get(route.ship_id)
        planet = world.planet(route.planet_id)
        base = world.planet(route.home_planet_id)
        if ship is None or planet is None or base is None:
            continue
        if ship.owner != world.player or planet.owner != world.player:
            continue
        planet_position = planet.position or world.map.planet_position(
            planet.id
        )
        base_position = base.position or world.map.planet_position(base.id)
        if planet_position is None or base_position is None:
            continue
        record = ship.ship
        free = hull_cargo(ship.hull) - _ship_cargo_used(ship)
        if ship.position == base_position:
            if free < settings.min_freighter_cargo:
                continue
            if route.planet_id in bootstrap:
                package = bootstrap_package(
                    planet,
                    settings,
                    ship_cargo=free,
                    colonists_available=max(
                        0, base.colonists - settings.home_colonist_reserve
                    ),
                    supplies_available=max(
                        0, base.supplies - settings.home_supply_reserve
                    ),
                    credits_available=max(
                        0, base.credits - settings.home_credit_reserve
                    ),
                )
                if package.empty:
                    continue
                colonists = package.colonists
                supplies = package.supplies
                credits = package.credits
                reason = (
                    f"bootstrap run to colony #{planet.id} "
                    f"({package.reason})"
                )
            else:
                supplies = min(
                    free,
                    settings.logistics_supplies,
                    max(0, base.supplies - settings.home_supply_reserve),
                )
                colonist_need, _supply_need = development_need(
                    planet, settings
                )
                # A developed native credit colony keeps receiving colonists
                # until its native tax income saturates: the bootstrap 100 is
                # not the end of the run.
                colonist_need = max(
                    colonist_need,
                    native_tax_colonist_need(
                        planet, income_limit=income_limit
                    ),
                )
                colonists = min(
                    max(0, free - supplies),
                    colonist_need,
                    max(0, base.colonists - settings.home_colonist_reserve),
                )
                credits = 0
                if planet.natives == 0:
                    credits = min(
                        settings.develop_credits,
                        max(0, base.credits - settings.home_credit_reserve),
                    )
                if supplies <= 0 and colonists <= 0:
                    continue
                reason = (
                    f"logistics run to developed colony #{planet.id}: "
                    f"{colonists} colonists, {supplies} supplies, "
                    f"{credits} mc"
                )
            used_ships.add(ship.id)
            missions.append(
                CargoMission(
                    ship_id=ship.id,
                    home_planet_id=base.id,
                    target_planet_id=planet.id,
                    waypoint=planet_position,
                    colonists=record.col + colonists,
                    supplies=record.eleS + supplies,
                    credits=record.cash + credits,
                    develop=True,
                    logistics=True,
                    reason=reason,
                )
            )
        elif ship.position == planet_position:
            if _ship_cargo_used(ship) > 0 or record.cash > 0:
                # Still loaded: the colony unload runs this turn, the
                # return leg starts on the next one (one job per ship).
                continue
            distance = world.map.distance(planet_position, base_position)
            warp = warp_for_distance(distance)
            used_ships.add(ship.id)
            # A bootstrap colony keeps the money it still needs for its
            # first factories and mines; only a true surplus goes home.
            credit_reserve = (
                HAUL_CREDIT_RESERVE
                if route.planet_id in developed
                else max(HAUL_CREDIT_RESERVE, settings.develop_credits)
            )
            load, planet_load = _hauler_load(
                planet, ship, hull_cargo, credit_reserve=credit_reserve
            )
            hauled = ", ".join(
                f"{amount} kt"
                for amount in (
                    load.get(SHIP_CARGO_D),
                    load.get(SHIP_CARGO_T),
                    load.get(SHIP_CARGO_M),
                )
                if amount
            )
            recalls.append(
                RecallOrder(
                    ship_id=ship.id,
                    home_planet_id=base.id,
                    waypoint=base_position,
                    distance=distance,
                    warp=warp,
                    turns=turns_at_warp(distance, warp),
                    load_planet_id=planet.id,
                    load=load,
                    planet_load=planet_load,
                    reason=(
                        f"logistics: freighter #{ship.id} returns to "
                        f"#{base.id} for the next run"
                        + (f" hauling {hauled} minerals" if hauled else "")
                    ),
                )
            )
    return (
        sorted(book.routes.values(), key=lambda item: item.planet_id),
        missions,
        recalls,
    )


# ---------------------------------------------------------------------------
# Full plan
# ---------------------------------------------------------------------------
def plan_expansion(
    world: World,
    economy=None,
    settings: ExpansionSettings | None = None,
    *,
    scouts: Sequence[int] = (),
    hull_cargo: Callable[[int], int] | None = None,
    reserved: Sequence[int] = (),
    state_path: str | Path | None = None,
    profile: hull_roles.HullProfile | None = None,
) -> ExpansionPlan:
    """Plan scouting, the next colonisation/development run and logistics.

    *scouts* are the ship ids the caller is willing to use for exploration
    (fast, cheap hulls first).  *hull_cargo* maps a hull id to its cargo hold;
    without it no freighter can be selected (the routes and targets are
    still planned).  *state_path* overrides where the route book is read
    from; by default it is ``.mp_player-routes-<player>.json`` next to the
    result file (no persistence when the RST has no path).  The caller saves
    the returned :attr:`ExpansionPlan.route_book` after planning.

    *profile* is the hull-role profile of the ship list; the military
    planner loads it once and passes it in.  Without one the planner keeps
    the plain cargo rules (a game without ``.DAT`` files plans as before).
    """
    settings = settings or ExpansionSettings()
    cargo = hull_cargo or (lambda hull: 0)
    if state_path is None:
        state_path = route_state_path(world, settings)
    book = RouteBook.load(state_path)
    book.turn = world.turn
    routes = plan_coverage(world, scouts, settings)
    targets = rank_targets(world, settings)
    # The wave-2 loop has priority over one-off runs: a colony whose route is
    # already assigned gets its package every turn, and the remaining
    # freighters then claim new worlds.  Without this the single freighter
    # was always sent on a one-off mission and no route was ever created.
    logistics, logistics_missions, logistics_recalls = plan_logistics(
        world,
        book,
        settings,
        hull_cargo=cargo,
        reserved=tuple(reserved),
        profile=profile,
    )
    used = {mission.ship_id for mission in logistics_missions}
    used |= {recall.ship_id for recall in logistics_recalls}
    routed = {route.planet_id for route in logistics}
    cargo_targets = [
        target for target in targets if target.planet_id not in routed
    ]
    missions, recalls, freighter = plan_cargo(
        world,
        cargo_targets,
        settings,
        hull_cargo=cargo,
        reserved=tuple(reserved)
        + tuple(sorted(book.ship_ids()))
        + tuple(sorted(used)),
        profile=profile,
    )
    return ExpansionPlan(
        routes=routes,
        targets=targets,
        missions=logistics_missions + missions,
        recalls=logistics_recalls + recalls,
        freighter=freighter,
        logistics=logistics,
        route_book=book,
        state_path=state_path,
    )


class CargoLoad(tuple):
    """Cargo load tuple: (colonists, supplies, credits)."""

    def __new__(cls, colonists, supplies, credits):
        obj = super().__new__(
            cls, (int(colonists), int(supplies), int(credits))
        )
        obj.colonists = obj[0]
        obj.supplies = obj[1]
        obj.credits = obj[2]
        return obj


def phase2_required_colonists(
    planet: WorldPlanet, settings: ExpansionSettings | None = None
) -> int:
    """Colonists still missing to run 100 factories / 50 mines on *planet*.

    The target is ``min(max(PHASE2_FACTORIES, PHASE2_MINES),
    colonist_capacity)`` (100 on a temperate world), so a fresh planet needs
    100 colonists and one that already carries 40 needs 60.  Never negative:
    a colony at or above the target needs none.
    """
    settings = settings or ExpansionSettings()
    wanted = max(PHASE2_FACTORIES, PHASE2_MINES)
    wanted = max(
        settings.develop_colonists_min,
        min(settings.develop_colonists_max, wanted),
    )
    target = min(wanted, max(0, planet.colonist_capacity))
    return max(0, target - planet.colonists)


def phase2_cargo_load(
    required_colonists: int, hold: int
) -> CargoLoad:
    """Phase-2 cargo rule (never loads credits, never more than *hold*).

    * need <= 100 colonists: 100 supplies + 100 colonists (a growing colony);
    * need > 75 % of the hold: 25 % supplies + 75 % colonists;
    * otherwise the needed colonists and supplies for the rest of the hold.

    The 100/100 load is capped by a small hold (colonists first, supplies
    with what is left), so a 70 kt freighter never gets 200 kt of orders.
    """
    required = max(0, int(required_colonists))
    hold = max(0, int(hold))
    if hold <= 0:
        return CargoLoad(0, 0, 0)
    if required <= 100:
        colonists = min(100, hold)
        supplies = min(100, hold - colonists)
        return CargoLoad(colonists, supplies, 0)
    if required > (hold * 3) // 4:
        colonists = (hold * 3) // 4
        supplies = hold - colonists
        return CargoLoad(colonists, supplies, 0)
    colonists = min(required, hold)
    supplies = max(0, hold - colonists)
    return CargoLoad(colonists, supplies, 0)


# Aliases for the phase-2 cargo rule.
phase2_cargo = phase2_cargo_load
phase2_load = phase2_cargo_load
cargo_load_phase2 = phase2_cargo_load
early_colonist_cargo = phase2_cargo_load


def phase2_select_target(
    candidates: Sequence, *, income_limit: int | None = None
) -> object | None:
    """Pick the best native credit centre (expected native tax first)."""
    if not candidates:
        return None
    ranked = sorted(
        candidates,
        key=lambda p: (
            -native_tax_income_potential(p, limit=income_limit),
            -int(getattr(p, "natives", 0) or 0),
            -best_tax_with_happy_floor(
                p, happy_floor=-5.0, income_limit=income_limit
            ).income,
            int(getattr(p, "id", getattr(p, "planet_id", 0)) or 0),
        ),
    )
    return ranked[0]


def phase2_targets(world: World, *, radius: float = TWO_TURN_RADIUS) -> list:
    """Planets within two turns (radius) that are phase-2 targets."""
    home = _home_planet(world)
    home_position = None
    if home is not None:
        home_position = home.position or world.map.planet_position(home.id)
    result = []
    for planet in world.planets.values():
        position = planet.position or world.map.planet_position(planet.id)
        if home_position is not None and position is not None:
            distance = world.map.distance(home_position, position)
            if distance > radius:
                continue
        if getattr(planet, "owner", 0) not in (0, world.player):
            continue
        result.append(planet)
    return result


def phase2_development_package(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    **kwargs,
) -> DevelopmentPackage:
    """Development package for phase 2 (100 factories, then 50 mines)."""
    settings = settings or ExpansionSettings()
    hold = max(0, int(kwargs.get("ship_cargo", 1000)))
    colonists_available = int(kwargs.get("colonists_available", 10**9))
    supplies_available = int(kwargs.get("supplies_available", 10**9))
    # The structural need (100 factories, then 50/100 mines) and the native
    # tax saturation target are served by the same run: a rich native world
    # keeps receiving colonist batches instead of stopping at the first 100.
    required = max(
        phase2_required_colonists(planet, settings),
        native_tax_colonist_need(planet),
    )
    colonists, supplies, _credits = phase2_cargo_load(required, hold)
    if required <= 0:
        # Nothing is missing: do not keep pouring colonists into a
        # saturated native colony through the "need <= 100" rule.
        colonists = 0
    room = max(0, planet.colonist_capacity - planet.colonists)
    colonists = min(colonists, room, max(0, colonists_available))
    supplies = min(
        supplies, max(0, hold - colonists), max(0, supplies_available)
    )
    mines = PHASE2_MINES_AFTER_MERLIN if settings.merlin else PHASE2_MINES
    return DevelopmentPackage(
        colonists=colonists,
        supplies=supplies,
        credits=0,
        factories_goal=PHASE2_FACTORIES,
        mines_goal=mines,
        grade=resource_grade(planet, settings),
        reason=(
            f"phase2: {PHASE2_FACTORIES} factories / {mines} mines -> "
            f"{colonists} colonists, {supplies} supplies"
        ),
    )


def phase3_cargo_load() -> CargoLoad:
    """Phase-3 cargo rule: 100 supplies + 100 colonists + 700 credits."""
    return CargoLoad(PHASE3_COLONISTS, PHASE3_SUPPLIES, PHASE3_CREDITS)


# Aliases.
phase3_cargo = phase3_cargo_load
phase3_load = phase3_cargo_load
cargo_load_phase3 = phase3_cargo_load


def phase3_nearest_first(items, *, home_position=None) -> list:
    """Sort weak planets/items nearest-first."""
    indexed = list(enumerate(items))

    def distance_of(item):
        pos = None
        if hasattr(item, "position"):
            pos = item.position
        elif isinstance(item, tuple) and len(item) >= 2:
            pos = item[1]
        if home_position is not None and pos is not None:
            try:
                return world_distance(home_position, pos)
            except Exception:
                pass
        # fallback: try World.map? not available; use euclidean
        if home_position is not None and pos is not None:
            try:
                dx = home_position[0] - pos[0]
                dy = home_position[1] - pos[1]
                return (dx * dx + dy * dy) ** 0.5
            except Exception:
                pass
        return 0

    def key(pair):
        idx, item = pair
        d = distance_of(item)
        ident = getattr(item, "id", None)
        if ident is None and hasattr(item, "planet_id"):
            ident = item.planet_id
        if ident is None:
            ident = idx
        return (d, ident, idx)

    return [item for _, item in sorted(indexed, key=key)]


def order_weak_planets(items, *, home_position=None) -> list:
    return phase3_nearest_first(items, home_position=home_position)


weak_planets_nearest_first = phase3_nearest_first
phase3_development_order = phase3_nearest_first
phase3_planet_order = phase3_nearest_first


def early_phase(settings: ExpansionSettings | None = None) -> int:
    """Early-colonisation phase of *settings* (0 when legacy/unknown)."""
    phase = int(getattr(settings or ExpansionSettings(), "early_phase", 0) or 0)
    if phase in (EARLY_PHASE_2, EARLY_PHASE_3):
        return phase
    return EARLY_PHASE_LEGACY


def early_colonisation_package(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    *,
    ship_cargo: int = 1000,
    colonists_available: int = 10**9,
    supplies_available: int = 10**9,
    credits_available: int = 10**9,
) -> DevelopmentPackage:
    """Cargo of an early-colonisation run under :attr:`early_phase`.

    Phase 2 (pre-Merlin, good natives): 100 factories then 50 mines (100
    after Merlin); the cargo is :func:`phase2_cargo_load` -- 25 % supplies +
    75 % colonists when the colony needs more than 75 % of the hold, 100/100
    when it needs at most 100 colonists -- and never credits.
    Phase 3 (post-Merlin, weak/empty worlds): 100 supplies + 100 colonists
    + 700 credits for 100 factories and 100 mines.  A legacy phase keeps the
    classic :func:`bootstrap_package` values.
    """
    settings = settings or ExpansionSettings()
    phase = early_phase(settings)
    hold = max(0, ship_cargo)
    if phase == EARLY_PHASE_2:
        return phase2_development_package(
            planet,
            settings,
            ship_cargo=hold,
            colonists_available=colonists_available,
            supplies_available=supplies_available,
        )
    if phase == EARLY_PHASE_3:
        colonists = min(PHASE3_COLONISTS, hold, max(0, colonists_available))
        supplies = min(
            PHASE3_SUPPLIES,
            max(0, hold - colonists),
            max(0, supplies_available),
        )
        # A native credit world keeps getting colonist batches up to its
        # native tax saturation point, using the rest of the hold after the
        # classic 100 supplies.  Phase 3 may still carry credits.
        native_need = native_tax_colonist_need(planet)
        if native_need > colonists:
            extra = min(
                native_need - colonists,
                max(0, hold - colonists - supplies),
                max(0, colonists_available - colonists),
            )
            colonists += extra
        credits = min(PHASE3_CREDITS, max(0, credits_available))
        return DevelopmentPackage(
            colonists=colonists,
            supplies=supplies,
            credits=credits,
            factories_goal=PHASE3_FACTORIES,
            mines_goal=PHASE3_MINES,
            grade=resource_grade(planet, settings),
            reason=(
                f"phase3: {PHASE3_FACTORIES} factories / {PHASE3_MINES} "
                f"mines -> {colonists} colonists, {supplies} supplies, "
                f"{credits} mc"
            ),
        )
    return bootstrap_package(
        planet,
        settings,
        ship_cargo=hold,
        colonists_available=colonists_available,
        supplies_available=supplies_available,
        credits_available=credits_available,
    )


def phase_developed(
    planet: WorldPlanet,
    settings: ExpansionSettings | None = None,
    *,
    income_limit: int | None = None,
) -> bool:
    """Developed criterion of the early phase (50-mine phase 2 included).

    Phase 2 counts 100 factories + 50 mines (100 after Merlin) with a
    non-negative happiness, so a good native world leaves the bootstrap loop
    and starts producing money earlier than the 100/100 criterion.
    Otherwise :func:`is_developed` decides.
    """
    settings = settings or ExpansionSettings()
    if early_phase(settings) != EARLY_PHASE_2:
        return is_developed(planet, settings, income_limit=income_limit)
    mines = PHASE2_MINES_AFTER_MERLIN if settings.merlin else PHASE2_MINES
    if planet.factories < PHASE2_FACTORIES or planet.mines < mines:
        return False
    colonist, native = tax_rates(planet, income_limit=income_limit)
    if planet.colonists > 0 and colonist_happiness_delta(planet, colonist) < 0:
        return False
    if (
        planet.natives > 0
        and planet.species != 5
        and native_happiness_delta(planet, native) < 0
    ):
        return False
    return True


def world_distance(a, b):
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    return (dx * dx + dy * dy) ** 0.5


__all__ = [
    "BOVINOID_SPECIES",
    "BOOTSTRAP_CREDITS",
    "BOOTSTRAP_FACTORIES",
    "BOOTSTRAP_MINES",
    "BOOTSTRAP_SUPPLIES",
    "COLONY_CREDIT",
    "COLONY_RESOURCE",
    "CargoMission",
    "DEVELOPED_FACTORIES",
    "DEVELOPED_MINES",
    "DevelopmentPackage",
    "ExpansionPlan",
    "ExpansionSettings",
    "ExpansionTarget",
    "FreighterNeed",
    "LIGHT_SCOUT_MASS",
    "LogisticsRoute",
    "MAX_WARP",
    "MIN_MOVING_WARP",
    "NATIVE_VALUE",
    "ROUTE_STATE_NAME",
    "RecallOrder",
    "RouteBook",
    "RouteLeg",
    "SHIP_CARGO_COLONISTS",
    "SHIP_CARGO_CREDITS",
    "SHIP_CARGO_D",
    "SHIP_CARGO_FUEL",
    "SHIP_CARGO_M",
    "SHIP_CARGO_SUPPLIES",
    "SHIP_CARGO_T",
    "LOGISTICS_ENGINE_TECH",
    "LOGISTICS_CARGO",
    "ROLE_ENGINE_TECH",
    "SCOUT_ENGINE",
    "SCOUT_ENGINE_TECH",
    "ScoutRoute",
    "TWO_TURN_RADIUS",
    "bootstrap_need",
    "bootstrap_package",
    "choose_engine",
    "choose_freighter_hull",
    "colonist_goal",
    "colonist_happiness_delta",
    "colony_role",
    "colony_value",
    "coverage_targets",
    "development_need",
    "development_package",
    "dominant_engine_role",
    "home_center",
    "home_positions",
    "is_developed",
    "known_planet_positions",
    "mines_goal",
    "native_happiness_delta",
    "native_tax_colonist_need",
    "native_tax_colonist_target",
    "native_tax_income_potential",
    "planet_target_score",
    "plan_cargo",
    "plan_coverage",
    "plan_expansion",
    "plan_logistics",
    "rank_targets",
    "resource_grade",
    "route_state_path",
    "tax_potential",
    "tax_rates",
    "turns_at_warp",
    "warp_for_distance",
    "MIN_TAXABLE_COLONISTS",
    "COLONIST_TAX_THRESHOLD",
    "EARLY_COLONIST_TAX_THRESHOLD",
    "ONE_MILLION_COLONISTS",
    "CTAX_ZERO_THRESHOLD",
    "PHASE2_FACTORIES",
    "PHASE2_MINES",
    "PHASE2_MINES_AFTER_MERLIN",
    "PHASE2_DEVELOPED_FACTORIES",
    "PHASE2_DEVELOPED_MINES",
    "PHASE3_FACTORIES",
    "PHASE3_MINES",
    "PHASE3_SUPPLIES",
    "PHASE3_COLONISTS",
    "PHASE3_CREDITS",
    "PHASE3_NO_IDLE_RETURN",
    "TaxChoice",
    "CargoLoad",
    "colonist_tax_allowed",
    "early_colonist_phase",
    "colonist_tax_is_zero",
    "is_very_good_tax_planet",
    "is_good_tax_planet",
    "very_good_tax_planet",
    "is_very_good_planet",
    "good_tax_planet",
    "best_tax_with_happy_floor",
    "best_tax_with_floor",
    "max_tax_with_happy_floor",
    "sustainable_tax",
    "best_tax_floor",
    "phase2_required_colonists",
    "phase2_cargo_load",
    "phase2_cargo",
    "phase2_load",
    "cargo_load_phase2",
    "early_colonist_cargo",
    "phase2_select_target",
    "phase2_targets",
    "phase2_development_package",
    "phase3_cargo_load",
    "phase3_cargo",
    "phase3_load",
    "cargo_load_phase3",
    "phase3_nearest_first",
    "order_weak_planets",
    "weak_planets_nearest_first",
    "phase3_development_order",
    "phase3_planet_order",
    "ENGINE_ROLE_PHASE",
    "ENGINE_REQUIRED_WARP",
    "ENGINE_POLICY_ROLES",
    "engine_fuel_table",
    "EARLY_PHASE_LEGACY",
    "EARLY_PHASE_2",
    "EARLY_PHASE_3",
    "early_phase",
    "early_colonisation_package",
    "phase_developed",
]
