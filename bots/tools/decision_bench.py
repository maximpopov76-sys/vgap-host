#!/usr/bin/env python3
"""CLI for the decision bench (``vgap_bot.decision_bench``).

Usage::

    python -m bots.tools.decision_bench list
    python -m bots.tools.decision_bench run [--scenario ID ...] [--suite basic]
    python -m bots.tools.decision_bench ladder [--seed 123]
        [--turns 20] [--out arena/matches/mini-stand] [--json PATH]
    python -m bots.tools.decision_bench show --progress [--out DIR]
    python -m bots.tools.decision_bench show <scenario-id>

The CLI only parses arguments, calls the bench and writes the report files;
scenario building, expectation checking and the ladder itself live in
``vgap_bot.decision_bench``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vgap_bot.decision_bench import (
    BASIC_SCENARIOS,
    run_ladder,
    run_suite,
    scenario_markdown,
)

__all__ = ["build_parser", "main"]

#: Default artifact directory (same default as the ladder).
DEFAULT_OUT = Path("arena/matches/mini-stand")


# ---------------------------------------------------------------------------
# Small writers
# ---------------------------------------------------------------------------
def _write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, data: dict) -> None:
    _write(
        path,
        json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
    )


def _short_description(text: str, limit: int = 100) -> str:
    collapsed = " ".join(str(text).split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[:limit].rsplit(" ", 1)[0]
    return (cut or collapsed[:limit]) + "..."


def _format_value(value) -> str:
    if isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
        return "; ".join(items) if items else "-"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, default=str)
    return "-" if value is None else str(value)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def _cmd_list(args) -> int:
    for scenario_id, scenario in BASIC_SCENARIOS.items():
        print(
            f"{scenario_id}: "
            f"{_short_description(scenario.description)}"
        )
    print()
    print(f"Всего сценариев: {len(BASIC_SCENARIOS)}")
    return 0


def _cmd_run(args) -> int:
    suite_name = args.suite or "basic"
    if suite_name != "basic":
        print(
            f"error: неизвестный suite {suite_name!r} "
            "(доступен только 'basic')",
            file=sys.stderr,
        )
        return 2
    scenarios = BASIC_SCENARIOS
    if args.scenarios:
        selected = {}
        for scenario_id in args.scenarios:
            if scenario_id not in BASIC_SCENARIOS:
                print(
                    f"error: неизвестный сценарий {scenario_id!r}",
                    file=sys.stderr,
                )
                return 2
            selected[scenario_id] = BASIC_SCENARIOS[scenario_id]
        scenarios = selected
    try:
        report = run_suite(suite_name, scenarios)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    text = report.render_markdown()
    sys.stdout.write(text)
    out = Path(args.out)
    _write(out / "runs" / "latest.md", text)
    _write_json(out / "runs" / "latest.json", report.to_dict())
    if args.json_path is not None:
        _write_json(Path(args.json_path), report.to_dict())
    return 1 if report.failed else 0


def _cmd_ladder(args) -> int:
    try:
        report = run_ladder(
            seed=args.seed,
            max_turns=args.turns,
            out_dir=Path(args.out),
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    text = report.render_markdown()
    sys.stdout.write(text)
    out = Path(args.out)
    _write(out / "runs" / "latest-ladder.md", text)
    _write_json(out / "runs" / "latest-ladder.json", report.to_dict())
    if args.json_path is not None:
        _write_json(Path(args.json_path), report.to_dict())
    return 1 if str(report.gate).startswith("blocked") else 0


def _show_progress(out: Path) -> int:
    path = Path(out) / "progress.json"
    if not path.is_file():
        print(f"error: нет файла прогресса {path}", file=sys.stderr)
        return 1
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"error: не читается {path}: {exc}", file=sys.stderr)
        return 1
    if not isinstance(data, dict):
        print(f"error: {path} не содержит JSON-объект", file=sys.stderr)
        return 1
    print(f"gate: {data.get('gate', '?')}")
    print(f"current_turn: {data.get('current_turn', '?')}")
    print(f"passed_turns: {data.get('passed_turns', '?')}")
    last_turn = data.get("last_turn") or {}
    if not last_turn:
        print("last_turn: нет данных")
        return 0
    print(
        f"last_turn: ход {last_turn.get('turn', '?')}, "
        f"статус {last_turn.get('status', '?')}"
    )
    for key, value in last_turn.items():
        if key in ("turn", "status"):
            continue
        print(f"  {key}: {_format_value(value)}")
    return 0


def _cmd_show(args) -> int:
    if args.progress:
        return _show_progress(Path(args.out))
    if not args.scenario_id:
        print(
            "error: нужен <scenario-id> или --progress",
            file=sys.stderr,
        )
        return 2
    scenario = BASIC_SCENARIOS.get(args.scenario_id)
    if scenario is None:
        print(
            f"error: неизвестный сценарий {args.scenario_id!r} "
            f"(известные: {', '.join(BASIC_SCENARIOS)})",
            file=sys.stderr,
        )
        return 2
    sys.stdout.write(scenario_markdown(scenario))
    return 0


# ---------------------------------------------------------------------------
# Parser / entry point
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.decision_bench",
        description=(
            "Decision bench: list/run scenarios, inspect progress and "
            "play the mini stand ladder."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "list",
        help="list the basic scenarios",
    )

    run = sub.add_parser(
        "run",
        help="run scenarios and write the markdown/JSON report",
    )
    run.add_argument(
        "--scenario",
        action="append",
        default=[],
        dest="scenarios",
        metavar="ID",
        help="scenario id (repeatable); default: the whole basic suite",
    )
    run.add_argument(
        "--suite",
        default=None,
        metavar="NAME",
        help="suite name (only 'basic' exists)",
    )
    run.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        metavar="DIR",
        help=f"artifact directory (default: {DEFAULT_OUT})",
    )
    run.add_argument(
        "--json",
        type=Path,
        default=None,
        dest="json_path",
        metavar="PATH",
        help="extra JSON copy of the report",
    )

    ladder = sub.add_parser(
        "ladder",
        help="play the mini stand ladder (all 11 races, at most 20 turns)",
    )
    ladder.add_argument("--seed", type=int, default=123)
    ladder.add_argument(
        "--turns",
        type=int,
        default=20,
        help="maximum turns (the bench caps it at 20)",
    )
    ladder.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        metavar="DIR",
        help=f"artifact directory (default: {DEFAULT_OUT})",
    )
    ladder.add_argument(
        "--json",
        type=Path,
        default=None,
        dest="json_path",
        metavar="PATH",
        help="extra JSON copy of the report",
    )

    show = sub.add_parser(
        "show",
        help="show a scenario or the ladder progress",
    )
    show.add_argument(
        "scenario_id",
        nargs="?",
        metavar="SCENARIO-ID",
        help="scenario id from the basic suite",
    )
    show.add_argument(
        "--progress",
        action="store_true",
        help="read <out>/progress.json instead of a scenario",
    )
    show.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        metavar="DIR",
        help=f"artifact directory (default: {DEFAULT_OUT})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list":
        return _cmd_list(args)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "ladder":
        return _cmd_ladder(args)
    if args.command == "show":
        return _cmd_show(args)
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
