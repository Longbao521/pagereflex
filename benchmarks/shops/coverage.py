"""Ablate direct selection vs model extraction and deterministic source coverage."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import tempfile
import time

from .coverage_report import ARMS, CASES, report
from .intent import IntentPlanner
from .memory import Memory, manage
from .planner import model_defaults
from .portals import Portals, TEST, expected
from .routing import train
from .source_agent import SourcePlanner, context


# Evaluation-only tasks. Each paraphrase occurs with both assignments of site roles.
QUESTIONS = {
    "reviews": ("我只关心{p}的用户评价，从一个店取就好。", "给我看一家店里买家对{p}的评分和评论。"),
    "specs": ("找一家有{p}净重数据的商店。", "帮我查一下{p}的净重是多少克，只用一处来源。"),
    "compare": ("我想比较两家店{p}标准版的含税价格。", "给{p}标准版比价，需要两家店各自的含税报价。"),
    "combine": ("请同时查询{p}的用户评价和净重。", "我需要{p}的净重，也想看看用户评价。"),
    "single_quote": ("只要一家店的{p}标准版含税价格。", "查一份{p}标准版的当前含税报价即可。"),
    "reviews_compare": ("看看{p}的用户评价，再比较两家店标准版的含税价格。",
                        "{p}标准版要在两家店比价，另外帮我收集用户评价。"),
}


def reference(case):
    review = dict(type="reviews", sources=1)
    specs = dict(type="specs", sources=1, fields=["weight"])
    prices = dict(type="quote", sources=2)
    return {"reviews": [review], "specs": [specs], "compare": [prices],
            "combine": [review, specs], "single_quote": [dict(type="quote", sources=1)],
            "reviews_compare": [review, prices]}[case]


def minimum_sets(seed, case):
    if case in ("reviews", "specs", "single_quote"):
        wanted = reference(case)[0]["type"]
        return [[site] for site in ("a", "b") if wanted in expected(seed, site, TEST)]
    return [["a", "b"]]


def approve(memory, scopes, product, needs):
    """Only a validated host request may use the catalog. A gap is not a partial plan."""
    if not needs:
        return [], {}, "abstain"
    plan = memory.plan_sources(scopes, product, needs)
    if plan["status"] == "gap":
        if plan["selected"] or not plan["gaps"]:
            raise RuntimeError("inconsistent gap response")
        return [], {}, "gap"
    selected = memory.confirm_sources(scopes, plan, product=product, requirements=needs)
    bindings = {site: [item["type"] for item in row["bindings"]]
                for site, row in zip(selected, plan["selected"], strict=True)}
    return selected, bindings, "covered"


def verify(browser, shops, selected, requirements, bindings):
    """Count fresh evidence by distinct site. Never count an incidental unbound role."""
    if len(selected) != len(set(selected)):
        return False, ["duplicate_source"]
    records = []
    for site in selected:
        visit = shops.visit(browser, site, TEST)
        if not visit["verified"] or visit["observed"] != expected(shops.seed, site, TEST):
            return False, ["unverified_visit"]
        facts = visit["observed"]
        if bindings is not None:
            facts = {role: facts[role] for role in bindings[site] if role in facts}
        records.append(facts)
    for need in requirements:
        role = need["type"]
        if sum(role in facts and (role != "specs" or "净重" in facts[role])
               for facts in records) < need["sources"]:
            return False, []
    return True, []


def trial(browser, shops, scopes, memory, args, case, wording, arm):
    goal = QUESTIONS[case][wording].format(p=TEST)
    needs = bindings = planner = None
    status = "direct"
    start = time.monotonic()
    if arm in ("structured", "oracle"):
        if arm == "oracle":
            needs = reference(case)
        else:
            planner = IntentPlanner(args.endpoint, args.model)
            needs = planner.extract(goal)
        selected, bindings, status = approve(memory, scopes, TEST, needs)
    else:
        planner = SourcePlanner(args.endpoint, args.model)
        ctx = context(memory, scopes, "index" if arm == "direct" else "none")
        selected = planner.plan(goal, ctx, memory)
    # Reveal the scoring key only after the proposed sources have been fixed.
    target = reference(case)
    verified, faults = verify(browser, shops, selected, target, bindings)
    elapsed = (time.monotonic() - start) * 1000
    if planner and not planner.usage_complete:
        faults.append("incomplete_usage")
    return dict(seed=shops.seed, case=case, wording=wording, arm=arm, selected=selected,
                expected=minimum_sets(shops.seed, case), verified=verified, faults=faults,
                requirements=needs, bindings=bindings, status=status,
                intent_correct=needs == target if needs is not None else None,
                elapsed_ms=round(elapsed, 2), calls=planner.calls if planner else 0,
                prompt_tokens=planner.prompt_tokens if planner else 0,
                completion_tokens=planner.completion_tokens if planner else 0)


def guardrails(binary, scopes, clone):
    """Revoke one site after planning. Never navigate on a missing or stale binding."""
    memory = Memory(binary, clone)
    task = dict(product=TEST, requirements=reference("compare"))
    plan = memory.plan_sources(scopes, **task)
    if len(memory.confirm_sources(scopes, plan, **task)) != 2:
        raise RuntimeError("failed to bind both sites")
    manage(binary, clone, "disable", scopes["b"])
    try:
        memory.confirm_sources(scopes, plan, **task)
    except (ValueError, RuntimeError):
        pass
    else:
        raise RuntimeError("stale plan survived disable")
    failed = memory.plan_sources(scopes, TEST, reference("compare"))
    if failed["status"] != "gap" or failed["selected"] or failed["gaps"][0]["missing"] != 1:
        raise RuntimeError("expected one missing offer")


def run(browser, args, stream):
    rows, learning = [], []
    arms = ("oracle",) if args.check_only else ARMS
    with tempfile.TemporaryDirectory(prefix="pr-coverage-") as folder:
        root = Path(folder)
        for i, seed in enumerate(args.seeds):
            with Portals(seed) as shops:
                db = root / f"{seed}.sqlite"
                scopes, costs = train(browser, shops, args.binary, db)
                learning.append(dict(seed=seed, **costs))
                frozen = db.read_bytes()
                clone = root / "trial.sqlite"
                clone.write_bytes(frozen)
                guardrails(args.binary, scopes, clone)
                for j, case in enumerate(CASES):
                    offset = (i + j) % len(arms)
                    for arm in arms[offset:] + arms[:offset]:
                        clone.write_bytes(frozen)
                        row = trial(browser, shops, scopes, Memory(args.binary, clone),
                                    args, case, (i // 2) % 2, arm)
                        rows.append(row)
                        print(json.dumps(row), flush=True)
                        if stream:
                            print(json.dumps(row), file=stream, flush=True)
                if db.read_bytes() != frozen:
                    raise RuntimeError("training data changed")
    if args.check_only:
        valid = all(not r["faults"] and r["verified"] and r["selected"] in r["expected"] for r in rows)
        return dict(valid=valid, oracle_trials=len(rows), learning=learning)
    result = report(rows, args.seeds)
    return dict(**result, learning=learning, model=args.model)


def main():
    from playwright.sync_api import sync_playwright
    endpoint, model = model_defaults()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, nargs="+", default=[4101, 4102, 4103, 4104])
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--endpoint", default=endpoint)
    parser.add_argument("--model", default=model)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.binary.is_file() or (not args.check_only and not args.model):
        parser.error("build the Rust binary and supply a model or --check-only")
    if len(set(args.seeds)) != len(args.seeds) or any(not 0 <= s < 2**63 for s in args.seeds):
        parser.error("expected distinct non-negative 63-bit seeds")
    if not args.check_only:
        try:
            SourcePlanner(args.endpoint, args.model)
        except ValueError as exc:
            parser.error(str(exc))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw, (args.output.open("x", encoding="utf-8")
                                    if args.output else nullcontext()) as stream:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PAGEREFLEX_CHROMIUM"),
                                     args=["--disable-gpu"])
        try:
            result = run(browser, args, stream)
        finally:
            browser.close()
        print(json.dumps({"coverage_summary": result}))
        if stream:
            print(json.dumps({"summary": result}), file=stream)
    # A real model may underperform. Require a valid matrix and a sound solver.
    return int(not result["valid"] or (not args.check_only
               and result["arms"]["oracle"]["correct"] != len(CASES) * len(args.seeds)))


if __name__ == "__main__":
    raise SystemExit(main())
