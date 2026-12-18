#!/usr/bin/env python3
"""Run a clean arena series: N matches, each a new galaxy.

One series entry is one match: a fixed seed, 100 turns, the mp bot on five
randomly chosen races and Romulus on the remaining six.  Race choice is
derived from the seed, so a series is reproducible, and every archive keeps
the full 11-race x 100-turn record.

After every match the runner builds one decision report per race the bot
played (``reports/raceN.md``, see :mod:`bots.tools.race_reports`) and updates
``summary.md`` / ``summary.json`` in the series directory.  A failed match is
retried (resuming the scratch directory when it still exists) and never
stops the series.

CLI::

    python -m bots.arena.run_series --seeds 1001-1010 --turns 100
    python -m bots.arena.run_series --seeds 1001-1010 --no-reports
    python -m bots.arena.run_series --seeds 1001 --series-id \
        17_dec_001_50t_early_romulus

With ``--series-id`` the match archives are named after it (probe
convention): the id itself for one seed, ``<id>_s<seed>`` for several.  The
scratch work directory keeps the derived match id.  Without ``--series-id``
nothing changes.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/arena/run_series.py``
    sys.path.insert(0, str(ROOT))

from bots.arena.run_league import parse_seeds  # noqa: E402
from bots.arena.run_match import (  # noqa: E402
    DEFAULT_OUT_DIR,
    DEFAULT_WORK_DIR,
    MatchConfig,
    MatchError,
    archive_id,
    compress_races,
    match_id,
    read_json,
    run_match,
    split_races,
    validate_archive_name,
    validate_config,
    write_json,
)

__all__ = [
    "DEFAULT_SEEDS",
    "SeriesConfig",
    "aggregate",
    "pick_races",
    "render_markdown",
    "run_series",
]

#: Default series: ten consecutive seeds, one new galaxy each.
DEFAULT_SEEDS = tuple(range(1001, 1011))
RACE_COUNT = 11
SUMMARY_MD = "summary.md"
SUMMARY_JSON = "summary.json"
MANIFEST_JSON = "manifest.json"
METRICS_HISTORY = "metrics-history.jsonl"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass
class SeriesConfig:
    """One series: seeds plus the shared match defaults."""

    seeds: tuple[int, ...] = DEFAULT_SEEDS
    bot_race_count: int = 5
    series_dir: Path = ROOT / "arena" / "series"
    series_id: str | None = None
    reports: bool = True
    retries: int = 1
    #: Name the match archives after ``series_id`` (probe convention) instead
    #: of the derived match id.  A single seed gets the series id verbatim,
    #: several seeds get ``<series_id>_s<seed>``.  Panels opt out: their
    #: archives are addressed by the stable match id.
    probe_names: bool = True
    match: MatchConfig = field(default_factory=MatchConfig)

    def identifier(self) -> str:
        if self.series_id:
            return self.series_id
        first, last = self.seeds[0], self.seeds[-1]
        return (
            f"series-s{first}-{last}-t{self.match.turns}"
            f"-{self.match.opponent}-r{self.bot_race_count}of{RACE_COUNT}"
        )

    def archive_name(self, seed: int) -> str | None:
        """Explicit archive name for one seed, or ``None`` for the match id."""
        if not self.probe_names or not self.series_id:
            return None
        if len(self.seeds) == 1:
            return validate_archive_name(self.series_id)
        return validate_archive_name(f"{self.series_id}_s{seed}")

    def as_dict(self) -> dict:
        match = self.match.as_dict()
        match.pop("seed", None)
        return {
            "seeds": list(self.seeds),
            "bot_race_count": self.bot_race_count,
            "reports": self.reports,
            "retries": self.retries,
            "probe_names": self.probe_names,
            **match,
        }


def pick_races(
    seed: int, count: int = 5, race_count: int = RACE_COUNT
) -> tuple[int, ...]:
    """The mp bot's races: ``count`` random races, reproducible from *seed*."""
    if not 1 <= count <= race_count:
        raise MatchError(f"bot race count must be within 1..{race_count}")
    chooser = random.Random(f"arena-series:{seed}:{count}:{race_count}")
    return tuple(sorted(chooser.sample(range(1, race_count + 1), count)))


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def _record(
    *,
    seed: int,
    identifier: str,
    mp_races: tuple[int, ...],
    opponent_races: tuple[int, ...],
    skipped: bool,
    exit_code: int | None,
    error: str | None,
    match: dict | None,
    digest_seconds: float | None = None,
) -> dict:
    match = match or {}
    scores = match.get("scores") or {}
    mp = scores.get("mp")
    opponent = scores.get("opponent")
    mp = int(mp) if isinstance(mp, (int, float)) else None
    opponent = int(opponent) if isinstance(opponent, (int, float)) else None
    replay_errors = list(match.get("vpa_replay_errors") or [])
    return {
        "seed": seed,
        "match_id": identifier,
        "mp_races": list(mp_races),
        "opponent_races": list(opponent_races),
        "skipped": skipped,
        "exit_code": exit_code,
        "error": error,
        "turns_completed": match.get("turns_completed"),
        "duration_seconds": match.get("duration_seconds"),
        "vpa_replay_seconds": match.get("vpa_replay_seconds"),
        "digest_seconds": digest_seconds,
        "started": match.get("started"),
        "mp": mp,
        "opponent": opponent,
        "delta": (mp - opponent) if mp is not None and opponent is not None else None,
        "mp_per_race": round(mp / len(mp_races), 2) if mp is not None else None,
        "opponent_per_race": (
            round(opponent / len(opponent_races), 2)
            if opponent is not None and opponent_races
            else None
        ),
        "replay_ok": (not replay_errors) if match else None,
        "replay_errors": replay_errors,
        "winner": (
            None
            if not opponent_races or mp is None or opponent is None
            else "mp"
            if mp > opponent
            else "opponent"
            if mp < opponent
            else "tie"
        ),
    }


