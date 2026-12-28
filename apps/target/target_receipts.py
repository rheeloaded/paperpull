"""Target purchase-history & receipt downloader (local, supervised).

Usage:
    python target_receipts.py --open-browser   sign in (leave the window open)
    python target_receipts.py --login          check that connection
    python target_receipts.py --discover
    python target_receipts.py --pilot            (5 newest Online + 3 newest In-store)
    python target_receipts.py --pilot-online
    python target_receipts.py --pilot-instore
    python target_receipts.py --online
    python target_receipts.py --instore
    python target_receipts.py --all
    python target_receipts.py --resume
    python target_receipts.py --verify
    python target_receipts.py --review-names
    python target_receipts.py --diagnose [--order-number N]
    python target_receipts.py --dry-run

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-purchases N  --order-number N  --include-invoices

Everything runs locally. No receipt data leaves this machine.
Authentication is always manual (--login opens a browser and waits for you).
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import failure
from paperpull_core import listing
from paperpull_core import not_shown
from paperpull_core import redirects
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core import tabs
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

from paperpull_core import browser as browser_launcher
from paperpull_core import classification, receipt_pdf, scope, ubuntu
import target_site as site
from paperpull_core.models import (IN_STORE, ONLINE, Item, Purchase, State)
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, JsonStore, ORDER_HISTORY_COLUMNS, Paths,
                     RECEIPT_INDEX_COLUMNS, atomic_write_text, build_pdf_filename, load_config, now_iso, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from paperpull_core.closing_tabs import close_tab
log = logging.getLogger("target_receipts")


def ask(prompt: str) -> str:
    """input() that stops cleanly (progress already saved by callers) when
    no interactive console is attached, instead of corrupting the run."""
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this command from a real console window (use the .bat files).")
        raise SystemExit(3)


def _discard(path) -> None:
    """Remove a staging file, if it is still there."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _part_order(entry: dict):
    """An invoice's place among its order's, "2 of 3" coming second. One
    whose page said nothing of it sorts last."""
    part = entry.get("part") or ""
    return int(part.split(" of ")[0]) if part else 99


def _there(path) -> bool:
    """Whether a file is there, and False for one that cannot be asked
    about, in a folder the person may not read for instance."""
    try:
        return Path(path).exists()
    except OSError:
        return False


def _among(entry, entries) -> bool:
    """Whether this very entry is one of these, by identity, not by value."""
    return any(entry is e for e in entries)


# An invoice's place among its order's, as the walk writes it.
_PART = re.compile(r"\d+ of \d+")


def _listed(entry) -> Optional[dict]:
    """One entry of an order's list of invoices as the walk reads it, or
    None for one that names no file. A value a crash or a hand edit left
    that is not what the walk writes reads as none, as every record value
    does. An entry whose file is not text names no invoice, so that invoice
    is fetched again, and one with no place is known by its number. Such an
    entry raised in the walk, and the order failed on every run without its
    invoices being tried."""
    if not (isinstance(entry, dict) and isinstance(entry.get("file"), str)
            and entry["file"].strip()):
        return None
    part, number = entry.get("part"), entry.get("number")
    return dict(entry, part=part if isinstance(part, str) and _PART.fullmatch(part) else "",
                number=number.strip() if isinstance(number, str) else "",
                kept=bool(entry.get("kept", True)), names=bool(entry.get("names")))


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------


