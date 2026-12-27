"""Production transport boundaries, metering and matched reporting."""
import unittest
from unittest.mock import patch

from benchmarks.shops.experiment import disclosure_report, report
from benchmarks.shops.host import _debug_port
from benchmarks.shops.observe import expected_trace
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

    def test_disclosures_keep_failed_lookups_and_detect_missing_or_wrong_actions(self):
        def example(arm, order, ok, clicks, calls):
            labels = (["查看配送", "选择规格"] if order == "delivery-first@1"
                      else ["选择规格", "查看配送"])
            reason = "incomplete model choice" if calls else "no unique disclosure button"
            return self.row(arm, ok=ok, phase="warm" if order == "detail@1" else "measure",
                            manifest={"templates": {"a": order}}, model_calls=calls, tokens=10 * calls,
                            events=[dict(event="quote_requested")] if ok else [],
                            verdict={"reason": "verified" if ok else reason},
                            initial_paths=int(arm == "auto" and order != "detail@1"),
                            recipes={}, answer={"offers": []},
                            paths={"a": {"mode": "reused" if arm == "auto" else "explored"}},
                            disclosures={"clicks": clicks, "labels": labels,
                                         "trace": expected_trace("选择规格", "标准版") if ok else [],
                                         "choices": ["选择规格"] if calls else [],
                                         "selected": "选择规格" if calls and ok else None})

        rows = [example("auto", "detail@1", True, [], 0)]
        for order in ("delivery-first@1", "delivery-last@1"):
            rows.extend([example("auto", order, True, ["选择规格"], 0),
                         example("structure", order, False, [], 0),
                         example("auto_empty", order, True, ["选择规格"], 0),
                         example("model", order, False, [], 1)])
        result = disclosure_report(rows)
        self.assertTrue(result["mechanism_verified"])
        self.assertEqual(result["groups"]["auto_empty"]["verified"], 2)
        self.assertEqual(result["groups"]["model"]["verified"], 0)
        self.assertFalse(disclosure_report(rows[:-1])["mechanism_verified"])
        self.assertFalse(disclosure_report(rows + [rows[-1]])["mechanism_verified"])
        rows[4]["verdict"]["reason"] = "invalid host message"
        self.assertFalse(disclosure_report(rows)["mechanism_verified"])
        rows[4] = example("model", "delivery-first@1", True, ["选择规格"], 1)
        self.assertTrue(disclosure_report(rows)["mechanism_verified"])
        rows[4]["disclosures"]["choices"].append("查看配送")
        self.assertFalse(disclosure_report(rows)["mechanism_verified"])
        rows[4]["disclosures"]["choices"].pop()
        rows[3]["disclosures"]["trace"][0]["after"] = "shipping"
        self.assertFalse(disclosure_report(rows)["mechanism_verified"])
        rows[3]["disclosures"]["trace"][0]["after"] = "options"
        rows[1]["disclosures"]["clicks"] = ["查看配送", "选择规格"]
        self.assertFalse(disclosure_report(rows)["mechanism_verified"])
