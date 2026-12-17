"""Military planning for a VGA Planets client bot.

The planner works on :class:`vgap_bot.world.World` (built from one RST) and
decides three things:

* what the empire is facing -- enemy contacts from the target section, their
  likely race, their firepower and how close they are;
* what the fleet should look like -- roles of the ships we own and the
  counter-composition for the enemy race;
* what to do this turn -- campaigns (defend, raid, attack a planet, minelay,
  sweep, intercept) and a task for every useful ship, expressed with the
  standard TRN orders (waypoint, mission, primary enemy, intercept target,
  speed).

Starbase production is planned too: the best hull for the wanted role is
chosen from the standard ship list, the required engine/beam/torpedo parts
are ordered into base storage and the cost is paid from the planet's cargo
in the same turn (PHost flags a turn RED when a build is not paid for).

Only client-side orders are produced.  The module never reads host state:
everything comes from the RST handed to :func:`plan_military`.  The ship
list is public game data: the five ``.DAT`` files and ``HULLFUNC.TXT`` next
to the RST are used when present (:func:`load_shiplist`), otherwise the
standard list and the PHost default hull functions in this module are the
fallback.  Special hull abilities always come from :mod:`vgap_bot.hullfunc`,
never from a hard-coded hull number.
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterator, Mapping

from .economy import (
    CARGO_CREDITS,
    CARGO_D,
    CARGO_M,
    CARGO_T,
    AlchemyGoal,
    EconomyPlan,
    EconomySettings,
    fleet_fuel_scarce,
    fleet_fuel_state,
    hisser_capacity,
    _tech_cost,
    hisser_count,
    hisser_gain,
    world_income_limit,
)
from . import combat_power
from . import expansion as expansion_rules
from . import hull_roles
from . import ship_contracts
from .decisions import decision_for_command
from .task_ledger import (
    EVENTS,
    STALL_EVENTS,
    FuelBudget,
    TASK_MODES,
    TaskFacts,
    TaskLedger,
    game_key_for,
    owner_priority,
    pair_id_for,
    role_owner,
)
from .hullfunc import (
    CLOAK_FUNCTIONS,
    FUNC_ALCHEMY,
    FUNC_ADVANCED_REFINERY,
    FUNC_ANTI_CLOAK,
    FUNC_BIOSCAN,
    FUNC_CHUNNELING,
    FUNC_CHUNNEL_OTHERS,
    FUNC_CHUNNEL_SELF,
    FUNC_CHUNNEL_TARGET,
    FUNC_FULL_BIOSCAN,
    FUNC_COOLS_TO_50,
    FUNC_GLORY_DEVICE_HIGH,
    FUNC_GLORY_DEVICE_LOW,
    FUNC_HEATS_TO_50,
    FUNC_HEATS_TO_100,
    FUNC_HYPERDRIVE,
    FUNC_IMPERIAL_ASSAULT,
    FUNC_RAMSCOOP,
    FUNC_REFINERY,
    FUNC_TOW,
    HullFunctions,
    TERRAFORM_FUNCTIONS,
    default_hull_functions,
    load_hullfunc,
)
from .model import Ship, TrnCommand
from .world import World, WorldPlanet, WorldShip

# ---------------------------------------------------------------------------
# Standard TRN missions (same numbers as VPC/PHost)
# ---------------------------------------------------------------------------
MISSION_EXPLORE = 1
MISSION_MINE_SWEEP = 2
MISSION_LAY_MINES = 3
MISSION_KILL = 4
MISSION_SENSOR_SWEEP = 5
MISSION_COLONIZE = 6
MISSION_TOW = 7
MISSION_INTERCEPT = 8
MISSION_SPECIAL = 9
MISSION_CLOAK = 10
MISSION_GATHER_FUEL = 11
MISSION_GATHER_SUPPLIES = 15

#: The lowest warp a ship may be given for movement.  Warp 1 covers one
#: light-year per turn, which is the same as standing still (expert rule).
MIN_MOVING_WARP = 2

#: Never send more than this many ships to one exact waypoint.  A convoy of
#: two or three is useful (escort + freighters); ten ships on one point are a
#: planner loop or a wasted fleet.
MAX_SHIPS_PER_WAYPOINT = 3

#: Fleet size from which a one-vector fleet is split into roles (the same
#: threshold the decision-log analyzer uses for ``single_vector_fleet``).
DIVERSIFY_MIN_SHIPS = 5

#: Missions that only do something with fuel in the tank.  Mission 11
#: (gather fuel) and mission 0 (none) are the exceptions.
FUEL_REQUIRED_MISSIONS = frozenset(
    {
        MISSION_EXPLORE,
        MISSION_MINE_SWEEP,
        MISSION_LAY_MINES,
        MISSION_KILL,
        MISSION_SENSOR_SWEEP,
        MISSION_COLONIZE,
        MISSION_TOW,
        MISSION_INTERCEPT,
        MISSION_SPECIAL,
        MISSION_CLOAK,
    }
)


def mission_needs_fuel(mission: int) -> bool:
    """True when *mission* only works with at least one kt of fuel."""
    return mission in FUEL_REQUIRED_MISSIONS


#: FIX-05: one ship gets one mission/speed/waypoint per turn.  When several
#: planners want the same hull, the higher rank wins:
#: combat > refuel > economy cargo > hold/idle.
TASK_RANK_HOLD = 0
TASK_RANK_CARGO = 1
TASK_RANK_REFUEL = 2
TASK_RANK_COMBAT = 3

TASK_RANK_NAMES = {
    TASK_RANK_HOLD: "hold/idle",
    TASK_RANK_CARGO: "cargo",
    TASK_RANK_REFUEL: "refuel",
    TASK_RANK_COMBAT: "combat",
}


def task_rank(task) -> int:
    """Arbitration rank of one ship task (FIX-05).

    A combat order outranks refuelling, a refuel order outranks an economy
    cargo transfer and any of them outranks a plain hold/idle job.  Cargo is
    recognised by the unload/load fields a task carries (or the colonize
    mission); everything that is not combat or refuel is hold/idle.
    """
    mission = getattr(task, "mission", 0)
    # An emergency officer directive (evacuation) outranks every ordinary
    # job: the economy must not take the hull back while the threat stands.
    owner = str(getattr(task, "owner", "") or "")
    reason = str(getattr(task, "reason", "") or "").lower()
    if owner == "emergency" or reason.startswith("evac:"):
        return TASK_RANK_COMBAT
    if mission in (MISSION_KILL, MISSION_INTERCEPT):
        return TASK_RANK_COMBAT
    if mission in (MISSION_GATHER_FUEL, MISSION_TOW):
        return TASK_RANK_REFUEL
    if (
        getattr(task, "fuel_give", None) is not None
        or getattr(task, "fuel_target", None) is not None
    ):
        # A tanker delivery and its receiving ship are one paired fuel
        # transfer: an economy cargo plan must not take either hull.
        return TASK_RANK_REFUEL
    if mission == MISSION_COLONIZE or any(
        getattr(task, name, None)
        for name in ("unload", "load", "planet_load")
    ):
        return TASK_RANK_CARGO
    return TASK_RANK_HOLD


def task_owner(task) -> str:
    """Policy owner of one task (the planner pass that won the hull).

    The priority table lives in :mod:`vgap_bot.task_ledger`
    (``OWNER_PRIORITY``); the role is only a fallback for tasks built before
    the ledger existed.  ``task_rank`` is the command class: when the two
    disagree the owner table wins (documented exception: a Hissssss has a
    low command rank but a high owner priority).
    """
    owner = str(getattr(task, "owner", "") or "")
    if owner:
        return owner
    for name in (
        getattr(task, "assigned_role", ""),
        getattr(task, "role", ""),
    ):
        mapped = role_owner(str(name or ""))
        if mapped:
            return mapped
    return ""


def task_is_deliberate(task) -> bool:
    """True for a "real" task, not a plain hold/fallback (spec 3.3).

    Mirrors the default rule of ``TaskLedger._deliberate``: anything that
    moves, carries cargo/fuel, pairs/tows, colonizes or runs a special
    mission is deliberate.  A stationary hold that only names a mission and
    a target is *not*: that rule made a baseline hold win over real work.
    The idle pass may still replace a plain hold.
    """
    if getattr(task, "speed", 0) > 0 or getattr(task, "waypoint", None) is not None:
        return True
    if getattr(task, "tow", 0):
        return True
    if getattr(task, "fuel_give", None) is not None or (
        getattr(task, "fuel_target", None) is not None
    ):
        return True
    if getattr(task, "logistics", False):
        return True
    if any(
        getattr(task, name, None)
        for name in ("load", "planet_load", "unload")
    ):
        return True
    mission = getattr(task, "mission", 0)
    if mission in (MISSION_COLONIZE, MISSION_TOW, MISSION_SPECIAL):
        return True
    role = " ".join(
        str(value or "")
        for value in (
            getattr(task, "assigned_role", ""),
            getattr(task, "role", ""),
        )
    ).lower()
    return any(
        word in role
        for word in (
            "colon",
            "hiss",
            "combat",
            "intercept",
            "attack",
            "special",
        )
    )


#: Ship order codes used by the planner.
CMD_FCODE = 0x01
CMD_SPEED = 0x02
CMD_WAYPOINT = 0x03
CMD_MISSION = 0x04
CMD_PRIMARY_ENEMY = 0x05
CMD_TOW = 0x06
CMD_INTERCEPT = 0x0A
CMD_FUEL = 0x0B
CMD_BASE_ENGINES = 0x2C
CMD_BASE_HULLS = 0x2D
CMD_BASE_BEAMS = 0x2E
CMD_BASE_TORPS = 0x2F
CMD_BASE_MISSION = 0x34
CMD_BASE_BUILD = 0x35

#: Starbase mission 1: refuel every friendly ship in orbit (PHost).
BASE_MISSION_REFUEL = 1
#: Starbase mission 4: unload every friendly ship in orbit (PHost).
BASE_MISSION_UNLOAD_FREIGHTERS = 4

RACE_NAMES = {
    1: "Federation",
    2: "Lizard Alliance",
    3: "Empire of the Birds",
    4: "Fascist Empire",
    5: "Privateer Bands",
    6: "Cyborg",
    7: "Crystal Confederation",
    8: "Evil Empire",
    9: "Robots",
    10: "Rebels",
    11: "Missing Colonies of Man",
}


# ---------------------------------------------------------------------------
# Standard ship list (public game data)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class HullSpec:
    """One hull of the standard VGA Planets ship list."""

    id: int
    name: str
    mass: int
    tech: int
    cargo: int
    bays: int
    torp: int
    weapon: int
    engines: int
    cost: int
    ele_t: int
    ele_d: int
    ele_m: int
    fuel: int

    @property
    def firepower(self) -> int:
        """Romulus-style firepower: beams + 2*tubes + 3*bays."""
        return self.weapon + 2 * self.torp + 3 * self.bays


#: (name, mass, tech, cargo, bays, torps, beams, engines, mc, T, D, M, fuel)
_HULL_ROWS: dict[int, tuple] = {
    1: ('OUTRIDER CLASS SCOUT', 75, 1, 40, 0, 0, 1, 1, 50, 40, 20, 5, 260),
    2: ('NOCTURNE CLASS DESTROYER', 90, 2, 50, 0, 2, 4, 1, 70, 50, 25, 7, 180),
    3: ('BOHEMIAN CLASS SURVEY SHIP', 32, 3, 30, 0, 0, 2, 2, 40, 20, 10, 3, 180),
    4: ('VENDETTA CLASS FRIGATE', 100, 5, 30, 0, 4, 4, 2, 170, 23, 12, 57, 140),
    5: ('NEBULA CLASS CRUISER', 170, 6, 350, 0, 4, 4, 2, 390, 61, 42, 73, 470),
    6: ('BANSHEE CLASS DESTROYER', 120, 6, 80, 0, 2, 4, 2, 110, 47, 22, 53, 140),
    7: ('LOKI CLASS DESTROYER', 101, 8, 80, 0, 4, 2, 2, 170, 20, 10, 43, 140),
    8: ('EROS CLASS RESEARCH VESSEL', 35, 4, 30, 0, 0, 2, 2, 30, 3, 4, 13, 110),
    9: ('BRYNHILD CLASS ESCORT', 90, 7, 30, 0, 0, 4, 1, 100, 45, 5, 35, 140),
    10: ('ARKHAM CLASS FRIGATE', 150, 8, 90, 0, 3, 6, 2, 70, 43, 12, 67, 120),
    11: ('THOR CLASS FRIGATE', 173, 9, 95, 0, 8, 1, 2, 130, 55, 35, 89, 160),
    12: ('DIPLOMACY CLASS CRUISER', 180, 9, 95, 0, 6, 6, 2, 410, 53, 35, 79, 350),
    13: ('MISSOURI CLASS BATTLESHIP', 395, 8, 170, 0, 6, 8, 2, 510, 143, 140, 150, 260),
    14: ('NEUTRONIC FUEL CARRIER', 10, 3, 2, 0, 0, 0, 2, 20, 2, 10, 20, 900),
    15: ('SMALL DEEP SPACE FREIGHTER', 30, 1, 70, 0, 0, 0, 1, 10, 2, 2, 3, 200),
    16: ('MEDIUM DEEP SPACE FREIGHTER', 60, 3, 200, 0, 0, 0, 1, 65, 4, 4, 6, 250),
    17: ('LARGE DEEP SPACE FREIGHTER', 130, 6, 1200, 0, 0, 0, 2, 160, 7, 85, 8, 600),
    18: ('SUPER TRANSPORT FREIGHTER', 160, 10, 2600, 0, 0, 0, 4, 220, 13, 125, 18, 1200),
    19: ('KITTYHAWK CLASS CARRIER', 173, 9, 65, 6, 0, 4, 2, 195, 45, 25, 49, 280),
    20: ('NOVA CLASS SUPER-DREADNOUGHT', 650, 10, 320, 0, 10, 10, 4, 810, 343, 240, 350, 560),
    21: ('REPTILE CLASS DESTROYER', 60, 3, 50, 0, 0, 4, 2, 50, 33, 22, 15, 120),
    22: ('LIZARD CLASS CRUISER', 160, 4, 290, 0, 3, 4, 2, 190, 81, 42, 30, 330),
    23: ('T-REX CLASS BATTLESHIP', 421, 10, 190, 0, 5, 10, 2, 350, 153, 140, 100, 490),
    24: ('SERPENT CLASS ESCORT', 55, 1, 20, 0, 0, 2, 1, 40, 33, 15, 5, 160),
    25: ('SAURIAN CLASS LIGHT CRUISER', 120, 7, 150, 0, 2, 4, 2, 85, 67, 32, 23, 260),
    26: ('WHITE FALCON CLASS CRUISER', 120, 3, 140, 0, 1, 4, 2, 110, 61, 32, 33, 430),
    27: ('SWIFT HEART CLASS SCOUT', 45, 1, 20, 0, 0, 2, 1, 60, 20, 6, 5, 170),
    28: ('FEARLESS WING CRUISER', 150, 5, 240, 0, 1, 6, 2, 180, 81, 52, 63, 360),
    29: ('DARK WING CLASS BATTLESHIP', 491, 10, 150, 0, 8, 10, 2, 450, 183, 170, 110, 290),
    30: ('VALIANT WIND CLASS CARRIER', 180, 6, 80, 3, 0, 7, 2, 380, 61, 52, 123, 190),
    31: ('RESOLUTE CLASS BATTLECRUISER', 180, 7, 280, 0, 3, 8, 2, 380, 71, 52, 93, 480),
    32: ('BRIGHT HEART CLASS DESTROYER', 80, 3, 40, 0, 4, 2, 2, 140, 43, 22, 15, 90),
    33: ('DETH SPECULA CLASS FRIGATE', 113, 6, 35, 0, 4, 6, 2, 280, 45, 25, 89, 140),
    34: ('D7a PAINMAKER CLASS CRUISER', 170, 2, 120, 0, 0, 4, 2, 90, 81, 42, 43, 230),
    35: ('VICTORIOUS CLASS BATTLESHIP', 451, 10, 130, 0, 6, 10, 2, 410, 193, 170, 90, 290),
    36: ('D7 COLDPAIN CLASS CRUISER', 175, 4, 100, 0, 2, 4, 2, 120, 71, 42, 63, 430),
    37: ('ILL WIND CLASS BATTLECRUISER', 275, 5, 260, 0, 2, 10, 2, 320, 91, 82, 93, 480),
    38: ('D3 THORN CLASS DESTROYER', 90, 5, 40, 0, 4, 2, 2, 110, 43, 32, 25, 120),
    39: ('D19b NEFARIOUS CLASS DESTROYER', 96, 6, 40, 0, 0, 7, 2, 180, 53, 32, 65, 160),
    40: ('LITTLE PEST CLASS ESCORT', 75, 2, 20, 0, 0, 6, 2, 60, 27, 12, 45, 180),
    41: ('SABER CLASS FRIGATE', 153, 8, 25, 0, 0, 10, 2, 280, 35, 25, 95, 150),
    42: ('LADY ROYALE CLASS CRUISER', 130, 5, 160, 0, 1, 4, 2, 250, 61, 52, 83, 670),
    43: ('DWARFSTAR CLASS TRANSPORT', 100, 3, 220, 0, 0, 6, 2, 280, 43, 62, 15, 180),
    44: ('BR4 CLASS GUNSHIP', 55, 1, 20, 0, 0, 5, 2, 60, 17, 12, 35, 80),
    45: ('BR5 KAYE CLASS TORPEDO BOAT', 57, 3, 20, 0, 1, 4, 2, 70, 17, 22, 15, 80),
    46: ('METEOR CLASS BLOCKADE RUNNER', 90, 5, 120, 0, 4, 4, 2, 250, 17, 22, 55, 285),
    47: ('RED WIND CLASS CARRIER', 70, 8, 60, 2, 0, 2, 2, 150, 37, 22, 15, 85),
    48: ('SKYFIRE CLASS CRUISER', 150, 5, 250, 0, 2, 4, 2, 250, 61, 52, 83, 370),
    49: ('MADONNZILA CLASS CARRIER', 331, 9, 150, 5, 0, 4, 2, 420, 123, 110, 90, 290),
    50: ('BLOODFANG CLASS CARRIER', 220, 10, 80, 4, 0, 7, 2, 480, 61, 42, 133, 190),
    51: ('B200 CLASS PROBE', 30, 1, 15, 0, 0, 2, 1, 30, 17, 12, 7, 80),
    52: ('BIOCIDE CLASS CARRIER', 860, 9, 320, 10, 0, 10, 6, 910, 343, 340, 550, 1260),
    53: ('ANNIHILATION CLASS BATTLESHIP', 960, 10, 320, 0, 10, 10, 6, 910, 343, 340, 550, 1260),
    54: ('B41 EXPLORER', 35, 2, 70, 0, 0, 4, 1, 40, 20, 6, 15, 270),
    55: ('B222 DESTROYER', 86, 5, 40, 0, 0, 7, 2, 130, 43, 32, 65, 160),
    56: ('FIRECLOUD CLASS CRUISER', 120, 6, 290, 0, 2, 6, 2, 290, 47, 32, 84, 440),
    57: ('WATCHER CLASS SCOUT', 47, 1, 50, 0, 0, 2, 1, 50, 25, 6, 5, 270),
    58: ('QUIETUS CLASS CRUISER', 130, 5, 250, 0, 1, 4, 2, 120, 61, 52, 73, 470),
    59: ('SMALL TRANSPORT', 30, 4, 50, 0, 0, 2, 1, 25, 2, 2, 20, 180),
    60: ('RUBY CLASS LIGHT CRUISER', 120, 3, 370, 0, 2, 4, 2, 95, 47, 32, 43, 390),
    61: ('EMERALD CLASS BATTLECRUISER', 180, 6, 510, 0, 3, 8, 2, 390, 71, 52, 93, 480),
    62: ('SKY GARNET CLASS DESTROYER', 90, 5, 30, 0, 1, 7, 2, 110, 43, 32, 25, 120),
    63: ('DIAMOND FLAME CLASS BATTLESHIP', 451, 9, 90, 0, 6, 10, 2, 410, 93, 70, 390, 400),
    64: ('ONYX CLASS FRIGATE', 153, 8, 10, 0, 1, 8, 2, 280, 35, 25, 95, 150),
    65: ('TOPEZ CLASS GUNBOAT', 65, 3, 15, 0, 0, 4, 1, 60, 27, 12, 25, 60),
    66: ('OPAL CLASS TORPEDO BOAT', 67, 2, 19, 0, 1, 1, 1, 60, 29, 12, 20, 55),
    67: ('CRYSTAL THUNDER CLASS CARRIER', 320, 10, 80, 8, 0, 6, 4, 480, 61, 42, 233, 290),
    68: ('MOSCOW CLASS STAR ESCORT', 173, 3, 65, 2, 0, 4, 2, 285, 55, 25, 89, 140),
    69: ('SUPER STAR DESTROYER', 250, 6, 80, 3, 0, 8, 2, 390, 71, 42, 92, 180),
    70: ('GORBIE CLASS BATTLECARRIER', 980, 10, 250, 10, 0, 10, 6, 790, 471, 142, 442, 1760),
    71: ('RU25 GUNBOAT', 65, 1, 1, 0, 0, 4, 1, 60, 27, 12, 25, 90),
    72: ('H-ROSS CLASS LIGHT CARRIER', 170, 2, 120, 2, 0, 2, 2, 120, 91, 42, 53, 230),
    73: ('MIG CLASS SCOUT', 37, 1, 20, 0, 0, 2, 1, 50, 25, 6, 5, 270),
    74: ('SUPER STAR CRUISER', 270, 9, 110, 4, 0, 8, 2, 490, 71, 42, 122, 450),
    75: ('SUPER STAR FRIGATE', 150, 4, 80, 0, 3, 5, 2, 140, 51, 32, 62, 180),
    76: ('SUPER STAR CARRIER', 250, 5, 180, 4, 0, 6, 2, 320, 91, 42, 143, 240),
    77: ('PL21 PROBE', 24, 1, 20, 0, 0, 1, 1, 30, 1, 1, 25, 180),
    78: ('INSTRUMENTALITY CLASS BASESHIP', 350, 6, 80, 7, 0, 4, 4, 390, 71, 242, 12, 980),
    79: ('GOLEM CLASS BASESHIP', 850, 10, 300, 10, 0, 6, 8, 990, 171, 442, 32, 2000),
    80: ('AUTOMA CLASS BASESHIP', 560, 9, 200, 8, 0, 4, 6, 690, 131, 242, 45, 1480),
    81: ("CAT'S PAW CLASS DESTROYER", 120, 2, 300, 0, 2, 4, 2, 120, 61, 32, 5, 300),
    82: ('Q TANKER', 80, 3, 120, 1, 0, 0, 2, 50, 2, 10, 20, 600),
    83: ('CYBERNAUT CLASS BASESHIP', 340, 4, 50, 5, 0, 3, 4, 150, 163, 292, 5, 980),
    84: ('PAWN CLASS BASESHIP', 260, 3, 40, 2, 0, 2, 2, 130, 23, 342, 10, 720),
    85: ('IRON SLAVE CLASS BASESHIP', 60, 2, 70, 2, 0, 1, 1, 80, 23, 22, 10, 320),
    86: ('TRANQUILITY CLASS CRUISER', 160, 6, 380, 0, 2, 4, 2, 140, 71, 42, 43, 460),
    87: ('FALCON CLASS ESCORT', 30, 2, 120, 0, 0, 2, 1, 50, 5, 5, 12, 150),
    88: ('GAURDIAN CLASS DESTROYER', 80, 4, 20, 0, 6, 3, 1, 180, 60, 10, 11, 120),
    89: ('IRON LADY CLASS FRIGATE', 150, 9, 60, 0, 2, 8, 2, 290, 23, 22, 47, 210),
    90: ('SAGE CLASS FRIGATE', 100, 5, 50, 0, 2, 4, 2, 170, 63, 12, 27, 150),
    91: ('DEEP SPACE SCOUT', 30, 3, 200, 0, 0, 4, 1, 190, 1, 1, 29, 450),
    92: ('PATRIOT CLASS LIGHT CARRIER', 90, 6, 30, 6, 0, 2, 1, 90, 45, 5, 35, 140),
    93: ('ARMORED TRANSPORT', 68, 4, 200, 0, 0, 1, 2, 35, 12, 14, 16, 250),
    94: ('RUSH CLASS HEAVY CARRIER', 645, 10, 390, 10, 0, 5, 6, 987, 171, 242, 242, 1550),
    95: ('LITTLE JOE CLASS ESCORT', 65, 2, 20, 0, 0, 6, 1, 50, 26, 42, 15, 85),
    96: ('COBOL CLASS RESEARCH CRUISER', 115, 4, 250, 0, 2, 4, 2, 150, 37, 32, 23, 450),
    97: ('ARIES CLASS TRANSPORT', 69, 5, 260, 0, 0, 2, 2, 65, 12, 14, 25, 260),
    98: ('TAURUS CLASS SCOUT', 95, 1, 140, 0, 0, 2, 2, 50, 40, 20, 5, 590),
    99: ('VIRGO CLASS BATTLESTAR', 625, 10, 290, 8, 0, 10, 8, 887, 371, 142, 142, 1550),
    100: ('SAGITTARIUS CLASS TRANSPORT', 99, 5, 300, 1, 0, 2, 2, 75, 12, 14, 38, 450),
    101: ('GEMINI CLASS TRANSPORT', 140, 6, 400, 1, 0, 4, 2, 145, 42, 14, 48, 350),
    102: ('SCORPIUS CLASS LIGHT CARRIER', 315, 6, 90, 2, 0, 4, 4, 287, 231, 92, 82, 250),
    103: ('CYGNUS CLASS DESTROYER', 90, 1, 50, 0, 4, 4, 1, 70, 50, 25, 7, 130),
    104: ('NEUTRONIC REFINERY SHIP', 712, 9, 1050, 0, 0, 6, 10, 970, 150, 125, 527, 800),
    105: ('MERLIN CLASS ALCHEMY SHIP', 920, 10, 2700, 0, 0, 8, 10, 840, 250, 625, 134, 450),
}

HULLS: dict[int, HullSpec] = {
    hull_id: HullSpec(hull_id, *row) for hull_id, row in _HULL_ROWS.items()
}

#: Hulls each race can build in the standard ship list (truehull.dat).
#: The position in the tuple is the hull *slot* (1-based): TRN base storage
#: and the ship build order address hulls by slot, never by hull id.
RACE_HULLS: dict[int, tuple[int, ...]] = {
    1: (1, 2, 3, 16, 8, 4, 5, 6, 17, 9, 10, 13, 7, 11, 12, 19, 104, 18, 20, 105),
    2: (15, 24, 14, 16, 21, 22, 8, 4, 17, 25, 7, 49, 104, 18, 23, 105),
    3: (15, 27, 14, 16, 26, 32, 59, 28, 48, 17, 30, 33, 31, 47, 104, 18, 29, 105),
    4: (15, 34, 40, 14, 16, 36, 59, 37, 38, 17, 30, 33, 39, 41, 104, 18, 35, 105),
    5: (15, 1, 44, 34, 40, 14, 16, 43, 45, 59, 42, 46, 48, 38, 17, 47, 104, 18, 50, 105),
    6: (51, 15, 57, 85, 54, 16, 55, 58, 17, 56, 52, 104, 18, 53, 105),
    7: (15, 66, 16, 14, 60, 65, 59, 62, 17, 61, 64, 63, 104, 18, 67, 105),
    8: (15, 71, 73, 77, 72, 14, 16, 68, 75, 76, 17, 69, 74, 104, 18, 70, 105),
    9: (15, 81, 85, 16, 82, 84, 83, 17, 78, 80, 104, 18, 79, 105),
    10: (15, 98, 103, 87, 14, 16, 91, 88, 93, 90, 100, 17, 86, 92, 101, 89, 104, 18, 94, 105),
    11: (15, 98, 103, 95, 14, 16, 96, 97, 100, 42, 17, 86, 92, 101, 102, 89, 104, 18, 99, 105),
}

#: Special hull abilities of the current ship list.  Like :data:`HULLS` this
#: follows the game directory: ``HULLFUNC.TXT`` is parsed when present, the
#: PHost defaults are the fallback.  Never key an ability on a hull number
#: directly -- a custom list may move ``Cloak`` to another hull.
HULL_FUNCS: HullFunctions = default_hull_functions(len(_HULL_ROWS))
_BUILTIN_HULL_FUNCS = HULL_FUNCS.copy()


def hull_functions(hull_id: int, race: int = 0) -> frozenset[int]:
    """Ids of the special functions of *hull_id* (optionally for *race*)."""
    return HULL_FUNCS.functions(hull_id, race)


def hull_has_function(hull_id: int, function: int, race: int = 0) -> bool:
    return HULL_FUNCS.has(hull_id, function, race)


def is_cloaker(hull_id: int, race: int = 0) -> bool:
    """True when the hull can cloak (cloak, advanced or hardened)."""
    return HULL_FUNCS.is_cloaker(hull_id, race)


def is_terraformer(hull_id: int, race: int = 0) -> bool:
    return HULL_FUNCS.is_terraformer(hull_id, race)


def is_support_hull(hull_id: int, race: int = 0) -> bool:
    """True for refinery/alchemy hulls (economic, not combat, ships)."""
    return HULL_FUNCS.is_support_hull(hull_id, race)


def is_carrier(hull_id: int) -> bool:
    """True when the hull has fighter bays (a HULLSPEC property)."""
    spec = HULLS.get(hull_id)
    return bool(spec and spec.bays)


def is_fighter_factory(hull_id: int) -> bool:
    """Alias of :func:`is_carrier`: bays are where fighters are built."""
    return is_carrier(hull_id)


def hull_slot(race: int, hull_id: int) -> int | None:
    """1-based truehull slot of *hull_id* for *race*, or ``None``.

    TRN base orders (hull storage ``0x2D`` and the build order ``0x35``)
    address hulls by this slot, not by the absolute hull id.
    """
    try:
        return RACE_HULLS[race].index(hull_id) + 1
    except (KeyError, ValueError):
        return None


@dataclass(frozen=True)
class ComponentSpec:
    """One engine, beam or torpedo launcher type.

    ``kill``/``expl`` are the combat properties of a beam from
    ``beamspec.dat`` (killing power and explosion chance).  Torpedoes from
    ``torpspec.dat`` carry ``kill``/``damage`` instead (``expl`` stays 0).
    All of them stay 0 for engines and for the built-in fallback list, which
    only carries the price and mineral data.
    """

    id: int
    name: str
    tech: int
    cost: int
    t: int
    d: int
    m: int
    kill: int = 0
    expl: int = 0
    damage: int = 0


#: Engine drives: id, name, tech, mc, T, D, M.
ENGINES: dict[int, ComponentSpec] = {
    1: ComponentSpec(1, "StarDrive 1", 1, 1, 5, 1, 0),
    2: ComponentSpec(2, "StarDrive 2", 2, 2, 5, 2, 1),
    3: ComponentSpec(3, "StarDrive 3", 3, 3, 3, 2, 5),
    4: ComponentSpec(4, "SuperStarDrive 4", 4, 10, 3, 3, 7),
    5: ComponentSpec(5, "Nova Drive 5", 5, 25, 3, 3, 7),
    6: ComponentSpec(6, "HeavyNova Drive 6", 6, 53, 3, 3, 15),
    7: ComponentSpec(7, "Quantam Drive 7", 7, 170, 3, 3, 15),
    8: ComponentSpec(8, "Hyper Drive 8", 9, 200, 3, 13, 25),
    9: ComponentSpec(9, "Transwarp Drive", 10, 300, 3, 16, 35),
}

#: Engine fuel consumption per warp 1..9, from the standard ``engspec.dat``
#: (the PHost fuel formula multiplies distance and mass by this value).
ENGINE_FUEL: dict[int, tuple[int, ...]] = {
    1: (100, 800, 2700, 6400, 12500, 21600, 34300, 51200, 72900),
    2: (100, 430, 2700, 6400, 12500, 21600, 34300, 51200, 72900),
    3: (100, 425, 970, 5400, 12500, 21600, 34300, 51200, 72900),
    4: (100, 415, 940, 1700, 7500, 11600, 24300, 31200, 72900),
    5: (100, 415, 940, 1700, 2600, 10500, 14300, 23450, 72900),
    6: (100, 415, 940, 1700, 2600, 3733, 12300, 21450, 72900),
    7: (100, 415, 940, 1700, 2600, 3733, 5300, 19450, 42900),
    8: (100, 400, 900, 1600, 2500, 3600, 5000, 7000, 42900),
    9: (100, 400, 900, 1600, 2500, 3600, 4900, 6400, 8100),
}

#: Beam weapons: id, name, tech, mc, T, D, M.
BEAMS: dict[int, ComponentSpec] = {
    1: ComponentSpec(1, "Laser", 1, 1, 1, 0, 0),
    2: ComponentSpec(2, "X-Ray Laser", 1, 2, 1, 0, 0),
    3: ComponentSpec(3, "Plasma Bolt", 2, 5, 1, 2, 0),
    4: ComponentSpec(4, "Blaster", 3, 10, 1, 12, 1),
    5: ComponentSpec(5, "Positron Beam", 4, 12, 1, 12, 5),
    6: ComponentSpec(6, "Disruptor", 5, 13, 1, 12, 1),
    7: ComponentSpec(7, "Heavy Blaster", 6, 31, 1, 12, 14),
    8: ComponentSpec(8, "Phaser", 7, 35, 1, 12, 30),
    9: ComponentSpec(9, "Heavy Disruptor", 8, 36, 1, 17, 37),
    10: ComponentSpec(10, "Heavy Phaser", 10, 54, 1, 12, 55),
}

#: Torpedo launchers: id, name, tech, tube mc, T, D, M.
TORPS: dict[int, ComponentSpec] = {
    1: ComponentSpec(1, "Mark 1 Photon", 1, 1, 1, 1, 0),
    2: ComponentSpec(2, "Proton torp", 2, 4, 1, 0, 0),
    3: ComponentSpec(3, "Mark 2 Photon", 3, 4, 1, 4, 0),
    4: ComponentSpec(4, "Gamma Bomb", 3, 6, 1, 3, 1),
    5: ComponentSpec(5, "Mark 3 Photon", 4, 5, 1, 1, 5),
    6: ComponentSpec(6, "Mark 4 Photon", 5, 20, 1, 4, 1),
    7: ComponentSpec(7, "Mark 5 Photon", 6, 57, 1, 7, 14),
    8: ComponentSpec(8, "Mark 6 Photon", 7, 100, 1, 2, 7),
    9: ComponentSpec(9, "Mark 7 Photon", 8, 120, 1, 3, 8),
    10: ComponentSpec(10, "Mark 8 Photon", 10, 190, 1, 1, 9),
}

#: Component masses from the standard ``beamspec.dat`` / ``torpspec.dat``.
#: They enter the PHost fuel formula as part of the ship mass.
BEAM_MASS: dict[int, int] = {
    1: 1, 2: 1, 3: 2, 4: 4, 5: 3, 6: 4, 7: 7, 8: 5, 9: 7, 10: 6,
}
TORP_MASS: dict[int, int] = {
    1: 2, 2: 2, 3: 2, 4: 4, 5: 2, 6: 2, 7: 3, 8: 2, 9: 3, 10: 3,
}

#: The built-in standard list above is only a fallback.  A real game may use a
#: different ship list (G1 does: PLIST 3.2), so the bot reads the five .DAT
#: files from the game directory when they are all present.  These snapshots
#: let :func:`shiplist_from` restore the previous tables afterwards, which
#: keeps unit tests and nested calls independent.
_BUILTIN_HULLS = dict(HULLS)
_BUILTIN_RACE_HULLS = dict(RACE_HULLS)
_BUILTIN_ENGINES = dict(ENGINES)
_BUILTIN_BEAMS = dict(BEAMS)
_BUILTIN_TORPS = dict(TORPS)
_BUILTIN_ENGINE_FUEL = dict(ENGINE_FUEL)
_BUILTIN_BEAM_MASS = dict(BEAM_MASS)
_BUILTIN_TORP_MASS = dict(TORP_MASS)

#: Files of a complete ship list (PHost searches the game directory first).
SHIPLIST_FILES = (
    "hullspec.dat",
    "truehull.dat",
    "engspec.dat",
    "beamspec.dat",
    "torpspec.dat",
)


def _ship_file(directory: Path, name: str) -> Path | None:
    wanted = name.lower()
    for entry in directory.iterdir():
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def _ship_name(raw: bytes) -> str:
    text = raw.decode("latin1", errors="replace").replace("\x00", " ")
    return " ".join(text.split())


def _read_hullspec(path: Path) -> dict[int, HullSpec]:
    """Parse ``hullspec.dat``: 60-byte records (30 name bytes + 15 words)."""
    raw = path.read_bytes()
    hulls: dict[int, HullSpec] = {}
    for index in range(len(raw) // 60):
        record = raw[index * 60 : (index + 1) * 60]
        name = _ship_name(record[:30])
        if not name:
            continue
        values = struct.unpack("<15H", record[30:60])
        hulls[index + 1] = HullSpec(
            index + 1,
            name,
            mass=values[8],
            tech=values[9],
            cargo=values[10],
            bays=values[11],
            torp=values[12],
            weapon=values[13],
            engines=values[7],
            cost=values[14],
            ele_t=values[2],
            ele_d=values[3],
            ele_m=values[4],
            fuel=values[5],
        )
    return hulls


def _read_truehull(path: Path) -> dict[int, tuple[int, ...]]:
    """Parse ``truehull.dat``: 11 rows of 20 1-based hull slots."""
    raw = path.read_bytes()
    races: dict[int, tuple[int, ...]] = {}
    for race in range(1, len(_BUILTIN_RACE_HULLS) + 1):
        start = (race - 1) * 40
        if start + 40 > len(raw):
            break
        races[race] = struct.unpack_from("<20H", raw, start)
    return races


def _read_engines(path: Path) -> tuple[dict[int, ComponentSpec], dict[int, tuple[int, ...]]]:
    """Parse ``engspec.dat``: name + cost/T/D/M/tech + 9 fuel values."""
    raw = path.read_bytes()
    engines: dict[int, ComponentSpec] = {}
    fuel: dict[int, tuple[int, ...]] = {}
    for index in range(min(len(_BUILTIN_ENGINES), len(raw) // 66)):
        record = raw[index * 66 : (index + 1) * 66]
        cost, trit, dura, moly, tech = struct.unpack_from("<5H", record, 20)
        engines[index + 1] = ComponentSpec(
            index + 1, _ship_name(record[:20]), tech, cost, trit, dura, moly
        )
        fuel[index + 1] = struct.unpack_from("<9I", record, 30)
    return engines, fuel


def _read_beams(path: Path) -> tuple[dict[int, ComponentSpec], dict[int, int]]:
    """Parse ``beamspec.dat``: name + cost/T/D/M/mass/tech/kill/expl."""
    raw = path.read_bytes()
    beams: dict[int, ComponentSpec] = {}
    mass: dict[int, int] = {}
    for index in range(min(len(_BUILTIN_BEAMS), len(raw) // 36)):
        record = raw[index * 36 : (index + 1) * 36]
        cost, trit, dura, moly, weight, tech, kill, expl = struct.unpack_from(
            "<8H", record, 20
        )
        beams[index + 1] = ComponentSpec(
            index + 1,
            _ship_name(record[:20]),
            tech,
            cost,
            trit,
            dura,
            moly,
            kill=kill,
            expl=expl,
        )
        mass[index + 1] = weight
    return beams, mass


def _torpspec_stride(raw: bytes) -> int:
    """Record size of ``torpspec.dat`` (38 bytes here, 47 in some lists)."""
    best_score = -1
    best_stride = 0
    for stride in (38, 47):
        if len(raw) < stride * len(_BUILTIN_TORPS):
            continue
        score = 0
        for index in range(len(_BUILTIN_TORPS)):
            record = raw[index * stride : (index + 1) * stride]
            name = _ship_name(record[:20])
            tech = struct.unpack_from("<H", record, 32)[0]
            if name and all(32 <= byte < 127 for byte in record[:20] if byte):
                if 1 <= tech <= 10:
                    score += 1
        if score > best_score:
            best_score = score
            best_stride = stride
    if best_stride == 0 or best_score < len(_BUILTIN_TORPS):
        raise ValueError("torpspec.dat: cannot determine the record size")
    return best_stride


def _read_torps(path: Path) -> tuple[dict[int, ComponentSpec], dict[int, int]]:
    """Parse ``torpspec.dat``: name + torp/tube cost, T/D/M, mass, tech..."""
    raw = path.read_bytes()
    stride = _torpspec_stride(raw)
    torps: dict[int, ComponentSpec] = {}
    mass: dict[int, int] = {}
    for index in range(len(_BUILTIN_TORPS)):
        record = raw[index * stride : (index + 1) * stride]
        (_torp_cost, tube_cost, trit, dura, moly, weight, tech, _kill, _damage) = (
            struct.unpack_from("<9H", record, 20)
        )
        torps[index + 1] = ComponentSpec(
            index + 1,
            _ship_name(record[:20]),
            tech,
            tube_cost,
            trit,
            dura,
            moly,
            kill=_kill,
            damage=_damage,
        )
        mass[index + 1] = weight
    return torps, mass


def load_shiplist(directory: str | Path) -> bool:
    """Replace the built-in list with the ``.DAT`` files in *directory*.

    All five files must be present and readable; otherwise nothing is changed
    and ``False`` is returned.  This is deliberately all-or-nothing: mixing
    hulls from one list with components from another would produce orders the
    host rejects.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return False
    try:
        paths = {name: _ship_file(directory, name) for name in SHIPLIST_FILES}
    except OSError:
        return False
    if any(path is None for path in paths.values()):
        return False
    try:
        hulls = _read_hullspec(paths["hullspec.dat"])
        race_hulls = _read_truehull(paths["truehull.dat"])
        engines, engine_fuel = _read_engines(paths["engspec.dat"])
        beams, beam_mass = _read_beams(paths["beamspec.dat"])
        torps, torp_mass = _read_torps(paths["torpspec.dat"])
    except (OSError, struct.error, ValueError):
        return False
    if (
        not hulls
        or not race_hulls
        or not engines
        or not beams
        or not torps
    ):
        return False
    HULLS.clear()
    HULLS.update(hulls)
    RACE_HULLS.clear()
    RACE_HULLS.update(race_hulls)
    ENGINES.clear()
    ENGINES.update(engines)
    BEAMS.clear()
    BEAMS.update(beams)
    TORPS.clear()
    TORPS.update(torps)
    ENGINE_FUEL.clear()
    ENGINE_FUEL.update(engine_fuel)
    BEAM_MASS.clear()
    BEAM_MASS.update(beam_mass)
    TORP_MASS.clear()
    TORP_MASS.update(torp_mass)
    # HULLFUNC.TXT is optional: without it the PHost defaults apply, exactly
    # like VPA.  It is read after HULLS so Hull = * and Hull = NAME use the
    # game's own hull count and names.
    HULL_FUNCS.replace(
        load_hullfunc(directory, hull_count=max(hulls), hull_names={
            hull_id: spec.name for hull_id, spec in hulls.items()
        })
    )
    return True


def _restore_tables(saved: tuple) -> None:
    *tables, functions = saved
    for table, values in zip(
        (HULLS, RACE_HULLS, ENGINES, BEAMS, TORPS, ENGINE_FUEL, BEAM_MASS, TORP_MASS),
        tables,
    ):
        table.clear()
        table.update(values)
    HULL_FUNCS.replace(functions)


def _snapshot_tables() -> tuple:
    return (
        dict(HULLS),
        dict(RACE_HULLS),
        dict(ENGINES),
        dict(BEAMS),
        dict(TORPS),
        dict(ENGINE_FUEL),
        dict(BEAM_MASS),
        dict(TORP_MASS),
        HULL_FUNCS.copy(),
    )


def reset_shiplist() -> None:
    """Restore the built-in standard ship list and hull functions."""
    _restore_tables(
        (
            _BUILTIN_HULLS,
            _BUILTIN_RACE_HULLS,
            _BUILTIN_ENGINES,
            _BUILTIN_BEAMS,
            _BUILTIN_TORPS,
            _BUILTIN_ENGINE_FUEL,
            _BUILTIN_BEAM_MASS,
            _BUILTIN_TORP_MASS,
            _BUILTIN_HULL_FUNCS,
        )
    )


@contextmanager
def shiplist_from(directory: str | Path | None) -> Iterator[bool]:
    """Use the ship list of *directory* for the duration of the block.

    ``None`` (an RST without a path) keeps the built-in list.  The previous
    tables are always restored, so tests and nested plans stay independent.
    """
    if directory is None:
        yield False
        return
    saved = _snapshot_tables()
    try:
        yield load_shiplist(directory)
    finally:
        _restore_tables(saved)


# ---------------------------------------------------------------------------
# Race inference
# ---------------------------------------------------------------------------
def race_scores(hull_ids) -> dict[int, tuple[int, int]]:
    """Score every race against a set of hull ids.

    Returns ``{race: (hits, -misses)}``: a hull counts as a hit when the race
    can build it.  Shared hulls (freighters) therefore match many races while
    a race-specific warship pins one down.
    """
    ids = [hull for hull in hull_ids if hull in HULLS]
    scores: dict[int, tuple[int, int]] = {}
    for race, allowed in RACE_HULLS.items():
        known = set(allowed)
        hits = sum(1 for hull in ids if hull in known)
        misses = sum(1 for hull in ids if hull not in known)
        scores[race] = (hits, -misses)
    return scores


def race_candidates(hull_ids) -> list[int]:
    """Races that fit *hull_ids* best (empty when there is no evidence)."""
    ids = [hull for hull in hull_ids if hull in HULLS]
    if not ids:
        return []
    scores = race_scores(ids)
    best = max(scores.values())
    return sorted(race for race, score in scores.items() if score == best)


def infer_race(hull_ids, seat: int = 0) -> int:
    """Best guess of the race owning *hull_ids*.

    When several races fit equally well, the player seat is used as a
    tie-breaker (seat *n* commonly plays race *n* in solitaire games), then
    the lowest race number.  Returns 0 when there is no evidence at all.
    """
    candidates = race_candidates(hull_ids)
    if not candidates:
        return seat if 1 <= seat <= len(RACE_NAMES) else 0
    if seat in candidates:
        return seat
    return candidates[0]


def own_race_candidates(world: World) -> list[int]:
    """Races compatible with the hulls this player already owns."""
    hulls = [ship.hull for ship in world.owned_ships]
    candidates = race_candidates(hulls)
    if candidates:
        return candidates
    seat = world.player
    return [seat] if 1 <= seat <= len(RACE_NAMES) else list(RACE_NAMES)


def own_race(world: World) -> int:
    """The player's race, which is the seat in every VGAP game.

    Inferring the race from the fleet breaks as soon as the player owns a
    captured hull: a race-1 empire with one captured Small Deep Space
    Freighter (hull 15, not in race 1's list) used to be taken for a
    Privateer.  The bot then built Privateer hulls and PHost rejected the
    order with "illegal beam number or type in build order".  Hull inference
    is only a fallback for an RST without a valid seat.
    """
    seat = world.player
    if 1 <= seat <= len(RACE_NAMES):
        return seat
    candidates = own_race_candidates(world)
    return candidates[0] if candidates else 0


def buildable_hulls(world: World) -> set[int]:
    """Hulls the player's race can build.

    The seat gives the exact truehull row.  Only without a valid seat is the
    intersection of the candidate races used, and the single best guess when
    that intersection has no armed hull.
    """
    race = own_race(world)
    if race in RACE_HULLS:
        return set(RACE_HULLS[race])
    candidates = own_race_candidates(world)
    if not candidates:
        return set(HULLS)
    common = set(RACE_HULLS[candidates[0]])
    for candidate in candidates[1:]:
        common &= set(RACE_HULLS[candidate])
    combat = [
        hull for hull in common if hull in HULLS and not is_support_hull(hull)
    ]
    if any(
        HULLS[hull].weapon or HULLS[hull].torp or HULLS[hull].bays
        for hull in combat
    ):
        return common
    return set(RACE_HULLS[candidates[0]])


# ---------------------------------------------------------------------------
# Ship roles
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShipRole:
    """What one owned ship is good for."""

    ship_id: int
    hull: int
    role: str
    firepower: int
    mass: int
    cargo: int
    can_sweep: bool
    can_mine: bool
    can_carry: bool
    #: Hull special functions from the game's HULLFUNC.TXT (see
    #: :mod:`vgap_bot.hullfunc`).  Empty when the hull has none.
    functions: frozenset[int] = frozenset()

    @property
    def warship(self) -> bool:
        return self.firepower > 0 and self.role not in ("freighter", "transport")

    @property
    def cloaks(self) -> bool:
        return bool(self.functions & CLOAK_FUNCTIONS)

    @property
    def terraforms(self) -> bool:
        return bool(self.functions & TERRAFORM_FUNCTIONS)

    @property
    def is_alchemy(self) -> bool:
        return FUNC_ALCHEMY in self.functions

    @property
    def is_refinery(self) -> bool:
        return bool(self.functions & {FUNC_REFINERY, FUNC_ADVANCED_REFINERY})

    @property
    def has_ramscoop(self) -> bool:
        return FUNC_RAMSCOOP in self.functions

    @property
    def chunnels(self) -> bool:
        return bool(
            self.functions
            & {
                FUNC_CHUNNELING,
                FUNC_CHUNNEL_SELF,
                FUNC_CHUNNEL_OTHERS,
                FUNC_CHUNNEL_TARGET,
            }
        )

    @property
    def has_glory_device(self) -> bool:
        return bool(
            self.functions & {FUNC_GLORY_DEVICE_LOW, FUNC_GLORY_DEVICE_HIGH}
        )

    @property
    def has_imperial_assault(self) -> bool:
        return FUNC_IMPERIAL_ASSAULT in self.functions

    @property
    def bioscan(self) -> bool:
        return bool(self.functions & {FUNC_BIOSCAN, FUNC_FULL_BIOSCAN})

    @property
    def anti_cloak(self) -> bool:
        return FUNC_ANTI_CLOAK in self.functions

    @property
    def hyperdrive(self) -> bool:
        return FUNC_HYPERDRIVE in self.functions


def classify_hull(hull_id: int) -> str:
    """Role of a hull from its standard specs."""
    spec = HULLS.get(hull_id)
    if spec is None:
        return "unknown"
    if is_carrier(hull_id):
        return "carrier"
    if spec.torp >= 4 and spec.weapon <= 2:
        return "minelayer"
    firepower = spec.firepower
    if firepower == 0:
        return "transport" if spec.cargo >= 200 else "freighter"
    if spec.mass >= 390 and firepower >= 20:
        return "capital"
    if firepower >= 12:
        return "cruiser"
    if firepower >= 4:
        return "escort"
    return "scout"


def classify_ship(ship: Ship) -> ShipRole:
    """Classify one ship from its RST record and hull specs."""
    spec = HULLS.get(ship.hull)
    firepower = ship.wbanks + 2 * ship.tube + 3 * ship.bays
    cargo = spec.cargo if spec else 0
    mass = spec.mass if spec else 0

    if ship.bays > 0:
        role = "carrier"
    elif ship.tube >= 2 and ship.wbanks <= 2:
        role = "minelayer"
    elif firepower == 0:
        role = "transport" if cargo >= 200 else "freighter"
    elif mass >= 390 and firepower >= 20:
        role = "capital"
    elif firepower >= 8:
        role = "cruiser"
    elif firepower >= 3:
        role = "escort"
    else:
        role = "scout"

    return ShipRole(
        ship_id=ship.ID,
        hull=ship.hull,
        role=role,
        firepower=firepower,
        mass=mass,
        cargo=cargo,
        can_sweep=ship.wbanks > 0,
        can_mine=ship.tube > 0 and ship.fish > 0,
        can_carry=ship.bays > 0,
        functions=hull_functions(ship.hull),
    )


def classify_fleet(ships) -> list[ShipRole]:
    return [classify_ship(ship) for ship in ships]


def _empty_logistics_ship(world: World, ship_id: int) -> bool:
    """True for an empty freighter/transport hull.

    Such a hull is a logistics ship, not a scout: it may haul a load or wait
    at an own world, but it must never fly an explore/scout cycle
    (C_NO_EMPTY_FREIGHTER_SCOUT).  The check is hull-based, not only
    role-based, because an armed freighter can be classified ``scout`` while
    its hull is still a cargo hull.  A hull carrying cargo or colonists is
    not empty and may be tasked to move its load.
    """
    entry = world.ships.get(ship_id)
    if entry is None:
        return False
    if classify_hull(entry.ship.hull) not in ("freighter", "transport"):
        return False
    return not entry.has_cargo


# ---------------------------------------------------------------------------
# Threats
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Threat:
    """One enemy contact from the RST target section.

    ``firepower`` is the Romulus-style hull number kept for backward
    compatibility; ``strength`` is the comparable combat power from
    :func:`vgap_bot.combat_power.ship_power` (0.0 when unknown, so an old
    caller constructing a Threat keeps working).
    """

    target_id: int
    owner: int
    race: int
    kind: str
    hull: int
    firepower: int
    position: tuple[int, int] | None
    distance: float | None
    severity: int
    strength: float = 0.0

    @property
    def race_name(self) -> str:
        return RACE_NAMES.get(self.race, "unknown")


def _position_known(x: int, y: int) -> bool:
    return not (x == 0 and y == 0)


def _nearest_own_distance(world: World, position: tuple[int, int]) -> float | None:
    distances = [
        world.map.distance(position, ship.position)
        for ship in world.owned_ships
    ]
    for planet in world.owned_planets:
        known = planet.position or world.map.planet_position(planet.id)
        if known is not None:
            distances.append(world.map.distance(position, known))
    return min(distances) if distances else None


#: Base severity bands of a combat strength (combat-v1 power units), strongest
#: first: (threshold, severity).  A first-wave armed scout (~0.8) has no base
#: band and reaches "serious" only through the distance modifiers, exactly
#: like the old firepower rule did for a 1-gun hull.
STRENGTH_SEVERITY_BANDS: tuple[tuple[float, int], ...] = (
    (25.0, 3),
    (8.0, 2),
    (2.0, 1),
)


def strength_severity(strength: float) -> int:
    """Base severity of a combat strength (0 for an unarmed contact)."""
    try:
        value = float(strength)
    except (TypeError, ValueError):
        value = 0.0
    for threshold, severity in STRENGTH_SEVERITY_BANDS:
        if value >= threshold:
            return severity
    return 0


def hull_strength(hull: int, firepower: int | None = None) -> float:
    """Combat strength of a hull, with the hull firepower as fallback.

    The real rating is :func:`vgap_bot.combat_power.ship_power`.  A ship list
    without combat values (the built-in fallback tables carry no beam/torpedo
    kill) or an unknown hull would rate 0 even when the hull is armed, so the
    Romulus-style firepower is used then.  The same fallback is applied to
    both sides of a force comparison, never to one side only.
    """
    strength = combat_power.ship_power(hull) if hull > 0 else 0.0
    if strength > 0:
        return strength
    if firepower is None:
        spec = HULLS.get(hull)
        firepower = spec.firepower if spec is not None else 0
    return float(max(0, int(firepower or 0)))


def threat_strength(threat) -> float:
    """Combat strength of a contact: ``strength``, else its firepower.

    Older Threat records (and test doubles) have no ``strength`` field or a
    zero one; the firepower estimate keeps them working.
    """
    strength = float(getattr(threat, "strength", 0.0) or 0.0)
    if strength > 0:
        return strength
    return float(max(0, int(getattr(threat, "firepower", 0) or 0)))


def _threat_severity(
    firepower: int,
    distance: float | None,
    kind: str,
    strength: float | None = None,
) -> int:
    power = float(strength or 0.0)
    if power <= 0:
        power = float(firepower or 0)
    severity = strength_severity(power)
    if distance is not None:
        if distance <= 250:
            severity = min(3, severity + 1)
        if distance <= 80:
            severity = min(3, severity + 1)
    if kind == "planet" and distance is not None and distance <= 100:
        severity = min(3, severity + 1)
    return severity


def enemy_hulls(world: World) -> list[int]:
    """Hull ids of every enemy ship seen in targets or VCRs."""
    hulls: list[int] = []
    for target in world.rst.targets:
        if target.owner == 0 or world.is_friendly(target.owner):
            continue
        if target.hull:
            hulls.append(target.hull)
    for vcr in world.rst.vcrs:
        for vessel in (vcr.lship, vcr.rship):
            if (
                vessel.owner != 0
                and not world.is_friendly(vessel.owner)
                and vessel.hull
            ):
                hulls.append(vessel.hull)
    return hulls


def assess_threats(world: World) -> list[Threat]:
    """Rank enemy contacts by how dangerous they are to this empire."""
    global_race = infer_race(enemy_hulls(world), 0)
    threats: list[Threat] = []
    for target in world.rst.targets:
        if target.owner == 0 or world.is_friendly(target.owner):
            continue
        position = (
            (target.x, target.y)
            if _position_known(target.x, target.y)
            else None
        )
        kind = "planet" if target.hull == 0 else "ship"
        firepower = HULLS[target.hull].firepower if target.hull in HULLS else 4
        # A planet contact has no hull rating: its firepower estimate (the
        # defences it may carry) is the fallback strength.
        strength = hull_strength(target.hull, firepower)
        # FIX-15: the owner of the contact names the race.  Hull inference
        # only fills in a contact whose owner is unknown (race 0): a
        # captured hull said "Federation" while the ship belonged to the
        # Cyborg, and every intercept line repeated the wrong name.
        if 1 <= target.owner <= len(RACE_NAMES):
            race = target.owner
        else:
            race = infer_race([target.hull] if target.hull else [], 0)
            if race == 0:
                race = global_race
        distance = (
            _nearest_own_distance(world, position) if position is not None else None
        )
        threats.append(
            Threat(
                target_id=target.id,
                owner=target.owner,
                race=race,
                kind=kind,
                hull=target.hull,
                firepower=firepower,
                position=position,
                distance=distance,
                severity=_threat_severity(firepower, distance, kind, strength),
                strength=strength,
            )
        )
    threats.sort(
        key=lambda threat: (
            -threat.severity,
            threat.distance if threat.distance is not None else 1e9,
            threat.target_id,
        )
    )
    return threats


def nearest_threat(world: World) -> Threat | None:
    threats = assess_threats(world)
    return threats[0] if threats else None


#: Proximity bands of an immediate threat, in light years.  They mirror
#: :data:`vgap_bot.convergence.IMMEDIATE_SHIP_THREAT_DISTANCE` and
#: :data:`vgap_bot.convergence.IMMEDIATE_PLANET_THREAT_DISTANCE`: the planner
#: and the independent audit must use the same numbers or a planned
#: evacuation could not ascend to ``X.emergency_evac``.
IMMEDIATE_SHIP_THREAT_DISTANCE = 80
IMMEDIATE_PLANET_THREAT_DISTANCE = 100


def immediate_threats(threats) -> list[Threat]:
    """Contacts close enough to an owned ship/planet to warrant evacuation.

    Same criteria as the convergence audit (``_immediate_threat``): a known
    position and distance, an armed contact for a ship (a planet contact may
    be unarmed -- its defences are the threat), and the 80/100 ly bands.
    """
    result: list[Threat] = []
    for threat in threats:
        if threat.position is None or threat.distance is None:
            continue
        # An unarmed contact cannot hurt an owned ship: strength 0 with no
        # firepower fallback is a freighter to watch, not an evac trigger.
        # A planet contact may be unarmed -- its defences are the threat.
        if threat.kind != "planet" and threat_strength(threat) <= 0:
            continue
        limit = (
            IMMEDIATE_PLANET_THREAT_DISTANCE
            if threat.kind == "planet"
            else IMMEDIATE_SHIP_THREAT_DISTANCE
        )
        if float(threat.distance) <= limit:
            result.append(threat)
    return result


# ---------------------------------------------------------------------------
# Force balance
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ForceBalance:
    own_firepower: int = 0
    enemy_firepower: int = 0
    own_warships: int = 0
    enemy_contacts: int = 0
    ratio: float = 0.0
    stance: str = "patrol"


def assess_balance(
    world: World, roles, threats
) -> ForceBalance:
    """Compare our warship firepower with the known enemy firepower."""
    roles = list(roles)
    threats = list(threats)
    own_firepower = sum(role.firepower for role in roles if role.warship)
    own_warships = sum(1 for role in roles if role.warship)
    enemy_firepower = sum(threat.firepower for threat in threats)
    if not threats:
        stance = "patrol"
        ratio = 2.0
    else:
        ratio = own_firepower / max(1, enemy_firepower)
        if ratio < 0.6:
            stance = "defend"
        elif ratio < 1.5:
            stance = "raid"
        else:
            stance = "attack"
    return ForceBalance(
        own_firepower=own_firepower,
        enemy_firepower=enemy_firepower,
        own_warships=own_warships,
        enemy_contacts=len(threats),
        ratio=ratio,
        stance=stance,
    )


# ---------------------------------------------------------------------------
# Counter-composition
# ---------------------------------------------------------------------------
@dataclass
class FleetComposition:
    """Roles the fleet should have to counter the observed enemy."""

    enemy_race: int = 0
    stance: str = "patrol"
    wanted: dict[str, int] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)


def counter_composition(
    enemy_race: int,
    enemy_roles=(),
    stance: str = "patrol",
) -> FleetComposition:
    """Choose a fleet mix that counters *enemy_race* and its roles.

    The race profiles follow ``bots/research/RACE-PROFILES.md``: cloakers
    need escorts/sensors, Privateers and Crystals punish isolated ships and
    mines, Robots bring mines and carriers, fighter races need carriers or
    heavy beams.
    """
    enemy_roles = set(enemy_roles)
    wanted: dict[str, int] = {}
    reasons: list[str] = []

    base = {
        "defend": {"escort": 2, "sweeper": 1, "minelayer": 1},
        "raid": {"cruiser": 1, "escort": 1, "sweeper": 1},
        "attack": {"capital": 1, "cruiser": 2, "sweeper": 1},
        "patrol": {"scout": 1, "escort": 1},
    }.get(stance, {"scout": 1})
    wanted.update(base)

    if enemy_race == 3:
        wanted["escort"] = wanted.get("escort", 0) + 1
        wanted["scout"] = wanted.get("scout", 0) + 1
        reasons.append("Birds cloak: bring escorts and sensors, avoid lone ships")
    elif enemy_race == 5:
        wanted["capital"] = wanted.get("capital", 0) + 1
        wanted["escort"] = wanted.get("escort", 0) + 1
        reasons.append("Privateers capture ships: keep crew heavy, escort freighters")
    elif enemy_race == 7:
        wanted["sweeper"] = wanted.get("sweeper", 0) + 2
        wanted["minelayer"] = wanted.get("minelayer", 0) + 1
        reasons.append("Crystals use web mines: sweep them and counter-mine")
    elif enemy_race == 9:
        wanted["sweeper"] = wanted.get("sweeper", 0) + 2
        wanted["cruiser"] = wanted.get("cruiser", 0) + 1
        reasons.append("Robots: heavy mines and carriers; use beams, tech and sweepers")
    elif enemy_race == 2:
        wanted["capital"] = wanted.get("capital", 0) + 1
        reasons.append("Lizards win ground combat: bombard from orbit")
    elif enemy_race == 4:
        wanted["escort"] = wanted.get("escort", 0) + 2
        reasons.append("Fascists use Glory Device: spread out in many small ships")
    elif enemy_race == 8:
        wanted["carrier"] = wanted.get("carrier", 0) + 1
        reasons.append("Evil Empire fields fighters: bring carriers or heavy beams")
    elif enemy_race == 10:
        wanted["minelayer"] = wanted.get("minelayer", 0) + 1
        wanted["sweeper"] = wanted.get("sweeper", 0) + 1
        reasons.append("Rebels sabotage: guard bases and sweep their mines")
    elif enemy_race == 11:
        wanted["escort"] = wanted.get("escort", 0) + 1
        reasons.append("Colonies are fast raiders: interceptors and escorts")
    elif enemy_race == 6:
        wanted["capital"] = wanted.get("capital", 0) + 1
        reasons.append("Cyborgs repair and assimilate: overwhelm with capital ships")
    elif enemy_race == 1:
        wanted["cruiser"] = wanted.get("cruiser", 0) + 1
        reasons.append("Federation has a strong economy and the Loki: hit cruisers")

    if "carrier" in enemy_roles:
        wanted["carrier"] = wanted.get("carrier", 0) + 1
        reasons.append("enemy carriers: answer with your own carriers")
    if "minelayer" in enemy_roles:
        wanted["sweeper"] = wanted.get("sweeper", 0) + 2
        reasons.append("enemy minelayers: bring minesweepers")
    if "cloaker" in enemy_roles:
        wanted["escort"] = wanted.get("escort", 0) + 1
        wanted["scout"] = wanted.get("scout", 0) + 1
        reasons.append("enemy cloakers: bring escorts and sensors")
    if "capital" in enemy_roles:
        wanted["capital"] = wanted.get("capital", 0) + 1
        reasons.append("enemy capital ships: concentrate your own heavies")

    wanted = {role: min(4, count) for role, count in wanted.items() if count > 0}
    return FleetComposition(
        enemy_race=enemy_race,
        stance=stance,
        wanted=wanted,
        reasons=reasons,
    )


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Campaign:
    """A strategic job for the fleet this turn."""

    kind: str
    priority: int
    target_id: int = 0
    position: tuple[int, int] | None = None
    owner: int = 0
    role: str = "escort"
    reason: str = ""


def _defense_point(world: World, threat: Threat) -> tuple[int, int] | None:
    """Own world nearest to a threat, else the threat position itself."""
    if threat.position is None:
        return None
    best: tuple[float, tuple[int, int]] | None = None
    for planet in world.owned_planets:
        known = planet.position or world.map.planet_position(planet.id)
        if known is None:
            continue
        distance = world.map.distance(threat.position, known)
        if best is None or distance < best[0]:
            best = (distance, known)
    if best is not None and best[0] <= 250:
        return best[1]
    return threat.position


#: How a strategy doctrine shifts the priority of each campaign kind.
DOCTRINE_PRIORITY: dict[str, dict[str, int]] = {
    "defend": {"defend": 25, "sweep": 5, "mine": 10},
    "raid": {"intercept": 20, "defend": -10},
    "siege": {"attack_planet": 30, "sweep": 10, "intercept": 5},
    "hunt": {"intercept": 25, "sweep": 5},
    "sweep": {"sweep": 30, "mine": 5},
    "patrol": {},
}


def _doctrine_bonus(doctrine: str, kind: str) -> int:
    return DOCTRINE_PRIORITY.get(doctrine, {}).get(kind, 0)


def plan_campaigns(
    world: World,
    threats,
    balance: ForceBalance,
    composition: FleetComposition,
    *,
    doctrine: str = "",
    explore: bool = True,
) -> list[Campaign]:
    """Turn threats and the wanted fleet mix into ranked campaigns.

    *doctrine* (from a strategy profile) changes what the fleet is willing
    to do -- a defensive race protects its space even without a favourable
    balance, a siege doctrine attacks a planet as soon as it is not losing,
    and the priority table :data:`DOCTRINE_PRIORITY` reorders the rest.
    """
    threats = list(threats)
    # FIX-03: never plan a campaign against a teammate, even when a caller
    # hands in a threat list that still names one.
    threats = [
        threat for threat in threats if not world.is_friendly(threat.owner)
    ]
    campaigns: list[Campaign] = []
    seen: set[tuple[str, int]] = set()

    def add(campaign: Campaign) -> None:
        key = (campaign.kind, campaign.target_id)
        if key in seen:
            return
        seen.add(key)
        campaigns.append(campaign)

    if threats:
        for threat in threats[:3]:
            point = _defense_point(world, threat)
            if balance.stance in ("defend", "raid") or doctrine == "defend":
                add(
                    Campaign(
                        kind="defend",
                        priority=(
                            100
                            - 10 * threat.severity
                            + _doctrine_bonus(doctrine, "defend")
                        ),
                        target_id=threat.target_id,
                        position=point,
                        owner=threat.owner,
                        role="escort",
                        reason=f"{threat.race_name} contact ({threat.kind}) near our space",
                    )
                )
            if threat.kind == "ship" and threat.position is not None:
                add(
                    Campaign(
                        kind="intercept",
                        priority=(
                            90
                            - 10 * threat.severity
                            + _doctrine_bonus(doctrine, "intercept")
                        ),
                        target_id=threat.target_id,
                        position=threat.position,
                        owner=threat.owner,
                        role="cruiser",
                        reason=f"intercept {threat.race_name} ship #{threat.target_id}",
                    )
                )
            if (
                threat.race in (7, 9)
                or threat.kind == "planet"
                or doctrine == "sweep"
            ):
                add(
                    Campaign(
                        kind="sweep",
                        priority=60 + _doctrine_bonus(doctrine, "sweep"),
                        target_id=threat.target_id,
                        position=threat.position,
                        owner=threat.owner,
                        role="sweeper",
                        reason="clear mines around the contact",
                    )
                )
        aggressive = balance.stance == "attack" or (
            doctrine == "siege" and balance.ratio >= 1.0
        )
        if aggressive:
            for threat in threats:
                if threat.kind == "planet":
                    add(
                        Campaign(
                            kind="attack_planet",
                            priority=(
                                70
                                + _doctrine_bonus(doctrine, "attack_planet")
                            ),
                            target_id=threat.target_id,
                            position=threat.position,
                            owner=threat.owner,
                            role="capital",
                            reason=f"attack {threat.race_name} world #{threat.target_id}",
                        )
                    )
                    break
    elif explore:
        # No contacts: send the armed ships out to the closest unowned
        # planets we know coordinates for, so exploration actually scans
        # something instead of flying to random empty space.
        scouts = [
            ship
            for ship in world.owned_ships
            if ship.ship.wbanks or ship.ship.tube or ship.ship.bays
        ]
        count = max(1, min(3, len(scouts)))
        origin = scouts[0].position if scouts else (
            world.map.max_x // 2,
            world.map.max_y // 2,
        )
        unknown: list[tuple[float, int, tuple[int, int]]] = []
        for planet in world.planets.values():
            if planet.is_owned:
                continue
            position = planet.position or world.map.planet_position(planet.id)
            if position is None:
                continue
            unknown.append(
                (world.map.distance(origin, position), planet.id, position)
            )
        # The client map shows every planet, even the ones whose contents are
        # still unknown: they are exactly what scouts should go and scan.
        known_ids = set(world.planets)
        seen_positions = {position for _, _, position in unknown}
        for planet_id, position in world.map.planet_positions.items():
            if planet_id in known_ids or position in seen_positions:
                continue
            unknown.append(
                (world.map.distance(origin, position), planet_id, position)
            )
        unknown.sort()
        for index, (_distance, planet_id, position) in enumerate(
            unknown[:count]
        ):
            add(
                Campaign(
                    kind="explore",
                    priority=20 - index,
                    target_id=planet_id,
                    position=position,
                    role="scout",
                    reason=f"explore unknown planet #{planet_id}",
                )
            )
        if not unknown:
            center_x = world.map.max_x // 2
            center_y = world.map.max_y // 2
            for index in range(count):
                angle = 2 * math.pi * index / count
                point = (
                    max(
                        1,
                        min(
                            world.map.max_x - 1,
                            int(center_x + 600 * math.cos(angle)),
                        ),
                    ),
                    max(
                        1,
                        min(
                            world.map.max_y - 1,
                            int(center_y + 600 * math.sin(angle)),
                        ),
                    ),
                )
                add(
                    Campaign(
                        kind="explore",
                        priority=20 - index,
                        target_id=index + 1,
                        position=point,
                        role="scout",
                        reason="no contacts: explore and find the enemy",
                    )
                )

    if composition.wanted.get("minelayer", 0) > 0 and world.owned_planets:
        planet = world.owned_planets[0]
        point = planet.position or world.map.planet_position(planet.id)
        add(
            Campaign(
                kind="mine",
                priority=40 + _doctrine_bonus(doctrine, "mine"),
                target_id=planet.id,
                position=point,
                owner=0,
                role="minelayer",
                reason="protect the border with a minefield",
            )
        )

    campaigns.sort(key=lambda campaign: (-campaign.priority, campaign.kind))
    return campaigns


# ---------------------------------------------------------------------------
# Fleet tasks
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShipTask:
    """One mission/waypoint assignment for a ship."""

    ship_id: int
    role: str
    mission: int
    waypoint: tuple[int, int] | None
    target_id: int
    enemy: int
    speed: int
    reason: str
    #: Owner race of :attr:`target_id` when the planner knows it (FIX-04:
    #: the primary enemy must match the target owner, not the global threat).
    target_owner: int = 0
    #: Absolute cargo values to set at :attr:`load_planet` (0x0B..0x12).
    load: dict[int, int] = field(default_factory=dict)
    #: Absolute planet cargo values after the load (0x19, 0x1D, 0x1E, 0x1F).
    planet_load: dict[int, int] = field(default_factory=dict)
    load_planet: int = 0
    #: Extra rule sources for the decision log (expert:E7, ...).
    rule_refs: tuple[str, ...] = ()
    #: Waypoint as a delta from the ship position (the TRN format stores
    #: dx/dy, not absolute coordinates).
    waypoint_delta: tuple[int, int] | None = None
    #: Friendly code to set before a cargo transfer (must match the planet).
    fcode: bytes | None = None
    #: Fuel on board when the task was planned (always logged, so the
    #: analyzer can check "mission without fuel" and "Hissssss without fuel").
    fuel: int | None = None
    #: The ship does not move but the RST still has an old waypoint: a
    #: waypoint order of (0, 0) must be written to clear it.  Warp 0 alone
    #: would leave the stale target in the ship record.
    clear_waypoint: bool = False
    #: Role assigned by the situation allocator (FIX-106), empty for tasks
    #: built by direct callers/tests that know nothing about it.
    assigned_role: str = ""
    #: Per-ship situation snapshot for the decision log (mode/threat/fuel).
    situation: dict = field(default_factory=dict)
    #: Cargo to unload to :attr:`load_planet` with the 0x08 unload order
    #: (keys "T"/"D"/"M"/"Col"/"S").  Paired with the absolute ship-cargo
    #: debits in :attr:`load` this is the transfer PHost accepts for a
    #: planet that is not ours yet -- setting the planet's own cargo (the
    #: paired mechanism used for owned worlds) is silently ignored there
    #: (FIX-107 probe B3: owner stayed 0, ship kept its colonists).
    unload: dict = field(default_factory=dict)
    #: The unload target is our own planet, so the 0x08 beam-down must not
    #: be written: a same-race transfer is a client-side operation and the
    #: 0x08 would credit the planet a second time on top of the paired
    #: absolute orders (PHost then reports the cargo as materialized and
    #: ignores the whole turn with a Red Alert).
    paired_unload: bool = False
    #: Absolute fuel after handing fuel to another ship (0x0B) for the
    #: giving tanker.  The receiving ship carries the matching increase in
    #: :attr:`fuel_target`.  Same-race transfers are a direct client-side
    #: operation: PHost only accepts them as two balanced absolute values.
    #: A 0x09 "unload to ship" is refused between ships of the same player
    #: ("cannot transfer to ship") and the unmatched receiver value then
    #: turns the whole TRN red.
    fuel_give: int | None = None
    #: Absolute fuel after receiving fuel from :attr:`fuel_give` (0x0B).
    fuel_target: int | None = None
    #: A tanker leg: the ping-pong hold must never park it.
    logistics: bool = False
    #: Ship id towed by this task (mission 7, TRN order 0x06).  A tanker
    #: tugs a weak-engined ship instead of waiting for it forever.
    tow: int = 0
    #: Stable segment id from the TaskLedger (spec 3.1).  Empty when the
    #: ledger is not active; the frozen dataclass gets it via
    #: ``dataclasses.replace`` in ``TaskChoice.applied``.
    task_id: str = ""
    #: Planner owner of the task (``combat``, ``tanker``, ...), from the
    #: ledger owner table.  Also filled by ``TaskChoice.applied``.
    owner: str = ""
    #: Stable id shared by both halves of a tanker/tow pair (spec 3.4, I5).
    #: The ledger groups the halves by it even when a planner rewrote one.
    pair_id: str = ""
    #: ``giver``/``receiver`` for a fuel transfer, ``tug``/``towed`` for a tow.
    pair_role: str = ""



def ship_mass(ship: Ship, *, extra_fuel: int = 0) -> int:
    """Total ship mass used by the PHost fuel formula.

    Hull mass plus mounted weapons, torpedoes in the tubes, the torpedo
    stock, fuel, colonists and every cargo type.  ``extra_fuel`` lets the
    caller evaluate a ship *after* refuelling without mutating the record.
    """
    spec = HULLS.get(ship.hull)
    mass = spec.mass if spec else 100
    if ship.wbanks > 0:
        mass += ship.wbanks * BEAM_MASS.get(ship.weapon, 0)
    if ship.tbanks > 0:
        mass += ship.tbanks * TORP_MASS.get(ship.tube, 0)
    mass += (
        ship.fish
        + ship.eleN
        + extra_fuel
        + ship.col
        + ship.eleS
        + ship.eleT
        + ship.eleD
        + ship.eleM
    )
    return max(1, mass)


def fuel_usage(
    ship: Ship, distance: float, warp: int, *, extra_fuel: int = 0
) -> int:
    """Fuel burnt to travel *distance* at *warp* (PHost ``Fuel Usage``).

    ``Trunc((ERnd(mass/10) * Distance * Engine_fuel_usage) /
    (10000 * Max_dist))`` with ``Max_dist = warp^2``.  Distances are
    rounded up: never underestimate the fuel a trip needs.
    """
    warp = int(warp)
    if warp <= 0 or distance <= 0:
        return 0
    warp = min(9, warp)
    table = ENGINE_FUEL.get(ship.eng or 1) or ENGINE_FUEL[1]
    consumption = table[warp - 1]
    mass = ship_mass(ship, extra_fuel=extra_fuel)
    mass10 = (mass + 5) // 10  # ERnd(mass / 10)
    travelled = int(math.ceil(distance))
    return (mass10 * travelled * consumption) // (10000 * warp * warp)


def fuel_reserve(usage: int) -> int:
    """Fuel kept for the return trip or a detour (Romulus ``beamUpFuel``)."""
    return usage * 2 + 10


def trip_fuel(ship: Ship, distance: float, warp: int) -> tuple[int, int]:
    """One-way fuel and the fuel including reserve for this trip.

    Loading fuel raises the ship mass and therefore the burn, so the
    reserve is re-evaluated a few times until it is stable.  The first
    value is the burn with the fuel currently on board.
    """
    one_way = fuel_usage(ship, distance, warp)
    target = fuel_reserve(one_way)
    for _ in range(4):
        usage = fuel_usage(ship, distance, warp, extra_fuel=target)
        new_target = fuel_reserve(usage)
        if new_target == target:
            break
        target = new_target
    return one_way, target


def fuel_tank(ship: Ship) -> int:
    spec = HULLS.get(ship.hull)
    return spec.fuel if spec else 100


def optimal_warp(distance) -> int:
    """BIOS/E5 turn-minimal warp for *distance*.

    ``argmin`` over ``W = 2..9`` of ``(ceil(D / W^2), W)``: the fewest
    travel turns first, then the smallest warp.  Warp 1 is never chosen.
    ``None`` or ``distance <= 1`` yield 0 (no move).
    """
    if distance is None:
        return 0
    try:
        d = float(distance)
    except (TypeError, ValueError):
        return 0
    if d <= 1:
        return 0
    best_turns: int | None = None
    best_warp = 0
    for warp in range(MIN_MOVING_WARP, 10):
        turns = int(math.ceil(d / float(warp * warp)))
        if best_turns is None or turns < best_turns:
            best_turns = turns
            best_warp = warp
    return best_warp


class RouteFuel(int):
    """Required fuel load for one route, as an ``int`` total fuel level.

    Subclasses ``int`` so legacy callers comparing the load with ``==`` keep
    working, while the burn breakdown stays available as attributes.
    """

    def __new__(
        cls,
        load,
        *,
        burn_out: int = 0,
        burn_back: int = 0,
        round_trip: int | None = None,
        forecast: int = 0,
        turns: int = 0,
        warp: int = 0,
    ):
        obj = super().__new__(cls, int(load))
        obj.load = int(load)
        obj.burn_out = int(burn_out)
        obj.burn_back = int(burn_back)
        obj.round_trip = (
            int(round_trip) if round_trip is not None else int(burn_out) + int(burn_back)
        )
        obj.forecast = int(forecast)
        obj.turns = int(turns)
        obj.warp = int(warp)
        return obj

    @property
    def required(self) -> int:
        return int(self)

    @property
    def required_load(self) -> int:
        return int(self)

    @property
    def target(self) -> int:
        return int(self)

    @property
    def one_way(self) -> int:
        return self.burn_out

    def __iter__(self):
        yield int(self)
        yield self.burn_out
        yield self.burn_back
        yield self.round_trip
        yield self.forecast
        yield self.turns

    def __len__(self) -> int:
        return 6

    def __getitem__(self, index):
        return tuple(self)[index]

    def __eq__(self, other):
        if isinstance(other, RouteFuel):
            return int(self) == int(other)
        if isinstance(other, int) and not isinstance(other, bool):
            return int(self) == other
        if isinstance(other, (tuple, list)):
            return tuple(self) == tuple(other)
        return NotImplemented

    def __hash__(self):
        return int.__hash__(int(self))

    def __repr__(self) -> str:
        return (
            f"RouteFuel(load={int(self)}, burn_out={self.burn_out}, "
            f"burn_back={self.burn_back}, round_trip={self.round_trip}, "
            f"forecast={self.forecast}, turns={self.turns}, warp={self.warp})"
        )


def route_fuel(ship, distance=None, warp=None, *args, **kwargs):
    """Required fuel load for one route (PHost fuel formula, fixed point).

    Returns a :class:`RouteFuel` (an ``int`` total fuel level to have on
    board) carrying the burn breakdown.

    Unknown/neutral target (the default when no target fuel data is given):
    ``load = ceil(one_way_burn * 1.2)`` (at least the one-way burn).

    Known planet target: ``round_trip = burn_out + burn_back`` (same
    distance/warp unless return params are supplied); the fuel forecast at
    arrival turn ``N`` is ``surface_fuel + mining_rate * turns``, capped by
    ``core_reserve`` when provided; ``load = (round_trip - forecast) +
    ceil(10 % of the positive need)``, but never less than the outbound leg
    plus a 20 % reserve margin.  Fixed point accounts for the loaded fuel mass.
    """
    original_kwargs = dict(kwargs)
    if distance is None and args:
        distance = args[0]
        args = args[1:]
    if warp is None and args:
        warp = args[0]
        args = args[1:]

    def kw(*names, default=None):
        for name in names:
            if name in kwargs:
                return kwargs.pop(name)
        return default

    if distance is None:
        distance = kw(
            "distance",
            "dist",
            "d",
            "distance_out",
            "out_distance",
            default=None,
        )
    if warp is None:
        warp = kw("warp", "speed", "w", "warp_out", "out_warp", default=None)

    return_distance = kw(
        "return_distance",
        "return_dist",
        "back_distance",
        "distance_back",
        "return_d",
        "back",
        default=None,
    )
    if return_distance is None:
        return_distance = distance
    return_warp = kw(
        "return_warp",
        "return_speed",
        "back_warp",
        "warp_back",
        "return_w",
        default=None,
    )
    if return_warp is None:
        return_warp = warp

    planet = kw(
        "planet",
        "destination",
        "target",
        "dest",
        "target_planet",
        "target_obj",
        "arrival_planet",
        default=None,
    )
    surface_fuel = kw(
        "surface_fuel",
        "surface",
        "surface_n",
        "target_surface_fuel",
        "arrival_surface",
        "planet_surface_fuel",
        default=None,
    )
    mining_rate = kw(
        "mining_rate",
        "mining",
        "rate",
        "planet_mining_rate",
        default=None,
    )
    turns = kw(
        "turns",
        "turn",
        "N",
        "arrival_turn",
        "arrival_turns",
        "arrival_turn_count",
        default=None,
    )
    core_reserve = kw(
        "core_reserve",
        "core",
        "planet_core_reserve",
        "core_cap",
        "core_fuel",
        default=None,
    )

    if planet is not None:
        if surface_fuel is None:
            try:
                surface_fuel = planet.mined("N")
            except Exception:
                surface_fuel = getattr(planet, "surface_fuel", 0)
        if mining_rate is None:
            try:
                mining_rate = fuel_mining_rate(planet)
            except Exception:
                mining_rate = getattr(planet, "mining_rate", 0)
        if core_reserve is None:
            try:
                core_reserve = planet.ground("N")
            except Exception:
                core_reserve = getattr(planet, "core_reserve", None)

    if surface_fuel is None:
        surface_fuel = 0
    if mining_rate is None:
        mining_rate = 0

    if turns is None:
        try:
            d = float(distance)
            w = int(warp)
            turns = int(math.ceil(d / float(w * w))) if w > 0 else 1
        except Exception:
            turns = 1
    if not turns or turns < 1:
        turns = 1

    unknown = kw("unknown", "neutral", "is_unknown", "one_way", default=None)
    known = kw("known", "known_target", "is_known", "has_target", default=None)
    round_trip_flag = kw("round_trip", default=None)

    has_target_info = any(
        key in original_kwargs
        for key in (
            "surface_fuel",
            "surface",
            "surface_n",
            "target_surface_fuel",
            "arrival_surface",
            "planet_surface_fuel",
            "mining_rate",
            "mining",
            "rate",
            "planet_mining_rate",
            "turns",
            "turn",
            "N",
            "arrival_turn",
            "arrival_turns",
            "arrival_turn_count",
            "core_reserve",
            "core",
            "planet_core_reserve",
            "core_cap",
            "core_fuel",
            "planet",
            "destination",
            "target",
            "dest",
            "target_planet",
            "target_obj",
            "arrival_planet",
            "return_distance",
            "return_dist",
            "back_distance",
            "distance_back",
            "return_d",
            "back",
            "return_warp",
            "return_speed",
            "back_warp",
            "warp_back",
            "return_w",
        )
    )

    if unknown is True:
        known_bool = False
    elif known is True or round_trip_flag is True:
        known_bool = True
    elif planet is not None:
        known_bool = True
    elif has_target_info:
        known_bool = True
    else:
        known_bool = False

    try:
        ship_ele = int(ship.eleN)
    except Exception:
        ship_ele = 0
    try:
        tank = int(fuel_tank(ship))
    except Exception:
        tank = 100
    try:
        dist_out = float(distance)
    except (TypeError, ValueError):
        dist_out = 0.0
    try:
        warp_out = int(warp)
    except (TypeError, ValueError):
        warp_out = 0
    try:
        dist_back = float(return_distance)
    except (TypeError, ValueError):
        dist_back = dist_out
    try:
        warp_back = int(return_warp)
    except (TypeError, ValueError):
        warp_back = warp_out

    if dist_out <= 0 or warp_out <= 0:
        return RouteFuel(
            max(0, min(ship_ele, tank)),
            burn_out=0,
            burn_back=0,
            round_trip=0,
            forecast=0,
            turns=0,
            warp=warp_out,
        )

    def burn(dist, wrp, extra):
        try:
            return int(fuel_usage(ship, dist, wrp, extra_fuel=extra))
        except Exception:
            return 0

    outbound_turns = int(math.ceil(dist_out / float(warp_out * warp_out)))

    if not known_bool:
        load = max(0, ship_ele)
        for _ in range(32):
            extra = max(0, load - ship_ele)
            one_way_burn = burn(dist_out, warp_out, extra)
            candidate = one_way_burn
            if one_way_burn > 0:
                candidate = max(candidate, int(math.ceil(one_way_burn * 1.2)))
            candidate = min(max(candidate, ship_ele), tank)
            if candidate == load:
                break
            load = candidate
        extra = max(0, load - ship_ele)
        one_way_burn = burn(dist_out, warp_out, extra)
        candidate = one_way_burn
        if one_way_burn > 0:
            candidate = max(candidate, int(math.ceil(one_way_burn * 1.2)))
        candidate = min(max(candidate, ship_ele), tank)
        load = candidate
        return RouteFuel(
            load,
            burn_out=one_way_burn,
            burn_back=0,
            round_trip=one_way_burn,
            forecast=0,
            turns=outbound_turns,
            warp=warp_out,
        )

    load = max(0, ship_ele)
    surface = int(surface_fuel or 0)
    rate = int(mining_rate or 0)
    core = core_reserve
    for _ in range(32):
        extra = max(0, load - ship_ele)
        burn_out = burn(dist_out, warp_out, extra)
        burn_back = burn(dist_back, warp_back, extra)
        round_trip = burn_out + burn_back
        forecast = surface + rate * int(turns)
        if core is not None:
            try:
                forecast = min(forecast, int(core))
            except (TypeError, ValueError):
                pass
        if forecast < 0:
            forecast = 0
        need = round_trip - forecast
        margin = int(math.ceil(burn_out * 0.2)) if burn_out > 0 else 0
        minimum = max(burn_out, burn_out + margin)
        if need > 0:
            candidate = need + int(math.ceil(need * 0.1))
        else:
            candidate = minimum
        candidate = max(candidate, minimum, burn_out)
        candidate = min(max(candidate, ship_ele), tank)
        if candidate == load:
            break
        load = candidate
    extra = max(0, load - ship_ele)
    burn_out = burn(dist_out, warp_out, extra)
    burn_back = burn(dist_back, warp_back, extra)
    round_trip = burn_out + burn_back
    forecast = surface + rate * int(turns)
    if core is not None:
        try:
            forecast = min(forecast, int(core))
        except (TypeError, ValueError):
            pass
    if forecast < 0:
        forecast = 0
    need = round_trip - forecast
    margin = int(math.ceil(burn_out * 0.2)) if burn_out > 0 else 0
    minimum = max(burn_out, burn_out + margin)
    if need > 0:
        candidate = need + int(math.ceil(need * 0.1))
    else:
        candidate = minimum
    candidate = max(candidate, minimum, burn_out)
    candidate = min(max(candidate, ship_ele), tank)
    load = candidate
    return RouteFuel(
        load,
        burn_out=burn_out,
        burn_back=burn_back,
        round_trip=round_trip,
        forecast=forecast,
        turns=int(turns),
        warp=warp_out,
    )



#: Neutronium a planet keeps for expansion.  Below this floor only an
#: explicit paired load (ship cargo + planet cargo in the same turn) may
#: spend it; the base refuel mission already used the same reserve.
FUEL_PLANET_RESERVE = 1000

#: Turns a dry-surface planet with no mines is assumed to need before its
#: core can fuel a ship (ranking only; a real source is always preferred).
FUEL_CORE_HORIZON = 20

#: Ships that may wait for fuel at one planet.  A whole fleet queued on a
#: single world drains it and hides a dry source behind a long line.
FUEL_QUEUE_LIMIT = 3

#: Consecutive turns a ship may wait for fuel before the planner escalates
#: (another source, defence without mission 11, or conservation).
FUEL_WAIT_LIMIT = 5

#: A tanker keeps this much fuel for its own return trip after a delivery.
TANKER_FUEL_MARGIN = 5

#: Minimum fuel a freighter needs before it is sent out as a tanker: below
#: this it cannot reach a dry ship and still come home to a fuel source.
TANKER_MIN_FUEL = 10

#: Minimum fuel tank of a hull used as a tanker.  0x0B moves fuel between
#: fuel tanks, not through a cargo bay: a big cargo hold is not what makes a
#: tanker.  The Neutronic Fuel Carrier (2 kt cargo, 900 kt tank) is the hull
#: built for the job, so the old cargo-only test excluded exactly it.
TANKER_MIN_TANK = 50

#: Contract roles that may lend a hull to the tanker pass.  A scout contract
#: is a recon cycle (explore/sweep/fuel for itself), not a fuel-transfer job:
#: taking that hull for a tanker pair makes the task violate the contract.
#: ``other`` has no role-specific ban; a ship without a contract is free.
TANKER_CONTRACT_ROLES = frozenset(
    {
        ship_contracts.ROLE_FREIGHTER,
        ship_contracts.ROLE_ALCHEMY,
        ship_contracts.ROLE_OTHER,
    }
)

#: Reviews a tanker pair may go without closing the distance before the
#: assignment is cancelled and the tanker is banned for a while.
TANKER_STALL_LIMIT = 3

#: Turns a tanker that failed a delivery is not assigned again.
TANKER_BAN_TURNS = 5

#: Turns a tanker assignment is kept before the planner re-evaluates it.
TANKER_ASSIGN_TURNS = 12

#: ETA a *new* tanker pair may have when the receiver has not waited past
#: :data:`FUEL_WAIT_LIMIT` yet.  A pair arriving after the horizon only turns
#: the wait into a terminal one; a patient receiver still takes longer trips.
TANKER_PAIR_ETA_LIMIT = 4

#: Minimum fuel one delivery must move.  A 1-2 kt handout costs the tanker
#: more fuel than it gives: below this the trip is not worth assigning.
TANKER_MIN_DELIVERY = 10

#: A relocation Hissssss keeps this much fuel after arriving: mission 9
#: does nothing on an empty tank, so the ship must arrive with fuel to hiss.
HISS_MIN_ARRIVAL_FUEL = 2

#: Hissers the planner moves to one relocation target.  More only stack on
#: the same planet; the next target still gains income from one or two.
HISS_MAX_PER_TARGET = 2

#: A ping-pong pair is handed to the defender after this many bans: the
#: doubled ban must not keep re-arming the same ship forever.
PINGPONG_STRIKE_LIMIT = 2

#: Turns a role is kept before the allocator may change it again; an
#: explicit target loss or a new threat bypasses the wait (FIX-09).
ROLE_HOLD_TURNS = 3

#: A<->B role alternations before the more combat/specialised role wins
#: and the pair stops ping-ponging (FIX-09).
ROLE_FLIP_LIMIT = 3

#: Turns a scout may chase one target before the memory forces another
#: (FIX-10): a target that never becomes reachable must not pin the ship.
SCOUT_HOLD_LIMIT = 20

#: First wave (early strategy): 4-6 tiny cheap scout-colonizers, one per
#: colonisation sector.  A hull heavier than a light scout is not "very
#: small and cheap" and never joins the wave.
FIRST_WAVE_MIN = 4
FIRST_WAVE_MAX = 6

#: Colonists a first-wave ship carries when its hold allows: every arrival
#: drops exactly one, so this is also the number of planets it can claim.
FIRST_WAVE_COLONISTS = 20

#: Turns from the game start in which the one-time first wave may still be
#: ordered.  The wave is an initial investment, not a standing replacement
#: pool: after the window a dead scout is NOT rebuilt, even when the number of
#: unoccupied planets would still ask for a full wave.  Without the cutoff
#: every lost hull re-opened ``first_wave_need`` and the base re-ordered
#: armed hulls forever instead of moving on to the phase-2 freighter.
#: Ten turns leave room for the scout-drive tech and the 4-6 one-per-turn
#: hulls.  The window is a plain turn number so the decision stays
#: deterministic across runs (no hidden memory is needed to reproduce it).
FIRST_WAVE_BUILD_WINDOW = 10

#: How far a visible enemy ship may be for a first-wave scout to intercept.
#: A contact at the same position always counts.  Beyond this the chase only
#: burns the wave's fuel and steals the hull from the empire's own jobs
#: (e.g. a Lizard Hissssss), so the ordinary cycle continues.
FIRST_WAVE_INTERCEPT_RANGE = 150

#: Smallest hold that still helps a colony before the first alchemy ship.
#: A 2 kt fuel skiff is not a colonisation freighter and must not win the
#: "keep the base busy" slot over a real hold.
EARLY_FREIGHTER_MIN_CARGO = 20


def first_wave_window_open(world: World) -> bool:
    """True while the initial first-wave build window is still open."""
    return int(getattr(world, "turn", 0) or 0) <= FIRST_WAVE_BUILD_WINDOW

#: Turns an interceptor may need to reach a contact (FIX-11).  A target
#: farther than this is not an intercept: the raid lands before the ship
#: arrives and the chase only burns fuel.
INTERCEPT_MAX_TURNS = 5

#: Turns a waypoint stays banned after an A-B-A ping-pong between
#: planners (FIX-13: the ban survives the turn, unlike the scout-only
#: in-memory avoid).
PINGPONG_BAN_TURNS = 10

#: Turns the planner keeps the chosen task while a ping-pong is broken.
PINGPONG_HOLD_TURNS = 3

#: Consecutive turns a ship may be kept in a ping-pong hold.  A full-tank
#: ship must not sit for dozens of turns just because a ban is active: after
#: this the task is handed to the defender.
PINGPONG_HOLD_LIMIT = 10

#: Turns a fallback task (garrison, sensor sweep, support reserve) may be
#: repeated before the idle pass rotates the ship to another job.
PARKED_TURN_LIMIT = 10

#: Rotation attempts one intent segment gets in enforce.  After this the
#: parking pass pins the current task and stops rotating: a stuck hull must
#: not create a new segment/event every turn (candidate-v3 rotation churn).
ROTATION_ATTEMPT_LIMIT = 3

#: A sensor sweep is only useful while something is in range: a sweep that
#: stays at one point is rotated sooner than a garrison hold (the pattern
#: capped a parked sweep at 9 turns and the check is 5).
SENSOR_SWEEP_TURN_LIMIT = 5

#: After a sweep times out on a point, no new sweep is issued there for this
#: many turns: the idle pass would otherwise re-create the same mission 5.
SENSOR_SWEEP_BLOCK_TURNS = 10

#: Radius within which an unknown sector or a contact makes a sensor sweep
#: meaningful; a sweep with nothing in range only parks the ship.
SENSOR_SWEEP_RADIUS = 150

#: Interceptors allowed per contact (FIX-11).  More ships on one threat
#: just stack on the same waypoint instead of covering anything.
MAX_INTERCEPTORS_PER_THREAT = 2

#: Roles that fight (or directly support a fight).  A new combat role may
#: replace a non-combat one immediately: that is an explicit threat.
COMBAT_ROLES = frozenset(
    {
        "attacker",
        "defender",
        "escort",
        "hisser",
        "interceptor",
        "minelayer",
        "sweeper",
    }
)

#: How combat/specialised a role is, for the A<->B tie-break (FIX-09).
#: Higher wins; a tie keeps the current role to avoid a pointless change.
ROLE_SPECIALISATION = {
    "garrison": 0,
    "logistics": 1,
    "scout": 2,
    "refuel": 3,
    "colonizer": 4,
    "support": 5,
    "hisser": 6,
    "minelayer": 6,
    "sweeper": 6,
    "escort": 7,
    "defender": 8,
    "attacker": 9,
    "interceptor": 9,
}


def fuel_mining_rate(planet: WorldPlanet) -> int:
    """Neutronium the planet's mines extract per turn (PHost Mining formula).

    ``Max_minerals_mined = Round(Mining_rate * Mine_count / 100)`` with
    ``Mining_rate = Round(RaceMiningRate * Mineral_density / 100)``; the
    standard ``RaceMiningRate`` is 100.
    """
    if planet.ground("N") <= 0:
        return 0
    density = max(0, min(100, planet.density("N")))
    return (density * max(0, planet.mines) + 50) // 100


def fuel_potential(planet: WorldPlanet) -> int:
    """Neutronium usable as fuel: surface stock plus the mineable core.

    A planet with a dry surface but a rich core is still valuable: once
    mining runs it becomes a fuel source.  The core is weighted by its
    mineral density (the share PHost can actually extract), so a dense core
    ranks above a thin one.
    """
    surface = max(0, planet.mined("N"))
    core = max(0, planet.ground("N"))
    density = max(0, min(100, planet.density("N")))
    return surface + core * density // 100


def fuel_source_note(planet: WorldPlanet) -> str:
    """Short reason suffix describing surface and core fuel."""
    surface = max(0, planet.mined("N"))
    core = max(0, planet.ground("N"))
    if core <= 0:
        return ""
    return (
        f" (surface {surface} kt + core {core} kt at "
        f"{max(0, min(100, planet.density('N')))}% = "
        f"{fuel_potential(planet)} kt potential)"
    )


def planet_can_refuel(
    world: World,
    planet: WorldPlanet,
    ship: Ship | None = None,
    *,
    paired_loads: set[int] | frozenset[int] = frozenset(),
    queue: dict[int, int] | None = None,
    queue_limit: int = FUEL_QUEUE_LIMIT,
    waive_reserve: bool = False,
) -> bool:
    """True when *planet* can give fuel to *ship* now or after mining.

    The surface stock is the immediate source, but a rich core counts too
    (:func:`fuel_potential`) *when mines can extract it*: mining turns it
    into fuel in a few turns, so a planet with a dry surface is not written
    off -- but a core with no mine never becomes fuel and is not a reason to
    wait.  A planet is a real
    source when it holds at least :data:`FUEL_PLANET_RESERVE` kt on the
    surface or in the mineable core, or when the plan explicitly loads fuel
    from it with paired TRN cargo orders.  *waive_reserve* lets a dry ship
    take the last neutronium on the fuel-wait path: getting it moving again
    matters more than the expansion reserve.  Role allocation keeps the
    reserve by default.  *queue* caps how many ships may wait on one
    planet.
    """
    surface = max(0, planet.mined("N"))
    potential = fuel_potential(planet)
    # A core is only fuel once the mines extract it: without a single mine
    # the surface stock never grows, so waiting next to it is a dead end
    # (source-hold-no-load).  ``fuel_mining_rate`` is 0 when there is no
    # mine or no core left.
    mineable = fuel_mining_rate(planet) > 0
    usable = potential if mineable else surface
    if surface <= 0 and usable <= 0:
        return False
    if (
        surface <= 0
        and usable < FUEL_PLANET_RESERVE
        and not waive_reserve
    ):
        return False
    if (
        max(surface, usable) < FUEL_PLANET_RESERVE
        and planet.id not in paired_loads
        and not (
            waive_reserve and (ship is None or ship.eleN < 1)
        )
    ):
        return False
    if ship is not None and ship.eleN >= fuel_tank(ship):
        return False
    if queue is not None and queue.get(planet.id, 0) >= queue_limit:
        return False
    return True


def planet_refuel_refusal(
    world: World,
    planet: WorldPlanet,
    ship: Ship | None = None,
    *,
    paired_loads: set[int] | frozenset[int] = frozenset(),
    queue: dict[int, int] | None = None,
    queue_limit: int = FUEL_QUEUE_LIMIT,
    waive_reserve: bool = False,
) -> str:
    """Name the condition that makes :func:`planet_can_refuel` refuse.

    The old reasons only said "refuel at #N", repeated for dozens of turns
    while the planet gave nothing.  This returns the actual bottleneck --
    surface stock, core potential, the expansion reserve, a full tank or a
    full waiting queue -- with the real numbers, or an empty string when the
    planet can refuel the ship.
    """
    surface = max(0, planet.mined("N"))
    potential = fuel_potential(planet)
    rate = fuel_mining_rate(planet)
    reserve = (
        0
        if waive_reserve and (ship is None or ship.eleN < 1)
        else FUEL_PLANET_RESERVE
    )
    if surface <= 0 and potential <= 0:
        return (
            f"no neutronium: surface {surface} kt, core potential "
            f"{potential} kt below the {FUEL_PLANET_RESERVE} kt reserve"
        )
    if surface <= 0 and potential < FUEL_PLANET_RESERVE and reserve > 0:
        return (
            f"no neutronium: surface {surface} kt, core potential "
            f"{potential} kt below the {FUEL_PLANET_RESERVE} kt reserve"
        )
    if surface <= 0 and rate <= 0:
        return (
            f"surface 0 kt: core potential {potential} kt is not mined "
            f"(no mines on the planet, owner #{planet.owner})"
        )
    if surface <= 0 and reserve > 0:
        return (
            f"surface 0 kt: core potential {potential} kt is not mined yet "
            f"(mines give {rate} kt/turn)"
        )
    if (
        max(surface, potential if rate > 0 else 0) < FUEL_PLANET_RESERVE
        and planet.id not in paired_loads
        and reserve > 0
    ):
        return (
            f"surface {surface} kt + core potential {potential} kt below "
            f"the {FUEL_PLANET_RESERVE} kt reserve (no paired load)"
        )
    if ship is not None and ship.eleN >= fuel_tank(ship):
        return f"tank full ({ship.eleN}/{fuel_tank(ship)} kt)"
    if queue is not None and queue.get(planet.id, 0) >= queue_limit:
        return (
            f"fuel queue full ({queue.get(planet.id, 0)}/{queue_limit} "
            "ships waiting)"
        )
    return ""


def _fuel_for_trip(
    ship: Ship,
    distance: float | None,
    warp: int,
    *,
    margin: float = 0.0,
) -> int:
    """Fuel worth loading for a trip: its return reserve, capped by the tank.

    Waiting for a *full* tank is a deadlock when the source cannot fill it;
    the ship only needs :func:`trip_fuel` (out and back) for this leg.  With
    no leg to plan, the tank itself is the target.  *margin* raises the load
    above the one-way burn by that share (a scout takes at least +20 %: a
    neutral planet often has fuel to beam up without stopping).
    """
    if distance is None or warp <= 0:
        return fuel_tank(ship)
    one_way, reserve = trip_fuel(ship, distance, warp)
    wanted = reserve
    if margin > 0:
        wanted = max(
            wanted, one_way + int(math.ceil(one_way * margin)) + 5
        )
    return min(fuel_tank(ship), max(1, wanted))


def _travel_warp(
    ship: Ship,
    distance: float | None,
    *,
    urgent: bool,
    one_way: bool = False,
) -> int:
    """Warp that reaches *distance* in the fewest turns, then the cheapest.

    Never returns 1: warp 1 is a one-light-year hop, i.e. standing still
    (expert rule).  For every warp 2..9 the turns are
    ``ceil(distance / warp^2)`` (E5); the minimum is taken, and on a tie the
    smaller warp wins because it burns less fuel.  If that warp is not
    payable with the fuel on board, the next lower warp is tried until one
    is affordable.  The PHost fuel formula (:func:`trip_fuel`) decides the
    burn.  0 means the ship cannot move this turn.

    *urgent* is kept for the callers' API; the turn-minimal choice is the
    same rule for urgent and non-urgent movement (user rule).
    """
    if distance is None or distance <= 1:
        return 0
    fuel = max(0, ship.eleN)
    if fuel < 1:
        # No fuel, no movement: a mission that needs fuel must never be
        # ordered on an empty tank (PHost's formula can truncate to 0 for a
        # light ship, which would otherwise look like a free warp).
        return 0
    best_turns = min(
        int(math.ceil(distance / float(warp * warp)))
        for warp in range(MIN_MOVING_WARP, 10)
    )
    # Only warps that achieve the minimum turn count are eligible: lowering
    # the warp to save fuel is forbidden when it adds travel turns.
    candidates = [
        warp
        for warp in range(MIN_MOVING_WARP, 10)
        if int(math.ceil(distance / float(warp * warp))) == best_turns
    ]
    if not candidates:
        return 0
    affordable: list[int] = []
    for warp in candidates:
        if one_way:
            usage = fuel_usage(ship, min(distance, warp * warp), warp)
        else:
            usage, _reserve = trip_fuel(ship, distance, warp)
        if usage <= fuel:
            affordable.append(warp)
    if not affordable:
        return 0
    return min(affordable)


def _one_way_reach_warp(
    ship: Ship, distance: float | None, *, extra_fuel: int = 0
) -> int:
    """Fastest warp whose *whole* one-way trip the tank can pay for.

    :func:`_travel_warp` plans a return reserve, which a ship with 1-10 kt
    can never satisfy: it then holds forever instead of reaching a fuel
    source.  This helper asks only for the outbound burn (the ship will
    refuel on arrival), but still for the full distance, not the first hop.
    *extra_fuel* is this turn's 0x0B load: it is available before departure
    (and raises the mass, so it is passed to the burn formula too).
    """
    if distance is None or distance <= 1:
        return 0
    extra_fuel = max(0, int(extra_fuel)) if extra_fuel else 0
    fuel = max(0, ship.eleN) + extra_fuel
    if fuel < 1:
        return 0
    best_warp = 0
    best_turns: int | None = None
    for warp in range(MIN_MOVING_WARP, 10):
        turns = int(math.ceil(distance / float(warp * warp)))
        if best_turns is not None and turns >= best_turns:
            continue
        if (
            fuel_usage(ship, distance, warp, extra_fuel=extra_fuel)
            <= fuel
        ):
            best_warp, best_turns = warp, turns
    return best_warp


def _patrol_point(world: World, ship: Ship) -> tuple[int, int]:
    center = (world.map.max_x // 2, world.map.max_y // 2)
    if ship.xShip == center[0] and ship.yShip == center[1]:
        return (min(world.map.max_x, center[0] + 300), center[1])
    return center


def _fuel_source_here(
    world: World,
    ship: Ship,
    *,
    paired_loads: set[int] | frozenset[int] = frozenset(),
    queue: dict[int, int] | None = None,
    waive_reserve: bool = False,
) -> WorldPlanet | None:
    """Owned planet in orbit that can give fuel, if any."""
    planet = world.own_planet_at((ship.xShip, ship.yShip))
    if planet is not None and planet_can_refuel(
        world,
        planet,
        ship,
        paired_loads=paired_loads,
        queue=queue,
        waive_reserve=waive_reserve,
    ):
        return planet
    return None


def _nearest_fuel_planet(
    world: World,
    position: tuple[int, int],
    *,
    ship: Ship | None = None,
    paired_loads: set[int] | frozenset[int] = frozenset(),
    queue: dict[int, int] | None = None,
    exclude: set[int] | frozenset[int] = frozenset(),
    waive_reserve: bool = False,
) -> tuple[float, WorldPlanet, tuple[int, int]] | None:
    """Best owned fuel planet (surface or mineable core), position known.

    With *ship* the same rules as :func:`planet_can_refuel` apply to it;
    *waive_reserve* lets a dry ship use the last neutronium of a world.

    Sources are ranked by estimated turns until fuel is available: travel
    time plus the turns the mines need to raise the surface stock to the
    expansion reserve.  A planet with a rich core therefore beats a nearer
    world whose surface is dry and whose core is empty; ties prefer the
    closer planet and then the higher :func:`fuel_potential`.
    """
    best: tuple[tuple[int, float, int, int], WorldPlanet, tuple[int, int]] | None = None
    for planet in world.owned_planets:
        if planet.id in exclude:
            continue
        if not planet_can_refuel(
            world,
            planet,
            ship,
            paired_loads=paired_loads,
            queue=queue,
            waive_reserve=waive_reserve,
        ):
            continue
        known = planet.position or world.map.planet_position(planet.id)
        if known is None:
            continue
        distance = world.map.distance(position, known)
        warp = _travel_warp(ship, distance, urgent=False) if ship else 9
        travel = (
            int(math.ceil(distance / float(max(1, warp * warp))))
            if warp
            else int(math.ceil(distance / 81.0))
        )
        missing = max(0, FUEL_PLANET_RESERVE - max(0, planet.mined("N")))
        rate = fuel_mining_rate(planet)
        if missing <= 0:
            wait = 0
        elif rate > 0:
            wait = int(math.ceil(missing / float(rate)))
        else:
            wait = FUEL_CORE_HORIZON
        key = (travel + wait, distance, -fuel_potential(planet), planet.id)
        if best is None or key < best[0]:
            best = (key, planet, known)
    return (best[0][1], best[1], best[2]) if best is not None else None


@dataclass(frozen=True)
class LegFuelPlan:
    """Fuel for one leg of a multi-turn trip, with the calculation."""

    warp: int
    fuel_target: int
    one_way: int
    turns: int
    refuel: bool
    reason: str


def _one_way_loaded_usage(
    ship: Ship, distance: float, warp: int, target: int
) -> int:
    """One-way burn when *target* kt are on board (accounts for loaded mass)."""
    return fuel_usage(ship, distance, warp, extra_fuel=max(0, target - ship.eleN))


def _plan_one_way_target(
    ship: Ship,
    distance: float,
    warp: int,
    *,
    margin: float = 0.2,
    cap: int | None = None,
) -> tuple[int, int, int]:
    """(target, one_way_usage, margin_kt) for a one-way leg with margin.

    Iterates to a fixed point because loading fuel increases mass/burn.
    """
    tank_cap = fuel_tank(ship) if cap is None else min(cap, fuel_tank(ship))
    target = min(tank_cap, max(ship.eleN, fuel_usage(ship, distance, warp)))
    for _ in range(16):
        load = max(0, target - ship.eleN)
        usage = fuel_usage(ship, distance, warp, extra_fuel=load)
        margin_kt = max(1, int(math.ceil(usage * margin)))
        wanted = min(tank_cap, max(ship.eleN, usage + margin_kt))
        if wanted <= target:
            target = wanted
            break
        target = wanted
    # Report the burn/margin of the *final* load, not of the previous
    # iteration: the caller lowers the warp when they cannot both fit.
    load = max(0, target - ship.eleN)
    usage = fuel_usage(ship, distance, warp, extra_fuel=load)
    margin_kt = max(1, int(math.ceil(usage * margin)))
    return target, usage, margin_kt


def plan_leg_fuel(
    world: World,
    ship: Ship,
    distance: float | None,
    destination: WorldPlanet | None = None,
    *,
    home: WorldPlanet | None = None,
) -> LegFuelPlan:
    """Plan one leg with the fuel the destination justifies.

    The planet state at arrival is projected with the PHost formulas: its
    surface neutronium grows by the mining rate for every turn of the trip
    (bounded by the core).  Three cases decide the load (user rule):

    * an unscouted or neutral destination is loaded one-way only, but with
      +20 % margin and fuel mass accounted for (beam up on arrival is likely,
      but arrival at zero is not allowed);
    * a known destination that can refuel gets the one-way burn plus 20 %;
    * a known destination without fuel keeps the full reserve for the way
      back.

    Every number is written into :attr:`LegFuelPlan.reason` so the decision
    log shows the calculation (user rule, multi-turn layer).
    """
    if distance is None or distance <= 1:
        return LegFuelPlan(0, ship.eleN, 0, 0, False, "fuel: no move needed")
    # Turn-minimal warp, then the lowest warp whose one-way burn this turn
    # is payable.  Fuel available at home may be loaded before departure.
    tank = fuel_tank(ship)
    available = ship.eleN
    if home is not None:
        available = min(tank, ship.eleN + max(0, home.mined("N")))
    else:
        available = min(tank, ship.eleN)
    best_turns = int(math.ceil(distance / 81.0))
    warp = 0
    for candidate in range(MIN_MOVING_WARP, 10):
        turns = int(math.ceil(distance / float(candidate * candidate)))
        if turns > best_turns:
            continue
        if fuel_usage(
            ship, min(distance, candidate * candidate), candidate
        ) <= available:
            warp = candidate
            break
    if warp <= 0:
        return LegFuelPlan(
            0,
            ship.eleN,
            0,
            best_turns,
            False,
            (
                f"fuel: cannot move {distance:.0f} ly on {ship.eleN} kt "
                f"(best {best_turns} turn(s) at warp 9)"
            ),
        )
    turns = int(math.ceil(distance / float(warp * warp)))
    # A planet is a *known* target only when the RST actually describes it
    # and somebody owns it.  An unowned (neutral) world is treated like an
    # unscouted one: its surface fuel is the expected refill.
    known = destination is not None and destination.owner != 0
    arrival = 0
    refuel = False
    if known and destination is not None:
        surface = max(0, destination.mined("N"))
        core = max(0, destination.ground("N"))
        mined = min(core, fuel_mining_rate(destination) * turns)
        arrival = surface + mined
        refuel = arrival > 0

    def _finalize_one_way(name: str, note: str) -> LegFuelPlan:
        # Compute target with +20% margin and loaded-fuel mass.  If the
        # margin cannot be carried at this warp, try a slower one; never
        # send a ship that arrives empty.
        local_warp = warp
        while local_warp >= MIN_MOVING_WARP:
            target, one_way_loaded, margin_kt = _plan_one_way_target(
                ship, distance, local_warp, margin=0.2, cap=available
            )
            burn = _one_way_loaded_usage(ship, distance, local_warp, target)
            if burn <= target and target >= one_way_loaded + margin_kt:
                break
            local_warp -= 1
        if local_warp < MIN_MOVING_WARP:
            return LegFuelPlan(
                0,
                ship.eleN,
                fuel_usage(ship, distance, warp),
                turns,
                refuel,
                (
                    f"fuel: cannot safely reach {distance:.0f} ly at warp {warp}+; "
                    f"need one-way+20% margin within {available} kt available"
                ),
            )
        burn = _one_way_loaded_usage(ship, distance, local_warp, target)
        if burn > target:
            # Should not happen after loop, but do not send at zero-on-arrival.
            return LegFuelPlan(
                0,
                ship.eleN,
                burn,
                int(math.ceil(distance / float(local_warp * local_warp))),
                refuel,
                (
                    f"fuel: unsafe one-way burn {burn} kt > target {target} kt "
                    f"at warp {local_warp} to {name}"
                ),
            )
        local_turns = int(math.ceil(distance / float(local_warp * local_warp)))
        reason = (
            f"fuel: {local_turns} turn(s) at warp {local_warp}, "
            f"one-way {one_way_loaded} kt (loaded mass), margin {margin_kt} kt (+20%); "
            f"{note} -> load {target} kt"
        )
        if home is None and target > ship.eleN:
            reason += "; no fuel source here, flying on the current tank"
            target = ship.eleN
            burn = _one_way_loaded_usage(ship, distance, local_warp, target)
            if burn > target:
                return LegFuelPlan(0, target, burn, local_turns, refuel, reason)
        return LegFuelPlan(local_warp, target, one_way_loaded, local_turns, refuel, reason)

    if not known:
        name = (
            f"neutral #{destination.id}"
            if destination is not None
            else "unscouted target"
        )
        note = f"{name}: 99 % surface fuel on arrival (beam up), still keep +20% margin"
        return _finalize_one_way(name, note)

    if refuel and destination is not None:
        name = f"#{destination.id}"
        note = (
            f"{name} has {max(0, destination.mined('N'))} kt surface + "
            f"{fuel_mining_rate(destination)}/turn -> {arrival} kt on arrival, refuel there"
        )
        return _finalize_one_way(name, note)

    # Known destination without fuel: keep full return reserve.
    local_warp = warp
    target = ship.eleN
    one_way = fuel_usage(ship, distance, local_warp)
    back = fuel_usage(ship, distance, local_warp)
    for _ in range(6):
        load = max(0, target - ship.eleN)
        one_way = fuel_usage(ship, distance, local_warp, extra_fuel=load)
        back = fuel_usage(ship, distance, local_warp, extra_fuel=load)
        wanted = min(available, one_way + back)
        if wanted == target:
            break
        target = wanted
    # Ensure affordable; lower warp if needed.
    while local_warp >= MIN_MOVING_WARP:
        target = min(available, fuel_tank(ship))
        for _ in range(6):
            load = max(0, target - ship.eleN)
            one_way = fuel_usage(ship, distance, local_warp, extra_fuel=load)
            back = fuel_usage(ship, distance, local_warp, extra_fuel=load)
            wanted = min(available, max(ship.eleN, one_way + back))
            if wanted == target:
                break
            target = wanted
        burn = _one_way_loaded_usage(ship, distance, local_warp, target)
        if burn <= target and (one_way + back) <= target:
            break
        local_warp -= 1
    if local_warp < MIN_MOVING_WARP:
        return LegFuelPlan(
            0,
            ship.eleN,
            fuel_usage(ship, distance, warp),
            turns,
            False,
            f"fuel: cannot safely make round trip {distance:.0f} ly within {available} kt",
        )
    local_turns = int(math.ceil(distance / float(local_warp * local_warp)))
    name = f"#{destination.id}" if destination is not None else "target"
    reason = (
        f"fuel: {local_turns} turn(s) at warp {local_warp}, "
        f"one-way {one_way} kt (loaded mass); {name} has no fuel on arrival -> "
        f"keep {back} kt for the way back -> load {target} kt"
    )
    if home is None and target > ship.eleN:
        reason += "; no fuel source here, flying on the current tank"
        target = ship.eleN
    burn = _one_way_loaded_usage(ship, distance, local_warp, target)
    if target < one_way and ship.eleN < one_way:
        return LegFuelPlan(0, target, one_way, local_turns, refuel, f"{reason}; not enough fuel to leave ({ship.eleN} < {one_way})")
    if burn > target:
        return LegFuelPlan(0, target, burn, local_turns, refuel, f"{reason}; unsafe burn {burn} kt > target {target} kt")
    return LegFuelPlan(local_warp, target, one_way, local_turns, refuel, reason)


def _known_target(
    world: World, target_id: int
) -> tuple[int, tuple[int, int] | None]:
    """Owner and position of a target id known from the RST, or ``(0, None)``.

    The id may name an enemy contact (target section), a planet or one of
    our own ships; combat planning only accepts a known non-zero owner.
    """
    if target_id <= 0:
        return 0, None
    for target in world.rst.targets:
        if target.id != target_id:
            continue
        position = (
            (target.x, target.y)
            if _position_known(target.x, target.y)
            else None
        )
        return target.owner, position
    planet = world.planets.get(target_id)
    if planet is not None:
        return (
            planet.owner,
            planet.position or world.map.planet_position(planet.id),
        )
    entry = world.ships.get(target_id)
    if entry is not None:
        return entry.owner, entry.position
    return 0, world.map.target_positions.get(target_id)


def known_target_owner(world: World, target_id: int) -> int:
    """Owner race of a known target id, 0 when the target is unknown."""
    return _known_target(world, target_id)[0]


def _can_reach(ship: Ship, distance: float) -> bool:
    """True when the ship can move toward *distance* on the fuel on board."""
    return distance <= 1 or _travel_warp(ship, distance, urgent=True) > 0


def intercept_reach(
    world: World,
    ship: Ship,
    position: tuple[int, int] | None,
) -> tuple[float, int] | None:
    """(distance, turns) for *ship* to intercept *position*, or ``None``.

    The distance is measured from the interceptor itself, not from the
    nearest own world (FIX-11): a contact can be close to a colony and far
    from the ship sent after it.  ``None`` means the contact is not worth
    an intercept order -- unknown position, no fuel for the trip, or more
    than :data:`INTERCEPT_MAX_TURNS` turns at the warp the ship can sustain.
    """
    if position is None:
        return None
    if ship.eleN < 1:
        # A combat mission needs fuel (FIX-02), even on the spot.
        return None
    distance = world.map.distance((ship.xShip, ship.yShip), position)
    if distance <= 1:
        return (distance, 0)
    warp = _travel_warp(ship, distance, urgent=True)
    if warp <= 0:
        return None
    turns = int(math.ceil(distance / (warp * warp)))
    if turns > INTERCEPT_MAX_TURNS:
        return None
    return (distance, turns)


def combat_target(
    world: World,
    ship: Ship,
    target_id: int,
    enemy: int,
    *,
    engaged_only: bool = False,
) -> tuple[int, int] | None:
    """Reachable hostile target for a KILL/INTERCEPT order, or ``None``.

    Returns ``(target_id, owner)``.  A target id with a known owner wins;
    otherwise any contact of *enemy* within fuel range is accepted.  A ship
    without fuel can never carry out a combat mission.  With
    *engaged_only* (a stationary order at warp 0) only a contact at the
    ship's own position counts: a distant target cannot be attacked while
    holding.
    """
    if ship.eleN < 1:
        return None
    position = (ship.xShip, ship.yShip)
    owner, point = _known_target(world, target_id)
    if owner != 0 and not world.is_friendly(owner) and point is not None:
        distance = world.map.distance(position, point)
        if engaged_only:
            reachable = distance <= 1
        else:
            reachable = _can_reach(ship, distance)
        if reachable:
            return target_id, owner
    if enemy and not world.is_friendly(enemy):
        best: tuple[float, int] | None = None
        for target in world.rst.targets:
            if target.owner != enemy or not _position_known(target.x, target.y):
                continue
            distance = world.map.distance(
                position, (target.x, target.y)
            )
            if engaged_only:
                if distance > 1:
                    continue
            elif not _can_reach(ship, distance):
                continue
            if best is None or distance < best[0]:
                best = (distance, target.id)
        if best is not None:
            return best[1], enemy
    return None


def combat_task_allowed(
    world: World,
    ship: Ship,
    target_id: int,
    enemy: int,
    *,
    engaged_only: bool = False,
) -> bool:
    """True when a KILL/INTERCEPT order has the fuel and a reachable target."""
    return (
        combat_target(
            world, ship, target_id, enemy, engaged_only=engaged_only
        )
        is not None
    )


def hisss_candidates(world: World, roles) -> set[int]:
    """Ship ids that are Lizard warships sitting at a planet."""
    if own_race(world) != 2:
        return set()
    result: set[int] = set()
    for role in roles:
        if not role.warship:
            continue
        ship = world.ships[role.ship_id].ship
        if classify_hull(ship.hull) in ("freighter", "transport"):
            continue
        if world.any_planet_at((ship.xShip, ship.yShip)) is not None:
            result.add(role.ship_id)
    return result


def assign_tasks(
    world: World,
    campaigns,
    roles,
    *,
    max_tasks: int = 20,
    reserved: set[int] | None = None,
    assignments: dict[int, RoleAssignment] | None = None,
    paired_loads: set[int] | frozenset[int] = frozenset(),
    fuel_queue: dict[int, int] | None = None,
    contracts=None,
) -> list[ShipTask]:
    """Give each useful ship the best campaign it can handle.

    Before a waypoint is written the fuel for the trip is checked with the
    PHost formula (:func:`fuel_usage`).  A ship that cannot reach its
    target is sent to gather fuel when it is in orbit of a planet that can
    actually give it (mission 11), otherwise it is redirected to the nearest
    real fuel source, or told to stay put instead of being stranded in deep
    space.

    *reserved* holds ships kept for a race-specific mission (Lizard
    Hissssss): they only take attack/intercept jobs here.  *paired_loads*
    names planets with an explicit paired fuel load this turn; *fuel_queue*
    caps how many ships wait on one planet.
    """
    roles = list(roles)
    reserved = set(reserved or ())
    assignments = assignments or {}

    def free_for_military(role: ShipRole) -> bool:
        # A support hull is reserved for its HULLFUNC job (FIX-106).
        if _is_support_role(role):
            return False
        ship = world.ships[role.ship_id].ship
        if ship.mission in (
            MISSION_COLONIZE,
            MISSION_TOW,
            MISSION_SPECIAL,
            MISSION_CLOAK,
        ):
            return False
        # Do not pull a loaded colony ship or freighter away from logistics.
        if ship.col > 0 or ship.transC > 0:
            return False
        return True

    pool = [
        role
        for role in roles
        if (role.warship or role.role in ("scout", "carrier", "minelayer"))
        and free_for_military(role)
    ]
    # Empty freighters are usable as scouts when nothing better exists.
    extras = [
        role
        for role in roles
        if role.role in ("freighter", "transport")
        and free_for_military(role)
        and not world.ships[role.ship_id].has_cargo
        and not (
            contracts is not None
            and _empty_logistics_ship(world, role.ship_id)
        )
    ]
    used: set[int] = set()
    tasks: list[ShipTask] = []
    # FIX-11: ships the allocator already gave to a contact count against
    # the two-interceptor cap; the campaign pass only fills what is left.
    intercept_crew: dict[int, set[int]] = {}
    if assignments:
        for assigned in assignments.values():
            if assigned.role == "interceptor" and assigned.target_id:
                intercept_crew.setdefault(assigned.target_id, set()).add(
                    assigned.ship_id
                )

    for campaign in campaigns:
        if len(tasks) >= max_tasks:
            break
        intercept_committed = (
            intercept_crew.get(campaign.target_id, set())
            if campaign.kind == "intercept"
            else set()
        )
        if (
            campaign.kind == "intercept"
            and len(intercept_committed) >= MAX_INTERCEPTORS_PER_THREAT
        ):
            continue
        candidates: list[ShipRole] = []
        for role in pool:
            if role.ship_id in used:
                continue
            if (
                role.ship_id in reserved
                and campaign.kind not in ("attack_planet", "intercept")
            ):
                continue
            # FIX-106: the allocator's role gates campaign kinds, so a
            # scout is never pulled into a defence and a support/logistics
            # hull never becomes an ordinary campaign ship.
            assignment = assignments.get(role.ship_id)
            if assignment is not None:
                allowed = CAMPAIGN_KINDS_BY_ROLE.get(assignment.role)
                if allowed is None or campaign.kind not in allowed:
                    continue
            if campaign.kind == "intercept":
                if role.ship_id in intercept_committed:
                    # Already intercepting this contact from the allocator:
                    # a second order for the same ship is pure churn.
                    continue
                # FIX-11: distance and turns are measured from this ship;
                # an unreachable contact is not an intercept.
                if (
                    intercept_reach(
                        world,
                        world.ships[role.ship_id].ship,
                        campaign.position,
                    )
                    is None
                ):
                    continue
            if campaign.role == "sweeper" and not role.can_sweep:
                continue
            if campaign.role == "minelayer" and not role.can_mine:
                continue
            if campaign.role == "carrier" and not role.can_carry:
                continue
            if campaign.role in ("escort", "cruiser", "capital") and not role.warship:
                continue
            candidates.append(role)
        if not candidates and campaign.kind == "explore":
            candidates = [
                role
                for role in extras
                if role.ship_id not in used
                and role.ship_id not in reserved
                and (
                    role.ship_id not in assignments
                    or assignments[role.ship_id].role == "scout"
                )
            ]
        if not candidates:
            continue

        ship = world.ships[candidates[0].ship_id].ship
        if campaign.position is not None:
            def _preference(role: ShipRole):
                assignment = assignments.get(role.ship_id)
                match = 0
                if assignment is not None:
                    match = {
                        "defend": assignment.role in ("defender", "escort"),
                        "intercept": assignment.role == "interceptor",
                        "attack_planet": assignment.role == "attacker",
                        "sweep": assignment.role == "sweeper",
                        "mine": assignment.role == "minelayer",
                        "explore": assignment.role == "scout",
                    }.get(campaign.kind, False)
                return (
                    0 if match else 1,
                    world.map.distance(
                        world.ships[role.ship_id].position, campaign.position
                    ),
                )

            candidates.sort(key=_preference)
            ship = world.ships[candidates[0].ship_id].ship
        role = candidates[0]
        used.add(role.ship_id)

        waypoint = campaign.position
        target_id = 0
        target_owner = 0
        enemy = campaign.owner
        cancel_reason = ""
        if campaign.kind == "defend":
            mission = MISSION_KILL if campaign.owner else MISSION_EXPLORE
            waypoint = waypoint or (ship.xShip, ship.yShip)
        elif campaign.kind == "intercept":
            mission = MISSION_INTERCEPT
            target_id = campaign.target_id
            # FIX-04: the primary enemy is the owner of the intercept
            # target, never the owner of some other global threat.
            target_owner = known_target_owner(world, target_id)
            if world.is_friendly(target_owner):
                # FIX-03: never intercept a teammate.
                cancel_reason = (
                    f"skip intercept #{campaign.target_id}: "
                    f"{RACE_NAMES.get(target_owner, 'ally')} is friendly"
                )
                mission = MISSION_EXPLORE
                target_id = 0
                target_owner = 0
                enemy = 0
            else:
                enemy = target_owner if target_owner != 0 else 0
        elif campaign.kind == "attack_planet":
            mission = MISSION_KILL
            target_owner = known_target_owner(world, campaign.target_id)
            if world.is_friendly(target_owner):
                # FIX-03: never attack a teammate's world.
                cancel_reason = (
                    f"skip attack #{campaign.target_id}: "
                    f"{RACE_NAMES.get(target_owner, 'ally')} is friendly"
                )
                mission = MISSION_EXPLORE
                target_owner = 0
                enemy = 0
        elif campaign.kind == "sweep":
            mission = MISSION_MINE_SWEEP
        elif campaign.kind == "mine":
            mission = MISSION_LAY_MINES
        else:
            mission = MISSION_EXPLORE
            waypoint = waypoint or _patrol_point(world, ship)

        reason = cancel_reason or campaign.reason
        if contracts is not None:
            contract = contracts.get(role.ship_id)
            if contract is not None:
                # A contracted ship keeps its role: the campaign may not
                # hand it a mission the contract forbids (a scout contract
                # must never be turned into a kill/intercept order).  Drop
                # the campaign for this ship instead of recording a
                # violation later.
                probe = ShipTask(
                    ship_id=role.ship_id,
                    role=role.role,
                    mission=mission,
                    waypoint=waypoint,
                    target_id=target_id,
                    enemy=enemy,
                    speed=0,
                    reason=reason,
                    assigned_role=role.role,
                )
                if not ship_contracts.contract_allows_task(
                    contract, probe, assignments, world
                ):
                    used.discard(role.ship_id)
                    continue
        distance = (
            world.map.distance((ship.xShip, ship.yShip), waypoint)
            if waypoint is not None
            else None
        )
        speed = _travel_warp(
            ship, distance, urgent=campaign.kind in ("defend", "intercept")
        )
        if campaign.kind == "intercept" and distance is not None:
            # FIX-11: the reason names the real distance from this ship and
            # the turns it needs, not the threat's distance to a colony.
            turns = (
                int(math.ceil(distance / (speed * speed)))
                if speed > 0
                else 0
            )
            reason = (
                f"{reason}: {distance:.0f} ly from the interceptor, "
                f"{turns} turns"
            )
        if (
            waypoint is not None
            and distance is not None
            and distance > 1
            and speed > 0
            and campaign.kind not in ("defend", "intercept", "attack_planet")
        ):
            # Prefer enough fuel for the trip and its return reserve before
            # leaving a friendly planet; gathering is better than being
            # stranded.  The target is the reserve, not the full tank: a
            # source that cannot fill the tank must not hold the ship.
            wanted = _fuel_for_trip(
                ship,
                distance,
                speed,
                margin=0.2 if role.role == "scout" else 0.0,
            )
            if ship.eleN < wanted:
                source = _fuel_source_here(
                    world,
                    ship,
                    paired_loads=paired_loads,
                    waive_reserve=ship.eleN < 1,
                )
                if source is not None and ship.eleN < wanted:
                    mission = MISSION_GATHER_FUEL
                    waypoint = None
                    speed = 0
                    reason = (
                        f"gather fuel at {source.id} before moving"
                        f"{fuel_source_note(source)}"
                    )
        if waypoint is not None and distance is not None and distance > 1 and speed == 0:
            source = _fuel_source_here(
                world,
                ship,
                paired_loads=paired_loads,
                waive_reserve=ship.eleN < 1,
            )
            wanted = _fuel_for_trip(
                ship,
                distance,
                MIN_MOVING_WARP,
                margin=0.2 if role.role == "scout" else 0.0,
            )
            if source is not None and ship.eleN < wanted:
                mission = MISSION_GATHER_FUEL
                waypoint = None
                reason = (
                    f"gather fuel at {source.id} before moving"
                    f"{fuel_source_note(source)}"
                )
            else:
                # The search runs whatever the tank holds: a dry ship still
                # needs the name of the nearest source (the reason is the
                # only place it is reported) and may use the last
                # neutronium of its own world.  Only *moving* needs fuel.
                nearest = _nearest_fuel_planet(
                    world,
                    (ship.xShip, ship.yShip),
                    ship=ship,
                    paired_loads=paired_loads,
                    queue=fuel_queue,
                    waive_reserve=ship.eleN < 1,
                )
                warp = 0
                if nearest is not None and ship.eleN > 0:
                    warp = _travel_warp(ship, nearest[0], urgent=False)
                if nearest is not None and warp and ship.eleN < fuel_tank(ship):
                    waypoint = nearest[2]
                    mission = MISSION_GATHER_FUEL
                    speed = warp
                    reason = (
                        f"head to fuel at {nearest[1].id}"
                        f"{fuel_source_note(nearest[1])}"
                    )
                elif ship.eleN < 1:
                    waypoint = None
                    speed = 0
                    mission = MISSION_GATHER_FUEL
                    target_id = 0
                    target_owner = 0
                    enemy = 0
                    reason = "no fuel: waiting for a tanker"
                    if nearest is not None:
                        reason += (
                            f"; nearest fuel source #{nearest[1].id} at "
                            f"{nearest[0]:.0f} ly"
                        )
                else:
                    # There is fuel, just not enough for this target: keep
                    # the campaign mission and let the idle pass pick a
                    # nearer job instead of pretending to wait for a tanker.
                    waypoint = None
                    speed = 0
                    reason = "target too far for the fuel on board: hold"
        if mission_needs_fuel(mission) and ship.eleN < 1:
            # Never order a mission that needs fuel on an empty tank.
            mission = MISSION_GATHER_FUEL
            waypoint = None
            speed = 0
            target_id = 0
            target_owner = 0
            enemy = 0
            reason = "no fuel: waiting for a tanker"
        if speed <= 0:
            # Never pair a waypoint with warp 0: the ship would keep a target
            # it can never reach (the stale waypoint of FIX-001).
            waypoint = None
        if mission in (MISSION_KILL, MISSION_INTERCEPT) and not (
            combat_task_allowed(
                world,
                ship,
                target_id,
                enemy,
                engaged_only=speed <= 0,
            )
        ):
            # FIX-02: a combat order needs fuel and a known reachable
            # target; a stationary one needs the contact on the spot.
            mission = (
                MISSION_EXPLORE if ship.eleN >= 1 else MISSION_GATHER_FUEL
            )
            target_id = 0
            target_owner = 0
            enemy = 0
            reason = f"{reason}; no reachable hostile target: {mission} instead"
        tasks.append(
            ShipTask(
                ship_id=role.ship_id,
                role=role.role,
                mission=mission,
                waypoint=waypoint,
                target_id=target_id,
                enemy=enemy,
                speed=speed,
                reason=reason,
                target_owner=target_owner,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Starbase production
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BuildCost:
    tritanium: int = 0
    duranium: int = 0
    molybdenum: int = 0
    credits: int = 0

    def add(self, other: "BuildCost") -> "BuildCost":
        return BuildCost(
            tritanium=self.tritanium + other.tritanium,
            duranium=self.duranium + other.duranium,
            molybdenum=self.molybdenum + other.molybdenum,
            credits=self.credits + other.credits,
        )


@dataclass
class HullBuild:
    """One ship ordered at a starbase, with the parts and the price."""

    base_id: int
    planet_id: int
    hull: int
    role: str
    engine: int
    beam: int
    beam_count: int
    torp: int
    torp_count: int
    cost: BuildCost
    hull_slot: int = 0
    cargo: dict[int, int] = field(default_factory=dict)
    estore: list[int] = field(default_factory=list)
    hstore: list[int] = field(default_factory=list)
    bstore: list[int] = field(default_factory=list)
    tstore: list[int] = field(default_factory=list)
    reason: str = ""
    #: Extra rule sources for the decision log.
    rule_refs: list[str] = field(default_factory=list)
    #: False for a parts-only order: store components now, build the hull
    #: on a later turn when everything is in the base storage.
    order_hull: bool = True
    #: Rejected candidates of the same decision with their computed reason
    #: (e.g. "hull17 ...: mass 130 > 100").
    alternatives: list[dict] = field(default_factory=list)
    #: Constraint ids the planner really applied to this order
    #: (``C_FIRST_WAVE_HULL``, ``C_ATOMIC_TECH``, ...).
    constraints: list[str] = field(default_factory=list)
    #: Extra explained facts for the decision inputs (hull properties,
    #: engine/beam specs, price, tech budget and payment).
    inputs: dict = field(default_factory=dict)
    #: Planet the order is meant for when it differs from the build base
    #: (e.g. a terraformer built at one base to serve a big-need world).
    target_planet_id: int = 0


def _part_cost(spec: ComponentSpec, count: int) -> BuildCost:
    if count <= 0 or spec is None:
        return BuildCost()
    return BuildCost(
        tritanium=spec.t * count,
        duranium=spec.d * count,
        molybdenum=spec.m * count,
        credits=spec.cost * count,
    )


def _available(
    planet: WorldPlanet,
    economy: EconomyPlan | None,
    code: int,
    default: int,
) -> int:
    plan = economy.planet(planet.id) if economy is not None else None
    if plan is not None and code in plan.cargo:
        return plan.cargo[code]
    return default


def _pick_component(
    specs: dict[int, ComponentSpec],
    tech: int,
    store: list[int],
    *,
    cheapest: bool = False,
) -> int:
    """Best component id the base can build, preferring parts in storage.

    Component storage is an array indexed by component id whose values are
    counts, so ``store[component - 1]`` is how many are already there.
    ``cheapest`` is used by the fallback build: any legal part is enough,
    so the least advanced (and cheapest) one is chosen.
    Returns 0 when the tech level allows nothing.
    """
    valid = [cid for cid, spec in specs.items() if spec.tech <= tech]
    if not valid:
        return 0

    def key(cid: int) -> tuple[int, int, int]:
        stored = store[cid - 1] if cid - 1 < len(store) else 0
        rank = -specs[cid].tech if cheapest else specs[cid].tech
        return (1 if stored else 0, rank, -cid if cheapest else cid)

    return max(valid, key=key)


def _hull_score(
    hull: HullSpec, composition: FleetComposition
) -> float:
    role = classify_hull(hull.id)
    wanted = composition.wanted
    score = (
        hull.firepower * 12
        + hull.mass / 8.0
        - (hull.cost + hull.ele_t + 2 * hull.ele_d + 3 * hull.ele_m) / 6.0
    )
    if wanted.get(role):
        score += 80
    if hull.weapon and wanted.get("sweeper"):
        score += 60
    if hull.bays and wanted.get("carrier"):
        score += 100
    if hull.torp and wanted.get("minelayer"):
        score += 60
    if hull.mass >= 390 and wanted.get("capital"):
        score += 100
    if 4 <= hull.firepower and wanted.get("cruiser"):
        score += 60
    if hull.mass < 150 and wanted.get("escort"):
        score += 40
    if role in ("freighter", "transport"):
        score -= 200
    return score


def _effective_techs(base, techs) -> tuple[int, int, int, int]:
    """(E, H, W, T) techs for a build: the base record, or the caller's
    effective levels when this turn's upgrade is bought first (FIX-108).
    """
    if techs is None:
        return base.Etech, base.Htech, base.Wtech, base.Ttech
    return techs


def _deferred_build(
    base,
    planet: WorldPlanet,
    hull: HullSpec,
    slot: int,
    *,
    role: str,
    reason: str,
) -> HullBuild:
    """A build order that is deliberately not sent this turn.

    ``order_hull=False`` with empty part stores and cargo emits no TRN
    command: the base keeps its slot and the plan carries the reason (the
    ship is deferred because no usable engine is available, user rule).
    """
    return HullBuild(
        base_id=base.baseID,
        planet_id=planet.id,
        hull=hull.id,
        hull_slot=slot,
        role=role,
        engine=0,
        beam=0,
        beam_count=0,
        torp=0,
        torp_count=0,
        cost=BuildCost(),
        reason=reason,
        rule_refs=["heuristic:role-engine", "mech:fuel"],
        order_hull=False,
    )


def beam_strength(spec: ComponentSpec) -> tuple[int, int, int, int]:
    """Capability rank of a beam inside its tech class.

    The combat properties the ship list provides come first (killing power,
    explosion chance), then price, then id.  No hull/beam id or name is
    special-cased.  The capture bonus of a beam is not part of
    ``ComponentSpec`` (it lives in fields the bot does not parse), so the
    documented rule of the first wave is the entry-level armed beam: the
    lowest legal tech class, best beam inside it, no weapon-tech purchase.
    """
    return (spec.kill, spec.expl, spec.cost, spec.id)


def _pick_scout_beam(
    w_tech: int,
    store: list[int],
    *,
    cheapest: bool = True,
) -> int:
    """Entry-level armed beam for a first-wave scout, preferring stored parts.

    A first-wave scout is a cheap expansion hull: it must not buy weapon tech
    to arm itself, so only the lowest legal beam-tech class is considered and
    the best beam inside it follows :func:`beam_strength` over ``BEAMS`` (the
    same table the build uses).  With Wtech 1 that is Laser vs X-Ray, and the
    stronger (pricier) X-Ray wins; a mutated ship list changes the answer.
    ``cheapest`` is kept for the callers/backward compatibility.
    """
    valid = [
        beam_id for beam_id, spec in BEAMS.items() if spec.tech <= w_tech
    ]
    if not valid:
        return 0
    lowest = min(BEAMS[beam_id].tech for beam_id in valid)
    tier = [beam_id for beam_id in valid if BEAMS[beam_id].tech == lowest]

    def key(beam_id: int) -> tuple[int, tuple[int, int, int, int]]:
        stored = store[beam_id - 1] if beam_id - 1 < len(store) else 0
        return (1 if stored else 0, beam_strength(BEAMS[beam_id]))

    return max(tier, key=key)


def _make_build(
    base,
    planet: WorldPlanet,
    hull: HullSpec,
    slot: int,
    available: dict[int, int],
    composition: FleetComposition,
    *,
    cheapest: bool,
    techs=None,
    engine: int | None = None,
    beam: int | None = None,
) -> HullBuild | None:
    """Try to assemble *hull* at *base*; ``None`` when parts or pay fail.

    *engine*/*beam* override automatic picks (first-wave scout wants a
    specific drive/beam).
    """
    e_tech, _h_tech, w_tech, t_tech = _effective_techs(base, techs)
    if engine is None:
        engine = _pick_component(
            ENGINES, e_tech, base.Estore, cheapest=cheapest
        )
    if hull.engines and engine == 0:
        return None
    if beam is None:
        beam = (
            _pick_component(BEAMS, w_tech, base.Bstore, cheapest=cheapest)
            if hull.weapon
            else 0
        )
    if hull.weapon and beam == 0:
        return None
    torp = (
        _pick_component(TORPS, t_tech, base.Tstore, cheapest=cheapest)
        if hull.torp
        else 0
    )
    if hull.torp and torp == 0:
        return None
    beam_count = hull.weapon if beam else 0
    torp_count = hull.torp if torp else 0

    needed_hull = max(0, 1 - base.Hstore[slot - 1])
    needed_engines = (
        max(0, hull.engines - base.Estore[engine - 1]) if engine else 0
    )
    needed_beams = (
        max(0, beam_count - base.Bstore[beam - 1]) if beam else 0
    )
    needed_torps = (
        max(0, torp_count - base.Tstore[torp - 1]) if torp else 0
    )

    cost = BuildCost()
    if needed_hull:
        cost = cost.add(BuildCost(hull.ele_t, hull.ele_d, hull.ele_m, hull.cost))
    if needed_engines and engine in ENGINES:
        cost = cost.add(_part_cost(ENGINES[engine], needed_engines))
    if needed_beams and beam in BEAMS:
        cost = cost.add(_part_cost(BEAMS[beam], needed_beams))
    if needed_torps and torp in TORPS:
        cost = cost.add(_part_cost(TORPS[torp], needed_torps))

    if cost.tritanium > available[CARGO_T]:
        return None
    if cost.duranium > available[CARGO_D]:
        return None
    if cost.molybdenum > available[CARGO_M]:
        return None
    if cost.credits > available[CARGO_CREDITS]:
        return None

    cargo: dict[int, int] = {}
    if cost.tritanium:
        cargo[CARGO_T] = available[CARGO_T] - cost.tritanium
    if cost.duranium:
        cargo[CARGO_D] = available[CARGO_D] - cost.duranium
    if cost.molybdenum:
        cargo[CARGO_M] = available[CARGO_M] - cost.molybdenum
    if cost.credits:
        cargo[CARGO_CREDITS] = available[CARGO_CREDITS] - cost.credits

    estore: list[int] = []
    hstore: list[int] = []
    bstore: list[int] = []
    tstore: list[int] = []
    if needed_engines:
        estore = list(base.Estore)
        estore[engine - 1] += needed_engines
    if needed_hull:
        hstore = list(base.Hstore)
        hstore[slot - 1] += needed_hull
    if needed_beams:
        bstore = list(base.Bstore)
        bstore[beam - 1] += needed_beams
    if needed_torps:
        tstore = list(base.Tstore)
        tstore[torp - 1] += needed_torps

    return HullBuild(
        base_id=base.baseID,
        planet_id=planet.id,
        hull=hull.id,
        hull_slot=slot,
        role=classify_hull(hull.id),
        engine=engine,
        beam=beam,
        beam_count=beam_count,
        torp=torp,
        torp_count=torp_count,
        cost=cost,
        cargo=cargo,
        estore=estore,
        hstore=hstore,
        bstore=bstore,
        tstore=tstore,
        reason=(
            f"build {hull.name} for role {classify_hull(hull.id)} "
            f"({composition.stance})"
        ),
    )


#: One alchemy ship covers a two-turn-radius cluster (E7/NOW-4).
ALCHEMY_CLUSTER_RADIUS = expansion_rules.TWO_TURN_RADIUS
#: Neutronium (mined stock across owned worlds) below which a refinery
#: becomes urgent: the fleet burns fuel every turn and an alchemy ship
#: exists to convert ore, a refinery to burn duranium+molybdenum into fuel.
REFINERY_FUEL_SCARCITY = 800
#: Saving for a support hull has no turn deadline: the old turn-40
#: timeout abandoned the imperative while the hub stockpile was still
#: short of the Merlin's duranium, after which the hub built a warship
#: every turn and spent the stockpile forever -- the alchemy ship was
#: never ordered (seed 201 arena: Htech 10 by turn ~25, no Alchemy by
#: turn 40 or ever).  While the hub saves, mining only grows the
#: stockpile, so the order eventually becomes affordable.


#: Hard deadline of the alchemy imperative (user rule: Merlin by turn 20).
ALCHEMY_DEADLINE_TURN = 20


def _alchemy_hub(world: World) -> WorldPlanet | None:
    """The base planet that builds the imperative alchemy hull."""
    bases = [planet for planet in world.owned_planets if planet.has_base]
    if not bases:
        return None
    return max(
        bases,
        key=lambda planet: (
            planet.supplies + planet.credits,
            planet.colonists,
            planet.id,
        ),
    )


def alchemy_goal(
    world: World,
    deadline: int = ALCHEMY_DEADLINE_TURN,
    *,
    profile: hull_roles.HullProfile | None = None,
) -> AlchemyGoal | None:
    """The active alchemy imperative, or ``None``.

    Active while the race owns no alchemy hull at all and its ship list has
    one (abilities from HULLFUNC, never a hard-coded hull number).  With a
    *profile* the ``alchemy`` role of the current ship list decides which
    hulls count; without one the HULLFUNC functions in this module are the
    fallback.  The deadline does not deactivate it: after turn 20 the goal
    is simply no longer *urgent*, and the planners stop freezing the hub.
    """
    race = own_race(world)
    if any(is_alchemy_ship(ship) for ship in world.owned_ships):
        return None
    allowed = buildable_hulls(world)
    if profile is not None:
        candidates = [
            hull_id
            for hull_id in allowed
            if HULLS.get(hull_id) is not None
            and profile.role_score(hull_id, "alchemy", race=race)
            >= hull_roles.ROLE_MIN_SCORE
        ]
    else:
        candidates = [
            hull_id
            for hull_id in allowed
            if HULLS.get(hull_id) is not None
            and hull_has_function(hull_id, FUNC_ALCHEMY, race)
        ]
    if not candidates:
        return None
    hull = min(candidates, key=lambda hull_id: (HULLS[hull_id].tech, hull_id))
    hub = _alchemy_hub(world)
    if hub is None or hub.base is None:
        return None
    return AlchemyGoal(
        hull_id=hull,
        hull_tech=HULLS[hull].tech,
        deadline=deadline,
        hub_planet_id=hub.id,
        hub_base_id=hub.base.baseID,
        htech=hub.base.Htech,
        turn=world.turn,
    )


#: Temperature PHost grows population fastest at.
TERRAFORM_TARGET_TEMP = 50
#: PHost growth limit (formulas.html): below 15 or above 84 growth is 0.
TERRAFORM_GROWTH_MIN_TEMP = 15
TERRAFORM_GROWTH_MAX_TEMP = 84
#: "Big need": rich natives on a planet where growth is impossible.
TERRAFORM_RICH_NATIVES = 10_000
#: Amorphous natives (species 5) are excluded from "rich natives" value.
TERRAFORM_AMORPHOUS_SPECIES = 5


def terraform_direction(temperature: int) -> str:
    """``heat`` below 50 degrees, ``cool`` above it, empty at the ideal."""
    if temperature < TERRAFORM_TARGET_TEMP:
        return "heat"
    if temperature > TERRAFORM_TARGET_TEMP:
        return "cool"
    return ""


def terraformer_big_need(planet: WorldPlanet) -> str:
    """Direction of urgent terraforming need, or '' if none.

    Big need = rich natives (>= TERRAFORM_RICH_NATIVES, non-amorphous) on an
    owned planet with extreme temperature where PHost population/native growth
    is zero (<15 or >84). Mild 15..84 is never a need.
    """
    if planet.owner <= 0:
        return ""
    natives = int(getattr(planet, "natives", 0) or 0)
    species = int(getattr(planet, "species", 0) or 0)
    if natives < TERRAFORM_RICH_NATIVES or species == TERRAFORM_AMORPHOUS_SPECIES:
        return ""
    temp = int(getattr(planet, "temperature", 50) or 50)
    if temp < TERRAFORM_GROWTH_MIN_TEMP:
        return "heat"
    if temp > TERRAFORM_GROWTH_MAX_TEMP:
        return "cool"
    return ""


def _hull_function_ids(
    hull_id: int, race: int, profile: hull_roles.HullProfile | None
) -> frozenset[int]:
    """HULLFUNC ids of a hull, from the profile when one is loaded."""
    if profile is not None:
        info = profile.hull(hull_id)
        if info is not None:
            return info.function_ids(race)
    return hull_functions(hull_id, race)


def hull_terraform_direction(
    hull_id: int,
    race: int = 0,
    profile: hull_roles.HullProfile | None = None,
) -> str:
    """Direction a hull can terraform in: ``heat``, ``cool``, ``both`` or ``""``.

    Read from the hull functions of the current ship list (HULLFUNC.TXT or
    the PHost defaults), never from a hull number: ``HeatsTo50`` and
    ``HeatsTo100`` heat, ``CoolsTo50`` cools.
    """
    functions = _hull_function_ids(hull_id, race, profile)
    heats = bool(functions & {FUNC_HEATS_TO_50, FUNC_HEATS_TO_100})
    cools = FUNC_COOLS_TO_50 in functions
    if heats and cools:
        return "both"
    if heats:
        return "heat"
    if cools:
        return "cool"
    return ""


def terraform_target(
    world: World,
    hull_id: int,
    race: int = 0,
    position: tuple[int, int] | None = None,
    profile: hull_roles.HullProfile | None = None,
) -> WorldPlanet | None:
    """Own planet this terraformer should normalise to 50 degrees, if any.

    Only big-need planets (rich non-amorphous natives, growth-blocking
    temperature <15 or >84) are valid targets.  Mild 15..84 off-optimum
    planets are never selected (ATTENTION C_TERRAFORMER_BIG_NEED).
    """
    direction = hull_terraform_direction(hull_id, race, profile)
    if not direction:
        return None
    best: tuple[tuple, WorldPlanet] | None = None
    for planet in world.owned_planets:
        needed = terraformer_big_need(planet)
        if not needed:
            continue
        if direction != "both" and needed != direction:
            continue
        known = planet.position or world.map.planet_position(planet.id)
        if known is None:
            continue
        distance = (
            world.map.distance(position, known) if position is not None else 0.0
        )
        key = (
            distance,
            -abs(planet.temperature - TERRAFORM_TARGET_TEMP),
            planet.id,
        )
        if best is None or key < best[0]:
            best = (key, planet)
    return best[1] if best is not None else None


def terraform_big_need_target(
    world: World,
    hull_id: int,
    race: int = 0,
    position: tuple[int, int] | None = None,
    profile: hull_roles.HullProfile | None = None,
) -> WorldPlanet | None:
    """Nearest owned big-need planet this terraformer can serve.

    Used for the big-need build imperative: the build is justified only by a
    big-need planet, so the recorded target must also be a big-need planet
    (mild 15..84 planets never trigger a terraformer).
    """
    direction = hull_terraform_direction(hull_id, race, profile)
    if not direction:
        return None
    best: tuple[tuple, WorldPlanet] | None = None
    for planet in world.owned_planets:
        needed = terraformer_big_need(planet)
        if not needed:
            continue
        if direction != "both" and needed != direction:
            continue
        known = planet.position or world.map.planet_position(planet.id)
        if known is None:
            continue
        distance = (
            world.map.distance(position, known) if position is not None else 0.0
        )
        key = (
            distance,
            -abs(planet.temperature - TERRAFORM_TARGET_TEMP),
            planet.id,
        )
        if best is None or key < best[0]:
            best = (key, planet)
    return best[1] if best is not None else None


def _terraformer_imperative(
    world: World,
    planet: WorldPlanet,
    race: int,
    allowed: set[int],
    h_tech: int,
    profile: hull_roles.HullProfile | None = None,
) -> HullSpec | None:
    """Terraformer hull this base should build next, if any (big-need only).

    Big need = owned planet with rich non-amorphous natives and extreme
    temperature where PHost growth is zero (<15 or >84). Mild 15..84 planets
    never trigger a terraformer. One terraformer per needed direction.
    Long-term: caller must not use this before first-wave is satisfied.
    """
    needed = {
        direction
        for owned in world.owned_planets
        if (direction := terraformer_big_need(owned))
    }
    if not needed:
        return None
    covered: set[str] = set()
    for ship in world.owned_ships:
        direction = hull_terraform_direction(ship.hull, race, profile)
        if direction == "both":
            covered |= needed
        elif direction:
            covered.add(direction)
    missing = needed - covered
    if not missing:
        return None
    candidates: list[tuple[tuple, HullSpec]] = []
    for hull_id in sorted(allowed):
        hull = HULLS.get(hull_id)
        if hull is None or hull.tech > h_tech:
            continue
        if hull_slot(race, hull_id) is None:
            continue
        direction = hull_terraform_direction(hull_id, race, profile)
        if not direction:
            continue
        covers = missing if direction == "both" else ({direction} & missing)
        if not covers:
            continue
        exact = bool(
            _hull_function_ids(hull_id, race, profile)
            & {FUNC_HEATS_TO_50, FUNC_COOLS_TO_50}
        )
        candidates.append(
            (
                (
                    -len(covers),
                    0 if exact else 1,
                    hull.cost + hull.ele_t + hull.ele_d + hull.ele_m,
                    hull.tech,
                    hull.id,
                ),
                hull,
            )
        )
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _support_imperative(
    world: World,
    planet: WorldPlanet,
    race: int,
    allowed: set[int],
    h_tech: int,
    profile: hull_roles.HullProfile | None = None,
) -> HullSpec | None:
    """Alchemy (then refinery) hull this base should build next, if any.

    The imperative (NOW-4): a race with no alchemy ship near this base
    builds one at the first legal opportunity -- hull in the race list,
    Htech high enough, one per cluster.  Refinery follows when the
    empire's neutronium stock is scarce.  With a *profile* the hull roles
    ``alchemy``/``refinery`` of the current ship list decide; without one
    the HULLFUNC functions in this module are the fallback.  Abilities
    never come from a hard-coded hull number.
    """
    base_pos = planet.position or world.map.planet_position(planet.id)
    alchemy_present = False
    refinery_present = False
    for ship in world.owned_ships:
        if is_alchemy_ship(ship):
            if base_pos is None or world.map.distance(
                ship.position, base_pos
            ) <= ALCHEMY_CLUSTER_RADIUS:
                alchemy_present = True
        if is_refinery_ship(ship):
            refinery_present = True
    candidates: list[tuple[int, HullSpec]] = []
    for hull_id in sorted(allowed):
        hull = HULLS.get(hull_id)
        if hull is None or hull.tech > h_tech:
            continue
        if hull_slot(race, hull_id) is None:
            continue
        if profile is not None:
            if (
                profile.role_score(hull_id, "alchemy", race=race)
                >= hull_roles.ROLE_MIN_SCORE
            ):
                candidates.append((0, hull))
            elif (
                not refinery_present
                and profile.role_score(hull_id, "refinery", race=race)
                >= hull_roles.ROLE_MIN_SCORE
            ):
                candidates.append((1, hull))
            continue
        if hull_has_function(hull_id, FUNC_ALCHEMY, race):
            candidates.append((0, hull))
        elif not refinery_present and hull_has_function(
            hull_id, FUNC_REFINERY, race
        ) or (
            not refinery_present
            and hull_has_function(hull_id, FUNC_ADVANCED_REFINERY, race)
        ):
            candidates.append((1, hull))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1].tech, item[1].id))
    # Alchemy first; refinery only under fuel scarcity.
    for priority, hull in candidates:
        if priority == 0 and not alchemy_present:
            return hull
        if priority == 1 and not alchemy_present:
            continue  # alchemy first, refinery after it exists
        if priority == 1:
            fuel_stock = sum(
                owned.mined("N") for owned in world.owned_planets
            )
            if fuel_stock < REFINERY_FUEL_SCARCITY:
                return hull
    return None


def is_alchemy_ship(ship) -> bool:
    """True when an owned ship record is an alchemy hull (HULLFUNC)."""
    return hull_has_function(ship.hull, FUNC_ALCHEMY)


def is_refinery_ship(ship) -> bool:
    """True when an owned ship record is a refinery hull (HULLFUNC)."""
    return hull_has_function(
        ship.hull, FUNC_REFINERY
    ) or hull_has_function(ship.hull, FUNC_ADVANCED_REFINERY)


def owns_alchemy_ship(world: World) -> bool:
    """True once the empire owns an alchemy hull (the early phase is over)."""
    return any(is_alchemy_ship(entry.ship) for entry in world.owned_ships)


def expansion_early_phase(world: World) -> tuple[int, bool]:
    """``(early_phase, merlin)`` for the expansion planner this turn.

    The early colonisation policy follows the same phase gate as the build
    planner:

    * an alchemy hull is owned -> :data:`~vgap_bot.expansion.EARLY_PHASE_3`
      with ``merlin=True`` (weak/empty worlds, nearest first, 100 mines);
    * the initial first wave is still being built
      (``first_wave_need(world) > 0``) -> legacy phase 1
      (:data:`~vgap_bot.expansion.EARLY_PHASE_LEGACY`, one-colonist claims);
    * otherwise (pre-Merlin, after phase 1) ->
      :data:`~vgap_bot.expansion.EARLY_PHASE_2` (good native worlds, 100
      factories then 50 mines).
    """
    if owns_alchemy_ship(world):
        return expansion_rules.EARLY_PHASE_3, True
    if first_wave_need(world) > 0:
        return expansion_rules.EARLY_PHASE_LEGACY, False
    return expansion_rules.EARLY_PHASE_2, False


def is_early_freighter(hull_id: int, race: int = 0) -> bool:
    """True for an unarmed cargo hull allowed before the first alchemy ship.

    The phase-2 colonisation freighter: a real hold (at least
    :data:`EARLY_FREIGHTER_MIN_CARGO` kt), at most 1000 kt and not the Large
    Freighter class (1000+ hold or tech 6+, expert E7: small -> medium -> at
    most 1000 kt).  Warships, terraformers and refinery/alchemy support hulls
    are never phase-2 freighters.
    """
    hull = HULLS.get(hull_id)
    if hull is None:
        return False
    if hull.weapon or hull.torp or hull.bays:
        return False
    if is_support_hull(hull_id, race) or is_terraformer(hull_id, race):
        return False
    if hull.tech >= 6:
        return False
    return (
        EARLY_FREIGHTER_MIN_CARGO
        <= hull.cargo
        <= expansion_rules.LOGISTICS_CARGO
    )


def is_medium_freighter(hull_id: int, race: int = 0) -> bool:
    """True for the Medium Freighter class: a 200..1000 kt early hold."""
    hull = HULLS.get(hull_id)
    return bool(
        hull is not None
        and is_early_freighter(hull_id, race)
        and hull.cargo >= expansion_rules.TRANSPORT_CARGO
    )


def _choose_build(
    world: World,
    planet: WorldPlanet,
    economy: EconomyPlan | None,
    composition: FleetComposition,
    allowed: set[int],
    freighter_need: "expansion_rules.FreighterNeed | None" = None,
    techs=None,
    alchemy: AlchemyGoal | None = None,
    expansion_short: bool = False,
    profile: hull_roles.HullProfile | None = None,
    preferred_warship: str = "",
) -> HullBuild | None:
    """Best affordable hull at *planet*, with a cheapest-valid fallback.

    The military preference is an armed hull.  When none can be paid for,
    the cheapest hull the base can legally assemble is ordered anyway:
    every empty base slot wastes a turn and strengthens the opponents by
    keeping a ship slot free (expert rule E2).

    ``alchemy`` is the hard imperative: at its hub the support hull comes
    before every other build.  Before the empire owns its first alchemy
    hull the early phase gate applies: only the one-time first wave (in
    :func:`plan_builds`) and unarmed colonisation freighters of at most
    1000 kt may be ordered, and the hub keeps building them while Merlin
    itself is not affordable instead of freezing the base.
    """
    base = world.base_at(planet.id)
    if base is None or base.buildhull:
        return None

    e_tech, h_tech, _w_tech, _t_tech = _effective_techs(base, techs)
    race = own_race(world)
    # Early phase gate: the first alchemy hull marks the end of phase 1/2.
    # Until it exists no warship, terraformer, refinery/support hull or Large
    # Freighter may be ordered (the alchemy imperative hull is the one
    # exception and is handled by its own branch below).
    pre_merlin = not owns_alchemy_ship(world)
    hub = _alchemy_hub(world)
    at_hub = hub is not None and planet.id == hub.id
    war_rank: dict[int, int] = {}
    if profile is not None:
        for index, choice in enumerate(
            hull_roles.hulls_for_phase("war", profile=profile, race=race)
        ):
            war_rank[choice.hull_id] = index
    hub_imperative = (
        alchemy is not None
        and not alchemy.past_deadline
        and at_hub
    )
    preferred: list[tuple[float, HullSpec, int]] = []
    fallback: list[tuple[int, HullSpec, int]] = []
    for hull_id in allowed:
        hull = HULLS.get(hull_id)
        if hull is None:
            continue
        if is_terraformer(hull_id, race):
            # A terraformer hull is reserved for the big-need imperative in
            # plan_builds: it is never a generic scout, transport or warship
            # (C_TERRAFORMER_BIG_NEED).
            continue
        if pre_merlin and not is_early_freighter(hull_id, race):
            # Early phase gate: before the first alchemy hull only the
            # one-time first wave (plan_builds) and unarmed colonisation
            # freighters are allowed.  Warships, support/refinery hulls,
            # terraformers and the Large Freighter stay locked; the Merlin
            # imperative is served by its own branch below, never by these
            # generic candidate lists.
            continue
        # The hull must be in this race's truehull row; TRN orders address
        # it by its 1-based slot, not by the hull id.
        slot = hull_slot(race, hull_id)
        if slot is None:
            continue
        # PHost checks each part against its own tech level (the level
        # bought this turn counts: tech is purchased before the build).
        if hull.tech > h_tech:
            continue
        fallback.append(
            (hull.cost + hull.ele_t + hull.ele_d + hull.ele_m, hull, slot)
        )
        if hull.weapon or hull.torp or hull.bays:
            preferred.append((_hull_score(hull, composition), hull, slot))
    preferred_hull = preferred_warship.strip().lower()
    preferred.sort(
        key=lambda item: (
            0
            if preferred_hull and preferred_hull in item[1].name.lower()
            else 1,
            war_rank.get(item[1].id, len(war_rank) + 1),
            -item[0],
            item[1].id,
        )
    )
    if pre_merlin:
        # Medium Freighter class first; a smaller hold only keeps the slot
        # busy when no medium hull is legal yet.
        fallback.sort(
            key=lambda item: (
                0 if is_medium_freighter(item[1].id, race) else 1,
                item[0],
                item[1].id,
            )
        )
    else:
        fallback.sort(key=lambda item: (item[0], item[1].id))

    available = {
        CARGO_T: _available(planet, economy, CARGO_T, planet.mined("T")),
        CARGO_D: _available(planet, economy, CARGO_D, planet.mined("D")),
        CARGO_M: _available(planet, economy, CARGO_M, planet.mined("M")),
        CARGO_CREDITS: _available(
            planet, economy, CARGO_CREDITS, planet.credits
        ),
    }

    if hub_imperative:
        # Hard imperative first: the alchemy hull at the first legal and
        # affordable opportunity.  Engines and beams are stored even before
        # hull tech is reached (they are independent parts), the hull only
        # once its tech is legal.  While saving, the hub only considers a
        # cheap expansion freighter, never a warship.
        support_hull = HULLS.get(alchemy.hull_id)
        if support_hull is not None:
            slot = hull_slot(race, support_hull.id)
            hull_legal = h_tech >= support_hull.tech
            if slot is not None and hull_legal:
                build = _make_build(
                    base,
                    planet,
                    support_hull,
                    slot,
                    available,
                    composition,
                    cheapest=True,
                    techs=techs,
                    # The alchemy ship is a fuel converter, not a fighter:
                    # the cheapest drive and beam are enough and keep the
                    # duranium/credits for the hull.  Explicit ids also stop
                    # a stored E7/E9 or heavy beam from winning the pick.
                    engine=1,
                    beam=1,
                )
                if build is not None:
                    return replace(
                        build,
                        reason=(
                            "Alchemy imperative: no alchemy ship in the "
                            f"empire; build {support_hull.name} by turn "
                            f"{alchemy.deadline} (Htech {h_tech})"
                        ),
                        rule_refs=[
                            "heuristic:alchemy-imperative",
                            "mech:hullfunc",
                        ],
                    )
        if expansion_short and alchemy.turn <= 12:
            # Scout coverage is short: a cheap non-combat hull grows the
            # empire now, and the alchemy parts can wait a turn (the hard
            # deadline is turn 20, not today).
            for _, hull, slot in fallback:
                if hull.weapon or hull.torp or hull.bays:
                    continue
                build = _make_build(
                    base,
                    planet,
                    hull,
                    slot,
                    available,
                    composition,
                    cheapest=True,
                    techs=techs,
                )
                if build is not None:
                    return replace(
                        build,
                        reason=(
                            "expansion coverage is short: build "
                            f"{hull.name} now; alchemy parts wait a turn"
                        ),
                        rule_refs=["expert:E7", "heuristic:expansion-short"],
                    )

    # Expansion asked for a freighter: build the smallest hull that carries
    # the requested load (small -> medium -> at most 1000 kt, expert E7).
    if freighter_need is not None:
        # A terraformer hull is never a freighter either: the big-need
        # imperative in plan_builds is its only build path.
        freighter_hulls = [
            hull_id
            for hull_id in sorted(allowed)
            if not is_terraformer(hull_id, race)
        ]
        if pre_merlin:
            # Before Merlin the largest allowed hold is the Medium Freighter
            # class: never the Large Freighter, a support hull or a warship
            # with cargo space.
            freighter_hulls = [
                hull_id
                for hull_id in freighter_hulls
                if is_early_freighter(hull_id, race)
            ]
        hull_id = expansion_rules.choose_freighter_hull(
            HULLS,
            freighter_hulls,
            freighter_need.cargo,
            max_cargo=1000,
            profile=profile,
            race=race,
        )
        hull = HULLS.get(hull_id) if hull_id is not None else None
        slot = hull_slot(race, hull_id) if hull_id is not None else None
        if hull is not None and slot is not None:
            role = freighter_need.role or "transport"
            engine, drive = _scout_drive(
                hull, e_tech, profile, role=role
            )
            if hull.tech > h_tech:
                # The hull itself is not legal yet: still a deferral, with
                # the drive rule in the reason (both missing levels are the
                # reason why nothing was ordered).  A different hull on the
                # starting drive is not a substitute: a transport without
                # its engine-10 drive is never built (user rule).
                return _deferred_build(
                    base,
                    planet,
                    hull,
                    slot,
                    role=role,
                    reason=(
                        f"{freighter_need.reason}; deferred: hull tech "
                        f"{hull.tech} is not available at Htech {h_tech}; "
                        f"{drive}"
                    ),
                )
            else:
                for candidate in _engine_candidates(engine):
                    build = _make_build(
                        base,
                        planet,
                        hull,
                        slot,
                        available,
                        composition,
                        cheapest=True,
                        techs=techs,
                        engine=candidate,
                    )
                    if build is None:
                        continue
                    note = drive
                    if candidate != engine:
                        spec = ENGINES.get(candidate)
                        name = spec.name if spec is not None else f"engine {candidate}"
                        note = (
                            f"{name} (engine tech {spec.tech if spec else '?'}): "
                            f"the preferred drive is not payable this turn"
                        )
                    return replace(
                        build,
                        role=role,
                        reason=f"{freighter_need.reason}; {note}",
                        rule_refs=[
                            "expert:E7",
                            "heuristic:freighter-size",
                            "mech:fuel",
                            "heuristic:role-engine",
                        ],
                    )
                # No usable drive for the freighter: the order is deferred.  A
                # transport without its engine-9 drive is never replaced by a
                # different hull (user rule): that fallback built Medium
                # Freighters on engine 7 (or the starting drive) under the
                # name of the deferred freighter.  The deferred HullBuild
                # emits no TRN command but keeps the reason in the plan, so
                # the decision log still explains why the base saved.
                return _deferred_build(
                    base,
                    planet,
                    hull,
                    slot,
                    role=role,
                    reason=f"{freighter_need.reason}; deferred: {drive}",
                )

    # Support imperative (NOW-4/FIX-108): an alchemy ship per cluster at
    # the first legal opportunity, then a refinery under fuel scarcity.
    # Support hulls were never reachable before: they sit in the preferred
    # list by weapon count but their hull tech (9-10) was gated by the
    # frozen Htech, and the fallback list prices them last.  When the
    # imperative hull is legal but not yet affordable the base saves for
    # it (returns nothing) until the timeout -- building a warship every
    # turn instead would spend the stockpile forever.
    support_hull = (
        None
        if hub_imperative
        else _support_imperative(
            world, planet, race, allowed, h_tech, profile=profile
        )
    )
    if (
        pre_merlin
        and support_hull is not None
        and not hull_has_function(support_hull.id, FUNC_ALCHEMY, race)
    ):
        # Before the first alchemy hull a refinery/support ship is not part
        # of the early phase: only the alchemy imperative itself is allowed.
        support_hull = None
    if (
        support_hull is not None
        and hull_has_function(support_hull.id, FUNC_ALCHEMY, race)
    ):
        # One alchemy ship, one base: without this every base at Htech 10
        # orders its own Merlin in the same turn (ten builds for one hull).
        if hub is not None and planet.id != hub.id:
            support_hull = None
    if support_hull is not None:
        slot = hull_slot(race, support_hull.id)
        is_alchemy_hull = hull_has_function(
            support_hull.id, FUNC_ALCHEMY, race
        )
        kind = "Alchemy" if is_alchemy_hull else "Refinery"
        build = (
            _make_build(
                base,
                planet,
                support_hull,
                slot,
                available,
                composition,
                cheapest=True,
                techs=techs,
                # Same rule as the hub imperative above: the alchemy hull
                # takes the cheapest drive/beam (never a stored E7/E9).
                engine=1 if is_alchemy_hull else None,
                beam=1 if is_alchemy_hull else None,
            )
            if slot is not None
            else None
        )
        if build is not None:
            return replace(
                build,
                reason=(
                    f"{kind} imperative: no {kind.lower()} ship near this "
                    f"cluster; build {support_hull.name} at first legal "
                    f"opportunity (Htech {h_tech})"
                ),
                rule_refs=[
                    "heuristic:alchemy-imperative",
                    "mech:hullfunc",
                ],
            )

    # Terraformer is long-term/big-need only and handled in plan_builds
    # after first-wave need is satisfied. Do not block builds or save for it
    # inside _choose_build.

    if not pre_merlin and support_hull is not None:
        # Save for it only at the hub base (other bases keep working)
        # and only while no freighter is urgently needed (a missing
        # freighter hull is built from the fallback list below instead
        # of parking the base for tens of turns, seed 201 races 4/5).
        # No turn deadline: abandoning the save at a fixed turn spent
        # the stockpile on warships and the support hull was never
        # ordered at all.  Before the first alchemy hull the hub must not
        # freeze: it keeps building the allowed early freighter instead.
        if freighter_need is None and hub is not None and planet.id == hub.id:
            return None

    # A fuel-starved fleet does not get another warship: the dry ships
    # already cannot move and the tanker queue is the bottleneck.  The
    # fallback list (freighters and other non-combat hulls) stays open, so
    # the base slot is not wasted.
    fuel_scarce = fleet_fuel_scarce(world)
    if not fuel_scarce:
        for _, hull, slot in preferred:
            build = _make_build(
                base,
                planet,
                hull,
                slot,
                available,
                composition,
                cheapest=False,
                techs=techs,
            )
            if build is not None:
                return build

        # Armed hull with the cheapest legal parts before settling for a
        # non-combat hull: a weak warship beats an empty base slot.
        for _, hull, slot in preferred:
            build = _make_build(
                base,
                planet,
                hull,
                slot,
                available,
                composition,
                cheapest=True,
                techs=techs,
            )
            if build is not None:
                return build
    for _, hull, slot in fallback:
        if fuel_scarce and (hull.weapon or hull.torp or hull.bays):
            # A fuel-starved fleet only gets unarmed hulls: another warship
            # would just join the dry ships.  If nothing unarmed is
            # affordable the base saves the stock instead.
            continue
        build = _make_build(
            base,
            planet,
            hull,
            slot,
            available,
            composition,
            cheapest=True,
            techs=techs,
        )
        if build is not None:
            if fuel_scarce:
                dry, total = fleet_fuel_state(world)
                return replace(
                    build,
                    reason=(
                        f"{build.reason}; fleet fuel is scarce "
                        f"({dry}/{total} dry): no new warship"
                    ),
                    rule_refs=[
                        *build.rule_refs,
                        "heuristic:fleet-fuel",
                    ],
                )
            return build
    return None


def _engine_candidates(engine: int) -> list[int]:
    """Usable drives from *engine* down: same or lower tech, never tech 1."""
    if engine <= 0 or engine not in ENGINES:
        return []
    top = ENGINES[engine].tech
    return sorted(
        (
            candidate
            for candidate, spec in ENGINES.items()
            if 1 < spec.tech <= top
        ),
        key=lambda candidate: (ENGINES[candidate].tech, candidate),
        reverse=True,
    )


def _scout_drive(
    hull: HullSpec,
    e_tech: int,
    profile: hull_roles.HullProfile | None = None,
    *,
    role: str = "scout",
) -> tuple[int, str]:
    """(engine, reason) for a hull used as a scout, coloniser or transport.

    Scouts and colonisers need engine tech
    :data:`expansion_rules.SCOUT_ENGINE_TECH` (Quantum Drive 7 in the
    standard list); transports and logistics hulls take the best drive the
    base can build.  A 1000+ kt hold is logistics whatever role the plan
    gave it, so a large freighter never gets the scout drive (user rule).
    Below the target the hull is deferred (engine 0) and the reason names
    the missing Etech -- a ship on the starting drive is worse than no ship
    (user rule).
    """
    effective = expansion_rules.dominant_engine_role(
        role,
        cargo=int(getattr(hull, "cargo", 0) or 0),
        hull_class=classify_hull(hull.id),
        firepower=int(getattr(hull, "firepower", 0) or 0),
    )
    engine = expansion_rules.choose_engine(
        ENGINES,
        e_tech,
        hull_mass=hull.mass,
        hull_engines=hull.engines,
        scout=role == "scout",
        hull_id=hull.id,
        role=role,
        hull_cargo=int(getattr(hull, "cargo", 0) or 0),
        hull_class=classify_hull(hull.id),
        hull_firepower=int(getattr(hull, "firepower", 0) or 0),
        profile=profile,
    )
    if engine <= 0:
        target = expansion_rules.ROLE_ENGINE_TECH.get(effective, 0)
        if target:
            return 0, (
                f"deferred: engine tech {target} is not available at Etech "
                f"{e_tech}; the base keeps the hull slot instead of building "
                "a ship on the starting drive"
            )
        return 0, f"no legal engine at Etech {e_tech}"
    spec = ENGINES.get(engine)
    name = spec.name if spec is not None else f"engine {engine}"
    tech = spec.tech if spec is not None else 0
    if effective in ("scout", "colonizer"):
        note = (
            f"{name} (engine tech {tech}) for the {effective} role: "
            "the scout drive keeps its range at warp 9"
        )
    else:
        note = (
            f"{name} (engine tech {tech}) for the {effective} role: "
            "the best drive the base can build"
        )
    return engine, note


def _hull_properties(hull: HullSpec) -> dict:
    """The hull facts a decision needs to explain its choice."""
    return {
        "id": hull.id,
        "name": hull.name,
        "mass": hull.mass,
        "cargo": hull.cargo,
        "weapon": hull.weapon,
        "torp": hull.torp,
        "bays": hull.bays,
        "engines": hull.engines,
        "tech": hull.tech,
        "cost": hull.cost,
        "firepower": hull.firepower,
    }


def _component_properties(spec: ComponentSpec | None) -> dict | None:
    if spec is None:
        return None
    data = {
        "id": spec.id,
        "name": spec.name,
        "tech": spec.tech,
        "cost": spec.cost,
        "t": spec.t,
        "d": spec.d,
        "m": spec.m,
    }
    if spec.kill or spec.expl:
        data.update({"kill": spec.kill, "expl": spec.expl})
    return data


def _first_wave_build(
    world: World,
    planet: WorldPlanet,
    economy: EconomyPlan | None,
    composition: FleetComposition,
    allowed: set[int],
    *,
    techs=None,
    profile: hull_roles.HullProfile | None = None,
) -> HullBuild | None:
    """Cheapest tiny cargo hull as a first-wave scout-colonizer.

    Absolute first-wave limits are never relaxed by a ``hull_roles`` profile:
    the hull must be a small, cheap, non-specialized cargo ship that can
    actually scout/colonize.  The drive is chosen for a scout: the best legal
    drive of the scout/logistics role, and the beam is the strongest legal
    one.  Every rejected candidate is kept with the reason computed from its
    own properties (mass, cargo, kind, tech, price), so the decision can show
    *why* the hull was chosen instead of a static phrase.
    """
    base = world.base_at(planet.id)
    if base is None or base.buildhull:
        return None
    if not first_wave_window_open(world):
        # The wave is built once: outside the initial window no new
        # first-wave hull is ordered (a lost scout is not replaced).
        return None
    e_tech, h_tech, w_tech, t_tech = _effective_techs(base, techs)
    race = own_race(world)
    available = {
        CARGO_T: _available(planet, economy, CARGO_T, planet.mined("T")),
        CARGO_D: _available(planet, economy, CARGO_D, planet.mined("D")),
        CARGO_M: _available(planet, economy, CARGO_M, planet.mined("M")),
        CARGO_CREDITS: _available(
            planet, economy, CARGO_CREDITS, planet.credits
        ),
    }
    alternatives: list[dict] = []
    constraints: set[str] = set()
    candidates: list[tuple] = []

    def reject(
        hull: HullSpec,
        reasons: list[tuple[str, str]],
        *,
        slot: int | None = None,
    ) -> None:
        for constraint, text in reasons:
            constraints.add(constraint)
        alternatives.append(
            {
                "option": f"hull{hull.id} {hull.name}",
                "why_not": "; ".join(text for _constraint, text in reasons),
                "constraints": sorted({item[0] for item in reasons}),
                "properties": _hull_properties(hull),
                "slot": slot,
            }
        )

    for hull_id in sorted(allowed):
        hull = HULLS.get(hull_id)
        if hull is None:
            continue
        reasons: list[tuple[str, str]] = []
        if hull.cargo <= 0:
            reasons.append(
                ("C_FIRST_WAVE_HULL", f"cargo {hull.cargo} is not a hold")
            )
        else:
            if hull.mass > expansion_rules.LIGHT_SCOUT_MASS:
                reasons.append(
                    (
                        "C_FIRST_WAVE_HULL",
                        f"mass {hull.mass} > {expansion_rules.LIGHT_SCOUT_MASS}",
                    )
                )
            if hull.cargo > 200:
                reasons.append(
                    ("C_FIRST_WAVE_HULL", f"cargo {hull.cargo} > 200")
                )
            if is_support_hull(hull_id, race) or is_terraformer(
                hull_id, race
            ):
                kind = (
                    "terraformer"
                    if is_terraformer(hull_id, race)
                    else "support"
                )
                reasons.append(
                    (
                        "C_FIRST_WAVE_HULL",
                        f"is a {kind} hull (reserved for its own phase)",
                    )
                )
            if classify_hull(hull_id) == "transport":
                reasons.append(
                    (
                        "C_FIRST_WAVE_HULL",
                        f"is a transport ({hull.cargo} kt hold): logistics, "
                        "not a first-wave scout",
                    )
                )
            if hull.weapon > 1 or hull.torp or hull.bays:
                reasons.append(
                    (
                        "C_FIRST_WAVE_HULL",
                        "first-wave light armed scout allows at most 1 beam "
                        "and no torpedoes/bays; hull has "
                        f"{hull.weapon} beam slot(s), "
                        f"{hull.torp} torpedo tube(s), {hull.bays} bay(s)",
                    )
                )
        slot = hull_slot(race, hull_id)
        if slot is None:
            reasons.append(
                (
                    "C_FIRST_WAVE_HULL",
                    f"is not in the truehull of race {race}",
                )
            )
        elif hull.tech > h_tech:
            reasons.append(
                (
                    "C_ATOMIC_BUILD",
                    f"hull tech {hull.tech} > Htech {h_tech}",
                )
            )
        if reasons:
            reject(hull, reasons, slot=slot)
            continue
        engine, drive = _scout_drive(hull, e_tech, profile)
        beam = (
            _pick_scout_beam(w_tech, base.Bstore, cheapest=True)
            if hull.weapon
            else 0
        )
        engine_spec = ENGINES.get(engine)
        beam_spec = BEAMS.get(beam)
        engine_cost = (
            engine_spec.cost * max(1, hull.engines) if engine_spec else 0
        )
        beam_cost = beam_spec.cost * hull.weapon if beam_spec else 0
        armed = 1 if hull.weapon else 0
        price = (
            hull.cost
            + hull.ele_t
            + hull.ele_d
            + hull.ele_m
            + engine_cost
            + beam_cost
        )
        hull_checks = [
            {
                "constraint": "C_FIRST_WAVE_HULL",
                "field": "mass",
                "value": hull.mass,
                "limit": expansion_rules.LIGHT_SCOUT_MASS,
                "ok": hull.mass <= expansion_rules.LIGHT_SCOUT_MASS,
            },
            {
                "constraint": "C_FIRST_WAVE_HULL",
                "field": "cargo",
                "value": hull.cargo,
                "limit": 200,
                "ok": 0 < hull.cargo <= 200,
            },
            {
                "constraint": "C_FIRST_WAVE_HULL",
                "field": "kind",
                "value": classify_hull(hull_id),
                "limit": "not support/terraformer/transport",
                "ok": True,
            },
            {
                "constraint": "C_ENGINE_ROLE",
                "field": "engine",
                "value": engine,
                "limit": expansion_rules.ROLE_ENGINE_TECH.get(
                    expansion_rules.dominant_engine_role(
                        "scout",
                        cargo=hull.cargo,
                        hull_class=classify_hull(hull_id),
                        firepower=hull.firepower,
                    ),
                    0,
                ),
                "ok": engine > 0,
            },
        ]
        if engine <= 0:
            constraints.add("C_ENGINE_ROLE")
            alternatives.append(
                {
                    "option": f"hull{hull_id} {hull.name}",
                    "why_not": drive,
                    "constraints": ["C_ENGINE_ROLE"],
                    "properties": _hull_properties(hull),
                    "slot": slot,
                }
            )
        candidates.append(
            (
                price,
                0 if armed else 1,
                hull.mass,
                hull_id,
                hull,
                slot,
                engine,
                beam,
                drive,
                hull_checks,
            )
        )
    # Armed first: the first wave is a group of cheap ARMED scout-colonizers
    # (an unarmed cargo hull is only the fallback when the race has no legal
    # armed hull), then price, mass and id break the tie.
    candidates.sort(key=lambda item: (item[1], item[0], item[2], item[3]))

    def described(
        build: HullBuild,
        hull: HullSpec,
        engine: int,
        beam: int,
        hull_checks: list[dict],
    ) -> HullBuild:
        _engine, drive = _scout_drive(hull, e_tech, profile)
        if engine != _engine:
            drive = f"engine {engine} (the chosen drive could not be paid)"
        engine_spec = ENGINES.get(engine)
        beam_spec = BEAMS.get(beam)
        engine_cost = (
            engine_spec.cost * max(1, hull.engines) if engine_spec else 0
        )
        beam_cost = beam_spec.cost * hull.weapon if beam_spec else 0
        price = (
            hull.cost
            + hull.ele_t
            + hull.ele_d
            + hull.ele_m
            + engine_cost
            + beam_cost
        )
        own_alternatives = list(alternatives)
        return replace(
            build,
            role="scout",
            reason=(
                f"first wave: build {hull.name} as a scout-colonizer; "
                f"{drive}"
            ),
            rule_refs=("expert:E7", "heuristic:first-wave", "mech:fuel"),
            alternatives=own_alternatives,
            constraints=sorted(constraints | {"C_FIRST_WAVE_HULL"}),
            inputs={
                "hull": _hull_properties(hull),
                "engine": _component_properties(engine_spec),
                "beam": _component_properties(beam_spec),
                "price": {
                    "credits": price,
                    "hull": hull.cost,
                    "engine": engine_cost,
                    "beam": beam_cost,
                    "minerals": {
                        "tritanium": hull.ele_t,
                        "duranium": hull.ele_d,
                        "molybdenum": hull.ele_m,
                    },
                },
                "base_tech": {
                    "E": e_tech,
                    "H": h_tech,
                    "W": w_tech,
                    "T": t_tech,
                },
                "available": dict(available),
                "checks": hull_checks,
            },
        )

    for (
        _price,
        _unarmed,
        _mass,
        _hull_id,
        hull,
        slot,
        engine,
        beam,
        _drive,
        _checks,
    ) in candidates:
        if engine <= 0:
            continue
        build = _make_build(
            base,
            planet,
            hull,
            slot,
            available,
            composition,
            cheapest=True,
            techs=techs,
            engine=engine,
            beam=beam if hull.weapon else None,
        )
        if build is None:
            alternatives.append(
                {
                    "option": f"hull{hull.id} {hull.name}",
                    "why_not": (
                        f"not payable: price {_price} mc / "
                        f"{hull.ele_t}T {hull.ele_d}D {hull.ele_m}M "
                        f"exceeds the available "
                        f"{available[CARGO_CREDITS]} mc / "
                        f"{available[CARGO_T]}T {available[CARGO_D]}D "
                        f"{available[CARGO_M]}M"
                    ),
                    "constraints": [],
                    "properties": _hull_properties(hull),
                    "slot": slot,
                }
            )
            continue
        for (
            other_price,
            _other_unarmed,
            _other_mass,
            _other_id,
            other,
            _other_slot,
            _other_engine,
            _other_beam,
            _other_drive,
            _other_checks,
        ) in candidates:
            if other.id == hull.id:
                continue
            if _other_engine <= 0:
                continue
            alternatives.append(
                {
                    "option": f"hull{other.id} {other.name}",
                    "why_not": (
                        f"more expensive: price {other_price} mc vs the "
                        f"chosen {_price} mc"
                        if other_price > _price
                        else (
                            f"same price {other_price} mc but the chosen "
                            f"hull is armed first / lighter"
                        )
                    ),
                    "constraints": [],
                    "properties": _hull_properties(other),
                    "slot": _other_slot,
                }
            )
        return described(build, hull, engine, beam, _checks)
    # No scout drive (tech or money): defer the hull instead of filling the
    # slot with the starting drive (user rule).
    for (
        _price,
        _unarmed,
        _mass,
        _hull_id,
        hull,
        slot,
        engine,
        _beam,
        drive,
        _checks,
    ) in candidates:
        if engine > 0:
            # Had a valid engine but could not pay/build; try next.
            continue
        deferred = _deferred_build(
            base,
            planet,
            hull,
            slot,
            role="scout",
            reason=f"first wave deferred: {drive}",
        )
        return replace(
            deferred,
            alternatives=list(alternatives),
            constraints=sorted(constraints | {"C_FIRST_WAVE_HULL"}),
            inputs={
                "hull": _hull_properties(hull),
                "engine": None,
                "beam": None,
                "base_tech": {
                    "E": e_tech,
                    "H": h_tech,
                    "W": w_tech,
                    "T": t_tech,
                },
                "available": dict(available),
                "checks": _checks,
            },
        )
    # Engines existed but none payable as a full build: defer cheapest.
    if candidates:
        (
            _price,
            _unarmed,
            _mass,
            _hull_id,
            hull,
            slot,
            _engine,
            _beam,
            drive,
            _checks,
        ) = candidates[0]
        deferred = _deferred_build(
            base,
            planet,
            hull,
            slot,
            role="scout",
            reason=f"first wave deferred: {drive}",
        )
        return replace(
            deferred,
            alternatives=list(alternatives),
            constraints=sorted(constraints | {"C_FIRST_WAVE_HULL"}),
            inputs={"hull": _hull_properties(hull)},
        )
    return None


#: Starbase tech order codes (economy ``BasePlan.tech`` keys).
TECH_ORDER_CODES = {"E": 0x29, "H": 0x2A, "W": 0x2B, "T": 0x36}

def _techs_for_base(world: World, planet: WorldPlanet, upgrades) -> tuple | None:
    """Effective (E, H, W, T) for *planet*'s base, or None without a base."""
    base = world.base_at(planet.id)
    if base is None or not upgrades:
        return None
    levels = {
        "E": base.Etech,
        "H": base.Htech,
        "W": base.Wtech,
        "T": base.Ttech,
    }
    for key, code in TECH_ORDER_CODES.items():
        if code in upgrades:
            levels[key] = upgrades[code]
    return (levels["E"], levels["H"], levels["W"], levels["T"])


def plan_builds(
    world: World,
    economy: EconomyPlan | None,
    composition: FleetComposition,
    *,
    max_builds: int = 1,
    freighter_need: "expansion_rules.FreighterNeed | None" = None,
    tech_upgrades: dict[int, dict[int, int]] | None = None,
    alchemy: AlchemyGoal | None = None,
    expansion_short: bool = False,
    first_wave_need: int = 0,
    profile: hull_roles.HullProfile | None = None,
    preferred_warship: str = "",
) -> list[HullBuild]:
    """Order ships at owned starbases while ship slots remain.

    ``max_builds`` is the number of bases that may build this turn (0
    disables building).  The 500-ship limit is honoured: no order is
    generated once the player has no free slot.  ``freighter_need`` (from
    the expansion planner) is served before warships when it can be paid.
    ``tech_upgrades`` maps base id to the tech orders the economy plan
    buys this turn; builds are priced against those effective levels
    (PHost buys tech before it builds, FIX-108).  ``first_wave_need`` is
    how many tiny scout-colonizers the early strategy still wants: while
    it is positive one base per turn builds the cheapest such hull.  The
    wave is only built inside :data:`FIRST_WAVE_BUILD_WINDOW`; afterwards
    the need is ignored, so a lost scout is never replaced.
    ``preferred_warship`` (playbook ``fleet.preferred_warship``) puts a hull
    whose name contains it first among the armed candidates; empty keeps the
    classic order.  Before the empire owns its first alchemy hull the build
    list is limited to the first wave and unarmed colonisation freighters
    (the early phase gate in :func:`_choose_build`).
    """
    if max_builds <= 0:
        return []
    slots = world.ship_slots_left
    if slots <= 0:
        return []
    allowed = buildable_hulls(world)
    builds: list[HullBuild] = []
    # Early phase gate: before the first alchemy hull the build plan is
    # limited to the one-time first wave and unarmed colonisation freighters
    # (see _choose_build); the terraformer imperative stays locked.
    pre_merlin = not owns_alchemy_ship(world)
    planets = world.owned_planets
    if alchemy is not None:
        # The imperative hub gets the (usually only) build slot first.
        planets = sorted(
            planets,
            key=lambda planet: 0 if planet.id == alchemy.hub_planet_id else 1,
        )
    # The wave is built once: outside the initial window a caller-provided
    # first_wave_need is ignored too, so no lost scout is replaced forever.
    wave_left = (
        max(0, first_wave_need) if first_wave_window_open(world) else 0
    )
    for planet in planets:
        if len(builds) >= min(max_builds, slots):
            break
        base = world.base_at(planet.id)
        upgrades = (
            tech_upgrades.get(base.baseID)
            if base is not None and tech_upgrades
            else None
        )
        techs = _techs_for_base(world, planet, upgrades)
        build = _choose_build(
            world,
            planet,
            economy,
            composition,
            allowed,
            freighter_need=freighter_need,
            techs=techs,
            alchemy=alchemy,
            profile=profile,
            preferred_warship=preferred_warship,
        )
        # P4: phase obligations come first.  An unfinished first wave owns
        # the base slot even at the alchemy hub -- an atomic Merlin bought
        # here would spend turn 1's stock before any scout exists.
        if wave_left > 0:
            wave = _first_wave_build(
                world,
                planet,
                economy,
                composition,
                allowed,
                techs=techs,
                profile=profile,
            )
            # A deferred wave order emits no command.  After Merlin it never
            # replaces a real hull the base could build this turn; before
            # Merlin the wave is the early obligation and owns the slot (the
            # base would otherwise always prefer the freighter and never buy
            # the scout drive the wave needs).
            if wave is not None and (
                pre_merlin
                or wave.order_hull
                or build is None
                or not build.order_hull
            ):
                build = wave
                wave_left -= 1
        # P3: terraformer only on big need, after first wave, and never
        # displacing critical scout/freighter/alchemy build. If not payable,
        # do not hoard/block.  Before the first alchemy hull terraformers are
        # locked (early phase gate).
        if not pre_merlin and wave_left <= 0 and freighter_need is None:
            race = own_race(world)
            terra_hull = _terraformer_imperative(
                world, planet, race, allowed,
                (techs[1] if techs else (world.base_at(planet.id).Htech if world.base_at(planet.id) else 1)),
                profile,
            )
            if terra_hull is not None:
                # Do not displace support/alchemy/refinery or active freighter need.
                displace = build is None or (
                    not is_support_hull(build.hull, race)
                    and classify_hull(build.hull) != "transport"
                    and build.role not in ("scout", "colonizer")
                )
                if displace:
                    slot = hull_slot(race, terra_hull.id)
                    if slot is not None:
                        available = {
                            CARGO_T: _available(planet, economy, CARGO_T, planet.mined("T")),
                            CARGO_D: _available(planet, economy, CARGO_D, planet.mined("D")),
                            CARGO_M: _available(planet, economy, CARGO_M, planet.mined("M")),
                            CARGO_CREDITS: _available(planet, economy, CARGO_CREDITS, planet.credits),
                        }
                        terra_build = _make_build(
                            base, planet, terra_hull, slot, available, composition,
                            cheapest=True, techs=techs,
                        )
                        target = (
                            terraform_big_need_target(
                                world,
                                terra_hull.id,
                                race,
                                planet.position
                                or world.map.planet_position(planet.id),
                                profile=profile,
                            )
                            if terra_build is not None
                            else None
                        )
                        if terra_build is not None and target is not None:
                            build = replace(
                                terra_build,
                                role="support",
                                target_planet_id=target.id,
                                reason=(
                                    "Terraformer imperative/big need: "
                                    f"planet #{target.id} temp "
                                    f"{target.temperature} -> "
                                    f"{TERRAFORM_TARGET_TEMP}; build "
                                    f"{terra_hull.name} (rich natives, growth 0)"
                                ),
                                rule_refs=["heuristic:terraformer-big-need", "mech:hullfunc"],
                            )
        if build is not None:
            dry, total = fleet_fuel_state(world)
            builds.append(
                replace(
                    build,
                    reason=(
                        f"{build.reason}; fleet {total}/{world.ship_limit} "
                        f"ships ({dry} dry)"
                    ),
                )
            )
    return builds


# ---------------------------------------------------------------------------
# TRN commands
# ---------------------------------------------------------------------------
def _unique_refs(*references: str) -> list[str]:
    result: list[str] = []
    for reference in references:
        if reference not in result:
            result.append(reference)
    return result


def task_rule_refs(task) -> list[str]:
    """Rule sources that justify a ship task (mission and movement)."""
    mission = task.mission
    if mission == MISSION_SPECIAL:
        references = ["expert:E3", "race:liz-aggressive-v1"]
    elif mission == MISSION_COLONIZE:
        references = ["expert:E4", "heuristic:colony-target"]
    elif mission == MISSION_GATHER_FUEL:
        references = ["expert:E1", "mech:fuel", "bot:romulus#fuelCheck"]
    elif mission in (MISSION_KILL, MISSION_INTERCEPT):
        references = ["heuristic:campaign", "mech:combat"]
    elif mission == MISSION_MINE_SWEEP:
        references = ["heuristic:campaign", "mech:minesweep"]
    elif mission == MISSION_LAY_MINES:
        references = ["heuristic:campaign", "mech:mines"]
    elif mission == MISSION_CLOAK:
        references = ["heuristic:campaign", "mech:cloak"]
    else:
        references = ["heuristic:campaign"]
    extra = getattr(task, "rule_refs", ()) or ()
    if task.waypoint is not None and task.speed > 0:
        references = _unique_refs(
            *references, "expert:E1", "mech:fuel"
        )
    references = _unique_refs(*references, *extra)
    return references


def mission_alternatives(task) -> list[dict]:
    """At least one rejected option for a ship mission, with the reason.

    The decision log is meant to be auditable: a mission choice without the
    option that was not taken cannot be checked afterwards.
    """
    mission = task.mission
    if mission == MISSION_GATHER_FUEL:
        return [
            {
                "option": "fly to the target now",
                "why_not": (
                    "the fuel on board does not pay for the trip plus the "
                    "reserve for the return"
                ),
            }
        ]
    if mission == MISSION_SPECIAL:
        return [
            {
                "option": "join the fleet campaign",
                "why_not": (
                    "Hissssss raises the planet income more than one extra "
                    "escort would"
                ),
            }
        ]
    if mission == MISSION_COLONIZE:
        return [
            {
                "option": "keep the hull for logistics",
                "why_not": (
                    "the colony target is ranked above another supply run "
                    "and a settled world pays back the hull"
                ),
            }
        ]
    if mission in (MISSION_KILL, MISSION_INTERCEPT):
        if task.waypoint is not None and task.speed > 0:
            return [
                {
                    "option": "hold at the home world",
                    "why_not": (
                        "the contact is closer to our space than any other "
                        "job and a warship that stays home does nothing"
                    ),
                }
            ]
        if task.target_id:
            return [
                {
                    "option": "leave the contact and hold elsewhere",
                    "why_not": (
                        "the contact is at the ship's position, so staying "
                        "keeps the fight and the defence"
                    ),
                }
            ]
        return [
            {
                "option": "sortie to the contact",
                "why_not": (
                    "no hostile contact is reachable on the fuel on board, "
                    "so the ship keeps its position and stays ready"
                ),
            }
        ]
    if mission == MISSION_MINE_SWEEP:
        return [
            {
                "option": "ignore the mines",
                "why_not": "the minefield would close the route to our worlds",
            }
        ]
    if mission == MISSION_LAY_MINES:
        return [
            {
                "option": "patrol instead",
                "why_not": (
                    "a minefield guards the border while the ship is away"
                ),
            }
        ]
    if mission == MISSION_CLOAK:
        return [
            {
                "option": "stay uncloaked",
                "why_not": "cloak hides the ship from a stronger contact",
            }
        ]
    if task.waypoint is None or task.speed <= 0:
        return [
            {
                "option": "move to the nearest unknown planet",
                "why_not": (
                    "no destination is reachable on the fuel on board this "
                    "turn"
                ),
            }
        ]
    return [
        {
            "option": "hold at the nearest own world",
            "why_not": (
                f"the target is reachable and mission {mission} is useful "
                "there"
            ),
        }
    ]


def speed_alternatives(task) -> list[dict]:
    """Rejected speed options: faster costs fuel, holding wastes a turn."""
    if task.speed <= 0:
        return [
            {
                "option": "move at warp 2",
                "why_not": "there is no fuel or no distance left to cover",
            }
        ]
    return [
        {
            "option": "hold at warp 0",
            "why_not": "the target still needs this ship this turn",
        },
        {
            "option": f"warp {task.speed + 1}",
            "why_not": "a higher warp burns more fuel without arriving sooner",
        },
    ]


def waypoint_alternatives(task) -> list[dict]:
    """Rejected destination option for a moving ship."""
    if task.waypoint is None:
        return [
            {
                "option": "fly to the old waypoint",
                "why_not": "warp 0 can never reach it, so the waypoint is cleared",
            }
        ]
    return [
        {
            "option": "stay at the current position",
            "why_not": "the task needs the ship at the target",
        }
    ]


def _record(
    decisions,
    command: TrnCommand,
    *,
    turn: int,
    race: int,
    summary: str,
    reason: str,
    rule_ref,
    inputs: dict | None = None,
    alternatives: list[dict] | None = None,
    confidence: float = 0.5,
):
    if decisions is None:
        return
    decisions.append(
        decision_for_command(
            command,
            turn=turn,
            race=race,
            summary=summary,
            reason=reason,
            rule_ref=rule_ref,
            inputs=inputs,
            alternatives=alternatives,
            confidence=confidence,
        )
    )


def _arbitrate_tasks(
    tasks, ledger: TaskLedger | None = None
) -> tuple[list[ShipTask], dict[int, list[ShipTask]]]:
    """One task per ship (FIX-05); the losers are grouped for the log.

    A higher rank always wins, so a hold written before or after a combat
    order can never cancel it.  On equal rank the later task wins: it is the
    more specific planner pass, the same rule :func:`_dedupe_tasks` uses.

    With *ledger* the owner priority of :mod:`vgap_bot.task_ledger` joins the
    key: a deliberate task beats a fallback, then the owner table (combat
    above idle), then the command rank.  Without it the old rank-only rule
    is unchanged.
    """
    winners: dict[int, ShipTask] = {}
    order: list[int] = []
    losers: dict[int, list[ShipTask]] = {}
    # The owner table is an *enforce* rule.  In shadow (and off) the old
    # rank-only arbitration must keep winning, otherwise the tasks -- and
    # with them the commands -- would change just because a ledger exists.
    ledger_active = (
        ledger is not None and getattr(ledger, "mode", "off") == "enforce"
    )

    def key(task: ShipTask) -> tuple:
        if not ledger_active:
            return (task_rank(task),)
        return (
            task_is_deliberate(task),
            owner_priority(task_owner(task)),
            task_rank(task),
        )

    for task in tasks:
        ship_id = task.ship_id
        current = winners.get(ship_id)
        if current is None:
            winners[ship_id] = task
            order.append(ship_id)
            continue
        if key(task) >= key(current):
            losers.setdefault(ship_id, []).append(current)
            winners[ship_id] = task
        else:
            losers.setdefault(ship_id, []).append(task)
    return [winners[ship_id] for ship_id in order], losers


def _lost_task_alternative(
    loser: ShipTask, winner: ShipTask, *, with_identity: bool = False
) -> dict:
    """Decision-log alternative for a task that lost the per-ship race."""
    waypoint = getattr(loser, "waypoint", None)
    where = f" to ({waypoint[0]}, {waypoint[1]})" if waypoint else ""
    identity = (
        {"task_id": loser.task_id, "owner": loser.owner}
        if with_identity
        and (getattr(loser, "task_id", "") or getattr(loser, "owner", ""))
        else {}
    )
    return {
        "option": (
            f"{getattr(loser, 'role', '') or 'ship'} #{loser.ship_id}: "
            f"mission {getattr(loser, 'mission', 0)} at warp "
            f"{getattr(loser, 'speed', 0)}{where}"
        ),
        "why_not": (
            f"the {TASK_RANK_NAMES[task_rank(winner)]} task (mission "
            f"{getattr(winner, 'mission', 0)} at warp "
            f"{getattr(winner, 'speed', 0)}) has priority and one "
            "ship gets one mission/speed/waypoint per turn"
        ),
        **identity,
    }


def _fuel_transfer_balanced(giver: ShipTask, receiver: ShipTask) -> bool:
    """True when the two absolute 0x0B values move the same amount of fuel.

    PHost nets the giver's decrease and the receiver's increase; an
    unmatched difference is materialized fuel and turns the turn red.
    Unknown tank values (old tasks) are accepted.
    """
    give = getattr(giver, "fuel_give", None)
    take = getattr(receiver, "fuel_target", None)
    if give is None or take is None:
        return False
    giver_fuel = getattr(giver, "fuel", None)
    receiver_fuel = getattr(receiver, "fuel", None)
    if giver_fuel is None or receiver_fuel is None:
        return True
    return (int(giver_fuel) - int(give)) == (int(take) - int(receiver_fuel))


def _paired_giver(by_ship: dict[int, ShipTask], task: ShipTask) -> ShipTask | None:
    """The giving half that matches *task*'s ``fuel_target``, if any."""
    receiver_id = int(getattr(task, "ship_id", 0))
    for other in by_ship.values():
        if other.ship_id == receiver_id or other.fuel_give is None:
            continue
        if int(getattr(other, "target_id", 0)) != receiver_id:
            continue
        if _fuel_transfer_balanced(other, task):
            return other
    return None


def _paired_receiver(
    by_ship: dict[int, ShipTask], task: ShipTask
) -> ShipTask | None:
    """The receiving half that matches *task*'s ``fuel_give``, if any."""
    receiver = by_ship.get(int(getattr(task, "target_id", 0)))
    if receiver is None or receiver.fuel_target is None:
        return None
    return receiver if _fuel_transfer_balanced(task, receiver) else None


def _planet_fuel_order(
    task: ShipTask,
    load: dict[int, int],
    world: World | None,
    race: int,
) -> bool:
    """True when the ``0x0B`` order is a planet transfer, not a pair half.

    A ship may raise or lower its tank at a planet it orbits: the matching
    ``0x19`` planet order is the other half (``fuel_load_tasks`` and the
    expansion loaders always write both).  Such a task can still carry
    ``fuel_give``/``fuel_target`` from an older tanker leg, so it must not be
    dropped as a lone ship-to-ship half.  The value may come from ``load`` or
    from one of the pair fields.  Without the world, ``load_planet`` is
    trusted; with it the planet must exist, be ours and hold enough
    neutronium for the increase.
    """
    planet_id = int(getattr(task, "load_planet", 0) or 0)
    if not planet_id:
        return False
    planet_load = getattr(task, "planet_load", None) or {}
    if PLANET_CARGO_N in planet_load:
        return True
    value = load.get(CMD_FUEL)
    if value is None:
        for field in ("fuel_target", "fuel_give"):
            candidate = getattr(task, field, None)
            if candidate is not None:
                value = int(candidate)
                break
    if value is None:
        return False
    if world is None:
        return True
    planet = world.planet(planet_id)
    if planet is None:
        return False
    owner = int(getattr(planet, "owner", 0))
    player = int(race or getattr(world, "player", 0))
    if owner == 0 or (player and owner != player):
        return False
    current = getattr(task, "fuel", None)
    needed = 0 if current is None else max(0, int(value) - int(current))
    return max(0, int(planet.mined("N"))) >= needed


def task_commands(
    tasks,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
    allies: frozenset[int] = frozenset(),
    ledger: TaskLedger | None = None,
    world: World | None = None,
) -> list[TrnCommand]:
    """Encode ship tasks as standard TRN orders.

    When *decisions* is a list, one :class:`~vgap_bot.decisions.Decision`
    is appended for every order written.  *allies* names teammate races
    (FIX-03): a combat order against one is downgraded before any command
    is written, so no ``primary_enemy``/``intercept`` ever names a teammate.
    At most one task per ship is encoded (FIX-05): the highest-ranked one
    wins and the others only appear as alternatives in the decision log.

    With *ledger* every decision of a task carries the ledger record of its
    ship in ``Decision.task`` (spec 3.6); the commands do not change.
    *world* lets the fuel-pair check verify that a planet load has a real
    neutronium source; without it the explicit ``0x19`` pairing is trusted.
    """
    tasks, overridden = _arbitrate_tasks(tasks, ledger=ledger)
    ledger_active = (
        ledger is not None and getattr(ledger, "mode", "off") == "enforce"
    )
    by_ship = {task.ship_id: task for task in tasks}
    commands: list[TrnCommand] = []
    for task in tasks:
        start = len(decisions) if decisions is not None else 0
        meta = ledger.task_record(task.ship_id) if ledger is not None else {}
        load = dict(getattr(task, "load", None) or {})
        fuel_target = getattr(task, "fuel_target", None)
        fuel_give = getattr(task, "fuel_give", None)
        # A same-race 0x0B transfer is only legal as two balanced absolute
        # values: never emit one half alone (PHost materializes or loses the
        # difference and drops the turn).  This is physical correctness, not
        # a ledger rule, so it applies in off, shadow and enforce alike.
        # A planet load keeps its 0x0B: the 0x19 planet order is its half.
        planet_fuel = _planet_fuel_order(task, load, world, race)
        if (
            fuel_target is not None
            and _paired_giver(by_ship, task) is None
            and not planet_fuel
        ):
            fuel_target = None
            load.pop(CMD_FUEL, None)
        if (
            fuel_give is not None
            and _paired_receiver(by_ship, task) is None
            and not planet_fuel
        ):
            fuel_give = None
            load.pop(CMD_FUEL, None)
        lost_alternatives = [
            _lost_task_alternative(
                loser, task, with_identity=ledger_active
            )
            for loser in overridden.get(task.ship_id, ())
        ]
        enemy = getattr(task, "enemy", 0)
        target_owner = getattr(task, "target_owner", 0)
        friendly_enemy = enemy != 0 and (
            enemy == race or enemy in allies
        )
        friendly_target = target_owner != 0 and (
            target_owner == race or target_owner in allies
        )
        if getattr(task, "mission", 0) in (MISSION_KILL, MISSION_INTERCEPT) and (
            friendly_enemy or friendly_target
        ):
            task = replace(
                task,
                mission=MISSION_EXPLORE,
                target_id=0,
                enemy=0,
                target_owner=0,
                reason=f"{task.reason}; cancel: the target is friendly",
            )
        refs = task_rule_refs(task)
        reason = task.reason or f"task for {task.role} ship #{task.ship_id}"
        assigned_role = getattr(task, "assigned_role", "") or ""
        if assigned_role and "assigned role" not in reason:
            reason = f"{reason} (assigned role: {assigned_role})"
        inputs = {
            "mission": task.mission,
            "warp": task.speed,
            "waypoint": task.waypoint,
        }
        if getattr(task, "fuel", None) is not None:
            inputs["fuel"] = task.fuel
        if assigned_role:
            inputs["assigned_role"] = assigned_role
        task_situation = getattr(task, "situation", None) or {}
        if task_situation:
            inputs["situation"] = dict(task_situation)
        if getattr(task, "fcode", None):
            command = TrnCommand.chars(CMD_FCODE, task.ship_id, task.fcode)
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: friendly code "
                    f"{task.fcode!r}"
                ),
                reason=(
                    f"{reason}; the ship code must match the planet for the "
                    "cargo transfer to be legal"
                ),
                rule_ref=_unique_refs(*refs, "heuristic:beam-transfer-code"),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "keep the ship code",
                        "why_not": "the planet code is needed for the transfer",
                    }
                ],
            )
        unload = getattr(task, "unload", None) or {}
        load_planet = getattr(task, "load_planet", 0)
        if (
            load_planet
            and any(unload.values())
            and not getattr(task, "paired_unload", False)
        ):
            # 0x08 unload (amounts into the transporters, target planet
            # last) -- emitted BEFORE the absolute ship-cargo debits in
            # ``load`` so the host debits exactly what it credits to the
            # planet instead of flagging the difference as materialized
            # (probe B3c: 0x08 alone -> Red Alert, 0x08 + debit -> clean).
            command = TrnCommand.words(
                0x08,
                task.ship_id,
                0,
                int(unload.get("T", 0)),
                int(unload.get("D", 0)),
                int(unload.get("M", 0)),
                int(unload.get("Col", 0)),
                int(unload.get("S", 0)),
                load_planet,
            )
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: unload to planet "
                    f"{load_planet}"
                ),
                reason=(
                    f"{reason}; the 0x08 unload order moves the cargo "
                    "into the transporters and the paired ship-cargo "
                    "orders below debit the ship by the same amounts"
                ),
                rule_ref=_unique_refs(*refs, "heuristic:unload-cargo", "mech:cargo"),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "keep the cargo on board",
                        "why_not": "the target planet needs the colonists/supplies now",
                    }
                ],
            )
        if fuel_target is not None and CMD_FUEL not in load:
            command = TrnCommand.words(
                CMD_FUEL, task.ship_id, max(0, int(fuel_target))
            )
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: fuel "
                    f"0x{CMD_FUEL:02X} = {max(0, int(fuel_target))}"
                ),
                reason=(
                    f"{reason}; this is the receiving half of a same-race "
                    "fuel transfer, balanced by the tanker's matching 0x0B "
                    "decrease in the same turn"
                ),
                rule_ref=_unique_refs(
                    *refs, "heuristic:fuel-transfer", "mech:fuel"
                ),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "keep the current tank",
                        "why_not": "the ship is dry and waits for this fuel",
                    }
                ],
            )
        if (
            fuel_give is not None
            and getattr(task, "fuel_target", None) is None
            and CMD_FUEL not in load
        ):
            command = TrnCommand.words(
                CMD_FUEL, task.ship_id, max(0, int(fuel_give))
            )
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: fuel "
                    f"0x{CMD_FUEL:02X} = {max(0, int(fuel_give))}"
                ),
                reason=(
                    f"{reason}; this is the giving half of a same-race fuel "
                    "transfer: the receiving ship writes the matching 0x0B "
                    "increase, so PHost sees balanced cargo instead of "
                    "materialized fuel (0x09 is refused between own ships)"
                ),
                rule_ref=_unique_refs(
                    *refs, "heuristic:fuel-transfer", "mech:fuel"
                ),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "keep the fuel on the tanker",
                        "why_not": "the dry ship cannot move without it",
                    }
                ],
            )
        for code, value in sorted(load.items()):
            command = TrnCommand.words(code, task.ship_id, value)
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: load 0x{code:02X} "
                    f"= {value}"
                ),
                reason=reason,
                rule_ref=_unique_refs(*refs, "heuristic:cargo-load"),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "leave the cargo on the planet",
                        "why_not": "the colony target needs it more",
                    }
                ],
            )
        for code, value in sorted(getattr(task, "planet_load", {}).items()):
            command = TrnCommand.long(code, task.load_planet, max(0, value))
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: planet "
                    f"{task.load_planet} cargo 0x{code:02X} = "
                    f"{max(0, value)}"
                ),
                reason=(
                    f"{reason}; the planet value is reduced in the same "
                    "turn so PHost does not flag the transfer as materialized"
                ),
                rule_ref=_unique_refs(*refs, "heuristic:cargo-load"),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "keep the planet stock",
                        "why_not": "the ship can only carry what the planet gives",
                    }
                ],
            )
        command = TrnCommand.words(CMD_SPEED, task.ship_id, task.speed)
        commands.append(command)
        _record(
            decisions,
            command,
            turn=turn,
            race=race,
            summary=f"{task.role} #{task.ship_id}: warp {task.speed}",
            reason=reason,
            rule_ref=refs,
            inputs=inputs,
            alternatives=[*speed_alternatives(task), *lost_alternatives],
        )
        if getattr(task, "clear_waypoint", False):
            # Warp 0 would leave the old target in the ship record: write an
            # explicit zero waypoint so the ship really has no destination.
            command = TrnCommand.words(CMD_WAYPOINT, task.ship_id, 0, 0)
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=f"{task.role} #{task.ship_id}: clear waypoint",
                reason=(
                    f"{reason}; the ship stays at warp 0, so the old "
                    "waypoint is cleared instead of being left stale"
                ),
                rule_ref=_unique_refs(*refs, "heuristic:clear-waypoint"),
                inputs={**inputs, "waypoint": None},
                alternatives=[
                    *waypoint_alternatives(task),
                    *lost_alternatives,
                ],
            )
        elif task.waypoint is not None:
            waypoint = getattr(task, "waypoint_delta", None) or task.waypoint
            command = TrnCommand.words(
                CMD_WAYPOINT, task.ship_id, *waypoint
            )
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: waypoint "
                    f"({task.waypoint[0]}, {task.waypoint[1]})"
                ),
                reason=reason,
                rule_ref=refs,
                inputs=inputs,
                alternatives=[*waypoint_alternatives(task), *lost_alternatives],
            )
        command = TrnCommand.words(CMD_MISSION, task.ship_id, task.mission)
        commands.append(command)
        _record(
            decisions,
            command,
            turn=turn,
            race=race,
            summary=f"{task.role} #{task.ship_id}: mission {task.mission}",
            reason=reason,
            rule_ref=refs,
            inputs=inputs,
            alternatives=[*mission_alternatives(task), *lost_alternatives],
        )
        tow = getattr(task, "tow", 0)
        if tow:
            command = TrnCommand.words(CMD_TOW, task.ship_id, tow)
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: tow ship #{tow}"
                ),
                reason=f"mission 7 tows the ship because {reason}",
                rule_ref=_unique_refs(*refs, "heuristic:tanker-tow"),
                inputs={**inputs, "tow": tow},
                alternatives=[
                    {
                        "option": "leave the weak ship on its own",
                        "why_not": "it cannot reach the logistics centre in time",
                    }
                ],
            )
        target_owner = getattr(task, "target_owner", 0)
        if (
            task.enemy
            and task.mission in (MISSION_KILL, MISSION_INTERCEPT)
            and task.target_id
        ):
            command = TrnCommand.words(
                CMD_PRIMARY_ENEMY, task.ship_id, task.enemy
            )
            commands.append(command)
            warning = ""
            if target_owner and task.enemy != target_owner:
                warning = (
                    f"; warning: primary enemy {task.enemy} does not match "
                    f"the owner {target_owner} of target #{task.target_id}"
                )
            extra_inputs = {"primary_enemy": task.enemy}
            if target_owner:
                extra_inputs["target_owner"] = target_owner
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=f"{task.role} #{task.ship_id}: enemy {task.enemy}",
                reason=f"primary enemy set because {reason}{warning}",
                rule_ref=_unique_refs(*refs, "heuristic:primary-enemy"),
                inputs={**inputs, **extra_inputs},
                alternatives=[
                    {
                        "option": "no primary enemy",
                        "why_not": "the target belongs to a hostile race",
                    }
                ],
            )
        if task.mission == MISSION_INTERCEPT and task.target_id:
            command = TrnCommand.words(
                CMD_INTERCEPT, task.ship_id, task.target_id
            )
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"{task.role} #{task.ship_id}: intercept "
                    f"#{task.target_id}"
                ),
                reason=f"intercept the target because {reason}",
                rule_ref=_unique_refs(*refs, "heuristic:intercept"),
                inputs=inputs,
                alternatives=[
                    {
                        "option": "fly to the last known position",
                        "why_not": "intercept follows the moving target",
                    }
                ],
            )
        if meta and decisions is not None:
            # One block per task instead of touching the fifteen _record
            # calls above (spec 3.6): every decision of this task gets the
            # same ledger record.
            for decision in decisions[start:]:
                decision.task = dict(meta)
    return commands


def build_commands(
    builds,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
) -> list[TrnCommand]:
    """Encode starbase builds (parts, hull order and the cargo to pay)."""
    commands: list[TrnCommand] = []
    for build in builds:
        reason = build.reason or "starbase production"
        inputs = {
            "hull": build.hull,
            "role": build.role,
            "credits": build.cost.credits,
            "engine": build.engine,
            "beam": build.beam,
            "beam_count": build.beam_count,
            "torp": build.torp,
            "torp_count": build.torp_count,
            "hull_slot": build.hull_slot,
        }
        if build.inputs:
            inputs.update(build.inputs)
        if build.constraints:
            inputs["constraints"] = list(build.constraints)
        alternatives = list(build.alternatives)
        parts = (
            (CMD_BASE_ENGINES, build.estore, "engines"),
            (CMD_BASE_HULLS, build.hstore, "hulls"),
            (CMD_BASE_BEAMS, build.bstore, "beams"),
            (CMD_BASE_TORPS, build.tstore, "torpedoes"),
        )
        for code, store, name in parts:
            if not store:
                continue
            command = TrnCommand.words(code, build.base_id, *store)
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=f"base {build.base_id}: store {name}",
                reason=f"store the parts for {reason}",
                rule_ref=["expert:E2", "heuristic:component-store"],
                inputs=inputs,
            )
        if not getattr(build, "order_hull", True):
            # Parts-only order: the hull is not in storage yet, so a build
            # order would be rejected as materialized.
            for code, value in sorted(build.cargo.items()):
                command = TrnCommand.long(code, build.planet_id, max(0, value))
                commands.append(command)
                _record(
                    decisions,
                    command,
                    turn=turn,
                    race=race,
                    summary=(
                        f"planet {build.planet_id}: pay 0x{code:02X} = "
                        f"{max(0, value)}"
                    ),
                    reason=(
                        "reduce the stored cargo so PHost can charge the "
                        "stored alchemy parts"
                    ),
                    rule_ref=["mech:build-cost", "heuristic:alchemy-imperative"],
                    inputs=inputs,
                )
            continue
        command = TrnCommand.words(
            CMD_BASE_BUILD,
            build.base_id,
            build.hull_slot or build.hull,
            build.engine,
            build.beam,
            build.beam_count,
            build.torp,
            build.torp_count,
            0,
        )
        commands.append(command)
        build_refs = getattr(build, "rule_refs", None) or [
            "expert:E2",
            "heuristic:hull-score",
        ]
        _record(
            decisions,
            command,
            turn=turn,
            race=race,
            summary=(
                f"base {build.base_id}: build hull {build.hull} "
                f"({build.role})"
            ),
            reason=reason,
            rule_ref=_unique_refs(*build_refs),
            inputs=inputs,
            alternatives=alternatives or None,
            confidence=0.6,
        )
        for code, value in sorted(build.cargo.items()):
            command = TrnCommand.long(code, build.planet_id, max(0, value))
            commands.append(command)
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=(
                    f"planet {build.planet_id}: pay 0x{code:02X} = "
                    f"{max(0, value)}"
                ),
                reason=(
                    "reduce the stored cargo so PHost can charge the "
                    "ordered starbase build"
                ),
                rule_ref=["mech:build-cost", "heuristic:pay-builds"],
                inputs=inputs,
            )
    return commands


def refuel_commands(
    base_ids,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
) -> list[TrnCommand]:
    """Starbase mission 1: refuel every friendly ship in orbit."""
    commands: list[TrnCommand] = []
    for base_id in base_ids:
        command = TrnCommand.words(
            CMD_BASE_MISSION, base_id, BASE_MISSION_REFUEL
        )
        commands.append(command)
        _record(
            decisions,
            command,
            turn=turn,
            race=race,
            summary=f"base {base_id}: refuel ships in orbit",
            reason=(
                "ships must leave with a full tank; an empty tank means no "
                "movement or a stranded ship"
            ),
            rule_ref=["expert:E1", "mech:fuel", "bot:romulus#fuelCheck"],
            inputs={"base": base_id},
            confidence=0.8,
        )
    return commands


def unload_freighter_commands(
    base_ids,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
) -> list[TrnCommand]:
    """Starbase mission 4: unload every friendly ship in orbit.

    This is the default base mission: incoming freighters feed the planet
    instead of keeping their cargo in orbit.  A shipyard build is a
    separate order (``0x35``), so this mission does not cancel it.
    """
    commands: list[TrnCommand] = []
    for base_id in base_ids:
        command = TrnCommand.words(
            CMD_BASE_MISSION, base_id, BASE_MISSION_UNLOAD_FREIGHTERS
        )
        commands.append(command)
        _record(
            decisions,
            command,
            turn=turn,
            race=race,
            summary=f"base {base_id}: unload freighters",
            reason=(
                "the default base mission unloads arriving freighters, so "
                "their cargo feeds the planet instead of sitting in orbit"
            ),
            rule_ref=["heuristic:unload-freighters", "mech:cargo"],
            inputs={"base": base_id},
            confidence=0.6,
        )
    return commands


#: Starbase shipyard order: the ship to work on (0x32) and the action (0x33).
CMD_SHIPYARD_SHIP = 0x32
CMD_SHIPYARD_ACTION = 0x33
#: ``workonshipAction`` values of the base record: 1 = fix, 2 = scrap.
SHIPYARD_ACTION_FIX = 1
SHIPYARD_ACTION_SCRAP = 2


@dataclass(frozen=True)
class RecycleOrder:
    """One starbase order scrapping an obsolete ship to free a fleet slot."""

    base_id: int
    planet_id: int
    ship_id: int
    reason: str = ""
    hull: int = 0
    fuel: int = 0
    parked: int = 0

    def to_dict(self) -> dict:
        return {
            "base_id": self.base_id,
            "planet_id": self.planet_id,
            "ship_id": self.ship_id,
            "hull": self.hull,
            "fuel": self.fuel,
            "parked": self.parked,
            "reason": self.reason,
        }


def recycle_commands(
    orders,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
) -> list[TrnCommand]:
    """Shipyard orders: identify the hull (0x32) and scrap it (0x33).

    PHost processes the shipyard order in ``BaseMissions_1`` before
    movement: the ship must be in orbit of its own starbase.  Recycling
    returns the hull's minerals to the base (``RecycleRate``) and unloads
    crew cargo to the planet, so the slot becomes usable again.
    """
    commands: list[TrnCommand] = []
    for order in orders:
        ship_command = TrnCommand.words(
            CMD_SHIPYARD_SHIP, order.base_id, order.ship_id
        )
        action_command = TrnCommand.words(
            CMD_SHIPYARD_ACTION, order.base_id, SHIPYARD_ACTION_SCRAP
        )
        commands.extend((ship_command, action_command))
        for command, summary in (
            (ship_command, f"base {order.base_id}: work on ship #{order.ship_id}"),
            (
                action_command,
                f"base {order.base_id}: recycle ship #{order.ship_id}",
            ),
        ):
            _record(
                decisions,
                command,
                turn=turn,
                race=race,
                summary=summary,
                reason=order.reason,
                rule_ref=["mech:base-mission", "heuristic:fleet-cap"],
                inputs={
                    "base": order.base_id,
                    "ship": order.ship_id,
                    "planet": order.planet_id,
                },
                alternatives=[
                    {
                        "option": "keep the ship",
                        "why_not": "the fleet is at its limit and the hull cannot move",
                    }
                ],
                confidence=0.6,
            )
    return commands


def military_commands(
    plan: "MilitaryPlan",
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
    tasks=None,
) -> list[TrnCommand]:
    """All TRN orders of a military plan (optionally with decisions).

    *tasks* overrides ``plan.tasks`` when the caller already arbitrated the
    fleet orders against the economy (FIX-05).
    """
    return (
        unload_freighter_commands(
            plan.unload_bases, decisions=decisions, turn=turn, race=race
        )
        + build_commands(
            plan.builds, decisions=decisions, turn=turn, race=race
        )
        + recycle_commands(
            plan.recycles, decisions=decisions, turn=turn, race=race
        )
        + task_commands(
            plan.tasks if tasks is None else tasks,
            decisions=decisions,
            turn=turn,
            race=race,
            allies=plan.allies,
            ledger=plan.ledger,
        )
    )


# ---------------------------------------------------------------------------
# Full plan
# ---------------------------------------------------------------------------
@dataclass
class MilitarySettings:
    """Knobs of the military planner.

    ``doctrine`` and ``role_bias`` are filled by a strategy profile
    (:mod:`vgap_bot.strategy`): the doctrine reorders campaigns and the
    role bias adds the fleet roles the race wants to the counter mix.
    """

    enabled: bool = True
    max_builds: int = 1
    max_tasks: int = 20
    build_ships: bool = True
    #: Let every owned base build while ship slots remain (expert rule E2).
    build_all_bases: bool = True
    doctrine: str = ""
    role_bias: dict[str, int] = field(default_factory=dict)
    #: Races on our team besides our own seat (FIX-03).  Empty in a
    #: single-player game, so nothing changes without ``--allies``.
    allies: frozenset[int] = frozenset()
    #: Consecutive turns a ship may wait for fuel before the planner
    #: escalates to another source or a non-refuel mission (FIX-01).
    fuel_wait_limit: int = FUEL_WAIT_LIMIT
    #: Ships that may wait for fuel at one planet (FIX-01).
    fuel_queue_limit: int = FUEL_QUEUE_LIMIT
    #: Race state file with the per-ship fuel wait counters.
    fuel_state_name: str = ".mp_player-fuel-wait.json"
    #: Race state file with the per-ship combat target/primary enemy
    #: (FIX-04 hysteresis: the enemy does not churn every turn).
    primary_enemy_state_name: str = ".mp_player-primary-enemy.json"
    #: Turns a role is held before it may change again (FIX-09).
    role_hold_turns: int = ROLE_HOLD_TURNS
    #: A<->B alternations before the specialised role is fixed (FIX-09).
    role_flip_limit: int = ROLE_FLIP_LIMIT
    #: Race state file with the per-ship role history.
    role_state_name: str = ".mp_player-roles.json"
    #: Race state file with the fixed role/goal contract per ship (L1:
    #: a planner may only task a ship whose contract allows the task).
    contract_state_name: str = ".mp_player-contracts.json"
    #: Race state file with the per-ship scout target and the planets a
    #: scout already scanned (FIX-10: no target ping-pong).
    scout_state_name: str = ".mp_player-scouts.json"
    #: Race state file with the last waypoints and the temporary bans that
    #: stop two planners from moving one ship A-B-A-B (FIX-13).
    waypoint_state_name: str = ".mp_player-waypoints.json"
    #: Race state file with the fallback task per ship and how long it has
    #: been repeated (the parking rotation timeout).
    parking_state_name: str = ".mp_player-parking.json"
    #: TaskLedger rollout (spec 5): ``off`` keeps the old planner untouched,
    #: ``shadow`` writes the ledger and ``Decision.task`` but keeps every
    #: task/command, ``enforce`` lets the ledger reconcile the final list.
    #: ``VGAP_INTENT_MODE`` overrides it for arena runs.
    intent_mode: str = "off"
    #: Race state file of the TaskLedger (spec 2.3); the race number is
    #: appended by :func:`race_state_path`.
    intent_state_name: str = ".mp_player-intents.json"
    #: Deadline (turns) given to a hold/blocked intent by the ledger.
    intent_hold_grace: int = 3
    #: Deadline (turns) given to a split tanker/tow pair.
    intent_pair_grace: int = 2
    #: Hull-name preference from playbook policy (``fleet.preferred_warship``),
    #: e.g. ``"diplomacy"`` or ``"missouri"``.  Matched case-insensitively as
    #: a substring of ``HullSpec.name``; a hull the race cannot build simply
    #: has no effect.  Empty keeps the classic hull scoring.
    preferred_warship: str = ""



@dataclass
class MilitaryPlan:
    """Everything the military planner decided for one turn."""

    roles: list[ShipRole] = field(default_factory=list)
    threats: list[Threat] = field(default_factory=list)
    balance: ForceBalance = field(default_factory=ForceBalance)
    composition: FleetComposition = field(default_factory=FleetComposition)
    campaigns: list[Campaign] = field(default_factory=list)
    tasks: list[ShipTask] = field(default_factory=list)
    builds: list[HullBuild] = field(default_factory=list)
    #: Starbase shipyard orders that scrap obsolete hulls at the fleet cap.
    recycles: list["RecycleOrder"] = field(default_factory=list)
    refuel_bases: list[int] = field(default_factory=list)
    #: Bases that keep the default mission 4 (unload freighters) this turn.
    unload_bases: list[int] = field(default_factory=list)
    expansion: "expansion_rules.ExpansionPlan" = field(
        default_factory=expansion_rules.ExpansionPlan
    )
    #: Global situation assessment for the turn (FIX-106).  The factory is
    #: a lambda because the dataclass is defined further down the module.
    situation: SituationAssessment = field(
        default_factory=lambda: SituationAssessment()
    )
    #: One assigned role per owned ship id (FIX-106).
    assignments: dict[int, RoleAssignment] = field(default_factory=dict)
    #: Teammate races this plan was built with (FIX-03).
    allies: frozenset[int] = frozenset()
    #: Per-ship intent ledger of this turn (None when ``intent_mode`` is
    #: ``off``).  Saved by the caller after the commands are final.
    ledger: TaskLedger | None = None
    #: Tasks dropped this turn because the ship contract forbids them (L1).
    contract_violations: list[dict] = field(default_factory=list)


    @property
    def enemy_race(self) -> int:
        return self.composition.enemy_race


# ---------------------------------------------------------------------------
# Race-specific and expansion tasks
# ---------------------------------------------------------------------------
def _hiss_planet_at(world: World, ship) -> int | None:
    """Id of the planet a hissing ship orbits, if the position is known."""
    return world.any_planet_at((ship.xShip, ship.yShip))


def _surplus_hissers(
    world: World,
    movable: dict[int, list[int]],
    settings: EconomySettings,
    limit: int,
) -> list[int]:
    """Ship ids whose Hissssss no longer adds income to their planet.

    A planet stops needing hissers once one more of them would not raise its
    tax income any more (income at ``MaxPlanetaryIncome``, or happiness
    already 100).  Only the ships above that useful count are returned, so a
    planet that still profits from its hissers keeps them (expert rule E9).
    """
    surplus: list[int] = []
    for planet_id, ship_ids in movable.items():
        planet = world.planet(planet_id)
        if planet is None or not planet.is_owned or not ship_ids:
            continue
        current = hisser_count(world, planet)
        capacity = hisser_capacity(
            planet,
            0,
            settings,
            limit=limit,
            max_extra=max(1, current),
        )
        extra = min(len(ship_ids), max(0, current - capacity))
        if extra <= 0:
            continue
        # Prefer keeping the ships with the most fuel where they are: the
        # ones that move need fuel for the trip.
        ordered = sorted(
            ship_ids,
            key=lambda ship_id: (
                world.ships[ship_id].ship.eleN,
                ship_id,
            ),
        )
        surplus.extend(ordered[:extra])
    return surplus


def _hiss_relocation_targets(
    world: World,
    settings: EconomySettings,
    limit: int,
) -> list[tuple[int, WorldPlanet, tuple[int, int]]]:
    """Owned planets that can still profit from another hisser.

    Returns ``(capacity, planet, position)`` ranked by the income the next
    hisser would add, then by planet id.  Planets without known coordinates
    cannot be navigated to and are skipped.
    """
    targets: list[tuple[int, WorldPlanet, tuple[int, int]]] = []
    for planet in world.owned_planets:
        position = planet.position or world.map.planet_position(planet.id)
        if position is None:
            continue
        current = hisser_count(world, planet)
        capacity = hisser_capacity(
            planet, current, settings, limit=limit, max_extra=5
        )
        if capacity > 0:
            targets.append((capacity, planet, position))
    targets.sort(
        key=lambda item: (
            -hisser_gain(
                item[1], hisser_count(world, item[1]), settings, limit=limit
            ),
            item[1].id,
        )
    )
    return targets


def hisss_tasks(
    world: World,
    roles,
    tasks,
    *,
    exempt: set[int] | None = None,
    limit: int | None = None,
    settings: EconomySettings | None = None,
    assignments: dict[int, RoleAssignment] | None = None,
) -> list[ShipTask]:
    """Lizard warships at a planet that must get mission 9 (Hissssss).

    Attack and intercept tasks keep precedence; everything else (explore,
    defend, patrol) is replaced by the racial mission.  This is the Lizards'
    main economic boost (expert rule E3).

    Hisss needs at least one kt of fuel, so an empty tank never gets mission
    9: a ship at its own fuelled planet is told to gather fuel (mission 11)
    first and gets Hisss on the next turn, when the tank is no longer empty.

    Hissers beyond what a planet can turn into income (its taxes already hit
    ``MaxPlanetaryIncome`` or happiness is 100) are sent to the nearest
    planet that still has a profitable deficit, with mission 9 and a
    waypoint (expert rule E9).  Hissers a planet still needs are never
    pulled away.  A support hull (terraformer/refinery/alchemy) never hisses:
    its HULLFUNC job is worth more.  At most :data:`HISS_MAX_PER_TARGET`
    hissers are moved to one planet, and a moved ship must arrive with
    :data:`HISS_MIN_ARRIVAL_FUEL` kt left, otherwise mission 9 does nothing.
    *limit* is the game's ``MaxPlanetaryIncome``; it is read from the game's
    ``pconfig.src`` when not given.
    """
    if own_race(world) != 2:
        return []
    roles = list(roles)
    exempt = set(exempt or ())
    settings = settings or EconomySettings()
    if limit is None:
        limit = world_income_limit(world)
    higher = {
        task.ship_id
        for task in tasks
        if task.mission in (MISSION_KILL, MISSION_INTERCEPT)
    }
    roles_by_id = {role.ship_id: role for role in roles}
    movable: dict[int, list[int]] = {}
    fuelled: list[int] = []
    result: list[ShipTask] = []
    # Income slots still free per planet this turn, and the hissers
    # already assigned there (the gain in the reason is the next one's).
    slots: dict[int, int] = {}
    assigned_here: dict[int, int] = {}
    base_count: dict[int, int] = {}
    capacity_total: dict[int, int] = {}

    assignments = assignments or {}
    for role in roles:
        if not role.warship or role.ship_id in exempt:
            continue
        if _is_support_role(role):
            # A terraformer/refinery/alchemy hull has a HULLFUNC job: Hiss
            # would park the only ship that can do it at a planet forever.
            continue
        # FIX-106: only an interceptor/attacker assignment beats Hissssss
        # (it has a real combat task coming); a defender assignment with
        # no campaign task still hisses, as before -- Hisss outranks the
        # idle scout/defend pass, and an actual intercept/attack task
        # (``higher`` above) keeps precedence over it.
        assignment = assignments.get(role.ship_id)
        if assignment is not None and assignment.role in (
            "interceptor",
            "attacker",
        ):
            continue
        ship = world.ships[role.ship_id].ship
        if ship.ID in higher:
            continue
        planet_id = _hiss_planet_at(world, ship)
        if planet_id is None:
            continue
        if ship.eleN < 1:
            source = _fuel_source_here(world, ship)
            if source is None:
                continue
            result.append(
                ShipTask(
                    ship_id=role.ship_id,
                    role=role.role,
                    mission=MISSION_GATHER_FUEL,
                    waypoint=None,
                    target_id=0,
                    enemy=0,
                    speed=0,
                    reason=f"load fuel at {source.id} before Hissssss",
                )
            )
            continue
        planet = world.planet(planet_id)
        if planet_id not in slots:
            current = hisser_count(world, planet) if planet else 0
            base_count[planet_id] = current
            capacity = (
                hisser_capacity(
                    planet, current, settings, limit=limit, max_extra=5
                )
                if planet is not None
                else 0
            )
            # One hisser is the racial default even on a world with no
            # taxable population (nothing to saturate); a world that already
            # has hissers only gets more while its income still grows.
            slots[planet_id] = capacity if current > 0 else max(1, capacity)
            capacity_total[planet_id] = slots[planet_id]
            assigned_here[planet_id] = 0
        if ship.mission == MISSION_SPECIAL:
            # Already hissing: keep the ship, but it is a surplus candidate
            # when the planet no longer gains from it.
            fuelled.append(role.ship_id)
            movable.setdefault(planet_id, []).append(role.ship_id)
            assigned_here[planet_id] = assigned_here.get(planet_id, 0) + 1
            continue
        if slots[planet_id] <= 0:
            # The planet's income is saturated: mission 9 here would only
            # consume fuel.  Leave the ship to the other planners.
            continue
        slots[planet_id] -= 1
        assigned_here[planet_id] = assigned_here.get(planet_id, 0) + 1
        fuelled.append(role.ship_id)

    surplus = set(_surplus_hissers(world, movable, settings, limit))
    targets = _hiss_relocation_targets(world, settings, limit)
    remaining = {planet.id: capacity for capacity, planet, _ in targets}
    positions = {planet.id: position for _, planet, position in targets}
    used_targets: dict[int, int] = {}
    relocated: dict[int, ShipTask] = {}

    for ship_id in sorted(surplus):
        ship = world.ships[ship_id].ship
        candidates = [
            planet_id
            for planet_id, capacity in remaining.items()
            if capacity > 0 and used_targets.get(planet_id, 0) == 0
        ]
        if not candidates:
            candidates = [
                planet_id
                for planet_id, capacity in remaining.items()
                if capacity > 0
                and used_targets.get(planet_id, 0) < HISS_MAX_PER_TARGET
            ]
        if not candidates:
            continue
        origin = (ship.xShip, ship.yShip)
        target_id = min(
            candidates,
            key=lambda planet_id: (
                world.map.distance(origin, positions[planet_id]),
                planet_id,
            ),
        )
        position = positions[target_id]
        distance = world.map.distance(origin, position)
        speed = _travel_warp(ship, distance, urgent=False)
        if (
            speed <= 0
            or fuel_usage(ship, distance, speed) + HISS_MIN_ARRIVAL_FUEL
            > ship.eleN
        ):
            # Cannot arrive with fuel left to hiss: keep the ship home.
            continue
        remaining[target_id] -= 1
        used_targets[target_id] = used_targets.get(target_id, 0) + 1
        role = roles_by_id.get(ship_id)
        target = world.planet(target_id)
        gain = (
            hisser_gain(
                target,
                hisser_count(world, target),
                settings,
                limit=limit,
            )
            if target is not None
            else 0
        )
        relocated[ship_id] = ShipTask(
            ship_id=ship_id,
            role=role.role if role is not None else "escort",
            mission=MISSION_SPECIAL,
            waypoint=position,
            target_id=target_id,
            enemy=0,
            speed=speed,
            reason=(
                f"surplus Hissssss: planet #{target_id} still gains "
                f"+{gain} credits/turn (at most "
                f"{HISS_MAX_PER_TARGET} moved there)"
            ),
            rule_refs=("expert:E8", "expert:E9"),
        )

    for ship_id in fuelled:
        if ship_id in relocated:
            result.append(relocated[ship_id])
            continue
        role = roles_by_id.get(ship_id)
        ship = world.ships[ship_id].ship
        planet_id = _hiss_planet_at(world, ship) or 0
        planet = world.planet(planet_id)
        count = base_count.get(planet_id, 0) + max(
            0, assigned_here.get(planet_id, 1) - 1
        )
        gain = (
            hisser_gain(planet, count, settings, limit=limit)
            if planet is not None
            else 0
        )
        result.append(
            ShipTask(
                ship_id=ship_id,
                role=role.role if role is not None else "escort",
                mission=MISSION_SPECIAL,
                waypoint=None,
                target_id=0,
                enemy=0,
                speed=0,
                reason=(
                    f"Lizard Hissssss at planet #{planet_id}: "
                    f"+{gain} credits/turn, capacity "
                    f"{capacity_total.get(planet_id, 0)}"
                ),
                rule_refs=("expert:E6",),
            )
        )
    return result


def _waypoint_planet(world: World, ship: Ship):
    """(planet_id, position) of the ship's current waypoint planet, if any.

    The RST stores the waypoint as a delta; resolving it against the client
    map gives the target a freighter was launched toward last turn.  This
    is what keeps a loaded coloniser on course after the target planet
    drops out of the RST (a scanned world is only listed while a ship
    orbits it).
    """
    if not ship.xWay and not ship.yWay:
        return None
    dest = (ship.xShip + ship.xWay, ship.yShip + ship.yWay)
    pid = world.any_planet_at(dest)
    if pid is None:
        return None
    planet = world.planet(pid)
    if planet is not None and planet.owner not in (0, world.player):
        return None  # somebody else's world: never deliver colonists there
    return pid, dest


def _arrival_unload_task(world: World, role: ShipRole, ship: Ship, pid: int):
    """Unload task for a ship already in orbit of its delivery planet.

    On a planet that is not ours yet, colonists and supplies move with the
    0x08 unload order plus the paired absolute ship-cargo debits (probe
    B3c).  On our own planet the same-race transfer is a client-side
    operation: the ship-cargo debit and the merged planet-cargo order move
    exactly the unloaded amount, while a 0x08 would credit the planet a
    second time and turn the TRN red.  Credits move with the paired
    planet-cargo order on our own worlds.  The ship itself survives --
    mission 6 would scrap it (PHost ``Colonizing`` formula).
    """
    planet = world.planet(pid)
    owned = planet is not None and planet.owner == world.player
    unload: dict[str, int] = {}
    load: dict[int, int] = {}
    if ship.col > 0:
        unload["Col"] = ship.col
        load[expansion_rules.SHIP_CARGO_COLONISTS] = 0
    if ship.eleS > 0:
        unload["S"] = ship.eleS
        load[expansion_rules.SHIP_CARGO_SUPPLIES] = 0
    planet_load: dict[int, int] = {}
    if planet is not None and planet.owner == world.player and ship.cash:
        load[expansion_rules.SHIP_CARGO_CREDITS] = 0
        planet_load[PLANET_CARGO_CREDITS] = planet.credits + ship.cash
    fcode = None
    if planet is not None and ship.fcode != planet.planet.fcode:
        fcode = planet.planet.fcode
    return ShipTask(
        ship_id=ship.ID,
        role=role.role,
        mission=MISSION_EXPLORE,
        waypoint=None,
        target_id=pid,
        enemy=0,
        speed=0,
        reason=f"unload colonists/supplies at planet #{pid}",
        load=load,
        planet_load=planet_load,
        load_planet=pid,
        fcode=fcode,
        unload=unload,
        paired_unload=owned,
        rule_refs=("expert:E7", "heuristic:colony-target"),
    )


def colony_tasks(
    world: World,
    economy: EconomyPlan | None,
    *,
    max_tasks: int = 20,
    assignments: dict[int, RoleAssignment] | None = None,
    reserved: set[int] | frozenset[int] = frozenset(),
    unload_planets: set[int] | frozenset[int] = frozenset(),
) -> list[ShipTask]:
    """Send ships carrying colonists to their colony target, then unload.

    A loaded colony ship is more valuable as a coloniser than as a freighter
    unloaded at home.  The target is, in order: an owned colony of
    *unload_planets* the ship already orbits (its cargo belongs there), the
    planet the ship is already flying to (its RST waypoint -- a scanned
    planet drops out of the RST once the scout leaves, so without this the
    freighter was retasked every turn and never arrived, FIX-107), then the
    economy ranking.  Travel uses mission 1 (explore) with a waypoint;
    mission 6 would disassemble the ship on arrival.  On arrival the cargo
    is unloaded with the 0x08 order plus paired ship debits.

    *reserved* ships belong to another planner (the first wave) and are
    left alone, so its drop-one cycle is not replaced by a full unload.
    """
    positioned: list[tuple[int, tuple[int, int]]] = []
    if economy is not None:
        for target in economy.colony_targets:
            planet = world.planet(target.planet_id)
            if planet is None:
                continue
            position = planet.position or world.map.planet_position(planet.id)
            if position is not None:
                positioned.append((target.planet_id, position))

    taken: set[int] = set()
    tasks: list[ShipTask] = []
    for role in classify_fleet(ship.ship for ship in world.owned_ships):
        ship = world.ships[role.ship_id].ship
        if ship.ID in reserved:
            continue
        if len(tasks) >= max_tasks:
            break
        if ship.col <= 0 and ship.eleS <= 0:
            continue
        # Supplies-only ships keep their logistics/economy handling; only
        # colonist carriers (and a ship already flying to a planet with a
        # mixed load) are colonisers here.
        if ship.col <= 0:
            continue
        if ship.mission in (MISSION_TOW, MISSION_SPECIAL, MISSION_CLOAK):
            continue
        # FIX-106: a reserved support/combat/refuel hull keeps its role
        # even while carrying colonists; colonizers and logistics do not.
        # Exception: a refuel-assigned carrier already in orbit of its
        # delivery planet unloads first (FIX-107 arrival on fumes).
        if assignments is not None:
            assignment = assignments.get(ship.ID)
            if assignment is not None and assignment.role not in (
                "colonizer",
                "logistics",
            ):
                arrived_refuel = (
                    assignment.role == "refuel"
                    and world.any_planet_at(
                        (ship.xShip, ship.yShip)
                    )
                    is not None
                )
                if not arrived_refuel:
                    continue
        origin = (ship.xShip, ship.yShip)
        here = world.own_planet_at(origin)
        if (
            here is not None
            and here.id in unload_planets
            and (ship.col > 0 or ship.eleS > 0)
        ):
            # Never carry cargo away from the colony it was sent to: the RST
            # waypoint is cleared on arrival, so without this the returning
            # wave-2 freighter was retasked to an unowned world instead of
            # unloading at the colony it just reached.
            tasks.append(_arrival_unload_task(world, role, ship, here.id))
            taken.add(here.id)
            continue
        found = _waypoint_planet(world, ship)
        if found is not None:
            pid, position = found
        else:
            choices = [
                (world.map.distance(origin, position), pid, position)
                for pid, position in positioned
                if pid not in taken
            ]
            if not choices:
                continue
            choices.sort()
            _, pid, position = choices[0]
        distance = world.map.distance(origin, position)
        if distance <= 1:
            tasks.append(_arrival_unload_task(world, role, ship, pid))
            taken.add(pid)
            continue
        speed = _travel_warp(ship, distance, urgent=False)
        if speed == 0:
            source = _fuel_source_here(world, ship)
            if source is not None:
                tasks.append(
                    ShipTask(
                        ship_id=ship.ID,
                        role=role.role,
                        mission=MISSION_GATHER_FUEL,
                        waypoint=None,
                        target_id=0,
                        enemy=0,
                        speed=0,
                        reason=f"gather fuel at {source.id} before colonising",
                    )
                )
            continue
        taken.add(pid)
        tasks.append(
            ShipTask(
                ship_id=ship.ID,
                role=role.role,
                mission=MISSION_EXPLORE,
                waypoint=position,
                target_id=pid,
                enemy=0,
                speed=speed,
                reason=f"colonise planet #{pid} (cargo transfer on arrival)",
                rule_refs=("expert:E7", "heuristic:colony-target"),
            )
        )
    return tasks


def _known_planet_position(
    world: World, planet: WorldPlanet
) -> tuple[int, int] | None:
    return planet.position or world.map.planet_position(planet.id)


def _nearest_own_planet(
    world: World, position: tuple[int, int]
) -> tuple[float, WorldPlanet, tuple[int, int]] | None:
    """Nearest own planet with a known position."""
    best: tuple[float, WorldPlanet, tuple[int, int]] | None = None
    for planet in world.owned_planets:
        known = _known_planet_position(world, planet)
        if known is None:
            continue
        distance = world.map.distance(position, known)
        if best is None or distance < best[0]:
            best = (distance, planet, known)
    return best


def _scout_destination(
    world: World,
    position: tuple[int, int],
    exclude: set[int] | frozenset[int] = frozenset(),
) -> tuple[float, int, tuple[int, int]] | None:
    """Nearest map planet this player has no RST entry for, if any.

    *exclude* drops planet ids a scout has already visited (FIX-10); the
    default keeps the old two-argument behaviour for callers without a
    scout book.
    """
    best: tuple[float, int, tuple[int, int]] | None = None
    for planet_id, known in world.map.planet_positions.items():
        if planet_id in world.planets or planet_id in exclude:
            continue
        distance = world.map.distance(position, known)
        if best is None or distance < best[0]:
            best = (distance, planet_id, known)
    return best


def _sticky_scout_destination(
    world: World,
    ship,
    position: tuple[int, int],
    book: "ScoutBook | None",
    warp_for,
) -> tuple[float, int, tuple[int, int]] | None:
    """Destination of one scout, remembered across turns (FIX-10).

    Without a *book* this is exactly :func:`_scout_destination`.  With one,
    the target chosen earlier is kept while it is still unknown, not
    arrived at and reachable on the fuel on board; a planet the ship has
    scanned is marked visited and never chosen again; and a ship that
    returns to a position it already left (A -> B -> A) is forced onto a
    different target instead of ping-ponging forever.  *warp_for* maps a
    target position to the warp the ship can pay for (0 = cannot move).
    """
    if book is None:
        return _scout_destination(world, position)
    book.notes.pop(ship.ID, None)
    record = book.entries.get(ship.ID)
    avoid: set[int] = set()
    if record is not None:
        target = record.target_id
        known = world.map.planet_positions.get(target)
        if target <= 0 or target in world.planets:
            # The RST now has an entry: the planet was scanned.
            book.note_scan(ship.ID, target)
            book.notes[ship.ID] = (
                f"planet #{target} scanned: marked visited"
            )
            record = None
        elif known is None:
            # The planet vanished from the map data: nothing to chase.
            book.forget(ship.ID)
            record = None
        elif position == known:
            # Arrived: the scan happens this turn, never pick it again.
            book.note_scan(ship.ID, target)
            book.notes[ship.ID] = (
                f"planet #{target} reached: marked visited"
            )
            record = None
        elif book.cycles(record, position):
            # A -> B -> A: the held target makes the ship oscillate.
            avoid.add(target)
            book.forget(ship.ID)
            book.notes[ship.ID] = (
                f"2-position ping-pong on planet #{target}: "
                "forced another target"
            )
            record = None
        else:
            record.turns += 1
            book.remember_position(record, position)
            if record.turns > SCOUT_HOLD_LIMIT:
                avoid.add(target)
                book.forget(ship.ID)
                book.notes[ship.ID] = (
                    f"planet #{target} still unreachable after "
                    f"{record.turns} turns: forced another target"
                )
                record = None
            elif warp_for(known) <= 0:
                # Out of fuel for this leg: keep the memory for a later
                # turn, but let the idle pass do something useful now.
                book.notes[ship.ID] = (
                    f"planet #{target} out of fuel range on this leg: "
                    "memory kept for a later turn"
                )
                return None
            else:
                distance = world.map.distance(position, known)
                book.notes[ship.ID] = (
                    f"held since turn {record.since}, "
                    f"{record.turns} turns on target"
                )
                return (distance, target, known)
    destination = _scout_destination(
        world, position, exclude=book.visited | avoid
    )
    if destination is not None:
        book.remember(
            ship.ID,
            destination[1],
            destination[2],
            position,
            world.turn,
        )
    return destination


# ---------------------------------------------------------------------------
# First wave: tiny scout-colonizers (early strategy)
# ---------------------------------------------------------------------------
def _wave_home(world: World) -> WorldPlanet | None:
    """Hub the first wave starts from: the best owned planet with a base."""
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


def _first_wave_hull(ship: Ship) -> bool:
    """True for a very small, cheap hull that can carry colonists.

    Support/terraformer/alchemy/refinery hulls are never first-wave scouts,
    even if small (e.g. Bohemian/Eros).  Transport-class hulls are excluded so
    large freighters are not counted as first-wave scouts.
    """
    spec = HULLS.get(ship.hull)
    if spec is None:
        return False
    if spec.cargo <= 0:
        return False
    if spec.mass > expansion_rules.LIGHT_SCOUT_MASS:
        return False
    race = ship.pNum
    if is_support_hull(ship.hull, race) or is_terraformer(ship.hull, race):
        return False
    if classify_hull(ship.hull) == "transport":
        return False
    return True


def _unoccupied_planet_targets(
    world: World, exclude: set[int] | frozenset[int] = frozenset()
) -> list[tuple[int, tuple[int, int]]]:
    """(planet id, position) of every known-position planet nobody owns.

    A planet without an RST entry is treated as unoccupied: the first wave
    is the cheap version that flies out and finds out, not the one that
    waits for a scan.
    """
    targets: list[tuple[int, tuple[int, int]]] = []
    for planet_id, position in sorted(
        expansion_rules.known_planet_positions(world).items()
    ):
        if planet_id in exclude:
            continue
        planet = world.planet(planet_id)
        if planet is not None and planet.owner != 0:
            continue
        targets.append((planet_id, position))
    return targets


def first_wave_size(world: World) -> int:
    """Ships of the first wave: 4-6, one per colonisation sector.

    The wave needs at least :data:`FIRST_WAVE_MIN` unoccupied planets around
    the empire to be worth flying; with more than :data:`FIRST_WAVE_MAX` it
    stays at the maximum (more ships only share the same sectors).
    """
    targets = len(_unoccupied_planet_targets(world))
    if targets < FIRST_WAVE_MIN:
        return 0
    return min(FIRST_WAVE_MAX, targets)


def first_wave_need(world: World) -> int:
    """How many first-wave hulls the base should still build.

    The wave is ordered once: outside the initial build window
    (:func:`first_wave_window_open`) the need is 0 even when scouts died, so
    a lost hull is never replaced and the base moves on to the phase-2
    freighter instead of re-ordering first-wave hulls forever.
    """
    if not first_wave_window_open(world):
        return 0
    size = first_wave_size(world)
    if size <= 0:
        return 0
    return max(0, size - len(_first_wave_ship_ids(world)))


def _first_wave_ship_ids(world: World) -> list[int]:
    """Ids of the ships flying the first wave (loaded ones first)."""
    size = first_wave_size(world)
    if size <= 0:
        return []
    candidates = [
        entry.ship
        for entry in world.owned_ships
        if _first_wave_hull(entry.ship)
    ]
    candidates.sort(key=lambda ship: (-ship.col, ship.ID))
    return [ship.ID for ship in candidates[:size]]


def _direction_vector(index: int, count: int) -> tuple[int, int]:
    """Integer heading of sector *index* out of *count* around the circle."""
    angle = 2 * math.pi * index / max(1, count)
    return (
        round(math.cos(angle) * 100),
        round(math.sin(angle) * 100),
    )


def _in_direction(
    home: tuple[int, int],
    target: tuple[int, int],
    direction: tuple[int, int] | None,
) -> bool:
    """True when *target* lies in the front half of *direction* from home."""
    if direction is None:
        return True
    vx = target[0] - home[0]
    vy = target[1] - home[1]
    length = math.hypot(vx, vy)
    if length == 0:
        return True
    cos = (vx * direction[0] + vy * direction[1]) / (
        length * math.hypot(*direction)
    )
    return cos >= -0.1


def _first_wave_target(
    world: World,
    position: tuple[int, int],
    home: tuple[int, int],
    direction: tuple[int, int] | None,
    exclude: set[int] | frozenset[int] = frozenset(),
) -> tuple[float, int, tuple[int, int]] | None:
    """Nearest unoccupied planet, preferring the ship's own sector.

    Planets ahead of the sector direction are tried first; only when the
    sector is exhausted does the ship turn to the nearest planet behind it.
    """
    choices: list[tuple[int, float, int, tuple[int, int]]] = []
    for planet_id, target in _unoccupied_planet_targets(world, exclude):
        distance = world.map.distance(position, target)
        if distance <= 1:
            continue
        ahead = _in_direction(home, target, direction)
        choices.append((0 if ahead else 1, distance, planet_id, target))
    if not choices:
        return None
    choices.sort()
    _, distance, planet_id, target = choices[0]
    return distance, planet_id, target


def _first_wave_leg_fuel(
    ship: Ship,
    cargo_ship: Ship,
    distance: float | None,
    available_fuel: int,
) -> tuple[int, int]:
    """(warp, absolute fuel target) for one one-way first-wave leg.

    The wave flies one way and beams fuel at the next planet, so only the
    outbound burn plus the user rule's 20 % margin is loaded -- never a full
    tank.  :func:`_one_way_fuel_target` is the fixed point that accounts for
    the mass of the loaded fuel (and colonists); the warp is lowered until
    the loaded ship can really pay for it with the fuel the hub can give.
    """
    tank = fuel_tank(ship)
    if distance is None or distance <= 1:
        return 0, ship.eleN
    cap = min(tank, max(0, ship.eleN) + max(0, int(available_fuel)))
    if cap < 1:
        return 0, ship.eleN
    ideal = expansion_rules.warp_for_distance(distance) or 9
    for warp in range(min(9, ideal), MIN_MOVING_WARP - 1, -1):
        target, usage, margin = _one_way_fuel_target(
            cargo_ship, distance, warp, cap=tank
        )
        wanted = min(tank, max(ship.eleN, target, usage + margin))
        if wanted > cap:
            continue
        burn = fuel_usage(
            cargo_ship,
            distance,
            warp,
            extra_fuel=max(0, wanted - ship.eleN),
        )
        if burn <= wanted:
            return warp, wanted
    return 0, ship.eleN


def _first_wave_reserved_targets(
    world: World, ship_ids, book: "ScoutBook"
) -> dict[int, int]:
    """Planet id -> first-wave ship id already claiming it.

    A record's current target stays reserved while its ship is still flying
    to it.  The old code only reserved targets of ships *outside* the active
    id list, so a follower could take the leader's planet on the very turn
    the leader dropped there and then copy its route.  A ship sitting in
    orbit of an unowned planet reserves that planet too, even when its
    record was lost.
    """
    reserved: dict[int, int] = {}
    seen_ids = set(ship_ids)
    for ship_id, record in book.entries.items():
        entry = world.ships.get(ship_id)
        if (
            record.mode == "colonize"
            and entry is not None
            and _first_wave_hull(entry.ship)
        ):
            seen_ids.add(ship_id)
    for ship_id in sorted(seen_ids):
        record = book.entries.get(ship_id)
        if (
            record is not None
            and record.mode == "colonize"
            and record.target_id > 0
        ):
            reserved.setdefault(record.target_id, ship_id)
        entry = world.ships.get(ship_id)
        if entry is None:
            continue
        here = world.any_planet_at(entry.position)
        if here is None:
            continue
        planet = world.planet(here)
        if planet is None or planet.owner == 0:
            reserved.setdefault(here, ship_id)
    return reserved


def _first_wave_dedupe_targets(
    world: World, ships: list[Ship], book: "ScoutBook"
) -> None:
    """Drop duplicate targets among existing wave records.

    Older state files can already have two ships on one planet (the old
    sorted loop allowed it).  The nearest ship keeps the claim; the other
    record is forgotten and the assignment pass gives it a free planet.
    """
    hulls = {ship.ID: ship for ship in ships}
    for entry in world.owned_ships:
        if entry.ship.ID in book.entries or _first_wave_hull(entry.ship):
            hulls.setdefault(entry.ship.ID, entry.ship)
    claims: dict[int, list[Ship]] = {}
    for ship_id in sorted(hulls):
        ship = hulls[ship_id]
        record = book.entries.get(ship_id)
        if (
            record is not None
            and record.mode == "colonize"
            and record.target_id > 0
            and record.target_position is not None
        ):
            claims.setdefault(record.target_id, []).append(ship)
    for _target_id, claimants in sorted(claims.items()):
        if len(claimants) <= 1:
            continue
        winner = min(
            claimants,
            key=lambda ship: (
                world.map.distance(
                    (ship.xShip, ship.yShip),
                    book.entries[ship.ID].target_position,
                ),
                ship.ID,
            ),
        )
        for ship in claimants:
            if ship.ID != winner.ID:
                book.forget(ship.ID)


def _first_wave_plan_next_targets(
    world: World,
    ships: list[Ship],
    book: "ScoutBook",
    home_position: tuple[int, int],
    reserved: dict[int, int],
    directions: dict[int, tuple[int, int] | None] | None = None,
) -> dict[int, tuple[int, tuple[int, int]]]:
    """Reserve the planet every arriving ship will take next.

    Planning all arrivals together keeps the result independent of the
    order ships are processed in: a follower can never take the planet the
    leader is about to visit because it is reserved before any ship moves.
    """
    direction_of = dict(directions or {})
    pending: list[tuple[Ship, tuple[int, int]]] = []
    for ship in ships:
        record = book.entries.get(ship.ID)
        if record is None or record.target_position is None:
            continue
        if record.direction is not None:
            direction_of[ship.ID] = record.direction
        if (
            world.map.distance(
                (ship.xShip, ship.yShip), record.target_position
            )
            <= 1
        ):
            pending.append((ship, record.target_position))
    planned: dict[int, tuple[int, tuple[int, int]]] = {}
    while pending:
        proposals: dict[
            int, list[tuple[Ship, tuple[int, int], tuple[int, int]]]
        ] = {}
        for ship, origin in pending:
            choice = _first_wave_target(
                world,
                origin,
                home_position,
                direction_of.get(ship.ID),
                exclude=book.visited | set(reserved),
            )
            if choice is None:
                continue
            _distance, planet_id, planet_position = choice
            proposals.setdefault(planet_id, []).append(
                (ship, origin, planet_position)
            )
        if not proposals:
            break
        assigned: set[int] = set()
        for planet_id, candidates in sorted(proposals.items()):
            ship, origin, planet_position = min(
                candidates,
                key=lambda item: (
                    world.map.distance(item[1], item[2]),
                    item[0].ID,
                ),
            )
            planned[ship.ID] = (planet_id, planet_position)
            reserved[planet_id] = ship.ID
            assigned.add(ship.ID)
        pending = [item for item in pending if item[0].ID not in assigned]
    return planned


def _first_wave_assign_targets(
    world: World,
    ships: list[Ship],
    book: "ScoutBook",
    home_position: tuple[int, int],
    reserved: dict[int, int],
    directions: dict[int, tuple[int, int] | None] | None = None,
) -> None:
    """Give every target-less wave ship a unique planet, order independent.

    Every ship proposes its best planet under the sector preference; a
    planet proposed by several ships goes to the nearest one (ship id only
    breaks an exact distance tie).  Losers propose again without the taken
    planet, so the result does not depend on the order the ids happen to be
    processed in -- the old sorted loop let the earlier id take the leader's
    current target and made one ship tail another for the whole match.
    """
    direction_of = dict(directions or {})
    needing: list[Ship] = []
    for ship in ships:
        record = book.entries.get(ship.ID)
        if record is not None and record.direction is not None:
            direction_of[ship.ID] = record.direction
        valid = (
            record is not None
            and record.mode == "colonize"
            and record.target_id > 0
            and record.target_position is not None
            and (
                world.planet(record.target_id) is None
                or world.planet(record.target_id).owner == 0
            )
        )
        if valid:
            continue
        if record is not None:
            book.forget(ship.ID)
        if ship.col > 0:
            # A loaded ship already in orbit of a free world drops there,
            # even when the scout memory was lost (new hull, reset state).
            here_id = world.any_planet_at((ship.xShip, ship.yShip))
            here_planet = world.planet(here_id) if here_id else None
            if here_id is not None and (
                here_planet is None or here_planet.owner == 0
            ):
                book.remember(
                    ship.ID,
                    here_id,
                    (ship.xShip, ship.yShip),
                    (ship.xShip, ship.yShip),
                    world.turn,
                    mode="colonize",
                    direction=direction_of.get(ship.ID),
                )
                reserved.setdefault(here_id, ship.ID)
                continue
        needing.append(ship)
    while needing:
        proposals: dict[int, list[tuple[Ship, tuple[int, int]]]] = {}
        for ship in needing:
            choice = _first_wave_target(
                world,
                (ship.xShip, ship.yShip),
                home_position,
                direction_of.get(ship.ID),
                exclude=book.visited | set(reserved),
            )
            if choice is None:
                continue
            _distance, planet_id, planet_position = choice
            proposals.setdefault(planet_id, []).append(
                (ship, planet_position)
            )
        if not proposals:
            break
        assigned: set[int] = set()
        for planet_id, candidates in sorted(proposals.items()):
            ship, planet_position = min(
                candidates,
                key=lambda item: (
                    world.map.distance(
                        (item[0].xShip, item[0].yShip), item[1]
                    ),
                    item[0].ID,
                ),
            )
            book.remember(
                ship.ID,
                planet_id,
                planet_position,
                (ship.xShip, ship.yShip),
                world.turn,
                mode="colonize",
                direction=direction_of.get(ship.ID),
            )
            reserved[planet_id] = ship.ID
            assigned.add(ship.ID)
        needing = [ship for ship in needing if ship.ID not in assigned]


def _enemy_ship_contact(
    world: World,
    ship: Ship,
    threats,
    *,
    max_distance: float | None = None,
) -> tuple[Threat, float] | None:
    """Nearest hostile *ship* contact from the RST targets, or ``None``.

    Owner 0 and teammates are ignored.  A contact at the same position wins
    over a merely near one; otherwise the nearest contact is taken, with the
    target id as a deterministic tie-break.  *max_distance* drops contacts
    that are too far to be caught (the same-position contact always stays).
    """
    position = (ship.xShip, ship.yShip)
    best: tuple[tuple[int, float, int], Threat, float] | None = None
    for threat in threats:
        if threat.kind != "ship" or threat.position is None:
            continue
        owner = threat.owner
        if owner == 0 or owner == ship.pNum or world.is_friendly(owner):
            continue
        distance = world.map.distance(position, threat.position)
        if (
            max_distance is not None
            and distance > 1
            and distance > max_distance
        ):
            continue
        key = (0 if distance <= 1 else 1, distance, threat.target_id)
        if best is None or key < best[0]:
            best = (key, threat, distance)
    return (best[1], best[2]) if best is not None else None


def _intercept_task(
    world: World,
    ship: Ship,
    threat: Threat,
    distance: float,
    *,
    fuel_stock: dict[int, int] | None = None,
    reason_prefix: str = "intercept",
) -> ShipTask | None:
    """Intercept one visible enemy ship and set the primary enemy.

    User rule: a scout that sees an enemy ship sets mission 8 (INTERCEPT)
    and Primary Enemy (0x05) to the contact's race (owner), then tries to
    intercept/destroy/recapture it.  Only armed hulls get here; an unarmed
    scout still evacuates.  Fuel for the leg is loaded only from the own
    planet the ship orbits and only in the amount the route needs.
    """
    if threat.position is None:
        return None
    warp = _travel_warp(ship, distance, urgent=True, one_way=True)
    load: dict[int, int] = {}
    planet_load: dict[int, int] = {}
    load_planet = 0
    here = world.own_planet_at((ship.xShip, ship.yShip))
    if (warp <= 0 or ship.eleN < fuel_tank(ship)) and here is not None:
        available = (
            fuel_stock.get(here.id, here.mined("N"))
            if fuel_stock is not None
            else here.mined("N")
        )
        planned_warp, fuel_target = _first_wave_leg_fuel(
            ship, ship, distance, available
        )
        if planned_warp > 0:
            warp = planned_warp
            granted = min(max(0, fuel_target - ship.eleN), available)
            if granted > 0:
                load = {expansion_rules.SHIP_CARGO_FUEL: ship.eleN + granted}
                planet_load = {PLANET_CARGO_N: available - granted}
                load_planet = here.id
                if fuel_stock is not None:
                    fuel_stock[here.id] = available - granted
    if warp <= 0 and distance > 1:
        return None
    waypoint = threat.position if distance > 1 else None
    reason = (
        f"{reason_prefix}: enemy {threat.race_name} ship "
        f"#{threat.target_id} (owner {threat.owner}) at "
        f"({threat.position[0]},{threat.position[1]}), {distance:.1f} ly "
        f"from ship #{ship.ID}; user rule: a scout that sees an enemy ship "
        f"sets mission 8 and primary enemy = contact owner"
    )
    return ShipTask(
        ship_id=ship.ID,
        role="scout",
        mission=MISSION_INTERCEPT,
        waypoint=waypoint,
        target_id=threat.target_id,
        enemy=threat.owner,
        target_owner=threat.owner,
        speed=warp,
        reason=reason,
        load=load,
        planet_load=planet_load,
        load_planet=load_planet,
        fuel=max(0, ship.eleN),
        rule_refs=("heuristic:intercept", "mech:combat", "expert:E1"),
    )


def _first_wave_cycle(
    world: World,
    ship: Ship,
    book: "ScoutBook",
    home: WorldPlanet,
    direction: tuple[int, int] | None,
    claimed: set[int],
    stock: dict[int, int] | None = None,
    fuel_stock: dict[int, int] | None = None,
    next_targets: dict[int, tuple[int, tuple[int, int]]] | None = None,
) -> ShipTask | None:
    """One turn of the scout-coloniser cycle: drop 1, beam fuel, move on."""
    position = (ship.xShip, ship.yShip)
    home_position = home.position or world.map.planet_position(home.id)
    if home_position is None:
        home_position = position
    spec = HULLS.get(ship.hull)
    capacity = spec.cargo if spec is not None else 0
    record = book.entries.get(ship.ID)
    target_id = (
        record.target_id
        if record is not None and record.mode == "colonize"
        else 0
    )
    target_position = record.target_position if target_id else None
    if target_id and (
        target_position is None
        or (
            world.planet(target_id) is not None
            and world.planet(target_id).owner != 0
        )
    ):
        book.forget(ship.ID)
        target_id, target_position = 0, None
    if not target_id:
        # A colonist ship already in orbit of a free world drops there even
        # when the scout memory was lost (new hull, reset state file).
        here_id = world.any_planet_at(position) if ship.col > 0 else None
        here_planet = world.planet(here_id) if here_id is not None else None
        if here_id is not None and (
            here_planet is None or here_planet.owner == 0
        ):
            target_id, target_position = here_id, position
            book.remember(
                ship.ID,
                target_id,
                target_position,
                position,
                world.turn,
                mode="colonize",
                direction=direction,
            )
    if not target_id:
        choice = _first_wave_target(
            world,
            position,
            home_position,
            direction,
            exclude=book.visited | claimed,
        )
        if choice is None:
            return None
        _, target_id, target_position = choice
        book.remember(
            ship.ID,
            target_id,
            target_position,
            position,
            world.turn,
            mode="colonize",
            direction=direction,
        )
    claimed.add(target_id)
    distance = world.map.distance(position, target_position)

    if distance <= 1:
        # Arrived: exactly one colonist goes down and the same turn's
        # mission is the fuel beaming (mission 11) toward the next planet.
        remaining = max(0, ship.col - 1) if ship.col > 0 else 0
        unload = {"Col": 1} if ship.col > 0 else {}
        load = (
            {expansion_rules.SHIP_CARGO_COLONISTS: remaining}
            if ship.col > 0
            else {}
        )
        target_planet = world.planet(target_id)
        paired = (
            target_planet is not None
            and target_planet.owner == world.player
        )
        book.note_scan(ship.ID, target_id)
        planned = (
            next_targets.pop(ship.ID, None)
            if next_targets is not None
            else None
        )
        if planned is not None:
            next_id, next_position = planned
            nxt = (
                world.map.distance(target_position, next_position),
                next_id,
                next_position,
            )
        else:
            nxt = _first_wave_target(
                world,
                target_position,
                home_position,
                direction,
                exclude=book.visited | claimed,
            )
        if nxt is None:
            return ShipTask(
                ship_id=ship.ID,
                role="scout",
                mission=(MISSION_EXPLORE if paired else MISSION_GATHER_FUEL),
                waypoint=None,
                target_id=target_id,
                enemy=0,
                speed=0,
                reason=(
                    f"first wave: drop 1 colonist at #{target_id}, "
                    + (
                        "hold at own planet (no next target)"
                        if paired
                        else "beam up fuel (no next target)"
                    )
                ),
                load=load,
                load_planet=target_id if unload else 0,
                unload=unload,
                paired_unload=paired,
                rule_refs=(
                    "expert:E7",
                    "heuristic:first-wave",
                    "mech:fuel",
                ),
            )
        _, next_id, next_position = nxt
        book.remember(
            ship.ID,
            next_id,
            next_position,
            target_position,
            world.turn,
            mode="colonize",
            direction=direction,
        )
        claimed.add(next_id)
        next_distance = world.map.distance(target_position, next_position)
        warp = _travel_warp(
            ship, next_distance, urgent=False, one_way=True
        )
        planet_load: dict[int, int] = {}
        if paired and target_planet is not None:
            # At an own planet a mission-11 beam-up is not allowed: load the
            # fuel for the next leg as a paired cargo transfer (0x0B/0x19)
            # and keep flying with mission 1.
            available_fuel = target_planet.mined("N")
            loaded_ship = _loaded_virtual_ship(
                ship,
                (
                    {expansion_rules.SHIP_CARGO_COLONISTS: remaining}
                    if remaining > 0
                    else None
                ),
            )
            planned_warp, fuel_target = _first_wave_leg_fuel(
                ship, loaded_ship, next_distance, available_fuel
            )
            if planned_warp > 0:
                warp = planned_warp
            granted = min(max(0, fuel_target - ship.eleN), available_fuel)
            if granted > 0:
                load[expansion_rules.SHIP_CARGO_FUEL] = ship.eleN + granted
                planet_load[PLANET_CARGO_N] = available_fuel - granted
        return ShipTask(
            ship_id=ship.ID,
            role="scout",
            mission=(MISSION_EXPLORE if paired else MISSION_GATHER_FUEL),
            waypoint=next_position if warp > 0 else None,
            target_id=target_id,
            enemy=0,
            speed=warp,
            reason=(
                f"first wave: drop 1 colonist at #{target_id}, "
                + (
                    "load fuel for the next leg"
                    if paired
                    else "beam up fuel"
                )
                + f", next planet #{next_id} ({remaining} colonists left)"
            ),
            load=load,
            load_planet=target_id if unload else 0,
            unload=unload,
            paired_unload=paired,
            planet_load=planet_load,
            rule_refs=("expert:E7", "heuristic:first-wave", "mech:fuel"),
        )

    # Loading at home: take the whole hold (at least 20 when it fits), one
    # colonist per planet, plus only the fuel the next leg really needs
    # (route burn + 20 %, never a full tank).  A dry, freshly built hull is
    # dispatched in this same turn instead of spending it on mission 11.
    here = world.own_planet_at(position)
    at_home = here is not None and here.id == home.id
    taken = 0
    colonists_left = 0
    if at_home and ship.col <= 0:
        available = (
            stock.get(here.id, here.colonists)
            if stock is not None
            else here.colonists
        )
        taken = min(capacity, max(0, available - 1))
        colonists_left = available - taken
        if stock is not None:
            stock[here.id] = colonists_left

    load: dict[int, int] = {}
    planet_load: dict[int, int] = {}
    if taken > 0:
        load[expansion_rules.SHIP_CARGO_COLONISTS] = taken
        planet_load[PLANET_CARGO_COLONISTS] = colonists_left
    loaded_ship = _loaded_virtual_ship(
        ship,
        (
            {expansion_rules.SHIP_CARGO_COLONISTS: taken}
            if taken > 0
            else None
        ),
    )
    warp = _travel_warp(ship, distance, urgent=False, one_way=True)
    if here is not None:
        available_fuel = (
            fuel_stock.get(here.id, here.mined("N"))
            if fuel_stock is not None
            else here.mined("N")
        )
        planned_warp, fuel_target = _first_wave_leg_fuel(
            ship, loaded_ship, distance, available_fuel
        )
        if planned_warp > 0:
            warp = planned_warp
        granted = min(max(0, fuel_target - ship.eleN), available_fuel)
        if granted > 0:
            load[expansion_rules.SHIP_CARGO_FUEL] = ship.eleN + granted
            planet_load[PLANET_CARGO_N] = available_fuel - granted
            if fuel_stock is not None:
                fuel_stock[here.id] = available_fuel - granted
            actual = ship.eleN + granted
            probe = replace(loaded_ship, eleN=actual)
            affordable = _travel_warp(
                probe, distance, urgent=True, one_way=True
            )
            warp = min(warp, affordable) if affordable > 0 else 0
    if warp <= 0:
        return None
    if load:
        fuel_loaded = (
            load.get(expansion_rules.SHIP_CARGO_FUEL, ship.eleN) - ship.eleN
        )
        parts = []
        if taken > 0:
            parts.append(f"{taken} colonists ({taken} planets)")
        if fuel_loaded > 0:
            parts.append(f"{fuel_loaded} kt fuel")
        detail = (
            f"load {' and '.join(parts)} at #{here.id}, fly to #{target_id}"
        )
    else:
        detail = (
            f"carry {ship.col} colonists to planet #{target_id} "
            "(1 per planet)"
        )
    return ShipTask(
        ship_id=ship.ID,
        role="scout",
        mission=MISSION_EXPLORE,
        waypoint=target_position,
        target_id=target_id,
        enemy=0,
        speed=warp,
        reason=f"first wave: {detail}",
        load=load,
        planet_load=planet_load,
        load_planet=here.id if load else 0,
        rule_refs=("expert:E7", "heuristic:first-wave"),
    )


def first_wave_tasks(
    world: World,
    *,
    scout_book: "ScoutBook | None" = None,
    ship_ids: list[int] | tuple[int, ...] | None = None,
    threats=None,
) -> list[ShipTask]:
    """Tasks of the tiny scout-colonizer wave (4-6 ships, four sectors).

    Every ship gets a sector direction from home and keeps it in the
    scout book together with its target.  The cycle is the user rule:
    load a hold of colonists and only the fuel of the next leg, fly to the
    nearest unoccupied planet, drop exactly one colonist, set mission 11
    (beam up fuel) at a neutral world and move on to the next planet in the
    same turn.  Ships with an empty hold keep scouting outward instead of
    flying home.  A visible enemy ship turns an armed wave scout into an
    intercept (mission 8, primary enemy = contact owner).

    Targets are claimed before any ship moves: each first-wave ship keeps
    a unique planet, so no follower can copy the route of the leader.
    """
    if scout_book is None:
        return []
    home = _wave_home(world)
    if home is None or (
        home.position is None and world.map.planet_position(home.id) is None
    ):
        return []
    ids = (
        list(ship_ids)
        if ship_ids is not None
        else _first_wave_ship_ids(world)
    )
    if not ids:
        return []
    if threats is None:
        threats = assess_threats(world)
    ships = [
        world.ships[ship_id].ship
        for ship_id in sorted(ids)
        if ship_id in world.ships
        and world.ships[ship_id].owner == world.player
    ]
    if not ships:
        return []
    home_position = home.position or world.map.planet_position(home.id)
    if home_position is None:
        return []
    directions: dict[int, tuple[int, int] | None] = {}
    for index, ship in enumerate(sorted(ships, key=lambda entry: entry.ID)):
        record = scout_book.entries.get(ship.ID)
        directions[ship.ID] = (
            record.direction
            if record is not None and record.direction is not None
            else _direction_vector(index, len(ships))
        )
    _first_wave_dedupe_targets(world, ships, scout_book)
    reserved = _first_wave_reserved_targets(world, ids, scout_book)
    next_targets = _first_wave_plan_next_targets(
        world,
        ships,
        scout_book,
        home_position,
        reserved,
        directions=directions,
    )
    _first_wave_assign_targets(
        world,
        ships,
        scout_book,
        home_position,
        reserved,
        directions=directions,
    )
    claimed = set(reserved)
    # Several ships may load colonists from the same world in one turn:
    # each absolute planet-cargo order must already include the earlier
    # loads (the last order wins in the host).  The same counter protects
    # the hub's neutronium across the fuel loads of this turn.
    stock = {planet.id: planet.colonists for planet in world.owned_planets}
    fuel_stock = {planet.id: planet.mined("N") for planet in world.owned_planets}
    tasks: list[ShipTask] = []
    roles = {role.ship_id: role for role in classify_fleet(ships)}
    for index, ship_id in enumerate(sorted(ids)):
        entry = world.ships.get(ship_id)
        if entry is None or entry.owner != world.player:
            continue
        ship = entry.ship
        record = scout_book.entries.get(ship_id)
        direction = (
            record.direction
            if record is not None and record.direction is not None
            else _direction_vector(index, len(ids))
        )
        if record is not None and record.direction is None:
            record.direction = direction
        role = roles.get(ship_id) or classify_ship(ship)
        contact = (
            _enemy_ship_contact(
                world,
                ship,
                threats,
                max_distance=FIRST_WAVE_INTERCEPT_RANGE,
            )
            if role.firepower > 0
            else None
        )
        if contact is not None:
            threat, contact_distance = contact
            task = _intercept_task(
                world,
                ship,
                threat,
                contact_distance,
                fuel_stock=fuel_stock,
            )
            if task is not None:
                tasks.append(task)
                continue
        task = _first_wave_cycle(
            world,
            ship,
            scout_book,
            home,
            direction,
            claimed,
            stock,
            fuel_stock,
            next_targets,
        )
        if task is not None:
            tasks.append(task)
    return tasks


def _sensor_sweep_useful(
    world: World,
    position: tuple[int, int],
    threats,
    radius: int = SENSOR_SWEEP_RADIUS,
) -> bool:
    """True when a sensor sweep could reveal something near *position*.

    A sweep only scans the surroundings: with no unknown planet and no
    contact in range it is just a parked ship with mission 5.
    """
    for planet_id, point in world.map.planet_positions.items():
        if planet_id in world.planets:
            continue
        if world.map.distance(position, point) <= radius:
            return True
    for threat in threats:
        if threat.position is None:
            continue
        if world.map.distance(position, threat.position) <= radius:
            return True
    return False


def _sweep_blocked(
    book: "ParkingBook | None",
    ship_id: int,
    position: tuple[int, int],
    turn: int,
) -> bool:
    """True when this ship's sweep just timed out on this very point.

    The rotation timeout changes the task, but the next idle pass re-issues
    the same mission-5 sweep (the role is rebuilt from the ship class), so
    a sweep cooldown is kept in the parking book: no new sweep at the same
    point until it expires.
    """
    if book is None:
        return False
    record = book.entries.get(ship_id)
    if record is None or record.sweep_block_until <= turn:
        return False
    return record.sweep_point == _waypoint_key(position)


def _point_avoided(
    book: "ParkingBook | None",
    ship_id: int,
    position: tuple[int, int],
) -> bool:
    """True when the rotation already left this point.

    The parking key is ``mission:target:role``, so a rotated-away sweep
    comes back as a *different* key (reserve, then sweep with another
    role) and starts a fresh run.  The point itself is remembered instead,
    so the idle pass does not park the ship there again.
    """
    if book is None:
        return False
    record = book.entries.get(ship_id)
    if record is None:
        return False
    return _waypoint_key(position) in record.avoid_points


def idle_tasks(
    world: World,
    economy: EconomyPlan | None = None,
    tasks=(),
    threats=(),
    assignments: dict[int, RoleAssignment] | None = None,
    situation: SituationAssessment | None = None,
    *,
    paired_loads: set[int] | frozenset[int] = frozenset(),
    fuel_queue: dict[int, int] | None = None,
    scout_book: "ScoutBook | None" = None,
    parking_book: "ParkingBook | None" = None,
    contracts=None,
) -> list[ShipTask]:
    """Make sure no ship is left in space without a useful job.

    Every owned ship that no other planner has tasked gets one of: logistics
    (carrying cargo home), exploration of a reachable unknown map planet
    (scouts first, before any defence), defence of a reachable own world,
    a reachable patrol move, or refuelling.  A destination is only chosen
    when the fuel on board can pay for it and it is not the ship's current
    position; staying in place at an own world is logged as an explicit
    garrison decision with the fuel constraint (FIX-101).  Ships that are towed,
    towing, cloaked, colonising, or already loading/unloading cargo are
    meaningful exceptions and are left alone.

    Movement always goes through :func:`_travel_warp`, so the fallback can
    never order warp 1 or a speed the fuel cannot pay for.  When the ship
    cannot move it still gets a mission (defence in place or gather fuel),
    never mission 0.
    """
    economy_ids = (
        {plan.ship_id for plan in economy.ships} if economy is not None else set()
    )
    by_ship = {task.ship_id: task for task in tasks}
    towed = {
        ship.ship.tow for ship in world.owned_ships if ship.ship.tow
    }
    roles = {
        role.ship_id: role
        for role in classify_fleet(ship.ship for ship in world.owned_ships)
    }
    enemy_owner = 0
    if threats:
        enemy_owner = threats[0].owner

    result: list[ShipTask] = []
    # First-wave stops that the idle pass would otherwise replace with a
    # stationary hold: dropping a colonist and beaming fuel is real work.
    wave_holds: dict[int, ShipTask] = {}
    for entry in world.owned_ships:
        ship = entry.ship
        if ship.ID in economy_ids:
            # The economy is using the hull's cargo this turn.  A contracted
            # scout still owes its scout cycle: its contract is not turned
            # into a cargo contract by a full hold, so it gets its own task
            # too (the audit checks the contract against the ship task).
            contract = None
            if contracts is not None:
                getter = getattr(contracts, "get", None)
                contract = getter(ship.ID) if callable(getter) else None
            contract_role = str(getattr(contract, "role", "") or "")
            if contract_role not in (
                ship_contracts.ROLE_FIRST_WAVE_SCOUT,
                ship_contracts.ROLE_SCOUT,
            ):
                continue
        if ship.ID in towed or ship.tow:
            continue
        if ship.mission in (MISSION_TOW, MISSION_CLOAK):
            continue
        if ship.mission == MISSION_COLONIZE and ship.col > 0:
            continue
        current = by_ship.get(ship.ID)
        if current is not None:
            # A task that already moves a ship (or a deliberate stay for a
            # fuel/racial/cloak mission) is final; a stranded stationary
            # military task is replaced by something useful below.
            if current.waypoint is not None or current.speed > 0:
                continue
            # A stationary intercept is not deliberate: mission 8 at warp 0
            # never reaches the moving target, so the idle pass below gives
            # the ship a reachable move instead (FIX-101: a fueled scout
            # froze at home on a warp-0 intercept order).
            deliberate = current.mission in (
                MISSION_SPECIAL,
                MISSION_CLOAK,
                MISSION_TOW,
                MISSION_COLONIZE,
            ) or bool(getattr(current, "unload", None))
            if (
                current.mission == MISSION_INTERCEPT
                and current.enemy
                and current.target_id
            ):
                # A stationary intercept is deliberate only while the enemy
                # target really is here: then mission 8 + primary enemy is the
                # user-required answer and must not be replaced by an idle move.
                contact = next(
                    (
                        threat
                        for threat in threats
                        if threat.target_id == current.target_id
                        and threat.position is not None
                    ),
                    None,
                )
                if contact is not None and world.map.distance(
                    (ship.xShip, ship.yShip), contact.position
                ) <= 1:
                    deliberate = True
            if current.mission == MISSION_GATHER_FUEL:
                here = world.own_planet_at((ship.xShip, ship.yShip))
                loading = here is not None and planet_can_refuel(
                    world,
                    here,
                    ship,
                    paired_loads=paired_loads,
                )
                # A first-wave stop is real work even at a neutral world
                # that cannot refuel it: it drops one colonist and beams up
                # the next leg's fuel (mission 11).  Only the wave's own
                # markers count here -- a generic fuel-load hold must keep
                # the tank rule below.  The fallback below may still move
                # the ship, but a stationary idle hold must not replace it.
                reason = str(getattr(current, "reason", "") or "")
                if (
                    "heuristic:first-wave"
                    in (getattr(current, "rule_refs", ()) or ())
                    or reason.startswith("first wave:")
                ):
                    wave_holds[ship.ID] = current
                # Waiting for fuel is only deliberate when the tank is
                # empty or the ship can actually load where it is.
                deliberate = ship.eleN < 1 or loading
            if deliberate and (
                not mission_needs_fuel(current.mission) or ship.eleN >= 1
            ):
                continue
        role = roles[ship.ID]
        position = (ship.xShip, ship.yShip)
        here = world.own_planet_at(position)
        tank = fuel_tank(ship)
        fuel = max(0, ship.eleN)

        # A dry ship sitting on its own fuelled planet plans the turn with
        # the fuel it can load instead of wasting it on a mission-11 beam-up.
        # The cargo transfer (0x0B/0x19) is attached below in the amount the
        # chosen leg needs -- never a full tank.
        refuel_here: WorldPlanet | None = None
        refuel_available = 0
        original_fuel = ship.eleN
        original_ship = ship
        if (
            fuel < 1
            and here is not None
            and planet_can_refuel(
                world,
                here,
                ship,
                paired_loads=paired_loads,
                waive_reserve=True,
            )
        ):
            refuel_available = max(0, here.mined("N"))
            loaded = min(tank, refuel_available)
            if loaded > 0:
                refuel_here = here
                ship = replace(ship, eleN=loaded)
                fuel = loaded
        # Dry ship on a non-own planet: beam up fuel instead of sensor sweep.
        if fuel < 1:
            planet_here = None
            for planet in world.planets.values():
                known = planet.position or world.map.planet_position(planet.id)
                if known == position and planet.owner != ship.pNum:
                    planet_here = planet
                    break
            if planet_here is None:
                pid = world.any_planet_at(position)
                if pid is not None:
                    candidate = world.planets.get(pid)
                    if candidate is not None and candidate.owner != ship.pNum:
                        planet_here = candidate
                    elif candidate is None:
                        # Unknown/unscouted planet record: still beam up on spot.
                        class _P:
                            id = pid

                        planet_here = _P()
            if planet_here is not None:
                task_role = (
                    "support"
                    if (_is_support_role(role) or role.is_alchemy or role.is_refinery)
                    else role.role
                )
                result.append(
                    ShipTask(
                        ship_id=ship.ID,
                        role=task_role,
                        mission=MISSION_GATHER_FUEL,
                        waypoint=None,
                        target_id=getattr(planet_here, "id", 0),
                        enemy=0,
                        speed=0,
                        reason=(
                            f"idle: dry at non-own planet #{getattr(planet_here, 'id', 0)}, "
                            f"beam up fuel"
                        ),
                    )
                )
                continue

        # Alchemy hulls (Merlin) never fly an explore cycle: they stay at
        # their (nearest own) hub and gather supplies.  A displaced hull
        # returns to the nearest own planet instead of wandering to a
        # foreign world; if it cannot move it simply gathers supplies.
        if role.is_alchemy:
            nearest_own = _nearest_own_planet(world, position)
            if fuel >= 1 and nearest_own is not None:
                hub_position = nearest_own[2]
                dist = world.map.distance(position, hub_position)
                if dist > 1:
                    hub_warp = _travel_warp(ship, dist, urgent=False)
                else:
                    hub_warp = 0
                if hub_warp > 0:
                    result.append(
                        ShipTask(
                            ship_id=ship.ID,
                            role="garrison",
                            mission=0,
                            waypoint=hub_position,
                            target_id=nearest_own[1].id,
                            enemy=0,
                            speed=hub_warp,
                            reason=(
                                f"idle: alchemy: return to hub planet "
                                f"#{nearest_own[1].id}"
                            ),
                        )
                    )
                    continue
            result.append(
                ShipTask(
                    ship_id=ship.ID,
                    role="support",
                    mission=MISSION_GATHER_SUPPLIES,
                    waypoint=None,
                    target_id=0,
                    enemy=0,
                    speed=0,
                    reason="idle: alchemy: gather supplies at hub",
                )
            )
            continue

        mission = MISSION_EXPLORE
        destination: tuple[int, int] | None = None
        reason = ""
        warp = 0
        nearest = _nearest_own_planet(world, position)

        def reachable(target: tuple[int, int] | None) -> int:
            """Warp that can pay for *target*, 0 when there or unreachable.

            A destination the fuel cannot pay for (or the planet the ship
            already sits on) must never be selected: the old code picked
            the nearest own planet first, so a fueled scout at home got
            distance 0, warp 0 and an endless "defend current position"
            loop while unknown planets sat unscouted (FIX-101).
            """
            if target is None:
                return 0
            dist = world.map.distance(position, target)
            if dist <= 1:
                return 0
            return _travel_warp(ship, dist, urgent=False)

        # FIX-10: a scout keeps the target it chose earlier instead of
        # re-picking the nearest unknown planet every turn.
        scout = _sticky_scout_destination(
            world, ship, position, scout_book, reachable
        )
        scout_reason = ""
        if scout is not None:
            scout_reason = f"idle: scout planet #{scout[1]}"
            note = (
                scout_book.notes.get(ship.ID)
                if scout_book is not None
                else None
            )
            if note:
                scout_reason += f" ({note})"

        # 0. FIX-106: the allocator's role is the first priority.  A role
        #    with a reachable target flies there; support/garrison hold at
        #    their planet by design; refuel heads for fuel.  When the role
        #    target is the ship's own position (or unreachable) the legacy
        #    steps below still run, so a fueled ship is never frozen just
        #    because its assigned target is where it already sits.
        #
        #    A rotation pin comes first: after the parking timeout the ship
        #    must keep the new job for a few turns.  Otherwise this pass
        #    rebuilds the same sweep/reserve from the hull class and the
        #    rotation is undone immediately (rotation-no-exit).
        pin = (
            parking_book.entries.get(ship.ID)
            if parking_book is not None
            else None
        )
        if (
            pin is not None
            and pin.pin_until > world.turn
            and pin.pin_role
            and (
                current is None
                or (current.waypoint is None and current.speed == 0)
            )
        ):
            result.append(
                ShipTask(
                    ship_id=ship.ID,
                    role=pin.pin_role,
                    mission=pin.pin_mission,
                    waypoint=pin.pin_waypoint,
                    target_id=pin.pin_target,
                    enemy=0,
                    speed=pin.pin_speed,
                    reason=(
                        f"{pin.pin_reason} (rotation hold until turn "
                        f"{pin.pin_until})"
                    ),
                )
            )
            continue
        assignment = assignments.get(ship.ID) if assignments else None
        task_target_id = 0
        task_enemy = 0
        task_target_owner = 0
        task_role = ""
        if assignment is not None:
            if assignment.role == "garrison" and here is not None:
                # FIX-02: a garrison holds at warp 0, so a KILL order is
                # only meaningful for a contact already at the planet.
                combat = combat_target(
                    world,
                    ship,
                    assignment.target_id,
                    enemy_owner,
                    engaged_only=True,
                )
                if (
                    combat is not None
                    and role.warship
                    and not _is_support_role(role)
                ):
                    garrison_mission = MISSION_KILL
                    task_target_id, task_enemy = combat
                    task_target_owner = known_target_owner(
                        world, task_target_id
                    )
                    garrison_note = (
                        f"contact #{task_target_id} at the planet: "
                        f"primary enemy {task_enemy}"
                    )
                else:
                    garrison_mission = MISSION_EXPLORE
                    garrison_note = (
                        "no contact at the planet: no primary enemy"
                        if combat is None
                        else (
                            "the hull is not a combat ship: "
                            "hold instead of attacking"
                        )
                    )
                garrison_role = role.role
                contract = (
                    contracts.get(ship.ID) if contracts is not None else None
                )
                if (
                    str(getattr(contract, "role", "") or "")
                    in (
                        ship_contracts.ROLE_FIRST_WAVE_SCOUT,
                        ship_contracts.ROLE_SCOUT,
                    )
                    and _first_wave_hull(ship)
                    and garrison_role
                    in ("freighter", "transport", "logistics", "colonizer")
                ):
                    # The contract says this light hull is a scout: a hold
                    # is a scout task, not a freighter cargo run.
                    garrison_role = "scout"
                result.append(
                    ShipTask(
                        ship_id=ship.ID,
                        role=garrison_role,
                        mission=garrison_mission,
                        waypoint=None,
                        target_id=task_target_id,
                        enemy=task_enemy,
                        speed=0,
                        reason=(
                            f"idle: garrison planet #{here.id}: "
                            f"{assignment.reason} (fuel {fuel}); "
                            f"{garrison_note}"
                        ),
                        target_owner=task_target_owner,
                    )
                )
                continue
            if assignment.role == "support" and here is not None:
                if role.is_alchemy:
                    result.append(
                        ShipTask(
                            ship_id=ship.ID,
                            role="support",
                            mission=MISSION_GATHER_SUPPLIES,
                            waypoint=None,
                            target_id=0,
                            enemy=0,
                            speed=0,
                            reason=(
                                "idle: alchemy: gather supplies at hub "
                                f"(support: {assignment.reason})"
                            ),
                        )
                    )
                    continue
                target = (
                    world.planet(assignment.target_id)
                    if assignment.target_id
                    else None
                )
                can_terraform = (
                    target is not None
                    and terraform_direction(target.temperature) != ""
                    and terraformer_big_need(target) != ""
                    and (
                        hull_terraform_direction(role.hull, own_race(world))
                        in ("both", terraform_direction(target.temperature))
                    )
                )
                if (
                    role.terraforms
                    and can_terraform
                    and here.id != target.id
                    and assignment.target_position is not None
                ):
                    candidate_warp = reachable(assignment.target_position)
                    if candidate_warp > 0:
                        result.append(
                            ShipTask(
                                ship_id=ship.ID,
                                role=role.role,
                                mission=MISSION_EXPLORE,
                                waypoint=assignment.target_position,
                                target_id=target.id,
                                enemy=0,
                                speed=candidate_warp,
                                reason=(
                                    f"idle: terraformer: fly to planet "
                                    f"#{target.id} temp {target.temperature} "
                                    f"-> {TERRAFORM_TARGET_TEMP}"
                                ),
                            )
                        )
                        continue
                terraform_hold = bool(
                    role.terraforms and can_terraform and here.id == target.id
                )
                support_reason = f"idle: support: {assignment.reason}"
                if terraform_hold:
                    support_reason = (
                        f"idle: terraforming planet #{target.id} "
                        f"(temp {target.temperature} -> "
                        f"{TERRAFORM_TARGET_TEMP}), holding orbit"
                    )
                result.append(
                    ShipTask(
                        ship_id=ship.ID,
                        role=("support" if terraform_hold else "garrison"),
                        mission=(MISSION_EXPLORE if terraform_hold else 0),
                        waypoint=None,
                        target_id=0,
                        enemy=0,
                        speed=0,
                        reason=support_reason,
                    )
                )
                continue
            if assignment.role == "refuel":
                if (
                    here is not None
                    and refuel_here is None
                    and planet_can_refuel(
                        world,
                        here,
                        ship,
                        paired_loads=paired_loads,
                        waive_reserve=fuel < 1,
                    )
                    and fuel < tank
                ):
                    task_role = "support" if role.terraforms else role.role
                    result.append(
                        ShipTask(
                            ship_id=ship.ID,
                            role=task_role,
                            mission=MISSION_GATHER_FUEL,
                            waypoint=None,
                            target_id=0,
                            enemy=0,
                            speed=0,
                            reason=f"idle: refuel at {here.id} ({assignment.reason})",
                        )
                    )
                    continue
                fuel_point = _nearest_fuel_planet(
                    world,
                    position,
                    ship=ship,
                    paired_loads=paired_loads,
                    queue=fuel_queue,
                    waive_reserve=fuel < 1,
                )
                if fuel_point is not None:
                    candidate_warp = reachable(fuel_point[2])
                    if candidate_warp > 0:
                        destination, warp = fuel_point[2], candidate_warp
                        mission = MISSION_GATHER_FUEL
                        reason = f"idle: refuel: {assignment.reason}"
                    else:
                        mission = 0
                        task_role = "garrison"
                        reason = (
                            f"idle: refuel hold: {assignment.reason}"
                        )
                else:
                    mission = 0
                    task_role = "garrison"
                    reason = f"idle: refuel hold: {assignment.reason}"
            elif assignment.target_position is not None and not (
                assignment.role == "scout"
                and _empty_logistics_ship(world, ship.ID)
            ):
                candidate_warp = reachable(assignment.target_position)
                if assignment.role == "interceptor":
                    # An intercept is urgent (FIX-11): the same high warp
                    # limit as the allocator's intercept_reach, so the role
                    # and the task never disagree about reachability.
                    intercept_distance = world.map.distance(
                        position, assignment.target_position
                    )
                    if intercept_distance > 1:
                        candidate_warp = _travel_warp(
                            ship, intercept_distance, urgent=True
                        )
                if (
                    assignment.role == "defender"
                    and intercept_reach(
                        world, ship, assignment.target_position
                    )
                    is None
                ):
                    # FIX-12: a held defender target may have moved away or
                    # be too many turns off; never chase it across the map.
                    candidate_warp = 0
                if candidate_warp > 0:
                    destination, warp = (
                        assignment.target_position,
                        candidate_warp,
                    )
                    if assignment.role == "defender":
                        combat = combat_target(
                            world,
                            ship,
                            assignment.target_id,
                            enemy_owner,
                        )
                        if combat is not None:
                            mission = MISSION_KILL
                            task_target_id, task_enemy = combat
                            task_target_owner = known_target_owner(
                                world, task_target_id
                            )
                        else:
                            mission = MISSION_EXPLORE
                    elif assignment.role == "interceptor":
                        mission = MISSION_INTERCEPT
                        task_target_id = assignment.target_id
                        # FIX-04: the primary enemy is the owner of the
                        # intercept target, not the global threat owner.
                        task_target_owner = known_target_owner(
                            world, task_target_id
                        )
                        # FIX-11: distance and turns from this ship.  A held
                        # role may point at a contact that has moved away.
                        intercept_distance = world.map.distance(
                            position, assignment.target_position
                        )
                        intercept_turns = int(
                            math.ceil(
                                intercept_distance / (warp * warp)
                            )
                        )
                        if world.is_friendly(task_target_owner):
                            # FIX-03: never intercept a teammate.
                            reason = (
                                f"idle: interceptor: cancel intercept "
                                f"#{task_target_id}: "
                                f"{RACE_NAMES.get(task_target_owner, 'ally')} "
                                "is friendly"
                            )
                            mission = MISSION_EXPLORE
                            task_target_id = 0
                            task_target_owner = 0
                            task_enemy = 0
                            destination = None
                            warp = 0
                        elif intercept_turns > INTERCEPT_MAX_TURNS:
                            reason = (
                                f"idle: interceptor: cancel intercept "
                                f"#{task_target_id}: "
                                f"{intercept_distance:.0f} ly is "
                                f"{intercept_turns} turns (limit "
                                f"{INTERCEPT_MAX_TURNS})"
                            )
                            mission = MISSION_EXPLORE
                            task_target_id = 0
                            task_target_owner = 0
                            task_enemy = 0
                            destination = None
                            warp = 0
                        else:
                            task_enemy = task_target_owner or 0
                            reason = (
                                f"idle: interceptor: {assignment.reason}: "
                                f"{intercept_distance:.0f} ly, "
                                f"{intercept_turns} turns"
                            )
                    elif assignment.role == "attacker":
                        mission = MISSION_KILL
                        task_target_id = assignment.target_id
                        task_target_owner = known_target_owner(
                            world, task_target_id
                        )
                        if world.is_friendly(task_target_owner):
                            # FIX-03: never attack a teammate.
                            reason = (
                                f"idle: attacker: cancel attack "
                                f"#{task_target_id}: "
                                f"{RACE_NAMES.get(task_target_owner, 'ally')} "
                                "is friendly"
                            )
                            mission = MISSION_EXPLORE
                            task_target_id = 0
                            task_target_owner = 0
                            task_enemy = 0
                            destination = None
                            warp = 0
                        else:
                            task_enemy = task_target_owner or enemy_owner
                    elif assignment.role == "sweeper":
                        mission = MISSION_MINE_SWEEP
                    elif assignment.role == "minelayer":
                        mission = MISSION_LAY_MINES
                    elif assignment.role == "colonizer":
                        # Travel by mission 1: mission 6 disassembles the
                        # ship on arrival (FIX-107).  ``colony_tasks``
                        # unloads the cargo on arrival instead.
                        mission = MISSION_EXPLORE
                        task_target_id = assignment.target_id
                    else:
                        mission = MISSION_EXPLORE
                    if not reason:
                        reason = f"idle: {assignment.role}: {assignment.reason}"

        # 1. Logistics: bring cargo to a world where it can be unloaded.
        if (
            destination is None
            and (entry.has_cargo or ship.col > 0)
            and nearest is not None
        ):
            candidate_warp = reachable(nearest[2])
            if candidate_warp > 0:
                destination, warp = nearest[2], candidate_warp
                reason = f"idle: logistics to {nearest[1].id}"
        # 2. Scouts explore before they defend: their whole job is coverage.
        if (
            destination is None
            and role.role == "scout"
            and scout is not None
            and not _empty_logistics_ship(world, ship.ID)
        ):
            candidate_warp = reachable(scout[2])
            if candidate_warp > 0:
                destination, warp = scout[2], candidate_warp
                reason = scout_reason
        # 3. Warships defend a reachable own world (never the one under
        #    them: that is distance 0 and freezes the ship at home).
        if destination is None and role.warship and nearest is not None:
            candidate_warp = reachable(nearest[2])
            if candidate_warp > 0:
                destination, warp = nearest[2], candidate_warp
                combat = combat_target(world, ship, 0, enemy_owner)
                if combat is not None:
                    mission = MISSION_KILL
                    task_target_id, task_enemy = combat
                    task_target_owner = known_target_owner(
                        world, task_target_id
                    )
                    reason = (
                        f"idle: defend {nearest[1].id}; reachable contact "
                        f"#{task_target_id}"
                    )
                else:
                    mission = MISSION_EXPLORE
                    reason = (
                        f"idle: defend {nearest[1].id}; no reachable "
                        "hostile contact"
                    )
        # 4. Any other ship scouts the nearest unknown map planet it can
        #    actually reach on the fuel on board.  A freighter/transport is
        #    never sent to scout a sector (strategy constraint
        #    C_NO_EMPTY_FREIGHTER_SCOUT): exploration is a scout job, and an
        #    empty freighter moving on mission 1 is exactly the banned cycle.
        if (
            destination is None
            and scout is not None
            and role.role not in ("transport", "freighter")
            and not _empty_logistics_ship(world, ship.ID)
        ):
            candidate_warp = reachable(scout[2])
            if candidate_warp > 0:
                destination, warp = scout[2], candidate_warp
                reason = scout_reason
        # 5. Patrol.  When the patrol point is beyond the fuel range, fly
        #    part-way toward it instead of staying put: the ship still
        #    moves (and scans) this turn and replans from a new position.
        #    The same freighter ban applies: a patrol is an explore cycle
        #    with another name.
        if (
            destination is None
            and role.role not in ("transport", "freighter")
            and not _empty_logistics_ship(world, ship.ID)
        ):
            point = _patrol_point(world, ship)
            candidate_warp = reachable(point)
            if candidate_warp > 0:
                destination, warp = point, candidate_warp
                reason = "idle: patrol"
            else:
                for fraction in (0.5, 0.25, 0.125, 0.0625):
                    step = (
                        round(position[0] + fraction * (point[0] - position[0])),
                        round(position[1] + fraction * (point[1] - position[1])),
                    )
                    candidate_warp = reachable(step)
                    # A patrol must never burn the last tank: keep enough
                    # fuel to fly back to a source or an own world.
                    if candidate_warp > 0 and fuel >= _partial_move_fuel(
                        world, ship, step, candidate_warp
                    ):
                        destination, warp = step, candidate_warp
                        reason = (
                            f"idle: patrol toward {point} (unreachable on "
                            f"fuel {fuel}; moving as far as fuel allows "
                            "while keeping the return reserve)"
                        )
                        break

        distance = (
            world.map.distance(position, destination)
            if destination is not None
            else None
        )

        # At a fuelled world, top up before leaving when the trip (with its
        # return reserve) does not fit in the tank.
        if (
            warp > 0
            and here is not None
            and refuel_here is None
            and planet_can_refuel(
                world,
                here,
                ship,
                paired_loads=paired_loads,
            )
            and fuel < tank
        ):
            _usage, reserve = trip_fuel(ship, distance, warp)
            if fuel < reserve:
                mission = MISSION_GATHER_FUEL
                destination = None
                warp = 0
                reason = f"idle: refuel at {here.id} before leaving"

        if warp == 0:
            destination = None
            # A ship with a little fuel is not safe: a full trip needs a
            # return reserve its tank cannot pay, so every move is refused
            # and it holds until it is dry.  If a source is reachable
            # one-way, fly there and refuel instead of reserving in place.
            low_fuel_hop: tuple[tuple[int, int], int, int, float] | None = None
            if (
                here is None
                and fuel >= 1
                and not _point_avoided(
                    parking_book, ship.ID, position
                )
            ):
                source = _nearest_fuel_planet(
                    world,
                    position,
                    ship=ship,
                    paired_loads=paired_loads,
                    queue=fuel_queue,
                )
                hop = (
                    _one_way_reach_warp(ship, source[0])
                    if source is not None
                    else 0
                )
                if source is not None and hop > 0:
                    low_fuel_hop = (source[2], hop, source[1].id, source[0])
            if (
                here is not None
                and refuel_here is None
                and planet_can_refuel(
                    world,
                    here,
                    ship,
                    paired_loads=paired_loads,
                    waive_reserve=fuel < 1,
                )
                and fuel < tank
            ):
                mission = MISSION_GATHER_FUEL
                reason = f"idle: refuel at {here.id}"
            elif fuel < 1:
                # A dry ship cannot fly to any source.  Do not re-issue the
                # same mission-11 hold every turn: take a useful non-combat
                # post (defender at an own world, scout in space) and leave
                # the refuelling to the tanker queue.  The reason names the
                # real bottleneck of the world under the ship.
                source = _nearest_fuel_planet(
                    world,
                    position,
                    ship=ship,
                    paired_loads=paired_loads,
                    queue=fuel_queue,
                    waive_reserve=True,
                )
                if here is not None:
                    task_role = "support" if role.terraforms else "defender"
                    task_target_id = here.id
                    refusal = planet_refuel_refusal(
                        world,
                        here,
                        ship,
                        paired_loads=paired_loads,
                        queue=fuel_queue,
                        waive_reserve=True,
                    )
                    role_name = "support" if role.terraforms else "defender"
                    reason = f"idle: dry {role_name} at #{here.id}"
                    if refusal:
                        reason += f": {refusal}"
                else:
                    # Keep the ship's own role: a freighter is never
                    # relabelled a scout by the idle pass (role contract,
                    # ATTENTION.md 3.6).  Only a real scout sweeps; a dry
                    # freighter/terraformer holds in space until refuelled.
                    task_role = role.role or "scout"
                    if role.terraforms:
                        task_role = "support"
                    if (
                        task_role == "scout"
                        and ship.col == 0
                        and not world.ships[ship.ID].has_cargo
                        and _sensor_sweep_useful(world, position, threats)
                        and not _sweep_blocked(
                            parking_book, ship.ID, position, world.turn
                        )
                        and not _point_avoided(
                            parking_book, ship.ID, position
                        )
                    ):
                        mission = MISSION_SENSOR_SWEEP
                        reason = "idle: dry scout sweeps in place"
                    else:
                        mission = 0
                        reason = (
                            f"idle: dry {task_role or 'ship'} holds in space"
                        )
                if source is not None:
                    reason += (
                        f"; nearest fuel source #{source[1].id} at "
                        f"{source[0]:.0f} ly"
                    )
            elif low_fuel_hop is not None:
                destination, warp, source_id, source_distance = low_fuel_hop
                mission = MISSION_GATHER_FUEL
                reason = (
                    f"idle: low fuel {fuel}; flying one-way to source "
                    f"#{source_id} at {source_distance:.0f} ly"
                )
            elif here is not None:
                # The world under the ship cannot give fuel (exhausted or
                # reserved): do not keep the hold there for the match --
                # fly to another reachable source when one exists.
                other = _nearest_fuel_planet(
                    world,
                    position,
                    ship=ship,
                    paired_loads=paired_loads,
                    queue=fuel_queue,
                    exclude={here.id},
                    waive_reserve=fuel < 1,
                )
                hop = (
                    _travel_warp(ship, other[0], urgent=False)
                    if other is not None
                    else 0
                )
                if other is not None and hop > 0:
                    mission = MISSION_GATHER_FUEL
                    destination = other[2]
                    warp = hop
                    reason = (
                        f"idle: #{here.id} cannot refuel; moving to fuel "
                        f"source #{other[1].id} at {other[0]:.0f} ly"
                    )
                else:
                    # Deliberate garrison: at an own world with fuel, but no
                    # scout/logistics/patrol destination is reachable.  The
                    # reason names the constraint so a repeated stay is
                    # auditable instead of a silent freeze (FIX-101).
                    combat = combat_target(
                        world, ship, 0, enemy_owner, engaged_only=True
                    )
                    if (
                        combat is not None
                        and role.warship
                        and not _is_support_role(role)
                    ):
                        mission = MISSION_KILL
                        task_target_id, task_enemy = combat
                        task_target_owner = known_target_owner(
                            world, task_target_id
                        )
                        reason = (
                            f"idle: garrison planet #{here.id}: no reachable "
                            f"scout/logistics/patrol target on fuel {fuel}; "
                            f"contact #{task_target_id} at the planet: "
                            f"primary enemy {task_enemy}"
                        )
                    else:
                        mission = 0 if _is_support_role(role) else MISSION_EXPLORE
                        if _is_support_role(role):
                            task_role = "garrison"
                        else:
                            task_role = role.role
                        reason = (
                            f"idle: garrison planet #{here.id}: no reachable "
                            f"scout/logistics/patrol target on fuel {fuel}; "
                            + (
                                "support hull holds station"
                                if _is_support_role(role)
                                else (
                                    "no contact at the planet: no primary enemy"
                                    if combat is None
                                    else "the hull is not a combat ship: hold "
                                    "instead of attacking"
                                )
                            )
                        )
            elif role.warship:
                combat = combat_target(
                    world, ship, 0, enemy_owner, engaged_only=True
                )
                if (
                    combat is not None
                    and not _is_support_role(role)
                    and role.role != "scout"
                ):
                    mission = MISSION_KILL
                    task_target_id, task_enemy = combat
                    task_target_owner = known_target_owner(
                        world, task_target_id
                    )
                    reason = (
                        f"idle: no reachable destination on fuel {fuel}; "
                        f"contact #{task_target_id} here: primary enemy "
                        f"{task_enemy}"
                    )
                else:
                    if _is_support_role(role):
                        mission = 0
                        task_role = "garrison"
                        reason = (
                            f"idle: no reachable destination on fuel {fuel}; "
                            "support hull holds station"
                        )
                    else:
                        mission = MISSION_EXPLORE
                        task_role = role.role
                        reason = (
                            f"idle: no reachable destination on fuel {fuel} "
                            + (
                                "and no contact here: holding station "
                                "without a primary enemy"
                                if combat is None
                                else "and the scout does not engage: "
                                "explore instead"
                            )
                        )
            else:
                blocked = _sweep_blocked(
                    parking_book, ship.ID, position, world.turn
                ) or _point_avoided(parking_book, ship.ID, position)
                if (
                    ship.col == 0
                    and not world.ships[ship.ID].has_cargo
                    and not blocked
                    and _sensor_sweep_useful(world, position, threats)
                ):
                    mission = MISSION_SENSOR_SWEEP
                    reason = (
                        f"idle: sensor sweep in place (no reachable "
                        f"destination on fuel {fuel}; unknown sector or "
                        "contact in range)"
                    )
                else:
                    # Nothing to sweep: an honest reserve order with the
                    # real constraint beats a mission 5 that never moves
                    # (the parking rotation moves the ship after a timeout).
                    mission = MISSION_EXPLORE
                    reason = (
                        f"idle: reserve in place (no reachable destination "
                        f"on fuel {fuel}; "
                        + (
                            "sensor sweep cooldown at this point)"
                            if blocked
                            else "nothing to sweep nearby)"
                        )
                    )

        if mission in (MISSION_KILL, MISSION_INTERCEPT) and not (
            combat_task_allowed(
                world,
                ship,
                task_target_id,
                task_enemy,
                engaged_only=warp == 0,
            )
        ):
            # FIX-02: one last choke point for every branch above -- no KILL
            # or INTERCEPT without fuel and a known reachable target.  A dry
            # ship holds instead of re-entering mission 11: the tanker queue
            # already sees it and the rotation must be able to change it.
            mission = MISSION_EXPLORE
            task_target_id = 0
            task_enemy = 0
            task_target_owner = 0
            reason = f"{reason}; combat target not confirmed: explore instead"

        load: dict[int, int] = {}
        planet_load: dict[int, int] = {}
        load_planet = 0
        if refuel_here is not None:
            if warp > 0 and destination is not None:
                leg = world.map.distance(position, destination)
                target, usage, margin = _one_way_fuel_target(
                    original_ship, leg, warp, cap=tank
                )
                wanted = min(tank, max(original_fuel, target, usage + margin))
                granted = min(
                    max(0, wanted - original_fuel), refuel_available
                )
                if granted > 0:
                    actual = original_fuel + granted
                    affordable = _travel_warp(
                        replace(original_ship, eleN=actual),
                        leg,
                        urgent=True,
                        one_way=True,
                    )
                    if affordable > 0:
                        warp = min(warp, affordable)
                        load = {expansion_rules.SHIP_CARGO_FUEL: actual}
                        planet_load = {
                            PLANET_CARGO_N: refuel_available - granted
                        }
                        load_planet = refuel_here.id
                        reason = (
                            f"{reason}; load {granted} kt fuel at "
                            f"#{refuel_here.id} (route {int(leg)} ly at "
                            f"warp {warp}, not a full tank)"
                        )
                    else:
                        warp = 0
                        destination = None
            if warp <= 0:
                destination = None
                if mission == MISSION_GATHER_FUEL:
                    mission = MISSION_EXPLORE
                reason = (
                    f"{reason}; no payable leg from #{refuel_here.id}: "
                    "hold with mission 1 instead of a mission-11 beam-up"
                )
        if warp > 0 and mission == 0:
            # A ship that really moves this turn is not on a hold: keep the
            # mission consistent with the speed/waypoint (a moving support
            # hull is refuelling for its leg, not garrisoning).
            mission = MISSION_EXPLORE
            if role.terraforms or _is_support_role(role):
                task_role = "support"
            elif _first_wave_hull(ship):
                task_role = "scout"
        final_role = task_role or (
            "support" if role.terraforms else role.role
        )
        contract_role = ""
        if contracts is not None:
            getter = getattr(contracts, "get", None)
            contract = getter(ship.ID) if callable(getter) else None
            contract_role = str(getattr(contract, "role", "") or "")
        if (
            contract_role
            in (
                ship_contracts.ROLE_FIRST_WAVE_SCOUT,
                ship_contracts.ROLE_SCOUT,
            )
            and _first_wave_hull(ship)
            and final_role
            in ("freighter", "transport", "logistics", "colonizer")
        ):
            # The contract says this light hull is a scout: a hold or a
            # colony leg is a scout task, not a freighter cargo run.  The
            # cargo checks of the contract still judge the hold itself.
            final_role = "scout"
        result.append(
            ShipTask(
                ship_id=ship.ID,
                role=final_role,
                mission=mission,
                waypoint=destination,
                target_id=task_target_id,
                enemy=(
                    task_enemy
                    if mission in (MISSION_KILL, MISSION_INTERCEPT)
                    else 0
                ),
                speed=warp,
                reason=reason,
                target_owner=task_target_owner,
                load=load,
                planet_load=planet_load,
                load_planet=load_planet,
            )
        )
    if wave_holds:
        # Drop a stationary fallback for a wave ship: the wave stop already
        # in the task list still drops its colonist and beams the fuel it is
        # standing on.  A fallback that moves the ship keeps precedence.
        result = [
            task
            for task in result
            if not (
                task.ship_id in wave_holds
                and task.waypoint is None
                and task.speed == 0
            )
        ]
    return result


# ---------------------------------------------------------------------------
# Expansion tasks (expert E7)
# ---------------------------------------------------------------------------
def _loaded_virtual_ship(ship: Ship, load: Mapping[int, int] | None) -> Ship:
    """Ship with planned cargo applied (mass-only fields).

    Fuel (0x0B) is intentionally not applied here: callers compute the
    fuel target with a fixed point that already accounts for fuel mass.
    Credits have no mass in the PHost formula but are kept for completeness.
    """
    if not load:
        return ship
    changes: dict[str, int] = {}
    mapping = {
        expansion_rules.SHIP_CARGO_COLONISTS: "col",
        expansion_rules.SHIP_CARGO_SUPPLIES: "eleS",
        expansion_rules.SHIP_CARGO_T: "eleT",
        expansion_rules.SHIP_CARGO_D: "eleD",
        expansion_rules.SHIP_CARGO_M: "eleM",
        expansion_rules.SHIP_CARGO_CREDITS: "cash",
        0x11: "fish",
    }
    for code, attr in mapping.items():
        if code in load:
            changes[attr] = max(0, int(load[code]))
    if not changes:
        return ship
    return replace(ship, **changes)


def _one_way_fuel_target(
    base: Ship,
    distance: float,
    warp: int,
    *,
    cap: int,
) -> tuple[int, int, int]:
    """(target, usage, margin_kt) for a one-way leg on *base* ship.

    Uses fixed-point iteration so the fuel mass itself is included.
    """
    return _plan_one_way_target(base, distance, warp, margin=0.2, cap=cap)


def _expansion_speed(
    world: World,
    ship: Ship,
    distance: float | None,
    home: WorldPlanet | None,
    *,
    one_way: bool,
    cargo_ship: Ship | None = None,
) -> tuple[int, int]:
    """(warp, absolute fuel target) for an expansion trip.

    The warp follows E5 (best possible time, at most warp 9); the fuel
    target is the burn plus ~20 % for a one-way scouting/colonisation run,
    or the full return reserve for logistics.  Fuel is only requested up to
    what the planet can actually give.

    When *cargo_ship* is provided, burn is computed for that ship (planned
    cargo already applied) so fuel covers the loaded mass, not an empty hull.
    """
    if distance is None or distance <= 1:
        return 0, ship.eleN
    base = cargo_ship or ship
    ideal = expansion_rules.warp_for_distance(distance)
    tank = fuel_tank(ship)
    home_available = 0
    if home is not None and world.planet_has_fuel(home):
        home_available = max(0, home.mined("N"))
    # Absolute cap on fuel that can end up on board this turn.
    cap = min(tank, ship.eleN + home_available)
    if home is None or not world.planet_has_fuel(home):
        # No fuel source here: never order fuel out of thin air.
        cap = min(tank, ship.eleN)

    def target_for_warp(warp: int) -> int:
        if warp <= 0:
            return ship.eleN
        if one_way:
            target, usage, margin_kt = _one_way_fuel_target(
                base, distance, warp, cap=tank
            )
            wanted = max(target, usage + margin_kt)
            return min(tank, max(ship.eleN, wanted))
        usage, reserve = trip_fuel(base, distance, warp)
        return min(tank, max(ship.eleN, reserve))

    if not ideal:
        return 0, ship.eleN

    # Prefer minimum turns (ideal warp), then cheaper warp. If the ideal
    # loaded trip is not payable with available fuel, lower warp until one is.
    chosen_warp = 0
    chosen_target = ship.eleN
    for warp in range(ideal, MIN_MOVING_WARP - 1, -1):
        wanted = target_for_warp(warp)
        if wanted <= cap:
            # Ensure the selected warp is actually payable with wanted fuel.
            probe = replace(base, eleN=max(base.eleN, wanted))
            payable = _travel_warp(probe, distance, urgent=True, one_way=one_way)
            if payable >= MIN_MOVING_WARP:
                # Do not fly faster than ideal (E5).
                payable = min(payable, ideal)
                # Recompute target for the actual payable warp.
                actual_target = target_for_warp(payable)
                if actual_target <= cap:
                    chosen_warp = payable
                    chosen_target = actual_target
                    break
            # If not payable at this warp, try lower warp.
            continue
        # wanted > cap: maybe a lower warp needs less fuel.
        continue

    if chosen_warp <= 0:
        # Last resort: can we move at all with current fuel only?
        probe = replace(base, eleN=ship.eleN)
        payable = _travel_warp(probe, distance, urgent=True, one_way=one_way)
        if payable >= MIN_MOVING_WARP:
            payable = min(payable, ideal)
            needed = target_for_warp(payable)
            if needed <= ship.eleN:
                return payable, ship.eleN
        return 0, ship.eleN

    # Never request more than planet can actually give.
    chosen_target = min(chosen_target, cap)
    return chosen_warp, chosen_target


def _fuel_load(ship: Ship, fuel_target: int) -> dict[int, int]:
    if fuel_target > ship.eleN:
        return {expansion_rules.SHIP_CARGO_FUEL: fuel_target}
    return {}


def _paired_fuel_load(
    ship: Ship, fuel_target: int, planet: WorldPlanet | None
) -> dict[int, int]:
    """Fuel load only when *planet* can pay for it in the same turn.

    A ``0x0B`` order is absolute: PHost sets the ship's fuel to the value
    and takes the difference from the planet in orbit.  Without a planet
    (or away from one of ours) there is nothing to debit, so PHost creates
    the fuel -- ``kt neutronium materialized on ship`` -- and drops the
    whole turn as RED.  A ship in deep space must fly on the fuel it has.
    """
    if planet is None or planet.owner != ship.pNum:
        return {}
    position = planet.position
    if position is None or (ship.xShip, ship.yShip) != position:
        return {}
    return _fuel_load(ship, fuel_target)


#: Planet cargo orders paired with a ship load.  Writing both sides in the
#: same turn is what stops PHost from flagging the transfer as
#: "materialized" (a RED turn).
PLANET_CARGO_N = 0x19
PLANET_CARGO_COLONISTS = 0x1D
PLANET_CARGO_SUPPLIES = 0x1E
PLANET_CARGO_CREDITS = 0x1F


def _planet_cargo_value(
    economy: EconomyPlan | None, home: WorldPlanet, code: int, default: int
) -> int:
    plan = economy.planet(home.id) if economy is not None else None
    if plan is not None and code in plan.cargo:
        return plan.cargo[code]
    return default


def _planet_unloads(
    economy: EconomyPlan | None, planet_id: int, skip: set[int]
) -> tuple[int, int]:
    """Colonists/supplies other ships beam down on *planet_id* this turn."""
    colonists = supplies = 0
    if economy is not None:
        for ship_plan in economy.ships:
            if ship_plan.ship_id in skip:
                continue
            if ship_plan.unload_planet != planet_id:
                continue
            colonists += ship_plan.unload.get("Col", 0)
            supplies += ship_plan.unload.get("S", 0)
    return colonists, supplies


def expansion_tasks(
    world: World,
    plan,
    economy: EconomyPlan | None = None,
    builds=(),
    reserved: set[int] | None = None,
    assignments: dict[int, RoleAssignment] | None = None,
    contracts=None,
) -> list[ShipTask]:
    """Turn an :class:`ExpansionPlan` into ship tasks.

    Freighter runs come first (they carry the colonists), then recalls and
    scout sectors.  A ship gets at most one task; sectors whose scout has no
    fuel are left to the idle pass, which sends it to a fuel source.  For a
    freighter load the matching planet cargo orders are generated too, so
    the host sees a transfer and not cargo appearing from nowhere.  *builds*
    are the hull orders of the same turn: their cargo is paid before the
    load, so the planet values start from what the build leaves.
    """
    tasks: list[ShipTask] = []
    used: set[int] = set()
    missions = tuple(getattr(plan, "missions", ()))
    mission_ships = {mission.ship_id for mission in missions}
    reserved = set(reserved or ())

    def expansion_blocked(ship_id: int) -> bool:
        # FIX-106: expansion never silently takes a ship the allocator
        # reserved for support/Hisss/combat/refuel/garrison duty.  The
        # idle pass then tasks it by its assigned role, with the reason
        # logged there; the expansion plan itself was already built with
        # the preliminary reservations, so this is only a safety net.
        if not assignments:
            return False
        assignment = assignments.get(ship_id)
        return assignment is not None and assignment.role not in (
            "scout",
            "colonizer",
            "logistics",
        )
    build_cargo = {
        (build.planet_id, code): value
        for build in builds
        for code, value in getattr(build, "cargo", {}).items()
    }

    def planet_base(
        home: WorldPlanet, code: int, default: int
    ) -> int:
        if (home.id, code) in build_cargo:
            return build_cargo[(home.id, code)]
        return _planet_cargo_value(economy, home, code, default)
    # Running planet cargo values: several ships may load from the same
    # planet in one turn, and every order carries the absolute value, so the
    # last order must already include all earlier loads.  One counter per
    # (planet, cargo code) is shared by every load, including fuel: the
    # second ship may only take what the first one left.
    remaining: dict[tuple[int, int], int] = {}

    def planet_available(
        planet: WorldPlanet, code: int, base: int, *, bonus: int = 0
    ) -> int:
        """Stock still available for *code*, initialised from the plan."""
        key = (planet.id, code)
        if key not in remaining:
            available = max(0, base + bonus)
            if code == PLANET_CARGO_N:
                # Leave neutronium for a reserved Hissssss ship in orbit:
                # its racial mission needs at least one kt of fuel (E3).
                if any(
                    ship_id in reserved
                    and world.ships[ship_id].position == planet.position
                    for ship_id in reserved
                    if ship_id in world.ships
                ):
                    available = max(0, available - min(available, 100))
            remaining[key] = available
        return remaining[key]

    def planet_take(
        planet: WorldPlanet,
        code: int,
        base: int,
        wanted: int,
        *,
        bonus: int = 0,
    ) -> int:
        """Grant at most what is left and remember the new planet value."""
        key = (planet.id, code)
        available = planet_available(planet, code, base, bonus=bonus)
        granted = min(max(0, wanted), available)
        remaining[key] = available - granted
        return granted

    for mission in missions:
        if mission.ship_id in used or mission.ship_id not in world.ships:
            continue
        if expansion_blocked(mission.ship_id):
            continue
        ship = world.ships[mission.ship_id].ship
        home = world.planet(mission.home_planet_id)
        distance = world.map.distance(
            (ship.xShip, ship.yShip), mission.waypoint
        )
        planned_load = dict(mission.load)
        loaded_ship = _loaded_virtual_ship(ship, planned_load)
        warp, fuel = _expansion_speed(
            world,
            ship,
            distance,
            home,
            one_way=True,
            cargo_ship=loaded_ship,
        )
        if warp == 0:
            if (
                home is not None
                and world.planet_has_fuel(home)
                and ship.eleN < fuel_tank(ship)
            ):
                used.add(mission.ship_id)
                tasks.append(
                    ShipTask(
                        ship_id=mission.ship_id,
                        role="freighter",
                        mission=MISSION_GATHER_FUEL,
                        waypoint=None,
                        target_id=0,
                        enemy=0,
                        speed=0,
                        reason=f"load fuel at {home.id} before colonising",
                        rule_refs=("expert:E7", "expert:E1"),
                    )
                )
            continue
        used.add(mission.ship_id)
        load = dict(planned_load)
        planet_load: dict[int, int] = {}

        # Pair fuel with the home planet (same turn).  The target is computed
        # for the loaded mass; if the planet cannot pay it, recompute warp for
        # the actually available fuel on the loaded ship (never fly dry).
        fuel_wanted = max(0, fuel - ship.eleN)
        fuel_granted = 0
        if home is not None and fuel_wanted > 0:
            base = planet_base(home, PLANET_CARGO_N, home.mined("N"))
            available = planet_available(home, PLANET_CARGO_N, base)
            offered = min(fuel_wanted, available)
            actual_fuel = ship.eleN + offered
            if offered < fuel_wanted:
                # Recompute warp for actually available fuel with loaded mass.
                probe = replace(loaded_ship, eleN=actual_fuel)
                warp2 = _travel_warp(probe, distance, urgent=True, one_way=True)
                ideal = expansion_rules.warp_for_distance(distance)
                if warp2 and ideal:
                    warp2 = min(warp2, ideal)
                warp = warp2
                if warp <= 0:
                    continue
                burn = _one_way_loaded_usage(loaded_ship, distance, warp, actual_fuel)
                if burn > actual_fuel:
                    found = 0
                    for w in range(min(warp, 9), MIN_MOVING_WARP - 1, -1):
                        b = _one_way_loaded_usage(
                            loaded_ship, distance, w, actual_fuel
                        )
                        if b <= actual_fuel:
                            found = w
                            break
                    if found <= 0:
                        continue
                    warp = found
                    burn = _one_way_loaded_usage(
                        loaded_ship, distance, warp, actual_fuel
                    )
                # Do not load more fuel than needed for the chosen warp, but
                # keep at least the burn+margin target when affordable.
                needed = max(
                    burn,
                    _one_way_fuel_target(loaded_ship, distance, warp, cap=fuel_tank(ship))[0],
                )
                offered = min(offered, max(0, needed - ship.eleN))
                actual_fuel = ship.eleN + offered
            fuel_granted = planet_take(
                home, PLANET_CARGO_N, base, offered
            )
            actual_fuel = ship.eleN + fuel_granted
        else:
            actual_fuel = ship.eleN
        # Final safety: never issue a moving task that cannot pay loaded burn.
        if warp > 0 and distance is not None and distance > 1:
            burn = _one_way_loaded_usage(loaded_ship, distance, warp, actual_fuel)
            if burn > actual_fuel:
                found = 0
                for w in range(min(warp, 9), MIN_MOVING_WARP - 1, -1):
                    b = _one_way_loaded_usage(loaded_ship, distance, w, actual_fuel)
                    if b <= actual_fuel:
                        found = w
                        break
                if found <= 0:
                    continue
                warp = found
        if actual_fuel > ship.eleN:
            load[expansion_rules.SHIP_CARGO_FUEL] = actual_fuel
        if home is not None and fuel_wanted > 0:
            planet_load[PLANET_CARGO_N] = remaining[(home.id, PLANET_CARGO_N)]

        if home is not None:
            unload_col, unload_sup = _planet_unloads(
                economy, home.id, mission_ships
            )
            if expansion_rules.SHIP_CARGO_COLONISTS in load:
                base = planet_base(
                    home, PLANET_CARGO_COLONISTS, home.colonists
                )
                granted = planet_take(
                    home,
                    PLANET_CARGO_COLONISTS,
                    base,
                    load[expansion_rules.SHIP_CARGO_COLONISTS] - ship.col,
                    bonus=unload_col,
                )
                load[expansion_rules.SHIP_CARGO_COLONISTS] = ship.col + granted
                planet_load[PLANET_CARGO_COLONISTS] = remaining[
                    (home.id, PLANET_CARGO_COLONISTS)
                ]
            if expansion_rules.SHIP_CARGO_SUPPLIES in load:
                base = planet_base(
                    home, PLANET_CARGO_SUPPLIES, home.supplies
                )
                granted = planet_take(
                    home,
                    PLANET_CARGO_SUPPLIES,
                    base,
                    load[expansion_rules.SHIP_CARGO_SUPPLIES] - ship.eleS,
                    bonus=unload_sup,
                )
                load[expansion_rules.SHIP_CARGO_SUPPLIES] = ship.eleS + granted
                planet_load[PLANET_CARGO_SUPPLIES] = remaining[
                    (home.id, PLANET_CARGO_SUPPLIES)
                ]
            if expansion_rules.SHIP_CARGO_CREDITS in load:
                base = planet_base(
                    home, PLANET_CARGO_CREDITS, home.credits
                )
                granted = planet_take(
                    home,
                    PLANET_CARGO_CREDITS,
                    base,
                    load[expansion_rules.SHIP_CARGO_CREDITS] - ship.cash,
                )
                load[expansion_rules.SHIP_CARGO_CREDITS] = ship.cash + granted
                planet_load[PLANET_CARGO_CREDITS] = remaining[
                    (home.id, PLANET_CARGO_CREDITS)
                ]
        # Travel with mission 1, not 6: PHost's colonize mission
        # disassembles the ship on arrival (``Colonizing`` formula), so a
        # freighter sent to develop or resupply a colony would be scrapped
        # on its first run.  The cargo lands with a normal transfer on
        # arrival instead (``colony_tasks`` handles the unload; the RST
        # waypoint keeps the target between turns).
        tasks.append(
            ShipTask(
                ship_id=mission.ship_id,
                role="freighter",
                mission=MISSION_EXPLORE,
                waypoint=mission.waypoint,
                target_id=mission.target_planet_id,
                enemy=0,
                speed=warp,
                reason=mission.reason,
                load=load,
                planet_load=planet_load,
                load_planet=mission.home_planet_id,
                fcode=(
                    home.planet.fcode
                    if home is not None and ship.fcode != home.planet.fcode
                    else None
                ),
                rule_refs=("expert:E7", "heuristic:target-ranking"),
            )
        )

    for recall in getattr(plan, "recalls", ()):
        if recall.ship_id in used or recall.ship_id not in world.ships:
            continue
        if expansion_blocked(recall.ship_id):
            continue
        assignment = (assignments or {}).get(recall.ship_id)
        if assignment is not None and assignment.role == "scout":
            # A hull assigned to scout work must not be recalled as a
            # freighter: the scout contract allows scout tasks only, and the
            # sector route below is the real job.
            continue
        if contracts is not None:
            contract = contracts.get(recall.ship_id)
            if contract is not None and contract.role in (
                ship_contracts.ROLE_FIRST_WAVE_SCOUT,
                ship_contracts.ROLE_SCOUT,
            ):
                # The assignment may disagree (colonizer/logistics), but the
                # contract is the persistent commitment: a scout is never
                # recalled for a freighter run.
                continue
        ship = world.ships[recall.ship_id].ship
        load_planet = getattr(recall, "load_planet_id", 0) or 0
        source = world.planet(load_planet) if load_planet else None
        recall_load = dict(getattr(recall, "load", {}) or {})
        # Account for cargo mass already planned on the recall (minerals etc.).
        loaded_ship = _loaded_virtual_ship(ship, recall_load)
        warp, fuel = _expansion_speed(
            world,
            ship,
            recall.distance,
            source,
            one_way=True,
            cargo_ship=loaded_ship,
        )
        if warp == 0:
            continue
        used.add(recall.ship_id)
        load = _paired_fuel_load(ship, fuel, source)
        load.update(recall_load)
        planet_load: dict[int, int] = {}
        fcode = None
        if load_planet and economy is not None:
            source = world.planet(load_planet)
            if source is not None:
                if expansion_rules.SHIP_CARGO_FUEL in load:
                    base = planet_base(
                        source, PLANET_CARGO_N, source.mined("N")
                    )
                    granted = planet_take(
                        source,
                        PLANET_CARGO_N,
                        base,
                        load[expansion_rules.SHIP_CARGO_FUEL] - ship.eleN,
                    )
                    load[expansion_rules.SHIP_CARGO_FUEL] = ship.eleN + granted
                    planet_load[PLANET_CARGO_N] = remaining[
                        (source.id, PLANET_CARGO_N)
                    ]
                stock_default = {
                    expansion_rules.PLANET_CARGO_T: source.mined("T"),
                    expansion_rules.PLANET_CARGO_D: source.mined("D"),
                    expansion_rules.PLANET_CARGO_M: source.mined("M"),
                    expansion_rules.PLANET_CARGO_CREDITS: source.credits,
                }
                cargo_ship = {
                    expansion_rules.PLANET_CARGO_T: (
                        expansion_rules.SHIP_CARGO_T, "eleT"
                    ),
                    expansion_rules.PLANET_CARGO_D: (
                        expansion_rules.SHIP_CARGO_D, "eleD"
                    ),
                    expansion_rules.PLANET_CARGO_M: (
                        expansion_rules.SHIP_CARGO_M, "eleM"
                    ),
                    expansion_rules.PLANET_CARGO_CREDITS: (
                        expansion_rules.SHIP_CARGO_CREDITS, "cash"
                    ),
                }
                for code, wanted_value in (
                    getattr(recall, "planet_load", {}) or {}
                ).items():
                    base = planet_base(
                        source, code, stock_default.get(code, 0)
                    )
                    granted = planet_take(
                        source, code, base, base - wanted_value
                    )
                    planet_load[code] = remaining[(source.id, code)]
                    ship_code, attr = cargo_ship.get(code, (0, ""))
                    if ship_code and attr:
                        load[ship_code] = getattr(ship, attr) + granted
                if ship.fcode != source.planet.fcode:
                    fcode = source.planet.fcode
        tasks.append(
            ShipTask(
                ship_id=recall.ship_id,
                role="freighter",
                mission=MISSION_EXPLORE,
                waypoint=recall.waypoint,
                target_id=recall.home_planet_id,
                enemy=0,
                speed=warp,
                reason=recall.reason,
                load=load,
                planet_load=planet_load,
                load_planet=load_planet,
                fcode=fcode,
                rule_refs=("expert:E7", "heuristic:freighter-recall"),
            )
        )

    for route in getattr(plan, "routes", ()):
        leg = route.first_leg
        if leg is None or route.ship_id in used:
            continue
        if expansion_blocked(route.ship_id):
            continue
        if route.ship_id not in world.ships:
            continue
        ship = world.ships[route.ship_id].ship
        home = world.own_planet_at((ship.xShip, ship.yShip))
        leg_fuel = plan_leg_fuel(
            world, ship, leg.distance, world.planet(leg.planet_id), home=home
        )
        warp, fuel = leg_fuel.warp, leg_fuel.fuel_target
        if warp == 0:
            continue
        used.add(route.ship_id)
        load = _paired_fuel_load(ship, fuel, home)
        planet_load: dict[int, int] = {}
        reason = f"{route.reason}; {leg_fuel.reason}"
        if home is not None and expansion_rules.SHIP_CARGO_FUEL in load:
            base = planet_base(home, PLANET_CARGO_N, home.mined("N"))
            granted = min(
                max(0, load[expansion_rules.SHIP_CARGO_FUEL] - ship.eleN),
                planet_available(home, PLANET_CARGO_N, base),
            )
            actual_warp = _travel_warp(
                replace(ship, eleN=ship.eleN + granted),
                leg.distance,
                urgent=True,
                # A confirmed refuel or a one-way load (unscouted/neutral
                # target) needs no return reserve for the warp choice.
                one_way=(
                    leg_fuel.refuel
                    or leg_fuel.fuel_target <= leg_fuel.one_way
                ),
            )
            if actual_warp == 0:
                continue
            if granted <= 0:
                del load[expansion_rules.SHIP_CARGO_FUEL]
            else:
                load[expansion_rules.SHIP_CARGO_FUEL] = ship.eleN + granted
                planet_take(home, PLANET_CARGO_N, base, granted)
                planet_load[PLANET_CARGO_N] = remaining[
                    (home.id, PLANET_CARGO_N)
                ]
            # Keep speed/reason consistent with the actual warp after load.
            if actual_warp != warp:
                warp = actual_warp
                turns = int(math.ceil(leg.distance / float(warp * warp)))
                reason = (
                    f"{route.reason}; {leg_fuel.reason}; "
                    f"actual warp {warp} after loading ({turns} turn(s))"
                )
        # Final safety: if load makes planned warp unaffordable, lower consistently.
        planned_load = load.get(expansion_rules.SHIP_CARGO_FUEL, ship.eleN) - ship.eleN
        burn = fuel_usage(
            ship,
            min(leg.distance, warp * warp) if warp > 0 else leg.distance,
            warp,
            extra_fuel=max(0, planned_load),
        )
        available_fuel = ship.eleN + max(0, planned_load)
        if warp > 0 and burn > available_fuel:
            safe = _travel_warp(
                replace(ship, eleN=available_fuel),
                leg.distance,
                urgent=True,
                one_way=(
                    leg_fuel.refuel
                    or leg_fuel.fuel_target <= leg_fuel.one_way
                ),
            )
            if safe == 0:
                continue
            warp = safe
            turns = int(math.ceil(leg.distance / float(warp * warp)))
            reason = (
                f"{route.reason}; {leg_fuel.reason}; "
                f"actual warp {warp} after load mass check ({turns} turn(s))"
            )
        tasks.append(
            ShipTask(
                ship_id=route.ship_id,
                role="scout",
                mission=MISSION_EXPLORE,
                waypoint=leg.position,
                target_id=leg.planet_id,
                enemy=0,
                speed=warp,
                reason=reason,
                load=load,
                planet_load=planet_load,
                load_planet=home.id if home is not None else 0,
                fcode=(
                    home.planet.fcode
                    if home is not None
                    and load
                    and ship.fcode != home.planet.fcode
                    else None
                ),
                rule_refs=("expert:E7", "heuristic:sector-coverage"),
            )
        )
    return tasks


def refuel_base_ids(world: World, tasks=()) -> list[int]:
    """Bases that should run mission 1 (refuel ships) this turn.

    Ships that stay on a race-specific mission (Lizard Hissssss) are not
    refuelled: they do not move, and the planet's neutronium is better
    spent on ships that do.

    A base is also skipped when a task already loads fuel from that
    planet with paired TRN cargo orders this turn: the host-side refuel
    draws the same stock a second way and PHost flags the difference
    materialized/vanished (seed 201 after-fix sandbox, race 6 ship 12:
    "20 kt neutronium materialized on ship 12", turn ignored).

    The expansion reserve is kept for ships that still have fuel; a dry
    hull in orbit may take the last neutronium (defence before expansion),
    the same waiver as the fuel-wait path.
    """
    special = {
        task.ship_id
        for task in tasks
        if task.mission == MISSION_SPECIAL
    }
    fuel_loaded_planets = {
        task.load_planet
        for task in tasks
        if task.load_planet
        and PLANET_CARGO_N in (getattr(task, "planet_load", None) or {})
    }
    ids: list[int] = []
    for planet in world.owned_planets:
        if not planet.has_base or not world.planet_has_fuel(planet):
            continue
        if planet.id in fuel_loaded_planets:
            continue
        position = planet.position or world.map.planet_position(planet.id)
        if position is None:
            continue
        orbiting = [
            ship.ship
            for ship in world.owned_ships
            if (ship.ship.xShip, ship.ship.yShip) == position
            and ship.ship.ID not in special
            and ship.ship.eleN < fuel_tank(ship.ship)
        ]
        if not orbiting:
            continue
        # The base mission refuels every ship in orbit, so it also fills the
        # dry warships and drains the last neutronium expansion ships need.
        # Keep the reserve for expansion ships -- except for a dry hull:
        # defence comes before expansion, the same waiver as the fuel-wait
        # path.  A ship that still has fuel never gets the last stock.
        if planet.mined("N") < FUEL_PLANET_RESERVE and not any(
            ship.eleN < 1 for ship in orbiting
        ):
            continue
        ids.append(planet.base.baseID)
    return ids


def fuel_load_tasks(
    world: World,
    tasks,
    *,
    reserve: int = FUEL_PLANET_RESERVE,
    queue: dict[int, int] | None = None,
) -> list[ShipTask]:
    """Attach paired load orders to a stationary fuel gather at a source.

    A mission-11 hold at an own fuelled planet without a ``0x0B`` load does
    nothing: the ship waits while the neutronium sits on the surface (the
    source-hold-no-load pattern).  Every such task gets the two halves of
    one transfer -- the absolute ship fuel (``0x0B``) and the planet's
    remaining stock (``0x19``) -- so PHost moves the fuel instead of
    flagging it as materialized.  A dry ship may take the last neutronium
    (the expansion reserve is waived); a fuelled one keeps the reserve.
    The planet stock is tracked across ships, so two loads from one world
    never promise the same kt twice.  A hold that cannot load keeps its
    order but its reason names the bottleneck (surface, reserve, queue).
    """
    remaining: dict[int, int] = {}
    paired: set[int] = set()
    for task in tasks:
        planet_id = getattr(task, "load_planet", 0)
        values = getattr(task, "planet_load", None) or {}
        if planet_id and PLANET_CARGO_N in values:
            paired.add(planet_id)
            remaining[planet_id] = min(
                remaining.get(planet_id, values[PLANET_CARGO_N]),
                values[PLANET_CARGO_N],
            )
    result: list[ShipTask] = []
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        if (
            entry is None
            or task.mission != MISSION_GATHER_FUEL
            or task.speed != 0
            or task.waypoint is not None
            or task.load
            or task.planet_load
            or task.fuel_target is not None
        ):
            result.append(task)
            continue
        ship = entry.ship
        here = world.own_planet_at((ship.xShip, ship.yShip))
        if here is None:
            result.append(task)
            continue
        surface = max(0, here.mined("N"))
        stock = remaining.get(here.id, surface)
        floor = 0 if ship.eleN < 1 else reserve
        room = max(0, fuel_tank(ship) - ship.eleN)
        granted = min(room, max(0, stock - floor))
        waived = False
        if granted <= 0 and room > 0 and stock > 0 and floor > 0:
            # The expansion reserve is the only reason this hold cannot
            # load: a ship already parked on the source must not wait
            # forever next to the neutronium it was sent for.  Take the
            # stock; the reserve still applies to every other ship.
            granted = min(room, stock)
            floor = 0
            waived = True
        if granted <= 0:
            waiting = queue.get(here.id, 0) if queue is not None else 0
            potential = fuel_potential(here)
            detail = (
                f"{stock} kt left after this turn's loads "
                f"(surface {surface} kt, core potential {potential} kt, "
                f"reserve {floor} kt, queue {waiting}/{FUEL_QUEUE_LIMIT}, "
                f"owner #{here.owner})"
            )
            refusal = planet_refuel_refusal(
                world,
                here,
                ship,
                paired_loads=paired,
                queue=queue,
                waive_reserve=ship.eleN < 1,
            )
            if refusal:
                detail += f"; {refusal}"
            result.append(
                replace(
                    task,
                    reason=(
                        f"{task.reason}; #{here.id} gives no fuel: {detail}"
                    ),
                )
            )
            continue
        left = stock - granted
        remaining[here.id] = left
        result.append(
            replace(
                task,
                load={expansion_rules.SHIP_CARGO_FUEL: ship.eleN + granted},
                planet_load={PLANET_CARGO_N: left},
                load_planet=here.id,
                fcode=(
                    here.planet.fcode
                    if here.planet.fcode != ship.fcode
                    else None
                ),
                reason=(
                    f"{task.reason}; loading {granted} kt from #{here.id} "
                    f"(surface {surface} kt, reserve {floor} kt"
                    f"{' waived' if waived else ''}, left {left} kt)"
                ),
            )
        )
    return result


#: Minimum credits worth a freighter trip between two planets.
CREDIT_HAUL_MIN = 500


def credit_haul_tasks(
    world: World,
    tasks,
    economy: EconomyPlan | None,
) -> list[ShipTask]:
    """Move surplus credits to the base that spends them (0x1F).

    :func:`vgap_bot.economy.build_cargo_plan` exports credits as cargo
    supply and a base whose own stock cannot pay a build asks for them,
    but no planner consumed that pair -- the match wrote zero 0x1F orders
    while one base hoarded six figures.  Here a freighter at the rich
    planet loads the credits (ship ``0x12`` + planet ``0x1F``) and flies to
    the base, and a freighter already at the base with cash on board
    deposits it with the matching pair.  Both halves are absolute values, so
    PHost moves the credits instead of materializing them.
    """
    if economy is None:
        return tasks
    result = list(tasks)
    by_id = {task.ship_id: index for index, task in enumerate(result)}

    def put(task: ShipTask) -> None:
        index = by_id.get(task.ship_id)
        if index is None:
            by_id[task.ship_id] = len(result)
            result.append(task)
        else:
            result[index] = task

    def replaceable(ship_id: int) -> bool:
        index = by_id.get(ship_id)
        return index is None or _is_parked_task(result[index])

    # Cash already on a hull at a base is deposited first: it is one turn
    # of work and frees the hold for a real run.
    for entry in world.owned_ships:
        ship = entry.ship
        if ship.cash <= 0:
            continue
        here = world.own_planet_at((ship.xShip, ship.yShip))
        if here is None or here.base is None or not replaceable(ship.ID):
            continue
        put(
            ShipTask(
                ship_id=ship.ID,
                role="freighter",
                mission=MISSION_EXPLORE,
                waypoint=None,
                target_id=here.id,
                enemy=0,
                speed=0,
                reason=(
                    f"credit drop: unload {ship.cash} mc at base "
                    f"#{here.base.baseID} (planet has {here.credits} mc)"
                ),
                load={expansion_rules.SHIP_CARGO_CREDITS: 0},
                planet_load={
                    PLANET_CARGO_CREDITS: here.credits + ship.cash
                },
                load_planet=here.id,
            )
        )

    supply = sorted(
        (cargo for cargo in economy.supply if cargo.credits > 0),
        key=lambda cargo: (-cargo.credits, cargo.planet_id),
    )
    demand = sorted(
        (cargo for cargo in economy.demand if cargo.credits > 0),
        key=lambda cargo: (-cargo.credits, cargo.planet_id),
    )
    if not supply or not demand:
        return result
    source_left = {cargo.planet_id: cargo.credits for cargo in supply}
    for need in demand:
        target = world.planet(need.planet_id)
        if target is None:
            continue
        target_position = target.position or world.map.planet_position(
            target.id
        )
        if target_position is None:
            continue
        want = need.credits
        for source_cargo in supply:
            if want < CREDIT_HAUL_MIN:
                break
            available = source_left.get(source_cargo.planet_id, 0)
            if available < CREDIT_HAUL_MIN:
                continue
            source = world.planet(source_cargo.planet_id)
            if source is None or source.owner != world.player:
                continue
            source_position = source.position or world.map.planet_position(
                source.id
            )
            if source_position is None:
                continue
            hauler = next(
                (
                    entry.ship
                    for entry in world.owned_ships
                    if (entry.ship.xShip, entry.ship.yShip)
                    == source_position
                    and entry.ship.hull in HULLS
                    and HULLS[entry.ship.hull].cargo > 0
                    and replaceable(entry.ship.ID)
                ),
                None,
            )
            if hauler is None:
                continue
            distance = world.map.distance(source_position, target_position)
            warp = _travel_warp(hauler, distance, urgent=False)
            if distance > 1 and warp <= 0:
                continue
            amount = min(available, want)
            put(
                ShipTask(
                    ship_id=hauler.ID,
                    role="freighter",
                    mission=MISSION_EXPLORE,
                    waypoint=target_position,
                    target_id=target.id,
                    enemy=0,
                    speed=warp,
                    reason=(
                        f"credit haul: {amount} mc from #{source.id} "
                        f"({source.credits} mc) to base #{target.id} "
                        f"({target.credits} mc, needs {need.credits}); "
                        f"{distance:.0f} ly in ~"
                        f"{max(1, int(math.ceil(distance / max(1, warp * warp))))} "
                        "turns"
                    ),
                    load={
                        expansion_rules.SHIP_CARGO_CREDITS: hauler.cash
                        + amount
                    },
                    planet_load={
                        PLANET_CARGO_CREDITS: source.credits - amount
                    },
                    load_planet=source.id,
                )
            )
            source_left[source_cargo.planet_id] = available - amount
            want -= amount
    return result


def unload_freighter_base_ids(world: World, refuel_bases=()) -> list[int]:
    """Bases that keep mission 4 (unload freighters) this turn.

    A base that must refuel ships in orbit runs mission 1 instead: that is
    the only mission which can save a dry ship before combat.  Every other
    owned base returns to the default unload mission, so arriving cargo is
    debited from the freighters instead of waiting in their holds.
    """
    refuel = set(refuel_bases)
    ids: list[int] = []
    for planet in world.owned_planets:
        if not planet.has_base:
            continue
        base_id = planet.base.baseID
        if base_id in refuel:
            continue
        ids.append(base_id)
    return ids


# ---------------------------------------------------------------------------
# Fuel wait state (FIX-01: no mission 11 forever)
# ---------------------------------------------------------------------------
@dataclass
class FuelWaitBook:
    """Consecutive turns each ship has waited for fuel, and the tanker queue.

    A tiny per-race JSON file next to the RST (atomic write like the
    expansion :class:`RouteBook`): ``waits`` maps a ship id to its counter
    and ``sources`` remembers the planet the ship waited at, so after
    :data:`FUEL_WAIT_LIMIT` turns the planner can try a different source
    instead of repeating the same order.  ``tankers``/``targets`` pair a
    fuelled freighter with the dry ship it is supplying and
    ``tanker_home`` is the fuel source it returns to afterwards.
    """

    waits: dict[int, int] = field(default_factory=dict)
    sources: dict[int, int] = field(default_factory=dict)
    #: Tanker ship id -> dry ship it is delivering fuel to.
    tankers: dict[int, int] = field(default_factory=dict)
    #: Dry ship id -> tanker ship id (the reverse of :attr:`tankers`).
    targets: dict[int, int] = field(default_factory=dict)
    #: Tanker ship id -> planet it returns to after a delivery.
    tanker_home: dict[int, int] = field(default_factory=dict)
    #: Turn the current tanker assignment was made (for the timeout).
    tanker_since: dict[int, int] = field(default_factory=dict)
    #: Tanker ship id -> distance to its receiver when last reviewed.  A pair
    #: that does not close this distance is not delivering: the old code kept
    #: promising "arrive in ~1 turns" for eight turns while both hulls stood
    #: still (tanker-pair-terminal).
    pair_distance: dict[int, float] = field(default_factory=dict)
    #: Tanker ship id -> consecutive reviews without closing the distance.
    pair_stall: dict[int, int] = field(default_factory=dict)
    #: Tanker ship id -> turn until which it must not be assigned again.
    tanker_ban: dict[int, int] = field(default_factory=dict)
    #: Ship id -> (role, wait block) chosen when its wait was written off.
    #: It is reused within the block so the write-off does not rotate the
    #: role each turn, and rotates once per :data:`FUEL_WAIT_LIMIT` turns; it
    #: is dropped as soon as the ship stops waiting.
    written: dict[int, tuple[str, int]] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def from_json(cls, data, *, path: Path | None = None) -> "FuelWaitBook":
        waits: dict[int, int] = {}
        sources: dict[int, int] = {}
        if isinstance(data, dict) and isinstance(data.get("waits"), dict):
            for key, item in data["waits"].items():
                try:
                    ship_id = int(key)
                except (TypeError, ValueError):
                    continue
                if ship_id <= 0 or not isinstance(item, dict):
                    continue
                try:
                    turns = int(item.get("turns", 0))
                    planet = int(item.get("planet", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if turns > 0:
                    waits[ship_id] = turns
                    if planet > 0:
                        sources[ship_id] = planet
        tankers: dict[int, int] = {}
        targets: dict[int, int] = {}
        tanker_home: dict[int, int] = {}
        tanker_since: dict[int, int] = {}
        pair_distance: dict[int, float] = {}
        pair_stall: dict[int, int] = {}
        tanker_ban: dict[int, int] = {}
        raw_tankers = data.get("tankers") if isinstance(data, dict) else None
        if isinstance(raw_tankers, dict):
            for key, item in raw_tankers.items():
                try:
                    tanker_id = int(key)
                except (TypeError, ValueError):
                    continue
                if tanker_id <= 0 or not isinstance(item, dict):
                    continue
                try:
                    target_id = int(item.get("target", 0) or 0)
                    home_id = int(item.get("home", 0) or 0)
                    since = int(item.get("since", 0) or 0)
                    last_distance = float(item.get("distance", 0) or 0)
                    stall = int(item.get("stall", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if target_id > 0:
                    tankers[tanker_id] = target_id
                    targets[target_id] = tanker_id
                    if home_id > 0:
                        tanker_home[tanker_id] = home_id
                    if since > 0:
                        tanker_since[tanker_id] = since
                    if last_distance > 0:
                        pair_distance[tanker_id] = last_distance
                    if stall > 0:
                        pair_stall[tanker_id] = stall
        raw_ban = data.get("tanker_ban") if isinstance(data, dict) else None
        if isinstance(raw_ban, dict):
            for key, item in raw_ban.items():
                try:
                    tanker_ban[int(key)] = int(item)
                except (TypeError, ValueError):
                    continue
        written: dict[int, tuple[str, int]] = {}
        raw_written = data.get("written") if isinstance(data, dict) else None
        if isinstance(raw_written, dict):
            for key, item in raw_written.items():
                try:
                    ship_id = int(key)
                except (TypeError, ValueError):
                    continue
                if ship_id <= 0 or not isinstance(item, dict):
                    continue
                role = str(item.get("role", ""))
                try:
                    block = int(item.get("block", 0) or 0)
                except (TypeError, ValueError):
                    block = 0
                if role:
                    written[ship_id] = (role, max(0, block))
        return cls(
            waits=waits,
            sources=sources,
            tankers=tankers,
            targets=targets,
            tanker_home=tanker_home,
            tanker_since=tanker_since,
            pair_distance=pair_distance,
            pair_stall=pair_stall,
            tanker_ban=tanker_ban,
            written=written,
            path=path,
        )

    @classmethod
    def load(cls, path: str | Path | None) -> "FuelWaitBook":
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

    def to_json(self) -> dict:
        data = {
            "waits": {
                str(ship_id): {
                    "turns": turns,
                    "planet": self.sources.get(ship_id, 0),
                }
                for ship_id, turns in sorted(self.waits.items())
            }
        }
        if self.tankers:
            data["tankers"] = {
                str(tanker_id): {
                    "target": target_id,
                    "home": self.tanker_home.get(tanker_id, 0),
                    "since": self.tanker_since.get(tanker_id, 0),
                    "distance": self.pair_distance.get(tanker_id, 0),
                    "stall": self.pair_stall.get(tanker_id, 0),
                }
                for tanker_id, target_id in sorted(self.tankers.items())
            }
        if self.tanker_ban:
            data["tanker_ban"] = {
                str(tanker_id): until
                for tanker_id, until in sorted(self.tanker_ban.items())
            }
        if self.written:
            data["written"] = {
                str(ship_id): {"role": role, "block": block}
                for ship_id, (role, block) in sorted(self.written.items())
            }
        return data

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

    def note(self, ship_id: int, waiting: bool, source_id: int = 0) -> int:
        """Count (or clear) one turn of waiting; returns the new counter."""
        if not waiting:
            self.waits.pop(ship_id, None)
            self.sources.pop(ship_id, None)
            self.written.pop(ship_id, None)
            return 0
        turns = self.waits.get(ship_id, 0) + 1
        self.waits[ship_id] = turns
        if source_id:
            self.sources[ship_id] = source_id
        return turns

    def queue(self) -> dict[int, int]:
        """Planet id -> ships already waiting there (the refuel queue).

        A ship with an active tanker pair is not waiting on the planet any
        more: the tanker is bringing fuel to it.  Counting it would fill the
        queue and block the ships that really need a source.
        """
        queue: dict[int, int] = {}
        for ship_id, turns in self.waits.items():
            if turns <= 0 or ship_id in self.targets:
                continue
            planet = self.sources.get(ship_id, 0)
            if planet:
                queue[planet] = queue.get(planet, 0) + 1
        return queue


def race_state_path(world: World, name: str) -> Path | None:
    """Per-race state file next to the RST.

    Every race writes its own book even when the races share one game
    directory (self-play does): the race number is always part of the file
    name, including for a custom *name* that does not end in ``.json``.  A
    shared file would let one race overwrite another race's counters.
    """
    if world.rst.path is None:
        return None
    suffix = f"-{world.player}"
    if name.endswith(".json"):
        stem = name[:-5]
        if not stem.endswith(suffix):
            stem = f"{stem}{suffix}"
        name = f"{stem}.json"
    elif not name.endswith(suffix):
        name = f"{name}{suffix}"
    return Path(world.rst.path).parent / name


def fuel_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the fuel wait book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.fuel_state_name)


def intent_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the TaskLedger of *world* lives (spec 2.3, next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.intent_state_name)


def _intent_mode(settings: MilitarySettings) -> str:
    """Rollout mode: ``VGAP_INTENT_MODE`` overrides the settings value.

    Unknown values fall back to ``off`` instead of crashing: a typo in an
    arena environment must not stop the planner from running.
    """
    configured = str(settings.intent_mode or "").strip().lower()
    if configured not in TASK_MODES:
        configured = "off"
    override = str(os.environ.get("VGAP_INTENT_MODE", "") or "").strip().lower()
    if override:
        return override if override in TASK_MODES else "off"
    return configured


def escalate_fuel_waits(
    world: World,
    tasks,
    book: FuelWaitBook,
    *,
    limit: int = FUEL_WAIT_LIMIT,
    queue: dict[int, int] | None = None,
    contracts=None,
) -> list[ShipTask]:
    """Break a terminal fuel wait after *limit* turns.

    Loading at a real fuel source is progress and resets the counter; a
    ship that only sits and waits increments it.  The counter is independent
    of the current task mission: the idle pass rebuilds a dry hold as
    mission 1, and the old write-off required mission 11, so it never fired.
    A tanker assignment does not clear it either (only a delivery does).
    From the limit on the wait is rewritten every turn: the ship flies to a
    different source when it has fuel, otherwise it is written off with a
    role that rotates once per limit and, in space, a tow goal (the nearest
    source or own world) so the tow planner can move it.  The counter is
    never capped in the reason: a 95-turn wait says 95 turns.
    """
    result: list[ShipTask] = []
    # A hull under tow is dry on purpose: the tug moves it, so it must not be
    # counted as a dead end and written off.
    towed_ids = {
        entry.ship.tow for entry in world.owned_ships if entry.ship.tow
    }
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        if entry is None:
            result.append(task)
            continue
        ship = entry.ship
        # A dry hold is the same dead end as a mission-11 wait, whatever the
        # mission says: after the first rotation the ship is already on
        # mission 1, and the old counter went back to "dry 0 turns" every
        # turn.  Keep counting so the reason shows how long it is really dry.
        dry_hold = (
            ship.eleN < 1
            and task.waypoint is None
            and task.speed == 0
            and task.mission != MISSION_TOW
            and not ship.tow
            and ship.ID not in towed_ids
        )
        waiting = (
            task.mission == MISSION_GATHER_FUEL
            and task.waypoint is None
            and task.speed == 0
        ) or dry_hold
        source_id = 0
        if waiting:
            here = world.own_planet_at((ship.xShip, ship.yShip))
            if here is not None and planet_can_refuel(
                world,
                here,
                ship,
                waive_reserve=ship.eleN < 1,
            ):
                waiting = False
            elif here is not None:
                source_id = here.id
        turns = book.note(task.ship_id, waiting, source_id)
        if waiting and turns >= limit:
            here = world.own_planet_at((ship.xShip, ship.yShip))
            # A ship with fuel may fly to a different source; a dry one
            # cannot pay for any flight.
            source_ship = ship if ship.eleN < 1 else None
            alternative = _nearest_fuel_planet(
                world,
                (ship.xShip, ship.yShip),
                ship=source_ship,
                queue=queue,
                exclude={source_id} if source_id else set(),
                waive_reserve=source_ship is not None,
            )
            warp = (
                _travel_warp(ship, alternative[0], urgent=False)
                if alternative is not None
                else 0
            )
            if alternative is not None and warp > 0:
                distance, planet, point = alternative
                if queue is not None:
                    # The ship is now queued at the alternative too: the
                    # next dry ship must not be sent to the same source.
                    queue[planet.id] = queue.get(planet.id, 0) + 1
                result.append(
                    replace(
                        task,
                        mission=MISSION_GATHER_FUEL,
                        waypoint=point,
                        waypoint_delta=None,
                        speed=warp,
                        target_id=planet.id,
                        enemy=0,
                        reason=(
                            f"waited {turns} turns for fuel at "
                            f"#{source_id or '?'}: trying another "
                            f"source #{planet.id}"
                        ),
                    )
                )
                continue
            # The wait is a planning failure, not a permanent mission 11.
            # Rewrite it on *every* turn past the limit (the old code did it
            # once at ``turns == limit`` and then went quiet, so the ship
            # held for the rest of the match), rotate the role by the number
            # of completed waits, and give a dry hull in space a tow goal so
            # the only rescue that can move it can find it.
            if here is not None:
                target = here.id
            else:
                rescue = _nearest_fuel_planet(
                    world,
                    (ship.xShip, ship.yShip),
                    ship=ship,
                    queue=queue,
                    waive_reserve=True,
                ) or _nearest_own_planet(
                    world, (ship.xShip, ship.yShip)
                )
                target = rescue[1].id if rescue is not None else 0
            block = turns // limit
            stored = book.written.get(task.ship_id)
            contract = (
                contracts.get(ship.ID) if contracts is not None else None
            )
            if stored is not None and stored[1] == block:
                new_role = stored[0]
                if contract is not None and not _hold_role_allowed(
                    contract, new_role
                ):
                    # A role persisted by an older rotation may predate the
                    # contract-aware choice: never keep a forbidden label.
                    new_role = _rotation_hold_role(
                        new_role,
                        max(0, block - 1),
                        at_planet=here is not None,
                        contract=contract,
                    )
                    book.written[task.ship_id] = (new_role, block)
            else:
                previous = stored[0] if stored is not None else task.role
                new_role = _rotation_hold_role(
                    previous,
                    max(0, block - 1),
                    at_planet=here is not None,
                    contract=contract,
                )
                book.written[task.ship_id] = (new_role, block)
            if here is not None:
                duty = f"defending #{here.id} in place"
                if alternative is not None:
                    duty += (
                        f"; nearest source #{alternative[1].id} at "
                        f"{alternative[0]:.0f} ly"
                    )
            elif target:
                rescue = _nearest_fuel_planet(
                    world,
                    (ship.xShip, ship.yShip),
                    ship=ship,
                    queue=queue,
                    waive_reserve=True,
                )
                if rescue is not None and rescue[1].id == target:
                    duty = (
                        f"tow requested to #{target}; nearest source "
                        f"#{target} at {rescue[0]:.0f} ly"
                    )
                else:
                    duty = f"tow requested to #{target}"
            else:
                duty = "conserving in space, no source or own world"
            role_note = (
                f"role {task.role} -> {new_role}"
                if new_role != task.role
                else f"role {new_role} kept"
            )
            result.append(
                replace(
                    task,
                    role=new_role,
                    mission=MISSION_EXPLORE,
                    waypoint=None,
                    waypoint_delta=None,
                    speed=0,
                    target_id=target,
                    enemy=0,
                    target_owner=0,
                    reason=(
                        f"write the wait off: waited {turns} turns for fuel "
                        f"and no tanker delivered; {role_note}; {duty}"
                    ),
                )
            )
            # The counter is kept honestly: the reason must show how long
            # the ship has really been dry, not a value capped at the limit.
            continue
        result.append(task)
    for ship_id in list(book.waits):
        if ship_id not in world.ships:
            book.waits.pop(ship_id, None)
            book.sources.pop(ship_id, None)
            book.written.pop(ship_id, None)
    return result


def _tanker_task_replaceable(task: ShipTask | None) -> bool:
    """True when *task* may be replaced by a tanker run or a return trip.

    A cargo run, a combat order or the racial mission is real work and is
    never taken from a freighter.  A hold, a plain explore leg or a fuel
    wait is not: the tanker queue is exactly for those hulls.
    """
    if task is None:
        return True
    if task.load or task.planet_load or task.unload:
        return False
    if task.mission in (
        MISSION_KILL,
        MISSION_INTERCEPT,
        MISSION_COLONIZE,
        MISSION_TOW,
        MISSION_SPECIAL,
    ):
        return False
    if task.mission == MISSION_GATHER_FUEL and task.waypoint is not None:
        # A ship already flying to a fuel source is making progress: do not
        # turn it into a tanker or park it as a receiver.
        return False
    return True


def _tanker_warp(ship: Ship, distance: float, budget: int) -> int:
    """Warp for a tanker leg that costs at most *budget* fuel.

    Like :func:`_travel_warp` (smallest warp that reaches the target, or the
    fastest affordable one for a longer leg), but against an explicit
    budget instead of the whole tank: the tanker still has to fly home and
    leave a delivery behind.
    """
    if distance <= 1 or budget <= 0:
        return 0
    for warp in range(MIN_MOVING_WARP, 7):
        if warp * warp < distance:
            continue
        if fuel_usage(ship, distance, warp) <= budget:
            return warp
    for warp in range(6, MIN_MOVING_WARP - 1, -1):
        if fuel_usage(ship, distance, warp) <= budget:
            return warp
    return 0


def _tanker_delivery_plan(
    world: World,
    tanker: Ship,
    receiver: Ship,
    receiver_position: tuple[int, int],
    *,
    max_turns: int | None = TANKER_ASSIGN_TURNS,
    why: list[str] | None = None,
) -> tuple[int, int, int, int] | None:
    """(warp, fuel needed, fuel to deliver, source planet) or ``None``.

    The tanker must pay for the trip to the receiver *and* the trip back to
    a fuel source when one is known; only the fuel above that reserve is
    delivered.  A rendezvous at the same position needs no warp and no trip
    fuel.  Without a return source the run is planned one-way (the tanker
    keeps :data:`TANKER_MIN_FUEL`), so a poor race can still hand fuel over.

    The outbound warp is chosen against the fuel that is left after the
    return leg, the margin and the minimum delivery -- choosing the fastest
    one-way warp first (the old bug) left nothing to deliver and refused
    almost every pair.  The return leg flies at warp 2: it only has to make
    progress, not to arrive quickly.  When the return leg is the only thing
    that refuses the pair, a one-way run is still planned as long as the
    tanker keeps :data:`TANKER_MIN_FUEL` after the delivery: a receiver
    that cannot refuel otherwise is better off with the fuel.

    A delivery is only assigned when it is worth the trip: at least
    :data:`TANKER_MIN_DELIVERY` kt, an arrival within *max_turns* (``None``
    keeps a pair that is already flying, however long the trip), and either
    a known fuel source for the way back (the reason then names a real
    planet) or a one-way run that keeps the tanker alive.  *why* collects the
    refusal reason, so the caller can say whether fuel, hold, ETA or the
    reserve was missing instead of a blanket "no tanker".
    """
    def refuse(reason: str) -> None:
        if why is not None:
            why.append(reason)
        return None

    origin = (tanker.xShip, tanker.yShip)
    distance = world.map.distance(origin, receiver_position)
    # The return source is a bonus, not a requirement: a race whose worlds
    # are below the expansion reserve still has fuel to hand out.  The
    # reserve is waived for this lookup only (the expansion planner keeps
    # its 1000 kt rule).
    home = _nearest_fuel_planet(
        world, receiver_position, waive_reserve=True
    )
    home_id = home[1].id if home is not None else 0
    back = world.map.distance(receiver_position, home[2]) if home else 0
    warp_back = MIN_MOVING_WARP if back > 0 else 0
    back_need = fuel_usage(tanker, back, warp_back) if warp_back else 0
    budget = (
        tanker.eleN
        - back_need
        - TANKER_FUEL_MARGIN
        - TANKER_MIN_DELIVERY
    )
    warp = _tanker_warp(tanker, distance, budget) if distance > 0 else 0
    # Without a return source the run is one-way by definition: the amount
    # is capped below so the tanker keeps TANKER_MIN_FUEL after the drop.
    one_way = home is None
    if warp <= 0 and (distance > 0 or budget < 0):
        # The return leg is what refuses the pair, not the outbound one:
        # when the tanker can still make the delivery and keep a minimal
        # tank, fly the one-way run.  A receiver that cannot refuel
        # otherwise is better off with the fuel than with a perfect return
        # plan that never leaves.
        one_way_budget = (
            tanker.eleN - TANKER_FUEL_MARGIN - TANKER_MIN_DELIVERY
        )
        candidate = (
            _tanker_warp(tanker, distance, one_way_budget)
            if distance > 0
            else 0
        )
        if candidate > 0 or distance <= 1:
            outbound = fuel_usage(tanker, distance, candidate)
            if (
                tanker.eleN - outbound - TANKER_MIN_DELIVERY
                >= TANKER_MIN_FUEL
            ):
                warp = candidate
                one_way = True
    if distance > 0 and warp <= 0:
        one_way_need = fuel_usage(tanker, distance, MIN_MOVING_WARP)
        if tanker.eleN >= one_way_need:
            # Do not contradict ourselves: the tank covers the one-way leg,
            # what it cannot cover is the margin plus the minimum delivery.
            return refuse(
                f"not enough fuel for the trip: tank {max(0, tanker.eleN)} kt "
                f"covers one-way needs {one_way_need} kt at warp "
                f"{MIN_MOVING_WARP}, but not margin {TANKER_FUEL_MARGIN} + "
                f"min delivery {TANKER_MIN_DELIVERY} kt "
                f"(return needs {back_need} kt, "
                f"reserve {TANKER_FUEL_MARGIN + TANKER_MIN_DELIVERY} kt)"
            )
        return refuse(
            f"not enough fuel for the trip (tank {max(0, tanker.eleN)} kt, "
            f"one-way needs {one_way_need} kt at warp {MIN_MOVING_WARP}, "
            f"return needs {back_need} kt, "
            f"reserve {TANKER_FUEL_MARGIN + TANKER_MIN_DELIVERY} kt)"
        )
    if max_turns is not None and warp:
        eta = int(math.ceil(distance / (warp * warp)))
        if eta > max_turns:
            return refuse(f"ETA {eta} turns (limit {max_turns})")
    need = fuel_usage(tanker, distance, warp) if warp else 0
    if not one_way:
        need += back_need
    spare = tanker.eleN - need - TANKER_FUEL_MARGIN
    room = fuel_tank(receiver) - receiver.eleN
    amount = min(max(0, room), max(0, spare))
    if one_way:
        # Never strand the tanker: keep a minimal tank after the handout.
        amount = min(
            amount, max(0, tanker.eleN - need - TANKER_MIN_FUEL)
        )
    if amount < TANKER_MIN_DELIVERY:
        if room < TANKER_MIN_DELIVERY:
            return refuse(
                f"receiver has room for only {max(0, room)} kt"
            )
        return refuse(
            f"only {max(0, spare)} kt spare after the "
            f"{'one-way' if one_way else 'return'} trip "
            f"(need {TANKER_MIN_DELIVERY}, tank {max(0, tanker.eleN)} kt, "
            f"return {back_need} kt, margin {TANKER_FUEL_MARGIN} kt)"
        )
    return warp, need, amount, home_id


def plan_fuel_tankers(
    world: World,
    tasks,
    book: FuelWaitBook,
    *,
    turn: int | None = None,
    max_age: int = TANKER_ASSIGN_TURNS,
    profile: hull_roles.HullProfile | None = None,
    ledger: TaskLedger | None = None,
    contracts=None,
) -> list[ShipTask]:
    """Send a fuelled hull to a dry ship and hand fuel across.

    The old fuel wait only moved a dry ship to another planet or parked it
    forever.  Here any hull with fuel and a real fuel tank becomes a tanker:
    it flies to the dry (or nearly dry) ship, and when both are at the same
    point it writes the two halves of a direct same-race transfer -- the
    tanker's absolute 0x0B decrease and the receiver's matching 0x0B
    increase -- then returns to its fuel source.  The pairing lives in
    :class:`FuelWaitBook` across turns, so a long trip is not reassigned
    every turn.

    A 0x09 "unload to ship" is deliberately not used: PHost refuses it
    between ships of the same player ("Ship X cannot transfer to ship Y")
    and the receiver's unmatched 0x0B then turns the whole turn red.

    An existing pair is kept even on a long trip, but only while it makes
    progress: after :data:`TANKER_STALL_LIMIT` reviews without closing the
    distance the pair is cancelled and the tanker banned for
    :data:`TANKER_BAN_TURNS`.  A new pair for a receiver that already waited
    past :data:`FUEL_WAIT_LIMIT` is not refused by the ETA either.  When no
    tanker can be spared, the receiver's reason says what was missing (fuel,
    tank, ETA or the return reserve) and the escalation writes the wait off.
    """
    turn = world.turn if turn is None else int(turn)
    enforce = (
        ledger is not None and getattr(ledger, "mode", "off") == "enforce"
    )
    for banned_id in [
        ship_id
        for ship_id, until in book.tanker_ban.items()
        if until <= turn
    ]:
        book.tanker_ban.pop(banned_id, None)
    by_id = {task.ship_id: index for index, task in enumerate(tasks)}
    result = list(tasks)

    def put(task: ShipTask) -> None:
        index = by_id.get(task.ship_id)
        if index is None:
            by_id[task.ship_id] = len(result)
            result.append(task)
        else:
            result[index] = task

    def cancel_pair(tanker_id: int, target_id: int, why: str) -> None:
        """Strip a half fuel transfer (the tanker's 0x0B or the receiver's).

        A same-race transfer is only legal as two balanced absolute values
        in one turn; if the assignment ends, repeating one side would make
        the other side's value look materialized to the host.  Both tasks
        fall back to a stationary explore order that the other planners may
        replace.
        """
        for ship_id in (tanker_id, target_id):
            index = by_id.get(ship_id)
            if index is None:
                continue
            task = result[index]
            if (
                task.fuel_give is None
                and task.fuel_target is None
                and not task.pair_id
                and not task.pair_role
            ):
                continue
            result[index] = replace(
                task,
                mission=MISSION_EXPLORE,
                waypoint=None,
                speed=0,
                target_id=0,
                enemy=0,
                target_owner=0,
                fuel_give=None,
                fuel_target=None,
                pair_id="",
                pair_role="",
                reason=f"{task.reason}; {why}",
            )

    # Drop assignments whose ships are gone, whose receiver is fuelled, or
    # that are too old and cannot deliver anything any more.
    for tanker_id, target_id in list(book.tankers.items()):
        tanker_entry = world.ships.get(tanker_id)
        target_entry = world.ships.get(target_id)
        stale = tanker_entry is None or target_entry is None
        stalled = False
        if not stale:
            tanker = tanker_entry.ship
            target = target_entry.ship
            here = world.own_planet_at((target.xShip, target.yShip))
            stale = target.eleN >= TANKER_MIN_FUEL or (
                here is not None
                and planet_can_refuel(
                    world, here, target, waive_reserve=target.eleN < 1
                )
            )
            if not stale and (tanker.tow or tanker.mission == MISSION_TOW):
                # A towed tanker cannot fly its own leg: the pair would
                # promise a delivery that never happens.
                stale = True
            if not stale:
                distance = world.map.distance(
                    (tanker.xShip, tanker.yShip),
                    (target.xShip, target.yShip),
                )
                last = book.pair_distance.get(tanker_id)
                if last is None or distance < last - 0.5:
                    book.pair_distance[tanker_id] = distance
                    book.pair_stall[tanker_id] = 0
                else:
                    stall = book.pair_stall.get(tanker_id, 0) + 1
                    book.pair_stall[tanker_id] = stall
                    # Enforce gives an established pair twice the patience:
                    # the giver may have been displaced for a turn, but a
                    # pair is not dropped after 1-4 turns.
                    stall_limit = TANKER_STALL_LIMIT * (2 if enforce else 1)
                    if stall >= stall_limit:
                        # ETA ~1 repeated without any movement: do not keep
                        # the promise, and do not re-pick this hull at once.
                        stalled = True
                        book.tanker_ban[tanker_id] = turn + TANKER_BAN_TURNS
        if (
            not stale
            and turn - book.tanker_since.get(tanker_id, turn) > max_age
            and tanker_entry.ship.eleN <= TANKER_MIN_FUEL
        ):
            stale = True
        if stale or stalled:
            cancel_pair(
                tanker_id,
                target_id,
                (
                    "tanker made no progress: assignment ended"
                    if stalled
                    else "tanker assignment ended: no unpaired fuel order"
                ),
            )
            book.tankers.pop(tanker_id, None)
            book.targets.pop(target_id, None)
            book.tanker_since.pop(tanker_id, None)
            book.pair_distance.pop(tanker_id, None)
            book.pair_stall.pop(tanker_id, None)
            if tanker_entry is None or target_entry is None:
                book.tanker_home.pop(tanker_id, None)

    # Dry (or nearly dry) ships that need a delivery, most-patient first.
    # A hull with a few kt is as immobile as a dry one: every move needs a
    # return reserve it cannot pay, so it is rescued too.
    receivers: list[int] = []
    towed_ids = {
        entry.ship.tow for entry in world.owned_ships if entry.ship.tow
    }
    for task in result:
        entry = world.ships.get(task.ship_id)
        if entry is None:
            continue
        ship = entry.ship
        if ship.eleN >= TANKER_MIN_FUEL or not _tanker_task_replaceable(task):
            continue
        if ship.tow or ship.ID in towed_ids:
            # The tug moves it: not a fuel dead end.
            continue
        if enforce and ship.ID in book.tankers:
            # Already the tanker of another pair.
            continue
        if enforce and task.pair_id and ship.ID not in book.targets:
            # Already half of another pair (tow, older tanker): never
            # overwrite it with a second pair.
            continue
        here = world.own_planet_at((ship.xShip, ship.yShip))
        if here is not None and planet_can_refuel(
            world, here, ship, waive_reserve=True
        ):
            continue
        receivers.append(ship.ID)
    receivers.sort(key=lambda ship_id: (-book.waits.get(ship_id, 0), ship_id))

    role_by_id = {
        role.ship_id: role
        for role in classify_fleet(entry.ship for entry in world.owned_ships)
    }

    def receiver_label(ship_id: int, fallback: str) -> str:
        """Role of the receiving half: the hull's own role, not a rotation.

        ``escalate_fuel_waits`` may rotate a dry hull into a ``scout`` label
        to escape a dead end.  A ship waiting for (or handing over) fuel is
        not a scout, and a contract freighter may never be relabelled one:
        the hull role is honest and, for a freighter contract, one of its
        allowed task roles.
        """
        role = role_by_id.get(ship_id)
        return role.role if role is not None and role.role else fallback

    # Any hull with fuel can ferry fuel: 0x0B moves fuel between fuel tanks,
    # not through the cargo bay.  The old cargo check refused exactly the
    # hulls built for it -- the Neutronic Fuel Carrier has a 900 kt tank and
    # a 2 kt cargo hold -- and left dry ships with "no hold for fuel".
    fueled_hulls = [
        entry.ship.ID
        for entry in world.owned_ships
        if entry.ship.eleN >= TANKER_MIN_FUEL
        and fuel_tank(entry.ship) >= TANKER_MIN_TANK
        and not entry.ship.tow
    ]
    assigned = set(book.tankers)
    for receiver_id in receivers:
        receiver = world.ships[receiver_id].ship
        position = (receiver.xShip, receiver.yShip)
        chosen: tuple[int, tuple[int, int, int, int], float] | None = None
        # An open assignment keeps its tanker: the trip may take many turns
        # and re-picking the nearest hull every turn would restart it.
        tanker_id = book.targets.get(receiver_id, 0)
        if tanker_id:
            contract = (
                contracts.get(tanker_id) if contracts is not None else None
            )
            if (
                contract is not None
                and contract.role not in TANKER_CONTRACT_ROLES
            ):
                cancel_pair(
                    tanker_id,
                    receiver_id,
                    "tanker contract does not allow the transfer",
                )
                book.tankers.pop(tanker_id, None)
                book.targets.pop(receiver_id, None)
                book.tanker_since.pop(tanker_id, None)
                assigned.discard(tanker_id)
                tanker_id = 0
        if tanker_id and tanker_id in world.ships and tanker_id in assigned:
            tanker = world.ships[tanker_id].ship
            plan = _tanker_delivery_plan(
                world, tanker, receiver, position, max_turns=None
            )
            current = (
                result[by_id[tanker_id]] if tanker_id in by_id else None
            )
            keep = _tanker_task_replaceable(current)
            if not keep and enforce and current is not None:
                # An established pair outranks the post passes that grabbed
                # the giver hull (scout/first-wave/...): the pair is not
                # dropped after one turn.  Combat/special/colonize/tow and
                # any higher owner still win.
                keep = owner_priority(task_owner(current)) < owner_priority(
                    "tanker"
                )
            if plan is not None and keep:
                distance = world.map.distance(
                    (tanker.xShip, tanker.yShip), position
                )
                chosen = (tanker_id, plan, distance)
            else:
                cancel_pair(
                    tanker_id,
                    receiver_id,
                    "tanker cannot deliver: re-planning the pair",
                )
                book.tankers.pop(tanker_id, None)
                book.targets.pop(receiver_id, None)
                book.tanker_since.pop(tanker_id, None)
                assigned.discard(tanker_id)
        if chosen is None:
            best: tuple[
                int, float, int, int, tuple[int, int, int, int]
            ] | None = None
            # A receiver that already waited past the escalation limit takes
            # a longer trip: otherwise a distant pair is refused every turn
            # and the ship waits forever.
            pair_turns = (
                None
                if book.waits.get(receiver_id, 0) >= FUEL_WAIT_LIMIT
                else min(max_age, TANKER_PAIR_ETA_LIMIT)
            )
            failures: list[str] = []
            saw_free = False
            saw_busy = False
            for entry in world.owned_ships:
                tanker = entry.ship
                if tanker.ID == receiver_id:
                    continue
                if tanker.eleN < TANKER_MIN_FUEL:
                    continue
                if book.tanker_ban.get(tanker.ID, 0) > turn:
                    failures.append("tanker recently failed a delivery")
                    continue
                if tanker.tow or tanker.mission == MISSION_TOW:
                    failures.append("tanker is under tow")
                    continue
                role = role_by_id.get(tanker.ID)
                contract = (
                    contracts.get(tanker.ID)
                    if contracts is not None
                    else None
                )
                if (
                    contract is not None
                    and contract.role not in TANKER_CONTRACT_ROLES
                ):
                    failures.append("contract does not allow tanker duty")
                    continue
                if fuel_tank(tanker) < TANKER_MIN_TANK:
                    # 0x0B moves fuel between fuel tanks; a hull without a
                    # real tank cannot carry a delivery.
                    failures.append("hull tank too small for fuel")
                    continue
                if tanker.ID in assigned:
                    saw_busy = True
                    continue
                if enforce:
                    occupied = (
                        result[by_id[tanker.ID]]
                        if tanker.ID in by_id
                        else None
                    )
                    if occupied is not None and occupied.pair_id:
                        failures.append("tanker already in a pair")
                        continue
                saw_free = True
                if role is not None and role.warship:
                    # A warship is only spared while it is standing still:
                    # a moving defence or attack order is real work even
                    # when its mission looks replaceable.
                    busy = result[by_id[tanker.ID]] if tanker.ID in by_id else None
                    if busy is not None and (
                        busy.speed > 0 or busy.waypoint is not None
                    ):
                        failures.append("warship is under way")
                        continue
                if not _tanker_task_replaceable(
                    result[by_id[tanker.ID]] if tanker.ID in by_id else None
                ):
                    failures.append("hull is busy with real work")
                    continue
                plan = _tanker_delivery_plan(
                    world,
                    tanker,
                    receiver,
                    position,
                    max_turns=pair_turns,
                    why=failures,
                )
                if plan is None:
                    continue
                distance = world.map.distance(
                    (tanker.xShip, tanker.yShip), position
                )
                candidate = (
                    0
                    if profile is not None
                    and profile.role_score(tanker.hull, "tanker")
                    >= hull_roles.ROLE_MIN_SCORE
                    else 1,
                    distance,
                    1 if role is not None and role.warship else 0,
                    tanker.ID,
                    plan,
                )
                if best is None or candidate[:4] < best[:4]:
                    best = candidate
            if best is None:
                # Do not just repeat "waiting for a tanker": say what was
                # missing -- fuel, tank, ETA or the return reserve.
                waits = book.waits.get(receiver_id, 0)
                task = result[by_id[receiver_id]]
                if (
                    waits >= FUEL_WAIT_LIMIT
                    and task.waypoint is None
                    and task.speed == 0
                    and "write the wait off" not in task.reason
                ):
                    # A stranded ship is a planning failure, not a
                    # permanent wait.  The wait counter does not depend on
                    # the mission any more (the escalation has already
                    # replaced mission 11 with a hold), so this branch is
                    # reachable every turn.
                    here = world.own_planet_at(position)
                    if here is not None:
                        target = here.id
                    else:
                        rescue = _nearest_fuel_planet(
                            world,
                            position,
                            ship=receiver,
                            waive_reserve=True,
                        ) or _nearest_own_planet(world, position)
                        target = rescue[1].id if rescue is not None else 0
                    stored = book.written.get(receiver_id)
                    block = waits // FUEL_WAIT_LIMIT
                    contract = (
                        contracts.get(receiver_id)
                        if contracts is not None
                        else None
                    )
                    if stored is not None and stored[1] == block:
                        new_role = stored[0]
                        if contract is not None and not _hold_role_allowed(
                            contract, new_role
                        ):
                            new_role = _rotation_hold_role(
                                new_role,
                                max(0, block - 1),
                                at_planet=here is not None,
                                contract=contract,
                            )
                            book.written[receiver_id] = (new_role, block)
                    else:
                        previous = (
                            stored[0] if stored is not None else task.role
                        )
                        new_role = _rotation_hold_role(
                            previous,
                            max(0, block - 1),
                            at_planet=here is not None,
                            contract=contract,
                        )
                        book.written[receiver_id] = (new_role, block)
                    if here is not None:
                        duty = f"defend/merge at #{here.id}"
                    elif target:
                        duty = f"tow requested to #{target}"
                    else:
                        duty = "conserve in space"
                    result[by_id[receiver_id]] = replace(
                        task,
                        role=new_role,
                        mission=MISSION_EXPLORE,
                        waypoint=None,
                        speed=0,
                        target_id=target,
                        enemy=0,
                        target_owner=0,
                        reason=(
                            f"dry {waits} turns and no tanker can reach: "
                            f"write the wait off; waited {waits} turns; "
                            f"role {task.role} -> {new_role}; {duty}"
                        ),
                    )
                    continue
                if "write the wait off" in task.reason:
                    # The escalation already broke this wait; do not stack a
                    # second diagnosis on the same reason.
                    continue
                if not fueled_hulls:
                    why = "no hull with fuel"
                elif not saw_free and saw_busy:
                    why = "every fuelled hull is already on a tanker run"
                elif failures:
                    # One clause per distinct refusal: "x2" on the same
                    # sentence told the reader nothing.
                    unique = sorted(
                        set(failures),
                        key=lambda item: (-failures.count(item), item),
                    )
                    why = "no tanker: " + "; ".join(unique[:3])
                else:
                    why = "no free tanker can reach it with spare fuel"
                task = result[by_id[receiver_id]]
                result[by_id[receiver_id]] = replace(
                    task,
                    reason=(
                        f"{task.reason}; dry {waits} turns: {why}"
                    ),
                )
                continue
            _rank, distance, _warship, tanker_id, plan = best
            chosen = (tanker_id, plan, distance)
        tanker_id, (warp, _need, amount, home_id), _distance = chosen
        tanker = world.ships[tanker_id].ship
        role = role_by_id.get(tanker_id)
        delivered = receiver.eleN + amount
        # One stable id for both halves (spec 3.4/I5): derived from the turn
        # the pair was opened, not from the current turn, so a long trip does
        # not look like a new pair every turn.
        pair_id = pair_id_for(
            max(
                1,
                book.tanker_since.get(tanker_id, turn) or turn or 1,
            ),
            min(tanker_id, receiver_id),
            max(tanker_id, receiver_id),
        )
        if warp == 0:
            # Both ships write one absolute 0x0B value: the tanker loses
            # exactly what the receiver gains.  PHost nets the two and
            # accepts the same-race transfer; a lone receiver increase is
            # flagged as materialized fuel.  Never stack this on top of
            # another 0x0B order for either ship.
            tanker_slot = by_id.get(tanker_id)
            receiver_slot = by_id.get(receiver_id)
            blocked = (
                receiver_slot is not None
                and (
                    CMD_FUEL in (result[receiver_slot].load or {})
                    or result[receiver_slot].fuel_target is not None
                )
            ) or (
                tanker_slot is not None
                and (
                    CMD_FUEL in (result[tanker_slot].load or {})
                    or result[tanker_slot].fuel_give is not None
                )
            )
            if blocked:
                book.tankers.pop(tanker_id, None)
                book.targets.pop(receiver_id, None)
                book.tanker_since.pop(tanker_id, None)
                assigned.discard(tanker_id)
                continue
            tanker_reason = (
                f"tanker #{tanker_id}: hand {amount} kt fuel to dry "
                f"#{receiver_id} at ({position[0]}, {position[1]})"
            )
            receiver_reason = (
                f"dry: tanker #{tanker_id} hands {amount} kt fuel over"
            )
            tanker_task = ShipTask(
                ship_id=tanker_id,
                role=role.role if role is not None else "logistics",
                mission=(
                    MISSION_GATHER_FUEL
                    if contracts is not None
                    and contracts.get(tanker_id) is not None
                    and contracts.get(tanker_id).role
                    == ship_contracts.ROLE_ALCHEMY
                    else MISSION_EXPLORE
                ),
                waypoint=None,
                target_id=receiver_id,
                enemy=0,
                speed=0,
                reason=tanker_reason,
                fuel=tanker.eleN,
                fuel_give=tanker.eleN - amount,
                owner="tanker",
                pair_id=pair_id,
                pair_role="giver",
            )
            existing = next(
                task for task in result if task.ship_id == receiver_id
            )
            receiver_task = replace(
                existing,
                role=receiver_label(receiver_id, existing.role),
                mission=MISSION_GATHER_FUEL,
                waypoint=None,
                speed=0,
                target_id=0,
                enemy=0,
                target_owner=0,
                fuel_target=delivered,
                owner="tanker",
                pair_id=pair_id,
                pair_role="receiver",
                reason=receiver_reason,
            )
        else:
            eta = max(1, int(math.ceil(_distance / (warp * warp))))
            age = turn - book.tanker_since.get(tanker_id, turn)
            review = max(1, TANKER_ASSIGN_TURNS - age)
            tanker_reason = (
                f"tanker #{tanker_id}: bring {amount} kt fuel to dry "
                f"#{receiver_id} at ({position[0]}, {position[1]}), "
                f"arrive in ~{eta} turns"
            )
            if home_id:
                tanker_reason += f", then refuel at #{home_id}"
            else:
                tanker_reason += "; one-way run, no return source known"
            receiver_reason = (
                f"dry: waiting for tanker #{tanker_id} "
                f"(reviewed in {review} turns, ~{eta} turns, {amount} kt)"
            )
            tanker_task = ShipTask(
                ship_id=tanker_id,
                role=role.role if role is not None else "logistics",
                mission=(
                    MISSION_GATHER_FUEL
                    if contracts is not None
                    and contracts.get(tanker_id) is not None
                    and contracts.get(tanker_id).role
                    == ship_contracts.ROLE_ALCHEMY
                    else MISSION_EXPLORE
                ),
                waypoint=position,
                target_id=receiver_id,
                enemy=0,
                speed=warp,
                reason=tanker_reason,
                fuel=tanker.eleN,
                logistics=True,
                owner="tanker",
                pair_id=pair_id,
                pair_role="giver",
            )
            existing = next(
                task for task in result if task.ship_id == receiver_id
            )
            receiver_task = replace(
                existing,
                role=receiver_label(receiver_id, existing.role),
                mission=MISSION_GATHER_FUEL,
                waypoint=None,
                speed=0,
                target_id=0,
                enemy=0,
                target_owner=0,
                owner="tanker",
                pair_id=pair_id,
                pair_role="receiver",
                reason=receiver_reason,
            )
        put(tanker_task)
        put(receiver_task)
        book.tankers[tanker_id] = receiver_id
        book.targets[receiver_id] = tanker_id
        book.tanker_since.setdefault(tanker_id, turn)
        if home_id:
            book.tanker_home[tanker_id] = home_id
        # The wait counter is NOT cleared here: an assignment is a promise,
        # not a delivery.  Clearing it (the old behaviour) erased the proof
        # that the ship was stranded whenever a pair was made, even when the
        # pair never arrived, so the escalation restarted from zero forever.
        book.pair_distance[tanker_id] = _distance
        book.pair_stall[tanker_id] = 0
        assigned.add(tanker_id)

    # A tanker that has delivered goes back to a fuel source before it can
    # serve another ship; otherwise it would strand itself after one trip.
    for tanker_id, home_id in list(book.tanker_home.items()):
        if tanker_id in book.tankers:
            continue
        entry = world.ships.get(tanker_id)
        if entry is None:
            book.tanker_home.pop(tanker_id, None)
            continue
        tanker = entry.ship
        home = world.planet(home_id)
        home_position = (
            (home.position or world.map.planet_position(home.id))
            if home is not None
            else None
        )
        if home_position is None:
            book.tanker_home.pop(tanker_id, None)
            continue
        if (tanker.xShip, tanker.yShip) == home_position:
            book.tanker_home.pop(tanker_id, None)
            continue
        if not _tanker_task_replaceable(
            result[by_id[tanker_id]] if tanker_id in by_id else None
        ):
            continue
        distance = world.map.distance(
            (tanker.xShip, tanker.yShip), home_position
        )
        warp = _travel_warp(tanker, distance, urgent=False)
        if warp <= 0:
            continue
        role = role_by_id.get(tanker_id)
        put(
            ShipTask(
                ship_id=tanker_id,
                role=role.role if role is not None else "logistics",
                mission=MISSION_GATHER_FUEL,
                waypoint=home_position,
                target_id=home_id,
                enemy=0,
                speed=warp,
                reason=(
                    f"tanker #{tanker_id} returns to fuel source "
                    f"#{home_id} after a delivery"
                ),
                fuel=tanker.eleN,
            )
        )
    # A free tanker is not only a rescue vehicle: a weak-engined ship with a
    # goal is tugged to it instead of waiting for fuel forever (user rule).
    return plan_tanker_tows(
        world, result, book, turn=turn, profile=profile, ledger=ledger
    )


#: Engine id at or below which a mounted drive counts as weak: a Merlin with
#: a StarDrive 1 is the example from the user rule.  Engine 0 (no drive in a
#: synthetic record) is not weak on its own.
TANKER_TOW_WEAK_ENGINE = 2


def _tow_goal(
    world: World, ship: Ship, task: ShipTask | None
) -> tuple[int, tuple[int, int], int] | None:
    """(target id, goal position, mission) of a ship that is going somewhere.

    The task is the planner's own decision (waypoint or target planet); a
    ship without a task falls back to the waypoint already stored in the
    RST (``xWay``/``yWay`` are deltas there).  ``None`` when there is no
    identifiable goal.
    """
    mission = task.mission if task is not None else ship.mission
    target_id = task.target_id if task is not None else ship.iTarget
    if task is not None:
        if task.waypoint is not None:
            return target_id, task.waypoint, mission
        if target_id:
            planet = world.planet(target_id)
            if planet is not None:
                position = planet.position or world.map.planet_position(
                    planet.id
                )
                if position is not None:
                    return target_id, position, mission
    if ship.xWay or ship.yWay:
        return (
            target_id,
            (ship.xShip + ship.xWay, ship.yShip + ship.yWay),
            mission,
        )
    return None


def _tanker_tow_plan(
    world: World,
    tug: Ship,
    towed: Ship,
    centre: tuple[int, int],
) -> tuple[int, int] | None:
    """(warp, fuel needed) for tugging *towed* to *centre*, or ``None``.

    The tug pays for the rendezvous leg (unless it is already there) plus
    the towed leg, and keeps :data:`TANKER_FUEL_MARGIN` in the tank.  The
    warp is the turn-minimal one the tug can actually pay for; a tanker
    that cannot reach the centre refuses instead of starting a tow it
    cannot finish.
    """
    here = (tug.xShip, tug.yShip)
    there = (towed.xShip, towed.yShip)
    total = world.map.distance(here, there) + world.map.distance(there, centre)
    if total <= 1:
        return None
    warp = _travel_warp(tug, total, urgent=True)
    if warp <= 0:
        return None
    need = fuel_usage(tug, total, warp)
    if tug.eleN < need + TANKER_FUEL_MARGIN:
        return None
    return warp, need


def plan_tanker_tows(
    world: World,
    tasks,
    book: FuelWaitBook,
    *,
    turn: int | None = None,
    profile: hull_roles.HullProfile | None = None,
    ledger: TaskLedger | None = None,
) -> list[ShipTask]:
    """Tug a weak-engined ship with a goal instead of waiting for it.

    A stranded ship without fuel is a planning failure, not a permanent
    mission-11 wait: when a tanker with fuel and a real drive is free, it
    rendezvouses with a weakly engined ship that has an important goal and
    tows it to that goal (the common logistics centre).  The rendezvous leg
    is a normal mission-1 flight; mission 7 plus the 0x06 tow order are only
    written once both hulls share the exact coordinates (the host deletes a
    tow order between different coordinates).  The towed ship gets a
    stationary hold so its own weak drive cannot fight the tug.

    The tow is only assigned when the fuel covers both legs and a margin;
    the book's existing tanker pairs are never disturbed.  Returns the task
    list with at most one tow added per call.
    """
    by_id = {task.ship_id: index for index, task in enumerate(tasks)}
    result = list(tasks)
    race = own_race(world)
    enforce = (
        ledger is not None and getattr(ledger, "mode", "off") == "enforce"
    )

    def end_tow(index: int, task: ShipTask, towed_id: int, reason: str) -> None:
        """Release both halves of a tow (never leave one pair side)."""
        result[index] = replace(
            task,
            mission=MISSION_EXPLORE,
            tow=0,
            waypoint=None,
            speed=0,
            pair_id="",
            pair_role="",
            reason=reason,
        )
        towed_index = by_id.get(towed_id)
        if towed_index is not None and (
            result[towed_index].pair_id or result[towed_index].pair_role
        ):
            result[towed_index] = replace(
                result[towed_index], pair_id="", pair_role=""
            )

    # Keep a running tow coherent: after the rendezvous the waypoint becomes
    # the centre, and once the towed ship arrives (or disappears) the tug is
    # released back to tanker duty instead of holding mission 7 forever.
    for index, task in enumerate(list(result)):
        if task.mission != MISSION_TOW or not task.tow:
            continue
        # Keep both halves under one pair id so reconcile can check the tow
        # atomically (I5) instead of cancelling a valid pair.
        pair_id = task.pair_id or pair_id_for(
            0, min(task.ship_id, task.tow), max(task.ship_id, task.tow)
        )
        if (task.pair_id, task.pair_role, task.owner) != (
            pair_id,
            "tug",
            "tow",
        ):
            task = replace(
                task,
                pair_id=pair_id,
                pair_role="tug",
                owner="tow",
            )
        towed_index = by_id.get(task.tow)
        if towed_index is not None:
            towed_task = result[towed_index]
            if (towed_task.pair_id, towed_task.pair_role) != (
                pair_id,
                "towed",
            ):
                # A running tow is one pair: both halves share its id.
                result[towed_index] = replace(
                    towed_task,
                    pair_id=pair_id,
                    pair_role="towed",
                    owner="tow",
                )
        tug_entry = world.ships.get(task.ship_id)
        towed_entry = world.ships.get(task.tow)
        center = None
        if task.target_id:
            planet = world.planet(task.target_id)
            if planet is not None:
                center = planet.position or world.map.planet_position(
                    planet.id
                )
        center = center or task.waypoint
        if tug_entry is None:
            continue
        tug = tug_entry.ship
        if towed_entry is None or center is None:
            end_tow(
                index,
                task,
                task.tow,
                (
                    f"tow of #{task.tow} ended: the ship or the centre is "
                    "gone; resume tanker duty"
                ),
            )
            continue
        towed = towed_entry.ship
        at_center = (
            world.map.distance((towed.xShip, towed.yShip), center) <= 1
        )
        # The host processes the tow order immediately and requires the two
        # hulls to share the exact coordinates; an adjacent ship is still
        # "different coordinates" and the whole turn goes Yellow Alert.
        colocated = (tug.xShip, tug.yShip) == (towed.xShip, towed.yShip)
        if at_center:
            end_tow(
                index,
                task,
                towed.ID,
                (
                    f"tow of #{towed.ID} complete at {center}: release the "
                    "tug and resume tanker duty"
                ),
            )
        elif colocated:
            distance = world.map.distance((tug.xShip, tug.yShip), center)
            warp = _travel_warp(tug, distance, urgent=True)
            if warp > 0:
                result[index] = replace(
                    task,
                    waypoint=center,
                    speed=warp,
                    reason=(
                        f"tow #{towed.ID} to {center}: rendezvous done, "
                        f"{distance:.0f} ly left at warp {warp}"
                    ),
                )
            else:
                end_tow(
                    index,
                    task,
                    towed.ID,
                    (
                        f"tow of #{towed.ID} cannot continue to {center}: "
                        "no fuel; release and resume tanker duty"
                    ),
                )
        else:
            # The pair is no longer co-located: a mission-7 tow order would
            # be deleted by the host ("different coordinates") and turn the
            # whole player file Yellow.  Fly the rendezvous leg as a normal
            # move and restore the tow only when the hulls meet.
            gap = world.map.distance(
                (tug.xShip, tug.yShip), (towed.xShip, towed.yShip)
            )
            warp = _travel_warp(tug, gap, urgent=True)
            if warp > 0:
                result[index] = replace(
                    task,
                    mission=MISSION_EXPLORE,
                    tow=0,
                    waypoint=(towed.xShip, towed.yShip),
                    speed=warp,
                    reason=(
                        f"tow #{towed.ID}: leg to rendezvous at "
                        f"{(towed.xShip, towed.yShip)} from "
                        f"{(tug.xShip, tug.yShip)}, {gap:.0f} ly at warp "
                        f"{warp}; the tow order waits for co-location"
                    ),
                )
            else:
                end_tow(
                    index,
                    task,
                    towed.ID,
                    (
                        f"tow of #{towed.ID} lost co-location and has no "
                        "fuel for the rendezvous; release and resume tanker "
                        "duty"
                    ),
                )
    role_by_id = {
        role.ship_id: role
        for role in classify_fleet(entry.ship for entry in world.owned_ships)
    }
    busy = set(book.tankers) | set(book.targets)
    towed_ids = {
        entry.ship.tow for entry in world.owned_ships if entry.ship.tow
    } | {
        task.tow for task in result if getattr(task, "tow", 0)
    }
    candidates: list[tuple[tuple, Ship, tuple[int, tuple[int, int], int]]] = []
    for entry in world.owned_ships:
        ship = entry.ship
        if ship.ID in towed_ids or ship.tow:
            continue
        dry = ship.eleN < 1
        # A dry hull cannot use its own engine at all, so the "weak engine"
        # filter is pointless for it; a fuelled ship is only towed when its
        # drive is weak (the user rule).
        if not dry and not 1 <= ship.eng <= TANKER_TOW_WEAK_ENGINE:
            continue
        role = role_by_id.get(ship.ID)
        if role is not None and role.warship:
            # A warship is a combat unit: tow it only with an explicit
            # campaign, never by grabbing it out of a defence.
            continue
        task = result[by_id[ship.ID]] if ship.ID in by_id else None
        if task is not None and not _tanker_task_replaceable(task):
            # A cargo run, a colony mission or a combat order is real work:
            # tugging the ship away would throw the orders away.
            continue
        goal = _tow_goal(world, ship, task)
        if goal is None and dry:
            # A dry hold in space has no goal, so the old tow planner never
            # looked at it -- the one rescue that can physically move it was
            # unreachable.  Give it the nearest fuel source (or own world).
            rescue = _nearest_fuel_planet(
                world,
                (ship.xShip, ship.yShip),
                ship=ship,
                waive_reserve=True,
            ) or _nearest_own_planet(
                world, (ship.xShip, ship.yShip)
            )
            if rescue is not None:
                goal = (rescue[1].id, rescue[2], MISSION_EXPLORE)
        if goal is None:
            continue
        target_id, centre, mission = goal
        if mission in (
            MISSION_KILL,
            MISSION_INTERCEPT,
            MISSION_TOW,
            MISSION_CLOAK,
        ):
            continue
        if world.map.distance((ship.xShip, ship.yShip), centre) <= 1:
            continue
        existing_task = (
            result[by_id[ship.ID]] if ship.ID in by_id else None
        )
        if enforce and existing_task is not None and existing_task.pair_id:
            # Already half of another pair: never stack a tow on it.
            continue
        importance = (
            0
            if dry or (role is not None and _is_support_role(role))
            else 1
        )
        distance = world.map.distance(
            (ship.xShip, ship.yShip), centre
        )
        candidates.append(
            (
                (importance, -distance, ship.ID),
                ship,
                (target_id, centre, mission),
            )
        )
    candidates.sort(key=lambda item: item[0])
    if not candidates:
        return result

    for _key, towed, (target_id, centre, _mission) in candidates:
        best: tuple[tuple, Ship, int, int] | None = None
        for entry in world.owned_ships:
            tug = entry.ship
            if tug.ID == towed.ID or tug.ID in busy:
                continue
            if tug.eleN < TANKER_MIN_FUEL:
                continue
            tug_task = result[by_id[tug.ID]] if tug.ID in by_id else None
            if enforce and tug_task is not None and tug_task.pair_id:
                # The tug already belongs to a pair.
                continue
            if tug_task is not None and (
                tug_task.speed > 0 or tug_task.waypoint is not None
            ):
                # A tug that is already flying has a real order: towing
                # would throw it away.
                continue
            hull = HULLS.get(tug.hull)
            can_tow = hull_has_function(tug.hull, FUNC_TOW, race) or (
                hull is not None and hull.engines >= 2
            )
            if not can_tow:
                continue
            if not _tanker_task_replaceable(
                result[by_id[tug.ID]] if tug.ID in by_id else None
            ):
                continue
            plan = _tanker_tow_plan(world, tug, towed, centre)
            if plan is None:
                continue
            warp, need = plan
            role_score = (
                profile.role_score(tug.hull, "tanker", race=race)
                if profile is not None
                else 0.0
            )
            candidate = (
                (
                    0 if role_score >= hull_roles.ROLE_MIN_SCORE else 1,
                    -warp,
                    -tug.eleN,
                    tug.ID,
                ),
                tug,
                warp,
                need,
            )
            if best is None or candidate[0] < best[0]:
                best = candidate
        if best is None:
            continue
        _rank, tug, warp, need = best
        # The host applies the 0x06 tow order at once and only accepts it
        # when both hulls share the exact coordinates.  Until then this is a
        # plain rendezvous flight: mission 7 with a tow target would be
        # deleted ("different coordinates") and turn the player file Yellow.
        rendezvous = (tug.xShip, tug.yShip) != (towed.xShip, towed.yShip)
        waypoint = (towed.xShip, towed.yShip) if rendezvous else centre
        total = world.map.distance(
            (tug.xShip, tug.yShip), (towed.xShip, towed.yShip)
        ) + world.map.distance((towed.xShip, towed.yShip), centre)
        reason = (
            f"tow #{towed.ID} (engine {towed.eng}) to the logistics centre "
            f"#{target_id or '?'} at {centre}: {total:.0f} ly at warp {warp}, "
            f"{need} kt burn + {TANKER_FUEL_MARGIN} kt margin "
            f"(tank {max(0, tug.eleN)} kt)"
        )
        if rendezvous:
            reason += (
                f"; leg to rendezvous: tug at {(tug.xShip, tug.yShip)}, "
                f"towed at {(towed.xShip, towed.yShip)}; the tow order waits "
                "for co-location"
            )
        else:
            reason += "; towing: tug and towed share the coordinates"
        pair_id = pair_id_for(0, min(tug.ID, towed.ID), max(tug.ID, towed.ID))
        tug_task = ShipTask(
            ship_id=tug.ID,
            role="logistics",
            mission=MISSION_EXPLORE if rendezvous else MISSION_TOW,
            waypoint=waypoint,
            target_id=target_id,
            enemy=0,
            speed=warp,
            reason=reason,
            fuel=max(0, tug.eleN),
            tow=0 if rendezvous else towed.ID,
            logistics=True,
            owner="tow",
            pair_id=pair_id,
            pair_role="tug",
        )
        towed_previous = (
            result[by_id[towed.ID]] if towed.ID in by_id else None
        )
        if rendezvous and towed_previous is not None:
            # Hold still but keep the goal (waypoint/target): the next turn
            # must still recognise this ship as the tow candidate.
            towed_task = replace(
                towed_previous,
                mission=MISSION_EXPLORE,
                speed=0,
                owner="tow",
                pair_id=pair_id,
                pair_role="towed",
                reason=(
                    f"wait at {(towed.xShip, towed.yShip)} for tanker "
                    f"#{tug.ID} rendezvous at {(tug.xShip, tug.yShip)}: "
                    f"engine {towed.eng} is too weak for the trip; hold "
                    "still until the tug arrives"
                ),
            )
        else:
            towed_task = ShipTask(
                ship_id=towed.ID,
                role=towed_previous.role if towed_previous else "logistics",
                mission=MISSION_EXPLORE,
                waypoint=None,
                target_id=target_id,
                enemy=0,
                speed=0,
                reason=(
                    f"towed by tanker #{tug.ID} to the logistics centre "
                    f"#{target_id or '?'} at {centre}: engine {towed.eng} is "
                    "too weak for the trip; hold still and let the tug move "
                    "the fleet"
                ),
                fuel=max(0, towed.eleN),
                owner="tow",
                pair_id=pair_id,
                pair_role="towed",
            )
        for task in (tug_task, towed_task):
            index = by_id.get(task.ship_id)
            if index is None:
                by_id[task.ship_id] = len(result)
                result.append(task)
            else:
                result[index] = task
        return result
    return result


# ---------------------------------------------------------------------------
# Primary enemy state (FIX-04: stable enemy while the target is valid)
# ---------------------------------------------------------------------------
@dataclass
class PrimaryEnemyBook:
    """Last combat target and primary enemy per ship.

    A tiny per-race JSON file next to the RST (atomic write like the
    expansion :class:`RouteBook` and :class:`FuelWaitBook`): ``ships`` maps
    a ship id to its target id and primary enemy.  While that target is
    still in the RST and reachable from the ship, the planner keeps it
    instead of retargeting on every global threat reorder.
    """

    entries: dict[int, tuple[int, int]] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def from_json(
        cls, data, *, path: Path | None = None
    ) -> "PrimaryEnemyBook":
        entries: dict[int, tuple[int, int]] = {}
        if isinstance(data, dict) and isinstance(data.get("ships"), dict):
            for key, item in data["ships"].items():
                try:
                    ship_id = int(key)
                except (TypeError, ValueError):
                    continue
                if ship_id <= 0 or not isinstance(item, dict):
                    continue
                try:
                    target = int(item.get("target", 0))
                    enemy = int(item.get("enemy", 0))
                except (TypeError, ValueError):
                    continue
                if target > 0 and enemy > 0:
                    entries[ship_id] = (target, enemy)
        return cls(entries=entries, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "PrimaryEnemyBook":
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

    def to_json(self) -> dict:
        return {
            "ships": {
                str(ship_id): {"target": target, "enemy": enemy}
                for ship_id, (target, enemy) in sorted(self.entries.items())
            }
        }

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

    def remember(self, ship_id: int, target_id: int, enemy: int) -> None:
        if target_id > 0 and enemy > 0:
            self.entries[ship_id] = (target_id, enemy)

    def forget(self, ship_id: int) -> None:
        self.entries.pop(ship_id, None)


def primary_enemy_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the primary enemy book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.primary_enemy_state_name)


def _target_alive_and_reachable(
    world: World, ship: Ship, target_id: int
) -> bool:
    owner, point = _known_target(world, target_id)
    if owner == 0 or world.is_friendly(owner) or point is None:
        return False
    distance = world.map.distance((ship.xShip, ship.yShip), point)
    return distance <= 1 or _travel_warp(ship, distance, urgent=True) > 0


def stabilize_primary_enemies(
    world: World, tasks, book: PrimaryEnemyBook
) -> list[ShipTask]:
    """Keep a live, reachable combat target instead of retargeting each turn.

    The planner re-ranks all threats every turn, so a ship could chase a new
    contact (and a new primary enemy) every turn while its old target was
    still alive.  The book remembers the last target/enemy per ship; while
    that target is still in the RST and reachable, it wins.  Entries for
    dead or unreachable targets are dropped.  Non-combat tasks leave the
    book untouched -- their orders carry enemy 0 anyway.
    """
    result: list[ShipTask] = []
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        if (
            entry is None
            or task.mission not in (MISSION_KILL, MISSION_INTERCEPT)
            or not task.target_id
        ):
            result.append(task)
            continue
        ship = entry.ship
        target_id, enemy = task.target_id, task.enemy
        previous = book.entries.get(task.ship_id)
        if previous is not None:
            old_target, old_enemy = previous
            if old_target == target_id:
                enemy = old_enemy
            elif _target_alive_and_reachable(world, ship, old_target):
                target_id, enemy = old_target, old_enemy
                _owner, old_point = _known_target(world, old_target)
                if task.waypoint is not None and old_point is not None:
                    task = replace(
                        task, waypoint=old_point, waypoint_delta=None
                    )
        owner = known_target_owner(world, target_id)
        if owner == 0 or world.is_friendly(owner):
            book.forget(task.ship_id)
            if world.is_friendly(owner):
                # FIX-03: a book entry (or a fresh task) that names a
                # teammate must not become an intercept/primary enemy.
                task = replace(
                    task,
                    mission=MISSION_EXPLORE,
                    target_id=0,
                    enemy=0,
                    target_owner=0,
                    reason=f"{task.reason}; cancel: race {owner} is friendly",
                )
            result.append(task)
            continue
        book.remember(task.ship_id, target_id, enemy)
        result.append(
            replace(
                task,
                target_id=target_id,
                enemy=enemy,
                target_owner=owner,
            )
        )
    for ship_id in list(book.entries):
        if ship_id not in world.ships:
            book.entries.pop(ship_id, None)
    return result


# ---------------------------------------------------------------------------
# Role history state (FIX-09: a role is sticky instead of churning)
# ---------------------------------------------------------------------------
@dataclass
class RoleRecord:
    """Last role of one ship plus the history needed for hysteresis."""

    role: str
    since: int = 0
    target_id: int = 0
    priority: int = 0
    prior: str = ""
    flips: int = 0
    reserved: bool = False


@dataclass
class RoleHistoryBook:
    """Last assigned role per ship.

    A tiny per-race JSON file next to the RST (atomic write like the
    expansion :class:`RouteBook`, :class:`FuelWaitBook` and
    :class:`PrimaryEnemyBook`): ``ships`` maps a ship id to its last role,
    the turn it was set, its target, the role before it and how often the
    pair alternated.  The allocator re-decides every turn from the current
    situation, so without this memory a ship switches between
    escort/interceptor/refuel as soon as the threat order changes.
    """

    entries: dict[int, RoleRecord] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def from_json(
        cls, data, *, path: Path | None = None
    ) -> "RoleHistoryBook":
        entries: dict[int, RoleRecord] = {}
        if isinstance(data, dict) and isinstance(data.get("ships"), dict):
            for key, item in data["ships"].items():
                try:
                    ship_id = int(key)
                except (TypeError, ValueError):
                    continue
                if ship_id <= 0 or not isinstance(item, dict):
                    continue
                role = str(item.get("role", ""))
                if role not in ROLE_NAMES:
                    continue
                prior = str(item.get("prior", ""))
                if prior not in ROLE_NAMES:
                    prior = ""
                try:
                    since = int(item.get("since", 0))
                    target = int(item.get("target", 0))
                    priority = int(item.get("priority", 0))
                    flips = int(item.get("flips", 0))
                except (TypeError, ValueError):
                    continue
                entries[ship_id] = RoleRecord(
                    role=role,
                    since=max(0, since),
                    target_id=max(0, target),
                    priority=priority,
                    prior=prior,
                    flips=max(0, flips),
                    reserved=bool(item.get("reserved", False)),
                )
        return cls(entries=entries, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "RoleHistoryBook":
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

    def to_json(self) -> dict:
        return {
            "ships": {
                str(ship_id): {
                    "role": record.role,
                    "since": record.since,
                    "target": record.target_id,
                    "priority": record.priority,
                    "prior": record.prior,
                    "flips": record.flips,
                    "reserved": record.reserved,
                }
                for ship_id, record in sorted(self.entries.items())
            }
        }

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

    def remember(
        self, ship_id: int, assignment: RoleAssignment, turn: int
    ) -> None:
        self.entries[ship_id] = RoleRecord(
            role=assignment.role,
            since=turn,
            target_id=assignment.target_id,
            priority=assignment.priority,
            reserved=assignment.reserved,
        )

    def refresh(self, ship_id: int, assignment: RoleAssignment) -> None:
        """Update the target of an unchanged role, keeping its history."""
        record = self.entries.get(ship_id)
        if record is None:
            return
        record.target_id = assignment.target_id
        record.priority = assignment.priority
        record.reserved = assignment.reserved

    def pin(
        self, ship_id: int, role: str, target_id: int, turn: int
    ) -> None:
        """Lock a role chosen outside the allocator (parking rotation).

        The rotation gives a parked ship a new useful role; without this the
        allocator re-decides it next turn and the ship returns to the same
        fallback task (rotation-no-exit).  The lock works through the normal
        cooldown of :func:`stabilize_roles` -- ``since`` is the turn of the
        rotation, so the role is held for the usual hold window.
        """
        if role not in ROLE_NAMES:
            return
        record = self.entries.get(ship_id)
        if record is None:
            self.entries[ship_id] = RoleRecord(
                role=role, since=turn, target_id=target_id
            )
            return
        if record.role != role:
            record.prior = record.role
            record.flips = 0
        record.role = role
        record.since = turn
        record.target_id = target_id

    def forget(self, ship_id: int) -> None:
        self.entries.pop(ship_id, None)


def role_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the role history book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.role_state_name)


def contract_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the ship contract book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.contract_state_name)


# ---------------------------------------------------------------------------
# Scout memory state (FIX-10: a scout target is sticky)
# ---------------------------------------------------------------------------
@dataclass
class ScoutRecord:
    """Target of one scout plus the positions needed to spot a 2-cycle.

    ``mode`` is ``"scout"`` for plain exploration and ``"colonize"`` for a
    first-wave scout-coloniser (drop one colonist, beam fuel, move on);
    ``direction`` is the colonisation sector heading from home, so a
    first-wave ship keeps flying outward instead of re-targeting the
    nearest planet behind it every turn.
    """

    target_id: int = 0
    target_position: tuple[int, int] | None = None
    since: int = 0
    turns: int = 0
    position: tuple[int, int] | None = None
    previous: tuple[int, int] | None = None
    mode: str = "scout"
    direction: tuple[int, int] | None = None


@dataclass
class ScoutBook:
    """Last scout target per ship and the planets already scanned.

    A tiny per-race JSON file next to the RST (atomic write like the
    expansion :class:`RouteBook` and :class:`FuelWaitBook`): ``ships`` maps
    a ship id to its target, the turn it was chosen, how long it has been
    chased and the last two distinct positions; ``visited`` lists planets a
    scout has already scanned, so they are never picked again.  The idle
    pass re-decides every turn, so without this memory a scout re-targets
    the nearest unknown planet on every move and can oscillate forever.
    """

    visited: set[int] = field(default_factory=set)
    entries: dict[int, ScoutRecord] = field(default_factory=dict)
    path: Path | None = None
    #: Why the last decision for a ship held or changed its target; not
    #: persisted, only used to explain the task reason in the current turn.
    notes: dict[int, str] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data, *, path: Path | None = None) -> "ScoutBook":
        visited: set[int] = set()
        entries: dict[int, ScoutRecord] = {}
        if isinstance(data, dict):
            raw_visited = data.get("visited")
            if isinstance(raw_visited, list):
                for item in raw_visited:
                    try:
                        planet_id = int(item)
                    except (TypeError, ValueError):
                        continue
                    if planet_id > 0:
                        visited.add(planet_id)
            raw_ships = data.get("ships")
            if isinstance(raw_ships, dict):
                for key, item in raw_ships.items():
                    try:
                        ship_id = int(key)
                    except (TypeError, ValueError):
                        continue
                    if ship_id <= 0 or not isinstance(item, dict):
                        continue
                    try:
                        target = int(item.get("target", 0))
                        since = int(item.get("since", 0))
                        turns = int(item.get("turns", 0))
                    except (TypeError, ValueError):
                        continue
                    entries[ship_id] = ScoutRecord(
                        target_id=max(0, target),
                        target_position=_json_point(
                            item.get("target_position")
                        ),
                        since=max(0, since),
                        turns=max(0, turns),
                        position=_json_point(item.get("position")),
                        previous=_json_point(item.get("previous")),
                        mode=str(item.get("mode", "scout") or "scout"),
                        direction=_json_point(item.get("direction")),
                    )
        return cls(visited=visited, entries=entries, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "ScoutBook":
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

    def to_json(self) -> dict:
        return {
            "visited": sorted(self.visited),
            "ships": {
                str(ship_id): {
                    "target": record.target_id,
                    "target_position": (
                        list(record.target_position)
                        if record.target_position is not None
                        else None
                    ),
                    "since": record.since,
                    "turns": record.turns,
                    "position": (
                        list(record.position)
                        if record.position is not None
                        else None
                    ),
                    "previous": (
                        list(record.previous)
                        if record.previous is not None
                        else None
                    ),
                    "mode": record.mode,
                    "direction": (
                        list(record.direction)
                        if record.direction is not None
                        else None
                    ),
                }
                for ship_id, record in sorted(self.entries.items())
            },
        }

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

    def remember(
        self,
        ship_id: int,
        target_id: int,
        target_position: tuple[int, int] | None,
        position: tuple[int, int],
        turn: int,
        *,
        mode: str = "scout",
        direction: tuple[int, int] | None = None,
    ) -> None:
        """Start chasing a new target from *position*."""
        self.entries[ship_id] = ScoutRecord(
            target_id=target_id,
            target_position=target_position,
            since=turn,
            turns=1,
            position=position,
            mode=mode,
            direction=direction,
        )

    def remember_position(
        self, record: ScoutRecord, position: tuple[int, int]
    ) -> None:
        """Track the last two distinct positions of a held target."""
        if record.position is None:
            record.position = position
        elif position != record.position:
            record.previous = record.position
            record.position = position

    @staticmethod
    def cycles(record: ScoutRecord, position: tuple[int, int]) -> bool:
        """True when *position* repeats the one before the last move."""
        return (
            record.previous is not None
            and record.position is not None
            and position == record.previous
            and position != record.position
        )

    def note_scan(self, ship_id: int, planet_id: int) -> None:
        """The target was scanned: remember it and drop the chase."""
        if planet_id > 0:
            self.visited.add(planet_id)
        self.entries.pop(ship_id, None)

    def forget(self, ship_id: int) -> None:
        self.entries.pop(ship_id, None)


def _json_point(value) -> tuple[int, int] | None:
    """Parse a ``[x, y]`` JSON pair, or ``None`` when it is malformed."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        return (int(value[0]), int(value[1]))
    except (TypeError, ValueError):
        return None


def scout_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the scout memory book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.scout_state_name)


# ---------------------------------------------------------------------------
# Waypoint history state (FIX-13: no A-B-A-B between planners)
# ---------------------------------------------------------------------------
@dataclass
class WaypointRecord:
    """Last waypoints of one ship, the bans and the held task.

    ``last``/``prior`` are encoded positions (``"x,y"``) of the last two
    moving orders, so the next order can be checked for an A-B-A repeat.
    ``banned`` maps a waypoint key to the turn the ban expires, and the
    ``hold_*`` fields keep the task that is re-issued while the cycle is
    broken.
    """

    last: str = ""
    prior: str = ""
    banned: dict[str, int] = field(default_factory=dict)
    hold_key: str = ""
    hold_mission: int = 0
    hold_target: int = 0
    hold_position: tuple[int, int] | None = None
    hold_speed: int = 0
    hold_until: int = 0
    #: How often the same ship repeated an A-B-A cycle: each repeat doubles
    #: the ban, so a pair cannot alternate forever.
    strikes: int = 0
    #: Planner role that asked for the held waypoint, and the turn the hold
    #: started; both only explain the decision log.
    hold_role: str = ""
    hold_since: int = 0
    #: Consecutive turns the ship was kept in a hold instead of flying its
    #: requested waypoint.  A hold must not last for dozens of turns.
    held_turns: int = 0
    #: Waypoints of an exhausted A-B pair.  After two bans the pair is
    #: closed for good: neither point may be requested again, even after a
    #: ban would have expired, so the defender cannot re-enter the cycle.
    exhausted: set[str] = field(default_factory=set)


@dataclass
class WaypointHistoryBook:
    """Last waypoint per ship plus the temporary A-B-A bans.

    A tiny per-race JSON file next to the RST (atomic write like the
    expansion :class:`RouteBook` and :class:`FuelWaitBook`).  Different
    planners (explore, recall, secure/resupply, defend) own the same ship
    on alternating turns; the role history only holds the *role*, which
    often stays ``scout`` through the whole cycle.  This book remembers the
    actual waypoints across turns, bans the intermediate point of an
    A-B-A repeat and keeps the chosen task for a few turns.
    """

    entries: dict[int, WaypointRecord] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def from_json(
        cls, data, *, path: Path | None = None
    ) -> "WaypointHistoryBook":
        entries: dict[int, WaypointRecord] = {}
        if isinstance(data, dict) and isinstance(data.get("ships"), dict):
            for key, item in data["ships"].items():
                try:
                    ship_id = int(key)
                except (TypeError, ValueError):
                    continue
                if ship_id <= 0 or not isinstance(item, dict):
                    continue
                banned: dict[str, int] = {}
                raw_banned = item.get("banned")
                if isinstance(raw_banned, dict):
                    for point, expiry in raw_banned.items():
                        try:
                            banned[str(point)] = int(expiry)
                        except (TypeError, ValueError):
                            continue
                try:
                    hold_mission = int(item.get("hold_mission", 0))
                    hold_target = int(item.get("hold_target", 0))
                    hold_speed = int(item.get("hold_speed", 0))
                    hold_until = int(item.get("hold_until", 0))
                    strikes = int(item.get("strikes", 0))
                    hold_since = int(item.get("hold_since", 0))
                    held_turns = int(item.get("held_turns", 0))
                except (TypeError, ValueError):
                    continue
                exhausted: set[str] = set()
                raw_exhausted = item.get("exhausted")
                if isinstance(raw_exhausted, list):
                    exhausted = {
                        str(point) for point in raw_exhausted if point
                    }
                entries[ship_id] = WaypointRecord(
                    last=str(item.get("last", "")),
                    prior=str(item.get("prior", "")),
                    banned=banned,
                    hold_key=str(item.get("hold_key", "")),
                    hold_mission=hold_mission,
                    hold_target=hold_target,
                    hold_position=_json_point(item.get("hold_position")),
                    hold_speed=hold_speed,
                    hold_until=hold_until,
                    strikes=max(0, strikes),
                    hold_role=str(item.get("hold_role", "")),
                    hold_since=max(0, hold_since),
                    held_turns=max(0, held_turns),
                    exhausted=exhausted,
                )
        return cls(entries=entries, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "WaypointHistoryBook":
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

    def to_json(self) -> dict:
        return {
            "ships": {
                str(ship_id): {
                    "last": record.last,
                    "prior": record.prior,
                    "banned": dict(sorted(record.banned.items())),
                    "hold_key": record.hold_key,
                    "hold_mission": record.hold_mission,
                    "hold_target": record.hold_target,
                    "hold_position": (
                        list(record.hold_position)
                        if record.hold_position is not None
                        else None
                    ),
                    "hold_speed": record.hold_speed,
                    "hold_until": record.hold_until,
                    "strikes": record.strikes,
                    "hold_role": record.hold_role,
                    "hold_since": record.hold_since,
                    "held_turns": record.held_turns,
                    "exhausted": sorted(record.exhausted),
                }
                for ship_id, record in sorted(self.entries.items())
            }
        }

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


def waypoint_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the waypoint history book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.waypoint_state_name)


# ---------------------------------------------------------------------------
# Parking rotation state (a fallback task has a timeout)
# ---------------------------------------------------------------------------
@dataclass
class ParkingRecord:
    """One ship's repeated fallback task and how long it has been repeated."""

    key: str = ""
    turns: int = 0
    rotations: int = 0
    since: int = 0
    #: Fallback keys this ship was already rotated away from.  When the idle
    #: pass re-creates one of them the run is not restarted: it is rotated
    #: again at once instead of parking on the same point for another cycle.
    avoid: list[str] = field(default_factory=list)
    #: Sensor sweep cooldown: the point a timed-out sweep was parked on and
    #: the turn until which the idle pass must not issue another sweep there.
    sweep_point: str = ""
    sweep_block_until: int = 0
    #: Points the rotation already left.  A fallback hold at one of them is
    #: not a fresh run even when its mission/role key differs: the idle pass
    #: otherwise re-creates the same sweep/reserve under a new key.
    avoid_points: list[str] = field(default_factory=list)
    #: The task chosen by the last rotation is re-issued unchanged until
    #: this turn.  Without it the next idle pass rebuilds the same hold from
    #: the hull class and the rotation is undone after one turn
    #: (rotation-no-exit).
    pin_until: int = 0
    pin_role: str = ""
    pin_mission: int = 0
    pin_target: int = 0
    pin_waypoint: tuple[int, int] | None = None
    pin_speed: int = 0
    pin_reason: str = ""
    #: Rotation attempts that did not move the ship to a new point.  After
    #: :data:`ROTATION_ATTEMPT_LIMIT` the parking pass stops rotating (it
    #: pins the task instead), so a stuck hull cannot churn a new segment
    #: and event every turn.  Persisted with the book.
    no_exit_attempts: int = 0


@dataclass
class ParkingBook:
    """Last fallback task per ship, its age and the rotation count.

    A tiny per-race JSON file next to the RST (atomic write like the
    expansion :class:`RouteBook` and :class:`FuelWaitBook`): ``ships`` maps
    a ship id to the task key, the consecutive turns it was repeated, how
    often the ship was already rotated and the turn the run started.  The
    idle pass re-issues the same garrison/sweep/support order every turn;
    without this memory a ship parks for the whole match.
    """

    entries: dict[int, ParkingRecord] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def from_json(
        cls, data, *, path: Path | None = None
    ) -> "ParkingBook":
        entries: dict[int, ParkingRecord] = {}
        if isinstance(data, dict) and isinstance(data.get("ships"), dict):
            for key, item in data["ships"].items():
                try:
                    ship_id = int(key)
                except (TypeError, ValueError):
                    continue
                if ship_id <= 0 or not isinstance(item, dict):
                    continue
                try:
                    turns = int(item.get("turns", 0))
                    rotations = int(item.get("rotations", 0))
                    since = int(item.get("since", 0))
                    sweep_until = int(item.get("sweep_block_until", 0))
                except (TypeError, ValueError):
                    continue
                raw_avoid = item.get("avoid", [])
                avoid = (
                    [str(entry) for entry in raw_avoid if entry]
                    if isinstance(raw_avoid, list)
                    else []
                )
                raw_points = item.get("avoid_points", [])
                avoid_points = (
                    [str(entry) for entry in raw_points if entry]
                    if isinstance(raw_points, list)
                    else []
                )
                try:
                    pin_until = int(item.get("pin_until", 0))
                    pin_mission = int(item.get("pin_mission", 0))
                    pin_target = int(item.get("pin_target", 0))
                    pin_speed = int(item.get("pin_speed", 0))
                except (TypeError, ValueError):
                    continue
                entries[ship_id] = ParkingRecord(
                    key=str(item.get("key", "")),
                    turns=max(0, turns),
                    rotations=max(0, rotations),
                    since=max(0, since),
                    avoid=avoid[-6:],
                    sweep_point=str(item.get("sweep_point", "")),
                    sweep_block_until=max(0, sweep_until),
                    avoid_points=avoid_points[-6:],
                    pin_until=max(0, pin_until),
                    pin_role=str(item.get("pin_role", "")),
                    pin_mission=pin_mission,
                    pin_target=pin_target,
                    pin_waypoint=_json_point(item.get("pin_waypoint")),
                    pin_speed=max(0, pin_speed),
                    pin_reason=str(item.get("pin_reason", "")),
                    no_exit_attempts=max(
                        0, int(item.get("no_exit_attempts", 0) or 0)
                    ),
                )
        return cls(entries=entries, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "ParkingBook":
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

    def to_json(self) -> dict:
        return {
            "ships": {
                str(ship_id): {
                    "key": record.key,
                    "turns": record.turns,
                    "rotations": record.rotations,
                    "since": record.since,
                    "avoid": list(record.avoid),
                    "sweep_point": record.sweep_point,
                    "sweep_block_until": record.sweep_block_until,
                    "avoid_points": list(record.avoid_points),
                    "pin_until": record.pin_until,
                    "pin_role": record.pin_role,
                    "pin_mission": record.pin_mission,
                    "pin_target": record.pin_target,
                    "pin_waypoint": (
                        list(record.pin_waypoint)
                        if record.pin_waypoint is not None
                        else None
                    ),
                    "pin_speed": record.pin_speed,
                    "pin_reason": record.pin_reason,
                    "no_exit_attempts": record.no_exit_attempts,
                }
                for ship_id, record in sorted(self.entries.items())
            }
        }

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


def parking_state_path(
    world: World, settings: MilitarySettings | None = None
) -> Path | None:
    """Where the parking rotation book of *world* lives (next to the RST)."""
    settings = settings or MilitarySettings()
    return race_state_path(world, settings.parking_state_name)


def _waypoint_key(position: tuple[int, int] | None) -> str:
    """Stable JSON key of a waypoint position."""
    if position is None:
        return ""
    return f"{int(position[0])},{int(position[1])}"


def _held_waypoint_task(
    task: ShipTask, record: WaypointRecord, reason: str
) -> ShipTask:
    """Re-issue the held task of *record* with a real reason."""
    mission = record.hold_mission
    target_id = record.hold_target
    if mission in (MISSION_KILL, MISSION_INTERCEPT, MISSION_GATHER_FUEL):
        # The held combat target may be dead or now unreachable, and a held
        # fuel wait must never come back as mission 11 (the escalation just
        # broke it): keep the waypoint commitment but never repeat a stale
        # combat or parking order.
        mission = MISSION_EXPLORE
        target_id = 0
    return replace(
        task,
        mission=mission,
        waypoint=record.hold_position,
        waypoint_delta=None,
        speed=record.hold_speed,
        target_id=target_id,
        enemy=0,
        target_owner=0,
        clear_waypoint=False,
        reason=reason,
    )


def _default_defense_task(
    world: World,
    ship: Ship,
    task: ShipTask,
    reason: str,
    *,
    exclude: set[str] | frozenset[str] = frozenset(),
) -> ShipTask:
    """Replace a ping-pong task with a defence of a DIFFERENT world.

    Worlds at an *exclude* waypoint are skipped, and so is the world under
    the ship: the old handoff picked the nearest own world, which was often
    the point the ship already stood on, and the task ended as "already at
    the target, hold position".  The result carries a real waypoint, not
    only a target id: the garrison planner ignores the id and would keep the
    ship exactly where it was.  With no other world the ship patrols instead
    of holding.

    Terraformer hulls are special: they must never be handed off to a mild
    planet.  They are routed to a big-need target, or held in place with no
    target when there is no big-need planet.
    """
    if hull_terraform_direction(ship.hull, own_race(world)):
        current = _waypoint_key((ship.xShip, ship.yShip))
        target = terraform_big_need_target(
            world,
            ship.hull,
            race=own_race(world),
            position=(ship.xShip, ship.yShip),
        )
        if target is not None:
            position = target.position or world.map.planet_position(target.id)
            if position is not None:
                target_key = _waypoint_key(position)
                if target_key not in exclude and target_key != current:
                    moved = _task_to(
                        world,
                        task,
                        position,
                        MISSION_EXPLORE,
                        reason=(
                            f"{reason}; terraformer hull: big-need target "
                            f"planet #{target.id} at "
                            f"({position[0]}, {position[1]})"
                        ),
                    )
                    return replace(
                        moved, target_id=target.id, enemy=0, target_owner=0
                    )
        return replace(
            task,
            mission=MISSION_EXPLORE,
            waypoint=None,
            waypoint_delta=None,
            speed=0,
            target_id=0,
            enemy=0,
            target_owner=0,
            clear_waypoint=bool(ship.xWay or ship.yWay),
            reason=(
                f"{reason}; terraformer hull: no big-need target, hold in place"
            ),
        )

    current = _waypoint_key((ship.xShip, ship.yShip))
    best: tuple[int, float, int, tuple[int, int]] | None = None
    for planet in world.owned_planets:
        position = planet.position or world.map.planet_position(planet.id)
        if position is None or _waypoint_key(position) in exclude:
            continue
        if _waypoint_key(position) == current:
            # Never hand off to the point the ship is already at.
            continue
        distance = world.map.distance((ship.xShip, ship.yShip), position)
        warp = _travel_warp(ship, distance, urgent=False)
        candidate = (0 if warp > 0 else 1, distance, planet.id, position)
        if best is None or candidate[:3] < best[:3]:
            best = candidate
    if best is None:
        # No other world: patrol toward the map centre so the task still
        # moves the ship.  A stationary fallback at the current point is
        # exactly the handoff hold this is supposed to end.
        point = _patrol_point(world, ship)
        if world.map.distance((ship.xShip, ship.yShip), point) > 1:
            moved = _task_to(
                world,
                task,
                point,
                MISSION_EXPLORE,
                reason=f"{reason}; no other world: patrol to {point}",
            )
            return replace(moved, target_id=0, enemy=0, target_owner=0)
        return replace(
            task,
            mission=MISSION_EXPLORE,
            waypoint=None,
            waypoint_delta=None,
            speed=0,
            target_id=0,
            enemy=0,
            target_owner=0,
            clear_waypoint=bool(ship.xWay or ship.yWay),
            reason=f"{reason}; no other world and no patrol point: holding",
        )
    _kind, _distance, planet_id, destination = best
    moved = _task_to(
        world,
        task,
        destination,
        MISSION_EXPLORE,
        reason=(
            f"{reason}; new target planet #{planet_id} at "
            f"({destination[0]}, {destination[1]})"
        ),
    )
    return replace(moved, target_id=planet_id, enemy=0, target_owner=0)


def _pingpong_handoff(
    world: World,
    ship: Ship,
    task: ShipTask,
    record: WaypointRecord,
    note: str,
) -> ShipTask:
    """End a ping-pong for good and give the ship a defence task."""
    pair = {
        key
        for key in (
            record.last,
            record.prior,
            record.hold_key,
            _waypoint_key(task.waypoint),
        )
        if key
    }
    record.exhausted.update(pair)
    record.hold_key = ""
    record.hold_until = 0
    record.last = ""
    record.prior = ""
    record.held_turns = 0
    # The pair is exhausted for good: a later request for either point is
    # handed to the defender again instead of starting a new hold.  Its old
    # ban entries are never consulted again because the exhausted set is
    # checked first.
    record.strikes = PINGPONG_STRIKE_LIMIT
    return _default_defense_task(
        world,
        ship,
        task,
        f"{task.reason}; {note}",
        exclude=record.exhausted,
    )


def stabilize_waypoint_history(
    world: World,
    tasks,
    book: WaypointHistoryBook,
    *,
    turn: int | None = None,
    ban_turns: int = PINGPONG_BAN_TURNS,
    hold_turns: int = PINGPONG_HOLD_TURNS,
    hold_limit: int = PINGPONG_HOLD_LIMIT,
    ledger: TaskLedger | None = None,
    intent_events: dict[int, str] | None = None,
) -> list[ShipTask]:
    """Stop one ship from alternating between two planners' waypoints.

    An A-B-A sequence (the current waypoint equals the one from two turns
    ago) bans B and holds A for a few turns.  While the hold lasts, another
    planner asking for a different point gets the held task instead; a
    banned point with no hold falls back to a one-turn hold.  Repeating the
    same pair doubles the ban, and an *expired* ban is re-armed instead of
    being forgotten: the history never lets the ship back into the pair.
    After :data:`PINGPONG_STRIKE_LIMIT` bans the ship is handed to the
    defender with a plain stationary task instead of holding forever.
    A hold also ends after *hold_limit* consecutive turns, and once the
    strikes are exhausted a banned point is handed off immediately -- the
    hold is never resumed.  Both points of the pair are then remembered as
    exhausted: a later request for either one is handed off again, even
    after a ban would have expired, and the defender never picks a world
    at an exhausted waypoint.  Stationary orders end the chase but keep the
    bans.
    """
    turn = world.turn if turn is None else int(turn)
    originals = {task.ship_id: task for task in tasks}
    result: list[ShipTask] = []
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        key = _waypoint_key(task.waypoint) if task.speed > 0 else ""
        record = book.entries.get(task.ship_id)
        if entry is None or not key:
            if record is not None:
                record.prior = record.last
                record.last = ""
                record.hold_key = ""
                record.hold_until = 0
                record.held_turns = 0
            result.append(task)
            continue
        if task.load or task.planet_load or task.unload:
            # A cargo order is paired with planet orders; re-issuing a held
            # mission without its cargo package would make PHost flag the
            # turn.  Leave cargo runs to the expansion planner.
            result.append(task)
            continue
        urgent = task.mission in (
            MISSION_KILL,
            MISSION_INTERCEPT,
            MISSION_GATHER_FUEL,
        ) or getattr(task, "fuel_give", None) is not None or (
            getattr(task, "fuel_target", None) is not None
        ) or bool(getattr(task, "logistics", False))
        if record is None:
            book.entries[task.ship_id] = WaypointRecord(last=key)
            result.append(task)
            continue
        # The hold is a short brake, never a second, longer commitment: log
        # its end once and release it before the ban is consulted again.
        if record.hold_key and record.hold_until <= turn:
            task = replace(
                task,
                reason=(
                    f"{task.reason}; hold over: waypoint {record.hold_key} "
                    f"of planner {record.hold_role or '?'} released after "
                    f"turn {record.hold_until}"
                ),
            )
            record.hold_key = ""
            record.hold_until = 0
        if not urgent and key in record.exhausted:
            # The pair already used its two bans: never enter it again, not
            # even when the other point is requested or a ban expired.
            task = _pingpong_handoff(
                world,
                entry.ship,
                task,
                record,
                (
                    f"waypoint {key} belongs to an exhausted ping-pong "
                    "pair: handing the task to the defender"
                ),
            )
            result.append(task)
            continue
        held = False
        if (
            not urgent
            and record.hold_until > turn
            and record.hold_key
            and record.hold_key != key
            and record.hold_position is not None
        ):
            task = _held_waypoint_task(
                task,
                record,
                f"{task.reason}; held waypoint {record.hold_key} "
                f"(A-B-A ping-pong, planner {record.hold_role or task.role}, "
                f"since turn {record.hold_since or '?'} until "
                f"{record.hold_until})",
            )
            key = record.hold_key
            held = True
        if not urgent and key in record.banned:
            expiry = record.banned[key]
            ban_note = f"ban active until turn {expiry}"
            if record.strikes >= PINGPONG_STRIKE_LIMIT:
                # Two bans were not enough to break the pair: stop holding
                # and hand the ship to the defender.  This applies to an
                # active ban too -- waiting it out is what froze the fleet.
                task = _pingpong_handoff(
                    world,
                    entry.ship,
                    task,
                    record,
                    (
                        f"waypoint {key} banned {record.strikes} times "
                        "after a 2-position ping-pong: handing the task to "
                        "the defender"
                    ),
                )
                key = ""
                result.append(task)
                continue
            if expiry <= turn:
                # The ban expired and the same pair came back.  Do not
                # re-arm it for another hold: the pair is exhausted, so the
                # ship is handed to the defender with a third point instead.
                # The ban is kept in the book (doubled) only as history.
                record.strikes = min(
                    record.strikes + 1, PINGPONG_STRIKE_LIMIT
                )
                duration = ban_turns * (2 ** (record.strikes - 1))
                record.banned[key] = turn + duration
                task = _pingpong_handoff(
                    world,
                    entry.ship,
                    task,
                    record,
                    (
                        f"waypoint {key} came back after its ban expired: "
                        "the pair is exhausted, handing the task to the "
                        "defender"
                    ),
                )
                key = ""
                result.append(task)
                continue
            fallback = (
                record.hold_key
                if record.hold_until > turn
                and record.hold_key not in record.banned
                and record.hold_position is not None
                else ""
            )
            if fallback:
                task = _held_waypoint_task(
                    task,
                    record,
                    f"{task.reason}; waypoint {key} banned after a "
                    f"2-position ping-pong ({ban_note}): holding "
                    f"{fallback}",
                )
                key = fallback
                held = True
            else:
                task = replace(
                    task,
                    mission=MISSION_EXPLORE,
                    waypoint=None,
                    waypoint_delta=None,
                    speed=0,
                    target_id=0,
                    enemy=0,
                    target_owner=0,
                    clear_waypoint=bool(entry.ship.xWay or entry.ship.yWay),
                    reason=(
                        f"{task.reason}; waypoint {key} banned after a "
                        f"2-position ping-pong ({ban_note}): holding one turn"
                    ),
                )
                key = ""
                held = True
        if key:
            if not urgent and key == record.prior and key != record.last:
                if record.strikes >= PINGPONG_STRIKE_LIMIT:
                    task = _pingpong_handoff(
                        world,
                        entry.ship,
                        task,
                        record,
                        (
                            f"A-B-A ping-pong after {record.strikes} bans: "
                            "handing the task to the defender"
                        ),
                    )
                    result.append(task)
                    continue
                duration = hold_turns
                if record.last:
                    record.strikes = min(
                        record.strikes + 1, PINGPONG_STRIKE_LIMIT
                    )
                    duration = ban_turns * (2 ** (record.strikes - 1))
                    record.banned[record.last] = turn + duration
                record.hold_key = key
                record.hold_mission = task.mission
                record.hold_target = task.target_id
                record.hold_position = task.waypoint
                record.hold_speed = task.speed
                record.hold_role = task.role
                record.hold_since = turn
                record.hold_until = min(turn + hold_turns, turn + duration)
                task = replace(
                    task,
                    reason=(
                        f"{task.reason}; A-B-A ping-pong: banned "
                        f"{record.last} for {duration} turns, holding {key} "
                        f"from turn {turn} to {record.hold_until} "
                        f"(planner {task.role})"
                    ),
                )
            record.prior = record.last
            record.last = key
        if held:
            record.held_turns += 1
            if record.held_turns >= hold_limit:
                task = _pingpong_handoff(
                    world,
                    entry.ship,
                    task,
                    record,
                    (
                        f"held {record.held_turns} turns in a row (limit "
                        f"{hold_limit}): handing the task to the defender"
                    ),
                )
        else:
            record.held_turns = 0
        result.append(task)
    for ship_id in list(book.entries):
        if ship_id not in world.ships:
            book.entries.pop(ship_id, None)
    # I6 hook: a ping-pong handoff is a real event for the ledger, so
    # ``reconcile`` can require a deadline instead of a silent re-arm.
    if intent_events is not None:
        for task in result:
            original = originals.get(task.ship_id)
            if original is None:
                continue
            if (
                task.target_id != original.target_id
                or task.waypoint != original.waypoint
            ) and (
                "handing the task to the defender" in task.reason
                or "held waypoint" in task.reason
            ):
                intent_events[task.ship_id] = "handoff"
                if ledger is not None and getattr(
                    ledger, "mode", "off"
                ) != "off":
                    intent = ledger.ships.get(task.ship_id)
                    if intent is not None:
                        ledger.mark(
                            task.ship_id,
                            "handoff",
                            deadline_turn=(
                                intent.deadline_turn
                                or turn + ledger.hold_grace
                            ),
                            turn=turn,
                            reason="ping-pong handoff",
                        )
    return result


def drop_banned_scout_targets(
    world: World,
    waypoint_book: WaypointHistoryBook,
    scout_book: ScoutBook,
) -> None:
    """Forget a scout target whose waypoint the ping-pong book banned.

    The scout memory would otherwise keep asking for the banned planet,
    the waypoint history would keep refusing it, and the ship would stay in
    the held/banned loop for the whole match.
    """
    for ship_id, record in waypoint_book.entries.items():
        scout_record = scout_book.entries.get(ship_id)
        if scout_record is None or scout_record.target_id <= 0:
            continue
        position = world.map.planet_positions.get(scout_record.target_id)
        key = _waypoint_key(position)
        if position is not None and (
            key in record.banned or key in record.exhausted
        ):
            scout_book.forget(ship_id)
            scout_book.notes[ship_id] = (
                f"planet #{scout_record.target_id} is a banned ping-pong "
                "waypoint: scout target dropped"
            )


def _role_target_valid(world: World, role: str, target_id: int) -> bool:
    """True while the target a role was assigned for is still known.

    A role with no target (garrison, patrol) has nothing to lose and stays
    valid.  A combat role whose target turned friendly (captured or an ally
    contact) is stale: the FIX-03 rule forbids fighting teammates.
    """
    if target_id <= 0:
        return True
    known = (
        target_id in world.planets
        or target_id in world.ships
        or any(target.id == target_id for target in world.rst.targets)
        or target_id in world.map.target_positions
    )
    if not known:
        return False
    owner, point = _known_target(world, target_id)
    if point is None:
        return False
    contact = any(target.id == target_id for target in world.rst.targets)
    if (
        contact
        and role in COMBAT_ROLES
        and owner != 0
        and world.is_friendly(owner)
    ):
        # The contact turned out to be a teammate (FIX-03): never fight it.
        return False
    return True


def _role_change_urgent(
    record: RoleRecord,
    assignment: RoleAssignment,
    target_valid: bool,
    threat_ids: set[int],
) -> bool:
    """True when the old role must yield now, regardless of the cooldown.

    That is an explicit loss of the target, a dry ship that must refuel
    (or a refuelled one that can leave the fuel source), a new combat role
    against a non-combat one, or a target that just became a threat.
    """
    if not target_valid:
        return True
    if assignment.role == "refuel" and record.role != "refuel":
        return True
    if record.role == "refuel" and assignment.role != "refuel":
        return True
    if assignment.role in COMBAT_ROLES and record.role not in COMBAT_ROLES:
        return True
    return (
        assignment.target_id in threat_ids
        and record.target_id not in threat_ids
    )


def _more_specialized_role(first: str, second: str) -> str:
    """The more combat/specialised of two roles (a tie keeps *first*)."""
    if ROLE_SPECIALISATION.get(second, -1) > ROLE_SPECIALISATION.get(
        first, -1
    ):
        return second
    return first


def _role_label(role: str, target_id: int) -> str:
    """Role name with its target, so "escort <-> escort" says what changed."""
    return f"{role} #{target_id}" if target_id else role


def _held_assignment(
    world: World,
    assignment: RoleAssignment,
    record: RoleRecord,
    reason: str,
) -> RoleAssignment:
    """Keep the remembered role/target of *record* with a real reason."""
    position = None
    if record.target_id > 0:
        _owner, position = _known_target(world, record.target_id)
    return replace(
        assignment,
        role=record.role,
        priority=record.priority or assignment.priority,
        target_id=record.target_id,
        target_position=position,
        reserved=record.reserved,
        reason=reason,
    )


def stabilize_roles(
    world: World,
    assignments: dict[int, RoleAssignment],
    book: RoleHistoryBook,
    *,
    hold_turns: int = ROLE_HOLD_TURNS,
    flip_limit: int = ROLE_FLIP_LIMIT,
    threats=(),
) -> dict[int, RoleAssignment]:
    """Keep each ship's role sticky for a few turns (FIX-09).

    A role is held while its target is valid and the cooldown has not
    elapsed; a lost target, a new threat or a dry ship may change it at
    once.  When the same A<->B pair has alternated more than *flip_limit*
    times, the more combat/specialised role is fixed instead of letting
    the ship ping-pong forever.
    """
    threat_ids = {threat.target_id for threat in threats}
    result: dict[int, RoleAssignment] = {}
    for ship_id in sorted(assignments):
        assignment = assignments[ship_id]
        entry = world.ships.get(ship_id)
        if entry is None:
            result[ship_id] = assignment
            continue
        record = book.entries.get(ship_id)
        if record is None:
            book.remember(ship_id, assignment, world.turn)
            result[ship_id] = assignment
            continue
        if record.role == assignment.role:
            book.refresh(ship_id, assignment)
            result[ship_id] = assignment
            continue
        target_valid = _role_target_valid(
            world, record.role, record.target_id
        )
        elapsed = max(0, world.turn - record.since)
        if not _role_change_urgent(
            record, assignment, target_valid, threat_ids
        ) and elapsed < hold_turns:
            result[ship_id] = _held_assignment(
                world,
                assignment,
                record,
                f"hold {record.role}: "
                + (
                    f"target #{record.target_id} still valid"
                    if record.target_id
                    else "no target lost"
                )
                + f", role cooldown {elapsed}/{hold_turns} turns "
                f"(wanted {assignment.role})",
            )
            continue
        requested = assignment.role
        flips = record.flips + 1 if requested == record.prior else 0
        if requested == record.prior and flips > flip_limit:
            chosen = _more_specialized_role(record.role, requested)
            if chosen != requested:
                record.flips = flips
                old_label = _role_label(
                    record.prior or record.role, record.target_id
                )
                new_label = _role_label(requested, assignment.target_id)
                if old_label == new_label:
                    reason = (
                        f"hold {record.role}: {requested} requested again "
                        f"with the same target #{assignment.target_id}; "
                        "keeping the more specialised role"
                    )
                else:
                    reason = (
                        f"hold {record.role}: {old_label} <-> "
                        f"{new_label} alternated {flips} times, keeping "
                        "the more specialised role"
                    )
                result[ship_id] = _held_assignment(
                    world, assignment, record, reason
                )
                continue
        record.prior = record.role
        record.role = requested
        record.since = world.turn
        record.target_id = assignment.target_id
        record.priority = assignment.priority
        record.reserved = assignment.reserved
        record.flips = flips
        result[ship_id] = assignment
    for ship_id in list(book.entries):
        if ship_id not in world.ships:
            book.entries.pop(ship_id, None)
    return result


# ---------------------------------------------------------------------------
# Fleet balance: role diversity and waypoint caps (FIX-BATCH-2)
# ---------------------------------------------------------------------------
def _task_facts(task) -> TaskFacts:
    """Ledger facts of one task without a World (arbitration only)."""
    facts = TaskFacts.from_task(task)
    facts.owner = task_owner(task)
    facts.rank = task_rank(task)
    facts.deliberate = task_is_deliberate(task)
    return facts


def _dedupe_tasks(tasks, ledger: TaskLedger | None = None) -> list[ShipTask]:
    """One task per ship; the last planner wins (expansion > hisss > idle).

    With *ledger* the winner is arbitrated by the owner table of
    :mod:`vgap_bot.task_ledger` (spec 3.3): a deliberate task first, then
    owner priority, then command rank, then continuity.  In ``shadow`` the
    old last-wins winner is kept and only its ``task_id``/``owner`` are
    recorded; ``enforce`` may pick another winner.  Without a ledger the
    behaviour is exactly the old one.
    """
    if ledger is None or getattr(ledger, "mode", "shadow") == "off":
        by_ship: dict[int, ShipTask] = {}
        order: list[int] = []
        for task in tasks:
            if task.ship_id not in by_ship:
                order.append(task.ship_id)
            by_ship[task.ship_id] = task
        return [by_ship[ship_id] for ship_id in order]
    if getattr(ledger, "mode", "shadow") == "enforce":
        choices = ledger.choose(
            tasks,
            facts_of=_task_facts,
            owner_of=task_owner,
            rank_of=task_rank,
            deliberate_of=task_is_deliberate,
        )
        return [choice.applied() for choice in choices]
    # Shadow: keep the old winner (commands must not change), but claim its
    # stable identity and record the losers as contended.
    by_ship = {}
    order = []
    losers: dict[int, list[ShipTask]] = {}
    for task in tasks:
        ship_id = task.ship_id
        if ship_id not in by_ship:
            order.append(ship_id)
        elif by_ship[ship_id] is not task:
            losers.setdefault(ship_id, []).append(by_ship[ship_id])
        by_ship[ship_id] = task
    result: list[ShipTask] = []
    for ship_id in order:
        winner = by_ship[ship_id]
        choice = ledger.claim(
            winner,
            losers.get(ship_id, ()),
            facts=_task_facts(winner),
        )
        # ``choose`` records the baseline for ``reconcile``; the shadow path
        # claims directly, so store it here too (memory-only).
        ledger.set_baseline(ship_id, winner)
        result.append(choice.applied())
    return result


def _owned_points(world: World) -> list[tuple[int, tuple[int, int]]]:
    """(planet id, position) of every owned planet with known coordinates."""
    points: list[tuple[int, tuple[int, int]]] = []
    for planet in world.owned_planets:
        position = planet.position or world.map.planet_position(planet.id)
        if position is not None:
            points.append((planet.id, position))
    return points


def _unknown_points(world: World) -> list[tuple[int, int]]:
    """Map planets this player has no RST entry for (worth scouting)."""
    return [
        position
        for planet_id, position in sorted(world.map.planet_positions.items())
        if planet_id not in world.planets
    ]


def _return_reserve(
    world: World, ship: Ship, position: tuple[int, int]
) -> int:
    """Fuel needed to get from *position* back to fuel or an own world.

    A partial move that cannot pay for the way back strands the ship and
    feeds the fuel-wait deadlock (FIX-07), so it is only allowed when this
    reserve stays in the tank.
    """
    source = _nearest_fuel_planet(world, position)
    distance = source[0] if source is not None else None
    if distance is None:
        own = _nearest_own_planet(world, position)
        if own is None:
            return 0
        distance = own[0]
    if distance <= 1:
        return 0
    # The way back is a multi-turn cruise: warp 2 is the most fuel
    # efficient moving warp, so that is the honest reserve estimate.
    return fuel_reserve(fuel_usage(ship, distance, MIN_MOVING_WARP))


def _partial_move_fuel(
    world: World, ship: Ship, step: tuple[int, int], warp: int
) -> int:
    """Outbound burn to *step* plus the reserve for the way back."""
    outbound = fuel_usage(
        ship, world.map.distance((ship.xShip, ship.yShip), step), warp
    )
    return outbound + _return_reserve(world, ship, step)


def _target_point(world: World, target_id: int) -> tuple[int, int] | None:
    """Known position of a target id (planet, own/enemy ship or contact)."""
    target_id = int(target_id or 0)
    if target_id <= 0:
        return None
    planet = world.planet(target_id)
    if planet is not None:
        return planet.position or world.map.planet_position(target_id)
    point = world.map.planet_position(target_id)
    if point is not None:
        return point
    entry = world.ships.get(target_id)
    if entry is not None:
        return entry.position
    return world.map.target_positions.get(target_id)


def _task_fuel_budget(
    world: World, task: ShipTask, ship: Ship
) -> FuelBudget:
    """Fuel budget of one task (spec 2.2).

    ``out`` is the burn to the target at the planned warp, ``back`` the
    reserve to the nearest fuel/own world at warp 2, and ``available`` the
    fuel expected at the target: the projected surface + mined core of a
    known planet, 0 for a known dry one and ``back`` for a neutral or
    unscouted target (optimistic, 99 % surface).  ``reserve`` and
    ``required`` follow the formula; this helper never changes the task or
    ``plan_leg_fuel``.
    """
    position = (ship.xShip, ship.yShip)
    target_id = max(0, int(getattr(task, "target_id", 0) or 0))
    destination = getattr(task, "waypoint", None)
    if destination is None:
        destination = _target_point(world, target_id) or position
    distance = (
        world.map.distance(position, destination)
        if destination != position
        else 0.0
    )
    warp = int(getattr(task, "speed", 0) or 0)
    moving = warp > 0 or getattr(task, "waypoint", None) is not None
    if not moving:
        # A hold has no leg this turn: verify must not report a burn (and a
        # hard_short) for a trip the ship is not making.
        warp = 0
    elif warp <= 0 and distance > 1:
        warp = _travel_warp(ship, distance, urgent=False)
    load = 0
    cargo = getattr(task, "load", None) or {}
    absolute = cargo.get(expansion_rules.SHIP_CARGO_FUEL)
    if absolute is not None:
        load = max(0, int(absolute) - int(ship.eleN))
    # The load is in the tank before departure, so it also raises the mass.
    out = fuel_usage(ship, distance, warp, extra_fuel=load) if warp > 0 else 0
    back = _return_reserve(world, ship, destination)
    planet = world.planet(target_id) if target_id else None
    known = planet is not None and planet.owner != 0
    available = back
    basis = "unknown-optimistic"
    margin = 0
    if known and planet is not None:
        turns = (
            max(1, int(math.ceil(distance / float(warp * warp))))
            if warp > 0
            else 1
        )
        surface = max(0, planet.mined("N"))
        core = max(0, planet.ground("N"))
        arrival = surface + min(core, fuel_mining_rate(planet) * turns)
        available = arrival
        if arrival > 0:
            basis = "known-surface" if surface > 0 else "projected-mining"
            if load > 0 and out > 0:
                # The 20 % surcharge is a *load* margin (plan_leg_fuel): a
                # task that actually refuels here carries it, a plain leg
                # reports the hard formula.
                margin = max(1, int(math.ceil(out * 0.2)))
        else:
            basis = "dry"
    source = int(getattr(task, "load_planet", 0) or 0)
    if not source and planet is not None:
        source = planet.id
    return FuelBudget.compute(
        out,
        back,
        available,
        margin=margin,
        on_board=max(0, int(ship.eleN)),
        load=load,
        source_planet_id=source,
        basis=basis,
    )


def apply_ship_fuel_policies(
    world: World,
    tasks,
    policies: dict[int, dict],
) -> tuple[list[ShipTask], dict[int, dict]]:
    """Apply per-ship playbook logistics policy to planned tasks (Stage 4E).

    *policies* maps ``ship_id`` to ``{"margin_pct": int, "round_trip": bool}``.
    Only a moving task with a paired planet fuel load is changed: the load is
    recalculated from the real one-way burn and the task warp, keeping the
    matching ``0x19`` planet value balanced (the planet gives what the ship
    takes).  A task without a paired fuel load or of a ship-to-ship transfer
    is left untouched and reported as skipped.  Returns ``(tasks, outcomes)``
    with one outcome per ship (``status`` ``applied`` or ``skipped``).
    """
    result = list(tasks)
    outcomes: dict[int, dict] = {}
    for index, task in enumerate(result):
        policy = policies.get(task.ship_id)
        if policy is None:
            continue
        entry = world.ships.get(task.ship_id)
        if entry is None:
            outcomes[task.ship_id] = {
                "status": "skipped",
                "reason": f"ship {task.ship_id} is not in the world",
            }
            continue
        ship = entry.ship
        if (
            getattr(task, "fuel_target", None) is not None
            or getattr(task, "fuel_give", None) is not None
        ):
            outcomes[task.ship_id] = {
                "status": "skipped",
                "reason": "task is a ship-to-ship fuel transfer",
            }
            continue
        destination = getattr(task, "waypoint", None)
        if destination is None:
            destination = _target_point(world, int(task.target_id or 0))
        if destination is None:
            destination = entry.position
        distance = (
            world.map.distance(entry.position, destination)
            if destination != entry.position
            else 0.0
        )
        warp = int(getattr(task, "speed", 0) or 0)
        if warp <= 0 or distance <= 1 or getattr(task, "waypoint", None) is None:
            outcomes[task.ship_id] = {
                "status": "skipped",
                "reason": "task does not move this turn",
            }
            continue
        load = dict(getattr(task, "load", None) or {})
        planet_load = dict(getattr(task, "planet_load", None) or {})
        source_id = int(getattr(task, "load_planet", 0) or 0)
        planned_fuel = load.get(expansion_rules.SHIP_CARGO_FUEL)
        if (
            planned_fuel is None
            or source_id <= 0
            or PLANET_CARGO_N not in planet_load
        ):
            outcomes[task.ship_id] = {
                "status": "skipped",
                "reason": "task has no paired planet fuel load",
            }
            continue
        margin_pct = max(0, min(100, int(policy.get("margin_pct", 0))))
        round_trip = bool(policy.get("round_trip", False))
        one_way = fuel_usage(ship, distance, warp)
        back = one_way
        margin_fuel = (
            max(1, int(math.ceil(one_way * margin_pct / 100.0)))
            if margin_pct > 0 and one_way > 0
            else 0
        )
        desired = one_way + margin_fuel + (back if round_trip else 0)
        desired = min(fuel_tank(ship), max(int(ship.eleN), desired))
        old_fuel = int(planned_fuel)
        old_granted = max(0, old_fuel - int(ship.eleN))
        old_planet_left = max(0, int(planet_load[PLANET_CARGO_N]))
        reserve = 0 if int(ship.eleN) < 1 else FUEL_PLANET_RESERVE
        headroom = max(0, old_planet_left - reserve)
        max_granted = old_granted + headroom
        max_granted = min(
            max_granted, max(0, fuel_tank(ship) - int(ship.eleN))
        )
        new_granted = min(max(0, desired - int(ship.eleN)), max_granted)
        new_fuel = int(ship.eleN) + new_granted
        delta = new_fuel - old_fuel
        if new_granted > 0:
            load[expansion_rules.SHIP_CARGO_FUEL] = new_fuel
            planet_load[PLANET_CARGO_N] = old_planet_left - delta
        else:
            load.pop(expansion_rules.SHIP_CARGO_FUEL, None)
            planet_load.pop(PLANET_CARGO_N, None)
        reason = task.reason
        if delta:
            reason = (
                f"{task.reason}; ship logistics policy (margin {margin_pct} %, "
                f"round_trip={round_trip}): load {new_granted} kt instead of "
                f"{old_granted} kt (one-way {one_way} kt, desired {desired} kt)"
            )
            result[index] = replace(
                task, load=load, planet_load=planet_load, reason=reason
            )
        outcomes[task.ship_id] = {
            "status": "applied",
            "task_id": getattr(task, "task_id", ""),
            "old_fuel": old_fuel,
            "new_fuel": new_fuel,
            "old_granted": old_granted,
            "new_granted": new_granted,
            "one_way": one_way,
            "desired": desired,
            "margin_pct": margin_pct,
            "round_trip": round_trip,
            "changed": delta != 0,
        }
    return result, outcomes


def _enforce_fuel_budget(
    world: World,
    tasks,
    ledger: TaskLedger,
    *,
    turn: int | None = None,
) -> list[ShipTask]:
    """Report the hard fuel rule of increment 1 (I4), never change a task.

    candidate-v4: cutting the warp or clearing the waypoint of hard-short
    hulls (mostly scouts: 190 warp reductions, 11 cleared waypoints) cost
    command churn without a measurable benefit.  The budget and a
    ``fuel_short`` event go to the ledger; the task keeps its warp and
    waypoint (report-only).
    """
    turn = world.turn if turn is None else int(turn)
    result: list[ShipTask] = []
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        if entry is None:
            result.append(task)
            continue
        budget = _task_fuel_budget(world, task, entry.ship)
        if budget.hard_short:
            ledger.update_fuel(task.ship_id, budget, turn=turn)
            ledger.mark(
                task.ship_id,
                "fuel_short",
                turn=turn,
                extra={
                    "on_board": budget.on_board,
                    "load": budget.load,
                    "out": budget.out,
                },
            )
        elif budget.shortfall:
            ledger.mark(
                task.ship_id,
                "fuel_short",
                turn=turn,
                extra={"missing": budget.shortfall},
            )
        result.append(task)
    return result


def _task_to(
    world: World,
    task: ShipTask,
    destination: tuple[int, int],
    mission: int,
    *,
    reason: str,
    urgent: bool = False,
    enemy: int = 0,
) -> ShipTask:
    """Retarget *task*, keeping it legal (fuel, no warp 0 with a waypoint).

    A cargo mission that is turned into something else loses its paired load
    and planet orders: delivering the old package to a new target would make
    PHost flag the turn as materialized.
    """
    ship = world.ships[task.ship_id].ship
    distance = world.map.distance((ship.xShip, ship.yShip), destination)
    cleared: dict = {}
    if mission != MISSION_COLONIZE:
        cleared = {
            "load": {},
            "planet_load": {},
            "load_planet": 0,
            "fcode": None,
            "unload": {},
        }
    if distance <= 1:
        return replace(
            task,
            mission=mission,
            waypoint=None,
            speed=0,
            waypoint_delta=None,
            target_id=0,
            enemy=enemy,
            reason=f"{reason}; already at the target, hold position",
            **cleared,
        )
    warp = _travel_warp(ship, distance, urgent=urgent)
    if warp <= 0:
        source = _fuel_source_here(world, ship)
        if source is not None:
            return replace(
                task,
                mission=MISSION_GATHER_FUEL,
                waypoint=None,
                speed=0,
                waypoint_delta=None,
                target_id=0,
                enemy=0,
                reason=f"{reason}; gather fuel at {source.id} first",
                **cleared,
            )
        # Not enough fuel for the whole leg: move part-way toward the
        # target instead of freezing with fuel in the tank (FIX-106
        # criterion: no unjustified idle ship with fuel on board).
        if ship.eleN >= 1 and mission_needs_fuel(mission):
            origin = (ship.xShip, ship.yShip)
            for fraction in (0.5, 0.25, 0.125, 0.0625):
                step = (
                    round(origin[0] + fraction * (destination[0] - origin[0])),
                    round(origin[1] + fraction * (destination[1] - origin[1])),
                )
                step_distance = world.map.distance(origin, step)
                if step_distance <= 1:
                    continue
                step_warp = _travel_warp(
                    ship, step_distance, urgent=urgent
                )
                if step_warp > 0 and ship.eleN >= _partial_move_fuel(
                    world, ship, step, step_warp
                ):
                    return replace(
                        task,
                        mission=mission,
                        waypoint=step,
                        speed=step_warp,
                        waypoint_delta=None,
                        target_id=0,
                        enemy=enemy,
                        reason=(
                            f"{reason}; destination unreachable on fuel "
                            f"{ship.eleN}, moving as far as fuel allows"
                        ),
                        **cleared,
                    )
        return replace(
            task,
            mission=MISSION_EXPLORE,
            waypoint=None,
            speed=0,
            waypoint_delta=None,
            target_id=0,
            enemy=0,
            reason=f"{reason}; no fuel to move",
            **cleared,
        )
    return replace(
        task,
        mission=mission,
        waypoint=destination,
        speed=warp,
        waypoint_delta=None,
        target_id=0,
        enemy=enemy,
        reason=reason,
        **cleared,
    )


def _parking_key(task: ShipTask) -> str:
    """Stable key of one fallback task (mission, target and role)."""
    return f"{task.mission}:{task.target_id}:{task.role}"


def _is_parked_task(task: ShipTask) -> bool:
    """True for a stationary fallback order the rotation may replace.

    A deliberate stay (cargo transfer, fuel load, combat at the planet,
    towing, cloak, colony) is not a fallback: only a plain hold, a sensor
    sweep, a support reserve or a fuel-gather hold *without* a load is.
    The last one is the source-hold-no-load pattern: a mission-11 hold at
    an exhausted source repeated for a whole match because the rotation
    skipped it by mission number.
    """
    if task.speed > 0 or task.waypoint is not None:
        return False
    if task.pair_id or task.pair_role:
        # A pair half is not a fallback: the pair is rotated/cancelled as a
        # whole by the tanker/tow planner, never by the parking timeout.
        return False
    if task.mission not in (
        MISSION_EXPLORE,
        MISSION_SENSOR_SWEEP,
        MISSION_GATHER_FUEL,
    ):
        return False
    if task.load or task.planet_load or task.unload:
        return False
    if task.fuel_give is not None or task.fuel_target is not None:
        return False
    if task.role == "support" and "terraforming planet" in task.reason:
        # A terraformer holding orbit over an off-optimum planet is doing
        # its job, not parking: the rotation must not pull it away before
        # the temperature reaches 50.
        return False
    return True


def _hold_is_justified(
    world: World, task: ShipTask, intent=None
) -> bool:
    """True when a stationary task is a real job, not an idle hold (I3).

    Only a concrete reason justifies a hold: an active pair/tow, a cargo or
    fuel transfer (a fuel load counts), a colonize/tow/special mission.  A
    deadline or a defender/garrison label alone is *not* enough -- that made
    the hold renew itself forever instead of being resolved or written off
    after the grace (T1 ``STALL_EVENTS`` expiry).
    """
    if task.speed > 0 or task.waypoint is not None:
        return True
    if isinstance(intent, TaskLedger):
        intent = intent.ships.get(task.ship_id)
    if intent is not None and (
        getattr(intent, "pair_id", "")
        or getattr(intent, "pair_role", "")
        or getattr(intent, "tow_id", 0)
    ):
        return True
    if task.tow or task.fuel_give is not None or task.fuel_target is not None:
        return True
    if task.pair_id or task.pair_role:
        return True
    if task.logistics:
        return True
    if task.load or task.planet_load or task.unload:
        return True
    if task.mission in (MISSION_COLONIZE, MISSION_TOW):
        return True
    if task.mission == MISSION_SPECIAL and task.target_id:
        return True
    role = (task.role or "").lower()
    if role in ("defender", "garrison"):
        entry = world.ships.get(task.ship_id)
        at_home = (
            entry is not None
            and world.own_planet_at(entry.position) is not None
        )
        # A defence post stays a defence post only with a finite deadline:
        # no movement, but no endless hold either.
        if at_home and intent is not None and intent.deadline_turn > world.turn:
            return True
    return False


def _target_kind(world: World, target_id: int) -> str:
    """``planet``/``ship`` for a target id known to the RST, else ``""``."""
    target_id = int(target_id or 0)
    if target_id <= 0:
        return ""
    if target_id in world.planets or world.map.planet_position(target_id):
        return "planet"
    if target_id in world.ships or any(
        target.id == target_id for target in world.rst.targets
    ):
        return "ship"
    return ""


def _ledger_facts(
    world: World, task: ShipTask, ledger: TaskLedger | None = None
) -> TaskFacts:
    """TaskFacts of one task for ``choose``/``reconcile`` (spec 3.4).

    Adds what the ledger cannot know on its own: the owner from the priority
    table, the command rank, whether the task is deliberate, the target kind
    and the fuel budget of this leg.
    """
    facts = _task_facts(task)
    intent = (
        ledger.ships.get(task.ship_id) if ledger is not None else None
    )
    if not facts.owner and intent is not None:
        facts.owner = intent.owner
    facts.assigned_role = (
        getattr(task, "assigned_role", "")
        or (intent.assigned_role if intent is not None else "")
    )
    facts.target_kind = _target_kind(world, task.target_id)
    entry = world.ships.get(task.ship_id)
    if entry is not None:
        facts.position = entry.position
        facts.fuel = _task_fuel_budget(world, task, entry.ship)
    if intent is not None:
        # The task's own pair fields (set by the tanker/tow planners) win:
        # the intent may be from an older half of the pair or still empty
        # on the first turn the pair is assigned.
        facts.pair_id = facts.pair_id or intent.pair_id
        facts.pair_role = facts.pair_role or intent.pair_role
        facts.tow_id = facts.tow_id or intent.tow_id
        facts.deadline_turn = intent.deadline_turn
    if facts.tow_id and not facts.pair_id:
        facts.pair_id = pair_id_for(
            0,
            min(task.ship_id, facts.tow_id),
            max(task.ship_id, facts.tow_id),
        )
        facts.pair_role = facts.pair_role or "tug"
    return facts


def _ledger_target_exists(world: World, facts: TaskFacts) -> bool:
    """Callback for ``reconcile``: the target is still in the RST."""
    target_id = int(facts.target_id or 0)
    if target_id <= 0:
        return True
    if target_id in world.planets or target_id in world.ships:
        return True
    if any(target.id == target_id for target in world.rst.targets):
        return True
    return target_id in world.map.target_positions


def _ledger_has_event(
    ledger: TaskLedger, ship_id, event: str, turn: int | None = None
) -> bool:
    """True when the event ring already holds this event of the ship.

    Used to avoid writing a ``verify`` problem twice: ``reconcile`` records
    its lifecycle events itself before the problems are read back.
    """
    ship_id = int(ship_id or 0)
    event = str(event or "")
    if not event:
        return False
    for entry in reversed(ledger.events):
        if turn is not None and int(entry.get("turn", 0) or 0) != int(turn):
            continue
        if int(entry.get("ship", 0) or 0) == ship_id and entry.get("event") == event:
            return True
    return False


def _ledger_reason_check(intent) -> str:
    """Callback for ``verify`` (I8): the reason must name the real target."""
    numbers = [
        int(value) for value in re.findall(r"#(\d+)", intent.reason or "")
    ]
    if intent.target_id and numbers and intent.target_id not in numbers:
        return f"reason names #{numbers[0]}, target is #{intent.target_id}"
    return ""


def _hold_role_allowed(contract, role: str) -> bool:
    """True when a hold role is compatible with the ship's contract."""
    if contract is None:
        return True
    if contract.role == ship_contracts.ROLE_OTHER:
        # ``other`` is the unrestricted reserve role.
        return True
    allowed = set(contract.allowed_task_roles)
    if contract.role == ship_contracts.ROLE_FREIGHTER:
        # The freighter check has always accepted the tanker/garrison hold.
        allowed |= {"tanker", "garrison"}
    return role in allowed


def _rotation_hold_role(
    current: str,
    rotations: int,
    *,
    at_planet: bool,
    contract=None,
) -> str:
    """Useful non-combat role for a ship the rotation cannot move.

    A dry hull that keeps the refuel role just re-parks: cycle through
    defender/scout/escort instead.  At an own planet defence comes first;
    in deep space scanning or escorting does.

    *contract* (optional) is the ship's immutable role contract: a planner
    may never relabel the hull into a role the contract forbids.  For a
    freighter contract the hold keeps the fuel-logistics family (``tanker``/
    ``garrison``) instead of becoming a scout.
    """
    order = (
        ("defender", "escort", "scout")
        if at_planet
        else ("scout", "escort", "defender")
    )
    choices = [
        role
        for role in order
        if role != current and _hold_role_allowed(contract, role)
    ]
    if not choices and contract is not None:
        fallback = (
            ("tanker", "garrison")
            if contract.role == ship_contracts.ROLE_FREIGHTER
            else tuple(contract.allowed_task_roles) or (contract.role,)
        )
        choices = [role for role in fallback if role != current] or list(
            fallback
        )
    return choices[rotations % len(choices)] if choices else "reserve"


def _resolve_stall(
    world: World, task: ShipTask, intent=None, contract=None
) -> ShipTask | None:
    """A fuel load at an own source, or nothing (spec 3.4, I3/I6).

    In enforce this is deliberately loads-only: the candidate-v4 panel showed
    that turning low-fuel holds into one-way flights / own-world moves left
    ships dry and parked (597 moves, 25 of 190 speed instances with 0 kt next
    turn), and a stationary "defending" hold just renews itself.  A real fuel
    load is the only exit that pays for itself; everything else returns
    ``None`` so the caller keeps the task and uses a finite deadline
    / write-off instead of new movement.
    """
    entry = world.ships.get(task.ship_id)
    if entry is None:
        return None
    if isinstance(intent, TaskLedger):
        intent = intent.ships.get(task.ship_id)
    if (
        getattr(task, "pair_id", "")
        or getattr(task, "pair_role", "")
        or getattr(task, "fuel_give", None) is not None
        or getattr(task, "fuel_target", None) is not None
        or getattr(task, "tow", 0)
        or (
            intent is not None
            and (
                getattr(intent, "pair_id", "")
                or getattr(intent, "pair_role", "")
                or getattr(intent, "tow_id", 0)
            )
        )
    ):
        # A pair half is never "resolved" into something else: the pair is
        # checked (and cancelled as a whole) by reconcile.
        return None
    ship = entry.ship
    position = (ship.xShip, ship.yShip)
    fuel = max(0, ship.eleN)
    here = world.own_planet_at(position)
    if here is not None and world.planet_has_fuel(here):
        tank = fuel_tank(ship)
        surface = max(0, here.mined("N"))
        granted = min(max(0, tank - fuel), surface)
        if granted > 0:
            task_role = "refuel"
            if contract is not None and contract.role == ship_contracts.ROLE_TERRAFORMER:
                task_role = "support"
            elif contract is not None and contract.role == ship_contracts.ROLE_FREIGHTER:
                task_role = "support"
            return replace(
                task,
                role=task_role,
                mission=MISSION_GATHER_FUEL,
                waypoint=None,
                waypoint_delta=None,
                speed=0,
                target_id=0,
                enemy=0,
                target_owner=0,
                load={expansion_rules.SHIP_CARGO_FUEL: fuel + granted},
                planet_load={PLANET_CARGO_N: surface - granted},
                load_planet=here.id,
                reason=(
                    f"{task.reason}; ledger: loading {granted} kt at "
                    f"#{here.id} instead of holding"
                ),
            )
    return None


def _rotation_budget_spent(intent) -> bool:
    """True when this intent segment already used its rotation attempts.

    The attempts are the ``rotated``/``rotation_no_exit`` events of the
    segment (since ``created_turn``).  A successful rotation counts too:
    the budget caps the whole segment, so a rotation never extends its
    lifetime, and a new task id starts a fresh budget.
    """
    if intent is None:
        return False
    start = max(0, int(getattr(intent, "created_turn", 0) or 0))
    attempts = sum(
        1
        for entry in getattr(intent, "history", ())
        if int(entry.get("turn", 0) or 0) >= start
        and entry.get("event") in ("rotated", "rotation_no_exit")
    )
    return attempts >= ROTATION_ATTEMPT_LIMIT


def _rotation_task(
    world: World,
    tasks,
    ship: Ship,
    task: ShipTask,
    record: ParkingRecord,
    *,
    threats=(),
    one_way: bool = False,
    contract=None,
) -> ShipTask:
    """A new job for a ship that repeated its fallback task too long.

    Tries, in order: an unknown planet (scouting), a moving friendly fleet
    (rendezvous), another own world (defence), a fuel source, a patrol
    leg.  Every branch also changes the task role, and when nothing is
    reachable the role itself is rotated to a useful non-combat one
    (defender, scout, escort): a timeout that only refreshes the counter --
    or re-parks the ship on refuel -- is what parked ships for a match.

    *contract* (optional) keeps a contract ship in a contract-legal role
    (a terraformer must not be rotated into scout/defender/escort).
    """
    position = (ship.xShip, ship.yShip)
    fuel = max(0, ship.eleN)
    tank = fuel_tank(ship)
    here = world.own_planet_at(position)
    turns = record.turns
    terraformer_ship = (
        contract is not None
        and contract.role == ship_contracts.ROLE_TERRAFORMER
    ) or bool(hull_terraform_direction(ship.hull, own_race(world)))

    def move(destination, mission, reason, role: str | None = None) -> ShipTask:
        rotated = _task_to(world, task, destination, mission, reason=reason)
        if (
            one_way
            and rotated.speed <= 0
            and rotated.waypoint is None
        ):
            # ``_task_to`` plans a return reserve; a low tank may still
            # reach the point one-way (it refuels/defends there).  Without
            # this fallback the rotation re-parks the ship on the spot.
            distance = world.map.distance(position, destination)
            warp = _one_way_reach_warp(ship, distance)
            if distance > 1 and warp > 0:
                rotated = replace(
                    task,
                    mission=mission,
                    waypoint=destination,
                    waypoint_delta=None,
                    speed=warp,
                    target_id=0,
                    enemy=0,
                    target_owner=0,
                    load={},
                    planet_load={},
                    load_planet=0,
                    fcode=None,
                    unload={},
                    reason=(
                        f"{reason}; one-way at warp {warp} on {fuel} kt"
                    ),
                )
        return replace(rotated, role=role) if role else rotated

    def reachable(distance: float) -> bool:
        """True when the ship can move there, with or without a return leg."""
        if distance is None or distance <= 1:
            return False
        if _travel_warp(ship, distance, urgent=False) > 0:
            return True
        return one_way and _one_way_reach_warp(ship, distance) > 0

    def useful_hold(source, *, prefix: str) -> ShipTask:
        """A non-combat job for a ship that cannot fly this turn.

        A dry hull parked on "refuel, speed 0" forever is the rotation
        dead end: the role is changed to a useful non-combat one instead
        (defender at an own world, scout with a sweep, escort with a
        fleet) and the task follows the role.
        """
        new_role = _rotation_hold_role(
            task.role,
            record.rotations,
            at_planet=here is not None,
            contract=contract,
        )
        target = 0
        if new_role == "scout":
            # Never re-issue the sweep that just timed out: rotating a
            # sensor sweep back into the same sweep is a no-op with a new
            # counter (rotation-no-exit / sensor-sweep-parked).
            mission = (
                MISSION_SENSOR_SWEEP
                if task.mission != MISSION_SENSOR_SWEEP
                and ship.col == 0
                and not world.ships[ship.ID].has_cargo
                and _sensor_sweep_useful(world, position, threats)
                else MISSION_EXPLORE
            )
            duty = (
                "scanning in place"
                if mission == MISSION_SENSOR_SWEEP
                else "holding for scout duty"
            )
        elif new_role == "defender" and here is not None:
            mission = MISSION_EXPLORE
            duty = f"defending #{here.id} in place"
            target = here.id
        elif new_role == "support":
            mission = MISSION_EXPLORE
            if here is not None:
                duty = f"supporting #{here.id} in place"
                target = here.id
            else:
                duty = "holding for support duty"
        else:
            mission = MISSION_EXPLORE
            duty = "holding as escort"
        note = (
            f"; nearest source #{source[1].id} at {source[0]:.0f} ly"
            if source is not None
            else "; no fuel source known"
        )
        return replace(
            task,
            role=new_role,
            mission=mission,
            waypoint=None,
            speed=0,
            target_id=target,
            enemy=0,
            target_owner=0,
            reason=(
                f"{prefix}: no reachable fuel move; role {task.role} -> "
                f"{new_role}; {duty}{note}"
            ),
        )

    if fuel < 1:
        # A dry ship cannot fly anywhere, so the moving branches below are
        # all no-ops for it.  At a source it loads the last fuel with paired
        # orders; elsewhere the role changes to a useful non-combat one
        # instead of re-issuing the same mission-11 hold.
        if here is not None and planet_can_refuel(
            world, here, ship, waive_reserve=True
        ):
            surface = max(0, here.mined("N"))
            room = max(0, tank - fuel)
            granted = min(room, surface)
            load = (
                {expansion_rules.SHIP_CARGO_FUEL: fuel + granted}
                if granted > 0
                else {}
            )
            fuel_role = "support" if terraformer_ship else "refuel"
            return replace(
                task,
                role=fuel_role,
                mission=MISSION_GATHER_FUEL,
                waypoint=None,
                speed=0,
                target_id=0,
                enemy=0,
                target_owner=0,
                load=load,
                planet_load=(
                    {PLANET_CARGO_N: surface - granted} if load else {}
                ),
                load_planet=here.id if load else 0,
                reason=(
                    f"parked {turns} turns dry: loading the last fuel at "
                    f"#{here.id} instead of holding ({granted} kt of "
                    f"{surface} kt surface, {tank} kt tank)"
                ),
            )
        source = _nearest_fuel_planet(
            world, position, ship=ship, waive_reserve=True
        )
        if source is not None and one_way:
            distance = world.map.distance(position, source[2])
            warp = _one_way_reach_warp(ship, distance)
            if distance > 1 and warp > 0:
                # A dry hull can still reach the source one-way: flying
                # there beats another identical mission-11 hold.
                fuel_role = "support" if terraformer_ship else "refuel"
                return replace(
                    task,
                    role=fuel_role,
                    mission=MISSION_GATHER_FUEL,
                    waypoint=source[2],
                    waypoint_delta=None,
                    speed=warp,
                    target_id=source[1].id,
                    enemy=0,
                    target_owner=0,
                    reason=(
                        f"parked {turns} turns dry: rotate one-way to fuel "
                        f"source #{source[1].id} at warp {warp}"
                    ),
                )
        return useful_hold(source, prefix=f"parked {turns} turns dry")

    terraformer_contract = terraformer_ship
    if not terraformer_contract:
        scout = _scout_destination(world, position)
        if scout is not None and reachable(scout[0]):
            return move(
                scout[2],
                MISSION_EXPLORE,
                f"parked {turns} turns: rotate to scout planet #{scout[1]}",
                role="scout",
            )
        # Join a friendly group that is actually moving this turn.
        rally: tuple[int, int] | None = None
        rally_distance: float | None = None
        for other in tasks:
            if (
                other.ship_id == ship.ID
                or other.waypoint is None
                or other.speed <= 0
            ):
                continue
            distance = world.map.distance(position, other.waypoint)
            if rally_distance is None or distance < rally_distance:
                rally, rally_distance = other.waypoint, distance
        if (
            rally is not None
            and rally_distance is not None
            and reachable(rally_distance)
            and _hold_role_allowed(contract, "escort")
        ):
            return move(
                rally,
                MISSION_EXPLORE,
                f"parked {turns} turns: rotate to join the fleet at {rally}",
                role="escort",
            )
        # Another own world: round-robin, never the one under the ship.
        if contract is None or _hold_role_allowed(contract, "defender"):
            points = _owned_points(world)
            for offset in range(len(points)):
                planet_id, point = points[
                    (record.rotations + offset) % len(points)
                ]
                if here is not None and planet_id == here.id:
                    continue
                distance = world.map.distance(position, point)
                if distance > 1 and reachable(distance):
                    return move(
                        point,
                        MISSION_EXPLORE,
                        f"parked {turns} turns: rotate to defend planet "
                        f"#{planet_id}",
                        role="defender",
                    )
    if fuel < tank:
        source = _nearest_fuel_planet(world, position, ship=ship)
        if source is not None:
            hop = _travel_warp(ship, source[0], urgent=False)
            if hop <= 0:
                # A low tank may still reach the source one-way: holding
                # until dry is worse than arriving with an empty tank at a
                # world that can refuel it.
                hop = _one_way_reach_warp(ship, source[0])
            if hop > 0:
                fuel_role = "support" if terraformer_contract else "refuel"
                return replace(
                    task,
                    role=fuel_role,
                    mission=MISSION_GATHER_FUEL,
                    waypoint=source[2],
                    waypoint_delta=None,
                    speed=hop,
                    target_id=source[1].id,
                    enemy=0,
                    target_owner=0,
                    reason=(
                        f"parked {turns} turns: rotate to fuel source "
                        f"#{source[1].id} one-way at warp {hop}"
                    ),
                )
    if not terraformer_contract:
        point = _patrol_point(world, ship)
        distance = world.map.distance(position, point)
        if distance > 1 and reachable(distance):
            return move(
                point,
                MISSION_EXPLORE,
                f"parked {turns} turns: rotate to patrol {point}",
                role="scout",
            )
    # Nothing can move it, but a timeout must still change the *role*: a
    # fresh counter over the same hold is what parked ships for a match.
    source = _nearest_fuel_planet(world, position, ship=ship)
    if fuel < tank and source is not None:
        return useful_hold(
            source, prefix=f"parked {turns} turns on fuel {fuel}"
        )
    if contract is not None and contract.role != ship_contracts.ROLE_OTHER:
        new_role = _rotation_hold_role(
            task.role,
            record.rotations,
            at_planet=here is not None,
            contract=contract,
        )
        return replace(
            task,
            role=new_role,
            mission=MISSION_EXPLORE,
            waypoint=None,
            speed=0,
            target_id=(
                here.id
                if here is not None and new_role in ("support", "defender")
                else 0
            ),
            enemy=0,
            target_owner=0,
            reason=(
                f"parked {turns} turns: no reachable move on fuel {fuel}; "
                f"role {task.role} -> {new_role}; conserving in place"
            ),
        )
    fallback_roles = ("reserve", "scout", "escort", "defender")
    new_role = fallback_roles[record.rotations % len(fallback_roles)]
    if new_role == task.role:
        new_role = next(
            (
                candidate
                for candidate in fallback_roles
                if candidate != task.role
            ),
            "reserve",
        )
    return replace(
        task,
        role=new_role,
        mission=MISSION_EXPLORE,
        waypoint=None,
        speed=0,
        target_id=0,
        enemy=0,
        target_owner=0,
        reason=(
            f"parked {turns} turns: no reachable scout/defence/fleet/fuel/"
            f"patrol target on fuel {fuel}; role {task.role} -> {new_role}; "
            "conserving in place"
        ),
    )


def rotate_parked_tasks(
    world: World,
    tasks,
    book: ParkingBook,
    *,
    turn: int | None = None,
    limit: int = PARKED_TURN_LIMIT,
    threats=(),
    role_book: RoleHistoryBook | None = None,
    ledger: TaskLedger | None = None,
    intent_events: dict[int, str] | None = None,
    contracts=None,
) -> list[ShipTask]:
    """Rotate a ship off a repeated fallback task after *limit* turns.

    Every stationary fallback order (garrison, sensor sweep, support
    reserve, fuel-gather hold without a load) is counted per ship in the
    per-race :class:`ParkingBook`.  After *limit* consecutive turns of the
    same task the ship is retargeted by :func:`_rotation_task`; a sensor
    sweep times out sooner (:data:`SENSOR_SWEEP_TURN_LIMIT`) because it is a
    passive scan, and a dry ship that cannot fly gets a fuel request (with
    a new role) instead of another identical hold.  The
    rotation count only advances when the waypoint, mission, target or
    speed really changed, so a no-op is never disguised as a rotation; a
    role-only change still restarts the run, and a pure no-op keeps the
    timeout armed for the next turn.  A ship that moves or gets a different
    task resets its run.

    A task the ship was already rotated away from is not a fresh run: the
    idle pass re-creates the same hold every turn, so it is rotated again
    at once instead of parking for another full timeout.  A timed-out
    sensor sweep also leaves a cooldown for its point in the book, the
    point itself is remembered so a different mission/role at the same
    point is not a fresh run, and the rotated task is pinned for the next
    *limit* turns so the idle pass cannot undo the rotation.  The role
    chosen by the rotation is pinned in *role_book* (when given) too.
    """
    turn = world.turn if turn is None else int(turn)
    enforce = (
        ledger is not None and getattr(ledger, "mode", "off") == "enforce"
    )
    result: list[ShipTask] = []
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        if entry is None or not _is_parked_task(task):
            record = book.entries.get(task.ship_id)
            if record is not None:
                record.key = ""
                record.turns = 0
            result.append(task)
            continue
        key = _parking_key(task)
        record = book.entries.get(task.ship_id)
        # A sweep has a shorter timeout: it is a passive scan, not a
        # garrison post, and a ship that keeps scanning one empty point is
        # exactly the sensor-sweep-parked pattern.
        limit_here = (
            min(limit, SENSOR_SWEEP_TURN_LIMIT)
            if task.mission == MISSION_SENSOR_SWEEP
            else limit
        )
        repeat = False
        if record is None:
            record = ParkingRecord(key=key, since=turn)
            book.entries[task.ship_id] = record
        elif record.key != key:
            if key in record.avoid:
                # Back on a task already rotated away from: keep the
                # timeout armed and rotate again with the next role choice.
                repeat = True
            else:
                record.key = key
                record.turns = 0
                record.since = turn
        if repeat:
            record.turns = limit_here
        else:
            record.turns += 1
        if record.turns >= limit_here:
            intent = (
                ledger.ships.get(entry.ship.ID) if enforce else None
            )
            if enforce and (
                record.no_exit_attempts >= ROTATION_ATTEMPT_LIMIT
                or (intent is not None and _rotation_budget_spent(intent))
            ):
                # The segment used its rotation budget: leave the hull alone
                # instead of rotating it every turn.  No pin is written --
                # I6 is event-only, the task itself is unchanged.
                record.turns = 0
                result.append(task)
                continue
            previous = task
            contract = (
                contracts.get(entry.ship.ID) if contracts is not None else None
            )
            rotated = _rotation_task(
                world,
                tasks,
                entry.ship,
                task,
                record,
                threats=threats,
                one_way=(
                    ledger is not None
                    and getattr(ledger, "mode", "off") == "enforce"
                ),
                contract=contract,
            )
            changed = (
                rotated.waypoint != task.waypoint
                or rotated.mission != task.mission
                or rotated.target_id != task.target_id
                or rotated.speed != task.speed
            )
            role_changed = rotated.role != task.role
            # Every timeout attempt advances the rotation count, even when
            # the task did not move: otherwise a stuck ship re-runs the same
            # choice (same role, same point) forever (rotation-no-exit).
            record.rotations += 1
            if changed or role_changed:
                record.turns = 0
            else:
                # A no-op must not restart the run: keep the timeout armed
                # so the next turn retries as soon as the world changes.
                record.turns = limit_here
            record.avoid = [
                item for item in record.avoid if item != key
            ][-5:] + [key]
            point = _waypoint_key((entry.ship.xShip, entry.ship.yShip))
            record.avoid_points = [
                item for item in record.avoid_points if item != point
            ][-5:] + [point]
            record.key = _parking_key(rotated)
            record.since = turn
            if task.mission == MISSION_SENSOR_SWEEP:
                # Do not sweep the same empty point again after the
                # timeout: the idle pass checks this cooldown.
                record.sweep_point = point
                record.sweep_block_until = turn + SENSOR_SWEEP_BLOCK_TURNS
            if role_changed and role_book is not None:
                role_book.pin(
                    entry.ship.ID, rotated.role, rotated.target_id, turn
                )
            # Pin a stationary rotation: the idle pass would otherwise
            # rebuild the same sweep/reserve from the hull class on the
            # next turn and undo the new role.  A moving rotation keeps
            # itself (a waypoint task is never replaced by the idle pass).
            if (
                rotated.waypoint is None
                and rotated.speed == 0
                and not rotated.load
                and not rotated.planet_load
                and not rotated.unload
            ):
                record.pin_until = turn + limit
                record.pin_role = rotated.role
                record.pin_mission = rotated.mission
                record.pin_target = rotated.target_id
                record.pin_waypoint = rotated.waypoint
                record.pin_speed = rotated.speed
                record.pin_reason = rotated.reason
            else:
                record.pin_until = 0
                record.pin_role = ""
                record.pin_reason = ""
            task = rotated
            # I6 hook: a rotation is an exit only when the ship really moves
            # to a new point.  A role/mission change at warp 0 (or on the
            # same target) is recorded as no-exit with a finite deadline.
            same_point = (
                rotated.waypoint == previous.waypoint
                and rotated.target_id == previous.target_id
            )
            really_rotated = (
                rotated.speed > 0
                and not same_point
            )
            if enforce:
                if really_rotated:
                    record.no_exit_attempts = 0
                else:
                    record.no_exit_attempts += 1
            if intent_events is not None:
                # Only a real move is an exit hint; a stuck rotation is not
                # re-armed every turn (that created endless new segments).
                intent_events[entry.ship.ID] = (
                    "rotated" if really_rotated else ""
                )
            if ledger is not None and getattr(
                ledger, "mode", "off"
            ) != "off":
                intent = ledger.ships.get(entry.ship.ID)
                if intent is not None:
                    if really_rotated:
                        # A successful rotation must not extend the segment:
                        # no deadline is set or refreshed here.
                        ledger.mark(
                            entry.ship.ID,
                            "rotated",
                            turn=turn,
                            reason="parking rotation",
                        )
                    elif intent.event != "rotation_no_exit":
                        # Log once per stuck task.  No deadline: T1 keeps the
                        # event out of the expiry cycle on purpose.
                        ledger.mark(
                            entry.ship.ID,
                            "rotation_no_exit",
                            turn=turn,
                            reason="rotation kept the same point or warp 0",
                        )
        result.append(task)
    for ship_id in list(book.entries):
        if ship_id not in world.ships:
            book.entries.pop(ship_id, None)
    return result


def plan_recycling(
    world: World,
    tasks=(),
    book: "ParkingBook | None" = None,
    *,
    dry_share: float = 0.20,
    min_fill: float = 0.90,
    exclude: set[int] | frozenset[int] = frozenset(),
) -> list[RecycleOrder]:
    """Scrap obsolete hulls at starbases when the fleet hits its limit.

    The game caps the number of ships (500 by default): once the fleet is
    full, new builds have no slot and the dry hulls simply occupy the
    fleet forever.  This picks the worst parked ships -- dry first, then
    long-parked garrison/reserve roles and non-combat hulls -- that sit in
    orbit of an own starbase, and emits one shipyard order per base to
    recycle them.  Their minerals return to the base (``RecycleRate``), so
    the slot is reused for a hull that can actually move.

    Nothing is recycled while the fleet is comfortably below the limit
    and the dry share is healthy.  A ship at a world that can still refuel
    it, one carrying cargo, or one under way is never chosen.
    """
    ships = [entry.ship for entry in world.owned_ships]
    total = len(ships)
    if total <= 0:
        return []
    limit = max(1, world.ship_limit)
    dry = sum(1 for ship in ships if ship.eleN < 1)
    share = dry / float(total)
    fill = total / float(limit)
    if fill < min_fill or dry <= 0:
        # Recycling only matters when the fleet is near its limit: below
        # that a dry hull can still be refuelled or replaced normally.
        return []
    needed = max(
        1, int(math.ceil((dry - dry_share * total) / max(1e-6, 1 - dry_share)))
    )
    needed = min(needed, dry)
    by_ship = {task.ship_id: task for task in tasks}
    candidates: list[tuple[tuple, RecycleOrder]] = []
    for entry in world.owned_ships:
        ship = entry.ship
        if ship.eleN >= 1 or ship.ID in exclude:
            continue
        planet = world.own_planet_at((ship.xShip, ship.yShip))
        if planet is None or planet.base is None:
            continue
        if planet_can_refuel(world, planet, ship, waive_reserve=True):
            # The world can still fill it: that is a load, not a scrap.
            continue
        if ship.col or ship.eleS or ship.eleT or ship.eleD or ship.eleM:
            continue
        task = by_ship.get(ship.ID)
        if task is not None and (
            task.speed > 0
            or task.waypoint is not None
            or task.load
            or task.planet_load
            or task.unload
            or task.fuel_give is not None
            or task.fuel_target is not None
        ):
            continue
        role = classify_ship(ship)
        parked = 0
        if book is not None:
            record = book.entries.get(ship.ID)
            if record is not None:
                parked = max(0, record.turns)
        hull = HULLS.get(ship.hull)
        name = hull.name if hull is not None else f"hull {ship.hull}"
        # Worst first: a long-parked dry garrison freighter goes before a
        # fresh dry warship that can still defend.
        score = (
            parked * 3
            + (20 if role.role in ("garrison", "reserve", "refuel") else 0)
            + (15 if not role.warship else 0)
            + (5 if task is None or task.speed == 0 else 0)
        )
        base_id = planet.base.baseID
        reason = (
            f"fleet {total}/{limit} ({dry} dry, {share:.0%}): recycle "
            f"#{ship.ID} {name} (role {role.role}, fuel {max(0, ship.eleN)}, "
            f"parked {parked} turns) at base #{base_id}: it cannot move, "
            "free the slot and reuse its minerals"
        )
        order = RecycleOrder(
            base_id=base_id,
            planet_id=planet.id,
            ship_id=ship.ID,
            reason=reason,
            hull=ship.hull,
            fuel=max(0, ship.eleN),
            parked=parked,
        )
        candidates.append(((score, -ship.ID), order))
    candidates.sort(key=lambda item: item[0], reverse=True)
    orders: list[RecycleOrder] = []
    used_bases: set[int] = set()
    for _key, order in candidates:
        if len(orders) >= needed:
            break
        if order.base_id in used_bases:
            # One shipyard order per base and turn.
            continue
        used_bases.add(order.base_id)
        orders.append(order)
    return orders


def diversify_fleet(
    world: World,
    tasks,
    *,
    min_ships: int = DIVERSIFY_MIN_SHIPS,
    threats=(),
    contracts=None,
) -> list[ShipTask]:
    """Split a fleet that all flies one ``(warp, mission)`` vector into roles.

    A single vector copied to every ship of the race is a planner loop, not a
    plan: the ships get defensive, escort and scouting roles instead.  A real
    battle stack is kept together when a firepower leader clearly dominates
    the fleet (expert rule E3: concentrate before the fight).
    """
    tasks = list(tasks)
    moving = [
        index
        for index, task in enumerate(tasks)
        if task.waypoint is not None and task.speed > 0
    ]
    if len(moving) < min_ships:
        return tasks
    vectors = {(tasks[index].speed, tasks[index].mission) for index in moving}
    if len(vectors) != 1:
        return tasks
    mission = next(iter(vectors))[1]

    roles = {
        role.ship_id: role
        for role in classify_fleet(ship.ship for ship in world.owned_ships)
    }
    firepower = {
        index: (
            roles[tasks[index].ship_id].firepower
            if tasks[index].ship_id in roles
            else 0
        )
        for index in moving
    }
    ordered = sorted(moving, key=lambda index: (-firepower[index], tasks[index].ship_id))
    followers = [firepower[index] for index in ordered[1:]]
    if mission in (MISSION_KILL, MISSION_INTERCEPT) and firepower[
        ordered[0]
    ] >= max(4, 2 * max(followers or [1])):
        return tasks

    owned = _owned_points(world)
    unknown = _unknown_points(world)
    enemy_owner = threats[0].owner if threats else 0
    escort = next(
        (
            task.waypoint
            for task in tasks
            if task.waypoint is not None
            and task.speed > 0
            and task.ship_id in roles
            and not roles[task.ship_id].warship
        ),
        None,
    )
    role_names = ("defend", "escort", "scout")
    for position, index in enumerate(ordered[1:], 1):
        role = role_names[(position - 1) % len(role_names)]
        if _empty_logistics_ship(world, tasks[index].ship_id):
            # An empty freighter/transport is logistics, not a scout: split
            # it off to an own world instead of an explore vector
            # (C_NO_EMPTY_FREIGHTER_SCOUT).  A deliberate cargo/fuel leg is
            # left untouched: retargeting would clear its paired orders.
            if (
                tasks[index].logistics
                or tasks[index].load
                or tasks[index].planet_load
                or tasks[index].unload
                or tasks[index].pair_id
            ):
                continue
            if not owned:
                continue
            planet_id, destination = owned[position % len(owned)]
            reason = (
                "diversify: empty freighter/transport on a logistics run "
                f"to own world #{planet_id}"
            )
            if contracts is not None:
                contract = contracts.get(tasks[index].ship_id)
                if contract is not None and not ship_contracts.contract_allows_task(
                    contract,
                    replace(
                        tasks[index],
                        mission=MISSION_EXPLORE,
                        waypoint=destination,
                        reason=reason,
                    ),
                    {},
                    world,
                ):
                    continue
            tasks[index] = replace(
                _task_to(
                    world,
                    tasks[index],
                    destination,
                    MISSION_EXPLORE,
                    reason=reason,
                ),
                role="logistics",
            )
            if (
                tasks[index].waypoint is None
                and "already at the target" not in tasks[index].reason
            ):
                # The leg is not payable: an explicit hold keeps the hull out
                # of a scout cycle instead of a bare explore mission.
                tasks[index] = replace(
                    tasks[index],
                    mission=MISSION_EXPLORE,
                    waypoint=None,
                    speed=0,
                    waypoint_delta=None,
                    target_id=0,
                    enemy=0,
                    reason=(
                        "diversify: empty freighter/transport holds: no "
                        "logistics leg to an own world is payable"
                    ),
                )
            continue
        if role == "defend" and owned:
            planet_id, destination = owned[position % len(owned)]
            new_mission = MISSION_KILL if enemy_owner else MISSION_EXPLORE
            reason = f"diversify: defend own world #{planet_id}"
        elif role == "escort" and escort is not None:
            destination = escort
            new_mission = MISSION_EXPLORE
            reason = "diversify: escort the priority freighter"
        elif unknown:
            destination = unknown[position % len(unknown)]
            new_mission = MISSION_EXPLORE
            reason = "diversify: scout another sector"
        elif owned:
            planet_id, destination = owned[position % len(owned)]
            new_mission = MISSION_EXPLORE
            reason = f"diversify: patrol own world #{planet_id}"
        else:
            continue
        if contracts is not None:
            contract = contracts.get(tasks[index].ship_id)
            if contract is not None:
                probe = replace(
                    tasks[index],
                    mission=new_mission,
                    waypoint=destination,
                    reason=reason,
                    enemy=(
                        enemy_owner if new_mission == MISSION_KILL else 0
                    ),
                )
                if not ship_contracts.contract_allows_task(
                    contract, probe, {}, world
                ):
                    continue
        tasks[index] = _task_to(
            world,
            tasks[index],
            destination,
            new_mission,
            reason=reason,
            urgent=(role == "scout"),
            enemy=enemy_owner if new_mission == MISSION_KILL else 0,
        )

    # Last resort: if the fleet still flies one vector, stagger the warp so
    # the leader rushes while the escorts save fuel.
    moving = [
        index
        for index, task in enumerate(tasks)
        if task.waypoint is not None and task.speed > 0
    ]
    if len(moving) >= min_ships and len(
        {(tasks[index].speed, tasks[index].mission) for index in moving}
    ) == 1:
        for position, index in enumerate(
            sorted(moving, key=lambda item: tasks[item].ship_id)
        ):
            if position == 0:
                continue
            task = tasks[index]
            ship = world.ships[task.ship_id].ship
            distance = world.map.distance(
                (ship.xShip, ship.yShip), task.waypoint
            )
            for candidate in (task.speed - 1, task.speed + 1, 2):
                if (
                    not MIN_MOVING_WARP <= candidate <= 9
                    or candidate == task.speed
                    or fuel_usage(ship, distance, candidate) > ship.eleN
                ):
                    continue
                tasks[index] = replace(
                    task,
                    speed=candidate,
                    reason=f"{task.reason}; staggered warp saves fuel",
                )
                break
    return tasks


def cap_waypoint_groups(
    world: World,
    tasks,
    *,
    limit: int = MAX_SHIPS_PER_WAYPOINT,
    threats=(),
) -> list[ShipTask]:
    """Keep at most *limit* ships per final waypoint and spread the rest.

    Ten ships on one point are a planner loop or a wasted fleet: the surplus
    is sent to the least occupied own world, an unknown sector or a patrol
    point, and it always leaves with a legal warp (or clears its waypoint).

    The limit is checked on the waypoint the ship really gets:
    :func:`_task_to` can truncate a leg on fuel (FIX-07) and different
    destinations then collapse onto one point.  Every retarget reserves its
    final point before the next ship is moved, and the members kept in the
    group stay counted.  "spread out" is only written when the ship actually
    leaves for a different point with a free slot.
    """
    tasks = list(tasks)
    groups: dict[tuple[int, int], list[int]] = {}
    for index, task in enumerate(tasks):
        # A stationary task has no real waypoint to share: ``_finalize_tasks``
        # drops it anyway, and retargeting it used to wipe the old point when
        # the new leg was not payable (spreadout-no-fuel).
        if task.waypoint is not None and task.speed > 0:
            groups.setdefault(tuple(task.waypoint), []).append(index)
    if not groups or max(len(members) for members in groups.values()) <= limit:
        return tasks

    roles = {
        role.ship_id: role
        for role in classify_fleet(ship.ship for ship in world.owned_ships)
    }
    occupied = {point: len(members) for point, members in groups.items()}
    owned = _owned_points(world)
    unknown = _unknown_points(world)
    enemy_owner = threats[0].owner if threats else 0

    def has_room(position: tuple[int, int]) -> bool:
        return occupied.get(position, 0) < limit

    def patrol_points(task: ShipTask) -> Iterator[tuple[int, int]]:
        """Own-bearing patrol points around the map centre."""
        center = (world.map.max_x // 2, world.map.max_y // 2)
        for offset in range(12):
            angle = 2 * math.pi * ((task.ship_id + offset) % 12) / 12
            yield (
                max(
                    1,
                    min(
                        world.map.max_x - 1,
                        int(center[0] + 500 * math.cos(angle)),
                    ),
                ),
                max(
                    1,
                    min(
                        world.map.max_y - 1,
                        int(center[1] + 500 * math.sin(angle)),
                    ),
                ),
            )

    for point, members in sorted(groups.items()):
        if len(members) <= limit:
            continue
        ordered = sorted(
            members,
            key=lambda index: (
                -(
                    roles[tasks[index].ship_id].firepower
                    if tasks[index].ship_id in roles
                    else 0
                ),
                -(
                    world.ships[tasks[index].ship_id].ship.eleN
                    if tasks[index].ship_id in world.ships
                    else 0
                ),
                tasks[index].ship_id,
            ),
        )
        for index in ordered[limit:]:
            task = tasks[index]
            entry = world.ships.get(task.ship_id)
            if entry is None:
                continue
            if entry.ship.eleN < 1:
                # No fuel: no new leg can be paid.  Keep the old order
                # instead of replacing it with an empty waypoint (the
                # spreadout-no-fuel loop).
                tasks[index] = replace(
                    task,
                    reason=(
                        f"{task.reason}; waypoint already has enough ships "
                        "but the tank is empty: keeping the current waypoint"
                    ),
                )
                continue
            empty_logistics = _empty_logistics_ship(world, task.ship_id)
            role = roles.get(task.ship_id)
            if empty_logistics:
                # An empty freighter/transport is logistics, not a scout: it
                # only ever heads for an own world, never for an unknown
                # sector or a patrol point (C_NO_EMPTY_FREIGHTER_SCOUT).
                candidates = [position for _pid, position in owned]
                mission = MISSION_EXPLORE
                move_reason = (
                    "spread out: empty freighter/transport on a logistics "
                    "run to an own world"
                )
            elif role is not None and role.warship:
                candidates = [position for _pid, position in owned]
                mission = MISSION_KILL if enemy_owner else MISSION_EXPLORE
                move_reason = "spread out: waypoint already has enough ships"
            elif role is not None and role.role in ("freighter", "transport"):
                candidates = [position for _pid, position in owned]
                mission = MISSION_EXPLORE
                move_reason = "spread out: waypoint already has enough ships"
            else:
                candidates = unknown + [position for _pid, position in owned]
                mission = MISSION_EXPLORE
                move_reason = "spread out: waypoint already has enough ships"
            candidates = [
                position for position in candidates if position != point
            ]
            candidates.sort(
                key=lambda position: (
                    occupied.get(position, 0),
                    world.map.distance(entry.position, position),
                    position,
                )
            )
            destinations = list(candidates)
            if not empty_logistics:
                destinations.extend(patrol_points(task))
            moved: ShipTask | None = None
            for destination in destinations:
                if destination == point:
                    continue
                candidate = _task_to(
                    world,
                    task,
                    destination,
                    mission,
                    reason=move_reason,
                    enemy=enemy_owner if mission == MISSION_KILL else 0,
                )
                final = (
                    tuple(candidate.waypoint)
                    if candidate.waypoint is not None
                    else None
                )
                if final == point or (
                    final is not None and not has_room(final)
                ):
                    # The leg was cut on fuel and landed back on the
                    # crowded point (or on another full one): not a spread.
                    continue
                if (
                    final is None
                    and "already at the target" not in candidate.reason
                ):
                    # _task_to could not pay for the leg: never replace the
                    # old waypoint with an unpaid new one.
                    continue
                if empty_logistics:
                    # Name the hull for what it is: the convergence audit
                    # reads the task role, and a cargo hull on a home leg is
                    # logistics, not a scout.
                    candidate = replace(candidate, role="logistics")
                if final is not None:
                    candidate = replace(
                        candidate,
                        reason=(
                            f"{move_reason}; heading for "
                            f"{final[0]},{final[1]}"
                        ),
                    )
                moved = candidate
                break
            occupied[point] = max(0, occupied.get(point, 0) - 1)
            if moved is None:
                # Every alternative is full or unpayable: hold explicitly
                # instead of retargeting to an unpaid point (which used to
                # leave "no fuel to move" and wipe the old waypoint).
                tasks[index] = replace(
                    task,
                    role="logistics" if empty_logistics else task.role,
                    mission=MISSION_EXPLORE,
                    waypoint=None,
                    speed=0,
                    waypoint_delta=None,
                    target_id=0,
                    enemy=0,
                    reason=(
                        "waypoint already has enough ships and every "
                        "alternative is full or unpayable: holding position"
                    ),
                )
                continue
            tasks[index] = moved
            if moved.waypoint is not None:
                final = tuple(moved.waypoint)
                occupied[final] = occupied.get(final, 0) + 1
    return tasks


def enforce_waypoint_limit(
    world: World,
    tasks,
    *,
    limit: int = MAX_SHIPS_PER_WAYPOINT,
    threats=(),
) -> list[ShipTask]:
    """Final invariant: re-cap the waypoints after every post pass.

    The fuel escalation, the primary-enemy book and the ping-pong hold run
    after the first :func:`cap_waypoint_groups` and can issue one shared
    point again.  Nothing may bypass the limit, so the cap is applied once
    more on the final list, right before the orders are finalized.
    """
    return cap_waypoint_groups(world, tasks, limit=limit, threats=threats)


def _finalize_tasks(
    world: World,
    tasks,
    assignments: dict[int, RoleAssignment] | None = None,
    situation: SituationAssessment | None = None,
    ledger: TaskLedger | None = None,
) -> list[ShipTask]:
    """Attach fuel and enforce "no waypoint at warp 0" on the final list.

    A ship that does not move keeps no target, and when its RST still has an
    old waypoint the task is marked so the TRN writer clears it explicitly.
    The allocator's role and the per-ship situation are attached here
    (FIX-106) so the decision log can cite them; a task retargeted by
    diversify/cap keeps its new reason and gains the role suffix.

    With *ledger* every speed/waypoint change is recorded in the intent
    (spec 3.5).  In ``enforce`` a hold that was forced at ``fuel >= 1``
    without a justification gets a blocked status, a deadline and a reason
    suffix; a hold forced by an empty tank and a cleared stale waypoint are
    named in the reason too.  ``mission``/``target`` are never changed.
    """
    mode = getattr(ledger, "mode", "shadow") if ledger is not None else "off"
    final: list[ShipTask] = []
    for task in tasks:
        entry = world.ships.get(task.ship_id)
        if entry is None:
            final.append(task)
            continue
        ship = entry.ship
        waypoint = task.waypoint
        speed = task.speed
        if speed > 0 and ship.eleN < 1 and task.mission != MISSION_TOW:
            # An empty tank cannot pay for a warp -- unless the ship sits
            # on an own planet and loads its fuel in orbit this turn (the
            # expansion route pairs the cargo orders with that launch).
            here = world.own_planet_at((ship.xShip, ship.yShip))
            loading = (
                here is not None
                and world.planet_has_fuel(here)
                and bool(task.load or task.planet_load or task.unload)
            )
            if not loading:
                # A post pass (the ping-pong hold) may have re-issued an
                # old speed, but the ship must not be ordered to move.
                speed = 0
        dry_stop = speed <= 0 and task.speed > 0 and ship.eleN < 1
        if speed <= 0:
            speed = 0
            waypoint = None
        clear = bool(speed == 0 and (ship.xWay or ship.yWay))
        intent = ledger.ships.get(task.ship_id) if ledger is not None else None
        if (
            ledger is not None
            and mode != "off"
            and (speed != task.speed or waypoint != task.waypoint)
        ):
            ledger.record_finalize(
                task.ship_id, "speed", task.speed, speed, "finalize"
            )
            ledger.record_finalize(
                task.ship_id, "waypoint", task.waypoint, waypoint, "finalize"
            )
        reason = task.reason
        if mode == "enforce":
            held = replace(task, speed=speed, waypoint=waypoint)
            if (
                speed == 0
                and waypoint is None
                and ship.eleN >= 1
                and "ledger: hold without a task" not in reason
                and not _hold_is_justified(world, held, intent)
            ):
                grace = ledger.hold_grace if ledger is not None else 3
                existing = intent.deadline_turn if intent is not None else 0
                blocked_before = intent is not None and (
                    intent.status in ("blocked", "written_off")
                    or intent.event in STALL_EVENTS
                    or intent.event == "blocked"
                )
                if blocked_before and existing:
                    # Never extend a deadline that was already armed: the
                    # candidate-v4 treadmill gave ship420 16 -> 52.
                    deadline = existing
                else:
                    deadline = world.turn + max(0, int(grace))
                reason = (
                    f"{reason}; ledger: hold without a task, deadline "
                    f"turn {deadline}"
                )
                if intent is not None and not blocked_before:
                    ledger.mark(
                        task.ship_id,
                        "blocked",
                        deadline_turn=deadline,
                        turn=world.turn,
                        reason=reason,
                    )
            elif dry_stop:
                reason = f"{reason}; hold: no fuel for the leg"
            if clear and not task.clear_waypoint:
                reason = f"{reason}; stale waypoint cleared at warp 0"
        extra: dict = {
            "waypoint": waypoint,
            "speed": speed,
            "waypoint_delta": (
                task.waypoint_delta if waypoint == task.waypoint else None
            ),
            "fuel": ship.eleN,
            "clear_waypoint": clear,
        }
        if assignments:
            assignment = assignments.get(task.ship_id)
            if assignment is not None:
                extra["assigned_role"] = assignment.role
                if situation is not None:
                    extra["situation"] = situation.ship_dict(task.ship_id)
                else:
                    extra["situation"] = {}
                if "assigned role" not in reason:
                    reason = f"{reason} (assigned role: {assignment.role})"
        if reason != task.reason:
            extra["reason"] = reason
        final_task = replace(task, **extra)
        if ledger is not None and mode != "off":
            # Keep the intent's budget in sync with the final warp/waypoint:
            # verify() reads it, so a stale pre-finalize budget would report
            # a false fuel_short after a warp reduction.
            ledger.update_fuel(
                task.ship_id,
                _task_fuel_budget(world, final_task, ship),
                turn=world.turn,
            )
        final.append(final_task)
    return final


# ---------------------------------------------------------------------------
# Situation assessment and role allocation (FIX-106)
# ---------------------------------------------------------------------------
#: Every role the allocator may hand out.  One role per ship, always.
ROLE_NAMES = (
    "scout",
    "colonizer",
    "logistics",
    "defender",
    "escort",
    "attacker",
    "interceptor",
    "sweeper",
    "minelayer",
    "support",
    "hisser",
    "refuel",
    "garrison",
)


@dataclass(frozen=True)
class ShipSituation:
    """What one owned ship sees around itself this turn."""

    ship_id: int
    hull: int
    hull_role: str
    position: tuple[int, int]
    fuel: int
    fuel_tank: int
    at_own_planet: bool = False
    own_planet_id: int = 0
    local_threat_id: int = 0
    local_threat_distance: float | None = None
    local_threat_severity: int = 0
    cargo: int = 0
    has_cargo: bool = False
    has_colonists: bool = False
    damage: int = 0
    crew: int = 0
    reachable_scout_target: tuple[int, tuple[int, int]] | None = None
    reachable_logistics_target: tuple[int, tuple[int, int]] | None = None
    functions: tuple[int, ...] = ()

    @property
    def fuel_fraction(self) -> float:
        return self.fuel / self.fuel_tank if self.fuel_tank > 0 else 0.0

    @property
    def severe_local_threat(self) -> bool:
        if self.local_threat_severity >= 3:
            return True
        return (
            self.local_threat_severity >= 2
            and self.local_threat_distance is not None
            and self.local_threat_distance <= 250
        )

    def to_dict(self) -> dict:
        return {
            "ship_id": self.ship_id,
            "hull": self.hull,
            "hull_role": self.hull_role,
            "fuel": self.fuel,
            "fuel_tank": self.fuel_tank,
            "fuel_fraction": round(self.fuel_fraction, 3),
            "at_own_planet": self.at_own_planet,
            "own_planet_id": self.own_planet_id,
            "local_threat_id": self.local_threat_id,
            "local_threat_distance": (
                round(self.local_threat_distance, 1)
                if self.local_threat_distance is not None
                else None
            ),
            "local_threat_severity": self.local_threat_severity,
            "cargo": self.cargo,
            "has_cargo": self.has_cargo,
            "has_colonists": self.has_colonists,
            "damage": self.damage,
            "crew": self.crew,
            "reachable_scout_target": (
                self.reachable_scout_target[0]
                if self.reachable_scout_target is not None
                else None
            ),
            "reachable_logistics_target": (
                self.reachable_logistics_target[0]
                if self.reachable_logistics_target is not None
                else None
            ),
            "functions": list(self.functions),
        }


@dataclass(frozen=True)
class SituationAssessment:
    """Global picture of the empire plus the per-ship situations."""

    mode: str = "safe"
    threat_level: int = 0
    stance: str = "patrol"
    enemy_ratio: float = 0.0
    balance_ratio: float = 2.0
    own_firepower: int = 0
    enemy_firepower: int = 0
    threat_count: int = 0
    expansion_opportunity: int = 0
    expansion_quality: float = 0.0
    logistics_health: float = 0.0
    logistics_routes: int = 0
    ship_slots_left: int = 0
    owned_ships: int = 0
    owned_planets: int = 0
    ships: dict[int, ShipSituation] = field(default_factory=dict)

    def ship(self, ship_id: int) -> ShipSituation | None:
        return self.ships.get(ship_id)

    def to_dict(self) -> dict:
        """JSON-safe global summary (the block logged per decision)."""
        return {
            "mode": self.mode,
            "threat_level": self.threat_level,
            "stance": self.stance,
            "enemy_ratio": round(self.enemy_ratio, 3),
            "balance_ratio": round(self.balance_ratio, 3),
            "own_firepower": self.own_firepower,
            "enemy_firepower": self.enemy_firepower,
            "threat_count": self.threat_count,
            "expansion_opportunity": self.expansion_opportunity,
            "expansion_quality": round(self.expansion_quality, 1),
            "logistics_health": round(self.logistics_health, 3),
            "logistics_routes": self.logistics_routes,
            "ship_slots_left": self.ship_slots_left,
        }

    def ship_dict(self, ship_id: int) -> dict:
        """Inputs block for one ship decision: mode/threat/fuel (FIX-106)."""
        sit = self.ships.get(ship_id)
        data = {
            "mode": self.mode,
            "threat_level": self.threat_level,
            "stance": self.stance,
        }
        if sit is not None:
            data.update(
                {
                    "fuel": sit.fuel,
                    "fuel_fraction": round(sit.fuel_fraction, 3),
                    "local_threat_severity": sit.local_threat_severity,
                    "local_threat_distance": (
                        round(sit.local_threat_distance, 1)
                        if sit.local_threat_distance is not None
                        else None
                    ),
                    "at_own_planet": sit.at_own_planet,
                }
            )
        return data


@dataclass(frozen=True)
class RoleAssignment:
    """The one unambiguous role assigned to one owned ship this turn."""

    ship_id: int
    role: str
    priority: int
    reason: str
    target_id: int = 0
    target_position: tuple[int, int] | None = None
    reserved: bool = False
    hull_role: str = ""

    def to_dict(self) -> dict:
        return {
            "ship_id": self.ship_id,
            "role": self.role,
            "priority": self.priority,
            "reason": self.reason,
            "target_id": self.target_id,
            "target_position": self.target_position,
            "reserved": self.reserved,
            "hull_role": self.hull_role,
        }


def _local_threat(world: World, threats, position: tuple[int, int]):
    best = None
    best_distance = None
    best_severity = 0
    for threat in threats:
        if threat.position is None:
            continue
        distance = world.map.distance(position, threat.position)
        if best_distance is None or distance < best_distance:
            best = threat
            best_distance = distance
            best_severity = _threat_severity(
                threat.firepower, distance, threat.kind, threat.strength
            )
    return best, best_distance, best_severity


def _ship_situation(world: World, role: ShipRole, threats) -> ShipSituation:
    entry = world.ships.get(role.ship_id)
    if entry is None:
        return ShipSituation(
            ship_id=role.ship_id,
            hull=role.hull,
            hull_role=role.role,
            position=(0, 0),
            fuel=0,
            fuel_tank=100,
            functions=tuple(sorted(role.functions)),
        )
    ship = entry.ship
    position = entry.position
    here = world.own_planet_at(position)
    threat, distance, severity = _local_threat(world, threats, position)
    scout_target = None
    scout = _scout_destination(world, position)
    if scout is not None and _travel_warp(ship, scout[0], urgent=False) > 0:
        scout_target = (scout[1], scout[2])
    logistics_target = None
    nearest = _nearest_own_planet(world, position)
    if nearest is not None and _travel_warp(ship, nearest[0], urgent=False) > 0:
        logistics_target = (nearest[1].id, nearest[2])
    return ShipSituation(
        ship_id=role.ship_id,
        hull=ship.hull,
        hull_role=role.role,
        position=position,
        fuel=max(0, ship.eleN),
        fuel_tank=fuel_tank(ship),
        at_own_planet=here is not None,
        own_planet_id=here.id if here is not None else 0,
        local_threat_id=threat.target_id if threat is not None else 0,
        local_threat_distance=distance,
        local_threat_severity=severity if threat is not None else 0,
        cargo=sum(entry.cargo.values()),
        has_cargo=entry.has_cargo,
        has_colonists=ship.col > 0,
        damage=ship.damage,
        crew=ship.crew,
        reachable_scout_target=scout_target,
        reachable_logistics_target=logistics_target,
        functions=tuple(sorted(role.functions)),
    )


def _is_support_role(role: ShipRole) -> bool:
    return role.is_alchemy or role.is_refinery or role.terraforms


def _support_label(role: ShipRole) -> str:
    if role.is_alchemy:
        return "alchemy"
    if role.is_refinery:
        return "refinery"
    return "terraformer"


def assess_situation(
    world: World,
    roles,
    threats,
    balance: ForceBalance,
    expansion=None,
    economy: EconomyPlan | None = None,
) -> SituationAssessment:
    """Global mode plus one :class:`ShipSituation` per owned ship.

    *mode* is ``safe`` without a pressing contact, ``contested`` when a
    contact is inside our space or the balance is not clearly ours, and
    ``emergency`` for a severe close contact (or a defend stance against
    one).  Expansion opportunity and logistics health come from the
    expansion plan when there is one; before it runs they are estimated
    from the coverage radius and the ranked targets.
    """
    roles = list(roles)
    threats = list(threats)
    ships = {
        role.ship_id: _ship_situation(world, role, threats) for role in roles
    }
    max_severity = max((threat.severity for threat in threats), default=0)
    distances = [
        threat.distance
        for threat in threats
        if threat.distance is not None
    ]
    min_distance = min(distances) if distances else None
    if not threats:
        mode, threat_level = "safe", 0
    elif max_severity >= 3 or (
        balance.stance == "defend" and max_severity >= 2
    ):
        mode, threat_level = "emergency", max_severity
    elif (
        max_severity >= 2
        or balance.stance in ("defend", "raid")
        or (min_distance is not None and min_distance <= 250)
    ):
        mode, threat_level = "contested", max_severity
    else:
        mode, threat_level = "safe", max_severity

    if expansion is not None:
        opportunity = len(getattr(expansion, "targets", ()) or ())
        quality = sum(
            float(getattr(target, "score", 0.0) or 0.0)
            for target in getattr(expansion, "targets", ()) or ()
        )
        routes = len(getattr(expansion, "logistics", ()) or ())
        freighters = [
            role
            for role in roles
            if role.role in ("freighter", "transport")
            and not _is_support_role(role)
        ]
        logistics_ships = {
            getattr(route, "ship_id", 0)
            for route in getattr(expansion, "logistics", ()) or ()
        } | {
            mission.ship_id
            for mission in getattr(expansion, "missions", ()) or ()
            if getattr(mission, "logistics", False)
        }
        health = (
            min(1.0, len(logistics_ships) / len(freighters))
            if freighters
            else (1.0 if routes else 0.0)
        )
    else:
        try:
            opportunity = len(expansion_rules.coverage_targets(world))
            quality = sum(
                float(target.score)
                for target in expansion_rules.rank_targets(world)
            )
        except Exception:
            opportunity, quality = 0, 0.0
        routes, health = 0, 0.0

    own = balance.own_firepower
    return SituationAssessment(
        mode=mode,
        threat_level=threat_level,
        stance=balance.stance,
        enemy_ratio=(balance.enemy_firepower / own) if own > 0 else float(balance.enemy_firepower),
        balance_ratio=balance.ratio,
        own_firepower=own,
        enemy_firepower=balance.enemy_firepower,
        threat_count=len(threats),
        expansion_opportunity=opportunity,
        expansion_quality=quality,
        logistics_health=health,
        logistics_routes=routes,
        ship_slots_left=world.ship_slots_left,
        owned_ships=len(world.owned_ships),
        owned_planets=len(world.owned_planets),
        ships=ships,
    )


def allocate_roles(
    world: World,
    roles,
    threats,
    balance: ForceBalance,
    situation: SituationAssessment | None = None,
    *,
    expansion=None,
    economy: EconomyPlan | None = None,
    composition: FleetComposition | None = None,
    fuel_queue: dict[int, int] | None = None,
    role_book: RoleHistoryBook | None = None,
    role_hold_turns: int = ROLE_HOLD_TURNS,
    role_flip_limit: int = ROLE_FLIP_LIMIT,
    contracts=None,
) -> dict[int, RoleAssignment]:
    """Assign exactly one role to every owned ship (FIX-106).

    Hierarchy, strongest first: a dry ship refuels; an alchemy/refinery/
    terraformer hull is reserved as support; a Lizard warship at a planet
    keeps Hissssss (E3/E6/E9) unless a severe local threat turns it into a
    defender/interceptor; a warship under a severe local threat defends,
    intercepts or attacks; a warship next to a threatened freighter escorts
    it; then colonizers and logistics by cargo, colonists, expansion
    missions and routes; then scouts with fuel; warships without a local
    threat defend the nearest own world; anything left waits as explicit
    logistics/garrison with a reason.

    With *role_book* the result is passed through :func:`stabilize_roles`
    (FIX-09): a role is held while its target is valid and the cooldown
    has not elapsed.  The book is optional, so every existing caller keeps
    its behaviour.
    """
    roles = list(roles)
    threats = list(threats)
    # FIX-03: a teammate is never a local threat, even when the caller
    # passes a list that still contains one.
    threats = [
        threat for threat in threats if not world.is_friendly(threat.owner)
    ]
    if situation is None:
        situation = assess_situation(
            world, roles, threats, balance, expansion=expansion, economy=economy
        )
    known = {role.ship_id for role in roles}
    for entry in world.owned_ships:
        if entry.id not in known:
            roles.append(classify_ship(entry.ship))
    roles.sort(key=lambda role: role.ship_id)

    missions = {
        mission.ship_id: mission
        for mission in (getattr(expansion, "missions", ()) or ())
    }
    recalls = {
        recall.ship_id: recall
        for recall in (getattr(expansion, "recalls", ()) or ())
    }
    logistics_routes = {
        route.ship_id: route
        for route in (getattr(expansion, "logistics", ()) or ())
    }
    route_ids = {
        route.ship_id for route in (getattr(expansion, "routes", ()) or ())
    }
    is_lizard = own_race(world) == 2
    taken_colony_targets: set[int] = set()
    result: dict[int, RoleAssignment] = {}

    def colony_target(ship: Ship):
        """Best untaken new-colony target for *ship*, ranked order first."""
        candidates: list[tuple[int, tuple[int, int]]] = []
        # The planet this ship is already flying to (its RST waypoint) is
        # its target even when the planet has dropped out of the RST --
        # a scanned world is only listed while a scout orbits it, and
        # without this the coloniser was retasked to logistics the turn
        # after launch and never arrived (FIX-107).
        waypoint = _waypoint_planet(world, ship)
        if waypoint is not None:
            planet = world.planet(waypoint[0])
            # An own world is a delivery, not a new claim; the allocator
            # still needs it named so the ship keeps its course.
            if planet is None or planet.owner == 0:
                return waypoint
        if expansion is not None:
            for target in getattr(expansion, "targets", ()) or ():
                if not target.developing and target.position is not None:
                    candidates.append((target.planet_id, target.position))
        if economy is not None:
            for target in economy.colony_targets:
                planet = world.planet(target.planet_id)
                if planet is None:
                    continue
                position = _known_planet_position(world, planet)
                if position is not None:
                    candidates.append((target.planet_id, position))
        if not candidates:
            try:
                ranked = expansion_rules.rank_targets(world)
            except Exception:
                ranked = []
            for target in ranked:
                if not target.developing and target.position is not None:
                    candidates.append((target.planet_id, target.position))
        fresh = [item for item in candidates if item[0] not in taken_colony_targets]
        if not fresh:
            return None
        origin = (ship.xShip, ship.yShip)
        for planet_id, position in fresh:
            distance = world.map.distance(origin, position)
            if distance <= 1 or _travel_warp(ship, distance, urgent=False) > 0:
                taken_colony_targets.add(planet_id)
                return planet_id, position
        planet_id, position = min(
            fresh, key=lambda item: world.map.distance(origin, item[1])
        )
        taken_colony_targets.add(planet_id)
        return planet_id, position

    def nearest_cargo_ship(ship_id: int, position: tuple[int, int]):
        best = None
        best_distance = None
        for entry in world.owned_ships:
            if entry.id == ship_id or not entry.has_cargo:
                continue
            distance = world.map.distance(position, entry.position)
            if best_distance is None or distance < best_distance:
                best, best_distance = entry, distance
        return best, best_distance

    # FIX-11: at most MAX_INTERCEPTORS_PER_THREAT ships answer one contact,
    # and they are the nearest ones.  The slots are decided before the loop
    # so the ship-id order cannot give the place to a farther ship.
    intercept_candidates: dict[int, list[tuple[float, int, int]]] = {}
    for role in roles:
        entry = world.ships.get(role.ship_id)
        if (
            entry is None
            or not role.warship
            or role.firepower < 3
            or entry.ship.eleN < 1
        ):
            continue
        threat, _distance, _severity = _local_threat(
            world, threats, entry.position
        )
        if threat is None or threat.kind != "ship":
            continue
        reach = intercept_reach(world, entry.ship, threat.position)
        if reach is None:
            continue
        intercept_candidates.setdefault(threat.target_id, []).append(
            (reach[0], reach[1], role.ship_id)
        )
    intercept_slots: dict[int, dict[int, tuple[float, int]]] = {}
    for target_id, candidates in intercept_candidates.items():
        candidates.sort()
        intercept_slots[target_id] = {
            ship_id: (distance, turns)
            for distance, turns, ship_id in candidates[
                :MAX_INTERCEPTORS_PER_THREAT
            ]
        }

    for role in roles:
        entry = world.ships.get(role.ship_id)
        if entry is None:
            continue
        ship = entry.ship
        position = entry.position
        sit = situation.ships.get(role.ship_id) or _ship_situation(
            world, role, threats
        )
        nearest_own = _nearest_own_planet(world, position)
        own_target = (
            (nearest_own[1].id, nearest_own[2]) if nearest_own is not None else None
        )
        threat, threat_distance, threat_severity = _local_threat(
            world, threats, position
        )
        severe = bool(threat is not None and sit.severe_local_threat)
        # A scout hull with one beam is a "warship" for ShipRole purposes
        # but it cannot fight: combat roles need escort-class firepower,
        # otherwise every scout near a freighter/threat stops scouting.
        combatant = role.warship and role.firepower >= 3

        def put(
            assigned: str,
            priority: int,
            reason: str,
            target_id: int = 0,
            target_position: tuple[int, int] | None = None,
            reserved: bool = False,
        ) -> None:
            result[role.ship_id] = RoleAssignment(
                ship_id=role.ship_id,
                role=assigned,
                priority=priority,
                reason=reason,
                target_id=target_id,
                target_position=target_position,
                reserved=reserved,
                hull_role=role.role,
            )

        # Towed / towing ships keep their current orders (the idle pass
        # leaves them alone); name that explicitly instead of inventing work.
        if ship.tow or any(
            other.ship.tow == role.ship_id for other in world.owned_ships
        ):
            put(
                "garrison",
                5,
                "towed or towing another ship: keep current orders",
                reserved=True,
            )
            continue

        # A planned expansion cargo run (or scout route) at a fuelled home
        # planet loads its own fuel this turn, so refuel/hisser must not
        # claim the ship first: the old step order assigned "refuel" to
        # every dry starting freighter, ``expansion_blocked`` then dropped
        # the cargo mission, and no colony run ever launched on turn 1
        # (FIX-107, seed 201 races 2/3).  The run itself is assigned at
        # step 8 below.
        cargo_mission = missions.get(role.ship_id)
        cargo_launch = False
        if cargo_mission is not None:
            mission_home = world.planet(cargo_mission.home_planet_id)
            if mission_home is not None:
                mission_home_pos = _known_planet_position(world, mission_home)
                cargo_launch = (
                    mission_home_pos == position
                    and world.planet_has_fuel(mission_home)
                )
        route_launch = (
            role.ship_id in route_ids
            and sit.at_own_planet
            and sit.own_planet_id in world.planets
            and world.planet_has_fuel(world.planets[sit.own_planet_id])
        )
        # A colonist carrier that has *arrived* at a planet must unload
        # before anything else (refuel included): it reaches the target
        # on fumes (fuel 2 of 250 kt in seed 201), the nearly-dry/refuel
        # steps claimed it, and the colony task gate then refused it --
        # the ship sat on the planet with its colonists for 25 turns
        # while fresh colonisers kept launching (FIX-107).
        at_delivery = (
            sit.has_colonists and world.any_planet_at(position) is not None
        )

        # 1. A dry ship refuels before anything else can use it.
        if (
            sit.fuel < 1
            and not cargo_launch
            and not route_launch
            and not at_delivery
        ):
            fuel_point = _nearest_fuel_planet(
                world, position, queue=fuel_queue
            )
            if sit.at_own_planet and sit.own_planet_id:
                here = world.planets.get(sit.own_planet_id)
                # A planet with only a little neutronium is not a fuel
                # source: the base refuel mission keeps the last stock for
                # expansion ships (seed 407: six loaded transports parked
                # at home with 0 fuel while the base had 62 kt left).  A dry
                # ship there must go to a real source or wait, never loop
                # on mission 11 at a planet that cannot fill it.  The
                # fuel-wait path (idle/escalation) still waives the reserve
                # for a dry hull, and refuel_base_ids lets the base serve it.
                can_load_here = here is not None and planet_can_refuel(
                    world, here, ship
                )
                if not can_load_here:
                    if fuel_point is not None:
                        put(
                            "refuel",
                            90,
                            f"fuel {sit.fuel} kt: own planet "
                            f"#{sit.own_planet_id} keeps its neutronium; "
                            f"head to fuel at planet #{fuel_point[1].id}",
                            target_id=fuel_point[1].id,
                            target_position=fuel_point[2],
                            reserved=True,
                        )
                    elif here is not None:
                        # No usable source anywhere: do not park the ship on
                        # mission 11 forever.  Garrison it and keep the last
                        # neutronium for expansion ships.
                        put(
                            "garrison",
                            60,
                            f"dry {role.role}: no usable fuel source at "
                            f"#{here.id}; reserve its neutronium and defend "
                            "in place",
                            target_id=here.id,
                            target_position=position,
                            reserved=True,
                        )
                    else:
                        put(
                            "refuel",
                            90,
                            f"fuel {sit.fuel} kt: no own fuel planet known, "
                            "wait for a tanker",
                            reserved=True,
                        )
                    continue
                put(
                    "refuel",
                    90,
                    f"fuel {sit.fuel} kt: load fuel at own planet "
                    f"#{sit.own_planet_id}",
                    target_id=sit.own_planet_id,
                    target_position=position,
                    reserved=True,
                )
            elif fuel_point is not None:
                put(
                    "refuel",
                    90,
                    f"fuel {sit.fuel} kt: head to fuel at planet "
                    f"#{fuel_point[1].id}",
                    target_id=fuel_point[1].id,
                    target_position=fuel_point[2],
                    reserved=True,
                )
            else:
                put(
                    "refuel",
                    90,
                    f"fuel {sit.fuel} kt: no own fuel planet known, "
                    "wait for a tanker",
                    reserved=True,
                )
            continue

        # 2. Support hulls (alchemy/refinery/terraform by HULLFUNC) are
        #    reserved for their function, never ordinary freighters.  A
        #    terraformer is routed to an off-optimum planet instead of the
        #    nearest world: the reason names the planet, its temperature and
        #    the 50 degree target (user rule).
        if _is_support_role(role):
            label = _support_label(role)
            target_id, target_position = own_target or (0, None)
            if role.terraforms:
                target = terraform_target(
                    world, role.hull, own_race(world), position
                )
                if target is not None:
                    put(
                        "support",
                        75,
                        f"{label} hull (HULLFUNC): planet #{target.id} "
                        f"temp {target.temperature} -> "
                        f"{TERRAFORM_TARGET_TEMP} for fastest growth",
                        target_id=target.id,
                        target_position=(
                            target.position
                            or world.map.planet_position(target.id)
                        ),
                        reserved=True,
                    )
                    continue
            put(
                "support",
                75,
                f"{label} hull (HULLFUNC): reserve for {label} work, "
                "not cargo/scout duty",
                target_id=target_id,
                target_position=target_position,
                reserved=True,
            )
            continue

        # 3. Lizard Hissssss at a planet (E3/E6/E9).  It yields only to a
        #    favourable intercept (severe ship contact, winning balance);
        #    an unfavourable contact still leaves Hisss ahead of scouting,
        #    and a real attack/intercept campaign task overrides it.
        hiss_planet = world.any_planet_at(position) if is_lizard else None
        favourable_intercept = (
            severe
            and threat is not None
            and threat.kind == "ship"
            and balance.ratio >= 1.0
            and balance.stance in ("attack", "raid")
        )
        if (
            is_lizard
            and role.warship
            and hiss_planet is not None
            and sit.fuel >= 1
            and not favourable_intercept
            and not cargo_launch
            and not route_launch
        ):
            put(
                "hisser",
                80,
                f"Lizard warship at planet #{hiss_planet} with fuel "
                f"{sit.fuel} kt: Hissssss (E3/E6)",
                target_id=hiss_planet,
                target_position=position,
                reserved=True,
            )
            continue

        # 4. Severe local threat: warships fight, weak ships fall back.
        if severe and threat is not None:
            if combatant:
                point = _defense_point(world, threat)
                # FIX-11: only the nearest two interceptors of a contact
                # get the order, and only when this ship can reach it in
                # INTERCEPT_MAX_TURNS turns on its fuel (intercept_reach).
                slot = (
                    intercept_slots.get(threat.target_id, {}).get(
                        role.ship_id
                    )
                    if threat.kind == "ship"
                    and balance.ratio >= 1.0
                    and balance.stance in ("attack", "raid")
                    else None
                )
                reach = intercept_reach(world, ship, threat.position)
                if slot is not None:
                    distance, turns = slot
                    put(
                        "interceptor",
                        85,
                        f"local threat #{threat.target_id} severity "
                        f"{threat_severity} at {distance:.0f} ly from this "
                        f"ship, {turns} turns and we are not losing "
                        f"({balance.stance}): intercept",
                        target_id=threat.target_id,
                        target_position=threat.position,
                    )
                elif balance.stance == "attack" and threat.kind == "planet":
                    put(
                        "attacker",
                        70,
                        f"local enemy planet #{threat.target_id} and "
                        f"stance attack: attack it",
                        target_id=threat.target_id,
                        target_position=threat.position,
                    )
                elif reach is None or (
                    point is not None
                    and intercept_reach(world, ship, point) is None
                ):
                    # FIX-12: a defender uses the same reachability filter
                    # as an interceptor.  A contact (or the world nearest
                    # to it) that takes more than INTERCEPT_MAX_TURNS turns
                    # is not chased across the map: hold the nearest own
                    # world instead.
                    target_id, target_position = own_target or (0, None)
                    put(
                        "defender",
                        95 if situation.mode == "emergency" else 85,
                        f"local threat #{threat.target_id} severity "
                        f"{threat_severity} at {threat_distance:.0f} ly is "
                        f"not reachable within {INTERCEPT_MAX_TURNS} "
                        f"turns: defend own world #{target_id or '?'} "
                        "instead",
                        target_id=target_id,
                        target_position=target_position,
                    )
                else:
                    distance, turns = reach
                    put(
                        "defender",
                        95 if situation.mode == "emergency" else 85,
                        f"local threat #{threat.target_id} severity "
                        f"{threat_severity} at {distance:.0f} ly from "
                        f"this ship, {turns} turns (mode "
                        f"{situation.mode}): defend the nearest world",
                        target_id=threat.target_id,
                        target_position=point,
                    )
                continue
            if role.role == "scout":
                target_id, target_position = own_target or (0, None)
                put(
                    "scout",
                    45,
                    f"local threat #{threat.target_id} nearby: weak scout "
                    "falls back toward own world instead of scouting on",
                    target_id=target_id,
                    target_position=target_position,
                )
                continue
            # Freighters under threat fall through to logistics (home).

        # 5. Escort a threatened cargo ship when we are next to it.  A
        #    planned cargo launch at home outranks escort duty: the ship
        #    *is* the cargo run this turn (seed 201 race 5 ship 409 was
        #    assigned escort for a nearby scout and its colonise mission
        #    was then dropped as blocked, turn after turn).
        if combatant and threats and not cargo_launch:
            cargo_entry, cargo_distance = nearest_cargo_ship(
                role.ship_id, position
            )
            if (
                cargo_entry is not None
                and cargo_distance is not None
                and cargo_distance <= 100
                and situation.mode in ("contested", "emergency")
            ):
                put(
                    "escort",
                    60,
                    f"cargo ship #{cargo_entry.id} within "
                    f"{cargo_distance:.0f} ly in a {situation.mode} "
                    "situation: escort it",
                    target_id=cargo_entry.id,
                    target_position=cargo_entry.position,
                )
                continue

        # 6. Hull-specialist warships: minelayers mine, beam ships sweep
        #    for the Crystal/Robot case the composition asked for.
        if role.role == "minelayer" and role.can_mine and not cargo_launch:
            target_id, target_position = own_target or (0, None)
            put(
                "minelayer",
                65,
                "minelayer hull with torpedoes and fuel: lay mines",
                target_id=target_id,
                target_position=target_position,
            )
            continue
        enemy_race_wants_sweep = composition is not None and (
            composition.enemy_race in (7, 9)
            or composition.wanted.get("sweeper", 0) >= 2
        )
        if (
            enemy_race_wants_sweep
            and role.can_sweep
            and role.warship
            and role.role == "escort"
            and not cargo_launch
        ):
            target_id, target_position = own_target or (0, None)
            put(
                "sweeper",
                65,
                "beam escort against a mining enemy: minesweeper duty",
                target_id=target_id,
                target_position=target_position,
            )
            continue

        # 7. Nearly dry at a fuelled home (or nowhere to go on the fuel
        #    left): top up before any move is promised.
        here_fuel = (
            sit.at_own_planet
            and sit.own_planet_id in world.planets
            and world.planet_has_fuel(world.planets[sit.own_planet_id])
        )
        if (
            sit.fuel_fraction < 0.08
            and not cargo_launch
            and not route_launch
            and not at_delivery
            and (
                here_fuel
                or (
                    sit.reachable_scout_target is None
                    and sit.reachable_logistics_target is None
                )
            )
        ):
            put(
                "refuel",
                88,
                f"only {sit.fuel} kt of {sit.fuel_tank} kt: refuel first",
                target_id=sit.own_planet_id,
                target_position=position if here_fuel else None,
                reserved=True,
            )
            continue

        # 8. Expansion cargo first: a planned run defines the role.
        mission = missions.get(role.ship_id)
        if mission is not None:
            if getattr(mission, "logistics", False) or getattr(
                mission, "develop", False
            ):
                put(
                    "logistics",
                    50,
                    f"expansion logistics run to planet "
                    f"#{mission.target_planet_id}: {mission.reason}",
                    target_id=mission.target_planet_id,
                    target_position=mission.waypoint,
                )
            else:
                put(
                    "colonizer",
                    55,
                    f"expansion cargo run to planet "
                    f"#{mission.target_planet_id}: {mission.reason}",
                    target_id=mission.target_planet_id,
                    target_position=mission.waypoint,
                )
            continue

        # 9. Persistent logistics route between home and a colony.
        route = logistics_routes.get(role.ship_id)
        if route is not None:
            home_planet = world.planet(route.home_planet_id)
            colony_planet = world.planet(route.planet_id)
            home_pos = (
                _known_planet_position(world, home_planet)
                if home_planet is not None
                else None
            )
            colony_pos = (
                _known_planet_position(world, colony_planet)
                if colony_planet is not None
                else None
            )
            if colony_pos is not None and position == colony_pos and home_pos:
                put(
                    "logistics",
                    50,
                    f"logistics route #{route.planet_id}: return home "
                    f"#{route.home_planet_id} to reload",
                    target_id=route.home_planet_id,
                    target_position=home_pos,
                )
            elif colony_pos is not None:
                put(
                    "logistics",
                    50,
                    f"logistics route to colony #{route.planet_id} "
                    f"from home #{route.home_planet_id}",
                    target_id=route.planet_id,
                    target_position=colony_pos,
                )
            else:
                put(
                    "logistics",
                    50,
                    f"logistics route #{route.planet_id}: keep the route",
                    target_id=route.planet_id,
                )
            continue

        # 10. Colonists on board: colonize the best reachable new world.
        if sit.has_colonists:
            found = colony_target(ship)
            if found is not None:
                planet_id, target_position = found
                put(
                    "colonizer",
                    55,
                    f"carrying {ship.col} colonists: colonize planet "
                    f"#{planet_id}",
                    target_id=planet_id,
                    target_position=target_position,
                )
            else:
                target_id, target_position = own_target or (0, None)
                put(
                    "logistics",
                    50,
                    f"carrying {ship.col} colonists but no reachable "
                    "new world known: haul to an own world",
                    target_id=target_id,
                    target_position=target_position,
                )
            continue

        # 10b. A scout hull with fuel scouts even if it carries a token
        #      cargo load; expansion routes used to outrank that load.
        if role.role == "scout" and sit.fuel >= 1:
            scout = sit.reachable_scout_target
            put(
                "scout",
                45,
                f"scout hull with fuel {sit.fuel} kt and no local "
                "threat: explore"
                + (
                    f" planet #{scout[0]}"
                    if scout is not None
                    else " (patrol until a target is scanned)"
                ),
                target_id=scout[0] if scout is not None else 0,
                target_position=scout[1] if scout is not None else None,
            )
            continue

        # 11. Recall home for loading is logistics; cargo on board too.
        recall = recalls.get(role.ship_id)
        if recall is not None:
            put(
                "logistics",
                50,
                f"empty freighter recalled home to load: {recall.reason}",
                target_id=recall.home_planet_id,
                target_position=recall.waypoint,
            )
            continue
        if sit.has_cargo:
            target_id, target_position = own_target or (0, None)
            put(
                "logistics",
                50,
                f"carrying {sit.cargo} kt of cargo: haul it to own "
                f"planet #{target_id}",
                target_id=target_id,
                target_position=target_position,
            )
            continue

        # 12. Winning balance against an enemy world: attack with heavies.
        planet_threats = [t for t in threats if t.kind == "planet"]
        if (
            balance.stance == "attack"
            and planet_threats
            and role.warship
            and role.firepower >= 12
        ):
            attack = planet_threats[0]
            put(
                "attacker",
                70,
                f"stance attack and firepower {role.firepower}: attack "
                f"enemy planet #{attack.target_id}",
                target_id=attack.target_id,
                target_position=attack.position,
            )
            continue

        # 13. Scouts with fuel scout.  Empty freighters/transports without a
        #     cargo task stay on logistics at an own world; they must not
        #     detour into exploration (C_NO_EMPTY_FREIGHTER_SCOUT).
        if role.role == "scout":
            scout = sit.reachable_scout_target
            put(
                "scout",
                45,
                f"scout hull with fuel {sit.fuel} kt and no local "
                "threat: explore"
                + (
                    f" planet #{scout[0]}"
                    if scout is not None
                    else " (patrol until a target is scanned)"
                ),
                target_id=scout[0] if scout is not None else 0,
                target_position=scout[1] if scout is not None else None,
            )
            continue
        if role.role in ("freighter", "transport"):
            target_id, target_position = own_target or (0, None)
            put(
                "logistics",
                50,
                f"freighter with fuel {sit.fuel} kt and no cargo "
                "task: stay on logistics at an own world",
                target_id=target_id,
                target_position=target_position,
            )
            continue

        # 14. Remaining warships defend the nearest own world (the idle
        #     pass then falls back to scouting/patrol when already there).
        if combatant:
            target_id, target_position = own_target or (0, None)
            put(
                "defender",
                60,
                f"warship with fuel {sit.fuel} kt and no local threat "
                f"(mode {situation.mode}): defend nearest own world "
                f"#{target_id}",
                target_id=target_id,
                target_position=target_position,
            )
            continue

        # 15. Last resort: explicit garrison at home, scout in space.
        if sit.at_own_planet:
            put(
                "garrison",
                10,
                f"at own planet #{sit.own_planet_id} with no other "
                f"reachable task on fuel {sit.fuel} kt: garrison",
                target_id=sit.own_planet_id,
                target_position=position,
            )
        else:
            scout = sit.reachable_scout_target
            put(
                "scout",
                40,
                f"in space with fuel {sit.fuel} kt: scout"
                + (
                    f" planet #{scout[0]}"
                    if scout is not None
                    else " (patrol)"
                ),
                target_id=scout[0] if scout is not None else 0,
                target_position=scout[1] if scout is not None else None,
            )
    # L1 contracts: a freighter/terraformer/alchemy ship never carries a
    # combat or scout assignment role, whatever the allocator decided.  A
    # contract ship keeps its own logistics/support role instead, so the
    # later passes cannot turn it into an escort or scout.
    if contracts is not None:
        for ship_id in list(result):
            contract = contracts.get(ship_id)
            if contract is None or getattr(contract, "role", "") in (
                ship_contracts.ROLE_OTHER,
                ship_contracts.ROLE_FIRST_WAVE_SCOUT,
                ship_contracts.ROLE_SCOUT,
            ):
                continue
            assignment = result[ship_id]
            if contract.role == ship_contracts.ROLE_FREIGHTER:
                allowed = {
                    "freighter",
                    "logistics",
                    "transport",
                    "colonizer",
                    "refuel",
                    "tanker",
                    "garrison",
                }
                fallback = "logistics"
            elif contract.role in (
                ship_contracts.ROLE_TERRAFORMER,
                ship_contracts.ROLE_ALCHEMY,
            ):
                allowed = {"support", "refuel", "garrison"}
                fallback = "support"
            else:
                continue
            if assignment.role not in allowed:
                result[ship_id] = replace(
                    assignment,
                    role=fallback,
                    priority=min(assignment.priority, 50),
                    reason=(
                        f"{assignment.reason} (contract "
                        f"{contract.role}: {assignment.role} -> {fallback})"
                    ),
                    target_id=0,
                    target_position=None,
                )
    if role_book is not None:
        result = stabilize_roles(
            world,
            result,
            role_book,
            hold_turns=role_hold_turns,
            flip_limit=role_flip_limit,
            threats=threats,
        )
    # L1 contracts (post-stabilize): keep a held freighter/terraformer/
    # alchemy role from leaking back into a combat/scout assignment.
    if contracts is not None:
        for ship_id in list(result):
            contract = contracts.get(ship_id)
            if contract is None or getattr(contract, "role", "") in (
                ship_contracts.ROLE_OTHER,
                ship_contracts.ROLE_FIRST_WAVE_SCOUT,
                ship_contracts.ROLE_SCOUT,
            ):
                continue
            assignment = result[ship_id]
            if contract.role == ship_contracts.ROLE_FREIGHTER:
                allowed = {
                    "freighter",
                    "logistics",
                    "transport",
                    "colonizer",
                    "refuel",
                    "tanker",
                    "garrison",
                }
                fallback = "logistics"
            elif contract.role in (
                ship_contracts.ROLE_TERRAFORMER,
                ship_contracts.ROLE_ALCHEMY,
            ):
                allowed = {"support", "refuel", "garrison"}
                fallback = "support"
            else:
                continue
            if assignment.role not in allowed:
                result[ship_id] = replace(
                    assignment,
                    role=fallback,
                    target_id=0,
                    target_position=None,
                )
    # FIX-11: a held role obeys the same reachability and cap as a fresh
    # one -- a target that moved away or a third ship on one contact is
    # demoted to a defender instead of chasing.
    threats_by_id = {threat.target_id: threat for threat in threats}

    def _defend_instead(ship_id: int, assignment, note: str) -> None:
        threat = threats_by_id.get(assignment.target_id)
        point = (
            _defense_point(world, threat)
            if threat is not None
            else assignment.target_position
        )
        result[ship_id] = replace(
            assignment,
            role="defender",
            priority=min(assignment.priority, 60),
            target_position=point,
            reason=f"{assignment.reason}; {note}: defend instead",
        )

    intercept_groups: dict[int, list[tuple[float, int]]] = {}
    for ship_id, assignment in result.items():
        if assignment.role != "interceptor" or not assignment.target_id:
            continue
        entry = world.ships.get(ship_id)
        reach = (
            intercept_reach(world, entry.ship, assignment.target_position)
            if entry is not None
            else None
        )
        if reach is None:
            _defend_instead(
                ship_id,
                assignment,
                f"contact not reachable within {INTERCEPT_MAX_TURNS} turns",
            )
            continue
        intercept_groups.setdefault(assignment.target_id, []).append(
            (reach[0], ship_id)
        )
    for target_id, members in intercept_groups.items():
        members.sort()
        for _distance, ship_id in members[MAX_INTERCEPTORS_PER_THREAT:]:
            _defend_instead(
                ship_id,
                result[ship_id],
                f"{MAX_INTERCEPTORS_PER_THREAT} interceptors already on "
                f"#{target_id}",
            )
    return result


#: Campaign kinds each assigned role may be given by the campaign pass.
#: Roles absent here (support/logistics/colonizer/refuel/garrison) never
#: take a campaign task; a scout never becomes a defender without a local
#: threat (the allocator would have said so), and a hisser only attacks.
CAMPAIGN_KINDS_BY_ROLE: dict[str, frozenset[str]] = {
    "scout": frozenset({"explore"}),
    "defender": frozenset({"defend", "intercept", "sweep"}),
    "interceptor": frozenset({"intercept", "defend", "attack_planet"}),
    "attacker": frozenset({"attack_planet", "intercept", "defend"}),
    "escort": frozenset({"defend", "intercept", "attack_planet"}),
    "sweeper": frozenset({"sweep", "defend"}),
    "minelayer": frozenset({"mine", "sweep", "defend"}),
    "hisser": frozenset({"attack_planet", "intercept"}),
}


#: Starbase tech order code -> native base attribute.
_ATOMIC_TECH_ATTR = {0x29: "Etech", 0x2A: "Htech", 0x2B: "Wtech", 0x36: "Ttech"}
#: Tech level that unlocks every part of the built-in ship list.
_ATOMIC_FULL_TECH = 10


def _apply_atomic_tech(
    world: World,
    economy: EconomyPlan,
    planet: WorldPlanet,
    code: int,
    target: int,
) -> int | None:
    """Set this turn's planned tech *code* to absolute *target*.

    Credits are charged/refunded from the planet's remaining stock so the
    build can be priced against the after-tech budget (PHost buys tech
    before parts).  Returns the previous credit value, or ``None`` when
    the increase cannot be paid.  ``target <= native`` removes the order
    and refunds everything (rollback).
    """
    base = world.base_at(planet.id)
    attr = _ATOMIC_TECH_ATTR.get(code)
    if base is None or attr is None:
        return None
    native = int(getattr(base, attr, 1) or 1)
    target = max(native, min(int(target), _ATOMIC_FULL_TECH))
    base_plan = next(
        (b for b in economy.bases if b.base_id == base.baseID), None
    )
    plan = economy.planet(planet.id)
    if base_plan is None or plan is None:
        return None
    current = int(base_plan.tech.get(code, native))
    budget = plan.cargo.get(CARGO_CREDITS, planet.credits)
    if target > current:
        cost = _tech_cost(current, target)
        if budget < cost:
            base_plan.tech_blocked[code] = {
                "target": target,
                "native": native,
                "current": current,
                "cost": cost,
                "budget": budget,
                "reason": (
                    f"tech {code:#04x} -> {target} costs {cost} mc but only "
                    f"{budget} mc remain after the other orders"
                ),
            }
            return None
        plan.cargo[CARGO_CREDITS] = budget - cost
    elif target < current:
        plan.cargo[CARGO_CREDITS] = budget + _tech_cost(target, current)
    base_plan.tech_blocked.pop(code, None)
    base_plan.reasons = [
        reason
        for reason in base_plan.reasons
        if not reason.startswith(f"atomic tech {code:#04x}")
    ]
    if target <= native:
        base_plan.tech.pop(code, None)
    else:
        base_plan.tech[code] = target
        base_plan.reasons.append(
            f"atomic tech {code:#04x} -> {target} paid with the build on "
            f"base #{base.baseID}"
        )
    return budget


def _build_tech_targets(build, base) -> dict[int, int]:
    """Tech levels this build requires by order code (above the base).

    A deferred build (``order_hull=False``) needs nothing: no parts are
    bought, so no tech may be charged for it.
    """
    required: dict[int, int] = {}
    if not build.order_hull or base is None:
        return required
    for code, part_id, specs, native in (
        (0x29, build.engine, ENGINES, base.Etech),
        (0x2A, build.hull, HULLS, base.Htech),
        (0x2B, build.beam, BEAMS, base.Wtech),
        (0x36, build.torp, TORPS, base.Ttech),
    ):
        spec = specs.get(part_id) if part_id else None
        if spec is not None and spec.tech > native:
            required[code] = spec.tech
    return required


def _build_needs_tech(build, base, code: int) -> bool:
    """True when *build* actually uses the level bought by *code*."""
    if not build.order_hull:
        return False
    if code == 0x29:
        spec = ENGINES.get(build.engine)
        return spec is not None and spec.tech > base.Etech
    if code == 0x2A:
        spec = HULLS.get(build.hull)
        return spec is not None and spec.tech > base.Htech
    if code == 0x2B:
        spec = BEAMS.get(build.beam)
        return spec is not None and spec.tech > base.Wtech
    if code == 0x36:
        spec = TORPS.get(build.torp)
        return spec is not None and spec.tech > base.Ttech
    return False


def _merge_contract_violations(
    first: list[dict], second: list[dict]
) -> list[dict]:
    """Union of two violation lists, keeping the first occurrence order."""
    merged = list(first)
    seen = {
        (
            item.get("ship_id"),
            item.get("contract_role"),
            item.get("task_role"),
            item.get("mission"),
        )
        for item in merged
    }
    for item in second or ():
        key = (
            item.get("ship_id"),
            item.get("contract_role"),
            item.get("task_role"),
            item.get("mission"),
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


#: Task role of an evacuation flight per contract role.  The contract itself
#: is never rewritten: the evacuation is a temporary officer directive, so the
#: role only describes the flight and the ship keeps its contract.
EVAC_ROLES_BY_CONTRACT = {
    ship_contracts.ROLE_FREIGHTER: "freighter",
    ship_contracts.ROLE_FIRST_WAVE_SCOUT: "scout",
    ship_contracts.ROLE_SCOUT: "scout",
    ship_contracts.ROLE_TERRAFORMER: "support",
    ship_contracts.ROLE_ALCHEMY: "support",
}

#: Classified roles that are genuine combat ships: they stay with the combat
#: branch instead of evacuating.  An armed *scout* is deliberately not in this
#: set: the first-wave Outrider may carry one beam, but its legal answer to a
#: stronger contact is to fly away and look for free planets (pre-Merlin
#: warships are forbidden anyway).
EVAC_COMBAT_ROLES = frozenset(
    {"escort", "cruiser", "capital", "carrier", "minelayer"}
)


def evac_vulnerable(role: ShipRole) -> bool:
    """True when *role* should get an emergency evacuation directive.

    Only genuine combat roles are left to the combat branch.  Armed scouts
    (the first-wave Outrider is classified ``scout``), armed
    freighters/transports and support hulls are still vulnerable: their job
    is exploration, cargo or a HULLFUNC mission, not a fleet engagement.
    """
    if role.role == "scout":
        return True
    if role.terraforms or role.is_alchemy or role.is_refinery:
        return True
    return role.role not in EVAC_COMBAT_ROLES


def _is_evac_order(task) -> bool:
    """True for an evacuation directive (reason ``evac:`` or officer owner)."""
    reason = str(getattr(task, "reason", "") or "").lower()
    owner = str(getattr(task, "owner", "") or "")
    return reason.startswith("evac:") or owner == "emergency"


def _ship_combat_strength(ship: Ship, role: ShipRole | None = None) -> float:
    """Combat strength of one owned ship (hull rating, firepower fallback)."""
    firepower = (
        role.firepower
        if role is not None
        else ship.wbanks + 2 * ship.tube + 3 * ship.bays
    )
    return hull_strength(ship.hull, firepower)


def _local_defense_power(world: World, immediate) -> float:
    """Own combat power inside the immediate-threat area (not the empire).

    Sums the strength of every owned ship that is itself inside the
    immediate band of a contact plus the defensive estimate of every owned
    planet the contacts press.  That is the force that can actually answer
    this threat this turn; ships elsewhere are not part of the engagement.
    """
    total = 0.0
    for entry in world.owned_ships:
        threat, _distance = _nearest_immediate_threat(
            world, entry.ship, immediate
        )
        if threat is not None:
            total += _ship_combat_strength(entry.ship)
    for planet in world.owned_planets:
        point = _known_planet_position(world, planet)
        if point is None:
            continue
        if any(
            threat.position is not None
            and world.map.distance(point, threat.position)
            <= IMMEDIATE_PLANET_THREAT_DISTANCE
            for threat in immediate
        ):
            total += combat_power.threat_power(planet)
    return total


def evac_stays_with_fleet(
    role: ShipRole, strength: float, decision: str
) -> bool:
    """True for a real combat ship the local force can defend with.

    A ``defend`` decision leaves genuine combat roles (escort/cruiser/
    capital/carrier/minelayer) to the combat branch while their own strength
    is meaningful.  Every other ship -- non-combat hulls, scouts and weak
    warships -- is still evacuated, and an ``avoid``/``evac`` decision gives
    the directive to every threatened ship.
    """
    return (
        decision == "defend"
        and role.role in EVAC_COMBAT_ROLES
        and float(strength) > 0
    )


def evac_task_role(role: ShipRole, contract=None) -> str:
    """Task role of an evacuation that stays compatible with the contract."""
    contract_role = str(getattr(contract, "role", "") or "")
    mapped = EVAC_ROLES_BY_CONTRACT.get(contract_role)
    if mapped:
        return mapped
    if role.role in ("freighter", "transport", "scout"):
        return role.role
    if role.terraforms or role.is_alchemy or role.is_refinery:
        return "support"
    return "freighter" if role.cargo >= 200 else "scout"


def _nearest_immediate_threat(
    world: World, ship: Ship, immediate: list[Threat]
) -> tuple[Threat | None, float]:
    """(closest immediate contact, distance) for one ship, or (None, 0).

    The normal ship band is :data:`IMMEDIATE_SHIP_THREAT_DISTANCE`.  It widens
    to the planet band (:data:`IMMEDIATE_PLANET_THREAT_DISTANCE`) when the
    contact presses an owned planet: a ship inside that envelope is in the
    same engagement as the planet and is pulled out too.  This is the same
    80/100 pair the audit uses, not a new threshold.
    """
    origin = (ship.xShip, ship.yShip)
    # A ship orbiting an owned world inherits the planet's wider band.
    at_planet = world.own_planet_at(origin) is not None
    planet_points = [
        point
        for planet in world.owned_planets
        if (point := _known_planet_position(world, planet)) is not None
    ]
    best: tuple[Threat, float] | None = None
    for threat in immediate:
        if threat.position is None:
            continue
        distance = world.map.distance(origin, threat.position)
        limit = (
            IMMEDIATE_PLANET_THREAT_DISTANCE
            if at_planet
            else IMMEDIATE_SHIP_THREAT_DISTANCE
        )
        if any(
            world.map.distance(point, threat.position)
            <= IMMEDIATE_PLANET_THREAT_DISTANCE
            for point in planet_points
        ):
            limit = IMMEDIATE_PLANET_THREAT_DISTANCE
        if distance > limit:
            continue
        if best is None or distance < best[1]:
            best = (threat, distance)
    return best if best is not None else (None, 0.0)


def _evac_destination(
    world: World,
    ship: Ship,
    immediate: list[Threat],
    used: dict[tuple[int, int], int],
    *,
    keep_target: int = 0,
    min_clearance: float = 0.0,
    allow_unreachable: bool = False,
) -> tuple[WorldPlanet, tuple[int, int], int] | None:
    """Safest reachable own planet for one evacuation, or ``None``.

    A planet is safe when every immediate contact is farther away than the
    ship band.  Reachability is the PHost one-way burn (the ship does not
    return): :func:`_travel_warp` with ``one_way=True``.  *min_clearance*
    additionally asks for a destination farther from the contact than the
    ship is now, so a precautionary recall is a real retreat.

    With *allow_unreachable* (the last resort for an immobile threatened
    ship with some fuel left) the safest planet is still returned, with
    warp 0: the caller then issues an honest hold/avoid directive instead of
    pretending the ship can retreat this turn.
    """
    origin = (ship.xShip, ship.yShip)
    floor = max(float(IMMEDIATE_SHIP_THREAT_DISTANCE), float(min_clearance))
    candidates: list[tuple] = []
    for planet in world.owned_planets:
        position = _known_planet_position(world, planet)
        if position is None:
            continue
        clearance = min(
            world.map.distance(position, threat.position)
            for threat in immediate
            if threat.position is not None
        )
        if clearance <= floor:
            continue
        distance = world.map.distance(origin, position)
        if distance <= 1:
            continue
        if used.get(position, 0) >= MAX_SHIPS_PER_WAYPOINT:
            continue
        # A one-way evacuation needs the whole trip paid, not just the
        # first hop: ``_one_way_reach_warp`` prices the full distance.
        warp = _one_way_reach_warp(ship, distance)
        if warp <= 0:
            if not allow_unreachable:
                continue
            # Ranked after every reachable flight; the hold key only breaks
            # ties between the safe planets once nothing can be reached.
            turns = 10**6
        else:
            turns = int(math.ceil(distance / float(max(1, warp * warp))))
        # Hub first (a starbase can refuel and unload), then the fastest
        # flight, then the safest destination, then the nearest, the most
        # populated and finally the id for a deterministic order.
        key = (
            0 if planet.has_base else 1,
            turns,
            0 if planet.id == keep_target else 1,
            -clearance,
            distance,
            -planet.colonists,
            planet.id,
        )
        candidates.append((key, planet, position, warp))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    _key, planet, position, warp = candidates[0]
    return planet, position, warp


def emergency_evac_tasks(
    world: World,
    roles,
    threats,
    tasks=(),
    *,
    contracts=None,
) -> list[ShipTask]:
    """Evacuate vulnerable ships away from an immediate armed threat.

    The officer directive of ``ATTENTION.md`` §8-9: when an armed hostile
    contact is within :data:`IMMEDIATE_SHIP_THREAT_DISTANCE` of a ship, the
    local force is compared with the contact's combat power
    (:func:`vgap_bot.combat_power.evac_decision`).  A ``defend`` decision
    leaves genuine combat hulls to the combat branch; vulnerable ships --
    including armed scouts and weak warships -- are sent to a safe own
    planet instead of their ordinary job when the ratio is not clearly ours.
    Ships already out of the band are untouched, and the destination must be
    more than the ship band away from every immediate contact and reachable
    with the fuel on board (one-way PHost burn).

    When the contact presses an owned world and no ship is inside the band,
    the nearest mobile vulnerable ship is recalled as a precaution to a
    world farther from the contact than it is now; the reason says so
    explicitly instead of pretending the ship was in danger.

    This is per-turn detection only: when the contact is gone the next turn
    no evacuation is planned and the ordinary role resumes.  The full
    Officer/Sergeant/Release lifecycle (a persisted directive, explicit
    release, cluster attachment) is a later stage.
    """
    if world is None:
        return []
    immediate = immediate_threats(threats)
    if not immediate:
        return []
    roles_by_id = {role.ship_id: role for role in roles}
    contracts_by_id: dict[int, object] = {}
    raw_contracts = getattr(contracts, "ships", None)
    if raw_contracts is None and isinstance(contracts, dict):
        raw_contracts = contracts
    for ship_id, contract in (raw_contracts or {}).items():
        try:
            contracts_by_id[int(ship_id)] = contract
        except (TypeError, ValueError):
            continue
    previous = {
        task.ship_id: task for task in tasks if _is_evac_order(task)
    }
    # An armed scout that already answers a visible enemy with mission 8 and
    # a primary enemy keeps that intercept: the user rule wants the fight,
    # not a retreat, and an evacuation order would overwrite it.
    intercept_ids = {
        task.ship_id
        for task in tasks
        if getattr(task, "mission", 0) == MISSION_INTERCEPT
        and getattr(task, "enemy", 0) > 0
        and getattr(task, "target_id", 0) > 0
    }

    # Force evaluation instead of the binary "warship" skip: how much power
    # the contacts bring against what we have inside the same band.
    enemy_strength = sum(threat_strength(threat) for threat in immediate)
    friendly_power = _local_defense_power(world, immediate)
    force_decision = combat_power.evac_decision(
        friendly_power, enemy_strength
    )

    threatened: list[tuple[WorldShip, ShipRole, Threat, float]] = []
    for entry in sorted(world.owned_ships, key=lambda item: item.ship.ID):
        ship = entry.ship
        if ship.ID in intercept_ids:
            continue
        role = roles_by_id.get(ship.ID) or classify_ship(ship)
        threat, distance = _nearest_immediate_threat(world, ship, immediate)
        if threat is None:
            continue
        if evac_stays_with_fleet(
            role, _ship_combat_strength(ship, role), force_decision
        ):
            continue
        threatened.append((entry, role, threat, distance))

    planet_points = [
        (planet.id, point)
        for planet in world.owned_planets
        if (point := _known_planet_position(world, planet)) is not None
    ]
    moving = {entry.ship.ID for entry, _role, _threat, _distance in threatened}
    used: dict[tuple[int, int], int] = {}
    for task in tasks:
        if task.ship_id in moving or task.waypoint is None or task.speed <= 0:
            continue
        point = tuple(task.waypoint)
        used[point] = used.get(point, 0) + 1

    # Choose one destination per ship first and reserve it, so several ships
    # never overfill one waypoint and a ship that cannot move does not count
    # as an answer.
    chosen: list[tuple[WorldShip, ShipRole, Threat, float]] = []
    fixed: dict[int, tuple[WorldPlanet, tuple[int, int], int]] = {}
    # A dry armed ship in the immediate band cannot retreat, but it can
    # still be the one that answers the contact: mission 8 with the primary
    # enemy is the user-required answer, not a silent idle hold.
    stand_holds: list[tuple[WorldShip, ShipRole, Threat, float]] = []
    for entry, role, threat, distance in threatened:
        old = previous.get(entry.ship.ID)
        keep_target = old.target_id if old is not None else 0
        destination = _evac_destination(
            world,
            entry.ship,
            immediate,
            used,
            keep_target=keep_target,
        )
        if destination is None and entry.ship.eleN >= 1:
            # No payable retreat.  With at least one kt of fuel a hold/avoid
            # directive is still the honest evac answer: it keeps the target
            # own world for the next turn instead of silently doing nothing.
            destination = _evac_destination(
                world,
                entry.ship,
                immediate,
                used,
                keep_target=keep_target,
                allow_unreachable=True,
            )
        if destination is None:
            if (
                entry.ship.eleN < 1
                and role.firepower > 0
                and threat.position is not None
                and distance <= IMMEDIATE_SHIP_THREAT_DISTANCE
            ):
                stand_holds.append((entry, role, threat, distance))
            continue
        chosen.append((entry, role, threat, distance))
        fixed[entry.ship.ID] = destination
        if destination[2] > 0:
            used[destination[1]] = used.get(destination[1], 0) + 1

    # Precautionary recall: the contact presses an owned world but no ship can
    # answer from inside the band (nothing there, or every hull is dry).
    # Staying silent would leave the emergency directive unanswered; recall
    # the nearest mobile vulnerable ship to a world farther from the contact
    # than the ship is now.
    precaution_planet: dict[int, int] = {}
    if not chosen:
        pressed = any(
            threat.position is not None
            and any(
                world.map.distance(point, threat.position)
                <= IMMEDIATE_PLANET_THREAT_DISTANCE
                for _planet_id, point in planet_points
            )
            for threat in immediate
        )
        if pressed:
            recalls: list[tuple[float, int, WorldShip, ShipRole, Threat]] = []
            for entry in sorted(
                world.owned_ships, key=lambda item: item.ship.ID
            ):
                ship = entry.ship
                if ship.ID in intercept_ids:
                    continue
                role = roles_by_id.get(ship.ID) or classify_ship(ship)
                if not evac_vulnerable(role) or ship.eleN < 1:
                    continue
                nearest: tuple[Threat, float] | None = None
                for threat in immediate:
                    if threat.position is None:
                        continue
                    distance = world.map.distance(
                        (ship.xShip, ship.yShip), threat.position
                    )
                    if nearest is None or distance < nearest[1]:
                        nearest = (threat, distance)
                if nearest is None:
                    continue
                recalls.append(
                    (nearest[1], ship.ID, entry, role, nearest[0])
                )
            recalls.sort(key=lambda item: (item[0], item[1]))
            for distance, _ship_id, entry, role, threat in recalls:
                # The candidate's own current order will be replaced, so it
                # must not reserve a waypoint slot during the probe.
                probe_used = dict(used)
                own = next(
                    (
                        tuple(task.waypoint)
                        for task in tasks
                        if task.ship_id == entry.ship.ID
                        and task.waypoint is not None
                        and task.speed > 0
                    ),
                    None,
                )
                if own is not None:
                    probe_used[own] = max(0, probe_used.get(own, 0) - 1)
                destination = _evac_destination(
                    world,
                    entry.ship,
                    immediate,
                    probe_used,
                    min_clearance=distance,
                )
                if destination is None:
                    continue
                chosen.append((entry, role, threat, distance))
                fixed[entry.ship.ID] = destination
                for planet_id, point in planet_points:
                    if (
                        threat.position is not None
                        and world.map.distance(point, threat.position)
                        <= IMMEDIATE_PLANET_THREAT_DISTANCE
                    ):
                        precaution_planet[entry.ship.ID] = planet_id
                        break
                break
    threatened = chosen
    if not threatened and not stand_holds:
        return []

    result: list[ShipTask] = []
    for entry, role, threat, distance in threatened:
        ship = entry.ship
        planet, position, warp = fixed[ship.ID]
        contract = contracts_by_id.get(ship.ID)
        task_role = evac_task_role(role, contract)
        hull = HULLS.get(threat.hull)
        hull_name = hull.name if hull is not None else f"hull {threat.hull}"
        clearance = min(
            world.map.distance(position, item.position)
            for item in immediate
            if item.position is not None
        )
        here = world.own_planet_at((ship.xShip, ship.yShip))
        where = f" at own planet #{here.id}" if here is not None else ""
        contact = (
            f"contact #{threat.target_id} ({threat.race_name} {hull_name}, "
            f"firepower {threat.firepower}) at "
            f"({threat.position[0]},{threat.position[1]})"
        )
        if warp > 0:
            destination_text = (
                f"own {'hub' if planet.has_base else 'planet'} #{planet.id} "
                f"at ({position[0]},{position[1]}), {clearance:.1f} ly from "
                f"the contact (> {IMMEDIATE_SHIP_THREAT_DISTANCE} is safe); "
                f"one-way warp {warp} is payable with {max(0, ship.eleN)} kt"
            )
            waypoint = position
            action = "retreat to"
        else:
            destination_text = (
                f"own {'hub' if planet.has_base else 'planet'} #{planet.id} "
                f"at ({position[0]},{position[1]}), {clearance:.1f} ly from "
                f"the contact; no payable retreat this turn with "
                f"{max(0, ship.eleN)} kt: hold and avoid the contact"
            )
            waypoint = None
            action = "hold/avoid toward"
        pressed_planet = precaution_planet.get(ship.ID)
        if pressed_planet is not None:
            reason = (
                f"evac: {contact} presses own planet #{pressed_planet}; no "
                f"vulnerable ship is inside the "
                f"{IMMEDIATE_SHIP_THREAT_DISTANCE}/"
                f"{IMMEDIATE_PLANET_THREAT_DISTANCE} band, the nearest mobile "
                f"ship #{ship.ID}{where} is {distance:.1f} ly away; "
                f"precautionary recall to {destination_text}"
            )
        else:
            reason = (
                f"evac: {contact}, {distance:.1f} ly from ship "
                f"#{ship.ID}{where}; {action} {destination_text}"
            )
        result.append(
            ShipTask(
                ship_id=ship.ID,
                role=task_role,
                mission=MISSION_EXPLORE,
                waypoint=waypoint,
                target_id=planet.id,
                enemy=0,
                speed=warp,
                reason=reason,
                assigned_role=task_role,
                fuel=max(0, ship.eleN),
                owner="emergency",
                rule_refs=("expert:emergency-evac", "mech:threat-evidence"),
            )
        )
    for entry, role, threat, distance in stand_holds:
        ship = entry.ship
        contract = contracts_by_id.get(ship.ID)
        task_role = evac_task_role(role, contract)
        hull = HULLS.get(threat.hull)
        hull_name = hull.name if hull is not None else f"hull {threat.hull}"
        result.append(
            ShipTask(
                ship_id=ship.ID,
                role=task_role,
                mission=MISSION_INTERCEPT,
                waypoint=None,
                target_id=threat.target_id,
                enemy=threat.owner,
                target_owner=threat.owner,
                speed=0,
                reason=(
                    f"intercept: emergency hold against contact "
                    f"#{threat.target_id} ({threat.race_name} {hull_name}, "
                    f"firepower {threat.firepower}) at "
                    f"({threat.position[0]},{threat.position[1]}), "
                    f"{distance:.1f} ly from ship #{ship.ID}; no fuel for a "
                    f"retreat with {max(0, ship.eleN)} kt: hold orbit with "
                    f"primary enemy {threat.owner}"
                ),
                assigned_role=task_role,
                fuel=max(0, ship.eleN),
                rule_refs=(
                    "expert:emergency-evac",
                    "heuristic:scout-intercept",
                    "mech:threat-evidence",
                ),
            )
        )
    return result


def plan_military(
    world: World,
    economy: EconomyPlan | None = None,
    settings: MilitarySettings | None = None,
    alchemy: AlchemyGoal | None = None,
    *,
    profile: hull_roles.HullProfile | None = None,
    expansion_settings: "expansion_rules.ExpansionSettings | None" = None,
) -> MilitaryPlan:
    """Build the complete military plan for *world*.

    The hull-role profile is loaded once here (cached by ship-list
    fingerprint, so later turns read the JSON cache) and handed to the
    expansion planner, the build planner and the tanker queue.  A game
    without a ship list keeps the built-in behaviour: the profile is
    simply ``None``.

    ``expansion_settings`` are the caller's expansion knobs.  The two early
    phase fields (``early_phase``/``merlin``) are always derived from the
    world (first wave -> legacy, pre-Merlin -> phase 2, after Merlin ->
    phase 3); every other field is preserved.
    """
    settings = settings or MilitarySettings()
    if not settings.enabled:
        return MilitaryPlan()
    intent_mode = _intent_mode(settings)
    if profile is None:
        profile = hull_roles.try_load_profile(world)

    # FIX-03: the arena knows the team composition (``--allies``).  Merge it
    # into the world so every helper below -- assess_threats, combat_target,
    # allocator, primary enemy book -- agrees on who is friendly.  Our own
    # seat is friendly anyway and race 0 is never a teammate.
    allies = frozenset(
        race
        for race in (world.allies | settings.allies)
        if 1 <= race <= len(RACE_NAMES) and race != world.player
    )
    world.allies = allies

    # FIX-01: the per-ship fuel wait counters live in a small race state
    # file; the queue of ships already waiting on a planet caps how many
    # more the planner sends there.
    fuel_book = FuelWaitBook.load(fuel_state_path(world, settings))
    fuel_queue = fuel_book.queue()
    enemy_book = PrimaryEnemyBook.load(
        primary_enemy_state_path(world, settings)
    )
    # FIX-09: the last role per ship lives in its own race state file; the
    # allocator holds a role while its target is valid instead of churning.
    role_book = RoleHistoryBook.load(role_state_path(world, settings))
    # FIX-10: the last scout target per ship and the scanned planets live in
    # their own race state file; the idle pass holds a target while valid.
    scout_book = ScoutBook.load(scout_state_path(world, settings))
    # FIX-13: the last waypoints per ship and the A-B-A bans live in their
    # own race state file; the final arbitration uses them across turns.
    waypoint_book = WaypointHistoryBook.load(
        waypoint_state_path(world, settings)
    )
    # The parking rotation timeout: the same fallback task must not run
    # forever (garrison, sensor sweep, support reserve).
    parking_book = ParkingBook.load(parking_state_path(world, settings))
    # L1 contracts: one fixed role/goal per ship, kept across turns.  The
    # book is loaded before the fleet is classified so every planner below
    # (scout fallback, expansion, idle, tanker, campaigns) works with the
    # same roles and only sees tasks its contract allows.
    contract_book = ship_contracts.ContractBook.load(
        contract_state_path(world, settings)
    )
    contract_phase = ship_contracts.active_phase(world)
    ship_contracts.ensure_contracts(world, contract_book, contract_phase)
    # Recon lifecycle: this explicit, logged transition is the only legal
    # way to change a contract role -- a contract is immutable otherwise.
    # Once the first wave has found every planet (phase left ``recon``) the
    # first-wave scouts do NOT fall back to ``other``: they move to the
    # permanent ``scout`` role (owner recon, scout mission cycle) and stay
    # protected from foreign roles.  The contract's phase follows the
    # empire's current phase so it is no longer pinned to ``recon``.
    if contract_phase != ship_contracts.PHASE_RECON:
        for ship_id, contract in list(contract_book.ships.items()):
            if contract.role != ship_contracts.ROLE_FIRST_WAVE_SCOUT:
                continue
            ship_contracts.transition_contract(
                contract_book,
                ship_id,
                ship_contracts.ROLE_SCOUT,
                turn=world.turn,
                reason="recon complete: scout keeps recon/colonisation cycle",
                rule_ref="L1:recon-complete",
                phase=contract_phase,
            )
        # A contract role must match the hull that carries it.  A freighter
        # that served as a first-wave scout in recon cannot stay locked as a
        # "scout" for the whole logistics game: once the phase is over, the
        # scout stage is complete and the ship returns to the reserve role
        # through the same explicit, logged transition.  Real scout hulls
        # keep their contract (the persistent recon cycle).
        for ship_id, contract in list(contract_book.ships.items()):
            if contract.role != ship_contracts.ROLE_SCOUT:
                continue
            entry = world.ships.get(ship_id)
            if entry is None:
                continue
            if classify_hull(entry.hull) == "scout":
                continue
            ship_contracts.transition_contract(
                contract_book,
                ship_id,
                ship_contracts.ROLE_OTHER,
                turn=world.turn,
                reason=(
                    f"scout stage complete: hull {entry.hull} is not a "
                    "scout, the ship returns to the reserve role"
                ),
                rule_ref="L1:hull-not-scout",
                phase=contract_phase,
            )
    # C0+A1: the per-ship intent ledger.  It is loaded next to the books and
    # bootstrapped from them on the first run; ``off`` keeps the old planner
    # byte-identical (no ledger is built at all).
    ledger: TaskLedger | None = None
    if intent_mode != "off":
        ledger = TaskLedger.load(
            intent_state_path(world, settings),
            race=world.player,
        )
        # check_game (not load) so a reset for another game/turn does not
        # bootstrap stale books from the old game back in.
        was_reset = ledger.check_game(
            game_key_for(world, world.player), world.turn
        )
        ledger.mode = intent_mode
        ledger.hold_grace = max(0, int(settings.intent_hold_grace))
        ledger.pair_grace = max(0, int(settings.intent_pair_grace))
        if not was_reset and not ledger.ships:
            ledger.bootstrap_from_books(
                world.turn,
                world.player,
                {
                    "roles": role_book,
                    "parking": parking_book,
                    "waypoints": waypoint_book,
                    "fuel": fuel_book,
                    "scouts": scout_book,
                },
            )

    roles = classify_fleet(ship.ship for ship in world.owned_ships)
    threats = assess_threats(world)
    balance = assess_balance(world, roles, threats)
    enemy_race = 0
    if threats:
        races = [threat.race for threat in threats if threat.race]
        if races:
            enemy_race = max(set(races), key=races.count)
    enemy_roles = {
        classify_hull(threat.hull) for threat in threats if threat.hull
    }
    if any(is_cloaker(threat.hull) for threat in threats if threat.hull):
        enemy_roles.add("cloaker")
    composition = counter_composition(enemy_race, enemy_roles, balance.stance)
    if settings.role_bias:
        for role, count in settings.role_bias.items():
            composition.wanted[role] = min(
                4, composition.wanted.get(role, 0) + count
            )
        composition.reasons.append(
            "strategy fleet roles: "
            + ", ".join(
                f"{role}+{count}"
                for role, count in sorted(settings.role_bias.items())
            )
        )
    if settings.doctrine:
        composition.reasons.append(
            f"strategy doctrine: {settings.doctrine}"
        )
    # Expansion (expert E7): full sector coverage for the scouts, the ranked
    # target list and the next freighter run.  It is planned before the
    # campaigns so the generic "explore the nearest planet" campaign can be
    # switched off when the sector plan already covers the map.
    # FIX-106: assess first, allocate roles, and only then let expansion
    # and the campaigns spend ships.  The preliminary pass (before the
    # expansion plan exists) reserves support/combat hulls from cargo duty
    # and picks the coverage scouts; the final pass below re-allocates
    # with the real expansion missions/routes known.
    support_ids = {role.ship_id for role in roles if _is_support_role(role)}
    preliminary = assess_situation(
        world, roles, threats, balance, economy=economy
    )
    preliminary_assignments = allocate_roles(
        world,
        roles,
        threats,
        balance,
        preliminary,
        economy=economy,
        composition=composition,
        fuel_queue=fuel_queue,
        contracts=contract_book,
    )
    roles_by_id = {role.ship_id: role for role in roles}
    scout_roles = [
        roles_by_id[ship_id]
        for ship_id, assignment in preliminary_assignments.items()
        if assignment.role == "scout" and ship_id in roles_by_id
    ]
    if not scout_roles:
        # Only a real scout (or a first-wave hull candidate) falls back to
        # coverage: an empty freighter/transport is not a scout (L1).
        scout_roles = [
            role
            for role in roles
            if (
                role.role == "scout"
                or _first_wave_hull(world.ships[role.ship_id].ship)
            )
            and role.ship_id not in support_ids
            and not world.ships[role.ship_id].has_cargo
        ]
    # Dry (or hissing) scout hulls sitting on a fuelled home planet can
    # still scout: the route task loads their fuel in orbit this turn, or
    # the idle pass refuels them and the route flies next turn.  Without
    # them the coverage plan was empty on turn 1 -- every starting ship is
    # dry, the allocator called them all "refuel", and the freighter
    # fallback above misses hulls classified "scout" (starting freighters
    # carry one beam) (FIX-107, seed 201).
    scout_id_set = {role.ship_id for role in scout_roles}
    for role in roles:
        if role.ship_id in scout_id_set or role.ship_id in support_ids:
            continue
        entry = world.ships[role.ship_id]
        # A transport-class hull or an empty freighter is not a scout: only
        # a real scout role or a first-wave hull candidate may join.
        if role.role != "scout" and not _first_wave_hull(entry.ship):
            continue
        assignment = preliminary_assignments.get(role.ship_id)
        if assignment is None or assignment.role not in ("refuel", "hisser"):
            continue
        if entry.has_cargo:
            continue
        here = world.own_planet_at(entry.position)
        if here is not None and world.planet_has_fuel(here):
            scout_roles.append(role)
            scout_id_set.add(role.ship_id)
    # L1 contracts: a freighter/terraformer/alchemy ship never flies as a
    # coverage scout, whatever the fallback above decided.
    blocked_scout_ids = {
        ship_id
        for ship_id, contract in contract_book.ships.items()
        if contract.role
        in (
            ship_contracts.ROLE_FREIGHTER,
            ship_contracts.ROLE_TERRAFORMER,
            ship_contracts.ROLE_ALCHEMY,
        )
    }
    if blocked_scout_ids:
        scout_roles = [
            role
            for role in scout_roles
            if role.ship_id not in blocked_scout_ids
        ]
    # An empty freighter/transport is a logistics hull, not a scout: sector
    # coverage must never hand it an explore route
    # (C_NO_EMPTY_FREIGHTER_SCOUT).  A loaded hull stays eligible.
    scout_roles = [
        role
        for role in scout_roles
        if not _empty_logistics_ship(world, role.ship_id)
    ]
    scout_roles.sort(
        key=lambda role: (
            -world.ships[role.ship_id].ship.eleN,
            role.cargo,
            role.ship_id,
        )
    )
    scout_ids = [role.ship_id for role in scout_roles]
    # First wave (early strategy): the tiny scout-colonizers fly their own
    # drop-one/beam-fuel cycle, so coverage and cargo leave them alone.
    first_wave_ids = _first_wave_ship_ids(world)
    scout_ids = [
        ship_id for ship_id in scout_ids if ship_id not in first_wave_ids
    ]
    hisss_keep: set[int] = set()
    if own_race(world) == 2:
        # The Lizards' Hissssss is their main economic boost (E3).  Keep one
        # combat ship out of every expansion task so it can run it; a ship
        # with fuel can do it right away instead of loading first.
        candidates = sorted(
            hisss_candidates(world, roles),
            key=lambda ship_id: (
                0
                if world.ships[ship_id].ship.mission == MISSION_SPECIAL
                else 1,
                -world.ships[ship_id].ship.eleN,
                ship_id,
            ),
        )
        if candidates:
            hisss_keep.add(candidates[0])
            scout_ids = [
                ship_id for ship_id in scout_ids if ship_id not in hisss_keep
            ]
    # Reserved from cargo duty by the allocator.  Refuel is deliberately
    # absent: a dry freighter at home can still be planned by expansion,
    # which loads its fuel in orbit the same turn.  Hisser is absent too
    # (the single ``hisss_keep`` ship stays reserved above): preliminary
    # hisser assignments covered *every* Lizard ship at the home planet,
    # freighters included, so no ship could ever be loaded for a colony
    # run (FIX-107, seed 201 race 2); the final allocator now yields to a
    # concrete cargo mission instead.  Combat roles (defender/escort/…)
    # are absent for the same reason: the preliminary pass knows no
    # cargo mission yet, so it labelled nearly every warship at home --
    # the only hulls with cargo space there (seed 201 race 4) -- and
    # ``plan_cargo`` was left with no ship to load at all.  The final
    # allocator re-decides with the mission known (a severe local threat
    # still beats the cargo run at its step 4, and ``expansion_blocked``
    # remains as the safety net).
    # A hull under a scout contract must not be pulled into a cargo run by
    # expansion: the contract allows scout work only, and the allocator may
    # still label the loaded hull "logistics".  Coverage scouts keep their
    # route (scout_ids); every other contracted scout is reserved from cargo.
    scout_contract_ids = {
        ship_id
        for ship_id, contract in contract_book.ships.items()
        if contract.role
        in (
            ship_contracts.ROLE_FIRST_WAVE_SCOUT,
            ship_contracts.ROLE_SCOUT,
        )
        and ship_id in world.ships
    }
    expansion_reserved = set(support_ids) | set(hisss_keep) | set(
        first_wave_ids
    ) | (scout_contract_ids - set(scout_ids)) | {
        ship_id
        for ship_id, assignment in preliminary_assignments.items()
        if assignment.role == "support"
    }
    early_phase, merlin = expansion_early_phase(world)
    expansion_settings = replace(
        expansion_settings or expansion_rules.ExpansionSettings(),
        early_phase=early_phase,
        merlin=merlin,
    )
    expansion = expansion_rules.plan_expansion(
        world,
        economy,
        settings=expansion_settings,
        scouts=scout_ids,
        hull_cargo=lambda hull: HULLS[hull].cargo if hull in HULLS else 0,
        reserved=sorted(expansion_reserved),
        profile=profile,
    )
    situation = assess_situation(
        world, roles, threats, balance, expansion=expansion, economy=economy
    )
    assignments = allocate_roles(
        world,
        roles,
        threats,
        balance,
        situation,
        expansion=expansion,
        economy=economy,
        composition=composition,
        fuel_queue=fuel_queue,
        role_book=role_book,
        role_hold_turns=settings.role_hold_turns,
        role_flip_limit=settings.role_flip_limit,
        contracts=contract_book,
    )
    if ledger is not None:
        ledger.begin_turn(world, assignments, turn=world.turn)
    campaigns = plan_campaigns(
        world,
        threats,
        balance,
        composition,
        doctrine=settings.doctrine,
        explore=not expansion.routes,
    )

    hisss_ids = hisss_candidates(world, roles)
    tasks = assign_tasks(
        world,
        campaigns,
        roles,
        max_tasks=settings.max_tasks,
        reserved=set(hisss_ids) | set(first_wave_ids),
        assignments=assignments,
        fuel_queue=fuel_queue,
        contracts=contract_book,
    )
    if economy is not None:
        # A freighter that reached a wave-2 colony must unload there even
        # when the RST waypoint was cleared on arrival.
        colony_unload = {route.planet_id for route in expansion.logistics}
        colony_unload |= {
            mission.target_planet_id
            for mission in expansion.missions
            if mission.develop
        }
        tasks.extend(
            colony_tasks(
                world,
                economy,
                max_tasks=settings.max_tasks,
                assignments=assignments,
                reserved=first_wave_ids,
                unload_planets=colony_unload,
            )
        )
    # The first wave loads a whole hold, drops one colonist per planet,
    # beams fuel and moves on in the same turn (early strategy, wave 1).
    # Its arriving tasks carry an unload, which the idle pass treats as
    # deliberate and never replaces.
    wave_tasks = first_wave_tasks(
        world,
        scout_book=scout_book,
        ship_ids=first_wave_ids,
        threats=threats,
    )
    if wave_tasks:
        tasks.extend(wave_tasks)
    # Lizard Hissssss (E3) before the idle pass, but not for the ships the
    # expansion planner is actively moving: exploration is a mission too.
    expansion_ships = (
        {route.ship_id for route in expansion.routes}
        | {mission.ship_id for mission in expansion.missions}
        | {recall.ship_id for recall in expansion.recalls}
    )
    hisss = hisss_tasks(
        world,
        roles,
        tasks,
        exempt=expansion_ships,
        assignments=assignments,
        limit=(
            economy.max_planetary_income
            if economy is not None
            else world_income_limit(world)
        ),
    )
    if hisss:
        hisss_ship_ids = {task.ship_id for task in hisss}
        tasks = [
            task for task in tasks if task.ship_id not in hisss_ship_ids
        ]
        tasks.extend(hisss)

    # Last pass: nothing may idle with fuel while it could defend, scout,
    # haul cargo or refuel (expert rule: every ship gets a useful task).
    idle = idle_tasks(
        world, economy, tasks, threats,
        assignments=assignments, situation=situation,
        paired_loads={
            task.load_planet
            for task in tasks
            if task.load_planet
            and PLANET_CARGO_N in (getattr(task, "planet_load", None) or {})
        },
        fuel_queue=fuel_queue,
        scout_book=scout_book,
        parking_book=parking_book,
        contracts=contract_book,
    )
    if idle:
        idle_ids = {task.ship_id for task in idle}
        tasks = [task for task in tasks if task.ship_id not in idle_ids]
        tasks.extend(idle)

    build_limit = settings.max_builds
    if settings.build_all_bases and build_limit > 0:
        build_limit = max(build_limit, len(world.owned_bases))

    # P4: no speculative tech.  Economy leaves ``BasePlan.tech`` empty;
    # upgrades are added here only when the same turn actually orders a
    # build that needs them.  Discover the hull/role each base wants with
    # all tech available, charge the *full* set of required levels once per
    # (base, code), then re-plan against the after-tech budget.  The final
    # pass trims any level the ordered build does not actually use and
    # refunds it, so a build that cannot be paid leaves no tech order at
    # all (PHost buys tech before parts, so no credits materialize).
    tech_upgrades: dict[int, dict[int, int]] = {}
    if economy is not None:
        for base_plan in economy.bases:
            if base_plan.tech:
                tech_upgrades[base_plan.base_id] = dict(base_plan.tech)

    def make_builds():
        return (
            plan_builds(
                world,
                economy,
                composition,
                max_builds=build_limit,
                freighter_need=expansion.freighter,
                tech_upgrades=tech_upgrades,
                alchemy=alchemy,
                expansion_short=(
                    len(expansion.routes) < len(expansion.targets)
                ),
                first_wave_need=first_wave_need(world),
                profile=profile,
                preferred_warship=settings.preferred_warship,
            )
            if settings.build_ships
            else []
        )

    builds = make_builds()
    atomic: dict[tuple[int, int], int] = {}
    if economy is not None and settings.build_ships and build_limit > 0:
        planet_by_base = {
            base.baseID: planet
            for planet in world.owned_planets
            if (base := world.base_at(planet.id)) is not None
        }

        # Pass 1: what would each base build if every tech were legal?
        # This fixes the hull/engine/beam role without a tech gate; the
        # affordability check below prices the *whole* turn (tech + build).
        real_upgrades = tech_upgrades
        tech_upgrades = {
            base_id: {
                0x29: _ATOMIC_FULL_TECH,
                0x2A: _ATOMIC_FULL_TECH,
                0x2B: _ATOMIC_FULL_TECH,
                0x36: _ATOMIC_FULL_TECH,
            }
            for base_id in planet_by_base
        }
        candidates = make_builds()
        tech_upgrades = real_upgrades

        wanted: dict[tuple[int, int], int] = {}
        for build in candidates:
            base = world.base_at(build.base_id)
            for code, target in _build_tech_targets(build, base).items():
                key = (build.base_id, code)
                if target > wanted.get(key, 0):
                    wanted[key] = target

        # Charge each (base, code) once with the aggregated max target.
        for (base_id, code), target in sorted(wanted.items()):
            planet = planet_by_base.get(base_id)
            if planet is None:
                continue
            if _apply_atomic_tech(world, economy, planet, code, target) is None:
                continue
            tech_upgrades.setdefault(base_id, {})[code] = target
            atomic[(base_id, code)] = target

        # Pass 2 + trim: re-plan with the effective tech, then keep only
        # the levels an actually ordered build uses.  Lowering a level can
        # make a part illegal and force a cheaper build, so converge.
        if atomic:
            for _ in range(4):
                builds = make_builds()
                final: dict[tuple[int, int], int] = {}
                for build in builds:
                    base = world.base_at(build.base_id)
                    for code, target in _build_tech_targets(build, base).items():
                        key = (build.base_id, code)
                        if target > final.get(key, 0):
                            final[key] = target
                changed = False
                for key, target in list(atomic.items()):
                    need = final.get(key, 0)
                    if need >= target:
                        continue
                    base_id, code = key
                    planet = planet_by_base.get(base_id)
                    if planet is None:
                        continue
                    if _apply_atomic_tech(
                        world, economy, planet, code, need
                    ) is None:
                        continue
                    if need <= int(
                        getattr(world.base_at(planet.id), _ATOMIC_TECH_ATTR[code], 1)
                        or 1
                    ):
                        tech_upgrades.get(base_id, {}).pop(code, None)
                        if not tech_upgrades.get(base_id):
                            tech_upgrades.pop(base_id, None)
                    else:
                        tech_upgrades[base_id][code] = need
                    atomic[key] = need
                    changed = True
                if not changed:
                    break

    # Explain the atomic tech of every ordered build: which levels the hull/
    # engine/beam really require (_build_tech_targets), which were bought this
    # turn, their cost, that the base paid them, and why the other tech kinds
    # were not bought.  Everything is computed from the final build, the base
    # tech and the remaining budget -- never a constant phrase.
    for build in builds:
        base = world.base_at(build.base_id)
        if base is None or not build.order_hull:
            continue
        base_plan = (
            next(
                (b for b in economy.bases if b.base_id == base.baseID),
                None,
            )
            if economy is not None
            else None
        )
        ordered = dict(
            (base_plan.tech if base_plan is not None else {})
            or (tech_upgrades.get(build.base_id, {}) if tech_upgrades else {})
        )
        required = _build_tech_targets(build, base)
        details: dict = {
            "required": {},
            "ordered": {},
            "why_not_bought": {},
        }
        tech_cost = 0
        paid = True
        for code, target in sorted(required.items()):
            native = int(getattr(base, _ATOMIC_TECH_ATTR[code], 1) or 1)
            level = ordered.get(code)
            details["required"][f"{code:#04x}"] = target
            if level:
                details["ordered"][f"{code:#04x}"] = level
                tech_cost += _tech_cost(native, level)
            else:
                blocked = (
                    base_plan.tech_blocked.get(code)
                    if base_plan is not None
                    else None
                ) or {}
                paid = False
                details["why_not_bought"][f"{code:#04x}"] = (
                    blocked.get("reason")
                    or f"required level {target} was not payable together "
                    "with the build"
                )
        for code, attr in _ATOMIC_TECH_ATTR.items():
            if code in required:
                continue
            native = int(getattr(base, attr, 1) or 1)
            if code == 0x29:
                part = ENGINES.get(build.engine)
                what = f"engine {build.engine}"
                kind = "engine"
            elif code == 0x2A:
                part = HULLS.get(build.hull)
                what = f"hull {build.hull}"
                kind = "hull"
            elif code == 0x2B:
                part = BEAMS.get(build.beam)
                what = f"beam {build.beam}"
                kind = "weapon"
            else:
                part = TORPS.get(build.torp)
                what = f"torpedo {build.torp}"
                kind = "torpedo"
            if part is None:
                why = f"the ordered build has no {kind} part"
            elif part.tech <= native:
                why = (
                    f"{what} tech {part.tech} <= base {kind}tech {native}"
                )
            else:
                blocked = (
                    base_plan.tech_blocked.get(code)
                    if base_plan is not None
                    else None
                ) or {}
                why = blocked.get("reason") or (
                    f"{what} needs tech {part.tech} but the order was not "
                    "placed"
                )
            details["why_not_bought"][f"{code:#04x}"] = why
        details["tech_cost"] = tech_cost
        details["build_cost"] = {
            "credits": build.cost.credits,
            "tritanium": build.cost.tritanium,
            "duranium": build.cost.duranium,
            "molybdenum": build.cost.molybdenum,
        }
        details["total_cost"] = tech_cost + build.cost.credits
        details["paid"] = bool(paid)
        build.inputs["tech"] = details
        if required:
            build.constraints.append("C_ATOMIC_TECH")

    # Expansion cargo runs are planned last: the planet cargo values they
    # pair with the ship loads must reflect the final economy plan (upgrade
    # refunds) and the hull builds paid in this same turn.
    expansion_ship_tasks = expansion_tasks(
        world, expansion, economy, builds, reserved=hisss_keep,
        assignments=assignments, contracts=contract_book,
    )
    if expansion_ship_tasks:
        expansion_ids = {task.ship_id for task in expansion_ship_tasks}
        tasks = [
            task for task in tasks if task.ship_id not in expansion_ids
        ]
        tasks.extend(expansion_ship_tasks)

    # L1 contracts: drop a task the ship's contract forbids *before*
    # arbitration, so a foreign task with a higher rank cannot take the ship
    # away from its owner planner.  The violations are kept for the plan.
    tasks, contract_violations = ship_contracts.filter_tasks_by_contracts(
        world, tasks, assignments, contract_book, contract_phase
    )
    # FIX-BATCH-2: one task per ship, split a one-vector fleet into roles and
    # never stack more than MAX_SHIPS_PER_WAYPOINT ships on one point.
    tasks = _dedupe_tasks(tasks, ledger=ledger)
    # I6 hooks: the rotation/handoff passes name their event so the ledger
    # can demand a changed target or a deadline instead of a silent re-arm.
    intent_events: dict[int, str] = {}
    # A fallback task (garrison, sensor sweep, support reserve) has a
    # timeout: after PARKED_TURN_LIMIT turns the ship is rotated to a real
    # job or to an honest conservation order.
    tasks = rotate_parked_tasks(
        world,
        tasks,
        parking_book,
        turn=world.turn,
        threats=threats,
        role_book=role_book,
        ledger=ledger,
        intent_events=intent_events,
        contracts=contract_book,
    )
    tasks = diversify_fleet(
        world, tasks, threats=threats, contracts=contract_book
    )
    tasks = cap_waypoint_groups(world, tasks, threats=threats)
    tasks = escalate_fuel_waits(
        world,
        tasks,
        fuel_book,
        limit=settings.fuel_wait_limit,
        queue=fuel_queue,
        contracts=contract_book,
    )
    # Real fuel logistics after the terminal wait was broken: a fuelled
    # freighter is sent to a dry ship, beams fuel across and returns to its
    # source.  Without a tanker the escalation above already parked the ship
    # in defence/conservation, so nothing waits forever.
    tasks = plan_fuel_tankers(
        world,
        tasks,
        fuel_book,
        turn=world.turn,
        profile=profile,
        ledger=ledger,
        contracts=contract_book,
    )
    # FIX-04: a live, reachable target keeps its primary enemy across turns.
    tasks = stabilize_primary_enemies(world, tasks, enemy_book)
    # FIX-13: a ship that alternates between two planners' waypoints keeps
    # one task instead of moving A-B-A-B.
    tasks = stabilize_waypoint_history(
        world,
        tasks,
        waypoint_book,
        turn=world.turn,
        ledger=ledger,
        intent_events=intent_events,
    )
    # FIX-13: a scout must not keep asking for a point the history banned.
    drop_banned_scout_targets(world, waypoint_book, scout_book)
    # Final invariant: the post passes above can issue a shared waypoint
    # again, so the limit is enforced on the final list, not only before
    # them, and the orders are finalized last.
    tasks = enforce_waypoint_limit(world, tasks, threats=threats)
    # Credit logistics: the surplus on a rich colony is money the one base
    # cannot spend; move it with the paired 0x12/0x1F orders.
    tasks = credit_haul_tasks(world, tasks, economy)
    # Fuel cluster: a mission-11 hold at an own source gets the paired load
    # orders (ship 0x0B + planet 0x19) instead of waiting without loading.
    tasks = fuel_load_tasks(world, tasks, queue=fuel_queue)
    # Fleet cap: recycle the worst parked dry hulls at starbases so the
    # fleet limit does not freeze the whole empire on obsolete ships.
    recycles = plan_recycling(
        world,
        tasks,
        parking_book,
        exclude=set(fuel_book.tankers) | set(fuel_book.targets),
    )
    if recycles:
        recycled_ids = {order.ship_id for order in recycles}
        tasks = [task for task in tasks if task.ship_id not in recycled_ids]
        for order in recycles:
            entry = world.ships.get(order.ship_id)
            if entry is None:
                continue
            tasks.append(
                ShipTask(
                    ship_id=order.ship_id,
                    role="reserve",
                    mission=MISSION_EXPLORE,
                    waypoint=None,
                    target_id=order.planet_id,
                    enemy=0,
                    speed=0,
                    reason=order.reason,
                    fuel=max(0, entry.ship.eleN),
                )
            )
    if ledger is not None:
        # C0+A1 gate: shadow only records events, enforce may restore a
        # deliberate baseline or resolve an unjustified hold (spec 3.4).
        tasks = ledger.reconcile(
            world,
            tasks,
            facts_of=lambda task: _ledger_facts(world, task, ledger),
            resolve=lambda task, intent: _resolve_stall(
                world,
                task,
                intent,
                contract=(
                    contract_book.get(task.ship_id)
                    if contract_book is not None
                    else None
                ),
            ),
            turn=world.turn,
            hold_is_justified=lambda task, intent: _hold_is_justified(
                world, task, intent
            ),
            target_exists=lambda facts: _ledger_target_exists(world, facts),
            event_of=lambda task: intent_events.get(task.ship_id, ""),
        )
        if ledger.mode == "enforce":
            # I4 hard rule only: a ship that cannot even reach the target
            # loses the impossible leg; a reserve shortfall is logged.
            tasks = _enforce_fuel_budget(
                world, tasks, ledger, turn=world.turn
            )
    tasks = _finalize_tasks(
        world,
        tasks,
        assignments=assignments,
        situation=situation,
        ledger=ledger,
    )
    if ledger is not None:
        if ledger.mode == "enforce":
            # Machine checks I1-I8 of the final list.  They never change a
            # task: each problem is recorded as an event on the intent.
            for problem in ledger.verify(
                tasks,
                facts_of=lambda task: _ledger_facts(world, task, ledger),
                hold_is_justified=lambda task, intent: _hold_is_justified(
                    world, task, intent
                ),
                reason_check=_ledger_reason_check,
            ):
                event = str(problem.get("event", "") or "")
                if event not in EVENTS:
                    continue
                # ``reconcile`` already records most lifecycle events in the
                # ring; marking the same (turn, ship, event) again would
                # double the persisted record.  The violation stays in
                # ``_violations`` for the turn summary either way.
                if _ledger_has_event(
                    ledger, problem.get("ship", 0), event, world.turn
                ):
                    continue
                intent = ledger.ships.get(problem.get("ship", 0))
                deadline = None
                if event in STALL_EVENTS or event == "blocked":
                    grace = (
                        ledger.pair_grace
                        if event == "pair_split"
                        else ledger.hold_grace
                    )
                    deadline = (
                        intent.deadline_turn
                        if intent is not None
                        and intent.deadline_turn > world.turn
                        else world.turn + max(0, int(grace))
                    )
                ledger.mark(
                    problem.get("ship", 0),
                    event,
                    deadline_turn=deadline,
                    turn=world.turn,
                    extra={
                        "invariant": problem.get("invariant", ""),
                        "detail": problem.get("detail", ""),
                    },
                )
        # The violations stay on the ledger: player.turn_summary reads them
        # first and the final drain(record=True) in player._plan consumes
        # them once, after the summary was built.
    # Officer override (ATTENTION §8-9): an immediate armed threat pre-empts
    # the ordinary task of a vulnerable ship with an evacuation flight.  It
    # runs after every ordinary planner, so no rotation, tanker, idle,
    # diversification or dedupe pass can quietly take the hull back; the
    # contract filter below still validates the flight.  Per-turn detection
    # only: the full Officer/Sergeant/Release lifecycle is a later stage.
    evac_tasks = emergency_evac_tasks(
        world, roles, threats, tasks, contracts=contract_book
    )
    if evac_tasks:
        evac_ids = {task.ship_id for task in evac_tasks}
        tasks = [task for task in tasks if task.ship_id not in evac_ids]
        tasks.extend(evac_tasks)
    # Last post pass: the passes above plan for their own goals and may add
    # a task the contract forbids (escort/defender/transport for a
    # first-wave scout).  Enforce the contracts on the final list and merge
    # the violations without duplicates; allowed tasks are left untouched.
    tasks, late_violations = ship_contracts.filter_tasks_by_contracts(
        world, tasks, assignments, contract_book, contract_phase
    )
    contract_violations = _merge_contract_violations(
        contract_violations, late_violations
    )
    fuel_book.save()
    enemy_book.save()
    role_book.save()
    scout_book.save()
    waypoint_book.save()
    parking_book.save()
    contract_book.save()

    # The TRN waypoint order stores dx/dy from the ship, not absolute map
    # coordinates (the RST's xWay/yWay are deltas too).  Without this the
    # whole fleet flies along the same bogus vector.
    normalized: list[ShipTask] = []
    for task in tasks:
        if task.waypoint is not None and task.waypoint_delta is None:
            ship = world.ships.get(task.ship_id)
            if ship is not None:
                task = replace(
                    task,
                    waypoint_delta=(
                        task.waypoint[0] - ship.position[0],
                        task.waypoint[1] - ship.position[1],
                    ),
                )
        normalized.append(task)
    tasks = normalized
    # The base is an unload station: refuelling ships is done by explicit
    # cargo loads (mission 11), so every owned base keeps mission 4.  The
    # old refuel mission is no longer part of the plan (user rule).
    return MilitaryPlan(
        roles=roles,
        threats=threats,
        balance=balance,
        composition=composition,
        campaigns=campaigns,
        tasks=tasks,
        builds=builds,
        recycles=recycles,
        refuel_bases=[],
        unload_bases=unload_freighter_base_ids(world),
        expansion=expansion,
        situation=situation,
        assignments=assignments,
        allies=allies,
        ledger=ledger,
        contract_violations=contract_violations,
    )


__all__ = [
    "BASE_MISSION_REFUEL",
    "BASE_MISSION_UNLOAD_FREIGHTERS",
    "BEAMS",
    "BEAM_MASS",
    "BuildCost",
    "Campaign",
    "ComponentSpec",
    "DIVERSIFY_MIN_SHIPS",
    "DOCTRINE_PRIORITY",
    "ENGINES",
    "ENGINE_FUEL",
    "EVAC_ROLES_BY_CONTRACT",
    "FUEL_PLANET_RESERVE",
    "FUEL_QUEUE_LIMIT",
    "FUEL_REQUIRED_MISSIONS",
    "FUEL_WAIT_LIMIT",
    "FIRST_WAVE_COLONISTS",
    "FIRST_WAVE_BUILD_WINDOW",
    "FIRST_WAVE_MAX",
    "FIRST_WAVE_MIN",
    "EARLY_FREIGHTER_MIN_CARGO",
    "HISS_MAX_PER_TARGET",
    "HISS_MIN_ARRIVAL_FUEL",
    "PINGPONG_STRIKE_LIMIT",
    "PINGPONG_HOLD_LIMIT",
    "PARKED_TURN_LIMIT",
    "SENSOR_SWEEP_BLOCK_TURNS",
    "SENSOR_SWEEP_RADIUS",
    "TANKER_MIN_FUEL",
    "TANKER_MIN_DELIVERY",
    "TANKER_PAIR_ETA_LIMIT",
    "TANKER_TOW_WEAK_ENGINE",
    "TERRAFORM_TARGET_TEMP",
    "FuelWaitBook",
    "INTERCEPT_MAX_TURNS",
    "MAX_INTERCEPTORS_PER_THREAT",
    "PINGPONG_BAN_TURNS",
    "PINGPONG_HOLD_TURNS",
    "PrimaryEnemyBook",
    "RecycleOrder",
    "ROLE_FLIP_LIMIT",
    "ROLE_HOLD_TURNS",
    "RoleHistoryBook",
    "RoleRecord",
    "SCOUT_HOLD_LIMIT",
    "ScoutBook",
    "ScoutRecord",
    "WaypointHistoryBook",
    "WaypointRecord",
    "ParkingBook",
    "ParkingRecord",
    "FleetComposition",
    "ForceBalance",
    "HULLS",
    "HULL_FUNCS",
    "HullBuild",
    "HullSpec",
    "IMMEDIATE_PLANET_THREAT_DISTANCE",
    "IMMEDIATE_SHIP_THREAT_DISTANCE",
    "MAX_SHIPS_PER_WAYPOINT",
    "MISSION_COLONIZE",
    "MISSION_EXPLORE",
    "MISSION_GATHER_FUEL",
    "MISSION_GATHER_SUPPLIES",
    "MISSION_INTERCEPT",
    "MISSION_KILL",
    "MISSION_LAY_MINES",
    "MISSION_MINE_SWEEP",
    "MISSION_SPECIAL",
    "MIN_MOVING_WARP",
    "ROLE_NAMES",
    "RoleAssignment",
    "SituationAssessment",
    "ShipSituation",
    "MilitaryPlan",
    "MilitarySettings",
    "RACE_HULLS",
    "RACE_NAMES",
    "ShipRole",
    "ShipTask",
    "SHIPLIST_FILES",
    "TORPS",
    "TORP_MASS",
    "Threat",
    "ALCHEMY_DEADLINE_TURN",
    "alchemy_goal",
    "allocate_roles",
    "apply_ship_fuel_policies",
    "assess_balance",
    "assess_situation",
    "assess_threats",
    "build_commands",
    "buildable_hulls",
    "cap_waypoint_groups",
    "classify_fleet",
    "classify_hull",
    "classify_ship",
    "colony_tasks",
    "combat_target",
    "combat_task_allowed",
    "contract_state_path",
    "counter_composition",
    "CREDIT_HAUL_MIN",
    "credit_haul_tasks",
    "diversify_fleet",
    "drop_banned_scout_targets",
    "emergency_evac_tasks",
    "enemy_hulls",
    "expansion_early_phase",
    "enforce_waypoint_limit",
    "escalate_fuel_waits",
    "evac_task_role",
    "evac_vulnerable",
    "fuel_load_tasks",
    "fuel_reserve",
    "fuel_state_path",
    "fuel_tank",
    "fuel_usage",
    "first_wave_need",
    "first_wave_size",
    "first_wave_tasks",
    "first_wave_window_open",
    "hisss_candidates",
    "hisss_tasks",
    "hull_functions",
    "hull_has_function",
    "hull_terraform_direction",
    "hull_slot",
    "idle_tasks",
    "immediate_threats",
    "intent_state_path",
    "intercept_reach",
    "is_carrier",
    "is_cloaker",
    "is_early_freighter",
    "is_fighter_factory",
    "is_medium_freighter",
    "is_support_hull",
    "is_terraformer",
    "known_target_owner",
    "mission_needs_fuel",
    "mission_alternatives",
    "infer_race",
    "load_shiplist",
    "military_commands",
    "nearest_threat",
    "own_race",
    "own_race_candidates",
    "owns_alchemy_ship",
    "plan_builds",
    "plan_campaigns",
    "plan_fuel_tankers",
    "plan_military",
    "plan_recycling",
    "plan_tanker_tows",
    "planet_can_refuel",
    "planet_refuel_refusal",
    "parking_state_path",
    "primary_enemy_state_path",
    "race_candidates",
    "race_scores",
    "race_state_path",
    "refuel_base_ids",
    "refuel_commands",
    "recycle_commands",
    "unload_freighter_base_ids",
    "unload_freighter_commands",
    "reset_shiplist",
    "rotate_parked_tasks",
    "role_state_path",
    "scout_state_path",
    "ship_mass",
    "shiplist_from",
    "stabilize_primary_enemies",
    "stabilize_roles",
    "stabilize_waypoint_history",
    "task_commands",
    "task_is_deliberate",
    "task_owner",
    "task_rank",
    "terraform_direction",
    "terraform_target",
    "trip_fuel",
    "optimal_warp",
    "RouteFuel",
    "route_fuel",
    "waypoint_state_path",
]
