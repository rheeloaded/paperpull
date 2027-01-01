"""American Express statement & tax-document downloader (local, supervised).

Usage:
    python amex_docs.py --login       verify connection to your browser
    python amex_docs.py --discover    list available documents
    python amex_docs.py --pilot       download the 5 newest, then stop
    python amex_docs.py --all         download everything in scope
    python amex_docs.py --resume      continue an interrupted run
    python amex_docs.py --verify      re-validate every saved PDF
    python amex_docs.py --diagnose    dump page structure (no downloads)
    python amex_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Year-End Summary"|"Tax Document"

READ-ONLY: this tool only reads the Statements & Activity / documents area and
downloads PDFs that American Express already generated. It never pays a bill,
transfers a balance, moves money, redeems rewards, or changes any account
setting. Everything stays on this machine; nothing is sent to any external
service.
"""
from __future__ import annotations

from paperpull_core import shared_folder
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
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, receipt_pdf
from paperpull_core import browser as browser_launcher
import amex_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component
from paperpull_core.keys import migrate_account_keys as _migrate_account_keys
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (PROJECT_DIR, CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore,
                     Paths, atomic_write_text, build_pdf_filename, ensure_owner,
                     load_config, now_iso, sanitize_component, set_filename_owner,
                     unique_path)

