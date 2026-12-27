"""Isolated ablation of verified paths and offline induction. See docs/dreaming.md."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import tempfile
import time

from pagereflex.ax import BrowserError
from pagereflex.paths import Stop

from . import host
from .dream_report import ARMS, report, witnessed
from .grade import grade
from .memory import Memory, manage
from .observe import disclosure_probe, observe, search_probe, validate
from .planner import Planner, model_defaults
from .scenario import DREAM_LABELS, DREAM_TEST, DREAM_TRAIN, dream_fixture
from .server import Shops


def visit(pw, shops, args, seed, stage, memory, planner=None):
    from playwright.sync_api import Error

    fixture = dream_fixture(seed, stage)
    shops.reset(fixture)
    if planner is None:
        planner = Planner(args.endpoint, args.model)
    picker, delivery = DREAM_LABELS[stage]
    expected = [picker]
    if delivery:
        expected.insert(0 if fixture.delivery_first else 1, delivery)
    faults = []
    accepted = None
    evidence = {}
    ok = False
    memory.route = "none"
    started = time.monotonic()
    try:
        with host.browser(pw, shops.origins["a"], args.driver) as (page, driver):
            search = search_probe(page)

            def verify(result):
                nonlocal accepted
                probe = observe(page, "a", fixture.spec, shops.record)
                probe["search"] = search
                probes = {"a": probe}
                faults.extend(validate(fixture, probes, shops.events, probes))
                if result["offer"] is None or result["spec"] != result["offer"]["spec"]:
                    return False
                row = dict(site="a", model=result["model"],
                           url=result["url"], **result["offer"])
                answer = dict(offers=[row], missing=[], compared=False)
                verdict = grade(fixture, shops.origins, shops.events, answer)
                if verdict["ok"] and not faults:
                    accepted = result
                    return True
                return False

            try:
                data = host.run(args.binary, page, driver, fixture.model, fixture.spec,
                                None, memory.policy, planner, memory=memory, verify=verify)
            finally:
                evidence = disclosure_probe(page)
            ok = data == accepted and accepted is not None
            reason = "verified" if ok else "unverified result"
            if not ok:
                faults.append("unverified result")
    except (Stop, ValueError) as exc:
        reason = str(exc)
        if reason not in {"no model in this demo", "missing disclosure evidence", "blocked binding",
                          "expected one unique visible label from the model", "incomplete model choice"}:
            faults.append("unexpected stop")
    except (Error, BrowserError, OSError) as exc:
        reason = "transport"
        faults.append(str(exc) if isinstance(exc, BrowserError) else type(exc).__name__)
    elapsed = round((time.monotonic() - started) * 1000, 2)
    if evidence.get("labels") != expected:
        faults.append("wrong fixture")
    if planner.calls and planner.last_choices != [picker]:
        faults.append("wrong model choices")
    requests = sum(e["event"] == "quote_requested" for e in shops.events)
    if not ok and (evidence.get("trace") != [] or evidence.get("clicks") != [] or requests):
        faults.append("missing evidence or action after refusal")
    return dict(seed=seed, stage=stage, arm=memory.policy, ok=ok and not faults,
                route=memory.route, reason=reason, faults=faults, elapsed_ms=elapsed,
                model_calls=planner.calls, model_ms=round(planner.elapsed_ms, 2),
                prompt_tokens=planner.prompt_tokens, completion_tokens=planner.completion_tokens,
                tokens=planner.tokens if planner.usage_complete else None,
                usage_complete=planner.usage_complete, selected=planner.last_selection,
                evidence=evidence, quote_requests=requests, driver=args.driver, action_driver="cdp", model=args.model,
                observed=accepted["offer"] if accepted else None)


def decision(summary, negative):
    a = summary["arms"]
    exact, dream, lexical = (a[k] for k in ("exact", "dream", "lexical"))
    new = dream["stages"]["new"]
    retained = (summary["valid"] and new["correct"] >= 0.8 * new["n"]
                and new["model_calls"] == 0 and dream["correct"] >= exact["correct"]
                and exact["model_calls"] > 0 and dream["model_calls"] <= 0.8 * exact["model_calls"])
    stronger = (dream["correct"] > lexical["correct"] or
                (dream["correct"] == lexical["correct"] and dream["model_calls"] < lexical["model_calls"]))
    # Quarantining after a mistake is useful, but not safe enough for default use.
    no_misclicks = bool(negative) and all(not r["faults"] and witnessed(r) for r in negative)
    contained = bool(negative) and all(r["isolated"] for r in negative)
    return dict(keep_experimental=retained and contained,
                qualifies_for_default=retained and stronger and contained and no_misclicks)


def run(pw, args, stream):
    def record(row):
        if stream:
            print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
        print(row["seed"], row["stage"], row["arm"], row["route"], row["reason"],
              row["faults"], row["model_calls"], row["tokens"], row["elapsed_ms"], flush=True)

    measured, training, negative, offline = [], [], [], []
    hosts = {"a": "127.0.0.1", "b": "localhost"}
    with tempfile.TemporaryDirectory(prefix="pr-dream-") as folder, Shops(
            dream_fixture(args.seeds[0], "learn1"), hosts=hosts) as shops:
        scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                     capability="public-quote")
        for i, seed in enumerate(args.seeds):
            frozen = Path(folder) / f"{seed}.sqlite"
            with Memory(args.binary, frozen) as learning:
                for stage in DREAM_TRAIN:
                    row = visit(pw, shops, args, seed, stage, learning)
                    record(row)
                    if not row["ok"] or row["route"] != "structure":
                        raise RuntimeError("invalid warm-up, no usable comparison")
                    training.append(row)
            offline.extend(learning.offline)
            if len(learning.offline) != 1 or learning.offline[0]["status"] != "validated":
                raise RuntimeError("no independently validated generalization")
            snapshot = manage(args.binary, frozen, "inspect", scope)
            if snapshot["traces"] != 3 or len(snapshot["versions"]) != 3:
                raise RuntimeError("bad training snapshot")

            def clone(stage, arm):
                # No connections remain open. Never share measured writes or quarantine.
                db = Path(folder) / f"{seed}-{stage}-{arm}.sqlite"
                shutil.copy2(frozen, db)
                return Memory(args.binary, db, arm)

            for j, stage in enumerate(DREAM_TEST):
                offset = (i + j) % len(ARMS)
                for arm in ARMS[offset:] + ARMS[:offset]:
                    row = visit(pw, shops, args, seed, stage, clone(stage, arm))
                    record(row)
                    measured.append(row)

            target = clone("poison", "dream")
            row = visit(pw, shops, args, seed, "poison", target)
            after = manage(args.binary, target.path, "dream", scope)
            # A contradicted text rule is retired. The independently proven
            # structural route may still earn one new candidate.
            book = after["book"]
            picker = DREAM_LABELS["poison"][0]
            row["isolated"] = (
                row["ok"] and not row["faults"] and witnessed(row)
                and row["route"] == "structure" and row["model_calls"] == 0
                and after["status"] == "quarantined" and not manage(args.binary, target.path, "dream", scope)["changed"]
                and book["generalization"]["revision"] == snapshot["generalization"]["revision"]
                and book["versions"][:-1] == snapshot["versions"]
                and book["versions"][-1]["picker"] == picker
                and book["versions"][-1]["status"] == "candidate"
                and book["traces"] == snapshot["traces"] + 1)
            record(row)
            negative.append(row)
            if manage(args.binary, frozen, "inspect", scope) != snapshot:
                raise RuntimeError("contaminated source snapshot")
    summary = report(measured, args.seeds)
    summary["decision"] = decision(summary, negative)
    summary["extra"] = dict(
        training_visits=len(training), training_ms=round(sum(r["elapsed_ms"] for r in training), 2),
        training_tokens=sum(r["tokens"] for r in training), offline=offline,
        negative_visits=len(negative), quarantined=sum(r["isolated"] for r in negative))
    return summary


def main():
    from playwright.sync_api import sync_playwright

    endpoint, model = model_defaults()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver", choices=("agent-browser", "cdp"), default="agent-browser")
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--seeds", type=int, nargs="+", default=[101, 202, 303, 404, 505])
    parser.add_argument("--endpoint", default=endpoint)
    parser.add_argument("--model", default=model)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.model or not args.binary.is_file() or len(set(args.seeds)) != len(args.seeds):
        parser.error("expected configured model, built binary and distinct seeds")
    try:
        Planner(args.endpoint, args.model)
    except ValueError as exc:
        parser.error(str(exc))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw, (args.output.open("x", encoding="utf-8")
                                    if args.output else nullcontext()) as stream:
        result = run(pw, args, stream)
        print(json.dumps(result, indent=2))
        if stream:
            print(json.dumps({"summary": result}), file=stream)
    # Check behavior and integrity. A negative research result must remain publishable.
    arms = result["arms"]
    n = len(args.seeds)
    return int(not (result["valid"] and result["extra"]["quarantined"] == n
                    and arms["exact"]["stages"]["known"]["correct"] == n
                    and arms["dream"]["stages"]["new"]["routes"] == {"dream": n}
                    and arms["dream"]["stages"]["new"]["correct"] == n
                    and all(arms["dream"]["stages"][stage]["routes"] == {"structure": n}
                            and arms["dream"]["stages"][stage]["correct"] == n
                            for stage in ("collision", "unrelated"))))


if __name__ == "__main__":
    raise SystemExit(main())
