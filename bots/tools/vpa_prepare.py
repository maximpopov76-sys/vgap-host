#!/usr/bin/env python3
"""Prepare a VPA game directory for prompt-free opening.

Normalizes RST/GEN passwords and aligns PLAYERx.RST host stamps with the
matching GENx.DAT stamp so VPA does not ask to unpack or for a Fed password.
Idempotent; malformed files are skipped without raising.

CLI::

    python -m bots.tools.vpa_prepare <vpa-dir> [--races 1,2,7]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bots.arena.run_match import prepare_vpa_dir  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="VPA game directory to prepare")
    parser.add_argument(
        "--races",
        default=None,
        help="Comma/range race list (default: all RST/GEN races found)",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print JSON summary"
    )
    args = parser.parse_args(argv)

    races = None
    if args.races:
        from bots.arena.run_match import parse_races

        races = list(parse_races(args.races))

    directory = Path(args.directory)
    if not directory.is_dir():
        print(f"vpa_prepare: not a directory: {directory}", file=sys.stderr)
        return 2

    summary = prepare_vpa_dir(directory, races=races)
    changed = sum(
        1 for item in summary.values() if item["rst_stamp"] or item["password"]
    )
    if args.json:
        print(json.dumps({str(k): v for k, v in summary.items()}, sort_keys=True))
    else:
        print(
            f"vpa_prepare: prepared {len(summary)} race(s), changed {changed} in {directory}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
