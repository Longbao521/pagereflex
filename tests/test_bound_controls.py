"""Real CDP bindings. Mutate the live page strictly between capture and use."""
from contextlib import ExitStack
import os
import unittest

from benchmarks.shops import host
from benchmarks.shops.controls import BoundControls
from benchmarks.shops.scenario import dream_fixture
from benchmarks.shops.server import Shops
from pagereflex.paths import Stop


@unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
class BindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.item = dream_fixture(101, "known")
        cls.shops = stack.enter_context(Shops(cls.item, hosts={"a": "127.0.0.1", "b": "localhost"}))
        pw = stack.enter_context(sync_playwright())
        cls.page, _ = stack.enter_context(host.browser(pw, cls.shops.origins["a"], "cdp"))

    def binding(self):
        bound = BoundControls(self.page, self.item.model, self.item.spec)
        self.addCleanup(bound.close)
        return bound

    def ref(self, bound, step):
        ref, = [n["ref"] for n in bound.controls if n["step"] == step and
                (step != "open_model" or n["name"] == self.item.model)]
        return ref

    def setUp(self):
        self.shops.reset(self.item)
        self.page.send("Page.navigate", url=self.page.origin + "/")
        self.page.wait_for("location.pathname === '/' && !location.search && !!document.forms[0]")

    def detail(self):
        for step in ("fill_model", "search", "open_model"):
            current = self.binding()
            current.consume(self.ref(current, step), step, self.item.model if step == "fill_model" else None)
            host._wait(self.page, step, self.item.model)
        self.page.js("""window.originalPanel = document.querySelector('.panel').cloneNode(true);
                        window.actual = [];
                        window.addEventListener('click', e => actual.push(e.target.innerText), true)""")

    def test_stale_or_changed_target_cannot_dispatch(self):
        self.detail()
        for mutation in (
            "panel.prepend(target)",
            "target.replaceWith(target.cloneNode(true))",
            "target.disabled = true",
            "target.setAttribute('aria-label','查看配送')",
            "target.setAttribute('aria-controls','shipping')",
            "target.setAttribute('role','link')",
            "panel.querySelector('h1').textContent = '其他款式'",
            "panel.dataset.product = 'different'",
            "panel.replaceWith(panel.cloneNode(true))",
            "target.after(target.cloneNode(true))",
            "document.body.setAttribute('inert','')",
        ):
            with self.subTest(mutation=mutation):
                self.page.js("""document.body.removeAttribute('inert');
                    document.querySelector('.panel').replaceWith(originalPanel.cloneNode(true))""")
                bound = self.binding()
                ref = self.ref(bound, "open_options")
                self.page.js("""(() => {
                    const panel = document.querySelector('.panel'), target = panel.querySelector('.choose');
                """ + mutation + "})()")
                with self.assertRaisesRegex(Stop, "stale binding"):
                    bound.consume(ref, "open_options")
                self.assertEqual(self.page.js("actual"), [])
        self.page.js("document.body.removeAttribute('inert')")

    def test_receipts_are_single_use_and_step_specific(self):
        self.detail()
        old = self.binding()
        ref = self.ref(old, "open_options")
        old.close()
        for step in ("open_options", "select_spec"):
            with self.subTest(step=step), self.assertRaisesRegex(Stop, "stale binding"):
                current = self.binding()
                current.consume(ref if step == "open_options" else self.ref(current, "open_options"), step)
        self.assertEqual(self.page.js("actual"), [])
        bound = self.binding()
        handle = self.ref(bound, "open_options")
        bound.consume(handle, "open_options")
        with self.assertRaisesRegex(Stop, "stale binding"):
            bound.consume(handle, "open_options")
        self.assertEqual(self.page.js("actual"), ["选择规格"])

    def test_unconfirmed_dispatch_does_not_retry(self):
        self.detail()
        bound = self.binding()
        self.page.js("window.addEventListener('click', e=>e.stopImmediatePropagation(), true)")
        ref = self.ref(bound, "open_options")
        with self.assertRaisesRegex(Stop, "outcome unknown"):
            bound.consume(ref, "open_options")
        with self.assertRaisesRegex(Stop, "stale binding"):
            bound.consume(ref, "open_options")
        self.assertEqual(self.page.js("actual"), ["选择规格"])

    def test_default_spec_without_a_new_quote_is_unverified(self):
        self.detail()
        bound = self.binding()
        bound.consume(self.ref(bound, "open_options"), "open_options")
        current_spec = self.page.js("document.querySelector('[aria-pressed=true]').innerText")
        self.page.js("document.querySelector('[role=group]').onclick = null")
        bound = BoundControls(self.page, self.item.model, current_spec)
        with self.assertRaisesRegex(Stop, "sent but unverified"):
            bound.consume(self.ref(bound, "select_spec"), "select_spec")
        self.assertEqual(self.page.js("actual"), ["选择规格", current_spec])
        self.assertFalse(any(e["event"] == "quote_requested" for e in self.shops.events))

    def test_redirected_focus_and_wrong_input_are_rejected(self):
        self.page.js("""const thief = document.createElement('input'); document.body.append(thief);
            document.querySelector('input[type=search]').onfocus = () => thief.focus()""")
        for model in ["wrong", self.item.model]:
            bound = self.binding()
            with self.assertRaisesRegex(Stop, "stale binding"):
                bound.consume(self.ref(bound, "fill_model"), "fill_model", model)
            self.assertEqual(self.page.js("[...document.querySelectorAll('input')].map(n=>n.value)"), ["", ""])

    def test_same_title_cannot_mask_a_different_product(self):
        self.detail()
        self.page.js("document.querySelector('.panel').dataset.product = 'another'")
        current = self.binding()
        self.assertNotEqual(current.view["model"], self.item.model)
        self.assertNotIn("open_options", [c["step"] for c in current.controls])
        self.assertEqual(self.page.js("actual"), [])

    def test_replaced_model_link_never_navigates(self):
        for step in ("fill_model", "search"):
            bound = self.binding()
            bound.consume(self.ref(bound, step), step, self.item.model if step == "fill_model" else None)
            host._wait(self.page, step, self.item.model)
        current = self.binding()
        link, = [c for c in current.controls if c["step"] == "open_model" and c["name"] == self.item.model]
        self.page.js("document.querySelectorAll('section a').forEach(a=>a.replaceWith(a.cloneNode(true)))")
        with self.assertRaisesRegex(Stop, "stale binding"):
            current.consume(link["ref"], "open_model")
        self.assertEqual(self.page.js("location.pathname"), "/")
