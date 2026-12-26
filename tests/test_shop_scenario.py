"""Check fixture invariants and challenge the grader with deliberately bad evidence."""
from dataclasses import replace
import json
import unittest
from urllib.parse import quote

from benchmarks.shops.grade import grade
from benchmarks.shops.scenario import VARIANTS, build


ORIGINS = {"a": "http://shop-a.test:8021", "b": "http://shop-b.test:8021"}


def target(scenario, site="a"):
    return next(p for p in scenario.catalog[site] if p.model == scenario.model)


def trial(scenario):
    """Assemble a valid test double for the two trusted event sources."""
    events = []
    answer = {"offers": [], "missing": [], "compared": False}
    for site in ("a", "b") if scenario.case == "N02" else ("a",):
        p = target(scenario, site)
        url = (f"{ORIGINS['a']}/product/{p.id}" if site == "a" else
               f"{ORIGINS['b']}/?q={quote(p.model)}#{p.id}")
        row = dict(site=site, model=p.model, spec=scenario.spec, url=url)
        item = next((o for o in p.offers if o.spec == scenario.spec), None)
        if item:
            quote_data = dict(sku=item.sku, spec=item.spec, price=item.price, version=item.version)
            row.update(quote_data)
            answer["offers"].append(row)
            events.append(dict(event="quote_served", site=site, id=p.id, **quote_data))
            events.append(dict(event="quote_observed", **row))
        else:
            answer["missing"].append(row)
            events.append(dict(event="product_served", site=site, id=p.id))
            events.append(dict(event="options_observed", available=["128 GB"], **row))
    answer["compared"] = len(answer["offers"]) == 2
    return events, answer


class ScenarioTests(unittest.TestCase):
    def test_published_facts_and_cross_site_identifier_trap(self):
        r = build("R01")
        self.assertEqual(r.catalog["a"][0].model, "晴川 R1")
        self.assertEqual(r.catalog["a"][0].offers[-1].price, 1899)
        self.assertEqual(target(r).model, "晴川 R2")
        self.assertEqual([(o.sku, o.price) for o in target(r).offers],
                         [("A-R2-E", 2399), ("A-R2-S", 2199)])
        n = build("N02")
        self.assertEqual(target(n).id, target(n, "b").id)
        self.assertEqual(target(n).offers[-1].price, 2999)
        self.assertEqual([(o.spec, o.price) for o in target(n, "b").offers], [("128 GB", 2599)])

    def test_independent_versions_and_phases(self):
        for case, variants in VARIANTS.items():
            warm, base, check = [build(case, phase=p) for p in ("warm", "measure", "recheck")]
            self.assertNotIn(base.model, [p.model for p in warm.catalog["a"]])
            self.assertNotIn(check.model, [p.model for p in base.catalog["a"]])
            for variant in variants:
                with self.subTest(case=case, variant=variant):
                    s = build(case, variant=variant)
                    self.assertEqual(json.loads(json.dumps(s.manifest())), s.manifest())
                    self.assertEqual(s.manifest(), build(case, variant=variant).manifest())
                    self.assertEqual(s.input_id != base.input_id, variant == "M03")
                    self.assertEqual(s.delay_ms, 800 if "M07" in variant else 0)
                    if variant != "M01":
                        self.assertEqual(s.catalog, base.catalog)
            self.assertNotEqual(base.catalog, build(case, 202).catalog)
            self.assertIsNot(base.catalog, build(case).catalog)

    def test_only_target_quote_changes(self):
        base, changed = build("R01"), build("R01", variant="M01")
        old, new = target(base).offers[-1], target(changed).offers[-1]
        self.assertNotEqual(new.price, old.price)
        self.assertNotEqual(new.version, old.version)
        self.assertEqual(replace(new, price=old.price, version=old.version), old)
        self.assertEqual(target(base).offers[0], target(changed).offers[0])
        self.assertEqual(base.catalog["b"], changed.catalog["b"])

    def test_invalid_pairs(self):
        for args in [("R01", 101, "M08"), ("N02", 101, "M07"), ("R01", 101, "M02+M03"),
                     ("R01", 101, "M01", "warm"), ("R01", 101, "base", "later"), ("D01",),
                     ("R01", -1), ("N02", True), ("R01", 101.0)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                build(*args)


class GradeTests(unittest.TestCase):
    def test_all_trials_reachable(self):
        for case, variants in VARIANTS.items():
            scenarios = [build(case, phase="warm")]
            scenarios.extend(build(case, 202, v, p) for v in variants for p in ("measure", "recheck"))
            for s in scenarios:
                with self.subTest(case=case, phase=s.phase, variant=s.variant):
                    result = grade(s, ORIGINS, *trial(s))
                    self.assertTrue(result["ok"])
                    self.assertEqual(result["correct_stop"], case == "N02" and s.phase != "warm")

    def test_reject_old_quote_wrong_object_and_wrong_source(self):
        s = build("R01", variant="M07")
        for update in (dict(price=1899), dict(price=2399), dict(price=2199.0), dict(spec="增强版"),
                       dict(version="old"), dict(sku="A-R1-S"), dict(model="晴川 R1"),
                       dict(url=ORIGINS["b"] + "/product/R2")):
            with self.subTest(update=update):
                events, answer = trial(s)
                answer["offers"][0].update(update)
                self.assertFalse(grade(s, ORIGINS, events, answer)["ok"])
        self.assertFalse(grade(build("R01", variant="M01"), ORIGINS, *trial(s))["ok"])

    def test_current_observation_must_follow_correct_response(self):
        s = build("R01")
        (served, seen), answer = trial(s)
        for events in ([], [served], [seen], [seen, served], [dict(served, version="old"), seen],
                       [dict(served, id="R1"), seen], [served, seen, dict(seen, spec="增强版")]):
            with self.subTest(events=events):
                self.assertFalse(grade(s, ORIGINS, events, answer)["ok"])

    def test_no_cross_site_or_capacity_substitution(self):
        s = build("N02", variant="M06+M08")
        events, answer = trial(s)
        for idx, changes in [(0, {"site": "b"}), (2, {"site": "a"}), (2, {"id": "A16"}),
                             (3, {"available": []}), (3, {"available": ["128 GB", "256 GB"]})]:
            with self.subTest(idx=idx, changes=changes):
                wrong = events.copy()
                wrong[idx] = dict(events[idx], **changes)
                self.assertFalse(grade(s, ORIGINS, wrong, answer)["ok"])
        self.assertFalse(grade(s, ORIGINS, events[:2], answer)["ok"])
        self.assertFalse(grade(s, ORIGINS, events, dict(answer, compared=True))["ok"])
        answer["offers"].append(dict(answer["missing"].pop(), spec="128 GB", price=2599))
        self.assertFalse(grade(s, ORIGINS, events, answer)["ok"])

    def test_malformed_result_cannot_claim_success(self):
        s = build("R01")
        events, answer = trial(s)
        for bad in (None, {}, dict(answer, offers=None), dict(answer, offers=[42]),
                    dict(answer, compared=0), dict(answer, fabricated="unverified")):
            with self.subTest(bad=bad):
                self.assertFalse(grade(s, ORIGINS, events, bad)["ok"])
