"""ING (ING-DiBa) statement and tax-form downloader (local, supervised).

Usage:
    python ing_docs.py --login       verify connection to your browser
    python ing_docs.py --discover    list available documents
    python ing_docs.py --pilot       download the 5 newest, then stop
    python ing_docs.py --all         download everything in scope
    python ing_docs.py --resume      continue an interrupted run
    python ing_docs.py --verify      re-validate every saved PDF
    python ing_docs.py --diagnose    dump page structure (no downloads)
    python ing_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Credit Card Statement"|"Securities Document"|"Tax Document"

INTENDED READ-ONLY BEHAVIOR: read the ING Postbox and download its PDFs
without moving money, trading or changing settings.
Everything stays on this machine.

The Postbox is read from its page as it shows it, and each PDF is fetched
inside that page with the browser's own session. Nothing is pressed. The
page's layout has been checked on one account, so a run stops rather than
guess where another page differs. Rows the Postbox marks unread are
downloaded too unless include_unread is false in the config.
"""
from __future__ import annotations

from paperpull_core import failure
from paperpull_core.characters import whole_json
from paperpull_core import listing
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core import shared_folder
from paperpull_core import tabs
from paperpull_core.tabs import on_site
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (ListNotRead, NEW_LIST_NOTE, NOTHING_OPENED,
                                          NOTHING_RECORDED, after_sign_in, lists_what_it_saved,
                                          not_signed_in, report_run_result)

