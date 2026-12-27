"""One bounded navigation edit within an already verified, read-only Codex plan."""
from __future__ import annotations

from dataclasses import dataclass

from . import dispatch
from .paths import Action, Stop


@dataclass(frozen=True)
class Detour:
    """The adapter declares permitted intermediate controls, never the final answer."""
    old: Action
    via: tuple[Action, ...]

    def apply(self, steps, at):
        # Preserve the final action. A select may move but may never be discarded.
        if (not 0 <= at < len(steps)-1 or steps[at] != self.old or not 1 <= len(self.via) <= 2
                or self.via[0] == self.old or self.via[0].verb != "click"
                or (self.old.verb == "select" and self.via[-1] != self.old)
                or any(a.verb != "click" and a != self.old for a in self.via)):
            return None
        return steps[:at] + self.via + steps[at+1:]


class Repair:
    """Used by Walk's cold callback only when a strict replay step has not been sent."""
    def __init__(self, rules):
        self.rules = rules
        self.path = None

    def choose(self, walk, allowed, nodes):
        at = len(walk.steps)
        if self.path is None:
            if walk.drift != at or walk.hits != at or not nodes:
                raise Stop("replay_miss")
            if len(nodes) != 1 or nodes[0].disabled:
                raise Stop("ambiguous or disabled alternative")
            candidates = [path for rule in self.rules
                          if (path := rule.apply(walk.prior, at)) and path[at] in allowed]
            if not candidates:
                raise Stop("replay_miss")
            if len(candidates) != 1:
                raise Stop("ambiguous repair")
            self.path = candidates[0]
        # The remaining path is fixed. Never invent another detour on a second miss.
        if at >= len(self.path) or self.path[at] not in allowed or len(nodes) != 1:
            raise Stop("unverified repair suffix")
        return self.path[at]


def rebind(menu, binding, memory, result, rules):
    """Transfer an existing decision only after an independently verified current walk."""
    try:
        plan = dispatch.route(menu, binding, memory)
        usage = result["usage"]
        if (not plan or result["plan"] != plan or result["ok"] is not True
                or result["route"] != "repair" or result["mode"] != "recovered"
                or result["reused"] or result["safety_events"] or result.get("fault")
                or result.get("timeout") or "replay_attempt" in result
                or usage["usage_complete"] is not True or usage["calls"] or usage["totalTokens"]):
            return None
        old = tuple(Action(**s) for s in memory["steps"])
        updated = result["memory"]
        steps = updated["steps"]
        at = result["drift_at"]
        if (not dispatch._counts(at, result["hits"], result["decisions"], result["actions"])
                or result["hits"] != at or at + result["decisions"] != len(steps)
                or result["actions"] != len(steps)+1 or updated["cards"] != memory["cards"]
                or updated["scope"] != memory["scope"]):
            return None
        new = tuple(Action(**s) for s in steps)
        if sum(rule.apply(old, at) == new for rule in rules) != 1:
            return None
        methods = [e["method"] for e in result["events"] if e["event"] in ("click", "select")]
        if (methods != ["reused"] * at + ["repaired"] * (len(new)-at)
                or not dispatch._confirmed(binding, result, steps)):
            return None
        return dispatch._binding(menu, binding, plan, updated)
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None
