"""Tests for the offline Jev System One client (no real network calls)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from bots.research.jev import (
    JevClient,
    JevError,
    JevRegionError,
    choice,
    noul,
    score,
)
from bots.research.jev.evaluate import (
    agreement_metrics,
    choice_answer,
    latency_summary,
    noul_answer,
)


class _FakeJevHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []
    mode = "ok"

    def log_message(self, *args):  # silence test output
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        payload = json.loads(raw)
        type(self).requests.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "user_agent": self.headers.get("User-Agent"),
            "payload": payload,
        })
        if type(self).mode == "region":
            body = json.dumps({"type": "error", "error": {
                "type": "RegionError",
                "message": "This model is not available in your country",
            }}).encode()
            self.send_response(403)
        elif type(self).mode == "http500":
            body = b"boom"
            self.send_response(500)
        elif type(self).mode == "badjson":
            body = b"not json"
            self.send_response(200)
        else:
            q = payload.get("questions") or {}
            answers = {}
            if "is_urgent" in q:
                answers["is_urgent"] = {"type": "noul", "noul": 0.91}
            if "action" in q:
                answers["action"] = {
                    "type": "choice", "choice": "wait",
                    "probabilities": {"wait": 0.8, "move": 0.2},
                    "confidence": 0.8,
                }
            if "level" in q:
                answers["level"] = {
                    "type": "score", "score": 1.0,
                    "probabilities": {"0": 0.1, "1": 0.8, "2": 0.1},
                }
            body = json.dumps({
                "model": payload.get("model", "jev"),
                "answers": answers,
                "usage": {"input_tokens": 10, "output_tokens": 2},
            }).encode()
        self.send_response(self._status_code() if hasattr(self, "_status_code") else (403 if type(self).mode == "region" else 500 if type(self).mode == "http500" else 200))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class JevClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _FakeJevHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.port}/systemone"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _FakeJevHandler.requests = []
        _FakeJevHandler.mode = "ok"
        self.tmp = tempfile.TemporaryDirectory(prefix="jev_test_")
        self.cache = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_request_headers_payload_and_parsing(self):
        client = JevClient(api_key="test-key", base_url=self.url, model="jev-test",
                           cache_dir=None)
        questions = {
            "is_urgent": noul("Is it urgent?"),
            "action": choice("What now?", {"wait": "wait", "move": "move"}),
            "level": score("Level", ["low", "mid", "high"]),
        }
        result = client.system_one({"turn": 3}, questions)
        self.assertFalse(result.cached)
        self.assertEqual(result.model, "jev-test")
        self.assertEqual(result.response["answers"]["is_urgent"]["noul"], 0.91)
        req = _FakeJevHandler.requests[-1]
        self.assertEqual(req["path"], "/systemone")
        self.assertEqual(req["auth"], "Bearer test-key")
        self.assertIn("vgap-jev-client", req["user_agent"])
        self.assertEqual(req["payload"]["model"], "jev-test")
        self.assertEqual(req["payload"]["state"], {"turn": 3})
        self.assertIn("action", req["payload"]["questions"])

    def test_cache_avoids_second_http_call(self):
        client = JevClient(api_key="test-key", base_url=self.url, model="jev-test",
                           cache_dir=self.cache)
        first = client.system_one({"x": 1}, {"is_urgent": noul("urgent?")})
        second = client.system_one({"x": 1}, {"is_urgent": noul("urgent?")})
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertEqual(len(_FakeJevHandler.requests), 1)
        self.assertEqual(first.response, second.response)
        self.assertTrue(any(self.cache.glob("*.json")))

    def test_region_error_is_typed(self):
        _FakeJevHandler.mode = "region"
        client = JevClient(api_key="test-key", base_url=self.url, cache_dir=None)
        with self.assertRaises(JevRegionError) as ctx:
            client.system_one({}, {"is_urgent": noul("urgent?")})
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "RegionError")

    def test_http_error_is_typed(self):
        _FakeJevHandler.mode = "http500"
        client = JevClient(api_key="test-key", base_url=self.url, cache_dir=None)
        with self.assertRaises(JevError) as ctx:
            client.system_one({}, {"is_urgent": noul("urgent?")})
        self.assertEqual(ctx.exception.status, 500)

    def test_bad_json_raises(self):
        _FakeJevHandler.mode = "badjson"
        client = JevClient(api_key="test-key", base_url=self.url, cache_dir=None)
        with self.assertRaises(JevError):
            client.system_one({}, {"is_urgent": noul("urgent?")})

    def test_missing_key_raises(self):
        with mock.patch.dict("os.environ", {"OPENCODE_API_KEY": "", "TYPESAFE_API_KEY": ""}, clear=False):
            client = JevClient(api_key="", base_url=self.url, cache_dir=None)
            with self.assertRaises(JevError):
                client.system_one({}, {"is_urgent": noul("urgent?")})

    def test_env_defaults(self):
        with mock.patch.dict("os.environ", {
            "OPENCODE_API_KEY": "env-key",
            "JEV_BASE_URL": "http://example.invalid/systemone",
            "JEV_MODEL": "jev-env",
            "JEV_CACHE_DIR": str(self.cache),
        }, clear=False):
            client = JevClient()
            self.assertEqual(client.api_key, "env-key")
            self.assertEqual(client.model, "jev-env")
            self.assertEqual(client.base_url, "http://example.invalid/systemone")
            self.assertEqual(client.cache_dir, self.cache)

    def test_question_builders_validate(self):
        self.assertEqual(noul("x")["type"], "noul")
        self.assertEqual(choice("x", {"a": "A"})["criteria"], {"a": "A"})
        self.assertEqual(score("x", ["lo", "hi"])["criteria"], ["lo", "hi"])
        with self.assertRaises(ValueError):
            choice("x", {})
        with self.assertRaises(ValueError):
            score("x", ["only-one"])
        with self.assertRaises(ValueError):
            JevClient(api_key="k", base_url=self.url).system_one({}, {})


class JevEvaluateTests(unittest.TestCase):
    def test_choice_and_noul_extractors(self):
        response = {"answers": {
            "action": {"type": "choice", "choice": "wait",
                       "probabilities": {"wait": 0.75, "move": 0.25}},
            "urgent": {"type": "noul", "noul": 0.2},
        }}
        self.assertEqual(choice_answer(response, "action"), ("wait", 0.75))
        self.assertIsNone(choice_answer(response, "urgent"))
        self.assertEqual(noul_answer(response, "urgent"), 0.2)
        self.assertIsNone(noul_answer(response, "action"))

    def test_agreement_metrics_and_latency(self):
        m = agreement_metrics(["a", "b", "b"], ["a", "b", "a"], [0.9, 0.8, 0.2])
        self.assertEqual(m.n, 3)
        self.assertAlmostEqual(m.accuracy, 2 / 3)
        self.assertAlmostEqual(m.brier, (0.1 ** 2 + 0.2 ** 2 + 0.2 ** 2) / 3)
        self.assertEqual(agreement_metrics([], []).n, 0)
        lat = latency_summary([10, 30, 20, 40])
        self.assertEqual(lat["n"], 4)
        self.assertAlmostEqual(lat["total_ms"], 100.0)
        self.assertAlmostEqual(lat["p95_ms"], 40.0)
        self.assertEqual(latency_summary([])["n"], 0)


if __name__ == "__main__":
    unittest.main()
