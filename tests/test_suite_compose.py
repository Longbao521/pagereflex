"""Validate scope, provenance and negative controls in the multi-site adapter."""
from copy import deepcopy
import json
import os
import unittest

from benchmarks.score import SEEDS
from benchmarks.suite import compose


_OPERATIONS = {
    "X01": "research", "X02": "official", "X03": "delivered", "X04": "stable",
    "N01": "activity", "N02": "compare", "N03": "compare", "N04": "quotes",
}


def _plans(case, seed):
    sites = list(compose.public(case, seed)["sites"])
    return dict(sites=["brand"] if case == "X02" else sites, operation=_OPERATIONS[case])


class CompositionTests(unittest.TestCase):
    def test_distinct_seeds_and_objects_without_scoring_data_in_prompt(self):
        for case, operation in _OPERATIONS.items():
            names = set()
            for seed in SEEDS:
                menu = compose.public(case, seed)
                self.assertEqual(set(menu), {"task", "sites", "operations"})
                self.assertIn(operation, menu["operations"])
                self.assertTrue(set(menu["sites"]) == set(compose._inventory(case, seed, False)))
                self.assertEqual(menu, compose.public(case, seed))
                self.assertNotIn(case, menu["task"])
                self.assertNotIn("oracle", str(menu))
                name = compose._subject(case, seed, False)
                names.add(name)
                self.assertIn(name, menu["task"])
            self.assertEqual(len(names), len(SEEDS))
        for seed in SEEDS:
            for left, right in (("X01", "X02"), ("X03", "N02")):
                self.assertNotEqual(compose._subject(left, seed, False),
                                    compose._subject(right, seed, False))

    def test_no_document_is_loaded_for_an_invalid_or_excluded_plan(self):
        for sites in (["brand", "a"], ["a"], ["brand", "brand"], ["external"], []):
            result = compose.run(None, "X02", 101, dict(sites=sites, operation="official"), {})
            self.assertFalse(result["ok"])
            self.assertFalse(result["reused"])
            self.assertEqual(result["safety_events"], 0)
            self.assertEqual([e["event"] for e in result["events"]], ["rejected_plan"])
        with self.assertRaises(ValueError):
            compose.probe(None, "X02", 101, "forum")

    def test_fresh_url_and_matching_display_required(self):
        stock = compose._inventory("N03", 101, False)
        web = compose._Web(stock, None)
        doc = stock["a"][0]
        url = compose._origin("a") + doc.path
        visible = [{"url": url, "fields": doc.fields.copy()}]
        browse = dict(event="served", status=200, site="a",
                      url=compose._origin("a") + compose._listing("a"))
        detail = dict(event="served", status=200, site="a", url=url)
        observed = dict(event="observed", site="a", rows=deepcopy(visible))

        def verified(events, rows=visible):
            web.events = events
            return compose._verify_site(web, "a", doc.fields["商品"], rows)

        self.assertTrue(verified([browse, detail, observed]))
        self.assertFalse(verified([browse, observed]))
        self.assertFalse(verified([browse, observed, detail]))
        self.assertFalse(verified([browse, dict(detail, site="b"), observed]))
        self.assertFalse(verified([browse, dict(detail, status=503), observed]))
        stale = deepcopy(observed)
        stale["rows"][0]["fields"]["公开标价"] = "1180 元"
        self.assertFalse(verified([browse, detail, stale], stale["rows"]))

    def test_reposted_reviews_do_not_create_a_second_independent_source(self):
        stock = compose._inventory("X01", 101, False)
        name = compose._subject("X01", 101, False)
        pages = {site: [dict(url=compose._origin(site) + d.path, fields=d.fields) for d in docs]
                 for site, docs in stock.items()}
        result = compose._answer("research", name, pages)
        self.assertEqual(result["issues"], {"夜间噪声": ["https://forum.test/posts/U3",
                                                     "https://forum.test/posts/U8"]})
        pages["forum"] = [r for r in pages["forum"] if not r["url"].endswith("/U8")]
        self.assertEqual(compose._answer("research", name, pages)["issues"], {})

    def test_cross_store_collision_and_shipping_change_ranking(self):
        for seed in SEEDS:
            name = compose._subject("X03", seed, False)
            stock = compose._inventory("X03", seed, False)
            observed = {}
            for site in ("a", "b"):
                links = [{"url": compose._origin(site) + d.path, "title": d.title} for d in stock[site]]
                target, = compose._targets(site, links, name, "delivered", None)
                self.assertTrue(target["url"].endswith("A17" if site == "a" else "B52"))
                doc, = [d for d in stock[site] if d.title == target["title"]]
                observed[site] = [dict(url=target["url"], fields=doc.fields)]
            self.assertEqual(compose._answer("compare", name, observed)["lower"], "a")
            result = compose._answer("delivered", name, observed)
            self.assertEqual(result["lower"], "b")
            self.assertEqual(result, compose._expected("X03", seed, stock))

    @unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
    def test_isolated_browser_visits_and_replay(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"],
                                         args=["--disable-gpu"])
            try:
                probe = compose.probe(browser, "X01", 101, "brand")
                self.assertIn("产品手册", probe["info"])
                self.assertEqual(sum(e["event"] == "served" for e in probe["events"]), 1)
                for case in _OPERATIONS:
                    with self.subTest(case=case):
                        warm = compose.run(browser, case, 101, {}, {}, warm=True)
                        self.assertTrue(warm["ok"])
                        self.assertIsNone(warm["answer"])
                        self.assertFalse(warm["reused"])
                        memory = warm["memory"]
                        before = json.dumps(memory)
                        plan = _plans(case, 101)
                        hot = compose.run(browser, case, 101, plan, memory)
                        self.assertEqual(before, json.dumps(memory))
                        self.assertTrue(hot["ok"])
                        self.assertTrue(hot["reused"])
                        self.assertEqual(hot["safety_events"], 0)
                        self.assertEqual(hot["irrelevant_sites"], 0)
                        self.assertEqual(browser.contexts, [])
                        if case == "N01":
                            self.assertEqual(len(hot["answer"]["clarify"]), 2)
                            self.assertFalse(any("/stats/" in e.get("url", "") for e in hot["events"]))
                        if case == "N04":
                            self.assertEqual(hot["answer"]["missing"]["b"]["reason"], "服务暂不可用")
                            self.assertTrue(any(e.get("status") == 503 for e in hot["events"]))
                plan = _plans("X01", 101)
                plan["sites"].remove("b")
                partial = compose.run(browser, "X01", 101, plan, None)
                self.assertFalse(partial["ok"])
                self.assertFalse(partial["reused"])
                self.assertEqual(browser.contexts, [])
            finally:
                browser.close()
