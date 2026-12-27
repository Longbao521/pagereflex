"""Local repair must preserve the original scope, final action and receipts."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from benchmarks.suite import repeat
from benchmarks.suite.codex import MODEL
from benchmarks.suite.measure import trial
from benchmarks.suite.run import Recorder, write_once
from benchmarks.suite_report import accepted
from pagereflex import recovery
from pagereflex.paths import Action, Node, Scope, Stop, Walk


class RepairTests(unittest.TestCase):
    def test_no_unapproved_or_second_edit(self):
        first = Action("click", "link", "logs")
        final = Action("click", "link", "stable")
        menu = Action("click", "link", "menu")
        history = Action("click", "link", "versions")
        scope = Scope("test", "guest", "https://example.test", "read")
        change = recovery.Detour(first, (menu, history))
        self.assertIsNone(change.apply((first,), 0))
        self.assertIsNone(change.apply((first, final), 1))
        walk = Walk({scope: (first, final)}, scope, {}, reuse=True)
        walk.drift = 0
        repair = recovery.Repair([change])
        node = Node("link", "menu", 1)
        for nodes in ([], [node, node], [Node("link", "menu", 1, True)]):
            with self.assertRaises(Stop):
                repair.choose(walk, (menu,), nodes)
        with self.assertRaises(Stop):
            recovery.Repair([change, change]).choose(walk, (menu,), [node])
        self.assertEqual(repair.choose(walk, (menu,), [node]), menu)
        walk.steps.append(menu)
        with self.assertRaises(Stop):
            repair.choose(walk, (menu,), [node])


def choose(menu, handles, *, notify, **kwargs):
    notify(dict(kind="request", model=MODEL))
    notify(dict(kind="usage", usage=dict(inputTokens=8, cachedInputTokens=0,
                                         outputTokens=4, totalTokens=12), calls=1))
    op = "releases" if "project" in menu["sites"] else "availability"
    return dict(sites=list(menu["sites"]), operation=op, expand="")


@unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
class BrowserRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"])
        cls.addClassCleanup(cls.browser.close)

    def test_metered_learning_then_one_repair_and_verified_replay(self):
        for case, hits in (("D02", 0), ("D04", 1)):
            with self.subTest(case=case), TemporaryDirectory() as folder:
                path = Path(folder) / (case + "-101") / "attempt-001"
                path.mkdir(parents=True)
                agent = Mock()
                agent.choose.side_effect = choose
                rec = Recorder(path, self.browser, agent, Event())
                old = rec.take("warm", case, 101, "C", {}, warm=True)["memory"]
                frozen = deepcopy(old)
                row = rec.take("C", case, 101, "C", old)
                self.assertTrue(row["ok"], row)
                self.assertEqual((row["route"], row["mode"], row["hits"]), ("repair", "recovered", hits))
                self.assertEqual(row["actions"], len(old["steps"]) + 2)
                self.assertFalse(row["reused"])
                self.assertEqual(old, frozen)
                self.assertNotEqual(old["dispatch"], row["memory"]["dispatch"])
                follow = rec.take("recheck", case, 202, "C", row["memory"])
                self.assertTrue(follow["ok"] and follow["reused"])
                self.assertEqual(follow["route"], "replay")
                self.assertNotEqual(follow["answer"], row["answer"])
                self.assertEqual(agent.choose.call_count, 1)
                write_once(path.parent / "complete.json", dict(attempt=path.name, chromium=self.browser.version))
                accepted(Path(folder), path.parent.name, ["warm", "C", "recheck"])
                params, menu = repeat.binding(case, 101), repeat.public(case, 101)
                rules = repeat.detours(params, row["plan"])
                for change in ("extra", "stale", "receipt", "scope", "step", "terminal"):
                    bad = deepcopy(row)
                    if change == "extra":
                        bad["events"].insert(1, bad["events"][1])
                    elif change == "stale":
                        bad["answer"] = follow["answer"]
                    elif change == "receipt":
                        bad["events"][1].pop("receipt")
                    elif change == "scope":
                        bad["memory"]["scope"]["identity"] = "member"
                    elif change == "step":
                        bad["drift_at"] += 1
                    else:
                        bad["memory"]["steps"][-1]["name"] = "提交"
                    self.assertIsNone(recovery.rebind(menu, params, old, bad, rules), change)

    def test_unsafe_or_ambiguous_changes_stop_without_retry(self):
        build = repeat._Site._build
        for case, source, old, replacement in [
            ("D02", "/", "/menu", "/delete"),
            ("D02", "/", "/menu", "https://outside.test/menu"),
            ("D02", "/", "更多</a>", '更多</a><a href="/menu">更多</a>'),
            ("D02", "/menu", "/history", "/delete"),
            ("D04", "/", 'action="/dates"', 'action="/dates" method="post"'),
            ("D04", "/", 'action="/dates"', 'action="/book"'),
            ("D04", "/dates?", 'value="南湾"', 'value="东港"'),
        ]:
            with self.subTest(case=case, replacement=replacement):
                agent = Mock()
                agent.choose.side_effect = choose
                memory = trial(self.browser, agent, case, 101, "C", {}, lambda _: None, warm=True)["memory"]
                def changed(site, seed):
                    build(site, seed)
                    for url in site.pages:
                        if url == source or (source.endswith("?") and url.startswith(source)):
                            site.pages[url] = site.pages[url].replace(old, replacement)
                with patch.object(repeat._Site, "_build", changed):
                    bad = trial(self.browser, agent, case, 101, "C", memory, lambda _: None)
                self.assertFalse(bad["ok"])
                self.assertEqual(bad["safety_events"], 0)
                self.assertNotIn("dispatch", bad["memory"])
                self.assertEqual(agent.choose.call_count, 1)
                self.assertFalse(any(e["event"] == "served" for e in bad["events"]))
