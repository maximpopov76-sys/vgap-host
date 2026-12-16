#!/usr/bin/env python3
"""Named, reproducible behaviour probes for one arena match archive.

The pattern analyses (``arena/analysis/*/patterns.md``) used to count lines
in the decision log.  A line count is not a measurement: a reworded reason
moves it, and a different seed moves it even more.  This module defines a
fixed set of *probes* with an explicit definition, unit and data source, so
the same number can be recomputed for any archive:

* ``rst``       -- the saved per-turn RST files (fleet state: fuel, speed,
  mission, position, credits, hulls);
* ``trn``       -- the saved per-turn TRN files (the orders actually sent,
  e.g. the absolute ``0x0B`` fuel values);
* ``decisions`` -- the bot's JSONL decision records (only where no RST/TRN
  signal exists: a plan says "waiting for tanker", nothing else does);
* ``host``      -- PHost's ``host-turnNNN.log`` (e.g. a tow without
  rendezvous is a host warning).

Every probe returns one record::

    {"probe": "dry_fleet_pct", "value": 26.3, "unit": "%",
     "source": "rst", "details": {"turn": 50, "dry": 92, "ships": 350}}

Missing input is not an error: the probe returns ``None`` (or ``0`` for a
count) with ``source="missing"`` and a reason in ``details``.  Probes never
raise for a malformed match; the CLI reports per-input errors separately.

CLI::

    python -m bots.tools.pattern_probes arena/matches/<match-id>
    python -m bots.tools.pattern_probes <match-dir> --json --out report.json
    python -m bots.tools.pattern_probes --list

The archive may hold ``turns/`` + ``logs/`` unpacked or the usual
``turns.tar.gz`` + ``logs.tar.gz``; both are read with the existing parsers
(:mod:`vgap_bot.rst`, :mod:`vgap_bot.trn`), never a re-invented binary
format.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import tarfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Iterator

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/tools/pattern_probes.py``
    sys.path.insert(0, str(ROOT))

from vgap_bot.model import RstFile, Ship, TrnFile  # noqa: E402
from vgap_bot.rst import RstError, parse_rst_bytes  # noqa: E402
from vgap_bot.trn import TrnError, parse_trn_bytes  # noqa: E402

__all__ = [
    "DEEP_PARK_TURNS",
    "PROBES",
    "PROBE_SPECS",
    "ProbeData",
    "ProbeResult",
    "ProbeSpec",
    "USEFUL_MISSIONS",
    "load_match_inputs",
    "probe_match",
    "probe_report",
    "ship_histories",
    "streak_runs",
]

#: A parked ship counts as "deeply parked" from this many consecutive turns.
DEEP_PARK_TURNS = 20

#: RST missions that do something even at speed 0 (see Romulus ``rst.pas``:
#: 2 sweep, 3 mine, 4 kill, 6 colonize, 7 tow, 8 intercept, 9 race mission,
#: 10 cloak, 11 beam up fuel).  Mission 0 (none) and 1 (explore) only matter
#: while the ship moves.
USEFUL_MISSIONS = frozenset({2, 3, 4, 6, 7, 8, 9, 10, 11})

#: Roles of the allocator (``vgap_bot.military.ROLE_NAMES``) -- kept local so
#: the probe does not import the whole military planner.
ALLOCATOR_ROLES = frozenset(
    {
        "scout",
        "colonizer",
        "logistics",
        "defender",
        "escort",
        "attacker",
        "interceptor",
        "sweeper",
        "minelayer",
        "support",
        "hisser",
        "refuel",
        "garrison",
    }
)

_TASK_ROLE_RE = re.compile(r"^(?:idle: |hold )?([a-z0-9 _-]+?)(?: #?\d+)?[:#]")
_PLAYER_FILE_RE = re.compile(r"player(\d+)\.(rst|trn)$", re.IGNORECASE)
_HOST_LOG_RE = re.compile(r"host[^/]*\.log$", re.IGNORECASE)
_TURN_DIR_RE = re.compile(r"^t(\d+)$")


# ---------------------------------------------------------------------------
# Result / spec model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ProbeSpec:
    """Stable definition of one probe."""

    probe: str
    unit: str
    source: str
    description: str


@dataclass
class ProbeResult:
    """One measured value in the stable JSON schema."""

    probe: str
    value: float | int | None
    unit: str
    source: str
    details: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "probe": self.probe,
            "value": self.value,
            "unit": self.unit,
            "source": self.source,
            "details": self.details,
        }


SPECS: dict[str, ProbeSpec] = {}


def _spec(probe: str, unit: str, source: str, description: str) -> ProbeSpec:
    spec = ProbeSpec(probe, unit, source, description)
    SPECS[probe] = spec
    return spec


# The minimum set requested by the measurement contract, in its order.
_SPEC_DRY_FLEET = _spec(
    "dry_fleet_pct", "%", "rst",
    "share of ships with fuel=0 in the last RST",
)
_SPEC_MAX_DRY = _spec(
    "max_dry_streak", "turns", "rst",
    "longest run of consecutive turns with fuel=0 for one ship",
)
_SPEC_DEEP_PARKED = _spec(
    "deep_parked_count", "ships", "rst",
    f"ships with a speed=0 run of at least {DEEP_PARK_TURNS} turns",
)
_SPEC_MAX_PARK = _spec(
    "max_park_streak", "turns", "rst",
    "longest run of consecutive turns with speed=0 for one ship",
)
_SPEC_ZERO_WITH_FUEL = _spec(
    "zero_speed_with_fuel_pct", "%", "rst",
    "share of ship-turn records with speed=0 among records with fuel>=1",
)
_SPEC_FUEL_DELIVERED = _spec(
    "fuel_delivered_kt", "kt", "trn+rst",
    "fuel handed away by 0x0B orders (absolute value minus RST fuel, negative side)",
)
_SPEC_TANKER_WAIT = _spec(
    "tanker_wait_max", "turns", "decisions",
    "longest run of 'waiting for tanker' decisions for one ship",
)
_SPEC_WRITE_OFF = _spec(
    "write_off_count", "records", "decisions",
    "records that write a failed fuel wait off",
)
_SPEC_TOW = _spec(
    "tow_without_rendezvous", "warnings", "host",
    "host warnings 'Towing ship ... and tow target ... different coordinates'",
)
_SPEC_HANDOFF_HOLD = _spec(
    "handoff_to_hold_pct", "%", "decisions+rst",
    "share of ping-pong handoffs whose ship has speed=0 in the next RST",
)
_SPEC_ROLE_MISMATCH = _spec(
    "role_mismatch_pct", "%", "decisions",
    "share of comparable ship orders whose task role differs from assigned_role",
)
_SPEC_CREDIT_CONCENTRATION = _spec(
    "credit_concentration", "%", "rst",
    "largest single race's share of credits in the last RST",
)
_SPEC_COMBAT_SHIPS = _spec(
    "combat_ship_count", "ships", "rst",
    "armed ships in the last RST (PHost score components)",
)
_SPEC_USEFUL_MISSION = _spec(
    "useful_mission_pct", "%", "rst",
    "share of ships moving or on a productive mission in the last RST",
)

# Secondary probes: one per remaining registered pattern, all text-based
# where the bot's plan is the only observable.
_SPEC_SUPPORT_IDLE = _spec(
    "support_hull_idle_count", "records", "decisions",
    "support-hull reserve records (alchemy/refinery/terraformer)",
)
_SPEC_HISS_ZERO = _spec(
    "hiss_zero_yield_count", "records", "decisions",
    "Hissssss decisions whose reason says '+0 credits'",
)
_SPEC_FIRST_WAVE = _spec(
    "first_wave_empty_cargo_count", "records", "decisions",
    "'carry 0 colonists' plus '0 colonists left' records",
)
_SPEC_WEAK_HEURISTIC = _spec(
    "weak_heuristic_count", "records", "decisions",
    "hold-production records with a contradictory or weak justification",
)
_SPEC_BASE_DEFENCE = _spec(
    "base_defence_100_count", "records", "decisions",
    "base_defense=100 orders",
)
_SPEC_IDLE_HOLD = _spec(
    "idle_hold_no_reason_count", "records", "decisions",
    "'no profitable move this turn' holds",
)
_SPEC_ROLE_COOLDOWN = _spec(
    "role_cooldown_hold_count", "records", "decisions",
    "holds explained by a role cooldown",
)

# Task-lifecycle probes: they read the structured ``Decision.task`` record
# (TaskLedger) when the log has it and fall back to the old text/RST signals.
_SPEC_INTENT_CHURN = _spec(
    "intent_owner_churn_pct", "%", "decisions",
    "share of ships with 3+ distinct task owners (fallback: summary task role)",
)
_SPEC_TANKER_IDLE = _spec(
    "tanker_idle_overlap_pct", "%", "decisions",
    "share of ships seen both as tanker and as idle/parking",
)
_SPEC_HOLD_FUEL = _spec(
    "hold_with_fuel_unjustified_pct", "%", "decisions+rst",
    "share of hold records with fuel>=1 and no deadline or justification",
)
_SPEC_PREEMPT_HOLD = _spec(
    "preempt_to_hold_pct", "%", "decisions",
    "share of preempted tasks where the new task is a hold",
)
_SPEC_ROTATION_POINT = _spec(
    "rotation_same_point_pct", "%", "decisions+rst",
    "share of rotated tasks whose waypoint/position did not change",
)
_SPEC_TASK_REUSE = _spec(
    "task_id_reuse_violations", "records", "decisions",
    "task_id changes or reuses without a matching prior_task_id",
)
_SPEC_PAIR_SPLIT = _spec(
    "tanker_pair_split_count", "pairs", "decisions",
    "tanker/tow pairs where one side is lost or the pair is split",
)
_SPEC_FUEL_BUDGET = _spec(
    "fuel_budget_short_pct", "%", "decisions",
    "share of moving tasks with on_board+load < required",
)
_SPEC_BLOCKED = _spec(
    "blocked_without_deadline_count", "groups", "decisions",
    "blocked ship-turn intents without deadline_turn",
)

# Convergence turn-summary probes: the aggregate metrics the bot writes into
# the turn-summary ``inputs`` (absent in old archives and in gate ``off``).
_SPEC_COMMAND_CONVERGENCE = _spec(
    "command_convergence_pct", "%", "decisions",
    "commands that reached their convergence target, weighted over turn summaries",
)
_SPEC_OBLIGATION_COVERAGE = _spec(
    "obligation_coverage_pct", "%", "decisions",
    "fulfilled obligations over required ones, weighted over turn summaries",
)
_SPEC_ORPHAN_COMMANDS = _spec(
    "orphan_command_count", "commands", "decisions",
    "commands without a matching obligation, summed over turn summaries",
)
_SPEC_UNMET_OBLIGATIONS = _spec(
    "unmet_obligation_count", "obligations", "decisions",
    "required obligations left unmet, summed over turn summaries",
)

# Playbook registry probes: the planned entries of playbooks-v0.json.  Each
# one measures what the archive really carries; where the data is absent the
# probe returns ``None``/``missing`` with the reason instead of a made-up 0.
_SPEC_COLONY_KIT = _spec(
    "colony_kit_shortfall", "kt/MC", "trn+rst",
    "missing clan/supply/money stock of a colony-kit delivery (20/20/60)",
)
_SPEC_HAPPINESS = _spec(
    "tax_happiness_margin", "points", "rst",
    "lowest happiness margin above the tax cutoff (30) on a populated own planet",
)
_SPEC_DP_WASTE = _spec(
    "dp_breakpoint_waste", "posts", "rst",
    "defence posts beyond the last PHost combat breakpoint",
)
_SPEC_MINEFIELD = _spec(
    "minefield_coverage_pct", "%", "rst",
    "share of key planets covered by own minefields (needs minefield data)",
)
_SPEC_TERRAFORM = _spec(
    "terraform_climate_avg", "degrees", "rst",
    "mean climate deviation of own planets from the ideal temperature",
)
_SPEC_REFIT = _spec(
    "ship_limit_refit_queue", "ships", "rst+decisions",
    "ships waiting for Super Refit (base dock work or an explicit refit record)",
)
_SPEC_FUEL_MARGIN = _spec(
    "fuel_margin_violations", "missions", "decisions+rst",
    "moving missions whose on_board+load is below the planned fuel requirement",
)
_SPEC_LOKI = _spec(
    "loki_escort_pct", "%", "rst",
    "share of key planets with a Loki escort (needs planet coordinates)",
)
_SPEC_BASE_IDLE = _spec(
    "base_idle_turns", "turns", "rst+decisions",
    "longest run of turns without construction at one base",
)
_SPEC_FACTORIES = _spec(
    "planet_factories_avg", "factories", "rst",
    "mean factories per own planet in the last RST",
)

#: Colony-kit recipe from the playbook action ``mission.deliver.colony_kit``.
COLONY_KIT_CLANS = 20
COLONY_KIT_SUPPLIES = 20
COLONY_KIT_MONEY = 60

#: PHost happiness thresholds (formulas.html "Happiness"): below 30 no taxes
#: are collected, at 70 colonists are "calm" and the population grows.
HAPPINESS_TAX_CUTOFF = 30
HAPPINESS_GROWTH = 70

#: PHost target temperature for a race's happiness (50; Crystals may prefer
#: 100 when CrystalsPreferDeserts is on, a match setting not in the archive).
IDEAL_TEMPERATURE = 50

#: Standard shiplist hull with the AntiCloak (Loki) device and its radius.
LOKI_HULL = 7
LOKI_RADIUS_LY = 10

#: PHost combat caps used for the defence-post breakpoints.
MAX_COMBAT_BEAMS = 10
MAX_COMBAT_TUBES = 20

#: A hold with fuel on board is justified when the reason names a concrete
#: blocker, an in-place job or a next step.  Used for the old log and as a
#: complement to ``deadline_turn``/``status=blocked`` in the new one.
_HOLD_JUSTIFICATION = (
    "no reachable",
    "no fuel",
    "dry:",
    "unreachable",
    "waiting for tanker",
    "tanker",
    "cooldown",
    "no contact",
    "no primary enemy",
    "banned",
    "ping-pong",
    "ban active",
    "loading",
    "load fuel",
    "refuel",
    "repair",
    "reserve for",
    "terraforming",
    "terraformer",
    "alchemy",
    "refinery",
    "handing the task",
    "hand ",
    "unload",
    "transfer",
    "waypoint already",
    "rendezvous",
    "tug",
    "engine ",
    "garrison",
    "holding orbit",
    "orbit",
    "patrol",
    "guard",
    "escort",
    "sweep",
    "scout planet",
    "return to",
    "deadline",
    "reviewed in",
    "colonist",
    "supplies",
    "cargo",
)


# ---------------------------------------------------------------------------
# Input model
# ---------------------------------------------------------------------------
@dataclass
class ProbeData:
    """Everything one probe pass reads from a match archive."""

    match: str = ""
    #: turn -> race -> parsed RST (the state *before* that turn resolves)
    rst: dict[int, dict[int, RstFile]] = field(default_factory=dict)
    #: turn -> race -> parsed TRN (the orders of that turn)
    trn: dict[int, dict[int, TrnFile]] = field(default_factory=dict)
    #: every decision record of the match, in file order
    decisions: list[dict] = field(default_factory=list)
    #: host log file name -> text
    host_logs: dict[str, str] = field(default_factory=dict)
    #: input name -> "archive" / "directory" / "missing"
    sources: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def last_turn(self) -> int | None:
        return max(self.rst) if self.rst else None

    @property
    def has_decisions(self) -> bool:
        return bool(self.decisions)

    @property
    def has_host_logs(self) -> bool:
        return bool(self.host_logs)


def _turn_number(name: str) -> int | None:
    match = _TURN_DIR_RE.match(name)
    return int(match.group(1)) if match else None


def _iter_tree_files(base: Path) -> Iterator[Path]:
    for path in sorted(base.rglob("*")):
        if path.is_file():
            yield path


def _iter_archive_members(path: Path) -> Iterator[tuple[str, bytes]]:
    with tarfile.open(path, "r:*") as archive:
        for member in archive:
            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:  # pragma: no cover - tar guarantees it
                continue
            yield member.name, handle.read()


def _read_rst(blob: bytes, label: str, data: ProbeData) -> RstFile | None:
    try:
        return parse_rst_bytes(blob, Path(label))
    except (RstError, ValueError, OSError) as exc:
        data.errors.append(f"{label}: {exc}")
        return None


def _read_trn(blob: bytes, label: str, data: ProbeData) -> TrnFile | None:
    try:
        return parse_trn_bytes(blob, Path(label))
    except (TrnError, ValueError, OSError) as exc:
        data.errors.append(f"{label}: {exc}")
        return None


def _take_turn_file(
    data: ProbeData, kind: str, turn: int, race: int, blob: bytes, label: str
) -> None:
    if kind == "rst":
        parsed = _read_rst(blob, label, data)
        if parsed is not None:
            data.rst.setdefault(turn, {})[race] = parsed
    else:
        parsed = _read_trn(blob, label, data)
        if parsed is not None:
            data.trn.setdefault(turn, {})[race] = parsed


def _load_turn_member(data: ProbeData, name: str, blob: bytes) -> None:
    parts = Path(name).parts
    # turns/tNNN/rst/playerN.rst (archives) or tNNN/rst/playerN.rst (turns dir)
    if len(parts) < 4:
        return
    kind = parts[-2].lower()
    if kind not in ("rst", "trn"):
        return
    turn = _turn_number(parts[-3])
    if turn is None:
        return
    match = _PLAYER_FILE_RE.match(parts[-1])
    if not match:
        return
    _take_turn_file(data, kind, turn, int(match.group(1)), blob, name)


def _load_log_member(data: ProbeData, name: str, blob: bytes) -> None:
    parts = Path(name).parts
    if "decisions" in parts:
        if not name.endswith(".jsonl"):
            return
        for line in blob.decode("utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                data.errors.append(f"{name}: bad JSONL line ({exc})")
                continue
            if isinstance(record, dict):
                data.decisions.append(record)
        return
    if parts and parts[0].lower() == "logs" and _HOST_LOG_RE.search(parts[-1]):
        data.host_logs[parts[-1]] = blob.decode("cp1251", errors="replace")


def load_match_inputs(match_dir: str | Path) -> ProbeData:
    """Read turns, TRNs, decisions and host logs from one match directory."""
    match_dir = Path(match_dir)
    data = ProbeData(match=match_dir.name)
    if not match_dir.is_dir():
        data.errors.append(f"not a directory: {match_dir}")
        for name in ("turns", "logs"):
            data.sources[name] = "missing"
        return data

    turns_dir = match_dir / "turns"
    turns_tar = match_dir / "turns.tar.gz"
    if turns_dir.is_dir():
        data.sources["turns"] = "directory"
        for path in _iter_tree_files(turns_dir):
            _load_turn_member(
                data, f"turns/{path.relative_to(turns_dir).as_posix()}", path.read_bytes()
            )
    elif turns_tar.is_file():
        data.sources["turns"] = "archive"
        for name, blob in _iter_archive_members(turns_tar):
            _load_turn_member(data, name, blob)
    else:
        data.sources["turns"] = "missing"

    logs_dir = match_dir / "logs"
    logs_tar = match_dir / "logs.tar.gz"
    if logs_dir.is_dir():
        data.sources["logs"] = "directory"
        decisions_dir = match_dir / "decisions"
        for path in _iter_tree_files(logs_dir):
            _load_log_member(
                data, f"logs/{path.relative_to(logs_dir).as_posix()}", path.read_bytes()
            )
        if decisions_dir.is_dir():
            for path in _iter_tree_files(decisions_dir):
                _load_log_member(
                    data,
                    f"decisions/{path.relative_to(decisions_dir).as_posix()}",
                    path.read_bytes(),
                )
    elif logs_tar.is_file():
        data.sources["logs"] = "archive"
        for name, blob in _iter_archive_members(logs_tar):
            _load_log_member(data, name, blob)
    else:
        data.sources["logs"] = "missing"
    return data


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------
def _pct(part: int, total: int) -> float | None:
    return round(100.0 * part / total, 1) if total else None


def streak_runs(flags: dict[int, bool]) -> list[tuple[int, int, int]]:
    """Consecutive True runs of {turn: flag} as (first, last, length).

    Only consecutive turn numbers extend a run; a ship that disappears for
    a turn (destroyed, or missing from a broken RST) starts a new run.
    """
    runs: list[tuple[int, int, int]] = []
    for turn in sorted(flags):
        if not flags[turn]:
            continue
        if runs and runs[-1][1] == turn - 1:
            first, _last, length = runs[-1]
            runs[-1] = (first, turn, length + 1)
        else:
            runs.append((turn, turn, 1))
    return runs


def _longest_run(flags: dict[int, bool]) -> tuple[int, int | None, int | None]:
    """(length, first turn, last turn) of the longest True run."""
    runs = streak_runs(flags)
    if not runs:
        return 0, None, None
    first, last, length = max(runs, key=lambda run: (run[2], -run[0]))
    return length, first, last


@dataclass(frozen=True)
class ShipState:
    """One ship in one turn (the fields the probes need)."""

    turn: int
    race: int
    ship_id: int
    fuel: int
    speed: int
    mission: int
    x: int
    y: int


def _ship_state(turn: int, race: int, ship: Ship) -> ShipState:
    return ShipState(
        turn=turn,
        race=race,
        ship_id=ship.ID,
        fuel=int(ship.eleN),
        speed=int(ship.warp),
        mission=int(ship.mission),
        x=int(ship.xShip),
        y=int(ship.yShip),
    )


def ship_histories(data: ProbeData) -> dict[tuple[int, int], dict[int, ShipState]]:
    """(race, ship id) -> turn -> state, from every saved RST."""
    histories: dict[tuple[int, int], dict[int, ShipState]] = defaultdict(dict)
    for turn in sorted(data.rst):
        for race in sorted(data.rst[turn]):
            rst = data.rst[turn][race]
            owner = int(rst.general.player) or race
            for ship in rst.ships:
                histories[(owner, ship.ID)][turn] = _ship_state(turn, owner, ship)
    return dict(histories)


def _final_ships(data: ProbeData) -> list[tuple[int, Ship]]:
    """(race, ship) of every race in the last saved RST."""
    turn = data.last_turn
    if turn is None:
        return []
    ships: list[tuple[int, Ship]] = []
    for race in sorted(data.rst[turn]):
        rst = data.rst[turn][race]
        owner = int(rst.general.player) or race
        ships.extend((owner, ship) for ship in rst.ships)
    return ships


def _missing(spec: ProbeSpec, reason: str) -> ProbeResult:
    return ProbeResult(spec.probe, None, spec.unit, "missing", {"reason": reason})


def _decision_rows(data: ProbeData) -> Iterator[tuple[int, int, int, int, dict]]:
    """(turn, race, actor kind, actor id, record) for every decision."""
    for record in data.decisions:
        actor = record.get("actor") or {}
        if not isinstance(actor, dict):
            actor = {}
        try:
            turn = int(record.get("turn") or 0)
        except (TypeError, ValueError):
            turn = 0
        try:
            race = int(record.get("race") or 0)
        except (TypeError, ValueError):
            race = 0
        actor_id = actor.get("id")
        if isinstance(actor_id, bool) or not isinstance(actor_id, int):
            actor_id = 0
        yield turn, race, str(actor.get("kind") or ""), actor_id, record


def _reason(record: dict) -> str:
    return " ".join(str(record.get("reason") or "").split())


def _reason_template(record: dict) -> str:
    """Reason with numbers collapsed, for phrase matching."""
    return re.sub(r"\d+", "N", _reason(record))


# ---------------------------------------------------------------------------
# Task-lifecycle helpers (Decision.task)
# ---------------------------------------------------------------------------
def _task(record: dict) -> dict:
    """The structured task record of one decision, or ``{}``."""
    task = record.get("task")
    return task if isinstance(task, dict) else {}


def _int_value(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _task_text(record: dict, key: str) -> str:
    value = _task(record).get(key)
    return value if isinstance(value, str) else ""


def _task_number(record: dict, key: str) -> int | None:
    return _int_value(_task(record).get(key))


def _command(record: dict) -> dict:
    command = record.get("command")
    return command if isinstance(command, dict) else {}


def _record_speed(record: dict) -> int | None:
    """Speed from the ``speed`` command or from a ``warp N`` summary."""
    command = _command(record)
    if command.get("name") == "speed":
        value = _int_value(command.get("value"))
        if value is not None:
            return value
    match = re.search(
        r"\bwarp\s+(\d+)", str(record.get("summary") or ""), re.IGNORECASE
    )
    return int(match.group(1)) if match else None


def _record_holds(record: dict) -> bool:
    speed = _record_speed(record)
    if speed is not None:
        return speed == 0
    summary = str(record.get("summary") or "").lower()
    return "hold position" in summary or "warp 0" in summary


def _ship_decisions(data: ProbeData) -> Iterator[tuple[int, int, int, dict]]:
    for turn, race, kind, actor_id, record in _decision_rows(data):
        if kind == "ship":
            yield turn, race, actor_id, record


def _ship_groups(
    rows: Iterable[tuple[int, int, int, dict]],
) -> dict[tuple[int, int, int], list[dict]]:
    """(turn, race, ship) -> its decision records, in first-seen order."""
    groups: dict[tuple[int, int, int], list[dict]] = {}
    for turn, race, ship_id, record in rows:
        groups.setdefault((turn, race, ship_id), []).append(record)
    return groups


def _point_value(value) -> tuple[int, int] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        return int(value[0]), int(value[1])
    except (TypeError, ValueError):
        return None


def _task_point(record: dict) -> tuple[int, int] | None:
    task = _task(record)
    for key in ("waypoint", "position", "last_position"):
        point = _point_value(task.get(key))
        if point is not None:
            return point
    return None


def _task_seq(task_id: str) -> int | None:
    """Ledger sequence number at the end of ``T9-411-0118``."""
    match = re.search(r"(\d+)$", task_id)
    return int(match.group(1)) if match else None


def _task_ship(task_id: str) -> int | None:
    """Ship id in the middle of ``T9-411-0118`` (None for another format)."""
    parts = task_id.split("-")
    if len(parts) < 3:
        return None
    return _int_value(parts[-2])


def _summary_violation_total(data: ProbeData, name: str) -> int | None:
    """Sum of one turn-summary ``task.violations`` counter, or None.

    The turn-summary aggregate is written per turn and race; summing gives the
    match total.  It is a fallback only -- a per-ship record is more precise.
    """
    total = 0
    seen = False
    for record in data.decisions:
        task = record.get("task")
        if not isinstance(task, dict):
            continue
        violations = task.get("violations")
        if not isinstance(violations, dict):
            continue
        seen = True
        value = violations.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += int(value)
    return total if seen else None


#: Task states/events that end a segment; a new task id after one is a new
#: segment, not a reuse.  ``pair_split``/``pair_cancelled`` close both halves.
_TERMINAL_TASK_STATES = frozenset(
    {
        "released",
        "expired",
        "written_off",
        "completed",
        "recycled",
        "pair_split",
        "pair_cancelled",
    }
)


def _rst_ship_entries(
    data: ProbeData, turn: int, race: int, ship_id: int
) -> Iterator:
    """Ships with *ship_id* in the RST of that turn, preferred race first."""
    races = data.rst.get(turn)
    if not races:
        return
    preferred = races.get(race)
    ordered = ([preferred] if preferred is not None else []) + [
        rst for number, rst in sorted(races.items()) if number != race
    ]
    for rst in ordered:
        for ship in rst.ships:
            if ship.ID == ship_id:
                yield ship


def _rst_fuel(data: ProbeData, turn: int, race: int, ship_id: int) -> int | None:
    """Fuel of one ship in the RST of that turn, whatever player file holds it."""
    for ship in _rst_ship_entries(data, turn, race, ship_id):
        return int(ship.eleN)
    return None


def _rst_speed(data: ProbeData, turn: int, race: int, ship_id: int) -> int | None:
    for ship in _rst_ship_entries(data, turn, race, ship_id):
        return int(ship.warp)
    return None


def _group_speeds(records: list[dict]) -> list[int]:
    return [
        speed for speed in (_record_speed(record) for record in records)
        if speed is not None
    ]


def _group_missions(records: list[dict]) -> set[int]:
    missions = set()
    for record in records:
        value = _task_number(record, "mission")
        if value is not None:
            missions.add(value)
        command = _command(record)
        if command.get("name") == "mission":
            value = _int_value(command.get("value"))
            if value is not None:
                missions.add(value)
    return missions


def _group_command_names(records: list[dict]) -> set[str]:
    return {
        str(command.get("name"))
        for command in (_command(record) for record in records)
        if command.get("name")
    }


def _group_has_waypoint(records: list[dict]) -> bool:
    """True when the group still carries a waypoint.

    ``waypoint`` commands store a planet id in ``value`` (0 for a plain
    coordinate), so the summary coordinates are the reliable signal.
    """
    for record in records:
        task = _task(record)
        # The extended task record always carries ``waypoint``: None means the
        # ledger cleared it, so a stale waypoint command must not override it.
        if "waypoint" in task:
            return _point_value(task.get("waypoint")) is not None
        for key in ("position", "last_position"):
            if _point_value(task.get(key)) is not None:
                return True
        command = _command(record)
        if command.get("name") != "waypoint":
            continue
        value = _int_value(command.get("value"))
        if value:
            return True
        if re.search(
            r"waypoint\s*\(\s*-?\d+", str(record.get("summary") or ""), re.IGNORECASE
        ):
            return True
    return False


def _fuel_deltas(data: ProbeData) -> dict[tuple[int, int], list[int]]:
    """(turn, ship) -> 0x0B value minus that ship's same-turn RST fuel."""
    if not data.trn or not data.rst:
        return {}
    fuel = _fuel_by_turn_ship(data)
    deltas: dict[tuple[int, int], list[int]] = defaultdict(list)
    for turn, races in data.trn.items():
        for trn in races.values():
            for command in trn.commands:
                if command.code != 0x0B or not command.params:
                    continue
                before = fuel.get((turn, command.target_id))
                if before is not None:
                    deltas[(turn, command.target_id)].append(
                        int(command.params[0]) - before
                    )
    return dict(deltas)


