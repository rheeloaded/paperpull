"""ALL Robinhood.com selectors, URLs, and page behavior live here.

When Robinhood changes its site, repair this file only.

SAFETY (this is a brokerage / crypto account):
  This module is strictly READ-ONLY. It navigates to the reports/statements
  and tax areas, reads a list of documents, and downloads the PDFs Robinhood
  already generated. It must NEVER activate any control that buys, sells,
  trades, places or cancels an order, transfers/withdraws/deposits money,
  moves or converts crypto, exercises options, closes a position, stakes, or
  changes any setting. FORBIDDEN_CONTROL_RE is the guard; a control must ALSO
  look like a document action (SAFE_DOC_CONTROL_RE) before it may be clicked.
  There is no code here that submits a form or confirms a dialog.

Documents are genuine PDF downloads (not rendered pages). Robinhood is a
heavy React SPA backed by a JSON API, so - like the USAA project - discovery
prefers capturing the documents API response, with table scraping as a
fallback. The selectors are verified against the live signed-in pages (see
the date recorded under this docstring). When the provider redesigns, run
`paperpull robinhood diagnose` and repair the FALLBACK entries + goto_documents URLs +
collect_documents_via_api matcher against Diagnostics/.
"""
# Site layer verified working against the live site: 2026-08
from __future__ import annotations

import html as _html
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from paperpull_core import shared_folder
from paperpull_core import pdf_reader
from paperpull_core import intake
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import checked as _checked_date
from paperpull_core.controls import click_next_page as _click_next_page
from paperpull_core.characters import whole_characters, whole_json
from paperpull_core.failure import error_kind
from paperpull_core.urls import where_it_leads
from paperpull_core.words import shape_label
from paperpull_core.closing_tabs import close_tab

log = logging.getLogger("robinhood_docs.site")

BASE = "https://robinhood.com"
URLS = {
    "home": f"{BASE}/",
    "login": f"{BASE}/login",
    # Document-area candidates (Robinhood moves these around). goto_documents
    # tries each; if none render a list, it uses whatever page is open.
    "documents": f"{BASE}/account/reports-and-statements/documents",
    "statements": f"{BASE}/account/reports-and-statements/statements",
    "documents_alt": f"{BASE}/documents",
    "tax_center": f"{BASE}/account/reports-and-statements/tax-center",
}
DOCUMENT_URL_CANDIDATES = [URLS["documents"], URLS["statements"],
                           URLS["documents_alt"], URLS["tax_center"]]

LOGIN_URL_MARKERS = ["/login", "/signin", "/sign-in", "/auth", "/mfa",
                     "/verification", "/challenge"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD - never click anything matching this. Tuned for a
# brokerage / crypto account.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(buy\b|sell\b|trade\b|place\s+order|review\s+order|submit\s+order|"
    r"cancel\s+order|market\s+order|limit\s+order|stop\s+order|"
    r"transfer|withdraw|deposit|wire\b|move\s+money|send\b|receive\b|"
    r"convert|swap\b|exchange\b|stake\b|unstake\b|earn\b|lend\b|"
    r"exercise|close\s+position|sell\s+all|liquidate|"
    r"options?\b|margin\b|borrow\b|gold\b|subscribe|"
    r"apply|open\s+\w*\s*account|fund\b|add\s+money|link\s+(bank|account)|"
    r"enable|disable|activate|\bchange\s+|\bedit\s+|\bupdate\s+|set\s+up|"
    r"delete|remove|close\s+account|beneficiar|password|"
    r"generate\s+report|create\s+report|generate\b|"
    r"confirm|continue|next\b|agree|accept|authorize)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|pdf|statement|document|1099|1042|"
    r"tax|report|export)", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "two-factor",
    "two-step", "authenticator", "confirm your identity", "verify your identity",
    "we sent a code", "device approval", "approve this login", "unusual",
    "are you a robot", "captcha", "let's verify", "check your email",
    "check your phone", "your session has expired", "log back in",
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "temporarily unavailable", "http error 429", "unusual traffic",
]

