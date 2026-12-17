"""Economic planning for a VGA Planets client bot.

The planner works on :class:`vgap_bot.world.World` and produces an
:class:`EconomyPlan`: per-planet production and tax orders, starbase orders,
supply/demand lists for freighter logistics and a ranked list of
colonisation targets.

The heuristics are adapted from the classic host-side bots (VPC
``PlanetEcon``/``PCheck``) and Romulus (``PLANETS.PAS``/``BASES.PAS``),
restricted to what a client may legally do through a TRN file: the bot
never edits host data, it only sets planet fields, tax rates, base orders
and ship cargo transfers.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import hull_roles
from .world import World, WorldPlanet

#: Native species bonuses, adapted from VPC's ``PCheck``.
_NATIVE_BONUS = {
    1: 200,   # humanoid: tech 10 hull
    2: 900,   # bovinoid: supplies
    3: 200,   # reptilian: double mining
    4: 100,   # avian: happiness
    5: -300,  # amorphous: eats colonists
    6: 300,   # insectoid: double taxes
    7: 200,   # amphibious: tech 10 beams
    8: 200,   # ghipsoldal: tech 10 engines
    9: 200,   # silicoid: tech 10 torpedoes
}

#: Tax margin handed to :func:`_desired_tax`: happiness change we aim for.
_TAX_MARGIN = {"growth": 2.0, "balanced": 0.0, "max": -1.0}

#: Happiness above which the ``max`` policy may aim at a negative margin.
TAX_MARGIN_MAX_HAPPINESS = 60

#: PHost ``HissEffectRate``: happiness one Hissssss ship adds per turn, and
#: the special mission number (9).  The bonus applies to colonists and
#: natives alike and is counted before taxation.
HISS_EFFECT_RATE = 5
HISS_MISSION = 9

#: Happiness can never exceed 100 (PHost), and below 30 no tax is collected.
#: A planet under hissers keeps at least this much happiness so its tax is
#: never wiped out by the tax rate the hissers allowed.
_HISS_HAPPINESS_FLOOR = 40

#: PHost default of ``MaxPlanetaryIncome``: the most credits one planet can
#: make in a turn from colonist and native taxes together (PHost 4.x
#: ``config.html``).  A game may override it in its own ``pconfig.src``.
#: G1 does not set the key (host.log: "default value used:
#: 'MaxPlanetaryIncome = 5000'"), so 5000 is its effective limit.  The 8000
#: in ``assets/phost/pconfig.src`` is the PLIST 3.2 ship-list setting, not
#: the game's configuration.
DEFAULT_MAX_PLANETARY_INCOME = 5000

#: Name of the PHost configuration file in a game directory.
PCONFIG_NAME = "pconfig.src"

#: Build costs (supplies, credits) per unit, as charged by PHost.
FACTORY_COST = (1, 3)
MINE_COST = (1, 4)
DEFENSE_COST = (1, 10)
#: Wave-2 bootstrap: the first structures a colony builds before any
#: further growth (see ``expansion.bootstrap_need``).
BOOTSTRAP_FACTORIES = 100
BOOTSTRAP_MINES = 100
#: Starbase defence costs (credits, duranium) per point.
BASE_DEFENSE_COST = (10, 1)
#: A new starbase costs credits and mined minerals.
BASE_COST_CREDITS = 900
BASE_COST_MINERALS = {"T": 402, "D": 120, "M": 340}

#: Cargo command codes used when paying for construction.
CARGO_T = 0x1A
CARGO_D = 0x1B
CARGO_M = 0x1C
CARGO_SUPPLIES = 0x1E
CARGO_CREDITS = 0x1F

#: Smallest colonist population that pays tax, in clans.  The RST stores
#: clans and one clan is 100 colonists (FORMULAS.DOC: "Colonist_clans is
#: the clan count (e.g. 32), Colonists is the people count (e.g. 3200)"),
#: so one million colonists is 10,000 clans.  Below it the tax stays at 0:
#: an untaxed colony grows fastest, and a small population pays almost
#: nothing anyway (user rule).
MIN_TAXABLE_COLONIST_CLANS = 10_000


def _extend_unique(values: list[str], *items: str) -> None:
    """Append *items* to *values* without duplicates."""
    for item in items:
        if item not in values:
            values.append(item)


# ---------------------------------------------------------------------------
# Settings and plan objects
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class EconomySettings:
    """Knobs of the economy planner.

    The defaults are a conservative, growth-oriented baseline: keep
    happiness positive, build factories before mines before defences and
    only spend money on starbases when there is a healthy reserve.
    """

    tax_policy: str = "growth"          # growth | balanced | max
    max_tax_step: int = 3              # never raise a tax by more than this
    defense_value_threshold: float = 300.0
    base_min_value: float = 500.0
    base_reserve: int = 1200            # credits kept before base spending
    max_new_bases: int = 1
    #: Empire credits above which a second production centre is worth a
    #: merely decent world: the value bar drops to *surplus_base_min_value*
    #: while fewer than *surplus_base_target* bases exist.  Hoarding six
    #: figures at one base (credit-hoard-single-base) is worse than a second
    #: base on a mid-value planet that can already pay for it.
    surplus_base_credits: int = 20_000
    surplus_base_min_value: float = 250.0
    surplus_base_target: int = 2
    supply_reserve: int = 100
    mineral_reserve: int = 300
    credit_reserve: int = 500
    colony_min_climate: int = 1000
    colony_targets: int = 5
    keep_friendly_code: bool = True
    #: Engine tech a base buys before weapons/torpedoes.  A scout or
    #: colonist hull on the starting drive (engine tech 1) cannot reach its
    #: targets, so expansion stalls (user rule).
    engine_tech_floor: int = 7
    #: Per-planet defense-post mode from object-aware playbook targets
    #: (``defense.dp_mode`` on ``planet:<id>``).  ``"minimum"`` keeps at
    #: least one post, ``"max"`` builds to the planet's defense cap once the
    #: defense phase is reached, ``"breakpoints"`` is obsolete HOST
    #: semantics and is ignored (the PHost override OV-GEN-01 replaces it
    #: with ``max``).  An empty mapping keeps the classic targets.  The
    #: dataclass is frozen, but ``replace`` shares this mapping: callers must
    #: copy it before writing (``playbook_enforce`` does).
    planet_dp_mode: dict[int, str] = field(default_factory=dict)
    #: Factory target from playbook policy (``economy.factory_target``).
    #: ``None`` keeps the classic population cap, ``0`` disables building
    #: new factories (``"none"`` in playbooks), and a positive integer caps
    #: the requested factories at ``min(population cap, factory_target)``.
    #: ``"max"`` maps to ``None`` in enforce.  Existing factories are never
    #: scrapped.
    factory_target: int | None = None
    #: Mine ceiling from playbook policy (``economy.mine_target``).
    #: ``None`` keeps the classic population cap, a non-negative integer
    #: caps the requested mines at ``min(population cap, mine_target)``.
    #: This is a ceiling, not a quota: mines already above it are kept
    #: (nothing is scrapped) and the population cap can still be lower.
    mine_target: int | None = None
    #: Happiness threshold for the ``max`` tax policy
    #: (``economy.happy_target``).  ``max`` uses a negative happiness margin
    #: only when happiness is strictly above this value; at or below it the
    #: margin is neutral (0.0).  Default 60 preserves the classic behavior.
    happy_target: int = TAX_MARGIN_MAX_HAPPINESS
    #: Guard for the colonist tax of *small* colonies, from playbook policy
    #: (``economy.colonist_tax_target``).  It only applies below the classic
    #: one-million-colonist threshold, where the base behaviour is already 0
    #: (``MIN_TAXABLE_COLONIST_CLANS``); on larger colonies it is ignored, so
    #: it can never zero the empire's main tax income.  This mirrors
    #: ``PB-GEN-ECO-003`` (``scope: planet``): a per-planet guard, not a
    #: global revenue lever.  ``None`` (default) changes nothing.
    colonist_tax_target: int | None = None
    #: Upper bound for the native tax rate (``economy.native_tax_target``).
    #: ``None`` preserves the happiness/income policy; an integer 0..100 only
    #: lowers the rate the policy already chose (never raises it).  No natives,
    #: amorphous natives, happiness below 30 and ``MaxPlanetaryIncome`` are
    #: all decided before this cap and stay intact.
    native_tax_target: int | None = None


@dataclass(frozen=True)
class AlchemyGoal:
    """Hard imperative: one alchemy ship by *deadline*.

    Assessed by ``military.alchemy_goal`` from the actual ship list and
    HULLFUNC, then handed to both planners.  The hub base buys hull tech
    first, keeps its minerals and builds no warships while the goal is
    active; the military planner saves for (or stores parts of) the hull.
    """

    hull_id: int
    hull_tech: int
    deadline: int
    hub_planet_id: int
    hub_base_id: int
    htech: int
    turn: int

    @property
    def tech_missing(self) -> bool:
        return self.htech < self.hull_tech

    @property
    def past_deadline(self) -> bool:
        return self.turn > self.deadline


@dataclass
class PlanetPlan:
    """Production and tax orders for one owned planet.

    ``cargo`` maps a TRN command code (``0x1A`` T, ``0x1B`` D, ``0x1C`` M,
    ``0x1E`` supplies, ``0x1F`` credits) to the value that must be written so
    the host can charge for the ordered construction.  PHost flags a turn as
    RED (and ignores it) when a build is not "paid" for this way.
    """

    planet_id: int
    factories: int
    mines: int
    defposts: int
    colonist_tax: int
    native_tax: int
    build_base: bool = False
    friendly_code: bytes | None = None
    value: float = 0.0
    cargo: dict[int, int] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    #: Rule sources for the decision log (see ``decisions.py``).
    reason_refs: list[str] = field(default_factory=list)


@dataclass
class BasePlan:
    """Orders for one owned starbase.

    ``defense`` is ``None`` when the base defence is left alone; ``tech``
    maps a TRN command code (``0x29`` E, ``0x2A`` H, ``0x2B`` W, ``0x36`` T)
    to the requested new level.
    """

    base_id: int
    planet_id: int
    defense: int | None = None
    tech: dict[int, int] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    reason_refs: list[str] = field(default_factory=list)
    #: Tech levels the atomic pass wanted but could not pay: code ->
    #: ``{target, native, cost, budget, reason}`` (explains a missing order).
    tech_blocked: dict[int, dict] = field(default_factory=dict)


@dataclass
class Cargo:
    """A supply or demand entry used by freighter logistics."""

    planet_id: int
    tritanium: int = 0
    duranium: int = 0
    molybdenum: int = 0
    colonists: int = 0
    supplies: int = 0
    credits: int = 0

    @property
    def empty(self) -> bool:
        return not (
            self.tritanium
            or self.duranium
            or self.molybdenum
            or self.colonists
            or self.supplies
            or self.credits
        )


@dataclass
class ColonyTarget:
    """A planet worth colonising, with the score that ranked it."""

    planet_id: int
    score: float
    value: float
    climate_limit: int
    distance: float | None = None


@dataclass
class ShipPlan:
    """A cargo transfer for one ship.

    Only safe transfers are generated: a ship that sits on a planet whose
    position is known unloads its non-fuel cargo there and is told to hold
    position.  Fuel is kept so the ship can still move next turn.
    """

    ship_id: int
    unload_planet: int
    unload: dict[str, int] = field(default_factory=dict)
    hold: bool = True


@dataclass
class EconomyPlan:
    """Everything the economy planner decided for one turn."""

    planets: list[PlanetPlan] = field(default_factory=list)
    bases: list[BasePlan] = field(default_factory=list)
    supply: list[Cargo] = field(default_factory=list)
    demand: list[Cargo] = field(default_factory=list)
    colony_targets: list[ColonyTarget] = field(default_factory=list)
    ships: list[ShipPlan] = field(default_factory=list)
    #: Effective ``MaxPlanetaryIncome`` of the game (pconfig.src or the
    #: PHost default); the military planner reuses it for hisser moves.
    max_planetary_income: int = DEFAULT_MAX_PLANETARY_INCOME
    #: Tax policy the rates were chosen with (``growth``/``balanced``/``max``);
    #: the decision log quotes its margin when a rate is lowered.
    tax_policy: str = "growth"
    #: Mineral stock the economy keeps on every planet
    #: (``EconomySettings.mineral_reserve``); the alchemy pass reads it to
    #: tell a scarce mineral from a surplus one.
    mineral_reserve: int = 300

    def planet(self, planet_id: int) -> PlanetPlan | None:
        for plan in self.planets:
            if plan.planet_id == planet_id:
                return plan
        return None


# ---------------------------------------------------------------------------
# Planet evaluation
# ---------------------------------------------------------------------------
def planet_value(planet: WorldPlanet) -> float:
    """Heuristic value of a planet, adapted from VPC's ``PCheck``.

    Higher is better: mineral stock and reserves, money, supplies, existing
    industry, a good climate, population and useful natives all add up.
    """
    value = 0.0

    # Short-term stock already mined.
    if planet.mined("N") > 500:
        value += 150
    if planet.mined("M") > 500:
        value += 200
    if planet.mined("D") > 500:
        value += 100
    if planet.mined("T") > 500:
        value += 50

    # Medium-term reserves still in the ground.
    if planet.ground("N") > 1000:
        value += 300
    if planet.ground("M") > 1000:
        value += 400
    if planet.ground("T") > 1000:
        value += 100
    if planet.ground("D") > 1000:
        value += 200

    # Man-made value.
    if planet.credits > 2000:
        value += 400
    elif planet.credits > 550:
        value += 50
    if planet.supplies > 2000:
        value += 200
    elif planet.supplies > 100:
        value += 30
    value += 30 * sum(1 for t in (100, 200, 300, 400) if planet.factories > t)
    value += 30 * sum(1 for t in (100, 200, 300) if planet.defposts > t)

    # Climate: temperate worlds are the best colonisation targets.
    temperature = planet.temperature
    if 35 < temperature < 65:
        value += 75
    elif temperature < 15 or temperature > 85:
        value -= 100
    else:
        value -= 25

    # Existing population and natives.
    value += min(500.0, planet.colonists / 20.0)
    if planet.natives > 500:
        # ``Ngov`` is the SPI word of the planet record (see model.py).
        spi = max(1, planet.planet.Ngov)
        weight = max(0.5, planet.natives / 20000.0)
        weight *= max(0.5, (1.2 * spi) / 4.0)
        weight = min(10.0, max(0.5, weight))
        value += _NATIVE_BONUS.get(planet.species, 0) * weight
    return value


# ---------------------------------------------------------------------------
# Taxes
# ---------------------------------------------------------------------------
def tax_margin(policy: str, happiness: int, *, happy_target: int | None = None) -> float:
    """Happiness margin of *policy* for a population at *happiness*.

    Only the ``max`` policy aims below a flat happiness change.  Its -1.0
    margin is accepted only while the population is comfortable
    (happiness > *happy_target*, default 60): a one point drop there cannot
    push the colony below PHost's tax floor, and the decision log states the
    expected loss.  A less happy colony gets the neutral 0.0 margin instead.
    """
    margin = _TAX_MARGIN.get(policy, 0.0)
    threshold = TAX_MARGIN_MAX_HAPPINESS if happy_target is None else happy_target
    if margin < 0 and happiness <= threshold:
        return 0.0
    return margin


def _colonist_delta(planet: WorldPlanet, tax: int) -> float:
    """Expected CHAPPY change (PHost formula without race target temp)."""
    return (
        10
        - math.sqrt(max(0, planet.colonists) / 10000)
        - abs(planet.temperature - 50) / 100
        - (planet.mines + planet.factories) / 300
        - tax * 0.8
    )


def _native_delta(planet: WorldPlanet, tax: int) -> float:
    """Expected NHAPPY change, PHost ``FORMULAS.DOC`` formula.

    ``Trunc(5 + Native_gov_number/2 - Sqrt(Native_clans/10000)
    - (Mines + Factories)/200 - Native_tax*0.85)``, plus 10 for Avian
    natives.  ``Ngov`` is the government number from the planet record
    (0/absent counts as 1, the weakest government).  PHost truncates the
    final value, but this helper returns the raw value: requiring the raw
    change to be ``>= 0`` is stricter than the truncation and guarantees
    that a chosen tax never lowers native happiness.
    """
    government = max(1, planet.planet.Ngov)
    avian = 10 if planet.species == 4 else 0
    return (
        5 + government / 2 + avian
        - math.sqrt(max(0, planet.natives) / 10000)
        - (planet.mines + planet.factories) / 200
        - tax * 0.85
    )


def native_happiness_delta(planet: WorldPlanet, tax: int) -> float:
    """PHost NHAPPY change for *tax* (see :func:`_native_delta`)."""
    return _native_delta(planet, tax)


# ---------------------------------------------------------------------------
# Income prediction and the MaxPlanetaryIncome cap
# ---------------------------------------------------------------------------
def read_max_planetary_income(
    path: str | Path, *, player: int = 0
) -> int | None:
    """``MaxPlanetaryIncome`` from a PHost ``pconfig.src``, or ``None``.

    The file is a list of ``Key = Value`` assignments (``#`` starts a
    comment; values may be arrays such as ``100,200,...``).  For an arrayized
    value the entry of *player* (1-based) is used when given and present,
    otherwise the first entry.  A missing key or unreadable file returns
    ``None`` so the caller can fall back to the PHost default.
    """
    try:
        text = Path(path).read_text(encoding="latin1", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().lower() != "maxplanetaryincome":
            continue
        tokens = [
            part.strip().split()[0]
            for part in value.split(",")
            if part.strip()
        ]
        try:
            values = [max(0, int(token)) for token in tokens]
        except ValueError:
            return None
        if not values:
            return None
        if player and 1 <= player <= len(values):
            return values[player - 1]
        return values[0]
    return None


def max_planetary_income(
    directory: str | Path | None = None, *, player: int = 0
) -> int:
    """Effective planet income cap of a game directory.

    *directory* may be the game directory or its ``pconfig.src``.  The
    game's own configuration wins; without the key (or file) PHost's
    default :data:`DEFAULT_MAX_PLANETARY_INCOME` applies.  *player* selects
    the entry of an arrayized per-player value.
    """
    if directory is not None:
        directory = Path(directory)
        if directory.is_file():
            value = read_max_planetary_income(directory, player=player)
            if value is not None:
                return value
            return DEFAULT_MAX_PLANETARY_INCOME
        try:
            entries = list(directory.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            if entry.is_file() and entry.name.lower() == PCONFIG_NAME:
                value = read_max_planetary_income(entry, player=player)
                if value is not None:
                    return value
    return DEFAULT_MAX_PLANETARY_INCOME


def world_income_limit(world: World) -> int:
    """Income cap of the game *world* was read from (pconfig or default)."""
    path = world.rst.path
    return max_planetary_income(
        path.parent if path is not None else None, player=world.player
    )


#: A fleet is fuel-starved from this size on (a single dry scout on turn 1
#: is not a reason to stop building).
FUEL_SHORTAGE_MIN_SHIPS = 4

#: At least this many dry ships are needed: one stranded hull is normal.
FUEL_SHORTAGE_MIN_DRY = 2

#: One ship in this many dry means the fleet cannot pay for another warship.
#: The third self-play iteration had 113 dry of 489 ships (23 %).
FUEL_SHORTAGE_DRY_SHARE = 5


def fleet_fuel_state(world: World) -> tuple[int, int]:
    """(dry ships, owned ships): the simple fuel audit of the fleet."""
    ships = [entry.ship for entry in world.owned_ships]
    return sum(1 for ship in ships if ship.eleN < 1), len(ships)


def fleet_fuel_scarce(world: World) -> bool:
    """True when too much of the fleet is dry to pay for another warship.

    A simple rule, not a logistics model: with at least
    :data:`FUEL_SHORTAGE_MIN_SHIPS` ships, :data:`FUEL_SHORTAGE_MIN_DRY`
    dry ships and one dry ship in :data:`FUEL_SHORTAGE_DRY_SHARE`, new
    warships would only add to the stranded fleet.  Freighters (tankers,
    colony runs) are still built.
    """
    dry, total = fleet_fuel_state(world)
    return (
        total >= FUEL_SHORTAGE_MIN_SHIPS
        and dry >= FUEL_SHORTAGE_MIN_DRY
        and dry * FUEL_SHORTAGE_DRY_SHARE >= total
    )


def colonist_tax_income(
    planet: WorldPlanet, tax: int, *, tax_rate: int = 100
) -> int:
    """PHost colonist tax in MC.

    ``Round(Round(Colonist_clans * Colonist_tax / 1000) *
    ColonistTaxRate / 100)``; zero below happiness 30.
    """
    if tax <= 0 or planet.colonists <= 0 or planet.happiness < 30:
        return 0
    base = (planet.colonists * tax + 500) // 1000
    return (base * tax_rate + 50) // 100


def native_tax_due(planet: WorldPlanet, tax: int) -> int:
    """PHost ``Natives_due``: natives that can pay *tax*.

    ``Round(Native_clans * Native_gov_number * Native_tax / 5000)``.  The
    native tax income is limited by this value and by the number of
    colonist clans on the planet, because PHost pays
    ``Min(Colonist_clans, Natives_due)``.
    """
    if tax <= 0 or planet.natives <= 0 or planet.species == 5:
        return 0
    government = max(1, planet.planet.Ngov)
    return (planet.natives * government * tax + 2500) // 5000


def native_tax_income(
    planet: WorldPlanet, tax: int, *, tax_rate: int = 100
) -> int:
    """PHost native tax in MC (0 for amorphous or unhappy natives).

    ``Round(Min(Colonist_clans, Natives_due) * IF * NativeTaxRate / 100)``
    with ``Natives_due = Round(Native_clans * Native_gov_number * Native_tax
    / 5000)`` and ``IF = 2`` for insectoids, 1 otherwise.
    """
    if tax <= 0 or planet.natives <= 0 or planet.species == 5:
        return 0
    if planet.native_happiness < 30:
        return 0
    due = native_tax_due(planet, tax)
    insectoid = 2 if planet.species == 6 else 1
    base = min(planet.colonists, due)
    return (base * insectoid * tax_rate + 50) // 100


def planet_tax_income(
    planet: WorldPlanet,
    colonist_tax: int,
    native_tax: int,
    *,
    tax_rate: int = 100,
    limit: int | None = None,
) -> int:
    """Total tax of one planet in MC, capped at *limit* like PHost."""
    total = colonist_tax_income(
        planet, colonist_tax, tax_rate=tax_rate
    ) + native_tax_income(planet, native_tax, tax_rate=tax_rate)
    if limit is not None:
        total = min(total, max(0, limit))
    return total


def _income_cap_tax(tax: int, income_at, limit: int | None) -> int:
    """Lower *tax* to the largest rate whose income stays within *limit*.

    PHost caps a planet's taxes at ``MaxPlanetaryIncome``: tax above that
    point raises no income but keeps lowering happiness (expert rule E8).
    Returning the largest admissible rate also keeps more happiness than
    going all the way to the cap would.  A tax below the cap is never raised
    here -- the happiness policy owns that choice.
    """
    if limit is None:
        return tax
    if limit <= 0:
        return 0
    if tax <= 0:
        return tax
    if income_at(tax) <= limit:
        return tax
    low, high, best = 0, tax, 0
    while low <= high:
        mid = (low + high) // 2
        if income_at(mid) <= limit:
            best = mid
            low = mid + 1
        else:
            high = mid - 1
    return best


def _target_cap(tax: int, target: int | None) -> int:
    """Cap a chosen tax rate at a playbook *target*, never raising it.

    ``None`` keeps the rate unchanged (the default).  A target is an upper
    bound only: the happiness and ``MaxPlanetaryIncome`` policies may still
    choose a lower rate, and a target above their choice changes nothing.
    Values outside 0..100 are clamped defensively; enforce already validates
    the policy value.
    """
    if target is None:
        return tax
    return min(tax, max(0, min(100, target)))


def _happiness_saturated(planet: WorldPlanet) -> bool:
    """True when a hisser's +5 happiness would be wasted.

    Each part of the population counts as saturated only when it exists
    and its happiness is already at PHost's maximum of 100.
    """
    colonist_full = planet.colonists < 50 or planet.happiness >= 100
    native_full = planet.natives < 100 or planet.native_happiness >= 100
    return colonist_full and native_full


def hisser_gain(
    planet: WorldPlanet,
    hissers: int,
    settings: EconomySettings | None = None,
    *,
    limit: int | None = None,
    tax_rate: int = 100,
) -> int:
    """Income one more Hissssss ship adds to *planet* (0 when useless).

    A hisser is only useful while the planet can still gain happiness and
    its income is below the cap: at 100 happiness, or at
    ``MaxPlanetaryIncome``, its +5 happiness buys no extra credits (E9).
    The gradual per-turn tax step is ignored: this is the steady-state
    value of the ship, not this turn's order.
    """
    settings = settings or EconomySettings()
    if _happiness_saturated(planet):
        return 0
    fast = replace(settings, max_tax_step=100)
    c0 = choose_colonist_tax(
        planet, fast, hissers, limit=limit, tax_rate=tax_rate
    )
    n0 = choose_native_tax(
        planet,
        fast,
        hissers,
        limit=limit,
        colonist_tax=c0,
        tax_rate=tax_rate,
    )
    c1 = choose_colonist_tax(
        planet, fast, hissers + 1, limit=limit, tax_rate=tax_rate
    )
    n1 = choose_native_tax(
        planet,
        fast,
        hissers + 1,
        limit=limit,
        colonist_tax=c1,
        tax_rate=tax_rate,
    )
    before = planet_tax_income(planet, c0, n0, limit=limit, tax_rate=tax_rate)
    after = planet_tax_income(planet, c1, n1, limit=limit, tax_rate=tax_rate)
    return max(0, after - before)


def hisser_capacity(
    planet: WorldPlanet,
    hissers: int,
    settings: EconomySettings | None = None,
    *,
    limit: int | None = None,
    max_extra: int = 20,
) -> int:
    """How many more hissers can raise *planet*'s income before saturation."""
    extra = 0
    while (
        extra < max_extra
        and hisser_gain(planet, hissers + extra, settings, limit=limit) > 0
    ):
        extra += 1
    return extra


