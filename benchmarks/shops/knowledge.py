"""Show how a live, paginated lookup turns into a scoped wiki card and a compact index."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import host
from .grade import grade
from .memory import Memory, manage
from .observe import observe, search_probe, validate
from .recall import NoInference
from .scenario import paged_fixture
from .server import Shops


def encoded_size(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())


def run(pw, args):
    with Shops(paged_fixture(), port=args.port, hosts={"a": "127.0.0.1", "b": "localhost"}) as shops:
        scope = dict(workspace="shops", identity="guest", origin=shops.origins["a"],
                     capability="public-quote")

        def read(command, **params):
            data = dict(scope=scope, **params) if params else scope
            return manage(args.binary, args.db, command, data)

        def visit(phase, query):
            fixture = paged_fixture(phase=phase)
            shops.reset(fixture)
            resolved = []

            def receive(index):
                # This callback runs on the trusted harness before the first browser action.
                for item in index["groups"]:
                    resolved.append(read("resolve", pointer=item["pointer"])["role"])

            with Memory(args.binary, args.db, query=query, on_context=receive) as memory:
                with host.browser(pw, scope["origin"], args.driver) as (page, driver):
                    search = search_probe(page)

                    def verify(result):
                        probe = observe(page, "a", fixture.spec, shops.record)
                        probe["search"] = search
                        if not result["offer"] or validate(fixture, {"a": probe}, shops.events, {"a": probe}):
                            return False
                        row = dict(site="a", model=result["model"], url=result["url"], **result["offer"])
                        answer = dict(offers=[row], missing=[], compared=False)
                        return grade(fixture, shops.origins, shops.events, answer)["ok"]

                    data = host.run(args.binary, page, driver, fixture.model, fixture.spec,
                                    None, "exact", NoInference(), memory=memory, verify=verify)
                    steps = data["candidate"]["steps"]
                    expected = 1 if phase == "measure" else 2
                    if not data["offer"] or steps.count("next_page") != expected:
                        raise RuntimeError("pagination stopped early")
            return memory.index, resolved

        visit("measure", {})
        index, roles = visit("recheck", {"tag": "next_page", "limit": 1, "budget_bytes": 200})
        if roles != ["pagination"]:
            raise RuntimeError("host did not resolve a pagination pointer")
        wiki, notes, injected = read("wiki"), read("notes"), read("injections")
        if not injected[-1]["acknowledged"] or injected[-1]["index"] != index:
            raise RuntimeError("context receipt mismatch")
        latest = read("evidence", run=notes[-1]["run"])
        if latest["evidence"].get("action_driver") != "cdp":
            raise RuntimeError("unproven action driver")
        card = next(p for p in wiki["pages"] if p["role"] == "pagination")
        if latest["id"] not in card["sources"] or latest["evidence"]["outcome"] != "verified":
            raise RuntimeError("missing evidence")
        if (card["observed"]["min_next"], card["observed"]["max_next"]) != (1, 2):
            raise RuntimeError("lost observed pagination range")
        if "next_page" in notes[-1]["path"]:
            raise RuntimeError("fixed pagination in reusable recipe")
        # Reacquire an up-to-date index after consolidation. Yesterday's pointer has expired.
        current = read("inject", query={"tag": "next_page", "limit": 1, "budget_bytes": 200})
        full = read("resolve", pointer=current["groups"][0]["pointer"])
        if full != card or current == index:
            raise RuntimeError("edition was not refreshed")
        return dict(scope=scope, evidence_run=latest["id"], note=notes[-1], wiki=wiki,
                    injection=current, bytes=dict(evidence=encoded_size(latest), wiki=encoded_size(wiki),
                                                 index=encoded_size(current), expanded_card=encoded_size(full)))


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("target/release/pagereflex"))
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--port", type=int, default=17382)
    parser.add_argument("--driver", choices=("cdp", "agent-browser"), default="cdp")
    args = parser.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        print(json.dumps(run(pw, args), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
