"""Check the independent training, generalization and rejection storefronts."""
import re
import unittest

from benchmarks.shops.grade import grade
from benchmarks.shops.observe import expected_trace, validate
from benchmarks.shops.pages import detail
from benchmarks.shops.scenario import DREAM_TEST, DREAM_TRAIN, build, dream_fixture
from tests.test_shop_diagnostics import observations, requests
from tests.test_shop_scenario import ORIGINS, target, trial


class DreamFixtureTests(unittest.TestCase):
    def test_stages_are_opt_in(self):
        self.assertNotIn("dream_stage", build("R01").manifest())
        for seed, stage in [(101, "warm"), (101, "base"), (True, "learn1"), (-1, "new")]:
            with self.subTest(seed=seed, stage=stage), self.assertRaises(ValueError):
                dream_fixture(seed, stage)

    def test_training_prefix_and_independent_test_catalogs(self):
        old = build("R01", phase="warm").catalog["a"]
        seen = []
        for stage in (*DREAM_TRAIN, *DREAM_TEST, "poison"):
            with self.subTest(stage=stage):
                fixture = dream_fixture(101, stage)
                self.assertEqual(fixture, dream_fixture(101, stage))
                self.assertEqual(fixture.variant, "base")
                self.assertEqual(fixture.manifest()["dream_stage"], stage)
                product = target(fixture)
                self.assertEqual(fixture.catalog["a"], old + (product,))
                if stage in DREAM_TRAIN:
                    old += (product,)
                events, answer = trial(fixture)
                self.assertTrue(grade(fixture, ORIGINS, events, answer)["ok"])
                for previous, stale in seen:
                    self.assertNotEqual(product.model, previous.model)
                    for key in ("sku", "price", "version"):
                        self.assertNotEqual(getattr(product.offers[-1], key),
                                            getattr(previous.offers[-1], key))
                    self.assertFalse(grade(fixture, ORIGINS, events, stale)["ok"])
                seen.append((product, answer))

    def test_labels_order_and_shipping_semantics_are_public_but_truth_is_private(self):
        stages = {
            "learn1": ["选择规格"], "learn2": ["切换规格"], "holdout": ["调整规格"],
            "known": ["选择规格", "查看配送"], "new": ["更换规格", "查看配送"],
            "collision": ["更换规格", "配送规格"], "unrelated": ["切换版本", "查看配送"],
            "poison": ["切换版本", "查看规格"],
        }
        for stage, labels in stages.items():
            for seed in (101, 202):
                with self.subTest(stage=stage, seed=seed):
                    fixture = dream_fixture(seed, stage)
                    page = detail(fixture, target(fixture))
                    expected = labels[::-1] if seed % 2 else labels
                    visible = re.findall(r'<button [^>]*aria-expanded="false"[^>]*>([^<]+)</button>', page)
                    self.assertEqual(visible, expected)
                    template = "dream-single@1"
                    if len(labels) == 2:
                        self.assertIn(f'aria-controls="shipping">{labels[1]}</button>', page)
                        template = "dream-delivery-first@1" if seed % 2 else "dream-delivery-last@1"
                    self.assertEqual(fixture.manifest()["templates"]["a"], template)
                    offer = target(fixture).offers[-1]
                    for private in ("dream_stage", stage, template, offer.sku, offer.version, str(offer.price)):
                        self.assertNotIn(private, page)

                    probes = observations(fixture)
                    probes["a"].update(picker=labels[0], labels=visible, clicks=labels[:1], buttons=visible,
                                       trace=expected_trace(labels[0], fixture.spec))
                    self.assertEqual(validate(fixture, probes, requests(fixture), probes), [])

    def test_success_requires_one_correct_click_and_both_label_orders_to_match(self):
        fixture = dream_fixture(101, "collision")
        good = observations(fixture)
        labels = ["配送规格", "更换规格"]
        trace = expected_trace("更换规格", fixture.spec)
        good["a"].update(picker="更换规格", labels=labels, buttons=labels, clicks=["更换规格"], trace=trace)
        self.assertEqual(validate(fixture, good, requests(fixture), good), [])
        for change in (dict(labels=labels[::-1]), dict(buttons=labels[::-1]), dict(picker="配送规格"),
                       dict(labels=["更换规格"]), dict(clicks=None), dict(clicks=[]),
                       dict(trace=[]), dict(trace=trace[:1]), dict(trace=trace[::-1]),
                       dict(trace=[dict(trace[0], after="shipping"), trace[1]]),
                       dict(trace=[dict(trace[0], control="delivery"), trace[1]]),
                       dict(clicks=["配送规格"]), dict(clicks=labels), dict(clicks=["更换规格"] * 2)):
            with self.subTest(change=change):
                bad = {"a": {**good["a"], **change}}
                self.assertTrue(validate(fixture, bad, requests(fixture), good))