def _desired_tax(
    current: int,
    base_delta: float,
    slope: float,
    margin: float,
    max_step: int,
) -> int:
    """Largest tax whose predicted happiness change is at least *margin*.

    Increases are gradual (at most *max_step* per turn) while decreases are
    quick, so a wrong estimate can never keep a colony unhappy for long.
    """
    target = int(math.floor((base_delta - margin) / slope))
    target = max(0, min(100, target))
    if target > current:
        return min(target, current + max_step)
    return max(target, current - 10)


def hisser_count(world: World, planet: WorldPlanet) -> int:
    """Number of Hissssss ships with fuel in orbit of *planet*.

    Mission 9 is the Lizard racial Hissssss mission; PHost adds
    ``HissEffectRate`` happiness for every ship on it, but a dry ship does
    nothing, so at least one kt of fuel is required.
    """
    position = planet.position or world.map.planet_position(planet.id)
    if position is None:
        return 0
    count = 0
    for ship in world.owned_ships:
        record = ship.ship
        if record.mission != HISS_MISSION or record.eleN < 1:
            continue
        if ship.position == position:
            count += 1
    return count


def _with_hissers(
    target: int,
    hissers: int,
    *,
    happiness: int,
    base_delta: float,
    slope: float,
) -> int:
    """Raise *target* by ``HISS_EFFECT_RATE`` per hisser and keep it safe.

    Hisss is an economic boost: a planet under hissers must keep producing
    income, never drop to a zero tax just because the base formula is
    pessimistic (expert rule E6).  Happiness is capped at 100 by PHost and
    is raised by the hissers before the tax is subtracted, so the real bonus
    is ``min(5*H, 100 - happiness)``.  The tax is lowered when the naive
    ``+5*H`` target would push happiness below the floor where PHost stops
    collecting taxes.
    """
    if hissers <= 0:
        return target
    target = min(100, target + HISS_EFFECT_RATE * hissers)
    current = max(0, min(100, happiness))
    raised = min(100, current + HISS_EFFECT_RATE * hissers)
    projected = raised + base_delta - slope * target
    if projected < _HISS_HAPPINESS_FLOOR:
        safe = int(
            math.floor(
                (raised + base_delta - _HISS_HAPPINESS_FLOOR) / slope
            )
        )
        target = max(0, min(target, safe))
    return target