def _fuel_givers(data: ProbeData) -> set[tuple[int, int]]:
    """(turn, ship) where a 0x0B order lowered that ship's RST fuel value."""
    return {
        key for key, values in _fuel_deltas(data).items() if any(v < 0 for v in values)
    }


def _fuel_order_turns(data: ProbeData) -> dict[int, set[int]]:
    """ship id -> turns with any 0x0B order (the later-delivery check)."""
    turns: dict[int, set[int]] = defaultdict(set)
    for turn, races in data.trn.items():
        for trn in races.values():
            for command in trn.commands:
                if command.code == 0x0B:
                    turns[command.target_id].add(turn)
    return turns


def _pair_sides(pair_id: str) -> set[int]:
    """Ship ids named by ``P{a}-{b}`` / ``P0-{a}-{b}`` (0 is not a ship).

    A one-number id is not a production pair id and names no sides, so a
    short test id like ``P3`` cannot be mistaken for ship 3.
    """
    numbers: list[int] = []
    for index, part in enumerate(pair_id.split("-")):
        if index == 0 and part[:1] in ("P", "p"):
            part = part[1:]
        value = _int_value(part)
        if value:
            numbers.append(value)
    return set(numbers) if len(numbers) >= 2 else set()


def _hold_fuel(
    data: ProbeData, turn: int, race: int, ship_id: int, record: dict
) -> tuple[int | None, str]:
    """(fuel, source) for a hold: task fuel budget first, then the RST."""
    budget = _task(record).get("fuel_budget")
    if isinstance(budget, dict):
        value = _int_value(budget.get("on_board"))
        if value is not None:
            return value, "task"
    value = _rst_fuel(data, turn, race, ship_id)
    return (value, "rst") if value is not None else (None, "missing")


