"""ALL att.com selectors, URLs, and page behavior live here.

When AT&T changes its site, repair this file only.

STATUS: CONFIRMED on the tester's two accounts, wireless and internet, with a full run
on each since 0.37.1 read the bill history past its first eight bills (#26). Round
nine was the first round with bills on disk. Written without an AT&T account and
repaired from two surveys a tester sent (#26). What the surveys showed:

  * Sign-in lands on /acctmgmt/overview, a shop page. The nav's Billing
    link goes to /acctmgmt/billing/mybillingcenter, which shows the
    current bill with "View/print PDF" and "Download PDF" buttons, an
    account picker (the tester holds wireless and fiber), and a "See bill
    history" link to /acctmgmt/billing/billandpaymenthistory?filter=bill.
  * The history page lists past bills as buttons reading "Bill / Jul 23 -
    Aug 22 / $amount", and while it loads the page calls its own API,
    /msapi/webbillexpms/v1/billandpaymenthistory, whose answer is
    content.historyList[] of {type, displayDate, cycleStartDate,
    cycleEndDate, statementId, invoiceIndex, ...}, sixteen entries.
  * Round two's pilot recognized only the current bill and clicked "See
    bill history" instead of "Download PDF" beside it.
  * Round three read all sixteen bills from the API but matched the
    history buttons by accessible name, found none, and then looked for
    "Download PDF" on the history page instead of the billing center.
  * Rounds four and five reached "Download PDF" and clicked it, and
    nothing arrived, no download, no response, no tab, nothing in the
    browser's own download list. Round five had every capture in place.
    So the click either needs a second step, puts the PDF in a viewer,
    or is not landing, and the trace could not tell those apart because
    a click failure was swallowed. Round six records the click's own
    outcome, compares the page before and after, takes a control the
    click revealed as the second step, reads an embedded viewer, and
    tries "View/print PDF" when "Download PDF" gave nothing.
  * Round seven learned from the tester's screenshot that "Download PDF"
    opens a menu of "Regular PDF" and "View/print PDF", and took the
    first as the second step. Round seven's trace then showed the click
    landing and NOTHING appearing, because the menu's entries are not
    buttons, links or menuitems, so the before-and-after comparison of
    those roles could not see them. Round eight finds the entries by
    their text, whatever element they are, waits for one to be visible,
    clicks "Regular PDF", and records every element on the page whose
    text says PDF, with its tag, role and visibility, for the next look.
  * Round eight WORKED. The tester's pilot saved five bills. Two things
    came back with it. The current bill was saved twice, once dated by
    its issue date from the history API and once dated by its due date,
    a record left in discovery.json by round two, which read the date
    off the billing center's current-balance box. And the filename said
    nothing about which account (the tester holds wireless and fiber).
    Round nine reads the account's kind off the account switcher and
    puts it in the summary, drops discovery records the history API no
    longer lists when nothing was downloaded for them, and never takes a
    date that follows the word "due" as a bill date.
  * From 0.34.0 to 0.37.0 every bill older than the newest eight went to
    Manual Review on both accounts. The history shows eight bills a page,
    with "Prev" and "Next" after them, while its API hands the page all
    sixteen, with or without a date range. 0.37.1 turns the list's pages
    with its own Next (find_bill_button), and presses a bill's button only
    while the list still reads as it did when the bill was dated
    (_press_bill).

  So discovery now reads the history API as the page loads it, passively,
  and falls back to the bill buttons. A download opens the history page,
  clicks the bill's own button, then the "Download PDF" it reveals, and
  catches what arrives. The current bill is downloaded from the billing
  center's own button. Only the account in focus is read this round.

  What it does on a first run is deliberately cautious:

  * --login opens a real Edge or Chrome, since att.com runs Akamai bot
    protection that walls the Playwright build of Chromium.
  * --diagnose surveys whatever the billing page turns out to be, records
    its headings, its controls with the guard's verdict on each, and the
    shape of every JSON response, with digit runs masked, and takes no
    screenshot. That file is what a tester attaches to the GitHub issue.
  * --discover reads bill dates from any control that looks like a bill
    download, wherever it sits on the page.
  * --pilot tries to save the newest few, first by fetching a PDF link the
    row carries from inside the page, then by clicking the row's own
    download control and catching either the download event or a PDF
    response, whichever the site produces.

The guesses that most need confirming from a survey are marked GUESS.

SAFETY (this is a phone account with a card on file):
  This module is strictly READ-ONLY. It opens the bill history, reads the
  list of past bills, and saves the PDFs AT&T already generated. It must
  NEVER activate any control that pays a bill, enrolls in autopay or
  paperless, changes a plan, adds a line, upgrades or trades in a device,
  suspends or restores service, moves a number, or edits any setting.
  FORBIDDEN_CONTROL_RE is the guard. A control must ALSO look like a
  document action (SAFE_DOC_CONTROL_RE) before it may be clicked. There is
  no code here that submits a form or confirms a dialog. The few controls
  pressed that are not document controls each have an exact allowlist of
  their own instead, the history's Date range filter (is_range_control),
  a close or dismiss button over the page (dismiss_overlay), and the bill
  list's own "Next", which only shows the next eight bills
  (_next_beside_list, pressed by _press_next on the element it read). A
  bill's own button is pressed on the element that was dated, and a
  failed press presses nothing else, since the Download PDF then showing
  would be another bill's (_press_bill).
"""
from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, NamedTuple, Optional, Tuple

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.controls import dismiss_overlays as _dismiss_overlays
from paperpull_core.controls import safe_selects as _safe_selects

# Everything on its way into a diagnostic file goes through here. It
# lives in core because seventeen apps each had their own copy and
# they drifted into three different versions.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.redirects import REDIRECTS
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.api_census import shape_of as _shape
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import human_date as _human_date
# re-exported: this app's docs module calls it as site.set_download_dir
from paperpull_core.capture import set_download_dir  # noqa: F401
from paperpull_core.capture import snapshot as _snapshot
from paperpull_core.capture import take_download as _take_download
from paperpull_core.capture import clear_copies as _clear_copies
from paperpull_core.capture import ask_again as _ask_again
from paperpull_core.capture import RequestsSince as _RequestsSince
from paperpull_core.capture import take_new_pdf as _take_new_pdf
from paperpull_core.capture import fetch_pdf as _core_fetch_pdf
from paperpull_core.capture import take_new_tab as _core_take_new_tab
from paperpull_core.capture import fetch_as_b64 as _fetch_as_b64
from paperpull_core.controls import control_texts as _control_texts
from paperpull_core import controls as _controls
from paperpull_core.controls import element_of as _element_of
from paperpull_core.controls import place_of as _place_of
from paperpull_core.controls import second_step as _core_second_step
from paperpull_core.controls import controls_named as _controls_named
from paperpull_core.controls import escape_for_locator
from paperpull_core.dates import checked as _checked_date
from paperpull_core.dates import full_year as _full_year
from paperpull_core import pressing
from paperpull_core.words import words_for as _words_for
from paperpull_core.characters import whole_json
from paperpull_core.closing_tabs import close_tab, close_tabs

log = logging.getLogger("att_docs.site")


def _words():
    """This app's own words for paperpull_core.words, from what its source
    calls it, for saying what covered a control."""
    return _words_for("AT&T", sys.modules[__name__])


BASE = "https://www.att.com"
# Read off the signed-in site's own navigation in the first survey
# (#26, 2026-09-20). The Billing link in myAT&T's nav goes to the billing
# center. The overview is where sign-in lands and is the fallback, since
# its nav carries the Billing link, which goto_documents follows. The
# routes guessed before the survey all redirected to the overview.
BILLING_CANDIDATES = [
    f"{BASE}/acctmgmt/billing/mybillingcenter",
    f"{BASE}/acctmgmt/overview",
]
# The bill history, read off the billing center's "See bill history" link
# in the second survey, and the API the page calls to fill it. By the
# diagnose of 0.73.0 the call had moved under one more path segment, and
# the pattern written for its September path heard nothing, so Discover
# listed no bill at all (#287). Any path ending in v1/billandpaymenthistory
# is taken now, read off the address's path alone (is_history_answer), so
# a query value or a fragment carrying those words is never the call. The
# page's own address has no v1, and the answer still has to carry
# content.historyList to give a bill.
HISTORY_URL = f"{BASE}/acctmgmt/billing/billandpaymenthistory?filter=bill"
HISTORY_API_RE = re.compile(r"/v1/billandpaymenthistory(?=/?$|;)", re.I)
# The two buttons that fetch a bill's PDF, exact text from the survey. The
# slash is written \/ because Playwright ends a pattern handed to a locator
# at a bare one and the locator then raises, which kept View/print PDF from
# ever being found here.
PDF_BUTTON_RE = re.compile(r"^\s*(download\s+pdf|view\s*\/\s*print\s+pdf)\s*$", re.I)
# A past bill on the history page, "Bill\nJul 23 - Aug 22\n$xx.xx", is
# found by its period (_period_buttons).
_PERIOD_RE = re.compile(
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})\s*[-\u2013]\s*"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})", re.I)
# A bill button's face begins with the word Bill, then its period and its
# amount, as the tester's survey (#287) and every fixture show it. Only such
# a button is dated as a bill (_date_texts).
_BILL_FACE_RE = re.compile(r"\s*Bill\b", re.I)
# The nav link that leads to the billing center, followed when the
# candidates land somewhere else. GUESS at nothing, this is its exact text.
BILLING_NAV_RE = re.compile(r"^\s*(billing|bill\s*&\s*payments?|bill\s+history)\s*$", re.I)
BILLING_URL = BILLING_CANDIDATES[0]
URLS = {
    "home": f"{BASE}/acctmgmt/overview",
    # Signing in to the billing page sends an unauthenticated user through
    # AT&T's sign-in and back.
    "login": BILLING_URL,
    "documents": BILLING_URL,
    "statements": BILLING_URL,
}

# att.com's own sign-in is on signin.att.com, a subdomain, so it is inside
# the allowlist. A page whose path says sign-in is still treated as signed
# out.
LOGIN_URL_MARKERS = ["/login", "/signin", "/sign-in", "/olam/", "/auth",
                     "/mfa", "/verification", "/challenge", "/idp/"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a wireless carrier. Never pay, never change
# service, never touch a device or a number, never edit the account.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(pay\b|payment|pay\s+bill|autopay|auto\s*pay|schedule\s+payment|"
    r"one[-\s]?time\s+payment|payment\s+(plan|arrangement)|make\s+a\s+payment|"
    r"bank\b|routing|account\s+number|debit|credit\s+card|\bcard\b|wallet|"
    r"enroll|unenroll|sign\s+up|start\s+service|stop\s+service|"
    r"add\s+(a\s+)?line|add[-\s]?on|change\s+plan|\bplans?\b|upgrade|trade[-\s]?in|"
    r"\bbuy\b|\bshop\b|\border\b|\bcart\b|checkout|\bdeals?\b|\boffers?\b|"
    r"transfer\s+(service|number)|port\b|\bsim\b|esim|suspend|restore|"
    r"disconnect|reconnect|new\s+service|move\b|international|roaming|"
    r"enable|disable|activate|deactivate|change\b|edit\b|update\b|modify|manage\b|"
    r"set\s+up|delete|remove|cancel|close\s+account|"
    r"password|passcode|profile\b|settings|preferences|paperless|"
    r"confirm|submit|agree|accept|authorize|\bchat\b|contact\s+us)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|\bpdf\b|statement|document|\bbill\b|bills\b|billing\b|"
    r"invoice|history|see\s+(more|all|older)|show\s+(more|all|older)|load\s+more)", re.I)

