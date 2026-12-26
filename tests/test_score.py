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
             model_calls=1, irrelevant_sites=0, safety_events=0,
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
