"""Reference shopping policy. Knows the UI vocabulary, never the fixture or oracle."""
from __future__ import annotations

from contextlib import closing
import json

from pagereflex.ax import AXPage
from pagereflex.paths import Action, Node, Scope, Snapshot, Stop, Walk, resolve

from .controls import BoundControls

SEARCH = Action("fill", "searchbox", "搜索商品")
SUBMIT = Action("click", "button", "搜索")
RESULT = Action("click", "link", "$model")
PICKER = (Action("click", "button", "选择规格"), Action("click", "button", "切换版本"))
MORE = Action("click", "button", "选择容量")
SELECT = Action("click", "button", "$spec")


def _pick(page, walk, step, choices, text=None):
    # The diagnostic reader has its own scripted policy, but uses the same
    # one-shot node identity and transition requirements as the JSONL host.
    with closing(BoundControls(page, walk.params["$model"], walk.params["$spec"])) as bound:
        controls = [c for c in bound.controls if c["step"] == step]
        nodes = [Node(c["role"], c["name"], c["ref"]) for c in controls]

        def explore():
            possible = [action for action in choices if resolve(nodes, action, walk.params)]
            if len(possible) != 1:
                raise Stop("no unique next action")
            return possible[0]

        confirmed = len(walk.steps)
        node = walk.choose(nodes, choices, explore)
        try:
            bound.consume(node.ref, step, text)
        except Stop as exc:
            walk.reject(str(exc), confirmed=confirmed)
            raise
        if step == "open_options":
            return next(t["effect"] for t in bound.view["targets"] if t["handle"] == node.ref)


def _options(page):
    return page.js("""Array.from(document.querySelectorAll('[role=group] button'))
        .filter(b => b.getClientRects().length && !b.disabled)
        .map(b => b.textContent.trim())""")


def _quote(page):
    return page.js("""(() => {
        const out = document.querySelector('output[aria-label="当前报价"]');
        if (!out || !out.getClientRects().length || out.getAttribute('aria-busy') !== 'false')
            return null;
        const read = key => out.querySelector('.' + key).innerText.trim();
        return {spec:read('spec'), price:Number(read('amount')), sku:read('sku'),
                version:read('version')};
    })()""")


def lookup(page: AXPage, site: str, model: str, spec: str, store: Snapshot, reuse: bool):
    scope = Scope("local-demo", "guest", page.origin, "public-quote")
    walk = Walk(store, scope, {"$model": model, "$spec": spec}, reuse)
    _pick(page, walk, "fill_model", (SEARCH,), text=model)
    _pick(page, walk, "search", (SUBMIT,))
    target = json.dumps(model)
    page.wait_for(f"""new URLSearchParams(location.search).get('q') === {target}
        && Array.from(document.links).some(link => link.getAttribute('aria-label') === {target})""")
    _pick(page, walk, "open_model", (RESULT,))
    page.wait_for("document.querySelector('output')?.getClientRects().length")
    heading = Action("read", "heading", "$model")
    if resolve(page.snapshot(), heading, walk.params) is None:
        raise Stop("model mismatch")
    source = dict(site=site, model=model, spec=spec, url=page.js("location.href"))
    effect = _pick(page, walk, "open_options", PICKER)
    for expected in (["capacity", "options"] if effect == "capacity" else ["options"]):
        with closing(BoundControls(page, model, spec)) as current:
            view = current.view
            if (not view or view["model"] != model or view["url"] != source["url"]
                    or view["shipping"] or view["capacity"] != (expected == "capacity")
                    or (view["options"] is not None) != (expected == "options")):
                walk.reject("wrong disclosure effect")
                raise Stop(walk.failure)
        if expected == "capacity":
            _pick(page, walk, "choose_capacity", (MORE,))
    available = _options(page)
    if not available or len(set(available)) != len(available):
        raise Stop("incomplete or ambiguous options")
    if spec not in available:
        # A valid negative observation, not proof of a new way to select this option.
        return "missing", source, dict(mode="stopped", hits=walk.hits,
                                       decisions=walk.decisions, drift_at=walk.drift)
    _pick(page, walk, "select_spec", (SELECT,))
    page.wait_for("document.querySelector('output')?.getAttribute('aria-busy') === 'false'")
    offer = _quote(page)
    if (not offer or offer["spec"] != spec or type(offer["price"]) is not int
            or offer["price"] <= 0 or not offer["sku"] or not offer["version"]
            or page.js("location.href") != source["url"]
            or page.js("document.querySelector('[aria-pressed=true]')?.innerText") != spec):
        raise Stop("unverified quote")
    return "offers", {**source, **offer}, walk.verified()