def choose_colonist_tax(
    planet: WorldPlanet,
    settings: EconomySettings,
    hissers: int = 0,
    *,
    limit: int | None = None,
    native_tax: int = 0,
    tax_rate: int = 100,
) -> int:
    """Tax rate for the colonists of *planet*.

    *hissers* is the number of fuelled Hissssss ships over the planet; each
    one allows the tax to be five points higher for the same happiness.
    *limit* (``MaxPlanetaryIncome``) lowers the rate to the point where more
    tax would no longer raise the planet's income (E8).

    ``settings.colonist_tax_target`` is a guard for small colonies only:
    it is applied below the one-million-colonist threshold, where the rate
    is already 0, and ignored above it.  ``PB-GEN-ECO-003`` is scoped to a
    planet with ``planet_population < 1000000``; treating its target as a
    global cap would zero the tax on every large colony (A/B 07, R5).
    """
    if planet.colonists < MIN_TAXABLE_COLONIST_CLANS:
        # Below one million colonists (10,000 clans) the colony grows
        # fastest untaxed; the few credits are not worth the happiness.
        # The playbook target may only tighten this guard; it never turns
        # into a tax on a bigger colony.
        return _target_cap(0, settings.colonist_tax_target)
    margin = tax_margin(
        settings.tax_policy, planet.happiness, happy_target=settings.happy_target
    )
    base_delta = _colonist_delta(planet, 0)
    target = _desired_tax(
        planet.planet.Ctax,
        base_delta,
        0.8,
        margin,
        settings.max_tax_step,
    )
    target = _with_hissers(
        target,
        hissers,
        happiness=planet.happiness,
        base_delta=base_delta,
        slope=0.8,
    )
    target = _income_cap_tax(
        target,
        lambda tax: planet_tax_income(
            planet,
            tax,
            native_tax,
            tax_rate=tax_rate,
        ),
        limit,
    )
    # Deliberately no ``_target_cap`` here: ECO-003 is a per-planet guard
    # for small colonies, not a global revenue lever (A/B 07, R5).
    return target


