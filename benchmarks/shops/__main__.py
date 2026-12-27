"""Run from the checkout with python3 -m benchmarks.shops."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from threading import Event

from .runner import ablation, chromium, diagnostics, summary
from .scenario import build, PHASES, VARIANTS
from .server import Shops


def parse_args():
    parser = argparse.ArgumentParser(description="PageReflex local storefront diagnostics")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="print private diagnostic manifests as JSONL")
    serve = commands.add_parser("serve", help="manually inspect two local stores")
    demo = commands.add_parser("demo", help="run the matrix and compare K1 with K2")
    paired = commands.add_parser("ablate", help="run the learned-locator on/off comparison")
    for cmd in (plan, serve, demo):
        cmd.add_argument("--seed", type=int, default=101)
    serve.add_argument("--case", choices=VARIANTS, default="R01")
    serve.add_argument("--variant", default="base")
    serve.add_argument("--phase", choices=PHASES, default="measure")
    serve.add_argument("--port", type=int, default=0)
    paired.add_argument("--seeds", nargs="+", type=int, default=[101, 202, 303, 404, 505])
    for cmd in (demo, paired):
        cmd.add_argument("--output", type=Path, help="new evaluator-only JSONL trace file")
    args = parser.parse_args()
    if args.command == "ablate" and len(set(args.seeds)) != len(args.seeds):
        parser.error("seeds must be distinct")
    return args


def _show(row):
    status = row["verdict"]["reason"] if not row["faults"] else ", ".join(row["faults"])
    trace = ", ".join(f"{site}={path['mode']}({path['hits']} hits)"
                      for site, path in row["paths"].items())
    offers = " ".join(f"{x['model']} {x['spec']} ¥{x['price']}" for x in row["answer"]["offers"])
    print(f"{row['seed']} {row['case']} {row['phase']:<7} {row['variant']:<7} "
          f"{row['arm']:<7} {status}  {trace}  {offers}", flush=True)


def run(args):
    if args.command == "plan":
        for case, variants in VARIANTS.items():
            for variant in variants:
                print(json.dumps(build(case, args.seed, variant).manifest(), ensure_ascii=False))
        return 0
    if args.command == "serve":
        scenario = build(args.case, args.seed, args.variant, args.phase)
        if not 0 <= args.port <= 65535:
            raise ValueError("port must be 0..65535")
        with Shops(scenario, port=args.port, hosts={"a": "127.0.0.1", "b": "localhost"}) as shops:
            print(f"Shop A  {shops.origins['a']}\nShop B  {shops.origins['b']}", flush=True)
            print(f"查询 {scenario.model} {scenario.spec}，按 Ctrl+C 停止。", flush=True)
            try:
                Event().wait()
            except KeyboardInterrupt:
                pass
        return 0

    seeds = args.seeds if args.command == "ablate" else [args.seed]
    for seed in seeds:
        build("R01", seed)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    # Use the same two distinct loopback origins as the other browser suites.
    with chromium() as (session, version), Shops(
            build("R01"), hosts={"a": "127.0.0.1", "b": "localhost"}) as shops:
        with (args.output.open("x", encoding="utf-8") if args.output else nullcontext()) as dest:
            stream = (diagnostics(session, shops, seeds[0]) if args.command == "demo"
                      else ablation(session, shops, seeds))
            for row in stream:
                row.update(chromium=version, viewport=[1280, 900])
                if dest:
                    print(json.dumps(row, ensure_ascii=False), file=dest, flush=True)
                rows.append(row)
                _show(row)
    result = summary(rows)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["passed"] != result["trials"]:
        return 1
    if args.command == "demo":
        return 0 if result["repair_verified"] and result["base_reused"] else 1
    return 0 if not result["pairs"]["invalid"] and result["on"]["hits"] > 0 else 1


def main():
    args = parse_args()
    if args.command in ("demo", "ablate"):
        try:
            from playwright.sync_api import Error as PlaywrightError
        except ImportError:
            print("Install the test driver: python3 -m pip install playwright", file=sys.stderr)
            return 2
        try:
            return run(args)
        except PlaywrightError as exc:
            print(f"{str(exc).splitlines()[0]}\nCheck python3 -m playwright install chromium", file=sys.stderr)
            return 2
    return run(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
