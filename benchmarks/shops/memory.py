"""Local reference host. A batch boundary lets the host run offline work after browsing."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import time


def manage(binary: Path, db: Path, command: str, scope: dict) -> dict:
    proc = subprocess.run([str(binary), "memory", command, str(db)],
                          input=json.dumps(scope), encoding="utf-8", env={},
                          capture_output=True, timeout=15)
    if proc.returncode:
        raise RuntimeError(f"memory {command} failed")
    return json.loads(proc.stdout)


class Memory:
    """Use as a context manager for automatic consolidation at the end of a batch.

    Reading a candidate generalization in subsequent jobs is a separate opt-in.
    Only verified, writable jobs can schedule a scope. No browser or model is
    passed to the offline process.
    """
    def __init__(self, binary: Path, path: Path, policy: str = "exact", *, query=None, on_context=None):
        self.binary, self.path, self.policy = binary, path, policy
        self.route = "none"
        self.query = {} if query is None else query
        self.index = None
        self.on_context = on_context
        self._pending = {}
        self.offline = []

    def __enter__(self):
        return self

    def observe(self, scope, subject, visit):
        """Record a trusted read-only visit. Never pass the graded answer to discovery."""
        if self.policy not in ("exact", "dream", "wiki"):
            raise ValueError("learning disabled")
        data = dict(scope=scope, subject=subject, verified=visit["verified"],
                    snapshots=visit["snapshots"], actions=visit["actions"])
        note = manage(self.binary, self.path, "observe", data)
        if note["outcome"] == "verified":
            self.verified(scope)
        return note

    def plan_sources(self, scopes, product, requirements):
        """The host supplies authorized origins. Model output only fills requirements."""
        if self.policy not in ("exact", "dream", "wiki"):
            raise ValueError("memory disabled")
        scope = next(iter(scopes.values()), None)
        if not scope or scope["capability"] != "public-discovery" or any(
                s != dict(scope, origin=s["origin"]) for s in scopes.values()):
            raise ValueError("expected one discovery identity and workspace")
        request = dict(scope=scope, allowed_origins=[s["origin"] for s in scopes.values()],
                       task=dict(product=product, requirements=requirements))
        return manage(self.binary, self.path, "plan", request)

    def confirm_sources(self, scopes, plan, *, product, requirements):
        """Resolve only the proposed bindings, before any approved browser operation."""
        if plan["status"] != "covered" or plan["gaps"] or not plan["selected"]:
            raise ValueError("plan has no complete coverage")
        if plan != self.plan_sources(scopes, product, requirements):
            raise ValueError("plan changed before confirmation")
        allowed = {s["origin"]: site for site, s in scopes.items()}
        selected = []
        for proposal in plan["selected"]:
            site = allowed.get(proposal["origin"])
            if site is None or site in selected or not proposal["bindings"]:
                raise ValueError("invalid proposed origin")
            for binding in proposal["bindings"]:
                card = self.resolve(scopes[site], binding["pointer"])
                if (card["role"] != binding["type"] or card["effect"] != "read"
                        or not set(binding["fields"]) <= set(card["tags"])):
                    raise ValueError("card no longer covers requested evidence")
            selected.append(site)
        return selected

    def receive(self, index):
        self.index = index
        if self.on_context is not None:
            self.on_context(index)

    def resolve(self, scope, pointer):
        return manage(self.binary, self.path, "resolve", {"scope": scope, "pointer": pointer})

    def verified(self, scope):
        if self.policy in ("exact", "dream", "wiki"):
            self._pending[tuple(sorted(scope.items()))] = dict(scope)

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            for scope in self._pending.values():
                started = time.monotonic()
                result = manage(self.binary, self.path, "dream", scope)
                elapsed_ms = round(1000 * (time.monotonic() - started), 2)
                self.offline.append(dict(status=result["status"], changed=result["changed"],
                                         elapsed_ms=elapsed_ms, tokens=0, model_calls=0))
        self._pending.clear()
