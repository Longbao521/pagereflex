from unittest import TestCase

from benchmarks.autonomous_report import report, verify


def trial():
    def call(action, path=None):
        row = dict(action=action, inputTokens=900, cachedInputTokens=20, cacheWriteInputTokens=0,
                   outputTokens=20, totalTokens=920, ttft=100, setup=50, model="gpt-6.2-sol",
                   reset=action == "open B")
        if path:
            row["path"] = path
        return row
    return dict(variant="defaults", seed=0, kind="tail", seen=True, failure=None,
                calls=[call("open B", "/"), call("click Aurora 7", "/s"),
                       call("click 256 GB", "/s/256"), call("history 4 0", "/s/256"),
                       call("price 859")])


class AutonomousTest(TestCase):
    def test_verified_recovery(self):
        self.assertTrue(verify(trial()))

    def test_cannot_claim_truncated_price(self):
        row = trial()
        del row["calls"][3]
        with self.assertRaises(ValueError):
            verify(row)
        row.update(seen=False, failure="unverified")
        self.assertFalse(verify(row))

    def test_cannot_substitute_other_observation(self):
        row = trial()
        row["calls"][3]["action"] = "history 3 0"
        with self.assertRaises(ValueError):
            verify(row)

    def test_wrong_price_and_missing_trials(self):
        row = trial()
        row["calls"][-1]["action"] = "price 599"
        with self.assertRaises(ValueError):
            verify(row)
        with self.assertRaises(ValueError):
            report([trial()])
        with self.assertRaises(ValueError):
            report([trial(), trial()])