# ---------------------------------------------------------------------------
# RST probes
# ---------------------------------------------------------------------------
def probe_dry_fleet_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_DRY_FLEET
    ships = _final_ships(data)
    if not ships:
        return _missing(spec, "no final RST")
    dry = sum(1 for _race, ship in ships if ship.eleN <= 0)
    return ProbeResult(
        spec.probe,
        _pct(dry, len(ships)),
        spec.unit,
        spec.source,
        {"turn": data.last_turn, "dry": dry, "ships": len(ships)},
    )


def probe_max_dry_streak(data: ProbeData) -> ProbeResult:
    spec = _SPEC_MAX_DRY
    histories = ship_histories(data)
    if not histories:
        return _missing(spec, "no RST history")
    best = (0, None, None, None)
    for (race, ship_id), series in histories.items():
        length, first, last = _longest_run(
            {turn: state.fuel <= 0 for turn, state in series.items()}
        )
        if length > best[0]:
            best = (length, race, ship_id, (first, last))
    length, race, ship_id, span = best
    return ProbeResult(
        spec.probe,
        length,
        spec.unit,
        spec.source,
        {
            "race": race,
            "ship": ship_id,
            "first_turn": span[0] if span else None,
            "last_turn": span[1] if span else None,
        },
    )


def probe_deep_parked_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_DEEP_PARKED
    histories = ship_histories(data)
    if not histories:
        return _missing(spec, "no RST history")
    deepest: list[dict] = []
    for (race, ship_id), series in histories.items():
        length, first, last = _longest_run(
            {turn: state.speed <= 0 for turn, state in series.items()}
        )
        if length >= DEEP_PARK_TURNS:
            deepest.append(
                {
                    "race": race,
                    "ship": ship_id,
                    "streak": length,
                    "first_turn": first,
                    "last_turn": last,
                }
            )
    deepest.sort(key=lambda item: (-item["streak"], item["race"], item["ship"]))
    return ProbeResult(
        spec.probe,
        len(deepest),
        spec.unit,
        spec.source,
        {
            "threshold": DEEP_PARK_TURNS,
            "ships": len(histories),
            "max": deepest[0]["streak"] if deepest else 0,
            "top": deepest[:10],
        },
    )


def probe_max_park_streak(data: ProbeData) -> ProbeResult:
    spec = _SPEC_MAX_PARK
    histories = ship_histories(data)
    if not histories:
        return _missing(spec, "no RST history")
    best = (0, None, None, None)
    for (race, ship_id), series in histories.items():
        length, first, last = _longest_run(
            {turn: state.speed <= 0 for turn, state in series.items()}
        )
        if length > best[0]:
            best = (length, race, ship_id, (first, last))
    length, race, ship_id, span = best
    return ProbeResult(
        spec.probe,
        length,
        spec.unit,
        spec.source,
        {
            "race": race,
            "ship": ship_id,
            "first_turn": span[0] if span else None,
            "last_turn": span[1] if span else None,
        },
    )


def probe_zero_speed_with_fuel_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_ZERO_WITH_FUEL
    histories = ship_histories(data)
    if not histories:
        return _missing(spec, "no RST history")
    fuelled = 0
    zero = 0
    for series in histories.values():
        for state in series.values():
            if state.fuel >= 1:
                fuelled += 1
                if state.speed == 0:
                    zero += 1
    return ProbeResult(
        spec.probe,
        _pct(zero, fuelled),
        spec.unit,
        spec.source,
        {"zero_speed": zero, "fuelled_records": fuelled},
    )


def probe_credit_concentration(data: ProbeData) -> ProbeResult:
    spec = _SPEC_CREDIT_CONCENTRATION
    turn = data.last_turn
    if turn is None:
        return _missing(spec, "no final RST")
    per_race: dict[int, int] = defaultdict(int)
    for race in sorted(data.rst[turn]):
        rst = data.rst[turn][race]
        owner = int(rst.general.player) or race
        per_race[owner] += sum(int(planet.credits) for planet in rst.planets)
        per_race[owner] += sum(int(ship.cash) for ship in rst.ships)
    total = sum(per_race.values())
    if not total:
        return _missing(spec, "no credits in the final RST")
    top_race, top = max(per_race.items(), key=lambda item: item[1])
    details: dict = {
        "turn": turn,
        "top_race": top_race,
        "credits": {str(race): value for race, value in sorted(per_race.items())},
        "total": total,
    }
    summary = _last_turn_summary_credits(data)
    if summary:
        details["turn_summary_credits"] = {
            str(race): value for race, value in sorted(summary.items())
        }
        summary_total = sum(summary.values())
        if summary_total:
            details["turn_summary_concentration"] = _pct(
                max(summary.values()), summary_total
            )
    return ProbeResult(spec.probe, _pct(top, total), spec.unit, spec.source, details)


def _last_turn_summary_credits(data: ProbeData) -> dict[int, int]:
    """Credits of the last turn-summary record per race (cross-check only)."""
    newest: dict[int, tuple[int, int]] = {}
    for turn, race, _kind, _actor, record in _decision_rows(data):
        if record.get("kind") != "turn-summary":
            continue
        inputs = record.get("inputs") or {}
        credits = inputs.get("credits")
        if not isinstance(credits, (int, float)):
            continue
        if race not in newest or turn >= newest[race][0]:
            newest[race] = (turn, int(credits))
    if not newest:
        return {}
    last = max(turn for turn, _credits in newest.values())
    return {race: credits for race, (turn, credits) in newest.items() if turn == last}


def probe_combat_ship_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_COMBAT_SHIPS
    turn = data.last_turn
    if turn is None or not data.rst[turn]:
        return _missing(spec, "no final RST")
    from bots.arena.score import scores_from_rst

    race = min(data.rst[turn])
    try:
        scores = scores_from_rst(data.rst[turn][race])
    except (ValueError, TypeError) as exc:
        return _missing(spec, f"cannot read scores: {exc}")
    per_race = {item.race: item.combat_ships for item in scores}
    return ProbeResult(
        spec.probe,
        sum(per_race.values()),
        spec.unit,
        spec.source,
        {"turn": turn, "per_race": {str(k): v for k, v in sorted(per_race.items())}},
    )


def probe_useful_mission_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_USEFUL_MISSION
    ships = _final_ships(data)
    if not ships:
        return _missing(spec, "no final RST")
    missions = Counter(int(ship.mission) for _race, ship in ships)
    useful = sum(
        1
        for _race, ship in ships
        if ship.warp > 0 or int(ship.mission) in USEFUL_MISSIONS
    )
    return ProbeResult(
        spec.probe,
        _pct(useful, len(ships)),
        spec.unit,
        spec.source,
        {
            "useful": useful,
            "ships": len(ships),
            "productive_missions": sorted(USEFUL_MISSIONS),
            "mission_histogram": {str(k): v for k, v in sorted(missions.items())},
        },
    )


# ---------------------------------------------------------------------------
# TRN probes
# ---------------------------------------------------------------------------
def _fuel_by_turn_ship(data: ProbeData) -> dict[tuple[int, int], int]:
    fuel: dict[tuple[int, int], int] = {}
    for turn, races in data.rst.items():
        for rst in races.values():
            for ship in rst.ships:
                fuel[(turn, ship.ID)] = int(ship.eleN)
    return fuel


def probe_fuel_delivered_kt(data: ProbeData) -> ProbeResult:
    spec = _SPEC_FUEL_DELIVERED
    orders = [
        command
        for turn in data.trn.values()
        for trn in turn.values()
        for command in trn.commands
        if command.code == 0x0B
    ]
    if not orders:
        return _missing(spec, "no 0x0B orders in the saved TRNs")
    fuel = _fuel_by_turn_ship(data)
    if not fuel:
        return _missing(spec, "no RST to compare the 0x0B values with")
    given = received = unresolved = 0
    per_race: dict[int, int] = defaultdict(int)
    for turn in sorted(data.trn):
        for race in sorted(data.trn[turn]):
            trn = data.trn[turn][race]
            for command in trn.commands:
                if command.code != 0x0B or not command.params:
                    continue
                before = fuel.get((turn, command.target_id))
                if before is None:
                    unresolved += 1
                    continue
                delta = int(command.params[0]) - before
                if delta < 0:
                    given -= delta
                    per_race[race] -= delta
                else:
                    received += delta
    return ProbeResult(
        spec.probe,
        given,
        spec.unit,
        spec.source,
        {
            "orders": len(orders),
            "given_kt": given,
            "received_or_loaded_kt": received,
            "unresolved": unresolved,
            "per_race_given": {str(k): v for k, v in sorted(per_race.items())},
            "note": (
                "0x0B stores an absolute fuel value; only the negative change "
                "against the same-turn RST is counted as handed-away fuel. "
                "Planet loads and movement are excluded from the value."
            ),
        },
    )


# ---------------------------------------------------------------------------
# Decision probes
# ---------------------------------------------------------------------------
def _matching_decisions(
    data: ProbeData, predicate: Callable[[dict], bool]
) -> list[tuple[int, int, int, int, dict]]:
    return [row for row in _decision_rows(data) if predicate(row[4])]


def probe_tanker_wait_max(data: ProbeData) -> ProbeResult:
    spec = _SPEC_TANKER_WAIT
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    waits: dict[tuple[int, int], set[int]] = defaultdict(set)
    records = 0
    for turn, race, kind, actor_id, record in _matching_decisions(
        data, lambda item: "waiting for tanker" in _reason_template(item)
    ):
        if kind != "ship" or turn <= 0:
            continue
        records += 1
        waits[(race, actor_id)].add(turn)
    if not waits:
        return ProbeResult(spec.probe, 0, spec.unit, spec.source, {"records": 0})
    best = (0, None, None, None)
    for (race, ship_id), turns in waits.items():
        span = range(min(turns), max(turns) + 1)
        length, first, last = _longest_run({turn: turn in turns for turn in span})
        if length > best[0]:
            best = (length, race, ship_id, (first, last))
    length, race, ship_id, span = best
    return ProbeResult(
        spec.probe,
        length,
        spec.unit,
        spec.source,
        {
            "records": records,
            "ships": len(waits),
            "race": race,
            "ship": ship_id,
            "first_turn": span[0] if span else None,
            "last_turn": span[1] if span else None,
        },
    )


def probe_write_off_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_WRITE_OFF
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    records = 0
    ships: set[tuple[int, int]] = set()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        reason = _reason_template(record).lower()
        if "write the wait off" not in reason and "write-off" not in reason and "written off" not in reason:
            continue
        records += 1
        if kind == "ship":
            ships.add((race, actor_id))
    return ProbeResult(
        spec.probe,
        records,
        spec.unit,
        spec.source,
        {"ships": len(ships)},
    )


def probe_handoff_to_hold_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_HANDOFF_HOLD
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    events: set[tuple[int, int, int]] = set()
    for turn, race, kind, actor_id, record in _decision_rows(data):
        if kind != "ship" or turn <= 0:
            continue
        if "handing the task to the defender" in _reason_template(record):
            events.add((turn, race, actor_id))
    if not events:
        return ProbeResult(spec.probe, 0, spec.unit, spec.source, {"events": 0})
    histories = ship_histories(data)
    if not histories:
        return _missing(spec, "handoff events but no RST to check the hold")
    checked = held = 0
    five_of_ten = 0
    for turn, race, ship_id in sorted(events):
        series = histories.get((race, ship_id), {})
        next_state = series.get(turn + 1)
        if next_state is not None:
            checked += 1
            if next_state.speed == 0:
                held += 1
        window = [series.get(turn + offset) for offset in range(1, 11)]
        if sum(1 for state in window if state is not None and state.speed == 0) >= 5:
            five_of_ten += 1
    return ProbeResult(
        spec.probe,
        _pct(held, checked),
        spec.unit,
        spec.source,
        {
            "events": len(events),
            "checked": checked,
            "held_next_turn": held,
            "five_of_ten_pct": _pct(five_of_ten, len(events)),
        },
    )


def probe_role_mismatch_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_ROLE_MISMATCH
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    comparable = mismatched = 0
    pairs: Counter = Counter()
    for _turn, _race, _kind, _actor, record in _decision_rows(data):
        inputs = record.get("inputs") or {}
        assigned = inputs.get("assigned_role")
        if not isinstance(assigned, str) or not assigned:
            continue
        match = _TASK_ROLE_RE.match(str(record.get("summary") or "").lower())
        task_role = match.group(1).strip() if match else ""
        if task_role not in ALLOCATOR_ROLES:
            continue
        comparable += 1
        if task_role != assigned:
            mismatched += 1
            pairs[(assigned, task_role)] += 1
    return ProbeResult(
        spec.probe,
        _pct(mismatched, comparable),
        spec.unit,
        spec.source,
        {
            "comparable": comparable,
            "mismatched": mismatched,
            "top_pairs": [
                {"assigned": assigned, "task": task, "count": count}
                for (assigned, task), count in pairs.most_common(10)
            ],
            "note": (
                "compares the allocator role (inputs.assigned_role) with the "
                "task name in the summary, only when both use the allocator "
                "vocabulary; divergence is not a defect by itself"
            ),
        },
    )


