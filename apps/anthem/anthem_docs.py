"""Anthem statement & tax-document downloader (local, supervised).

Usage:
    python anthem_docs.py --login       verify connection to your browser
    python anthem_docs.py --discover    list available documents
    python anthem_docs.py --pilot       download the 5 newest, then stop
    python anthem_docs.py --all         download everything in scope
    python anthem_docs.py --resume      continue an interrupted run
    python anthem_docs.py --verify      re-validate every saved PDF
    python anthem_docs.py --diagnose    dump page structure (no downloads)
    python anthem_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"

READ-ONLY: this tool only reads the Documents area and downloads PDFs that
Anthem already generated. It never transfers funds, trades, rebalances,
or changes any account setting. Everything stays on this machine; nothing is
sent to any external service.
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import failure
from paperpull_core import listing
from paperpull_core import refused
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
import anthem_site as site
from paperpull_core.models import State
from paperpull_core.keys import account_component as _account_component
from paperpull_core.keys import migrate_account_keys as _migrate_account_keys
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("anthem_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Anthem document."""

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
        # Anthem's stable identity: "claimType|claimId|docKind" (never the
        # opaque, session-transient eobId, which is resolved fresh at download).
        self.document_id = document_id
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
        """Stable identity. Anthem identifies an EOB by "claimType|claimId|
        docKind" - use it. Fall back to category:date:title:account for
        anything discovered without one."""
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


def migrate_legacy_keys(records: dict) -> int:
    """Move records written while the account was cut to forty characters.

    Only a record whose key is exactly the new one with the last four taken
    off is moved, so nothing is guessed. An archive whose account names were
    short enough to fit has no such records and nothing happens.
    """
    return _migrate_account_keys(records, lambda r: Document.from_dict(r).key)


def told_apart_by(record: dict) -> str:
    """What a document's file adds to its name when another file already
    has that name, the same on every run, read from the id its record
    keeps. The last six characters of the id, as other apps add, said
    nothing a person could read here, " rmal1" for a second ID card and
    " A1095" for a 1095-B listed under its other type code. So an EOB adds
    its kind and Anthem's own sequence number, as in " EOB 1", a member
    document its type code, as in " type 1095", since the bare code is
    already in its label, an ID card its place among the member's cards
    of that kind, as in " No. 2", and a letter the end of its message's
    own id. Any other id is told apart the usual way
    (renaming.told_apart_by). The download and Rename both ask this, so a
    rename tells a file apart the way its download did."""
    doc_id = str((record or {}).get("document_id") or "").strip()
    eob = site.parse_doc_id(doc_id)
    if eob is not None:
        _claim_type, _claim_id, kind, seq = eob
        return "%s %d" % (kind, seq)
    parts = doc_id.split("|")
    if parts[0] == "MemberDoc" and len(parts) == 3 and parts[2]:
        return "type " + parts[2]
    if parts[0] == "IdCard" and len(parts) == 4 and parts[3].isdecimal():
        return "No. %d" % (int(parts[3]) + 1)
    if parts[0] == "Letter" and len(parts) == 2 and parts[1]:
        return parts[1][-6:]
    return renaming.told_apart_by(record)


TOKEN_ID_NOTE = ("Kept by an older version under a token Anthem makes new on every listing, "
                 "which could never be downloaded. The EOB is listed by its claim number now")


