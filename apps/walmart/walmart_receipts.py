"""Walmart purchase-history & receipt downloader (local, supervised).

Usage:
    python walmart_receipts.py --login
    python walmart_receipts.py --discover
    python walmart_receipts.py --pilot            (5 newest Online + 3 newest In-store)
    python walmart_receipts.py --pilot-online
    python walmart_receipts.py --pilot-instore
    python walmart_receipts.py --online
    python walmart_receipts.py --instore
    python walmart_receipts.py --all
    python walmart_receipts.py --resume
    python walmart_receipts.py --verify
    python walmart_receipts.py --review-names
    python walmart_receipts.py --diagnose [--order-number N]
    python walmart_receipts.py --dry-run

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-purchases N  --order-number N  --include-invoices

Everything runs locally. No receipt data leaves this machine.
Authentication is always manual (--login opens a browser and waits for you).
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import failure
from paperpull_core import tabs
from paperpull_core import listing
from paperpull_core import not_shown
from paperpull_core import redirects
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          after_sign_in, lists_what_it_saved, not_signed_in, report_run_result)

import argparse
import logging
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from paperpull_core import classification, receipt_pdf
from paperpull_core import browser as browser_launcher
import walmart_site as site
from paperpull_core.models import (IN_STORE, ONLINE, Item, Purchase, State,
                                   ValidationResult)
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, JsonStore, ORDER_HISTORY_COLUMNS, Paths,
                     RECEIPT_INDEX_COLUMNS, atomic_write_text, build_pdf_filename, load_config, now_iso, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from paperpull_core.closing_tabs import close_tab
log = logging.getLogger("walmart_receipts")

# What process_one says of a purchase it opened and then left alone, in a
# run limited to some dates, because its order page placed it outside them
# or showed no date to place it by. Anything else means it was taken, or
# tried (#63).
OUTSIDE_DATES = "outside the dates"
NO_DATE = "no date"

# How many order pages a run limited to some dates opens only to learn a
# date, pages it then leaves because they are outside the dates or show
# none. Walmart's bot check is what every run has to get past, and a run
# for one year could open every order in a long history to take two. One
# number for every run, since the risk is in pages opened for nothing, so a
# run with a limit opens at most that limit and this many more. The rest
# wait, and the next run places the ones this one learned without opening
# them and carries on from there (review of #63).
DATES_LEARNED_PER_RUN = 10

# What a run says when it prints an order page in place of Walmart's own
# invoice, by what became of the invoice (walmart_site.INVOICE_*). Since late
# September 2026 such a print leaves the items out, and nothing a run said
# showed when it had printed one (#63).
PRINTED_THE_PAGE = {
    site.INVOICE_MISSING: "Walmart's own invoice is not on this order page, "
                          "so the page itself is printed instead.",
    site.INVOICE_EMPTY: "Walmart's own invoice stayed empty on this order page, "
                        "so the page itself is printed instead.",
    site.INVOICE_ANOTHER: "Walmart's own invoice on this order page names another order, "
                          "so the page itself is printed instead.",
    site.INVOICE_UNVERIFIED: "Walmart's own invoice on this order page names neither this "
                             "order's number nor its total, so the page itself is printed "
                             "instead.",
    site.INVOICE_UNREAD: "This order page could not be read for Walmart's own invoice, "
                         "so the page itself is printed instead.",
}


def ask(prompt: str) -> str:
    """input() that stops cleanly (progress already saved by callers) when
    no interactive console is attached, instead of corrupting the run."""
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this command from a real console window (use the .bat files).")
        raise SystemExit(3)


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

class App:
    _journal = None
    _requests = None
    # Set when discovery met a filtered list or a later page of it that
    # never came, so the run goes on with what it read and stops at its end
    # rather than finish (_stop_if_cut_short).
    _list_cut_short = False
    # What became of Walmart's own invoice at this purchase's last print
    # (site.InvoiceBlock), None before the first.
    _block = None

    def __init__(self, args):
        self.args = args
        # --config lets one copy of the code serve several people/accounts:
        # each config points at its own output_dir, profile_dir and port, so
        # progress.json, the CSVs, the PDFs and the browser session are all
        # kept separate. Nothing is ever re-downloaded across accounts.
        cfg_path = Path(args.config) if getattr(args, "config", None) \
            else (PROJECT_DIR / "config.json")
        self.config = load_config(cfg_path)
        ensure_owner(self.config, cfg_path)
        set_filename_owner(self.config.get("owner", "") if self.config.get("owner_in_filename") else "")
        if args.include_invoices:
            self.config["include_invoices"] = True
        self.paths = Paths(Path(self.config["output_dir"]))
        self.paths.ensure()
        self._setup_logging()

        self.progress = JsonStore(self.paths.progress_json, self.paths.backups)
        self.discovery = JsonStore(self.paths.discovery_json, self.paths.backups)
        self.progress.load()
        self.discovery.load()

        self.order_csv = CsvFile(self.paths.order_history_csv,
                                 ORDER_HISTORY_COLUMNS, self.paths.backups)
        self.index_csv = CsvFile(self.paths.receipt_index_csv,
                                 RECEIPT_INDEX_COLUMNS, self.paths.backups)
        self.rules = classification.load_rules()

        self._pw = None
        self._context = None
        self._browser = None
        self._work_page = None
        self._cdp_mode = False
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "online_discovered": 0, "instore_discovered": 0,
            "receipts_downloaded": 0, "invoices_downloaded": 0,
            "skipped_completed": 0, "canceled": 0, "no_receipt": 0,
            "manual_review": 0, "failed": 0, "duplicate_filenames": 0,
            "validation_failures": 0, "dates_processed": [], "new_files": [],
            "outside_dates": 0, "undated_left": 0, "no_date_again": 0,
        }

    # -- infrastructure -----------------------------------------------------

    def _setup_logging(self):
        logfile = self.paths.logs / f"run-{datetime.now():%Y%m%d-%H%M%S}.log"
        fmt = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
        logging.basicConfig(level=logging.INFO, format=fmt,
                            handlers=[logging.FileHandler(logfile, encoding="utf-8"),
                                      logging.StreamHandler(sys.stdout)])
        logging.getLogger("pypdf").setLevel(logging.ERROR)

    def _delay(self, factor: float = 1.0):
        lo = float(self.config["delay_min_seconds"]) * factor
        hi = float(self.config["delay_max_seconds"]) * factor
        time.sleep(random.uniform(lo, hi))

    def browser(self):
        """Return the supervised browser context.

        Walmart's site does not work in the browser Playwright launches
        itself. So the default mode here is CDP-attach. The user runs
        `login.bat`, which opens their own ordinary browser, and signs in
        there, answering any check Walmart shows themselves. This tool then
        connects to that already-open browser over the DevTools protocol and
        reads the pages the user is authorized to see. No stealth or evasion
        is used. Set "cdp_url" to "" in config.json to fall back to
        launching a dedicated browser instead.
        """
        if self._context is not None:
            return self._context
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()

        cdp_url = self.config.get("cdp_url")
        if cdp_url:
            try:
                self._browser = self._pw.chromium.connect_over_cdp(cdp_url)
            except Exception as e:
                self._pw.stop()
                self._pw = None
                raise not_signed_in(cdp_url, e)
            if not self._browser.contexts:
                raise SystemExit("Connected browser has no context; open a tab and retry.")
            self._context = self._browser.contexts[0]
            self._cdp_mode = True
            # Install the print-suppression hook at context level so any popup
            # window Walmart opens to print also has window.print() intercepted
            # (prevents the modal native print dialog from freezing the browser).
            try:
                self._context.add_init_script(receipt_pdf.PRINT_SUPPRESS_INIT_SCRIPT)
            except Exception:
                pass
        else:
            profile = Path(self.config["profile_dir"])
            profile.mkdir(parents=True, exist_ok=True)
            self._context = browser_launcher.launch_own_browser(self._pw.chromium, 
                str(profile), headless=False, accept_downloads=True,
                viewport={"width": 1400, "height": 950})
            self._cdp_mode = False
        self._context.set_default_timeout(30000)
        return self._context

    def page(self):
        """A dedicated work page carrying the print-suppression hook.

        In CDP mode a fresh page in the existing (authenticated) context
        shares the user's session AND receives our init script, existing
        human-opened tabs are left untouched."""
        ctx = self.browser()
        if self._work_page is not None and not self._work_page.is_closed():
            return self._work_page
        if self._cdp_mode:
            self._work_page = ctx.new_page()
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            self._work_page.add_init_script(receipt_pdf.PRINT_SUPPRESS_INIT_SCRIPT)
        except Exception:
            pass
        self.requests
        return self._work_page

    def close(self):
        # In CDP mode the browser belongs to the user: close only our own
        # work page and disconnect; never close the user's browser.
        try:
            if self._cdp_mode:
                if self._work_page is not None and not self._work_page.is_closed():
                    close_tab(self._work_page)
            elif self._context:
                self._context.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._context = None
        self._browser = None
        self._work_page = None
        self._pw = None

    # -- session safety -----------------------------------------------------

    def check_session(self, page) -> bool:
        """Raise/pause on sign-out or security challenges.

        True when the person was asked to sign in again and the page was
        left on the order list, so a caller that had opened something
        else has to open it again before it reads anything. False
        otherwise."""
        # Both of these used to wait at a prompt. Under the panel there is
        # nobody to answer, and waiting there took the run down with an
        # end-of-file rather than saying what had happened, so when there
        # is no console the run stops on its own terms and says what to do
        # about it. Progress is already saved either way (#48).
        challenge = site.detect_security_challenge(page)
        if challenge:
            self.progress.save(backup=True)
            print(f"\n!! {challenge}")
            print("Processing stopped. Please resolve the challenge yourself in the")
            print("browser window. I will NOT attempt to bypass it.")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page looks normal again (or Ctrl+C to quit)... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
        if site.looks_signed_out(page):
            self.progress.save(backup=True)
            print("\n!! Walmart appears to have signed you out.")
            print("Please sign in manually in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in again... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
            site.goto_orders(page)
            return True
        return False

    # -- commands -----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in; the tool attaches afterwards.
        """
        # This provider's site does not work in the Playwright Chromium
        # build, so the person's own installed browser is tried first.
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9222")
        profile = self.config["profile_dir"]
        url = site.URLS.get("orders") or site.URLS.get("login") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def _look_at_orders(self, page):
        """Open the order list and say what is there, as (listed, challenge).

        Only the list shows a signed-in session. When it does not come the
        page is looked at again for a little while, because Walmart's bot
        check can leave /orders blank and a moment later send the tab to
        "Robot or human?", and one look at the blank page finds nothing to
        name. That one look is how --login said Success on a page that was
        about to be blocked."""
        if site.goto_orders(page):
            return True, site.detect_security_challenge(page)
        challenge = site.challenge_after_a_moment(page)
        return site.orders_listed(page), challenge

    def _open_orders(self, page) -> None:
        """Open the order list and go on only once it is there.

        Discovery used to go on from a list that never came, find no orders
        on the blank page and finish as though there were none, so a run
        read as clean with its new purchases missed."""
        while True:
            listed, challenge = self._look_at_orders(page)
            if listed:
                # Checked once below, as it always was. Going round again
                # here would ask forever about a word on a page that is fine.
                break
            if challenge or site.looks_signed_out(page):
                # Asked about, or under the panel the run stops there.
                self.check_session(page)
                continue
            self.progress.save(backup=True)
            print("\n!! Your Walmart orders did not load, so this cannot find any of")
            print("them. Look at the browser window. If Walmart is asking whether you")
            print("are a robot or a human, or asking you to sign in, answer it there")
            print("yourself. I will NOT attempt to bypass it.")
            self.write_failure("open the order list", "the order list did not appear")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page shows your orders (or Ctrl+C to quit)... ") is None:
                print("Once it shows your orders, run this again.")
                raise SystemExit(0)
        self.check_session(page)

    def _open_filtered_list(self, page, ptype: str) -> bool:
        """Open the order list filtered to one kind of purchase. True once
        it is there.

        False is a filtered list that did not come, which the caller weighs
        against what the order list showed. A check that held it blank and
        showed itself a moment later is asked about, or under the panel the
        run stops there, and the list is opened again once it is dealt with.
        It used to be read as a list with nothing in it."""
        listed = site.select_history_tab(page, ptype)
        while not listed and (site.challenge_after_a_moment(page)
                              or site.looks_signed_out(page)):
            self.check_session(page)
            listed = site.select_history_tab(page, ptype)
        return listed or site.orders_listed(page)

    def cmd_login(self):
        if self.config.get("cdp_url"):
            # CDP mode: the browser is launched by login.bat (not here). This
            # just verifies we can connect and that you are signed in.
            print("Checking the connection to your signed-in Walmart browser...\n")
            page = self.page()
            listed, challenge = self._look_at_orders(page)
            if challenge:
                print(f"!! {challenge}")
                print("Resolve it yourself in the browser window, then re-run --login.")
            elif site.looks_signed_out(page):
                print("Connected, but Walmart shows the signed-out page.")
                print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
            elif listed:
                print("Success: connected to your signed-in Walmart session.")
                print("Keep that browser window OPEN, then run the diagnostics or pilot.")
            else:
                print("Connected, but your Walmart orders did not load, so this cannot")
                print("say whether you are signed in. Look at the browser window. If")
                print("Walmart asks whether you are a robot or a human, or asks you to")
                print("sign in, answer it there yourself, keep the window OPEN, then")
                print("re-run --login.")
            self.close()
            return
        print("Opening Walmart.com in a dedicated supervised browser profile.")
        print("Sign in manually (username, password, any verification codes).")
        print("This tool never touches your credentials.\n")
        page = self.page()
        if not redirects.open_sign_in(page, site.URLS["home"], site.is_safe_url):
            raise SystemExit("The sign-in page did not open. Check the connection, then run "
                             "--login again.")
        # Under the panel there is no console to press Enter at, and this
        # used to read end-of-file and stop the run before it could check
        # anything, with a message about .bat files (#48). Nothing is
        # checked in that case because there is nothing to check yet, and
        # the browser is deliberately left open.
        if not browser_launcher.pause_for_sign_in():
            return
        listed, challenge = self._look_at_orders(page)
        if challenge:
            print(f"!! {challenge}")
            print("Resolve it yourself in the browser window, then run --login again.")
        elif site.looks_signed_out(page):
            print("It still looks like you are signed out; the orders page bounced to login.")
            print("Sign in in the browser, then run:  python walmart_receipts.py --login")
        elif listed:
            print("Signed-in session detected.")
        else:
            print("Your Walmart orders did not load, so this cannot say whether you")
            print("are signed in. Look at the browser window, answer anything Walmart")
            print("asks there yourself, then run --login again.")
        self.close()

    def cmd_discover(self, types: Optional[List[str]] = None, quiet: bool = False,
                     finish: bool = True) -> dict:
        """Discovery pass over one or both history sections. Saves discovery.json.

        A list read only in part (a filtered list or a later page of it that
        never came) keeps the purchases it found, and Pilot, Run All and
        Resume go on with them, but the run stops at its end rather than
        finish. With finish=False the caller does that once it has used
        them."""
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, so Resume reads the list again (paperpull_core.listing).
        listing.started(self)
        types = types or [ONLINE, IN_STORE]
        page = self.page()
        counts = {}
        passed_over = []
        for ptype in types:
            self._open_orders(page)
            # The order list shows both kinds together, so a kind it shows
            # has a purchase for the filtered list to show.
            shown = ptype in site.kinds_shown(page)
            if not self._open_filtered_list(page, ptype):
                if shown:
                    # A filtered list with none of what the order list just
                    # showed never came.
                    self._passed_over(passed_over, "%s list" % ptype)
                else:
                    # May be a kind this account has none of, read as none
                    # as it always was.
                    log.info("%s: the filtered list shows none", ptype)
                counts[ptype] = 0
                continue
            n_new = 0
            while True:
                log.info("%s: url=%s", ptype, page.url)
                facts = {}
                raw_cards = site.iter_all_cards(page, ptype, delay_ms=int(
                    self.config["delay_min_seconds"] * 1000), facts=facts)
                log.info("%s: %d cards collected across all pages", ptype, len(raw_cards))
                n_new += self._note_cards(raw_cards, ptype)
                self.discovery.save()
                if not facts.get("page_not_drawn"):
                    break
                # The cards before it are kept. A page that never came is
                # not read, and the list is not read whole.
                if not (site.challenge_after_a_moment(page) or site.looks_signed_out(page)):
                    self._passed_over(passed_over, "later page of the %s list" % ptype)
                    break
                # A check held the page blank and showed itself a moment
                # later. It is asked about, or under the panel the run stops
                # there, and the list is read again from its first page.
                self.check_session(page)
                if not self._open_filtered_list(page, ptype):
                    self._passed_over(passed_over, "%s list" % ptype)
                    break
            counts[ptype] = n_new
            self._delay()

        if passed_over:
            log.info("Order list: the %s never came", " and the ".join(passed_over))
            print("\n!! Some of your Walmart order list never came, so it was not read whole.")
            print("What was read is kept, and this run stops at its end rather than finish.")
            print("The next run reads the list again.")
        # The whole list is in, and only now may a Resume carry on from it
        # without reading it again (paperpull_core.listing). A list read in
        # part is not, and the listing stays one that stopped.
        if not self._list_cut_short:
            listing.read_whole(self)

        all_recs = list(self.discovery.data.values())
        online = [r for r in all_recs if r.get("purchase_type") == ONLINE]
        instore = [r for r in all_recs if r.get("purchase_type") == IN_STORE]
        self.stats["online_discovered"] = len(online)
        self.stats["instore_discovered"] = len(instore)

        if not quiet:
            print("\nDiscovery %s. Total known purchases: %d"
                  % ("read part of the order list" if self._list_cut_short else "complete",
                     len(all_recs)))
            for label, group in ((ONLINE, online), (IN_STORE, instore)):
                by_year = {}
                for r in group:
                    year = (r.get("purchase_date") or "?")[:4]
                    by_year[year] = by_year.get(year, 0) + 1
                summary = ", ".join(f"{y}: {c}" for y, c in sorted(by_year.items(), reverse=True))
                print(f"  {label}: {len(group)}  ({summary or 'none'})")
            dates = sorted(r.get("purchase_date") for r in all_recs if r.get("purchase_date"))
            if dates:
                print(f"  Earliest available purchase date: {dates[0]}")
                print("  (If Walmart limits history depth, older purchases simply were")
                print("   not shown by Walmart and are NOT included.)")
        if finish:
            self._stop_if_cut_short()
        return counts

    def _passed_over(self, passed_over: list, what: str) -> None:
        """Name a part of the order list that never came. The run goes on
        with the rest and stops at its end rather than finish
        (_stop_if_cut_short). The first such page is kept in a failure file
        while it is still the one in front of the run."""
        if not passed_over:
            self._list_cut_short = True
            self.write_failure("read the order list", "some of the list never came")
        passed_over.append(what)

    def _note_cards(self, raw_cards, ptype: str) -> int:
        """Write down the purchases a list's cards show, and how many of
        them are new. One already known has its changing fields refreshed."""
        n_new = 0
        for card in raw_cards:
            purchase = site.card_to_purchase(card, ptype)
            if not purchase:
                log.info("%s: unparseable card id=%r text=%r",
                         ptype, getattr(card, "order_id", ""), (card.text or "")[:120])
                continue
            key = purchase.key
            if self.discovery.get(key) is None:
                rec = purchase.to_dict()
                rec["state"] = State.DISCOVERED.value
                self.discovery.update(key, rec, save=False)
                n_new += 1
            else:
                # refresh volatile fields
                self.discovery.update(key, {
                    "details_url": purchase.details_url,
                    "total": purchase.total or self.discovery.get(key).get("total", ""),
                    "status": purchase.status or self.discovery.get(key).get("status", ""),
                }, save=False)
        return n_new

    def _stop_if_cut_short(self) -> None:
        """A run that did not read the whole order list did not finish, and
        must not read as a clean one. Once it has used what came, it leaves
        on SystemExit the way a run leaves on a sign-out, which the panel
        reports as stopped after Pilot, Run All and Resume."""
        if self._list_cut_short:
            print("\nNot all of Walmart's order list was read, so this run stops here rather")
            print("than finish. Run it again later to read the rest.")
            raise SystemExit(0)

    # -- selection ----------------------------------------------------------

    def _dates_asked(self) -> bool:
        """Whether this run is limited to some dates, by --year, --start-date,
        --end-date or the default_start_date setting."""
        args = self.args
        return bool(getattr(args, "year", None) or getattr(args, "start_date", None)
                    or getattr(args, "end_date", None)
                    or self.config.get("default_start_date"))

    def _within_dates(self, date: str) -> bool:
        """Whether a purchase of this date is inside the dates this run is
        limited to. A date nobody knows is inside none of them.

        The floor keeps a run from walking older orders again once an
        archive already holds them, and --start-date takes its place when
        both are given, as it always has."""
        args = self.args
        if not date:
            return False
        if args.year and not date.startswith(str(args.year)):
            return False
        floor = args.start_date or self.config.get("default_start_date")
        if floor and date < floor:
            return False
        if args.end_date and date > args.end_date:
            return False
        return True

    def _select_purchases(self, ptype: Optional[str] = None,
                          limit: Optional[int] = None,
                          newest_first: bool = True) -> List[Purchase]:
        args = self.args
        records = list(self.discovery.data.values())
        purchases = [Purchase.from_dict(r) for r in records
                     if isinstance(r, dict) and r.get("order_number")]
        if ptype:
            purchases = [p for p in purchases if p.purchase_type == ptype]
        if args.order_number:
            purchases = [p for p in purchases if p.order_number == args.order_number]
        # The date its order page gave, once a run has read it, over the
        # card's, which for an online order is none or a later one.
        progress = getattr(self, "progress", None)
        if progress is not None:
            for p in purchases:
                read = (progress.get(p.key) or {}).get("purchase_date")
                if read:
                    p.purchase_date = read
        by_dates = self._dates_asked()
        if by_dates:
            # A purchase whose card shows no date stays in, and its order
            # page places it once it is open. Walmart's online order cards
            # show none, so these used to leave out every online order
            # without a word (#63).
            purchases = [p for p in purchases
                         if not p.purchase_date or self._within_dates(p.purchase_date)]
        purchases.sort(key=lambda p: p.purchase_date or "0000", reverse=newest_first)
        limit = limit if limit is not None else args.max_purchases
        if limit and by_dates:
            # The limit is for purchases inside the dates, and one with no
            # date yet is only placed once its page is read. So every one of
            # those follows the dated ones, and the run itself stops at the
            # limit, counting only what it takes.
            purchases = ([p for p in purchases if p.purchase_date][:limit]
                         + [p for p in purchases if not p.purchase_date])
        elif limit:
            purchases = purchases[:limit]
        return purchases

    def _already_done(self, purchase: Purchase) -> bool:
        """Skip purchases already handled. A receipt that was successfully
        downloaded once is done FOR GOOD - it is not re-downloaded even if you
        later delete the PDF (e.g. after importing it into paperless-ngx). Use
        --redownload to override and fetch everything in scope again."""
        if getattr(self.args, "redownload", False):
            return False
        rec = self.progress.get(purchase.key)
        if not rec:
            return False
        if rec.get("downloaded_ok"):
            return True
        state = rec.get("state")
        # An older version recorded this final when the receipt page did not
        # show the receipt, which says nothing about whether there is one,
        # so it is asked for again (#70).
        if not_shown.asked_again(rec):
            return False
        # terminal / already-completed (incl. records made before the
        # downloaded_ok marker existed): done, do not re-download.
        if state in (State.COMPLETED.value, State.PDF_VERIFIED.value,
                     State.NO_RECEIPT_AVAILABLE.value, State.CANCELED.value):
            return True
        # A copy put aside in Manual Review counts as done while its PDF is
        # still there and opens, and it is not tried again on its own.
        # Deleting it there is how a person asks for the purchase again, and
        # process_purchases says so when it skips one. A purchase put aside
        # with nothing saved, or whose copy is gone, is tried again.
        if state == State.NEEDS_MANUAL_REVIEW.value:
            pdf_path = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(pdf_path, self.config["min_pdf_bytes"])
        return False

    def _put_aside(self, purchase: Purchase) -> dict:
        """The record of a purchase an earlier run put aside for review, or
        {}. One that was saved and only marked for review for its name was
        kept, and is done like any other."""
        rec = self.progress.get(purchase.key) or {}
        if rec.get("state") == State.NEEDS_MANUAL_REVIEW.value and not rec.get("downloaded_ok"):
            return rec
        return {}

    def _put_aside_said(self, rec: dict) -> str:
        """What a run says when it skips a copy an earlier run put aside, and
        where the copy is. It is moved to Manual Review, and stays where it was
        saved when that move fails."""
        copy = Path(rec.get("pdf_path", ""))
        if copy.parent.name == self.paths.manual_review.name:
            return ("Put aside in Manual Review by an earlier run, so it is skipped. "
                    "Delete it there to have it fetched again.")
        return ("Put aside by an earlier run, though its copy stayed in %s as %s, so it "
                "is skipped. Delete it there to have it fetched again."
                % (copy.parent.name, copy.name))

    # -- processing core ----------------------------------------------------

    def process_purchases(self, purchases: List[Purchase], dry_run: bool = False,
                          limits: Optional[dict] = None,
                          by_dates: bool = False,
                          limit: Optional[int] = None) -> List[Purchase]:
        """Take each purchase in turn, and return the ones taken or tried.

        `limits` caps how many of each kind of purchase are taken. A
        purchase counts toward it when the run takes or tries it, or finds
        it already taken, and never when its order page places it outside
        the dates the run is limited to or shows no date at all, so one
        opened only to learn its date does not use up a place (#63).
        `limit` caps how many purchases of every kind together are taken,
        counted the same way, which is what Resume's --max-purchases means.
        `by_dates` is whether the run is limited to some dates, and only
        then is a purchase placed by the date its order page shows. Pages
        opened only to learn a date stop at DATES_LEARNED_PER_RUN, and an
        order whose page showed no date before is not opened again."""
        page = self.page()
        counted: dict = {}
        left: dict = {}
        over = 0
        reached: List[Purchase] = []
        learned = 0
        # The purchases the run looks at, numbered as it reaches them. One
        # past its kind's limit is not looked at and takes no number.
        i = 0
        for purchase in purchases:
            kind = purchase.purchase_type
            if limit and sum(counted.values()) >= limit:
                over += 1
                continue
            cap = (limits or {}).get(kind)
            if cap and counted.get(kind, 0) >= cap:
                left[kind] = left.get(kind, 0) + 1
                continue
            done = self._already_done(purchase)
            if by_dates and not purchase.purchase_date and not done:
                # Only its page can place it, and opening it may be for
                # nothing, so it waits when its page had no date last time
                # or this run has opened enough pages for nothing already.
                if self._page_had_no_date(purchase):
                    self.stats["no_date_again"] += 1
                    continue
                if learned >= DATES_LEARNED_PER_RUN:
                    self.stats["undated_left"] += 1
                    continue
            i += 1
            print(f"\n[{i}/{len(purchases)}] {purchase.purchase_type} "
                  f"{purchase.purchase_date or '(date unknown)'} "
                  f"#{purchase.order_number}")
            if done:
                aside = self._put_aside(purchase)
                if aside:
                    # A copy put aside counts as done while it is in Manual
                    # Review. It never passed its check, and this line used
                    # to say it had, so a run that only skipped the copies an
                    # earlier version put aside could not be told from one
                    # that put them there again (#63).
                    print("  " + self._put_aside_said(aside))
                else:
                    print(not_shown.skipped(self.progress.get(purchase.key),
                                            "  Already completed and PDF verified - skipping."))
                self.stats["skipped_completed"] += 1
                # Inside the dates when it has one, since the selection
                # left out every dated purchase outside them.
                if not by_dates or purchase.purchase_date:
                    counted[kind] = counted.get(kind, 0) + 1
                    reached.append(purchase)
                continue
            # Which document the run is on, so a failure file says how far
            # it got and whether it ever reached a second one.
            try:
                self.journal.op("next_item" if i > 1 else "open_item",
                                "take a document", ordinal=i)
            except Exception:
                pass
            outcome = None
            try:
                outcome = self.process_one(page, purchase, dry_run=dry_run,
                                           by_dates=by_dates)
            except KeyboardInterrupt:
                print("\nInterrupted. Progress is saved; run --resume to continue.")
                raise
            except Exception as e:
                log.error("Purchase download failed: %s", type(e).__name__)
                self._record_state(purchase, State.FAILED, notes=f"Unhandled error: {e}")
                self.stats["failed"] += 1
            if outcome != OUTSIDE_DATES:
                reached.append(purchase)
            if outcome in (OUTSIDE_DATES, NO_DATE):
                learned += 1
            else:
                counted[kind] = counted.get(kind, 0) + 1
            self._delay()
        if over:
            print(f"\nThis run's limit of {limit} was reached, so "
                  f"{over} purchase{'' if over == 1 else 's'} not looked at "
                  f"{'is' if over == 1 else 'are'} left for another run.")
        for kind, more in left.items():
            print(f"\n{kind}: this run's limit of {limits[kind]} was reached, so "
                  f"{more} purchase{'' if more == 1 else 's'} not looked at "
                  f"{'is' if more == 1 else 'are'} left for another run.")
        return reached

    def _page_had_no_date(self, purchase: Purchase) -> bool:
        """Whether a run limited to dates already opened this order and found
        no date on its page, and nothing has dated it since."""
        rec = self.progress.get(purchase.key) or {}
        return bool(rec.get("no_date_on_page")) and not rec.get("purchase_date")

    def process_one(self, page, purchase: Purchase, dry_run: bool = False,
                    by_dates: bool = False):
        # ---- open details (retry once, per spec 22) ----
        for attempt in (1, 2):
            try:
                site.goto_details(page, purchase)
                # Signing in again at a console leaves the page on the order
                # list, and the list was read and printed as this purchase,
                # with another order's date. So the purchase is opened again
                # for as long as the check had to ask.
                while self.check_session(page):
                    site.goto_details(page, purchase)
                break
            except Exception as e:
                log.warning("Details page failed (attempt %d): %s", attempt, type(e).__name__)
                if attempt == 2:
                    self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                       notes="Details page failed to load twice")
                    self.stats["manual_review"] += 1
                    self.write_failure("open the document",
                                       "it would not open twice")
                    return
                time.sleep(5)
                site.goto_orders(page)

        # ---- extract ----
        purchase = site.extract_details(page, purchase)

        # ---- the dates this run is limited to ----
        # Placed by its order page's date now that the page is read, which
        # for an online order is the only date there is (#63).
        if by_dates:
            if not purchase.purchase_date:
                # Remembered, so a later run limited to dates does not open
                # it again only to find no date there (review of #63).
                self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                   notes="No date on its order page, so it could not be "
                                         "placed in the dates this run is limited to",
                                   extra={"no_date_on_page": True})
                self.stats["manual_review"] += 1
                print("  Its order page shows no date, so I cannot tell whether it is")
                print("  inside the dates asked for. Nothing was saved, and it is left for")
                print("  manual review. A run without dates takes it as before.")
                return NO_DATE
            if not self._within_dates(purchase.purchase_date):
                # Not saved and not recorded as done, so a run that includes
                # its date takes it. Only the date is kept, in discovery and
                # in a record an earlier run left, which the selection reads
                # first, so that run and every other places it unopened. A
                # receipt saved before keeps the date its record has, since
                # Download again is always limited to dates and a page that
                # dates it otherwise saved nothing (paperpull_core.saved_copy).
                read = {"purchase_date": purchase.purchase_date}
                if not saved_copy.holding(self, purchase.key):
                    self.discovery.update(purchase.key, read)
                    if self.progress.get(purchase.key):
                        self.progress.update(purchase.key, read)
                self.stats["outside_dates"] += 1
                print(f"  Its order page dates it {purchase.purchase_date}, outside the dates")
                print("  asked for, so it is left for a run that includes them.")
                return OUTSIDE_DATES

        self._record_state(purchase, State.DETAILS_EXTRACTED)
        if purchase.purchase_date:
            self.stats["dates_processed"].append(purchase.purchase_date)

        # ---- classify (local, deterministic) ----
        cls = classification.classify_items(purchase.items, self.rules)
        purchase.summary = cls.summary
        purchase.confidence = cls.confidence
        review_needed = cls.confidence == classification.LOW
        notes_extra = f"Items: {'; '.join(i.name for i in purchase.items[:12])}" \
            if review_needed and purchase.items else ""
        print(f"  {len(purchase.items)} item(s); summary: {cls.summary} "
              f"[{cls.confidence}] ({cls.notes})")

        # ---- canceled orders: record, no receipt expected ----
        if re.search(r"cancell?ed", purchase.status or "", re.I):
            self._record_state(purchase, State.CANCELED,
                               notes="Order canceled; no receipt downloaded")
            self._write_csv_rows(purchase, receipt_status="Canceled",
                                 processing_status=State.CANCELED.value,
                                 notes_extra=notes_extra)
            self.stats["canceled"] += 1
            print("  Canceled order - recorded, no receipt.")
            return

        if dry_run:
            filename = build_pdf_filename(purchase.purchase_date, purchase.summary, record=purchase)
            print(f"  DRY RUN - would save: {filename}")
            return

        # ---- locate + save receipt ----
        saved = self._save_receipt(page, purchase)
        if not saved:
            return  # state already recorded inside

        # ---- CSVs + progress ----
        receipt_status = "Downloaded"
        self._write_csv_rows(purchase, receipt_status=receipt_status,
                             processing_status="Review Needed" if review_needed else "Completed",
                             notes_extra=notes_extra)
        final_state = State.NEEDS_MANUAL_REVIEW if review_needed else State.COMPLETED
        self._record_state(purchase, final_state,
                           notes=("Low classification confidence" if review_needed else ""))
        if review_needed:
            self.stats["manual_review"] += 1
            # Saved under a name it was unsure of, which Review Names
            # puts right, not set aside in Manual Review.
            self.stats["name_review"] = self.stats.get("name_review", 0) + 1
        if purchase.document_type == "Invoice":
            self.stats["invoices_downloaded"] += 1
        else:
            self.journal.checkpoint('a document is saved')
            self.stats["receipts_downloaded"] += 1
        print(f"  Saved: {purchase.pdf_filename}")

    # -- receipt saving -----------------------------------------------------

    def _save_receipt(self, page, purchase: Purchase) -> bool:
        """Save the order document as a verified PDF, dialog-free.

        Walmart embeds the document in the live details page with print-only
        CSS: in-store trips show a register-style receipt, online orders show
        an invoice. CDP printToPDF (print media) reproduces it cleanly and
        hides the site chrome. We never click 'View receipt details' / 'Print
        invoice' (those fire window.print -> native dialog) and we do NOT gate
        on detecting those buttons, which lazy-load unreliably. Document type
        follows the purchase type: In-store -> Receipt, Online -> Invoice.

        Walmart's own invoice is waited for first (site.look_for_printed_invoice),
        and only then is the page looked at for a sign-in, a bot check and
        whose page it is, so that the page those looks pass is the page that
        is printed. Waited for after them, a bot check or a sign-in page that
        came up meanwhile was printed in the purchase's place, and the copy
        put aside counted as done instead of the person being asked.
        """
        site.scroll_full_page(page)  # force lazy content (items, totals) to render
        site.look_for_printed_invoice(page, purchase)
        if site.looks_signed_out(page):
            print("  Walmart is asking you to verify your sign-in.")
            print("  Complete it in the browser window (passkey/password/code).")
            self.check_session(page)
            site.goto_details(page, purchase)
            if site.looks_signed_out(page):
                self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                   notes="Could not pass re-authentication")
                self.stats["manual_review"] += 1
                return False
            site.scroll_full_page(page)
            site.look_for_printed_invoice(page, purchase)

        # Walmart's bot check can come up over an order page that opened
        # clean, and a print taken then carried "Robot or human?" under the
        # totals while the check passed it on the order's number and total.
        # So the page is looked at again here, and opened again once the
        # person has answered the check, before the page check below reads
        # it. Under the panel the run stops instead, with its progress saved.
        while site.detect_security_challenge(page):
            self.check_session(page)
            site.goto_details(page, purchase)
            site.scroll_full_page(page)
            site.look_for_printed_invoice(page, purchase)

        # The page has to be this purchase's before it is printed. The order
        # list names its purchases' dates, totals and items, and the check
        # on the saved file would find this purchase's facts there. The
        # number is the one it was listed under, since extract_details only
        # fills in a missing one.
        why = site.not_this_purchase(page, purchase.order_number)
        if why:
            return self._refuse_page(purchase, why)
        # How many items the order's own page counts, so a document that
        # prints none is put aside even when no item names could be read.
        counted = site.items_counted_on(page)

        is_online = purchase.purchase_type == ONLINE
        purchase.document_type = "Invoice" if is_online else "Receipt"
        folder = self.paths.invoices if is_online else self.paths.folder_for(
            purchase.purchase_type)
        filename = build_pdf_filename(purchase.purchase_date, purchase.summary,
                                      purchase.document_type, record=purchase)
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=purchase.order_number)
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        self._record_state(purchase, State.RECEIPT_LOCATED)
        purchase.receipt_url = page.url
        try:
            self._capture_document(page, purchase, out_path)
            ok = self._finish_pdf(page, purchase, out_path, source_page=page,
                                  counted=counted)
            if ok:
                print(f"  {'Online invoice' if is_online else 'Store receipt'} captured.")
            return ok
        except Exception as e:
            log.error("PDF generation failed: %s", type(e).__name__)
            self._record_state(purchase, State.FAILED,
                               notes=f"PDF generation failed: {e}")
            self.stats["failed"] += 1
            return False

    def _refuse_page(self, purchase: Purchase, why: str) -> bool:
        """Leave a page that is not this purchase's unprinted, as Best Buy
        does. A receipt filed under another purchase's name is worse than
        none, because nobody looks for it. Nothing is saved and the
        purchase is asked for again on the next run. `why` is fixed words
        from paperpull_core.page_check, never the page's."""
        said = why[:1].upper() + why[1:]
        self._record_state(purchase, State.NEEDS_MANUAL_REVIEW, notes=said)
        self.stats["wrong_document"] = self.stats.get("wrong_document", 0) + 1
        self.stats["manual_review"] += 1
        self.write_failure("check the receipt", why)
        print(f"  {said}, so nothing was saved.")
        return False

    def _capture_document(self, target_page, purchase: Purchase,
                          out_path: Path, content_kind: str = "") -> None:
        """Render the receipt/invoice Walmart presents, to PDF.

        Walmart keeps the invoice its Print invoice button prints, logo,
        items, totals and barcode, in a hidden block of the live details
        page, and the primary path prints that block in print media with
        everything else hidden (site.printing_its_invoice), a bot check that
        comes up over the page in the meantime among it. The block was
        waited for before the page was checked (_save_receipt), so it is
        looked at once here, and taken only when it names this order. Until
        late September 2026 the page's own print style showed the items, and
        a page without the block is still printed that way, and the run says
        so (_before_the_print). Re-rendering a saved HTML snapshot loses the
        print stylesheet, so it is only a last resort.
        """
        self._block = None
        # Primary: print the live page (print media -> receipt only).
        try:
            log.info("Capture path: live page printToPDF (print media)")
            with site.printing_its_invoice(target_page, purchase) as block:
                self._before_the_print(block)
                receipt_pdf.print_page_to_pdf(target_page, out_path)
            return
        except Exception as e:
            log.warning("Live printToPDF failed (%s); trying fallbacks", type(e).__name__)
        # Fallback: a print iframe still in the DOM.
        frame = site.find_printing_frame(target_page, wait_ms=2000)
        if frame is not None:
            try:
                log.info("Capture path: live print iframe")
                receipt_pdf.print_frame_to_pdf(target_page, frame, out_path)
                return
            except Exception as e:
                log.warning("Print-iframe capture failed (%s); falling back", type(e).__name__)
        # Last resort: the HTML snapshot captured at print() time.
        snapshot = receipt_pdf.get_print_snapshot(target_page)
        if snapshot:
            log.info("Capture path: print-call HTML snapshot (%d chars)", len(snapshot))
            receipt_pdf.print_html_to_pdf(target_page, snapshot, out_path)
            return
        log.info("Capture path: plain page print")
        receipt_pdf.print_page_to_pdf(target_page, out_path)

    def _before_the_print(self, block, again: bool = False) -> None:
        """What became of Walmart's own invoice for the print about to be
        made, a site.InvoiceBlock. Said on the console when the order page
        is printed in its place, once a purchase unless the second try finds
        something else, and written into the run's journal, which a failure
        file carries. The last one is kept for the facts of a document put
        aside."""
        told = (again and self._block is not None and not self._block.found
                and self._block.state == block.state)
        self._block = block
        try:
            self.journal.result("its own invoice is printed" if block.found
                                else "the order page is printed",
                                invoice_block=block.facts())
        except Exception:
            pass
        if block.found:
            log.info("Printing Walmart's own invoice from the order page")
        elif not told:
            print("  " + PRINTED_THE_PAGE.get(block.state,
                                              PRINTED_THE_PAGE[site.INVOICE_UNREAD]))

    def _check(self, path: Path, purchase: Purchase, printed_from: str = "",
               counted: int = 0):
        """The check a saved document goes through.

        The words it looks for include this order's number the way Walmart
        prints it, in hyphenated groups, when the page it was printed from
        is this order's own and the document prints the order's own total.
        The unbroken number was on none of the Walmart documents measured,
        and an invoice that never says Walmart otherwise passed only when an
        item name came out on the paper the way it was read from the page
        (#63). A page that is not this order's, a list of orders among them,
        gets nothing from this.

        A document that passes has to print the order's items as well, at
        least one of those read from its page, when any were. #63's invoices
        were the order's own and printed none, because Walmart's print style
        had come to hide the item list, and the order's number and total
        passed them. That is how a run saved receipts with no items on them
        and called them done. When no name could be looked for, a document
        has to print an item row once the order has items by its own
        account, its items read, the count beside its page's subtotal
        (`counted`) or the one beside the document's own
        (site.items_left_out)."""
        text = receipt_pdf.pdf_text(path)
        tokens = receipt_pdf.expected_tokens_for(purchase)
        if purchase.order_number and purchase.order_number in (printed_from or ""):
            tokens += site.order_number_as_printed(text, purchase.order_number,
                                                   purchase.total)
        result = receipt_pdf.validate_pdf(path, self.config["min_pdf_bytes"], tokens)
        if result.ok:
            why = site.items_left_out(text, purchase.items, counted)
            if why:
                return ValidationResult(False, why,
                                        size_bytes=result.size_bytes,
                                        page_count=result.page_count)
        return result

    def _finish_pdf(self, page, purchase: Purchase, out_path: Path,
                    popup=None, source_page=None, counted: int = 0) -> bool:
        purchase.pdf_path = str(out_path)
        purchase.pdf_filename = out_path.name
        self._record_state(purchase, State.PDF_SAVED)

        printed_from = self._address_of(source_page or page)
        result = self._check(out_path, purchase, printed_from, counted)
        if not result.ok:
            log.warning("Validation failed (%s); retrying once", result.reason)
            self.stats["validation_failures"] += 1
            try:
                retry_page = source_page or page
                # Looked at once more, since the run already waited for it.
                with site.printing_its_invoice(retry_page, purchase) as block:
                    self._before_the_print(block, again=True)
                    receipt_pdf.print_page_to_pdf(retry_page, out_path)
                printed_from = self._address_of(retry_page)
                result = self._check(out_path, purchase, printed_from, counted)
            except Exception as e:
                log.warning("Retry failed: %s", type(e).__name__)
        if not result.ok:
            # Quarantine the questionable file; never mark Completed.
            quarantine = unique_path(self.paths.manual_review, out_path.name,
                                     self.config["max_path_length"])
            try:
                quarantine = receipt_pdf.move_to_review(
                    out_path, quarantine, self.config["max_path_length"])
            except OSError:
                quarantine = out_path
            purchase.pdf_path = str(quarantine)
            purchase.pdf_filename = quarantine.name
            self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                               notes=f"PDF validation failed: {result.reason}")
            self._write_csv_rows(purchase, receipt_status="Validation Failed",
                                 processing_status=State.NEEDS_MANUAL_REVIEW.value,
                                 notes_extra=f"Validation: {result.reason}")
            self.stats["manual_review"] += 1
            print(f"  !! Validation failed ({result.reason}); moved to Manual Review.")
            # What the file holds, never its words, so the next report says
            # which of a blank print, another page or an invoice unlike the
            # ones this app was built on it was. A put-aside used to leave
            # nothing to attach, and Diagnose looks at the page later, by
            # which time it may be showing something else (#63).
            try:
                facts = site.pdf_facts(quarantine, purchase, printed_from, counted)
            except Exception:
                facts = {}
            # And what became of Walmart's own invoice at the last print,
            # missing, empty or found, so a summary printed in its place can
            # be told from an invoice that printed no item.
            if self._block is not None:
                facts["invoice_block"] = self._block.facts()
            self.write_failure("check the saved document",
                               "it did not read as this purchase", postmortem=facts)
            return False

        purchase.receipt_count = 1
        # Sticky marker: a valid PDF was produced, so this purchase is done for
        # good and will not be re-downloaded even if the file is later deleted.
        self._record_state(purchase, State.PDF_VERIFIED, extra={
            "pdf_size": result.size_bytes, "pdf_pages": result.page_count,
            "downloaded_ok": True})
        self.stats["new_files"].append(str(out_path))
        return True

    @staticmethod
    def _address_of(page) -> str:
        try:
            return page.url or ""
        except Exception:
            return ""

    # -- records ------------------------------------------------------------

    def _record_state(self, purchase: Purchase, state: State,
                      notes: str = "", extra: Optional[dict] = None):
        purchase.state = state.value
        if notes:
            purchase.notes = (purchase.notes + "; " if purchase.notes else "") + notes
        rec = purchase.to_dict()
        if extra:
            rec.update(extra)
        not_shown.let_go_on_save(self, purchase, state, rec)
        # A receipt saved before keeps its record while a Download again
        # saves no copy of its own (paperpull_core.saved_copy).
        if saved_copy.holds(self, purchase.key, rec):
            return
        self.progress.update(purchase.key, rec)  # atomic save on every update
        found = {"state": state.value}
        if purchase.purchase_date:
            # The order page's date once it is read, so a run limited to some
            # dates places this purchase before opening its page (#63).
            found["purchase_date"] = purchase.purchase_date
        self.discovery.update(purchase.key, found)

    def _write_csv_rows(self, purchase: Purchase, receipt_status: str,
                        processing_status: str, notes_extra: str = ""):
        notes = "; ".join(x for x in (purchase.notes, notes_extra) if x)
        items = purchase.items or [Item(name="")]
        self.order_csv.append_rows([{
            "Account Holder": self.config.get("owner", ""),
            "Purchase Date": purchase.purchase_date,
            "Purchase Type": purchase.purchase_type,
            "Order or Receipt Number": purchase.order_number,
            "Order Status": purchase.status,
            "Item Name": it.name,
            "Quantity": it.quantity,
            "Unit Price": it.unit_price,
            "Line Item Total": it.line_total,
            "Order Total": purchase.total,
            "Fulfillment Method": it.fulfillment or purchase.fulfillment,
            "Return Status": it.return_status,
            "Purchase Summary": purchase.summary,
            "PDF Filename": purchase.pdf_filename,
            "Purchase Details URL": purchase.details_url,
            "Receipt URL": purchase.receipt_url,
            "Processing Status": processing_status,
            "Notes": notes,
        } for it in items])

        if purchase.pdf_filename or receipt_status != "Downloaded":
            prog = self.progress.get(purchase.key) or {}
            self.index_csv.append_rows([{
                "Account Holder": self.config.get("owner", ""),
                "Purchase Date": purchase.purchase_date,
                "Purchase Type": purchase.purchase_type,
                "Order or Receipt Number": purchase.order_number,
                "Order Total": purchase.total,
                "Purchase Summary": purchase.summary,
                "PDF Filename": purchase.pdf_filename,
                "PDF Full Path": purchase.pdf_path,
                "Document Type": purchase.document_type,
                "Receipt Status": receipt_status,
                "Receipt Count": purchase.receipt_count,
                "Classification Confidence": purchase.confidence,
                "Receipt URL": purchase.receipt_url,
                "PDF File Size": prog.get("pdf_size", ""),
                "PDF Page Count": prog.get("pdf_pages", ""),
                "Downloaded At": now_iso() if purchase.pdf_filename else "",
                "Verified At": now_iso() if prog.get("pdf_pages") else "",
                "Processing Status": processing_status,
                "Notes": notes,
            }])

    # -- modes --------------------------------------------------------------

    def cmd_pilot(self, online: bool = True, instore: bool = True):
        self.stats["mode"] = "pilot"
        types = ([ONLINE] if online else []) + ([IN_STORE] if instore else [])
        print("PILOT MODE - limited supervised test run.")
        self.cmd_discover(types=types, quiet=False, finish=False)
        selected: List[Purchase] = []
        limits = {}
        if online:
            limits[ONLINE] = self.config["pilot_online"]
            selected += self._select_purchases(ONLINE, limit=limits[ONLINE])
        if instore:
            limits[IN_STORE] = self.config["pilot_instore"]
            selected += self._select_purchases(IN_STORE, limit=limits[IN_STORE])
        if not selected:
            print("\nNo purchases discovered to pilot. Run --diagnose to inspect pages.")
            self._stop_if_cut_short()
            return
        print(f"\nProcessing {len(selected)} pilot purchase(s)...")
        by_dates = self._dates_asked()
        self._about_undated(selected, by_dates)
        reached = self.process_purchases(selected, dry_run=self.args.dry_run,
                                         limits=limits, by_dates=by_dates)
        self._pilot_report(reached)
        self._stop_if_cut_short()

    @staticmethod
    def _about_undated(selected: List[Purchase], by_dates: bool) -> None:
        unplaced = sum(1 for p in selected if not p.purchase_date)
        if by_dates and unplaced:
            print(f"{unplaced} of them {'shows' if unplaced == 1 else 'show'} no date "
                  "until {} order page is open. Any that".format(
                      "its" if unplaced == 1 else "their"))
            print("turns out to be outside the dates asked for is left alone, and is")
            print(f"not counted as taken. At most {DATES_LEARNED_PER_RUN} pages are opened "
                  "for that in one run.")

    def _say_left_alone(self) -> None:
        """What a run limited to dates left alone, none of it a failure."""
        outside = self.stats.get("outside_dates", 0)
        if outside:
            print(f"\n{outside} purchase(s) turned out to be outside the dates asked for.")
            print("They were not saved and not marked done, so a run that includes")
            print("their dates takes them.")
        waiting = self.stats.get("undated_left", 0)
        if waiting:
            print(f"\n{waiting} order(s) with no date yet were not opened, since this run")
            print(f"had opened {DATES_LEARNED_PER_RUN} order pages only to learn their dates, "
                  "as many as one")
            print("run does. The dates it learned are kept, so the next run carries on")
            print("from there.")
        again = self.stats.get("no_date_again", 0)
        if again:
            print(f"\n{again} order(s) were not opened, since their order page showed no")
            print("date last time. A run without dates takes them.")

    def _pilot_report(self, selected: List[Purchase]):
        print("\n" + "=" * 70)
        print("PILOT RESULTS - please inspect these files before approving a full run")
        print("=" * 70)
        problems = []
        for p in selected:
            rec = self.progress.get(p.key) or {}
            state = rec.get("state", "?")
            fn = rec.get("pdf_filename", "")
            print(f"\n  {p.purchase_type}  {rec.get('purchase_date', p.purchase_date)}  "
                  f"#{rec.get('order_number', p.order_number)}")
            print(f"    State:      {state}")
            print(f"    Summary:    {rec.get('summary','')} "
                  f"[confidence: {rec.get('confidence','')}]")
            print(f"    PDF:        {fn or '(none)'}")
            if fn:
                path = Path(shared_folder.path_text(rec.get("pdf_path")))
                exists = shared_folder.file_there(path)
                # Measured from the file itself. The size and pages were
                # only ever recorded for a file that passed its check, so a
                # file put aside in Manual Review read "? bytes, ? pages"
                # although it was right there to measure (#63).
                size, pages = self._measured(path) if exists else ("?", "?")
                print(f"    PDF exists: {exists}  ({size} bytes, {pages} pages)")
                if not exists:
                    problems.append(f"{p.key}: PDF missing")
            # A Download again that saved nothing kept the saved copy's
            # record as it was, so it is said here (paperpull_core.saved_copy).
            if saved_copy.tried(self, p.key):
                problems.append(f"{p.key}: {saved_copy.tried(self, p.key)}")
            if state in (State.NEEDS_MANUAL_REVIEW.value, State.FAILED.value,
                         State.NO_RECEIPT_AVAILABLE.value):
                problems.append(f"{p.key}: {state} - {rec.get('notes','')}")
        # Not a problem. They are simply not this run's (#63).
        self._say_left_alone()
        print("\n" + "-" * 70)
        if problems:
            print("Needs attention:")
            for pr in problems:
                print(f"  ! {pr}")
        else:
            print("No problems detected in the pilot.")
        print("\nPilot finished. Inspect the PDFs and CSVs in:")
        print(f"  {self.paths.root}")
        print("Nothing further will run until you explicitly start a full command,")
        print("e.g.:  python walmart_receipts.py --all")

    @staticmethod
    def _measured(path: Path):
        """A file's size in bytes and its page count, "?" for pages that
        cannot be counted."""
        try:
            size = path.stat().st_size
        except OSError:
            return "?", "?"
        pages = receipt_pdf.validate_pdf(path, 0).page_count
        return size, (pages or "?")

    def cmd_run(self, types: List[str], mode_name: str):
        if mode_name == "all" and not self.args.yes:
            print("This will download your FULL available Walmart purchase history")
            print(f"({', '.join(types)}). Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        self.cmd_discover(types=types, quiet=False, finish=False)
        selected: List[Purchase] = []
        for t in types:
            selected += self._select_purchases(t)
        print(f"\nProcessing {len(selected)} purchase(s)...")
        by_dates = self._dates_asked()
        self._about_undated(selected, by_dates)
        cap = self.args.max_purchases
        self.process_purchases(selected, dry_run=self.args.dry_run,
                               limits={t: cap for t in types} if cap else None,
                               by_dates=by_dates)
        self._say_left_alone()
        self._stop_if_cut_short()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # Resume works from the purchases a Discover found. After one that
        # stopped before the list was read whole, that is some of them or none,
        # and Resume finished clean with the rest never looked for. So the list
        # is read before anything else, and a listing that stops again stops
        # the run (paperpull_core.listing). A list read again only in part
        # still goes on with what it found, and the run stops at its end.
        if listing.read_again_first(self):
            self.cmd_discover(quiet=True, finish=False)
        # Only the purchases inside the run's scope, chosen as Pilot and Run
        # All choose them, so a Resume with a year chosen takes that year
        # alone. The limit waits until the done ones are left out.
        known = self._select_purchases(None, limit=0)
        pend, aside = [], []
        for p in known:
            if not self._already_done(p):
                pend.append(p)
            elif self._put_aside(p):
                aside.append(p)
        pend.sort(key=lambda p: p.purchase_date or "0000", reverse=True)
        # An order whose card shows no date is placed by its order page, as
        # in Run All, so one outside the scope is left alone.
        by_dates = self._dates_asked()
        if self.args.max_purchases and not by_dates:
            # Without dates every order opened counts, so the list is cut
            # here as it always was.
            pend = pend[:self.args.max_purchases]
        # Copies put aside count as done, and Resume used to leave them out
        # and then call every purchase complete.
        if aside:
            self._say_put_aside(aside)
        if not pend:
            # A scoped Resume knows only that its own part is done.
            print("Nothing else to resume." if aside else
                  "Nothing to resume - everything in scope is complete."
                  if listing.scoped(self) else
                  "Nothing to resume - all discovered purchases are complete.")
            self._stop_if_cut_short()
            return
        print(f"Resuming: {len(pend)} incomplete purchase(s).")
        self._about_undated(pend, by_dates)
        # The limit is counted as the run takes them, as in Run All, so an
        # order opened only to learn it is outside the dates takes no place.
        self.process_purchases(pend, dry_run=self.args.dry_run, by_dates=by_dates,
                               limit=self.args.max_purchases)
        self._say_left_alone()
        self._stop_if_cut_short()

    def _say_put_aside(self, aside: List[Purchase]) -> None:
        """How many purchases an earlier run put aside, which a run skips, how
        to have them fetched again, and where each one's copy is."""
        n = len(aside)
        if n == 1:
            print("1 purchase put aside by an earlier run is skipped. Delete its copy "
                  "to have it fetched again.")
        else:
            print(f"{n} purchases put aside by an earlier run are skipped. Delete a "
                  "purchase's copy to have it fetched again.")
        for p in aside:
            rec = self._put_aside(p)
            copy = Path(rec.get("pdf_path", ""))
            print(f"  {p.purchase_type} {rec.get('purchase_date') or p.purchase_date or '(date unknown)'} "
                  f"#{p.order_number}, its copy in {copy.parent.name} as {copy.name}")


    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.

        A naming scheme improves and the files on disk keep the old one.
        Nothing about them needs fetching, only their names are wrong, so
        nothing is asked of the provider here (#43, #49). A preview
        unless --apply is given."""
        self.stats["mode"] = "rename"
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)))

    def cmd_verify(self):
        self.stats["mode"] = "verify"
        rows = self.index_csv.read_all()
        if not rows:
            print("Receipt index is empty - nothing to verify.")
            return
        bad = 0
        seen_keys = {}
        for row in rows:
            path = row.get("PDF Full Path", "")
            key = f"{row.get('Purchase Type')}:{row.get('Order or Receipt Number')}"
            seen_keys[key] = seen_keys.get(key, 0) + 1
            if not path:
                continue
            result = receipt_pdf.validate_pdf(Path(path), self.config["min_pdf_bytes"])
            mark = "OK " if result.ok else "BAD"
            if not result.ok:
                bad += 1
                print(f"  {mark} {row.get('PDF Filename','')}: {result.reason}")
            row["Verified At"] = now_iso() if result.ok else row.get("Verified At", "")
        dups = {k: c for k, c in seen_keys.items() if c > 1}
        self.index_csv.rewrite(rows)
        print(f"\nVerified {len(rows)} index rows; {bad} problem(s).")
        if dups:
            print("Note: multiple index rows for these purchases (may be legitimate "
                  "multi-document orders):")
            for k, c in dups.items():
                print(f"  {k}: {c} rows")

    def cmd_review_names(self):
        renaming.review_names(self, ask)

    @property
    def requests(self):
        """Which of the provider's own calls happened, and what came back.

        Made on first use like the journal, and started at once, because
        it only sees what arrives after it starts listening. An app that
        drives an API rather than a page declares no selectors for the
        census to count, and this is what it has instead."""
        if self._requests is None:
            self._requests = Requests(getattr(self, "_work_page", None),
                                      getattr(site, "is_safe_url", None))
            self._requests.start()
        return self._requests

    @property
    def journal(self):
        """The run's journal, made the first time anything writes to it.

        Lazy, because a run that never opens a page has nothing to say
        and an app that fails before the browser is up must not fail
        differently because of this. It watches every selector the app
        declares, since choosing between them is a decision nobody can
        make before the first failure."""
        if self._journal is None:
            self._journal = Journal(getattr(self, "_work_page", None),
                                    getattr(site, "FALLBACK", None),
                                    is_safe_url=site.is_safe_url)
        return self._journal

    def write_failure(self, step: str, reason: str, text: str = "",
                      postmortem: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke."""
        if self.stats.get("failure_files"):
            return
        extra = {"postmortem": postmortem} if postmortem else None
        # A checkpoint at the moment it gave up. It is also what makes the
        # journal when nothing had written to it yet, and every tester file
        # sent in on 2026-09-25 came back without one for that reason.
        try:
            if getattr(self, "_work_page", None) is not None:
                self.journal.checkpoint("when the run gave up")
        except Exception:
            pass
        path = failure.write_failure(
            self.paths.diagnostics,
            command=self.stats.get("mode") or "run",
            step=step, reason=reason,
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            is_safe_url=site.is_safe_url,
            provider='Walmart', text=text, extra=extra)
        if not path:
            return
        self.stats["failure_files"] = 1
        try:
            import json as _failure_json
            said = failure.summarize(_failure_json.loads(
                Path(path).read_text(encoding="utf-8")))
        except Exception:
            said = []
        if said:
            print("  What it noticed:")
            for line in said[:6]:
                print("    - %s" % line)
        print("  Read it through, then attach it to this provider's issue on")
        print("  GitHub. It is the one thing that saves a round of guessing.")

    def write_survey(self) -> None:
        """The survey Diagnose is safe to send.

        Diagnose writes a detailed file for repairing this provider, and
        that file holds the page's own title, the URL with its query
        string, the text of the rows it found and the labels of the
        controls. The panel said to attach it to an issue, which is not
        something that file is for.

        So this is written beside it, on the same list of what may leave
        that the failure file uses, and it is the one to send.
        """
        failure.write_survey(
            self.paths.diagnostics,
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            provider='Walmart')

    def cmd_diagnose(self):
        """Inspect one purchase per type and record local diagnostics."""
        self.stats["mode"] = "diagnose"
        words = words_for('Walmart', site)
        page = self.page()
        if not self.discovery.data:
            # A survey, which goes on with whatever the list read.
            self.cmd_discover(quiet=True, finish=False)
        for ptype in (ONLINE, IN_STORE):
            candidates = self._select_purchases(ptype, limit=1)
            if self.args.order_number:
                candidates = [p for p in
                              self._select_purchases(None, limit=None)
                              if p.order_number == self.args.order_number]
            if not candidates:
                print(f"No {ptype} purchase available to diagnose.")
                continue
            p = candidates[0]
            print(f"\nDiagnosing {ptype} purchase #{shape_label(p.order_number, words)} ...")
            # Each file is a look of its own (tabs.TabReads).
            tab = tabs.TabReads(page, site.is_safe_url)
            info = {"purchase": p.key, "timestamp": now_iso()}
            try:
                site.goto_details(page, p)
                tab.sure()
                info["url"] = page.url
                info["title"] = page.title()
                info["signed_out"] = site.looks_signed_out(page)
                info["challenge"] = site.detect_security_challenge(page)
                buttons = []
                for role in ("button", "link", "tab"):
                    try:
                        loc = page.get_by_role(role)
                        for i in range(min(loc.count(), 80)):
                            t = (loc.nth(i).inner_text(timeout=800) or "").strip()
                            if t and len(t) < 80:
                                buttons.append({"role": role, "name": t})
                    except Exception:
                        continue
                info["controls"] = buttons
                info["receipt_section_found"] = site.open_receipt_section(page)
                controls = site.find_print_receipt_controls(page)
                info["print_receipt_controls"] = len(controls)
                info["invoice_controls"] = len(site.find_invoice_controls(page))
                info["iframe_receipt"] = site.find_receipt_iframe(page) is not None
                info["items_extracted"] = [i.name for i in site.extract_items(page)][:20]
                shot = self.paths.diagnostics / f"diagnose-{ptype}.png"
                tab.screenshot(shot)
                info["screenshot"] = str(shot)
            except Exception as e:
                info["error"] = str(e)
            out = self.paths.diagnostics / f"diagnose-{ptype}.json"
            tab.keep(info)
            write_shaped(out, info, words)
            print(f"  Wrote {out}")
            print("  That is the detailed file, for repairing this provider. Any word")
            print("  in it that is not on PaperPull's fixed list is written as its")
            print("  shape, a for a letter and 9 for a digit, so it can be attached")
            print("  too. Read it through first.")
            if tab.shot:
                print("  The screenshot beside it shows the page as it is, so it stays")
                print("  on this machine.")
            if not tab.skipped:
                print(f"  Print-receipt controls found: "
                      f"{shape_tree(info.get('print_receipt_controls', '?'), words)}; "
                      f"receipt section: {shape_tree(info.get('receipt_section_found', '?'), words)}")

    # -- run summary --------------------------------------------------------

    def cmd_record(self):
        """Record the path a person takes to a receipt, so this app can be
        written or repaired to take the same one. Downloads nothing, and
        captures no keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Walmart',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates_processed"] if d)
        new_files = s.get("new_files", [])
        lines = [
            "Walmart Receipts - run summary",
            "=" * 40,
            f"Run start:                 {s['started']}",
            f"Run end:                   {s['ended']}",
            f"Mode:                      {s['mode'] or '(none)'}",
            f"Online purchases known:    {s['online_discovered']}",
            f"In-store purchases known:  {s['instore_discovered']}",
            f"NEW files this run:        {len(new_files)}",
            f"Receipts downloaded:       {s['receipts_downloaded']}",
            f"Invoices downloaded:       {s['invoices_downloaded']}",
            f"Skipped (already done):    {s['skipped_completed']}",
            f"Canceled purchases:        {s['canceled']}",
            f"No printable receipt:      {s['no_receipt']}",
            f"Needs manual review:       {s['manual_review']}",
            f"Failed:                    {s['failed']}",
            f"Duplicate filenames (#'d): {s['duplicate_filenames']}",
            f"PDF validation failures:   {s['validation_failures']}",
            f"Outside the dates asked:   {s.get('outside_dates', 0)}",
            f"Undated, left for later:   {s.get('undated_left', 0)}",
            f"Earliest date processed:   {dates[0] if dates else '-'}",
            f"Latest date processed:     {dates[-1] if dates else '-'}",
            "",
        ]
        atomic_write_text(self.paths.run_summary, "\n".join(lines))
        # A plain list of exactly the files downloaded THIS run (all new, since
        # already-downloaded items are skipped). Handy for knowing what to
        # import into paperless-ngx, and safe to ignore/delete afterward.
        # Not for Verify or a dry run, which save nothing and leave the
        # list as the last download run wrote it (lists_what_it_saved).
        if lists_what_it_saved(s, self.args):
            atomic_write_text(
                self.paths.root / "new-this-run.txt",
                f"# {len(new_files)} file(s) downloaded on this run "
                f"({s['ended']}):\n" + NEW_LIST_NOTE
                + "\n".join(sorted(new_files)) + "\n")
            if new_files:
                print(f"\n{len(new_files)} NEW file(s) downloaded this run "
                      f"(listed in new-this-run.txt).")
        report_run_result(s)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Local supervised Walmart receipt downloader")
    modes = [
        ("login", "open browser for manual Walmart sign-in"),
        ("discover", "discovery pass only; writes discovery.json"),
        ("pilot", "pilot: 5 newest Online + 3 newest In-store"),
        ("pilot-online", "pilot Online section only"),
        ("pilot-instore", "pilot In-store section only"),
        ("online", "process all Online purchases"),
        ("instore", "process all In-store purchases"),
        ("all", "process everything (asks for confirmation)"),
        ("resume", "resume incomplete purchases"),
        ("verify", "re-validate every indexed PDF"),
        ("rename", "rename downloaded files to this app's current naming"),
        ("review-names", "interactively fix low-confidence names"),
        ("diagnose", "inspect one purchase per section, write diagnostics"),
        ("record", "record your own path to a receipt, so this app can be repaired"),
    ]
    for name, help_text in modes:
        ap.add_argument(f"--{name}", action="store_true", help=help_text)
    ap.add_argument("--apply", action="store_true",
                    help="with --rename, actually rename (default is a preview)")
    ap.add_argument("--dry-run", action="store_true",
                    help="extract and plan filenames but save no PDFs/CSVs")
    ap.add_argument("--year", type=int)
    ap.add_argument("--start-date")
    ap.add_argument("--end-date")
    ap.add_argument("--max-purchases", type=int)
    ap.add_argument("--order-number")
    ap.add_argument("--include-invoices", action="store_true",
                    help="save invoices (to Invoices folder) when no receipt exists")
    ap.add_argument("--yes", action="store_true", help="skip the --all confirmation prompt")
    ap.add_argument("--redownload", action="store_true",
                    help="re-download everything in scope, ignoring the "
                         "'already downloaded' memory (rebuilds deleted files)")
    ap.add_argument("--config", help="use an alternate config file, e.g. "
                                     "config.spouse.json (separate account)")
    ap.add_argument("--open-browser", action="store_true",
                    help="launch a sign-in browser using this config's profile/port")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    for d in (args.start_date, args.end_date):
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            print(f"Bad date '{d}': use YYYY-MM-DD")
            return 2

    app = App(args)
    try:
        if getattr(args, "open_browser", False):
            app.cmd_open_browser()
        elif args.login:
            app.cmd_login()
        elif args.discover:
            app.stats["mode"] = "discover"
            app.cmd_discover()
        elif args.pilot:
            app.cmd_pilot()
        elif getattr(args, "pilot_online"):
            app.cmd_pilot(online=True, instore=False)
        elif getattr(args, "pilot_instore"):
            app.cmd_pilot(online=False, instore=True)
        elif args.online:
            app.cmd_run([ONLINE], "online")
        elif args.instore:
            app.cmd_run([IN_STORE], "instore")
        elif args.all:
            app.cmd_run([ONLINE, IN_STORE], "all")
        elif args.resume:
            app.cmd_resume()
        elif args.verify:
            app.cmd_verify()
        elif args.rename:
            app.cmd_rename()
        elif getattr(args, "review_names"):
            app.cmd_review_names()
        elif args.record:
            app.cmd_record()
        elif args.diagnose:
            app.cmd_diagnose()
            app.write_survey()
        elif args.dry_run:
            app.cmd_run([ONLINE, IN_STORE], "dry-run")
        else:
            build_parser().print_help()
            return 0
    except KeyboardInterrupt:
        print("\nStopped by user. Progress saved.")
        return 130
    finally:
        app.progress.save(leaving=True)
        app.discovery.save(leaving=True)
        # A run that only looked at the page writes no summary. The
        # summary rewrites new-this-run.txt, and for a mode that
        # downloads nothing that means replacing the real list from
        # the last download run with an empty one.
        if app.stats["mode"] in ("discover", "rename"):
            # Discover and Rename download nothing, so the run summary
            # and new-this-run.txt stay as the last download run wrote
            # them, and only the panel is told how it ended. The panel
            # moves what a run saved into a documents folder with a
            # Rename, and its empty list made that run read as one that
            # saved nothing (#103).
            report_run_result(app.stats)
        elif app.stats["mode"] not in ("", "diagnose", "record"):
            app.write_run_summary()
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

