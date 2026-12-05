"""Read photos from a Google Takeout export: zip files (including large zip64
archives split into parts), an unzipped folder, or a folder full of zips."""

from __future__ import annotations

import json
import logging
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from PIL import Image

log = logging.getLogger(__name__)

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}


@dataclass
class TakeoutPhoto:
    key: str  # stable id, the same whether the export is zipped or unzipped
    name: str
    taken: Optional[datetime]
    read: Callable[[], bytes]


def _stable_key(internal_path: str) -> str:
    """'Takeout/Google Photos/Trip/IMG_1.jpg' -> 'takeout|Google Photos/Trip/IMG_1.jpg'."""
    parts = PurePosixPath(internal_path).parts
    if "Google Photos" in parts:
        parts = parts[parts.index("Google Photos") :]
    return "takeout|" + "/".join(parts)


def _is_photo(name: str) -> bool:
    p = PurePosixPath(name)
    return p.suffix.lower() in PHOTO_EXTS and not p.stem.lower().endswith("-edited")


def _sidecar_entry(folder: str, raw: bytes) -> Optional[Tuple[Tuple[str, str], datetime]]:
    """Takeout writes a JSON file beside each photo. Its 'title' is the photo's
    original filename, which is more reliable than guessing the JSON's own name
    (Google shortens long names and adds '.supplemental-metadata')."""
    try:
        meta = json.loads(raw)
        title = meta["title"]
        ts = int(meta["photoTakenTime"]["timestamp"])
    except Exception:
        return None
    return (folder, title), datetime.fromtimestamp(ts, tz=timezone.utc)


def _exif_date(data: bytes) -> Optional[datetime]:
    import io

    try:
        exif = Image.open(io.BytesIO(data)).getexif()
        raw = exif.get(36867) or exif.get(306)
        if raw:
            return datetime.strptime(str(raw)[:19], "%Y:%m:%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        pass
    return None


class _Zip:
    """A zip that several worker threads can read from safely."""

    def __init__(self, path: Path):
        self.path = path
        self.zf = zipfile.ZipFile(path)  # zip64 is handled automatically
        self.lock = threading.Lock()

    def read(self, name: str) -> bytes:
        with self.lock:
            return self.zf.read(name)


def _collect_sources(inputs: Sequence[str]) -> Tuple[List[Path], List[Path]]:
    zips, folders = [], []
    for raw in inputs:
        p = Path(raw).expanduser()
        if not p.exists():
            raise SystemExit(f"Not found: {p}")
        if p.is_file():
            if not zipfile.is_zipfile(p):
                raise SystemExit(f"{p.name} is not a zip file.")
            zips.append(p)
        else:
            folders.append(p)
            zips.extend(sorted(z for z in p.rglob("*.zip") if zipfile.is_zipfile(z)))
    return zips, folders


def iter_takeout(inputs: Sequence[str]) -> Iterator[TakeoutPhoto]:
    zips, folders = _collect_sources(inputs)
    if zips:
        log.info("Reading %d zip file(s) without unzipping.", len(zips))

    # Pass 1: index the date sidecars from every part, since a photo and its
    # JSON can land in different zip parts.
    dates: Dict[Tuple[str, str], datetime] = {}
    opened = [_Zip(z) for z in zips]
    for z in opened:
        for info in z.zf.infolist():
            if info.filename.lower().endswith(".json") and info.file_size < 1_000_000:
                folder = str(PurePosixPath(info.filename).parent)
                entry = _sidecar_entry(_stable_key(folder), z.read(info.filename))
                if entry:
                    dates[entry[0]] = entry[1]
    for root in folders:
        for f in root.rglob("*.json"):
            if f.stat().st_size < 1_000_000:
                rel = f.relative_to(root.parent).parent.as_posix()
                entry = _sidecar_entry(_stable_key(rel), f.read_bytes())
                if entry:
                    dates[entry[0]] = entry[1]

    def lookup(key: str) -> Optional[datetime]:
        p = PurePosixPath(key.split("|", 1)[1])
        return dates.get(("takeout|" + str(p.parent), p.name))

    # Pass 2: the photos themselves
    seen = set()
    for z in opened:
        for info in z.zf.infolist():
            if info.is_dir() or not _is_photo(info.filename):
                continue
            key = _stable_key(info.filename)
            if key in seen:
                continue
            seen.add(key)
            yield TakeoutPhoto(
                key=key,
                name=PurePosixPath(info.filename).name,
                taken=lookup(key),
                read=(lambda z=z, n=info.filename: z.read(n)),
            )
    for root in folders:
        for f in sorted(root.rglob("*")):
            if not f.is_file() or not _is_photo(f.name):
                continue
            key = _stable_key(f.relative_to(root.parent).as_posix())
            if key in seen:
                continue
            seen.add(key)
            yield TakeoutPhoto(key=key, name=f.name, taken=lookup(key), read=f.read_bytes)


def photo_date(photo: TakeoutPhoto) -> Optional[datetime]:
    """Sidecar date if we have it, otherwise the camera's own date (reads the file)."""
    return photo.taken or _exif_date(photo.read())