# A control that fetches one bill. GUESS at the wording, wide on purpose.
# "Download bill (PDF)", "View bill", "Print bill", "See bill", "Bill PDF".
BILL_CONTROL_RE = re.compile(
    r"^(?!.*\bhistory\b).*?"
    r"((download|view|print|see|open|get)\s+(my\s+|the\s+|this\s+|your\s+|full\s+|"
    r"detailed\s+|past\s+)?(bill|statement|invoice)|"
    r"(bill|statement|invoice)\s*\(?\s*pdf\s*\)?|\bpdf\b)", re.I)

# A link that points straight at a bill PDF, from a row's href.
PDF_HREF_RE = re.compile(r"\.pdf(\?|$)|/pdf\b|format=pdf|bill.*download|download.*bill", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "two-factor",
    "two-step", "authenticator", "confirm your identity", "verify your identity",
    "we sent a code", "device approval", "approve this login", "unusual",
    "are you a robot", "captcha", "let's verify", "check your email",
    "check your phone", "your session has expired", "log back in",
    "access denied", "reference #",   # Akamai's wall, when it fires
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "temporarily unavailable", "http error 429", "unusual traffic",
]

# ---------------------------------------------------------------------------
# Fallback selectors (used by --diagnose only)
# ---------------------------------------------------------------------------
FALLBACK = {
    "doc_row": ("table tbody tr, [role='row'], [class*='bill'], [class*='Bill'], "
                "li[class*='history'], [class*='statement']"),
    "doc_link": "a[href*='.pdf'], a[download], button[class*='download']",
    "download_control": "a[download], a[href$='.pdf'], button:has-text('Download')",
    "page_ready": "table, [role='row'], [class*='bill'], main, [role='main']",
    "next_page": ("a[aria-label*='Next' i], button[aria-label*='Next' i], "
                  "[class*='next']"),
}

# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------
DATE_PATTERNS = [
    (re.compile(r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
                r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
                r"Dec(?:ember)?)\.?\s+(\d{1,2}),?\s+(\d{4})", re.I), "mdY"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy_slash"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2})\b"), "mdy_slash2"),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?!\d)"), "iso"),
]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MONTH_YEAR_RE = re.compile(
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{4})", re.I)
YEAR_RE = re.compile(r"\b(19|20)(\d{2})\b")
_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"]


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
            if kind == "mdy_slash2":
                return f"{_full_year(m.group(3)):04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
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
    m = YEAR_RE.search(text)
    if m:
        year = int(m.group(1) + m.group(2))
        return f"{year:04d}-12-31", str(year)
    return None, ""


_WORD_VALUE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ -]{0,23}$")


def _plain_word(v: str) -> bool:
    """"STATEMENT", "LAST_90_DAYS", not an id, a token or a number."""
    return bool(_WORD_VALUE_RE.match(v)) and sum(ch.isdigit() for ch in v) <= 3


def _safe_query(url: str) -> str:
    """A URL's query parameters, names always, values only when they are
    plain words ("docType=STATEMENT", "range=LAST_90_DAYS"). A value with
    a digit, a token, an id, anything long, is "...". This is what a
    repair needs to make the same call with a wider filter, and nothing
    else."""
    from urllib.parse import urlsplit, parse_qsl
    try:
        pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    except ValueError:
        return ""
    out = []
    for k, v in pairs[:20]:
        out.append("%s=%s" % (k[:30], v if _plain_word(v) else "..."))
    return "&".join(out)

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
    """Names the passcode, CAPTCHA or throttling prompt on screen, or None.
    Visible text only. A page's source can carry every string its scripts
    could ever show, "verification code" included, on a normal day."""
    try:
        if _bill_controls(page).count() > 0:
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
    if SETTINGS_CONTROL_RE.search(name) or AUTH_CONTROL_RE.search(name):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# ---------------------------------------------------------------------------
# Downloads from a real Edge or Chrome attached over CDP. The browser saves
# the file itself, into its own Downloads folder, and Playwright's download
# event never fires. So the browser is pointed at a folder of ours and that
# folder is watched after every click. The Verizon app found this first.
# AT&T's fourth round found it again, with a trace that showed a clean
# click and nothing arriving.
# ---------------------------------------------------------------------------


def _take_new_tab(page, new_pages, out_path: Path) -> bool:
    """A PDF a click opened in a new tab. The core does the reading, this
    app's guard decides which addresses it may read."""
    return _core_take_new_tab(page, new_pages, out_path, is_safe_url)


# ---------------------------------------------------------------------------
# Billing page
# ---------------------------------------------------------------------------

def dismiss_overlay(page) -> None:
    """Put away a cookie banner, a survey prompt or a notice overlay, the
    things that sit over signed-in pages and intercept clicks. Escape
    first, then only a button whose every label says close, dismiss, no
    thanks or not now and nothing else, never accept, and never what
    closes an account or signs out (controls.dismiss_overlays)."""
    _dismiss_overlays(page, FORBIDDEN_CONTROL_RE)


ACCOUNT_KIND_RE = re.compile(
    r"\b(wireless|mobility|mobile|fiber|internet|home\s+phone|phone|tv|u-?verse|directv|prepaid|business)\b", re.I)


def _kind_from_line(line: str) -> str:
    """"Wireless" from a line of the switcher, or "" if it names no kind."""
    m = ACCOUNT_KIND_RE.search(line or "")
    if not m or re.fullmatch(r"account", (line or "").strip(), re.I):
        return ""
    kind = m.group(1).lower()
    return {"mobility": "Wireless", "mobile": "Wireless",
            "u-verse": "TV", "uverse": "TV"}.get(kind, kind.title())


# The switcher, whatever the page calls it. Round nine asked for a button
# whose accessible name begins with "account", and on the fiber account
# the filename came out with no kind in it at all, so that name is not
# what this page gives it. These are tried in turn and the first that
# names a kind wins (#26).
_SWITCHER_JS = r"""() => {
  const want = /\b(wireless|mobility|mobile|fiber|internet|home\s+phone|tv|u-?verse|directv|prepaid|business)\b/i;
  const out = [];
  const nodes = document.querySelectorAll(
    '[class*="switch" i],[id*="switch" i],[class*="account" i],[id*="account" i],' +
    '[aria-label*="account" i],button,[role="button"],[role="tab"],[role="menuitem"]');
  for (const el of nodes) {
    const t = (el.innerText || '').trim();
    if (!t || t.length > 300 || !want.test(t)) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    out.push({text: t, tag: el.tagName.toLowerCase(),
              label: (el.getAttribute('aria-label') || '').slice(0, 80),
              selected: (el.getAttribute('aria-selected') === 'true' ||
                         el.getAttribute('aria-current') !== null ||
                         /(^|\s)(active|selected|current)(\s|$)/i.test(el.className || '')),
              top: Math.round(r.top), left: Math.round(r.left)});
  }
  out.sort((a, b) => (b.selected - a.selected) || (a.top - b.top) || (a.left - b.left));
  return out.slice(0, 8);
}"""


def switcher_candidates(page) -> list:
    """What the page says about which account is in focus. For the survey,
    so a round that gets the kind wrong can be read rather than guessed at."""
    try:
        return page.evaluate(_SWITCHER_JS) or []
    except Exception as e:
        log.info("account switcher: %s", type(e).__name__)
        return []


def current_account_label(page) -> str:
    """The kind of account in focus, "Wireless" or "Internet", read off
    the account switcher's own text. Nothing is clicked. "" when the page
    has no switcher, a person with one account."""
    try:
        loc = page.get_by_role("button", name=re.compile(r"switch\s+account|^\s*account\b", re.I))
        for i in range(min(loc.count(), 6)):
            text = (loc.nth(i).inner_text(timeout=800) or "")
            # The switcher lists every account, and the tester's note is
            # that the one in focus is listed first, the order changing as
            # he switches. Round nine read the lines backwards and so took
            # the kind of the account he was not looking at (#26).
            for line in [ln.strip() for ln in text.splitlines() if ln.strip()]:
                kind = _kind_from_line(line)
                if kind:
                    return kind
    except Exception as e:
        log.info("account switcher: %s", type(e).__name__)
    # The button was not there under that name. Ask the page itself, the
    # one it marks as selected first.
    for cand in switcher_candidates(page):
        for line in [ln.strip() for ln in (cand.get("text") or "").splitlines() if ln.strip()]:
            kind = _kind_from_line(line)
            if kind:
                return kind
    return ""


# "Due Sep 30" is not a bill date. The billing center's current-balance
# box prints the due date beside the "Download PDF" button, and round two
# took it for the bill's own date.
_DUE_BEFORE_DATE_RE = re.compile(r"\bdue\b[^\n]{0,40}$", re.I)


def _date_not_due(text: str) -> Optional[str]:
    """The first date in `text` that is not a due date."""
    for m in re.finditer(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2}", text or "", re.I):
        before = (text or "")[max(0, m.start() - 40):m.start()]
        if _DUE_BEFORE_DATE_RE.search(before):
            continue
        iso = parse_date(m.group(0))
        if iso:
            return iso
    return None


def _bill_controls(page):
    """Every control on the page whose name says it fetches a document.
    The words are this provider's, the rest is the core's."""
    return _controls_named(page, BILL_CONTROL_RE)


def _looks_like_billing(page) -> bool:
    """The billing center, not the overview. The overview carries one
    "View bill" button, which was enough to pass the first version of this
    check and left discovery reading a shop page (#26). The URL decides
    first, then the page has to show more than one bill control or the
    words of a bill history."""
    url = (page.url or "").lower()
    if "/billing/" in url or "billhistory" in url or "/bill/" in url or "billandpaymenthistory" in url:
        return True
    if "/overview" in url:
        return False
    try:
        if _bill_controls(page).count() > 1:
            return True
    except Exception:
        pass
    try:
        body = page.locator("body").inner_text(timeout=5000)
    except Exception:
        return False
    return bool(re.search(r"bill(ing)?\s+(history|period|date)|past\s+bills|previous\s+bills",
                          body, re.I))


def _follow_billing_nav(page) -> bool:
    """From wherever sign-in landed, click the nav's Billing link, once it
    has passed the guard, and say whether that reached the billing center."""
    for role in ("link", "button"):
        try:
            loc = page.get_by_role(role, name=BILLING_NAV_RE)
            if loc.count() == 0:
                continue
            label = (loc.first.inner_text(timeout=1000) or "").strip()
            if not is_safe_control(label):
                continue
            loc.first.click(timeout=5000)
            page.wait_for_timeout(4000)
            dismiss_overlay(page)
            return is_safe_url(page.url or "") and not looks_signed_out(page) and _looks_like_billing(page)
        except Exception as e:
            log.info("billing navigation failed: %s", type(e).__name__)
    return False


def goto_documents(page) -> bool:
    """Open the bill history. The first candidate that is not a sign-in
    page and shows something bill-shaped wins, and the URL it lands on is
    remembered so a later call does not walk the list again."""
    global BILLING_URL
    dismiss_overlay(page)
    if is_safe_url(page.url or "") and not looks_signed_out(page) and _looks_like_billing(page):
        return True
    for url in [BILLING_URL] + [u for u in BILLING_CANDIDATES if u != BILLING_URL]:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
        except Exception as e:
            log.info("navigation failed: %s", type(e).__name__)
            continue
        dismiss_overlay(page)
        if looks_signed_out(page):
            return False
        if _looks_like_billing(page):
            BILLING_URL = url
            return True
        if _follow_billing_nav(page):
            BILLING_URL = page.url.split("?")[0]
            return True
    return False


def scroll_full_page(page, rounds: int = 8, delay_ms: int = 600) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(delay_ms)
        page.keyboard.press("End")
        page.wait_for_timeout(delay_ms)
    except Exception:
        pass


