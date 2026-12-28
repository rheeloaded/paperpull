"""ALL Chase selectors, URLs, and page behavior live here.

When Chase changes its site, repair this file only.

SCOPE: Chase **credit cards** only. Deposit accounts, mortgages, auto loans
and J.P. Morgan investment accounts are out of scope for this app.

SAFETY (this is a credit-card account):
  This module is strictly READ-ONLY. It opens the statements/documents area,
  reads the list of documents, and downloads the PDFs Chase already generated.
  It must NEVER activate any control that pays a bill, sets up autopay, moves
  money, transfers a balance, takes a cash advance, redeems rewards or points,
  books travel, requests a credit-line increase, disputes a charge, locks or
  replaces a card, applies for a product, or changes any setting. The guard is
  FORBIDDEN_CONTROL_RE; every click path checks it, and a control must ALSO
  look like a document action (SAFE_DOC_CONTROL_RE) before it may be clicked.
  Dropdowns are controls too - see MONEY_CONTROL_RE - and there is deliberately
  no code here that submits a form or confirms a dialog.

A REAL BROWSER, ALWAYS: Chase's site does not work in the Playwright Chromium
build. `cmd_open_browser` asks for an installed Edge or Chrome
(prefer_real=True), like the Walmart and Verizon apps. This is not only about
whether a page loads. A security check on a bank can mean a step-up
verification loop or a temporary lock on a real account, so nothing here ever
touches Chase from the bundled automation browser.

WHAT THE LIVE PROBE ESTABLISHED (2026-08-18):
  * The document center is
      secure.chase.com/web/auth/dashboard#/dashboard/documents/myDocs/index
    reached by clicking the app's own nav; document types are URL segments
    (documentType=STATEMENTS / TAX_DOCUMENTS / YEAR_END_STATEMENTS).
  * The page is ONE ACCORDION PER CARD. Opening one makes the SPA call
      POST /svc/rr/documents/secure/idal/v2/docref/list
           accountFilter=<card>&dateFilter.idalDateFilterType=CURRENT_YEAR[_MINUS_n]
    answering {"idaldocRefs":[{documentId, documentDate (YYYYMMDD),
    documentTypeDesc, idaldocType, pageCount}]}.
  * History comes from the page's "View:" year picker (2019..2026 here). It is
    NOT a <select> but a styled <input id*="filterstyledselect">, which is why
    a select-based lookup finds nothing. Driving it is what makes Chase send
    CURRENT_YEAR_MINUS_n; this app never synthesizes a filter value the UI
    would not have sent.
  * Documents are attributed from the ROW, not from the API reply. Every row
    names itself in full - "Aug 09, 2026 Statement SAPPHIRE RESERVE (...1234)
    Saves document" - so a document can only be filed under the card printed
    on it. Correlating async replies instead put one card's statements under
    another: collapsing, expanding and changing the year all hit the same
    endpoint, so "the next reply" is not the reply to this click.
  * A card that is ALREADY expanded never re-fetches, so it must be collapsed
    before being opened, or its documents are silently missed entirely.
  * Downloads fire a browser download event from a "Saves document" link
    or a date-labeled "Download" button in the card's statement table.

OUT OF SCOPE: tax documents and year-end summaries. Chase gives both their own
nav entries, and this app deliberately collects neither - `document_types` in
config lists only Statement, so a stray one is skipped rather than half-filed.
Removing them beats shipping a collector that has never worked: the tax code
inherited from the Ally app expected a <select> year picker and could not have
run against Chase's accordions.
"""
# Site layer verified working against the live site: 2026-08-18 (statements:
# discovery across 6 cards x 2019-2026, download, filenames checked against
# the account number printed inside each PDF).
from __future__ import annotations

import html as _html
import json
import logging
import re
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core import controls as _controls
from paperpull_core.urls import is_safe_url as _host_allows, where_it_leads
from paperpull_core.controls import click_next_page as _click_next_page
from paperpull_core.controls import escape_for_locator
from paperpull_core.dates import last_day as _last_day
from paperpull_core.capture import fetch_as_b64 as _fetch_as_b64
from paperpull_core.capture import is_document as _is_document
from paperpull_core.dates import checked as _checked_date
from paperpull_core.characters import whole_json
from paperpull_core.failure import error_kind
from paperpull_core.words import shape_label
from paperpull_core.closing_tabs import close_tab

log = logging.getLogger("chase_docs.site")

BASE = "https://secure.chase.com"
PUBLIC = "https://www.chase.com"
URLS = {
    "home": f"{BASE}/",
    "login": f"{PUBLIC}/",
    # CANDIDATES ONLY - not yet confirmed. goto_documents clicks the app's own
    # navigation first (Ally taught us a pasted hash route can silently leave
    # you on the dashboard, where the account dropdown belongs to a TRANSFER
    # widget), and falls back to these.
    "documents": f"{BASE}/web/auth/dashboard#/dashboard/documents/index",
    "documents_alt": f"{BASE}/web/auth/dashboard#/dashboard/statements/index",
    "documents_alt2": f"{BASE}/web/auth/dashboard#/dashboard/documentCenter/index",
    "statements": f"{BASE}/web/auth/dashboard#/dashboard/statements",
}
DOCUMENT_URL_CANDIDATES = [URLS["documents"], URLS["documents_alt"],
                           URLS["documents_alt2"], URLS["statements"]]

LOGIN_URL_MARKERS = ["/logon", "/login", "/signin", "/sign-in", "/auth/logon",
                     "/idp", "/mfa", "/verify", "chase.com/web/auth#/logon"]
SIGNED_IN_PATHS = ("/web/auth/dashboard",)

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD - never click anything matching this. Tuned for a bank.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # money movement
    r"(transfer|deposit|withdraw|wire\b|move\s+money|send\s+money|zelle|"
    r"pay\b|payment|pay\s+bills?|bill\s*pay|autopay|auto-?pay|schedule\s+payment|"
    r"pay\s+card|make\s+a\s+payment|"
    # card-specific products and offers
    r"balance\s+transfer|cash\s+advance|credit\s+line|credit\s+limit|"
    r"redeem|rewards?\b|points\b|miles\b|cash\s*back\s+redeem|offers?\b|"
    r"book\s+travel|shop\s+through|pay\s+yourself\s+back|"
    r"my\s*chase\s*(plan|loan)|"
    # applications and account changes
    r"apply|open\s+(a|an|another|new)\b[\w\s]{0,24}\baccount\b|"
    r"open\s+\w{0,12}\s*account\b|get\s+(a\s+)?(quote|started|loan|card)|"
    r"add\s+(funds|card|authorized)|authorized\s+user|"
    r"dispute|report\s+(a\s+)?(problem|fraud|lost|stolen)|"
    r"lock\s+card|unlock\s+card|freeze|activate|replace\s+card|close\s+account|"
    r"request\b|increase\b|"
    # settings
    # Verb families with their endings. The stem-only version this replaces
    # let "Save Changes", "Document Removal" and "Updates" walk through.
    # Leading \b matters as much as the trailing one: without it "edit"
    # matches inside "Credit" and "chang" inside "Exchange", which
    # refused "Credit Card Statement", a document rather than a control.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\bset\s+up\b|\benabl|\bdisabl|\bdelet|\bremov(e|es|ed|ing|al)\b|"
    r"^\s*save\s*$|\bsave\s+(changes?|settings?|preferences?|profile)\b|"
    r"appl(y|ies|ied|ication)|\boptions?\b|\bsettings?\b|"
    r"\bpreferences?\b|manage|turn\s+(on|off)|opt\s*(in|out)|"
    r"beneficiar|payee|contact\s+info|password|username|"
    r"paperless|delivery\s+preference|alerts?\s+settings|"
    # anything that commits
    r"send\b|submit|confirm|continue|next|agree|accept|sign\b|authorize)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|pdf|statement|document|1099|1098|5498|"
    r"tax|e-?statement|year.?end)", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code we sent", "enter your verification code", "verification code",
    "one-time", "one time passcode", "security code", "we sent a code",
    "two-factor", "two-step", "authenticator", "confirm your identity",
    "verify your identity", "we need to verify", "unusual activity",
    "are you a robot", "captcha", "unable to verify", "trouble verifying",
    "your session has expired", "please log in again", "you've been logged out",
    "for your security, we signed you out",
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "temporarily unavailable", "http error 429", "unusual traffic",
]

# ---------------------------------------------------------------------------
# Selectors. Repair these from Diagnostics/ after a --diagnose run.
# ---------------------------------------------------------------------------
FALLBACK = {
    "doc_row": ("table tbody tr, [role='row'], [class*='statement-row'], "
                "[class*='StatementRow'], [class*='documentRow'], "
                "[data-testid*='statement'], [data-testid*='document'], "
                "li[class*='statement'], li[class*='document']"),
    "doc_link": ("a[href*='.pdf'], a[href*='statement'], a[href*='document'], "
                 "a[download], button[class*='download']"),
    "download_control": ("a[download], a[href$='.pdf'], "
                         "button:has-text('Download'), button:has-text('View')"),
    "page_ready": ("table, [role='row'], [class*='statement'], [class*='document'], "
                   "main, [role='main']"),
    "account_select": "select, [role='combobox'], [role='listbox']",
    # [class*='next'] was removed: it matched ANY element whose class
    # contained "next", and .first then clicked it. An icon-only chevron
    # has no text and no aria-label, so the blocklist could not judge it
    # and it was clicked blind on a bank page.
    "next_page": ("a[aria-label*='Next' i], button[aria-label*='Next' i], "
                  ".pagination-next"),
    "show_more": "button, a",
}

# ---------------------------------------------------------------------------
# Date parsing (shared with the other projects)
# ---------------------------------------------------------------------------
DATE_PATTERNS = [
    (re.compile(r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
                r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
                r"Dec(?:ember)?)\.?\s+(\d{1,2}),?\s+(\d{4})", re.I), "mdY"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy_slash"),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?!\d)"), "iso"),
]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MONTH_YEAR_RE = re.compile(
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{4})", re.I)
QUARTER_RE = re.compile(r"\bQ([1-4])\s*[' ]?\s*(\d{4})\b", re.I)
YEAR_RE = re.compile(r"\b(19|20)(\d{2})\b")


