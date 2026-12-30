"""Best Buy purchase-history & receipt downloader (local, supervised).

Usage:
    python bestbuy_receipts.py --login
    python bestbuy_receipts.py --discover
    python bestbuy_receipts.py --pilot            (newest few of each kind)
    python bestbuy_receipts.py --all
    python bestbuy_receipts.py --resume
    python bestbuy_receipts.py --verify
    python bestbuy_receipts.py --review-names
    python bestbuy_receipts.py --diagnose [--order-number N]
    python bestbuy_receipts.py --dry-run

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-purchases N  --order-number N

Everything runs locally. No receipt data leaves this machine.
Authentication is always manual (--login opens a browser and waits for you).
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import failure
from paperpull_core import tabs
from paperpull_core import listing
from paperpull_core import not_shown
from paperpull_core import pressing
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
import bestbuy_site as site
from paperpull_core.models import (IN_STORE, ONLINE, Item, Purchase, State)
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped

from storage import (CsvFile, JsonStore, ORDER_HISTORY_COLUMNS, Paths,
                     RECEIPT_INDEX_COLUMNS, atomic_write_text, build_pdf_filename, load_config, now_iso, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from paperpull_core.closing_tabs import close_tab
log = logging.getLogger("bestbuy_receipts")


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
        # Set when the history query stopped before the history's end, so the
        # run stops at its end rather than finish (see _stop_if_cut_short).
        self._history_cut_short = False
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "online_discovered": 0, "instore_discovered": 0,
            "receipts_downloaded": 0,
            "skipped_completed": 0, "canceled": 0, "no_receipt": 0,
            "manual_review": 0, "failed": 0, "duplicate_filenames": 0,
            "validation_failures": 0, "dates_processed": [], "new_files": [],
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

        The default mode is CDP-attach: the user runs `login.bat`, which
        opens an ordinary Chromium and lets the user sign in as a human
        (handling any verification themselves). This tool then connects to
        that already-open browser over the DevTools protocol and reads the
        pages the user is authorized to see, so the sign-in and any
        multi-factor step stay entirely with the user and the session is
        never scripted. Best Buy sits behind bot protection, which is why the
        browser is the person's own Edge or Chrome, and no stealth or
        evasion is used anywhere. Set "cdp_url" to ""
        in config.json to fall back to launching a dedicated browser with
        its own persistent profile instead.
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
            # window Best Buy opens to print also has window.print() intercepted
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
            print("\n!! Best Buy appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9273")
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
        """Open the purchase history and say what is there, as (listed,
        challenge).

        Only the history's range menu shows a signed-in session. When it
        does not come the page is looked at again for a little while,
        because a bot check can leave the page blank and a moment later
        turn it into the check itself, and one look at the blank page finds
        nothing to name. That one look is how Walmart's --login said
        Success on a page that was about to be blocked, and this app asked
        the same way."""
        if site.goto_orders(page):
            return True, site.detect_security_challenge(page)
        challenge = site.challenge_after_a_moment(page)
        return site.orders_listed(page), challenge

    def _open_orders(self, page) -> None:
        """Open the purchase history and go on only once it is there.

        Discovery used to go on from a page the range menu never came to.
        It found no history query there, wrote a failure file and finished
        as though there were nothing new, so a run could read as clean with
        its new purchases missed."""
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
            print("\n!! Your Best Buy purchase history did not load, so this cannot")
            print("find any purchases. Look at the browser window. If Best Buy is")
            print("asking you to prove you are human, or asking you to sign in,")
            print("answer it there yourself. I will NOT attempt to bypass it.")
            self.write_failure("open the purchase history",
                               "the purchase history did not show its range menu")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page shows your purchases (or Ctrl+C to quit)... ") is None:
                print("Once it shows your purchases, run this again.")
                raise SystemExit(0)
        self.check_session(page)

    def cmd_login(self):
        if self.config.get("cdp_url"):
            # CDP mode: the browser is launched by login.bat (not here). This
            # just verifies we can connect and that you are signed in.
            print("Checking the connection to your signed-in Best Buy browser...\n")
            page = self.page()
            listed, challenge = self._look_at_orders(page)
            if challenge:
                print(f"!! {challenge}")
                print("Resolve it yourself in the browser window, then re-run --login.")
            elif site.looks_signed_out(page):
                print("Connected, but Best Buy shows the signed-out page.")
                print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
            elif listed:
                print("Success: connected to your signed-in Best Buy session.")
                print("Keep that browser window OPEN, then run the diagnostics or pilot.")
            else:
                print("Connected, but your Best Buy purchase history did not load, so")
                print("this cannot say whether you are signed in. Look at the browser")
                print("window. If Best Buy asks you to prove you are human, or asks you")
                print("to sign in, answer it there yourself, keep the window OPEN, then")
                print("re-run --login.")
            self.close()
            return
        print("Opening bestbuy.com in a dedicated supervised browser profile.")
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
            print("Sign in in the browser, then run:  python bestbuy_receipts.py --login")
        elif listed:
            print("Signed-in session detected.")
        else:
            print("Your Best Buy purchase history did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window, answer")
            print("anything Best Buy asks there yourself, then run --login again.")
        self.close()

    @staticmethod
    def _history_facts(hist: dict) -> dict:
        """How far the history query got, for a failure file. Counts, and the
        word for why it stopped."""
        return {"years": hist.get("years", 0), "answered": hist.get("answered", 0),
                "last": bool(hist.get("last")), "stop": hist.get("stop") or "",
                "status": hist.get("status", 0)}

    def _walk_years(self, page, query) -> dict:
        """The history, asked of the page's own query for each year back from
        this one, ten at a time, until three years in a row hold nothing or
        the oldest year asked for has been read. Returns {"entries", "years",
        "answered", "last", "stop", "status", "year"}.

        "last" is what shows the history was read to its end. "answered"
        counts the years that gave at least one page, so 0 is a history that
        did not come and never an empty one. "stop" is the word for why the
        walk ended short of its end (site.fetch_year), "status" the HTTP
        status of that answer, 0 when none came, and "year" the year it
        stopped at.

        Past the oldest year Best Buy keeps, the query answers with GraphQL
        errors in place of the year's first page rather than with an empty
        list, RECORDED on the account this was built on, where an empty year
        came just before. That is the end of the history wherever it comes,
        after a year with purchases too, since an account's oldest year can
        hold purchases, and a stop there would end every run on it. This
        year is never past it, so errors there are a fault. A refusal, a
        request with no answer and an answer without the history are faults
        wherever they come, after an empty year too, since a January with
        nothing bought yet would otherwise end a history refused at last
        year. A year refused right after a year with purchases, and a request
        with no answer at all, used to end the walk as though the history
        were over, and the run finished clean with the older purchases
        missed."""
        from datetime import date as _date
        floor = self.args.start_date or self.config.get("default_start_date")
        this_year = _date.today().year
        if self.args.year:
            years = [int(self.args.year)]
        else:
            last = int(floor[:4]) if floor else 2000
            years = list(range(this_year, last - 1, -1))
        hist = {"entries": [], "years": 0, "answered": 0, "last": False,
                "stop": "", "status": 0, "year": 0}
        if not years:
            hist["last"] = True
            return hist
        if not query:
            hist["stop"] = "no query"
            return hist
        empty_run, seen = 0, set()
        for year in years:
            got = site.fetch_year(page, query, year)
            hist["years"] += 1
            fresh = [e for e in got["entries"] if str(e.get("id")) not in seen]
            for e in fresh:
                seen.add(str(e.get("id")))
            hist["entries"] += fresh
            if got.get("pages"):
                hist["answered"] += 1
            log.info("Purchase history %d: %d purchase(s)%s", year, len(fresh),
                     "" if got["complete"] else ", answer %s, not complete" % got["status"])
            stop = got.get("stop") or ""
            if stop == "graphql errors" and not got.get("pages") and year != this_year:
                log.info("%d answered errors in place of its first page, the history ends here", year)
                break
            if stop:
                hist.update(stop=stop, status=got.get("code") or 0, year=year)
                return hist
            empty_run = 0 if fresh else empty_run + 1
            if empty_run >= 3 and not self.args.year:
                log.info("three years in a row with nothing, the history ends here")
                break
            # A polite pause between years. Asked for quickly, Best Buy's bot
            # protection starts resetting every request, the page's own too.
            self._delay()
        hist["last"] = True
        return hist

    def _read_history(self, page, need_it: bool = True) -> dict:
        """The purchase history, as _walk_years gives it.

        The page drawing is not the query answering. Best Buy's bot
        protection stops answering a session that asks too quickly, and it
        can refuse a request from a page that drew. Discovery read a history
        that gave no year as one with nothing new in it and finished clean,
        so Pilot and Run All went on as though there were nothing to
        download. Now the run stops here the way it stops on a history that
        never drew, claiming nothing, and at a console it asks and then reads
        the history again. Resume and Diagnose, which do not need it
        (need_it=False), say so and go on with the purchases already found
        when the query gives no year. A history page that never draws stops
        them in _open_orders, as it stops every run."""
        from datetime import date as _date
        while True:
            self._open_orders(page)
            try:
                choices = site.year_choices(page)
                query = site.capture_history_query(
                    page, choices[0] if choices else str(_date.today().year))
                hist = self._walk_years(page, query)
            except site.Refused as refused:
                log.warning("Could not read the purchase history: %s", type(refused).__name__)
                hist = {"entries": [], "years": 0, "answered": 0, "last": False,
                        "stop": "control refused", "status": 0, "year": 0}
            if hist["answered"] or hist["last"]:
                return hist
            self.progress.save(backup=True)
            print("\n!! Your purchase history did not come when this asked Best Buy for it")
            print(f"({site.why_it_stopped(hist)}), so this cannot say which purchases are new.")
            if hist["stop"] == "control refused":
                print("Its year menu does not read the way this app knows it, so nothing was")
                print("pressed. Best Buy may have changed the page. Run Diagnose and send the")
                print("file it writes, so the app can be repaired.")
                self.write_failure("read the purchase history",
                                   "the year menu did not read as one",
                                   postmortem=self._history_facts(hist))
                if not need_it:
                    print("This goes on with the purchases already found.")
                    return hist
                raise SystemExit(0)
            if hist["stop"] == "no answer":
                print("Best Buy's bot protection does this after too many requests in a short")
                print("time. Nothing is lost. Leave it for an hour before asking again.")
            else:
                print("Look at the browser window. If Best Buy is asking you to prove you are")
                print("human, or asking you to sign in, answer it there yourself. I will NOT")
                print("attempt to bypass it.")
            self.write_failure("read the purchase history", "the history query gave no year",
                               postmortem=self._history_facts(hist))
            if not need_it:
                print("This goes on with the purchases already found.")
                return hist
            if browser_launcher.ask_or_none(
                    "Press Enter to ask Best Buy for your purchases again (or Ctrl+C to quit)... ") is None:
                print("Run this again in a while.")
                raise SystemExit(0)

    def _stop_if_cut_short(self) -> None:
        """A run that did not read the whole purchase history did not finish,
        and must not read as a clean one. Once it has used what came, it
        leaves on SystemExit the way a run leaves on a sign-out, which the
        panel reports as stopped after Pilot, Run All and Resume."""
        if self._history_cut_short:
            print("\nNot all of your purchase history came, so this run stops here rather")
            print("than finish. Run it again later to read the rest.")
            raise SystemExit(0)

    def cmd_discover(self, types: Optional[List[str]] = None, quiet: bool = False,
                     finish: bool = True, need_history: bool = True) -> dict:
        """Discovery pass: the history through the page's own query, a year
        at a time.

        The history page shows a few purchases at once and draws only the
        ones on screen, and it opens on "Past 3 Years", which is capped. What
        it draws from is one query per year. So one year is chosen in its
        menu, the query the page makes is kept, and that query is asked again
        from inside the page for each year back from this one, ten at a time,
        until three years in a row hold nothing. Choosing the year is a
        filter, and nothing else is pressed.

        When the query stops short of the history's end after giving some
        years (_walk_years), the purchases in them are real and are kept, and
        Pilot, Run All and Resume go on with them, but older ones are
        missing, so the run stops at its end rather than finish. With
        finish=False the caller does that once it has used them.
        need_history=False is Resume's and Diagnose's, which go on with the
        purchases already found even when no year comes."""
        # A Discover that stops on the way, however it stops, is noted as one
        # that stopped, so Resume reads the list again (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        n_new = {ONLINE: 0, IN_STORE: 0}
        floor = self.args.start_date or self.config.get("default_start_date")

        hist = self._read_history(page, need_it=need_history)
        entries = hist["entries"]
        references = sum(1 for e in entries if site.is_reference(e))
        if references:
            log.info("%d older order(s) Best Buy keeps only as a reference, with no "
                     "details page, so there is no receipt to save", references)
        cards = [site.entry_to_purchase(e) for e in entries]
        dropped_by_scope = 0
        for purchase in cards:
            if not purchase:
                continue
            if types and purchase.purchase_type not in types:
                continue
            if floor and purchase.purchase_date and purchase.purchase_date < floor:
                dropped_by_scope += 1
                continue  # before the cutoff: never record or download
            key = purchase.key
            if self.discovery.get(key) is None:
                rec = purchase.to_dict()
                rec["state"] = State.DISCOVERED.value
                self.discovery.update(key, rec, save=False)
                n_new[purchase.purchase_type] += 1
            else:
                self.discovery.update(key, {
                    "details_url": purchase.details_url,
                    "receipt_url": purchase.receipt_url,
                    "total": purchase.total or self.discovery.get(key).get("total", ""),
                    "status": purchase.status or self.discovery.get(key).get("status", ""),
                }, save=False)
        self.discovery.save()

        if hist["last"]:
            # Only a walk to the history's end lets Resume carry on without
            # reading it again. A run for one year, or from a start date,
            # reads only that part of the history, and listing.read_whole
            # leaves the note as it was before that run for it.
            listing.read_whole(self)
        elif hist["answered"]:
            self._history_cut_short = True
            year = hist.get("year")
            print(f"\n!! Best Buy stopped giving your purchase history at {year} "
                  f"({site.why_it_stopped(hist)}),")
            print(f"so purchases from {year} and before may be missing. What came is kept,")
            print("and this run stops at its end rather than finish.")
            if hist.get("stop") == "no answer":
                print("Its bot protection does this after too many requests in a short time.")
                print("Leave it for an hour, then run it again.")
            else:
                print("Run it again later to read the rest.")
            self.write_failure("read the purchase history", "the history query stopped partway",
                               postmortem=self._history_facts(hist))
        else:
            # Resume or Diagnose, going on with the purchases found before
            # (_read_history).
            self._history_cut_short = True

        all_recs = list(self.discovery.data.values())
        self.stats["online_discovered"] = sum(
            1 for r in all_recs if r.get("purchase_type") == ONLINE)
        self.stats["instore_discovered"] = sum(
            1 for r in all_recs if r.get("purchase_type") == IN_STORE)

        if not quiet:
            said = ("Discovery read part of your purchase history." if self._history_cut_short
                    else "Discovery complete.")
            print(f"\n{said} Purchases known: {len(all_recs)} "
                  f"({self.stats['online_discovered']} online, "
                  f"{self.stats['instore_discovered']} in store)")
            if dropped_by_scope:
                print(f"  {dropped_by_scope} fell outside the scope you set.")
            by_year = {}
            for r in all_recs:
                y = (r.get("purchase_date") or "?")[:4]
                by_year[y] = by_year.get(y, 0) + 1
            summary = ", ".join(f"{y}: {c}" for y, c in sorted(by_year.items(), reverse=True))
            print(f"  ({summary or 'none'})")
            dates = sorted(r.get("purchase_date") for r in all_recs if r.get("purchase_date"))
            if dates:
                print(f"  Date range: {dates[0]} .. {dates[-1]}")
        if finish:
            self._stop_if_cut_short()
        return n_new

    # -- selection ----------------------------------------------------------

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
        if args.year:
            purchases = [p for p in purchases if p.purchase_date.startswith(str(args.year))]
        # Hard floor: never process orders before the configured start date
        floor = args.start_date or self.config.get("default_start_date")
        if floor:
            purchases = [p for p in purchases
                         if p.purchase_date and p.purchase_date >= floor]
        if args.start_date:
            purchases = [p for p in purchases if p.purchase_date and p.purchase_date >= args.start_date]
        if args.end_date:
            purchases = [p for p in purchases if p.purchase_date and p.purchase_date <= args.end_date]
        purchases.sort(key=lambda p: p.purchase_date or "0000", reverse=newest_first)
        limit = limit if limit is not None else args.max_purchases
        if limit:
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
        # a review copy counts only if its PDF is still present and valid;
        # a quarantined / failed one should be retried.
        if state == State.NEEDS_MANUAL_REVIEW.value:
            pdf_path = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(pdf_path, self.config["min_pdf_bytes"])
        return False

    # -- processing core ----------------------------------------------------

    def process_purchases(self, purchases: List[Purchase], dry_run: bool = False):
        page = self.page()
        for i, purchase in enumerate(purchases, 1):
            print(f"\n[{i}/{len(purchases)}] {purchase.purchase_type} "
                  f"{purchase.purchase_date or '(date unknown)'} "
                  f"#{purchase.order_number}")
            if self._already_done(purchase):
                print(not_shown.skipped(self.progress.get(purchase.key),
                                        "  Already completed and PDF verified - skipping."))
                self.stats["skipped_completed"] += 1
                continue
            # Which document the run is on, so a failure file says how far
            # it got and whether it ever reached a second one.
            try:
                self.journal.op("next_item" if i > 1 else "open_item",
                                "take a document", ordinal=i)
            except Exception:
                pass
            try:
                self.process_one(page, purchase, dry_run=dry_run)
            except KeyboardInterrupt:
                print("\nInterrupted. Progress is saved; run --resume to continue.")
                raise
            except Exception as e:
                log.error("Purchase download failed: %s", type(e).__name__)
                self._record_state(purchase, State.FAILED, notes=f"Unhandled error: {e}")
                self.stats["failed"] += 1
            self._delay()

    def process_one(self, page, purchase: Purchase, dry_run: bool = False):
        # ---- open details (retry once, per spec 22) ----
        for attempt in (1, 2):
            try:
                site.goto_details(page, purchase)
                # Signing in again at a console leaves the page on the
                # purchase history, and the history was read as this
                # purchase, which has no items on it. So the purchase is
                # opened again for as long as the check had to ask.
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
        self.journal.checkpoint('a document is saved')
        self.stats["receipts_downloaded"] += 1
        print(f"  Saved: {purchase.pdf_filename}")

    # -- receipt saving -----------------------------------------------------

    def _save_receipt(self, page, purchase: Purchase) -> bool:
        """Save the Best Buy details page as a verified PDF receipt.

        The details page IS the receipt, the store or delivery address,
        every item with its item and model numbers, the payment method and
        the total billed. process_one has already opened it, and the page's
        own heading must name this purchase before anything is saved, so a
        page that answered for another purchase is never filed under this
        one. Nothing is clicked, Print Details included.
        """
        if site.looks_signed_out(page):
            print("  Best Buy is asking you to verify your sign-in.")
            print("  Complete it in the browser window.")
            self.check_session(page)
            site.goto_details(page, purchase)
            if site.looks_signed_out(page):
                self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                   notes="Could not pass re-authentication")
                self.stats["manual_review"] += 1
                return False

        if not site.on_details_page(page):
            site.goto_details(page, purchase)
        site.scroll_full_page(page)

        # A page that did not fill in says nothing about whether the purchase
        # has a receipt, so the next run asks for it again (#70).
        if not site.receipt_is_present(page):
            self.write_failure("open the receipt", "the details page never showed total billed")
            return not_shown.tried_again(self, purchase, "The details page did not fill in")

        shown = site.details_number(page)
        if shown != purchase.order_number:
            # Refused, not saved. A receipt filed under another purchase's
            # name is worse than none, because nobody looks for it.
            self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                               notes="The details page named a different purchase")
            self.stats["wrong_document"] = self.stats.get("wrong_document", 0) + 1
            self.stats["manual_review"] += 1
            self.write_failure("check the receipt", "the details page named a different purchase")
            print("  The details page is for a different purchase - nothing was saved.")
            return False

        # A return keeps its own kind, so its file says what it is.
        purchase.document_type = "Return" if purchase.document_type == "Return" else "Receipt"
        folder = self.paths.folder_for(purchase.purchase_type,
                                       purchase.document_type)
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
            ok = self._finish_pdf(page, purchase, out_path, source_page=page)
            return ok
        except Exception as e:
            log.error("PDF generation failed: %s", type(e).__name__)
            self._record_state(purchase, State.FAILED,
                               notes=f"PDF generation failed: {e}")
            self.stats["failed"] += 1
            return False

    def _capture_document(self, target_page, purchase: Purchase,
                          out_path: Path) -> None:
        """Render the Best Buy details receipt to PDF.

        Printed as it stands the page runs to three pages of navigation and
        footer around the receipt. site.isolate_receipt keeps only the
        smallest visible block holding this purchase's number, a total and
        a SKU, a display change in the local page only, and CDP
        Page.printToPDF renders it. Print Receipt is never pressed.
        """
        site.isolate_receipt(target_page, purchase.order_number)
        try:
            log.info("Capture path: isolated order-details printToPDF")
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

    def _finish_pdf(self, page, purchase: Purchase, out_path: Path,
                    popup=None, source_page=None) -> bool:
        purchase.pdf_path = str(out_path)
        purchase.pdf_filename = out_path.name
        self._record_state(purchase, State.PDF_SAVED)

        tokens = receipt_pdf.expected_tokens_for(purchase)
        result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"], tokens)
        if not result.ok:
            log.warning("Validation failed (%s); retrying once", result.reason)
            self.stats["validation_failures"] += 1
            try:
                retry_page = source_page or page
                receipt_pdf.print_page_to_pdf(retry_page, out_path)
                result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"], tokens)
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
            return False

        purchase.receipt_count = 1
        # Sticky marker: a valid PDF was produced, so this purchase is done for
        # good and will not be re-downloaded even if the file is later deleted.
        self._record_state(purchase, State.PDF_VERIFIED, extra={
            "pdf_size": result.size_bytes, "pdf_pages": result.page_count,
            "downloaded_ok": True})
        self.stats["new_files"].append(str(out_path))
        return True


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
        self.discovery.update(purchase.key, {"state": state.value})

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

    def cmd_pilot(self):
        self.stats["mode"] = "pilot"
        print("PILOT MODE - limited supervised test run.")
        self.cmd_discover(types=[ONLINE, IN_STORE], quiet=False, finish=False)
        # Some of each kind, since a store receipt and an online order are
        # two different pages and a pilot of one proves nothing about the
        # other.
        selected: List[Purchase] = (
            self._select_purchases(IN_STORE, limit=self.config.get("pilot_instore", 3))
            + self._select_purchases(ONLINE, limit=self.config.get("pilot_online", 3)))
        if not selected:
            print("\nNo purchases discovered to pilot. Run --diagnose to inspect pages.")
            self._stop_if_cut_short()
            return
        print(f"\nProcessing {len(selected)} pilot purchase(s)...")
        try:
            self.process_purchases(selected, dry_run=self.args.dry_run)
        except not_shown.STOPS:
            # Five receipt pages in a row showed nothing, and the run stops.
            # The table of what the pilot did comes first all the same.
            not_shown.report_anyway(self._pilot_report, selected)
            raise
        self._pilot_report(selected)
        self._stop_if_cut_short()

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
                print(f"    PDF exists: {exists}  "
                      f"({rec.get('pdf_size','?')} bytes, {rec.get('pdf_pages','?')} pages)")
                if not exists:
                    problems.append(f"{p.key}: PDF missing")
            # A Download again that saved nothing kept the saved copy's
            # record as it was, so it is said here (paperpull_core.saved_copy).
            if saved_copy.tried(self, p.key):
                problems.append(f"{p.key}: {saved_copy.tried(self, p.key)}")
            if state in (State.NEEDS_MANUAL_REVIEW.value, State.FAILED.value,
                         State.NO_RECEIPT_AVAILABLE.value):
                problems.append(f"{p.key}: {state} - {rec.get('notes','')}")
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
        print("e.g.:  python bestbuy_receipts.py --all")

    def cmd_run(self, types: List[str], mode_name: str):
        if mode_name == "all" and not self.args.yes:
            print("This will download your FULL available Best Buy purchase history")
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
        self.process_purchases(selected, dry_run=self.args.dry_run)
        self._stop_if_cut_short()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # Resume works from the purchases a Discover found. After one that
        # stopped before the history came, or when only part of it came,
        # that is none or some of them, and Resume finished clean on those
        # with the rest never looked for. So the history is read first, and
        # when it does not come this time either, Resume still goes on with
        # the purchases it has and stops at its end.
        # On an install that has never listed anything, Resume says so and
        # stops (paperpull_core.listing).
        if listing.read_again_first(self):
            self.cmd_discover(quiet=True, finish=False, need_history=False)
        # Only the purchases inside the run's scope, chosen as Pilot and Run
        # All choose them, so a Resume with a year chosen takes that year
        # alone. The limit waits until the done ones are left out.
        pend = self._select_purchases(None, limit=0)
        pend = [p for p in pend if not self._already_done(p)]
        pend.sort(key=lambda p: p.purchase_date or "0000", reverse=True)
        if self.args.max_purchases:
            pend = pend[:self.args.max_purchases]
        if not pend:
            # A scoped Resume knows only that its own part is done.
            print("Nothing to resume - everything in scope is complete."
                  if listing.scoped(self) else
                  "Nothing to resume - all discovered purchases are complete.")
            self._stop_if_cut_short()
            return
        print(f"Resuming: {len(pend)} incomplete purchase(s).")
        self.process_purchases(pend, dry_run=self.args.dry_run)
        self._stop_if_cut_short()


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
        drives an API rather than a page has no selectors for the census
        to count, and this is what it has instead."""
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
                      postmortem: dict = None, extra: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke."""
        if self.stats.get("failure_files"):
            return
        # `extra` is a stop's facts, as pressing.stop_run hands them on.
        extra = dict(extra or {})
        if postmortem:
            extra["postmortem"] = postmortem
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
            provider='Best Buy', text=text, extra=extra or None)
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

    def write_survey(self, stopped=None) -> None:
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
            provider='Best Buy',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        """Inspect one purchase per type and record local diagnostics."""
        self.stats["mode"] = "diagnose"
        words = words_for('Best Buy', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        stopped = None
        if not self.discovery.data:
            # A survey goes on whatever the history does, since a history
            # that does not come is what one is for.
            try:
                self.cmd_discover(quiet=True, finish=False, need_history=False)
            except pressing.Stop as stop:
                # A press on the year menu it would not make. The look below
                # would meet the same press, so it is not made again.
                stopped = stop
        # The history first, every year of it, since a purchase missing
        # from the list is invisible from any one receipt.
        history, opened, offered, query = None, False, [], None
        try:
            from datetime import date as _date
            if stopped is None:
                opened = site.goto_orders(page)
                tab.sure()
                try:
                    offered = site.year_choices(page)
                    query = site.capture_history_query(
                        page, offered[0] if offered else str(_date.today().year))
                except pressing.Stop as stop:
                    # Something over the year menu, say. Nothing past the
                    # stop is pressed.
                    stopped = stop
            this_year = _date.today().year
            # With no query no year is asked for, so after a stop the survey
            # is of the page as it shows.
            tab.sure()
            history = site.history_survey(page, query, range(this_year, this_year - 8, -1))
            history["years_offered"] = offered
        except pressing.Stop as stop:
            stopped = stop
        except tabs.TabNotRead:
            # The tab is somewhere this app does not read, and the file says
            # so (tabs.TabReads).
            history = history or {}
        except Exception as e:
            print(f"  Could not survey the purchase history: {type(e).__name__}")
        report = history
        if stopped is not None:
            # The file says the history was not read and why, in the stop's
            # own words.
            stop = stopped
            report = dict(history or {}, documents_page_opened=bool(opened),
                          stopped={"step": stop.step, "reason": stop.reason, "facts": stop.facts})
        if report is not None:
            counted = [h for k, h in (history or {}).items() if k.isdigit()]
            after = {"cards_collected": sum(h.get("entries", 0) for h in counted),
                     "became_purchases": sum(h.get("entries", 0) for h in counted)}
            out = self.paths.diagnostics / "diagnose-history.json"
            tab.keep(report)
            write_shaped(out, report, words)
            print(f"  Wrote {out}")
            print("  That is the detailed file, for repairing this provider. Any word")
            print("  in it that is not on PaperPull's fixed list is written as its")
            print("  shape, a for a letter and 9 for a digit, so it can be attached")
            print("  too. Read it through first.")
            if tab.shot:
                print("  The screenshot beside it shows the page as it is, so it stays")
                print("  on this machine.")
            if not tab.skipped:
                print(f"  Purchase history: {shape_tree(after.get('cards_collected'), words)} "
                      f"card(s) collected, {shape_tree(after.get('became_purchases'), words)} "
                      f"became purchases.")
        if stopped is not None:
            # Nothing past the stop is pressed, so no purchase is opened, and
            # the survey main() writes next carries the stop.
            self._diagnose_stopped = stopped
            pressing.say(stopped)
            return

        for ptype in [IN_STORE, ONLINE]:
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
                info["items_extracted"] = [i.name for i in site.extract_items(
                    page.locator("body").inner_text(timeout=8000))][:20]
                info["number_matches"] = site.details_number(page) == p.order_number
                shot = self.paths.diagnostics / f"diagnose-{ptype}.png"
                tab.screenshot(shot)
                info["screenshot"] = str(shot)
            except Exception as e:
                info["error"] = str(e)
            out = self.paths.diagnostics / f"diagnose-{ptype}.json"
            tab.keep(info)
            write_shaped(out, info, words)
            print(f"  Wrote {out}")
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
                          provider='Best Buy',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates_processed"] if d)
        new_files = s.get("new_files", [])
        lines = [
            "Best Buy Receipts - run summary",
            "=" * 40,
            f"Run start:                 {s['started']}",
            f"Run end:                   {s['ended']}",
            f"Mode:                      {s['mode'] or '(none)'}",
            f"Online orders known:       {s['online_discovered']}",
            f"Store purchases known:     {s['instore_discovered']}",
            f"NEW files this run:        {len(new_files)}",
            f"Receipts downloaded:       {s['receipts_downloaded']}",
            f"Skipped (already done):    {s['skipped_completed']}",
            f"Canceled purchases:        {s['canceled']}",
            f"No printable receipt:      {s['no_receipt']}",
            f"Needs manual review:       {s['manual_review']}",
            f"Failed:                    {s['failed']}",
            f"Duplicate filenames (#'d): {s['duplicate_filenames']}",
            f"PDF validation failures:   {s['validation_failures']}",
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
    ap = argparse.ArgumentParser(description="Local supervised Best Buy receipt downloader")
    modes = [
        ("login", "open browser for manual Best Buy sign-in"),
        ("discover", "discovery pass only; writes discovery.json"),
        ("pilot", "pilot: newest few of each kind"),
        ("all", "process every purchase (asks for confirmation)"),
        ("resume", "resume incomplete purchases"),
        ("verify", "re-validate every indexed PDF"),
        ("rename", "rename downloaded files to this app's current naming"),
        ("review-names", "interactively fix low-confidence names"),
        ("diagnose", "inspect one purchase of each kind, write diagnostics"),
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
        elif args.all:
            app.cmd_run([IN_STORE, ONLINE], "all")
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
            app.cmd_run([IN_STORE, ONLINE], "dry-run")
        else:
            build_parser().print_help()
            return 0
    except pressing.Stop as stop:
        # A press it would not make, something over the year menu say, stops
        # the run here with the reason said and the failure file written.
        pressing.stop_run(app, stop)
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

