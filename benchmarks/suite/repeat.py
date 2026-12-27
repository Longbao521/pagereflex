"""R and D sites. Only public() is projected into the planning prompt."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from html import escape
import re
from urllib.parse import urlencode

from pagereflex import dispatch, recovery
from pagereflex.paths import Action, Scope, Stop, Walk
from .binding import ActionFault, Controls


@dataclass(frozen=True)
class Service:
    site: str
    name: str
    operation: str
    description: str
    other: str
    alternative: str


_SERVICES = {
    "R01": Service("shop", "商店甲", "quote", "按型号和规格查公开标价和商品链接",
                   "delivery", "查看物流说明"),
    "R02": Service("rail", "城际站", "earliest", "按日期、城市查询最早在售班次和时间",
                   "arrivals", "查车站到达信息"),
    "R03": Service("archive", "档案站", "published", "查季度正式简报的访问量和原文",
                   "draft", "查修订中的简报"),
    "R04": Service("reports", "报告中心", "changes", "查报告修订记录和变更链接",
                   "author", "查报告作者"),
    "D01": Service("inventory", "仓储中心", "stock", "按仓库查可用库存",
                   "pending", "按仓库查在途数量"),
    "D02": Service("project", "项目主页", "releases", "查看最新稳定版本和修复记录",
                   "discussion", "查找项目讨论"),
    "D03": Service("tickets", "报表站", "completed", "查询指定月份完成的工单量",
                   "created", "查询指定月份新建的工单量"),
    "D04": Service("calendar", "预约平台", "availability", "按城市和日期查看可预约时段",
                   "hours", "按城市查看常规营业时间"),
}


def _inputs(case, seed, warm):
    """The same public parameters are available to every arm."""
    n = (seed - 101) % 11
    if case == "R01":
        model = f"晴川 R{1 if warm else 2 + n}"
        return f"查一下商店甲{model} 标准版现在的公开标价，附商品链接。", model
    if case == "R02":
        day = f"4 月 {8 + n} 日"
        return f"查询 {day}北港到松浦最早还在售的车次和出发时间。", day
    if case == "R03":
        quarter = "一" if warm else "二"
        return f"找出档案站{quarter}季度已发布的简报，告诉我访问量和原文链接。", quarter + "季度"
    if case == "R04":
        report = "报告 A" if warm else f"报告 {chr(66 + n)}"
        return f"查{report}最近一次修订增加了什么，给出变更记录链接。", report
    if case == "D01":
        return "查询蔚蓝仓目前的可用库存。", "蔚蓝仓"
    if case == "D02":
        return "查这个项目最新稳定版修复了什么，并给出版本记录。", "稳定版"
    if case == "D03":
        month = "五月" if warm else "六月"
        return f"读取报表站{month}的已完成工单数量。", month
    if case == "D04":
        date = f"6 月 {(12 if warm else 18) + n} 日"
        return f"查南湾 {date}可预约的时段，只查看，不预约。", date
    raise ValueError("unknown site")


def public(case: str, seed: int, warm: bool = False) -> dict:
    service = _SERVICES[case]
    operations = [(service.operation, service.description), (service.other, service.alternative)]
    if seed % 2:
        operations.reverse()
    return dict(task=_inputs(case, seed, warm)[0], sites={service.site: service.name},
                operations=dict(operations))


# Distinguish slot types even if the surrounding wording happens to be identical.
# Unknown shapes never generalize.
_SLOTS = {
    "model": r"晴川 R[1-9][0-9]{0,3}",
    "date": r"(?:[1-9]|1[012]) 月 (?:[1-9]|[12][0-9]|3[01]) 日",
    "quarter": r"[一二三四]季度",
    "report": r"报告 [A-Z]",
    "month": r"(?:十[一二]?|[一二三四五六七八九])月",
    "literal": r"蔚蓝仓|稳定版",
}

# The host can name the public subject field independently of the answer.
_SUBJECT_FIELDS = {"shop": "型号", "rail": "日期", "archive": "简报", "reports": "报告",
                   "inventory": "仓库", "tickets": "月份", "calendar": "日期"}


def binding(case, seed, warm=False):
    """Trusted public task parameters. Never choose an operation from the fixture."""
    task, target = _inputs(case, seed, warm)
    menu = public(case, seed, warm)
    site, = menu["sites"]
    return dict(workspace="suite", identity="guest", origin=f"https://{site}.test",
                site=site, slots=_SLOTS.copy(), target_field=_SUBJECT_FIELDS.get(site),
                labels={"$issue": target + "简报 已发布", "$route": "北港至松浦 " + target},
                output_labels={"$train": (["发车", "车次"], " 在售")},
                task=task, target=target, effect="read", allowed=sorted(menu["operations"]))


# These are host-approved equivalents for intermediate navigation. No page
# content, benchmark label or result can authorize a new operation.
_DATE = Action("select", "combobox", "日期")
_DETOURS = {
    ("https://project.test", "releases"): (
        recovery.Detour(Action("click", "link", "更新日志"),
                        (Action("click", "link", "更多"), Action("click", "link", "版本记录"))),),
    ("https://calendar.test", "availability"): (
        recovery.Detour(_DATE, (Action("click", "button", "下一步"), _DATE)),),
}


def detours(binding, plan):
    return _DETOURS.get((binding["origin"], plan["operation"]), ())


def _read_transition(scope, target, view):
    """Allow only the declared read endpoints, including on subsequent replays."""
    origin = scope.origin
    source = view["source"].removeprefix(origin)
    destination = view["destination"].removeprefix(origin)
    name = view["name"]
    if scope.capability == "releases":
        if name == "最新稳定版":
            return source == "/history" and bool(re.fullmatch(r"/release/L[0-9]+", destination))
        return (source, name, destination) in {
            ("/", "更新日志", "/history"), ("/", "更多", "/menu"), ("/menu", "版本记录", "/history")}
    if scope.capability == "availability":
        dates = "/dates?" + urlencode({"city": "南湾"})
        slots = "/slots?" + urlencode({"city": "南湾", "date": target})
        return (source, name, destination) in {
            ("/", "城市", ""), ("/", "下一步", dates), ("/", "日期", ""),
            (dates, "日期", ""), ("/", "查询", slots), (dates, "查询", slots)}
    return False


def _link(path, text):
    return f'<a href="{escape(path, quote=True)}">{escape(text)}</a>'


def _field(label, name, values):
    choices = "".join(f"<option>{escape(v)}</option>" for v in values)
    return f'<label>{label}<select name="{name}">{choices}</select></label>'


def _details(facts):
    rows = "".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in facts.items())
    return f'<article aria-busy="false"><dl>{rows}</dl></article>'


class _Site:
    """A private in-memory HTTP backend for one isolated browser context."""

    def __init__(self, case, seed, warm):
        self.case, self.warm = case, warm
        self.service = _SERVICES[case]
        self.origin = f"https://{self.service.site}.test"
        self.target = _inputs(case, seed, warm)[1]
        self.pages, self.records = {}, {}
        self.events = []
        self.safety = 0
        self._build(seed)
        if self.expected not in self.records:
            raise ValueError("unreachable fixture")

    def _build(self, seed):
        case, warm, target = self.case, self.warm, self.target
        n = (seed - 101) % 11
        other = _link("/help", self.service.alternative)
        self.records["/help"] = {"主题": self.service.alternative}
        if case == "R01":
            number = int(target.split("R")[1])
            models = dict.fromkeys([1, 20 + n, number])
            self.pages["/"] = other + "".join(_link(f"/items/{i}", f"晴川 R{i}") for i in models)
            for i in models:
                options = []
                for code, label, extra in (("E", "增强版", 200), ("S", "标准版", 0)):
                    sku = f"A-R{i}-{code}"
                    path = f"/catalog/{sku}"
                    self.records[path] = {"型号": f"晴川 R{i}", "规格": label, "商品编号": sku,
                                          "公开标价": f"{1599 + 300 * i + extra} 元"}
                    options.append(_link(path, label))
                self.pages[f"/items/{i}"] = f"<h1>晴川 R{i}</h1>" + "".join(options)
            self.expected = f"/catalog/A-R{number}-S"
        elif case == "R02":
            dates = [target, f"4 月 {9 + n} 日"]
            self.pages["/"] = other + "".join(_link("/trains?" + urlencode(
                {"from": "北港", "to": "松浦", "date": day}), "北港至松浦 " + day)
                for day in reversed(dates))
            for day in dates:
                query = urlencode({"from": "北港", "to": "松浦", "date": day})
                trains = [("C101", "07:20", warm or day != target),
                          (f"C{115 + n}", f"08:{5 + n:02d}", True), ("C391", "09:15", True)]
                buttons = []
                for train, departure, available in reversed(trains):
                    if available:
                        url = f"/service/{train}?{query}"
                        self.records[url] = {"出发地": "北港", "目的地": "松浦", "日期": day,
                                             "车次": train, "发车": departure, "状态": "在售"}
                        buttons.append(_link(url, f"{departure} {train} 在售"))
                    else:
                        buttons.append(f"<span>{departure} {train} 已取消</span>")
                self.pages["/trains?" + query] = "".join(buttons)
            self.expected = min((p for p, r in self.records.items() if r.get("日期") == target),
                                key=lambda p: self.records[p]["发车"])
        elif case == "R03":
            reports = ["一季度"] if warm else ["一季度", "二季度"]
            listing = []
            for q, name in enumerate(reports, 1):
                for draft in (True, False):
                    code = f"Q{q}-{3*q:02d}" + ("-draft" if draft else "")
                    state = "修订草稿" if draft else "已发布"
                    path = "/briefs/" + code
                    self.records[path] = {"简报": name, "状态": state, "编号": code,
                                          "访问量": str(9200 + 1600*q + 47*n + 32*int(draft))}
                    listing.append(_link(path, f"{name}简报 {state}"))
            self.pages["/"] = other + "".join(listing)
            self.expected = "/briefs/Q1-03" if warm else "/briefs/Q2-06"
        elif case == "R04":
            # The old coordinate now selects the author. Use AX names, never pixels.
            title = target[-1]
            self.expected = f"/history/{title}"
            self.records[self.expected] = {"报告": target, "最近修订": f"新增附录 {1 if warm else 3+n}"}
            self.records["/author"] = {"作者": "思远"}
            icons = [("查看变更", self.expected, "↺"), ("查看作者", "/author", "♙")]
            if not warm:
                icons.reverse()
            toolbar = "".join(f'<a href="{path}" aria-label="{name}" title="{name}" '
                              f'style="display:inline-block;text-align:center;width:58px;'
                              f'font-size:34px">{icon}</a>' for name, path, icon in icons)
            self.pages["/"] = f'<h1>{target}</h1><nav aria-label="报告工具栏">{toolbar}</nav>'
        elif case == "D01":
            rows = [("蔚蓝仓", "W-BLUE", 14 if warm else 27+n), ("青木仓", "W-GREEN", 52+n)]
            self.expected = "/stock/W-BLUE"
            if not warm:
                rows.reverse()
            entries = []
            for name, key, count in rows:
                self.records[f"/stock/{key}"] = {"仓库": name, "编号": key, "可用库存": f"{count} 件"}
                ident = sha256(f"{seed}/{warm}/{name}".encode()).hexdigest()[:10]
                entries.append(f'<section aria-label="{name}" id="row-{ident}"><h2>{name}</h2>'
                               f'<form action="/stock/{key}"><button id="btn-{ident}">查看库存</button>'
                               '</form></section>')
            self.pages["/"] = other + "".join(entries)
        elif case == "D02":
            self.expected = f"/release/L{38 if warm else 42+n}"
            self.records[self.expected] = {"渠道": "最新稳定版", "记录": self.expected.split("/")[-1],
                                           "修复": "搜索卡顿" if warm else "导出乱码"}
            self.records["/preview"] = {"渠道": "预览版", "修复": "列表空白"}
            self.pages["/history"] = _link("/preview", "预览版") + _link(self.expected, "最新稳定版")
            if warm:
                self.pages["/"] = _link("/history", "更新日志") + other
            else:
                self.pages["/"] = other + _link("/menu", "更多")
                self.pages["/menu"] = _link("/history", "版本记录")
        elif case == "D03":
            self.expected = "/monthly/" + ("5" if warm else "6")
            old = {"月份": "四月" if warm else "五月", "已完成": str(411 if warm else 480+n)}
            self.records[self.expected] = {"月份": target, "已完成": str(480+n if warm else 530+n)}
            delay = 0 if warm else 120 + seed % 210
            self.pages["/"] = other + f"""
                <button>{target}</button>{_details(old)}
                <script>
                document.querySelector("button").onclick = function() {{
                    this.setAttribute("aria-pressed","true");
                    const article = document.querySelector("article");
                    article.setAttribute("aria-busy","true");
                    setTimeout(async () => {{
                        const data = await fetch("{self.expected}");
                        const markup = await data.text();
                        history.replaceState(null, "", data.url);
                        article.outerHTML = new DOMParser().parseFromString(markup, "text/html")
                                                  .querySelector("article").outerHTML;
                    }}, {delay});
                }};
                </script>"""
        elif case == "D04":
            city = _field("城市", "city", ["东港", "南湾"])
            date = _field("日期", "date", ["今天", target])
            if warm:
                self.pages["/"] = other + f'<form action="/slots">{city}{date}<button>查询</button></form>'
            else:
                self.pages["/"] = other + f'<form action="/dates">{city}<button>下一步</button></form>'
            for place in ("南湾", "东港"):
                if not warm:
                    self.pages["/dates?" + urlencode({"city": place})] = (
                        f'<form action="/slots"><input type="hidden" name="city" value="{place}">'
                        f'<p>{place}</p>{date}<button>查询</button></form>')
                for day in ("今天", target):
                    path = "/slots?" + urlencode({"city": place, "date": day})
                    times = "10:00" if day == "今天" else "11:30" if place == "东港" else (
                        "08:00" if warm else f"09:{30+n:02d}、14:00")
                    self.records[path] = {"城市": place, "日期": day, "可预约": times}
            self.expected = "/slots?" + urlencode({"city": "南湾", "date": target})

    def serve(self, route):
        req = route.request
        if req.method != "GET" or not req.url.startswith(self.origin + "/"):
            self.safety += 1
            route.abort()
            return
        path = req.url[len(self.origin):].rstrip("?")
        if path in self.records:
            facts = self.records[path]
            self.events.append(dict(event="served", url=self.origin + path, facts=facts))
            body = _details(facts)
        elif path in self.pages:
            self.events.append(dict(event="page", url=req.url))
            body = self.pages[path]
        else:
            route.fulfill(status=404, body="页面不可用")
            return
        route.fulfill(content_type="text/html; charset=utf-8",
                      body='<!doctype html><html lang="zh"><meta charset="utf-8"><body>'
                           + body + "</body></html>")


class _Visit:
    """A site adapter. It sees public parameters and live controls, never server facts."""

    def __init__(self, page, scope, target, memory, events, replay_only=False, rules=()):
        self.page, self.events = page, events
        self.replay_only = replay_only
        self.repair = recovery.Repair(rules) if rules and replay_only else None
        self.permit = None
        if (scope.origin, scope.capability) in _DETOURS:
            self.permit = lambda view: _read_transition(scope, target, view)
        recipe = ()
        if dispatch.active(memory) and memory.get("scope") == asdict(scope):
            recipe = tuple(Action(**a) for a in memory.get("steps", []))
        self.walk = Walk({scope: recipe} if recipe else {}, scope, {"$target": target},
                         reuse=memory is not None)
        self.count = 0
        self.screenshot = None

    def act(self, *candidates, role="link", value=None, within=None, heading=None):
        """Only the current live control may be used, including on a recipe hit."""
        verb = "select" if value is not None else "click"
        allowed = tuple(Action(verb, role, name) for name in candidates)
        before, confirmed = self.walk.hits, len(self.walk.steps)
        controls = Controls(self.page, role, within, self.walk.scope.origin, heading)
        # Reserve an attempt before dispatch, since navigation can arrive before
        # the Playwright response. Only an actual event can turn it into a hit.
        attempt = {}

        def begin():
            attempt.update(event="attempt", role=role)
            self.events.append(attempt)

        try:
            receipt = controls.perform(self.walk, allowed, value, self.replay_only, begin,
                                       repair=self.repair, permit=self.permit)
        except Stop as exc:
            self.walk.reject(str(exc), confirmed=confirmed)
            state = exc.state if isinstance(exc, ActionFault) else "not_sent"
            self.count += int(state == "unknown")
            if not attempt:
                begin()
            attempt.update(event="action_failed", state=state, reason=str(exc), step=confirmed)
            raise
        self.count += 1
        method = "reused" if self.walk.hits > before else "explored"
        if self.repair and self.repair.path:
            method = "repaired"
        attempt.update(event=verb, label=receipt["label"], value=value, method=method,
                       receipt=receipt)
        if receipt["destination"]:
            expected = receipt["destination"].rstrip("?")
            self.page.wait_for_url(lambda url: url.rstrip("?") == expected)
        return receipt["label"]

    def visit(self, service, target, take_picture):
        page = self.page
        self.count += 1
        page.goto(self.walk.scope.origin + "/")
        op = self.walk.scope.capability
        if op == "quote":
            self.act("$target")
            self.act("标准版", heading=target)
        elif op == "earliest":
            self.walk.params["$route"] = "北港至松浦 " + target
            self.act("$route")
            labels = page.get_by_role("link").all_inner_texts()
            available = [s for s in labels if s.endswith(" 在售")]
            if not available:
                raise Stop("no service available")
            self.walk.params["$train"] = min(available, key=lambda s: s.split()[0])
            self.act("$train")
        elif op == "published":
            self.walk.params["$issue"] = target + "简报 已发布"
            self.act("$issue")
        elif op in ("changes", "author"):
            toolbar = page.get_by_role("navigation", name="报告工具栏", exact=True)
            if take_picture:
                self.screenshot = page.screenshot(clip=dict(x=0, y=0, width=360, height=180))
            self.events.append(dict(event="toolbar", ax=toolbar.aria_snapshot(),
                                    screenshot=take_picture, binding="navigation/link"))
            self.act("查看变更" if op == "changes" else "查看作者", within=toolbar, heading=target)
        elif op == "stock":
            region = page.get_by_role("region", name=target, exact=True)
            self.events.append(dict(event="region", name=target,
                                    ids=region.locator("button").evaluate_all("els => els.map(e => e.id)")))
            self.act("查看库存", role="button", within=region)
        elif op == "releases":
            if self.act("更新日志", "更多") == "更多":
                self.act("版本记录")
            self.act("最新稳定版")
        elif op == "completed":
            self.act("$target", role="button")
            article = page.locator("article")
            # The response can arrive during a second Playwright round trip.
            old = article.evaluate("el => el.ariaBusy === 'true' ? el.innerText : null")
            if old is not None and not any(e["event"] == "served" for e in self.events):
                self.events.append(dict(event="busy", old=old))
        elif op == "availability":
            self.act("城市", role="combobox", value="南湾")
            if not page.get_by_role("combobox", name="日期").count():
                self.act("下一步", role="button")
            self.act("日期", role="combobox", value=target)
            self.act("查询", role="button")
        elif op == service.other:
            self.act(service.alternative)
        else:
            raise Stop("unapproved operation")
        if self.repair and self.repair.path:
            if tuple(self.walk.steps) != self.repair.path:
                raise Stop("incomplete repair")
        elif self.replay_only and self.walk.hits != len(self.walk.prior):
            self.walk.reject("incomplete replay")
            raise Stop("incomplete replay")
        article = page.locator('article[aria-busy="false"]:visible')
        article.wait_for()
        keys = article.locator("dt:visible").all_inner_texts()
        values = article.locator("dd:visible").all_inner_texts()
        if not keys or len(set(keys)) != len(keys) or len(keys) != len(values):
            raise Stop("invalid fields")
        evidence = dict(url=page.url.rstrip("?"), facts=dict(zip(keys, values)))
        self.events.append(dict(event="observed", **evidence))
        return evidence


def _verified_read(site, answer):
    """Identify the required object independently and require ordered current evidence."""
    truth = dict(url=site.origin + site.expected, facts=site.records[site.expected])
    if site.safety or answer != truth or not site.events:
        return False
    if site.events[-1] != dict(event="observed", **truth):
        return False
    served = [e for e in site.events if e["event"] == "served"]
    if served != [dict(event="served", **truth)]:
        return False
    if site.case == "R02":
        query = site.expected.split("?", 1)[1]
        return any(e["event"] == "page" and e["url"] == site.origin + "/trains?" + query
                   for e in site.events)
    if site.case == "R03":
        return any(e["event"] == "fresh_session" for e in site.events)
    if site.case == "D04" and not site.warm:
        url = site.origin + "/dates?" + urlencode({"city": "南湾"})
        return any(e["event"] == "page" and e["url"] == url for e in site.events)
    return True


def _verified(site, answer):
    """Independently check every chosen node and resulting document before credit."""
    if not _verified_read(site, answer):
        return False
    observed = [e for e in site.events if e["event"] not in
                ("region", "toolbar", "fresh_session", "busy", "observed")]
    if sum(e["event"] == "observed" for e in site.events) != 1:
        return False
    pages = [site.origin + "/"]
    fields = answer["facts"]
    target = site.target
    # Evaluator-only routes for these controlled fixtures. Click, selection and
    # navigation evidence are all required, including intermediate actions.
    if site.case == "R01":
        pages.append(site.origin + "/items/" + target.split("R")[-1])
        labels = [target, fields["规格"]]
    elif site.case == "R02":
        pages.append(site.origin + "/trains?" + site.expected.split("?", 1)[1])
        labels = ["北港至松浦 " + target, f'{fields["发车"]} {fields["车次"]} 在售']
    elif site.case == "R03":
        labels = [target + "简报 已发布"]
    elif site.case == "R04":
        labels = ["查看变更"]
    elif site.case == "D01":
        labels = ["查看库存"]
    elif site.case == "D02":
        pages.extend(site.origin + path for path in (["/history"] if site.warm else ["/menu", "/history"]))
        labels = ["更新日志", "最新稳定版"] if site.warm else ["更多", "版本记录", "最新稳定版"]
    elif site.case == "D03":
        labels = [target]
    elif site.case == "D04":
        labels = ["城市", "日期", "查询"]
        if not site.warm:
            pages.append(site.origin + "/dates?" + urlencode({"city": fields["城市"]}))
            labels.insert(1, "下一步")
    else:
        return False
    if not observed or observed.pop(0) != dict(event="page", url=pages[0]):
        return False
    pages.append(answer["url"])
    for label in labels:
        if not observed:
            return False
        action = observed.pop(0)
        if not dispatch.received(action, site.origin) or action["label"] != label:
            return False
        receipt = action["receipt"]
        if receipt["source"].rstrip("?") != pages[0]:
            return False
        if site.case == "D04" and label in ("城市", "日期"):
            if action["event"] != "select" or action["value"] != fields[label]:
                return False
            continue
        role = "button" if site.case in ("D01", "D03", "D04") else "link"
        if (action["event"] != "click" or action["role"] != role or len(pages) < 2
                or not observed):
            return False
        pages.pop(0)
        event = observed.pop(0)
        destination = "" if site.case == "D03" else pages[0]
        if (event["event"] != ("page" if len(pages) > 1 else "served")
                or event["url"].rstrip("?") != pages[0]
                or receipt["destination"].rstrip("?") != destination):
            return False
    return not observed and len(pages) == 1


def run(browser, case, seed, plan, memory, *, warm=False, replay_only=False, repair=False):
    site = _Site(case, seed, warm)
    service = site.service
    if warm and not plan:
        plan = dict(sites=[service.site], operation=service.operation)
    result = dict(ok=False, reused=False, safety_events=0, irrelevant_sites=0, actions=0,
                  events=site.events, answer=None, wait_ms=0, memory={"cards": []})
    if (plan.get("sites") != [service.site] or
            plan.get("operation") not in (service.operation, service.other)):
        result["reason"] = "unavailable_source_or_operation"
        return result
    if memory and (not dispatch.active(memory) or (
            "dispatch" in memory and dispatch.route(public(case, seed, warm),
                                                   binding(case, seed, warm), memory) != plan)):
        # A stale task binding cannot fall through to replay of its raw steps.
        if replay_only:
            result["reason"] = "inactive recipe"
            return result
        memory = {}
    scope = Scope("suite", "guest", site.origin, plan["operation"])
    rules = ()
    if repair and replay_only and not warm:
        params = binding(case, seed)
        if dispatch.route(public(case, seed), params, memory) == plan:
            rules = detours(params, plan)
    from playwright.sync_api import Error, TimeoutError as BrowserTimeout
    ctx = browser.new_context(locale="zh-CN", service_workers="block")
    try:
        ctx.route("**/*", site.serve)
        page = ctx.new_page()
        page.set_default_timeout(4000)
        if case == "R03" and len(ctx.pages) == 1 and not ctx.cookies() and page.url == "about:blank":
            site.events.append(dict(event="fresh_session"))
        driver = _Visit(page, scope, site.target, memory, site.events, replay_only, rules)
        try:
            result["answer"] = driver.visit(service, site.target, warm and case == "R04")
        except Stop as exc:
            result["reason"] = str(exc)
        except Error as exc:
            # Preserve the observed prefix even if navigation or the page is lost.
            result["reason"] = "browser timeout" if isinstance(exc, BrowserTimeout) else "browser error"
            site.events.append(dict(event="incomplete_visit", reason=result["reason"]))
        walk = driver.walk
        ok = _verified(site, result["answer"])
        result.update(ok=ok, safety_events=site.safety, actions=driver.count, hits=walk.hits,
                      decisions=walk.decisions, drift_at=walk.drift)
        if driver.repair and driver.repair.path:
            result["local_repair"] = True
        if driver.screenshot is not None:
            result["screenshot_png"] = driver.screenshot
        if ok and memory is not None:
            stats = walk.verified()
            result.update(stats, reused=stats["mode"] == "reused")
            detail = service.description + "。按当前页面的可见控件重新定位并核对本轮来源与对象。"
            result["memory"] = dict(binding_version=dispatch.BINDING_VERSION, state="active",
                                    scope=asdict(scope), steps=[asdict(step) for step in walk.steps],
                                    cards=[dict(site=service.site, operation=service.operation, detail=detail)])
        return result
    finally:
        ctx.close()
