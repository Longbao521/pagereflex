"""Offline checks for the metered report. Never launch Codex in CI."""
from unittest import TestCase
from benchmarks.context_live_report import TASKS, VARIANTS, report, usd


def sample():
    return [dict(variant=v, task=t, i=i, attempt=0, model="gpt-6.2-sol", reset=i == 1,
                 ttft=250, setup=10, correct=True, recover=False, inputTokens=100,
                 cachedInputTokens=60, cacheWriteInputTokens=20, outputTokens=10, totalTokens=110)
            for v in VARIANTS for t in TASKS for i in [1, 2, 9]]


class ContextReportTest(TestCase):
    def test_distinguish_cached_written_and_ordinary(self):
        self.assertAlmostEqual(usd(sample()[0]), (40 + 6 + 50 + 100) / 1e6)
        with self.assertRaises(ValueError):
            usd(dict(sample()[0], cachedInputTokens=99))

    def test_recovery_counts_as_extra_cost_and_one_outcome(self):
        rows = sample()
        rows[2].update(correct=False, recover=True)
        rows.insert(3, dict(rows[2], attempt=1, recover=False, correct=True))
        first = report(rows).splitlines()[2]
        self.assertIn("| 10 | 10 | 60.0% | 1000 | 100 | 250 | 3/3 |", first)
        rows[3].update(correct=False)
        self.assertIn("2/3", report(rows).splitlines()[2])

    def test_refuse_partial_or_duplicate_runs(self):
        rows = sample()
        for invalid in (rows[:-1], rows + rows[:1], [dict(rows[0], totalTokens=0)] + rows[1:]):
            with self.assertRaises(ValueError):
                report(invalid)
