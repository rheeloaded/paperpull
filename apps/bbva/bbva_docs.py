"""BBVA Postfach downloader (local, supervised).

Usage:
    python bbva_docs.py --login       verify connection to your browser
    python bbva_docs.py --discover    list available documents
    python bbva_docs.py --pilot       download the 5 newest, then stop
    python bbva_docs.py --all         download everything in scope
    python bbva_docs.py --resume      continue an interrupted run
    python bbva_docs.py --verify      re-validate every saved PDF
    python bbva_docs.py --diagnose    dump page structure (no downloads)
    python bbva_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"|Message|...

Downloads existing PDFs from the BBVA web Postfach using its signed-in
portal client. PaperPull keeps its local document index and progress.

READ-ONLY: this tool only sends GETs to the Postfach list, a message's
detail and the PDF endpoints, and never calls the portal's mark-as-read
action. A message's detail is asked for only when a run needs it, and a
message whose detail was read whole is kept and not asked for again to
list it. It is asked again to take a PDF not saved yet, after a download
of it failed, and on each list read while one of its attachments cannot
be read (bbva_site._message_rows). Whether
the bank marks a message read when its detail or its PDF is fetched has not
been checked. Contributed by @MelleD (#209, #218).
"""
from __future__ import annotations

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
import inspect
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
import bbva_site as site
import storage
from paperpull_core.models import State
from paperpull_core.keys import told_apart as _told_apart
from paperpull_core.keys import twins as _twins
from paperpull_core.words import Fixed, shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("bbva_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One BBVA document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", item_id="", client_id="",
                 occurrence=0, **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id  # unused here, identity is subject + date
        self.item_id = item_id          # the Postfach document id, a hint only, re-resolved
        self.client_id = client_id      # goes with it on the content call
        self.occurrence = occurrence    # nth document with this title and date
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
        """Kind, date, account and subject, never the Postfach id. The id is looked up fresh
        at download time. myPay's ids died with the session, and there is no
        reason to find out the hard way whether BBVA's do."""
        # The whole subject, not its first sixty letters. BBVA's run past
        # that ("Abrechnung Kauf WKN ... zu Depot ... Ordernr. ..."), and two
        # orders of one day differ only in the part that was cut off, so
        # they shared a key and one of them was never listed.
        # The account too, so two accounts' documents of one title and day
        # are two documents.
        acct = f"{sanitize_component(self.account)}:" if self.account else ""
        base = f"{self.category}:{self.date}:{acct}{sanitize_component(self.title)}"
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
ALIKE = ("title", "date", "account", "category")


def tidy(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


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
                    date=(d.get("date") or "").strip(), account=tidy(d.get("account"))).key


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
        # What each message's detail named, so a message is asked for once
        # and never again (bbva_site.listed_rows).
        self.messages = JsonStore(self.paths.root / "message-attachments.json",
                                  self.paths.backups)
        self.messages.load()
        site.remember_in(self.messages)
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
                self._browser = self._pw.chromium.connect_over_cdp(
                    cdp_url, **({"no_defaults": True} if "no_defaults" in
                                inspect.signature(self._pw.chromium.connect_over_cdp).parameters else {}))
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
            # Reuse the person's own tab on BBVA's site, the page they
            # left open for this. With none open, a tab of this run's own is
            # opened, never a tab of another site, since the session is a
            # cookie a new tab shares (tabs.new_tab). Matched on the parsed
            # host, never a substring, since "provider.com" in an address also
            # matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            mine = [p for p in live if site.is_safe_url(p.url or "")]
            portal = [p for p in mine if site.is_portal(p.url)]
            # Of several, one that does not look signed out, then the most
            # recently used, never simply the first (tabs.pick, #272).
            self._work_page = tabs.pick(ctx, portal or mine, site.looks_signed_out,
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
            print("\n!! BBVA appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9317")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,   # Use the account holder's installed browser
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in BBVA browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        # A web.bbva.de address without a sign-in form says nothing of
        # the session. BBVA answering the Postfach list does.
        listed = False
        if ok and not challenge:
            try:
                listed = site.answers_its_list(page)
            except (site.SessionExpired, site.ListStopped) as e:
                log.info("the Postfach list did not answer (%s, %s)", type(e).__name__,
                         failure.error_kind(e))
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but BBVA shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif listed:
            print("Success: connected, and BBVA answers with your Postfach list.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything BBVA asks there yourself. If it shows your account, open")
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
        # Never process documents before the configured start date.
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not doc.date or doc.date < floor):
            return False
        if a.end_date and (not doc.date or doc.date > a.end_date):
            return False
        return True


    def _takes(self, title, day) -> bool:
        """Whether this run would take a document of this title and day, as
        _record_statement_doc records it and _in_scope selects it, so a
        Pilot counts only those toward its number."""
        listed = title
        title = tidy(title) or "Statement"
        if not day or doc_types.should_skip(title, self.rules):
            return False
        category = site.title_category(listed)
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and day < floor:
            return False
        return self._in_scope(Document(title=title, category=category, date=day))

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
        alike = ("title", "date", "account", "category")
        saved = {key: rec for key, rec in self.progress.data.items()
                 if saved_copy.holding(self, key)}
        filed = [dict(r, category=site.filed_category(r)) for r in rows]
        return _told_apart(filed, self.discovery.data, fields=alike, id_field="item_id",
                           saved=saved, key_of=listed_key)

    def _record_statement_doc(self, d: dict, occurrence: int = 0, sure: bool = True) -> int:
        """Record one Postfach row {title, date, account, category, item_id, client_id}. Returns 1 if new.
        A row that cannot be told apart from one saved keeps no id
        (keys.told_apart), so it is never downloaded in its place."""
        title = tidy(d.get("title")) or "Statement"
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        if d.get("category"):
            # The Postfach says which kind a document is. Rules only choose the
            # wording inside the filename.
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
                       href=d.get("href", ""))
        existing = self.discovery.get(doc.key)
        if existing is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        if doc.item_id and existing.get("item_id") != doc.item_id:
            self.discovery.update(doc.key, {"item_id": doc.item_id,
                                            "client_id": doc.client_id}, save=False)
        return 0


    def cmd_discover(self, quiet: bool = False) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        if not site.ensure_statements(page):
            self.check_session(page)
            if not site.ensure_statements(page):
                self.write_failure("open the documents list", "the mailbox could not be reached")
                print("Could not reach the BBVA Postfach. Sign in in the browser (the tab")
                print("should be on web.bbva.de), then try again.")
                # Nothing was listed, so this run stops here rather than finish
                # clean, as a Resume after it does (paperpull_core.listing).
                raise SystemExit(0)
        self.check_session(page)

        # The Postfach, read through its own API. Two documents can share a
        # title and a date (a statement and its supplement, say), so the
        # nth such pair is keyed with its number.
        try:
            raw = site.collect_documents(page, keep=scope.period_filter(self.args, self.config),
                                         config=self.config, most=getattr(self, "_most", None),
                                         takes=self._takes)
        except site.SessionExpired as e:
            log.info("the list answered as signed out (%s)", failure.error_kind(e))
            self.session_ended()
        except site.NoReadFlag:
            # No row said whether it is read, so no message was opened, and
            # nothing of this listing is recorded. The listing stays noted
            # as one that stopped, so a Resume does not call it whole.
            print("\n!! The BBVA Postfach list did not say which messages are read, so none was")
            print("   opened. PaperPull opens only a message the bank already shows as read,")
            print("   since opening one may mark it read at the bank. Nothing is recorded.")
            print("   Run Diagnose and attach its file to the BBVA issue, so the list can be")
            print("   read again.")
            self.write_failure("read the documents list",
                               "the list did not say which messages are read")
            raise SystemExit(1)
        except site.ListStopped as stop:
            # Nothing of this listing is recorded, and the listing stays
            # noted as one that stopped, so neither this run nor a Resume
            # calls it whole.
            print(f"\n!! The BBVA list could not be read whole ({failure.list_code(stop)}).")
            print("   Nothing from this listing is recorded, and this run stops rather than")
            print("   call the list read. Look at the browser window, then run it again.")
            self.write_failure("read the documents list", "the list stopped partway",
                               extra=failure.list_stop(failure.list_code(stop)))
            raise SystemExit(1)
        log.info("BBVA: %d document(s) in the Postfach", len(raw))
        # A document with no date the app can read has no key, so it is
        # left out of the list and said here rather than vanish.
        left_out = site.undated()
        if left_out:
            self.stats["undated"] = left_out
            print(f"\n!! {left_out} document(s) in the BBVA list carry no date this app can read,")
            print("   so they are left out and nothing is saved for them. Open them in the")
            print("   Postfach yourself. Everything else is listed.")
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
        counts = getattr(site, "_summary", {}) or {}
        # MARCONI documents have no PDF address PaperPull has seen work, so
        # none is ever asked for. Each is named here to be downloaded by
        # hand, and the run does not fail for them (#292).
        by_hand = counts.get("by_hand") or []
        self.stats["by_hand"] = len(by_hand)
        if by_hand:
            print(f"\n{len(by_hand)} document(s) in the BBVA Postfach are of a kind PaperPull does "
                  "not download (BBVA calls them MARCONI), so they are left there and nothing is "
                  "saved for them. Download each of these from the Postfach yourself.")
            for day, title in by_hand:
                print(f"    {day or '(no date)'}  {title or '(no subject)'}")
        # A message is opened only when the bank already shows it read,
        # since asking for its detail or its PDF may mark it read (#218).
        if counts.get("unread"):
            print(f"\n{counts['unread']} message(s) are to be opened first in the BBVA Postfach. "
                  "They are unread there, and PaperPull never opens an unread message, since "
                  "that may mark it read. Open them yourself, then run this again to save them.")
        if counts.get("not_told_read"):
            print(f"\n{counts['not_told_read']} message(s) were not opened, since the Postfach list "
                  "does not say whether they are read. Open them first in the BBVA Postfach "
                  "yourself.")
        if counts.get("unasked"):
            # A Pilot asked for no message older than its newest documents.
            # Those are not listed yet, so the list is not called whole, and
            # a Resume after it says to run All, which lists them.
            print(f"{counts['unasked']} message(s) older than the Pilot's documents were not "
                  "opened. A full run lists them.")
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        if not counts.get("unasked"):
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)
        if counts.get("text_only_messages"):
            print(f"{counts['text_only_messages']} message(s) have no attachment, and a message's "
                  "own text is not saved.")
        if counts.get("other_attachments"):
            print(f"{counts['other_attachments']} message attachment(s) are not PDFs (a photo or "
                  "a Word file, say), so they are left out. Open them in the Postfach yourself.")
        if counts.get("refused"):
            print(f"\n!! {counts['refused']} message attachment(s) could not be read as a PDF or "
                  "as another kind of file. Each is listed, fails with a note, and is asked "
                  "for again next run. Open them in the Postfach yourself.")

        if not quiet:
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
        """The portal client belongs to the tab the person signed in with."""
        return tabs.on_its_site(self, site.is_safe_url, "BBVA")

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
            except site.SessionExpired:
                # Already explained by download_one. Stop rather than grind
                # through the rest producing empty "manual review" entries.
                print("Stopped. Everything downloaded so far is saved.")
                # Left with the stop in flight, which is what the core
                # reports as a run that stopped. A return here finished
                # the run clean, with documents still to download.
                raise SystemExit(0)
            except site.ListStopped as stop:
                # The list, read again for this document, could not be read
                # whole. Every document after it reads the same list, so the
                # run stops here, with nothing recorded against this one.
                self.list_changed(stop)
            except Exception as e:
                # Named by its kind and date, never by its key, which holds
                # its title, and the error by its kind, never its words.
                log.error("Failed on the %s of %s (%s, %s)", doc.category or "document",
                          doc.date or "no date", type(e).__name__, failure.error_kind(e))
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
            self._delay()

    def session_ended(self) -> None:
        """Stop the run because BBVA answered the list as signed out.
        Progress is saved and the run ends as one that stopped (tabs.stop)."""
        self.stats["session_expired"] = 1
        tabs.stop(self, [
            "BBVA answered the list as signed out, so this run stops here.",
            "Everything saved so far is kept. Sign in again in the open browser",
            "window, then run this again.",
        ])

    def list_changed(self, stop) -> None:
        """Stop the run because the list could not be read again while a
        document was sought. Nothing is recorded against the document, and
        the run leaves as one whose list did not end whole, which only a run
        that lists carries on from (listing.read_again_stopped)."""
        log.info("the list could not be read again (%s, %s)", type(stop).__name__,
                 failure.error_kind(stop))
        self.write_failure("read the documents list again", "the list stopped partway",
                           extra=failure.list_stop(failure.list_code(stop)))
        listing.read_again_stopped(self, (
            "The BBVA list could not be read again whole (%s), so this run stops here."
            % failure.list_code(stop)))

    def download_one(self, page, doc: Document, filename: str):
        """Download one document PDF straight to its final path.

        The document's own row is found again in a recent listing, by its
        title, date and account and the number Discover gave it, and its
        PDF is asked for by that row's id. Nothing is pressed.
        """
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

        # Each PDF comes back from the Postfach download call, made
        # from inside the page. Nothing is clicked. The document is looked
        # up again by kind, account and date first.
        if not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)
        # How many documents alike the app knows, this one among them, so a
        # row found by its number alone is taken only when the listing shows
        # as many (site.resolve_item).
        alike = _twins(doc.to_dict(), self.discovery.data, fields=ALIKE)
        try:
            # A document whose row the list read for its day does not show
            # as read is not opened. That is the read rule working, not a
            # failure, and Discover counted it with the messages to open
            # first, so it is said and left as it is (#218). Inside the try,
            # since that list read can answer signed out too.
            held = site.not_opened(page, doc.item_id, doc.date, config=self.config)
            if held:
                self._not_opened(doc, site.NOT_OPENED_UNREAD if held == site.UNREAD
                                 else site.NOT_OPENED_UNKNOWN)
                return
            saved = site.download_document(page, doc.title, doc.date, out_path,
                                           item_hint=doc.item_id,
                                           client_hint=doc.client_id,
                                           occurrence=doc.occurrence,
                                           account=doc.account,
                                           category=doc.category,
                                           number_rows=self._numbered, twins=alike,
                                           config=self.config)
        except site.NotOpened as why:
            # The same rule met by resolve_item, when the check above did
            # not see the row. Left as it is, as above.
            self._not_opened(doc, str(why))
            return
        except site.SessionExpired:
            # Stop the whole run. Continuing would file every remaining
            # document as "manual review" and finish looking successful while
            # having saved nothing.
            print("\n  !! BBVA answered with a sign-in error instead of a document.")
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
            log.info("Opened the ZIP for the %s of %s", doc.category or "document",
                         doc.date or "no date")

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

    def _not_opened(self, doc: Document, why) -> None:
        """A listed document whose row the last list read does not show as
        read. Its record keeps its state, in progress and in the listing,
        and its notes say why once, however many runs meet it. A copy saved
        before, under Download again, is kept and said as such. The run does
        not fail for it."""
        if saved_copy.holding(self, doc.key):
            print("  This message is already saved, left as it is. The Postfach does not show")
            print("  it as read now, so it is not opened again.")
            self.stats["skipped_completed"] += 1
            return
        print(f"  {why}")
        note = str(why)
        store = self.progress if self.progress.get(doc.key) else self.discovery
        rec = store.get(doc.key)
        if not isinstance(rec, dict):
            return
        kept = [n for n in str(rec.get("notes") or "").split("; ")
                if n and n not in (site.NOT_OPENED_UNREAD, site.NOT_OPENED_UNKNOWN)]
        notes = "; ".join(kept + [note])
        if notes != rec.get("notes"):
            store.update(doc.key, {**rec, "notes": notes})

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
            # No URL exists for a BBVA document: it is fetched by a
            # (type, id) pair. The id is account-specific, so the CSV
            # records only which KIND of document this was.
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
        limit = self.config.get("pilot_count", 5)
        if self.args.max_docs and self.args.max_docs > 0:
            limit = min(limit, self.args.max_docs)
        # Only as many messages are opened as the Pilot's newest documents
        # need (bbva_site._message_rows), counting only documents this run
        # would take (App._takes).
        self._most = limit
        self.cmd_discover()
        docs = self._select(limit=limit)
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
            print(f"This downloads ALL available BBVA documents ({scope}).")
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
                      postmortem: dict = None, extra: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke."""
        if self.stats.get("failure_files"):
            return
        extra = dict(extra or {})
        if postmortem:
            extra["postmortem"] = postmortem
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
            provider='BBVA', text=text, extra=extra)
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
            provider='BBVA')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('BBVA', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        try:
            tab.sure()
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = not getattr(site, "NOT_MAPPED", "")
            # Diagnose never reloads the tab. When the page's list request
            # is past the browser's 250 timings (the portal of 2026-11-19),
            # the list cannot be read here, and the report says so rather
            # than blame the Postfach (site.goto_documents reloads for it).
            info["list_in_view"] = site.list_in_view(page)
            # The survey stays, for the day the site changes. Read only,
            # web.bbva.de pages only, the only links it follows are the few whose
            # text is exactly a document word, account numbers
            # are masked and JSON bodies are recorded as shape only.
            info["survey"] = site.survey(page)
            try:
                # The kinds and years a run asks for, from the same config and
                # command line, so a report lists what a run lists
                # (test_every_diagnose_lists_as_its_discover_does).
                # No message is opened. Diagnose describes the list's
                # shape, the bank's own letters and the messages this
                # install read before, and counts the rest.
                docs = site.collect_documents(
                    page, keep=scope.period_filter(self.args, self.config),
                    config=self.config, details=False)
                info["messages_not_opened"] = (getattr(site, "_summary", {}) or {}).get("unasked", 0)
            except Exception as e:
                # A list with no read flag stops here too, and its rows'
                # field names below show what the flag is called.
                # This read `except site.NotMapped`, a name no module in
                # this repository defines. An except clause is evaluated
                # only when something is raised, so it cost nothing until
                # collection failed, and then it replaced the real error
                # with an AttributeError about the handler itself.
                info["collect_error"] = "%s: %s" % (type(e).__name__, e)
                docs = []
            # The names of the list rows' fields, never their values, so one
            # Diagnose shows what the bank calls a read flag (#218).
            info["list_fields"] = site.list_fields()
            # Each name a read flag may go by, written as itself, with only
            # the type a row holds under it and, for true or false, how
            # many rows are each, never a value (site.flag_candidates).
            info[Fixed("flag_candidates")] = site.flag_candidates(site.last_candidates())
            info["collected"] = len(docs)
            info["samples"] = []
            for d in docs[:12]:
                cat, summ, _ = doc_types.classify_document(d.get("title", ""), self.rules)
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
        sv = info.get("survey") or {}
        print(f"Pages surveyed: {len(sv.get('pages', []))}   "
              f"JSON/PDF responses seen: {len(sv.get('responses', []))}")
        print(f"Rows collected: {shape_tree(info.get('collected', '?'), words)}")
        # Only on the signed-in portal. A signed-out tab or one of another
        # site says so in its own fields, and the cause there is the sign-in.
        if info.get("list_in_view") is False and info.get("signed_out") is False:
            print("  The BBVA tab does not show its list request, which Diagnose needs.")
            print("  Run Login or Discover first, which reloads that tab once so it")
            print("  does, then run Diagnose again.")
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
                          provider='BBVA',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "BBVA Documents - run summary",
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
            f"Left for download by hand: {s.get('by_hand', 0)}",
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
        description="Local supervised BBVA document downloader (read-only)")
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
