#!/usr/bin/env python3
"""Run a small arena league: mirror-paired matches for several seeds.

A league entry is one seed and one mirror pair: the bot plays races 1-6 in
one match and races 7-11 in the other (the opponent gets the complement).
That balances the race asymmetry of a single 5-vs-6 match.

The runner reuses :mod:`bots.arena.run_match` for every match, skips archives
that already exist (unless ``--force``), keeps going when a match's VPA replay
fails (``replay_ok: false``) and writes ``league-summary.md`` / ``.json``.

CLI::

    python -m bots.arena.run_league --seeds 42,43,44 --turns 100

Standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/arena/run_league.py``
    sys.path.insert(0, str(ROOT))

from bots.arena.run_match import (  # noqa: E402
    DEFAULT_OUT_DIR,
    DEFAULT_WORK_DIR,
    MatchConfig,
    MatchError,
    compress_races,
    match_id,
    parse_races,
    read_json,
    run_match,
    split_races,
    validate_config,
    write_json,
)

__all__ = [
    "DEFAULT_ROMULUS_NATIVE",
    "LeagueConfig",
    "aggregate",
    "archive_has_content",
    "build_parser",
    "config_from_args",
    "main",
    "mirror_race_sets",
    "parse_seeds",
    "render_markdown",
    "run_league",
]

#: Native Romulus launcher used by the league (Linux, no DOSBox).
DEFAULT_ROMULUS_NATIVE = (
    ROOT / "bots" / "tournament" / "romulus-native" / "run_romulus_native.sh"
)
DEFAULT_ROMULUS_CMD = (
    f"{DEFAULT_ROMULUS_NATIVE} -g {{game}} -s {{sandbox}} -k -p all"
)

SUMMARY_MD = "league-summary.md"
SUMMARY_JSON = "league-summary.json"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass
class LeagueConfig:
    """A league run: seeds plus the shared :class:`MatchConfig` defaults."""

    seeds: tuple[int, ...] = (42, 43, 44)
    summary_dir: Path = ROOT / "bots" / "arena"
    match: MatchConfig = field(default_factory=MatchConfig)

    def as_dict(self) -> dict:
        match = self.match.as_dict()
        match.pop("seed", None)  # one seed per match; the list is above
        return {
            "seeds": list(self.seeds),
            **match,
            "summary_dir": str(self.summary_dir),
        }


def parse_seeds(value: str | int | list[int] | tuple[int, ...]) -> tuple[int, ...]:
    """Parse ``42,43,44`` or ``42-44`` into a sorted tuple of seeds."""
    if isinstance(value, int):
        tokens = [str(value)]
    elif isinstance(value, str):
        value = re.sub(r"\s*-\s*", "-", value.strip())
        tokens = re.split(r"[,\s;]+", value)
    else:
        tokens = [str(item) for item in value]
    seeds: set[int] = set()
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        if token.startswith("-"):
            raise MatchError(f"seed must not be negative: {token!r}")
        if "-" in token:
            low_text, high_text = token.split("-", 1)
            try:
                low, high = int(low_text), int(high_text)
            except ValueError as exc:
                raise MatchError(f"bad seed range {token!r}") from exc
            if low > high:
                raise MatchError(f"seed range is reversed: {token!r}")
            seeds.update(range(low, high + 1))
        else:
            try:
                seeds.add(int(token))
            except ValueError as exc:
                raise MatchError(f"bad seed {token!r}") from exc
    if not seeds:
        raise MatchError("no seeds selected")
    bad = sorted(seed for seed in seeds if seed < 0)
    if bad:
        raise MatchError(f"seeds must not be negative: {bad}")
    return tuple(sorted(seeds))


def mirror_race_sets(
    bot_races: tuple[int, ...] | list[int], opponent: str = "romulus"
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """The two race sets of a mirror pair (the bot's set and its complement)."""
    races = parse_races(bot_races)
    first, second = split_races(races, opponent)
    return first, second


# ---------------------------------------------------------------------------
# Match records
# ---------------------------------------------------------------------------
def archive_has_content(path: str | Path) -> bool:
    """Whether *path* holds a match (the ``.lock`` file alone does not count)."""
    directory = Path(path)
    if not directory.is_dir():
        return False
    return any(entry.name != ".lock" for entry in directory.iterdir())


def _winner(mp: int | None, opponent: int | None) -> str | None:
    if mp is None or opponent is None:
        return None
    if mp > opponent:
        return "mp"
    if mp < opponent:
        return "opponent"
    return "tie"


#: Score components shown per team.  ``ships`` is capital ships + freighters.
_COMPONENT_FIELDS = ("planets", "bases", "capital_ships", "freighters", "ships")
#: Keys in a ``match.json`` per-race entry for each component (``ships`` is
#: derived as capital + freighters, with an explicit ``ships`` fallback).
_COMPONENT_SOURCE_KEYS = {
    "planets": ("planets",),
    "bases": ("bases",),
    "capital_ships": ("combat_ships", "capital_ships"),
    "freighters": ("freighters",),
}


def _component_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _components_from_match(
    match: dict | None,
    mp_races: tuple[int, ...] | list[int],
    opponent_races: tuple[int, ...] | list[int],
) -> dict[str, int | None]:
    """Sum the Tim's-score components per team from ``scores.races``.

    Old ``match.json`` files without ``scores.races`` (or entries missing a
    component) yield ``None`` for the affected field instead of raising, so
    the league summary renders ``-`` for them.
    """
    empty = {
        f"{side}_{component}": None
        for side in ("mp", "opponent")
        for component in _COMPONENT_FIELDS
    }
    if not isinstance(match, dict):
        return empty
    scores = match.get("scores")
    if not isinstance(scores, dict):
        return empty
    entries = scores.get("races")
    if not isinstance(entries, list) or not entries:
        return empty
    mp_set = {int(race) for race in mp_races}
    opponent_set = {int(race) for race in opponent_races}
    totals: dict[str, dict[str, int]] = {
        side: {component: 0 for component in _COMPONENT_FIELDS}
        for side in ("mp", "opponent")
    }
    incomplete: set[tuple[str, str]] = set()
    present: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        race = _component_int(entry.get("race"))
        owner = entry.get("owner")
        if race is not None and race in mp_set:
            side = "mp"
        elif race is not None and race in opponent_set:
            side = "opponent"
        elif owner == "mp":
            side = "mp"
        elif owner in ("opponent", "opp"):
            side = "opponent"
        else:
            continue
        present.add(side)
        values: dict[str, int | None] = {}
        for component, keys in _COMPONENT_SOURCE_KEYS.items():
            value: int | None = None
            for key in keys:
                if key in entry:
                    value = _component_int(entry.get(key))
                    break
            values[component] = value
            if value is None:
                incomplete.add((side, component))
            else:
                totals[side][component] += value
        capital = values["capital_ships"]
        freighters = values["freighters"]
        if capital is not None and freighters is not None:
            ships: int | None = capital + freighters
        elif "ships" in entry:
            ships = _component_int(entry.get("ships"))
        else:
            ships = None
        if ships is None:
            incomplete.add((side, "ships"))
        else:
            totals[side]["ships"] += ships
    result = dict(empty)
    for side in ("mp", "opponent"):
        if side not in present:
            continue
        for component in _COMPONENT_FIELDS:
            if (side, component) not in incomplete:
                result[f"{side}_{component}"] = totals[side][component]
    return result


def _record_from_match(
    match: dict | None,
    *,
    match_id_value: str,
    seed: int,
    mp_races: tuple[int, ...],
    opponent_races: tuple[int, ...],
    skipped: bool,
    exit_code: int | None,
    error: str | None = None,
) -> dict:
    match = match or {}
    scores = match.get("scores") or {}
    if not isinstance(scores, dict):
        scores = {}
    mp = scores.get("mp")
    opponent = scores.get("opponent")
    mp = int(mp) if isinstance(mp, (int, float)) else None
    opponent = int(opponent) if isinstance(opponent, (int, float)) else None
    races = match.get("races") or {}
    if not isinstance(races, dict):
        races = {}
    saved_mp = tuple(races.get("mp") or mp_races)
    saved_opp = tuple(races.get("opponent") or opponent_races)
    replay_errors = list(match.get("vpa_replay_errors") or [])
    if match:
        replay_ok: bool | None = not replay_errors
    else:
        replay_ok = None
    if mp is not None and saved_mp:
        mp_per_race: float | None = round(mp / len(saved_mp), 2)
    else:
        mp_per_race = None
    if opponent is not None and saved_opp:
        opponent_per_race: float | None = round(opponent / len(saved_opp), 2)
    else:
        opponent_per_race = None
    components = _components_from_match(match, saved_mp, saved_opp)
    return {
        "match_id": match_id_value,
        "seed": seed,
        "mp_races": list(saved_mp),
        "opponent_races": list(saved_opp),
        "skipped": skipped,
        "exit_code": exit_code,
        "replay_ok": replay_ok,
        "replay_errors": replay_errors,
        "error": error,
        "turns_completed": match.get("turns_completed"),
        "duration_seconds": match.get("duration_seconds"),
        "mp": mp,
        "opponent": opponent,
        "delta": (mp - opponent) if mp is not None and opponent is not None else None,
        "mp_per_race": mp_per_race,
        "opponent_per_race": opponent_per_race,
        "mp_planets": components["mp_planets"],
        "opponent_planets": components["opponent_planets"],
        "mp_bases": components["mp_bases"],
        "opponent_bases": components["opponent_bases"],
        "mp_capital_ships": components["mp_capital_ships"],
        "opponent_capital_ships": components["opponent_capital_ships"],
        "mp_freighters": components["mp_freighters"],
        "opponent_freighters": components["opponent_freighters"],
        "mp_ships": components["mp_ships"],
        "opponent_ships": components["opponent_ships"],
        "winner": _winner(mp, opponent),
    }


# ---------------------------------------------------------------------------
# Aggregation / report
# ---------------------------------------------------------------------------
def _totals(records: list[dict]) -> dict:
    scored = [record for record in records if record["mp"] is not None]
    mp_total = sum(record["mp"] for record in scored)
    opponent_total = sum(record["opponent"] for record in scored)
    mp_slots = sum(len(record["mp_races"]) for record in scored)
    opponent_slots = sum(len(record["opponent_races"]) for record in scored)
    replay_failed = [
        record["match_id"] for record in records if record["replay_ok"] is False
    ]
    unknown = [
        record["match_id"] for record in records if record["replay_ok"] is None
    ]
    # Component sums use only scored records that carry the component; the
    # per-race average divides by the seats of those records (not by every
    # scored seat), so an old match.json without components cannot dilute it.
    # A component nobody carries stays None (unknown), never a fake 0.
    component_totals: dict[str, int | float | None] = {}
    for side in ("mp", "opponent"):
        races_key = "mp_races" if side == "mp" else "opponent_races"
        for component in _COMPONENT_FIELDS:
            field = f"{side}_{component}"
            carrying = [
                record for record in scored if record.get(field) is not None
            ]
            total_value = (
                sum(int(record[field]) for record in carrying) if carrying else None
            )
            slots = sum(len(record.get(races_key) or []) for record in carrying)
            component_totals[field] = total_value
            component_totals[f"{field}_per_race"] = (
                round(total_value / slots, 2)
                if total_value is not None and slots
                else None
            )
    return {
        "matches": len(records),
        "scored_matches": len(scored),
        "replay_ok": sum(1 for record in records if record["replay_ok"] is True),
        "replay_failed": replay_failed,
        "replay_unknown": unknown,
        "mp": mp_total,
        "opponent": opponent_total,
        "delta": mp_total - opponent_total,
        "mp_per_race": round(mp_total / mp_slots, 2) if mp_slots else None,
        "opponent_per_race": (
            round(opponent_total / opponent_slots, 2) if opponent_slots else None
        ),
        **component_totals,
        "wins": sum(1 for record in records if record["winner"] == "mp"),
        "losses": sum(1 for record in records if record["winner"] == "opponent"),
        "ties": sum(1 for record in records if record["winner"] == "tie"),
    }


def aggregate(records: list[dict], config: LeagueConfig | None = None) -> dict:
    """Build the league summary from per-match records."""
    records = list(records)
    pairs: list[dict] = []
    seeds = [seed for seed in dict.fromkeys(record["seed"] for record in records)]
    for seed in seeds:
        group = [record for record in records if record["seed"] == seed]
        totals = _totals(group)
        if totals["delta"] > 0:
            verdict = "mp"
        elif totals["delta"] < 0:
            verdict = "opponent"
        else:
            verdict = "tie"
        pair_components = {
            field: totals.get(field)
            for component in _COMPONENT_FIELDS
            for field in (
                f"mp_{component}",
                f"opponent_{component}",
                f"mp_{component}_per_race",
                f"opponent_{component}_per_race",
            )
        }
        pairs.append(
            {
                "seed": seed,
                "matches": [record["match_id"] for record in group],
                "mp": totals["mp"],
                "opponent": totals["opponent"],
                "delta": totals["delta"],
                "mp_per_race": totals["mp_per_race"],
                "opponent_per_race": totals["opponent_per_race"],
                **pair_components,
                "verdict": verdict,
                "replay_ok": all(
                    record["replay_ok"] is True for record in group
                ),
            }
        )
    return {
        "format": 1,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config": config.as_dict() if config is not None else {},
        "matches": records,
        "totals": _totals(records),
        "pairs": pairs,
    }


def _score(value) -> str:
    return "-" if value is None else str(value)


def _per_race(value) -> str:
    return "-" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)


