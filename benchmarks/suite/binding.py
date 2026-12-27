"""One-use bindings for the synthetic read-only R/D service adapter.

Only a short-lived ElementHandle identifies the chosen control. The second
role query proves accessible-name uniqueness, it never supplies a new target.
The controlled pages use native links, buttons, and single selects.
"""
from __future__ import annotations

from contextlib import ExitStack, suppress
from itertools import count

from pagereflex.paths import Node, Stop


class ActionFault(Stop):
    def __init__(self, reason, state):
        super().__init__(reason)
        self.state = state


# Read both snapshots with the same function. Do not store this DOM data in a recipe.
_INSPECT = r"""
const clean = value => (value || '').replace(/\s+/g, ' ').trim();
const shown = el => el.isConnected && el.ownerDocument === document &&
    !!el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
    !el.closest('[inert], [hidden], [aria-hidden=true]');
const inspect = el => {
    const select = el.tagName === 'SELECT';
    const text = clean(select ? el.labels?.[0]?.firstChild?.nodeValue : el.innerText);
    const aria = clean(el.getAttribute('aria-label'));
    const title = clean(el.title);
    const name = aria || text;
    const icon = !/[\p{L}\p{N}]/u.test(text) && aria && title === aria;
    const role = {A:'link', BUTTON:'button', SELECT:'combobox'}[el.tagName];
    const conflict = !name || (aria && aria !== text && !icon) ||
        el.hasAttribute('aria-labelledby') || (el.hasAttribute('role') && el.role !== role);
    const form = el.form;
    let destination = '';
    let unsafe = false;
    if (role === 'link') {
        destination = el.href;
        unsafe = !!el.target || el.hasAttribute('download') || el.hasAttribute('ping');
    } else if (form && !select && el.type === 'submit') {
        const url = new URL(form.action);
        url.search = new URLSearchParams(new FormData(form, el)).toString();
        destination = url.href;
        unsafe = !!form.target || form.method !== 'get' ||
            ['formaction','formmethod','formtarget'].some(k => el.hasAttribute(k));
    }
    if (destination) {
        const url = new URL(destination);
        unsafe ||= url.origin !== location.origin || url.protocol !== 'https:' ||
            !!url.username || !!url.password;
    }
    return {name, text, title, role, conflict:!!conflict, unsafe,
        shown:shown(el), disabled:el.matches(':disabled') || !!el.closest('[aria-disabled=true]'),
        destination, source:location.href,
        region:el.closest('section,nav')?.getAttribute('aria-label') || '',
        headings:[...document.querySelectorAll('h1')].map(h=>clean(h.innerText)),
        options:select ? [...el.options].map(o=>[o.label,o.value,o.matches(':disabled')]) : []};
};
"""

_CAPTURE = "nodes => {" + _INSPECT + "return nodes.map(inspect); }"

