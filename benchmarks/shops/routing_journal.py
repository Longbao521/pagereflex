"""Append-only attempt journal for the shop routing diagnostic.

The ordinary JSONL file is a projection of the current run. A previously
completed seed is reusable only as an intact, correctly ordered block.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic

from .routing_report import ARMS, CASES, report


def schedule(index):
    for j, case in enumerate(CASES):
        shift = (index + j) % len(ARMS)
        for arm in ARMS[shift:] + ARMS[:shift]:
            yield case, arm


def _fault_types(exc):
    """Keep nested transport types, including URLError.reason, never error bodies."""
    kinds = []
    seen = set()
    while isinstance(exc, BaseException) and id(exc) not in seen:
        seen.add(id(exc))
        kinds.append(type(exc).__name__)
        exc = exc.__cause__ or getattr(exc, "reason", None) or exc.__context__
    return kinds


def _signature(args):
    root = Path(__file__).parent
    digest = sha256()
    for name in ("routing", "routing_journal", "routing_report", "source_agent", "planner",
                 "portals", "memory", "scenario", "server", "surface"):
        digest.update((root / (name + ".py")).read_bytes())
    return dict(kind="config", seeds=list(args.seeds), legacy_relations=args.legacy_relations,
                discovery_only=args.discovery_only, model=args.model, code=digest.hexdigest(),
                endpoint=sha256(args.endpoint.encode()).hexdigest(),
                binary=sha256(args.binary.read_bytes()).hexdigest())


class Journal:
    def __init__(self, log=None):
        self.log = log
        self.attempts = Counter()
        self.completed = {}

    def start_trial(self, case, arm):
        self.key = dict(case=case, arm=arm)
        self.has_receipt = None

    def write(self, kind, **data):
        if self.log:
            if kind in ("request", "receipt"):
                self.has_receipt = kind == "receipt"
            if kind in ("failure", "trial"):
                data["has_receipt"] = self.has_receipt
            event = dict(kind=kind, seed=self.seed, attempt=self.attempts[self.seed],
                         **self.key, **data)
            self.log.write((json.dumps(event, allow_nan=False) + "\n").encode())
            self.log.flush()
            os.fsync(self.log.fileno())

    @contextmanager
    def seed_attempt(self, seed):
        self.seed = seed
        self.attempts[seed] += 1
        self.key = {}
        self.has_receipt = None
        self.write("begin")
        start = monotonic()
        try:
            yield
        except BaseException as exc:
            self.write("failure", errors=_fault_types(exc),
                       elapsed_ms=round((monotonic() - start) * 1000, 2))
            raise

    def restore(self, config):
        """Reject incompatible, corrupt or reordered blocks before launching Chromium."""
        if json.loads(self.log.readline()) != config:
            raise ValueError("routing configuration changed, use a new --output")
        pending = None
        while line := self.log.readline():
            if not line.endswith(b"\n"):
                # A killed writer may leave a torn final event. Its block is uncommitted.
                self.log.truncate(self.log.tell() - len(line))
                self.log.seek(0, os.SEEK_END)
                break
            entry = json.loads(line)
            kind, seed = entry["kind"], entry["seed"]
            if seed not in config["seeds"] or seed in self.completed:
                raise ValueError("unexpected or repeated completed routing seed")
            if kind == "begin":
                self.attempts[seed] += 1
                pending = seed
                rows, learning, discovery = [], None, None
                calls = receipts = prompt = completion = 0
            if pending != seed or entry["attempt"] != self.attempts[seed]:
                raise ValueError("inconsistent routing attempt")
            if kind == "learning":
                learning = entry["costs"]
            elif kind == "discovery":
                discovery = entry["result"]
            elif kind == "request":
                calls += 1
            elif kind == "receipt":
                receipts += 1
                prompt += entry["prompt_tokens"]
                completion += entry["completion_tokens"]
            elif kind == "trial":
                rows.append(entry["row"])
            elif kind == "commit":
                index = config["seeds"].index(seed)
                expected = [] if config["discovery_only"] else list(schedule(index))
                if (not learning or not discovery or learning["seed"] != seed or discovery["seed"] != seed
                        or [(r["case"], r["arm"]) for r in rows] != expected
                        or (rows and not report(rows, [seed])["valid"])
                        or not calls == receipts == sum(r["calls"] for r in rows)
                        or prompt != sum(r["prompt_tokens"] for r in rows)
                        or completion != sum(r["completion_tokens"] for r in rows)):
                    raise ValueError("invalid routing checkpoint")
                self.completed[seed] = rows, learning, discovery
            elif kind not in ("begin", "failure", "invalid"):
                raise ValueError("unknown routing journal record")


@contextmanager
def output(args):
    """The journal owns a single output file. Never truncate a mismatched target."""
    if not args.output:
        if args.resume:
            raise ValueError("--resume requires --output")
        yield None, Journal()
        return
    path = args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    side = path.with_name(path.name + ".journal.jsonl")
    if path.is_symlink() or side.is_symlink():
        raise ValueError("refusing symlinked output")
    config = _signature(args)
    if not args.resume and (path.exists() or side.exists()):
        raise FileExistsError("routing output already exists; use --resume or a new path")
    with side.open("r+b" if args.resume else "xb") as log:
        if os.name == "posix":
            import fcntl
            fcntl.flock(log.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        journal = Journal(log)
        with path.open("r+" if args.resume else "x", encoding="utf-8") as stream:
            stat = os.fstat(stream.fileno())
            config["output"] = [stat.st_dev, stat.st_ino]
            if args.resume:
                journal.restore(config)
                stream.truncate(0)
            else:
                log.write((json.dumps(config) + "\n").encode())
                log.flush()
                os.fsync(log.fileno())
            yield stream, journal
            stream.flush()
            os.fsync(stream.fileno())
