#!/usr/bin/env python3
"""Compress decision logs into a small pattern digest.

The bot writes one JSONL record per TRN command (tens of thousands per
match, ~15 MB of Markdown when rendered per race).  Sending that to an LLM
is wasteful: most records repeat the same action/justification with
different ids.  This tool is the deterministic first pass:

* every record is reduced to a *signature* -- actor kind, command, rule
  refs, confidence bucket and the reason with all numbers replaced by ``N``;
* records with the same signature are collapsed into one group with a
  count, turn range, races, a sample actor and one example;
* groups are ranked by a small risk score (heuristics only, low
  confidence, alternatives, repetition, combat commands) and the digest
  keeps the top ones plus the suspicious patterns found by
  :mod:`bots.tools.analyze_decisions`.

The result is two to three orders of magnitude smaller than the raw logs
and keeps every distinct action/justification pair, which is what the
analysis agent needs.  The raw logs stay available in the archive.

Usage::

    python -m bots.tools.decision_digest arena/matches/<match-id>
    python -m bots.tools.decision_digest <decisions-dir> --out-dir /tmp/opencode/digest
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/tools/decision_digest.py``
    sys.path.insert(0, str(ROOT))

from bots.tools.analyze_decisions import (  # noqa: E402
    analyze,
    load_records,
    rule_prefix,
)

__all__ = [
    "Group",
    "build_digests",
    "confidence_bucket",
    "coverage_stats",
    "coverage_summary",
    "group_records",
    "normalize_text",
    "render_digest",
    "risk_score",
    "signature",
]

#: Rule prefixes that mean a decision is backed by a real source instead of
#: the bot's own guess.  ``heuristic`` is the only "guess" prefix.
STRONG_PREFIXES = frozenset({"expert", "mech", "bot", "race"})

#: Confidence buckets used by the coverage summary, low confidence first.
CONFIDENCE_BUCKETS = ("<0.5", "0.5-0.7", "0.7-0.9", ">=0.9")

#: Commands whose value is an id (ship, planet, coordinates): collapsed to N.
ID_COMMANDS = frozenset(
    {
        "waypoint",
        "intercept",
        "primary_enemy",
        "planet_fcode",
        "fcode",
        "target",
        "base_mission",
        "cargo_credits",
        "cargo_supplies",
        "cargo_neutronium",
        "cargo_duranium",
        "cargo_tritanium",
        "cargo_molybdenum",
    }
)

#: Production levels: the same pattern with another value (mines 300 -> 301)
#: is one group; the distinct values are listed inside it.
LEVEL_COMMANDS = frozenset({"mines", "factories", "defense"})

#: Combat / movement commands: a mistake here costs ships.
COMBAT_COMMANDS = frozenset(
    {"mission", "speed", "waypoint", "intercept", "primary_enemy", "base_mission"}
)

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def normalize_text(value) -> str:
    """Lowercase-ish reason template: numbers become ``N``, spaces collapse."""
    text = " ".join(str(value or "").split())
    return _NUMBER.sub("N", text)


def _command(record: dict) -> dict:
    value = record.get("command")
    return value if isinstance(value, dict) else {}


def _actor(record: dict) -> dict:
    value = record.get("actor")
    return value if isinstance(value, dict) else {}


def _alternatives(record: dict) -> tuple[str, ...]:
    parts = []
    for alternative in record.get("alternatives") or []:
        if not isinstance(alternative, dict):
            continue
        option = str(alternative.get("option") or alternative.get("name") or "?")
        why = normalize_text(alternative.get("why_not") or alternative.get("reason"))
        parts.append(f"{option} ({why})" if why else option)
    return tuple(parts)


def signature(record: dict) -> tuple:
    """Stable identity of an action/justification pair (ids collapsed)."""
    command = _command(record)
    name = str(command.get("name") or command.get("code") or "?")
    value = command.get("value")
    if name in ID_COMMANDS and value is not None:
        value = "N"
    elif name in LEVEL_COMMANDS and value is not None:
        value = "level"
    confidence = record.get("confidence")
    bucket = round(float(confidence), 1) if isinstance(confidence, (int, float)) else None
    return (
        str(record.get("kind") or "decision"),
        _actor(record).get("kind"),
        name,
        json.dumps(value, sort_keys=True, ensure_ascii=False) if value is not None else None,
        tuple(sorted(str(ref) for ref in record.get("rule_ref") or [])),
        bucket,
        normalize_text(record.get("reason")),
        _alternatives(record),
    )


@dataclass
class Group:
    """One collapsed signature with its evidence."""

    kind: str
    actor_kind: str | None
    command: str
    value: str | None
    refs: tuple[str, ...]
    confidence: float | None
    reason: str
    alternatives: tuple[str, ...]
    count: int = 0
    first_turn: int | None = None
    last_turn: int | None = None
    races: set[int] = field(default_factory=set)
    actors: list[str] = field(default_factory=list)
    summary: str = ""
    example_turn: int | None = None
    example_actor: str = ""
    values: Counter = field(default_factory=Counter)

    def add(self, record: dict) -> None:
        self.count += 1
        turn = record.get("turn")
        if isinstance(turn, int):
            self.first_turn = turn if self.first_turn is None else min(self.first_turn, turn)
            self.last_turn = turn if self.last_turn is None else max(self.last_turn, turn)
        race = record.get("race")
        if isinstance(race, int):
            self.races.add(race)
        actor = _actor(record)
        label = f"{actor.get('kind', '?')}#{actor.get('id')}"
        if label not in self.actors and len(self.actors) < 3:
            self.actors.append(label)
        command = _command(record)
        raw_value = json.dumps(command.get("value"), ensure_ascii=False) if command.get("value") is not None else None
        if raw_value is not None:
            self.values[raw_value] += 1
        if not self.summary:
            self.summary = " ".join(str(record.get("summary") or "").split())
            self.example_turn = turn if isinstance(turn, int) else None
            self.example_actor = label

    @property
    def heuristic_only(self) -> bool:
        return bool(self.refs) and all(rule_prefix(ref) == "heuristic" for ref in self.refs)

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "actor_kind": self.actor_kind,
            "command": self.command,
            "value": self.value,
            "refs": list(self.refs),
            "confidence": self.confidence,
            "reason": self.reason,
            "alternatives": list(self.alternatives),
            "count": self.count,
            "first_turn": self.first_turn,
            "last_turn": self.last_turn,
            "races": sorted(self.races),
            "actors": self.actors,
            "summary": self.summary,
            "example_turn": self.example_turn,
            "example_actor": self.example_actor,
            "values": dict(self.values.most_common(5)),
        }


def group_records(records: list[dict]) -> list[Group]:
    """Collapse records by :func:`signature`, preserving first-seen order."""
    groups: dict[tuple, Group] = {}
    for record in records:
        key = signature(record)
        group = groups.get(key)
        if group is None:
            command = _command(record)
            confidence = record.get("confidence")
            group = Group(
                kind=key[0],
                actor_kind=key[1],
                command=str(command.get("name") or command.get("code") or "?"),
                value=(
                    json.dumps(command.get("value"), ensure_ascii=False)
                    if command.get("value") is not None
                    else None
                ),
                refs=key[4],
                confidence=(
                    float(confidence) if isinstance(confidence, (int, float)) else None
                ),
                reason=key[6],
                alternatives=key[7],
            )
            groups[key] = group
        group.add(record)
    return list(groups.values())


def risk_score(group: Group) -> float:
    """Cheap rank: how much this group deserves a closer look."""
    score = 0.0
    if group.heuristic_only:
        score += 3
    if group.confidence is not None:
        if group.confidence < 0.5:
            score += 2
        elif group.confidence < 0.7:
            score += 1
    if group.alternatives:
        score += 1
    if group.command in COMBAT_COMMANDS:
        score += 1
    if group.kind in ("bookkeeping", "turn-summary"):
        # Non-decision records (state snapshots, the per-turn summary) are
        # context, not suspicious choices: keep them out of the top.
        score -= 3
    lowered = group.reason.lower()
    if "hold" in lowered or "keep" in lowered:
        score -= 2
    score += min(3.0, math.log10(group.count + 1) * 2)
    return round(score, 2)


def confidence_bucket(value) -> str:
    """Bucket label of one confidence value (``"none"`` when missing)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "none"
    number = float(value)
    if number < 0.5:
        return "<0.5"
    if number < 0.7:
        return "0.5-0.7"
    if number < 0.9:
        return "0.7-0.9"
    return ">=0.9"


