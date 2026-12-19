"""Run The Q 1.52 script natively over a VGA Planets game directory.

The runner is the host-side driver behind
``bots/tournament/theq-native/run_theq_native.sh`` (the arena's default
``DEFAULT_THEQ`` launcher).  For every requested race it:

1. loads ``PLAYER<race>.QM`` from the sandbox work directory into MEMO,
2. runs the decoded Q script with :class:`qplayer.Runtime` against a
   :class:`QEnvironment` (HOST arrays, DGROUP globals, MEMO),
3. writes the updated ``PLAYER<race>.QM`` back to the sandbox and the dirty
   HOST arrays back to the game directory,
4. diffs the HOST directory against a snapshot taken before the race and
   converts the changes into ``PLAYER<race>.TRN`` orders with
   :mod:`trn_bridge` (including the messages The Q wrote to
   MESS.TMP/MESSPNT.TMP).

The game directory is the fresh per-turn staging copy; the sandbox is the
persistent work directory (the arena passes ``-k``).  Nothing is written
outside those two directories.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import time
import traceback
from pathlib import Path

try:  # package import (runner) and direct execution both work
    from . import environment as E
    from . import hostdata as H
    from . import qplayer as Q
    from . import trn_bridge as B
    from .builtins import EnvMemoAdapter, TheQBuiltins
except ImportError:  # pragma: no cover - direct execution
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from bots.tournament.theq_native import environment as E
    from bots.tournament.theq_native import hostdata as H
    from bots.tournament.theq_native import qplayer as Q
    from bots.tournament.theq_native import trn_bridge as B
    from bots.tournament.theq_native.builtins import (
        EnvMemoAdapter,
        TheQBuiltins,
    )

from vgap_bot.model import TrnCommand
from vgap_bot.trn import FIZZ_SIZE, write_trn
from vgap_bot.military import HULLS

#: The real Q script is proprietary and lives outside the repository.
DEFAULT_SCRIPT = "/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q"


class RunnerError(Exception):
    """A fatal configuration or runtime error."""


class _ClampedHost:
    """HOST accessor with Q.EXE's entity-operand validation quirks.

    Q's ``entity_accessor`` (0x34b4) prints an error and clamps an invalid
    entity index to the minimum (1) and an invalid field byte to 0 instead of
    aborting the running script.  Some Q script paths exercise that fallback
    after the first moving turn, so mirror it here.
    """

    def __init__(self, env):
        self.env = env

    def _clamp(self, kind: int, index: int, field: int):
        info = E.ENTITY_KINDS.get(kind)
        if info is None:
            return kind, index, field
        if not 1 <= index <= info.count:
            index = 1
        if not 0 <= field < info.record_size:
            field = 0
        return kind, index, field

    def read_entity(self, kind, index, field, sub, length):
        kind, index, field = self._clamp(kind, index, field)
        return self.env.read_entity(kind, index, field, sub, length)

    def write_entity(self, kind, index, field, sub, length, value):
        kind, index, field = self._clamp(kind, index, field)
        return self.env.write_entity(kind, index, field, sub, length, value)

    def next_entity(self, kind, start):
        return self.env.next_entity(kind, start)


def parse_races(spec: str) -> list[int]:
    """Parse ``1,2,10`` (commas; ``1-3`` ranges are accepted too)."""
    races: list[int] = []
    for chunk in spec.replace(" ", "").split(","):
        if not chunk:
            continue
        if "-" in chunk:
            low_text, _, high_text = chunk.partition("-")
            low, high = int(low_text), int(high_text)
            if high < low:
                raise RunnerError("empty race range %r" % chunk)
            values = range(low, high + 1)
        else:
            values = (int(chunk),)
        for race in values:
            if not 1 <= race <= E.MAX_RACES:
                raise RunnerError("race out of range 1..11: %d" % race)
            if race not in races:
                races.append(race)
    if not races:
        raise RunnerError("no races given")
    return races


def parse_seed(text: str | None):
    """``None`` -> deterministic default; ``time`` or an integer otherwise."""
    if text is None:
        return E.DEFAULT_SEED
    if text.lower() == "time":
        return "time"
    return int(text, 0)


def _qm_path(sandbox: Path, race: int) -> Path:
    return sandbox / ("PLAYER%d.QM" % race)


def _trn_path(sandbox: Path, race: int) -> Path:
    return sandbox / ("PLAYER%d.TRN" % race)


def _timestamp_for(game_dir: Path, race: int) -> tuple[bytes, int]:
    """TRN timestamp/time checksum from the race RST, else NEXTTURN.HST."""
    stamp = B._rst_stamp_and_checksum(game_dir, race)
    if stamp is not None:
        return stamp
    return B._turn_stamp(game_dir), 0


# Ship cargo field -> (TRN opcode, planet cargo opcode, planet field name).
# The planet opcode/value is the absolute "leave this much" declaration.
_SHIP_TO_PLANET = {
    "eleN": (B.CMD_FUEL, B.CMD_PLANET_N, "eleN"),
    "eleT": (B.CMD_CARGO_T, B.CMD_PLANET_T, "eleT"),
    "eleD": (B.CMD_CARGO_D, B.CMD_PLANET_D, "eleD"),
    "eleM": (B.CMD_CARGO_M, B.CMD_PLANET_M, "eleM"),
    "eleS": (B.CMD_CARGO_S, B.CMD_PLANET_SUPPLIES, "eleS"),
    "col": (B.CMD_COLONISTS, B.CMD_PLANET_COLONISTS, "eleC"),
    "cash": (B.CMD_CASH, B.CMD_PLANET_MONEY, "money"),
}

# Fuel first is wrong for colonizers; prefer colonists/supplies, then fuel.
_CARGO_ORDER = ("col", "eleS", "eleT", "eleD", "eleM", "eleN", "cash")


def _hull_spec(hull_id: int):
    try:
        return HULLS[hull_id] if not isinstance(HULLS, dict) else HULLS.get(hull_id)
    except Exception:
        return None


def _find_cmd(commands: list[TrnCommand], code: int, target: int):
    for cmd in commands:
        if cmd.code == code and cmd.target_id == target:
            return cmd
    return None


def _set_planet_long(commands: list[TrnCommand], code: int, target: int, value: int) -> None:
    cmd = _find_cmd(commands, code, target)
    if cmd is not None:
        commands.remove(cmd)
    commands.append(TrnCommand.long(code, target, max(0, int(value))))


def _balance_ship_cargo(result: B.BridgeResult, base: H.HostData, after: H.HostData,
                        race: int) -> None:
    """Emit safe ship cargo loads and balance them against source planets.

    Q is host-side and writes ship cargo directly into HOST.  The bridge
    default safe mode skips those changes because a naive absolute ship-cargo
    order would make PHost report the cargo as materialized and ignore the
    turn.  When a ship orbits one of its own planets, the same-race transfer
    is legal as a pair of absolute orders: the ship gets the cargo and the
    planet is reduced by the same amount.

    Only increases are emitted, and only when the source planet is owned by
    the same race and has enough stock.  Loads are capped by hull cargo/fuel
    room and by half the available planet stock so the paired planet order
    cannot overdraw (PHost may apply it before the ship-side transfer).
    """
    ships = base.array("ship")
    new_ships = after.array("ship")
    planets = base.array("planet")
    # planet field -> amount already reserved by previous ships this turn
    reserved: dict[tuple[int, str], int] = {}
    added: list[TrnCommand] = []
    fcoded: set[int] = set()

    for index in range(len(ships)):
        if B._field(ships, index, "pNum") != race:
            continue
        ship_id = B._field(ships, index, "ID")
        pos = base.planet_at(B._field(ships, index, "xShip"),
                             B._field(ships, index, "yShip"))
        if pos is None:
            continue
        planet_id = pos + 1
        pindex = planets.find_by_id(planet_id)
        if pindex is None or B._field(planets, pindex, "pNum") != race:
            continue

        spec = _hull_spec(B._field(ships, index, "hull"))
        capacity = spec.cargo if spec is not None else 1200
        tank = spec.fuel if spec is not None else 600
        hold = sum(B._field(ships, index, name)
                   for name in ("col", "eleS", "eleT", "eleD", "eleM"))

        for name in _CARGO_ORDER:
            before = B._field(ships, index, name)
            value = B._field(new_ships, index, name)
            if not isinstance(before, int) or not isinstance(value, int):
                continue
            if value <= before:
                continue
            ship_code, planet_code, planet_field = _SHIP_TO_PLANET[name]
            amount = value - before
            if name == "eleN":
                amount = min(amount, max(0, tank - before))
            else:
                amount = min(amount, max(0, capacity - hold))
            # Respect the bridge's own declaration (old minus PHost charges)
            # when present, so structures+load never overdraw the planet.
            existing = _find_cmd(result.commands, planet_code, planet_id)
            declared = (existing.long_param or 0) if existing is not None else                 B._field(planets, pindex, planet_field)
            available = declared - reserved.get((planet_id, planet_field), 0)
            # Keep at least half of the declared stock: PHost may dump the
            # planet order before applying the ship transfer.
            amount = min(amount, max(0, available // 2))
            if amount <= 0:
                continue

            reserved[(planet_id, planet_field)] = (
                reserved.get((planet_id, planet_field), 0) + amount
            )
            if name != "eleN":
                hold += amount
            added.append(TrnCommand.words(ship_code, ship_id, before + amount))
            if ship_id not in fcoded:
                fcode = B._field(planets, pindex, "fCode")
                # Replace any existing fcode order for this ship.
                result.commands = [
                    c for c in result.commands
                    if not (c.code == B.CMD_FCODE and c.target_id == ship_id)
                ]
                result.commands.insert(0, TrnCommand.chars(B.CMD_FCODE, ship_id, fcode))
                fcoded.add(ship_id)

    # Adjust planet declarations for the reserved cargo.
    for (planet_id, planet_field), amount in reserved.items():
        pindex = planets.find_by_id(planet_id)
        if pindex is None:
            continue
        planet_code = None
        for _n, (_sc, pc, pf) in _SHIP_TO_PLANET.items():
            if pf == planet_field:
                planet_code = pc
                break
        if planet_code is None:
            continue
        existing = _find_cmd(result.commands, planet_code, planet_id)
        if existing is not None:
            base_value = existing.long_param or 0
            result.commands.remove(existing)
        else:
            base_value = B._field(planets, pindex, planet_field)
        result.commands.append(
            TrnCommand.long(planet_code, planet_id, max(0, base_value - amount))
        )

    result.commands.extend(added)
    _emit_colonize_unloads(result, base, after, race)


def _emit_colonize_unloads(result: B.BridgeResult, base: H.HostData,
                           after: H.HostData, race: int) -> None:
    """Drop one clan on an unowned planet the ship orbits.

    Q colonizes by editing HOST directly.  In the arena we can only emit TRN
    orders, so when a colonist-carrying ship ends the turn orbiting an unowned
    planet we emit a small unload.  This is a best-effort bridge: it is only
    emitted when the ship actually carries colonists and no unload for that
    ship/planet was already emitted.
    """
    ships = base.array("ship")
    new_ships = after.array("ship")
    planets = base.array("planet")
    for index in range(len(ships)):
        if B._field(ships, index, "pNum") != race:
            continue
        ship_id = B._field(ships, index, "ID")
        pos = after.planet_at(B._field(new_ships, index, "xShip"),
                              B._field(new_ships, index, "yShip"))
        if pos is None:
            continue
        planet_id = pos + 1
        pindex = planets.find_by_id(planet_id)
        if pindex is None:
            continue
        owner = B._field(planets, pindex, "pNum")
        if owner != 0:
            continue
        # Need colonists on board (after Q's edits).
        col_after = B._field(new_ships, index, "col")
        if not isinstance(col_after, int) or col_after <= 0:
            continue
        # Don't duplicate an unload order.
        if _find_cmd(result.commands, B.CMD_UNLOAD, ship_id) is not None:
            continue
        mission = B._field(new_ships, index, "mission")
        # Mission 6 is PHost's own colonize+disassemble; leave it alone.
        if mission == 6:
            continue
        # Only unload when orbiting (same position already confirmed).
        # Emit a single clan - enough to found the colony.
        fcode = B._field(planets, pindex, "fCode")
        result.commands = [
            c for c in result.commands
            if not (c.code == B.CMD_FCODE and c.target_id == ship_id)
        ]
        result.commands.insert(0, TrnCommand.chars(B.CMD_FCODE, ship_id, fcode))
        result.commands.append(
            TrnCommand.words(B.CMD_UNLOAD, ship_id, 0, 0, 0, 0, 1, 0, planet_id)
        )
        # Adjust ship colonist order to leave col_after-1 on board.
        existing_col = _find_cmd(result.commands, B.CMD_COLONISTS, ship_id)
        if existing_col is not None:
            result.commands.remove(existing_col)
        result.commands.append(
            TrnCommand.words(B.CMD_COLONISTS, ship_id, max(0, col_after - 1))
        )


def _stage_qnames(game_dir: Path, script: Path) -> Path | None:
    """Make ``QNAMES.TXT`` available to builtin ``0x0e``.

    The Q reads ``QNAMES.TXT`` from its working directory, but the arena
    staging copy contains only the game files; the original file lives next
    to ``QPLAYER.Q``.  When the game directory has no ``QNAMES.TXT`` (any
    case) and the script's directory has one, copy it.  An existing file is
    never overwritten and a missing source is ignored.

    Only the text file is staged: ``0x0e`` parses it directly and does not
    use the ``QNAMES.QT`` index cache The Q may write next to it.
    """
    if H.find_file(game_dir, "QNAMES.TXT") is not None:
        return None
    source = script.parent / "QNAMES.TXT"
    if not source.is_file():
        return None
    target = game_dir / "QNAMES.TXT"
    target.write_bytes(source.read_bytes())
    return target


def _message_state(game_dir: Path):
    """Bytes of MESS.TMP/MESSPNT.TMP, or ``None`` when absent."""
    mess = H.find_file(game_dir, "MESS.TMP")
    pointer = H.find_file(game_dir, "MESSPNT.TMP")
    if mess is None or pointer is None:
        return None
    return mess.read_bytes(), pointer.read_bytes()


def _message_count(state) -> int:
    if state is None or len(state[1]) < 2:
        return 0
    count = struct.unpack_from("<H", state[1], 0)[0]
    return 0 if count & 0x8000 else count


def _new_messages(before, after, race: int) -> list:
    """Decode the messages appended since *before* into TRN message orders.

    The Q's MESSPNT.TMP is ``u16 count`` followed by 8-byte
    ``<written, addr, offset>`` records (verified against real Q output).
    ``hostdata.parse_messages`` expects the bare PHost record array, so the
    appended records are decoded here instead of relying on HostData.
    """
    if after is None:
        return []
    mess, pointer = after
    count = _message_count(after)
    old_count = _message_count(before)
    commands = []
    for index in range(old_count, count):
        position = 2 + index * 8
        if position + 8 > len(pointer):
            break
        written, recipient, offset = struct.unpack_from(
            "<HHI", pointer, position
        )
        start = max(offset - 1, 0)
        if written:
            raw = mess[start:start + written]
        else:
            raw = mess[start:]
        body = H._message_body(H.decode_message(raw))
        if not body:
            continue
        commands.append(TrnCommand.message(race, recipient, body))
    return commands


def _reset_race_state(env: E.QEnvironment, race: int, memo: Path) -> None:
    """Per-race reset (mirror of ``QEnvironment.begin_race``).

    ``begin_race`` loads ``PLAYER<race>.QM`` from the game directory, but in
    the arena the persistent QM state lives in the sandbox work directory,
    so the reset is repeated here with an explicit MEMO path.
    """
    env.select_race(race)
    env.globals[0x1805:0x1807] = b"\x00\x00"  # frame base
    env.globals[0x1997] = 0  # VStack pointer
    env.globals[0x1998] = 0
    env.globals[0x1AE4] = 0  # message address
    env.globals[0x00D9:0x00DC] = b"\x00\x00\x00"
    env.globals[0x00CB] = 0
    env.load_memo(memo)


def run_races(args: argparse.Namespace) -> int:
    game_dir = Path(args.game)
    sandbox = Path(args.sandbox)
    if not game_dir.is_dir():
        raise RunnerError("game directory not found: %s" % game_dir)
    sandbox.mkdir(parents=True, exist_ok=True)
    races = parse_races(args.races)

    script = Path(args.script or os.environ.get("THEQ_SCRIPT") or DEFAULT_SCRIPT)
    if not script.is_file():
        raise RunnerError(
            "Q script not found: %s (pass --script or set THEQ_SCRIPT)"
            % script
        )

    print("[theq] script: %s" % script, flush=True)
    staged = _stage_qnames(game_dir, script)
    if staged is not None:
        print(
            "[theq] staged QNAMES.TXT from %s" % (script.parent / "QNAMES.TXT"),
            flush=True,
        )
    module = Q.QPlayerModule.load(script)
    program = module.require_program()
    header = E.parse_module_header(module.data)
    print(
        "[theq] module: %r, %d memo pages, %d decoded instructions"
        % (header.title_text, header.memo_pages, len(program.instructions)),
        flush=True,
    )
    for race in races:
        if not header.allowed_races[race - 1]:
            raise RunnerError(
                "script %s is not for race %d (allowed: %s)"
                % (
                    script,
                    race,
                    ", ".join(
                        str(index)
                        for index, allowed in enumerate(
                            header.allowed_races, start=1
                        )
                        if allowed
                    ) or "none",
                )
            )

    seed = parse_seed(args.seed)
    env = E.QEnvironment(
        game_dir,
        module_data=module.data,
        race=races[0],
        registered=True,  # the arena uses the registered Q behaviour
        aggressive=True,
        seed=seed,
        allow_missing=args.allow_missing,
        warn=lambda text: print("[theq] warning: %s" % text, flush=True),
    )
    print(
        "[theq] races %s, seed %r, game %s, sandbox %s"
        % (",".join(str(race) for race in races), seed, game_dir, sandbox),
        flush=True,
    )

    total_started = time.monotonic()
    for race in races:
        race_started = time.monotonic()
        print("[theq] race %d: starting" % race, flush=True)
        # Snapshot before the race: the TRN carries only this race's edits.
        base = H.HostData.load(game_dir, allow_missing=args.allow_missing)
        messages_before = _message_state(game_dir)

        memo = _qm_path(sandbox, race)
        if not args.keep and memo.exists():
            memo.unlink()
        _reset_race_state(env, race, memo)

        provider = TheQBuiltins(
            env,
            players_dir=sandbox,
            message_sink=lambda text: print(text, flush=True),
        )
        runtime = Q.Runtime(
            memo=EnvMemoAdapter(env),
            host=_ClampedHost(env),
            builtins=provider,
            message_sink=lambda text: print(text, flush=True),
            max_steps=args.max_steps,
        )
        runtime.run(program)

        saved_memo = env.save_memo(memo)
        written = env.save_host(game_dir)
        for warning in env.warnings:
            print("[theq] warning: %s" % warning, flush=True)
        env.warnings.clear()

        after = H.HostData.load(game_dir, allow_missing=args.allow_missing)
        timestamp, checksum = _timestamp_for(game_dir, race)
        trn, result = B.build_trn(
            base,
            after,
            race,
            options=B.BridgeOptions(include_messages=False),
            timestamp=timestamp,
            time_checksum=checksum,
        )
        _balance_ship_cargo(result, base, after, race)
        trn = result.trn(timestamp=timestamp, time_checksum=checksum)
        messages = _new_messages(
            messages_before, _message_state(game_dir), race
        )
        trn.commands.extend(messages)
        trn_path = _trn_path(sandbox, race)
        if args.fizz:
            write_trn(trn_path, trn, fizz=args.fizz)
        else:
            write_trn(trn_path, trn, fizz=b"\x00" * FIZZ_SIZE)

        elapsed = time.monotonic() - race_started
        print(
            "[theq] race %d: done in %.2fs, %d step(s), memo %s, host %s, "
            "TRN %d order(s), %d message(s), %d skipped"
            % (
                race,
                elapsed,
                getattr(runtime, "_steps", 0),
                saved_memo.name if saved_memo else "unchanged",
                ", ".join(written) if written else "unchanged",
                len(trn.commands),
                len(messages),
                len(result.skipped),
            ),
            flush=True,
        )
        for note in result.notes:
            print("[theq] note: %s" % note, flush=True)

    print(
        "[theq] all races done in %.2fs"
        % (time.monotonic() - total_started),
        flush=True,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_theq_native",
        description=(
            "Run The Q 1.52 script natively and emit PHost TRN orders."
        ),
    )
    parser.add_argument("--game", required=True, metavar="DIR",
                        help="game directory with the HOST files")
    parser.add_argument("--races", required=True, metavar="LIST",
                        help="races to play, comma separated (e.g. 1,2,10)")
    parser.add_argument("--sandbox", required=True, metavar="DIR",
                        help="work directory for PLAYERn.QM and PLAYERn.TRN")
    parser.add_argument("-k", "--keep", action="store_true",
                        help="keep the existing PLAYERn.QM in the sandbox")
    parser.add_argument("--script", metavar="PATH",
                        help="Q script module (default: $THEQ_SCRIPT or %s)"
                        % DEFAULT_SCRIPT)
    parser.add_argument("--seed", metavar="VALUE",
                        help="RNG seed: an integer or 'time' "
                        "(default: the deterministic 12:00:00 seed)")
    parser.add_argument("--fizz", metavar="PATH",
                        help="FIZZ.BIN for the TRN footer "
                        "(default: a zeroed block)")
    parser.add_argument("--max-steps", type=int, default=10_000_000,
                        help="VM step limit per race (default: 10000000)")
    parser.add_argument("--allow-missing", action="store_true",
                        help="tolerate missing HOST files")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_races(args)
    except (RunnerError, E.QEnvironmentError, Q.QPlayerError, H.HostDataError,
            OSError) as error:
        print("[theq] error: %s" % error, file=sys.stderr, flush=True)
        return 1
    except Exception:  # noqa: BLE001 - report a traceback for unexpected bugs
        traceback.print_exc()
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
