"""Trusted, read-only host for the Rust JSONL pilot. No access to shop fixtures."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from pagereflex.ax import AXPage, BrowserError
from pagereflex.paths import Stop

from .agent_browser import AgentBrowser
from .observe import instrument

# The domain adapter exposes in-stock options only once the group is expanded.
# No script is read from the model, a saved recipe or CLI arguments.
DETAIL = """(() => {
    const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
    const panel = document.querySelector('.panel');
    const heading = document.querySelector('article h1,dialog[open] h2');
    if (!visible(panel) || !visible(heading)) return null;
    const group = panel.querySelector('[role=group]');
    const enabled = [...group.querySelectorAll('button:enabled')].filter(visible);
    const out = panel.querySelector('output');
    const read = cls => out.querySelector(cls).innerText.trim();
    const ready = visible(out) && out.getAttribute('aria-busy') === 'false';
    return {
        model:heading.innerText.trim(), url:location.href,
        expanders:[...panel.querySelectorAll('button[aria-expanded=false]:enabled')]
            .filter(visible).map(b => b.innerText.trim()),
        options:visible(group) ? enabled.map(b => b.innerText.trim()) : null,
        selected:enabled.filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.innerText.trim()),
        quote:ready ? {price:Number(read('.amount')), spec:read('.spec'),
                       sku:read('.sku'),version:read('.version')} : null
    };
})()"""


def _debug_port(profile):
    # Playwright connects via a pipe. Its tab may already exist while Chromium
    # is still starting its separate TCP listener for agent-browser.
    path = Path(profile) / "DevToolsActivePort"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            lines = path.read_text(encoding="ascii").splitlines()
        except FileNotFoundError:
            lines = []
        if len(lines) >= 2 and lines[0].isdigit() and 0 < int(lines[0]) <= 65535:
            return int(lines[0])
        time.sleep(0.025)
    raise BrowserError("Chrome debugging port unavailable")


@contextmanager
def browser(pw, origin, backend):
    """New browser, empty profile and one observable tab for each site visit."""
    with tempfile.TemporaryDirectory(prefix="pr-chrome-") as profile:
        args = ["--no-proxy-server", "--disable-gpu",
                "--host-resolver-rules=MAP shop-a.test 127.0.0.1, MAP shop-b.test 127.0.0.1"]
        if backend == "agent-browser":
            args.append("--remote-debugging-port=0")
        context = pw.chromium.launch_persistent_context(
            profile, executable_path=os.environ.get("PAGEREFLEX_CHROMIUM"),
            headless=True, locale="zh-CN", service_workers="block",
            viewport={"width": 1280, "height": 900}, args=args)
        try:
            if len(context.pages) != 1:
                raise BrowserError("expected one fresh tab")
            session = context.new_cdp_session(context.pages[0])
            instrument(session)
            driver_context = nullcontext(None)
            if backend == "agent-browser":
                port = _debug_port(profile)
                driver_context = AgentBrowser(port)
            with driver_context as driver:
                if driver:
                    driver.open(origin + "/")
                page = AXPage(session, origin, navigate=driver is None)
                yield page, driver
        finally:
            context.close()


def _wait(page, step, model):
    if step == "search":
        name = json.dumps(model)
        page.wait_for(f"""new URLSearchParams(location.search).get('q') === {name}
            && Array.from(document.links).some(a => a.getAttribute('aria-label') === {name})""")
    elif step == "open_model":
        page.wait_for("document.querySelector('output')?.getClientRects().length")
    elif step == "select_spec":
        page.wait_for("document.querySelector('output')?.getAttribute('aria-busy') === 'false'")


def run(binary, page, driver, model, spec, prior, arm, planner, *, memory=None, verify=None):
    """One operation per message. Drop all refs immediately after dispatch."""
    job = dict(scope=dict(workspace="shops", identity="guest", origin=page.origin,
                          capability="public-quote"),
               model=model, spec=spec, prior=prior, disable_reuse=arm == "off",
               selection=("structure" if arm == "structure" else
                          "auto" if arm in ("auto", "auto_empty") else "model"))
    argv = [str(binary)]
    if memory is not None:
        if prior is not None or verify is None:
            raise ValueError("persistent jobs require a verifier and no injected path")
        argv += ["--db", str(memory.path), memory.policy]
        job.update(selection="auto", disable_reuse=False)
        memory.route = "none"
    child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env={}, encoding="utf-8")
    nodes = {}
    reply = job
    try:
        for _ in range(24):
            print(json.dumps(reply, ensure_ascii=False), file=child.stdin, flush=True)
            message = json.loads(child.stdout.readline())
            op = message["op"]
            if op == "verify" and memory is not None:
                reply = verify(message["result"])
                if type(reply) is not bool:
                    raise Stop("invalid verifier response")
                continue
            if memory is not None and op in ("stop", "done"):
                memory.route = message["route"]
            if op == "stop":
                raise Stop(message["reason"])
            if op == "done":
                if child.wait(timeout=2):
                    raise Stop("runtime failed")
                if memory is not None and message["result"]["offer"] is not None:
                    memory.verified(job["scope"])
                return message["result"]
            if page.js("location.origin") != page.origin:
                raise Stop("unexpected origin")
            if op == "controls":
                if driver:
                    reply = driver.snapshot()
                    nodes = {n["ref"]: n for n in reply}
                else:
                    nodes = {str(n.ref): n for n in page.snapshot()}
                    reply = [dict(ref=ref, name=n.name, role=n.role) for ref, n in nodes.items()]
            elif op == "act":
                ref, text = message["ref"], message["text"]
                if ref not in nodes or (text is not None and text != model):
                    raise Stop("outdated ref or invalid fill")
                if driver:
                    driver.act(ref, text)
                else:
                    page.act(nodes[ref], text)
                nodes.clear()
                _wait(page, message["step"], model)
                reply = True
            elif op == "choose":
                if planner.calls:
                    raise Stop("model budget exhausted")
                reply = planner.choose(message["goal"], message["choices"])
            elif op == "view":
                reply = (driver or page).js(DETAIL)
                if not reply:
                    raise Stop("missing product details")
            else:
                raise Stop("unknown operation")
        raise Stop("operation budget exhausted")
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
        child.stdin.close()
        child.stdout.close()