def choose_native_tax(
    planet: WorldPlanet,
    settings: EconomySettings,
    hissers: int = 0,
    *,
    limit: int | None = None,
    colonist_tax: int = 0,
    tax_rate: int = 100,
) -> int:
    """Tax rate for the natives of *planet* (0 if none or amorphous).

    *colonist_tax* is the already chosen colonist rate: both taxes share
    the planet's ``MaxPlanetaryIncome`` cap, so natives are only taxed when
    they add income on top of the colonists (E8).

    The target is the largest rate whose predicted NHAPPY change is at
    least the policy margin.  ``growth`` and ``balanced`` use a margin of
    **0** here (not the +2 colonist-growth margin): a native colony may be
    taxed up to the point where happiness stops falling, which is the user
    rule for rich native worlds.  ``max`` keeps its documented -1 margin
    above ``happy_target``.  Because the target only depends on the current
    structures and native population, it moves monotonically (structures
    grow -> target falls, never bounces back up), so a rate is not raised
    and dropped again on the next turns.
    """
    if planet.natives <= 0 or planet.species == 5:
        return 0
    # Maximum-sustainable native tax needs a happiness budget we can trust:
    # a strong native government (SPI 8/9) or an industrial native credit
    # colony (100+ factories and mines) that has not reached the colonist
    # tax threshold yet.  Young colonies with a weak government keep the
    # classic happiness-margin policy -- the government term is not certain
    # enough there and squeezing them at the maximum rate only costs
    # happiness (the ladder's barely settled native worlds diverge).
    aggressive = planet.planet.Ngov >= 8 or (
        planet.factories >= 100
        and planet.mines >= 100
        and planet.colonists < MIN_TAXABLE_COLONIST_CLANS
    )
    margin = tax_margin(
        settings.tax_policy,
        planet.native_happiness,
        happy_target=settings.happy_target,
    )
    if aggressive:
        margin = min(0.0, margin)
        base_delta = _native_delta(planet, 0)
    else:
        # Legacy estimate: no government term, so a young colony is not
        # squeezed on an uncertain government number.
        base_delta = (
            5
            - math.sqrt(max(0, planet.natives) / 10000)
            - (planet.mines + planet.factories) / 200
        )
    target = _desired_tax(
        planet.planet.Ntax,
        base_delta,
        0.85,
        margin,
        settings.max_tax_step,
    )
    target = _with_hissers(
        target,
        hissers,
        happiness=planet.native_happiness,
        base_delta=base_delta,
        slope=0.85,
    )
    target = _income_cap_tax(
        target,
        lambda tax: planet_tax_income(
            planet,
            colonist_tax,
            tax,
            tax_rate=tax_rate,
        ),
        limit,
    )
    return _target_cap(target, settings.native_tax_target)


def native_tax_colonist_target(
    planet: WorldPlanet,
    settings: EconomySettings | None = None,
    *,
    native_tax: int | None = None,
    tax_rate: int = 100,
    income_limit: int | None = None,
) -> int:
    """Colonist clans needed to saturate the native tax of *planet*.

    PHost pays native tax on ``Min(Colonist_clans, Natives_due)``, so the
    income stops growing once the colonist count reaches ``Natives_due``
    (or the ``MaxPlanetaryIncome`` share when *income_limit* is given).
    The result is bounded by :attr:`WorldPlanet.colonist_capacity` and is 0
    when the natives cannot pay (none, amorphous, unhappy, tax 0).

    This is the "how many colonists should logistics bring" number: for a
    rich native world it is usually far above the 100-colonist bootstrap and
    far below the climate capacity.
    """
    settings = settings or EconomySettings()
    if planet.natives <= 0 or planet.species == 5:
        return 0
    if planet.native_happiness < 30:
        return 0
    tax = (
        choose_native_tax(planet, settings, tax_rate=tax_rate)
        if native_tax is None
        else max(0, min(100, int(native_tax)))
    )
    due = native_tax_due(planet, tax)
    if due <= 0:
        return 0
    if income_limit is not None and income_limit >= 0:
        # Income is linear in the colonist count up to the cap; the exact
        # PHost rounding can only make the ceiling one clan safer.
        insectoid = 2 if planet.species == 6 else 1
        per_clan = max(1, insectoid * max(1, tax_rate))
        cap_clans = (max(0, income_limit) * 100 + per_clan - 1) // per_clan
        due = min(due, cap_clans)
    return min(max(0, planet.colonist_capacity), due)


