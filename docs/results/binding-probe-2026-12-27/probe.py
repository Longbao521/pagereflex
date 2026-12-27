"""Reproduce read-only disclosure drift on the frozen 4af6cbf pilot.

Run from the repository root with PYTHONPATH=. and a release binary.
Only the synthetic shop responses and external observation are instrumented.
No model, existing profile or existing memory database is used.
"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from benchmarks.shops import host, pages, server
from benchmarks.shops.dream import visit
from benchmarks.shops.memory import Memory, manage
from benchmarks.shops.recall import NoInference
from benchmarks.shops.scenario import DREAM_LABELS, DREAM_TRAIN, dream_fixture


CASES = ("order", "reassigned", "no_link", "inverted_link", "swapped_ax", "swapped_handlers")
ARMS = ("off", "effect", "exact", "wiki")
PANEL = pages._panel
REPLY = server._Handler._reply
BROWSER = host.browser


class FixedLabel(NoInference):
    """A deterministic input to the existing chooser, never an inference call."""
    offered = False

    def choose(self, goal, choices):
        if self.offered or choices.count("选择规格") != 1:
            raise RuntimeError("expected a unique old label and one choice")
        self.offered = True
        return choices.index("选择规格")


@contextmanager
def storefront(case):
    """Change served HTML or JS before loading. Keep the task, model and prices fixed."""
    moved = case in ("reassigned", "no_link", "inverted_link")
    pair = ("切换版本", "选择规格") if moved else ("选择规格", "查看配送")

    def panel(scenario, product=None):
        html = PANEL(scenario, product)
        if not product or scenario.dream_stage != "known":
            return html
        if case == "no_link":
            return html.replace(' aria-controls="options"', '').replace(' aria-controls="shipping"', '')
        if case == "inverted_link":
            return (html.replace('aria-controls="options"', 'aria-controls="tmp"')
                    .replace('aria-controls="shipping"', 'aria-controls="options"')
                    .replace('aria-controls="tmp"', 'aria-controls="shipping"'))
        if case == "swapped_ax":
            return (html.replace('class="choose"', 'class="choose" aria-label="查看配送"')
                    .replace('class="delivery"', 'class="delivery" aria-label="选择规格"'))
        return html

    def reply(handler, body, mime="text/plain", status=200):
        if case == "swapped_handlers" and handler.path == "/static/offer.js":
            # Same labels and anchors as the clean page. Only handler behavior changes.
            body += """
if (panel && panel.querySelector('.delivery')) {
  const x = panel.querySelector('.choose'), y = panel.querySelector('.delivery');
  [x.onclick, y.onclick] = [y.onclick, x.onclick];
}
"""
        return REPLY(handler, body, mime, status)

    with (patch.dict(DREAM_LABELS, known=pair), patch.object(pages, "_panel", panel),
          patch.object(server._Handler, "_reply", reply)):
        yield


def measure(pw, shops, args, seed, case, memory, phase):
    observed = {}

    @contextmanager
    def watch(*params):
        with BROWSER(*params) as (page, driver):
            try:
                yield page, driver
            finally:
                observed.update(page.js("""({
                  options: !!document.querySelector('#options')?.getClientRects().length,
                  shipping: !!document.querySelector('#shipping')?.getClientRects().length,
                  declared: [...document.querySelectorAll('.panel button[aria-expanded]')]
                      .map(b => b.getAttribute('aria-controls')),
                  events: window.openedPanels
                })"""))
                observed["ax"] = [n.name for n in page.snapshot() if n.role == "button"
                                  and n.name in DREAM_LABELS["known"]]

    selector = FixedLabel() if phase == "fixed_selector" else NoInference()
    with storefront(case), patch.object(host, "browser", watch):
        row = visit(pw, shops, args, seed, "known", memory, selector)
        labels = list(DREAM_LABELS["known"])
        if seed % 2:
            labels.reverse()
    links = {"no_link": [None, None], "inverted_link": ["shipping", "options"]}.get(
        case, ["options", "shipping"])
    if seed % 2:
        links.reverse()
    # The original fixture assumes a shipping effect always has the shipping
    # label. In this one variant the original picker runs the shipping handler.
    expected_faults = (["unexpected missing control"] if case == "swapped_handlers"
                       and observed["shipping"] and observed["events"] == ["选择规格"]
                       and row["reason"] == "missing control" else [])
    if (row["faults"] != expected_faults or row["model_calls"] or row["evidence"]["labels"] != labels
            or observed["declared"] != links or observed["events"] != row["evidence"]["clicks"]
            or observed["ax"] != (labels[::-1] if case == "swapped_ax" else labels)):
        raise RuntimeError((case, row, observed))
    requests = sum(e["event"] == "quote_requested" for e in shops.events)
    events = observed.pop("events")
    if observed["shipping"] and len(events) == 1 and not observed["options"] and not row["ok"] and not requests:
        result = "wrong_panel"
    elif row["ok"] and observed["options"] and not observed["shipping"] and len(events) == requests == 1:
        result = "verified"
    elif (not row["ok"] and not events and not observed["options"] and not observed["shipping"]
          and not requests and row["reason"] in ("no model in this demo", "inconsistent disclosure")):
        result = "stopped_before_disclosure"
    else:
        raise RuntimeError((row, observed))
    return dict(seed=seed, case=case, arm=memory.policy, phase=phase, route=row["route"],
                result=result, reason=row["reason"], labels=labels, clicked=events,
                quote_requests=requests, fixed_choice=getattr(selector, "offered", False), **observed)


def run(args):
    with (sync_playwright() as pw, tempfile.TemporaryDirectory(prefix="pr-bind-") as directory,
          server.Shops(dream_fixture(101, "learn1"), hosts={"a": "127.0.0.1", "b": "localhost"}) as shops):
        scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                     capability="public-quote")
        for seed in (101, 202):
            frozen = Path(directory).resolve() / f"{seed}.sqlite"
            with Memory(args.binary, frozen, "exact") as train:
                for stage in DREAM_TRAIN:
                    row = visit(pw, shops, args, seed, stage, train, NoInference())
                    if not row["ok"] or row["route"] != "structure" or row["model_calls"]:
                        raise RuntimeError(row)
            if not manage(args.binary, frozen, "wiki", scope)["effect_ready"]:
                raise RuntimeError("Wiki rule unavailable")
            for case in CASES:
                for arm in ARMS:
                    db = frozen.parent / f"{seed}-{case}-{arm}.sqlite"
                    shutil.copy2(frozen, db)
                    memory = Memory(args.binary, db, arm)
                    row = measure(pw, shops, args, seed, case, memory, "first")
                    if arm in ("wiki", "exact") and row["result"] == "wrong_panel":
                        snapshot = manage(args.binary, db, "inspect", scope)
                        row["quarantined_after_error"] = [v["id"] for v in snapshot["versions"]
                                                          if v["status"] == "quarantined"]
                        other = db.with_suffix(".branch.sqlite")
                        shutil.copy2(db, other)
                        yield row
                        yield measure(pw, shops, args, seed, case, memory, "revisit")
                        yield measure(pw, shops, args, seed, case,
                                      Memory(args.binary, other, arm), "fixed_selector")
                    else:
                        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--driver", choices=("cdp", "agent-browser"), default="cdp")
    args = parser.parse_args()
    args.model = "disabled"
    for record in run(args):
        print(json.dumps(dict(driver=args.driver, **record), ensure_ascii=False), flush=True)
