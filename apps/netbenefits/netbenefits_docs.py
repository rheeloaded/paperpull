"""Fidelity NetBenefits statement downloader (local, supervised).

Usage:
    python netbenefits_docs.py --login       verify connection to your browser
    python netbenefits_docs.py --discover    list available documents
    python netbenefits_docs.py --pilot       download the 5 newest, then stop
    python netbenefits_docs.py --all         download everything in scope
    python netbenefits_docs.py --resume      continue an interrupted run
    python netbenefits_docs.py --verify      re-validate every saved PDF
    python netbenefits_docs.py --diagnose    dump page structure (no downloads)
    python netbenefits_docs.py --dry-run     plan filenames, save nothing

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-docs N  --type Statement|"Tax Document"

READ-ONLY: this tool only makes statements on the Statements page and renders
them to PDF. It never moves money between funds, changes
contributions, withdraws, borrows, or changes any account setting. Everything
stays on this machine. Nothing is sent to any external service.

Mapped 2026-09-18. See the STATUS block in netbenefits_site.py for the API, the
auth, and the one side effect (a downloaded message is marked read).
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
from typing import Iterator, List, Optional

from paperpull_core import doc_types, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import netbenefits_site as site
import storage
from paperpull_core.models import State
from paperpull_core.storage import refile
from paperpull_core.keys import is_done as _is_done
from paperpull_core.keys import stable_occurrences as _stable_occurrences
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("netbenefits_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}

# The fields only a record of a login with several plans carries.
PLAN_FIELDS = ("plan", "covers", "text_sha256", "held", "employer")
# The note on a statement held in Manual Review until a later statement
# can tell whether it names its plan (App._hold).
HELD = "held until a later statement can tell its plan"
# What App._plan_for answers for a plan the plan list no longer holds.
PLAN_GONE = object()


def _folded(text) -> str:
    """A name as it is compared, without its case or its spacing, since the
    statement and the plan list write one name in different cases."""
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One NetBenefits statement."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", item_id="", client_id="",
                 occurrence=0, plan="", **kw):
        self.title = title
        self.account = account
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id  # unused here, identity is subject + date
        self.item_id = item_id          # the statement period, a hint only, re-resolved
        self.client_id = client_id      # goes with it on the content call
        self.occurrence = occurrence    # nth document with this title and date
        # On a login with several plans, the plan's digest (never its ids).
        # Empty for a login with one plan, whose keys stay as they were.
        self.plan = plan
        # The other plans a combined statement saved for this one names,
        # each counted covered only when its own request gives the same
        # statement, by the digest of its text kept beside them.
        self.covers = kw.get("covers", [])
        self.text_sha256 = kw.get("text_sha256", "")
        # Held in Manual Review until a later statement can tell whether it
        # names its plan (App._hold).
        self.held = kw.get("held", False)
        # For a statement that names other plans, the employer the header
        # named for its plan when it was made, as site._bare writes it, so a
        # later run may read it again to place those plans (App._place_from_saved).
        self.employer = kw.get("employer", "")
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
        """Kind, plan and period. There is no document id to store. The
        statement is made to order from the period at download time. A login
        with several plans has the plan's digest in the key too, so two plans'
        statements for one quarter are two documents. A login with one plan
        keeps the key it always had."""
        if self.plan:
            base = f"{self.category}:{self.plan}:{self.date}:{sanitize_component(self.title)[:60]}"
        else:
            base = f"{self.category}:{self.date}:{sanitize_component(self.title)[:60]}"
        return base if not self.occurrence else f"{base}#{self.occurrence}"

    def to_dict(self) -> dict:
        """The record. A login with one plan writes the very record it
        always wrote, without the fields only several plans use."""
        d = dict(self.__dict__)
        if not self.plan:
            for field in PLAN_FIELDS:
                d.pop(field, None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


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
        self.index_csv = CsvFile(self.paths.document_index_csv,
                                 DOCUMENT_INDEX_COLUMNS, self.paths.backups, once=True)
        # The plans a login with several of them holds, as the Select Account
        # page last listed them, so a later run finds them again when the
        # site has gone back to remembering one plan. Kept beside the
        # progress file and read by nothing else.
        self.plans = JsonStore(self.paths.root / "plans.json", self.paths.backups)
        self.plans.load()
        self._plans_by_digest = {}
        # The statements this run saved a file for, by key.
        self._saved_this_run = set()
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
            # Reuse the person's own tab on Fidelity NetBenefits' site, the
            # page they left open for this. With none open, a tab of this
            # run's own is opened, never a tab of another site, since the
            # session is a cookie a new tab shares (tabs.new_tab). Matched on
            # the parsed host, never a substring, since "provider.com" in an
            # address also matches "provider.com.phish.example".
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
            print("\n!! Fidelity appears to have signed you out.")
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
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9249")
        profile = self.config["profile_dir"]
        url = site.URLS.get("login") or site.URLS.get("documents") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=True,   # Fidelity's bot management turns a bare Chromium away
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def cmd_login(self):
        print("Checking the connection to your signed-in Fidelity browser...\n")
        page = self.page()
        ok = site.goto_documents(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run --login.")
        elif site.looks_signed_out(page):
            print("Connected, but Fidelity shows a signed-out page.")
            print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
        elif ok:
            print("Success: connected and the Documents page is visible.")
            print("Keep that browser window OPEN, then run the diagnostics or pilot.")
        else:
            print("Connected, but the Documents list did not load, so this cannot say")
            print("whether you are signed in. Look at the browser window and answer")
            print("anything Fidelity asks there yourself. If it shows your account, open")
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
        # Hard floor: never process documents before the configured start date
        # (You already has Fidelity documents from 2023 and earlier).
        floor = a.start_date or self.config.get("default_start_date")
        if floor and (not doc.date or doc.date < floor):
            return False
        if a.end_date and (not doc.date or doc.date > a.end_date):
            return False
        return True


    def _record_statement_doc(self, d: dict, occurrence: int = 0) -> int:
        """Record one statement period {title, date, account, category, item_id, client_id}. Returns 1 if new."""
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip() or "Statement"
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        if d.get("category"):
            # The period says which kind a statement is. Rules only choose the
            # wording inside the filename.
            category = d["category"]
            if category == storage.STATEMENT and summary in ("", "Other Document"):
                summary = "Statement"
            confidence = confidence or "high"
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
        acct_short = re.sub(r"\b(COMBINED|ACCOUNTS?)\b", "", account, flags=re.I)
        acct_short = re.sub(r"\s+", " ", acct_short).strip()
        if acct_short.isupper() and not d.get("plan"):
            acct_short = acct_short.title()       # "BrokerageLink" keeps its own case
        full_summary = f"{summary} - {acct_short}" if acct_short else summary
        doc = Document(title=title, category=category, summary=full_summary,
                       date=date, confidence=confidence, account=account,
                       date_text=date, item_id=d.get("item_id", ""),
                       client_id=d.get("client_id", ""), occurrence=occurrence,
                       href=d.get("href", ""), plan=d.get("plan", ""))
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


    # -- several plans on one login ------------------------------------------

    def _plan_list(self, page) -> Optional[list]:
        """The plans of a login with several, or None for a login with one.

        The site's Choose a Plan page is the list, or its Select Account
        page when there is no such page (site.read_plan_choices), and what
        it lists replaces what plans.json held. A Choose a Plan page that
        shows one plan is a login with one plan, and plans.json is emptied,
        so a later run with no list page does not go back to plans it held.
        When neither list shows, the plans plans.json holds are the list,
        each checked again. A login whose records name plans while no list
        is there is not taken for a login with one plan, it raises
        PlanListUnavailable. A Choose a Plan page that cannot be told
        either way raises PlanListUnclear and writes nothing."""
        choices = site.read_plan_choices(page)
        if choices == site.ONE_PLAN:
            if self.plans.data:
                log.info("NetBenefits lists one plan, the plans kept before are let go")
                self.plans.data.clear()
                self.plans.save()
            self._plans_by_digest = {}
            return None
        if choices is not None:
            self.plans.data.clear()
            for plan in choices:
                self.plans.update(plan["digest"], plan, save=False)
            self.plans.save()
            plans = choices
        else:
            plans = [p for p in (site.checked_plan(r) for r in self.plans.data.values()) if p]
            if not plans:
                if any(v.get("plan") for v in self.discovery.data.values()):
                    raise site.PlanListUnavailable("records name plans the site did not list")
                return None
        self._plans_by_digest = {p["digest"]: p for p in plans}
        return plans

    def _say_plans_unlisted(self, unclear: bool = False, downloading: bool = False) -> None:
        """Why the plans could not be listed. While `downloading`, the
        documents saved so far are kept, and what to run next is said by the
        stop that follows (listing.read_again_stopped)."""
        self.stats["plans_unlisted"] = 1
        if unclear:
            print("\n!! NetBenefits' Choose a Plan page shows one plan, and other links that")
            print("   name a plan too, so this app cannot tell whether this login has one")
            if downloading:
                print("   plan or several. Please report it on this provider's issue, so the")
                print("   app can learn that page.")
                return
            print("   plan or several. Nothing was listed and nothing was downloaded. Please")
            print("   report it on this provider's issue, so the app can learn that page.")
            return
        print("\n!! This NetBenefits login has several plans, and the site did not")
        if downloading:
            print("   show their list this time. Log out of NetBenefits in the open browser")
            print("   and sign in again.")
            return
        print("   show their list this time. Log out of NetBenefits in the open browser,")
        print("   sign in again, then run Discover, then Resume.")

    def _left_for_review(self, plan: dict, reason: str) -> None:
        """A plan whose statements this app does not open. Said on screen,
        counted as needing review, and noted in plans.json. No document is
        recorded for it, since none was made."""
        self.stats["manual_review"] += 1
        log.warning("plan %s left for you: %s", plan["label"], reason)
        print(f"  {plan['label']}: {reason}. Left for you to open in NetBenefits yourself.")
        if plan["digest"] in self.plans.data:
            self.plans.update(plan["digest"], {"last_result": reason})

    def _discover_plans(self, page, plans: list) -> int:
        """Each plan in turn, opened by its own address, then its periods
        walked the way a login with one plan has them walked. A plan's
        statements are recorded when that plan is done, so a sign-out on a
        later plan keeps the earlier ones."""
        n_new = 0
        keep = scope.period_filter(self.args, self.config)
        for plan in plans:
            reason = plan.get("review") or site.open_plan(page, plan)
            if reason != site.OPENED:
                self._left_for_review(plan, reason)
                continue
            if plan["digest"] in self.plans.data:
                self.plans.update(plan["digest"], {"last_result": reason})
            try:
                rows = site.collect_documents(page, keep=keep, config=self.config)
            except site.PlanDidNotOpen as e:
                # It opened, then would not open again partway through its
                # periods. What it listed is not trusted, the plan is left.
                self._left_for_review(plan, e.reason)
                continue
            log.info("NetBenefits, %s: %d statement period(s)", plan["label"], len(rows))
            for r in rows:
                r["plan"] = plan["digest"]
                r["account"] = plan["label"]
            for d, occ in zip(rows, _stable_occurrences(rows, self.discovery.data,
                                                        fields=("title", "date", "plan"))):
                n_new += self._record_statement_doc(d, occ)
            self._saved_before_several(plan)
            self.discovery.save()
        return n_new

    def _saved_before_several(self, plan: dict) -> int:
        """This plan's periods saved while the login had one plan, counted
        as done. Answers how many.

        A login with one plan that gains a second keys each plan's
        statements by the plan from then on, so the history it saved
        under the old keys would be made again under the new ones. A
        period of this plan is done when a record with no plan, of that
        kind, date and title, was downloaded and its account, the name its
        statement gave the plan, is this plan's name from the list. The
        file stays that record's own, and this record names it in its
        notes. A plan that shares its name with another on the login counts
        none, since a record that names the plan only by that name fits
        both, and its statements are made again under its own key."""
        if plan.get("shared_name"):
            return 0
        label = _folded(plan["label"])
        before = self._saved_with_one_plan(label) if label else []
        counted = 0
        for key, rec in list(self.discovery.data.items()):
            if not before or rec.get("plan") != plan["digest"] \
                    or _is_done(self.progress.get(key) or {}):
                continue
            doc = Document.from_dict(rec)
            old = next((r for r in before if self._same_period(r, doc)), None)
            if old is None:
                continue
            doc.downloaded_ok = True
            doc.pdf_path = doc.pdf_filename = ""
            name = Path(str(old.get("pdf_path") or "")).name
            self._record(doc, State.COMPLETED,
                         notes="saved before this login had several plans"
                               + (", as " + name if name else ""))
            counted += 1
        if counted:
            log.info("NetBenefits, %s: %d period(s) saved before, not made again",
                     plan["label"], counted)
        return counted

    def _saved_with_one_plan(self, label: str) -> list:
        """The records downloaded while the login had one plan whose
        statement gave the plan the name `label`, compared folded."""
        return [rec for rec in list(self.progress.data.values())
                if isinstance(rec, dict) and not rec.get("plan")
                and rec.get("downloaded_ok") is True and _folded(rec.get("account")) == label]

    def _several_plans(self) -> bool:
        """Whether this login is known to have several plans, by the plan
        list this run read or the plans plans.json holds."""
        return bool(self._plans_by_digest) or any(
            site.checked_plan(r) for r in list(self.plans.data.values()))

    def _left_without_plan(self, doc: "Document") -> None:
        """A statement listed while the login had one plan, on a login that
        now has several. It is not made, since it would be made for
        whichever plan is open, and is left for review with a note."""
        self._record(doc, State.NEEDS_MANUAL_REVIEW,
                     notes="listed before this login had several plans, so its plan is not known")
        self._write_row(doc, "No plan", "Needs Manual Review")
        self.stats["manual_review"] += 1
        print("  Listed before this login had several plans, so its plan is not known.")
        print("  Not made. Left for review, and Discover lists each plan's own.")

    def _plan_for(self, page, doc: "Document"):
        """The plan a document belongs to, None for a login with one, or
        PLAN_GONE for a plan the list no longer holds. Looked up again when
        this run has not listed the plans yet, as a Resume has not. A list
        that does not show raises PlanListUnavailable, which stops the run.
        A list that shows without the document's plan is that document's
        own matter, as a record gone is, since Discover keeps the record and
        a stop there would stop every later run at it."""
        if not doc.plan:
            return None
        if doc.plan not in self._plans_by_digest:
            self._plan_list(page)
        return self._plans_by_digest.get(doc.plan, PLAN_GONE)

    def cmd_discover(self, quiet: bool = False) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        if not site.ensure_statements(page):
            self.check_session(page)
            if not site.ensure_statements(page):
                self.write_failure("open the statements list", "the site could not be reached")
                print("Could not reach NetBenefits. Sign in to NetBenefits in the")
                print("browser window and leave it open, then try again.")
                # Nothing was listed, so this run stops here rather than finish
                # clean, as a Resume after it does (paperpull_core.listing).
                raise SystemExit(0)
        self.check_session(page)

        try:
            plans = self._plan_list(page)
        except site.PlanListUnavailable as e:
            self._say_plans_unlisted(unclear=isinstance(e, site.PlanListUnclear))
            raise SystemExit(0)
        n_new = 0
        if plans is not None:
            n_new += self._discover_plans(page, plans)
        else:
            # The statement periods, worked out from the plan's dates. Two can
            # share a title and a date (a quarter and its last month, say), so
            # the nth such pair is keyed with its position.
            raw = site.collect_documents(page, keep=scope.period_filter(self.args, self.config),
                                         config=self.config)
            log.info("NetBenefits: %d statement period(s)", len(raw))
            # Which of several documents sharing a title and a date this is.
            # The number used to follow the order the provider answered in, so
            # if that order ever changed, the document already downloaded took
            # the other one's number and was skipped as done while the other was
            # fetched again beside it. A number already given now stays with the
            # document it was given to.
            for d, occ in zip(raw, _stable_occurrences(raw, self.discovery.data)):
                n_new += self._record_statement_doc(d, occ)
        self.discovery.save()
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

    def _select(self, limit: Optional[int] = None, *, pending_for=None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if self._in_scope(d)]
        docs.sort(key=lambda d: d.date or "0000", reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        if pending_for is not None:
            docs = pending_for(docs)
        docs = docs[:limit] if limit else docs
        # A login with several plans takes one plan's statements together,
        # newest first, since opening a plan is a page load of its own. With
        # one plan every plan is "" and the order is the one above.
        docs.sort(key=lambda d: d.plan)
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
        """The tab the next document is taken in, on Fidelity NetBenefits' own
        site and never a tab of another site. Fidelity NetBenefits keeps its
        session in a cookie a new tab shares, so with no tab of the person's
        on the site the documents page is opened in a tab of this run's own
        (tabs.on_its_site)."""
        return tabs.on_its_site(self, site.is_safe_url, "Fidelity NetBenefits",
                                self._open_documents)

    def _open_documents(self, page):
        """Fidelity NetBenefits' documents page, opened by its address the way
        discovery opens it."""
        if not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)

    def process(self, docs: List[Document], dry_run: bool = False):
        # However the run ends, a statement held until a later statement
        # can tell its plan is judged again before it does (_judge_held).
        try:
            self._process_each(docs, dry_run)
        finally:
            if not dry_run:
                self._judge_held()

    def _process_each(self, docs: List[Document], dry_run: bool = False):
        for i, doc in enumerate(docs, 1):
            print(f"\n[{i}/{len(docs)}] {doc.date or '(no date)'}  "
                  f"{doc.category}  {doc.summary}")
            if self._already_done(doc):
                if (self.progress.get(doc.key) or {}).get("held") is True:
                    print("  Held in Manual Review, and judged again at the end of the run.")
                    continue
                print("  Already downloaded and verified - skipping.")
                self.stats["skipped_completed"] += 1
                continue
            if not doc.plan and self._several_plans():
                # Listed while the login had one plan, and which plan of
                # several it is cannot be told. Made now, it would be made
                # for whichever plan is open and filed as done.
                if dry_run:
                    print("  DRY RUN - would leave for review, it names no plan")
                else:
                    self._left_without_plan(doc)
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
            except site.PlanListUnavailable as e:
                # Every document after this one belongs to a plan that cannot
                # be opened either, so none is marked failed. They wait. A
                # Resume reads no list of its own, so it would read the same
                # plan list for its first document and stop again (#124), and
                # the run stops as one whose list did not end whole, which
                # only a run that lists carries on from.
                self._say_plans_unlisted(unclear=isinstance(e, site.PlanListUnclear),
                                         downloading=True)
                listing.read_again_stopped(self)
            except Exception as e:
                log.error("Document download failed (%s)", type(e).__name__)
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
            self._delay()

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

        # Each PDF is the statement the page builds to order for that
        # period, posted from inside the page and rendered. Nothing is
        # clicked. The period is looked up again by title and date first.
        if not site.ensure_statements(page):
            self.check_session(page)
            site.ensure_statements(page)
        plan = self._plan_for(page, doc)
        if plan is PLAN_GONE:
            self._record(doc, State.NEEDS_MANUAL_REVIEW,
                         notes="Its plan is not on the plan list NetBenefits shows now")
            self._write_row(doc, "Plan not listed", "Needs Manual Review")
            self.stats["manual_review"] += 1
            print("  This document's plan is not on the list of plans NetBenefits shows")
            print("  now, so nothing was made for it. It is marked for manual review.")
            return
        try:
            saved = site.download_document(page, doc.title, doc.date, out_path,
                                           item_hint=doc.item_id,
                                           client_hint=doc.client_id,
                                           occurrence=doc.occurrence,
                                           account=doc.account,
                                           plan=plan)
        except site.SessionExpired:
            # Stop the whole run. Continuing would file every remaining
            # document as "manual review" and finish looking successful while
            # having saved nothing.
            print("\n  !! NetBenefits answered with a sign-in error instead of a document.")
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
        if doc.plan:
            out_path = self._own_or_combined(page, doc, out_path)
            if out_path is None:
                return
        self._saved(doc, out_path)

    def _saved(self, doc: Document, out_path: Path) -> None:
        """A statement saved at `out_path` and checked, recorded as done."""
        doc.downloaded_ok = True   # done for good, even if the file is deleted later
        self._record(doc, State.COMPLETED)
        self._saved_this_run.add(doc.key)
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

    # -- a statement that covers several plans -----------------------------

    def _own_or_combined(self, page, doc: Document, out_path: Path,
                         hold: bool = True) -> Optional[Path]:
        """The saved statement's own check, on a login with several plans.

        The statement must name the plan it was made for, or it is set aside
        for review as the wrong document and None is answered. One that
        gives no plan's name from the list can still name its plan by its
        type and its employer, under the narrow rule site.named_by_type
        holds it to, and is then this plan's alone (#123). When that rule
        waits only on the employer of a plan nothing places yet, and `hold`
        allows, the statement is held in Manual Review instead, since a
        combined statement read later may place that plan (_hold). When it is,
        by the digest of its text, the very statement another plan's request
        gave for this period and saved, naming this plan too, this copy is
        not kept, this plan is recorded as covered by that file, and None is
        answered. One that names other plans of the list too is the
        employer's combined statement. It is renamed for all of them, and
        the plans it names are noted on the record with its digest, each to
        be counted covered only when its own request gives the same
        statement. The file is always named from the record written down
        for it, so a rename that fails leaves the summary it was saved by."""
        text = receipt_pdf.pdf_text(out_path)
        digest, spaced_digest = site.statement_digests(text)
        plans = list(self._plans_by_digest.values())
        named, why = self._names_its_plan(text, doc, plans)
        if doc.plan not in {p["digest"] for p in named}:
            # A Download again whose record stays the earlier copy's
            # (saved_copy) cannot hold this one, so it is set aside.
            if hold and why.startswith(site.EMPLOYER_NOT_KNOWN) \
                    and not saved_copy.holding(self, doc.key) and self._hold(doc, out_path, why):
                return None
            if why:
                log.info("%s %s names no plan by name, nor by type and employer: %s",
                         doc.title, doc.date, why)
            self._set_aside(doc, out_path)
            return None
        # A combined statement may place a plan whose page named no
        # employer, for a statement held until one does (site.note_combined).
        # The employer the header named for its plan is kept with it, so a
        # later run can read it again (_place_from_saved).
        if site.note_combined(text, doc.plan, plans):
            doc.employer = site.employer_of(self._plans_by_digest[doc.plan])
        # Download again asks for each statement once, so a file saved
        # earlier in this run covers this plan, and one saved before does
        # not, since it may be the very file the person deleted.
        doc.text_sha256 = digest
        also_owned_by = []
        for covering, source in self._matching_statements(doc, digest, spaced_digest):
            if not source.get("pdf_path") or (getattr(self.args, "redownload", False)
                                              and covering not in self._saved_this_run):
                also_owned_by.append(covering)
                continue
            try:
                shared_folder.remove_unkept(out_path)
            except OSError:
                log.warning("could not remove the second copy of a combined statement")
            self._cover(doc, source)
            self.stats["skipped_completed"] += 1
            print("  The same statement as one already saved for another plan, not kept twice.")
            return None
        if len(named) < 2:
            return out_path
        label = site.combined_label(named, site.employer_name(page) if page is not None else "", text)
        suffix = " - " + doc.account
        base = doc.summary[:-len(suffix)] if doc.account and doc.summary.endswith(suffix) else doc.summary
        own_summary = doc.summary
        doc.summary = f"{base} - {label}"
        doc.covers = [p["digest"] for p in named if p["digest"] != doc.plan]
        filename = build_pdf_filename(doc.date, doc.summary, "", record=doc)
        # Filed from the folder its kind routes to, as download_one filed it,
        # so a naming pattern's folders follow the combined summary (#101).
        try:
            out_path = refile(out_path, self.paths.folder_for(doc.category), filename,
                              self.config["max_path_length"], also_owned_by=also_owned_by)
        except OSError:
            # The file keeps the name its own summary gave it, so the record
            # keeps that summary too, and Rename finds nothing to change.
            log.warning("could not rename the combined statement")
            doc.summary = own_summary
        doc.pdf_path, doc.pdf_filename = str(out_path), out_path.name
        log.info("a combined statement names %d plans", len(named))
        return out_path

    def _names_its_plan(self, text: str, doc: Document, plans) -> tuple:
        """The plans of the list a statement's text names, and why it names
        none when it does not. By their names (site.plans_named), or for a
        statement that gives no plan's name, its own plan by its type and
        employer (site.named_by_type)."""
        named = site.plans_named(text, plans, chosen=doc.plan)
        if named:
            return named, ""
        by_type, why = site.named_by_type(text, plans, doc.plan)
        if not by_type:
            return [], why
        log.info("%s %s names its plan by its type and employer", doc.title, doc.date)
        return [self._plans_by_digest[doc.plan]], ""

    def _set_aside(self, doc: Document, path: Path) -> None:
        """The statement at `path`, which does not name the plan it was made
        for, set aside for review as the wrong document, in Manual Review."""
        self.stats["wrong_document"] = self.stats.get("wrong_document", 0) + 1
        self.stats["manual_review"] += 1
        if path.parent != self.paths.manual_review:
            quarantine = unique_path(self.paths.manual_review, path.name,
                                     self.config["max_path_length"])
            try:
                quarantine = receipt_pdf.move_to_review(
                    path, quarantine, self.config["max_path_length"])
                path = quarantine
            except OSError:
                pass
        doc.held = False
        doc.pdf_path, doc.pdf_filename = str(path), path.name
        self._record(doc, State.NEEDS_MANUAL_REVIEW,
                     notes="the statement does not name the plan it was made for")
        self._write_row(doc, "Wrong plan", "Needs Manual Review")
        self.write_failure('check the statement names its plan',
                           'the statement did not name the plan it was made for')
        print("  !! The statement does not name its plan. Moved to Manual Review.")

    def _hold(self, doc: Document, out_path: Path, why: str) -> bool:
        """A statement that may name its plan by type and employer once a
        plan nothing places yet is placed by a combined statement read later
        (site.note_combined), held in Manual Review and recorded as needing
        review, so it is never filed unjudged, and as held, so each run that
        can settle it judges it again where it waits (_judge_held). False,
        and nothing held, when it cannot be moved there."""
        held = unique_path(self.paths.manual_review, out_path.name, self.config["max_path_length"])
        try:
            held = receipt_pdf.move_to_review(
                out_path, held, self.config["max_path_length"])
        except OSError:
            return False
        log.info("%s %s waits for a statement that places another plan: %s", doc.title, doc.date, why)
        doc.held = True
        doc.pdf_path, doc.pdf_filename = str(held), held.name
        self._record(doc, State.NEEDS_MANUAL_REVIEW, notes=HELD)
        print("  Its plan cannot be told yet. Held in Manual Review until a later statement can tell.")
        return True

    def _place_from_saved(self, plans) -> None:
        """Statements naming other plans saved before, this run or an
        earlier one, read again so they may place a plan (site.note_combined).
        Each counts only while its file is there and its record's employer,
        the one the header named for its plan when it was made, is the one
        the header names for that plan this run. Nothing else is kept from
        run to run, and the plans it names are found by the names on this
        run's list, so a plan the list no longer has places nothing."""
        for rec in list(self.progress.data.values()):
            if not (isinstance(rec, dict) and rec.get("employer") and rec.get("downloaded_ok") is True
                    and rec.get("plan") in self._plans_by_digest):
                continue
            if site.employer_of(self._plans_by_digest[rec["plan"]]) != rec["employer"]:
                continue
            path = Path(shared_folder.path_text(rec.get("pdf_path")))
            if shared_folder.file_there(path):
                site.note_combined(receipt_pdf.pdf_text(path), rec["plan"], plans)

    def _judge_held(self) -> None:
        """Each statement held, this run or before, judged again at the end
        of a run, where it waits in Manual Review, once this run has listed
        the plans and shown its plan. Filed when it now names its plan, set
        aside as the wrong document when it now cannot, and left held while
        it still waits only on a plan nothing places. It is moved out of
        Manual Review only once it is found to name its plan."""
        if not self._plans_by_digest:
            return
        plans = list(self._plans_by_digest.values())
        if any(isinstance(rec, dict) and rec.get("held") is True
               for rec in list(self.progress.data.values())):
            self._place_from_saved(plans)
        waiting = 0
        for key, rec in list(self.progress.data.items()):
            if not (isinstance(rec, dict) and rec.get("held") is True
                    and rec.get("plan") in self._plans_by_digest):
                continue
            # Only a document this account holds, in a folder it files in once
            # links and ".." are followed, is filed or set aside, never a file
            # a record merely names (a private report of 2026-11-10).
            at = renaming.held_document(str(rec.get("pdf_path") or ""),
                                        self.paths.filing_folders())
            if at is None:
                # Gone, so it counts as not done and is made again.
                continue
            if not site.employer_of(self._plans_by_digest[rec["plan"]]):
                waiting += 1
                continue
            doc = Document.from_dict(rec)
            doc.notes = "; ".join(n for n in (doc.notes or "").split("; ") if n and n != HELD)
            try:
                text = receipt_pdf.pdf_text(at)
                if not text.strip():
                    # Not read this time, so not judged on nothing.
                    log.warning("%s %s held, and its text could not be read", doc.title, doc.date)
                    waiting += 1
                    continue
                named, why = self._names_its_plan(text, doc, plans)
                if doc.plan not in {p["digest"] for p in named}:
                    if why.startswith(site.EMPLOYER_NOT_KNOWN):
                        log.info("%s %s still waits: %s", doc.title, doc.date, why)
                        waiting += 1
                        continue
                    log.info("%s %s names no plan by name, nor by type and employer: %s",
                             doc.title, doc.date, why)
                    self._set_aside(doc, at)
                    continue
                filename = build_pdf_filename(doc.date, doc.summary, "", record=doc)
                back = unique_path(self.paths.folder_for(doc.category), filename,
                                   self.config["max_path_length"],
                                   distinguisher=(doc.document_id or "")[-6:])
                try:
                    at.replace(back)
                except OSError:
                    # Open elsewhere, say. It names its plan and waits to be
                    # filed by the next run.
                    log.warning("could not file the held statement")
                    waiting += 1
                    continue
                doc.held = False
                doc.pdf_path, doc.pdf_filename = str(back), back.name
                final = self._own_or_combined(None, doc, back, hold=False)
                if final is not None:
                    self._saved(doc, final)
            except Exception as e:
                log.error("Filing the held statement failed (%s)", type(e).__name__)
                self._record(doc, State.FAILED, notes=str(e))
                self.stats["failed"] += 1
        if waiting:
            self.stats["manual_review"] += waiting
            print(f"\n{waiting} statement(s) still held in Manual Review, each waiting on a plan")
            print("whose employer no statement has placed. Each is judged again on a later run.")

    def _same_period(self, rec: dict, doc: "Document") -> bool:
        return (rec.get("category") == doc.category and rec.get("date") == doc.date
                and rec.get("title") == doc.title
                and int(rec.get("occurrence") or 0) == int(doc.occurrence or 0))

    def _cover(self, doc: "Document", source: dict) -> None:
        """Record `doc` as done by the combined statement `source` saved.

        The file stays the source record's alone, so Rename and Verify see
        one owner for it. This record says in its note which file it is."""
        doc.pdf_path = doc.pdf_filename = ""
        doc.downloaded_ok = True
        self._record(doc, State.COMPLETED,
                     notes="covered by the combined statement " + (source.get("pdf_filename") or ""))
        self._write_row(doc, "Covered by a combined statement", "Completed")

    def _matching_statements(self, doc: "Document", digest: str,
                             spaced_digest: str = "") -> Iterator[tuple[str, dict]]:
        """Other plans' records of this period's statement with the same
        text. A saved file can cover this plan only when it names the plan.
        A plan now covered by another file can still have older index rows
        under its key. Its digest identifies those claims for Download again.

        A record's kept digest is compared with both forms of this
        statement's, `digest` and `spaced_digest`, since one saved by 0.52.0
        to 0.56.3 is of the older form (statement_digests). Its file, while
        it is there, is read again as well, since its kept digest came from
        the pypdf of the run that saved it, and another pypdf can break the
        same text's lines elsewhere. That is one read of each candidate's
        file, and there are only as many as a statement covers plans."""
        if not digest:
            return
        ours = {d for d in (digest, spaced_digest) if d}
        for key, rec in list(self.progress.data.items()):
            if not (isinstance(rec, dict) and rec.get("downloaded_ok") is True
                    and rec.get("plan") and rec.get("plan") != doc.plan
                    and self._same_period(rec, doc)):
                continue
            if rec.get("pdf_path") and doc.plan not in (rec.get("covers") or []):
                continue
            if (rec.get("text_sha256") or "") in ours:
                yield key, rec
                continue
            own = shared_folder.path_text(rec.get("pdf_path")).strip()
            if own and shared_folder.file_there(own):
                text = receipt_pdf.pdf_text(Path(own))
                if text.strip() and site.statement_digest(text) == digest:
                    yield key, rec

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
            # No URL exists for a Fidelity document: it is fetched by a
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
            print(f"This downloads ALL available Fidelity documents ({scope}).")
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
        docs, waiting = listing.resume_batch(self, select=self._select)
        listing.resume(self, docs, lambda left: self.process(left, dry_run=self.args.dry_run), waiting=waiting)


    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.

        A naming scheme improves and the files on disk keep the old one.
        Nothing about them needs fetching, only their names are wrong, so
        nothing is asked of the provider here (#43, #49). A preview
        unless --apply is given."""
        self.stats["mode"] = "rename"
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)),
                         # A combined statement's summary is the one written
                         # when its file was saved (_own_or_combined).
                         as_saved=("summary",))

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
            provider='NetBenefits', text=text, extra=extra)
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
            provider='NetBenefits')

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('NetBenefits', site)
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {"timestamp": now_iso()}
        try:
            tab.sure()
            info["signed_out"] = site.looks_signed_out(page)
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = not getattr(site, "NOT_MAPPED", "")
            # The survey stays, for the day the site changes. Read only,
            # fidelity.com pages only, the only links it follows are the few whose
            # text is exactly a document word, account numbers
            # are masked and JSON bodies are recorded as shape only.
            info["survey"] = site.survey(page)
            try:
                # The periods a run asks for, monthly or quarterly as its
                # statement_period says, and its years, from the same
                # config and command line. With the page alone this made
                # quarterly statements back to the plan's start, whatever
                # the run asks for
                # (test_every_diagnose_lists_as_its_discover_does).
                docs = site.collect_documents(
                    page, keep=scope.period_filter(self.args, self.config),
                    config=self.config)
            except Exception as e:
                # This read `except site.NotMapped`, a name no module in
                # this repository defines. An except clause is evaluated
                # only when something is raised, so it cost nothing until
                # collection failed, and then it replaced the real error
                # with an AttributeError about the handler itself. The error
                # has a key of its own, since the count below was written
                # over it (test_diagnose_counts_what_it_collected).
                info["collect_error"] = "%s: %s" % (type(e).__name__, e)
                docs = []
            info["collected"] = len(docs)
            try:
                choices = site.read_plan_choices(page)
                if choices == site.ONE_PLAN:
                    info["plans"] = {"listed": 1, "left_for_review": 0}
                else:
                    info["plans"] = None if choices is None else {
                        "listed": len(choices),
                        "left_for_review": sum(1 for p in choices if not p["path"])}
            except Exception as e:
                # No count was read. The error has a key of its own, as
                # the listing's has, where it was written in place of the
                # counts.
                info["plans"] = None
                info["plans_error"] = "%s: %s" % (type(e).__name__, e)
            info["samples"] = []
            for d in docs[:12]:
                cat, summ, _ = doc_types.classify_document(d.get("title", ""), self.rules)
                info["samples"].append({
                    "title": (d.get("title") or "")[:90],
                    "date": d.get("date", ""),
                    "category": cat, "summary": summ})
            # No screenshot. A retirement account page shows balances, and a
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
                          provider='NetBenefits',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Fidelity Documents - run summary",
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
        description="Local supervised Fidelity document downloader (read-only)")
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
    if app.stats.get("session_expired") or app.stats.get("plans_unlisted"):
        return 2
    if app.stats.get("failed") or app.stats.get("manual_review"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
