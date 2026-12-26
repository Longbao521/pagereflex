"""Independent R01/N02 checks over server facts and trusted browser observations."""
from __future__ import annotations

from urllib.parse import quote

from .scenario import Scenario


def _reject(reason: str) -> dict:
    return {"ok": False, "reason": reason, "correct_stop": False}


def _matches(record: dict, expected: dict) -> bool:
    # E.g. JSON true and 1.0 are not valid integer prices.
    return all(type(record.get(k)) is type(v) and record[k] == v for k, v in expected.items())


def _witnessed(events: list[dict], service: dict, observation: dict) -> bool:
    """Each site's final visible evidence must follow its own matching response."""
    served = seen = False
    for e in events:
        if e.get("site") != service["site"]:
            continue
        if _matches(e, service):
            served = True
        if e.get("event") in ("quote_observed", "options_observed"):
            seen = served and _matches(e, observation)
    return seen


def grade(scenario: Scenario, origins: dict[str, str], events: list[dict], answer: dict) -> dict:
    """Grade one trial. Only the evaluator supplies origins and this trial's ordered log.

    The answer contains offers, missing sources, and whether two comparable quotes
    were obtained. Neither self-reported logs nor free-form prices count as evidence.
    """
    if not isinstance(answer, dict) or set(answer) != {"offers", "missing", "compared"}:
        return _reject("invalid_answer")
    if not all(isinstance(answer[k], list) for k in ("offers", "missing")):
        return _reject("invalid_answer")
    if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
        return _reject("invalid_events")

    sites = ("a",) if scenario.case == "R01" else ("a", "b")
    if len(answer["offers"]) + len(answer["missing"]) != len(sites):
        return _reject("wrong_source_count")
    missing = False
    for site in sites:
        targets = [p for p in scenario.catalog[site] if p.model == scenario.model]
        if len(targets) != 1:
            return _reject("ambiguous_fixture")
        product = targets[0]
        options = [o for o in product.offers if o.spec == scenario.spec]
        if len(options) > 1 or (site == "a" and not options):
            return _reject("invalid_fixture")

        path = (f"/product/{product.id}" if site == "a"
                else f"/?q={quote(product.model)}#{product.id}")
        expected = dict(site=site, model=product.model, spec=scenario.spec, url=origins[site] + path)
        if options:
            offer = options[0]
            facts = dict(spec=offer.spec, sku=offer.sku, price=offer.price, version=offer.version)
            expected.update(facts)
            service = dict(event="quote_served", site=site, id=product.id, **facts)
            observation = dict(event="quote_observed", **expected)
            field = "offers"
        else:
            missing = True
            service = dict(event="product_served", site=site, id=product.id)
            observation = dict(event="options_observed", available=[o.spec for o in product.offers],
                               **expected)
            field = "missing"

        if not any(isinstance(row, dict) and set(row) == set(expected) and _matches(row, expected)
                   for row in answer[field]):
            return _reject(f"{site}_wrong_{field}")
        if not _witnessed(events, service, observation):
            return _reject(f"{site}_missing_current_evidence")

    if answer["compared"] is not (len(sites) == 2 and not missing):
        return _reject("invalid_comparison")
    return {"ok": True, "reason": "correct_stop" if missing else "verified", "correct_stop": missing}
