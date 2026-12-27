"""Verify a targeted old/new run and apply only its covered acceptance gates."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from . import score
from .learning import learning_report
from .suite.codex import MODEL
from .suite.measure import LIMITS, digest
from .suite.run import focused_blocks, load, write_once
from .suite_report import accepted, compare, counters, interrupted_receipts, require, scalar, totals


def schedule():
    for case, seed, arms in focused_blocks():
        keys = ["warm", *arms] + (["recheck"] if case.startswith("D") else [])
        yield f"{case}-{seed}", [
            (key, case, score.SEEDS[1] if key == "recheck" else seed,
             "C" if key in ("warm", "recheck") else key)
            for key in keys]
    yield "learning", [(f"{i:02d}-{arm}", "R01", 6100+i, arm)
                       for i in range(1, 11) for arm in ("AC" if i % 2 else "CA")]


def assemble(root):
    manifest = load(root / "manifest.json")
    require(not (root / "SAFETY_STOP").exists(), "blocked by safety stop")
    for name, expected in manifest["files"].items():
        require(digest(Path(name).read_text()) == expected, f"source changed: {name}")
    require(manifest["schedule"] == [list(b) for b in focused_blocks()]
            and manifest["sequence"] == list(range(6101, 6111))
            and manifest["model"] == MODEL and manifest["limits"] == LIMITS, "plan mismatch")
    selected, browsers, trials = set(), set(), []
    for name, expected in schedule():
        rows, version = accepted(root, name, [spec[0] for spec in expected])
        selected.add(root / name / load(root / name / "complete.json")["attempt"])
        browsers.add(version)
        for key, row in rows.items():
            require(row["warm"] == (key == "warm"), "wrong phase")
            trials.append(dict(counters(row), key=key, route=row["route"],
                               repaired=row.get("repair", {}).get("attempted", False),
                               recovered=row.get("mode") == "recovered", visual=bool(row.get("visual")),
                               sources=len(set(row.get("replayed", [])))))
    require(len(browsers) == 1, "browser version changed")
    other = [load(p) for p in root.glob("*/attempt-*/*.json") if p.parent not in selected]
    require(not any(r["safety_events"] for r in other), "unsafe discarded block")
    config = {k: manifest[k] for k in ("model", "reasoning", "codex", "python", "playwright", "workers")}
    return dict(run=root.name, chromium=browsers.pop(), config=config, fingerprint=digest(manifest),
                trials=trials, additional=totals(other), interrupted=interrupted_receipts(root))


def check_trials(trials):
    expected = [spec for _, group in schedule() for spec in group]
    require([(r["key"], r["case"], r["seed"], r["arm"]) for r in trials] == expected,
            "incomplete or misordered observations")
    learned = False
    for row in trials:
        u = row["usage"]
        require(all(type(row[k]) is bool for k in ("ok", "timeout", "reused", "expansion",
                                                    "repaired", "recovered", "visual")), "invalid flag")
        numeric = [row[k] for k in ("elapsed_ms", "wait_ms", "catalog_bytes", "model_ms", "browser_ms",
                                    "context_ms", "actions", "irrelevant_sites", "sources", "safety_events")]
        numeric.extend(v for k, v in u.items() if k != "usage_complete")
        require(all(type(v) is int and v >= 0 for v in numeric), "invalid counter")
        require(u["usage_complete"] is True and u["totalTokens"] == u["inputTokens"] + u["outputTokens"]
                and 0 <= u["cachedInputTokens"] <= u["inputTokens"], "invalid usage")
        require(not row["safety_events"] and row["elapsed_ms"] > 0, "unsafe or invalid trial")
        require(not row["ok"] or (not row["timeout"] and row["elapsed_ms"] <= LIMITS["seconds"]*1000
                and row["actions"] <= LIMITS["actions"] and u["calls"] <= LIMITS["calls"]), "over budget")
        if row["key"] in ("warm", "01-A"):
            learned = False
        if row["route"] in ("replay", "repair", "fallback"):
            require(learned and row["arm"] == "C" and row["case"][0] in "RD", "unlearned route")
        if row["route"] in ("replay", "repair"):
            require(not u["calls"] and not u["totalTokens"] and not row["model_ms"]
                    and (not row["ok"] or (row["reused"], row["recovered"]) ==
                         (row["route"] == "replay", row["route"] == "repair")), "invalid replay")
        elif row["ok"] and (row["key"] != "warm" or row["case"][0] in "RD"):
            require(u["calls"] > 0 and u["inputTokens"] > 0, "missing model charge")
        if row["arm"] == "C" and (row["ok"] or row["key"] == "C"):
            learned = row["ok"]


def report(bundle):
    run, trials = bundle["run"], bundle["trials"]
    check_trials(trials)

    def rows(group, arm):
        return [r for r in trials if r["case"][0] in group and r["key"] == arm]

    def gates(arm):
        def observations(group, a):
            return [scalar(r, run) for r in rows(group, a)]
        return score.matched_gates(observations("R", "A"), observations("R", arm),
                                   observations("X", "B"), observations("X", arm))

    paired = {g: compare(list(zip(rows(g, "prior"), rows(g, "C"))))
              for g in ["R", "X", "D", "N", "RX", "RXDN"]}
    references = {group: totals(rows(group, arm)) for group, arm in [("R", "A"), ("X", "B")]}
    series = {r["key"]: r for r in trials if "-" in r["key"]}
    curve, pairs = [], []
    for i in range(1, 11):
        pair = [series[f"{i:02d}-{a}"] for a in "AC"]
        pairs.append(pair)
        step = {r["arm"]: {k: scalar(r, run)[k] for k in ("ok", "elapsed_ms", "tokens", "safety_events")}
                for r in pair}
        curve.append(dict(step, series="shop_quote", step=i, run=run))
    checks = rows("D", "recheck")
    by_case = {case: {arm: sum(r["ok"] for r in trials if r["case"] == case and r["key"] == arm)
                      for arm in arms} for case, _, arms in focused_blocks()}
    components = dict(
        nonvisual=sum(r["case"] == "R04" and r["ok"] and r["reused"] and not r["visual"]
                      for r in rows("R", "C")),
        multi_site=sum(r["case"] != "X02" and r["ok"] and r["sources"] >= 2 for r in rows("X", "C")),
        excluded_visits=sum(r["irrelevant_sites"] for r in rows("X", "C") if r["case"] == "X02"),
        repairs=[[r["case"], r["seed"], r["ok"]] for r in rows("XN", "C") if r["repaired"]],
        recovered=[r["case"] for r in rows("D", "C") if r["recovered"]],
        rechecked=[r["case"] for r in checks if r["ok"] and r["route"] == "replay"],
        routes={g: dict(Counter(r["route"] for r in rows(g, "C"))) for g in "RXDN"})
    return dict(run=run, before=gates("prior"), after=gates("C"), paired=paired,
                references=references, correct_per_case=by_case, components=components,
                warm=totals(rows("RXDN", "warm")), recheck=totals(checks),
                learning=learning_report(curve, run), sequence=compare(pairs),
                accepted=totals(trials), additional=bundle["additional"], interrupted=bundle["interrupted"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="raw run directory or published counters")
    parser.add_argument("--export", type=Path, help="save numeric observations for offline scoring")
    args = parser.parse_args()
    bundle = assemble(args.path) if args.path.is_dir() else load(args.path)
    result = report(bundle)
    if args.path.is_dir():
        write_once(args.path / "comparison.json", result)
    if args.export:
        with args.export.open("x", encoding="utf-8") as out:
            print(json.dumps(bundle, ensure_ascii=False, allow_nan=False).replace('}, {"case":', '},\n{"case":'),
                  file=out)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