# No asynchronous operation between the last check and the click. Capture a
# receipt from the actual event path even for a nested icon or label.
_CONSUME = "([el,current,region,expected,value]) => {" + _INSPECT + r"""
const before = inspect(el);
const root = region || document;
if (current.length !== 1 || current[0] !== el || !root.contains(el) ||
    !before.shown || before.disabled || before.unsafe || before.conflict ||
    JSON.stringify(before) !== JSON.stringify(expected))
    return {state:'not_sent', reason:'stale or conflicting control'};
const selector = {button:'button',link:'a[href]',combobox:'select'}[before.role];
const matches = [...root.querySelectorAll(selector)].filter(n =>
    shown(n) && inspect(n).name === before.name);
if (matches.length !== 1 || matches[0] !== el)
    return {state:'not_sent', reason:'ambiguous control'};
let option;
if (value !== null) {
    const options = [...el.options].filter(o=>o.label===value);
    if (el.multiple || options.length !== 1 || options[0].matches(':disabled'))
        return {state:'not_sent', reason:'missing, disabled or ambiguous option'};
    option = options[0];
}
const kind = value === null ? 'click' : 'change';
const receipts = [];
const record = e => {
    const actual = e.composedPath().find(n => n.matches?.(selector));
    if (actual !== el) { receipts.push(null); return; }
    const {name, role, source, destination} = inspect(actual);
    receipts.push({event:value===null ? 'click':'select', role, label:name,
        value:option ? actual.selectedOptions[0]?.label : null, source, destination});
};
window.addEventListener(kind, record, true);
try {
    if (!option) el.click();
    else {
        el.selectedIndex = option.index;
        el.dispatchEvent(new Event('input', {bubbles:true}));
        el.dispatchEvent(new Event('change', {bubbles:true}));
    }
} finally {
    window.removeEventListener(kind, record, true);
}
const [receipt] = receipts;
if (receipts.length !== 1 || !receipt || receipt.label !== before.name ||
    receipt.source !== before.source || receipt.destination !== before.destination ||
    receipt.role !== before.role ||
    receipt.value !== value || (option && el.selectedOptions[0] !== option))
    return {state:'unknown', reason:'unconfirmed action'};
return {state:'sent', receipt};
}"""


class Controls:
    """Each candidate is scoped to one document, area, selection and action."""
    def __init__(self, page, role, within, origin, heading):
        self.page, self.role, self.within, self.origin = page, role, within, origin
        self.heading = heading
        self._generation = count(1)

    def _handles(self, locator, stack):
        handles = locator.element_handles()
        for handle in handles:
            stack.callback(self._dispose, handle)
        return handles

    @staticmethod
    def _dispose(handle):
        # Navigation may already have discarded every handle in the old document.
        from playwright.sync_api import Error
        with suppress(Error):
            handle.dispose()

    def perform(self, walk, allowed, value, replay_only, begin, *, repair=None, permit=None):
        from playwright.sync_api import Error
        area = self.within if self.within is not None else self.page
        state = "not_sent"
        try:
            with ExitStack() as stack:
                region = None
                if self.within is not None:
                    regions = self._handles(area, stack)
                    if len(regions) != 1:
                        raise Stop("missing or ambiguous region")
                    region = regions[0]
                handles = self._handles(area.get_by_role(self.role), stack)
                views = self.page.evaluate(_CAPTURE, handles)
                pairs = {}
                names = {walk.params.get(a.name, a.name) for a in allowed}
                for handle, view in zip(handles, views, strict=True):
                    if not names.intersection((view["text"], view["name"])):
                        continue
                    if self.heading is not None and view["headings"] != [self.heading]:
                        raise Stop("wrong object")
                    if (view["conflict"] or view["role"] != self.role or not view["shown"]
                            or view["unsafe"] or not (view["source"].startswith(self.origin + "/")
                                                      or view["source"] == "about:blank")):
                        raise Stop("conflicting control evidence")
                    if permit is not None and not permit(view):
                        raise Stop("outside read-only navigation")
                    node = Node(self.role, view["name"], next(self._generation), view["disabled"])
                    pairs[node] = handle, view

                def decide():
                    if replay_only:
                        if repair is not None:
                            return repair.choose(walk, allowed, list(pairs))
                        raise Stop("replay_miss")
                    for action in allowed:
                        if any(n.name == walk.params.get(action.name, action.name) for n in pairs):
                            return action
                    raise Stop("missing action")

                choice = walk.choose(list(pairs), allowed, decide)
                if not any(choice is n for n in pairs):
                    raise Stop("expired choice")
                handle, view = pairs[choice]
                current = self._handles(area.get_by_role(
                    self.role, name=choice.name, exact=True), stack)
                begin()
                state = "unknown"
                reply = self.page.evaluate(_CONSUME, [handle, current, region, view, value])
                if reply["state"] != "sent":
                    raise ActionFault(reply["reason"], reply["state"])
                return reply["receipt"]
        except Error as exc:
            raise ActionFault("browser binding interrupted", state) from exc
