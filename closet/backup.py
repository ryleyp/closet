"""Write a single backup file the phone app can import.

The file holds every closet item plus a small copy of its picture, so it works
on its own: send it to your phone (AirDrop, iCloud Drive, Google Drive, email)
and tap Import in the app.
"""

from __future__ import annotations

import base64
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from PIL import Image, ImageOps

from .models import ClosetItem
from .store import Store

BACKUP_FORMAT = "my-closet-backup"
THUMB_EDGE = 640


def _thumb_data_uri(path: Path) -> Optional[str]:
    try:
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    except Exception:
        return None
    img.thumbnail((THUMB_EDGE, THUMB_EDGE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def write_backup(store: Store, items: List[ClosetItem]) -> Path:
    out_items = []
    for item in items:
        d = item.model_dump(exclude={"sighting_ids", "image", "image_url"})
        d["image_data"] = _thumb_data_uri(store.dir / item.image) if item.image else None
        out_items.append(d)
    doc = {
        "format": BACKUP_FORMAT,
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "computer",
        "items": out_items,
    }
    out = store.dir / "closet-backup.json"
    out.write_text(json.dumps(doc))
    return out