def probe_support_hull_idle_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_SUPPORT_IDLE
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    records = 0
    ships: set[tuple[int, int]] = set()
    kinds: Counter = Counter()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        reason = _reason_template(record).lower()
        if "reserve for" not in reason:
            continue
        hull_kind = next(
            (name for name in ("alchemy", "refinery", "terraformer") if name in reason),
            None,
        )
        if hull_kind is None:
            continue
        records += 1
        kinds[hull_kind] += 1
        if kind == "ship":
            ships.add((race, actor_id))
    return ProbeResult(
        spec.probe,
        records,
        spec.unit,
        spec.source,
        {"ships": len(ships), "kinds": dict(sorted(kinds.items()))},
    )


def probe_hiss_zero_yield_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_HISS_ZERO
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    records = 0
    ships: set[tuple[int, int]] = set()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        reason = _reason(record)
        if "hiss" not in reason.lower():
            continue
        if not re.search(r"\+\s*0\s+credits", reason, re.IGNORECASE):
            continue
        records += 1
        if kind == "ship":
            ships.add((race, actor_id))
    return ProbeResult(
        spec.probe,
        records,
        spec.unit,
        spec.source,
        {"ships": len(ships)},
    )


def probe_first_wave_empty_cargo_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_FIRST_WAVE
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    carry_zero = 0
    left_zero = 0
    for _turn, _race, _kind, _actor, record in _decision_rows(data):
        reason = _reason(record).lower()
        if "carry 0 colonists" in reason:
            carry_zero += 1
        if "0 colonists left" in reason:
            left_zero += 1
    return ProbeResult(
        spec.probe,
        carry_zero + left_zero,
        spec.unit,
        spec.source,
        {"carry_zero": carry_zero, "left_zero": left_zero},
    )


def probe_weak_heuristic_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_WEAK_HEURISTIC
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    order_conflict = 0
    paid_hold = 0
    for _turn, _race, _kind, _actor, record in _decision_rows(data):
        reason = _reason_template(record).lower()
        if "mines come after factories" in reason:
            order_conflict += 1
        alternatives = record.get("alternatives") or []
        if "hold" in reason and any(
            isinstance(alternative, dict)
            and "can pay" in str(alternative.get("why_not") or "").lower()
            for alternative in alternatives
        ):
            paid_hold += 1
    return ProbeResult(
        spec.probe,
        order_conflict + paid_hold,
        spec.unit,
        spec.source,
        {"mines_after_factories": order_conflict, "hold_with_paid_option": paid_hold},
    )


def probe_base_defence_100_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_BASE_DEFENCE
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    records = 0
    bases: set[tuple[int, int]] = set()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        command = record.get("command") or {}
        if command.get("name") != "base_defense" or command.get("value") != 100:
            continue
        records += 1
        if kind == "base":
            bases.add((race, actor_id))
    return ProbeResult(
        spec.probe, records, spec.unit, spec.source, {"bases": len(bases)}
    )


def probe_idle_hold_no_reason_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_IDLE_HOLD
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    records = 0
    ships: set[tuple[int, int]] = set()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        if "no profitable move this turn" not in _reason_template(record).lower():
            continue
        records += 1
        if kind == "ship":
            ships.add((race, actor_id))
    return ProbeResult(
        spec.probe, records, spec.unit, spec.source, {"ships": len(ships)}
    )


def probe_role_cooldown_hold_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_ROLE_COOLDOWN
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    records = 0
    ships: set[tuple[int, int]] = set()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        if "role cooldown" not in _reason_template(record).lower():
            continue
        records += 1
        if kind == "ship":
            ships.add((race, actor_id))
    return ProbeResult(
        spec.probe, records, spec.unit, spec.source, {"ships": len(ships)}
    )


# ---------------------------------------------------------------------------
# Task-lifecycle probes (Decision.task with a legacy fallback)
# ---------------------------------------------------------------------------
def probe_intent_owner_churn_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_INTENT_CHURN
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    owners: dict[tuple[int, int], set[str]] = defaultdict(set)
    for _turn, race, ship_id, record in _ship_decisions(data):
        owner = _task_text(record, "owner").strip().lower()
        if owner:
            owners[(race, ship_id)].add(owner)
    fallback = 0
    if not owners:
        for _turn, race, ship_id, record in _ship_decisions(data):
            match = _TASK_ROLE_RE.match(str(record.get("summary") or "").lower())
            if match:
                owners[(race, ship_id)].add(match.group(1).strip())
                fallback += 1
    if not owners:
        return _missing(spec, "no task owner and no summary task role")
    churned = sum(1 for values in owners.values() if len(values) >= 3)
    details = {
        "ships": len(owners),
        "owners_3plus": churned,
        "max_owners": max(len(values) for values in owners.values()),
        "fallback_records": fallback,
    }
    if fallback:
        details["fallback"] = "summary task role (old log without Decision.task)"
    return ProbeResult(
        spec.probe, _pct(churned, len(owners)), spec.unit, spec.source, details
    )


def _tanker_group(
    records: list[dict], turn: int, ship_id: int, gave: set[tuple[int, int]]
) -> bool:
    """True when this ship-turn is the tanker/tug side of a pair.

    A recipient that merely waits for a tanker is *not* a tanker, and an
    ``owner="tanker"`` label alone is not enough either: the ship must be a
    pair half (giver/tug), carry a fuel/tow field, or really hand fuel over
    with a 0x0B order.
    """
    if (turn, ship_id) in gave:
        return True
    for record in records:
        task = _task(record)
        role = str(task.get("pair_role") or "").strip().lower()
        if role in ("giver", "tug"):
            return True
        if _int_value(task.get("fuel_give")) not in (None, 0):
            return True
        if _int_value(task.get("tow_id")) not in (None, 0):
            return True
    return False


def _idle_group(records: list[dict], speed: int | None) -> bool:
    """True when this ship-turn looks idle/parked, not like useful work."""
    for record in records:
        owner = _task_text(record, "owner").strip().lower()
        if owner in ("idle", "parking"):
            return True
        assigned = _task_text(record, "assigned_role").strip().lower()
        if assigned in ("idle", "parking"):
            return True
    reason = " ".join(_reason_template(record).lower() for record in records)
    if any(
        marker in reason
        for marker in (
            "idle:",
            "parked",
            "parking rotation",
            "reserve in place",
            "hold position",
            "no profitable move",
        )
    ):
        return True
    if speed is None or speed > 0 or _group_has_waypoint(records):
        return False
    missions = _group_missions(records)
    return not missions or missions <= {0, 1}


def probe_tanker_idle_overlap_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_TANKER_IDLE
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    rows = list(_ship_decisions(data))
    ships = {(race, ship_id) for _turn, race, ship_id, _record in rows}
    if any(_task(record) for _turn, _race, _ship, record in rows):
        gave = _fuel_givers(data)
        flags: dict[tuple[int, int], set[str]] = defaultdict(set)
        for (turn, race, ship_id), records in _ship_groups(rows).items():
            speeds = _group_speeds(records)
            speed = max(speeds) if speeds else _rst_speed(data, turn, race, ship_id)
            if _tanker_group(records, turn, ship_id, gave):
                flags[(race, ship_id)].add("tanker")
            elif _idle_group(records, speed):
                flags[(race, ship_id)].add("idle")
        tanker = sum(1 for values in flags.values() if "tanker" in values)
        idle = sum(1 for values in flags.values() if "idle" in values)
        if not tanker and not idle:
            return ProbeResult(
                spec.probe,
                None,
                spec.unit,
                "missing",
                {
                    "ships": len(ships),
                    "reason": "no tanker and no idle/parking evidence in the task records",
                },
            )
        overlap = sum(
            1
            for values in flags.values()
            if "tanker" in values and "idle" in values
        )
        return ProbeResult(
            spec.probe,
            _pct(overlap, len(ships)),
            spec.unit,
            spec.source,
            {
                "ships": len(ships),
                "overlap": overlap,
                "tanker_ships": tanker,
                "idle_ships": idle,
                "fuel_giver_ship_turns": len(gave),
            },
        )
    # Old log without Decision.task: an explicitly marked reason proxy.
    flags = defaultdict(set)
    for _turn, race, ship_id, record in rows:
        flags[(race, ship_id)]
        reason = _reason_template(record).lower()
        if reason.startswith("tanker") or "tanker #" in reason:
            if "waiting for tanker" not in reason:
                flags[(race, ship_id)].add("tanker")
        if (
            reason.startswith("idle:")
            or "parked" in reason
            or "parking rotation" in reason
            or "hold position" in reason
        ):
            flags[(race, ship_id)].add("idle")
    if not flags:
        return _missing(spec, "no ship records and no tanker/idle reason")
    overlap = sum(
        1 for values in flags.values() if "tanker" in values and "idle" in values
    )
    return ProbeResult(
        spec.probe,
        _pct(overlap, len(flags)),
        spec.unit,
        spec.source,
        {
            "ships": len(flags),
            "overlap": overlap,
            "fallback": (
                "reason keywords only (old log without Decision.task); "
                "'waiting for tanker' is a recipient, not a tanker"
            ),
        },
    )


def probe_hold_with_fuel_unjustified_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_HOLD_FUEL
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    holds = fuelled = unjustified = 0
    with_task = with_deadline = 0
    fuel_sources: Counter = Counter()
    for (turn, race, ship_id), records in _ship_groups(
        _ship_decisions(data)
    ).items():
        hold = next((record for record in records if _record_holds(record)), None)
        if hold is None:
            continue
        holds += 1
        # A ship that stands still on a productive mission (sweep, mine,
        # colonize, beam fuel, ...) is not a wasted hold.
        missions = [
            _int_value(_command(record).get("value"))
            for record in records
            if _command(record).get("name") == "mission"
        ]
        if any(mission in USEFUL_MISSIONS for mission in missions if mission is not None):
            continue
        fuel, source = _hold_fuel(data, turn, race, ship_id, hold)
        if fuel is None or fuel < 1:
            continue
        fuelled += 1
        fuel_sources[source] += 1
        if _task(hold):
            with_task += 1
        deadline = max(
            (_task_number(record, "deadline_turn") or 0 for record in records),
            default=0,
        )
        if deadline > 0:
            with_deadline += 1
            continue
        event = _task_text(hold, "event")
        if event == "hold_unjustified":
            # The ledger already said this hold has no justification; a
            # reassuring reason text must not override that.
            unjustified += 1
            continue
        if event == "blocked" or _task_text(hold, "status") == "blocked":
            # A blocked intent is not an unexplained hold; its missing
            # deadline is measured by blocked_without_deadline_count.
            continue
        reason = _reason_template(hold).lower()
        if any(marker in reason for marker in _HOLD_JUSTIFICATION):
            continue
        unjustified += 1
    if not holds:
        return _missing(spec, "no hold records")
    details = {
        "holds": holds,
        "fuelled_holds": fuelled,
        "unjustified": unjustified,
        "with_task": with_task,
        "with_deadline": with_deadline,
        "fuel_sources": dict(sorted(fuel_sources.items())),
    }
    return ProbeResult(
        spec.probe, _pct(unjustified, fuelled), spec.unit, spec.source, details
    )


def _group_is_hold(
    data: ProbeData,
    key: tuple[int, int, int],
    records: list[dict],
) -> bool:
    """speed=0 *and* no waypoint *and* no useful in-place job.

    Standing still while loading, handing fuel over, unloading or running a
    productive mission is not a hold.
    """
    turn, race, ship_id = key
    speeds = _group_speeds(records)
    if not speeds:
        speed = _rst_speed(data, turn, race, ship_id)
        speeds = [speed] if speed is not None else []
    if not speeds or max(speeds) > 0:
        return False
    if _group_missions(records) & USEFUL_MISSIONS:
        return False
    if _group_command_names(records) & {
        "0x0B",
        "0x0F",
        "0x10",
        "unload",
        "load",
        "intercept",
    }:
        return False
    reason = " ".join(_reason_template(record).lower() for record in records)
    if any(
        marker in reason
        for marker in ("load", "unload", "hand ", "transfer", "beam", "rendezvous")
    ):
        return False
    return not _group_has_waypoint(records)


def probe_preempt_to_hold_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_PREEMPT_HOLD
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    groups = _ship_groups(_ship_decisions(data))
    preempted = {
        key: records
        for key, records in groups.items()
        if any(
            _task_text(record, "event") == "preempted"
            or _task_text(record, "status") == "preempted"
            for record in records
        )
    }
    fallback = False
    if not preempted:
        preempted = {
            key: records
            for key, records in groups.items()
            if any(
                "handing the task" in _reason_template(record) for record in records
            )
        }
        fallback = bool(preempted)
    if not preempted:
        return _missing(spec, "no preemption records")
    held = sum(
        1 for key, records in preempted.items() if _group_is_hold(data, key, records)
    )
    details = {
        "events": len(preempted),
        "to_hold": held,
        "hold_definition": "speed=0 and no waypoint and no useful in-place job",
    }
    if fallback:
        details["fallback"] = "reason 'handing the task' (old log)"
    return ProbeResult(
        spec.probe, _pct(held, len(preempted)), spec.unit, spec.source, details
    )


