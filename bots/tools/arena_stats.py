#!/usr/bin/env python3
"""Arena match statistics for the resilience sidebar.

The plugin only renders a small JSON document; this tool is the producer
that knows how to read an arena match (archived ``turns.tar.gz`` or the live
tmpfs work directory), count what our bot achieved and keep a small
registry of matches.

Output schemas::

    bots/bot_metrics/arena_matches.json   # registry, one record per match
    .opencode/resilience/arena.json       # what the TUI renders (format 2)

The display document is::

    {"format": 2, "updatedAt": "ISO",
     "run": {"name": "run-0004", "turn": 37, "turns": 100, "active": true},
     "averages": {"matches": 3, "rows": [{"label": "MP", ...}]},
     "last": {"matchId": "...", "rows": [{"label": "MP", ...}]}}

Only the MP seat (our bot) is reported: the arena no longer has a second
bot.  ``run.name`` is the series identifier (``MatchConfig.series_name``,
written as ``series`` in ``match.json``).

Usage::

    python -m bots.tools.arena_stats record /tmp/opencode/arena_try9/s409-...
    python -m bots.tools.arena_stats live /mnt/vgap-arena-ram/vgap-arena/s410-...
    python -m bots.tools.arena_stats sync DIR [DIR ...]
    python -m bots.tools.arena_stats show
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from bots.tools.bot_metrics import collect

__all__ = [
    "DISPLAY_FORMAT",
    "DISPLAY_PATH",
    "FIELDS",
    "REGISTRY_PATH",
    "average_rows",
    "build_display",
    "match_record",
    "record_match",
    "run_block",
    "update_live",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = Path(
    os.environ.get(
        "ARENA_STATS_REGISTRY",
        PROJECT_ROOT / "bots" / "bot_metrics" / "arena_matches.json",
    )
)
DISPLAY_PATH = Path(
    os.environ.get(
        "ARENA_STATS_DISPLAY",
        PROJECT_ROOT / ".opencode" / "resilience" / "arena.json",
    )
)
DISPLAY_FORMAT = 2
#: Display order of the averaged columns (the TUI renders them as a table).
FIELDS = (
    "planets",
    "bases",
    "ships",
    "factories",
    "mines",
    "alchemists",
    "dry",
    "score",
)
_TURN_DIR_RE = re.compile(r"(?:^|/)turn(\d+)(?:/|$)")


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


# ---------------------------------------------------------------------------
# One match -> one record
# ---------------------------------------------------------------------------
def _run_name(match: Path, match_json: dict, config: dict) -> str:
    """Series identifier of a match, with a readable fallback.

    New archives store it as ``series`` in ``match.json`` and
    ``series_name`` in the state config.  Old archives have neither: when
    the match sits in a series directory (a manifest or summary next to it)
    the directory name is used, otherwise ``"?"``.
    """
    name = (
        match_json.get("series")
        or config.get("series_name")
        or config.get("series")
    )
    if name:
        return str(name)
    parent = match.parent
    if (parent / "manifest.json").is_file() or (parent / "summary.json").is_file():
        return parent.name or "?"
    return "?"


def _meta(match: Path) -> dict:
    """Run name, seed, turns and progress from match.json or the live state."""
    match_json = _read_json(match / "match.json") or {}
    state = _read_json(match / "state.json") or {}
    progress = _read_json(match / "progress.json") or {}
    config = state.get("config") or {}
    seed = match_json.get("seed", config.get("seed"))
    turns = match_json.get("turns_requested", config.get("turns"))
    races = match_json.get("races") or {}
    mp_races = tuple(races.get("mp") or config.get("bot_races") or ())
    elapsed = float(
        match_json.get("duration_seconds")
        or state.get("elapsed")
        or progress.get("elapsed")
        or 0.0
    )
    turn = int(progress.get("turn") or state.get("completed") or turns or 0)
    return {
        "matchId": match.name,
        "run": _run_name(match, match_json, config),
        "seed": seed,
        "turns": int(turns or 0),
        "mpRaces": mp_races,
        "started": state.get("started") or match_json.get("started"),
        "elapsed": elapsed,
        "turn": turn,
        "finished": bool(match_json.get("finished"))
        or (turns is not None and turn >= int(turns)),
    }


#: Display field -> attribute of :class:`bots.tools.bot_metrics.RaceMetrics`.
#: ``dry`` and ``score`` are added in display order by :func:`_seat_row`.
_SEAT_ATTRS = {
    "planets": "planets",
    "bases": "bases",
    "ships": "ships",
    "factories": "factories",
    "mines": "mines",
    "alchemists": "alchemy",
}


def _seat_row(match: Path, races, turn: int, dry: int = 0) -> dict | None:
    if not races:
        return None
    rows = collect(match, turn=turn, races=list(races))
    if not rows:
        return None
    row = {
        field: sum(getattr(item, attr) for item in rows)
        for field, attr in _SEAT_ATTRS.items()
    }
    row["dry"] = int(dry)
    row["score"] = sum(item.score for item in rows)
    return row


# ---------------------------------------------------------------------------
# Dry ships: the bot's last turn summary (logs.tar.gz) or metrics.json
# ---------------------------------------------------------------------------
def _turn_summary_dry(text: str) -> int | None:
    """Dry ships of the turn-summary records in one JSONL file."""
    total = 0
    found = False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        command = record.get("command") or {}
        if (
            record.get("kind") != "turn-summary"
            and command.get("name") != "turn-summary"
        ):
            continue
        inputs = record.get("inputs") or {}
        value = inputs.get("dry_ships", inputs.get("dry"))
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        total += int(value)
        found = True
    return total if found else None


def _jsonl_turn(name: str) -> int | None:
    found = _TURN_DIR_RE.search(f"/{name}")
    return int(found.group(1)) if found else None


def _log_entries(match: Path):
    """``(name, text)`` of the MP decision logs, archive first, live second."""
    archive = match / "logs.tar.gz"
    if archive.is_file():
        try:
            with tarfile.open(archive, "r:gz") as tar:
                for member in tar:
                    if not member.isfile() or not member.name.endswith(".jsonl"):
                        continue
                    if "/decisions/mp/" not in f"/{member.name}":
                        continue
                    handle = tar.extractfile(member)
                    if handle is None:
                        continue
                    yield member.name, handle.read().decode("utf-8", "replace")
        except (OSError, tarfile.TarError):
            return
        return
    decisions = match / "sandboxes" / "mp" / "decisions"
    if not decisions.is_dir():
        return
    for path in sorted(decisions.glob("**/*.jsonl")):
        try:
            yield path.as_posix(), path.read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            continue


def _latest_dry(entries) -> int | None:
    """Sum the dry ships of the newest turn summary among *entries*."""
    latest: int | None = None
    total = 0
    for name, text in entries:
        number = _jsonl_turn(name)
        if number is None:
            continue
        value = _turn_summary_dry(text)
        if value is None:
            continue
        if latest is None or number > latest:
            latest, total = number, value
        elif number == latest:
            total += value
    return total if latest is not None else None


def _metrics_dry(match: Path) -> int | None:
    """Dry ships from the newest metrics.json snapshot, when it carries them."""
    snapshots = (_read_json(match / "metrics.json") or {}).get("snapshots")
    if not isinstance(snapshots, dict) or not snapshots:
        return None
    numbers: list[int] = []
    for key in snapshots:
        try:
            numbers.append(int(key))
        except (TypeError, ValueError):
            continue
    if not numbers:
        return None
    entries = snapshots.get(str(max(numbers))) or []
    total = 0
    found = False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        value = entry.get("dry", entry.get("dry_ships"))
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        total += int(value)
        found = True
    return total if found else None


def _dry_ships(match: Path) -> int:
    """Dry ships of the last turn summary, else metrics.json, else 0."""
    from_logs = _latest_dry(_log_entries(match))
    if from_logs is not None:
        return from_logs
    from_metrics = _metrics_dry(match)
    if from_metrics is not None:
        return from_metrics
    return 0


def match_record(match: Path) -> dict:
    """Metrics of our seat at the played turn, ready for the registry."""
    match = Path(match)
    meta = _meta(match)
    turn = max(1, meta["turn"] or meta["turns"] or 1)
    record = {
        "matchId": meta["matchId"],
        "run": meta["run"],
        "seed": meta["seed"],
        "turns": meta["turns"],
        "started": meta["started"],
        "duration": round(meta["elapsed"], 3),
        "finished": meta["finished"],
        "turn": turn,
    }
    mp = _seat_row(match, meta["mpRaces"], turn, dry=_dry_ships(match))
    if mp is not None:
        record["mp"] = mp
    return record


# ---------------------------------------------------------------------------
# Registry -> display document
# ---------------------------------------------------------------------------
def _load_registry() -> dict:
    data = _read_json(REGISTRY_PATH)
    if data is None:
        return {}
    return {
        key: value
        for key, value in data.items()
        if isinstance(value, dict) and value.get("matchId")
    }


def average_rows(records: list[dict]) -> list[dict]:
    """The single MP row, averaged over every record with bot metrics."""
    rows = [
        record["mp"]
        for record in records
        if isinstance(record.get("mp"), dict)
    ]
    if not rows:
        return []
    return [
        {
            "label": "MP",
            **{
                field: sum(row.get(field, 0) for row in rows) / len(rows)
                for field in FIELDS
            },
        }
    ]


def _last_record(records: list[dict]) -> dict | None:
    if not records:
        return None
    return max(
        records,
        key=lambda record: (record.get("started") or "", record.get("matchId") or ""),
    )


def run_block(records: list[dict], work_match: Path | None = None) -> dict:
    """Run line: series name, progress and whether a match is running."""
    if work_match is not None:
        work_match = Path(work_match)
        progress = _read_json(work_match / "progress.json") or {}
        state = _read_json(work_match / "state.json") or {}
        config = state.get("config") or {}
        meta = _meta(work_match)
        turn = int(progress.get("turn") or state.get("completed") or 0)
        turns = int(progress.get("turns") or config.get("turns") or 0)
        known = any(
            record.get("matchId") == work_match.name for record in records
        )
        # A match stays active through finalisation (VPA replay, archive
        # sync): it only enters the registry at the very end.
        return {
            "name": meta["run"],
            "turn": turn,
            "turns": turns,
            "active": not known,
        }
    last = _last_record(records)
    if last is None:
        return {"name": "?", "turn": 0, "turns": 0, "active": False}
    return {
        "name": str(last.get("run") or "?"),
        "turn": int(last.get("turn") or 0),
        "turns": int(last.get("turns") or 0),
        "active": False,
    }


def build_display(
    records: list[dict], work_match: Path | None = None
) -> dict:
    last = _last_record(records)
    return {
        "format": DISPLAY_FORMAT,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "run": run_block(records, work_match),
        "averages": {
            "matches": len(records),
            "rows": average_rows(records),
        },
        "last": (
            {
                "matchId": last.get("matchId"),
                "rows": average_rows([last]),
            }
            if last
            else None
        ),
    }


# ---------------------------------------------------------------------------
# Public operations
# ---------------------------------------------------------------------------
def record_match(match: Path, *, display: Path = DISPLAY_PATH) -> dict:
    """Upsert one match in the registry and rewrite the display document."""
    match = Path(match)
    registry = _load_registry()
    record = match_record(match)
    registry[record["matchId"]] = record
    _write_json(REGISTRY_PATH, registry)
    records = list(registry.values())
    document = build_display(records)
    _write_json(display, document)
    return record


def update_live(
    work_match: Path, *, display: Path = DISPLAY_PATH
) -> dict:
    """Refresh only the ``run`` block while a match is running."""
    registry = _load_registry()
    records = list(registry.values())
    existing = _read_json(display) or {}
    if existing.get("format") != DISPLAY_FORMAT or "averages" not in existing:
        existing = build_display(records, Path(work_match))
    else:
        existing = dict(existing)
        existing["updatedAt"] = datetime.now(timezone.utc).isoformat()
        existing["run"] = run_block(records, Path(work_match))
    _write_json(display, existing)
    return existing


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.arena_stats",
        description="Arena statistics for the resilience sidebar",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record", help="add one match to the registry")
    record.add_argument("match", type=Path)
    live = sub.add_parser("live", help="update the current run block")
    live.add_argument("match", type=Path)
    sync = sub.add_parser("sync", help="record several matches")
    sync.add_argument("matches", type=Path, nargs="+")
    sync.add_argument("--live", type=Path, default=None)
    sub.add_parser("show", help="print the display document")
    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            print(json.dumps(record_match(args.match), ensure_ascii=False))
        elif args.command == "live":
            print(json.dumps(update_live(args.match), ensure_ascii=False))
        elif args.command == "sync":
            for match in args.matches:
                print(json.dumps(record_match(match), ensure_ascii=False))
            if args.live is not None:
                update_live(args.live)
        else:
            print(DISPLAY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