# ---------------------------------------------------------------------------
# Fallback selectors (repair after diagnose)
# ---------------------------------------------------------------------------
FALLBACK = {
    "doc_row": ("table tbody tr, [role='row'], [class*='documentRow'], "
                "[class*='DocumentRow'], [class*='row'][class*='document'], "
                "[data-testid*='document'], li[class*='document']"),
    "doc_link": ("a[href*='.pdf'], a[href*='document'], a[href*='statement'], "
                 "a[download], button[class*='download']"),
    "download_control": "a[download], a[href$='.pdf'], button:has-text('Download')",
    "page_ready": ("table, [role='row'], [class*='document'], [class*='statement'], "
                   "main, [role='main']"),
    "next_page": ("a[aria-label*='Next' i], button[aria-label*='Next' i], "
                  "[class*='next']"),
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


# The year a tax form prints for itself. Every 1099 names it beside the
# form, "2025 1099-DIV" or "Form 1099-B 2025", or in the words "Tax Year
# 2025". A year that is part of an amount, an id or a date is not one, so
# "2025.50", "2025-0045" and "2025/01" are ruled out, and so is a year with
# a letter or a digit against it.
_PRINTED_YEAR = r"(?<![\w.,$\-/])((?:19|20)\d{2})(?!\d|[.,\-/]\d)"
_PRINTED_TAX_YEAR_RES = (
    re.compile(r"\btax\s+year\s*:?\s*" + _PRINTED_YEAR, re.I),
    re.compile(_PRINTED_YEAR + r"\s+tax\s+(?:year|information|reporting)\b", re.I),
    re.compile(_PRINTED_YEAR + r"(?:\s*\*\s*|\s+)(?:consolidated\s+)?(?:form\s+)?"
               r"(?:1099|1042-?S|5498)\b", re.I),
    re.compile(r"\b(?:form\s+)?(?:1099|1042-?S|5498)(?:-[A-Z]{1,4})?\*?[ \t]+"
               + _PRINTED_YEAR, re.I),
)


def printed_tax_year(text: str, today=None) -> str:
    """The tax year a saved form prints, or "".

    For a form the page gave no year. The year most of those places name,
    when it is more than half of them, and only a year that has ended,
    since a form for a year still running does not exist yet. Anything
    less certain gives "", and the form keeps the name it has."""
    from collections import Counter
    from datetime import date as _date
    this_year = (today or _date.today()).year
    said = Counter()
    for rx in _PRINTED_TAX_YEAR_RES:
        for m in rx.finditer(text or ""):
            if int(m.group(1)) < this_year:
                said[m.group(1)] += 1
    if not said:
        return ""
    year, n = said.most_common(1)[0]
    return year if n * 2 > sum(said.values()) else ""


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


# ---------------------------------------------------------------------------
# Documents page
# ---------------------------------------------------------------------------

def goto_documents(page) -> bool:
    """Navigate to a document area. The page already open is checked
    FIRST, so one the person navigated to by hand is read as it is. The
    candidate loop used to run unconditionally, which replaced a hand
    opened page and, when every candidate missed, left the browser on a
    dead page outside the signed-in app (#30, found on Navy Federal, the
    same shape here)."""
    try:
        if (is_safe_url(page.url or "") and not looks_signed_out(page)
                and page.locator(FALLBACK["doc_row"]).count() > 1):
            return True
    except Exception:
        pass
    for url in DOCUMENT_URL_CANDIDATES:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            if looks_signed_out(page):
                return False
            try:
                page.wait_for_selector(FALLBACK["page_ready"], timeout=12000)
            except Exception:
                pass
            if page.locator(FALLBACK["doc_row"]).count() > 1:
                return True
        except Exception as e:
            log.info("documents URL %s failed: %s", where_it_leads(url), error_kind(e))
    try:
        link = page.get_by_role("link", name=re.compile(
            r"(documents?|statements?|reports?|tax)", re.I))
        if link.count() > 0:
            label = link.first.inner_text(timeout=1500) or ""
            if not FORBIDDEN_CONTROL_RE.search(label):
                link.first.click()
                page.wait_for_timeout(3000)
                return page.locator(FALLBACK["doc_row"]).count() > 1
    except Exception:
        pass
    return page.locator(FALLBACK["doc_row"]).count() > 1


def scroll_full_page(page, rounds: int = 8, delay_ms: int = 700) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(delay_ms)
        page.keyboard.press("End")
        page.wait_for_timeout(delay_ms)
    except Exception:
        pass


def to_front(page) -> None:
    """Bring the tab forward. A press waits for the control to hold still
    across two animation frames, and a tab in the background gets none, so
    a press in a tab behind another waited out its whole timeout on every
    View More and every download (seen 2026-10-09 with three tabs open).

    Called once each time the app opens a page, and not before every
    press, since in the person's own browser that pulled the app's tab in
    front of theirs every few seconds."""
    try:
        page.bring_to_front()
    except Exception:
        pass


def expand_all(page) -> bool:
    """Click 'View More' / 'Show more' repeatedly until the full list loads.
    Robinhood's 'View More' is an <a> link (not a button), so both roles are
    tried.

    True once no such control is left on the page. False when one could not
    be pressed, or was still there after sixty presses, since the list on
    the page may then be short, and a caller must not take it for the whole
    list."""
    pat = re.compile(r"^\s*(show|load|view|see)\s+more\s*$|^\s*view\s+all\s*$|^\s*older\s*$", re.I)
    for _ in range(60):
        clicked = False
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=pat)
                if loc.count() > 0 and loc.first.is_visible():
                    label = loc.first.inner_text(timeout=1000) or ""
                    if not FORBIDDEN_CONTROL_RE.search(label):
                        # A press that cannot land, the link under a consent
                        # layer say, raises once its time is up. It used to
                        # be swallowed, and the expanding ended there with
                        # the list cut short and nothing said. Now the list
                        # is said to be short.
                        try:
                            loc.first.click()
                        except Exception as e:
                            log.warning("View More could not be pressed (%s), so the list "
                                        "may be short", type(e).__name__)
                            return False
                        page.wait_for_timeout(1600)
                        clicked = True
                        break
            except Exception:
                continue
        if not clicked:
            return True
    log.warning("View More still showed after sixty presses, so the list may be short")
    return False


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
    # The tax year the page shows beside a tax form whose own name carries
    # none, "" otherwise. The download presses only a control of this year.
    tax_year: str = ""


_ROW_JS = r"""() => {
  const out = [];
  for (const tr of document.querySelectorAll('table tr, [role=row]')) {
    const tds = [...tr.querySelectorAll('td, [role=cell]')].map(c => (c.innerText || '').trim());
    if (tds.length < 2) continue;
    const link = tr.querySelector("a[href]");
    out.push({cells: tds.slice(0, 6),
              href: link ? link.getAttribute('href') : ''});
  }
  return out;
}"""


def collect_documents(page) -> List[RawDoc]:
    """Scrape document rows from the visible table/list (fallback path)."""
    docs: List[RawDoc] = []
    seen = set()
    try:
        rows = page.evaluate(_ROW_JS)
    except Exception:
        rows = []
    for i, r in enumerate(rows):
        cells = [c for c in (r.get("cells") or []) if c]
        if not cells:
            continue
        text = " | ".join(cells)
        has_date = parse_date(text) or MONTH_YEAR_RE.search(text) or YEAR_RE.search(text)
        href = r.get("href", "")
        if not (has_date or href or "download" in text.lower()):
            continue
        title = _html.unescape(cells[0])
        date_text = next((c for c in cells if parse_date(c) or MONTH_YEAR_RE.search(c)), "")
        key = (title, date_text, href, text[:60])
        if key in seen:
            continue
        seen.add(key)
        docs.append(RawDoc(title=re.sub(r"\s+", " ", title)[:200], date_text=date_text,
                           href=href, text=text[:400], row_index=i))
    return docs


def collect_documents_via_api(page) -> List[dict]:
    """Capture Robinhood's documents JSON API as the page loads/pages. Repair
    the URL/response matcher after diagnose. Returns raw document dicts."""
    batches: List[list] = []

    def on_resp(r):
        try:
            u = r.url
            if not re.search(r"document|statement|report", u, re.I):
                return
            if "json" not in (r.headers.get("content-type", "") or "").lower():
                return
            data = whole_json(json.loads(r.text()))
            # Robinhood list endpoints usually return {"results":[...]} or a
            # bare list. Accept either.
            items = None
            if isinstance(data, dict):
                for k in ("results", "documents", "data", "items"):
                    if isinstance(data.get(k), list):
                        items = data[k]
                        break
            elif isinstance(data, list):
                items = data
            if items:
                batches.append(items)
        except Exception:
            pass

    page.on("response", on_resp)
    try:
        goto_documents(page)
        page.wait_for_timeout(3500)
        last = -1
        stagnant = 0
        for _ in range(150):
            for _ in range(3):
                page.mouse.wheel(0, 5000)
                page.wait_for_timeout(700)
            advanced = next_page(page)
            total = sum(len(b) for b in batches)
            if total == last and not advanced:
                stagnant += 1
                if stagnant >= 3:
                    break
            else:
                stagnant = 0
                last = total
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass

    docs: dict = {}
    for batch in batches:
        for d in batch:
            if not isinstance(d, dict):
                continue
            did = d.get("id") or d.get("documentId") or d.get("url")
            if did and did not in docs:
                docs[did] = d
    return list(docs.values())


