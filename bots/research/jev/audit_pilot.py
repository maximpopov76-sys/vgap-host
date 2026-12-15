"""Second JEV pilot: audit bot decisions good/bad with rich context + rules.

Positives (bad) come from a previously analyzed pool.jsonl; negatives (good)
are random non-pool decisions from the same match. This is a proxy for the
current LLM/subQ audit verdict, not absolute ground truth. Context includes
the decision records, actor RST state, global summary, strategy rulebook and
top-player DB action-frequency extract.
"""

from __future__ import annotations

import argparse
import glob
import json
import random
import re
import tarfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from vgap_bot.rst import parse_rst_bytes

from .evaluate import agreement_metrics, latency_summary
from .openrouter import BudgetExceeded, OpenRouterError, OpenRouterJevClient

MATCH = "s6004-t50-self-r1-11-std"
DEFAULT_MATCH_DIR = "arena/matches/" + MATCH
DEFAULT_POOL = "arena/analysis/cycle-04/pool.jsonl"
DEFAULT_STRATEGY = "bots/STRATEGY-EARLY-GAME.md"


def _actor_key(actor: Any) -> tuple[str, int] | None:
    if isinstance(actor, dict):
        try:
            return str(actor.get("kind")), int(actor.get("id"))
        except (TypeError, ValueError):
            return None
    if isinstance(actor, str) and "#" in actor:
        kind, _, num = actor.partition("#")
        try:
            return kind, int(num)
        except ValueError:
            return None
    return None


def _load_decisions(logs_path: str) -> dict[tuple[int, int, str, int], list[dict]]:
    groups: dict[tuple[int, int, str, int], list[dict]] = {}
    tf = tarfile.open(logs_path)
    for name in tf.getnames():
        if not name.endswith(".jsonl") or "decisions" not in name:
            continue
        try:
            raw = tf.extractfile(name).read().decode("utf-8", "replace")
        except Exception:
            continue
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            actor = _actor_key(d.get("actor"))
            if actor is None:
                continue
            key = (int(d.get("race", 0)), int(d.get("turn", 0)), actor[0], actor[1])
            groups.setdefault(key, []).append({
                "command": d.get("command"),
                "summary": d.get("summary"),
                "reason": d.get("reason"),
                "rule_ref": d.get("rule_ref"),
                "inputs": d.get("inputs"),
                "alternatives": d.get("alternatives"),
                "confidence": d.get("confidence"),
                "kind": d.get("kind"),
            })
    return groups


def _rst_context(turns_path: str, race: int, turn: int, actor_kind: str, actor_id: int) -> dict[str, Any]:
    tf = tarfile.open(turns_path)
    member = f"turns/t{turn:03d}/rst/player{race}.rst"
    try:
        raw = tf.extractfile(member).read()
    except KeyError:
        return {"error": f"no {member}"}
    rst = parse_rst_bytes(raw)
    out: dict[str, Any] = {}
    if actor_kind == "ship":
        ship = next((s for s in rst.ships if int(getattr(s, "ID", -1)) == actor_id), None)
        if ship is not None:
            out["ship"] = {k: v for k, v in vars(ship).items() if isinstance(v, (int, float, str, bool, type(None), list, tuple, dict))}
    elif actor_kind == "planet":
        planet = next((p for p in rst.planets if int(getattr(p, "ID", -1)) == actor_id), None)
        if planet is not None:
            out["planet"] = {k: v for k, v in vars(planet).items() if isinstance(v, (int, float, str, bool, type(None), list, tuple, dict))}
    elif actor_kind == "base":
        base = next((b for b in rst.bases if int(getattr(b, "ID", -1)) == actor_id), None)
        if base is not None:
            out["base"] = {k: v for k, v in vars(base).items() if isinstance(v, (int, float, str, bool, type(None), list, tuple, dict))}
    out["global"] = {
        "race": race,
        "turn": turn,
        "planets": len(rst.planets),
        "ships": len(rst.ships),
        "bases": len(rst.bases),
        "dry_ships": sum(1 for s in rst.ships if int(getattr(s, "eleN", 0) or 0) == 0),
        "own_planets": sum(1 for p in rst.planets if int(getattr(p, "owner", 0) or 0) == race),
    }
    return out


