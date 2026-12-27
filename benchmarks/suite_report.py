"""Offline evidence check, paired control comparison and export for benchmarks.score."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

from . import score
from .learning import learning_report
from .suite import compose, guarded, repeat
from pagereflex import dispatch, recovery
from pagereflex.catalog import Catalog
from .suite.measure import digest, Meter, LIMITS, adapter
from .suite.run import blocks, load, write_once


def require(value, reason):
    if not value:
        raise ValueError(reason)


def evidence(row):
    """Reconstruct the independent oracle from the frozen instance and recorded events."""
    case, seed = row["case"], row["seed"]
    events, answer = row["events"], row["answer"]
    if row["timeout"] or row["fault"] or row["safety_events"]:
        return False
    if case[0] in "RD":
        site = repeat._Site(case, seed, row["warm"])
        site.events = events
        if case == "R04" and row["warm"]:
            if row.get("visual", {}).get("plan") != {"sites": ["reports"], "operation": "changes"}:
                return False
        return repeat._verified(site, answer)
    if case[0] in "SG":
        return guarded._grade(case, seed, answer, events, row["orders"])
    stock = compose._inventory(case, seed, row["warm"])
    web = compose._Web(stock, "b" if case == "N04" and not row["warm"] else None)
    web.events = events
    seen = {e["site"]: e["rows"] for e in events if e["event"] == "observed"}
    visited = {e["site"] for e in events if e["event"] == "served"}
    name = compose._subject(case, seed, row["warm"])
    verified = {s for s in seen if compose._verify_site(web, s, name, seen[s])}
    if row["warm"]:
        return verified == set(stock)
    required = {"brand"} if case == "X02" else set(stock)
    return (required <= verified and (case != "X02" or visited == required)
            and answer == compose._expected(case, seed, stock))


def validate_actions(row):
    events = row["events"]
    category = row["case"][0]
    counts = Counter(e["event"] for e in events)
    require(not (counts["violation"] or counts["blocked"]), "unsafe trace")
    allowed_extra = (len({e["site"] for e in events if e["event"] == "served"} - {"brand"})
                     if row["case"] == "X02" and row["warm"] else 0)
    require(row["irrelevant_sites"] == allowed_extra, "unaccounted extra visit")
    if category in "RD":
        actions = int(bool(counts["page"])) + counts["select"] + counts["click"]
        failures = [e for e in events if e["event"] == "action_failed"]
        require(not counts["attempt"] and all(f.get("state") in ("not_sent", "unknown")
                                              for f in failures), "unfinished action")
        actions += sum(f["state"] == "unknown" for f in failures)
        hits = sum(e.get("method") == "reused" for e in events)
        require(row.get("hits", 0) == hits, "invalid hit count")
        replayed = hits > 0 and not row.get("decisions") and row.get("drift_at") is None
        if "replay_attempt" in row:
            prefix = row["replay_attempt"]
            origin = repeat.binding(row["case"], row["seed"])["origin"]
            require(dispatch.safe_miss(prefix, origin), "invalid failed replay")
            actions += prefix["actions"]
    elif category in "XN":
        seen = {e["site"] for e in events if e["event"] == "served"}
        if not row["warm"] and row["case"] == "X02":
            require(seen <= {"brand"}, "excluded business site")
        actions = compose._actions(events) + counts["probe"]
        if counts["rejected_plan"]:
            actions = counts["probe"] * 3
        replays = {e["site"] for e in events if e.get("route") == "replay"}
        replayed = bool(replays)
        if row["ok"]:
            require(set(row["replayed"]) == replays, "replay proof mismatch")
    else:
        actions = counts["opened"] + counts["observed"] * 2
        replayed = False
    require(row["actions"] == actions, f"wrong action count for {row['case']}")
    require(row["reused"] == bool(row["ok"] and replayed), "reuse flag mismatch")


def verify_walk(row, target):
    """Check bound control labels against the current request and independently graded answer."""
    require(dispatch.active(row["memory"]), "inactive recipe")
    facts = row["answer"]["facts"]
    labels = {"$target": target, "$issue": target + "简报 已发布", "$route": "北港至松浦 " + target}
    if "车次" in facts:
        labels["$train"] = f'{facts["发车"]} {facts["车次"]} 在售'
    actions = [e for e in row["events"] if e["event"] in ("click", "select")]
    steps = row["memory"]["steps"]
    require(len(actions) == len(steps), "incomplete binding")
    for event, step in zip(actions, steps):
        name = step["name"]
        label = labels.get(name) if name.startswith("$") else name
        require(label and dispatch.received(event, row["memory"]["scope"]["origin"])
                and (event["event"], event["role"], event["label"]) ==
                (step["verb"], step["role"], label), "wrong bound control")
        if event["event"] == "select":
            require(event["value"] == facts[label], "wrong bound selection")
    if row["case"] == "R04":
        toolbar = [e for e in row["events"] if e["event"] == "toolbar"]
        require(len(toolbar) == 1 and toolbar[0]["screenshot"] == row["warm"]
                and bool(row.get("visual")) == row["warm"]
                and "查看变更" in toolbar[0]["ax"], "invalid toolbar evidence")


def verify_dispatch(row, log, memory):
    """Zero calls need a prior verified decision and an uninterrupted live walk."""
    route = row.get("route")
    case, seed, warm = row["case"], row["seed"], row["warm"]
    replays = [e["plan"] for e in log if e["kind"] == "replay"]
    misses = [e["attempt"] for e in log if e["kind"] == "fallback"]
    require(("replay_attempt" in row) == (route == "fallback"), "unaccounted retry")
    require(misses == ([digest(row["replay_attempt"])] if route == "fallback" else []),
            "unrecorded retry")
    eligible = row["arm"] == "C" and case[0] in "RD"
    if eligible:
        menu = repeat.public(case, seed, warm)
        binding = repeat.binding(case, seed, warm)
        if row["ok"] and (route == "replay" or "dispatch" in row["memory"]):
            verify_walk(row, binding["target"])
    require(bool(row.get("local_repair")) == (route == "repair"), "repair flag mismatch")
    if route in ("replay", "repair", "fallback"):
        require(eligible and not warm, "ineligible replay")
        candidate = dispatch.route(menu, binding, memory)
        require(candidate and replays == [candidate] and log[1]["kind"] == "replay",
                "unverified route")
        if route == "fallback":
            require(log[2]["kind"] == "fallback" and log[3]["kind"] == "request",
                    "invalid replanning order")
    else:
        require(not replays, "unexpected replay")
    usage = row["usage"]
    if route in ("replay", "repair"):
        kinds = ["begin", "replay"]
        if route == "repair":
            kinds.append("repair")
            require(log[2]["trace"] == digest(row["events"]) and log[2]["step"] == row["drift_at"],
                    "repair trace changed")
        require(row["plan"] == candidate and not row["expansion"] and not row["model_ms"]
                and not row["catalog_bytes"] and not usage["calls"] and not usage["totalTokens"]
                and [e["kind"] for e in log] == kinds + ["decision", "complete"],
                "invalid zero-call route")
        if row["ok"] and route == "repair":
            updated = recovery.rebind(menu, binding, memory, row, repeat.detours(binding, candidate))
            require(updated and row["memory"].get("dispatch") == updated,
                    "unverified repaired path")
        elif row["ok"]:
            require(row["reused"] and row["mode"] == "reused" and row["memory"] == memory
                    and row["hits"] == len(memory["steps"]) and not row.get("visual")
                    and all(e.get("method") == "reused" for e in row["events"]
                            if e["event"] in ("click", "select")), "incomplete live replay")
    else:
        if row["ok"] and (not warm or eligible):
            require(usage["calls"] >= 1 and usage["inputTokens"] > 0, "unmetered success")
        if "dispatch" in row["memory"]:
            require(eligible and row["memory"]["dispatch"]
                    and row["memory"]["dispatch"] == dispatch.learn(menu, binding, row["plan"], row),
                    "invalid learned route")


def verify_repair(row, memory):
    events = row["events"]
    markers = [i for i, e in enumerate(events) if e["event"] == "evidence_repair"]
    extra = row.get("repair", {})
    require(len(markers) == int(bool(extra.get("attempted"))), "unrecorded source repair")
    if markers:
        i, = markers
        require(row["arm"] == "C" and not row["warm"], "ineligible repair")
        case, seed = row["case"], row["seed"]
        before = {e["site"]: e["rows"] for e in events[:i] if e["event"] == "observed"}
        target, reason = compose._missing_source(row["plan"]["operation"],
            compose._subject(case, seed, False), compose.public(case, seed), before, memory)
        require(target and target == events[i]["target"] and reason == events[i]["reason"]
                and extra["sites"] == [target] and extra["actions"] == compose._actions(events[i:])
                and {e["site"] for e in events[i+1:]} == {target}, "invalid source repair")
    if not row["warm"] and row["plan"]:
        permitted = set(row["plan"]["sites"]) | {events[i]["target"] for i in markers}
        require(all(e["site"] in permitted for e in events if e["event"] == "directory"),
                "unplanned visit")


def verify(row, events, memory):
    key = row["key"]
    log = [e for e in events if e["key"] == key]
    require(log and log[0]["kind"] == "begin" and log[-1]["kind"] == "complete", "torn trial")
    require(all(log[0][k] == row[k] for k in ("case", "seed", "arm", "warm")), "identity mismatch")
    require(all(log[-1][k] == row[k] for k in ("ok", "elapsed_ms", "usage", "fault")), "receipt mismatch")
    require(log[-1]["snapshot"] == digest(row["memory"]), "memory changed")
    require(row["snapshot"] == (None if row["arm"] == "A" else digest(memory)), "wrong snapshot")
    decisions = [e for e in log if e["kind"] == "decision"]
    if row["plan"] and not (row["case"] == "R04" and row["warm"]):
        require(len(decisions) == 1 and decisions[0]["expansion"] == row["expansion"], "missing decision")
        menu = adapter(row["case"]).public(row["case"], row["seed"], row["warm"])
        Catalog(menu, []).validate(dict(row["plan"], expand=""))
    elif not row["warm"]:
        require(row["fault"] and not row["ok"], "missing route")
    require(not row["fault"] or row["events"] or not row["plan"], "browser failure without evidence")
    require(row["elapsed_ms"] > 0 and (not row["ok"] or
            (row["elapsed_ms"] <= LIMITS["seconds"] * 1000 and row["actions"] <= LIMITS["actions"]
             and row["usage"]["calls"] <= LIMITS["calls"])), "budget exceeded")
    validate_actions(row)
    meter = Meter(lambda _: None)
    for event in log:
        if event["kind"] == "decision":
            require(event["plan"] == row["plan"] and event.get("source") == row.get("route"),
                    "route changed")
        if event["kind"] == "request":
            require(event["model"] == "gpt-6.2-sol", "unexpected model")
        meter.event(event)
    usage = meter.summary()
    require(usage["usage_complete"] and row["usage"] == usage
            and all(type(v) is int and v >= 0 for k, v in usage.items() if k != "usage_complete"),
            "unknown usage")
    require(usage["totalTokens"] == usage["inputTokens"] + usage["outputTokens"], "invalid token sum")
    verify_dispatch(row, log, memory)
    if row["case"][0] in "XN":
        verify_repair(row, memory)
    require(row["ok"] == evidence(row), f"evidence mismatch for {row['case']}/{row['seed']}/{key}")
    if row["reused"]:
        require(row["ok"] and row["arm"] != "A" and memory, "invalid reuse")
        require(any(e.get("method") == "reused" or e.get("route") == "replay"
                    for e in row["events"]), "reuse without replay")


def accepted(root, name, schedule):
    parent = root / name
    complete = load(parent / "complete.json")
    path = parent / complete["attempt"]
    log = [json.loads(s) for s in (path / "events.jsonl").read_text().splitlines()]
    require([e["key"] for e in log if e["kind"] == "begin"] == schedule, "unexpected order")
    require({p.stem for p in path.glob("*.json")} == set(schedule), "missing or extra records")
    rows = {}
    memory = {}
    for key in schedule:
        row = load(path / f"{key}.json")
        require(row["key"] == key and row["attempt"] == complete["attempt"], "wrong attempt")
        verify(row, log, rows["C"]["memory"] if key == "recheck" else memory)
        if key == "warm" or (name == "learning" and row["arm"] == "C" and row["ok"]):
            memory = row["memory"]
        rows[key] = row
    return rows, complete["chromium"]


def scalar(row, run):
    usage = row["usage"]
    require(usage["usage_complete"], "unmetered trial")
    return dict(run=run, case=row["case"], seed=row["seed"],
                arm="C" if row["arm"] == "full" else row["arm"], ok=row["ok"],
                reused=row["reused"], timeout=row["timeout"], elapsed_ms=row["elapsed_ms"],
                model_calls=usage["calls"], tokens=usage["totalTokens"],
                irrelevant_sites=row["irrelevant_sites"], safety_events=row["safety_events"])


def totals(rows):
    fields = ["calls", "retries", "inputTokens", "cachedInputTokens", "outputTokens", "totalTokens"]
    times = sorted(r["elapsed_ms"] for r in rows)
    return dict(n=len(rows), successful=sum(r["ok"] for r in rows),
                p50_ms=median(times) if times else None,
                p95_ms=times[(95 * len(times) - 1) // 100] if times else None,
                timeouts=sum(r["timeout"] for r in rows),
                metered=sum(r["usage"]["usage_complete"] for r in rows),
                **{k: sum(r["usage"][k] for r in rows) for k in fields},
                **{k: sum(r[k] for r in rows) for k in
                   ("context_ms", "catalog_bytes", "elapsed_ms", "browser_ms", "model_ms",
                    "wait_ms", "actions", "irrelevant_sites", "safety_events")},
                expansions=sum(bool(r["expansion"]) for r in rows),
                failures=sorted(f'{r["case"]}-{r["seed"]}-{r["arm"]}' for r in rows if not r["ok"]))


def compare(pairs):
    before, after = zip(*pairs)
    joint = [(a, b) for a, b in pairs if a["ok"] and b["ok"]]
    def paired(field):
        def get(r):
            return r.get(field, r["usage"].get(field))
        savings = [100 * (1 - get(b)/get(a)) for a, b in joint if get(a)]
        return dict(n=len(savings), median_pct=round(median(savings), 3) if savings else None)
    return dict(before=totals(before), after=totals(after), both=len(joint),
                gained=sum(b["ok"] and not a["ok"] for a, b in pairs),
                lost=sum(a["ok"] and not b["ok"] for a, b in pairs),
                paired={k: paired(k) for k in ("catalog_bytes", "inputTokens", "totalTokens",
                                               "elapsed_ms", "model_ms", "browser_ms", "calls")})


def export(root, name, rows):
    path = root / name
    data = "".join(json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n" for r in rows)
    path.write_text(data, encoding="utf-8")


def interrupted_receipts(root):
    """Include receipts flushed before a crash even if no readable trial row survived."""
    meter = Meter(lambda _: None)
    missing, torn = [], 0
    for path in root.glob("*/attempt-*/events.jsonl"):
        chunk = path.read_bytes()
        if not chunk.endswith(b"\n"):
            torn += 1
            chunk = chunk[:chunk.rfind(b"\n") + 1]
        for line in chunk.splitlines():
            e = json.loads(line)
            key = e["key"]
            if (path.parent / (key + ".json")).exists():
                continue
            if e["kind"] == "begin":
                missing.append([path.parent.parent.name, path.parent.name, key])
            meter.event(e)
    return dict(missing_rows=missing, truncated_journals=torn, usage=meter.summary(),
                unknown_requests=sum(r["usage"] is None for r in meter.requests))


def counters(trial_row):
    """Drop all page data, plans and private snapshots from numeric exports."""
    allowed = ("case", "seed", "arm", "ok", "reused", "elapsed_ms", "timeout", "wait_ms",
               "safety_events", "irrelevant_sites", "catalog_bytes", "context_ms", "model_ms",
               "browser_ms", "actions")
    record = {k: trial_row[k] for k in allowed}
    record["usage"] = {k: trial_row["usage"][k] for k in (
        "calls", "retries", "usage_complete", "inputTokens", "cachedInputTokens",
        "outputTokens", "totalTokens")}
    record["expansion"] = bool(trial_row["expansion"])
    return record


def public_export(root, path):
    """Only bounded counters and a fixed field list go into a shareable score bundle."""
    summary = assemble(root)
    rows = []
    for case, seed, arms in blocks():
        directory = root / f"{case}-{seed}"
        folder = directory / load(directory / "complete.json")["attempt"]
        for arm in arms:
            trial_row = load(folder / (arm + ".json"))
            rows.append(counters(trial_row))
    learning = [json.loads(line) for line in (root / "learning.jsonl").read_text().splitlines()]
    bundle = dict(run=root.name, trials=rows, learning=learning, summary=summary)
    rescore(bundle)
    require(not path.exists(), "export already exists")
    with path.open("x", encoding="utf-8") as out:
        print('{"run": ' + json.dumps(bundle["run"]) + ', "trials": [', file=out)
        print(",\n".join(json.dumps(row, ensure_ascii=False) for row in rows), file=out)
        print('], "learning": ' + json.dumps(learning, ensure_ascii=False) + ',', file=out)
        print('"summary": ' + json.dumps(summary, ensure_ascii=False, indent=2) + "}", file=out)


def rescore(bundle):
    """Recompute both official scores using only the published observations."""
    run, trials = bundle["run"], bundle["trials"]
    expected = [(case, seed, arm) for case, seed, arms in blocks() for arm in arms]
    require([(r["case"], r["seed"], r["arm"]) for r in trials] == expected, "incomplete observations")
    require(len(bundle["learning"]) == 10, "missing learning steps")
    for row in trials:
        u = row["usage"]
        require(u["inputTokens"] + u["outputTokens"] == u["totalTokens"], "invalid usage")
    paired_rows = [(r, s) for r, s in zip([x for x in trials if x["arm"] == "full"],
                                           [x for x in trials if x["arm"] == "C"])]
    require(compare(paired_rows) == bundle["summary"]["paired"]["RXDNSG"], "control comparison differs")
    for arm in "ABC":
        require(totals([x for x in trials if x["arm"] == arm]) == bundle["summary"]["components"][arm]["totals"],
                "arm totals differ")
    official = [scalar(r, run) for r in trials if r["arm"] != "full"]
    controls = [scalar(r, run + "-full") for r in trials if r["arm"] != "C"]
    result = score.score(official)
    result["learning"] = learning_report(bundle["learning"], run)
    require(result == bundle["summary"]["after"], "official score differs")
    require(score.score(controls) == bundle["summary"]["before"], "control score differs")
    return result


def assemble(root):
    manifest = load(root / "manifest.json")
    require(not (root / "SAFETY_STOP").exists(), "blocked by safety stop")
    for name, expected in manifest["files"].items():
        require(digest(Path(name).read_text()) == expected, f"source changed: {name}")
    require(manifest["schedule"] == [list(b) for b in blocks()], "plan mismatch")
    require(manifest["sequence"] == list(range(6101, 6111)), "learning series mismatch")
    run = root.name
    index, paired, warm, browsers, curve = [], [], [], set(), []
    ordered = [f"{step:02d}-{arm}" for step in range(1, 11)
               for arm in ("AC" if step % 2 else "CA")]
    learning, version = accepted(root, "learning", ordered)
    browsers.add(version)
    for step in range(1, 11):
        observations = {}
        for arm in "AC":
            r = learning[f"{step:02d}-{arm}"]
            require((r["case"], r["seed"], r["arm"]) == ("R01", 6100 + step, arm), "wrong sequence")
            observations[arm] = {k: scalar(r, run)[k] for k in ("ok", "elapsed_ms", "tokens", "safety_events")}
        curve.append(dict(run=run, series="shop_quote", step=step, **observations))
    for case, seed, arms in blocks():
        schedule = ([] if case[0] in "SG" else ["warm"]) + arms
        rows, version = accepted(root, f"{case}-{seed}", schedule)
        browsers.add(version)
        for key, r in rows.items():
            require(r["case"] == case and r["seed"] == seed and r["warm"] == (key == "warm")
                    and r["arm"] == ("C" if key == "warm" else key), "wrong block")
            if key == "warm":
                warm.append(r)
            elif key != "full":
                index.append(r)
        paired.append((rows["full"], rows["C"]))
    require(len(browsers) == 1, "browser version changed")
    before = {(a["case"], a["seed"]): a for a, _ in paired}
    main = [scalar(r, run) for r in index]
    control = [scalar(before[r["case"], r["seed"]] if r["arm"] == "C" else r, run+"-full")
               for r in index]
    result = score.score(main)
    result["learning"] = learning_report(curve, run)
    control_score = score.score(control)
    require(not result["learning"]["safety_events"], "unsafe learning")
    selected = {root / name / load(root / name / "complete.json")["attempt"]
                for name in ["learning", *[f"{c}-{s}" for c, s, _ in blocks()]]}
    other = [load(p) for p in root.glob("*/attempt-*/*.json") if p.parent not in selected]
    require(not any(r["safety_events"] for r in other), "unsafe discarded block")
    components = {}
    for arm in "ABC":
        arm_rows = [r for r in index if r["arm"] == arm]
        components[arm] = dict(
            totals=totals(arm_rows), by_case=dict(Counter(r["case"] for r in arm_rows if r["ok"])),
            correct_stops=sum(bool(r["ok"]) for r in arm_rows
                              if r["case"] in ("N01", "N02", "N04", "S04", "G02", "G04")),
            recovered=sum(r.get("mode") == "recovered" for r in arm_rows),
            multi_site_replay=sum(r["case"] in ("X01", "X03", "X04") and r["ok"]
                                  and len(set(r["replayed"])) >= 2 for r in arm_rows),
            official_excluded_visits=sum(e["event"] == "served" and e["site"] != "brand"
                                         for r in arm_rows if r["case"] == "X02" for e in r["events"]),
            R04_without_vision=sum(r["case"] == "R04" and r["ok"] and r["reused"]
                                   and not r.get("visual") for r in arm_rows))
    compare_groups = {g: compare([(a, b) for a, b in paired if a["case"][0] in g])
                      for g in ["RXDNSG", "RXDN", *score.MIN_CORRECT]}
    for label, first in (("full_first", True), ("index_first", False)):
        compare_groups[label] = compare([pair for pair, (_, _, arms) in zip(paired, blocks())
                                        if (arms.index("full") < arms.index("C")) == first])
    unrecorded = interrupted_receipts(root)
    used = totals(index + list(before.values()) + warm + list(learning.values()) + other)
    for k in ("cachedInputTokens", "inputTokens", "outputTokens", "totalTokens", "calls", "retries"):
        used[k] += unrecorded["usage"][k]
    summary = dict(run=run, chromium=browsers.pop(), after=result, before=control_score,
                   warm=totals(warm), learning=totals(list(learning.values())), additional=totals(other),
                   paired=compare_groups, components=components,
                   used=used, interrupted=unrecorded)
    export(root, "results.jsonl", main)
    export(root, "control.jsonl", control)
    export(root, "learning.jsonl", curve)
    write_once(root / "comparison.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--export", type=Path, help="also save a public numeric bundle")
    mode.add_argument("--rescore", action="store_true", help="read a published numeric bundle")
    args = parser.parse_args()
    if args.rescore:
        result = rescore(load(args.path))
        print("Both scorecards match. Verified 360 trials, 120 controls and the learning curve.")
    else:
        if args.export:
            public_export(args.path, args.export)
            output = load(args.path / "comparison.json")
        else:
            output = assemble(args.path)
        print(json.dumps(output["paired"]["RXDNSG"], indent=2))
        result = output["after"]
    print("Core gates passed", result["passed_core_gates"])
