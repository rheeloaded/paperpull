"""ALL Navy Federal.com selectors, URLs, and page behavior live here.

When Navy Federal changes its site, repair this file only.

SAFETY (this is a BANK):
  This module is strictly READ-ONLY. It navigates to the document/statement
  areas, reads a list of documents, and downloads the PDFs Navy Federal already
  generated. It must NEVER activate any control that moves money, pays a
  bill, sends Zelle/wire/transfer, deposits, withdraws, trades, disputes a
  charge, opens/applies for a product, or changes any setting. The guard is
  FORBIDDEN_CONTROL_RE; every click path checks it, and a control must ALSO
  look like a document action (SAFE_DOC_CONTROL_RE) before it may be clicked.
  There is deliberately no code here that submits a form or confirms a dialog.

Documents are genuine PDF downloads (not rendered pages), captured via the
Playwright download event -> download.save_as().

The selectors below are verified against the live signed-in pages (see the
date recorded under this docstring). Each keeps a FALLBACK entry as a safety
net. When the provider redesigns, run `paperpull navyfederal diagnose` after signing in and
repair the FALLBACK entries + goto_documents URLs against Diagnostics/.
"""
# Site layer verified working against the live site: 2026-08
from __future__ import annotations

import html as _html
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core.delivery import TAB, DocumentRequest
from paperpull_core.identity import Identity
from typing import List, Optional, Tuple

from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import checked as _checked_date
from paperpull_core.controls import safe_selects as _safe_selects
from paperpull_core.controls import click_next_page as _click_next_page

log = logging.getLogger("navyfederal_docs.site")

BASE = "https://www.navyfederal.org"
# The signed-in banking app lives on its own host. The statements page
# moved here in 2026-09 (#30), and every www.navyfederal.org path the app
# used to try answers Page Not Found, outside the banking app, which ends
# the session.
BANKING = "https://digitalomni.navyfederal.org/nfcu-online-banking"
URLS = {
    "home": f"{BASE}/",
    "login": f"{BASE}/",
    "documents": f"{BANKING}/statements",
    "statements": f"{BANKING}/statements",
    # The path before 2026-09, kept as the one fallback.
    "documents_old": f"{BASE}/my/documents",
}
# Tried in order by goto_documents, after the page already open has had
# its chance. Read off the live site with the statement list on screen,
# 2026-09-20 (#30).
DOCUMENT_URL_CANDIDATES = [URLS["statements"], URLS["documents_old"]]

