"""Bridge The Q's direct HOST edits into PHost ``playerN.trn`` orders.

The Q is a host-side AI: it never writes a turn file, it patches PDATA,
BDATA and SHIP in place.  This module compares a base snapshot with the
Q-modified snapshot (:mod:`hostdata`) and re-expresses the edits as the
client orders a normal player would have sent.

Command codes and payloads are taken from the rest of this repository,
never invented:

* ``vgap_bot/trn.py`` (``commands_from_rst`` and the payload-length table),
* ``vgap_bot/military.py`` (the ``CMD_*`` constants and the encoding of
  unload/transfer/build orders),
* ``vgap_host/turnlog.py`` (the opcode -> mnemonic table).

The mapping is deliberately field-by-field; the tables at the bottom of
this module are the public documentation of what is converted and what is
only a host-side result:

* direct orders: ship friendly code/speed/waypoint/mission/enemy/tow/
  intercept/unload/transfer and cargo, planet friendly code/mines/
  factories/defence/tax/base, base defence/tech/stores/mission/shipyard/
  ship build;
* build targets: planet mines/factories/defence and base technology/stores/
  ship are turned into the corresponding *target* orders; PHost charges
  for the difference itself, so Q's matching cargo deductions are **not**
  replayed (that would double-charge);
* host results: damage, crew, position, hull/engine/weapon, planet ground
  minerals, happiness, natives, mining rates, ... have no client order and
  are skipped with a reason.

Economy (the part PHost validates):

* PHost charges for every build target, tech jump, stored component and
  ship build, and flags the turn RED when a planet cargo field does not
  match ``old - charged``.  The bridge therefore prices Q's economic edits
  with PHost's own cost model (``vgap_bot/economy.py`` and the game's ship
  list) and declares the exact cargo values PHost expects.
* Q's cost model is not PHost's.  On the MH-001 sample Q spends 2868
  credits while PHost would charge 3316 for the same orders (Q prices
  ``techH 6 -> 8`` at 852 credits, PHost at 1300), and Q also spends 1600
  supplies that PHost does not charge.  A full replay is therefore
  unpayable.  By default (``budget=True``) the bridge emits the edits in
  priority order -- planet structures, base technology, then stores and
  the ship build -- and drops a group (recording a note) when PHost
  cannot pay it.  ``budget=False`` emits everything for experiments.

Limitations (also listed by :attr:`BridgeResult.notes`):

* The Q simulates the host's economy itself.  When its cost model differs
  from PHost's, PHost may report parts/credits as materialized or may
  refuse a build.  The bridge emits orders, not a guarantee that PHost's
  bookkeeping matches Q's numbers.
* Ship cargo *increases* (fuel, supplies, colonists, cash) are
  materializations unless the same turn also unloads them from a planet.
  They are skipped by default; ``include_cargo_increases=True`` restores
  them for fidelity experiments.
* An unload target is only emitted when the ship is in orbit of that
  planet (PHost otherwise raises a Yellow Alert and drops the order);
  ``allow_remote_unload=True`` overrides that check.
* Messages are read from the Q's MESS/MESSPNT output when present.  The
  envelope header is stripped because PHost regenerates it from the TRN
  sender/receiver words.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:  # package import (tests, ``python -m``)
    from .hostdata import (
        HostData,
        find_file,
    )
except ImportError:  # direct script execution
    from hostdata import (  # type: ignore[no-redef]
        HostData,
        find_file,
    )

from vgap_bot.economy import (
    BASE_COST_CREDITS,
    BASE_COST_MINERALS,
    BASE_DEFENSE_COST,
    DEFENSE_COST,
    FACTORY_COST,
    MINE_COST,
    _tech_cost as phost_tech_cost,
)
from vgap_bot.military import (
    BEAMS,
    ENGINES,
    HULLS,
    RACE_HULLS,
    TORPS,
    shiplist_from,
)
from vgap_bot.model import TrnCommand, TrnFile, TrnFooter, TrnHeader
from vgap_bot.trn import write_trn

# ---------------------------------------------------------------------------
# Opcode names (kept in sync with vgap_host/turnlog.py and vgap_bot)
# ---------------------------------------------------------------------------
CMD_FCODE = 0x01
CMD_SPEED = 0x02
CMD_WAYPOINT = 0x03
CMD_MISSION = 0x04
CMD_PRIMARY_ENEMY = 0x05
CMD_TOW = 0x06
CMD_UNLOAD = 0x08
CMD_TRANSFER = 0x09
CMD_INTERCEPT = 0x0A
CMD_FUEL = 0x0B
CMD_CARGO_T = 0x0C
CMD_CARGO_D = 0x0D
CMD_CARGO_M = 0x0E
CMD_CARGO_S = 0x0F
CMD_COLONISTS = 0x10
CMD_FIGHTERS = 0x11
CMD_CASH = 0x12

CMD_PLANET_FCODE = 0x15
CMD_PLANET_MINES = 0x16
CMD_PLANET_FACTORIES = 0x17
CMD_PLANET_DEFENCE = 0x18
CMD_PLANET_N = 0x19
CMD_PLANET_T = 0x1A
CMD_PLANET_D = 0x1B
CMD_PLANET_M = 0x1C
CMD_PLANET_COLONISTS = 0x1D
CMD_PLANET_SUPPLIES = 0x1E
CMD_PLANET_MONEY = 0x1F
CMD_PLANET_CTAX = 0x20
CMD_PLANET_NTAX = 0x21
CMD_BUILD_BASE = 0x22

CMD_BASE_DEFENCE = 0x28
CMD_BASE_TECH_E = 0x29
CMD_BASE_TECH_H = 0x2A
CMD_BASE_TECH_W = 0x2B
CMD_BASE_STORE_E = 0x2C
CMD_BASE_STORE_H = 0x2D
CMD_BASE_STORE_W = 0x2E
CMD_BASE_STORE_T = 0x2F
CMD_BASE_STORE_TORPS = 0x30
CMD_BASE_FIGHTERS = 0x31
CMD_BASE_SHIPYARD_SHIP = 0x32
CMD_BASE_SHIPYARD_ACTION = 0x33
CMD_BASE_MISSION = 0x34
CMD_BASE_BUILD = 0x35
CMD_BASE_TECH_T = 0x36

CMD_MESSAGE = 0x3C

#: Human-readable opcode names for reports and tests.
TRN_COMMAND_NAMES = {
    CMD_FCODE: "SetSFCod",
    CMD_SPEED: "Set_Warp",
    CMD_WAYPOINT: "SetSWtPt",
    CMD_MISSION: "SetSMiss",
    CMD_PRIMARY_ENEMY: "SetSPEnm",
    CMD_TOW: "SetS_Tow",
    CMD_UNLOAD: "UnldCarg",
    CMD_TRANSFER: "TrspCarg",
    CMD_INTERCEPT: "SetItcpt",
    CMD_FUEL: "SetSFuel",
    CMD_CARGO_T: "SetSTrit",
    CMD_CARGO_D: "SetSDura",
    CMD_CARGO_M: "SetSMoly",
    CMD_CARGO_S: "SetSSupp",
    CMD_COLONISTS: "SetSClns",
    CMD_FIGHTERS: "SetSFght",
    CMD_CASH: "SetSMony",
    CMD_PLANET_FCODE: "SetPFCod",
    CMD_PLANET_MINES: "SetPMins",
    CMD_PLANET_FACTORIES: "SetPFacs",
    CMD_PLANET_DEFENCE: "SetPDefs",
    CMD_PLANET_N: "SetPTrit",
    CMD_PLANET_T: "SetPDura",
    CMD_PLANET_D: "SetPMoly",
    CMD_PLANET_M: "SetPMoly2",
    CMD_PLANET_COLONISTS: "SetPClns",
    CMD_PLANET_SUPPLIES: "SetPSupp",
    CMD_PLANET_MONEY: "SetPMony",
    CMD_PLANET_CTAX: "SetColTx",
    CMD_PLANET_NTAX: "SetNatTx",
    CMD_BUILD_BASE: "Build_SB",
    CMD_BASE_DEFENCE: "SetBDefs",
    CMD_BASE_TECH_E: "SetEngTL",
    CMD_BASE_TECH_H: "SetHulTL",
    CMD_BASE_TECH_W: "SetWepTL",
    CMD_BASE_STORE_E: "SetEngSt",
    CMD_BASE_STORE_H: "SetHulSt",
    CMD_BASE_STORE_W: "SetWepSt",
    CMD_BASE_STORE_T: "SetTLcSt",
    CMD_BASE_STORE_TORPS: "SetTrpSt",
    CMD_BASE_FIGHTERS: "SetBFtrs",
    CMD_BASE_SHIPYARD_SHIP: "ShipInDc",
    CMD_BASE_SHIPYARD_ACTION: "OperInDc",
    CMD_BASE_MISSION: "SetBMiss",
    CMD_BASE_BUILD: "BuildShp",
    CMD_BASE_TECH_T: "SetTrpTL",
    CMD_MESSAGE: "Send_Msg",
}

# ---------------------------------------------------------------------------
# Options / result
# ---------------------------------------------------------------------------


@dataclass
class BridgeOptions:
    """What to convert.

    The defaults aim at a turn PHost accepts: direct orders are emitted,
    build targets are emitted, and host-side cargo bookkeeping (which
    would materialize or vanish unless it is exactly balanced) is not.
    """

    include_economy: bool = True
    include_base_economy: bool = True
    include_cargo: bool = False
    include_cargo_increases: bool = False
    include_messages: bool = True
    allow_remote_unload: bool = False
    include_unowned: bool = False
    #: Drop economy orders PHost cannot pay (and declare exact payments).
    #: ``False`` emits every requested order even when PHost will raise an
    #: alert ("materialized"/"vanished"), which is only useful for probes.
    budget: bool = True

    @classmethod
    def safe(cls) -> "BridgeOptions":
        """Only orders that PHost applies without resource bookkeeping."""
        return cls(include_economy=False, include_base_economy=False)

    @classmethod
    def full(cls) -> "BridgeOptions":
        """Every mapped field, including risky cargo materializations."""
        return cls(
            include_economy=True,
            include_base_economy=True,
            include_cargo=True,
            include_cargo_increases=True,
            include_messages=True,
            allow_remote_unload=True,
            budget=False,
        )


@dataclass(frozen=True)
class SkippedChange:
    """A HOST field change that has no (safe) TRN equivalent."""

    entity: str
    index: int
    record_id: int
    field: str
    old: object
    new: object
    reason: str

    def as_dict(self) -> dict:
        return {
            "entity": self.entity,
            "index": self.index,
            "id": self.record_id,
            "field": self.field,
            "old": self.old,
            "new": self.new,
            "reason": self.reason,
        }


@dataclass
class BridgeResult:
    """Commands plus the audit trail of what was skipped and why."""

    race: int
    commands: list[TrnCommand] = field(default_factory=list)
    skipped: list[SkippedChange] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def skip(
        self,
        entity: str,
        index: int,
        record_id: int,
        name: str,
        old,
        new,
        reason: str,
    ) -> None:
        self.skipped.append(
            SkippedChange(entity, index, record_id, name, old, new, reason)
        )

    def commands_of(self, code: int) -> list[TrnCommand]:
        return [command for command in self.commands if command.code == code]

    def trn(
        self,
        *,
        timestamp: bytes = b"",
        time_checksum: int = 0,
    ) -> TrnFile:
        """Wrap the commands in a TRN for :func:`vgap_bot.trn.write_trn`."""
        return TrnFile(
            header=TrnHeader(
                player=self.race,
                command_count=len(self.commands),
                timestamp=timestamp,
                time_checksum=time_checksum,
            ),
            commands=list(self.commands),
            footer=TrnFooter(),
        )

    def as_dict(self) -> dict:
        return {
            "race": self.race,
            "commands": [
                {
                    "code": command.code,
                    "name": TRN_COMMAND_NAMES.get(command.code, "?"),
                    "target": command.target_id,
                    "payload": command.payload.hex(),
                    "params": command.params,
                }
                for command in self.commands
            ],
            "skipped": [item.as_dict() for item in self.skipped],
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# Small record helpers
# ---------------------------------------------------------------------------


def _field(array, index: int, name: str, element: int | None = None):
    return array.field(index, name, element)


def _record_id(array, index: int) -> int:
    return array.record_id(index)


def _owned(array, index: int, race: int) -> bool:
    return array.owner(index) == race


def _ship_at_planet(data: HostData, ship_index: int, planet_id: int) -> bool:
    """True when the ship's position equals the planet's map position."""
    ships = data.array("ship")
    x = _field(ships, ship_index, "xShip")
    y = _field(ships, ship_index, "yShip")
    planets = data.array("planet")
    for index in range(len(planets)):
        if _record_id(planets, index) != planet_id:
            continue
        if not _owned(planets, index, data.array("ship").owner(ship_index)):
            return False
        position = data.planet_at(x, y)
        return position == index
    return False


# ---------------------------------------------------------------------------
# PHost charges and the per-planet budget
# ---------------------------------------------------------------------------

#: Resource names used by :class:`_Charge`, in TRN cargo order.
_CHARGE_FIELDS = (
    "tritanium", "duranium", "molybdenum", "colonists", "supplies", "credits",
)

#: Planet cargo field -> ``_Charge`` attribute (see ``PLANET_CARGO_CODES``).
_CARGO_CHARGE = {
    "eleN": "tritanium",
    "eleT": "tritanium",
    "eleD": "duranium",
    "eleM": "molybdenum",
    "eleC": "colonists",
    "eleS": "supplies",
    "money": "credits",
}


@dataclass
class _Charge:
    """A bundle of resources PHost charges for a set of orders."""

    tritanium: int = 0
    duranium: int = 0
    molybdenum: int = 0
    colonists: int = 0
    supplies: int = 0
    credits: int = 0

    def __iadd__(self, other: "_Charge") -> "_Charge":
        for name in _CHARGE_FIELDS:
            setattr(self, name, getattr(self, name) + getattr(other, name))
        return self

    def __le__(self, other: "_Charge") -> bool:
        return all(
            getattr(self, name) <= getattr(other, name) for name in _CHARGE_FIELDS
        )

    def __sub__(self, other: "_Charge") -> "_Charge":
        return _Charge(
            **{
                name: getattr(self, name) - getattr(other, name)
                for name in _CHARGE_FIELDS
            }
        )

    def any(self) -> bool:
        return any(getattr(self, name) for name in _CHARGE_FIELDS)


@dataclass
class _Ledger:
    """One planet's starting stores and what the emitted orders spent."""

    available: _Charge
    spent: _Charge = field(default_factory=_Charge)

    @classmethod
    def from_planet(cls, planets, index: int) -> "_Ledger":
        return cls(
            available=_Charge(
                tritanium=_field(planets, index, "eleT"),
                duranium=_field(planets, index, "eleD"),
                molybdenum=_field(planets, index, "eleM"),
                colonists=_field(planets, index, "eleC"),
                supplies=_field(planets, index, "eleS"),
                credits=_field(planets, index, "money"),
            )
        )

    def remaining(self) -> _Charge:
        return self.available - self.spent

    def can_pay(self, charge: _Charge) -> bool:
        return charge <= self.remaining()

    def pay(self, charge: _Charge) -> bool:
        """Record *charge*; return whether the planet's stores cover it."""
        fits = self.can_pay(charge)
        self.spent += charge
        return fits

    def cargo(self) -> list[tuple[int, int]]:
        """``(opcode, value)`` pairs PHost expects for the spent resources."""
        code_of = {
            "tritanium": CMD_PLANET_T,
            "duranium": CMD_PLANET_D,
            "molybdenum": CMD_PLANET_M,
            "colonists": CMD_PLANET_COLONISTS,
            "supplies": CMD_PLANET_SUPPLIES,
            "credits": CMD_PLANET_MONEY,
        }
        pairs = []
        for name in _CHARGE_FIELDS:
            if not getattr(self.spent, name):
                continue
            value = getattr(self.available, name) - getattr(self.spent, name)
            if value < 0:
                continue  # cannot be declared; PHost reports the shortfall
            pairs.append((code_of[name], value))
        return pairs


