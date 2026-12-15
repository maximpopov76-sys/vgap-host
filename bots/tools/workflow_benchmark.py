#!/usr/bin/env python3
"""Reproducible wall-clock benchmark of the Python pattern-extraction stages.

The workflow benchmark answers one question with numbers instead of a feeling:
how much of one arena cycle is spent in the deterministic Python grouping, and
how expensive would a replacement (e.g. JEV) have to be to matter?  Three real
CLI stages are measured on one archived match:

* ``decision_digest``   -- decision JSONL -> ``PATTERNS.digest.md``;
* ``pattern_probes``    -- the named behaviour probes over the archive;
* ``analyze_decisions`` -- aggregates + findings as JSON.

The match archive is immutable: ``logs.tar.gz`` is unpacked into a temporary
directory (``/tmp/opencode`` when it exists, else the system temp dir; or an
explicit ``--work-dir`` kept for inspection), the ``decisions`` directory is
found inside it and every stage runs as a real subprocess
(``sys.executable -m ...``) with the repository on ``PYTHONPATH``.  Wall-clock
uses :func:`time.perf_counter`.

Usage::

    python -m bots.tools.workflow_benchmark \
        --match arena/matches/s6004-t50-self-r1-11-std \
        --out /tmp/opencode/bench/report.json

Exit codes: ``0`` ok, ``2`` bad input (missing match/archive/decisions),
``3`` at least one stage failed (the JSON report still lists the timings).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

ROOT = Path(__file__).resolve().parents[2]

#: Report schema version (bump when the JSON keys change).
FORMAT = 1

#: Preferred scratch location when the harness provides it.
PREFERRED_TMP = Path("/tmp/opencode")

#: Default place to look for ``run_series`` summaries (match timings).
DEFAULT_SERIES_ROOT = ROOT / "arena" / "series"

#: Measured CLI stages, in execution order.
STAGES = ("decision_digest", "pattern_probes", "analyze_decisions")

#: Hard cap for one stage; the whole benchmark is well under a minute.
STAGE_TIMEOUT = 900

#: ``run_series`` summary key -> benchmark report key.
SERIES_KEYS = {
    "duration_seconds": "match_duration_seconds",
    "vpa_replay_seconds": "vpa_replay_seconds",
    "digest_seconds": "digest_seconds",
}

#: Diagnostic text kept from a failed stage (the middle is never useful).
TAIL_CHARS = 1200

Runner = Callable[..., dict]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _tail(text: str | None, limit: int = TAIL_CHARS) -> str:
    """Last *limit* characters of *text* (one line, no trailing blanks)."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "..." + text[-limit:]


def _load_json(path: Path) -> dict | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _tmp_base() -> Path | None:
    """Directory for the temporary unpack, or ``None`` for the system temp."""
    override = os.environ.get("VGAP_BENCH_TMP")
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path
    if PREFERRED_TMP.is_dir():
        return PREFERRED_TMP
    return None


@contextlib.contextmanager
def scratch_dir(work_dir: Path | None = None) -> Iterator[Path]:
    """A temporary unpack directory (cleaned up) or a kept ``--work-dir``."""
    if work_dir is not None:
        path = Path(work_dir)
        path.mkdir(parents=True, exist_ok=True)
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="vgap-bench-", dir=_tmp_base()) as tmp:
        yield Path(tmp)


def build_env(env: dict | None = None) -> dict:
    """Environment with this repository first on ``PYTHONPATH``."""
    result = dict(os.environ if env is None else env)
    current = result.get("PYTHONPATH")
    result["PYTHONPATH"] = (
        str(ROOT) if not current else str(ROOT) + os.pathsep + current
    )
    return result


# ---------------------------------------------------------------------------
# archive handling
# ---------------------------------------------------------------------------
def extract_archive(tar_path: Path, dest: Path) -> list[str]:
    """Safely unpack *tar_path* into *dest*; returns the extracted names.

    Only regular files and directories are extracted; absolute paths and
    ``..`` members are rejected instead of being written outside *dest*.
    The archive itself is never modified.
    """
    tar_path = Path(tar_path)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    with tarfile.open(tar_path, "r:*") as archive:
        members = []
        for member in archive.getmembers():
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError(
                    f"unsafe member in {tar_path.name}: {member.name}"
                )
            if not (member.isdir() or member.isfile()):
                continue
            members.append(member)
            names.append(member.name)
        # ``filter`` exists from Python 3.12; the manual check above keeps
        # older interpreters safe too.
        kwargs = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
        archive.extractall(path=dest, members=members, **kwargs)
    return names