def _replay(value) -> str:
    if value is True:
        return "ok"
    if value is False:
        return "FAILED"
    return "unknown"


def render_markdown(summary: dict) -> str:
    """Human-readable league report (matches, team totals, mirror pairs)."""
    config = summary.get("config") or {}
    totals = summary.get("totals") or {}
    lines = [
        "# Arena league summary",
        "",
        f"- **Generated:** {summary.get('generated', '')}",
        f"- **Seeds:** {config.get('seeds', [])}",
        f"- **Turns:** {config.get('turns', '-')}",
        f"- **Ship list:** {config.get('shiplist') or 'standard'}",
        f"- **Opponent:** {config.get('opponent', '-')}",
        "",
        "## Matches",
        "",
        "Ships = capital ships + freighters (the breakdown is in the JSON).",
        "",
        "| Seed | Match | mp races | opp races | mp | opp | Δ | "
        "mp planets | opp planets | mp bases | opp bases | "
        "mp ships | opp ships | mp/race | opp/race | Winner | Replay |",
        "| ---: | :--- | :--- | :--- | ---: | ---: | ---: | "
        "---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- |",
    ]
    for record in summary.get("matches", []):
        lines.append(
            f"| {record['seed']} | `{record['match_id']}` | "
            f"{compress_races(record['mp_races'])} | "
            f"{compress_races(record['opponent_races'])} | "
            f"{_score(record.get('mp'))} | {_score(record.get('opponent'))} | "
            f"{_score(record.get('delta'))} | "
            f"{_score(record.get('mp_planets'))} | "
            f"{_score(record.get('opponent_planets'))} | "
            f"{_score(record.get('mp_bases'))} | "
            f"{_score(record.get('opponent_bases'))} | "
            f"{_score(record.get('mp_ships'))} | "
            f"{_score(record.get('opponent_ships'))} | "
            f"{_per_race(record.get('mp_per_race'))} | "
            f"{_per_race(record.get('opponent_per_race'))} | "
            f"{record.get('winner') or '-'} | {_replay(record.get('replay_ok'))} |"
        )
    lines += [
        "",
        "## Team totals",
        "",
        f"- matches: **{totals.get('matches', 0)}** "
        f"(scored {totals.get('scored_matches', 0)}, "
        f"replay ok {totals.get('replay_ok', 0)})",
        f"- mp **{totals.get('mp', 0)}** vs opponent "
        f"**{totals.get('opponent', 0)}** "
        f"(Δ {totals.get('delta', 0):+d})",
        f"- per race: mp **{_per_race(totals.get('mp_per_race'))}** / "
        f"opponent **{_per_race(totals.get('opponent_per_race'))}**",
        f"- planets: mp **{_score(totals.get('mp_planets'))}** / "
        f"opponent **{_score(totals.get('opponent_planets'))}** "
        f"(per race {_per_race(totals.get('mp_planets_per_race'))} / "
        f"{_per_race(totals.get('opponent_planets_per_race'))})",
        f"- bases: mp **{_score(totals.get('mp_bases'))}** / "
        f"opponent **{_score(totals.get('opponent_bases'))}** "
        f"(per race {_per_race(totals.get('mp_bases_per_race'))} / "
        f"{_per_race(totals.get('opponent_bases_per_race'))})",
        f"- ships: mp **{_score(totals.get('mp_ships'))}** "
        f"(capital {_score(totals.get('mp_capital_ships'))} + "
        f"freighters {_score(totals.get('mp_freighters'))}) / "
        f"opponent **{_score(totals.get('opponent_ships'))}** "
        f"(capital {_score(totals.get('opponent_capital_ships'))} + "
        f"freighters {_score(totals.get('opponent_freighters'))}) "
        f"(per race {_per_race(totals.get('mp_ships_per_race'))} / "
        f"{_per_race(totals.get('opponent_ships_per_race'))})",
        f"- record: {totals.get('wins', 0)}W "
        f"{totals.get('losses', 0)}L {totals.get('ties', 0)}T",
        "",
        "## Mirror pairs",
        "",
        "| Seed | mp | opp | Δ | mp planets | opp planets | "
        "mp bases | opp bases | mp ships | opp ships | "
        "mp/race | opp/race | Verdict | Replay |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | "
        "---: | ---: | ---: | ---: | :--- | :--- |",
    ]
    for pair in summary.get("pairs", []):
        lines.append(
            f"| {pair['seed']} | {pair['mp']} | {pair['opponent']} | "
            f"{pair['delta']:+d} | "
            f"{_score(pair.get('mp_planets'))} | "
            f"{_score(pair.get('opponent_planets'))} | "
            f"{_score(pair.get('mp_bases'))} | "
            f"{_score(pair.get('opponent_bases'))} | "
            f"{_score(pair.get('mp_ships'))} | "
            f"{_score(pair.get('opponent_ships'))} | "
            f"{_per_race(pair.get('mp_per_race'))} | "
            f"{_per_race(pair.get('opponent_per_race'))} | {pair['verdict']} | "
            f"{'ok' if pair['replay_ok'] else 'incomplete'} |"
        )
    failed = totals.get("replay_failed") or []
    if failed:
        lines += [
            "",
            "## Replay failures",
            "",
            *[f"- `{match}`" for match in failed],
        ]
    unknown = totals.get("replay_unknown") or []
    if unknown:
        lines += [
            "",
            "## Matches without match.json",
            "",
            *[f"- `{match}`" for match in unknown],
        ]
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# League runner
# ---------------------------------------------------------------------------
def run_league(
    config: LeagueConfig,
    *,
    runner=run_match,
    log=print,
) -> dict:
    """Run (or skip) every match of the league and write the summary."""
    if not config.seeds:
        raise MatchError("no seeds selected")
    summary_dir = Path(config.summary_dir).expanduser().resolve()
    for forbidden in (ROOT / "games", ROOT / "clients"):
        forbidden = forbidden.resolve()
        if summary_dir == forbidden or forbidden in summary_dir.parents:
            raise MatchError(
                f"--summary-dir must not point inside {forbidden}: {summary_dir}"
            )
    config.summary_dir = summary_dir
    base = validate_config(replace(config.match, seed=config.seeds[0]))
    race_sets = mirror_race_sets(base.bot_races, base.opponent)
    records: list[dict] = []
    for seed in config.seeds:
        for races in race_sets:
            match_config = replace(base, seed=seed, bot_races=races)
            identifier = match_id(match_config)
            archive = Path(match_config.out_dir) / identifier
            mp_races, opponent_races = split_races(races, match_config.opponent)
            if archive_has_content(archive) and not match_config.force:
                log(f"skip {identifier}: archive already exists")
                saved = read_json(archive / "match.json")
                records.append(
                    _record_from_match(
                        saved,
                        match_id_value=identifier,
                        seed=seed,
                        mp_races=mp_races,
                        opponent_races=opponent_races,
                        skipped=True,
                        exit_code=None,
                        error=None if saved else "archive has no match.json",
                    )
                )
                continue
            log(f"run  {identifier}")
            exit_code: int | None = None
            error: str | None = None
            try:
                exit_code = int(runner(match_config))
            except (MatchError, OSError, ValueError) as exc:
                exit_code = 2
                error = str(exc)
            except Exception as exc:  # noqa: BLE001 - one match must not stop the league
                exit_code = 2
                error = f"{type(exc).__name__}: {exc}"
            saved = read_json(archive / "match.json")
            record = _record_from_match(
                saved,
                match_id_value=identifier,
                seed=seed,
                mp_races=mp_races,
                opponent_races=opponent_races,
                skipped=False,
                exit_code=exit_code,
                error=error,
            )
            if record["replay_ok"] is False:
                log(f"  replay failed for {identifier}; continuing the league")
            elif record["replay_ok"] is None:
                log(f"  no match.json for {identifier}; continuing the league")
            records.append(record)

    summary = aggregate(records, config)
    summary_dir = Path(config.summary_dir)
    write_json(summary_dir / SUMMARY_JSON, summary)
    (summary_dir / SUMMARY_MD).write_text(
        render_markdown(summary), encoding="utf-8"
    )
    log(
        f"summary: mp {summary['totals']['mp']} vs "
        f"{summary['totals']['opponent']} "
        f"({len(summary['matches'])} matches) -> {summary_dir}"
    )
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.arena.run_league",
        description=(
            "Run mirror-paired arena matches for several seeds and write "
            "league-summary.md/json."
        ),
    )
    parser.add_argument("--seeds", default="42,43,44", help="seeds, e.g. 42,43,44")
    parser.add_argument("--turns", type=int, default=100, help="turns per match")
    parser.add_argument(
        "--bot-races",
        default="1-6",
        help="races of the first match; the mirror match gets the complement",
    )
    parser.add_argument(
        "--opponent", choices=("romulus", "self"), default="romulus"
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
        "--summary-dir",
        type=Path,
        default=ROOT / "bots" / "arena",
        help="where league-summary.md/json are written",
    )
    parser.add_argument(
        "--romulus-cmd", default=DEFAULT_ROMULUS_CMD, help="opponent launcher"
    )
    parser.add_argument("--shiplist", default=None, help="ship-list package id")
    parser.add_argument(
        "--force", action="store_true", help="replay archives that already exist"
    )
    parser.add_argument(
        "--no-vpa-replay",
        dest="vpa_replay",
        action="store_false",
        help="skip the post-match VPA replay",
    )
    return parser


def config_from_args(args: argparse.Namespace) -> LeagueConfig:
    match = MatchConfig(
        turns=args.turns,
        bot_races=parse_races(args.bot_races),
        opponent=args.opponent,
        shiplist=args.shiplist,
        work_dir=args.work_dir or DEFAULT_WORK_DIR,
        out_dir=args.out,
        romulus_cmd=args.romulus_cmd,
        vpa_replay=args.vpa_replay,
        force=args.force,
        require_ram_work=args.work_dir is None,
    )
    return LeagueConfig(
        seeds=parse_seeds(args.seeds),
        summary_dir=Path(args.summary_dir),
        match=match,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = config_from_args(args)
        run_league(config)
    except (MatchError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