# ---------------------------------------------------------------------------
# The converter
# ---------------------------------------------------------------------------


class TrnBridge:
    """Convert one (base, Q-modified) HOST pair into TRN commands."""

    def __init__(
        self,
        base: HostData,
        new: HostData,
        race: int,
        *,
        options: BridgeOptions | None = None,
    ) -> None:
        if not 1 <= race <= 11:
            raise ValueError(f"race must be 1..11, got {race}")
        self.base = base
        self.new = new
        self.race = race
        self.options = options or BridgeOptions()
        self.result = BridgeResult(race=race)
        self.diff = base.diff(new)
        self._ledgers: dict[int, _Ledger] = {}

    # -- entry point ----------------------------------------------------
    def convert(self) -> BridgeResult:
        # The game's own ship list prices base stores and ship builds.
        with shiplist_from(self.base.directory):
            self._convert_ships()
            self._convert_planets()
            self._convert_bases()
            if self.options.include_messages:
                self._convert_messages()
            self._emit_payments()
        self._dedupe_commands()
        self._add_notes()
        return self.result

    def _pay(self, ledger: _Ledger, charge: _Charge) -> bool:
        """Charge *charge*; True when the order can be emitted.

        With ``budget`` (the default) an unaffordable charge is not
        recorded at all.  Without it the charge is recorded anyway and the
        resulting shortfall is left to PHost's alert.
        """
        if self.options.budget and not ledger.can_pay(charge):
            return False
        ledger.pay(charge)
        return True

    def _ledger_for(self, planet_id: int) -> _Ledger | None:
        ledger = self._ledgers.get(planet_id)
        if ledger is not None:
            return ledger
        planets = self.base.array("planet")
        index = planets.find_by_id(planet_id)
        if index is None or not _owned(planets, index, self.race):
            return None
        ledger = _Ledger.from_planet(planets, index)
        self._ledgers[planet_id] = ledger
        return ledger

    def _emit_payments(self) -> None:
        """Declare ``old - charged`` for every resource the orders spend.

        PHost compares a planet cargo order with the stores left after all
        charges; a charged field without a declaration is reported as
        materialized (RED alert).  Payments go first so they win the
        ``(opcode, target)`` dedupe over Q's own bookkeeping values.
        """
        payments: list[TrnCommand] = []
        for planet_id in sorted(self._ledgers):
            for code, value in self._ledgers[planet_id].cargo():
                payments.append(TrnCommand.long(code, planet_id, value))
        self.result.commands[0:0] = payments

    def _dedupe_commands(self) -> None:
        """Keep one order per (opcode, target).

        Several HOST fields feed one TRN order (xWay+yWay, the unload words,
        a store array, the makeship fields).  The order always carries the
        complete payload, so the first occurrence is the full command.  The
        message order 0x3C is exempt: its target is a body length, not an id.
        """
        seen: set[tuple[int, int]] = set()
        unique: list[TrnCommand] = []
        for command in self.result.commands:
            if command.code != CMD_MESSAGE:
                key = (command.code, command.target_id)
                if key in seen:
                    continue
                seen.add(key)
            unique.append(command)
        self.result.commands = unique

    # -- messages -------------------------------------------------------
    def _convert_messages(self) -> None:
        for message in self.diff.messages_added:
            if message.recipient == self.race:
                continue
            body = message.body
            if not body:
                continue
            self.result.commands.append(
                TrnCommand.message(self.race, message.recipient, body)
            )

    # -- ships ----------------------------------------------------------
    def _convert_ships(self) -> None:
        old = self.base.array("ship")
        new = self.new.array("ship")
        for change in self.diff.entity("ship"):
            index = change.index
            ship_id = _record_id(old, index)
            if _record_id(new, index) != ship_id:
                self.result.skip(
                    "ship", index, ship_id, "*", None, None,
                    "slot was reused by a different ship id",
                )
                continue
            if not self.options.include_unowned and not _owned(old, index, self.race):
                self.result.skip(
                    "ship", index, ship_id, change.field, change.old,
                    change.new, "ship is not owned by the bridged race",
                )
                continue
            self._ship_field(old, new, index, ship_id, change)

    def _ship_field(self, old, new, index: int, ship_id: int, change) -> None:
        name = change.field
        before, after = change.old, change.new
        if name == "fCode":
            self.result.commands.append(TrnCommand.chars(CMD_FCODE, ship_id, after))
        elif name == "warp":
            self.result.commands.append(TrnCommand.words(CMD_SPEED, ship_id, after))
        elif name in ("xWay", "yWay"):
            self.result.commands.append(
                TrnCommand.words(
                    CMD_WAYPOINT, ship_id,
                    _field(new, index, "xWay"), _field(new, index, "yWay"),
                )
            )
        elif name == "mission":
            self.result.commands.append(TrnCommand.words(CMD_MISSION, ship_id, after))
        elif name == "enemy":
            self.result.commands.append(
                TrnCommand.words(CMD_PRIMARY_ENEMY, ship_id, after)
            )
        elif name == "tow":
            self.result.commands.append(TrnCommand.words(CMD_TOW, ship_id, after))
        elif name in (
            "unN", "unT", "unD", "unM", "unCol", "unS", "unplanet",
        ):
            self._ship_unload(old, new, index, ship_id)
        elif name in (
            "transN", "transT", "transD", "transM", "transC", "transS",
            "transtarget",
        ):
            self._ship_transfer(old, new, index, ship_id)
        elif name == "iTarget":
            self.result.commands.append(
                TrnCommand.words(CMD_INTERCEPT, ship_id, after)
            )
        elif name in ("eleN", "eleT", "eleD", "eleM", "eleS", "col", "cash"):
            self._ship_cargo(old, new, index, ship_id, name, before, after)
        else:
            self.result.skip(
                "ship", index, ship_id, name, before, after,
                HOST_ONLY_REASON.get(name, "host-side ship state"),
            )

    def _ship_unload(self, old, new, index: int, ship_id: int) -> None:
        fields = ("unN", "unT", "unD", "unM", "unCol", "unS")
        planet = _field(new, index, "unplanet")
        before = [_field(old, index, name) for name in fields] + [
            _field(old, index, "unplanet")
        ]
        after = [_field(new, index, name) for name in fields] + [planet]
        if before == after:
            return
        if planet and not self.options.allow_remote_unload:
            if not _ship_at_planet(self.new, index, planet):
                self.result.skip(
                    "ship", index, ship_id, "unplanet", before[-1], planet,
                    "unload target is not the planet the ship orbits; "
                    "PHost would raise a Yellow Alert",
                )
                return
        self.result.commands.append(TrnCommand.words(CMD_UNLOAD, ship_id, *after))

    def _ship_transfer(self, old, new, index: int, ship_id: int) -> None:
        fields = (
            "transN", "transT", "transD", "transM", "transC", "transS",
            "transtarget",
        )
        before = [_field(old, index, name) for name in fields]
        after = [_field(new, index, name) for name in fields]
        if before == after:
            return
        if not any(after):
            self.result.skip(
                "ship", index, ship_id, "transfer", before, after,
                "PHost has no order that clears a transfer",
            )
            return
        self.result.commands.append(
            TrnCommand.words(CMD_TRANSFER, ship_id, *after)
        )

    def _ship_cargo(
        self, old, new, index: int, ship_id: int, name: str, before, after
    ) -> None:
        code = SHIP_CARGO_CODES[name]
        increases = isinstance(before, int) and after > before
        if not self.options.include_cargo:
            self.result.skip(
                "ship", index, ship_id, name, before, after,
                "cargo value is a host-side transfer result; set "
                "include_cargo to emit it",
            )
            return
        if increases and not self.options.include_cargo_increases:
            self.result.skip(
                "ship", index, ship_id, name, before, after,
                "cargo increase materializes unless a planet gives it; "
                "set include_cargo_increases to emit it",
            )
            return
        self.result.commands.append(TrnCommand.words(code, ship_id, after))

    # -- planets --------------------------------------------------------
    def _convert_planets(self) -> None:
        old = self.base.array("planet")
        new = self.new.array("planet")
        grouped: dict[int, list] = {}
        for change in self.diff.entity("planet"):
            grouped.setdefault(change.index, []).append(change)
        for index in sorted(grouped):
            changes = grouped[index]
            planet_id = _record_id(old, index)
            if _record_id(new, index) != planet_id:
                self.result.skip(
                    "planet", index, planet_id, "*", None, None,
                    "slot was reused by a different planet id",
                )
                continue
            owned = _owned(old, index, self.race)
            if not self.options.include_unowned and not owned:
                for change in changes:
                    self.result.skip(
                        "planet", index, planet_id, change.field, change.old,
                        change.new, "planet is not owned by the bridged race",
                    )
                continue
            handled: set[str] = set()
            if owned and self.options.include_economy:
                handled = self._planet_economy(
                    old, new, index, planet_id, changes
                )
            for change in changes:
                if change.field in handled:
                    continue
                self._planet_field(old, new, index, planet_id, change)

    def _planet_economy(
        self, old, new, index: int, planet_id: int, changes
    ) -> set[str]:
        """Emit structure/base build targets PHost can pay for.

        PHost charges one supply and 3/4/10 credits per factory/mine/
        defence post and 900 credits plus minerals for a new starbase.
        Targets are capped at what the planet's stores can pay; the exact
        payment is declared later by :meth:`_emit_payments`.
        """
        ledger = self._ledger_for(planet_id)
        if ledger is None:
            return set()
        handled: set[str] = set()
        for name, cost in (
            ("factories", FACTORY_COST),
            ("mines", MINE_COST),
            ("SDI", DEFENSE_COST),
        ):
            change = next((c for c in changes if c.field == name), None)
            if change is None:
                continue
            handled.add(name)
            if not isinstance(change.new, int):
                continue
            delta = change.new - change.old
            if delta <= 0:
                self.result.skip(
                    "planet", index, planet_id, name, change.old, change.new,
                    "only increases are orderable",
                )
                continue
            supply_cost, credit_cost = cost
            remaining = ledger.remaining()
            affordable = min(
                delta,
                remaining.supplies // supply_cost if supply_cost else delta,
                remaining.credits // credit_cost if credit_cost else delta,
            )
            if affordable < delta:
                self.result.notes.append(
                    f"planet {planet_id}: {name} target {change.new} capped "
                    f"at {change.old + affordable} (PHost stores cannot pay "
                    f"for {delta} unit(s))"
                )
            if affordable <= 0:
                continue
            self.result.commands.append(
                TrnCommand.words(
                    {
                        "factories": CMD_PLANET_FACTORIES,
                        "mines": CMD_PLANET_MINES,
                        "SDI": CMD_PLANET_DEFENCE,
                    }[name],
                    planet_id,
                    change.old + affordable,
                )
            )
            ledger.pay(
                _Charge(
                    supplies=affordable * supply_cost,
                    credits=affordable * credit_cost,
                )
            )
        for change in changes:
            if change.field != "bStarbase":
                continue
            handled.add("bStarbase")
            if change.old == 0 and change.new != 0:
                charge = _Charge(
                    credits=BASE_COST_CREDITS,
                    tritanium=BASE_COST_MINERALS["T"],
                    duranium=BASE_COST_MINERALS["D"],
                    molybdenum=BASE_COST_MINERALS["M"],
                )
                if self._pay(ledger, charge):
                    self.result.commands.append(
                        TrnCommand(code=CMD_BUILD_BASE, target_id=planet_id)
                    )
                else:
                    self.result.notes.append(
                        f"planet {planet_id}: new starbase dropped "
                        "(planet stores cannot pay 900 mc and the minerals)"
                    )
            else:
                self.result.skip(
                    "planet", index, planet_id, "bStarbase",
                    change.old, change.new,
                    "only starting a starbase is orderable",
                )
        return handled

    def _planet_field(self, old, new, index: int, planet_id: int, change) -> None:
        name = change.field
        before, after = change.old, change.new
        if name == "fCode":
            self.result.commands.append(
                TrnCommand.chars(CMD_PLANET_FCODE, planet_id, after)
            )
        elif name in ("mines", "factories", "SDI"):
            if not self.options.include_economy:
                self.result.skip(
                    "planet", index, planet_id, name, before, after,
                    "build targets disabled by include_economy=False",
                )
                return
            code = {
                "mines": CMD_PLANET_MINES,
                "factories": CMD_PLANET_FACTORIES,
                "SDI": CMD_PLANET_DEFENCE,
            }[name]
            self.result.commands.append(TrnCommand.words(code, planet_id, after))
        elif name in ("taxC", "taxN"):
            code = CMD_PLANET_CTAX if name == "taxC" else CMD_PLANET_NTAX
            self.result.commands.append(TrnCommand.words(code, planet_id, after))
        elif name == "bStarbase":
            if before == 0 and after != 0:
                self.result.commands.append(
                    TrnCommand(code=CMD_BUILD_BASE, target_id=planet_id)
                )
            else:
                self.result.skip(
                    "planet", index, planet_id, name, before, after,
                    "only starting a starbase is orderable",
                )
        elif name in PLANET_CARGO_CODES:
            self._planet_cargo(old, new, index, planet_id, name, before, after)
        else:
            self.result.skip(
                "planet", index, planet_id, name, before, after,
                HOST_ONLY_REASON.get(name, "host-side planet state"),
            )

    def _planet_cargo(
        self, old, new, index: int, planet_id: int, name: str, before, after
    ) -> None:
        if not self.options.include_cargo:
            self.result.skip(
                "planet", index, planet_id, name, before, after,
                "cargo value is the host's payment/mining/tax result; "
                "PHost recomputes it from the orders",
            )
            return
        self.result.commands.append(
            TrnCommand.long(PLANET_CARGO_CODES[name], planet_id, max(0, after))
        )

    # -- bases ----------------------------------------------------------
    def _convert_bases(self) -> None:
        old = self.base.array("base")
        new = self.new.array("base")
        grouped: dict[int, list] = {}
        for change in self.diff.entity("base"):
            grouped.setdefault(change.index, []).append(change)
        for index in sorted(grouped):
            changes = grouped[index]
            base_id = _record_id(old, index)
            if _record_id(new, index) != base_id:
                for change in changes:
                    self.result.skip(
                        "base", index, base_id, change.field, change.old,
                        change.new, "slot was reused by a different base id",
                    )
                continue
            if not self.options.include_unowned and not _owned(old, index, self.race):
                for change in changes:
                    self.result.skip(
                        "base", index, base_id, change.field, change.old,
                        change.new, "base is not owned by the bridged race",
                    )
                continue
            handled: set[str] = set()
            if self.options.include_base_economy:
                handled = self._base_economy(
                    old, new, index, base_id, changes
                )
            for change in changes:
                if change.field in handled:
                    continue
                self._base_field(old, new, index, base_id, change)

    # -- base economy ---------------------------------------------------
    _TECH_CODES = {
        "techE": CMD_BASE_TECH_E,
        "techH": CMD_BASE_TECH_H,
        "techW": CMD_BASE_TECH_W,
        "techT": CMD_BASE_TECH_T,
    }
    _STORE_CODES = {
        "storeE": CMD_BASE_STORE_E,
        "storeH": CMD_BASE_STORE_H,
        "storeW": CMD_BASE_STORE_W,
        "storeT": CMD_BASE_STORE_T,
        "storeTorps": CMD_BASE_STORE_TORPS,
    }

    def _base_economy(self, old, new, index: int, base_id: int, changes) -> set[str]:
        """Emit tech/store/build orders PHost can pay for.

        Priorities: technology first (stores above the current tech level
        are rejected), then store increases, then the ship build (only when
        its parts are stored and the tech levels are high enough).
        """
        ledger = self._ledger_for(base_id)
        handled: set[str] = set()
        if ledger is None:
            return handled
        tech = {
            name: _field(old, index, name)
            for name in ("techE", "techH", "techW", "techT")
        }
        for change in changes:
            if change.field not in self._TECH_CODES:
                continue
            handled.add(change.field)
            if change.new <= change.old:
                self.result.skip(
                    "base", index, base_id, change.field, change.old,
                    change.new, "tech levels can only be raised",
                )
                continue
            cost = phost_tech_cost(change.old, change.new)
            if not self._pay(ledger, _Charge(credits=cost)):
                self.result.notes.append(
                    f"planet {base_id}: {change.field} {change.old}->"
                    f"{change.new} dropped; PHost charges {cost} mc, "
                    f"{ledger.remaining().credits} left"
                )
                continue
            tech[change.field] = change.new
            self.result.commands.append(
                TrnCommand.words(
                    self._TECH_CODES[change.field], base_id, change.new
                )
            )

        for change in changes:
            if change.field == "defense":
                handled.add("defense")
                delta = change.new - change.old
                if delta <= 0:
                    self.result.skip(
                        "base", index, base_id, "defense", change.old,
                        change.new, "base defence can only be raised",
                    )
                    continue
                charge = _Charge(
                    credits=delta * BASE_DEFENSE_COST[0],
                    duranium=delta * BASE_DEFENSE_COST[1],
                )
                if self._pay(ledger, charge):
                    self.result.commands.append(
                        TrnCommand.words(CMD_BASE_DEFENCE, base_id, change.new)
                    )
                else:
                    self.result.notes.append(
                        f"planet {base_id}: base defence {change.old}->"
                        f"{change.new} dropped; PHost charges "
                        f"{charge.credits} mc and {charge.duranium} D"
                    )
            elif change.field == "storeF":
                handled.add("storeF")
                self.result.notes.append(
                    f"planet {base_id}: fighter build dropped; PHost's "
                    "fighter price is not modelled"
                )

        stores = {
            store: list(new.layout.value(new.records[index], store))
            for store in self._STORE_CODES
        }
        before_stores = {
            store: list(old.layout.value(old.records[index], store))
            for store in self._STORE_CODES
        }
        build_names = (
            "makeshipH", "makeshipE", "makeshipW", "makeshipWc",
            "makeshipT", "makeshipTc", "makeshipFc",
        )
        build_after = {name: _field(new, index, name) for name in build_names}
        build_before = {name: _field(old, index, name) for name in build_names}
        store_changed = [
            store for store in self._STORE_CODES
            if any(c.field.split("[")[0] == store for c in changes)
        ]
        build_changed = build_after != build_before
        if store_changed or build_changed:
            handled.update(
                c.field for c in changes
                if c.field.split("[")[0] in self._STORE_CODES
                or c.field in build_names
            )
            reason = self._stores_and_build(
                base_id, store_changed, build_after, build_changed,
                before_stores, stores, tech, ledger,
            )
            if reason:
                self.result.notes.append(f"planet {base_id}: {reason}")
        return handled

    def _stores_and_build(
        self, base_id: int,
        store_changed: list[str],
        build_after: dict[str, int],
        build_changed: bool,
        before_stores: dict[str, list[int]],
        stores: dict[str, list[int]],
        tech: dict[str, int],
        ledger: _Ledger,
    ) -> str | None:
        """Emit stores together with their ship build, or return a reason.

        PHost only handles store orders consistently while the same turn
        builds the ship they are meant for (a store order alone is rejected
        or mispriced), so the group is all-or-nothing.
        """
        charge = _Charge()
        for store in store_changed:
            if not any(stores[store]):
                return f"{store} dropped; an all-zero store order is rejected"
            store_charge = self._store_charge(
                store, before_stores[store], stores[store]
            )
            if store_charge is None:
                return (
                    f"{store} dropped; the ship list does not define every "
                    "stored component"
                )
            charge += store_charge
        if build_changed:
            if not any(build_after.values()):
                return "ship build dropped; PHost has no cancel order"
            required = {
                "hull": ("techH", build_after["makeshipH"]),
                "engine": ("techE", build_after["makeshipE"]),
                "beam": ("techW", build_after["makeshipW"]),
                "torp": ("techT", build_after["makeshipT"]),
            }
            blocked: list[str] = []
            for kind, (tech_field, element) in required.items():
                if not element:
                    continue
                level = self._component_tech(kind, element)
                if level is None:
                    blocked.append(f"{kind} {element} unknown")
                elif tech[tech_field] < level:
                    blocked.append(f"{kind} {element} needs {tech_field} {level}")
            if blocked:
                return "ship build dropped (" + ", ".join(blocked) + ")"
            stored = self._stored_parts(stores)
            for part, count in self._build_parts(build_after).items():
                missing = count - stored.get(part, 0)
                if missing <= 0:
                    continue
                part_charge = self._part_charge(part, missing)
                if part_charge is None:
                    return f"ship build dropped; {part[0]} {part[1]} unknown"
                charge += part_charge
        elif store_changed:
            return (
                "stores dropped; PHost only handles store orders together "
                "with the ship build they supply"
            )
        if not self._pay(ledger, charge):
            return (
                f"store/ship build plan dropped; PHost charges "
                f"{charge.credits} mc, {ledger.remaining().credits} left"
            )
        for store in store_changed:
            self.result.commands.append(
                TrnCommand.words(
                    self._STORE_CODES[store], base_id, *stores[store]
                )
            )
        if build_changed:
            self.result.commands.append(
                TrnCommand.words(
                    CMD_BASE_BUILD, base_id, *build_after.values()
                )
            )
        return None

    def _component(self, store: str, element: int):
        """``(cost, T, D, M)`` of one stored component, or ``None``."""
        if store == "storeE":
            spec = ENGINES.get(element)
        elif store == "storeH":
            slots = RACE_HULLS.get(self.race, ())
            if element > len(slots):
                return None
            spec = HULLS.get(slots[element - 1])
        elif store == "storeW":
            spec = BEAMS.get(element)
        elif store == "storeT":
            spec = TORPS.get(element)
        else:
            return None
        if spec is None:
            return None
        if hasattr(spec, "ele_t"):
            return spec.cost, spec.ele_t, spec.ele_d, spec.ele_m
        return spec.cost, spec.t, spec.d, spec.m

    def _store_charge(
        self, store: str, before: list[int], after: list[int]
    ) -> _Charge | None:
        if store == "storeTorps":
            return None  # torpedo unit cost is not in the ship list tables
        charge = _Charge()
        for element, (old_count, new_count) in enumerate(
            zip(before, after), start=1
        ):
            delta = new_count - old_count
            if delta <= 0:
                continue
            component = self._component(store, element)
            if component is None:
                return None
            cost, trit, dura, moly = component
            charge += _Charge(
                credits=cost * delta,
                tritanium=trit * delta,
                duranium=dura * delta,
                molybdenum=moly * delta,
            )
        return charge

    def _build_parts(self, values: dict) -> dict[tuple[str, int], int]:
        parts: dict[tuple[str, int], int] = {}
        if values["makeshipH"]:
            parts[("hull", values["makeshipH"])] = 1
        if values["makeshipE"]:
            parts[("engine", values["makeshipE"])] = 1
        if values["makeshipW"] and values["makeshipWc"]:
            parts[("beam", values["makeshipW"])] = values["makeshipWc"]
        if values["makeshipT"] and values["makeshipTc"]:
            parts[("torp", values["makeshipT"])] = values["makeshipTc"]
        return parts

    def _stored_parts(self, stores: dict[str, list[int]]) -> dict:
        parts: dict[tuple[str, int], int] = {}
        for element, count in enumerate(stores["storeE"], start=1):
            if count:
                parts[("engine", element)] = count
        slots = RACE_HULLS.get(self.race, ())
        for element, count in enumerate(stores["storeH"], start=1):
            if count and element <= len(slots):
                parts[("hull", element)] = count
        for element, count in enumerate(stores["storeW"], start=1):
            if count:
                parts[("beam", element)] = count
        for element, count in enumerate(stores["storeT"], start=1):
            if count:
                parts[("torp", element)] = count
        return parts

    def _part_charge(self, part: tuple[str, int], count: int) -> _Charge | None:
        kind, element = part
        store = {
            "hull": "storeH", "engine": "storeE",
            "beam": "storeW", "torp": "storeT",
        }[kind]
        component = self._component(store, element)
        if component is None:
            return None
        cost, trit, dura, moly = component
        return _Charge(
            credits=cost * count,
            tritanium=trit * count,
            duranium=dura * count,
            molybdenum=moly * count,
        )

    def _component_tech(self, kind: str, element: int) -> int | None:
        if kind == "hull":
            slots = RACE_HULLS.get(self.race, ())
            if element > len(slots):
                return None
            spec = HULLS.get(slots[element - 1])
        elif kind == "engine":
            spec = ENGINES.get(element)
        elif kind == "beam":
            spec = BEAMS.get(element)
        else:
            spec = TORPS.get(element)
        return None if spec is None else spec.tech

    def _base_field(self, old, new, index: int, base_id: int, change) -> None:
        name = change.field
        before, after = change.old, change.new
        if name in self._TECH_CODES:
            self.result.skip(
                "base", index, base_id, name, before, after,
                "base tech targets disabled by include_base_economy=False",
            )
        elif name.startswith(("storeE", "storeH", "storeW", "storeT", "storeTorps")):
            self.result.skip(
                "base", index, base_id, name, before, after,
                "stores disabled by include_base_economy=False",
            )
        elif name == "defense":
            self.result.skip(
                "base", index, base_id, name, before, after,
                "base defence disabled by include_base_economy=False",
            )
        elif name == "storeF":
            delta = after - before
            reason = (
                "only building additional fighters is orderable"
                if delta <= 0
                else "fighter build disabled by include_base_economy=False"
            )
            self.result.skip(
                "base", index, base_id, name, before, after, reason
            )
        elif name == "workonshipID":
            self.result.commands.append(
                TrnCommand.words(CMD_BASE_SHIPYARD_SHIP, base_id, after)
            )
        elif name == "workonshipAction":
            self.result.commands.append(
                TrnCommand.words(CMD_BASE_SHIPYARD_ACTION, base_id, after)
            )
        elif name == "mission":
            self.result.commands.append(
                TrnCommand.words(CMD_BASE_MISSION, base_id, after)
            )
        elif name.startswith("makeship"):
            self.result.skip(
                "base", index, base_id, name, before, after,
                "ship build disabled by include_base_economy=False",
            )
        else:
            self.result.skip(
                "base", index, base_id, name, before, after,
                HOST_ONLY_REASON.get(name, "host-side base state"),
            )

    # -- notes ----------------------------------------------------------
    def _add_notes(self) -> None:
        notes = self.result.notes
        if any(
            0x0B <= command.code <= 0x12 for command in self.result.commands
        ):
            notes.append(
                "ship cargo orders carry absolute values; PHost may flag "
                "materialized/vanished cargo unless the source or destination "
                "is ordered in the same turn."
            )
        if self.result.skipped:
            notes.append(
                f"{len(self.result.skipped)} HOST field change(s) had no safe "
                "TRN equivalent; see the skipped list."
            )


