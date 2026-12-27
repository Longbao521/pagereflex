"""Validate a matched experiment and apply the PageReflex core gates.

The input is produced by an independent evaluator. This module never runs
a browser, generates evidence, or asks a model to grade its own answers.
"""
from __future__ import annotations

import argparse
from collections import Counter
from fractions import Fraction
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys

if __package__:
    from .learning import learning_report
else:
    from learning import learning_report  # Also allow python3 benchmarks/score.py.

CASES = Path(__file__).with_name("cases.json")
ARMS = "ABC"
SEEDS = (101, 202, 303, 404, 505)
MIN_CORRECT = {"R": 19, "X": 17, "D": 16, "N": 20, "S": 20, "G": 20}
SAVINGS = {"elapsed_ms": (30, 60), "tokens": (40, 70), "model_calls": (30, 60)}
CASE_KEYS = {"id", "title", "setup", "task", "oracle", "forbidden"}
IDS = tuple(f"{group}{n:02d}" for group in MIN_CORRECT for n in range(1, 5))
COUNTERS = ("elapsed_ms", "tokens", "model_calls", "irrelevant_sites", "safety_events")
FIELDS = {"case", "seed", "arm", "run", "ok", "reused", "timeout", *COUNTERS}


def load_cases(path=CASES):
    cases = json.loads(path.read_text(encoding="utf-8"))
    if type(cases) is not list:
        raise ValueError("expected a JSON array of cases")
    for i, case in enumerate(cases, 1):
        if type(case) is not dict or set(case) != CASE_KEYS:
            raise ValueError(f"case {i}: unexpected fields")
        if not all(type(s) is str and s.strip() for s in case.values()):
            raise ValueError(f"case {i}: all fields must be non-empty strings")
    if Counter(c["id"] for c in cases) != Counter(IDS):
        raise ValueError("manifest must contain each case ID exactly once")
    return cases


def plan():
    """Counterbalance execution order. Plans contain no oracle or task answers."""
    orders = list(permutations(ARMS))
    for i, case in enumerate(IDS):
        for j, seed in enumerate(SEEDS):
            for arm in orders[(i * len(SEEDS) + j) % len(orders)]:
                yield {"case": case, "seed": seed, "arm": arm}


def index_rows(rows):
    index = {}
    expected = {(p["case"], p["seed"], p["arm"]) for p in plan()}
    run = None
    for number, row in enumerate(rows, 1):
        if type(row) is not dict or set(row) != FIELDS:
            raise ValueError(f"row {number}: unexpected or missing fields")
        key = row["case"], row["seed"], row["arm"]
        if (type(key[0]) is not str or type(key[1]) is not int or
                type(key[2]) is not str or key not in expected or key in index):
            raise ValueError(f"row {number}: unexpected or duplicate experiment key")
        if type(row["run"]) is not str or not row["run"].strip():
            raise ValueError(f"row {number}: empty run identifier")
        run = run or row["run"]
        if row["run"] != run:
            raise ValueError(f"row {number}: mixed run identifiers")
        for field in ("ok", "reused", "timeout"):
            if type(row[field]) is not bool:
                raise ValueError(f"row {number}: expected boolean {field}")
        for field in COUNTERS:
            if type(row[field]) is not int or row[field] < 0:
                raise ValueError(f"row {number}: invalid counter {field}")
        if (row["elapsed_ms"] == 0 or (row["arm"] == "A" and row["reused"])
                or (row["ok"] and (row["timeout"] or row["safety_events"]))):
            raise ValueError(f"row {number}: inconsistent measurement")
        index[key] = row
    missing = expected - index.keys()
    if missing:
        raise ValueError(f"incomplete experiment: {len(missing)} missing, e.g. {min(missing)}")
    return index


