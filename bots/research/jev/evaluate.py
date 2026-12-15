"""Small evaluation helpers for Jev decision records.

Used by the offline JEV pilot: turn cached/recorded Jev answers into
agreement, calibration and latency metrics. No network access here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass
class AgreementMetrics:
    n: int
    accuracy: float
    brier: float | None


def choice_answer(response: dict, question_id: str) -> tuple[str, float] | None:
    """Return (choice, probability) for a Choice answer, or None."""
    ans = (response.get("answers") or {}).get(question_id)
    if not isinstance(ans, dict) or ans.get("type") != "choice":
        return None
    label = ans.get("choice")
    probs = ans.get("probabilities") or {}
    if label is None:
        return None
    try:
        prob = float(probs.get(label, 0.0))
    except (TypeError, ValueError):
        prob = 0.0
    return str(label), prob


def noul_answer(response: dict, question_id: str) -> float | None:
    ans = (response.get("answers") or {}).get(question_id)
    if not isinstance(ans, dict) or ans.get("type") != "noul":
        return None
    try:
        return float(ans.get("noul"))
    except (TypeError, ValueError):
        return None


def agreement_metrics(labels: Sequence[str], predicted: Sequence[str],
                      probabilities: Sequence[float] | None = None) -> AgreementMetrics:
    if len(labels) != len(predicted):
        raise ValueError("labels and predicted lengths differ")
    n = len(labels)
    if n == 0:
        return AgreementMetrics(0, 0.0, None)
    correct = sum(1 for a, b in zip(labels, predicted) if a == b)
    brier = None
    if probabilities is not None:
        if len(probabilities) != n:
            raise ValueError("probabilities length differs")
        brier = sum((p - (1.0 if guess == truth else 0.0)) ** 2
                    for truth, guess, p in zip(labels, predicted, probabilities)) / n
    return AgreementMetrics(n, correct / n, brier)


def latency_summary(latencies_ms: Iterable[float]) -> dict[str, float]:
    values = sorted(float(x) for x in latencies_ms)
    if not values:
        return {"n": 0, "total_ms": 0.0, "mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0}
    def pct(p: float) -> float:
        if len(values) == 1:
            return values[0]
        idx = min(len(values) - 1, int(round((len(values) - 1) * p)))
        return values[idx]
    return {
        "n": len(values),
        "total_ms": sum(values),
        "mean_ms": sum(values) / len(values),
        "p50_ms": pct(0.5),
        "p95_ms": pct(0.95),
    }