def find_decisions_dir(root: Path) -> Path | None:
    """First decisions directory holding ``*.jsonl`` (prefers ``decisions/mp``)."""
    root = Path(root)
    for candidate in (
        root / "logs" / "decisions" / "mp",
        root / "decisions" / "mp",
        root / "sandboxes" / "mp" / "decisions",
    ):
        if candidate.is_dir() and any(candidate.rglob("*.jsonl")):
            return candidate
    for path in sorted(root.rglob("decisions")):
        if not path.is_dir():
            continue
        for candidate in (path / "mp", path):
            if candidate.is_dir() and any(candidate.rglob("*.jsonl")):
                return candidate
    return None


def read_match_id(match_dir: Path) -> str:
    """``match_id`` from ``match.json``, falling back to the directory name."""
    meta = Path(match_dir) / "match.json"
    if meta.is_file():
        payload = _load_json(meta)
        if payload and payload.get("match_id"):
            return str(payload["match_id"])
    return Path(match_dir).name


# ---------------------------------------------------------------------------
# run_series summary
# ---------------------------------------------------------------------------
def series_timings(summary_path: Path, match_id: str) -> dict | None:
    """Timings of one match from a ``run_series`` ``summary.json``."""
    payload = _load_json(Path(summary_path))
    matches = payload.get("matches") if payload else None
    if not isinstance(matches, list):
        return None
    for entry in matches:
        if not isinstance(entry, dict) or entry.get("match_id") != match_id:
            continue
        row: dict = {"source": str(summary_path)}
        for key, label in SERIES_KEYS.items():
            value = entry.get(key)
            if isinstance(value, (int, float)):
                row[label] = value
        return row
    return None


def find_series_summary(
    match_id: str, series_root: Path = DEFAULT_SERIES_ROOT
) -> Path | None:
    """First ``<series_root>/*/summary.json`` that mentions *match_id*."""
    series_root = Path(series_root)
    if not series_root.is_dir():
        return None
    for path in sorted(series_root.glob("*/summary.json")):
        if series_timings(path, match_id) is not None:
            return path
    return None


def cycle_shares(timings: dict, series: dict) -> dict:
    """Share of the measured pattern extraction in the archived match time."""
    match_seconds = series.get("match_duration_seconds")
    if not isinstance(match_seconds, (int, float)) or match_seconds <= 0:
        return {}
    shares = {
        "pattern_extraction_of_match_pct": round(
            100.0 * timings.get("pattern_extraction_seconds", 0.0) / match_seconds, 2
        ),
        "digest_of_match_pct": round(
            100.0 * timings.get("decision_digest_seconds", 0.0) / match_seconds, 2
        ),
    }
    replay = series.get("vpa_replay_seconds")
    if isinstance(replay, (int, float)):
        shares["vpa_replay_of_match_pct"] = round(100.0 * replay / match_seconds, 2)
    return shares


# ---------------------------------------------------------------------------
# stage runner
# ---------------------------------------------------------------------------
def run_command(
    command: list[str],
    *,
    cwd: Path = ROOT,
    env: dict | None = None,
    timeout: int = STAGE_TIMEOUT,
) -> dict:
    """Run one CLI stage, timing it; never raises for a failing command."""
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            env=build_env(env),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "command": list(command),
            "seconds": round(time.perf_counter() - started, 3),
            "returncode": None,
            "error": f"timeout after {timeout}s",
        }
    except OSError as exc:
        return {
            "command": list(command),
            "seconds": round(time.perf_counter() - started, 3),
            "returncode": None,
            "error": str(exc),
        }
    seconds = round(time.perf_counter() - started, 3)
    result = {
        "command": list(command),
        "seconds": seconds,
        "returncode": proc.returncode,
    }
    if proc.returncode != 0:
        result["stdout_tail"] = _tail(proc.stdout)
        result["stderr_tail"] = _tail(proc.stderr)
    return result


def stage_commands(match_dir: Path, decisions: Path, work: Path) -> dict[str, list[str]]:
    """The exact CLI invocations that are measured."""
    return {
        "decision_digest": [
            sys.executable,
            "-m",
            "bots.tools.decision_digest",
            str(decisions),
            "--out-dir",
            str(work / "digest"),
        ],
        "pattern_probes": [
            sys.executable,
            "-m",
            "bots.tools.pattern_probes",
            str(match_dir),
            "--json",
            "--out",
            str(work / "probes.json"),
        ],
        "analyze_decisions": [
            sys.executable,
            "-m",
            "bots.tools.analyze_decisions",
            str(decisions),
            "--format",
            "json",
            "--json",
            str(work / "analysis.json"),
        ],
    }


