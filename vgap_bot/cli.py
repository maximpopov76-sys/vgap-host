"""Command line entry point: ``python -m vgap_bot dump playerN.rst``."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import sys
import traceback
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


_PLAYER_RST_RE = re.compile(r"^player(\d+)\.rst$", re.IGNORECASE)


def _parse_race_list(value: str) -> tuple[int, ...]:
    """``1,2,5`` (or ``1-3`` ranges) -> sorted unique race tuple."""
    races: set[int] = set()
    for token in value.replace(";", ",").replace(" ", ",").split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            low_text, high_text = token.split("-", 1)
            try:
                low, high = int(low_text), int(high_text)
            except ValueError as exc:
                raise argparse.ArgumentTypeError(
                    f"bad race range {token!r}"
                ) from exc
            if low > high:
                raise argparse.ArgumentTypeError(
                    f"race range is reversed: {token!r}"
                )
            races.update(range(low, high + 1))
        else:
            try:
                races.add(int(token))
            except ValueError as exc:
                raise argparse.ArgumentTypeError(
                    f"bad race {token!r}"
                ) from exc
    if not races:
        raise argparse.ArgumentTypeError("no races selected")
    bad = sorted(race for race in races if not 1 <= race <= 11)
    if bad:
        raise argparse.ArgumentTypeError(f"races outside 1..11: {bad}")
    return tuple(sorted(races))


def _parse_workers(value: str) -> int:
    try:
        workers = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"bad worker count {value!r}"
        ) from exc
    if workers < 0:
        raise argparse.ArgumentTypeError("--workers must be >= 0 (0 = auto)")
    return workers


def _race_rst_map(in_dir: Path) -> dict[int, Path]:
    found: dict[int, Path] = {}
    if Path(in_dir).is_dir():
        for entry in Path(in_dir).iterdir():
            match = _PLAYER_RST_RE.match(entry.name)
            if match and entry.is_file():
                found[int(match.group(1))] = entry
    return found


def _worker_count(workers: int, races: int) -> int:
    """``0`` = auto: one worker per race, capped by ``os.cpu_count()``."""
    if races <= 1:
        return 1
    if workers == 0:
        return max(1, min(os.cpu_count() or 1, races))
    return max(1, min(workers, races))


def _restore_sequential_index(
    decisions_dir: Path, in_dir: Path, races: tuple[int, ...]
) -> None:
    """Reproduce the old per-race loop's final ``index.md``.

    Every race writes the whole-turn index; running the races one after the
    other made the highest race the last writer.  A pool finishes in any
    order, so the index is rebuilt from that race: the artifact stays
    deterministic and identical to the old CLI loop, and the per-race
    ``raceN.jsonl``/``raceN.md`` files are never touched.
    """
    import json  # noqa: PLC0415 - only the play-many path needs it

    from .decisions import Decision, DecisionLog  # noqa: PLC0415

    game_dir = Path(decisions_dir) / Path(in_dir).name
    last = max(races)
    for turn_dir in sorted(game_dir.glob("turn*")):
        source = turn_dir / f"race{last}.jsonl"
        if not source.is_file():
            continue
        records = [
            Decision(**json.loads(line))
            for line in source.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not records:
            continue
        (turn_dir / "index.md").write_text(
            DecisionLog._index(records[0].turn, {last: records}),
            encoding="utf-8",
        )


def _play_many_one(job: dict) -> tuple[int, int, str]:
    """Worker entry: play one race and capture its output for ordered logs.

    The job only holds picklable values; with the ``fork`` start method the
    already imported modules (and their read-only DAT/profile caches) are
    inherited from the parent instead of being loaded again.
    """
    buffer = io.StringIO()
    code = 1
    try:
        with contextlib.redirect_stdout(buffer):
            code = _play(
                job["rst"],
                job["trn"],
                job["fizz"],
                build_ships=job["build_ships"],
                allies=job["allies"],
                decisions_dir=job["decisions_dir"],
                intent_mode=job["intent_mode"],
                playbook_mode=job["playbook_mode"],
                playbook_bundle=job["playbook_bundle"],
                playbook_rules=job["playbook_rules"],
            )
    except Exception:  # noqa: BLE001 - reported as a failed race
        code = -1
        buffer.write(traceback.format_exc())
    return job["race"], code, buffer.getvalue()


def _play_many(
    in_dir: Path,
    out_dir: Path,
    *,
    races: tuple[int, ...] | None = None,
    fizz: Path | None,
    build_ships: bool = True,
    allies: frozenset[int] = frozenset(),
    decisions_dir: Path | None = Path("bot-logs"),
    intent_mode: str | None = None,
    playbook_mode: str | None = None,
    playbook_bundle: Path | None = None,
    playbook_rules: str | None = None,
    workers: int = 0,
) -> int:
    """Play every race of one turn in one process (``play-many``).

    The parent imports the bot once, then a forked process pool runs one
    :class:`~vgap_bot.player.PlayerBot` per race.  ``workers=1`` runs the
    races sequentially in this process; ``workers=0`` picks
    ``min(os.cpu_count(), len(races))``.  Each race keeps its own RST/TRN
    and its own decision files (``raceN.jsonl``), so the per-race state
    files never mix.  Results are reported in race order and the exit code
    is non-zero when any race failed.
    """
    # Export the CLI intent-mode override before the fork so the children
    # inherit it; _play applies it again harmlessly in the worker.
    _apply_intent_mode(intent_mode)
    in_dir = Path(in_dir)
    out_dir = Path(out_dir)
    available = _race_rst_map(in_dir)
    if races is None:
        races = tuple(sorted(available))
    races = tuple(sorted({int(race) for race in races}))
    if not races:
        print(f"play-many: no player*.rst in {in_dir}", file=sys.stderr)
        return 2
    missing = [race for race in races if race not in available]
    if missing:
        print(
            f"play-many: missing playerN.rst for race(s) {missing} in {in_dir}",
            file=sys.stderr,
        )
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    if decisions_dir is not None:
        Path(decisions_dir).mkdir(parents=True, exist_ok=True)
    jobs = [
        {
            "race": race,
            "rst": available[race],
            "trn": out_dir / f"player{race}.trn",
            "fizz": fizz,
            "build_ships": build_ships,
            "allies": allies,
            "decisions_dir": decisions_dir,
            "intent_mode": intent_mode,
            "playbook_mode": playbook_mode,
            "playbook_bundle": playbook_bundle,
            "playbook_rules": playbook_rules,
        }
        for race in races
    ]
    count = _worker_count(workers, len(jobs))
    if count == 1:
        results = [_play_many_one(job) for job in jobs]
    else:
        # Imported lazily: a plain ``play`` must not pay for the pool.
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        try:
            mp_context = multiprocessing.get_context("fork")
        except ValueError:  # pragma: no cover - non-POSIX fallback
            mp_context = multiprocessing.get_context()
        try:
            with ProcessPoolExecutor(
                max_workers=count, mp_context=mp_context
            ) as pool:
                # map() yields in job order: the log stays deterministic even
                # though the races finish in any order.
                results = list(pool.map(_play_many_one, jobs))
        except Exception as exc:  # noqa: BLE001 - e.g. a crashed worker
            print(f"play-many: worker pool failed: {exc}", file=sys.stderr)
            return 1
    failed: list[int] = []
    for race, code, output in results:
        text = (output or "").strip()
        if text:
            print(text)
        elif code == 0:
            print(f"played race {race}")
        if code != 0:
            failed.append(race)
    if failed:
        print(f"play-many: failed race(s) {failed}", file=sys.stderr)
        return 1
    if decisions_dir is not None:
        _restore_sequential_index(Path(decisions_dir), in_dir, races)
    return 0


def _add_play_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--fizz", type=Path, default=None)
    parser.add_argument(
        "--no-ship-builds",
        dest="ship_builds",
        action="store_false",
        help="do not order warship construction (PBP games reject builds)",
    )
    parser.add_argument(
        "--allies",
        type=_parse_allies,
        default=frozenset(),
        help=(
            "comma-separated teammate races, e.g. 1,2,5 (default: none, "
            "single-player behaviour)"
        ),
    )
    parser.add_argument(
        "--decisions-dir",
        type=Path,
        default=Path("bot-logs"),
        help="where to write the per-command decision log "
        "(default: bot-logs)",
    )
    parser.add_argument(
        "--no-decisions",
        dest="decisions",
        action="store_false",
        help="do not write the decision log",
    )
    parser.add_argument(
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
    parser.add_argument(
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
    parser.add_argument(
        "--playbook-bundle",
        type=Path,
        default=None,
        help=(
            "playbook corpus for shadow/enforce mode (default: "
            "$VGAP_PLAYBOOK_BUNDLE or the repository playbooks-v0.json)"
        ),
    )
    parser.add_argument(
        "--playbook-rules",
        default=None,
        help=(
            "rule-level allowlist for enforce mode: comma/semicolon "
            "separated rule ids and fnmatch patterns, e.g. "
            "PB-GEN-LOG-003,PB-GEN-DEF-* (default: $VGAP_PLAYBOOK_RULES "
            "or all rules)"
        ),
    )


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
    _add_play_options(play)

    many = sub.add_parser(
        "play-many",
        help="play several races of one turn in one process",
    )
    many.add_argument(
        "--in-dir",
        type=Path,
        required=True,
        help="staged directory with playerN.rst and the game DAT files",
    )
    many.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="directory for the written playerN.trn files",
    )
    many.add_argument(
        "--races",
        type=_parse_race_list,
        default=None,
        help=(
            "races to play, e.g. 1,2,5 or 1-6 (default: every player*.rst "
            "found in --in-dir)"
        ),
    )
    many.add_argument(
        "--workers",
        type=_parse_workers,
        default=0,
        help=(
            "worker processes (default 0 = auto: min(cpu_count, races); "
            "1 runs the races sequentially in this process)"
        ),
    )
    _add_play_options(many)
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
    if args.command == "play-many":
        return _play_many(
            args.in_dir,
            args.out_dir,
            races=args.races,
            fizz=args.fizz,
            build_ships=args.ship_builds,
            allies=args.allies,
            decisions_dir=args.decisions_dir if args.decisions else None,
            intent_mode=args.intent_mode,
            playbook_mode=args.playbook_mode,
            playbook_bundle=args.playbook_bundle,
            playbook_rules=args.playbook_rules,
            workers=args.workers,
        )
    raise SystemExit(f"unknown command: {args.command}")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
