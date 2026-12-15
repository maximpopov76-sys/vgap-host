#!/usr/bin/env python3
"""Deterministic replay of the bot decisions of an archived arena match.

An arena archive keeps every turn's RSTs (and the TRNs the bot produced) in
``turns.tar.gz`` plus the static client inputs in ``vpa/``.  The bot is
stateless apart from the ``.mp_player-*`` books next to the RST and it uses
no randomness, so feeding the archived RSTs back to it reproduces its
decisions without PHost.  This tool does exactly that:

* unpack the needed RSTs/TRNs and static inputs into a scratch directory
  (never into the archive),
* run ``python -m vgap_bot play`` for every turn of the selected races with
  the same entry point and ``PYTHONPATH`` the arena uses, keeping the state
  books isolated inside the output directory,
* store the decisions and the TRN commands of every recorded turn,
* write ``replay.json``/``replay.md`` with input hashes, the bot hash and the
  per-turn digests,
* compare two replays (``--diff``) or a replay against a golden baseline
  (``--check``).

The state books are replayed from turn 1 by default (``--warmup``) even when
only turns 43-50 are recorded: parking, roles, waypoints, the repeat book and
the intent ledger (``.mp_player-intents-<race>.json``) carry decisions across
turns, so a cold start at turn 43 would not reproduce the same behaviour.
``--no-warmup`` starts cold and is meant for quick smoke runs, not for golden
comparisons.

Usage::

    python -m bots.tools.bot_replay \
        --match arena/matches/s6004-t50-self-r1-11-std \
        --race all --from-turn 1 --to-turn 50 \
        --out /tmp/opencode/replay-s6004

    python -m bots.tools.bot_replay \
        --match arena/matches/s6004-t50-self-r1-11-std \
        --race 9 --from-turn 43 --to-turn 50 \
        --out /tmp/opencode/replay-r9 \
        --check arena/golden/s6004-r9-t43-50

    python -m bots.tools.bot_replay --diff /tmp/opencode/replay-before \
        /tmp/opencode/replay-after

Exit codes: ``0`` success / equal, ``1`` golden or diff mismatch, ``2``
error (missing archive, failed bot process, bad arguments).
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow ``python bots/tools/bot_replay.py``
    sys.path.insert(0, str(ROOT))

from vgap_bot import read_trn  # noqa: E402
from vgap_bot.batch import bot_command, find_file  # noqa: E402
from vgap_bot.decisions import COMMAND_NAMES  # noqa: E402

__all__ = [
    "BOT_INPUT_FILES",
    "DEFAULT_DIFF_LIMIT",
    "DEFAULT_SCRATCH",
    "INTENT_MODES",
    "REPLAY_FORMAT",
    "ReplayData",
    "ReplayError",
    "bot_fingerprint",
    "check_golden",
    "diff_results",
    "format_diff",
    "load_manifest",
    "load_result",
    "main",
    "normalize_commands",
    "normalize_decision",
    "parse_races",
    "replay_match",
    "resolve_intent_mode",
    "task_only_diff",
]

#: Format version of ``replay.json``/``expected.json``.
REPLAY_FORMAT = 1

#: TaskLedger rollout modes understood by ``vgap_bot`` (``VGAP_INTENT_MODE``).
INTENT_MODES = ("off", "shadow", "enforce")

#: Static inputs the bot may read from the RST's directory (see
#: ``run_match.BOT_SEAT_INPUT_FILES``); ``xyplan.dat`` is required.
BOT_INPUT_FILES = (
    "xyplan.dat",
    "pconfig.src",
    "hullspec.dat",
    "truehull.dat",
    "engspec.dat",
    "beamspec.dat",
    "torpspec.dat",
    "hullfunc.txt",
)

#: Where scratch data goes by default.  ``/tmp/opencode`` is the approved
#: external scratch directory on this machine, plain tmp elsewhere.
DEFAULT_SCRATCH = Path("/tmp/opencode") if Path("/tmp/opencode").is_dir() else (
    Path(tempfile.gettempdir())
)

#: Default number of detail entries per category shown by ``--diff``.
DEFAULT_DIFF_LIMIT = 20

_TURN_MEMBER = re.compile(
    r"^turns/t(\d+)/(rst|trn)/player(\d+)\.(rst|trn)$", re.IGNORECASE
)
_PRUNE_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache"}


class ReplayError(RuntimeError):
    """A replay cannot start or the bot failed."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _canonical(value) -> str:
    """Stable JSON text used for hashing and equality checks."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _tail(text: str, lines: int = 8) -> str:
    rows = (text or "").strip().splitlines()
    return "\n".join(rows[-lines:])


def _display_path(path: Path) -> str:
    """Path relative to the repository when possible, absolute otherwise."""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(Path(path).resolve())


def _short(value, limit: int = 70) -> str:
    text = value if isinstance(value, str) else _canonical(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------------------
# Bot fingerprint and archive scanning
# ---------------------------------------------------------------------------
def bot_fingerprint(package: Path = ROOT / "vgap_bot") -> dict:
    """Content hash of the bot package (sources and strategy profiles).

    The package has no version string of its own, so the hash doubles as
    the version of the replay: two replays made with the same hash ran the
    same code.
    """
    digest = hashlib.sha256()
    files = sorted(
        path
        for path in Path(package).rglob("*")
        if path.is_file()
        and path.suffix != ".pyc"
        and not any(part in _PRUNE_DIRS for part in path.parts)
    )
    for path in files:
        relative = path.relative_to(package).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    full = digest.hexdigest()
    return {"hash": full, "version": full[:12], "files": len(files)}


def scan_archive(source: Path) -> dict[int, dict[str, set[int]]]:
    """``turn -> {"rst": races, "trn": races}`` from a turns archive."""
    turns: dict[int, dict[str, set[int]]] = {}
    with tarfile.open(source) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            match = _TURN_MEMBER.match(member.name)
            if match is None:
                continue
            turn = int(match.group(1))
            kind = match.group(2).lower()
            suffix = match.group(4).lower()
            if kind != suffix:
                continue
            race = int(match.group(3))
            if not 1 <= race <= 11:
                continue
            turns.setdefault(turn, {"rst": set(), "trn": set()})[kind].add(race)
    return turns


def _extract_turns(
    source: Path, work: Path, turns: set[int], races: set[int]
) -> Path:
    """Extract the selected RST/TRN members under ``work/turns``."""
    selected = []
    with tarfile.open(source) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            match = _TURN_MEMBER.match(member.name)
            if match is None:
                continue
            if (
                int(match.group(1)) in turns
                and int(match.group(3)) in races
                and match.group(2).lower() == match.group(4).lower()
            ):
                selected.append(member)
        work.mkdir(parents=True, exist_ok=True)
        try:
            tar.extractall(work, members=selected, filter="data")
        except TypeError:  # Python < 3.12 without the filter keyword
            tar.extractall(work, members=selected)
    return work / "turns"


def _match_races(archive: Path) -> list[int] | None:
    """Races of the bot seat, from ``match.json`` when it is available."""
    path = archive / "match.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    races = (data.get("races") or {}).get("mp")
    if not races:
        return None
    return sorted({int(race) for race in races})


def parse_races(value) -> list[int] | None:
    """``None``/``"all"`` -> None; ``9``/``"4,7,9"``/``[9]`` -> sorted races."""
    if value is None:
        return None
    if isinstance(value, int):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        text = str(value).strip()
        if not text or text.lower() == "all":
            return None
        items = text.replace(";", ",").split(",")
    races = set()
    for item in items:
        try:
            race = int(str(item).strip())
        except ValueError as exc:
            raise ReplayError(f"bad race: {item!r}") from exc
        if not 1 <= race <= 11:
            raise ReplayError(f"race outside 1..11: {race}")
        races.add(race)
    return sorted(races)


# ---------------------------------------------------------------------------
# Output directory and static inputs
# ---------------------------------------------------------------------------
def prepare_out(
    out: Path,
    *,
    archive: Path | None = None,
    scratch: Path | None = None,
    force: bool = False,
) -> Path:
    """Create (and clean) the replay output directory.

    An existing directory is reused only when it is empty, holds a previous
    replay (``replay.json``) or ``force`` is set.  The match archive and the
    repository/scratch roots are never deleted.
    """
    out = Path(out).resolve()
    if archive is not None:
        archive = Path(archive).resolve()
        if out == archive or archive in out.parents:
            raise ReplayError(
                f"refusing to write the replay inside the match archive: {out}"
            )
        if out in archive.parents:
            raise ReplayError(
                f"refusing to write the replay above the match archive: {out}"
            )
    if out == ROOT or out in ROOT.parents:
        raise ReplayError(
            f"refusing to use the repository root as replay output: {out}"
        )
    if scratch is not None:
        scratch = Path(scratch).resolve()
        if out == scratch or out in scratch.parents:
            raise ReplayError(
                f"refusing to use the scratch root as replay output: {out}"
            )
    if out.exists():
        if not out.is_dir():
            raise ReplayError(f"replay output is not a directory: {out}")
        contents = list(out.iterdir())
        if contents and not (out / "replay.json").is_file() and not force:
            raise ReplayError(
                f"{out} exists and is not a replay directory (no replay.json); "
                "use --force to replace it"
            )
        shutil.rmtree(out)
    out.mkdir(parents=True)
    return out


def _stage_static(archive: Path, target: Path) -> dict[str, str]:
    """Copy the bot's static game inputs next to the RSTs; return hashes."""
    source = archive / "vpa"
    if not source.is_dir():
        raise ReplayError(
            f"{archive} has no vpa/ directory with the static game inputs "
            "(rebuild it with bots.tools.vpa_replay)"
        )
    xyplan = find_file(source, "xyplan.dat")
    if xyplan is None:
        raise ReplayError(f"missing xyplan.dat in {source}")
    target.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    for name in BOT_INPUT_FILES:
        found = find_file(source, name)
        if found is None:
            if name == "xyplan.dat":  # pragma: no cover - checked above
                raise ReplayError(f"missing {name} in {source}")
            continue
        destination = target / name
        shutil.copy2(found, destination)
        hashes[name] = _sha256_file(destination)
    fizz = find_file(source, "fizz.bin")
    if fizz is not None:
        shutil.copy2(fizz, target / "fizz.bin")
        hashes["fizz.bin"] = _sha256_file(target / "fizz.bin")
    return hashes