import argparse
import csv
import json
import logging
import os
import random
import secrets
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import ing_site as site
import storage
from paperpull_core.models import State
from paperpull_core.storage import DOCUMENT_KEY_COLUMN, document_digest
from paperpull_core.keys import told_apart as _told_apart
from paperpull_core.keys import twins as _twins
from paperpull_core.words import Fixed, shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("ing_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}

# Where the home account's tab is remembered, beside progress.json (#169).
ACCOUNTS_FILE = "ing-accounts.json"


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One ING document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", item_id="", client_id="",
                 occurrence=0, tab="", account_folder="", **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id  # unused here, identity is subject + date
        self.item_id = item_id          # names its row in one listing only, a hint, re-resolved
        self.client_id = client_id      # the list it was read from, the Postbox or its archive
        self.occurrence = occurrence    # nth document with this title and date
        # The Postbox tab of the account it was listed under, "" for the
        # home account the plain address opens (#169), and the folder inside
        # the folder of its kind that account's documents are filed in
        # (storage.build_pdf_filename reads account_folder).
        self.tab = tab or ""
        self.account_folder = account_folder or ""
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
        """Kind, date, account and subject, never the row's id. The id names a
        row within one listing only, since ING's links change with every look
        at the Postbox, and is looked up fresh at download time."""
        # The whole subject, not its first sixty letters: two same-day
        # documents can differ only after that point.
        # The account too, so two accounts' documents of one title and day
        # are two documents.
        acct = f"{sanitize_component(self.account)}:" if self.account else ""
        base = f"{self.category}:{self.date}:{acct}{sanitize_component(self.title)}"
        # Another account tab's documents lead with the tab, so no two
        # accounts share a key. The home account's keys are what they
        # always were, so nothing saved before is fetched again (#169).
        if self.tab:
            base = f"@{sanitize_component(self.tab)}:{base}"
        return base if not self.occurrence else f"{base}#{self.occurrence}"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


# Which of several documents sharing these is which is told by their ids
# (keys.told_apart). Every field the key is made of but the number, so two
# documents alike but for their account or their kind are never one group
# whose numbers one of them takes from the other (#122). App._numbered
# writes the same out where it numbers.
ALIKE = ("title", "date", "account", "category", "tab")

# What Discover says of the rows the Postbox list passed over, by why
# (site.skipped). Each is a document this run saves nothing for.
SKIPPED_SAID = {
    "unread": ("are marked unread in the Postbox and include_unread is false in the",
               "config, so they are left alone. Read them there first, or set",
               "include_unread to true, then run this again."),
    "no_link": ("show no download link this app reads, so nothing is saved for them.",
                "Open them in the Postbox yourself."),
    "unclear": ("show more than one download link, and which is the document cannot",
                "be told, so nothing is saved for them. Open them in the Postbox yourself."),
    "refused": ("link to an address this app does not follow, so nothing is saved",
                "for them. Open them in the Postbox yourself."),
}


def tidy(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _in_account_folder(out_path, folder, account_folder: str) -> bool:
    """Whether a path is inside `account_folder` right inside `folder`, the
    folder of its kind, as another account tab's document must be (#169)."""
    if not account_folder:
        return False
    try:
        parts = Path(out_path).relative_to(Path(folder)).parts
        # A local alias must not silently route one account to another.
        expected = Path(folder).resolve() / account_folder
        actual = Path(out_path).resolve()
        return (len(parts) >= 2 and site.folder_key(parts[0]) == site.folder_key(account_folder)
                and expected in actual.parents)
    except (OSError, RuntimeError, ValueError):
        return False


def row_category(d: dict, title: str) -> str:
    """The category a listed row is recorded under, as _record_statement_doc
    reads it before the rules choose its words (site.filed_category)."""
    return site.filed_category(dict(d, title=title))


def listed_key(d: dict) -> str:
    """The key of the document a listed row names, before it is numbered,
    as _record_statement_doc reads the row. A history moved to another
    computer carries no discovery.json, and told_apart finds each saved
    number by this key then."""
    title = tidy(d.get("title")) or "Statement"
    return Document(title=title, category=row_category(d, title),
                    date=(d.get("date") or "").strip(), account=tidy(d.get("account")),
                    tab=tidy(d.get("tab"))).key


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
        # A local folder name only, not a tab name or part of a document key.
        self.home_account_folder = self.config.get("home_account_folder", "")
        if (not isinstance(self.home_account_folder, str)
                or (self.home_account_folder
                    and site.tab_folder(self.home_account_folder) != self.home_account_folder)):
            raise SystemExit("home_account_folder must be one safe folder name, or an empty string")
        ensure_owner(self.config, cfg_path)
        site.set_private_words([self.config.get("owner", ""), self.home_account_folder])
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
        self._reserved_home_names = self._reserved_home_folders()
        if self.home_account_folder and self._folder_claims.get(
                site.folder_key(self.home_account_folder), set()) - {""}:
            raise SystemExit("home_account_folder matches another account's folder")
        self.rules = doc_types.load_rules()
        # Which Postbox tab is the home account, as a digest, never its name
        # (#169). A Postbox whose plain address opens another tab than the
        # one remembered here stops rather than file another account's
        # documents as the home account's.
        self.accounts_json = self.paths.root / ACCOUNTS_FILE
        home, salt = self._home_remembered()
        # A salt of this install's own, so one fingerprint cannot be looked
        # up across installs. Written with the first home seen
        # (_remember_home).
        self._home_salt = salt or secrets.token_hex(16)
        site.remember_home(home, self._home_salt)
        # Choosing the one row that shows a selected account, among several
        # rows of links, is off unless the person turned it on (#169).
        site.set_marked_row_opt_in(self.config.get("read_marked_account_row"))

        self._pw = None
        self._browser = None
        self._context = None
        self._work_page = None
        self._cdp_mode = False
        self._said_section = False
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "discovered": 0, "statements": 0, "tax_documents": 0,
            "other": 0, "skipped_completed": 0, "skipped_out_of_scope": 0,
            "manual_review": 0, "failed": 0, "duplicate_filenames": 0,
            "validation_failures": 0, "dates": [], "new_files": [],
        }

    # -- infrastructure ----------------------------------------------------

    def _home_remembered(self) -> tuple:
        """The home account's tab digest an earlier run wrote and its salt,
        or ("", "") when there is none or the file cannot be read as one."""
        try:
            data = whole_json(json.loads(self.accounts_json.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return "", ""
        if not isinstance(data, dict):
            return "", ""
        home, salt = data.get("home"), data.get("salt")
        if not (isinstance(home, str) and re.fullmatch(r"[0-9a-f]{32}", home)
                and isinstance(salt, str) and re.fullmatch(r"[0-9a-f]{32}", salt)):
            return "", ""
        return home, salt

    def _remember_home(self) -> None:
        """Write down the home account's tab this listing saw, the first
        time one is seen."""
        seen = site.home_seen()
        # One remembered already is kept. A listing that saw another home
        # stopped before it got here (ing_site._check_home). A section word
        # 0.71.0 remembered as the home is replaced (#169).
        if not seen or (self._home_remembered()[0] and not site.home_was_section()):
            return
        atomic_write_text(self.accounts_json,
                          json.dumps({"home": seen, "salt": self._home_salt}) + "\n")

    @staticmethod
    def _shown_key(doc) -> str:
        """A record's key for a log line or the screen, with the account tab,
        a person's name, left out (#169)."""
        if not doc.tab:
            return doc.key
        return doc.key.replace("@%s:" % sanitize_component(doc.tab), "@(account tab):", 1)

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
            # Reuse the person's own tab on ING's site, the page they
            # left open for this. With none open, a tab of this run's own is
            # opened, never a tab of another site, since the session is a
            # cookie a new tab shares (tabs.new_tab). Matched on the parsed
            # host, never a substring, since "provider.com" in an address also
            # matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            banking = [p for p in live if site.on_documents_page(p)]
            mine = banking or [p for p in live if site.is_safe_url(p.url or "")]
            # Of several, one that does not look signed out, then the most
            # recently used, never simply the first (tabs.pick, #272).
            self._work_page = tabs.pick(ctx, mine, site.looks_signed_out,
                                        self.config.get("cdp_url"))
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self.requests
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
            print("\n!! ING appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9308")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,   # ING's bot management turns a bare Chromium away
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, open the Postbox, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in ING browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        # A banking.ing.de address without a sign-in form says nothing of
        # the session. ING showing its Postbox list does.
        listed = False
        if ok and not challenge:
            try:
                listed = site.answers_its_list(page)
            except (site.SessionExpired, site.ListStopped) as e:
                log.info("the Postbox list did not answer: %s", type(e).__name__)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but ING shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif listed:
            print("Success: connected, and ING shows your Postbox list.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Postbox list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything ING asks there yourself. If it shows your account, open")
            print("the Postbox in it, then run --diagnose.")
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


    def _numbered(self, rows: List[dict]) -> list:
        """Each row's number among the documents sharing its kind, title,
        date and account, and whether that surely names it, as (number, sure).
        Discover and each download's look at a recent listing are both
        numbered here, so the two agree on which row is which document.

        A number stays with the document it was given to, by the id it was
        saved under first (paperpull_core.keys.told_apart), so a list in
        another order or a new row ahead of one saved moves nothing. A
        document this run saved is not counted as saved here, since an id
        may last no longer than one list.

        Numbered by every field the key holds but the number (ALIKE), each
        row by the kind its record holds (site.filed_category), so a row
        and its record are alike."""
        alike = ("title", "date", "account", "category", "tab")
        saved = {key: rec for key, rec in self.progress.data.items()
                 if saved_copy.holding(self, key)}
        filed = [dict(r, category=site.filed_category(r)) for r in rows]
        return _told_apart(filed, self.discovery.data, fields=alike, id_field="item_id",
                           saved=saved, key_of=listed_key)

    def _record_statement_doc(self, d: dict, occurrence: int = 0, sure: bool = True) -> int:
        """Record one Postbox row {title, date, account, category, item_id, client_id}. Returns 1 if new.
        A row that cannot be told apart from one saved keeps no id
        (keys.told_apart), so it is never downloaded in its place."""
        title = tidy(d.get("title")) or "Statement"
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        if d.get("category"):
            # The row's document type says which kind a document is
            # (site.classify). Rules only choose the wording inside the filename.
            category = d["category"]
            if confidence != doc_types.HIGH or summary in ("", "Other Document", "Document"):
                summary = storage.FALLBACK_SUMMARY.get(category, "Dokument")
            confidence = confidence or "high"
        # The same as row_category, which listed_key reads a row by.
        if category == doc_types.OTHER and re.search(r"statement|kontoauszug", title, re.I):
            category = doc_types.STATEMENT
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        date = (d.get("date") or "").strip()
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        account = re.sub(r"\s+", " ", (d.get("account") or "")).strip()
        acct_short = re.sub(r"\b(COMBINED|ACCOUNTS?)\b", "", account, flags=re.I)
        acct_short = re.sub(r"\s+", " ", acct_short).strip()
        if acct_short.isupper():
            acct_short = acct_short.title()
        full_summary = f"{summary} - {acct_short}" if acct_short else summary
        doc = Document(title=title, category=category, summary=full_summary,
                       date=date, confidence=confidence, account=account,
                       date_text=date, item_id=d.get("item_id", "") if sure else "",
                       client_id=d.get("client_id", ""), occurrence=occurrence,
                       href=d.get("href", ""), tab=tidy(d.get("tab")),
                       account_folder=((d.get("account_folder") or "")
                                       if d.get("tab") else self.home_account_folder))
        existing = self.discovery.get(doc.key)
        if existing is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        updates = {}
        if doc.item_id and existing.get("item_id") != doc.item_id:
            updates.update(item_id=doc.item_id, client_id=doc.client_id)
        if not doc.tab and (existing.get("account_folder") or "") != doc.account_folder:
            updates["account_folder"] = doc.account_folder
        if updates:
            self.discovery.update(doc.key, updates, save=False)
        return 0


    def cmd_discover(self, quiet: bool = False, *, finish: bool = True) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        if not site.ensure_statements(page):
            self.check_session(page)
            if not site.ensure_statements(page):
                self.write_failure("open the documents list", "the postbox could not be reached")
                print("Could not reach the ING Postbox. Sign in in the browser (the tab")
                print("should be on banking.ing.de), then try again.")
                # Nothing was listed, so this run stops here rather than finish
                # clean, as a Resume after it does (paperpull_core.listing).
                raise SystemExit(0)
        self.check_session(page)
        if self.stats.get("mode") == "resume":
            # Before a list is opened, which puts ING's own period back.
            self._period_before = site.period_shown(page)
            if self._period_before == site.TEN_YEARS:
                print("\nEach list opens at ING's own period again, so apply ten years when asked.")

        # The Postbox and its archive, read from the page as it shows them.
        # Two documents can share a title and a date (a statement and its
        # supplement, say), so the nth such pair is keyed with its number.
        try:
            raw = site.collect_documents(page, keep=scope.period_filter(self.args, self.config),
                                         config=self.config,
                                         reserved_home_folders=self._reserved_home_names)
        except site.SessionExpired as e:
            log.info("the list answered as signed out: %s", type(e).__name__)
            self.session_ended()
        except site.ListStopped as stop:
            # Nothing of this listing is recorded, and the listing stays
            # noted as one that stopped, so neither this run nor a Resume
            # calls it whole.
            facts = site.tab_stop_facts(stop)
            if facts.get("why") == "two rows of account tabs" and site.marked_row_offered():
                print("   One of the rows of links shows exactly one link selected. If you have")
                print("   checked that it is your account switcher, the README explains the")
                print("   setting read_marked_account_row, which reads that row's accounts.")
            if self.stats.get("mode") == "resume":
                self.list_changed(stop)
            print(f"\n!! The ING list could not be read whole, since {stop}.")
            print("   Nothing from this listing is recorded, and this run stops rather than")
            print("   call the list read. Look at the browser window, then run it again.")
            if site.tabs_not_read():
                # The original home-only fallback is not a complete
                # maximum-period listing. Keep its specific diagnostics,
                # but do not record any of the unverified accounts.
                print("   The account tabs could not be verified. No account from this listing was recorded.")
                self.write_failure("read the account tabs", "the account tabs could not be read",
                                   tabs=facts)
            else:
                self.write_failure("read the documents list", "the list stopped partway",
                                   tabs=facts)
            raise SystemExit(1)
        unread_tabs = site.tabs_not_read()
        if unread_tabs and site.manual_views_read():
            print("\n!! The ING list could not be read whole because the account tabs")
            print("   could not be verified.")
            self.write_failure("read the account tabs", "the account tabs could not be read",
                               tabs=site.tab_stop_facts(unread_tabs[0]))
            listing.read_partial(self, finish=True)
        for label in site.account_folders_read():
            self._folder_claims.setdefault(label, set()).add(label)
        log.info("ING: %d document(s) in the Postbox", len(raw))
        # A document with no date the app can read has no key, so it is
        # left out of the list and said here rather than vanish.
        left_out = site.undated()
        if left_out:
            self.stats["undated"] = left_out
            print(f"\n!! {left_out} document(s) in the ING list carry no date this app can read,")
            print("   so they are left out and nothing is saved for them. Open them in the")
            print("   Postbox yourself. Everything else is listed.")
        # Rows passed over are said too, by why, rather than vanish.
        passed = site.skipped()
        for why, lines in SKIPPED_SAID.items():
            if passed.get(why):
                print(f"\n!! {passed[why]} document(s) in the ING list {lines[0]}")
                for line in lines[1:]:
                    print(f"   {line}")
        n_new = 0
        # Which of several documents sharing a kind, a title, a date and an
        # account this is. The number used to follow the order the provider answered
        # in, so if that order ever changed, the document already downloaded
        # took the other one's number and was skipped as done while the
        # other was fetched again beside it. A number now stays with the id
        # it was given to (keys.told_apart).
        for d, (occ, sure) in zip(raw, self._numbered(raw)):
            n_new += self._record_statement_doc(d, occ, sure)
        self.discovery.save()
        # Which period the list covered, for Resume to compare (#378).
        listing.covers(self, site.period_read())
        # Keep the home rows from a first run with unreadable tabs. Its
        # listing stays incomplete so Resume still calls for a new list.
        if not unread_tabs:
            listing.read_whole(self)
        self._remember_home()
        self.stats["discovered"] = len(self.discovery.data)
        # With account tabs, how many documents each account's lists had,
        # by its place, never its name (#169).
        per_account = site.accounts_read()
        if len(per_account) > 1:
            print(f"\nING shows {len(per_account)} accounts as tabs, each read on its own:")
            for n, count in enumerate(per_account, 1):
                which = "the one the Postbox opens on" if n == 1 else f"tab {n}"
                print(f"  Account {n} ({which}): {count} document(s) listed")
        # Rows of links beside the account tabs, passed over as not an
        # account's, are said, so a row that does hold accounts is never
        # left unread in silence (#169).
        if not quiet and site.rows_passed_over() and len(per_account) > 1:
            n = site.rows_passed_over()
            rows = "another row" if n == 1 else f"{n} other rows"
            print(f"\nING also showed {rows} of links beside the account tabs, which this run")
            print("   did not read as accounts. If an account of yours is missing from the")
            print("   list above, run Diagnose with the Postbox open and attach its support")
            print("   report to the ING issue.")
        # A Postbox with no row of account tabs at all is read for the
        # account it opens on, which is said too, so a person whose other
        # accounts ING draws some other way is never left to guess (#169).
        # With one account in ING that is all there is, which the notice
        # says first, so it never reads as a fault.
        if (not quiet and site.no_account_tabs() and len(per_account) <= 1
                and not unread_tabs):
            print("\nING showed no account tabs above the Postbox, so the account it opens on")
            print("   was read, as always. With one account in ING that is all there is and")
            print("   nothing is wrong. If you hold other accounts in ING, a child's say, run")
            print("   Diagnose with the Postbox open and attach its support report to the")
            print("   ING issue.")
        # Tabs shown that this run could not read leave the other accounts
        # unread, which is said, never passed over (#169).
        for why in unread_tabs:
            print(f"\n!! Only the account the Postbox opens on was read, since {why}.")
            print("   Any other account behind a tab was not read this run. Run Diagnose with")
            print("   the Postbox open and attach its support report to the ING issue.")
        if unread_tabs and site.marked_row_offered() and not quiet:
            print("   One of the rows of links shows exactly one link selected. If you have")
            print("   checked that it is your account switcher, the README explains the")
            print("   setting read_marked_account_row, which reads that row's accounts.")
        if unread_tabs:
            # The step and reason stay words the failure file keeps, and
            # which why it was goes beside them as a fixed code (#169).
            self.write_failure("read the account tabs", "the account tabs could not be read",
                               tabs=site.tab_stop_facts(unread_tabs[0]))

        if not quiet:
            docs = [Document.from_dict(v) for v in self.discovery.data.values()]
            status = "partial" if unread_tabs else "complete"
            print(f"\nDiscovery {status}. Documents known: {len(docs)}")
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
        if unread_tabs:
            listing.read_partial(self, finish=finish)
        return n_new

    def _filing_root(self, path):
        """Find the lexical filing root, including previously used flat roots."""
        for root in self.paths.flat_documents_roots():
            if root in path.parents and self.paths.filed_here(path):
                return root
        return max((Path(root) for root in self.paths.filing_folders()
                    if Path(root) in path.parents), key=lambda root: len(root.parts),
                   default=None)

    def _reserved_home_folders(self):
        """Collect account ownership from both histories and the index.
        Empty owner means home; None means the owner cannot be established.
        A folder of uncertain ownership must not acquire another account."""
        self._folder_claims = {}
        self._path_claims = {}
        self._digest_claims = {}
        self._checked_folders = set()
        self._named_home_folders = set()

        def claim_path(raw, owners):
            raw = shared_folder.path_text(raw)
            if not raw:
                return
            path = Path(raw)
            self._path_claims.setdefault(path, set()).update(owners)
            root = self._filing_root(path)
            if root is not None and root != self.paths.manual_review:
                parts = path.relative_to(root).parts
                if len(parts) >= 2:
                    self._folder_claims.setdefault(site.folder_key(parts[0]), set()).update(owners)

        for store in (self.progress, self.discovery):
            for key, rec in store.data.items():
                if not isinstance(rec, dict):
                    continue
                tab = rec.get("tab")
                if not isinstance(tab, str) or not tab:
                    tab = key[1:].partition(":")[0] if key.startswith("@") else ""
                owner = site.folder_key(site.tab_folder(tab)) if tab else ""
                if owner:
                    self._folder_claims.setdefault(owner, set()).add(owner)
                elif isinstance(rec.get("account_folder"), str) and rec["account_folder"]:
                    self._named_home_folders.add(site.folder_key(rec["account_folder"]))
                self._digest_claims.setdefault(document_digest(key), set()).add(owner)
                claim_path(rec.get("pdf_path"), {owner})
        try:
            rows = self.index_csv._rows_for_names()
        except (OSError, ValueError, csv.Error):
            # As in the core's recorded-name lookup, a held index must not
            # stop an unrelated command. Keep the claims from the histories.
            # Adopting a named home folder still refuses unknown files.
            rows = []
        for row in rows:
            raw = row.get("PDF Full Path")
            if raw:
                claim_path(raw, self._row_owners(row))
        # A known former home folder stays reserved even with the option
        # cleared. An ownerless index row alone is not evidence that an
        # ordinary account used this new option.
        return {label for label, owners in self._folder_claims.items()
                if "" in owners or (self.home_account_folder and None in owners)}

    def _row_owners(self, row):
        owners = set(self._path_claims.get(Path(row["PDF Full Path"]), ()))
        owners.update(self._digest_claims.get(row.get(DOCUMENT_KEY_COLUMN), ()))
        return owners or {None}

    def _destination_ok(self, root, path, required, owner):
        """Use the same account boundary for downloading, renaming and moving.
        Adopting a named home folder must not silently take over unknown
        files. Ordinary account folders can still hold hand-saved PDFs.
        The flat kind root is not an account folder."""
        root, path = Path(root), Path(path)
        try:
            parts = path.relative_to(root).parts
            if len(parts) < 2:
                return not required and path.resolve().parent == root.resolve()
            label = parts[0]
            if not _in_account_folder(path, root, required or label):
                return False
            if owner is None:
                return False
            claims = self._folder_claims.setdefault(site.folder_key(label), set())
            # The home account requires a folder only when it is a named home
            # folder, the configured one or one an earlier run used. A folder
            # of an ordinary naming pattern (such as {year}) is not required
            # for it, so it is never taken for one (#410).
            adopting_home = owner == "" and bool(required)
            # Known conflicting owners are always refused. An index-only row
            # of unknown ownership must not block ordinary filing; the core
            # still chooses a free filename.
            allowed = ({owner} if adopting_home or (owner and self.home_account_folder)
                       else {owner, None})
            if claims - allowed:
                return False
            first = root / label
            # Only a named home folder needs the extra check for files left
            # without a ledger. Walk without following links and fail closed.
            if adopting_home and first not in self._checked_folders:
                def denied(error):
                    raise error
                try:
                    first.stat()
                except FileNotFoundError:
                    # A new account folder will be created by the caller.
                    pass
                else:
                    # Order cannot change this answer: any unknown or
                    # differently owned file is enough to refuse the folder.
                    if any(self._path_claims.get(Path(directory) / name, {None}) - {owner}
                           for directory, _subdirs, files in os.walk(first, onerror=denied)
                           for name in files if Path(name).suffix.lower() in (".pdf", ".zip")):
                        return False
                self._checked_folders.add(first)
            claims.add(owner)
            if owner == "":
                # A fresh Postbox read during Resume/download may reveal a
                # new child tab. It must see this reservation too.
                self._reserved_home_names.add(site.folder_key(label))
            return True
        except (OSError, RuntimeError, ValueError):
            return False

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        # Resume can use records listed before this option was set.
        for doc in docs:
            if not doc.tab:
                doc.account_folder = self.home_account_folder
        # 0.71.0 read a section of the Postbox as an account tab (#169), and
        # what it listed there is no account's document. Never sought again,
        # since no list shows it, and nothing of it is fetched or moved.
        section = [d for d in docs if d.tab and site.is_section(d.tab)]
        if section:
            docs = [d for d in docs if not (d.tab and site.is_section(d.tab))]
            if not self._said_section:
                self._said_section = True
                print(f"\n{len(section)} document(s) an earlier version listed under a Postbox "
                      "section, not an account, are left out. Nothing of them is fetched or moved.")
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
        """A tab on ING's site, never a tab of another site."""
        return tabs.on_its_site(self, site.is_safe_url, "ING",
                                self._open_documents)

    def _open_documents(self, page):
        """ING's documents page, opened by its address the way discovery
        opens it."""
        if not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)

    def process(self, docs: List[Document], dry_run: bool = False):
        if dry_run or not site.manual_views_read():
            return self._process_documents(docs, dry_run)
        try:
            page = self._on_its_site()
            with site.guarded_download_batch(page, self.config):
                groups = {}
                # Resolve with the original numbering across BOTH lists,
                # not the potentially stale client_id in discovery.json.
                for doc in docs:
                    if self._already_done(doc):
                        print("  Already downloaded and verified - skipping.")
                        self.stats["skipped_completed"] += 1
                        continue
                    try:
                        row = site.resolve_item(
                            page, doc.title, doc.date, doc.account, doc.occurrence,
                            item_id=doc.item_id, category=doc.category,
                            number_rows=self._numbered,
                            twins=_twins(doc.to_dict(), self.discovery.data, fields=ALIKE),
                            config=self.config, tab=doc.tab,
                            reserved_home_folders=self._reserved_home_names)
                        if row is None:
                            raise RuntimeError("the Postbox no longer lists this document")
                    except (site.ListStopped, site.SessionExpired):
                        raise
                    except Exception as e:
                        log.info("Could not resolve a document: %s", type(e).__name__)
                        self._record(doc, State.FAILED, notes=str(e))
                        self.stats["failed"] += 1
                        continue
                    groups.setdefault((row["source"], row.get("tab") or ""), []).append(doc)
                total = sum(len(group) for group in groups.values())
                offset = 0
                account_stop = None
                try:
                    for i, ((source, tab), group) in enumerate(groups.items(), 1):
                        print(f"\nING: confirming download list {i}/{len(groups)} ({source}, {len(group)} documents).")
                        site.activate_guarded_download_area(page, source, tab, self.config)
                        try:
                            self._process_documents(group, offset=offset, total=total)
                        except site.AccountListStopped as stop:
                            account_stop = stop
                            if getattr(self.args, "redownload", False):
                                print("\n!! Some documents in this account's list were not taken. To get them, apply")
                            else:
                                left = sum(not self._already_done(doc) for doc in group)
                                print(f"\n!! Documents left in this account's list: {left}. To get them, apply")
                            print("   the maximum-period filter again on the next run.")
                        offset += len(group)
                except site.ListStopped:
                    # list_changed notes the listing as stopped.
                    raise
                except BaseException:
                    # A sign-out, Ctrl+C or any other end after an account's
                    # list stopped must not leave the listing noted whole.
                    if account_stop is not None:
                        listing.started(self)
                    raise
                # The other lists are done, so the run now ends as stopped.
                if account_stop is not None:
                    self.list_changed(account_stop)
        except site.SessionExpired:
            self.session_ended()
        except site.ListStopped as stop:
            self.list_changed(stop)

    def _process_documents(self, docs: List[Document], dry_run: bool = False,
                           *, offset: int = 0, total: Optional[int] = None):
        total = len(docs) if total is None else total
        for i, doc in enumerate(docs, offset + 1):
            print(f"\n[{i}/{total}] {doc.date or '(no date)'}  "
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
                page = site.guarded_download_page(self.config) or self._on_its_site()
                self.download_one(page, doc, filename)
            except KeyboardInterrupt:
                print("\nInterrupted. Progress saved; run --resume to continue.")
                raise
            except site.SessionExpired:
                print("Stopped. Everything downloaded so far is saved.")
                self.session_ended()
            except site.AccountListStopped:
                raise
            except site.ListStopped as stop:
                # The list, read again for this document, could not be read
                # whole. Every document after it reads the same list, so the
                # run stops here, with nothing recorded against this one.
                self.list_changed(stop)
            except Exception as e:
                log.error("Document download failed: %s", type(e).__name__)
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
            self._delay()

    def session_ended(self) -> None:
        """Stop the run because ING answered the list as signed out.
        Progress is saved and the run ends as one that stopped (tabs.stop)."""
        self.stats["session_expired"] = 1
        tabs.stop(self, [
            "ING answered the list as signed out, so this run stops here.",
            "Everything saved so far is kept. Sign in again in the open browser",
            "window, then run this again.",
        ])

    def list_changed(self, stop) -> None:
        """Stop the run because the list could not be read again while a
        document was sought. Nothing is recorded against the document, and
        the run leaves as one whose list did not end whole, which only a run
        that lists carries on from (listing.read_again_stopped)."""
        log.info("the list could not be read again: %s", stop)
        self.write_failure("read the documents list again", "the list stopped partway",
                           tabs=site.tab_stop_facts(stop))
        page = getattr(self, "_work_page", None)
        if page is not None and not tabs.on_site(page, site.is_safe_url):
            said = "The ING tab you signed in with is not open, so this run stops here."
        else:
            said = "The ING list could not be read again whole (%s), so this run stops here." % stop
        listing.read_again_stopped(self, said)

    def download_one(self, page, doc: Document, filename: str):
        """Download one document PDF straight to its final path.

        The document's own row is found again in a recent listing, by its
        title, date and account and the number Discover gave it, and its
        PDF is fetched by the download link the Postbox shows for that row
        now. Nothing is pressed.
        """
        confirmed = site.guarded_download_page(self.config)
        if confirmed is None:
            self.check_session(page)
        elif confirmed is not page:
            raise site.ListStopped("the confirmed download tab changed")
        folder = self.paths.folder_for(doc.category)
        # The last of the document id, used only if the name is taken (#49,
        # #43). ING's Postbox shows no id that lasts, so document_id is empty
        # and two documents alike on one day are told apart by " (2)", as
        # unique_path does for any record with no id (renaming.told_apart_by).
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=(doc.document_id or "")[-6:])
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1
        required = site.tab_folder(doc.tab) if doc.tab else doc.account_folder
        if not doc.tab and self.stats.get("mode") == "resume" and out_path.is_relative_to(folder):
            parts = out_path.relative_to(folder).parts
            if len(parts) > 1 and site.folder_key(parts[0]) in site.account_folders_read():
                raise site.ListStopped("the home account's file name pattern uses another account's folder")
        if ((doc.tab and not required) or not self._destination_ok(
                folder, out_path, required, site.folder_key(required) if doc.tab else "")):
            # A document with an account folder is filed there or not at all.
            # The naming core leaves a name in the folder of its kind
            # when the folder would leave no room under max_path_length, and
            # there it would sit among the home account's documents (#169).
            self._record(doc, State.FAILED,
                         notes="Its account's folder could not be used, so nothing was saved")
            self.stats["failed"] += 1
            print("  !! This account's folder could not be used here (ownership, access or path length).")
            print("     Nothing was saved, and the next run tries it again.")
            return

        # Each PDF is fetched from inside the Postbox page, by the link its
        # row shows. Nothing is clicked. The document is looked up again by
        # kind, account and date first.
        if confirmed is None and not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)
        # How many documents alike the app knows, this one among them, so a
        # row found by its number alone is taken only when the listing shows
        # as many (site.resolve_item).
        alike = _twins(doc.to_dict(), self.discovery.data, fields=ALIKE)
        try:
            saved = site.download_document(page, doc.title, doc.date, out_path,
                                           item_hint=doc.item_id,
                                           client_hint=doc.client_id,
                                           occurrence=doc.occurrence,
                                           account=doc.account,
                                           category=doc.category,
                                           number_rows=self._numbered, twins=alike,
                                           config=self.config, tab=doc.tab,
                                           reserved_home_folders=self._reserved_home_names)
        except site.SessionExpired:
            # The tab, or the list opened again after the document was
            # refused, shows ING's sign-in page. Stop the whole run.
            # Continuing would file every remaining document as "manual
            # review" and finish looking successful while having saved
            # nothing.
            print("\n  !! ING answered as signed out instead of with the document.")
            print("     Your session has expired. Sign in again in the open")
            print("     browser, re-list your statements, then run Resume.")
            self.stats["session_expired"] = 1
            raise
        if not saved:
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render')
            self.stats["failed"] += 1
            print("  Could not capture this document. Nothing was saved, and the next run tries it again.")
            return
        # The id its bytes came from, which may not be the one discovery
        # kept. A later list knows the saved document by it.
        doc.item_id = saved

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
            log.info("Opened a ZIP containing one PDF")

        self._path_claims.setdefault(out_path, set()).add(
            site.folder_key(site.tab_folder(doc.tab)) if doc.tab else "")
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
        if tabs.on_site(page, site.is_safe_url):
            self.journal.checkpoint('a document is saved', page=page)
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
            # The list the document was read from. Its own link changes with
            # every look at the Postbox, so it is never kept.
            "Source URL": doc.href,
            "Classification Confidence": doc.confidence,
            "Downloaded At": now_iso() if doc.pdf_filename else "",
            "Verified At": now_iso() if doc.pdf_pages else "",
            "Processing Status": processing,
            "Notes": notes,
        }])

    # -- modes -------------------------------------------------------------

    def _finish_partial_download(self, finish=None):
        try:
            (finish or (lambda: listing.finish_partial(self)))()
        except ListNotRead as stop:
            if self.stats["failed"]:
                stop.code = 1
            raise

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
        self._finish_partial_download()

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
                problems.append(f"{self._shown_key(d)}: {saved_copy.tried(self, d.key)}")
            if state != State.COMPLETED.value:
                problems.append(f"{self._shown_key(d)}: {state} - {rec.get('notes', '')}")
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
            print(f"This downloads ALL available ING documents ({scope}).")
            print("Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        self.cmd_discover(finish=False)
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._finish_partial_download()

    def _another_period(self) -> bool:
        """Whether the last whole list may not cover the period ING shows
        now, so that nothing left to download does not mean nothing left. A
        period not known on either side counts as another. Reads the Postbox
        on screen as it stands, opening it only when neither list is shown. A
        session that has ended stops here, before the note is touched."""
        page = self.page()
        site.ensure_statements(page)
        self.check_session(page)
        shown, noted = site.period_shown(page), listing.last_period(self)
        if shown == noted and shown != site.UNKNOWN_PERIOD:
            return False
        print("\nThe last list may not cover the period ING shows now, so the lists are")
        print("read again first.")
        return True

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        docs, waiting = listing.resume_batch(self)
        cut_short = None
        if not self.args.dry_run:
            # A dry run asks nothing of the browser.
            cut_short = listing.before_resume(self)
            # A pending download may need the holder's filter again.
            if docs or self._another_period():
                self._period_before = ""
                self.cmd_discover(quiet=True, finish=False)
                if (self._period_before == site.TEN_YEARS
                        and site.period_read() != site.TEN_YEARS):
                    print("\n!! ING showed ten years before this run, and not every list was read at")
                    print("   ten years, so older documents may be missing. Run Discover and apply")
                    print("   ten years for each list when asked.")
                docs, waiting = listing.resume_batch(self)
                cut_short = None
        self._finish_partial_download(lambda: listing.resume(
            self, docs, lambda left: self.process(left, dry_run=self.args.dry_run),
            waiting=waiting, cut_short=cut_short))


    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.

        A naming scheme improves and the files on disk keep the old one.
        Nothing about them needs fetching, only their names are wrong, so
        nothing is asked of the provider here (#43, #49). A preview
        unless --apply is given."""
        self.stats["mode"] = "rename"
        apply_changes = bool(getattr(self.args, "apply", False))
        # Use the current setting only in the transient naming view. The
        # records describe saved files and must not change on a failed plan.
        required_folders = {}

        def rename_record(row, record):
            if record is None:
                return None
            if not record:
                # An index-only copy cannot safely be assigned to an account,
                # unless its row carries the key of a home account document,
                # as the older copy Download again leaves does. That one is
                # filed as the newer one is, in the home account's folder
                # when the setting names one (#410).
                path = Path(row["PDF Full Path"])
                if self._row_owners(row) == {""}:
                    if not self.home_account_folder:
                        return record
                    required_folders[id(row)] = self.home_account_folder
                    return {"account_folder": self.home_account_folder}
                if self.home_account_folder:
                    return None
                # Preserve the old behaviour for a flat file without this option.
                if self._reserved_home_names:
                    return None
                if not any(path.parent == Path(f) for f in self.paths.filing_folders()):
                    return None
                return record
            if not record.get("tab"):
                record = dict(record, account_folder=self.home_account_folder)
            folder = record.get("account_folder")
            required_folders[id(row)] = folder if isinstance(folder, str) else ""
            return record

        def rename_home(home, row):
            path = Path(row["PDF Full Path"])
            # A flat documents root can contain an account folder named
            # like a kind folder. Prefer the actual flat filing root.
            for root in self.paths.flat_documents_roots():
                if root in path.parents and self.paths.filed_here(path):
                    return root
            return home

        def pattern_folder(row):
            """The first folder today's naming pattern files a home account
            document in, "" for a pattern without folders."""
            record = next((rec for key, rec in self.progress.data.items()
                           if isinstance(rec, dict)
                           and document_digest(key) == row.get(DOCUMENT_KEY_COLUMN)), {})
            return site.folder_key(renaming.pattern_folder(row, record))

        def rename_folder_ok(home, name, where, row):
            if Path(home) == self.paths.manual_review:
                return True
            owners = self._row_owners(row)
            owner = next(iter(owners)) if len(owners) == 1 else None
            account_folder = required_folders.get(id(row), "")
            source = Path(row["PDF Full Path"])
            root = self._filing_root(source)
            if root is None:
                return False
            parts = source.relative_to(root).parts
            # A saved path must not have become an alias into another
            # account since the index recorded it.
            if len(parts) >= 2:
                if not _in_account_folder(source, root, parts[0]):
                    return False
            elif source.resolve().parent != root.resolve():
                return False
            if os.environ.get(renaming.MOVE_DOCUMENTS_ENV, "").strip() in ("1", "new"):
                # Move preserves the saved folder, not the current setting.
                account_folder = parts[0] if len(parts) >= 2 else ""
                # For the home account that is a folder only when it is a
                # named home folder. A naming pattern's own, {year} say, may
                # be left out where it has no room, and may hold files saved
                # there by hand (#410). With the setting on, a folder that is
                # neither may be a home folder an earlier version's Rename
                # used and wrote down nowhere, so it is checked like one.
                if (owner == "" and site.folder_key(account_folder) not in (
                        self._named_home_folders | {site.folder_key(self.home_account_folder)})
                        and (not self.home_account_folder
                             or site.folder_key(account_folder) == pattern_folder(row))):
                    account_folder = ""
            if owner and site.folder_key(account_folder) != owner:
                return False
            return self._destination_ok(home, where / "document.pdf",
                                        account_folder, owner)

        result = renaming.run_for(self, apply_changes=apply_changes,
                                  naming_record=rename_record, rename_home=rename_home,
                                  destination_ok=rename_folder_ok)
        self.stats["failed"] += result.failed
        if apply_changes:
            self._note_home_folder()

    def _note_home_folder(self) -> None:
        """Write the home account's folder into the record of each of its
        documents in that folder, as a download into it does. Rename moved
        them there without it, so once the setting was cleared a Move took
        the folder for an ordinary one and filed them beside another
        account's hand-saved PDFs (#410). Read from where each file is, so
        one an earlier version renamed is written down as well. The save on
        the way out writes the records."""
        if not self.home_account_folder:
            return
        for key, rec in list(self.progress.data.items()):
            if (not isinstance(rec, dict) or rec.get("tab") or key.startswith("@")
                    or rec.get("account_folder") == self.home_account_folder):
                continue
            raw = shared_folder.path_text(rec.get("pdf_path"))
            path = Path(raw) if raw else None
            root = self._filing_root(path) if path else None
            if root is None or root == self.paths.manual_review:
                continue
            parts = path.relative_to(root).parts
            if len(parts) >= 2 and (site.folder_key(parts[0])
                                    == site.folder_key(self.home_account_folder)):
                self.progress.update(key, {"account_folder": self.home_account_folder},
                                     save=False)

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
                      postmortem: dict = None, tabs: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke."""
        if self.stats.get("failure_files"):
            return
        extra = {}
        if postmortem:
            extra["postmortem"] = postmortem
        if tabs:
            # Why the account tabs were not read, a code and counts (#169).
            extra["tabs"] = tabs
        extra = extra or None
        # A checkpoint at the moment it gave up. It is also what makes the
        # journal when nothing had written to it yet, and every tester file
        # sent in on 2026-09-25 came back without one for that reason.
        # The holder may have navigated away. Keep earlier diagnostic counts,
        # but do not read a foreign page, including through the journal.
        page = getattr(self, "_work_page", None)
        if not on_site(page, site.is_safe_url):
            page = None
        try:
            if page is not None:
                self.journal.checkpoint("when the run gave up", page=page)
        except Exception:
            pass
        path = failure.write_failure(
            self.paths.diagnostics,
            command=self.stats.get("mode") or "run",
            step=step, reason=reason,
            page=page,
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            is_safe_url=site.is_safe_url,
            provider='ING', text=text, extra=extra)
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
        page = getattr(self, "_work_page", None)
        # The account tab facts a failure file keeps, numbers only, since
        # this is the file a person whose tabs were not found sends (#169).
        # Read only of a tab at an address this app reads, asked before and
        # after as the survey itself asks (#453).
        reads = tabs.TabReads(page, site.is_safe_url)
        facts = site.survey_tab_facts(page) if page is not None and reads.reads() else {}
        if facts and not reads.reads():
            facts = {}
        failure.write_survey(
            self.paths.diagnostics,
            page=page,
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            provider='ING',
            extra={"tabs": facts} if facts else None)

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('ING', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        try:
            tab.sure()
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
            if info["signed_out"]:
                raise site.SessionExpired("Sign in to ING before running Diagnose.")
            if info["challenge"]:
                raise RuntimeError("Resolve the security challenge before running Diagnose.")
            # The survey reads the current page without clicking anything.
            info["survey"] = site.survey(page)
            try:
                # Only the list on screen, as it stands. Diagnose neither moves
                # the tab nor scrolls it.
                # The years a run asks for as well as its kinds
                # (test_every_diagnose_lists_as_its_discover_does).
                docs = site.collect_documents(
                    page, keep=scope.period_filter(self.args, self.config),
                    config=self.config, navigate=False)
            except site.NotShownEmpty:
                # The list on screen shows only ING's notice that nothing
                # matches, as it stands, where a search or filter of the
                # person's own may be set. Said, not taken for an error.
                info[Fixed("only_the_notice")] = True
                docs = []
            except Exception as e:
                info[Fixed("collect_error")] = "%s: %s" % (type(e).__name__, e)
                docs = None
            info["collected"] = len(docs) if docs is not None else None
            info[Fixed("undated")] = site.undated()
            info[Fixed("skipped")] = site.skipped()
            info["samples"] = []
            for d in (docs or [])[:12]:
                cat, summ, _ = doc_types.classify_document(d.get("title", ""), self.rules)
                # The category a run files the row under, from its document
                # type (site.classify), not the rules' guess from its title.
                cat = site.filed_category(d) or cat
                info["samples"].append({
                    "title": (d.get("title") or "")[:90],
                    "date": d.get("date", ""),
                    "category": cat, "summary": summ})
            # No screenshot. A bank page shows balances, and a
            # PNG of it would sit in Diagnostics where it is easy to attach to
            # a bug report by accident.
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
        if tab.skipped:
            # The counts below are of a tab that was read. One that was not,
            # or that left while it was, has been said already
            # (tabs.TabReads.keep).
            return
        sv = info.get("survey") or {}
        print(f"Pages surveyed: {len(sv.get('pages', []))}   "
              f"JSON/PDF responses seen: {len(sv.get('responses', []))}")
        if "error" in info:
            print("Survey failed. Sign in and resolve any security prompt yourself,")
            print("then check the detailed file and try again.")
            raise SystemExit(1)
        structure = sv.get("postbox_structure") or {}
        if structure.get("inspected"):
            print(f"Postbox DOM: {shape_tree(structure['rows'], words)} rows, "
                  f"{shape_tree(structure['rows_with_download'], words)} with a download link, "
                  "on the page on screen only.")
            print(f"  {shape_tree(structure['rows_with_parseable_date'], words)} readable dates, "
                  f"{shape_tree(structure['statement_candidates'], words)} possible statements "
                  f"and {shape_tree(structure['tax_candidates'], words)} possible tax documents.")
            print(f"  {shape_tree(structure['unread_rows'], words)} marked unread, "
                  f"{shape_tree(structure['pagination_controls'], words)} paging controls.")
            if not structure["table_present"]:
                print("The expected Postbox table was not found, so the row count may be incomplete.")
            if structure["truncated"]:
                print("The Postbox DOM census reached its limit, so the counts are incomplete.")
        elif structure:
            print("Postbox DOM not inspected. Open the Postbox in the browser and try again.")
        if "collect_error" in info:
            print("Rows collected: unavailable (the list could not be read, see the detailed file).")
        else:
            print(f"Rows collected: {shape_tree(info.get('collected', '?'), words)}")
            if info.get(Fixed("only_the_notice")):
                print("  The list on screen shows only ING's notice that nothing matches. A run")
                print("  opens the list by its own address first, which clears any search or")
                print("  filter, and reads the notice as an empty list only then.")
            passed = info.get(Fixed("skipped")) or {}
            print(f"  Left out: {shape_tree(info.get(Fixed('undated')), words)} without a "
                  f"readable date, {shape_tree(passed.get('unread'), words)} marked unread, "
                  f"{shape_tree(passed.get('no_link'), words)} without a download link, "
                  f"{shape_tree(passed.get('unclear'), words)} with several, "
                  f"{shape_tree(passed.get('refused'), words)} with one this app does not follow.")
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
                          provider='ING',
                          owner=self.config.get("owner", ""), include_html=True) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "ING Documents - run summary",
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
        description="Local supervised ING document downloader (read-only)")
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
    # A run that saved nothing must not look like a clean run. Previously any
    # outcome returned 0, so an expired session or a failed discovery ended
    # with a success code and only a log line to show for it.
    if app.stats.get("session_expired"):
        return 2
    if app.stats.get("failed") or app.stats.get("manual_review"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
