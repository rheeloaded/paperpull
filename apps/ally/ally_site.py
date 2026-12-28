"""ALL Ally Bank selectors, URLs, and page behavior live here.

When Ally changes its site, repair this file only.

SAFETY (this is a BANK):
  This module is strictly READ-ONLY. It navigates to the document/statement
  areas, reads a list of documents, and downloads the PDFs Ally already
  generated. It must NEVER activate any control that moves money, pays a
  bill, sends Zelle/wire/transfer, deposits, withdraws, opens or closes an
  account, renews or rolls over a CD, or changes any setting. The guard is
  FORBIDDEN_CONTROL_RE; every click path checks it, and a control must ALSO
  look like a document action (SAFE_DOC_CONTROL_RE) before it may be clicked.
  There is deliberately no code here that submits a form or confirms a dialog.

SCOPE: Ally **Bank** only (checking / savings / money market / CDs). Ally
Invest and Ally Auto are separate portals and are not covered here.

WHAT THE LIVE PROBE ESTABLISHED (2026-08-18):
  * The documents area is https://secure.ally.com/bank/statements-and-forms,
    reached by clicking the SPA's own "Documents" nav control. The dashboard
    is hash-routed and IGNORES a pasted #/statements fragment - a goto leaves
    you on Snapshot, where the only account dropdown belongs to a money
    TRANSFER widget. Hence nav-first navigation, and the dropdown guard.
  * Statements come from
        GET /acs/v1/bank-statements?docType=STATEMENTS&year=YYYY
    answering {"statements":[{iraType, documentId, trustName, documentName,
    uploadDate}]}. That is the discovery path.
    Driving the year picker 2020..2026 returned 198 statements over 7 years.
  * SEVERAL statements share a date (3/month on this account), and the record
    carries NOTHING that separates them except documentId:
      - trustName is present on only some records, and it really is a TRUST
        name - the page renders those rows as "<name> Trust Statement".
      - documentName is always "Statement"; iraType is always false.
      - the remaining records are described identically in the API AND on the
        page ("Download statement for: Statement"), several per date.
    So a trust statement can be identified exactly, and the rest can only be
    told apart by POSITION within their date. Discovery numbers them
    (`occurrence`) and flags them (`ambiguous`); the downloader aims at the
    Nth such row and returns False rather than guessing. Which real account
    each belongs to is not knowable from the site - only from the PDF.
  * The page has a year picker (select#statementYear) covering 2020..2026.

DOWNLOAD: clicking the row's control opens the PDF in a new tab, whose bytes
are captured. Fetching /acs/v1/bank-statements/<documentId> directly does NOT
work - it needs the Authorization header the SPA adds in JS. That endpoint is
still useful as PROOF: the id in the request says which statement was really
served, so a download is verified rather than trusted (see ally_download).

TAX FORMS (confirmed live 2026-08-18): a "Tax Forms" tab at
/bank/statements-and-forms/tax, served by the SAME endpoint with
    GET /acs/v1/bank-statements?docType=TAXFORMS      (no year parameter)
answering {"taxForms":[{corrected, documentId, documentName, iraType, taxYear,
trustName, uploadDate}]}. Notes that cost real debugging:
  * File by taxYear, NOT uploadDate: the 2025 form is posted 2026-01-10.
  * The row names the form "1099-INT" while the API titles it "Form 1099-INT",
    so rows are matched on the form CODE (FORM_CODE_RE).
  * One form per registration per year, ALL titled identically - matching on
    the name alone served the same PDF twice (the served-id check caught it,
    reporting the id asked for against the id returned). Registration first,
    then position.
  * The tax year picker starts at 2020, but the API returns a 2019 form. That
    document cannot be reached from the page at all; the app says so and stops
    rather than downloading a different year.
  * Nothing in a tax row says which year it is for, so the year the list
    shows decides which year's form is pressed. The list follows its year
    picker, so a form is pressed only after the picker was found, set, and
    read again as the form's year, and read so once more just before the
    press (found by an audit on 2026-10-01, see _show_year).
"""
# Site layer verified working against the live site: 2026-08-18 (discovery,
# download, per-document verification, tax forms, content-based naming).
from __future__ import annotations

import html as _html
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

from paperpull_core import shared_folder
from paperpull_core import pdf_reader
from paperpull_core import intake
from paperpull_core import controls as _controls
from paperpull_core.urls import is_safe_url as _host_allows, where_it_leads
from paperpull_core.dates import last_day as _last_day
from paperpull_core.capture import fetch_as_b64 as _fetch_as_b64
from paperpull_core.capture import is_document as _is_document
from paperpull_core.dates import checked as _checked_date
from paperpull_core.identity import on_its_own_pattern as _on_its_own_pattern
from paperpull_core.characters import whole_characters, whole_json
from paperpull_core.failure import error_kind
from paperpull_core.words import shape_label, shape_url
from paperpull_core.closing_tabs import close_tab

log = logging.getLogger("ally_docs.site")

BASE = "https://secure.ally.com"
PUBLIC = "https://www.ally.com"
URLS = {
    "home": f"{BASE}/",
    "login": f"{PUBLIC}/",
    # The real documents page, confirmed live 2026-08-18. These are only the
    # fallback: goto_documents clicks the SPA's own nav first, because a
    # hash-route goto lands on the dashboard instead (see the docstring).
    "documents": f"{BASE}/bank/statements-and-forms",
    "documents_alt": f"{BASE}/statements",
    "documents_alt2": f"{BASE}/dashboard/#/statements",
    "statements": f"{BASE}/bank/statements",
}
DOCUMENT_URL_CANDIDATES = [URLS["documents"], URLS["documents_alt"],
                           URLS["documents_alt2"], URLS["statements"]]