def aggregate(records: list[dict], config: SeriesConfig | None = None) -> dict:
    """Totals of a series: team scores, per-race averages, record."""
    scored = [record for record in records if record["mp"] is not None]
    mp_total = sum(record["mp"] for record in scored)
    opponent_total = sum(record["opponent"] for record in scored)
    mp_slots = sum(len(record["mp_races"]) for record in scored)
    opponent_slots = sum(len(record["opponent_races"]) for record in scored)
    return {
        "format": 1,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config": config.as_dict() if config is not None else {},
        "matches": list(records),
        "totals": {
            "matches": len(records),
            "scored_matches": len(scored),
            "replay_ok": sum(1 for record in records if record["replay_ok"] is True),
            "replay_failed": [
                record["match_id"]
                for record in records
                if record["replay_ok"] is False
            ],
            "failed": [
                record["match_id"]
                for record in records
                if record["error"] or record["exit_code"] not in (0, None)
            ],
            "mp": mp_total,
            "opponent": opponent_total,
            "delta": mp_total - opponent_total,
            "mp_per_race": round(mp_total / mp_slots, 2) if mp_slots else None,
            "opponent_per_race": (
                round(opponent_total / opponent_slots, 2)
                if opponent_slots
                else None
            ),
            "wins": sum(1 for record in records if record["winner"] == "mp"),
            "losses": sum(1 for record in records if record["winner"] == "opponent"),
            "ties": sum(1 for record in records if record["winner"] == "tie"),
        },
    }


def _score(value) -> str:
    return "-" if value is None else str(value)


def _per_race(value) -> str:
    return "-" if value is None else f"{value:.2f}"