def expand_all(page) -> bool:
    """Click 'See more' / 'Show more' / 'View more bills' repeatedly to
    surface any older bills the history page loads on demand. The label is
    checked against the guard before every click."""
    pat = re.compile(r"^\s*(show|load|view|see)\s+(more|all|older)(\s+bills?)?\s*$|"
                     r"^\s*(older|previous)\s+bills?\s*$", re.I)
    for _ in range(30):
        clicked = False
        failed = False
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=pat)
                if loc.count() > 0 and loc.first.is_visible():
                    label = loc.first.inner_text(timeout=1000) or ""
                    if is_safe_control(label):
                        loc.first.click()
                        page.wait_for_timeout(1500)
                        clicked = True
                        break
            except Exception:
                failed = True
                continue
        if not clicked:
            return not failed
    return True


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "doc"


# The date a bill control belongs to. The control's own name first, then
# the nearest enclosing row or card whose text carries a date, up to six
# levels up. Returned with the container's text so a repair can see what
# the row looked like.
_ROW_OF_JS = r"""el => {
  const dateRe = /(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\/\d{1,2}\/\d{2,4}|\d{4}-\d{2}-\d{2}/i;
  let node = el, depth = 0;
  while (node && depth < 6) {
    const txt = (node.innerText || '').trim();
    if (dateRe.test(txt)) return txt.slice(0, 300);
    node = node.parentElement; depth++;
  }
  return '';
}"""


def _history_from_api(body: dict) -> List[dict]:
    """The bills in one billandpaymenthistory answer, as {date, hint,
    period}. A payment row, if the filter ever lets one through, is left
    out. The statement id and invoice index ride along as the download
    hint. They name a bill, not a person."""
    out = []
    undated = rows = 0
    content = (body or {}).get("content") or {}
    for e in content.get("historyList") or []:
        if not isinstance(e, dict):
            continue
        kind = str(e.get("type") or "")
        if re.search(r"pay", kind, re.I) and not re.search(r"bill", kind, re.I):
            continue
        rows += 1
        iso = parse_date(str(e.get("cycleEndDate") or "")) or parse_date(str(e.get("displayDate") or ""))
        if not iso:
            undated += 1
            continue
        hint = "|".join(str(e.get(k) or "") for k in ("statementId", "invoiceIndex"))
        start = parse_date(str(e.get("cycleStartDate") or ""))
        out.append({"date": iso, "hint": hint, "start": start or ""})
    if undated:
        # Counts only. A service that writes its dates another way would
        # otherwise leave the list to the eight buttons showing with
        # nothing said (#287 review).
        log.warning("the bill history answer had %d of %d bill rows with no date this could read, "
                    "and those were left out", undated, rows)
    return out


def _accounts_named(bodies: list) -> set:
    """The accounts the history answers in `bodies` name, each as its
    number with any spaces taken out. An answer that names none adds
    nothing."""
    named = set()
    for body in bodies or []:
        content = (body or {}).get("content") if isinstance(body, dict) else None
        number = content.get("accountNumber") if isinstance(content, dict) else None
        if isinstance(number, (str, int)) and not isinstance(number, bool):
            number = re.sub(r"\s+", "", str(number))
            if number:
                named.add(number)
    return named


def is_history_answer(url: str) -> bool:
    """Whether `url` is att.com's bill history call, read off the path
    alone, never its query or fragment."""
    from urllib.parse import urlsplit
    if not is_safe_url(url or ""):
        return False
    try:
        path = urlsplit(url).path
    except ValueError:
        return False
    return bool(HISTORY_API_RE.search(path))


def _period_end(text: str, newest_year: int, prev_month: Optional[int]) -> Tuple[Optional[str], Optional[int]]:
    """The end date of "Jul 23 - Aug 22" as ISO. The buttons carry no year,
    so the newest bill takes this year, or last year when its month has
    not come yet, and each older one steps the year back whenever its
    month is later than the one before it."""
    m = _PERIOD_RE.search(text or "")
    if not m:
        return None, prev_month
    month = _MONTHS[m.group(3)[:3].lower()]
    day = int(m.group(4))
    year = newest_year
    if prev_month is not None and month > prev_month:
        year -= 1
    return f"{year:04d}-{month:02d}-{day:02d}", month


def _history_from_buttons(page, today=None, *, unread=None) -> List[dict]:
    """The history page's own bill buttons, when the API was not seen.
    Read and dated by the words on them, exactly as download_bill reads
    and dates them, so a bill listed here is the one Download finds. This
    used to match the buttons' accessible name, which round three found
    reads nothing like their face, and in the diagnose of 0.73.0 it read
    none of the eight showing (#287)."""
    from datetime import date as _date
    today = today or _date.today()
    texts = []
    try:
        loc = _period_buttons(page)
        for i in range(min(loc.count(), 60)):
            texts.append((loc.nth(i).inner_text(timeout=800) or "").strip())
    except Exception as e:
        log.info("history buttons: %s", type(e).__name__)
        if unread is not None:
            unread.append("the history buttons could not all be read")
    return [{"date": iso, "hint": "", "start": ""} for _, _, iso in _date_texts(texts, today)]


def goto_history(page, capture: Optional[list] = None, *, unread=None) -> bool:
    """Open the bill history page. While it loads, the API answer that
    fills it is caught and appended to `capture`, so discovery never has
    to know how the page asks for it."""
    def on_response(res):
        if capture is None or not is_history_answer(res.url):
            return
        if res.status == 204 or res.status in REDIRECTS:
            return
        if res.status >= 400 and unread is not None:
            unread.append("the bill history request failed")
        try:
            capture.append(whole_json(res.json()))
        except Exception:
            if unread is not None:
                unread.append("the bill history response could not be read")

    def on_failed(request):
        if is_history_answer(request.url):
            unread.append("the bill history request failed")

    if unread is not None:
        page.on("requestfailed", on_failed)
    page.on("response", on_response)
    try:
        page.goto(HISTORY_URL, wait_until="domcontentloaded", timeout=60000)
        # Until the API answered, or the bill buttons are on the page,
        # whichever the caller is after, up to fifteen seconds.
        for _ in range(30):
            page.wait_for_timeout(500)
            if capture:
                break
            if capture is None and _period_buttons(page).count() > 0:
                break
        page.wait_for_timeout(1500)
    except Exception as e:
        log.info("goto history failed: %s", type(e).__name__)
        if unread is not None:
            unread.append("the bill history page did not load")
    finally:
        try:
            page.remove_listener("response", on_response)
            if unread is not None:
                page.remove_listener("requestfailed", on_failed)
        except Exception:
            pass
    dismiss_overlay(page)
    return is_safe_url(page.url or "") and not looks_signed_out(page) \
        and "billandpaymenthistory" in (page.url or "")


def collect_download_docs(page, *, unread=None) -> List[RawDoc]:
    """Every bill the account in focus has. The history API as the page
    loads it, else the history page's bill buttons, else the bill
    controls wherever they sit on the page, the way round two read them."""
    docs: List[RawDoc] = []
    seen = set()
    bodies: list = []
    if goto_history(page, bodies, unread=unread):
        account = current_account_label(page)
        bills = []
        named = len(_accounts_named(bodies))
        if named > 1:
            # Answers of two accounts heard on one load. None is taken for
            # the account in focus, and the page's own buttons are read
            # (#287 review). Counts only.
            log.warning("the bill history answers heard named %d accounts, so none of them "
                        "was used", named)
        else:
            for body in bodies:
                bills.extend(_history_from_api(body))
        if not bills:
            bills = _history_from_buttons(page, unread=unread)
            if unread is not None:
                pager = _next_beside_list(page)[1]
                if pager == "found":
                    unread.append("the bill history shows another page")
                elif pager == "unreadable":
                    unread.append("the bill history pager could not be read")
        for b in bills:
            if b["date"] in seen:
                continue
            seen.add(b["date"])
            disp = _human_date(b["date"])
            docs.append(RawDoc(title=f"Monthly Statement - {disp}", date_text=b["date"], account=account,
                               href=b["hint"], text=f"AT&T Bill {disp}", kind="statement"))
        if docs:
            return docs
    elif unread is not None:
        unread.append("the bill history page did not open")
    account = current_account_label(page)
    if expand_all(page) is False and unread is not None:
        unread.append("the bill history could not be expanded")
    scroll_full_page(page)
    ctrls = _bill_controls(page)
    for i in range(ctrls.count()):
        el = ctrls.nth(i)
        try:
            name = (el.get_attribute("aria-label") or el.inner_text(timeout=800) or "").strip()
        except Exception:
            name = ""
        if not is_safe_control(name):
            continue
        try:
            href = el.get_attribute("href") or ""
        except Exception:
            href = ""
        row_text = ""
        iso = _date_not_due(name)
        if not iso:
            try:
                row_text = el.evaluate(_ROW_OF_JS) or ""
            except Exception:
                row_text = ""
            iso = _date_not_due(row_text)
        if not iso or iso in seen:
            continue
        seen.add(iso)
        disp = _human_date(iso)
        docs.append(RawDoc(title=f"Monthly Statement - {disp}", date_text=iso, account=account,
                           href=href if PDF_HREF_RE.search(href or "") else "",
                           text=f"AT&T Bill {disp}", row_index=i, kind="statement"))
    return docs


def _control_for(page, iso: str):
    """The bill control for the bill dated `iso`, matched the same way
    discovery found it, or None."""
    ctrls = _bill_controls(page)
    for i in range(ctrls.count()):
        el = ctrls.nth(i)
        try:
            name = (el.get_attribute("aria-label") or el.inner_text(timeout=800) or "").strip()
        except Exception:
            name = ""
        found = parse_date(name)
        if not found:
            try:
                found = parse_date(el.evaluate(_ROW_OF_JS) or "")
            except Exception:
                found = None
        if found == iso:
            return el, name
    return None, ""


def _fetch_pdf(page, href: str) -> Optional[bytes]:
    """A PDF link fetched from inside the signed-in page, cookies and all.
    The fetching is the core's, the hosts are this app's."""
    return _core_fetch_pdf(page, href, is_safe_url)


def _period_buttons(page):
    """The history page's bill buttons, every button whose visible text
    carries a "Jul 23 - Aug 22" period. Matched on the text a person
    sees, not the accessible name: round three matched the name, which
    a button can carry as an aria-label that reads nothing like its
    face, and found none of them."""
    return page.get_by_role("button").filter(has_text=_PERIOD_RE)


def _bill_button_for(page, iso_date: str, anchor_year: Optional[int] = None,
                     today=None):
    """The history page's button for the bill whose period ends on
    `iso_date`, or None.

    The buttons carry no year, so each one's year is worked out from its
    place in the list, the way discovery reads them. The newest takes
    this year, or last year when its month has not come yet, or
    `anchor_year` when a date range naming a year is showing, and each
    older one steps back a year across January. Only the exact date
    matches.

    It used to match "Aug 22" alone and take the first, so a bill from
    August 2025 asked for while only 2026's were showing would have
    pressed 2026's and saved it under the 2025 date (#26).

    This reads the page showing and nothing else, and hands back a
    locator. find_bill_button turns the list's pages and hands back the
    element itself, which is what download_bill presses."""
    from datetime import date as _date
    today = today or _date.today()
    try:
        dated = _dated_buttons(page, today, anchor_year)
    except Exception as e:
        log.info("bill button lookup failed: %s", type(e).__name__)
        return None, ""
    return _match_bill(dated, iso_date, anchor_year)


