"""Read order emails from any IMAP account (Gmail, Outlook, Yahoo, iCloud, or custom)."""

from __future__ import annotations

import email
import email.utils
import hashlib
import imaplib
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from email.header import decode_header, make_header
from typing import Iterator, List, Optional, Tuple

from bs4 import BeautifulSoup

from .ai import Claude
from .models import Sighting
from .store import Store

log = logging.getLogger(__name__)

IMAP_HOSTS = {
    "gmail": ("imap.gmail.com", 993),
    "outlook": ("outlook.office365.com", 993),
    "hotmail": ("outlook.office365.com", 993),
    "yahoo": ("imap.mail.yahoo.com", 993),
    "icloud": ("imap.mail.me.com", 993),
    "aol": ("imap.aol.com", 993),
}

# Subject words that suggest an order. Kept broad on purpose; Claude does the real filtering.
SUBJECT_TERMS = [
    "order", "shipped", "shipping", "delivered", "receipt", "purchase",
    "confirmation", "on its way", "on the way", "return", "refund", "thank you for shopping",
]

# Senders/subjects we can skip without asking Claude (saves time and money).
SKIP_PATTERNS = re.compile(
    r"(uber eats|doordash|grubhub|instacart|lyft|uber trip|airline|flight|hotel|"
    r"booking\.com|airbnb|venmo|paypal transfer|bank|statement|bill pay|utility|"
    r"subscription renewal|app store|google play|steam|playstation|xbox)",
    re.I,
)


def _decode(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _imap_date(d: date) -> str:
    return d.strftime("%d-%b-%Y")


def connect(account: dict) -> imaplib.IMAP4_SSL:
    provider = account.get("provider", "custom").lower()
    if provider in IMAP_HOSTS:
        host, port = IMAP_HOSTS[provider]
    else:
        host, port = account["imap_host"], int(account.get("imap_port", 993))
    password = os.environ.get(account["password_env"])
    if not password:
        raise SystemExit(
            f"No password found for {account['name']}. Add {account['password_env']}=... to your .env file."
        )
    conn = imaplib.IMAP4_SSL(host, port)
    conn.login(account["address"], password)
    return conn


def _search_folders(conn: imaplib.IMAP4_SSL, provider: str) -> List[str]:
    """Search the main inbox, plus Gmail's All Mail so archived receipts are found too."""
    if provider == "gmail":
        typ, data = conn.list()
        for line in data or []:
            text = line.decode(errors="ignore")
            if "\\All" in text:
                return [text.split(' "/" ')[-1].strip()]
        return ['"[Gmail]/All Mail"']
    return ["INBOX", "Archive"]


def find_order_emails(conn, provider: str, since: date) -> Iterator[Tuple[str, bytes]]:
    for folder in _search_folders(conn, provider):
        typ, _ = conn.select(folder, readonly=True)
        if typ != "OK":
            continue
        if provider == "gmail":
            # Gmail's own search is far better than plain IMAP search.
            query = (
                f'after:{since.strftime("%Y/%m/%d")} '
                "(category:purchases OR subject:(order OR shipped OR receipt OR return OR refund OR delivered)) "
                "-category:promotions"
            )
            typ, data = conn.uid("SEARCH", "X-GM-RAW", f'"{query}"')
        else:
            ors = None
            for term in SUBJECT_TERMS:
                clause = f'SUBJECT "{term}"'
                ors = clause if ors is None else f"OR {ors} {clause}"
            typ, data = conn.uid("SEARCH", None, f"SINCE {_imap_date(since)} ({ors})")
        if typ != "OK" or not data or not data[0]:
            continue
        for uid in data[0].split():
            yield folder, uid


def _html_to_text_and_images(html: str) -> Tuple[str, List[dict]]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["style", "script", "head"]):
        tag.decompose()
    images = []
    seen = set()
    for img in soup.find_all("img"):
        src = (img.get("src") or "").strip()
        if not src.startswith("http") or src in seen:
            continue
        w, h = img.get("width"), img.get("height")
        try:
            if (w and int(str(w).rstrip("px")) < 40) or (h and int(str(h).rstrip("px")) < 40):
                continue  # tracking pixels and tiny icons
        except ValueError:
            pass
        if re.search(r"(logo|icon|pixel|spacer|social|facebook|instagram|twitter|tiktok|pinterest|youtube)", src, re.I):
            continue
        seen.add(src)
        images.append({"url": src, "alt": (img.get("alt") or "").strip()[:120]})
    text = soup.get_text("\n")
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip(), images[:40]


