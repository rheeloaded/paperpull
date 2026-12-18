"""Scalable Capital document downloader (local, supervised, #170).

Usage:
    python scalable_docs.py --open-browser  open a sign-in window of its own
    python scalable_docs.py --login         check the mailbox answers
    python scalable_docs.py --discover      list the mailbox's read documents
    python scalable_docs.py --pilot         download the 5 newest, then stop
    python scalable_docs.py --all           download everything in scope
    python scalable_docs.py --resume        continue an interrupted run
    python scalable_docs.py --verify        re-validate every saved PDF
    python scalable_docs.py --diagnose      survey the open page (no downloads)
    python scalable_docs.py --record        record your own path to a document

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type "Tax Document"

The documents of Scalable Capital's mailbox, built from a tester's recording.
Sign in and leave the window open. A run opens the mailbox itself.

READ-ONLY. This presses nothing on the broker's pages. It loads the
mailbox, by the address of the site's own mailbox link, to hear the page's
own list, and asks for a document's file from
inside the signed-in page. A document the mailbox shows as unread is never
opened or fetched, since opening one marks it read, and is left waiting
for you to open it in Scalable first. It never buys or sells, pays,
transfers or withdraws money, or changes any account setting. Everything
stays on this machine. Nothing is sent to any external service.

With read_trade_confirmations set to true in config.json, a run started with
the tab on a portfolio's Transaktionen page reads that portfolio's trade
confirmations instead (_list_transactions). It is off by default.

See the STATUS block in scalable_site.py for what is known.
"""
from __future__ import annotations

from paperpull_core import failure
from paperpull_core import listing
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core import tabs
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (ListNotRead, NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          after_sign_in, lists_what_it_saved,
                                          not_signed_in, report_run_result)

import argparse
import logging
import random
import re
import sys
import textwrap
import time
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from paperpull_core import delivery, doc_types, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import scalable_site as site
from paperpull_core.models import State
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, FALLBACK_SUMMARY, JsonStore, Paths,
                     SECURITIES,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("scalable_docs")

# What each transaction's answer held, by its id, so that a later run asks
# only about the ones that may have changed, and which lists a run has begun
# and not read to their end. Made only with read_trade_confirmations on. Ids,
# days and labels of the person's own, so it stays in the output folder.
TRANSACTIONS_FILE = "scalable-transactions.json"
# Whether one portfolio's list was read to its end, by the portfolio's ref,
# kept as last-listing.json keeps it for the mailbox.
PORTFOLIO_NOTE = "last-listing.json.%s"
# How old a transaction must be before its documents are taken as all there
# are. A younger one is asked about on every run, since its confirmation may
# come later. The figure is this app's own.
SETTLED_DAYS = 30
# The pause between two questions about transactions, as a part of the pause
# between two documents.
QUESTION_PAUSE = 0.3

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Scalable Capital document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", occurrence=0, account_ref="",
                 source="", transaction_id="", **kw):
        self.title = title
        self.account = account
        # The whole account id as a hash (scalable_site.account_ref), which
        # tells apart two accounts whose labels are alike. "" on a record
        # kept before it was, until a Discover lists the document again.
        self.account_ref = account_ref
        # scalable_site.TRADES and the transaction's id for a document of a
        # portfolio's transaction, and "" for one of the mailbox.
        self.source = source
        self.transaction_id = transaction_id
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id
        self.occurrence = occurrence    # nth document with this title, date and account
        # Sticky "was successfully downloaded at least once" marker. Once set,
        # the document is never re-downloaded even if you delete the PDF (e.g.
        # after importing it into paperless-ngx).
        self.downloaded_ok = kw.get("downloaded_ok", False)
        self.href = href
        self.row_index = row_index
        self.confidence = confidence
        self.state = kw.get("state", State.DISCOVERED.value)
        self.pdf_filename = kw.get("pdf_filename", "")
        self.pdf_path = kw.get("pdf_path", "")
        self.pdf_size = kw.get("pdf_size", "")
        self.pdf_pages = kw.get("pdf_pages", "")
        self.notes = kw.get("notes", "")
        self.discovered_at = kw.get("discovered_at", now_iso())

    @property
    def key(self) -> str:
        """The mailbox's own id for the document, which the recording shows
        on every row (#170). Two documents of one day, kind and account are
        two ids, and a document keeps its id from run to run, so nothing
        saved is taken again. Kept in this install's own records only, and
        never printed, logged or written to a file that leaves. A record
        written without an id falls back to its category, date, title and
        account."""
        if self.document_id:
            return f"id:{self.document_id}"
        return (f"{self.category}:{self.date}:{sanitize_component(self.title)[:60]}:"
                f"{sanitize_component(self.account or '')}")

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