def _parse_date_from_page(text: str) -> Optional[str]:
    if not text:
        return None
    for pattern, kind in DATE_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        try:
            if kind == "mdY":
                return f"{int(m.group(3)):04d}-{_MONTHS[m.group(1)[:3].lower()]:02d}-{int(m.group(2)):02d}"
            if kind == "mdy_slash":
                return f"{int(m.group(3)):04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
            if kind == "iso":
                return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        except (KeyError, ValueError):
            continue
    return None


def parse_date(text):
    """The date this provider's page is showing, as YYYY-MM-DD.

    The reading is below, unchanged. This only refuses to believe a result
    that names a day which does not exist, because a reference number is
    shaped like a date and used to be taken for one."""
    return _checked_date(_parse_date_from_page(text), None)


def parse_period_date(text: str) -> Tuple[Optional[str], str]:
    """Date to file a document under, plus a human period label. Statements
    titled by period ("December 2025", "Q4 2025", "2025") file on the last
    day of that period."""
    text = text or ""
    exact = parse_date(text)
    if exact:
        return exact, ""
    m = MONTH_YEAR_RE.search(text)
    if m:
        month = _MONTHS[m.group(1)[:3].lower()]
        year = int(m.group(2))
        return f"{year:04d}-{month:02d}-{_last_day(year, month):02d}", m.group(0)
    m = QUARTER_RE.search(text)
    if m:
        q, year = int(m.group(1)), int(m.group(2))
        month = q * 3
        return f"{year:04d}-{month:02d}-{_last_day(year, month):02d}", f"Q{q} {year}"
    m = YEAR_RE.search(text)
    if m:
        year = int(m.group(1) + m.group(2))
        return f"{year:04d}-12-31", str(year)
    return None, ""


# ---------------------------------------------------------------------------
# Session / safety
# ---------------------------------------------------------------------------

def looks_signed_out(page) -> bool:
    url = (page.url or "").lower()
    if any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        pass
    return False


def detect_security_challenge(page) -> Optional[str]:
    """Conservative: if a document list rendered, it is a normal page."""
    try:
        if page.locator(FALLBACK["doc_row"]).count() > 2:
            return None
    except Exception:
        pass
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        body = ""
    hay = title + "\n" + body[:1500]
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting detected: '{m}'"
    return None


def is_safe_control(name: str, *, allowed: re.Pattern = SAFE_DOC_CONTROL_RE) -> bool:
    """A control may be clicked only if it looks like a document action AND
    matches nothing in the forbidden list."""
    name = (name or "").strip()
    if not name:
        return False
    if FORBIDDEN_CONTROL_RE.search(name):
        return False
    # The shared core guard is consulted as well as this app's own blocklist.
    # A repo-wide review found each app had drifted its own way and every one
    # of them let settings controls through ("Save Changes", "Document
    # Removal", "Turn off"). Centralizing it means the next gap is fixed once
    # rather than nineteen times.
    try:
        from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
        if SETTINGS_CONTROL_RE.search(name) or AUTH_CONTROL_RE.search(name):
            return False
    except Exception:
        pass
    return bool(allowed.search(name))


def dismiss_timeout(page) -> None:
    """Chase shows an inactivity modal with a keep-alive button. Clicking it
    only extends the session - it moves no money and changes no setting.
    Anything else in that modal (including 'Log out') is left alone."""
    for pattern in (r"i'?m still here", r"stay (signed|logged) in",
                    r"continue session", r"keep me (signed|logged) in"):
        try:
            c = page.get_by_role("button", name=re.compile(pattern, re.I))
            if c.count() and c.first.is_visible():
                c.first.click()
                page.wait_for_timeout(1000)
                return
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Documents page
# ---------------------------------------------------------------------------

DOCUMENTS_NAV_RE = re.compile(
    r"^\s*(documents?|statements?\s*(&|and)\s*documents?|"
    r"statements?|tax\s+forms?)\s*$", re.I)


def on_documents_page(page) -> bool:
    """Are we looking at the statements list? Rows the scraper can
    actually read, or the document center itself drawn around a view with
    none, and never the center's tax documents or year-end summaries. A
    page that merely says "Documents" does not count."""
    try:
        if on_another_documents_tab(page.url or ""):
            return False
        if len(collect_documents(page)) > 0:
            return True
    except Exception:
        pass
    return document_center_drawn(page)


# The document center's route, as the live probe found it
# (#/dashboard/documents/myDocs/index).
DOCUMENT_CENTER_ROUTE = "/dashboard/documents/"
PERSONAL_STATEMENTS_PATH = "/dashboard/mydocs/documents/statements"
# The center's tabs, named in its address by the same probe, of which
# this app collects STATEMENTS alone.
DOCUMENT_TYPE_RE = re.compile(r"documentType=([A-Za-z_]+)", re.I)


def on_another_documents_tab(url: str) -> bool:
    """Whether the address names a tab of the document center other than
    the statements, its tax documents or year-end summaries. Its rows are
    not statements, and a statement looked for there may meet a summary of
    the same date and card, so it never counts as the statements list,
    whether it shows a row or none."""
    found = DOCUMENT_TYPE_RE.search(url or "")
    return bool(found) and found.group(1).upper() != "STATEMENTS"


def _statements_path(url: str) -> str:
    """The statements route from Chase's hash-based dashboard."""
    if not is_safe_url(url) or on_another_documents_tab(url):
        return ""
    path = urlsplit(url).fragment.split("?", 1)[0].rstrip("/").lower()
    if (path.startswith(DOCUMENT_CENTER_ROUTE)
            or path == PERSONAL_STATEMENTS_PATH
            or path.startswith(PERSONAL_STATEMENTS_PATH + "/")):
        return path
    return ""


def _view_picker_shows_a_year(page) -> bool:
    """The older center's "View:" year picker is on the page showing a year.
    A page that cannot be asked answers no."""
    try:
        pickers = page.locator(YEAR_PICKER_SEL)
        return any(re.fullmatch(r"20\d{2}", (pickers.nth(i).get_attribute("value") or "").strip())
                   for i in range(min(pickers.count(), 5)))
    except Exception:
        return False


def document_center_drawn(page) -> bool:
    """The document center on screen, even with no row in its view.

    The center opens with one card's accordion expanded on the current
    year. From New Year until that card's first statement of the year, and
    all year for a card with no statement in it, that view can hold no row,
    and a test of rows alone took the center for a page that never opened,
    so Discover listed nothing and a download gave up. The center is told
    by its route, a card accordion and its "View:" year picker, or by the
    newer statements route and its rendered card expanders when the picker
    is absent. On either route a statement button bound to its card counts.
    The older route with a card and no picker does not, as at 0.69.0
    (review of #232).
    The route alone is not enough, since the dashboard ignores a route
    pasted into its address and may keep it there while it draws its own
    front page, and a page that merely says Documents, or has a picker of
    something other than years, does not count."""
    try:
        path = _statements_path(page.url or "")
        if not path or looks_signed_out(page):
            return False
        if _view_picker_shows_a_year(page):
            return bool(card_accordions(page))
        if path.startswith(PERSONAL_STATEMENTS_PATH) and any(
            header.get_attribute("aria-expanded") in {"true", "false"}
            for header, _ in card_accordions(page)
        ):
            return True
        buttons, _ = _statement_buttons(page)
        return bool(buttons)
    except Exception:
        return False


def click_documents_nav(page) -> bool:
    """Reach the documents area the way the SPA expects: its own top-nav
    control. Chase's dashboard is a hash-routed SPA that ignores a pasted
    #/statements fragment (confirmed 2026-08-18), so clicking is the reliable
    route. The label must clear the read-only guard first."""
    for role in ("button", "link"):
        try:
            loc = page.get_by_role(role, name=DOCUMENTS_NAV_RE)
            if loc.count() == 0:
                continue
            for i in range(min(loc.count(), 4)):
                c = loc.nth(i)
                try:
                    if not c.is_visible():
                        continue
                    label = (c.inner_text(timeout=1000) or "").strip()
                except Exception:
                    continue
                if not is_safe_control(label):
                    continue
                c.click()
                page.wait_for_timeout(3500)
                dismiss_timeout(page)
                log.info("clicked %s %r -> %s", role, shape_label(label), where_it_leads(page.url))
                if on_documents_page(page):
                    return True
                # the nav may open a submenu (Statements / Tax Forms)
                for sub in ("statements", "tax forms"):
                    try:
                        s = page.get_by_role("link", name=re.compile(rf"^\s*{sub}\s*$", re.I))
                        if s.count() and s.first.is_visible():
                            s.first.click()
                            page.wait_for_timeout(3000)
                            dismiss_timeout(page)
                            log.info("clicked submenu %r -> %s", sub, where_it_leads(page.url))
                            if on_documents_page(page):
                                return True
                    except Exception:
                        pass
        except Exception as e:
            log.info("documents nav (%s) failed: %s", role, error_kind(e))
    return False


def goto_documents(page) -> bool:
    """Navigate to a document area.

    Order matters. The SPA's own nav is tried FIRST because a hash-route goto
    silently leaves you on the dashboard - where the account dropdown belongs
    to a transfer widget, not to a statements list. Only then are the known
    URLs tried, and failing everything we keep whatever page is open so you
    can navigate there by hand and the tool still reads it.
    """
    dismiss_timeout(page)
    if on_documents_page(page):
        return True
    if click_documents_nav(page):
        log.info("documents area reached at %s", where_it_leads(page.url))
        return True
    for url in DOCUMENT_URL_CANDIDATES:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            dismiss_timeout(page)
            if looks_signed_out(page):
                return False
            try:
                page.wait_for_selector(FALLBACK["page_ready"], timeout=12000)
            except Exception:
                pass
            if on_documents_page(page):
                log.info("documents area reached at %s", where_it_leads(page.url))
                return True
        except Exception as e:
            log.info("documents URL %s failed: %s", where_it_leads(url), error_kind(e))
    return on_documents_page(page)


