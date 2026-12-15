"""Aggregate and audit the bot's decision logs.

The bot writes one JSONL record per TRN command (see
``bots/DECISION-LOG.md`` and :mod:`vgap_bot.decisions`).  A single match
produces tens of thousands of records, which is far too many to read by
hand, so this tool does two things:

* **aggregation** -- counts by rule source, command, actor kind, confidence,
  race and turn;
* **detection** -- flags suspicious patterns (a waypoint without a speed
  order, warp 0 with a waypoint, a fuel mission with no fuel, a fleet flying
  one vector, decisions justified only by heuristics, low-confidence choices
  repeated every turn, choices recorded without alternatives, ...).

Every finding carries a severity, a count and a few concrete examples, so the
orchestrator can look at the ranked top and only then open the raw logs.

The module is standard-library only.

CLI examples::

    # whole game, Markdown to stdout
    python -m bots.tools.analyze_decisions bot-logs/G1

    # one turn, both formats written out
    python -m bots.tools.analyze_decisions bot-logs/G1 --turn 62 \\
        --format both --out-dir /tmp/opencode/decision-analysis
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

#: Severity levels, most serious first, with their ranking weight.
SEVERITY_SCORES = {"high": 3, "medium": 2, "low": 1, "info": 0}

#: Rule-source prefixes fixed by ``bots/DECISION-LOG.md``.
RULE_PREFIXES = ("expert", "mined", "bot", "race", "mech", "heuristic")

#: Missions that need fuel to be useful (9 Hissssss, 4, 8, 10).  Mission 9 is
#: also tracked on its own because it is the expensive special mission.
FUEL_MISSIONS = frozenset({4, 8, 9, 10})

#: Heuristic names that imply the planner compared several options.
CHOICE_HINTS = (
    "rank",
    "select",
    "target",
    "colony",
    "campaign",
    "intercept",
    "strategy",
    "doctrine",
    "policy",
    "sector",
)

#: Orders that always pick one value out of a discrete set.
DISCRETE_COMMANDS = frozenset(
    {
        "mission",
        "speed",
        "waypoint",
        "intercept",
        "primary_enemy",
        "base_mission",
        "base_build",
        "base_engines",
        "base_hulls",
        "base_weapons",
        "base_defense",
    }
)


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------

def discover_jsonl(root, turn=None):
    """Every ``*.jsonl`` under *root* (or just the files of one turn)."""
    root = Path(root)
    if root.is_file():
        return [root]
    if not root.exists():
        return []
    files = sorted(root.rglob("*.jsonl"))
    if turn is not None:
        wanted = f"turn{int(turn):03d}"
        files = [path for path in files if path.parent.name == wanted]
    return files


def load_records(paths):
    """Read JSONL files; returns ``(records, errors)``.

    A record is a plain dict with an extra ``_source`` key holding the file it
    came from.  Malformed lines are reported instead of aborting the run.
    """
    records = []
    errors = []
    for path in paths:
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
            record["_source"] = str(path)
            records.append(record)
    return records, errors


# ---------------------------------------------------------------------------
# aggregates
# ---------------------------------------------------------------------------

def rule_prefix(reference):
    """``"heuristic:foo"`` -> ``"heuristic"`` (``"?"`` when malformed)."""
    if not isinstance(reference, str) or ":" not in reference:
        return "?"
    return reference.split(":", 1)[0]


#: Record kinds written by :mod:`vgap_bot.decisions`; old logs have none.
#: ``turn-summary`` is an aggregate metric record, not a decision.
RECORD_KINDS = ("decision", "bookkeeping", "turn-summary")


def record_kind(record):
    """Kind of a log record: ``"bookkeeping"``, ``"turn-summary"`` or ``"decision"``.

    Logs written before the field existed have no ``kind`` key; they are
    read as decisions so the old reports stay comparable.
    """
    kind = record.get("kind")
    return kind if kind in RECORD_KINDS else "decision"


def _counter_rows(counter, limit=None):
    items = counter.most_common()
    if limit is not None:
        items = items[:limit]
    return [{"key": key, "count": count} for key, count in items]


def aggregate(records, *, ref_limit=40):
    """Counters over the whole record set, ready for JSON."""
    prefixes = Counter()
    references = Counter()
    commands = Counter()
    actors = Counter()
    confidence = Counter()
    races = Counter()
    turns = Counter()
    kinds = Counter()
    for record in records:
        kinds[record_kind(record)] += 1
        for reference in record.get("rule_ref") or []:
            prefixes[rule_prefix(reference)] += 1
            references[reference] += 1
        command = record.get("command") or {}
        commands[command.get("name") or "?"] += 1
        actors[(record.get("actor") or {}).get("kind") or "?"] += 1
        value = record.get("confidence")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            confidence[f"{float(value):.2f}"] += 1
        races[record.get("race")] += 1
        turns[record.get("turn")] += 1
    return {
        "by_kind": _counter_rows(kinds),
        "by_rule_prefix": _counter_rows(prefixes),
        "by_rule_ref": _counter_rows(references, ref_limit),
        "by_command": _counter_rows(commands),
        "by_actor_kind": _counter_rows(actors),
        "by_confidence": _counter_rows(confidence),
        "by_race": _counter_rows(races),
        "by_turn": _counter_rows(turns),
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _actor_key(record):
    actor = record.get("actor") or {}
    return (
        record.get("_source", ""),
        record.get("turn"),
        record.get("race"),
        actor.get("kind"),
        actor.get("id"),
    )


def _ship_groups(records):
    groups = defaultdict(list)
    for record in records:
        if (record.get("actor") or {}).get("kind") == "ship":
            groups[_actor_key(record)].append(record)
    return groups


def _inputs(record):
    value = record.get("inputs")
    return value if isinstance(value, dict) else {}


def _command(record):
    value = record.get("command")
    return value if isinstance(value, dict) else {}


def _mission(record):
    command = _command(record)
    if command.get("name") != "mission":
        return None
    value = command.get("value")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _fuel(record):
    value = _inputs(record).get("fuel")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _example(record, **extra):
    command = _command(record)
    example = {
        "turn": record.get("turn"),
        "race": record.get("race"),
        "actor": record.get("actor"),
        "command": {
            "code": command.get("code"),
            "name": command.get("name"),
            "value": command.get("value"),
        },
        "summary": record.get("summary", ""),
        "rule_ref": list(record.get("rule_ref") or []),
        "confidence": record.get("confidence"),
    }
    example.update(extra)
    return example


def _choice_evidence(record):
    """Why a real choice was made, or ``None``.

    Alternatives are only expected when the planner actually picked between
    options: a production target that differs from the current value, a
    ranking/selection heuristic, or a discrete ship order.
    """
    inputs = _inputs(record)
    target = inputs.get("target")
    current = inputs.get("current")
    if target is not None and current is not None and target != current:
        return f"target {current} -> {target}"
    for reference in record.get("rule_ref") or []:
        if rule_prefix(reference) != "heuristic":
            continue
        detail = str(reference).split(":", 1)[-1]
        if any(hint in detail for hint in CHOICE_HINTS):
            return f"ranking rule {reference}"
    name = _command(record).get("name")
    if name in DISCRETE_COMMANDS and (
        inputs.get("mission") is not None or inputs.get("waypoint") is not None
    ):
        return "discrete ship order"
    return None


# ---------------------------------------------------------------------------
# findings
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    """One ranked suspicious pattern."""

    id: str
    title: str
    severity: str
    count: int
    summary: str = ""
    examples: list = field(default_factory=list)
    details: dict = field(default_factory=dict)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "severity": self.severity,
            "severity_score": SEVERITY_SCORES.get(self.severity, 0),
            "count": self.count,
            "summary": self.summary,
            "details": self.details,
            "examples": self.examples,
        }


def detect_waypoint_speed(records):
    """A waypoint without a speed order, or warp 0 while a waypoint is set."""
    no_speed = []
    zero_speed = []
    races = defaultdict(Counter)
    for key, group in _ship_groups(records).items():
        waypoints = [
            record
            for record in group
            if _inputs(record).get("waypoint") is not None
        ]
        if not waypoints:
            continue
        speed = [
            record
            for record in group
            if _command(record).get("name") == "speed"
        ]
        waypoint = _inputs(waypoints[0]).get("waypoint")
        warp = (
            _command(speed[0]).get("value")
            if speed
            else _inputs(group[0]).get("warp")
        )
        example = _example(
            waypoints[0],
            waypoint=waypoint,
            warp=warp,
            commands=sorted({_command(r).get("name") for r in group}),
        )
        if not speed:
            no_speed.append(example)
            races["waypoint_without_speed"][waypoints[0].get("race")] += 1
        elif warp == 0:
            zero_speed.append(example)
            races["speed_zero_with_waypoint"][waypoints[0].get("race")] += 1
    findings = []
    if no_speed:
        findings.append(
            Finding(
                id="waypoint_without_speed",
                title="Waypoint set without a speed order",
                severity="high",
                count=len(no_speed),
                summary=(
                    "A ship got a waypoint but no speed command in the same "
                    "actor group; the TRN may move it with a stale warp."
                ),
                examples=no_speed[:5],
                details={
                    "by_race": _counter_rows(races["waypoint_without_speed"])
                },
            )
        )
    if zero_speed:
        findings.append(
            Finding(
                id="speed_zero_with_waypoint",
                title="Speed 0 while a waypoint is set",
                severity="medium",
                count=len(zero_speed),
                summary=(
                    "Warp 0 keeps the ship in place, so the stored waypoint is "
                    "either stale or the intent to move was silently dropped."
                ),
                examples=zero_speed[:5],
                details={
                    "by_race": _counter_rows(races["speed_zero_with_waypoint"])
                },
            )
        )
    return findings


def detect_fuel_missions(records):
    """Fuel missions with ``inputs.fuel = 0`` (mission 9 gets its own check)."""
    without_fuel = []
    mission9 = []
    unlogged = []
    for record in records:
        mission = _mission(record)
        if mission is None or mission not in FUEL_MISSIONS:
            continue
        fuel = _fuel(record)
        if fuel is None:
            unlogged.append(_example(record, mission=mission))
        elif fuel <= 0:
            example = _example(record, mission=mission, fuel=fuel)
            without_fuel.append(example)
            if mission == 9:
                mission9.append(example)
    findings = []
    if without_fuel:
        findings.append(
            Finding(
                id="fuel_mission_without_fuel",
                title=f"Fuel mission with no fuel ({sorted(FUEL_MISSIONS)})",
                severity="high",
                count=len(without_fuel),
                summary=(
                    "The mission needs fuel to do anything, but the decision "
                    "recorded fuel 0."
                ),
                examples=without_fuel[:5],
            )
        )
    if mission9:
        findings.append(
            Finding(
                id="mission9_without_fuel",
                title="Mission 9 (Hissssss) with no fuel",
                severity="high",
                count=len(mission9),
                summary="The expensive special mission was ordered at fuel 0.",
                examples=mission9[:5],
            )
        )
    if unlogged:
        findings.append(
            Finding(
                id="fuel_not_logged",
                title="Fuel mission without a fuel input",
                severity="info",
                count=len(unlogged),
                summary=(
                    "These missions need fuel but the record has no "
                    "inputs.fuel, so the fuel checks above cannot judge them. "
                    "Logging fuel would close this gap."
                ),
                examples=unlogged[:5],
                details={"missions": _counter_rows(Counter(e["mission"] for e in unlogged))},
            )
        )
    return findings


def detect_crowded_waypoints(records, min_ships=5):
    """Many ships of one race sent to the same coordinates."""
    points = defaultdict(set)
    first = {}
    for record in records:
        if (record.get("actor") or {}).get("kind") != "ship":
            continue
        waypoint = _inputs(record).get("waypoint")
        if waypoint is None:
            continue
        key = (record.get("turn"), record.get("race"), tuple(waypoint))
        points[key].add((record.get("actor") or {}).get("id"))
        first.setdefault(key, record)
    hits = [
        (key, len(ships))
        for key, ships in points.items()
        if len(ships) >= min_ships
    ]
    if not hits:
        return []
    hits.sort(key=lambda item: (-item[1], item[0]))
    examples = [
        _example(
            first[key],
            waypoint=list(key[2]),
            ships=count,
            turn=key[0],
            race=key[1],
        )
        for key, count in hits[:5]
    ]
    return [
        Finding(
            id="crowded_waypoint",
            title=f"{min_ships}+ ships on one waypoint",
            severity="medium",
            count=len(hits),
            summary=(
                "Several ships share exact coordinates.  Sometimes intended "
                "(a convoy or a strike stack), sometimes a planner loop."
            ),
            examples=examples,
            details={
                "min_ships": min_ships,
                "largest": max(count for _, count in hits),
                "by_race": _counter_rows(Counter(key[1] for key, _ in hits)),
            },
        )
    ]


def detect_single_vector(records, min_ships=5):
    """All waypoint ships of a race fly the same (warp, mission) vector."""
    fleets = defaultdict(dict)
    first = {}
    for record in records:
        if (record.get("actor") or {}).get("kind") != "ship":
            continue
        inputs = _inputs(record)
        waypoint = inputs.get("waypoint")
        if waypoint is None:
            continue
        key = (record.get("turn"), record.get("race"))
        ship = (record.get("actor") or {}).get("id")
        fleets[key][ship] = (inputs.get("warp"), inputs.get("mission"))
        first.setdefault((key, ship), record)
    hits = []
    for key, ships in fleets.items():
        if len(ships) < min_ships:
            continue
        vectors = set(ships.values())
        if len(vectors) == 1:
            hits.append((key, len(ships), next(iter(vectors))))
    if not hits:
        return []
    hits.sort(key=lambda item: (-item[1], item[0]))
    examples = [
        _example(
            first[(key, next(iter(fleets[key])))],
            turn=key[0],
            race=key[1],
            ships=count,
            vector={"warp": vector[0], "mission": vector[1]},
        )
        for key, count, vector in hits[:5]
    ]
    return [
        Finding(
            id="single_vector_fleet",
            title="All waypoint ships of a race fly one vector",
            severity="medium",
            count=len(hits),
            summary=(
                "Every ship with a waypoint used the same warp and mission.  "
                "With many ships this looks like one order copied to the fleet "
                "instead of per-ship roles."
            ),
            examples=examples,
            details={
                "min_ships": min_ships,
                "largest": max(count for _, count, _ in hits),
                "by_race": _counter_rows(Counter(key[1] for key, _, _ in hits)),
            },
        )
    ]


def detect_heuristic_only(records):
    """Decisions whose every rule reference is a local heuristic.

    Bookkeeping records (final cargo, kept friendly codes, idempotent holds)
    are not decisions; they are written to the log but never counted here.
    """
    hits = [
        record
        for record in records
        if record_kind(record) == "decision"
        and record.get("rule_ref")
        and all(rule_prefix(ref) == "heuristic" for ref in record["rule_ref"])
    ]
    if not hits:
        return []
    by_command = Counter(_command(record).get("name") for record in hits)
    by_race = Counter(record.get("race") for record in hits)
    return [
        Finding(
            id="heuristic_only",
            title="Decisions supported only by heuristics",
            severity="medium",
            count=len(hits),
            summary=(
                "No expert, mined, bot, race or mechanics source backs these "
                "decisions: they are the bot's own guesses."
            ),
            examples=[_example(record) for record in hits[:5]],
            details={
                "by_command": _counter_rows(by_command),
                "by_race": _counter_rows(by_race),
            },
        )
    ]


def _low_confidence(record, threshold):
    confidence = record.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return False
    return float(confidence) <= threshold


def detect_low_confidence_repeat(records, min_repeat=3, threshold=0.5):
    """The same actor's low-confidence decision repeated on many turns.

    The group key includes ``actor.id`` (FIX-102): without it, different
    ships of one race issuing the same order were merged into one phantom
    repeat -- e.g. a scout credited with 100 turns of a mission it only
    received once.  Class-wide patterns (many actors, same command) are
    reported separately by :func:`detect_low_confidence_class_repeat`.
    """
    groups = defaultdict(set)
    sample = {}
    for record in records:
        if not _low_confidence(record, threshold):
            continue
        command = _command(record)
        actor = record.get("actor") or {}
        key = (
            record.get("race"),
            actor.get("kind"),
            actor.get("id"),
            command.get("name"),
            tuple(record.get("rule_ref") or []),
            repr(command.get("value")),
        )
        groups[key].add(record.get("turn"))
        sample.setdefault(key, record)
    hits = [
        (key, sorted(turns))
        for key, turns in groups.items()
        if len(turns) >= min_repeat
    ]
    if not hits:
        return []
    hits.sort(key=lambda item: (-len(item[1]), repr(item[0])))
    examples = [
        _example(
            sample[key],
            race=key[0],
            actor_kind=key[1],
            actor_id=key[2],
            command_name=key[3],
            rule_ref=list(key[4]),
            value=key[5],
            turns=len(turns),
            first_turn=turns[0],
            last_turn=turns[-1],
        )
        for key, turns in hits[:5]
    ]
    return [
        Finding(
            id="low_confidence_repeat",
            title=f"Low-confidence decision repeated on {min_repeat}+ turns",
            severity="medium",
            count=len(hits),
            summary=(
                "The same actor/command/rule/value combination was chosen "
                f"again and again with confidence <= {threshold}.  A stable "
                "pattern is fine, but it deserves a second look when it never "
                "becomes more certain."
            ),
            examples=examples,
            details={
                "min_repeat": min_repeat,
                "threshold": threshold,
                "most_turns": len(hits[0][1]),
            },
        )
    ]


def detect_low_confidence_class_repeat(records, min_repeat=3, threshold=0.5):
    """Class-level repeat: *different* actors, same low-confidence command.

    This is the grouping the per-actor detector used to (wrongly) report:
    several ships each doing something a couple of turns is a fleet-wide
    habit worth its own finding, distinct from one ship stuck in a loop.
    A hit needs at least two distinct actors and ``min_repeat`` distinct
    turns across the class.
    """
    groups = {}
    for record in records:
        if not _low_confidence(record, threshold):
            continue
        command = _command(record)
        actor = record.get("actor") or {}
        key = (
            record.get("race"),
            actor.get("kind"),
            command.get("name"),
            tuple(record.get("rule_ref") or []),
            repr(command.get("value")),
        )
        group = groups.setdefault(
            key, {"turns": set(), "actors": set(), "sample": record}
        )
        group["turns"].add(record.get("turn"))
        group["actors"].add((actor.get("kind"), actor.get("id")))
    hits = [
        (key, group)
        for key, group in groups.items()
        if len(group["actors"]) >= 2 and len(group["turns"]) >= min_repeat
    ]
    if not hits:
        return []
    hits.sort(
        key=lambda item: (
            -len(item[1]["actors"]),
            -len(item[1]["turns"]),
            repr(item[0]),
        )
    )
    examples = [
        _example(
            group["sample"],
            race=key[0],
            actor_kind=key[1],
            command_name=key[2],
            rule_ref=list(key[3]),
            value=key[4],
            actors=[
                f"{kind}#{ident}" for kind, ident in sorted(group["actors"], key=repr)
            ],
            actor_count=len(group["actors"]),
            turns=len(group["turns"]),
            first_turn=min(group["turns"]),
            last_turn=max(group["turns"]),
        )
        for key, group in hits[:5]
    ]
    return [
        Finding(
            id="low_confidence_class_repeat",
            title=(
                f"Low-confidence command repeated by multiple actors "
                f"on {min_repeat}+ turns"
            ),
            severity="low",
            count=len(hits),
            summary=(
                "Different actors of the same race/kind kept issuing the "
                f"same low-confidence command (confidence <= {threshold}) "
                "across many turns.  This is a class-wide habit, not one "
                "actor stuck in a loop; see low_confidence_repeat for "
                "per-actor repeats."
            ),
            examples=examples,
            details={
                "min_repeat": min_repeat,
                "threshold": threshold,
                "most_actors": len(hits[0][1]["actors"]),
                "most_turns": max(len(g["turns"]) for _, g in hits),
            },
        )
    ]


def detect_missing_alternatives(records):
    """A real choice was made but no alternatives were recorded."""
    hits = []
    by_command = Counter()
    by_evidence = Counter()
    for record in records:
        if record.get("alternatives"):
            continue
        evidence = _choice_evidence(record)
        if evidence is None:
            continue
        hits.append(_example(record, evidence=evidence))
        by_command[_command(record).get("name")] += 1
        by_evidence[evidence.split(" ", 1)[0]] += 1
    if not hits:
        return []
    return [
        Finding(
            id="missing_alternatives",
            title="Choice recorded without alternatives",
            severity="low",
            count=len(hits),
            summary=(
                "The record shows an actual choice (a changed target, a "
                "ranking heuristic or a discrete ship order) but the "
                "alternatives list is empty, so the rejected options are lost."
            ),
            examples=hits[:5],
            details={
                "by_command": _counter_rows(by_command),
                "by_evidence": _counter_rows(by_evidence),
            },
        )
    ]


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

DETECTORS = (
    detect_waypoint_speed,
    detect_fuel_missions,
    detect_crowded_waypoints,
    detect_single_vector,
    detect_heuristic_only,
    detect_low_confidence_repeat,
    detect_low_confidence_class_repeat,
    detect_missing_alternatives,
)


@dataclass
class Report:
    """Result of :func:`analyze`, serialisable to JSON and Markdown."""

    records: int
    files: int
    aggregates: dict
    findings: list
    errors: list = field(default_factory=list)
    turn: int | None = None

    def to_dict(self):
        return {
            "sources": {
                "files": self.files,
                "records": self.records,
                "turn": self.turn,
                "errors": self.errors,
            },
            "aggregates": self.aggregates,
            "findings": [finding.to_dict() for finding in self.findings],
        }

    def to_markdown(self, top=5):
        lines = ["# Decision log analysis", ""]
        if self.turn is not None:
            lines.append(f"- turn filter: **{self.turn}**")
        lines.append(f"- files: **{self.files}**")
        lines.append(f"- records: **{self.records}**")
        lines.append(f"- parse errors: **{len(self.errors)}**")
        lines.append("")

        lines.extend(["## Aggregates", ""])
        sections = (
            ("by_kind", "Record kinds"),
            ("by_rule_prefix", "Rule sources"),
            ("by_command", "Commands"),
            ("by_actor_kind", "Actor kinds"),
            ("by_confidence", "Confidence"),
            ("by_race", "Races"),
        )
        for key, title in sections:
            rows = self.aggregates.get(key) or []
            if not rows:
                continue
            lines.extend([f"### {title}", "", "| key | count |", "|---|---:|"])
            for row in rows:
                lines.append(f"| `{row['key']}` | {row['count']} |")
            lines.append("")

        lines.extend(["## Findings (ranked)", ""])
        if not self.findings:
            lines.extend(["No findings.", ""])
        for number, finding in enumerate(self.findings, 1):
            lines.append(
                f"### {number}. [{finding.severity.upper()}] {finding.title}"
            )
            lines.append("")
            lines.append(f"- id: `{finding.id}`")
            lines.append(f"- count: **{finding.count}**")
            if finding.summary:
                lines.append(f"- {finding.summary}")
            if finding.details:
                details = json.dumps(finding.details, ensure_ascii=False)
                lines.append(f"- details: `{details}`")
            lines.append("")
            if finding.examples:
                lines.extend(
                    [
                        "| turn | race | actor | command | summary |",
                        "|---:|---:|---|---|---|",
                    ]
                )
                for example in finding.examples[:top]:
                    actor = example.get("actor") or {}
                    command = example.get("command") or {}
                    summary = str(example.get("summary", "")).replace("|", "\\|")
                    lines.append(
                        f"| {example.get('turn')} | {example.get('race')} | "
                        f"{actor.get('kind')}#{actor.get('id')} | "
                        f"{command.get('name')}="
                        f"{command.get('value')} | {summary} |"
                    )
                lines.append("")
        return "\n".join(lines).rstrip() + "\n"


def analyze(
    records,
    *,
    files=0,
    errors=None,
    turn=None,
    min_ships=5,
    min_repeat=3,
    low_confidence=0.5,
):
    """Aggregate *records* and run every detector, ranked by severity.

    ``turn-summary`` records are aggregate metrics, not decisions: they are
    counted in the aggregates but never handed to a detector.
    """
    detectable = [
        record for record in records if record_kind(record) != "turn-summary"
    ]
    findings = []
    for detector in DETECTORS:
        if detector is detect_crowded_waypoints or detector is detect_single_vector:
            findings.extend(detector(detectable, min_ships=min_ships))
        elif detector in (
            detect_low_confidence_repeat,
            detect_low_confidence_class_repeat,
        ):
            findings.extend(
                detector(
                    detectable,
                    min_repeat=min_repeat,
                    threshold=low_confidence,
                )
            )
        else:
            findings.extend(detector(detectable))
    findings.sort(
        key=lambda finding: (
            -SEVERITY_SCORES.get(finding.severity, 0),
            -finding.count,
            finding.id,
        )
    )
    return Report(
        records=len(records),
        files=files,
        aggregates=aggregate(records),
        findings=findings,
        errors=list(errors or []),
        turn=turn,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _write(text, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Aggregate and audit bot decision logs (JSONL)."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=["bot-logs"],
        help="JSONL file or directory (default: bot-logs)",
    )
    parser.add_argument(
        "--turn", type=int, default=None, help="only the turnNNN directory"
    )
    parser.add_argument(
        "--format",
        choices=("md", "json", "both"),
        default="md",
        help="what to emit (default: md)",
    )
    parser.add_argument("--out-dir", default=None, help="write files here")
    parser.add_argument("--md", default=None, help="explicit Markdown path")
    parser.add_argument("--json", dest="json_path", default=None,
                        help="explicit JSON path")
    parser.add_argument("--top", type=int, default=5,
                        help="examples per finding (default: 5)")
    parser.add_argument("--min-ships", type=int, default=5,
                        help="threshold for fleet detectors (default: 5)")
    parser.add_argument("--min-repeat", type=int, default=3,
                        help="turns needed for a repeat finding (default: 3)")
    parser.add_argument(
        "--low-confidence",
        type=float,
        default=0.5,
        help="confidence ceiling for the repeat detector (default: 0.5)",
    )
    args = parser.parse_args(argv)

    paths = [Path(path) for path in args.paths]
    files = []
    for path in paths:
        files.extend(discover_jsonl(path, turn=args.turn))
    records, errors = load_records(files)
    report = analyze(
        records,
        files=len(files),
        errors=errors,
        turn=args.turn,
        min_ships=args.min_ships,
        min_repeat=args.min_repeat,
        low_confidence=args.low_confidence,
    )

    markdown = report.to_markdown(top=args.top)
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"

    wrote = False
    if args.md:
        _write(markdown, args.md)
        wrote = True
    if args.json_path:
        _write(payload, args.json_path)
        wrote = True
    if args.out_dir:
        stem = f"turn{args.turn:03d}" if args.turn is not None else "all"
        if args.format in ("md", "both"):
            _write(markdown, Path(args.out_dir) / f"{stem}.md")
            wrote = True
        if args.format in ("json", "both"):
            _write(payload, Path(args.out_dir) / f"{stem}.json")
            wrote = True
    if not wrote:
        if args.format == "json":
            sys.stdout.write(payload)
        else:
            sys.stdout.write(markdown)

    for error in errors:
        print(
            f"warning: {error['file']}:{error['line']}: {error['error']}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
