"""Newrez statement and tax document downloader (local, supervised). CONFIRMED on a tester's account, see newrez_site.py.

This app was written without a Newrez account so that someone who holds one
can test it without writing code. The orchestrator below is the same one
every other statement app runs on. The site layer, newrez_site.py, carries
what a tester's files showed about newrez.com and marks every guess that is
left. Run --diagnose first and attach the Diagnostics file to the GitHub
issue. It takes no screenshot and masks digit runs.

Usage:
    python newrez_docs.py --login       verify connection to your browser
    python newrez_docs.py --discover    list available documents
    python newrez_docs.py --pilot       download the 5 newest, then stop
    python newrez_docs.py --all         download everything in scope
    python newrez_docs.py --resume      continue an interrupted run
    python newrez_docs.py --verify      re-validate every saved PDF
    python newrez_docs.py --diagnose    dump page structure (no downloads)
    python newrez_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"

READ-ONLY: this tool only reads the documents page and saves the PDFs Newrez
already generated. It never transfers, pays, sends money, opens
or closes anything, or changes any account setting. Everything stays on this machine; nothing is
sent to any external service.
"""
from __future__ import annotations

from paperpull_core import failure
from paperpull_core import listing
from paperpull_core import pressing
from paperpull_core import capture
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

from paperpull_core import doc_types, receipt_pdf
from paperpull_core import browser as browser_launcher
import newrez_site as site
from paperpull_core.models import State
from paperpull_core.storage import refile
from paperpull_core.keys import account_component as _account_component
from paperpull_core.keys import migrate_account_keys as _migrate_account_keys
from paperpull_core.words import Fixed, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("newrez_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Newrez document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id  # unused, the date is the identity
        # The day the statement prints as its date, read from the saved
        # PDF. The file is named for it. The key keeps `date`, the last day
        # of the row's month, so nothing downloaded is fetched again (#38).
        self.statement_date = kw.get("statement_date", "")
        self.source_url = kw.get("source_url", "")  # page where the doc's download link lives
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
        """Stable identity. Category, date and title. The list is read from
        the page, so there is no document id to store, and a document's date
        and kind are what tell one from the next."""
        if self.document_id:
            return f"id:{self.document_id}"
        # Keep the last four. Cutting to forty characters made two cards
        # of the same product collide, because the masked digits that say
        # which one it is sit at the end, and the second card's whole
        # history was then read as already downloaded and dropped.
        acct = _account_component(sanitize_component(self.account or ""))
        return f"{self.category}:{self.date}:{sanitize_component(self.title)[:60]}:{acct}"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


def migrate_legacy_keys(records: dict) -> int:
    """Move records written while the account was cut to forty characters.

    Only a record whose key is exactly the new one with the last four taken
    off is moved, so nothing is guessed. An archive whose account names were
    short enough to fit has no such records and nothing happens.
    """
    return _migrate_account_keys(records, lambda r: Document.from_dict(r).key)


class _Ledger:
    """The index as a rename reads it, written through to the real one."""

    def __init__(self, csv, rows):
        self._csv, self._rows = csv, rows
        self.columns = csv.columns
        # Where the real one is kept, so a rename can see that it can be
        # written before any file moves, as it does every other app's.
        self.path = csv.path
        self.backups_dir = csv.backups_dir

    def read_all(self):
        return self._rows

    def rewrite(self, rows):
        self._csv.rewrite(rows)


class _Records:
    """Records as a rename reads them, which is only ever `.data`, and the
    key of the record each copy among them copies (`stand_ins`), so the two
    are counted as one document and not as two naming one file."""

    def __init__(self, data, stand_ins=None):
        self.data = data
        self.stand_ins = dict(stand_ins or {})


# What a saved statement's own date says, in the words the run and Rename
# print. Only the first refuses a file.
_ANOTHER_ROW = ("The statement inside is dated in the month of another statement on "
                "the list, so it may be that one. Moved to Manual Review, and the next "
                "run asks for this one again.")
_NOT_CONFIRMED = ("The date beside Statement Date inside it is not in the month its row "
                  "names, so it keeps the month's name. Open it to check it is that "
                  "month's statement.")
_UNCLEAR = ("The dates beside Statement Date inside it disagree about the month, so "
            "it keeps the month's name. Open it to check it is that month's statement.")
_A_TAX_FORM = ("The file is a Form 1098 and not a statement, so it may be a 1098 whose "
               "download arrived late. Moved to Manual Review, and the next run asks for "
               "this statement again.")
# Why Rename lists a file, by verdict.
_DOUBTS = {
    "another row": "it is dated in the month of another statement on the list, so it may be that one",
    "another month": "the date beside Statement Date is not in this month",
    "unclear": "the dates beside Statement Date disagree about the month",
    "a tax form": "it is a Form 1098 and not a statement",
}


def _statement_months(*stores) -> set:
    """YYYY-MM of every statement the stores know of."""
    months = set()
    for store in stores:
        for rec in (getattr(store, "data", None) or {}).values():
            if isinstance(rec, dict) and rec.get("category") == doc_types.STATEMENT:
                date = str(rec.get("date") or "")
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                    months.add(date[:7])
    return months


class _DatedByStatement:
    """This app as a rename sees it, with each statement dated by the day
    printed on it (#38).

    A statement saved before that day was read has a row dated the last
    day of its month. Its file is read and the row is dated by the day it
    prints, in this view only, so a preview changes nothing and an applied
    rename writes the row along with the file. The records keep the month's
    date, which is their key. The rename finds a row's record by its date
    and title, so it is shown a copy of each record dated as its row is,
    and a naming pattern that uses the record still has it.

    A saved statement whose own date is in some other month is not renamed
    and is listed in `doubts`, with the verdict, so Rename can say which
    files to open. One dated in the month of another statement on the list
    may be that statement, taken by the wrong capture."""

    def __init__(self, app, read_text=None):
        read_text = read_text or receipt_pdf.pdf_text
        self.config = app.config
        self.progress = app.progress
        # The folders the app files in, the only place a rename may touch.
        self.paths = app.paths
        self.doubts: list = []
        months = _statement_months(app.progress, app.discovery)
        by_title: dict = {}
        # The key of the record whose file each title's merged record names.
        named_by: dict = {}
        for store in (app.progress, app.discovery):
            for name, rec in (getattr(store, "data", None) or {}).items():
                # A title or a date that is not text, which a hand edit or
                # a damaged file can leave, is none. A list as the title
                # stopped Rename.
                if (isinstance(rec, dict) and isinstance(rec.get("title"), str)
                        and isinstance(rec.get("date"), str)
                        and rec["title"] and rec["date"]):
                    by_title.setdefault(rec["title"], {}).update(
                        {k: v for k, v in rec.items() if v not in (None, "")})
                    if rec.get("pdf_path"):
                        named_by[rec["title"]] = name
        rows = app.index_csv.read_all()
        folders = app.paths.filing_folders()
        copies, stand_ins = {}, {}
        for row in rows:
            rec = by_title.get((row.get("Document Title") or "").strip())
            if not rec or (row.get("Category") or "").strip() != doc_types.STATEMENT:
                continue
            date = (row.get("Document Date") or "").strip()
            path = (row.get("PDF Full Path") or "").strip()
            # Only a statement the app holds is read. A row naming a file
            # anywhere else is one the rename leaves alone, and so is its date.
            if date == rec["date"] and renaming.held_row(row, folders) is not None:
                text = read_text(Path(path))
                printed = site.printed_statement_date(text, date)
                if printed:
                    row["Document Date"] = date = printed
                elif (row.get("Processing Status") or "").strip() != "Needs Manual Review":
                    verdict = site.statement_verdict(text, date, months)
                    if verdict in _DOUBTS:
                        self.doubts.append((Path(path).name, verdict))
            if date and date != rec["date"]:
                copy = "dated by statement:%s:%s" % (date, rec["title"])
                copies[copy] = dict(rec, date=date)
                if rec["title"] in named_by:
                    stand_ins[copy] = named_by[rec["title"]]
        self.index_csv = _Ledger(app.index_csv, rows)
        data = dict(getattr(app.discovery, "data", None) or {})
        data.update(copies)
        self.discovery = _Records(data, stand_ins)


class App:
    _journal = None
    _requests = None
    # Set when discovery passed over a statements page or a year it could
    # not open, so the run goes on with what it read and stops at its end
    # rather than finish (_stop_if_cut_short).
    _list_cut_short = False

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
        for store in (self.progress, self.discovery):
            if migrate_legacy_keys(store.data):
                store.save(backup=True)
        self.index_csv = CsvFile(self.paths.document_index_csv,
                                 DOCUMENT_INDEX_COLUMNS, self.paths.backups, once=True)
        self.rules = doc_types.load_rules()

        self._pw = None
        self._browser = None
        self._context = None
        self._work_page = None
        self._cdp_mode = False
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "discovered": 0, "statements": 0, "tax_documents": 0,
            "insurance_documents": 0,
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
            # Reuse the person's own tab on Newrez's site, the page they left
            # open for this. With none open, a tab of this run's own is
            # opened, never a tab of another site, since the session is a
            # cookie a new tab shares (tabs.new_tab). Matched on the parsed
            # host, never a substring, since "provider.com" in an address also
            # matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            dom = [p for p in live if site.is_safe_url(p.url or "")]
            self._work_page = tabs.pick(ctx, dom,
                                        site.looks_signed_out, self.config.get("cdp_url"))
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # A real Edge or Chrome attached over CDP saves a download itself,
        # into its own Downloads folder, and Playwright never sees it. So
        # the browser is pointed at a folder under the output and the site
        # layer watches that folder after every click, alongside the
        # download event, PDF response and new tab it already catches.
        self._dl_dir = Path(self.config["output_dir"]) / ".newrez-downloads"
        site.set_download_dir(self._work_page, self._dl_dir)
        # A file here that is an exact copy of a document in the archive
        # is one the browser was left holding, and goes. Nothing else is
        # touched (capture.clear_archived_copies).
        capture.clear_archived_copies(
            self._dl_dir, [r.get("pdf_path") for r in self.progress.data.values()
                 if isinstance(r, dict)])
        self.requests
        return self._work_page

    def close(self):
        try:
            if self._cdp_mode:
                # Never close the user's own signed-in tab; just detach.
                pass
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
            print("\n!! Newrez appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
            site.goto_documents(page)

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in; the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9257")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        # A real Edge or Chrome first, since Newrez's portal is happiest in a real browser.
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in Newrez browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Newrez shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything Newrez asks there yourself. If it shows your account, open")
            print("your Documents/Statements page in it, then run --diagnose.")
        self.close()

    def _in_scope(self, doc: Document) -> bool:
        a = self.args
        if not doc_types.wanted(doc.category, self.config):
            return False
        if a.type and doc.category.lower() != a.type.lower():
            return False
        if a.year and not (doc.date or "").startswith(str(a.year)):
            return False
        # Hard floor: never process documents before the configured start date.
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not doc.date or doc.date < floor):
            return False
        if a.end_date and (not doc.date or doc.date > a.end_date):
            return False
        return True

    def _record_raw(self, r, tax_year: str = "") -> int:
        """Turn one scraped row into a discovery record. Returns 1 if new."""
        if doc_types.should_skip(r.title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(
            r.title, self.rules)
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        if r.date_text:
            date, period = site.parse_period_date(r.date_text)
        elif tax_year:
            # Tax-table rows carry no date; file them at the tax year end.
            date, period = f"{tax_year}-12-31", f"Tax Year {tax_year}"
        else:
            date, period = site.parse_period_date(r.text or r.title)
        # Keep the account in the summary so files stay distinguishable
        # (several accounts produce the same form in the same year).
        acct = (r.account or "").strip()
        full_summary = f"{summary} {acct}".strip() if acct else summary
        doc = Document(title=r.title, category=category, summary=full_summary,
                       date=date or "", period=period, href=r.href,
                       row_index=r.row_index, confidence=confidence,
                       date_text=getattr(r, "date_text", ""))
        doc.account = acct
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        self.discovery.update(doc.key, {"row_index": r.row_index,
                                        "href": r.href}, save=False)
        return 0

    def _record_rawdoc(self, r, source_url: str) -> int:
        """Record one scraped document (a RawDoc) from a Newrez page.
        Returns 1 if new."""
        title = re.sub(r"\s+", " ", (r.title or "")).strip()
        if not title:
            return 0
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        date = (r.date_text or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            date, _ = site.parse_period_date(title)
            date = date or ""
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        doc = Document(title=title, category=category, summary=summary,
                       date=date, confidence=confidence, source_url=source_url)
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        # refresh which page the doc's download link lives on
        self.discovery.update(doc.key, {"source_url": source_url}, save=False)
        return 0

    def cmd_discover(self, quiet: bool = False, finish: bool = True) -> int:
        # A list read only in part (passed_over) keeps the documents it
        # found, and Pilot and Run All go on with them, but the run stops at
        # its end rather than finish. With finish=False the caller does that
        # once it has used them.
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        n_new = 0
        # Open the documents page and read the date from every control that
        # fetches a statement or a tax document.
        if not site.goto_documents(page):
            self.check_session(page)
            site.goto_documents(page)
        self.check_session(page)
        walk: dict = {}
        docs = site.collect_download_docs(page, walk)
        for r in docs:
            n_new += self._record_rawdoc(r, site.BILLING_URL)
        self.discovery.save()
        log.info("documents page: %d documents, %d new", len(docs), n_new)
        # Which years each statements page's year picker offered and how
        # many documents each gave, in numbers and fixed words, for a
        # tester to copy into the issue. The journal reaches the failure
        # file, which is attached in public, so it keeps each year's place
        # in the picker and never the year, since the count in each year
        # says when the loan began (#38).
        for line in site.year_walk_lines(walk):
            log.info(line)
        try:
            self.journal.result("looked for the year pickers", **site.year_walk_facts(walk))
        except Exception:
            pass
        passed_over = list(getattr(docs, "passed_over", ()))
        if passed_over:
            # A statements page that would not open, or a year the picker
            # offered that would not take, is a part of the list missing,
            # so the list is not noted whole, and the run goes on with what
            # it read and stops at its end rather than finish.
            self._list_cut_short = True
            log.info("Newrez: the list was not read through the %s", " and the ".join(passed_over))
            print("\n  Newrez's document list was not read whole, since a statements page or")
            print("  a year on it could not be opened. What was read is kept, and this run")
            print("  stops at its end rather than finish. The next run reads the list again.")
            self.write_failure("read the document list", "some of the list could not be read")

        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing). A list read
        # in part is not, and the listing stays one that stopped.
        if not self._list_cut_short:
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)

        if not quiet:
            docs = [Document.from_dict(v) for v in self.discovery.data.values()]
            print("\nDiscovery %s. Documents known: %d"
                  % ("read part of the document list" if self._list_cut_short else "complete",
                     len(docs)))
            by_cat = {}
            for d in docs:
                by_cat.setdefault(d.category, []).append(d)
            for cat, group in sorted(by_cat.items()):
                years = {}
                for d in group:
                    y = (d.date or "?")[:4]
                    years[y] = years.get(y, 0) + 1
                spread = ", ".join(f"{y}: {c}" for y, c in sorted(years.items(), reverse=True))
                print(f"  {cat}: {len(group)}  ({spread})")
            dates = sorted(d.date for d in docs if d.date)
            if dates:
                print(f"  Date range: {dates[0]} .. {dates[-1]}")
            if self.stats["skipped_out_of_scope"]:
                print(f"  Skipped as out of scope: {self.stats['skipped_out_of_scope']}")
        if finish:
            self._stop_if_cut_short()
        return n_new

    def _stop_if_cut_short(self) -> None:
        """A run that did not read the whole document list did not finish,
        and must not read as a clean one. Once it has used what came, it
        leaves on SystemExit the way a run leaves on a sign-out, which the
        panel reports as a run that stopped."""
        if self._list_cut_short:
            print("\nNot all of Newrez's document list was read, so this run stops here")
            print("rather than finish. Everything it saved is kept. Run it again later to")
            print("read the rest.")
            raise SystemExit(0)

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        return docs[:limit] if limit else docs

    def _already_done(self, doc: Document) -> bool:
        """Skip documents already handled. A document that was successfully
        downloaded once is done FOR GOOD - it is not re-downloaded even if you
        later delete the PDF (e.g. after importing it into paperless-ngx). Use
        --redownload to override and fetch everything in scope again."""
        if getattr(self.args, "redownload", False):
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
        # a review copy counts only if its PDF is still present and valid;
        # a quarantined / failed one should be retried.
        if state == State.NEEDS_MANUAL_REVIEW.value:
            p = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(p, self.config["min_pdf_bytes"])
        return False

    # -- processing --------------------------------------------------------

    def _on_its_site(self):
        """The tab the next document is taken in, on Newrez's own site and
        never a tab of another site. Newrez keeps its session in a cookie a
        new tab shares, so with no tab of the person's on the site the
        documents page is opened in a tab of this run's own
        (tabs.on_its_site)."""
        return tabs.on_its_site(self, site.is_safe_url, "Newrez",
                                self._open_documents)

    def _open_documents(self, page):
        """Newrez's documents page, opened by its address the way discovery
        opens it."""
        if not site.goto_documents(page):
            self.check_session(page)
            site.goto_documents(page)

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
            except Exception as e:
                log.error("Document download failed: %s", type(e).__name__)
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
            self._delay()

    def download_one(self, page, doc: Document, filename: str):
        """Save one document. The site layer fetches the row's PDF link from
        inside the page when there is one, and otherwise clicks the row's
        own control and catches what arrives."""
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # The last of the document id, used only if the name is taken.
        # Two documents on one day used to differ by " (2)", which says
        # nothing about which is which and moves between them when a file
        # is deleted (#49, and the same complaint on #43).
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=(doc.document_id or "")[-6:])
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        # Open the documents page and let the site layer find and fetch this one.
        if not site.goto_documents(page):
            self.check_session(page)
            site.goto_documents(page)
        trace: list = []
        saved = site.download_bill(page, self._dl_dir, doc.date, out_path,
                                   title=doc.title, trace=trace)
        # A capture that failed must not leave a convincing empty file behind.
        # A ZIP the capture took stays, for the branch below that opens it.
        if out_path.exists() and not (saved and receipt_pdf.is_zip(out_path)) and (
                out_path.stat().st_size == 0 or out_path.read_bytes()[:5] != b"%PDF-"):
            receipt_pdf.remove_unkept(out_path)
            saved = False
        if not saved:
            attempt = self.paths.diagnostics / "download-attempt.json"
            write_shaped(attempt, {
                "timestamp": now_iso(), "date": doc.date,
                "landed_on": site.redact(page.url or ""),
                "responses": trace[:80]}, words_for('Newrez', site))
            print(f"  What the site answered is in {attempt}, attach it to the issue.")
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render',
                               capture=site.capture_facts(trace))
            self.stats["failed"] += 1
            print("  Could not capture this document. Nothing was saved, and the next run tries it again.")
            return

        # Some tax forms arrive as a ZIP holding the PDF. One PDF and nothing
        # else is the document. Anything more is kept whole for a person to
        # open, since which file is this document cannot be told
        # (receipt_pdf.open_zip).
        if receipt_pdf.is_zip(out_path):
            opened = receipt_pdf.open_zip(out_path, self.paths.manual_review)
            if opened.pdf is None:
                self._record(doc, State.NEEDS_MANUAL_REVIEW, notes=opened.reason)
                self._write_row(doc, "Archive kept for review", "Needs Manual Review")
                self.write_failure('open the downloaded archive', opened.failure)
                self.stats["manual_review"] += 1
                print(f"  !! {opened.reason}. Marked for manual review.")
                return
            out_path = opened.pdf
            log.info("Opened the ZIP for %s", doc.title)

        doc.pdf_path, doc.pdf_filename = str(out_path), out_path.name
        self._record(doc, State.PDF_SAVED)

        result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"])
        if not result.ok:
            self.stats["validation_failures"] += 1
            quarantine = unique_path(self.paths.manual_review, out_path.name,
                                     self.config["max_path_length"])
            try:
                quarantine = receipt_pdf.move_to_review(
                    out_path, quarantine, self.config["max_path_length"])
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

        if doc.category == doc_types.STATEMENT:
            text = receipt_pdf.pdf_text(out_path)
            verdict = site.statement_verdict(text, doc.date, self._statement_months())
            if verdict in ("another row", "a tax form"):
                self._refuse_another_rows_statement(doc, out_path, trace, verdict)
                return
            if verdict in ("another month", "unclear"):
                said = _UNCLEAR if verdict == "unclear" else _NOT_CONFIRMED
                doc.notes = (doc.notes + "; " if doc.notes else "") + said
                print("  !! " + said)
            out_path = self._dated_by_statement(doc, out_path, text)
        doc.pdf_path, doc.pdf_filename = str(out_path), out_path.name
        doc.pdf_size, doc.pdf_pages = result.size_bytes, result.page_count
        doc.downloaded_ok = True   # done for good, even if the file is deleted later
        self._record(doc, State.COMPLETED)
        self.journal.checkpoint('a document is saved')
        # How long after the click it landed and in which wait, so a run
        # that saves some and not others shows how close the good ones
        # came to giving up (#38). The core's checkpoint takes no facts,
        # so they go on the line after it.
        self.journal.result('saved the document', **site.landing_facts(trace))
        self._write_row(doc, "Downloaded", "Completed")
        self.stats["new_files"].append(str(out_path))
        if doc.date:
            self.stats["dates"].append(doc.date)
        if doc.category == doc_types.TAX:
            self.stats["tax_documents"] += 1
        elif doc.category == doc_types.INSURANCE:
            self.stats["insurance_documents"] += 1
        elif doc.category == doc_types.STATEMENT:
            self.stats["statements"] += 1
        else:
            self.stats["other"] += 1
        print(f"  Saved: {out_path.name}")

    def _statement_months(self) -> set:
        """YYYY-MM of every statement on the list, from what discovery and
        earlier runs recorded."""
        return _statement_months(self.progress, self.discovery)

    def _refuse_another_rows_statement(self, doc: Document, out_path: Path, trace,
                                       verdict: str = "another row") -> None:
        """A statement dated in the month of another statement on the list
        is not saved under this one's name, and nor is a Form 1098.

        That is what a download the capture before gave up on looks like
        when it arrives during this capture (#38). The file goes to Manual
        Review, where it can be opened, and this statement stays undone, so
        the next Pilot or Resume asks for it again."""
        tax_form = verdict == "a tax form"
        said = _A_TAX_FORM if tax_form else _ANOTHER_ROW
        quarantine = unique_path(self.paths.manual_review, out_path.name,
                                 self.config["max_path_length"])
        try:
            quarantine = receipt_pdf.move_to_review(
                out_path, quarantine, self.config["max_path_length"])
        except OSError as e:
            log.info("could not move the document to manual review: %s", type(e).__name__)
            try:
                receipt_pdf.remove_unkept(out_path)
            except OSError:
                pass
            quarantine = None
        doc.pdf_path = str(quarantine) if quarantine else ""
        doc.pdf_filename = quarantine.name if quarantine else ""
        doc.notes = (doc.notes + "; " if doc.notes else "") + said
        self._write_row(doc, "A Form 1098, not a statement" if tax_form else "Dated in another month",
                        "Needs Manual Review")
        # The record keeps no path, so the file in Manual Review does not
        # count as this statement and the next run asks for it again.
        doc.pdf_path = doc.pdf_filename = ""
        self._record(doc, State.NEEDS_MANUAL_REVIEW)
        capture = site.capture_facts(trace)
        capture["statement_check"] = "a tax form" if tax_form else "another row"
        self.write_failure('check the saved statement',
                           'the statement is a tax form' if tax_form
                           else 'the statement is dated in another month',
                           capture=capture)
        self.stats["manual_review"] += 1
        print("  !! " + said)

    def _dated_by_statement(self, doc: Document, out_path: Path, text: str = None) -> Path:
        """Name a saved statement for the date printed on it.

        The list dates each row by a month and a year, so the file is saved
        under the last day of that month first. The statement prints its
        own date, and once that is read the file takes it. A statement that
        prints no date inside its row's month keeps the month's name (#38)."""
        if doc.category != doc_types.STATEMENT:
            return out_path
        if text is None:
            text = receipt_pdf.pdf_text(out_path)
        printed = site.printed_statement_date(text, doc.date)
        if not printed or printed == doc.date:
            return out_path
        name = build_pdf_filename(printed, doc.summary, "", record=doc)
        # Filed from the folder its kind routes to, as download_one filed it,
        # so a naming pattern's folders, a year's among them, follow the date
        # the statement prints (#101).
        try:
            target = refile(out_path, self.paths.folder_for(doc.category), name,
                            self.config["max_path_length"])
        except OSError as e:
            log.info("kept the month's name: %s", type(e).__name__)
            return out_path
        doc.statement_date = printed
        return target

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
            # The date the file is named for, which is what Rename reads.
            "Document Date": doc.statement_date or doc.date,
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
        self.cmd_discover(finish=False)
        docs = self._select(limit=self.config.get("pilot_count", 5))
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            self._stop_if_cut_short()
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._pilot_report(docs)
        self._stop_if_cut_short()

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
                problems.append(f"{d.key}: {saved_copy.tried(self, d.key)}")
            if state != State.COMPLETED.value:
                problems.append(f"{d.key}: {state} - {rec.get('notes', '')}")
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
        if mode_name == "all" and not self.args.yes:
            scope = ", ".join(self.config.get("document_types", []))
            print(f"This downloads ALL available Newrez documents ({scope}).")
            print("Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        self.cmd_discover(finish=False)
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._stop_if_cut_short()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # Resume reads no list of its own. With nothing listed, or after a
        # run that stopped before it had the whole list, it says so and stops
        # as a run that stopped, rather than call the run finished
        # (paperpull_core.listing).
        docs, waiting = listing.resume_batch(self)
        listing.resume(self, docs, lambda left: self.process(left, dry_run=self.args.dry_run), waiting=waiting)


    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.

        A naming scheme improves and the files on disk keep the old one.
        Nothing about them needs fetching, only their names are wrong, so
        nothing is asked of the provider here (#43, #49). A preview
        unless --apply is given.

        A statement saved before its printed date was read is read now,
        from the file already on disk, so it takes that date too (#38).
        One whose own date is in some other month keeps its name and is
        named here, so it can be opened and checked."""
        self.stats["mode"] = "rename"
        view = _DatedByStatement(self)
        renaming.run_for(view, apply_changes=bool(getattr(self.args, "apply", False)))
        if view.doubts:
            print("")
            print("Open these and check that the month inside matches the month in the name.")
            for name, verdict in view.doubts:
                print("  !! %s, %s. It keeps its name." % (name, _DOUBTS[verdict]))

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
                      postmortem: dict = None, capture: dict = None,
                      extra: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke.

        `extra` holds only our own words, counts, yes or no, and words that
        went through the word list, such as what covered a control."""
        if self.stats.get("failure_files"):
            return
        extra = dict(extra or {})
        if postmortem:
            extra["postmortem"] = postmortem
        # What the capture did, as steps and counts from
        # site.capture_facts, so this file answers what the click did
        # without download-attempt.json beside it (#38).
        if capture:
            extra["capture"] = capture
        extra = extra or None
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
            provider='Newrez', text=text, extra=extra)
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
            provider='Newrez',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        """Survey the documents page and write a file a tester can attach to
        the GitHub issue. No screenshot, digit runs masked, JSON bodies as
        shape only. Nothing is downloaded and nothing but a documents link is
        followed."""
        self.stats["mode"] = "diagnose"
        words = words_for('Newrez', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso(), "unverified": True,
                "note": Fixed("Newrez app built without an account. This survey is what "
                              "the maintainer repairs the site layer against.")}
        year_lines = []
        stopped = None
        try:
            try:
                found = site.goto_documents(page)
            except pressing.Stop as stop:
                # The page would not open, and nothing past the stop was
                # pressed. What the window shows is surveyed all the same,
                # and no link on it is followed.
                stopped = stop
                found = False
                info["stopped"] = {"step": stop.step, "reason": stop.reason, "facts": stop.facts}
            info["documents_page_found"] = found
            info["documents_page_opened"] = bool(found)
            tab.sure()
            info["landed_on"] = site.redact(page.url)
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
            site.set_private_words([self.config.get("owner", "")])
            info["survey"] = site.survey(page, max_follow=0 if stopped is not None else 6)
            if found:
                site.expand_all(page)
                site.scroll_full_page(page)
            info["row_counts"] = {}
            for name, sel in [("doc_row", site.FALLBACK["doc_row"]),
                              ("table rows", "table tbody tr"),
                              ("pdf links", "a[href*='.pdf']"),
                              ("download attrs", "a[download]")]:
                try:
                    info["row_counts"][name] = page.locator(sel).count()
                except Exception as e:
                    info["row_counts"][name] = f"ERR {e}"
            walk: dict = {}
            found_docs = site.collect_download_docs(page, walk) if found else []
            info["documents_recognized"] = [{"date": b.date_text, "kind": b.kind, "has_pdf_link": bool(b.href)}
                                            for b in found_docs[:40]]
            # The file is attached in public like the failure file, so it
            # takes the same facts, each year as its place in the picker.
            # The walk itself held each year as a number, and a number
            # leaves the word list as it is.
            info["year_pickers"] = site.year_walk_facts(walk)
            year_lines = site.year_walk_lines(walk)
            # Printed whole below, years included, as the console line has
            # always been. The file holds them as plain lines, which leave
            # as shapes.
            info["year_picker_lines"] = [str(line) for line in year_lines]
            docs = site.collect_documents(page)
            info["rows_collected"] = len(docs)
            info["samples"] = []
            for d in docs[:12]:
                cat, summ, conf = doc_types.classify_document(d.title, self.rules)
                date, period = site.parse_period_date(d.text or d.title)
                info["samples"].append({
                    "title": d.title[:90], "href": (d.href or "")[:100],
                    "text": (d.text or "").replace("\n", " | ")[:160],
                    "category": cat, "summary": summ, "date": date, "period": period})
        except pressing.Stop as stop:
            # A press past the documents page it would not make ends the
            # look there, and the file still says what was seen and why it
            # stopped.
            stopped = stop
            info["stopped"] = {"step": stop.step, "reason": stop.reason, "facts": stop.facts}
        except Exception as e:
            info["error"] = str(e)[:300]
        self._diagnose_stopped = stopped
        out = self.paths.diagnostics / "diagnose-documents.json"
        tab.keep(info)
        write_shaped(out, info, words)
        if stopped is not None:
            # The stop's own words, as a run says them (pressing.say).
            pressing.say(stopped)
        print(f"Wrote {out}")
        print("  That is the detailed file, for repairing this provider. Any word")
        print("  in it that is not on PaperPull's fixed list is written as its")
        print("  shape, a for a letter and 9 for a digit, so it can be attached")
        print("  too. Read it through first.")
        print(f"Documents page found: {shape_tree(info.get('documents_page_found', '?'), words)}, "
              f"documents recognized: {len(info.get('documents_recognized', []))}, "
              f"rows: {shape_tree(info.get('rows_collected', '?'), words)}")
        # Numbers and fixed words only, safe to copy into the issue (#38).
        # Each line is Fixed, a sentence of ours that shape_tree keeps
        # whole, and anything else here would leave as its shape.
        for line in year_lines:
            print(shape_tree(line, words))
        print("Look through that file for anything you would not want public,")
        print("then attach it to the Newrez issue on GitHub. No screenshot was taken.")

    # -- summary -----------------------------------------------------------

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written or repaired to take the same one. Downloads nothing, and
        captures no keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Newrez',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Newrez Documents - run summary",
            "=" * 40,
            f"Run start:                 {s['started']}",
            f"Run end:                   {s['ended']}",
            f"Mode:                      {s['mode'] or '(none)'}",
            f"Documents known:           {s['discovered']}",
            f"NEW files this run:        {len(new_files)}",
            f"Statements downloaded:     {s['statements']}",
            f"Tax documents downloaded:  {s['tax_documents']}",
            f"Insurance docs downloaded: {s['insurance_documents']}",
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
        description="Local supervised Newrez document downloader (read-only)")
    for name, help_text in [
            ("login", "verify connection to your signed-in browser"),
            ("discover", "list available documents; writes discovery.json"),
            ("pilot", "download the 5 newest in-scope documents, then stop"),
            ("all", "download everything in scope (asks for confirmation)"),
            ("resume", "continue an interrupted run"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "dump the Documents page structure (no downloads)"),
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
    ap.add_argument("--type", help="Statement or 'Tax Document'")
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
    except pressing.Stop as stop:
        # A press it would not make stops the run here, with the reason said
        # and the failure file written.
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
