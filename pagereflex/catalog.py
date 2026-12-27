"""Expose only the host's scoped capabilities. Handles never authorize a visit."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Card:
    site: str
    operation: str
    detail: str


class Catalog:
    """One task, one read-only snapshot. Caller supplies already scoped, trusted notes."""

    def __init__(self, menu, cards):
        self.cards = {}
        self.by_action = defaultdict(list)
        self.sites = set(menu["sites"])
        self.operations = set(menu["operations"])
        seen = set()
        for row in cards:
            site, op = row["site"], row["operation"]
            if site not in self.sites or op not in self.operations or (site, op) in seen:
                continue
            detail = row["detail"]
            if not isinstance(detail, str) or not 1 <= len(detail) <= 512:
                raise ValueError("invalid capability note")
            seen.add((site, op))
            key = str(len(self.cards) + 1)
            self.cards[key] = Card(site, op, detail)
            self.by_action[op].append(key)
        # Rank by visible task vocabulary only. No case IDs, answers or embeddings.
        def score(op):
            words = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]+", menu["operations"][op])
            terms = {w[i:i+2] for w in words for i in range(len(w)-1)}
            return sum(term in menu["task"] for term in terms)
        self.rank = sorted(self.by_action, key=lambda op: -score(op))

    def expand(self, handle):
        if not isinstance(handle, str) or handle not in self.cards:
            raise ValueError("unknown capability")
        card = self.cards[handle]
        return dict(site=card.site, operation=card.operation, condition=card.detail,
                    related=[self.cards[k].site for k in self.by_action[card.operation] if k != handle])

    def present(self, mode="index"):
        if mode == "none" or not self.cards:
            return {}
        if mode == "flat":
            return {"学过的单站操作": [[c.site, c.operation] for c in self.cards.values()]}
        if mode == "full":
            return {"历史能力及同操作候选站": [self.expand(k) for op in self.rank for k in self.by_action[op]]}
        if mode != "index":
            raise ValueError("unknown presentation")
        return {"候选操作与站点编号": {op: [f"{self.cards[k].site}#{k}" for k in self.by_action[op]]
                                      for op in self.rank}}

    def validate(self, plan):
        if not isinstance(plan, dict) or set(plan) != {"operation", "sites", "expand"}:
            raise ValueError("invalid route")
        sites = plan["sites"]
        if (not isinstance(sites, list) or not all(isinstance(s, str) and s in self.sites for s in sites)
                or len(set(sites)) != len(sites) or not isinstance(plan["operation"], str)
                or plan["operation"] not in self.operations or plan["expand"] != ""):
            raise ValueError("invalid route")
        return dict(operation=plan["operation"], sites=sites.copy())