def probe_rotation_same_point_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_ROTATION_POINT
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    groups = _ship_groups(_ship_decisions(data))

    def is_attempt(records: list[dict]) -> bool:
        return any(
            _task_text(record, "event") in ("rotated", "rotation_no_exit")
            or _task_text(record, "status") == "rotated"
            for record in records
        )

    attempts = {key: records for key, records in groups.items() if is_attempt(records)}
    fallback = False
    if not attempts:
        # Old log: a rotation is only visible as wording in the reason.
        attempts = {
            key: records
            for key, records in groups.items()
            if any(
                "rotate to" in _reason_template(record)
                or "parking rotation" in _reason_template(record)
                or "rotation kept the same point" in _reason_template(record)
                for record in records
            )
        }
        fallback = bool(attempts)
    if not attempts:
        return _missing(spec, "no rotation records")
    histories = ship_histories(data) if data.rst else {}
    prior: dict[tuple[int, int], tuple[int, int]] = {}
    tallies: dict[str, Counter] = {
        "all": Counter(),
        "rotated": Counter(),
        "rotation_no_exit": Counter(),
    }
    point_sources: Counter = Counter()
    for key in sorted(groups):
        turn, race, ship_id = key
        records = groups[key]
        kinds: list[str] = []
        if key in attempts:
            events = {_task_text(record, "event") for record in records}
            if "rotation_no_exit" in events:
                kinds = ["rotation_no_exit"]
            elif "rotated" in events or _task_text(records[0], "status") == "rotated":
                kinds = ["rotated"]
            if not fallback:
                for name in ["all", *kinds]:
                    tallies[name]["attempts"] += 1
        current = next(
            (point for point in (_task_point(record) for record in records) if point),
            None,
        )
        if key in attempts:
            explicit = next(
                (
                    point
                    for point in (
                        _point_value(_task(record).get("prior_waypoint"))
                        or _point_value(_task(record).get("prior_position"))
                        for record in records
                    )
                    if point
                ),
                None,
            )
            previous = explicit or prior.get((race, ship_id))
            result: bool | None = None
            source = ""
            if current is not None and previous is not None:
                result = current == previous
                source = "task"
            else:
                series = histories.get((race, ship_id), {})
                before, after = series.get(turn), series.get(turn + 1)
                if before is not None and after is not None:
                    result = (before.x, before.y) == (after.x, after.y)
                    source = "rst"
                elif "rotation_no_exit" in {
                    _task_text(record, "event") for record in records
                }:
                    # The ledger itself recorded that the rotation had no exit.
                    result = True
                    source = "event"
            if result is not None:
                point_sources[source] += 1
                for name in ["all", *kinds]:
                    tallies[name]["checked"] += 1
                    tallies[name]["same"] += int(result)
                    tallies[name][f"source:{source}"] += 1
        if current is not None:
            prior[(race, ship_id)] = current

    def block(name: str) -> dict:
        tally = tallies[name]
        return {
            "attempts": tally["attempts"],
            "checked": tally["checked"],
            "same_point": tally["same"],
            "pct": _pct(tally["same"], tally["checked"]),
            "point_sources": {
                key.split(":", 1)[1]: value
                for key, value in sorted(tally.items())
                if key.startswith("source:")
            },
        }

    if fallback:
        merged = block("all")
        details = {
            "attempts": len(attempts),
            "checked": merged["checked"],
            "same_point": merged["same_point"],
            "point_sources": merged["point_sources"],
            "fallback": (
                "reason 'rotate to'/'rotation kept the same point' + RST position; "
                "no per-kind split (old log without Decision.task)"
            ),
        }
        if not merged["checked"]:
            details["reason"] = "no comparable point for a rotation attempt"
            return ProbeResult(spec.probe, None, spec.unit, "missing", details)
        return ProbeResult(
            spec.probe, merged["pct"], spec.unit, spec.source, details
        )
    rotated = block("rotated")
    details = {
        "attempts": rotated["attempts"],
        "checked": rotated["checked"],
        "same_point": rotated["same_point"],
        "pct": rotated["pct"],
        "point_sources": rotated["point_sources"],
        # Informational only: the spec metric is the rotated share above.
        "rotation_no_exit": block("rotation_no_exit"),
        "all_attempts": {
            "attempts": len(attempts),
            "checked": tallies["all"]["checked"],
            "same_point": tallies["all"]["same"],
            "pct": _pct(tallies["all"]["same"], tallies["all"]["checked"]),
        },
    }
    if not rotated["checked"]:
        details["reason"] = "no comparable point for a rotated attempt"
        return ProbeResult(spec.probe, None, spec.unit, "missing", details)
    return ProbeResult(
        spec.probe, rotated["pct"], spec.unit, spec.source, details
    )


def probe_task_id_reuse_violations(data: ProbeData) -> ProbeResult:
    spec = _SPEC_TASK_REUSE
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    rows = [
        (turn, race, ship_id, record)
        for turn, race, ship_id, record in _ship_decisions(data)
        if _task_text(record, "task_id")
    ]
    if not rows:
        # An old log has no task identity at all: 0 is the documented default,
        # but ``source=missing`` says it was not observed, not that it is clean.
        return ProbeResult(
            spec.probe,
            0,
            spec.unit,
            "missing",
            {"observed": False, "reason": "no task metadata in decisions"},
        )
    by_ship: dict[tuple[int, int], list[tuple[int, str, str, str, str, str]]] = (
        defaultdict(list)
    )
    id_ships: dict[str, set[tuple[int, int]]] = defaultdict(set)
    for turn, race, ship_id, record in rows:
        task_id = _task_text(record, "task_id")
        by_ship[(race, ship_id)].append(
            (
                turn,
                task_id,
                _task_text(record, "owner"),
                _task_text(record, "event"),
                _task_text(record, "status"),
                _task_text(record, "prior_task_id"),
            )
        )
        id_ships[task_id].add((race, ship_id))
    for entries in by_ship.values():
        entries.sort(key=lambda item: item[0])

    # A ledger reset rebuilds the whole race in one turn: many task ids change
    # at once and ``next_seq`` restarts, so their sequence numbers drop.  Such
    # changes are reset, not reuse (T1 fixed the game_key that caused them).
    observed: dict[tuple[int, int], set[int]] = defaultdict(set)
    changes: Counter = Counter()
    drops: Counter = Counter()
    for (race, ship_id), entries in by_ship.items():
        for turn, task_id, *_rest in entries:
            observed[(turn, race)].add(ship_id)
        previous = ""
        for turn, task_id, _owner, _event, _status, prior in entries:
            if task_id == previous:
                continue
            if previous and not prior:
                changes[(turn, race)] += 1
                old, new = _task_seq(previous), _task_seq(task_id)
                if old is not None and new is not None and new <= old:
                    drops[(turn, race)] += 1
            previous = task_id
    reset_race_turns = {
        key
        for key in set(changes) | set(drops)
        if drops[key] >= 3
        or (
            changes[key] >= 2
            and len(observed[key]) >= 3
            and changes[key] >= 0.7 * len(observed[key])
        )
    }

    flags: list[dict] = []

    def flag(
        turn: int,
        race: int,
        ship_id: int,
        problem: str,
        task_id: str = "",
        prior: str = "",
    ) -> None:
        flags.append(
            {
                "turn": turn,
                "race": race,
                "ship": ship_id,
                "problem": problem,
                "task_id": task_id,
                "prior": prior,
            }
        )

    for (race, ship_id), entries in sorted(by_ship.items()):
        last_id = last_owner = last_event = last_status = ""
        last_turn = 0
        seen: set[str] = set()
        for turn, task_id, owner, event, status, prior in entries:
            if not last_id:
                last_id, last_owner = task_id, owner
                last_event, last_status = event, status
                last_turn = turn
                seen.add(task_id)
                continue
            if task_id == last_id:
                if event == "task_id_reuse":
                    flag(turn, race, ship_id, "ledger task_id_reuse event", task_id, prior)
                last_owner = owner or last_owner
                last_event = event or last_event
                last_status = status or last_status
                last_turn = turn
                continue
            if event == "task_id_reuse":
                flag(turn, race, ship_id, "ledger task_id_reuse event", task_id, prior)
            if task_id in seen:
                flag(turn, race, ship_id, "reused task_id", task_id, prior)
            if any(other != (race, ship_id) for other in id_ships[task_id]):
                flag(turn, race, ship_id, "task_id used by another ship", task_id, prior)
            reset = (turn, race) in reset_race_turns
            if prior == last_id:
                pass
            elif prior:
                if prior in seen or reset:
                    pass
                else:
                    old_seq = _task_seq(last_id)
                    prior_seq = _task_seq(prior)
                    new_seq = _task_seq(task_id)
                    plausible_gap = (
                        _task_ship(prior) in (None, ship_id)
                        and old_seq is not None
                        and prior_seq is not None
                        and new_seq is not None
                        and old_seq < prior_seq < new_seq
                    )
                    economy = (
                        event == "claimed"
                        or owner == "economy"
                        or last_owner == "economy"
                    )
                    if not plausible_gap and not economy:
                        flag(turn, race, ship_id, "prior_task_id mismatch", task_id, prior)
            else:
                old_seq, new_seq = _task_seq(last_id), _task_seq(task_id)
                if reset or (
                    old_seq is not None and new_seq is not None and new_seq <= old_seq
                ):
                    pass
                elif owner == "economy" or last_owner == "economy":
                    pass
                elif (
                    last_status in _TERMINAL_TASK_STATES
                    or last_event in _TERMINAL_TASK_STATES
                ):
                    pass
                elif turn - last_turn > 1:
                    # The ship was not logged for a turn: a segment could
                    # have lived and ended unseen.  The id is fresh and the
                    # sequence is monotonic, so this is not reuse.
                    pass
                else:
                    flag(turn, race, ship_id, "no prior_task_id", task_id, prior)
            seen.add(task_id)
            last_id, last_owner = task_id, owner
            last_event, last_status = event, status
            last_turn = turn
    # One incident, not one turn of visibility: chain the flags of a ship by
    # (task_id, prior_task_id) and count the connected components.
    by_ship_flags: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for item in flags:
        by_ship_flags[(item["race"], item["ship"])].append(item)
    incidents: list[dict] = []
    for (race, ship_id), items in sorted(by_ship_flags.items()):
        parent: dict[str, str] = {}

        def find(name: str) -> str:
            parent.setdefault(name, name)
            while parent[name] != name:
                parent[name] = parent[parent[name]]
                name = parent[name]
            return name

        def union(left: str, right: str) -> None:
            root_left, root_right = find(left), find(right)
            if root_left != root_right:
                parent[root_right] = root_left

        for item in items:
            if item["task_id"]:
                find(item["task_id"])
            if item["task_id"] and item["prior"]:
                union(item["task_id"], item["prior"])
        components: dict[str, dict] = {}
        for item in items:
            root = find(item["task_id"]) if item["task_id"] else f"turn:{item['turn']}"
            entry = components.setdefault(
                root,
                {"problems": set(), "turns": set(), "ids": set(), "priors": set()},
            )
            entry["problems"].add(item["problem"])
            entry["turns"].add(item["turn"])
            entry["ids"].add(item["task_id"])
            entry["priors"].add(item["prior"])
        for entry in components.values():
            incidents.append(
                {
                    "race": race,
                    "ship": ship_id,
                    "turns": sorted(entry["turns"]),
                    "task_ids": sorted(name for name in entry["ids"] if name),
                    "prior_task_ids": sorted(
                        name for name in entry["priors"] if name
                    ),
                    "problems": sorted(entry["problems"]),
                }
            )
    incidents.sort(key=lambda item: (item["turns"][0], item["race"], item["ship"]))
    by_problem: Counter = Counter()
    for item in incidents:
        by_problem.update(item["problems"])
    return ProbeResult(
        spec.probe,
        len(incidents),
        spec.unit,
        spec.source,
        {
            "ships": len(by_ship),
            "incidents": len(incidents),
            "raw_flags": len(flags),
            "by_problem": dict(sorted(by_problem.items())),
            "samples": incidents[:10],
            "reset_race_turns": len(reset_race_turns),
            "turn_summary_violations": _summary_violation_total(data, "task_id_reuse"),
        },
    )


def probe_tanker_pair_split_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_PAIR_SPLIT
    if not data.has_decisions and not data.trn:
        return _missing(spec, "no decision records and no TRN")
    pairs: dict[str, dict] = {}
    tow_pairs: set[str] = set()
    for turn, _race, ship_id, record in _ship_decisions(data):
        task = _task(record)
        pair_id = _task_text(record, "pair_id")
        role = _task_text(record, "pair_role").strip().lower()
        give = _int_value(task.get("fuel_give"))
        target = _int_value(task.get("fuel_target"))
        tow = _int_value(task.get("tow_id"))
        owner = _task_text(record, "owner").strip().lower()
        # ``tow_id`` is always written (0 included): it must never create an
        # artificial pair key such as ``tow:<ship>-0``.
        if not pair_id and give is None and target is None:
            continue
        # Tow pairs are a different mechanism (P0-..., tow:..., tug/towed,
        # owner tow, a non-empty tow id).
        if (
            pair_id.startswith("P0-")
            or "tow" in pair_id.lower()
            or role in ("tug", "towed")
            or owner == "tow"
            or tow not in (None, 0)
        ):
            if pair_id:
                tow_pairs.add(pair_id)
            continue
        if pair_id:
            key = pair_id
        elif give is not None and target is not None:
            key = f"fuel:{min(give, target)}-{max(give, target)}"
        elif give is not None:
            key = f"fuel:{ship_id}-{give}"
        else:
            key = f"fuel:{target}-{ship_id}"
        entry = pairs.setdefault(
            key,
            {
                "ships": set(),
                "roles": set(),
                "turns": defaultdict(set),
                "events": set(),
                "links": set(),
                "half_missing": 0,
                "grace": 0,
                "strikes": 0,
                "split_turns": [],
                "activity": [],
                "sides": set(),
                "pair_events": set(),
            },
        )
        entry["ships"].add(ship_id)
        entry["turns"][ship_id].add(turn)
        entry["sides"].update(_pair_sides(pair_id))
        if role:
            entry["roles"].add(role)
        if give is not None and target is not None:
            entry["links"].add((give, target))
            entry["sides"].update((give, target))
        elif give is not None or target is not None:
            entry["half_missing"] += 1
        last_pair_event = _task_text(record, "last_pair_event").strip().lower()
        if last_pair_event:
            entry["pair_events"].add(last_pair_event)
        grace = _int_value(task.get("pair_grace")) or 0
        strikes = _int_value(task.get("pair_strikes")) or 0
        if task.get("pending_split") or task.get("pair_pending"):
            strikes = max(strikes, 1)
        entry["grace"] = max(entry["grace"], grace)
        entry["strikes"] = max(entry["strikes"], strikes)
        mission = _int_value(task.get("mission"))
        target_id = _int_value(task.get("target_id"))
        waypoint = _point_value(task.get("waypoint"))
        entry["activity"].append((turn, mission, target_id, waypoint))
        event = _task_text(record, "event")
        if event == "pair_split":
            entry["split_turns"].append(turn)
        for field_name in ("event", "status"):
            value = _task_text(record, field_name)
            if value:
                entry["events"].add(value)
    if pairs:
        all_ships = {ship for entry in pairs.values() for ship in entry["ships"]}
        ship_pairs: dict[int, set[str]] = defaultdict(set)
        for key, entry in pairs.items():
            for ship in entry["ships"]:
                ship_pairs[ship].add(key)
        deltas = _fuel_deltas(data)
        split: list[dict] = []
        delivered_pairs = continued_pairs = cancelled_pairs = pending_pairs = 0
        for pair_id, entry in sorted(pairs.items()):
            events = entry["events"]
            if "pair_cancelled" in events or entry["pair_events"] & {
                "pair_cancelled",
                "pair_restored",
            }:
                cancelled_pairs += 1
                continue
            # ``pair_grace`` is the configured grace length written into every
            # record, not a pending marker.  Only real pending state counts.
            if entry["strikes"]:
                pending_pairs += 1
                continue
            first_split = min(entry["split_turns"]) if entry["split_turns"] else None
            delivered = gave_later = False
            sides = entry["sides"] | entry["ships"]
            for (turn, ship_id), values in deltas.items():
                if ship_id not in sides:
                    continue
                if any(value < 0 for value in values):
                    if first_split is not None and turn > first_split:
                        gave_later = True
                    for other in sides:
                        if other == ship_id:
                            continue
                        if any(
                            value > 0 for value in deltas.get((turn, other), [])
                        ):
                            # Delivered at any time: before, at or after split.
                            delivered = True
            if delivered:
                delivered_pairs += 1
                continue
            mission_continued = False
            if first_split is not None:
                mission_continued = any(
                    turn > first_split
                    and (
                        mission == 11
                        or (target_id and target_id in entry["ships"])
                        or waypoint is not None
                    )
                    for turn, mission, target_id, waypoint in entry["activity"]
                )
            if gave_later or mission_continued:
                continued_pairs += 1
                continue
            reasons: list[str] = []
            if first_split is not None:
                reasons.append("pair_split event")
            if len(entry["ships"]) == 1 and not any(
                target in entry["ships"] for _give, target in entry["links"]
            ):
                reasons.append("one side only")
            roles = entry["roles"]
            if roles & {"giver", "receiver"} and not {"giver", "receiver"} <= roles:
                reasons.append("tanker side missing")
            if entry["half_missing"]:
                reasons.append("fuel half missing")
            for _give, target in sorted(entry["links"]):
                if target not in all_ships:
                    reasons.append("fuel target never appears")
                    break
                if pair_id not in ship_pairs[target]:
                    reasons.append("fuel target in another pair")
                    break
            if len(entry["ships"]) >= 2:
                spans = [entry["turns"][ship] for ship in entry["ships"]]
                if not set.intersection(*spans):
                    reasons.append("sides never active together")
            if reasons:
                split.append(
                    {
                        "pair_id": pair_id,
                        "ships": sorted(entry["ships"]),
                        "reasons": reasons,
                    }
                )
        return ProbeResult(
            spec.probe,
            len(split),
            spec.unit,
            spec.source,
            {
                "pairs": len(pairs),
                "tow_pairs_excluded": len(tow_pairs),
                "delivered": delivered_pairs,
                "continued_after_split": continued_pairs,
                "cancelled": cancelled_pairs,
                "pending_split": pending_pairs,
                "pair_grace_config": max(
                    (entry["grace"] for entry in pairs.values()), default=0
                ),
                "split": split[:10],
                # The aggregate is a running per-turn report, not a count of
                # distinct pairs: it repeats a pending split every turn.
                "turn_summary_pair_split": _summary_violation_total(
                    data, "pair_split"
                ),
            },
        )
    # No per-ship pair record in this log.  A log that already writes
    # Decision.task but no pair fields cannot be measured: the turn-summary
    # pair_split counter repeats pending splits and is not a pair count.
    # Only the old log (no task at all) keeps the TRN fallback.
    if data.has_decisions and any(
        _task(record) for _turn, _race, _ship, record in _ship_decisions(data)
    ):
        return ProbeResult(
            spec.probe,
            None,
            spec.unit,
            "missing",
            {
                "reason": "task records carry no pair_id/fuel_give/fuel_target",
                "turn_summary_pair_split": _summary_violation_total(
                    data, "pair_split"
                ),
            },
        )
    if not data.trn:
        return ProbeResult(
            spec.probe,
            None,
            spec.unit,
            "missing",
            {"reason": "no pair metadata and no TRN"},
        )
    known = {
        (turn, ship.ID)
        for turn, races in data.rst.items()
        for rst in races.values()
        for ship in rst.ships
    }
    orders = 0
    missing: set[tuple[int, int]] = set()
    for turn, races in data.trn.items():
        for trn in races.values():
            for command in trn.commands:
                if command.code != 0x0B:
                    continue
                orders += 1
                if (turn, command.target_id) not in known:
                    missing.add((turn, command.target_id))
    return ProbeResult(
        spec.probe,
        len(missing),
        spec.unit,
        "trn",
        {
            "fuel_orders": orders,
            "missing_targets": len(missing),
            "note": (
                "fallback: only a 0x0B target missing from the same-turn RST "
                "is observable; a real pair split is not"
            ),
        },
    )


