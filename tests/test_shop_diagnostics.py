"""Counterexamples for observed-change checks and mechanism reporting."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, call

from benchmarks.shops.observe import instrument, validate
from benchmarks.shops.runner import summary
from benchmarks.shops.scenario import build


def observations(scenario):
    return {"a": dict(
        search=dict(ax=[["searchbox", "搜索商品"]], label="搜索商品", id=scenario.input_id,
                    direct=True, rect=[500, 10, 260, 40]),
        picker="选择规格", buttons=["选择规格"], available=["增强版", "标准版"],
        price=2199, version="fresh")}


class ObservationTests(unittest.TestCase):
    def test_enable_observer_session_before_navigation(self):
        session = Mock()
        instrument(session)
        self.assertEqual(session.send.call_args_list[0], call("Page.enable", {}))
        self.assertEqual(session.send.call_args_list[1].args[0], "Page.addScriptToEvaluateOnNewDocument")

    def test_missing_timeline_is_an_environment_fault(self):
        sc = build("R01", variant="M07")
        probes = observations(sc)
        for timeline in ({}, {"timeline": None}, {"timeline": []}):
            probes["a"].update(timeline)
            self.assertIn("stale-to-current transition", validate(sc, probes, [], probes))

    def test_stale_transition_requires_correct_old_and_new_versions(self):
        sc = build("R01", variant="M07")
        base = observations(sc)
        probes = deepcopy(base)
        events = [dict(event="quote_served", site="a", spec="标准版", id="R2",
                       applied_ms=800, actual_ms=800)]
        timeline = probes["a"]["timeline"] = [
            dict(event="selection_changed", spec="标准版", busy="true", price=2399, shown="增强版", at=0),
            dict(event="quote_received", spec="标准版", busy="true", price=2399, shown="增强版", at=800),
            dict(event="quote_rendered", spec="标准版", busy="false", price=2199, shown="标准版", at=802),
        ]
        self.assertEqual(validate(sc, probes, events, base), [])
        self.assertIn("quote delay", validate(sc, probes, [], base))
        for step, field, value in [(0, "price", 0), (1, "shown", "标准版"), (2, "price", 0),
                                   (2, "busy", "true"), (2, "at", 10)]:
            with self.subTest(step=step, field=field):
                original = timeline[step][field]
                timeline[step][field] = value
                self.assertIn("stale-to-current transition", validate(sc, probes, events, base))
                timeline[step][field] = original

    def test_dormant_extra_button_or_enabled_wrong_size_is_not_coverage(self):
        sc = build("N02", variant="M06+M08")
        base = observations(sc)
        base["b"] = dict(available=["128 GB"], extra=[], disabled=[])
        probes = deepcopy(base)
        self.assertEqual(validate(sc, probes, [], base), ["capacity path", "stock display"])
        probes["b"].update(extra=[True], disabled=["256 GB · 缺货"])
        self.assertEqual(validate(sc, probes, [], base), [])
        probes["b"]["available"].append("256 GB")
        self.assertIn("capacity path", validate(sc, probes, [], base))

    def test_ineffective_layout_and_id_changes(self):
        base = observations(build("R01"))
        probes = deepcopy(base)
        probes["a"]["search"]["old_point_clear"] = True
        for variant in ("M02", "M03", "M04", "M05", "M01"):
            self.assertTrue(validate(build("R01", variant=variant), probes, [], base), variant)

    def test_missing_warmup_invalidates_pair_and_failed_attempt_keeps_cost(self):
        row = dict(phase="measure", ok=True, verdict=dict(correct_stop=False),
                   case="R01", variant="base", seed=101, initial_paths=0,
                   paths={}, faults=[], elapsed_ms=120)
        rows = [dict(row, arm="on"), dict(row, arm="off", elapsed_ms=220)]
        self.assertEqual(summary(rows)["pairs"]["invalid"], 1)
        for r in rows:
            r["initial_paths"] = 1
        self.assertEqual(summary(rows)["median_saved_ms"]["base"], 100)
        rows[0]["ok"] = False
        result = summary(rows)
        self.assertEqual(result["pairs"]["off_only"], 1)
        self.assertIsNone(result["median_saved_ms"]["base"])
        self.assertEqual(result["on"]["total_ms"], 120)
