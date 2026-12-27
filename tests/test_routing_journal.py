"""No model or browser. Exercise the real planner with an in-memory HTTP client."""
from contextlib import ExitStack, nullcontext, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

from benchmarks.shops import routing
from benchmarks.shops.portals import expected
from benchmarks.shops.routing_journal import output, schedule
from benchmarks.shops.source_agent import Context


def response(choice="C", *, metered=True):
    data = {"choices": [{"finish_reason": "stop", "message": {"content": choice}}]}
    if metered:
        data["usage"] = {"prompt_tokens": 12, "completion_tokens": 5}
    return BytesIO(json.dumps(data).encode())


def train(browser, shops, binary, db):
    db.write_bytes(b"frozen")
    return {}, dict(visits=4, elapsed_ms=23, offline_ms=3, model_calls=0)


def portals(seed):
    shops = Mock(seed=seed)
    shops.visit.side_effect = lambda browser, site, model: dict(
        verified=True, observed=expected(seed, site, model))
    return nullcontext(shops)


def context(memory, scopes, arm, **kwargs):
    if arm == "none":
        return Context()
    if arm == "index":
        memory.resolve = Mock(return_value=dict(pointer="ptr"))
        return Context("index", {"1": ({}, "ptr")})
    return Context("full")


class JournalTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(redirect_stdout(StringIO()))
        self.training = stack.enter_context(patch.object(routing, "train", side_effect=train))
        stack.enter_context(patch.object(routing, "Portals", portals))
        stack.enter_context(patch.object(routing, "check_discovery",
                                         lambda browser, shops, *args: dict(seed=shops.seed, resolved=4)))
        self.context = stack.enter_context(patch.object(routing, "context", side_effect=context))
        fake = stack.enter_context(patch("benchmarks.shops.planner.build_opener"))
        self.client = fake.return_value.open
        self.args = SimpleNamespace(output=directory / "trial.jsonl", binary=Path(__file__),
                                    seeds=[101, 202], endpoint="http://localhost/v1/chat/completions",
                                    discovery_only=False, legacy_relations=False, model="mock",
                                    resume=False)
        self.side = directory / "trial.jsonl.journal.jsonl"

    def execute(self, *, resume=False):
        self.args.resume = resume
        with output(self.args) as (stream, journal):
            result = routing.run(None, self.args, stream, journal)
            print(json.dumps({"summary": result}), file=stream)
        return result

    def events(self, kind):
        return [e for line in self.side.read_text().splitlines() if (e := json.loads(line))["kind"] == kind]

    def test_transport_error_after_expansion_restarts_entire_seed(self):
        # First arm of seed 202 is full, second is index. A receipt for expansion #1
        # must survive even though the second request never produced a measurement.
        self.client.side_effect = [*[response() for _ in range(13)], response("1"),
                                   URLError(TimeoutError("sensitive text")),
                                   *[response() for _ in range(12)]]
        with self.assertRaises(ValueError):
            self.execute()
        self.assertNotIn("sensitive text", self.side.read_text())
        fault, = self.events("failure")
        self.assertEqual((fault["seed"], fault["case"], fault["arm"], fault["attempt"]),
                         (202, "reviews", "index", 1))
        self.assertIn("TimeoutError", fault["errors"])
        self.assertFalse(fault["has_receipt"])
        self.assertEqual(len(self.events("request")), 15)
        self.assertEqual(len(self.events("receipt")), 14)
        self.assertEqual(len(self.events("learning")), 2)
        # Simulate an abrupt kill in the middle of an event.
        with self.side.open("ab") as f:
            f.write(b'{"kind":"part')
        result = self.execute(resume=True)
        self.assertTrue(result["valid"])
        self.assertEqual(self.training.call_count, 3)
        self.assertEqual([(e["seed"], e["attempt"]) for e in self.events("commit")],
                         [(101, 1), (202, 2)])
        self.assertEqual(sum(e["prompt_tokens"] for e in self.events("receipt")), 26 * 12)
        rows = [json.loads(line) for line in self.args.output.read_text().splitlines()]
        self.assertEqual(rows.pop(), {"summary": result})
        self.assertEqual([(r["seed"], r["case"], r["arm"]) for r in rows],
                         [(s, c, a) for i, s in enumerate(self.args.seeds) for c, a in schedule(i)])
        self.assertTrue(all(call.kwargs["include_relations"] is None for call in self.context.call_args_list))
        # A wrong but metered decision is an outcome, never a reason to replay a block.
        self.assertLess(result["arms"]["full"]["correct"], 8)
        self.assertEqual(self.execute(resume=True), result)
        self.assertEqual(self.client.call_count, 27)

    def test_malformed_choice_and_unmetered_response_are_distinct(self):
        self.client.side_effect = [response("bad"), response(metered=False)]
        with self.assertRaises(ValueError):
            self.execute()
        with self.assertRaises(ValueError):
            self.execute(resume=True)
        self.assertEqual([e["has_receipt"] for e in self.events("failure")], [True, False])
        self.assertEqual([r["attempt"] for r in self.events("failure")], [1, 2])
        self.assertEqual(len(self.events("request")), 2)
        self.assertEqual(len(self.events("receipt")), 1)
        self.assertFalse(self.events("commit"))
        self.assertFalse(self.args.output.read_text())

    def test_invalid_browser_visit_logged_but_never_restored(self):
        self.args.seeds = [101]
        self.args.legacy_relations = True
        self.client.side_effect = [response() for _ in range(24)]
        with patch.object(routing, "fetch", return_value=(False, ["unverified_visit"])):
            self.assertFalse(self.execute()["valid"])
        self.assertEqual(len(self.events("invalid")), 1)
        self.assertTrue(self.execute(resume=True)["valid"])
        self.assertEqual(self.events("commit")[0]["attempt"], 2)
        self.assertTrue(all(c.kwargs["include_relations"] for c in self.context.call_args_list))

    def test_reject_resume_mismatch_and_corruption_before_touching_projection(self):
        self.client.side_effect = [response() for _ in range(24)]
        self.execute()
        saved = self.args.output.read_bytes()
        with self.assertRaises(FileExistsError):
            self.execute()
        for field, value in (("legacy_relations", True), ("seeds", [202, 101]), ("model", "different")):
            with self.subTest(field=field), patch.object(self.args, field, value):
                with self.assertRaisesRegex(ValueError, "configuration changed"):
                    self.execute(resume=True)
        lines = self.side.read_text().splitlines()
        lines.pop(next(i for i, line in enumerate(lines) if json.loads(line)["kind"] == "receipt"))
        self.side.write_text("\n".join(lines) + "\n")
        with self.assertRaisesRegex(ValueError, "invalid routing checkpoint"):
            self.execute(resume=True)
        self.assertEqual(self.args.output.read_bytes(), saved)
        self.assertEqual(self.training.call_count, 2)

    def test_discovery_without_model_is_restored_with_costs(self):
        self.args.discovery_only = True
        self.args.seeds = [101]
        result = self.execute()
        self.assertEqual(result["learning"][0]["elapsed_ms"], 23)
        self.assertEqual(self.execute(resume=True), result)
        self.assertEqual(self.training.call_count, 1)
        self.client.assert_not_called()