# ---------------------------------------------------------------------------
# Field tables (documentation + tests)
# ---------------------------------------------------------------------------

#: Ship cargo field -> TRN opcode.
SHIP_CARGO_CODES = {
    "eleN": CMD_FUEL,
    "eleT": CMD_CARGO_T,
    "eleD": CMD_CARGO_D,
    "eleM": CMD_CARGO_M,
    "eleS": CMD_CARGO_S,
    "col": CMD_COLONISTS,
    "cash": CMD_CASH,
}

#: Planet cargo field -> TRN opcode.
PLANET_CARGO_CODES = {
    "eleN": CMD_PLANET_N,
    "eleT": CMD_PLANET_T,
    "eleD": CMD_PLANET_D,
    "eleM": CMD_PLANET_M,
    "eleC": CMD_PLANET_COLONISTS,
    "eleS": CMD_PLANET_SUPPLIES,
    "money": CMD_PLANET_MONEY,
}

#: Ship fields The Q can edit that are host state, not client orders.
HOST_ONLY_REASON = {
    "xShip": "position is a host result of movement",
    "yShip": "position is a host result of movement",
    "eng": "engine type is fixed by the hull",
    "hull": "hull type is fixed by the build",
    "weapon": "weapon type is a build result",
    "wbanks": "combat strength is a host result",
    "bays": "fighter bays are a host result",
    "tube": "torpedo tubes are a host result",
    "torp": "torpedo type is a build result",
    "tbanks": "torpedo capacity is a host result",
    "damage": "damage is combat state",
    "crew": "crew is combat state",
    "nm": "ship name is not an order",
    "pNum": "owner cannot be changed with a TRN order",
    "cargo": "cargo is host state",
    "resN": "ground neutronium is host state",
    "resT": "ground tritanium is host state",
    "resD": "ground duranium is host state",
    "resM": "ground molybdenum is host state",
    "easyN": "mining rate is host state",
    "easyT": "mining rate is host state",
    "easyD": "mining rate is host state",
    "easyM": "mining rate is host state",
    "happinessC": "happiness is host state",
    "happinessN": "native happiness is host state",
    "SPI": "SPI is host state",
    "native": "native population is host state",
    "species": "native species is static",
    "climate": "climate is static",
    "damage_base": "base damage is combat state",
}

