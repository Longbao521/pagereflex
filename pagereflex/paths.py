"""Scoped, immutable action recipes. No browser IDs or page data in a recipe."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable


class Stop(RuntimeError):
    """There is no safe unique action or verified outcome."""


@dataclass(frozen=True)
class Scope:
    workspace: str
    identity: str
    origin: str
    capability: str


@dataclass(frozen=True)
class Action:
    verb: str
    role: str
    name: str  # public, allowlisted control label or a parameter such as "$model"


@dataclass(frozen=True)
class Node:
    role: str
    name: str
    ref: int
    disabled: bool = False


Recipe = tuple[Action, ...]
Snapshot = dict[Scope, Recipe]


def resolve(nodes: Iterable[Node], action: Action, params: dict[str, str]) -> Node | None:
    name = params[action.name] if action.name.startswith("$") else action.name
    hits = [n for n in nodes if (n.role, n.name) == (action.role, name)]
    if len(hits) > 1:
        raise Stop("ambiguous control")
    if hits and hits[0].disabled:
        raise Stop("disabled control")
    return hits[0] if hits else None


class Walk:
    """A short interaction. The host supplies the cold policy and validates the result."""

    def __init__(self, store: Snapshot, scope: Scope, params: dict[str, str], reuse: bool):
        self.store, self.scope, self.params = store, scope, params
        self.prior = store.get(scope, ()) if reuse else ()
        self.steps: list[Action] = []
        self.hits = self.decisions = 0
        self.drift: int | None = None
        self.failure: str | None = None

    def _invalidate(self):
        self.drift = len(self.steps)
        self.store.pop(self.scope, None)

    def reject(self, reason: str, *, confirmed: int | None = None):
        """End this walk. A candidate without a dispatch receipt is not a hit."""
        if confirmed is not None and len(self.steps) > confirmed:
            del self.steps[confirmed:]
            self.hits = min(self.hits, confirmed)
        if self.prior and self.drift is None:
            self._invalidate()
        self.failure = reason

    def choose(self, nodes: list[Node], allowed: tuple[Action, ...],
               decide: Callable[[], Action]) -> Node:
        """Try the next learned action before asking the host to plan this step."""
        if self.failure:
            raise Stop(self.failure)
        try:
            return self._choose(nodes, allowed, decide)
        except Stop as exc:
            self.reject(str(exc))
            raise

    def _choose(self, nodes, allowed, decide):
        index = len(self.steps)
        if self.prior and self.drift is None:
            if index < len(self.prior) and self.prior[index] in allowed:
                step = self.prior[index]
                hit = resolve(nodes, step, self.params)
                if hit:
                    self.steps.append(step)
                    self.hits += 1
                    return hit
            # Never replay the suffix of a path whose prefix no longer applies.
            self._invalidate()
        self.decisions += 1
        step = decide()
        if step not in allowed:
            raise Stop("unapproved action")
        hit = resolve(nodes, step, self.params)
        if hit is None:
            raise Stop("missing control")
        self.steps.append(step)
        return hit

    def verified(self) -> dict:
        """Called only after the host has checked current on-page evidence."""
        if self.failure:
            raise Stop(self.failure)
        if self.prior and self.drift is None and len(self.steps) != len(self.prior):
            self._invalidate()
        if not self.steps:
            raise Stop("empty interaction")
        self.store[self.scope] = tuple(self.steps)
        mode = "recovered" if self.drift is not None else "reused" if self.hits else "explored"
        return dict(mode=mode, hits=self.hits, decisions=self.decisions, drift_at=self.drift)
