"""Cost of repeated, paired tasks. Values are observational, never savings gates."""
from collections import defaultdict

METRICS = ("elapsed_ms", "tokens")


def _savings(a, c):
    return (a - c) / a if a else None


def _curve(steps, metric):
    # A genuine break-even point requires comparable successful work so far.
    base = candidate = 0
    comparable = True
    first_recovery = None
    curve = []
    for i, row in enumerate(steps):
        baseline, current = row["A"], row["C"]
        base += baseline[metric]
        candidate += current[metric]
        comparable = comparable and baseline["ok"] and current["ok"]
        if comparable and candidate <= base and first_recovery is None:
            first_recovery = i
        curve.append({"step": i + 1, "A": base, "C": candidate,
                      "saving": _savings(base, candidate) if comparable else None})
    return {
        "first_overhead": -curve[0]["saving"] if curve[0]["saving"] is not None else None,
        "first_break_even_after_reuses": first_recovery,
        "saving_after_10": curve[9]["saving"] if len(curve) >= 10 else None,
        "cumulative": curve,
    }


def learning_report(rows, run):
    """Require matched, continuous A/C series. Do not discard unsuccessful steps."""
    series = defaultdict(dict)
    safety = 0
    for n, row in enumerate(rows, 1):
        if type(row) is not dict or set(row) != {"run", "series", "step", "A", "C"}:
            raise ValueError(f"learning row {n}: unexpected fields")
        name, step = row["series"], row["step"]
        if row["run"] != run or type(name) is not str or not name.strip():
            raise ValueError(f"learning row {n}: invalid run or series")
        if type(step) is not int or step < 1 or step in series[name]:
            raise ValueError(f"learning row {n}: duplicate or invalid step")
        for arm in "AC":
            obs = row[arm]
            if type(obs) is not dict or set(obs) != {"ok", *METRICS, "safety_events"}:
                raise ValueError(f"learning row {n}: unexpected {arm} fields")
            if any(type(obs[m]) is not int or obs[m] < 0 for m in (*METRICS, "safety_events")):
                raise ValueError(f"learning row {n}: invalid {arm} counter")
            if type(obs["ok"]) is not bool or not obs["elapsed_ms"] or (obs["ok"] and obs["safety_events"]):
                raise ValueError(f"learning row {n}: inconsistent {arm} outcome")
            safety += obs["safety_events"]
        series[name][step] = row
    if not series:
        raise ValueError("no learning observations")
    result = {}
    for name, indexed in sorted(series.items()):
        if len(indexed) < 2 or max(indexed) != len(indexed):
            raise ValueError(f"{name}: need consecutive steps starting at 1 and at least one repeat")
        steps = [indexed[i] for i in sorted(indexed)]
        result[name] = {
            "n": len(steps),
            "correct": {arm: sum(row[arm]["ok"] for row in steps) for arm in "AC"},
            **{m: _curve(steps, m) for m in METRICS},
        }
    return {"safety_events": safety, "series": result}