def native_tax_colonist_need(
    planet: WorldPlanet,
    settings: EconomySettings | None = None,
    *,
    native_tax: int | None = None,
    tax_rate: int = 100,
    income_limit: int | None = None,
) -> int:
    """Colonist clans still missing before native tax income saturates.

    Zero once the colony has reached the colonist-tax threshold (10,000
    clans / one million people): from there the colonist tax is the main
    revenue and a freighter is better spent on the colony's industry than
    on saturating a secondary native tax.
    """
    if planet.colonists >= MIN_TAXABLE_COLONIST_CLANS:
        return 0
    return max(
        0,
        native_tax_colonist_target(
            planet,
            settings,
            native_tax=native_tax,
            tax_rate=tax_rate,
            income_limit=income_limit,
        )
        - planet.colonists,
    )


def native_tax_income_potential(
    planet: WorldPlanet,
    settings: EconomySettings | None = None,
    *,
    native_tax: int | None = None,
    tax_rate: int = 100,
    limit: int | None = None,
) -> int:
    """Native tax income at the saturation colonist target (MC/turn).

    Uses the PHost ``Natives_due`` formula and the colonist target of
    :func:`native_tax_colonist_target`, i.e. the income the planet can pay
    once logistics has delivered enough colonists -- not merely what the
    handful of colonists present today collect.  *limit* applies the
    shared ``MaxPlanetaryIncome`` cap.
    """
    settings = settings or EconomySettings()
    if planet.natives <= 0 or planet.species == 5:
        return 0
    if planet.native_happiness < 30:
        return 0
    tax = (
        choose_native_tax(planet, settings, tax_rate=tax_rate, limit=limit)
        if native_tax is None
        else max(0, min(100, int(native_tax)))
    )
    due = native_tax_due(planet, tax)
    target = native_tax_colonist_target(
        planet,
        settings,
        native_tax=tax,
        tax_rate=tax_rate,
    )
    if target <= 0 or due <= 0:
        return 0
    insectoid = 2 if planet.species == 6 else 1
    income = (min(target, due) * insectoid * tax_rate + 50) // 100
    if limit is not None:
        income = min(income, max(0, limit))
    return income


# ---------------------------------------------------------------------------
# Production
# ---------------------------------------------------------------------------
#: ``defense.dp_mode`` values the economy planner consumes.  ``breakpoints``
#: is accepted for compatibility but ignored: it is HOST-only semantics
#: (fighter/beam steps) and PHost defence is continuous, so the PHost
#: override OV-GEN-01 replaces it with ``max`` anyway.
DP_MODES = ("minimum", "max", "breakpoints")


def _defense_mode_target(
    planet: WorldPlanet,
    defposts: int,
    mode: str | None,
    *,
    defense_phase: bool,
) -> int:
    """Apply a per-planet ``defense.dp_mode`` to the classic defense target.

    ``minimum`` raises the target to one post (never above the cap) even
    while factories/mines still grow: ``_pay_for_builds`` keeps paying
    factories and mines first, so the build priority is unchanged.
    ``max`` only lifts the target to the cap in the defense phase
    (factories and mines at their caps), where the classic rule already
    gates on value and base; a below-threshold planet gets the cap too.
    ``breakpoints`` and unknown modes keep the classic target.
    """
    if mode == "max":
        return planet.defense_cap if defense_phase else defposts
    if mode == "minimum":
        return max(defposts, min(1, planet.defense_cap))
    return defposts


def production_targets(
    planet: WorldPlanet,
    *,
    value: float,
    settings: EconomySettings,
    phase3: bool = False,
    phase_3: bool | None = None,
    homeworld: bool = False,
    home: bool = False,
    is_homeworld: bool = False,
    **_kwargs,
) -> tuple[int, int, int]:
    """Requested (factories, mines, defence posts) for one planet.

    Structures are requested one category at a time: while factories are
    below their cap the mine and defence requests stay at the current level,
    so the host cannot spend the planet's resources in the wrong order.  A
    colony without a base is the exception once it has its first 100
    factories: mines come next (fuel/minerals) before factories above 100.

    ``settings.factory_target`` / ``settings.mine_target`` (playbook policy
    targets) optionally cap the population-based limits: ``None`` keeps the
    classic cap, a non-negative integer applies ``min(population cap,
    target)`` (including bootstrap).  ``mine_target`` is a ceiling, not a
    quota: the population cap can still be lower and mines already above the
    target are never scrapped (``_pay_for_builds`` only builds up).

    ``settings.planet_dp_mode`` (object-aware playbook target
    ``defense.dp_mode``) adjusts only the defence request of the named
    planet; without an entry the classic targets are returned unchanged.
    """
    factory_cap = planet.factory_cap
    mine_cap = planet.mine_cap
    defense_cap = planet.defense_cap
    if phase_3 is not None:
        phase3 = bool(phase_3)
    homeworld = bool(homeworld or home or is_homeworld)
    mode = (settings.planet_dp_mode or {}).get(planet.id)
    if settings.factory_target is not None:
        factory_cap = min(factory_cap, max(0, settings.factory_target))
    if settings.mine_target is not None:
        mine_cap = min(mine_cap, max(0, settings.mine_target))

    factories = factory_cap
    mines = planet.mines
    defposts = planet.defposts

    # Wave-2 bootstrap priority: the first 100 factories and 100 mines come
    # before any further growth.  With 100 factories already running, the
    # next supplies go to mines (fuel/minerals) instead of pushing factories
    # to the population cap first.
    bootstrap_factories = min(factory_cap, BOOTSTRAP_FACTORIES)
    bootstrap_mines = min(mine_cap, BOOTSTRAP_MINES)
    if (
        not planet.has_base
        and planet.factories >= bootstrap_factories
        and planet.factories < factory_cap
        and planet.mines < bootstrap_mines
    ):
        if homeworld or not phase3:
            return (planet.factories, bootstrap_mines, planet.defposts)
        return (
            planet.factories,
            bootstrap_mines,
            _defense_mode_target(
                planet, defposts, mode, defense_phase=False
            ),
        )

    # Homeworld and pre-phase3 colonies never raise defence posts.
    allow_defense = (not homeworld) and bool(phase3)

    defense_phase = False
    if planet.factories >= factory_cap:
        mines = mine_cap
        if planet.mines >= mine_cap:
            defense_phase = True
            if allow_defense:
                if planet.has_base or value >= settings.defense_value_threshold:
                    defposts = defense_cap
                else:
                    defposts = min(defense_cap, max(planet.defposts, 50))
    if allow_defense:
        defposts = _defense_mode_target(
            planet, defposts, mode, defense_phase=defense_phase
        )
    else:
        defposts = planet.defposts
    return factories, mines, defposts


#: Smallest hold that makes a hull useful for expansion (colonists/supplies).
MIN_EXPANSION_CARGO = 20


@dataclass(frozen=True)
class FallbackHull:
    """Cheapest useful hull a base can build while the alchemy ship waits."""

    hull_id: int
    cargo: int
    name: str
    price: int
    reason: str


