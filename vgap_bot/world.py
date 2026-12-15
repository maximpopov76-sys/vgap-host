"""World model of one player's empire, built only from a result file (RST).

The RST is everything a client is allowed to know, so the model never reads
host data files.  It joins the planet, base and ship sections into
convenient objects and keeps a small map of everything whose position is
known: ships (section 6), scanned targets (section 2) and -- when the caller
supplies it -- the client map ``XYPLAN.DAT``.

Planet coordinates are *not* part of the RST; the client map has them, so
:meth:`GameMap.planet_position` returns ``None`` unless the planet was
scanned or map positions were passed to :meth:`World.from_rst`.  Every
distance-dependent decision handles that case instead of inventing a
position.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .model import Base, Planet, RstFile, Ship

#: Mineral letters in the order used by the planet and ship records.
MINERALS = ("N", "T", "D", "M")

#: Absolute colonist limit used by PHost when climate limits are disabled.
MAX_POPULATION = 25_000_000


# ---------------------------------------------------------------------------
# PHost growth limits (FORMULAS.DOC)
# ---------------------------------------------------------------------------
def climate_population_limit(temp: int, *, max_slope: int = 1000) -> int:
    """Maximum number of clans PHost allows at temperature *temp*.

    The curve is ``sin(temp*pi/100)*10M`` between 15 and 84 degrees, with
    linear extensions at the cold and hot ends and a floor of 100.  This is
    the limit used when ``ClimateLimitsPopulation`` is enabled.
    """
    temp = max(0, min(100, int(temp)))
    if temp < 15:
        return max(100, 300 + max_slope * temp)
    if temp > 84:
        return max(100, 100 + (100 - temp) * max_slope)
    return max(100, int(math.sin(temp * math.pi / 100) * 10_000_000))


def max_factories(clans: int) -> int:
    """PHost cap on factories for *clans* colonists."""
    clans = max(0, int(clans))
    if clans <= 100:
        return clans
    return 100 + math.isqrt(clans - 100)


def max_mines(clans: int) -> int:
    """PHost cap on mines for *clans* colonists."""
    clans = max(0, int(clans))
    if clans <= 200:
        return clans
    return 200 + math.isqrt(clans - 200)


def max_defense(clans: int) -> int:
    """PHost cap on planetary defence posts for *clans* colonists."""
    clans = max(0, int(clans))
    if clans <= 50:
        return clans
    return 50 + math.isqrt(clans - 50)


# ---------------------------------------------------------------------------
# Planets
# ---------------------------------------------------------------------------
@dataclass
class WorldPlanet:
    """One planet record joined with its starbase and known position."""

    planet: Planet
    base: Base | None = None
    position: tuple[int, int] | None = None

    # -- identity -------------------------------------------------------
    @property
    def id(self) -> int:
        return self.planet.Id

    @property
    def owner(self) -> int:
        return self.planet.pNum

    @property
    def is_owned(self) -> bool:
        return self.planet.pNum != 0

    @property
    def has_base(self) -> bool:
        """True when *this player* owns a starbase on the planet."""
        return (
            self.base is not None
            and self.owner != 0
            and self.base.pNum == self.owner
        )

    # -- population -----------------------------------------------------
    @property
    def colonists(self) -> int:
        return self.planet.colonists

    @property
    def natives(self) -> int:
        return self.planet.natives

    @property
    def population(self) -> int:
        return self.colonists + self.natives

    @property
    def species(self) -> int:
        return self.planet.nrace

    @property
    def temperature(self) -> int:
        return self.planet.temp

    @property
    def happiness(self) -> int:
        return self.planet.Chappy

    @property
    def native_happiness(self) -> int:
        return self.planet.Nhappy

    @property
    def colonist_capacity(self) -> int:
        return climate_population_limit(self.temperature)

    @property
    def colonist_room(self) -> int:
        return max(0, self.colonist_capacity - self.colonists)

    # -- economy --------------------------------------------------------
    @property
    def credits(self) -> int:
        return self.planet.credits

    @property
    def supplies(self) -> int:
        return self.planet.supplies

    @property
    def factories(self) -> int:
        return self.planet.factories

    @property
    def mines(self) -> int:
        return self.planet.mines

    @property
    def defposts(self) -> int:
        return self.planet.defposts

    @property
    def structures(self) -> int:
        return self.factories + self.mines + self.defposts

    def mined(self, mineral: str) -> int:
        return getattr(self.planet, f"{mineral}mined")

    def ground(self, mineral: str) -> int:
        return getattr(self.planet, f"{mineral}ground")

    def density(self, mineral: str) -> int:
        return getattr(self.planet, f"{mineral}dens")

    @property
    def mined_total(self) -> int:
        return sum(self.mined(m) for m in MINERALS)

    @property
    def ground_total(self) -> int:
        return sum(self.ground(m) for m in MINERALS)

    @property
    def mineral_wealth(self) -> int:
        """Everything still in the ground plus what has been mined."""
        return self.ground_total + self.mined_total

    # -- PHost caps -----------------------------------------------------
    @property
    def factory_cap(self) -> int:
        return max_factories(self.colonists)

    @property
    def mine_cap(self) -> int:
        return max_mines(self.colonists)

    @property
    def defense_cap(self) -> int:
        return max_defense(self.colonists)


# ---------------------------------------------------------------------------
# Ships
# ---------------------------------------------------------------------------
@dataclass
class WorldShip:
    """One ship record with convenience accessors."""

    ship: Ship

    @property
    def id(self) -> int:
        return self.ship.ID

    @property
    def owner(self) -> int:
        return self.ship.pNum

    @property
    def hull(self) -> int:
        return self.ship.hull

    @property
    def position(self) -> tuple[int, int]:
        return self.ship.xShip, self.ship.yShip

    @property
    def cargo(self) -> dict[str, int]:
        """Cargo that can be unloaded: minerals, colonists and supplies."""
        return {
            "T": self.ship.eleT,
            "D": self.ship.eleD,
            "M": self.ship.eleM,
            "Col": self.ship.col,
            "S": self.ship.eleS,
        }

    @property
    def has_cargo(self) -> bool:
        return any(self.cargo.values())


# ---------------------------------------------------------------------------
# Map
# ---------------------------------------------------------------------------
def read_xyplan_positions(path: str | Path) -> dict[int, tuple[int, int]]:
    """Planet coordinates from a client ``XYPLAN.DAT`` (500 x 6 bytes).

    The map is client knowledge: every planet is visible on the VGA
    Planets map, only its contents need to be scanned.  Records are
    ``(x, y, owner)`` little-endian words; empty slots are ``(0, 0, 0)``.
    """
    raw = Path(path).read_bytes()
    positions: dict[int, tuple[int, int]] = {}
    count = min(500, len(raw) // 6)
    for index in range(count):
        x, y, _owner = struct.unpack_from("<hhh", raw, index * 6)
        if x or y:
            positions[index + 1] = (x, y)
    return positions


@dataclass
class GameMap:
    """Everything the client knows about positions.

    ``ship_positions`` is keyed by ship id (the shipxy section is ordered by
    ship slot), ``target_positions`` by the target id and
    ``planet_positions`` by planet id (from XYPLAN.DAT when the caller has
    it).  Target ids are not planet ids: the RST contact section lists
    ships, and an enemy ship's id can collide with a planet id.  A planet
    lookup therefore trusts the planet map first and only falls back to a
    target record (which may be a scanned planet) when the map has no entry.
    """

    ship_positions: dict[int, tuple[int, int]] = field(default_factory=dict)
    target_positions: dict[int, tuple[int, int]] = field(default_factory=dict)
    planet_positions: dict[int, tuple[int, int]] = field(default_factory=dict)
    max_x: int = 4000
    max_y: int = 4000

    @classmethod
    def from_rst(
        cls,
        rst: RstFile,
        planet_positions: dict[int, tuple[int, int]] | None = None,
    ) -> "GameMap":
        ships = {
            index + 1: (entry.x, entry.y)
            for index, entry in enumerate(rst.shipxy)
            if entry.owner
        }
        targets = {
            target.id: (target.x, target.y)
            for target in rst.targets
            # Hull 0 is a planet contact; a ship contact must never be
            # mistaken for the planet that happens to share its id.
            if target.hull == 0
        }
        return cls(
            ship_positions=ships,
            target_positions=targets,
            planet_positions=dict(planet_positions or {}),
        )

    def planet_position(self, planet_id: int) -> tuple[int, int] | None:
        return self.planet_positions.get(
            planet_id
        ) or self.target_positions.get(planet_id)

    def ship_position(self, ship_id: int) -> tuple[int, int] | None:
        return self.ship_positions.get(ship_id)

    def distance(
        self,
        a: tuple[int, int],
        b: tuple[int, int],
        *,
        wrap: bool = False,
    ) -> float:
        """Euclidean distance, optionally on a wrapping map."""
        dx = abs(a[0] - b[0])
        dy = abs(a[1] - b[1])
        if wrap:
            dx = min(dx, self.max_x - dx)
            dy = min(dy, self.max_y - dy)
        return math.hypot(dx, dy)


# ---------------------------------------------------------------------------
# World
# ---------------------------------------------------------------------------
@dataclass
class World:
    """A player's view of the galaxy for one turn."""

    player: int
    turn: int
    rst: RstFile
    planets: dict[int, WorldPlanet] = field(default_factory=dict)
    ships: dict[int, WorldShip] = field(default_factory=dict)
    bases: dict[int, Base] = field(default_factory=dict)
    map: GameMap = field(default_factory=GameMap)
    #: Races on our team besides our own seat (FIX-03).  Neutral race 0 is
    #: never friendly.
    allies: frozenset[int] = field(default_factory=frozenset)

    @classmethod
    def from_rst(
        cls,
        rst: RstFile,
        planet_positions: dict[int, tuple[int, int]] | None = None,
    ) -> "World":
        game_map = GameMap.from_rst(rst, planet_positions)
        bases_by_planet: dict[int, Base] = {}
        for base in rst.bases:
            bases_by_planet.setdefault(base.baseID, base)
        planets = {
            planet.Id: WorldPlanet(
                planet=planet,
                base=bases_by_planet.get(planet.Id),
                position=game_map.planet_position(planet.Id),
            )
            for planet in rst.planets
        }
        ships = {ship.ID: WorldShip(ship) for ship in rst.ships}
        bases = {base.baseID: base for base in rst.bases}
        return cls(
            player=rst.general.player,
            turn=rst.general.turn,
            rst=rst,
            planets=planets,
            ships=ships,
            bases=bases,
            map=game_map,
        )

    # -- selections -----------------------------------------------------
    def is_friendly(self, owner: int) -> bool:
        """True for our own race or a teammate (FIX-03).

        Race 0 (nobody/neutrals) is never friendly: an unowned planet or an
        unknown contact is not a teammate.
        """
        return owner != 0 and (owner == self.player or owner in self.allies)

    @property
    def ship_limit(self) -> int:
        """Maximum number of ships in the game (PHost ``ShipLimit``).

        PHost does not put the limit into the RST, so the configuration
        default of 500 is used unless a caller filled the field.
        """
        return max(0, int(getattr(self.rst.general, "ship_limit", 500)))

    @property
    def ship_slots_left(self) -> int:
        """Free ship slots for this player, never negative."""
        return max(0, self.ship_limit - len(self.owned_ships))

    @property
    def owned_planets(self) -> list[WorldPlanet]:
        return sorted(
            (p for p in self.planets.values() if p.owner == self.player),
            key=lambda p: p.id,
        )

    @property
    def owned_ships(self) -> list[WorldShip]:
        return sorted(
            (s for s in self.ships.values() if s.owner == self.player),
            key=lambda s: s.id,
        )

    @property
    def owned_bases(self) -> list[Base]:
        return [b for b in self.bases.values() if b.pNum == self.player]

    def planet(self, planet_id: int) -> WorldPlanet | None:
        return self.planets.get(planet_id)

    def base_at(self, planet_id: int) -> Base | None:
        base = self.bases.get(planet_id)
        if base is not None and base.pNum == self.player:
            return base
        return None

    def planet_at(self, position: tuple[int, int]) -> WorldPlanet | None:
        """Owned planet whose scanned position equals *position*, if any."""
        for planet in self.owned_planets:
            known = planet.position or self.map.planet_position(planet.id)
            if known == position:
                return planet
        return None

    def any_planet_at(self, position: tuple[int, int]) -> int | None:
        """Id of any planet at *position* (owned or not), if known.

        Coordinates come from scanned targets and, when the caller supplied
        it, the client map.  This is what race-specific "at a planet"
        missions (Lizard Hissssss) need.
        """
        for planet in self.planets.values():
            known = planet.position or self.map.planet_position(planet.id)
            if known == position:
                return planet.id
        for planet_id, known in self.map.planet_positions.items():
            if known == position:
                return planet_id
        for planet_id, known in self.map.target_positions.items():
            if known == position:
                return planet_id
        return None

    def own_planet_at(self, position: tuple[int, int]) -> WorldPlanet | None:
        """Owned planet at *position* (same lookup as :meth:`planet_at`)."""
        return self.planet_at(position)

    def planet_has_fuel(self, planet: WorldPlanet) -> bool:
        """True when the planet can give a ship fuel (mined neutronium)."""
        return planet.mined("N") > 0

    def nearest_own_ship_distance(
        self, position: tuple[int, int], *, wrap: bool = False
    ) -> float | None:
        distances = [
            self.map.distance(position, ship.position, wrap=wrap)
            for ship in self.owned_ships
        ]
        return min(distances) if distances else None

    # -- metrics --------------------------------------------------------
    def metrics(self) -> dict[str, int]:
        """A compact snapshot of the empire, used by tests and reports."""
        owned = self.owned_planets
        return {
            "turn": self.turn,
            "player": self.player,
            "planets": len(owned),
            "bases": len(self.owned_bases),
            "ships": len(self.owned_ships),
            "colonists": sum(p.colonists for p in owned),
            "natives": sum(p.natives for p in owned),
            "population": sum(p.population for p in owned),
            "factories": sum(p.factories for p in owned),
            "mines": sum(p.mines for p in owned),
            "defposts": sum(p.defposts for p in owned),
            "structures": sum(p.structures for p in owned),
            "credits": sum(p.credits for p in owned),
            "supplies": sum(p.supplies for p in owned),
            "mined": sum(p.mined_total for p in owned),
            # Neutronium doubles as fuel, so a refuelling fleet can lower
            # the total.  The industrial minerals show real growth.
            "mined_industrial": sum(
                p.mined(m) for p in owned for m in ("T", "D", "M")
            ),
            "ground": sum(p.ground_total for p in owned),
            "minerals": sum(p.mineral_wealth for p in owned),
        }


__all__ = [
    "GameMap",
    "MAX_POPULATION",
    "MINERALS",
    "World",
    "WorldPlanet",
    "WorldShip",
    "climate_population_limit",
    "max_defense",
    "max_factories",
    "max_mines",
    "read_xyplan_positions",
]