def _date_texts(texts: list, today, anchor_year: Optional[int] = None,
                carry: Optional[Tuple[int, int]] = None, start: int = 0) -> list:
    """Each bill button's words in `texts`, from `start` on, with the date
    its period ends, as [(i, text, iso)] in page order, i its place in
    `texts`. The years are worked out as _bill_button_for says. On a later
    page of the list, `carry` is the year and month of the last bill on
    the page before, and the first bill here goes on from it exactly as
    the next button on the same page would have. Starting each page from
    today instead would date a third page a year late (#26)."""
    dated = []
    year, prev = carry if carry else (None, None)
    for i in range(start, len(texts)):
        text = texts[i] or ""
        pm = _PERIOD_RE.search(text)
        if not pm or not _BILL_FACE_RE.match(text):
            # Only a bill's own button. Another with a period on it, ahead
            # of the bills, would set the year for every one of them
            # (#287 review).
            continue
        if year is None:
            month = _MONTHS[pm.group(3)[:3].lower()]
            if anchor_year is not None:
                year = anchor_year
            else:
                year = today.year - (1 if month > today.month else 0)
        iso, prev = _period_end(text, year, prev)
        if not iso:
            continue
        year = int(iso[:4])
        dated.append((i, text, iso))
    return dated


def _dated_buttons(page, today, anchor_year: Optional[int] = None) -> list:
    """The bill buttons showing now, each with the date its period ends,
    as [(el, text, iso)] in page order, el a locator."""
    loc = _period_buttons(page)
    els, texts = [], []
    for i in range(min(loc.count(), 60)):
        el = loc.nth(i)
        els.append(el)
        texts.append((el.inner_text(timeout=800) or "").strip())
    return [(els[i], text, iso) for i, text, iso in _date_texts(texts, today, anchor_year)]


def _match_bill(dated: list, iso_date: str, anchor_year: Optional[int] = None):
    """The (el, text) in `dated` whose period ends on `iso_date`, or
    (None, ""). el is whatever `dated` holds first in each entry."""
    # Under a named year every button has to work out to that year. One
    # that does not means the list crossed January and the years above
    # are off by one, so nothing is matched rather than the wrong bill.
    if anchor_year is not None and any(iso[:4] != str(anchor_year)
                                       for _, _, iso in dated):
        log.info("the %s list crosses a year, so no bill is matched on it",
                 anchor_year)
        return None, ""
    for el, text, iso in dated:
        if iso == iso_date:
            return el, text
    return None, ""


# The history shows its bills eight at a time. The tester's survey (#26)
# lists the eight bill buttons and then "Prev" and "Next" right after the
# last of them. The history API hands the page all sixteen bills whether
# or not a date range is chosen, as the tester's recording showed, so the
# Date range was never what hid the older ones. They are on the next page.
# The list's own Next is the only button of the pager ever pressed. It is
# found as the first button after the last bill button, with nothing but
# Prev, a page number or an unnamed button between, so a carousel's Next
# elsewhere on the page is never taken for it. Every name it has must be
# Next and pass the guard.
PAGER_NEXT_RE = re.compile(r"^\s*(go\s+to\s+)?next(\s+page)?\s*$", re.I)
_PAGER_PREV_RE = re.compile(r"^\s*(go\s+to\s+)?(prev|previous)(\s+page)?\s*$", re.I)
_PAGER_NUMBER_RE = re.compile(r"^\s*((page\s+)?\d{1,3}|\.\.\.|\N{HORIZONTAL ELLIPSIS})\s*$", re.I)
# Pages turned at most for one bill. Sixteen bills are two pages.
PAGER_MAX_TURNS = 4
# How long a turned page may take to draw, in looks 250 ms apart.
_PAGER_POLLS = 40
# The newest bill on a page just turned to has to end within this many
# days before the oldest bill on the page before begins. Bills follow one
# another, so a page that did not turn, or slid by a few bills, or skipped
# a page, fails this and is not read, since its years would be a year out.
_PAGER_JOIN_DAYS = 45

_BUTTON_STATES_JS = r"""els => els.map(e => ({
  text: (e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80),
  label: (e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 80),
  off: !!e.disabled || /^true$/i.test(e.getAttribute('aria-disabled') || '')
}))"""


def _guard_refuses(text: str) -> bool:
    """True when the words name anything the guard refuses, a payment, a
    setting or a sign-in word."""
    text = re.sub(r"\s+", " ", text or "").strip()
    return bool(FORBIDDEN_CONTROL_RE.search(text) or SETTINGS_CONTROL_RE.search(text)
                or AUTH_CONTROL_RE.search(text))


def _pager_word(state: dict) -> str:
    """What a button is, as one fixed word, for finding the list's Next
    and for the trace. "next" only when every name the button has, its
    words and its aria-label, is Next, and none is a word the guard
    refuses. Nothing else about a button ever reaches the trace."""
    state = state or {}
    names = [n for n in (state.get("text") or "", state.get("label") or "") if n]
    if not names:
        return "unnamed"
    if any(_guard_refuses(n) for n in names):
        return "other"
    for word, pat in (("next", PAGER_NEXT_RE), ("prev", _PAGER_PREV_RE),
                      ("number", _PAGER_NUMBER_RE)):
        if all(pat.match(n) for n in names):
            return word
    return "other"


def _next_beside_list(page):
    """The bill list's own Next, as (handle, word, after). It looks and
    clicks nothing. handle is the button to press, or None. word says what
    was found, in fixed words. after is what the few buttons right after
    the last bill button are, in fixed words, so a trace shows the pager
    even when this is wrong. A button with no name at all is never taken
    for Next, only stepped over."""
    try:
        handles = page.get_by_role("button").element_handles()[:200]
        states = page.evaluate(_BUTTON_STATES_JS, handles) or []
    except Exception as e:
        log.info("pager lookup failed: %s", type(e).__name__)
        return None, "unreadable", []
    last = None
    for i, s in enumerate(states):
        text = (s or {}).get("text") or ""
        # A bill's own button only, as _date_texts dates them, so a period
        # button below the bills that is not one never hides Next.
        if _PERIOD_RE.search(text) and _BILL_FACE_RE.match(text):
            last = i
    if last is None:
        return None, "no bill list", []
    after = [_pager_word(s) for s in states[last + 1:last + 7]]
    for k, word in enumerate(after):
        if word == "next":
            if states[last + 1 + k].get("off"):
                return None, "next disabled", after
            return handles[last + 1 + k], "found", after
        if word not in ("prev", "number", "unnamed"):
            break
    return None, "no next beside the list", after


def _press_next(page, handle) -> str:
    """Press the list's Next, read once more just before, on the very
    element that was read. A fixed word for the trace."""
    try:
        state = (page.evaluate(_BUTTON_STATES_JS, [handle]) or [{}])[0]
        if _pager_word(state) != "next" or state.get("off") or not handle.is_visible():
            return "next changed"
        handle.click(timeout=4000)
        return "pressed"
    except Exception as e:
        log.info("pager next: %s", type(e).__name__)
        return "click failed"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _period_texts(page) -> list:
    """The bill buttons' words, in page order."""
    try:
        return [_norm(t) for t in _period_buttons(page).all_inner_texts()]
    except Exception:
        return []


_LIST_TEXTS_JS = r"""els => els.map(e => e.isConnected ? (e.innerText || '') : null)"""


def _read_list(page):
    """The bill buttons showing now, as (handles, words), the words read
    in one go from the very elements held. ([], []) when there are none,
    or when the list keeps changing under the read."""
    for _ in range(3):
        handles = _period_buttons(page).element_handles()[:60]
        if not handles:
            return [], []
        raw = page.evaluate(_LIST_TEXTS_JS, handles) or []
        if len(raw) == len(handles) and all(t is not None for t in raw):
            return handles, [_norm(t) for t in raw]
        page.wait_for_timeout(250)
    return [], []


_SAME_ELEMENT_JS = r"""([a, b]) => a === b"""


class BillButton(NamedTuple):
    """A bill's button as find_bill_button read it. `handle` is the element
    itself and `text` its words. `texts` is the words of every bill button
    on the list as it was read, which no other page read on the way
    matched, and `index` this one's place among them. _press_bill checks
    the list against these before it presses anything."""
    handle: object
    text: str
    index: int
    texts: tuple


def _wait_for_turn(page, before: list) -> bool:
    """True once the bill buttons read differently from `before` and have
    read the same for three looks in a row. A list that empties while the
    next page loads is waited out, and one that never changes is not
    taken for a new page."""
    last, same = None, 0
    for _ in range(_PAGER_POLLS):
        page.wait_for_timeout(250)
        now = _period_texts(page)
        if not now or now == before:
            last, same = None, 0
            continue
        if now == last:
            same += 1
            if same >= 2:
                return True
        else:
            last, same = now, 0
    return False


def _period_start(text: str, end_iso: str):
    """The day a period like "Jul 23 - Aug 22" begins, as a date, worked
    out from the date it ends. None when it cannot be read."""
    from datetime import date as _date
    m = _PERIOD_RE.search(text or "")
    if not m:
        return None
    month, day = _MONTHS[m.group(1)[:3].lower()], int(m.group(2))
    try:
        end_year, end_month = int(end_iso[:4]), int(end_iso[5:7])
        return _date(end_year if month <= end_month else end_year - 1, month, day)
    except ValueError:
        return None


def _pages_join(newer: tuple, older: tuple) -> bool:
    """True when `older`, the first bill of the page just turned to, ends
    shortly before `newer`, the last bill of the page before, begins."""
    from datetime import date as _date
    start = _period_start(newer[1], newer[2])
    try:
        end = _date.fromisoformat(older[2])
    except ValueError:
        return False
    return start is not None and 0 <= (start - end).days <= _PAGER_JOIN_DAYS


def find_bill_button(page, iso_date: str, trace: Optional[list] = None,
                     today=None, anchor_year: Optional[int] = None):
    """The history's button for the bill whose period ends on `iso_date`,
    turning the list's pages to reach an older one. Returns (button,
    turned). button is a BillButton, or None when nothing matched, and
    turned is how many pages were turned, so the caller knows the list is
    no longer on its first page.

    The history shows eight bills a page (#26). When the bill is older
    than every bill showing, the list's own Next is pressed and the next
    page read, its years carried on from the page before, up to
    PAGER_MAX_TURNS pages. Next may show the older bills in place of the
    ones showing or add them below, and either is read. A page that does
    not change, or does not join the page before, ends the search with
    nothing matched rather than a bill dated a year out. `trace` gets what
    happened, in fixed words and counts only, since the file may be posted
    publicly."""
    from datetime import date as _date
    today = today or _date.today()
    try:
        handles, texts = _read_list(page)
    except Exception as e:
        log.info("bill button lookup failed: %s", type(e).__name__)
        return None, 0
    dated = _date_texts(texts, today, anchor_year)
    others: list = []
    i, text = _match_bill(dated, iso_date, anchor_year)
    if i is not None:
        return BillButton(handles[i], text, i, tuple(texts)), 0
    if not dated:
        return None, 0
    note = {"note": "bill list pages", "pager": "", "turned": 0,
            "period_buttons": [len(texts)], "turns": []}
    try:
        for _ in range(PAGER_MAX_TURNS):
            if iso_date >= dated[-1][2]:
                # Not older than the oldest bill showing, so no later page
                # holds it, and nothing is pressed.
                note["pager"] = "not older than this page"
                return None, note["turned"]
            nxt, word, after = _next_beside_list(page)
            note.setdefault("after_list", after)
            note["pager"] = word
            if nxt is None:
                return None, note["turned"]
            pressed = _press_next(page, nxt)
            if pressed != "pressed":
                note["pager"] = pressed
                return None, note["turned"]
            note["turned"] += 1
            if not _wait_for_turn(page, texts):
                note["pager"] = "no change"
                return None, note["turned"]
            new_handles, new_texts = _read_list(page)
            # Next either shows the older bills in place of these or adds
            # them below these. Added below, only the new ones are dated,
            # going on from the last of these, as a new page would be.
            grew = len(new_texts) > len(texts) and new_texts[:len(texts)] == texts
            newer = dated[-1]
            new_dated = _date_texts(new_texts, today, anchor_year,
                                    carry=(int(newer[2][:4]), int(newer[2][5:7])),
                                    start=len(texts) if grew else 0)
            note["turns"].append("grew" if grew else "replaced")
            note["period_buttons"].append(len(new_texts))
            if not new_dated:
                note["pager"] = "empty page"
                return None, note["turned"]
            if not _pages_join(newer, new_dated[0]):
                note["pager"] = "pages do not join"
                return None, note["turned"]
            others.append(tuple(texts))
            handles, texts, dated = new_handles, new_texts, new_dated
            i, text = _match_bill(dated, iso_date, anchor_year)
            if i is not None:
                if tuple(texts) in others:
                    # This page reads word for word like one before it, as
                    # a page two years on can. Its words alone could not
                    # tell the press which of the two is showing.
                    note["pager"] = "pages read alike"
                    return None, note["turned"]
                note["pager"] = "found"
                return BillButton(handles[i], text, i, tuple(texts)), note["turned"]
        note["pager"] = "page limit"
        return None, note["turned"]
    except Exception as e:
        log.info("bill list pages: %s", type(e).__name__)
        note["pager"] = "failed"
        return None, note["turned"]
    finally:
        if trace is not None:
            trace.append(note)