def choose_fallback_hull(
    hulls: Mapping[int, object],
    allowed: Iterable[int],
    *,
    max_hull_tech: int,
    max_cargo: int = 1000,
    profile: hull_roles.HullProfile | None = None,
    race: int = 0,
) -> FallbackHull | None:
    """Cheapest useful hull the base can assemble right now.

    User rule: the alchemy imperative must never leave a base idle.  While
    the alchemy hull is not affordable every turn builds the cheapest
    expansion ship instead -- a freighter carries colonists and supplies to
    the next colony and grows the economy that pays for the alchemy ship.
    Only hulls at or below *max_hull_tech* are considered and nothing above
    *max_cargo* hold.  An unarmed hull with a real hold always wins; an
    armed hull is only the last resort when the race has nothing else.
    The price (hull plus mineral elements) breaks the remaining ties.

    With a *profile* the transport hulls of the logistics phase are tried
    before the rest (still cheapest first among them), so a custom ship
    list that lacks the usual freighter moves the fallback to its own
    transport.  Without a usable profile the plain cheapest-useful rule
    above is unchanged.  Returns ``None`` when nothing legal is available.
    """
    logistics_rank: dict[int, int] = {}
    if profile is not None:
        try:
            choices = hull_roles.hulls_for_phase(
                "logistics", profile=profile, race=race
            )
        except (hull_roles.HullProfileError, ValueError):
            choices = []
        for index, choice in enumerate(choices):
            if choice.role_score("transport") > 0:
                logistics_rank.setdefault(choice.hull_id, index)
    best_key: tuple[int, int, int, int, int, int] | None = None
    best: tuple[object, int, int, int] | None = None
    for hull_id in allowed:
        spec = hulls.get(hull_id)
        if spec is None:
            continue
        if int(getattr(spec, "tech", 0) or 0) > max_hull_tech:
            continue
        cargo = int(getattr(spec, "cargo", 0) or 0)
        if cargo > max_cargo:
            continue
        armed = 1 if (
            getattr(spec, "weapon", 0)
            or getattr(spec, "torp", 0)
            or getattr(spec, "bays", 0)
        ) else 0
        price = (
            int(getattr(spec, "cost", 0) or 0)
            + int(getattr(spec, "ele_t", 0) or 0)
            + int(getattr(spec, "ele_d", 0) or 0)
            + int(getattr(spec, "ele_m", 0) or 0)
        )
        useful = 0 if cargo >= MIN_EXPANSION_CARGO else 1
        key = (
            armed,
            useful,
            logistics_rank.get(hull_id, len(logistics_rank) + 1),
            price,
            -cargo,
            hull_id,
        )
        if best_key is None or key < best_key:
            best_key = key
            best = (spec, hull_id, cargo, price)
    if best is None:
        return None
    spec, hull_id, cargo, price = best
    name = str(getattr(spec, "name", f"hull {hull_id}"))
    return FallbackHull(
        hull_id=hull_id,
        cargo=max(1, min(cargo, max_cargo)),
        name=name,
        price=price,
        reason=(
            "the alchemy ship is not affordable yet, so the base builds "
            f"something instead of idling: {name} is the cheapest useful "
            f"hull ({price} mc of hull and minerals, {cargo} kt hold) it "
            f"can assemble at hull tech {max_hull_tech}"
        ),
    )


# ---------------------------------------------------------------------------
# Starbases
# ---------------------------------------------------------------------------
def can_build_base(planet: WorldPlanet) -> bool:
    """True when the planet can pay for a starbase right now."""
    if planet.has_base or planet.credits < BASE_COST_CREDITS:
        return False
    return all(
        planet.mined(mineral) >= amount
        for mineral, amount in BASE_COST_MINERALS.items()
    )


def choose_base_sites(
    world: World,
    values: dict[int, float],
    settings: EconomySettings,
    *,
    notes: list[str] | None = None,
) -> set[int]:
    """Planet ids that should build (or keep building) a starbase.

    A queued base (``buildbase`` set in the RST) is always kept.  New bases
    are only requested on planets that can already pay for one -- the host
    charges the starbase to the planet's own credits and minerals -- and at
    most ``max_new_bases`` are started in a turn.

    A large empire credit surplus lowers the value bar
    (:attr:`EconomySettings.surplus_base_credits`): when one base cannot
    spend the income any more, a mid-value world that can pay is a better
    sink than another turn of hoarding.  *notes* receives one line per
    rejected would-be site naming the actual bottleneck (value, credits,
    minerals), so the decision log explains why no second base was started.
    """
    sites: set[int] = set()
    candidates: list[tuple[float, int]] = []
    bases = sum(1 for planet in world.owned_planets if planet.has_base)
    empire_credits = sum(planet.credits for planet in world.owned_planets)
    min_value = settings.base_min_value
    if (
        empire_credits >= settings.surplus_base_credits
        and bases < settings.surplus_base_target
    ):
        min_value = min(min_value, settings.surplus_base_min_value)
    for planet in world.owned_planets:
        if planet.has_base:
            continue
        if planet.planet.buildbase > 0:
            sites.add(planet.id)
            continue
        if values[planet.id] < min_value:
            if notes is not None and can_build_base(planet):
                notes.append(
                    f"planet #{planet.id}: value {values[planet.id]:.0f} "
                    f"below the {min_value:.0f} bar "
                    f"(empire credits {empire_credits})"
                )
            continue
        if can_build_base(planet):
            candidates.append((values[planet.id], planet.id))
        elif notes is not None:
            missing: list[str] = []
            if planet.credits < BASE_COST_CREDITS:
                missing.append(
                    f"credits {planet.credits}/{BASE_COST_CREDITS}"
                )
            for mineral, amount in BASE_COST_MINERALS.items():
                if planet.mined(mineral) < amount:
                    missing.append(
                        f"{mineral} {planet.mined(mineral)}/{amount}"
                    )
            notes.append(
                f"planet #{planet.id}: cannot pay a base "
                f"({', '.join(missing) or 'no reason'})"
            )
    candidates.sort(reverse=True)
    for _, planet_id in candidates[: settings.max_new_bases]:
        sites.add(planet_id)
    return sites


def plan_base(
    base_planet: WorldPlanet,
    value: float,
    settings: EconomySettings,
    alchemy: AlchemyGoal | None = None,
    *,
    immediate_threat: bool = False,
    defense_allowed: bool | None = None,
    phase3: bool | None = None,
    phase_3: bool | None = None,
    **_kwargs,
) -> BasePlan:
    """Defence and technology orders for one owned starbase.

    Tech upgrades are never bought speculatively: P4 requires a tech order
    to be atomic with a concrete ship build ordered on the same base this
    turn, so :func:`vgap_bot.military.plan_military` adds and pays for the
    upgrade only when that build is affordable.  ``alchemy`` keeps its
    economy growing while the hub saves for Merlin.
    """
    base = base_planet.base
    assert base is not None
    plan = BasePlan(base_id=base.baseID, planet_id=base_planet.id)

    reserve = settings.base_reserve
    credits = base_planet.credits

    if alchemy is not None:
        plan.reasons.append("alchemy imperative")
        _extend_unique(
            plan.reason_refs, "expert:E2", "heuristic:alchemy-imperative"
        )
        # P4: do not buy tech speculatively for alchemy/merlin. Tech upgrades
        # must be atomic with an actual build ordered this turn (handled by
        # military/planner). Keep the hub economy growing; no Htech/Etech rush.
        return plan

    allowed = immediate_threat
    if defense_allowed is not None:
        allowed = allowed or bool(defense_allowed)
    # Base defence (0x28) is raised ONLY on an explicit immediate-threat
    # signal.  Without it the base defence is left untouched (None).
    if not allowed:
        plan.reasons.append("no immediate threat: keep base defense")
        _extend_unique(
            plan.reason_refs, "heuristic:base-defense-hold"
        )
        return plan
    # Base defence is expensive (10 mc + 1 D each); only raise it when the
    # planet is rich enough to keep growing at the same time.
    if credits > reserve + 500:
        target = 50 if value < 1000 else 100
        if base.defense < target:
            plan.defense = target

    if (
        credits > reserve + 10_000
        and base.defense >= 100
        and all(
            int(getattr(base, attr, 10) or 10) >= 10
            for attr in ("Htech", "Wtech", "Ttech", "Etech")
        )
    ):
        plan.reasons.append(
            f"{credits} mc surplus at base #{base.baseID}: tech and defence "
            "are maxed and one base builds one hull per turn -- a second "
            "base is the only remaining sink"
        )
    return plan


