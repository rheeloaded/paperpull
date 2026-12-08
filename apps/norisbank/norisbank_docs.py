"""Local norisbank Postfach discovery and PDF download."""
import argparse
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core"))

from playwright.sync_api import Error as BrowserError, sync_playwright
from paperpull_core import browser as launcher, intake, pressing, receipt_pdf
import norisbank_site as site

HERE = Path(__file__).resolve().parent


def read_config(path):
    parsed = json.loads(path.read_text(encoding="utf-8"))
    address = urlsplit(parsed["cdp_url"])
    if (address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port
            or address.username or address.password or address.path or address.query or address.fragment):
        raise ValueError("Configure a local browser debugging address.")
    output = (path.parent / parsed["output_dir"]).resolve()
    profile = (path.parent / parsed["profile_dir"]).resolve()
    return parsed["cdp_url"], str(address.port), output, profile


def run(page, output, *, discover=False, limit=None):
    rows, eligible = site.candidates(page)
    unread = sum(row.unread for row in rows)
    print(f"Postfach: {len(rows)} visible documents, {unread} unread, "
          f"{len(eligible)} eligible for download.", flush=True)
    if discover:
        return
    saved = skipped = 0
    for document in eligible:
        if limit is not None and saved >= limit:
            break
        target = output / document.filename
        if target.exists():
            if target.stat().st_size > intake.DOCUMENT_BYTES or not receipt_pdf.validate_pdf(target).ok:
                raise site.PostboxError("A local file with this document's name could not be verified.")
            skipped += 1
            continue
        site.download_document(page, document, target)
        saved += 1
    print(f"Saved {saved} PDFs. Skipped {skipped} verified local PDFs.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=HERE / "config.example.json")
    commands = parser.add_mutually_exclusive_group(required=True)
    for command in ("open-browser", "login", "discover", "pilot", "all"):
        commands.add_argument(f"--{command}", action="store_true")
    parser.add_argument("--max-docs", type=int, default=1)
    parser.add_argument("--yes", action="store_true", help="Confirm downloading the eligible PDFs.")
    args = parser.parse_args(argv)
    if args.max_docs < 1:
        parser.error("--max-docs must be at least one")
    try:
        cdp, port, output, profile = read_config(args.config)
        if args.open_browser:
            if not launcher.open_signin_browser(str(profile), port, site.BASE + "/", prefer_real=True):
                raise site.PostboxError("Could not open the norisbank sign-in window.")
            return 0
        if args.all and not args.yes and input("Type YES to download the already-read documents: ") != "YES":
            return 0
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(cdp)
            pages = [page for context in browser.contexts for page in context.pages
                     if not page.is_closed() and site.is_postbox(page)]
            if len(pages) != 1:
                raise site.PostboxError("Leave exactly one signed-in norisbank Nachrichten tab open.")
            if args.login:
                site.list_documents(pages[0])
                print("Success. The norisbank Postfach is open.")
            else:
                run(pages[0], output, discover=args.discover, limit=args.max_docs if args.pilot else None)
        return 0
    except (OSError, KeyError, ValueError, BrowserError, pressing.Stop, site.PostboxError) as error:
        print(str(error) if isinstance(error, (pressing.Stop, site.PostboxError))
              else f"norisbank run stopped ({type(error).__name__}).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
