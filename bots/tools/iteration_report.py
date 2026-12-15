#!/usr/bin/env python3
"""Structured report of one arena iteration.

Joins everything the pipeline already stores -- series summary (timings),
match archives (per-race snapshots, scores), the LLM pattern analysis and the
metrics history -- into the report the user reads:

1. run number, start/end, total time;
2. time split: bot turns, digest compression, galaxy rebuild (VPA replay);
3. patterns/errors per race, average turn time, alchemist build turns;
4. planets per race; 5. ships; 6. bases; 7. factories; 8. mines;
9. Tim's score table at turn 100, top-3 winners vs the rest;
10. dynamics against the previous iterations (fixed/kept/new patterns).

Sections 3-8 are metric ranges (min/average/max) over the turn-20/50/100
snapshots of ``metrics.json``; everything a race did in a turn is already in
the archive, so no game database is opened here.

Usage::

    python -m bots.tools.iteration_report --series arena/series/iter-0006 \\
        --analysis arena/analysis/iter-0005 --out arena/analysis/report-0006.md
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import tarfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/tools/iteration_report.py``
    sys.path.insert(0, str(ROOT))

from bots.tools.decision_digest import coverage_summary  # noqa: E402

__all__ = ["build_report", "main", "pattern_names", "render_report"]

METRIC_FIELDS = (
    ("planets", "Планеты"),
    ("ships", "Корабли"),
    ("bases", "Базы"),
    ("factories", "Фабрики"),
    ("mines", "Шахты"),
)
SEVERITY_ORDER = ("high", "medium", "low")
PATTERN_HEADING = re.compile(r"^## \[(\w+)\] `?([^`\n]+?)`?\s*$")

#: Host warnings worth counting, with the marker found in the message text.
WARNING_MARKERS = (
    ("Red Alert", re.compile(r"red alert", re.IGNORECASE)),
    ("Yellow Alert", re.compile(r"yellow alert", re.IGNORECASE)),
    ("Turn ignored", re.compile(r"turn ignored", re.IGNORECASE)),
    ("cargo vanished", re.compile(r"vanished", re.IGNORECASE)),
    ("materialized", re.compile(r"materialized", re.IGNORECASE)),
)
CONFIDENCE_LABELS = ("<0.5", "0.5-0.7", "0.7-0.9", ">=0.9", "none")


# ---------------------------------------------------------------------------
# Small readers
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _duration(seconds) -> str:
    if seconds is None:
        return "-"
    total = int(round(float(seconds)))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}ч {minutes:02d}м {secs:02d}с"
    return f"{minutes}м {secs:02d}с"


def _num(value, digits: int = 1) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _range(values: list[float]) -> tuple[float, float, float] | None:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    return min(clean), sum(clean) / len(clean), max(clean)


def _range_text(values: list[float], digits: int = 1) -> str:
    result = _range(values)
    if result is None:
        return "-"
    low, average, high = result
    return f"{low:.{digits}f}/{average:.{digits}f}/{high:.{digits}f}"


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------
def _archives(series: dict, matches_root: Path) -> list[Path]:
    result = []
    for record in series.get("matches") or []:
        archive = matches_root / str(record.get("match_id"))
        if (archive / "match.json").is_file():
            result.append(archive)
    return result


def _iteration_number(series_dir: Path) -> int | None:
    match = re.search(r"(\d+)$", Path(series_dir).name)
    return int(match.group(1)) if match else None


def _timings(archive: Path, record: dict) -> dict:
    match = _read_json(archive / "match.json") or {}
    history = match.get("history") or []
    turn_seconds = [
        float(item["seconds"])
        for item in history
        if isinstance(item, dict) and isinstance(item.get("seconds"), (int, float))
    ]
    total = float(match.get("duration_seconds") or record.get("duration_seconds") or 0)
    replay = match.get("vpa_replay_seconds")
    if replay is None:
        replay = record.get("vpa_replay_seconds")
    replay = float(replay) if isinstance(replay, (int, float)) else None
    started = match.get("started") or record.get("started")
    finished = match.get("finished_at")
    wall = None
    if started and finished:
        try:
            wall = (
                datetime.fromisoformat(str(finished))
                - datetime.fromisoformat(str(started))
            ).total_seconds()
        except ValueError:
            wall = None
    return {
        "started": started,
        "finished": finished,
        "wall": wall if wall is not None else total,
        "total": total,
        "play": (total - replay) if replay is not None else total,
        "replay": replay,
        "digest": record.get("digest_seconds"),
        "turn_seconds": turn_seconds,
        "turn_total": sum(turn_seconds),
        "turn_min": min(turn_seconds) if turn_seconds else None,
        "turn_avg": (sum(turn_seconds) / len(turn_seconds)) if turn_seconds else None,
        "turn_max": max(turn_seconds) if turn_seconds else None,
        "turns": len(turn_seconds),
    }


def _snapshots(archive: Path) -> dict[int, list[dict]]:
    data = _read_json(archive / "metrics.json") or {}
    result: dict[int, list[dict]] = {}
    for turn, rows in (data.get("snapshots") or {}).items():
        try:
            number = int(turn)
        except (TypeError, ValueError):
            continue
        result[number] = [row for row in rows or [] if isinstance(row, dict)]
    return result


def _by_race(snapshots: dict[int, list[dict]], field: str) -> dict[int, list[float]]:
    values: dict[int, list[float]] = {}
    for rows in snapshots.values():
        for row in rows:
            race = row.get("race")
            value = row.get(field)
            if isinstance(race, int) and isinstance(value, (int, float)):
                values.setdefault(race, []).append(float(value))
    return values


def _alchemy_turns(snapshots: dict[int, list[dict]]) -> dict[int, list[int]]:
    """First turn each race is seen with an alchemist (milestone resolution)."""
    first: dict[int, list[int]] = {}
    for turn in sorted(snapshots):
        for row in snapshots[turn]:
            race = row.get("race")
            if not isinstance(race, int):
                continue
            if float(row.get("alchemy") or 0) > 0:
                first.setdefault(race, []).append(turn)
    return {race: sorted(set(turns)) for race, turns in first.items()}


def _final_rows(snapshots: dict[int, list[dict]]) -> list[dict]:
    if not snapshots:
        return []
    last = snapshots[max(snapshots)]
    return [row for row in last if isinstance(row.get("race"), int)]


def _log_rows(archive: Path):
    """Every JSONL row of the bot decision logs in ``logs.tar.gz``.

    The bot writes one record per TRN command plus a ``turn-summary`` per
    turn and race with what it actually ordered (factories, mines, ships,
    colonies, ...), so neither number has to be reconstructed from the turn
    database.
    """
    tar_path = Path(archive) / "logs.tar.gz"
    if not tar_path.is_file():
        return
    try:
        with tarfile.open(tar_path, "r:gz") as tar:
            for member in tar:
                if (
                    not member.isfile()
                    or not member.name.endswith(".jsonl")
                    or "decisions/" not in member.name
                ):
                    continue
                handle = tar.extractfile(member)
                if handle is None:
                    continue
                for line in handle.read().decode("utf-8", "replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        yield row
    except (OSError, tarfile.TarError):
        return


def _summary_totals(records: list[dict]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for row in records:
        inputs = row.get("inputs") or {}
        for key in ("factories_built", "mines_built", "defense_built",
                    "base_builds", "planets_colonized", "colonists_sent"):
            value = inputs.get(key)
            if isinstance(value, (int, float)):
                totals[key] = totals.get(key, 0) + float(value)
        ships = inputs.get("ships_built")
        if isinstance(ships, dict):
            totals["ships_built"] = totals.get("ships_built", 0) + sum(
                float(count) for count in ships.values()
                if isinstance(count, (int, float))
            )
    return totals


def _pool_counts(path: Path) -> dict[int, dict[str, int]]:
    counts: dict[int, dict[str, int]] = {}
    if not path.is_file():
        return counts
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        race = row.get("race")
        severity = row.get("severity") or "?"
        if not isinstance(race, int):
            continue
        bucket = counts.setdefault(race, {"total": 0})
        bucket["total"] += 1
        bucket[severity] = bucket.get(severity, 0) + 1
    return counts


def _pool_totals(counts: dict[int, dict[str, int]]) -> dict[str, int]:
    totals = {"total": 0, "high": 0, "medium": 0, "low": 0}
    for bucket in counts.values():
        for key in totals:
            totals[key] += bucket.get(key, 0)
    return totals


def _add_seed(values: set[int], raw) -> None:
    if isinstance(raw, bool):
        return
    if isinstance(raw, int):
        values.add(raw)
    elif isinstance(raw, str) and raw.strip().isdigit():
        values.add(int(raw.strip()))


def _seeds(series: dict, archives: list[Path]) -> list[int]:
    """Seed(s) of the series from summary.json and the match archives."""
    values: set[int] = set()
    for key in ("seed", "seeds"):
        raw = series.get(key)
        if raw is not None:
            for item in raw if isinstance(raw, (list, tuple)) else [raw]:
                _add_seed(values, item)
    config = series.get("config")
    if isinstance(config, dict):
        for item in config.get("seeds") or []:
            _add_seed(values, item)
    for record in series.get("matches") or []:
        if isinstance(record, dict):
            _add_seed(values, record.get("seed"))
    for archive in archives:
        match = _read_json(archive / "match.json") or {}
        _add_seed(values, match.get("seed"))
    return sorted(values)


def _plural(count: int, one: str, few: str, many: str) -> str:
    number = abs(count) % 100
    if 11 <= number <= 19:
        return many
    number %= 10
    if number == 1:
        return one
    if 2 <= number <= 4:
        return few
    return many


def _share(part: int, total: int) -> str:
    if not total:
        return "-"
    return f"{100 * part / total:.0f}%"


def _turns_text(turns, limit: int = 12) -> str:
    """``{82, 83, 91}`` -> ``T82-83, T91`` (consecutive runs collapse)."""
    values = sorted(int(turn) for turn in turns)
    if not values:
        return "-"
    chunks: list[tuple[int, int]] = []
    start = previous = values[0]
    for value in values[1:]:
        if value == previous + 1:
            previous = value
            continue
        chunks.append((start, previous))
        start = previous = value
    chunks.append((start, previous))
    parts = [f"T{low}" if low == high else f"T{low}-{high}" for low, high in chunks]
    if len(parts) > limit:
        parts = parts[:limit] + ["…"]
    return ", ".join(parts)


def _warning_summary(archives: list[Path]) -> dict:
    """Counts and unique messages of the host warnings in ``match.json``."""
    counts = {label: 0 for label, _ in WARNING_MARKERS}
    messages: dict[str, dict] = {}
    for archive in archives:
        match = _read_json(archive / "match.json") or {}
        for item in match.get("warnings") or []:
            if not isinstance(item, dict):
                continue
            text = re.sub(r"^host\.log:\s*", "", str(item.get("message") or "").strip())
            if not text:
                continue
            labels = [
                label for label, pattern in WARNING_MARKERS if pattern.search(text)
            ]
            if not labels:
                continue
            for label in labels:
                counts[label] += 1
            entry = messages.setdefault(text, {"labels": [], "turns": set()})
            for label in labels:
                if label not in entry["labels"]:
                    entry["labels"].append(label)
            turn = item.get("turn")
            if isinstance(turn, int):
                entry["turns"].add(turn)
    ordered = sorted(
        messages.items(), key=lambda item: (-len(item[1]["turns"]), item[0])
    )
    return {"counts": counts, "messages": ordered}


def pattern_names(path: Path) -> dict[str, str]:
    """``name -> severity`` from a patterns.md written by the analyst."""
    names: dict[str, str] = {}
    if not path.is_file():
        return names
    for line in path.read_text(encoding="utf-8").splitlines():
        found = PATTERN_HEADING.match(line.strip())
        if found:
            severity, name = found.groups()
            names[name.strip()] = severity
    return names


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def build_report(
    series_dir: Path,
    *,
    matches_root: Path = ROOT / "arena" / "matches",
    analysis_dir: Path | None = None,
    previous: list[Path] | None = None,
    history: Path = ROOT / "arena" / "metrics-history.jsonl",
) -> str:
    """Collect the data of one iteration and render the Markdown report."""
    series_dir = Path(series_dir)
    series = _read_json(series_dir / "summary.json") or {}
    archives = _archives(series, matches_root)
    records = {str(item.get("match_id")): item for item in series.get("matches") or []}
    timings = [_timings(archive, records.get(archive.name, {})) for archive in archives]
    snapshots = {archive.name: _snapshots(archive) for archive in archives}
    current_patterns = pattern_names(analysis_dir / "patterns.md") if analysis_dir else {}
    earlier_patterns: dict[str, str] = {}
    for path in previous or []:
        earlier_patterns.update(pattern_names(path))
    built: dict[int, dict[str, float]] = {}
    coverage_entries: list[tuple] = []
    for archive in archives:
        for row in _log_rows(archive):
            if row.get("kind") == "turn-summary":
                race = row.get("race")
                if isinstance(race, int):
                    totals = built.setdefault(race, {})
                    for key, value in _summary_totals([row]).items():
                        totals[key] = totals.get(key, 0.0) + value
            elif row.get("kind") in (None, "decision"):
                coverage_entries.append(
                    (1, row.get("rule_ref") or (), row.get("confidence"))
                )
    coverage = coverage_summary(coverage_entries)
    warnings = _warning_summary(archives)

    lines: list[str] = []
    number = _iteration_number(series_dir)
    seeds = _seeds(series, archives)
    match_count = len(series.get("matches") or []) or len(archives)
    title = f"# Итерация {number if number is not None else '?'}"
    if seeds:
        title += (
            f" · {'seed' if len(seeds) == 1 else 'seeds'} "
            + ", ".join(str(seed) for seed in seeds)
        )
    title += f" · {match_count} {_plural(match_count, 'матч', 'матча', 'матчей')}"
    lines += [title, "", "## 1. Прогон", ""]
    if archives:
        started = min((item["started"] for item in timings if item["started"]), default=None)
        finished = max((item["finished"] for item in timings if item["finished"]), default=None)
        wall = sum(item["wall"] for item in timings)
        lines += [
            f"- № прогона: **{number if number is not None else '?'}**",
            f"- Начало: {started or '-'} · окончание: {finished or '-'} · "
            f"всего: **{_duration(wall)}**",
            f"- Матчей: {len(archives)} · ходов: {sum(item['turns'] for item in timings)}",
        ]
    else:
        lines.append("- Архивов матчей нет.")
    lines += ["", "## 2. Распределение времени", ""]
    turn_total = sum(item["turn_total"] for item in timings)
    turn_mins = [item["turn_min"] for item in timings if item["turn_min"] is not None]
    turn_avgs = [item["turn_avg"] for item in timings if item["turn_avg"] is not None]
    turn_maxs = [item["turn_max"] for item in timings if item["turn_max"] is not None]
    turn_triple = (
        f"{min(turn_mins):.2f}/{statistics.mean(turn_avgs):.2f}/{max(turn_maxs):.2f} с"
        if turn_mins
        else "-"
    )
    replay = [item["replay"] for item in timings if item["replay"] is not None]
    digest = [item["digest"] for item in timings if item["digest"] is not None]
    lines += [
        f"- Работа ботов (ходы): всего **{_duration(turn_total)}**; "
        f"ход min/avg/max **{turn_triple}**",
        f"- Сжатие паттернов: "
        + (f"всего **{_duration(sum(digest))}**; среднее на матч "
           f"{statistics.mean(digest):.1f} с" if digest else "**-** (нет данных)"),
        f"- Воссоздание галактики (VPA replay): "
        + (f"всего **{_duration(sum(replay))}**; среднее на матч "
           f"{statistics.mean(replay):.1f} с" if replay else "**-** (нет данных)"),
        "- Замечание: `vpa_replay_seconds` и `digest_seconds` пишутся начиная "
        "с итерации, где они добавлены; у старых архивов стоит `-`.",
    ]

    lines += ["", "## 3. Паттерны и ошибки по расам", ""]
    pool_counts = _pool_counts(analysis_dir / "pool.jsonl") if analysis_dir else {}
    if analysis_dir is None:
        lines.append("_Анализ этой итерации ещё не проводился._")
    else:
        lines += [
            "| Раса | Всего | high | medium | low |",
            "| ---: | ---: | ---: | ---: | ---: |",
        ]
        for race in range(1, 12):
            bucket = pool_counts.get(race, {})
            lines.append(
                f"| {race} | {bucket.get('total', 0)} | {bucket.get('high', 0)} | "
                f"{bucket.get('medium', 0)} | {bucket.get('low', 0)} |"
            )
        pool = _pool_totals(pool_counts)
        lines += [
            "",
            f"- Пул: **{pool['total']}** записей (high {pool['high']} · "
            f"medium {pool['medium']} · low {pool['low']})",
            f"- Паттернов: **{len(current_patterns)}**"
            + (
                f"; из предыдущих повторяются "
                f"**{len(set(earlier_patterns) & set(current_patterns))}**, "
                f"новые **{len(set(current_patterns) - set(earlier_patterns))}**"
                if previous
                else ""
            ),
        ]
    decisions = coverage["decisions"]
    if decisions:
        coverage_line = (
            f"- Покрытие правил (решения из логов): **{decisions}**; "
            f"с expert/mech/bot/race **{_share(coverage['strong'], decisions)}**, "
            f"только heuristic **{_share(coverage['heuristic_only'], decisions)}**, "
            f"без ссылок **{_share(coverage['no_refs'], decisions)}**"
        )
        if coverage["other"]:
            coverage_line += f", прочее **{_share(coverage['other'], decisions)}**"
        lines.append(coverage_line)
        buckets = coverage["confidence"]
        lines.append(
            "- Confidence: "
            + " · ".join(
                f"{label} **{_share(buckets.get(label, 0), decisions)}**"
                for label in CONFIDENCE_LABELS
                if label != "none" or buckets.get("none")
            )
        )
    else:
        lines.append("- Покрытие правил: логов решений нет.")
    lines += ["", "**Предупреждения хоста** (из `match.json`):", ""]
    if any(warnings["counts"].values()):
        lines += [
            "| " + " | ".join(label for label, _ in WARNING_MARKERS) + " |",
            "| " + " | ".join("---:" for _ in WARNING_MARKERS) + " |",
            "| "
            + " | ".join(str(warnings["counts"][label]) for label, _ in WARNING_MARKERS)
            + " |",
        ]
        shown = 0
        for message, entry in warnings["messages"]:
            if shown >= 10:
                remaining = len(warnings["messages"]) - shown
                lines.append(f"- … ещё {remaining} уникальных сообщений")
                break
            labels = ", ".join(entry["labels"])
            lines.append(
                f"- `{message}` ({labels}) @ {_turns_text(entry['turns'])}"
            )
            shown += 1
    else:
        lines.append("- Предупреждений хоста по отслеживаемым категориям нет.")
    all_turns = [
        seconds for item in timings for seconds in item.get("turn_seconds") or []
    ]
    lines += [
        "",
        f"- Время одного хода (все ходы, все расы): "
        f"**{_range_text(all_turns, 2)} с (min/avg/max)**",
    ]

    alchemy: dict[int, list[int]] = {}
    for snapshots_by_match in snapshots.values():
        for race, turns_seen in _alchemy_turns(snapshots_by_match).items():
            alchemy.setdefault(race, []).extend(turns_seen)
    first_turns = [min(turns_seen) for turns_seen in alchemy.values() if turns_seen]
    lines += [
        f"- Первый алхимик (по вехам 20/50/100): по всем расам "
        f"min/avg/max ход **{_range_text(first_turns, 0)}**",
        "",
        "| Раса | первый алхимик | алхимиков на T100 |",
        "| ---: | ---: | ---: |",
    ]
    final_alchemy = {
        row.get("race"): row.get("alchemy")
        for snapshots_by_match in snapshots.values()
        for row in _final_rows(snapshots_by_match)
    }
    for race in range(1, 12):
        turns_seen = alchemy.get(race) or []
        lines.append(
            f"| {race} | {min(turns_seen) if turns_seen else '-'} | "
            f"{_num(final_alchemy.get(race), 0)} |"
        )

    if any(built.values()):
        keys = (
            ("factories_built", "Фабрики"),
            ("mines_built", "Шахты"),
            ("defense_built", "Оборона"),
            ("ships_built", "Корабли"),
            ("base_builds", "Базы"),
            ("planets_colonized", "Колонии"),
            ("colonists_sent", "Колонисты"),
        )
        lines += [
            "",
            "Построено за итерацию по сводкам самого бота (`turn-summary`):",
            "",
            "| Раса | " + " | ".join(title for _, title in keys) + " |",
            "| ---: | " + " | ".join("---:" for _ in keys) + " |",
        ]
        for race in range(1, 12):
            row = built.get(race, {})
            lines.append(
                f"| {race} | "
                + " | ".join(_num(row.get(key), 0) for key, _ in keys)
                + " |"
            )
    else:
        lines += [
            "",
            "_`turn-summary` в логах нет: архив сделан до появления этой метрики._",
        ]

    section = 4
    for field, title in METRIC_FIELDS:
        lines += ["", f"## {section}. {title} по расам (min/avg/max по вехам)", ""]
        section += 1
        merged: dict[int, list[float]] = {}
        for snapshots_by_match in snapshots.values():
            for race, values in _by_race(snapshots_by_match, field).items():
                merged.setdefault(race, []).extend(values)
        lines += [
            "| Раса | min | avg | max |",
            "| ---: | ---: | ---: | ---: |",
        ]
        for race in range(1, 12):
            result = _range(merged.get(race, []))
            lines.append(
                f"| {race} | "
                + (" | ".join(f"{value:.0f}" for value in result) if result else "- | - | -")
                + " |"
            )

    lines += ["## 9. Tim's score на 100-м ходу", ""]
    final_rows: list[dict] = []
    for snapshots_by_match in snapshots.values():
        final_rows += _final_rows(snapshots_by_match)
    if final_rows:
        ranked = sorted(final_rows, key=lambda row: float(row.get("score") or 0), reverse=True)
        lines += [
            "| # | Раса | Tim's score | Топ-3 | Планеты | Базы | Корабли | Фабрики | Шахты |",
            "| ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for position, row in enumerate(ranked, 1):
            lines.append(
                f"| {position} | {row.get('race')} | {row.get('score')} | "
                f"{'✓' if position <= 3 else '-'} | "
                f"{row.get('planets')} | {row.get('bases')} | {row.get('ships')} | "
                f"{row.get('factories')} | {row.get('mines')} |"
            )
        top = ranked[:3]
        rest = ranked[3:]
        lines += ["", "Топ-3 против остальных (среднее):", ""]
        lines += ["| Метрика | Топ-3 | Остальные | Разница |", "| :--- | ---: | ---: | ---: |"]
        for field in ("planets", "bases", "ships", "factories", "mines", "score"):
            top_avg = statistics.mean(float(row.get(field) or 0) for row in top)
            rest_avg = statistics.mean(float(row.get(field) or 0) for row in rest) if rest else 0.0
            lines.append(
                f"| {field} | {top_avg:.1f} | {rest_avg:.1f} | "
                f"{top_avg - rest_avg:+.1f} |"
            )
        top_score = statistics.mean(float(row.get("score") or 0) for row in top)
        rest_score = statistics.mean(float(row.get("score") or 0) for row in rest) if rest else 0.0
        ratio = (
            f"{top_score / rest_score:.2f}"
            if rest_score
            else ("∞" if top_score else "-")
        )
        lines += [
            "",
            f"- Коэффициент разрыва по score (топ-3/остальные): **{ratio}**",
        ]
    else:
        lines.append("- Нет финальных метрик.")

    lines += ["", "## 10. Динамика и выводы", ""]
    if analysis_dir is None:
        lines.append("- Анализ текущей итерации отсутствует.")
    if previous and analysis_dir is not None:
        current = current_patterns
        earlier = earlier_patterns
        fixed = sorted(set(earlier) - set(current))
        kept = sorted(set(earlier) & set(current))
        fresh = sorted(set(current) - set(earlier))
        lines += [
            f"- Паттерны: было {len(earlier)}, стало {len(current)}.",
            f"- Исчезли ({len(fixed)}): " + (", ".join(f"`{name}`" for name in fixed) or "—"),
            f"- Остались ({len(kept)}): " + (", ".join(f"`{name}`" for name in kept) or "—"),
            f"- Новые ({len(fresh)}): " + (", ".join(f"`{name}`" for name in fresh) or "—"),
            "",
            "_Повторное появление ранее исправленного паттерна — сигнал копать"
            " глубже (возможно, нужен эксперт)._",
        ]
    else:
        lines.append("- Предыдущих анализов нет: это первая точка для сравнения.")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.iteration_report",
        description="Build the structured report of one arena iteration.",
    )
    parser.add_argument("--series", type=Path, required=True, help="arena/series/<id>")
    parser.add_argument(
        "--analysis", type=Path, default=None, help="arena/analysis/iter-NNNN"
    )
    parser.add_argument(
        "--previous",
        type=Path,
        nargs="*",
        default=[],
        help="earlier patterns.md files for the dynamics section",
    )
    parser.add_argument(
        "--matches-root", type=Path, default=ROOT / "arena" / "matches"
    )
    parser.add_argument("--out", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        text = build_report(
            args.series,
            matches_root=args.matches_root,
            analysis_dir=args.analysis,
            previous=list(args.previous),
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"written {args.out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