#: Mapping table used by the docs and the tests: HOST field -> TRN code.
SHIP_FIELD_ORDERS = {
    "fCode": CMD_FCODE,
    "warp": CMD_SPEED,
    "xWay": CMD_WAYPOINT,
    "yWay": CMD_WAYPOINT,
    "mission": CMD_MISSION,
    "enemy": CMD_PRIMARY_ENEMY,
    "tow": CMD_TOW,
    "unplanet": CMD_UNLOAD,
    "transtarget": CMD_TRANSFER,
    "iTarget": CMD_INTERCEPT,
    **SHIP_CARGO_CODES,
}

PLANET_FIELD_ORDERS = {
    "fCode": CMD_PLANET_FCODE,
    "mines": CMD_PLANET_MINES,
    "factories": CMD_PLANET_FACTORIES,
    "SDI": CMD_PLANET_DEFENCE,
    "taxC": CMD_PLANET_CTAX,
    "taxN": CMD_PLANET_NTAX,
    "bStarbase": CMD_BUILD_BASE,
    **PLANET_CARGO_CODES,
}

BASE_FIELD_ORDERS = {
    "defense": CMD_BASE_DEFENCE,
    "techE": CMD_BASE_TECH_E,
    "techH": CMD_BASE_TECH_H,
    "techW": CMD_BASE_TECH_W,
    "techT": CMD_BASE_TECH_T,
    "storeE": CMD_BASE_STORE_E,
    "storeH": CMD_BASE_STORE_H,
    "storeW": CMD_BASE_STORE_W,
    "storeT": CMD_BASE_STORE_T,
    "storeTorps": CMD_BASE_STORE_TORPS,
    "storeF": CMD_BASE_FIGHTERS,
    "workonshipID": CMD_BASE_SHIPYARD_SHIP,
    "workonshipAction": CMD_BASE_SHIPYARD_ACTION,
    "mission": CMD_BASE_MISSION,
    "makeshipH": CMD_BASE_BUILD,
}


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def convert(
    base: HostData,
    new: HostData,
    race: int,
    *,
    options: BridgeOptions | None = None,
) -> BridgeResult:
    """Diff two HOST snapshots and return the equivalent TRN commands."""
    return TrnBridge(base, new, race, options=options).convert()