def ensure_statements(page) -> bool:
    """Reuse the signed-in tab and make sure a statements list is showing.

    Chase's portal is a single-page app; if the session is held in memory a
    hard goto can bounce you out, so try the current page FIRST and only
    navigate when nothing statement-like is rendered.
    """
    dismiss_timeout(page)
    if on_documents_page(page):
        return True
    return goto_documents(page)


def scroll_full_page(page, rounds: int = 6, delay_ms: int = 700) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(delay_ms)
        page.keyboard.press("End")
        page.wait_for_timeout(delay_ms)
    except Exception:
        pass


def expand_all(page) -> None:
    """Click only SAFE 'show more / load more / view all' controls."""
    for _ in range(25):
        clicked = False
        try:
            btn = page.get_by_role("button", name=re.compile(
                r"(show more|load more|view more|see more|view all|older|"
                r"more\s+statements|previous\s+statements)", re.I))
            if btn.count() > 0 and btn.first.is_visible():
                label = btn.first.inner_text(timeout=1000) or ""
                if not FORBIDDEN_CONTROL_RE.search(label):
                    btn.first.click()
                    page.wait_for_timeout(1500)
                    clicked = True
        except Exception:
            pass
        if not clicked:
            break


def next_page(page) -> bool:
    """One page forward, through a control that says it pages forward.

    Judged by an allowlist in the core rather than by FORBIDDEN_CONTROL_RE,
    because that blocklist refuses the word "next". Correctly, since "Next"
    is also what a wizard's commit button says, and fatally here, because it
    meant this could never page forward at all and the run reported success
    having seen only the first page.
    """
    return _click_next_page(page, FALLBACK["next_page"])


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "doc"


# ---------------------------------------------------------------------------
# Row scraping
#
# Generic on purpose until the live DOM is probed: any row carrying a date AND
# a control that looks like "view / download / PDF" is a statement row. Once
# --diagnose shows the real markup, tighten _ROW_JS to Chase's actual
# testids/classes so unrelated rows can never be picked up.
# ---------------------------------------------------------------------------
_ROW_JS = r"""(downloadButtonPattern) => {
  const DATE_DOWNLOAD = new RegExp(downloadButtonPattern, 'i');
  const DATE_RE = /(\d{1,2}\/\d{1,2}\/\d{4})|((Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})|((Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})/i;
  const CTRL = "a[href$='.pdf'], a[download], a[aria-label], button[aria-label], a, button";
  const SAFE = /(download|view|open|save|print|pdf|statement|document|1099|1098|5498|tax)/i;
  const rows = new Set();
  for (const sel of ['table tr', "[role='row']", "li", "[class*='statement']", "[class*='document']"]) {
    for (const el of document.querySelectorAll(sel)) rows.add(el);
  }
  const out = [];
  for (const el of rows) {
    // skip containers that hold other candidate rows (keep the innermost)
    if (el.querySelector("table tr, [role='row']")) continue;
    const text = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!text || text.length > 400) continue;
    const m = text.match(DATE_RE);
    if (!m) continue;
    let ctrl = null;
    for (const c of el.querySelectorAll(CTRL)) {
      // Date-only controls require the card binding used by _statement_buttons.
      if (c.tagName === 'BUTTON' && DATE_DOWNLOAD.test(c.getAttribute('aria-label') || '')) continue;
      const label = ((c.innerText || '') + ' ' + (c.getAttribute('aria-label') || '') +
                     ' ' + (c.getAttribute('href') || '')).trim();
      if (SAFE.test(label)) { ctrl = { label: label.slice(0, 80),
                                       href: c.getAttribute('href') || '',
                                       tag: c.tagName.toLowerCase() }; break; }
    }
    if (!ctrl) continue;
    out.push({ date_text: m[0], text: text.slice(0, 300),
               title: text.replace(m[0], '').replace(/\s+/g, ' ').trim().slice(0, 120),
               ctrl_label: ctrl.label, href: ctrl.href, tag: ctrl.tag });
  }
  return out;
}"""


_DOCUMENT_MENU_RE = re.compile(r"\bopens document menu\b", re.I)

# What passed_over names when the page's text reading met a row whose only
# control opens a menu. Its statement is on the list and is not taken here,
# so the list is not whole.
DOCUMENT_MENU = "document menu"


def is_document_menu_row(title: str) -> bool:
    """True for a row read from the page whose only control opens a menu of
    ways to take the document. No row control of this app's is a press on
    such a menu (row_label_re), so the row can never be taken here. Chase
    draws them on a business account's documents, which Chase Business
    takes from that menu."""
    return isinstance(title, str) and bool(_DOCUMENT_MENU_RE.search(title))


def collect_documents(page) -> List[RawDoc]:
    """Rows currently rendered. Used by --diagnose (and as the generic
    fallback inside chase_collect)."""
    docs: List[RawDoc] = []
    seen = set()
    try:
        rows = page.evaluate(_ROW_JS, DOWNLOAD_BUTTON_RE.pattern)
    except Exception as e:
        log.info("row scrape failed: %s", error_kind(e))
        rows = []
    for i, r in enumerate(rows):
        title = _html.unescape(r.get("title", "")).strip() or "Statement"
        date_text = r.get("date_text", "")
        # Two of the three statements on a date are described IDENTICALLY, so
        # de-duplicating on (title, date) silently threw one away - 24 real
        # rows collapsed to 16. Position is part of the identity here.
        key = (title, date_text, i)
        if key in seen:
            continue
        seen.add(key)
        docs.append(RawDoc(title=title[:200], date_text=date_text,
                           href=r.get("href", ""), text=r.get("text", ""),
                           row_index=i))
    return docs


# ---------------------------------------------------------------------------
# Account + period selectors
#
# SAFETY: a dropdown is a control too. Chase's dashboard carries a money-TRANSFER
# widget whose first <select> is an account list (id/allytmfn "fromAccount") -
# indistinguishable from a statements account picker by its options alone. The
# 2026-08-18 probe found exactly that and tried to set it. Selecting an option
# in a transfer form is not read-only behavior even when nothing is submitted,
# so every <select> is identity-checked before it is read OR written.
# ---------------------------------------------------------------------------
_ACCOUNT_HINT_RE = re.compile(
    r"(checking|savings|money\s*market|\bcd\b|certificate|spending|"
    r"interest|account|x{2,}\d|\*{2,}\d|\.{3}\d{3,}|\d{4}\s*$)", re.I)

# A control belonging to a money-movement widget. Matched against the element's
# own identity (id/name/aria-label/placeholder/data-testid/allytmfn) AND its
# enclosing form/section, so a picker inside a transfer card is refused even
# when its own attributes look innocent.
# The guard that decides whether a control may be touched now lives in
# paperpull_core.controls, so every app inherits it instead of keeping its own
# copy. Two apps kept their own, and only the third one written considered
# that a control might belong to a sign-in form rather than a money widget.
#
# What stays here is this provider's own vocabulary, in FORBIDDEN_CONTROL_RE
# above. The names below are re-exported because the tests and the rest of
# this module refer to them.
MONEY_CONTROL_RE = _controls.MONEY_CONTROL_RE
AUTH_CONTROL_RE = _controls.AUTH_CONTROL_RE
control_identity = _controls.control_identity


def is_forbidden_control_context(identity: str) -> bool:
    """This provider's controls, judged by the shared rules."""
    return _controls.is_forbidden_context(identity, FORBIDDEN_CONTROL_RE)


def is_money_control(identity: str) -> bool:
    """Kept for callers that only ask the narrower question. Still fails
    closed, and still refuses anything the full check would refuse."""
    return is_forbidden_control_context(identity)


def _safe_selects(page, limit: int = 12):
    return _controls.safe_selects(page, FORBIDDEN_CONTROL_RE,
                                  signed_out=looks_signed_out, limit=limit)


def describe_selects(page, limit: int = 12):
    return _controls.describe_selects(page, FORBIDDEN_CONTROL_RE, limit=limit)


# The options of a dropdown that can be chosen. A turned off one cannot be,
# and choosing it waited out its time and was taken for an account or a
# year that would not take.
_ENABLED_OPTION = "option:not([disabled])"


class Listed(list):
    """The documents a walk of the list read. passed_over names each part
    of the list a picker offered and the walk could not read through,
    "year picker", "card" or "account picker", and DOCUMENT_MENU for a row
    whose only control opens a menu, so the list is not whole however much
    was read. proven_empty names each (card, year) Chase's own list answer
    proved has no statement (read_card_rows)."""
    passed_over: tuple = ()
    proven_empty: tuple = ()


def _listed(items, passed_over=()) -> Listed:
    out = Listed(items)
    out.passed_over = tuple(sorted(set(passed_over)))
    return out


def account_select(page):
    """Return (locator, [labels]) for a <select> that lists accounts, or
    (None, []). Money-movement pickers are refused outright."""
    for s, _identity in _safe_selects(page):
        try:
            opts = [o.strip() for o in s.locator(_ENABLED_OPTION).all_inner_texts()]
        except Exception:
            continue
        accts = [o for o in opts if o and _ACCOUNT_HINT_RE.search(o)
                 and not re.fullmatch(r"20\d{2}", o)]
        if accts:
            return s, accts
    return None, []


def year_select(page):
    """A <select> whose options are years (statement archives are usually
    split by year). Returns (locator, [years]) or (None, [])."""
    for s, _identity in _safe_selects(page):
        try:
            opts = [o.strip() for o in s.locator(_ENABLED_OPTION).all_inner_texts()]
        except Exception:
            continue
        years = [o for o in opts if re.fullmatch(r"20\d{2}", o)]
        if years:
            return s, years
    return None, []


def _select_option(page, sel, label: str) -> bool:
    """Set a dropdown - but never one attached to a money-movement widget.

    Re-checked here as well as in _safe_selects: this is the only function
    that writes to a control, so it must be safe on its own terms no matter
    which caller reached it.
    """
    identity = control_identity(sel)
    if is_money_control(identity):
        log.warning("REFUSED to set a money-movement control: %s", shape_label(identity[:160]))
        return False
    if FORBIDDEN_CONTROL_RE.search(label or ""):
        log.warning("REFUSED option %r - matches the forbidden list", shape_label(label))
        return False
    try:
        sel.select_option(label=label, timeout=8000)
        page.wait_for_timeout(2500)
        dismiss_timeout(page)
        return True
    except Exception as e:
        log.info("could not select %r: %s", shape_label(label), error_kind(e))
        return False