log = logging.getLogger("amex_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One American Express document."""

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
        self.document_id = document_id  # American Express's stable per-document UUID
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
        """Stable identity. American Express's API gives each document a durable
        documentId (UUID) - use it. Fall back to category:date:title:account
        for anything discovered without one."""
        if self.document_id:
            return f"id:{self.document_id}"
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


def _and(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _kept_words(named: set) -> str:
    """The documents of rows that stayed through a switch, in words, "the
    year-end summaries of 2029 and 2030" or "the statement dated 2030-11-11"."""
    years = sorted(when for kind, when in named if kind == "ye")
    dates = sorted(when for kind, when in named if kind == "stmt")
    parts = []
    if years:
        parts.append("the %s year-end summary" % years[0] if len(years) == 1
                     else "the year-end summaries of %s" % _and(years))
    if dates:
        parts.append("the statement dated %s" % dates[0] if len(dates) == 1
                     else "the statements dated %s" % _and(dates))
    return " and ".join(parts)


def migrate_legacy_keys(records: dict) -> int:
    """Move records written while the account was cut to forty characters.

    Only a record whose key is exactly the new one with the last four taken
    off is moved, so nothing is guessed. An archive whose account names were
    short enough to fit has no such records and nothing happens.
    """
    return _migrate_account_keys(records, lambda r: Document.from_dict(r).key)


def read_leave_out_cards(value) -> list:
    """The card names leave_out_cards gives, as site.card_name_key matches
    them, each once, or [] to leave no card out, the setting missing or
    empty. Anything but a list of names stops the run before the browser
    is asked anything, in words that never repeat what the setting holds."""
    if value is None:
        return []
    names = [site.card_name_key(v) if isinstance(v, str) else "" for v in value] \
        if isinstance(value, list) else [""]
    if not all(names):
        raise pressing.Stop("read the settings", "the settings could not be read", [
            "leave_out_cards in this app's config.json has to be a list of card names as "
            "the card switcher shows them, written like [\"Corporate Card\"], or empty, [], "
            "to read every card.",
            "Nothing was read. Put it right in config.json, then run this again."])
    return list(dict.fromkeys(names))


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

        self._pw = None
        self._browser = None
        self._context = None
        self._work_page = None
        self._cdp_mode = False
        self._card_count = None
        self._cards_left = []
        self._cards_left_out = []
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "discovered": 0, "statements": 0, "tax_documents": 0,
            "insurance_documents": 0,
            "other": 0, "skipped_completed": 0, "skipped_out_of_scope": 0,
            "skipped_without_number": 0, "manual_review": 0,
            "failed": 0, "duplicate_filenames": 0,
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
            # Reuse the user's already-signed-in tab. Amex keeps its session in
            # an in-memory token tied to THAT tab, so a fresh tab (or any
            # page.goto) would be unauthenticated and bounce to login.
            # Matched on parsed host, not substring: "provider.com" in the
            # URL also matches "provider.com.phish.example".
            # With no tab of the person's on the site, a tab of this run's own
            # is opened, never a tab of another site, and the first document
            # stops the run and says so (tabs.on_its_site).
            live = [p for p in ctx.pages if not p.is_closed()]
            amex = [p for p in live if site.is_safe_url(p.url or "")]
            self._work_page = tabs.pick(ctx, amex,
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
            print("\n!! American Express appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9227")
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
        print("Checking the connection to your signed-in American Express browser...\n")
        page = self.page()
        ok = site.open_the_list(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but American Express shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything American Express asks there yourself. If it shows your")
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
        # (config default_start_date, if set).
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not doc.date or doc.date < floor):
            return False
        if a.end_date and (not doc.date or doc.date > a.end_date):
            return False
        # A card leave_out_cards names is not read, nor are the documents an
        # earlier list holds of it.
        if doc.account and self._is_left_out(doc.account):
            # Said in the summary, by name, as a card the listing passed over.
            left_out = self.__dict__.setdefault("_cards_left_out", [])
            if doc.account not in left_out:
                left_out.append(doc.account)
            return False
        return True

    def _leave_out(self) -> list:
        """The card names leave_out_cards gives, [] for every card."""
        return read_leave_out_cards(self.config.get("leave_out_cards"))

    def _is_left_out(self, account: str) -> bool:
        return site.card_name_key(site.account_name(account)) in self._leave_out()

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
                       account=acct,
                       date_text=getattr(r, "date_text", ""))
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        self.discovery.update(doc.key, {"row_index": r.row_index,
                                        "href": r.href}, save=False)
        return 0

    def _record_rawdoc(self, r, source_url: str) -> int:
        """Record one scraped document (a RawDoc) from an American Express page.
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
        date = (r.date_text or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            date, _ = site.parse_period_date(title)
            date = date or ""
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        acct = (r.account or "").strip()
        full_summary = f"{summary} {acct}".strip() if acct else summary
        doc = Document(title=title, category=category, summary=full_summary,
                       date=date, confidence=confidence, source_url=source_url,
                       account=acct)
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        # refresh which page the doc's download link lives on
        self.discovery.update(doc.key, {"source_url": source_url, "account": acct}, save=False)
        return 0

    def cmd_discover(self, quiet: bool = False) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        leave_out = self._leave_out()
        page = self.page()
        n_new = 0
        # Amex holds the session in an in-memory token, so we reach the
        # "Statements and Year End Summaries" page by CLICKING through the SPA
        # (never page.goto, which logs out). Statements + year-end summaries all
        # live on that one page as download-button controls.
        if not site.goto_documents(page):
            self.check_session(page)
            if not site.goto_documents(page):
                self.write_failure("open the statements list",
                                   "the statements page could not be reached")
                log.info("could not reach the statements page after two tries")
                print("\n!! Could not reach the statements page. Discovery was not completed.")
                raise SystemExit(0)
        self.check_session(page)

        self._cards_left = []
        self._cards_left_out = []
        # A dialog left open by a run that stopped would cover the switcher.
        site.close_file_type_dialog(page, quiet=True)
        cards = site.list_cards(page, leave_out)
        # An archive already filed by card is not one card, and the one-card
        # way would save that card's history again under no card's name.
        filed = any(d.get("account") for d in self.discovery.data.values())
        if not cards and filed:
            raise pressing.no_answer("read the card switcher", "the card options did not show",
                                     "The card switcher could not be read, and this archive "
                                     "holds statements filed by card.")
        if not cards and site.shows_left_out_card(page, leave_out):
            # No switcher shows, or none could be read, and the card on show
            # may be one left out, so it is not read as the one card.
            raise pressing.no_answer(
                "read the card switcher", "the card options did not show",
                "The card switcher could not be read, and the card on show may be one "
                "leave_out_cards names, so it was not read.")
        if cards is None:
            self._only_the_card_on_show(page)
            cards = []
        if cards and all(c.get("left_out") for c in cards):
            raise pressing.Stop("read the settings", "every card is left out", [
                "Every card in the card switcher is named in leave_out_cards in this app's "
                "config.json, so no card was read.",
                "Take a card's name out of leave_out_cards to read it."])
        self._card_count = len(cards)
        total_controls = 0
        if len(cards) > 1 or (cards and (filed or not cards[0]["digits"]
                                         or cards[0].get("left_out"))):
            # A run that stopped at a switch, scoped or not, can leave the
            # switcher ahead of the list on show, and no note says so for
            # certain. So no card is read on the switcher's word, and each is
            # reached through a real switch and its waits, the one on show last.
            cards = site.card_on_show_last(page, cards)
            switched_once = False
            for card in cards:
                if card.get("left_out"):
                    # Never pressed, and said in the summary. It is the
                    # person's own choice, so the list is still whole.
                    log.info("a card leave_out_cards names was not read")
                    self._cards_left_out.append(card["label"])
                    continue
                if not card["digits"]:
                    # The PDF must name its card by number before it can be filed.
                    log.info("a card without a number was passed over")
                    self._cards_left.append("a card without a number")
                    self.stats["skipped_without_number"] += 1
                    self.stats["manual_review"] += 1
                    continue
                if self._cards_left_out and not switched_once and site.shows_card(page, card):
                    # Every card before it was left out, so this one would be
                    # read with no switch, and a run that stopped can leave the
                    # list of a card left out under it. On a shared ending its
                    # PDF names the same digits, and on any ending its rows
                    # would be listed as this card's and its PDF downloaded. The card left out is
                    # never pressed, so the person makes the switch.
                    log.info("the one card to read is on show with no card to switch through")
                    raise pressing.Stop("switch card", "no card to switch through", [
                        f"{card['label']} is already on show, and every card read before it is "
                        "left out by leave_out_cards, so it could not be reached through a switch, "
                        "and the list on show may still be another card's.",
                        "Choose any other card in the card switcher yourself, wait for its "
                        "statements to show, then run this again.", "Nothing was pressed."])
                switched = site.select_card(page, card)
                if card.get("turned_off"):
                    self._leave_card(card["label"])
                    continue
                switched_once = switched_once or bool(switched)
                if not switched:
                    raise pressing.no_answer("switch card", "the card did not switch",
                                             f"{card.get('label', 'A card')} could not be chosen in the card "
                                             "switcher, so the list was not read whole.")
                docs = site.collect_download_docs(page, account=card["label"])
                kept = site.kept_on_show(page)
                if kept is None:
                    raise pressing.Stop("read the statements", "a row that stayed could not be read", [
                        "A Download that stayed on the page from the card before could not be "
                        "read, so which document it is could not be told, and "
                        f"{card['label']}'s list was not read.",
                        "Nothing more was pressed."], list_unread=True)
                if kept:
                    docs = [r for r in docs if site.name_of(
                        "Year-End Summary" if r.kind == "year-end" else "Statement",
                        r.date_text) not in kept]
                    if self._listed_kind(kept):
                        self._leave_kept_rows(card["label"], self._listed_kind(kept))
                if not docs and not site.has_no_statements(page):
                    log.info("card %s has no statements and page did not say so", card["label"])
                    print(f"\n!! Could not find statements for {card['label']}. Discovery was not completed.")
                    raise SystemExit(0)
                total_controls += len(docs)
                for r in docs:
                    n_new += self._record_rawdoc(r, page.url)
        else:
            # With a single card that has a number, or no switcher, keep account empty
            # so a one-card archive keeps its keys, file names and summaries.
            docs = site.collect_download_docs(page, account="")
            if not docs and not site.has_no_statements(page):
                log.info("no statements found and page did not say so")
                print("\n!! Could not find statements. Discovery was not completed.")
                raise SystemExit(0)
            total_controls += len(docs)
            for r in docs:
                n_new += self._record_rawdoc(r, page.url)

        if total_controls == 0 and not self.stats.get("skipped_without_number") \
                and not site.has_no_statements(page):
            log.info("no download buttons were ever seen")
            print("\n!! No statement download controls were found. Discovery was not completed.")
            raise SystemExit(0)

        self.discovery.save()
        log.info("statements page: %d download controls, %d new", total_controls, n_new)

        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing). A card left
        # out leaves it short, so it stays noted as a listing that stopped,
        # and the run goes on with the cards it did read.
        if not self._cards_left:
            listing.read_whole(self)
        self.stats["discovered"] = len(self.discovery.data)

        if not quiet:
            docs = [Document.from_dict(v) for v in self.discovery.data.values()]
            finished = "Discovery did not finish every card" if self._cards_left \
                else "Discovery complete"
            print(f"\n{finished}. Documents known: {len(docs)}")
            accounts = {}
            for d in docs:
                if d.account:
                    accounts[d.account] = accounts.get(d.account, 0) + 1
            if accounts:
                print(f"  Accounts with statements ({len(accounts)}):")
                for acct, count in sorted(accounts.items(), key=lambda x: -x[1]):
                    print(f"    {count:7d}  {acct}")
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
            self._say_cards_left()
        return n_new

    def _only_the_card_on_show(self, page) -> None:
        """A card switcher that could not be read, one in the page that does
        not show, that is turned off, that something covers or that offered
        no card.

        Nothing pressed the switcher before cards were told apart, so on one
        card this is the path that has always worked, and the run goes on with
        the card on show, its keys, names and files as they always were. Yet
        several cards may be behind a broken switcher, so that card is never
        taken for every card. What was not read is said, counted for review
        and written to the failure file, and the listing is not noted as
        whole, so no Resume calls the list finished. Noting it whole would say
        what nobody saw, and on one card not noting it costs only a Resume
        that says to run Run All."""
        shown = site.current_card_label(page) or "the card on show"
        print(f"\n!! The card switcher on the statements page could not be read, so only {shown} was read.")
        print("   Any other card on this sign-in was not read, and this list is not noted as whole.")
        print("   With one card, nothing is missing.")
        self._cards_left.append(f"any card but {shown}, since the card switcher could not be read")
        self.stats["manual_review"] += 1
        self.write_failure("read the card switcher", "the card options did not show")

    def _leave_card(self, label: str) -> None:
        """Leave a card whose option the page has turned off, a canceled card
        say, which would otherwise stop every run at the same place and cost a
        person all their other cards. It is said by name, counted for review
        and written to the failure file, which never holds its name, and the
        listing is not noted as whole."""
        print(f"\n!! {label} is turned off in the card switcher, so its statements were not read.")
        print("   The other cards are read as usual, and this list is not noted as whole.")
        self._cards_left.append(f"{label}, turned off in the card switcher")
        self.stats["manual_review"] += 1
        self.write_failure("switch card", "a card option is turned off")

    def _listed_kind(self, named: set) -> set:
        """Those of the documents in `named`, as site.kept_on_show names them,
        that this archive lists at all, by its document types and its start
        date as _record_rawdoc goes by them. A kept row of a kind it never
        lists leaves nothing out."""
        floor = self.args.start_date or self.config.get("default_start_date")
        listed = set()
        for kind, when in named:
            category, date = (("Year-End Summary", f"{when}-12-31") if kind == "ye"
                              else ("Statement", when))
            if doc_types.wanted(category, self.config) and not (floor and date < floor):
                listed.add((kind, when))
        return listed

    def _leave_kept_rows(self, label: str, named: set) -> None:
        """Leave out the documents whose rows stayed on the page through the
        switch to this card, as site.kept_on_show names them now. A year-end
        summary's row is named by its year alone, the same on every card, so
        the page can keep it from the card before, and whose PDF its Download
        brings cannot be told (site._kept_years). Rather than stop every run
        with more than one card there, the rest of the card is read, and these
        are said by name, counted for review, and the listing is not noted as
        whole. No failure file is written, since this comes again on every
        run, and the run's one file is kept for something that went wrong."""
        words = _kept_words(named)
        one = len(named) == 1
        print(f"\n!! The Download{'' if one else 's'} of {words} stayed on the page from the card "
              f"before, so whose {'it is' if one else 'they are'} could not be told.")
        print(f"   {'It was' if one else 'They were'} not read as {label}'s, the rest of its "
              "statements are read as usual, and this list is not noted as whole.")
        self._cards_left.append(f"{words} of {label}, whose Download{'' if one else 's'} stayed "
                                "from the card before")
        self.stats["manual_review"] += 1

    def _say_cards_left(self) -> None:
        """What this run's list left out, by name, again where a person reads
        last, since a long run scrolls the first time away."""
        for left in self._cards_left:
            print(f"!! Not read: {left}.")
        for label in getattr(self, "_cards_left_out", []):
            print(f"Left out by leave_out_cards: {label}.")

    def _select(self, limit: Optional[int] = None, *, pending_for=None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        if pending_for is not None:
            docs = pending_for(docs)
        if limit and len(docs) > limit:
            by_acct = {}
            for d in docs:
                by_acct.setdefault(d.account or "", []).append(d)
            if len(by_acct) > 1 and limit >= len(by_acct):
                # Take from each card so a Pilot tests card switching,
                # then fill up to limit with the newest remaining documents.
                per_card = max(1, limit // len(by_acct))
                chosen = []
                for acct_docs in by_acct.values():
                    chosen.extend(acct_docs[:per_card])
                remaining = [d for d in docs if d not in chosen]
                chosen.extend(remaining[:max(0, limit - len(chosen))])
                docs = chosen
            else:
                docs = docs[:limit]
        if limit and len(docs) > limit:
            docs = docs[:limit]
        # Group by card account so all statements for a single card are
        # downloaded consecutively before switching to the next card.
        docs.sort(key=lambda d: d.account or "")
        return docs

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
        """The tab the next document is taken in, on American Express's own
        site and never a tab of another site. American Express keeps its
        session in the tab it was signed in with, so with no tab of the
        person's on the site the run stops here and says so
        (tabs.on_its_site)."""
        return tabs.on_its_site(self, site.is_safe_url, "American Express")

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

    def download_one(self, page, doc: Document, filename: str):
        """Download one document PDF: navigate (by SPA clicks, never page.goto)
        to the Statements & Year End Summaries page, click the row's Download,
        pick 'Billing Statement (PDF)' in the file-type dialog, and capture."""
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

        # Reach the statements page via SPA clicks (a hard navigation would drop
        # Amex's in-memory session).
        if not site.goto_documents(page):
            self.check_session(page)
            site.goto_documents(page)
        if not doc.account:
            card_count = getattr(self, "_card_count", None)
            if card_count is None:
                accounts = {d.get("account") for d in self.discovery.data.values() if d.get("account")}
                card_count = len(accounts) if accounts else 1
                # An older one-card archive says nothing about the live switcher.
                if card_count == 1 and self.stats.get("mode") == "resume":
                    site.close_file_type_dialog(page, quiet=True)
                    cards = site.list_cards(page, self._leave_out())
                    if cards:
                        card_count = len(cards)
                        self.stats["skipped_without_number"] = sum(not c["digits"] for c in cards)
                self._card_count = card_count
            if card_count > 1 or self.stats.get("skipped_without_number"):
                log.info("an unassigned record was left for review")
                self._record(doc, State.NEEDS_MANUAL_REVIEW,
                             notes="Record has no account and the switcher may have multiple cards "
                                   "or an account without a number")
                self._write_row(doc, "Needs Account", "Needs Manual Review")
                self.stats["manual_review"] += 1
                print("  The record could not be matched to a numbered card. Marked for manual review.")
                return
        else:
            if not site.ensure_card(page, doc.account, self._leave_out()):
                log.info("could not switch to card %s for download; left for manual review", doc.account)
                self._record(doc, State.NEEDS_MANUAL_REVIEW,
                             notes=f"Could not switch to card {doc.account}")
                self._write_row(doc, "Card switch failed", "Needs Manual Review")
                self.stats["manual_review"] += 1
                print(f"  Could not switch to card {doc.account} - marked for manual review.")
                return
            # A switch here, outside a listing, that kept rows of documents the
            # list holds leaves the list noted as one that stopped, as one that
            # stopped here did. A Resume in a later run may make no switch to
            # the card left on show, so it would know nothing of them.
            kept = site.kept_on_show(page)
            if kept != set() and (kept is None or self._listed_kind(kept)) \
                    and listing.last(self) != listing.STOPPED:
                listing.started(self)
        # A row that stayed through the switch to this card may bring the card
        # before's PDF, so it is never pressed for this one (site.KeptRow).
        try:
            saved = site.download_document(page, doc.category, doc.date, out_path)
        except site.KeptRow:
            log.info("a row that stayed from the card before was not pressed")
            self._record(doc, State.NEEDS_MANUAL_REVIEW,
                         notes="Its row stayed on the page from the card before")
            self._write_row(doc, "Row from the card before", "Needs Manual Review")
            self.stats["manual_review"] += 1
            print("  !! Its Download stayed on the page from the card before, so whose it is "
                  "could not be told. Nothing was pressed, and it is left for review.")
            return
        if not saved:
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

        # However a page redraws, what a switch waited for says only that a
        # list came, so on a sign-in filed by card the PDF itself has to name
        # its card. One that does not is kept for a person to look at, and
        # nothing is called done. With one card no record names a card.
        if doc.account and not site.names_card(
                receipt_pdf.pdf_text(out_path), doc.account,
                require_number_label=site.has_numberless_option(page)):
            try:
                quarantine = unique_path(self.paths.manual_review, out_path.name,
                                         self.config["max_path_length"])
                quarantine = receipt_pdf.move_to_review(
                    out_path, quarantine, self.config["max_path_length"])
            except OSError as error:
                note = "The rejected PDF could not be moved to Manual Review"
                if not isinstance(error, shared_folder.ReviewSourceChanged):
                    try:
                        shared_folder.remove_unkept(out_path, missing_ok=True)
                    except OSError:
                        note += " or removed from the download folder"
                    else:
                        note += " and was discarded"
                doc.pdf_path = doc.pdf_filename = ""
                self._record(doc, State.FAILED, notes=note)
                self._write_row(doc, "Rejected PDF not filed", State.FAILED.value)
                self.write_failure('validate the saved pdf', 'the rejected pdf could not be moved')
                self.stats["failed"] += 1
                print(f"  !! {note}. The download was not filed.")
                site.close_file_type_dialog(page, quiet=True)
                return
            doc.pdf_path, doc.pdf_filename = str(quarantine), quarantine.name
            self._record(doc, State.NEEDS_MANUAL_REVIEW,
                         notes="The PDF does not name the expected card")
            self._write_row(doc, "Card not named", "Needs Manual Review")
            self.write_failure('validate the saved pdf', 'the saved pdf did not validate')
            self.stats["manual_review"] += 1
            print("  !! The PDF does not name the expected card, so it may be another card's. "
                  "Moved to Manual Review.\n"
                  "     Delete it there to have the next run try again.")
            site.close_file_type_dialog(page, quiet=True)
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
        elif doc.category == doc_types.INSURANCE:
            self.stats["insurance_documents"] += 1
        elif doc.category == doc_types.STATEMENT:
            self.stats["statements"] += 1
        else:
            self.stats["other"] += 1
        print(f"  Saved: {out_path.name}")
        # The file type dialog is closed only once the statement is recorded
        # as saved, so a stop at its Cancel, a frame that came over it as it
        # was pressed say, never loses the statement or brings it twice.
        site.close_file_type_dialog(page, quiet=True)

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
        self._leave_out()
        print("PILOT MODE - limited supervised test run.\n")
        self.cmd_discover()
        docs = self._select(limit=self.config.get("pilot_count", 5))
        if not docs:
            print("\nNo documents in scope to pilot. Run --diagnose.")
            self._say_cards_left()
            return
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._pilot_report(docs)
        self._say_cards_left()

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
        problems.extend(f"Not read: {left}" for left in self._cards_left)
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
            print(f"This downloads ALL available American Express documents ({scope}).")
            print("Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        # A setting that cannot be read stops the run before the listing is
        # noted as started, so the last list is not taken for one that stopped.
        self._leave_out()
        self.cmd_discover()
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        self._say_cards_left()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        self._leave_out()
        # The switcher can be ahead of the list on show after a list that
        # stopped, and only a run that lists goes through a switch's waits, so
        # with statements filed by card this Resume takes nothing.
        if any(d.get("account") for d in self.discovery.data.values()) \
                and listing.last(self) == listing.STOPPED:
            print("\n!! The last run stopped before it read the whole list. With more than one card the")
            print("   list on show may not be the card on show, so nothing was taken.")
            raise listing.say_unread(self)
        # Resume reads no list of its own. With nothing listed, or after a
        # run that stopped before it had the whole list, it says so and stops
        # as a run that stopped, rather than call the run finished
        # (paperpull_core.listing).
        docs, waiting = listing.resume_batch(self, select=self._select)
        listing.resume(self, docs, lambda left: self.process(left, dry_run=self.args.dry_run), waiting=waiting)
        self._say_cards_left()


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
            provider='American Express', text=text, extra=extra)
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
            provider='American Express')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('American Express', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        stopped = None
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
            cards = site.list_cards(page, self._leave_out())
            info["cards"] = cards
            cur_card = site.current_card_label(page)
            info["current_card"] = cur_card
            info["row_counts"] = {}
            for name, sel in [("doc_row", site.FALLBACK["doc_row"]),
                              ("table rows", "table tbody tr"),
                              ("pdf links", "a[href*='.pdf']"),
                              ("download attrs", "a[download]")]:
                try:
                    info["row_counts"][name] = page.locator(sel).count()
                except Exception as e:
                    info["row_counts"][name] = f"ERR {e}"
            docs = site.collect_download_docs(page, account=cur_card)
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
        except pressing.Stop as stop:
            # A press it would not make, or one that brought nothing, ends
            # the look there, and the file still says what was seen and why
            # it stopped, in our own words and words from the list.
            info["stopped"] = {"step": stop.step, "reason": stop.reason, "facts": stop.facts}
            stopped = stop
        except Exception as e:
            info["error"] = str(e)
        out = self.paths.diagnostics / "diagnose-documents.json"
        tab.keep(info)
        write_shaped(out, info, words)
        if stopped is not None:
            # The stop's own words, as a run says them (pressing.say).
            pressing.say(stopped)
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
                          provider='American Express',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        left_out = getattr(self, "_cards_left_out", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "American Express Documents - run summary",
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
            f"Cards skipped without a number: {s.get('skipped_without_number', 0)}",
            f"Cards left out by setting: {_and(left_out) if left_out else '-'}",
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
        description="Local supervised American Express document downloader (read-only)")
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
            # The shared census runs main on a stand-in app without it.
            getattr(app, "_leave_out", list)()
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
        # A press it would not make, or one that brought nothing, stops the
        # run here, with the reason said and the failure file written.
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
