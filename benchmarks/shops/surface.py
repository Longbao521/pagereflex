"""Project the visible DOM into ephemeral semantic nodes without application labels."""
from __future__ import annotations


_PROJECTION = r"""() => {
    const roles = {
        'input[type=search]': 'searchbox', button: 'button', 'a[href]': 'link',
        'h1,h2,h3,h4,h5,h6': 'heading', output: 'output', li: 'listitem',
        dt: 'term', dd: 'definition', 'th[scope=row]': 'rowheader', td: 'cell'
    };
    const selectors = Object.keys(roles);
    const visible = el => !el.closest('[hidden],[inert],[aria-hidden=true]') &&
        el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) &&
        el.getClientRects().length > 0;
    const groups = new Map();
    const nodes = [];
    for (const el of document.querySelectorAll([...selectors, '[role]'].join(','))) {
        if (!visible(el)) continue;
        const role = el.getAttribute('role') || roles[selectors.find(s => el.matches(s))];
        if (!Object.values(roles).includes(role)) continue;
        // A form control contributes its visible label, never the user's input value.
        const text = el.matches('input,textarea,select')
            ? [...el.labels].filter(visible).map(label => label.innerText).join(' ')
            : el.innerText;
        const parent = el.closest('form,nav,li,tr,dl>div,article,section,main') || document.body;
        if (!groups.has(parent)) groups.set(parent, groups.size + 1);
        nodes.push({role, name: text.trim(), group: groups.get(parent)});
    }
    return nodes;
}"""


def snapshot(page):
    """Raw names are for immediate interpretation only. Never store them as evidence."""
    return page.evaluate(_PROJECTION)
