"""Run the native Linux Portable Host (PHost) against a game directory.

The original ``Testhost`` application did not contain the VGA Planets
turn-resolution engine: it prepared ``TESTHOST`` files and executed the
DOS ``HOST.EXE``.  The portable equivalent used here is PHost 4.1h for
Linux, which is a drop-in host for the same file formats.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import formats as F


@dataclass
class TurnResult:
    turn: int
    returncode: int
    duration: float
    log_tail: str


class PhostError(RuntimeError):
    pass


class PhostEngine:
    def __init__(self, game_dir: str | Path, *, executable: str | Path | None = None):
        self.game_dir = Path(game_dir).resolve()
        self.executable = Path(executable) if executable else self.game_dir / "phost"
        if not self.executable.exists():
            raise FileNotFoundError(
                f"PHost executable not found: {self.executable}; "
                "run 'create' first or pass --phost"
            )
        if not os.access(self.executable, os.X_OK):
            self.executable.chmod(0o755)

    # ------------------------------------------------------------------
    def current_turn(self) -> int:
        path = self.game_dir / F.FN_NEXTTURN_HST
        return F.read_turn_number(path) if path.exists() else 0

    def _align_trn_tokens(self, logger=None) -> int:
        """Unify the footer tokens of the submitted TRNs before PHost runs.

        PHost silently skips ship movement for the whole turn when the
        44-byte footer tokens differ, which happens whenever TRNs from
        different producers (bot, VPA, Romulus) are assembled in one game
        directory.  The alignment itself lives in ``vgap_bot.batch`` and is
        imported lazily: this package is also distributed standalone
        (``pyproject.toml`` packages only ``vgap_host*``), so a missing bot
        package must not stop the host -- it only loses the alignment.
        Alignment problems are logged and never block the host run.
        """
        try:
            from vgap_bot.batch import align_game_trn_tokens
        except ImportError:
            return 0
        if logger is None:
            log = None
        elif hasattr(logger, "info"):
            log = lambda message: logger.info("%s", message)  # noqa: E731
        else:
            log = logger
        try:
            return align_game_trn_tokens(self.game_dir, log=log)
        except (OSError, ValueError) as exc:
            if logger is not None and hasattr(logger, "warning"):
                logger.warning(
                    "could not align TRN footer tokens in %s: %s",
                    self.game_dir,
                    exc,
                )
            return 0

    def run_turn(
        self, *, keep_trn: bool = True, quiet: bool = True, logger=None
    ) -> TurnResult:
        self._align_trn_tokens(logger)
        cmd = [str(self.executable)]
        if keep_trn:
            cmd.append("-k")
        if quiet:
            cmd.append("-Q")
        # The host RNG is otherwise seeded from the clock: two identical
        # ladders would assign different ship ids and drift apart.  The turn
        # number is a stable seed for a reproducible host run.
        cmd.append("-S")
        cmd += [".", "."]
        started = time.monotonic()
        proc = subprocess.run(
            cmd,
            cwd=self.game_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="cp1251",
            errors="replace",
            timeout=180,
        )
        duration = time.monotonic() - started
        output = proc.stdout or ""
        if proc.returncode != 0:
            tail = "\n".join(output.splitlines()[-25:])
            raise PhostError(
                f"PHost failed with exit code {proc.returncode} in {self.game_dir}\n{tail}"
            )
        turn = self.current_turn()
        log_tail = "\n".join(output.splitlines()[-5:])
        return TurnResult(turn=turn, returncode=proc.returncode, duration=duration, log_tail=log_tail)

    def run_turns(self, turns: int, *, log_dir: Path | None = None, logger=None) -> list[TurnResult]:
        if turns < 0:
            raise ValueError("turns must be non-negative")
        log_dir = log_dir or (self.game_dir / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        results: list[TurnResult] = []
        for index in range(1, turns + 1):
            before = self.current_turn()
            result = self.run_turn(logger=logger)
            after = result.turn
            # PHost keeps a copy of its own output in host.log; archive it.
            host_log = self.game_dir / "host.log"
            if host_log.exists():
                shutil.copy2(host_log, log_dir / f"host-turn-{index:02d}.log")
            if logger:
                logger.info(
                    "turn %d/%d: %d -> %d (%.3fs)",
                    index, turns, before, after, result.duration,
                )
            if after <= before:
                raise PhostError(
                    f"turn counter did not advance: {before} -> {after}; "
                    f"see {log_dir / f'host-turn-{index:02d}.log'}"
                )
            results.append(result)
        return results


def format_status(game_dir: str | Path) -> str:
    game_dir = Path(game_dir).resolve()
    engine = PhostEngine(game_dir)
    lines = [
        f"game directory : {game_dir}",
        f"next turn      : {engine.current_turn()}",
        f"last turn      : {F.read_turn_number(game_dir / F.FN_LASTTURN_HST)}",
    ]
    for name in (
        F.FN_PDATA_HST, F.FN_BDATA_HST, F.FN_SHIP_HST, F.FN_MINES_HST,
        F.FN_GEN_HST, F.FN_NEXTTURN_HST, F.FN_LASTTURN_HST,
    ):
        path = game_dir / name
        lines.append(f"{name:<15}: {'OK' if path.exists() else 'MISSING'} ({path.stat().st_size if path.exists() else 0} bytes)")
    return "\n".join(lines)
