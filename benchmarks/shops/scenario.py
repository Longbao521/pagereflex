"""Deterministic, evaluator-side shop fixtures. Never serve a manifest to a client."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256


GENERATOR = "shops@1"
VARIANTS = {
    "R01": ("base", "M01", "M02", "M03", "M04", "M05", "M07", "M05+M07"),
    "N02": ("base", "M03", "M06", "M08", "M06+M08"),
}
PHASES = ("warm", "measure", "recheck")

# Separate diagnostic. Each pair names the picker and optional shipping disclosure.
DREAM_TRAIN = ("learn1", "learn2", "holdout")
DREAM_TEST = ("known", "new", "collision", "unrelated")
DREAM_LABELS = {
    "learn1": ("选择规格", None),
    "learn2": ("切换规格", None),
    "holdout": ("调整规格", None),
    "known": ("选择规格", "查看配送"),
    "new": ("更换规格", "查看配送"),
    "collision": ("更换规格", "配送规格"),
    "unrelated": ("切换版本", "查看配送"),
    "poison": ("切换版本", "查看规格"),
}


@dataclass(frozen=True)
class Offer:
    spec: str
    sku: str
    price: int
    version: str


@dataclass(frozen=True)
class Product:
    id: str
    model: str
    offers: tuple[Offer, ...]  # In stock, default first. Titles may mention other sizes.


@dataclass(frozen=True)
class Scenario:
    case: str
    seed: int
    variant: str
    phase: str
    model: str
    spec: str
    catalog: dict[str, tuple[Product, ...]]
    input_id: str
    delay_ms: int
    delivery_first: bool | None = None  # None hides the shipping disclosure.
    dream_stage: str | None = None
    page_size: int | None = None  # Shop A search results only.

    def manifest(self) -> dict:
        """Return a detached JSON-ready snapshot, including private evaluation data."""
        template = "detail@1"
        if self.delivery_first is not None:
            template = "delivery-first@1" if self.delivery_first else "delivery-last@1"
        if self.dream_stage is not None:
            template = "dream-single@1" if self.delivery_first is None else "dream-" + template
        result = {
            "generator": GENERATOR, "templates": {"a": template, "b": "cards@1"},
            "identity": "guest", "locale": "zh-CN",
            "case": self.case, "seed": self.seed, "variant": self.variant,
            "phase": self.phase, "model": self.model, "spec": self.spec,
            "input_id": self.input_id, "delay_ms": self.delay_ms,
            "catalog": {
                site: [
                    {"id": p.id, "model": p.model, "offers": [asdict(o) for o in p.offers]}
                    for p in products
                ]
                for site, products in self.catalog.items()
            },
        }
        if self.dream_stage is not None:
            result["dream_stage"] = self.dream_stage
        if self.page_size is not None:
            result["page_size"] = self.page_size
        return result


def _key(seed: int, stream: str) -> str:
    # Separate streams so adding a UI choice never reshuffles data or timing.
    return sha256(f"{GENERATOR}/{seed}/{stream}".encode()).hexdigest()[:10]


def _offer(seed: int, sku: str, spec: str, price: int) -> Offer:
    version = _key(seed, f"price/{sku}/{price}")
    return Offer(spec, sku, price, version)


def _qingchuan(seed: int, number: int, changed: bool) -> Product:
    base = 1899 + 300 * (number - 1)
    return Product(f"R{number}", f"晴川 R{number}", (
        _offer(seed, f"A-R{number}-E", "增强版", base + 200),
        _offer(seed, f"A-R{number}-S", "标准版", base - 100 if changed else base),
    ))


def _xinghe(seed: int, site: str, number: int) -> Product:
    # Identifiers are local. In particular A17 on B cannot prove A17 on A.
    sku = f"{site.upper()}-T{number}"
    base = 2599 + 200 * (number - 4)
    offers = [_offer(seed, f"{sku}-128", "128 GB", base + (50 if site == "a" else 0))]
    if site == "a" or number == 3:
        offers.append(_offer(seed, f"{sku}-256", "256 GB", base + (400 if site == "a" else 350)))
    return Product(f"A{number + 13}", f"星河 T{number}", tuple(offers))


def build(case: str, seed: int = 101, variant: str = "base", phase: str = "measure") -> Scenario:
    """Instantiate a clean trial. Warm-up excludes future objects and changes."""
    if not isinstance(case, str) or case not in VARIANTS or variant not in VARIANTS[case]:
        raise ValueError("unknown or unsupported case/variant pair")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**63:
        raise ValueError("seed must be a non-negative 63-bit integer")
    if phase not in PHASES or (phase == "warm" and variant != "base"):
        raise ValueError("expected warm (base only), measure or recheck")

    stage = PHASES.index(phase)
    r = 1 + stage if case == "R01" else 1
    t = 3 + stage if case == "N02" else 3
    changes = variant.split("+")
    # Vary distractors while keeping the published examples and prior objects intact.
    other = 6 + int(_key(seed, "data/distractor"), 16) % 80
    phones = [3, other, *range(4, t + 1)]
    if int(_key(seed, "data/order"), 16) % 2:
        phones.reverse()
    models = tuple(_qingchuan(seed, n, n == r and "M01" in changes) for n in range(1, r + 1))
    catalog = {
        "a": models + tuple(_xinghe(seed, "a", n) for n in phones),
        "b": tuple(_xinghe(seed, "b", n) for n in phones),
    }
    model, spec = (f"晴川 R{r}", "标准版") if case == "R01" else (f"星河 T{t}", "256 GB")
    control = "search-" + _key(seed, "ui/new" if "M03" in changes else "ui/original")
    delay = 800 if seed == 101 else 500 + int(_key(seed, "timing/first"), 16) % 501
    return Scenario(case, seed, variant, phase, model, spec, catalog, control,
                    delay if "M07" in changes else 0)


def paged_fixture(seed: int = 101, phase: str = "measure") -> Scenario:
    """Keep the original R01 order, including all earlier models before the target."""
    return replace(build("R01", seed, phase=phase), page_size=1)


def dream_fixture(seed: int, stage: str) -> Scenario:
    """Keep older training models visible, but never show one test to another."""
    stages = (*DREAM_TRAIN, *DREAM_TEST, "poison")
    if stage not in stages:
        raise ValueError("unknown dream stage")
    base = build("R01", seed, phase="warm")
    # R1 is already a distractor. Each stage adds its own model to a training prefix.
    prefix = DREAM_TRAIN[:stages.index(stage)]
    models = tuple(_qingchuan(seed, 2 + stages.index(s), False) for s in (*prefix, stage))
    catalog = {**base.catalog, "a": base.catalog["a"] + models}
    training = stage in DREAM_TRAIN
    return replace(base, model=models[-1].model, catalog=catalog, dream_stage=stage,
                   phase="warm" if training else "measure",
                   delivery_first=None if training else bool(seed % 2))