def retire_token_records(progress, discovery) -> int:
    """Set down the EOB records an older version kept by a token, and answer
    how many.

    Until #210 the claim number was read from the claim's identifier value.
    Once Anthem put an opaque token there ("e_" and hex, made new on every
    listing), every EOB was recorded as Medical|e_...|EOB|n, an id the guard
    (anthem_site.parse_doc_id) refuses. Each run then took every such record
    from discovery.json, failed on it and wrote a failure file, for good, and
    each listing added more, since the token is new each time. The same EOB
    is listed now by the claim number shown beside its token, under an id of
    its own. Only a record whose id names a claim type this app knows and
    that the guard refuses is set down, in whichever store holds it, and
    only while each store leaves it Discovered, Failed or with no state at
    all. A record either store says was downloaded, or holds a file for, is
    never touched. No Longer Listed is not a failure and the panel has
    nothing left to take for it, as Chase's retire_menu_rows does for its
    menu rows.
    """
    retired = 0
    may_go = (State.DISCOVERED.value, State.FAILED.value, None, "")
    for key in list(dict.fromkeys(list(discovery.data) + list(progress.data))):
        recs = [r for r in (discovery.get(key), progress.get(key)) if r is not None]
        if not all(isinstance(r, dict) for r in recs):
            continue
        # Each store that names an id names the same one.
        ids = [r.get("document_id") for r in recs if r.get("document_id")]
        if not ids or not all(isinstance(i, str) and i == ids[0] for i in ids):
            continue
        doc_id = ids[0]
        if (doc_id.split("|")[0] not in site.CLAIM_TYPES
                or site.parse_doc_id(doc_id) is not None):
            continue
        if any(r.get("downloaded_ok") or r.get("pdf_path") or r.get("state") not in may_go
               for r in recs):
            continue
        prog = progress.get(key)
        if prog is not None:
            notes = "; ".join(x for x in (prog.get("notes"), TOKEN_ID_NOTE)
                              if x and isinstance(x, str))
            progress.update(key, {"state": State.NO_LONGER_LISTED.value, "notes": notes}, save=False)
        if discovery.get(key) is not None:
            discovery.update(key, {"state": State.NO_LONGER_LISTED.value}, save=False)
        retired += 1
    return retired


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
        if retire_token_records(self.progress, self.discovery):
            self.progress.save(backup=True)
            self.discovery.save(backup=True)
        self.index_csv = CsvFile(self.paths.document_index_csv,
                                 DOCUMENT_INDEX_COLUMNS, self.paths.backups, once=True)
        self.rules = doc_types.load_rules()

        self._pw = None
        self._browser = None
        self._context = None
        self._work_page = None
        self._cdp_mode = False
        # Set when the EOB list would not open, so a Run All that goes on to
        # the other lists still stops at its end (_stop_if_eobs_unread).
        self._eobs_unread = False
        # The page as it was where the EOB list would not open, read there by
        # a Run All that goes on to the other lists, for the EOB stop's
        # failure file. In memory only, and let go once that file is written.
        self._eob_page_facts = None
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
            # Reuse the user's signed-in Anthem tab; a fresh one is unauthenticated.
            # Prefer a member-portal (data-host) tab, but accept any Anthem-owned
            # tab (e.g. a www.anthem.com landing tab) - the site layer steers it to
            # the member EOB center to capture the session. Matched by parsed host,
            # not by substring, so a lookalike cannot be picked. With no Anthem
            # tab of the person's open, a tab of this run's own is opened, never
            # a tab of another site, and the first document stops the run and
            # says so (tabs.on_its_site).
            live = [p for p in ctx.pages if not p.is_closed()]
            member = [p for p in live if site.is_safe_url(p.url or "")]
            owned = [p for p in live if site.is_anthem_owned(p.url or "")]
            # Of several, one that does not look signed out, then the
            # most recently used (tabs.pick, #272).
            self._work_page = tabs.pick(ctx, member or owned, site.looks_signed_out,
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
            print("\n!! Anthem appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9242")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        # prefer_real=True, since anthem.com does not work in the bundled
        # Playwright Chromium. The person's own Chrome or Edge, with a
        # persistent profile where the MFA remember-device cookie lives, does,
        # and the app only ever attaches to it passively.
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in Anthem browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Anthem shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything Anthem asks there yourself. If it shows your account, open")
            print("your Documents/Statements page in it, then run --diagnose.")
        self.close()

    def _in_scope(self, doc: Document) -> bool:
        a = self.args
        if not doc_types.wanted(doc.category, self.config):
            return False
        if a.type and doc.category.lower() != a.type.lower():
            return False
        return self._in_dates(doc.date)

    def _in_dates(self, day: str) -> bool:
        """Whether a document of this date falls in the run's year and dates.
        The EOBs and the member documents, ID cards and letters are held to
        this one rule."""
        a = self.args
        if a.year and not (day or "").startswith(str(a.year)):
            return False
        # Hard floor: never process documents before the configured start date
        # (You already has Anthem documents from 2023 and earlier).
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not day or day < floor):
            return False
        if a.end_date and (not day or day > a.end_date):
            return False
        return True


    def _record_statement_doc(self, d: dict) -> int:
        """Record one collected row {account,date,title}. Returns 1 if new."""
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
        date = (d.get("date") or "").strip()
        floor = self.args.start_date or self.config.get("default_start_date")
        if floor and (not date or date < floor):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        account = re.sub(r"\s+", " ", (d.get("account") or "")).strip()
        # NOT title-cased: the account carries the exact claim number (e.g.
        # 1234500BC0089), whose interior letters .title() would corrupt to
        # 1234500Bc0089. Anthem returns patient names already properly cased, so
        # the filename keeps both the readable patient and the verbatim claim.
        acct_short = re.sub(r"\b(COMBINED|ACCOUNTS?)\b", "", account, flags=re.I)
        acct_short = re.sub(r"\s+", " ", acct_short).strip()
        full_summary = f"{summary} - {acct_short}" if acct_short else summary
        doc = Document(title=title, category=category, summary=full_summary,
                       date=date, confidence=confidence, account=account,
                       date_text=date, document_id=d.get("doc_id", ""),
                       href=d.get("href", ""))
        if self.discovery.get(doc.key) is None:
            rec = doc.to_dict()
            rec["state"] = State.DISCOVERED.value
            self.discovery.update(doc.key, rec, save=False)
            return 1
        return 0


    def cmd_discover(self, quiet: bool = False, finish: bool = True) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        if not site.ensure_statements(page):
            self.check_session(page)
            if not site.ensure_statements(page):
                print("Could not open your Anthem statements. Sign in and open")
                print("Statements & Documents in the browser, then try again.")
                # No EOB was listed, so the run must not read as finished.
                # Discover and Pilot stop here. Run All reads the member
                # documents, ID cards and letters after the EOBs, each from a
                # list of its own, so it asks for no stop here (finish=False)
                # and stops at its end instead.
                self._eobs_unread = True
                if not finish:
                    # Run All reads its other lists before it stops, and the
                    # tab then shows the last of them. The page is read here,
                    # where the EOB list would not open, the same two reads a
                    # failure file makes, and the journal notes the moment, so
                    # the stop's file describes this page. Discover, Pilot and
                    # the dry runs stop below and read the page once, as they
                    # always did.
                    self._read_where_the_eobs_would_not_open(page)
                if finish:
                    self._stop_if_eobs_unread()
                return 0
        self.check_session(page)

        # Statements are grouped by account into expandable accordions; each
        # group's rows carry a date + a "View" button (no documents API).
        raw = site.collect_documents(page)
        log.info("Anthem: collected %d document rows across accounts", len(raw))
        n_new = 0
        for d in raw:
            n_new += self._record_statement_doc(d)
        self.discovery.save()
        # What the list held that this run would take and could not keep
        # leaves the list not whole (_say_what_the_list_left).
        left = self._say_what_the_list_left(raw)
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        if not left:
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

    def _would_take(self, claim_type: str, day: Optional[str]) -> bool:
        """Whether this run would take an EOB of this claim type and day, as
        _record_statement_doc records one and _select offers it. A day of
        None is held to nothing, for a whole claim type or a day that could
        not be read, since nothing says it is outside the run's dates."""
        title = f"{claim_type} Explanation of Benefits"
        if doc_types.should_skip(title, self.rules):
            return False
        category = doc_types.classify_document(title, self.rules)[0]
        if not doc_types.wanted(category, self.config):
            return False
        # A --type run is not a scoped one (paperpull_core.listing), so the
        # list it reads is noted whole for every run after it, and what it
        # could not read is counted whatever --type it asked for.
        return day is None or self._in_dates(day)

    def _say_what_the_list_left(self, raw) -> bool:
        """Say what the EOB list held that this run would take and could not
        keep, count it for the run's summary, and answer whether there was
        any, which leaves the list not whole. Each is named by its claim type
        and day alone. What lies outside the run's dates or kinds is passed
        over, since the run would not take it anyway.

        Statements of one claim type and one date give one identity and
        nothing tells which is which, so none of them is fetched, and the
        run's summary counts them for the panel (run_reporting, "alike"). A
        row whose claim number could not be read, and a claim type whose
        list did not come, are EOBs this run cannot keep, so each counts as
        failed and the run does not end clean."""
        def iso(day):
            return "%s-%s-%s" % (day[:4], day[4:6], day[6:])

        alike = {doc_id: n for doc_id, n in (getattr(raw, "alike", None) or {}).items()
                 if self._would_take(doc_id.split("|")[0], iso(doc_id.split("|")[1]))}
        unread = [(claim_type, day) for claim_type, day in (getattr(raw, "unread", None) or [])
                  if self._would_take(claim_type, day or None)]
        unlisted = [claim_type for claim_type in (getattr(raw, "unlisted", None) or [])
                    if self._would_take(claim_type, None)]
        if alike:
            self.stats["alike"] = sum(alike.values())
        for doc_id, n in sorted(alike.items()):
            claim_type, day = doc_id.split("|")[:2]
            print(f"  !! Anthem lists {n} {claim_type} statements dated {iso(day)}, which "
                  "nothing here tells apart, so this run fetches none of them.")
            if (self.progress.get(Document(document_id=doc_id).key) or {}).get("downloaded_ok"):
                print("     The statement of that date an earlier run saved is kept as it is.")
        if unread:
            self.stats["failed"] += len(unread)
            for claim_type in sorted({t for t, _day in unread}):
                count = sum(1 for t, _day in unread if t == claim_type)
                print(f"  !! {count} {claim_type} EOB row{'s' if count != 1 else ''} could not "
                      "be read, since no claim number was found. The log names the fields it had.")
        if unlisted:
            self.stats["failed"] += len(unlisted)
            for claim_type in unlisted:
                print(f"  !! Anthem's {claim_type} EOB list did not come, so its EOBs were not "
                      "listed this run.")
        if unread:
            self.write_failure("read the eob list", "a row had no claim number")
        elif unlisted:
            self.write_failure("read the eob list", "a claim type list was not read")
        if alike or unread or unlisted:
            print("  So the list is not taken as whole. Everything else on it is kept.")
        return bool(alike or unread or unlisted)

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        # A record set down by retire_token_records is never offered again,
        # by a Download again either.
        docs = [d for d in docs if d.state != State.NO_LONGER_LISTED.value and self._in_scope(d)]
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
        """The tab the next document is taken in, on Anthem's own site and
        never a tab of another site. Anthem keeps its session in the tab it
        was signed in with, so with no tab of the person's on the site the
        run stops here and says so (tabs.on_its_site)."""
        return tabs.on_its_site(self, site.is_anthem_owned, "Anthem")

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
            except site.ListStopped:
                # The EOB list, read again after this EOB was refused, did
                # not come or held nothing. Every EOB after it reads the
                # same list, so the run stops here with nothing recorded
                # against this one.
                self.list_changed()
            except Exception as e:
                log.error("Document download failed: %s", type(e).__name__)
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
            self._delay()

    def list_changed(self) -> None:
        """Stop the run because the EOB list, read again after one EOB was
        refused, did not come or held nothing, which says neither that the
        session ended nor that it still holds. Nothing is recorded against
        the EOB, and the run leaves as one whose list did not end whole,
        which only a run that lists carries on from, so the panel offers
        that run rather than Continue, which would stop at the same EOB
        again (listing.read_again_stopped, #124)."""
        log.info("the EOB list could not be read again after an EOB was refused")
        self.write_failure("read the eob list again", "the eob list did not answer")
        listing.read_again_stopped(self, (
            "Anthem's EOB list could not be read again after an EOB was refused, "
            "so this run stops here."))

    def download_one(self, page, doc: Document, filename: str):
        """Download one document PDF straight to its final path.

        Dated documents (statements) expose a direct document URL, which is
        the most reliable route. Tax-table rows have only a Download button,
        so that row is re-found by its account + form text (row indexes shift
        whenever a filter or page changes).
        """
        self.check_session(page)
        folder = self.paths.folder_for(doc.category)
        # What tells this one apart, used only if the name is taken
        # (told_apart_by). Two documents on one day used to differ by
        # " (2)", which says nothing about which is which and moves between
        # them when a file is deleted (#49, and the same complaint on #43).
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=told_apart_by(doc.to_dict()))
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        # Anthem serves each document at its own URL, captured at discovery. The
        # session must be live, so warm it, then GET the href (host-checked in
        # download_statement). Nothing is clicked.
        if not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)
        try:
            saved = site.download_document(page, doc.document_id, out_path)
        except site.SessionExpired:
            # The EOB list, read for this EOB or read again after the EOB was
            # refused, answered as a signed-out session. A list read again
            # that did not come raises ListStopped instead, which the loop
            # stops on with the list unread. Stop the whole run.
            # Continuing would file every remaining document as "manual
            # review" and finish looking successful while having saved
            # nothing.
            print("\n  !! Anthem answered as a signed-out session instead of a document.")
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
            # No URL exists for a Anthem document: it is fetched by a
            # (type, id) pair. The id is account-specific, so the CSV
            # records only which KIND of document this was.
            "Source URL": site.DOCUMENT_TYPES.get(
                (site.parse_doc_id(doc.document_id) or (0, 0))[0], ""),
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
            print(f"This downloads ALL available Anthem documents ({scope}).")
            print("Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
        self.stats["mode"] = mode_name
        # An EOB list that would not open stops a run that reads the other
        # lists at its end, after those, and any other run at once.
        others = mode_name == "all" and not self.args.dry_run
        self.cmd_discover(finish=not others)
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)
        # "Fetch everything" also pulls the other document surfaces - member
        # documents across all coverage years, the ID cards, the Letters and
        # the claims summaries - each its own read-only member API.
        if others:
            self.cmd_documents()
            self.cmd_id_cards()
            self.cmd_letters()
            self.cmd_claims_summaries()
        self._stop_if_eobs_unread()

    def _read_where_the_eobs_would_not_open(self, page) -> None:
        try:
            self.journal.checkpoint("where the eob list would not open", page)
        except Exception:
            pass
        try:
            self._eob_page_facts = failure.page_facts(page, getattr(site, "FALLBACK", None))
        except Exception:
            self._eob_page_facts = None

    def _stop_if_eobs_unread(self) -> None:
        """A run whose EOB list would not open did not finish, and must not
        read as one that did. It leaves the way a run leaves on a sign-out,
        which the panel reports as stopped."""
        if self._eobs_unread:
            # Written here, where the run stops, rather than where the EOB
            # list would not open, since Run All reads its other lists in
            # between and a run writes one failure file, the first (#228).
            # A Run All read the page where the list would not open, and
            # that page goes in the file, said so by one fact. It is used
            # once, whether this writes the file or a later failure had.
            facts, self._eob_page_facts = self._eob_page_facts, None
            said = None if facts is None else {"page_read_where_eob_list_would_not_open": True}
            self.write_failure("open the eob list", "the eob list would not open",
                               extra=said, page_facts=facts)
            print("\nYour EOBs were not listed, so this run stops here rather than finish.")
            raise SystemExit(0)

    def _session_expired(self) -> None:
        print("  !! Anthem session expired. Sign in again, then run Resume.")
        self.stats["session_expired"] = 1

    def _listing_incomplete(self, err: object) -> None:
        """A listing failed with a server/rate-limit error (not auth). Report it
        and count it as failed so the run exits nonzero instead of looking clean
        while a document is silently missing from the archive."""
        print(f"  !! {err}. The archive may be incomplete - try again shortly, "
              f"then run Resume.")
        self.stats["failed"] += 1

    def _save_collected(self, kind: str, rows: List[dict], fetch_fn, beside=None,
                        list_fn=None) -> None:
        """Shared save loop for the API-fetched surfaces (member documents, ID
        cards, letters). Each row is filing metadata; `fetch_fn(page, row)`
        returns the PDF bytes on demand. Dedupe by the row's delete-safe key,
        validate the PDF, file it in its folder and index it. A document already
        downloaded once is never re-fetched (the sticky downloaded_ok marker),
        so this hooks straight into fetch-only-new.

        `list_fn(page)` is the surface's own list, for a surface whose
        documents Anthem can refuse (member documents, ID cards). A document
        refused as a signed-out session has that list read again
        (paperpull_core.refused). A list refused too ends the surface as
        signed out, as before. A list that did not come or holds nothing
        ends the surface as its own list does when it will not open, with
        nothing recorded against the document. A list that still reads
        leaves the refusal that document's own, so it fails alone, and the
        surface goes on. It is not asked for a second time. Letters and
        claims summaries are made here from what their lists carry, never
        refused, and pass none.

        `beside(row)` gives the files kept beside a document's PDF, as
        (ending, bytes), the CSV of a claims summary. Each is written with the
        PDF and named as it is, and the record lists them with it, as
        Wealthfront lists a tax form's workbook, so a Rename or a Move takes
        them along. Like the PDF, one is written only when its document is
        saved, never again once deleted."""
        from datetime import date
        if not rows:
            print(f"  No {kind} to download.")
            return
        for r in rows:
            label, key = r["label"], r["key"]
            # The run's year and dates, as the EOBs are held to them. Without
            # this a Download again of one year, which skips the check below,
            # took every year's documents again beside the copies saved.
            if not self._in_dates(r.get("date") or ""):
                self.stats["skipped_out_of_scope"] += 1
                continue
            if not getattr(self.args, "redownload", False):
                rec = self.progress.get(key)
                if rec and (rec.get("downloaded_ok")
                            or rec.get("state") == State.COMPLETED.value):
                    print(f"  Already downloaded - skipping: {label}")
                    self.stats["skipped_completed"] += 1
                    continue
            fdate = r.get("date") or date.today().isoformat()
            # What the file is written down by, and named from, since Rename
            # names it from what was written down. The row keeps the id as
            # "doc_id", so a name made from the row left out the id a File
            # names pattern's {number} reads, and Rename offered to add it.
            record = {"title": label, "date": fdate, "document_id": r.get("doc_id", "")}
            filename = build_pdf_filename(fdate, label, "", record=record)
            if getattr(self.args, "dry_run", False):
                print(f"  DRY RUN - would save: {filename}")
                continue
            refused_alone = False
            try:
                pdf = fetch_fn(self._on_its_site(), r)
            except site.SessionExpired:
                if list_fn is None:
                    self._session_expired()
                    return
                # A refusal may be the session ending or this one document.
                # The surface's list is read again, and a session that ended
                # is refused there too. A list that did not come proves
                # neither and ends this surface, as it does when it will not
                # open. One that still reads leaves this document failed, so
                # it never ends every later pass at the same document.
                try:
                    refused.list_again(lambda: list_fn(self._on_its_site()),
                                       site.SessionExpired, site.ListStopped)
                except site.SessionExpired:
                    self._session_expired()
                    return
                except site.ListStopped:
                    log.info("the %s list could not be read again after one was refused", kind)
                    self._listing_incomplete(
                        "The %s list could not be read again after one was refused" % kind)
                    return
                log.info("a document of the %s was refused while its list still reads", kind)
                pdf, refused_alone = None, True
            except Exception as e:
                log.warning("could not fetch the attachment: %s", type(e).__name__)
                self.stats["failed"] += 1
                continue
            if not pdf:
                # Nothing was saved, so nothing is in Manual Review. It is a
                # failure, and the next run fetches it again (#152).
                why = ("Refused while its list still reads" if refused_alone
                       else "Could not fetch the document")
                rec = {"state": State.FAILED.value, "title": label,
                       "notes": why, "downloaded_ok": False}
                # A document saved before keeps its record while a Download
                # again saves no copy of its own (paperpull_core.saved_copy).
                if not saved_copy.holds(self, key, rec):
                    self.progress.update(key, rec)
                self.stats["failed"] += 1
                print(f"  Could not fetch {label}. Nothing was saved, and the next run tries it again.")
                continue
            folder = getattr(self.paths, r["folder_attr"])
            folder.mkdir(parents=True, exist_ok=True)
            # What tells this one apart, used only if the name is taken, as
            # for the EOBs (told_apart_by). Two letters of one subject on one
            # day were " (2)" apart, and Rename offered the second an ending.
            out_path = unique_path(folder, filename, self.config["max_path_length"],
                                   distinguisher=told_apart_by(record))
            companions: List[Path] = []
            written: List[Path] = []
            try:
                written.append(out_path)
                shared_folder.write_bytes(out_path, pdf)
                for ending, data in (beside(r) if beside is not None else ()):
                    path = unique_path(out_path.parent, out_path.stem + ending,
                                       self.config["max_path_length"], owner=key)
                    written.append(path)
                    shared_folder.write_bytes(path, data)
                    companions.append(path)
            except Exception as e:
                log.warning("could not write the attachment: %s", type(e).__name__)
                self.stats["failed"] += 1
                # Each name unique_path gave was free, so what is there now
                # is this attempt's own, and no record names it. It goes, so
                # the next run's copy takes its name rather than another.
                for path in written:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
                continue
            result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"])
            if not result.ok:
                quarantine = unique_path(self.paths.manual_review, out_path.name,
                                         self.config["max_path_length"])
                try:
                    quarantine = receipt_pdf.move_to_review(
                        out_path, quarantine, self.config["max_path_length"])
                except OSError:
                    quarantine = out_path
                # What was written beside it goes with it.
                for path in companions:
                    try:
                        dest = unique_path(self.paths.manual_review, path.name, self.config["max_path_length"])
                        receipt_pdf.move_to_review(path, dest, self.config["max_path_length"])
                    except OSError:
                        pass
                rec = dict(record, state=State.NEEDS_MANUAL_REVIEW.value,
                           pdf_path=str(quarantine), downloaded_ok=False,
                           notes=f"PDF validation failed: {result.reason}")
                if not saved_copy.holds(self, key, rec):
                    self.progress.update(key, rec)
                self.stats["manual_review"] += 1
                print(f"  !! Validation failed for {label}; moved to Manual Review.")
                continue
            rec = dict(record, state=State.COMPLETED.value, downloaded_ok=True,
                       pdf_path=str(out_path), pdf_filename=out_path.name,
                       pdf_size=result.size_bytes)
            # The record lists every file of the document, what a Rename or a
            # Move reads and keeps up to date (renaming._invoices_alone).
            if companions:
                rec["invoices"] = [{"file": str(p), "kept": True} for p in [out_path] + companions]
            saved_copy.holds(self, key, rec)
            self.progress.update(key, rec)
            self.index_csv.append_rows([{
                "Account Holder": self.config.get("owner", ""),
                "Document Date": fdate,
                "Category": r["folder_attr"].replace("_", " ").title(),
                "Document Summary": label, "Document Title": label,
                "PDF Filename": out_path.name, "PDF Full Path": str(out_path),
                "PDF File Size": result.size_bytes, "PDF Page Count": result.page_count,
                "Downloaded At": now_iso(), "Verified At": now_iso(),
                "Processing Status": "Completed"}])
            self.stats["new_files"].append(str(out_path))
            # A 1095-B member document files into the Tax Documents folder, so
            # count it as tax in the run summary; everything else is "other".
            self.stats["tax_documents" if r["folder_attr"] == "tax_documents"
                       else "other"] += 1
            if fdate:
                self.stats["dates"].append(fdate)
            print(f"  Saved: {out_path.name}")
            for path in companions:
                print(f"  + beside it: {path.name}")

    def cmd_documents(self):
        """Download member documents (plan / authorization / tax) across ALL
        coverage periods - this year and prior years. Fetched by the portal's own
        member API (nothing is clicked): the coverage periods are enumerated, and
        each document is downloaded by a URL built from its validated coverage
        period and type."""
        print("\nMember documents (all coverage years)...")
        # The tab the EOBs are taken in, on Anthem's own site, and the same
        # for ID cards and letters. With no Anthem tab of the person's open
        # the run stops and says so, rather than list nothing from a blank
        # tab and call it empty (tabs.on_its_site).
        page = self._on_its_site()
        self.check_session(page)
        try:
            rows = site.list_member_documents(page)
        except site.SessionExpired:
            self._session_expired()
            return
        except site.ListingIncomplete as e:
            self._listing_incomplete(e)
            return
        self._save_collected(
            "member documents", rows,
            lambda pg, r: site.download_member_document(
                pg, r["coverage_key"], r["document_type"]),
            list_fn=site.list_member_documents)

    def cmd_id_cards(self):
        """Download each member's digital insurance / ID card as a PDF (front and
        back). Fetched by the idcard microapp API; nothing is clicked or ordered.
        The patient name rides into the filename so a family's cards stay apart."""
        print("\nID / insurance cards...")
        page = self._on_its_site()
        self.check_session(page)
        try:
            rows = site.list_id_cards(page)
        except site.SessionExpired:
            self._session_expired()
            return
        except site.ListingIncomplete as e:
            self._listing_incomplete(e)
            return
        self._save_collected(
            "ID cards", rows,
            lambda pg, r: site.download_id_card(
                pg, r["patient"], r["card_type"], r.get("ordinal", 0)),
            list_fn=site.list_id_cards)

    def cmd_letters(self):
        """Download secure Message Center letters, one PDF per message. READ-SAFE:
        the message list already carries each body, so no message is opened and no
        read flag is ever changed - the tool never marks a message read."""
        print("\nLetters (Message Center)...")
        page = self._on_its_site()
        self.check_session(page)
        try:
            rows = site.list_letters(page)
        except site.SessionExpired:
            self._session_expired()
            return
        except site.ListingIncomplete as e:
            self._listing_incomplete(e)
            return
        unread = sum(1 for r in rows if not r.get("is_read"))
        if unread:
            print(f"  ({unread} of {len(rows)} are unread; reading them here does "
                  f"NOT mark them read in the portal.)")
        self._save_collected(
            "letters", rows,
            lambda pg, r: site.render_letter(pg, r["label"], r.get("body", ""), r.get("date", "")))

    def cmd_claims_summaries(self):
        """Download the claims list as one claims summary a year, and one for
        the current year to date, each a PDF table with its CSV kept beside
        it. Anthem exports the list only as a CSV; it is read, never changed."""
        print("\nClaims summaries (the claims list, one a year)...")
        today = site._today()
        # A year just ended waits, since its claims keep arriving after it
        # ends and its summary is filed once (site.CLAIMS_SETTLE_DAYS).
        for p in site.claims_summaries_waiting(today):
            print(f"  {p['label']} is filed from {p['files_from']}, "
                  f"{site.CLAIMS_SETTLE_DAYS} days after its year ended, since claims "
                  "for a year keep arriving after it ends.")
        # A summary saved before, or outside the run's dates, is not asked
        # for again, as _save_collected would pass it over once it came.
        skip = set()
        for p in site.claims_summary_periods(today):
            key = site.claims_summary_key(p["period"])
            if not self._in_dates(p["date"]):
                self.stats["skipped_out_of_scope"] += 1
                skip.add(key)
                continue
            rec = self.progress.get(key)
            if not getattr(self.args, "redownload", False) and rec and (
                    rec.get("downloaded_ok") or rec.get("state") == State.COMPLETED.value):
                print(f"  Already downloaded - skipping: {p['label']}")
                self.stats["skipped_completed"] += 1
                skip.add(key)
        page = self._on_its_site()
        self.check_session(page)
        try:
            rows = site.list_claims_summaries(page, today, skip=skip, pause=self._delay)
        except site.SessionExpired:
            self._session_expired()
            return
        except site.ListingIncomplete as e:
            self._listing_incomplete(e)
            return
        # The CSV is kept beside each summary saved, as Anthem handed it over,
        # written with its PDF and listed in its record (_save_collected).
        self._save_collected(
            "claims summaries", rows,
            lambda pg, r: site.render_claims_summary(pg, r["label"], r["csv"]),
            beside=lambda r: [(".csv", r["csv_bytes"])])
        # A period whose answer was not the claims list is not an empty one.
        # The periods that came are saved above, and each that did not counts
        # as failed, so the run does not end clean and the next asks again.
        refused = list(getattr(rows, "refused", None) or [])
        if refused:
            self.stats["failed"] += len(refused)
            for label in refused:
                print(f"  !! {label} did not come as the claims list, so it is not saved. "
                      "The next run asks for it again.")
            self.write_failure("read the claims summaries", "a claims summary was not read")

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # The EOBs carry on from the list the last run read, which Resume does
        # not read again. With nothing listed it says so and stops at once,
        # and after a run that stopped before it had the whole list it says
        # so first and stops at its end, rather than call the run finished
        # (paperpull_core.listing).
        listing.before_resume(self, "EOBs")
        docs, waiting = listing.resume_batch(self)
        listing.say_waiting(waiting)
        if docs:
            print(f"Resuming: {len(docs)} EOB document(s) remaining.")
            self.process(docs, dry_run=self.args.dry_run)
        elif not waiting:
            print("EOBs: nothing to resume.")
        # A run that stopped after the EOBs must still finish the other surfaces.
        # They are idempotent - each already-downloaded document is skipped - so
        # resume simply re-lists and retries any member document, ID card or
        # letter that is not yet complete.
        if not self.args.dry_run:
            self.cmd_documents()
            self.cmd_id_cards()
            self.cmd_letters()
            self.cmd_claims_summaries()
        listing.after_resume(self)


    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.

        A naming scheme improves and the files on disk keep the old one.
        Nothing about them needs fetching, only their names are wrong, so
        nothing is asked of the provider here (#43, #49). A preview
        unless --apply is given."""
        self.stats["mode"] = "rename"
        # Up to 0.45.0 a second EOB was told apart by the end of its id, as
        # in " EOB1", and the old copy Download again left keeps that ending.
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)),
                         told_apart=told_apart_by,
                         told_apart_before=(renaming.told_apart_by,))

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
                      postmortem: dict = None, extra: dict = None,
                      page_facts: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke."""
        if self.stats.get("failure_files"):
            return
        # `extra` is a stop's facts, and `page_facts` the page as it was
        # read earlier, written in place of the tab as it is now.
        extra = dict(extra or {}, **({"postmortem": postmortem} if postmortem else {})) or None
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
            provider='Anthem', text=text, extra=extra, page_facts=page_facts)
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
            provider='Anthem')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('Anthem', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        try:
            tab.sure()
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = bool(site.DOCUMENT_TYPES)
            # This app is not mapped yet, so diagnose gathers EVIDENCE of what
            # is actually on the page rather than pretending to collect. Read
            # only, from Anthem frames only, and it navigates nothing.
            info["frames"] = [
                (fr.url or "")[:120]
                for pg in page.context.pages if not pg.is_closed()
                for fr in pg.frames if site.is_anthem_frame(fr)]
            docs = site.collect_documents(page)
            info["collected"] = len(docs)
            info["samples"] = []
            for d in docs[:12]:
                cat, summ, _ = doc_types.classify_document(d.get("title", ""), self.rules)
                info["samples"].append({
                    "title": (d.get("title") or "")[:90],
                    "date": d.get("date", ""),
                    "category": cat, "summary": summ})
            # No screenshot. This is a health portal: the page on screen shows
            # claims, providers, diagnoses and member identifiers (PHI), and a
            # PNG of it would sit in Diagnostics where it is easy to attach to a
            # bug report by accident.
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
                          provider='Anthem',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Anthem Documents - run summary",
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
        description="Local supervised Anthem document downloader (read-only)")
    for name, help_text in [
            ("login", "verify connection to your signed-in browser"),
            ("discover", "list available documents; writes discovery.json"),
            ("pilot", "download the 5 newest in-scope documents, then stop"),
            ("all", "download everything in scope (asks for confirmation)"),
            ("documents", "download member plan / authorization / tax documents (all years)"),
            ("id-cards", "download each member's digital ID / insurance card as a PDF"),
            ("letters", "download secure Message Center letters (read-safe)"),
            ("claims-summaries", "download the claims list, one PDF table and CSV a year"),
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
    ap.add_argument("--type", help="'Insurance Document' (EOBs) or 'Tax Document'")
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
        elif args.documents:
            app.stats["mode"] = "documents"
            app.cmd_documents()
        elif args.id_cards:
            app.stats["mode"] = "id-cards"
            app.cmd_id_cards()
        elif args.letters:
            app.stats["mode"] = "letters"
            app.cmd_letters()
        elif args.claims_summaries:
            app.stats["mode"] = "claims-summaries"
            app.cmd_claims_summaries()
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
