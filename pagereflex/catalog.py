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
        self._scores = {op: score(op) for op in self.operations} if self.cards else {}
        self.rank = sorted(self.by_action, key=lambda op: -self._scores[op])

    def delta(self) -> tuple[dict, list[str]]:
        """Offer scoped site bindings only when the public task distinguishes one operation.

        Score the whole menu, including unexplored operations. An unrelated learned
        alternative must not win by default. Keep every verified participant in
        the chosen operation: different sources may cover different requirements.
        This projection never changes the menu used by validate().
        """
        if len(self.sites) < 2 or not self._scores:
            return {}, []
        best = max(self._scores.values())
        winners = [op for op, score in self._scores.items() if score == best]
        if not best or len(winners) != 1 or winners[0] not in self.by_action:
            return {}, []
        operation = winners[0]
        handles = self.by_action[operation].copy()
        bindings = [f"{self.cards[h].site}#{h}" for h in handles]
        return {"候选操作与站点编号": {operation: bindings}}, handles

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
