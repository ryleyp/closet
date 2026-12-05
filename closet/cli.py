"""Command line entry point. Run `python -m closet --help`."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .store import Store


def load_config(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        sys.exit(f"Could not find {path}. Copy config.example.yaml to config.yaml and fill it in.")
    return yaml.safe_load(p.read_text()) or {}


def main(argv=None):
    load_dotenv()
    ap = argparse.ArgumentParser(prog="python -m closet", description="Build your closet from emails and photos.")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("emails", help="Scan your email accounts for clothing orders")
    e.add_argument("--account", help="Only scan the account with this name")
    e.add_argument("--limit", type=int, help="Only read this many new emails per account (good for a test run)")

    t = sub.add_parser("photos-takeout", help="Scan a Google Takeout photo folder")
    t.add_argument("folder", help="Path to the unzipped Takeout folder")
    t.add_argument("--limit", type=int, help="Only scan this many new photos (good for a test run)")

    sub.add_parser("photos-pick", help="Pick photos in Google Photos and scan them")

    b = sub.add_parser("build", help="Merge duplicates and build the closet web page")
    b.add_argument("--no-ai-merge", action="store_true", help="Merge with simple name matching instead of Claude")

    sub.add_parser("page", help="Rebuild only the web page from the saved closet")

    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )
    for noisy in ("httpx", "httpx2", "anthropic", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    store = Store()

    if args.cmd == "page":
        from .site import render

        print(f"Closet page: {render(store, store.load_closet()).resolve()}")
        return

    cfg = load_config(args.config)
    from .ai import Claude

    claude = Claude(cfg.get("model") or "claude-opus-5-5")
    years = int(cfg.get("years_back", 3))

    if args.cmd == "emails":
        from .email_source import scan_account

        accounts = cfg.get("email_accounts") or []
        if args.account:
            accounts = [a for a in accounts if a["name"].lower() == args.account.lower()]
        if not accounts:
            sys.exit("No email accounts to scan. Check email_accounts in config.yaml.")
        for acct in accounts:
            try:
                scan_account(acct, store, claude, years_back=years, limit=args.limit)
            except Exception as ex:
                logging.error("Could not scan %s: %s", acct.get("name"), ex)

    elif args.cmd in ("photos-takeout", "photos-pick"):
        from .photos import load_reference_photos, scan_picker, scan_takeout

        refs = load_reference_photos(cfg.get("me_reference_photos") or [])
        if args.cmd == "photos-takeout":
            scan_takeout(args.folder, store, claude, years_back=years, refs=refs, limit=args.limit)
        else:
            scan_picker(store, claude, cfg.get("google_oauth_client_file", "credentials/google_oauth_client.json"), refs=refs)

    elif args.cmd == "build":
        from .merge import build_closet
        from .site import render

        items = build_closet(store, None if args.no_ai_merge else claude)
        print(f"\nYour closet has {len(items)} items.")
        print(f"Open this file in your browser: {render(store, items).resolve()}")
        return

    print("\nDone. Run `python -m closet build` to update your closet page.")
