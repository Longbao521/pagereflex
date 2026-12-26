"""Production transport boundaries, metering and matched reporting."""
import unittest
from unittest.mock import patch

from benchmarks.shops.experiment import report
from benchmarks.shops.host import _debug_port
from pagereflex.ax import BrowserError


class ExperimentTests(unittest.TestCase):
    def test_debug_port_can_appear_after_the_initial_page(self):
        replies = [FileNotFoundError(), "", "5123", "51239\n/devtools/browser/random"]
        with patch("pathlib.Path.read_text", side_effect=replies), patch("time.sleep"):
            self.assertEqual(_debug_port("profile"), 51239)

    def test_no_port_does_not_attach_to_a_default_session(self):
        with (patch("pathlib.Path.read_text", return_value="0\n/devtools/browser/random"),
              patch("time.monotonic", side_effect=[0, 1, 8]), patch("time.sleep")):
            with self.assertRaises(BrowserError):
                _debug_port("profile")

    @staticmethod
    def row(arm, **kwargs):
        data = dict(case="R01", seed=101, variant="base", arm=arm, initial_paths=1,
                    faults=[], ok=True, usage_complete=True, tokens=0,
                    elapsed_ms=100, model_calls=0, model_ms=0, paths={})
        return {**data, **kwargs}

    def test_structure_and_learning_cost_are_separate(self):
        result = report([self.row("off", tokens=20, elapsed_ms=200, model_calls=1),
                         self.row("on"), self.row("structure", elapsed_ms=80, initial_paths=0),
                         self.row("cold", tokens=50, elapsed_ms=500, model_calls=1)])
        self.assertEqual(result["paired_savings"]["elapsed_ms"]["median_pct"], 50)
        self.assertEqual(result["paired_savings"]["tokens"]["median_pct"], 100)
        self.assertEqual(result["vs_structure"], dict(n=1, median_pct=-25))
        self.assertEqual(result["cold"]["tokens"], 50)
        self.assertEqual(result["off"]["tokens"], 20)

    def test_invalid_or_failed_attempts_cannot_improve_paired_metrics(self):
        failed = self.row("on", ok=False, elapsed_ms=900)
        results = report([self.row("off"), failed])
        self.assertEqual(results["pairs"]["off_only"], 1)
        self.assertEqual(results["on"]["elapsed_ms"], 900)
        self.assertEqual(results["paired_savings"]["elapsed_ms"]["n"], 0)
        for kwargs in [dict(initial_paths=0), dict(usage_complete=False, tokens=None),
                       dict(faults=["missed timing"])]:
            results = report([self.row("off"), self.row("on", **kwargs)])
            self.assertEqual(results["pairs"]["invalid"], 1)
        with self.assertRaises(ValueError):
            report([self.row("on"), self.row("on")])
