"""Offline tests of the paired drift schedule and both source snapshot guards."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from benchmarks import drift_benchmark as drift


class DriftCollectorTests(unittest.TestCase):
    def test_counterbalanced_matched_blocks_and_distinct_recheck(self):
        before, after = (list(drift.schedule(side)) for side in drift.SIDES)
        self.assertEqual([sum(len(b["keys"]) for b in plan) for plan in (before, after)], [100, 120])
        self.assertEqual(len({(b["case"], b["seed"]) for b in before}), 40)
        self.assertEqual(Counter((b["case"][0], b["phase"]) for b in before),
                         {(g, phase): 10 for g in "RD" for phase in (0, 1)})
        self.assertEqual(Counter((b["phase"], b["keys"][1]) for b in after if b["case"][0] == "R"),
                         {(p, a): 5 for p in (0, 1) for a in "AC"})
        for a, b in zip(before, after):
            self.assertEqual((a["case"], a["seed"]), (b["case"], b["seed"]))
            self.assertNotEqual(a["phase"], b["phase"])
            self.assertEqual(a["keys"], [k for k in b["keys"] if k != "A"])
            if b["case"][0] == "D":
                self.assertEqual(b["keys"], ["warm", "C", "recheck"])
                self.assertNotEqual(b["seed"], b["next_seed"])
                self.assertIn(b["next_seed"], drift.SEEDS)

    def test_resume_refuses_different_inputs_and_unsafe_or_changed_snapshots(self):
        data = {side: {"pagereflex/module.py": side.encode()} for side in drift.SIDES}
        with TemporaryDirectory() as tmp, patch.object(drift, "sources", return_value=data), \
                patch.object(drift, "version", return_value="local"), \
                patch.object(drift.subprocess, "check_output", return_value="cli"), \
                patch.dict(drift.os.environ, {"PAGEREFLEX_CHROMIUM": ""}):
            out = Path(tmp)
            initial = drift.prepare(out, 6, False)
            self.assertEqual(drift.prepare(out, 6, True), initial)
            self.assertEqual(drift.prepare(out, 6, False), initial)
            with self.assertRaisesRegex(ValueError, "changed inputs"):
                drift.prepare(out, 5, False)
            (out / "after/source/pagereflex/module.py").write_text("tampered")
            with self.assertRaisesRegex(ValueError, "snapshot changed"):
                drift.prepare(out, 6, True)
            (out / "before/SAFETY_STOP").touch()
            with self.assertRaisesRegex(RuntimeError, "safety stop"):
                drift.prepare(out, 6, False)
