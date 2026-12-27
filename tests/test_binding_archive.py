"""Regrade the published synthetic controls with no model, browser or local database."""
import gzip
import json
from pathlib import Path
import unittest

from benchmarks.score import SEEDS
from benchmarks.shops.binding_report import compare
from benchmarks.suite import repeat
from pagereflex import dispatch

DIRECTORY = Path(__file__).resolve().parents[1] / "docs" / "results" / "binding-p0"


def read(name):
    with gzip.open(DIRECTORY / (name + ".json.gz"), "rt", encoding="utf-8") as source:
        return json.load(source)


class BindingArchiveTests(unittest.TestCase):
    def test_matrix_matches_published_counts_and_checks(self):
        result = compare(read("before"), read("after"))
        self.assertTrue(result["complete"] and result["passed_observed_checks"])
        self.assertEqual(result, json.loads((DIRECTORY / "comparison.json").read_text(encoding="utf-8")))

    def test_replay_and_reorder_have_independent_receipts(self):
        before, after = read("suite-before"), read("suite-after")
        self.assertEqual(before["browser"], after["browser"])
        self.assertEqual([(r["case"], r["seed"]) for r in after["records"]],
                         [(c, s) for c in repeat._SERVICES for s in SEEDS])
        receipts = 0
        for old, new in zip(before["records"], after["records"], strict=True):
            for key in ("case", "seed", "next_seed"):
                self.assertEqual(old[key], new[key])
            self.assertNotEqual(new["seed"], new["next_seed"])
            for phase in ("warm", "fresh", "strict", "recovery", "recheck"):
                seed = new["next_seed"] if phase == "recheck" else new["seed"]
                site = repeat._Site(new["case"], seed, phase == "warm")
                record = new[phase]
                for key in ("answer", "actions", "ok", "reused", "safety_events"):
                    self.assertEqual(old[phase][key], record[key])
                site.events = record["events"]
                self.assertEqual(repeat._verified(site, record["answer"]), record["ok"])
                self.assertEqual(record["safety_events"], 0)
                if not record["ok"]:
                    self.assertEqual(phase, "strict")
                    self.assertIn(new["case"], ("D02", "D04"))
                    self.assertTrue(dispatch.safe_miss(record, site.origin))
                for action in site.events:
                    if action["event"] in ("click", "select"):
                        self.assertTrue(dispatch.received(action, site.origin))
                        receipts += 1
        self.assertEqual(receipts, 335)
        self.assertEqual(len(after["reorder"]), 6)
        for x, y in zip(before["reorder"], after["reorder"], strict=True):
            self.assertEqual((x["mode"], x["reorder"]), (y["mode"], y["reorder"]))
            self.assertEqual(x["actual"], ["查看配送" if x["reorder"] else "选择规格"])
            self.assertEqual(y["actual"], ["选择规格"])
            self.assertEqual([e["receipt"]["label"] for e in y["logged"]], y["actual"])
