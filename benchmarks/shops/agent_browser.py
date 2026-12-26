"""Small synchronous adapter for the agent-browser 0.45.1 CLI and a test-owned Chrome."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from pagereflex.ax import BrowserError


_REF = re.compile(r"e[0-9]{1,12}")


class AgentBrowser:
    """One daemon per trial. Chrome and its profile belong to the caller."""

    def __init__(self, port: int):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid Chrome debugging port")
        self.port = port
        self._home = None

    def __enter__(self):
        if self._home is not None:
            raise BrowserError("agent-browser session already active")
        self._home = tempfile.TemporaryDirectory(prefix="pr-", dir="/tmp" if os.name == "posix" else None)
        home = self._home.name
        self._session = "pr" + secrets.token_hex(6)
        config = Path(home) / "config.json"
        # An explicit config disables discovery of per-user and per-project settings.
        self._env = {
            "PATH": os.pathsep.join(os.path.abspath(p) for p in os.get_exec_path() if p),
            "HOME": home, "AGENT_BROWSER_CONFIG": str(config),
            "AGENT_BROWSER_SOCKET_DIR": home, "AGENT_BROWSER_IDLE_TIMEOUT_MS": "60000",
            "AGENT_BROWSER_DEFAULT_TIMEOUT": "5000", "LANG": "C.UTF-8",
        }
        try:
            config.write_text("{}", encoding="utf-8")
            self._call("connect", str(self.port))
        except BaseException as exc:
            self.__exit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self._call("close")
        except BrowserError:
            if exc_type is None:
                raise
        finally:
            self._home.cleanup()
            self._home = None

    def _call(self, command, *args, script=None):
        if self._home is None:
            raise BrowserError("agent-browser session is not active")
        argv = ["agent-browser", "--session", self._session, "--json", command, *args]
        try:
            proc = subprocess.run(argv, cwd=self._home.name, env=self._env, input=script,
                                  stdin=subprocess.DEVNULL if script is None else None,
                                  encoding="utf-8", capture_output=True, timeout=15)
        except subprocess.TimeoutExpired:
            raise BrowserError(f"agent-browser {command} timed out") from None
        except FileNotFoundError:
            raise BrowserError("agent-browser executable not found") from None
        except (OSError, ValueError):
            raise BrowserError(f"agent-browser {command} transport failed") from None

        # Neither stderr nor the JSON error string is safe to log. Both can contain page data.
        if proc.returncode:
            raise BrowserError(f"agent-browser {command} exited with status {proc.returncode}")
        try:
            reply = json.loads(proc.stdout)
        except ValueError:
            raise BrowserError(f"agent-browser {command} invalid JSON") from None
        if not isinstance(reply, dict) or reply.get("success") is not True:
            raise BrowserError(f"agent-browser {command} rejected")
        return reply.get("data")

    def open(self, url: str):
        if not url.startswith(("http://", "https://")):
            raise BrowserError("agent-browser invalid URL")
        self._call("open", url)

    def snapshot(self) -> list[dict]:
        data = self._call("snapshot", "-i")
        refs = data.get("refs") if isinstance(data, dict) else None
        if not isinstance(refs, dict):
            raise BrowserError("agent-browser snapshot missing refs")
        controls = []
        for ref, node in refs.items():
            if (not _REF.fullmatch(ref) or not isinstance(node, dict)
                    or not all(isinstance(node.get(k), str) for k in ("role", "name"))):
                raise BrowserError("agent-browser snapshot invalid control")
            if node["role"] in ("button", "searchbox", "link"):
                controls.append(dict(ref=ref, role=node["role"], name=node["name"]))
        return sorted(controls, key=lambda node: int(node["ref"][1:]))

    def act(self, ref: str, text: str | None = None):
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise BrowserError("agent-browser invalid ref")
        if text is None:
            self._call("click", "@" + ref)
        else:
            # The CLI recognizes global flags even after the command verb.
            if text.startswith("-"):
                raise BrowserError("agent-browser fill cannot accept an option")
            self._call("fill", "@" + ref, text)

    def js(self, expression: str):
        data = self._call("eval", "--stdin", script=expression)
        if not isinstance(data, dict) or "result" not in data or "unserializable" in data:
            raise BrowserError("agent-browser eval missing JSON result")
        return data["result"]