def coverage_summary(entries) -> dict:
    """Aggregate rule coverage from ``(count, refs, confidence)`` triples.

    ``refs`` is an iterable of rule references (``"expert:E3"``); ``count``
    weights the entry (one digest group can stand for many raw records).
    Decisions are split into strong (expert/mech/bot/race), heuristic-only,
    no references and other (e.g. ``mined``); confidence is bucketed.
    """
    total = strong = heuristic_only = no_refs = other = 0
    by_prefix: Counter = Counter()
    confidence: Counter = Counter()
    for count, refs, value in entries:
        weight = int(count)
        if weight <= 0:
            continue
        if isinstance(refs, str):
            refs = [refs]
        prefixes = {rule_prefix(ref) for ref in refs or ()}
        total += weight
        for prefix in prefixes:
            by_prefix[prefix] += weight
        if not prefixes:
            no_refs += weight
        elif prefixes & STRONG_PREFIXES:
            strong += weight
        elif prefixes == {"heuristic"}:
            heuristic_only += weight
        else:
            other += weight
        confidence[confidence_bucket(value)] += weight
    return {
        "decisions": total,
        "strong": strong,
        "heuristic_only": heuristic_only,
        "no_refs": no_refs,
        "other": other,
        "by_prefix": dict(by_prefix),
        "confidence": dict(confidence),
    }


