"""ottonova settlement downloader (private health insurance, Germany).

Usage:
    python ottonova_docs.py --open-browser  open a sign-in window of its own
    python ottonova_docs.py --login         check that the session is signed in
    python ottonova_docs.py --discover      list the settlements (no downloads)
    python ottonova_docs.py --pilot         download the 5 newest, then stop
    python ottonova_docs.py --all           download every one not yet saved
    python ottonova_docs.py --resume        carry on a stopped run
    python ottonova_docs.py --diagnose      survey the open page
    python ottonova_docs.py --record        record your own path to a document

Downloads the settlements (Leistungsabrechnung), their corrections and their
cancellations, and nothing else. It also writes "ottonova Settlement
Index.csv", which names for each settlement the claim and the invoice it
answers, with the amounts the site gives.

READ-ONLY. It opens pages and keeps what the site answers them with. It
presses nothing, and the page's own writes under your profile are cut off.
Everything stays on this machine.

See ottonova_site.py for how the site is read.
"""
from __future__ import annotations

from paperpull_core import closing_tabs
from paperpull_core import failure
from paperpull_core import listing
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core import sheets
from paperpull_core import tabs
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          lists_what_it_saved,
                                          after_sign_in, not_signed_in, report_run_result,
                                          under_panel)

import argparse
import contextlib
import csv
import io
import logging
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, pdf_reader, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import ottonova_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, SETTLEMENT_INDEX_COLUMNS,
                     JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)
from paperpull_core.storage import document_digest, refile

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
import storage
log = logging.getLogger("ottonova_docs")

# A settlement's own number, printed in its heading as 2026/067. The word
# before it keeps a date or an invoice's number from being taken for it.
NUMBER_RE = re.compile(
    r"(?:Leistungsabrechnung|Leistungskorrektur|Leistungsabrechnungskorrektur|"
    r"Stornierung|Korrektur|[Ss]ettlement)\D{0,80}?\b(20\d{2})\s*/\s*(\d{1,4})\b")


def settlement_number(text: str) -> str:
    """The number as a file name carries it, 2026-067, or ''."""
    m = NUMBER_RE.search(text or "")
    return f"{m.group(1)}-{m.group(2)}" if m else ""

def euros(cents) -> str:
    """The site gives amounts in cents. Anything else is left empty."""
    if isinstance(cents, bool) or not isinstance(cents, (int, float)):
        return ""
    return f"{cents / 100:.2f}"


DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


PLAIN = "Service settlement"

# What a list that was not whole says to the person, by kind, and the fixed
# words the failure file holds for it.
LIST_UNREAD = {
    "profiles": (
        ["ottonova gave no person's documents together with their claims, so this",
         "app cannot tell whose list is whose. Open the Documents page in the",
         "browser window, wait until it has fully loaded, and run this again."],
        "no profile had both of its lists"),
    "pages": (
        ["ottonova gave your documents in more than one part, or gave two",
         "different answers, and this app reads only a list that came whole. Wait",
         "until the Documents page has finished loading, reload it once, and run",
         "this again. If it stops again, attach the failure file to a new issue."],
        "the list came in parts"),
    "empty": (
        ["ottonova listed no documents and no claims. This account may have no",
         "documents yet. If you expect some, open the Documents page in the browser",
         "window to check that it shows them, then run this again."],
        "both lists were empty"),
    "slow": (
        ["ottonova did not answer with both lists in time, or answered with an",
         "error. Check that the Documents page in the browser window has loaded and",
         "shows your documents, then run this again."],
        "the lists did not arrive in time"),
    "other": (
        ["The list could not be read, because what ottonova sent was not what this",
         "app expects. Run it again once. If it stops again, attach the failure",
         "file to a new issue."],
        "the documents page gave no whole list"),
}