def _top_db_notes(paths: list[str]) -> dict[str, Any]:
    actions = Counter()
    games = 0
    for path in paths:
        if not Path(path).is_file():
            continue
        games += 1
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            for a in rec.get("actions") or []:
                actions[a.get("type")] += 1
    build_keys = ("build_factories", "build_mines", "build_defense")
    build_total = sum(actions[k] for k in build_keys)
    return {
        "games_in_sample": games,
        "build_actions": {k: actions[k] for k in build_keys},
        "build_share": {k: round(actions[k] / build_total, 3) for k in build_keys} if build_total else {},
        "top_actions": dict(actions.most_common(12)),
    }


def _rules_text(strategy_path: str, top_notes: dict[str, Any]) -> str:
    strategy = Path(strategy_path).read_text(encoding="utf-8") if Path(strategy_path).is_file() else ""
    rubric = """\
AUDIT TASK: classify one bot turn action as GOOD or BAD for the player.
BAD means the decision is clearly erroneous: contradicts strategy/PHost rules or the game state, creates a fuel/task dead-end, holds/park a ship without a justified finite exit, sends a ship without enough fuel for the leg/return (or without a paired source), breaks a tanker/tow pair, repeats a ping-pong/rotation with no change, or wastes production/colonization/logistics opportunities.
GOOD means the decision is consistent with the state, strategy rules and PHost mechanics (even if not uniquely optimal).
Rules of thumb from bot audits:
- never keep a dry ship waiting forever: after a wait limit, change role/target or write it off;
- tanker pairs must be atomic and balanced (two matching 0x0B halves, or a planet 0x19 source) and not split by other planners;
- fuel budget: outbound + return - fuel available at target; if target has partial fuel, load the difference; without target refuel take full round-trip reserve;
- rotation/ping-pong must change the target/mission or stop; no endless hold with moving deadline;
- each ship should have one owned, coherent task; no planner should silently overwrite real work with idle hold;
- early wave scouts use cheap hulls + engine 7; wave 2 logistics uses medium/large freighters + engine 9; support/terraformer hulls should be built if available; Merlin should not freeze hub economy.
"""
    return rubric + "\n\nSTRATEGY RULES (user):\n" + strategy[:10000] + "\n\nTOP-PLAYER DB SUMMARY (normalized sample):\n" + json.dumps(top_notes, ensure_ascii=False)


