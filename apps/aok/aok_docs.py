"""Download PDFs from the signed-in AOK Postfach (#303).

Usage:
    python aok_docs.py --open-browser  open a sign-in window of its own
    python aok_docs.py --login         check that the Postfach is open
    python aok_docs.py --discover      list the Postfach without downloading
    python aok_docs.py --pilot         list, then download a few to check
    python aok_docs.py --diagnose      survey the open page (no downloads)
    python aok_docs.py --record        record your own path to a document

Built from one tester's recording and not yet run against the live site.
The person signs in and opens the Postfach, and the app reads that tab. Each
document is asked for at the address its own row holds, nothing pressed.

READ-ONLY. It never pays, transfers money, buys or sells, marks a document
read or unread, moves, hides or deletes one, or changes any setting.
Everything stays on this machine. See the STATUS block in aok_site.py
for what is known and what is not.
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
import aok_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component, stable_occurrences
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from storage import ALL_CATEGORIES, OTHER
log = logging.getLogger("aok_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}
# The kind a summary of document_rules.json files under, where it is not the
# core's Statement or Tax Document (storage.py's folders).
KINDS = {
    "Mitteilung": "Message",
    "Schreiben": "Message",
}
# The note on a document left for a download by hand (aok_site.leaves_alone).
BY_HAND = "Left for a download by hand"


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One AOK document."""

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
        # Left for a download by hand, since its title reads like an account
        # action. Said on every run and never pressed, and no failure.
        self.by_hand = kw.get("by_hand", False)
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
        """Distinguish documents across products and repeated same-day rows,
        and by the document's id, so a document AOK replaced under the
        same title and date is a new one, never one already downloaded.
        A document with an id is known by it alone, so one the list shows in
        another order or under a corrected title keeps its one record."""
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
    """AOK's calls as counts only, how many were its own and how
    many another site's. No address, key or value of an answer is kept, so
    a name in a background answer, a joint holder's say, can never reach a
    file a tester sends (review of 2907d960)."""

    def _record(self, response) -> None:
        try:
            safe = bool(self._is_safe(response.url or ""))
        except Exception:
            safe = False
        self.counts["provider" if safe else "elsewhere"] += 1


