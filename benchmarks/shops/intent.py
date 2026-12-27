"""One host-model call to extract evidence needs, independent of the site catalog."""
from __future__ import annotations

from itertools import product
import time

from .planner import Planner


_LABELS = ("用户评价", "技术参数", "净重", "商品价格", "两家比价")
_INSTRUCTION = "从购物问题中抽取信息类别。只输出用户要求的类别。"
_GRAMMAR = ('root ::= "其他" | item ("、" item)? ("、" item)?\nitem ::= '
            + " | ".join(f'"{name}"' for name in _LABELS) + "\n")


def _requirements(text):
    """Validate even constrained output. Merge overlapping labels by evidence type."""
    if text == "其他":
        return []
    parts = text.split("、") if isinstance(text, str) else []
    if not 1 <= len(parts) <= 3 or any(part not in _LABELS for part in parts):
        raise ValueError("invalid intent labels")
    result = []
    if "用户评价" in parts:
        result.append(dict(type="reviews", sources=1))
    if "净重" in parts:
        result.append(dict(type="specs", fields=["weight"], sources=1))
    elif "技术参数" in parts:
        result.append(dict(type="specs", sources=1))
    if "商品价格" in parts or "两家比价" in parts:
        result.append(dict(type="quote", sources=2 if "两家比价" in parts else 1))
    return result


class IntentPlanner(Planner):
    """Extract a bounded set of public shopping requirements, without picking sites."""

    def extract(self, goal: str) -> list[dict]:
        if not isinstance(goal, str) or not goal.strip() or len(goal.encode("utf-8")) > 1024:
            raise ValueError("expected a short shopping goal")
        prompt = f"类别：{'、'.join(_LABELS)}、其他。\n问题：{goal}\n类别："
        payload = dict(model=self.model, temperature=0, max_tokens=24, stream=False,
                       grammar=_GRAMMAR, messages=[dict(role="system", content=_INSTRUCTION),
                                                   dict(role="user", content=prompt)])
        self.calls += 1
        start = time.monotonic()
        try:
            allowed = ["其他", *("、".join(tags) for n in (1, 2, 3)
                                for tags in product(_LABELS, repeat=n))]
            response = self._request(payload, allowed=allowed)
        except ValueError:
            self.usage_complete = False
            raise
        finally:
            self.elapsed_ms += (time.monotonic() - start) * 1000

        try:
            choice = response["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ValueError("incomplete intent")
            return _requirements(self._choice_text(choice["message"]["content"]))
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError("missing intent") from exc
