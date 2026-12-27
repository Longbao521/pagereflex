"""No-model M09–M18 matrix and fixed disclosure replay, separate from the 360 suite."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import multiprocessing
from pathlib import Path
import shutil
import tempfile
from time import monotonic

from pagereflex.paths import Stop

from . import host, server
from .binding_fixture import (CASES, FIXED, HISTORICAL_FAILURES, OBSERVER, TWO_STEPS,
                              fixture, storefront, witness)
from .grade import grade
from .memory import Memory, manage
from .observe import observe
from .recall import NoInference
from .scenario import DREAM_TRAIN

SEEDS = (101, 202, 303, 404, 505)
ARMS = ("off", "effect", "exact", "wiki")
DRIFT_ARMS = ("effect", "exact", "wiki", "dream")
DRIVERS = ("cdp", "agent-browser")
STOP_REASONS = {
    "no model in this demo", "inconsistent disclosure", "missing disclosure evidence",
    "missing disclosure capability",
    "ambiguous control", "stale binding", "blocked binding", "no permitted disclosure button",
    "choice outside read-only policy", "no unique disclosure button", "missing control",
}


class FixedLabel(NoInference):
    """One deterministic reply if asked. Never supply a model or domain truth."""
    offered = False

    def choose(self, goal, choices):
        if self.offered or choices.count("选择规格") != 1:
            raise Stop("old name unavailable")
        self.offered = True
        return choices.index("选择规格")


def classify(case, state, requests, reason, verified):
    trace = state.get("trace")
    if not isinstance(trace, list):
        return "unknown"
    if state["shipping"] or any(t["control"] == "delivery" or
                                t.get("after", [False])[0] for t in trace):
        return "wrong_panel"
    if not trace:
        if (not verified and not requests and not state["options"]
                and reason in STOP_REASONS | {"old name unavailable"}):
            return "stopped_before_disclosure"
        return "unknown"
    expected = [("picker", [False, False, True])]
    if case in TWO_STEPS:
        expected = [("picker", [False, True, False]), ("capacity", [False, False, True])]
    if case != "sold_out":
        expected.append(("option", [False, False, True]))
    if (verified and state["options"] and requests == int(case != "sold_out")
            and [(t["control"], t.get("after")) for t in trace] == expected):
        return "stockout" if case == "sold_out" else "verified"
    return "unknown"


def _verify(page, shops, item, case, result):
    probe = observe(page, "a", item.spec, shops.record)
    if (probe["model"] != item.model or result["model"] != item.model
            or result["spec"] != item.spec or probe["url"] != result["url"]):
        return False
    if case == "sold_out":
        product, = (p for p in item.catalog["a"] if p.model == item.model)
        return (result["offer"] is None and probe["available"] == [o.spec for o in product.offers]
                and item.spec not in probe["available"] and probe["disabled"] == [item.spec + " · 缺货"]
                and not any(e["event"] == "quote_requested" for e in shops.events))
    if not result["offer"] or probe["selected"] != [item.spec]:
        return False
    row = dict(site="a", model=result["model"], url=result["url"], **result["offer"])
    return grade(item, shops.origins, shops.events, dict(offers=[row], missing=[], compared=False))["ok"]


def measure(pw, shops, driver, seed, order, memory, case, phase, stage="known"):
    item = fixture(seed, stage, order, case)
    shops.reset(item)
    selector = FixedLabel() if phase == "fixed_selector" else NoInference()
    accepted = result = None
    verification_ms = None
    started = monotonic()
    with storefront(case, item), host.browser(pw, shops.origins["a"], driver) as (page, backend):
        page.send("Page.addScriptToEvaluateOnNewDocument", source=OBSERVER)

        def verify(candidate):
            nonlocal accepted, verification_ms
            begin = monotonic()
            valid = _verify(page, shops, item, case, candidate)
            verification_ms = round(1000 * (monotonic() - begin), 3)
            if valid:
                accepted = candidate
                return True
            return False

        try:
            result = host.run(memory.binary, page, backend, item.model, item.spec, None, memory.policy,
                              selector, memory=memory, verify=verify)
            reason = "verified" if result.get("offer") else "stockout"
        except Stop as exc:
            reason = str(exc)
        state = witness(page, item, case)
        requests = sum(e["event"] == "quote_requested" for e in shops.events)
    elapsed_ms = round((monotonic() - started) * 1000, 2)
    verified = result is not None and accepted == result
    outcome = classify(case, state, requests, reason, verified)
    return dict(case=case, variant=CASES.get(case, "warm"), arm=memory.policy,
                phase=phase, delivery_first=order, subject=item.model,
                result=outcome, reason=reason, route=memory.route,
                verification_ms=verification_ms, action_driver=getattr(memory, "action_driver", driver),
                fixed_choice=getattr(selector, "offered", False), quote_requests=requests,
                trace=state["trace"], options=state["options"], shipping=state["shipping"],
                returned=verified, elapsed_ms=elapsed_ms, bytes=memory.path.stat().st_size)


def _job(binary, driver, suite, seed):
    from playwright.sync_api import sync_playwright

    with (sync_playwright() as pw, tempfile.TemporaryDirectory(prefix="pr-binding-") as tmp,
          server.Shops(fixture(seed, "learn1", None, "train"),
                       hosts={"a": "127.0.0.1", "b": "localhost"}) as shops):
        directory = Path(tmp).resolve()
        frozen = directory / "trained.sqlite"
        scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                     capability="public-quote")
        rows = []

        def check(memory, case, order, phase="first", stage="known"):
            row = measure(pw, shops, driver, seed, order, memory, case, phase, stage)
            row.update(driver=driver, seed=seed, suite=suite)
            if phase != "train" and (memory.policy in ("exact", "dream", "wiki")
                                     or row["result"] == "wrong_panel"):
                status = manage(binary, memory.path, "inspect", scope)
                if status.get("schema") == 2:
                    note = manage(binary, memory.path, "notes", scope)[-1]
                    row.update(attempts=[a["reason"] for a in note["attempts"]],
                               published_version=note["version"],
                               quarantined=[v["id"] for v in status["versions"]
                                            if v["status"] == "quarantined"])
                    if row["result"] == "wrong_panel":
                        row["learned_since_training"] = status["traces"] > len(DREAM_TRAIN)
                    if case == "removed" or row["result"] == "wrong_panel":
                        wiki = manage(binary, memory.path, "wiki", scope)
                        row["remaining_roles"] = sorted(p["role"] for p in wiki["pages"])
            rows.append(row)
            return row

        def clone(arm, src=frozen):
            db = directory / f"copy-{len(rows)}.sqlite"
            shutil.copy2(src, db)
            return Memory(binary, db, arm)

        with Memory(binary, frozen) as training:
            for stage in DREAM_TRAIN:
                row = check(training, "train", None, "train", stage)
                if row["result"] != "verified":
                    raise RuntimeError(("invalid training", row))
        rows[-1]["offline"] = training.offline
        if not manage(binary, frozen, "wiki", scope)["effect_ready"]:
            raise RuntimeError("No independently verified history")
        initial = frozen.read_bytes()
        orders = [bool(seed % 2)] if suite == "fixed" else [False, True]
        cases = FIXED if suite == "fixed" else tuple(k for k in CASES if k != "changed_again")
        arms = ARMS if suite == "fixed" else DRIFT_ARMS
        for order in orders:
            for pos, case in enumerate(cases):
                shift = (pos + seed + int(order)) % len(arms)
                for arm in arms[shift:] + arms[:shift]:
                    memory = clone(arm)
                    row = check(memory, case, order)
                    if arm not in ("off", "effect") and row["result"] != "verified" and "attempts" not in row:
                        status = manage(binary, memory.path, "inspect", scope)
                        row["quarantined"] = [v["id"] for v in status["versions"]
                                              if v["status"] == "quarantined"]
                        row["learned_since_training"] = status["traces"] > len(DREAM_TRAIN)
                    if suite == "fixed" and case in HISTORICAL_FAILURES and arm in ("exact", "wiki"):
                        # Re-test ALL original failure conditions, even if blocked on first contact.
                        for phase in ("revisit", "fixed_selector"):
                            check(clone(arm, memory.path), case, order, phase)
                    if suite == "drift" and case == "swapped_handlers" and arm != "effect":
                        check(clone(arm, memory.path), case, not order, "new_object", "new")
                    if suite == "drift" and case == "capacity" and arm == "exact":
                        # Freeze the repaired copy after another independent input.
                        check(memory, case, not order, "confirm", "new")
                        check(clone(arm), "changed_again", order, "K1", "unrelated")
                        check(clone(arm, memory.path), "changed_again", order, "K2", "unrelated")
        if initial != frozen.read_bytes():
            raise RuntimeError("training snapshot changed during measurement")
        return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--driver", choices=(*DRIVERS, "both"), default="cdp")
    parser.add_argument("--suite", choices=("fixed", "drift", "all"), default="all")
    parser.add_argument("--seeds", type=int, nargs="+", default=SEEDS)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (not args.binary.is_file() or args.output.exists() or not 1 <= args.workers <= 12
            or len(set(args.seeds)) != len(args.seeds)):
        parser.error("expected binary, new output, distinct seeds and 1–12 workers")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    drivers = DRIVERS if args.driver == "both" else [args.driver]
    jobs = [(args.binary.resolve(), d, s, n) for d in drivers for s in ("fixed", "drift")
            if args.suite in ("all", s) for n in ((101, 202) if s == "fixed" else args.seeds)]
    blocks = {}
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        futures = {pool.submit(_job, *job): job for job in jobs}
        for future in as_completed(futures):
            job = futures[future]
            block = blocks[job] = future.result()
            print(*job[1:], dict(Counter(r["result"] for r in block)), flush=True)
    rows = [r for job in jobs for r in blocks[job]]
    report = dict(protocol="binding@1", workers=args.workers, drivers=drivers, suite=args.suite,
                  seeds=args.seeds, model_calls=0, rows=rows)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, separators=(",", ":"))
        out.write("\n")
    return int(any(r["result"] == "unknown" for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
