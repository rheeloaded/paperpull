"""Download the statement PDFs of a signed-in Santander Bank (United States) account."""
from __future__ import annotations

from paperpull_core import failure
from paperpull_core import listing, pressing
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
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import santanderus_site as site
from paperpull_core.keys import account_component as _account_component, is_done
from paperpull_core.models import State
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("santanderus_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}
# The note on a document left for a download by hand (santanderus_site.leaves_alone).
BY_HAND = "Left for a download by hand"


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Santander Bank document."""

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
        self.document_id = document_id    # the statement ID its row shows, mortgage list only
        # The account as its row names it, bank list only. `account` is the
        # one it is filed under, shared by a combined statement's accounts.
        self.listed_account = kw.get("listed_account", "")
        # Sticky "was successfully downloaded at least once" marker. Once set,
        # the document is never re-downloaded even if you delete the PDF (e.g.
        # after importing it into paperless-ngx).
        self.downloaded_ok = kw.get("downloaded_ok", False)
        # Left for a download by hand, since its STATUS is not one known to be
        # a statement or a tax form. Said on every run and never pressed, and no failure.
        self.by_hand = kw.get("by_hand", False)
        # Found earlier, and not in the list when it was last read to its end.
        self.unlisted = kw.get("unlisted", False)
        # One of two the list showed that cannot be told apart.
        self.ambiguous = kw.get("ambiguous", False)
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
        """The date, the name and what tells two apart, the bank's own
        statement ID or the account exactly as its row names it, so two names
        that differ in one character are two. No colon in the account can be
        read as the one before the ID."""
        account = "Unnamed" if self.document_id else (
            self.listed_account or self.account or "").replace("%", "%25").replace(":", "%3A")
        return f"{self.date}:{self.title}:{account}:{self.document_id}"

    @property
    def old_keys(self) -> set:
        """The keys earlier versions gave it, with the account as a file name
        holds it, whole or cut to forty characters and its last four."""
        account = sanitize_component("" if self.document_id else
                                     self.listed_account or self.account or "")
        return {f"{self.date}:{self.title}:{_account_component(account, limit)}:{self.document_id}"
                for limit in (40, len(account))}

    @property
    def listing(self) -> str:
        """Which of the two lists shows it."""
        return site.MORTGAGE if self.document_id else site.BANK

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


# The key an early version gave a mortgage row whose STATUS it could not read.
NO_STATUS_KEY = re.compile(r"[^:]*:\(no status\):Unnamed:[0-9]+")


def move_cut_keys(records: dict) -> int:
    """Move each record still under one of its old_keys to its own key, so a
    statement saved before the key held the whole account name stays saved.

    Only a record of the same statement can take another's place, and then a
    finished one is kept. The core's own move
    (keys.migrate_account_keys) knows only a key the last four were added to,
    and compares the account a document is filed under, which two bank
    accounts share here.

    What an early version wrote down for a row whose STATUS it could not read
    is taken out, since such a row is no document until a list read again
    shows what it is."""
    unread = [key for key in records if NO_STATUS_KEY.fullmatch(key)]
    for key in unread:
        del records[key]
    # Where each record goes is worked out before any is moved, since one
    # record's new key can be another's old one.
    own, goes = {}, {}
    for old, record in records.items():
        own[old], goes[old] = None, old
        try:
            doc = Document.from_dict(record)
            own[old] = doc.key
            if old in doc.old_keys:
                goes[old] = doc.key
        except Exception:
            continue
    while True:
        # One whose place is held by another statement's record stays where it
        # is, and then so does one that was to take the place it has.
        held = [old for old, new in goes.items()
                if new != old and goes.get(new) == new and own[new] != new]
        if not held:
            break
        goes.update((old, old) for old in held)
    moved = sum(new != old for old, new in goes.items())
    if moved:
        kept = {}
        for old in sorted(records, key=lambda old: goes[old] != old):
            new, record = goes[old], records[old]
            if new not in kept or (is_done(record) and not is_done(kept[new])):
                kept[new] = record
        records.clear()
        records.update(kept)
    return moved + len(unread)


def own_key(record) -> str:
    """The key a record's own words make, or "" for one that does not hold
    them all, as a history moved with --minimal does not."""
    try:
        if record["title"] and {"date", "listed_account", "document_id"} <= set(record):
            return Document.from_dict(record).key
    except Exception:
        pass
    return ""


def another_is_there(store: JsonStore, key: str) -> bool:
    """Whether the record under `key` says that it is another statement's."""
    return own_key(store.get(key)) not in ("", key)


TWO_IN_ONE_PLACE = (
    "Two statements claim one place in what this app has written down, so it cannot be told "
    "which of them was saved. Nothing was changed. Please say so on GitHub, without attaching "
    "progress.json or discovery.json, since they name your accounts.")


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
        # The account holder's name leaves in no file made to be shared, even
        # where its parts are ordinary words on the fixed list.
        site.set_private_words([self.config.get("owner", "")])
        self.paths = Paths(Path(self.config["output_dir"]))
        self.paths.ensure()
        self._setup_logging()

        self.progress = JsonStore(self.paths.progress_json, self.paths.backups)
        self.discovery = JsonStore(self.paths.discovery_json, self.paths.backups)
        self.progress.load()
        self.discovery.load()
        stores = (self.progress, self.discovery)
        unread = any(NO_STATUS_KEY.fullmatch(key) for store in stores for key in store.data)
        # So no Resume calls the job complete, also after a run of one year.
        # A note that cannot be written stops the run, the records as they are.
        if unread and not listing._note(self, False, **{listing.WHOLE_AT: listing._whole_at(self)}):
            raise SystemExit("PaperPull could not write to its output folder. Close any program that "
                             "has a file of it open, then run this again.")
        moved = [move_cut_keys(store.data) for store in stores]
        if any(another_is_there(store, own_key(record)) for store in stores
               for held in stores for record in held.data.values()):
            raise SystemExit(TWO_IN_ONE_PLACE)
        for store, n in zip(stores, moved):
            if n:
                store.save(backup=True)
        self.index_csv = CsvFile(self.paths.document_index_csv,
                                 DOCUMENT_INDEX_COLUMNS, self.paths.backups, once=True)
        self.rules = doc_types.load_rules()

        self._pw = None
        self._browser = None
        self._context = None
        self._work_page = None
        self._began_in = None   # the person's tab this run began in
        self._cdp_mode = False
        self._opened = set()    # the lists this run has loaded
        self._closed = set()    # the lists none of which this run could read
        self._missing = {}      # the stop of each page that showed no list
        self._cut_short = False # whether any list was not read whole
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
            # The tab the run works in, while it is on the site.
            if not tabs.on_site(self._work_page, site.is_safe_url):
                mine = [p for p in ctx.pages if not p.is_closed() and site.is_safe_url(p.url or "")]
                listed = [p for p in mine if site.shows_statements(p)]
                if len(listed) > 1:
                    raise site.ListStopped("Leave only one Santander statements tab open.")
                self._work_page = tabs.pick(ctx, listed or mine, site.looks_signed_out,
                                            self.config.get("cdp_url"))
        elif self._work_page is None or self._work_page.is_closed():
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
        if not site.is_safe_url(page.url or ""):
            raise site.ListStopped(site.OPEN_IT)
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
            print("\n!! Santander Bank appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)

    def _stop_listing(self, error: site.ListStopped) -> None:
        for d in error.twice:
            # Passed over until a list read to its end shows it as one, since
            # a search finds only one of the two and cannot tell which.
            key = self._document(d).key
            if self.discovery.get(key) is not None:
                self.discovery.update(key, {"ambiguous": True})
        self.write_failure("read the documents list", error.reason)
        listing.read_again_stopped(self, str(error))

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in, and the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9343")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            # A bank's sign-in is the likeliest place to
            # turn a bare Chromium away, so the person's own Edge or Chrome
            # is tried first, in a profile of its own.
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print("Sign in. A run opens your statements pages in that tab itself.")
        print(f"Keep that tab open, then {after_sign_in()}.")

    def cmd_login(self):
        """Check the browser that was opened for manual sign-in."""
        print("Checking the connection to your Santander Bank browser...\n")
        page = self.page()
        if not site.is_safe_url(page.url or "") and tabs.is_own(page):
            # No tab of the person's was on the site, so the one this run
            # opened is sent to the sign-in page.
            site.open_sign_in(page)
        challenge = site.detect_security_challenge(page)
        listed = False
        if not challenge and not site.looks_signed_out(page):
            listed = site.shows_statements(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run Login.")
        elif not site.is_safe_url(page.url or ""):
            print("Connected, but no tab is on rolb.santanderbank.com. Open it in that")
            print("window and sign in yourself, then run Login again.")
        elif site.looks_signed_out(page):
            print("Connected, and the tab shows a sign-in page. Sign in there")
            print("yourself, answer any code it sends, and keep the window OPEN.")
        elif listed:
            print("Success. Signed in, and your statements list is on the page.")
        else:
            print("Connected to Santander. A run opens the statements pages in this tab itself.")
        self.close()

    def _in_scope(self, doc: Document) -> bool:
        a = self.args
        if not doc_types.wanted(doc.category, self.config):
            return False
        if a.type and doc.category.lower() != a.type.lower():
            return False
        return self._in_dates(doc.date)

    def _in_dates(self, day: str) -> bool:
        a = self.args
        if a.year and not (day or "").startswith(str(a.year)):
            return False
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not day or day < floor):
            return False
        if a.end_date and (not day or day > a.end_date):
            return False
        return True

    def _document(self, d: dict) -> Document:
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip() or "Statement"
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        return Document(title=title, category=category, summary=summary,
                        date=(d.get("date") or "").strip(), confidence=confidence,
                        document_id=d["document_id"],
                        listed_account=d["listed_account"],
                        account=site.FILED_UNDER[site.MORTGAGE if d["document_id"]
                                                 else site.BANK])

    def _record_document(self, doc: Document) -> int:
        """Record one listed document and return 1 if it is new."""
        if (doc_types.should_skip(doc.title, self.rules)
                or not doc_types.wanted(doc.category, self.config)):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        is_new = self.discovery.get(doc.key) is None
        self.discovery.update(doc.key, doc.to_dict(), save=False)
        return int(is_new)

    def _open(self, page, kind: str) -> None:
        """Show one list. The first time in a run its page is loaded anew,
        so a menu or a message left open over it is gone."""
        site.open_list(page, kind, again=kind not in self._opened)
        self._opened.add(kind)

    def _shows_its_list(self, page, kind: str) -> bool:
        """Open a page before anything is taken from it, and leave out one
        that shows no list, which the run says at its end
        (_stop_if_cut_short). It stops at once when no other page is left."""
        try:
            self._open(page, kind)
            return True
        except site.NoList as error:
            self._missing[kind] = error
        if set(self._missing) == set(self._pages()):
            raise self._missing[self._pages()[0]]
        print(f"{site.FILED_UNDER[kind]}: the page showed no list, so the run goes on without it.")
        self._closed.add(kind)
        self._cut_short = True
        self.write_failure("read the documents list", self._missing[kind].reason)
        return False

    def _pages(self) -> List[str]:
        """The statements pages this run opens, --only's one or the config's."""
        known = (site.BANK, site.MORTGAGE)
        if getattr(self.args, "only", None):
            return [self.args.only]
        asked = self.config.get("statement_pages")
        if not isinstance(asked, list) or not asked or any(k not in known for k in asked):
            raise SystemExit('"statement_pages" in config.json has to be a list of "mortgage", '
                             '"bank" or both.')
        return [k for k in known if k in asked]

    def _count_missing(self, kind: str, listed: List[Document]) -> int:
        """How many statements found earlier and not saved yet a list read to
        its end does not show. Each stays written down, since a page may have
        been passed over, and is marked so that no run looks for it, and
        stops there, until a list shows it again. Only one written down with
        a STATUS this app does not know gives way to the same ID and date
        under another, since that is the statement itself."""
        now, missing = {doc.key for doc in listed}, 0
        shown = {(doc.date, doc.document_id) for doc in listed if doc.document_id}
        for key, record in list(self.discovery.data.items()):
            doc = Document.from_dict(record)
            done = self.progress.get(key) or {}
            if key not in now and site.leaves_alone(doc.title) and (doc.date, doc.document_id) in shown:
                self.discovery.data.pop(key)
            elif (doc.listing == kind and key not in now and self._in_dates(doc.date)
                    and doc_types.wanted(doc.category, self.config)
                    and not done.get("downloaded_ok") and done.get("state") not in (
                        State.COMPLETED.value, State.PDF_VERIFIED.value,
                        State.NO_RECEIPT_AVAILABLE.value, State.CANCELED.value)):
                self.discovery.update(key, {"unlisted": True}, save=False)
                missing += 1
        return missing

    def cmd_discover(self, quiet: bool = False, finish: bool = True) -> int:
        # With finish=False the caller downloads what was read first, and
        # then stops for a list not read whole itself.
        listing.started(self)
        # Whether the list was read whole before this listing, as started() found it.
        whole_before = getattr(self, "_listing_before", None) is True
        keep = scope.period_filter(self.args, self.config)
        docs, n_new = [], 0
        try:
            page = self.page()
            self._began_in = None if tabs.is_own(page) else page
            lists = []
            for kind in self._pages():
                if not self._shows_its_list(page, kind):
                    continue
                listed = site.collect_documents(page, keep=keep, config=self.config,
                                                asked=self._in_dates)
                print(f"{site.FILED_UNDER[kind]}: {len(listed)} document(s) in the dates asked for.")
                lists.append((kind, listed))
                if listed.unread:
                    # What was read is kept and the run goes on, and stops
                    # at its end rather than finish (_stop_if_cut_short).
                    print(f"!! {listed.unread}")
                    self._cut_short = True
                    self.write_failure("read the documents list", listed.unread.reason)
                if listed.closed:
                    self._closed.add(kind)
        except site.ListStopped as error:
            self._stop_listing(error)
        lists = [(kind, listed, [self._document(d) for d in listed]) for kind, listed in lists]
        if any(another_is_there(store, doc.key) for _, _, found in lists for doc in found
               for store in (self.progress, self.discovery)):
            self._stop_listing(site.ListStopped(TWO_IN_ONE_PLACE, "two statements share one key"))
        for kind, listed, found in lists:
            # The mortgage list is one page, so what it does not show now would
            # only stop the run as it is looked for, also when a part is unread.
            missing = 0 if listed.closed or listed.unread and kind == site.BANK else (
                self._count_missing(kind, found))
            if missing:
                print(f"!! {missing} document(s) found earlier and not saved yet are not in the list "
                      f"for {site.FILED_UNDER[kind].lower()} now, so it is not known to be read "
                      "whole. They stay noted and are passed over until the list shows them again.")
                self._cut_short = True
                self.write_failure("read the documents list", "earlier statements are missing from the list")
            for doc in found if listed.unread else ():
                # The other of the two may be on the part that was not read.
                doc.ambiguous = bool((self.discovery.get(doc.key) or {}).get("ambiguous"))
            docs += found
        keys = [doc.key for doc in docs]
        if len(set(keys)) != len(keys):
            self._stop_listing(site.ListStopped(
                "Two statements cannot be told apart by their date, name and account.",
                "two statements share one key", [d.to_dict() for d in docs if keys.count(d.key) > 1]))
        for doc in docs:
            n_new += self._record_document(doc)
        print(f"{len(docs)} document(s) listed, {n_new} new.")
        by_hand = sum(site.leaves_alone(doc.title) for doc in docs)
        if by_hand:
            print(f"  {by_hand} of them have a STATUS this app does not know, so they will be "
                  "left for a download by hand.")
        self.discovery.save()
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing). One page
        # asked for by --only says nothing of the other, so it does not
        # clear the note of a run that stopped.
        # With years or dates set, read_whole puts back what the note said
        # before, and where no list was ever read whole that is nothing.
        one_page = self._one_page_only() and (
            not listing.scoped(self) or getattr(self, "_listing_before", None) is None)
        if not self._cut_short and not one_page:
            listing.read_whole(self)
        if not self._cut_short and one_page and whole_before:
            # As the last whole list left it, with the time it was read.
            listing._note(self, True, **{listing.WHOLE_AT: listing._whole_at(self)})
        self.stats["discovered"] = len(self.discovery.data)
        if finish:
            self._stop_if_cut_short()
        return n_new

    def _one_page_only(self) -> bool:
        """Whether --only leaves out a page the config asks for."""
        only = getattr(self.args, "only", None)
        return bool(only) and self.config.get("statement_pages") != [only]

    def _stop_if_cut_short(self) -> None:
        """A run that did not read the whole list did not finish, and must
        not read as a clean one, once it has used what came."""
        for kind, error in self._missing.items():
            left = sum(d.listing == kind and not (d.unlisted or d.ambiguous) and self._in_scope(d)
                       and not self._already_done(d)
                       for d in map(Document.from_dict, self.discovery.data.values()))
            print(f"\n!! {error}")
            if left:
                print(f"   {left} document(s) found there earlier stay pending.")
        if self._cut_short:
            print("\nNot all of Santander's statements list was read, so this run stops here "
                  "rather than finish.")
            # A Resume reads no list, so the panel offers a run that does.
            raise listing.say_unread(self)

    def _say_passed_over(self) -> int:
        """Say how many statements in scope with no PDF yet this run does not
        look for, and why, and answer how many."""
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if (d.unlisted or d.ambiguous) and self._in_scope(d)
                and d.listing in self._pages() and not self._already_done(d)]
        two = sum(d.ambiguous for d in docs)
        if two:
            print(f"!! {two} document(s) without a PDF are passed over, since the list showed two "
                  "that cannot be told apart by their date, name and account.")
        if len(docs) > two:
            print(f"!! {len(docs) - two} document(s) without a PDF are passed over, since the list "
                  "did not show them when it was last read.")
        return len(docs)

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        pages = [k for k in self._pages() if k not in self._closed]
        docs = [d for d in docs if d.listing in pages and not (d.unlisted or d.ambiguous)]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        docs = docs[:limit] if limit else docs
        # One page's documents and then the other's, so each opens once.
        return sorted(docs, key=lambda d: pages.index(d.listing))

    def _leave_by_hand(self, doc: Document) -> None:
        """A document whose STATUS this app does not know, left for the person
        (santanderus_site.leaves_alone). Nothing is pressed, the run goes on, and it is held, not failed, so later runs say it and pass
        it."""
        doc.by_hand = True
        self._record(doc, State.NO_RECEIPT_AVAILABLE, notes=BY_HAND)
        self._write_row(doc, BY_HAND, State.NO_RECEIPT_AVAILABLE.value)
        self.stats["by_hand"] += 1
        print("  Left alone. Its STATUS is not one this app knows, so its link was not "
              "pressed. Download it by hand from Statements & Documents.")

    def _held_by_hand(self, doc: Document) -> bool:
        """Whether an earlier run left this document for a download by hand,
        which is said here every time. --redownload asks for it again."""
        if getattr(self.args, "redownload", False):
            return False
        if not (self.progress.get(doc.key) or {}).get("by_hand"):
            return False
        self.stats["by_hand"] += 1
        print("  Left for a download by hand, as its STATUS is not one this app "
              "knows. Nothing is pressed.")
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
        """The tab the next document is taken in, the one the run began in.
        Another can be signed in as somebody else, whose statements would be
        filed as this person's, so the run stops rather than go on in it."""
        page = tabs.on_its_site(self, site.is_safe_url, "Santander Bank")
        if self._began_in is None:
            self._began_in = page
        elif page is not self._began_in:
            tabs.stop(self, [
                "The Santander Bank tab this run began in was closed, or shows another site.",
                "Another tab may be signed in as somebody else, so nothing was asked in it.",
                "Sign in with login.bat, keep the window open, and run this again."])
        return page

    def process(self, docs: List[Document], dry_run: bool = False, before: int = 0, total: int = 0):
        # A Resume hands over one page's documents at a time, with how many
        # came `before` them of its `total`.
        for i, doc in enumerate(docs, before + 1):
            print(f"\n[{i}/{total or len(docs)}] {doc.date or '(no date)'}  "
                  f"{doc.category}  {doc.summary}")
            if self._held_by_hand(doc):
                continue
            if self._already_done(doc):
                print("  Already downloaded and verified - skipping.")
                self.stats["skipped_completed"] += 1
                continue
            if site.leaves_alone(doc.title):
                if dry_run:
                    print("  DRY RUN - would be left for a download by hand.")
                else:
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
            except site.ListStopped as error:
                self._stop_listing(error)
            except Exception as e:
                kind = failure.error_kind(e)
                log.warning("Document failed (%s)", kind)
                self._record(doc, State.FAILED, notes=kind)
                self.stats["failed"] += 1
            self._delay()

    def download_one(self, page, doc: Document, filename: str):
        """Download and verify the PDF selected by the document identity."""
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # The last of the document id, used only if the name is taken.
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=(doc.document_id or "")[-6:])
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1
        self._open(page, doc.listing)
        # Nothing is put there unless a whole PDF came, and never over a file
        # that came meanwhile (delivery.place).
        saved = site.download_document(page, doc.title, doc.date, out_path,
                                       document_id=doc.document_id,
                                       listed_account=doc.listed_account)
        if saved is None:
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render')
            self.stats["failed"] += 1
            print("  Could not capture this document. Nothing was saved, and the next run tries it again.")
            return
        if not saved.ok:
            self._record(doc, State.FAILED, notes="The document could not be put in its folder")
            self._write_row(doc, "Not saved", State.FAILED.value)
            self.write_failure("save the document", "the document could not be saved",
                               extra={"delivery": saved.report()})
            self.stats["failed"] += 1
            print("  Nothing was saved, since %s. The next run tries it again." % saved.say())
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
        # --max-docs takes fewer, so a first try can be one document.
        limit = self.config.get("pilot_count", 5)
        if self.args.max_docs:
            limit = min(limit, self.args.max_docs)
        docs = self._select(limit=limit)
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
        self.stats["mode"] = mode_name
        self.cmd_discover(finish=False)
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._stop_if_cut_short()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        held = [d for d in self._select() if (self.progress.get(d.key) or {}).get("by_hand")
                and not getattr(self.args, "redownload", False)]
        for d in held:
            print(f"{d.date}  {d.summary}  left for a download by hand, as its STATUS "
                  "is not one this app knows.")
        self.stats["by_hand"] += len(held)
        docs = [d for d in self._select() if not self._already_done(d)]
        if self._say_passed_over():
            # A run of another year may have left the list noted as whole.
            listing.started(self)

        def take(left):
            # One page's documents and then the other's, as _select has them,
            # so what the first page gave is saved before the tab moves on.
            before = 0
            for kind in dict.fromkeys(d.listing for d in left):
                its = [d for d in left if d.listing == kind]
                if self.args.dry_run or self._opens_for_resume(kind):
                    self.process(its, dry_run=self.args.dry_run, before=before, total=len(left))
                before += len(its)
            if self._missing:
                self._stop_if_cut_short()
        try:
            listing.resume(self, docs, take)
        except ListNotRead:
            self._say_what_resume_saved()
            raise

    def _say_what_resume_saved(self) -> None:
        """A Resume reads no list, so after a run that stopped it cannot call
        the list read to its end, even when that run had read all of it and
        stopped later, say at a sign-out. When nothing is left over it says
        what happened, so the stop is not read as documents left unsaved."""
        if self.args.dry_run or self._missing or self._cut_short:
            return
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        if any(self._in_scope(d) and d.listing in self._pages() and not self._already_done(d)
               for d in docs):
            return
        print("\nThe documents left from the last run are all saved. This Resume did not "
              "read the list again, so it cannot say that nothing new is on it. "
              "%s will check." % listing._whole_run(self))

    def _opens_for_resume(self, kind: str) -> bool:
        """Whether a page shows its list, opened before any of its documents
        is taken or left by hand, since a stop while they are taken always
        ends the run."""
        try:
            page = self._on_its_site()
            self.check_session(page)
            if self._shows_its_list(page, kind):
                return True
        except site.ListStopped as error:
            self._stop_listing(error)
        # Not a list read whole any more, also when this run is stopped
        # before its end.
        listing.started(self)
        return False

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
            provider='Santander Bank', text=text, extra=extra)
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
            provider='Santander Bank',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('Santander Bank', site)
        page = self.page()
        info = {"timestamp": now_iso()}
        stopped = None
        try:
            info["on_site"] = site.is_safe_url(page.url or "")
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = not getattr(site, "NOT_MAPPED", "")
            # The page the person left open, read and nothing else. Nothing
            # is followed or pressed (santanderus_site.survey).
            info["survey"] = site.survey(page)
            try:
                # Counts and yes or no only, so a repair can see which part
                # of the table stopped reading.
                info["statements_table"] = site.table_shape(page)
            except Exception as e:
                info["statements_table_error"] = type(e).__name__
            try:
                # The kinds and years a run asks for, from the same config and
                # command line, so a report lists what a run lists
                # (test_every_diagnose_lists_as_its_discover_does). Only the
                # page that shows, since turning one is a press.
                info["collected"] = len(site.collect_documents(
                    page, keep=scope.period_filter(self.args, self.config),
                    config=self.config, turn_pages=False))
            except Exception as e:
                # A count of none, and the error under a key of its own, so a
                # report made on a sign-in page reads as one that collected
                # nothing (test_diagnose_counts_what_it_collected).
                info["collected"] = 0
                info["collect_error"] = type(e).__name__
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
              f"on rolb.santanderbank.com: {sum(1 for p in pages if p.get('on_site'))}")
        print(f"Documents listed on the page that shows: {shape_tree(info.get('collected', '?'), words)}")
        # Fixed words, as the census of what Diagnose prints reads any
        # answer of a core function as a page's.

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written to take the same one. Downloads nothing, and captures no
        keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Santander Bank',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    # -- summary -----------------------------------------------------------

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Santander Bank Documents - run summary",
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
        description="Local supervised Santander Bank document downloader "
                    "(read-only)")
    for name, help_text in [
            ("login", "check the connection to your browser"),
            ("discover", "list the statements of each page, without downloading"),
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
    ap.add_argument("--only", choices=["mortgage", "bank"],
                    help="one statements page, the mortgage's or checking and savings'")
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
