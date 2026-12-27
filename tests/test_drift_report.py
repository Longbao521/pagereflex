"""Keep receipt counterexamples, cold costs and recovered visits distinguishable."""
from copy import deepcopy
from pathlib import Path
import unittest

from benchmarks import drift_report as report
from pagereflex import dispatch
from tests.test_dispatch import record


ARCHIVE = Path(__file__).resolve().parents[1] / "docs/results/drift-2026-12-27.json"


class DriftScoringTests(unittest.TestCase):
    def test_probes_preserve_the_valid_record(self):
        row = dict(record()[-1], key="warm", case="R01", seed=101)
        saved = deepcopy(row)
        counts = report.receipt_probes([row], dispatch.learn)
        self.assertEqual(counts, dict(valid=1, wrong_slot=0, receipt=0, extra=0, unconfirmed=0))
        self.assertEqual(row, saved)

    def test_recompute_separate_costs_and_acceptance(self):
        result = report.summarize(report.run.load(ARCHIVE))
        self.assertTrue(all(result["gates"].values()), result["gates"])
        self.assertEqual(result["durable"], result["repaired"])
        for side in report.run.SIDES:
            self.assertEqual(result["matched_total"][side]["n"], 100)
            self.assertEqual(result["paired"]["RD"][side]["n"], 40)
            for field in ("elapsed_ms", "calls", "totalTokens"):
                self.assertEqual(result["matched_total"][side][field], sum(part[side][field]
                    for part in (result["warm"], result["paired"]["RD"], result["recheck"])))

    def test_no_silent_drops_or_unmetered_success(self):
        data = report.run.load(ARCHIVE)
        rows = data["trials"]["after"]
        with self.assertRaisesRegex(ValueError, "schedule"):
            report.validate(rows[:-1], "after")
        repair = next(r for r in rows if r["route"] == "repair")
        repair["reused"] = True
        with self.assertRaisesRegex(ValueError, "invalid replay"):
            report.validate(rows, "after")
        repair["reused"] = False
        repair["usage"]["calls"] = 1
        with self.assertRaisesRegex(ValueError, "charged replay"):
            report.validate(rows, "after")
        rows[0]["usage"]["calls"] = 0
        with self.assertRaisesRegex(ValueError, "missing model"):
            report.validate(rows, "after")

    def test_correct_fallback_does_not_count_as_automatic_repair(self):
        data = report.run.load(ARCHIVE)
        for row in data["trials"]["after"]:
            if row["route"] == "repair":
                row["route"] = "fallback"
                row["usage"].update(calls=1, inputTokens=20, totalTokens=20)
        result = report.summarize(data)
        self.assertTrue(result["gates"]["changed_quality"])
        self.assertFalse(result["gates"]["automatic_repair"])
        self.assertFalse(result["gates"]["durable_repair"])
