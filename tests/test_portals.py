"""The evaluator must witness fresh, correctly scoped pages, independent of discovery."""
from http.client import HTTPConnection
import os
import re
import unittest
from urllib.parse import quote

from benchmarks.shops.portals import Portals, TEST, TRAIN, _read_facts, _verified, expected
from benchmarks.shops.scenario import build
from benchmarks.shops.server import Shops
from benchmarks.shops.surface import snapshot


class PortalTests(unittest.TestCase):
    def fetch(self, shops, path, status=200):
        conn = HTTPConnection("127.0.0.1", shops.port, timeout=5)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            return response.read().decode()
        finally:
            conn.close()

    def test_opt_in_held_out_product_and_changed_routes(self):
        with Shops(build("R01"), hosts={"a": "127.0.0.1", "b": "localhost"}) as default:
            self.fetch(default, "/browse/", 404)
        with Portals(101) as shops:
            start = self.fetch(shops, "/browse/")
            form = re.search(r'action="([^"]+)"', start)[1]
            listing = self.fetch(shops, form + "?q=" + quote(TRAIN[0]))
            self.assertNotIn(TEST, start + listing)
            self.assertIn(TRAIN[0], listing)
            self.assertIn(TRAIN[1], listing)
            old = re.search(r'href="([^"]+)"', listing)[1]
            detail = self.fetch(shops, old)
            for private in ("reviews", "specs", "quote", "data-", "seed", "scenario", "verified"):
                self.assertNotIn(private, start + listing + detail)
            shops.reset(build("R01", 101, phase="recheck"))
            self.fetch(shops, old, 404)
            self.assertNotIn(form, self.fetch(shops, "/browse/"))
            self.fetch(shops, "/browse/answers", 404)

    def test_same_hosts_can_swap_roles(self):
        for seed, review_site, spec_site in [(101, "a", "b"), (202, "b", "a")]:
            for model in (*TRAIN, TEST):
                self.assertEqual(set(expected(seed, review_site, model)), {"quote", "reviews"})
                self.assertEqual(set(expected(seed, spec_site, model)), {"quote", "specs"})

    def test_wrong_site_product_page_value_or_sequence_never_pass(self):
        facts = expected(101, "a", TEST)
        events = [dict(site="a", event="visit"), dict(site="a", event="search", model=TEST),
                  dict(site="a", event="detail", model=TEST, path="/abc", facts=facts)]
        trial = dict(events=events, site="a", model=TEST, origin="http://a.test",
                     url="http://a.test/abc", titles=[TEST], observed=facts, truth=facts)
        self.assertTrue(_verified(**trial))
        for change in (dict(events=events[1:]), dict(events=events[::-1]), dict(site="b"),
                       dict(model=TRAIN[0]), dict(url="http://b.test/abc"), dict(titles=[TRAIN[0]]),
                       dict(observed={**facts, "quote": 1}), dict(observed=expected(101, "a", TRAIN[0]))):
            with self.subTest(change=change):
                self.assertFalse(_verified(**{**trial, **change}))

    @unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
    def test_fresh_visits_and_raw_projection(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw, Portals(101) as shops:
            browser = pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"])
            try:
                for site in ("a", "b"):
                    for model in (TRAIN[0], TEST):
                        journey = shops.visit(browser, site, model)
                        self.assertTrue(journey["verified"])
                        self.assertEqual(journey["observed"], expected(101, site, model))
                        self.assertEqual(journey["actions"], ["fill_model", "search", "open_model"])
                        self.assertEqual(browser.contexts, [])
                        home, listing, detail = journey["snapshots"]
                        self.assertEqual([node["role"] for node in home], ["searchbox", "button"])
                        self.assertTrue(all(set(n) == {"role", "name", "group"}
                                            for n in home + listing + detail))
                        links = [n["name"] for n in listing if n["role"] == "link"]
                        self.assertEqual(links.count(model), 1)
                        self.assertEqual([n["name"] for n in detail if n["role"] == "heading"], [model])
                        if model == TEST:
                            self.assertNotEqual(links[0], TEST)
                        else:
                            self.assertNotIn(TEST, links)
                page = browser.new_page()
                page.set_content('<input type="search" value="private"><li hidden>hidden</li>'
                                 '<h1 aria-hidden="true">hidden</h1><button id="private">Try</button>')
                self.assertEqual([n["name"] for n in snapshot(page)], ["", "Try"])
            finally:
                for label, amount in [("标准版 · 未税", "¥2099"), ("升级版 · 含税", "¥2099"),
                                      ("标准版 · 含税", "$2099"), ("", "¥2099")]:
                    page.set_content(f"<p>{label} <output>{amount}</output></p>")
                    self.assertEqual(_read_facts(page), {})
                browser.close()
