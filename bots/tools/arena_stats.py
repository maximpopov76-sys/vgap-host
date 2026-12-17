#!/usr/bin/env python3
"""Arena match statistics for the resilience sidebar widget.

The plugin renders one declarative widget per project; this tool is the
producer that reads an arena match (archived ``turns.tar.gz`` or the live
tmpfs work directory), counts what our bot achieved, keeps a small registry
of matches and writes the widget layout.

Output files::

    bots/bot_metrics/arena_matches.json      # registry, one record per match
    .opencode/resilience/widget.json         # sidebar widget (schema 1)

The widget document is::

    {"schema": 1, "id": "vgap-arena", "updatedAt": "ISO", "ttlMs": ...,
     "layout": [{"type": "line", ...}, {"type": "table", ...}, ...]}

The layout is a run line (series name, TURN, optional progress), a header
line, an ``Avg`` line averaged over every recorded match and a ``Last`` line
for the newest one, plus the quality lines ``Q``/``M``/``P`` measured by the
pattern probes.  Only the MP seat (our bot) is reported: the arena no longer
has a second bot.  ``run.name`` is the series identifier
(``MatchConfig.series_name``, written as ``series`` in ``match.json``).

Every metric cell is two segments: the number keeps its metric role and the
arrow against ``Avg`` is coloured separately -- ``↑``/``↓`` green when the
change is an improvement, red when it is not, ``=`` muted.  Growth is good
for every metric except ``DRY`` (dry ships).  ``Avg`` has no arrows: its
arrow slot is a muted space, so columns never shift.  Rows are compact: no
separator segments, each value reserves one character for the arrow.

The widget document also carries ``legend``: short ``line`` nodes explaining
the columns, rows and quality probes.  The ``P`` line ends with a green
``ЛЕГЕНДА`` segment carrying ``action: legend``; the plugin toggles the
legend on click.

Metric columns: ``PL`` planets, ``BS`` bases, ``SHP`` ships, ``MND`` mined
resources in Mt (``RaceMetrics.mined`` is in kt, divided by 1000), ``ALC``
alchemists, ``DRY`` dry ships and ``TimS`` score.  The registry also keeps
``htech``, ``warships`` and ``freighters`` for future rows.

Quality lines: ``Q`` decision quality (``fwe`` first-wave empty cargo, lower
is better; ``use`` useful missions %), ``M`` task-management degradation
(``ch`` intent-owner churn, ``h`` handoff-to-hold, ``wo`` write-offs; lower
is better) and ``P`` passed/checked probes.  Probes are optional: ``record``
does not measure them, ``backfill`` does, so quality rows of a new match
appear after the next backfill.

The old ``.opencode/resilience/arena.json`` (format 2) is no longer read by
the plugin.  ``migrate`` converts it into the new widget without losing the
recorded averages/last values.

Usage::

    python -m bots.tools.arena_stats record /tmp/opencode/arena_try9/s409-...
    python -m bots.tools.arena_stats live /mnt/vgap-arena-ram/vgap-arena/s410-...
    python -m bots.tools.arena_stats sync DIR [DIR ...]
    python -m bots.tools.arena_stats backfill [--root DIR ...]
    python -m bots.tools.arena_stats migrate [arena.json] [--to widget.json]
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
from bots.tools.pattern_probes import probe_match

__all__ = [
    "DISPLAY_PATH",
    "FIELDS",
    "LEGACY_DISPLAY_PATH",
    "REGISTRY_PATH",
    "TABLE_HEADER",
    "WIDGET_ID",
    "WIDGET_SCHEMA",
    "average_probes",
    "average_rows",
    "backfill",
    "build_display",
    "match_probes",
    "match_record",
    "migrate_legacy",
    "record_match",
    "run_block",
    "update_live",
    "widget_from_legacy",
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
        PROJECT_ROOT / ".opencode" / "resilience" / "widget.json",
    )
)
#: The format-2 document the old plugin rendered; only ``migrate`` reads it.
LEGACY_DISPLAY_PATH = PROJECT_ROOT / ".opencode" / "resilience" / "arena.json"
#: Where ``backfill`` looks for the match archives, in priority order.  The
#: R5 panel archives hold the freshest mined totals; older matches live in
#: ``arena/matches``.
DEFAULT_ARCHIVE_ROOTS = (
    Path("/tmp/opencode/r5-panel/matches-off"),
    Path("/tmp/opencode/r5-panel/matches-enforce"),
    PROJECT_ROOT / "arena" / "matches",
)
WIDGET_SCHEMA = 1
WIDGET_ID = "vgap-arena"
#: The widget goes muted after this long without an update.
DISPLAY_TTL_MS = 6 * 60 * 60 * 1000
#: Sidebar width the run line tries to stay within.
LINE_WIDTH = 40
#: Display order of the averaged columns (the widget renders them as a table).
FIELDS = (
    "planets",
    "bases",
    "ships",
    "mined",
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
#: ``factories``/``mines`` stay in the record for old readers but are no
#: longer shown: the widget reports mined resources instead.
_SEAT_ATTRS = {
    "planets": "planets",
    "bases": "bases",
    "ships": "ships",
    "mined": "mined",
    "alchemists": "alchemy",
    "factories": "factories",
    "mines": "mines",
    # Kept in the registry for future widget rows, not shown in FIELDS.
    "htech": "htech",
    "warships": "warships",
    "freighters": "freighters",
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


def match_probes(match: Path) -> dict:
    """Compact quality probes of one match: values plus pass/check counts."""
    report = probe_match(Path(match))
    values = {}
    checked = passed = 0
    for item in report.get("probes") or []:
        if not isinstance(item, dict):
            continue
        checked += 1
        value = item.get("value")
        if value is None:
            continue
        passed += 1
        values[str(item.get("probe"))] = value
    return {
        "probes": values,
        "probes_checked": checked,
        "probes_passed": passed,
    }


def match_record(match: Path, *, probes: bool = False) -> dict:
    """Metrics of our seat at the played turn, ready for the registry.

    ``probes=True`` also measures the quality probes (slow); ``record`` leaves
    them out, so quality rows of a new match appear after a ``backfill``.
    """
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
    if probes:
        record.update(match_probes(match))
    return record


# ---------------------------------------------------------------------------
# Registry -> sidebar widget
# ---------------------------------------------------------------------------
#: Table header: an empty label cell plus one column per :data:`FIELDS` entry.
TABLE_HEADER = ("", "PL", "BS", "SHP", "MND", "ALC", "DRY", "TimS")
#: Role of each value cell.  ``dry`` is coloured from its value.
TABLE_ROLES = (
    "green",
    "blue",
    "yellow",
    "purple",
    "orange",
    None,
    "green",
)
#: Whether a higher value is better; everything grows with the game except
#: dry ships (fewer is better).
FIELD_BETTER = {field: field != "dry" for field in FIELDS}
#: Quality rows below the table: label and ``(probe, short, higher is better)``.
PROBE_ROWS = (
    (
        "Q",
        (
            ("first_wave_empty_cargo_count", "fwe", False),
            ("useful_mission_pct", "use", True),
        ),
    ),
    (
        "M",
        (
            ("intent_owner_churn_pct", "ch", False),
            ("handoff_to_hold_pct", "h", False),
            ("write_off_count", "wo", False),
        ),
    ),
)
_LAYOUT_TYPES = frozenset({"line", "text", "table", "kv", "rows", "bars"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def average_probes(records: list[dict]) -> dict:
    """Mean of every probe over the records that carry probes."""
    rows = [record for record in records if isinstance(record.get("probes"), dict)]
    names = {name for row in rows for name in row["probes"]}
    averaged = {}
    for name in names:
        values = [
            float(row["probes"][name]) for row in rows if name in row["probes"]
        ]
        if values:
            averaged[name] = sum(values) / len(values)
    return averaged


def _average_counter(records: list[dict], field: str) -> float | None:
    values = [
        float(record[field])
        for record in records
        if isinstance(record.get(field), (int, float))
    ]
    return sum(values) / len(values) if values else None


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


# -- widget primitives ------------------------------------------------------
def _cell(value) -> str:
    """A metric as a rounded integer cell; missing values render as 0."""
    try:
        return str(int(round(float(value))))
    except (TypeError, ValueError):
        return "0"


def _mined_cell(value) -> str:
    """Mined resources in Mt, at most four characters (the game counts kt)."""
    try:
        megatons = float(value) / 1000.0
    except (TypeError, ValueError):
        megatons = 0.0
    if megatons < 100:
        return f"{megatons:.1f}"
    return f"{megatons:.0f}"


#: Special cell formatters; every other field uses :func:`_cell`.
_CELL_FORMATTERS = {"mined": _mined_cell}


def _dry_role(value) -> str:
    return "red" if _cell(value) != "0" and float(value or 0) > 0 else "green"


def _number(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _change(value, reference, better: bool) -> tuple[str, str]:
    """Arrow and role of a change: direction from the sign, colour by sense."""
    current, previous = _number(value), _number(reference)
    delta = current - previous
    if abs(delta) <= 1e-9:
        return "=", "muted"
    up = delta > 0
    improved = up if better else not up
    return ("↑" if up else "↓"), ("green" if improved else "red")


def _metric_role(field: str, value) -> str:
    role = TABLE_ROLES[FIELDS.index(field)]
    return _dry_role(value) if role is None else role


def _metric_widths(
    average: list[dict], last: list[dict], arrows: bool = True
) -> list[int]:
    """Widths of the compact rows: each value keeps one arrow slot."""
    widths = [max(len("Avg"), len("Last")) + 1]  # trailing space after label
    for index, field in enumerate(FIELDS):
        format_cell = _CELL_FORMATTERS.get(field, _cell)
        lengths = [len(TABLE_HEADER[index + 1])]
        for seat in (average, last):
            if seat:
                # One character is always reserved for ↑/↓/= (a muted space
                # when there is no comparison), so columns never shift.
                lengths.append(len(format_cell(seat[0].get(field, 0))) + 1)
        widths.append(max(lengths))
    return widths


def _fit_metric_widths(widths: list[int]) -> list[int]:
    """Trim the widest columns only if the compact line exceeds 40 columns."""
    widths = list(widths)
    minimum = [max(len("Avg"), len("Last")) + 1] + [
        len(header) + 1 for header in TABLE_HEADER[1:]
    ]
    while sum(widths) > LINE_WIDTH:
        slack = [
            (width - floor, index)
            for index, (width, floor) in enumerate(zip(widths, minimum))
            if width > floor
        ]
        if not slack:
            break
        _, index = max(slack)
        widths[index] -= 1
    return widths


def _join_cells(cells: list[list[dict]]) -> list[dict]:
    """Concatenate cell segments: padding, not separators, aligns columns."""
    return [segment for cell in cells for segment in cell]


def _line_length(node: dict) -> int:
    return sum(len(segment["text"]) for segment in node["segments"])


def _header_line(widths: list[int]) -> dict:
    cells = [[{"text": TABLE_HEADER[0].center(widths[0]), "role": "muted"}]]
    for header, width in zip(TABLE_HEADER[1:], widths[1:]):
        cells.append([{"text": header.center(width), "role": "muted"}])
    return {
        "type": "line",
        "kind": "header",
        "segments": [
            {**segment, "role": "muted"}
            for segment in _join_cells(cells)
        ],
    }


def _metric_line(
    kind: str,
    seat: dict,
    label: str,
    label_role: str,
    widths: list[int],
    reference: dict | None = None,
) -> dict:
    cells = [[{"text": label.ljust(widths[0]), "role": label_role}]]
    for index, field in enumerate(FIELDS, start=1):
        width = widths[index]
        value = seat.get(field, 0)
        text = _CELL_FORMATTERS.get(field, _cell)(value)
        role = _metric_role(field, value)
        marker, arrow_role = " ", "muted"
        if reference is not None:
            marker, arrow_role = _change(
                value, reference.get(field, 0), FIELD_BETTER[field]
            )
        cells.append(
            [
                {"text": text[: max(0, width - 1)].rjust(width - 1), "role": role},
                {"text": marker, "role": arrow_role},
            ]
        )
    return {"type": "line", "kind": kind, "segments": _join_cells(cells)}


def _run_line(run: dict, matches: int | None = None) -> tuple[dict, bool]:
    """The run line and whether the match count fits on it."""
    name = str(run.get("name") or "?")
    turn = int(run.get("turn") or 0)
    turns = int(run.get("turns") or 0)
    active = bool(run.get("active"))
    segments = [{"text": name, "role": "orange"}]
    if active:
        segments[0]["blink"] = True
    segments.append({"text": " TURN:", "role": "muted"})
    segments.append({"text": str(turn), "role": "orange"})
    length = len(name) + len(" TURN:") + len(str(turn))
    matches_shown = False
    if turns > 0 and length + len(f"/{turns}") <= LINE_WIDTH:
        segments.append({"text": f"/{turns}", "role": "muted"})
    elif matches is not None and length + len(f" matches:{matches}") <= LINE_WIDTH:
        segments.append({"text": f" matches:{matches}", "role": "muted"})
        matches_shown = True
    return {"type": "line", "kind": "run", "segments": segments}, matches_shown


def _probe_text(name: str, value, decimals: int = 1) -> str:
    if value is None:
        return "-"
    number = float(value)
    if name.endswith("_pct"):
        return f"{number:.{decimals}f}"
    return f"{number:.0f}"


def _quality_segments(
    label: str,
    specs,
    average: dict,
    last: dict,
    decimals: int,
) -> list[dict]:
    segments = [{"text": label, "role": "orange"}]
    for name, short, better in specs:
        mean, current = average.get(name), last.get(name)
        if mean is None and current is None:
            continue
        segments.append({"text": f" {short}", "role": "muted"})
        if mean is not None:
            segments.append(
                {"text": _probe_text(name, mean, decimals), "role": "text"}
            )
        if current is not None:
            if mean is not None:
                segments.append({"text": "→", "role": "muted"})
            segments.append(
                {"text": _probe_text(name, current, decimals), "role": "text"}
            )
            if mean is not None:
                marker, role = _change(current, mean, better)
                segments.append({"text": marker, "role": role})
    return segments


def _quality_line(
    label: str, specs, average: dict, last: dict
) -> dict | None:
    node = {
        "type": "line",
        "kind": f"quality-{label.lower()}",
        "segments": _quality_segments(label, specs, average, last, 1),
    }
    if len(node["segments"]) <= 1:
        return None
    if _line_length(node) > LINE_WIDTH:
        node["segments"] = _quality_segments(label, specs, average, last, 0)
    return node


def _probe_summary(records: list[dict]) -> dict:
    rows = [record for record in records if isinstance(record.get("probes"), dict)]
    last = _last_record(records)
    return {
        "average": average_probes(records),
        "last": dict(last.get("probes") or {}) if last else {},
        "avg_passed": _average_counter(rows, "probes_passed"),
        "avg_checked": _average_counter(rows, "probes_checked"),
        "last_passed": last.get("probes_passed") if last else None,
        "last_checked": last.get("probes_checked") if last else None,
    }


#: Short reference shown on click; every line fits the 40-column sidebar.
LEGEND_LINES = (
    "PL планеты  BS базы  SHP корабли",
    "MND добыча Mt (kt/1000)  ALC алхимики",
    "DRY сухие корабли  TimS Tim score",
    "Avg среднее  Last последний матч",
    "↑/↓ Last−Avg: зелёный = лучше",
    "красный = хуже (DRY наоборот)",
    "Q fwe first_wave_empty_cargo_count",
    "  меньше лучше",
    "Q use useful_mission_pct - больше лучше",
    "M ch intent_owner_churn_pct",
    "  ch меньше лучше",
    "M h handoff_to_hold_pct - меньше лучше",
    "M wo write_off_count - меньше лучше",
    "P passed/checked проб - больше лучше",
    "Клик ЛЕГЕНДА - справка",
)


def _legend() -> list[dict]:
    """Declarative legend nodes for the widget's ``legend`` field."""
    return [
        {
            "type": "line",
            "segments": [{"text": text, "role": "muted"}],
        }
        for text in LEGEND_LINES
    ]


