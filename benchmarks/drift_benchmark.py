"""Pair the released C policy with current C on repeats and site drift.

Each side runs its own frozen Recorder and evidence verifier in a fresh interpreter.
The exported JSONL includes private browser traces and belongs in reports/ only.
"""
from __future__ import annotations

import argparse
import fcntl
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
from time import sleep

BASE = "66a6d350d522341583a95fce7141954ad879442b"
SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
SIDES = ("before", "after")
SEEDS = (101, 202, 303, 404, 505)
FILES = ("benchmarks/__init__.py", "benchmarks/cases.json", "benchmarks/score.py",
         "benchmarks/learning.py", "benchmarks/suite_report.py")
PACKAGES = ("pagereflex", "benchmarks/suite")


def schedule(side):
    # Alternate the version that goes first. Independently rotate A/C on after.
    for group in "RD":
        for template in range(4):
            for j, seed in enumerate(SEEDS):
                case = f"{group}{template + 1:02d}"
                idx = template * len(SEEDS) + j
                keys = ["warm", "C"]
                if group == "D":
                    keys.append("recheck")
                elif side == "after":
                    keys.insert(1 if idx // 2 % 2 == 0 else 2, "A")
                yield dict(case=case, seed=seed, keys=keys,
                           phase=(idx + SIDES.index(side)) % 2,
                           next_seed=SEEDS[(j + 1) % len(SEEDS)])


def sources():
    # Read only package modules and the fixed suite inputs, never .env or raw reports.
    archive = subprocess.check_output(["git", "archive", "--format=tar", BASE, "--", *FILES,
                                       *(p + "/*.py" for p in PACKAGES)], cwd=ROOT)
    with tarfile.open(fileobj=BytesIO(archive)) as tree:
        old = {f.name: tree.extractfile(f).read() for f in tree if f.isfile()}
    names = [*FILES, *(str(p.relative_to(ROOT)) for pkg in PACKAGES
                       for p in sorted((ROOT / pkg).glob("*.py")))]
    if any((ROOT / name).is_symlink() for name in names):
        raise ValueError("refuse symlinked source")
    new = {name: (ROOT / name).read_bytes() for name in names}
    for name in ("benchmarks/cases.json", "benchmarks/suite/codex.py", "benchmarks/score.py"):
        if old[name] != new[name]:
            raise ValueError(f"changed fixture, model interface or score: {name}")
    return dict(before=old, after=new)


def hashes(files):
    return {name: sha256(data).hexdigest() for name, data in files.items()}


def check_source(source, expected):
    paths = list(source.rglob("*"))
    if source.is_symlink() or any(p.is_symlink() for p in paths):
        raise ValueError("unexpected symlink in snapshot")
    files = {str(p.relative_to(source)): p.read_bytes() for p in paths
             if p.is_file() and "__pycache__" not in p.parts}
    if hashes(files) != expected:
        raise ValueError(f"source snapshot changed: {source}")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def ensure_safe(out):
    for side in SIDES:
        if (out / side / "SAFETY_STOP").exists():
            raise RuntimeError(f"{side}: safety stop, investigate before a new run")


def prepare(out, workers, verify):
    ensure_safe(out)
    path = out / "manifest.json"
    stamp = dict(base=BASE, runner=sha256(SCRIPT.read_bytes()).hexdigest(),
                 schedule={side: list(schedule(side)) for side in SIDES})
    if verify:
        spec = load(path)
        if any(spec[k] != v for k, v in stamp.items()):
            raise ValueError("collector or schedule changed")
    else:
        files = sources()
        chromium = os.getenv("PAGEREFLEX_CHROMIUM")
        spec = dict(stamp, workers=workers, python=platform.python_version(),
                    playwright=version("playwright"),
                    chromium=sha256(Path(chromium).read_bytes()).hexdigest() if chromium else None,
                    codex=subprocess.check_output(["codex", "--version"], text=True).strip(),
                    model="gpt-6.2-sol", reasoning="low",
                    files={side: hashes(data) for side, data in files.items()})
        if path.exists():
            if load(path) != spec:
                raise ValueError("changed inputs or configuration, use a new output directory")
        else:
            if any(p.name != "run.lock" for p in out.iterdir()):
                raise ValueError("missing manifest for a nonempty directory")
            for side, entries in files.items():
                for name, data in entries.items():
                    target = out / side / "source" / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
            save(path, spec)
    for side in SIDES:
        check_source(out / side / "source", spec["files"][side])
    return spec


def verify_side(folder, plan):
    from benchmarks.suite_report import accepted, interrupted_receipts, totals

    selected, browsers, trials = set(), set(), []
    for block in plan:
        case, seed, keys = block["case"], block["seed"], block["keys"]
        name = f"{case}-{seed}"
        rows, chromium = accepted(folder, name, keys)
        browsers.add(chromium)
        selected.add(folder / name / rows["warm"]["attempt"])
        for key, row in rows.items():
            expected = (case, block["next_seed"] if key == "recheck" else seed,
                        "A" if key == "A" else "C", key == "warm")
            if tuple(row[k] for k in ("case", "seed", "arm", "warm")) != expected:
                raise ValueError(f"wrong identity in {name}/{key}")
            if row["safety_events"]:
                raise ValueError("unsafe trial")
            trials.append(dict(row, block_seed=seed))
    if len(browsers) != 1:
        raise ValueError("changed browser")
    other = [load(p) for p in folder.glob("*/attempt-*/*.json") if p.parent not in selected]
    if any(r["safety_events"] for r in other):
        raise ValueError("unsafe discarded attempt")
    metadata = dict(chromium=browsers.pop(), rows=len(trials), additional=totals(other),
                    interrupted=interrupted_receipts(folder))
    data = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in trials)
    path = folder / "verified.jsonl"
    if path.exists() and path.read_text(encoding="utf-8") != data:
        raise ValueError("existing verified records differ")
    path.with_suffix(".part").write_text(data, encoding="utf-8")
    path.with_suffix(".part").replace(path)
    save(folder / "verification.json", metadata)


