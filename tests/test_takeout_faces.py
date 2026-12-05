"""Tests for reading Takeout zips (zip64, split parts) and for face matching."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

from closet.faces import FaceCheck, FaceMatch
from closet.photos import PhotoContext, process_photo
from closet.store import Store
from closet.takeout import iter_takeout, photo_date

from .test_pipeline import FakeClaude, _photo_bytes, claude  # noqa: F401  (fixture)


def _jpeg(color="red"):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, "JPEG")
    return buf.getvalue()


def _sidecar(title, when):
    return json.dumps({"title": title, "photoTakenTime": {"timestamp": str(int(when.timestamp()))}})


def test_split_zip64_takeout_reads_dates_across_parts(tmp_path):
    when = datetime(2025, 7, 4, tzinfo=timezone.utc)
    base = "Takeout/Google Photos/Photos from 2025/"
    # Part 1 has the photo; its date sidecar landed in part 2 (this really happens)
    with zipfile.ZipFile(tmp_path / "takeout-001.zip", "w") as z:
        with z.open(base + "IMG_0001.HEIC.jpg", "w", force_zip64=True) as f:
            f.write(_jpeg())
        z.writestr(base + "IMG_0001-edited.jpg", _jpeg())  # edited copies are skipped
        z.writestr(base + "clip.mp4", b"not a photo")
    with zipfile.ZipFile(tmp_path / "takeout-002.zip", "w") as z:
        z.writestr(base + "IMG_0001.HEIC.jpg.supplemental-metad.json", _sidecar("IMG_0001.HEIC.jpg", when))
        with z.open(base + "IMG_0002.jpg", "w", force_zip64=True) as f:
            f.write(_jpeg("blue"))

    photos = list(iter_takeout([str(tmp_path)]))  # a folder full of zips
    assert sorted(p.name for p in photos) == ["IMG_0001.HEIC.jpg", "IMG_0002.jpg"]
    first = next(p for p in photos if p.name == "IMG_0001.HEIC.jpg")
    assert first.key == "takeout|Google Photos/Photos from 2025/IMG_0001.HEIC.jpg"
    assert photo_date(first) == when
    assert Image.open(io.BytesIO(first.read())).size == (64, 64)

    # The same export unzipped gives the same keys, so nothing is scanned twice
    out = tmp_path / "unzipped"
    for z in tmp_path.glob("*.zip"):
        zipfile.ZipFile(z).extractall(out)
    keys_unzipped = {p.key for p in iter_takeout([str(out / "Takeout")])}
    assert keys_unzipped == {p.key for p in photos}


class StubMatcher:
    def __init__(self, check):
        self._check = check

    def check(self, img):
        return self._check


def test_photos_without_me_are_skipped_for_free(claude, tmp_path):  # noqa: F811
    store = Store(tmp_path)
    ctx = PhotoContext(store=store, claude=claude, matcher=StubMatcher(FaceCheck(faces_found=3, matches=[])))
    assert process_photo("k1", _photo_bytes(), None, "group.jpg", ctx) == (0, 1)
    assert FakeClaude.requests == []  # Claude never called
    assert ctx.already_done("k1")
    ctx.rescan_skipped = True
    assert not ctx.already_done("k1")


def test_owner_face_box_is_sent_to_claude(claude, tmp_path):  # noqa: F811
    store = Store(tmp_path)
    # Original photo is 1600x1200, sent at 1024x768, so the box is scaled by 0.64
    check = FaceCheck(faces_found=2, matches=[FaceMatch(box=(500, 100, 700, 300), score=0.7)])
    ctx = PhotoContext(store=store, claude=claude, matcher=StubMatcher(check))
    FakeClaude.replies.append({"owner_visible": True, "items": []})
    assert process_photo("k2", _photo_bytes(), None, "me.jpg", ctx) == (0, 0)
    system = FakeClaude.requests[0]["body"]["system"]
    assert "(320,64) to (448,192)" in system


models_ready = Path("models/face_recognition_sface_2021dec.onnx").exists()


@pytest.mark.skipif(not models_ready, reason="face models not downloaded")
def test_real_face_matching():
    skimage_data = pytest.importorskip("skimage.data")
    from closet.faces import FaceMatcher

    me = Image.fromarray(skimage_data.astronaut())
    matcher = FaceMatcher([me])

    # Same person, smaller, inside a bigger photo
    scene = Image.new("RGB", (2400, 1600), "gray")
    scene.paste(me.resize((400, 400)), (1500, 900))
    check = matcher.check(scene)
    assert check.is_me
    x1, y1, x2, y2 = check.matches[0].box
    assert 1500 <= x1 < x2 <= 1900 and 900 <= y1 < y2 <= 1300

    # No people at all
    coffee = Image.fromarray(skimage_data.coffee())
    assert matcher.check(coffee).faces_found == 0
