#!/usr/bin/env python3
"""Rebuild the runnable VPA directory of an archived arena match.

``run_match.py`` writes ``vpa/`` (the whole client directory with
``VPA1.DB`` … ``VPA11.DB`` and the final RSTs) when the replay is enabled.
A match finished with ``--no-vpa-replay`` still has all RSTs and TRNs in
``turns.tar.gz``, so the directory can be rebuilt later without replaying
the whole match: this tool unpacks the archive into tmpfs, feeds every
saved RST to VPA in the same order as the arena, stores the bot orders
from the TRNs and copies the resulting client directory back into the
archive.

Usage::

    python -m bots.tools.vpa_replay arena/matches/s416-t50-self-r1-6-std

The archive must contain ``turns.tar.gz``; the scratch directory defaults
to tmpfs (``/dev/shm/vgap-replay``) and is removed afterwards.
"""

from __future__ import annotations

import argparse
import re
import shutil
import tarfile
from pathlib import Path

from bots.arena import run_match as rm


def _completed_turns(turns: Path) -> int:
    """Number of ``tNNN`` turn directories in an unpacked archive."""
    numbers = [
        int(match.group(1))
        for path in turns.iterdir()
        if (match := re.fullmatch(r"t(\d+)", path.name))
    ]
    if not numbers:
        raise rm.MatchError(f"no turn directories under {turns}")
    return max(numbers)


def replay(
    archive: Path,
    *,
    scratch: Path = Path("/dev/shm/vgap-replay"),
    keep_work: bool = False,
) -> Path:
    """Rebuild ``archive/vpa`` and return the path of its ``VPA1.DB``."""
    archive = archive.resolve()
    source = archive / "turns.tar.gz"
    if not source.is_file():
        raise rm.MatchError(f"{archive} has no turns.tar.gz")

    work = scratch / archive.name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        with tarfile.open(source) as tar:
            tar.extractall(work, filter="data")
        turns = work / "turns"
        completed = _completed_turns(turns)
        client = rm.prepare_client(rm.client_template(), work / "client")
        log = lambda message: print(  # noqa: E731 - tiny local logger
            f"[{archive.name}] {message}", flush=True
        )
        errors = rm.replay_turns(
            turns, completed, client, rm.DEFAULT_VPA_DIR, log
        )
        if errors:
            raise rm.MatchError("; ".join(errors))
        # The final turn's RSTs are the last saved turn, not a separate copy.
        final_rst = turns / f"t{completed:03d}" / "rst"
        target = rm.archive_vpa_client(
            client,
            archive / "vpa",
            final_rst=final_rst if final_rst.is_dir() else None,
        )
        return target / "VPA1.DB"
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bots.tools.vpa_replay",
        description="Rebuild the runnable vpa/ directory for archived matches",
    )
    parser.add_argument("archives", type=Path, nargs="+")
    parser.add_argument(
        "--scratch",
        type=Path,
        default=Path("/dev/shm/vgap-replay"),
        help="temporary directory for unpacking (default tmpfs)",
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="keep the unpacked turns and VPA client for debugging",
    )
    args = parser.parse_args(argv)
    try:
        for archive in args.archives:
            path = replay(
                archive, scratch=args.scratch, keep_work=args.keep_work
            )
            print(f"{path}")
    except (rm.MatchError, OSError) as exc:
        print(f"error: {exc}")
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