def coverage_stats(groups: list[Group]) -> dict:
    """Rule coverage over decision groups (turn summaries are context)."""
    return coverage_summary(
        (group.count, group.refs, group.confidence)
        for group in groups
        if group.kind == "decision"
    )


def _share(part: int, total: int) -> str:
    if not total:
        return "-"
    return f"{100 * part / total:.0f}%"


def _refs(group: Group) -> str:
    if not group.refs:
        return "-"
    prefixes = Counter(rule_prefix(ref) for ref in group.refs)
    return ",".join(f"{name}:{count}" for name, count in prefixes.most_common())


def render_group(group: Group) -> str:
    races = ",".join(str(race) for race in sorted(group.races)) or "-"
    turns = (
        f"T{group.first_turn:03d}-T{group.last_turn:03d}"
        if group.first_turn is not None
        else "-"
    )
    confidence = f" conf {group.confidence:.1f}" if group.confidence is not None else ""
    values = ""
    if len(group.values) > 1:
        values = " values " + ",".join(list(group.values)[:4])
    line = (
        f"- ×{group.count} {turns} R{races}{confidence} "
        f"risk={risk_score(group):.1f} refs={_refs(group)} "
        f"`{group.command}"
        + (f"={group.value}" if group.value is not None else "")
        + "`"
        + (f" «{group.summary}»" if group.summary else "")
        + f" e.g. {group.example_actor}@T{group.example_turn}"
        + f" | why: {group.reason}"
        + values
    )
    if group.alternatives:
        line += f" | alt: {group.alternatives[0]}"
    return line


