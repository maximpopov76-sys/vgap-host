"""Command line entry point: ``python -m vgap_bot dump playerN.rst``."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from .military import MilitarySettings
from .player import PlayerBot
from .rst import parse_rst
from .trn import read_trn, trn_from_rst, write_trn


def _dump_rst(path: Path) -> int:
    rst = parse_rst(path)
    general = rst.general
    print(f"RST          : {path}")
    print(f"player       : {general.player}")
    print(f"turn         : {general.turn}")
    print(f"timestamp    : {general.date_text} {general.time_text}")
    print(f"time checksum: {general.time_checksum}")
    print(f"signature    : {rst.header.signature or '-'}")
    print(f"ships        : {len(rst.ships)}")
    print(f"planets      : {len(rst.planets)}")
    print(f"bases        : {len(rst.bases)}")
    print(f"targets      : {len(rst.targets)}")
    print(f"messages     : {len(rst.messages)}")
    print(f"VCRs         : {len(rst.vcrs)}")
    print(f"shipxy       : {len(rst.shipxy)}")
    if rst.kore is not None:
        print(f"kore bytes   : {len(rst.kore)}")
    if rst.leech is not None:
        print(f"leech bytes  : {len(rst.leech)}")
    return 0


def _dump_trn(path: Path) -> int:
    trn = read_trn(path)
    print(f"TRN          : {path}")
    print(f"player       : {trn.header.player}")
    print(f"commands     : {len(trn.commands)}")
    print(f"timestamp    : {trn.header.date_text} {trn.header.time_text}")
    print(f"time checksum: {trn.header.time_checksum}")
    print(f"checksum     : {trn.footer.checksum}")
    print(f"extra bytes  : {len(trn.extra)}")
    for index, command in enumerate(trn.commands, 1):
        print(
            f"  {index:3d}  ${command.code:02X}  id={command.target_id:<5d} "
            f"payload={len(command.payload)}"
        )
    return 0


def _make_trn(rst_path: Path, trn_path: Path, fizz: Path | None) -> int:
    rst = parse_rst(rst_path)
    trn = trn_from_rst(rst)
    write_trn(trn_path, trn, fizz_path=fizz)
    print(
        f"written {trn_path}: player {trn.header.player}, "
        f"{len(trn.commands)} commands, checksum {trn.footer.checksum}"
    )
    return 0


def _parse_allies(value: str) -> frozenset[int]:
    """``1,2,5`` -> ``frozenset({1, 2, 5})`` for the ``--allies`` option."""
    allies: set[int] = set()
    for token in value.replace(";", ",").replace(" ", ",").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            race = int(token)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                f"bad ally race {token!r}"
            ) from exc
        if not 1 <= race <= 11:
            raise argparse.ArgumentTypeError(
                f"ally race outside 1..11: {race}"
            )
        allies.add(race)
    return frozenset(allies)


def _apply_intent_mode(value: str | None) -> None:
    """Export the CLI ``--intent-mode`` override for the planner.

    ``military._intent_mode`` gives ``VGAP_INTENT_MODE`` precedence over
    ``MilitarySettings.intent_mode`` (the arena sets the env), so the CLI
    flag is written to the environment: CLI > env > default ``off``.
    ``None`` (flag omitted) leaves the environment untouched.
    """
    if value is not None:
        os.environ["VGAP_INTENT_MODE"] = value


def _play(
    rst_path: Path,
    trn_path: Path,
    fizz: Path | None,
    *,
    build_ships: bool = True,
    allies: frozenset[int] = frozenset(),
    decisions_dir: Path | None = Path("bot-logs"),
    intent_mode: str | None = None,
    playbook_mode: str | None = None,
    playbook_bundle: Path | None = None,
    playbook_rules: str | None = None,
) -> int:
    _apply_intent_mode(intent_mode)
    settings = MilitarySettings(build_ships=build_ships, allies=allies)
    trn = PlayerBot(
        military_settings=settings,
        decisions_dir=decisions_dir,
        playbook_mode=playbook_mode,
        playbook_bundle=playbook_bundle,
        playbook_rules=playbook_rules,
    ).play_file(rst_path, trn_path, fizz_path=fizz)
    print(
        f"played {rst_path} -> {trn_path}: player {trn.header.player}, "
        f"{len(trn.commands)} commands, checksum {trn.footer.checksum}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vgap_bot", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    dump = sub.add_parser("dump", help="print a summary of an RST or TRN")
    dump.add_argument("file", type=Path)

    make = sub.add_parser("make-trn", help="build a no-op TRN from an RST")
    make.add_argument("rst", type=Path)
    make.add_argument("trn", type=Path)
    make.add_argument("--fizz", type=Path, default=None)

    play = sub.add_parser("play", help="play one turn (economy + military) from an RST")
    play.add_argument("rst", type=Path)
    play.add_argument("trn", type=Path)
    play.add_argument("--fizz", type=Path, default=None)
    play.add_argument(
        "--no-ship-builds",
        dest="ship_builds",
        action="store_false",
        help="do not order warship construction (PBP games reject builds)",
    )
    play.add_argument(
        "--allies",
        type=_parse_allies,
        default=frozenset(),
        help=(
            "comma-separated teammate races, e.g. 1,2,5 (default: none, "
            "single-player behaviour)"
        ),
    )
    play.add_argument(
        "--decisions-dir",
        type=Path,
        default=Path("bot-logs"),
        help="where to write the per-command decision log "
        "(default: bot-logs)",
    )
    play.add_argument(
        "--no-decisions",
        dest="decisions",
        action="store_false",
        help="do not write the decision log",
    )
    play.add_argument(
        "--intent-mode",
        choices=("off", "shadow", "enforce"),
        default=None,
        help=(
            "TaskLedger rollout mode (default: $VGAP_INTENT_MODE or off): "
            "off keeps the old planner, shadow writes the ledger and "
            "Decision.task without changing commands, enforce lets the "
            "ledger reconcile the final tasks; the flag wins over the env"
        ),
    )
    play.add_argument(
        "--playbook-mode",
        choices=("off", "shadow", "enforce"),
        default=None,
        help=(
            "StrategyPlaybook rollout mode (default: $VGAP_PLAYBOOK_MODE "
            "or off): shadow logs what the rules would do without changing "
            "any order, enforce applies the whitelisted policy targets "
            "before planning; the flag wins over the env"
        ),
    )
    play.add_argument(
        "--playbook-bundle",
        type=Path,
        default=None,
        help=(
            "playbook corpus for shadow/enforce mode (default: "
            "$VGAP_PLAYBOOK_BUNDLE or the repository playbooks-v0.json)"
        ),
    )
    play.add_argument(
        "--playbook-rules",
        default=None,
        help=(
            "rule-level allowlist for enforce mode: comma/semicolon "
            "separated rule ids and fnmatch patterns, e.g. "
            "PB-GEN-LOG-003,PB-GEN-DEF-* (default: $VGAP_PLAYBOOK_RULES "
            "or all rules)"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "dump":
        suffix = args.file.suffix.lower()
        if suffix == ".rst":
            return _dump_rst(args.file)
        if suffix == ".trn":
            return _dump_trn(args.file)
        raise SystemExit(f"unknown file type: {args.file.suffix}")
    if args.command == "make-trn":
        return _make_trn(args.rst, args.trn, args.fizz)
    if args.command == "play":
        return _play(
            args.rst,
            args.trn,
            args.fizz,
            build_ships=args.ship_builds,
            allies=args.allies,
            decisions_dir=args.decisions_dir if args.decisions else None,
            intent_mode=args.intent_mode,
            playbook_mode=args.playbook_mode,
            playbook_bundle=args.playbook_bundle,
            playbook_rules=args.playbook_rules,
        )
    raise SystemExit(f"unknown command: {args.command}")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