_BLOB_FETCH_JS = r"""async () => {
    const f = document.querySelector("iframe[src^='blob:']");
    if (!f || !f.src) return null;
    const r = await fetch(f.src);
    const buf = await ppRead(r);
    let s = ''; for (let i = 0; i < buf.length; i++) s += String.fromCharCode(buf[i]);
    return btoa(s);
}"""


def download_by_url(page, url: str, out_path) -> bool:
    """Download a document PDF from a direct/API URL. Handles both a real file
    download and an inline blob-iframe render."""
    if not url:
        return False
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    full = url if url.startswith("http") else BASE + url
    # A stored record must not be able to steer this anywhere but the
    # provider's own site. Before this check the value went straight to
    # page.goto in the signed-in tab.
    if not is_safe_url(full):
        log.error("refusing a URL that is not on this provider's host, at %s", where_it_leads(full))
        return False
    # try a genuine download first
    try:
        with page.expect_download(timeout=20000) as dl:
            try:
                page.goto(full)
            except Exception as e:
                if "download is starting" not in str(e).lower():
                    raise
        from paperpull_core.receipt_pdf import save_download
        save_download(dl.value, out_path)
        return True
    except Exception:
        pass
    # inline PDF (blob iframe) fallback
    try:
        page.wait_for_selector("iframe[src^='blob:']", timeout=15000)
        page.wait_for_timeout(1200)
        b64 = intake.evaluate(page, _BLOB_FETCH_JS)
        if b64:
            data = intake.decode(b64)
            if b"%PDF-" in data[:1024]:
                shared_folder.write_bytes(out_path, data)
                return True
    except Exception as e:
        log.info("download_by_url blob fallback failed for %s: %s", where_it_leads(url), error_kind(e))
    return False


# ---------------------------------------------------------------------------
# Robinhood document pages (verified 2026-07). Each document is an
# <a download href="#"> whose own text is the title (statements) or whose
# ancestor holds the title (tax "Download PDF"). Clicking it fires a real
# download event. Statements live on per-account pages; tax docs on the tax
# center. Trade confirmations are intentionally not listed here (out of scope).
# ---------------------------------------------------------------------------
# Every statements page this app reads, with the account each belongs to as
# a file name says it. The individual investing account says nothing,
# because every statement saved before a second page was read is keyed and
# named without one, and a key that changed would fetch them all again.
#
# Robinhood Crypto statements were left out when this app was built, only
# because the account it was built on does not trade crypto. A tester who
# does got none of them (#62). The page was on this list before and is read
# the same way as the individual one, under the same guards.
#
# The Retirement page (IRA statements) was likewise missing. The hub at
# /account/reports-statements lists Individual, Retirement, Crypto and Tax,
# and an account with an IRA got none of its statements (seen 2026-10-09,
# ten download links on the page before View More). It is read only when it
# names a retirement account of its own (names_account).
STATEMENT_PAGES = [
    (f"{BASE}/account/reports-statements/individual", ""),
    (f"{BASE}/account/reports-statements/retirement", "Retirement"),
    (f"{BASE}/account/reports-statements/crypto", "Crypto"),
]
STATEMENT_URLS = [url for url, _account in STATEMENT_PAGES]
TAX_URL = f"{BASE}/account/reports-statements/tax"


def document_source_urls() -> List[Tuple[str, str]]:
    """(url, source_label) pairs to scan for downloadable documents."""
    pairs = [(u, f"{a.lower()} statements" if a else "statements")
             for u, a in STATEMENT_PAGES]
    pairs.append((TAX_URL, "tax"))
    return pairs


# The account pages that may list more than one account of their kind. A
# person can hold a traditional and a Roth IRA, and both are on the
# retirement page, with nothing this app reads yet to tell a statement of
# one from the same month's of the other. Such a page that shows a title
# twice is not read (cmd_discover).
SHARED_PAGES = {"Retirement"}


def account_for(source_url: str) -> str:
    """The account a statements page belongs to. "" for the individual
    investing page, and for any page that is not a statements page."""
    return dict(STATEMENT_PAGES).get(source_url or "", "")


# An account page that has to name its own account before it is read or
# pressed on, with the words that name it. Robinhood may show an account
# without a retirement account the individual list at the retirement
# address, as the crypto address did (#62), and those statements would be
# read and saved again as retirement statements. The crypto page is told
# apart from the individual one by its list instead, as it always was.
ACCOUNT_NAMES = {
    "Retirement": re.compile(r"(?i:\bretirement\b)|\bIRAs?\b"),
}
# Words that name an account other than the one asked for. A page whose
# headings name one is not taken for that account's own page, whatever else
# it says. An "Individual Retirement Account" is a retirement account.
_OTHER_ACCOUNT_RE = re.compile(r"\bindividual\b(?!\s+retirement)|\bcrypto\b", re.I)

# The headings in the page's main region, the part that is the page itself,
# leaving out any inside a link, a button, a tab or the navigation, which
# on these pages name every account. None when the page has no main region.
_HEADINGS_JS = r"""() => {
  const region = document.querySelector('main, [role=main]');
  if (!region) return null;
  const out = [];
  for (const h of region.querySelectorAll('h1, h2, h3, h4, [role=heading]')) {
    if (h.closest('nav, a, button, [role=navigation], [role=tablist], [role=tab], [role=menu], [role=link], [role=button]')) continue;
    if (!h.getClientRects().length) continue;
    const t = (h.innerText || '').replace(/\s+/g, ' ').trim();
    if (t) out.push(t.slice(0, 200));
  }
  return out;
}"""


def names_account(page, account: str) -> bool:
    """Whether the page in front of the app names `account` as its own, by
    a heading in its main region, or, where no heading names it, by the
    title of every statement it lists. True for an account no words are
    kept for, which is read as it always was. False when the headings
    cannot be read, when any heading or statement names another account,
    and when neither the headings nor the statements name this one. A
    heading that seems to name it, a Retirement offer or a holder called
    Ira drawn in capitals, never lets through a list whose statements name
    another account.

    Only headings and titles. A tab or a link that says Retirement is on
    every page of the statements hub, and the one for the address open is
    marked as chosen by the address, whatever list the page shows under it.
    On a real account the only heading on every statements page was the
    account holder's name, so the retirement page was never read. Each
    statement's own title named its account there, "Consolidated IRA
    Statement" on the retirement page and "Individual Investing Account
    Statement" on the individual one. So the page is its account's own when
    it lists at least one statement and every one names that account and
    none names another, read as the list is read (_COLLECT_JS), so they are
    the statements the app would read and press. The individual list shown
    at the retirement address names the individual account and is not."""
    words = ACCOUNT_NAMES.get(account or "")
    if words is None:
        return True
    try:
        headings = page.evaluate(_HEADINGS_JS)
    except Exception:
        return False
    if not isinstance(headings, list):
        return False
    said = [str(h) for h in headings]
    titles = _listed_titles(page)
    if any(_OTHER_ACCOUNT_RE.search(t) for t in said + titles):
        return False
    if any(words.search(h) for h in said):
        return True
    return bool(titles) and all(words.search(t) for t in titles)


