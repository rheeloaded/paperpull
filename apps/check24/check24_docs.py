"""Download the documents of the contracts in CHECK24's Kundenbereich (#290).

Usage:
    python check24_docs.py --open-browser  open a sign-in window of its own
    python check24_docs.py --login         check the connection to that browser
    python check24_docs.py --discover      list the documents without downloading
    python check24_docs.py --pilot         list, then download a few to check
    python check24_docs.py --diagnose      list and survey, no downloads
    python check24_docs.py --record        record your own path to a document

Built from one tester's recording and not yet run against the live site.
The person signs in, and the app opens the page of activities and each
contract's own page by its address, in a tab of its own, and asks for each
document at the address its contract gives. Nothing is pressed.

READ-ONLY. It never cancels, switches or takes out a contract, pays, or
changes any setting. Everything stays on this machine. See the STATUS block
in check24_site.py for what is known and what is not.
"""
from __future__ import annotations

from paperpull_core import failure
from paperpull_core import listing, pressing
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core import tabs
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          after_sign_in, lists_what_it_saved,
                                          not_signed_in, report_run_result)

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
import check24_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component, stable_occurrences
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from storage import ALL_CATEGORIES, CONTRACT, LOAN, MESSAGE, OTHER
log = logging.getLogger("check24_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}
# The kind a summary of document_rules.json files under, where it is not the
# core's Statement, Insurance or Tax Document (storage.py's folders).
KINDS = {
    "Kuendigungsbestaetigung": CONTRACT,
    "Wechselbestaetigung": CONTRACT,
    "Vertragsaenderung": CONTRACT,
    "Vertragsbestaetigung": CONTRACT,
    "Vertragsunterlagen": CONTRACT,
    "Kreditvertrag": LOAN,
    "Mitteilung": MESSAGE,
}
# The longest title that stands as a file name's words.
SUMMARY_LENGTH = 60


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One CHECK24 document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", occurrence=0, **kw):
        self.title = title
        self.account = account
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
        """The document's id, made of its contract and its own row
        (check24_site._document_id), so two contracts' documents of one day
        and title stay apart and one CHECK24 changed is a new one."""
        if self.document_id:
            return "id:" + self.document_id
        acct = _account_component(sanitize_component(self.account or ""))
        return f"{self.date}:{self.title}:{acct}:{self.occurrence}:{self.document_id}"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


class CountedRequests(Requests):
    """CHECK24's calls as counts only, how many were its own and how many
    another site's. No address, key or value of an answer is kept, so a name
    in a background answer can never reach a file a tester sends."""

    def _record(self, response) -> None:
        try:
            safe = bool(self._is_safe(response.url or ""))
        except Exception:
            safe = False
        self.counts["provider" if safe else "elsewhere"] += 1


class App:
    _journal = None
    outcomes = None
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
            "validation_failures": 0, "dates": [], "new_files": [], "alike": 0,
            "not_shown": 0,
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
        if self._cdp_mode:
            if self._work_page is not None and not self._work_page.is_closed() and (
                    tabs.is_own(self._work_page) or site.is_safe_url(self._work_page.url or "")):
                return self._work_page
            # The person's own tab on CHECK24's site, which says whether they
            # are signed in and is never loaded or pressed, or a tab of this
            # run's own, never a tab of another site (tabs.pick).
            mine = [p for p in ctx.pages if not p.is_closed() and site.is_safe_url(p.url or "")]
            self._work_page = tabs.pick(ctx, mine, site.looks_signed_out,
                                        self.config.get("cdp_url"))
        elif self._work_page is None or self._work_page.is_closed():
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self.requests
        return self._work_page

    def close(self):
        try:
            if self._cdp_mode:
                # Never the person's own signed-in tab. One the run opened is
                # closed here, while its loads are still checked.
                own = self._work_page
                if own is not None and tabs.is_own(own) and not own.is_closed():
                    site.leave_tab(own)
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
        if not site.is_safe_url(page.url or ""):
            raise site.ListStopped("Open CHECK24 in the signed-in window.",
                                   guard="outside_check24")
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
            print("\n!! CHECK24 appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)

    def _stop_listing(self, error: site.ListStopped) -> None:
        # The guard, the app's own word for the check that stopped it.
        self.write_failure("read the documents list", "the list stopped partway",
                           extra={error.guard: True})
        listing.read_again_stopped(self, str(error))

    def _say_passed_over(self) -> None:
        """What the list left, by count and in fixed words, and never the
        name of a contract or a document."""
        left = site.passed_over()
        if left["activities"]:
            print(f"\n  {left['activities']} activities were passed over, since their pages did not")
            print("  show a documents list this version knows.")
        if left["sign_in"]:
            print(f"  {left['sign_in']} of them may want you to sign in on their own page first.")
        if left["after_code"]:
            print("  One asked for a code, so no more were opened after it. Open that contract")
            print("  yourself in the window, answer the code, then run again.")
        if left["documents"]:
            print(f"  {left['documents']} document(s) were left, since their rows could not be read or")
            print("  told apart.")

    def _stop_if_not_whole(self) -> None:
        """A run that passed something over did not read the whole list, and
        must not read as one that did. Once it has used what came it writes
        what it passed over, as counts, and leaves on ListNotRead, as a run
        that stopped before its list was whole (paperpull_core.listing)."""
        if site.shown() is None or site.list_is_whole():
            return
        self.write_failure("read every contract", "some contracts or documents were passed over")
        print("\nNot everything CHECK24 lists could be read, so this run ends as one that did")
        print("not read the whole list.")
        # Noted as stopped again, since a contract read again while the
        # documents were taken may be what was not whole, after the list was.
        listing.read_again_stopped(self)

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in, and the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9339")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            # A sign-in to a portal of contracts and loans is a likely
            # place to turn a bare Chromium away, so the person's own Edge
            # or Chrome is tried first, in a profile of its own.
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print("Sign in, keep the window OPEN on CHECK24's page,")
        print(f"then {after_sign_in()}.")

    def cmd_login(self):
        """What the browser shows. Only a list read says for sure that a
        session is signed in, so this names a sign-in page or a check and
        otherwise says it cannot tell."""
        print("Checking the connection to your CHECK24 browser...\n")
        page = self.page()
        if not site.is_safe_url(page.url or "") and tabs.is_own(page):
            # No tab of the person's was on the site, so the one this run
            # opened is sent to the page of activities. Signed out, it is
            # left blank, since the sign-in is the person's to open.
            try:
                site.open_activities(page)
            except site.ListStopped:
                # The one stop it raises (open_activities).
                print("!! CHECK24 asked PaperPull to slow down. Run again later.")
                self.close()
                return
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run Login.")
        elif not site.is_safe_url(page.url or ""):
            print("Connected, but no tab is on check24.de. Open it in that")
            print("window and sign in yourself, then run Login again.")
        elif site.looks_signed_out(page):
            print("Connected, and the tab shows a sign-in page. Sign in there")
            print("yourself, answer any code it sends, and keep the window OPEN.")
        else:
            print("Connected to the browser, on check24.de. This check cannot tell whether")
            print("you are signed in. If the window shows that you are, keep it open and")
            print(f"{after_sign_in()}.")
        if site.is_safe_url(page.url or ""):
            # Left open for the person to look at, so it is theirs from here.
            # Every load that brought it there was checked, and nothing of
            # PaperPull's is in it any more.
            self._work_page = None
        self.close()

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

    def _kind(self, d: dict):
        """A listed document's title, kind, summary and confidence, or None
        when the config does not want it, as Discover and Diagnose read it."""
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip() or "Statement"
        if doc_types.should_skip(title, self.rules):
            return None
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        for hint in d.get("hints") or ():
            # The name says nothing known, so the row's description and then
            # its type are read for the kind.
            if category != doc_types.OTHER:
                break
            category, summary, confidence = doc_types.classify_document(hint, self.rules)
        category = KINDS.get(summary, category)
        if category == doc_types.OTHER:
            # No kind known, so the document's own name says what it is.
            summary = title[:SUMMARY_LENGTH].strip()
        # A kind this app keeps no folder for, "Insurance Document" say, is
        # filed as Other Document, which is wanted by default, so a title
        # is never left out for its kind alone (review of 8f4ae0ba).
        if category not in ALL_CATEGORIES:
            category = OTHER
        if not doc_types.wanted(category, self.config):
            return None
        return title, category, summary, confidence

    def _record_document(self, d: dict) -> int:
        """Record one listed document and return 1 if it is new."""
        kind = self._kind(d)
        if kind is None:
            self.stats["skipped_out_of_scope"] += 1
            return 0
        title, category, summary, confidence = kind
        doc = Document(title=title, category=category, summary=summary,
                       date=(d.get("date") or "").strip(), confidence=confidence,
                       account=re.sub(r"\s+", " ", (d.get("account") or "")).strip(),
                       document_id=d.get("document_id") or "",
                       occurrence=d["occurrence"])
        is_new = self.discovery.get(doc.key) is None
        self.discovery.update(doc.key, doc.to_dict(), save=False)
        return int(is_new)

    def cmd_discover(self, quiet: bool = False, finish: bool = True) -> int:
        listing.started(self)
        try:
            page = self.page()
            raw = site.collect_documents(page,
                                         keep=scope.period_filter(self.args, self.config),
                                         config=self.config)
        except site.ListStopped as error:
            self._stop_listing(error)
        if not quiet:
            self._say_passed_over()
        self.stats["alike"] = site.passed_over()["alike"]
        n_new = 0
        numbers = stable_occurrences(raw, self.discovery.data, fields=("title", "date", "account"))
        for document, occurrence in zip(raw, numbers):
            n_new += self._record_document(dict(document, occurrence=occurrence))
        self.discovery.save()
        # Only a list that passed nothing over is whole, and only then may a
        # Resume that carries on from it call the run finished
        # (paperpull_core.listing). Otherwise it stays noted as one that
        # stopped, and the run goes on with what it read.
        if site.list_is_whole():
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)
        if not quiet:
            print(f"\nDocuments listed now: {len(raw)}. New: {n_new}.")
        if finish:
            self._stop_if_not_whole()
        return n_new

    def _select(self, limit: Optional[int] = None, *, pending_for=None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        # A document no longer on the list is passed, until a discovery
        # finds it there again.
        docs = [d for d in docs if self._in_scope(d) and d.state != State.NO_LONGER_LISTED.value]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        if pending_for is not None:
            docs = pending_for(docs)
        # A limit of none or less is no limit.
        return docs[:limit] if limit and limit > 0 else docs

    def _eligible(self, docs: List[Document]) -> List[Document]:
        """Of these, the documents the list read in this run holds, so one
        from an earlier list never takes a Pilot's place."""
        shown = site.shown() or set()
        return [d for d in docs if d.document_id in shown]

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
        # a review copy counts only if its PDF is still present and valid,
        # a quarantined / failed one should be retried.
        if state == State.NEEDS_MANUAL_REVIEW.value:
            p = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(p, self.config["min_pdf_bytes"])
        return False

    # -- processing --------------------------------------------------------

    def _on_its_site(self):
        """The tab the next document is taken in, on CHECK24's own site. The
        person's own while it is there, and otherwise a tab of the run's own
        at the page of activities, whose session is the window's."""
        return tabs.on_its_site(self, site.is_safe_url, "CHECK24", site.open_activities)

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
            except site.DownloadStopped as error:
                # Asked to slow down, say, while the documents are taken. It
                # stops the run with its own reason and leaves the listing as
                # it was, whole or not, since the list was not what stopped.
                raise pressing.Stop("download the document", error.guard, [str(error)],
                                    facts=dict(site.facts(), **{error.guard: True}))
            except site.ListStopped as error:
                self._stop_listing(error)
            except Exception as e:
                kind = failure.error_kind(e)
                log.warning("Document failed (%s)", kind)
                self._record(doc, State.FAILED, notes=kind)
                self.stats["failed"] += 1
            self._delay()

    def _failed_before(self, doc: Document) -> bool:
        """Whether an earlier run failed at this document. A function of its
        own, so the one that moves the file this run wrote reads no record."""
        return (self.progress.get(doc.key) or {}).get("state") == State.FAILED.value

    def download_one(self, page, doc: Document, filename: str):
        """Download and verify the PDF selected by the document identity."""
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # The last of the document id, used only if the name is taken.
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=(doc.document_id or "")[-6:])
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1
        # Nothing is written unless the whole PDF came and passed
        # (delivery.place), and never over a file already there.
        saved = site.download_document(page, doc.title, doc.date, out_path,
                                       occurrence=doc.occurrence, account=doc.account,
                                       document_id=doc.document_id,
                                       counts=not self._failed_before(doc))
        if saved == site.NOT_LISTED:
            # CHECK24 took it away or changed it. Not a failure, and
            # passed until a discovery finds it listed again.
            self._record(doc, State.NO_LONGER_LISTED, notes="No longer on the contract's list")
            self.stats["no_longer_listed"] = self.stats.get("no_longer_listed", 0) + 1
            print("  No longer on the contract's list, so it is passed.")
            return
        if saved == site.NOT_SHOWN:
            # Its contract may be one this run passed over, so nothing is
            # recorded, and the next run asks for it again.
            self.stats["not_shown"] += 1
            print("  Not on the lists read this time, so it is left for the next run.")
            return
        if not saved:
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render')
            self.stats["failed"] += 1
            print("  Could not capture this document. Nothing was saved, and the next run tries it again.")
            return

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

    # -- records -----------------------------------------------------------

    def _record(self, doc: Document, state: State, notes: str = ""):
        if self.outcomes is None:
            self.outcomes = {}
        doc.state = state.value
        # This run's own outcome, which a Pilot moves on by even where a
        # saved copy keeps the stored record (review of 00f6071d).
        self.outcomes[doc.key] = state.value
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
        # --max-docs takes fewer, so a first try can be one document. A
        # count of none or less is unset, so a Pilot never takes them all.
        limit = self.config.get("pilot_count")
        if not isinstance(limit, int) or limit <= 0:
            # Unset, a Pilot takes one (review of 2833a881).
            limit = 1
        if self.args.max_docs and self.args.max_docs > 0:
            limit = min(limit, self.args.max_docs)
        # Documents already saved are passed before the count is taken, so
        # one CHECK24 changed under an older one's title and date is
        # reached.
        docs = [d for d in self._eligible(self._select(limit=0))
                if not self._already_done(d)][:limit]
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            self._stop_if_not_whole()
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        # One found no longer listed is passed, and the next takes its
        # place, so a Pilot is never held on a document CHECK24 changed.
        # One that failed in this run is passed the same way, but a Pilot
        # asks for no more documents than --max-docs, or twice its count
        # without it (review of 00f6071d).
        cap = self.args.max_docs if self.args.max_docs and self.args.max_docs > 0 else 2 * limit
        while not self.args.dry_run:
            taken = {d.key for d in docs}
            now = [(self.outcomes or {}).get(d.key) or (self.progress.get(d.key) or {}).get("state")
                   for d in docs]
            unlisted = now.count(State.NO_LONGER_LISTED.value)
            failed = now.count(State.FAILED.value)
            room = min(limit - (len(docs) - unlisted - failed), cap - (len(docs) - unlisted))
            more = [d for d in self._eligible(self._select(limit=0))
                    if not self._already_done(d) and d.key not in taken][:max(0, room)]
            if not more:
                break
            self.process(more)
            docs += more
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
            print(f"    Title:  {d.summary[:70]}")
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
            print("This downloads ALL documents of your CHECK24 contracts in scope.")
            print("Type YES to continue:")
            # As every app asks it, and with no console to answer it, ask()
            # stops the run before anything is asked of CHECK24.
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        self.cmd_discover(finish=False)
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._stop_if_not_whole()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        docs, waiting = listing.resume_batch(self, select=self._select)

        def process(left):
            self.process(left, dry_run=self.args.dry_run)
            # What the list read in this run passed over may be a contract no
            # earlier list knew, so it counts with nothing pending on it too.
            self._stop_if_not_whole()
        listing.resume(self, docs, process, waiting=waiting)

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
            self._requests = CountedRequests(getattr(self, "_work_page", None),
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
                                    getattr(site, "FALLBACK", None),
                                    is_safe_url=site.is_safe_url)
        return self._journal

    def write_failure(self, step: str, reason: str, text: str = "",
                      postmortem: dict = None, extra: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it. One per run,
        taken while the page is still sitting on the thing that broke.
        `extra` holds only our own words, counts and yes or no."""
        if self.stats.get("failure_files"):
            return
        # What the list and the downloads came to goes with every file, so
        # one round says which step failed and for how many.
        extra = dict(site.facts(), **(extra or {}))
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
            is_safe_url=site.is_safe_url,
            provider='CHECK24', text=text, extra=extra)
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
            provider='CHECK24',
            # What was passed over and why, as counts, so the file that is
            # sent says it too.
            extra=site.facts(),
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('CHECK24', site)
        info = {"timestamp": now_iso()}
        stopped = None
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        try:
            try:
                # With no CHECK24 tab open the run's tab is a new one of its
                # own and still blank, so the activities page is opened
                # first, as the read of the list below always opened it.
                # Never a tab of the person's (check24_site.open_activities).
                site.open_activities(page)
            except site.ListStopped as e:
                # Asked to slow down. Said in the words a read of the list
                # stopped so is said in, below.
                info["collected"] = 0
                info["collect_error"] = type(e).__name__
                info["collect_guard"] = {e.guard: True}
            tab.sure()
            info["on_site"] = site.is_safe_url(page.url or "")
            info["signed_out"] = site.looks_signed_out(page)
            # The account holder's name is never written, even where its
            # parts are ordinary words on the fixed list.
            site.set_private_words([self.config.get("owner", "")])
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = True
            # The page the person left open, as counts and yes or no only.
            # Nothing is followed or pressed (check24_site.survey).
            info["survey"] = site.survey(page)
            if info["challenge"] or info["signed_out"]:
                # A sign-in or a code asked for is recognized, so nothing is
                # opened and nothing is collected: another page may send
                # another code and spoil the one being entered.
                info["collected"] = 0
                info["collect_skipped"] = True
            else:
                try:
                    # The kinds and years a run asks for, from the same config
                    # and command line, so a report lists what a run lists
                    # (test_every_diagnose_lists_as_its_discover_does).
                    listed = site.collect_documents(
                        page, keep=scope.period_filter(self.args, self.config),
                        config=self.config)
                    # Named first, so the census of what the core reads can
                    # run the reader on a sign-in page.
                    listed = [d for d in listed if self._kind(d) is not None]
                    info["collected"] = len(listed)
                except Exception as e:
                    # A count of none, and the error under a key of its own,
                    # so a report made on a sign-in page reads as one that
                    # collected nothing (test_diagnose_counts_what_it_collected).
                    info["collected"] = 0
                    info["collect_error"] = type(e).__name__
                    if isinstance(e, site.ListStopped):
                        # The guard that would stop a run here, its own word.
                        info["collect_guard"] = {e.guard: True}
            try:
                # Counts and this app's own words only, what the read of the
                # list just above came to, so a second round sees which
                # contracts were passed over and why without a word of them.
                info["contracts"] = site.facts()
            except Exception as e:
                info["contracts_error"] = type(e).__name__
            # No screenshot. Its pages show contracts, and a PNG of one
            # would sit in Diagnostics where it is easy to attach to a bug
            # report by accident.
        except pressing.Stop as stop:
            stopped = stop
            info["stopped"] = {"step": stop.step, "reason": stop.reason, "facts": stop.facts}
        except Exception as e:
            info["error"] = type(e).__name__
        self._diagnose_stopped = stopped
        out = self.paths.diagnostics / "diagnose-documents.json"
        tab.keep(info)
        write_shaped(out, info, words)
        if stopped is not None:
            pressing.say(stopped)
        print(f"Wrote {out}")
        print("  That is the detailed file, for repairing this provider. Any word")
        print("  in it that is not on PaperPull's fixed list is written as its")
        print("  shape, a for a letter and 9 for a digit, so it can be attached")
        print("  too. Read it through first.")
        sv = info.get("survey") or {}
        pages = sv.get("pages", [])
        print(f"Pages surveyed: {len(pages)}   "
              f"on check24.de: {sum(1 for p in pages if p.get('on_site'))}")
        print(f"Documents listed: {shape_tree(info.get('collected', '?'), words)}")
        # Fixed words, as the census of what Diagnose prints reads any
        # answer of a core function as a page's.

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written to take the same one. Downloads nothing, and captures no
        keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        page = self.page()
        if record_session(page, site, self.paths.diagnostics,
                          provider='CHECK24',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    # -- summary -----------------------------------------------------------

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "CHECK24 Documents - run summary",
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
            f"Left unsaved, alike:       {s['alike']}",
            f"Not on this run's lists:   {s['not_shown']}",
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
        description="Local supervised CHECK24 document downloader "
                    "(read-only)")
    for name, help_text in [
            ("login", "check the connection to your browser"),
            ("discover", "list your contracts' documents without downloading"),
            ("pilot", "list, then download a few documents to check"),
            ("all", "list, then download every document in scope"),
            ("resume", "carry on with the documents a stopped run left"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "list and survey the open page (no downloads, nothing pressed)"),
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
    except pressing.Stop as stop:
        pressing.stop_run(app, stop)
        return 2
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
