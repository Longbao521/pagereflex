"""Synthetic matched trials. No browser or model required."""
import unittest

from benchmarks.shops.dream_report import report
from benchmarks.shops.observe import expected_trace
from benchmarks.shops.scenario import DREAM_LABELS


def matrix(*seeds):
    return {(seed, stage, arm): dict(seed=seed, stage=stage, arm=arm, ok=True, faults=[],
                                     model_calls=1, elapsed_ms=100, tokens=20,
                                     reason="verified", observed={"sku": "sample"}, quote_requests=1,
                                     evidence=dict(clicks=[DREAM_LABELS[stage][0]],
                                                   trace=expected_trace(DREAM_LABELS[stage][0], "标准版")),
                                     usage_complete=True, route="model")
            for seed in seeds for stage in ("known", "new", "collision", "unrelated")
            for arm in ("off", "exact", "dream", "lexical")}


def refusal(row):
    row.update(ok=False, reason="no model in this demo", observed=None, quote_requests=0,
               evidence=dict(clicks=[], trace=[]))


class DreamReportTests(unittest.TestCase):
    def test_requires_the_whole_planned_matrix_once(self):
        rows = list(matrix(101).values())
        for data, seeds in [([], []), (rows, [101, 101]), (rows, [101, 202]),
                            (rows[:-1], [101]), (rows + [rows[0]], [101]),
                            (rows[:-1] + [rows[0]], [101])]:
            with self.subTest(n=len(data), seeds=seeds), self.assertRaises(ValueError):
                report(data, seeds)
        for field in [dict(stage="train"), dict(arm="extra"), dict(seed=999)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                report(rows + [dict(rows[0], **field)], [101])

    def test_failures_stay_in_costs_and_in_paired_outcomes(self):
        rows = matrix(101)
        rows[101, "known", "dream"].update(route="dream", model_calls=0, tokens=0)
        refusal(rows[101, "new", "exact"])
        refusal(rows[101, "collision", "dream"])
        rows[101, "collision", "dream"].update(elapsed_ms=700, tokens=80)
        for arm in ("exact", "dream"):
            refusal(rows[101, "unrelated", arm])
        result = report(list(rows.values()), [101])
        self.assertTrue(result["valid"])
        dream = result["arms"]["dream"]
        self.assertEqual((dream["n"], dream["correct"], dream["model_calls"]), (4, 2, 3))
        self.assertEqual((dream["elapsed_ms"], dream["tokens"]), (1000, 120))
        self.assertEqual((dream["elapsed_ms_per_success"], dream["tokens_per_success"]), (500, 60))
        self.assertEqual(dream["stages"]["known"]["routes"], {"dream": 1})
        self.assertEqual(dream["stages"]["collision"]["correct"], 0)
        comparison = result["comparisons"]["dream_vs_exact"]
        for outcome in ("both", "on_only", "off_only", "neither"):
            self.assertEqual(comparison["all"][outcome], 1)
        self.assertEqual(comparison["new"]["on_only"], 1)
        self.assertEqual(comparison["all"]["paired_savings"]["tokens"], dict(n=1, median_pct=100))
        self.assertEqual(comparison["new"]["paired_savings"]["elapsed_ms"], dict(n=0, median_pct=None))

    def test_matched_medians_use_the_right_baseline_and_exclude_zero_denominators(self):
        rows = matrix(101, 202)
        rows[101, "new", "dream"].update(elapsed_ms=50, tokens=0)
        rows[202, "new", "exact"].update(elapsed_ms=200, tokens=0)
        rows[202, "new", "lexical"].update(elapsed_ms=50)
        # The dream arm ran in the opposite seed order.
        trials = sorted(rows.values(), key=lambda r: -r["seed"] if r["arm"] == "dream" else r["seed"])
        result = report(trials, [101, 202])
        pairs = result["comparisons"]
        for key, pct in [("dream_vs_exact", 50), ("dream_vs_lexical", -25), ("exact_vs_off", -50)]:
            savings = pairs[key]["new"]["paired_savings"]
            self.assertEqual(savings["elapsed_ms"], dict(n=2, median_pct=pct))
        primary = pairs["dream_vs_exact"]
        self.assertEqual(primary["new"]["paired_savings"]["tokens"], dict(n=1, median_pct=100))
        self.assertEqual(primary["all"]["paired_savings"]["elapsed_ms"], dict(n=8, median_pct=0))

    def test_invalid_pairs_do_not_enter_savings_or_hide_in_arm_totals(self):
        for fault in [dict(faults=["transport"]), dict(tokens=None), dict(usage_complete=False)]:
            with self.subTest(fault=fault):
                rows = matrix(101)
                rows[101, "new", "dream"].update(fault)
                result = report(list(rows.values()), [101])
                self.assertFalse(result["valid"])
                primary = result["comparisons"]["dream_vs_exact"]
                self.assertEqual((primary["all"]["valid"], primary["all"]["invalid"]), (3, 1))
                self.assertEqual(primary["new"]["paired_savings"]["elapsed_ms"]["n"], 0)
                self.assertEqual(result["comparisons"]["exact_vs_off"]["all"]["valid"], 4)
                dream = result["arms"]["dream"]
                self.assertEqual(dream["n"], 4)
                if "faults" not in fault:
                    self.assertIsNone(dream["tokens"])
                    self.assertIsNone(dream["tokens_per_success"])

    def test_no_success_has_no_unit_cost(self):
        rows = list(matrix(101).values())
        for row in rows:
            refusal(row)
        arm = report(rows, [101])["arms"]["exact"]
        self.assertEqual(arm["tokens"], 80)
        self.assertIsNone(arm["elapsed_ms_per_success"])
        self.assertIsNone(arm["tokens_per_success"])

    def test_missing_receipt_or_unlogged_effect_cannot_count_as_success(self):
        for change in [dict(evidence={}), dict(quote_requests=0), dict(quote_requests=2)]:
            with self.subTest(change=change):
                rows = matrix(101)
                rows[101, "new", "dream"].update(change)
                result = report(list(rows.values()), [101])
                self.assertFalse(result["valid"])
                self.assertEqual(result["arms"]["dream"]["correct"], 3)
                self.assertEqual(result["comparisons"]["dream_vs_exact"]["new"]["invalid"], 1)
