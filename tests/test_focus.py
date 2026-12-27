"""Checks for targeted scoring, trial accounting, and replay provenance."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import os
import unittest
from unittest.mock import Mock, patch

from benchmarks import focus_report
from benchmarks.suite.codex import MODEL
from benchmarks.suite.measure import Meter
from benchmarks.suite.run import Recorder, focused_blocks, write_once
from benchmarks.suite_report import accepted, validate_actions, verify_dispatch, verify_walk
from pagereflex.dispatch import BINDING_VERSION


class FocusTests(unittest.TestCase):
    def test_balanced_previous_policy_control_and_separate_followups(self):
        groups = list(focused_blocks())
        self.assertEqual(len(groups), 48)
        self.assertEqual(sum(len(arms) for _, _, arms in groups), 136)
        for group, ref in (("R", "A"), ("X", "B")):
            arms = [a for c, s, a in groups if c.startswith(group)]
            self.assertEqual(len(arms), 20)
            self.assertTrue(all(set(a) == {ref, "prior", "C"} for a in arms))
            self.assertEqual(sum(a.index("prior") < a.index("C") for a in arms), 10)
        self.assertEqual(sum(len(s) for _, s in focus_report.schedule()), 208)

    def test_reject_unmetered_success_and_orphan_replay(self):
        row = dict(route="codex", case="R01", seed=101, arm="C", warm=False, ok=True,
                   memory={}, usage=Meter(lambda _: None).summary())
        with self.assertRaisesRegex(ValueError, "unmetered"):
            verify_dispatch(row, [], {})
        with self.assertRaisesRegex(ValueError, "unverified"):
            verify_dispatch(dict(row, route="replay", ok=False), [], {})

    def test_wrong_target_even_if_steps_were_marked_reused(self):
        origin = "https://shop.test"
        event = dict(event="click", role="link", label="晴川 R1", method="reused", value=None)
        event["receipt"] = dict(event, source=origin+"/", destination=origin+"/item")
        row = dict(case="R01", answer={"facts": {}},
                   memory={"binding_version": BINDING_VERSION, "state": "active",
                           "scope": {"origin": origin},
                           "steps": [dict(verb="click", role="link", name="$target")]}, events=[event])
        verify_walk(row, "晴川 R1")
        with self.assertRaisesRegex(ValueError, "bound control"):
            verify_walk(row, "晴川 R2")

    def test_replay_miss_is_charged_even_on_failure(self):
        url = "https://calendar.test/"
        step = dict(event="select", role="combobox", label="城市", value="南湾", method="reused")
        step["receipt"] = dict(step, source=url, destination="")
        attempt = dict(reason="replay_miss", actions=2, hits=1, drift_at=1,
                       events=[dict(event="page", url=url), step,
                               dict(event="action_failed", state="not_sent", reason="replay_miss", step=1)])
        row = dict(case="D04", seed=101, ok=False, events=[], actions=2, reused=False,
                   irrelevant_sites=0, replay_attempt=attempt)
        validate_actions(row)
        with self.assertRaisesRegex(ValueError, "action count"):
            validate_actions(dict(row, actions=0))
        attempt["events"][-1]["state"] = "unknown"
        with self.assertRaisesRegex(ValueError, "failed replay"):
            validate_actions(row)
        attempt["events"][-1]["state"] = "not_sent"
        attempt["events"][1]["method"] = "explored"
        with self.assertRaisesRegex(ValueError, "failed replay"):
            validate_actions(row)

    @unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
    def test_cold_replay_recovery_and_repair_logs(self):
        # A deterministic stub drives the identical collector. No external model is used.
        from playwright.sync_api import sync_playwright

        def choose(menu, handles, *, notify, **kwargs):
            notify(dict(kind="request", model=MODEL))
            notify(dict(kind="usage", usage=dict(inputTokens=10, cachedInputTokens=0,
                                                  outputTokens=8, totalTokens=18), calls=1))
            if "shop" in menu["sites"]:
                return dict(operation="quote", sites=["shop"], expand="")
            if "calendar" in menu["sites"]:
                return dict(operation="availability", sites=["calendar"], expand="")
            return dict(operation="research", sites=["forum", "a", "b"], expand="")

        with TemporaryDirectory() as folder, sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"],
                                         args=["--disable-gpu"])
            try:
                for case in ("R01", "D04", "X01"):
                    name = case + "-101"
                    path = Path(folder) / name / "attempt-001"
                    path.mkdir(parents=True)
                    agent = Mock()
                    agent.choose.side_effect = choose
                    # With no approved detours the original Codex fallback must still work.
                    with patch("benchmarks.suite.repeat.detours", return_value=()):
                        Recorder(path, browser, agent, Event()).collect(case, 101, ["prior", "C"])
                    write_once(path.parent / "complete.json", dict(attempt=path.name, chromium=browser.version))
                    keys = ["warm", "prior", "C"] + (["recheck"] if case == "D04" else [])
                    rows, _ = accepted(Path(folder), name, keys)
                    row = rows["C"]
                    self.assertTrue(row["ok"])
                    if case == "R01":
                        self.assertEqual(agent.choose.call_count, 2)
                        self.assertEqual(row["usage"]["calls"], 0)
                        self.assertNotEqual(row["answer"], rows["warm"]["answer"])
                        bad = deepcopy(row)
                        bad["events"][1]["label"] = "晴川 R1"
                        write_once(path / "C.json", bad)
                        with self.assertRaisesRegex(ValueError, "bound control"):
                            accepted(Path(folder), name, keys)
                    elif case == "D04":
                        self.assertEqual(row["route"], "fallback")
                        self.assertGreater(row["replay_attempt"]["actions"], 1)
                        self.assertEqual(row["usage"]["calls"], 1)
                        self.assertEqual(rows["recheck"]["route"], "replay")
                        self.assertEqual(agent.choose.call_count, 3)
                    else:
                        self.assertFalse(rows["prior"]["ok"])
                        self.assertEqual(row["repair"]["sites"], ["brand"])
                        self.assertEqual(agent.choose.call_count, 2)
                        self.assertEqual(row["actions"] - rows["prior"]["actions"], row["repair"]["actions"])
            finally:
                browser.close()