def render_markdown(summary: dict) -> str:
    """Human-readable series report."""
    config = summary.get("config") or {}
    totals = summary.get("totals") or {}
    lines = [
        "# Arena series summary",
        "",
        f"- **Generated:** {summary.get('generated', '')}",
        f"- **Seeds:** {config.get('seeds', [])}",
        f"- **Turns per match:** {config.get('turns', '-')}",
        f"- **Opponent:** {config.get('opponent', '-')}",
        f"- **Bot races per match:** {config.get('bot_race_count', '-')} "
        f"of {RACE_COUNT} (random, reproducible from the seed)",
        "",
        "## Matches",
        "",
        "| Seed | Match | mp races | opp races | mp | opp | Δ | "
        "mp/race | opp/race | Winner | Replay | Error |",
        "| ---: | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | "
        ":--- | :--- | :--- |",
    ]
    for record in summary.get("matches", []):
        lines.append(
            f"| {record['seed']} | `{record['match_id']}` | "
            f"{compress_races(record['mp_races'])} | "
            f"{compress_races(record['opponent_races'])} | "
            f"{_score(record.get('mp'))} | {_score(record.get('opponent'))} | "
            f"{_score(record.get('delta'))} | "
            f"{_per_race(record.get('mp_per_race'))} | "
            f"{_per_race(record.get('opponent_per_race'))} | "
            f"{record.get('winner') or '-'} | "
            f"{'ok' if record.get('replay_ok') else 'FAILED' if record.get('replay_ok') is False else 'unknown'} | "
            f"{record.get('error') or ''} |"
        )
    lines += [
        "",
        "## Totals",
        "",
        f"- matches: **{totals.get('matches', 0)}** "
        f"(scored {totals.get('scored_matches', 0)}, "
        f"replay ok {totals.get('replay_ok', 0)})",
        f"- mp **{totals.get('mp', 0)}** vs opponent "
        f"**{totals.get('opponent', 0)}** (Δ {totals.get('delta', 0):+d})",
        f"- per race: mp **{_per_race(totals.get('mp_per_race'))}** / "
        f"opponent **{_per_race(totals.get('opponent_per_race'))}**",
        f"- record: {totals.get('wins', 0)}W "
        f"{totals.get('losses', 0)}L {totals.get('ties', 0)}T",
    ]
    failed = totals.get("failed") or []
    if failed:
        lines += ["", "## Failed matches", "", *[f"- `{item}`" for item in failed]]
    lines.append("")
    return "\n".join(lines)


def _write_summary(directory: Path, records: list[dict], config: SeriesConfig) -> dict:
    summary = aggregate(records, config)
    write_json(directory / SUMMARY_JSON, summary)
    (directory / SUMMARY_MD).write_text(render_markdown(summary), encoding="utf-8")
    return summary


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def _archive_has_content(path: Path) -> bool:
    return path.is_dir() and any(entry.name != ".lock" for entry in path.iterdir())


def _run_with_retries(config: MatchConfig, retries: int, log) -> int:
    """Run one match, resuming the scratch dir on retry; returns exit code."""
    last_exit = 2
    for attempt in range(retries + 1):
        work = Path(config.work_dir) / match_id(config)
        resume = attempt > 0 and (work / "state.json").exists()
        attempt_config = replace(config, resume=resume)
        try:
            code = int(run_match(attempt_config))
            last_exit = code
            if code == 0:
                return 0
            log(f"  match exit code {code} (attempt {attempt + 1})")
        except (MatchError, OSError, ValueError) as exc:
            last_exit = 2
            log(f"  match error: {exc} (attempt {attempt + 1})")
        if attempt < retries:
            log("  retrying the match")
    return last_exit


