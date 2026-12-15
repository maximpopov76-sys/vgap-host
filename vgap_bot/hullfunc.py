"""Hull special functions read from the game's ``HULLFUNC.TXT``.

A ship list is more than the five ``.DAT`` files: the special abilities of
the hulls (cloaking, alchemy, terraforming, ram scoop, chunneling, ...) live
in ``HULLFUNC.TXT``.  The standard hull numbers are only a convention -- a
custom list is free to put ``Cloak`` on hull 4 instead of hull 21 -- so the
bot must not hard-code hull numbers for these abilities.

The parser follows PHost's ``HULLFUNC.PAS`` (the same code VPA uses):

* ``Hull = ...`` accepts ``*`` (every hull), comma separated numbers,
  ``first-last`` ranges and hull names (a case-insensitive prefix);
* ``Function = ...`` is a number or a name prefix (``Cloak``, ``Alch``...);
* ``RacesAllowed``/``PlayersAllowed`` build a race mask (``+``, ``-``,
  ``+3``, ``-5``, ...);
* ``Initialize = Default`` reloads the PHost default abilities and
  ``Initialize = Clear`` empties the table;
* comments start with ``#`` and ``% HULLFUNC`` selects the section in a
  combined ``shiplist.txt``.

When no file is present the PHost defaults are used, exactly like VPA does
(``DefaultInit``).  A file that is present replaces the table: PHost starts
from an empty list and only ``Initialize = Default`` brings the defaults
back.  This matters because a partial file without ``Init`` must not keep
abilities that the list does not have.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

# ---------------------------------------------------------------------------
# Basic function ids (same numbering as PHost / HULLFUNC.PAS)
# ---------------------------------------------------------------------------
FUNC_ALCHEMY = 0
FUNC_REFINERY = 1
FUNC_ADVANCED_REFINERY = 2
FUNC_HEATS_TO_50 = 3
FUNC_COOLS_TO_50 = 4
FUNC_HEATS_TO_100 = 5
FUNC_HYPERDRIVE = 6
FUNC_GRAVITONIC = 7
FUNC_SCANS_ALL_WORMHOLES = 8
FUNC_GAMBLING = 9
FUNC_ANTI_CLOAK = 10
FUNC_IMPERIAL_ASSAULT = 11
FUNC_CHUNNELING = 12
FUNC_RAMSCOOP = 13
FUNC_FULL_BIOSCAN = 14
FUNC_ADVANCED_CLOAK = 15
FUNC_CLOAK = 16
FUNC_BIOSCAN = 17
FUNC_GLORY_DEVICE_LOW = 18
FUNC_GLORY_DEVICE_HIGH = 19
FUNC_UNCLONABLE = 20
FUNC_CLONE_ONCE = 21
FUNC_UNGIVEABLE = 22
FUNC_GIVE_ONCE = 23
FUNC_LEVEL2_TOW = 24
FUNC_TOW = 25
FUNC_CHUNNEL_SELF = 26
FUNC_CHUNNEL_OTHERS = 27
FUNC_CHUNNEL_TARGET = 28
FUNC_PLANET_IMMUNITY = 29
FUNC_ORE_CONDENSER = 30
FUNC_BOARDING = 31
FUNC_ANTI_CLOAK_IMMUNITY = 32
FUNC_ACADEMY = 33
FUNC_REPAIRS = 34
FUNC_FULL_WEAPONRY = 35
FUNC_HARDENED_ENGINES = 36
FUNC_COMMANDER = 37
FUNC_ION_SHIELD = 38
FUNC_HARDENED_CLOAK = 39
FUNC_ADVANCED_ANTI_CLOAK = 40

NUM_FUNCTIONS = 40

#: PHost's names for the basic functions (index = function id).
FUNCTION_NAMES: dict[int, str] = {
    FUNC_ALCHEMY: "Alchemy",
    FUNC_REFINERY: "Refinery",
    FUNC_ADVANCED_REFINERY: "AdvancedRefinery",
    FUNC_HEATS_TO_50: "HeatsTo50",
    FUNC_COOLS_TO_50: "CoolsTo50",
    FUNC_HEATS_TO_100: "HeatsTo100",
    FUNC_HYPERDRIVE: "Hyperdrive",
    FUNC_GRAVITONIC: "Gravitonic",
    FUNC_SCANS_ALL_WORMHOLES: "ScansAllWormholes",
    FUNC_GAMBLING: "Gambling",
    FUNC_ANTI_CLOAK: "AntiCloak",
    FUNC_IMPERIAL_ASSAULT: "ImperialAssault",
    FUNC_CHUNNELING: "Chunneling",
    FUNC_RAMSCOOP: "Ramscoop",
    FUNC_FULL_BIOSCAN: "FullBioscan",
    FUNC_ADVANCED_CLOAK: "AdvancedCloak",
    FUNC_CLOAK: "Cloak",
    FUNC_BIOSCAN: "Bioscan",
    FUNC_GLORY_DEVICE_LOW: "GloryDeviceLowDamage",
    FUNC_GLORY_DEVICE_HIGH: "GloryDeviceHighDamage",
    FUNC_UNCLONABLE: "Unclonable",
    FUNC_CLONE_ONCE: "CloneOnce",
    FUNC_UNGIVEABLE: "Ungiveable",
    FUNC_GIVE_ONCE: "GiveOnce",
    FUNC_LEVEL2_TOW: "Level2Tow",
    FUNC_TOW: "Tow",
    FUNC_CHUNNEL_SELF: "ChunnelSelf",
    FUNC_CHUNNEL_OTHERS: "ChunnelOthers",
    FUNC_CHUNNEL_TARGET: "ChunnelTarget",
    FUNC_PLANET_IMMUNITY: "PlanetImmunity",
    FUNC_ORE_CONDENSER: "OreCondenser",
    FUNC_BOARDING: "Boarding",
    FUNC_ANTI_CLOAK_IMMUNITY: "AntiCloakImmunity",
    FUNC_ACADEMY: "Academy",
    FUNC_REPAIRS: "Repairs",
    FUNC_FULL_WEAPONRY: "FullWeaponry",
    FUNC_HARDENED_ENGINES: "HardenedEngines",
    FUNC_COMMANDER: "Commander",
    FUNC_ION_SHIELD: "IonShield",
    FUNC_HARDENED_CLOAK: "HardenedCloak",
    FUNC_ADVANCED_ANTI_CLOAK: "AdvancedAntiCloak",
}

FUNCTION_IDS: dict[str, int] = {
    name.lower(): function for function, name in FUNCTION_NAMES.items()
}

#: Functions that make a hull able to hide.
CLOAK_FUNCTIONS = frozenset({FUNC_CLOAK, FUNC_ADVANCED_CLOAK, FUNC_HARDENED_CLOAK})
#: Functions that turn a hull into an economic support ship.
ECONOMY_FUNCTIONS = frozenset(
    {FUNC_ALCHEMY, FUNC_REFINERY, FUNC_ADVANCED_REFINERY}
)
#: Functions that terraform a planet.
TERRAFORM_FUNCTIONS = frozenset(
    {FUNC_HEATS_TO_50, FUNC_COOLS_TO_50, FUNC_HEATS_TO_100}
)
#: Functions that move a ship without normal fuel.
TRAVEL_FUNCTIONS = frozenset(
    {FUNC_HYPERDRIVE, FUNC_RAMSCOOP, FUNC_CHUNNELING, FUNC_CHUNNEL_SELF}
)

ALL_LEVELS = (1 << 11) - 1
#: Bits 1..11: one per player/race (bit 0 is unused, like in PHost).
ALL_PLAYERS = (1 << 12) - 2


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class HullFunction:
    """One function assigned to one hull, with its restrictions."""

    function: int
    race_mask: int = ALL_PLAYERS
    assigned_to: str = "hull"
    level_mask: int = ALL_LEVELS

    @property
    def name(self) -> str:
        return FUNCTION_NAMES.get(self.function, str(self.function))

    def available_to(self, race: int = 0) -> bool:
        if self.race_mask == 0:
            return False
        if race <= 0:
            return True
        return bool(self.race_mask & (1 << race))


class HullFunctions:
    """Functions assigned to hulls, indexed by hull id.

    The class is mutable on purpose: :mod:`vgap_bot.military` keeps one
    global instance that follows the ship list of the current game (like
    ``HULLS``), and :func:`vgap_bot.military.shiplist_from` restores it.
    """

    def __init__(
        self, assignments: Mapping[int, Iterable[HullFunction]] | None = None
    ) -> None:
        self._hulls: dict[int, dict[int, HullFunction]] = {}
        if assignments:
            for hull, entries in assignments.items():
                for entry in entries:
                    self.add(
                        hull,
                        entry.function,
                        entry.race_mask,
                        assigned_to=entry.assigned_to,
                        level_mask=entry.level_mask,
                    )

    # -- lifecycle ------------------------------------------------------
    def copy(self) -> "HullFunctions":
        clone = HullFunctions()
        for hull, entries in self._hulls.items():
            clone._hulls[hull] = dict(entries)
        return clone

    def clear(self) -> None:
        self._hulls.clear()

    def replace(self, other: "HullFunctions") -> None:
        self.clear()
        for hull, entries in other._hulls.items():
            self._hulls[hull] = dict(entries)

    # -- building -------------------------------------------------------
    def add(
        self,
        hull: int,
        function: int,
        race_mask: int = ALL_PLAYERS,
        *,
        assigned_to: str = "hull",
        level_mask: int = ALL_LEVELS,
    ) -> None:
        """Add *function* to *hull*, merging the race mask (PHost style)."""
        if hull <= 0 or not 0 <= function <= NUM_FUNCTIONS:
            return
        entries = self._hulls.setdefault(hull, {})
        current = entries.get(function)
        mask = (current.race_mask if current is not None else 0) | (
            race_mask & ALL_PLAYERS
        )
        if mask == 0:
            entries.pop(function, None)
            if not entries:
                self._hulls.pop(hull, None)
            return
        entries[function] = HullFunction(
            function=function,
            race_mask=mask,
            assigned_to=current.assigned_to if current is not None else assigned_to,
            level_mask=(
                (current.level_mask | level_mask) & ALL_LEVELS
                if current is not None
                else level_mask & ALL_LEVELS
            ),
        )

    def remove_races(self, hull: int, function: int, race_mask: int) -> None:
        entries = self._hulls.get(hull)
        if not entries or function not in entries:
            return
        current = entries[function]
        mask = current.race_mask & ~race_mask & ALL_PLAYERS
        if mask:
            entries[function] = HullFunction(
                function, mask, current.assigned_to, current.level_mask
            )
        else:
            del entries[function]
            if not entries:
                del self._hulls[hull]

    # -- queries --------------------------------------------------------
    def hulls(self) -> tuple[int, ...]:
        return tuple(sorted(self._hulls))

    def assignments(
        self, hull: int, race: int = 0
    ) -> tuple[HullFunction, ...]:
        entries = self._hulls.get(hull, {})
        return tuple(
            entry
            for function in sorted(entries)
            if (entry := entries[function]).available_to(race)
        )

    def functions(self, hull: int, race: int = 0) -> frozenset[int]:
        return frozenset(
            entry.function for entry in self.assignments(hull, race)
        )

    def has(self, hull: int, function: int, race: int = 0) -> bool:
        return function in self.functions(hull, race)

    def has_any(
        self, hull: int, functions: Iterable[int], race: int = 0
    ) -> bool:
        present = self.functions(hull, race)
        return any(function in present for function in functions)

    def race_mask(self, hull: int, function: int) -> int:
        entry = self._hulls.get(hull, {}).get(function)
        return entry.race_mask if entry is not None else 0

    def hulls_with(self, function: int, race: int = 0) -> set[int]:
        return {
            hull
            for hull in self._hulls
            if self.has(hull, function, race)
        }

    # -- named predicates ----------------------------------------------
    def is_cloaker(self, hull: int, race: int = 0) -> bool:
        return self.has_any(hull, CLOAK_FUNCTIONS, race)

    def has_advanced_cloak(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_ADVANCED_CLOAK, race)

    def is_terraformer(self, hull: int, race: int = 0) -> bool:
        return self.has_any(hull, TERRAFORM_FUNCTIONS, race)

    def is_alchemy(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_ALCHEMY, race)

    def is_refinery(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_REFINERY, race)

    def is_advanced_refinery(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_ADVANCED_REFINERY, race)

    def is_support_hull(self, hull: int, race: int = 0) -> bool:
        return self.has_any(hull, ECONOMY_FUNCTIONS, race)

    def is_ramscoop(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_RAMSCOOP, race)

    def is_chunneler(self, hull: int, race: int = 0) -> bool:
        return self.has_any(
            hull,
            (
                FUNC_CHUNNELING,
                FUNC_CHUNNEL_SELF,
                FUNC_CHUNNEL_OTHERS,
                FUNC_CHUNNEL_TARGET,
            ),
            race,
        )

    def has_imperial_assault(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_IMPERIAL_ASSAULT, race)

    def has_glory_device(self, hull: int, race: int = 0) -> bool:
        return self.has_any(
            hull,
            (FUNC_GLORY_DEVICE_LOW, FUNC_GLORY_DEVICE_HIGH),
            race,
        )

    def has_bioscan(self, hull: int, race: int = 0) -> bool:
        return self.has_any(
            hull, (FUNC_BIOSCAN, FUNC_FULL_BIOSCAN), race
        )

    def is_anti_cloak(self, hull: int, race: int = 0) -> bool:
        return self.has_any(
            hull, (FUNC_ANTI_CLOAK, FUNC_ADVANCED_ANTI_CLOAK), race
        )

    def has_hyperdrive(self, hull: int, race: int = 0) -> bool:
        return self.has(hull, FUNC_HYPERDRIVE, race)

    def __len__(self) -> int:
        return len(self._hulls)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HullFunctions):
            return NotImplemented
        return self._hulls == other._hulls

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"HullFunctions({len(self._hulls)} hulls)"


# ---------------------------------------------------------------------------
# PHost defaults (HULLFUNC.PAS: LoadDefaultHullfuncs)
# ---------------------------------------------------------------------------
#: Hull -> functions of the PHost default hull function list.
DEFAULT_ASSIGNMENTS: dict[int, tuple[int, ...]] = {
    3: (FUNC_HEATS_TO_50, FUNC_SCANS_ALL_WORMHOLES),
    7: (FUNC_ANTI_CLOAK,),
    8: (FUNC_COOLS_TO_50,),
    9: (FUNC_BIOSCAN,),
    29: (FUNC_ADVANCED_CLOAK,),
    31: (FUNC_ADVANCED_CLOAK,),
    39: (FUNC_GLORY_DEVICE_HIGH,),
    41: (FUNC_GLORY_DEVICE_LOW,),
    42: (FUNC_GAMBLING,),
    44: (FUNC_GRAVITONIC,),
    45: (FUNC_GRAVITONIC,),
    46: (FUNC_GRAVITONIC,),
    51: (FUNC_HYPERDRIVE,),
    56: (FUNC_CHUNNELING,),
    64: (FUNC_HEATS_TO_100,),
    69: (FUNC_IMPERIAL_ASSAULT,),
    77: (FUNC_HYPERDRIVE,),
    84: (FUNC_FULL_BIOSCAN,),
    87: (FUNC_HYPERDRIVE,),
    96: (FUNC_RAMSCOOP, FUNC_BIOSCAN),
    97: (FUNC_ADVANCED_REFINERY,),
    104: (FUNC_REFINERY,),
    105: (FUNC_ALCHEMY,),
}

#: Hulls that have a cloaking device by default (PHost's cloakers array).
DEFAULT_CLOAKERS: tuple[int, ...] = (
    21, 22, 25, 26, 27, 28, 32, 33, 36, 38, 43, 44, 45, 46, 47,
)


def default_hull_functions(hull_count: int | None = None) -> HullFunctions:
    """The PHost default abilities (``Initialize = Default``).

    *hull_count* limits the table to hulls that actually exist in the ship
    list; ``None`` keeps every default hull (the standard list has 105).
    """

    def wanted(hull: int) -> bool:
        return hull_count is None or hull <= hull_count

    result = HullFunctions()
    for hull, functions in DEFAULT_ASSIGNMENTS.items():
        if not wanted(hull):
            continue
        for function in functions:
            result.add(hull, function)
    for hull in DEFAULT_CLOAKERS:
        if wanted(hull):
            result.add(hull, FUNC_CLOAK)
    return result


# The name is also exported as a ready-made table for callers that just want
# the standard abilities without touching the ship list.
BUILTIN_HULL_FUNCTIONS = default_hull_functions()


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
@dataclass
class _ParserState:
    hulls: set[int] = field(default_factory=set)
    function: int = -1
    assign_to: str = "hull"
    level_mask: int = ALL_LEVELS


def _keyword_matches(canonical: str, key: str) -> bool:
    """PHost-style prefix match (``Init`` matches ``Initialize``)."""
    key = key.strip().upper()
    if not key:
        return False
    canonical = canonical.upper()
    return canonical.startswith(key) or key.startswith(canonical)


def _parse_function(value: str) -> int:
    value = value.strip()
    if not value:
        return -1
    head = value.split()[0]
    try:
        number = int(head)
    except ValueError:
        number = -1
    if number >= 0:
        return number if number <= NUM_FUNCTIONS else -1
    lowered = head.lower()
    for name, function in FUNCTION_IDS.items():
        if name.startswith(lowered):
            return function
    return -1


def _parse_hull_set(
    value: str,
    hull_count: int,
    hull_names: Mapping[int, str],
) -> set[int]:
    result: set[int] = set()
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        if token[0].isdigit():
            first, _, last = token.partition("-")
            try:
                start = int(first.strip())
            except ValueError:
                continue
            if not last:
                if 1 <= start <= hull_count:
                    result.add(start)
                continue
            try:
                end = int(last.strip())
            except ValueError:
                continue
            for hull in range(start, end + 1):
                if 1 <= hull <= hull_count:
                    result.add(hull)
        elif token == "*":
            result.update(range(1, hull_count + 1))
        else:
            wanted = token.upper()
            for hull in range(1, hull_count + 1):
                name = hull_names.get(hull, "").upper()
                if name and name.startswith(wanted):
                    result.add(hull)
                    break
    return result


def _parse_allowed(
    value: str,
    *,
    race_ids: Mapping[int, int] | None = None,
) -> tuple[int, int]:
    """Return the ``(add, remove)`` masks of a RacesAllowed line."""
    add = 0
    remove = 0
    for token in value.split():
        if token in ("*", "+"):
            add = ALL_PLAYERS
            remove = 0
            continue
        if token == "-":
            add = 0
            remove = ALL_PLAYERS
            continue
        negated = token.startswith("-")
        if negated:
            token = token[1:]
        try:
            number = int(token)
        except ValueError:
            continue
        if race_ids is not None:
            mask = 0
            for player in range(1, 12):
                if race_ids.get(player, player) == number:
                    mask |= 1 << player
        else:
            mask = 1 << number if 1 <= number <= 11 else 0
        if negated:
            add &= ~mask
            remove |= mask
        else:
            add |= mask
            remove &= ~mask
    return add, remove


def parse_hullfunc(
    text: str,
    *,
    hull_count: int = 105,
    hull_names: Mapping[int, str] | None = None,
    race_ids: Mapping[int, int] | None = None,
    section: str | None = None,
) -> HullFunctions:
    """Parse the text of a ``HULLFUNC.TXT`` (or a shiplist section).

    *hull_count* bounds ``Hull = *`` and validates explicit numbers,
    *hull_names* enables ``Hull = NAME`` lines and *race_ids* maps a race id
    to the player seat that plays it (default: seat == race).  *section*
    makes the parser skip everything outside ``% SECTION`` (used for
    ``shiplist.txt``); ``None`` reads the whole file.
    """

    hull_names = hull_names or {}
    table = HullFunctions()
    state = _ParserState()
    in_section = section is None
    wanted_section = (section or "").upper()

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].replace("\t", " ").strip()
        if not line:
            continue
        if line.startswith("%"):
            marker = line[1:].strip().upper()
            in_section = section is None or marker == wanted_section
            continue
        if not in_section or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        if _keyword_matches("AssignTo", key):
            lowered = value.lower()
            if lowered.startswith("ship"):
                state.assign_to = "ship"
            elif lowered.startswith("hull"):
                state.assign_to = "hull"
        elif _keyword_matches("Hull", key):
            state.hulls = _parse_hull_set(value, hull_count, hull_names)
        elif _keyword_matches("Function", key):
            state.function = _parse_function(value)
        elif _keyword_matches("RacesAllowed", key) or _keyword_matches(
            "PlayersAllowed", key
        ):
            add, remove = _parse_allowed(value, race_ids=race_ids)
            if state.function >= 0:
                for hull in state.hulls:
                    table.add(
                        hull,
                        state.function,
                        add,
                        assigned_to=state.assign_to,
                        level_mask=state.level_mask,
                    )
                    if remove:
                        table.remove_races(hull, state.function, remove)
            state.level_mask = ALL_LEVELS
        elif _keyword_matches("Initialize", key):
            if value.lower().startswith("clear"):
                table.clear()
            elif value.lower().startswith("default"):
                # PHost merges the defaults into the current table (only
                # ``Initialize = Clear`` empties it).
                defaults = default_hull_functions(hull_count)
                for hull in defaults.hulls():
                    for entry in defaults.assignments(hull):
                        table.add(
                            hull,
                            entry.function,
                            entry.race_mask,
                            assigned_to=entry.assigned_to,
                            level_mask=entry.level_mask,
                        )
        elif _keyword_matches("Level", key):
            first, _, last = value.partition("-")
            try:
                start = int(first.strip())
            except ValueError:
                continue
            try:
                end = int(last.strip()) if last.strip() else 10
            except ValueError:
                end = 10
            if 0 <= start <= 10:
                mask = 0
                for level in range(start, min(end, 10) + 1):
                    mask |= 1 << level
                state.level_mask = mask & ALL_LEVELS
    return table


# ---------------------------------------------------------------------------
# Reading from a game directory
# ---------------------------------------------------------------------------
HULLFUNC_FILE = "hullfunc.txt"


def find_hullfunc(directory: str | Path) -> Path | None:
    """Case-insensitive ``HULLFUNC.TXT`` lookup in *directory*."""
    directory = Path(directory)
    if not directory.is_dir():
        return None
    wanted = HULLFUNC_FILE.lower()
    try:
        entries = list(directory.iterdir())
    except OSError:
        return None
    for entry in entries:
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def load_hullfunc(
    directory: str | Path,
    *,
    hull_count: int = 105,
    hull_names: Mapping[int, str] | None = None,
    race_ids: Mapping[int, int] | None = None,
) -> HullFunctions:
    """Read ``HULLFUNC.TXT`` from *directory*, or return the PHost default.

    A missing or unreadable file is not an error: the standard abilities are
    the same fallback VPA uses when the file is absent.
    """
    path = find_hullfunc(directory)
    if path is None:
        return default_hull_functions(hull_count)
    try:
        text = path.read_bytes().decode("latin1", errors="replace")
    except OSError:
        return default_hull_functions(hull_count)
    return parse_hullfunc(
        text,
        hull_count=hull_count,
        hull_names=hull_names,
        race_ids=race_ids,
    )


__all__ = [
    "ALL_LEVELS",
    "ALL_PLAYERS",
    "BUILTIN_HULL_FUNCTIONS",
    "CLOAK_FUNCTIONS",
    "DEFAULT_ASSIGNMENTS",
    "DEFAULT_CLOAKERS",
    "ECONOMY_FUNCTIONS",
    "FUNCTION_IDS",
    "FUNCTION_NAMES",
    "FUNC_ACADEMY",
    "FUNC_ADVANCED_ANTI_CLOAK",
    "FUNC_ADVANCED_CLOAK",
    "FUNC_ADVANCED_REFINERY",
    "FUNC_ALCHEMY",
    "FUNC_ANTI_CLOAK",
    "FUNC_ANTI_CLOAK_IMMUNITY",
    "FUNC_BIOSCAN",
    "FUNC_BOARDING",
    "FUNC_CHUNNELING",
    "FUNC_CHUNNEL_OTHERS",
    "FUNC_CHUNNEL_SELF",
    "FUNC_CHUNNEL_TARGET",
    "FUNC_CLOAK",
    "FUNC_CLONE_ONCE",
    "FUNC_COMMANDER",
    "FUNC_COOLS_TO_50",
    "FUNC_FULL_BIOSCAN",
    "FUNC_FULL_WEAPONRY",
    "FUNC_GAMBLING",
    "FUNC_GIVE_ONCE",
    "FUNC_GLORY_DEVICE_HIGH",
    "FUNC_GLORY_DEVICE_LOW",
    "FUNC_GRAVITONIC",
    "FUNC_HARDENED_CLOAK",
    "FUNC_HARDENED_ENGINES",
    "FUNC_HEATS_TO_100",
    "FUNC_HEATS_TO_50",
    "FUNC_HYPERDRIVE",
    "FUNC_IMPERIAL_ASSAULT",
    "FUNC_ION_SHIELD",
    "FUNC_LEVEL2_TOW",
    "FUNC_ORE_CONDENSER",
    "FUNC_PLANET_IMMUNITY",
    "FUNC_RAMSCOOP",
    "FUNC_REFINERY",
    "FUNC_REPAIRS",
    "FUNC_SCANS_ALL_WORMHOLES",
    "FUNC_TOW",
    "FUNC_UNCLONABLE",
    "FUNC_UNGIVEABLE",
    "HULLFUNC_FILE",
    "HullFunction",
    "HullFunctions",
    "NUM_FUNCTIONS",
    "TERRAFORM_FUNCTIONS",
    "TRAVEL_FUNCTIONS",
    "default_hull_functions",
    "find_hullfunc",
    "load_hullfunc",
    "parse_hullfunc",
]
