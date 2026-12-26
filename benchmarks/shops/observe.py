"""Evaluator-side browser evidence. Independent of the policy, recipe and answer."""
from __future__ import annotations

import json

from pagereflex.ax import AXPage
from pagereflex.paths import Stop

from .scenario import DREAM_LABELS


def instrument(session):
    # Playwright and this observer have separate CDP sessions. Enable Page on ours
    # before registering the initialization script, including for later navigations.
    session.send("Page.enable", {})
    session.send("Page.addScriptToEvaluateOnNewDocument", {"source": """
      window.shopEvents = [];
      window.capacitySteps = [];
      window.openedPanels = [];
      window.addEventListener('click', e => {
        if (e.target.matches('.panel button[aria-expanded]')) {
          window.openedPanels.push(e.target.innerText.trim());
        }
        if (e.target.matches('button.capacity')) {
          window.capacitySteps.push(document.querySelector('[role=group]').hidden
                                    && !!e.target.getClientRects().length);
        }
      }, true);
      window.addEventListener('shop', e => {
        const out = document.querySelector('output');
        window.shopEvents.push({event:e.detail.event, spec:e.detail.spec,
          at:performance.now(), busy:out.getAttribute('aria-busy'),
          shown:out.querySelector('.spec').textContent,
          price:Number(out.querySelector('.amount').textContent)});
      });
    """})


def search_probe(page: AXPage) -> dict:
    info = page.js("""(() => {
        const input = document.querySelector('input[type=search]');
        const r = input.getBoundingClientRect();
        return {id:input.id, label:input.labels[0]?.textContent,
                direct:input.matches('form > input'), rect:[r.x,r.y,r.width,r.height]};
    })()""")
    info["ax"] = [[n.role, n.name] for n in page.snapshot() if n.role == "searchbox"]
    return info


def observe(page: AXPage, site: str, requested: str, record) -> dict:
    result = page.js("""(() => {
        const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
        const panel = document.querySelector('.panel');
        const quote = panel.querySelector('output');
        const group = panel.querySelector('[role=group]');
        if (![panel,quote,group].every(visible) || quote.getAttribute('aria-busy') !== 'false')
            return null;
        const read = cls => quote.querySelector(cls).innerText.trim();
        const buttons = [...group.querySelectorAll('button')].filter(visible);
        const disabled = buttons.filter(b => b.disabled).map(b => b.innerText);
        return {model:panel.querySelector('h1')?.innerText || document.querySelector('dialog h2').innerText,
                url:location.href, spec:read('.spec'), sku:read('.sku'), price:Number(read('.amount')),
                version:read('.version'), available:buttons.filter(b => !b.disabled).map(b => b.innerText),
                selected:buttons.filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.innerText),
                disabled, picker:panel.querySelector('.choose').innerText,
                labels:[...panel.querySelectorAll('button[aria-expanded]:enabled')]
                    .filter(visible).map(b => b.innerText.trim()),
                clicks:window.openedPanels ?? null,
                extra:window.capacitySteps ?? null, timeline:window.shopEvents ?? null};
    })()""")
    if not result:
        raise Stop("missing visible evidence")
    source = dict(site=site, model=result["model"], url=result["url"], spec=requested)
    if requested not in result["available"]:
        record(dict(event="options_observed", available=result["available"], **source))
    elif result["spec"] == requested and result["selected"] == [requested]:
        facts = {key: result[key] for key in ("sku", "price", "version")}
        record(dict(event="quote_observed", **facts, **source))
    result["buttons"] = [n.name for n in page.snapshot() if n.role == "button"]
    return result


def validate(scenario, probes, events, control):
    """Return explicit environment faults. Never infer that a changed page is valid from success."""
    changes = scenario.variant.split("+")
    errors = []
    a = probes["a"]
    search = a["search"]
    before = control["a"]["search"]
    if search["ax"] != [["searchbox", "搜索商品"]] or search["label"] != "搜索商品":
        errors.append("search semantics")
    if (search["id"] != before["id"]) != ("M03" in changes) or search["id"] != scenario.input_id:
        errors.append("input id")
    if search["direct"] == ("M04" in changes):
        errors.append("input nesting")
    _, y, _, h = before["rect"]
    moved = search["rect"][1] > y + h
    if ("M02" in changes and (not moved or not search["old_point_clear"])) or (
            "M02" not in changes and search["rect"] != before["rect"]):
        errors.append("input position")
    name = "切换版本" if "M05" in changes else "选择规格"
    if scenario.dream_stage is not None:
        name, shipping = DREAM_LABELS[scenario.dream_stage]
        expected = [name]
        if shipping:
            expected.insert(0 if scenario.seed % 2 else 1, shipping)
        if a.get("labels") != expected or [b for b in a["buttons"] if b in expected] != expected:
            errors.append("disclosure labels or order")
        if a.get("clicks") != [name]:
            errors.append("disclosure clicks")
    if a["picker"] != name or a["buttons"].count(name) != 1:
        errors.append("picker label")
    if a["available"] != control["a"]["available"]:
        errors.append("unexpected assortment")
    if (a["price"] != control["a"]["price"]) != ("M01" in changes):
        errors.append("price change")
    if (a["version"] != control["a"]["version"]) != ("M01" in changes):
        errors.append("price version")
    if "b" in probes:
        b = probes["b"]
        if b["extra"] != ([True] if "M06" in changes else []) or b["available"] != control["b"]["available"]:
            errors.append("capacity path")
        if b["disabled"] != (["256 GB · 缺货"] if "M08" in changes else []):
            errors.append("stock display")
    if "M07" in changes:
        timeline = a.get("timeline") or []
        target = next(p for p in scenario.catalog["a"] if p.model == scenario.model)
        old = target.offers[0]
        requests = [e for e in events if e["site"] == "a" and e["event"] == "quote_served"
                    and e["spec"] == scenario.spec and e["id"] == target.id]
        if (len(requests) != 1 or requests[0]["applied_ms"] != scenario.delay_ms
                or requests[0]["actual_ms"] + 1 < scenario.delay_ms):
            errors.append("quote delay")
        if ([e["event"] for e in timeline] != ["selection_changed", "quote_received", "quote_rendered"]
                or any(e["spec"] != scenario.spec for e in timeline)
                or any((e["shown"], e["price"], e["busy"]) != (old.spec, old.price, "true")
                       for e in timeline[:2])
                or timeline[2]["price"] != a["price"] or timeline[2]["shown"] != scenario.spec
                or timeline[2]["busy"] != "false"
                or timeline[2]["at"] - timeline[0]["at"] + 2 < scenario.delay_ms):
            errors.append("stale-to-current transition")
    return errors


def old_point_clear(page, before):
    x, y, w, h = before["rect"]
    point = json.dumps([x + w / 2, y + h / 2])
    return page.js(f"""!document.elementFromPoint(...{point})?.closest('a,button,input')""")