LOGIN_URL_MARKERS = ["/logon", "/login", "/signin", "/auth", "/idp", "/mfa",
                     "/verify", "logon.navyfederal"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD - never click anything matching this. Tuned for a bank.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(transfer|deposit|withdraw|wire\b|move\s+money|send\s+money|zelle|"
    r"pay\b|payment|pay\s+bills?|bill\s*pay|autopay|auto-?pay|schedule\s+payment|"
    r"buy|sell|trade|place\s+order|rebalance|reallocate|"
    r"apply|open\s+\w*\s*account|get\s+(a\s+)?(quote|started|loan)|add\s+funds|"
    r"cash\s+a\s+check|mobile\s+deposit|external\s+account|link\s+(bank|account)|"
    r"dispute|report\s+(a\s+)?(problem|fraud|lost|stolen)|lock\s+card|unlock\s+card|"
    r"activate|replace\s+card|order\s+checks|stop\s+payment|"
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
    r"file\s+a\s+claim|start\s+a\s+claim|renew|cancel|"
    r"send\b|submit|confirm|continue|next|agree|accept|sign\b|authorize)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|pdf|statement|document|1099|1098|"
    r"declaration|policy|tax|e-?statement)", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code we sent", "enter your verification code", "verification code",
    "one-time", "one time pin", "security code", "we sent a code",
    "two-factor", "two-step", "authenticator", "confirm your identity",
    "verify your identity", "we need to verify", "unusual activity",
    "are you a robot", "captcha", "unable to verify", "trouble verifying",
    "your session has expired", "please log on again",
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
                "[class*='DocumentRow'], [class*='statement-row'], "
                "[data-testid*='document'], li[class*='document']"),
    "doc_link": ("a[href*='.pdf'], a[href*='document'], a[href*='statement'], "
                 "a[download], button[class*='download']"),
    "download_control": "a[download], a[href$='.pdf'], button:has-text('Download')",
    "page_ready": ("table, [role='row'], [class*='document'], [class*='statement'], "
                   "main, [role='main']"),
    "account_select": "select, [role='combobox']",
    "next_page": ("a[aria-label*='Next' i], button[aria-label*='Next' i], "
                  ".pagination-next, [class*='next']"),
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


# ---------------------------------------------------------------------------
# Documents page
# ---------------------------------------------------------------------------

def has_document_list(page) -> bool:
    """Whether the page on screen is the statements page. Statement rows
    only exist in the DOM once a group is expanded, and the page opens
    with every group collapsed, so the group headers count as much as the
    rows do. Counting rows alone made a correctly loaded page look like a
    miss (#30)."""
    try:
        if page.locator(FALLBACK["doc_row"]).count() > 1:
            return True
        return page.locator(GROUP_SEL).count() > 0
    except Exception:
        return False


def goto_documents(page) -> bool:
    """Navigate to the statements page.

    The page already open is checked FIRST. If the person navigated there
    by hand, it is read as it is, which is the recovery path the README
    promises. The candidate loop used to run unconditionally, so a hand
    opened page was replaced by the first candidate, and when every
    candidate missed the browser was left on a 404 outside the banking
    app, which ended the session and cost a sign-in per retry (#30)."""
    if is_safe_url(page.url or "") and not looks_signed_out(page) and has_document_list(page):
        return True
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
            if has_document_list(page):
                return True
        except Exception as e:
            log.info("documents URL %s failed (%s)", url, type(e).__name__)
    # in-page nav link
    try:
        link = page.get_by_role("link", name=re.compile(
            r"(documents?|statements?|tax\s+forms?)", re.I))
        if link.count() > 0:
            label = link.first.inner_text(timeout=1500) or ""
            if not FORBIDDEN_CONTROL_RE.search(label):
                link.first.click()
                page.wait_for_timeout(3000)
                return has_document_list(page)
    except Exception:
        pass
    # fall back to the current page
    return has_document_list(page)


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
                r"(show more|load more|view more|see more|view all|older|more\s+statements)", re.I))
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


# Navy Federal "My Documents" is a table: Document title | Date delivered | Account |
# Options. Each document row has a title <button data-testid="readDocument-N">
# (clicking it renders the PDF inline in a blob: iframe) and an Options
# <button data-testid="actions-N">. Verified 2026-07-23.
_ROW_JS = r"""() => {
  const out = [];
  for (const tr of document.querySelectorAll('table tr')) {
    const rd = tr.querySelector("[data-testid^='readDocument-']");
    if (!rd) continue;                       // header / non-document row
    const tds = [...tr.querySelectorAll('td')].map(c => (c.innerText || '').trim());
    out.push({
      title: (tds[0] || '').replace(/\s+/g, ' ').trim(),
      date: tds[1] || '',
      account: (tds[2] || '').replace(/\s+/g, ' ').trim(),
      testid: rd.getAttribute('data-testid') || ''
    });
  }
  return out;
}"""


def collect_documents(page) -> List[RawDoc]:
    """Collect Navy Federal document rows currently rendered in the table."""
    docs: List[RawDoc] = []
    seen = set()
    try:
        rows = page.evaluate(_ROW_JS)
    except Exception:
        rows = []
    for r in rows:
        title = _html.unescape(r.get("title", "")).strip()
        if not title:
            continue
        date_text = r.get("date", "")
        account = _html.unescape(r.get("account", "")).strip()
        key = (title, date_text, account)
        if key in seen:
            continue
        seen.add(key)
        docs.append(RawDoc(title=title[:200], account=account, date_text=date_text,
                           href="", row_index=-1,
                           text=f"{title} | {date_text} | {account}"))
    return docs


