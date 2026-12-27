"""Replay a verified single-source Codex decision for an exact read-only task shape.

The adapter supplies trusted public parameters and permissions. Neither the task
nor a page may grant permissions. The resulting plan still needs a strict Walk
and fresh evidence. Memory is a trusted host snapshot, never model input.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re
from urllib.parse import urlsplit


def _binding(menu, binding, plan, memory):
    """Recompute all invariants from the current trusted context and path."""
    if set(plan) != {"sites", "operation"} or set(menu) != {"sites", "operations", "task"}:
        return None
    site, = menu["sites"]
    op = plan["operation"]
    origin = urlsplit(binding["origin"])
    if (plan["sites"] != [site] or not re.fullmatch("[a-z][a-z0-9_]*", site)
            or not re.fullmatch("[a-z][a-z0-9_]*", op)
            or op not in menu["operations"] or sorted(menu["operations"]) != binding["allowed"]
            or binding["effect"] != "read" or binding["identity"] != "guest"
            or binding["site"] != site or not origin.hostname or origin.username is not None
            or binding["origin"] != "https://" + origin.netloc):
        return None
    scope = {k: binding[k] for k in ("workspace", "identity", "origin")}
    if not scope["workspace"] or memory["scope"] != dict(scope, capability=op):
        return None
    card, = memory["cards"]
    if (card["site"] != site or card["operation"] != op or not card["detail"]
            or set(card) != {"site", "operation", "detail"}):
        return None
    task, target = menu["task"], binding["target"]
    if task != binding["task"] or task.count(target) != 1:
        return None
    # Only the host may supply slot grammars. Reject ambiguous or unknown types.
    slots = binding["slots"]
    kind, = (key for key, pattern in slots.items() if re.fullmatch(pattern, target))
    if not re.fullmatch("[a-z][a-z0-9_]*", kind):
        return None
    if kind != "literal" and [m[0] for m in re.finditer(slots[kind], task)] != [target]:
        return None
    steps = memory["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 80:
        return None
    for step in steps:
        if (set(step) != {"verb", "role", "name"} or not isinstance(step["name"], str)
                or not 1 <= len(step["name"]) <= 64
                or (step["verb"], step["role"]) not in
                {("click", "button"), ("click", "link"), ("select", "combobox")}):
            return None
    template = task if kind == "literal" else task.replace(target, "{" + kind + "}")
    state = dict(template=template, sites=menu["sites"], operations=menu["operations"],
                 scope=memory["scope"], card=card, steps=steps, constraint=slots[kind])
    # Bind to the entire verified recipe without persisting the question, results or slot value.
    return dict(sites=[site], operation=op,
                fingerprint=sha256(json.dumps(state, sort_keys=True).encode()).hexdigest())


def learn(menu, binding, plan, result):
    """Call only after a metered Codex decision and independent browser verification."""
    try:
        usage = result["usage"]
        if (result["ok"] is not True or result["safety_events"] != 0 or result.get("fault")
                or result.get("timeout") or result["plan"] != plan or not usage["usage_complete"]
                or usage["calls"] < 1 or usage["totalTokens"] < 1
                or result["mode"] not in ("explored", "reused", "recovered")):
            return None
        memory = result["memory"]
        steps = memory["steps"]
        if result["hits"] + result["decisions"] != len(steps):
            return None
        events = result["events"]
        if events[-1]["event"] != "observed" or not any(e["event"] == "served" for e in events):
            return None
        actions = [e for e in events if e["event"] in ("click", "select")][-len(steps):]
        if len(actions) != len(steps):
            return None
        for action, step in zip(actions, steps):
            if ((step["verb"], step["role"]) != (action["event"], action["role"])
                    or not step["name"].startswith("$") and step["name"] != action["label"]):
                return None
        return _binding(menu, binding, plan, memory)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, re.error):
        return None


def route(menu, binding, memory):
    """Return a detached prior plan, or None to ask Codex without guessing."""
    try:
        record = memory["dispatch"]
        plan = dict(sites=list(record["sites"]), operation=record["operation"])
        if _binding(menu, binding, plan, memory) == record:
            return plan
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, re.error):
        pass
    return None