def run_series(config: SeriesConfig, *, runner=None, log=print) -> dict:
    """Run every seed of the series and write its summary."""
    if not config.seeds:
        raise MatchError("no seeds selected")
    # Probe archive names are user supplied: validate them before any
    # directory (the series dir uses the same id) is created.
    for seed in config.seeds:
        config.archive_name(seed)
    # Self-play can put every race on the bot seat ("all against all");
    # against Romulus at least one race must stay for the opponent.
    maximum = RACE_COUNT if config.match.opponent == "self" else RACE_COUNT - 1
    if not 1 <= config.bot_race_count <= maximum:
        raise MatchError(
            f"bot race count must be within 1..{maximum}: "
            f"{config.bot_race_count}"
        )
    runner = runner or _run_with_retries
    series_dir = Path(config.series_dir) / config.identifier()
    series_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "format": 1,
        "created": datetime.now().isoformat(timespec="seconds"),
        "series": config.identifier(),
        "config": config.as_dict(),
        "assignments": {
            str(seed): {
                "mp": list(pick_races(seed, config.bot_race_count)),
                "opponent": list(
                    split_races(
                        pick_races(seed, config.bot_race_count), config.match.opponent
                    )[1]
                ),
            }
            for seed in config.seeds
        },
    }
    write_json(series_dir / MANIFEST_JSON, manifest)
    base = validate_config(replace(config.match, seed=config.seeds[0]))
    records: list[dict] = []
    for seed in config.seeds:
        races = pick_races(seed, config.bot_race_count)
        match_config = replace(
            base,
            seed=seed,
            bot_races=races,
            series_name=config.identifier(),
            archive_name=config.archive_name(seed),
        )
        identifier = archive_id(match_config)
        archive = Path(match_config.out_dir) / identifier
        # The scratch directory is always keyed by the match id, even when
        # the archive is named after the probe.
        work = Path(match_config.work_dir) / match_id(match_config)
        mp_races, opponent_races = split_races(races, match_config.opponent)
        if _archive_has_content(archive) and not match_config.force:
            log(f"skip {identifier}: archive already exists")
            saved = read_json(archive / "match.json")
            digest_seconds = None
            if config.reports and saved:
                started = time.monotonic()
                _build_reports(archive, mp_races, log)
                digest_seconds = round(time.monotonic() - started, 3)
            records.append(
                _record(
                    seed=seed,
                    identifier=identifier,
                    mp_races=mp_races,
                    opponent_races=opponent_races,
                    skipped=True,
                    exit_code=None,
                    error=None if saved else "archive has no match.json",
                    match=saved,
                    digest_seconds=digest_seconds,
                )
            )
            if saved:
                _append_metrics(archive, seed, _metrics_history(config))
            _write_summary(series_dir, records, config)
            continue
        log(f"run  {identifier} (mp races {compress_races(mp_races)})")
        exit_code: int | None = None
        error: str | None = None
        try:
            exit_code = int(runner(match_config, config.retries, log))
        except (MatchError, OSError, ValueError) as exc:
            exit_code, error = 2, str(exc)
        except Exception as exc:  # noqa: BLE001 - one match must not stop a series
            exit_code, error = 2, f"{type(exc).__name__}: {exc}"
        saved = read_json(archive / "match.json")
        if saved:
            _append_metrics(archive, seed, _metrics_history(config))
        digest_seconds = None
        if saved and config.reports:
            # Digests are built from the RAM logs before the scratch dir goes.
            started = time.monotonic()
            _build_reports(archive, mp_races, log, work=work)
            digest_seconds = round(time.monotonic() - started, 3)
        if saved and exit_code == 0:
            # The archive is the durable copy; the RAM scratch dir is only
            # needed for resume, so a finished match frees it for the next.
            shutil.rmtree(work, ignore_errors=True)
        records.append(
            _record(
                seed=seed,
                identifier=identifier,
                mp_races=mp_races,
                opponent_races=opponent_races,
                skipped=False,
                exit_code=exit_code,
                error=error,
                match=saved,
                digest_seconds=digest_seconds,
            )
        )
        _write_summary(series_dir, records, config)
    summary = _write_summary(series_dir, records, config)
    totals = summary["totals"]
    log(
        f"series: mp {totals['mp']} vs {totals['opponent']} "
        f"({len(summary['matches'])} matches) -> {series_dir}"
    )
    return summary


def _metrics_history(config: SeriesConfig) -> Path:
    """One global per-race history next to the archives (all series)."""
    return Path(config.match.out_dir).resolve().parent / METRICS_HISTORY


