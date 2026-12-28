"""Ally statement & tax-document downloader (local, supervised).

Usage:
    python ally_docs.py --login       verify connection to your browser
    python ally_docs.py --discover    list available documents
    python ally_docs.py --pilot       download the 5 newest, then stop
    python ally_docs.py --all         download everything in scope
    python ally_docs.py --resume      continue an interrupted run
    python ally_docs.py --verify      re-validate every saved PDF
    python ally_docs.py --diagnose    dump page structure (no downloads)
    python ally_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"

READ-ONLY: this tool only reads the Documents area and downloads PDFs that
Ally already generated. It never transfers funds, trades, rebalances,
or changes any account setting. Everything stays on this machine; nothing is
sent to any external service.
"""
from __future__ import annotations

from paperpull_core import shared_folder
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
import ally_site as site
from paperpull_core.models import State
from paperpull_core.storage import refile
from paperpull_core.keys import account_component as _account_component
from paperpull_core.keys import migrate_account_keys as _migrate_account_keys
from paperpull_core.words import Fixed, shape_label, shape_tree, shape_url, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("ally_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}

# What naming a statement from its own PDF changes in its record after the
# list wrote it (App._name_from_contents).
NAMED_FROM_THE_PDF = ("summary", "account")


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Ally document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", occurrence=0, ambiguous=False,
                 kind="statement", **kw):
        self.title = title
        self.account = account
        # The account as Ally's list gave it. A statement named from its PDF
        # takes the PDF's addressee as its account, and one listed without
        # Ally's id is kept under this one all the same.
        self.listed_account = kw.get("listed_account", account)
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id  # Ally's stable per-document UUID
        # Ally labels several statements per date identically; `occurrence` is
        # this one's position among that date's indistinguishable set, and is
        # the only handle the downloader has for picking the right row.
        self.occurrence = occurrence
        self.ambiguous = ambiguous
        # "statement" or "tax" - they live in different tabs and are found
        # different ways (a statement by date+position, a form by its name).
        self.kind = kind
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
        """Stable identity. Ally's API gives each document a durable
        documentId (UUID) - use it. Fall back to category:date:title:account
        for anything discovered without one, the account the list gave it,
        which naming it from its PDF does not change."""
        if self.document_id:
            return f"id:{self.document_id}"
        # Keep the last four. Cutting to forty characters made two cards
        # of the same product collide, because the masked digits that say
        # which one it is sit at the end, and the second card's whole
        # history was then read as already downloaded and dropped.
        acct = _account_component(sanitize_component(self.listed_account or ""))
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
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "discovered": 0, "statements": 0, "tax_documents": 0,
            "insurance_documents": 0,
            "other": 0, "skipped_completed": 0, "skipped_out_of_scope": 0,
            "manual_review": 0, "failed": 0, "duplicate_filenames": 0,
            "validation_failures": 0, "dates": [], "new_files": [],
            # Listed by Ally, and its own page cannot open them (#152).
            "out_of_reach": 0,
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
            # Reuse the user's signed-in Ally tab (secure.ally.com keeps the
            # session there; a fresh tab may be unauthenticated).
            # Matched on parsed host, not substring: "provider.com" in the
            # URL also matches "provider.com.phish.example".
            # With no tab of the person's on the site, a tab of this run's own
            # is opened, never a tab of another site, and the first document
            # stops the run and says so (tabs.on_its_site).
            # Of several Ally tabs, one that does not look signed out, then
            # the most recently used. On PaperPull Server the first tab is the one the
            # browser brought back from an old session, showing the sign-in,
            # and the person signs in in a newer one (tabs.pick, #272).
            live = [p for p in ctx.pages if not p.is_closed()]
            ally = [p for p in live if site.is_safe_url(p.url or "")]
            self._work_page = tabs.pick(ctx, ally, site.looks_signed_out,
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
            print("\n!! Ally appears to have signed you out.")
            print("Please sign in again in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                self.write_failure("check the session", "the ally tab looked signed out")
                raise SystemExit(0)
            site.goto_documents(page)

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in; the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9235")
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
        print("Checking the connection to your signed-in Ally browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Ally shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything Ally asks there yourself. If it shows your account, open your")
            print("Documents/Statements page in it, then run --diagnose.")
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
        # (an archive that already holds the older years never re-fetches them).
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not doc.date or doc.date < floor):
            return False
        if a.end_date and (not doc.date or doc.date > a.end_date):
            return False
        return True

    def _record_ally_doc(self, d: dict) -> int:
        """Record one collected statement. Returns 1 if new.

        Accepts both shapes: the API's {documentId, date, title, account,
        label} and the DOM fallback's {account, date, title}.
        """
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip() or "Statement"
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        if category == doc_types.OTHER and re.search(r"statement", title, re.I):
            category = doc_types.STATEMENT
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        self.stats.setdefault("registrations", {})
        date = (d.get("date") or "").strip()
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        # `account` is the full ownership name (Ally's trustName) - it is how a
        # row is re-found at download time. `label` is the short form that goes
        # in the filename, so no personal name is written to disk.
        account = re.sub(r"\s+", " ", (d.get("account") or "")).strip()
        label = (d.get("label") or "").strip()
        if not label:
            label = site.account_label(account, bool(d.get("ira")),
                                       self.config.get("account_labels"))
        doc_id = d.get("documentId", "")
        if d.get("corrected"):
            # keep it next to the original in a sorted listing, but distinct
            summary = f"{summary} (Corrected)"
        if label:
            full_summary = f"{summary} - {label}"
        elif d.get("ambiguous"):
            # Ally posts several statements on this date and describes them
            # identically - no registration, same title, same row label. We
            # cannot say which account each belongs to, so the filename says
            # only which one it is, traceably: the last 4 of Ally's documentId.
            # Inventing "Individual"/"Joint" here is exactly the mistake that
            # mislabeled the trust statements.
            full_summary = f"{summary} - {doc_id[-4:]}" if doc_id else summary
        else:
            full_summary = summary
        if account:
            reg = self.stats["registrations"].setdefault(
                account, {"count": 0, "label": label, "ira": bool(d.get("ira"))})
            reg["count"] += 1
        else:
            self.stats.setdefault("unlabeled", 0)
            self.stats["unlabeled"] += 1
        doc = Document(title=title, category=category, summary=full_summary,
                       date=date, confidence=confidence, account=account,
                       date_text=date, document_id=doc_id,
                       occurrence=int(d.get("occurrence", 0) or 0),
                       ambiguous=bool(d.get("ambiguous")),
                       kind=d.get("kind", "statement"))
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
        if not site.ensure_statements(page):
            self.check_session(page)
            if not site.ensure_statements(page):
                self.write_failure("open the statements list", "the statements page would not open")
                print("Could not open your Ally statements. Sign in and open")
                print("Statements & Documents in the browser, then try again.")
                # Nothing was listed, so this run stops here rather than finish
                # clean, as a Resume after it does (paperpull_core.listing).
                raise SystemExit(0)
        self.check_session(page)

        # Ally drives the statements page from its own JSON API, which returns
        # a durable documentId per statement - a far better identity than a
        # scraped row, and it survives a redesign of the table. Reading the
        # rows instead, when that API answered nothing, took Ally's statements
        # of one date that read alike as one and kept no documentId, and it
        # could not tell a list it never heard from an empty one, so a list
        # that never arrives now stops the run.
        labels = self.config.get("account_labels") or {}
        raw = site.ally_collect_via_api(page, labels)
        if raw is None and (site.looks_signed_out(page)
                            or site.detect_security_challenge(page)):
            # The collector can load the page again, and the session can end
            # or a check come up in between, so this asks for what the page
            # needs, and once it is given, reads the list again.
            self.check_session(page)
            raw = site.ally_collect_via_api(page, labels)
        if raw is None:
            if site.looks_signed_out(page) or site.detect_security_challenge(page):
                print("Ally asked for a sign-in or a check again while its list of")
                print("statements loaded, so nothing was listed. Sign in in the")
                print("browser window, then try again.")
            else:
                print("Your Ally statements page opened, and its list of statements")
                print("did not arrive whole, so nothing was listed. Try again in a")
                print("few minutes.")
            # A list that was never read stops the run rather than pass for
            # an empty one (paperpull_core.listing).
            raise SystemExit(0)
        log.info("Ally: %d statements read from the API", len(raw))
        n_new = 0
        for d in raw:
            n_new += self._record_ally_doc(d)
        # Tax forms live in their own tab on the same page, behind the same
        # API with a different docType. Discovery opens that tab and captures
        # whatever it calls, rather than assuming the parameter's value.
        unread = []
        if doc_types.wanted(doc_types.TAX, self.config):
            try:
                tax = site.ally_collect_tax_via_api(page, unread=unread)
            except Exception as e:
                log.info("tax discovery failed (%s)", type(e).__name__)
                unread.append("the tax forms list could not be read")
                tax = []
            if tax:
                log.info("Ally: %d tax form(s) read from the API", len(tax))
                for d in tax:
                    n_new += self._record_ally_doc(d)
            elif not unread:
                print("  No tax forms found (Ally posts them seasonally).")

        self.discovery.save()
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        self.stats["discovered"] = len(self.discovery.data)
        if unread:
            print("\n!! The Ally tax forms list could not be read whole.")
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
            # Ally's metadata names only some statements, so show what it did
            # and did not tell us. The final filename comes from each PDF's own
            # account table once downloaded - these labels are the fallback for
            # when that cannot be read.
            regs = self.stats.get("registrations") or {}
            un = self.stats.get("unlabeled", 0)
            if regs or un:
                print("\n  Statements are named from each PDF's own account list.")
                print("  What Ally's metadata says about them:")
                for name, info in sorted(regs.items(), key=lambda kv: -kv[1]["count"]):
                    ira = "  [Ally flags this one as an IRA]" if info["ira"] else ""
                    print(f"    {info['count']:4}  registered to \"{name}\"{ira}")
                if un:
                    print(f"    {un:4}  no registration given - which account these "
                          f"cover is only knowable from the PDF")
                mapped = (self.config.get("account_labels") or {})
                unmapped = [n for n in regs if n not in mapped]
                if unmapped:
                    print("\n  If a PDF's layout ever fails to parse, the fallback name")
                    print("  uses the registration above. To shorten it, map it in")
                    print("  config.json (nothing is guessed for you):")
                    print('      "account_labels": {')
                    print(",\n".join(f'          "{n}": "<your label>"' for n in unmapped))
                    print("      }")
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

    def _found_out_of_reach(self, doc: Document) -> bool:
        """Whether an earlier run found that Ally lists this document and its
        own page cannot open it (_left_out_of_reach). It is not asked for
        again, and --redownload, which asks for everything in scope again,
        asks for it too. Nothing else here records No Receipt Available."""
        if getattr(self.args, "redownload", False):
            return False
        rec = self.progress.get(doc.key) or {}
        return rec.get("state") == State.NO_RECEIPT_AVAILABLE.value

    # -- processing --------------------------------------------------------

    def _on_its_site(self):
        """The tab the next document is taken in, on Ally's own site and never
        a tab of another site. Ally keeps its session in the tab it was
        signed in with, so with no tab of the person's on the site the run
        stops here and says so (tabs.on_its_site)."""
        return tabs.on_its_site(self, site.is_safe_url, "Ally")

    def process(self, docs: List[Document], dry_run: bool = False):
        for i, doc in enumerate(docs, 1):
            print(f"\n[{i}/{len(docs)}] {doc.date or '(no date)'}  "
                  f"{doc.category}  {doc.summary}")
            if self._found_out_of_reach(doc):
                print("  An earlier run found that Ally's page cannot open this one - skipping.")
                self.stats["out_of_reach"] += 1
                continue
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
                log.error("Document download failed (%s)", type(e).__name__)
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
            self._delay()


    def _name_from_contents(self, doc: Document, out_path: Path) -> Path:
        """Rename a downloaded statement after what the PDF itself says.

        Ally describes several statements per date identically, so its
        metadata cannot say which accounts a given PDF covers - the PDF can.
        The accounts (and, where two copies of one statement differ only by
        who they were addressed to, the addressee) come from the document's
        own first page.

        The extraction is structural and offline. If it does not recognize
        the layout the file KEEPS the name discovery gave it, and nothing is
        guessed. Renaming is cosmetic either way, since identity is
        documentId. What the PDF said is written to the run state alone, and
        Rename reads the summary and account from there (NAMED_FROM_THE_PDF),
        so it never offers the file the list's name back. Rename does not
        read a PDF again, so a statement already saved keeps the name its
        PDF gave it when it was saved.
        """
        if doc.kind == "tax":
            # A tax form has no account-summary table; its own name ("1099-INT")
            # already says what it is, so discovery's name stands.
            return out_path
        try:
            facts = site.read_statement_facts(out_path)
        except Exception as e:                       # never lose a good PDF to this
            log.info("statement facts could not be read (%s)", type(e).__name__)
            return out_path
        if not facts.ok:
            log.info("unrecognized statement layout")
            doc.notes = (doc.notes + "; " if doc.notes else "") + \
                "could not read the account table; name is from Ally's metadata"
            return out_path

        # Keep the document type ("Account Statement") in front - the accounts
        # say WHICH statement, not what kind of document it is.
        _cat, kind, _conf = doc_types.classify_document(doc.title, self.rules)
        summary = f"{kind} - {facts.account_summary(70)}"
        if self.config.get("addressee_in_filename", True) and facts.addressee:
            summary = f"{summary} ({site.normalize_name(facts.addressee)[:40]})"
        elif doc.ambiguous and doc.document_id:
            # Without the addressee, two copies of one statement would collide.
            summary = f"{summary} - {doc.document_id[-4:]}"

        doc.account = facts.addressee or doc.account
        doc.summary = summary
        filename = build_pdf_filename(doc.date, summary, "", record=doc)
        # Told apart as download_one tells a statement apart, by the last of
        # its id, and Rename the same way. With nothing to tell it apart a
        # second copy of one statement to one person was saved " (2)", and
        # a file download_one had already told apart by its id was moved on
        # to " (2)" by its own name. Filed from the folder its kind routes
        # to, as download_one filed it, so a naming pattern's folders, an
        # account's among them, follow what the PDF says (#101).
        try:
            target = refile(out_path, self.paths.folder_for(doc.category), filename,
                            self.config["max_path_length"],
                            distinguisher=(doc.document_id or "")[-6:])
        except OSError as e:
            log.info("could not rename the statement (%s)", type(e).__name__)
            return out_path
        if target != out_path:
            log.info("named from the statement's contents")
        return target

    def download_one(self, page, doc: Document, filename: str):
        """Download one document PDF straight to its final path.

        Dated documents (statements) expose a direct document URL, which is
        the most reliable route. Tax-table rows have only a Download button,
        so that row is re-found by its account + form text (row indexes shift
        whenever a filter or page changes).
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

        # Reach the statements page (reuse the signed-in tab), then expand this
        # document's account group and click its "View" button; the PDF opens as
        # a blob in a new tab, whose bytes we fetch and save.
        if not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)
        try:
            saved = site.ally_download(page, page.context, doc.account, doc.date,
                                       out_path, doc.occurrence, doc.document_id,
                                       doc.kind, doc.title)
        except site.OutOfReach as beyond:
            self._left_out_of_reach(doc, beyond)
            return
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
            # Nothing was saved, so nothing is in Manual Review. It is a
            # failure, and the next run tries it again (#152).
            self._record(doc, State.FAILED,
                         notes="Could not capture the document PDF (see the log)")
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

        out_path = self._name_from_contents(doc, out_path)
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
        elif doc.category == doc_types.INSURANCE:
            self.stats["insurance_documents"] += 1
        elif doc.category == doc_types.STATEMENT:
            self.stats["statements"] += 1
        else:
            self.stats["other"] += 1
        print(f"  Saved: {out_path.name}")

    def _left_out_of_reach(self, doc: Document, beyond) -> None:
        """A document Ally lists whose year its own page's year picker does
        not go back to, so nothing on the page opens it (#152). Ally's tax
        picker starts at 2020 while its API lists a 2019 form. Nothing was
        pressed or saved, so it is not counted for Manual Review, which
        would hold nothing, and no failure file is written, since there is
        nothing to repair. It is recorded as a document with nothing to
        fetch, which no later run asks for again."""
        self._record(doc, State.NO_RECEIPT_AVAILABLE,
                     notes="Not reachable on Ally's page, whose year picker "
                           "starts at %s" % beyond.first)
        self._write_row(doc, "Not reachable on Ally's page", State.NO_RECEIPT_AVAILABLE.value)
        self.stats["out_of_reach"] += 1
        print(f"  Ally lists this {beyond.year} document, and its year picker starts at {beyond.first},")
        print("  so its page cannot open it. Nothing was saved, and later runs leave it")
        print("  (a run with --redownload asks for it again).")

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
            print(f"This downloads ALL available Ally documents ({scope}).")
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
        # A statement is named from what its PDF says once it is saved
        # (_name_from_contents), and only the run state has that. The
        # listing's record still holds what the list said, and Rename
        # offered every such file the list's name back.
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)),
                         as_saved=NAMED_FROM_THE_PDF)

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
            provider='Ally', text=text, extra=extra)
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
            provider='Ally')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('Ally', site)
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
            # Only inspect controls on a signed-in application page. A wrong
            # URL guess lands on a public or sign-in page, and interrogating
            # whatever is there is how the Discover app ended up reading a
            # marketing site's login dropdown.
            if info["signed_out"] or not found:
                info["controls_skipped"] = (
                    Fixed("not a signed-in documents page, so no control was read"))
                loc_roles = ()
            else:
                loc_roles = ("button", "link")
            for role in loc_roles:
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
            # Account / period pickers, so we know whether the history is split
            # behind dropdowns (and can walk them during discovery).
            try:
                info["selects"] = site.describe_selects(page)
                _asel, accounts = site.account_select(page)
                _ysel, years = site.year_select(page)
                # account labels carry live balances; keep the shape, not the money
                info["account_options"] = [re.sub(r"\$[\d,.]+", "$...", a)
                                           for a in accounts]
                info["year_options"] = years
            except Exception as e:
                info["selectors_error"] = str(e)
            tab.screenshot(self.paths.diagnostics / "diagnose-documents.png")
            # Does the SPA fetch its document list as JSON? Reading that API is
            # far more reliable than scraping - see the USAA app. Listen only.
            try:
                info["api_candidates"] = site.probe_api(page)
            except Exception as e:
                info["api_candidates"] = f"ERR {e}"
            # What fields do the statement records actually carry? Needed to
            # tell same-dated statements apart before anything is downloaded.
            try:
                info["statements_api"] = site.probe_statements_api(page)
            except Exception as e:
                info["statements_api"] = f"ERR {e}"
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
        refused = [s for s in info.get("selects", [])
                   if s.get("refused")]
        if refused:
            print(f"Dropdowns refused by the control guard: {len(refused)}")
            for s in refused[:4]:
                print(f"  refused: {shape_label(s['identity'][:70], words)}")
        if info.get("account_options"):
            print(f"Account picker:  {len(info['account_options'])} options")
        if info.get("year_options"):
            print(f"Year picker:     {', '.join(shape_label(o, words) for o in info['year_options'])}")
        api = info.get("api_candidates")
        if isinstance(api, list) and api:
            print(f"JSON endpoints seen ({len(api)}):")
            for a in api[:6]:
                print(f"  {shape_tree(a['status'], words)}  {shape_url(a['url'], words)}")
        sapi = info.get("statements_api")
        if isinstance(sapi, dict):
            print(f"\nStatement records captured: {shape_tree(sapi.get('total_records'), words)}")
            print("Fields present on those records:")
            for k, v in (sapi.get("fields") or {}).items():
                print(f"  {shape_label(k, words):16} present={shape_tree(v['present'], words)!s:>4} "
                      f"empty={shape_tree(v['empty'], words)!s:>4}  e.g. "
                      f"{shape_label(', '.join(str(x) for x in v['distinct_sample'][:3])[:60], words)}")
            print(f"Dates carrying more than one statement: "
                  f"{shape_tree(sapi.get('dates_with_more_than_one_statement'), words)}")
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
                          provider='Ally',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Ally Documents - run summary",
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
            f"Not reachable on Ally's page: {s.get('out_of_reach', 0)}",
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
        description="Local supervised Ally document downloader (read-only)")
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
