"""No-model R/D browser comparison, run with PYTHONPATH pointing to the tested checkout.

    PYTHONPATH=/path/to/checkout python tests/suite_probe.py /tmp/suite-results.json

Provide the same PAGEREFLEX_CHROMIUM executable in both runs. Each service gets
its canonical operation, so this checks live execution and replay, not planning.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from runpy import run_path

from playwright.sync_api import sync_playwright

from benchmarks.score import SEEDS
from benchmarks.suite import repeat


def exercise(browser, case, seed, next_seed):
    service = repeat._SERVICES[case]
    plan = dict(sites=[service.site], operation=service.operation)

    def visit(memory, *, warm=False, strict=False, at=seed):
        result = repeat.run(browser, case, at, plan, memory, warm=warm, replay_only=strict)
        result.pop("screenshot_png", None)
        return result

    warm = visit({}, warm=True)
    fresh = visit(None)
    strict = visit(warm["memory"], strict=True)
    recovery = visit(warm["memory"])
    recheck = visit(recovery["memory"], strict=True, at=next_seed)
    return dict(case=case, seed=seed, next_seed=next_seed, warm=warm, fresh=fresh,
                strict=strict, recovery=recovery, recheck=recheck)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    # Frozen probe exercises exploration, learned and strict replay modes identically.
    probe = run_path(str(Path(__file__).resolve().parents[1] / "docs" / "results"
                         / "binding-probe-2026-12-27" / "reorder.py"))["probe"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["PAGEREFLEX_CHROMIUM"])
        result = dict(browser=browser.version, records=[], reorder=[])
        try:
            for case in repeat._SERVICES:
                for i, seed in enumerate(SEEDS):
                    row = exercise(browser, case, seed, SEEDS[(i + 1) % len(SEEDS)])
                    result["records"].append(row)
            for mode in ("cold", "learned", "replay_only"):
                for changed in (False, True):
                    page = browser.new_page()
                    result["reorder"].append(probe(page, mode, changed))
                    page.close()
        finally:
            browser.close()
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, separators=(",", ":"))
    for family in ("R", "D"):
        rows = [r for r in result["records"] if r["case"][0] == family]
        print(family, len(rows))
        for phase in ("warm", "fresh", "strict", "recovery", "recheck"):
            trials = [r[phase] for r in rows]
            print(phase, "correct", sum(t["ok"] for t in trials),
                  "reused", sum(t["reused"] for t in trials),
                  "recovered", sum(t.get("mode") == "recovered" for t in trials),
                  "miss", sum(t.get("reason") == "replay_miss" for t in trials),
                  "safety", sum(t["safety_events"] for t in trials))
    print("reordered", [r["actual"] for r in result["reorder"] if r["reorder"]])


if __name__ == "__main__":
    main()