# The mark in progress of a document found unread when it was to be saved.
LEFT_UNREAD = "left_unread"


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
            "validation_failures": 0, "dates": [], "new_files": [], "by_hand": 0,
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
            mine = [p for p in ctx.pages if not p.is_closed() and site.is_safe_url(p.url or "")]
            postboxes = [p for p in mine if site.is_postbox(p)]
            if len(postboxes) > 1:
                raise site.ListStopped("Leave only one AOK Postfach tab open.",
                                       guard="multiple_postbox_tabs")
            if not postboxes and self._work_page in mine:
                return self._work_page
            self._work_page = tabs.pick(ctx, postboxes or mine, site.looks_signed_out,
                                        self.config.get("cdp_url"))
        elif self._work_page is None or self._work_page.is_closed():
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self.requests
        # The tab's own requests are heard from now, so a list is read only
        # once none is out (aok_site.watch_requests).
        site.watch_requests(self._work_page)
        return self._work_page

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
        if not site.is_safe_url(page.url or ""):
            raise site.ListStopped("Open the Postfach in the signed-in AOK window.",
                                   guard="outside_aok_portal")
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
            print("\n!! AOK appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)

    def _stop_listing(self, error: site.ListStopped) -> None:
        # The guard, the app's own word for the check that stopped it.
        self.write_failure("read the documents list", "the list stopped partway",
                           extra=dict(site.shape_facts(), **{error.guard: True}))
        listing.read_again_stopped(self, str(error))

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in, and the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9341")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            # A health insurer's sign-in is a likely place to
            # turn a bare Chromium away, so the person's own Edge or Chrome
            # is tried first, in a profile of its own.
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print("Sign in, open the Postfach (at the top right), keep the window")
        print(f"open, then {after_sign_in()}.")

    def cmd_login(self):
        """Check the browser that was opened for manual sign-in."""
        print("Checking the connection to your AOK browser...\n")
        try:
            page = self.page()
        except site.ListStopped:
            # Two Postfach tabs, said before anything is read, in this app's
            # own words and never the exception's.
            print("!! Leave only one AOK Postfach tab open. Then run this again.")
            raise SystemExit(2)
        if not site.is_safe_url(page.url or "") and tabs.is_own(page):
            # No tab of the person's was on the site, so the one this run
            # opened is sent to the sign-in page.
            site.open_sign_in(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run Login.")
        elif not site.is_safe_url(page.url or ""):
            print("Connected, but no tab is on AOK's site. Open it in that")
            print("window and sign in yourself, then run Login again.")
        elif site.looks_signed_out(page):
            print("Connected, and the tab shows a sign-in page. Sign in there")
            print("yourself, answer any code it sends, and keep the window OPEN.")
        elif site.is_postbox(page):
            print("Connected to the AOK Postfach.")
        else:
            print("Open the Postfach in the AOK browser and keep that tab open.")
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
        category = KINDS.get(summary, category)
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
        # Listed now, so shown as read, and no longer waits to be opened.
        if (self.progress.get(doc.key) or {}).get(LEFT_UNREAD):
            self.progress.update(doc.key, {LEFT_UNREAD: False})
        return int(is_new)

    def cmd_discover(self, quiet: bool = False) -> int:
        listing.started(self)
        try:
            page = self.page()
            raw = site.collect_documents(page,
                                         keep=scope.period_filter(self.args, self.config),
                                         config=self.config)
        except site.ListStopped as error:
            self._stop_listing(error)
        left = site.left_aside()
        if left.get("own_address") and not quiet:
            print(f"  {left['own_address']} document(s) come with an address of their own, "
                  "which this version does not use, so they are left.")
        if left.get("own_page") and not quiet:
            print(f"  {left['own_page']} document(s) are only on a message's own page, which "
                  "this version does not open, so they are left.")
        if left["unread"]:
            log.info("rows shown as unread are left out of the list until they are opened")
        if left.get("unclear") and not quiet:
            print(f"  {left['unclear']} document(s) carry a mark PaperPull does not know yet, "
                  "so they are left. Opening them at AOK will not help. Please attach the "
                  "report from More, Get help, to issue #303.")
        if left["unread"] and not quiet:
            print(f"  {left['unread']} document(s) shown as unread wait until you open them "
                  "at AOK. Opening one here may mark it read.")
        n_new = 0
        numbers = stable_occurrences(raw, self.discovery.data, fields=("title", "date", "account"))
        for document, occurrence in zip(raw, numbers):
            n_new += self._record_document(dict(document, occurrence=occurrence))
        self.discovery.save()
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)
        return n_new

    def _select(self, limit: Optional[int] = None, *, pending_for=None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        # A document no longer on the list is passed, until a discovery
        # finds it there again.
        docs = [d for d in docs if self._in_scope(d) and d.state != State.NO_LONGER_LISTED.value]
        # So is one found unread when it was to be saved, until a discovery
        # finds it listed, which is once it is shown as read.
        docs = [d for d in docs if not (self.progress.get(d.key) or {}).get(LEFT_UNREAD)]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        if pending_for is not None:
            docs = pending_for(docs)
        # A limit of none or less is no limit.
        return docs[:limit] if limit and limit > 0 else docs

    def _eligible(self, docs: List[Document]) -> List[Document]:
        """Of these, the documents the list read in this run shows as read.
        A saved one that is unread, gone or not clear now is left, counted,
        and never takes a Pilot's place."""
        shown = site.shown_read()
        if shown is None:
            return []
        kept = [d for d in docs if (d.document_id or "").lower() in shown]
        if len(kept) < len(docs):
            self.stats["left_unread"] = self.stats.get("left_unread", 0) + len(docs) - len(kept)
        return kept

    def _leave_by_hand(self, doc: Document) -> None:
        """A document whose title reads like an account action, left for the
        person (aok_site.leaves_alone). Nothing is pressed, the run
        goes on, and it is held, not failed, so later runs say it and pass
        it."""
        doc.by_hand = True
        self._record(doc, State.NO_RECEIPT_AVAILABLE, notes=BY_HAND)
        self._write_row(doc, BY_HAND, State.NO_RECEIPT_AVAILABLE.value)
        self.stats["by_hand"] += 1
        print("  Left alone. Its title reads like an account action, so its row was not "
              "pressed. Download it by hand from the Postfach.")

    def _held_by_hand(self, doc: Document) -> bool:
        """Whether an earlier run left this document for a download by hand,
        which is said here every time. --redownload asks for it again."""
        if getattr(self.args, "redownload", False):
            return False
        if not (self.progress.get(doc.key) or {}).get("by_hand"):
            return False
        self.stats["by_hand"] += 1
        print("  Left for a download by hand, as its title reads like an account "
              "action. Nothing is pressed.")
        return True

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
        return tabs.on_its_site(self, site.is_safe_url, "AOK")

    def process(self, docs: List[Document], dry_run: bool = False):
        for i, doc in enumerate(docs, 1):
            print(f"\n[{i}/{len(docs)}] {doc.date or '(no date)'}  "
                  f"{doc.category}  {doc.summary}")
            if self._held_by_hand(doc):
                continue
            if self._already_done(doc):
                print("  Already downloaded and verified - skipping.")
                self.stats["skipped_completed"] += 1
                continue
            if site.leaves_alone(doc.title):
                self._leave_by_hand(doc)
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
                # A refusal or a moved tab while the documents are taken. It
                # stops the run with its own reason and leaves the listing as
                # it was, whole or not, since the list was not what stopped.
                raise pressing.Stop("download the document", error.guard, [str(error)],
                                    facts=dict(site.shape_facts(), **{error.guard: True}))
            except site.ListStopped as error:
                self._stop_listing(error)
            except Exception as e:
                kind = failure.error_kind(e)
                log.warning("Document failed (%s)", kind)
                self._record(doc, State.FAILED, notes=kind)
                self.stats["failed"] += 1
            self._delay()

    def _mark_left_unread(self, doc: Document) -> None:
        """Marks in progress a document found unread at its turn, neither
        done nor failed. A function of its own, so the one that moves the
        file this run wrote reads no record."""
        self.progress.update(doc.key, dict({} if self.progress.get(doc.key) else doc.to_dict(),
                                           **{LEFT_UNREAD: True}))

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
                                       document_id=doc.document_id)
        if saved == site.NOT_LISTED:
            # AOK took it away or replaced it. Not a failure, and
            # passed until a discovery finds it listed again.
            self._record(doc, State.NO_LONGER_LISTED, notes="No longer on the Postfach list")
            self.stats["no_longer_listed"] = self.stats.get("no_longer_listed", 0) + 1
            print("  No longer on the Postfach list, so it is passed.")
            return
        if saved == site.LEFT_UNREAD:
            # Unread now, so left for the person as the list leaves it. It
            # is neither done nor failed, and is passed until a discovery
            # finds it listed (review of 04075345).
            self._mark_left_unread(doc)
            self.stats["left_unread"] = self.stats.get("left_unread", 0) + 1
            print("  AOK does not show it as read now, so it waits until you open it at AOK.")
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
        self.cmd_discover()
        # --max-docs takes fewer, so a first try can be one document. A
        # count of none or less is unset, so a Pilot never takes them all.
        limit = self.config.get("pilot_count")
        if not isinstance(limit, int) or limit <= 0:
            # Unset, a Pilot takes one (review of 2833a881).
            limit = 1
        if self.args.max_docs and self.args.max_docs > 0:
            limit = min(limit, self.args.max_docs)
        # Documents already saved are passed before the count is taken, so
        # one AOK replaced under an older one's title and date is
        # reached.
        docs = [d for d in self._eligible(self._select(limit=0))
                if not self._already_done(d)][:limit]
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        # One found no longer listed is passed, and the next takes its
        # place, so a Pilot is never held on a document AOK replaced.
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
            print("This downloads ALL AOK Postfach documents in scope.")
            print("Type YES to continue:")
            # As every app asks it, and with no console to answer it, ask()
            # stops the run before anything is asked of AOK.
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        self.cmd_discover()
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        held = [d for d in self._select() if (self.progress.get(d.key) or {}).get("by_hand")
                and not getattr(self.args, "redownload", False)]
        for d in held:
            print(f"{d.date}  {d.summary}  left for a download by hand, as its title "
                  "reads like an account action.")
        self.stats["by_hand"] += len(held)
        docs, waiting = listing.resume_batch(self, select=self._select)
        listing.resume(self, docs, lambda left: self.process(left, dry_run=self.args.dry_run), waiting=waiting)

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
            is_safe_url=site.is_safe_url,
            provider='AOK', text=text, extra=extra)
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
            provider='AOK',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('AOK', site)
        info = {"timestamp": now_iso()}
        stopped = None
        try:
            page = self.page()
        except site.ListStopped as error:
            # Two Postfach tabs open. The file and the survey are still
            # written, naming the guard, and nothing is read.
            page = None
            stopped = pressing.Stop("find the postbox tab", error.guard, [str(error)],
                                    facts={error.guard: True})
        tab = tabs.TabReads(page, site.is_safe_url)
        try:
            if stopped is not None:
                raise stopped
            tab.sure()
            if site.dialog_shown(page):
                # A sign-in or a code asked again shows as one, and nothing
                # more is read of the page, its words least of all (review
                # of 04075345).
                raise pressing.Stop("read the postbox", "dialog_shown",
                                    ["AOK shows a dialog. Answer or close it yourself."],
                                    facts={"dialog_shown": True})
            info["on_site"] = site.is_safe_url(page.url or "")
            info["signed_out"] = site.looks_signed_out(page)
            # The account holder's name is never written, even where its
            # parts are ordinary words on the fixed list.
            site.set_private_words([self.config.get("owner", "")])
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = True
            # The page the person left open, as counts and yes or no only.
            # Nothing is followed or pressed (aok_site.survey).
            info["survey"] = site.survey(page)
            if info["challenge"] or info["signed_out"]:
                # A sign-in or a code asked for is recognized, so the page is
                # never loaded again and nothing is collected: loading it may
                # send another code and spoil the one being entered.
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
                # Numbers and yes or no only, about the open page and what the
                # read of the list just above found, so a second round sees
                # where a run would stop without a word of the Postfach
                # (#303).
                info["postbox"] = site.postbox_facts(page)
            except Exception as e:
                info["postbox_error"] = type(e).__name__
            # No screenshot. Its pages show balances, and a PNG of one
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
              f"on meine.aok.de: {sum(1 for p in pages if p.get('on_site'))}")
        print(f"Documents listed: {shape_tree(info.get('collected', '?'), words)}")
        # Fixed words, as the census of what Diagnose prints reads any
        # answer of a core function as a page's.

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written to take the same one. Downloads nothing, and captures no
        keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        try:
            page = self.page()
        except site.ListStopped:
            # Two Postfach tabs, said before anything is read, in this app's
            # own words and never the exception's.
            print("!! Leave only one AOK Postfach tab open. Then run this again.")
            raise SystemExit(2)
        if record_session(page, site, self.paths.diagnostics,
                          provider='AOK',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    # -- summary -----------------------------------------------------------

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "AOK Documents - run summary",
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
            f"Left for download by hand: {s['by_hand']}",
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
        description="Local supervised AOK document downloader "
                    "(read-only)")
    for name, help_text in [
            ("login", "check the connection to your browser"),
            ("discover", "list the Postfach documents without downloading"),
            ("pilot", "list, then download a few documents to check"),
            ("all", "list, then download every document in scope"),
            ("resume", "carry on with the documents a stopped run left"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "survey the open page (no downloads, nothing pressed)"),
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
