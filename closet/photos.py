"""Find clothing in photos, from a Google Takeout export or the Google Photos picker."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from PIL import Image, ImageOps

from .ai import Claude
from .models import Sighting
from .store import Store

log = logging.getLogger(__name__)

try:  # iPhone photos are often HEIC
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # pragma: no cover
    pass

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}
# Long edge we send to Claude. Small enough to be cheap, large enough to see details.
SEND_EDGE = 1024


# ---------------- image helpers ----------------


def prepare_image(data: bytes) -> Tuple[Image.Image, bytes]:
    """Rotate correctly, shrink, and return (PIL image, jpeg bytes at that size)."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((SEND_EDGE, SEND_EDGE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return img, buf.getvalue()


def crop_item(img: Image.Image, box, pad: float = 0.06) -> Image.Image:
    w, h = img.size
    x1, x2 = sorted((box.x1, box.x2))
    y1, y2 = sorted((box.y1, box.y2))
    px, py = (x2 - x1) * pad, (y2 - y1) * pad
    x1, y1 = max(0, x1 - px), max(0, y1 - py)
    x2, y2 = min(w, x2 + px), min(h, y2 + py)
    if x2 - x1 < 20 or y2 - y1 < 20:
        return img
    return img.crop((int(x1), int(y1), int(x2), int(y2)))


def load_reference_photos(paths: Sequence[str]) -> List[bytes]:
    refs = []
    for p in paths or []:
        path = Path(p).expanduser()
        if path.exists():
            _, jpeg = prepare_image(path.read_bytes())
            refs.append(jpeg)
        else:
            log.warning("Reference photo not found: %s", path)
    return refs


def process_photo(
    key: str,
    data: bytes,
    taken: Optional[str],
    origin: str,
    store: Store,
    claude: Claude,
    refs: Sequence[bytes],
) -> int:
    img, jpeg = prepare_image(data)
    result = claude.extract_photo(jpeg, img.width, img.height, refs)
    sightings = []
    if result and result.items:
        for n, item in enumerate(result.items):
            sid = "p_" + hashlib.sha1(f"{key}|{n}".encode()).hexdigest()[:12]
            crop = crop_item(img, item.box)
            rel = f"images/{sid}.jpg"
            crop.save(store.dir / rel, "JPEG", quality=88)
            sightings.append(
                Sighting(
                    id=sid,
                    source="photo",
                    name=item.name,
                    category=item.category,
                    brand=item.brand,
                    color=item.color,
                    pattern=item.pattern,
                    material=item.material,
                    date=taken,
                    image=rel,
                    origin=origin,
                )
            )
    store.add_sightings(sightings)
    store.mark_processed("photo", key)
    return len(sightings)


def _run_pool(jobs: Iterable, fn, store: Store, workers: int, label: str):
    jobs = list(jobs)
    found = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(fn, *job) for job in jobs]
        for i, fut in enumerate(as_completed(futures), 1):
            try:
                found += fut.result()
            except Exception as e:
                log.warning("Skipping a photo after an error: %s", e)
            if i % 25 == 0:
                store.save()
                log.info("  %s: %d/%d photos, %d items so far", label, i, len(jobs), found)
    store.save()
    log.info("%s: done. Found %d clothing sightings in %d photos.", label, found, len(jobs))


# ---------------- Google Takeout ----------------