class App:
    _journal = None
    _requests = None
    # Set when discovery passed over a year the filter offered and could not
    # choose, so the run goes on with what it read and stops at its end
    # rather than finish (_stop_if_cut_short).
    _list_cut_short = False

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
        self._cdp_mode = False
        self._prints_caught = False
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "online_discovered": 0, "instore_discovered": 0,
            "receipts_downloaded": 0, "invoices_downloaded": 0,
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
        """The supervised browser, attached to or launched.

        Attaching is the way every other app here works, and this one is
        the reason why. It launched its own browser through Playwright,
        which makes that browser a child of this process, so the window
        closed the moment a command returned. A tester saw it open and
        vanish and could not sign in at all, and the first repair only
        stopped the crash, because nothing done inside a process that is
        about to exit can keep its child alive (#48).

        `login.bat` now starts an ordinary browser that outlives it, on
        this config's own debugging port, and this attaches to the window
        the person signed into. An older config with no `cdp_url` keeps
        the launched-here behavior, so nobody's working setup changes
        under them.
        """
        if self._context is not None:
            return self._context
        from playwright.sync_api import sync_playwright
        from paperpull_core import browser as browser_launcher

        cdp_url = self.config.get("cdp_url")
        if cdp_url:
            self._pw = sync_playwright().start()
            try:
                self._browser = self._pw.chromium.connect_over_cdp(cdp_url)
            except Exception as e:
                self._pw.stop()
                self._pw = None
                raise not_signed_in(cdp_url, e)
            if not self._browser.contexts:
                raise SystemExit("That browser has no tab open. Open one and try again.")
            self._context = self._browser.contexts[0]
            self._cdp_mode = True
            # The print hook is not put on here. It goes on in _catch_prints,
            # before the pages a receipt is printed from (#48).
            self._context.set_default_timeout(30000)
            return self._context

        # No cdp_url: the old way, kept for an install made before this.
        executable = None
        # Playwright's own Chromium is used only where the sign-in step would
        # put it first. On Linux that is only where a build sits in
        # chrome-linux, so an install that has been using its own browser
        # keeps it.
        if not browser_launcher.bundled_chromium_first():
            name, path = browser_launcher.find_browser(prefer_real=True)
            if path:
                executable = path
                print(f"Using the {name} installed on this computer, in a "
                      f"profile of this app's own.")
            elif not browser_launcher.fetch_bundled_chromium():
                raise SystemExit(
                    "This app needs a Chromium-based browser and none was "
                    "found. Install Chrome or Edge, or run this from a "
                    "terminal to be offered the download.")
        self._pw = sync_playwright().start()
        profile = browser_launcher.profile_folder(self.config["profile_dir"])
        profile.mkdir(parents=True, exist_ok=True)
        self._context = browser_launcher.launch_own_browser(self._pw.chromium, 
            str(profile),
            headless=False,
            accept_downloads=True,
            viewport={"width": 1400, "height": 950},
            **({"executable_path": executable} if executable else {}),
        )
        self._context.set_default_timeout(30000)
        return self._context

    def _catch_prints(self) -> None:
        """Put the print hook on every page opened from here on.

        A receipt is taken at the moment Target calls print(), so the pages a
        receipt is printed from need the hook. It used to go on the moment the
        app attached, and then every page it opened carried a replaced
        window.print and two globals of this app's own, which any script on
        the page can see. That included the order list, where nothing is ever
        printed and where Target's press and hold check came up for a tester
        (#48). Now it goes on only before the purchases themselves, or the
        pages Diagnose and Record look at, are opened."""
        if getattr(self, "_prints_caught", False):
            return
        try:
            self.browser().add_init_script(receipt_pdf.PRINT_SUPPRESS_INIT_SCRIPT)
            self._prints_caught = True
        except Exception:
            pass

    def page(self):
        ctx = self.browser()
        if self._cdp_mode:
            # The tab Login left open on Target's own site, or else a tab of
            # this run's own, never a tab of another site. This took the
            # browser's first tab, whatever site it showed, read it for the
            # order list and then loaded it away to Target. A tab kept from
            # an earlier call is used again while it is still the run's own
            # or still on Target's site (tabs.new_tab).
            kept = getattr(self, "_work_page", None)
            if kept is not None and not kept.is_closed() and (
                    tabs.is_own(kept) or site.is_safe_url(kept.url or "")):
                return kept
            live = [p for p in ctx.pages if not p.is_closed()]
            mine = [p for p in live if site.is_safe_url(p.url or "")]
            page = tabs.pick(ctx, mine, site.looks_signed_out, self.config.get("cdp_url"))
        else:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # Remembered, so the diagnostics have something to look at and
        # to listen on.
        self._work_page = page
        self.requests
        return page

    def close(self):
        # Attached to the person's own browser, only the connection is let
        # go, never its context and its tabs (review of 0.41.0).
        try:
            if self._context and not getattr(self, "_cdp_mode", False):
                self._context.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._context = None
        self._pw = None
        self._prints_caught = False

    # -- session safety -----------------------------------------------------

    def check_session(self, page) -> bool:
        """Raise/pause on sign-out or security challenges. True when a sign-in,
        or a step of one, was answered and the orders page opened again, so
        the caller opens the page it was on again (reviews of 0.41.0)."""
        # Both of these used to wait at a prompt. Under the panel there is
        # nobody to answer, and waiting there took the run down with an
        # end-of-file rather than saying what had happened, so when there
        # is no console the run stops on its own terms and says what to do
        # about it. Progress is already saved either way (#48).
        challenge = site.detect_security_challenge(page)
        # Only the press and hold check is answered with the app gone, and
        # only in the person's own browser. A sign-in step-up, "Enter the
        # verification code", is answered at a prompt as before, and an
        # install from before cdp_url owns its window, which letting go of it
        # would close (review of 0.41.0).
        if (challenge and self.config.get("cdp_url")
                and any(m in challenge.lower() for m in site.PRESS_AND_HOLD_MARKERS)):
            self._stop_for_the_check(challenge)
        elif challenge:
            self.progress.save(backup=True)
            print(f"\n!! {challenge}")
            print("Processing stopped. Please resolve the challenge yourself in the")
            print("browser window. I will NOT attempt to bypass it.")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page looks normal again (or Ctrl+C to quit)... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
            # Answered, and the tab is wherever the step-up left it, so the
            # orders page is opened again and the caller opens its own page.
            # A purchase was read where the tab was left, found no receipt
            # and was marked No Receipt Available for good (second review of
            # 0.41.0).
            if not site.looks_signed_out(page):
                site.goto_orders(page)
                return True
        if site.looks_signed_out(page):
            self.progress.save(backup=True)
            print("\n!! Target appears to have signed you out.")
            print("Please sign in manually in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in again... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
            site.goto_orders(page)
            return True
        return False

    def _stop_for_the_check(self, challenge: str) -> None:
        """Target's bot check, a window asking to press and hold. It is the
        person's to answer, never this app's, and it is answered with this
        app gone. Until 0.41.0 a run at a console waited for the answer with
        the app still attached to the browser, so the check was answered in
        a browser under automation, and such a check can refuse a hold
        however long it is held, which is what the tester met on 0.39.2 and
        0.40.0 (#48). So what was read is saved, the app lets go of the
        browser, which stays open where it is, and the run stops. Resume
        carries on from there, discovering again first when the check came
        during Discover."""
        self.progress.save(backup=True)
        try:
            self.discovery.save()
        except Exception:
            pass
        self.close()
        print(f"\n!! {challenge}")
        print("Target wants to check that a person is at the keyboard. That is")
        print("yours to answer, and this app never presses it or gets around it.")
        print("It has let go of the browser and stopped, so the check sees only you.")
        print("In the Target window, reload the page first, then press and hold.")
        print("Once your orders show again, press Resume here, or run this again.")
        print("Everything read so far is kept.")
        raise SystemExit(0)

    # -- commands -----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window that outlives this command.

        The browser is started as its own process on this config's own
        debugging port, so closing this command does not close it. That
        is the whole point, and the reason this app moved to the same
        model as the other forty-seven (#48)."""
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9269")
        profile = self.config["profile_dir"]
        url = site.URLS.get("orders") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(
            profile, port, url, prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in window on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in to Target, leave that window OPEN, then {after_sign_in()}.")

    def _look_at_orders(self, page):
        """Open the order history and say what is there, as (listed,
        challenge).

        Only the history shows a signed-in session, its Online tab or a
        purchase. When it does not come the page is looked at again for a
        little while, because a bot check can leave the page blank and a
        moment later turn it into the check, and one look at the blank page
        finds nothing to name. Login looked once, and only for a sign-in
        page, so it said the session was signed in on a page with no history
        on it."""
        if site.goto_orders(page):
            return True, site.detect_security_challenge(page)
        return self._look_where_it_is(page)

    def _look_where_it_is(self, page):
        """What the orders page shows now, as (listed, challenge), without
        loading it again. A sign-in or a step-up answered at the console has
        just loaded it, and a tester counted Target's page loads before its
        check came, so another load straight after an answer is not made
        (#48)."""
        if site.orders_listed(page):
            return True, site.detect_security_challenge(page)
        challenge = site.challenge_after_a_moment(page)
        return site.orders_listed(page), challenge

    def _open_orders(self, page) -> None:
        """Open the order history and go on only once it is there.

        Discovery used to go on from a history that never came, find no
        purchases on the blank page and finish as though there were none,
        so a run read as clean with its new purchases missed."""
        listed, challenge = self._look_at_orders(page)
        answered = False
        while True:
            if listed:
                # Asked about once, as it always was, since going round again
                # would ask forever about a word on a page that is fine. A
                # sign-in or a step-up answered here opened the orders page
                # again, which is looked at where it is, and gone on from
                # only once the list is on it.
                if answered or not self.check_session(page):
                    return
                answered = True
                listed, challenge = self._look_where_it_is(page)
                continue
            if challenge or site.looks_signed_out(page):
                # Asked about, or under the panel the run stops there. In
                # the person's own browser the press and hold check lets go
                # of the browser and stops the run, at a console too (#48).
                # An answer that opened the orders page again is looked at
                # where it is.
                if self.check_session(page):
                    listed, challenge = self._look_where_it_is(page)
                else:
                    listed, challenge = self._look_at_orders(page)
                continue
            self.progress.save(backup=True)
            self.write_failure("open the order list", "the order list did not appear")
            if self.config.get("cdp_url"):
                self._stop_for_a_list_that_never_came()
            print("\n!! Your Target orders did not load, so this cannot find any of")
            print("them. Look at the browser window. If Target is asking you to press")
            print("and hold, or to sign in, answer it there yourself. I will NOT")
            print("attempt to bypass it.")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page shows your orders (or Ctrl+C to quit)... ") is None:
                print("Once it shows your orders, run this again.")
                raise SystemExit(0)
            listed, challenge = self._look_at_orders(page)

    def _stop_for_a_list_that_never_came(self) -> None:
        """The order history never came in the person's own browser, and
        nothing on the page could be named. Whatever the window shows is
        answered with this app gone, as Target's check is, since it may be
        that check in a form this app cannot read, and such a check can
        refuse a hold given under automation however long it is held (#48).
        So what was read is saved, the app lets go of the browser and the
        run stops, at a console too."""
        try:
            self.discovery.save()
        except Exception:
            pass
        self.close()
        print("\n!! Your Target orders did not load, so this cannot find any of them.")
        print("It has let go of the browser and stopped, so anything Target asks")
        print("sees only you. Look at the Target window. If it asks you to press and")
        print("hold, reload the page first, then press and hold. If it asks you to")
        print("sign in, sign in there. Once your orders show, press Resume here, or")
        print("run this again. Everything read so far is kept.")
        raise SystemExit(0)

    def cmd_login(self):
        # With a cdp_url this checks the window you signed into rather
        # than opening one. Opening it is --open-browser, which is a
        # separate process so that it outlives the command (#48).
        if self.config.get("cdp_url"):
            print("Checking the connection to your signed-in Target browser...\n")
            page = self.page()
            listed, challenge = self._look_at_orders(page)
            if challenge:
                print(f"!! {challenge}")
                print("Answer it yourself in that window, keep it OPEN, and press Login")
                print("again. If it asks you to press and hold, reload the page first,")
                print("then press and hold.")
            elif site.looks_signed_out(page):
                print("Connected, but Target shows the signed-out page.")
                print("Sign in in that window, keep it OPEN, and press Login again.")
            elif listed:
                print("Connected to your signed-in Target session.")
                print("Keep that window open, then press Discover or Pilot.")
            else:
                print("Connected, but your Target orders did not load, so this cannot say")
                print("whether you are signed in. Look at the Target window. If it asks")
                print("you to press and hold, reload the page first, then press and hold.")
                print("If it asks you to sign in, sign in there. Keep the window OPEN,")
                print("then press Login again.")
            self.close()
            return

        print("Opening Target.com in a dedicated supervised browser profile.")
        print("Sign in manually (username, password, any verification codes).")
        print("This tool never touches your credentials.\n")
        page = self.page()
        if not redirects.open_sign_in(page, site.URLS["home"], site.is_safe_url):
            raise SystemExit("The sign-in page did not open. Check the connection, then run "
                             "--login again.")
        # An install made before this app moved to attaching has no
        # cdp_url, and its browser is a child of this process, so there is
        # nothing to keep open once this returns. It waits where there is
        # somebody to wait for, and says what to do where there is not.
        if not browser_launcher.pause_for_sign_in():
            return
        listed, challenge = self._look_at_orders(page)
        if challenge:
            print(f"!! {challenge}")
            print("Resolve it yourself in the browser window, then run --login again.")
        elif site.looks_signed_out(page):
            print("It still looks like you are signed out; the orders page bounced to login.")
            print("Sign in in the browser, then run:  python target_receipts.py --login")
        elif listed:
            print("Signed-in session detected. Login state is stored in the local")
            print(f"browser profile: {self.config['profile_dir']}")
        else:
            print("Your Target orders did not load, so this cannot say whether you")
            print("are signed in. Look at the browser window, answer anything Target")
            print("asks there yourself, then run --login again.")
        self.close()

    def cmd_discover(self, types: Optional[List[str]] = None, quiet: bool = False,
                     finish: bool = True) -> dict:
        """Discovery pass over one or both history sections. Saves discovery.json.

        A list read only in part (a year passed over) keeps the purchases
        it found, and Pilot, Run All and Resume go on with them, but the run
        stops at its end rather than finish. With finish=False the caller
        does that once it has used them."""
        # A Discover that stops on the way, however it stops, is noted as one
        # that stopped, so Resume discovers again first (review of 0.41.0,
        # paperpull_core.listing).
        listing.started(self)
        counts = self._discover(types, quiet)
        # A list read in part is not whole, and the listing stays one that
        # stopped.
        if not self._list_cut_short:
            listing.read_whole(self)
        if finish:
            self._stop_if_cut_short()
        return counts

    def _stop_if_cut_short(self) -> None:
        """A run that did not read the whole purchase list did not finish,
        and must not read as a clean one. Once it has used what came, it
        leaves on SystemExit the way a run leaves on a sign-out, which the
        panel reports as stopped after Pilot, Run All and Resume."""
        if self._list_cut_short:
            print("\nNot all of Target's purchase list was read, so this run stops here rather")
            print("than finish. Run it again later to read the rest.")
            raise SystemExit(0)

    def _discover(self, types: Optional[List[str]] = None, quiet: bool = False) -> dict:
        types = types or [ONLINE, IN_STORE]
        page = self.page()
        counts = {}
        # A year the filter offered that could not be chosen was not read,
        # so the list is not whole however much else was.
        passed_over = False
        for ptype in types:
            # The list Login opened a moment ago is read where it is, when
            # nothing has been done to it and it is this kind's. Loading it
            # again the moment Pilot was pressed was the first of four page
            # loads a tester counted before Target's check came (#48). The
            # session and any check are looked at next, just as after a load,
            # so a check drawn over that list stops the run without the list
            # being loaded again under it. The second kind still loads the
            # page again, since by then the first kind's list is the one
            # showing. Anything else is opened, and gone on from only once
            # the list is there.
            if site.orders_already_open(page, ptype):
                log.info("Reading the %s order list already open, not loading it again",
                         ptype)
                self.check_session(page)
            else:
                self._open_orders(page)
            found_tab = site.select_history_tab(page, ptype)
            if ptype == IN_STORE and not found_tab:
                log.warning("In-store tab not found; recording zero in-store purchases "
                            "(run --diagnose to inspect the page).")
                counts[ptype] = 0
                continue
            n_new = 0
            year_options = site.get_year_options(page)
            keep = scope.period_filter(self.args, self.config)
            if keep is not None and year_options:
                wanted = [o for o in year_options if keep(o)]
                if len(wanted) < len(year_options):
                    log.info("%s: skipping %d year option(s) outside the run's scope",
                             ptype, len(year_options) - len(wanted))
                year_options = wanted
            option_list = year_options or [None]
            log.info("%s: url=%s year_options=%s", ptype, page.url, year_options)
            for option in option_list:
                if option is not None:
                    if not site.select_year_option(page, option):
                        log.info("%s: the year %r could not be chosen", ptype, option)
                        passed_over = True
                        continue
                    self._delay()
                n_cards = site.load_all_cards(page, ptype, delay_ms=int(
                    self.config["delay_min_seconds"] * 1000))
                # A bot check that came up while the list was paged stops
                # the run here, with the page left as it is, rather than on
                # the next load of the orders page, which would throw away an
                # answer the person had just given it (#48). check_session
                # lets go of the browser and stops the run, so the loop only
                # goes round again if the check went away on its own between
                # the two looks, and then the tab and year are chosen again.
                while site.detect_security_challenge(page):
                    self.check_session(page)
                    site.select_history_tab(page, ptype)
                    if option is not None:
                        site.select_year_option(page, option)
                    n_cards = site.load_all_cards(page, ptype, delay_ms=int(
                        self.config["delay_min_seconds"] * 1000))
                raw_cards = site.collect_cards(page, ptype)
                log.info("%s: %d card elements, %d raw cards collected",
                         ptype, n_cards, len(raw_cards))
                for card in raw_cards:
                    purchase = site.card_to_purchase(card, ptype)
                    if not purchase:
                        log.info("%s: unparseable card href=%r text=%r",
                                 ptype, card.href, (card.text or "")[:120])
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
            self.discovery.save()
            counts[ptype] = n_new
            self._delay()

        if passed_over:
            # The run goes on with what it read and stops at its end rather
            # than finish (_stop_if_cut_short), and Resume reads the list
            # again.
            self._list_cut_short = True
            print("\n!! Target's purchase list was not read whole, since a year its filter")
            print("offered could not be chosen. What was read is kept, and this run stops at")
            print("its end rather than finish. The next run reads the list again.")
            self.write_failure("read the purchase list", "some of the list could not be chosen")

        all_recs = list(self.discovery.data.values())
        online = [r for r in all_recs if r.get("purchase_type") == ONLINE]
        instore = [r for r in all_recs if r.get("purchase_type") == IN_STORE]
        self.stats["online_discovered"] = len(online)
        self.stats["instore_discovered"] = len(instore)

        if not quiet:
            print("\nDiscovery %s. Total known purchases: %d"
                  % ("read part of the purchase list" if self._list_cut_short else "complete",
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
                print("  (If Target limits history depth, older purchases simply were")
                print("   not shown by Target and are NOT included.)")
        return counts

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
        # Hard floor: never process orders before the configured start date, so
        # an archive that already holds the older years never walks them again.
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
        self._catch_prints()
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
                # Asked for again before each purchase, so a Target tab of the
                # person's that has left Target's site during the run is let go
                # of rather than loaded back onto Target, and a tab of the run's
                # own is used instead.
                page = self.page()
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
        self._note_done_before(purchase)
        # The number the purchase was listed under. extract_details takes a
        # labeled number off the page in its place, so a wrong page would
        # otherwise be checked against its own number.
        listed = purchase.order_number

        # ---- open details (retry once, per spec 22) ----
        for attempt in (1, 2):
            try:
                site.goto_details(page, purchase)
                # A sign-in answered here left the tab on the orders page, where
                # the receipt was then looked for and the purchase marked No
                # Receipt Available for good (review of 0.41.0). The purchase
                # is opened again for as long as the check had to ask, so a
                # person who pressed Enter before finishing is asked again.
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
        saved = self._save_receipt(page, purchase, listed)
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

    def _save_receipt(self, page, purchase: Purchase, listed: str = "") -> bool:
        """Locate the printable receipt and save it as a verified PDF.
        Returns True on success, and records the state it failed in
        otherwise.

        `listed` is the number the purchase was listed under, which the
        page is checked against before anything is printed."""
        opened = site.open_receipt_section(page)

        # Target requires fresh authentication to view Receipts & invoices.
        # If we got bounced to the sign-in page, pause for the user, then
        # navigate back and reopen the receipt section.
        if site.looks_signed_out(page):
            print("  Target is asking you to verify your sign-in to view receipts.")
            print("  Complete it in the browser window (passkey/password/code).")
            self.check_session(page)
            site.goto_details(page, purchase)
            opened = site.open_receipt_section(page)
            if site.looks_signed_out(page):
                self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                   notes="Could not pass receipt re-authentication")
                self.stats["manual_review"] += 1
                return False

        content_kind = site.wait_for_receipt_content(page) if opened else ""
        controls = site.find_print_receipt_controls(page)
        popup = None

        # The page has to be this purchase's before anything is taken from
        # it, its details page with the receipt open on it, or its receipts
        # page. A wrong page read first writes its own facts into the
        # purchase, and the check on the saved file would then find them.
        # The order list has no receipt on it, and a page that is not this
        # purchase's says nothing about whether it has one, so it is not
        # recorded as having none, which is final. Target's own check is
        # left to _handle_no_receipt, which stops the run for it (#48).
        why = site.not_this_purchase(page, listed or purchase.order_number)
        if why and not site.detect_security_challenge(page):
            return self._refuse_page(purchase, why)

        if opened is None or controls.unread:
            # A control naming the receipt could not be read or pressed, so
            # nothing is pressed and nothing is concluded (_left_unread).
            if not self._left_for_next_run(page, purchase, "the receipt"):
                self._left_unread(purchase, "the receipt")
            return False
        if not controls and not opened:
            return self._handle_no_receipt(page, purchase, listed)
        if opened and not controls and not content_kind:
            # Section opened but nothing receipt-like ever rendered.
            return self._handle_no_receipt(page, purchase, listed)
        if why:
            return self._refuse_page(purchase, why)

        self._record_state(purchase, State.RECEIPT_LOCATED)
        folder = self.paths.folder_for(purchase.purchase_type)
        filename = build_pdf_filename(purchase.purchase_date, purchase.summary, record=purchase)
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=purchase.order_number)
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        target_page = page
        try:
            if controls:
                kind, obj = site.trigger_print_receipt(page, controls[0])
                purchase.receipt_url = page.url
                if kind == "download":
                    receipt_pdf.save_download(obj, out_path)
                    return self._finish_pdf(page, purchase, out_path)
                if kind == "popup":
                    popup = obj
                    target_page = popup
                    purchase.receipt_url = popup.url
                elif kind in ("navigated", "print_called", "inline"):
                    target_page = page
                # Popup/page may itself have triggered window.print(); wait for
                # its content to settle before rendering.
                try:
                    target_page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                target_page.wait_for_timeout(1500)

            self._capture_document(target_page, purchase, out_path, content_kind)
            return self._finish_pdf(page, purchase, out_path,
                                    popup=popup, source_page=target_page)
        except Exception as e:
            log.warning("Primary PDF path failed: %s", type(e).__name__)
            if ubuntu.installed():
                said = "Open the receipt in your sign-in window and save it manually."
                print(said)
                self._record_state(purchase, State.FAILED, notes=said)
                self.stats["failed"] += 1
                return False
            # Fallback: local headless render of the receipt/details URL.
            try:
                url = (popup.url if popup else None) or purchase.receipt_url or page.url
                state = self._context.storage_state()
                receipt_pdf.render_url_headless(self._pw, state, url, out_path,
                                                is_safe_url=site.is_safe_url,
                                                is_asset_url=site.is_print_asset_url,
                                                hosts=site.PRINT_HOSTS)
                return self._finish_pdf(page, purchase, out_path, popup=popup)
            except Exception as e2:
                log.error("Headless fallback failed: %s", type(e2).__name__)
                self._record_state(purchase, State.FAILED,
                                   notes=f"PDF generation failed: {e2}")
                self.stats["failed"] += 1
                return False
        finally:
            if popup is not None:
                try:
                    close_tab(popup)
                except Exception:
                    pass
            receipt_pdf.restore_print(page)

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
        """Render the receipt/invoice currently presented by Target to PDF.

        Preference order:
          1. The HTML snapshot stashed at the moment print() was called,
             exactly the document the print dialog would have rendered
          2. Target's print iframe, if it still exists in the DOM
          3. In-store receipt modal, isolated
          4. Online receipts column, isolated with gift receipts hidden
          5. The page as-is
        """
        snapshot = receipt_pdf.get_print_snapshot(target_page)
        if snapshot:
            try:
                log.info("Capture path: print-call HTML snapshot (%d chars)",
                         len(snapshot))
                receipt_pdf.print_html_to_pdf(target_page, snapshot, out_path)
                return
            except Exception as e:
                log.warning("Print-snapshot capture failed (%s); falling back", type(e).__name__)
        frame = site.find_printing_frame(target_page, wait_ms=3000)
        if frame is not None:
            try:
                log.info("Capture path: live print iframe")
                receipt_pdf.print_frame_to_pdf(target_page, frame, out_path)
                return
            except Exception as e:
                log.warning("Print-iframe capture failed (%s); falling back "
                            "to page isolation", type(e).__name__)
        log.info("Capture path: page isolation (%s)",
                 content_kind or purchase.purchase_type)
        if content_kind == "store-receipt":
            receipt_pdf.isolate_for_print(
                target_page, site.FALLBACK["store_receipt_container"])
        elif purchase.purchase_type == ONLINE:
            purchase.receipt_count = site.count_store_receipts(target_page)
            receipt_pdf.isolate_online_receipts(target_page)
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

    def _left_for_next_run(self, page, purchase: Purchase, before: str) -> bool:
        """True when Target's check or its sign-in page is in front, and the
        purchase is then left to be asked for on the next run.

        A page covered by Target's bot check has no receipt control either,
        and No Receipt Available is final, so a purchase the check hid would
        never be asked for again. The check stops the run first, and the
        purchase is left as it was, to be asked for on the next run. A
        sign-in answered at a console leaves it for the next run too, since
        the page it was looked for on is gone (#48). The same goes for each
        invoice of an order, which is looked for on a page of its own."""
        if not (site.detect_security_challenge(page) or site.looks_signed_out(page)):
            return False
        self.check_session(page)
        self._record_state(purchase, State.FAILED,
                           notes="Target's check came up before %s, tried again next run"
                           % before)
        self.stats["failed"] += 1
        return True

    def _left_unread(self, purchase: Purchase, what: str) -> bool:
        """A control naming the receipt or an invoice was on the page and
        could not be read, so the purchase is left as it was, to be tried
        again on the next run. Always False, nothing was saved.

        Its words are all that keep a gift receipt or a return from being
        pressed, so it is never pressed, and nothing past it is either,
        since it may have been the one to press. And a page where it could
        not be read says nothing about whether the purchase has a receipt.
        Each read is given a second and a half, so a slow page is enough.
        The purchase used to be concluded anyway, marked No Receipt
        Available, or with include_invoices on its invoice filed in the
        receipt's place, and either is final, so the receipt was never
        asked for again."""
        self._record_state(purchase, State.FAILED,
                           notes="A control naming %s could not be read, tried again next run"
                           % what)
        self.stats["failed"] += 1
        print("  !! A control naming %s could not be read. It is tried again next run." % what)
        return False

    def _handle_no_receipt(self, page, purchase: Purchase, listed: str = "") -> bool:
        """No Print receipts control found. Optionally save the order's
        invoices, and record."""
        if self._left_for_next_run(page, purchase, "the receipt"):
            return False
        invoices = site.find_invoice_controls(page)
        if invoices.unread:
            return self._left_unread(purchase, "an invoice")
        if invoices and self.config.get("include_invoices"):
            return self._save_invoices(page, purchase, invoices, listed)
        # A page that showed neither a receipt nor an invoice may be one that
        # had not drawn yet, so the order is asked for again (#70). One that
        # shows only an invoice has no receipt to print.
        if not invoices:
            return not_shown.tried_again(self, purchase,
                                         "Neither a receipt nor an invoice showed")

        self._record_state(purchase, State.NO_RECEIPT_AVAILABLE,
                           notes="No printable receipt available")
        self._write_csv_rows(purchase, receipt_status="No printable receipt available",
                             processing_status=State.NEEDS_MANUAL_REVIEW.value,
                             notes_extra="No Print receipts control found"
                             "; invoice exists (use --include-invoices)")
        self.stats["no_receipt"] += 1
        self.stats["manual_review"] += 1
        print("  No printable receipt available - marked for manual review.")
        return False

    # -- invoices -----------------------------------------------------------

    def _save_invoices(self, page, purchase: Purchase, controls: list,
                       listed: str = "") -> bool:
        """Save every invoice the order has, each checked on its own.

        Target splits an order into invoices, one for each shipment and one
        for a delivery driver's tip, and lists them on a page of their own
        that shows one invoice at a time. Until this, only the first control
        was pressed, the order was marked done, and its other invoices were
        never asked for again. Real orders kept "Invoice 1 of 2" alone, and
        for one of them the first was the tip while the item bought was on
        the second.

        So each invoice is opened from the list in turn, printed, and read
        back for the "Invoice 2 of 2" Target prints on it, which names its
        file the way Amazon names a seller's second invoice. One that names
        this purchase goes to Invoices. One that does not, a tip naming no
        item, goes to Manual Review for a person to look at, and the order's
        record points at an invoice that names its items.

        The order is marked done only once every invoice it has is on file.
        Until then it is tried again on each run, and an invoice saved before
        is not saved a second time, even after its file is deleted, which is
        the promise every download here makes. One put aside whose copy is
        deleted is fetched again when the order is (_invoices_on_file)."""
        purchase.document_type = "Invoice"
        self._record_state(purchase, State.RECEIPT_LOCATED)
        walk = {"tokens": self._invoice_tokens(purchase),
                "saved": self._invoices_on_file(purchase),
                "held": [], "missed": [], "count": 0, "list_page": None,
                "listed": listed or purchase.order_number}
        try:
            if not self._walk_invoices(page, purchase, controls, walk):
                return False
            return self._file_invoices(purchase, walk)
        finally:
            for held in walk["held"]:
                _discard(held["staged"])
            if walk["list_page"] not in (None, page):
                try:
                    close_tab(walk["list_page"])
                except Exception:
                    pass

    def _walk_invoices(self, page, purchase: Purchase, controls: list, walk: dict) -> bool:
        """Press each of the order's invoices from its list, and take each.

        The first control either opens the list, "View detailed invoices"
        on the receipts page, or is one invoice's own, when the page it is
        on lists them. False when Target's check came up, and the purchase
        was left for the next run."""
        list_page, list_url = page, page.url
        try:
            landing = self._press_invoice(page, controls[0])
            if self._left_for_next_run(landing[2], purchase, "the order's invoices"):
                return False
            shown = landing[2]
            deeper = (site.Controls() if landing[0] == "download"
                      else site.find_invoice_controls(shown))
            if deeper.unread:
                # Whether this page lists the order's invoices or is one of
                # them turns on a control that could not be read, so nothing
                # on it is taken or pressed. A tab of its own is closed with
                # the walk.
                walk["list_page"] = shown
                walk["missed"].append("an invoice control could not be read")
                return True
            if deeper and site.find_printing_frame(shown, wait_ms=1000) is None:
                # What was pressed opened the order's list of invoices, and
                # each on it is pressed from it in turn.
                list_page, list_url, controls, landing = shown, shown.url, deeper, None
                walk["list_page"] = list_page
            purchase.receipt_url = list_url
            walk["count"] = count = len(controls)
            for k in range(count):
                if landing is None:
                    if k:
                        # Opened afresh for each, so what is pressed is on
                        # the list, and nothing a print changed is left.
                        self._delay(0.5)
                        if not site.open_invoice_list(list_page, list_url):
                            walk["missed"].append("the list of invoices would not open")
                            break
                        if self._left_for_next_run(list_page, purchase,
                                                   "invoice %d" % (k + 1)):
                            return False
                        controls = site.find_invoice_controls(list_page)
                        if controls.unread:
                            walk["missed"].append("an invoice control could not be read")
                            break
                        if len(controls) != count:
                            walk["missed"].append("the list of invoices changed")
                            break
                    landing = self._press_invoice(list_page, controls[k])
                    if self._left_for_next_run(landing[2], purchase, "invoice %d" % (k + 1)):
                        return False
                self._take_invoice(landing, purchase, k, walk)
                landing = None
        except Exception as e:
            log.warning("Stopped among the invoices: %s", type(e).__name__)
            walk["missed"].append("an invoice did not open (%s)" % type(e).__name__)
        return True

    def _press_invoice(self, page, control):
        """Press one invoice control and wait for what it opened. Returns
        the kind, what came with it, and the page showing the result, a new
        tab when one opened."""
        receipt_pdf.clear_print_snapshot(page)
        kind, obj = site.trigger_print_receipt(page, control)
        shown = obj if kind == "popup" else page
        if kind != "download":
            try:
                shown.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            shown.wait_for_timeout(site.INVOICE_SETTLE_MS)
        return kind, obj, shown

    def _take_invoice(self, landing, purchase: Purchase, k: int, walk: dict) -> None:
        """Print one invoice to a staging file, read which of the order's
        invoices it is, and file it. One that does not say which is held
        until the walk is over."""
        kind, obj, shown = landing
        staged = self.paths.invoices / (".%s-%d.pdf.delivering" % (purchase.order_number, k + 1))
        held = False
        try:
            if kind == "download":
                receipt_pdf.save_download(obj, staged)
            else:
                # The invoice's own page has to be this order's before it
                # is printed, as the order's page was. It is reached by
                # presses from that page, the list and then each invoice,
                # in this tab or one of its own, and nothing looked at it,
                # so another order's invoice was printed under this order's
                # name. An invoice page never prints the order's number,
                # so it stands on its address, /orders/<n>/invoices/<id>.
                # One that is not this order's is left unprinted, and the
                # order is asked for again on the next run (page_check).
                why = site.not_this_purchase(shown, walk["listed"])
                if why:
                    log.info("Invoice %d of %s was not printed, %s", k + 1, purchase.key, why)
                    walk["missed"].append("invoice %d was on a page that is not this order's" % (k + 1))
                    return
                self._capture_document(shown, purchase, staged)
            text = receipt_pdf.pdf_text(staged)
            part, number = site.invoice_identity(text)
            if part is None:
                walk["held"].append({"staged": staged, "k": k, "number": number, "text": text})
                held = True
                return
            if self._on_file(walk, part, number):
                return
            result = receipt_pdf.validate_pdf(staged, self.config["min_pdf_bytes"],
                                              walk["tokens"])
            if not result.ok and kind != "download":
                # Printed again once, as a receipt is, in case the page had
                # not finished drawing. To a file of its own, and taken only
                # when it is the same invoice and passes, since the page in
                # front may be the list rather than the invoice.
                log.warning("Invoice %d of %d did not pass (%s), printing it again",
                            part[0], part[1], result.reason)
                again = staged.with_name(staged.name + ".again")
                try:
                    receipt_pdf.print_page_to_pdf(shown, again)
                    again_text = receipt_pdf.pdf_text(again)
                    if site.invoice_identity(again_text) == (part, number):
                        again_result = receipt_pdf.validate_pdf(
                            again, self.config["min_pdf_bytes"], walk["tokens"])
                        if again_result.ok:
                            again.replace(staged)
                            text, result = again_text, again_result
                finally:
                    _discard(again)
            self._place_invoice(staged, purchase, part, part, number, result, text, walk)
        except Exception as e:
            log.warning("Invoice %d could not be saved: %s", k + 1, type(e).__name__)
            walk["missed"].append("invoice %d did not print (%s)" % (k + 1, type(e).__name__))
        finally:
            if not held:
                _discard(staged)
            if kind == "popup":
                try:
                    close_tab(obj)
                except Exception:
                    pass

    def _place_invoice(self, staged: Path, purchase: Purchase, part, name_part, number: str,
                       result, text: str, walk: dict) -> None:
        """Move a checked invoice into place and write it down. Invoices when
        it names this purchase, Manual Review when it does not, never thrown
        away. `part` is what the page said it was, `name_part` what its file
        is called by."""
        kept = result.ok
        folder = self.paths.invoices if kept else self.paths.manual_review
        name = build_pdf_filename(purchase.purchase_date, purchase.summary, "Invoice",
                                  part=name_part, record=purchase)
        out = unique_path(folder, name, self.config["max_path_length"],
                          distinguisher=purchase.order_number)
        try:
            if kept:
                staged.replace(out)
            else:
                out = receipt_pdf.move_to_review(
                    staged, out, self.config["max_path_length"], filename=name,
                    distinguisher=purchase.order_number)
        except OSError as e:
            log.warning("Could not put an invoice in place: %s", type(e).__name__)
            walk["missed"].append("an invoice could not be put in place")
            return
        if kept:
            self.stats["new_files"].append(str(out))
        else:
            self.stats["validation_failures"] += 1
            which = "Invoice %d of %d" % name_part if name_part else "An invoice"
            print("  !! %s did not pass its check (%s). Put aside in Manual Review."
                  % (which, result.reason))
        walk["saved"].append({
            "file": str(out), "part": "%d of %d" % part if part else "", "number": number,
            "kept": kept, "names": self._names_the_order(text, purchase),
            "size": result.size_bytes, "pages": result.page_count})
        # Written down at once, so a run stopped before the next invoice
        # does not save this one again.
        self._record_state(purchase, State.PDF_SAVED, extra={"invoices": walk["saved"]})

    def _file_invoices(self, purchase: Purchase, walk: dict) -> bool:
        """What the walk came to. The order is done when every invoice it
        has is on file, and tried again next run when one is not. True when
        it is done, and process_one then writes it down and counts it, as it
        does a receipt."""
        said = [e for e in walk["saved"] if e["part"]]
        total = max((int(e["part"].split(" of ")[1]) for e in said), default=0)
        held, walk["held"] = walk["held"], []
        placed_texts = set()
        for h in held:
            words = " ".join(h["text"].split())
            if total:
                # Target numbers each invoice, so a page that says no number
                # is not one of this order's, an error page perhaps.
                walk["missed"].append("invoice %d opened a page that is not an invoice"
                                      % (h["k"] + 1))
            elif not ((h["number"] and self._on_file(walk, None, h["number"]))
                      or words in placed_texts):
                # Nothing numbers them, so each is named for the order it
                # was pressed in, and the same page twice is kept once.
                placed_texts.add(words)
                result = receipt_pdf.validate_pdf(h["staged"], self.config["min_pdf_bytes"],
                                                  walk["tokens"])
                self._place_invoice(h["staged"], purchase, None, (h["k"] + 1, walk["count"]),
                                    h["number"], result, h["text"], walk)
            _discard(h["staged"])

        have = {e["part"] for e in walk["saved"] if e["part"]}
        lacking = [p for p in ("%d of %d" % (i, total) for i in range(1, total + 1))
                   if p not in have]
        if not walk["saved"] or (lacking if total else walk["missed"]):
            what = (", ".join("invoice " + p for p in lacking) or ", ".join(walk["missed"])
                    or "none was saved")
            self._record_state(purchase, State.FAILED,
                               notes="Not every invoice is saved yet (%s), tried again next run"
                               % what,
                               extra={"invoices": walk["saved"], "downloaded_ok": False})
            self.stats["failed"] += 1
            print("  !! Not every invoice of this order could be saved (%s). "
                  "It is tried again next run." % what)
            if walk["missed"]:
                self.write_failure("save every invoice of an order",
                                   "an invoice of the order did not open")
            return False

        kept = sorted((e for e in walk["saved"] if e["kept"]), key=_part_order)
        aside = [e for e in walk["saved"] if not e["kept"]]
        if not kept:
            purchase.pdf_path = aside[0]["file"]
            purchase.pdf_filename = Path(aside[0]["file"]).name
            self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                               notes="No invoice of the order passed its check",
                               extra={"invoices": walk["saved"]})
            self._write_csv_rows(purchase, receipt_status="Validation Failed",
                                 processing_status=State.NEEDS_MANUAL_REVIEW.value,
                                 notes_extra="Every invoice put aside in Manual Review")
            self.stats["manual_review"] += 1
            print("  !! No invoice of this order passed its check. Each is in Manual Review.")
            return False

        # The order's record points at an invoice that names its items, not
        # at a tip that happens to come first.
        doc = next((e for e in kept if e["names"]), kept[0])
        purchase.pdf_path = doc["file"]
        purchase.pdf_filename = Path(doc["file"]).name
        purchase.receipt_count = len(kept)
        notes = []
        others = [Path(e["file"]).name for e in kept if e is not doc]
        if others:
            notes.append("Also saved " + ", ".join(others))
        if aside:
            notes.append("Put aside in Manual Review "
                         + ", ".join(Path(e["file"]).name for e in aside))
        # Done for good, as a receipt is, so it is not downloaded again on
        # resume. The rows, the final state and the counts are process_one's,
        # written once on this answer. They were written here too, so every
        # invoice order went into both CSVs twice, first as Review Needed, and
        # was counted twice as an invoice and once for review whatever its
        # name, and review_names offered every one of them for renaming. The
        # last note is the one every invoice order's record has carried, kept
        # word for word so a new record reads like those already in an archive.
        self._record_state(purchase, State.PDF_VERIFIED, notes="; ".join(
            x for x in (". ".join(notes), "Invoice saved; no printable receipt exists") if x),
            extra={"pdf_size": doc.get("size", ""), "pdf_pages": doc.get("pages", ""),
                   "downloaded_ok": True, "receipt_count": purchase.receipt_count,
                   "invoices": walk["saved"]})
        if len(kept) == 1:
            print("  No printable receipt; invoice saved to Invoices folder.")
        else:
            print("  No printable receipt. The order's %d invoices are saved to the "
                  "Invoices folder." % len(kept))
        # Every invoice kept is new to the run that completes the order,
        # those an earlier run saved included. Each is filed now, and
        # new-this-run.txt is what the panel's Move after a run takes, so an
        # order finished over two runs moved its last invoice alone and left
        # the rest behind (a review of 2026-11-15). A Download again of an
        # order done before lists only what it fetched, as before.
        listed = set(self.stats["new_files"])
        if not self._done_before(purchase):
            for e in kept:
                if e["file"] not in listed:
                    listed.add(e["file"])
                    self.stats["new_files"].append(e["file"])
        return True

    def _invoice_tokens(self, purchase: Purchase) -> list:
        """What an invoice has to mention to be this order's. The core's
        check reads an order's first five items, and an order split into
        invoices can carry its sixth on another one."""
        tokens = receipt_pdf.expected_tokens_for(purchase)
        for item in purchase.items[5:]:
            name = (item.name or "").strip()
            if len(name) >= 6:
                tokens.append(name[:24])
        return tokens

    def _done_before(self, purchase: Purchase) -> bool:
        """Whether the order was done before this run, as process_one found
        it. Any write of the attempt after that can take the record and say
        it is not, a Download again whose purchase names the saved file
        (saved_copy._names_its_copy), so it is read once, as the attempt
        begins (_note_done_before)."""
        found = getattr(self, "_done_as_found", {})
        if purchase.key in found:
            return found[purchase.key]
        return (self.progress.get(purchase.key) or {}).get("downloaded_ok") is True

    def _note_done_before(self, purchase: Purchase) -> None:
        if not hasattr(self, "_done_as_found"):
            self._done_as_found = {}
        self._done_as_found[purchase.key] = (
            (self.progress.get(purchase.key) or {}).get("downloaded_ok") is True)

    def _invoices_on_file(self, purchase: Purchase) -> list:
        """The order's invoices already saved, so none is saved twice.

        One saved counts even after its file is deleted, the promise every
        download here makes, unless --redownload asks for missing files
        again. One put aside in Manual Review counts only while its copy is
        there and passes the check _already_done gives a copy put aside. An
        order whose every invoice was put aside is tried again once the copy
        its record names is deleted or fails that check, and the walk then
        counted that copy as on file all the same. It saved nothing and
        wrote the order down as needing review again, naming the same copy,
        so every run after walked the order's invoices on Target again and
        added an index row. Now the invoice is fetched again, as a receipt
        put aside is.

        An order saved before every invoice was walked has one, its
        row in the receipt index, known by what its file says."""
        rec = self.progress.get(purchase.key) or {}
        again = getattr(self.args, "redownload", False)
        listed = rec.get("invoices")
        if listed and isinstance(listed, list):
            entries = [e for e in map(_listed, listed) if e]
            lost = self._follow_renames(purchase, entries)
            # An entry still lost names no file that is this invoice, gone
            # or another order's that took its old name, so it is missing
            # wherever a missing file is fetched again, under --redownload
            # and for a copy put aside. Kept and not asked for again, it
            # still counts, the promise every download here makes.
            return [e for e in entries
                    if (not _among(e, lost)
                        and receipt_pdf.validate_pdf(Path(e["file"]),
                                                     self.config["min_pdf_bytes"]).ok
                        if not e.get("kept", True)
                        else not again or (shared_folder.file_there(e["file"])
                                           and not _among(e, lost)))]
        return self._indexed_invoices(purchase)

    def _indexed_invoices(self, purchase: Purchase, rows=None) -> list:
        """The order's invoices its rows in the receipt index name, each
        known by what its file says, and only files that are there. `rows`
        is the index as read already, or this order's rows of it."""
        entries, seen = [], set()
        for row in (self.index_csv.read_all() if rows is None else rows):
            path = (row.get("PDF Full Path") or "").strip()
            if (row.get("Order or Receipt Number") != purchase.order_number
                    or row.get("Purchase Type") != purchase.purchase_type
                    or row.get("Document Type") != "Invoice"
                    or not path or path in seen or not _there(path)):
                continue
            seen.add(path)
            text = receipt_pdf.pdf_text(Path(path))
            part, number = site.invoice_identity(text)
            if part or number:
                entries.append({
                    "file": path, "part": "%d of %d" % part if part else "", "number": number,
                    "kept": Path(path).parent.name != self.paths.manual_review.name,
                    "names": self._names_the_order(text, purchase),
                    "size": row.get("PDF File Size", ""), "pages": row.get("PDF Page Count", "")})
        return entries

    def _follow_renames(self, purchase: Purchase, entries: list, another=None,
                        rows=None, held=None) -> list:
        """Point an invoice's entry at the name its file has now.

        Review Names and Rename give the file an index row names a new name
        and correct the row, and the record's list of invoices kept the old
        name until the list followed its files, so --redownload took the
        invoice for missing and saved it a second time. The record's own
        pdf_path is no help, since the run has written the purchase over it
        before the walk starts. An entry whose file is gone is followed, and
        so is one whose old name a later order's file has taken since, which
        another order's rows or record name and which does not say it is
        this invoice (_lost). Each is followed only to a file of the order's
        index rows that says it is that invoice, by the rule the walk uses.
        Neither rename moves a file to another folder, so one put aside is
        followed only to a file in Manual Review, and one kept only to a
        file outside it. `another` is _another over the index and the
        records, read here only when an entry's file is there to be asked
        about, and `rows` the index as read already. A file another order
        claims (`held`, `another` when not given) is followed to only by a
        number both carry, as _lost asks of a file an entry names, since one
        of the order's own rows may still name a name its file left, deleted
        once it was imported elsewhere, that a later order's file took
        since. The entries still lost, which name no file that is their
        invoice."""
        if another is None:
            built = []

            def another(raw, number):
                if not built:
                    built.append(self._another(
                        self.index_csv.read_all(), getattr(self.progress, "data", None) or {}))
                return built[0](raw, number)
        gone = [e for e in entries if self._lost(e, purchase, another)]
        if not gone:
            return []
        held = held or another
        named = {e["file"] for e in entries}
        for found in self._indexed_invoices(purchase, rows):
            if found["file"] in named:
                continue
            part = tuple(int(n) for n in found["part"].split(" of ")) if found["part"] else None
            taken = held(found["file"], purchase.order_number)
            for e in gone:
                if (found["kept"] == e.get("kept", True)
                        and self._on_file({"saved": [e]}, part, found["number"])
                        and not (taken and not (found["number"]
                                                and found["number"] == e.get("number")))):
                    e["file"] = found["file"]
                    gone.remove(e)
                    break
        return gone

    def _lost(self, entry: dict, purchase: Purchase, another) -> bool:
        """Whether an entry of the order's list no longer names its invoice.
        Its file is gone, or another order claims that file (_another) and
        the file does not carry this invoice's number. Where neither carries
        a number, neither order keeps the file, as whose it is cannot be
        told, and a mend that follows the stale order's entry to its own file
        first gives the file back to the other. A file
        that cannot be asked about, in a folder the person may not read for
        instance, is left as it is, and so is its entry."""
        path = Path(entry["file"])
        try:
            if not path.exists():
                return True
        except OSError:
            return False
        if not another(entry["file"], purchase.order_number):
            return False
        # Only a number both carry. Two orders' invoices of one place, "1 of
        # 1", read alike where either lacks a number, so a stale entry was
        # taken to name its own invoice in the later order's file and was
        # never mended. One whose number did not read is followed to the
        # order's own file instead, and stays as it is where there is none.
        _, number = site.invoice_identity(receipt_pdf.pdf_text(path))
        return not (number and str(entry.get("number") or "") == number)

    def _another(self, rows, data):
        """renaming.named_by_another over the index and the records, where
        another order's list entry claims its file only by a number the file
        carries, or where the entry carries none and whose the file is cannot
        be told. Target writes one index row per order, naming the invoice in
        pdf_path, so a tip or a second shipment is named only in the order's
        list, and a later order's such invoice under a freed name is a claim
        on it. An entry an earlier rename left naming an old file carries the
        number of its own invoice, not of the file there now, so it is none.
        One with no number claims a file that says its place, or says none."""
        read = {}

        def claims(entry, raw):
            if raw not in read:
                read[raw] = site.invoice_identity(receipt_pdf.pdf_text(Path(raw)))
            part, number = read[raw]
            mine = str(entry.get("number") or "").strip()
            if mine:
                return number == mine
            # No number, so its place, where the file says one.
            return part is None or str(entry.get("part") or "") == "%d of %d" % part
        return renaming.named_by_another(rows, data, claims=claims)

    def _mend_invoice_lists(self, save: bool, before: Optional[dict] = None) -> int:
        """Point each order's list of invoices at its files as they are now,
        before Review Names or Rename reads it, and write it down when
        `save`. How many entries moved. Each mended record is kept in
        `before` as it was, by its key, as it is mended, for a preview to put
        back however the mend or the rename after it ends.

        An earlier Review Names or Rename left the list naming the old file
        of each invoice it renamed. Review Names and Rename read the list as
        naming the order's files, so a later order's file given such a freed
        name was taken for this order's as well. Each entry is followed as
        the walk follows one (_follow_renames), so an entry whose file was
        deleted once it was imported elsewhere is left as it is. A preview
        mends the list only in memory, so it says what Rename will do. The
        index is read once, so an archive whose files were deleted after
        import, whose entries all stay lost, is not read again per order.

        Twice. First by the claims of other orders' rows and pdf_path, which
        follow every rename, so a stale list is mended before it is asked to
        claim anything, and the order whose file it named keeps it. Then
        with other orders' lists as well (_another), where a later order's
        invoice named only in its list claims its file."""
        data = getattr(self.progress, "data", None) or {}
        rows = self.index_csv.read_all()
        orders = {}
        for row in rows:
            orders.setdefault((row.get("Purchase Type"), row.get("Order or Receipt Number")),
                              []).append(row)
        moved_entries = set()
        before = {} if before is None else before
        for lists in (False, True):
            # Where an entry may be followed to is asked of every claim, the
            # lists' too, in both passes.
            held = self._another(rows, data)
            another = held if lists else renaming.named_by_another(rows, data, lists=False)
            for key, rec in list(data.items()):
                invoices = rec.get("invoices") if isinstance(rec, dict) else None
                if not isinstance(invoices, list):
                    continue
                listed = [e for e in invoices
                          if isinstance(e, dict) and isinstance(e.get("file"), str)
                          and e["file"].strip()]
                if not listed:
                    continue
                was = [e["file"] for e in listed]
                kept_as = dict(rec, invoices=[dict(e) if isinstance(e, dict) else e
                                              for e in invoices])
                purchase = Purchase(
                    purchase_type=str(rec.get("purchase_type") or str(key).partition(":")[0]),
                    order_number=str(rec.get("order_number") or str(key).partition(":")[2]))
                # In place, so the second pass reads the list as mended.
                self._follow_renames(purchase, listed, another,
                                     orders.get((purchase.purchase_type, purchase.order_number),
                                                []), held)
                moved = [e for e, old in zip(listed, was) if e["file"] != old]
                if moved:
                    before.setdefault(key, kept_as)
                    self.progress.update(key, {"invoices": invoices}, save=False)
                    moved_entries.update(id(e) for e in moved)
        if moved_entries and save:
            self.progress.save()
        return len(moved_entries)

    def _on_file(self, walk: dict, part, number: str) -> bool:
        """Whether this invoice is one of the order's already saved. By its
        number where both carry one, else by which of the order's it is."""
        for e in walk["saved"]:
            if number and e.get("number"):
                if e["number"] == number:
                    return True
            elif part and e.get("part") == "%d of %d" % part:
                return True
        return False

    @staticmethod
    def _names_the_order(text: str, purchase: Purchase) -> bool:
        """Whether a saved invoice names this order's items or its number,
        read the way the core's check reads one."""
        flat = " ".join((text or "").lower().split())
        tight = flat.replace(" ", "")
        facts = [purchase.order_number] + [(i.name or "").strip()[:24] for i in purchase.items]
        for fact in facts:
            fact = " ".join((fact or "").lower().split())
            if len(fact) >= 6 and (fact in flat or fact.replace(" ", "") in tight):
                return True
        return False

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
        if saved_copy.holds(self, purchase.key, rec, also=("invoices",)):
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

    def cmd_pilot(self, online: bool = True, instore: bool = True):
        self.stats["mode"] = "pilot"
        types = ([ONLINE] if online else []) + ([IN_STORE] if instore else [])
        print("PILOT MODE - limited supervised test run.")
        self.cmd_discover(types=types, quiet=False, finish=False)
        selected: List[Purchase] = []
        if online:
            selected += self._select_purchases(ONLINE, limit=self.config["pilot_online"])
        if instore:
            selected += self._select_purchases(IN_STORE, limit=self.config["pilot_instore"])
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
        print("e.g.:  python target_receipts.py --all")

    def cmd_run(self, types: List[str], mode_name: str):
        if mode_name == "all" and not self.args.yes:
            print("This will download your FULL available Target purchase history")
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
        # A run stopped by Target's check during Discover listed only part of
        # the history. Resume read that part and finished clean, and the rest
        # was never looked at (review of 0.41.0), so the list is read again
        # first. On an install that has never listed anything, Resume says so
        # and stops (paperpull_core.listing). A list read again only in part
        # still goes on with what it found, and the run stops at its end.
        if listing.read_again_first(self):
            self.cmd_discover(quiet=True, finish=False)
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
        apply = bool(getattr(self.args, "apply", False))
        before = {}
        try:
            mended = self._mend_invoice_lists(save=apply, before=before)
            if mended and apply:
                print("%d invoice(s) in the order records named a file an earlier rename "
                      "moved, and now name it as it is." % mended)
            elif mended:
                print("%d invoice(s) in the order records name a file an earlier rename "
                      "moved, and Rename with --apply writes down where each is now."
                      % mended)
            renaming.run_for(self, apply_changes=apply)
        finally:
            if not apply:
                # main() saves progress.json after every command, a preview
                # included, so each record a preview mended is put back.
                self.progress.data.update(before)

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
        mended = self._mend_invoice_lists(save=True)
        if mended:
            print("%d invoice(s) in the order records named a file an earlier rename "
                  "moved, and now name it as it is." % mended)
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
        # `extra` is a stop's facts, as not_shown hands them on.
        extra = dict(extra or {}, **({"postmortem": postmortem} if postmortem else {})) or None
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
            provider='Target', text=text, extra=extra)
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
            provider='Target')

    def cmd_diagnose(self):
        """Inspect one purchase per type and record local diagnostics."""
        self.stats["mode"] = "diagnose"
        words = words_for('Target', site)
        page = self.page()
        if not self.discovery.data:
            # A survey, which goes on with whatever the list read.
            self.cmd_discover(quiet=True, finish=False)
        self._catch_prints()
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
                opened = site.open_receipt_section(page)
                info["receipt_section_found"] = ("a control could not be read"
                                                 if opened is None else opened)
                controls = site.find_print_receipt_controls(page)
                invoices = site.find_invoice_controls(page)
                info["print_receipt_controls"] = len(controls)
                info["invoice_controls"] = len(invoices)
                info["a_control_could_not_be_read"] = bool(controls.unread or invoices.unread)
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
        self._catch_prints()
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Target',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates_processed"] if d)
        new_files = s.get("new_files", [])
        lines = [
            "Target Receipts - run summary",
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
    ap = argparse.ArgumentParser(description="Local supervised Target receipt downloader")
    modes = [
        ("login", "open browser for manual Target sign-in"),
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
    ap.add_argument("--open-browser", action="store_true",
                    help="open a sign-in window that outlives this command")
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
                                     "config.jane.json (separate account)")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    for d in (args.start_date, args.end_date):
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            print(f"Bad date '{d}': use YYYY-MM-DD")
            return 2

    app = App(args)
    try:
        if args.login:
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
        elif getattr(args, "open_browser", False):
            app.cmd_open_browser()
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