def _legend_segment() -> dict:
    return {"text": "ЛЕГЕНДА", "role": "green", "action": "legend"}


def _passed_line(summary: dict) -> dict | None:
    avg_passed, avg_checked = summary["avg_passed"], summary["avg_checked"]
    last_passed, last_checked = summary["last_passed"], summary["last_checked"]
    if avg_passed is None and last_passed is None:
        return None
    segments = [{"text": "P", "role": "orange"}]
    if avg_passed is not None and avg_checked:
        segments.append({"text": " ", "role": "muted"})
        segments.append(
            {
                "text": f"{round(avg_passed)}/{round(avg_checked)}",
                "role": "text",
            }
        )
    if last_passed is not None and last_checked:
        segments.append(
            {"text": "→" if avg_passed is not None and avg_checked else " ",
             "role": "muted"}
        )
        segments.append(
            {"text": f"{round(last_passed)}/{round(last_checked)}", "role": "text"}
        )
        if avg_passed is not None and avg_checked:
            marker, role = _change(
                last_passed / last_checked, avg_passed / avg_checked, True
            )
            segments.append({"text": marker, "role": role})
    used = sum(len(segment["text"]) for segment in segments)
    padding = LINE_WIDTH - used - len(_legend_segment()["text"])
    if padding >= 0:
        segments.append({"text": " " * padding, "role": "muted"})
        segments.append(_legend_segment())
    return {"type": "line", "kind": "quality-p", "segments": segments}