def render_digest(
    match_id: str,
    groups: list[Group],
    *,
    race: int | None = None,
    total: int = 0,
    reports: int = 0,
    findings: list | None = None,
    limit: int = 250,
    min_count: int = 1,
) -> str:
    """Compact Markdown digest of the ranked groups.

    Groups are ordered by how many raw records they collapsed (most frequent
    first): the LLM reads the most widespread problem before the long tail.
    The header keeps the compression numbers so the reader can judge how much
    of the log the digest covers.
    """
    ranked = sorted(groups, key=lambda item: (-item.count, -risk_score(item)))
    ranked = [group for group in ranked if group.count >= min_count]
    kept = ranked[:limit]
    kept_records = sum(group.count for group in kept)
    covered = f"{100 * kept_records / total:.0f}%" if total else "-"
    ratio = f"{total / len(groups):.1f}x" if groups else "-"
    lines = [
        f"# Decision digest: `{match_id}`"
        + (f" · race {race}" if race is not None else " · all races"),
        "",
        f"- Records: **{total}** in {reports} file(s), "
        f"**{len(groups)}** distinct action/justification groups "
        f"(compression {ratio})",
        f"- Kept: **{len(kept)}** (limit {limit}, min count {min_count}); "
        f"they cover **{kept_records}** records ({covered}); "
        f"omitted {len(groups) - len(kept)} groups",
    ]
    coverage = coverage_stats(groups)
    decisions = coverage["decisions"]
    coverage_line = (
        f"- Rule coverage: **{_share(coverage['strong'], decisions)}** "
        f"expert/mech/bot/race · "
        f"**{_share(coverage['heuristic_only'], decisions)}** heuristic only · "
        f"**{_share(coverage['no_refs'], decisions)}** no refs"
    )
    if coverage["other"]:
        coverage_line += (
            f" · **{_share(coverage['other'], decisions)}** other"
        )
    coverage_line += f" ({decisions} decisions)"
    lines.append(coverage_line)
    if coverage["by_prefix"]:
        lines.append(
            "- Rule refs: "
            + ", ".join(
                f"{prefix} {count}"
                for prefix, count in Counter(coverage["by_prefix"]).most_common()
            )
        )
    buckets = coverage["confidence"]
    lines.append(
        "- Confidence: "
        + " · ".join(
            f"{label} **{_share(buckets.get(label, 0), decisions)}**"
            for label in CONFIDENCE_BUCKETS
        )
        + (
            f" · none **{_share(buckets.get('none', 0), decisions)}**"
            if buckets.get("none")
            else ""
        )
    )
    lines += [
        f"- Order: by collapsed count, most frequent first "
        f"(risk score is shown per group)",
        "",
    ]
    if findings:
        lines += ["## Suspicious patterns (analyzer)", ""]
        for finding in findings:
            lines.append(
                f"- **[{finding.severity}] {finding.title}** ×{finding.count}"
                + (f" — {finding.summary}" if finding.summary else "")
            )
        lines.append("")
    lines += ["## Groups (highest risk first)", ""]
    lines += [render_group(group) for group in kept] or ["(none)"]
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Discovery / public operation
# ---------------------------------------------------------------------------
def _records_root(source: Path) -> Path:
    source = Path(source)
    if (source / "sandboxes" / "mp" / "decisions").is_dir():
        return source / "sandboxes" / "mp" / "decisions"
    if (source / "logs" / "decisions" / "mp").is_dir():
        return source / "logs" / "decisions" / "mp"
    if any(source.rglob("*.jsonl")):
        return source
    raise FileNotFoundError(f"no decision logs under {source}")


def build_digests(
    source: Path,
    *,
    out_dir: Path | None = None,
    races: tuple[int, ...] | list[int] | None = None,
    limit: int = 250,
    min_count: int = 1,
    match_id: str | None = None,
    log=print,
) -> list[Path]:
    """Write ``raceN.digest.md`` (and a merged digest); returns the paths."""
    source = Path(source)
    root = _records_root(source)
    if match_id is None:
        match_id = (
            source.name
            if (source / "match.json").is_file()
            else root.parents[2].name if len(root.parents) > 2 else root.name
        )
    files = sorted(root.rglob("*.jsonl"))
    records, errors = load_records(files)
    by_race: dict[int, list[dict]] = {}
    for record in records:
        race = record.get("race")
        if isinstance(race, int):
            by_race.setdefault(race, []).append(record)
    selected = tuple(races) if races is not None else tuple(sorted(by_race))
    target = Path(out_dir) if out_dir is not None else source / "reports"
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for race in selected:
        race_records = by_race.get(race) or []
        if not race_records:
            continue
        groups = group_records(race_records)
        report = analyze(race_records)
        path = target / f"race{race}.digest.md"
        path.write_text(
            render_digest(
                match_id,
                groups,
                race=race,
                total=len(race_records),
                reports=len(files),
                findings=report.findings,
                limit=limit,
                min_count=min_count,
            ),
            encoding="utf-8",
        )
        written.append(path)
        log(f"  race {race}: {len(race_records)} records -> {len(groups)} groups -> {path}")
    if records:
        groups = group_records(records)
        report = analyze(records, files=len(files), errors=errors)
        path = target / "PATTERNS.digest.md"
        path.write_text(
            render_digest(
                match_id,
                groups,
                total=len(records),
                reports=len(files),
                findings=report.findings,
                limit=limit * 2,
                min_count=min_count,
            ),
            encoding="utf-8",
        )
        written.append(path)
        log(f"  merged: {len(records)} records -> {len(groups)} groups -> {path}")
    return written


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.decision_digest",
        description="Compress decision logs into a small pattern digest.",
    )
    parser.add_argument("path", type=Path, help="match archive or decisions dir")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--races", default=None, help="e.g. '1-6' or '2,5'")
    parser.add_argument("--limit", type=int, default=250)
    parser.add_argument("--min-count", type=int, default=1)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        from bots.tools.bot_metrics import parse_races

        build_digests(
            args.path,
            out_dir=args.out_dir,
            races=parse_races(args.races) if args.races else None,
            limit=args.limit,
            min_count=args.min_count,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
