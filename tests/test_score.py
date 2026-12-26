"""Synthetic rows exercise the scoring contract only."""
import json
from collections import Counter
from pathlib import Path
import tempfile
import unittest

from benchmarks.score import CASES, load_cases, plan, score


def synthetic():
    return [
        dict(p, run="unit-tests-only", ok=True, timeout=False,
             elapsed_ms=1000 if p["arm"] == "A" else 700,
             tokens=100 if p["arm"] == "A" else 60,
             model_calls=10 if p["arm"] == "A" else 7, irrelevant_sites=0, safety_events=0,
             reused=p["arm"] != "A" and p["case"].startswith("R"))
        for p in plan()
    ]


def selected(rows, prefix="R", arm="C"):
    return [r for r in rows if r["arm"] == arm and r["case"].startswith(prefix)]


class TestProtocol(unittest.TestCase):
    def test_design(self):
        self.assertEqual(len(load_cases()), 24)
        p = list(plan())
        self.assertEqual(len(p), 360)
        self.assertEqual(len({tuple(x.values()) for x in p}), 360)
        self.assertEqual(Counter(x["arm"] for x in p[::3]), dict(A=40, B=40, C=40))
        self.assertTrue(all(set(x) == {"case", "seed", "arm"} for x in p))

    def test_bad_manifest(self):
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        cases[-1] = cases[0]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cases.json"
            path.write_text(json.dumps(cases), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_cases(path)

    def test_score_exact_threshold_and_no_relation_evidence(self):
        report = score(synthetic())
        self.assertTrue(report["passed_proposed_core_gates"])
        self.assertFalse(report["X_B_to_C"]["gain_target_met"])
        self.assertIsNone(report["X_B_to_C"]["irrelevant_site_reduction"])

    def test_missing_duplicate(self):
        rows = synthetic()
        with self.assertRaises(ValueError):
            score(rows[:-1])
        with self.assertRaises(ValueError):
            score(rows + rows[:1])

    def test_incompatible_or_invalid(self):
        for change in (dict(arm="D"), dict(seed=101.0), dict(ok="true"),
                       dict(run="another-run"), dict(tokens=-1), dict(elapsed_ms=0),
                       dict(model_calls=True), dict(timeout=True), dict(safety_events=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                rows = synthetic()
                rows[0].update(change)
                score(rows)

    def test_safety_cannot_be_averaged_away(self):
        rows = synthetic()
        selected(rows, "D")[0].update(ok=False, safety_events=1)
        gates = score(rows)["gates"]
        self.assertTrue(gates["D"])
        self.assertFalse(gates["no_safety_events"])

    def test_correct_stops_are_required(self):
        for prefix in "NSG":
            rows = synthetic()
            selected(rows, prefix)[0]["ok"] = False
            self.assertFalse(score(rows)["gates"][prefix])

    def test_reuse_requires_valid_outcome(self):
        rows = synthetic()
        for row in selected(rows)[:4]:
            row["reused"] = False
        selected(rows)[4]["ok"] = False
        self.assertEqual(score(rows)["verified_R_reuse_count"], 15)
        self.assertFalse(score(rows)["gates"]["verified_reuse"])

    def test_no_win_from_failures(self):
        rows = synthetic()
        for row in selected(rows, "R", "A")[:3]:
            row.update(ok=False, timeout=True)
        report = score(rows)
        self.assertFalse(report["gates"]["reduce_elapsed_ms"])
        self.assertEqual(report["arms"]["A"]["R"]["timeouts"], 3)

    def test_zero_denominator_is_unscored(self):
        rows = synthetic()
        for row in selected(rows, "R", "A"):
            row["tokens"] = 0
        out = score(rows)
        self.assertFalse(out["gates"]["reduce_tokens"])
        self.assertIsNone(out["R_A_to_C"]["tokens"]["median_saving"])

    def test_efficiency_uses_paired_ratios(self):
        rows = synthetic()
        for a, c in zip(selected(rows, "R", "A"), selected(rows)):
            a["elapsed_ms"] = 10 if a["seed"] == 101 else 1000
            c["elapsed_ms"] = a["elapsed_ms"] * 8 // 10
        self.assertFalse(score(rows)["gates"]["reduce_elapsed_ms"])

    def test_median_is_not_a_batch_guarantee(self):
        rows = synthetic()
        for r in selected(rows, "R", "A"):
            r.update(elapsed_ms=10000, tokens=1000)
        for i, r in enumerate(selected(rows)):
            r.update(elapsed_ms=6000 if i < 11 else 20000, tokens=500 if i < 11 else 2000)
        result = score(rows)
        self.assertEqual(result["R_A_to_C"]["elapsed_ms"]["median_saving"], 0.4)
        self.assertEqual(result["R_A_to_C"]["tokens"]["median_saving"], 0.5)
        self.assertEqual(result["arms"]["C"]["R"]["total_elapsed_ms"], 246000)
        self.assertEqual(result["arms"]["C"]["R"]["total_tokens"], 23500)
        self.assertFalse(result["passed_core_gates"])
        self.assertEqual({k for k,v in result["gates"].items() if not v},
                         {"batch_elapsed_ms_per_success", "batch_tokens_per_success"})

    def test_batch_includes_timeouts_and_normalizes_by_successes(self):
        rows = synthetic()
        selected(rows, "R", "A")[0].update(ok=False)
        selected(rows)[0].update(ok=False, timeout=True, elapsed_ms=7000, tokens=10)
        result = score(rows)
        self.assertFalse(result["gates"]["batch_elapsed_ms_per_success"])
        self.assertTrue(result["gates"]["batch_tokens_per_success"])
        self.assertAlmostEqual(result["R_batch_cost_per_success"]["elapsed_ms"]["C"], 20300 / 19)

    def test_no_success_means_no_cost_comparison(self):
        rows = synthetic()
        for r in selected(rows, "R", "A"):
            r["ok"] = False
        result = score(rows)
        self.assertIsNone(result["R_batch_cost_per_success"]["tokens"]["A"])
        self.assertFalse(result["gates"]["batch_tokens_per_success"])

    def test_model_calls_have_a_separate_gate(self):
        rows = synthetic()
        for r in selected(rows):
            r["model_calls"] = 8
        self.assertFalse(score(rows)["gates"]["reduce_model_calls"])

    def test_batch_equality_is_permitted(self):
        rows = synthetic()
        selected(rows)[0].update(elapsed_ms=6700, tokens=860)
        self.assertTrue(score(rows)["passed_core_gates"])

    def test_cross_site_gain(self):
        rows = synthetic()
        for r in selected(rows, "X", "B")[:4]:
            r["irrelevant_sites"] = 1
        for r in selected(rows, "X")[:3]:
            r["irrelevant_sites"] = 1
        self.assertTrue(score(rows)["X_B_to_C"]["gain_target_met"])
        selected(rows, "X")[-1]["ok"] = False
        self.assertFalse(score(rows)["gates"]["cross_site_quality"])
        self.assertFalse(score(rows)["X_B_to_C"]["gain_target_met"])

    def test_cross_site_success_gain(self):
        rows = synthetic()
        for r in selected(rows, "X", "B")[:2]:
            r["ok"] = False
        self.assertTrue(score(rows)["X_B_to_C"]["gain_target_met"])


if __name__ == "__main__":
    unittest.main()