def _legend_link_line() -> dict:
    """Legend link on its own line, right-aligned, when P is too long."""
    return {
        "type": "line",
        "kind": "legend-link",
        "segments": [
            {"text": " " * (LINE_WIDTH - len(_legend_segment()["text"])),
             "role": "muted"},
            _legend_segment(),
        ],
    }


def _layout(
    run: dict,
    matches: int | None,
    average: list[dict],
    last: list[dict],
    last_match: str | None = None,
    compare: bool = True,
    quality: dict | None = None,
) -> list[dict]:
    """A valid layout: run line, the metric lines and optional quality lines."""
    line, matches_shown = _run_line(run, matches)
    layout = [line]
    if matches and not matches_shown:
        layout.append(
            {
                "type": "text",
                "kind": "matches",
                "text": f"matches: {matches}",
                "role": "muted",
            }
        )
    reference = average[0] if compare and average and last else None
    rows = []
    if average:
        rows.append(("Avg", average[0], "green"))
    if last:
        rows.append(("Last", last[0], "blue"))
    if rows:
        widths = _fit_metric_widths(
            _metric_widths(average, last, arrows=reference is not None)
        )
        layout.append(_header_line(widths))
        for index, (label, seat, label_role) in enumerate(rows):
            layout.append(
                _metric_line(
                    label.lower(),
                    seat,
                    label,
                    label_role,
                    widths,
                    reference if index else None,
                )
            )
    if quality:
        for label, specs in PROBE_ROWS:
            node = _quality_line(
                label, specs, quality["average"], quality["last"]
            )
            if node:
                layout.append(node)
        passed = _passed_line(quality)
        if passed:
            layout.append(passed)
            if not any(
                segment.get("action") == "legend"
                for segment in passed["segments"]
            ):
                layout.append(_legend_link_line())
    if last and last_match:
        layout.append(
            {
                "type": "kv",
                "kind": "match",
                "items": [
                    {
                        "label": "match",
                        "value": str(last_match),
                        "role": "muted",
                    }
                ],
            }
        )
    return layout


