"""Browser diagnostics with a fresh context and isolated copy of the path store per trial."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import os
from statistics import median
import time

from pagereflex.ax import AXPage, BrowserError
from pagereflex.paths import Snapshot, Stop

from .grade import grade
from .observe import instrument, observe, old_point_clear, search_probe, validate
from .reader import lookup
from .scenario import build, VARIANTS
from .server import Shops


@contextmanager
def chromium():
    """Keep the optional Playwright dependency out of server and scoring commands."""
    from playwright.sync_api import Error, sync_playwright

    class ProtocolSession:
        def __init__(self, connection):
            self.connection = connection

        def send(self, method, params):
            try:
                return self.connection.send(method, params)
            except Error as exc:
                raise BrowserError(str(exc)) from exc

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('PAGEREFLEX_CHROMIUM'), args=[
            "--no-proxy-server",
            "--host-resolver-rules=MAP shop-a.test 127.0.0.1, MAP shop-b.test 127.0.0.1",
        ])

        @contextmanager
        def session():
            try:
                with browser.new_context(locale="zh-CN", viewport={"width": 1280, "height": 900},
                                         service_workers="block") as context:
                    page = context.new_page()
                    yield ProtocolSession(context.new_cdp_session(page))
            except Error as exc:
                raise BrowserError(str(exc)) from exc

        try:
            yield session, browser.version
        finally:
            browser.close()


def trial(open_session, shops, scenario, initial: Snapshot, arm, control=None):
    shops.reset(scenario)
    working = initial.copy()  # entries are tuples of immutable semantic actions
    probes, traces = {}, {}
    answer = dict(offers=[], missing=[], compared=False)
    sites = ("a",) if scenario.case == "R01" else ("a", "b")
    start = time.monotonic()
    faults = []
    try:
        for site in sites:
            with open_session() as session:
                instrument(session)
                page = AXPage(session, shops.origins[site])
                search = search_probe(page)
                if control and site == "a":
                    search["old_point_clear"] = old_point_clear(page, control["a"]["search"])
                field, result, trace = lookup(page, site, scenario.model, scenario.spec,
                                              working, reuse=arm != "off")
                answer[field].append(result)
                traces[site] = trace
                probes[site] = observe(page, site, scenario.spec, shops.record)
                probes[site]["search"] = search
        answer["compared"] = len(answer["offers"]) == 2
        if scenario.variant == "base" or control:
            faults = validate(scenario, probes, shops.events, control or probes)
        else:
            faults.append("missing paired control")
        verdict = grade(scenario, shops.origins, shops.events, answer)
    except Stop as exc:
        verdict = dict(ok=False, reason=str(exc), correct_stop=False)
    except (BrowserError, TimeoutError):
        faults.append("browser transport")
        verdict = dict(ok=False, reason="unavailable", correct_stop=False)
    elapsed = round(1000 * (time.monotonic() - start), 2)
    ok = not faults and verdict["ok"]
    row = dict(case=scenario.case, variant=scenario.variant, seed=scenario.seed,
               phase=scenario.phase, arm=arm, ok=ok, faults=faults, initial_paths=len(initial),
               verdict=verdict, elapsed_ms=elapsed, answer=answer,
               paths=traces, probes=probes, events=shops.events, manifest=scenario.manifest())
    # Expose candidates for inspection. An invalid evaluation never seeds another trial.
    row["recipes"] = {s.origin: [asdict(a) for a in path] for s, path in working.items()} if ok else {}
    return row, working if ok else {}


def diagnostics(open_session, shops, seed):
    """Run the whole public matrix including negative outcomes and the repair counterfactual."""
    for case, variants in VARIANTS.items():
        warm, k1 = trial(open_session, shops, build(case, seed, phase="warm"), {}, "cold")
        yield warm
        baseline = None
        for variant in variants:
            row, k2 = trial(open_session, shops, build(case, seed, variant), k1, "on", baseline)
            yield row
            if variant == "base" and row["ok"]:
                baseline = row["probes"]
            if variant == "M05":
                # Compare on another object. Never let one recheck seed the other.
                control, _ = trial(open_session, shops, build(case, seed, phase="recheck"), k1, "control")
                yield control
                for arm, snapshot in (("K1", k1), ("K2", k2)):
                    changed = build(case, seed, variant, "recheck")
                    result, _ = trial(open_session, shops, changed, snapshot, arm,
                                      control["probes"] if control["ok"] else None)
                    yield result


def ablation(open_session, shops, seeds):
    """Paired learned-locator switch. Include every planned row, alternating the order."""
    for index, seed in enumerate(seeds):
        for offset, case in enumerate(VARIANTS):
            warm, k1 = trial(open_session, shops, build(case, seed, phase="warm"), {}, "cold")
            yield warm
            controls = {}
            for version, variant in enumerate(("base", "M03")):
                order = ("off", "on") if (index + offset + version) % 2 == 0 else ("on", "off")
                for arm in order:
                    row, _ = trial(open_session, shops, build(case, seed, variant), k1, arm,
                                   controls.get(arm))
                    if variant == "base" and row["ok"]:
                        controls[arm] = row["probes"]
                    yield row


def summary(rows):
    """Do not confuse a task pass with a demonstrated mechanism."""
    measured = [r for r in rows if r["phase"] == "measure"]
    result = dict(trials=len(rows), passed=sum(r["ok"] for r in rows),
                  measured=len(measured), verified=sum(r["ok"] for r in measured),
                  correct_stops=sum(r["ok"] and r["verdict"]["correct_stop"] for r in measured),
                  environment_faults=sum(bool(r["faults"]) for r in rows))
    if any(r["arm"] == "off" for r in measured):
        pairs = {}
        for r in measured:
            pairs.setdefault((r["case"], r["seed"], r["variant"]), {})[r["arm"]] = r
        outcomes = dict(both=0, off_only=0, on_only=0, neither=0, invalid=0)
        savings = {"base": [], "M03": []}
        for (case, seed, variant), pair in pairs.items():
            expected = 1 if case == "R01" else 2
            if (set(pair) != {"off", "on"}
                    or any(r["faults"] or r["initial_paths"] != expected for r in pair.values())):
                outcomes["invalid"] += 1
            else:
                off, on = pair["off"]["ok"], pair["on"]["ok"]
                outcomes[("neither", "on_only", "off_only", "both")[2 * off + on]] += 1
                if off and on:
                    savings[variant].append(pair["off"]["elapsed_ms"] - pair["on"]["elapsed_ms"])
        result["pairs"] = outcomes
        result["median_saved_ms"] = {k: round(median(v), 2) if v else None for k, v in savings.items()}
        for arm in ("off", "on"):
            group = [r for r in measured if r["arm"] == arm]
            paths = [p for r in group for p in r["paths"].values()]
            result[arm] = dict(trials=len(group), verified=sum(r["ok"] for r in group),
                               hits=sum(p["hits"] for p in paths),
                               decisions=sum(p["decisions"] for p in paths),
                               total_ms=round(sum(r["elapsed_ms"] for r in group), 2))
    else:
        modes = {(r["case"], r["variant"], r["arm"]): r["paths"].get("a", {}).get("mode")
                 for r in rows if r["ok"]}
        result["base_reused"] = modes.get(("R01", "base", "on")) == "reused"
        result["repair_verified"] = (
            modes.get(("R01", "M05", "on")) == "recovered"
            and modes.get(("R01", "M05", "K1")) == "recovered"
            and modes.get(("R01", "M05", "K2")) == "reused")
    return result
