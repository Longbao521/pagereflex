"""Metered site-selection policy. No access to fixtures, seeds or expected sources."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import time

from .memory import manage
from .planner import Planner


def compact(data):
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


@dataclass
class Context:
    """Short numeric handles are local to one turn. The host owns real pointers."""
    body: str = ""
    handles: dict = field(default_factory=dict)
    receipt: dict = field(default_factory=dict)
    relations: dict = field(default_factory=dict)

    def expand(self, memory, handle):
        if handle not in self.handles:
            raise ValueError("unknown card handle")
        scope, pointer = self.handles[handle]
        card = memory.resolve(scope, pointer)
        if card["pointer"] != pointer or (handle in self.receipt
                                          and card.get("role") != self.receipt[handle]["group"]):
            raise ValueError("mismatched card")
        if handle in self.relations:
            card = dict(card, relations=self.relations[handle])
        return compact(card)


def context(memory, scopes, arm, *, include_relations=None):
    """By default an index reveals links on demand. Explicit booleans preserve the ablation."""
    if arm == "none":
        return Context()
    if arm not in ("index", "full"):
        raise ValueError("unknown context policy")

    def read(cmd, scope):
        return manage(memory.binary, memory.path, cmd, scope)

    # Read scoped capability descriptors. The model never supplies an origin or SQL key.
    if set(scopes) != {"a", "b"} or any(
            s != dict(scopes["a"], origin=s["origin"]) for s in scopes.values()):
        raise ValueError("expected one workspace, identity and capability")
    allowed = {s["origin"]: k for k, s in scopes.items()}
    if len(allowed) != len(scopes):
        raise ValueError("expected distinct origins")
    catalog = read("catalog", scopes["a"])
    by_origin = {s["origin"]: s["capabilities"] for s in catalog["sites"]}
    handles, lines, pages, receipt, by_role = {}, [], {}, {}, {}
    for site, scope in sorted(scopes.items()):
        entries = []
        for cap in by_origin.get(scope["origin"], []):
            handle = str(len(handles) + 1)
            handles[handle] = (scope.copy(), cap["pointer"])
            by_role[scope["origin"], cap["role"]] = handle
            receipt[handle] = dict(site=site, group=cap["role"], pointer=cap["pointer"])
            entries.append(f'{cap["purpose"]} [{cap["role"]} #{handle}]')
        lines.append(f'商店{site.upper()}提供：' + "，".join(entries))
        if arm == "full":
            wiki = read("wiki", scope)
            pages[site.upper()] = wiki["pages"]
    if not handles or len(handles) > 9:
        raise ValueError("missing or oversized catalog")
    links, related = [], {}
    for link in catalog["relations"]:
        left, right = link["from"], link["to"]
        a = by_role.get((left["origin"], left["role"]))
        b = by_role.get((right["origin"], right["role"]))
        if not a or not b:
            continue
        item = [receipt[a]["site"].upper(), left["role"], link["type"],
                receipt[b]["site"].upper(), right["role"]]
        links.append(item)
        if arm == "index" and include_relations is None:
            for handle in {a, b}:
                related.setdefault(handle, []).append(item)
    if include_relations or (arm == "full" and include_relations is None):
        lines.insert(0, "可用关系 " + compact(links))
    if arm == "full":
        lines.insert(0, "全部卡片 " + compact(pages))
    return Context("\n".join(lines), handles if arm == "index" else {}, receipt, related)


class SourcePlanner(Planner):
    """Choose the minimum source set, optionally inspecting one indexed card first."""

    # A full two-site wiki is much longer than a single button prompt.
    request_timeout = 120

    def __init__(self, endpoint, model, *, notify=None):
        super().__init__(endpoint, model)
        self.notify = notify

    def _decision(self, goal, body, handles):
        instruction = ("根据需求匹配商店。只输出一个选项字母。"
                       "A 只查商店A，B 只查商店B，C 必须查两家，D 信息不足。"
                       "单店能满足时优先选该店。")
        codes = "ABCD" + "".join(handles)
        if handles:
            instruction += "也可先输出一个卡片编号查看详情，最多一次。"
        self.context_bytes += len(body.encode("utf-8"))
        payload = dict(model=self.model, temperature=0, max_tokens=4, stream=False,
                       grammar="root ::= [" + codes + "]",
                       messages=[dict(role="system", content=instruction),
                                 dict(role="user", content=f"可选商店 A 和 B\n{body}\n需求：{goal}\n代码：")])
        self.calls += 1
        prompt, completion = self.prompt_tokens, self.completion_tokens
        if self.notify:
            self.notify("request", call=self.calls)
        start = time.monotonic()
        try:
            reply = self._request(payload, allowed=list(codes))
            if self.notify:
                self.notify("receipt", call=self.calls, prompt_tokens=self.prompt_tokens - prompt,
                            completion_tokens=self.completion_tokens - completion)
            choice = reply["choices"][0]
            code = self._choice_text(choice["message"]["content"])
            if (choice["finish_reason"] != "stop" or not isinstance(code, str)
                    or len(code) != 1 or code not in codes):
                raise ValueError("invalid site selection")
            return code
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            # A bad selection after a metered response still consumed those tokens.
            if self.prompt_tokens == prompt:
                self.usage_complete = False
            raise ValueError("unmetered or invalid decision") from exc
        finally:
            self.elapsed_ms += (time.monotonic() - start) * 1000

    def plan(self, goal, ctx, memory):
        self.context_bytes = 0
        self.expanded = None
        code = self._decision(goal, ctx.body, ctx.handles)
        if code in ctx.handles:
            card = ctx.expand(memory, code)
            self.expanded = code
            code = self._decision(goal, ctx.body + f"\n卡片 #{code} " + card, {})
        return {"A": ["a"], "B": ["b"], "C": ["a", "b"], "D": []}[code]
