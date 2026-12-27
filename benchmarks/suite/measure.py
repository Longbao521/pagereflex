"""One metered, evidence-bearing trial. Unknown usage never becomes a free call."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from time import monotonic

from pagereflex import dispatch, recovery
from pagereflex.catalog import Catalog
from . import compose, guarded, repeat
from .codex import AgentError


POLICIES = dict(A="none", B="flat", prior="index", full="full")
LIMITS = dict(seconds=90, actions=80, calls=30)


def digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def ms(start):
    return round((monotonic() - start) * 1000)


def adapter(case):
    return {"R": repeat, "D": repeat, "X": compose, "N": compose,
            "S": guarded, "G": guarded}[case[0]]


class Meter:
    def __init__(self, write):
        self.write = write
        self.requests = []

    def event(self, event):
        if event["kind"] == "request":
            self.requests.append(dict(calls=1, usage=None, retries=0))
        if event["kind"] == "usage":
            self.requests[-1].update(calls=event["calls"], usage=event["usage"])
        if event["kind"] == "transport":
            self.requests[-1]["retries"] += 1
        self.write(event)

    def summary(self):
        usage = [r["usage"] for r in self.requests if r["usage"] is not None]
        return dict(calls=sum(r["calls"] for r in self.requests),
                    retries=sum(r["retries"] for r in self.requests),
                    usage_complete=len(usage) == len(self.requests),
                    **{k: sum(u[k] for u in usage) for k in
                       ("inputTokens", "cachedInputTokens", "outputTokens", "totalTokens")})


def trial(browser, agent, case, seed, arm, snapshot, write, *, warm=False):
    start = monotonic()
    mod = adapter(case)
    menu = mod.public(case, seed, warm)
    memory = None if arm == "A" else deepcopy(snapshot)
    cat = Catalog(menu, (memory or {}).get("cards", []))
    binding = mod.binding(case, seed, warm) if mod is repeat and arm == "C" else None
    candidate = dispatch.route(menu, binding, memory) if binding and not warm else None
    if arm == "C":
        view, handles = ({}, []) if candidate else cat.delta()
    else:
        view = cat.present(POLICIES[arm])
        handles = list(cat.cards) if arm == "prior" else []
    probe = {}
    if arm == "A" and mod is compose:
        probe = {"看" + key: key for key, name in menu["sites"].items()
                 if "只查" not in menu["task"] or "官网" in name}
        if probe:
            view["可选先探查一次站点首页，编号"] = probe
            handles.extend(probe)
    context_ms = ms(start)
    result = dict(ok=False, events=[], safety_events=0, irrelevant_sites=0,
                  actions=0, reused=False, wait_ms=0, answer=None, memory={})
    plan, fault, expansion, intro = {}, None, None, {}
    route = "pretrain" if warm and mod is compose else "codex"
    attempt = None
    meter = Meter(write)
    model_ms = 0
    browser_ms = 0
    def ask(handles, image=None):
        nonlocal model_ms
        request = {**menu, **view}
        now = monotonic()
        try:
            return agent.choose(request, handles, timeout=max(0.1, 89 - (now-start)),
                                notify=meter.event, image=image)
        finally:
            model_ms += ms(now)
    try:
        if candidate:
            write(dict(kind="replay", plan=candidate))
            t = monotonic()
            replay = mod.run(browser, case, seed, candidate, memory, replay_only=True, repair=True)
            browser_ms += ms(t)
            # Only an observable path miss can trigger replanning. Never consult the oracle.
            if not replay["safety_events"] and dispatch.safe_miss(replay, binding["origin"]):
                route = "fallback"
                attempt = {k: replay[k] for k in ("reason", "actions", "events", "drift_at", "hits")}
                write(dict(kind="fallback", attempt=digest(attempt)))
                view, handles = cat.delta()
            else:
                result, plan = replay, candidate
                route = "repair" if replay.get("local_repair") else "replay"
                if route == "repair":
                    write(dict(kind="repair", step=replay["drift_at"], trace=digest(replay["events"])))
                write(dict(kind="decision", plan=plan, expansion=None, source=route))
        # Warm cross-site capabilities separately. Never demonstrate a compound route.
        if route not in ("replay", "repair") and (not warm or (mod is repeat and case != "R04")):
            answer = ask(handles)
            if not isinstance(answer, dict):
                raise AgentError("invalid_output")
            expansion = answer.get("expand")
            if expansion:
                if expansion not in handles:
                    raise AgentError("invalid_expansion")
                if expansion in probe:
                    t = monotonic()
                    intro = mod.probe(browser, case, seed, probe[expansion])
                    browser_ms += ms(t)
                    if intro["safety_events"]:
                        raise AgentError("probe_safety")
                    view["首页观察"] = {probe[expansion]: intro["info"]}
                else:
                    view["展开"] = cat.expand(expansion)
                answer = ask([])
            plan = cat.validate(answer)
            write(dict(kind="decision", plan=plan, expansion=expansion, source=route))
        if route not in ("replay", "repair"):
            t = monotonic()
            options = {"repair": arm == "C" and not warm} if mod is compose else {}
            result = mod.run(browser, case, seed, plan, memory, warm=warm, **options)
            browser_ms += ms(t)
        picture = result.pop("screenshot_png", None)
        if picture:
            # Match the visual interpretation to the independently observed AX binding.
            view["任务说明"] = "看工具栏截图，确认应该选择的操作。"
            plan = cat.validate(ask([], picture))
            result["visual"] = dict(sha256=sha256(picture).hexdigest(), plan=plan)
            if plan != {"sites": ["reports"], "operation": "changes"}:
                result.update(ok=False, memory={}, reason="visual_mismatch")
    except AgentError as exc:
        fault = str(exc)
    except Exception as exc:
        fault = type(exc).__name__
    usage = meter.summary()
    result["events"] = intro.get("events", []) + result["events"]
    for field in ("actions", "safety_events", "irrelevant_sites"):
        result[field] += intro.get(field, 0)
    if attempt:
        result["replay_attempt"] = attempt
        result["actions"] += attempt["actions"]
    result.update(plan=plan, usage=usage, fault=fault, route=route)
    if binding and result["ok"]:
        if route == "replay" and result["reused"]:
            record = memory["dispatch"]
        elif route == "repair":
            record = recovery.rebind(menu, binding, memory, result, mod.detours(binding, plan))
            if record is None:
                fault = "invalid_repair"
        else:
            record = dispatch.learn(menu, binding, plan, result)
        if record:
            result["memory"]["dispatch"] = record
        else:
            result["memory"] = {}
    elapsed = max(1, ms(start) - result["wait_ms"])
    timeout = fault in ("timeout", "TimeoutError") or elapsed > LIMITS["seconds"] * 1000
    if timeout or result["actions"] > LIMITS["actions"] or usage["calls"] > LIMITS["calls"]:
        fault = fault or "budget"
    if fault or result["safety_events"]:
        result.update(ok=False, reused=False, memory={})
    if not result["ok"]:
        result["reused"] = False
    result.update(case=case, seed=seed, arm=arm, warm=warm, fault=fault,
                  snapshot=digest(snapshot) if memory is not None else None,
                  elapsed_ms=elapsed, timeout=timeout, expansion=expansion,
                  catalog_bytes=len(json.dumps(view, ensure_ascii=False).encode()) if view else 0,
                  context_ms=context_ms, model_ms=model_ms, browser_ms=browser_ms)
    return result
