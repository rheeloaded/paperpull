"""Raisin (Weltsparen) deposit documents, saved from a dashboard the person
signed in to themselves (local, supervised, read-only).

UNTESTED, built without an account. The routes were first seen in Habeas
sources (sources/raisin.json, CC0). See the docstring of raisin_site.py for
the API, the token that stays in the page, and the facts a tester's first
run confirms.

READ-ONLY: this tool only lists deposits and their documents and saves the
PDFs Raisin already made. It never opens, extends, ends or moves a deposit,
transfers money or changes any setting. Everything stays on this machine.
"""
from __future__ import annotations

from paperpull_core import delivery
from paperpull_core import pdf_reader
from paperpull_core import refused
from paperpull_core import failure
from paperpull_core import listing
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
import raisin_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import CONTRACT, ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("raisin_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


# How many documents' files may be refused one after another, while the
# lists still answer, before the run stops.
REFUSED_IN_A_ROW = 3

CONTRACT_RE = re.compile(
    r"vertrag|best(?:ä|ae)tigung|er(?:ö|oe)ffnung|produktinformation|"
    r"einlagensicherung|informationsbogen|contract|confirmation|agreement|"
    r"product\s+information|depositor\s+information", re.I)


class Document:
    """One Raisin document, the document id under its deposit."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", deposit_id="", deposit_kind="",
                 document_type="", **kw):
        self.title = title
        self.account = account  # a digest of the customer number, never the number
        self.deposit_id = deposit_id
        self.deposit_kind = deposit_kind
        self.document_type = document_type
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id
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
        """Stable identity, the document id under its deposit id, so one id
        listed under two deposits stays two documents. Category, date, title
        and account are the fallback for a record written without one."""
        if self.document_id:
            return f"id:{self.deposit_id}:{self.document_id}"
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


class App:
    _journal = None
    _requests = None
    # Files refused one after another while the lists still answer.
    _refused_in_row = 0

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
        self._customer = ""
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
            # Reuse the person's own tab on Raisin's site, the page they left
            # open for this. With none open, a tab of this run's own is
            # opened, never a tab of another site, since the session is a
            # cookie a new tab shares (tabs.new_tab). Matched on the parsed
            # host, never a substring, since "provider.com" in an address also
            # matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            dom = [p for p in live if site.is_page_url(p.url or "")]
            dashboards = [(p, site.customer_tag(p)) for p in dom if site.is_dashboard_url(p.url)]
            if len({customer for _, customer in dashboards}) > 1:
                raise SystemExit("Leave only one Raisin customer's dashboard open.")
            self._work_page = tabs.pick(ctx, [p for p, _ in dashboards] or dom,
                                        site.looks_signed_out, self.config.get("cdp_url"))
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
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
            print("\n!! Raisin appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in; the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9326")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        # The person signs in in their own Chrome or Edge, on its own profile.
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the Raisin dashboard in your signed-in browser...\n")
        page = self.page()
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif not site.is_page_url(page.url or ""):
            print("No tab is on www.raisin.com, so this cannot say whether you are signed in.")
            print("Open Raisin with login.bat, sign in, keep the window open, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Raisin shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        else:
            # Signed in is said only after the deposits lists, and a
            # deposit's documents when there is one, answered through the
            # page's own sign-in. A page that merely looks signed in is not
            # one (login-needs-the-list).
            listed = False
            try:
                listed = site.session_proven(page)
            except site.SessionExpired:
                print("Connected, but Raisin answered as signed out.")
                print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
            except (site.ListStopped, ValueError) as stop:
                print(f"Could not read your Raisin deposits. {stop}")
                print("Open your Raisin dashboard in that window, then re-run --login.")
            if listed:
                print("Success: your Raisin deposits list answered.")
                print("Keep the window open, then run: paperpull raisin pilot")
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

    def _classify(self, r) -> tuple:
        """Category, summary and confidence, from the title and the
        document type together, so a type word decides when the title has
        none."""
        text = f"{r.title} {r.document_type.replace('_', ' ')}".strip()
        category, summary, confidence = doc_types.classify_document(text, self.rules)
        if category == doc_types.OTHER and CONTRACT_RE.search(text):
            category, summary = CONTRACT, "Vertragsunterlage"
        return category, summary, confidence

    def _record_rawdoc(self, r, source_url: str) -> int:
        """Record one document. Its ids stay in this computer's records,
        its customer number only as a digest."""
        if doc_types.should_skip(r.title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = self._classify(r)
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        date = r.created
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and date < floor:
            self.stats["skipped_out_of_scope"] += 1
            return 0
        doc = Document(title=r.title, category=category, summary=summary, date=date,
                       confidence=confidence, source_url=source_url, account=r.customer,
                       document_id=r.document_id, deposit_id=r.deposit_id,
                       deposit_kind=r.deposit_kind, document_type=r.document_type)
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        return 0

    def cmd_discover(self, quiet: bool = False) -> int:
        listing.started(self)
        page = self._on_its_site()
        self.check_session(page)
        self._customer = site.customer_tag(page)
        n_new = 0
        try:
            docs = site.collect_documents(page)
        except site.SessionExpired:
            self.write_failure("read the deposits list", "raisin answered as signed out")
            print("Raisin answered as signed out before the documents could be listed.")
            print("Sign in again in the open browser window, then run this again.")
            raise SystemExit(0)
        except (site.ListStopped, ValueError) as stop:
            self.write_failure("read the deposit and document lists", "the lists did not answer")
            print(f"Raisin document discovery stopped. {stop}")
            raise SystemExit(0)
        for r in docs:
            n_new += self._record_rawdoc(r, site.PAGE)
        self.discovery.save()
        counts = site.last_listing()["deposits"]
        log.info("Raisin: %d term and %d overnight deposit(s), %d document(s), %d new",
                 counts.get("term_deposits", 0), counts.get("overnight_savings", 0),
                 len(docs), n_new)

        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)

        if not quiet:
            docs = [Document.from_dict(v) for v in self.discovery.data.values()
                    if v.get("account") == self._customer]
            print(f"\nDiscovery complete. Documents known: {len(docs)}")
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
        return n_new

    def _select(self, limit: Optional[int] = None, *, pending_only: bool = False) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        if pending_only:
            docs = [d for d in docs if not self._already_done(d)]
        if docs and not self._customer and not self.args.dry_run:
            self._customer = site.customer_tag(self._on_its_site())
        if self._customer:
            # Only the customer whose dashboard is open. Another
            # customer's records wait for their own dashboard.
            docs = [d for d in docs if d.account == self._customer]
        docs.sort(key=lambda d: (d.date, d.deposit_id, d.document_id), reverse=True)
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
        """The person's Raisin dashboard tab, whose address names the
        customer. A www.raisin.com tab of theirs that names none is signed
        in or on its way there, so it is told to open the dashboard rather
        than to sign in again."""
        page = self.page()
        if (tabs.on_site(page, site.is_page_url) and not tabs.is_own(page)
                and not site.is_dashboard_url(page.url or "")):
            tabs.stop(self, [
                "The Raisin tab is open but not on your dashboard.",
                "Sign in there if it asks, open your dashboard (its address "
                "carries your customer number), keep the window open, and run "
                "this again. Nothing was asked of Raisin.",
            ])
        return tabs.on_its_site(self, site.is_dashboard_url, "Raisin")

    def process(self, docs: List[Document], dry_run: bool = False):
        # Every row, so a PDF can be weighed against the rows it could be
        # instead. Pairs of date and title for this app's own check, which
        # reads the date day first and weighs each kind of neighbor apart
        # (site.check_text), and the title alone for the core's, whose
        # dotted date reads month first. The core is handed only the rows
        # of the same day, the one kind of neighbor a title tells apart,
        # since a title word printed in another day's document (a statement
        # that says its interest certificate follows) would refuse the
        # right document there, and the day was weighed already.
        rows = [(d.date, d.title) for d in docs]
        core_rows = [site.identity_for(d) for d in docs]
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
                self.download_one(page, doc, filename,
                                  rivals=[r for n, r in enumerate(core_rows)
                                          if n != i - 1 and rows[n][0] == doc.date],
                                  check_rivals=site.neighbors(rows, i - 1))
            except KeyboardInterrupt:
                print("\nInterrupted. Progress saved; run --resume to continue.")
                raise
            except site.SessionExpired:
                # Already explained by download_one. Stop rather than grind
                # through the rest producing empty "manual review" entries.
                print("Stopped. Everything downloaded so far is saved.")
                # Left with the stop in flight, which is what the core
                # reports as a run that stopped. A return here finished
                # the run clean, with documents still to download.
                raise SystemExit(0)
            except site.ListStopped as stop:
                # The documents list, read again after this document was
                # refused or for a dashboard this run had not listed, did
                # not answer whole. Every document after it reads the same
                # list, so the run stops here, with nothing recorded
                # against this one.
                self.list_changed(stop)
            except Exception as e:
                kind = failure.error_kind(e)
                log.info("Could not download the document: %s", kind)
                self._record(doc, State.FAILED, notes=kind)
                self.stats["failed"] += 1
            self._delay()

    def list_changed(self, stop) -> None:
        """Leave the document pending when the list or session needs attention."""
        log.info("Raisin download stopped before the document was saved")
        self.write_failure("read the documents list again", "the documents list did not answer")
        listing.read_again_stopped(self, (
            f"Raisin document download stopped. {stop}"))

    # Why a document was not saved: the record's note, the failure file's
    # step and its reason. Kept apart so a tester's file says which.
    _REFUSED = {
        "gone": ("The document is no longer listed as it was",
                 "find the document in the list", "the document is no longer listed"),
        "refused": ("Raisin did not hand over this document's PDF",
                    "fetch the document pdf", "the document pdf was refused"),
        site.UNREADABLE: ("The PDF's text could not be read, so it could not be checked",
                          "read the document pdf", "the document pdf could not be read"),
        site.UNCONFIRMED: ("The PDF did not show Raisin and this document's date, so it "
                           "was not filed",
                           "check the document pdf", "the pdf did not show its row"),
        site.WRONG: ("The PDF showed another listed document's date or title",
                     "check the document pdf", "the pdf named another listed document"),
    }

    def _refuse(self, doc: Document, why: str, found=()) -> None:
        note, step, reason = self._REFUSED[why]
        if why == site.WRONG:
            # A PDF that arrived and was another document, which puts the
            # run's other documents in doubt too (run_reporting).
            self.stats["wrong_document"] = self.stats.get("wrong_document", 0) + 1
        self.stats.setdefault("refused_by_kind", {})
        self.stats["refused_by_kind"][why] = self.stats["refused_by_kind"].get(why, 0) + 1
        self._record(doc, State.FAILED, notes=note)
        self._write_row(doc, "Capture failed", State.FAILED.value)
        try:
            self.journal.op("verify", "check the document", outcome=why,
                            found=",".join(found) or "none")
        except Exception:
            pass
        self.write_failure(step, reason)
        self.stats["failed"] += 1
        print(f"  {note}. Nothing was saved, and the next run tries it again.")

    def download_one(self, page, doc: Document, filename: str, rivals=(), check_rivals=()):
        """Save one document. The site layer asks for the PDF from inside the
        signed-in page and hands back the bytes, which are checked against
        their row here and then staged, checked and put in place by the core's
        delivery."""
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

        try:
            raw = site.listed_now(page, doc.account, doc.deposit_id, doc.document_id)
            if not raw or raw.created != doc.date or raw.title != doc.title:
                self._refuse(doc, "gone")
                return
            try:
                data = site.fetch_file(page, doc.document_id)
                if not data:
                    raise site.Refused("nothing")
            except site.Refused:
                # One document refused may be a session that ended. The list
                # read again says which (paperpull_core.refused).
                refused.list_again(lambda: site.collect_documents(page),
                                   site.SessionExpired, site.ListStopped)
                if not site.listed_now(page, doc.account, doc.deposit_id, doc.document_id):
                    self._refuse(doc, "gone")
                    return
                self._refuse(doc, "refused")
                self._refused_in_row += 1
                if self._refused_in_row >= REFUSED_IN_A_ROW:
                    # Each refusal reads every deposit's list again. A file
                    # route that refuses everything would do that for every
                    # document, so the run stops and says so.
                    raise site.ListStopped(
                        "Raisin refused %d documents' PDFs in a row while its lists still "
                        "answered, so the run stops here. It was the files that were "
                        "refused, and the next run lists first and tries them again."
                        % REFUSED_IN_A_ROW)
                return
            self._refused_in_row = 0
        except site.SessionExpired:
            # Stop the whole run. Continuing would file every remaining
            # document as failed and finish looking successful while having
            # saved nothing.
            print("\n  !! Raisin answered as signed out instead of with a document.")
            print("     Your session has expired. Sign in again in the open")
            print("     browser, then run:  paperpull raisin resume")
            self._record(doc, State.DISCOVERED, notes="Session expired before download")
            raise

        try:
            text = " ".join(pdf_reader.page_texts(data, pages=3))
        except Exception:
            text = ""
        why, found = site.check_text(text, doc.date, doc.title, check_rivals)
        if why:
            self._refuse(doc, why, found)
            return

        got = delivery.place(
            data, out_path,
            expect=site.identity_for(doc),
            rivals=rivals,
            journal=self.journal,
            strict=bool(self.config.get("refuse_wrong_documents", True)))
        print("  %s" % got.say())
        if got.outcome == delivery.WRONG:
            self._refuse(doc, site.WRONG, found)
            return
        if not got.ok:
            self._record(doc, State.FAILED, notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure("capture the document", "the document would not save")
            self.stats["failed"] += 1
            print("  Could not save this document. Nothing was saved, and the next run tries it again.")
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
            log.info("Opened the ZIP for a document")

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
        self.cmd_discover()
        docs = self._select(limit=self.config.get("pilot_count", 5))
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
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
                problems.append(f"{d.date} {d.title}: {saved_copy.tried(self, d.key)}")
            if state != State.COMPLETED.value:
                problems.append(f"{d.date} {d.title}: {state} - {rec.get('notes', '')}")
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
            print(f"This downloads ALL available Raisin documents ({scope}).")
            print("Type YES to continue:")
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
        # Resume reads no list of its own. With nothing listed, or after a
        # run that stopped before it had the whole list, it says so and stops
        # as a run that stopped, rather than call the run finished
        # (paperpull_core.listing). Each document it takes is looked up in
        # the dashboard's list first, for the customer whose dashboard is
        # open (_select, site.listed_now).
        docs, waiting = listing.resume_batch(self, self._select(limit=0, pending_only=True))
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
            provider='Raisin', text=text, extra=extra)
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
            provider='Raisin')

    def cmd_diagnose(self):
        """Counts, states and the shape of each answer, for a tester to send.

        Never the customer number, the token, a deposit or document id, a
        title or a date, and no screenshot. The shapes are field names and
        types (paperpull_core.api_census.shape_of), which is what says where
        the deposits answer keeps its entries when it is not as expected."""
        self.stats["mode"] = "diagnose"
        words = words_for("Raisin", site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        url = page.url or ""
        # What its address alone says, then the tab itself, read only at an
        # address this app reads (tabs.TabReads).
        info = {"timestamp": now_iso(),
                "tab_on_raisin": site.is_page_url(url),
                "customer_id_in_address": bool(site.customer_of(url)),
                "documents_page_found": site.is_dashboard_url(url)}
        reads = tab.reads()
        if reads:
            info["signed_out"] = site.looks_signed_out(page)
        if reads and info["documents_page_found"]:
            try:
                docs = site.collect_documents(page)
                info["documents_total"] = len(docs)
                kinds: dict = {}
                for r in docs:
                    category = self._classify(r)[0]
                    kinds[category] = kinds.get(category, 0) + 1
                info["documents_by_category"] = kinds
            except (site.SessionExpired, site.ListStopped, ValueError) as error:
                info["error"] = type(error).__name__
                info["stopped_because"] = str(error)
            listed = site.last_listing()
            info.update(deposits=listed["deposits"], answers=listed["statuses"],
                        token_present=listed["token_present"], shapes=listed["shapes"])
        out = self.paths.diagnostics / "diagnose-documents.json"
        tab.keep(info)
        write_shaped(out, info, words)
        print(f"Wrote {out}")
        print("Text that is not on PaperPull's fixed list is shown as its shape.")
        print(f"Documents recognized: {shape_tree(info.get('documents_total', 'unavailable'), words)}")
        if "error" in info:
            print(f"The list stopped: {shape_tree(info['stopped_because'], words)}")

    # -- summary -----------------------------------------------------------

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written or repaired to take the same one. Downloads nothing, and
        captures no keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Raisin',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Raisin Documents - run summary",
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
        description="Local supervised Raisin document downloader (read-only)")
    for name, help_text in [
            ("login", "verify connection to your signed-in browser"),
            ("discover", "list available documents; writes discovery.json"),
            ("pilot", "download a sample of the newest in-scope documents"),
            ("all", "download everything in scope (asks for confirmation)"),
            ("resume", "continue an interrupted run"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "count deposits and documents and the shape of each answer (no downloads)"),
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
    ap.add_argument("--type", help="Statement, \"Tax Document\", \"Contract Information\" or \"Other Document\"")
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