def build_trn(
    base: HostData,
    new: HostData,
    race: int,
    *,
    options: BridgeOptions | None = None,
    timestamp: bytes = b"",
    time_checksum: int = 0,
) -> tuple[TrnFile, BridgeResult]:
    """Like :func:`convert`, but wrap the commands in a :class:`TrnFile`."""
    result = convert(base, new, race, options=options)
    return result.trn(timestamp=timestamp, time_checksum=time_checksum), result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _turn_stamp(game_dir: Path) -> bytes:
    path = find_file(game_dir, "NEXTTURN.HST")
    if path is None:
        return b""
    raw = path.read_bytes()
    return raw[:18].ljust(18, b"\x00")


def _rst_stamp_and_checksum(
    game_dir: Path, race: int
) -> tuple[bytes, int] | None:
    """Timestamp/time checksum from ``playerN.rst`` when it is available."""
    path = find_file(game_dir, f"player{race}.rst")
    if path is None:
        return None
    try:
        from vgap_bot.rst import parse_rst

        rst = parse_rst(path)
    except (OSError, ValueError):
        return None
    return rst.general.timestamp, rst.general.time_checksum


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Convert The Q's HOST edits into PHost TRN orders "
            "(diff of two HOST snapshots)."
        )
    )
    parser.add_argument("--base", required=True, help="HOST directory before The Q")
    parser.add_argument("--new", required=True, help="HOST directory after The Q")
    parser.add_argument("--race", required=True, type=int, help="race The Q played (1..11)")
    parser.add_argument("--out", help="write playerN.trn here")
    parser.add_argument("--fizz", help="FIZZ.BIN used for the TRN footer")
    parser.add_argument(
        "--timestamp",
        help="18-char TRN timestamp (default: NEXTTURN.HST stamp of --base)",
    )
    parser.add_argument(
        "--time-checksum", type=int, default=0,
        help="host time checksum (from the RST general data)",
    )
    parser.add_argument("--include-cargo", action="store_true")
    parser.add_argument("--include-cargo-increases", action="store_true")
    parser.add_argument(
        "--no-base-economy", action="store_true",
        help="skip base tech/store/build orders",
    )
    parser.add_argument(
        "--no-budget", action="store_true",
        help="emit every economy order even when PHost cannot pay it",
    )
    parser.add_argument("--allow-remote-unload", action="store_true")
    parser.add_argument("--no-messages", action="store_true")
    parser.add_argument("--no-economy", action="store_true")
    parser.add_argument("--json", action="store_true", help="dump the full result")
    parser.add_argument("--dry-run", action="store_true", help="do not write --out")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base = HostData.load(args.base)
    new = HostData.load(args.new)
    options = BridgeOptions(
        include_economy=not args.no_economy,
        include_base_economy=not args.no_base_economy,
        include_cargo=args.include_cargo,
        include_cargo_increases=args.include_cargo_increases,
        include_messages=not args.no_messages,
        allow_remote_unload=args.allow_remote_unload,
        budget=not args.no_budget,
    )
    result = convert(base, new, args.race, options=options)
    if args.json:
        print(json.dumps(result.as_dict(), indent=2, ensure_ascii=False))
    else:
        for command in result.commands:
            name = TRN_COMMAND_NAMES.get(command.code, "?")
            print(
                f"0x{command.code:02X} {name:<12} target={command.target_id:<4} "
                f"params={command.params} payload={command.payload.hex()}"
            )
        print(f"-- {len(result.commands)} command(s), "
              f"{len(result.skipped)} skipped field change(s)")
        for note in result.notes:
            print(f"note: {note}")
    if args.out and not args.dry_run:
        stamp_and_checksum = _rst_stamp_and_checksum(Path(args.base), args.race)
        if args.timestamp:
            timestamp = args.timestamp.encode("ascii")
        elif stamp_and_checksum is not None:
            timestamp = stamp_and_checksum[0]
        else:
            timestamp = _turn_stamp(Path(args.base))
        checksum = args.time_checksum
        if checksum == 0 and stamp_and_checksum is not None:
            checksum = stamp_and_checksum[1]
        trn = result.trn(timestamp=timestamp, time_checksum=checksum)
        write_trn(
            args.out,
            trn,
            fizz_path=args.fizz,
            share_ids=False,
        )
        print(f"wrote {args.out} ({len(result.commands)} commands)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
