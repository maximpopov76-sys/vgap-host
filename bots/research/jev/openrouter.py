"""OpenRouter Decisions API client for TypeSafe Jev 1.14 with a USD budget guard.

OpenRouter exposes ``typesafe/jev-1.14`` through ``POST /api/v1/decisions``
(typed answers: noul / choice / score, with calibrated probabilities).
This module is for offline research pilots only; it enforces a hard spend
limit by checking account usage before/after calls and logging each result.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "typesafe/jev-1.14"


class OpenRouterError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status = status
        self.body = body


class BudgetExceeded(OpenRouterError):
    """Raised when the configured USD spend limit has been reached."""


@dataclass
class OpenRouterReply:
    response: dict[str, Any]
    model: str
    provider: str
    latency_ms: float
    cost_usd: float
    usage: dict[str, Any]
    total_spent_usd: float


def load_openrouter_key(env_file: str | os.PathLike[str] | None = "/home/max/.env") -> str:
    """Load an ``sk-or-`` key from an env/ini file or environment variables."""
    if env_file:
        path = Path(env_file)
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or s.startswith(";"):
                    continue
                value = s.split("=", 1)[1].strip() if "=" in s else s.strip()
                if value.startswith("sk-or-"):
                    return value
    for name in ("JEV_OPENROUTER_KEY", "OPENROUTER_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


class OpenRouterJevClient:
    """Jev Decisions API client with per-call cost logging and a hard budget."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        env_file: str | os.PathLike[str] | None = "/home/max/.env",
        base_url: str = OPENROUTER_BASE,
        model: str = DEFAULT_MODEL,
        budget_usd: float = 1.0,
        timeout: float = 90.0,
        log_path: str | os.PathLike[str] | None = None,
    ) -> None:
        self.api_key = api_key or load_openrouter_key(env_file)
        if not self.api_key:
            raise OpenRouterError("OpenRouter key not found (env or .env file)")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.budget_usd = float(budget_usd)
        self.timeout = float(timeout)
        self.log_path = Path(log_path) if log_path else None
        self.start_usage = self.credits_usage()
        self.total_credits_delta_usd = 0.0
        self.total_response_cost_usd = 0.0
        self.calls = 0
        self.sync_every = 10
        self._last_sync_calls = 0

    def _request_json(self, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "vgap-jev-pilot/0.1",
                "HTTP-Referer": "http://localhost",
                "X-Title": "vgap-jev-eval",
            },
            method="POST" if data is not None else "GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            raise OpenRouterError(raw[:300], status=exc.code, body=raw) from exc
        except urllib.error.URLError as exc:
            raise OpenRouterError(f"OpenRouter request failed: {exc.reason}") from exc

    def credits_usage(self) -> float:
        data = self._request_json("/credits")
        usage = (data.get("data") or {}).get("total_usage")
        if usage is None:
            raise OpenRouterError("OpenRouter /credits returned no total_usage")
        return float(usage)

    @property
    def spent_usd(self) -> float:
        return max(self.total_credits_delta_usd, self.total_response_cost_usd)

    def remaining_budget(self) -> float:
        return max(0.0, self.budget_usd - self.spent_usd)

    def sync_credits(self) -> float:
        """Refresh account usage delta from OpenRouter /credits."""
        usage_now = self.credits_usage()
        self.total_credits_delta_usd = max(self.total_credits_delta_usd, max(0.0, usage_now - self.start_usage))
        self._last_sync_calls = self.calls
        return self.total_credits_delta_usd

    def _log(self, record: dict[str, Any]) -> None:
        if self.log_path is None:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def decide(
        self,
        state: Any,
        questions: dict[str, Any],
        *,
        log_context: dict[str, Any] | None = None,
    ) -> OpenRouterReply:
        if not isinstance(questions, dict) or not questions:
            raise ValueError("questions must be a non-empty dict")
        if self.calls and self.calls == self._last_sync_calls:
            self.sync_credits()
        if self.spent_usd >= self.budget_usd:
            raise BudgetExceeded(f"budget ${self.budget_usd:.4f} reached (spent ${self.spent_usd:.6f})")
        payload = {"model": self.model, "state": state, "questions": questions}
        started = time.perf_counter()
        data = self._request_json("/decisions", body=payload)
        latency_ms = (time.perf_counter() - started) * 1000.0
        usage = data.get("usage") or {}
        try:
            cost = float(usage.get("cost") or 0.0)
        except (TypeError, ValueError):
            cost = 0.0
        self.total_response_cost_usd += cost
        self.calls += 1
        if self.calls - self._last_sync_calls >= self.sync_every:
            try:
                self.sync_credits()
            except OpenRouterError:
                pass
        reply = OpenRouterReply(
            response=data,
            model=str(data.get("model") or self.model),
            provider=str(data.get("provider") or ""),
            latency_ms=latency_ms,
            cost_usd=cost,
            usage=usage,
            total_spent_usd=self.spent_usd,
        )
        record = {
            "ts": time.time(),
            "model": reply.model,
            "provider": reply.provider,
            "latency_ms": round(reply.latency_ms, 2),
            "usage": usage,
            "cost_usd": cost,
            "total_spent_usd": self.spent_usd,
            "answers": data.get("answers"),
        }
        if log_context:
            record.update(log_context)
        self._log(record)
        if self.spent_usd >= self.budget_usd:
            self._log({"event": "budget_reached", "total_spent_usd": self.spent_usd})
        return reply