LOGIN_URL_MARKERS = ["/logon", "/login", "/signin", "/sign-in", "/auth",
                     "/idp", "/mfa", "/verify", "www.ally.com/login"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD - never click anything matching this. Tuned for a bank.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(transfer|deposit|withdraw|wire\b|move\s+money|send\s+money|zelle|"
    r"pay\b|payment|pay\s+bills?|bill\s*pay|autopay|auto-?pay|schedule\s+payment|"
    r"buy|sell|trade|place\s+order|rebalance|reallocate|invest\b|"
    # "Open ... account" with any words in between ("Open a new savings
    # account"), plus the bare two-word form. A document control that merely
    # names an account ("Open statement for account 1234") is left safe.
    r"apply|open\s+(a|an|another|new)\b[\w\s]{0,24}\baccount\b|open\s+\w{0,12}\s*account\b|"
    r"get\s+(a\s+)?(quote|started|loan)|add\s+funds|"
    r"remote\s+deposit|mobile\s+deposit|external\s+account|link\s+(bank|account)|"
    r"dispute|report\s+(a\s+)?(problem|fraud|lost|stolen)|lock\s+card|unlock\s+card|"
    r"activate|replace\s+card|order\s+checks|stop\s+payment|"
    # Ally-specific money/product controls
    r"renew|roll\s*over|rollover|mature|early\s+withdrawal|close\s+account|"
    r"create\s+bucket|bucket|boost|surprise\s+savings|round\s*ups?|"
    r"recurring\s+transfer|allocate|goal\b|"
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
    r"paperless|delivery\s+preference|"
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
    "show_more": "button, a",
}

# A row control that opens/downloads one statement.
#
# Ally's is a plain <button> with NO aria-label and NO href, whose text is just
# the statement's name ("Statement", or "<name> Trust Statement"). The words
# "Download statement for:" sit in a separate visually-hidden element in the
# row, not on the button - so keying on aria-label or on the word "Download"
# finds nothing (confirmed live 2026-08-18). The specific selectors are kept
# for other layouts and tried first; ROW_CONTROL_FALLBACK_SEL then considers
# any button/link in the row. Either way the element's own accessible name
# must clear is_safe_control(), so widening the net does not widen what may
# be clicked.
ROW_CONTROL_SEL = ("a[href$='.pdf'], a[download], "
                   "a[aria-label*='statement' i], a[aria-label*='download' i], "
                   "button[aria-label*='statement' i], button[aria-label*='download' i], "
                   "button[aria-label*='view' i], "
                   "a:has-text('Download'), a:has-text('View'), "
                   "button:has-text('Download'), button:has-text('View'), "
                   "button:has-text('PDF'), a:has-text('PDF')")
ROW_CONTROL_FALLBACK_SEL = "button, a"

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


def is_safe_control(name: str) -> bool:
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
    return bool(SAFE_DOC_CONTROL_RE.search(name))


def dismiss_timeout(page) -> None:
    """Ally shows an inactivity modal with a keep-alive button. Clicking it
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
    """Are we looking at a document list? Rows the scraper can actually
    read, or the statements page itself drawn around a year with none. A
    page that merely says "Documents" does not count."""
    try:
        if len(collect_documents(page)) > 0:
            return True
    except Exception:
        pass
    return statements_page_drawn(page)


# The statements page's own address, as the live probe found it.
STATEMENTS_PATH = urlsplit(URLS["documents"]).path


def statements_page_drawn(page) -> bool:
    """The statements page on screen, even with no row in the year it shows.

    The page opens on its newest year, and when that is a year Ally has
    posted nothing in yet it holds no row, so a test of rows alone took the
    page for one that never opened and Discover listed none of the years
    before it. The page is told by its address, which its Tax Forms tab
    only begins with and so does not match, and by its year picker, so a
    dropdown of years on another page does not count."""
    try:
        url = page.url or ""
        if not is_safe_url(url) or urlsplit(url).path.rstrip("/") != STATEMENTS_PATH \
                or looks_signed_out(page):
            return False
        return bool(year_select(page)[1])
    except Exception:
        return False


def click_documents_nav(page) -> bool:
    """Reach the documents area the way the SPA expects: its own top-nav
    control. Ally's dashboard is a hash-routed SPA that ignores a pasted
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

    Ally's portal is a single-page app; if the session is held in memory a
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
# --diagnose shows the real markup, tighten _ROW_JS to Ally's actual
# testids/classes so unrelated rows can never be picked up.
# ---------------------------------------------------------------------------
_ROW_JS = r"""() => {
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


def collect_documents(page) -> List[RawDoc]:
    """Rows currently rendered. Used by --diagnose, and to tell a page of
    documents."""
    docs: List[RawDoc] = []
    seen = set()
    try:
        rows = page.evaluate(_ROW_JS)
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
# SAFETY: a dropdown is a control too. Ally's dashboard carries a money-TRANSFER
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


def _safe_selects(page, limit: int = 12, unread=None):
    return _controls.safe_selects(page, FORBIDDEN_CONTROL_RE,
                                  signed_out=looks_signed_out, limit=limit,
                                  unread=unread)


def describe_selects(page, limit: int = 12):
    return _controls.describe_selects(page, FORBIDDEN_CONTROL_RE, limit=limit)


def account_select(page):
    """Return (locator, [labels]) for a <select> that lists accounts, or
    (None, []). Money-movement pickers are refused outright."""
    for s, _identity in _safe_selects(page):
        try:
            opts = [o.strip() for o in s.locator("option").all_inner_texts()]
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
    return _year_picker(page)[:2]


def _year_picker(page):
    """year_select's answer, and whether a dropdown before the one it
    found could not be read, as (locator, years, unread).

    A dropdown whose options, or whose identity, could not be read is
    passed over, and that made a page whose year picker did not answer
    read as a page with no year picker. The one passed over may be the
    picker the list follows, so finding none after it does not mean there
    is none, and the one found after it may not be the one that counts.
    A dropdown refused for what it is called, as a transfer widget's
    account list, is not one that could not be read."""
    unread, missed = False, []
    for s, _identity in _safe_selects(page, unread=missed):
        try:
            opts = [o.strip() for o in s.locator("option").all_inner_texts()]
        except Exception:
            unread = True
            continue
        years = [o for o in opts if re.fullmatch(r"20\d{2}", o)]
        if years:
            return s, years, unread or bool(missed)
    return None, [], unread or bool(missed)


def _the_only_year_picker(page, sel) -> bool:
    """Whether `sel` is shown on the page and no other shown dropdown offers
    years. _year_picker takes the first dropdown of years in the page's
    order, shown or not, so a hidden picker of another list, or a second
    picker, could be the one read, and a year it does not offer says
    nothing for good about the list on screen (#152). It only reads, and
    anything it cannot read says no."""
    try:
        if not sel.is_visible():
            return False
        shown = 0
        for s, _identity in _safe_selects(page):
            if not s.is_visible():
                continue
            opts = [o.strip() for o in s.locator("option").all_inner_texts()]
            if any(re.fullmatch(r"20\d{2}", o) for o in opts):
                shown += 1
        return shown == 1
    except Exception:
        return False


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


# The option a year picker shows, read again after it is set.
_SHOWN_JS = "s => s.selectedIndex < 0 ? '' : s.options[s.selectedIndex].text"


def _year_shown(sel) -> str:
    """The option the picker shows now, or "" when it could not be read."""
    try:
        return (sel.evaluate(_SHOWN_JS, timeout=5000) or "").strip()
    except Exception:
        return ""


def _year_not_shown(sel, year: str, unread: bool = False) -> str:
    """Why the year picker `sel`, as _year_picker found it, is not known to
    show `year`, or "" when it shows it. It only reads.

    What the list shows is not read, since nothing in a tax row says its
    year. The list follows its picker, so the picker is what is read. What
    is said is fixed words and a year, never the page's own words, because
    a log is sent in with a report."""
    if sel is None:
        return "a dropdown could not be read" if unread else "no year picker was found"
    if unread:
        return "a dropdown before the year picker could not be read"
    shown = _year_shown(sel)
    if shown == year:
        return ""
    if not shown:
        return "the year picker could not be read"
    return "the year picker shows %s" % (shown if re.fullmatch(r"20\d{2}", shown) else "another option")


def _show_year(page, sel, year: str, unread: bool = False) -> str:
    """Set the year picker `sel` to `year`, and say why it is not known to
    show that year afterwards, or "" when it shows it.

    Setting it is not taken as proof that it moved. Setting it can fail,
    and a picker the page holds in its own state puts its old year back
    when the change does not reach that state, which raises nothing. So
    the picker is read again. A set that failed while the picker already
    shows the year still counts, because what the picker shows is what is
    asked."""
    moved = sel is not None and _select_option(page, sel, year)
    why = _year_not_shown(sel, year, unread)
    if why and sel is not None and not unread and not moved:
        return "the year picker would not move"
    return why


# ---------------------------------------------------------------------------
# Discovery via Ally's own JSON API (preferred)
#
# The statements page is driven by
#     GET https://secure.ally.com/acs/v1/bank-statements
# which answers {"statements":[{documentId, trustName, documentName,
# uploadDate, iraType}, ...]}. Reading that is far more reliable than scraping
# rows, and documentId is a durable per-document identity, so the delete-safe
# state survives any redesign of the table. Confirmed live 2026-08-18.
#
# Ally issues ONE combined statement per ownership group (individual / joint /
# IRA), not one per account - so two statements can share a date and are told
# apart only by trustName + iraType.
# ---------------------------------------------------------------------------
STATEMENTS_API_RE = re.compile(r"/acs/v\d+/(bank-)?statements", re.I)


def account_label(trust_name: str, ira_type: bool = False,
                  labels: Optional[dict] = None) -> str:
    """A short, stable label for the ownership group a statement belongs to,
    used to tell same-dated statements apart in filenames.

    This deliberately does NOT infer a category from the registration name.
    An earlier version guessed "Joint" when the name contained "and" and
    "Individual" otherwise, which quietly mislabels a trust registration
    ("Sample Family Trust" has no "and" in it) - and a wrong label is worse
    than a long one, because it is not obviously wrong on the shelf.

    So the label is, in order:
      1. whatever you mapped this registration to in config.json
         ("account_labels": {"<registration name>": "Trust"}),
      2. "IRA" when Ally's own iraType flag says so and nothing is mapped,
      3. otherwise the registration name exactly as Ally reports it.
    """
    name = (trust_name or "").strip()
    if labels:
        mapped = labels.get(name)
        if mapped:
            return str(mapped).strip()
    if ira_type:
        return "IRA"
    return name


def _normalize_api_statement(s: dict, labels: Optional[dict] = None) -> Optional[dict]:
    """One API record -> the dict the orchestrator records."""
    doc_id = (s.get("documentId") or "").strip()
    raw_date = (s.get("uploadDate") or "").strip()
    date = raw_date[:10] if re.match(r"\d{4}-\d{2}-\d{2}", raw_date) else None
    if not date:
        date, _ = parse_period_date(raw_date)
    if not date:
        return None
    # trustName is present ONLY on trust-registered statements - Ally omits the
    # key entirely otherwise. The page confirms the reading: those rows render
    # as "<name> Trust Statement". So its presence is a fact, not an inference.
    trust = re.sub(r"\s+", " ", (s.get("trustName") or "")).strip()
    ira = bool(s.get("iraType"))
    return {"documentId": doc_id,
            "date": date,
            "title": (s.get("documentName") or "Statement").strip() or "Statement",
            # the registration name exactly as Ally reports it: how a row is
            # re-found on the page, and the key you map in account_labels
            "account": trust,
            "ira": ira,
            # what goes in the filename (your mapping, else the name itself)
            "label": account_label(trust, ira, labels),
            # set by ally_collect_via_api once the whole date is known
            "occurrence": 0,
            "ambiguous": False}


# How long the statements page may take to draw once the collector has it
# drawn again, and how long its list may take to arrive.
DRAW_WAIT_S = 12
ANSWER_WAIT_S = 30


def _statements_call(url: str) -> bool:
    """A call for the list of statements. The Tax Forms tab asks the same
    endpoint for its forms, and that call is not one."""
    url = url or ""
    return bool(STATEMENTS_API_RE.search(url)) and "tax" not in url.lower()


def _drawn_or_heard(page, heard: list) -> bool:
    """Whether the statements page drew, or its list was heard, given the
    page DRAW_WAIT_S to draw. A page that signs the person out is not
    waited on."""
    deadline = time.monotonic() + DRAW_WAIT_S
    while True:
        if heard or statements_page_drawn(page):
            return True
        if looks_signed_out(page) or time.monotonic() >= deadline:
            return False
        page.wait_for_timeout(500)


def _years_unheard(years, heard: list) -> list:
    """The years of four digits the picker offered that no answer heard was
    for, read from each answer's year= (GET /acs/v1/bank-statements?docType=
    STATEMENTS&year=YYYY). A pick that did not take, a picker that snapped
    back, or an answer that failed leaves its year unheard, and the list is
    not whole without it."""
    from urllib.parse import parse_qs, urlsplit
    got = set()
    for url in heard:
        got.update(v.strip() for v in parse_qs(urlsplit(url or "").query).get("year", []))
    return [y.strip() for y in years
            if re.fullmatch(r"\d{4}", (y or "").strip()) and y.strip() not in got]


def _settled_within(page, heard: list, asking: set, seconds: float) -> bool:
    """Whether a list was heard, given `seconds` for one to come and for
    every call still being answered to finish. The last pick's answer can
    still be on its way when the walk ends, and for a year the page was
    left showing it is the only one. A page that signs the person out is
    not waited on."""
    deadline = time.monotonic() + seconds
    while not heard or asking:
        if looks_signed_out(page) or time.monotonic() >= deadline:
            break
        page.wait_for_timeout(500)
    return bool(heard)


def _draw_list_again(page, heard: list, asking: set) -> None:
    """Have the statements list drawn anew while the collector listens, so
    the page asks for the year it shows.

    Inside the page first. The Tax Forms tab is opened and the statements
    page reached again the way goto_documents reaches it, by the page's own
    navigation, which leaves the session as it is. Only when that brings
    no list is the statements address loaded, since the notes above
    ensure_statements warn that a hard load could sign out a session the
    page holds in memory. That has not been seen, and a sign-in page stops
    the run and says so. A load that draws some other page, as the
    dashboard an address can land on, is followed by the page's own
    navigation again."""
    if click_tax_tab(page):
        ensure_statements(page)
        if _drawn_or_heard(page, heard) and _settled_within(page, heard, asking, DRAW_WAIT_S):
            return
    if heard or looks_signed_out(page):
        return
    log.info("loading the statements address again to hear its list")
    try:
        page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        log.info("the statements address did not load: %s", error_kind(e))
    dismiss_timeout(page)
    if not _drawn_or_heard(page, heard) and not looks_signed_out(page):
        ensure_statements(page)


def ally_collect_via_api(page, labels: Optional[dict] = None) -> Optional[List[dict]]:
    """Every statement Ally still has, read from its own JSON API, or None
    when no whole list arrived.

    The page asks for one year's list as it opens, and again whenever the
    year its picker shows changes, so the year picker is walked and every
    answer heard is merged and de-duplicated by documentId.

    Discover opens the page before this listens, so the list the page asked
    for as it opened is not heard here, and picking the year already shown
    asks for nothing. Walking the years from the oldest, a picker of one
    year asked for nothing at all, and a page left on its oldest year never
    asked for that year, and either way the list was called read. So the
    oldest year is picked again at the end, which makes every pick move the
    picker, and with one year or none to pick, the list is drawn again
    while this listens (_draw_list_again). An answer with no statement in
    it is an empty list. No answer at all is not, and returns None, and so
    does a picker of one year or none found past a dropdown that could not
    be read, since the years past it are not known to be none.
    """
    captured: List[dict] = []
    heard: List[str] = []
    asking: set = set()

    def on_request(req):
        if _statements_call(req.url):
            asking.add(req)

    def on_failed(req):
        asking.discard(req)

    def on_resp(r):
        try:
            if not _statements_call(r.url):
                return
            if "json" not in (r.headers.get("content-type", "") or "").lower():
                return
            data = whole_json(json.loads(r.text()))
            items = data.get("statements") if isinstance(data, dict) else None
            if isinstance(items, list):
                heard.append(r.url)
                captured.extend(items)
                log.info("captured %d statements from %s", len(items), where_it_leads(r.url))
        except Exception as e:
            log.info("could not read statements response: %s", error_kind(e))
        finally:
            asking.discard(r.request)

    listeners = (("request", on_request), ("response", on_resp), ("requestfailed", on_failed))
    for event, handler in listeners:
        page.on(event, handler)
    try:
        if not ensure_statements(page):
            log.info("statements page not reachable for the API read")
        page.wait_for_timeout(2500)

        sel, years, unread = _year_picker(page)
        if unread and len(years) < 2:
            log.warning("a dropdown could not be read, so other years' statements "
                        "are not known to be none")
            return None
        if sel is not None and len(years) > 1:
            ordered = sorted(years)                         # oldest .. newest
            for y in ordered + ordered[:1]:
                if _select_option(page, sel, y):
                    page.wait_for_timeout(1200)
        elif not heard:
            if not years:
                log.info("no year picker found, so the year shown is the list")
            _draw_list_again(page, heard, asking)
        if not _settled_within(page, heard, asking, ANSWER_WAIT_S):
            log.warning("no list of statements arrived within %d s", ANSWER_WAIT_S)
            return None
        # Every year the picker offers has to have answered. Any one answer
        # used to settle the walk, so a year whose pick did not take or
        # whose answer failed was left out while the list was called whole.
        if sel is not None and len(years) > 1:
            missing = _years_unheard(years, heard)
            if missing:
                log.warning("no list of statements arrived for %s, so the list is not whole",
                            ", ".join(missing))
                return None
    finally:
        for event, handler in listeners:
            try:
                page.remove_listener(event, handler)
            except Exception:
                pass

    out, seen = [], set()
    for s in captured:
        rec = _normalize_api_statement(s, labels)
        if not rec:
            continue
        key = rec["documentId"] or f"{rec['date']}|{rec['account']}|{rec['title']}"
        if key in seen:
            continue
        seen.add(key)
        out.append(rec)

    # Ally posts several statements per date and describes the non-trust ones
    # identically - same documentName, no registration, same row label. They
    # differ ONLY by documentId. So each one is numbered within its date (in
    # the API's own order) to give the downloader something to aim at, and
    # flagged so the filename can carry a disambiguator instead of two files
    # silently claiming to be the same statement.
    by_date: dict = {}
    for rec in out:
        if not rec["account"]:                       # non-trust: ambiguous set
            by_date.setdefault(rec["date"], []).append(rec)
    for date, sibs in by_date.items():
        for i, rec in enumerate(sibs):
            rec["occurrence"] = i
            rec["ambiguous"] = len(sibs) > 1
        if len(sibs) > 1:
            log.info("%s: %d statements Ally does not distinguish", date, len(sibs))

    out.sort(key=lambda r: (r["date"], r.get("occurrence", 0)), reverse=True)
    return out


# ---------------------------------------------------------------------------
# Download
#
# Three mechanisms are tried in order, because which one Ally uses is the key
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


def _date_needles(date: str) -> List[str]:
    """The ways this ISO date can appear in a row.

    A day below ten is looked for both ways, "September 6, 2026" and
    "September 06, 2026". A row is matched by a needle only as a number
    of its own (see _rows_for_date), so neither spelling finds the other.
    Ally writes the zero (#56), and every date the tests used was the
    16th, where the two spellings agree.
    """
    y, m, d = date[:4], date[5:7], date[8:10]
    month = ["January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December"][int(m) - 1]
    # The month with its zero and the day without, 09/6/2026, was found as
    # long as 9/6/2026 was found anywhere in a row, and is asked for itself
    # now that a needle counts only as a number of its own.
    needles = [f"{int(m)}/{int(d)}/{y}", f"{m}/{d}/{y}", f"{m}/{int(d)}/{y}"]
    for name in (month, month[:3]):
        for day in (str(int(d)), d):
            needles.append(f"{name} {day}, {y}")
    needles.append(date)
    # a day of two digits is spelled one way, so keep each needle once
    return list(dict.fromkeys(needles))


def _row_download_control(row):
    """The row's own download control, or None.

    Tries the explicit selectors first, then any button/link in the row -
    Ally's control announces itself only through its text. In BOTH passes the
    control's own accessible name must pass is_safe_control(), so a money
    control in a row could never be picked up by the wider pass.
    """
    return _row_control_read(row)[0]


def _row_control_read(row):
    """_row_download_control's answer, and whether a control of the row
    could not be read, as (control, unread). A row whose control could
    not be read is not a row without one."""
    unread = False
    for sel in (ROW_CONTROL_SEL, ROW_CONTROL_FALLBACK_SEL):
        try:
            ctrl = row.locator(sel)
            n = min(ctrl.count(), 8)
        except Exception:
            unread = True
            continue
        for j in range(n):
            c = ctrl.nth(j)
            try:
                label = ((c.inner_text(timeout=500) or "") + " " +
                         (c.get_attribute("aria-label") or "") + " " +
                         (c.get_attribute("href") or ""))
            except Exception:
                unread = True
                continue
            if is_safe_control(label):
                return c, False
    return None, unread


def _rows_for_date(page, date: str):
    """Every statement row shown for this date, in page order, as
    (row, text) pairs, and whether a row of the date could not be read.

    A row whose words or control could not be read used to be left out,
    which moved every row after it up one place, and the statements of a
    date are told apart only by their place. So the next statement's row
    would be taken (the census after CI run 36792330947).

    A needle counts only as a number of its own. As a plain has_text it
    was found anywhere in a row, and the first needle for January 6 is
    1/6/2026, which is inside 11/6/2026, so on a page that writes dates
    that way a January statement took the November row above it. A
    pattern is tested against a row's words with nothing between one cell
    and the next, so a date beside a cell of numbers is looked for in the
    element that holds it as well as in the row."""
    for needle in _date_needles(date):
        try:
            pattern = _on_its_own_pattern(needle)
            every = page.locator("tr, [role='row'], li")
            rows = every.filter(has_text=pattern).or_(
                every.filter(has=page.locator("*", has_text=pattern)))
            n = min(rows.count(), 40)
        except Exception:
            return [], True
        found, unread = [], False
        for i in range(n):
            row = rows.nth(i)
            try:
                text = re.sub(r"\s+", " ", row.inner_text(timeout=800) or "")
            except Exception:
                unread = True
                continue
            ctrl, missed = _row_control_read(row)
            if ctrl is not None:
                found.append((row, text))
            elif missed:
                unread = True
        if found or unread:
            return found, unread
    return [], False


def _find_row_control(page, date: str, account: str = "", occurrence: int = 0):
    """Re-find the download control for ONE statement.

    Matched by visible content, never by a global index - indexes shift
    whenever the year changes.

    Two cases, because Ally describes its statements two different ways:

    * A TRUST statement carries the registration in its row label
      ("Download statement for: <name> Trust Statement"), so `account` picks
      it out exactly.
    * Everything else is labeled identically ("Download statement for:
      Statement"), several per date, differing only by documentId. Nothing on
      the page distinguishes them, so the only handle available is position:
      the Nth such row for that date. `occurrence` selects it, and the trust
      rows are excluded first so the count lines up with the API's order.

    Returns None rather than guessing when the row it wants is not there -
    downloading the wrong statement under a confident filename is far worse
    than downloading nothing. A row of the date that could not be read
    leaves every place in doubt, so it returns None then too.
    """
    rows, unread = _rows_for_date(page, date)
    if unread:
        log.info("a row for %s could not be read, so no row is taken by its place", date)
        return None
    if not rows:
        return None

    if account:
        needle = account[:24].strip().lower()
        for row, text in rows:
            if needle and needle in text.lower():
                return _row_download_control(row)
        log.info("no row for registration %r on %s", shape_label(account[:40]), date)
        return None

    # Ambiguous set: drop the registration-labeled rows, then take the Nth.
    plain = [(row, text) for row, text in rows
             if not re.search(r"\btrust\b", text, re.I)]
    if occurrence < len(plain):
        return _row_download_control(plain[occurrence][0])
    log.info("wanted statement #%d of %d on %s - not present",
             occurrence + 1, len(plain), date)
    return None
# Any /acs/ endpoint that serves ONE document by id - statements today,
# tax forms on whatever path Ally uses for them.
SERVED_DOC_ID_RE = re.compile(r"/acs/v\d+/[a-z-]+/(\w{6,})", re.I)

# How long a year picker that does not offer a document's year is given to
# draw the rest of its years before it is read again.
LATE_YEARS_MS = 3000


class OutOfReach(Exception):
    """A document Ally lists that its own page cannot open, since its year
    is older than the first year the page's year picker offers (#152). The
    picker was read whole twice, so this is the page as it is, and the run
    leaves the document rather than try it again on every run. It carries
    the year and the picker's first year, and nothing the page said."""

    def __init__(self, year: str, first: str):
        super().__init__("%s is older than %s, the first year of the year picker" % (year, first))
        self.year = year
        self.first = first


def ally_download(page, ctx, account: str, date: str, out_path,
                  occurrence: int = 0, document_id: str = "",
                  kind: str = "statement", title: str = "") -> bool:
    """Download the statement dated `date` for `account` into out_path.

    Returns True only when a real PDF was written. Raises OutOfReach, having
    pressed nothing, for a document whose year the page's own picker does
    not go back to.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dismiss_timeout(page)
    if not ensure_statements(page):
        log.info("statements page not available for %r %s", shape_label(account), date)
        return False

    # Tax forms live in their own tab and are identified by their form name
    # ("1099-INT"), not by a statement date.
    if kind == "tax":
        if not click_tax_tab(page):
            log.info("could not open the tax area for %r", shape_label(title or date))
            return False

    # Put the list in the state that shows this row: the statement's own year.
    year = date[:4]
    sel, years, unread = _year_picker(page)
    if sel is not None and year not in years:
        # A picker read before the rest of its years arrived would make a
        # year look out of reach for good, so it is read once more first.
        page.wait_for_timeout(LATE_YEARS_MS)
        sel, years, unread = _year_picker(page)
    if sel is not None and year not in years:
        # Ally lists documents in its API that its own year picker cannot
        # reach (the tax picker starts at 2020, but the API returns a 2019
        # form, #152). Clicking whatever row is on screen would download some
        # other year's document, so stop here and say why.
        if not unread and year < min(years) and _the_only_year_picker(page, sel):
            log.warning("%s is older than Ally's year picker (%s..%s), so this "
                        "document cannot be reached from the page",
                        year, min(years), max(years))
            raise OutOfReach(year, min(years))
        # A year after the picker's last may not have reached it yet, and a
        # picker found after a dropdown that could not be read may not be
        # the one the list follows. Neither is out of reach for good.
        log.warning("%s is not in Ally's year picker (%s..%s)%s, so nothing is pressed",
                    year, min(years), max(years),
                    ", which may not be the one the list follows" if unread else "")
        return False
    not_shown = _show_year(page, sel, year, unread)
    # A tax row is found by its form's code, and every year has its own
    # 1099-INT, so the year the list shows is what decides which year's form
    # is pressed. When the year picker is not known to show this year, the
    # form on screen may be another year's and would be saved under this
    # one's name, so nothing is pressed. Statements go on either way,
    # because their rows are found by a date that carries the year.
    if kind == "tax" and not_shown:
        log.warning("%s tax form not pressed, the year picker is not known "
                    "to show %s (%s)", year, year, not_shown)
        return False
    expand_all(page)

    # Watch which statement the SITE actually serves while we click, so the
    # bytes can be checked against the one we meant to download.
    served_ids: List[str] = []

    def _note_pdf(r):
        try:
            m = SERVED_DOC_ID_RE.search(r.url)
            if m and r.status == 200:
                served_ids.append(m.group(1))
        except Exception:
            pass

    page.on("response", _note_pdf)
    try:
        ok = _download_via_row(page, ctx, account, date, out_path,
                               occurrence, kind, title)
    finally:
        try:
            page.remove_listener("response", _note_pdf)
        except Exception:
            pass

    if not ok:
        return False

    # The whole reason this check exists: several statements per date look
    # identical, so the row we clicked is an inference. The served id is not.
    # If they disagree, the PDF on disk is some OTHER statement - delete it
    # rather than file it under this one's name.
    if document_id and served_ids:
        if document_id not in served_ids:
            log.warning("MISMATCH: wanted %s, Ally served %s - discarding",
                        document_id[-6:], ", ".join(s[-6:] for s in served_ids[:3]))
            try:
                shared_folder.remove_unkept(out_path, missing_ok=True)
            except Exception:
                pass
            return False
        log.info("verified: Ally served the requested statement %s", document_id[-6:])
    elif document_id:
        log.info("could not verify which statement was served for %s", document_id[-6:])
    return True


def _download_via_row(page, ctx, account: str, date: str, out_path: Path,
                      occurrence: int = 0, kind: str = "statement",
                      title: str = "") -> bool:
    """Find this statement's row control and capture the PDF behind it."""
    ctrl = (_find_tax_row_control(page, title, account, occurrence)
            if kind == "tax"
            else _find_row_control(page, date, account, occurrence))
    if ctrl is None:
        log.info("statement row not found for %r %s", shape_label(account), date)
        return False
    if kind == "tax":
        # The picker showed this year when it was set, and the page has gone
        # on since, as a view that finishes loading late does. So it is read
        # again, only read, just before the press.
        sel, _years, unread = _year_picker(page)
        not_shown = _year_not_shown(sel, date[:4], unread)
        if not_shown:
            log.warning("%s tax form not pressed, the year picker no longer "
                        "shows %s (%s)", date[:4], date[:4], not_shown)
            return False

    # 1. A direct PDF href needs no click at all - fetch it in the page
    #    context so the session cookies come along.
    try:
        href = ctrl.get_attribute("href") or ""
    except Exception:
        href = ""
    if href and not href.startswith("javascript:") and (".pdf" in href.lower()
                                                        or "statement" in href.lower()):
        url = href if href.startswith("http") else f"{BASE}{href if href.startswith('/') else '/' + href}"
        # The href comes off the page, so it can be anything. Without this the
        # next line fetched it with the live banking session attached.
        if not is_safe_url(url):
            log.error("refusing an href that is not on Ally's host, at %s", where_it_leads(url))
            return False
        try:
            b64 = _fetch_as_b64(page, url)
            if b64 and _write_if_pdf(intake.decode(b64), out_path):
                log.info("captured via direct href")
                return True
        except Exception as e:
            log.info("direct fetch failed for %s: %s", where_it_leads(url), error_kind(e))

    # 2. A real download event (the most common mechanism).
    before = {id(p) for p in ctx.pages}
    try:
        try:
            with page.expect_download(timeout=20000) as dl:
                ctrl.click()
            intake.save_download_as(dl.value, out_path)
            # A tax form that comes as a ZIP holding its PDF is kept for the
            # docs module, which opens it.
            if out_path.exists() and _is_document(out_path.read_bytes()[:5], zip_ok=True):
                log.info("captured via download event")
                return True
        except Exception as e:
            log.info("no download event for %r %s (%s); trying tab capture",
                     shape_label(account), date, error_kind(e))

        # 3. The PDF opened in a new tab (blob: or a URL) - fetch its bytes.
        new_page = None
        for _ in range(24):                                   # up to ~12s
            page.wait_for_timeout(500)
            dismiss_timeout(page)
            for p in ctx.pages:
                if id(p) not in before and not p.is_closed():
                    new_page = p
                    break
            if new_page:
                break
        if new_page is None:
            log.info("nothing opened for %r %s", shape_label(account), date)
            return False

        ok = False
        try:
            new_page.wait_for_load_state("domcontentloaded", timeout=15000)
            url = new_page.url or ""
            # The tab a press opened could be anywhere. This fetch carries the
            # signed-in session, so the address is host-checked first. A blob: URL
            # is minted by the page itself and has no host to check. A tab turned
            # away is never read, and is closed below like any other.
            if not url.startswith("blob:") and not is_safe_url(url):
                log.error("refusing to fetch a document from outside Ally, at %s", where_it_leads(url))
                b64 = None
            else:
                b64 = _fetch_as_b64(page, url) if url.startswith("blob:") else \
                    _fetch_as_b64(new_page, url)
            if b64:
                ok = _write_if_pdf(intake.decode(b64), out_path)
                if ok:
                    log.info("captured via new tab (%s)", where_it_leads(url))
        except Exception as e:
            log.info("tab capture failed for %r %s: %s", shape_label(account), date, error_kind(e))
        return ok
    finally:
        # However the press ended. Only the one tab looked at was ever
        # closed, so a second tab from the same press stayed open in the
        # person's browser, and so did a tab opened by a press whose
        # download came through.
        _close_tabs_opened_since(ctx, before)


def _close_tabs_opened_since(ctx, before) -> None:
    """Close every tab that was not open before the press, `before` holding
    the ids of those that were. The tab read, a tab turned away for its
    address and a tab never looked at are closed alike, and nothing on any
    of them is read. Nothing here raises."""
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
# see whether Ally offers one. It only listens; it issues no requests.
# ---------------------------------------------------------------------------

_DIGITS_RE = re.compile(r"\d{4,}")


def _redact(value):
    """Mask long digit runs (account/document numbers) but keep the shape."""
    if isinstance(value, str):
        return _DIGITS_RE.sub(lambda m: m.group(0)[:2] + "…" + m.group(0)[-2:], value)
    return value


def probe_statements_api(page) -> dict:
    """Capture the RAW statement records across every year and report what
    fields they actually carry.

    Why this exists: the first probe's 600-character sample happened to show
    only records with a populated trustName. In reality most records leave it
    EMPTY, and several statements share a date - so there must be some other
    field that tells them apart, or a download matched on date alone would
    fetch the wrong statement. This finds that field. Read-only: it listens to
    the page's own traffic and drives only the year picker.
    """
    raw: List[dict] = []

    def on_resp(r):
        try:
            if not STATEMENTS_API_RE.search(r.url):
                return
            if "json" not in (r.headers.get("content-type", "") or "").lower():
                return
            data = whole_json(json.loads(r.text()))
            if isinstance(data, dict) and isinstance(data.get("statements"), list):
                raw.extend(data["statements"])
        except Exception:
            pass

    page.on("response", on_resp)
    try:
        ensure_statements(page)
        page.wait_for_timeout(2000)
        sel, years = year_select(page)
        for y in sorted(years or []):
            if _select_option(page, sel, y):
                page.wait_for_timeout(900)
    except Exception as e:
        log.info("probe_statements_api: %s", error_kind(e))
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass

    keys: dict = {}
    for rec in raw:
        if not isinstance(rec, dict):
            continue
        for k, v in rec.items():
            info = keys.setdefault(k, {"present": 0, "empty": 0, "distinct": set()})
            info["present"] += 1
            if v in ("", None, [], {}):
                info["empty"] += 1
            elif len(info["distinct"]) < 12:
                info["distinct"].add(str(_redact(v))[:60])

    # Same-date clusters are the ones that must be told apart.
    by_date: dict = {}
    for rec in raw:
        if isinstance(rec, dict):
            by_date.setdefault((rec.get("uploadDate") or "")[:10], []).append(rec)
    clashes = {d: recs for d, recs in by_date.items() if len(recs) > 1}
    worst = sorted(clashes.items(), key=lambda kv: -len(kv[1]))[:2]

    return {
        "total_records": len(raw),
        "fields": {k: {"present": v["present"], "empty": v["empty"],
                       "distinct_sample": sorted(v["distinct"])[:12]}
                   for k, v in sorted(keys.items())},
        "dates_with_more_than_one_statement": len(clashes),
        "example_clusters": [
            {"date": d, "records": [{k: _redact(v) for k, v in r.items()} for r in recs]}
            for d, recs in worst],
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
# Reading a saved statement PDF
#
# Ally's API describes several statements per date identically, so the only
# authoritative statement of what a PDF covers is the PDF itself. Its first
# page carries an account-summary table and the addressee block:
#
#     Account Name                    Account Number    Beginning ...
#     <nickname>                          xxxxxx1234
#     <nickname>                          xxxxxx5678
#     Total Account Balances:
#
# These are parsed STRUCTURALLY - by Ally's own template text and the masked
# account-number column - never by a list of expected account names. Account
# nicknames are chosen by each customer, so any such list would only ever fit
# the person who wrote it. A customer with one account yields one row.
#
# Everything here is plain string matching: deterministic, offline, and it
# returns nothing rather than a guess when the layout is not recognized.
# ===========================================================================
STMT_TABLE_START_RE = re.compile(r"account\s+name\s+account\s+number", re.I)
STMT_TABLE_END_RE = re.compile(r"^\s*total\s+account\s+balances", re.I)
# "<nickname><gap>xxxxxx1234" - the masked column is what marks a real row.
STMT_ACCOUNT_ROW_RE = re.compile(r"^\s*(?P<name>\S.*?)\s{2,}x+(?P<last4>\d{4})\b")
STMT_STREET_RE = re.compile(r"^\s*\d+\s+\w")
STMT_NAME_LINE_RE = re.compile(r"^\s*([A-Z][A-Z0-9 .,'&/-]{3,60})\s*$")


@dataclass
class StatementFacts:
    """What a statement PDF says about itself."""
    accounts: List[Tuple[str, str]]      # [(nickname, last4), ...] in page order
    addressee: str = ""                  # the name this copy was addressed to

    @property
    def ok(self) -> bool:
        return bool(self.accounts)

    def account_summary(self, max_len: int = 90) -> str:
        """The accounts this statement covers, for a filename."""
        names = [n for n, _ in self.accounts]
        joined = " + ".join(names)
        if len(joined) <= max_len:
            return joined
        # too many accounts to name: keep the first and count the rest
        return f"{names[0]} +{len(names) - 1} more"[:max_len]


def read_statement_facts(pdf_path) -> StatementFacts:
    """Parse an Ally statement PDF's first page. Never raises."""
    try:
        # Layout mode keeps the table's columns apart. Without it the
        # header and the first nickname run together. A page that will
        # not read that way is read the plain way.
        text = whole_characters(pdf_reader.page_texts(pdf_path, 1, layout=True)[0])
    except Exception as e:
        log.info("could not read %s: %s", pdf_path, error_kind(e))
        return StatementFacts([])

    return parse_statement_text(text)


def parse_statement_text(text: str) -> StatementFacts:
    """The parsing half of read_statement_facts, over already-extracted text.

    Split out so it can be tested without shipping a real bank statement as a
    fixture - the regexes are the part that breaks when Ally restyles.
    """
    lines = (text or "").splitlines()
    accounts: List[Tuple[str, str]] = []
    in_table = False
    for ln in lines:
        if not in_table:
            if STMT_TABLE_START_RE.search(ln):
                in_table = True
            continue
        if STMT_TABLE_END_RE.search(ln):
            break
        m = STMT_ACCOUNT_ROW_RE.match(ln)
        if m:
            accounts.append((" ".join(m.group("name").split()), m.group("last4")))

    addressee = ""
    for i, ln in enumerate(lines[:40]):
        if i and STMT_STREET_RE.match(ln):
            m = STMT_NAME_LINE_RE.match(lines[i - 1])
            if m:
                addressee = " ".join(m.group(1).split())
                break
    return StatementFacts(accounts, addressee)


_NAME_MINOR = {"and", "of", "the", "for", "de", "la", "van", "von"}


def normalize_name(name: str) -> str:
    """Ally prints the addressee in block capitals ("PAT Q SAMPLE AND ALEX
    EXAMPLE"). Filenames read better in title case. A name that is not
    all-caps is left exactly as it is - it may already be cased deliberately
    ("McTavish", "O'Neil-Smith")."""
    name = " ".join((name or "").split())
    if not name or not name.isupper():
        return name
    out = []
    for i, word in enumerate(name.split(" ")):
        low = word.lower()
        out.append(low if (i and low in _NAME_MINOR) else
                   "-".join(p[:1].upper() + p[1:] for p in low.split("-")))
    return " ".join(out)


# ===========================================================================
# Tax forms
#
# The documents page is "statements-and-forms", and the statements API takes a
# docType parameter (docType=STATEMENTS), which all but names a sibling value
# for forms. Rather than hardcode a guess at that value, this opens the page's
# own tax tab and captures whatever request the SPA makes - so it keeps working
# if Ally renames the parameter, and it never invents a URL.
#
# The payload shape is read tolerantly for the same reason: the list is found
# by looking for the array in the response, and each record's id/name/date by
# trying the key names Ally is known to use. Anything unrecognized is skipped
# and logged rather than guessed at.
# ===========================================================================
# The form designation as it appears in a tax row: "1099-INT", "1098-E",
# "5498-SA", "W-2". Ally's API titles these "Form 1099-INT"; the page does not.
FORM_CODE_RE = re.compile(r"\b(?:1099|1098|5498|1042|W)-?[A-Z0-9]{0,4}\b")
TAX_TAB_RE = re.compile(r"^\s*tax\s*(forms?|documents?|center|info\w*)?\s*$", re.I)
ACS_API_RE = re.compile(r"/acs/v\d+/", re.I)

# Where a document list hides in a response, in order of preference.
DOC_LIST_KEYS = ("taxForms", "taxDocuments", "forms", "documents", "statements")
# Candidate field names on one record.
ID_KEYS = ("documentId", "id", "formId", "documentID")
NAME_KEYS = ("documentName", "formName", "formType", "documentType", "name", "title")
DATE_KEYS = ("uploadDate", "documentDate", "postedDate", "createdDate", "date")
YEAR_KEYS = ("taxYear", "year")


def click_tax_tab(page) -> Optional[bool]:
    """Open the tax area of the documents page. The control must clear the
    read-only guard like any other. False when absent, None if a press failed."""
    failed = False
    for role in ("tab", "link", "button"):
        try:
            loc = page.get_by_role(role, name=TAX_TAB_RE)
            n = min(loc.count(), 4)
        except Exception:
            failed = True
            continue
        for i in range(n):
            c = loc.nth(i)
            try:
                if not c.is_visible():
                    continue
                label = (c.inner_text(timeout=1000) or "").strip()
            except Exception:
                failed = True
                continue
            if not is_safe_control(label):
                continue
            try:
                c.click()
                page.wait_for_timeout(3000)
                dismiss_timeout(page)
                if role == "tab" and c.count() and c.get_attribute("aria-selected", timeout=1000) == "false":
                    failed = True
                    continue
                log.info("opened tax area via %s %r -> %s", role, shape_label(label), where_it_leads(page.url))
                return True
            except Exception as e:
                failed = True
                log.info("tax tab click failed: %s", error_kind(e))
    if failed:
        return None
    log.info("no tax tab found on the documents page")
    return False


def _find_doc_list(data):
    """(key, items) for the document array in a response, or (None, [])."""
    if not isinstance(data, dict):
        return None, []
    for key in DOC_LIST_KEYS:
        items = data.get(key)
        if isinstance(items, list) and items and isinstance(items[0], dict):
            return key, items
    # any other array of objects, so a renamed key still works
    for key, items in data.items():
        if isinstance(items, list) and items and isinstance(items[0], dict):
            return key, items
    return None, []


def _first_key(rec: dict, keys) -> str:
    for k in keys:
        v = rec.get(k)
        if v not in (None, "", []):
            return str(v).strip()
    return ""


def _normalize_tax_record(rec: dict) -> Optional[dict]:
    """One tax-form record -> the dict the orchestrator records, or None.

    Filed by TAX YEAR, not by the date Ally posted it. The 1099-INT for 2025
    is issued in January 2026, and an archive where the 2025 form sits under
    2026 is wrong in the only way that matters at tax time. taxYear is used
    when present (confirmed live: {"taxYear": 2025, "uploadDate":
    "2026-01-10"}); the posting date is only a fallback.
    """
    doc_id = _first_key(rec, ID_KEYS)
    title = _first_key(rec, NAME_KEYS) or "Tax Document"
    date, _ = parse_period_date(_first_key(rec, YEAR_KEYS))
    if not date:
        raw_date = _first_key(rec, DATE_KEYS)
        if re.match(r"\d{4}-\d{2}-\d{2}", raw_date or ""):
            date = raw_date[:10]
        else:
            date, _ = parse_period_date(raw_date or title)
    if not date:
        log.info("tax record with no usable date, skipped: keys=%s",
                 ",".join(sorted(rec.keys()))[:120])
        return None
    trust = re.sub(r"\s+", " ", (rec.get("trustName") or "")).strip()
    return {"documentId": doc_id, "date": date, "title": title,
            "account": trust, "ira": bool(rec.get("iraType")),
            # a corrected form supersedes the original and must not overwrite
            # it or be mistaken for it
            "corrected": bool(rec.get("corrected")),
            "label": "", "occurrence": 0, "ambiguous": False, "kind": "tax"}


def ally_collect_tax_via_api(page, *, unread=None) -> List[dict]:
    """Open the tax area and capture the SPA's own JSON. The tax response
    covers all years, even those the year picker does not offer."""
    captured: List[dict] = []
    seen_shapes: List[str] = []

    def on_resp(r):
        tax_call = False
        try:
            if not ACS_API_RE.search(r.url) or _statements_call(r.url):
                return
            # Other ACS requests can fail while the tax list opens normally.
            tax_call = bool(STATEMENTS_API_RE.search(r.url))
            if not 200 <= r.status < 300:
                if tax_call and unread is not None:
                    unread.append("the tax forms request failed")
                return
            if "json" not in (r.headers.get("content-type", "") or "").lower():
                return
            raw = r.text()
            if not raw.strip():
                return
            body = whole_json(json.loads(raw))
            key, items = _find_doc_list(body)
            if items:
                captured.extend(items)
                shape = f"{r.url.split('?')[0]} key={key} fields={','.join(sorted(items[0].keys()))}"
                if shape not in seen_shapes:
                    seen_shapes.append(shape)
                    # The address as its shape, since a path can carry an id.
                    log.info("tax payload at %s key=%s fields=%s",
                             shape_url(r.url, query=False)[:120], key,
                             ",".join(sorted(items[0].keys()))[:120])
        except json.JSONDecodeError:
            pass  # An unrecognized answer need not contain tax forms.
        except Exception as e:
            if tax_call and unread is not None:
                log.info("reading a tax forms response failed (%s)", type(e).__name__)
                unread.append("a tax forms response could not be read")

    # Some accounts have no tax tab, and an off-season answer can be empty.
    if not ensure_statements(page):
        return []
    page.on("response", on_resp)
    try:
        opened = click_tax_tab(page)
        if opened:
            page.wait_for_timeout(2500)
            sel, years = year_select(page)
            if sel is not None and years:
                for y in sorted(years):
                    if _select_option(page, sel, y):
                        page.wait_for_timeout(1200)
        elif opened is None and unread is not None:
            unread.append("the tax forms tab could not be opened")
    except Exception as e:
        if unread is None:
            raise
        log.info("reading the tax forms list failed (%s)", type(e).__name__)
        unread.append("the tax forms list could not be read")
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass

    out, seen = [], set()
    for rec in captured:
        norm = _normalize_tax_record(rec)
        if not norm:
            continue
        key = norm["documentId"] or f"{norm['date']}|{norm['title']}"
        if key in seen:
            continue
        seen.add(key)
        out.append(norm)

    # Same guard as statements: if two forms would land on the same name,
    # number them so neither silently overwrites the other.
    groups: dict = {}
    for rec in out:
        groups.setdefault((rec["date"], rec["title"], rec["account"],
                           rec["corrected"]), []).append(rec)
    for sibs in groups.values():
        for i, rec in enumerate(sibs):
            rec["occurrence"] = i
            rec["ambiguous"] = len(sibs) > 1

    out.sort(key=lambda r: r["date"], reverse=True)
    log.info("tax forms found: %d", len(out))
    return out


def _find_tax_row_control(page, title: str, account: str = "",
                          occurrence: int = 0):
    """The download control on the tax row for this form.

    The form name alone is NOT enough. Ally issues one 1099-INT per
    registration per tax year, and every one of them is titled "Form
    1099-INT" - so matching on the name found the first row every time and
    served the same PDF for both. (The served-id check caught exactly this: it
    compares the id asked for against the id Ally actually returned.)

    So the registration is matched first, exactly as statement rows are, and
    position within the year is the fallback for rows that carry no name.
    """
    needle = (title or "").strip()
    if not needle:
        return None
    # The row names the form as bare "1099-INT" while the API calls it "Form
    # 1099-INT", so matching on the API's title finds only the rows whose
    # registration text happens to contain the word "Form". Match on the form
    # CODE first - that is what actually appears in the row.
    code = FORM_CODE_RE.search(needle)
    short = re.sub(r"^\s*form\s+", "", needle, flags=re.I)
    short = re.sub(r"\s*(tax\s*)?(form|document)s?\s*$", "", short, flags=re.I).strip()

    # A row that could not be read stops the choosing. Its words used to
    # be taken as none, so a trust's form passed for a plain one, and a row
    # whose control could not be read was left out, which moved the next
    # form into its place (the census after CI run 36792330947).
    matches = []
    unread = False
    for candidate in [code.group(0) if code else "", short, needle]:
        if not candidate:
            continue
        try:
            rows = page.locator("tr, [role='row'], li").filter(has_text=candidate)
            n = min(rows.count(), 20)
        except Exception:
            unread = True
            break
        for i in range(n):
            row = rows.nth(i)
            ctrl, missed = _row_control_read(row)
            if ctrl is None:
                unread = unread or missed
                continue
            try:
                text = re.sub(r"\s+", " ", row.inner_text(timeout=800) or "")
            except Exception:
                unread = True
                continue
            matches.append((row, text))
        if matches or unread:
            break
    if unread:
        log.info("a tax row for %r could not be read, so none is taken by its place", shape_label(title))
        return None
    if not matches:
        log.info("no tax row found for %r", shape_label(title))
        return None

    if account:
        name = account[:24].strip().lower()
        for row, text in matches:
            if name and name in text.lower():
                return _row_download_control(row)
        log.info("no tax row for registration %r (%s)", shape_label(account[:40]), shape_label(title))
        return None

    # No registration on this record: take the Nth row that names none either,
    # so it can never collide with a registration-labeled form.
    plain = [(row, text) for row, text in matches
             if not re.search(r"\btrust\b", text, re.I)]
    if occurrence < len(plain):
        return _row_download_control(plain[occurrence][0])
    log.info("wanted tax form #%d of %d for %s - not present",
             occurrence + 1, len(plain), shape_label(title))
    return None


# ---------------------------------------------------------------------------
# Host allowlist. Added repo-wide after a review found this app would fetch or
# navigate to whatever URL a stored record or a page attribute contained, using
# the live signed-in session. Parsed, never a string prefix, so a lookalike
# host cannot walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {'ally.com'}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)
