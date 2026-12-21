"""ALL AAFMAA (Armed Forces Mutual) selectors, URLs, and page behavior live here.

When AAFMAA changes its site, repair this file only.

STATUS, and read this before trusting anything below.

  CONFIRMED against a signed-in account, 2026-08-22, by a full 60-document
  run that completed clean:
    * /Documents/default.aspx is the documents area, /<Area>/default.aspx
      the app's shape, and the session an ordinary ASP.NET cookie
    * the table layout, the pager (numeric postback links), the View
      disclosure dialog, and the postback download flow
    * the identity check: every saved statement contained its own row's
      policy number

  STILL UNVERIFIED:
    * the Insurance Documents and Digital Vault SECTIONS. They are postback
      views of this same page, and only the default MY DOCUMENTS view has
      been read. Documents held only in those sections are not discovered
      yet. The section links are visible in diagnose output when someone
      wants to add them.
    * any account shaped differently: one policy, no family members, or a
      table long enough to page past 3
    * document_rules.json against titles other than the ones this account
      shows (Annual Statement, plus the 2019 insurance letters)

  The safety guard does not depend on any of this and applies from the start.

SAFETY (this portal can move money):
  The Member Center's own front page advertises Pay Premiums, Check Loan
  Balances, Make a Payment, Update Family Information and Update Contact
  Information. A member can take a policy loan and pay a premium from here.
  So this module is strictly READ-ONLY: it opens the document areas, reads a
  list, and downloads PDFs AAFMAA has already generated. It must NEVER
  activate a control that pays a premium, requests or repays a loan,
  surrenders or withdraws value, changes a beneficiary, edits contact or
  family details, applies for or cancels coverage, or changes any setting.
  A control must clear FORBIDDEN_CONTROL_RE *and* match SAFE_DOC_CONTROL_RE.

  One dialog is answered, the only one in the project: AAFMAA's disclosure
  ("I confirm that I have read the message above") that stands between the
  View control and some documents. See the block above is_view_disclosure()
  for the gate and the reasoning. Nothing else is ever confirmed.

HOW THIS SITE IS BUILT
  connect.aafmaa.com is classic ASP.NET WebForms - __VIEWSTATE, __EVENTTARGET,
  and control names like ctl00$cphForm$ucLogOn$txtUsername. Two consequences
  shape everything below:

  * The session is a server-side ASP.NET cookie, so `page.goto` to a deep page
    stays signed in. (Contrast the Amex app, whose token lives only in memory
    and dies on navigation.) Navigating by URL is safe here.
  * Many "links" are not links. They are javascript:__doPostBack(...) on an
    <a>, so the href tells you nothing and the control has to be clicked.
    Confirmed for this page: every View and Download control is a postback,
    and no handler URL with a document id exists anywhere. A document has
    no id at all, and the postback target is not one either, since it
    names a row's place on whichever page of the table is showing. A
    document is known by its date, title and policy.

THE TABLE, confirmed 2026-08-22
  Date | Document | Policy | Name of Insured | View in Browser | Download a Copy

  Two controls per row, and the choice between them matters. "Download a
  Copy" posts back to lnkShowDownloadConfirmation, which opens a confirmation
  panel, and answering one is a thing this project does not do anywhere. "View
  in Browser" renders the document directly, so that is the control used.

  Above the member's own rows sit three static PDFs that every member sees, a
  president's letter, a benefits brochure and the privacy policy. They are
  dropped by WHERE they live, under /Resources/PDFFiles/, not by their titles.
  Only one of the three matches any skip rule, so title matching would have
  quietly archived the other two as though they were somebody's records.
"""
from __future__ import annotations

import html as _html
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import checked as _checked_date
from paperpull_core.capture import is_document as _is_document
from paperpull_core.closing_tabs import close_tab

log = logging.getLogger("aafmaa_docs.site")

BASE = "https://connect.aafmaa.com"
URLS = {
    "home": f"{BASE}/",
    # The logon control sits on the root page, so "/" is both the front door
    # and the sign-in page. That means a URL alone cannot tell you whether you
    # are signed in - looks_signed_out() checks for the password field instead.
    "login": f"{BASE}/",
    # CONFIRMED against a signed-in account, 2026-08-22. The app is organized
    # as /<Area>/default.aspx, so the documents area is /Documents/default.aspx
    # and the landing page is /Home/default.aspx.
    "home_app": f"{BASE}/Home/default.aspx",
    "documents": f"{BASE}/Documents/default.aspx",
}