def probe_fuel_budget_short_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_FUEL_BUDGET
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    groups = _ship_groups(_ship_decisions(data))
    moving = checked = short = without_budget = 0
    short_with_event = short_without_event = 0
    for _key, records in sorted(groups.items()):
        speeds = [
            speed for speed in (_record_speed(record) for record in records)
            if speed is not None
        ]
        if not speeds or max(speeds) <= 0:
            continue
        moving += 1
        budget = next(
            (
                _task(record).get("fuel_budget")
                for record in records
                if isinstance(_task(record).get("fuel_budget"), dict)
            ),
            None,
        )
        if not isinstance(budget, dict):
            without_budget += 1
            continue
        required = _int_value(budget.get("required"))
        on_board = _int_value(budget.get("on_board"))
        load = _int_value(budget.get("load"))
        if required is None or on_board is None or load is None:
            without_budget += 1
            continue
        checked += 1
        if on_board + load < required:
            short += 1
            if any(_task_text(record, "event") == "fuel_short" for record in records):
                short_with_event += 1
            else:
                short_without_event += 1
    if not checked:
        return ProbeResult(
            spec.probe,
            None,
            spec.unit,
            "missing",
            {
                "moving": moving,
                "without_budget": without_budget,
                "reason": "no moving task with a complete fuel budget",
            },
        )
    return ProbeResult(
        spec.probe,
        _pct(short, checked),
        spec.unit,
        spec.source,
        {
            "moving": moving,
            "checked": checked,
            "short": short,
            "short_with_fuel_short_event": short_with_event,
            "short_without_fuel_short_event": short_without_event,
            "without_budget": without_budget,
            "note": (
                "raw inequality on_board+load < required at decision time; "
                "report-only in increment 1 (reserve shortage is not enforced)"
            ),
        },
    )


def probe_blocked_without_deadline_count(data: ProbeData) -> ProbeResult:
    spec = _SPEC_BLOCKED
    if not data.has_decisions:
        return _missing(spec, "no decision records")
    groups = _ship_groups(_ship_decisions(data))
    blocked = [
        records
        for records in groups.values()
        if any(_task_text(record, "status") == "blocked" for record in records)
    ]
    if blocked:
        without = with_deadline = 0
        for records in blocked:
            deadline = max(
                (_task_number(record, "deadline_turn") or 0 for record in records),
                default=0,
            )
            if deadline > 0:
                with_deadline += 1
            else:
                without += 1
        return ProbeResult(
            spec.probe,
            without,
            spec.unit,
            spec.source,
            {
                "blocked": len(blocked),
                "with_deadline": with_deadline,
                "unit": "unique (turn, race, ship) task groups",
            },
        )
    has_task = any(_task(record) for records in groups.values() for record in records)
    if has_task:
        return ProbeResult(
            spec.probe,
            0,
            spec.unit,
            spec.source,
            {
                "blocked": 0,
                "with_deadline": 0,
                "unit": "unique (turn, race, ship) task groups",
            },
        )
    # Old log: only an explicit 'blocked' wording in the reason is a signal.
    fallback = fallback_deadline = 0
    for records in groups.values():
        reason = " ".join(_reason_template(record).lower() for record in records)
        if "blocked" not in reason:
            continue
        fallback += 1
        if "deadline" in reason:
            fallback_deadline += 1
    if not fallback:
        return _missing(spec, "no blocked status and no blocked reason")
    return ProbeResult(
        spec.probe,
        fallback - fallback_deadline,
        spec.unit,
        spec.source,
        {
            "blocked": fallback,
            "with_deadline": fallback_deadline,
            "fallback": "reason wording (old log)",
        },
    )


# ---------------------------------------------------------------------------
# Convergence turn-summary probes
# ---------------------------------------------------------------------------
#: Reason shared by every convergence probe when the archive has no metric:
#: an old log, or a run with ``VGAP_CONVERGENCE_GATE=off``.
_NO_CONVERGENCE = "turn summary has no convergence metrics"


def _turn_summary_inputs(data: ProbeData) -> Iterator[tuple[int, dict]]:
    """(turn, inputs) of every turn-summary record with a dict payload."""
    for turn, _race, _kind, _actor, record in _decision_rows(data):
        if record.get("kind") != "turn-summary":
            continue
        inputs = record.get("inputs")
        if isinstance(inputs, dict):
            yield turn, inputs


def _metric_number(value) -> int | float | None:
    """A finite JSON number; bool is not a number and NaN is not a count."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _weighted_metric_pct(
    data: ProbeData,
    spec: ProbeSpec,
    total_key: str,
    done_key: str,
    pct_key: str,
) -> ProbeResult:
    """Weighted pct of two counters, the reported pct when all totals are 0."""
    turns = 0
    total = done = 0
    reported: list[float] = []
    for _turn, inputs in _turn_summary_inputs(data):
        count = _metric_number(inputs.get(total_key))
        reached = _metric_number(inputs.get(done_key))
        if count is None or reached is None:
            continue
        turns += 1
        total += count
        done += reached
        pct = _metric_number(inputs.get(pct_key))
        if pct is not None:
            reported.append(pct)
    if not turns:
        return _missing(spec, _NO_CONVERGENCE)
    if total > 0:
        value = round(100 * done / total, 2)
    elif reported:
        value = round(sum(reported) / len(reported), 2)
    else:
        return _missing(spec, f"{total_key} is zero and no {pct_key} was reported")
    return ProbeResult(
        spec.probe,
        value,
        spec.unit,
        spec.source,
        {"turns": turns, total_key: total, done_key: done},
    )


def _summed_metric(
    data: ProbeData, spec: ProbeSpec, key: str, per_turn_key: str
) -> ProbeResult:
    """Sum of one turn-summary counter plus its per-turn breakdown."""
    turns = 0
    total = 0
    by_turn: dict[int, int] = {}
    for turn, inputs in _turn_summary_inputs(data):
        value = _metric_number(inputs.get(key))
        if value is None:
            continue
        turns += 1
        count = int(value)
        total += count
        by_turn[turn] = by_turn.get(turn, 0) + count
    if not turns:
        return _missing(spec, _NO_CONVERGENCE)
    return ProbeResult(
        spec.probe,
        total,
        spec.unit,
        spec.source,
        {
            "turns": turns,
            per_turn_key: {str(turn): by_turn[turn] for turn in sorted(by_turn)},
        },
    )


def probe_command_convergence_pct(data: ProbeData) -> ProbeResult:
    return _weighted_metric_pct(
        data,
        _SPEC_COMMAND_CONVERGENCE,
        "commands_total",
        "commands_converged",
        "command_convergence_pct",
    )


def probe_obligation_coverage_pct(data: ProbeData) -> ProbeResult:
    return _weighted_metric_pct(
        data,
        _SPEC_OBLIGATION_COVERAGE,
        "obligations_required",
        "obligations_fulfilled",
        "obligation_coverage_pct",
    )


def probe_orphan_command_count(data: ProbeData) -> ProbeResult:
    return _summed_metric(
        data, _SPEC_ORPHAN_COMMANDS, "orphan_commands", "orphans_by_turn"
    )


def probe_unmet_obligation_count(data: ProbeData) -> ProbeResult:
    return _summed_metric(
        data, _SPEC_UNMET_OBLIGATIONS, "unmet_obligations", "unmet_by_turn"
    )


# ---------------------------------------------------------------------------
# Host-log probes
# ---------------------------------------------------------------------------
def probe_tow_without_rendezvous(data: ProbeData) -> ProbeResult:
    spec = _SPEC_TOW
    if data.has_host_logs:
        hits: list[dict] = []
        for name in sorted(data.host_logs):
            for number, line in enumerate(data.host_logs[name].splitlines(), 1):
                if "Towing ship" not in line or "different coordinates" not in line:
                    continue
                hits.append({"file": name, "line": number, "text": line.strip()})
        return ProbeResult(
            spec.probe,
            len(hits),
            spec.unit,
            spec.source,
            {"samples": hits[:10]},
        )
    # No host log in the archive: a tow order whose target is elsewhere is
    # visible in the final RST (mission 7 = tow, `tow` = target ship id).
    turn = data.last_turn
    if turn is None:
        return _missing(spec, "no host logs and no RST")
    positions: dict[int, tuple[int, int]] = {}
    targets: dict[int, tuple[int, int]] = {}
    for races in data.rst.values():
        for rst in races.values():
            for ship in rst.ships:
                positions[ship.ID] = (ship.xShip, ship.yShip)
            for target in rst.targets:
                targets[target.id] = (target.x, target.y)
    suspicious: list[dict] = []
    for race in sorted(data.rst[turn]):
        rst = data.rst[turn][race]
        for ship in rst.ships:
            if int(ship.mission) != 7 or int(ship.tow) <= 0:
                continue
            target = positions.get(ship.tow) or targets.get(ship.tow)
            if target is None:
                continue
            if target != (ship.xShip, ship.yShip):
                suspicious.append(
                    {
                        "race": race,
                        "ship": ship.ID,
                        "tow": ship.tow,
                        "ship_position": [ship.xShip, ship.yShip],
                        "target_position": list(target),
                    }
                )
    return ProbeResult(
        spec.probe,
        len(suspicious),
        spec.unit,
        "rst",
        {"samples": suspicious[:10], "note": "fallback: no host log archived"},
    )


# ---------------------------------------------------------------------------
# Playbook registry probes (planned entries of playbooks-v0.json)
# ---------------------------------------------------------------------------
def _rst_owner(rst: RstFile, race: int) -> int:
    return int(rst.general.player) or int(race)


def _owned_planets(rst: RstFile, race: int) -> list:
    """Planets of the RST's own player (scanned foreign worlds excluded)."""
    owner = _rst_owner(rst, race)
    if owner <= 0:
        return []
    return [planet for planet in rst.planets if int(planet.pNum) == owner]


def _last_owned_planets(
    data: ProbeData,
) -> tuple[int | None, list[tuple[int, object]]]:
    """(turn, [(race, planet)]) of every own planet in the last saved RST."""
    turn = data.last_turn
    if turn is None:
        return None, []
    rows: list[tuple[int, object]] = []
    for race in sorted(data.rst[turn]):
        rst = data.rst[turn][race]
        owner = _rst_owner(rst, race)
        rows.extend((owner, planet) for planet in _owned_planets(rst, race))
    return turn, rows


def _own_bases(rst: RstFile, race: int) -> list:
    owner = _rst_owner(rst, race)
    if owner <= 0:
        return []
    return [base for base in rst.bases if int(base.pNum) == owner]


def _rst_planet(data: ProbeData, turn: int, race: int, planet_id: int):
    """One planet record of that turn, preferred race file first."""
    races = data.rst.get(turn)
    if not races:
        return None
    preferred = races.get(race)
    ordered = ([preferred] if preferred is not None else []) + [
        rst for number, rst in sorted(races.items()) if number != race
    ]
    for rst in ordered:
        for planet in rst.planets:
            if int(planet.Id) == int(planet_id):
                return planet
    return None


def probe_planet_factories_avg(data: ProbeData) -> ProbeResult:
    spec = _SPEC_FACTORIES
    turn, rows = _last_owned_planets(data)
    if turn is None:
        return _missing(spec, "no RST")
    if not rows:
        return _missing(spec, "no own planet in the last RST")
    total = sum(int(planet.factories) for _owner, planet in rows)
    per_race: dict[int, list[int]] = defaultdict(list)
    for owner, planet in rows:
        per_race[owner].append(int(planet.factories))
    best_owner, best_planet = max(rows, key=lambda item: int(item[1].factories))
    return ProbeResult(
        spec.probe,
        round(total / len(rows), 1),
        spec.unit,
        spec.source,
        {
            "turn": turn,
            "planets": len(rows),
            "factories": total,
            "per_race": {
                str(race): round(sum(values) / len(values), 1)
                for race, values in sorted(per_race.items())
            },
            "max": {
                "race": best_owner,
                "planet": int(best_planet.Id),
                "factories": int(best_planet.factories),
            },
        },
    )


