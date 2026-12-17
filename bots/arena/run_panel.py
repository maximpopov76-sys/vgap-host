#!/usr/bin/env python3
"""Run a fixed-seed panel and compare it with a baseline panel.

A single match cannot tell a patch from noise: the score depends on the
seed, and the old success criterion (lines in the decision log) moves when
a reason is reworded.  A *panel* is the same set of seeds played by two bot
versions: every match is paired by seed (and therefore by race split,
which is derived from the seed), and every behaviour probe is compared on
the same pairing.

The panel directory holds::

    <out>/
      panel.json          label, bot_version, seed -> match, probe values
      summary.json        the run_series summary (scores per match)
      panel-report.json   paired deltas against --baseline (numbers only)
      panel-report.md     the same as a readable table
      matches/<match-id>/ the ordinary match archives
      series/panel-<label>/  the run_series manifest

Nothing here decides whether a patch is accepted: the report only shows
the paired deltas.  That judgement stays with the person reading them.

CLI::

    python -m bots.arena.run_panel --seeds 6001,6002,6003 --turns 50 \
        --label baseline --out arena/analysis/panels/baseline
    python -m bots.arena.run_panel --seeds 6001,6002,6003 --turns 50 \
        --label candidate --out arena/analysis/panels/candidate \
        --baseline arena/analysis/panels/baseline

VPA replay is off by default (``--vpa-replay`` turns it on): the panel
only needs the RST/TRN inputs for its probes.

The defaults are the configuration of the current cycle-10x50 series
(self-play, the bot on all eleven races, standard ship list, one starting
planet with its starbase and no ships).  ``panel.json`` records the mode;
a baseline and a candidate with different modes or the same bot version
are refused instead of producing meaningless zero deltas.  Existing match
archives of another bot version are refused too (``--force`` replays
them), because ``match_id`` does not encode the bot version.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/arena/run_panel.py``
    sys.path.insert(0, str(ROOT))

from bots.arena.run_league import parse_seeds  # noqa: E402
from bots.arena.run_match import (  # noqa: E402
    MODE_FIELDS as ENV_MODE_FIELDS,
    MatchConfig,
    MatchError,
    bot_version,
    collect_modes,
    match_id,
    read_json,
    read_modes,
    write_json,
)
from bots.arena.run_series import (  # noqa: E402
    SeriesConfig,
    pick_races,
    run_series,
)
from bots.tools.pattern_probes import probe_match  # noqa: E402

__all__ = [
    "CYCLE_MODE",
    "DEFAULT_PANEL_DIR",
    "PanelConfig",
    "build_panel",
    "check_archive_versions",
    "compare_panels",
    "load_panel",
    "mode_of",
    "planned_matches",
    "render_panel_report",
    "run_panel",
    "validate_panel_config",
]

DEFAULT_PANEL_DIR = ROOT / "arena" / "analysis" / "panels"
PANEL_JSON = "panel.json"
SUMMARY_JSON = "summary.json"
REPORT_JSON = "panel-report.json"
REPORT_MD = "panel-report.md"

#: The configuration of the current analysis series (cycle-10x50):
#: self-play, the bot on all eleven races, standard ship list, and the
#: fair arena start of run_match (one home world with its starbase, no
#: ships).  These are the defaults of :class:`PanelConfig` on purpose:
#: a panel that silently measured a different mode would make every
#: baseline/candidate delta meaningless.
CYCLE_MODE = {
    "opponent": "self",
    "bot_race_count": 11,
    "turns": 50,
    "shiplist": None,
    "planets_per_race": 1,
    "ships_per_race": 0,
}

#: Fields that define "which game" a panel measures.  A baseline and a
#: candidate must agree on all of them.
MODE_FIELDS = tuple(CYCLE_MODE)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass
class PanelConfig:
    """One panel run: fixed seeds, fixed turns, one bot version.

    The defaults are :data:`CYCLE_MODE` -- the self-play configuration of
    the cycle-10x50 series -- so a bare ``run_panel`` measures the same
    game as the current analysis.  Any deviation is explicit on the CLI and
    is stored in ``panel.json``; a baseline and a candidate with different
    modes are refused by :func:`compare_panels`.
    """

    label: str = "panel"
    seeds: tuple[int, ...] = (6001, 6002, 6003)
    turns: int = 50
    out: Path = DEFAULT_PANEL_DIR / "panel"
    baseline: Path | None = None
    bot_race_count: int = 11
    opponent: str = "self"
    shiplist: str | None = None
    planets_per_race: int = 1
    ships_per_race: int = 0
    vpa_replay: bool = False
    reports: bool = True
    retries: int = 1
    force: bool = False
    work_dir: Path | None = None
    matches_out: Path | None = None
    series_dir: Path | None = None

    def matches_dir(self) -> Path:
        return Path(self.matches_out) if self.matches_out else Path(self.out) / "matches"

    def series_out(self) -> Path:
        return Path(self.series_dir) if self.series_dir else Path(self.out) / "series"

    def mode(self) -> dict:
        """The fields that decide which game is measured."""
        return {
            "opponent": self.opponent,
            "bot_race_count": self.bot_race_count,
            "turns": self.turns,
            "shiplist": self.shiplist,
            "planets_per_race": self.planets_per_race,
            "ships_per_race": self.ships_per_race,
        }

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "seeds": list(self.seeds),
            **self.mode(),
            "mode": "cycle-10x50" if self.mode() == CYCLE_MODE else "custom",
            "vpa_replay": self.vpa_replay,
            "reports": self.reports,
            "retries": self.retries,
            "force": self.force,
            "work_dir": str(self.work_dir) if self.work_dir else None,
            "matches_out": str(self.matches_dir()),
            "series_dir": str(self.series_out()),
            "baseline": str(self.baseline) if self.baseline else None,
        }


def mode_of(document: dict) -> dict:
    """The mode recorded in a panel document (older panels: derived)."""
    mode = document.get("mode")
    if isinstance(mode, dict):
        return {key: mode.get(key) for key in MODE_FIELDS}
    config = document.get("config") or {}
    return {key: config.get(key) for key in MODE_FIELDS}


def validate_panel_config(config: PanelConfig) -> PanelConfig:
    """Reject a panel that cannot measure what it claims to measure."""
    if not config.seeds:
        raise MatchError("no seeds selected")
    if config.turns <= 0:
        raise MatchError(f"turns must be positive, got {config.turns}")
    maximum = 11 if config.opponent == "self" else 10
    if not 1 <= config.bot_race_count <= maximum:
        raise MatchError(
            f"bot race count must be within 1..{maximum} for "
            f"opponent={config.opponent!r}, got {config.bot_race_count}"
        )
    if config.planets_per_race < 0 or config.ships_per_race < 0:
        raise MatchError("planets/ships per race must not be negative")
    if config.opponent not in ("self", "romulus"):
        raise MatchError(f"unknown opponent: {config.opponent!r}")
    return config


def planned_matches(config: PanelConfig) -> list[dict]:
    """seed -> match id -> archive path exactly as run_series will derive it."""
    rows: list[dict] = []
    for seed in config.seeds:
        races = pick_races(seed, config.bot_race_count)
        match_config = MatchConfig(
            seed=seed,
            turns=config.turns,
            bot_races=races,
            opponent=config.opponent,
            shiplist=config.shiplist,
            out_dir=config.matches_dir(),
        )
        identifier = match_id(match_config)
        rows.append(
            {
                "seed": seed,
                "match_id": identifier,
                "archive": config.matches_dir() / identifier,
                "mp_races": list(races),
            }
        )
    return rows


def check_archive_versions(
    config: PanelConfig, version: str, *, log=print
) -> list[str]:
    """Refuse to reuse archives played by another bot version.

    ``match_id`` encodes only the configuration, not the bot version, so
    run_series would silently skip an existing archive and read its old
    ``match.json``.  A panel made of two versions is not a panel.  With
    ``--force`` the archives are replayed instead of reused.
    """
    problems: list[str] = []
    for row in planned_matches(config):
        archive: Path = row["archive"]
        if not archive.is_dir():
            continue
        entries = [entry for entry in archive.iterdir() if entry.name != ".lock"]
        if not entries:
            continue
        saved = read_json(archive / "match.json")
        if saved is None:
            problems.append(
                f"seed {row['seed']}: {archive.name} exists without match.json"
            )
            continue
        saved_version = saved.get("bot_version")
        if saved_version != version:
            problems.append(
                f"seed {row['seed']}: {archive.name} was played by bot_version "
                f"{saved_version or 'unknown'}, this panel is {version}"
            )
    if problems:
        message = "\n  ".join(problems)
        if config.force:
            log(
                "WARNING: --force replays archives of another bot version:\n  "
                + message
            )
        else:
            raise MatchError(
                "existing match archives do not belong to this bot version:\n  "
                + message
                + "\nuse --force to replay them or choose another --out"
            )
    return problems


def series_config(config: PanelConfig) -> SeriesConfig:
    """Translate a panel into the existing series runner configuration."""
    match = MatchConfig(
        turns=config.turns,
        opponent=config.opponent,
        shiplist=config.shiplist,
        work_dir=config.work_dir or MatchConfig().work_dir,
        out_dir=config.matches_dir(),
        vpa_replay=config.vpa_replay,
        force=config.force,
        planets_per_race=config.planets_per_race,
        ships_per_race=config.ships_per_race,
        require_ram_work=config.work_dir is None,
    )
    return SeriesConfig(
        seeds=tuple(config.seeds),
        bot_race_count=config.bot_race_count,
        series_dir=config.series_out(),
        series_id=f"panel-{config.label}",
        # A panel is not a probe: its archives keep the derived match id, so
        # baseline/candidate directories stay addressable by match.json.
        probe_names=False,
        reports=config.reports,
        retries=max(0, config.retries),
        match=match,
    )


# ---------------------------------------------------------------------------
# Panel documents
# ---------------------------------------------------------------------------
def _races_of(match: dict) -> dict[str, int]:
    scores = match.get("scores") or {}
    result: dict[str, int] = {}
    for item in scores.get("races") or []:
        if not isinstance(item, dict):
            continue
        race = item.get("race")
        total = item.get("total")
        if isinstance(race, int) and isinstance(total, (int, float)):
            result[str(race)] = int(total)
    return result


def _match_entry(
    record: dict, archive: Path, probe_fn, *, panel_version: str | None = None
) -> dict:
    saved = read_json(archive / "match.json") or {}
    skipped = bool(record.get("skipped"))
    saved_version = saved.get("bot_version")
    issues: list[str] = []
    if archive.is_dir() and not saved:
        issues.append(f"archive has no match.json: {archive}")
    if saved_version is None and saved:
        issues.append("match.json has no bot_version")
    elif (
        saved_version is not None
        and panel_version is not None
        and saved_version != panel_version
    ):
        issues.append(
            f"match.json bot_version {saved_version} != panel bot_version "
            f"{panel_version}"
        )
    entry = {
        "seed": record.get("seed"),
        "match_id": record.get("match_id"),
        "archive": str(archive),
        "skipped": skipped,
        "reused": skipped,
        "issues": issues,
        "error": record.get("error"),
        "mp": record.get("mp"),
        "opponent": record.get("opponent"),
        "delta": record.get("delta"),
        "turns_completed": record.get("turns_completed"),
        "bot_version": saved_version,
        "modes": read_modes(saved),
        "races": _races_of(saved),
        "probes": {},
        "probe_errors": [],
    }
    if not archive.is_dir():
        entry["probe_errors"].append(f"archive missing: {archive}")
        return entry
    try:
        report = probe_fn(archive)
    except Exception as exc:  # noqa: BLE001 - a probe failure must not lose the panel
        entry["probe_errors"].append(f"{type(exc).__name__}: {exc}")
        return entry
    entry["probes"] = {
        item["probe"]: item for item in report.get("probes", []) if "probe" in item
    }
    entry["probe_errors"] = list(report.get("errors") or [])
    return entry


def build_panel(
    config: PanelConfig,
    summary: dict,
    *,
    bot_version_value: str,
    probe_fn=probe_match,
    modes: dict | None = None,
) -> dict:
    """The panel document from a finished series summary.

    Every match is checked against the panel's bot version: a reused
    archive of another version would silently turn the paired deltas into
    noise.  Reused archives of the *same* version are recorded as a
    warning (a resumed panel is legitimate, a mixed one is not).
    """
    modes_snapshot = read_modes(
        {"modes": modes if modes is not None else collect_modes()}
    )
    matches = [
        _match_entry(
            record,
            config.matches_dir() / str(record.get("match_id")),
            probe_fn,
            panel_version=bot_version_value,
        )
        for record in summary.get("matches", [])
    ]
    issues = [
        f"seed {item.get('seed')}: {issue}"
        for item in matches
        for issue in item.get("issues", [])
    ]
    if issues:
        raise MatchError(
            "panel matches do not belong to one bot version:\n  "
            + "\n  ".join(issues)
        )
    warnings = [
        f"seed {item.get('seed')}: archive reused (run_series skipped it)"
        for item in matches
        if item.get("reused")
    ]
    return {
        "format": 1,
        "created": datetime.now().isoformat(timespec="seconds"),
        "label": config.label,
        "bot_version": bot_version_value,
        "seeds": list(config.seeds),
        "turns": config.turns,
        "mode": config.mode(),
        "modes": modes_snapshot,
        "config": config.as_dict(),
        "warnings": warnings,
        "series": {
            "id": f"panel-{config.label}",
            "summary": str(config.series_out() / f"panel-{config.label}" / SUMMARY_JSON),
            "totals": summary.get("totals") or {},
        },
        "matches": matches,
    }


def load_panel(path: str | Path) -> dict:
    """Read ``panel.json`` from a panel directory (or a JSON file)."""
    path = Path(path)
    if path.is_dir():
        path = path / PANEL_JSON
    data = read_json(path)
    if data is None:
        raise MatchError(f"no panel document at {path}")
    return data


# ---------------------------------------------------------------------------
# Paired comparison
# ---------------------------------------------------------------------------
def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0, "mean": None, "median": None}
    return {
        "n": len(values),
        "mean": round(statistics.fmean(values), 3),
        "median": round(statistics.median(values), 3),
    }


def _delta(candidate, baseline) -> float | int | None:
    left, right = _number(candidate), _number(baseline)
    if left is None or right is None:
        return None
    value = left - right
    return int(value) if value.is_integer() else round(value, 3)


def _guard_panels(baseline: dict, candidate: dict) -> list[str]:
    """Refuse a comparison that would silently mix versions or modes.

    Raises :class:`MatchError` for a same-version comparison (nothing can
    change), a match whose ``match.json`` version differs from its panel,
    or two panels measured in different game modes.  Returns warnings for
    what cannot be proven (missing version/mode metadata, reused archives).
    """
    warnings: list[str] = []
    base_version = baseline.get("bot_version")
    cand_version = candidate.get("bot_version")
    if base_version and cand_version and base_version == cand_version:
        raise MatchError(
            f"baseline and candidate have the same bot_version {base_version}: "
            "their deltas are zero by construction; run the candidate with the "
            "patched code"
        )
    if not base_version or not cand_version:
        warnings.append(
            "bot_version is missing in one panel; the comparison cannot prove "
            "that two different bot versions were measured"
        )
    for side, document in (("baseline", baseline), ("candidate", candidate)):
        version = document.get("bot_version")
        for item in document.get("matches", []):
            seed = item.get("seed")
            saved = item.get("bot_version")
            if saved is not None and version is not None and saved != version:
                raise MatchError(
                    f"{side} seed {seed}: match bot_version {saved} != panel "
                    f"bot_version {version}"
                )
            if item.get("issues"):
                raise MatchError(
                    f"{side} seed {seed}: " + "; ".join(item["issues"])
                )
            if item.get("skipped") or item.get("reused"):
                warnings.append(
                    f"{side} seed {seed}: archive reused (run_series skipped it)"
                )
            if item.get("error") or item.get("mp") is None:
                warnings.append(
                    f"{side} seed {seed}: match has no score "
                    f"({item.get('error') or 'mp is missing'}); it is left out "
                    "of the score totals"
                )
    base_mode = mode_of(baseline)
    cand_mode = mode_of(candidate)
    if any(value is not None for value in base_mode.values()) and any(
        value is not None for value in cand_mode.values()
    ):
        for key in MODE_FIELDS:
            left, right = base_mode.get(key), cand_mode.get(key)
            if left is None or right is None:
                if left != right:
                    warnings.append(
                        f"mode field {key!r} is missing in one panel "
                        f"({left!r} vs {right!r}); cannot prove the modes match"
                    )
                continue
            if left != right:
                raise MatchError(
                    f"baseline and candidate measure different modes: "
                    f"{key} {left!r} vs {right!r}"
                )
    else:
        warnings.append("mode metadata is missing in one panel")
    return warnings


def compare_panels(baseline: dict, candidate: dict) -> dict:
    """Paired deltas by seed, race and probe; never a verdict.

    A seed is paired only when both panels have a scored match for it.  The
    race split is derived from the seed, so the per-race rows compare the
    same race in the same galaxy.  :func:`_guard_panels` refuses a
    comparison of one bot version or of two different game modes.
    """
    warnings = _guard_panels(baseline, candidate)
    # Rollout modes are information here, never a guard: an off/enforce A/B
    # is exactly what a baseline/candidate comparison is for.  The snapshot
    # is attached to the report so the arms stay distinguishable later.
    base_modes = read_modes(baseline)
    cand_modes = read_modes(candidate)
    for key in ENV_MODE_FIELDS:
        if base_modes[key] != cand_modes[key]:
            left = base_modes[key] or "off"
            right = cand_modes[key] or "off"
            warnings.append(
                f"mode {key!r} differs between panels: "
                f"baseline {left!r}, candidate {right!r}"
            )
    base = {item.get("seed"): item for item in baseline.get("matches", [])}
    cand = {item.get("seed"): item for item in candidate.get("matches", [])}
    common = sorted(seed for seed in base.keys() & cand.keys() if seed is not None)
    scored = [
        seed
        for seed in common
        if base[seed].get("mp") is not None and cand[seed].get("mp") is not None
    ]
    only_base = sorted(seed for seed in base.keys() - cand.keys() if seed is not None)
    only_cand = sorted(seed for seed in cand.keys() - base.keys() if seed is not None)

    per_seed: list[dict] = []
    for seed in common:
        left, right = base[seed], cand[seed]
        per_seed.append(
            {
                "seed": seed,
                "baseline": {
                    "match_id": left.get("match_id"),
                    "mp": left.get("mp"),
                    "opponent": left.get("opponent"),
                    "delta": left.get("delta"),
                },
                "candidate": {
                    "match_id": right.get("match_id"),
                    "mp": right.get("mp"),
                    "opponent": right.get("opponent"),
                    "delta": right.get("delta"),
                },
                "delta": {
                    "mp": _delta(right.get("mp"), left.get("mp")),
                    "opponent": _delta(right.get("opponent"), left.get("opponent")),
                    "delta": _delta(right.get("delta"), left.get("delta")),
                },
            }
        )

    def totals(source: dict) -> dict:
        rows = [source[seed] for seed in scored]
        return {
            "mp": sum(int(row.get("mp") or 0) for row in rows),
            "opponent": sum(int(row.get("opponent") or 0) for row in rows),
            "delta": sum(int(row.get("delta") or 0) for row in rows),
        }

    base_totals = totals(base)
    cand_totals = totals(cand)

    races: dict[str, dict[int, dict[int, int]]] = {"baseline": {}, "candidate": {}}
    for seed in common:
        races["baseline"][seed] = {
            int(race): value for race, value in (base[seed].get("races") or {}).items()
        }
        races["candidate"][seed] = {
            int(race): value
            for race, value in (cand[seed].get("races") or {}).items()
        }
    per_race: list[dict] = []
    for seed in common:
        for race in sorted(
            races["baseline"].get(seed, {}).keys()
            | races["candidate"].get(seed, {}).keys()
        ):
            left = races["baseline"][seed].get(race)
            right = races["candidate"][seed].get(race)
            per_race.append(
                {
                    "seed": seed,
                    "race": race,
                    "baseline": left,
                    "candidate": right,
                    "delta": _delta(right, left),
                }
            )
    race_summary: list[dict] = []
    for race in sorted({item["race"] for item in per_race}):
        rows = [item for item in per_race if item["race"] == race]
        deltas = [item["delta"] for item in rows if item["delta"] is not None]
        race_summary.append(
            {
                "race": race,
                "n": len(deltas),
                "delta_mean": (
                    round(statistics.fmean(deltas), 3) if deltas else None
                ),
                "delta_median": round(statistics.median(deltas), 3) if deltas else None,
            }
        )

    probe_ids = sorted(
        {
            probe
            for item in list(base.values()) + list(cand.values())
            for probe in (item.get("probes") or {})
        }
    )
    per_probe: list[dict] = []
    for probe in probe_ids:
        rows: list[dict] = []
        unit = ""
        source = ""
        for seed in common:
            left = (base[seed].get("probes") or {}).get(probe) or {}
            right = (cand[seed].get("probes") or {}).get(probe) or {}
            unit = unit or left.get("unit") or right.get("unit") or ""
            source = source or left.get("source") or right.get("source") or ""
            rows.append(
                {
                    "seed": seed,
                    "baseline": left.get("value"),
                    "candidate": right.get("value"),
                    "delta": _delta(right.get("value"), left.get("value")),
                }
            )
        left_values = [
            _number(item["baseline"])
            for item in rows
            if _number(item["baseline"]) is not None
        ]
        right_values = [
            _number(item["candidate"])
            for item in rows
            if _number(item["candidate"]) is not None
        ]
        deltas = [item["delta"] for item in rows if item["delta"] is not None]
        per_probe.append(
            {
                "probe": probe,
                "unit": unit,
                "source": source,
                "n": len(deltas),
                "baseline_mean": _stats(left_values)["mean"],
                "candidate_mean": _stats(right_values)["mean"],
                "delta_mean": (
                    round(statistics.fmean(deltas), 3) if deltas else None
                ),
                "delta_median": (
                    round(statistics.median(deltas), 3) if deltas else None
                ),
                # Directions are counts, not judgements: up/down are simply
                # the sign of candidate - baseline.
                "up": sum(1 for value in deltas if value > 0),
                "down": sum(1 for value in deltas if value < 0),
                "same": sum(1 for value in deltas if value == 0),
                "per_seed": rows,
            }
        )

    return {
        "format": 1,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "baseline": {
            "label": baseline.get("label"),
            "bot_version": baseline.get("bot_version"),
            "seeds": baseline.get("seeds"),
        },
        "candidate": {
            "label": candidate.get("label"),
            "bot_version": candidate.get("bot_version"),
            "seeds": candidate.get("seeds"),
        },
        "bot_version": {
            "baseline": baseline.get("bot_version"),
            "candidate": candidate.get("bot_version"),
            "changed": baseline.get("bot_version") != candidate.get("bot_version"),
        },
        "mode": {
            "baseline": mode_of(baseline),
            "candidate": mode_of(candidate),
            "same": mode_of(baseline) == mode_of(candidate),
        },
        "modes": {
            "baseline": base_modes,
            "candidate": cand_modes,
            "same": base_modes == cand_modes,
        },
        "warnings": warnings,
        "seeds": {
            "common": common,
            "scored": scored,
            "only_baseline": only_base,
            "only_candidate": only_cand,
        },
        "scores": {
            "per_seed": per_seed,
            "totals": {
                "baseline": base_totals,
                "candidate": cand_totals,
                "delta": {
                    key: cand_totals[key] - base_totals[key] for key in base_totals
                },
            },
            "mean_per_seed": {
                side: {
                    key: round(value / len(scored), 3) if scored else None
                    for key, value in side_totals.items()
                }
                for side, side_totals in (
                    ("baseline", base_totals),
                    ("candidate", cand_totals),
                )
            },
        },
        "races": {"per_seed_race": per_race, "per_race": race_summary},
        "probes": {"per_probe": per_probe},
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def _cell(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def _signed(value) -> str:
    if value is None:
        return "-"
    return f"{value:+g}" if isinstance(value, (int, float)) else str(value)


def render_panel_report(comparison: dict) -> str:
    """Markdown tables of the paired deltas (numbers only, no verdict)."""
    base = comparison.get("baseline") or {}
    cand = comparison.get("candidate") or {}
    seeds = comparison.get("seeds") or {}
    scores = comparison.get("scores") or {}
    totals = scores.get("totals") or {}
    mode = comparison.get("mode") or {}
    base_mode = mode.get("baseline") or {}
    env_modes = comparison.get("modes") or {}
    base_modes = env_modes.get("baseline") or {}
    cand_modes = env_modes.get("candidate") or {}

    def mode_pair(key: str) -> str:
        def shown(value) -> str:
            if not value:
                return "off" if key in ("intent", "playbook") else "-"
            return str(value)

        return f"`{shown(base_modes.get(key))}` / `{shown(cand_modes.get(key))}`"

    lines = [
        f"# Панель: `{base.get('label')}` → `{cand.get('label')}`",
        "",
        f"- Baseline bot_version: `{base.get('bot_version')}`",
        f"- Candidate bot_version: `{cand.get('bot_version')}`",
        f"- Режим: opponent `{base_mode.get('opponent')}`, "
        f"рас у бота `{base_mode.get('bot_race_count')}`, "
        f"ходов `{base_mode.get('turns')}`, "
        f"shiplist `{base_mode.get('shiplist') or 'standard'}`, "
        f"старт `{base_mode.get('planets_per_race')}` планета(ы) / "
        f"`{base_mode.get('ships_per_race')}` кораблей",
        f"- Режимы (env, base / cand): intent {mode_pair('intent')}, "
        f"playbook {mode_pair('playbook')}, "
        f"bundle {mode_pair('playbook_bundle')}, "
        f"targets {mode_pair('playbook_targets')}, "
        f"rules {mode_pair('playbook_rules')}",
        f"- Общие seed: {seeds.get('common')}",
        f"- Со счётом у обеих панелей: {seeds.get('scored')}",
        f"- Только в baseline: {seeds.get('only_baseline')}",
        f"- Только в candidate: {seeds.get('only_candidate')}",
    ]
    warnings = comparison.get("warnings") or []
    if warnings:
        lines += ["", "## Предупреждения", ""]
        lines += [f"- {item}" for item in warnings]
    lines += [
        "",
        "> Только цифры. «Fixed» в реестре паттернов означает улучшение",
        "> пробы на панели, а не исчезновение строки из лога. Решение о",
        "> приёме патча принимает человек, отчёт его не выносит.",
        "",
        "## Счёт по seed",
        "",
        "| Seed | mp base | mp cand | Δ mp | opp base | opp cand | Δ opp | Δ Δ |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in scores.get("per_seed") or []:
        left = row.get("baseline") or {}
        right = row.get("candidate") or {}
        delta = row.get("delta") or {}
        lines.append(
            f"| {row.get('seed')} | {_cell(left.get('mp'))} | "
            f"{_cell(right.get('mp'))} | {_signed(delta.get('mp'))} | "
            f"{_cell(left.get('opponent'))} | {_cell(right.get('opponent'))} | "
            f"{_signed(delta.get('opponent'))} | {_signed(delta.get('delta'))} |"
        )
    total = totals.get("delta") or {}
    lines += [
        "",
        f"- Итог Δ: mp {_signed(total.get('mp'))}, "
        f"opponent {_signed(total.get('opponent'))}, "
        f"score delta {_signed(total.get('delta'))}.",
        "",
        "## Пробы",
        "",
        "| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in (comparison.get("probes") or {}).get("per_probe") or []:
        lines.append(
            f"| `{item.get('probe')}` | {item.get('unit') or ''} | "
            f"{item.get('n')} | {_cell(item.get('baseline_mean'))} | "
            f"{_cell(item.get('candidate_mean'))} | "
            f"{_signed(item.get('delta_mean'))} | "
            f"{_signed(item.get('delta_median'))} | "
            f"{item.get('up')} | {item.get('down')} | {item.get('same')} |"
        )
    race_summary = (comparison.get("races") or {}).get("per_race") or []
    if race_summary:
        lines += [
            "",
            "## Очки по расам",
            "",
            "| Раса | n | Δ mean | Δ median |",
            "| ---: | ---: | ---: | ---: |",
        ]
        for item in race_summary:
            lines.append(
                f"| {item.get('race')} | {item.get('n')} | "
                f"{_signed(item.get('delta_mean'))} | "
                f"{_signed(item.get('delta_median'))} |"
            )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def run_panel(config: PanelConfig, *, runner=None, log=print, probe_fn=probe_match) -> dict:
    """Run the panel's series, probe every match, optionally diff a baseline."""
    validate_panel_config(config)
    out = Path(config.out)
    out.mkdir(parents=True, exist_ok=True)
    version = bot_version()
    modes = collect_modes()
    log(
        f"panel {config.label}: seeds {list(config.seeds)}, turns {config.turns}, "
        f"opponent {config.opponent}, bot races {config.bot_race_count}, "
        f"shiplist {config.shiplist or 'standard'}, "
        f"bot_version {version[:12]}…"
    )
    if config.mode() != CYCLE_MODE:
        log(
            "WARNING: the panel mode differs from cycle-10x50 "
            f"({config.mode()}); the comparison stores the mode and refuses "
            "a mixed baseline/candidate"
        )
    check_archive_versions(config, version, log=log)
    summary = run_series(series_config(config), runner=runner, log=log)
    version_after = bot_version()
    if version_after != version:
        raise MatchError(
            "the bot code changed while the panel was running: "
            f"{version} -> {version_after}; the matches are not one version"
        )
    panel = build_panel(
        config, summary, bot_version_value=version, probe_fn=probe_fn, modes=modes
    )
    write_json(out / PANEL_JSON, panel)
    write_json(out / SUMMARY_JSON, summary)
    log(f"panel written: {out / PANEL_JSON}")
    if config.baseline:
        comparison = compare_panels(load_panel(config.baseline), panel)
        write_json(out / REPORT_JSON, comparison)
        (out / REPORT_MD).write_text(
            render_panel_report(comparison), encoding="utf-8"
        )
        log(f"comparison written: {out / REPORT_MD}")
    return panel


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.arena.run_panel",
        description=(
            "Run a fixed-seed arena panel, probe every match and compare it "
            "with a baseline panel (paired by seed)."
        ),
    )
    parser.add_argument("--seeds", default="6001-6003", help="seeds (default 6001-6003)")
    parser.add_argument("--turns", type=int, default=50, help="turns per match")
    parser.add_argument("--label", default="panel", help="panel name")
    parser.add_argument(
        "--out", type=Path, default=None, help="panel directory (default panels/<label>)"
    )
    parser.add_argument(
        "--baseline", type=Path, default=None, help="baseline panel directory or panel.json"
    )
    parser.add_argument(
        "--bot-race-count",
        type=int,
        default=11,
        help="races played by the bot (default 11: every race, self-play)",
    )
    parser.add_argument(
        "--opponent",
        choices=("romulus", "self"),
        default="self",
        help="who plays the other seat (default self: our bot on every race)",
    )
    parser.add_argument(
        "--shiplist", default=None, help="ship-list package id (default: standard)"
    )
    parser.add_argument(
        "--planets-per-race",
        type=int,
        default=1,
        help="starting planets per race (default 1: home world with starbase)",
    )
    parser.add_argument(
        "--ships-per-race",
        type=int,
        default=0,
        help="starting ships per race (default 0)",
    )
    parser.add_argument(
        "--vpa-replay",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="run the post-match VPA replay (default: off)",
    )
    parser.add_argument(
        "--force", action="store_true", help="replay archives that already exist"
    )
    parser.add_argument("--retries", type=int, default=1, help="retries per match")
    parser.add_argument(
        "--no-reports",
        dest="reports",
        action="store_false",
        help="skip the per-race decision reports",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="scratch directory (default: $VGAP_ARENA_WORK or the noswap RAM disk)",
    )
    parser.add_argument(
        "--matches-out", type=Path, default=None, help="parent of the match archives"
    )
    parser.add_argument(
        "--series-dir", type=Path, default=None, help="parent of the series manifest"
    )
    return parser


def config_from_args(args: argparse.Namespace) -> PanelConfig:
    out = args.out if args.out is not None else DEFAULT_PANEL_DIR / args.label
    return PanelConfig(
        label=args.label,
        seeds=parse_seeds(args.seeds),
        turns=args.turns,
        out=Path(out),
        baseline=args.baseline,
        bot_race_count=args.bot_race_count,
        opponent=args.opponent,
        shiplist=args.shiplist,
        planets_per_race=args.planets_per_race,
        ships_per_race=args.ships_per_race,
        vpa_replay=args.vpa_replay,
        reports=args.reports,
        retries=max(0, args.retries),
        force=args.force,
        work_dir=args.work_dir,
        matches_out=args.matches_out,
        series_dir=args.series_dir,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = config_from_args(args)
        run_panel(config)
    except (MatchError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
