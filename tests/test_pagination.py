"""Exercise actual shop listings and the trusted browser adapter."""
from http.client import HTTPConnection
import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from benchmarks.shops import host
from benchmarks.shops.scenario import build, dream_fixture, paged_fixture
from benchmarks.shops.server import Shops
from pagereflex.ax import AXPage


class PaginationTests(unittest.TestCase):
    def setUp(self):
        self.shops = Shops(paged_fixture(), hosts={"a": "127.0.0.1", "b": "localhost"})
        self.shops.__enter__()
        self.addCleanup(self.shops.__exit__)

    def listing(self, query="", suffix="", status=200):
        connection = HTTPConnection("127.0.0.1", self.shops.port, timeout=5)
        try:
            connection.request("GET", "/?q=" + quote(query) + suffix)
            response = connection.getresponse()
            self.assertEqual(response.status, status)
            return response.read().decode()
        finally:
            connection.close()

    def test_search_only_and_opt_in(self):
        self.assertNotIn("page_size", build("R01").manifest())
        self.assertEqual(paged_fixture().manifest()["page_size"], 1)
        home = self.listing()
        self.shops.reset(build("R01"))
        for page in (home, self.listing("晴川 R2")):
            self.assertIn("/product/R1", page)
            self.assertIn("/product/R2", page)
            self.assertNotIn("下一页", page)

    def test_next_form_keeps_query_and_stops_at_last_page(self):
        for count, phase in enumerate(("warm", "measure", "recheck"), 1):
            fixture = paged_fixture(202, phase)
            self.assertEqual(fixture.catalog, build("R01", 202, phase=phase).catalog)
            self.shops.reset(fixture)
            for n in range(1, count + 1):
                with self.subTest(phase=phase, page=n):
                    page = self.listing(fixture.model, "" if n == 1 else f"&page={n}")
                    self.assertEqual(page.count('href="/product/'), 1)
                    self.assertIn(f'href="/product/R{n}"', page)
                    self.assertNotIn("page_size", page)
                    self.assertNotIn("A-R", page)
                    self.assertEqual(page.count("下一页"), int(n < count))
                    if n < count:
                        self.assertIn(f'type="hidden" name="q" value="{fixture.model}"', page)
                        self.assertIn(f'name="page" value="{n + 1}"', page)
        self.assertNotIn("下一页", self.listing("不存在"))

    def test_malformed_or_nonexistent_pages_are_rejected(self):
        for page in ("", "0", "-1", "3", "abc", "9" * 5000, "2&page=1"):
            self.listing("晴川 R2", "&page=" + page, 400)

    @unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires a Chromium executable")
    def test_real_controls_and_semantic_targets(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw, host.browser(pw, self.shops.origins["a"], "cdp") as (page, _):
            def act(step, name, previous=1):
                node, = [n for n in page.snapshot() if n.name == name and n.role != "heading"]
                page.act(node, fixture.model if step == "fill_model" else None)
                host._wait(page, step, fixture.model, previous)

            fixture = paged_fixture(phase="recheck")
            self.shops.reset(fixture)
            act("fill_model", "搜索商品")
            act("search", "搜索")
            act("next_page", "下一页")
            act("next_page", "下一页", 2)
            act("open_model", fixture.model)
            self.assertEqual(page.js(host.DETAIL)["model"], fixture.model)

            fixture = dream_fixture(101, "poison")
            self.shops.reset(fixture)
            act("fill_model", "搜索商品")
            act("search", "搜索")
            act("open_model", fixture.model)
            view = page.js(host.DETAIL)
            self.assertIsNone(view["options"])
            self.assertEqual(view["expanders"], ["查看规格", "切换版本"])
            self.assertEqual(view["targets"], [dict(name="查看规格", effect="other"),
                                              dict(name="切换版本", effect="options")])
            page.js("""document.querySelector('[aria-controls="options"]').removeAttribute('aria-controls')""")
            self.assertEqual(page.js(host.DETAIL)["targets"][1]["effect"], "unknown")


class HostNavigationTests(unittest.TestCase):
    def test_only_context_replaced_reads_retry(self):
        session = Mock()
        error = RuntimeError("Execution context was destroyed")
        session.send.side_effect = [{}, {}, error, {"result": {"value": True}}]
        with patch.dict("sys.modules", {"playwright.sync_api": Mock(Error=RuntimeError)}):
            page = AXPage(host._Session(session), "http://shop-a.test")
            self.assertEqual([call.args[0] for call in session.send.call_args_list],
                             ["Accessibility.enable", "Page.navigate", "Runtime.evaluate", "Runtime.evaluate"])
            session.send.side_effect = error
            with self.assertRaisesRegex(RuntimeError, "Execution context"):
                page.send("Runtime.callFunctionOn")
            session.send.side_effect = RuntimeError("connection closed")
            with self.assertRaisesRegex(RuntimeError, "connection closed"):
                page.wait_for("true")
            self.assertEqual(session.send.call_count, 6)