# ---------------------------------------------------------------------------
# Running the bot
# ---------------------------------------------------------------------------
def resolve_intent_mode(value=None, *, environ=None) -> str:
    """TaskLedger rollout mode: explicit value, then ``$VGAP_INTENT_MODE``.

    Returns one of :data:`INTENT_MODES` (``off`` when neither is set).  An
    unknown value is an error instead of the bot's silent fallback to
    ``off``: a replay must never compare two different modes by accident.
    ``environ`` is injectable for tests.
    """
    source = os.environ if environ is None else environ
    for candidate in (value, source.get("VGAP_INTENT_MODE")):
        text = str(candidate or "").strip().lower()
        if not text:
            continue
        if text not in INTENT_MODES:
            raise ReplayError(
                f"unknown intent mode {text!r}: expected one of "
                f"{', '.join(INTENT_MODES)}"
            )
        return text
    return "off"


def _bot_env(cache_dir: Path, *, intent_mode: str = "off") -> dict[str, str]:
    """Environment of one bot process, mirroring ``run_match._bot_env``."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    env.setdefault("PYTHONUNBUFFERED", "1")
    # The replay must be reproducible even if the bot ever iterated a set of
    # strings: a fixed hash seed removes the interpreter's per-process salt.
    env["PYTHONHASHSEED"] = "0"
    env["XDG_CACHE_HOME"] = str(cache_dir)
    # Pin the ledger mode of every child process: the replay result must not
    # depend on what the surrounding shell exported.
    env["VGAP_INTENT_MODE"] = intent_mode
    return env


def _run_bot(command: list[str], *, env: dict[str, str], timeout: float):
    started = time.monotonic()
    try:
        process = subprocess.run(  # noqa: S603 - fixed local command
            command,
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReplayError(
            f"vgap_bot timed out after {timeout:.0f}s: {' '.join(command)}"
        ) from exc
    except OSError as exc:
        raise ReplayError(f"cannot run vgap_bot: {exc}") from exc
    return process.returncode, process.stdout or "", time.monotonic() - started


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------
#: Decision fields that change between two identical runs.
VOLATILE_DECISION_FIELDS = ("timestamp", "decision_id")


def normalize_decision(record: dict) -> dict:
    """A decision without the volatile fields (timestamp, sequence id)."""
    return {
        key: value
        for key, value in record.items()
        if key not in VOLATILE_DECISION_FIELDS
    }


def normalize_commands(trn) -> list[dict]:
    """TRN commands grouped per target, targets sorted.

    Commands of different ships are independent, so their relative order
    is not part of the result.  Commands of one target keep their order:
    PHost applies them sequentially.
    """
    groups: dict[int, list[dict]] = {}
    for command in trn.commands:
        code = int(command.code)
        groups.setdefault(int(command.target_id), []).append(
            {
                "target": int(command.target_id),
                "code": code,
                "name": COMMAND_NAMES.get(code, f"code_{code:02x}"),
                "payload": command.payload.hex(),
                "params": command.params,
                "long_param": command.long_param,
            }
        )
    normalized: list[dict] = []
    for target in sorted(groups):
        for index, item in enumerate(groups[target]):
            item["index"] = index
            normalized.append(item)
    return normalized


def _digest_decisions(records: list[dict]) -> str:
    digest = hashlib.sha256()
    for record in records:
        digest.update(_canonical(record).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _digest_commands(commands: list[dict]) -> str:
    return hashlib.sha256(_canonical(commands).encode("utf-8")).hexdigest()


@dataclass
class ReplayData:
    """A replay: metadata plus the normalised records per turn and race."""

    meta: dict
    records: dict[int, dict[int, dict]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------
def replay_match(
    archive: Path,
    *,
    races=None,
    from_turn: int = 1,
    to_turn: int | None = None,
    warmup: bool = True,
    out: Path,
    timeout: float = 600.0,
    force: bool = False,
    keep_work: bool = False,
    scratch: Path | None = None,
    intent_mode: str | None = None,
    log=None,
) -> ReplayData:
    """Replay the archived turns through the bot and write the result.

    *intent_mode* is the TaskLedger rollout mode (``off``/``shadow``/
    ``enforce``).  ``None`` falls back to ``$VGAP_INTENT_MODE`` and then
    ``off``; the resolved mode is pinned in the child environment and
    recorded in ``replay.json``.
    """
    intent_mode = resolve_intent_mode(intent_mode)
    log = log or (lambda message: print(message, flush=True))
    archive = Path(archive)
    if not archive.is_dir():
        raise ReplayError(f"match archive not found: {archive}")
    source = archive / "turns.tar.gz"
    if not source.is_file():
        raise ReplayError(f"match archive has no turns.tar.gz: {archive}")

    available = scan_archive(source)
    if not available:
        raise ReplayError(f"turns.tar.gz has no turn directories: {source}")
    last_turn = max(available)
    try:
        from_turn = int(from_turn)
        to_turn = last_turn if to_turn is None else int(to_turn)
    except (TypeError, ValueError) as exc:
        raise ReplayError(f"bad turn range: {from_turn}..{to_turn}") from exc
    if from_turn < 1:
        raise ReplayError(f"--from-turn must be >= 1, got {from_turn}")
    if to_turn < from_turn:
        raise ReplayError(f"empty turn range: {from_turn}..{to_turn}")
    if to_turn > last_turn:
        raise ReplayError(
            f"turn {to_turn} is not in the archive (last saved turn is {last_turn})"
        )

    selected = parse_races(races)
    if selected is None:
        selected = _match_races(archive) or sorted(
            available.get(from_turn, {}).get("rst")
            or available[min(available)]["rst"]
        )
    if not selected:
        raise ReplayError("no races selected")

    seat_races = _match_races(archive) or sorted(
        {race for turn in available.values() for race in turn["rst"]}
    )
    allies = (
        ",".join(str(race) for race in seat_races) if len(seat_races) < 11 else None
    )

    start = 1 if warmup else from_turn
    for turn in range(start, to_turn + 1):
        for race in selected:
            if race not in available.get(turn, {}).get("rst", set()):
                raise ReplayError(
                    f"archive has no RST for race {race} at turn {turn} "
                    f"(needed for the replay{' warm-up' if start < from_turn else ''})"
                )

    out = prepare_out(out, archive=archive, scratch=scratch, force=force)
    work = out / "work"
    turns_dir = _extract_turns(
        source, work, set(range(start, to_turn + 1)), set(selected)
    )
    state = out / "state" / "in"
    state.mkdir(parents=True)
    static_hashes = _stage_static(archive, state)
    fizz = state / "fizz.bin"
    fizz_path = fizz if fizz.is_file() else None
    cache = out / "cache"
    cache.mkdir()
    env = _bot_env(cache, intent_mode=intent_mode)

    fingerprint = bot_fingerprint()
    meta = {
        "format": REPLAY_FORMAT,
        "tool": "bots.tools.bot_replay",
        "intent_mode": intent_mode,
        "match": archive.name,
        "archive": _display_path(archive),
        "races": selected,
        "seat_races": seat_races,
        "allies": [int(race) for race in allies.split(",")] if allies else [],
        "turns": {"from": from_turn, "to": to_turn, "warmup_from": start},
        "bot": fingerprint,
        "inputs": {
            "turns_sha256": _sha256_file(source),
            "static": static_hashes,
        },
        "counts": {"decisions": 0, "commands": 0},
        "turn_records": [],
        "errors": [],
    }
    records: dict[int, dict[int, dict]] = {}
    totals = {"decisions": 0, "commands": 0}
    try:
        for turn in range(start, to_turn + 1):
            turn_input = turns_dir / f"t{turn:03d}"
            recorded = turn >= from_turn
            for race in selected:
                shutil.copy2(
                    turn_input / "rst" / f"player{race}.rst",
                    state / f"player{race}.rst",
                )
            for race in selected:
                rst = state / f"player{race}.rst"
                if recorded:
                    trn_path = out / "trn" / f"turn{turn:03d}" / f"player{race}.trn"
                    decisions_dir = out / "raw-decisions" / f"turn{turn:03d}"
                else:
                    trn_path = work / "warmup" / f"player{race}.trn"
                    decisions_dir = work / "warmup-decisions"
                trn_path.parent.mkdir(parents=True, exist_ok=True)
                if decisions_dir.exists():
                    shutil.rmtree(decisions_dir)
                decisions_dir.mkdir(parents=True)
                command = bot_command(sys.executable, rst, trn_path, fizz_path)
                command += ["--decisions-dir", str(decisions_dir)]
                if allies:
                    command += ["--allies", allies]
                code, output, _seconds = _run_bot(
                    command, env=env, timeout=timeout
                )
                if code != 0:
                    raise ReplayError(
                        f"vgap_bot failed for race {race} at turn {turn} "
                        f"(rc={code}):\n{_tail(output, 8)}"
                    )
                if not recorded:
                    continue
                trn = read_trn(trn_path)
                decisions = _read_raw_decisions(decisions_dir, turn, race)
                commands = normalize_commands(trn)
                records.setdefault(turn, {})[race] = {
                    "decisions": decisions,
                    "commands": commands,
                }
                meta["turn_records"].append(
                    {
                        "turn": turn,
                        "race": race,
                        "decisions": len(decisions),
                        "commands": len(commands),
                        "decisions_sha256": _digest_decisions(decisions),
                        "commands_sha256": _digest_commands(commands),
                    }
                )
                totals["decisions"] += len(decisions)
                totals["commands"] += len(commands)
                _save_records(out, turn, race, decisions, commands)
                log(
                    f"race {race:2d} turn {turn:3d}: "
                    f"{len(commands)} commands, {len(decisions)} decisions"
                )
    except ReplayError as exc:
        meta["counts"] = totals
        meta["errors"].append(str(exc))
        _write_outputs(out, meta)
        raise
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)

    meta["counts"] = totals
    _write_outputs(out, meta)
    log(
        f"replayed {meta['match']}: {len(meta['turn_records'])} record(s), "
        f"{totals['decisions']} decisions, {totals['commands']} commands"
    )
    return ReplayData(meta=meta, records=records)


def _read_raw_decisions(directory: Path, turn: int, race: int) -> list[dict]:
    """Normalised decisions of one race from the bot's own log files."""
    files = sorted(Path(directory).rglob(f"race{race}.jsonl"))
    if not files:
        raise ReplayError(
            f"bot wrote no decision log for race {race} at turn {turn} "
            f"under {directory}"
        )
    records: list[dict] = []
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(normalize_decision(json.loads(line)))
    return records