def build_display(
    records: list[dict], work_match: Path | None = None
) -> dict:
    """Build the sidebar widget document from the registry records."""
    last = _last_record(records)
    comparable = sum(
        1 for record in records if isinstance(record.get("mp"), dict)
    ) > 1
    return {
        "schema": WIDGET_SCHEMA,
        "id": WIDGET_ID,
        "updatedAt": _now_iso(),
        "ttlMs": DISPLAY_TTL_MS,
        "layout": _layout(
            run_block(records, work_match),
            len(records),
            average_rows(records),
            average_rows([last]) if last else [],
            last.get("matchId") if last else None,
            compare=comparable,
            quality=_probe_summary(records),
        ),
        "legend": _legend(),
    }


def widget_from_legacy(legacy: dict) -> dict:
    """Convert a format-2 ``arena.json`` document into a widget document."""
    if not isinstance(legacy, dict):
        raise ValueError("legacy arena document is not a JSON object")
    run = legacy.get("run") if isinstance(legacy.get("run"), dict) else {}
    averages = (
        legacy.get("averages")
        if isinstance(legacy.get("averages"), dict)
        else {}
    )
    last = legacy.get("last") if isinstance(legacy.get("last"), dict) else {}
    average = [
        row for row in averages.get("rows") or [] if isinstance(row, dict)
    ]
    last_rows = [
        row for row in last.get("rows") or [] if isinstance(row, dict)
    ]
    matches = averages.get("matches")
    try:
        matches = int(matches) if matches is not None else None
    except (TypeError, ValueError):
        matches = None
    return {
        "schema": WIDGET_SCHEMA,
        "id": WIDGET_ID,
        "updatedAt": _now_iso(),
        "ttlMs": DISPLAY_TTL_MS,
        "producer": "bots.tools.arena_stats (migrated from arena.json)",
        "legend": _legend(),
        "layout": _layout(run, matches, average, last_rows, last.get("matchId")),
    }


