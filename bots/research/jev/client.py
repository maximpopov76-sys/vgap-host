"""Minimal dependency-free client for TypeSafe Jev / OpenCode Zen System One.

Endpoint format (see docs.typesafe.ai):
    POST /systemone
    {"model": "jev-1.13-free", "state": ..., "questions": {...}}

The free OpenCode Zen model is region-restricted in some countries; callers
should handle :class:`JevRegionError` and fall back to cached/mock data.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_BASE_URL = "https://opencode.ai/zen/v1/systemone"
DEFAULT_MODEL = "jev-1.13-free"


class JevError(RuntimeError):
    """Raised when the Jev endpoint returns an error or invalid payload."""

    def __init__(self, message: str, *, status: int | None = None,
                 code: str | None = None, body: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.body = body


class JevRegionError(JevError):
    """The model is not available from the current region (HTTP 403/451)."""


@dataclass
class JevResult:
    response: dict[str, Any]
    model: str
    cached: bool
    elapsed_ms: float
    cache_key: str


class JevClient:
    """Call Jev System One with optional on-disk cache and no SDK dependency."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
        cache_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.api_key = (
            api_key
            or os.environ.get("OPENCODE_API_KEY")
            or os.environ.get("TYPESAFE_API_KEY")
            or ""
        )
        self.base_url = (base_url or os.environ.get("JEV_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.model = model or os.environ.get("JEV_MODEL") or DEFAULT_MODEL
        self.timeout = float(timeout)
        raw_cache = cache_dir or os.environ.get("JEV_CACHE_DIR")
        self.cache_dir = Path(raw_cache) if raw_cache else None

    def _cache_path(self, key: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / f"{key}.json"

    def _payload(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(questions, dict) or not questions:
            raise ValueError("questions must be a non-empty dict")
        return {"model": self.model, "state": state, "questions": questions}

    def _cache_key(self, payload: dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def system_one(self, state: Any, questions: dict[str, Any]) -> JevResult:
        payload = self._payload(state, questions)
        key = self._cache_key(payload)
        cache_path = self._cache_path(key)
        if cache_path is not None and cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and "answers" in cached:
                    return JevResult(cached, self.model, True, 0.0, key)
            except (OSError, json.JSONDecodeError):
                pass

        if not self.api_key:
            raise JevError("No Jev API key: set OPENCODE_API_KEY or TYPESAFE_API_KEY")
        if not self.base_url:
            raise JevError("JEV_BASE_URL is empty")

        request = urllib.request.Request(
            self.base_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "vgap-jev-client/0.1",
            },
            method="POST",
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            code = None
            message = raw[:300]
            try:
                parsed = json.loads(raw)
                err = parsed.get("error") if isinstance(parsed, dict) else None
                if isinstance(err, dict):
                    code = err.get("type") or err.get("code")
                    message = err.get("message") or message
            except json.JSONDecodeError:
                pass
            if exc.code in (403, 451) or code == "RegionError":
                raise JevRegionError(
                    message or "Jev is not available in this region",
                    status=exc.code, code=code, body=raw,
                ) from exc
            raise JevError(message, status=exc.code, code=code, body=raw) from exc
        except urllib.error.URLError as exc:
            raise JevError(f"Jev request failed: {exc.reason}") from exc
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise JevError("Jev returned invalid JSON", body=body) from exc
        if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
            raise JevError("Jev response has no answers", body=body)

        if cache_path is not None:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
                tmp.replace(cache_path)
            except OSError:
                pass
        return JevResult(data, self.model, False, elapsed_ms, key)

    def ask(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        return self.system_one(state, questions).response