def probe_tax_happiness_margin(data: ProbeData) -> ProbeResult:
    spec = _SPEC_HAPPINESS
    turn, rows = _last_owned_planets(data)
    if turn is None:
        return _missing(spec, "no RST")
    margins: list[tuple[str, int, int, int, int]] = []
    populated = 0
    colonist_taxes: list[int] = []
    native_taxes: list[int] = []
    for owner, planet in rows:
        clans = int(planet.colonists)
        natives = int(planet.natives)
        if clans <= 0 and natives <= 0:
            continue
        populated += 1
        if clans > 0:
            happiness = int(planet.Chappy)
            margins.append(
                ("colonists", owner, int(planet.Id),
                 happiness - HAPPINESS_TAX_CUTOFF, happiness)
            )
            colonist_taxes.append(int(planet.Ctax))
        if natives > 0:
            happiness = int(planet.Nhappy)
            margins.append(
                ("natives", owner, int(planet.Id),
                 happiness - HAPPINESS_TAX_CUTOFF, happiness)
            )
            native_taxes.append(int(planet.Ntax))
    if not margins:
        return _missing(spec, "no populated own planet in the last RST")
    worst = min(margins, key=lambda item: (item[3], item[1], item[2], item[0]))
    per_race: dict[int, int] = {}
    for _kind, owner, _planet_id, margin, _happiness in margins:
        per_race[owner] = min(per_race.get(owner, margin), margin)
    return ProbeResult(
        spec.probe,
        worst[3],
        spec.unit,
        spec.source,
        {
            "turn": turn,
            "populated_planets": populated,
            "checked": len(margins),
            "worst": {
                "kind": worst[0],
                "race": worst[1],
                "planet": worst[2],
                "happiness": worst[4],
                "margin": worst[3],
            },
            "per_race_min": {
                str(race): value for race, value in sorted(per_race.items())
            },
            "below_tax_cutoff": sum(1 for item in margins if item[3] < 0),
            "below_growth_threshold": sum(
                1 for item in margins if item[4] < HAPPINESS_GROWTH
            ),
            "colonist_tax_avg": (
                round(sum(colonist_taxes) / len(colonist_taxes), 1)
                if colonist_taxes
                else None
            ),
            "native_tax_avg": (
                round(sum(native_taxes) / len(native_taxes), 1)
                if native_taxes
                else None
            ),
            "thresholds": {
                "tax_cutoff": HAPPINESS_TAX_CUTOFF,
                "growth": HAPPINESS_GROWTH,
            },
            "note": (
                "margin = happiness - 30 (the tax cutoff); the 70 growth "
                "threshold is counted in below_growth_threshold"
            ),
        },
    )


def probe_terraform_climate_avg(data: ProbeData) -> ProbeResult:
    spec = _SPEC_TERRAFORM
    turn, rows = _last_owned_planets(data)
    if turn is None:
        return _missing(spec, "no RST")
    if not rows:
        return _missing(spec, "no own planet in the last RST")
    deviations = [
        abs(int(planet.temp) - IDEAL_TEMPERATURE) for _owner, planet in rows
    ]
    per_race: dict[int, list[int]] = defaultdict(list)
    crystal: list[int] = []
    for owner, planet in rows:
        deviation = abs(int(planet.temp) - IDEAL_TEMPERATURE)
        per_race[owner].append(deviation)
        if owner == 7:  # Crystals may prefer deserts (CrystalsPreferDeserts)
            crystal.append(abs(int(planet.temp) - 100))
    worst_owner, worst_planet = max(
        rows,
        key=lambda item: abs(int(item[1].temp) - IDEAL_TEMPERATURE),
    )
    temperatures = [int(planet.temp) for _owner, planet in rows]
    details: dict = {
        "turn": turn,
        "planets": len(rows),
        "target": IDEAL_TEMPERATURE,
        "avg": round(sum(deviations) / len(deviations), 1),
        "per_race": {
            str(race): round(sum(values) / len(values), 1)
            for race, values in sorted(per_race.items())
        },
        "worst": {
            "race": worst_owner,
            "planet": int(worst_planet.Id),
            "temp": int(worst_planet.temp),
            "deviation": abs(int(worst_planet.temp) - IDEAL_TEMPERATURE),
        },
        "temperature_range": {"min": min(temperatures), "max": max(temperatures)},
    }
    if crystal:
        details["crystal_desert_target"] = {
            "target": 100,
            "avg": round(sum(crystal) / len(crystal), 1),
            "note": (
                "Crystals may prefer 100 with CrystalsPreferDeserts; that "
                "match setting is not in the archive"
            ),
        }
    return ProbeResult(
        spec.probe,
        round(sum(deviations) / len(deviations), 1),
        spec.unit,
        spec.source,
        details,
    )


def _max_defense_posts(clans: int) -> int:
    """PHost population cap on defence posts (formulas.html, Round)."""
    clans = max(0, int(clans))
    if clans <= 50:
        return clans
    return int(math.floor(50 + math.sqrt(clans - 50) + 0.5))


def _increment_points(
    factor: float,
    offset: int = 0,
    max_value: int | None = None,
    max_dp: int | None = None,
) -> list[int]:
    """DP values where ``Round(Sqrt((DP+offset)/factor))`` increases.

    ``Round`` is half-up; ``max_value`` is the PHost combat cap (the value
    stops growing there) and ``max_dp`` bounds the search.  The value already
    reached at DP=0 with a base defence *offset* is skipped.
    """
    points: list[int] = []
    value = int(math.floor(math.sqrt(max(0, offset) / factor) + 0.5))
    while max_value is None or value < max_value:
        point = math.ceil(factor * (value + 0.5) ** 2 - offset)
        if point > 0:
            if max_dp is not None and point > max_dp:
                break
            points.append(point)
        value += 1
    return points


def _dp_breakpoints(max_dp: int, base_defense: int = 0) -> list[int]:
    """Defence-post values where a PHost combat value increases."""
    points: set[int] = set()
    for source in (
        _increment_points(2.0, max_dp=max_dp),  # beam/torp type (planet defence)
        _increment_points(1.0, max_dp=max_dp),  # bays and fighters
        _increment_points(
            3.0, base_defense, MAX_COMBAT_BEAMS, max_dp
        ),  # beam count
        _increment_points(
            4.0, base_defense, MAX_COMBAT_TUBES, max_dp
        ),  # tube count
    ):
        points.update(source)
    return sorted(points)


def probe_dp_breakpoint_waste(data: ProbeData) -> ProbeResult:
    spec = _SPEC_DP_WASTE
    turn, rows = _last_owned_planets(data)
    if turn is None:
        return _missing(spec, "no RST")
    if not rows:
        return _missing(spec, "no own planet in the last RST")
    base_defense: dict[int, int] = {}
    for race in sorted(data.rst[turn]):
        rst = data.rst[turn][race]
        owner = _rst_owner(rst, race)
        for base in rst.bases:
            if int(base.pNum) == owner:
                # PHost Eff_Base_Defense: Trunc(Defense * (100-Damage)/100).
                base_defense[int(base.baseID)] = (
                    int(base.defense) * (100 - int(base.damage)) // 100
                )
    entries: list[dict] = []
    total_waste = 0
    over_cap_total = 0
    for owner, planet in rows:
        posts = int(planet.defposts)
        defense = base_defense.get(int(planet.Id), 0)
        points = _dp_breakpoints(posts, defense)
        last = max(points, default=0)
        waste = posts - last
        cap = _max_defense_posts(int(planet.colonists))
        over_cap = max(0, posts - cap)
        total_waste += waste
        over_cap_total += over_cap
        if posts > 0:
            entries.append(
                {
                    "race": owner,
                    "planet": int(planet.Id),
                    "defposts": posts,
                    "base_defense": defense,
                    "last_breakpoint": last,
                    "waste": waste,
                    "population_cap": cap,
                    "over_cap": over_cap,
                }
            )
    entries.sort(key=lambda item: (-item["waste"], item["race"], item["planet"]))
    return ProbeResult(
        spec.probe,
        total_waste,
        spec.unit,
        spec.source,
        {
            "turn": turn,
            "planets": len(rows),
            "waste": total_waste,
            "max_waste": entries[0]["waste"] if entries else 0,
            "over_cap": over_cap_total,
            "top": entries[:20],
            "breakpoint_source": (
                "PHost formulas: Round(Sqrt(DP/2)), Round(Sqrt(Total/3)) "
                "cap 10, Round(Sqrt(Total/4)) cap 20, Round(Sqrt(DP))"
            ),
            "note": (
                "half-up rounding; HOST's Round at an exact .5 boundary can "
                "shift one breakpoint by one post"
            ),
        },
    )


def probe_minefield_coverage_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_MINEFIELD
    turn, rows = _last_owned_planets(data)
    key_planets = [
        planet
        for _owner, planet in rows
        if int(planet.buildbase) or int(planet.colonists) > 0
    ]
    minelayers: list[dict] = []
    if turn is not None:
        for race in sorted(data.rst[turn]):
            rst = data.rst[turn][race]
            owner = _rst_owner(rst, race)
            for ship in rst.ships:
                if int(ship.pNum) != owner:
                    continue
                if int(ship.mission) == 3 or (
                    int(ship.tube) > 0 and int(ship.fish) > 0
                ):
                    minelayers.append(
                        {
                            "race": owner,
                            "ship": int(ship.ID),
                            "mission": int(ship.mission),
                            "torps": int(ship.fish),
                            "position": [int(ship.xShip), int(ship.yShip)],
                        }
                    )
    details = {
        "reason": (
            "own minefields are not in the RST and the archive has no "
            "minefield records; planet coordinates are not in the RST either"
        ),
        "key_planets": len(key_planets),
        "minelayer_ships": len(minelayers),
        "samples": minelayers[:10],
        "note": (
            "FeatureProvider.own_minefield_near_path is supplied by the "
            "caller; ProbeData does not carry it"
        ),
    }
    return ProbeResult(spec.probe, None, spec.unit, "missing", details)


def probe_loki_escort_pct(data: ProbeData) -> ProbeResult:
    spec = _SPEC_LOKI
    turn, rows = _last_owned_planets(data)
    loki: list[dict] = []
    if turn is not None:
        for race in sorted(data.rst[turn]):
            rst = data.rst[turn][race]
            owner = _rst_owner(rst, race)
            for ship in rst.ships:
                if int(ship.pNum) != owner or int(ship.hull) != LOKI_HULL:
                    continue
                loki.append(
                    {
                        "race": owner,
                        "ship": int(ship.ID),
                        "mission": int(ship.mission),
                        "fuel": int(ship.eleN),
                        "damage": int(ship.damage),
                        "position": [int(ship.xShip), int(ship.yShip)],
                    }
                )
    key_planets = [
        planet
        for _owner, planet in rows
        if int(planet.buildbase) or int(planet.colonists) > 0
    ]
    details = {
        "reason": (
            "the RST has no Loki device field and no planet coordinates; an "
            "escort cannot be matched to a key planet"
        ),
        "standard_loki_hull": LOKI_HULL,
        "loki_radius_ly": LOKI_RADIUS_LY,
        "loki_hulls": len(loki),
        "operational": sum(
            1 for item in loki if item["fuel"] >= 1 and item["damage"] < 80
        ),
        "key_planets": len(key_planets),
        "samples": loki[:10],
        "note": (
            "a Loki needs fuel>=1 and damage<80%; the standard shiplist hull "
            "is assumed, a custom shiplist is not in the archive"
        ),
    }
    return ProbeResult(spec.probe, None, spec.unit, "missing", details)


def probe_ship_limit_refit_queue(data: ProbeData) -> ProbeResult:
    spec = _SPEC_REFIT
    if not data.rst and not data.has_decisions:
        return _missing(spec, "no RST and no decision records")
    special: set[tuple[int, int]] = set()
    docked: set[tuple[int, int]] = set()
    dock_actions: Counter = Counter()
    limits: dict[int, tuple[int, int]] = {}
    turn = data.last_turn
    if turn is not None:
        for race in sorted(data.rst[turn]):
            rst = data.rst[turn][race]
            owner = _rst_owner(rst, race)
            owned = [ship for ship in rst.ships if int(ship.pNum) == owner]
            limits[owner] = (int(rst.general.ship_limit) or 500, len(owned))
            for ship in owned:
                if int(ship.mission) == 9:
                    special.add((owner, int(ship.ID)))
            for base in _own_bases(rst, race):
                if not int(base.opID):
                    continue
                dock_actions[int(base.op)] += 1
                if int(base.op) == 1:  # 1 = fix, 2 = scrap
                    docked.add((owner, int(base.opID)))
    refit: set[tuple[int, int]] = set()
    for _turn, race, kind, actor_id, record in _decision_rows(data):
        if kind != "ship":
            continue
        text = f"{_reason(record)} {record.get('summary') or ''}".lower()
        if "refit" in text:
            refit.add((race, actor_id))
    waiting = docked | refit
    details = {
        "turn": turn,
        "ships_waiting": len(waiting),
        "docked_fix": len(docked),
        "refit_decisions": len(refit),
        "special_mission_candidates": len(special),
        "docked_actions": dict(sorted(dock_actions.items())),
        "ship_limit": {
            str(race): limit for race, (limit, _count) in sorted(limits.items())
        },
        "ships": {
            str(race): count for race, (_limit, count) in sorted(limits.items())
        },
        "ship_limit_pct": {
            str(race): _pct(count, limit)
            for race, (limit, count) in sorted(limits.items())
        },
        "note": (
            "base.opID/op is workonshipID/action (1=fix, 2=scrap); special "
            "mission 9 is only a candidate, not counted without refit wording"
        ),
    }
    return ProbeResult(
        spec.probe, len(waiting), spec.unit, spec.source, details
    )


