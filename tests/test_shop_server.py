"""Exercise the HTTP surfaces without external DNS, network or browser drivers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from http.client import HTTPConnection
import json
from threading import Event
import unittest
from unittest.mock import patch
from urllib.parse import quote, urlsplit

from benchmarks.shops.scenario import build
from benchmarks.shops.server import Shops


class ServerTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.shops = stack.enter_context(Shops(build("R01")))

    def request(self, site, path, status=200, method="GET", host=None):
        conn = HTTPConnection("127.0.0.1", self.shops.port, timeout=5)
        try:
            authority = host or urlsplit(self.shops.origins[site]).netloc
            conn.request(method, path, headers={"Host": authority})
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, status, path)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
            return body
        finally:
            conn.close()

    def test_delivery_panel_is_opt_in_and_can_swap_positions(self):
        self.assertNotIn("查看配送", self.request("a", "/product/R2"))
        for first in (True, False):
            self.shops.reset(replace(build("R01"), delivery_first=first))
            page = self.request("a", "/product/R2")
            self.assertEqual(page.count('aria-expanded="false"'), 2)
            self.assertEqual(page.index("查看配送") < page.index("选择规格"), first)

    def test_a_order_markup_and_fresh_quote(self):
        listing = self.request("a", "/?q=" + quote("晴川 R2"))
        self.assertLess(listing.index("/product/R1"), listing.index("/product/R2"))
        self.assertNotIn("星河", listing)
        detail = self.request("a", "/product/R2")
        self.assertIn("2399", detail)
        self.assertIn("标准版", detail)
        for private in ("2199", "A-R2-S", "R01", "delay_ms", "seed", "scenario", "generator"):
            self.assertNotIn(private, listing + detail)
        self.assertNotIn("<script>alert(1)", self.request("a", "/?q=" + quote("<script>alert(1)")))
        url = "/api/quote/R2?spec=" + quote("标准版")
        offer = json.loads(self.request("a", url))
        self.assertEqual(set(offer), {"spec", "sku", "price", "version"})
        self.assertEqual(offer["price"], 2199)
        self.assertEqual([e["event"] for e in self.shops.events], ["quote_requested", "quote_served"])
        self.shops.reset(build("R01", variant="M01"))
        replacement = json.loads(self.request("a", url))
        self.assertEqual(replacement["price"], 2099)
        self.assertNotEqual(replacement["version"], offer["version"])

    def test_b_stock_and_same_local_identifier(self):
        for change, disabled in (("base", []), ("M08", ["256 GB"]), ("M06+M08", ["256 GB"])):
            self.shops.reset(build("N02", variant=change))
            search = self.request("b", "/api/search?q=" + quote("星河 T4"))
            self.assertEqual(json.loads(search), [{"id": "A17", "model": "星河 T4"}])
            item = json.loads(self.request("b", "/api/product/A17"))
            self.assertEqual(item["unavailable"], disabled)
            self.assertEqual([(o["spec"], o["price"]) for o in item["offers"]], [("128 GB", 2599)])
            self.assertEqual(self.shops.events[0]["event"], "product_served")
            path = "/api/quote/A17?spec=256%20GB"
            self.request("b", path, 404)
            self.assertEqual(json.loads(self.request("a", path))["price"], 2999)
            self.assertEqual(self.shops.events[-1]["site"], "a")
            self.assertNotIn("256 GB", json.loads(self.request("b", "/api/product/A16"))["unavailable"])

    def test_only_public_routes_and_exact_hosts(self):
        port = self.shops.port
        self.assertEqual(self.shops.origins["a"], f"http://shop-a.test:{port}")
        for host in ("shop-a.test", f"127.0.0.1:{port}", f"bad.test:{port}"):
            self.request("a", "/", 421, host=host)
        for path in ("/api/search", "/api/product/R1", "/api/quote/R2", "/events", "/manifest",
                     "/static/../scenario.py", "/static/cases.json", "/api/reset"):
            self.request("a", path, 404)
        self.request("b", "/product/A17", 404)
        self.request("a", "/?q=a&q=b", 400)
        self.request("a", "/", 405, method="POST")
        for name in ("store.css", "cards.js", "offer.js"):
            self.assertTrue(self.request("b", "/static/" + name))
        self.assertFalse(self.shops.events)
        with self.assertRaises(ValueError):
            Shops(build("R01"), hosts={"a": "localhost", "b": "localhost"})
        with Shops(build("R01"), hosts={"a": "127.0.0.1", "b": "localhost"}) as local:
            self.assertEqual(local.origins["b"], f"http://localhost:{local.port}")

    def test_delay_is_targeted_once_per_trial(self):
        scenario = replace(build("R01", variant="M07"), delay_ms=40)
        self.shops.reset(scenario)
        for model, spec in (("R1", "标准版"), ("R2", "增强版"), ("R2", "标准版"), ("R2", "标准版")):
            self.request("a", f"/api/quote/{model}?spec=" + quote(spec))
        served = [e for e in self.shops.events if e["event"] == "quote_served"]
        self.assertEqual([e["applied_ms"] for e in served], [0, 0, 40, 0])
        self.assertGreaterEqual(served[2]["actual_ms"], 40)
        self.shops.reset(scenario)
        self.request("a", "/api/quote/R2?spec=" + quote("标准版"))
        self.assertEqual(self.shops.events[-1]["applied_ms"], 40)

    def test_reset_discards_late_responses_and_trace_aliases(self):
        waiting, release = Event(), Event()

        def pause(seconds):
            waiting.set()
            release.wait(3)

        self.shops.reset(build("R01", variant="M07"))
        old_observer = self.shops.record
        url = "/api/quote/R2?spec=" + quote("标准版")
        with ThreadPoolExecutor(1) as pool, patch("benchmarks.shops.server.sleep", pause):
            pending = pool.submit(self.request, "a", url)
            try:
                self.assertTrue(waiting.wait(2))
                self.assertEqual(self.shops.events[-1]["event"], "quote_requested")
                self.shops.reset(build("R01", variant="M01"))
                self.assertEqual(json.loads(self.request("a", url))["price"], 2099)
            finally:
                release.set()
            self.assertEqual(json.loads(pending.result())["price"], 2199)
        old_observer(dict(event="quote_observed", price=2199))
        self.assertEqual([e["price"] for e in self.shops.events], [2099, 2099])
        observation = dict(event="options_observed", available=["128 GB"])
        self.shops.record(observation)
        observation["available"].clear()
        self.shops.events[-1]["available"].clear()
        self.assertEqual(self.shops.events[-1]["available"], ["128 GB"])
        times = [e["elapsed_ms"] for e in self.shops.events]
        self.assertEqual(times, sorted(times))