def _append_metrics(archive: Path, seed: int, history: Path) -> int:
    """Append one match's per-race metric snapshots to the history file.

    One JSONL row per race per milestone: later statistics read one growing
    file instead of walking every archive.  Idempotent: a match already in
    the file is not appended twice.
    """
    data = read_json(archive / "metrics.json") or {}
    snapshots = data.get("snapshots") or {}
    if not snapshots:
        return 0
    if history.exists():
        try:
            for line in history.read_text(encoding="utf-8").splitlines():
                if line.strip() and json.loads(line).get("match") == archive.name:
                    return 0
        except (OSError, ValueError):
            pass
    rows = []
    for turn, entries in snapshots.items():
        for entry in entries or []:
            if isinstance(entry, dict):
                rows.append(
                    {"match": archive.name, "seed": seed, "turn": int(turn), **entry}
                )
    if not rows:
        return 0
    history.parent.mkdir(parents=True, exist_ok=True)
    with history.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(rows)


def _build_reports(
    archive: Path, races: tuple[int, ...], log, *, work: Path | None = None
) -> None:
    """Compress the decision logs into small digests (RAM log first)."""
    try:
        from bots.tools import decision_digest
    except Exception:  # pragma: no cover - reports are cosmetic
        return
    source = (
        work
        if work is not None and (work / "sandboxes" / "mp" / "decisions").is_dir()
        else archive
    )
    try:
        decision_digest.build_digests(
            source,
            out_dir=archive / "reports",
            races=races,
            match_id=archive.name,
            log=log,
        )
    except (OSError, ValueError) as exc:
        log(f"  reports failed: {exc}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.arena.run_series",
        description=(
            "Run a clean arena series: one new galaxy per seed, 100 turns, "
            "the bot on five random races against Romulus."
        ),
    )
    parser.add_argument(
        "--seeds", default="1001-1010", help="seeds, e.g. 1001-1010 (default)"
    )
    parser.add_argument("--turns", type=int, default=100, help="turns per match")
    parser.add_argument(
        "--bot-race-count",
        type=int,
        default=5,
        help="races played by the bot in each match (default 5)",
    )
    parser.add_argument(
        "--opponent", choices=("romulus", "theq", "self"), default="romulus"
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT_DIR, help="parent of the archives"
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help=(
            "scratch directory, must be a tmpfs mounted with noswap "
            "(default /mnt/vgap-arena-ram/vgap-arena, or $VGAP_ARENA_WORK)"
        ),
    )
    parser.add_argument(
        "--series-dir",
        type=Path,
        default=ROOT / "arena" / "series",
        help="where the series manifest and summary are written",
    )
    parser.add_argument("--series-id", default=None, help="explicit series name")
    parser.add_argument(
        "--romulus-cmd", default=None, help="opponent launcher (default native)"
    )
    parser.add_argument("--shiplist", default=None, help="ship-list package id")
    parser.add_argument(
        "--retries", type=int, default=1, help="retries per failed match (default 1)"
    )
    parser.add_argument(
        "--force", action="store_true", help="replay archives that already exist"
    )
    parser.add_argument(
        "--no-reports",
        dest="reports",
        action="store_false",
        help="skip the per-race decision reports",
    )
    parser.add_argument(
        "--no-vpa-replay",
        dest="vpa_replay",
        action="store_false",
        help="skip the post-match VPA replay",
    )
    return parser


def config_from_args(args: argparse.Namespace) -> SeriesConfig:
    match = MatchConfig(
        turns=args.turns,
        opponent=args.opponent,
        shiplist=args.shiplist,
        work_dir=args.work_dir or DEFAULT_WORK_DIR,
        out_dir=args.out,
        romulus_cmd=args.romulus_cmd,
        vpa_replay=args.vpa_replay,
        force=args.force,
        require_ram_work=args.work_dir is None,
    )
    return SeriesConfig(
        seeds=parse_seeds(args.seeds),
        bot_race_count=args.bot_race_count,
        series_dir=Path(args.series_dir),
        series_id=args.series_id,
        reports=args.reports,
        retries=max(0, args.retries),
        match=match,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = config_from_args(args)
        run_series(config)
    except (MatchError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
