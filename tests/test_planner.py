"""Exercise real HTTP serialization and accounting against a loopback test double."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
import os
from threading import Thread
import unittest
from unittest.mock import patch

from benchmarks.shops.planner import OPENAI_ENDPOINT, OPENAI_MODEL, Planner, _openai_key
from benchmarks.shops.source_agent import Context, SourcePlanner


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


class OpenAIPlannerTests(unittest.TestCase):
    def setUp(self):
        _openai_key.cache_clear()
        self.addCleanup(_openai_key.cache_clear)

    def test_requires_key_only_for_the_official_endpoint(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
            Planner(OPENAI_ENDPOINT, OPENAI_MODEL)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-credential"}):
            with self.assertRaises(ValueError):
                Planner("https://example.net/v1/chat/completions", OPENAI_MODEL)
            self.assertIn("OPENAI_API_KEY", os.environ)

    def test_openai_formats_and_meters_button_and_source_choices(self):
        def response(selection):
            return BytesIO(json.dumps({
                "choices": [{"message": {"content": json.dumps({"choice": selection})},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 29, "completion_tokens": 16, "total_tokens": 45},
            }).encode())

        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-credential"}):
            picker = Planner(OPENAI_ENDPOINT, OPENAI_MODEL)
            self.assertNotIn("OPENAI_API_KEY", os.environ)
            source = SourcePlanner(OPENAI_ENDPOINT, OPENAI_MODEL)

        for planner, choices, result, decide in (
            (picker, ["打开", "返回"], "返回", lambda: picker.choose("选择", ["打开", "返回"])),
            (source, list("ABCD"), "B", lambda: source.plan("选店", Context(), None)),
        ):
            with patch.object(planner._client, "open", return_value=response(result)) as send:
                self.assertEqual(decide(), 1 if planner is picker else ["b"])
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, OPENAI_ENDPOINT)
            self.assertEqual(request.get_header("Authorization"), "Bearer test-credential")
            payload = json.loads(request.data)
            self.assertEqual(payload["model"], OPENAI_MODEL)
            self.assertEqual(payload["reasoning_effort"], "low")
            self.assertEqual(payload["max_completion_tokens"], 512)
            self.assertFalse(payload["store"])
            self.assertFalse({"temperature", "max_tokens", "grammar"} & payload.keys())
            schema = payload["response_format"]["json_schema"]
            self.assertTrue(schema["strict"])
            self.assertEqual(schema["schema"]["properties"]["choice"]["enum"], choices)
            self.assertEqual((planner.calls, planner.tokens), (1, 45))