def _listed_titles(page) -> list:
    """The title of every document the page lists, read as the list is
    read, or [] when it cannot be read."""
    try:
        items = page.evaluate(_COLLECT_JS, False)
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    return [str(it.get("title") or "") for it in items
            if isinstance(it, dict) and it.get("is_pdf")]


def at_address(current: str, wanted: str) -> bool:
    """True when the tab is on the page it was sent to.

    The query and the fragment may differ, the host and the path may not.
    An address Robinhood sends elsewhere, an account without crypto say,
    is not the page that was asked for, and what it lists is not read as
    that page's documents."""
    from urllib.parse import urlparse
    try:
        now, want = urlparse(current or ""), urlparse(wanted or "")
    except ValueError:
        return False
    return (now.scheme == want.scheme and bool(want.hostname)
            and (now.hostname or "").lower() == want.hostname.lower()
            and now.path.rstrip("/") == want.path.rstrip("/"))


# What discovery and the download both run in the page, so the control that
# is pressed is always the one that was listed.
#
# A tax form's title line does not always carry its year. Robinhood can
# show "Consolidated 1099" with the year somewhere else. Read from the title
# alone the form had no date, and the file was named 0000-00-00 (#62).
# Forms of different years that share a title were also one document, since
# they were told apart by the title alone, so all but the first were dropped
# without a word.
#
# Only on the tax page, and only words that name a tax year as such, "Tax
# year 2025", "2025 tax year", "2025 tax documents" or "Tax forms for 2025".
# A bare year is not one. It can be when a form came out, and "2025 tax
# season" is the season a 2024 form is filed in. Nor is a year inside an id
# or an account, "Account ID 2023-0045" or "(...2021)". A form nothing
# names a tax year for keeps no date rather than a guessed one, and the
# year it prints is read once it is saved.
#
# taxYearOf reads the year in this order, and gives "" rather than guess.
#   1. The form's own card, the nearest box around its control that holds
#      its title and something more, and no other form's control. A card
#      that names two tax years names none.
#   2. The nearest text above the control, outside every other form's card,
#      that is such words and nothing else, or a heading holding them with
#      no date beside them. One among several, tabs or buttons or a
#      dropdown, counts only when it is the chosen one, since the last tab
#      before the list is the nearest and says nothing.
_PAGE_JS_LIB = r"""
  const TITLE_RE = /([A-Z][a-z]+ \d{4}[^\n]*Statement|[^\n]*Consolidated[^\n]*1099[^\n]*|[^\n]*Form 1099[^\n]*|[^\n]*\b1099\b[^\n]*|[^\n]*\b1042-?S\b[^\n]*|[^\n]*\b5498\b[^\n]*)/;
  const TAX_TITLE_RE = /\b(1099|1042-?S|5498)\b/i;
  const ANY_YEAR_RE = /\b(19|20)\d{2}\b/;
  // A year written as a year, and never part of an id, an account or a date.
  const Y = String.raw`(?<![\w.\-\/])((?:19|20)\d{2})(?!\d|[.\-\/]\d)`;
  const NAMED = [
    String.raw`tax\s+year\s*:?\s*` + Y,
    Y + String.raw`\s+tax\s+(?:year|documents?|forms?)\b`,
    String.raw`tax\s+(?:documents?|forms?)\s+for\s+` + Y,
  ];
  const PHRASES = NAMED.map(p => new RegExp(String.raw`\b` + p, 'gi'));
  const YEAR_HEADING = new RegExp(String.raw`^(?:` + NAMED.join('|') + String.raw`)\s*[\u25BE\u25BC\u2304\u02C5]?$`, 'i');
  const A_DATE = /\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2}\b|\b\d{1,2}[\/.-]\d{1,2}[\/.-]\d{2,4}\b/i;

  function ownLabel(el) {
    return ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '')).trim();
  }
  function isPdfControl(el) {
    const own = ownLabel(el);
    if (/download\s*csv/i.test(own)) return false;
    if (/download\s*pdf/i.test(own)) return true;
    return el.hasAttribute('download') && TITLE_RE.test(own);
  }
  function holdsAnother(node, el) {
    for (const c of node.querySelectorAll('a[download], a, button, [role=button]')) {
      if (c === el || c.contains(el) || el.contains(c)) continue;
      if (isPdfControl(c)) return true;
    }
    return false;
  }
  function textOf(node) {
    let t = node.innerText || '';
    for (const s of node.querySelectorAll('select, [role=listbox], [role=menu]')) {
      const st = s.innerText || '';
      if (st.trim()) t = t.split(st).join('\n');
    }
    return t;
  }
  // The tax year the text names as such, null when it names two,
  // undefined when it names none.
  function yearIn(text) {
    const said = new Set();
    for (const re of PHRASES) for (const m of text.matchAll(re)) said.add(m[1]);
    if (said.size > 1) return null;
    if (said.size === 1) return [...said][0];
    return undefined;
  }
  function cardOf(el) {
    let node = el;
    for (let i = 0; i < 8 && node && node !== document.body; i++) {
      const t = node.innerText || '';
      if (TITLE_RE.test(t) && t.split('\n').filter(s => s.trim()).length > 1) {
        if (t.length > 600 || holdsAnother(node, el)) return null;
        return node;
      }
      node = node.parentElement;
    }
    return null;
  }
  function labelOf(e) {
    if (e.tagName === 'SELECT') {
      const o = e.options[e.selectedIndex];
      return o ? o.text.replace(/\s+/g, ' ').trim() : '';
    }
    if (e.closest('select')) return '';
    return (e.innerText || '').replace(/\s+/g, ' ').trim();
  }
  function isHeading(e) {
    return /^H[1-6]$/.test(e.tagName) || e.getAttribute('role') === 'heading'
      || e.tagName === 'LEGEND' || e.tagName === 'CAPTION';
  }
  function isChoice(e) {
    if (e.tagName === 'SELECT') return true;
    if (e.closest('[role=tablist], [role=radiogroup], [role=listbox], [role=menu], [role=menubar]')) return true;
    if (e.closest('[role=tab], [role=radio], [role=option], [role=menuitemradio]')) return true;
    const box = e.closest('button, a, [role=button], label, li') || e;
    for (const s of [box.previousElementSibling, box.nextElementSibling]) {
      if (s && YEAR_HEADING.test(labelOf(s))) return true;
    }
    return false;
  }
  function isChosen(e) {
    if (e.tagName === 'SELECT') return true;
    let n = e;
    for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
      for (const a of ['aria-selected', 'aria-checked', 'aria-pressed']) {
        if (n.getAttribute(a) === 'true') return true;
      }
      const cur = n.getAttribute('aria-current');
      if (cur && cur !== 'false') return true;
      if (n.tagName === 'LABEL' && n.querySelector('input:checked')) return true;
    }
    return false;
  }
  function inAnotherCard(e, el) {
    for (let n = e; n && n !== document.body; n = n.parentElement) {
      if (n.contains(el)) return false;
      if (holdsAnother(n, el)) return true;
    }
    return false;
  }
  function headingYear(el) {
    const all = Array.from(document.body.querySelectorAll('*'));
    for (let i = all.indexOf(el) - 1; i >= 0; i--) {
      const e = all[i];
      if (e.contains(el)) continue;
      if (e.tagName !== 'SELECT' && !e.getClientRects().length) continue;
      const text = labelOf(e);
      if (!text || text.length > 80) continue;
      if (!YEAR_HEADING.test(text) && !(isHeading(e) && !A_DATE.test(text))) continue;
      const y = yearIn(text);
      if (y === null) return '';
      if (!y) continue;
      if (inAnotherCard(e, el)) continue;
      if (isChoice(e) && !isChosen(e)) continue;
      return y;
    }
    return '';
  }
  function taxYearOf(el) {
    const card = cardOf(el);
    if (card) {
      const y = yearIn(textOf(card));
      if (y === null) return '';
      if (y) return y;
    }
    return headingYear(el);
  }
"""

