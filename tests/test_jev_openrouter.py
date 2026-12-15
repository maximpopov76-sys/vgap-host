"""Tests for the OpenRouter Decisions API Jev client (mock HTTP server)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from bots.research.jev.openrouter import (
    BudgetExceeded,
    OpenRouterError,
    OpenRouterJevClient,
    load_openrouter_key,
)
from bots.research.jev.pilot import build_policies, tech_policies


class _FakeDecisionsHandler(BaseHTTPRequestHandler):
    calls: list[dict] = []
    usage = 1.0
    cost = 0.001
    mode = "ok"

    def log_message(self, *args):
        pass

    def _send(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/credits":
            self._send(200, {"data": {"total_credits": 10, "total_usage": type(self).usage}})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(n).decode())
        type(self).calls.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "payload": payload,
        })
        if type(self).mode == "error":
            self._send(500, {"error": {"message": "boom"}})
            return
        type(self).usage += type(self).cost
        self._send(200, {
            "id": "gen-test",
            "model": "typesafe/jev-1.14-20261014",
            "provider": "TypeSafe",
            "answers": {
                "choice": {
                    "type": "choice",
                    "choice": "mines",
                    "probabilities": {"factories": 0.2, "mines": 0.7, "defense": 0.1},
                    "confidence": 0.7,
                },
                "flag": {"type": "noul", "noul": 0.8},
            },
            "usage": {"input_tokens": 100, "output_tokens": 10, "cost": type(self).cost},
        })


class OpenRouterJevClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _FakeDecisionsHandler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _FakeDecisionsHandler.calls = []
        _FakeDecisionsHandler.usage = 1.0
        _FakeDecisionsHandler.cost = 0.001
        _FakeDecisionsHandler.mode = "ok"
        self.tmp = tempfile.TemporaryDirectory(prefix="jev_or_")
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_decide_payload_response_and_log(self):
        log = self.tmp_path / "calls.jsonl"
        client = OpenRouterJevClient(api_key="test", base_url=self.base, budget_usd=1.0,
                                     timeout=10, log_path=log)
        questions = {"choice": {"type": "choice", "instructions": "pick",
                                "criteria": {"mines": "m", "factories": "f"}}}
        reply = client.decide({"turn": 1}, questions, log_context={"task": "build"})
        self.assertEqual(reply.response["answers"]["choice"]["choice"], "mines")
        self.assertEqual(reply.provider, "TypeSafe")
        self.assertEqual(reply.model, "typesafe/jev-1.14-20261014")
        self.assertGreaterEqual(reply.cost_usd, 0.001)
        self.assertEqual(client.calls, 1)
        req = _FakeDecisionsHandler.calls[0]
        self.assertEqual(req["path"], "/decisions")
        self.assertEqual(req["auth"], "Bearer test")
        self.assertEqual(req["payload"]["state"], {"turn": 1})
        self.assertEqual(req["payload"]["questions"], questions)
        records = [json.loads(x) for x in log.read_text().splitlines()]
        self.assertEqual(records[0]["task"], "build")
        self.assertAlmostEqual(client.total_response_cost_usd, 0.001, places=6)

    def test_budget_guard_stops_calls(self):
        _FakeDecisionsHandler.cost = 0.6
        client = OpenRouterJevClient(api_key="test", base_url=self.base, budget_usd=1.0, timeout=10)
        q = {"flag": {"type": "noul", "instructions": "x"}}
        client.decide({}, q)
        client.decide({}, q)
        self.assertGreaterEqual(client.spent_usd, 1.0)
        with self.assertRaises(BudgetExceeded):
            client.decide({}, q)
        self.assertEqual(client.calls, 2)

    def test_http_error_is_typed(self):
        _FakeDecisionsHandler.mode = "error"
        client = OpenRouterJevClient(api_key="test", base_url=self.base, budget_usd=1.0, timeout=10)
        with self.assertRaises(OpenRouterError) as ctx:
            client.decide({}, {"flag": {"type": "noul", "instructions": "x"}})
        self.assertEqual(ctx.exception.status, 500)

    def test_empty_questions_rejected(self):
        client = OpenRouterJevClient(api_key="test", base_url=self.base, budget_usd=1.0, timeout=10)
        with self.assertRaises(ValueError):
            client.decide({}, {})

    def test_load_key_from_env_file(self):
        env = self.tmp_path / ".env"
        env.write_text("[OpenRouter]\napi_key = sk-or-v1-testkey123\n", encoding="utf-8")
        self.assertEqual(load_openrouter_key(env), "sk-or-v1-testkey123")
        with mock.patch.dict("os.environ", {"JEV_OPENROUTER_KEY": "", "OPENROUTER_API_KEY": ""}, clear=False):
            self.assertEqual(load_openrouter_key(self.tmp_path / "missing"), "")

    def test_policy_sets(self):
        build = build_policies()
        self.assertIn("always_factories", build)
        ex = {"planet": {"factories": 10, "mines": 20, "defense": 0, "natives": 1000,
                         "N": 100, "T": 100, "D": 100, "M": 100}}
        self.assertEqual(build["always_mines"](ex), "mines")
        self.assertEqual(build["factories_if_fewer"](ex), "factories")
        tech = tech_policies()
        base = {"base": {"tech": {"El": 1, "Hl": 4, "Wl": 2, "Tl": 3}}}
        self.assertEqual(tech["lowest_tech"](base), "engines")


if __name__ == "__main__":
    unittest.main()
