"""Single-use, document-scoped bindings shared by both Chromium transports."""
from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from secrets import token_hex

from pagereflex.paths import Stop

_BIND = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")


class BoundControls:
    """Hold node references only in the current CDP object group."""

    def __init__(self, page, model, spec, result_page=1):
        self.page = page
        self.group = token_hex(16)
        self._used = False
        try:
            self._capture(model, spec, result_page)
        except Exception:
            self.close()
            raise

    def _capture(self, model, spec, result_page):
        nodes = [n for n in self.page.snapshot()
                 if not n.disabled and n.role in ("button", "searchbox", "link")]
        if len(nodes) > 128 or len({n.ref for n in nodes}) != len(nodes):
            raise Stop("ambiguous control")
        doc = self.page.send("Runtime.evaluate", expression="document",
                             objectGroup=self.group)["result"]["objectId"]
        refs, ax = [], []
        for index, node in enumerate(nodes):
            obj = self.page.send("DOM.resolveNode", backendNodeId=node.ref, objectGroup=self.group)
            refs.append({"objectId": obj["object"]["objectId"]})
            ax.append(dict(ref=f"{self.group}-{index}", role=node.role,
                           name=" ".join(node.name.split())))
        job = dict(origin=self.page.origin, model=model, spec=spec, page=result_page)
        snapshot = self.page.send("Runtime.callFunctionOn", objectId=doc,
                                  objectGroup=self.group, functionDeclaration=_BIND,
                                  arguments=[{"value": job}, {"value": ax}, *refs])
        self._object = snapshot.get("result", {}).get("objectId")
        if "exceptionDetails" in snapshot or not self._object:
            raise Stop("missing disclosure evidence")
        public = self._call("function(){return {controls:this.controls,view:this.view}}")
        self.controls, self.view = public["controls"], public["view"]

    def _call(self, fn, *args):
        result = self.page.send("Runtime.callFunctionOn", objectId=self._object,
                                functionDeclaration=fn, arguments=[{"value": a} for a in args],
                                returnByValue=True)
        if "exceptionDetails" in result:
            raise Stop("outcome unknown")
        return result["result"]["value"]

    def consume(self, ref, step, text=None):
        if self._used:
            raise Stop("stale binding")
        try:
            receipt = self._call("function(...args){return this.consume(...args)}", ref, step, text)
            if receipt == "sent_unverified":
                raise Stop("sent but unverified")
            if receipt is False:
                raise Stop("stale binding")
            if receipt is not True:
                raise Stop("outcome unknown")
        finally:
            self.close()

    def close(self):
        if not self._used:
            self._used = True
            # A successful navigation may already have destroyed the old document.
            with suppress(Exception):
                self.page.send("Runtime.releaseObjectGroup", objectGroup=self.group)