# Deliberately ONE confirmed URL rather than a list of guesses.
#
# The first probe here tried four invented .aspx names, every one of them
# missed, and the app sat on a styled 404 that still returns HTTP 200. On the
# Discover app the same habit ended a live session on a logoff page, and it
# could not afterwards be established whether a bad path or an inactivity
# timeout did it. Guessing paths on a financial site while signed in is not
# worth that doubt. If this URL ever stops working, the in-page nav link is
# the fallback, and diagnose records where every link points.
DOCUMENT_URL_CANDIDATES = [URLS["documents"]]

LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/auth",
                     "returnurl=", "sessionexpired", "timeout.aspx"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD - never click anything matching this.
# ---------------------------------------------------------------------------
# Tuned to what this portal can actually do. Note the deliberately NARROW
# patterns: "schedule" alone would refuse a Schedule of Benefits, and bare
# "application" would refuse an insurance application PDF - both are documents
# a member wants. The dangerous verb is matched instead.
#
# If a document's own link text ever trips this guard, the fix is to reach it
# through the row's explicit Download control, NOT to loosen the guard.
FORBIDDEN_CONTROL_RE = re.compile(
    r"(\bpay(ments?)?\b|make\s+a\s+payment|pay\s+(now|premium|bill|balance)|"
    r"autopay|auto-?pay|schedule\s+(a\s+)?payment|recurring\s+payment|"
    r"payment\s+(method|profile)|billing\s+information|"
    # "loan balance" is refused, but NOT a bare \bloan\b - "Loan Statement" is
    # a document worth having, and blocking the word would make it unreachable.
    r"loan\s+(request|repay|payoff|application|balances?)|request\s+a\s+loan|borrow|"
    r"surrender|withdraw|cash\s+(value|out)|redeem|disburse|"
    r"beneficiar|designat|"
    r"change\s+(address|name|phone|email|password|coverage|plan)|"
    r"update\s+(profile|address|contact|family|payment|information)|"
    r"add\s+(dependent|family|bank|card)|link\s+(bank|account)|"
    r"apply\s+now|start\s+(an?\s+)?application|submit\s+(an?\s+)?application|"
    r"enroll|unenroll|increase\s+coverage|decrease\s+coverage|"
    r"cancel|terminate|reinstate|surrender|"
    r"\btransfer\b|\bsubmit\b|\bconfirm\b|authorize|\bagree\b|\baccept\b|"
    r"\bedit\b|delete|remove)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|pdf|"
    r"statement|document|certificate|policy|vault|correspondence|"
    r"1099|1098|tax\s+(form|document)|annual|year.?end|e-?statement|"
    r"premium\s+(statement|notice))", re.I)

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

def looks_like_missing_page(page) -> bool:
    """AAFMAA answers an unknown .aspx with a styled 'does not exist' page and
    an HTTP 200, so nothing about the response says it failed."""
    try:
        body = page.locator("body").inner_text(timeout=4000).lower()
    except Exception:
        return False
    return any(m in body for m in (
        "page you are trying to access does not exist",
        "does not exist. to access the member center",
        "page cannot be found", "page not found"))


def on_documents_page(page) -> bool:
    """Actually on /Documents/, not merely on some page that has a table.

    The generic more-rows-than-one test once accepted a post-login landing
    page, and the collector then walked a pager on it. The URL for this
    tenant is confirmed, so it is the positive check everywhere below.
    """
    return "/documents/" in (page.url or "").lower()


# The documents page's own marks, as the live page drew them in August
# (Diagnostics/diagnose-documents.json). The documents table's header row
# reads Date | Document | Policy | Name of Insured | View in Browser |
# Download a Copy in cells of its own, and the page's sections are postback
# controls, MY DOCUMENTS the one it opens on.
_HEADER_ROW_JS = r"""() => [...document.querySelectorAll('table tr')].some(tr => {
  const cells = [...tr.children].map(c => (c.innerText || '').trim().toLowerCase());
  return ['date', 'document', 'policy'].every(name => cells.includes(name));
})"""
_MY_DOCUMENTS_RE = re.compile(r"^\s*my\s+documents\s*$", re.I)


