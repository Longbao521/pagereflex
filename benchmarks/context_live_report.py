"""Validate and report metered evidence probes. No model or network access."""
from collections import defaultdict
import json
from statistics import median
import sys

VARIANTS = ("rawDynamic", "rawStable", "default48k", "full", "dynamic", "noPreview", "noMask", "noCheckpoint", "noRecovery")
TASKS = ("current", "past", "tail")


def usd(row):
    # Standard GPT-6.2 Sol, short context, USD per million tokens, 30m cache writes.
    cached, written = row["cachedInputTokens"], row["cacheWriteInputTokens"]
    normal = row["inputTokens"] - cached - written
    if row["model"] != "gpt-6.2-sol" or not 0 <= normal <= row["inputTokens"] <= 272000:
        raise ValueError("unpriced measurement")
    return (2 * normal + 0.10 * cached + 2.50 * written + 10 * row["outputTokens"]) / 1e6


def report(records):
    groups = defaultdict(list)
    for r in records:
        if r["task"] not in TASKS or r["variant"] not in VARIANTS:
            raise ValueError("unexpected group")
        if r["inputTokens"] + r["outputTokens"] != r["totalTokens"] or min(
                r[k] for k in ("ttft", "setup", "cachedInputTokens", "cacheWriteInputTokens",
                               "inputTokens", "outputTokens")) < 0:
            raise ValueError("bad usage")
        groups[r["variant"], r["task"]].append(r)
    lines = ["| 策略 | 请求 | 读缓存请求 | 缓存占比 | 输入 | 输出 | TTFT 中位 ms | 成功 | 估算 USD |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    sensitivity = ["| 策略 | 新线程请求 | 新线程缓存读取 | 延续线程缓存读取 | 新线程按冷启动估算 USD |",
                   "|---|---:|---:|---:|---:|"]
    for variant in VARIANTS:
        rows, passed = [], 0
        for task in TASKS:
            batch = groups[variant, task]
            expected = [(1, 0), (2, 0), (9, 0)]
            if any(r["recover"] and (r["attempt"] != 0 or r["i"] != 9 or r["correct"])
                   for r in batch):
                raise ValueError("invalid history request")
            if len(batch) >= 3 and batch[2]["recover"]:
                expected.append((9, 1))
            if [(r["i"], r["attempt"]) for r in batch] != expected or not batch[0]["reset"]:
                raise ValueError(f"missing or duplicate request {variant}/{task}")
            passed += all(r["correct"] for r in batch if not r["recover"])
            rows += batch
        inputs = sum(r["inputTokens"] for r in rows)
        outputs = sum(r["outputTokens"] for r in rows)
        hits = sum(r["cachedInputTokens"] > 0 for r in rows)
        ratio = sum(r["cachedInputTokens"] for r in rows) / inputs
        latency = median(r["ttft"] for r in rows)
        lines.append(f"| {variant} | {len(rows)} | {hits} | {ratio:.1%} | {inputs} | {outputs} | "
                     f"{latency:g} | {passed}/{len(TASKS)} | {sum(map(usd, rows)):.4f} |")
        cold = [r for r in rows if r["reset"]]
        initial = sum(r["cachedInputTokens"] for r in cold)
        later = sum(r["cachedInputTokens"] for r in rows if not r["reset"])
        estimate = sum(usd(dict(r, cachedInputTokens=0)) if r["reset"] else usd(r) for r in rows)
        sensitivity.append(f"| {variant} | {len(cold)} | {initial} | {later} | {estimate:.4f} |")
    return "\n".join(lines + ["", "### 敏感性分析", "",
        "把新建线程命中的缓存按普通输入计价，其余用量和回答保持不变。最后一列是反事实估算，供检查公共缓存对排序的影响。", ""] + sensitivity)


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf8") as source:
        print(report(json.loads(line) for line in source))
