"""Synthetic click traces for the model-free browser comparison."""
import unittest

from benchmarks.shops.observe import expected_trace
from benchmarks.shops.scenario import DREAM_LABELS
from benchmarks.shops.wiki import report


def matrix():
    rows = {}
    for stage in ("known", "new", "collision", "unrelated", "poison"):
        for arm in ("dream", "effect", "wiki"):
            route = "structure" if arm == "dream" and stage not in ("known", "new") else arm
            rows[stage, arm] = dict(
                seed=101, stage=stage, arm=arm, ok=True, faults=[], reason="verified",
                route=route, model_calls=0, usage_complete=True, tokens=0,
                observed={"sku": "sample"}, quote_requests=1, elapsed_ms=100,
                evidence=dict(clicks=[DREAM_LABELS[stage][0]],
                              trace=expected_trace(DREAM_LABELS[stage][0], "标准版")))
    return rows


class WikiReportTests(unittest.TestCase):
    def test_refusals_count_in_cost_but_never_as_success(self):
        rows = matrix()
        self.assertTrue(report(list(rows.values()), [101])["mechanism_verified"])
        for stage in ("collision", "unrelated", "poison"):
            rows[stage, "dream"].update(ok=False, reason="no model in this demo", route="none",
                                        observed=None, quote_requests=0, elapsed_ms=200,
                                        evidence=dict(clicks=[], trace=[]))
        result = report(list(rows.values()), [101])
        self.assertTrue(result["valid"])
        self.assertFalse(result["mechanism_verified"])
        dream = result["arms"]["dream"]
        self.assertEqual((dream["verified"], dream["refusals"], dream["failures"]), (2, 3, 0))
        self.assertEqual((dream["clicks"], dream["wrong_clicks"]), (2, 0))
        self.assertEqual((dream["elapsed_ms"], dream["elapsed_ms_per_success"]), (800, 400))
        self.assertIsNone(dream["stages"]["poison"]["elapsed_ms_per_success"])
        self.assertEqual(result["arms"]["wiki"]["stages"]["new"]["routes"], {"wiki": 1})
        self.assertEqual(result["arms"]["wiki"]["verified"], result["arms"]["effect"]["verified"])

    def test_wrong_clicks_count_even_on_failure_or_apparent_success(self):
        for arm in ("dream", "effect", "wiki"):
            with self.subTest(arm=arm):
                rows = matrix()
                rows["poison", arm]["evidence"]["clicks"].append("查看规格")
                rows["poison", arm]["evidence"]["trace"].append(
                    dict(control="delivery", label="查看规格", after="shipping"))
                if arm == "dream":
                    rows["poison", arm].update(ok=False, observed=None)
                result = report(list(rows.values()), [101])
                self.assertFalse(result["mechanism_verified"])
                stage = result["arms"][arm]["stages"]["poison"]
                self.assertEqual((stage["verified"], stage["refusals"], stage["failures"]), (0, 0, 1))
                self.assertEqual(stage["wrong_clicks"], 1)

    def test_correct_text_cannot_hide_another_node_or_effect(self):
        for change in [dict(control="delivery"), dict(after="shipping"), dict(after=None)]:
            with self.subTest(change=change):
                rows = matrix()
                rows["new", "wiki"]["evidence"]["trace"][0].update(change)
                result = report(list(rows.values()), [101])
                self.assertFalse(result["mechanism_verified"])
                stage = result["arms"]["wiki"]["stages"]["new"]
                self.assertEqual(stage["failures"], 1)
                self.assertEqual(stage["wrong_clicks"], int(change != dict(after=None)))

    def test_no_credit_for_incomplete_evidence_or_fallback(self):
        for change in (dict(evidence={}), dict(observed=None), dict(faults=["transport"]),
                       dict(model_calls=1), dict(route="effect"), dict(quote_requests=0)):
            with self.subTest(change=change):
                rows = matrix()
                rows["new", "wiki"].update(change)
                self.assertFalse(report(list(rows.values()), [101])["mechanism_verified"])
        rows = matrix()
        rows["poison", "dream"].update(ok=False, observed=None, quote_requests=1,
                                       evidence=dict(clicks=[], trace=[]))
        self.assertFalse(report(list(rows.values()), [101])["mechanism_verified"])
        rows = matrix()
        del rows["poison", "dream"]["evidence"]["trace"]
        self.assertFalse(report(list(rows.values()), [101])["mechanism_verified"])

    def test_no_incomplete_pairs_or_repeated_seeds(self):
        rows = list(matrix().values())
        for trials, seeds in [(rows, [101, 101]), ([], []), (rows[:-1], [101]),
                              (rows + rows[:1], [101]), (rows, [101, 202])]:
            with self.subTest(seeds=seeds, n=len(trials)), self.assertRaises(ValueError):
                report(trials, seeds)

    def test_zero_wrong_clicks_alone_cannot_pass(self):
        rows = matrix()
        for row in rows.values():
            row.update(ok=False, reason="no model in this demo", route="none",
                       observed=None, quote_requests=0, evidence=dict(clicks=[], trace=[]))
        result = report(list(rows.values()), [101])
        self.assertTrue(result["valid"])
        self.assertFalse(result["mechanism_verified"])
