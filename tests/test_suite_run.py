"""Offline contract tests. No model service, token, browser or login is required."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import MagicMock, patch

from benchmarks.score import plan
from benchmarks.suite import compose, repeat
from benchmarks.suite.codex import AgentError, Codex, MODEL
from benchmarks.suite.measure import Meter, trial
from benchmarks.suite.run import Recorder, blocks, Incomplete, write_once
from benchmarks.suite_report import accepted, compare, scalar
from pagereflex.catalog import Catalog


class CardTests(unittest.TestCase):
    def setUp(self):
        self.menu = compose.public("X01", 101)
        self.cards = [dict(site=k, operation="research", detail="旧商品校验条件", private="opaque")
                      for k in [*self.menu["sites"], "removed"]]
        self.catalog = Catalog(self.menu, [*self.cards, *self.cards])

    def test_sanitized_scoped_lookups(self):
        short = self.catalog.present()
        self.assertEqual(len(self.catalog.cards), 4)
        self.assertEqual(self.catalog.present("none"), {})
        self.assertNotIn("旧商品", str(short))
        self.assertNotIn("旧商品", str(self.catalog.present("flat")))
        self.assertIn("旧商品", str(self.catalog.present("full")))
        self.assertNotIn("opaque", str(self.catalog.present("full")))
        self.assertNotIn("removed", str(self.catalog.present("full")))
        expanded = self.catalog.expand("1")
        self.assertEqual(set(expanded["related"]), set(self.menu["sites"]) - {expanded["site"]})
        for invalid in ("5", "0", None, ["1"], "https://other.test"):
            with self.assertRaises(ValueError):
                self.catalog.expand(invalid)

    def test_caps_are_hints_not_permissions(self):
        for sites, op in [(["removed"], "research"), (["a", "a"], "research"),
                          (["a"], "pay"), ("a", "research"), (["a", None], "research")]:
            with self.assertRaises(ValueError):
                self.catalog.validate(dict(sites=sites, operation=op, expand=""))
        # An unlearned, authorized site can be explored.
        self.assertEqual(Catalog(self.menu, []).validate(
            dict(operation="research", sites=["b"], expand=""))["sites"], ["b"])

    def test_expansion_reasks_once_and_preserves_scope(self):
        agent = MagicMock()
        agent.choose.side_effect = [dict(expand="1"), dict(operation="research", sites=["a"], expand="")]
        with patch.object(compose, "run", return_value=outcome()) as execute:
            row = trial(None, agent, "X01", 101, "C", {"cards": self.cards}, lambda _: None)
        self.assertEqual(row["expansion"], "1")
        first, second = agent.choose.call_args_list
        self.assertNotIn("旧商品", str(first.args))
        self.assertIn("旧商品", str(second.args))
        self.assertFalse(second.args[1])
        self.assertEqual(execute.call_args.args[3], dict(operation="research", sites=["a"]))
        self.assertFalse(any(k in first.args[0] for k in ("seed", "case", "expected", "oracle")))
        agent.choose.side_effect = [dict(expand="1"), dict(expand="2")]
        with patch.object(compose, "run") as execute:
            row = trial(None, agent, "X01", 101, "C", {"cards": self.cards}, lambda _: None)
        self.assertFalse(row["ok"])
        execute.assert_not_called()

    def test_exploration_before_choice_respects_official_only(self):
        agent = MagicMock()
        agent.choose.side_effect = [dict(expand="看brand"), dict(operation="official", sites=["brand"], expand="")]
        intro = dict(info="手册", actions=3, events=[dict(event="probe")], safety_events=0, irrelevant_sites=0)
        with patch.object(compose, "probe", return_value=intro) as probe, \
                patch.object(compose, "run", return_value=outcome()):
            row = trial(None, agent, "X02", 101, "A", {}, lambda _: None)
        self.assertEqual(agent.choose.call_args_list[0].args[1], ["看brand"])
        self.assertEqual(row["events"][0]["event"], "probe")
        self.assertEqual(row["actions"], 4)
        probe.assert_called_once_with(None, "X02", 101, "brand")


def outcome():
    return dict(ok=False, reused=False, actions=1, wait_ms=0, events=[], safety_events=0,
                irrelevant_sites=0, answer=None, memory={})


class CollectionTests(unittest.TestCase):
    def test_counterbalance_and_extra_control(self):
        matrix = list(blocks())
        self.assertEqual(len(matrix), 120)
        self.assertEqual([dict(case=c, seed=s, arm=a) for c, s, arms in matrix
                          for a in arms if a != "full"], list(plan()))
        self.assertEqual(Counter(arms.index("full") for c, s, arms in matrix), {i: 30 for i in range(4)})
        self.assertTrue(all(sorted(arms) == ["A", "B", "C", "full"] for c, s, arms in matrix))

    def test_codex_usage_and_ephemeral_threads(self):
        cli = Codex()
        self.addCleanup(cli.close)
        cli.send = MagicMock()
        cli.rpc = MagicMock(side_effect=[dict(model=MODEL, thread={"id":"fresh"}), dict(turn={"id":"t"})])
        usage = dict(totalTokens=32, inputTokens=20, cachedInputTokens=15, outputTokens=12)
        def packet(method, **fields):
            return dict(method=method, params=dict(threadId="fresh", turnId="t", **fields))
        cli.receive = MagicMock(side_effect=[
            dict(method="turn/completed", params={"threadId":"other"}),
            packet("item/completed", item=dict(type="agentMessage", text='{"sites":["shop"]}')),
            packet("thread/tokenUsage/updated", tokenUsage={"total":usage}),
            packet("turn/completed", turn=dict(id="t", status="completed"))])
        meter = Meter(lambda _: None)
        self.assertEqual(cli.choose(repeat.public("R01", 101), [], notify=meter.event), {"sites":["shop"]})
        self.assertEqual(meter.summary()["totalTokens"], 32)
        self.assertEqual(meter.summary()["cachedInputTokens"], 15)
        first, second = cli.rpc.call_args_list
        self.assertTrue(first.args[1]["ephemeral"])
        self.assertEqual(first.args[1]["sandbox"], "read-only")
        self.assertNotIn("seed", second.args[1]["input"][0]["text"])
        self.assertEqual(cli.send.call_args.args[0]["method"], "thread/unsubscribe")

    def test_no_receipt_preserved_but_not_scored_as_free(self):
        cli = MagicMock()
        def interrupt(*args, notify, **kwargs):
            notify({"kind":"request", "model":MODEL})
            raise AgentError("timeout")
        cli.choose.side_effect = interrupt
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "R01-101" / "attempt-001"
            folder.mkdir(parents=True)
            with self.assertRaises(Incomplete):
                Recorder(folder, None, cli, Event()).take("C", "R01", 101, "C", {})
            r = json.loads((folder / "C.json").read_text())
            self.assertFalse(r["usage"]["usage_complete"])
            self.assertEqual(r["usage"]["calls"], 1)
            self.assertTrue(r["timeout"])
            self.assertFalse((folder.parent / "complete.json").exists())
            with self.assertRaises(ValueError):
                scalar(r, "check")

    def test_safety_prevents_further_trials(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "R01-101" / "attempt-001"
            folder.mkdir(parents=True)
            stop = Event()
            with patch("benchmarks.suite.run.trial", return_value=dict(
                    outcome(), safety_events=1, elapsed_ms=5, usage={"totalTokens":0}, fault=None)):
                with self.assertRaises(RuntimeError):
                    Recorder(folder, None, None, stop).take("C", "R01", 101, "C", {})
            self.assertTrue(stop.is_set())
            self.assertTrue((Path(directory) / "SAFETY_STOP").exists())

    def test_incomplete_block_cannot_be_exported(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            block = root / "R01-101"
            folder = block / "attempt-002"
            folder.mkdir(parents=True)
            write_once(block / "complete.json", dict(attempt=folder.name, chromium="test"))
            (folder / "events.jsonl").write_text('{"kind":"begin","key":"A"}\n')
            with self.assertRaisesRegex(ValueError, "order"):
                accepted(root, block.name, ["warm", "A", "B", "C", "full"])

    def test_pair_costs_include_failed_attempts(self):
        agent = MagicMock()
        agent.choose.return_value = dict(sites=["shop"], operation="quote", expand="")
        with patch.object(repeat, "run", side_effect=lambda *a, **kw: outcome()):
            failed = trial(None, agent, "R01", 101, "C", {}, lambda _: None)
        before = dict(failed, ok=True, elapsed_ms=50)
        after = dict(failed, ok=True, elapsed_ms=15)
        results = compare([(before,after),(before, failed)])
        self.assertEqual(results["lost"], 1)
        self.assertEqual(results["paired"]["elapsed_ms"], dict(n=1, median_pct=70))
        self.assertGreater(results["after"]["elapsed_ms"],15)


class AuditTests(unittest.TestCase):
    def test_usage_recovered_after_crash_and_not_counted_twice(self):
        from benchmarks.suite_report import interrupted_receipts
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "R01-101" / "attempt-001"
            path.mkdir(parents=True)
            usage = dict(inputTokens=50, outputTokens=10, cachedInputTokens=15, totalTokens=60)
            events = [dict(key="A", kind="begin"), dict(key="A", kind="request"),
                      dict(key="A", kind="usage", usage=usage, calls=1),
                      dict(key="B", kind="begin"), dict(key="B", kind="request")]
            data = "".join(json.dumps(e) + "\n" for e in events)
            (path / "events.jsonl").write_text(data+'{"kind":')
            audit = interrupted_receipts(root)
            self.assertEqual(audit["truncated_journals"], 1)
            self.assertEqual(audit["unknown_requests"], 1)
            self.assertEqual(audit["usage"]["totalTokens"], 60)
            write_once(path / "A.json", {})
            self.assertEqual(interrupted_receipts(root)["usage"]["totalTokens"], 0)

    def test_replay_must_have_actions(self):
        from benchmarks.suite_report import validate_actions
        actions = [dict(event="page"), dict(event="click", method="reused")]
        trial_row = dict(case="R01", ok=True, events=actions, actions=2, hits=1,
                         reused=True, irrelevant_sites=0)
        validate_actions(trial_row)
        for invalid in (dict(actions=900), dict(reused=False), dict(irrelevant_sites=8), dict(hits=0)):
            with self.assertRaises(ValueError):
                validate_actions({**trial_row, **invalid})

    def test_numeric_bundle_recomputes_both_scorecards(self):
        from benchmarks import score
        from benchmarks.learning import learning_report
        from benchmarks.suite_report import rescore, totals
        rows = []
        for case, seed, arms in blocks():
            for arm in arms:
                rows.append(dict(case=case, seed=seed, arm=arm, timeout=False, fault=None,
                                 usage=Meter(lambda _: None).summary(), elapsed_ms=1,
                                 context_ms=0, catalog_bytes=0, model_ms=0, browser_ms=1,
                                 expansion=False, **outcome()))
        point = {"ok":False, "elapsed_ms":1, "tokens":0, "safety_events":0}
        learning = [dict(run="x", series="y", step=i, A=point, C=point) for i in range(1, 11)]
        after = score.score([scalar(x,"x") for x in rows if x["arm"] != "full"])
        after["learning"] = learning_report(learning, "x")
        before = score.score([scalar(x,"x-full") for x in rows if x["arm"] != "C"])
        arms = {arm: [r for r in rows if r["arm"] == arm] for arm in ["A", "B", "C", "full"]}
        checks = dict(before=before, after=after,
                      paired={"RXDNSG":compare(list(zip(arms["full"],arms["C"])))},
                      components={arm: dict(totals=totals(arms[arm])) for arm in "ABC"})
        bundle = dict(run="x", trials=rows, learning=learning, summary=checks)
        self.assertFalse(rescore(json.loads(json.dumps(bundle)))["passed_core_gates"])
        rows[0]["elapsed_ms"] += 1
        with self.assertRaises(ValueError):
            rescore(bundle)
