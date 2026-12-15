#!/usr/bin/env python3
"""One decision report per race of an arena match.

The bot writes a JSONL decision log per race and turn (see
``bots/DECISION-LOG.md``): hundreds of small files per match.  An analysis
subagent should not have to open them one by one, so this tool merges every
turn of one race into a single ``reports/raceN.md``:

* aggregate counts (commands, rule sources, confidence);
* the suspicious patterns from :mod:`bots.tools.analyze_decisions`;
* every action/justification pair, grouped by turn.

Only the races the bot played are reported: Romulus writes no decision logs,
so there is nothing to analyse on the opponent seat.

Usage::

    python -m bots.tools.race_reports arena/matches/<match-id>
    python -m bots.tools.race_reports arena/matches/<match-id> --races 2,5
    python -m bots.tools.race_reports <decisions-dir> --out-dir /tmp/reports
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/tools/race_reports.py``
    sys.path.insert(0, str(ROOT))

from bots.tools.analyze_decisions import analyze, load_records  # noqa: E402
from bots.tools.bot_metrics import parse_races  # noqa: E402

__all__ = [
    "SEAT",
    "build_reports",
    "decisions_root",
    "load_race",
    "main",
    "race_files",
    "render_race_report",
]

#: Seat whose decision logs are analysed (the mp bot; Romulus writes none).
SEAT = "mp"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def decisions_root(source: Path) -> Path:
    """The directory holding ``turnNNN/raceN.jsonl`` for the mp seat."""
    source = Path(source)
    if (source / "logs" / "decisions" / SEAT).is_dir():
        return source / "logs" / "decisions" / SEAT
    if source.name == SEAT and any(source.glob("turn*")):
        return source
    if any(source.glob("turn*")):
        return source
    raise FileNotFoundError(f"no decision logs under {source}")


def race_files(root: Path, race: int) -> list[Path]:
    """Every ``raceN.jsonl`` of one race, in turn order.

    The bot nests its logs (``turnNNN/in/turnNNN/raceN.jsonl``), so the
    search is recursive rather than one fixed level deep.
    """
    return sorted(Path(root).rglob(f"race{int(race)}.jsonl"))


def load_race(root: Path, race: int):
    """Read one race's records; returns ``(records, errors, files)``."""
    files = race_files(root, race)
    records, errors = load_records(files)
    return records, errors, files


def _played_races(source: Path) -> tuple[int, ...]:
    match = _read_json(Path(source) / "match.json") or {}
    races = (match.get("races") or {}).get("mp")
    if races:
        return tuple(sorted(int(race) for race in races))
    root = decisions_root(source)
    found = {
        int(path.stem[len("race"):])
        for path in root.rglob("race*.jsonl")
        if path.stem.startswith("race") and path.stem[len("race"):].isdigit()
    }
    return tuple(sorted(found))


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def _one_line(value) -> str:
    return " ".join(str(value or "").split())


def _actor(record: dict) -> str:
    actor = record.get("actor") or {}
    kind = actor.get("kind") or "?"
    identifier = actor.get("id")
    return f"{kind}#{identifier}" if identifier is not None else str(kind)


def _command(record: dict) -> str:
    command = record.get("command") or {}
    name = command.get("name") or command.get("code") or "?"
    value = command.get("value")
    return f"{name}={value}" if value is not None else str(name)


def _alternatives(record: dict) -> str:
    parts = []
    for alternative in record.get("alternatives") or []:
        if not isinstance(alternative, dict):
            continue
        option = alternative.get("option") or alternative.get("name") or "?"
        why = _one_line(alternative.get("why_not") or alternative.get("reason"))
        parts.append(f"{option} ({why})" if why else str(option))
    return "; ".join(parts)


def _decision_line(record: dict) -> str:
    summary = _one_line(record.get("summary"))
    reason = _one_line(record.get("reason"))
    refs = ", ".join(str(ref) for ref in record.get("rule_ref") or [])
    confidence = record.get("confidence")
    confidence_text = (
        f"conf {float(confidence):.2f}" if isinstance(confidence, (int, float)) else ""
    )
    alternatives = _alternatives(record)
    extras = [
        part
        for part in (
            f"refs: {refs}" if refs else "",
            confidence_text,
            f"alt: {alternatives}" if alternatives else "",
        )
        if part
    ]
    line = f"- **{_actor(record)}** `{_command(record)}`"
    if summary:
        line += f" «{summary}»"
    if reason:
        line += f" — {reason}"
    if extras:
        line += " · " + " · ".join(extras)
    return line


def _rule_prefix(reference) -> str:
    text = str(reference or "")
    return text.split(":", 1)[0] if ":" in text else "?"