def migrate_legacy(
    legacy_path: Path = LEGACY_DISPLAY_PATH, *, display: Path = DISPLAY_PATH
) -> dict:
    """Convert the old ``arena.json`` into ``widget.json`` and return it."""
    legacy_path = Path(legacy_path)
    legacy = _read_json(legacy_path)
    if legacy is None:
        raise ValueError(f"cannot read legacy arena document: {legacy_path}")
    document = widget_from_legacy(legacy)
    _write_json(Path(display), document)
    return document


# ---------------------------------------------------------------------------
# Public operations
# ---------------------------------------------------------------------------
def record_match(match: Path, *, display: Path = DISPLAY_PATH) -> dict:
    """Upsert one match in the registry and rewrite the widget document."""
    match = Path(match)
    registry = _load_registry()
    record = match_record(match)
    registry[record["matchId"]] = record
    _write_json(REGISTRY_PATH, registry)
    records = list(registry.values())
    document = build_display(records)
    _write_json(display, document)
    return record


def _archive_series(match: Path) -> str | None:
    """Series name of an archive: ``match.json`` first, then the live config."""
    match_json = _read_json(match / "match.json") or {}
    series = match_json.get("series")
    if series:
        return str(series)
    config = (_read_json(match / "state.json") or {}).get("config") or {}
    name = config.get("series_name") or config.get("series")
    return str(name) if name else None


