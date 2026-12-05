"""Turn many sightings into one list of unique closet items."""

from __future__ import annotations

import hashlib
import logging
import re
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import requests

from .ai import Claude
from .models import ClosetItem, MergeGroup, Sighting
from .store import Store

log = logging.getLogger(__name__)

CHUNK = 150  # sightings per Claude merge call


def _compact(s: Sighting) -> dict:
    d = {
        "id": s.id,
        "src": s.source,
        "name": s.name,
        "brand": s.brand,
        "color": s.color,
        "size": s.size,
        "pattern": s.pattern,
        "retailer": s.retailer,
        "order": s.order_number,
        "date": s.date,
        "returned": s.returned or None,
    }
    return {k: v for k, v in d.items() if v not in (None, "")}


def _simple_key(s: Sighting) -> str:
    name = re.sub(r"[^a-z ]", "", s.name.lower())
    return f"{s.category}|{(s.color or '').lower()}|{name}"


def _groups_simple(sightings: List[Sighting]) -> List[Tuple[List[Sighting], Optional[MergeGroup]]]:
    buckets: Dict[str, List[Sighting]] = defaultdict(list)
    for s in sightings:
        buckets[_simple_key(s)].append(s)
    return [(members, None) for members in buckets.values()]


def _groups_ai(sightings: List[Sighting], claude: Claude) -> List[Tuple[List[Sighting], Optional[MergeGroup]]]:
    by_id = {s.id: s for s in sightings}
    by_cat: Dict[str, List[Sighting]] = defaultdict(list)
    for s in sightings:
        by_cat[s.category].append(s)
    groups: List[Tuple[List[Sighting], Optional[MergeGroup]]] = []
    for cat, items in sorted(by_cat.items()):
        items.sort(key=lambda s: ((s.color or "").lower(), s.name.lower()))
        for start in range(0, len(items), CHUNK):
            chunk = items[start : start + CHUNK]
            log.info("Merging %s (%d sightings)...", cat, len(chunk))
            result = claude.merge([_compact(s) for s in chunk])
            used = set()
            if result:
                for g in result.groups:
                    members = [by_id[i] for i in g.member_ids if i in by_id and i not in used]
                    if not members:
                        continue
                    used.update(m.id for m in members)
                    groups.append((members, g))  # g holds Claude's cleaned-up name/brand/color
            leftovers = [s for s in chunk if s.id not in used]
            groups.extend(_groups_simple(leftovers))
    return groups


def _download(url: str, store: Store) -> str | None:
    name = "e_" + hashlib.sha1(url.encode()).hexdigest()[:16] + ".jpg"
    path = store.dir / "images" / name
    if path.exists():
        return f"images/{name}"
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        if r.ok and r.headers.get("content-type", "").startswith("image/"):
            path.write_bytes(r.content)
            return f"images/{name}"
    except requests.RequestException:
        pass
    return None


def build_closet(store: Store, claude: Claude | None) -> List[ClosetItem]:
    sightings = list(store.sightings.values())
    if not sightings:
        log.warning("No items found yet. Run the email or photo scan first.")
        return []
    groups = _groups_ai(sightings, claude) if claude else _groups_simple(sightings)

    closet: List[ClosetItem] = []
    for members, merged in groups:
        purchases = [m for m in members if m.source == "email" and not m.returned]
        returns = [m for m in members if m.source == "email" and m.returned]
        photos = [m for m in members if m.source == "photo"]
        # Bought and sent back, never photographed: not in the closet
        if returns and len(returns) >= len(purchases) and not photos:
            continue
        if not purchases and not photos:
            continue

        base = purchases[0] if purchases else photos[0]
        dates = sorted(d for d in (m.date for m in members) if d)

        image = None
        image_url = next((p.image_url for p in purchases if p.image_url), None)
        if image_url:
            image = _download(image_url, store)
        if not image and photos:
            image = photos[0].image

        closet.append(
            ClosetItem(
                id="c_" + hashlib.sha1("|".join(sorted(m.id for m in members)).encode()).hexdigest()[:12],
                name=(merged.name if merged else base.name),
                category=(merged.category if merged else base.category),
                brand=(merged.brand if merged and merged.brand else base.brand),
                color=(merged.color if merged and merged.color else base.color),
                size=next((p.size for p in purchases if p.size), None),
                price=next((p.price for p in purchases if p.price), None),
                currency=next((p.currency for p in purchases if p.currency), None),
                first_seen=dates[0] if dates else None,
                last_seen=dates[-1] if dates else None,
                retailer=next((p.retailer for p in purchases if p.retailer), None),
                image=image,
                image_url=image_url,
                sources=sorted({m.source for m in members}),
                times_photographed=len(photos),
                sighting_ids=[m.id for m in members],
            )
        )
    closet.sort(key=lambda c: (c.category, c.name))
    store.save_closet(closet)
    log.info("Closet built: %d unique items from %d sightings.", len(closet), len(sightings))
    return closet
