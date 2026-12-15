#!/usr/bin/env python3
"""Run G1 for many turns with bots and keep the VPA client database fresh.

Each turn does four things:

1. every race 2..11 with a ``playerN.rst`` is played by ``vgap_bot`` (ship
   builds stay enabled: PBP does not block them in this game);
2. the footer tokens of all ``player*.trn`` in the game directory are aligned
   (the bot writes a zero token, the human VPA client its own; PHost silently
   skips ship movement for the whole turn when they differ), then PHost
   resolves exactly one turn (the turn counter must advance by one) and
   ``host.log`` is scanned for Red Alert / ignored-turn / invalid-build
   markers;
3. all fresh ``playerN.rst`` files are copied into the client directory;
4. ``VPA N <client> /B`` unpacks each RST into the client VPA database in the
   order 2..11 and finally race 1, because VPA merges the GEN files of all
   races into the database of the race it runs for; the generated
   ``PLAYERn.TRN`` files are moved to ``<client>/TRN-SNAPSHOT/turnNNN/`` so
   they do not confuse the panel watcher; every ``VPA<N>.DB`` is then
   reopened and its last turn must equal the host turn, and ``VPA1.DB`` must
   hold at least one ``PLAN`` record per race that had an RST.

The user's original ``PLAYER1.TRN`` is saved before the first ``/B``.
``--reset`` archives the old snapshot and databases and starts a new series.

Only the standard library, subprocess and the project's ``bots.tools.vpadb``
reader are used.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The shared helpers are re-exported under their old names: the tests (and
# any external caller of this script) still address them as runner.*.
from vgap_bot.batch import (  # noqa: E402, F401
    SNAPSHOT_DIR,
    align_game_trn_tokens,
    _decode_password,
    _normalize_password_field,
    bot_command,
    find_file,
    normalize_client_passwords,
    preserve_original_player1,
    race_from_rst,
    read_turn_number,
    rst_files,
    run_command,
    sync_rst_to_client as _sync_rst_to_client,
    tail,
    turn_planet_count,
    verify_client_db,
    verify_merged_client_db,
    vpa_command,
    vpa_db_files,
    vpa_race_order,
    vpa_races,
)
from vgap_bot.batch import refresh_client_db as _refresh_client_db  # noqa: E402

DEFAULT_GAME = ROOT / "games" / "G1"
DEFAULT_CLIENT = ROOT / "clients" / "PL1_G1"
DEFAULT_VPA = ROOT / "VPA"
BACKUPS = ROOT / "backups"
DRYRUN_ROOT = Path("/tmp/opencode/g1_dryrun")

BOT_RACES = tuple(range(2, 12))
STATE_FILE = "runner-state.json"

HOST_LOG_MARKERS = (
    "Red Alert",
    "Turn ignored",
    "Invalid ship build",
    "without hulls",
)


# ---------------------------------------------------------------------------
# File helpers (shared with the web panel: see ``vgap_bot.batch``)
# ---------------------------------------------------------------------------
def bot_races(game_dir: str | Path) -> list[int]:
    """Races the bot plays: 2..11, only when their RST exists."""
    available = rst_files(game_dir)
    return [race for race in BOT_RACES if race in available]


def python_executable() -> Path:
    venv = ROOT / ".venv" / "bin" / "python"
    return venv if venv.exists() else Path(sys.executable)


# ---------------------------------------------------------------------------
# Commands (kept as pure functions so the tests can inspect them)
# ---------------------------------------------------------------------------
def phost_command(
    python: str | Path,
    game_dir: str | Path,
    *,
    turns: int = 1,
    log_file: str | Path | None = None,
) -> list[str]:
    command = [str(python), "-m", "vgap_host"]
    if log_file is not None:
        command += ["--log", str(log_file)]
    command += ["run-turns", "--dir", str(game_dir), "--turns", str(turns)]
    return command


# ---------------------------------------------------------------------------
# Subprocess helper (shared with the web panel: see ``vgap_bot.batch``)
# ---------------------------------------------------------------------------
def _race_in_line(line: str) -> int | None:
    match = re.search(r"(?i)(?:player|race)\s*#?\s*(\d{1,2})", line)
    return int(match.group(1)) if match else None


def scan_host_log(
    text: str, markers: tuple[str, ...] = HOST_LOG_MARKERS
) -> list[dict]:
    """Find suspicious PHost messages and guess the race from the context."""
    lines = (text or "").splitlines()
    findings: list[dict] = []
    seen: set[tuple[str, int | None, str]] = set()
    for index, line in enumerate(lines):
        lowered = line.lower()
        marker = next((m for m in markers if m.lower() in lowered), None)
        if marker is None:
            continue
        context = lines[max(0, index - 3) : index + 2]
        # The line itself is the most reliable source ("player6.trn ..."),
        # the surrounding lines only help for messages like "at base 273".
        race = _race_in_line(line)
        if race is None:
            for row in context:
                race = _race_in_line(row)
                if race is not None:
                    break
        # "NOTE: a red alert may mean..." is PHost's explanation, not a hit.
        if race is None and marker in ("Red Alert", "Turn ignored"):
            continue
        key = (marker, race, line.strip())
        if key in seen:
            continue
        seen.add(key)
        findings.append(
            {
                "marker": marker,
                "race": race,
                "line": line.strip(),
                "snippet": "\n".join(row.strip() for row in context if row.strip()),
            }
        )
    return findings


def read_log_since(path: Path, offset: int) -> tuple[str, int]:
    """Read *path* from *offset* to the end; return ``(text, new_offset)``."""
    try:
        raw = path.read_bytes()
    except OSError:
        return "", offset
    return raw[offset:].decode("cp1251", errors="replace"), len(raw)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
class Logger:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self._handle = None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self.path.open("a", encoding="utf-8")

    def log(self, message: str) -> None:
        line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
        print(line, flush=True)
        if self._handle is not None:
            self._handle.write(line + "\n")
            self._handle.flush()

    def __call__(self, message: str) -> None:
        self.log(message)

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


# ---------------------------------------------------------------------------
# Resume state
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_state(turn: int, *, started: str | None = None) -> dict:
    return {
        "version": 1,
        "last_turn": int(turn),
        "completed": 0,
        "started": started or now_iso(),
        "updated": now_iso(),
        "counters": {
            "bot_ok": 0,
            "bot_fail": 0,
            "vpa_ok": 0,
            "vpa_fail": 0,
            "errors": 0,
        },
        "errors": [],
    }


def load_state(path: str | Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_state(path: str | Path, state: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated"] = now_iso()
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def remaining_turns(state: dict | None, total: int) -> int:
    """How many turns are still to run for a ``--turns total`` request."""
    if not state:
        return max(0, total)
    return max(0, total - int(state.get("completed", 0)))


def record_error(state: dict, turn: int, message: str) -> None:
    state["counters"]["errors"] = int(state["counters"].get("errors", 0)) + 1
    state.setdefault("errors", []).append(
        {"turn": int(turn), "at": now_iso(), "message": message}
    )
    # Keep the state file readable on very long runs.
    if len(state["errors"]) > 500:
        del state["errors"][:-500]


# ---------------------------------------------------------------------------
# Environment checks
# ---------------------------------------------------------------------------
def port_in_use(port: int = 8000, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def ensure_backup(client_dir: Path, backup_dir: Path, log: Logger) -> None:
    if backup_dir.exists():
        log(f"backup already present: {backup_dir}")
        return
    backup_dir.parent.mkdir(parents=True, exist_ok=True)
    log(f"creating backup {backup_dir} from {client_dir}")
    shutil.copytree(client_dir, backup_dir)


def reset_client(
    client_dir: Path,
    backup_root: Path,
    log: Logger,
    *,
    timestamp: str | None = None,
) -> Path | None:
    """Archive the old client snapshot and VPA databases, then start fresh.

    ``TRN-SNAPSHOT`` and every ``VPA*.DB`` are *moved* (never deleted) into
    ``<backup_root>/<client>-reset-<timestamp>/``.  Returns the archive
    directory, or ``None`` when there was nothing to archive.
    """
    client_dir = Path(client_dir)
    backup_root = Path(backup_root)
    sources: list[Path] = []
    snapshot = client_dir / SNAPSHOT_DIR
    if snapshot.exists():
        sources.append(snapshot)
    sources += vpa_db_files(client_dir)
    if not sources:
        log("reset: nothing to archive (no snapshot or VPA databases)")
        return None

    stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = backup_root / f"{client_dir.name}-reset-{stamp}"
    if archive.exists():
        counter = 1
        while (backup_root / f"{archive.name}-{counter}").exists():
            counter += 1
        archive = backup_root / f"{archive.name}-{counter}"
    archive.mkdir(parents=True)
    for source in sources:
        shutil.move(str(source), str(archive / source.name))
        log(f"reset: moved {source.name} -> {archive}")
    log(f"reset: archived {len(sources)} item(s) in {archive}")
    return archive


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------
def prepare_dryrun(
    game_source: Path,
    client_source: Path,
    vpa_source: Path,
    dry_root: Path,
    *,
    resume: bool,
    copy_vpa: bool,
    log: Logger,
) -> tuple[Path, Path, Path]:
    game = dry_root / "games" / "G1"
    client = dry_root / "clients" / "PL1_G1"
    vpa = dry_root / "VPA"
    if not resume and dry_root.exists():
        log(f"removing old dry-run directory {dry_root}")
        shutil.rmtree(dry_root)
    if not game.exists():
        log(f"copying {game_source} -> {game}")
        game.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(game_source, game)
    if not client.exists():
        log(f"copying {client_source} -> {client}")
        client.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(client_source, client)
    if copy_vpa and not vpa.exists():
        log(f"copying {vpa_source} -> {vpa}")
        shutil.copytree(vpa_source, vpa)
    return game, client, vpa


# ---------------------------------------------------------------------------
# One turn
# ---------------------------------------------------------------------------
def play_bots(
    game_dir: Path,
    fizz: Path,
    log: Logger,
    state: dict,
    *,
    continue_on_error: bool,
) -> list[str]:
    errors: list[str] = []
    races = bot_races(game_dir)
    log(f"bot races with an RST: {races}")
    for race in races:
        rst = game_dir / f"player{race}.rst"
        trn = game_dir / f"player{race}.trn"
        command = bot_command(python_executable(), rst, trn, fizz)
        code, output, seconds = run_command(command, cwd=ROOT)
        if code == 0:
            state["counters"]["bot_ok"] += 1
            log(f"bot race {race:2d}: rc=0 ({seconds:.2f}s)")
        else:
            state["counters"]["bot_fail"] += 1
            message = f"bot race {race} rc={code}: {tail(output, 6)}"
            errors.append(message)
            log(f"bot race {race:2d}: rc={code} ({seconds:.2f}s)\n{tail(output)}")
            if not continue_on_error:
                break
    return errors


def run_host(
    game_dir: Path,
    log_file: Path,
    log: Logger,
) -> tuple[int, int, int, list[str]]:
    """Run one PHost turn; return ``(before, after, rc, errors)``.

    Only the part of ``host.log`` written by this turn is scanned, so an old
    Red Alert from a previous turn cannot poison the next one.
    """
    nextturn = game_dir / "nextturn.hst"
    host_log = game_dir / "host.log"
    offset = host_log.stat().st_size if host_log.exists() else 0
    before = read_turn_number(nextturn)
    # Bot TRNs carry a zero footer token, the human race 1 TRN its own;
    # differing tokens make PHost skip ship movement for every race.
    try:
        align_game_trn_tokens(game_dir, log)
    except (OSError, ValueError) as exc:
        log(f"WARNING: could not align TRN footer tokens in {game_dir}: {exc}")
    command = phost_command(
        python_executable(), game_dir, turns=1, log_file=log_file
    )
    code, output, seconds = run_command(command, cwd=ROOT, timeout=300)
    after = read_turn_number(nextturn)
    errors: list[str] = []
    if code != 0:
        errors.append(f"PHost rc={code}: {tail(output, 8)}")
        log(f"PHost: rc={code} ({seconds:.2f}s)\n{tail(output)}")
    elif after != before + 1:
        errors.append(f"turn counter did not advance by one: {before} -> {after}")
        log(f"PHost: {errors[-1]} ({seconds:.2f}s)")
    else:
        log(f"PHost: turn {before} -> {after} ({seconds:.2f}s)")

    text, _ = read_log_since(host_log, offset)
    findings = scan_host_log(text)
    reported: set[tuple[str, int | None]] = set()
    for finding in findings:
        race = finding["race"] if finding["race"] is not None else "?"
        log(
            f"HOST.LOG WARNING: marker={finding['marker']!r} race={race}\n"
            f"{finding['snippet']}"
        )
        key = (finding["marker"], finding["race"])
        if key not in reported:
            reported.add(key)
            errors.append(f"host.log {finding['marker']} (race {race})")
    return before, after, code, errors


def sync_rst_to_client(game_dir: Path, client_dir: Path, log: Logger) -> list[int]:
    races = _sync_rst_to_client(game_dir, client_dir)
    log(f"copied RST to client: {races}")
    return races


def refresh_client_db(
    client_dir: Path,
    vpa_dir: Path,
    snapshot_root: Path,
    turn: int,
    log: Logger,
    state: dict,
    *,
    continue_on_error: bool,
) -> list[str]:
    """Turn-loop wrapper around :func:`vgap_bot.batch.refresh_client_db`."""
    return _refresh_client_db(
        client_dir,
        vpa_dir,
        snapshot_root,
        turn,
        log,
        state.get("counters"),
        continue_on_error=continue_on_error,
        run_command_fn=run_command,
        vpa_bin=vpa_dir / "VPA",
    )


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
def run(args: argparse.Namespace, log: Logger) -> int:
    started = time.monotonic()
    game_dir = Path(args.game).resolve()
    client_dir = Path(args.client).resolve()
    vpa_dir = DEFAULT_VPA

    if not (game_dir / "nextturn.hst").exists():
        log(f"not a game directory (nextturn.hst missing): {game_dir}")
        return 2
    if not client_dir.is_dir():
        log(f"client directory not found: {client_dir}")
        return 2
    fizz = find_file(client_dir, "FIZZ.BIN")
    if fizz is None:
        log(f"FIZZ.BIN not found in {client_dir}")
        return 2

    if args.dry_run:
        game_dir, client_dir, vpa_dir = prepare_dryrun(
            game_dir,
            client_dir,
            vpa_dir,
            DRYRUN_ROOT,
            resume=args.resume,
            copy_vpa=not args.no_vpa,
            log=log,
        )
        backup_root = DRYRUN_ROOT / "backups"
    else:
        if port_in_use(8000) and not args.force:
            log(
                "WARNING: port 8000 is in use (the panel/uvicorn server?). "
                "Stop it or pass --force."
            )
            return 2
        backup_root = BACKUPS

    if args.reset:
        reset_client(client_dir, backup_root, log)
    if not args.dry_run:
        ensure_backup(client_dir, BACKUPS / "PL1_G1-pre-100turns", log)

    if vpa_dir and not (vpa_dir / "VPA").exists() and not args.no_vpa:
        log(f"VPA binary not found: {vpa_dir / 'VPA'}")
        return 2

    snapshot_root = client_dir / SNAPSHOT_DIR
    state_path = snapshot_root / STATE_FILE
    if args.reset:
        log("reset: starting a new series (state is not loaded)")
        state = None
    else:
        state = load_state(state_path) if args.resume else None
    current_turn = read_turn_number(game_dir / "nextturn.hst")
    if state is None:
        state = new_state(current_turn)
    else:
        log(
            f"resuming: saved turn {state.get('last_turn')}, "
            f"completed {state.get('completed')}, game turn {current_turn}"
        )
        if int(state.get("last_turn", current_turn)) != current_turn:
            log(
                "WARNING: saved turn and game turn differ; "
                "continuing from the game directory"
            )
    snapshot_root.mkdir(parents=True, exist_ok=True)
    save_state(state_path, state)

    if args.dry_run:
        remaining = 1
    else:
        remaining = remaining_turns(state, args.turns)
    log(
        f"starting at turn {current_turn}: {remaining} turn(s), "
        f"game={game_dir} client={client_dir} dry_run={args.dry_run}"
    )

    host_log = (
        Path(DRYRUN_ROOT) / "host_vgap.log"
        if args.dry_run
        else ROOT / "host_vgap.log"
    )

    failures = 0
    for index in range(remaining):
        turn_started = time.monotonic()
        errors: list[str] = []
        after = current_turn
        log(f"--- turn {index + 1}/{remaining} ---")

        errors += play_bots(
            game_dir,
            fizz,
            log,
            state,
            continue_on_error=args.continue_on_error,
        )
        host_ok = False
        if errors and not args.continue_on_error:
            log("stopping before PHost because the bot failed")
        else:
            before, after, code, host_errors = run_host(game_dir, host_log, log)
            errors += host_errors
            # A host.log warning is an error for the run, but the turn itself
            # may have advanced, so the state and the client refresh still run.
            host_ok = code == 0 and after == before + 1

        if host_ok and not args.no_vpa:
            sync_rst_to_client(game_dir, client_dir, log)
            errors += refresh_client_db(
                client_dir,
                vpa_dir,
                snapshot_root,
                after,
                log,
                state,
                continue_on_error=args.continue_on_error,
            )

        for message in errors:
            record_error(state, after, message)
        if host_ok:
            state["last_turn"] = after
            state["completed"] = int(state.get("completed", 0)) + 1
            current_turn = after
        save_state(state_path, state)

        seconds = time.monotonic() - turn_started
        if errors:
            failures += len(errors)
            log(
                f"turn finished with {len(errors)} error(s) in {seconds:.2f}s "
                f"(game turn {current_turn})"
            )
        else:
            log(f"turn finished in {seconds:.2f}s (game turn {current_turn})")
        if errors and not args.continue_on_error:
            log("stopping after the first failed turn (--continue-on-error off)")
            break

    elapsed = time.monotonic() - started
    counters = state.get("counters", {})
    log(
        f"done in {elapsed:.1f}s: turns={state.get('completed')} "
        f"bot_ok={counters.get('bot_ok')} bot_fail={counters.get('bot_fail')} "
        f"vpa_ok={counters.get('vpa_ok')} vpa_fail={counters.get('vpa_fail')} "
        f"errors={counters.get('errors')}"
    )
    log(f"state: {state_path}")
    return 0 if failures == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_g1_100.py",
        description="Run G1 for N turns and keep the VPA client database fresh.",
    )
    parser.add_argument("--game", type=Path, default=DEFAULT_GAME)
    parser.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    parser.add_argument("--turns", type=int, default=100)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="run one turn on copies in /tmp/opencode/g1_dryrun",
    )
    parser.add_argument("--resume", action="store_true", help="continue from the state file")
    parser.add_argument(
        "--reset",
        action="store_true",
        help=(
            "archive TRN-SNAPSHOT and VPA*.DB, then start a new series "
            "(--turns counts from zero; state is not loaded)"
        ),
    )
    parser.add_argument("--no-vpa", action="store_true", help="skip the client DB refresh")
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="keep going after a bot/PHost/VPA failure",
    )
    parser.add_argument("--log", type=Path, default=None, help="also append the log to FILE")
    parser.add_argument(
        "--force",
        action="store_true",
        help="run even when port 8000 is in use",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = Logger(args.log)
    try:
        return run(args, log)
    finally:
        log.close()


if __name__ == "__main__":
    raise SystemExit(main())
