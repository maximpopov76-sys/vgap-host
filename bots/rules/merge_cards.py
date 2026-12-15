"""Merge a ``rule_extract`` cards file into the persistent rule cards.

The extractor (:mod:`bots.tools.rule_extract`) emits one JSON array of draft
``StrategyProfile`` cards per run.  This utility folds such a run into
``bots/rules/cards/`` so knowledge accumulates across batches instead of being
overwritten:

* race cards go to ``cards/race-<n>.json``;
* style (cluster) cards go to ``cards/cluster-<style>.json``.

Merge policy
------------
Cards are identified by their extractor ``id`` (e.g. ``race-3-economic-3-v0``).
For the same id:

* rules are unioned by identity ``(kind, phase, when/then or items)``; when a
  rule exists on both sides the copy with the strongest evidence wins
  (occurrences, then confidence, then lift);
* ``support`` counts are *not* summed when the two runs share source games
  (the usual case, because a batch is extracted cumulatively).  The card from
  the run with more turns wins for aggregate fields; disjoint runs are summed;
* ``signals``/``priorities``/``objectives``/``description`` come from the run
  with more turns;
* ``evidence.sources`` and the file-level provenance (``batches``,
  ``sources``) are unioned.

Everything stays ``draft``: rules are hypotheses to validate in a PHost
tournament, never claims about how the game was actually won.

Usage::

    python3 bots/rules/merge_cards.py /tmp/opencode/run/cards.json \\
        --batch BATCH-02 --manifest bots/rules/manifest.json
"""

from __future__ import annotations

import argparse
import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA = 1
DEFAULT_OUT = Path(__file__).resolve().parent / "cards"


# ---------------------------------------------------------------------------
# merging
# ---------------------------------------------------------------------------

def rule_key(rule: dict[str, Any]) -> tuple:
    if rule.get("kind") == "association":
        return ("association", rule.get("phase"), rule.get("when"),
                rule.get("then"))
    return ("ngram", rule.get("phase"), tuple(rule.get("items") or ()))


def _strength(rule: dict[str, Any]) -> tuple:
    return (rule.get("occurrences") or 0, rule.get("confidence") or 0.0,
            rule.get("lift") or 0.0)


def merge_rules(old: list[dict[str, Any]],
                new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple, dict[str, Any]] = {}
    for rule in old + new:
        key = rule_key(rule)
        if key not in merged or _strength(rule) > _strength(merged[key]):
            merged[key] = rule
    return sorted(merged.values(),
                  key=lambda r: (r.get("phase") or "", rule_key(r)))


def _max_mix(old: dict[str, int], new: dict[str, int]) -> dict[str, int]:
    keys = set(old) | set(new)
    return {k: max(old.get(k, 0), new.get(k, 0)) for k in sorted(keys)}


def _sources(card: dict[str, Any]) -> set[str]:
    return set(card.get("evidence", {}).get("sources", []))


def merge_card(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    overlap = bool(_sources(old) & _sources(new))
    newer = new if new["support"]["turns"] >= old["support"]["turns"] else old
    merged = deepcopy(newer)
    support = deepcopy(newer["support"])
    if not overlap:
        support = {k: old["support"].get(k, 0) + new["support"].get(k, 0)
                   for k in ("games", "turns", "player_actions")}
    merged["support"] = support

    phases: dict[str, Any] = {}
    for phase in sorted(set(old.get("phases", {})) | set(new.get("phases", {}))):
        o = old.get("phases", {}).get(phase, {})
        n = new.get("phases", {}).get(phase, {})
        phases[phase] = {
            "rules": merge_rules(o.get("rules", []), n.get("rules", [])),
            "action_mix": _max_mix(o.get("action_mix", {}),
                                   n.get("action_mix", {})),
        }
    merged["phases"] = phases

    evidence = deepcopy(newer.get("evidence", {}))
    evidence["sources"] = sorted(_sources(old) | _sources(new))
    evidence["races"] = sorted(set(old.get("evidence", {}).get("races", []))
                               | set(new.get("evidence", {}).get("races", [])))
    top: dict[str, int] = {}
    for card in (old, new):
        for action, count in card.get("evidence", {}).get("top_actions", {}).items():
            top[action] = max(top.get(action, 0), count)
    evidence["top_actions"] = dict(sorted(top.items(), key=lambda kv: (-kv[1], kv[0])))
    merged["evidence"] = evidence
    return merged


# ---------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------

def target_for(card: dict[str, Any], out_dir: Path) -> tuple[Path, dict[str, Any]]:
    scope = card.get("scope", {})
    if scope.get("type") == "race":
        race = scope["race"]
        return out_dir / f"race-{race}.json", {"type": "race", "race": race}
    style = card.get("archetype", "balanced")
    return out_dir / f"cluster-{style}.json", {"type": "cluster", "style": style}


def load_doc(path: Path, scope: dict[str, Any]) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"schema": SCHEMA, "draft": True, "scope": scope, "updated": None,
            "batches": [], "sources": [], "cards": []}


def _normalize_sources(sources: list[str],
                       known_paths: list[str] | None) -> list[str]:
    """Map absolute DB paths onto manifest-relative paths where possible."""
    known_paths = known_paths or []
    out = []
    for source in sources:
        best = None
        for rel in known_paths:
            if source.endswith(rel) and (best is None or len(rel) > len(best)):
                best = rel
        out.append(best or source)
    return sorted(set(out))


def merge_cards(cards: list[dict[str, Any]], out_dir: Path, *,
                batch: str | None, day: str,
                source_paths: list[str] | None = None) -> list[Path]:
    docs: dict[Path, dict[str, Any]] = {}
    for card in cards:
        path, scope = target_for(card, out_dir)
        doc = docs.get(path) or load_doc(path, scope)
        by_id = {c["id"]: i for i, c in enumerate(doc["cards"])}
        incoming = deepcopy(card)
        incoming["evidence"]["sources"] = _normalize_sources(
            incoming.get("evidence", {}).get("sources", []), source_paths)
        if incoming["id"] in by_id:
            doc["cards"][by_id[incoming["id"]]] = merge_card(
                doc["cards"][by_id[incoming["id"]]], incoming)
        else:
            doc["cards"].append(incoming)
        if batch and batch not in doc["batches"]:
            doc["batches"].append(batch)
        doc["sources"] = sorted(set(doc["sources"]) | _sources(incoming))
        doc["updated"] = day
        docs[path] = doc

    written = []
    for path, doc in sorted(docs.items()):
        doc["cards"].sort(key=lambda c: c["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        written.append(path)
    return written


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="merge_cards",
        description="Merge rule_extract cards into bots/rules/cards/")
    p.add_argument("cards", help="cards.json produced by rule_extract")
    p.add_argument("--out-dir", default=str(DEFAULT_OUT))
    p.add_argument("--batch", default=None,
                   help="batch id recorded in each touched card file")
    p.add_argument("--date", default=date.today().isoformat())
    p.add_argument("--manifest", default=None,
                   help="optional manifest.json used to map absolute database "
                        "paths to relative paths")
    return p


def _source_paths(manifest_path: str | None) -> list[str]:
    if not manifest_path:
        return []
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    return [entry["path"] for entry in manifest.get("databases", [])]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cards = json.loads(Path(args.cards).read_text(encoding="utf-8"))
    written = merge_cards(cards, Path(args.out_dir), batch=args.batch,
                          day=args.date,
                          source_paths=_source_paths(args.manifest))
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