def _backfill_archive(match_id: str, run, roots: list[Path]) -> Path | None:
    """Archive of *match_id*, preferring the one from the record's run."""
    candidates = [
        root / match_id
        for root in roots
        if (root / match_id / "match.json").is_file()
    ]
    if not candidates:
        return None
    if run:
        for match in candidates:
            if _archive_series(match) == str(run):
                return match
    return candidates[0]


def backfill(
    roots=DEFAULT_ARCHIVE_ROOTS,
    *,
    registry: Path = REGISTRY_PATH,
    display: Path = DISPLAY_PATH,
) -> dict:
    """Recompute registry records from their archives and rewrite the widget.

    Old records may predate ``mined`` (and ``htech``/``warships``/
    ``freighters``).  Each match id is looked up under *roots*; an archive
    whose series matches the recorded ``run`` wins over the root order, and
    the root order is the fallback.  :func:`match_record` then rebuilds the
    metrics with the current collector.  The existing ``run`` label is
    preserved so the sidebar keeps the same series name.  Returns the new
    widget document.
    """
    stored = _read_json(Path(registry)) or {}
    roots = [Path(root) for root in roots]
    updated = {}
    for key, record in stored.items():
        if not isinstance(record, dict) or not record.get("matchId"):
            continue
        merged = dict(record)
        match = _backfill_archive(
            str(record["matchId"]), record.get("run"), roots
        )
        if match is not None:
            merged.update(match_record(match, probes=True))
            if record.get("run"):
                merged["run"] = record["run"]
        updated[key] = merged
    _write_json(Path(registry), updated)
    document = build_display(list(updated.values()))
    _write_json(Path(display), document)
    return document