# What _press_bill reports, in fixed words. Only the first two pressed
# the bill's button.
BILL_PRESSED = ("pressed", "pressed after the list redrew")


def _press_bill(page, button: BillButton) -> str:
    """Press a bill's button, and only while the bill list reads word for
    word as it did when the bill was dated, so the press lands on the bill
    that was dated and not on whatever sits in its place on another page
    (#26). Its page reads like no other page read on the way, which
    find_bill_button made sure of, so the same words mean the same page.

    The list is read again, and the element in the bill's place in that
    same read is the one pressed. It is the very element that was dated,
    unless the page drew the list again in between, which the trace says.
    Nothing is forced, and a failed click is not tried again another way,
    since the Download PDF then showing would belong to another bill. A
    fixed word for the trace, one of BILL_PRESSED when it pressed."""
    try:
        handles, now = _read_list(page)
        if tuple(now) != button.texts or button.index >= len(handles):
            return "bill list moved"
        target = handles[button.index]
        same = page.evaluate(_SAME_ELEMENT_JS, [target, button.handle])
    except Exception as e:
        log.info("bill list read again: %s", type(e).__name__)
        return "bill list moved"
    try:
        target.click(timeout=5000)
    except Exception as e:
        log.info("bill button click failed: %s", type(e).__name__)
        return "click failed"
    return BILL_PRESSED[0] if same else BILL_PRESSED[1]


# The history's own date filter. 0.34.1 took it for what hid the older
# bills, and it was not, the list is paged (PAGER_NEXT_RE above). On
# att.com it is a Start date and End date picker, which this never fills
# in, so it is only opened, written down and closed, and only when
# find_bill_button found no button for the bill, whatever stopped it,
# pages turned or not. It stays for a filter made of spans of time (#26).
# None of its words are document words, so the guard refuses them all,
# and each gets an allowlist of its own instead of the guard being
# loosened. The opener, an option that names nothing but a span of time,
# and the button that applies it. The forbidden words are still checked
# first.
RANGE_OPENER_RE = re.compile(
    r"^\s*((select|choose|filter\s+by)\s+)?(a\s+)?date(\s+range)?\s*$", re.I)
# "6 months" and "Past 2 years" are guesses from the round that found the
# menu and no option in it (#26), both still nothing but a span of time.
RANGE_OPTION_RE = re.compile(
    r"^\s*(?:(?:(?:last|past|previous)\s+)?(\d{1,2})\s+months?|"
    r"(?:last|past|previous)\s+([1-9])\s+years?|"
    r"((?:19|20)\d\d)|"
    r"(all)(?:\s+(?:bills|dates|time|history))?|"
    r"(?:this|current|last|previous|past)\s+year)"
    r"\s*$", re.I)
RANGE_APPLY_RE = re.compile(
    r"^\s*(apply|apply\s+filters?|done|show\s+results|view\s+results)\s*$", re.I)


def is_range_control(label: str, pat) -> bool:
    text = re.sub(r"\s+", " ", label or "").strip()
    return bool(text) and not FORBIDDEN_CONTROL_RE.search(text) \
        and bool(pat.match(text))


def _range_choice(labels, iso_date: str, today=None):
    """The option that reaches `iso_date`, and the year it names if any.

    A span counted back from today first, the shortest "last N months"
    that reaches the bill, then "all", because the history's newest bill
    is then this year's and every button's year can be worked out from
    today. A named year only when nothing else reaches, since a year's
    list can hold a bill that ends in January of the next. "Last year" is
    never chosen, because it can mean the calendar year or the last
    twelve months and a wrong guess would shift every date by a year.
    None when nothing on offer covers it, which the trace says."""
    from datetime import date as _date
    today = today or _date.today()
    y, m = int(iso_date[:4]), int(iso_date[5:7])
    back = (today.year - y) * 12 + (today.month - m)
    best = None
    for label in labels:
        mm = RANGE_OPTION_RE.match(label or "")
        if not mm:
            continue
        if mm.group(1) or mm.group(2):
            months = int(mm.group(1)) if mm.group(1) else 12 * int(mm.group(2))
            key, year = ((0, months), None) if back < months else (None, None)
        elif mm.group(4):
            key, year = (1, 0), None
        elif mm.group(3) and int(mm.group(3)) == y:
            key, year = (2, 0), y
        else:
            key, year = None, None
        if key is not None and (best is None or key < best[0]):
            best = (key, label, year)
    return (best[1], best[2]) if best else (None, None)


def _range_options(page) -> list:
    """Every visible element that reads as a range option, with its text."""
    found, seen = [], set()
    for role in ("option", "menuitemradio", "radio", "menuitem",
                 "menuitemcheckbox", "checkbox", "tab", "button", "link"):
        try:
            loc = page.get_by_role(role, name=RANGE_OPTION_RE)
            for i in range(min(loc.count(), 20)):
                el = loc.nth(i)
                text = re.sub(r"\s+", " ", el.inner_text(timeout=500) or
                              el.get_attribute("aria-label") or "").strip()
                if text and text not in seen and el.is_visible():
                    seen.add(text)
                    found.append((el, text))
        except Exception:
            continue
    return found


def _range_texts(page, appeared_texts: set) -> list:
    """Range options that are not controls at all, a list of plain divs,
    found by their words. Only words that appeared when the opener was
    pressed count, so a year printed as a heading on the history is never
    taken for an option."""
    found, seen = [], set()
    try:
        loc = page.get_by_text(RANGE_OPTION_RE)
        for i in range(min(loc.count(), 20)):
            el = loc.nth(i)
            try:
                text = re.sub(r"\s+", " ", el.inner_text(timeout=500) or "").strip()
            except Exception:
                continue
            if (text and text not in seen and text in appeared_texts
                    and is_range_control(text, RANGE_OPTION_RE) and el.is_visible()):
                seen.add(text)
                found.append((el, text))
    except Exception:
        pass
    return found


# What is showing, as the kind of each small visible element and its words,
# so what pressing the opener brought up can be told apart from what was
# there before. The words are cut short and masked before they leave, and
# an input gives its type and whether it asks for a date, never its value.
_SHAPE_JS = r"""() => {
  const items = [];
  const counts = {selects: 0, date_inputs: 0, other_inputs: 0, listboxes: 0,
                  options: 0, comboboxes: 0, checkboxes: 0, radios: 0, dialogs: 0, menus: 0};
  const shown = (e) => {
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
  };
  for (const e of document.querySelectorAll('body *')) {
    if (!shown(e)) continue;
    const tag = e.tagName.toLowerCase();
    const role = e.getAttribute('role') || '';
    const type = tag === 'input' ? (e.getAttribute('type') || 'text').toLowerCase() : '';
    if (tag === 'select') counts.selects++;
    if (role === 'combobox') counts.comboboxes++;
    if (tag === 'input') {
      const hint = [e.getAttribute('placeholder'), e.getAttribute('aria-label'),
                    e.getAttribute('name')].join(' ');
      if (type === 'date' || /date|mm.?dd|dd.?mm|start|end|from/i.test(hint)) counts.date_inputs++;
      else if (type === 'checkbox') counts.checkboxes++;
      else if (type === 'radio') counts.radios++;
      else counts.other_inputs++;
    }
    if (role === 'listbox') counts.listboxes++;
    if (role === 'option' || tag === 'option') counts.options++;
    if (role === 'checkbox' || role === 'menuitemcheckbox') counts.checkboxes++;
    if (role === 'radio' || role === 'menuitemradio') counts.radios++;
    if (role === 'dialog' || tag === 'dialog') counts.dialogs++;
    if (role === 'menu') counts.menus++;
    if (e.children.length > 3) continue;
    const text = tag === 'input' ? '' : (e.innerText || '').trim().replace(/\s+/g, ' ');
    if (tag !== 'input' && tag !== 'select' && !role && (!text || text.length > 40)) continue;
    if (text.length > 40) continue;
    items.push({tag, role, type, text});
    if (items.length >= 600) break;
  }
  return {items, counts};
}"""


def _page_shape(page) -> dict:
    try:
        return page.evaluate(_SHAPE_JS) or {"items": [], "counts": {}}
    except Exception:
        return {"items": [], "counts": {}}


# The words a date filter is made of, which are the only words about a
# new element that may reach the file. Anything else is reported by its
# length. The file is attached to a public issue, and masking let a name,
# a street and a phone number through when a review tried it before
# 0.34.2, because masking removes what it recognizes and this keeps only
# what it recognizes.
RANGE_WORDS_RE = re.compile(
    r"^\s*(from|to|start(\s+date)?|end(\s+date)?|date(\s+range)?|cancel|close|"
    r"reset|clear|custom(\s+range)?|select(\s+a)?\s+(date|range|period)|"
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*)\s*$", re.I)


