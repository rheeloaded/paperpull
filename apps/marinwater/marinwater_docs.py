"""Marin Water bill downloader (local, supervised).

Marin Water keeps its customers' bills on its Paymentus payment portal,
at its Paymentus sign-in address. This downloads the bill PDFs the portal's
Bill History lists. The orchestrator below is the same one every
other statement app runs on. Everything about the site itself is in
marinwater_site.py.

Usage:
    python marinwater_docs.py --login       verify connection to your browser
    python marinwater_docs.py --discover    list available documents
    python marinwater_docs.py --pilot       download the newest few, then stop
    python marinwater_docs.py --all         download everything in scope
    python marinwater_docs.py --resume      continue an interrupted run
    python marinwater_docs.py --verify      re-validate every saved PDF
    python marinwater_docs.py --diagnose    dump page structure (no downloads)
    python marinwater_docs.py --record      record the path you take to one document
    python marinwater_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement

READ-ONLY: this tool only reads Bill History and saves the bill PDFs
Marin Water already generated. It never pays a bill, sets up autopay or a payment
arrangement, enrolls in anything, starts, stops or transfers service, or
changes any account setting. Everything stays on this machine, and nothing
is sent to any external service.
"""
from __future__ import annotations

from paperpull_core import failure
from paperpull_core import listing
from paperpull_core import pressing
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
from hashlib import sha256
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, intake, receipt_pdf, shared_folder
from paperpull_core import browser as browser_launcher
import marinwater_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component
from paperpull_core.keys import migrate_account_keys as _migrate_account_keys
from paperpull_core.words import Fixed, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("marinwater_docs")

# What a run says when the portal's bot protection answers.
CHALLENGED = [
    "Marin Water's payment portal asked to check the browser, so this run stops here.",
    "Everything saved so far is kept. Answer it yourself in the open browser",
    "window, then run Resume to carry on from where this stopped.",
]


def pilot_failed(progress: dict, docs) -> bool:
    """True unless every document the pilot chose is recorded as completed.
    The gate a pilot is: nothing else runs until one document has landed."""
    if not docs:
        return True
    for d in docs:
        rec = progress.get(d.key) if isinstance(progress, dict) else None
        if not isinstance(rec, dict) or rec.get("state") != State.COMPLETED.value:
            return True
    return False


def persistable(url: str) -> str:
    """A URL as it may be written to discovery.json, progress.json or the
    index CSV: scheme, host and path only. A query string can carry a
    signed token or an account id, and a stored one would outlive the
    session it belonged to. Anything that is not an https URL is kept
    as it is when it has no "?" or "#", else cut at the first of them."""
    from urllib.parse import urlsplit, urlunsplit
    u = (url or "").strip()
    if not u:
        return ""
    try:
        parts = urlsplit(u)
    except ValueError:
        return u.split("?", 1)[0].split("#", 1)[0]
    if parts.scheme and parts.netloc:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return u.split("?", 1)[0].split("#", 1)[0]


DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


def notice_summary(title: str) -> str:
    """What a notice is called in its file name. The shared rules have no
    word for a letter, and the utility notices carry their own subject, which
    can run to a whole sentence, so it is cut at a word near sixty
    characters."""
    text = re.sub(r"\s+", " ", title or "").strip().rstrip(".!?")
    if len(text) <= 60:
        return text or "Notice"
    return text[:60].rsplit(" ", 1)[0]


