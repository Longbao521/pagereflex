"""Paired online comparisons for the four-arm shop diagnostic."""
from collections import Counter
from itertools import product
from statistics import median

from .observe import expected_trace
from .scenario import DREAM_LABELS


ARMS = ("off", "exact", "dream", "lexical")
STAGES = ("known", "new", "collision", "unrelated")


def _metered(row):
    return row["usage_complete"] and row["tokens"] is not None


def witnessed(row):
    """Recheck the independent action evidence instead of trusting the reported outcome."""
    evidence = row.get("evidence") or {}
    picker = DREAM_LABELS[row["stage"]][0]
    if type(row.get("quote_requests")) is not int:
        return False
    if row["ok"]:
        return (row["reason"] == "verified" and bool(row["observed"])
                and row["quote_requests"] == 1 and evidence.get("clicks") == [picker]
                and evidence.get("trace") == expected_trace(picker, "标准版"))
    return (not row["observed"] and row["quote_requests"] == 0
            and evidence.get("clicks") == [] and evidence.get("trace") == [])


def _valid(row):
    return not row["faults"] and _metered(row) and witnessed(row)


def _totals(rows):
    correct = sum(r["ok"] and witnessed(r) for r in rows)
    elapsed = sum(r["elapsed_ms"] for r in rows)
    tokens = sum(r["tokens"] for r in rows) if all(map(_metered, rows)) else None
    return dict(n=len(rows), correct=correct, model_calls=sum(r["model_calls"] for r in rows),
                elapsed_ms=round(elapsed, 2), tokens=tokens,
                elapsed_ms_per_success=round(elapsed / correct, 2) if correct else None,
                tokens_per_success=round(tokens / correct, 2) if correct and tokens is not None else None,
                routes=dict(Counter(r["route"] for r in rows)))


def _compare(pairs):
    counts = dict(n=len(pairs), valid=0, invalid=0, both=0, off_only=0, on_only=0, neither=0)
    common = []
    for off, on in pairs:
        if not (_valid(off) and _valid(on)):
            counts["invalid"] += 1
            continue
        counts["valid"] += 1
        if off["ok"] and on["ok"]:
            counts["both"] += 1
            common.append((off, on))
        elif off["ok"]:
            counts["off_only"] += 1
        elif on["ok"]:
            counts["on_only"] += 1
        else:
            counts["neither"] += 1

    savings = {}
    for metric in ("elapsed_ms", "tokens", "model_calls"):
        values = [100 * (a[metric] - b[metric]) / a[metric] for a, b in common if a[metric] > 0]
        savings[metric] = dict(n=len(values), median_pct=round(median(values), 2) if values else None)
    return dict(**counts, paired_savings=savings)


def report(rows: list[dict], seeds: list[int]) -> dict:
    """Require the planned matrix. In X_vs_Y, X is on and Y is the baseline (off)."""
    if not seeds or any(type(s) is not int for s in seeds) or len(set(seeds)) != len(seeds):
        raise ValueError("expected distinct integer seeds for at least one trial")
    planned = set(product(seeds, STAGES, ARMS))
    index = {}
    for row in rows:
        key = row["seed"], row["stage"], row["arm"]
        if type(row["seed"]) is not int or key not in planned:
            raise ValueError(f"unexpected trial {key}")
        if key in index:
            raise ValueError(f"duplicate trial {key}")
        index[key] = row
    missing = planned - index.keys()
    if missing:
        raise ValueError(f"missing trials {sorted(missing)}")

    arms = {}
    for arm in ARMS:
        group = [index[seed, stage, arm] for seed, stage in product(seeds, STAGES)]
        stages = {stage: _totals([index[seed, stage, arm] for seed in seeds]) for stage in STAGES}
        arms[arm] = dict(**_totals(group), stages=stages)

    comparisons = {}
    for on, off in (("exact", "off"), ("dream", "exact"), ("dream", "lexical")):
        comparison = {}
        for name, stages in (("all", STAGES), ("new", ("new",))):
            pairs = [(index[seed, stage, off], index[seed, stage, on])
                     for seed, stage in product(seeds, stages)]
            comparison[name] = _compare(pairs)
        comparisons[f"{on}_vs_{off}"] = comparison
    return dict(valid=all(map(_valid, index.values())), arms=arms, comparisons=comparisons)