def chase_collect(page) -> Listed:
    """Every statement Chase still has: a list of {account, date, title}.

    Walks the account dropdown (if there is one) and, within each account,
    every year in the period dropdown - so the full history is captured, not
    just the default view.

    This is the DOM fallback. chase_collect_via_api is tried first; this runs
    only if the API answered nothing (a redesign, or a locked-down session).

    A year or an account whose choice did not take was not read, and is
    named in passed_over, where it used to be passed over and the list
    noted whole without it. One the guard refuses is never chosen. A row
    whose only control opens a menu is not listed, and passed_over names
    DOCUMENT_MENU, since its statement is on the list and is not taken.
    """
    docs: List[dict] = []
    seen = set()
    passed_over = set()

    def grab(acct: str):
        expand_all(page)
        scroll_full_page(page, rounds=3)
        for r in collect_documents(page):
            date, _ = parse_period_date(r.date_text or r.text)
            if not date:
                continue
            if is_document_menu_row(r.title):
                # Its statement is on the list and this app never presses
                # the menu, so the list read here is not the whole list.
                log.info("passing over a row whose only control opens a menu")
                passed_over.add(DOCUMENT_MENU)
                continue
            key = (acct, date, r.title)
            if key in seen:
                continue
            seen.add(key)
            docs.append({"account": acct, "date": date,
                         "title": r.title or "Statement"})

    def walk_years(acct: str):
        sel, years = year_select(page)
        if sel is not None and years:
            for y in years:
                if _select_option(page, sel, y):
                    grab(acct)
                else:
                    passed_over.add("year picker")
        else:
            grab(acct)
            # no year dropdown: try pagination instead
            for _ in range(30):
                if not next_page(page):
                    break
                grab(acct)

    acct_sel, accounts = account_select(page)
    if acct_sel is not None and accounts:
        for a in accounts:
            if FORBIDDEN_CONTROL_RE.search(a):
                # Never chosen (_select_option), and no account whose
                # statements are listed.
                log.info("refusing account option %r", shape_label(a[:60]))
                continue
            if not _select_option(page, acct_sel, a):
                passed_over.add("account picker")
                continue
            walk_years(re.sub(r"\s+", " ", a).strip())
    else:
        walk_years("")
    return _listed(docs, passed_over)


# ---------------------------------------------------------------------------
# Download
#
# Three mechanisms are tried in order, because which one Chase uses is the key
# unknown until the live probe: a real browser download event, a blob/PDF tab,
# and a direct PDF href fetched from the page context (which carries the
# session cookies). Whichever wins, the bytes are checked for %PDF- before the
# file is written.
# ---------------------------------------------------------------------------


def _write_if_pdf(data: bytes, out_path: Path) -> bool:
    if not data or b"%PDF-" not in data[:1024]:
        return False
    shared_folder.write_bytes(out_path, data)
    return True


_MONTHS_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def row_label_re(date: str, account: str, action: str = "Saves document"):
    """Match one row's control by its accessible name.

    Chase names these fully - "Aug 09, 2026 Statement SAPPHIRE RESERVE
    (...1234) Saves document" - so a row is identified by date AND card AND
    action, with nothing left to position or inference. Two rows cannot be
    confused the way Ally's identically-labeled statements could.
    """
    month = _MONTHS_ABBR[int(date[5:7]) - 1]
    day = date[8:10]
    day_pat = f"0?{int(day)}"                      # "Aug 9" or "Aug 09"
    # "Opens document menu" names a control that only shows a menu. Pressed
    # as the row's document it fires no download, and the press lands
    # wherever the menu puts it.
    return re.compile(rf"{month}\s+{day_pat},\s*{date[:4]}.*"
                      rf"{escape_for_locator(account)}.*{escape_for_locator(action)}(?!\s+menu)",
                      re.I | re.S)