class Document:
    """One Marin Water bill."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", **kw):
        self.title = title
        # Always empty: the account a bill belongs to is never written down.
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        # The bill date is encoded in its stable ID as bill-YYYY-MM-DD.
        self.document_id = document_id
        self.pdf_sha256 = kw.get("pdf_sha256", "")
        self.ambiguous = bool(kw.get("ambiguous", False))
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
        """Stable identity from the bill date and a fingerprint when needed."""
        if self.document_id:
            return f"id:{self.account}:{self.document_id}" if self.account \
                else f"id:{self.document_id}"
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


def told_apart_by(record: dict) -> str:
    """Stable filename suffix for a bill whose base name is already in use."""
    doc_id = str((record or {}).get("document_id") or "").strip()
    m = site.BILL_ID_RE.fullmatch(doc_id)
    if m:
        digest = m.group("digest")
        return digest[:10] if digest else m.group("date").replace("-", "")
    return doc_id[-6:] if doc_id else ""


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
            if migrate_legacy_keys(store.data):
                store.save(backup=True)
        self.index_csv = CsvFile(self.paths.document_index_csv,
                                 DOCUMENT_INDEX_COLUMNS, self.paths.backups, once=True)
        self.rules = doc_types.load_rules()
        # The owner's name first. The site adds what names the account, its
        # number, once Bill History shows it.
        site.set_private_words([self.config.get("owner", "")])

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
            # Reuse the person's own tab on the payment portal, the page they
            # left open for this, before one on ipn4.paymentus.com. With none open,
            # a tab of this run's own is opened, never a tab of another site
            # (tabs.new_tab), and the run then says the portal tab is not open. Matched on the parsed
            # host, never a substring, since "provider.com" in an address also
            # matches "provider.com.phish.example".
            live = [p for p in ctx.pages if not p.is_closed()]
            dom = sorted((p for p in live if site.is_safe_url(p.url or "")),
                         key=lambda p: 0 if site.on_portal(p) else 1)
            self._work_page = tabs.pick(ctx, dom,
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
        # A tab off ipn4.paymentus.com is never asked anything, read or
        # prompted about: nothing on another site is this run's to resolve.
        try:
            where = page.url or ""
        except Exception:
            where = ""
        if not site.is_safe_url(where):
            self.progress.save(backup=True)
            print("\n!! The browser tab left ipn4.paymentus.com, so this run stops.")
            print("   Nothing was pressed there. Open ipn4.paymentus.com with login.bat and run this again.")
            raise SystemExit(0)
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
            print("\n!! ipn4.paymentus.com appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9318")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        # A real Edge or Chrome first, which is also what the site's own
        # sign-in expects. Any Chromium-based browser will do.
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in ipn4.paymentus.com browser...\n")
        page = self.page()
        # What only a signed-in portal tab shows, Bill History's own list.
        try:
            listed = site.bill_list_opens(page)
        except site.Challenged:
            print("!! Marin Water's payment portal asked to check the browser, so Login could")
            print("   not read Bill History. Answer it yourself in the open browser window,")
            print("   then re-run --login.")
            self.close()
            return
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but ipn4.paymentus.com shows its sign-in page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif listed:
            print("Success. Connected, and Bill History lists your bills.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but Bill History could not be read, so this cannot say whether")
            print("you are signed in. Look at the browser window and answer anything Marin Water")
            print("asks there yourself. Open your bills on the payment portal in that window,")
            print("then run --diagnose.")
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

    def _record_rawdoc(self, r, source_url: str, *, ambiguous=None) -> int:
        """Record one bill (a RawDoc) read from Bill History.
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
        if category == doc_types.OTHER:
            summary = notice_summary(title)
        date = (r.date_text or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            date, _ = site.parse_period_date(title)
            date = date or ""
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        doc = Document(title=title, category=category, summary=summary,
                       date=date, confidence=confidence, source_url=persistable(source_url),
                       href=persistable(getattr(r, "href", "") or ""),
                       account="",
                       ambiguous=ambiguous,
                       document_id=(getattr(r, "document_id", "") or "").strip())
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            previous = self.progress.get(doc.key) or {}
            rec["state"] = previous.get("state", State.DISCOVERED.value)
            self.discovery.update(doc.key, rec, save=False)
            return 1
        # refresh which page the doc's download link lives on, and its own path
        fields = {"source_url": doc.source_url, "href": doc.href}
        if ambiguous is not None:
            fields["ambiguous"] = doc.ambiguous
        self.discovery.update(doc.key, fields, save=False)
        return 0

    def _viewer(self):
        """The request context a bill's PDF is asked for in, made fresh by
        Playwright itself and never the browser's own. It holds no cookie,
        header or storage of the signed-in Paymentus tab, so the PDF viewer
        never sees the portal's session. The caller disposes of it."""
        return self._pw.request.new_context()

    def _split_dates(self) -> set[str]:
        dates = set()
        for store in (self.discovery, self.progress):
            for record in store.data.values():
                match = site.BILL_ID_RE.fullmatch(record.get("document_id") or "")
                if match and match.group("digest"):
                    dates.add(match.group("date"))
        return dates

    def _replace_date_record(self, day: str, variant_ids: set[str]) -> bool:
        """Replace a date-only record after identifying any PDF it already saved."""
        old_id = f"bill-{day}"
        old_key = f"id:{old_id}"
        # The saved records are gone through rather than asked for one key,
        # so the census of what Export history carries sees what this reads
        # (core/tests/test_a_minimal_history_skips_what_the_app_did.py).
        previous = next((rec for key, rec in self.progress.data.items() if key == old_key), None)
        if previous and (previous.get("downloaded_ok") or previous.get("state") in (
                State.COMPLETED.value, State.PDF_VERIFIED.value)):
            digest = previous.get("pdf_sha256")
            if not digest:
                path = self.paths.root / Path(previous.get("pdf_path") or "")
                # Asked inside a try, so a folder the run may not search is
                # an unmatched file rather than a Discover that stops
                # (shared_folder.file_there).
                if not shared_folder.file_there(path):
                    return False
                try:
                    digest = sha256(intake.read_file(path, limit=site.MAX_PDF_BYTES)).hexdigest()
                except (OSError, ValueError, intake.TooLarge):
                    return False
            new_id = f"{old_id}-{digest}"
            if new_id not in variant_ids:
                return False
            new_key = f"id:{new_id}"
            current = self.progress.get(new_key) or {}
            if not (current.get("downloaded_ok") or current.get("state") in (
                    State.COMPLETED.value, State.PDF_VERIFIED.value)):
                self.progress.update(new_key, {**previous, "document_id": new_id,
                                               "pdf_sha256": digest, "ambiguous": False}, save=False)
                self.progress.data.pop(old_key, None)
                # Saved only when a record moved, so a Discover that changes
                # nothing leaves no backup behind.
                self.progress.save(backup=True)
            # With that bill saved already under its own identity, as after
            # Restore deleted files, the date-only record stays, since it
            # is the one that names the file it saved.
        self.discovery.data.pop(old_key, None)
        return True

    def _record_listed(self, docs) -> tuple:
        """Record the bills a list read, whole or stopped partway, and return
        how many are new and the dates held for Restore deleted files.

        A bill saved under its date alone, whose date now shows bills told
        apart by their PDFs, moves to the identity its saved PDF matches
        (_replace_date_record). When none matches, it and its date's bills
        are held, so nothing saves that bill a second time. A stopped list
        goes through this too, since Resume carries on from what it kept.
        A bill read under its date alone on a date already told apart by
        PDFs is one a stopped list read before its date was settled, and it
        is not recorded, since no such bill can be fetched."""
        variants: dict[str, set[str]] = {}
        for raw in docs:
            match = site.BILL_ID_RE.fullmatch(raw.document_id)
            if match and match.group("digest"):
                variants.setdefault(raw.date_text, set()).add(raw.document_id)
        held = {day for day, ids in variants.items() if not self._replace_date_record(day, ids)}
        for day in held:
            old_key = f"id:bill-{day}"
            if self.discovery.get(old_key):
                self.discovery.update(old_key, {"ambiguous": True}, save=False)
        split = self._split_dates()
        n_new = 0
        for r in docs:
            match = site.BILL_ID_RE.fullmatch(r.document_id or "")
            if match and not match.group("digest") and r.date_text in split:
                continue
            # An existing completed date-only record may need manual matching
            # when its original PDF cannot be identified.
            n_new += self._record_rawdoc(r, site.BILLING_URL, ambiguous=r.date_text in held)
        return n_new, held

    def cmd_discover(self, quiet: bool = False) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        n_new = 0
        # The tab is taken the way each bill takes it: the person's own tab
        # on the payment portal, never one of this run's own or a tab of
        # another site.
        page = self._on_its_site()
        # Bill History is then read in one go by the site layer, so a
        # sign-out anywhere on the way reaches the boundary below and stops
        # the run, rather than a prompt to sign in again.
        self.check_session(page)
        viewer = self._viewer()
        try:
            docs = site.collect_download_docs(page, viewer=viewer, split_dates=self._split_dates())
        except site.SessionExpired:
            self.session_ended()
        except site.Challenged:
            self.challenged()
        except site.SeveralAccounts as several:
            print(f"\n!! This sign-in's Bill History lists the bills of {several.count} accounts.")
            print("   This connector reads a sign-in with one account.")
            print("   Nothing was listed.")
            self.write_failure("read the documents list", "the list holds more than one account")
            raise SystemExit(1)
        except site.ListStopped as stop:
            # What was listed is kept, and the listing stays noted as one
            # that stopped, so neither this run nor a Resume calls it whole.
            # A bill saved under its date alone is matched to what was
            # read here as on a whole list, since Resume carries on from
            # these records (_record_listed).
            self._record_listed(stop.docs)
            self.discovery.save()
            print(f"\n!! The Marin Water bill history stopped partway, since {stop}.")
            print(f"   The {len(stop.docs)} bill(s) listed before it stopped are kept,")
            print("   and this run stops rather than call the list read. Run it again.")
            self.write_failure("read the documents list", "the list stopped partway")
            raise SystemExit(1)
        finally:
            viewer.dispose()

        n_new, held = self._record_listed(docs)
        self.discovery.save()
        log.info("bill history: %d bills, %d new", len(docs), n_new)
        for day in sorted(held):
            # Once Restore deleted files has saved every bill the date now
            # lists, there is nothing left to ask for, so it is not said again.
            listed = {r.document_id for r in docs if r.date_text == day}
            if listed and all((self.progress.get(f"id:{i}") or {}).get("downloaded_ok")
                              for i in listed):
                continue
            print(f"\n!! The archived bill for {day} could not be matched to a PDF in Bill History.")
            print("   The existing archive is preserved. Use Restore deleted files for this date")
            print("   to save the individually identified PDFs.")

        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)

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
        docs = []
        restore = getattr(self.args, "redownload", False)
        for record in self.discovery.data.values():
            doc = Document.from_dict(record)
            if doc.ambiguous:
                identity = site.BILL_ID_RE.fullmatch(doc.document_id)
                if not (restore and identity and identity.group("digest")
                        and identity.group("date") == doc.date):
                    continue
            if self._in_scope(doc):
                docs.append(doc)
        docs.sort(key=lambda d: (d.date or "0000", d.document_id), reverse=True)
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
        """The tab Discover and the next bill are taken in: the account
        holder's own tab on Marin Water's payment portal. The portal's links
        carry a token of the session that tab signed in with, which a tab of
        this run's own never has, so no documents page is opened by address
        and a run with that tab closed stops and says so
        (tabs.on_its_site). A tab outside Paymentus's customer portal stops
        the run before any bill is read."""
        page = tabs.on_its_site(self, site.is_safe_url, "ipn4.paymentus.com")
        if not site.on_portal(page):
            tabs.stop(self, [
                "Open the Marin Water customer portal in the PaperPull browser.",
                "If the session expired, sign in again, then run Resume.",
            ])
        return page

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
                # The portal answered a bill as a signed-out session. Every
                # bill after it would get the same answer, so the run stops
                # here, with nothing recorded against this one.
                self.session_ended()
            except site.Challenged:
                self.challenged()
            except site.ListStopped as stop:
                self.list_stopped(stop)
            except Exception as e:
                kind = failure.error_kind(e)
                log.info("Could not download the selected bill: %s", kind)
                self._record(doc, State.FAILED, notes=kind)
                self.stats["failed"] += 1
            self._delay()

    def session_ended(self) -> None:
        """Stop the run because ipn4.paymentus.com has signed the session out.
        Progress is saved, nothing is recorded for review, and the run ends
        as one that stopped (tabs.stop)."""
        tabs.stop(self, [
            "ipn4.paymentus.com answered as signed out, so this run stops here.",
            "Everything saved so far is kept. Sign in again in the open browser",
            "window, then run Resume to carry on from where this stopped.",
        ])

    def challenged(self) -> None:
        """Stop the run because the portal's bot protection answered in its
        place. Progress is saved and nothing is recorded for review
        (tabs.stop)."""
        tabs.stop(self, CHALLENGED)

    def list_stopped(self, stop) -> None:
        """Stop the run because Bill History, read again for a bill, could
        not be read whole. Every bill after it would read it again and
        fail the same way, so the run stops once. Nothing is recorded
        against the bill, and the run leaves as one whose list did not end
        whole, which only a run that lists carries on from
        (listing.read_again_stopped)."""
        log.info("the bill history could not be read again: %s", failure.error_kind(stop))
        self.write_failure("read the documents list again", "the list changed or stopped")
        listing.read_again_stopped(self, (
            f"The Marin Water bill history stopped while bills were being fetched, since {stop}, "
            "so this run stops here."))

    def download_one(self, page, doc: Document, filename: str):
        """Save one bill after matching its recorded identity in Bill History."""
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # Only a name already taken in the folder gets the bill date
        # (told_apart_by).
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=told_apart_by(doc.to_dict()))
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        # The site layer finds this bill and fetches it.
        trace: list = []
        viewer = self._viewer()
        try:
            saved = site.download_bill(page, None, doc.date, out_path,
                                       title=doc.title, trace=trace, href=doc.href,
                                       document_id=doc.document_id, viewer=viewer,
                                       split_dates=self._split_dates(),
                                       read_again=not getattr(self, "_viewer_refusing", False))
        finally:
            viewer.dispose()
        # A capture that failed must not leave a convincing empty file behind.
        if out_path.exists() and (
                out_path.stat().st_size == 0 or out_path.read_bytes()[:5] != b"%PDF-"):
            out_path.unlink()
            saved = False
        if not saved:
            attempt = self.paths.diagnostics / "download-attempt.json"
            write_shaped(attempt, {
                "timestamp": now_iso(), "date": doc.date,
                "landed_on": site.redact(page.url or ""),
                "responses": trace[:80]}, words_for('Marin Water', site))
            print(f"  A local download diagnostic is in {attempt}.")
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF")
            self._write_row(doc, "Capture failed", State.FAILED.value)
            self.write_failure('capture the document', 'the document would not render')
            self.stats["failed"] += 1
            print("  Could not capture this document. Nothing was saved, and the next run tries it again.")
            # A bill refused by the PDF viewer right after Bill History was
            # read again is that bill's alone. After two such bills in a row,
            # each bill left is asked for once from the list already read,
            # and the list is not read again for it, so a bill the viewer
            # serves is still saved and each costs one request.
            refused_fresh = any(isinstance(t, dict) and t.get("why") == site.REFUSED_AFTER_A_FRESH_LIST
                                for t in trace)
            self._viewer_refused = getattr(self, "_viewer_refused", 0) + 1 if refused_fresh else 0
            if self._viewer_refused >= 2 and not getattr(self, "_viewer_refusing", False):
                self._viewer_refusing = True
                print("  The bill viewer refused two bills in a row right after Bill History was")
                print("  read again, so each bill left is asked for once, without reading it again.")
            return
        self._viewer_refused = 0
        self._viewer_refusing = False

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
        doc.pdf_sha256 = sha256(intake.read_file(out_path, limit=site.MAX_PDF_BYTES)).hexdigest()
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
            "Source URL": persistable(doc.href),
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
        if not self.args.dry_run and pilot_failed(self.progress.data, docs):
            # A pilot is the gate before a full run, so a pilot whose document
            # did not land as a valid PDF is a run that stopped, not a clean one.
            raise SystemExit(1)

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
            print(f"This downloads ALL available Marin Water bills ({scope}).")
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
                      postmortem: dict = None, extra: dict = None) -> None:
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
            provider='Marin Water', text=text, extra=extra)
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
        print("  The diagnostic is available locally for troubleshooting.")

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
            provider='Marin Water',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        """Survey the statements area and write a file a tester can attach to
        the GitHub issue. No screenshot, digit runs masked, JSON bodies as
        shape only. Nothing is downloaded and nothing but a documents link is
        followed."""
        self.stats["mode"] = "diagnose"
        words = words_for('Marin Water', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso(),
                "note": Fixed("A survey of the Marin Water Bill History page. It is what a "
                              "repair of the site layer is checked against.")}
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
            info["survey"] = site.survey(page)
            if found:
                site.expand_all(page)
                site.scroll_full_page(page)
            info["row_counts"] = {}
            for name, sel in [("doc_row", site.FALLBACK["doc_row"]),
                              ("table rows", "table tbody tr"),
                              ("bill rows", site.BILL_ROW)]:
                try:
                    info["row_counts"][name] = page.locator(sel).count()
                except Exception as e:
                    info["row_counts"][name] = f"ERR {e}"
            found_docs = []
            if found:
                try:
                    found_docs = site.collect_download_docs(page, resolve_ids=False)
                except (site.ListStopped, site.SessionExpired, site.Challenged) as e:
                    info["list_stopped"] = str(e)[:200]
                    found_docs = getattr(e, "docs", [])
                # The fetched table's header, its rows, and any pager or
                # count it showed, so a list that stops can be repaired.
                info["bill_table"] = site.list_facts()
            info["documents_recognized"] = [{"date": b.date_text, "kind": b.kind, "has_id": bool(b.document_id)}
                                            for b in found_docs[:40]]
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
        print("  The detailed diagnostic is available locally for troubleshooting.")
        print("  Text not on PaperPull's fixed list is replaced with its shape.")
        print(f"Documents page found: {shape_tree(info.get('documents_page_found', '?'), words)}, "
              f"documents recognized: {len(info.get('documents_recognized', []))}, "
              f"rows: {shape_tree(info.get('rows_collected', '?'), words)}")

    # -- summary -----------------------------------------------------------

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written or repaired to take the same one. Downloads nothing, and
        captures no keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Marin Water',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Marin Water Documents - run summary",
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
        description="Local supervised Marin Water bill downloader (read-only)")
    for name, help_text in [
            ("login", "verify connection to your signed-in browser"),
            ("discover", "list available documents; writes discovery.json"),
            ("pilot", "download a configured sample of the newest in-scope bills"),
            ("all", "download everything in scope (asks for confirmation)"),
            ("resume", "continue an interrupted run"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "dump the Bill History page structure (no downloads)"),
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
    ap.add_argument("--type", help="Statement")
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