def _range_words(text: str) -> dict:
    """An element's text for the trace, only when it is a date filter's
    own word, and its length otherwise."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if text and any(p.match(text) for p in (RANGE_OPTION_RE, RANGE_APPLY_RE,
                                            RANGE_OPENER_RE, RANGE_WORDS_RE)):
        return {"text": text[:40]}
    return {"text_len": min(len(text), 999)}


def _appeared(before: dict, after: dict) -> list:
    """The elements in `after` that `before` did not have."""
    def key(x):
        return (x.get("tag", ""), x.get("role", ""), x.get("type", ""), x.get("text", ""))
    had = {key(x) for x in before.get("items", [])}
    return [x for x in after.get("items", []) if key(x) not in had]


def _opener_state(el) -> dict:
    """What the opener says about itself, never its text beyond the label
    the allowlist already matched."""
    try:
        return el.evaluate(
            "e => ({tag: e.tagName.toLowerCase(), role: e.getAttribute('role') || '',"
            " expanded: e.getAttribute('aria-expanded') || '',"
            " haspopup: e.getAttribute('aria-haspopup') || '',"
            " controls: !!e.getAttribute('aria-controls')})") or {}
    except Exception:
        return {}


# A dropdown's option words, read in one go.
_OPTIONS_JS = "s => Array.from(s.options).map(o => o.text)"


def _try_range_selects(page, iso_date: str, today, note: dict):
    """Choose the span in a plain select, through the shared filter.
    (True, year) when one was set, False when a dropdown could not be
    read, None otherwise.

    The year a span names dates every bill button, so the span has to be
    set where the list follows it. A dropdown whose name or options could
    not be read may be the list's own filter. Then a dropdown of spans
    after it may be one the list does not follow, and finding none after
    it does not mean the page has none, so no span is chosen at all, in a
    dropdown or in anything a Date range opener shows. Set anywhere else,
    the year would date the list as it stands, and its bill of the same
    month would be pressed and saved for an older one."""
    missed = []
    try:
        # Through the shared filter, which refuses every dropdown on a page
        # that is not signed in and any whose surroundings name a payment
        # or a transfer. A dropdown whose options look like spans of time
        # is not reason enough to set it on a page nobody has confirmed.
        for sel, _identity in _safe_selects(page, FORBIDDEN_CONTROL_RE,
                                            signed_out=looks_signed_out,
                                            limit=6, unread=missed):
            try:
                labels = [re.sub(r"\s+", " ", t).strip() for t in
                          (sel.evaluate(_OPTIONS_JS) or [])]
            except Exception:
                missed.append(sel)
                continue
            if not any(RANGE_OPTION_RE.match(t) for t in labels):
                continue
            if missed:
                break
            label, year = _range_choice(labels, iso_date, today)
            note.update(kind="select", options=[redact(t)[:40] for t in labels][:12],
                        chose=redact(label or "")[:40])
            if label and is_range_control(label, RANGE_OPTION_RE):
                sel.select_option(label=label)
                page.wait_for_timeout(2500)
                return True, year
    except Exception as e:
        log.info("date range select: %s", type(e).__name__)
    if missed:
        note["kind"] = "a dropdown could not be read"
        log.info("no date range chosen for %s, a dropdown could not be read", iso_date)
        return False
    return None


def widen_range(page, iso_date: str, trace: Optional[list] = None,
                today=None):
    """Open the history's date filter and choose a span that reaches
    `iso_date`. Returns (chose, anchor_year). chose is False when there
    was no filter, no option covering it, or a dropdown that could not be
    read, and the trace says which, with the options it saw, so a wrong
    guess costs one report and not a round of guessing."""
    note = {"note": "date range", "wanted": iso_date}

    def done(result):
        if trace is not None:
            trace.append(note)
        return result

    # A plain select first, since choosing in one clicks nothing.
    got = _try_range_selects(page, iso_date, today, note)
    if got is False:
        return done((False, None))
    if got:
        return done(got)

    opener = None
    for getter in (lambda: page.get_by_role("button", name=RANGE_OPENER_RE),
                   lambda: page.get_by_role("combobox", name=RANGE_OPENER_RE),
                   lambda: page.get_by_text(RANGE_OPENER_RE)):
        try:
            loc = getter()
            for i in range(min(loc.count(), 4)):
                el = loc.nth(i)
                text = (el.inner_text(timeout=500) or
                        el.get_attribute("aria-label") or "").strip()
                if is_range_control(text, RANGE_OPENER_RE) and el.is_visible():
                    opener = el
                    break
        except Exception:
            continue
        if opener is not None:
            break
    if opener is None:
        note["kind"] = "none found"
        return done((False, None))

    # The 0.34.1 file found the opener and then no option at all, with the
    # page's buttons unchanged (#26). Whether the menu opened, and what it
    # is made of, is written down this time.
    before = _page_shape(page)
    note["opener"] = _opener_state(opener)
    try:
        opener.click(timeout=4000)
        note["opener_click"] = "ok"
    except Exception as e:
        # A timed-out click may still have landed, so it is not pressed again.
        note["opener_click"] = type(e).__name__
        log.info("date range opener: %s", type(e).__name__)

    # The menu can open a moment after the click, so it is looked for a
    # few times, and the opener is never pressed again.
    options, kind, after = [], "menu", before
    for _ in range(6):
        page.wait_for_timeout(600)
        options = _range_options(page)
        if options:
            break
    after = _page_shape(page)
    appeared = _appeared(before, after)
    note["opener_after"] = _opener_state(opener).get("expanded", "")
    note["appeared_count"] = len(appeared)
    if not options:
        # A select that only exists once the opener is pressed.
        got = _try_range_selects(page, iso_date, today, note)
        if got is False:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            return done((False, None))
        if got:
            note["kind"] = "select after opener"
            return done(got)
    if not options:
        options = _range_texts(page, {x.get("text", "") for x in appeared})
        kind = "text"
    labels = [t for _, t in options]
    label, year = _range_choice(labels, iso_date, today)
    note.update(kind=kind, options=[redact(t)[:40] for t in labels][:12],
                chose=redact(label or "")[:40])
    if not label:
        note["appeared"] = [
            {"tag": x.get("tag", ""), "role": x.get("role", ""),
             "type": x.get("type", ""), **_range_words(x.get("text", ""))}
            for x in appeared[:20]]
        note["counts_before"] = before.get("counts", {})
        note["counts_after"] = after.get("counts", {})
        note["buttons"] = _buttons_seen(page)
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return done((False, None))
    el = next(e for e, t in options if t == label)
    try:
        el.click(timeout=4000)
        page.wait_for_timeout(1200)
        for role in ("button", "link"):
            loc = page.get_by_role(role, name=RANGE_APPLY_RE)
            if loc.count() and loc.first.is_visible():
                text = (loc.first.inner_text(timeout=500) or "").strip()
                if is_range_control(text, RANGE_APPLY_RE):
                    loc.first.click(timeout=4000)
                    note["applied"] = True
                    break
        page.wait_for_timeout(2500)
    except Exception as e:
        log.info("date range option: %s", type(e).__name__)
    return done((True, year))


def _buttons_seen(page, limit: int = 12) -> list:
    """The visible text of the page's buttons, digits masked, for a trace
    that has to explain why nothing matched."""
    out = []
    try:
        loc = page.get_by_role("button")
        for i in range(min(loc.count(), 80)):
            try:
                text = (loc.nth(i).inner_text(timeout=300) or "").strip()
            except Exception:
                continue
            if text:
                out.append(redact(text).replace("\n", " / ")[:60])
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out


def _pdf_button(page):
    """The "Download PDF" or "View/print PDF" button on the page, once it
    has passed the guard, or None."""
    for pat in (re.compile(r"^\s*download\s+pdf\s*$", re.I), PDF_BUTTON_RE):
        try:
            loc = page.get_by_role("button", name=pat).or_(page.get_by_role("link", name=pat))
            for i in range(min(loc.count(), 6)):
                el = loc.nth(i)
                label = (el.inner_text(timeout=800) or el.get_attribute("aria-label") or "").strip()
                if is_safe_control(label) and el.is_visible():
                    return el, label
        except Exception:
            continue
    return None, ""


_SECOND_STEP_RE = re.compile(
    r"^\s*(download|download\s+(pdf|bill|now)|save|save\s+(as\s+)?pdf|pdf|full\s+bill|"
    r"(regular|standard|full|detailed|accessibility)\s+pdf|"
    r"bill\s+pdf|view\s*/\s*print\s+pdf|print|ok|continue|get\s+(my\s+)?bill)\s*$", re.I)

_VIEWER_JS = r"""() => {
  const out = [];
  for (const e of document.querySelectorAll("iframe, embed, object")) {
    const src = e.getAttribute("src") || e.getAttribute("data") || "";
    if (src) out.push(src.slice(0, 300));
  }
  return out;
}"""


_REGULAR_PDF_RE = re.compile(r"^\s*regular\s+pdf\s*$", re.I)
_VIEW_PRINT_RE = re.compile(r"^\s*view\s*\/\s*print\s+pdf\s*$", re.I)

# Every element whose own text says PDF, with what it is and whether it
# can be seen. The menu under "Download PDF" is made of elements that are
# not buttons, links or menuitems, which is why round seven saw nothing.
_PDF_TEXTS_JS = r"""() => {
  const out = [];
  const seen = new Set();
  for (const e of document.querySelectorAll('body *')) {
    if (e.children.length > 3) continue;
    const t = (e.innerText || '').trim().replace(/\s+/g, ' ');
    if (!t || t.length > 60 || !/pdf/i.test(t)) continue;
    const key = e.tagName + '|' + t;
    if (seen.has(key)) continue;
    seen.add(key);
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    const visible = r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
    out.push({text: t, tag: e.tagName.toLowerCase(), role: e.getAttribute('role') || '',
              cls: (e.className || '').toString().slice(0, 40), visible});
    if (out.length >= 25) break;
  }
  return out;
}"""


def _pdf_texts(page) -> list:
    try:
        return page.evaluate(_PDF_TEXTS_JS) or []
    except Exception:
        return []


# Where a menu entry sits that says it is not this press's menu. The control
# pressed left the page, or the page was loaded anew, or neither could be told.
_NOT_THIS_PRESS = frozenset((_controls.LEFT_THE_PAGE, _controls.LOADED_ANEW, _controls.NOT_READ))


def _menu_entry(page, pat, place, wait_ms: int = 4000, trace: Optional[list] = None):
    """A visible element whose whole text matches `pat`, found by text so
    the element's kind does not matter, waited for up to `wait_ms` since a
    menu opens a moment after the click. Guard checked. None if absent.

    `place` is where the press that opened the menu was made
    (controls.place_of). An entry is taken only while the control pressed
    is still on the page it was pressed on, since a page drawn anew may
    show another bill. Where in the page AT&T draws the menu itself was
    never recorded, so where the entry sits goes in the trace and is not
    required yet, and a trace from a tester can settle it."""
    deadline = wait_ms
    while True:
        try:
            loc = page.get_by_text(pat)
            for i in range(min(loc.count(), 6)):
                el = loc.nth(i)
                try:
                    text = re.sub(r"\s+", " ", (el.inner_text(timeout=500) or "")).strip()
                except Exception:
                    continue
                if pat.match(text) and is_safe_control(text) and el.is_visible():
                    entry = _element_of(el)
                    where = _controls.where_it_sits(place, entry)
                    if trace is not None:
                        trace.append({"note": "where the menu entry sits", "where": where})
                    if where in _NOT_THIS_PRESS:
                        log.info("a menu entry is not on the page the press was made on, "
                                 "so it is not pressed")
                        try:
                            if entry is not el and entry is not None:
                                entry.dispose()
                        except Exception:
                            pass
                        return None, ""
                    return entry, text
        except Exception:
            pass
        if deadline <= 0:
            return None, ""
        page.wait_for_timeout(500)
        deadline -= 500


def _second_step(page, appeared: set, place, trace: Optional[list] = None):
    """A control the click revealed whose text says it finishes a download,
    once it has passed the guard and sits where the press at `place` put
    it, or None. The choosing is the core's, the words this provider uses
    and the guard are this app's."""
    return _core_second_step(page, appeared, _SECOND_STEP_RE, is_safe_control, place, trace)


def _take_viewer(page, out_path: Path, trace: Optional[list]) -> bool:
    """A PDF the click put into an embedded viewer on the page, read from
    the viewer's source. A blob: source is read through the page, any
    other is host checked first."""
    try:
        srcs = page.evaluate(_VIEWER_JS) or []
    except Exception:
        srcs = []
    if trace is not None and srcs:
        trace.append({"note": "embedded viewers after the click", "sources": [redact(x)[:120] for x in srcs[:5]]})
    for src in srcs:
        try:
            if src.startswith("blob:") or is_safe_url(src):
                b64 = _fetch_as_b64(page, src)
                if b64:
                    data = intake.decode(b64)
                    if data[:5] == b"%PDF-":
                        shared_folder.write_bytes(out_path, data)
                        return True
        except Exception as e:
            log.info("viewer read failed: %s", type(e).__name__)
    return False