def chase_download(page, ctx, account: str, date: str, out_path,
                   occurrence: int = 0, document_id: str = "",
                   title: str = "") -> bool:
    """Download one document: right year, right card, right row.

    Chase only renders a card's rows while its accordion is open and the year
    picker is on that document's year, so both are set first - through the
    page's own controls.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dismiss_timeout(page)
    if not ensure_statements(page):
        log.info("documents page not available for %r %s", shape_label(account), date)
        return False

    year_selected = select_year(page, date[:4])
    if account and not expand_only_card(page, account):
        log.info("could not open the card %r", shape_label(account[:40]))
        return False
    if (year_selected and account
            and _statements_path(page.url or "").startswith(PERSONAL_STATEMENTS_PATH)):
        _wait_for_personal_card_rows(page, account, date[:4])

    # Which document Chase actually serves, so the file can be checked against
    # the one that was asked for rather than trusted.
    served: List[str] = []

    def _note(r):
        try:
            u = r.url
            if document_id and document_id in u:
                served.append(document_id)
            m = re.search(r"documentId=([\w-]{8,})", u)
            if m:
                served.append(m.group(1))
        except Exception:
            pass

    page.on("response", _note)
    try:
        if year_selected:
            ok = _click_row_and_capture(page, ctx, account, date, out_path, title=title)
        else:
            ok = _click_row_and_capture(page, ctx, account, date, out_path, allow_legacy=False)
    finally:
        try:
            page.remove_listener("response", _note)
        except Exception:
            pass

    if not ok:
        return False
    if document_id and served and document_id not in served:
        log.warning("MISMATCH: wanted %s, Chase served %s - discarding",
                    document_id[-8:], ", ".join(s[-8:] for s in served[:3]))
        try:
            shared_folder.remove_unkept(out_path, missing_ok=True)
        except Exception:
            pass
        return False
    return True


def _row_reads_as(handle, account: str, title: str) -> bool:
    """The older route's row link reads as this card's row of this title."""
    try:
        m = ROW_NAME_RE.search(" ".join((handle.inner_text() or "").split()))
    except Exception:
        return False
    return (bool(m) and " ".join(m.group("card").split()) == account
            and ((m.group("type") or "").strip() or "Statement") == title)


def _click_row_and_capture(page, ctx, account: str, date: str,
                           out_path: Path, *, allow_legacy=True, title: str = "") -> bool:
    """Click this row's save control and keep whatever PDF it produces.

    On the older route two rows of one card and date (a statement and a
    corrected one) both match the date and card. The row is then the one
    whose type and card read as Discover read them (ROW_NAME_RE), and with
    none or more than one such row nothing is pressed (review of #232)."""
    buttons, _ = _statement_buttons(page)
    matches = buttons.get((account, date), [])
    if len(matches) > 1:
        log.info("multiple download buttons match %s on %s", shape_label(account), date)
        return False
    control = matches[0] if matches else None
    # The new button identifies its full date even when the picker is absent.
    # Keep the existing year requirement for the legacy path.
    for action in ("Saves document", "opens document") if allow_legacy and control is None else ():
        try:
            loc = page.get_by_role("link", name=row_label_re(date, account, action))
            links = loc.element_handles()
            if len(links) > 1 and title:
                links = [h for h in links if _row_reads_as(h, account, title)]
            if len(links) > 1:
                log.info("multiple document links match %s on %s", shape_label(account), date)
                return False
            if links:
                label = " ".join((links[0].inner_text() or "").split())
                if not is_safe_row_control(label or action):
                    log.info("row control %r did not clear the guard", shape_label(label[:60]))
                    continue
                control = links[0]
                break
        except Exception as e:
            log.info("row lookup failed (%s): %s", action, error_kind(e))
    if control is None:
        log.info("no row for %s on %s", shape_label(account[:40]), date)
        return False

    before = {id(p) for p in ctx.pages}
    try:
        try:
            with page.expect_download(timeout=25000) as dl:
                control.click(timeout=5000)
            intake.save_download_as(dl.value, out_path)
            # A tax form that comes as a ZIP holding its PDF is kept for the
            # docs module, which opens it.
            if out_path.exists() and _is_document(out_path.read_bytes()[:5], zip_ok=True):
                log.info("captured via download event")
                return True
        except Exception as e:
            log.info("no download event for %s %s (%s); trying tab capture",
                     shape_label(account[:30]), date, error_kind(e))

        new_page = None
        for _ in range(30):
            page.wait_for_timeout(500)
            dismiss_timeout(page)
            for p in ctx.pages:
                if id(p) not in before and not p.is_closed():
                    new_page = p
                    break
            if new_page:
                break
        if new_page is None:
            log.info("nothing opened for %s %s", shape_label(account[:30]), date)
            return False

        ok = False
        try:
            new_page.wait_for_load_state("domcontentloaded", timeout=20000)
            url = new_page.url or ""
            # The tab a click opened could be anywhere. This fetch carries the
            # signed-in session, so the address is host-checked first. A blob: URL
            # is minted by the page itself and has no host to check.
            if not url.startswith("blob:") and not is_safe_url(url):
                log.error("refusing to fetch a document from outside Chase, at %s", where_it_leads(url))
                return False
            b64 = _fetch_as_b64(page, url) if url.startswith("blob:") \
                else _fetch_as_b64(new_page, url)
            if b64:
                ok = _write_if_pdf(intake.decode(b64), out_path)
                if ok:
                    log.info("captured via new tab (%s)", where_it_leads(url))
        except Exception as e:
            log.info("tab capture failed for %s %s: %s", shape_label(account[:30]), date, error_kind(e))
        return ok
    finally:
        # However the press ended. The refusal above returned before the tab
        # was closed, so a tab off Chase stayed open in the person's browser,
        # and only the one tab read was ever closed, so a second tab from the
        # same press stayed open too.
        _close_tabs_opened_since(ctx, before)


def _close_tabs_opened_since(ctx, before) -> None:
    """Close every tab that was not open before the press, `before` holding
    the ids of those that were. The tab read, a tab refused for its address
    and a tab never looked at are closed alike, and nothing on any of them
    is read. Nothing here raises."""
    try:
        tabs = list(ctx.pages)
    except Exception:
        return
    for tab in tabs:
        if id(tab) in before:
            continue
        try:
            if not tab.is_closed():
                close_tab(tab)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Probe: what JSON does the SPA call?
#
# Several PaperPull apps (USAA, Navy Federal's document center) turned out to
# be far more reliable read through the provider's own JSON API than scraped
# from the DOM. This records candidate endpoints during --diagnose so we can
# see whether Chase offers one. It only listens; it issues no requests.
# ---------------------------------------------------------------------------

_DIGITS_RE = re.compile(r"\d{4,}")


def _redact(value):
    """Mask long digit runs (account/document numbers) but keep the shape."""
    if isinstance(value, str):
        return _DIGITS_RE.sub(lambda m: m.group(0)[:2] + "…" + m.group(0)[-2:], value)
    return value


DOCREF_API_RE = re.compile(r"/svc/rr/documents/.*/docref/list", re.I)


def probe_statements_api(page) -> dict:
    """Capture the RAW document records Chase sends and report their fields.

    Why this exists: a truncated sample of one response is not enough to
    design against. This opens each card once on the year the picker is
    already showing, captures every docref/list reply the page makes for
    itself, dumps the field names with a redacted sample of each, and reports
    the rows the page shows for the same cards - so a change in either can be
    seen before any code depends on it.

    Read-only: it listens to the page's own traffic and drives only the card
    accordions.
    """
    raw: List[dict] = []
    rows: List[dict] = []

    def on_resp(r):
        try:
            if not DOCREF_API_RE.search(r.url):
                return
            refs = (whole_json(r.json()) or {}).get("idaldocRefs")
            if isinstance(refs, list):
                raw.extend(x for x in refs if isinstance(x, dict))
        except Exception:
            pass

    page.on("response", on_resp)
    try:
        ensure_statements(page)
        page.wait_for_timeout(1500)
        for _el, label in card_accordions(page):
            rows.extend(read_card_rows(page, label))
            collapse_all_cards(page)
    except Exception as e:
        log.info("probe_statements_api: %s", error_kind(e))
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass

    keys: dict = {}
    for rec in raw:
        for k, v in rec.items():
            info = keys.setdefault(k, {"present": 0, "empty": 0, "distinct": set()})
            info["present"] += 1
            if v in ("", None, [], {}):
                info["empty"] += 1
            elif len(info["distinct"]) < 12:
                info["distinct"].add(str(_redact(v))[:60])

    by_card: dict = {}
    for r in rows:
        by_card[r["account"]] = by_card.get(r["account"], 0) + 1

    return {
        "api_records": len(raw),
        "fields": {k: {"present": v["present"], "empty": v["empty"],
                       "distinct_sample": sorted(v["distinct"])[:12]}
                   for k, v in sorted(keys.items())},
        "rows_shown": len(rows),
        "rows_per_card": {_redact(k): v for k, v in sorted(by_card.items())},
        "note": "api_records and rows_shown should agree for the year the "
                "picker is showing; discovery files documents by ROW.",
    }


def probe_api(page, seconds: int = 25) -> List[dict]:
    """Watch the SPA's JSON traffic while the statements area loads, and
    report endpoints whose payload looks like a document list."""
    hits: List[dict] = []

    def on_resp(r):
        try:
            ct = (r.headers.get("content-type", "") or "").lower()
            if "json" not in ct:
                return
            body = r.text()
            if len(body) > 400000:
                body = body[:400000]
            low = body.lower()
            if not any(k in low for k in ("statement", "document", "pdf", "taxform")):
                return
            data = whole_json(json.loads(body))
            keys = list(data.keys())[:20] if isinstance(data, dict) else ["<list>"]
            hits.append({"url": r.url.split("?")[0], "status": r.status,
                         "top_keys": keys, "sample": body[:600]})
        except Exception:
            pass

    page.on("response", on_resp)
    try:
        ensure_statements(page)
        page.wait_for_timeout(3000)
        expand_all(page)
        scroll_full_page(page, rounds=4)
        acct_sel, accounts = account_select(page)
        if acct_sel is not None:
            for a in accounts[:3]:
                _select_option(page, acct_sel, a)
        sel, years = year_select(page)
        if sel is not None:
            for y in years[:3]:
                _select_option(page, sel, y)
        page.wait_for_timeout(int(seconds * 100))
    except Exception as e:
        log.info("probe_api: %s", error_kind(e))
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass

    # de-duplicate by endpoint, keep the first sample of each
    out, seen = [], set()
    for h in hits:
        if h["url"] in seen:
            continue
        seen.add(h["url"])
        out.append(h)
    return out


# ===========================================================================
# Discovery: the document center, driven exactly as a person drives it
#
# Confirmed live 2026-08-18. The page is one accordion per card. Expanding one
# makes the SPA call
#     POST /svc/rr/documents/secure/idal/v2/docref/list
#          accountFilter=<that card's id>&dateFilter.idalDateFilterType=<X>
# The reply carries no account field, and this app does not need it: documents
# are attributed from the ROW (see read_card_rows), never from the reply.
#
# The year comes from the page's "View:" picker. Selecting a year makes the
# SPA send idalDateFilterType=CURRENT_YEAR / CURRENT_YEAR_MINUS_1 / ... We
# drive the picker and let Chase compose that value; this app never
# synthesizes a filter the UI would not have sent.
# ===========================================================================
# "FREEDOM (...5678)" - a card accordion header
CARD_RE = re.compile(r"\(\s*\.{2,}\s*\d{4}\s*\)")
YEAR_PICKER_SEL = "input[id*='filterstyledselect']"
_YEAR_RE = re.compile(r"^\s*20\d{2}\s*$")
_YEAR_OPTION_RE = re.compile(r"^\s*(20\d{2})(?:\s+\1)?\s*$")
_PERSONAL_YEAR_BUTTON = "button[type='button'][aria-haspopup='listbox']:visible"


# A card's NAME is not an action. Chase sells "SOUTHWEST RAPID REWARDS PLUS",
# "AMAZON PRIME REWARDS" and "IHG ONE REWARDS PREMIER", and the general
# blocklist refuses "rewards" because "Redeem rewards" is a real control on a
# card page. Judging the card HEADER by that list silently skipped every such
# card and every statement it held, leaving one info line behind while the run
# still reported success.
#
# So a card-shaped label is judged on ACTION VERBS instead. "Pay card" and
# "Activate card" stay refused because they carry a verb, and they never had a
# (...1234) suffix to look like a card in the first place.
CARD_ACTION_RE = re.compile(
    r"\bpay\b|\bpayment\b|transfer|redeem|activat|\block\b|unlock|replace|"
    r"dispute|\bclose\b|appl(y|ies|ied|ication)\b|request|increase|advance|"
    r"authorized\s+user|set\s+up|\bchang(e|es|ed|ing)\b|\bupdat(e|es|ed|ing)\b|"
    r"\bmanage\b|autopay|auto-?pay|zelle|\bwire\b|deposit|withdraw|\bsend\b|"
    r"enroll|\bopen\b|\bcancel\b|\bsettings?\b|\bpreferences?\b",
    re.I)


def is_safe_row_control(label: str) -> bool:
    """A statement ROW's link, whose accessible name embeds the card name.

    Same reasoning as is_card_control. The row reads "Aug 09, 2026 Statement
    SOUTHWEST RAPID REWARDS PLUS (...1234) Saves document", so the general
    blocklist refused it for the word in the card's name. It must still name a
    document action and carry no action verb.
    """
    label = (label or "").strip()
    if not label:
        return False
    if CARD_ACTION_RE.search(label):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(label))


def is_card_control(label: str) -> bool:
    """A card accordion header may be expanded, though it is not a document
    control.

    This is a deliberate, narrow exception to SAFE_DOC_CONTROL_RE: the header
    reads "FREEDOM (...5678)", which names no document action, so the document
    allowlist would refuse it and the app could never see past the first card.
    It must still look like a card AND clear the forbidden list, so a control
    that merely mentions a card ("Pay card", "Activate card") stays refused.
    """
    label = (label or "").strip()
    if not label or not CARD_RE.search(label):
        return False
    return not CARD_ACTION_RE.search(label)


def card_accordions(page) -> List[Tuple[object, str]]:
    """(header, label) for each card accordion on the documents page."""
    out: List[Tuple[object, str]] = []
    try:
        loc = page.get_by_role("button", name=CARD_RE)
        n = min(loc.count(), 20)
    except Exception:
        return out
    for i in range(n):
        el = loc.nth(i)
        try:
            label = " ".join((el.inner_text(timeout=1000) or "").split())
        except Exception:
            continue
        if is_card_control(label):
            out.append((el, label))
        elif label:
            log.info("refusing accordion control %r", shape_label(label[:60]))
    return out


def collapse_all_cards(page) -> None:
    """Close every card accordion."""
    for el, name in card_accordions(page):
        try:
            if (el.get_attribute("aria-expanded") or "").lower() == "true":
                el.click()
                page.wait_for_timeout(400)
        except Exception as e:
            log.info("could not collapse %r: %s", shape_label(name[:40]), error_kind(e))


def expand_only_card(page, label: str, why: Optional[dict] = None) -> bool:
    """Expand this card's accordion, with every other one closed.

    The card is ALWAYS collapsed first if it is already open. Chase fetches a
    card's documents when its accordion opens, so a card that happens to be
    expanded already never fetches anything - and a discovery run that only
    listens would record nothing for it. That is not an empty card, it is a
    missing one: the first live run captured five of six cards this way, and
    the sixth was simply the one the page had open.

    `why` gets "would not open" when the card's accordion is on the page and
    pressing it raised. A card with no accordion on the page is not that,
    since a year's view may not draw a card that did not exist that year.
    """
    for el, name in card_accordions(page):
        if name != label:
            continue
        try:
            if (el.get_attribute("aria-expanded") or "").lower() == "true":
                el.click()                      # close, so opening re-fetches
                page.wait_for_timeout(600)
            el.click()
            page.wait_for_timeout(2500)
            return True
        except Exception as e:
            log.info("could not expand %r: %s", shape_label(name[:40]), error_kind(e))
            if why is not None:
                why["why"] = "would not open"
            return False
    return False


