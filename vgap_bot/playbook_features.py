"""FeatureProvider v0: playbook feature names from one turn's bot context.

The playbook vocabulary (``arena/analysis/strategy-sources/playbooks-v0.json``)
declares 65 condition features: the 14 core metrics of
:mod:`vgap_bot.strategy` plus 51 extensions.  This module maps those names onto
real data of a turn -- ``World``/``RstFile``, ``StrategyState``, owned ships
with their ``ShipTask`` -- without inventing a value when the data is not
there.

Design rules:

* an unknown name (not core, not declared by the bundle) raises
  :class:`UnknownFeature`;
* a declared feature that cannot be computed for this context raises
  :class:`FeatureUnavailable` with a human-readable reason; callers that
  evaluate rules use :meth:`FeatureProvider.resolve_many`, which collects the
  reasons instead of stopping;
* object-scope features (``planet_*``, ``role_*``, ``target_*``,
  ``ship_*``) need an object of the matching scope; without one they are
  unavailable, never zero;
* results are deterministic: no sets or unordered maps leak into the output.

The provider is read-only.  It never changes the world, a ship or a policy;
the :class:`vgap_bot.rule_engine.RuleEngine` on top of it only computes which
rules fire and which effects they would emit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import hull_roles, military, strategy
from .expansion import SHIP_CARGO_COLONISTS, SHIP_CARGO_SUPPLIES
from .model import Base, Planet, RstFile, Ship, Target
from .playbook import PlaybookBundle
from .strategy import METRICS, StrategyState, expression_metrics
from .world import World, WorldPlanet, WorldShip

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
#: The 14 features already implemented by :func:`strategy.world_metrics`.
CORE_FEATURES = frozenset(METRICS)

#: Doctrines that push the fleet toward the enemy.  ``sweep``/``patrol`` are
#: defensive-support postures, ``defend`` is pure defence.
OFFENSIVE_DOCTRINES = frozenset({"raid", "siege", "hunt"})

#: Fallback phase borders when no playbook phase is available.
DEFAULT_EARLY_END = 20
DEFAULT_MID_END = 60

#: Features that one RST turn cannot provide at all in v0, with the reason.
#: Every entry is reported as *missing*, never as a made-up default.
STATIC_MISSING: dict[str, str] = {
    "host_is_phost": (
        "the host type is not in the RST; pass FeatureContext.host_is_phost "
        "from the match configuration"
    ),
    "esb": (
        "Engine Shield Bonus is a match setting, not RST data; pass "
        "FeatureContext.esb"
    ),
    "base_idle_turns": (
        "the RST has no base history; pass FeatureContext.base_idle_turns "
        "from the decision log or the state book"
    ),
    "own_minefield_near_path": (
        "own minefields are not in the RST; pass "
        "FeatureContext.own_minefield_near_path from TRN/decision state"
    ),
}

#: Cargo codes used by the planners for colonists and supplies.  A task may
#: carry ship-cargo codes in ``load`` (0x0B..0x12), planet-cargo codes in
#: ``planet_load`` (0x19..0x1F), or the short names of ``unload``
#: (``"T"``/``"D"``/``"M"``/``"Col"``/``"S"``).
PLANET_CARGO_COLONISTS = military.PLANET_CARGO_COLONISTS
PLANET_CARGO_SUPPLIES = military.PLANET_CARGO_SUPPLIES

#: ``unload``/``load`` text keys that mean colonists or supplies.
CARGO_TEXT_KEYS: dict[str, str] = {
    "col": "colonists",
    "colonist": "colonists",
    "colonists": "colonists",
    "c": "colonists",
    "s": "supplies",
    "sup": "supplies",
    "supply": "supplies",
    "supplies": "supplies",
    "f": "fuel",
    "fuel": "fuel",
}

#: The cargo types that classify a freighter's current run.
CARGO_COLONISTS = "colonists"
CARGO_SUPPLIES = "supplies"
CARGO_FUEL = "fuel"

#: Planet native species code (``Planet.nrace`` / ``WorldPlanet.species``).
#: 0 means no natives.  Codes 1..9 follow PHost's native races; unknown codes
#: are reported as unavailable (never guessed).
NATIVE_TYPE_BY_CODE: dict[int, str] = {
    0: "none",
    1: "humanoid",
    2: "bovinoid",
    3: "reptilian",
    4: "avian",
    5: "amorphous",
    6: "insectoid",
    7: "amphibian",
    8: "ghipsoldal",
    9: "silicoid",
}

#: Task roles/owners that name a colonisation or supply run.
COLONY_ROLE_WORDS = ("colon",)
SUPPLY_ROLE_WORDS = ("supply",)
TANKER_ROLE_WORDS = ("tanker",)

#: Object-scope features grouped by the prefix of their name.
OBJECT_PREFIXES = ("planet_", "role_", "target_", "ship_")


class FeatureError(ValueError):
    """Base error of the FeatureProvider."""


class UnknownFeature(FeatureError):
    """The name is neither a core metric nor declared by the bundle."""

    def __init__(self, feature: str, known: Iterable[str] = ()):
        self.feature = feature
        self.known = tuple(known)
        hint = (
            f"; known: {', '.join(self.known)}" if self.known else ""
        )
        super().__init__(f"unknown feature '{feature}'{hint}")


class FeatureUnavailable(FeatureError):
    """The feature is declared but this context cannot provide it."""

    def __init__(self, feature: str, reason: str):
        self.feature = feature
        self.reason = reason
        super().__init__(f"feature '{feature}' is unavailable: {reason}")


# ---------------------------------------------------------------------------
# Context and object descriptors
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FeatureObject:
    """One object an object-scoped rule is evaluated for."""

    kind: str
    id: int
    actor: Any = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}" if self.kind else ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "id": self.id}


@dataclass
class FeatureContext:
    """Everything the provider may read for one turn.

    Only ``world``/``rst`` are really needed: they carry the empire, the
    planets, the ships and the contacts.  ``strategy`` adds the active phase
    and doctrine; ``tasks`` adds the planned ship roles/targets; the rest are
    values that live outside the RST (match configuration, decision log,
    state book) and are explicitly supplied instead of guessed.
    """

    world: World | None = None
    rst: RstFile | None = None
    strategy: StrategyState | None = None
    turn: int | None = None
    race: int | None = None
    phase: str | None = None
    #: Default object for object-scoped features: a ``FeatureObject`` or a
    #: ``WorldPlanet``/``WorldShip``/``Base``/``Target``/``Planet``/``Ship``.
    actor: Any = None
    #: ``ShipTask`` objects or a ``ship_id -> ShipTask`` mapping.
    tasks: Any = ()
    #: Explicit feature values; they win over every computed value.
    overrides: dict[str, Any] = field(default_factory=dict)
    host_is_phost: bool | None = None
    esb: int | None = None
    #: ``int``, or a ``base/planet id -> turns`` mapping.
    base_idle_turns: Any = None
    #: ``bool``, or a ``ship id -> bool`` mapping.
    own_minefield_near_path: Any = None
    #: Optional :class:`vgap_bot.hull_roles.HullProfile`.  Without it the
    #: provider uses the profile already loaded this turn when it belongs to
    #: the same RST directory, else it loads the game's ship list once.
    hull_profile: Any = None

    def __post_init__(self) -> None:
        if self.world is not None and self.rst is None:
            self.rst = self.world.rst

    @classmethod
    def from_world(cls, world: World, **values: Any) -> "FeatureContext":
        return cls(world=world, **values)


_UNSET = object()


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------
class FeatureProvider:
    """Resolve playbook feature names for one :class:`FeatureContext`."""

    def __init__(
        self,
        bundle: PlaybookBundle,
        context: FeatureContext | None = None,
    ):
        self.bundle = bundle
        self.context = context or FeatureContext()
        self._declared = dict(bundle.feature_vocabulary)
        self._cache: dict[tuple[str, str], Any] = {}
        self._missing: dict[tuple[str, str], str] = {}
        self._world: World | None | object = _UNSET
        self._metrics: dict[str, Any] | None = None
        self._roles: list[military.ShipRole] | None = None
        self._tasks: dict[int, Any] | None = None
        self._hull_profile: Any = _UNSET
        self._role_flags: dict[int, dict[str, bool]] = {}

    # -- registries ------------------------------------------------------
    @property
    def features(self) -> tuple[str, ...]:
        """Every known name, sorted (core metrics plus declared extensions)."""
        return tuple(sorted(CORE_FEATURES | set(self._declared)))

    def known(self, name: str) -> bool:
        return name in CORE_FEATURES or name in self._declared

    def spec(self, name: str):
        return self._declared.get(name)

    def availability(self, name: str) -> str | None:
        spec = self._declared.get(name)
        if spec is not None:
            return spec.availability
        return "global" if name in CORE_FEATURES else None

    # -- context shortcuts ----------------------------------------------
    def _rst(self) -> RstFile | None:
        if self.context.rst is not None:
            return self.context.rst
        if self.context.world is not None:
            return self.context.world.rst
        return None

    def _world_value(self) -> World | None:
        if self.context.world is not None:
            return self.context.world
        rst = self._rst()
        if rst is None:
            return None
        return World.from_rst(rst)

    def _world_or_none(self) -> World | None:
        if self._world is _UNSET:
            self._world = self._world_value()
        return self._world  # type: ignore[return-value]

    @property
    def turn(self) -> int:
        value = self._turn()
        return value if value is not None else 0

    def _turn(self) -> int | None:
        if self.context.turn is not None:
            return int(self.context.turn)
        world = self._world_or_none()
        if world is not None:
            return world.turn
        if self.context.strategy is not None:
            value = self.context.strategy.metrics.get("turn")
            if value is not None:
                return int(value)
        rst = self._rst()
        if rst is not None:
            return rst.general.turn
        return None

    @property
    def race(self) -> int | None:
        if self.context.race is not None:
            return int(self.context.race)
        world = self._world_or_none()
        if world is not None:
            return world.player
        if self.context.strategy is not None:
            return self.context.strategy.race
        rst = self._rst()
        if rst is not None and rst.general.player:
            return rst.general.player
        return None

    @property
    def phase_name(self) -> str:
        return self._phase_name() or ""

    def _phase_name(self) -> str | None:
        if self.context.phase:
            return self.context.phase
        if self.context.strategy is not None:
            return self.context.strategy.phase.name
        turn = self._turn()
        if turn is None:
            return None
        playbook = self._phase_playbook()
        early_end, mid_end = DEFAULT_EARLY_END, DEFAULT_MID_END
        if playbook is not None:
            early = playbook.phases.get("early")
            mid = playbook.phases.get("mid")
            if early is not None and early.turns is not None:
                early_end = early.turns[1]
            if mid is not None and mid.turns is not None:
                mid_end = mid.turns[1]
        if turn <= early_end:
            return "early"
        if turn <= mid_end:
            return "mid"
        return "late"

    def _phase_playbook(self):
        race = self.race
        matching = [
            playbook
            for playbook in self.bundle.playbooks
            if playbook.race is not None and playbook.race == race
        ]
        if matching:
            return matching[0]
        general = [
            playbook for playbook in self.bundle.playbooks if playbook.general
        ]
        if general:
            return general[0]
        return self.bundle.playbooks[0] if self.bundle.playbooks else None

    def _metrics_map(self) -> dict[str, Any]:
        if self._metrics is None:
            values: dict[str, Any] = {}
            if self.context.strategy is not None:
                values.update(self.context.strategy.metrics)
            world = self._world_or_none()
            if world is not None:
                values.update(strategy.world_metrics(world))
            self._metrics = values
        return self._metrics

    def _roles_list(self) -> list[military.ShipRole]:
        if self._roles is None:
            world = self._world_or_none()
            ships = world.owned_ships if world is not None else []
            self._roles = military.classify_fleet(
                entry.ship for entry in ships
            )
        return self._roles

    def _role_by_ship(self) -> dict[int, military.ShipRole]:
        return {role.ship_id: role for role in self._roles_list()}

    def _task_map(self) -> dict[int, Any]:
        if self._tasks is None:
            tasks: dict[int, Any] = {}
            raw = self.context.tasks
            if isinstance(raw, Mapping):
                tasks = {
                    int(key): value
                    for key, value in raw.items()
                    if value is not None
                }
            else:
                for task in raw or ():
                    ship_id = getattr(task, "ship_id", None)
                    if ship_id is not None:
                        tasks[int(ship_id)] = task
            self._tasks = tasks
        return self._tasks

    def task_for(self, ship_id: int):
        return self._task_map().get(ship_id)

    # -- hull profile ----------------------------------------------------
    def _profile(self):
        """The ship-list profile of this context, loaded at most once.

        ``FeatureContext.hull_profile`` wins; otherwise the profile the
        planners already loaded this turn is reused only when it describes
        the same RST directory (a stale global from another game must not
        leak in).  The last resort is :func:`hull_roles.try_load_profile`,
        which reads the cache next to the RST or analyses the ship list.
        """
        if self._hull_profile is _UNSET:
            self._hull_profile = self._load_profile()
        return self._hull_profile

    def _load_profile(self):
        explicit = self.context.hull_profile
        if explicit is not None:
            return explicit
        current = hull_roles.current_profile()
        rst = self._rst()
        if (
            current is not None
            and rst is not None
            and getattr(rst, "path", None) is not None
        ):
            source = getattr(current, "source", None)
            try:
                if source is not None and Path(source).resolve() == (
                    Path(rst.path).parent.resolve()
                ):
                    return current
            except OSError:
                pass
        source = rst if rst is not None else self._world_or_none()
        if source is None:
            return None
        return hull_roles.try_load_profile(source)

    def _hull_roles(self, hull_id: int) -> dict[str, float]:
        profile = self._profile()
        if profile is None:
            return {}
        try:
            return profile.roles(hull_id, race=self.race or 0)
        except (KeyError, TypeError, ValueError):
            return {}

    # -- object iteration ------------------------------------------------
    def objects(self, kind: str) -> tuple[FeatureObject, ...]:
        """Deterministic objects of *kind* for object-scoped rules."""
        if kind in ("global", "race", "empire", "diplomacy", ""):
            return (FeatureObject("empire", self.race or 0),)
        if kind == "fleet":
            return (FeatureObject("empire", self.race or 0),)
        if kind == "planet":
            world = self._world_or_none()
            if world is None:
                return ()
            return tuple(
                FeatureObject("planet", planet.id, planet)
                for planet in sorted(
                    world.planets.values(), key=lambda item: item.id
                )
            )
        if kind == "ship":
            world = self._world_or_none()
            if world is None:
                return ()
            return tuple(
                FeatureObject("ship", ship.id, ship)
                for ship in world.owned_ships
            )
        if kind == "target":
            rst = self._rst()
            if rst is None:
                return ()
            unique = {target.id: target for target in rst.targets}
            return tuple(
                FeatureObject("target", target.id, target)
                for target in sorted(unique.values(), key=lambda item: item.id)
            )
        if kind == "base":
            world = self._world_or_none()
            bases = (
                list(world.bases.values())
                if world is not None
                else list(self._rst().bases if self._rst() else [])
            )
            return tuple(
                FeatureObject("base", base.baseID, base)
                for base in sorted(bases, key=lambda item: item.baseID)
            )
        raise FeatureError(f"unknown object scope '{kind}'")

    # -- public resolution ----------------------------------------------
    def resolve(self, name: str, obj: FeatureObject | None = None) -> Any:
        """Value of *name* for *obj*, or raise a :class:`FeatureError`."""
        if not self.known(name):
            raise UnknownFeature(name, self.features)
        obj = self._coerce_object(obj)
        key = (name, obj.key if obj is not None else "")
        if key in self._cache:
            return self._cache[key]
        if key in self._missing:
            raise FeatureUnavailable(name, self._missing[key])
        try:
            value = self._resolve(name, obj)
        except FeatureUnavailable as error:
            self._missing[key] = error.reason
            raise
        self._cache[key] = value
        return value

    def resolve_many(
        self, names: Iterable[str], obj: FeatureObject | None = None
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Resolved values and ``name -> reason`` for the unavailable ones."""
        values: dict[str, Any] = {}
        missing: dict[str, str] = {}
        for name in names:
            try:
                values[name] = self.resolve(name, obj)
            except FeatureUnavailable as error:
                missing[name] = error.reason
        return values, missing

    def evaluate(
        self, expr: strategy.Expr, obj: FeatureObject | None = None
    ) -> tuple[Any | None, dict[str, str]]:
        """Evaluate a parsed expression, or explain which features are missing."""
        names = expression_metrics(expr)
        values, missing = self.resolve_many(names, obj)
        if missing:
            return None, missing
        try:
            return expr.evaluate(values), {}
        except (strategy.StrategyError, TypeError, ValueError, ZeroDivisionError) as error:
            return None, {"<expression>": str(error)}

    def snapshot(
        self, obj: FeatureObject | None = None
    ) -> dict[str, dict]:
        """Applicable features: resolved values and missing reasons.

        Without an object only global features are listed, so the report is
        exactly the features a global rule could use.  With an object the
        features allowed for its scope are added (planet/target/ship/base).
        """
        obj = self._coerce_object(obj)
        values, missing = self.resolve_many(self._names_for(obj), obj)
        return {"values": values, "missing": missing}

    def _coerce_object(
        self, obj: FeatureObject | None
    ) -> FeatureObject | None:
        """Use *obj* or the context actor as the object of a feature."""
        if obj is not None:
            return obj
        actor = self.context.actor
        if actor is None:
            return None
        if isinstance(actor, FeatureObject):
            return actor
        if isinstance(actor, WorldPlanet):
            return FeatureObject("planet", actor.id, actor)
        if isinstance(actor, WorldShip):
            return FeatureObject("ship", actor.id, actor)
        if isinstance(actor, Base):
            return FeatureObject("base", actor.baseID, actor)
        if isinstance(actor, Target):
            return FeatureObject("target", actor.id, actor)
        if isinstance(actor, Planet):
            return FeatureObject("planet", actor.Id, actor)
        if isinstance(actor, Ship):
            return FeatureObject("ship", actor.ID, actor)
        raise FeatureError(
            f"unsupported FeatureContext.actor type "
            f"{type(actor).__name__}"
        )

    def _names_for(self, obj: FeatureObject | None) -> tuple[str, ...]:
        if obj is None:
            return tuple(
                name
                for name in self.features
                if name in CORE_FEATURES
                or self.availability(name) == "global"
            )
        allowed = {"global"}
        if obj.kind == "planet":
            allowed.add("planet")
        elif obj.kind == "target":
            allowed.update({"planet", "target"})
        elif obj.kind == "ship":
            allowed.update({"ship", "target"})
        elif obj.kind == "base":
            allowed.add("planet")
        return tuple(
            name
            for name in self.features
            if name in CORE_FEATURES
            or self.availability(name) in allowed
        )

    # -- dispatch --------------------------------------------------------
    def _resolve(self, name: str, obj: FeatureObject | None) -> Any:
        if name in self.context.overrides:
            return self.context.overrides[name]
        availability = self.availability(name)
        if name in CORE_FEATURES or availability == "global":
            return self._resolve_global(name)
        return self._resolve_object(name, obj)

    # -- global features -------------------------------------------------
    def _resolve_global(self, name: str) -> Any:
        if name == "host_is_phost" and self.context.host_is_phost is not None:
            return bool(self.context.host_is_phost)
        if name == "esb" and self.context.esb is not None:
            return int(self.context.esb)
        metrics = self._metrics_map()
        if name in CORE_FEATURES and name in metrics:
            return metrics[name]
        if name == "turn":
            turn = self._turn()
            if turn is not None:
                return turn
        handler = getattr(self, f"_feature_{name}", None)
        if handler is not None:
            return handler()
        if name in CORE_FEATURES:
            raise FeatureUnavailable(
                name, "no World or StrategyState metrics in the context"
            )
        raise FeatureUnavailable(
            name,
            STATIC_MISSING.get(name, "not implemented by FeatureProvider v0"),
        )

    # -- context features ------------------------------------------------
    def _feature_race(self) -> int:
        race = self.race
        if race is None:
            raise FeatureUnavailable("race", "no player/race in the context")
        return race

    def _feature_in_early(self) -> bool:
        phase = self._phase_name()
        if phase is None:
            raise FeatureUnavailable(
                "in_early", "no phase and no turn to derive one"
            )
        return phase == "early"

    def _feature_in_mid(self) -> bool:
        phase = self._phase_name()
        if phase is None:
            raise FeatureUnavailable("in_mid", "no phase and no turn")
        return phase == "mid"

    def _feature_in_late(self) -> bool:
        phase = self._phase_name()
        if phase is None:
            raise FeatureUnavailable("in_late", "no phase and no turn")
        return phase == "late"

    def _feature_doctrine_is_offensive(self) -> bool:
        if self.context.strategy is None:
            raise FeatureUnavailable(
                "doctrine_is_offensive",
                "no StrategyState in the context",
            )
        return self.context.strategy.doctrine in OFFENSIVE_DOCTRINES

    # -- fleet features --------------------------------------------------
    def _feature_ship_limit_pct(self) -> float:
        world = self._world_or_none()
        if world is None:
            raise FeatureUnavailable(
                "ship_limit_pct", "no World in the context"
            )
        limit = world.ship_limit
        if limit <= 0:
            return 0.0
        # Deliberately not clamped: a fleet above the limit must stay > 1.
        return round(len(world.owned_ships) / float(limit), 4)

    def _fleet_count(self, predicate) -> int:
        return sum(1 for role in self._roles_list() if predicate(role))

    def _feature_fleet_scout_count(self) -> int:
        return self._fleet_count(lambda role: role.role == "scout")

    def _feature_fleet_escort_count(self) -> int:
        return self._fleet_count(lambda role: role.role == "escort")

    def _feature_fleet_cruiser_count(self) -> int:
        return self._fleet_count(lambda role: role.role == "cruiser")

    def _feature_fleet_capital_count(self) -> int:
        return self._fleet_count(lambda role: role.role == "capital")

    def _feature_fleet_carrier_count(self) -> int:
        return self._fleet_count(lambda role: role.role == "carrier")

    def _feature_fleet_minelayer_count(self) -> int:
        return self._fleet_count(lambda role: role.role == "minelayer")

    def _feature_fleet_sweeper_count(self) -> int:
        return self._fleet_count(lambda role: role.can_sweep)

    def _feature_fleet_alchemy_count(self) -> int:
        return self._fleet_count(lambda role: role.is_alchemy)

    def _feature_fleet_refinery_count(self) -> int:
        return self._fleet_count(lambda role: role.is_refinery)

    def _feature_fleet_terraform_count(self) -> int:
        return self._fleet_count(lambda role: role.terraforms)

    def _fleet_role_count(self, feature: str) -> int:
        """Owned ships whose ``role_*`` feature is true (same rule)."""
        world = self._world_or_none()
        if world is None:
            raise FeatureUnavailable(feature, "no World in the context")
        return sum(
            1
            for entry in world.owned_ships
            if self._role_flags_for(entry.ship)[feature]
        )

    def _feature_fleet_colony_freighter_count(self) -> int:
        return self._fleet_role_count("role_colony_freighter")

    def _feature_fleet_supply_freighter_count(self) -> int:
        return self._fleet_role_count("role_supply_freighter")

    def _feature_fleet_tanker_count(self) -> int:
        return self._fleet_role_count("role_tanker")

    def _feature_fleet_dry_count(self) -> int:
        world = self._world_or_none()
        if world is None:
            raise FeatureUnavailable("fleet_dry_count", "no World")
        return sum(1 for ship in world.owned_ships if ship.ship.eleN < 1)

    def _feature_fleet_fuel_ratio(self) -> float:
        world = self._world_or_none()
        if world is None:
            raise FeatureUnavailable("fleet_fuel_ratio", "no World")
        ships = [entry.ship for entry in world.owned_ships]
        if not ships:
            # An empty fleet has no fuel problem; 0.0 would read as "all dry".
            return 1.0
        fuel = sum(ship.eleN for ship in ships)
        tank = sum(max(1, military.fuel_tank(ship)) for ship in ships)
        return round(fuel / float(tank), 4)

    def _feature_fleet_free_colony_targets(self) -> int:
        world = self._world_or_none()
        if world is None:
            raise FeatureUnavailable(
                "fleet_free_colony_targets", "no World"
            )
        # RST only lists known planets, so this is a lower bound.
        return sum(1 for planet in world.planets.values() if planet.owner == 0)

    def _feature_fleet_low_warp_count(self) -> int:
        world = self._world_or_none()
        if world is None:
            raise FeatureUnavailable("fleet_low_warp_count", "no World")
        weak = military.TANKER_TOW_WEAK_ENGINE
        return sum(1 for entry in world.owned_ships if entry.ship.eng <= weak)

    # -- empire features -------------------------------------------------
    def _owned_planets(self) -> list[WorldPlanet]:
        world = self._world_or_none()
        return world.owned_planets if world is not None else []

    def _feature_empire_factories_ratio(self) -> float:
        planets = self._owned_planets()
        total = sum(planet.factories for planet in planets)
        cap = sum(planet.factory_cap for planet in planets)
        return round(total / float(cap), 4) if cap else 0.0

    def _feature_empire_mines_ratio(self) -> float:
        planets = self._owned_planets()
        total = sum(planet.mines for planet in planets)
        cap = sum(planet.mine_cap for planet in planets)
        return round(total / float(cap), 4) if cap else 0.0

    def _feature_enemy_carrier_detected(self) -> bool:
        rst = self._rst()
        if rst is None:
            raise FeatureUnavailable("enemy_carrier_detected", "no RST")
        world = self._world_or_none()
        player = self.race or 0
        for target in rst.targets:
            owner = target.owner
            friendly = (
                world.is_friendly(owner)
                if world is not None
                else owner in (0, player)
            )
            if friendly or target.hull <= 0:
                continue
            if military.is_carrier(target.hull):
                return True
        return False

    # -- object features -------------------------------------------------
    def _resolve_object(self, name: str, obj: FeatureObject | None) -> Any:
        if obj is None:
            raise FeatureUnavailable(
                name,
                f"feature is {self.availability(name)}-scoped and no object "
                "was given",
            )
        if name.startswith("planet_"):
            if obj.kind not in ("planet", "target", "base"):
                raise FeatureUnavailable(
                    name, f"planet feature on a {obj.kind} object"
                )
            planet = self._planet_of(obj)
            if planet is None:
                raise FeatureUnavailable(
                    name, "no planet record for this object"
                )
            return self._planet_feature(name, planet, obj)
        if name.startswith("role_") or name.startswith("ship_"):
            if obj.kind != "ship":
                raise FeatureUnavailable(
                    name, f"ship feature on a {obj.kind} object"
                )
            ship = self._ship_of(obj)
            if ship is None:
                raise FeatureUnavailable(
                    name, "no ship record for this object"
                )
            return self._ship_feature(name, ship, obj)
        if name.startswith("target_"):
            if obj.kind not in ("target", "ship", "planet", "base"):
                raise FeatureUnavailable(
                    name, f"target feature on a {obj.kind} object"
                )
            return self._target_feature(name, obj)
        if name == "base_idle_turns":
            if obj.kind not in ("planet", "base"):
                raise FeatureUnavailable(
                    name, f"base feature on a {obj.kind} object"
                )
            return self._base_idle_turns(obj)
        if name == "own_minefield_near_path":
            if obj.kind != "ship":
                raise FeatureUnavailable(
                    name, f"ship feature on a {obj.kind} object"
                )
            return self._own_minefield_near_path(obj)
        raise FeatureUnavailable(
            name,
            STATIC_MISSING.get(name, "not implemented by FeatureProvider v0"),
        )

    def _actor(self, obj: FeatureObject) -> Any:
        return obj.actor if obj.actor is not None else obj.id

    def _planet_of(self, obj: FeatureObject) -> WorldPlanet | None:
        actor = self._actor(obj)
        world = self._world_or_none()
        if isinstance(actor, WorldPlanet):
            return actor
        if isinstance(actor, Planet):
            if world is not None and actor.Id in world.planets:
                return world.planets[actor.Id]
            return WorldPlanet(planet=actor)
        if isinstance(actor, Base):
            if world is not None and actor.baseID in world.planets:
                return world.planets[actor.baseID]
            rst_planet = self._planet_record(actor.baseID)
            return WorldPlanet(planet=rst_planet) if rst_planet else None
        if isinstance(actor, Target):
            if actor.hull != 0:
                # A ship contact id may collide with a planet id.
                return None
            record = self._planet_record(actor.id)
            if record is None:
                return None
            if world is not None and record.Id in world.planets:
                return world.planets[record.Id]
            return WorldPlanet(planet=record)
        if isinstance(actor, int):
            if world is not None and actor in world.planets:
                return world.planets[actor]
            record = self._planet_record(actor)
            return WorldPlanet(planet=record) if record else None
        return None

    def _planet_record(self, planet_id: int) -> Planet | None:
        rst = self._rst()
        if rst is None:
            return None
        return next((p for p in rst.planets if p.Id == planet_id), None)

    def _ship_of(self, obj: FeatureObject) -> Ship | None:
        actor = self._actor(obj)
        world = self._world_or_none()
        if isinstance(actor, WorldShip):
            return actor.ship
        if isinstance(actor, Ship):
            return actor
        if isinstance(actor, int) and world is not None:
            entry = world.ships.get(actor)
            return entry.ship if entry is not None else None
        return None

    def _target_for(self, obj: FeatureObject) -> Target | None:
        actor = self._actor(obj)
        rst = self._rst()
        if isinstance(actor, Target):
            return actor
        if isinstance(actor, (WorldPlanet, Planet, Base)):
            planet = self._planet_of(obj)
            if planet is None:
                return None
            return Target(
                id=planet.id, owner=planet.owner, hull=0
            )
        if isinstance(actor, (WorldShip, Ship)):
            ship = self._ship_of(obj)
            if ship is None or rst is None:
                return None
            target_id = 0
            task = self.task_for(ship.ID)
            if task is not None:
                target_id = int(getattr(task, "target_id", 0) or 0)
            if not target_id:
                target_id = int(getattr(ship, "iTarget", 0) or 0)
            if not target_id:
                return None
            found = next(
                (t for t in rst.targets if t.id == target_id), None
            )
            if found is not None:
                return found
            # A task may point directly at a planet that is not a contact.
            world = self._world_or_none()
            if world is not None and target_id in world.planets:
                planet = world.planets[target_id]
                return Target(id=planet.id, owner=planet.owner, hull=0)
            return None
        return None

    # -- planet features ------------------------------------------------
    def _planet_feature(
        self, name: str, planet: WorldPlanet, obj: FeatureObject
    ) -> Any:
        if name == "planet_owned":
            player = self.race
            if player is None:
                raise FeatureUnavailable(
                    "planet_owned", "no player/race in the context"
                )
            return planet.owner == player
        if name == "planet_population":
            return planet.population
        if name == "planet_has_natives":
            return planet.natives > 0
        if name == "planet_natives_population":
            return planet.natives
        if name == "planet_happiness":
            return planet.happiness
        if name == "planet_climate":
            return planet.temperature
        if name == "planet_defense":
            return planet.defposts
        if name == "planet_factories":
            return planet.factories
        if name == "planet_mines":
            return planet.mines
        if name == "planet_has_base":
            actor = self._actor(obj)
            if isinstance(actor, Base):
                return actor.pNum == (self.race or 0)
            return planet.has_base
        if name == "planet_mineral_total":
            return planet.mineral_wealth
        if name == "planet_native_type":
            code = int(planet.species)
            native_type = NATIVE_TYPE_BY_CODE.get(code)
            if native_type is None:
                raise FeatureUnavailable(
                    name,
                    f"unknown native species code {code} (expected 0..9)",
                )
            return native_type
        raise FeatureUnavailable(
            name, STATIC_MISSING.get(name, "not a planet feature")
        )

    # -- ship roles ------------------------------------------------------
    def _role_flags_for(self, ship: Ship) -> dict[str, bool]:
        """Current colony/supply/tanker role of one ship (multi-role).

        The flags are the single source of both the ship-scoped features and
        the fleet counters, so ``role_X`` is true exactly when the matching
        ``fleet_X_count`` counts the ship.
        """
        cached = self._role_flags.get(ship.ID)
        if cached is None:
            cached = self._classify_roles(ship, self.task_for(ship.ID))
            self._role_flags[ship.ID] = cached
        return cached

    @staticmethod
    def _role_text(task) -> str:
        return " ".join(
            str(getattr(task, name, "") or "")
            for name in ("role", "assigned_role", "owner")
        ).lower()

    @staticmethod
    def _cargo_types(mapping: Any) -> frozenset[str]:
        """Cargo kinds a ``load``/``planet_load``/``unload`` mapping names."""
        if not isinstance(mapping, Mapping):
            return frozenset()
        found: set[str] = set()
        for key, value in mapping.items():
            try:
                amount = int(value)
            except (TypeError, ValueError):
                amount = 1 if value else 0
            if amount <= 0:
                continue
            if isinstance(key, str):
                kind = CARGO_TEXT_KEYS.get(key.strip().lower())
            else:
                try:
                    code = int(key)
                except (TypeError, ValueError):
                    continue
                if code in (SHIP_CARGO_COLONISTS, PLANET_CARGO_COLONISTS):
                    kind = CARGO_COLONISTS
                elif code in (SHIP_CARGO_SUPPLIES, PLANET_CARGO_SUPPLIES):
                    kind = CARGO_SUPPLIES
                elif code == 0x0B:  # expansion.SHIP_CARGO_FUEL
                    kind = CARGO_FUEL
                else:
                    kind = None
            if kind is not None:
                found.add(kind)
        return frozenset(found)

    def _classify_roles(self, ship: Ship, task: Any) -> dict[str, bool]:
        cargo: set[str] = set()
        text = ""
        mission = 0
        if task is not None:
            for name in ("load", "planet_load", "unload"):
                cargo |= self._cargo_types(getattr(task, name, None))
            text = self._role_text(task)
            mission = int(getattr(task, "mission", 0) or 0)
        role = military.classify_ship(ship)
        cargo_hull = role.role in ("freighter", "transport") or role.cargo > 0
        # A task's explicit cargo codes are decisive.  Without one, colonists
        # on board are unambiguous, while supplies only classify a cargo hull
        # (a warship may carry supplies for its own base).
        colonists = (
            CARGO_COLONISTS in cargo
            or ship.col > 0
            or mission == military.MISSION_COLONIZE
            or any(word in text for word in COLONY_ROLE_WORDS)
        )
        supplies = (
            CARGO_SUPPLIES in cargo
            or (cargo_hull and ship.eleS > 0)
            or any(word in text for word in SUPPLY_ROLE_WORDS)
        )
        return {
            "role_colony_freighter": colonists,
            "role_supply_freighter": supplies,
            "role_tanker": self._is_tanker(ship, task, role),
        }

    def _is_tanker(
        self, ship: Ship, task: Any, role: military.ShipRole
    ) -> bool:
        """Fuel-transfer duty, or a dedicated fuel-carrier hull.

        Task evidence is authoritative: a giver/tug half of a tanker pair, an
        explicit ``fuel_give``, or a tanker-owned task that is not the dry
        receiver.  Without such a task only an unarmed cargo hull whose fuel
        tank dominates its hold and the profile's transport/colonizer scores
        counts as a tanker -- the profile's ``tanker`` score alone is a
        relative rank (nearly every hull passes ``ROLE_MIN_SCORE``), so it is
        a confirmation, never the whole decision.
        """
        tank = military.fuel_tank(ship)
        if task is not None:
            pair = str(getattr(task, "pair_role", "") or "").lower()
            text = self._role_text(task)
            if pair in ("giver", "tug"):
                return True
            if getattr(task, "fuel_give", None) is not None:
                return True
            if (
                any(word in text for word in TANKER_ROLE_WORDS)
                and pair != "receiver"
                and tank >= military.TANKER_MIN_TANK
            ):
                return True
        if tank < military.TANKER_MIN_TANK:
            return False
        if role.role not in ("freighter", "transport"):
            return False
        if role.cargo >= tank:
            return False
        scores = self._hull_roles(ship.hull)
        if not scores:
            return False
        tanker = scores.get("tanker", 0.0)
        return (
            tanker >= hull_roles.ROLE_MIN_SCORE
            and tanker >= scores.get("transport", 0.0)
            and tanker >= scores.get("colonizer", 0.0)
        )

    # -- ship features --------------------------------------------------
    def _ship_feature(
        self, name: str, ship: Ship, obj: FeatureObject
    ) -> Any:
        role = military.classify_ship(ship)
        task = self.task_for(ship.ID)
        task_role = ""
        if task is not None:
            task_role = (
                getattr(task, "assigned_role", "")
                or getattr(task, "role", "")
                or ""
            )
        if name == "role_scout":
            return role.role == "scout" or task_role == "scout"
        if name == "role_freighter":
            return role.role in ("freighter", "transport") or task_role in (
                "freighter",
                "transport",
                "logistics",
            )
        if name == "role_terraform":
            return role.terraforms or task_role == "terraform"
        if name == "ship_cargo_capacity":
            return role.cargo
        if name == "ship_max_warp":
            # engspec.dat has no max-warp field and PHost accepts warp 9 for
            # every engine, so this is the engine class (1..9), not a cap.
            return min(9, max(0, int(ship.eng)))
        if name in (
            "role_colony_freighter",
            "role_supply_freighter",
            "role_tanker",
        ):
            return self._role_flags_for(ship)[name]
        raise FeatureUnavailable(
            name, STATIC_MISSING.get(name, "not a ship feature")
        )

    # -- target features ------------------------------------------------
    def _target_feature(self, name: str, obj: FeatureObject) -> Any:
        target = self._target_for(obj)
        if name == "target_is_planet":
            actor = self._actor(obj)
            if isinstance(actor, (WorldPlanet, Planet, Base)):
                return True
            if target is None:
                raise FeatureUnavailable(
                    "target_is_planet", "no target for this object"
                )
            return target.hull == 0
        if name == "target_has_fuel":
            actor = self._actor(obj)
            planet = self._planet_of(obj)
            if planet is not None and isinstance(
                actor, (WorldPlanet, Planet, Base)
            ):
                return self._planet_has_fuel(planet)
            if target is None:
                raise FeatureUnavailable(
                    "target_has_fuel", "no target for this object"
                )
            if target.hull != 0:
                # A ship target is not a fuel source; the feature asks about
                # a planet.
                return False
            record = self._planet_record(target.id)
            if record is None:
                raise FeatureUnavailable(
                    "target_has_fuel",
                    f"target planet {target.id} is not in the RST",
                )
            world = self._world_or_none()
            planet = (
                world.planets.get(record.Id)
                if world is not None
                else WorldPlanet(planet=record)
            )
            if planet is None:
                raise FeatureUnavailable(
                    "target_has_fuel",
                    f"target planet {target.id} is not in the world",
                )
            return self._planet_has_fuel(planet)
        raise FeatureUnavailable(
            name, STATIC_MISSING.get(name, "not a target feature")
        )

    @staticmethod
    def _planet_has_fuel(planet: WorldPlanet) -> bool:
        return planet.mined("N") > 0

    # -- state-book features --------------------------------------------
    def _object_id_for_state(self, obj: FeatureObject) -> int:
        actor = self._actor(obj)
        if isinstance(actor, Base):
            return actor.baseID
        if isinstance(actor, (WorldShip, Ship)):
            return int(getattr(actor, "ID", getattr(actor, "id", 0)) or 0)
        if isinstance(actor, Target):
            return actor.id
        if isinstance(actor, int):
            return actor
        return obj.id

    def _scalar_or_mapping(self, value: Any, key: int) -> Any:
        if value is None:
            return _UNSET
        if isinstance(value, Mapping):
            return value.get(key, _UNSET)
        return value

    def _base_idle_turns(self, obj: FeatureObject) -> int:
        planet = self._planet_of(obj)
        actor = self._actor(obj)
        if isinstance(actor, Base):
            has_own_base = actor.pNum == (self.race or 0)
        else:
            # No base (or not ours) means no idle base: 0 is exact, not a
            # guess.  Only an owned base needs the decision-log history.
            has_own_base = planet is not None and planet.has_base
        if not has_own_base:
            return 0
        key = self._object_id_for_state(obj)
        value = self._scalar_or_mapping(
            self.context.base_idle_turns, key
        )
        if value is _UNSET:
            raise FeatureUnavailable(
                "base_idle_turns", STATIC_MISSING["base_idle_turns"]
            )
        return int(value)

    def _own_minefield_near_path(self, obj: FeatureObject) -> bool:
        key = self._object_id_for_state(obj)
        value = self._scalar_or_mapping(
            self.context.own_minefield_near_path, key
        )
        if value is _UNSET:
            raise FeatureUnavailable(
                "own_minefield_near_path",
                STATIC_MISSING["own_minefield_near_path"],
            )
        return bool(value)


__all__ = [
    "CORE_FEATURES",
    "DEFAULT_EARLY_END",
    "DEFAULT_MID_END",
    "FeatureContext",
    "FeatureError",
    "FeatureObject",
    "FeatureProvider",
    "FeatureUnavailable",
    "OBJECT_PREFIXES",
    "OFFENSIVE_DOCTRINES",
    "STATIC_MISSING",
    "UnknownFeature",
]