def _affordable(
    count: int, budget_a: int, budget_b: int, cost_a: int, cost_b: int
) -> tuple[int, int, int]:
    """Build as many units as both budgets allow.

    Returns ``(built, budget_a_left, budget_b_left)``.
    """
    if count <= 0:
        return 0, budget_a, budget_b
    if cost_a:
        count = min(count, budget_a // cost_a)
    if cost_b:
        count = min(count, budget_b // cost_b)
    count = max(0, count)
    return count, budget_a - count * cost_a, budget_b - count * cost_b


#: Base tech code -> attribute of the starbase's current level.
_BASE_TECH = {0x29: "Etech", 0x2A: "Htech", 0x2B: "Wtech", 0x36: "Ttech"}


def _tech_cost(old: int, new: int) -> int:
    """Credits PHost charges for a tech jump (BaseTechCost = 100).

    PHost documents ``BaseTechCost`` as "upgrading from tech level N to
    N+1 costs N * BaseTechCost megacredits" (config.html, Starbases), so
    a jump from *old* to *new* costs the sum of the levels actually
    raised: ``100 * ((new-1)*new - (old-1)*old) / 2``.  1 -> 10 costs
    4500 credits; the previous ``new(new+1)`` form overcharged by 100 per
    level and made PHost report the difference as vanished credits.
    """
    if new <= old:
        return 0
    return 100 * ((new - 1) * new - (old - 1) * old) // 2


def _pay_tech(base_plan: BasePlan, credits: int, base=None) -> int:
    """Charge the requested tech levels, dropping those that cannot pay."""
    for code in list(base_plan.tech):
        level = base_plan.tech[code]
        current = 1
        if base is not None:
            current = int(getattr(base, _BASE_TECH.get(code, ""), 1) or 1)
        cost = _tech_cost(current, level)
        if credits >= cost:
            credits -= cost
        else:
            del base_plan.tech[code]
    return credits


def _pay_for_builds(
    planet: WorldPlanet,
    plan: PlanetPlan,
    base_plan: BasePlan | None,
    *,
    tech_first: bool = False,
) -> None:
    """Cap requested builds by the planet's stores and record the cargo.

    PHost charges construction from the planet's supplies, credits and
    minerals.  The TRN has to carry the reduced cargo values: a build that
    is not paid for is "materialized", which flags the whole turn RED and
    makes the host ignore it.
    """
    supplies = planet.supplies
    credits = planet.credits
    tritanium = planet.mined("T")
    duranium = planet.mined("D")
    molybdenum = planet.mined("M")

    if tech_first and base_plan is not None:
        credits = _pay_tech(base_plan, credits, planet.base)

    # Planetary structures, in the same priority order as the targets.
    built, supplies, credits = _affordable(
        plan.factories - planet.factories, supplies, credits, *FACTORY_COST
    )
    plan.factories = planet.factories + built

    built, supplies, credits = _affordable(
        plan.mines - planet.mines, supplies, credits, *MINE_COST
    )
    plan.mines = planet.mines + built

    built, supplies, credits = _affordable(
        plan.defposts - planet.defposts, supplies, credits, *DEFENSE_COST
    )
    plan.defposts = planet.defposts + built

    base = planet.base
    if base_plan is not None and base is not None:
        if base_plan.defense is not None:
            built, credits, duranium = _affordable(
                base_plan.defense - base.defense,
                credits,
                duranium,
                *BASE_DEFENSE_COST,
            )
            base_plan.defense = base.defense + built if built else None

        if not tech_first:
            credits = _pay_tech(base_plan, credits, planet.base)

    if plan.build_base:
        if (
            credits >= BASE_COST_CREDITS
            and tritanium >= BASE_COST_MINERALS["T"]
            and duranium >= BASE_COST_MINERALS["D"]
            and molybdenum >= BASE_COST_MINERALS["M"]
        ):
            credits -= BASE_COST_CREDITS
            tritanium -= BASE_COST_MINERALS["T"]
            duranium -= BASE_COST_MINERALS["D"]
            molybdenum -= BASE_COST_MINERALS["M"]
        else:
            # Never cancel a base silently: the planet was chosen as a site,
            # then the structures/tech above spent what the base needed.
            # Name every missing input so the decision log explains it.
            plan.build_base = False
            missing: list[str] = []
            if credits < BASE_COST_CREDITS:
                missing.append(
                    f"credits {credits}/{BASE_COST_CREDITS}"
                )
            for mineral, amount in BASE_COST_MINERALS.items():
                stock = {"T": tritanium, "D": duranium, "M": molybdenum}[
                    mineral
                ]
                if stock < amount:
                    missing.append(f"{mineral} {stock}/{amount}")
            plan.reasons.append(
                "base cancelled after production spending: "
                + (", ".join(missing) or "no reason")
                + " (factories/mines/defence/tech were paid first)"
            )

    # Only write cargo commands for values the builds actually changed.
    if supplies != planet.supplies:
        plan.cargo[CARGO_SUPPLIES] = supplies
    if credits != planet.credits:
        plan.cargo[CARGO_CREDITS] = credits
    if tritanium != planet.mined("T"):
        plan.cargo[CARGO_T] = tritanium
    if duranium != planet.mined("D"):
        plan.cargo[CARGO_D] = duranium
    if molybdenum != planet.mined("M"):
        plan.cargo[CARGO_M] = molybdenum


# ---------------------------------------------------------------------------
# Logistics
# ---------------------------------------------------------------------------
def build_cargo_plan(
    world: World, settings: EconomySettings
) -> tuple[list[Cargo], list[Cargo]]:
    """Supply and demand lists for freighter logistics.

    Supply is what a planet can give away without hurting itself; demand is
    what it lacks.  The lists are the interface a future freighter router
    (or the simple unload rule in :func:`plan_ships`) can consume.
    """
    supply: list[Cargo] = []
    demand: list[Cargo] = []
    for planet in world.owned_planets:
        available = Cargo(
            planet_id=planet.id,
            tritanium=max(0, planet.mined("T") - settings.mineral_reserve),
            duranium=max(0, planet.mined("D") - settings.mineral_reserve),
            molybdenum=max(0, planet.mined("M") - settings.mineral_reserve),
            supplies=max(0, planet.supplies - settings.supply_reserve),
            credits=max(0, planet.credits - settings.credit_reserve),
        )
        if not available.empty:
            supply.append(available)

        needed = Cargo(
            planet_id=planet.id,
            tritanium=max(0, settings.mineral_reserve - planet.mined("T")),
            duranium=max(0, settings.mineral_reserve - planet.mined("D")),
            molybdenum=max(0, settings.mineral_reserve - planet.mined("M")),
            supplies=max(0, settings.supply_reserve - planet.supplies),
            colonists=min(1000, planet.colonist_room),
            # A base pays its builds from the credits on its own planet.
            # When they sit somewhere else they are dead weight, so the base
            # asks for them and a freighter has a real 0x1F load to run.
            credits=(
                max(
                    0,
                    settings.credit_reserve
                    + BASE_COST_CREDITS
                    - planet.credits,
                )
                if planet.has_base
                else 0
            ),
        )
        if not needed.empty:
            demand.append(needed)
    return supply, demand


def plan_ships(world: World) -> list[ShipPlan]:
    """Generate safe cargo transfers for ships in orbit of known planets.

    The RST only knows a planet's coordinates when it is a scanned target,
    so on most turns this returns nothing.  When a position is known and a
    freighter is there, its minerals, colonists and supplies are unloaded
    onto the planet (fuel is kept) and the ship is told to hold position.
    """
    plans: list[ShipPlan] = []
    for ship in world.owned_ships:
        if not ship.has_cargo:
            continue
        planet = world.planet_at(ship.position)
        if planet is None:
            continue
        unload = {key: value for key, value in ship.cargo.items() if value > 0}
        if not unload:
            continue
        plans.append(
            ShipPlan(ship_id=ship.id, unload_planet=planet.id, unload=unload)
        )
    return plans


# ---------------------------------------------------------------------------
# Colonisation
# ---------------------------------------------------------------------------
def choose_colony_targets(
    world: World, settings: EconomySettings
) -> list[ColonyTarget]:
    """Rank unowned planets the RST knows about.

    A planet is only considered when its climate can support a real colony
    and its natives would not eat the settlers.  Distance lowers the score
    when a position is known, but never disqualifies a good world.
    """
    targets: list[ColonyTarget] = []
    for planet in world.planets.values():
        if planet.is_owned:
            continue
        if planet.species == 5:
            continue
        limit = planet.colonist_capacity
        if limit < settings.colony_min_climate:
            continue
        value = planet_value(planet)
        score = value + limit / 10000.0
        distance: float | None = None
        position = planet.position or world.map.planet_position(planet.id)
        if position is not None:
            distance = world.nearest_own_ship_distance(position)
            if distance is not None:
                score -= distance / 100.0
        targets.append(
            ColonyTarget(
                planet_id=planet.id,
                score=score,
                value=value,
                climate_limit=limit,
                distance=distance,
            )
        )
    targets.sort(key=lambda t: (-t.score, t.planet_id))
    return targets[: settings.colony_targets]


# ---------------------------------------------------------------------------
# Full plan
# ---------------------------------------------------------------------------
def plan_economy(
    world: World,
    settings: EconomySettings | None = None,
    alchemy: AlchemyGoal | None = None,
    *,
    immediate_threat: bool | None = None,
    defense_allowed: bool | None = None,
    phase3: bool | None = None,
    phase_3: bool | None = None,
    **_kwargs,
) -> EconomyPlan:
    """Build the complete economic plan for *world*.

    ``alchemy`` (from ``military.alchemy_goal``) marks the hub base as the
    imperative site: hull tech is the base's tech order, paid from the
    surplus after the structures.  The hub's factories and mines still grow
    normally -- a frozen hub produced no supplies or credits and Merlin
    stayed unaffordable for ten turns (user rule).
    """
    settings = settings or EconomySettings()
    if phase_3 is not None:
        phase3 = phase_3
    # Compute the immediate-threat signal lazily from military to avoid
    # import cycles.  Callers may override it explicitly.
    base_defense_allowed = False
    if immediate_threat is None and defense_allowed is None:
        try:
            from . import military

            threats = military.assess_threats(world)
            base_defense_allowed = bool(military.immediate_threats(threats))
        except Exception:
            base_defense_allowed = False
    else:
        if immediate_threat is not None:
            base_defense_allowed = base_defense_allowed or bool(immediate_threat)
        if defense_allowed is not None:
            base_defense_allowed = base_defense_allowed or bool(defense_allowed)
    # phase3: empire already owns an alchemy/Merlin ship (or after build).
    if phase3 is None:
        try:
            from . import military

            phase3 = any(
                military.is_alchemy_ship(ship.ship)
                for ship in world.owned_ships
            )
        except Exception:
            phase3 = False
    phase3 = bool(phase3)
    # Homeworld: planet with the highest colonist count (ties: lowest id).
    owned = world.owned_planets
    homeworld_id = None
    if owned:
        max_col = max(p.colonists for p in owned)
        candidates = [p for p in owned if p.colonists == max_col]
        homeworld_id = min(candidates, key=lambda p: p.id).id
    income_limit = world_income_limit(world)
    values = {planet.id: planet_value(planet) for planet in world.owned_planets}
    base_notes: list[str] = []
    base_sites = choose_base_sites(
        world, values, settings, notes=base_notes
    )
    alchemy_hub = (
        alchemy.hub_planet_id
        if alchemy is not None and not alchemy.past_deadline
        else None
    )

    planet_plans: list[PlanetPlan] = []
    base_plans: list[BasePlan] = []
    for planet in world.owned_planets:
        value = values[planet.id]
        imperative = alchemy if planet.id == alchemy_hub else None
        # The imperative hub grows like every other planet: freezing its
        # factories and mines starved the hub of supplies and credits and
        # Merlin stayed unaffordable for ten turns (user rule: Merlin must
        # not freeze the hub economy).  The base tech order is still paid
        # from the surplus after the structures (see _pay_for_builds).
        homeworld = planet.id == homeworld_id
        factories, mines, defposts = production_targets(
            planet,
            value=value,
            settings=settings,
            phase3=phase3,
            homeworld=homeworld,
        )
        hissers = hisser_count(world, planet)
        colonist_tax = choose_colonist_tax(
            planet, settings, hissers, limit=income_limit
        )
        native_tax = choose_native_tax(
            planet,
            settings,
            hissers,
            limit=income_limit,
            colonist_tax=colonist_tax,
        )
        plan = PlanetPlan(
            planet_id=planet.id,
            factories=factories,
            mines=mines,
            defposts=defposts,
            colonist_tax=colonist_tax,
            native_tax=native_tax,
            build_base=planet.id in base_sites,
            friendly_code=(
                planet.planet.fcode
                if settings.keep_friendly_code and planet.planet.fcode
                else None
            ),
            value=value,
        )
        if defposts == planet.defposts:
            homeworld = planet.id == homeworld_id
            if homeworld:
                plan.reasons.append("homeworld held")
                _extend_unique(plan.reason_refs, "heuristic:defense-homeworld")
            elif not phase3:
                plan.reasons.append("phase3 only")
                _extend_unique(plan.reason_refs, "heuristic:defense-phase3")
        base_plan = (
            plan_base(
                planet,
                value,
                settings,
                imperative,
                immediate_threat=base_defense_allowed,
                defense_allowed=base_defense_allowed,
                phase3=phase3,
            )
            if planet.has_base
            else None
        )
        _pay_for_builds(
            planet,
            plan,
            base_plan,
        )

        if plan.factories > planet.factories:
            plan.reasons.append("factories")
            _extend_unique(
                plan.reason_refs, "expert:E0", "heuristic:factory-first"
            )
        if plan.mines > planet.mines:
            plan.reasons.append("mines")
            _extend_unique(plan.reason_refs, "heuristic:mine-second")
        if plan.defposts > planet.defposts:
            plan.reasons.append("defense")
            _extend_unique(plan.reason_refs, "heuristic:defense-value")
        if plan.build_base:
            plan.reasons.append("base")
            _extend_unique(
                plan.reason_refs, "expert:E2", "heuristic:base-site"
            )
        if planet.colonists >= 50:
            _extend_unique(
                plan.reason_refs, "mech:chappy", "heuristic:tax-policy"
            )
        if planet.natives >= 100 and planet.species != 5:
            _extend_unique(
                plan.reason_refs, "mech:nhappy", "heuristic:native-tax"
            )
        if hissers:
            _extend_unique(plan.reason_refs, "expert:E6", "mech:hiss")
        if plan.cargo:
            _extend_unique(plan.reason_refs, "mech:build-cost")
        if base_plan is not None:
            if base_plan.defense is not None:
                base_plan.reasons.append("base defense")
                _extend_unique(
                    base_plan.reason_refs, "heuristic:base-defense"
                )
            if base_plan.tech:
                base_plan.reasons.append("base tech")
                _extend_unique(
                    base_plan.reason_refs, "heuristic:cheapest-tech"
                )
        planet_plans.append(plan)
        if base_plan is not None:
            base_plans.append(base_plan)

    if base_notes and not base_sites and planet_plans:
        # No second base was started: say why on the planet that holds the
        # surplus, so a hoarding turn is auditable instead of silent.
        richest = max(world.owned_planets, key=lambda planet: planet.credits)
        holder = next(
            (plan for plan in planet_plans if plan.planet_id == richest.id),
            None,
        )
        if holder is not None:
            holder.reasons.append(
                f"keeps {richest.credits} mc at one base: "
                + "; ".join(base_notes[:2])
            )
    supply, demand = build_cargo_plan(world, settings)
    if alchemy_hub is not None:
        # The imperative hub is saving for the alchemy hull: it must not
        # export credits/supplies/minerals to the colonies (the logistics
        # route drained the exact stock Merlin needed, seed 403 race 3).
        supply = [cargo for cargo in supply if cargo.planet_id != alchemy_hub]
    colony_targets = choose_colony_targets(world, settings)
    economy = EconomyPlan(
        planets=planet_plans,
        bases=base_plans,
        supply=supply,
        demand=demand,
        colony_targets=colony_targets,
        max_planetary_income=income_limit,
        tax_policy=settings.tax_policy,
        mineral_reserve=settings.mineral_reserve,
    )
    economy.ships = plan_ships(world)
    if colony_targets:
        # A loaded colony ship is needed on board for colonisation; the
        # military planner sends it to a target instead of unloading the
        # colonists at home.
        for ship_plan in economy.ships:
            ship = world.ships.get(ship_plan.ship_id)
            if ship is not None and ship.ship.col > 0:
                ship_plan.unload.pop("Col", None)
        economy.ships = [plan for plan in economy.ships if plan.unload]
    return economy


__all__ = [
    "AlchemyGoal",
    "BASE_COST_CREDITS",
    "BASE_COST_MINERALS",
    "BASE_DEFENSE_COST",
    "BasePlan",
    "CARGO_CREDITS",
    "CARGO_D",
    "CARGO_M",
    "CARGO_SUPPLIES",
    "CARGO_T",
    "Cargo",
    "ColonyTarget",
    "DEFAULT_MAX_PLANETARY_INCOME",
    "DEFENSE_COST",
    "DP_MODES",
    "EconomyPlan",
    "EconomySettings",
    "FACTORY_COST",
    "FallbackHull",
    "FUEL_SHORTAGE_DRY_SHARE",
    "FUEL_SHORTAGE_MIN_DRY",
    "FUEL_SHORTAGE_MIN_SHIPS",
    "HISS_EFFECT_RATE",
    "HISS_MISSION",
    "MIN_EXPANSION_CARGO",
    "MIN_TAXABLE_COLONIST_CLANS",
    "MINE_COST",
    "PCONFIG_NAME",
    "PlanetPlan",
    "ShipPlan",
    "build_cargo_plan",
    "can_build_base",
    "choose_base_sites",
    "choose_colonist_tax",
    "choose_colony_targets",
    "choose_fallback_hull",
    "choose_native_tax",
    "colonist_tax_income",
    "fleet_fuel_scarce",
    "fleet_fuel_state",
    "hisser_capacity",
    "hisser_count",
    "hisser_gain",
    "max_planetary_income",
    "native_happiness_delta",
    "native_tax_colonist_need",
    "native_tax_colonist_target",
    "native_tax_due",
    "native_tax_income",
    "native_tax_income_potential",
    "plan_base",
    "plan_economy",
    "plan_ships",
    "planet_tax_income",
    "planet_value",
    "production_targets",
    "read_max_planetary_income",
    "tax_margin",
    "world_income_limit",
]
