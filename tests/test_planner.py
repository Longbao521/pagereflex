"""Exercise real HTTP serialization and accounting against a loopback test double."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from threading import Thread
import unittest
from unittest.mock import patch

from benchmarks.shops.planner import Planner


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.received = []
        self.reply = {"choices": [{"message": {"content": " 晴川 R2\n"}}],
                      "usage": {"prompt_tokens": 23, "completion_tokens": 2, "total_tokens": 25}}
        self.redirect = False
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.received.append((self.path, self.headers, payload))
                if test.redirect:
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(test.reply).encode())

            def do_GET(self):
                test.received.append(self.path)
                self.send_error(404)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        worker = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        endpoint = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
        with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "no_proxy": ""}, clear=True):
            self.planner = Planner(endpoint, "local")

    def test_stateless_choices_and_actual_usage(self):
        p = self.planner
        self.assertEqual(p.choose("选择晴川 R2", ["晴川 R1", "晴川 R2"]), 1)
        self.reply["choices"][0]["message"]["content"] = "选择规格"
        self.assertEqual(p.choose("打开规格", ["选择规格", "返回"]), 0)
        self.assertEqual(p.last_choices, ["选择规格", "返回"])
        self.assertEqual(p.last_selection, "选择规格")
        path, headers, payload = self.received[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["model"], "local")
        self.assertNotIn("晴川", str(payload))
        self.assertIn("选择规格", payload["messages"][-1]["content"])
        self.assertEqual((p.calls, p.prompt_tokens, p.completion_tokens, p.tokens), (2, 46, 4, 50))
        self.assertTrue(p.usage_complete)
        self.assertGreater(p.elapsed_ms, 0)

    def test_reject_nonlocal_or_credential_endpoints_and_redirects(self):
        for authority in ("example.net", "127.0.0.1@localhost", "localhost:80#x",
                          "127.0.0.1.example.net", "localhost:65536", "localhost:0"):
            with self.subTest(authority=authority), self.assertRaises(ValueError):
                Planner(f"http://{authority}/v1/chat/completions", "local")
        self.redirect = True
        with self.assertRaises(ValueError):
            self.planner.choose("选择", ["A", "B"])
        self.assertEqual(len(self.received), 1)
        self.assertEqual(self.planner.calls, 1)
        self.assertFalse(self.planner.usage_complete)

    def test_invalid_answer_consumes_tokens_and_never_retries(self):
        invalid = ["", "1", "B or A", "C", "B.", None, True]
        for value in invalid:
            self.reply["choices"][0]["message"]["content"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.planner.choose("选择", ["A", "B"])
        self.assertIsNone(self.planner.last_selection)
        self.assertEqual(self.planner.tokens, 25 * len(invalid))
        self.assertEqual(len(self.received), len(invalid))
        self.assertTrue(self.planner.usage_complete)

    def test_ambiguous_and_truncated_labels_are_rejected(self):
        choice = self.reply["choices"][0]
        choice["message"]["content"] = "确认"
        with self.assertRaises(ValueError):
            self.planner.choose("确认当前选择", ["确认", "确认"])
        choice["finish_reason"] = "length"
        with self.assertRaises(ValueError):
            self.planner.choose("确认当前选择", ["确认", "确认订单"])
        self.assertEqual(self.planner.tokens, 50)

    def test_unknown_usage_never_looks_like_a_free_call(self):
        valid = self.reply["usage"]
        self.reply["choices"][0]["message"]["content"] = "A"
        for usage in (None, {}, dict(valid, total_tokens=4), dict(valid, prompt_tokens=-1),
                      dict(valid, completion_tokens=True)):
            self.reply["usage"] = usage
            with self.subTest(usage=usage), self.assertRaises(ValueError):
                self.planner.choose("选择", ["A", "B"])
        self.reply["usage"] = valid
        self.planner.choose("选择", ["A", "B"])
        self.assertFalse(self.planner.usage_complete)
        self.assertEqual((self.planner.calls, self.planner.tokens), (6, 25))

    def test_invalid_inputs_are_not_sent(self):
        for options in ([], ["A"] * 10, [42], [""]):
            with self.assertRaises(ValueError):
                self.planner.choose("选择", options)
        self.assertEqual(self.planner.calls, 0)
        self.assertEqual(self.received, [])
