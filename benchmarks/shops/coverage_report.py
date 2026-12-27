"""Independent grader for the four-arm source coverage diagnostic."""
from itertools import product
from math import isfinite
from statistics import median

from .portals import TEST, expected


ARMS = ("none", "direct", "structured", "oracle")
CASES = ("reviews", "specs", "compare", "combine", "single_quote", "reviews_compare")
COUNTERS = ("calls", "prompt_tokens", "completion_tokens")


def _sites(value):
    if (not isinstance(value, list) or any(s not in ("a", "b") for s in value)
            or len(set(value)) != len(value)):
        raise ValueError("expected distinct known sites")
    return frozenset(value)


def _minimum(seed, case):
    # Recheck supplied answer keys against the evaluator, independently of the planner.
    if case in ("reviews", "specs", "single_quote"):
        role = "quote" if case == "single_quote" else case
        return {frozenset([s]) for s in ("a", "b") if role in expected(seed, s, TEST)}
    return {frozenset(("a", "b"))}


def _score(row):
    if (not isinstance(row, dict) or type(row.get("seed")) is not int
            or row.get("case") not in CASES or row.get("arm") not in ARMS):
        raise ValueError("invalid trial key")
    selected = _sites(row.get("selected"))
    options = row.get("expected")
    minimum = _minimum(row["seed"], row["case"])
    if (not isinstance(options, list) or len(options) != len(minimum)
            or {_sites(v) for v in options} != minimum):
        raise ValueError("incorrect minimum source sets")
    arm = row["arm"]
    intent_type = bool if arm in ("structured", "oracle") else type(None)
    if (type(row.get("verified")) is not bool or not isinstance(row.get("faults"), list)
            or any(not isinstance(f, str) or not f for f in row["faults"])
            or "intent_correct" not in row or type(row["intent_correct"]) is not intent_type):
        raise ValueError("invalid verification, intent or faults")
    ms = row.get("elapsed_ms")
    if (type(ms) not in (int, float) or not isfinite(ms) or ms < 0
            or any(type(row.get(k)) is not int or row[k] < 0 for k in COUNTERS)):
        raise ValueError("invalid or missing usage")
    if arm == "oracle":
        metered = all(row[k] == 0 for k in COUNTERS) and row["intent_correct"]
    else:
        metered = (row["calls"] in ((1, 2) if arm == "direct" else (1,))
                   and min(row["prompt_tokens"], row["completion_tokens"]) > 0)
    covered = any(s <= selected for s in minimum)
    valid = metered and not row["faults"] and (not row["verified"] or covered)
    exact = valid and selected in minimum
    return dict(row, valid=valid, selected_correct=exact, correct=exact and row["verified"],
                overfetch=covered and selected not in minimum,
                tokens=row["prompt_tokens"] + row["completion_tokens"])


def _totals(rows):
    correct = sum(r["correct"] for r in rows)
    invalid = sum(not r["valid"] for r in rows)
    totals = {k: sum(r[k] for r in rows)
              for k in (*COUNTERS, "tokens", "elapsed_ms", "selected_correct", "overfetch")}
    costs = {k + "_per_success": round(totals[k] / correct, 2) if correct and not invalid else None
             for k in ("calls", "prompt_tokens", "tokens", "elapsed_ms")}
    totals["elapsed_ms"] = round(totals["elapsed_ms"], 2)
    intent = [r["intent_correct"] for r in rows if r["intent_correct"] is not None]
    return dict(n=len(rows), correct=correct, invalid=invalid, success_rate=correct / len(rows),
                intent_correct=sum(intent) if intent else None, **totals, **costs)


def _compare(pairs):
    valid = [(a, b) for a, b in pairs if a["valid"] and b["valid"]]
    both = [(a, b) for a, b in valid if a["correct"] and b["correct"]]
    off = sum(a["correct"] for a, _ in valid)
    on = sum(b["correct"] for _, b in valid)
    savings = {}
    for k in ("prompt_tokens", "elapsed_ms"):
        changes = [100 * (a[k] - b[k]) / a[k] for a, b in both if a[k] > 0]
        savings[k] = dict(n=len(changes), median_pct=round(median(changes), 2) if changes else None)
    return dict(n=len(pairs), valid=len(valid), invalid=len(pairs) - len(valid), both=len(both),
                off_only=off - len(both), on_only=on - len(both), neither=len(valid) - off - on + len(both),
                success_delta=on - off, paired_savings=savings)


def report(rows, seeds):
    """Positive savings favour structured selection over the named baseline."""
    seeds = list(seeds)
    if (not seeds or any(type(s) is not int or not 0 <= s < 2**63 for s in seeds)
            or len(set(seeds)) != len(seeds)):
        raise ValueError("expected distinct non-negative 63-bit seeds")
    trials = {}
    for row in rows:
        r = _score(row)
        key = (r["seed"], r["case"], r["arm"])
        if key in trials:
            raise ValueError("duplicate trial")
        trials[key] = r
    if trials.keys() != set(product(seeds, CASES, ARMS)):
        raise ValueError("expected exactly one trial per seed, case and arm")

    arms = {}
    for arm in ARMS:
        cases = {c: _totals([trials[s, c, arm] for s in seeds]) for c in CASES}
        arms[arm] = dict(**_totals([trials[s, c, arm] for s, c in product(seeds, CASES)]), cases=cases)
    comparisons = {"structured_vs_" + base: _compare([
        (trials[s, c, base], trials[s, c, "structured"]) for s, c in product(seeds, CASES)
    ]) for base in ("direct", "none")}
    return dict(valid=all(r["valid"] for r in trials.values()), arms=arms, comparisons=comparisons)