class App:
    _journal = None
    _requests = None

    def __init__(self, args):
        self.args = args
        # --config lets one copy of the code serve several people/accounts:
        # each config points at its own output_dir, profile_dir and port, so
        # progress.json, the index CSV, the PDFs and the browser session are
        # all kept separate. Nothing is ever re-downloaded across accounts.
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
        self.index_csv = CsvFile(self.paths.document_index_csv,
                                 DOCUMENT_INDEX_COLUMNS, self.paths.backups, once=True)
        self.rules = doc_types.load_rules()
        # Trade confirmations are read only when the person asked for them,
        # and anything but true counts as not asked.
        self.reads_trades = self.config.get("read_trade_confirmations") is True
        self.transactions = None
        if self.reads_trades:
            self.transactions = JsonStore(self.paths.root / TRANSACTIONS_FILE, self.paths.backups)
            self.transactions.load()

        self._pw = None
        self._browser = None
        self._context = None
        self._work_page = None
        self._cdp_mode = False
        # Files refused one after another, each refusal a reload of the
        # person's mailbox tab (REFUSED_IN_A_ROW).
        self._refused_in_a_row = 0
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "discovered": 0, "statements": 0, "tax_documents": 0,
            "other": 0, "skipped_completed": 0, "skipped_out_of_scope": 0,
            "manual_review": 0, "failed": 0, "duplicate_filenames": 0,
            "validation_failures": 0, "dates": [], "new_files": [],
        }

    # -- infrastructure ----------------------------------------------------

    def _setup_logging(self):
        logfile = self.paths.logs / f"run-{datetime.now():%Y%m%d-%H%M%S}.log"
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
            handlers=[logging.FileHandler(logfile, encoding="utf-8"),
                      logging.StreamHandler(sys.stdout)])
        logging.getLogger("pypdf").setLevel(logging.ERROR)

    def _delay(self, factor: float = 1.0):
        time.sleep(random.uniform(
            float(self.config["delay_min_seconds"]) * factor,
            float(self.config["delay_max_seconds"]) * factor))

    def browser(self):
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
        ctx = self.browser()
        if self._work_page is not None and not self._work_page.is_closed():
            return self._work_page
        if self._cdp_mode:
            # Reuse the person's own tab on Scalable Capital's site, the page
            # they left open for this, a tab on the mailbox before any other.
            # With none open, a tab of this run's own is opened, never a tab
            # of another site (tabs.new_tab). Matched on the parsed host,
            # never a substring, since "provider.com" in an address also
            # matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            mine = [p for p in live if site.is_safe_url(p.url or "")]
            mine = ([p for p in mine if site.on_mailbox(p)
                     or self.reads_trades and site.on_transactions(p)] or mine)
            if self.reads_trades:
                self._stop_if_two_lists_are_open(ctx, mine)
            self._work_page = tabs.pick(ctx, mine,
                                        site.looks_signed_out, self.config.get("cdp_url"))
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self.requests
        return self._work_page

    def _stop_if_two_lists_are_open(self, ctx, mine) -> None:
        """The tab used last says which list is meant. When the browser does
        not say which that is, tabs.pick goes by the order it is given them
        in, so it is asked in both orders, and two answers of different lists
        stop the run rather than guess."""
        if len({site.listed_portfolio(p)[1] for p in mine}) < 2:
            return
        one, other = (tabs.pick(ctx, given, site.looks_signed_out, self.config.get("cdp_url"))
                      for given in (mine, mine[::-1]))
        if site.listed_portfolio(one)[1] != site.listed_portfolio(other)[1]:
            tabs.stop(self, [
                "More than one list is open, the mailbox or a portfolio's Transaktionen",
                "page, each in a tab of its own, and the browser does not say which you",
                "used last. Leave only the one you want open, then run this again."])

    def close(self):
        try:
            if self._cdp_mode:
                pass  # never close the user's own signed-in tab
            elif self._context:
                self._context.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._pw = self._browser = self._context = self._work_page = None

    # -- session safety ----------------------------------------------------

    def check_session(self, page) -> None:
        # Both of these used to wait at a prompt. Under the panel there is
        # nobody to answer, and waiting there took the run down with an
        # end-of-file rather than saying what had happened, so when there
        # is no console the run stops on its own terms and says what to do
        # about it. Progress is already saved either way (#48).
        challenge = site.detect_security_challenge(page)
        if challenge:
            self.progress.save(backup=True)
            print(f"\n!! {challenge}")
            print("Stopped. Please resolve it yourself in the browser window.")
            print("I will NOT attempt to bypass any security check.")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page looks normal (or Ctrl+C to quit)... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
        if site.looks_signed_out(page):
            self.progress.save(backup=True)
            print("\n!! Scalable Capital appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)

    def stop_with(self, step: str, e: Exception) -> None:
        """Say why the mailbox could not be read, write the failure file when
        the page did something this app does not know, and stop the run as
        one that stopped, never as a clean run that found nothing."""
        self.progress.save(backup=True)
        if self._list_ref:
            lines = self._trades_stop_lines(step, e)
        elif isinstance(e, site.NotThere):
            # The reason is one of scalable_site's own fixed phrases.
            lines = ["The Scalable Capital tab is not on your mailbox, because %s, so "
                     "nothing more was asked of it. PaperPull opens the mailbox only when "
                     "a run starts, never while a run is using the tab. In that window, "
                     "open the mailbox (Postfach) or any signed-in Scalable page, and run "
                     "this again." % e]
        elif isinstance(e, site.SessionExpired):
            self.stats["session_expired"] = 1
            lines = ["Scalable Capital answered with a sign-in instead of your "
                     "mailbox, so the session has ended. Sign in again in the open "
                     "window, open the mailbox, and run this again."]
        else:
            # The page did something the recording did not show. Nothing
            # was guessed at, and the failure file says what, in counts.
            self.write_failure(step, getattr(e, "reason", "") or str(e),
                               extra={"mailbox": site.last_counts()})
            lines = ["The mailbox did not answer the way this app knows, because %s. "
                     "Nothing was guessed at and nothing was saved for it. The failure "
                     "file above says what the page did, as counts. Attach it to issue "
                     "#170." % e]
        print()
        for text in lines:
            for line in textwrap.wrap(text, width=72):
                print(line)
        raise SystemExit(0)

    def _trades_stop_lines(self, step: str, e: Exception) -> List[str]:
        """stop_with's words for a portfolio's transactions."""
        if isinstance(e, site.NotThere):
            return ["The Scalable Capital tab is not on the portfolio's Transaktionen page, "
                    "because %s, so nothing more was asked of it. Open that page again in the "
                    "same window and leave it there, then run this again." % e]
        if isinstance(e, site.SessionExpired):
            self.stats["session_expired"] = 1
            return ["Scalable Capital answered with a sign-in or a refusal instead of your "
                    "transactions, so the session has most likely ended. Sign in again in the "
                    "open window, open the portfolio's Transaktionen page, and run this again."]
        # A run that was asked to slow down says so in its one file, even when
        # an earlier file's failure had written it already.
        self.write_failure(step, getattr(e, "reason", "") or "the transactions did not answer",
                           extra=site.trade_counts(),
                           replace=isinstance(e, (site.TooMany, site.FilesTooMany)))
        if isinstance(e, (site.TooMany, site.FilesTooMany)):
            return ["%s, so the run stopped at once. What was read and saved is kept. Wait a "
                    "while, then run this again, and it goes on from there." % e]
        return ["The transactions could not be read to their end, because %s. What was read "
                "is kept, and the next run goes on from there. The failure file above says what "
                "the page did, as counts. Attach it to issue #170." % e]

    def list_changed(self, e: Exception) -> None:
        """Stop the run because the mailbox, heard again for a document, did
        not answer the way this app knows (ListStopped). Nothing is recorded
        against the document. A Resume reads no list of its own, so it would
        hear the same mailbox for its first document and stop again (#124),
        and the run leaves as one whose list did not end whole, which only a
        run that lists carries on from (listing.read_again_stopped)."""
        if self._list_ref:
            print()
            for line in textwrap.wrap(" ".join(
                    self._trades_stop_lines("read the transactions again", e)), width=72):
                print(line)
            listing.read_again_stopped(self)
        self.write_failure("read the mailbox again",
                           getattr(e, "reason", "") or "the mailbox did not answer",
                           extra={"mailbox": site.last_counts()})
        text = ("Scalable Capital's mailbox did not answer the way this app knows when "
                "it was heard again for a document, because %s. Nothing was guessed at "
                "and nothing was saved for it. The failure file above says what the page "
                "did, as counts. Attach it to issue #170." % e)
        print()
        for i, line in enumerate(textwrap.wrap(text, width=69)):
            print(("!! " if i == 0 else "   ") + line)
        listing.read_again_stopped(self)

    def say_waiting(self) -> None:
        """Say what the mailbox holds that this run did not take, by count."""
        c = site.last_counts()
        unread, unsaid, other = c.get("unread", 0), c.get("unsaid", 0), c.get("other_portfolio", 0)
        self.stats["unread_waiting"] = unread
        if unread:
            print()
            for line in textwrap.wrap(
                    "%d document(s) are unread in your Scalable Capital mailbox, so they "
                    "wait for you. Opening one there marks it read, and PaperPull never "
                    "changes anything in your account, so it never opens or fetches an "
                    "unread document. Open them in the mailbox yourself, and the next "
                    "run saves them." % unread, width=72):
                print(line)
        if unsaid:
            print("%d document(s) were not taken, since the mailbox does not say whether "
                  "they are read." % unsaid)
        if other:
            print("%d document(s) name a portfolio the mailbox's account does not list, "
                  "so they were not taken." % other)

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in, and the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9309")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            # A bank's or a broker's sign-in is the likeliest place to
            # turn a bare Chromium away, so the person's own Edge or Chrome
            # is tried first, in a profile of its own.
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print("Sign in, keep the window OPEN (a run opens the mailbox itself), then")
        print(f"{after_sign_in()}.")

    def cmd_login(self):
        """Says a session is signed in only when the mailbox answered with
        its account. Otherwise names a check, a sign-in page, a tab off the
        site or off the mailbox, and claims nothing."""
        print("Checking the connection to your Scalable Capital browser...\n")
        page = self.page()
        if not site.is_safe_url(page.url or "") and tabs.is_own(page):
            # No tab of the person's was on the site, so the one this run
            # opened is sent to the sign-in page.
            site.open_sign_in(page)
        challenge = site.detect_security_challenge(page)
        listed, why = self._login_look(page, challenge)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run Login.")
        elif listed:
            print("Success: the mailbox answered, with %d document(s), %d of them read."
                  % (listed.counts["documents"], listed.counts["read"]))
            print(f"Keep that window OPEN on the mailbox, then {after_sign_in()}.")
        elif not site.is_safe_url(page.url or ""):
            print("Connected, but no tab is on scalable.capital. Open it in that")
            print("window and sign in yourself, then run Login again.")
        elif site.looks_signed_out(page):
            print("Connected, and the tab shows a sign-in page. Sign in there")
            print("yourself, answer any code it sends, and keep the window OPEN.")
        elif self.reads_trades and site.on_transactions(page):
            print("Connected, and the tab is on a portfolio's Transaktionen page. A run")
            print("reads that portfolio's trade confirmations from there, and Login only")
            print("looks, so this cannot say whether you are signed in.")
        elif why is not None:
            print("Connected, but the mailbox did not answer, so this cannot say")
            print("whether you are signed in (%s)." % why)
            print("Look at the window, answer anything it asks, and run Login again.")
        else:
            print("Connected, but the tab is not on your mailbox, so this cannot say")
            print("whether you are signed in. A run opens the mailbox itself from a")
            print("signed-in Scalable Capital page, and Login only looks. Open the")
            print("mailbox (Postfach) in that window to check here, or start a run.")
        self.close()

    def _login_look(self, page, challenge):
        """Login's one look at the mailbox, as (the mailbox the page's own
        list call answered with, or None, and why it did not answer, or
        None). The mailbox is not asked for at all on a check, off the
        mailbox or on a sign-in page."""
        if challenge or not site.on_mailbox(page) or site.looks_signed_out(page):
            return None, None
        try:
            return site.hear(page), None
        except (site.NotThere, site.SessionExpired, site.ListStopped) as e:
            return None, e

    def _in_scope(self, doc: Document) -> bool:
        a = self.args
        if not doc_types.wanted(doc.category, self.config):
            return False
        if a.type and doc.category.lower() != a.type.lower():
            return False
        if a.year and not (doc.date or "").startswith(str(a.year)):
            return False
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not doc.date or doc.date < floor):
            return False
        if a.end_date and (not doc.date or doc.date > a.end_date):
            return False
        return True

    def _record_document(self, d: dict) -> int:
        """Record one listed read document {document_id, title, date,
        account, account_ref}. Returns 1 if new. A record already kept has
        its account brought up to date, its state left as it is, since the
        mailbox that lists the id is the account the document is of."""
        ident = (d.get("document_id") or "").strip()
        if not ident:
            return 0
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip() or "Document"
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        source = d.get("source") or ""
        if source == site.TRADES and category != doc_types.TAX:
            # A transaction's document is a securities document, whatever
            # the mailbox's rules call one of its name, and keeps their words
            # for its file name where they know any.
            if category == doc_types.OTHER:
                summary = FALLBACK_SUMMARY[SECURITIES]
            category = SECURITIES
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        date = (d.get("date") or "").strip()
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        doc = Document(title=title, category=category, summary=summary, date=date,
                       confidence=confidence, document_id=ident,
                       account=re.sub(r"\s+", " ", (d.get("account") or "")).strip(),
                       account_ref=(d.get("account_ref") or "").strip(),
                       source=source, transaction_id=d.get("transaction_id") or "")
        kept = self.discovery.get(doc.key)
        if kept is not None:
            if isinstance(kept, dict) and doc.account_ref and (
                    kept.get("account_ref") != doc.account_ref
                    or kept.get("account") != doc.account):
                self.discovery.update(doc.key, dict(kept, account=doc.account,
                                                    account_ref=doc.account_ref), save=False)
            return 0
        rec = doc.to_dict()
        rec["state"] = State.DISCOVERED.value
        self.discovery.update(doc.key, rec, save=False)
        return 1

    def cmd_discover(self, quiet: bool = False, newest: Optional[int] = None) -> int:
        # Lists what this run may take, the mailbox, or with
        # read_trade_confirmations on and the tab on one, a portfolio's
        # transactions. `newest` is how many documents a Pilot wants, which
        # only the transactions, asked about one at a time, stop at.
        #
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        if self._on_its_list():
            listing.started(self)
        page = self.page()
        n_new = 0
        trades = bool(self._list_ref)
        if trades:
            n_new += self._list_transactions(page, newest)
        else:
            if not site.on_mailbox(page):
                self.check_session(page)
            # The mailbox tab is reloaded to hear the page's own list, and only
            # documents its rows say are read are recorded. Nothing is pressed.
            # A mailbox that does not answer as the recording showed stops the
            # run (scalable_site.ListStopped) and is never noted whole.
            try:
                # The start of a run is the one place the mailbox is reached
                # from another page of the site (scalable_site.hear).
                raw = site.collect_documents(page, keep=scope.period_filter(self.args, self.config),
                                             config=self.config, reach=True)
            except (site.NotThere, site.SessionExpired, site.ListStopped) as e:
                self.stop_with("read the mailbox", e)
            for d in raw:
                n_new += self._record_document(d)
            self._listed_account = site.listed_account()
            self._listed_account_ref = site.listed_account_ref()
        self.discovery.save()
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        if not self._cut_short:
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)
        if trades:
            self._say_transactions(n_new, quiet)
            return n_new
        if not quiet:
            counts = site.last_counts()
            print(f"\nDiscovery complete. The mailbox lists {counts.get('documents', 0)} "
                  f"document(s), {counts.get('read', 0)} of them read.")
            print(f"  Documents known: {len(self.discovery.data)}   new this run: {n_new}")
            dates = sorted(v.get("date", "") for v in self.discovery.data.values()
                           if isinstance(v, dict) and v.get("date"))
            if dates:
                print(f"  Date range: {dates[0]} .. {dates[-1]}")
            if self.stats["skipped_out_of_scope"] or counts.get("out_of_scope"):
                print("  Skipped as out of scope: %d"
                      % (self.stats["skipped_out_of_scope"] + counts.get("out_of_scope", 0)))
        self.say_waiting()
        if self.reads_trades and not quiet:
            print("This run reads the mailbox. For trade confirmations, open a portfolio's "
                  "Transaktionen\npage in the same window and run this again.")
        return n_new

    # -- a portfolio's transactions (#170) -----------------------------------

    def _on_its_list(self) -> bool:
        """Find out which list the open tab shows, before anything is noted,
        so that a run touches that list's note and documents and no other's.
        The mailbox's is last-listing.json, and each portfolio has one of its
        own beside it. A tab that shows neither stops the run with every note
        as it was. With read_trade_confirmations off the mailbox is the only
        list, and the tab is not looked at here."""
        if self.reads_trades:
            page = self.page()
            self.check_session(page)
            if not site.is_safe_url(page.url or ""):
                self.stop_with("find the open list",
                               site.NotThere("no page of Scalable Capital is open in it"))
            self._list_ref = site.listed_portfolio(page)[1]
            if self._list_ref:
                self.paths.last_listing = self.paths.root / (PORTFOLIO_NOTE % self._list_ref)
                # The mailbox is not opened, so this is no check of the account.
                self.stats["part"] = 1
        return True

    def _new_days(self, rows: List[dict], ref: str) -> None:
        """Give each listed document not saved yet the day its transaction
        has now, before the dates asked for are weighed, so that neither they
        nor its file name go by an old one. A saved one keeps its record and
        its file as they are."""
        days = {r["id"]: r["date"] for r in rows}
        for key, kept in list(self.discovery.data.items()):
            if (not isinstance(kept, dict) or kept.get("source") != site.TRADES
                    or kept.get("account_ref") != ref):
                continue
            day = days.get(kept.get("transaction_id"))
            if day and day != kept.get("date") and not self._saved_before(
                    Document.from_dict(kept)):
                self.discovery.update(key, {"date": day}, save=False)

    def _day_in_scope(self, day: str) -> bool:
        """_in_scope's year and dates, for a transaction not yet asked about."""
        a = self.args
        floor = a.start_date or self.config.get("default_start_date")
        return not ((a.year and not day.startswith(str(a.year))) or (floor and day < floor)
                    or (a.end_date and day > a.end_date))

    def _kept_answer(self, row: dict, ref: str) -> Optional[list]:
        """The documents an earlier run's answer named for this transaction,
        when the row reads as it did then and it was settled, or None."""
        kept = self.transactions.get("tx:" + row["id"])
        if (isinstance(kept, dict) and kept.get("settled") is True and kept.get("ref") == ref
                and kept.get("print") == row["print"] and isinstance(kept.get("documents"), list)):
            return kept["documents"]
        return None

    def _keep_answer(self, row: dict, ref: str, found: dict) -> list:
        """Keep one transaction's answer for later runs, its documents' ids
        and labels and never an address, and give its documents."""
        try:
            old = (date.today() - date.fromisoformat(row["date"])).days >= SETTLED_DAYS
        except ValueError:
            old = False
        documents = [] if found["pending"] else [
            {"id": d["id"], "label": d["label"]} for d in found["documents"]]
        self.transactions.update("tx:" + row["id"], {
            "ref": ref, "print": row["print"], "documents": documents,
            "unread": False,
            "settled": bool(old and found["whole"] and not found["pending"])}, save=False)
        return documents

    def _list_transactions(self, page, newest: Optional[int]) -> int:
        """List the documents of the portfolio the tab shows, newest
        transaction first. The whole list is read, then every transaction in
        scope is asked about by its id, but for one whose settled answer an
        earlier run kept. What could not be read is counted, the rest is
        taken, and the run ends as one that did not read the whole list
        (_stop_if_not_whole). `newest` stops it once that many are listed."""
        ref = self._list_ref
        n_new = listed = asked = unread = partly = pending = out = 0
        early = gave_up = False
        try:
            rows, whole = site.list_trades(page, pause=lambda: self._delay(QUESTION_PAUSE))
            account, shown = site.listed_portfolio(page)
            if shown != ref:
                raise site.NotThere("the tab shows another portfolio now")
            print("The portfolio lists %d transaction(s). Each one's documents are asked for in "
                  "turn." % len(rows), flush=True)
            # One that could not be read before is asked about after all the
            # others, so it never keeps a later run from reaching them.
            self._new_days(rows, ref)
            rows.sort(key=lambda r: bool((self.transactions.get("tx:" + r["id"]) or {}).get("unread")))
            for row in rows:
                if not self._day_in_scope(row["date"]):
                    out += 1
                    continue
                documents = self._kept_answer(row, ref)
                if documents is None:
                    if asked:
                        self._delay(QUESTION_PAUSE)
                    asked += 1
                    try:
                        found = site.trade_details(page, row["id"])
                    except (site.TooMany, site.NotHeardAgain):
                        raise
                    except site.ListStopped:
                        # Several in a row. No more are asked about, and what
                        # is listed so far is still taken.
                        found, gave_up = None, True
                    if found is None:
                        unread += 1
                        self.transactions.update("tx:" + row["id"], {"unread": True}, save=False)
                        if gave_up:
                            break
                        continue
                    partly += not found["whole"]
                    pending += found["pending"]
                    documents = self._keep_answer(row, ref, found)
                    if asked % 25 == 0:
                        self.transactions.save()
                        self.discovery.save()
                        print("  %d asked about so far." % asked, flush=True)
                for d in documents:
                    record = {"document_id": "tx:%s:%s" % (row["id"], d["id"]), "date": row["date"],
                              "title": site.title_of(d["label"]), "account": account,
                              "account_ref": ref, "source": site.TRADES,
                              "transaction_id": row["id"]}
                    n_new += self._record_document(record)
                    held = self.discovery.get("id:" + record["document_id"])
                    listed += bool(held and self._in_scope(Document.from_dict(held)))
                if newest and listed >= newest:
                    early = row is not rows[-1]
                    break
        except (site.NotThere, site.SessionExpired, site.ListStopped) as e:
            self.stop_with("read the transactions", e)
        finally:
            self.transactions.save()
            self.discovery.save()
        self._not_whole = not whole or bool(unread or partly)
        self._cut_short = self._not_whole or early
        self._said = {"asked": asked, "listed": listed, "out": out, "pending": pending,
                      "unread": unread, "partly": partly, "early": early, "whole": whole,
                      "gave_up": gave_up}
        return n_new

    def _say_transactions(self, n_new: int, quiet: bool) -> None:
        """What listing a portfolio's transactions came to, by count. A
        Discover that could not read every one stops here, since it takes
        nothing after it."""
        said = self._said
        if not quiet:
            print(f"\nDiscovery complete. {said['asked']} transaction(s) asked about, "
                  f"{said['listed']} document(s) listed.")
            print(f"  Documents known: {len(self.discovery.data)}   new this run: {n_new}")
            if said["out"]:
                print("  Skipped as out of scope: %d transaction(s)" % said["out"])
            if said["pending"]:
                print("  Still pending, so left for a later run: %d transaction(s)"
                      % said["pending"])
            if said["early"]:
                print("  A first try asks about the newest transactions only. Run All asks "
                      "about the rest.")
            print("  This run reads this portfolio alone. For the mailbox, leave the tab on "
                  "any other\n  Scalable page.")
        if self._not_whole:
            print("  Not read: %d transaction(s). With a document left out: %d. The list "
                  "itself was %s." % (said["unread"], said["partly"],
                                      "whole" if said["whole"] else "not whole"))
            if said["gave_up"]:
                print("  That was several in a row, so no more were asked about in this run.")
            if self.stats["mode"] == "discover":
                self._stop_if_not_whole()

    def _stop_if_not_whole(self) -> None:
        """End a run that could not read every transaction as one that did
        not read the whole list, once it has taken what it could."""
        if not self._not_whole:
            return
        # At the end, so that the file counts the documents taken too.
        self.write_failure("read the transactions", "the transactions were not read whole",
                           extra=site.trade_counts())
        print()
        for line in textwrap.wrap(
                "Not every transaction of this portfolio could be read, so trade confirmations "
                "may be missing, and this run does not count as one that read the whole list. "
                "The next run asks about those again. Attach the failure file of this run to "
                "issue #170.", width=72):
            print(line)
        raise ListNotRead(listing._whole_run(self))

    _listed_account = None
    _listed_account_ref = ""
    # The ref of the portfolio whose list this run reads, "" for the mailbox.
    _list_ref = ""
    # Whether something on the list of transactions could not be read.
    _not_whole = False
    # Whether the transactions were left before their end, by a Pilot or by
    # something not read.
    _cut_short = False

    def _of_this_list(self, doc: Document) -> bool:
        """Whether a document is of the list this run reads."""
        return (doc.account_ref if doc.source == site.TRADES else "") == self._list_ref

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d) and self._of_this_list(d)]
        if self._listed_account is not None:
            # The account the mailbox showed on this run's own reading. Another
            # account's documents wait for a run that lists that account.
            # Told apart by the whole id. This run's Discover gave every
            # record it listed the ref, so a record without one was not
            # listed and waits too. The label is compared only when the
            # mailbox gave no ref at all.
            ref = self._listed_account_ref
            docs = [d for d in docs
                    if (d.account_ref == ref if ref else d.account == self._listed_account)]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        return docs[:limit] if limit else docs

    def _already_done(self, doc: Document, again: bool = False) -> bool:
        """Skip documents already handled. A document that was successfully
        downloaded once is done FOR GOOD - it is not re-downloaded even if you
        later delete the PDF (e.g. after importing it into paperless-ngx). Use
        --redownload to override and fetch everything in scope again,
        which `again` leaves out of it."""
        if getattr(self.args, "redownload", False) and not again:
            return False
        rec = self.progress.get(doc.key)
        if not rec:
            return False
        if rec.get("downloaded_ok"):
            return True
        state = rec.get("state")
        # terminal / already-completed (incl. records from before the
        # downloaded_ok marker existed): done, do not re-download.
        if state in (State.COMPLETED.value, State.PDF_VERIFIED.value,
                     State.NO_RECEIPT_AVAILABLE.value, State.CANCELED.value):
            return True
        # a review copy counts only if its PDF is still present and valid,
        # a quarantined / failed one should be retried, and so is a
        # transaction's that was not its own, which Scalable may put right.
        if state == State.NEEDS_MANUAL_REVIEW.value and not rec.get("ask_again"):
            p = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(p, self.config["min_pdf_bytes"])
        return False

    def _saved_before(self, doc: Document) -> bool:
        """Whether an earlier run is done with the document, whatever this
        one was asked for."""
        return self._already_done(doc, again=True)

    # -- processing --------------------------------------------------------

    def _on_its_site(self):
        """The tab the next document is taken in, on Scalable Capital's own
        site and never a tab of another site. The session is in the tab the
        person signed in with, so no page is opened by its address, and with
        no tab of the person's on the site the run stops and says so
        (tabs.on_its_site). A tab on the site but off the mailbox stops at
        the first ask (scalable_site.NotThere)."""
        return tabs.on_its_site(self, site.is_safe_url, "Scalable Capital", None)

    def process(self, docs: List[Document], dry_run: bool = False):
        for i, doc in enumerate(docs, 1):
            print(f"\n[{i}/{len(docs)}] {doc.date or '(no date)'}  "
                  f"{doc.category}  {doc.summary}")
            if self._already_done(doc):
                print("  Already downloaded and verified - skipping.")
                self.stats["skipped_completed"] += 1
                continue
            filename = build_pdf_filename(doc.date, doc.summary, "", record=doc)
            if dry_run:
                print(f"  DRY RUN - would save: {filename}")
                continue
            # Which document the run is on, so a failure file says how far
            # it got and whether it ever reached a second one.
            try:
                self.journal.op("next_item" if i > 1 else "open_item",
                                "take a document", ordinal=i)
            except Exception:
                pass
            try:
                page = self._on_its_site()
                self.download_one(page, doc, filename)
            except KeyboardInterrupt:
                print("\nInterrupted. Progress saved; run --resume to continue.")
                raise
            except site.FilesTooMany as e:
                # Every later request would prolong it. The list was read, so
                # its note stands and a Resume goes on from here.
                self.stop_with("take the document", e)
            except site.ListStopped as e:
                # The mailbox, heard again for this document, did not answer
                # the way this app knows, and every later document hears it
                # the same way.
                self.list_changed(e)
            except site.NotThere as e:
                # Every document would say the same, so the run stops here.
                self.stop_with("read the mailbox again", e)
            except site.SessionExpired:
                # Already explained by download_one. Stop rather than grind
                # through the rest producing empty "manual review" entries.
                print("Stopped. Everything downloaded so far is saved.")
                # Left with the stop in flight, which is what the core
                # reports as a run that stopped. A return here finished
                # the run clean, with documents still to download.
                raise SystemExit(0)
            except Exception as e:
                log.error("A document failed (%s)", type(e).__name__)
                self._record(doc, State.FAILED, notes=type(e).__name__)
                self.stats["failed"] += 1
            self._delay()

    # What a fetch that saved nothing says, and whether it counts as failed.
    _NOT_SAVED = {
        site.GONE: ("The mailbox no longer lists this document under its id and day, so "
                    "nothing was asked for. A Discover first lists it again", False),
        site.STILL_UNREAD: ("The mailbox now shows this document as unread, so it was not "
                            "opened. Open it in the mailbox yourself, and the next run saves it",
                            False),
        site.OTHER_ACCOUNT: ("The mailbox shows another account now, so this document waits "
                             "for a run while its own account is shown", False),
        site.OFF_HOST: ("The document's file is not on the mailbox's own address, so nothing "
                        "was asked for", True),
        site.REFUSED: ("Scalable Capital refused this document while the mailbox still "
                       "reads", True),
        site.TOO_LARGE: ("The document's file was larger than PaperPull takes in", True),
        site.NOT_A_PDF: ("The document's file was not a PDF", True),
        site.FAILED: ("The document's file could not be had", True),
    }

    # The same for a transaction's document, where the mailbox has no part.
    _NOT_SAVED_TRADE = {
        site.GONE: ("Its transaction no longer names this document, so nothing was asked for",
                    False),
        site.OUT_OF_DATES: ("Its transaction's day is now outside the dates asked for, so nothing "
                            "was asked for", False),
        site.NOT_READ: ("Its transaction's answer could not be read, or gives no address this app "
                        "takes, so nothing was asked for", True),
        site.OTHER_ACCOUNT: ("The tab shows another portfolio now, so this document waits for a "
                             "run on its own", False),
        site.OFF_HOST: ("The document's file is not on Scalable's own download address, so "
                        "nothing was asked for", True),
        site.REFUSED: ("Scalable Capital refused this document while the transactions still "
                       "read", True),
    }

    # Files refused one after another while the mailbox still reads before
    # the run stops. Each refusal reloads the person's mailbox tab to weigh
    # it, and the file request was never recorded, so a wrong guess would
    # otherwise reload the tab once for every document.
    REFUSED_IN_A_ROW = 3

    def _list_extra(self) -> dict:
        """The counts of the list this run reads, for a failure file."""
        return (site.trade_counts() if self._list_ref
                else {"mailbox": site.last_counts()})

    def refusals_stop(self) -> None:
        """Stop the run after REFUSED_IN_A_ROW refused files in a row, as one
        that stopped, asking for the recording that would show the file.
        The first refused file already wrote the run's failure file, so the
        stop's own reason replaces it, as core not_shown and pressing do."""
        self.stats.pop("failure_files", None)
        self.write_failure("take the document",
                           # REFUSED_IN_A_ROW written as a word, in a step's lowercase
                           # words, since a format's %d would leave as its shape (core words.py).
                           "three documents in a row were refused",
                           extra=self._list_extra())
        self.progress.save(backup=True)
        text = ("Three documents in a row were refused while the mailbox still reads, so "
                "this app most likely asks for a document's file differently from the way "
                "the mailbox does. The run stopped here rather than reload your mailbox "
                "for every document. Please attach a recording of you opening one PDF from "
                "the mailbox to issue #170, with the failure file above. Everything saved "
                "so far is kept.")
        if self._list_ref:
            text = ("Three trade confirmations in a row were refused while the transactions "
                    "still read, so the run stopped here. The failure file above says how, as "
                    "counts. Please attach it to issue #170. Everything saved so far is kept.")
        print()
        for i, line in enumerate(textwrap.wrap(text, width=69)):
            print(("!! " if i == 0 else "   ") + line)
        raise SystemExit(0)

    def download_one(self, page, doc: Document, filename: str):
        """Ask for one read document's file from inside the mailbox tab, by
        its own row in the mailbox heard in this run, check it prints its own
        day, and file it. Anything else is kept in Manual Review or not
        saved, and an unread document is never asked for."""
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        listed_day = doc.date
        # The last of the document id, used only if the name is taken.
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=(doc.document_id or "")[-6:])
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1
        try:
            if doc.source == site.TRADES:
                got = site.trade_document_bytes(
                    page, transaction_id=doc.transaction_id, account_ref=doc.account_ref,
                    wanted=lambda found: self._still_wanted(doc, found),
                    document_id=doc.document_id[len("tx:%s:" % doc.transaction_id):])
            else:
                got = site.document_bytes(page, document_id=doc.document_id, date=doc.date,
                                          account=doc.account, account_ref=doc.account_ref)
        except site.SessionExpired:
            print("\n  !! Scalable Capital answered with a sign-in page instead of a document.")
            print("     Your session has expired. Sign in again in the open")
            print("     browser, open the mailbox, then run Resume.")
            self.stats["session_expired"] = 1
            raise
        self._refused_in_a_row = (self._refused_in_a_row + 1
                                  if got.outcome == site.REFUSED else 0)
        if got.outcome != site.SAVED:
            note, failed = self._NOT_SAVED.get(got.outcome, self._NOT_SAVED[site.FAILED])
            if doc.source == site.TRADES:
                note, failed = self._NOT_SAVED_TRADE.get(got.outcome, (note, failed))
            print("  %s." % note)
            if got.outcome == site.NOT_READ:
                self._note_not_whole()
            if not failed:
                # Left as it was listed, for the run that can take it.
                self.stats["waiting"] = self.stats.get("waiting", 0) + 1
                return
            self._record(doc, State.FAILED, notes=note)
            self._write_row(doc, "Not saved", State.FAILED.value)
            self.write_failure("take the document", "the document file was not taken",
                               extra=dict({"outcome": got.outcome}, **(
                                   site.trade_counts() if doc.source == site.TRADES else {})))
            self.stats["failed"] += 1
            print("  Nothing was saved, and the next run tries it again.")
            if self._refused_in_a_row >= self.REFUSED_IN_A_ROW:
                self.refusals_stop()
            return
        # Its transaction had a new day (_wanted_on), which names the file.
        if doc.date != listed_day:
            filename = build_pdf_filename(doc.date, doc.summary, "", record=doc)
            out_path = unique_path(folder, filename, self.config["max_path_length"],
                                   distinguisher=(doc.document_id or "")[-6:])
        # The day the mailbox lists it for has to be printed in it, day
        # first, or the day the same moment was in UTC when the row gives a
        # time near midnight (scalable_site.row_days). Anything else is
        # never filed.
        if doc.source == site.TRADES and site.names_another_security(got.data, got.isin):
            # Scalable gave another security's document under this one's id.
            self._to_review(doc, got.data, filename, site.NOT_ITS_SECURITY,
                            report=site.day_report(got.data, doc.date, got.form))
            return
        day = site.check_day(got.data, doc.date, also=got.days)
        if day != site.SHOWS_ITS_DAY:
            self._to_review(doc, got.data, filename, day,
                            report=dict(site.day_report(got.data, doc.date, got.form),
                                        days_known=len(got.days)))
            return
        placed = delivery.place(got.data, out_path, journal=self.journal, strict=True)
        if not placed.ok:
            self._record(doc, State.FAILED, notes="The document could not be put in its folder")
            self._write_row(doc, "Not saved", State.FAILED.value)
            self.stats["failed"] += 1
            print("  The document could not be put in its folder. The next run tries it again.")
            return

        doc.pdf_path, doc.pdf_filename = str(out_path), out_path.name
        self._record(doc, State.PDF_SAVED)

        result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"])
        if not result.ok:
            self.stats["validation_failures"] += 1
            quarantine = unique_path(self.paths.manual_review, out_path.name,
                                     self.config["max_path_length"])
            try:
                out_path.replace(quarantine)
            except OSError:
                quarantine = out_path
            doc.pdf_path, doc.pdf_filename = str(quarantine), quarantine.name
            self._record(doc, State.NEEDS_MANUAL_REVIEW,
                         notes=f"PDF validation failed: {result.reason}")
            self._write_row(doc, "Validation failed", "Needs Manual Review")
            self.write_failure('validate the saved pdf', 'the saved pdf did not validate')
            self.stats["manual_review"] += 1
            print(f"  !! Validation failed ({result.reason}); moved to Manual Review.")
            return

        doc.pdf_size, doc.pdf_pages = result.size_bytes, result.page_count
        doc.downloaded_ok = True   # done for good, even if the file is deleted later
        self._record(doc, State.COMPLETED)
        self.journal.checkpoint('a document is saved')
        self._write_row(doc, "Downloaded", "Completed")
        self.stats["new_files"].append(str(out_path))
        if doc.date:
            self.stats["dates"].append(doc.date)
        if doc.category == doc_types.TAX:
            self.stats["tax_documents"] += 1
        elif doc.category == doc_types.STATEMENT:
            self.stats["statements"] += 1
        else:
            self.stats["other"] += 1
        print(f"  Saved: {out_path.name}")

    def _note_not_whole(self) -> None:
        """What one transaction holds is not all known, so the list is not
        whole, whatever an earlier reading said."""
        if not self._not_whole:
            self._not_whole = True
            listing.started(self)

    def _still_wanted(self, doc: Document, found: dict) -> bool:
        """Whether a document is still in the dates asked for on the day its
        transaction's answer gives now, which one not saved yet takes, in its
        record and its file's name."""
        if not found["whole"]:
            self._note_not_whole()
            # Nor is the answer an earlier run kept, so the next one asks.
            self.transactions.update("tx:" + doc.transaction_id, {"settled": False})
        day = found["date"]
        if day and day != doc.date and not self._saved_before(doc):
            doc.date = day
            self.discovery.update(doc.key, {"date": day})
        return self._in_scope(doc)

    def _to_review(self, doc: Document, data: bytes, filename: str, day: str,
                   report: Optional[dict] = None) -> None:
        """Keep a document whose text does not print its own day for a person
        in Manual Review, never filed. With refuse_wrong_documents set, one
        that can be read and prints another day is not kept at all. The
        failure file says, as yes or no only, what the row's date held and
        whether the PDF prints the day before or after (scalable_site.day_report)."""
        why = ("The document's text could not be read to check its day" if day == site.UNREADABLE
               else "The document names another security than its transaction"
               if day == site.NOT_ITS_SECURITY
               else "The document does not print a day of its transaction"
               if doc.source == site.TRADES
               else "The document does not print the day the mailbox lists it for")
        strict = bool(self.config.get("refuse_wrong_documents", False))
        wrong = day in (site.NOT_ITS_DAY, site.NOT_ITS_SECURITY)
        kept = self.progress.get(doc.key) or {}
        ask_again = kept.get("ask_again") is True
        again = (ask_again and kept.get("state") == State.NEEDS_MANUAL_REVIEW.value
                 and receipt_pdf.copy_still_valid(kept.get("pdf_path", ""), self.config["min_pdf_bytes"]))
        # Wrong or unread again on a later run, the record and the copy it
        # names stay, and so does the asking, until one is read and fits.
        if not again:
            if doc.source == site.TRADES:
                doc.ask_again = wrong or ask_again
            if not (strict and wrong):
                review = unique_path(self.paths.manual_review, filename,
                                     self.config["max_path_length"])
                placed = delivery.place(data, review, journal=self.journal, strict=False)
                if not placed.ok:
                    self._record(doc, State.FAILED, notes="The document could not be kept for review")
                    self._write_row(doc, "Not saved", State.FAILED.value)
                    self.stats["failed"] += 1
                    print("  Nothing was saved, since %s. The next run tries it again." % placed.say())
                    return
                doc.pdf_path, doc.pdf_filename = str(review), review.name
            self._record(doc, State.NEEDS_MANUAL_REVIEW, notes=why)
            self._write_row(doc, "Not its security" if day == site.NOT_ITS_SECURITY
                            else "Day not checked", "Needs Manual Review")
        self.stats["manual_review"] += 1
        if wrong:
            self.stats["wrong_document"] = self.stats.get("wrong_document", 0) + 1
            self.write_failure("check the saved document",
                               "the document names another security"
                               if day == site.NOT_ITS_SECURITY
                               else "the document does not print its day",
                               extra=dict({"day": dict(report or {})}, **(
                                   site.trade_counts() if doc.source == site.TRADES else {})))
        print("  %s. %s" % (why, "The copy an earlier run kept stays in Manual Review." if again
                            else "It is in Manual Review, not filed." if doc.pdf_filename
                            else "Nothing was kept."))

    # -- records -----------------------------------------------------------

    def _record(self, doc: Document, state: State, notes: str = ""):
        doc.state = state.value
        if notes:
            doc.notes = (doc.notes + "; " if doc.notes else "") + notes
        rec = doc.to_dict()
        # A document saved before keeps its record while a Download again
        # saves no copy of its own (paperpull_core.saved_copy).
        if saved_copy.holds(self, doc.key, rec):
            return
        self.progress.update(doc.key, rec)
        self.discovery.update(doc.key, {"state": state.value})

    def _write_row(self, doc: Document, status: str, processing: str):
        notes = "; ".join(x for x in (doc.notes, status) if x)
        self.index_csv.append_rows([{
            "Account Holder": self.config.get("owner", ""),
            "Document Date": doc.date,
            "Category": doc.category,
            "Document Summary": doc.summary,
            "Document Title": doc.title,
            "Period": doc.period,
            "PDF Filename": doc.pdf_filename,
            "PDF Full Path": doc.pdf_path,
            "PDF File Size": doc.pdf_size,
            "PDF Page Count": doc.pdf_pages,
            "Source URL": doc.href,
            "Classification Confidence": doc.confidence,
            "Downloaded At": now_iso() if doc.pdf_filename else "",
            "Verified At": now_iso() if doc.pdf_pages else "",
            "Processing Status": processing,
            "Notes": notes,
        }])

    # -- modes -------------------------------------------------------------

    def cmd_pilot(self):
        self.stats["mode"] = "pilot"
        print("PILOT MODE - limited supervised test run.\n")
        # --max-docs takes fewer, so a first try can be one document.
        limit = self.config.get("pilot_count", 5)
        if self.args.max_docs:
            limit = min(limit, self.args.max_docs)
        self.cmd_discover(newest=limit)
        docs = self._select(limit=limit)
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            self._stop_if_not_whole()
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._pilot_report(docs)
        self._stop_if_not_whole()

    def _pilot_report(self, docs: List[Document]):
        print("\n" + "=" * 70)
        print("PILOT RESULTS - inspect these before approving a full run")
        print("=" * 70)
        problems = []
        for d in docs:
            rec = self.progress.get(d.key) or {}
            state = rec.get("state", "?")
            print(f"\n  {rec.get('date', d.date)}  {rec.get('category', d.category)}")
            print(f"    Title:  {rec.get('title', d.title)[:70]}")
            print(f"    State:  {state}   [{rec.get('confidence', '')}]")
            print(f"    PDF:    {rec.get('pdf_filename', '(none)')}"
                  f"  ({rec.get('pdf_size', '?')} bytes, {rec.get('pdf_pages', '?')} pages)")
            # A Download again that saved nothing kept the saved copy's
            # record as it was, so it is said here (paperpull_core.saved_copy).
            if saved_copy.tried(self, d.key):
                problems.append(f"{d.date} {d.summary}: {saved_copy.tried(self, d.key)}")
            if state != State.COMPLETED.value:
                problems.append(f"{d.date} {d.summary}: {state} - {rec.get('notes', '')}")
        print("\n" + "-" * 70)
        if problems:
            print("Needs attention:")
            for p in problems:
                print(f"  ! {p}")
        else:
            print("No problems detected in the pilot.")
        print(f"\nFiles are in:\n  {self.paths.root}")
        print("Nothing further runs until you explicitly start a full command.")

    def cmd_run(self, mode_name: str):
        self.stats["mode"] = mode_name
        if mode_name == "all" and not self.args.yes:
            print("This downloads ALL read documents in your Scalable Capital mailbox.")
            if self.reads_trades:
                print("With the tab on a portfolio's Transaktionen page, it downloads that")
                print("portfolio's trade confirmations instead.")
            print("Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.cmd_discover()
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._stop_if_not_whole()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # Resume reads no list of its own. With nothing listed, or after a
        # run that stopped before it had the whole list, it says so and stops
        # as a run that stopped (paperpull_core.listing). Each document is
        # still asked for only while the mailbox, heard again for it, says
        # it is read.
        if self.reads_trades:
            self._on_its_list()
            self._say_elsewhere()
        # No note says no run has read this list whole. One limited by dates
        # may still have listed some of it, which is taken before that is said.
        unread = self.reads_trades and not listing.last(self)
        if unread and not any(map(self._of_this_list, map(
                Document.from_dict, self.discovery.data.values()))):
            self._stop_unread()
        docs = [d for d in self._select() if not self._already_done(d)]
        listing.resume(self, docs, self._resume_from_the_mailbox)
        if unread:
            self._stop_unread()

    def _stop_unread(self) -> None:
        run = listing._whole_run(self)
        for line in textwrap.wrap(
                "No run has read the whole list of %s yet, so there may be documents this app has "
                "not seen. Run %s, which read the list first." % (
                    "this portfolio's transactions" if self._list_ref else "the mailbox", run),
                width=72):
            print(line)
        raise ListNotRead(run)

    def _say_elsewhere(self) -> None:
        """Say how many documents wait in the lists the tab does not show."""
        others = [d for d in map(Document.from_dict, self.discovery.data.values())
                  if not self._of_this_list(d) and self._in_scope(d) and not self._already_done(d)]
        if others:
            for line in textwrap.wrap(
                    "%d document(s) are listed elsewhere, in the mailbox or another portfolio's "
                    "Transaktionen page. Open that page in the same window, and the next Resume "
                    "takes them." % len(others), width=72):
                print(line)

    def _resume_from_the_mailbox(self, left: List[Document]) -> None:
        """A Resume with documents left hears the mailbox once at its start,
        reaching it from another signed-in page of the site as a Discover
        does, and the first document takes that list. Every later hear stays
        where the tab is (scalable_site.hear). A portfolio's transactions are
        asked about one by one, so nothing is heard for them first."""
        if not self.args.dry_run and not self._list_ref:
            page = self._on_its_site()
            if not site.on_mailbox(page):
                self.check_session(page)
            try:
                site.hear(page, reach=True)
            except site.ListStopped as e:
                self.list_changed(e)
            except (site.NotThere, site.SessionExpired) as e:
                self.stop_with("read the mailbox", e)
        self.process(left, dry_run=self.args.dry_run)

    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.
        Nothing is asked of the provider here (#43, #49). A preview unless
        --apply is given."""
        self.stats["mode"] = "rename"
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)))

    def cmd_verify(self):
        self.stats["mode"] = "verify"
        rows = self.index_csv.read_all()
        if not rows:
            print("Document index is empty - nothing to verify.")
            return
        bad = 0
        for row in rows:
            p = row.get("PDF Full Path", "")
            if not p:
                continue
            r = receipt_pdf.validate_pdf(Path(p), self.config["min_pdf_bytes"])
            if not r.ok:
                bad += 1
                print(f"  BAD {row.get('PDF Filename', '')}: {r.reason}")
            else:
                row["Verified At"] = now_iso()
        self.index_csv.rewrite(rows)
        print(f"\nVerified {len(rows)} index rows; {bad} problem(s).")

    @property
    def requests(self):
        """Which of the provider's own calls happened, and what came back.

        Made on first use like the journal, and started at once, because
        it only sees what arrives after it starts listening."""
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
        differently because of this."""
        if self._journal is None:
            self._journal = Journal(getattr(self, "_work_page", None),
                                    getattr(site, "FALLBACK", None))
        return self._journal

    def write_failure(self, step: str, reason: str, text: str = "",
                      postmortem: dict = None, extra: dict = None,
                      replace: bool = False) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it. One per run,
        taken while the page is still sitting on the thing that broke.
        `extra` holds only our own words, counts and yes or no. `replace` is
        for the stop that ends the run, which takes the place of a file an
        earlier failure of the run wrote, so the one file shows it."""
        if self.stats.get("failure_files"):
            if not (replace and getattr(self, "_failure_path", "")):
                return
            try:
                Path(self._failure_path).unlink()
            except OSError:
                return
        extra = dict(extra or {})
        if postmortem:
            extra["postmortem"] = postmortem
        extra = extra or None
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
            provider='Scalable Capital', text=text, extra=extra)
        if not path:
            return
        self.stats["failure_files"] = 1
        self._failure_path = str(path)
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
        print("  Read it through, then attach it to a new issue on GitHub.")
        print("  It is the one thing that saves a round of guessing.")

    def write_survey(self, stopped=None) -> None:
        """The survey Diagnose is safe to send, on the same list of what may
        leave that the failure file uses, saying why Diagnose stopped when a
        press stopped it."""
        failure.write_survey(
            self.paths.diagnostics,
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            provider='Scalable Capital',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('Scalable Capital', site)
        page = self.page()
        info = {"timestamp": now_iso()}
        try:
            info["on_site"] = site.is_safe_url(page.url or "")
            info["signed_out"] = site.looks_signed_out(page)
            # The account holder's name is never written, even where its
            # parts are ordinary words on the fixed list.
            site.set_private_words([self.config.get("owner", "")])
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = not getattr(site, "NOT_MAPPED", "")
            # The page the person left open, and on the mailbox what the
            # page's own list answers, as counts. Nothing is followed,
            # pressed or downloaded, and no document is opened
            # (scalable_site.survey, collect_documents).
            info["survey"] = site.survey(page)
            info["on_mailbox"] = site.on_mailbox(page)
            try:
                # Nothing is counted off the mailbox, where there is no list
                # to read (scalable_site.collect_documents).
                info["collected"] = len(site.collect_documents(
                    page, keep=scope.period_filter(self.args, self.config), config=self.config,
                    none_off_the_mailbox=True))
                info["mailbox"] = dict(site.last_counts(), **site.path_counts(page))
                if self.reads_trades and site.on_transactions(page):
                    # The page's own first answer, heard, and nothing asked.
                    info["transactions"] = site.trades_look(page)
            except Exception as e:
                # A count of none, and the error under a key of its own, so a
                # report made on a sign-in page reads as one that collected
                # nothing (test_diagnose_counts_what_it_collected).
                info["collected"] = 0
                info["collect_error"] = type(e).__name__
            # No screenshot. Its pages show balances, and a PNG of one
            # would sit in Diagnostics where it is easy to attach to a bug
            # report by accident.
        except Exception as e:
            info["error"] = type(e).__name__
        out = self.paths.diagnostics / "diagnose-documents.json"
        write_shaped(out, info, words)
        print(f"Wrote {out}")
        print("  That is the detailed file, for repairing this provider. Any word")
        print("  in it that is not on PaperPull's fixed list is written as its")
        print("  shape, a for a letter and 9 for a digit, so it can be attached")
        print("  too. Read it through first.")
        sv = info.get("survey") or {}
        pages = sv.get("pages", [])
        print(f"Pages surveyed: {len(pages)}   "
              f"on scalable.capital: {sum(1 for p in pages if p.get('on_site'))}")
        print(f"Documents listed: {shape_tree(info.get('collected', '?'), words)}")
        box = info.get("mailbox") or {}
        if box:
            print(f"Mailbox: {shape_tree(box.get('documents', '?'), words)} document(s), "
                  f"{shape_tree(box.get('read', '?'), words)} read, "
                  f"{shape_tree(box.get('unread', '?'), words)} unread and waiting, "
                  f"files on the mailbox's own address {shape_tree(box.get('paths_on_host', '?'), words)}")
        elif info.get("collect_error"):
            print("Mailbox: not read. Open the mailbox (Postfach) in the signed-in window")
            print("and run this again.")

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written to take the same one. Downloads nothing, and captures no
        keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        # Scalable lists its mailbox through GraphQL, whose answers keep the
        # fields of one document four levels down, past the depth a
        # recording keeps by default (#170). Keys only, never a value.
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Scalable Capital',
                          owner=self.config.get("owner", ""), json_depth=7) is None:
            raise SystemExit(NOTHING_RECORDED)

    # -- summary -----------------------------------------------------------

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Scalable Capital Documents - run summary",
            "=" * 40,
            f"Run start:                 {s['started']}",
            f"Run end:                   {s['ended']}",
            f"Mode:                      {s['mode'] or '(none)'}",
            f"Documents known:           {s['discovered']}",
            f"NEW files this run:        {len(new_files)}",
            f"Statements downloaded:     {s['statements']}",
            f"Tax documents downloaded:  {s['tax_documents']}",
            f"Other documents:           {s['other']}",
            f"Skipped (already done):    {s['skipped_completed']}",
            f"Skipped (out of scope):    {s['skipped_out_of_scope']}",
            f"Needs manual review:       {s['manual_review']}",
            f"Failed:                    {s['failed']}",
            f"Duplicate filenames (#'d): {s['duplicate_filenames']}",
            f"PDF validation failures:   {s['validation_failures']}",
            f"Earliest date processed:   {dates[0] if dates else '-'}",
            f"Latest date processed:     {dates[-1] if dates else '-'}",
            "",
        ]))
        # A plain list of exactly the files downloaded THIS run (all new,
        # since already-downloaded documents are skipped). Handy for knowing
        # what to import into paperless-ngx, and safe to ignore/delete.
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


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Local supervised Scalable Capital document downloader (read-only)")
    for name, help_text in [
            ("login", "check that the mailbox answers"),
            ("discover", "list the mailbox's read documents; writes discovery.json"),
            ("pilot", "download the 5 newest in-scope documents, then stop"),
            ("all", "download everything in scope (asks for confirmation)"),
            ("resume", "continue an interrupted run"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "survey the open page and its mailbox (no downloads, nothing pressed)"),
            ("record", "record your own path to a document, so this app can be repaired (downloads nothing)"),
            ]:
        ap.add_argument(f"--{name}", action="store_true", help=help_text)
    ap.add_argument("--apply", action="store_true",
                    help="with --rename, actually rename (default is a preview)")
    ap.add_argument("--dry-run", action="store_true",
                    help="plan filenames but download nothing")
    ap.add_argument("--year", type=int)
    ap.add_argument("--start-date")
    ap.add_argument("--end-date")
    ap.add_argument("--max-docs", type=int)
    ap.add_argument("--type", help="a kind, such as Statement or 'Tax Document'")
    ap.add_argument("--yes", action="store_true", help="skip the --all confirmation")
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
            app.cmd_run("all")
        elif args.resume:
            app.cmd_resume()
        elif args.verify:
            app.cmd_verify()
        elif args.rename:
            app.cmd_rename()
        elif args.record:
            app.cmd_record()
        elif args.diagnose:
            app.cmd_diagnose()
            app.write_survey()
        elif args.dry_run:
            app.cmd_run("dry-run")
        else:
            build_parser().print_help()
            return 0
    except KeyboardInterrupt:
        print("\nStopped by user. Progress saved.")
        return 130
    finally:
        app.progress.save(leaving=True)
        app.discovery.save(leaving=True)
        if getattr(app, "transactions", None) is not None:
            app.transactions.save(leaving=True)
        # A run that only looked at the page writes no summary. The
        # summary rewrites new-this-run.txt, and for a mode that
        # downloads nothing that means replacing the real list from
        # the last download run with an empty one.
        if app.stats["mode"] in ("discover", "rename"):
            # Discover and Rename download nothing, so the run summary
            # and new-this-run.txt stay as the last download run wrote
            # them, and only the panel is told how it ended (#103).
            report_run_result(app.stats)
        elif app.stats["mode"] not in ("", "diagnose", "record"):
            app.write_run_summary()
        app.close()
    # A run that saved nothing must not look like a clean run.
    if app.stats.get("session_expired"):
        return 2
    if app.stats.get("failed") or app.stats.get("manual_review"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
