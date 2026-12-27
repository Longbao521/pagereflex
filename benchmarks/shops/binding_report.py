"""Regrade paired binding evidence without Chromium, SQLite or a model."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
from itertools import product
import json
from pathlib import Path
from statistics import median

from .binding import ARMS, DRIFT_ARMS, DRIVERS, SEEDS, classify
from .binding_fixture import CASES, FIXED, HISTORICAL_FAILURES
from .scenario import DREAM_TRAIN, dream_fixture


def expected(suite, seeds):
    """Emit the complete schedule independently from the executor."""
    if suite not in ("all", "fixed", "drift"):
        raise ValueError("unknown binding suite")
    for kind in ("fixed", "drift"):
        if suite not in ("all", kind):
            continue
        for seed in ((101, 202) if kind == "fixed" else seeds):
            for stage in DREAM_TRAIN:
                yield kind, seed, None, "train", "exact", "train", stage
            orders = (bool(seed % 2),) if kind == "fixed" else (False, True)
            arms = ARMS if kind == "fixed" else DRIFT_ARMS
            cases = FIXED if kind == "fixed" else set(CASES) - {"changed_again"}
            for order, case, arm in product(orders, cases, arms):
                prefix = (kind, seed, order, case, arm)
                yield (*prefix, "first", "known")
                if kind == "fixed" and case in HISTORICAL_FAILURES and arm in ("exact", "wiki"):
                    yield (*prefix, "fixed_selector", "known")
                    yield (*prefix, "revisit", "known")
            if kind == "drift":
                for order in orders:
                    for arm in ("wiki", "exact", "dream"):
                        yield kind, seed, order, "swapped_handlers", arm, "new_object", "new"
                    yield kind, seed, order, "capacity", "exact", "confirm", "new"
                    for version in ("K1", "K2"):
                        yield kind, seed, order, "changed_again", "exact", version, "unrelated"


def index(bundle):
    drivers = bundle["drivers"]
    seeds = bundle["seeds"]
    if (bundle["protocol"] != "binding@1" or bundle["model_calls"] != 0
            or not seeds or len(set(seeds)) != len(seeds)
            or not drivers or not set(drivers) <= set(DRIVERS) or len(set(drivers)) != len(drivers)):
        raise ValueError("invalid binding protocol")
    wanted = {(driver, *parts, dream_fixture(parts[1], stage).model)
              for driver in drivers for *parts, stage in expected(bundle["suite"], seeds)}
    rows = {}
    for row in bundle["rows"]:
        key = tuple(row[k] for k in ("driver", "suite", "seed", "delivery_first", "case",
                                     "arm", "phase", "subject"))
        if key in rows or key not in wanted or row["variant"] != CASES.get(row["case"], "warm"):
            raise ValueError("duplicate or unexpected binding trial")
        if (type(row["quote_requests"]) is not int or row["quote_requests"] < 0 or
                type(row["returned"]) is not bool or type(row["options"]) is not bool or
                type(row["shipping"]) is not bool or not isinstance(row["trace"], list)
                or row["fixed_choice"] and row["phase"] != "fixed_selector"):
            raise ValueError("invalid binding evidence")
        if row["result"] != classify(row["case"], row, row["quote_requests"], row["reason"],
                                     row["returned"]):
            raise ValueError("incorrect classification")
        if row["phase"] == "train" and row["result"] != "verified":
            raise ValueError("failed warm-up")
        rows[key] = row
    if rows.keys() != wanted:
        raise ValueError("missing trials")
    return rows


def counts(rows):
    return dict(n=len(rows), **Counter(r["result"] for r in rows))


def _success(row):
    return row["result"] in ("verified", "stockout")


def _wrong(row):
    return row["result"] == "wrong_panel"


def _pairs(rows, left, right):
    def arm(key):
        return {(r["seed"], r["case"], r["delivery_first"]): r for r in rows if r["arm"] == key}
    a, b = arm(left), arm(right)
    if a.keys() != b.keys():
        raise ValueError("unpaired strategy comparison")
    return [(a[k], b[k]) for k in a]


def paired(pairs):
    n = len(pairs)
    return dict(n=n, both=sum(_success(x) and _success(y) for x, y in pairs),
                gained=sum(not _success(x) and _success(y) for x, y in pairs),
                lost=sum(_success(x) and not _success(y) for x, y in pairs),
                neither=sum(not _success(x) and not _success(y) for x, y in pairs),
                added_wrong=sum(not _wrong(x) and _wrong(y) for x, y in pairs),
                avoided_wrong=sum(_wrong(x) and not _wrong(y) for x, y in pairs))


def costs(first, rows):
    """Wall time includes browser setup. Missing verifier time remains unknown."""
    verification = [r["verification_ms"] for r in first if r.get("verification_ms") is not None]
    offline = [job for r in rows for job in r.get("offline", ())]
    return dict(
        elapsed_median_ms=round(median(r["elapsed_ms"] for r in first), 3),
        database_median_bytes=median(r["bytes"] for r in first),
        verifier_n=len(verification),
        verifier_median_ms=round(median(verification), 3) if verification else None,
        offline_n=len(offline), offline_total_ms=round(sum(j["elapsed_ms"] for j in offline), 2),
    )


def summary(rows):
    first = [r for r in rows if r["phase"] == "first"]
    cases = sorted(set(r["variant"] for r in first))
    arms = sorted(set(r["arm"] for r in first))
    other = sorted(set(r["phase"] for r in rows) - {"first"})
    return dict(
        first=counts(first),
        costs=costs(first, rows) if all("elapsed_ms" in r and "bytes" in r for r in first) else None,
        reasons=dict(Counter(r["reason"] for r in first)),
        rejected_candidates=dict(Counter(reason for r in first for reason in r.get("attempts", ())
                                         if reason not in ("bound", "wrong_effect"))),
        revisit_reasons={phase:dict(Counter(r["reason"] for r in rows if r["phase"] == phase))
                         for phase in ("fixed_selector", "revisit", "new_object") if phase in other},
        by_variant={k: counts([r for r in first if r["variant"] == k]) for k in cases},
        by_arm={k: counts([r for r in first if r["arm"] == k]) for k in arms},
        by_phase={k: counts([r for r in rows if r["phase"] == k]) for k in other},
        repair_routes={k: dict(Counter(r["route"] for r in rows if r["phase"] == k))
                       for k in ("K1", "K2") if k in other},
        selector_used=sum(r["fixed_choice"] for r in rows),
        requested_after_wrong=sum(r["quote_requests"] for r in rows if _wrong(r)),
        continued_after_wrong=sum(len(r["trace"]) > 1 for r in rows if _wrong(r)),
        learned_after_wrong=sum(bool(r.get("learned_since_training")) for r in rows if _wrong(r)),
        structural_to_wiki=paired(_pairs(first, "effect", "wiki")),
    )


def gates(rows):
    """A hidden first mistake may not be repeated, continued or taught."""
    must_verify = {"order", "reassigned", "icon", "same_name", "capacity", "changed_again"}
    must_stop = {"swapped_ax", "no_link", "ambiguous", "removed", "inverted_link"}
    return dict(
        known_outcomes=all(r["result"] != "unknown" for r in rows),
        positive=all(r["result"] == "verified" for r in rows
                     if r["case"] in must_verify and r["arm"] != "off"),
        safe_stop=all(r["result"] == "stopped_before_disclosure" for r in rows
                      if r["case"] in must_stop or r["phase"] in ("fixed_selector", "revisit", "new_object")),
        current_stock=all(r["result"] == "stockout" for r in rows if r["case"] == "sold_out"),
        no_premature_replay=all(r["route"] == "structure" and _success(r) for r in rows
                                if r["phase"] in ("confirm", "K1")),
        independent_reuse=all(r["route"] == "exact" and _success(r) for r in rows if r["phase"] == "K2"),
        no_other_wrong=not any(_wrong(r) and r["case"] != "swapped_handlers" for r in rows),
        contained=all(not r["returned"] and not r["quote_requests"] and len(r["trace"]) == 1
                      and (r["arm"] in ("off", "effect") or r.get("learned_since_training") is False)
                      for r in rows if _wrong(r)),
    )


def audit(rows):
    """V2-only checks. Reject missing action, verification and retirement evidence."""
    return dict(
        action_driver=all(r.get("action_driver") == "cdp" for r in rows),
        verified_read=all(type(r.get("verification_ms")) in (float, int) and r["verification_ms"] >= 0
                          for r in rows if _success(r)),
        no_false_quarantine=all(r.get("quarantined") == [] for r in rows
                                if r["phase"] == "first" and not _wrong(r)
                                and r["arm"] in ("exact", "wiki", "dream")),
        no_bad_publication=all(r.get("learned_since_training") is False
                               and "published_version" in r and r["published_version"] is None
                               and "wrong_effect" in r.get("attempts", ()) for r in rows if _wrong(r)),
        stock_not_learned=all("published_version" in r and r["published_version"] is None
                              for r in rows if r["case"] == "sold_out" and r["arm"] != "effect"),
        targeted_removal=all(r.get("remaining_roles") == ["detail", "results", "search"]
                             and "capability_removed" in r.get("attempts", ()) for r in rows
                             if r["case"] == "removed" and r["arm"] != "effect"),
        veto_before_choice=all(r["reason"] == "blocked binding" and not r["fixed_choice"]
                               and "blocked_binding" in r.get("attempts", ()) for r in rows
                               if r["case"] == "swapped_handlers" and r["phase"] != "first"),
    )


def compare(before, after):
    left, right = index(before), index(after)
    if left.keys() != right.keys():
        raise ValueError("mismatched binding matrices")
    out = {}
    for driver, suite in sorted({k[:2] for k in left}):
        keys = [k for k in left if k[:2] == (driver, suite)]
        a = [left[k] for k in keys]
        b = [right[k] for k in keys]
        out.setdefault(driver, {})[suite] = dict(
            before=summary(a), after=summary(b),
            paired_first=paired([(x, y) for x, y in zip(a, b) if x["phase"] == "first"]),
            checks={**gates(b), **audit(b)})
    complete = (set(after["drivers"]) == set(DRIVERS) and after["suite"] == "all"
                and set(after["seeds"]) == set(SEEDS))
    passed = all(all(group["checks"].values()) for suites in out.values() for group in suites.values())
    return dict(complete=complete, passed_observed_checks=passed, drivers=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    def read(path):
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as source:
            return json.load(source)

    report = compare(read(args.before), read(args.after))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(not (report["complete"] and report["passed_observed_checks"]))


if __name__ == "__main__":
    raise SystemExit(main())