_COLLECT_JS = r"""(readYears) => {""" + _PAGE_JS_LIB + r"""
  const out = [];
  const seen = new Set();
  const shownKeys = new Set();
  for (const el of document.querySelectorAll("a[download], a, button, [role=button]")) {
    const own = ((el.innerText||'') + ' ' + (el.getAttribute('aria-label')||'')).trim();
    const hasDlAttr = el.hasAttribute('download');
    // "Download HTML" is a statement served as a web page, as some months
    // of an account are. It is listed like a PDF and rendered to one when taken.
    const isPdfBtn = /download\s*(pdf|html)/i.test(own);
    const isCsvBtn = /download\s*csv/i.test(own);
    let title = '', is_pdf = false;
    if (hasDlAttr && !isCsvBtn && TITLE_RE.test(own)) {
      // statement link: <a download> whose own text IS the title
      title = own; is_pdf = true;
    } else if (isPdfBtn) {
      // tax 'Download PDF' button: the title lives in an ancestor
      let node = el;
      for (let i = 0; i < 12 && node; i++) {
        node = node.parentElement;
        const m = ((node && node.innerText) || '').match(TITLE_RE);
        if (m) { title = m[1]; break; }
      }
      is_pdf = true;
    } else {
      continue;  // CSV buttons, plain title links, nav, etc.
    }
    title = title.replace(/\s+/g, ' ').replace(/\s*Download (PDF|CSV|HTML)\s*/gi, ' ').trim();
    if (!title || title.length < 4) continue;
    // On the tax page, a tax form whose name has no year is one document
    // per tax year it is shown under. Everything else, and everything on
    // any other page, is told apart by its title, as before. A reading that
    // fails leaves the form undated, never the page unread.
    let year = '';
    if (readYears && TAX_TITLE_RE.test(title) && !ANY_YEAR_RE.test(title)) {
      try { year = taxYearOf(el) || ''; } catch (e) { year = ''; }
    }
    const key = title.toLowerCase() + (year ? '|' + year : '');
    // A title shown again is one document, as before. A second control of
    // it that shows beside one that shows is passed on as a repeat, so a
    // page that lists two accounts' statements under one title is not read
    // as one account's. A hidden twin of a control that shows is no repeat.
    const shown = el.getClientRects().length > 0;
    if (seen.has(key)) {
      if (shown && shownKeys.has(key)) out.push({title: title.slice(0, 160), is_pdf, year, repeat: true});
      if (shown) shownKeys.add(key);
      continue;
    }
    seen.add(key);
    if (shown) shownKeys.add(key);
    out.push({title: title.slice(0, 160), is_pdf, year});
  }
  return out;
}"""

TAX_TITLE_RE = re.compile(r"\b(1099|1042-?S|5498)\b", re.I)


def tax_year_of(title: str, year, today=None) -> str:
    """The year the page showed beside a tax form, when the form's title
    carries none, or "".

    Only a year that has ended. A form for a year still running does not
    exist yet, so a year that has not ended is some other date's year, an
    issue date or the copyright line, and is never believed."""
    from datetime import date as _date
    year = str(year or "").strip()
    if not TAX_TITLE_RE.search(title or "") or not re.fullmatch(r"(19|20)\d{2}", year):
        return ""
    if int(year) >= (today or _date.today()).year:
        return ""
    return year


class Listed(list):
    """The documents a page lists, and in `repeated` each title it showed
    on a second control beside one that shows, once."""

    def __init__(self, docs=(), repeated=()):
        super().__init__(docs)
        self.repeated = list(repeated)


def collect_download_docs(page, tax_page: bool = False) -> Listed:
    """Every downloadable PDF document on the current page (skips CSV-only
    items like the tax transactions export).

    `tax_page` is True only for the tax documents page, the one page where
    what surrounds a tax form is read for its year. A form a statements
    page lists is dated by its title alone, as it always was, because the
    years around it there are statement years.

    A title shown twice is one document, as it always was, and is said in
    `repeated` as well, for a page that may list two accounts."""
    docs: List[RawDoc] = []
    repeated: List[str] = []
    try:
        items = page.evaluate(_COLLECT_JS, bool(tax_page))
    except Exception:
        items = []
    for it in items:
        if not it.get("is_pdf"):
            continue
        title = _html.unescape(it.get("title", "")).strip()
        if not title:
            continue
        if it.get("repeat"):
            if title not in repeated:
                repeated.append(title)
            continue
        date_text, _ = parse_period_date(title)
        # A tax form whose own title names no date is filed at the end of
        # the tax year the page shows beside it, the way this app files
        # every tax form whose title does name its year.
        tax_year = "" if (date_text or not tax_page) else tax_year_of(title, it.get("year"))
        if tax_year:
            date_text = f"{tax_year}-12-31"
        docs.append(RawDoc(title=title[:200], date_text=date_text or "",
                           href="", text=title, kind="doc", tax_year=tax_year))
    # A title shown with a year and also without one is kept once, with the
    # year. Told apart by the title alone it was always one document, and the
    # undated one would press the first control of that title, whatever its
    # year, and save a second copy of it as 0000-00-00.
    dated = {d.title for d in docs if d.tax_year}
    return Listed([d for d in docs if d.date_text or d.title not in dated], repeated)