def showing_documents_list(page) -> bool:
    """On /Documents/ AND showing its document list, the rule goto_documents
    holds every page in front of it to.

    The address alone is not enough. A View postback that answers with the
    PDF itself leaves the tab at /Documents/default.aspx showing the
    browser's PDF viewer (measured 2026-10-05, Chromium 153), so a check of
    the address said the list was there, the tab was not put back, and the
    next document's row was looked for inside the viewer and not found. A
    page that cannot be read is not showing the list either, and a page of
    another host is not read at all, whatever its address says, since no
    app reads a tab of another site (tabs.py).

    The list is known by the documents table's header row, never by how
    many rows it holds. It took more than one row of a broad row selector,
    which the membership letters and the header row met on the live page,
    so an account with one document or none passed only while those
    letters showed, and Discover stops on a page that will not open. The
    page is drawn by the server whole, so once the header row shows, the
    table is there as it stands, empty or not."""
    return _list_drawn(page, fresh=False)


def _list_drawn(page, fresh: bool) -> bool:
    """showing_documents_list, and with fresh=True for a page this app has
    just loaded by its address, the MY DOCUMENTS section control as well,
    for a list that may draw no header row while it holds no document.
    Insurance Documents and Digital Vault are postback views at the same
    address, with the same section controls, so the control says which
    section shows only right after a load of the address, which opens on
    MY DOCUMENTS. A page kept as it was found needs the header row."""
    if not is_safe_url(page.url or "") or not on_documents_page(page):
        return False
    try:
        if page.evaluate(_HEADER_ROW_JS):
            return True
        return fresh and page.get_by_role("link", name=_MY_DOCUMENTS_RE).count() > 0
    except Exception:
        return False


