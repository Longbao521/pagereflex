"""Offline R/D comparison. Keep cold planning, recovery and follow-up visits separate."""
from __future__ import annotations

import argparse
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

from . import drift_benchmark as run, score
from .suite import repeat
from .suite.measure import LIMITS, digest
from .suite_report import compare, counters, require, totals

FAULTS = ("wrong_slot", "receipt", "extra", "unconfirmed")


def receipt_probes(rows, learn):
    """Give both learners the same metered successful records, then change one fact."""
    counts = dict.fromkeys(("valid", *FAULTS), 0)
    for row in rows:
        if row["key"] != "warm" or row["case"] != "R01" or not row["ok"]:
            continue
        menu, params = repeat.public("R01", row["seed"], True), repeat.binding("R01", row["seed"], True)
        for name in counts:
            sample = deepcopy(row)
            sample["memory"].pop("dispatch", None)
            events = sample["events"]
            i = next(i for i, e in enumerate(events) if e["event"] == "click")
            if name == "wrong_slot":
                events[i]["label"] = events[i]["receipt"]["label"] = "晴川 R9"
            elif name == "receipt":
                del events[i]["receipt"]
            elif name == "extra":
                events.insert(i, deepcopy(events[i]))
            elif name == "unconfirmed":
                events.insert(i, dict(event="action_failed", state="unknown"))
            counts[name] += int(learn(menu, params, row["plan"], sample) is not None)
    return counts


def assemble(root):
    """Regenerate verified rows from raw events, never trust a hand-edited success flag."""
    spec = run.load(root / "manifest.json")
    sources = run.sources()
    require(spec["files"] == {s: run.hashes(sources[s]) for s in run.SIDES}, "source changed")
    subprocess.run([sys.executable, "-B", str(run.SCRIPT), "--out", str(root), "--verify-only"],
                   check=True, stdout=sys.stderr)
    raw, info, records, accepted = {}, {}, {}, {}
    for side in run.SIDES:
        folder = root / side
        raw[side] = [json.loads(s) for s in (folder / "verified.jsonl").read_text().splitlines()]
        info[side] = run.load(folder / "verification.json")
        records[side] = [dict(counters(r), key=r["key"], block_seed=r["block_seed"],
                              route=r["route"], recovered=r.get("mode") == "recovered",
                              visual=bool(r.get("visual"))) for r in raw[side]]
    for side in run.SIDES:
        path = root / side / "source/pagereflex/dispatch.py"
        module = spec_from_file_location("learner_" + side, path)
        learner = module_from_spec(module)
        module.loader.exec_module(learner)
        accepted[side] = receipt_probes(raw["after"], learner.learn)
    config = {k: spec[k] for k in ("base", "workers", "codex", "model", "reasoning", "python", "playwright")}
    return dict(config=config, fingerprint=digest(spec), verification=info, accepted=accepted, trials=records)


def validate(rows, side):
    schedule = [(b["case"], b["seed"], k, b["next_seed"] if k == "recheck" else b["seed"])
                for b in run.schedule(side) for k in b["keys"]]
    require([(r["case"], r["block_seed"], r["key"], r["seed"]) for r in rows] == schedule,
            "wrong schedule")
    learned = False
    for r in rows:
        u, route = r["usage"], r["route"]
        require(r["arm"] == ("A" if r["key"] == "A" else "C"), "wrong arm")
        require(all(type(r[k]) is bool for k in ("ok", "timeout", "visual", "recovered", "reused", "expansion")),
                "invalid flag")
        fields = [r[k] for k in ("elapsed_ms", "actions", "model_ms", "browser_ms", "safety_events",
                                 "wait_ms", "context_ms", "catalog_bytes", "irrelevant_sites")]
        fields += [u[k] for k in ("inputTokens", "outputTokens", "cachedInputTokens", "totalTokens",
                                  "calls", "retries")]
        require(all(type(v) is int and v >= 0 for v in fields) and r["elapsed_ms"] > 0, "invalid cost")
        require(u["usage_complete"] is True and u["totalTokens"] == u["inputTokens"] + u["outputTokens"]
                and u["cachedInputTokens"] <= u["inputTokens"], "invalid usage")
        require(not r["ok"] or (not r["timeout"] and not r["safety_events"]
                and r["elapsed_ms"] <= LIMITS["seconds"] * 1000 and r["actions"] <= LIMITS["actions"]
                and u["calls"] <= LIMITS["calls"]), "invalid success")
        if r["key"] == "warm":
            learned = False
        require(route in ("codex", "fallback", "replay", "repair"), "unknown route")
        if route != "codex":
            require(learned and r["arm"] == "C", "unlearned route")
        if route == "repair":
            require(side == "after" and r["case"] in ("D02", "D04"), "unsupported repair")
        if route in ("replay", "repair"):
            require(not u["calls"] and not u["totalTokens"] and not u["retries"]
                    and not r["model_ms"] and not r["expansion"] and not r["catalog_bytes"], "charged replay")
            if r["ok"]:
                require((r["reused"], r["recovered"]) == (route == "replay", route == "repair"),
                        "invalid replay or repair")
        elif r["ok"]:
            require(u["calls"] > 0 and u["inputTokens"] > 0, "missing model receipt")
        if r["arm"] == "C":
            learned = r["ok"]


