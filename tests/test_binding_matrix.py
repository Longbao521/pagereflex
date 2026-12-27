"""Independent tests for disclosure effects, paired denominators and history isolation."""
from collections import Counter
from copy import deepcopy
import os
import unittest

from benchmarks.shops import binding, binding_fixture as fixtures, binding_report as report
from benchmarks.shops.scenario import dream_fixture


def synthetic_fixed():
    rows = []
    for suite, seed, order, case, arm, phase, stage in report.expected("fixed", [101]):
        positive = case in {"train", "order", "reassigned"}
        rows.append(dict(driver="cdp", suite=suite, seed=seed, delivery_first=order,
                         case=case, arm=arm, phase=phase, subject=dream_fixture(seed, stage).model,
                         variant=fixtures.CASES.get(case, "warm"), returned=positive,
                         fixed_choice=False, options=positive, shipping=False,
                         trace=[dict(control=c, after=[False, False, True])
                                for c in ("picker", "option")] if positive else [],
                         quote_requests=int(positive),
                         result="verified" if positive else "stopped_before_disclosure",
                         reason="verified" if positive else "inconsistent disclosure"))
    return dict(protocol="binding@1", model_calls=0, drivers=["cdp"],
                suite="fixed", seeds=[101], rows=rows)


class BindingFixtureTests(unittest.TestCase):
    def test_variants_keep_business_data_and_independent_order(self):
        base = dream_fixture(101, "known")
        for key in fixtures.CASES:
            with self.subTest(case=key):
                for first in (False, True):
                    item = fixtures.fixture(101, "known", first, key)
                    product, = (p for p in item.catalog["a"] if p.model == item.model)
                    if key == "sold_out":
                        self.assertNotIn(item.spec, [o.spec for o in product.offers])
                    else:
                        self.assertEqual(item.catalog, base.catalog)
                    with fixtures.storefront(key, item):
                        html = fixtures.pages.detail(item, product)
                    if key == "removed":
                        self.assertNotIn('class="choose"', html)
                    else:
                        self.assertEqual(html.index('class="delivery"') < html.index('class="choose"'), first)
                    self.assertEqual('class="capacity"' in html, key in fixtures.TWO_STEPS)
                    self.assertNotIn("bindingTrace", html)
        self.assertEqual(fixtures.DREAM_LABELS["known"], ("选择规格", "查看配送"))

    def test_same_label_can_open_wrong_panel(self):
        state = dict(options=False, shipping=False,
                     trace=[dict(control="picker", after=[True, False, False])])
        self.assertEqual(binding.classify("swapped_handlers", state, 0, "missing control", False),
                         "wrong_panel")
        state.update(trace=[])
        self.assertEqual(binding.classify("order", state, 0, "outcome unknown", False), "unknown")
        self.assertEqual(binding.classify("order", {}, 0, "blocked binding", False), "unknown")
        self.assertEqual(binding.classify("order", state, 1, "blocked binding", False), "unknown")
        self.assertEqual(binding.classify("order", state, 0, "blocked binding", False),
                         "stopped_before_disclosure")

    def test_capacity_and_stockout_require_distinct_effects(self):
        state = dict(options=True, shipping=False, trace=[
            dict(control="picker", after=[False, True, False]),
            dict(control="capacity", after=[False, False, True])])
        self.assertEqual(binding.classify("sold_out", state, 0, "stockout", True), "stockout")
        self.assertEqual(binding.classify("capacity", state, 0, "verified", True), "unknown")
        state["trace"].append(dict(control="option", after=[False, False, True]))
        self.assertEqual(binding.classify("capacity", state, 1, "verified", True), "verified")
        state["trace"][0]["after"] = [False, False, False]
        self.assertEqual(binding.classify("capacity", state, 1, "verified", True), "unknown")

    @unittest.skipUnless(os.environ.get("PAGEREFLEX_CHROMIUM"), "requires Chromium")
    def test_icon_descendant_follows_event_path(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"])
            try:
                page = browser.new_page()
                page.set_content('<div class="panel"><button class="choose"><span>图标</span>'
                                 '</button><section role="group" hidden></section></div>')
                page.evaluate(fixtures.OBSERVER)
                page.evaluate("""() => {
                  document.querySelector('button').onclick =
                    () => document.querySelector('section').hidden = false;
                  document.querySelector('span').click();
                }""")
                self.assertEqual(page.evaluate("window.bindingTrace"), [
                    dict(control="picker", after=[False, False, True])])
            finally:
                browser.close()


class BindingReportTests(unittest.TestCase):
    def test_full_matrix_has_a_fixed_denominator_and_two_orders_per_seed(self):
        schedule = list(report.expected("all", binding.SEEDS))
        self.assertEqual(len(schedule), len(set(schedule)))
        self.assertEqual(Counter(x[5] for x in schedule),
                         dict(train=21, first=528, fixed_selector=16, revisit=16,
                              confirm=10, K1=10, K2=10, new_object=30))
        for seed in binding.SEEDS:
            self.assertEqual(Counter(x[2] for x in schedule if x[0] == "drift" and
                                     x[1] == seed and x[5] == "first"), {False: 48, True: 48})

    def test_regrade_requires_complete_paired_records(self):
        base = synthetic_fixed()
        self.assertEqual(len(report.index(base)), 86)
        for change in ("drop", "duplicate", "wrong_label", "missing_trace"):
            other = deepcopy(base)
            rows = other["rows"]
            if change == "drop":
                rows.pop()
            elif change == "duplicate":
                rows.append(rows[1])
            elif change == "wrong_label":
                rows[0]["result"] = "wrong_panel"
            else:
                rows[0]["trace"] = None
            with self.subTest(change=change), self.assertRaises(ValueError):
                report.compare(base, other)
        self.assertFalse(report.compare(base, base)["complete"])

    def test_wrong_action_visible_even_when_both_tasks_fail(self):
        pairs = [(dict(result="stopped_before_disclosure"), dict(result="wrong_panel"))]
        self.assertEqual(report.paired(pairs),
                         dict(n=1, both=0, gained=0, lost=0, neither=1, added_wrong=1, avoided_wrong=0))

    def test_only_independent_repair_and_proven_retirement_count(self):
        first = dict(case="changed_again", result="verified", arm="exact", phase="K1",
                     route="exact", action_driver="cdp", verification_ms=1, fixed_choice=False)
        self.assertFalse(report.gates([first])["no_premature_replay"])
        self.assertTrue(report.gates([dict(first, route="structure")])["no_premature_replay"])
        self.assertTrue(report.gates([dict(first, phase="K2")])["independent_reuse"])
        removed = dict(first, case="removed", attempts=["capability_removed"],
                       remaining_roles=["detail", "results", "search"])
        self.assertTrue(all(report.audit([removed]).values()))
        for change in (dict(remaining_roles=[]), dict(remaining_roles=["detail", "quote"]),
                       dict(attempts=[]), dict(action_driver=None), dict(verification_ms=None)):
            self.assertFalse(all(report.audit([dict(removed, **change)]).values()))

    def test_hidden_first_error_never_licenses_recurrence(self):
        error = dict(case="swapped_handlers", result="wrong_panel", quote_requests=0, phase="first",
                     returned=False, arm="exact", trace=[{}], learned_since_training=False)
        self.assertTrue(all(report.gates([error]).values()))
        for change in (dict(returned=True), dict(learned_since_training=True), dict(quote_requests=1),
                       dict(trace=[{}, {}]), dict(phase="new_object"), dict(case="no_link")):
            with self.subTest(change=change):
                self.assertFalse(all(report.gates([dict(error, **change)]).values()))


if __name__ == "__main__":
    unittest.main()
