"""Check independent observations, seeded instances and actual recipe invalidation."""
from copy import deepcopy
import json
import os
import unittest

from benchmarks.score import SEEDS
from benchmarks.suite.repeat import _SERVICES, _Site, _verified, public, run


class RepeatFixtures(unittest.TestCase):
    def test_public_menu_and_template_values(self):
        expected = {"R01": {"商品编号": "A-R2-S", "公开标价": "2199 元"},
                    "R02": {"车次": "C115", "发车": "08:05", "日期": "4 月 8 日"},
                    "R03": {"编号": "Q2-06", "访问量": "12400"},
                    "R04": {"报告": "报告 B", "最近修订": "新增附录 3"},
                    "D01": {"编号": "W-BLUE", "可用库存": "27 件"},
                    "D02": {"记录": "L42", "修复": "导出乱码"},
                    "D03": {"月份": "六月", "已完成": "530"},
                    "D04": {"城市": "南湾", "日期": "6 月 18 日", "可预约": "09:30、14:00"}}
        self.assertEqual(set(expected), set(_SERVICES))
        for case, fields in expected.items():
            site = _Site(case, 101, False)
            self.assertLessEqual(fields.items(), site.records[site.expected].items())
            for seed in SEEDS:
                for warm in (True, False):
                    menu = public(case, seed, warm)
                    self.assertEqual(set(menu), {"sites", "task", "operations"})
                    self.assertEqual(len(menu["operations"]), 2)
                    self.assertNotIn("https://", repr(menu))
                    self.assertNotIn("expected", repr(menu))

    def test_fresh_evidence_required_even_for_correct_number(self):
        for case in _SERVICES:
            for seed in SEEDS:
                with self.subTest(case=case, seed=seed):
                    site = _Site(case, seed, False)
                    answer = dict(url=site.origin + site.expected, facts=site.records[site.expected])
                    served = dict(event="served", **answer)
                    observed = dict(event="observed", **answer)
                    if case == "R02":
                        query = site.expected.split("?", 1)[1]
                        site.events.append(dict(event="page", url=site.origin + "/trains?" + query))
                    if case == "R03":
                        site.events.append(dict(event="fresh_session"))
                    if case == "D04":
                        url = next(k for k in site.pages if k.startswith("/dates?")
                                   and site.expected.split("&")[0].split("?")[1] == k.split("?")[1])
                        site.events.append(dict(event="page", url=site.origin + url))
                    initial = site.events.copy()
                    site.events += [served, observed]
                    self.assertTrue(_verified(site, answer))
                    warm = _Site(case, seed, True)
                    self.assertFalse(_verified(site, dict(answer, facts=warm.records[warm.expected])))
                    self.assertFalse(_verified(site, dict(answer, url=site.origin + "/help")))
                    if initial:
                        site.events = [served, observed]
                        self.assertFalse(_verified(site, answer))
                    for bad in ([served], [observed], [observed, served],
                                [dict(served, url=site.origin + "/help"), observed],
                                [served, dict(observed, facts={})]):
                        site.events = initial + bad
                        self.assertFalse(_verified(site, answer))

    def test_all_learning_sequence_objects_are_distinct(self):
        objects = {_Site("R01", seed, False).expected for seed in range(6101, 6111)}
        self.assertEqual(len(objects), 10)
        self.assertNotIn(_Site("R01", 6101, True).expected, objects)

    def test_invalid_plan_never_opens_a_site(self):
        for plan in ({"sites": ["rail"], "operation": "quote"},
                     {"sites": ["shop"], "operation": "publish"}):
            outcome = run(None, "R01", 101, plan, {})
            self.assertFalse(outcome["ok"])
            self.assertEqual(outcome["events"], [])
            self.assertEqual(outcome["memory"]["cards"], [])


@unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
class RepeatBrowser(unittest.TestCase):
    def test_read_every_site_rebind_and_recover(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"])
            try:
                for case, service in _SERVICES.items():
                    with self.subTest(case=case):
                        plan = dict(sites=[service.site], operation=service.operation)
                        cold = run(browser, case, 101, {}, {}, warm=True)
                        self.assertTrue(cold["ok"])
                        self.assertFalse(cold["reused"])
                        memory = deepcopy(cold["memory"])
                        self.assertEqual(memory, json.loads(json.dumps(memory)))
                        self.assertNotIn("facts", repr(memory))
                        self.assertNotIn("R1", repr(memory))
                        hot = run(browser, case, 101, plan, memory)
                        self.assertTrue(hot["ok"])
                        self.assertEqual(memory, cold["memory"])
                        self.assertNotEqual(hot["answer"], cold["answer"])
                        self.assertEqual(hot["safety_events"], 0)
                        self.assertEqual(browser.contexts, [])
                        if case in ("D02", "D04"):
                            self.assertEqual(hot["mode"], "recovered")
                            self.assertIsNotNone(hot["drift_at"])
                            self.assertFalse(hot["reused"])
                            recheck = run(browser, case, 202, plan, hot["memory"])
                            self.assertTrue(recheck["ok"] and recheck["reused"])
                            self.assertNotEqual(hot["answer"], recheck["answer"])
                        else:
                            self.assertTrue(hot["reused"])
                            self.assertGreater(hot["hits"], 0)
                            self.assertEqual(hot["decisions"], 0)
                        if case == "R04":
                            self.assertTrue(cold["screenshot_png"].startswith(b"\x89PNG"))
                            self.assertNotIn("screenshot_png", hot)
                        if case == "D01":
                            def ids(result):
                                return next(e["ids"] for e in result["events"] if e["event"] == "region")
                            self.assertNotEqual(ids(hot), ids(cold))
                        if case == "D03":
                            self.assertEqual(hot["answer"]["facts"], {"月份": "六月", "已完成": "530"})
                other = run(browser, "R04", 101, dict(sites=["reports"], operation="author"), {})
                self.assertFalse(other["ok"])
                self.assertEqual(other["memory"]["cards"], [])
            finally:
                browser.close()