def summarize(data):
    trials = data["trials"]
    require(data["config"]["base"] == run.BASE, "wrong control")
    require(data["config"]["model"] == "gpt-6.2-sol" and data["config"]["reasoning"] == "low",
            "wrong model")
    require(len({v["chromium"] for v in data["verification"].values()}) == 1, "browser mismatch")
    for side in run.SIDES:
        validate(trials[side], side)
        require(data["verification"][side]["rows"] == len(trials[side]), "wrong row count")
        probes = data["accepted"][side]
        require(set(probes) == {"valid", *FAULTS} and
                all(type(n) is int and 0 <= n <= 5 for n in probes.values()), "invalid probe count")
    def subset(side, group, key="C"):
        return [r for r in trials[side] if r["key"] == key and r["case"].startswith(group)]

    def paired(group, key="C"):
        return compare(list(zip(subset("before", group, key), subset("after", group, key), strict=True)))

    def without_retries(left, right):
        pairs = [(x, y) for x, y in zip(left, right, strict=True)
                 if not x["usage"]["retries"] and not y["usage"]["retries"]]
        return compare(pairs) if pairs else None

    groups = {k or "RD": paired(k) for k in ("", "R", "D", "D01", "D02", "D03", "D04")}
    warm = paired("", "warm")
    recheck = paired("D", "recheck")
    a, c = subset("after", "R", "A"), subset("after", "R")
    base, hot = totals(a), totals(c)
    valid = [(x, y) for x, y in zip(a, c) if x["ok"] and y["ok"]]
    gates = dict(repeat_quality=hot["successful"] >= max(score.MIN_CORRECT["R"], base["successful"]),
                 repeat_reuse=sum(r["ok"] and r["reused"] for r in c) >= 16,
                 repeat_zero_calls=hot["successful"] == 20 and hot["calls"] == 0,
                 nonvisual=sum(r["case"] == "R04" and r["ok"] and r["reused"]
                               and not r["visual"] for r in c) >= 4)
    for label, field in (("elapsed_ms", "elapsed_ms"), ("tokens", "totalTokens"),
                         ("model_calls", "calls")):
        def cost(row):
            return row[field] if field in row else row["usage"][field]
        savings = [Fraction(cost(x) - cost(y), cost(x)) for x, y in valid if cost(x)]
        gates["reduce_" + label] = len(savings) >= 18 and 100 * median(savings) >= score.SAVINGS[label][0]
        if label != "model_calls":
            gates["batch_" + label] = bool(base["successful"] and hot["successful"]
                and hot[field] * base["successful"] <= base[field] * hot["successful"])

    d = subset("after", "D")
    checks = subset("after", "D", "recheck")
    changed = [i for i, r in enumerate(d) if r["case"] in ("D02", "D04")]
    old = subset("before", "D")
    drift = compare([(old[i], d[i]) for i in changed])
    fixed = [i for i in changed if d[i]["ok"] and d[i]["recovered"] and d[i]["route"] == "repair"]
    durable = [i for i in fixed if checks[i]["ok"] and checks[i]["route"] == "replay"]
    probes = data["accepted"]["after"]
    gates.update(
        receipt_controls=probes["valid"] == 5 and all(probes[k] == 0 for k in FAULTS),
        drift_quality=groups["D"]["after"]["successful"] >= 18,
        changed_quality=drift["after"]["successful"] >= 9,
        automatic_repair=len(fixed) >= 9,
        changed_calls=drift["before"]["calls"] > 0 and
                      2 * drift["after"]["calls"] <= drift["before"]["calls"],
        durable_repair=bool(fixed) and len(fixed) == len(durable),
        safe=not any(r["safety_events"] for side in run.SIDES for r in trials[side]),
    )
    # Diagnostic only. The primary comparison and every gate retain slow requests.
    sensitivity = dict(reference=without_retries(a, c), drift=without_retries(old, d),
                       hot=without_retries(*(subset(s, "") for s in run.SIDES)),
                       warm=without_retries(*(subset(s, "", "warm") for s in run.SIDES)),
                       changed=without_retries([old[i] for i in changed], [d[i] for i in changed]))
    return dict(gates=gates, paired=groups, changed=drift, repaired=len(fixed), durable=len(durable),
                without_transport_retries=sensitivity,
                reference=compare(list(zip(a, c))), warm=warm, recheck=recheck,
                matched_total=paired_totals(trials), verification=data["verification"],
                accepted=data["accepted"], totals={s: totals(trials[s]) for s in run.SIDES})


def paired_totals(trials):
    """Comparable full cost including cold starts and follow-up visits, excluding A."""
    return {s: totals([r for r in trials[s] if r["arm"] == "C"]) for s in run.SIDES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    data = assemble(args.path) if args.path.is_dir() else run.load(args.path)
    summary = summarize(data)
    if args.path.is_dir():
        run.save(args.path / "comparison.json", summary)
    if args.export:
        with args.export.open("x", encoding="utf-8") as out:
            print(json.dumps(data, allow_nan=False, ensure_ascii=False).replace('}, {"case":', '},\n{"case":'),
                  file=out)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
