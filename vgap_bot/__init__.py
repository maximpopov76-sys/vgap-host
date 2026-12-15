"""A small, dependency-free VGA Planets client bot.

The package reads result files (``playerN.rst``), plans an economic turn
and writes turn files (``playerN.trn``).  It contains no host-side code:
all decisions are made from the player's own RST.
"""

from __future__ import annotations

from .model import (
    Base,
    GeneralData,
    Message,
    Planet,
    RstFile,
    RstHeader,
    Ship,
    ShipXY,
    Target,
    TrnCommand,
    TrnFile,
    TrnFooter,
    TrnHeader,
    Vcr,
    VcrObject,
)
from .decisions import Decision, DecisionError, DecisionLog
from .economy import EconomyPlan, EconomySettings, plan_economy
from .hullfunc import (
    HullFunctions,
    default_hull_functions,
    load_hullfunc,
    parse_hullfunc,
)
from .military import MilitaryPlan, MilitarySettings, plan_military
from .player import PlayerBot, TurnPlan
from .rst import RstError, parse_rst, parse_rst_bytes
from .strategy import (
    StrategyEngine,
    StrategyError,
    StrategyProfile,
    StrategyState,
    load_profile,
    load_profiles,
    parse_expression,
    profile_from_data,
    world_metrics,
)
from .trn import (
    TrnError,
    commands_from_rst,
    read_trn,
    trn_from_rst,
    write_trn,
)
from .world import World, WorldPlanet, WorldShip, read_xyplan_positions

__all__ = [
    "Base",
    "Decision",
    "DecisionError",
    "DecisionLog",
    "EconomyPlan",
    "EconomySettings",
    "GeneralData",
    "HullFunctions",
    "Message",
    "MilitaryPlan",
    "MilitarySettings",
    "Planet",
    "PlayerBot",
    "RstError",
    "RstFile",
    "RstHeader",
    "Ship",
    "ShipXY",
    "StrategyEngine",
    "StrategyError",
    "StrategyProfile",
    "StrategyState",
    "Target",
    "TrnCommand",
    "TrnError",
    "TrnFile",
    "TrnFooter",
    "TrnHeader",
    "TurnPlan",
    "Vcr",
    "VcrObject",
    "World",
    "WorldPlanet",
    "WorldShip",
    "commands_from_rst",
    "default_hull_functions",
    "load_hullfunc",
    "load_profile",
    "load_profiles",
    "parse_expression",
    "parse_hullfunc",
    "parse_rst",
    "parse_rst_bytes",
    "plan_economy",
    "plan_military",
    "profile_from_data",
    "read_trn",
    "read_xyplan_positions",
    "trn_from_rst",
    "world_metrics",
    "write_trn",
]
