"""Paired source selection by a metered model. Training and answers live only here."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from .memory import Memory, manage
from .planner import model_defaults
from .portals import Portals, TEST, TRAIN, expected
from .routing_journal import Journal, output, schedule
from .routing_report import ARMS, CASES, report
from .source_agent import SourcePlanner, context


GOALS = {
    "reviews": f"只找{TEST}的用户评价和评分。只选一家。",
    "specs": f"只查询{TEST}的技术参数，尤其是净重。只选一家。",
    "compare": f"对比两家商店的{TEST}标准版当前含税报价。",
    "combine": f"同时收集{TEST}的用户评价和净重参数，覆盖两种信息。",
}


def required(seed, case):
    if case in ("compare", "combine"):
        return ["a", "b"]
    return [site for site in ("a", "b") if case in expected(seed, site, TEST)]


def train(browser, shops, binary, db):
    """Learn the two sources separately. Never pass any role labels to the runtime."""
    scopes = {s: dict(workspace="shops", identity="guest", origin=origin,
                      capability="public-discovery") for s, origin in shops.origins.items()}
    started = time.monotonic()
    with Memory(binary, db) as memory:
        for site, scope in scopes.items():
            for subject in TRAIN:
                visit = shops.visit(browser, site, subject)
                note = memory.observe(scope, subject, visit)
                if note["outcome"] != "verified":
                    raise RuntimeError("invalid exposure")
    elapsed = (time.monotonic() - started) * 1000
    return scopes, dict(visits=len(TRAIN)*len(scopes), elapsed_ms=round(elapsed, 2),
                        offline_ms=round(sum(m["elapsed_ms"] for m in memory.offline), 2),
                        model_calls=0)


def check_discovery(browser, shops, binary, frozen, scopes, scratch):
    """Score unseen layouts in a throwaway copy, independently of the model's choices."""
    shutil.copyfile(frozen, scratch)
    memory = Memory(binary, scratch)
    catalog = manage(binary, frozen, "catalog", scopes["a"])
    learned = {s["origin"]: {c["role"] for c in s["capabilities"]} for s in catalog["sites"]}
    if {link["type"] for link in catalog["relations"]} != {"alternative", "complementary", "handoff"}:
        raise RuntimeError("incomplete relation types")
    for site, scope in scopes.items():
        expected_roles = set(expected(shops.seed, site, TEST))
        if learned.get(scope["origin"]) != expected_roles:
            raise RuntimeError("wrong capabilities")
        replay = shops.visit(browser, site, TEST)
        note = memory.observe(scope, TEST, replay)
        screens = [set(s) for s in note["screens"]]
        if (note["outcome"] != "verified" or screens != [
                {"search"}, {"search", "results"}, {"detail", *expected_roles}]):
            raise RuntimeError("held-out role discovery failed")
    # Verify actual expansion without requiring the model to use an unnecessary tool.
    ctx = context(memory, scopes, "index")
    for key in ctx.handles:
        if not json.loads(ctx.expand(memory, key))["sources"]:
            raise RuntimeError("ungrounded card")
    return dict(seed=shops.seed, held_out_screens=6, resolved=len(ctx.handles),
                relations=len(catalog["relations"]))


def fetch(browser, shops, selected, case):
    """Only the chosen sources are visited. Compare visible values with fresh server evidence."""
    evidence = {}
    for site in selected:
        visit = shops.visit(browser, site, TEST)
        if not visit["verified"] or visit["observed"] != expected(shops.seed, site, TEST):
            return False, ["unverified_visit"]
        evidence[site] = visit["observed"]
    if case == "compare":
        return sum("quote" in data for data in evidence.values()) == 2, []
    requested = ("reviews", "specs") if case == "combine" else (case,)
    return all(any(role in data for data in evidence.values()) for role in requested), []


def trial(browser, shops, scopes, memory, planner, case, arm, *, legacy_relations=False):
    started = time.monotonic()
    ctx = context(memory, scopes, arm, include_relations=True if legacy_relations else None)
    # No grading data, case key, seed or expected site goes into the planner.
    selected = planner.plan(GOALS[case], ctx, memory)
    verified, faults = fetch(browser, shops, selected, case)
    elapsed = round((time.monotonic() - started) * 1000, 2)
    if not planner.usage_complete:
        faults.append("incomplete_usage")
    return dict(seed=shops.seed, case=case, arm=arm, selected=selected, verified=verified,
                expected=required(shops.seed, case), faults=faults, elapsed_ms=elapsed,
                calls=planner.calls, prompt_tokens=planner.prompt_tokens,
                completion_tokens=planner.completion_tokens, model_ms=round(planner.elapsed_ms, 2),
                context_bytes=planner.context_bytes, expansions=int(planner.expanded is not None),
                expanded=planner.expanded, injected=ctx.receipt,
                context_digest=hashlib.sha256(ctx.body.encode()).hexdigest())