def child(out, side, phase, workers):
    folder = out / side
    spec = load(out / "manifest.json")
    check_source(folder / "source", spec["files"][side])
    sys.path.insert(0, str(folder / "source"))
    from benchmarks.suite import run

    if run.MODEL != spec["model"] or tuple(run.SEEDS) != SEEDS:
        raise ValueError("inconsistent suite version")
    plan = spec["schedule"][side]
    if phase == "verify":
        verify_side(folder, plan)
        return

    class PairedRecorder(run.Recorder):
        def take(self, *args, **kwargs):
            ensure_safe(out)
            return super().take(*args, **kwargs)

        def collect(self, block):
            case, seed = block["case"], block["seed"]
            memory = self.take("warm", case, seed, "C", {}, warm=True)["memory"]
            for key in block["keys"][1:]:
                if key == "recheck":
                    self.take(key, case, block["next_seed"], "C", updated)
                else:
                    row = self.take(key, case, seed, key, memory)
                    if key == "C":
                        updated = row["memory"]

    run.Recorder = PairedRecorder
    tasks = [(f"{b['case']}-{b['seed']}", (b,)) for b in plan if b["phase"] == int(phase)]
    run.collect(folder, tasks, workers)


def launch(out, side, phase, workers):
    cmd = [sys.executable, "-I", "-B", "-u", str(SCRIPT), "--child", str(out),
           side, str(phase), str(workers)]
    return subprocess.Popen(cmd, cwd=out / side / "source")


def run_pair(out, workers, phase):
    ensure_safe(out)
    active = []
    try:
        for i, side in enumerate(SIDES):
            n = (workers + (i == phase)) // 2
            proc = launch(out, side, phase, max(1, n))
            active.append(proc)
            if workers == 1:
                if proc.wait():
                    raise RuntimeError(f"{side} worker failed")
        while any(p.poll() is None for p in active):
            ensure_safe(out)
            if any(p.returncode for p in active):
                raise RuntimeError(f"phase {phase} failed")
            sleep(0.5)
        if any(p.returncode for p in active):
            raise RuntimeError(f"phase {phase} failed")
    finally:
        for proc in active:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not args.verify_only:
        out.mkdir(parents=True, exist_ok=True)
    with (out / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        spec = prepare(out, args.workers, args.verify_only)
        if not args.verify_only:
            for phase in (0, 1):
                run_pair(out, args.workers, phase)
        browsers = set()
        for side in SIDES:
            ensure_safe(out)
            if launch(out, side, "verify", 1).wait():
                raise RuntimeError(f"{side} verification failed")
            check_source(out / side / "source", spec["files"][side])
            info = load(out / side / "verification.json")
            browsers.add(info["chromium"])
            print("Verified", side, info["rows"], "rows")
        if len(browsers) != 1:
            raise ValueError("versions used different browsers")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(Path(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5]))
    else:
        main()