_PICK_ATTR = "data-paperpull-pick"

# Whether a control is the one for the title. Its own label says the title,
# or, when its own label names no statement or form at all, a tax form's
# Download PDF say, its own card says it. The card is the nearest box around
# it that holds a document's title and no other document's control (cardOf).
# The nearest box with any text at all used to do, and on a page of sibling
# statement links that box is the whole list, which says every title, so
# January's link would be pressed for February and saved as February for
# good.
_SAYS_TITLE_JS = r"""
  function saysTitle(el, own, want) {
    if (own.toLowerCase().includes(want)) return true;
    if (TITLE_RE.test(own)) return false;
    const card = cardOf(el);
    return !!card && (card.innerText || '').toLowerCase().includes(want);
  }
"""

# The first control, in document order, that says the title (saysTitle),
# and that offers a download (a download attribute, or the word in its own
# label), skipping CSV. One pass in the page, where the old loop asked the
# browser three times for each of up to four hundred controls, which was
# most of a document's half minute. The control found is marked with an
# attribute carrying a one-time token, so it is found again by that mark
# and not by its place in a list a re-render can shuffle. A re-render that
# rebuilds the node drops the mark, and nothing is pressed. The whole label
# comes back, never a prefix, so the guard reads all of it.
_FIND_CONTROL_JS = r"""([needle, year, token, attr]) => {""" + _PAGE_JS_LIB + _SAYS_TITLE_JS + r"""
  for (const old of document.querySelectorAll('[' + attr + ']')) old.removeAttribute(attr);
  const want = needle.toLowerCase();
  const els = [...document.querySelectorAll("a[download], a, button, [role='button']")].slice(0, 400);
  for (let i = 0; i < els.length; i++) {
    const el = els[i];
    const own = ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '')).trim();
    const hasDl = el.hasAttribute('download');
    if (!(hasDl || /download/i.test(own))) continue;
    if (/csv/i.test(own)) continue;
    if (!saysTitle(el, own, want)) continue;
    if (year) { let shown = ''; try { shown = taxYearOf(el) || ''; } catch (e) { shown = ''; } if (shown !== year) continue; }
    el.setAttribute(attr, token);
    return {own: own, hasDl: hasDl};
  }
  return null;
}"""

# Run on the marked element just before it is pressed, the same predicate
# the pass applied, read again from the live page. False means the page
# changed.
_VERIFY_CONTROL_JS = r"""(el, [needle, year, own]) => {""" + _PAGE_JS_LIB + _SAYS_TITLE_JS + r"""
  const now = ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '')).trim();
  if (now.replace(/\s+/g, ' ') !== own.replace(/\s+/g, ' ')) return false;
  const hasDl = el.hasAttribute('download');
  if (!(hasDl || /download/i.test(now))) return false;
  if (/csv/i.test(now)) return false;
  if (!saysTitle(el, now, needle.toLowerCase())) return false;
  if (year) { let shown = ''; try { shown = taxYearOf(el) || ''; } catch (e) { shown = ''; } if (shown !== year) return false; }
  return true;
}"""


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def find_control(page, title: str, year: str = ""):
    """The download control for `title`, or None (see find_control_with_label)."""
    found = find_control_with_label(page, title, year)
    return found[0] if found else None


def find_control_with_label(page, title: str, year: str = ""):
    """The download control for `title`, or None. Found in one pass in the
    page and marked there, then checked here against the guard with its
    whole label, never a forbidden label unless the control is a plain
    download link, and never a CSV. Located again by its mark, and the
    whole predicate is read once more from the live element right before
    it is handed back, so a page that changed in between presses nothing."""
    import secrets
    needle = _squash(title)[:30]
    if not needle:
        return None
    token = secrets.token_hex(8)
    try:
        hit = page.evaluate(_FIND_CONTROL_JS, [needle, year or "", token, _PICK_ATTR])
    except Exception:
        hit = None
    if not hit:
        return None
    own = str(hit.get("own") or "")
    has_dl_attr = bool(hit.get("hasDl"))
    if not (has_dl_attr or re.search(r"download", own, re.I)):
        return None
    if re.search(r"csv", own, re.I):
        return None
    if FORBIDDEN_CONTROL_RE.search(own) and not has_dl_attr:
        return None
    el = page.locator('[%s="%s"]' % (_PICK_ATTR, token))
    try:
        if el.count() != 1:
            return None
        # The node itself, not a locator. A locator is resolved again at the
        # press, and a page that re-rendered in between could put another
        # node under the same mark. A handle is bound to this one node, and
        # if the page replaces it the press fails instead of landing
        # elsewhere.
        handle = el.first.element_handle(timeout=5000)
        if handle is None:
            return None
        if not handle.evaluate(_VERIFY_CONTROL_JS, [needle, year or "", own]):
            return None
    except Exception:
        return None
    return handle, own


def has_control(page, title: str, year: str = "") -> bool:
    """Whether the page as it stands shows the download control for `title`,
    so a statements page already open and expanded is not opened again."""
    return find_control(page, title, year) is not None


def challenge_text(page) -> Optional[str]:
    """A security or throttling prompt in the page's visible text, read
    whether or not document rows are showing. detect_security_challenge
    trusts a page with rows, which is right after a fresh open and wrong
    for a page kept open across documents, where a prompt can land over the
    rows. Used before a kept page is pressed on again."""
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        body = ""
    # The whole body, not its first lines, since a prompt over a long list
    # of statements comes after the list in the page's text.
    hay = title + "\n" + body
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting detected: '{m}'"
    return None


