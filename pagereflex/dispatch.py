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


BINDING_VERSION = 2


def active(memory):
    """Legacy and revoked recipes are never eligible, even after replanning."""
    return (isinstance(memory, dict) and memory.get("binding_version") == BINDING_VERSION
            and memory.get("state") == "active")


def _binding(menu, binding, plan, memory):
    """Recompute all invariants from the current trusted context and path."""
    if (not active(memory) or set(plan) != {"sites", "operation"}
            or set(menu) != {"sites", "operations", "task"}):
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
    state = dict(binding_version=BINDING_VERSION, template=template, sites=menu["sites"],
                 operations=menu["operations"],
                 scope=memory["scope"], card=card, steps=steps, constraint=slots[kind])
    if binding.get("target_field") is not None:
        state["target_field"] = binding["target_field"]
    # Bind to the entire verified recipe without persisting the question, results or slot value.
    return dict(sites=[site], operation=op, binding_version=BINDING_VERSION,
                fingerprint=sha256(json.dumps(state, sort_keys=True).encode()).hexdigest())


def received(action, origin):
    """An intention is never evidence. Require the corresponding same-node event."""
    receipt = action.get("receipt")
    if not isinstance(receipt, dict):
        return False
    verb, role = action.get("event"), action.get("role")
    value = action.get("value")
    destination = receipt.get("destination")
    return ((verb, role) in (("click", "button"), ("click", "link"), ("select", "combobox"))
            and all(field in receipt and field in action and receipt[field] == action[field]
                    for field in ("event", "role", "label", "value"))
            and bool(action["label"]) and isinstance(action["label"], str)
            and isinstance(receipt.get("source"), str) and receipt["source"].startswith(origin + "/")
            and isinstance(destination, str)
            and (destination.startswith(origin + "/") if destination else role != "link")
            and (isinstance(value, str) and bool(value) and not destination
                 if verb == "select" else value is None))


def _trace(events, origin, *, complete):
    """Each navigation must originate from the last acknowledged browser event."""
    current, expected = None, origin + "/"
    for event in events:
        kind = event["event"]
        if kind in ("page", "served"):
            url = event["url"].rstrip("?")
            if expected is None or (expected and url != expected):
                return False
            # A button with no link may fetch its final result asynchronously.
            # It cannot justify arbitrary intermediate navigation or a retry.
            if expected == "" and kind != "served":
                return False
            if kind == "served" and not complete:
                return False
            if not url.startswith(origin + "/"):
                return False
            current, expected = url, None
        elif kind in ("click", "select"):
            if (expected is not None or not received(event, origin)
                    or event["receipt"]["source"].rstrip("?") != current):
                return False
            if kind == "click":
                expected = event["receipt"]["destination"].rstrip("?")
        elif kind not in ("region", "toolbar", "fresh_session", "busy"):
            return False
    return current is not None and expected is None


def _counts(*values):
    return all(type(v) is int and v >= 0 for v in values)


def safe_miss(replay, origin):
    """Replanning is allowed only for a confirmed, pre-dispatch path miss."""
    try:
        events = replay["events"]
        last = events[-1]
        prefix = [e for e in events if e["event"] in ("select", "click")]
        return (replay["reason"] == "replay_miss" and last["event"] == "action_failed"
                and last["reason"] == "replay_miss" and last["state"] == "not_sent"
                and _counts(last["step"], replay["hits"], replay["drift_at"], replay["actions"])
                and last["step"] == replay["hits"] == replay["drift_at"] == len(prefix)
                and replay["actions"] == len(prefix) + 1
                and all(e["method"] == "reused" for e in prefix)
                and not replay.get("safety_events") and not replay.get("fault")
                and not replay.get("timeout") and not replay.get("ok")
                and _trace(events[:-1], origin, complete=False))
    except (AttributeError, IndexError, KeyError, TypeError):
        return False


def confirmed_prefix(binding, replay, steps, result):
    """Every acknowledged action before drift must agree with the repaired walk."""
    try:
        if not safe_miss(replay, binding["origin"]) or replay["hits"] >= len(steps):
            return False
        prefix = [e for e in replay["events"] if e["event"] in ("click", "select")]
        actions = [e for e in result["events"] if e["event"] in ("click", "select")]
        return len(actions) == len(steps) and all(
            received(new, binding["origin"]) and old["receipt"] == new["receipt"]
            for old, new in zip(prefix, actions))
    except (AttributeError, IndexError, KeyError, TypeError):
        return False


def _confirmed(binding, result, steps):
    events = result["events"]
    if (not events or events[-1]["event"] != "observed"
            or not _trace(events[:-1], binding["origin"], complete=True)):
        return False
    actions = [e for e in events if e["event"] in ("click", "select")]
    served = [e for e in events if e["event"] == "served"]
    answer = result["answer"]
    if (len(actions) != len(steps) or len(served) != 1 or
            served[0] != dict(event="served", **answer) or events[-1] != dict(event="observed", **answer)
            or not answer["url"].startswith(binding["origin"] + "/") or not answer["facts"]):
        return False
    if events[-2] != served[0]:
        return False
    params = dict(binding.get("labels", {}))
    params["$target"] = binding["target"]
    facts = answer["facts"]
    field = binding.get("target_field")
    if field is not None and (not isinstance(field, str) or not field or facts.get(field) != binding["target"]):
        return False
    if ("replay_attempt" in result
            and not confirmed_prefix(binding, result["replay_attempt"], steps, result)):
        return False
    for action, step in zip(actions, steps):
        if (not received(action, binding["origin"])
                or (step["verb"], step["role"]) != (action["event"], action["role"])):
            return False
        label = step["name"]
        if label in binding.get("output_labels", {}):
            keys, suffix = binding["output_labels"][label]
            label = " ".join(facts[key] for key in keys) + suffix
        elif label.startswith("$"):
            label = params[label]
        if action["label"] != label or (step["verb"] == "select" and action["value"] != facts[label]):
            return False
    return True


def _metered(usage):
    if (usage["usage_complete"] is not True or not _counts(usage["calls"], usage["totalTokens"])
            or not usage["calls"] or not usage["totalTokens"]):
        return False
    # Hosts may provide just the total. When a breakdown is present it must reconcile.
    if any(k in usage for k in ("inputTokens", "outputTokens", "cachedInputTokens")):
        inputs, outputs = usage["inputTokens"], usage["outputTokens"]
        cached = usage.get("cachedInputTokens", 0)
        return (_counts(inputs, outputs, cached) and 0 < inputs and cached <= inputs
                and inputs + outputs == usage["totalTokens"])
    return True


def learn(menu, binding, plan, result):
    """Call only after a metered Codex decision and independent browser verification."""
    try:
        if (result["ok"] is not True or result["safety_events"] != 0 or result.get("fault")
                or result.get("timeout") or result["plan"] != plan or not _metered(result["usage"])
                or result["mode"] not in ("explored", "reused", "recovered")):
            return None
        memory = result["memory"]
        steps = memory["steps"]
        if (not _counts(result["hits"], result["decisions"], result["safety_events"])
                or result["hits"] + result["decisions"] != len(steps)):
            return None
        if not steps or not _confirmed(binding, result, steps):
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
