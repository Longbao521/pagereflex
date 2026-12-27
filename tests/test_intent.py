"""Intent extraction is site-blind, constrained, and charged even on refusal."""
import json
import unittest
from unittest.mock import Mock, MagicMock

from benchmarks.shops.intent import IntentPlanner, _LABELS, _requirements


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.planner = IntentPlanner("http://127.0.0.1:1234/v1/chat/completions", "test")

    def test_combines_independent_fields_and_deduplicates(self):
        review, specs, weight, price, compare = _LABELS
        self.assertEqual(_requirements("、".join([review, weight, compare])), [
            dict(type="reviews", sources=1), dict(type="specs", sources=1, fields=["weight"]),
            dict(type="quote", sources=2)])
        self.assertEqual(_requirements("、".join([specs, specs, weight])),
                         [dict(type="specs", fields=["weight"], sources=1)])
        self.assertEqual(_requirements("、".join([price, compare])), [dict(type="quote", sources=2)])
        self.assertEqual(_requirements(price), [dict(type="quote", sources=1)])
        self.assertEqual(_requirements(specs), [dict(type="specs", sources=1)])
        self.assertEqual(_requirements("其他"), [])

    def test_metered_once_without_site_context(self):
        reply = {"usage": dict(prompt_tokens=62, completion_tokens=4),
                 "choices": [{"finish_reason": "stop", "message": {"content": _LABELS[0]}}]}
        client = MagicMock()
        client.open.return_value.__enter__.return_value.read.return_value = json.dumps(reply).encode()
        self.planner._client = client
        # A synthetic answer unlike the prompt checks that only the returned
        # tags determine the requested evidence.
        self.assertEqual(self.planner.extract("查净重"), [dict(type="reviews", sources=1)])
        client.open.assert_called_once()
        payload = json.loads(client.open.call_args.args[0].data)
        self.assertEqual(self.planner.tokens, 66)
        self.assertIn("查净重", payload["messages"][1]["content"])
        self.assertNotIn("https:", str(payload))
        self.assertIn("root ::=", payload["grammar"])
        self.assertEqual(self.planner.calls, 1)

    def test_malformed_output_never_silently_becomes_a_route(self):
        for text in ["", "shop-a", "、".join(_LABELS), "其他、净重", None, 0]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                _requirements(text)
        self.planner._request = Mock(return_value={
            "choices": [{"finish_reason": "length", "message": {"content": _LABELS[0]}}]})
        with self.assertRaises(ValueError):
            self.planner.extract("查询")
        self.planner._request.side_effect = ValueError("model unavailable")
        with self.assertRaises(ValueError):
            self.planner.extract("查询")
        self.assertFalse(self.planner.usage_complete)
        self.assertEqual(self.planner.calls, 2)

    def test_invalid_goals_do_not_query_model(self):
        for goal in (" ", None, "问" * 1025):
            with self.assertRaises(ValueError):
                self.planner.extract(goal)
        self.assertEqual(self.planner.calls, 0)
