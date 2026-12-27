"""Fresh products and an unseen nested layout, exercised on one persistent book."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from benchmarks.shops import binding, binding_fixture as fixtures
from benchmarks.shops.memory import Memory, manage
from benchmarks.shops.server import Shops

_BINARY = Path("target/release/pagereflex").resolve()


@unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM") and _BINARY.is_file(),
                     "requires Chromium and the built Rust runtime")
class BindingRepairTests(unittest.TestCase):
    def exercise(self, driver):
        from playwright.sync_api import sync_playwright

        seed = 6981
        item = fixtures.fixture(seed, "known", False, "order")
        original = fixtures.panel_html

        def nested(scenario, product, case):
            # Change the visible hierarchy without altering the declared relation.
            html = original(scenario, product, case)
            if case == "changed_again":
                html = html.replace('<button class="choose"', '<div><aside>尺寸</aside><button class="choose"')
                html = html.replace('</span></button>', '</span></button></div>')
                self.assertIn('<div><aside>尺寸</aside>', html)
            return html

        with (sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp,
              Shops(item, hosts={"a": "127.0.0.1", "b": "localhost"}) as shops,
              patch.object(fixtures, "panel_html", nested)):
            db = Path(tmp).resolve() / "repair.sqlite"
            memory = Memory(_BINARY, db)
            scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                         capability="public-quote")

            def visit(stage, case, first=False):
                return binding.measure(pw, shops, driver, seed, first, memory, case, "holdout", stage)

            def inspect():
                return manage(_BINARY, db, "inspect", scope)

            self.assertEqual(visit("known", "order")["result"], "verified")
            failed = visit("new", "swapped_handlers", True)
            self.assertEqual((failed["result"], failed["quote_requests"]), ("wrong_panel", 0))
            self.assertEqual(inspect()["versions"][0]["status"], "quarantined")
            for stage in ("collision", "collision", "unrelated"):
                self.assertEqual(visit(stage, "capacity")["route"], "structure")
            old, repaired = inspect()["versions"]
            self.assertEqual((old["status"], repaired["status"], repaired["replaces"]),
                             ("quarantined", "active", old["id"]))
            self.assertEqual(repaired["independent_subjects"], 2)
            held = visit("poison", "changed_again", True)
            self.assertEqual((held["result"], held["route"]), ("verified", "exact"))
            evidence = manage(_BINARY, db, "evidence", {"scope": scope, "run": 6})["evidence"]
            self.assertEqual(evidence["action_driver"], "cdp")
            self.assertEqual([e["dispatch"] for e in evidence["events"] if e["kind"] == "action"],
                             ["sent"] * 6)
            manage(_BINARY, db, "dream", scope)
            blocked = visit("poison", "swapped_handlers")
            self.assertEqual((blocked["reason"], blocked["trace"]), ("blocked binding", []))
            self.assertEqual(inspect()["versions"][1]["status"], "active")

    def test_cdp_repair_keeps_the_counterexample(self):
        self.exercise("cdp")

    @unittest.skipUnless(shutil.which("agent-browser"), "requires agent-browser")
    def test_cli_uses_same_tab_cdp_and_keeps_the_counterexample(self):
        self.exercise("agent-browser")