def goto_documents(page) -> bool:
    """Find the document area, without losing a good page you already have.

    The page in front of us is checked first, then the one confirmed URL,
    then the site's own nav link. Every success path requires BOTH a document
    list and the /Documents/ URL, because right after a re-login the site
    redirects on its own schedule and a table on the landing page is not the
    documents table.
    """
    started_at = page.url
    if showing_documents_list(page):
        log.info("using the page already open: %s", started_at)
        return True

    for url in DOCUMENT_URL_CANDIDATES:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
        except Exception as e:
            # "interrupted by another navigation" is not a failure, it is a
            # race: the page was already on its way somewhere, usually the
            # site's own redirect just after a re-login. Let it land, then
            # judge where it ended up like any other outcome.
            log.info("navigation raced (%s); letting the page settle",
                     str(e).splitlines()[0][:90])
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass
            page.wait_for_timeout(2500)
        if looks_signed_out(page):
            return False
        if looks_like_missing_page(page):
            log.info("no such page: %s", url)
            continue
        try:
            page.wait_for_selector(FALLBACK["page_ready"], timeout=12000)
        except Exception:
            pass
        if _list_drawn(page, fresh=True):
            return True

    # the site's own nav link
    try:
        link = page.get_by_role("link", name=re.compile(
            r"(documents?|statements?|tax\s+forms?)", re.I))
        if link.count() > 0:
            label = link.first.inner_text(timeout=1500) or ""
            if not FORBIDDEN_CONTROL_RE.search(label):
                link.first.click()
                page.wait_for_timeout(3000)
                if showing_documents_list(page):
                    return True
    except Exception:
        pass

    # Nothing worked. Go back to whatever was open rather than stranding the
    # user on an error page, but do NOT call that page a success.
    try:
        if page.url != started_at:
            page.goto(started_at, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
    except Exception:
        pass
    found = showing_documents_list(page)
    if not found:
        log.warning(
            "No document list found. Open %s in the signed-in browser, leave "
            "it there, and run --diagnose.", URLS["documents"])
    return found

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


def goto_table_page(page, number: int, *, unread=None) -> bool:
    """Click the pager link for a page number, and only for a page number.

    The pager is two rows of postback links reading "1 2 3". A link is clicked
    only if its entire text is the number asked for, so nothing else on the
    page can be mistaken for it. Numbers are the one control class on this
    page that is safe by construction, but the forbidden check runs anyway.
    """
    label = str(number)
    try:
        loc = page.get_by_role("link", name=label, exact=True)
        if loc.count() == 0:
            return False
        el = loc.first
        text = " ".join((el.inner_text(timeout=800) or "").split())
        if text != label or FORBIDDEN_CONTROL_RE.search(text):
            if unread is not None:
                unread.append("a pager link did not pass its checks")
            return False
        el.click()
        page.wait_for_timeout(2500)
        return True
    except Exception:
        if unread is not None:
            unread.append("a pager link could not be read or pressed")
        return False


def collect_all_pages(page, max_pages: int = 20, *, unread=None) -> List[dict]:
    """Walk the pager and collect every page's rows.

    Page 1 is read as it stands. Then numbered pager links are clicked in
    order until one is missing. Identity comes from title, policy and date
    rather than the postback name, because WebForms regenerates control ids
    per page, so the same document could carry a different postback target on
    a different visit. max_pages is a hard stop against a pager that loops.
    """
    if not on_documents_page(page):
        log.warning("refusing to collect: this is not the documents page (%s)",
                    (page.url or "")[:80])
        return []
    # Normalize to page 1 before reading anything. Discovery reads whatever
    # page the table was left showing, and a previous walk leaves it on the
    # LAST page - a run then read page 3 twice, never saw page 1, and five
    # documents quietly went missing. If "1" is not a link, this is already
    # page 1 and the click is a no-op by construction.
    goto_table_page(page, 1, unread=unread)

    seen_keys = set()
    out: List[dict] = []

    def take(rows):
        added = 0
        for r in rows:
            key = (r["title"], r["accountName"], r["documentDate"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            out.append(r)
            added += 1
        return added

    take(collect_document_index(page, unread=unread))
    for number in range(2, max_pages + 1):
        if not goto_table_page(page, number, unread=unread):
            break
        added = take(collect_document_index(page, unread=unread))
        log.info("table page %d: %d new document(s)", number, added)
        if added == 0:
            if unread is not None:
                unread.append("a numbered page showed no new rows")
            break
    log.info("documents table: %d document(s) across the pager", len(out))
    return out


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "doc"


# NOTE: the data-testid selectors this app was cloned with belong to USAA and
# match nothing here. AAFMAA is WebForms and has no test ids at all. The real
# structure is the table described in the module docstring above.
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
    """Collect Armed Forces Mutual document rows currently rendered in the table."""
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


# The membership boilerplate AAFMAA shows every member, above their own
# documents: a president's letter, a benefits brochure, the privacy policy.
# Recognized by WHERE they live rather than by what they are called, so a
# rename cannot start them being archived as somebody's insurance records.
RESOURCE_PDF_RE = re.compile(r"/Resources/PDFFiles/", re.I)


def _iso_from_us_date(text: str) -> str:
    """AAFMAA prints M/D/YYYY. Returns an ISO date, or an empty string."""
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text or "")
    if not m:
        return ""
    month, day, year = (int(x) for x in m.groups())
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ""
    return f"{year:04d}-{month:02d}-{day:02d}"


_TABLE_JS = """() => [...document.querySelectorAll('tr')].map(tr => {
  const own = [...tr.children].filter(c => c.tagName === 'TD');
  const links = [...tr.querySelectorAll('a')].map(a => {
    const h = a.getAttribute('href') || '';
    let pb = '';
    const i1 = h.indexOf('PostBackOptions("');
    if (i1 >= 0) {
      const rest = h.slice(i1 + 17);
      pb = rest.slice(0, rest.indexOf('"'));
    } else {
      const i2 = h.indexOf("__doPostBack('");
      if (i2 >= 0) {
        const rest = h.slice(i2 + 14);
        pb = rest.slice(0, rest.indexOf("'"));
      }
    }
    return {label: a.innerText || '', href: pb ? '' : h, postback: pb};
  });
  return {cells: own.map(c => c.innerText || ''), links: links};
})"""


def _clean(text: str) -> str:
    return " ".join((text or "").split())

def collect_document_index(page, *, unread=None) -> List[dict]:
    """Every document row on the current page of the table.

    Read in ONE page.evaluate rather than by walking cells with Playwright.
    The first attempt made four locator calls per row and every real row threw,
    so twenty documents vanished and only a pagination cell survived. One
    round trip has no per-cell timeout to lose, and returns the row's links
    with their postback targets in the same pass.

    Confirmed layout, 2026-08-22. A document row owns SEVEN cells:

        Date | Document | Policy | Name of Insured | View | Download | (spacer)

    Boilerplate rows own three and are dropped by their link living under
    /Resources/PDFFiles/. The pager owns one or three and has no date.
    """
    try:
        rows = page.evaluate(_TABLE_JS) or []
    except Exception as e:
        log.info("could not read the documents table (%s)", type(e).__name__)
        if unread is not None:
            unread.append("the documents table could not be read")
        return []

    docs: List[dict] = []
    skipped_no_date = skipped_no_view = 0
    sample_cells = None
    for row in rows:
        cells = [_clean(c) for c in (row.get("cells") or [])]
        if len(cells) < 4:
            continue
        # The header claims six columns and a document row owns seven cells,
        # so positions are NOT trusted. The date column is found by looking
        # for the date, and the three cells after it are Document, Policy and
        # Name of Insured, matching the header's own order.
        date_idx = next((i for i, c in enumerate(cells)
                         if _iso_from_us_date(c)), None)
        if date_idx is None or date_idx + 3 >= len(cells):
            if any(cells):
                skipped_no_date += 1
                if sample_cells is None:
                    sample_cells = cells
            continue
        date_text = cells[date_idx]
        title, policy, insured = cells[date_idx + 1:date_idx + 4]
        if not title:
            continue

        view_target, static_href = "", ""
        for link in row.get("links") or []:
            label = _clean(link.get("label"))
            if not label or "view" not in label.lower():
                continue
            if FORBIDDEN_CONTROL_RE.search(label) or not SAFE_DOC_CONTROL_RE.search(label):
                continue
            # "Download a Copy" posts back to a confirmation panel, and this
            # project answers no confirmations anywhere. "View in Browser"
            # renders the document, so that is the control taken.
            view_target = link.get("postback") or ""
            static_href = link.get("href") or ""
            break

        if static_href and RESOURCE_PDF_RE.search(static_href):
            continue
        if not view_target:
            skipped_no_view += 1
            log.info("no usable View control on row %r", title[:60])
            continue

        docs.append({
            "title": title,
            "documentDate": _iso_from_us_date(date_text),
            "displayDate": date_text,
            # A member can hold several policies, and several people can be
            # insured under one login, so both are needed to tell two
            # identically titled statements apart.
            "accountName": _clean(f"{policy} {insured}"),
            "documentId": view_target,
            "category": "",
        })
    # Silence here cost a whole debugging round: every row was filtered by a
    # positional assumption and nothing said so. If rows existed and none
    # survived, say what one looked like.
    if not docs and (skipped_no_date or skipped_no_view):
        log.warning("table had %d row(s) with no recognizable date and %d "
                    "with no View control; first unmatched row's cells: %r",
                    skipped_no_date, skipped_no_view,
                    [c[:30] for c in (sample_cells or [])])
    return docs


# ---------------------------------------------------------------------------
# The view-confirmation disclosure - THE one dialog this app may answer
# ---------------------------------------------------------------------------
# AAFMAA interposes a disclosure before serving some documents: "I confirm
# that I have read the message above and understand the potential risk", a
# checkbox, and a View button. Answering it changes nothing on the account,
# and refusing it means the archive cannot be built at all.
#
# This is a DELIBERATE, DOCUMENTED exception to the project rule that no code
# confirms a dialog, agreed with the project owner on 2026-08-22 and recorded
# in SECURITY.md and this app's README. The gate is meant to be hard to
# loosen by accident:
#   * only a dialog whose id ends divConfirmationPopup
#   * whose text contains the disclosure's own sentence
#   * and mentions viewing or downloading a document
#   * and contains NOT ONE word from the money list below
# Anything else is refused, and a leftover dialog from a previous document is
# cleared by reloading the page, never answered, because its View button
# belongs to a different document and would file the wrong PDF under this
# one's name.
CONFIRM_POPUP_SEL = "div[id$='divConfirmationPopup']"

_DISCLOSURE_MUST_CONTAIN = "confirm that i have read"
_DISCLOSURE_MONEY_WORDS = (
    "payment", "premium", "transfer", "beneficiar", "surrender", "withdraw",
    "loan", "routing", "autopay", "bank account", "authorize", "enroll",
)


def is_view_disclosure(text: str) -> bool:
    """Is this dialog text the harmless view disclosure, and nothing more?"""
    t = " ".join((text or "").lower().split())
    if _DISCLOSURE_MUST_CONTAIN not in t:
        return False
    if "download" not in t and "view" not in t:
        return False
    return not any(w in t for w in _DISCLOSURE_MONEY_WORDS)


def _clear_leftover_dialog(page) -> None:
    """A dialog left over from an earlier document is never answered.

    Its View button belongs to whichever document opened it, so answering it
    now would save the WRONG member document under this one's filename. A
    reload dismisses it without answering anything.
    """
    try:
        pop, _text = _find_disclosure(page)
        if pop is not None:
            log.info("clearing a leftover confirmation dialog by reloading")
            page.goto(URLS["documents"], wait_until="domcontentloaded",
                      timeout=60000)
            page.wait_for_timeout(2500)
    except Exception:
        pass


def _find_disclosure(page):
    """The visible confirmation dialog, or None.

    Every section of this WebForms page carries its OWN divConfirmationPopup,
    most of them empty and hidden, so taking the first match found a hidden
    one and silently gave up while the real dialog sat on screen. And the
    outer wrapper often reports itself invisible because its children are
    positioned absolutely, so visibility of the wrapper proves nothing.
    A dialog is "the one" if it has readable text in it.
    """
    try:
        cands = page.locator(CONFIRM_POPUP_SEL)
        for i in range(min(cands.count(), 8)):
            el = cands.nth(i)
            try:
                text = el.inner_text(timeout=1000) or ""
            except Exception:
                continue
            if text.strip():
                return el, text
    except Exception:
        pass
    return None, ""


def _answer_view_disclosure(page) -> bool:
    """Tick the disclosure's checkbox and click its View button, if and only
    if every part of the gate holds. Returns True if answered."""
    pop, text = _find_disclosure(page)
    if pop is None:
        return False
    if not is_view_disclosure(text):
        log.warning("a dialog appeared that is NOT the view disclosure; "
                    "refusing to touch it: %r", " ".join(text.split())[:120])
        return False
    log.info("view disclosure located; answering it")
    # Short timeouts on everything. check() waits 30 seconds by default for
    # an input to be actionable, and this checkbox is often a hidden input
    # behind a styled label, so the default made each attempt look like a
    # freeze. If the input cannot be checked, its label is the clickable
    # thing, and clicking the label IS ticking the same box.
    try:
        box = pop.locator("input[type='checkbox']")
        if box.count() > 0:
            try:
                box.first.check(timeout=2500)
            except Exception:
                lbl = pop.get_by_text("I confirm that I have read",
                                      exact=False)
                if lbl.count() > 0:
                    lbl.first.click(timeout=2500)
        for role in ("button", "link"):
            btn = pop.get_by_role(role, name="View", exact=True)
            if btn.count() > 0:
                btn.first.click(timeout=2500)
                log.info("answered the view disclosure")
                return True
        btn = pop.locator("input[type='button'][value='View'], "
                          "input[type='submit'][value='View']")
        if btn.count() > 0:
            btn.first.click(timeout=2500)
            log.info("answered the view disclosure")
            return True
        log.info("disclosure is open but its View button was not found")
    except Exception as e:
        log.info("could not answer the disclosure: %s",
                 str(e).splitlines()[0][:90])
    return False

def _row_matches(row_doc: dict, title: str, date_text: str, account: str) -> bool:
    if _clean(row_doc.get("title")) != _clean(title):
        return False
    if _clean(row_doc.get("displayDate")) != _clean(date_text):
        return False
    # account is "policy insured" joined at discovery time
    return _clean(row_doc.get("accountName")) == _clean(account)


def _fresh_view_target(page, title: str, date_text: str, account: str) -> str:
    """Walk the pager and return TODAY'S postback target for this document.

    Never the stored one. WebForms names repeater controls by row position,
    so ctl02$lnkViewDocument means "row 2 of whichever page is showing", and
    the same name exists on every pager page. A stored target clicked on the
    wrong page would view a different member document under this one's
    filename, which is the worst quiet failure this app could have.
    """
    goto_table_page(page, 1)
    for number in range(1, 21):
        if number > 1 and not goto_table_page(page, number):
            break
        for row_doc in collect_document_index(page):
            if _row_matches(row_doc, title, date_text, account):
                return row_doc.get("documentId") or ""
    return ""


# How long a press has to have been quiet, after an answer that called itself
# a PDF and held none, before that answer's address is asked for once more.
# The PDF the same press handed over another way came 0.1 to 1.9 seconds
# after such an answer in every press measured, so asking sooner would mostly
# ask for nothing new, and asking too soon costs one more request and
# nothing else.
ASK_AGAIN_AFTER = 5.0


def _answer_body(answer) -> bytes:
    """The bytes the browser kept of an answer, or nothing when it kept none
    or would not say."""
    try:
        return intake.body(answer)
    except Exception as e:
        log.info("could not read a PDF answer's body: %s", str(e).splitlines()[0][:90])
        return b""


def _what_it_held(data: bytes) -> str:
    """A few words for the log on bytes that are not a PDF, never the bytes."""
    if not data:
        return "nothing"
    if data.lstrip()[:1] == b"<":
        return "a web page of %d bytes" % len(data)
    return "%d bytes of something else" % len(data)


def _may_ask_again(answer) -> bool:
    """Whether an answer that held no PDF may be asked for once more. Only
    an answer to a GET on Armed Forces Mutual's own host. A postback is a
    POST and is never sent twice, and the browser's PDF viewer is no host
    at all."""
    try:
        return answer.request.method == "GET" and is_safe_url(answer.url)
    except Exception:
        return False


def _ask_again(page, url: str) -> bytes:
    """The PDF at an address on Armed Forces Mutual's own host, asked for
    once more with the browser's cookies, or nothing.

    No redirect is followed. Playwright's own client follows twenty by
    default and checks nothing on the way, so a redirect would carry the
    browser's cookies for wherever it led and could bring back that host's
    PDF (a review probe did both). An answer that is not a PDF is nothing."""
    if not is_safe_url(url):
        return b""
    try:
        resp = page.context.request.get(url, max_redirects=0, timeout=20000)
        body = intake.body(resp) if resp.ok else b""
    except Exception as e:
        log.info("asking again failed: %s", str(e).splitlines()[0][:90])
        return b""
    return body if body.startswith(b"%PDF") else b""


def download_document_row(page, title: str, date_text: str, account: str,
                          out_path) -> bool:
    """Click the row's View control and capture the PDF it produces.

    How the PDF arrives after the postback is not knowable in advance, so
    three channels are watched at once: a download event, a popup whose
    response is a PDF, and a PDF response in the page itself. Whichever
    brings a PDF first wins. Bytes are kept only if they begin %PDF, or if a
    download event brought a ZIP, which the docs module opens.

    An answer that calls itself a PDF can hold none while the same press
    hands the PDF over a moment later (measured 2026-10-05 in Chromium 153
    attached over CDP). A PDF the page reads into a blob leaves its answer
    empty under Playwright 1.63, and the download the page then makes holds
    the bytes. Playwright 1.62 asked the address again by itself when an
    answer came back empty, which hid this, and 1.63 no longer does for a
    document, fetch or XHR answer. A PDF shown in a tab or a window answers
    with the browser's own viewer page, 536 bytes of HTML, and the viewer's
    own answer brings the PDF 0.1 to 1.9 seconds later. So an answer that
    holds no PDF is set aside and the press is listened to until its time
    is up. Once the press has gone quiet, an answer to a GET on this site's
    own host is asked for one more time with the session's cookies,
    following no redirect, and those bytes are measured like any others.
    """
    _clear_leftover_dialog(page)
    target = _fresh_view_target(page, title, date_text, account)
    if not target:
        log.info("could not re-find the row for %r %s", title[:50], date_text)
        return False

    link = page.locator(f'a[href*="{target}"]')
    try:
        if link.count() != 1:
            log.info("expected exactly one link for %s, found %d",
                     target[-40:], link.count())
            return False
        label = _clean(link.first.inner_text(timeout=1500))
    except Exception as e:
        log.info("could not read the View link: %s", e)
        return False
    if FORBIDDEN_CONTROL_RE.search(label) or not SAFE_DOC_CONTROL_RE.search(label):
        log.warning("refusing control %r", label[:60])
        return False

    state = {"download": None}
    # Every answer that calls itself a PDF, in the order they were heard.
    # Only the first was kept, and when it held no PDF the capture ended
    # there while the press went on to hand the PDF over (see above).
    answers: list = []
    # Every window the press opens, not only the newest. Keeping one let a
    # press that opened two close the second and leave the first open.
    popups: list = []

    def on_download(d):
        state["download"] = d

    def on_response(r):
        try:
            if "pdf" in (r.headers.get("content-type") or "").lower():
                answers.append(r)
        except Exception:
            pass

    def on_popup(pop):
        popups.append(pop)
        try:
            pop.on("response", on_response)
        except Exception:
            pass

    page.on("download", on_download)
    page.on("popup", on_popup)
    page.on("response", on_response)
    saved = False
    answered = False
    answer_tries = 0
    # Answers that held no PDF, how many, the addresses that may be asked
    # for once more and those already asked, and the look at which the last
    # such answer was heard.
    held_none = 0
    again: list = []
    asked: set = set()
    quiet_from = 0.0
    try:
        try:
            link.first.click(timeout=15000)
        except Exception as e:
            log.info("click on the View control did not go through: %s",
                     str(e).splitlines()[0][:90])
            return False
        deadline = 30.0
        while deadline > 0 and not saved:
            if state["download"] is not None:
                try:
                    intake.save_download_as(state["download"], out_path)
                    data = Path(out_path).read_bytes()
                    # A tax form that comes as a ZIP holding its PDF is
                    # kept for the docs module, which opens it.
                    if data.startswith(b"%PDF") or _is_document(data, zip_ok=True):
                        saved = True
                    else:
                        Path(out_path).unlink(missing_ok=True)
                        log.warning("download event delivered a non-PDF")
                        break
                except Exception as e:
                    log.info("saving the download failed: %s", e)
                    break
            elif answers:
                answer = answers.pop(0)
                # Each answer read costs a look, so a page that answers
                # without end cannot hold the capture open.
                deadline -= 0.5
                said = intake.refused_count()
                data = _answer_body(answer)
                if data.startswith(b"%PDF"):
                    out = Path(out_path)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shared_folder.write_bytes(out, data)
                    saved = True
                    continue
                held_none += 1
                quiet_from = deadline
                log.info("an answer called itself a PDF and held %s, so the press "
                         "is listened to on", _what_it_held(data))
                # One larger than a document may be is never asked again.
                url = answer.url if _may_ask_again(answer) and intake.refused_count() == said else ""
                if url and url not in again and url not in asked:
                    again.append(url)
            elif again and quiet_from - deadline >= ASK_AGAIN_AFTER:
                url = again.pop(0)
                asked.add(url)
                deadline -= 0.5
                data = _ask_again(page, url)
                if data.startswith(b"%PDF"):
                    out = Path(out_path)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shared_folder.write_bytes(out, data)
                    saved = True
                    log.info("the PDF came when its address was asked for again")
                else:
                    log.info("its address, asked for again, gave no PDF")
            else:
                if not answered and answer_tries < 3:
                    answer_tries += 1
                    answered = _answer_view_disclosure(page)
                page.wait_for_timeout(500)
                deadline -= 0.5
        if not saved and deadline <= 0:
            if held_none:
                log.warning("%d answer(s) called themselves a PDF and held none, and no "
                            "PDF came within 30s for %r", held_none, title[:50])
            else:
                log.info("no PDF arrived within 30s for %r", title[:50])
    finally:
        for event, fn in (("download", on_download), ("popup", on_popup),
                          ("response", on_response)):
            try:
                page.remove_listener(event, fn)
            except Exception:
                pass
        # a popup is the app's own doing, never the user's tab
        for pop in popups:
            try:
                close_tab(pop)
            except Exception:
                pass
        # a full postback can leave the main frame on the rendered document,
        # at the documents page's own address, so put the table back
        # whenever the list is not showing before the next row is looked for
        try:
            if not showing_documents_list(page):
                page.goto(URLS["documents"], wait_until="domcontentloaded",
                          timeout=60000)
                page.wait_for_timeout(2500)
        except Exception:
            pass
    return saved


# ---------------------------------------------------------------------------
# Host allowlist. Added repo-wide after a review found this app would fetch or
# navigate to whatever URL a stored record or a page attribute contained, using
# the live signed-in session. Parsed, never a string prefix, so a lookalike
# host cannot walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {'aafmaa.com'}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    from paperpull_core.urls import is_safe_url as _host_allows
    return _host_allows(url, ALLOWED_HOSTS)