_BLOB_FETCH_JS = r"""async () => {
    const f = document.querySelector("iframe[src^='blob:']");
    if (!f || !f.src) return null;
    const r = await fetch(f.src);
    const buf = await ppRead(r);
    let s = ''; for (let i = 0; i < buf.length; i++) s += String.fromCharCode(buf[i]);
    return btoa(s);
}"""


def document_deeplink(document_id: str, document_date: str) -> str:
    return f"{BASE}/my/documents?documentId={document_id}&documentDate={document_date}"


def download_by_id(page, document_id: str, document_date: str, out_path) -> bool:
    """Download a document by navigating straight to its deep link, which
    renders the PDF inline as a blob iframe, then fetching the blob bytes.
    Stateless - needs no filter/pagination state."""
    if not document_id:
        return False
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        page.goto(document_deeplink(document_id, document_date),
                  wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("iframe[src^='blob:']", timeout=30000)
        page.wait_for_timeout(1500)
        b64 = intake.evaluate(page, _BLOB_FETCH_JS)
        if b64:
            data = intake.decode(b64)
            if b"%PDF-" in data[:1024]:
                shared_folder.write_bytes(out_path, data)
                return True
            log.info("deep-link blob for %s not a PDF (%d bytes)", document_id, len(data))
    except Exception as e:
        log.info("download_by_id failed for %s (%s)", document_id, type(e).__name__)
    return False
GROUP_SEL = "[class*='product-kind-description-row']"


def dismiss_timeout(page) -> None:
    """Click the 'Continue Session' keep-alive if the inactivity modal is up."""
    try:
        c = page.get_by_role("button", name=re.compile(r"continue session", re.I))
        if c.count() and c.first.is_visible():
            c.first.click()
            page.wait_for_timeout(1000)
    except Exception:
        pass


def ensure_statements(page) -> bool:
    """Reuse the signed-in tab and make sure the Statements page is showing."""
    dismiss_timeout(page)
    try:
        if "statement" not in (page.url or "").lower():
            lk = page.get_by_role("link", name=re.compile(r"^\s*statements\s*$", re.I))
            if lk.count() and lk.first.is_visible():
                lk.first.click()
                page.wait_for_timeout(3000)
        try:
            page.wait_for_selector(GROUP_SEL, timeout=15000)
        except Exception:
            pass
        dismiss_timeout(page)
    except Exception as e:
        log.info("ensure_statements failed (%s)", type(e).__name__)
    return page.locator(GROUP_SEL).count() > 0


def group_names(page) -> List[str]:
    out = []
    loc = page.locator(GROUP_SEL)
    for i in range(loc.count()):
        try:
            t = re.sub(r"\s+", " ", loc.nth(i).inner_text(timeout=800) or "").strip()
        except Exception:
            t = ""
        if t:
            out.append(t)
    return out


def expand_only(page, name_needle: str) -> Optional[bool]:
    """Expand the group whose header contains name_needle; collapse the others
    so the visible rows belong to only that group.

    True when that group was opened, False when no group's header names it,
    and None when a group whose header does not name it is still open
    afterward. A group whose header could not be read is passed over,
    neither opened nor folded, and one left open that way kept its rows on
    the page, so its row of the date would be pressed for another account
    (the census after CI run 36792330947). So once the others are folded
    every group is read again in one call. The selector can also match an
    element inside a header that has no words to read, so the groups are
    judged as they stand rather than by the reads that failed."""
    dismiss_timeout(page)
    loc = page.locator(GROUP_SEL)
    n = loc.count()
    opened = False
    for i in range(n):
        g = loc.nth(i)
        try:
            txt = g.inner_text(timeout=800) or ""
            exp = (g.get_attribute("aria-expanded") or "").lower()
        except Exception:
            continue
        want = _words(name_needle) in _words(txt)
        if want:
            if exp != "true":
                try:
                    g.click(); page.wait_for_timeout(1800)
                except Exception:
                    pass
            opened = True
        elif exp == "true":
            try:
                g.click(); page.wait_for_timeout(700)
            except Exception:
                pass
    dismiss_timeout(page)
    if _another_group_open(page, name_needle):
        log.info("an account group other than this one is still open")
        return None
    return opened


# Every account group's words and whether it is open, read in one call. A
# match with no words of its own as an element answers its text content.
_GROUP_STATES_JS = r"""els => els.map(e => [(e.innerText || e.textContent || ''),
                                             (e.getAttribute('aria-expanded') || '').toLowerCase()])"""


def _another_group_open(page, name_needle: str) -> bool:
    """Whether a group whose header does not name `name_needle` is open,
    judged the way expand_only judges one, for every group at once. True
    when the groups could not be read."""
    try:
        states = page.locator(GROUP_SEL).evaluate_all(_GROUP_STATES_JS)
    except Exception:
        return True
    needle = _words(name_needle)
    for state in states or []:
        if not isinstance(state, list) or len(state) != 2:
            return True
        if state[1] == "true" and needle not in _words(str(state[0] or "")):
            return True
    return False


def _words(text: str) -> str:
    """A header's words in lowercase, every run of spaces and line breaks one
    space. group_names gives a header's name so, and a header whose words
    are on two lines read as no group of that name, so it was never
    opened (review)."""
    return " ".join((text or "").split()).lower()


_NFCU_ROW_JS = r"""() => {
    const out = [];
    for (const tr of document.querySelectorAll('tr')) {
        const t = (tr.innerText || '').replace(/\s+/g, ' ').trim();
        const m = t.match(/(\d{1,2})\/(\d{1,2})\/(\d{4})/);
        if (!m) continue;
        const btn = tr.querySelector("button[id*='statement-link'], button[aria-label*='View'], a[aria-label*='View']");
        if (!btn) continue;
        const title = t.replace(m[0], '').replace(/\s+/g, ' ').trim();
        out.push({date: `${m[3]}-${String(m[1]).padStart(2,'0')}-${String(m[2]).padStart(2,'0')}`,
                  title: title.slice(0, 80)});
    }
    return out;
}"""


def collect_group_rows(page):
    try:
        return page.main_frame.evaluate(_NFCU_ROW_JS)
    except Exception:
        return []


# The options of a dropdown that can be chosen. A turned off one cannot be,
# and choosing it waited out its time and was taken for a year that would
# not take.
_ENABLED_OPTION = "option:not([disabled])"


def year_select(page):
    """The 'Previous Statements' archive has a year dropdown (2021..2026).
    Return (locator, [years]) if such a <select> is present, else (None, []).

    Every dropdown on the page is a candidate, which is why they go through
    the core's filter first. On Ally the same lookup once matched a money
    TRANSFER widget's <select> and set it, on a page that had not even been
    confirmed as the right one. This is a credit union.
    """
    for s, _identity in _safe_selects(page, FORBIDDEN_CONTROL_RE,
                                      signed_out=looks_signed_out):
        try:
            opts = [o.strip() for o in s.locator(_ENABLED_OPTION).all_inner_texts()]
        except Exception:
            continue
        years = [o for o in opts if re.fullmatch(r"20\d{2}", o)]
        if years:
            return s, years
    return None, []


class Listed(list):
    """The documents a walk of the list read. passed_over names each part
    of the list the page offered and the walk could not read through,
    "account group" or "year picker", so the list is not whole however
    much was read."""
    passed_over: tuple = ()


def nfcu_collect(page) -> Listed:
    """Every document across all account groups: list of {account,date,title}.
    For the 'Previous Statements' archive, iterate its year dropdown so the full
    history (not just the default year) is captured.

    A group that would not open on its own, and a year whose choice raised,
    were not read, and passed_over names them, where they used to be passed
    over and the list noted whole without them."""
    docs, seen = Listed(), set()
    passed_over = set()

    def grab(acct):
        for r in collect_group_rows(page):
            key = (acct, r["date"], r["title"])
            if key in seen:
                continue
            seen.add(key)
            docs.append({"account": acct, "date": r["date"], "title": r["title"] or "Statement"})

    for name in group_names(page):
        acct = re.sub(r"\s+", " ", name).strip()
        if not expand_only(page, name):
            passed_over.add("account group")
            continue
        sel, years = year_select(page)
        if sel is not None and years:
            for y in years:
                try:
                    sel.select_option(label=y)
                    page.wait_for_timeout(2500)
                    dismiss_timeout(page)
                except Exception:
                    passed_over.add("year picker")
                    continue
                grab(acct)
        else:
            grab(acct)
    docs.passed_over = tuple(sorted(passed_over))
    return docs


def identity_for(doc) -> Identity:
    """A date, and the account the row belonged to.

    The account is the fact that matters here. Every account is billed
    on the same day, so eight dates in this archive carry more than one
    statement and the date alone places none of them. The account name
    is useless on its own, since every statement in a group carries it,
    and decisive against the statement beside it."""
    return Identity(date=str(getattr(doc, "date", "") or "")[:10],
                    label=str(getattr(doc, "account", "") or ""))


def statement_request(page, account: str, date: str):
    """Everything up to the View click, for the statement dated `date`.

    Expand the account group, dismiss the inactivity modal, pick the
    year if the archive hides rows behind one, and find that row's View
    button. Then stop.

    What the click produces is not this app's business. Navy Federal
    renders the PDF into a blob tab today, and the bytes of a blob can
    only be read by the page that minted it, which delivery.take_new_tab
    already knows. Handing the click over means a change to a download
    or an inline tab needs no round here.

    Two things this provider needs that a plain click does not. The
    inactivity modal reappears while the blob tab is opening and delays
    it, so it is dismissed on every poll. And the blob tab is closed
    once read, because a full archive is hundreds of statements and
    each one used to leave a tab behind.

    None when the row cannot be reached, and when a group could not be
    read, since its rows could still be showing above this account's."""
    opened = expand_only(page, account)
    if opened is False:
        opened = expand_only(page, account.split()[0] if account else account)
    if opened is None:
        log.info("statement row not taken for %s, a group could not be read", date)
        return None
    dismiss_timeout(page)

    # In the 'Previous Statements' archive, the rows for a given year only show
    # once that year is picked, so select the target year first.
    sel, years = year_select(page)
    if sel is not None and date[:4] in years:
        try:
            sel.select_option(label=date[:4])
            page.wait_for_timeout(2500)
            dismiss_timeout(page)
        except Exception:
            pass

    us_date = f"{date[5:7]}/{date[8:10]}/{date[:4]}"   # 2026-07-24 -> 07/24/2026
    btn = None
    try:
        rows = page.locator("tr").filter(has_text=us_date)
        for i in range(rows.count()):
            b = rows.nth(i).locator("button[id*='statement-link'], button[aria-label*='View']")
            if b.count():
                btn = b.first
                break
    except Exception:
        pass
    if btn is None:
        log.info("statement row not found for %s %s", account, date)
        return None

    # Closing stale blob tabs before clicking is no longer needed. The
    # interceptor collects only the tabs that open after it starts
    # listening, so a tab left by an earlier statement cannot be read as
    # this one. That was the whole reason for the old sweep.
    # The same facts identity_for gives every other row. Built from the
    # date alone, the one fact this statement shared with the other
    # accounts billed that day cancelled out, and any account name a
    # neighbor owned outweighed it, so a correct Checking statement that
    # mentioned a Visa payment was refused and deleted. The measurement
    # that turned refusal on used the account on both sides.
    return DocumentRequest(
        trigger=btn.click,
        expect=Identity(date=str(date or "")[:10],
                        label=str(account or "")),
        while_waiting=lambda: dismiss_timeout(page),
        close_new_tabs=True,
        hints=(TAB,))


# ---------------------------------------------------------------------------
# Host allowlist. Added repo-wide after a review found this app would fetch or
# navigate to whatever URL a stored record or a page attribute contained, using
# the live signed-in session. Parsed, never a string prefix, so a lookalike
# host cannot walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {'navyfederal.org'}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    from paperpull_core.urls import is_safe_url as _host_allows
    return _host_allows(url, ALLOWED_HOSTS)
