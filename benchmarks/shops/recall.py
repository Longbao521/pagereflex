"""Two separate invocations demonstrate local learning and reuse without a model."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pagereflex.paths import Stop

from . import host
from .dream import visit
from .memory import Memory, manage
from .observe import expected_trace, observe
from .scenario import DREAM_TRAIN, build
from .server import Shops


class NoInference:
    calls = elapsed_ms = tokens = 0
    prompt_tokens = completion_tokens = 0
    usage_complete = True
    last_selection = None

    def choose(self, *_):
        raise Stop("no model in this demo")


def learn_second_site(pw, shops, args, memory):
    fixture = build("N02", phase="warm")
    shops.reset(fixture)
    origin = shops.origins["b"]
    product = next(p for p in fixture.catalog["b"] if p.model == fixture.model)
    expected = next(q for q in product.offers if q.spec == fixture.spec)
    with host.browser(pw, origin, args.driver) as (page, driver):
        def verify(result):
            probe = observe(page, "b", fixture.spec, shops.record)
            offer = result["offer"]
            if not offer or result["model"] != fixture.model or result["url"] != probe["url"]:
                return False
            for field in ("sku", "version", "price", "spec"):
                if offer[field] != getattr(expected, field) or probe[field] != offer[field]:
                    return False
            return (probe["model"] == fixture.model and probe["selected"] == [fixture.spec]
                    and probe["trace"] == expected_trace("选择规格", fixture.spec)
                    and sum(e["event"] == "quote_requested" for e in shops.events) == 1
                    and any(e["event"] == "quote_served" and e["site"] == "b"
                            and e["id"] == product.id and e["sku"] == expected.sku
                            and e["version"] == expected.version for e in shops.events))

        host.run(args.binary, page, driver, fixture.model, fixture.spec, None, memory.policy,
                 NoInference(), memory=memory, verify=verify)


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("learn", "reuse"))
    parser.add_argument("--driver", choices=("agent-browser", "cdp"), default="agent-browser")
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--port", type=int, default=17381)
    args = parser.parse_args()
    args.model = "disabled"
    if args.phase == "reuse" and not args.db.is_file():
        parser.error("run learn first with the same database and port")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    stages = DREAM_TRAIN if args.phase == "learn" else ("known", "new")
    hosts = {"a": "127.0.0.1", "b": "localhost"}
    with sync_playwright() as pw, Shops(build("R01"), port=args.port, hosts=hosts) as shops:
        scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                     capability="public-quote")
        # Opt in only for the reuse demonstration. Production policy remains exact.
        policy = "exact" if args.phase == "learn" else "dream"
        with Memory(args.binary, args.db, policy) as memory:
            for stage in stages:
                row = visit(pw, shops, args, 101, stage, memory, NoInference())
                print(stage, row["route"], row["reason"], row["observed"])
                if not row["ok"] or (args.phase == "reuse" and row["route"] not in ("dream", "exact")):
                    raise RuntimeError("expected verified lookup, check the database and origin")
            if args.phase == "learn":
                learn_second_site(pw, shops, args, memory)
        catalog = manage(args.binary, args.db, "catalog", scope)
        print(json.dumps(dict(offline=memory.offline, catalog=catalog), ensure_ascii=False))
        return int(not catalog["relations"])


if __name__ == "__main__":
    raise SystemExit(main())