def _personal_year_picker(page):
    if not _statements_path(page.url or "").startswith(PERSONAL_STATEMENTS_PATH):
        return None, None
    # One year filter in the statement table's action bar, shared by all cards.
    year_button = page.locator(_PERSONAL_YEAR_BUTTON).filter(has_text=_YEAR_RE)
    host = page.locator("mds-data-table-action-bar mds-select:visible").filter(has=year_button)
    if host.count() != 1:
        return None, None
    picker = host.locator(_PERSONAL_YEAR_BUTTON).filter(has_text=_YEAR_RE)
    if picker.count() != 1 or picker.evaluate("button => Boolean(button.form)", timeout=3000):
        return None, None
    if not is_safe_control(picker.inner_text(timeout=3000), allowed=_YEAR_RE):
        return None, None
    return host, picker


@contextmanager
def _personal_year_menu(host, picker):
    try:
        if picker.get_attribute("aria-expanded", timeout=5000) == "false":
            picker.click(timeout=5000)
        options = host.get_by_role("option", name=_YEAR_OPTION_RE)
        options.first.wait_for(timeout=5000)
        yield options
    finally:
        if picker.get_attribute("aria-expanded", timeout=5000) == "true":
            picker.press("Escape", timeout=5000)


def year_options(page) -> List[str]:
    """Read the available years from the personal or legacy statement picker."""
    try:
        host, picker = _personal_year_picker(page)
        if picker is not None:
            with _personal_year_menu(host, picker) as options:
                captions = options.evaluate_all(
                    "els => els.map(el => el.getAttribute('aria-label') || el.innerText || '')")
                years = {match.group() for caption in captions
                         if (match := re.search(r"\b20\d{2}\b", caption))}
                return sorted(years, reverse=True)

        inp = page.locator(YEAR_PICKER_SEL).first
        if inp.count() == 0:
            return []
        label = inp.get_attribute("aria-label") or "View:"
        if not is_safe_control(label):
            log.info("year picker %r did not clear the guard", shape_label(label))
            return []
        inp.click()
        page.wait_for_timeout(1200)
        years = page.evaluate("""() => {
            const s = new Set();
            for (const el of document.querySelectorAll('[role="option"], li, span')) {
                const t = (el.innerText || '').trim();
                if (/^20\\d{2}$/.test(t)) s.add(t);
            }
            return [...s];
        }""")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        return sorted(years, reverse=True)
    except Exception as e:
        log.info("year options failed: %s", error_kind(e))
        return []


def select_year(page, year: str, why: Optional[dict] = None) -> bool:
    """Pick a year in the "View:" picker, the way a person would.

    `why` gets "not offered" when the opened picker lists no option for the
    year. year_options reads the years from the whole page while the picker
    is open, so such a year may be one printed beside it, which no run
    could choose, where a year the picker lists and would not take is a
    year of the list not read."""
    try:
        host, picker = _personal_year_picker(page)
        if picker is not None:
            if not is_safe_control(year, allowed=_YEAR_RE):
                return False
            chosen = picker.filter(has_text=re.compile(rf"^\s*{year}\s*$"))
            if chosen.count() == 1:
                return True
            with _personal_year_menu(host, picker):
                option = host.get_by_role("option", name=re.compile(rf"^\s*{year}(?:\s+{year})?\s*$"))
                if option.count() != 1:
                    log.info("Chase year %s has no unique picker option", year)
                    return False
                option.click(timeout=5000)
                chosen.wait_for(timeout=5000)
            # The button label changes before Chase redraws the card tables.
            page.wait_for_timeout(3500)
            return True

        inp = page.locator(YEAR_PICKER_SEL).first
        if inp.count() == 0:
            return False
        if (inp.get_attribute("value") or "").strip() == str(year):
            return True
        inp.click()
        page.wait_for_timeout(1000)
        # The accessible name is not just the year: the last option reads
        # "2019, you've reached the end of the list" and the current one
        # "2020, current selection". Anchor the start only, or the oldest
        # year is never selectable and is silently reported as not offered.
        opt = page.get_by_role("option", name=re.compile(rf"^\s*{year}\b"))
        if opt.count() == 0:
            page.keyboard.press("Escape")
            log.info("year %s not offered", year)
            if why is not None:
                why["why"] = "not offered"
            return False
        opt.first.click()
        page.wait_for_timeout(3500)
        dismiss_timeout(page)
        return True
    except Exception as e:
        log.info("could not select year %s: %s", year, error_kind(e))
        return False


# A row's accessible name, e.g.
#   "Aug 09, 2026 Statement SAPPHIRE RESERVE (...1234) Saves document"
ROW_NAME_RE = re.compile(
    r"(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+"
    r"(?P<day>\d{1,2}),\s*(?P<year>20\d{2})\s+"
    r"(?P<type>.*?)\s+(?P<card>[A-Z0-9][^()]*\(\s*\.{2,}\s*\d{4}\s*\))",
    re.I)

DOWNLOAD_BUTTON_RE = re.compile(
    r"^\s*([A-Za-z]{3,9}\.?\s+\d{1,2},\s*20\d{2})\s+Download\s*$", re.I)
_PERSONAL_ROWS_TIMEOUT_MS = 10000
# How long Chase's empty answer for the card and year must hold, with no row
# drawn, before the row wait ends on it (#256, after 0.74.0). A second
# request of the same look, or rows still drawing, shows in that time.
_EMPTY_ANSWER_SETTLE_MS = 2500

# Follow the rendered relationships, including slotted tables and open shadow
# roots. Prefer a card header's explicit panel reference. For an older
# accordion without that reference, require one expanded card in the closest
# shared section. A page-level, shared or ownerless table cannot establish
# which card a date-only button belongs to.
_BUTTON_OWNERS = r"""({buttons, headers}) => {
  const ancestors = el => {
    const nodes = [];
    for (; el && !el.matches('main, [role="main"], body, html');
         el = el.assignedSlot || el.parentElement || el.getRootNode().host) {
      nodes.push(el);
    }
    return nodes;
  };
  const cardPaths = headers.map(ancestors);
  const cardNames = headers.map(h => (h.innerText || '').trim().replace(/\s+/g, ' '));
  const controlled = headers.map(h => (h.getAttribute('aria-controls') || '').split(/\s+/)
      .filter(Boolean).map(id => h.getRootNode().getElementById(id)).filter(Boolean));
  return buttons.map(button => {
    const path = ancestors(button);
    if (!button.isConnected || button.disabled || button.type === 'reset' ||
        (button.form && button.type !== 'button') ||
        !path.some(el => el.matches('tr')) || !path.some(el => el.matches('table'))) {
      return null;
    }
    const item = path.find(el => el.matches('mds-accordion-item'));
    let owners;
    if (item) {
      owners = headers.flatMap((_, i) => cardPaths[i].includes(item) ? [i] : []);
      if (owners.length !== 1 || headers[owners[0]].getAttribute('aria-expanded') !== 'true')
        return null;
    } else {
      owners = headers.flatMap((_, i) => controlled[i].some(el => path.includes(el)) ? [i] : []);
    }
    if (!owners.length && !item) {
      for (const el of path) {
        owners = headers.flatMap((_, i) => cardPaths[i].includes(el) ? [i] : []);
        if (owners.length) break;
      }
      if (owners.length !== 1 || controlled[owners[0]].length ||
          headers[owners[0]].getAttribute('aria-expanded') !== 'true') return null;
    }
    if (owners.length !== 1 || headers[owners[0]].getAttribute('aria-expanded') === 'false')
      return null;
    const account = cardNames[owners[0]];
    if (cardNames.filter(name => name === account).length !== 1) return null;
    return {account, caption: button.getAttribute('aria-label') || ''};
  });
}"""


def _statement_buttons(page):
    """Index visible date-only buttons by their verified card and date."""
    try:
        return _bound_buttons(page)
    except Exception as exc:
        log.info("could not bind Chase download buttons: %s", error_kind(exc))
        return {}, True


def _bound_buttons(page):
    """_statement_buttons, raising when the page cannot be asked."""
    if not _statements_path(page.url or ""):
        return {}, False
    candidates = page.get_by_role("button", name=DOWNLOAD_BUTTON_RE).and_(
        page.locator("button[aria-label]")).element_handles()
    if not candidates:
        return {}, False
    headers = page.get_by_role("button", name=CARD_RE).element_handles()
    try:
        bindings = page.evaluate(_BUTTON_OWNERS, {"buttons": candidates, "headers": headers})
    finally:
        _let_go(headers)

    buttons = {}
    incomplete = False
    for candidate, binding in zip(candidates, bindings):
        account = binding["account"] if binding else ""
        caption = DOWNLOAD_BUTTON_RE.fullmatch(binding["caption"]) if binding else None
        date = parse_date(caption.group(1)) if caption else None
        if not date or not is_safe_control(binding["caption"]) or not is_card_control(account):
            incomplete = True
            continue
        buttons.setdefault((account, date), []).append(candidate)
    return buttons, incomplete


def _let_go(handles) -> None:
    """Drop element handles a look no longer needs, so a wait that polls
    does not pile them up in the page."""
    for handle in handles:
        try:
            handle.dispose()
        except Exception:
            pass


def _wait_for_personal_card_rows(page, account: str, year: str,
                                 answered=None, why: Optional[dict] = None) -> bool:
    """Wait for evidence that this card's table has reached the chosen year.

    The evidence is what the reading itself counts, a year-dated row that
    _statement_buttons binds to this card along the drawn relationships.
    Chase draws a card's table through slots, so the table can sit outside
    the card's accordion item in the document tree and inside it only on
    screen, where a locator under the item never finds it (#232, 0.70.0).

    With `answered`, a call saying whether Chase's own answer ties this
    look to the card and year with no document, the wait also ends, False
    and with `why` "answered", once that has held on every poll for
    _EMPTY_ANSWER_SETTLE_MS with no row drawn (#256). Rows are looked for
    first on every poll, so rows drawn still win. Whether the year is empty
    is decided by the caller, as after a timeout."""
    deadline = time.monotonic() + _PERSONAL_ROWS_TIMEOUT_MS / 1000
    heard = None
    try:
        while True:
            buttons, _unbound = _bound_buttons(page)
            found = any(card == account and date[:4] == year for card, date in buttons)
            _let_go([h for handles in buttons.values() for h in handles])
            if found:
                return True
            now = time.monotonic()
            if answered is not None and _answered_quietly(answered):
                heard = now if heard is None else heard
                if now - heard >= _EMPTY_ANSWER_SETTLE_MS / 1000:
                    if why is not None:
                        why["why"] = "answered"
                    return False
            else:
                heard = None
            if now >= deadline:
                raise TimeoutError("no row of the year was drawn")
            page.wait_for_timeout(250)
    except Exception as exc:
        log.info("no confirmed statement rows for %s in %s: %s",
                 shape_label(account), year, error_kind(exc))
        return False


