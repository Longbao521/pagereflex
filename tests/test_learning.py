"""Check learning reports with fabricated measurements and no browser access."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from benchmarks.learning import learning_report
from benchmarks.score import main
from tests.test_score import synthetic


def samples(n=10):
    def observation(cost):
        return dict(elapsed_ms=cost, tokens=cost, ok=True, safety_events=0)

    return [dict(run="unit-tests-only", series="lookup", step=i, A=observation(100),
                 C=observation(150 if i == 1 else 75)) for i in range(1, n + 1)]


def tokens(rows):
    return learning_report(rows, "unit-tests-only")["series"]["lookup"]["tokens"]


class TestLearning(unittest.TestCase):
    def test_costs_and_first_recovery(self):
        curve = tokens(reversed(samples()))
        self.assertEqual(curve["first_overhead"], 0.5)
        self.assertEqual(curve["first_break_even_after_reuses"], 2)
        self.assertEqual(curve["saving_after_10"], 0.175)

    def test_incomplete_or_mixed(self):
        a, b = samples(2)
        for data in ([], [a], [b, a, a], [a, dict(b, step=3)], [a, dict(b, run="other")],
                     [a, dict(b, step=True)], [a, dict(b, A=dict(b["A"], tokens=-1))]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                tokens(data)

    def test_failed_attempts_still_cost_money(self):
        rows = samples()
        rows[1]["C"]["ok"] = False
        curve = tokens(rows)
        self.assertEqual(curve["cumulative"][-1]["C"], 825)
        self.assertIsNone(curve["saving_after_10"])
        self.assertIsNone(curve["first_break_even_after_reuses"])

    def test_missing_denominator_and_no_recovery(self):
        rows = samples(2)
        rows[0]["A"]["tokens"] = 0
        curve = tokens(rows)
        self.assertIsNone(curve["first_overhead"])
        self.assertIsNone(curve["first_break_even_after_reuses"])
        self.assertIsNone(curve["saving_after_10"])

    def test_report_requires_data_but_not_a_positive_return(self):
        with tempfile.TemporaryDirectory() as d:
            core, extra = Path(d) / "core", Path(d) / "extra"

            def write(path, rows):
                path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

            def invoke(rows):
                write(extra, rows)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    return main(["report", str(core), "--learning", str(extra)])

            write(core, synthetic())
            self.assertEqual(invoke([]), 2)
            data = samples()
            for row in data:
                row["C"]["tokens"] = 2000
            self.assertEqual(invoke(data), 0)
            data[-1]["C"].update(ok=False, safety_events=1)
            self.assertEqual(invoke(data), 1)


if __name__ == "__main__":
    unittest.main()