def _finding_block(report, examples: int) -> list[str]:
    lines: list[str] = []
    for finding in report.findings:
        if not finding.count:
            continue
        lines.append(
            f"- **[{finding.severity}] {finding.title}** ×{finding.count}"
            + (f" — {finding.summary}" if finding.summary else "")
        )
        for example in (finding.examples or [])[:examples]:
            if not isinstance(example, dict):
                continue
            turn = example.get("turn")
            actor = example.get("actor") or {}
            label = (
                f"T{int(turn):03d} " if isinstance(turn, int) else ""
            ) + f"{actor.get('kind', '?')}#{actor.get('id')}"
            command = example.get("command") or {}
            summary = _one_line(example.get("summary"))
            conf = example.get("confidence")
            detail = f"    - {label} `{command.get('name', '?')}={command.get('value')}`"
            if summary:
                detail += f" «{summary}»"
            if isinstance(conf, (int, float)):
                detail += f" (conf {float(conf):.2f})"
            lines.append(detail)
    return lines


def render_race_report(
    match_id: str,
    race: int,
    records: list[dict],
    errors: list[dict] | None = None,
    *,
    files: int = 0,
    examples: int = 3,
) -> str:
    """Markdown report for one race: aggregates, findings, decisions."""
    turns = sorted(
        {record.get("turn") for record in records if isinstance(record.get("turn"), int)}
    )
    commands = Counter(
        (record.get("command") or {}).get("name", "?") for record in records
    )
    prefixes = Counter(
        _rule_prefix(reference)
        for record in records
        for reference in record.get("rule_ref") or []
    )
    confidences = [
        float(record["confidence"])
        for record in records
        if isinstance(record.get("confidence"), (int, float))
    ]
    low = sum(1 for value in confidences if value < 0.5)
    heuristic_only = sum(
        1
        for record in records
        if record.get("rule_ref")
        and all(_rule_prefix(ref) == "heuristic" for ref in record["rule_ref"])
    )
    lines = [
        f"# Race {race} decision report",
        "",
        f"- Match: `{match_id}`",
        f"- Decisions: **{len(records)}** from {files} file(s)",
        (
            f"- Turns covered: **{turns[0]}–{turns[-1]}** ({len(turns)} turns)"
            if turns
            else "- Turns covered: **none**"
        ),
        (
            f"- Confidence: avg **{sum(confidences) / len(confidences):.2f}**, "
            f"below 0.5: **{low}**"
            if confidences
            else "- Confidence: no values"
        ),
        f"- Justified only by heuristics: **{heuristic_only}**",
        "",
        "## Commands",
        "",
        ", ".join(f"`{name}` {count}" for name, count in commands.most_common())
        or "(none)",
        "",
        "## Rule sources",
        "",
        ", ".join(f"`{name}` {count}" for name, count in prefixes.most_common())
        if prefixes
        else "(none)",
        "",
        "## Suspicious patterns",
        "",
    ]
    report = analyze(records, files=files, errors=errors or [])
    findings = _finding_block(report, examples)
    lines += findings or ["(none found by the detectors)"]
    if errors:
        lines += ["", f"## Malformed lines ({len(errors)})", ""]
        for error in errors[:10]:
            lines.append(
                f"- `{error.get('file')}`:{error.get('line')} {error.get('error')}"
            )
    lines += ["", "## Decisions by turn", ""]
    current = None
    for record in sorted(
        records,
        key=lambda item: (
            item.get("turn") if isinstance(item.get("turn"), int) else 0,
            item.get("_source", ""),
            _actor(item),
        ),
    ):
        turn = record.get("turn")
        if turn != current:
            current = turn
            heading = f"turn {int(turn):03d}" if isinstance(turn, int) else "unknown turn"
            lines += ["", f"### {heading}", ""]
        lines.append(_decision_line(record))
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public operation
# ---------------------------------------------------------------------------
def build_reports(
    source: Path,
    *,
    out_dir: Path | None = None,
    races: tuple[int, ...] | list[int] | None = None,
    examples: int = 3,
    log=print,
) -> list[Path]:
    """Write ``raceN.md`` for every played race; returns the written paths."""
    source = Path(source)
    root = decisions_root(source)
    match_id = source.name if (source / "match.json").is_file() else root.parents[1].name
    selected = tuple(races) if races is not None else _played_races(source)
    if not selected:
        raise ValueError(f"no races with decision logs under {root}")
    target = Path(out_dir) if out_dir is not None else source / "reports"
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for race in selected:
        records, errors, files = load_race(root, race)
        if not records and not files:
            log(f"  race {race}: no decision logs, skipped")
            continue
        path = target / f"race{race}.md"
        path.write_text(
            render_race_report(
                match_id,
                race,
                records,
                errors,
                files=len(files),
                examples=examples,
            ),
            encoding="utf-8",
        )
        written.append(path)
        log(f"  race {race}: {len(records)} decisions -> {path}")
    return written


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.race_reports",
        description="Build one decision report per race of an arena match.",
    )
    parser.add_argument("path", type=Path, help="match archive or decisions dir")
    parser.add_argument(
        "--races", default=None, help="races to report, e.g. '1-6' or '2,5'"
    )
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument(
        "--examples", type=int, default=3, help="examples per finding (default 3)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        build_reports(
            args.path,
            out_dir=args.out_dir,
            races=parse_races(args.races) if args.races else None,
            examples=args.examples,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
