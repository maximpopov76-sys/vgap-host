"""Pilot evaluation of Jev 1.14 (OpenRouter Decisions API) on top-player DBs.

Runs a small offline benchmark on normalized VPA*.DB turns:
  * planet build choice (factories / mines / defense)
  * base tech choice (Hl / Tl / Wl / El)
Measures accuracy vs actual historical actions, latency, cost, confidence
and whether Jev probabilities can act as a cheap surrogate for ranking
candidate heuristic policy variants (weight balancing prefilter).

Hard budget: OpenRouter spend delta is checked against ``--budget-usd``
(default 1.0). Raw calls are logged to JSONL; aggregate report is Markdown.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections import Counter
from pathlib import Path
from typing import Callable

from .evaluate import agreement_metrics, latency_summary
from .openrouter import BudgetExceeded, OpenRouterError, OpenRouterJevClient

BUILD_LABELS = {
    "build_factories": "factories",
    "build_mines": "mines",
    "build_defense": "defense",
}
TECH_LABELS = {"El": "engines", "Hl": "hulls", "Wl": "weapons", "Tl": "torpedoes"}

BUILD_CRITERIA = {
    "factories": "Build factories (increase industrial production)",
    "mines": "Build mines (increase mineral mining)",
    "defense": "Build planetary defense (defend against invasion)",
}
TECH_CRITERIA = {
    "engines": "Increase engine technology level (El)",
    "hulls": "Increase hull technology level (Hl)",
    "weapons": "Increase beam weapon technology level (Wl)",
    "torpedoes": "Increase torpedo technology level (Tl)",
}


def _load_records(paths: list[str]) -> list[tuple[str, dict]]:
    records: list[tuple[str, dict]] = []
    for path in paths:
        p = Path(path)
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    records.append((p.name, json.loads(line)))
                except json.JSONDecodeError:
                    continue
    return records


def build_examples(records: list[tuple[str, dict]], limit: int, seed: int) -> list[dict]:
    out: list[dict] = []
    for source, record in records:
        meta = record.get("meta") or {}
        state = record.get("state") or {}
        planets = {p.get("id"): p for p in state.get("planets") or []}
        by_planet: dict[int, set[str]] = {}
        for action in record.get("actions") or []:
            label = BUILD_LABELS.get(action.get("type"))
            target = action.get("target") or {}
            if label and target.get("kind") == "planet":
                by_planet.setdefault(target.get("id"), set()).add(label)
        for pid, labels in sorted(by_planet.items()):
            if len(labels) != 1 or pid not in planets:
                continue
            out.append({
                "source": source,
                "race": meta.get("race"),
                "turn": meta.get("turn"),
                "planet": planets[pid],
                "context": {
                    "race": meta.get("race"),
                    "turn": meta.get("turn"),
                    "credits": state.get("credits"),
                    "tech": state.get("tech"),
                },
                "label": next(iter(labels)),
            })
    rng = random.Random(seed)
    rng.shuffle(out)
    return out[:limit]


def tech_examples(records: list[tuple[str, dict]], limit: int, seed: int) -> list[dict]:
    out: list[dict] = []
    for source, record in records:
        meta = record.get("meta") or {}
        state = record.get("state") or {}
        bases = {b.get("id"): b for b in state.get("bases") or []}
        by_base: dict[int, set[str]] = {}
        for action in record.get("actions") or []:
            if action.get("type") != "base_tech_up":
                continue
            delta = action.get("delta") or {}
            field = delta.get("field")
            label = TECH_LABELS.get(field)
            target = action.get("target") or {}
            if label and target.get("kind") == "base":
                by_base.setdefault(target.get("id"), set()).add(label)
        for bid, labels in sorted(by_base.items()):
            if len(labels) != 1 or bid not in bases:
                continue
            out.append({
                "source": source,
                "race": meta.get("race"),
                "turn": meta.get("turn"),
                "base": bases[bid],
                "context": {
                    "race": meta.get("race"),
                    "turn": meta.get("turn"),
                    "credits": state.get("credits"),
                    "tech": state.get("tech"),
                },
                "label": next(iter(labels)),
            })
    rng = random.Random(seed + 1)
    rng.shuffle(out)
    return out[:limit]


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    def ranks(vals: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: vals[i])
        out = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                out[order[k]] = avg
            i = j + 1
        return out
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    denx = sum((a - mx) ** 2 for a in rx) ** 0.5
    deny = sum((b - my) ** 2 for b in ry) ** 0.5
    if denx == 0 or deny == 0:
        return None
    return num / (denx * deny)


def build_policies() -> dict[str, Callable[[dict], str]]:
    def always(c: str):
        return lambda ex: c
    def fewer(field: str, alt: str):
        def fn(ex: dict) -> str:
            p = ex["planet"]
            return field if p.get(field, 0) <= p.get(alt, 0) else alt
        return fn
    def balanced(ex: dict) -> str:
        p = ex["planet"]
        return "factories" if p.get("factories", 0) < p.get("mines", 0) * 1.5 else "mines"
    def minerals(ex: dict) -> str:
        p = ex["planet"]
        total = sum(p.get(k, 0) or 0 for k in ("N", "T", "D", "M"))
        return "mines" if total > 150 else "factories"
    def defense_low(ex: dict) -> str:
        p = ex["planet"]
        if p.get("natives", 0) > 0 and p.get("defense", 0) < 20:
            return "defense"
        return "factories" if p.get("factories", 0) <= p.get("mines", 0) else "mines"
    return {
        "always_factories": always("factories"),
        "always_mines": always("mines"),
        "always_defense": always("defense"),
        "factories_if_fewer": fewer("factories", "mines"),
        "mines_if_fewer": fewer("mines", "factories"),
        "resource_balanced": balanced,
        "minerals_high": minerals,
        "defense_low_natives": defense_low,
    }


def tech_policies() -> dict[str, Callable[[dict], str]]:
    return {
        "always_engines": lambda ex: "engines",
        "always_hulls": lambda ex: "hulls",
        "always_weapons": lambda ex: "weapons",
        "always_torpedoes": lambda ex: "torpedoes",
        "lowest_tech": lambda ex: min(
            ("engines", "hulls", "weapons", "torpedoes"),
            key=lambda k: ex["base"].get("tech", {}).get({"engines": "El", "hulls": "Hl", "weapons": "Wl", "torpedoes": "Tl"}[k], 0),
        ),
    }


def _ask(client: OpenRouterJevClient, ex: dict, task: str) -> dict:
    if task == "build":
        state = {"context": ex["context"], "planet": ex["planet"], "task": "vga_planets_planet_build_choice"}
        questions = {
            "choice": {
                "type": "choice",
                "instructions": "You are an expert VGA Planets player. Given the planet state, which planetary build target should be ordered next? This is a historical top-player game.",
                "criteria": BUILD_CRITERIA,
            }
        }
    else:
        state = {"context": ex["context"], "base": ex["base"], "task": "vga_planets_base_tech_choice"}
        questions = {
            "choice": {
                "type": "choice",
                "instructions": "You are an expert VGA Planets player. Given the starbase state, which technology field should be upgraded next? This is a historical top-player game.",
                "criteria": TECH_CRITERIA,
            }
        }
    reply = client.decide(state, questions, log_context={"task": task, "label": ex["label"], "source": ex["source"], "turn": ex["turn"]})
    ans = (reply.response.get("answers") or {}).get("choice") or {}
    probs = ans.get("probabilities") or {}
    choice = ans.get("choice")
    return {
        "pred": str(choice) if choice is not None else "",
        "probabilities": {str(k): float(v) for k, v in probs.items()},
        "confidence": ans.get("confidence"),
        "latency_ms": reply.latency_ms,
        "cost_usd": reply.cost_usd,
        "routed_model": reply.model,
        "provider": reply.provider,
        "input_tokens": (reply.usage or {}).get("input_tokens"),
        "output_tokens": (reply.usage or {}).get("output_tokens"),
    }


def evaluate_task(
    client: OpenRouterJevClient,
    examples: list[dict],
    task: str,
    policies: dict[str, Callable[[dict], str]],
    budget_stop: float,
) -> dict:
    rows = []
    errors = []
    for ex in examples:
        if client.spent_usd >= budget_stop:
            errors.append("budget stop reached before completing task")
            break
        try:
            res = _ask(client, ex, task)
        except (BudgetExceeded, OpenRouterError, Exception) as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            break
        res.update({"label": ex["label"], "source": ex["source"], "turn": ex["turn"], "race": ex["race"]})
        rows.append(res)
    labels = [r["label"] for r in rows]
    preds = [r["pred"] for r in rows]
    correct_probs = [r["probabilities"].get(r["label"], 0.0) for r in rows]
    acc = agreement_metrics(labels, preds, correct_probs)
    majority = Counter(labels).most_common(1)[0][0] if labels else ""
    majority_acc = sum(1 for x in labels if x == majority) / len(labels) if labels else 0.0
    latency = latency_summary(r["latency_ms"] for r in rows)
    costs = [r["cost_usd"] for r in rows]
    class_counts = Counter(labels)
    pred_counts = Counter(preds)
    # confusion matrix label -> predicted -> count
    confusion: dict[str, dict[str, int]] = {}
    for lab, pred in zip(labels, preds):
        confusion.setdefault(lab, {})
        confusion[lab][pred] = confusion[lab].get(pred, 0) + 1
    # policy actual accuracy vs JEV-surrogate expected accuracy
    policy_rows = []
    if rows:
        for name, fn in policies.items():
            choices = [fn(ex) for ex in examples[:len(rows)]]
            actual = sum(1 for p, r in zip(choices, rows) if p == r["label"]) / len(rows)
            surrogate = sum(r["probabilities"].get(p, 0.0) for p, r in zip(choices, rows)) / len(rows)
            policy_rows.append({"policy": name, "actual_accuracy": actual, "jev_surrogate": surrogate})
        sp = _spearman([p["actual_accuracy"] for p in policy_rows],
                       [p["jev_surrogate"] for p in policy_rows])
    else:
        sp = None
    classes = sorted(set(labels) | {p for r in rows for p in r["probabilities"]})
    multiclass_brier = None
    if rows:
        multiclass_brier = sum(
            sum((r["probabilities"].get(c, 0.0) - (1.0 if c == r["label"] else 0.0)) ** 2 for c in classes)
            for r in rows
        ) / len(rows)
    return {
        "task": task,
        "examples": len(examples),
        "completed": len(rows),
        "errors": errors,
        "accuracy": acc.accuracy,
        "brier_correct_prob": acc.brier,
        "multiclass_brier": multiclass_brier,
        "mean_true_prob": (sum(correct_probs) / len(correct_probs)) if correct_probs else None,
        "mean_correct_prob": (sum(correct_probs) / len(correct_probs)) if correct_probs else None,
        "majority_label": majority,
        "majority_accuracy": majority_acc,
        "class_counts": dict(class_counts),
        "predicted_counts": dict(pred_counts),
        "confusion": confusion,
        "latency_ms": latency,
        "total_cost_usd": sum(costs),
        "mean_cost_usd": (sum(costs) / len(costs)) if costs else None,
        "routed_models": dict(Counter(r["routed_model"] for r in rows)),
        "providers": dict(Counter(r["provider"] for r in rows)),
        "mean_confidence": (sum(float(r["confidence"]) for r in rows if r["confidence"] is not None) / len(rows)) if rows else None,
        "policy_rows": policy_rows,
        "policy_spearman": sp,
        "rows": rows,
    }


def run_pilot(
    jsonl_paths: list[str],
    *,
    out_dir: str,
    budget_usd: float = 1.0,
    build_limit: int = 40,
    tech_limit: int = 30,
    seed: int = 42,
    env_file: str = "/home/max/.env",
) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    records = _load_records(jsonl_paths)
    build = build_examples(records, build_limit, seed)
    tech = tech_examples(records, tech_limit, seed)
    client = OpenRouterJevClient(env_file=env_file, budget_usd=budget_usd,
                                 log_path=out / "calls.jsonl")
    start_credits = client.start_usage
    result = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "budget_usd": budget_usd,
        "start_credits_usage_usd": start_credits,
        "build_dataset_size": len(build),
        "tech_dataset_size": len(tech),
        "tasks": {},
    }
    result["tasks"]["build"] = evaluate_task(client, build, "build", build_policies(), budget_usd)
    result["tasks"]["tech"] = evaluate_task(client, tech, "tech", tech_policies(), budget_usd)
    result["ending_credits_usage_usd"] = client.credits_usage()
    result["spend_credits_delta_usd"] = result["ending_credits_usage_usd"] - start_credits
    result["spend_response_cost_usd"] = client.total_response_cost_usd
    result["calls"] = client.calls
    result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def render_report(result: dict) -> str:
    lines = ["# JEV pilot: эффективность на решениях топ-игроков", ""]
    lines.append("- Модель: `typesafe/jev-1.14` через OpenRouter Decisions API (`/api/v1/decisions`)")
    lines.append(f"- Бюджетный лимит: ${result['budget_usd']:.2f}; фактический расход (OpenRouter credits): ${result.get('spend_credits_delta_usd', 0):.8f}; по usage.cost: ${result.get('spend_response_cost_usd', 0):.8f}")
    lines.append(f"- Вызовов: {result.get('calls', 0)}; период: {result.get('started_at')} — {result.get('finished_at')}")
    lines.append("")
    for task_name, task in result.get("tasks", {}).items():
        lines.append(f"## Задача: {task_name}")
        lines.append(f"- Размер выборки: {task['completed']}/{task['examples']} (ошибок: {len(task['errors'])})")
        lines.append(f"- Accuracy: **{task['accuracy']*100:.1f}%**; majority baseline ({task['majority_label']}): {task['majority_accuracy']*100:.1f}%")
        lines.append(f"- Mean P(правильный класс): {task.get('mean_true_prob')}; multiclass Brier: {task.get('multiclass_brier')}; mean confidence: {task['mean_confidence']}")
        lines.append(f"- Точность по классам: факт {task['class_counts']}, предсказано {task['predicted_counts']}")
        lines.append(f"- Confusion: {json.dumps(task['confusion'], ensure_ascii=False)}")
        lat = task["latency_ms"]
        lines.append(f"- Latency: mean {lat['mean_ms']:.1f} ms, p50 {lat['p50_ms']:.1f}, p95 {lat['p95_ms']:.1f}; общее время вызовов {lat['total_ms']/1000:.1f} с")
        lines.append(f"- Стоимость: всего ${task['total_cost_usd']:.8f}, среднее ${task['mean_cost_usd']:.8f}/вызов")
        lines.append(f"- Routed models: {task['routed_models']}; providers: {task['providers']}")
        if task.get("policy_rows"):
            lines.append("- Кандидаты правил/весов: actual accuracy vs JEV surrogate (средняя вероятность действия политики):")
            lines.append("")
            lines.append("| Политика | actual accuracy | JEV surrogate |")
            lines.append("|---|---:|---:|")
            for row in task["policy_rows"]:
                lines.append(f"| {row['policy']} | {row['actual_accuracy']*100:.1f}% | {row['jev_surrogate']:.4f} |")
            lines.append("")
            lines.append(f"- Spearman(actual, JEV surrogate) = **{task['policy_spearman']}**")
        if task["errors"]:
            lines.append(f"- Ошибки: {task['errors'][:5]}")
        lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Jev pilot on normalized VPA DBs")
    parser.add_argument("jsonl", nargs="+", help="normalized VPA JSONL files")
    parser.add_argument("--out-dir", default="/tmp/opencode/jev-pilot/run")
    parser.add_argument("--budget-usd", type=float, default=1.0)
    parser.add_argument("--build-limit", type=int, default=40)
    parser.add_argument("--tech-limit", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--env-file", default="/home/max/.env")
    parser.add_argument("--report", default=None, help="write Markdown report here")
    args = parser.parse_args(argv)
    result = run_pilot(
        args.jsonl, out_dir=args.out_dir, budget_usd=args.budget_usd,
        build_limit=args.build_limit, tech_limit=args.tech_limit,
        seed=args.seed, env_file=args.env_file,
    )
    report = render_report(result)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
