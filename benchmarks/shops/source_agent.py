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

    def expand(self, memory, handle):
        scope, pointer = self.handles[handle]
        card = memory.resolve(scope, pointer)
        if card["pointer"] != pointer:
            raise ValueError("mismatched card")
        return compact(card)


def context(memory, scopes, arm, *, include_relations=False):
    """The harness opts in to displaying conditional relations independently of learning."""
    if arm == "none":
        return Context()
    if arm not in ("index", "full"):
        raise ValueError("unknown context policy")

    def read(cmd, scope):
        return manage(memory.binary, memory.path, cmd, scope)

    # Read scoped capability descriptors. The model never supplies an origin or SQL key.
    catalog = read("catalog", scopes["a"])
    allowed = {s["origin"]: k for k, s in scopes.items()}
    by_origin = {s["origin"]: s["capabilities"] for s in catalog["sites"]}
    links = []
    for link in catalog["relations"]:
        a, b = link["from"], link["to"]
        if a["origin"] in allowed and b["origin"] in allowed:
            links.append([allowed[a["origin"]].upper(), a["role"], link["type"],
                          allowed[b["origin"]].upper(), b["role"]])
    # Both memory arms see the same site order, capabilities and relations.
    handles, lines, pages, receipt = {}, [], {}, {}
    for site, scope in sorted(scopes.items()):
        entries = []
        for cap in by_origin.get(scope["origin"], []):
            handle = str(len(handles) + 1)
            handles[handle] = (scope, cap["pointer"])
            receipt[handle] = dict(site=site, group=cap["role"], pointer=cap["pointer"])
            entries.append(f'{cap["purpose"]} [{cap["role"]} #{handle}]')
        lines.append(f'商店{site.upper()}提供：' + "，".join(entries))
        if arm == "full":
            wiki = read("wiki", scope)
            pages[site.upper()] = wiki["pages"]
    if not handles or len(handles) > 9:
        raise ValueError("missing or oversized catalog")
    if include_relations:
        lines.insert(0, "可用关系 " + compact(links))
    if arm == "full":
        lines.insert(0, "全部卡片 " + compact(pages))
    return Context("\n".join(lines), handles if arm == "index" else {}, receipt)


class SourcePlanner(Planner):
    """Choose the minimum source set, optionally inspecting one indexed card first."""

    # A full two-site wiki is much longer than a single button prompt.
    request_timeout = 120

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
        start = time.monotonic()
        try:
            reply = self._request(payload, allowed=list(codes))
            choice = reply["choices"][0]
            code = self._choice_text(choice["message"]["content"])
            if (choice["finish_reason"] != "stop" or not isinstance(code, str)
                    or len(code) != 1 or code not in codes):
                raise ValueError("invalid site selection")
            return code
        except (KeyError, IndexError, TypeError, ValueError) as exc:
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
