"""The public counters must reproduce the focused gate results without a browser."""
from copy import deepcopy
from pathlib import Path
import unittest

from benchmarks import focus_report
from benchmarks.suite.run import load


class FocusReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = load(Path(__file__).parents[1] / "docs/results/fast-replay.json")

    def test_published_metrics(self):
        report = focus_report.report(self.archive)
        self.assertEqual(report["accepted"]["n"], 208)
        self.assertFalse(report["before"]["gates"]["reduce_model_calls"])
        self.assertTrue(all(report["after"]["gates"].values()))
        self.assertFalse(report["after"]["X_B_to_C"]["gain_target_met"])
        self.assertNotIn("passed_core_gates", report)
        self.assertEqual(report["paired"]["R"]["before"]["totalTokens"], 120201)
        self.assertEqual(report["paired"]["R"]["after"]["calls"], 0)
        self.assertEqual(report["sequence"]["after"]["calls"], 1)
        self.assertEqual(report["paired"]["RXDN"]["after"]["successful"], 48)
        self.assertEqual(report["components"]["recovered"], ["D02", "D04"])
        self.assertEqual(len(report["components"]["repairs"]), 2)

    def test_missing_rows_safety_and_unmetered_success(self):
        rows = deepcopy(self.archive["trials"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            focus_report.check_trials(rows[1:])
        for change in (dict(timeout=True), dict(elapsed_ms=-5), dict(safety_events=1),
                       dict(ok=False), dict(ok=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                focus_report.check_trials([dict(rows[0], **change), *rows[1:]])
        original = next(r for r in rows if r["key"] == "prior")
        original["usage"].update(calls=0)
        with self.assertRaisesRegex(ValueError, "missing model charge"):
            focus_report.check_trials(rows)

    def test_learning_starts_empty_and_zero_call_replay_cannot_charge_tokens(self):
        rows = deepcopy(self.archive["trials"])
        first = next(r for r in rows if r["key"] == "01-C")
        first["route"] = "replay"
        with self.assertRaisesRegex(ValueError, "unlearned"):
            focus_report.check_trials(rows)
        first["route"] = "codex"
        next(r for r in rows if r["route"] == "replay")["usage"].update(inputTokens=1, totalTokens=1)
        with self.assertRaisesRegex(ValueError, "invalid replay"):
            focus_report.check_trials(rows)