def _answered_quietly(answered) -> bool:
    """answered(), with any error in it counted as no answer."""
    try:
        return bool(answered())
    except Exception:
        return False


# A control that would show more of a card's table, read and never pressed.
_PAGER_RE = re.compile(
    r"\bnext\s+page\b|^\s*next\s*$|^\s*(show|load|view|see)\s+(more|all)\b|"
    r"^\s*older\b|^\s*page\s+\d+\b", re.I)


# Which of els are drawn inside an accordion item that holds the given card
# header, following slots and open shadow roots as _BUTTON_OWNERS does. Every
# enclosing item counts, so a pager in an outer item holding the cards counts
# for each of them. Null for a header in no accordion item.
_IN_CARD = r"""({els, header}) => {
  const ancestors = el => {
    const nodes = [];
    for (; el; el = el.assignedSlot || el.parentElement || el.getRootNode().host) nodes.push(el);
    return nodes;
  };
  const items = ancestors(header).filter(el => el.matches('mds-accordion-item'));
  if (!items.length) return null;
  return els.map(el => ancestors(el).some(node => items.includes(node)));
}"""


def _card_table_pages(page, account: str) -> bool:
    """Whether this card's table shows a pager, so the rows on screen may be
    one page of the year (review of #232). A pager counts when it is drawn in
    the card's own item, slotted into it included, or in the action bar every
    card shares with the year button. A card that cannot be asked answers
    yes, so its list is not noted whole."""
    headers, pagers = [], []
    try:
        headers = page.get_by_role("button", name=account, exact=True).element_handles()
        if len(headers) != 1:
            return True
        pagers = (page.get_by_role("button", name=_PAGER_RE, disabled=False)
                  .or_(page.get_by_role("link", name=_PAGER_RE))
                  .or_(page.locator("mds-pagination, [role='navigation']"))).element_handles()
        if not pagers:
            return False
        inside = page.evaluate(_IN_CARD, {"els": pagers, "header": headers[0]})
        if inside is None:
            return True
        bar = page.locator("mds-data-table-action-bar")
        shared = (bar.get_by_role("button", name=_PAGER_RE, disabled=False)
                  .or_(bar.get_by_role("link", name=_PAGER_RE))
                  .or_(bar.locator("mds-pagination, [role='navigation']")))
        return any(inside) or shared.count() > 0
    except Exception as exc:
        log.info("could not look for a pager on %s: %s", shape_label(account), error_kind(exc))
        return True
    finally:
        _let_go(headers + pagers)


# A card year with no statement (#124, #256). Chase draws no row for it, and
# its docref/list answer for that card and year has status 200 and no
# document array. A table that has not drawn yet looks the same on screen,
# so only that answer tells the two apart, and only when it can be tied to
# the card and the year. The answer is listened to and never asked for, and
# the documents are still read from the rows alone.
_DOCREF_FILTER_RE = re.compile(r"CURRENT_YEAR(?:_MINUS_([0-9]{1,2}))?")
_DOCREF_DOCS = "idaldocRefs"
# The keys of an empty answer the 0.72.0 failure file showed. code is text,
# payeeId a number, paperless and up to two keys more each true or false.
_DOCREF_KNOWN = ("code", "payeeId", "paperless", _DOCREF_DOCS)
_DOCREF_MORE_FLAGS = 2


def _local_day() -> Tuple[int, int, int]:
    """Today's year, month and day on this computer's clock."""
    now = time.localtime()
    return now.tm_year, now.tm_mon, now.tm_mday


def _this_year() -> int:
    """The calendar year Chase's CURRENT_YEAR filter is taken to name."""
    return _local_day()[0]


def _filter_names_year(value: str, year: str, newest: str) -> bool:
    """Whether the page's own date filter names the year chosen.

    Which clock Chase's filter and its picker follow is not known. On the
    last and first day of a year this computer, the browser and Chase's
    server can each be in a different year, and an answer for the next
    year could stand for the year chosen, so no filter names a year then.
    On other days the picker's newest year must be this computer's year,
    as the Chase Business app reads it (filter_for), so the picker and the
    filter count from the same year."""
    _year, month, day = _local_day()
    if (month, day) in ((12, 31), (1, 1)):
        return False
    match = _DOCREF_FILTER_RE.fullmatch(value or "")
    if not match or not _YEAR_RE.match(year or "") or newest != str(_this_year()):
        return False
    return _this_year() - int(match.group(1) or 0) == int(year)


def _docref_count(body) -> Optional[int]:
    """How many documents an answer of the known shape holds, or None for
    any other shape, which this app does not know and never takes as
    proof."""
    if not isinstance(body, dict) or not isinstance(body.get("code"), str):
        return None
    payee = body.get("payeeId")
    if isinstance(payee, bool) or not isinstance(payee, (int, float)):
        return None
    if not isinstance(body.get("paperless"), bool):
        return None
    more = [v for k, v in body.items() if k not in _DOCREF_KNOWN]
    if len(more) > _DOCREF_MORE_FLAGS or not all(isinstance(v, bool) for v in more):
        return None
    docs = body.get(_DOCREF_DOCS, [])
    if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
        return None
    return len(docs)


def _impl(obj):
    return getattr(obj, "_impl_obj", obj)


def _one_card_or_none(path: str) -> bool:
    """Whether a statements route is the newer route alone or with one
    segment after it."""
    if not path.startswith(PERSONAL_STATEMENTS_PATH):
        return False
    rest = path[len(PERSONAL_STATEMENTS_PATH):]
    return rest == "" or (rest.startswith("/") and "/" not in rest[1:] and rest[1:] != "")


def _address_holds(before: str, after: str, card_id: str) -> bool:
    """Whether the page's address at the end of a look still stands for
    the look's one request, for the card its id names.

    Chase's newer route moves the address, when a card is pressed, to the
    same route ending in that card's id, the id the look's one request
    names (#256, measured live on 2026-12-06 in every look). So an address
    that ends in a card id must end in exactly that id, whether it moved
    in the look or not. An address with no card id must not have moved,
    as before. Any other address is a page that moved."""
    try:
        was, now = urlsplit(before or ""), urlsplit(after or "")
    except ValueError:
        return False
    if (was.scheme, was.netloc, was.path, was.query) != (now.scheme, now.netloc, now.path, now.query):
        return False
    was_route, _, was_query = was.fragment.partition("?")
    now_route, _, now_query = now.fragment.partition("?")
    if was_query or now_query or not card_id or "/" in card_id:
        return False
    old, new = _statements_path(before), _statements_path(after)
    if not (_one_card_or_none(old) and _one_card_or_none(new)):
        return False
    if new == PERSONAL_STATEMENTS_PATH:
        return old == new
    # The route's last part, after its last slash, is the card. Read as a
    # part of a path rather than as an ending, since it is not a host.
    _, slash, last = now_route.rpartition("/")
    return (slash == "/" and last == card_id
            and new == PERSONAL_STATEMENTS_PATH + "/" + card_id.lower())


class _DocrefLook:
    """The page's own docref/list traffic while one card is opened and its
    rows are waited for. It is listened to only, and every listener comes
    off when the look ends, however it ends."""

    def __init__(self, page):
        self.page = page
        self.requests: list = []
        self.responses: list = []
        self.finished: list = []
        self.left = False
        self.route = ""
        self.address = ""
        self._added: list = []

    def _on_request(self, request):
        try:
            if DOCREF_API_RE.search(request.url):
                self.requests.append(request)
        except Exception:
            self.left = True

    def _on_response(self, response):
        try:
            if DOCREF_API_RE.search(response.url):
                self.responses.append(response)
        except Exception:
            self.left = True

    def _on_finished(self, request):
        try:
            if DOCREF_API_RE.search(request.url):
                self.finished.append(request)
        except Exception:
            self.left = True

    def _on_left(self, *_args):
        self.left = True

    def __enter__(self):
        try:
            self.address = self.page.url or ""
            self.route = _statements_path(self.address)
            for event, handler in (("request", self._on_request),
                                   ("response", self._on_response),
                                   ("requestfinished", self._on_finished),
                                   ("domcontentloaded", self._on_left),
                                   ("close", self._on_left)):
                self.page.on(event, handler)
                self._added.append((event, handler))
        except Exception as exc:
            self.left = True
            log.info("could not listen for Chase's list answer: %s", error_kind(exc))
        return self

    def __exit__(self, *_exc):
        for event, handler in self._added:
            try:
                self.page.remove_listener(event, handler)
            except Exception:
                pass
        self._added = []
        return False

    def tie(self, year: str, newest: str, quiet: bool = False):
        """(card id, documents) when the look saw exactly one docref/list
        request, sent while it looked, for the year chosen, and that
        request's own answer, with the address as _address_holds allows,
        either unchanged or moved only to the pressed card's own address,
        the one ending in the id the request names. An unchanged address
        that names another card's id, or holds a deeper path or a query, is
        refused too.
        documents is how many the answer holds, None for a failed answer or
        one of an unknown shape. None when the answer cannot be tied to
        that year and that one request. quiet, for the row wait that asks
        on every poll, logs nothing and reads an answer's body only once
        the request has finished, so the poll never waits on a body."""
        try:
            page = self.page
            if self.left or page.is_closed():
                return None
            if not self.route.startswith(PERSONAL_STATEMENTS_PATH):
                return None
            if len(self.requests) != 1 or len(self.responses) != 1:
                return None
            request, response = self.requests[0], self.responses[0]
            if _impl(response.request) is not _impl(request):
                return None
            if (request.method or "").upper() != "POST":
                return None
            form = parse_qs(request.post_data or "", keep_blank_values=True)
            ids = form.get("accountFilter", [])
            filters = form.get("dateFilter.idalDateFilterType", [])
            if len(ids) != 1 or not ids[0].strip() or len(filters) != 1:
                return None
            if not _address_holds(self.address, page.url or "", ids[0]):
                return None
            if not _filter_names_year(filters[0], year, newest):
                return None
            if response.status != 200:
                return ids[0], None
            if quiet and not any(_impl(r) is _impl(request) for r in self.finished):
                # The row wait reads no body that has not come in whole, so
                # a body that never ends cannot hold the wait up.
                return None
            return ids[0], _docref_count(whole_json(json.loads(response.text())))
        except Exception as exc:
            if not quiet:
                log.info("Chase's list answer could not be read: %s", error_kind(exc))
            return None


