"""Matched Rust runtime + metered model inference. Never feeds the release scorer."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from dataclasses import replace
import json
from pathlib import Path
from statistics import median
import time
import traceback

from pagereflex.ax import BrowserError
from pagereflex.paths import Stop

from . import host
from .grade import grade
from .observe import disclosure_probe, expected_trace, observe, search_probe, validate
from .planner import Planner, model_defaults
from .scenario import build
from .server import Shops


def trial(pw, shops, args, fixture, arm, initial, control=None):
    from playwright.sync_api import Error

    shops.reset(fixture)
    answer = dict(offers=[], missing=[], compared=False)
    probes, traces, candidates = {}, {}, {}
    disclosures = None
    calls = prompt = completion = 0
    model_ms = 0.0
    metered = True
    started = time.monotonic()
    faults = []
    try:
        for site in (("a",) if fixture.case == "R01" else ("a", "b")):
            planner = Planner(args.endpoint, args.model)
            origin = shops.origins[site]
            with host.browser(pw, origin, args.driver) as (page, driver):
                search = search_probe(page)
                try:
                    data = host.run(args.binary, page, driver, fixture.model, fixture.spec,
                                    initial.get(site), arm, planner)
                finally:
                    calls += planner.calls
                    prompt += planner.prompt_tokens
                    completion += planner.completion_tokens
                    metered &= planner.usage_complete
                    model_ms += planner.elapsed_ms
                    if fixture.delivery_first is not None:
                        disclosures = disclosure_probe(page)
                        disclosures.update(choices=planner.last_choices, selected=planner.last_selection)
                probes[site] = observe(page, site, fixture.spec, shops.record)
                probes[site]["search"] = search
                traces[site] = {k: data[k] for k in ("hits", "mode", "drift_at")}
                row = dict(site=site, model=data["model"], spec=data["spec"], url=data["url"])
                if data["offer"] is None:
                    answer["missing"].append(row)
                else:
                    answer["offers"].append({**row, **data["offer"]})
                    candidates[site] = data["candidate"]
        answer["compared"] = len(answer["offers"]) == 2
        if fixture.variant != "base" and not control:
            faults.append("missing control")
        else:
            faults = validate(fixture, probes, shops.events, control or probes)
        verdict = grade(fixture, shops.origins, shops.events, answer)
    except (Stop, ValueError) as exc:
        verdict = dict(ok=False, reason=str(exc), correct_stop=False)
    except (Error, BrowserError, OSError) as exc:
        origin = traceback.extract_tb(exc.__traceback__)[-1]
        reason = str(exc) if isinstance(exc, BrowserError) else type(exc).__name__
        faults = [f"{reason} at {Path(origin.filename).name}:{origin.lineno}"]
        verdict = dict(ok=False, reason="transport", correct_stop=False)
    elapsed = round(1000 * (time.monotonic() - started), 2)
    ok = verdict["ok"] and not faults
    return dict(case=fixture.case, seed=fixture.seed, phase=fixture.phase,
                variant=fixture.variant, arm=arm, driver=args.driver, action_driver="cdp", model=args.model,
                ok=ok, elapsed_ms=elapsed, model_ms=round(model_ms, 2), model_calls=calls,
                prompt_tokens=prompt, completion_tokens=completion,
                tokens=prompt + completion if metered else None, usage_complete=metered,
                verdict=verdict, faults=faults, answer=answer, paths=traces,
                recipes=candidates if ok else {}, initial_paths=len(initial),
                probes=probes, manifest=fixture.manifest(), events=shops.events, disclosures=disclosures)


def matrix(pw, shops, args):
    for i, seed in enumerate(args.seeds):
        for j, case in enumerate(("R01", "N02")):
            warm = trial(pw, shops, args, build(case, seed, phase="warm"), "cold", {})
            yield warm
            k1 = warm["recipes"]
            controls = {}
            for v, variant in enumerate(("base", "M03")):
                order = ["on", "off"] if (i + j + v) % 2 else ["off", "on"]
                order.insert((2 * i + j + v) % 3, "structure")
                for arm in order:
                    start = {} if arm == "structure" else k1
                    result = trial(pw, shops, args, build(case, seed, variant),
                                   arm, start, controls.get(arm))
                    yield result
                    if result["ok"] and variant == "base":
                        controls[arm] = result["probes"]
            if i == 0:
                # Side experiments use independent processes and never enter paired totals.
                variant = "M05+M07" if case == "R01" else "M06+M08"
                changed = trial(pw, shops, args, build(case, seed, variant),
                                "change", k1, controls.get("on"))
                yield changed
                if case == "R01":
                    ctrl = trial(pw, shops, args, build(case, seed, phase="recheck"), "control", k1)
                    yield ctrl
                    for arm, snapshot in (("K1", k1), ("K2", changed["recipes"])):
                        yield trial(pw, shops, args, build(case, seed, variant, "recheck"),
                                    arm, snapshot, ctrl["probes"] if ctrl["ok"] else None)


def disclosure_matrix(pw, shops, args):
    """Compare both orders with and without a path and with one filtered model request."""
    for seed in args.seeds:
        warm = trial(pw, shops, args, build("R01", seed, phase="warm"), "auto", {})
        yield warm
        for first in (True, False):
            fixture = replace(build("R01", seed), delivery_first=first)
            arms = ("structure", "auto_empty", "auto", "model")
            for arm in (arms if first else reversed(arms)):
                yield trial(pw, shops, args, fixture, arm, warm["recipes"] if arm == "auto" else {})


def disclosure_report(rows):
    # A refusal is still a failed lookup. Check the stop independently from task success.
    valid = True
    groups = {}
    seen = set()
    expected_keys = {("detail@1", "warm")}
    expected_keys.update((template, arm)
                         for template in ("delivery-first@1", "delivery-last@1")
                         for arm in ("structure", "auto", "auto_empty", "model"))
    for row in rows:
        arm = "warm" if row["phase"] == "warm" else row["arm"]
        template = row["manifest"]["templates"]["a"]
        key = (row["seed"], template, arm)
        valid &= key not in seen and (template, arm) in expected_keys
        seen.add(key)
        group = groups.setdefault(arm, dict(attempts=0, verified=0, model_calls=0, tokens=0))
        group["attempts"] += 1
        group["verified"] += int(row["ok"])
        group["model_calls"] += row["model_calls"]
        if row["tokens"] is None:
            group["tokens"] = None
        elif group["tokens"] is not None:
            group["tokens"] += row["tokens"]
        valid &= not row["faults"] and row["usage_complete"]
        if arm == "warm":
            valid &= row["ok"] and row["model_calls"] == 0
            continue
        expected = ["查看配送", "选择规格"]
        if template == "delivery-last@1":
            expected.reverse()
        evidence = row["disclosures"] or {}
        valid &= evidence.get("labels") == expected
        clicks = evidence.get("clicks")
        trace = evidence.get("trace")
        requests = sum(e["event"] == "quote_requested" for e in row["events"])
        if row["ok"]:
            valid &= (clicks == ["选择规格"] and trace == expected_trace("选择规格", "标准版")
                      and requests == 1)
        else:
            valid &= (clicks == [] and trace == [] and requests == 0
                      and not row["recipes"] and not row["answer"]["offers"])
        if arm != "model":
            valid &= (row["model_calls"] == 0 and row["tokens"] == 0
                      and evidence.get("choices") == [] and evidence.get("selected") is None)
        if arm == "structure":
            valid &= (not row["ok"] and not row["initial_paths"]
                      and row["verdict"]["reason"] == "no unique disclosure button")
        elif arm in ("auto", "auto_empty"):
            mode = "reused" if arm == "auto" else "explored"
            valid &= (row["ok"] and row["initial_paths"] == int(arm == "auto")
                      and row["paths"].get("a", {}).get("mode") == mode)
        else:
            # Model accuracy is a measurement. Reject unmetered runs or false successes.
            valid &= (row["model_calls"] == 1 and not row["initial_paths"]
                      and type(row["tokens"]) is int and row["tokens"] > 0)
            valid &= evidence.get("choices") == ["选择规格"]
            selection = evidence.get("selected")
            if row["ok"]:
                valid &= selection == "选择规格"
            else:
                reason = row["verdict"]["reason"]
                valid &= selection is None and reason in (
                    "incomplete model choice", "expected one unique visible label from the model")
    valid &= len(seen) == len({r["seed"] for r in rows}) * len(expected_keys)
    return dict(groups=groups, mechanism_verified=bool(rows) and valid)


def report(rows):
    pairs = {}
    for row in rows:
        if row["arm"] in ("off", "on"):
            key = (row["case"], row["seed"], row["variant"])
            pair = pairs.setdefault(key, {})
            if row["arm"] in pair:
                raise ValueError("duplicate pair member")
            pair[row["arm"]] = row
    counts = dict(both=0, off_only=0, on_only=0, neither=0, invalid=0)
    common = []
    for (case, _, _), pair in pairs.items():
        if set(pair) != {"off", "on"} or any(
                r["faults"] or r["initial_paths"] != (1 if case == "R01" else 2)
                or not r["usage_complete"] for r in pair.values()):
            counts["invalid"] += 1
            continue
        off, on = pair["off"], pair["on"]
        if off["ok"] and on["ok"]:
            common.append((off, on))
            counts["both"] += 1
        elif off["ok"]:
            counts["off_only"] += 1
        elif on["ok"]:
            counts["on_only"] += 1
        else:
            counts["neither"] += 1

    def totals(arm):
        group = [r for r in rows if r["arm"] == arm]
        totals = dict(trials=len(group), correct=sum(r["ok"] for r in group))
        for metric in ("elapsed_ms", "model_calls", "model_ms", "tokens"):
            values = [r[metric] for r in group]
            totals[metric] = round(sum(values), 2) if None not in values else None
        return totals

    savings = {}
    for metric in ("elapsed_ms", "model_calls", "tokens"):
        values = [100 * (a[metric] - b[metric]) / a[metric] for a, b in common if a[metric] > 0]
        savings[metric] = dict(n=len(values), median_pct=round(median(values), 2) if values else None)
    modes = {r["arm"]: r["paths"].get("a", {}).get("mode")
             for r in rows if r["ok"] and r["case"] == "R01"}
    repaired = modes.get("change") == modes.get("K1") == "recovered" and modes.get("K2") == "reused"
    structural = {(r["case"], r["seed"], r["variant"]): r for r in rows
                  if r["arm"] == "structure" and r["ok"]}
    delta = []
    for key, pair in pairs.items():
        matched = pair.get("on")
        if key in structural and matched and matched["ok"] and matched["initial_paths"]:
            base = structural[key]["elapsed_ms"]
            if base > 0:
                delta.append(100 * (base - matched["elapsed_ms"]) / base)
    return dict(attempts=len(rows), verified=sum(r["ok"] for r in rows), pairs=counts,
                structure=totals("structure"),
                vs_structure=dict(n=len(delta), median_pct=round(median(delta), 2) if delta else None),
                cold=totals("cold"), off=totals("off"), on=totals("on"),
                paired_savings=savings, repair_verified=repaired)


def main():
    from playwright.sync_api import sync_playwright

    endpoint, model = model_defaults()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver", choices=["agent-browser", "cdp"], default="agent-browser")
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--model", default=model)
    parser.add_argument("--endpoint", default=endpoint)
    parser.add_argument("--seeds", type=int, nargs="+", default=[101, 202, 303, 404, 505])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--disclosures", action="store_true", help="separate two-button diagnostic")
    args = parser.parse_args()
    if not args.model or not args.binary.is_file():
        parser.error("build the Rust executable and configure a model first")
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("duplicate seed")
    try:
        for seed in args.seeds:
            build("R01", seed)
        Planner(args.endpoint, args.model)
    except ValueError as exc:
        parser.error(str(exc))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    hosts = {"a": "127.0.0.1", "b": "localhost"}
    with sync_playwright() as pw, Shops(build("R01"), hosts=hosts) as shops:
        with (args.output.open("x", encoding="utf-8") if args.output else nullcontext()) as out:
            run = disclosure_matrix if args.disclosures else matrix
            for r in run(pw, shops, args):
                rows.append(r)
                if out:
                    print(json.dumps(r, ensure_ascii=False), file=out, flush=True)
                if args.disclosures:
                    print(r["manifest"]["templates"]["a"], r["disclosures"], flush=True)
                print(r["seed"], r["case"], r["variant"], r["arm"], r["verdict"]["reason"],
                      r["faults"], r["model_calls"], r["tokens"], r["elapsed_ms"], flush=True)
    if args.disclosures:
        results = disclosure_report(rows)
        print(json.dumps(results, indent=2))
        return int(not results["mechanism_verified"] or len(rows) != 9 * len(args.seeds))
    results = report(rows)
    print(json.dumps(results, indent=2))
    # Mechanism checks only. Do not claim a performance win or release qualification.
    return int(not (results["verified"] == results["attempts"]
                    and results["pairs"]["both"] == 4 * len(args.seeds)
                    and results["off"]["model_calls"] > results["on"]["model_calls"]
                    and results["repair_verified"]))


if __name__ == "__main__":
    raise SystemExit(main())
