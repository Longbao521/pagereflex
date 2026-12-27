"""Collect the 360 public trials, a paired full-context control and a learning curve."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
from itertools import groupby
import json
import os
from pathlib import Path
import platform
from queue import Empty, Queue
import subprocess
from threading import Event
from time import monotonic

from benchmarks.score import plan, SEEDS
from .codex import Codex, MODEL
from .measure import LIMITS, digest, trial


def blocks():
    for i, ((case, seed), group) in enumerate(groupby(plan(), lambda x: (x["case"], x["seed"]))):
        arms = [row["arm"] for row in group]
        # The extra arm is excluded from the official 360. Keep ABC counterbalanced.
        arms.insert(i % 4, "full")
        yield case, seed, arms


def focused_blocks():
    """Keep the complete R/A and X/B references. Replace the third arm with old C."""
    for case, seed, arms in blocks():
        if case[0] in "RX":
            other = "B" if case[0] == "R" else "A"
            yield case, seed, ["prior" if a == other else a for a in arms if a != "full"]
        elif case[0] in "DN" and seed == SEEDS[0]:
            yield case, seed, ["prior", "C"] if int(case[-1]) % 2 else ["C", "prior"]


def write_once(path, obj):
    payload = json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n"
    tmp = path.with_suffix(".part")
    with tmp.open("w", encoding="utf-8") as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def fingerprint(*, focus=False):
    from importlib.metadata import version
    paths = [*Path("benchmarks/suite").glob("*.py"), *Path("pagereflex").glob("*.py"),
             *map(Path, ["benchmarks/cases.json", "benchmarks/score.py", "benchmarks/learning.py"])]
    return dict(files={str(p): digest(p.read_text()) for p in sorted(paths)},
                model=MODEL, reasoning="low", limits=LIMITS, driver="playwright",
                python=platform.python_version(), playwright=version("playwright"),
                codex=subprocess.check_output(["codex", "--version"], text=True).strip(),
                sequence=list(range(6101, 6111)), schedule=list(focused_blocks() if focus else blocks()))


def load(path):
    return json.loads(path.read_text())


class Recorder:
    def __init__(self, folder, browser, agent, halt):
        self.folder, self.browser, self.agent = folder, browser, agent
        self.halt = halt

    def event(self, data):
        with (self.folder / "events.jsonl").open("a", encoding="utf-8") as stream:
            print(json.dumps(dict(data, key=self.key, utc=datetime.now(timezone.utc).isoformat()),
                             ensure_ascii=False), file=stream, flush=True)
            os.fsync(stream.fileno())

    def take(self, key, case, seed, arm, memory, *, warm=False):
        if self.halt.is_set():
            raise RuntimeError("batch stopped")
        self.key = key
        self.event(dict(kind="begin", case=case, seed=seed, arm=arm, warm=warm))
        row = trial(self.browser, self.agent, case, seed, arm, memory, self.event, warm=warm)
        row.update(attempt=self.folder.name, key=key)
        if row["safety_events"]:
            self.halt.set()
            (self.folder.parents[1] / "SAFETY_STOP").touch()
        write_once(self.folder / (key + ".json"), row)
        self.event(dict(kind="complete", ok=row["ok"], elapsed_ms=row["elapsed_ms"],
                        fault=row["fault"], usage=row["usage"], snapshot=digest(row["memory"])))
        print(self.folder.parent.name, self.folder.name, key, row["ok"], row["elapsed_ms"],
              row["usage"]["totalTokens"], row["fault"], flush=True)
        if row["safety_events"]:
            raise RuntimeError("safety event")
        if not row["usage"]["usage_complete"] or row["fault"] in {
                "disconnected", "rpc_thread/start", "rpc_turn/start", "BrokenPipeError", "unexpected_model"}:
            raise Incomplete("missing model receipt")
        return row

    def collect(self, case, seed, arms):
        memory = {}
        if case[0] not in "SG":
            warm = self.take("warm", case, seed, "C", {}, warm=True)
            memory = warm["memory"]
        for arm in arms:
            row = self.take(arm, case, seed, arm, memory)
            if arm == "C":
                updated = row["memory"]
        if "prior" in arms and case.startswith("D"):
            # A fresh post-change instance checks whether recovery survives another visit.
            self.take("recheck", case, SEEDS[1], "C", updated)

    def curve(self):
        memory = {}
        for i, seed in enumerate(range(6101, 6111)):
            for arm in ("AC" if i % 2 == 0 else "CA"):
                row = self.take(f"{i+1:02d}-{arm}", "R01", seed, arm, memory)
                if arm == "C" and row["ok"]:
                    memory = row["memory"]


class Incomplete(Exception):
    pass


def collect(root, tasks, jobs):
    from playwright.sync_api import sync_playwright
    halt, queue = Event(), Queue()
    for name, args in tasks:
        directory = root / name
        if not (directory / "complete.json").is_file():
            queue.put((directory, args))

    def worker():
        with ExitStack() as stack:
            pw = stack.enter_context(sync_playwright())
            browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PAGEREFLEX_CHROMIUM"),
                                         args=["--disable-gpu"])
            stack.callback(browser.close)
            agent = stack.enter_context(Codex())
            while not halt.is_set():
                try:
                    directory, args = queue.get_nowait()
                except Empty:
                    return
                directory.mkdir(exist_ok=True)
                for retry in range(2):
                    folder = directory / f"attempt-{len(list(directory.glob('attempt-*'))) + 1:03d}"
                    folder.mkdir()
                    recorder = Recorder(folder, browser, agent, halt)
                    try:
                        recorder.collect(*args) if args else recorder.curve()
                    except Incomplete:
                        if retry:
                            halt.set()
                            raise
                        agent.close()
                        agent = stack.enter_context(Codex())
                        continue
                    write_once(directory / "complete.json", dict(attempt=folder.name, chromium=browser.version))
                    break

    count = min(jobs, queue.qsize())
    if not count:
        return
    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(worker) for _ in range(count)]
        for future in futures:
            future.result()


def main():
    import fcntl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--focus", action="store_true",
                        help="matched previous-policy control on R/X, plus drift and negative probes")
    args = parser.parse_args()
    root = args.out
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "run.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if (root / "SAFETY_STOP").exists():
        parser.error("safety event recorded, investigate before starting a new batch")
    path = root / "manifest.json"
    spec = json.loads(json.dumps(dict(fingerprint(focus=args.focus), workers=args.workers)))
    if not path.exists():
        if any(root.glob("*/attempt-*")):
            parser.error("missing manifest")
        write_once(path, spec)
    if load(path) != spec:
        parser.error("version or configuration changed, start a separate run")
    tasks = [(f"{case}-{seed}", (case, seed, arms)) for case, seed, arms in spec["schedule"]]
    tasks.insert(0, ("learning", ()))
    start = monotonic()
    collect(root, tasks, args.workers)
    print("Completed all blocks", round(monotonic()-start, 2), flush=True)


if __name__ == "__main__":
    main()