def download_named(page, title: str, out_path, year: str = ""):
    """Click the download control for the document whose title matches, and
    capture the resulting download event to out_path. Answers False when
    nothing was saved, RENDERED for a statement rendered from HTML, and True
    otherwise.

    `year` is the tax year discovery read beside a form whose title has
    none. Forms of several years can share one title, so only a control the
    same reading places in that year is pressed, and no control at all is
    pressed when none is."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    found = find_control_with_label(page, title, year)
    if found is None:
        log.info("download control not found for %r%s", shape_label(title),
                 f" of tax year {year}" if year else "")
        return False
    control, label = found
    return _click_and_capture(page, control, title, out_path, label=label)


# Robinhood changed how a statement is served, some time between August and
# September 2026. The "Download PDF" control is now an <a href="#"> whose
# click handler calls
#     https://api.robinhood.com/documents/<id>/download/?redirect=false
# which answers with JSON, {"download_url": "https://mountain-storage.s3
# .amazonaws.com/...?response-content-type=application/pdf&..."}, a pre-signed
# link. The page then opens that link in a NEW TAB. No browser download event
# is ever fired, so a 45 second wait for one timed out on every new statement
# while the older ones skipped as already done, which is exactly how it looked
# in the panel.
#
# So both are watched. A download event, if Robinhood ever goes back to one,
# and that JSON response, from which the PDF is fetched directly. Any tab the
# site opens is closed again, because three of them were left behind per run.
#
# The pre-signed link points at Amazon S3, not robinhood.com, so it fails the
# app's own host check by design. It is allowed through a separate, narrower
# check that matches ONE exact host, the bucket Robinhood's own API names, and
# only for a URL that arrived inside that API's response. A wildcard on
# amazonaws.com would let any bucket anyone controls through.
DOCUMENT_STORE_HOSTS = {"mountain-storage.s3.amazonaws.com"}
_DOWNLOAD_API_RE = re.compile(r"^https://api\.robinhood\.com/documents/[^/]+/download/")


def is_document_store_url(url: str) -> bool:
    """True only for an https URL on the exact bucket host Robinhood's own
    API hands back. Exact equality, never a suffix, never a wildcard."""
    from urllib.parse import urlparse
    try:
        got = urlparse(url or "")
    except ValueError:
        return False
    if got.scheme != "https" or not got.hostname:
        return False
    if got.username or got.password:
        return False
    return got.hostname.lower().rstrip(".") in DOCUMENT_STORE_HOSTS


def _click_and_capture(page, control, title: str, out_path, label: str = ""):
    """Click a download control and take the PDF however Robinhood serves it.
    Answers as keep_fetched does."""
    import json as _json
    import time as _time
    from paperpull_core.receipt_pdf import save_download

    got = {"download": None, "response": None}
    popups = []
    # Answers are taken until the press has one, and not while its tab is
    # waited for after it, so a second answer then cannot replace the one
    # the press heard.
    hearing = {"answers": True}

    def on_download(d):
        if hearing["answers"]:
            got["download"] = d

    def on_response(r):
        try:
            if hearing["answers"] and r.status == 200 and _DOWNLOAD_API_RE.match(r.url):
                got["response"] = r
        except Exception:
            pass

    def on_page(p):
        # A plain function, not list.append. Playwright tags the handler it
        # is given with an attribute, and a bound builtin cannot carry one.
        popups.append(p)

    ctx = page.context
    page.on("download", on_download)
    page.on("response", on_response)
    ctx.on("page", on_page)
    try:
        control.click()
        deadline = _time.time() + 45
        while _time.time() < deadline and not (got["download"] or got["response"]):
            page.wait_for_timeout(250)
        hearing["answers"] = False
        if got["response"] is not None and not popups:
            # The page opens the link in a new tab only once it has the
            # answer, so that tab reaches Playwright after this press heard
            # the answer. In 3 presses of 40 on a made-up page doing what
            # the recording showed, it came after the closing below had run
            # and stayed open. It is waited for, five seconds at most, by
            # looking at what on_page heard, which a tab announced before
            # the wait began is in as well.
            until = _time.time() + 5
            while not popups and _time.time() < until:
                page.wait_for_timeout(100)
            if not popups:
                log.info("no tab opened for %r after its answer", shape_label(title))
    except Exception as e:
        log.info("download click failed for %r: %s", shape_label(title), error_kind(e))
        return False
    finally:
        try:
            page.remove_listener("download", on_download)
            page.remove_listener("response", on_response)
            ctx.remove_listener("page", on_page)
        except Exception:
            pass
        # The site opens the PDF in a new tab. It is not the tab we work in
        # and it must not pile up.
        for p in popups:
            try:
                close_tab(p)
            except Exception:
                pass

    if got["download"] is not None:
        try:
            save_download(got["download"], out_path)
            return True
        except Exception as e:
            log.info("saving the download for %r failed: %s", shape_label(title), error_kind(e))
            return False

    if got["response"] is None:
        log.info("no download event and no document response for %r within 45s",
                 shape_label(title))
        return False

    try:
        body = whole_json(_json.loads(got["response"].text() or "{}"))
    except Exception as e:
        log.info("document response for %r was not JSON: %s", shape_label(title), error_kind(e))
        return False
    url = str((body or {}).get("download_url") or "")
    if not is_document_store_url(url):
        # Where the link leads, never the link, which is signed. It is what
        # says whether a page serves its documents from another bucket, which
        # a statements page read for the first time might.
        log.error("refusing to fetch %r from an unexpected host, at %s", shape_label(title),
                  where_it_leads(url))
        return False
    try:
        # page.request shares the browser's cookie jar, and left to itself it
        # follows redirects anywhere with those cookies. The link is
        # pre-signed so it needs neither, and no redirect is followed. This
        # is the one fetch path in Playwright that returns raw bytes without
        # a download event, which is the whole point.
        resp = page.request.get(url, max_redirects=0, timeout=60000)
        data = intake.body(resp) if resp.ok else b""
    except Exception as e:
        log.info("fetching the PDF for %r failed: %s", shape_label(title), error_kind(e))
        return False
    return keep_fetched(page, data, title, out_path, label=label)


# Robinhood serves some months of an account's statements as HTML only: the
# row's control reads "Download HTML" and the pre-signed link answers a web
# page, not a PDF. Those used to be refused as "not a PDF" and sent to manual
# review every run (three months of an individual account, October 2026). The
# page is the statement, so it is rendered to PDF through the core's inert
# print path: active content stripped, drawn in a fresh context with
# JavaScript off and none of the session's cookies, robinhood.com as its base.
# It is kept only when what came out is a PDF whose text names the statement's
# month and year, and written beside the target first so a half-made file is
# never left in Statements.
HTML_CONTROL_RE = re.compile(r"\bdownload\s+html\s*$", re.I)
# What keep_fetched, and so download_named, answers for a statement it
# rendered from HTML rather than took as a PDF. True to an "if", like True.
RENDERED = "rendered"
_MONTH_YEAR_IN_TITLE_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+((?:19|20)\d{2})\b", re.I)


def looks_like_html(data: bytes) -> bool:
    head = (data or b"")[:2048].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html") or b"<html" in head


_MONTH_NUMBERS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


_MONTH_FULL = {"jan": "january", "feb": "february", "mar": "march", "apr": "april", "may": "may",
               "jun": "june", "jul": "july", "aug": "august", "sep": "september", "oct": "october",
               "nov": "november", "dec": "december"}
_MONTH_WORD = r"(?:%s|sept)" % "|".join(sorted(
    set(_MONTH_FULL) | set(_MONTH_FULL.values()), key=len, reverse=True))
# One printed date: 01/31/2026, 2026-01-31, or January 31, 2026 (Jan. 31st, 2026).
_DATE = (r"(?:\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}|\b%s\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"
         % _MONTH_WORD)
# A period's end: the second date of a range printed under the words
# "period" or "statement", or the date after "period ending" or "statement
# ended". Never a date alone, nor a range of anything else, which is as often
# trade dates, an opening balance's day or the day the page was made. The
# label may sit a line above its dates, but no other label between them.
_OTHER_LABEL = r"trade|generated|as\s+of|balance|settle|activity|transaction"
_LABEL_TO_DATE = r"(?:(?!%s)[^\d]){0,40}?" % _OTHER_LABEL
_PERIOD_END_RE = re.compile(
    r"\b(?:period|statement)\b%s(?<![\d/])%s\s*(?:-|\u2013|\u2014|to|through|thru)\s*(%s)(?!\d)"
    r"|\b(?:period|statement)\s+(?:ending|ended)\s*:?\s*(%s)(?!\d)"
    % (_LABEL_TO_DATE, _DATE, _DATE, _DATE), re.I)


def _month_and_year(date: str):
    """The (month number, year) a printed date (_DATE) names, or None."""
    date = date.strip()
    m = re.fullmatch(r"(\d{1,2})/\d{1,2}/(\d{4})", date)
    if m:
        return int(m.group(1)), m.group(2)
    m = re.fullmatch(r"(\d{4})-(\d{2})-\d{2}", date)
    if m:
        return int(m.group(2)), m.group(1)
    m = re.match(r"([a-z]+)\.?\s.*?(\d{4})$", date, re.I)
    if m:
        number = _MONTH_NUMBERS.get(m.group(1)[:3].lower())
        if number:
            return number, m.group(2)
    return None


# A range printed bare, as Robinhood prints an HTML month's period under its
# address with no label: "01/01/2026 to 01/31/2026".
_BARE_RANGE_RE = re.compile(
    r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})\s*(?:-|\u2013|\u2014|to)\s*(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)",
    re.I)
# A word on the line before a bare range that says it is some other range,
# read as a word's start so "Transactions" or "Trades" is one too.
_BARE_LABEL_RE = re.compile(
    r"\b(?:%s|date|opening|closing|printed|created|issued)" % _OTHER_LABEL, re.I)


def _whole_months(text: str) -> set:
    """The (month, year) of each bare range on its own that spans exactly
    one calendar month, the 1st to the month's last day, with no label word
    before it on its line."""
    import calendar
    found = set()
    for m in _BARE_RANGE_RE.finditer(text or ""):
        # The line before the range, looked back on at most 200 characters,
        # since a page with no newline once took 82 seconds over 330,000.
        lo = max(0, m.start() - 200)
        nl = text.rfind("\n", lo, m.start())
        line = text[(nl + 1 if nl != -1 else lo):m.start()]
        if _BARE_LABEL_RE.search(line):
            continue
        sm, sd, sy, em, ed, ey = (int(g) for g in m.groups())
        if not (sy == ey and sm == em and 1 <= sm <= 12 and sd == 1):
            continue
        if ed == calendar.monthrange(sy, sm)[1]:
            found.add((sm, str(sy)))
    return found


def names_month(text: str, month_word: str, year: str) -> bool:
    """Whether `text` prints a statement period that ends in the month
    `month_word` of `year`. The end is the second date of a range printed
    under "period" or "statement", "Statement period 01/01/2026 to
    01/31/2026" or "Period: January 1, 2026 - January 31, 2026", or the date
    after "period ending" or "statement ended". A range printed bare, as an
    HTML month prints its period, counts when it is that whole month, the
    1st to the last day, with no label word before it on its line. Every
    period end and every such range on the page must be that month, so a
    page of February that also prints "Previous statement period 01/01/2026
    to 01/31/2026" names no month at all, January or February. A date on its
    own, or a range under another label, is not read, since a page of
    February can print trade dates or an opening balance of January, and the
    day it was made."""
    number = _MONTH_NUMBERS.get((month_word or "")[:3].lower())
    if not number:
        return False
    ends = {_month_and_year(m.group(1) or m.group(2)) for m in _PERIOD_END_RE.finditer(text or "")}
    ends.discard(None)
    return (ends | _whole_months(text)) == {(number, year)}


def _first_page_text(path) -> str:
    """The first page's text, or "" when it cannot be read. A period
    printed further in, beside a list of trades, is not the statement's own."""
    try:
        return whole_characters((pdf_reader.page_texts(path, 1) or [""])[0])
    except Exception:
        return ""


