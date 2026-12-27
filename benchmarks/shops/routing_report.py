"""Score minimal site selection separately from fresh evidence on the selected sites."""
from itertools import combinations, product
from math import isfinite
from statistics import median


ARMS = ("none", "full", "index")
CASES = ("reviews", "specs", "compare", "combine")
COUNTERS = ("calls", "expansions", "prompt_tokens", "completion_tokens", "context_bytes")


def _score(row):
    if not isinstance(row, dict) or type(row.get("seed")) is not int or (
            row.get("case") not in CASES or row.get("arm") not in ARMS):
        raise ValueError("invalid trial key")
    for field in ("expected", "selected"):
        sites = row.get(field)
        if (not isinstance(sites, list) or any(s not in ("a", "b") for s in sites)
                or len(set(sites)) != len(sites)):
            raise ValueError("expected a list of distinct known sites")
    expected, selected = set(row["expected"]), set(row["selected"])
    if len(expected) != (1 if row["case"] in ("reviews", "specs") else 2):
        raise ValueError("wrong number of required sources")
    if (type(row.get("verified")) is not bool or not isinstance(row.get("faults"), list)
            or any(not isinstance(f, str) or not f for f in row["faults"])):
        raise ValueError("invalid verification or faults")
    ms = row.get("elapsed_ms")
    if (type(ms) not in (float, int) or not isfinite(ms) or ms < 0
            or any(type(row.get(k)) is not int or row[k] < 0 for k in COUNTERS)):
        raise ValueError("missing or invalid usage counters")

    # A wrong answer is an outcome. Leaked context, inconsistent evidence or
    # incomplete measurements invalidate the experiment, even on a correct guess.
    valid = (not row["faults"] and row["expansions"] <= int(row["arm"] == "index")
             and row["calls"] == row["expansions"] + 1 and row["prompt_tokens"] > 0
             and (row["context_bytes"] == 0) == (row["arm"] == "none")
             and (not row["verified"] or expected <= selected))
    return dict(row, valid=valid, selected_correct=valid and expected == selected,
                correct=valid and expected == selected and row["verified"],
                overfetch=expected < selected, tokens=row["prompt_tokens"] + row["completion_tokens"])


def _totals(rows):
    n = len(rows)
    sums = {k: sum(r[k] for r in rows) for k in
            (*COUNTERS, "tokens", "elapsed_ms", "selected_correct", "correct", "overfetch")}
    correct = sums["correct"]
    costs = {k + "_per_success": round(sums[k] / correct, 2) if correct else None
             for k in ("elapsed_ms", "tokens", "calls", "context_bytes")}
    sums["elapsed_ms"] = round(sums["elapsed_ms"], 2)
    return dict(**sums, **costs, n=n, invalid=sum(not r["valid"] for r in rows),
                selection_rate=sums["selected_correct"] / n, success_rate=correct / n,
                expansion_rate=sums["expansions"] / n)


def _compare(pairs):
    valid = [(a, b) for a, b in pairs if a["valid"] and b["valid"]]
    both = [(a, b) for a, b in valid if a["correct"] and b["correct"]]
    off = sum(a["correct"] for a, _ in valid)
    on = sum(b["correct"] for _, b in valid)
    savings = {}
    for k in ("elapsed_ms", "prompt_tokens", "tokens", "calls", "context_bytes"):
        changes = [100 * (a[k] - b[k]) / a[k] for a, b in both if a[k] > 0]
        savings[k] = dict(n=len(changes), median_pct=round(median(changes), 2) if changes else None)
    return dict(n=len(pairs), valid=len(valid), invalid=len(pairs) - len(valid),
                both=len(both), off_only=off - len(both), on_only=on - len(both),
                neither=len(valid) - off - on + len(both), success_delta=on - off,
                paired_savings=savings)


def report(rows, seeds):
    """In X_vs_Y, X is on and Y is the baseline. Positive savings favour X."""
    seeds = list(seeds)
    if (not seeds or any(type(s) is not int or not 0 <= s < 2**63 for s in seeds)
            or len(set(seeds)) != len(seeds)):
        raise ValueError("expected distinct non-negative 63-bit seeds")
    trials = {}
    truth = {}
    for row in rows:
        r = _score(row)
        seed, case, arm = key = (r["seed"], r["case"], r["arm"])
        if key in trials:
            raise ValueError("duplicate trial")
        if truth.setdefault((seed, case), set(r["expected"])) != set(r["expected"]):
            raise ValueError("required sources changed between arms")
        trials[key] = r
    if trials.keys() != set(product(seeds, CASES, ARMS)):
        raise ValueError("expected one trial per seed, case and arm")
    if any(truth[s, "reviews"] == truth[s, "specs"] for s in seeds):
        raise ValueError("single-source tasks must use different sites")

    arms = {}
    for arm in ARMS:
        cases = {c: _totals([trials[s, c, arm] for s in seeds]) for c in CASES}
        arms[arm] = dict(**_totals([r for r in trials.values() if r["arm"] == arm]), cases=cases)
    comparisons = {f"{on}_vs_{off}": _compare([(trials[s, c, off], trials[s, c, on])
                                                for s, c in product(seeds, CASES)])
                   for off, on in combinations(ARMS, 2)}
    return dict(valid=all(r["valid"] for r in trials.values()), arms=arms, comparisons=comparisons)
