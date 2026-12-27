"""Check the trusted boundary between evidence requests, site plans and live reads."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock

from benchmarks.shops.coverage import approve, reference, verify
from benchmarks.shops.memory import Memory
from benchmarks.shops.portals import TEST, expected


class CoverageTests(TestCase):
    def setUp(self):
        self.scopes = {site: dict(origin=f"https://{site}.test", capability="public-discovery",
                                  workspace="workspace") for site in "ab"}
        self.plan = dict(status="covered", gaps=[], selected=[
            dict(origin=s["origin"], bindings=[dict(type="quote", fields=[], pointer=site)])
            for site, s in self.scopes.items()
        ])
        self.memory = Memory(None, None)

    def test_no_navigation_for_abstention_or_gap(self):
        self.memory.plan_sources = Mock(return_value=dict(status="gap", gaps=[{"missing": 1}], selected=[]))
        self.memory.resolve = Mock()
        self.assertEqual(approve(self.memory, self.scopes, TEST, []), ([], {}, "abstain"))
        self.memory.plan_sources.assert_not_called()
        self.assertEqual(approve(self.memory, self.scopes, TEST, reference("compare")), ([], {}, "gap"))
        self.memory.resolve.assert_not_called()

    def test_scope_mismatch_rejected_before_plan(self):
        self.scopes["b"]["workspace"] = "other"
        with self.assertRaises(ValueError):
            self.memory.plan_sources(self.scopes, TEST, reference("compare"))

    def test_do_not_navigate_on_truncated_plan_or_changed_card(self):
        self.memory.plan_sources = Mock(return_value=self.plan)
        self.memory.resolve = Mock(return_value=dict(role="quote", effect="read", tags=[]))
        bad = deepcopy(self.plan)
        bad["selected"].pop()
        with self.assertRaises(ValueError):
            self.memory.confirm_sources(self.scopes, bad, product=TEST, requirements=reference("compare"))
        self.memory.resolve.assert_not_called()
        self.memory.resolve.return_value["effect"] = "write"
        with self.assertRaises(ValueError):
            approve(self.memory, self.scopes, TEST, reference("compare"))

    def test_distinct_sites_and_only_bound_roles_can_count(self):
        shops = Mock(seed=1)
        shops.visit.side_effect = lambda browser, site, model: dict(
            verified=True, observed=expected(1, site, model))
        self.assertEqual(verify(None, shops, ["a", "a"], reference("compare"), None),
                         (False, ["duplicate_source"]))
        shops.visit.assert_not_called()
        sites = ["a", "b"]
        bindings = {"a": ["quote"], "b": ["quote"]}
        self.assertEqual(verify(None, shops, sites, reference("reviews_compare"), bindings), (False, []))
        bindings["a"].append("reviews")
        self.assertEqual(verify(None, shops, sites, reference("reviews_compare"), bindings), (True, []))
