"""Atruvia OnlineBanking document downloader."""
from __future__ import annotations

from paperpull_core import failure, pressing
from paperpull_core.storage import account_folder_name
from atruvia_mailbox import digest, holder_aliases, selector_diagnostics
from paperpull_core import listing
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core import shared_folder
from paperpull_core import tabs
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          after_sign_in, lists_what_it_saved,
                                          not_signed_in, report_run_result)

import argparse
import json
import logging
import os
import random
import re
import sys
import textwrap
import time
from datetime import datetime, date
from pathlib import Path
from typing import List, Optional

from paperpull_core import doc_types, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import atruvia_site as site
from paperpull_core.models import State
from paperpull_core.characters import whole_json
from paperpull_core.keys import account_component as _account_component
from paperpull_core.words import shape_tree, words_for, write_shaped
from storage import ALL_CATEGORIES, FALLBACK_SUMMARY
from storage import (CsvFile, DOCUMENT_INDEX_COLUMNS, JsonStore, Paths,
                     atomic_write_text, build_pdf_filename, load_config,
                     now_iso, sanitize_component, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
log = logging.getLogger("atruvia_docs")

DONE_STATES = {State.COMPLETED.value, State.NO_RECEIPT_AVAILABLE.value}


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this from a real console window (use the .bat files).")
        raise SystemExit(3)


class Document:
    """One Atruvia document."""

    def __init__(self, title="", category="", summary="", date="", period="",
                 href="", row_index=-1, confidence="", account="",
                 date_text="", document_id="", occurrence=0, **kw):
        self.api_identity = kw.get("api_identity", False)
        self.title = title
        self.account = account
        self.mailbox = kw.get("mailbox", "")
        self.bank = kw.get("bank", "")
        self.section = kw.get("section", "")
        self.year = kw.get("year", 0)
        self.period_label = kw.get("period_label", "")
        self.document_account = kw.get("document_account", "")
        self.same_rows = kw.get("same_rows", 1)
        self.account_folder = kw.get("account_folder", "") or (
            account_folder_name(f"{self.account[:30]} [{digest(self.bank,self.mailbox)[:10]}] - {self.bank[:30]}")
            if self.bank and self.mailbox else "")
        self.category = category
        self.summary = summary
        self.date = date
        self.period = period
        self.date_text = date_text  # the row's raw date string, for re-matching
        self.document_id = document_id
        self.occurrence = occurrence    # nth document with this title, date and account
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
        # Full digest avoids title truncation, cross-bank and cross-owner collisions.
        return "atruvia:" + self.document_id if self.document_id else "legacy:" + digest(
            self.title, self.date, self.account, self.category)

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        return cls(**d)


def check_history_bank(records: dict, host: str) -> None:
    """Refuse a different bank in this account's existing native history.

    Minimal imports retain the native key, not the redundant bank or ID
    fields. Verify that key without creating a new identity. A conflicting
    stored field or a legacy key without its bank still fails closed.
    """
    for key, record in records.items():
        if not isinstance(record, dict) or (
                "bank" in record and record["bank"] != host):
            raise SystemExit(
                "Existing Atruvia history is from another or unconfirmed bank. "
                "Keep its configuration unchanged and use More > Add another person "
                "for a separate bank connection. No history was converted.")
        minimal = "bank" not in record
        if minimal and (not isinstance(key, str) or not key.startswith("atruvia:")):
            raise SystemExit(
                "Existing Atruvia history is from another or unconfirmed bank. "
                "Use a separate clean setup; no history was converted.")
        if minimal or record.get("api_identity"):
            document_id = key[len("atruvia:"):] if minimal else record.get("document_id")
            try:
                identity = whole_json(json.loads(document_id))
                if (not isinstance(identity, list) or len(identity) != 2
                        or identity[0] != host or not isinstance(identity[1], str)
                        or key != "atruvia:" + document_id
                        or ("document_id" in record and record["document_id"] != document_id)):
                    raise ValueError
                if minimal:
                    # An unlabelled record must have a native document or
                    # attachment key, not just some text under this host.
                    native = whole_json(json.loads(identity[1]))
                    if (not isinstance(native, list) or not native
                            or (native[0], len(native)) not in (("document", 3), ("attachment", 4))
                            or not all(isinstance(part, str) and part for part in native)):
                        raise ValueError
            except (TypeError, ValueError):
                raise SystemExit(
                    "Existing Atruvia history is from another or unconfirmed bank "
                    "or has an inconsistent bank identity. "
                    "Use a separate clean setup; no history was converted.") from None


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
        cfg_path = cfg_path.absolute()
        self.config = load_config(cfg_path)
        # Test launcher explicitly confines every configurable data destination.
        test_root = os.environ.get("ATRUVIA_TEST_ROOT")
        if test_root:
            root = Path(test_root).resolve()
            profiles = browser_launcher.profile_folders(self.config["profile_dir"])
            paths = [cfg_path, self.config.get("output_dir"), *profiles,
                     self.config.get("documents_dir"), *(self.config.get("account_documents_dirs") or {}).values()]
            if any(p and not Path(p).resolve().is_relative_to(root) for p in paths):
                raise SystemExit("Test data/profile path outside isolated test folder. Check the configuration.")
        try:
            site.configure(self.config.get("base_url", ""))
        except ValueError:
            # This is a setup prerequisite, not a failed browser or download.
            # The panel already has a native "No sign-in window opened" result.
            # Never include the rejected address or a user's account label.
            message = (
                "Bank address missing or invalid. Before signing in, edit base_url "
                "in the Atruvia Statements provider folder: config.json for the "
                "first connection, or config.<label>.json for another connection.\n"
                "Enter your bank's genuine HTTPS address, e.g. "
                "https://www.example-bank.de (replace this example). "
                "No sign-in parameters. Save the file, then try again."
            )
            if getattr(args, "open_browser", False):
                print(message, flush=True)
                raise SystemExit(NOTHING_OPENED) from None
            raise SystemExit(message) from None
        try:
            holder_aliases(self.config)
        except site.MailboxError:
            message = ("Invalid mailbox_names in the selected account config. "
                       "Use a mapping of 16-character lowercase hexadecimal mailbox tags to names.")
            if getattr(args, "open_browser", False):
                print(message, flush=True)
                raise SystemExit(NOTHING_OPENED) from None
            raise SystemExit(message) from None
        self.paths = Paths(Path(self.config["output_dir"]))
        self.progress = JsonStore(self.paths.progress_json, self.paths.backups)
        self.discovery = JsonStore(self.paths.discovery_json, self.paths.backups)
        # Read through the core's existing store and recovery mechanism.
        # Check both histories before creating folders, prompting for an owner,
        # attaching to a browser, or changing any records.
        check_history_bank(self.progress.load(), site.ALLOWED_HOSTS[0])
        check_history_bank(self.discovery.load(), site.ALLOWED_HOSTS[0])
        self._clear_legacy_duplicate_records()
        ensure_owner(self.config, cfg_path)
        set_filename_owner(self.config.get("owner", "") if self.config.get("owner_in_filename") else "")
        self.paths.ensure()
        self._setup_logging()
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
            # Reuse the person's own tab on Atruvia's site, the page
            # they left open for this. With none open, a tab of this run's
            # own is opened, never a tab of another site (tabs.new_tab).
            # Matched on the parsed host, never a substring, since
            # "provider.com" in an address also matches
            # "provider.com.phish.example".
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
        if not site.is_safe_url(page.url or "") or site.looks_signed_out(page):
            raise site.SessionExpired("Sign in again before continuing.")
        if site.detect_security_challenge(page):
            raise site.MailboxError("Security prompt or rate limit; stopping.")

    # -- commands ----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in, and the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9348")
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
        # Sign-in is manual.
        # is a recording of one trip to a document.
        print("Sign in, keep the window OPEN, then")
        print(after_sign_in())

    def cmd_login(self):
        """Check connection; authentication always remains manual."""
        print("Checking the connection to your Atruvia browser...\n")
        page = self.page()
        if not site.is_safe_url(page.url or "") and tabs.is_own(page):
            # No tab of the person's was on the site, so the one this run
            # opened is sent to the sign-in page.
            site.open_sign_in(page)
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"!! {challenge}\nResolve it in the browser, then re-run Login.")
        elif not site.is_safe_url(page.url or ""):
            print(f"Connected, but no tab is on {site.ALLOWED_HOSTS[0]}. Open it in that")
            print("window and sign in yourself, then run Login again.")
        elif site.looks_signed_out(page):
            print("Connected, and the tab shows a sign-in page. Sign in there")
            print("yourself, answer any code it sends, and keep the window OPEN.")
        else:
            print("Connected to the configured bank. Complete sign-in yourself, then open Postfach and start Discover or Pilot.")
        self.close()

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
        """Record one listed document; return 1 for a new identity."""
        title = re.sub(r"\s+", " ", (d.get("title") or "")).strip() or "Statement"
        if doc_types.should_skip(title, self.rules):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        category, summary, confidence = doc_types.classify_document(title, self.rules)
        # As in Renault Bank, the bank's category decides the folder.
        # Title rules only supply fixed wording for a known document kind.
        if d.get("api_category") in ALL_CATEGORIES:
            category = d["api_category"]
        elif category not in ALL_CATEGORIES:
            category = doc_types.OTHER
        if confidence != doc_types.HIGH:
            summary = FALLBACK_SUMMARY.get(category, "Dokument")
        if not doc_types.wanted(category, self.config):
            self.stats["skipped_out_of_scope"] += 1
            return 0
        doc = Document(**dict(d, title=title, category=category, summary=summary, confidence=confidence))
        old = self.discovery.get(doc.key)
        if old is not None:
            # Refresh current row identity/count, preserve saved state.
            latest = doc.to_dict()
            latest.pop("state", None)
            for k in ("pdf_filename","pdf_path","pdf_size","pdf_pages","downloaded_ok","notes","discovered_at"):
                latest.pop(k, None)
            self.discovery.update(doc.key, latest, save=False)
            return 0
        rec = doc.to_dict()
        rec["state"] = State.DISCOVERED.value
        self.discovery.update(doc.key, rec, save=False)
        return 1

    def cmd_discover(self, quiet: bool = False) -> int:
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, for Resume (paperpull_core.listing).
        listing.started(self)
        raw = site.collect_documents(self.page(), keep=scope.period_filter(self.args, self.config),
                                     config=dict(self.config))
        self._current_keys = set()
        n_new = 0
        for d in raw:
            n_new += self._record_document(d)
            self._current_keys.add("atruvia:" + d["document_id"])
        self.discovery.save()
        # The whole list is in, and only now may a Resume that carries on
        # from it call the run finished (paperpull_core.listing).
        listing.read_whole(self)
        self.stats["discovered"] = len(self._current_keys)
        return n_new

    def _select(self, limit: Optional[int] = None) -> List[Document]:
        docs = [Document.from_dict(v) for v in self.discovery.data.values()]
        docs = [d for d in docs if d.api_identity and self._in_scope(d) and d.bank == site.ALLOWED_HOSTS[0]]
        current = getattr(self, "_current_keys", None)
        if current is not None:
            docs = [d for d in docs if d.key in current]
        docs.sort(key=lambda d: (d.date or "0000", d.key), reverse=True)
        limit = limit if limit is not None else self.args.max_docs
        return docs[:limit] if limit else docs

    def _clear_legacy_duplicate_records(self):
        # Pre-release 0.3 could call a discarded duplicate downloaded,
        # without saving its own file. Correct only that explicit legacy
        # marker; normal saved/deleted/imported documents stay completed.
        for key, record in self.progress.data.items():
            notes = str(record.get("notes", "")).split("; ")
            if (not record.get("pdf_path") and record.get("downloaded_ok") is True
                    and any(note == "Verified duplicate PDF" for note in notes)):
                self.progress.update(key, {"downloaded_ok": False,
                                           "state": State.DISCOVERED.value,
                                           "notes": "; ".join(n for n in notes if n != "Verified duplicate PDF")},
                                     save=False)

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
        """The tab the next document is taken in, on Atruvia's own
        site and never a tab of another site. How the site keeps a session is
        not known yet, so no page is opened by its address, and with no tab
        of the person's on the site the run stops and says so
        (tabs.on_its_site)."""
        return tabs.on_its_site(self, site.is_safe_url, "Atruvia", None)

    def process(self, docs: List[Document], dry_run: bool = False):
        for i, doc in enumerate(docs, 1):
            # Resume may load a discovery row saved with an old raw title
            # as its summary. Use fixed rule wording for this attempt too.
            _, summary, confidence = doc_types.classify_document(doc.title, self.rules)
            doc.summary = summary if confidence == doc_types.HIGH else FALLBACK_SUMMARY.get(doc.category, "Dokument")
            print(f"\n[{i}/{len(docs)}] {doc.date or '(no date)'}  "
                  f"{doc.category}  {doc.summary}")
            if self._already_done(doc):
                print("  Already downloaded and verified - skipping.")
                self.stats["skipped_completed"] += 1
                continue
            filename = build_pdf_filename(doc.date, doc.summary, "", record=doc,
                                          owner=doc.account if self.config.get("owner_in_filename") else "")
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
            except site.MailboxError:
                listing.started(self)
                raise
            except site.SessionExpired:
                # Already explained by download_one. Stop rather than grind
                # through the rest producing empty "manual review" entries.
                print("Stopped. Everything downloaded so far is saved.")
                # Left with the stop in flight, which is what the core
                # reports as a run that stopped. A return here finished
                # the run clean, with documents still to download.
                raise SystemExit(2)
            except Exception as e:
                log.error("Document download failed (%s)", type(e).__name__)
                self._record(doc, State.FAILED, notes=type(e).__name__)
                self.stats["failed"] += 1
                raise site.MailboxError("Document download failed; no further controls were pressed.") from None
            self._delay()

    def download_one(self, page, doc: Document, filename: str):
        """Download and validate one document using standard PaperPull progress."""
        self.check_session(page)
        if not doc.api_identity or doc.bank != site.ALLOWED_HOSTS[0]:
            raise site.MailboxError("Old or foreign identity; run Discover again.")
        folder = self.paths.folder_for(doc.category)
        # The last of the document id, used only if the name is taken.
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=digest(doc.document_id)[:6])
        if not doc.account_folder or doc.account_folder not in out_path.relative_to(folder).parts[:-1]:
            raise site.MailboxError("Could not create the separate holder folder; shorten the output directory.")
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1
        try:
            saved = site.download_document(page, doc, out_path)
        except site.SessionExpired:
            print("\n  !! Atruvia answered with a sign-in page instead of a document.")
            print("     Your session has expired. Sign in again in the open")
            print("     browser, then run Resume.")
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

        doc.pdf_path, doc.pdf_filename = str(out_path), out_path.name
        self._record(doc, State.PDF_SAVED)
        result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"])
        if not result.ok:
            self.stats["validation_failures"] += 1
            review_folder = self.paths.manual_review / doc.account_folder
            quarantine = out_path
            try:
                shared_folder.hold(review_folder)
                review_folder.mkdir(parents=True, exist_ok=True)
                target = unique_path(review_folder, out_path.name,
                                     self.config["max_path_length"])
                if not hasattr(shared_folder, "move_to_review"):
                    # Older cores cannot make this move safely on every
                    # filesystem. Keep and flag the file rather than fail.
                    raise OSError("Safe review move unavailable")
                quarantine = shared_folder.move_to_review(
                    out_path, target, self.config["max_path_length"], filename=out_path.name)
            except OSError as exc:
                if isinstance(exc, getattr(shared_folder, "ReviewSourceChanged", ())):
                    raise site.MailboxError("Review source changed; stopped before moving it.") from None
                quarantine = out_path
            doc.pdf_path, doc.pdf_filename = str(quarantine), quarantine.name
            self._record(doc, State.NEEDS_MANUAL_REVIEW,
                         notes=f"PDF validation failed: {result.reason}")
            self._write_row(doc, "Validation failed", "Needs Manual Review")
            self.write_failure('validate the saved pdf', 'the saved pdf did not validate')
            self.stats["manual_review"] += 1
            print(f"  !! Validation failed ({result.reason}); " +
                  ("moved to Manual Review." if quarantine != out_path else
                   "could not move safely; flagged for Manual Review in place."))
            return

        doc.pdf_size, doc.pdf_pages = result.size_bytes, result.page_count
        doc.downloaded_ok = True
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
        if state == State.COMPLETED and doc.downloaded_ok and doc.pdf_path:
            # The core's multi-file record ("invoices") also supports
            # documents. Only a previously saved path of this exact native
            # document is added, never a guess from filename or title.
            prior = self.progress.get(doc.key) or {}
            if (prior.get("api_identity") is True
                    and prior.get("document_id") == doc.document_id
                    and prior.get("bank") == doc.bank
                    and prior.get("mailbox") == doc.mailbox):
                copies = prior.get("invoices")
                paths = [e for e in copies if isinstance(e, dict)] if isinstance(copies, list) else []
                previous_path = prior.get("pdf_path")
                if prior.get("downloaded_ok") is True and isinstance(previous_path, str) and previous_path:
                    paths.append({"file": previous_path, "kept": True})
                # A restore can reuse the current path after deletion; it is
                # not an additional copy. Compare locations, not PDF contents.
                seen = {os.path.normcase(os.path.abspath(doc.pdf_path))}
                kept = []
                for entry in paths:
                    raw = entry.get("file")
                    if not isinstance(raw, str) or not raw:
                        continue
                    key = os.path.normcase(os.path.abspath(raw))
                    if key not in seen:
                        seen.add(key)
                        kept.append(entry)
                if kept or copies is not None:
                    rec["invoices"] = kept
        self.progress.update(doc.key, rec)
        self.discovery.update(doc.key, {"state": state.value})

    def _write_row(self, doc: Document, status: str, processing: str):
        notes = "; ".join(x for x in (doc.notes, status) if x)
        self.index_csv.append_rows([{
            "Account Holder": doc.account,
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
        docs = [d for d in self._select(limit=0) if not self._already_done(d)][:limit]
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
            print(f"    Type:   {d.summary}")
            print(f"    State:  {state}   [{rec.get('confidence', '')}]")
            print(f"    PDF:    {rec.get('pdf_size', '?')} bytes, {rec.get('pdf_pages', '?')} pages")
            # A Download again that saved nothing kept the saved copy's
            # record as it was, so it is said here (paperpull_core.saved_copy).
            if saved_copy.tried(self, d.key):
                problems.append(f"{d.date}: {saved_copy.tried(self, d.key)}")
            if state != State.COMPLETED.value:
                problems.append(f"{d.date}: {state}")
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
        self.cmd_discover()
        docs = self._select()
        print(f"\nDownloading {len(docs)} document(s)...")
        self.process(docs, dry_run=self.args.dry_run)

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        # Resume takes pending identities across all previously discovered
        # scopes. A fresh API lookup verifies each identity before download.
        self._current_keys = None
        docs, waiting = listing.resume_batch(self)
        listing.resume(self, docs, lambda left: self.process(left, dry_run=self.args.dry_run), waiting=waiting)

    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.
        Nothing is asked of the provider here (#43, #49). A preview unless
        --apply is given."""
        self.stats["mode"] = "rename"
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)),
                         told_apart=lambda rec: digest(rec["document_id"])[:6] if rec.get("document_id") else "")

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
        page = getattr(self, "_work_page", None)
        if page is not None:
            try:
                if site.is_safe_url(page.url):
                    extra = {"atruvia_selectors": selector_diagnostics(page), **extra}
            except Exception:
                pass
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
            provider='Atruvia', text=text, extra=extra)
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
            provider='Atruvia',
            stopped=stopped or getattr(self, "_diagnose_stopped", None))

    def cmd_diagnose(self):
        self.stats["mode"] = "diagnose"
        words = words_for('Atruvia', site)
        page = self.page()
        info = {"timestamp": now_iso()}
        try:
            info["on_site"] = site.is_safe_url(page.url or "")
            info["signed_out"] = site.looks_signed_out(page)
            # The account holder's name is never written, even where its
            # parts are ordinary words on the fixed list.
            site.set_private_words([self.config.get("owner", "")])
            info["challenge"] = site.detect_security_challenge(page)
            info["mapped"] = not getattr(site, "NOT_MAPPED", "")
            # The page the person left open, read and nothing else. Nothing
            # is followed or pressed (atruvia_site.survey).
            info["survey"] = site.survey(page)
            info["atruvia_selectors"] = selector_diagnostics(page)
            info["rows_collected"] = page.locator('[data-automation-id$="_LIST_ITEM_HEADER"]:visible').count()
            # No screenshot. Its pages show balances, and a PNG of one
            # would sit in Diagnostics where it is easy to attach to a bug
            # report by accident.
        except Exception as e:
            info["error"] = type(e).__name__
        out = self.paths.diagnostics / "diagnose-documents.json"
        write_shaped(out, info, words)
        print(f"Wrote {out}")
        print("  That is the detailed file, for repairing this provider. Any word")
        print("  in it that is not on PaperPull's fixed list is written as its")
        print("  shape, a for a letter and 9 for a digit, so it can be attached")
        print("  too. Read it through first.")
        sv = info.get("survey") or {}
        pages = sv.get("pages", [])
        print(f"Pages surveyed: {len(pages)}   "
              f"on the configured bank: {sum(1 for p in pages if p.get('on_site'))}")
        print("Diagnose did not change the page or download any document.")

    def cmd_record(self):
        """Record the path a person takes to a document, so this app can be
        written to take the same one. Downloads nothing, and captures no
        keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Atruvia',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    # -- summary -----------------------------------------------------------

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates"] if d)
        new_files = s.get("new_files", [])
        atomic_write_text(self.paths.run_summary, "\n".join([
            "Atruvia Documents - run summary",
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
        description="Local supervised Atruvia document downloader "
                    "(experimental 0.4.2)")
    for name, help_text in [
            ("login", "check the connection to your browser"),
            ("discover", "list mailbox and archived documents"),
            ("pilot", "supervised limited download"),
            ("all", "download all documents in scope"),
            ("resume", "continue a previous run"),
            ("verify", "re-validate every saved PDF"),
            ("rename", "rename downloaded files to this app's current naming"),
            ("diagnose", "survey the open page (no downloads, nothing pressed)"),
            ("record", "record your own path to a document, so this app can be built (downloads nothing)"),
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
    try:
        for d in (args.start_date, args.end_date):
            if d:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    raise ValueError
                date.fromisoformat(d)
        if args.start_date and args.end_date and args.start_date > args.end_date:
            raise ValueError
    except ValueError:
        print("Invalid date range; use YYYY-MM-DD.")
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
    except pressing.Stop as exc:
        pressing.say(exc)
        app.stats["failed"] += 1
        app.write_failure(exc.step, exc.reason, extra=exc.facts)
        return 2
    except KeyboardInterrupt:
        print("\nStopped by user. Progress saved.")
        return 130
    except Exception as exc:
        print("Stopped: could not safely read the expected bank screen (" + type(exc).__name__ + ").")
        app.stats["failed"] += 1
        if isinstance(exc, (site.MailboxError, site.SessionExpired)):
            print("Check that you are signed in to the configured bank and that Postfach is open. "
                  "If the list could not be read, run Discover again.")
            app.write_failure("read mailbox or document", "mailbox structure or session not confirmed")
        else:
            app.write_failure("read mailbox or document", "screen or browser error")
        return 2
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
