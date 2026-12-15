"""Shared pieces of a bot -> host -> VPA turn batch.

Both the tournament runner (``bots/tournament/run_g1_100.py``) and the web
panel drive the same turn: the bot writes a TRN for the selected races, PHost
resolves the turn and the fresh RST files reach the client directory.  The web
panel only unpacks RSTs in its debug "combined universe" mode: every fresh RST
is copied into the human client and unpacked with ``VPA N <client> /B`` so the
VPA database holds every processed race.  In normal mode the bots simply play
their races and each client receives its own RST, no VPA run at all.  The file
helpers, the VPA refresh and the database checks live here so the callers
cannot drift apart.

VPA merges the already unpacked GEN files of every race into the database of
the race it runs for, therefore race 1 is always processed last.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path

from .trn import align_turn_tokens, read_trn

RST_RE = re.compile(r"^player(\d+)\.rst$", re.IGNORECASE)
TRN_RE = re.compile(r"^player(\d+)\.trn$", re.IGNORECASE)
VPA_DB_RE = re.compile(r"^VPA.*\.DB$", re.IGNORECASE)
GEN_PASSWORD_MARKER = 0x8D
VPA_TIMEOUT = 120
SNAPSHOT_DIR = "TRN-SNAPSHOT"
ALL_RACES = tuple(range(1, 12))


# ---------------------------------------------------------------------------
# File helpers
# ---------------------------------------------------------------------------
def read_turn_number(path: str | Path) -> int:
    """Read the turn number from a ``nextturn.hst``/``lastturn.hst`` file."""
    raw = Path(path).read_bytes()
    if len(raw) < 20:
        return 0
    return int.from_bytes(raw[18:20], "little")


def race_from_rst(path: str | Path) -> int | None:
    match = RST_RE.match(Path(path).name)
    return int(match.group(1)) if match else None


def rst_files(directory: str | Path) -> dict[int, Path]:
    """Map race number -> ``playerN.rst`` for a directory (case-insensitive)."""
    directory = Path(directory)
    found: dict[int, Path] = {}
    if not directory.is_dir():
        return found
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        race = race_from_rst(entry)
        if race is not None:
            found[race] = entry
    return found


def race_from_trn(path: str | Path) -> int | None:
    match = TRN_RE.match(Path(path).name)
    return int(match.group(1)) if match else None


def trn_files(directory: str | Path) -> dict[int, Path]:
    """Map race number -> ``playerN.trn`` in the top level of *directory*.

    Only the directory itself is scanned, never subdirectories: host games
    archive consumed TRNs under ``trn/`` and those are not submitted again.
    """
    directory = Path(directory)
    found: dict[int, Path] = {}
    if not directory.is_dir():
        return found
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        race = race_from_trn(entry)
        if race is not None:
            found[race] = entry
    return found


def align_game_trn_tokens(game_dir: str | Path, log=None) -> int:
    """Give every ``player*.trn`` in *game_dir* the same footer token.

    PHost silently skips the whole ship-movement phase when the 44-byte
    footer tokens of the TRNs submitted for one turn differ, so a game
    directory that mixes producers (the bot writes a zero token, VPA /
    Romulus write their own) must be aligned before the host runs.  With
    fewer than two parseable TRNs this is a no-op.  Unparseable files are
    skipped (and reported through *log*, a callable taking one message)
    rather than blocking the turn: PHost rejects them itself.  Returns
    how many files were rewritten.
    """
    paths: list[Path] = []
    for race, path in sorted(trn_files(game_dir).items()):
        try:
            read_trn(path)
        except (OSError, ValueError) as exc:
            if log is not None:
                log(f"skipping unparseable TRN {path} when aligning tokens: {exc}")
            continue
        paths.append(path)
    if len(paths) < 2:
        return 0
    rewritten = align_turn_tokens(paths)
    if rewritten and log is not None:
        log(
            f"aligned footer tokens of {rewritten}/{len(paths)} TRN(s) in "
            f"{game_dir} so PHost moves ships this turn"
        )
    return rewritten


def find_file(directory: str | Path, name: str) -> Path | None:
    """Find *name* in *directory* ignoring the case of the file name."""
    directory = Path(directory)
    wanted = name.lower()
    if not directory.is_dir():
        return None
    for entry in directory.iterdir():
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def vpa_db_files(directory: str | Path) -> list[Path]:
    """``VPA*.DB`` files in *directory* (file-name case is ignored)."""
    directory = Path(directory)
    if not directory.is_dir():
        return []
    return sorted(
        entry
        for entry in directory.iterdir()
        if entry.is_file() and VPA_DB_RE.match(entry.name)
    )


def vpa_races(client_dir: str | Path) -> list[int]:
    """Races to unpack: 1..11, only when their RST is in the client dir."""
    available = rst_files(client_dir)
    return [race for race in ALL_RACES if race in available]


def vpa_race_order(races: list[int]) -> list[int]:
    """VPA processing order: races 2..11 first, race 1 last.

    VPA merges the already unpacked GEN files of every race into the database
    of the race it is started for.  Running the user's race 1 last therefore
    makes ``VPA1.DB`` contain all races' data for the turn.
    """
    race_list = list(races)
    ordered = sorted(race for race in race_list if race != 1)
    if 1 in race_list:
        ordered.append(1)
    return ordered


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def bot_command(
    python: str | Path,
    rst: str | Path,
    trn: str | Path,
    fizz: str | Path | None,
    *,
    no_ship_builds: bool = False,
) -> list[str]:
    command = [
        str(python),
        "-m",
        "vgap_bot",
        "play",
        str(rst),
        str(trn),
    ]
    if fizz is not None:
        command += ["--fizz", str(fizz)]
    if no_ship_builds:
        command.append("--no-ship-builds")
    return command


def vpa_command(
    race: int, client_dir: str | Path, vpa_bin: str | Path = "./VPA"
) -> list[str]:
    """``VPA N <client> /B``; the caller sets cwd, env and the timeout."""
    return [str(vpa_bin), str(race), str(client_dir), "/B"]


# ---------------------------------------------------------------------------
# Subprocess helper
# ---------------------------------------------------------------------------
def run_command(
    command: list[str],
    *,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> tuple[int, str, float]:
    """Run *command*, return ``(returncode, output, seconds)``.

    The output is merged stdout+stderr.  A timeout or an OSError is reported
    as return code ``-1`` instead of raising, so the turn loop can log it.
    """
    started = time.monotonic()
    try:
        process = subprocess.run(  # noqa: S603 - local tool, fixed arguments
            command,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return process.returncode, process.stdout or "", time.monotonic() - started
    except subprocess.TimeoutExpired as exc:
        output = ""
        for chunk in (exc.stdout, exc.stderr):
            if isinstance(chunk, bytes):
                output += chunk.decode(errors="replace")
            elif chunk:
                output += chunk
        return -1, output + f"\n[timeout after {timeout}s]", time.monotonic() - started
    except OSError as exc:
        return -1, f"{exc}", time.monotonic() - started


def tail(text: str, lines: int = 12) -> str:
    rows = [row for row in (text or "").splitlines() if row.strip()]
    return "\n".join(rows[-lines:])


# ---------------------------------------------------------------------------
# Client password normalisation
# ---------------------------------------------------------------------------
def _decode_password(data: bytes, offset: int) -> str | None:
    if offset < 0 or offset + 20 > len(data):
        return None
    mask = data[offset + 10 : offset + 20]
    chars: list[str] = []
    for index in range(10):
        code = data[offset + index] - mask[9 - index] + 32
        if not 32 <= code <= 126:
            break
        chars.append(chr(code))
    return "".join(chars)


def _normalize_password_field(path: Path, base: int) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if base < 0 or base + 128 > len(data):
        return False
    password = _decode_password(data, base + 108)
    if password is None or password.strip():
        return False
    try:
        path.write_bytes(
            data[: base + 108] + b"NOPASSWORD" + b" " * 10 + data[base + 128 :]
        )
    except OSError:
        return False
    return True


def normalize_client_passwords(client_dir: Path, race: int) -> None:
    """Drop password prompts for the client copies of RST and GEN."""
    rst = find_file(client_dir, f"player{race}.rst")
    if rst is not None:
        data = rst.read_bytes()
        if len(data) >= 32:
            base = struct.unpack_from("<I", data, 24)[0] - 1
            _normalize_password_field(rst, base)
    gen = find_file(client_dir, f"GEN{race}.DAT")
    if gen is not None:
        data = gen.read_bytes()
        if (
            len(data) >= GEN_PASSWORD_MARKER + 2
            and struct.unpack_from("<H", data, GEN_PASSWORD_MARKER)[0] != 13
        ):
            _normalize_password_field(gen, 0)


# ---------------------------------------------------------------------------
# RST sync and TRN snapshots
# ---------------------------------------------------------------------------
def sync_rst_to_client(
    game_dir: str | Path, client_dir: str | Path, races: list[int] | None = None
) -> list[int]:
    """Copy ``playerN.rst`` from the game into the client directory."""
    sources = rst_files(game_dir)
    selected = sorted(sources) if races is None else sorted(set(races))
    copied: list[int] = []
    for race in selected:
        source = sources.get(race)
        if source is None:
            continue
        # Overwrite an existing case variant (PLAYER4.RST) instead of
        # creating a second file that VPA would see twice.
        target = find_file(client_dir, f"player{race}.rst")
        if target is None:
            target = Path(client_dir) / f"player{race}.rst"
        shutil.copy2(source, target)
        copied.append(race)
    return copied


def preserve_original_player1(
    client_dir: Path, snapshot_root: Path
) -> Path | None:
    target = snapshot_root / "original" / "PLAYER1.TRN"
    if target.exists():
        return None
    source = find_file(client_dir, "player1.trn")
    if source is None:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return target


# ---------------------------------------------------------------------------
# VPA database checks
# ---------------------------------------------------------------------------
def _parse_vpa_db(path: Path):
    # Lazy import: the reader is host-side tooling, the bot package itself
    # must stay independent from it.
    from bots.tools.vpadb import VpaDB

    return VpaDB(path).parse()


def verify_client_db(
    client_dir: Path,
    races: list[int],
    turn: int,
    log,
) -> list[str]:
    """Check that every race's ``VPA<N>.DB`` ends at *turn*.

    ``/B`` can return rc=0 without writing the turn into the database, so the
    return code alone is not enough.  Missing databases, unreadable files and
    a stale last turn are all reported with the race and both numbers.
    """
    errors: list[str] = []
    verified = 0
    for race in races:
        db_path = find_file(client_dir, f"VPA{race}.DB")
        if db_path is None:
            errors.append(
                f"VPA DB race {race}: VPA{race}.DB missing (host turn {turn})"
            )
            continue
        try:
            turns = _parse_vpa_db(db_path)
        except (OSError, ValueError) as exc:  # VpaDbError is a ValueError
            errors.append(
                f"VPA DB race {race}: {db_path.name} unreadable "
                f"(host turn {turn}): {exc}"
            )
            continue
        last = turns[-1].number if turns else None
        if last != turn:
            errors.append(
                f"VPA DB race {race}: {db_path.name} last turn {last} "
                f"!= host turn {turn}"
            )
            continue
        verified += 1
    log(f"VPA DB verified: {verified}/{len(races)} races at turn {turn}")
    for message in errors:
        log(f"VPA DB ERROR: {message}")
    return errors


def turn_planet_count(turn) -> int:
    """Number of ``PLAN`` records in one parsed VPA turn."""
    return sum(
        len(block.records) for block in turn.blocks if block.tag == "PLAN"
    )


def turn_entity_owners(turn, tag: str) -> set[int]:
    """Owner race numbers present in one entity block type of *turn*."""
    owners: set[int] = set()
    for block in turn.blocks:
        if block.tag != tag:
            continue
        for record in block.records:
            owner = record.fields.get("owner")
            if owner is not None:
                owners.add(int(owner))
    return owners


def turn_has_tag(turn, tag: str) -> bool:
    return any(block.tag == tag for block in turn.blocks)


def verify_merged_client_db(
    client_dir: Path,
    races: list[int],
    turn: int,
    log,
) -> list[str]:
    """Check that ``VPA1.DB`` really merged every race of this turn.

    Race 1 runs last, so VPA folds the game data of all races into ``VPA1.DB``.
    Every race owns at least its home planet, therefore the last turn must
    contain at least one ``PLAN`` record per race that had an RST.  The same
    owner coverage is checked for ``SHIP`` and ``BASE`` when those blocks are
    written: a database can be at the right turn and still lose every base but
    race 1's (VPA clears all bases on a new turn and only reloads the races
    whose GEN data it accepted).
    """
    errors: list[str] = []
    if 1 not in races:
        log("VPA1.DB merge check skipped: race 1 has no RST this turn")
        return errors
    expected = len(races)
    db_path = find_file(client_dir, "VPA1.DB")
    if db_path is None:
        message = f"VPA1.DB merge check: VPA1.DB missing (host turn {turn})"
        log(f"VPA DB ERROR: {message}")
        return [message]
    try:
        turns = _parse_vpa_db(db_path)
    except (OSError, ValueError) as exc:  # VpaDbError is a ValueError
        message = (
            f"VPA1.DB merge check: {db_path.name} unreadable "
            f"(host turn {turn}): {exc}"
        )
        log(f"VPA DB ERROR: {message}")
        return [message]
    last = turns[-1] if turns else None
    if last is None or last.number != turn:
        number = last.number if last is not None else None
        message = (
            f"VPA1.DB merge check: last turn {number} != host turn {turn}, "
            f"cannot count merged races"
        )
        log(f"VPA DB ERROR: {message}")
        return [message]

    coverage: dict[str, int] = {}
    for tag in ("PLAN", "SHIP", "BASE"):
        owners = turn_entity_owners(last, tag)
        covered = sum(1 for race in races if race in owners)
        if tag == "PLAN":
            # Keep the historical record-count guard for databases whose
            # PLAN records have no owner field (VPA always writes one, but
            # hand-made fixtures may not).
            if covered == 0:
                covered = turn_planet_count(last)
        coverage[tag] = covered
        if tag != "PLAN" and not turn_has_tag(last, tag):
            # Older/synthetic databases may not write the block at all; the
            # PLAN check below still guards the turn.  A written block is
            # always checked.
            continue
        if covered < expected:
            missing = [race for race in races if race not in owners]
            message = (
                f"VPA1.DB merged only {covered}/{expected} races for {tag}: "
                f"{covered} {tag} records in turn {turn}, expected at least "
                f"{expected} (one per race with an RST); missing owners "
                f"{missing}"
            )
            log(f"VPA DB ERROR: {message}")
            errors.append(message)
    log(
        "VPA1.DB entities: "
        + ", ".join(
            f"{tag} "
            + (
                f"{coverage[tag]}/{expected}"
                if tag == "PLAN" or turn_has_tag(last, tag)
                else "n/a"
            )
            for tag in coverage
        )
    )
    if not errors:
        log(f"VPA1.DB merged all races: {coverage['PLAN']}/{expected}")
    return errors


# ---------------------------------------------------------------------------
# One VPA refresh
# ---------------------------------------------------------------------------
def refresh_client_db(
    client_dir: Path,
    vpa_dir: Path,
    snapshot_root: Path,
    turn: int,
    log,
    counters: dict | None = None,
    *,
    races: list[int] | None = None,
    continue_on_error: bool = False,
    run_command_fn=None,
    vpa_bin: str | Path = "./VPA",
    env: dict[str, str] | None = None,
) -> list[str]:
    """Unpack every client RST with VPA (race 1 last) and verify the DBs.

    ``races`` limits the unpack to those races (intersected with the RSTs
    present in *client_dir*); ``None`` means every RST found.  Race 1 is
    always ordered last so ``VPA1.DB`` merges the other races.
    ``counters`` (optional) receives ``vpa_ok``/``vpa_fail``.  ``run_command_fn``
    is injectable so the web panel and the tests can mock VPA; it defaults to
    the module function *at call time*, which keeps ``mock.patch`` working.
    """
    if run_command_fn is None:
        run_command_fn = run_command
    counters = counters if counters is not None else {}
    errors: list[str] = []
    available = rst_files(client_dir)
    if races is None:
        selected = vpa_races(client_dir)
    else:
        wanted = sorted({int(race) for race in races})
        selected = [race for race in wanted if race in available]
        missing = [race for race in wanted if race not in available]
        if missing:
            log(
                f"VPA skip: no RST in the client directory for race(s) {missing}"
            )
    races = vpa_race_order(selected)
    turn_dir = snapshot_root / f"turn{turn:03d}"
    turn_dir.mkdir(parents=True, exist_ok=True)
    saved = preserve_original_player1(client_dir, snapshot_root)
    if saved is not None:
        log(f"saved the user's original PLAYER1.TRN -> {saved}")
    order_note = (
        " (race 1 last: VPA1.DB then merges all races)"
        if races and races[-1] == 1
        else " (race 1 has no RST, so no merged database is expected)"
    )
    log(f"VPA order{order_note}: {races}")
    command_env = env if env is not None else {
        **os.environ,
        "VPA_GRAPH_BACKEND": "dummy",
    }
    for position, race in enumerate(races, start=1):
        last_note = " [last]" if position == len(races) else ""
        normalize_client_passwords(client_dir, race)
        code, output, seconds = run_command_fn(
            vpa_command(race, client_dir.resolve(), vpa_bin),
            cwd=vpa_dir,
            env=command_env,
            timeout=VPA_TIMEOUT,
        )
        if code == 0:
            counters["vpa_ok"] = int(counters.get("vpa_ok", 0)) + 1
            log(
                f"VPA race {race:2d} ({position}/{len(races)}){last_note}: "
                f"rc=0 ({seconds:.2f}s)"
            )
        else:
            counters["vpa_fail"] = int(counters.get("vpa_fail", 0)) + 1
            message = f"VPA race {race} rc={code}: {tail(output, 6)}"
            errors.append(message)
            log(
                f"VPA race {race:2d} ({position}/{len(races)}){last_note}: "
                f"rc={code} ({seconds:.2f}s)\n{tail(output)}"
            )
        if code == 0:
            leftover = find_file(client_dir, f"player{race}.rst")
            if leftover is not None:
                leftover.unlink()
            generated = find_file(client_dir, f"player{race}.trn")
            if generated is not None:
                target = turn_dir / generated.name.upper()
                if target.exists():
                    target.unlink()
                shutil.move(str(generated), target)
        if errors and not continue_on_error:
            break
    errors += verify_client_db(client_dir, races, turn, log)
    errors += verify_merged_client_db(client_dir, races, turn, log)
    return errors


__all__ = [
    "ALL_RACES",
    "GEN_PASSWORD_MARKER",
    "SNAPSHOT_DIR",
    "TRN_RE",
    "VPA_DB_RE",
    "VPA_TIMEOUT",
    "align_game_trn_tokens",
    "bot_command",
    "find_file",
    "normalize_client_passwords",
    "preserve_original_player1",
    "race_from_rst",
    "race_from_trn",
    "read_turn_number",
    "refresh_client_db",
    "rst_files",
    "run_command",
    "sync_rst_to_client",
    "tail",
    "trn_files",
    "turn_planet_count",
    "turn_entity_owners",
    "turn_has_tag",
    "verify_client_db",
    "verify_merged_client_db",
    "vpa_command",
    "vpa_db_files",
    "vpa_race_order",
    "vpa_races",
]
