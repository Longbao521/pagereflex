from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from pagereflex.ax import AXPage, BrowserError
from pagereflex.paths import Action, Node, Scope, Stop, Walk


SEARCH = Action("fill", "searchbox", "搜索商品")
LINK = Action("click", "link", "$model")
OPEN = Action("click", "button", "选择规格")
RENAMED = Action("click", "button", "切换版本")
SCOPE = Scope("demo", "guest", "http://shop-a.test:7000", "read")
BUTTONS = (OPEN, RENAMED)


class PathTests(unittest.TestCase):
    def test_new_object_new_ref_and_no_value_retention(self):
        store = {}
        cold = Walk(store, SCOPE, {"$model": "R1"}, True)
        cold.choose([Node("link", "R1", 500)], (LINK,), lambda: LINK)
        self.assertNotIn(SCOPE, store)
        self.assertEqual(cold.verified()["mode"], "explored")
        self.assertEqual(store[SCOPE], (LINK,))
        warm = Walk(store, SCOPE, {"$model": "R2"}, True)
        node = warm.choose([Node("link", "R1", 500), Node("link", "R2", 9)], (LINK,), self.fail)
        self.assertEqual(node.ref, 9)
        self.assertEqual(warm.verified()["mode"], "reused")
        self.assertNotIn("R2", repr(store))

    def test_repair_needs_new_verification_and_keeps_frozen_copy(self):
        frozen = {SCOPE: (SEARCH, OPEN)}
        live = frozen.copy()
        walk = Walk(live, SCOPE, {}, True)
        walk.choose([Node("searchbox", SEARCH.name, 7)], (SEARCH,), self.fail)
        walk.choose([Node("button", RENAMED.name, 8)], BUTTONS, lambda: RENAMED)
        self.assertFalse(live)
        self.assertEqual(walk.verified(), dict(mode="recovered", hits=1, decisions=1, drift_at=1))
        self.assertEqual(frozen[SCOPE], (SEARCH, OPEN))
        self.assertEqual(live[SCOPE], (SEARCH, RENAMED))

    def test_disabled_ambiguous_or_unapproved_are_never_guessed(self):
        hit = Node("button", OPEN.name, 7)
        for nodes in ([replace(hit, disabled=True)], [hit, replace(hit, ref=8)]):
            with self.assertRaises(Stop):
                store = {SCOPE: (OPEN,)}
                walk = Walk(store, SCOPE, {}, True)
                walk.choose(nodes, BUTTONS, self.fail)
            self.assertNotIn(SCOPE, store)
            self.assertEqual(walk.drift, 0)
        with self.assertRaises(Stop):
            Walk({}, SCOPE, {}, True).choose([hit], (SEARCH,), lambda: OPEN)

    def test_origin_identity_workspace_capability_and_switch(self):
        for fields in (dict(identity="member"), dict(workspace="another"),
                       dict(origin="http://shop-b.test:7000"), dict(capability="other"), {}):
            planner = Mock(return_value=OPEN)
            walk = Walk({SCOPE: (OPEN,)}, replace(SCOPE, **fields), {}, bool(fields))
            walk.choose([Node("button", OPEN.name, 7)], BUTTONS, planner)
            planner.assert_called_once()
            self.assertEqual(walk.hits, 0)

    def test_navigation_retries_only_transient_read_errors(self):
        session = Mock()
        session.send.side_effect = [{}, {}, BrowserError("Execution context was destroyed"),
                                    {"result": {"value": True}}]
        with patch("pagereflex.ax.time.sleep"):
            page = AXPage(session, SCOPE.origin)
        self.assertEqual([call.args[0] for call in session.send.call_args_list],
                         ["Accessibility.enable", "Page.navigate", "Runtime.evaluate", "Runtime.evaluate"])
        session.send.side_effect = BrowserError("connection closed")
        with self.assertRaises(BrowserError):
            page.wait_for("true")