def _takeout_date(photo: Path) -> Optional[datetime]:
    """Takeout puts a JSON 'sidecar' next to each photo with the real taken date."""
    candidates = list(photo.parent.glob(photo.name + "*.json")) + list(
        photo.parent.glob(photo.stem + "*.json")
    )
    for sidecar in candidates:
        try:
            meta = json.loads(sidecar.read_text())
            ts = int(meta["photoTakenTime"]["timestamp"])
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            continue
    try:
        exif = Image.open(photo).getexif()
        raw = exif.get(36867) or exif.get(306)
        if raw:
            return datetime.strptime(raw, "%Y:%m:%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        pass
    return None


def scan_takeout(
    folder: str,
    store: Store,
    claude: Claude,
    years_back: int = 3,
    refs: Sequence[bytes] = (),
    workers: int = 6,
    limit: Optional[int] = None,
):
    root = Path(folder).expanduser()
    if not root.exists():
        raise SystemExit(f"Folder not found: {root}")
    since = datetime.now(timezone.utc) - timedelta(days=365 * years_back)
    jobs = []
    skipped_old = 0
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in PHOTO_EXTS or "-edited" in path.stem:
            continue
        key = "takeout|" + str(path.relative_to(root))
        if store.is_processed("photo", key):
            continue
        taken = _takeout_date(path)
        if taken and taken < since:
            skipped_old += 1
            continue
        jobs.append((key, path, taken.date().isoformat() if taken else None))
        if limit and len(jobs) >= limit:
            break
    log.info("Takeout: %d new photos to scan (%d older than %d years skipped).", len(jobs), skipped_old, years_back)

    def fn(key, path, taken):
        return process_photo(key, path.read_bytes(), taken, path.name, store, claude, refs)

    _run_pool(jobs, fn, store, workers, "Takeout")


# ---------------- Google Photos Picker ----------------

PICKER_SCOPE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly"
PICKER_API = "https://photospicker.googleapis.com/v1"


def _google_session(client_file: str):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_path = Path("credentials/google_token.json")
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), [PICKER_SCOPE])
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            from google.auth.transport.requests import Request

            creds.refresh(Request())
        else:
            if not Path(client_file).exists():
                raise SystemExit(
                    f"Missing {client_file}. See the README section 'Google Photos picker setup'."
                )
            flow = InstalledAppFlow.from_client_secrets_file(client_file, [PICKER_SCOPE])
            creds = flow.run_local_server(port=0)
        token_path.parent.mkdir(exist_ok=True)
        token_path.write_text(creds.to_json())
    return AuthorizedSession(creds)


def _duration_seconds(value: Optional[str], default: float) -> float:
    try:
        return float(str(value).rstrip("s"))
    except Exception:
        return default


def scan_picker(
    store: Store,
    claude: Claude,
    client_file: str,
    refs: Sequence[bytes] = (),
    workers: int = 6,
):
    session = _google_session(client_file)
    resp = session.post(f"{PICKER_API}/sessions", json={})
    resp.raise_for_status()
    picker = resp.json()
    print("\nOpening Google Photos so you can pick outfit photos.")
    print("If it does not open, visit this link:\n  " + picker["pickerUri"] + "\n")
    print("Select your photos (up to 2,000 at a time), tap Done, then come back here.\n")
    webbrowser.open(picker["pickerUri"])

    poll = picker.get("pollingConfig", {})
    interval = _duration_seconds(poll.get("pollInterval"), 5)
    deadline = time.time() + _duration_seconds(poll.get("timeoutIn"), 1800)
    while time.time() < deadline:
        state = session.get(f"{PICKER_API}/sessions/{picker['id']}").json()
        if state.get("mediaItemsSet"):
            break
        time.sleep(interval)
    else:
        raise SystemExit("Timed out waiting for you to pick photos. Run the command again.")

    items, page_token = [], None
    while True:
        params = {"sessionId": picker["id"], "pageSize": 100}
        if page_token:
            params["pageToken"] = page_token
        page = session.get(f"{PICKER_API}/mediaItems", params=params).json()
        items.extend(page.get("mediaItems", []))
        page_token = page.get("nextPageToken")
        if not page_token:
            break

    jobs = []
    for it in items:
        mf = it.get("mediaFile", {})
        if not mf.get("mimeType", "").startswith("image/"):
            continue
        key = "picker|" + it["id"]
        if store.is_processed("photo", key):
            continue
        taken = (it.get("createTime") or "")[:10] or None
        jobs.append((key, mf["baseUrl"], taken, mf.get("filename", it["id"])))
    log.info("Picker: %d new photos selected.", len(jobs))

    def fn(key, base_url, taken, filename):
        data = session.get(base_url + f"=w{SEND_EDGE * 2}-h{SEND_EDGE * 2}").content
        return process_photo(key, data, taken, filename, store, claude, refs)

    try:
        _run_pool(jobs, fn, store, workers, "Picker")
    finally:
        session.delete(f"{PICKER_API}/sessions/{picker['id']}")
