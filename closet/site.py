"""Render the closet as a single web page you can open in any browser."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import List

from .models import ClosetItem
from .store import Store

TEMPLATE = Path(__file__).parent / "templates" / "closet.html"


def render(store: Store, items: List[ClosetItem]) -> Path:
    html = TEMPLATE.read_text()
    data = json.dumps([i.model_dump(exclude={"sighting_ids"}) for i in items]).replace("</", "<\\/")
    today = date.today()
    meta = json.dumps(
        {"sightings": len(store.sightings), "updated": f"{today:%B} {today.day}, {today.year}"}
    )
    out = store.dir / "closet.html"
    out.write_text(html.replace("__CLOSET_DATA__", data).replace("__CLOSET_META__", meta))
    return out