def rendered_names_statement(path, title: str) -> bool:
    """Whether the rendered PDF's first page prints a period ending in the
    month and year the statement's title names (names_month). A title
    naming no month is not checked."""
    m = _MONTH_YEAR_IN_TITLE_RE.search(title or "")
    if not m:
        return True
    return names_month(_first_page_text(Path(path)), m.group(1), m.group(2))


def keep_fetched(page, data: bytes, title: str, out_path, label: str = "", render=None, check=None):
    """Keep what the pre-signed link answered: a PDF as it is, or, behind a
    control labeled "Download HTML", the HTML statement rendered to one.
    Anything else is refused and nothing is left behind. Answers True for a
    PDF, RENDERED for a rendered statement, False when nothing was kept.
    `render` and `check` stand in for the core's print path and the text
    check in tests."""
    out_path = Path(out_path)
    if data and b"%PDF-" in data[:1024]:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shared_folder.write_bytes(out_path, data)
        return True
    if not data or not (HTML_CONTROL_RE.search(label or "") and looks_like_html(data)):
        log.info("fetched %d bytes for %r but it is not a PDF", len(data or b""), shape_label(title))
        return False
    if render is None:
        from paperpull_core import receipt_pdf
        render = receipt_pdf.print_html_inert_to_pdf
    check = check or rendered_names_statement
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".rendering")
    try:
        try:
            render(page, data.decode("utf-8", "replace"), tmp)
        except Exception as e:
            log.info("rendering the HTML statement for %r failed (%s)", shape_label(title), type(e).__name__)
            return False
        try:
            ok = tmp.is_file() and tmp.read_bytes()[:5] == b"%PDF-"
        except OSError:
            ok = False
        if not ok:
            log.info("the HTML statement for %r did not render to a PDF", shape_label(title))
            return False
        if not check(tmp, title):
            log.info("the rendered PDF for %r does not name the statement's month", shape_label(title))
            return False
        tmp.replace(out_path)
        log.info("rendered the HTML statement for %r to PDF", shape_label(title))
        return RENDERED
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Host allowlist. Added repo-wide after a review found this app would fetch or
# navigate to whatever URL a stored record or a page attribute contained, using
# the live signed-in session. Parsed, never a string prefix, so a lookalike
# host cannot walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {'robinhood.com'}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    from paperpull_core.urls import is_safe_url as _host_allows
    return _host_allows(url, ALLOWED_HOSTS)
