"""Two loopback storefronts. Trial control and traces are never HTTP routes."""
from __future__ import annotations

from copy import deepcopy
from collections.abc import Callable
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import RLock, Thread
from time import monotonic_ns, sleep
from urllib.parse import parse_qs, urlsplit

from . import pages
from .scenario import Offer, Product, Scenario


_STATIC = Path(__file__).with_name("static")
_ASSETS = {"store.css": "text/css", "cards.js": "text/javascript", "offer.js": "text/javascript"}
_HOSTS = {"a": "shop-a.test", "b": "shop-b.test"}


class _Trial:
    """An old request retains its own event log and cannot consume a new fault."""

    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.start = monotonic_ns()
        self.lock = RLock()
        self.events = []
        self.delayed = False

    def record(self, event: dict):
        with self.lock:
            elapsed = (monotonic_ns() - self.start) // 1_000_000
            self.events.append({**deepcopy(event), "elapsed_ms": elapsed})

    def quote(self, site: str, product: Product, offer: Offer) -> dict:
        facts = asdict(offer)
        fields = dict(site=site, id=product.id, **facts)
        scenario = self.scenario
        delay = 0
        with self.lock:
            if (not self.delayed and scenario.delay_ms and site == "a" and
                    product.model == scenario.model and offer.spec == scenario.spec):
                self.delayed = True
                delay = scenario.delay_ms
            self.record(dict(event="quote_requested", applied_ms=delay, **fields))
        # Do not block competing requests, observations or the next trial.
        start = monotonic_ns()
        if delay:
            sleep(delay / 1000)
        elapsed = (monotonic_ns() - start) // 1_000_000
        self.record(dict(event="quote_served", applied_ms=delay, actual_ms=elapsed, **fields))
        return facts


def _search(items: tuple[Product, ...], query: str, related: bool) -> tuple[Product, ...]:
    term = "".join(query.split()).casefold()
    matching = tuple(p for p in items if term in p.model.replace(" ", "").casefold())
    if related:
        # A keeps its merchandising order, even for an exact-model search.
        brands = {p.model.split()[0] for p in matching}
        return tuple(p for p in items if p.model.split()[0] in brands)
    return matching


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def __init__(self, request, address, server, trial, sites, portal):
        self.trial = trial
        self.sites = sites
        self.portal = portal
        super().__init__(request, address, server)

    def log_message(self, *args):
        pass  # Query strings are not evaluator evidence.

    def _reply(self, body: str, mime: str = "text/plain", status: int = 200):
        data = body.encode("utf-8")
        self.send_response_only(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; "
                         "form-action 'self'; frame-ancestors 'none'; object-src 'none'")
        if status == 405:
            self.send_header("Allow", "GET")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, value):
        self._reply(json.dumps(value, ensure_ascii=False), "application/json")

    def send_error(self, code, message=None, explain=None):
        # BaseHTTPRequestHandler uses 501 for unsupported methods.
        self._reply("Request rejected", status=405 if code == 501 else code)

    def do_GET(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0] not in self.sites:
            return self.send_error(421)
        site = self.sites[hosts[0]]
        try:
            url = urlsplit(self.path)
            params = parse_qs(url.query, keep_blank_values=True, max_num_fields=4, errors="strict")
        except ValueError:
            return self.send_error(400)
        if url.scheme or url.netloc or any(len(values) != 1 for values in params.values()):
            return self.send_error(400)
        path = url.path
        asset = path.removeprefix("/static/")
        if path.startswith("/static/") and asset in _ASSETS:
            return self._reply((_STATIC / asset).read_text(encoding="utf-8"), _ASSETS[asset])

        scenario = self.trial.scenario
        if self.portal is not None and path.startswith("/browse/"):
            body = self.portal(scenario, site, path, params, self.trial.record)
            if body is None:
                return self.send_error(404)
            return self._reply(body, "text/html")
        items = scenario.catalog[site]
        query = params.get("q", [""])[0][:80]
        if path == "/":
            products = _search(items, query, site == "a")
            page = 1
            if site == "a" and query and scenario.page_size and "page" in params:
                raw = params["page"][0]
                if not raw.isascii() or not raw.isdecimal() or len(raw) > len(str(len(products))):
                    return self.send_error(400)
                page = int(raw)
                if page < 1 or (page - 1) * scenario.page_size >= len(products):
                    return self.send_error(400)
            return self._reply(pages.index(site, scenario, query, products, page), "text/html")
        if site == "b" and path == "/api/search":
            results = _search(items, query, False)
            return self._json([dict(id=p.id, model=p.model) for p in results])

        route, _, key = path.rpartition("/")
        item = next((p for p in items if p.id == key), None)
        if item is None:
            return self.send_error(404)
        if site == "a" and route == "/product":
            return self._reply(pages.detail(scenario, item), "text/html")
        if site == "b" and route == "/api/product":
            unavailable = []
            if "M08" in scenario.variant and all(o.spec != "256 GB" for o in item.offers):
                unavailable.append("256 GB")
            self.trial.record(dict(event="product_served", site=site, id=item.id, model=item.model))
            return self._json(dict(**asdict(item), unavailable=unavailable))
        if route == "/api/quote":
            spec = params.get("spec", [""])[0]
            offer = next((o for o in item.offers if o.spec == spec), None)
            if offer:
                return self._json(self.trial.quote(site, item, offer))
        self.send_error(404)


class Shops:
    """Use a context manager, closing each browser context before reset()."""

    def __init__(self, scenario: Scenario, port: int = 0, hosts: dict[str, str] | None = None,
                 *, portal: Callable | None = None):
        hosts = _HOSTS if hosts is None else hosts
        if set(hosts) != {"a", "b"} or len({h.lower() for h in hosts.values()}) != 2:
            raise ValueError("two distinct hosts are required")
        self._portal = portal
        self.reset(scenario)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handle)
        self.port = self._server.server_port
        self._sites = {f"{host}:{self.port}": site for site, host in hosts.items()}
        self.origins = {site: f"http://{addr}" for addr, site in self._sites.items()}
        self._worker = Thread(target=self._server.serve_forever, args=(0.05,), daemon=True)

    def _handle(self, request, address, server):
        try:
            _Handler(request, address, server, self._trial, self._sites, self._portal)
        except ConnectionError:
            pass  # The browser may close while a quote is still pending.

    def reset(self, scenario: Scenario):
        self._trial = _Trial(scenario)

    @property
    def events(self) -> list[dict]:
        trial = self._trial
        with trial.lock:
            return deepcopy(trial.events)

    @property
    def record(self) -> Callable[[dict], None]:
        """Bind browser callbacks to the trial in which they were registered."""
        return self._trial.record

    def __enter__(self):
        self._worker.start()
        return self

    def __exit__(self, *args):
        self._server.shutdown()
        self._server.server_close()
        self._worker.join()
