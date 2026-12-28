"""Armed Forces Mutual statement & tax-document downloader (local, supervised).

Usage:
    python aafmaa_docs.py --login       verify connection to your browser
    python aafmaa_docs.py --discover    list available documents
    python aafmaa_docs.py --pilot       download the 5 newest, then stop
    python aafmaa_docs.py --all         download everything in scope
    python aafmaa_docs.py --resume      continue an interrupted run
    python aafmaa_docs.py --verify      re-validate every saved PDF
    python aafmaa_docs.py --diagnose    dump page structure (no downloads)
    python aafmaa_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"

READ-ONLY: this tool only reads the Documents area and downloads PDFs that
Armed Forces Mutual already generated. It never transfers funds, trades, rebalances,
or changes any account setting. Everything stays on this machine; nothing is
sent to any external service.
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import pdf_reader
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
import aafmaa_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component
from paperpull_core.keys import migrate_account_keys as _migrate_account_keys
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from paperpull_core.characters import whole_characters
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("aafmaa_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Armed Forces Mutual document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        # No document_id. AAFMAA gives a document no id, and the View
        # control's postback name, which a record from before kept as one,
        # names a row's place on a page of the table (forget_postback_names).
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
        """Stable identity: category, date, title and policy.

        Deliberately NOT the View control's postback target. WebForms
        regenerates control names per page render, so the same statement can
        carry a different target on a different visit. Keying on it would make
        every rediscovery look like new documents, and the sticky downloaded_ok
        marker would never match again. The postback name is a means of
        clicking the row today, never a name for the document."""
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


def policy_of(account: str) -> str:
    """The policy number in a row's account, "policy insured" as the
    listing joins them, or an empty string."""
    m = re.search(r"(\d{5,7}-\d)", account or "")
    return m.group(1) if m else ""


def told_apart_by(record: dict) -> str:
    """What a document's file adds to its name when another file already
    has that name, the same on every run. AAFMAA gives a document no id, so
    it is the policy number, which is part of the document's identity.
    The summary carries it too, so under the default pattern two files
    wanting one name are of one policy, the number is already in the name,
    and the second is told apart by " (2)". A pattern leaving the summary
    and the account out is where it tells two policies' documents apart.
    The download and Rename both ask this, so a rename tells a file apart
    the way its download did."""
    return policy_of(str((record or {}).get("account") or ""))


def forget_postback_names(records: dict) -> int:
    """Take the postback name a record from before kept as its id out of
    it. It ended "cument" for every document, which told a second file of
    one name apart by nothing, and a pattern's {number} wrote it into the
    file name. Nothing reads it, since every download finds its row again
    by its content. Returns how many records changed."""
    changed = 0
    for record in records.values():
        if isinstance(record, dict) and "document_id" in record:
            del record["document_id"]
            changed += 1
    return changed


def migrate_legacy_keys(records: dict) -> int:
    """Move records written while the account was cut to forty characters.

    Only a record whose key is exactly the new one with the last four taken
    off is moved, so nothing is guessed. An archive whose account names were
    short enough to fit has no such records and nothing happens.
    """
    return _migrate_account_keys(records, lambda r: Document.from_dict(r).key)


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
        for store in (self.progress, self.discovery):
            moved = migrate_legacy_keys(store.data)
            if forget_postback_names(store.data) or moved:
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
            # Reuse the tab you signed in on, rather than opening a blank one.
            # The session itself would survive a fresh tab, since ASP.NET keeps
            # it in a cookie. The reason this matters is that a new blank tab
            # means the app never sees the page you left open for it, so a
            # wrong URL guess has nothing to fall back to and diagnose reports
            # about:blank, which is exactly what happened on the first run.
            # With none open, a tab of this run's own is opened, never a tab
            # of another site, and the documents page is opened in it before
            # the first document (tabs.new_tab, tabs.on_its_site).
            # Matched on parsed host, not substring: "provider.com" in the
            # URL also matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            mine = [p for p in live if site.is_safe_url(p.url or "")]
            self._work_page = tabs.pick(ctx, mine,
                                        site.looks_signed_out, self.config.get("cdp_url"))
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self.requests
        return self._work_page

    def close(self):
        try:
            if self._cdp_mode:
                # Never close it. Now that the signed-in tab is reused rather
                # than a throwaway being opened, closing the work page would
                # close the window you were told to keep open.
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
            print("\n!! Armed Forces Mutual appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9238")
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
        print("Checking the connection to your signed-in Armed Forces Mutual browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Armed Forces Mutual shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything Armed Forces Mutual asks there yourself. If it shows your")
            print("account, open your Documents/Statements page in it, then run")
            print("--diagnose.")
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
        # (You already has Armed Forces Mutual documents from 2023 and earlier).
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

    def _record_indexed_doc(self, d: dict) -> int:
        """Record one document dict from Armed Forces Mutual's documents API. Returns 1 if new."""
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip()
        if not title:
            return 0
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        # Whatever section or Type column the document was listed under is a
        # useful backstop when the title alone is ambiguous.
        listed_cat = (d.get("category") or "").lower()
        if category == doc_types.OTHER:
            if any(w in listed_cat for w in ("insur", "polic", "certificate", "coverage")):
                category = doc_types.INSURANCE
            elif "tax" in listed_cat:
                category = doc_types.TAX
            elif any(w in listed_cat for w in ("statement", "premium", "billing", "loan")):
                category = doc_types.STATEMENT
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        date = (d.get("documentDate") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            date, _ = site.parse_period_date(d.get("displayDate") or title)
            date = date or ""
        # Honor the date floor at discovery so discovery.json holds only what
        # is in scope, honoring default_start_date from config.
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        account = re.sub(r"\s+", " ", (d.get("accountName") or "")).strip()
        full_summary = f"{summary} {account}".strip() if account else summary
        doc = Document(title=title, category=category, summary=full_summary,
                       date=date, confidence=confidence, account=account,
                       date_text=d.get("displayDate", ""))
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        return 0

    def cmd_discover(self, quiet: bool = False, *, finish: bool = True) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        if not site.goto_documents(page):
            self.check_session(page)
            if not site.goto_documents(page):
                self.write_failure("open the documents list", "the documents page would not open")
                print("Could not open your Armed Forces Mutual documents. Sign in and open your")
                print("Documents page in the browser, then try again.")
                # Nothing was listed, so this run stops here rather than finish
                # clean, as a Resume after it does (paperpull_core.listing).
                # The page is known by its header row or its MY DOCUMENTS
                # section, not by its rows, so an account with one document or
                # none gets here only when the page truly did not open.
                raise SystemExit(0)
        self.check_session(page)

        # Every document on every page of the table, read through its pager.
        # AAFMAA gives a document no id, so each is known by its date, title
        # and policy (Document.key).
        unread = []
        api_docs = site.collect_all_pages(page, unread=unread)
        log.info("Armed Forces Mutual documents API returned %d unique documents", len(api_docs))
        n_new = 0
        for d in api_docs:
            n_new += self._record_indexed_doc(d)
        self.discovery.save()
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        self.stats["discovered"] = len(self.discovery.data)
        if unread:
            print("\n!! The Armed Forces Mutual documents table could not be read whole.")
            print("   " + unread[0].capitalize() + ".")
            listing.read_partial(self, finish=finish)
        else:
            listing.read_whole(self)

        if not quiet and not unread:
            docs = [Document.from_dict(v) for v in self.discovery.data.values()]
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
        """The tab the next document is taken in, on Armed Forces Mutual's own
        site and never a tab of another site. Armed Forces Mutual keeps its
        session in a cookie a new tab shares, so with no tab of the person's
        on the site the documents page is opened in a tab of this run's own
        (tabs.on_its_site). Each row is looked for in the documents table
        alone, so a tab of the person's on another page of the site is sent
        there first, and so is one at the documents page's address showing
        something other than its list, such as a PDF a View showed there."""
        return tabs.on_its_site(self, site.is_safe_url, "Armed Forces Mutual",
                                self._open_documents, ready=site.showing_documents_list)

    def _open_documents(self, page):
        """Armed Forces Mutual's documents page, opened by its address the way
        discovery opens it."""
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

    @staticmethod
    def _policy_inside_pdf(pdf_path, account: str):
        """Does this PDF actually belong to this row? (ok, note)

        The archive briefly held a file named for one insured that contained
        another's statement: a manual click during a broken run released one
        document while a different document's capture was listening, and the
        listener saved whichever PDF arrived first. The filename, the byte
        count and the validation all looked perfect.

        AAFMAA prints the policy number inside every statement, and the row's
        Policy column carries the same number, so the file can be made to
        prove it is the one that was asked for. No match, no archive entry.
        """
        want = policy_of(account)
        if not want:
            return True, "no policy number on the row to check against"
        try:
            text = whole_characters("".join(pdf_reader.page_texts(pdf_path, 2)))
        except Exception as e:
            return False, f"could not read the PDF back: {e}"
        if want in text:
            return True, ""
        return False, f"PDF does not contain this row's policy number {want}"

    def download_one(self, page, doc: Document, filename: str):
        """Download one document PDF straight to its final path.

        Dated documents (statements) expose a direct document URL, which is
        the most reliable route. Tax-table rows have only a Download button,
        so that row is re-found by its account + form text (row indexes shift
        whenever a filter or page changes).
        """
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # The policy number, used only if the name is taken (told_apart_by).
        # Two documents on one day used to differ by " (2)", which says
        # nothing about which is which and moves between them when a file
        # is deleted (#49, and the same complaint on #43). The end of the
        # postback name that took its place said nothing either, since it
        # was "cument" for every document.
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=told_apart_by(doc.to_dict()))
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        # The stored postback target is never used to click. WebForms names
        # repeater controls by row position, so the same name exists on every
        # pager page and a stale target would view a DIFFERENT document under
        # this one's filename. The row is re-found by content instead.
        saved = site.download_document_row(
            page, doc.title, doc.date_text, doc.account, out_path)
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
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render')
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

        ok, why = self._policy_inside_pdf(out_path, doc.account)
        if not ok:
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
                         notes=f"identity check failed: {why}")
            self._write_row(doc, "Identity check failed", "Needs Manual Review")
            self.stats["manual_review"] += 1
            print(f"  !! {why}; moved to Manual Review.")
            return
        if why:
            log.info("identity check skipped: %s", why)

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
        elif doc.category == doc_types.INSURANCE:
            self.stats["insurance_documents"] += 1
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
            listing.finish_partial(self)
            print("\nNo documents in scope to pilot. Run --diagnose.")
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._pilot_report(docs)
        listing.finish_partial(self)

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
            print(f"This downloads ALL available Armed Forces Mutual documents ({scope}).")
            print("Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        self.cmd_discover(finish=False)
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        listing.finish_partial(self)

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
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)),
                         told_apart=told_apart_by)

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
            provider='AAFMAA', text=text, extra=extra)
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
            provider='AAFMAA')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('AAFMAA', site)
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
                    href = ""
                    if role == "link":
                        try:
                            href = loc.nth(i).get_attribute("href") or ""
                        except Exception:
                            href = ""
                    if t or href:
                        # The href is the point of this. A label tells you what
                        # a link is called; only the target tells you the URL
                        # of the documents area, which is the one thing a first
                        # probe against an unknown tenant needs.
                        controls.append({"role": role, "text": t,
                                         "href": href[:160],
                                         "safe": site.is_safe_control(t)})
            info["controls"] = controls

            # The rows themselves. Counting them says a list exists; only the
            # text says what a document is called and when it is dated, which
            # is what the classification rules and the date parser need. On a
            # WebForms page the row is also where the postback target lives,
            # since the View and Download links carry no usable href.
            rows = []
            try:
                loc = page.locator(site.FALLBACK["doc_row"])
                for i in range(min(loc.count(), 10)):
                    el = loc.nth(i)
                    try:
                        text = " | ".join(
                            x.strip() for x in (el.inner_text(timeout=800) or "").splitlines()
                            if x.strip())
                    except Exception:
                        text = ""
                    targets = []
                    try:
                        targets = el.evaluate(r"""e => [...e.querySelectorAll('a')]
                            .map(a => (a.innerText || '').trim() + ' -> ' +
                                 ((a.getAttribute('href') || '').match(/PostBackOptions\("([^"]+)"/)?.[1]
                                  || a.getAttribute('href') || ''))
                            .slice(0, 6)""") or []
                    except Exception:
                        pass
                    if text or targets:
                        rows.append({"text": text[:300], "links": targets})
                info["row_samples"] = rows
            except Exception as e:
                info["row_samples"] = f"ERR {e}"

            # Why a row was or was not treated as a document row. The
            # collector filters on "at least four <td> cells", and on this
            # page that let exactly one row through, a pagination cell reading
            # "1". WebForms nests tables inside tables for layout, so a <tr>
            # can own six cells or six hundred depending which one it is.
            try:
                table_shape = page.evaluate(r"""() => [...document.querySelectorAll('tr')]
                    .slice(0, 60).map((tr, i) => ({
                        i,
                        own_td: [...tr.children].filter(c => c.tagName === 'TD').length,
                        any_td: tr.querySelectorAll('td').length,
                        links: tr.querySelectorAll('a').length,
                        text: (tr.innerText || '').replace(/\s+/g, ' ').slice(0, 70),
                    }))""") or []
                info["table_shape"] = table_shape
            except Exception as e:
                info["table_shape"] = f"ERR {e}"

            # Which sub-sections exist. MY DOCUMENTS, Insurance Documents and
            # Digital Vault are all postbacks, so each is a separate view of
            # this one page rather than a URL of its own.
            try:
                info["sections"] = [
                    c["text"] for c in controls
                    if c.get("text") and "PostBack" in (c.get("href") or "")
                    and len(c["text"]) < 40]
            except Exception:
                pass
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
                          provider='AAFMAA',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Armed Forces Mutual Documents - run summary",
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
        description="Local supervised Armed Forces Mutual document downloader (read-only)")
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
