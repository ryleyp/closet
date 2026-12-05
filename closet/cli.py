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

    t = sub.add_parser("photos-takeout", help="Scan Google Takeout zip files or folder")
    t.add_argument("paths", nargs="+", help="Takeout .zip file(s), an unzipped folder, or a folder of zips")
    t.add_argument("--limit", type=int, help="Only scan this many new photos (good for a test run)")

    pk = sub.add_parser("photos-pick", help="Pick photos in Google Photos and scan them")

    for sp in (t, pk):
        sp.add_argument("--no-face-match", action="store_true", help="Turn off face matching for this run")
        sp.add_argument("--rescan-skipped", action="store_true", help="Recheck photos that were skipped because your face was not found")

    fc = sub.add_parser("face-test", help="Check face matching on a few photos before a big run")
    fc.add_argument("photos", nargs="+", help="Photo files to test")

    b = sub.add_parser("build", help="Merge duplicates and build the closet web page")
    b.add_argument("--no-ai-merge", action="store_true", help="Merge with simple name matching instead of Claude")

    sub.add_parser("page", help="Rebuild the web page and phone backup from the saved closet")

    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )
    for noisy in ("httpx", "httpx2", "anthropic", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    store = Store()

    if args.cmd == "page":
        from .backup import write_backup
        from .site import render

        items = store.load_closet()
        print(f"Closet page: {render(store, items).resolve()}")
        print(f"Phone app backup: {write_backup(store, items).resolve()}")
        return

    cfg = load_config(args.config)

    if args.cmd == "face-test":
        from . import photos  # noqa: F401  (enables iPhone HEIC photos)
        from .faces import load_matcher
        from .photos import open_image

        matcher = load_matcher(cfg.get("me_reference_photos") or [], cfg.get("face_match_threshold"))
        if not matcher:
            sys.exit("Add photos of yourself under me_reference_photos in config.yaml first.")
        for p in args.photos:
            check = matcher.check(open_image(Path(p).expanduser().read_bytes()))
            best = f" (match score {check.matches[0].score:.2f})" if check.matches else ""
            verdict = "YOU ARE IN THIS PHOTO" if check.is_me else "not you"
            print(f"{Path(p).name}: {check.faces_found} face(s) found, {verdict}{best}")
        return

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
        from .photos import PhotoContext, load_reference_photos, scan_picker, scan_takeout

        ref_paths = cfg.get("me_reference_photos") or []
        matcher = None
        if ref_paths and cfg.get("face_match", True) and not args.no_face_match:
            from .faces import load_matcher

            matcher = load_matcher(ref_paths, cfg.get("face_match_threshold"))
        ctx = PhotoContext(
            store=store,
            claude=claude,
            refs=[] if matcher else load_reference_photos(ref_paths),
            matcher=matcher,
            keep_faceless=bool(cfg.get("keep_photos_without_faces", False)),
            rescan_skipped=args.rescan_skipped,
        )
        if args.cmd == "photos-takeout":
            scan_takeout(args.paths, ctx, years_back=years, limit=args.limit)
        else:
            scan_picker(ctx, cfg.get("google_oauth_client_file", "credentials/google_oauth_client.json"))

    elif args.cmd == "build":
        from .merge import build_closet
        from .site import render

        from .backup import write_backup

        items = build_closet(store, None if args.no_ai_merge else claude)
        print(f"\nYour closet has {len(items)} items.")
        print(f"Open this file in your browser: {render(store, items).resolve()}")
        print(f"Phone app backup (tap Import in the app): {write_backup(store, items).resolve()}")
        return

    print("\nDone. Run `python -m closet build` to update your closet page.")