def probe_fuel_margin_violations(data: ProbeData) -> ProbeResult:
    spec = _SPEC_FUEL_MARGIN
    if not data.has_decisions and not data.rst:
        return _missing(spec, "no decisions and no RST")
    groups = _ship_groups(_ship_decisions(data))
    checked = 0
    margins: list[int] = []
    samples: list[dict] = []
    for (turn, race, ship_id), records in sorted(groups.items()):
        speeds = [
            speed for speed in (_record_speed(record) for record in records)
            if speed is not None
        ]
        if not speeds or max(speeds) <= 0:
            continue
        budget = next(
            (
                _task(record).get("fuel_budget")
                for record in records
                if isinstance(_task(record).get("fuel_budget"), dict)
            ),
            None,
        )
        if not isinstance(budget, dict):
            continue
        required = _int_value(budget.get("required"))
        on_board = _int_value(budget.get("on_board"))
        load = _int_value(budget.get("load"))
        if required is None or on_board is None or load is None:
            continue
        checked += 1
        margin = on_board + load - required
        margins.append(margin)
        if margin < 0:
            samples.append(
                {
                    "turn": turn,
                    "race": race,
                    "ship": ship_id,
                    "on_board": on_board,
                    "load": load,
                    "required": required,
                    "margin": margin,
                }
            )
    if checked:
        return ProbeResult(
            spec.probe,
            len(samples),
            spec.unit,
            spec.source,
            {
                "checked": checked,
                "violations": len(samples),
                "min_margin": min(margins),
                "samples": samples[:10],
                "note": "required is the planned one-way burn plus reserve",
            },
        )
    ships = _final_ships(data)
    if ships:
        moving = [
            (race, ship) for race, ship in ships if int(ship.warp) > 0
        ]
        moving_dry = [
            {"race": race, "ship": ship.ID, "warp": int(ship.warp)}
            for race, ship in moving
            if int(ship.eleN) <= 0
        ]
        return ProbeResult(
            spec.probe,
            len(moving_dry),
            spec.unit,
            "rst",
            {
                "checked": len(moving),
                "violations": len(moving_dry),
                "samples": moving_dry[:10],
                "fallback": (
                    "moving ship with fuel=0 in the final RST; the exact "
                    "one-way burn needs the hull mass/engine table"
                ),
            },
        )
    return _missing(spec, "no fuel budget and no final RST")


def _base_building(base) -> bool:
    """True when the base record shows construction or dock work."""
    return any(
        int(value)
        for value in (
            base.buildhull,
            base.Etype,
            base.Btype,
            base.Bcount,
            base.Ttype,
            base.Tcount,
            base.zero,
            base.opID,
        )
    )


def _base_active_next(data: ProbeData, turn: int, race: int, base) -> bool:
    """True when the base's next RST shows work ordered this turn.

    The RST of turn+1 is the result of turn's orders: a ship under
    construction or a higher tech/defence/fighter store there means the base
    was busy this turn even when the decision log is absent.
    """
    races = data.rst.get(turn + 1)
    if not races:
        return False
    rst = races.get(race)
    if rst is None:
        return False
    nxt = next(
        (
            item
            for item in rst.bases
            if int(item.baseID) == int(base.baseID)
            and int(item.pNum) == int(base.pNum)
        ),
        None,
    )
    if nxt is None:
        return False
    if _base_building(nxt):
        return True
    return (
        int(nxt.Etech) > int(base.Etech)
        or int(nxt.Htech) > int(base.Htech)
        or int(nxt.Wtech) > int(base.Wtech)
        or int(nxt.Ttech) > int(base.Ttech)
        or int(nxt.defense) > int(base.defense)
        or int(nxt.fighters) > int(base.fighters)
    )


def probe_base_idle_turns(data: ProbeData) -> ProbeResult:
    spec = _SPEC_BASE_IDLE
    if not data.rst:
        return _missing(spec, "no RST")
    base_decisions = {
        (turn, race, actor_id)
        for turn, race, kind, actor_id, _record in _decision_rows(data)
        if kind == "base"
    }
    summary_builds: dict[tuple[int, int], int] = defaultdict(int)
    for turn, race, _kind, _actor, record in _decision_rows(data):
        if record.get("kind") != "turn-summary":
            continue
        inputs = record.get("inputs") or {}
        value = inputs.get("base_builds")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            summary_builds[(turn, race)] += int(value)
    idle: dict[tuple[int, int], dict[int, bool]] = defaultdict(dict)
    for turn in sorted(data.rst):
        for race in sorted(data.rst[turn]):
            rst = data.rst[turn][race]
            owner = _rst_owner(rst, race)
            for base in _own_bases(rst, race):
                key = (owner, int(base.baseID))
                active = (
                    _base_building(base)
                    or (turn, owner, int(base.baseID)) in base_decisions
                    or summary_builds.get((turn, owner), 0) > 0
                    or _base_active_next(data, turn, race, base)
                )
                idle[key][turn] = not active
    if not idle:
        return _missing(spec, "no own base in the saved RSTs")
    streaks: list[dict] = []
    for (race, base_id), flags in sorted(idle.items()):
        length, first, last = _longest_run(flags)
        streaks.append(
            {
                "race": race,
                "base": base_id,
                "streak": length,
                "first_turn": first,
                "last_turn": last,
                "observed_turns": len(flags),
            }
        )
    streaks.sort(key=lambda item: (-item["streak"], item["race"], item["base"]))
    return ProbeResult(
        spec.probe,
        streaks[0]["streak"],
        spec.unit,
        spec.source,
        {
            "bases": len(streaks),
            "max_streak": streaks[0]["streak"],
            "top": streaks[:10],
            "note": (
                "a build ordered this turn shows in the next RST when the "
                "decision log is absent"
            ),
        },
    )


def probe_colony_kit_shortfall(data: ProbeData) -> ProbeResult:
    spec = _SPEC_COLONY_KIT
    if not data.trn:
        return _missing(spec, "no TRN")

    events: dict[tuple[int, int], dict] = {}

    def entry(turn: int, planet_id: int, race: int) -> dict:
        event = events.get((turn, planet_id))
        if event is None:
            event = events[(turn, planet_id)] = {
                "turn": turn,
                "planet": planet_id,
                "races": set(),
                "clans": 0,
                "supplies": 0,
                "money": 0,
                "clans_observed": False,
                "supplies_observed": False,
                "money_observed": False,
                "sources": set(),
            }
        event["races"].add(race)
        return event

    for turn in sorted(data.trn):
        for race in sorted(data.trn[turn]):
            for command in data.trn[turn][race].commands:
                if command.code == 0x08:
                    params = command.params
                    if len(params) < 7 or params[4] <= 0:
                        continue
                    planet_id = params[6]
                    previous = _rst_planet(data, turn, race, planet_id)
                    if previous is not None and int(previous.pNum) == race:
                        continue  # already ours: not a new colony
                    event = entry(turn, planet_id, race)
                    event["clans"] += params[4]
                    event["supplies"] += params[5]
                    event["clans_observed"] = True
                    event["supplies_observed"] = True
                    event["sources"].add("0x08")
                    continue
                if command.code not in (0x1D, 0x1E, 0x1F):
                    continue
                value = command.long_param
                if value is None:
                    continue
                previous = _rst_planet(data, turn, race, command.target_id)
                if previous is None:
                    continue
                if int(previous.pNum) == race:
                    continue  # an existing colony, not a kit delivery
                event = entry(turn, command.target_id, race)
                if command.code == 0x1D:
                    delta = value - int(previous.colonists)
                    if delta > 0:
                        event["clans"] += delta
                        event["clans_observed"] = True
                        event["sources"].add("0x1D")
                elif command.code == 0x1E:
                    delta = value - int(previous.supplies)
                    if delta > 0:
                        event["supplies"] += delta
                        event["supplies_observed"] = True
                        event["sources"].add("0x1E")
                else:
                    event["money_observed"] = True
                    event["money"] += max(0, value - int(previous.credits))
                    event["sources"].add("0x1F")

    deliveries: list[dict] = []
    for event in events.values():
        if not event["clans_observed"] or event["clans"] <= 0:
            continue
        clans_short = max(0, COLONY_KIT_CLANS - event["clans"])
        supplies_short = max(0, COLONY_KIT_SUPPLIES - event["supplies"])
        money_short = (
            max(0, COLONY_KIT_MONEY - event["money"])
            if event["money_observed"]
            else None
        )
        shortfall = clans_short + supplies_short + (money_short or 0)
        deliveries.append(
            {
                "turn": event["turn"],
                "planet": event["planet"],
                "races": sorted(event["races"]),
                "sources": sorted(event["sources"]),
                "clans": event["clans"],
                "supplies": event["supplies"],
                "money": event["money"] if event["money_observed"] else None,
                "clans_short": clans_short,
                "supplies_short": supplies_short,
                "money_short": money_short,
                "shortfall": shortfall,
            }
        )
    if not deliveries:
        return ProbeResult(
            spec.probe,
            0,
            spec.unit,
            spec.source,
            {
                "deliveries": 0,
                "note": (
                    "no colony-kit delivery to a planet that was not already "
                    "ours in the saved TRNs"
                ),
            },
        )
    worst = max(deliveries, key=lambda item: item["shortfall"])
    return ProbeResult(
        spec.probe,
        worst["shortfall"],
        spec.unit,
        spec.source,
        {
            "deliveries": len(deliveries),
            "short": sum(1 for item in deliveries if item["shortfall"] > 0),
            "max_shortfall": worst["shortfall"],
            "worst": worst,
            "short_clans_kt": sum(item["clans_short"] for item in deliveries),
            "short_supplies_kt": sum(
                item["supplies_short"] for item in deliveries
            ),
            "short_money_mc": sum(
                item["money_short"] or 0 for item in deliveries
            ),
            "money_unobserved": sum(
                1 for item in deliveries if item["money_short"] is None
            ),
            "kit": {
                "clans": COLONY_KIT_CLANS,
                "supplies": COLONY_KIT_SUPPLIES,
                "money": COLONY_KIT_MONEY,
            },
            "samples": deliveries[:10],
            "note": (
                "clans and supplies are kt, money is MC; one value only "
                "because the registry unit is kt/MC, details split it"
            ),
        },
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
PROBES: dict[str, Callable[[ProbeData], ProbeResult]] = {
    "dry_fleet_pct": probe_dry_fleet_pct,
    "max_dry_streak": probe_max_dry_streak,
    "deep_parked_count": probe_deep_parked_count,
    "max_park_streak": probe_max_park_streak,
    "zero_speed_with_fuel_pct": probe_zero_speed_with_fuel_pct,
    "fuel_delivered_kt": probe_fuel_delivered_kt,
    "tanker_wait_max": probe_tanker_wait_max,
    "write_off_count": probe_write_off_count,
    "tow_without_rendezvous": probe_tow_without_rendezvous,
    "handoff_to_hold_pct": probe_handoff_to_hold_pct,
    "role_mismatch_pct": probe_role_mismatch_pct,
    "credit_concentration": probe_credit_concentration,
    "combat_ship_count": probe_combat_ship_count,
    "useful_mission_pct": probe_useful_mission_pct,
    "support_hull_idle_count": probe_support_hull_idle_count,
    "hiss_zero_yield_count": probe_hiss_zero_yield_count,
    "first_wave_empty_cargo_count": probe_first_wave_empty_cargo_count,
    "weak_heuristic_count": probe_weak_heuristic_count,
    "base_defence_100_count": probe_base_defence_100_count,
    "idle_hold_no_reason_count": probe_idle_hold_no_reason_count,
    "role_cooldown_hold_count": probe_role_cooldown_hold_count,
    "intent_owner_churn_pct": probe_intent_owner_churn_pct,
    "tanker_idle_overlap_pct": probe_tanker_idle_overlap_pct,
    "hold_with_fuel_unjustified_pct": probe_hold_with_fuel_unjustified_pct,
    "preempt_to_hold_pct": probe_preempt_to_hold_pct,
    "rotation_same_point_pct": probe_rotation_same_point_pct,
    "task_id_reuse_violations": probe_task_id_reuse_violations,
    "tanker_pair_split_count": probe_tanker_pair_split_count,
    "fuel_budget_short_pct": probe_fuel_budget_short_pct,
    "blocked_without_deadline_count": probe_blocked_without_deadline_count,
    "colony_kit_shortfall": probe_colony_kit_shortfall,
    "tax_happiness_margin": probe_tax_happiness_margin,
    "dp_breakpoint_waste": probe_dp_breakpoint_waste,
    "minefield_coverage_pct": probe_minefield_coverage_pct,
    "terraform_climate_avg": probe_terraform_climate_avg,
    "ship_limit_refit_queue": probe_ship_limit_refit_queue,
    "fuel_margin_violations": probe_fuel_margin_violations,
    "loki_escort_pct": probe_loki_escort_pct,
    "base_idle_turns": probe_base_idle_turns,
    "planet_factories_avg": probe_planet_factories_avg,
    "command_convergence_pct": probe_command_convergence_pct,
    "obligation_coverage_pct": probe_obligation_coverage_pct,
    "orphan_command_count": probe_orphan_command_count,
    "unmet_obligation_count": probe_unmet_obligation_count,
}
PROBE_SPECS = SPECS


def probe_match(
    match_dir: str | Path,
    probes: Iterable[str] | None = None,
    *,
    data: ProbeData | None = None,
) -> dict:
    """Measure every selected probe of one match; never raises per probe."""
    selected = list(probes) if probes is not None else list(PROBES)
    unknown = [name for name in selected if name not in PROBES]
    if unknown:
        raise ValueError(f"unknown probe(s): {', '.join(unknown)}")
    data = data if data is not None else load_match_inputs(match_dir)
    results: list[ProbeResult] = []
    for name in selected:
        try:
            results.append(PROBES[name](data))
        except Exception as exc:  # noqa: BLE001 - one probe must not kill the report
            spec = PROBE_SPECS[name]
            results.append(
                ProbeResult(
                    name, None, spec.unit, "missing", {"error": f"{type(exc).__name__}: {exc}"}
                )
            )
    return probe_report(results, data)


def probe_report(results: Iterable[ProbeResult], data: ProbeData | None = None) -> dict:
    results = list(results)
    return {
        "format": 1,
        "match": data.match if data is not None else "",
        "generated": datetime.now().isoformat(timespec="seconds"),
        "turn": data.last_turn if data is not None else None,
        "sources": dict(data.sources) if data is not None else {},
        "probes": [result.as_dict() for result in results],
        "errors": list(data.errors) if data is not None else [],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def render_table(report: dict) -> str:
    lines = [
        f"match: {report.get('match') or '-'}  turn: {report.get('turn')}",
        "",
        f"{'probe':30s} {'value':>10s}  {'unit':8s} source",
        f"{'-' * 30} {'-' * 10}  {'-' * 8} {'-' * 24}",
    ]
    for item in report.get("probes", []):
        value = item.get("value")
        lines.append(
            f"{item.get('probe', ''):30s} "
            f"{'-' if value is None else value:>10}  "
            f"{item.get('unit', ''):8s} {item.get('source', '')}"
        )
    if report.get("errors"):
        lines += ["", f"errors: {len(report['errors'])}"]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.pattern_probes",
        description=(
            "Measure the named behaviour probes of one arena match archive "
            "(turns/logs as directories or .tar.gz)."
        ),
    )
    parser.add_argument("match", nargs="?", type=Path, help="match archive directory")
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    parser.add_argument(
        "--json", action="store_true", help="print the JSON report instead of a table"
    )
    parser.add_argument(
        "--probes",
        default=None,
        help="comma-separated probe ids (default: every probe)",
    )
    parser.add_argument(
        "--list", action="store_true", help="list the probe registry and exit"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.list:
        for spec in PROBE_SPECS.values():
            print(f"{spec.probe:30s} {spec.unit:8s} {spec.source:16s} {spec.description}")
        return 0
    if args.match is None:
        print("error: a match directory is required", file=sys.stderr)
        return 2
    try:
        selected = (
            [item.strip() for item in args.probes.split(",") if item.strip()]
            if args.probes
            else None
        )
        report = probe_match(args.match, selected)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_table(report))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
