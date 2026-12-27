"""Project the visible DOM into ephemeral semantic nodes without application labels."""
from __future__ import annotations

from pathlib import Path

_PROJECTION = Path(__file__).with_name("projection.js").read_text(encoding="utf-8").strip()


def snapshot(page):
    """Raw names are for immediate interpretation only. Never store them as evidence."""
    return page.evaluate(_PROJECTION)
