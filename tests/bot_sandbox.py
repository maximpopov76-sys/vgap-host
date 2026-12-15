"""A hermetic PHost sandbox shared by the bot integration tests.

The sandbox is mastered from scratch in a temporary directory with
:func:`vgap_host.master.create_universe`; it never copies a live game from
``games/``.  One host turn is run up front so that every race has a
``playerN.rst`` to play from.

``fixtures/FIZZ.BIN`` is a checked-in copy of the client registration data
PHost needs to accept a TRN.  It is static test data, not game state, so the
tests stay independent of ``clients/`` and of the working games.
"""

from __future__ import annotations

from pathlib import Path

from vgap_host.master import create_universe
from vgap_host.phost import PhostEngine

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIZZ = FIXTURES / "FIZZ.BIN"


def prepare_sandbox(directory: Path, *, seed: int = 123) -> PhostEngine:
    """Master a fresh universe in *directory* and return a ready engine.

    The warm-up turn (0 -> 1) writes the first result files, so callers can
    immediately parse ``playerN.rst`` and submit bot turns.
    """
    create_universe(directory, seed=seed, force=True)
    engine = PhostEngine(directory)
    engine.run_turn()
    return engine
