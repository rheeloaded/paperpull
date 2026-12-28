"""Wealthfront statement & tax-document downloader (local, supervised).

Usage:
    python wealthfront_docs.py --login       verify connection to your browser
    python wealthfront_docs.py --discover    list available documents
    python wealthfront_docs.py --pilot       download the 5 newest, then stop
    python wealthfront_docs.py --all         download everything in scope
    python wealthfront_docs.py --resume      continue an interrupted run
    python wealthfront_docs.py --verify      re-validate every saved PDF
    python wealthfront_docs.py --diagnose    dump page structure (no downloads)
    python wealthfront_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"

READ-ONLY: this tool only reads the Documents area and downloads PDFs that
Wealthfront already generated. It never transfers funds, trades, rebalances,
or changes any account setting. Everything stays on this machine; nothing is
sent to any external service.
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import failure
from paperpull_core import tabs
from paperpull_core import listing
from paperpull_core import not_shown
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          after_sign_in, lists_what_it_saved, not_signed_in, report_run_result,
                                          under_panel)

import argparse
import logging
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import wealthfront_site as site
from paperpull_core.models import State
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from paperpull_core.closing_tabs import close_tab
log = logging.getLogger("wealthfront_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}

# What a run notes when it finds no safe download control for a row. Up to
# 0.61.0 it was written with No Receipt Available, which is final, so the
# document was never asked for again (#152). A record an older version left
# so is asked for again, by paperpull_core.not_shown.asked_again, which
# holds these words, so a history moved to another computer carries the
# note too (tools/migrate.py).
NO_CONTROL = "No safe download control found for this row"

# The endings a form set's other files keep as Wealthfront names them. The
# name comes from the answer, and an ending can be anything, while a file
# the app saves may carry no mark that it came from the web, so a .command
# on a Mac or a .bat on Windows could run on a double click with no
# warning. Any other file is filed by its bytes, a PDF as a .pdf and a ZIP
# as a .zip. Anything else is set aside in Manual Review under HELD, an
# ending nothing opens, never deleted, and the record says how many were.
COMPANION_ENDINGS = (".pdf", ".xls", ".xlsx", ".csv", ".zip", ".txt")
HELD = ".held"


def _starts_as_pdf(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(receipt_pdf.PDF_MAGIC)) == receipt_pdf.PDF_MAGIC
    except OSError:
        return False


def _held_name(stem: str, ext: str) -> str:
    """A set-aside file's name, with the ending the site gave it as a plain
    word, so a person can tell what it claimed to be."""
    word = re.sub(r"[^a-z0-9]", "", ext.lower())[:12]
    return f"{stem} {word}{HELD}" if word else stem + HELD


def _set_aside_note(count: int) -> str:
    what, which = ("1 file", "it") if count == 1 else ("%d files" % count, "each")
    return ("%s of the form set kept in Manual Review, since %s was neither a PDF nor a "
            "spreadsheet, CSV, text or ZIP file" % (what, which))


def _no_statement_yet(seen: str, shows: str) -> None:
    """What a run that read no statement says as it stops, on an account
    that has never listed one.

    Wealthfront shows a new account no statement until it posts the first
    one. No page from such an account has been seen, so nothing this app
    reads tells it apart from a page still drawing, and the run stops as a
    page still drawing must. Such an account stops on every run until its
    first statement, so it is told that, and what to do when the page does
    show one. A page from an account with none, its own words where the
    list would be, is what it would take to tell the two apart."""
    report = ("press Make the report (More, then Get help)" if under_panel()
              else "run paperpull wealthfront diagnose")
    print(f"{seen}, as on a new account before Wealthfront posts its first statement.")
    print("A new account stops here on every run until then, since a page still drawing")
    print("looks the same, and nothing needs fixing. The first run after the statement is")
    print("posted reads it. If Wealthfront's Documents page in the browser window does")
    print(f"show {shows}, run it again. If it stops here again, {report}")
    print("and attach the survey file it saves to the Wealthfront issue on GitHub.")


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Wealthfront document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="", **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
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
        self.invoices = kw.get("invoices", None)
        # Sticky "was successfully downloaded at least once" marker. Once set,
        # the document is never re-downloaded even if you delete the PDF (e.g.
        # after importing it into paperless-ngx).
        self.downloaded_ok = kw.get("downloaded_ok", False)

    @property
    def key(self) -> str:
        """Stable identity: category + date + title. Wealthfront documents
        expose no public id, so the displayed title plus its period is what
        uniquely identifies one."""
        return f"{self.category}:{self.date}:{sanitize_component(self.title)[:80]}"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


class App:
    _journal = None
    _requests = None
    # Set when the list's walk passed over a tax year its dropdown offered,
    # so the run goes on with what it read and stops at its end rather
    # than finish (_stop_if_cut_short).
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
        self._work_page = ctx.new_page() if self._cdp_mode else (
            ctx.pages[0] if ctx.pages else ctx.new_page())
        self.requests
        return self._work_page

    def close(self):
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
            print("\n!! Wealthfront appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9224")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=False,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in Wealthfront browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Wealthfront shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything Wealthfront asks there yourself. If it shows your account,")
            print("open your Documents/Statements page in it, then run --diagnose.")
        self.close()

    def _in_scope(self, doc: Document) -> bool:
        a = self.args
        if not doc_types.wanted(doc.category, self.config):
            return False
        if a.type and doc.category.lower() != a.type.lower():
            return False
        if a.year and not (doc.date or "").startswith(str(a.year)):
            return False
        # Hard floor: never process documents before the configured start date
        # (an archive that already holds the older years never re-fetches them).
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
                       row_index=r.row_index, confidence=confidence)
        doc.account = acct
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        self.discovery.update(doc.key, {"row_index": r.row_index,
                                        "href": r.href}, save=False)
        return 0

    def cmd_discover(self, quiet: bool = False, finish: bool = True) -> int:
        # A list read only in part (a tax year passed over) keeps the
        # documents it found, and Pilot and Run All go on with them, but the
        # run stops at its end rather than finish. With finish=False the
        # caller does that once it has used them.
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        if not site.goto_documents(page):
            self.check_session(page)
            if not site.goto_documents(page):
                self.write_failure("open the document list", "the documents page would not open")
                print("Could not open the Documents page.")
                # Nothing was listed, so this run stops here rather than finish
                # clean, as a Resume after it does (paperpull_core.listing).
                # The page counts as open only once it shows a document, so an
                # account with none yet stops here until one is posted, and is
                # told why. One that has listed a statement before, or wants
                # none, is told what it was told before.
                if self._no_statement_listed():
                    _no_statement_yet("It showed no document", "a document")
                else:
                    print("Run --diagnose.")
                    print("If it shows no documents yet, there is nothing to download")
                    print("until the first one is posted.")
                raise SystemExit(0)
        self.check_session(page)
        site.scroll_full_page(page)
        n_new = 0
        passed_over = False
        pager_stopped = False

        # --- Tax documents: one table per "Tax Year: YYYY" tab -------------
        if doc_types.wanted(doc_types.TAX, self.config):
            years = site.get_tax_years(page)
            # A year the dropdown offered and would not take is a year of
            # the list not read. Years read from the page's text may be any
            # it prints, so one of those is left as it always was, and so is
            # an option worded otherwise than select_tax_year chooses by.
            offered = getattr(years, "offered", frozenset())
            years = list(years) or [""]
            log.info("Tax years offered: %s", years)
            keep = scope.period_filter(self.args, self.config)
            if keep is not None:
                wanted = [y for y in years if keep(y)]
                if len(wanted) < len(years):
                    log.info("skipping %d tax year(s) outside the run's scope",
                             len(years) - len(wanted))
                years = wanted or [""]
            for year in years:
                if year and not site.select_tax_year(page, year):
                    log.info("Could not select tax year %s", year)
                    if year in offered:
                        passed_over = True
                    continue
                site.scroll_full_page(page, rounds=2)
                for r in site.collect_documents(page):
                    if r.kind == "tax":
                        n_new += self._record_raw(r, tax_year=year)
                self.discovery.save()

        # --- Statements: use the document-type filter, then page back ------
        if doc_types.wanted(doc_types.STATEMENT, self.config):
            for label in ("Statements", "Quarterly Statements"):
                if not site.set_document_type(page, label):
                    log.info("Could not set document-type filter to %r", label)
                    # Quarterly Statements is on the dropdown only for an
                    # account that has them, so a dropdown read whole that
                    # lists other kinds and not that one leaves nothing out
                    # (site.has_no_kind). A dropdown not read, one that
                    # lists no kind yet, the kind listed and turned off,
                    # and any other refusal are a part of the list not read.
                    if not (label == "Quarterly Statements"
                            and site.has_no_kind(page, label)):
                        passed_over = True
                    continue
                log.info("Document type filter set to %r", label)
                shown = 0
                for _ in range(200):  # generous page cap
                    site.scroll_full_page(page, rounds=2)
                    rows = [r for r in site.collect_documents(page)
                            if r.kind == "dated"]
                    # A kind chosen shows its first page some time after,
                    # so an empty first page is asked again before it is
                    # taken for none.
                    for _ in range(0 if shown else 3):
                        if rows:
                            break
                        page.wait_for_timeout(2000)
                        rows = [r for r in site.collect_documents(page)
                                if r.kind == "dated"]
                    if not rows:
                        if shown:
                            pager_stopped = True
                        break
                    shown += len(rows)
                    before = n_new
                    for r in rows:
                        n_new += self._record_raw(r)
                    self.discovery.save()
                    log.info("%s page: %d rows (%d new)", label, len(rows),
                             n_new - before)
                    older = site.go_older(page)
                    if older is None:
                        pager_stopped = True
                    if not older:
                        break
                    self._delay(0.4)
                else:
                    pager_stopped = True
                if not shown:
                    # Every account has statements, and Quarterly Statements
                    # is offered only to one that has them, so a kind chosen
                    # that shows none was not read, whatever the dropdown
                    # said. A run that read no statements never ends clean.
                    log.info("Document type %r showed no statement once chosen", label)
                    passed_over = True

        self._list_cut_short = passed_over
        if passed_over:
            # A tax year or a kind of statement passed over, or a kind that
            # showed nothing once chosen, is a part of the list missing, so
            # the list is not noted whole, and the run goes on with what it
            # read and stops at its end rather than finish.
            print("\n  Wealthfront's document list was not read whole, since a tax year or a")
            print("  kind of statement could not be chosen in its dropdown, or showed no")
            print("  statement once chosen. What was read is kept, and this run stops at its")
            print("  end rather than finish. The next run reads the list again.")
            self.write_failure("read the document list", "some of the list could not be chosen")
        self.discovery.save()
        if pager_stopped:
            print("\n!! The Wealthfront statement list could not be paged through.")
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing). A list read
        # in part is not, and the listing stays one that stopped.
        partial = passed_over or pager_stopped
        if partial:
            listing.read_partial(self, finish=False)
        else:
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)

        if not quiet:
            docs = [Document.from_dict(v) for v in self.discovery.data.values()]
            print("\nDiscovery %s. Documents known: %d"
                  % ("read part of the document list" if partial else "complete",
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
        and must not read as a clean one. Explain a missing kind or year
        before reporting the list stop."""
        if self._list_cut_short:
            print("\nNot all of Wealthfront's document list was read, so this run stops here")
            print("rather than finish. Everything it saved is kept.")
            # An account that has never listed a statement listed none this
            # time either, as a new account's runs do until its first. It
            # still stops, since a page still drawing looks the same.
            if self._no_statement_listed():
                _no_statement_yet("No statement showed", "a statement")
            else:
                print("Run it again later to read the rest.")
        listing.finish_partial(self)

    def _no_statement_listed(self) -> bool:
        """Whether this account wants statements and no run has listed or
        saved one, as on a new account. Its records keep every document any
        run listed or saved, and a history moved from another computer
        brings the saved ones, so one that has a statement among them is no
        new account, and its page showing none now is a page that did not
        draw. A history moved with --minimal carries no category, so until a
        run lists a statement again such an account is told what a new one
        is. This chooses only what the stop says, never whether it stops."""
        if not doc_types.wanted(doc_types.STATEMENT, self.config):
            return False
        return not any(isinstance(rec, dict) and rec.get("category") == doc_types.STATEMENT
                       for store in (self.discovery, self.progress)
                       for rec in store.data.values())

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
        if not_shown.asked_again(rec):
            return False
        state = rec.get("state")
        if state in (State.COMPLETED.value, State.PDF_VERIFIED.value,
                     State.NO_RECEIPT_AVAILABLE.value, State.CANCELED.value):
            return True
        if state == State.NEEDS_MANUAL_REVIEW.value:
            p = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(p, self.config["min_pdf_bytes"])
        return False

    # -- processing --------------------------------------------------------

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
            # The tab is asked for here, past a dry run's continue, so a dry
            # run of Resume, which reads no list, never reaches for the
            # browser. It is still asked for before the journal first notes
            # a document, which takes the tab the run works in.
            page = self.page()
            # Which document the run is on, so a failure file says how far
            # it got and whether it ever reached a second one.
            try:
                self.journal.op("next_item" if i > 1 else "open_item",
                                "take a document", ordinal=i)
            except Exception:
                pass
            try:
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
        """Download one document PDF straight to its final path.

        Dated documents (statements) expose a direct document URL, which is
        the most reliable route. Tax-table rows have only a Download button,
        so that row is re-found by its account + form text (row indexes shift
        whenever a filter or page changes).
        """
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # A form whose set of files an earlier run saved in part is taken up
        # where it was left, and read before any name is planned, since its
        # first file has the name this run would plan.
        so_far = self._form_set_so_far(doc)
        # Planned with no folder made, since a form with nothing to download
        # left the folders a naming pattern names empty.
        out_path = unique_path(folder, filename, self.config["max_path_length"], make=False)
        if out_path.name != filename and so_far is None:
            self.stats["duplicate_filenames"] += 1

        def saving_to() -> Path:
            """The path for a download that has arrived, with its folders made
            now through unique_path, as every app's are, or the folder of its
            kind when they cannot be."""
            nonlocal out_path
            out_path = unique_path(folder, filename, self.config["max_path_length"],
                                   ignoring=out_path)
            return out_path

        # Tax rows carry no href: their "Download" button opens a dialog that
        # lists the actual PDF link(s). Resolve those now.
        extra_hrefs: List[str] = []
        links: List[str] = []
        if not doc.href and doc.category == doc_types.TAX:
            if page.locator(site.FALLBACK["doc_row"]).count() == 0:
                site.goto_documents(page)
                site.scroll_full_page(page, rounds=2)
            year = (doc.date or "")[:4]
            if year:
                site.select_tax_year(page, year)
            links = site.resolve_tax_file_links(page, doc.account, doc.title)
            if links:
                doc.href = links[0]
                extra_hrefs = links[1:]
                log.info("Tax dialog gave %d file link(s) for %s / %s",
                         len(links), doc.account, doc.title)
        if so_far is not None:
            self._take_up_form_set(page, doc, so_far, links)
            return

        saved = False
        # --- preferred: direct document URL -------------------------------
        url = ""
        if doc.href:
            # The href is read off the page, or out of a record written from
            # one, and "starts with http" says nothing about where it points.
            # Everything in this app reaches Wealthfront's own hosts, so an
            # address that does not is a reason to stop rather than follow it.
            candidate = doc.href if doc.href.startswith("http") else site.BASE + doc.href
            if site.is_safe_url(candidate):
                url = candidate
            else:
                log.warning("refusing a document URL that is not on Wealthfront: %s",
                            candidate[:80])
        if url:
            try:
                with page.expect_download(timeout=45000) as dl:
                    # Navigating to a file URL makes goto() raise
                    # "Download is starting" even though the download DOES
                    # happen. Swallow that inside the block so the captured
                    # download is still read below.
                    try:
                        page.goto(url)
                    except Exception as nav_err:
                        if "download is starting" not in str(nav_err).lower():
                            log.info("navigation note: %s", type(nav_err).__name__)
                receipt_pdf.save_download(dl.value, saving_to())
                saved = True
            except Exception as e:
                log.info("Direct URL download did not fire (%s); trying the row button", type(e).__name__)

        # --- fallback: the row's own Download button ----------------------
        if not saved:
            # A failed capture must not leave a file behind. Playwright's
            # save_as creates the target before the bytes arrive, so a
            # capture that fails leaves a ZERO BYTE file with a convincing
            # statement name in the output folder, indistinguishable from a
            # real download until it is opened.
            try:
                if out_path.exists() and (out_path.stat().st_size == 0
                                          or out_path.read_bytes()[:5] != b"%PDF-"):
                    shared_folder.remove_unkept(out_path)
            except OSError:
                pass
            if page.locator(site.FALLBACK["doc_row"]).count() == 0:
                site.goto_documents(page)
                site.scroll_full_page(page)
            control = site.find_row_download(page, doc.account, doc.title)
            if control is None:
                # A row not found, or not found yet, is no proof there is
                # nothing to fetch. Recorded as No Receipt Available, which
                # is final, it was never asked for again, and it was counted
                # for a Manual Review folder that held nothing (#152). It is
                # a failure the next run tries again.
                self._record(doc, State.FAILED, notes=NO_CONTROL)
                self._write_row(doc, "No download control", State.FAILED.value)
                self.stats["failed"] += 1
                print("  No download control found. Nothing was saved, and the next run tries it again.")
                return
            try:
                with page.expect_download(timeout=45000) as dl:
                    control.click()
                download = dl.value
                receipt_pdf.save_download(download, saving_to())
                saved = True
            except Exception as e:
                log.warning("Row-button download failed: %s", type(e).__name__)
        if not saved:
            # Both attempts are spent, so anything sitting at out_path is the
            # empty shell save_as created and never filled. It must not be left
            # behind wearing a real statement's name.
            try:
                if out_path.exists() and out_path.stat().st_size == 0:
                    shared_folder.remove_unkept(out_path)
            except OSError:
                pass
            self._record(doc, State.FAILED, notes="Download did not start")
            self._write_row(doc, "Download failed", "Failed")
            self.stats["failed"] += 1
            print("  !! Download did not start - recorded as failed.")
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

        doc.pdf_size, doc.pdf_pages = result.size_bytes, result.page_count
        self.stats["new_files"].append(str(out_path))
        # A form set can include corrected versions (idx=1, ...). Save those
        # alongside the primary file so nothing is silently dropped. The
        # first is written into the record at once with the link it came
        # from, so a run stopped before the others, or one that does not
        # get them all, leaves the next run what it needs to fetch only
        # the rest (_form_set_so_far).
        if extra_hrefs:
            doc.invoices = [{"file": str(out_path), "kept": True, "link": doc.href,
                             "part": "1 of %d" % len(links)}]
            doc.set_aside = []
            self._record(doc, State.PDF_SAVED)
            lacking = self._save_companions(page, doc, out_path, links, set())
            if not self._file_form_set(doc, links, lacking):
                return
        self._completed(doc, out_path)

    def _form_set_so_far(self, doc: Document) -> Optional[dict]:
        """What an earlier run saved of this form's set of files, when it
        saved the first and not every other, or None.

        A file of the set that did not come was passed over, and the form
        was marked done for good, so the next run never asked for it. A run
        that did ask through the same code would have saved the first file
        again as "(2)", since its name is taken by then. Now the record
        lists each file saved with the dialog link it came from, and the
        next run fetches only the links whose files did not come. A file
        set aside in Manual Review came, and is not asked for again. The
        first file counts after it is deleted, the promise every download
        here makes, and a Download again takes the form whole as before.

        The lists are taken onto `doc`, so each write of this run keeps
        them. The first file, its link and the links already on file."""
        if getattr(self.args, "redownload", False):
            return None
        rec = self.progress.get(doc.key) or {}
        if rec.get("downloaded_ok") is True:
            return None

        def entries(field):
            found = rec.get(field)
            return [dict(e) for e in (found if isinstance(found, list) else ())
                    if isinstance(e, dict) and isinstance(e.get("file"), str)
                    and e["file"].strip() and isinstance(e.get("link"), str) and e["link"]]

        kept, aside = entries("invoices"), entries("set_aside")
        first = next((e for e in kept if str(e.get("part") or "").startswith("1 of ")), None)
        if first is None:
            return None
        doc.invoices, doc.set_aside = kept, aside
        doc.pdf_path, doc.pdf_filename = first["file"], Path(first["file"]).name
        doc.pdf_size, doc.pdf_pages = rec.get("pdf_size", ""), rec.get("pdf_pages", "")
        return {"first": Path(first["file"]), "link": first["link"],
                "have": {e["link"] for e in kept + aside}}

    def _take_up_form_set(self, page, doc: Document, so_far: dict, links: List[str]) -> None:
        """Fetch the files of a form's set an earlier run did not get, each
        named from the first file that run saved, beside it, whatever the
        naming pattern says now. The first is never saved again. A dialog
        that gives no link, or whose first link is not the one the first
        file came from, says nothing about which file is which, so nothing
        is saved and the form is tried again next run."""
        if not links or links[0] != so_far["link"]:
            why = ("the form's dialog gave no file" if not links else
                   "the form's dialog lists other files than when its first file was saved")
            self._record(doc, State.FAILED, notes="Not every file of the form set is saved yet, "
                                                  "%s, tried again next run" % why)
            self.stats["failed"] += 1
            print("  !! Not every file of this form is saved yet, and %s. It is tried "
                  "again next run." % why)
            return
        lacking = self._save_companions(page, doc, so_far["first"], links, so_far["have"])
        if self._file_form_set(doc, links, lacking):
            self._completed(doc, so_far["first"])

    def _save_companions(self, page, doc: Document, first: Path, links: List[str],
                         have: set) -> List[str]:
        """Save each file of the form's set after the first whose link is
        not in `have`, beside `first` and named from it, and write each into
        the record as it comes. What did not come, for the notes."""
        total = len(links)
        wanted = [(n, href) for n, href in enumerate(links, start=1)
                  if n > 1 and href not in have]
        lacking: List[str] = []
        for n, href in wanted:
            written: List[Path] = []
            try:
                url = href if href.startswith("http") else site.BASE + href
                if not site.is_safe_url(url):
                    log.warning("refusing an extra file URL that is not on "
                                "Wealthfront: %s", url[:80])
                    lacking.append("file %d of %d is not on Wealthfront" % (n, total))
                    continue
                with page.expect_download(timeout=45000) as dl:
                    try:
                        page.goto(url)
                    except Exception:
                        pass
                download = dl.value
                # Companion files in a 1099 set are often spreadsheets, not
                # PDFs. Keep Wealthfront's own extension so the file is
                # openable instead of a .pdf that nothing can read, but only
                # one of COMPANION_ENDINGS.
                suggested = getattr(download, "suggested_filename", "") or ""
                ext = Path(suggested).suffix.lower()
                as_named = ext in COMPANION_ENDINGS
                stem = f"{first.stem} ({n} of {total})"
                max_len = self.config["max_path_length"]
                if as_named:
                    extra_path = unique_path(first.parent, stem + ext, max_len, owner=doc.key)
                    written.append(extra_path)
                    receipt_pdf.save_download(download, extra_path)
                else:
                    # Saved first where nothing opens it, and filed only once
                    # its bytes say what it is.
                    held = unique_path(self.paths.manual_review, _held_name(stem, ext), max_len,
                                       owner=doc.key)
                    written.append(held)
                    receipt_pdf.save_download(download, held)
                    # A ZIP goes in under a PDF's name too, since open_zip
                    # puts a lone PDF in the archive's own place and renames
                    # an archive it keeps whole to .zip.
                    if not (_starts_as_pdf(held) or receipt_pdf.is_zip(held)):
                        self.stats["manual_review"] += 1
                        log.warning("a form set file was kept in Manual Review, it is not a "
                                    "PDF or a ZIP and was named as a kind of file a form set "
                                    "does not hold")
                        print(f"  !! An additional file was kept in Manual Review as {held.name}, "
                              "since it was neither a PDF nor a spreadsheet, CSV, text or ZIP file.")
                        doc.set_aside.append({"file": str(held), "link": href,
                                              "part": "%d of %d" % (n, total)})
                        # The record names it now, and a later write of the
                        # record keeps that, so it stays even when this write
                        # is refused, as a kept file does below.
                        written.clear()
                        self._record(doc, State.PDF_SAVED)
                        continue
                    extra_path = unique_path(first.parent, stem + ".pdf", max_len, owner=doc.key)
                    written.append(extra_path)
                    shared_folder.move(held, extra_path)
                if receipt_pdf.is_zip(extra_path) and (not as_named or ext not in (".zip", ".xlsx")):
                    opened = receipt_pdf.open_zip(extra_path)
                    extra_path = opened.pdf or opened.kept or extra_path
                print(f"  + additional file: {extra_path.name}")
                doc.invoices.append({"file": str(extra_path), "kept": True, "link": href,
                                     "part": "%d of %d" % (n, total)})
                # Listed, so never taken away below. A record write refused
                # here, its file held a minute by another program, still
                # leaves the entry in the record in memory, and the form's
                # Failed write after it keeps the entry, so the next run
                # counts the link as had. The cleanup below deleted the file
                # all the same, and the next run marked the form done for good
                # without it (a review of 2026-11-15). A file kept that the
                # record never reached at all is at worst saved again as " (2)".
                written.clear()
                self._record(doc, State.PDF_SAVED)
                self.stats["new_files"].append(str(extra_path))
            except Exception as e:
                log.warning("Extra tax file failed: %s", type(e).__name__)
                lacking.append("file %d of %d" % (n, total))
                # Each name unique_path gave was free, so what is there now is
                # this attempt's own and nothing names it. It goes, so the
                # next run's copy takes the name rather than a " (2)".
                for path in written:
                    try:
                        shared_folder.remove_unkept(path, missing_ok=True)
                    except OSError:
                        pass
        return lacking

    def _file_form_set(self, doc: Document, links: List[str], lacking: List[str]) -> bool:
        """What saving a form's set came to. True when every file of it has
        come, kept or set aside, and the form is then saved for good. While
        one has not, the form is recorded as failed, with no index row, and
        tried again on the next run."""
        if lacking:
            what = ", ".join(lacking)
            doc.downloaded_ok = False
            self._record(doc, State.FAILED,
                         notes="Not every file of the form set is saved yet (%s), tried again "
                               "next run" % what)
            self.stats["failed"] += 1
            print("  !! Not every file of this form could be saved (%s). It is tried again "
                  "next run." % what)
            return False
        # The list is what a Rename or a move reads and keeps up to date, so
        # the files of a form stay together (renaming._invoices_alone). It
        # is in the order the dialog gives them, and a form whose only file
        # kept is its first lists nothing, as one of a single file does.
        place = {href: i for i, href in enumerate(links)}
        doc.invoices.sort(key=lambda e: place.get(e.get("link"), len(place)))
        if len(doc.invoices) > 1:
            doc.notes = (doc.notes + "; " if doc.notes else "") + \
                f"form set has {len(links)} files"
        else:
            doc.invoices = None
        if doc.set_aside:
            doc.notes = (doc.notes + "; " if doc.notes else "") + \
                _set_aside_note(len(doc.set_aside))
        self._list_the_set_as_new(doc)
        return True

    def _list_the_set_as_new(self, doc: Document) -> None:
        """Every kept file of a form whose set this run completed, in the run's
        list of new files, those an earlier run saved included. Each is filed
        now, with its index row, and new-this-run.txt is what the panel's Move
        after a run takes. A set finished over two runs listed only the last
        file, so the Move took that one alone into the documents folder and
        left the form itself behind (a review of 2026-11-15)."""
        files = [doc.pdf_path] + [e.get("file") for e in (doc.invoices or ())
                                  if e.get("kept") is not False]
        # Reached only for a form that was not done before this run, or one a
        # Download again fetched whole, so the set is new either way, even
        # when this run put none of it in place, a run after one whose
        # record's write was refused.
        listed = set(self.stats["new_files"])
        for path in files:
            if isinstance(path, str) and path and path not in listed:
                listed.add(path)
                self.stats["new_files"].append(path)

    def _completed(self, doc: Document, out_path: Path) -> None:
        """Write a document down as saved for good and count it."""
        doc.downloaded_ok = True   # done for good, even if the file is deleted later
        self._record(doc, State.COMPLETED)
        self.journal.checkpoint('a document is saved')
        self._write_row(doc, "Downloaded", "Completed")
        if doc.date:
            self.stats["dates"].append(doc.date)
        if doc.category == doc_types.TAX:
            self.stats["tax_documents"] += 1
        elif doc.category == doc_types.STATEMENT:
            self.stats["statements"] += 1
        else:
            self.stats["other"] += 1
        print(f"  Saved: {out_path.name}")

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
            print(f"This downloads ALL available Wealthfront documents ({scope}).")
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
        unless --apply is given."""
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
            provider='Wealthfront', text=text, extra=extra)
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
            provider='Wealthfront')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('Wealthfront', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        try:
            found = site.goto_documents(page)
            info["documents_page_found"] = found
            tab.sure()
            info["url"] = page.url
            info["title"] = page.title()
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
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
            docs = site.collect_documents(page)
            info["collected"] = len(docs)
            info["samples"] = []
            for d in docs[:8]:
                cat, summ, conf = doc_types.classify_document(d.title, self.rules)
                date, period = site.parse_period_date(d.text or d.title)
                info["samples"].append({
                    "title": d.title[:90], "href": (d.href or "")[:100],
                    "text": (d.text or "").replace("\n", " | ")[:160],
                    "category": cat, "summary": summ, "date": date, "period": period})
            controls = []
            for role in ("button", "link"):
                loc = page.get_by_role(role)
                for i in range(min(loc.count(), 60)):
                    try:
                        t = (loc.nth(i).inner_text(timeout=400) or "").strip()[:60]
                    except Exception:
                        t = ""
                    if t:
                        controls.append({"role": role, "text": t,
                                         "safe": site.is_safe_control(t)})
            info["controls"] = controls
            tab.screenshot(self.paths.diagnostics / "diagnose-documents.png")
        except Exception as e:
            info["error"] = str(e)
        out = self.paths.diagnostics / "diagnose-documents.json"
        tab.keep(info)
        write_shaped(out, info, words)
        print(f"Wrote {out}")
        print("  That is the detailed file, for repairing this provider. Any word")
        print("  in it that is not on PaperPull's fixed list is written as its")
        print("  shape, a for a letter and 9 for a digit, so it can be attached")
        print("  too. Read it through first.")
        if tab.shot:
            print("  The screenshot beside it shows the page as it is, so it stays")
            print("  on this machine.")
        print(f"Rows collected: {shape_tree(info.get('collected', '?'), words)}")
        for s in info.get("samples", [])[:5]:
            print(shape_label(f"  [{s['category']}] {s['date']}  {s['summary']}  <- {s['title'][:50]}",
                              words, collapse=False))

    # -- summary -----------------------------------------------------------

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written or repaired to take the same one. Downloads nothing, and
        captures no keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Wealthfront',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Wealthfront Documents - run summary",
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
        description="Local supervised Wealthfront document downloader (read-only)")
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
