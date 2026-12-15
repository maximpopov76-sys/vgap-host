#!/usr/bin/env python3
"""Summarise the StrategyPlaybook shadow decisions of a log directory.

Shadow mode (``VGAP_PLAYBOOK_MODE=shadow``) writes exactly one
``bookkeeping`` decision per bot turn with ``command.name =
"playbook-shadow"``.  Its ``inputs`` carry the compact trace of the rule
engine: fired rules, unresolved features, conflicts, policy/targets winners
and counts (see :mod:`vgap_bot.playbook_shadow`).  This tool finds those
records in decision logs and aggregates them per turn/race and overall, so
the coverage and the remaining gaps can be reviewed before enforcing the
playbook.

The module is standard-library only and works on the layouts the other
decision tools understand: an archive directory, a replay directory with
``decisions/turnNNN/raceN.jsonl`` or ``raw-decisions``, or a single JSONL
file.  Logs without shadow records (old archives, ``off`` runs) produce an
empty summary instead of an error.

Usage::

    python -m bots.tools.playbook_shadow_report \\
        /tmp/opencode/shadow-replay --md shadow.md --json shadow.json

Exit codes: ``0`` report written (even when no shadow record was found),
``2`` missing path, no ``*.jsonl`` file or an unreadable output.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

#: Format version of the JSON report.
FORMAT = 1

#: Tool name recorded in the JSON report.
TOOL = "bots.tools.playbook_shadow_report"

#: Command name of the shadow bookkeeping decision.
SHADOW_COMMAND = "playbook-shadow"

#: Only bookkeeping records are considered.
BOOKKEEPING_KIND = "bookkeeping"

#: Default length of the ranked lists in the summary.
DEFAULT_TOP = 10

__all__ = [
    "DEFAULT_TOP",
    "FORMAT",
    "ReportError",
    "build_report",
    "discover_jsonl",
    "is_shadow_record",
    "load_records",
    "main",
    "render_markdown",
]


class ReportError(RuntimeError):
    """A path cannot be read or has no decision logs."""


# ---------------------------------------------------------------------------
# Discovery and loading
# ---------------------------------------------------------------------------
def _directory_files(path: Path) -> list[Path]:
    """JSONL files of one directory, preferring the canonical log tree.

    A replay directory holds both ``decisions/`` (normalised records) and
    ``raw-decisions/`` (the bot's original files); reading both would count
    every shadow record twice.  The first non-empty tree wins, anything else
    is scanned recursively.
    """
    for name in ("decisions", "raw-decisions"):
        subtree = path / name
        if subtree.is_dir():
            found = sorted(subtree.rglob("*.jsonl"))
            if found:
                return found
    return sorted(path.rglob("*.jsonl"))


def discover_jsonl(paths) -> tuple[list[Path], list[Path]]:
    """Every ``*.jsonl`` under *paths* plus the paths that do not exist.

    Files are returned in the order of the arguments (directories sorted
    recursively) and de-duplicated, so the report does not depend on the
    filesystem order.
    """
    files: list[Path] = []
    missing: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            missing.append(path)
            continue
        candidates = [path] if path.is_file() else _directory_files(path)
        for candidate in candidates:
            key = candidate.resolve()
            if key in seen:
                continue
            seen.add(key)
            files.append(candidate)
    return files, missing


def load_records(files) -> tuple[list[dict], list[dict]]:
    """Read JSONL files; returns ``(records, errors)`` (stdlib only).

    Malformed lines are reported instead of aborting the run, like
    :func:`bots.tools.analyze_decisions.load_records`.
    """
    records: list[dict] = []
    errors: list[dict] = []
    for path in files:
        path = Path(path)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            errors.append({"file": str(path), "line": 0, "error": str(exc)})
            continue
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(
                    {"file": str(path), "line": number, "error": str(exc)}
                )
                continue
            if not isinstance(record, dict):
                errors.append(
                    {
                        "file": str(path),
                        "line": number,
                        "error": "record is not a JSON object",
                    }
                )
                continue
            records.append(record)
    return records, errors


def is_shadow_record(record: dict) -> bool:
    """True for a bookkeeping record of the playbook shadow run.

    The command name identifies current logs; ``inputs.mode == "shadow"``
    keeps older/renamed bookkeeping records readable.
    """
    if record.get("kind") != BOOKKEEPING_KIND:
        return False
    command = record.get("command")
    command = command if isinstance(command, dict) else {}
    inputs = record.get("inputs")
    inputs = inputs if isinstance(inputs, dict) else {}
    return (
        command.get("name") == SHADOW_COMMAND or inputs.get("mode") == "shadow"
    )


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def _as_int(value, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value


def _turn_key(record: dict) -> tuple[int, int]:
    race = record.get("race")
    if race is None:
        race = (record.get("actor") or {}).get("id")
    return _as_int(record.get("turn")), _as_int(race)


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _merge_turn(turn: int, race: int, payloads: list[dict]) -> dict:
    """One deterministic entry for all shadow records of a turn/race."""
    fired_rules: set[str] = set()
    fired_total = 0
    unresolved: dict[str, set[str]] = defaultdict(set)
    conflicts: dict[str, dict] = {}
    policy: dict[str, object] = {}
    targets: dict[str, dict] = {}
    object_targets: dict[str, dict] = {}
    counts: Counter = Counter()
    errors: list[str] = []
    for payload in payloads:
        fired = sorted({str(rule) for rule in payload.get("fired") or ()})
        fired_rules.update(fired)
        fired_total += _as_int(
            (payload.get("counts") or {}).get("fired"), len(fired)
        )
        for rule, features in (payload.get("unresolved") or {}).items():
            for feature in features or ():
                unresolved[str(rule)].add(str(feature))
        for item in payload.get("conflicts") or ():
            if not isinstance(item, dict):
                continue
            entry = {
                "kind": item.get("kind"),
                "target": item.get("target"),
                "rules": [str(rule) for rule in item.get("rules") or ()],
                "winner": item.get("winner"),
                "resolved_by": item.get("resolved_by"),
            }
            conflicts[_canonical(entry)] = entry
        for target, value in (payload.get("policy") or {}).items():
            policy[str(target)] = value
        for target, record in (payload.get("targets") or {}).items():
            if not isinstance(record, dict):
                continue
            targets[str(target)] = {
                "value": record.get("value"),
                "winner": record.get("winner"),
            }
        for object_key, records in (payload.get("object_targets") or {}).items():
            if not isinstance(records, dict):
                continue
            merged = object_targets.setdefault(str(object_key), {})
            for target, record in records.items():
                if not isinstance(record, dict):
                    continue
                merged[str(target)] = {
                    "value": record.get("value"),
                    "winner": record.get("winner"),
                }
        for name, value in (payload.get("counts") or {}).items():
            if isinstance(value, int) and not isinstance(value, bool):
                counts[str(name)] += value
        error = payload.get("error")
        if error:
            errors.append(str(error))
    return {
        "turn": turn,
        "race": race,
        "records": len(payloads),
        "fired": {
            "unique": sorted(fired_rules),
            "total": fired_total,
        },
        "unresolved": {
            rule: sorted(features)
            for rule, features in sorted(unresolved.items())
        },
        "conflicts": [conflicts[key] for key in sorted(conflicts)],
        "policy": {target: policy[target] for target in sorted(policy)},
        "targets": {target: targets[target] for target in sorted(targets)},
        "object_targets": {
            object_key: {
                target: object_targets[object_key][target]
                for target in sorted(object_targets[object_key])
            }
            for object_key in sorted(object_targets)
        },
        "counts": {name: counts[name] for name in sorted(counts)},
        "errors": errors,
    }


def _totals(turns: list[dict], top: int) -> dict:
    """Cross-turn summary: rule coverage, unresolved gaps, winners, errors."""
    rule_turns: Counter = Counter()
    unresolved_rule_turns: Counter = Counter()
    unresolved_rule_features: dict[str, set[str]] = defaultdict(set)
    feature_turns: Counter = Counter()
    feature_rules: dict[str, set[str]] = defaultdict(set)
    conflict_turns: dict[str, dict] = {}
    conflict_counts: Counter = Counter()
    policy_pairs: Counter = Counter()
    policy_values: dict[tuple[str, str, str], dict] = {}
    errors: list[dict] = []
    fired_total = 0
    for entry in turns:
        fired_total += entry["fired"]["total"]
        for rule in entry["fired"]["unique"]:
            rule_turns[rule] += 1
        features_this_turn: set[str] = set()
        for rule, features in entry["unresolved"].items():
            unresolved_rule_turns[rule] += 1
            unresolved_rule_features[rule].update(features)
            for feature in features:
                features_this_turn.add(feature)
                feature_rules[feature].add(rule)
        for feature in features_this_turn:
            feature_turns[feature] += 1
        for item in entry["conflicts"]:
            key = _canonical(item)
            conflict_turns[key] = item
            conflict_counts[key] += 1
        for target, record in entry["targets"].items():
            key = (
                target,
                _canonical(record.get("value")),
                str(record.get("winner")),
            )
            policy_pairs[key] += 1
            policy_values[key] = {
                "target": target,
                "value": record.get("value"),
                "winner": record.get("winner"),
            }
        for error in entry["errors"]:
            errors.append(
                {"turn": entry["turn"], "race": entry["race"], "error": error}
            )
    rules = sorted(rule_turns.items(), key=lambda item: (-item[1], item[0]))
    unresolved_rules = sorted(
        unresolved_rule_turns.items(), key=lambda item: (-item[1], item[0])
    )
    features = sorted(
        feature_turns.items(), key=lambda item: (-item[1], item[0])
    )
    conflicts = [
        dict(conflict_turns[key], turns=count)
        for key, count in sorted(
            conflict_counts.items(), key=lambda item: (-item[1], item[0])
        )
    ]
    policy = sorted(
        (
            dict(record, turns=policy_pairs[key])
            for key, record in policy_values.items()
        ),
        key=lambda item: (
            item["target"],
            -item["turns"],
            _canonical(item["value"]),
            str(item["winner"]),
        ),
    )
    return {
        "turns": len(turns),
        "records": sum(entry["records"] for entry in turns),
        "fired": {
            "unique": len(rule_turns),
            "total": fired_total,
        },
        "rules": [
            {"rule": rule, "turns": count} for rule, count in rules[:top]
        ],
        "unresolved_rules": [
            {
                "rule": rule,
                "turns": count,
                "features": sorted(unresolved_rule_features[rule]),
            }
            for rule, count in unresolved_rules[:top]
        ],
        "unresolved_features": [
            {
                "feature": feature,
                "turns": count,
                "rules": sorted(feature_rules[feature]),
            }
            for feature, count in features[:top]
        ],
        "conflicts": conflicts[:top],
        "policy": policy,
        "errors": errors,
    }


def build_report(
    records,
    *,
    files=(),
    errors=(),
    top: int = DEFAULT_TOP,
) -> dict:
    """Deterministic summary of the shadow records among *records*."""
    grouped: dict[tuple[int, int], list[dict]] = defaultdict(list)
    shadow_records = 0
    for record in records:
        if not is_shadow_record(record):
            continue
        inputs = record.get("inputs")
        if not isinstance(inputs, dict):
            continue
        turn, race = _turn_key(record)
        grouped[(turn, race)].append(inputs)
        shadow_records += 1
    turns = [
        _merge_turn(turn, race, grouped[(turn, race)])
        for turn, race in sorted(grouped)
    ]
    return {
        "format": FORMAT,
        "tool": TOOL,
        "sources": {
            "files": [str(path) for path in files],
            "records": len(records),
            "shadow_records": shadow_records,
            "parse_errors": list(errors),
        },
        "top": top,
        "turns": turns,
        "totals": _totals(turns, top),
    }


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------
def _value(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def render_markdown(report: dict) -> str:
    """Brief human-readable rendering of a :func:`build_report` result."""
    sources = report.get("sources") or {}
    totals = report.get("totals") or {}
    turns = report.get("turns") or []
    top = report.get("top", DEFAULT_TOP)
    fired = totals.get("fired") or {}
    lines = [
        "# Playbook shadow report",
        "",
        f"- sources: **{len(sources.get('files') or [])}** file(s), "
        f"**{sources.get('records', 0)}** record(s), "
        f"**{sources.get('shadow_records', 0)}** shadow record(s)",
        f"- parse errors: **{len(sources.get('parse_errors') or [])}**",
        f"- turns: **{totals.get('turns', 0)}**"
        + (
            f" (turn {turns[0]['turn']}..{turns[-1]['turn']}, "
            f"races {', '.join(str(race) for race in sorted({t['race'] for t in turns}))})"
            if turns
            else ""
        ),
        f"- fired: **{fired.get('unique', 0)}** unique rule(s), "
        f"**{fired.get('total', 0)}** firing(s)",
        f"- shadow errors: **{len(totals.get('errors') or [])}**",
        "",
    ]
    rules = totals.get("rules") or []
    if rules:
        lines += [f"## Rules (top {top})", "", "| Rule | Turns |", "|---|---:|"]
        lines += [f"| `{item['rule']}` | {item['turns']} |" for item in rules]
        lines.append("")
    features = totals.get("unresolved_features") or []
    if features:
        lines += [
            f"## Unresolved features (top {top})",
            "",
            "| Feature | Turns | Rules |",
            "|---|---:|---|",
        ]
        lines += [
            f"| `{item['feature']}` | {item['turns']} | "
            f"{', '.join(f'`{rule}`' for rule in item['rules'])} |"
            for item in features
        ]
        lines.append("")
    policy = totals.get("policy") or []
    if policy:
        lines += [
            "## Policy winners",
            "",
            "| Target | Value | Winner | Turns |",
            "|---|---|---|---:|",
        ]
        lines += [
            f"| `{item['target']}` | `{_value(item['value'])}` | "
            f"`{item['winner']}` | {item['turns']} |"
            for item in policy
        ]
        lines.append("")
    conflicts = totals.get("conflicts") or []
    if conflicts:
        lines += ["## Conflicts", ""]
        lines += [
            f"- `{item.get('target')}` ({item.get('kind')}): "
            f"{', '.join(item.get('rules') or [])} -> winner "
            f"`{item.get('winner')}` ({item.get('resolved_by')}) "
            f"×{item.get('turns', 0)} turn(s)"
            for item in conflicts
        ]
        lines.append("")
    errors = totals.get("errors") or []
    if errors:
        lines += ["## Errors", ""]
        lines += [
            f"- turn {item['turn']} race {item['race']}: {item['error']}"
            for item in errors
        ]
        lines.append("")
    if turns:
        lines += [
            "## Per turn",
            "",
            "| Turn | Race | Fired (unique/total) | Unresolved | Conflicts "
            "| Error |",
            "|---:|---:|---:|---:|---:|---|",
        ]
        for entry in turns:
            count = entry["fired"]
            lines.append(
                f"| {entry['turn']} | {entry['race']} | "
                f"{len(count['unique'])}/{count['total']} | "
                f"{len(entry['unresolved'])} | {len(entry['conflicts'])} | "
                f"{'yes' if entry['errors'] else '-'} |"
            )
        lines.append("")
    if not sources.get("shadow_records"):
        lines += ["No playbook-shadow records found.", ""]
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.playbook_shadow_report",
        description=(
            "Aggregate the StrategyPlaybook shadow decisions of decision "
            "logs (fired rules, unresolved features, conflicts, winners)."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        help="decisions dir, replay dir, archive dir or one JSONL file",
    )
    parser.add_argument(
        "--json", dest="json_path", type=Path, help="write the JSON report"
    )
    parser.add_argument(
        "--md", dest="md_path", type=Path, help="write the Markdown report"
    )
    parser.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help=f"ranked entries per list (default: {DEFAULT_TOP})",
    )
    return parser


def _write(text: str, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def report_from_paths(paths, *, top: int = DEFAULT_TOP) -> dict:
    """Discover, load and aggregate *paths*; raises :class:`ReportError`."""
    files, missing = discover_jsonl(paths)
    if missing:
        raise ReportError(
            "path not found: " + ", ".join(str(path) for path in missing)
        )
    if not files:
        raise ReportError(
            "no decision logs (*.jsonl) under: "
            + ", ".join(str(path) for path in paths)
        )
    records, errors = load_records(files)
    return build_report(records, files=files, errors=errors, top=top)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.top < 1:
        print("error: --top must be >= 1", file=sys.stderr)
        return 2
    try:
        report = report_from_paths(args.paths, top=args.top)
        payload = (
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
            + "\n"
        )
        markdown = render_markdown(report)
        wrote = False
        if args.json_path is not None:
            _write(payload, args.json_path)
            wrote = True
        if args.md_path is not None:
            _write(markdown, args.md_path)
            wrote = True
        if not wrote:
            sys.stdout.write(markdown)
    except (ReportError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