def parse_message(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw)
    html, plain = None, None
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment":
            continue
        try:
            payload = part.get_payload(decode=True)
        except Exception:
            payload = None
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        body = payload.decode(charset, errors="replace")
        if ctype == "text/html" and html is None:
            html = body
        elif ctype == "text/plain" and plain is None:
            plain = body
    images: List[dict] = []
    if html:
        text, images = _html_to_text_and_images(html)
    else:
        text = plain or ""
    dt = email.utils.parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
    return {
        "message_id": (msg["Message-ID"] or "").strip(),
        "subject": _decode(msg["Subject"]),
        "sender": _decode(msg["From"]),
        "date": dt.date().isoformat() if dt else None,
        "text": text,
        "images": images,
    }


def scan_account(account: dict, store: Store, claude: Claude, years_back: int = 3, workers: int = 6, limit: Optional[int] = None):
    provider = account.get("provider", "custom").lower()
    since = date.today() - timedelta(days=365 * years_back)
    log.info("Connecting to %s (%s)...", account["name"], account["address"])
    conn = connect(account)

    todo = []
    for folder, uid in find_order_emails(conn, provider, since):
        conn.select(folder, readonly=True)
        typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if typ != "OK" or not data or not isinstance(data[0], tuple):
            continue
        msg = parse_message(data[0][1])
        key = account["address"] + "|" + (msg["message_id"] or f"{folder}:{uid.decode()}")
        if store.is_processed("email", key):
            continue
        if SKIP_PATTERNS.search(msg["sender"] + " " + msg["subject"]):
            store.mark_processed("email", key)
            continue
        todo.append((key, msg))
        if limit and len(todo) >= limit:
            break
    conn.logout()
    log.info("%s: %d new candidate emails to read.", account["name"], len(todo))

    def work(key_msg):
        key, msg = key_msg
        result = claude.extract_email(msg["subject"], msg["sender"], msg["date"] or "", msg["text"], msg["images"])
        return key, msg, result

    found = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, km) for km in todo]
        for i, fut in enumerate(as_completed(futures), 1):
            try:
                key, msg, result = fut.result()
            except Exception as e:  # keep going if one email fails
                log.warning("Skipping an email after an error: %s", e)
                continue
            sightings = []
            if result and result.is_clothing_order and result.kind in ("purchase", "return"):
                for n, item in enumerate(result.items):
                    sid = "e_" + hashlib.sha1(f"{key}|{n}|{item.name}".encode()).hexdigest()[:12]
                    sightings.append(
                        Sighting(
                            id=sid,
                            source="email",
                            name=item.name,
                            category=item.category,
                            brand=item.brand,
                            color=item.color,
                            size=item.size,
                            price=item.price,
                            currency=item.currency,
                            date=msg["date"],
                            retailer=result.retailer,
                            order_number=result.order_number,
                            account=account["name"],
                            image_url=item.image_url,
                            returned=result.kind == "return",
                            origin=msg["subject"],
                        )
                    )
            store.add_sightings(sightings)
            store.mark_processed("email", key)
            found += len(sightings)
            if i % 20 == 0:
                store.save()
                log.info("  read %d/%d emails, %d items so far", i, len(todo), found)
    store.save()
    log.info("%s: done. Found %d clothing line items.", account["name"], found)
