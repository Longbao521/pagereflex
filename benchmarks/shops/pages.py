"""Public storefronts. Serve only customer-visible data and ordinary controls."""
from __future__ import annotations

from html import escape
from urllib.parse import quote

from .scenario import DREAM_LABELS, Product, Scenario


def _shell(site: str, scenario: Scenario, query: str, title: str, main: str) -> str:
    a = site == "a"
    name = "商店甲" if a else "商店乙"
    field = escape(scenario.input_id) if a else "keyword"
    search = (f'<input type="search" id="{field}" name="q" value="{escape(query)}" '
              'placeholder="输入品牌或型号" maxlength="80">')
    if a and "M04" in scenario.variant:
        search = f'<div class="field">{search}</div>'
    layout = "lower" if a and "M02" in scenario.variant else ""
    script = '' if a else '<script defer src="/static/cards.js"></script>'
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{escape(title)} · {name}</title>
  <link rel="stylesheet" href="/static/store.css">
  <script defer src="/static/offer.js"></script>{script}
</head>
<body class="{site}">
  <header class="{layout}">
    <a class="brand" href="/"><i aria-hidden="true"></i>{name}</a>
    <form role="search" action="/" method="get">
      <label for="{field}" class="sr">搜索商品</label>
      {search}<button type="submit">搜索</button>
    </form>
  </header>
  <main>{main}</main>
</body>
</html>"""


def _finish(model: str) -> str:
    if "星河" in model:
        return "ice"
    return "sand" if model.endswith("1") else ""


def _panel(scenario: Scenario, product: Product | None = None) -> str:
    """B fills the empty panel when a customer opens a product card."""
    current = product.offers[0] if product else None
    button = "切换版本" if product and "M05" in scenario.variant else "选择规格"
    shipping = "查看配送"
    if product and scenario.dream_stage is not None:
        button, shipping = DREAM_LABELS[scenario.dream_stage]
    delivery = ('<button class="delivery" aria-expanded="false" aria-controls="shipping">'
                f'{shipping}</button>'
                '<p id="shipping" role="region" aria-label="配送信息" hidden>现货商品预计两日内发货。</p>'
                ) if product and shipping else ""
    step = '<button class="capacity" id="capacity" aria-controls="options" hidden>选择容量</button>' if (
        not product and "M06" in scenario.variant) else ""
    controls = "capacity" if step else "options"
    options = "".join(
        f'<button aria-pressed="{str(item == current).lower()}">{escape(item.spec)}</button>'
        for item in product.offers
    ) if product else ""
    return f"""
    <output aria-label="当前报价" aria-busy="false">
      <span class="line">公开标价 · <span class="spec">{escape(current.spec) if current else ""}</span></span>
      <strong>¥ <span class="amount">{current.price if current else ""}</span></strong>
      <span class="line">货号 <span class="sku">{escape(current.sku) if current else ""}</span>
      · 版本 <span class="version">{escape(current.version) if current else ""}</span></span>
    </output>
    {delivery if scenario.delivery_first is True else ""}
    <button class="choose" aria-expanded="false" aria-controls="{controls}">{button}</button>
    {delivery if scenario.delivery_first is False else ""}
    {step}
    <div id="options" role="group" aria-label="在售规格" hidden>{options}</div>
    <p class="notice" role="alert"></p>"""


def index(site: str, scenario: Scenario, query: str, products: tuple[Product, ...],
          page: int = 1) -> str:
    if site == "b":
        return _shell(site, scenario, query, "现货速查", f"""
  <h1>现货速查</h1>
  <p class="hint">打开商品卡片，查看当前可选容量与价格。</p>
  <p id="progress" role="status"></p>
  <section class="cards" aria-label="商品列表"></section>
  <dialog aria-labelledby="name">
    <button class="close" aria-label="关闭">×</button>
    <h2 id="name"></h2>
    <p class="hint">128 GB / 256 GB</p>
    <section class="panel">{_panel(scenario)}</section>
  </dialog>""")

    total = len(products)
    navigation = ""
    if query and scenario.page_size:
        end = page * scenario.page_size
        products = products[end - scenario.page_size:end]
        if end < total:
            navigation = f"""
    <form action="/" method="get" aria-label="搜索结果分页">
      <input type="hidden" name="q" value="{escape(query)}">
      <input type="hidden" name="page" value="{page + 1}">
      <button type="submit">下一页</button>
    </form>"""
    cards = "".join(f"""
    <a href="/product/{quote(item.id, safe='')}" aria-label="{escape(item.model)}">
      <div class="art {_finish(item.model)}" aria-hidden="true"></div>
      <h2>{escape(item.model)}</h2>
      <span>查看详情 <span aria-hidden="true">↗</span></span>
    </a>""" for item in products)
    if not cards:
        cards = '<p>未找到匹配的商品。<a href="/">查看全部商品</a></p>'
    title = f"“{query}”的搜索结果" if query else "全部手机"
    return _shell(site, scenario, query, title, f"""
    <h1>{escape(title)}</h1>
    <p class="hint">共 {total} 款商品</p>
    <section class="shelf" aria-label="商品列表">{cards}</section>{navigation}""")


def detail(scenario: Scenario, product: Product) -> str:
    return _shell("a", scenario, "", product.model, f"""
    <a class="back" href="/">← 全部手机</a>
    <article>
      <div class="art {_finish(product.model)}" aria-hidden="true"></div>
      <section class="panel" data-product="{escape(product.id)}">
        <h1>{escape(product.model)}</h1>
        {_panel(scenario, product)}
      </section>
    </article>""")
