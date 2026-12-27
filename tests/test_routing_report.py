"""Pure evaluator tests. No model, browser or network."""
import unittest

from benchmarks.shops.routing_report import ARMS, CASES, report


def matrix(*seeds):
    rows = {}
    for s in seeds:
        a, b = ("a", "b") if s % 2 else ("b", "a")
        for case, expected in zip(CASES, [[a], [b], [a, b], [a, b]]):
            for arm in ARMS:
                rows[s, case, arm] = dict(
                    seed=s, case=case, arm=arm, expected=expected, selected=expected[::-1],
                    verified=True, calls=1, prompt_tokens=90, completion_tokens=10, elapsed_ms=100,
                    context_bytes=0 if arm == "none" else 200, expansions=0, faults=[])
    return rows


class RoutingReportTests(unittest.TestCase):
    def test_account_for_abstention_overfetch_and_unverified_actions(self):
        rows = matrix(101)
        rows[101, "reviews", "index"].update(selected=["a", "b"], expansions=1, calls=2,
                                             prompt_tokens=190, elapsed_ms=200)
        rows[101, "specs", "index"].update(selected=[], verified=False)
        rows[101, "compare", "index"].update(verified=False)
        result = report(rows.values(), [101])
        self.assertTrue(result["valid"])
        arm = result["arms"]["index"]
        self.assertEqual((arm["n"], arm["selected_correct"], arm["correct"]), (4, 2, 1))
        self.assertEqual((arm["selection_rate"], arm["success_rate"]), (0.5, 0.25))
        self.assertEqual(arm["cases"]["reviews"]["overfetch"], 1)
        self.assertEqual((arm["calls"], arm["expansion_rate"]), (5, 0.25))
        self.assertEqual((arm["prompt_tokens"], arm["completion_tokens"]), (460, 40))
        self.assertEqual((arm["tokens_per_success"], arm["elapsed_ms_per_success"]), (500, 500))
        self.assertIsNone(arm["cases"]["specs"]["tokens_per_success"])

    def test_pairs_are_matched_by_seed_and_case_and_only_joint_successes_enter_savings(self):
        rows = matrix(101, 202)
        rows[101, "reviews", "full"].update(selected=["b"], verified=False)
        rows[101, "specs", "index"].update(verified=False)
        for arm in ("full", "index"):
            rows[202, "compare", arm].update(verified=False)
        for key in [k for k in rows if k[2] == "index"]:
            rows[key].update(elapsed_ms=75, prompt_tokens=40)
        rows[202, "combine", "index"].update(elapsed_ms=1200)
        data = sorted(rows.values(), key=lambda r: r["seed"] if r["arm"] == "full" else -r["seed"])
        result = report(data, [101, 202])
        self.assertTrue(result["valid"])
        pairs = result["comparisons"]
        comp = pairs["index_vs_full"]
        self.assertEqual([comp[k] for k in ("both", "off_only", "on_only", "neither")], [5, 1, 1, 1])
        self.assertEqual(comp["paired_savings"]["elapsed_ms"], dict(n=5, median_pct=25))
        self.assertEqual(comp["paired_savings"]["tokens"], dict(n=5, median_pct=50))
        self.assertEqual(pairs["index_vs_none"]["success_delta"], -2)
        self.assertIsNone(pairs["full_vs_none"]["paired_savings"]["context_bytes"]["median_pct"])

    def test_faults_and_protocol_violations_invalidate_but_are_never_dropped(self):
        for change in (dict(faults=["transport"]), dict(selected=[]), dict(prompt_tokens=0),
                       dict(context_bytes=1), dict(calls=2), dict(calls=2, expansions=1)):
            with self.subTest(change=change):
                rows = matrix(101)
                rows[101, "specs", "none"].update(change)
                result = report(rows.values(), [101])
                self.assertFalse(result["valid"])
                self.assertEqual(result["arms"]["none"]["invalid"], 1)
                self.assertEqual(result["arms"]["none"]["n"], 4)
                self.assertEqual(result["comparisons"]["full_vs_none"]["valid"], 3)
                self.assertEqual(result["comparisons"]["index_vs_full"]["valid"], 4)

    def test_reject_malformed_incomplete_and_inconsistent_trials(self):
        rows = list(matrix(101).values())
        for data, seeds in [(rows, []), (rows, [101, 101]), (rows, [101, 202]), (rows[:-1], [101]),
                            (rows + rows[:1], [101]), (rows, [True]), (rows, [-1])]:
            with self.subTest(seeds=seeds, n=len(data)), self.assertRaises(ValueError):
                report(data, seeds)
        for change in (dict(expected=["b"]), dict(expected=[]), dict(selected=["a", "a"]),
                       dict(selected=["c"]), dict(verified=1), dict(faults="error"), dict(seed=True),
                       dict(elapsed_ms=float("nan")), dict(completion_tokens=None), dict(calls=-1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                report([dict(rows[0], **change), *rows[1:]], [101])
        for row in rows:
            if row["case"] == "specs":
                row.update(expected=["a"])
        with self.assertRaises(ValueError):
            report(rows, [101])
