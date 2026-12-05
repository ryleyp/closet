"""Simple JSON storage in the data/ folder, so runs can be stopped and resumed."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Dict, List

from .models import ClosetItem, Sighting

DATA_DIR = Path(os.environ.get("CLOSET_DATA_DIR", "data"))
IMAGES_DIR = DATA_DIR / "images"


class Store:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "images").mkdir(exist_ok=True)
        self._lock = threading.Lock()
        self.sightings: Dict[str, Sighting] = {
            s["id"]: Sighting(**s) for s in self._read("sightings.json", [])
        }
        # Which emails / photos have already been processed (so reruns are cheap)
        self.processed: Dict[str, List[str]] = self._read(
            "processed.json", {"email": [], "photo": []}
        )
        self._processed_sets = {k: set(v) for k, v in self.processed.items()}

    # ---- file helpers ----
    def _read(self, name, default):
        p = self.dir / name
        if p.exists():
            return json.loads(p.read_text())
        return default

    def _write(self, name, obj):
        tmp = self.dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj, indent=2, default=str))
        tmp.replace(self.dir / name)

    # ---- processed tracking ----
    def is_processed(self, kind: str, key: str) -> bool:
        return key in self._processed_sets.setdefault(kind, set())

    def mark_processed(self, kind: str, key: str):
        with self._lock:
            if key not in self._processed_sets.setdefault(kind, set()):
                self._processed_sets[kind].add(key)
                self.processed.setdefault(kind, []).append(key)

    # ---- sightings ----
    def add_sightings(self, items: List[Sighting]):
        with self._lock:
            for s in items:
                self.sightings[s.id] = s

    def save(self):
        with self._lock:
            self._write("sightings.json", [s.model_dump() for s in self.sightings.values()])
            self._write("processed.json", self.processed)

    # ---- final closet ----
    def save_closet(self, items: List[ClosetItem]):
        self._write("closet.json", [i.model_dump() for i in items])

    def load_closet(self) -> List[ClosetItem]:
        return [ClosetItem(**i) for i in self._read("closet.json", [])]