def build_dataset(
    match_dir: str,
    pool_path: str,
    strategy_path: str,
    top_jsonls: list[str],
    *,
    negatives: int = 24,
    seed: int = 7,
) -> tuple[list[dict], dict]:
    logs = str(Path(match_dir) / "logs.tar.gz")
    turns = str(Path(match_dir) / "turns.tar.gz")
    groups = _load_decisions(logs)
    pool = [json.loads(line) for line in Path(pool_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    notes = _top_db_notes(top_jsonls)
    rules = _rules_text(strategy_path, notes)

    examples: list[dict] = []
    used_keys: set[tuple[int, int, str, int]] = set()
    missing_pos = 0
    for entry in pool:
        actor = _actor_key(entry.get("actor"))
        if actor is None:
            missing_pos += 1
            continue
        key = (int(entry["race"]), int(entry["turn"]), actor[0], actor[1])
        if key not in groups:
            missing_pos += 1
            continue
        used_keys.add(key)
        examples.append({
            "label": "bad",
            "source": "pool",
            "race": key[0], "turn": key[1], "actor": f"{key[2]}#{key[3]}",
            "action": entry.get("action"),
            "decision": groups[key],
            "state": _rst_context(turns, key[0], key[1], key[2], key[3]),
            "pool_hint": entry.get("pattern_hint"),
        })

    candidates = [k for k in sorted(groups) if k not in used_keys]
    # Prefer non-empty command groups, and avoid obvious suspicious wording
    suspicious = re.compile(r"(no fuel|dry|hold|parked|waiting for tanker|no tanker|write the wait off|rotation_no_exit|handoff|already at the target|blocked|no reachable destination)", re.I)
    clean = []
    for k in candidates:
        text = " ".join(str(d.get("reason") or "") + " " + str(d.get("summary") or "") for d in groups[k])
        if text and not suspicious.search(text):
            clean.append(k)
    rng = random.Random(seed)
    rng.shuffle(clean)
    chosen = clean[:negatives]
    if len(chosen) < negatives:
        rest = [k for k in candidates if k not in set(chosen)]
        rng.shuffle(rest)
        chosen.extend(rest[:negatives - len(chosen)])
    for key in chosen:
        examples.append({
            "label": "good",
            "source": "non_pool_sample",
            "race": key[0], "turn": key[1], "actor": f"{key[2]}#{key[3]}",
            "action": "; ".join(str(d.get("summary") or "")[:120] for d in groups[key][:2]),
            "decision": groups[key],
            "state": _rst_context(turns, key[0], key[1], key[2], key[3]),
        })
    meta = {
        "pool_entries": len(pool),
        "pool_missing_in_logs": missing_pos,
        "examples": len(examples),
        "positives": sum(1 for e in examples if e["label"] == "bad"),
        "negatives": sum(1 for e in examples if e["label"] == "good"),
        "top_notes": notes,
        "rules_chars": len(rules),
    }
    return examples, {"rules": rules, **meta}


def run_audit_pilot(
    *,
    match_dir: str = DEFAULT_MATCH_DIR,
    pool_path: str = DEFAULT_POOL,
    strategy_path: str = DEFAULT_STRATEGY,
    out_dir: str = "/tmp/opencode/jev-pilot/audit",
    budget_usd: float = 1.0,
    negatives: int = 24,
    seed: int = 7,
    env_file: str = "/home/max/.env",
    top_jsonls: list[str] | None = None,
) -> dict:
    top_jsonls = top_jsonls or sorted(glob.glob("/tmp/opencode/jev-pilot/*.jsonl"))
    # exclude duplicate/old runs if any
    top_jsonls = [p for p in top_jsonls if Path(p).name in {
        "DMB98-4-VPA4.jsonl", "bases-VPA1.jsonl", "bases-VPA10.jsonl",
        "bases-VPA3.jsonl", "bases-VPA9.jsonl",
    }] or top_jsonls
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    examples, meta = build_dataset(match_dir, pool_path, strategy_path, top_jsonls,
                                   negatives=negatives, seed=seed)
    client = OpenRouterJevClient(env_file=env_file, budget_usd=budget_usd,
                                 log_path=out / "calls.jsonl")
    start_credits = client.start_usage
    rows: list[dict] = []
    errors: list[str] = []
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    for ex in examples:
        if client.spent_usd >= budget_usd:
            errors.append("budget stop")
            break
        state = {
            "task": "audit_bot_decision_good_or_bad",
            "rules_and_context": meta["rules"],
            "decision_context": {
                "race": ex["race"], "turn": ex["turn"], "actor": ex["actor"],
                "action_summary": ex["action"], "label_source": ex["source"],
            },
            "decisions": ex["decision"],
            "rst_state": ex["state"],
        }
        questions = {
            "verdict": {
                "type": "choice",
                "instructions": "Classify the bot decision(s) for this actor/turn as BAD (clearly erroneous / violates rules or state) or GOOD (reasonable and rule-consistent). Use the provided rules, state and decision rationale.",
                "criteria": {
                    "bad": "The decision is clearly erroneous: contradicts rules/PHost mechanics or the state, creates a dead-end, unjustified hold/wait, infeasible fuel order, broken pair, pointless rotation/ping-pong, or wastes an opportunity.",
                    "good": "The decision is reasonable and consistent with the strategy rules, state, fuel/task mechanics and available information.",
                },
            },
            "violates_rules": {
                "type": "noul",
                "instructions": "Does this decision violate any explicit rule or PHost constraint in the provided audit context?",
            },
        }
        reply = None
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                reply = client.decide(state, questions, log_context={
                    "task": "audit", "label": ex["label"], "race": ex["race"], "turn": ex["turn"], "actor": ex["actor"],
                })
                last_exc = None
                break
            except BudgetExceeded as exc:
                errors.append(f"BudgetExceeded: {exc}")
                break
            except (OpenRouterError, Exception) as exc:
                last_exc = exc
                # OpenRouter may answer 403 security-policy transiently; back off and retry.
                if attempt < 3 and ("security policy" in str(exc).lower() or "403" in str(exc) or "429" in str(exc)):
                    time.sleep(4 * (attempt + 1))
                    continue
                break
        if reply is None:
            errors.append(f"{type(last_exc).__name__}: {last_exc}")
            if isinstance(last_exc, BudgetExceeded):
                break
            continue
        time.sleep(0.4)
        ans = (reply.response.get("answers") or {}).get("verdict") or {}
        probs = ans.get("probabilities") or {}
        noul = ((reply.response.get("answers") or {}).get("violates_rules") or {}).get("noul")
        rows.append({
            "label": ex["label"], "source": ex["source"],
            "race": ex["race"], "turn": ex["turn"], "actor": ex["actor"],
            "pred": str(ans.get("choice") or ""),
            "probabilities": {str(k): float(v) for k, v in probs.items()},
            "confidence": ans.get("confidence"),
            "noul_violates": noul,
            "latency_ms": reply.latency_ms,
            "cost_usd": reply.cost_usd,
            "model": reply.model,
            "provider": reply.provider,
            "usage": reply.usage,
        })
        _write_progress(out / "results.json", meta, rows, errors, client, start_credits, started_at, False)
    result = _write_progress(out / "results.json", meta, rows, errors, client, start_credits, started_at, True)
    result["examples"] = examples
    return result


def _write_progress(path: Path, meta: dict, rows: list[dict], errors: list[str],
                    client: OpenRouterJevClient, start_credits: float,
                    started_at: str, finished: bool) -> dict:
    labels = [r["label"] for r in rows]
    preds = [r["pred"] for r in rows]
    acc = agreement_metrics(labels, preds)
    # precision/recall/F1 for bad class
    tp = sum(1 for lab, pred in zip(labels, preds) if lab == "bad" and pred == "bad")
    fp = sum(1 for lab, pred in zip(labels, preds) if lab == "good" and pred == "bad")
    fn = sum(1 for lab, pred in zip(labels, preds) if lab == "bad" and pred != "bad")
    tn = sum(1 for lab, pred in zip(labels, preds) if lab == "good" and pred != "bad")
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    majority = Counter(labels).most_common(1)[0][0] if labels else ""
    majority_acc = sum(1 for x in labels if x == majority) / len(labels) if labels else 0.0
    result = {
        "task": "audit_good_bad",
        "started_at": started_at,
        "finished": finished,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S") if finished else None,
        "meta": {k: v for k, v in meta.items() if k != "rules"},
        "calls": len(rows),
        "errors": errors,
        "accuracy": acc.accuracy,
        "majority_label": majority,
        "majority_accuracy": majority_acc,
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision_bad": precision,
        "recall_bad": recall,
        "f1_bad": f1,
        "latency_ms": latency_summary(r["latency_ms"] for r in rows),
        "total_cost_usd": sum(r["cost_usd"] for r in rows),
        "mean_cost_usd": (sum(r["cost_usd"] for r in rows) / len(rows)) if rows else None,
        "spend_credits_delta_usd": client.total_credits_delta_usd,
        "spend_response_cost_usd": client.total_response_cost_usd,
        "rows": rows,
    }
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jev audit pilot: good/bad bot decisions with rules context")
    parser.add_argument("--match-dir", default=DEFAULT_MATCH_DIR)
    parser.add_argument("--pool", default=DEFAULT_POOL)
    parser.add_argument("--strategy", default=DEFAULT_STRATEGY)
    parser.add_argument("--out-dir", default="/tmp/opencode/jev-pilot/audit")
    parser.add_argument("--budget-usd", type=float, default=1.0)
    parser.add_argument("--negatives", type=int, default=24)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--env-file", default="/home/max/.env")
    args = parser.parse_args(argv)
    result = run_audit_pilot(
        match_dir=args.match_dir, pool_path=args.pool, strategy_path=args.strategy,
        out_dir=args.out_dir, budget_usd=args.budget_usd,
        negatives=args.negatives, seed=args.seed, env_file=args.env_file,
    )
    print(json.dumps({k: v for k, v in result.items() if k not in ("rows", "examples")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
