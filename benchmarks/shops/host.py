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
from .controls import BoundControls
from .observe import instrument

# Legacy read-only diagnostic, never used for action binding.
# No script is read from the model, a saved recipe or CLI arguments.
DETAIL = r"""(() => {
    const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
    const panel = document.querySelector('.panel');
    const heading = document.querySelector('article h1,dialog[open] h2');
    if (!visible(panel) || !visible(heading)) return null;
    const groups = panel.querySelectorAll('[role="group"][aria-label="在售规格"]');
    const group = groups.length === 1 ? groups[0] : null;
    const enabled = visible(group) ? [...group.querySelectorAll('button:enabled')].filter(visible) : [];
    const effect = button => {
        const id = button.getAttribute('aria-controls')?.trim();
        if (!id || /\s/.test(id)) return 'unknown';
        const matches = [...document.querySelectorAll('[id]')].filter(el => el.id === id);
        if (matches.length !== 1 || !panel.contains(matches[0])) return 'unknown';
        if (matches[0] === group) return 'options';
        if (matches[0].matches('[role="region"][aria-label="配送信息"]')) return 'other';
        return 'unknown';
    };
    const targets = [...panel.querySelectorAll('button[aria-expanded=false]:enabled')]
        .filter(visible).map(b => ({name:b.innerText.trim(), effect:effect(b)}));
    const out = panel.querySelector('output');
    const read = cls => out.querySelector(cls).innerText.trim();
    const ready = visible(out) && out.getAttribute('aria-busy') === 'false';
    return {
        model:heading.innerText.trim(), url:location.href,
        expanders:targets.map(t => t.name), targets,
        options:visible(group) ? enabled.map(b => b.innerText.trim()) : null,
        selected:enabled.filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.innerText.trim()),
        quote:ready ? {price:Number(read('.amount')), spec:read('.spec'),
                       sku:read('.sku'),version:read('.version')} : null
    };
})()"""


class _Session:
    """Allow AXPage.wait_for to retry a context swap during a navigation read."""

    def __init__(self, session):
        self.session = session

    def send(self, method, params):
        from playwright.sync_api import Error

        try:
            return self.session.send(method, params)
        except Error as exc:
            if method == "Runtime.evaluate":
                for reason in ("Execution context was destroyed", "Cannot find context with specified id"):
                    if reason in str(exc):
                        raise BrowserError(reason) from exc
            raise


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
                page = AXPage(_Session(session), origin, navigate=driver is None)
                yield page, driver
        finally:
            context.close()


def _wait(page, step, model, previous_page=1):
    if step in ("search", "next_page"):
        expected = previous_page + 1 if step == "next_page" else 1
        page.wait_for(f"""(() => {{
            const params = new URLSearchParams(location.search);
            return location.pathname === '/' && !location.hash
                && params.getAll('q').length === 1 && params.get('q') === {json.dumps(model)}
                && params.getAll('page').length <= 1 && (params.get('page') ?? '1') === '{expected}'
                && document.querySelector('section[aria-label="商品列表"] a')?.getClientRects().length;
        }})()""")
    elif step == "open_model":
        page.wait_for("document.querySelector('output')?.getClientRects().length")
    elif step in ("open_options", "choose_capacity"):
        # Observe an effect before considering the next step. Never infer a
        # capacity control from the mere absence of the expected options.
        page.wait_for("""[...document.querySelectorAll(
            '.panel [role=group], .panel [role=region], .panel button[aria-controls]:not([aria-expanded])'
        )].some(n => n.getClientRects().length && getComputedStyle(n).visibility === 'visible')""")
    elif step == "select_spec":
        page.wait_for("document.querySelector('output')?.getAttribute('aria-busy') === 'false'")


def run(binary, page, driver, model, spec, prior, arm, planner, *, memory=None, verify=None):
    """One operation per message. Drop all refs immediately after dispatch."""
    job = dict(binding_protocol=2, action_driver='cdp', scope=dict(workspace="shops", identity="guest", origin=page.origin,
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
        memory.action_driver = job["action_driver"]
        memory.route = "none"
        memory.index = None
        if memory.policy in ("exact", "dream", "wiki"):
            job["inject"] = memory.query
    child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env={}, encoding="utf-8")
    bound = None
    negotiated = False
    result_page = 1
    reply = job
    try:
        for _ in range(40):
            print(json.dumps(reply, ensure_ascii=False), file=child.stdin, flush=True)
            message = json.loads(child.stdout.readline())
            op = message["op"]
            if op == "bind" and not negotiated:
                negotiated = message.get("version") == 2
                reply = negotiated
                continue
            if not negotiated and op != "stop":
                raise Stop("binding protocol 2 required")
            if op == "context" and memory is not None:
                memory.receive(message["index"])
                reply = True
                continue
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
            if op in ("view", "controls"):
                # The CLI's @eN references cannot prove DOM identity. Use the
                # existing same-tab CDP session for *both* observation and act.
                if bound is None or op == "view":
                    if bound is not None:
                        bound.close()
                    bound = BoundControls(page, model, spec, result_page)
                reply = bound.controls if op == "controls" else bound.view
                if reply is None:
                    raise Stop("missing product details")
            elif op == "act":
                ref, text, step = message["ref"], message["text"], message["step"]
                state = "rejected"
                if bound is not None:
                    from playwright.sync_api import Error
                    try:
                        bound.consume(ref, step, text)
                    except (Stop, BrowserError, Error) as exc:
                        if str(exc) == "sent but unverified":
                            state = "sent_unverified"
                        elif str(exc) != "stale binding":
                            state = "unknown"
                    else:
                        state = "sent"
                        try:
                            _wait(page, step, model, result_page)
                        except (Stop, BrowserError, Error):
                            state = "sent_unverified"
                        if step == "next_page":
                            result_page += 1
                    finally:
                        bound = None
                reply = {"ref": ref, "step": step, "state": state}
            elif op == "choose":
                if planner.calls:
                    raise Stop("model budget exhausted")
                reply = planner.choose(message["goal"], message["choices"])
            else:
                raise Stop("unknown operation")
        raise Stop("operation budget exhausted")
    finally:
        if bound is not None:
            bound.close()
        # Closing the input pipe allows a disconnected verifier or planner
        # to leave an interrupted attempt without promoting a new recipe.
        child.stdin.close()
        try:
            child.wait(timeout=7)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        child.stdout.close()