def _is_widget(document) -> bool:
    if not isinstance(document, dict):
        return False
    if document.get("schema") != WIDGET_SCHEMA:
        return False
    layout = document.get("layout")
    return isinstance(layout, list) and any(
        isinstance(node, dict) and node.get("type") in _LAYOUT_TYPES
        for node in layout
    )


def update_live(
    work_match: Path, *, display: Path = DISPLAY_PATH
) -> dict:
    """Refresh the run line and ``updatedAt`` while a match is running.

    The Avg/Last tables are kept as they are.  A missing or legacy document
    (the old format-2 ``arena.json``) is rebuilt from the registry instead.
    """
    registry = _load_registry()
    records = list(registry.values())
    run = run_block(records, Path(work_match))
    existing = _read_json(display)
    if not _is_widget(existing):
        existing = build_display(records, Path(work_match))
    else:
        existing = dict(existing)
        existing["updatedAt"] = _now_iso()
        existing.setdefault("legend", _legend())
        layout = [
            dict(node) if isinstance(node, dict) else node
            for node in existing.get("layout") or []
        ]
        line, _ = _run_line(run, len(records))
        replaced = False
        for index, node in enumerate(layout):
            if isinstance(node, dict) and node.get("kind") == "run":
                layout[index] = line
                replaced = True
                break
        if not replaced:
            for index, node in enumerate(layout):
                if isinstance(node, dict) and node.get("type") in {"line", "text"}:
                    layout[index] = line
                    replaced = True
                    break
        if not replaced:
            layout.insert(0, line)
        existing["layout"] = layout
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
    migrate = sub.add_parser(
        "migrate", help="convert the legacy arena.json into widget.json"
    )
    migrate.add_argument(
        "legacy", type=Path, nargs="?", default=LEGACY_DISPLAY_PATH
    )
    migrate.add_argument("--to", type=Path, default=DISPLAY_PATH)
    back = sub.add_parser("backfill", help="recompute registry metrics from archives")
    back.add_argument(
        "--root",
        type=Path,
        action="append",
        dest="roots",
        help="archive parent directory (repeatable, highest priority first)",
    )
    back.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    back.add_argument("--to", type=Path, default=DISPLAY_PATH)
    sub.add_parser("show", help="print the widget document")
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
        elif args.command == "migrate":
            document = migrate_legacy(args.legacy, display=args.to)
            print(json.dumps(document, ensure_ascii=False))
        elif args.command == "backfill":
            document = backfill(
                args.roots or DEFAULT_ARCHIVE_ROOTS,
                registry=args.registry,
                display=args.to,
            )
            print(json.dumps(document, ensure_ascii=False))
        elif DISPLAY_PATH.is_file():
            print(DISPLAY_PATH.read_text(encoding="utf-8"))
        else:
            print(
                json.dumps(
                    build_display(list(_load_registry().values())),
                    ensure_ascii=False,
                    indent=2,
                )
            )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