def output_stats(work: Path) -> dict:
    """Small counts proving the stages actually produced their artifacts."""
    stats: dict = {}
    digest = Path(work) / "digest"
    if digest.is_dir():
        stats["digest_files"] = len(list(digest.glob("*.md")))
    probes = _load_json(Path(work) / "probes.json")
    if probes is not None:
        stats["probes"] = len(probes.get("probes") or [])
        stats["probe_errors"] = len(probes.get("errors") or [])
    analysis = _load_json(Path(work) / "analysis.json")
    if analysis is not None:
        sources = analysis.get("sources") or {}
        stats["analysis_records"] = sources.get("records")
        stats["analysis_findings"] = len(analysis.get("findings") or [])
    return stats


# ---------------------------------------------------------------------------
# benchmark
# ---------------------------------------------------------------------------
def benchmark(
    match_dir: Path,
    *,
    work_dir: Path | None = None,
    summary: Path | None = None,
    series_root: Path | None = DEFAULT_SERIES_ROOT,
    runner: Runner = run_command,
    env: dict | None = None,
) -> dict:
    """Measure the pattern-extraction stages on one match archive.

    Raises :class:`FileNotFoundError`/``ValueError`` for bad input; a failing
    stage is recorded in the report (``ok`` becomes False) instead of raising.
    The returned dict is JSON-serialisable.
    """
    match_dir = Path(match_dir)
    if not match_dir.is_dir():
        raise FileNotFoundError(f"match directory not found: {match_dir}")
    logs_tar = match_dir / "logs.tar.gz"
    if not logs_tar.is_file():
        raise FileNotFoundError(f"logs.tar.gz not found in {match_dir}")

    match_id = read_match_id(match_dir)
    overall = time.perf_counter()
    report: dict = {
        "format": FORMAT,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "match_id": match_id,
        "match_path": str(match_dir),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }

    with scratch_dir(work_dir) as work:
        started = time.perf_counter()
        extract_archive(logs_tar, work)
        unpack_seconds = round(time.perf_counter() - started, 3)

        decisions = find_decisions_dir(work)
        if decisions is None:
            raise FileNotFoundError(
                f"no decisions/*.jsonl after unpacking {logs_tar}"
            )

        stages: dict[str, dict] = {}
        for name, command in stage_commands(match_dir, decisions, work).items():
            stages[name] = runner(command, cwd=ROOT, env=env)
        stats = output_stats(work)

    timings: dict = {"unpack_seconds": unpack_seconds}
    extraction_seconds = 0.0
    for name in STAGES:
        seconds = (stages.get(name) or {}).get("seconds")
        if isinstance(seconds, (int, float)):
            timings[f"{name}_seconds"] = seconds
            extraction_seconds += seconds
    timings["pattern_extraction_seconds"] = round(extraction_seconds, 3)
    timings["total_seconds"] = round(time.perf_counter() - overall, 3)

    report["timings"] = timings
    report["stages"] = stages
    report["outputs"] = stats
    report["ok"] = len(stages) == len(STAGES) and all(
        stage.get("returncode") == 0 for stage in stages.values()
    )

    series = None
    if summary is not None:
        series = series_timings(summary, match_id)
        if series is None:
            series = {"source": str(summary), "error": f"match {match_id} not found"}
    elif series_root is not None:
        found = find_series_summary(match_id, series_root)
        if found is not None:
            series = series_timings(found, match_id)
    if series:
        report["series"] = series
        shares = cycle_shares(timings, series)
        if shares:
            report["shares"] = shares
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.workflow_benchmark",
        description=(
            "Time decision_digest, pattern_probes and analyze_decisions on one "
            "archived arena match (the archive is never modified)."
        ),
    )
    parser.add_argument(
        "--match",
        type=Path,
        required=True,
        help="arena match archive directory (logs.tar.gz inside)",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="write the JSON report here"
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="keep unpacked logs and stage outputs here (default: temp dir)",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="run_series summary.json with match timings",
    )
    parser.add_argument(
        "--series-root",
        type=Path,
        default=DEFAULT_SERIES_ROOT,
        help="where to look for */summary.json (default: arena/series)",
    )
    parser.add_argument(
        "--no-series",
        action="store_true",
        help="do not look for a run_series summary",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = benchmark(
            args.match,
            work_dir=args.work_dir,
            summary=args.summary,
            series_root=None if args.no_series else args.series_root,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if report.get("ok") else 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
