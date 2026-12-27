"""Compare label reuse, current control effects and validated history without a model."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
from itertools import product
import json
from pathlib import Path
import shutil
import tempfile

from .dream import visit
from .memory import Memory, manage
from .recall import NoInference
from .scenario import DREAM_LABELS, DREAM_TEST, DREAM_TRAIN, dream_fixture
from .server import Shops


ARMS = ("dream", "effect", "wiki")
STAGES = (*DREAM_TEST, "poison")


def _outcome(row):
    """A pre-dispatch refusal must leave both the panel and the quote service untouched."""
    clicks = row["evidence"].get("clicks")
    if (row["faults"] or not isinstance(clicks, list) or row["model_calls"]
            or not row["usage_complete"] or row["tokens"] != 0):
        return "failure"
    if row["ok"]:
        if (clicks == [DREAM_LABELS[row["stage"]][0]] and row["observed"]
                and row["quote_requests"] == 1):
            return "verified"
    elif (not clicks and not row["observed"] and row["quote_requests"] == 0
          and row["reason"] in ("no model in this demo", "inconsistent disclosure")):
        return "refusal"
    return "failure"


def _totals(rows):
    outcomes = Counter(map(_outcome, rows))
    elapsed = sum(r["elapsed_ms"] for r in rows)
    clicks = [(label, DREAM_LABELS[r["stage"]][0])
              for r in rows for label in r["evidence"].get("clicks") or []]
    verified = outcomes["verified"]
    return dict(n=len(rows), verified=verified, refusals=outcomes["refusal"],
                failures=outcomes["failure"], clicks=len(clicks),
                wrong_clicks=sum(label != picker for label, picker in clicks),
                routes=dict(Counter(r["route"] for r in rows)),
                model_calls=sum(r["model_calls"] for r in rows),
                elapsed_ms=round(elapsed, 2),
                elapsed_ms_per_success=round(elapsed / verified, 2) if verified else None)


def report(rows, seeds):
    if not seeds or len(set(seeds)) != len(seeds) or any(type(s) is not int for s in seeds):
        raise ValueError("expected distinct integer seeds")
    actual = Counter((r["seed"], r["stage"], r["arm"]) for r in rows)
    if actual != Counter(product(seeds, STAGES, ARMS)):
        raise ValueError("expected exactly one visit per seed, stage and arm")

    arms = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        stages = {s: _totals([r for r in group if r["stage"] == s]) for s in STAGES}
        arms[arm] = dict(**_totals(group), stages=stages)

    valid = all(not a["failures"] and not a["wrong_clicks"] for a in arms.values())
    # Require each mechanism to run. Equal performance is a legitimate outcome.
    n = len(seeds)
    checked = (valid and all(arms[a]["verified"] == arms[a]["n"] for a in ("effect", "wiki"))
               and all(arms[a]["stages"]["new"]["routes"] == {a: n} for a in ARMS)
               and arms["wiki"]["stages"]["poison"]["routes"] == {"wiki": n}
               and arms["dream"]["stages"]["new"]["verified"] == n
               and arms["dream"]["stages"]["known"]["verified"] == n)
    return dict(valid=valid, mechanism_verified=checked, arms=arms)


def run(pw, args, stream):
    def measure(seed, stage, memory):
        row = visit(pw, shops, args, seed, stage, memory, planner=NoInference())
        row["quote_requests"] = sum(e["event"] == "quote_requested" for e in shops.events)
        if stream:
            print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
        print(seed, stage, row["arm"], row["route"], row["reason"], row["faults"],
              row["evidence"].get("clicks"), row["elapsed_ms"], flush=True)
        return row

    training, measured, offline = [], [], []
    hosts = {"a": "127.0.0.1", "b": "localhost"}
    with tempfile.TemporaryDirectory(prefix="pr-wiki-") as folder, Shops(
            dream_fixture(args.seeds[0], "learn1"), hosts=hosts) as shops:
        scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                     capability="public-quote")
        for i, seed in enumerate(args.seeds):
            frozen = Path(folder) / f"{seed}.sqlite"
            with Memory(args.binary, frozen, "exact") as learning:
                for stage in DREAM_TRAIN:
                    row = measure(seed, stage, learning)
                    if _outcome(row) != "verified" or row["route"] != "structure":
                        raise RuntimeError("invalid training visit")
                    training.append(row)
            offline.extend(learning.offline)
            snapshot = manage(args.binary, frozen, "inspect", scope)
            if (len(learning.offline) != 1 or learning.offline[0]["status"] != "validated"
                    or snapshot["traces"] != 3 or len(snapshot["versions"]) != 3):
                raise RuntimeError("expected three independent examples and a validated rule")

            # Rotate order, always starting from the same closed database and a fresh profile.
            for j, stage in enumerate(STAGES):
                offset = (i + j) % len(ARMS)
                for arm in ARMS[offset:] + ARMS[:offset]:
                    db = Path(folder) / f"{seed}-{stage}-{arm}.sqlite"
                    shutil.copy2(frozen, db)
                    measured.append(measure(seed, stage, Memory(args.binary, db, arm)))
            if manage(args.binary, frozen, "inspect", scope) != snapshot:
                raise RuntimeError("contaminated training snapshot")
    return dict(**report(measured, args.seeds), training=_totals(training), offline=offline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver", choices=("cdp", "agent-browser"), default="cdp")
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--seeds", type=int, nargs="+", default=[101, 202, 303, 404, 505])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    args.model = "disabled"
    if not args.binary.is_file():
        parser.error("build the Rust executable first")
    if len(set(args.seeds)) != len(args.seeds) or any(not 0 <= n < 2**63 for n in args.seeds):
        parser.error("expected distinct non-negative 63-bit seeds")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw, (args.output.open("x", encoding="utf-8")
                                    if args.output else nullcontext()) as stream:
        result = run(pw, args, stream)
        print(json.dumps(result, indent=2))
        if stream:
            print(json.dumps({"summary": result}), file=stream)
    return int(not result["mechanism_verified"])


if __name__ == "__main__":
    raise SystemExit(main())
