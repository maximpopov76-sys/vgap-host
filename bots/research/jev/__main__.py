"""CLI: run one offline Jev System One request from JSON files.

Example:
    python -m bots.research.jev --state state.json --questions questions.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .client import JevClient, JevError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline TypeSafe Jev System One client")
    parser.add_argument("--state", required=True, help="path to JSON file with state")
    parser.add_argument("--questions", required=True, help="path to JSON file with questions")
    parser.add_argument("--model", default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--cache-dir", default=None)
    args = parser.parse_args(argv)
    state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    client = JevClient(model=args.model, base_url=args.base_url, cache_dir=args.cache_dir)
    try:
        result = client.system_one(state, questions)
    except JevError as exc:
        print(f"Jev error: {exc} (status={exc.status}, code={exc.code})", file=sys.stderr)
        return 2
    out = {
        "model": result.model,
        "cached": result.cached,
        "elapsed_ms": round(result.elapsed_ms, 2),
        "cache_key": result.cache_key,
        "response": result.response,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
