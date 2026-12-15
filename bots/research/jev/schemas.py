"""Typed question helpers for the Jev System One API."""

from __future__ import annotations

from typing import Any, Iterable, Mapping


def noul(instructions: str) -> dict[str, Any]:
    """Yes/no (probability 0..1) question."""
    return {"type": "noul", "instructions": instructions}


def choice(instructions: str, criteria: Mapping[str, str]) -> dict[str, Any]:
    """Multiple-choice question; ``criteria`` maps option id -> description."""
    if not criteria:
        raise ValueError("choice needs at least one criterion")
    return {"type": "choice", "instructions": instructions, "criteria": dict(criteria)}


def score(instructions: str, criteria: Iterable[str]) -> dict[str, Any]:
    """Ordinal score question over an ordered rubric."""
    items = list(criteria)
    if len(items) < 2:
        raise ValueError("score needs at least two criteria")
    return {"type": "score", "instructions": instructions, "criteria": items}
