"""Offline tests: a tiny fake Claude server checks the requests we send and the
pipeline end to end (email parsing, photo cropping, merging, page rendering).

Run with:  python -m pytest -q
"""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PIL import Image

from closet import ai as ai_mod
from closet.email_source import parse_message
from closet.merge import build_closet
from closet.models import Sighting
from closet.photos import PhotoContext, process_photo
from closet.site import render
from closet.store import Store

ORDER_EMAIL = b"""From: Everlane <orders@everlane.com>
To: me@example.com
Subject: Your order #12345 has shipped
Date: Tue, 14 Mar 2025 10:00:00 -0000
Message-ID: <abc@everlane.com>
MIME-Version: 1.0
Content-Type: text/html; charset=utf-8

<html><body><img src="https://cdn.everlane.com/logo.png" width="120">
<p>Thanks for your order!</p>
<img src="https://cdn.everlane.com/p/cheeky-jean.jpg" alt="The Way-High Jean" width="200">
<p>The Way-High Jean, Vintage Blue, Size 27, $98.00</p>
<img src="https://track.example.com/pixel.gif" width="1" height="1">
</body></html>
"""


class FakeClaude(BaseHTTPRequestHandler):
    requests: list = []
    replies: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeClaude.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
        payload = FakeClaude.replies.pop(0)
        resp = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10},
        }
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture()
def claude(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), FakeClaude)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    FakeClaude.requests.clear()
    FakeClaude.replies.clear()
    yield ai_mod.Claude()
    server.shutdown()


def test_parse_order_email_filters_logos_and_pixels():
    msg = parse_message(ORDER_EMAIL)
    assert msg["subject"] == "Your order #12345 has shipped"
    assert msg["date"] == "2025-03-14"
    assert "Way-High Jean" in msg["text"]
    assert [i["url"] for i in msg["images"]] == ["https://cdn.everlane.com/p/cheeky-jean.jpg"]


def test_email_request_shape(claude):
    FakeClaude.replies.append(
        {
            "is_clothing_order": True,
            "kind": "purchase",
            "retailer": "Everlane",
            "order_number": "12345",
            "items": [
                {"name": "The Way-High Jean", "category": "Bottoms", "brand": "Everlane",
                 "color": "Vintage Blue", "size": "27", "price": 98.0, "currency": "USD",
                 "quantity": 1, "image_url": "https://cdn.everlane.com/p/cheeky-jean.jpg"}
            ],
        }
    )
    msg = parse_message(ORDER_EMAIL)
    out = claude.extract_email(msg["subject"], msg["sender"], msg["date"], msg["text"], msg["images"])
    assert out.items[0].name == "The Way-High Jean"
    req = FakeClaude.requests[0]
    assert req["body"]["model"] == "claude-opus-5-5"
    assert req["body"]["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in req["headers"].get("anthropic-beta", "")
    assert req["body"]["output_config"]["format"]["type"] == "json_schema"


def _photo_bytes(w=1600, h=1200):
    img = Image.new("RGB", (w, h), "white")
    for x in range(400, 800):
        for y in range(300, 700, 4):
            img.putpixel((x, y), (200, 30, 30))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def test_photo_then_merge_then_page(claude, tmp_path):
    store = Store(tmp_path)
    # Photo: image is shrunk to 1024x768 before sending; box is in those pixels
    FakeClaude.replies.append(
        {"owner_visible": True, "items": [
            {"name": "Red Striped Tee", "category": "Tops", "color": "Red",
             "box": {"x1": 256, "y1": 192, "x2": 512, "y2": 448}}]}
    )
    ctx = PhotoContext(store=store, claude=claude)
    assert process_photo("takeout|a.jpg", _photo_bytes(), "2025-06-01", "a.jpg", ctx) == (1, 0)
    sent = FakeClaude.requests[0]["body"]["system"]
    assert "1024x768" in sent
    s = next(iter(store.sightings.values()))
    crop = Image.open(tmp_path / s.image)
    assert 250 < crop.width < 320 and 250 < crop.height < 320

    # Add an email purchase of the same tee, plus a returned dress
    store.add_sightings([
        Sighting(id="e_1", source="email", name="Striped Crew Tee", category="Tops", color="Red",
                 price=30.0, date="2025-05-01", retailer="J.Crew"),
        Sighting(id="e_2", source="email", name="Slip Dress", category="Dresses", date="2025-05-02"),
        Sighting(id="e_3", source="email", name="Slip Dress", category="Dresses", returned=True, date="2025-05-20"),
    ])
    FakeClaude.replies.append({"groups": [{"member_ids": ["e_2", "e_3"], "name": "Slip Dress", "category": "Dresses"}]})
    FakeClaude.replies.append({"groups": [{"member_ids": ["e_1", s.id], "name": "Red Striped Crew Tee",
                                           "category": "Tops", "brand": "J.Crew", "color": "Red"}]})
    items = build_closet(store, claude)
    assert [i.name for i in items] == ["Red Striped Crew Tee"]  # returned dress removed
    assert items[0].sources == ["email", "photo"] and items[0].times_photographed == 1
    assert items[0].price == 30.0

    page = render(store, items).read_text()
    assert "Red Striped Crew Tee" in page and "__CLOSET_DATA__" not in page
    assert "—" not in page  # no em dashes


def test_phone_backup_has_items_and_pictures(tmp_path):
    from closet.backup import write_backup
    from closet.models import ClosetItem

    store = Store(tmp_path)
    Image.new("RGB", (1200, 1500), "green").save(tmp_path / "images" / "x.jpg")
    items = [
        ClosetItem(id="c_1", name="Green Wrap Dress", category="Dresses", image="images/x.jpg", sources=["photo"]),
        ClosetItem(id="c_2", name="Black Belt", category="Accessories", sources=["email"]),
    ]
    doc = json.loads(write_backup(store, items).read_text())
    assert doc["format"] == "my-closet-backup" and doc["source"] == "computer"
    a, b = doc["items"]
    assert a["image_data"].startswith("data:image/jpeg;base64,") and b["image_data"] is None
    assert "sighting_ids" not in a and "image" not in a