class _EmptyProof:
    """What one walk tied, each card to the card ids its looks' requests
    named, and the card years Chase's answers said were empty.

    An empty answer stands only for a card its id is shown to belong to.
    That is a look of the same card, in this walk, whose one request named
    the id and whose answer held as many documents as the card's rows of
    that year drawn on screen. An id merely not seen for another card is
    not enough, since the page may fetch for another card. A card seen
    with two ids, or an id seen for two cards, ties nothing. A card year
    said empty through an id never shown to be the card's, by the end of
    the walk, is not proven after all."""

    def __init__(self, newest: str = ""):
        self.newest = newest
        self.ids: dict = {}
        self.cards: dict = {}
        self.shown: dict = {}
        self.proven: list = []

    def note(self, card: str, card_id: str) -> None:
        self.ids.setdefault(card, set()).add(card_id)
        self.cards.setdefault(card_id, set()).add(card)

    def show(self, card: str, card_id: str) -> None:
        self.shown.setdefault(card, set()).add(card_id)

    def holds(self, card: str, card_id: str) -> bool:
        return (self.ids.get(card) == {card_id} and self.cards.get(card_id) == {card}
                and card_id in self.shown.get(card, ()))

    def could_hold(self, card: str, card_id: str) -> bool:
        """Whether nothing this walk tied so far rules out the id being this
        card's, so an empty answer naming it could still prove the year."""
        return (self.ids.get(card, {card_id}) == {card_id}
                and self.cards.get(card_id, {card}) == {card})

    def standing(self) -> tuple:
        return tuple((card, year) for card, year, card_id in self.proven
                     if self.holds(card, card_id))

    def withdrawn(self) -> bool:
        return len(self.standing()) != len(self.proven)


def read_card_rows(page, label: str, *, year: str = "", proof=None) -> List[dict]:
    """The documents Chase is showing for one card, read from the rows.

    Attribution comes from the ROW, not from correlating an async API reply.
    Legacy links name the card in the row itself. Date-only buttons get their
    card from the table's enclosing accordion. Correlating responses instead
    put a card's statements under its neighbor.

    A card whose accordion is on the page and would not open was not read,
    which is never a card with no statement, so its passed_over names it.
    A card the view does not draw at all is left as it always was, since a
    year's view may not draw a card that did not exist that year (review).

    With `proof`, the walk's _EmptyProof, a card year that draws no row is
    read empty only when Chase's own answer to the page's request for that
    card and that year says it holds no document (#124, #256), and the id
    it names is shown to be this card's by the end of the walk. Anything
    less leaves it not read, as before. The wait for rows ends as soon as
    that answer has held for a moment, rather than at its timeout (#256).
    """
    why: dict = {}
    waited: dict = {}
    look = _DocrefLook(page) if year and proof is not None else None
    with look or nullcontext():
        if not expand_only_card(page, label, why):
            return _listed([], ("card",) if why.get("why") == "would not open" else ())
        if not year:
            ready = True
        elif look is None:
            ready = _wait_for_personal_card_rows(page, label, year)
        else:
            def answered() -> bool:
                # Chase's answer already ties this look to the card and the
                # year with no document, and nothing tied so far rules the
                # id out, so the wait need not run to its timeout (#256).
                got = look.tie(year, proof.newest, quiet=True)
                return got is not None and got[1] == 0 and proof.could_hold(label, got[0])
            ready = _wait_for_personal_card_rows(page, label, year,
                                                 answered=answered, why=waited)
    tie = look.tie(year, proof.newest) if look is not None else None
    on_answer = waited.get("why") == "answered"
    buttons, unbound = _statement_buttons(page)
    if on_answer and any(card == label and date[:4] == year for card, date in buttons):
        # A row of the year drawn after the wait ended on the answer wins
        # over the answer, as it would have during the wait.
        ready = True
    if tie is not None:
        card_id, documents = tie
        proof.note(label, card_id)
        if not ready and documents == 0:
            # Taken as read for now. The walk withdraws it at its end
            # unless the id is shown to be this card's (_EmptyProof).
            proof.proven.append((label, year, card_id))
            log.info("Chase's own list answer says %s has no statement in the year chosen",
                     shape_label(label))
            ready = True
    if on_answer and not ready:
        log.info("no confirmed statement rows for %s in %s: Chase's answer no longer held",
                 shape_label(label), year)
    incomplete = not ready or unbound
    out: List[dict] = []
    for (account, date), controls in buttons.items():
        if account != label:
            continue
        if len(controls) != 1:
            incomplete = True
            continue
        out.append({"documentId": "", "date": date, "title": "Statement",
                    "account": account, "kind": "statement",
                    "occurrence": 0, "ambiguous": False})
    if out and _card_table_pages(page, label):
        # One page of the year is on screen, and no pager is ever pressed.
        incomplete = True
    if (tie is not None and ready and not incomplete and tie[1]
            and tie[1] == sum(1 for row in out if row["date"][:4] == year)):
        # The answer to this look's one request holds as many documents as
        # this card's rows of the year, so its id is this card's.
        proof.show(label, tie[0])
    try:
        links = page.get_by_role("link", name=re.compile(r"Saves document", re.I))
        n = min(links.count(), 400)
    except Exception as e:
        log.info("could not read rows for %r: %s", shape_label(label[:40]), error_kind(e))
        return _listed(out, ("statement rows",))
    for i in range(n):
        try:
            name = " ".join((links.nth(i).inner_text(timeout=800) or "").split())
        except Exception:
            continue
        m = ROW_NAME_RE.search(name)
        if not m:
            continue
        card = " ".join(m.group("card").split())
        # Only rows belonging to the card we opened - other accordions may
        # still be rendered even when collapsed.
        if card != label:
            continue
        date, _ = parse_period_date(f"{m.group('mon')} {m.group('day')}, {m.group('year')}")
        if not date:
            continue
        out.append({"documentId": "", "date": date,
                    "title": (m.group("type") or "Statement").strip() or "Statement",
                    "account": card, "kind": "statement",
                    "occurrence": 0, "ambiguous": False})
    return _listed(out, ("statement rows",) if incomplete else ())


def chase_collect_via_api(page, keep=None) -> Listed:
    """Every document Chase still shows: each card, each year in the picker.

    Driven through the page's own accordions and year picker; this app issues
    no request of its own.

    A year the picker lists and would not take, and a card whose accordion
    would not open, were not read, and passed_over names them, where they
    used to be passed over and the list noted whole without them.
    """
    found: List[dict] = []
    passed_over = set()
    if not ensure_statements(page):
        log.info("documents page not reachable")
        return _listed([])
    years = year_options(page)
    # The picker's newest year, before the run's scope narrows the years.
    newest = years[0] if years else ""
    route = _statements_path(getattr(page, "url", "") or "")
    personal = route.startswith(PERSONAL_STATEMENTS_PATH)
    # With no year picker on the page, the cards show the year on screen
    # alone. On either statements route that is a part of the list, never
    # the whole of it (review of #232, the older route drawn without its
    # "View:" picker was noted whole from one year). The older center with
    # its picker showing a year is read as it always was.
    no_year_read = not years and bool(route) and not _view_picker_shows_a_year(page)
    years = years or [""]
    if keep is not None:
        # A scoped run does not select years it will throw away. Each
        # selection is a round trip, and the picker goes back a decade.
        wanted = [y for y in years if keep(y)]
        if len(wanted) < len(years):
            log.info("Chase: skipping %d year(s) outside the run's scope",
                     len(years) - len(wanted))
        years = wanted or [""]
    cards = [label for _el, label in card_accordions(page)]
    if not cards:
        log.info("no card accordions found")
        return _listed([])
    if no_year_read:
        passed_over.add("year picker")
    log.info("Chase: %d card(s) x %d year(s)", len(cards), len(years))
    # Each walk ties its own answers, so nothing one proved is used again.
    proof = _EmptyProof(newest=newest)

    for year in years:
        if year:
            why: dict = {}
            if not select_year(page, year, why):
                # A year the opened picker does not list may be one printed
                # beside it (select_year), and is left as it always was.
                if why.get("why") != "not offered":
                    passed_over.add("year picker")
                continue
        collapse_all_cards(page)
        for label in cards:
            rows = (read_card_rows(page, label, year=year, proof=proof) if personal
                    else read_card_rows(page, label))
            passed_over.update(getattr(rows, "passed_over", ()))
            if personal and year and any(row["date"][:4] != year for row in rows):
                passed_over.add("statement rows")
                rows = [row for row in rows if row["date"][:4] == year]
            log.info("  %s %s: %d document(s)", year or "(current)", shape_label(label[:34]), len(rows))
            found.extend(rows)
            collapse_all_cards(page)

    out, seen = [], set()
    for rec in found:
        key = (rec["account"], rec["date"], rec["title"])
        if key in seen:
            continue
        seen.add(key)
        out.append(rec)
    out.sort(key=lambda r: (r["date"], r["account"]), reverse=True)
    if proof.withdrawn():
        # A card year proved through an id a later look tied to another
        # card, or a card seen with another id, was not proven after all.
        passed_over.add("statement rows")
    listed = _listed(out, passed_over)
    listed.proven_empty = proof.standing()
    return listed


# ---------------------------------------------------------------------------
# Host allowlist. Added repo-wide after a review found this app would fetch or
# navigate to whatever URL a stored record or a page attribute contained, using
# the live signed-in session. Parsed, never a string prefix, so a lookalike
# host cannot walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {'chase.com'}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)