def _save_records(
    out: Path,
    turn: int,
    race: int,
    decisions: list[dict],
    commands: list[dict],
) -> None:
    decisions_path = out / "decisions" / f"turn{turn:03d}" / f"race{race}.jsonl"
    decisions_path.parent.mkdir(parents=True, exist_ok=True)
    decisions_path.write_text(
        "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
            for record in decisions
        ),
        encoding="utf-8",
    )
    commands_path = out / "commands" / f"turn{turn:03d}" / f"race{race}.json"
    commands_path.parent.mkdir(parents=True, exist_ok=True)
    commands_path.write_text(
        json.dumps(commands, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_outputs(out: Path, meta: dict) -> None:
    (out / "replay.json").write_text(
        json.dumps(meta, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    (out / "replay.md").write_text(_render_markdown(meta), encoding="utf-8")


def _render_markdown(meta: dict) -> str:
    turns = meta["turns"]
    lines = [
        f"# Replay {meta['match']}",
        "",
        f"- races: {', '.join(str(race) for race in meta['races'])}",
        f"- recorded turns: {turns['from']}..{turns['to']}",
        f"- state warm-up from turn: {turns['warmup_from']}",
        f"- intent mode: {meta.get('intent_mode', 'off')}",
        f"- bot: {meta['bot']['version']} ({meta['bot']['hash']})",
        f"- turns.tar.gz: {meta['inputs']['turns_sha256']}",
        f"- decisions: {meta['counts']['decisions']}",
        f"- commands: {meta['counts']['commands']}",
        f"- errors: {len(meta['errors'])}",
        "",
        "| Turn | Race | Decisions | Commands | Decisions sha256 | Commands sha256 |",
        "|---:|---:|---:|---:|---|---|",
    ]
    for record in meta["turn_records"]:
        lines.append(
            f"| {record['turn']} | {record['race']} | {record['decisions']} | "
            f"{record['commands']} | `{record['decisions_sha256'][:16]}` | "
            f"`{record['commands_sha256'][:16]}` |"
        )
    if meta["errors"]:
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {error}" for error in meta["errors"])
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Golden manifests and comparisons
# ---------------------------------------------------------------------------
def load_manifest(directory: Path) -> dict:
    path = Path(directory) / "manifest.json"
    if not path.is_file():
        raise ReplayError(f"golden manifest not found: {path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ReplayError(f"bad golden manifest {path}: {exc}") from exc
    if manifest.get("format") != REPLAY_FORMAT:
        raise ReplayError(
            f"unsupported golden manifest format: {manifest.get('format')!r}"
        )
    if not manifest.get("match"):
        raise ReplayError(f"golden manifest has no match: {path}")
    return manifest


def _expected_path(directory: Path, manifest: dict) -> Path:
    return Path(directory) / manifest.get("expected", "expected.json")


def load_expected(directory: Path, manifest: dict | None = None) -> dict:
    manifest = manifest or load_manifest(directory)
    path = _expected_path(directory, manifest)
    if not path.is_file():
        raise ReplayError(f"golden expectations not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ReplayError(f"bad golden expectations {path}: {exc}") from exc


def expected_from(meta: dict, *, name: str | None = None) -> dict:
    """The golden payload of a finished replay (hashes and counts only)."""
    return {
        "format": REPLAY_FORMAT,
        "name": name or meta["match"],
        "kind": "regression-baseline",
        "note": (
            "Captures the behaviour of one bot build for regression; it is "
            "not a reference for correct play."
        ),
        "turns": meta["turn_records"],
        "totals": {
            "decisions": meta["counts"]["decisions"],
            "commands": meta["counts"]["commands"],
        },
    }


def check_golden(expected: dict, actual: dict) -> list[str]:
    """Human-readable differences between golden and replay metadata."""
    problems: list[str] = []

    def index(records):
        return {
            (int(record["turn"]), int(record["race"])): record
            for record in records
        }

    wanted = index(expected.get("turns", []))
    got = index(actual.get("turn_records", []))
    for key in sorted(set(wanted) | set(got)):
        turn, race = key
        if key not in got:
            problems.append(f"turn {turn} race {race}: missing from replay")
            continue
        if key not in wanted:
            problems.append(f"turn {turn} race {race}: not in golden")
            continue
        for name in ("decisions", "commands", "decisions_sha256", "commands_sha256"):
            if wanted[key].get(name) != got[key].get(name):
                problems.append(
                    f"turn {turn} race {race}: {name} "
                    f"{wanted[key].get(name)} -> {got[key].get(name)}"
                )
    totals = expected.get("totals") or {}
    actual_totals = actual.get("counts") or {}
    for name in ("decisions", "commands"):
        if name in totals and totals[name] != actual_totals.get(name):
            problems.append(
                f"total {name}: {totals[name]} -> {actual_totals.get(name)}"
            )
    return problems


def load_result(path: Path) -> ReplayData:
    """Read a replay written by :func:`replay_match` back from disk."""
    path = Path(path)
    base = path if path.is_dir() else path.parent
    meta_path = base / "replay.json"
    if not meta_path.is_file():
        raise ReplayError(f"no replay.json in {base}")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ReplayError(f"bad replay.json in {base}: {exc}") from exc
    records: dict[int, dict[int, dict]] = {}
    for entry in meta.get("turn_records", []):
        turn = int(entry["turn"])
        race = int(entry["race"])
        decisions_path = base / "decisions" / f"turn{turn:03d}" / f"race{race}.jsonl"
        commands_path = base / "commands" / f"turn{turn:03d}" / f"race{race}.json"
        if not decisions_path.is_file() or not commands_path.is_file():
            raise ReplayError(
                f"replay {base} is missing the records of turn {turn} race {race}"
            )
        decisions = [
            json.loads(line)
            for line in decisions_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        commands = json.loads(commands_path.read_text(encoding="utf-8"))
        records.setdefault(turn, {})[race] = {
            "decisions": decisions,
            "commands": commands,
        }
    return ReplayData(meta=meta, records=records)


def _decision_key(record: dict) -> tuple:
    actor = record.get("actor") or {}
    command = record.get("command") or {}
    return (
        int(record.get("turn", 0)),
        int(record.get("race", 0)),
        str(actor.get("kind", "")),
        actor.get("id"),
        command.get("code"),
        str(command.get("name", "")),
    )


def _decision_label(record: dict) -> str:
    actor = record.get("actor") or {}
    command = record.get("command") or {}
    return (
        f"{actor.get('kind', '?')} {actor.get('id', '?')} "
        f"${int(command.get('code', 0)):02X} {command.get('name', '?')}"
    )


def _command_label(command: dict) -> str:
    return (
        f"target {command.get('target')} "
        f"${int(command.get('code', 0)):02X} {command.get('name', '?')}"
    )


def _command_signature(command: dict) -> tuple:
    return (command.get("code"), command.get("payload"))


def _diff_decisions(old: list[dict], new: list[dict]) -> dict:
    def index(records):
        seen: dict[tuple, int] = {}
        indexed = {}
        for record in records:
            base = _decision_key(record)
            occurrence = seen.get(base, 0)
            seen[base] = occurrence + 1
            indexed[base + (occurrence,)] = record
        return indexed

    left = index(old)
    right = index(new)
    added = [right[key] for key in sorted(right.keys() - left.keys(), key=repr)]
    removed = [left[key] for key in sorted(left.keys() - right.keys(), key=repr)]
    changed = []
    for key in sorted(left.keys() & right.keys(), key=repr):
        before, after = left[key], right[key]
        if _canonical(before) == _canonical(after):
            continue
        fields = [
            name
            for name in sorted(set(before) | set(after))
            if before.get(name) != after.get(name)
        ]
        changed.append({"a": before, "b": after, "fields": fields})
    return {"added": added, "removed": removed, "changed": changed}


def _diff_commands(old: list[dict], new: list[dict]) -> dict:
    def group(commands):
        grouped: dict[int, list[dict]] = {}
        for command in commands:
            grouped.setdefault(int(command.get("target", 0)), []).append(command)
        return grouped

    left = group(old)
    right = group(new)
    added: list[dict] = []
    removed: list[dict] = []
    changed: list[dict] = []
    for target in sorted(set(left) | set(right)):
        before = left.get(target, [])
        after = right.get(target, [])
        matcher = difflib.SequenceMatcher(
            a=[_command_signature(item) for item in before],
            b=[_command_signature(item) for item in after],
            autojunk=False,
        )
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            if tag == "replace":
                pairs = min(i2 - i1, j2 - j1)
                for offset in range(pairs):
                    changed.append({"a": before[i1 + offset], "b": after[j1 + offset]})
                removed.extend(before[i1 + pairs : i2])
                added.extend(after[j1 + pairs : j2])
            elif tag == "delete":
                removed.extend(before[i1:i2])
            else:
                added.extend(after[j1:j2])
    return {"added": added, "removed": removed, "changed": changed}


def diff_results(left: ReplayData, right: ReplayData) -> dict:
    """Structured diff of two replays (order of independent commands ignored)."""
    report: dict = {"identical": True, "metadata": {}, "turns": {}}
    for name in ("match", "races", "turns", "bot", "inputs"):
        if left.meta.get(name) != right.meta.get(name):
            report["metadata"][name] = (left.meta.get(name), right.meta.get(name))
    # Replays written before the intent ledger existed have no mode: read
    # them as ``off`` so an old baseline still diffs cleanly against a new
    # off replay.
    before_mode = str(left.meta.get("intent_mode") or "off")
    after_mode = str(right.meta.get("intent_mode") or "off")
    if before_mode != after_mode:
        report["metadata"]["intent_mode"] = (before_mode, after_mode)
    for turn in sorted(set(left.records) | set(right.records)):
        races = sorted(
            set(left.records.get(turn, {})) | set(right.records.get(turn, {}))
        )
        for race in races:
            before = left.records.get(turn, {}).get(
                race, {"decisions": [], "commands": []}
            )
            after = right.records.get(turn, {}).get(
                race, {"decisions": [], "commands": []}
            )
            decisions = _diff_decisions(before["decisions"], after["decisions"])
            commands = _diff_commands(before["commands"], after["commands"])
            if any(decisions.values()) or any(commands.values()):
                report["turns"].setdefault(str(turn), {})[str(race)] = {
                    "decisions": decisions,
                    "commands": commands,
                }
    report["identical"] = not report["turns"]
    return report


def task_only_diff(report: dict) -> bool:
    """True when a diff differs only by the ``task`` field of decisions.

    ``Decision.task`` is kept in the normalised records (it is real ledger
    metadata, not a volatile value like ``timestamp``), so a shadow replay
    against an ``off`` replay shows up as *changed* decisions with the
    single field ``task`` and identical commands.  This helper recognises
    exactly that shape; it returns False for added/removed decisions,
    command changes, metadata changes or any other decision field.  The
    ``intent_mode`` metadata difference between an off and a shadow replay
    is the one allowed exception: it explains the task field.
    """
    unexpected = set(report.get("metadata") or ()) - {"intent_mode"}
    if unexpected:
        return False
    for races in (report.get("turns") or {}).values():
        for data in races.values():
            decisions = data.get("decisions") or {}
            commands = data.get("commands") or {}
            if decisions.get("added") or decisions.get("removed"):
                return False
            if any(
                commands.get(name) for name in ("added", "removed", "changed")
            ):
                return False
            for entry in decisions.get("changed") or []:
                fields = set(entry.get("fields") or ())
                if not fields or fields - {"task"}:
                    return False
    return True


def _format_changed_decision(entry: dict) -> list[str]:
    before, after = entry["a"], entry["b"]
    lines = [f"    ~ [{_decision_label(before)}]"]
    for name in entry["fields"][:3]:
        lines.append(
            f"        {name}: {_short(before.get(name), 60)} -> "
            f"{_short(after.get(name), 60)}"
        )
    if len(entry["fields"]) > 3:
        lines.append(f"        ... and {len(entry['fields']) - 3} more field(s)")
    return lines


def _command_value(command: dict) -> str:
    """Readable payload of a command for the diff detail lines."""
    params = command.get("params") or []
    payload = command.get("payload") or ""
    return f"params={params} payload={payload}"


def _record_summary(record: dict, kind: str) -> str:
    if kind == "decisions":
        return record.get("summary") or record.get("reason") or ""
    return _command_value(record)


def _format_diff_kind(kind: str, data: dict, limit: int) -> list[str]:
    added, removed, changed = data["added"], data["removed"], data["changed"]
    lines = [f"  {kind}: +{len(added)} -{len(removed)} ~{len(changed)}"]
    shown = 0
    for sign, records in (("+", added), ("-", removed)):
        for record in records:
            if shown >= limit:
                break
            label = (
                _decision_label(record)
                if kind == "decisions"
                else _command_label(record)
            )
            lines.append(
                f"    {sign} [{label}] {_short(_record_summary(record, kind), 60)}"
            )
            shown += 1
    for entry in changed:
        if shown >= limit:
            break
        if kind == "decisions":
            lines.extend(_format_changed_decision(entry))
        else:
            before, after = entry["a"], entry["b"]
            if before.get("params") != after.get("params"):
                old = _short(before.get("params"))
                new = _short(after.get("params"))
            else:
                old = f"payload {before.get('payload')}"
                new = f"payload {after.get('payload')}"
            lines.append(f"    ~ [{_command_label(before)}] {old} -> {new}")
        shown += 1
    remaining = len(added) + len(removed) + len(changed) - shown
    if remaining > 0:
        lines.append(f"    ... and {remaining} more")
    return lines


def format_diff(report: dict, *, limit: int = DEFAULT_DIFF_LIMIT) -> str:
    """Render a :func:`diff_results` report as text."""
    lines = ["replay diff"]
    for name, (before, after) in report["metadata"].items():
        lines.append(f"  {name}: {_short(before)} -> {_short(after)}")
    if not report["turns"]:
        lines.append("no behavioural differences")
        return "\n".join(lines)
    for turn in sorted(report["turns"], key=int):
        for race in sorted(report["turns"][turn], key=int):
            lines.append(f"turn {turn} race {race}:")
            data = report["turns"][turn][race]
            for kind in ("decisions", "commands"):
                lines.extend(_format_diff_kind(kind, data[kind], limit))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.bot_replay",
        description=(
            "Replay archived arena turns through vgap_bot without PHost and "
            "compare the decisions/TRN commands."
        ),
    )
    parser.add_argument("--match", type=Path, help="match archive directory")
    parser.add_argument(
        "--race",
        help='race number, comma list or "all" (default: all)',
    )
    parser.add_argument(
        "--intent-mode",
        choices=INTENT_MODES,
        help=(
            "TaskLedger rollout mode passed to the bot as VGAP_INTENT_MODE "
            "(default: the golden manifest's intent_mode, $VGAP_INTENT_MODE "
            "or off)"
        ),
    )
    parser.add_argument("--from-turn", type=int, help="first recorded turn")
    parser.add_argument("--to-turn", type=int, help="last recorded turn")
    parser.add_argument(
        "--out",
        type=Path,
        help="output directory (default with --check: a temporary directory)",
    )
    parser.add_argument(
        "--check", type=Path, help="golden scenario directory (manifest.json)"
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="with --check: rewrite expected.json from this replay",
    )
    parser.add_argument(
        "--diff",
        nargs=2,
        type=Path,
        metavar=("A", "B"),
        help="compare two replay output directories",
    )
    parser.add_argument(
        "--scratch",
        type=Path,
        default=DEFAULT_SCRATCH,
        help=f"scratch root for temporary replays (default: {DEFAULT_SCRATCH})",
    )
    parser.add_argument(
        "--warmup",
        dest="warmup",
        action="store_true",
        default=None,
        help="replay the state books from turn 1 (default)",
    )
    parser.add_argument(
        "--no-warmup",
        dest="warmup",
        action="store_false",
        help="start cold at --from-turn (quick smoke runs only)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="timeout of one bot process in seconds (default: 600)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace a non-replay output directory",
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="keep the unpacked RSTs and warm-up TRNs in out/work",
    )
    parser.add_argument(
        "--diff-limit",
        type=int,
        default=DEFAULT_DIFF_LIMIT,
        help=(
            "detail entries per diff category "
            f"(default: {DEFAULT_DIFF_LIMIT})"
        ),
    )
    return parser


def _temporary_out(scratch: Path) -> Path:
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="replay-", dir=scratch))


def _run_check(args) -> int:
    manifest = load_manifest(args.check)
    archive = args.match
    if archive is None:
        archive = Path(manifest["match"])
        if not archive.is_absolute():
            archive = ROOT / archive
    if not Path(archive).is_dir() and not args.update:
        print(f"skip: match archive not available: {archive}")
        return 0
    races = args.race if args.race is not None else manifest.get("race", "all")
    from_turn = (
        args.from_turn if args.from_turn is not None else manifest.get("from_turn", 1)
    )
    to_turn = args.to_turn if args.to_turn is not None else manifest.get("to_turn")
    warmup = args.warmup if args.warmup is not None else manifest.get("warmup", True)
    # CLI > manifest > $VGAP_INTENT_MODE > off (resolved in replay_match).
    intent_mode = args.intent_mode
    if intent_mode is None:
        intent_mode = manifest.get("intent_mode")

    temporary = None
    out = args.out
    if out is None:
        temporary = _temporary_out(args.scratch)
        out = temporary
    try:
        result = replay_match(
            Path(archive),
            races=races,
            from_turn=from_turn,
            to_turn=to_turn,
            warmup=warmup,
            out=out,
            timeout=args.timeout,
            force=args.force,
            keep_work=args.keep_work,
            scratch=args.scratch,
            intent_mode=intent_mode,
        )
        if args.update:
            expected_path = _expected_path(args.check, manifest)
            expected_path.parent.mkdir(parents=True, exist_ok=True)
            expected_path.write_text(
                json.dumps(
                    expected_from(result.meta, name=manifest.get("name")),
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            print(f"wrote {expected_path}")
            return 0
        problems = check_golden(load_expected(args.check, manifest), result.meta)
        if problems:
            print(f"golden {args.check}: MISMATCH")
            for problem in problems:
                print(f"  {problem}")
            print(
                "  (diagnose with --diff against a replay made from the "
                "golden build, or refresh with --update if the change is intended)"
            )
            return 1
        print(
            f"golden {args.check}: OK "
            f"({len(result.meta['turn_records'])} turn record(s), "
            f"{result.meta['counts']['decisions']} decisions, "
            f"{result.meta['counts']['commands']} commands)"
        )
        return 0
    finally:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)


def _run_replay(args) -> int:
    if args.match is None:
        raise ReplayError("--match is required (or use --check/--diff)")
    if args.out is None:
        raise ReplayError("--out is required for a replay")
    replay_match(
        args.match,
        races=args.race,
        from_turn=args.from_turn if args.from_turn is not None else 1,
        to_turn=args.to_turn,
        warmup=True if args.warmup is None else args.warmup,
        out=args.out,
        timeout=args.timeout,
        force=args.force,
        keep_work=args.keep_work,
        scratch=args.scratch,
        intent_mode=args.intent_mode,
    )
    return 0


def _run_diff(args) -> int:
    left = load_result(args.diff[0])
    right = load_result(args.diff[1])
    report = diff_results(left, right)
    print(format_diff(report, limit=args.diff_limit))
    return 0 if report["identical"] else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.diff and (args.match or args.check):
        print(
            "error: --diff cannot be combined with --match/--check",
            file=sys.stderr,
        )
        return 2
    if args.update and not args.check:
        print("error: --update needs --check", file=sys.stderr)
        return 2
    try:
        if args.diff:
            return _run_diff(args)
        if args.check:
            return _run_check(args)
        return _run_replay(args)
    except ReplayError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