def _run_seed(browser, args, stream, journal, root, index, seed):
    rows = []
    legacy = getattr(args, "legacy_relations", False)
    with Portals(seed) as shops:
        frozen = root / f"{seed}.sqlite"
        scopes, costs = train(browser, shops, args.binary, frozen)
        learning = dict(seed=seed, **costs)
        before = frozen.read_bytes()
        journal.write("learning", costs=learning, snapshot=hashlib.sha256(before).hexdigest())
        discovery = check_discovery(browser, shops, args.binary, frozen, scopes,
                                    root / "diagnostic.sqlite")
        journal.write("discovery", result=discovery)
        print("discovery", discovery, flush=True)
        if args.discovery_only:
            print(context(Memory(args.binary, frozen), scopes, "index",
                          include_relations=True if legacy else None).body)
        else:
            for case, arm in schedule(index):
                journal.start_trial(case, arm)
                clone = root / "trial.sqlite"
                shutil.copyfile(frozen, clone)
                planner = SourcePlanner(args.endpoint, args.model, notify=journal.write)
                row = trial(browser, shops, scopes, Memory(args.binary, clone),
                            planner, case, arm, legacy_relations=legacy)
                journal.write("trial", row=row)
                rows.append(row)
                print(seed, case, arm, row["selected"], row["verified"],
                      row["prompt_tokens"], row["elapsed_ms"], flush=True)
                if stream:
                    print(json.dumps(row), file=stream, flush=True)
        if frozen.read_bytes() != before:
            raise RuntimeError("training snapshot changed")
    return rows, learning, discovery


def run(browser, args, stream, journal=None):
    journal = journal or Journal()
    rows, learning, discovery = [], [], []
    with tempfile.TemporaryDirectory(prefix="pr-routing-") as path:
        for i, seed in enumerate(args.seeds):
            if seed in journal.completed:
                block, costs, check = journal.completed[seed]
                if stream:
                    for row in block:
                        print(json.dumps(row), file=stream, flush=True)
            else:
                with journal.seed_attempt(seed):
                    block, costs, check = _run_seed(browser, args, stream, journal,
                                                    Path(path), i, seed)
                    valid = args.discovery_only or report(block, [seed])["valid"]
                    journal.write("commit" if valid else "invalid")
            rows.extend(block)
            learning.append(costs)
            discovery.append(check)
    result = {} if args.discovery_only else report(rows, args.seeds)
    return dict(**result, learning=learning, discovery=discovery, model=args.model)


def main():
    from playwright.sync_api import sync_playwright

    endpoint, model = model_defaults()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, nargs="+", default=[1001, 1002, 1003, 1004])
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--discovery-only", action="store_true")
    parser.add_argument("--endpoint", default=endpoint)
    parser.add_argument("--model", default=model)
    parser.add_argument("--legacy-relations", action="store_true",
                        help="show all relations up front in the index, matching earlier runs")
    parser.add_argument("--output", type=Path,
                        help="write trials and summary, plus an adjacent .journal.jsonl file")
    parser.add_argument("--resume", action="store_true",
                        help="restore complete seeds from the same --output and rerun partial ones")
    args = parser.parse_args()
    if args.resume and not args.output:
        parser.error("--resume requires --output")
    if not args.binary.is_file() or (not args.discovery_only and not args.model):
        parser.error("expected built executable and configured model or --discovery-only")
    if len(set(args.seeds)) != len(args.seeds) or any(not 0 <= n < 2**63 for n in args.seeds):
        parser.error("expected distinct non-negative 63-bit seeds")
    if not args.discovery_only:
        try:
            SourcePlanner(args.endpoint, args.model)
        except ValueError as exc:
            parser.error(str(exc))
    with output(args) as (stream, journal):
        if len(journal.completed) == len(args.seeds):
            result = run(None, args, stream, journal)
        else:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PAGEREFLEX_CHROMIUM"),
                                             args=["--disable-gpu"])
                try:
                    result = run(browser, args, stream, journal)
                finally:
                    browser.close()
        print(json.dumps(result, indent=2))
        if stream:
            print(json.dumps({"summary": result}), file=stream)
    return int(not result.get("valid", True))


if __name__ == "__main__":
    raise SystemExit(main())
