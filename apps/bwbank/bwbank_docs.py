"""Local BW-Bank Postfach discovery and batch ZIP downloads."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core"))

from playwright.sync_api import Error as BrowserError, sync_playwright
from paperpull_core import browser as launcher, pressing
import bwbank_site as site

HERE = Path(__file__).resolve().parent


def read_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    port = str(config.get("cdp_port", 9339))
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ValueError("Configure a valid local CDP port.")
    output = (path.parent / config.get("output_dir", ".")).resolve()
    profile = (path.parent / config.get("profile_dir", "./bwbank-browser-profile")).resolve()
    return port, output, profile


def inbox(page, *, first=False):
    if site.looks_signed_out(page):
        raise site.PostboxError("Sign in to BW-Bank in the browser first.")
    path = site.urlsplit(page.url).path
    if path == site.BATCH:
        site.close_batch(page)
    elif path != site.INBOX:
        page.goto(site.BASE + site.INBOX, wait_until="domcontentloaded", timeout=30000)
        page.locator(site.FORM).wait_for(timeout=15000)
    site.require_inbox(page)
    while first and (number := site.page_number(page)) > 1:
        if not site.turn_to(page, number - 1):
            raise site.PostboxError("The Postfach did not offer its previous page.")


def find_page(browser):
    pages = [page for context in browser.contexts for page in context.pages
             if not page.is_closed() and site.is_safe_url(page.url)]
    inboxes = [page for page in pages if site.urlsplit(page.url).path == site.INBOX]
    candidates = inboxes or pages
    if len(candidates) != 1:
        raise site.PostboxError("Leave one BW-Bank tab open in the test window.")
    return candidates[0]


def run(page, mode, output):
    inbox(page, first=mode != "pilot")
    run_name = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    total_rows = 0
    for _ in range(500):
        number = site.page_number(page)
        rows = page.locator(site.ROWS).count()
        total_rows += rows
        next_page = page.locator(f'{site.PAGER}[value="{number + 1}"]:enabled').count()
        print(f"Posteingang page {number}: {rows} visible rows", flush=True)
        if rows and mode != "discover":
            output.mkdir(parents=True, exist_ok=True)
            path = output / f"BW-Bank-Posteingang-{run_name}-page-{number:03d}.zip"
            documents = site.capture_page(page, path)
            print(f"Saved {documents} PDFs in {path.name}", flush=True)
        if rows and mode != "discover":
            inbox(page)
        if mode == "pilot" or not next_page:
            print(f"Finished. Read {total_rows} visible Posteingang rows.")
            return
        if mode != "discover":
            while (current := site.page_number(page)) != number:
                neighbor = current + 1 if current < number else current - 1
                if not site.turn_to(page, neighbor):
                    raise site.PostboxError("The previously downloaded Postfach page is no longer available.")
        if not site.turn_to(page, number + 1):
            raise site.PostboxError("The next Postfach page is no longer available.")
    raise site.PostboxError("The mailbox exceeded the page safety limit.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=HERE / "config.example.json")
    commands = parser.add_mutually_exclusive_group(required=True)
    for command in ("open-browser", "login", "discover", "pilot", "all"):
        commands.add_argument(f"--{command}", action="store_true")
    parser.add_argument("--yes", action="store_true", help="Confirm a full inbox download.")
    args = parser.parse_args(argv)
    try:
        port, output, profile = read_config(args.config)
        if args.open_browser:
            if not launcher.open_signin_browser(str(profile), port, site.LOGIN, prefer_real=True):
                raise site.PostboxError("Could not open the BW-Bank sign-in window.")
            return 0
        if args.all and not args.yes and input("Type YES to download every visible inbox page: ") != "YES":
            return 0
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            page = find_page(browser)
            if args.login:
                inbox(page)
                print("Success. The BW-Bank Posteingang is open.")
            else:
                mode = "discover" if args.discover else "pilot" if args.pilot else "all"
                run(page, mode, output)
        return 0
    except (OSError, ValueError, BrowserError, pressing.Stop, site.PostboxError) as error:
        print(str(error) if isinstance(error, (pressing.Stop, site.PostboxError))
              else f"BW-Bank run stopped ({type(error).__name__}).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