def _view_print_button(page):
    """The "View/print PDF" button, once it has passed the guard, or None."""
    pat = re.compile(r"^\s*view\s*\/\s*print\s+pdf\s*$", re.I)
    try:
        loc = page.get_by_role("button", name=pat).or_(page.get_by_role("link", name=pat))
        for i in range(min(loc.count(), 4)):
            el = loc.nth(i)
            label = (el.inner_text(timeout=800) or el.get_attribute("aria-label") or "").strip()
            if is_safe_control(label) and el.is_visible():
                return el, label
    except Exception:
        pass
    return None, ""


# What _catch_pdf adds to the list of controls it was handed when its
# control left the page before anything pressed it. A page's own words
# never hold a NUL, so no label can read as this.
_LEFT_THE_PAGE = "\x00left the page"
# What it adds when its press through the page raised, so the press may
# have been made and nothing more is pressed for this bill.
_PRESS_UNSURE = "\x00a press that may have been made"
# And what it adds when the page had its control turned off, so nothing was
# pressed (pressing.TurnedOff).
_TURNED_OFF = "\x00turned off"


def _catch_pdf(page, el, label: str, out_path: Path, trace: Optional[list] = None,
               dl_dir=None, pressed: Optional[list] = None) -> bool:
    """Click `el` and save whatever PDF the site produces, a file landing
    in `dl_dir`, a download event, a PDF response in this tab, a new tab,
    an embedded viewer, or a second control the click revealed. `trace`
    collects what happened, the click's own outcome included, so a failed
    attempt says which of those it was not. `pressed`, when given, gets the
    words of every control pressed, so the caller can tell what was tried.
    It is one list for the whole bill. A control the page has turned off
    leaves the bill only when nothing was pressed for the bill before, since
    what an earlier press began may still bring its PDF, and then the run
    stops as it did."""
    ctx = page.context
    got: dict = {}
    downloads: list = []
    # Answers to a request this press made, from its tab or one it opened,
    # that called themselves a PDF and read empty. Asked for once more only
    # when nothing else brings the document (capture.ask_again).
    empty_answers: list = []
    made_here = _RequestsSince(page, ctx.pages)

    def on_download(dl):
        downloads.append(dl)

    def on_response(res):
        try:
            url = res.url or ""
            if not is_safe_url(url):
                return
            ct = (res.headers.get("content-type") or "").lower()
            if trace is not None and ("json" in ct or "pdf" in ct or "octet" in ct or "zip" in ct):
                trace.append({"status": res.status, "type": ct[:40], "url": redact(url)[:160]})
            if got:
                return
            if "pdf" in ct or "octet" in ct:
                body = intake.body(res)
                if body[:5] == b"%PDF-":
                    got["body"] = body
                elif not body and not got and made_here.made(res.request) \
                        and (res.request.method, url) not in empty_answers:
                    # A PDF the page reads into a blob leaves its answer
                    # empty under Playwright 1.63 (capture.ask_again).
                    empty_answers.append((res.request.method, url))
        except Exception:
            pass

    ctx.on("response", on_response)
    page.on("download", on_download)
    before = set(ctx.pages)
    seen = _snapshot(dl_dir)
    controls_before = _control_texts(page)

    def landed() -> bool:
        # Pointed at a folder, the browser can save the only copy there and
        # leave the event's own file empty, so that file is taken rather than
        # the document asked for a second time (capture.take_download).
        if downloads and _take_download(downloads[0], dl_dir, seen, out_path, zip_ok=True):
            return True
        if got:
            shared_folder.write_bytes(out_path, got["body"])
            return True
        return _take_new_pdf(dl_dir, seen, out_path, zip_ok=True)

    def wait_for_pdf(seconds: int) -> bool:
        for _ in range(seconds):
            if landed():
                return True
            page.wait_for_timeout(1000)
        return landed()

    try:
        try:
            el.scroll_into_view_if_needed(timeout=4000)
        except Exception:
            pass
        # Where the press is made, read just before it, so a control the
        # press reveals is taken only where the press put it
        # (controls.second_step).
        place = _place_of(page, el)
        # Playwright's own press, and through the page only when nothing
        # covered the control, its press never reached the page and nothing
        # it should bring came. What cannot be told stops the run, and the
        # control is never pressed twice (pressing.press_once).
        try:
            outcome = pressing.press_once(
                page, el, what="the control for this bill", words=_words(),
                guard=is_safe_control, dl_dir=dl_dir,
                brought=lambda: bool(downloads or got or (_control_texts(page) - controls_before)))
        except pressing.TurnedOff:
            # Something was pressed for this bill already, and what it began
            # may still bring a PDF, so the run stops there as it did.
            if pressed and any(not p.startswith("\x00") for p in pressed):
                raise
            # The page has turned the control off, so nothing was pressed and
            # nothing this document brings can come. No second step is looked
            # for, and the document is left for review and the next run while
            # the run goes on (pressing.TurnedOff).
            if trace is not None:
                trace.append({"note": "the control is turned off on the page, so nothing was pressed"})
            if pressed is not None:
                pressed.append(_TURNED_OFF)
            return False
        if outcome.error is not None:
            log.info("click on %r failed: %s", label, str(outcome.error)[:120])
        # A press through the page that raised may have been made, so its
        # control is counted as pressed too (review of 0.45.0).
        if pressed is not None and outcome.how != pressing.GONE:
            pressed.append(label)
        if trace is not None:
            if outcome.error is None:
                trace.append({"note": "clicked", "control": redact(label)[:60]})
            else:
                trace.append({"note": "click failed", "control": redact(label)[:60],
                              "error": str(outcome.error)[:160]})
            if outcome.how == pressing.MADE:
                trace.append({"note": "the press reached the page although it raised, "
                                      "so it was not made again", "control": redact(label)[:60]})
            elif outcome.how == pressing.THROUGH_THE_PAGE and outcome.page_error is None:
                trace.append({"note": "clicked through the DOM instead", "control": redact(label)[:60]})
            elif outcome.how == pressing.THROUGH_THE_PAGE:
                trace.append({"note": "DOM click failed too", "error": str(outcome.page_error)[:160]})
        if outcome.how == pressing.GONE:
            # Nothing was pressed, so nothing this document brings can come,
            # and whatever the page shows now is not this press's. No second
            # step is looked for, and the document is left for another run.
            if trace is not None:
                trace.append({"note": "the control left the page before it was pressed"})
            if pressed is not None:
                pressed.append(_LEFT_THE_PAGE)
            return False
        if wait_for_pdf(12):
            return True
        # What did the click change? A menu or a dialog with the real
        # download control, a viewer with the PDF in it, or nothing.
        appeared = _control_texts(page) - controls_before
        pdf_texts = _pdf_texts(page)
        if trace is not None:
            trace.append({"note": "after the click", "url": redact(page.url or "")[:160],
                          "appeared": [redact(t) for t in sorted(appeared)[:15]],
                          "pdf_texts": [{**x, "text": redact(x["text"])} for x in pdf_texts],
                          "new_tabs": len([p for p in ctx.pages if p not in before])})
        if _take_viewer(page, out_path, trace):
            return True
        if _take_new_tab(page, [p for p in ctx.pages if p not in before], out_path):
            return True
        # The press through the page raised, so it may have been made, and
        # nothing more is pressed for this bill (pressing.Pressed). No menu
        # entry is pressed, and what the press brought is still waited for.
        unsure_press = outcome.page_error is not None
        if unsure_press:
            if trace is not None:
                trace.append({"note": "the press through the page raised, so nothing more is pressed"})
            if pressed is not None:
                pressed.append(_PRESS_UNSURE)
        # The menu under "Download PDF" holds "Regular PDF", which saves
        # the file, and "View/print PDF", which opens a tab. Found by text.
        step, step_label = (None, "") if unsure_press else _menu_entry(page, _REGULAR_PDF_RE, place, trace=trace)
        if step is None and not unsure_press:
            step, step_label = _second_step(page, appeared, place, trace)
        # Not when View/print PDF is the control just pressed, which its
        # words would find again and press a second time.
        if step is None and not unsure_press and not _VIEW_PRINT_RE.match(label or ""):
            step, step_label = _menu_entry(page, _VIEW_PRINT_RE, place, wait_ms=1000, trace=trace)
        if step is None and not unsure_press and trace is not None:
            trace.append({"note": "no menu entry found after the click",
                          "pdf_texts_now": [{**x, "text": redact(x["text"])} for x in _pdf_texts(page)]})
        if step is not None:
            try:
                step.click(timeout=8000)
                if pressed is not None:
                    pressed.append(step_label)
                if trace is not None:
                    trace.append({"note": "second step clicked", "control": redact(step_label)[:60]})
            except Exception as e:
                if trace is not None:
                    trace.append({"note": "second step click failed", "control": redact(step_label)[:60],
                                  "error": str(e)[:160]})
                # One Playwright waited for and found turned off was never
                # pressed, and what Download PDF began may still bring its
                # PDF, so the run stops there (pressing.TurnedOff).
                pressing.turned_off_after_a_press(
                    page, step, e, css=pressing.BUTTONS + ", " + pressing.LINKS,
                    what="the second step for this bill", words=_words(),
                    step="press the second step")
                # A click that raised may have been made, so nothing more is
                # pressed for this bill, View/print PDF again least of all
                # (review of 0.45.0's fixes).
                if pressed is not None:
                    pressed.extend([step_label, _PRESS_UNSURE])
            if wait_for_pdf(20):
                return True
            if _take_viewer(page, out_path, trace) or \
                    _take_new_tab(page, [p for p in ctx.pages if p not in before], out_path):
                return True
        if wait_for_pdf(15):
            return True
        if _take_new_tab(page, [p for p in ctx.pages if p not in before], out_path):
            return True
        # Nothing else brought it, so the one answer that read empty is asked
        # for once more (capture.ask_again).
        if _ask_again(page, empty_answers, out_path, is_safe_url, zip_ok=False):
            return True
        log.info("click on %r produced no PDF", label)
        # The control pressed has left the page since, so the bill was drawn
        # anew and a View/print PDF showing now may be another bill's.
        # download_bill presses nothing more for this one.
        if pressed is not None and not _controls.pressed_still_there(place):
            if trace is not None:
                trace.append({"note": "the control pressed left the page after its press"})
            pressed.append(_LEFT_THE_PAGE)
        return False
    finally:
        made_here.stop()
        for name, fn in (("response", on_response),):
            try:
                ctx.remove_listener(name, fn)
            except Exception:
                pass
        try:
            page.remove_listener("download", on_download)
        except Exception:
            pass
        close_tabs([p for p in ctx.pages if p not in before])
        # What the browser saved into the folder while the document came
        # some other way, read off the answer or asked for again, goes when
        # it is an exact copy of the one saved (capture.clear_copies).
        try:
            _clear_copies(dl_dir, seen, out_path)
        except Exception:
            pass


