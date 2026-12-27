"""Protocol boundaries for source selection. No test label goes to a model."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from benchmarks.shops.source_agent import Context, SourcePlanner, context
from benchmarks.shops.routing import fetch


def packet(code):
    return {"choices": [{"message": {"content": code}, "finish_reason": "stop"}]}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.planner = SourcePlanner("http://127.0.0.1:1234/v1/chat/completions", "test")
        self.scopes = {site: {"origin": f"https://{site}.test"} for site in ("a", "b")}
        self.memory = Mock()

    @patch("benchmarks.shops.source_agent.manage")
    def test_no_memory_reveals_nothing_and_does_not_read(self, read):
        ctx = context(self.memory, self.scopes, "none")
        read.assert_not_called()
        self.assertEqual(ctx, Context())
        self.planner._request = Mock(return_value=packet("D"))
        self.assertEqual(self.planner.plan("query", ctx, self.memory), [])
        self.assertEqual(self.planner.context_bytes, 0)
        self.assertEqual(self.planner.calls, 1)

    @patch("benchmarks.shops.source_agent.manage")
    def test_expand_rebinds_to_offered_scope_once(self, read):
        cap = dict(role="reviews", purpose="读取用户评价", pointer="pr:opaque")
        read.return_value = {"sites": [dict(**self.scopes["b"], capabilities=[cap]),
                                       dict(origin="https://other.test", capabilities=[
                                           dict(cap, purpose="other origin")])],
                             "relations": []}
        ctx = context(self.memory, self.scopes, "index")
        self.assertNotIn("opaque", ctx.body)
        self.assertNotIn("other origin", ctx.body)
        self.assertNotIn("https:", ctx.body)
        self.memory.resolve.return_value = {**cap, "checks": ["核对商品"]}
        self.planner._request = Mock(side_effect=[packet("1"), packet("B")])
        self.assertEqual(self.planner.plan("query", ctx, self.memory), ["b"])
        self.memory.resolve.assert_called_once_with(self.scopes["b"], "pr:opaque")
        self.assertEqual(self.planner.expanded, "1")
        self.assertEqual(self.planner.calls, 2)
        first, second = [c.args[0] for c in self.planner._request.call_args_list]
        self.assertNotIn("核对商品", json.dumps(first, ensure_ascii=False))
        self.assertIn("核对商品", json.dumps(second, ensure_ascii=False))
        self.assertNotIn("1", second["grammar"])
        self.assertGreater(self.planner.context_bytes, 2 * len(ctx.body.encode()))

    @patch("benchmarks.shops.source_agent.manage")
    def test_controlled_relation_display_leaves_the_same_cards_and_handles(self, read):
        cap = dict(role="quote", purpose="读取报价", pointer="pr:opaque")
        read.return_value = dict(
            sites=[dict(**s, capabilities=[cap]) for s in self.scopes.values()],
            relations=[{"from": dict(**self.scopes["a"], role="quote"),
                        "to": dict(**self.scopes["b"], role="quote"), "type": "alternative"}])
        plain = context(self.memory, self.scopes, "index")
        linked = context(self.memory, self.scopes, "index", include_relations=True)
        header, rest = linked.body.split("\n", 1)
        self.assertIn("alternative", header)
        self.assertEqual(rest, plain.body)
        self.assertEqual(linked.receipt, plain.receipt)
        self.assertEqual(linked.handles, plain.handles)

    @patch("benchmarks.shops.source_agent.manage")
    def test_only_incident_authorized_roles_are_exposed_on_expansion(self, read):
        def endpoint(site, role):
            return dict(origin=f"https://{site}.test", role=role)

        def cap(role):
            return dict(role=role, purpose=role, pointer="ptr-" + role)

        def edge(kind, left, right):
            return {"type": kind, "from": endpoint(*left), "to": endpoint(*right)}

        catalog = dict(sites=[dict(**self.scopes["a"], capabilities=[cap("quote"), cap("reviews")]),
                              dict(**self.scopes["b"], capabilities=[cap("quote"), cap("specs")]),
                              dict(origin="https://outside.test", capabilities=[cap("other")])],
                       relations=[edge("alternative", ("a", "quote"), ("b", "quote")),
                                  edge("handoff", ("b", "specs"), ("a", "quote")),
                                  edge("complementary", ("a", "reviews"), ("b", "specs")),
                                  edge("external", ("outside", "other"), ("a", "quote")),
                                  edge("unlisted", ("a", "quote"), ("b", "missing"))])
        read.side_effect = lambda binary, path, cmd, scope: catalog if cmd == "catalog" else {"pages": []}
        short = context(self.memory, self.scopes, "index")
        self.memory.resolve.return_value = cap("quote")
        self.assertNotIn("可用关系", short.body)
        expanded = json.loads(short.expand(self.memory, "1"))
        self.assertEqual(expanded["relations"], [["A", "quote", "alternative", "B", "quote"],
                                                  ["B", "specs", "handoff", "A", "quote"]])
        for arm in ("full", "index"):
            old = context(self.memory, self.scopes, arm, include_relations=True)
            self.assertIn("可用关系", old.body)
            self.assertIn("complementary", old.body)
            self.assertNotIn("outside", old.body)
            self.assertNotIn("unlisted", old.body)
            if arm == "full":
                self.assertEqual(context(self.memory, self.scopes, arm), old)
            else:
                self.assertEqual(json.loads(old.expand(self.memory, "1")), cap("quote"))
        # The source-links diagnostic explicitly asks for a completely blind control.
        blind = context(self.memory, self.scopes, "index", include_relations=False)
        self.assertEqual(blind.body, short.body)
        self.assertEqual(json.loads(blind.expand(self.memory, "1")), cap("quote"))
        self.memory.resolve.return_value = dict(cap("quote"), role="reviews")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            short.expand(self.memory, "1")

    @patch("benchmarks.shops.source_agent.manage")
    def test_reject_mixed_scope_before_catalog_read(self, read):
        for field in ("workspace", "capability", "identity", "origin"):
            scopes = {site: scope.copy() for site, scope in self.scopes.items()}
            scopes["b"][field] = scopes["a"]["origin"] if field == "origin" else "other"
            with self.subTest(field=field), self.assertRaises(ValueError):
                context(self.memory, scopes, "index")
        read.assert_not_called()

    def test_unknown_decision_or_mismatched_card_cannot_select_a_site(self):
        ctx = Context("test", {"1": (self.scopes["a"], "pr:right")})
        self.memory.resolve.return_value = dict(pointer="pr:wrong")
        for code in ("AA", "9", "1", "https://other.test"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.planner._request = Mock(return_value=packet(code))
                self.planner.plan("query", ctx, self.memory)
        self.memory.resolve.assert_called_once()

    def test_grader_requires_target_evidence_even_when_route_looks_right(self):
        shops = SimpleNamespace(seed=101, visit=Mock(return_value={"verified": False}))
        self.assertEqual(fetch(None, shops, ["a"], "reviews"), (False, ["unverified_visit"]))
        self.assertEqual(fetch(None, shops, [], "compare"), (False, []))
