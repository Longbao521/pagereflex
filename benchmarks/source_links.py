"""Secondary paired diagnostic: measure the effect of showing the relationship list.

Run after the primary three-arm protocol. Only the model-visible line with the
relationship triples changes. Computing the graph is charged to both arms.
"""
import json
import os
from pathlib import Path
import tempfile
from time import monotonic

from .shops.memory import Memory
from .shops.planner import model_defaults
from .shops.portals import Portals
from .shops.routing import CASES, GOALS, fetch, required, train
from .shops.routing_report import _compare, _score, _totals
from .shops.source_agent import SourcePlanner, context


def measure(shops, browser, memory, scopes, case, linked):
    planner = SourcePlanner(*model_defaults())
    start = monotonic()
    ctx = context(memory, scopes, "index", include_relations=linked)
    selected = planner.plan(GOALS[case], ctx, memory)
    verified, faults = fetch(browser, shops, selected, case)
    elapsed = round((monotonic() - start) * 1000, 2)
    return _score(dict(seed=shops.seed, case=case, arm="index", linked=linked,
                       expected=required(shops.seed, case), selected=selected, verified=verified,
                       calls=planner.calls, expansions=int(planner.expanded is not None),
                       elapsed_ms=elapsed, context_bytes=planner.context_bytes, faults=faults,
                       prompt_tokens=planner.prompt_tokens, completion_tokens=planner.completion_tokens))


def run(browser, root):
    binary = Path("target/release/pagereflex")
    pairs = []
    for i, seed in enumerate((2001, 2002)):
        with Portals(seed) as shops:
            db = root / f"{seed}.sqlite"
            scopes, learning = train(browser, shops, binary, db)
            print(json.dumps({"learning": learning, "seed": seed}), flush=True)
            frozen = db.read_bytes()
            for j, case in enumerate(CASES):
                pair = {}
                first = bool((i + j) % 2)
                for linked in (first, not first):
                    copy = root / "visit.sqlite"
                    copy.write_bytes(frozen)
                    pair[linked] = measure(shops, browser, Memory(binary, copy), scopes, case, linked)
                    print(json.dumps(pair[linked]), flush=True)
                pairs.append((pair[False], pair[True]))
            if db.read_bytes() != frozen:
                raise RuntimeError("contaminated snapshot")
    return dict(without_links=_totals([a for a, _ in pairs]), with_links=_totals([b for _, b in pairs]),
                comparison=_compare(pairs))


def main():
    from playwright.sync_api import sync_playwright
    try:
        SourcePlanner(*model_defaults())
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    with sync_playwright() as pw, tempfile.TemporaryDirectory(prefix="pr-links-") as folder:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PAGEREFLEX_CHROMIUM"),
                                     args=["--disable-gpu"])
        try:
            result = run(browser, Path(folder))
        finally:
            browser.close()
    print(json.dumps(result))
    return int(result["comparison"]["valid"] != 8)


if __name__ == "__main__":
    raise SystemExit(main())