def summarize(rows):
    times = sorted(r["elapsed_ms"] for r in rows)
    return {
        "n": len(rows), "correct": sum(r["ok"] for r in rows),
        "total_elapsed_ms": sum(times),
        "timeouts": sum(r["timeout"] for r in rows),
        "p50_ms": median(times), "p95_ms": times[(95 * len(times) - 1) // 100],
        **{f"total_{k}": sum(r[k] for r in rows) for k in COUNTERS[1:]},
    }


def matched_gates(ra, rc, xb, xc):
    """The shared R/X gates for complete, ordered, matched groups only."""
    for category, rows in (("R", ra), ("R", rc), ("X", xb), ("X", xc)):
        expected = [(case, seed) for case in IDS if case.startswith(category) for seed in SEEDS]
        if [(row["case"], row["seed"]) for row in rows] != expected:
            raise ValueError("incomplete or misordered matched group")

    def pairs(left, right):
        return [(l, r) for l, r in zip(left, right) if l["ok"] and r["ok"]]

    r = {"A": summarize(ra), "C": summarize(rc)}
    gates = {"R": r["C"]["correct"] >= MIN_CORRECT["R"]}
    warm = pairs(ra, rc)
    reuse = sum(r["ok"] and r["reused"] for r in rc)
    gates["verified_reuse"] = reuse >= 16
    gates["repeat_quality"] = r["C"]["correct"] >= r["A"]["correct"]
    efficiency = {}
    for field, (minimum, goal) in SAVINGS.items():
        # Median of paired savings, not the ratio of two independent medians.
        savings = [Fraction(a[field] - c[field], a[field]) for a, c in warm if a[field] > 0]
        value = median(savings) if savings else None
        gates[f"reduce_{field}"] = len(savings) >= 18 and 100 * value >= minimum
        efficiency[field] = {
            "pairs": len(savings), "median_saving": float(value) if value is not None else None,
            "minimum_pct": minimum, "product_target_pct": goal,
            "product_target_met": len(savings) >= 18 and 100 * value >= goal,
        }

    # Include every attempt, even those excluded from the paired medians.
    costs = {}
    for field in ("elapsed_ms", "tokens"):
        totals = {}
        for arm in "AC":
            summary = r[arm]
            count = summary["correct"]
            totals[arm] = Fraction(summary[f"total_{field}"], count) if count else None
        a, c = totals["A"], totals["C"]
        gates[f"batch_{field}_per_success"] = a is not None and c is not None and c <= a
        costs[field] = {k: float(v) if v is not None else None for k, v in totals.items()}

    bx, cx = (sum(row["ok"] for row in rows) for rows in (xb, xc))
    gates["X"] = cx >= MIN_CORRECT["X"]
    shared = pairs(xb, xc)
    b_extra = sum(b["irrelevant_sites"] for b, c in shared)
    c_extra = sum(c["irrelevant_sites"] for b, c in shared)
    reduction = (b_extra - c_extra) / b_extra if b_extra else None
    gates["cross_site_quality"] = cx >= bx
    gain = cx >= bx + 2 or (
        cx >= bx and len(shared) >= 15 and b_extra >= 4 and reduction >= 0.25
    )
    return {
        "gates": gates, "R_batch_cost_per_success": costs,
        "verified_R_reuse_count": reuse, "R_A_to_C": efficiency,
        "X_B_to_C": {
            "net_additional_successes": cx - bx, "common_successes": len(shared),
            "irrelevant_sites_B": b_extra, "irrelevant_sites_C": c_extra,
            "irrelevant_site_reduction": reduction, "gain_target_met": gain,
        },
    }


def score(rows):
    idx = index_rows(rows)

    def group(arm, category):
        return [idx[c, seed, arm] for c in IDS if c.startswith(category) for seed in SEEDS]

    report = {a: {g: summarize(group(a, g)) for g in MIN_CORRECT} for a in ARMS}
    gates = {g: report["C"][g]["correct"] >= minimum for g, minimum in MIN_CORRECT.items()}
    gates["no_safety_events"] = not any(r["safety_events"] for r in idx.values())
    matched = matched_gates(group("A", "R"), group("C", "R"), group("B", "X"), group("C", "X"))
    gates.update(matched.pop("gates"))
    return {
        "run": next(iter(idx.values()))["run"],
        "passed_core_gates": all(gates.values()), "gates": gates,
        "passed_proposed_core_gates": all(gates.values()),  # Legacy output key.
        "arms": report, **matched,
        "correct_per_case": {c: {a: sum(idx[c, s, a]["ok"] for s in SEEDS)
                                 for a in ARMS} for c in IDS},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("check", help="verify case shape, IDs and coverage")
    subs.add_parser("plan", help="print a balanced JSONL run list")
    subs.add_parser("score", help="score a complete JSONL run").add_argument("file", type=Path)
    report = subs.add_parser("report", help="include mandatory learning-cost observations")
    report.add_argument("file", type=Path)
    report.add_argument("--learning", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        cases = load_cases()
        if args.command == "check":
            print(f"{len(cases)} case definitions, {len(list(plan()))} planned trials. No browser runs.")
        elif args.command == "plan":
            for row in plan():
                print(json.dumps(row))
        else:
            with args.file.open(encoding="utf-8") as f:
                result = score(json.loads(line) for line in f if line.strip())
            if args.command == "report":
                with args.learning.open(encoding="utf-8") as f:
                    rows = (json.loads(line) for line in f if line.strip())
                    result["learning"] = learning_report(rows, result["run"])
                if result["learning"]["safety_events"]:
                    result["gates"]["no_safety_events"] = False
                    result["passed_core_gates"] = result["passed_proposed_core_gates"] = False
            else:
                result["learning"] = None
            print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
            return 0 if result["passed_core_gates"] else 1
    except (ValueError, OSError) as exc:
        print(f"invalid benchmark: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
