"""Isolate a reorder between the actual Python Walk decision and dispatch.

Use a local page with two harmless buttons. No production code is replaced.
"""
from inspect import signature
import json
import os

from playwright.sync_api import sync_playwright

from benchmarks.suite.repeat import _Visit
from pagereflex.paths import Action, Scope


def probe(page, mode, reorder):
    page.set_content("""<main><button>选择规格</button><button>查看配送</button></main>
        <script>window.clicked = [];
        document.querySelector('main').onclick = e => window.clicked.push(e.target.innerText);
        </script>""")
    scope = Scope("shops", "guest", "https://shop.test", "quote")
    events = []
    flags = {"replay_only": True} if mode == "replay_only" else {}
    trial = _Visit(page, scope, "R2", None, events, **flags)
    if mode != "cold":
        trial.walk.prior = (Action("click", "button", "选择规格"),)
    choose = trial.walk.choose

    def scheduled_change(*args):
        node = choose(*args)
        if reorder:
            page.evaluate("() => { const m = document.querySelector('main'); m.prepend(m.lastElementChild) }")
        return node

    trial.walk.choose = scheduled_change
    trial.act("选择规格", role="button")
    return dict(mode=mode, reorder=reorder, logged=events, actual=page.evaluate("window.clicked"))


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("PAGEREFLEX_CHROMIUM"))
        try:
            modes = ["cold", "learned"]
            if "replay_only" in signature(_Visit).parameters:
                modes.append("replay_only")
            for mode in modes:
                for reorder in (False, True):
                    page = browser.new_page()
                    print(json.dumps(probe(page, mode, reorder), ensure_ascii=False))
                    page.close()
        finally:
            browser.close()