# What a list that was read in part says at the end of a run, by what
# happened, each with what to do. The settlements that were whole were taken.
LIST_NOTES = {
    "profiles": "The documents or the claims of {n} person(s) did not both arrive, so that person's list was not read.",
    "failed": "ottonova answered with an error for {n} person(s), so that person's list was not read.",
    "slow": "{n} request(s) for a list were still waiting after 15 seconds, so more may be missing.",
    "pages": "ottonova showed signs of more than one part of a list, or gave different answers, {n} time(s), so the list may be longer than what came.",
    "other": "{n} list(s) were not what this app expects and were not read.",
    "doubt": "{n} list(s) were answered more than once and differently, or named one document twice. One record was kept.",
    "late": "{n} person(s) seen on an earlier run did not show up this time. A family member the page starts loading late is not waited for, so open the Documents page, wait until every person has loaded, and list again. If that person has left the policy for good, ignore this note. Downloads are not affected.",
}


def name_tail(words: str) -> str:
    """What a kind adds after "Service settlement" in a file name."""
    return (words or "").replace(PLAIN, "").strip().capitalize()


# The fields that say what a document is, and nothing of the saved file.
_WORDS_OF_A_DOCUMENT = ("title", "account", "summary", "date", "period", "date_text",
                        "confidence", "kind_words", "order_number")


def _owner(record) -> str:
    """The profile a stored record is of, by its own field or by the address
    of its document, or nothing when it names none."""
    if not isinstance(record, dict):
        return ""
    if record.get("profile_id"):
        return str(record["profile_id"])
    parts = str(record.get("href") or "").rstrip("/").split("/")
    return parts[-2] if len(parts) > 2 and parts[-1] == record.get("document_id") else ""


# These reasons have names a shared file's word filter would mask.
_IN_THE_FILE = {"doubt": "answered_twice", "slow": "still_loading", "profiles": "one_list_only"}


def _for_the_file(problems: dict) -> dict:
    """Why a list was not whole, under names that come through a shared file."""
    return {_IN_THE_FILE.get(why, why): n for why, n in problems.items()}


