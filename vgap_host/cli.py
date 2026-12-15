"""Command-line interface for the Linux VGA Planets host runner."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__, formats as F
from .config import HostConfig
from .logging_utils import get_logger
from .master import create_universe
from .phost import PhostEngine, PhostError, format_status
from .validate import validate_game


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vgap-host",
        description="Create and run VGA Planets games on Linux (native PHost backend).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--log", default="host_vgap.log", help="append-only progress log")
    parser.add_argument("-v", "--verbose", action="store_true")

    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="master a new universe")
    create.add_argument("--dir", required=True, type=Path, help="game directory")
    create.add_argument("--seed", type=int, default=1)
    create.add_argument("--races", type=int, default=F.MAX_RACE_NUMBER, choices=range(1, 12))
    create.add_argument("--planets-per-race", type=int, default=5)
    create.add_argument("--force", action="store_true", help="overwrite existing game directory")

    run = sub.add_parser("run-turns", help="run one or more turns with PHost")
    run.add_argument("--dir", required=True, type=Path)
    run.add_argument("--turns", type=int, default=1)
    run.add_argument("--phost", type=Path, default=None, help="custom PHost executable")

    status = sub.add_parser("status", help="show turn number and file sizes")
    status.add_argument("--dir", required=True, type=Path)

    check = sub.add_parser("check", help="validate a hosted game directory")
    check.add_argument("--dir", required=True, type=Path)
    check.add_argument("--expect-turn", type=int, default=None)

    verify = sub.add_parser("verify", help="create a universe and run N turns end-to-end")
    verify.add_argument("--dir", type=Path, default=None, help="verification directory")
    verify.add_argument("--turns", type=int, default=10)
    verify.add_argument("--seed", type=int, default=42)

    games = sub.add_parser("games", help="list games from an old VGAP.INI")
    games.add_argument("--ini", type=Path, default=Path("VGAP.ini"))

    return parser


def _create(args, logger) -> int:
    logger.info("mastering universe in %s (seed=%d, races=%d)", args.dir, args.seed, args.races)
    info = create_universe(
        args.dir,
        seed=args.seed,
        races=args.races,
        planets_per_race=args.planets_per_race,
        force=args.force,
    )
    logger.info("universe created: %s", info)
    for name in ("pdata.hst", "bdata.hst", "ship.hst", "mines.hst", "gen.hst"):
        path = info.game_dir / name
        logger.info("  %-12s %8d bytes", name, path.stat().st_size)
    return 0


def _run(args, logger) -> int:
    engine = PhostEngine(args.dir, executable=args.phost)
    logger.info("starting PHost: dir=%s turns=%d", args.dir, args.turns)
    results = engine.run_turns(args.turns, logger=logger)
    logger.info("finished %d turn(s); last turn=%d", len(results), results[-1].turn)
    return 0


def _verify(args, logger) -> int:
    base = args.dir
    tmp = None
    if base is None:
        tmp = tempfile.TemporaryDirectory(prefix="vgap_verify_")
        base = Path(tmp.name)
    try:
        logger.info("VERIFY: creating universe in %s", base)
        create_universe(base, seed=args.seed, force=True)
        engine = PhostEngine(base)
        logger.info("VERIFY: initial turn=%d", engine.current_turn())
        logger.info("VERIFY: running %d turns", args.turns)
        engine.run_turns(args.turns, logger=logger)
        result = validate_game(base, expected_turn=args.turns)
        if result.ok:
            logger.info(
                "VERIFY: PASS turn=%d, checked %d files in %s",
                result.turn, result.files_checked, base,
            )
            print(f"PASS: universe in {base} advanced to turn {result.turn}")
            return 0
        logger.error("VERIFY: FAIL %s", "; ".join(result.problems))
        for problem in result.problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    finally:
        if tmp is not None:
            tmp.cleanup()


def _status(args, logger) -> int:
    print(format_status(args.dir))
    logger.debug("status requested for %s", args.dir)
    return 0


def _check(args, logger) -> int:
    result = validate_game(args.dir, expected_turn=args.expect_turn)
    if result.ok:
        print(f"OK: turn={result.turn}, files checked={result.files_checked}")
        logger.info("check OK: turn=%d files=%d", result.turn, result.files_checked)
        return 0
    for problem in result.problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    logger.error("check failed: %s", "; ".join(result.problems))
    return 1


def _games(args, logger) -> int:
    cfg = HostConfig(args.ini)
    entries = cfg.games()
    if not entries:
        print(f"No games found in {args.ini}")
        return 1
    for entry in entries:
        print(f"{entry.name:20} race={entry.race:2} game={entry.game_dir} host={entry.host_dir}")
    logger.info("listed %d games from %s", len(entries), args.ini)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logger = get_logger(args.log, verbose=args.verbose)

    try:
        if args.command == "create":
            return _create(args, logger)
        if args.command == "run-turns":
            return _run(args, logger)
        if args.command == "verify":
            return _verify(args, logger)
        if args.command == "status":
            return _status(args, logger)
        if args.command == "check":
            return _check(args, logger)
        if args.command == "games":
            return _games(args, logger)
    except (PhostError, FileExistsError, FileNotFoundError, ValueError) as exc:
        logger.error("%s", exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    parser.error("unknown command")
    return 2
