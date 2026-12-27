"""Two opt-in storefront journeys and independent grading for source selection.

Only the transient output of surface.snapshot goes to role discovery. Layout,
ground truth, server events and held-out answers belong to the evaluator.
"""
from __future__ import annotations

from html import escape
import re

from .scenario import _key, build
from .server import Shops
from .surface import snapshot

TRAIN = ("晴川 R1", "晴川 R2")
TEST = "晴川 R3"


def expected(seed, site, model):
    """Private facts for the standard edition, including tax, in CNY."""
    if site not in ("a", "b"):
        raise ValueError("unknown shop")
    index = (*TRAIN, TEST).index(model)
    price = 1899 + 300 * index + (0 if site == "a" else 50 - seed % 103)
    if (site == "a") == bool(seed % 2):
        return dict(quote=price, reviews=[f"★★★★★ 已经用了 {12 + index} 天，运行很安静",
                                         "★★★★☆ 显示清楚，充电稍慢"])
    return dict(quote=price, specs={"净重": f"{175 + index * 4} g", "续航": f"{28 + index} h"})


def _detail(model, facts, changed):
    if "reviews" in facts:
        tag = "ol" if changed else "ul"
        items = "".join(f"<li>{escape(text)}</li>" for text in facts["reviews"])
        section = f"<{tag}>{items}</{tag}>"
    elif changed:
        rows = "".join(f'<tr><th scope="row">{k}</th><td>{v}</td></tr>'
                       for k, v in facts["specs"].items())
        section = f"<table>{rows}</table>"
    else:
        pairs = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in facts["specs"].items())
        section = f"<dl>{pairs}</dl>"
    price = ("￥" if changed else "¥") + str(facts["quote"])
    offer = f"<p>标准版 · 含税 <output>{price}</output></p>"
    body = section + offer if changed else offer + section
    return f"<article><h1>{escape(model)}</h1>{body}</article>"


def _render(scenario, site, path, params, record):
    seed = scenario.seed
    changed = scenario.phase == "recheck"
    prefix = f"browse/{site}/{scenario.phase}"

    def route(key):
        return "/browse/" + _key(seed, f"{prefix}/{key}")

    items = (TRAIN[1], TEST, TRAIN[0]) if changed else TRAIN
    links = {route(name): name for name in items}
    if ((path == "/browse/" and not params)
            or (path == route("find") and set(params) == {"q"})):
        submit, label = ("查找", "输入型号") if changed else ("搜索", "搜索商品")
        field = "f" + _key(seed, prefix)
        form = (f'<form action="{route("find")}"><label for="{field}">{label}</label>'
                f'<input id="{field}" type="search" name="q">'
                f'<button type="submit">{submit}</button></form>')
        if not params:
            record(dict(event="visit", site=site))
            body = form
        else:
            query = params["q"][0]
            record(dict(event="search", site=site, model=query))
            # Related models remain selectable even when the query is exact.
            matches = (f'<p><a href="{url}">{name}</a></p>' for url, name in links.items()
                       if name.split()[0] in query)
            listing = "<nav>" + "".join(matches) + "</nav>"
            body = listing + form if changed else form + listing
    elif path in links and not params:
        model = links[path]
        facts = expected(seed, site, model)
        record(dict(event="detail", site=site, model=model, path=path, facts=facts))
        body = _detail(model, facts, changed)
    else:
        return None
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>数码商城</title>'
            f'<body><main>{body}</main></body></html>')


def _read_facts(page):
    """Read visible values independently of the projection and server records."""
    def texts(selector):
        return page.locator(selector).all_inner_texts()

    prices = texts("output:visible")
    if len(prices) != 1 or not re.fullmatch("[¥￥][0-9]+", prices[0]):
        return {}
    # A matching number on an incompatible offer cannot verify a comparison.
    basis = texts("p:visible:has(> output:visible)")
    if len(basis) != 1 or basis[0].split() != ["标准版", "·", "含税", prices[0]]:
        return {}
    facts = {"quote": int(prices[0][1:])}
    ratings = texts("li:visible")
    if ratings:
        facts["reviews"] = ratings
    keys, values = texts("dt:visible,th:visible"), texts("dd:visible,td:visible")
    if keys or values:
        if len(set(keys)) != len(keys) or len(keys) != len(values):
            return {}
        facts["specs"] = dict(zip(keys, values))
    return facts


def _verified(events, site, model, origin, url, titles, observed, truth):
    if len(events) != 3 or any(e["site"] != site for e in events):
        return False
    if [e["event"] for e in events] != ["visit", "search", "detail"]:
        return False
    return (events[1]["model"] == events[2]["model"] == model and titles == [model]
            and url == origin + events[2]["path"] and observed == events[2]["facts"] == truth)


class Portals(Shops):
    """One pair of stable origins for a seed. Visits are sequential and isolated."""

    def __init__(self, seed):
        self.seed = seed
        super().__init__(build("R01", seed), hosts={"a": "127.0.0.1", "b": "localhost"},
                         portal=_render)

    def visit(self, browser, site, model):
        truth = expected(self.seed, site, model)
        self.reset(build("R01", self.seed, phase="recheck" if model == TEST else "measure"))
        origin = self.origins[site]
        context = browser.new_context(locale="zh-CN", service_workers="block")
        try:
            page = context.new_page()
            page.set_default_timeout(5000)
            page.goto(origin + "/browse/")
            snapshots = [snapshot(page)]
            actions = []
            page.get_by_role("searchbox").fill(model)
            actions.append("fill_model")
            page.get_by_role("button").click()
            actions.append("search")
            target = page.get_by_role("link", name=model, exact=True)
            target.wait_for()
            snapshots.append(snapshot(page))
            target.click()
            actions.append("open_model")
            page.locator("output:visible").wait_for()
            snapshots.append(snapshot(page))
            titles = page.locator("h1:visible").all_inner_texts()
            observed = _read_facts(page)
            verified = _verified(self.events, site, model, origin, page.url, titles, observed, truth)
            return dict(snapshots=snapshots, actions=actions, verified=verified,
                        observed=observed if verified else {})
        finally:
            context.close()