class Document:
    """One ottonova settlement."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", order_number="",
                 kind_words="", profile_id="", claims=None, by_profile=False, **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id
        self.order_number = order_number    # the settlement's own number
        self.kind_words = kind_words        # settlement, correction or cancellation
        self.profile_id = profile_id
        # Set for the second profile an id is seen under, whose record then has
        # its own key. The first keeps the key it always had, so what was
        # downloaded before is not downloaded again.
        self.by_profile = bool(by_profile)
        self.claims = claims or []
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
        """The site's own id for the document, with the account when a record
        has one. Settlements share their name and often their day, and the
        number is only inside the PDF, so the id alone tells them apart. A
        listed settlement with no id is refused where the list is read
        (site.settlements), so none reaches a key. A record made by hand
        without one is keyed by its date and title, and is never counted
        among others of the same."""
        # sanitize_component turns a blank into a word, so a blank is left alone.
        acct = _account_component(sanitize_component(self.account)) if self.account else ""
        ident = self.document_id or f"{self.date}:{sanitize_component(self.title)[:60]}"
        if self.by_profile and self.profile_id:
            ident = f"{self.profile_id}:{ident}"
        return f"{self.category}:{acct + ':' if acct else ''}{ident}"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


class App:
    _journal = None
    _requests = None
    # A limited Resume names no settlement it passes over, only how many:
    # the run's output holds counts and fixed words alone (README).
    NAMES_IN_RUN_OUTPUT = False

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
            "validation_failures": 0, "new_files": [],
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
        # A tab the person has since taken to another site is let go.
        if (self._work_page is not None and not self._work_page.is_closed()
                and site.is_safe_url(self._work_page.url or "")):
            return self._work_page
        # Use an ottonova tab or a new tab of this run's own, in either
        # browser. A restored tab can belong to another site.
        live = [p for p in ctx.pages if not p.is_closed()]
        mine = [p for p in live if site.is_safe_url(p.url or "")]
        self._work_page = tabs.pick(ctx, mine,
                                    site.looks_signed_out, self.config.get("cdp_url"))
        self.requests
        # The guard first, so not even the tab's first page is opened without it.
        site.block_writes(self._work_page)
        if not site.is_safe_url(self._work_page.url or ""):
            site.open_sign_in(self._work_page)    # a tab of this run's own, still blank
        return self._work_page

    def close(self):
        page = self._work_page
        guard_stays = False
        try:
            if page is not None and not page.is_closed():
                if getattr(self, "_keep_tab", False):
                    # The person is to sign in in this very tab, so it is not
                    # closed, only taken off any document.
                    # Routes are lifted only after this says it left.
                    guard_stays = not site.leave_document(page)
                else:
                    if self._cdp_mode and tabs.is_own(page):
                        # A tab this run opened is closed with the guard still on.
                        try:
                            closing_tabs.close_tab(page)
                        except Exception:
                            pass
                    if not page.is_closed():
                        # Left on the documents list, or on a blank page when it
                        # will not leave, before the guard comes off.
                        guard_stays = not site.leave_document(page, blank=True)
        except Exception:
            guard_stays = True
        if guard_stays:
            # A document page is still open, so the guard stays on, and the
            # browser is left as it is.
            log.warning("a document page could not be left, so the write guard was left on")
            print("A document page could not be closed, so the safety guard was left on in that tab.")
            print("Close that tab yourself.")
            self._pw = self._browser = self._context = self._work_page = None
            return
        try:
            # Drop the write block, or a request still in flight when
            # Playwright stops is reported as an error.
            if page is not None and not page.is_closed():
                page.unroute_all(behavior="ignoreErrors")
        except Exception:
            pass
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
            with self._the_persons_turn(page):
                if browser_launcher.ask_or_none(
                        "Press Enter once the page looks normal (or Ctrl+C to quit)... ") is None:
                    print("Then run the same command again.")
                    self._keep_tab = True
                    raise SystemExit(0)
        if site.looks_signed_out(page):
            self.progress.save(backup=True)
            print("\n!! ottonova appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            with self._the_persons_turn(page):
                if browser_launcher.ask_or_none(
                        "Press Enter after you are signed in... ") is None:
                    print("Then run the same command again.")
                    self._keep_tab = True
                    raise SystemExit(0)

    @contextlib.contextmanager
    def _the_persons_turn(self, page):
        """The wait while the person does something in the tab themselves, sign in
        or pass a check. The write guard is off for that wait, since their own
        sign-in is a write the page sends, and it is back on before anything
        else is opened, whether the wait ends by an answer, no console or
        Ctrl+C."""
        # A document's page is left first, with the guard still on, so no
        # document is open underneath to send a read mark.
        left = site.leave_document(page, blank=True)
        if left:
            site.lift_writes(page)
        else:
            log.warning("a document page could not be left, so the guard stayed on during a wait")
        try:
            yield
        finally:
            if left:
                site.block_writes(page)

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile."""
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9348")
        profile = self.config["profile_dir"]
        name = browser_launcher.open_signin_browser(profile, port, site.URLS["login"],
            prefer_real=True, mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in to ottonova, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        """Whether the session is signed in, told by the documents page
        answering with its list."""
        print("Checking the connection to your ottonova browser...\n")
        page = self.page()

        counts = {"documents": 0, "settlements": 0}

        def read():
            lists = site.read_listing(page)
            for one in lists["profiles"]:
                counts["documents"] += len(one["documents"])
                counts["settlements"] += len(site.settlements(one["documents"]))

        self._read_site(read)
        print(f"Signed in. The site lists {counts['documents']} documents, "
              f"{counts['settlements']} of them settlements.")
        self.close()

    def _say_unread_list(self, kind: str) -> None:
        """Say why the list did not come, in fixed words for its kind."""
        said, why = LIST_UNREAD.get(kind, LIST_UNREAD["other"])
        print("!! " + said[0])
        for line in said[1:]:
            print("   " + line)
        print("   Nothing was taken from it.")
        self.write_failure("read the list", why)
        self.stats["failed"] += 1

    def _read_site(self, read):
        """Run a read of the site, and stop as a run that stopped when the
        session is over or the list did not come."""
        try:
            return read()
        except site.SessionExpired:
            print("!! ottonova shows no signed-in page. Run login.command (or")
            print("   --open-browser), sign in yourself, and run again.")
            self.stats["session_expired"] = 1
            self._keep_tab = True
            raise SystemExit(2)
        except site.ListUnread as e:
            self._say_unread_list(e.kind)
            # A list that was not read is read again by a run that lists, never
            # by Resume, so the stop says so and the panel offers Get new.
            if hasattr(self, "_listing_before"):
                raise listing.say_unread(self)
            raise SystemExit(1)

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
        """Record one listed settlement. Returns 1 if new."""
        if not doc_types.wanted(storage.STATEMENT, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        words = d.get("kind_words") or PLAIN
        doc = Document(title=d.get("title") or "Leistungsabrechnung",
                       category=storage.STATEMENT, summary=name_tail(words) or "Statement",
                       kind_words=words,
                       date=d.get("date", ""), confidence="high",
                       document_id=d.get("document_id", ""),
                       profile_id=d.get("profile_id", ""), claims=d.get("claims", []),
                       href=site.document_url(d.get("profile_id", ""),
                                              d.get("document_id", "")))
        known = self.discovery.get(doc.key)
        saved = self.progress.get(doc.key)
        # What was saved says whose the old key is, before what was only listed,
        # since the file is under it.
        owner = _owner(saved)
        profile_digest = saved.get("profile_digest") if isinstance(saved, dict) else ""
        if not owner:
            if profile_digest and profile_digest == document_digest(doc.profile_id):
                owner = doc.profile_id
            elif not profile_digest or profile_digest == document_digest(_owner(known)):
                owner = _owner(known)
        if owner and isinstance(known, dict) and _owner(known) != owner:
            # Listed under one person and saved for another. The record goes to
            # the one the file is of, and every word of it comes from what was
            # saved, so no date, kind or claim of the other is left in it. What
            # tells of the file itself stays in the saved record alone.
            told = saved if isinstance(saved, dict) else {}
            blank = Document().to_dict()
            self.discovery.update(doc.key, {
                **{k: told.get(k, v) if k in _WORDS_OF_A_DOCUMENT else v
                   for k, v in blank.items() if k not in ("category", "document_id")},
                "profile_id": owner, "claims": [],
                "href": site.document_url(owner, doc.document_id)}, save=False)
            known = self.discovery.get(doc.key)
        if owner != doc.profile_id:
            # Keep a record already filed under its profile's key, even if
            # no other profile has listed this id yet. An old saved record
            # without profile evidence leaves the bare key reserved too.
            doc.by_profile = True
            known_by_profile = self.discovery.get(doc.key)
            doc.by_profile = bool(owner or saved or known_by_profile is not None
                                  or self.progress.get(doc.key))
            if doc.by_profile:
                known = known_by_profile
        if not doc.by_profile and doc.profile_id:
            # It is this one's, or nobody's yet and the first to ask takes it.
            # It is written down at once so the second never matches it.
            for store, record in ((self.discovery, known), (self.progress, saved)):
                if isinstance(record, dict) and record.get("profile_id") != doc.profile_id:
                    store.update(doc.key, {"profile_id": doc.profile_id}, save=False)
        self._confirmed.add(doc.key)
        if known is not None:
            # A claim can be answered or restated later than it was first seen.
            # A date or a kind it never had is filled in, and none is replaced.
            self.discovery.update(doc.key, {"claims": doc.claims, **{
                k: getattr(doc, k) for k in ("title", "date", "kind_words", "summary")
                if not known.get(k)}}, save=False)
            return 0
        rec = doc.to_dict()
        rec["state"] = State.DISCOVERED.value
        self.discovery.update(doc.key, rec, save=False)
        return 1

    def cmd_discover(self, quiet: bool = False, alone: bool = False) -> int:
        # `alone` is a Discover on its own, which ends with what was not read.
        # A run that downloads says it at its end.
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing). The shared census
        # holds that note to be the first thing a listing does, so a sign-in
        # that was never made leaves it, and the words at the sign-in prompt
        # say to run the same command again, never Resume.
        listing.started(self)
        page = self.page()
        self.check_session(page)
        seen = {}
        raw = self._read_site(lambda: site.collect_documents(
            page, keep=scope.period_filter(self.args, self.config), config=self.config,
            report=seen))
        self._list_problems = dict(seen.get("problems") or {})
        self._confirmed = set()
        self._listed_this_run = True
        self.stats["unrecognized_types"] = seen.get("unrecognized", 0)
        self._unknown_kinds = dict(seen.get("types") or {})
        n_new = 0
        for d in raw:
            n_new += self._record_document(d)
        self.discovery.save()
        ever = {v.get("profile_id") for v in self.discovery.data.values()
                if isinstance(v, dict) and v.get("profile_id")}
        # Against the people read this time, before any date filter.
        now = set(seen.get("profile_ids") or [])
        if len(ever) > 1 and ever - now:
            self._list_problems["late"] = len(ever - now)
        if not self._list_whole():
            # Say why the list stopped at the end, after any downloads.
            listing.read_partial(self, finish=False)
        else:
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)
        if not quiet:
            print(f"{len(raw)} settlements on the site, {n_new} not seen before.")
        if alone:
            self._finish_listing()
        return n_new

    _list_problems: dict = {}
    _confirmed: set = set()
    _listed_this_run: bool = False
    _unknown_kinds: dict = {}

    def _list_whole(self) -> bool:
        return not self._list_problems and not self.stats.get("unrecognized_types")

    def _kind_counts(self) -> dict:
        """What may leave the app about the unknown kinds, only counts. No
        label of any kind is kept, since a kind is the site's own text."""
        return {"kinds": len(self._unknown_kinds),
                "documents": sum(self._unknown_kinds.values()),
                "named_as_pdf": sum(1 for k in self._unknown_kinds
                                    if str(k).lower().endswith(".pdf"))}

    def _finish_listing(self) -> None:
        """Say what made the list partial and count any unknown kinds.
        The panel offers a run that lists again."""
        if self._list_whole():
            return
        n = self.stats.get("unrecognized_types", 0)
        print("\nThe list was not read whole, so it is not counted as read. What was whole was taken.")
        for why, count in sorted(self._list_problems.items()):
            print("  - " + LIST_NOTES.get(why, LIST_NOTES["other"]).format(n=count))
        if n:
            print(f"  - {n} document(s) of a kind this app does not know were left.")
        if self._list_problems or n:
            print("  Open the Documents page in the browser window, wait until it has loaded, and run")
            print("  Pilot or Run All again.")
        before = self.stats.get("failure_files", 0)
        self.write_failure("read the list", "the documents page gave no whole list", extra={
            "unknown_kinds": self._kind_counts(),
            "not_whole": _for_the_file(self._list_problems)})
        if self.stats.get("failure_files", 0) > before:
            print("  If it happens again, attach the file above to a new issue.")
        else:
            print("  If it happens again, use Get help, Make the report.")
        listing.finish_partial(self)

    def write_settlement_index(self) -> None:
        """One row for each settlement and claim it answers."""
        def text(value) -> str:
            # A record is read as it was written, and a value that is not
            # text is no value here.
            return value if isinstance(value, str) else ""

        rows = []
        for key, rec in self.discovery.data.items():
            if not isinstance(rec, dict):
                continue
            saved = self.progress.get(key)
            saved = saved if isinstance(saved, dict) else {}
            profile_digest = saved.get("profile_digest")
            if profile_digest and profile_digest != document_digest(_owner(rec)):
                saved = {}
            number = text(saved.get("order_number")).replace("-", "/")
            filename = text(saved.get("pdf_filename"))
            if not filename:
                filename = re.split(r"[/\\]", text(saved.get("pdf_path")))[-1]
            claims = rec.get("claims")
            claims = [c for c in claims if isinstance(c, dict)] if isinstance(claims, list) else []
            for claim in claims or [{}]:
                rows.append({
                    "Settlement Number": number,
                    "Settlement Date": text(rec.get("date")),
                    "Settlement Kind": text(rec.get("kind_words")),
                    "Settlement File": filename,
                    "Claim ID": text(claim.get("claim_id")),
                    "Claim Status": text(claim.get("status")),
                    "Invoice Amount EUR": euros(claim.get("invoice_amount")),
                    "Refund Amount EUR": euros(claim.get("refund_amount")),
                    "Payout Amount EUR": euros(claim.get("disbursement_amount")),
                    "Invoice Title": text(claim.get("invoice_title")),
                    "Invoice Uploaded": text(claim.get("invoice_uploaded")),
                    "Invoice Document ID": text(claim.get("invoice_document_id")),
                    "Settlement Document ID": text(rec.get("document_id")),
                })
        rows.sort(key=lambda r: (r["Settlement Date"], r["Settlement Number"]), reverse=True)
        if not rows:
            return
        out = io.StringIO()
        sheet = csv.DictWriter(out, SETTLEMENT_INDEX_COLUMNS, lineterminator="\n")
        sheet.writeheader()
        for row in rows:
            sheet.writerow({k: sheets.store_value(v) for k, v in row.items()})
        atomic_write_text(self.paths.root / storage.SETTLEMENT_INDEX_NAME, out.getvalue())

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        if self._listed_this_run:
            # Only what this run's list confirmed. A record of a profile that
            # was not read this time waits for a run that reads it.
            docs = [d for d in docs if d.key in self._confirmed]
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
        profile_digest = rec.get("profile_digest")
        if profile_digest and profile_digest != document_digest(doc.profile_id):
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

    def process(self, docs: List[Document], dry_run: bool = False):
        for i, doc in enumerate(docs, 1):
            print(f"\n[{i}/{len(docs)}] Settlement")
            if self._already_done(doc):
                print("  Already downloaded and verified - skipping.")
                self.stats["skipped_completed"] += 1
                continue
            if dry_run:
                print("  DRY RUN. Would save this settlement.")
                continue
            filename = build_pdf_filename(doc.date, doc.summary, "", record=doc)
            # Which document the run is on, so a failure file says how far
            # it got and whether it ever reached a second one.
            try:
                self.journal.op("next_item" if i > 1 else "open_item",
                                "take a document", ordinal=i)
            except Exception:
                pass
            try:
                self.download_one(self.page(), doc, filename)
            except KeyboardInterrupt:
                print("\nInterrupted. Progress saved; run --resume to continue.")
                raise
            except site.SessionExpired:
                print("Stopped, ottonova signed this session out. Everything")
                print("downloaded so far is saved. Sign in and run again.")
                self.stats["session_expired"] = 1
                self._keep_tab = True
                raise SystemExit(2)
            except site.ListStopped:
                self.write_failure("read the list again", "the list changed or stopped")
                listing.read_again_stopped(self, (
                    "The ottonova list could not be read again, so this run stops here."))
            except Exception as e:
                kind = failure.error_kind(e)
                log.error("Document download failed (%s)", kind)
                self._record(doc, State.FAILED, notes=f"Document download failed ({kind})")
                self.stats["failed"] += 1
            self._delay()

    def download_one(self, page, doc: Document, filename: str):
        """Save one settlement. Its number is printed only inside it, so it
        is saved first under a name without one, then renamed."""
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=(doc.document_id or "")[-6:])
        if not site.download_document(page, doc.profile_id, doc.document_id, out_path):
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render')
            self.stats["failed"] += 1
            print("  Could not capture this document. Nothing was saved, and the next run tries it again.")
            return
        saved_path = self._number_the_file(doc, out_path)

        doc.pdf_path, doc.pdf_filename = str(saved_path), saved_path.name
        self._record(doc, State.PDF_SAVED)

        result = receipt_pdf.validate_pdf(saved_path, self.config["min_pdf_bytes"])
        if not result.ok:
            self.stats["validation_failures"] += 1
            quarantine = unique_path(self.paths.manual_review, saved_path.name,
                                     self.config["max_path_length"])
            try:
                quarantine = receipt_pdf.move_to_review(
                    saved_path, quarantine, self.config["max_path_length"])
            except OSError:
                quarantine = saved_path
            doc.pdf_path, doc.pdf_filename = str(quarantine), quarantine.name
            self._record(doc, State.NEEDS_MANUAL_REVIEW, notes="PDF validation failed")
            self._write_row(doc, "Validation failed", "Needs Manual Review")
            self.write_failure('validate the saved pdf', 'the saved pdf did not validate')
            self.stats["manual_review"] += 1
            print("  !! PDF validation failed. Check the document marked Needs Manual Review.")
            return

        doc.pdf_size, doc.pdf_pages = result.size_bytes, result.page_count
        doc.downloaded_ok = True   # done for good, even if the file is deleted later
        self._record(doc, State.COMPLETED)
        self.journal.checkpoint('a document is saved')
        self._write_row(doc, "Downloaded", "Completed")
        self.stats["new_files"].append(str(saved_path))
        if doc.category == doc_types.TAX:
            self.stats["tax_documents"] += 1
        elif doc.category == doc_types.STATEMENT:
            self.stats["statements"] += 1
        else:
            self.stats["other"] += 1
        print("  Settlement saved.")

    def _number_the_file(self, doc: Document, out_path: Path) -> Path:
        """Read the settlement's number off its first page and put it in the
        name. A PDF without a readable number keeps the id's first part, so
        no two names are alike."""
        try:
            number = settlement_number(pdf_reader.page_texts(out_path, pages=1)[0])
        except (pdf_reader.Unread, IndexError):
            number = ""
        if not number:
            log.info("No settlement number read")
        doc.order_number = number or doc.document_id[:8]
        doc.summary = f"{name_tail(doc.kind_words)} {doc.order_number}".strip()
        name = build_pdf_filename(doc.date, doc.summary, "", record=doc)
        try:
            final = refile(out_path, self.paths.folder_for(doc.category), name,
                           self.config["max_path_length"],
                           distinguisher=(doc.document_id or "")[-6:])
        except OSError:
            return out_path
        if final.name != name:
            self.stats["duplicate_filenames"] += 1
        return final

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
        # The number is learned from the saved file. Rename reads both records.
        self.discovery.update(doc.key, {"state": state.value, "summary": doc.summary,
                                        "order_number": doc.order_number})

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
        # --max-docs takes fewer, so a first try can be one document.
        limit = self.config.get("pilot_count", 5)
        if self.args.max_docs:
            limit = min(limit, self.args.max_docs)
        docs = self._select(limit=limit)
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            self._finish_listing()
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self.write_settlement_index()
        self._pilot_report(docs)
        self._finish_listing()

    def _pilot_report(self, docs: List[Document]):
        print("\n" + "=" * 70)
        print("PILOT RESULTS - inspect these before approving a full run")
        print("=" * 70)
        problems = []
        for ordinal, d in enumerate(docs, 1):
            rec = self.progress.get(d.key) or {}
            # A Download again that saved nothing kept the saved copy's
            # record as it was, so it is said here (paperpull_core.saved_copy).
            if saved_copy.tried(self, d.key):
                problems.append(f"  ! Settlement {ordinal}. {saved_copy.NOTE}.")
            elif rec.get("state") != State.COMPLETED.value:
                problems.append(f"  ! Settlement {ordinal}. Download did not complete.")
        print("\n" + "-" * 70)
        if problems:
            print(f"Needs attention. {len(problems)} settlement(s) had problems.")
            for problem in problems:
                print(problem)
        else:
            print("No problems detected in the pilot.")
        print(f"\nFiles are in:\n  {self.paths.root}")
        print("Nothing further runs until you explicitly start a full command.")

    def cmd_run(self, mode_name: str):
        self.stats["mode"] = mode_name
        self.cmd_discover()
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self.write_settlement_index()
        self._finish_listing()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # A dry run uses the records on disk. With no records to carry on
        # from, Resume still asks for a run that lists first.
        if (not self.args.dry_run and self.discovery.data
                and listing.read_again_first(self, "documents")):
            self.cmd_discover()
        docs, waiting = listing.resume_batch(self)

        def take(left):
            self.process(left, dry_run=self.args.dry_run)
            self.write_settlement_index()

        # The shared Resume can stop on an unread list even with nothing left to take.
        if not docs:
            self.write_settlement_index()
        listing.resume(self, docs, take, waiting=waiting)

    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.
        Nothing is asked of the provider here (#43, #49). A preview unless
        --apply is given."""
        self.stats["mode"] = "rename"
        applied = bool(getattr(self.args, "apply", False))
        # The summary is learned from the saved file's number, so Rename reads
        # it as it was written down when the file was saved.
        private = under_panel()
        result = renaming.run_for(self, apply_changes=applied, as_saved=("summary",),
                                  say=(lambda *_: None) if private else print)
        if private:
            if applied:
                print(f"Filed {result.renamed} file(s). {result.failed} could not be filed.")
            elif result.proposed:
                print(f"Proposed changes for {result.proposed} file(s).")
            else:
                # The panel uses this line to keep Apply disabled.
                print("No changes proposed.")
        if applied:
            # The index names each settlement's file, and Rename changed it.
            self.write_settlement_index()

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
                                    getattr(site, "FALLBACK", None),
                                    is_safe_url=site.is_safe_url)
        return self._journal

    def _tab_to_read(self):
        """The work tab, or None when it is not on ottonova's site. A page of
        another site is never read for a report."""
        page = getattr(self, "_work_page", None)
        try:
            if page is not None and not site.is_safe_url(page.url or ""):
                return None
        except Exception:
            return None
        return page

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
            if self._tab_to_read() is not None:
                self.journal.checkpoint("when the run gave up")
        except Exception:
            pass
        path = failure.write_failure(
            self.paths.diagnostics,
            command=self.stats.get("mode") or "run",
            step=step, reason=reason,
            # The work tab as it is. The shared check reads it only on
            # ottonova's site, and the file says when it was not read (#453).
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal if self._tab_to_read() is not None else None,
            requests=self._requests,
            is_safe_url=site.is_safe_url,
            provider='ottonova', text=text, extra=extra)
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
            # As the failure file is handed it, so the survey says when the
            # tab was not read and why (#453).
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal if self._tab_to_read() is not None else None,
            requests=self._requests,
            provider='ottonova',
            stopped=stopped or getattr(self, "_diagnose_stopped", None),
            is_safe_url=site.is_safe_url)

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('ottonova', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        try:
            tab.sure()
            info["on_site"] = site.is_safe_url(page.url or "")
            info["signed_out"] = site.looks_signed_out(page)
            # The account holder's name is never written, even where its
            # parts are ordinary words on the fixed list.
            site.set_private_words([self.config.get("owner", "")])
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = not getattr(site, "NOT_MAPPED", "")
            # The page the person left open, read and nothing else. Nothing
            # is followed or pressed (aok_site.survey).
            info["survey"] = site.survey(page)
            try:
                # The kinds and years a run asks for, from the same config and
                # command line, so a report lists what a run lists
                # (test_every_diagnose_lists_as_its_discover_does).
                info["collected"] = len(site.collect_documents(
                    page, keep=scope.period_filter(self.args, self.config),
                    config=self.config))
                # Counts, and the kinds this app does not know as the word
                # filter shows them with their digits masked.
                found = site.LAST_LISTING
                self._unknown_kinds = dict(found.get("types") or {})
                info["list"] = {"profiles": found.get("profiles", 0),
                                "unrecognized": found.get("unrecognized", 0),
                                "unknown_kinds": self._kind_counts(),
                                "not_whole": _for_the_file(found.get("problems") or {})}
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
        tab.keep(info)
        write_shaped(out, info, words)
        print("Wrote the detailed file to this account's Diagnostics folder.")
        print("  That is the detailed file, for repairing this provider. Any word")
        print("  in it that is not on PaperPull's fixed list is written as its")
        print("  shape, a for a letter and 9 for a digit, so it can be attached")
        print("  too. Read it through first.")
        sv = info.get("survey") or {}
        pages = sv.get("pages", [])
        print(f"Pages surveyed: {len(pages)}   "
              f"on www.ottonova.de: {sum(1 for p in pages if p.get('on_site'))}")
        print(f"Documents listed: {shape_tree(info.get('collected', '?'), words)}")
        # Fixed words, as the census of what Diagnose prints reads any
        # answer of a core function as a page's.

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written to take the same one. Downloads nothing, and captures no
        keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='ottonova',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    # -- summary -----------------------------------------------------------

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "ottonova Documents - run summary",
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
        description="Local supervised ottonova settlement downloader (read-only)")
    for name, help_text in [
            ("login", "check that your browser is signed in"),
            ("discover", "list the settlements; writes discovery.json"),
            ("pilot", "download the 5 newest settlements, then stop"),
            ("all", "download every settlement not yet saved"),
            ("resume", "continue an interrupted run"),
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
            app.cmd_discover(alone=True)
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
            # them, and only the panel is told how it ended (#103).
            report_run_result(app.stats)
        elif app.stats["mode"] not in ("", "diagnose", "record"):
            app.write_run_summary()
        app.close()
    # A run that saved nothing must not look like a clean run.
    if app.stats.get("session_expired"):
        return 2
    if app.stats.get("failed") or app.stats.get("manual_review") or app.stats.get("unrecognized_types"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
