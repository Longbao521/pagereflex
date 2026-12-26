"""Minimal Chromium protocol adapter for the controlled, read-only prototype."""
from __future__ import annotations

import json
import time
from typing import Protocol

from .paths import Node, Stop


class Session(Protocol):
    def send(self, method: str, params: dict) -> dict: ...


class BrowserError(RuntimeError):
    """Transport or browser failure, distinct from a rejected action."""


def until(probe, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(0.025)
    raise Stop("page condition timed out")


class AXPage:
    def __init__(self, session: Session, origin: str, *, navigate=True):
        self.session = session
        self.origin = origin
        self.send("Accessibility.enable")
        if navigate:
            result = self.send("Page.navigate", url=origin + "/")
            if result.get("errorText"):
                raise Stop("navigation failed")
        self.wait_for("location.pathname === '/' && !location.search && !location.hash")

    def send(self, method, **params):
        return self.session.send(method, params)

    def js(self, expression):
        response = self.send("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in response:
            raise Stop("page observation failed")
        return response["result"].get("value")

    def wait_for(self, predicate):
        origin = json.dumps(self.origin)

        def ready():
            try:
                return self.js(f"location.origin === {origin} && document.readyState === 'complete'"
                               f" && ({predicate})")
            except BrowserError as exc:
                # A navigation can replace the execution context mid-read. Never retry a click.
                if any(msg in str(exc) for msg in ("Execution context was destroyed",
                                                   "Cannot find context with specified id")):
                    return False
                raise

        until(ready)

    def snapshot(self) -> list[Node]:
        if self.js("location.origin") != self.origin:
            raise Stop("unexpected origin")
        tree = self.send("Accessibility.getFullAXTree")
        controls = []
        for node in tree["nodes"]:
            role = node.get("role", {}).get("value")
            if node.get("ignored") or role not in ("button", "searchbox", "link", "heading", "group"):
                continue
            if "backendDOMNodeId" not in node:
                continue
            disabled = any(p["name"] == "disabled" and p["value"].get("value")
                           for p in node.get("properties", ()))
            controls.append(Node(role, node.get("name", {}).get("value", ""),
                                 node["backendDOMNodeId"], disabled))
        return controls

    def act(self, node: Node, text: str | None = None):
        # Ref is consumed immediately, never used as a future locator.
        if node.disabled or self.js("location.origin") != self.origin:
            raise Stop("interaction unavailable")
        obj = self.send("DOM.resolveNode", backendNodeId=node.ref)["object"]["objectId"]
        fn = """function(fill) {
            if (!this.isConnected || this.disabled || !this.getClientRects().length) return false;
            if (fill) { this.focus(); this.select(); }
            else this.click();
            return true;
        }"""
        response = self.send("Runtime.callFunctionOn", objectId=obj, functionDeclaration=fn,
                             arguments=[{"value": text is not None}], returnByValue=True)
        if not response.get("result", {}).get("value"):
            raise Stop("stale or hidden control")
        if text is not None:
            self.send("Input.insertText", text=text)
