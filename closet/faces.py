"""Find your face in photos, entirely on your own computer.

Uses two small open models from OpenCV: YuNet (finds faces) and SFace (tells
whose face it is). Your reference photos are turned into a face "fingerprint",
and each photo is checked against it before anything is sent to Claude. Photos
you are not in are skipped, which saves a lot of time and money on big
libraries. No face data leaves your computer.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import numpy as np
import requests
from PIL import Image

log = logging.getLogger(__name__)

MODELS_DIR = Path("models")
MODELS = {
    "detector": (
        "face_detection_yunet_2023mar.onnx",
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "recognizer": (
        "face_recognition_sface_2021dec.onnx",
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}

# OpenCV's recommended cutoff for "same person" with SFace cosine similarity.
DEFAULT_THRESHOLD = 0.363
# Photos are checked at this size. Larger finds smaller faces in group shots but is slower.
DETECT_EDGE = 1600


def _model_path(kind: str) -> str:
    name, url, sha = MODELS[kind]
    path = MODELS_DIR / name
    if not path.exists():
        MODELS_DIR.mkdir(exist_ok=True)
        log.info("Downloading face model %s (one time only)...", name)
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        if hashlib.sha256(r.content).hexdigest() != sha:
            raise SystemExit(f"Face model {name} did not download correctly. Try again.")
        path.write_bytes(r.content)
    return str(path)


@dataclass
class FaceMatch:
    box: Tuple[int, int, int, int]  # x1, y1, x2, y2 in the checked image's pixels
    score: float


@dataclass
class FaceCheck:
    faces_found: int
    matches: List[FaceMatch]

    @property
    def is_me(self) -> bool:
        return bool(self.matches)


class FaceMatcher:
    def __init__(self, reference_images: Sequence[Image.Image], threshold: float = DEFAULT_THRESHOLD):
        os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")  # hide harmless OpenCV notices
        import cv2  # imported here so the rest of the tool works without OpenCV

        self.cv2 = cv2
        self.threshold = threshold
        self.detector = cv2.FaceDetectorYN.create(_model_path("detector"), "", (320, 320), 0.8, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(_model_path("recognizer"), "")
        self.refs: List[np.ndarray] = []
        for n, img in enumerate(reference_images, 1):
            faces = self._detect(self._to_bgr(img))
            if len(faces) == 0:
                log.warning("No face found in reference photo %d. Try a clearer, front-facing photo.", n)
                continue
            if len(faces) > 1:
                log.warning("Reference photo %d has %d faces; using the largest. A solo photo works best.", n, len(faces))
            biggest = max(faces, key=lambda f: f[2] * f[3])
            self.refs.append(self._embed(self._to_bgr(img), biggest))
        if not self.refs:
            raise SystemExit(
                "Could not find your face in any reference photo. Add 2 or 3 clear, "
                "front-facing photos of yourself under me_reference_photos in config.yaml."
            )
        log.info("Face matching is on, using %d reference photo(s).", len(self.refs))

    # ---- internals ----
    def _to_bgr(self, img: Image.Image) -> np.ndarray:
        img = img.convert("RGB")
        if max(img.size) > DETECT_EDGE:
            img = img.copy()
            img.thumbnail((DETECT_EDGE, DETECT_EDGE))
        return np.ascontiguousarray(np.asarray(img)[:, :, ::-1])

    def _detect(self, bgr: np.ndarray) -> np.ndarray:
        h, w = bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(bgr)
        return faces if faces is not None else np.empty((0, 15))

    def _embed(self, bgr: np.ndarray, face: np.ndarray) -> np.ndarray:
        aligned = self.recognizer.alignCrop(bgr, face)
        return self.recognizer.feature(aligned)

    # ---- public ----
    def check(self, img: Image.Image) -> FaceCheck:
        """Look for the owner's face. Boxes are returned in `img`'s own pixel size."""
        bgr = self._to_bgr(img)
        scale = img.width / bgr.shape[1]
        faces = self._detect(bgr)
        matches = []
        for face in faces:
            feat = self._embed(bgr, face)
            score = max(
                self.recognizer.match(ref, feat, self.cv2.FaceRecognizerSF_FR_COSINE) for ref in self.refs
            )
            if score >= self.threshold:
                x, y, w, h = face[:4]
                matches.append(
                    FaceMatch(
                        box=(int(x * scale), int(y * scale), int((x + w) * scale), int((y + h) * scale)),
                        score=float(score),
                    )
                )
        matches.sort(key=lambda m: -m.score)
        return FaceCheck(faces_found=len(faces), matches=matches)


def load_matcher(paths: Sequence[str], threshold: Optional[float] = None) -> Optional[FaceMatcher]:
    images = []
    for p in paths or []:
        path = Path(p).expanduser()
        if not path.exists():
            log.warning("Reference photo not found: %s", path)
            continue
        from PIL import ImageOps

        images.append(ImageOps.exif_transpose(Image.open(path)))
    if not images:
        return None
    return FaceMatcher(images, threshold or DEFAULT_THRESHOLD)
