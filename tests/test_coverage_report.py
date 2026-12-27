"""Score the fixture matrix without model or browser access."""
import unittest

from benchmarks.shops.coverage_report import ARMS, CASES, report


def matrix(*seeds):
    rows = {}
    for s in seeds:
        reviews, specs = ("a", "b") if s % 2 else ("b", "a")
        for case in CASES:
            minimum = {"reviews": [[reviews]], "specs": [[specs]],
                       "single_quote": [["b"], ["a"]]}.get(case, [["b", "a"]])
            for arm in ARMS:
                calls = int(arm != "oracle")
                rows[s, case, arm] = dict(seed=s, case=case, arm=arm, expected=minimum,
                                          selected=minimum[0][::-1], verified=True, faults=[],
                                          intent_correct=True if arm in ("oracle", "structured") else None,
                                          calls=calls, prompt_tokens=90 * calls, completion_tokens=10 * calls,
                                          elapsed_ms=100)
    return rows


class CoverageReportTests(unittest.TestCase):
    def test_minimal_sources_alternative_quoters_and_all_attempt_costs(self):
        rows = matrix(1, 2)
        rows[1, "single_quote", "structured"].update(selected=["a"])
        rows[2, "single_quote", "structured"].update(selected=["b", "a"])
        rows[1, "specs", "structured"].update(selected=[], verified=False, intent_correct=False)
        rows[2, "combine", "structured"].update(verified=False, elapsed_ms=1100)
        result = report(rows.values(), [1, 2])
        self.assertTrue(result["valid"])
        group = result["arms"]["structured"]
        self.assertEqual((group["selected_correct"], group["correct"], group["overfetch"]), (10, 9, 1))
        self.assertEqual((group["intent_correct"], group["cases"]["single_quote"]["correct"]), (11, 1))
        self.assertEqual((group["prompt_tokens"], group["tokens"]), (1080, 1200))
        self.assertEqual((group["tokens_per_success"], group["elapsed_ms_per_success"]), (133.33, 244.44))
        self.assertIsNone(result["arms"]["none"]["intent_correct"])
        self.assertEqual(result["arms"]["oracle"]["tokens_per_success"], 0)

    def test_pair_on_keys_and_report_changes_only_on_joint_success(self):
        rows = matrix(1)
        rows[1, "reviews", "direct"].update(verified=False)
        rows[1, "specs", "structured"].update(verified=False, selected=[], elapsed_ms=5000)
        for arm in ("direct", "structured"):
            rows[1, "combine", arm].update(verified=False)
        for case in CASES:
            rows[1, case, "direct"].update(calls=2, prompt_tokens=180, elapsed_ms=200)
        rows[1, "compare", "structured"].update(verified=True, intent_correct=False, elapsed_ms=800)
        result = report(reversed(list(rows.values())), [1])
        comp = result["comparisons"]["structured_vs_direct"]
        self.assertEqual([comp[k] for k in ("both", "on_only", "off_only", "neither")], [3, 1, 1, 1])
        self.assertEqual(comp["paired_savings"]["prompt_tokens"], dict(n=3, median_pct=50))
        self.assertEqual(comp["paired_savings"]["elapsed_ms"], dict(n=3, median_pct=50))
        self.assertEqual(result["comparisons"]["structured_vs_none"]["success_delta"], -2)

    def test_metering_errors_faults_and_impossible_verification_are_invalid(self):
        for arm, change in [("none", dict(calls=2)), ("oracle", dict(intent_correct=False)),
                            ("oracle", dict(prompt_tokens=1)), ("direct", dict(calls=3)),
                            ("direct", dict(completion_tokens=0)), ("structured", dict(prompt_tokens=0)),
                            ("structured", dict(selected=[])), ("structured", dict(faults=["lost"]))]:
            with self.subTest(arm=arm, change=change):
                rows = matrix(1)
                rows[1, "reviews", arm].update(change)
                result = report(rows.values(), [1])
                self.assertFalse(result["valid"])
                group = result["arms"][arm]
                self.assertEqual((group["n"], group["invalid"], group["correct"]), (6, 1, 5))
                self.assertIsNone(group["tokens_per_success"])

    def test_reject_bad_matrix_site_sets_and_types(self):
        rows = list(matrix(2).values())
        for data, seeds in [(rows, [2, 2]), (rows, [True]), (rows, []), (rows + rows[:1], [2]),
                            (rows[:-1], [2]), (rows, [1, 2])]:
            with self.assertRaises(ValueError):
                report(data, seeds)
        for change in (dict(expected=[["a"]]), dict(expected=[["b"], ["b"]]), dict(selected=["a", "a"]),
                       dict(selected=["c"]), dict(elapsed_ms=float("nan")), dict(verified=1),
                       dict(seed=False), dict(calls=True), dict(intent_correct=False)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                report([dict(rows[0], **change), *rows[1:]], [2])
