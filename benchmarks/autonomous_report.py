"""Rescore autonomous navigation from the public action transcript."""
from collections import defaultdict
from itertools import product
import json
from statistics import median
import sys

from .context_live_report import usd

POLICIES = ("dynamic", "stable", "defaults")
CASES = ("match", "missing", "tail")


def verify(row):
    calls = row["calls"]
    if not 1 <= len(calls) <= 7 or not calls[0]["reset"]:
        raise ValueError("invalid decision sequence")
    seed, kind = row["seed"], row["kind"]
    path = ("/s", "/p")[seed]
    target = path if kind == "missing" else path + ("/256", "/512")[seed]
    expected = {"match": ("price 813", "price 897"), "tail": ("price 859", "price 943"),
                "missing": ("missing", "missing")}[kind][seed]
    visible, pages = False, {}
    for step, c in enumerate(calls, start=2):
        if min(c[k] for k in ("inputTokens", "outputTokens", "cachedInputTokens",
                              "cacheWriteInputTokens", "ttft", "setup")) < 0 or (
                c["inputTokens"] + c["outputTokens"] != c["totalTokens"]):
            raise ValueError("bad measurement")
        usd(c)
        if "path" not in c:
            if step != len(calls) + 1:
                raise ValueError("action after terminal")
            continue
        action = c["action"]
        if action.startswith("history "):
            _, ref, offset = action.split()
            if row["variant"] != "defaults" or pages.get(int(ref)) != c["path"]:
                raise ValueError("invalid history")
            if c["path"] == target and int(offset) == 0:
                visible = True
        else:
            pages[step] = c["path"]
            if c["path"] == target and (kind != "tail" or row["variant"] != "defaults"):
                visible = True
    passed = (visible and calls[0]["action"] == "open B" and calls[0].get("path") == "/"
              and path in pages.values() and target in pages.values() and calls[-1]["action"] == expected)
    if passed != (row["failure"] is None) or visible != row["seen"]:
        raise ValueError("score disagrees with trace")
    return passed


def report(rows):
    groups = defaultdict(list)
    remaining = set(product(range(2), CASES, POLICIES))
    for r in rows:
        key = r["seed"], r["kind"], r["variant"]
        if key not in remaining:
            raise ValueError("unexpected or duplicate trial")
        remaining.remove(key)
        verify(r)
        groups[r["variant"]].append(r)
    if remaining:
        raise ValueError("incomplete matrix")
    out = ["| 策略 | 成功 | 请求 | 输入 | 输出 | 缓存读取 | 读取占比 | TTFT 中位 ms | 任务中位 s | 总 USD | USD/成功 |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    detail = ["| 策略 | 新线程数 | 新线程缓存 Token | 恢复调用 | 冷启动 USD/成功 |",
              "|---|---:|---:|---:|---:|"]
    for name in POLICIES:
        group = groups[name]
        passed = sum(r["failure"] is None for r in group)
        calls = [c for r in group for c in r["calls"]]
        tokens = sum(c["inputTokens"] for c in calls)
        output = sum(c["outputTokens"] for c in calls)
        reads = sum(c["cachedInputTokens"] for c in calls)
        cost = sum(map(usd, calls))
        per = f"{cost / passed:.5f}" if passed else "—"
        out.append(f"| {name} | {passed}/{len(group)} | {len(calls)} | {tokens} | {output} | "
                   f"{reads} | {reads/tokens:.1%} | {median(c['ttft'] for c in calls):g} | "
                   f"{median(r['elapsed'] for r in group)/1000:.2f} | {cost:.5f} | {per} |")
        fresh = [c for c in calls if c["reset"]]
        initial = sum(c["cachedInputTokens"] for c in fresh)
        recoveries = sum(c["action"].startswith("history ") for c in calls)
        adjusted = sum(usd(dict(c, cachedInputTokens=0)) if c["reset"] else usd(c) for c in calls)
        cold = f"{adjusted / passed:.5f}" if passed else "—"
        detail.append(f"| {name} | {len(fresh)} | {initial} | {recoveries} | {cold} |")
    return "\n".join(out + ["", "假设每次新线程首次输入均按未命中计价，其他用量保持不变。此表是敏感性分析。", ""] + detail)


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf8") as f:
        print(report(map(json.loads, f)))
