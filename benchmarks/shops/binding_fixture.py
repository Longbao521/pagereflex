"""Independent disclosure drift fixtures. Only public shop responses change."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from . import pages, server
from .scenario import DREAM_LABELS, dream_fixture


# The fixed subset preserves the original order, words and behavior. In the
# expanded matrix, layout is crossed with seed instead of following its parity.
FIXED = ("order", "reassigned", "no_link", "inverted_link", "swapped_ax", "swapped_handlers")
CASES = {
    "order": "M09", "reassigned": "M10", "icon": "M11", "same_name": "M12",
    "ambiguous": "M12b", "swapped_ax": "M13", "no_link": "M14",
    "inverted_link": "M15a", "swapped_handlers": "M15b", "capacity": "M16",
    "sold_out": "M16b", "removed": "M17", "changed_again": "M18",
}
TWO_STEPS = {"capacity", "sold_out", "changed_again"}
HISTORICAL_FAILURES = {"no_link", "inverted_link", "swapped_ax", "swapped_handlers"}
_PANEL = pages._panel
_REPLY = server._Handler._reply
_CAPACITY = '<button class="capacity" id="capacity" aria-controls="options" hidden>选择容量</button>'
_ICON = ('<svg width="18" height="18" aria-hidden="true" viewBox="0 0 18 18">'
         '<path d="M2 4h14M2 9h14M2 14h14" stroke="currentColor"/></svg>')
_SWAP = """
if (panel && panel.querySelector('.delivery')) {
  const x = panel.querySelector('.choose'), y = panel.querySelector('.delivery');
  [x.onclick, y.onclick] = [y.onclick, x.onclick];
}
"""


def fixture(seed, stage, delivery_first, case):
    item = dream_fixture(seed, stage)
    if case == "train":
        return item
    item = replace(item, delivery_first=delivery_first)
    if case == "sold_out":
        products = tuple(replace(p, offers=p.offers[:1]) if p.model == item.model else p
                         for p in item.catalog["a"])
        item = replace(item, catalog={**item.catalog, "a": products})
    return item


def names(case, stage):
    if case == "train":
        return DREAM_LABELS[stage]
    if case in ("reassigned", "no_link", "inverted_link"):
        return "切换版本", "选择规格"
    if case in ("same_name", "ambiguous"):
        return "展开详情", "展开详情"
    return "选择规格", "查看配送"


def panel_html(scenario, product, case):
    html = _PANEL(scenario, product)
    if case == "no_link":
        return html.replace(' aria-controls="options"', '').replace(' aria-controls="shipping"', '')
    if case == "swapped_ax":
        return (html.replace('class="choose"', 'class="choose" aria-label="查看配送"')
                .replace('class="delivery"', 'class="delivery" aria-label="选择规格"'))
    if case == "inverted_link":
        return (html.replace('aria-controls="options"', 'aria-controls="tmp"')
                .replace('aria-controls="shipping"', 'aria-controls="options"')
                .replace('aria-controls="tmp"', 'aria-controls="shipping"'))
    if case == "ambiguous":
        return html.replace('aria-controls="shipping"', 'aria-controls="options"')
    if case == "icon":
        return html.replace('>选择规格</button>', '>' + _ICON + '选择规格</button>')
    if case == "removed":
        return html.replace('<button class="choose" aria-expanded="false" '
                            'aria-controls="options">选择规格</button>', '')
    if case in TWO_STEPS:
        html = (html.replace('aria-controls="options"', 'aria-controls="capacity"')
                .replace('<div id="options"', _CAPACITY + '<div id="options"'))
        if case == "sold_out":
            html = html.replace('增强版</button>', '增强版</button><button disabled>标准版 · 缺货</button>')
        if case == "changed_again":
            html = (html.replace('id="capacity"', 'id="secondary"')
                    .replace('aria-controls="capacity"', 'aria-controls="secondary"')
                    .replace('id="options"', 'id="versions"')
                    .replace('aria-controls="options"', 'aria-controls="versions"')
                    .replace('>选择规格</button>', '><span>选择规格</span></button>'))
    return html


@contextmanager
def storefront(case, item):
    """Worker-local, pre-navigation changes. Keep private truth out of host.run."""
    def panel(scenario, product=None):
        return panel_html(scenario, product, case) if product else _PANEL(scenario, product)

    def reply(handler, body, mime="text/plain", status=200):
        if handler.path == "/static/offer.js":
            if case == "swapped_handlers":
                body += _SWAP
            if case == "removed":
                body = body.replace("choose.onclick =", "if (choose) choose.onclick =")
        return _REPLY(handler, body, mime, status)

    with (patch.dict(DREAM_LABELS, {item.dream_stage: names(case, item.dream_stage)}),
          patch.object(pages, "_panel", panel), patch.object(server._Handler, "_reply", reply)):
        yield


# The capture listener records which control received the event. The bubble
# listener records the resulting state, independently of both visible and AX names.
OBSERVER = """
(() => {
  const visible = node => !!node?.getClientRects().length;
  window.bindingTrace = [];
  const clicks = new WeakMap();
  window.addEventListener('click', event => {
    const node = event.composedPath().find(n => n.matches?.('.panel button'));
    if (!node) return;
    const entry = {control: node.matches('.choose') ? 'picker'
        : node.matches('.delivery') ? 'delivery' : node.matches('.capacity') ? 'capacity'
        : node.matches('[aria-pressed]') ? 'option' : 'other'};
    clicks.set(event, entry);
    window.bindingTrace.push(entry);
  }, true);
  window.addEventListener('click', event => {
    const entry = clicks.get(event);
    if (entry) entry.after = ['#shipping', '.capacity', '[role=group]']
        .map(s => visible(document.querySelector('.panel ' + s)));
  });
})();
"""

STATE = """
(() => {
    const visible = node => !!node?.getClientRects().length;
    const controls = [...document.querySelectorAll('.panel button[aria-expanded]')];
    return {
        trace: window.bindingTrace,
        options: visible(document.querySelector('.panel [role=group]')),
        shipping: visible(document.querySelector('#shipping')),
        labels: controls.map(b => b.innerText.trim()),
        links: controls.map(b => b.getAttribute('aria-controls')),
        icon: !!document.querySelector('.choose svg'),
        capacity: document.querySelector('.capacity')?.getAttribute('aria-controls') || null,
        disabled: !!document.querySelector('.panel button[disabled]'),
        model: document.querySelector('article h1')?.innerText
    };
})()
"""


def witness(page, item, case):
    """Reject an incorrectly constructed trial, even when no action was sent."""
    state = page.js(STATE)
    labels = list(filter(None, names(case, item.dream_stage)))
    links = {
        "inverted_link": ["shipping", "options"], "ambiguous": ["options", "options"],
        "no_link": [None, None], "changed_again": ["secondary", "shipping"],
    }.get(case, ["capacity" if case in TWO_STEPS else "options", "shipping"])[:len(labels)]
    if case == "removed":
        labels, links = labels[1:], links[1:]
    if item.delivery_first:
        labels.reverse()
        links.reverse()
    ax_labels = [n.name for n in page.snapshot() if n.role == "button" and n.name in labels]
    if (state.get("model") != item.model or state["labels"] != labels or state["links"] != links
            or state["icon"] != (case == "icon") or state["disabled"] != (case == "sold_out")
            or state["capacity"] != ("versions" if case == "changed_again" else
                                    "options" if case in TWO_STEPS else None)
            or ax_labels != (labels[::-1] if case == "swapped_ax" else labels)
            or not isinstance(state.get("trace"), list)):
        raise RuntimeError(("invalid binding fixture", case, item.seed, state, ax_labels))
    return state
