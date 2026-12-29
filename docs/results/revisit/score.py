"""Recompute the recorded six-site trial, offline, using Python 3.10+."""

import csv
import json
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent
ARMS = ("bu", "ab", "pr", "direct")


def load():
    # Each site's four entries in the frozen answer key are in visit order.
    gold = json.loads((ROOT / "gold.json").read_text(encoding="utf-8"))
    if len(gold) != 6 or any(len(items) != 4 for items in gold.values()):
        raise ValueError("Expected six sites with four lookups each")
    remaining = {(site, visit, arm): arg for site, items in gold.items()
                 for visit, arg in enumerate(items, 1) for arm in ARMS}
    with (ROOT / "trials.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    for row in rows:
        for key in ("visit", "calls", "retries", "input_tokens", "cached_input_tokens",
                    "output_tokens", "elapsed_ms"):
            row[key] = int(row[key])
            if row[key] < 0:
                raise ValueError(f"Negative {key}")
        site, visit, arm = task = row["site"], row["visit"], row["arm"]
        if remaining.pop(task, None) != row["arg"]:
            raise ValueError(f"Duplicate, unknown or out-of-order task: {task}")
        ref = gold[site][row["arg"]]
        row["correct"] = (row["index_http"] == row["detail_http"] == "200"
                          and row["url"] == ref["url"] and row["answer"] == ref["answer"])
        row["tokens"] = row["input_tokens"] + row["output_tokens"]
        allowed = {"none"} if arm in ("bu", "ab") else ({"learn"} if visit == 1 else {"reuse", "replan"})
        reuse = row["mode"] == "reuse"
        if (row["mode"] not in allowed or row["cached_input_tokens"] > row["input_tokens"]
                or row["calls"] != int(not reuse) or (row["tokens"] == 0) != reuse
                or (reuse and row["retries"])):
            raise ValueError(f"Inconsistent usage: {task}")
    if remaining:
        raise ValueError(f"Missing {len(remaining)} trials")
    return rows


def main():
    rows = load()
    print("phase   arm     correct  calls  retries  tokens  cached  tok/task   mean_s  median_s")
    for phase, visits in [("first", (1,)), ("repeat", (2, 3, 4)), ("all", (1, 2, 3, 4))]:
        for arm in ARMS:
            items = [r for r in rows if r["visit"] in visits and r["arm"] == arm]
            count = len(items)
            seconds = [r["elapsed_ms"] / 1000 for r in items]
            correct, calls, retries, tokens, cached = (
                sum(r[key] for r in items)
                for key in ("correct", "calls", "retries", "tokens", "cached_input_tokens")
            )
            print(f"{phase:7} {arm:7} {correct:3}/{count:<3} {calls:6} {retries:8}"
                  f" {tokens:7} {cached:7} {tokens/count:9,.0f} {mean(seconds):8.2f} {median(seconds):9.2f}")
    print("Replanned:", [(r["arm"], r["site"], r["arg"]) for r in rows if r["mode"] == "replan"])
    if not all(r["correct"] for r in rows):
        raise SystemExit("Recorded results differ from the published answer key")


if __name__ == "__main__":
    main()