def download_bill(page, dl_dir, iso_date: str, out_path, hint: str = "",
                  trace: Optional[list] = None) -> bool:
    """Save the bill whose period ends on `iso_date`. The history page's
    button for that bill is clicked, which shows the bill, then the
    "Download PDF" it reveals, and whatever arrives is caught. When the
    history has no button for it (the current bill lives on the billing
    center), the billing center's own "Download PDF" is used, provided the
    bill shown there carries this date. When the bill's button is found
    but cannot be pressed as it was read, nothing more is pressed and the
    bill is left for review. Nothing else is ever clicked. A Download PDF
    the page has turned off is not pressed, and nothing more is pressed for
    the bill, which is left for review and the next run.

    `dl_dir` is where the attached browser saves a download, watched
    after every click."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Every control pressed for this bill, through every attempt below.
    tried: list = []

    if goto_history(page):
        # An older bill is on a later page of the history, which shows
        # eight at a time. Every bill that failed on both accounts in
        # 0.34.1 to 0.37.0 was one of these (#26).
        found, turned = find_bill_button(page, iso_date, trace)
        if found is None:
            # The Date range works on the list as the page first shows it.
            # After pages were turned the page is opened again first, so a
            # span chosen there is read from its first page, and not dated
            # as a first page from whatever page the search stopped on.
            if not turned or goto_history(page):
                chose, anchor = widen_range(page, iso_date, trace)
                if chose:
                    found, _ = find_bill_button(page, iso_date, trace, anchor_year=anchor)
        if found is not None and is_safe_control(found.text):
            pressed = _press_bill(page, found)
            if trace is not None:
                trace.append({"note": "bill button", "press": pressed})
            if pressed not in BILL_PRESSED:
                # The Download PDF showing now, if any, belongs to the bill
                # selected before, not this one, so nothing more is pressed.
                # The billing center shows the current bill only and is not
                # tried either.
                log.info("the bill button for %s was not pressed: %s", iso_date, pressed)
                return False
            page.wait_for_timeout(2000)
            dismiss_overlay(page)
            # The bill opens in place or on its own page, and its Download
            # PDF may take a moment to appear. It is waited for as long as
            # ever. View/print PDF, which PDF_BUTTON_RE names too, is taken
            # only once that wait is over, so a page that draws it first
            # still gets Download PDF.
            btn, blabel = None, ""
            for _ in range(10):
                btn, blabel = _pdf_button(page)
                if btn is not None and not _VIEW_PRINT_RE.match(blabel):
                    break
                page.wait_for_timeout(1000)
            if btn is not None:
                if _catch_pdf(page, btn, blabel, out_path, trace, dl_dir, tried):
                    return True
                # Turned off on the page, so nothing was pressed for the bill,
                # and nothing else is pressed for it either.
                if _TURNED_OFF in tried:
                    return False
                # Download PDF left the page before anything pressed it, so the
                # page was drawn anew, and a View/print PDF found on it now may
                # be another bill's. Nothing more is pressed for this one.
                if _LEFT_THE_PAGE in tried:
                    return False
                # Its press through the page raised, so it may have been made,
                # and nothing more is pressed for this bill (review of 0.45.0).
                if _PRESS_UNSURE in tried:
                    return False
                # Download PDF gave nothing. View/print PDF is the other
                # control the survey saw, and it may open the PDF in a tab.
                # It is pressed once at most, so not when that attempt has
                # pressed it already, as the button or from Download PDF's
                # menu.
                if not any(_VIEW_PRINT_RE.match(t or "") for t in tried):
                    alt, alabel = _view_print_button(page)
                    if alt is not None and alabel.lower() != blabel.lower():
                        if _catch_pdf(page, alt, alabel, out_path, trace, dl_dir, tried):
                            return True
                        # Nor the billing center's Download PDF after a
                        # View/print PDF that may have been pressed. An
                        # earlier mark of that kind ended the bill above, so
                        # one here is View/print PDF's own.
                        if _PRESS_UNSURE in tried:
                            return False
            else:
                log.info("no Download PDF after opening the bill for %s", iso_date)
                if trace is not None:
                    trace.append({"note": "no Download PDF button after the bill button",
                                  "url": redact(page.url or "")[:160],
                                  "buttons": _buttons_seen(page)})
        else:
            log.info("no bill button for %s on the history page", iso_date)
            if trace is not None:
                trace.append({"note": "no bill button for this date on the history page",
                              "wanted": iso_date, "period_buttons": _period_buttons(page).count(),
                              "buttons": _buttons_seen(page)})

    # The current bill, on the billing center, which is a page of its
    # own and has to be opened as one. The history page passes the
    # billing check too, which is how round three looked for the button
    # there and never here.
    try:
        page.goto(BILLING_CANDIDATES[0], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
    except Exception as e:
        log.info("could not open the billing center: %s", type(e).__name__)
        return False
    if looks_signed_out(page) or not is_safe_url(page.url or ""):
        return False
    dismiss_overlay(page)
    try:
        body = page.locator("body").inner_text(timeout=5000)
    except Exception:
        body = ""
    shown = set()
    for m in re.finditer(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}", body, re.I):
        iso = parse_date(m.group(0))
        if iso:
            shown.add(iso)
    btn, blabel = _pdf_button(page)
    if btn is None:
        log.info("no Download PDF on the billing center for %s", iso_date)
        if trace is not None:
            trace.append({"note": "no Download PDF on the billing center",
                          "url": redact(page.url or "")[:160], "buttons": _buttons_seen(page)})
        return False
    if shown and iso_date not in shown:
        log.info("the billing center shows %s, not %s, so its PDF is not this bill",
                 sorted(shown)[-1], iso_date)
        if trace is not None:
            trace.append({"note": "billing center shows other dates", "dates": sorted(shown)[-3:]})
        return False
    return _catch_pdf(page, btn, blabel, out_path, trace, dl_dir, tried)


# ---------------------------------------------------------------------------
# Diagnose. A survey a tester can attach to an issue. No screenshot, since a
# billing page shows names, numbers and amounts. Digit runs are masked and
# JSON bodies are recorded as shape only.
# ---------------------------------------------------------------------------
_ROW_JS = r"""() => {
  const out = [];
  for (const tr of document.querySelectorAll('table tr, [role=row], li, [class*="bill" i]')) {
    const txt = (tr.innerText || '').trim();
    if (!txt) continue;
    const link = tr.querySelector("a[href]");
    out.push({text: txt.slice(0, 200), href: link ? link.getAttribute('href') : ''});
  }
  return out.slice(0, 200);
}"""

SURVEY_LINK_RE = re.compile(
    r"^\s*((see|view|show)\s+)?(bill(ing)?\s+)?(history|bills|statements|past\s+bills|"
    r"previous\s+bills|documents|billing|bill\s*&\s*payments?|view\s+bill)\s*$", re.I)


def collect_documents(page) -> List[RawDoc]:
    """Loose row scrape used only by --diagnose. Every row that carries a
    date, a link or the word download, with digits masked."""
    docs: List[RawDoc] = []
    seen = set()
    try:
        rows = page.evaluate(_ROW_JS)
    except Exception:
        rows = []
    for i, r in enumerate(rows):
        text = redact((r.get("text") or "").strip())
        if not text:
            continue
        has_date = parse_date(text) or MONTH_YEAR_RE.search(text)
        href = redact(r.get("href", "") or "")
        if not (has_date or href or "download" in text.lower()):
            continue
        title = text.splitlines()[0][:200]
        date_text = next((ln for ln in text.splitlines()
                          if parse_date(ln) or MONTH_YEAR_RE.search(ln)), "")
        key = (title, date_text, href, text[:60])
        if key in seen:
            continue
        seen.add(key)
        docs.append(RawDoc(title=re.sub(r"\s+", " ", title), date_text=date_text,
                           href=href, text=text[:400], row_index=i))
    # A row with a date is a document row, and those are what a repair
    # wants to see first, ahead of a nav full of links.
    docs.sort(key=lambda d: 0 if d.date_text else 1)
    return docs


def _page_summary(page) -> dict:
    out = {"url": redact(page.url or ""), "title": ""}
    try:
        out["title"] = redact(page.title() or "")
    except Exception:
        pass
    try:
        heads = page.locator("h1, h2, h3").all_inner_texts()
        out["headings"] = [redact(h.strip())[:80] for h in heads if h.strip()][:30]
    except Exception:
        out["headings"] = []
    controls = []
    for role in ("link", "button", "tab", "menuitem"):
        try:
            loc = page.get_by_role(role)
            for i in range(min(loc.count(), 100)):
                el = loc.nth(i)
                try:
                    text = (el.inner_text(timeout=300) or "").strip()
                except Exception:
                    text = ""
                if not text:
                    try:
                        text = (el.get_attribute("aria-label") or "").strip()
                    except Exception:
                        text = ""
                if not text:
                    continue
                href = ""
                if role == "link":
                    try:
                        href = el.get_attribute("href") or ""
                    except Exception:
                        pass
                controls.append({"role": role, "text": redact(text)[:60],
                                 "href": redact(href)[:120],
                                 "safe": is_safe_control(text),
                                 "bill": bool(BILL_CONTROL_RE.search(text)),
                                 "survey": bool(SURVEY_LINK_RE.match(text.strip()))})
        except Exception:
            pass
    out["controls"] = controls
    out["bill_controls"] = sum(1 for c in controls if c["bill"])
    return out


def survey(page, dwell_ms: int = 4000, max_follow: int = 6) -> dict:
    """What the signed-in billing area looks like, without downloading
    anything. Records each page, its headings and controls with the
    guard's verdict on each, and every JSON or PDF response att.com sends
    while the page settles. Then follows, one at a time and back again,
    the few links whose text is a billing word. No screenshot."""
    seen: list = []

    def on_response(res):
        try:
            url = res.url or ""
            if not is_safe_url(url):
                return
            ct = (res.headers.get("content-type") or "").lower()
            if "json" not in ct and "pdf" not in ct:
                return
            entry = {"url": redact(url)[:200], "status": res.status, "type": ct[:40]}
            try:
                entry["method"] = res.request.method
                body = res.request.post_data or ""
                if body.lstrip().startswith("{"):
                    import json as _json
                    parsed = whole_json(_json.loads(body))
                    if isinstance(parsed, dict):
                        entry["post_keys"] = sorted(str(k) for k in parsed)[:30]
            except Exception:
                pass
            q = _safe_query(url)
            if q:
                entry["query"] = q[:240]
            if "json" in ct:
                try:
                    entry["shape"] = _shape(whole_json(res.json()))
                except Exception:
                    entry["shape"] = "unreadable"
            seen.append(entry)
        except Exception:
            pass

    page.on("response", on_response)
    report = {"pages": [], "responses": seen}
    try:
        page.wait_for_timeout(dwell_ms)
        start = _page_summary(page)
        report["pages"].append(start)
        followed = 0
        for c in start["controls"]:
            if followed >= max_follow or c["role"] not in ("link", "button") or not c["survey"]:
                continue
            if not is_safe_control(c["text"]):
                continue
            try:
                link = page.get_by_role(c["role"], name=re.compile(
                    "^" + escape_for_locator(c["text"].replace("#", "")) + "$", re.I)).first
                if link.count() == 0:
                    continue
                before = page.url
                tabs_before = set(page.context.pages)
                link.click(timeout=5000)
                page.wait_for_timeout(dwell_ms)
                # A control that opened a new tab (a document vendor behind
                # a single sign-on, a PDF) is surveyed there, then the tab
                # is closed. Off the provider's hosts it is still recorded,
                # marked, and nothing on it is followed.
                for extra in [p for p in page.context.pages if p not in tabs_before]:
                    try:
                        extra.wait_for_load_state("domcontentloaded", timeout=15000)
                        tab = _page_summary(extra)
                        tab["opened_tab_from"] = c["text"]
                        tab["off_host"] = not is_safe_url(extra.url or "")
                        report["pages"].append(tab)
                    except Exception as e:
                        report.setdefault("notes", []).append(
                            "could not read the tab %r opened: %s" % (c["text"], str(e)[:120]))
                    try:
                        close_tab(extra)
                    except Exception:
                        pass
                if not is_safe_url(page.url or ""):
                    page.go_back()
                    continue
                summary = _page_summary(page)
                summary["followed_from"] = c["text"]
                report["pages"].append(summary)
                followed += 1
                if page.url != before:
                    page.go_back(wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(1500)
            except Exception as e:
                report.setdefault("notes", []).append(
                    "could not follow %r: %s" % (c["text"], str(e)[:120]))
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    return report


# ---------------------------------------------------------------------------
# Host allowlist. Parsed, never a string prefix, so a lookalike host cannot
# walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {"att.com"}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)
