"""ALL wellsfargo.com selectors, URLs, and page behavior live here.

When Wells Fargo changes its site, repair this file only.

STATUS: CONFIRMED for credit card statements on a tester's account (#27).
Written without a Wells Fargo account, from what is publicly known about
Wells Fargo Online, so that someone who holds an account could test it
without writing code. In v0.52.0 a tester's run saved the credit card
statements on a real account. Checking, savings, mortgage and loan
statements and tax documents are UNVERIFIED, since no run has met them,
and no survey has come back, so the guesses below are still marked GUESS.
On a first run it is deliberately cautious.

  * --login opens a real Edge or Chrome, since wellsfargo.com runs bot
    protection that walls the Playwright build of Chromium.
  * --diagnose surveys whatever the Statements & Documents page turns out
    to be, records its headings, its controls with the guard's verdict on
    each, and the shape of every JSON response, with digit runs masked,
    and takes no screenshot. That file is what a tester attaches to the
    GitHub issue.
  * --discover reads statement dates from any control that looks like a
    statement or tax document, wherever it sits on the page.
  * --pilot tries to save the newest few, by fetching a PDF link the row
    carries from inside the page, or by clicking the row's own control
    and catching a download event, a PDF response or a new tab.

The guesses that most need confirming from a survey are marked GUESS. The
one most likely to matter: Wells Fargo lists statements one account at a
time behind an account picker. A tester's recording on a checking account
of four showed that picker and the section it sits in (#27), and the app
now drives both, see "Statements & Documents" below.
The credit card page's "For time period" picker defaults to Recent
statements. Discovery reads every year it offers for each account, and a
download selects its statement's year before looking for its control.

SAFETY (this is a bank account that can move money):
  This module is strictly READ-ONLY. It opens Statements & Documents,
  reads the list, and saves the PDFs Wells Fargo already generated. It
  must NEVER activate any control that transfers, pays, sends money by
  Zelle, wires, deposits, opens or closes an account, changes a limit or
  an address, or edits any setting. FORBIDDEN_CONTROL_RE is the guard. A
  control must ALSO look like a document action (SAFE_DOC_CONTROL_RE)
  before it may be clicked. There is no code here that submits a form or
  confirms a dialog. Two controls without document words are pressed on
  the way to the Statements & Documents page, each only when no link to it
  shows and only while it says it is closed. They are the page's Menu
  button, a button whose whole name is Menu, and the top bar's Accounts
  button, a button whose whole name is Accounts, whose menu holds the link
  (#27). Of that menu nothing but the link is ever pressed. The statement
  time-period picker is pressed only by its measured identity and whole
  label, and its options must be Recent statements or a four-digit year.
"""
from __future__ import annotations

import contextlib
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.controls import dismiss_overlays as _dismiss_overlays

# Everything on its way into a diagnostic file goes through here. It
# lives in core because seventeen apps each had their own copy and
# they drifted into three different versions.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows, join as _join_url
from paperpull_core.api_census import shape_of as _shape
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import human_date as _human_date
# re-exported: this app's docs module calls it as site.set_download_dir
from paperpull_core.capture import set_download_dir  # noqa: F401
from paperpull_core.capture import snapshot as _snapshot
from paperpull_core.capture import take_download as _take_download
from paperpull_core.capture import is_document as _is_document
from paperpull_core.capture import clear_copies as _clear_copies
from paperpull_core.capture import ask_again as _ask_again
from paperpull_core.capture import RequestsSince as _RequestsSince
from paperpull_core.capture import take_new_pdf as _take_new_pdf
from paperpull_core.capture import fetch_pdf as _core_fetch_pdf
from paperpull_core.capture import take_new_tab as _core_take_new_tab
from paperpull_core.capture import take_same_tab as _core_take_same_tab
from paperpull_core.controls import control_texts as _control_texts
from paperpull_core.controls import place_of as _place_of
from paperpull_core.controls import second_step as _core_second_step
from paperpull_core.controls import controls_named as _controls_named
from paperpull_core.controls import escape_for_locator
from paperpull_core.dates import checked as _checked_date
from paperpull_core.dates import full_year as _full_year
from paperpull_core import pressing
from paperpull_core.words import words_for as _words_for
from paperpull_core.characters import whole_json
from paperpull_core.closing_tabs import close_tab, close_tabs, close_target

log = logging.getLogger("wellsfargo_docs.site")


def _words():
    """This app's own words for paperpull_core.words, from what its source
    calls it, for saying what covered a control."""
    return _words_for("Wells Fargo", sys.modules[__name__])


BASE = "https://connect.secure.wellsfargo.com"
# Wells Fargo Online's signed-in pages live on connect.secure, and the
# Statements & Documents area under /edocs/ (both measured, #27). The page
# is reached by its own link, never by this address, see goto_documents.
# The address is kept as where a record says its document was listed.
SIGNED_IN_HOST = "connect.secure.wellsfargo.com"
BILLING_URL = f"{BASE}/edocs/statements"
URLS = {
    "home": f"{BASE}/accounts/start",
    # The sign-in opens on the public home page, which has the sign-on form.
    # The statements address, a page only a signed-in session can show, came
    # up blank in PaperPull Server's Chrome instead of sending the person on
    # to sign on, while signing in from the home page worked (#27).
    "login": "https://www.wellsfargo.com/",
    "documents": BILLING_URL,
    "statements": BILLING_URL,
}

# "session_timeout" is where Wells Fargo sent a tester's tab when it ended
# the session, on its way to the sign-off page (#27).
LOGIN_URL_MARKERS = ["/login", "/signin", "/sign-in", "/auth/", "/mfa",
                     "/verification", "/challenge", "/authenticate", "session_timeout"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a bank. Never move money, never open or
# close anything, never change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(transfer|zelle|\bwire\b|\bpay\b|payment|bill\s*pay|autopay|auto\s*pay|"
    r"deposit|withdraw|send\s+money|request\s+money|move\s+money|"
    r"\bapply\b|open\s+(an?\s+)?account|close\s+(an?\s+)?account|stop\s+(an?\s+)?check|"
    r"\bloan\b|\bborrow|"
    r"\bcard\b|\bcards\b|replace|activate|lock|unlock|\bpin\b|limit|"
    r"overdraft|alerts?\b|\bbudget|\bgoal|\brewards?\b|\boffers?\b|"
    r"enroll|unenroll|sign\s+up|paperless|delivery\s+preference|"
    r"enable|disable|change\b|edit\b|update\b|modify|manage\b|"
    r"set\s+up|delete|remove|cancel|dispute|"
    r"password|passcode|username|profile\b|settings|preferences|contact\s+info|\baddress\b|"
    r"confirm|submit|agree|accept|authorize|\bchat\b|contact\s+us|"
    r"beneficiar|nickname|order\s+checks|stop\s+payment)", re.I)

_PERIOD_YEAR_CONTROL_RE = re.compile(
    r"(?:For\s+time\s+period\s+)?(?:19|20)[0-9]{2}(?:\s*Selected)?", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|\bpdf\b|statement|document|\bletter\b|notice|"
    r"1099|1098|5498|tax\s+(form|document)|history|"
    r"see\s+(more|all|older)|show\s+(more|all|older)|load\s+more)|"
    r"\A(?:" + _PERIOD_YEAR_CONTROL_RE.pattern + r")\Z", re.I)

# A control that fetches one document. GUESS at the wording, wide on
# purpose. "View", "Download", "View PDF", "Statement", "1099-INT".
BILL_CONTROL_RE = re.compile(
    r"((download|view|print|open|get)\s*(my\s+|the\s+|this\s+|your\s+)?(statement|document|pdf|tax|letter|notice|1099|1098)|"
    r"(statement|document|tax\s+form|1099|1098|5498)\s*\(?\s*pdf\s*\)?|\bpdf\b|"
    r"^\s*(view|download|open)\s*$)", re.I)

# A link that points straight at a PDF, from a row's href.
PDF_HREF_RE = re.compile(r"\.pdf(\?|$)|/pdf\b|format=pdf|statement.*download|download.*statement|docId|documentId", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "two-factor",
    "two-step", "authenticator", "confirm your identity", "verify your identity",
    "we sent a code", "device approval", "approve this login", "unusual",
    "are you a robot", "captcha", "let's verify", "check your email",
    "check your phone", "your session has expired", "log back in",
    "access denied", "reference #",
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "temporarily unavailable", "http error 429", "unusual traffic",
]

# ---------------------------------------------------------------------------
# Fallback selectors (used by --diagnose only)
# ---------------------------------------------------------------------------
FALLBACK = {
    "doc_row": ("table tbody tr, [role='row'], [class*='statement'], [class*='Statement'], "
                "li[class*='document'], [class*='document']"),
    "doc_link": "a[href*='.pdf'], a[download], button[class*='download']",
    "download_control": "a[download], a[href$='.pdf'], button:has-text('Download')",
    "page_ready": "table, [role='row'], [class*='statement'], main, [role='main']",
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


def _refused(name: str) -> bool:
    """Whether words say something no press here may do, whatever else
    they say."""
    return bool(FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
                or AUTH_CONTROL_RE.search(name))


def _passes_control_guards(name: str) -> bool:
    if not name or _refused(name):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    # Year-only actions require a verified period-picker context.
    return _passes_control_guards(name) and not _PERIOD_YEAR_CONTROL_RE.fullmatch(name)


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
    with _StaysOnHost(page):
        _dismiss_overlays(page, FORBIDDEN_CONTROL_RE)


def _bill_controls(page):
    """Every control on the page whose name says it fetches a document.
    The words are this provider's, the rest is the core's."""
    return _controls_named(page, BILL_CONTROL_RE)


def _shows_documents(page) -> bool:
    try:
        return _bill_controls(page).count() > 0
    except Exception:
        return False


def _shows_dated_documents(page) -> bool:
    """Whether the page shows a document control that reads with a date,
    not only one that names documents, "View statements" on the accounts
    summary say, which is a way to them and not one of them."""
    try:
        if not _shows_documents(page):
            return False
        survey = _survey(page)
        return len(survey) + len(getattr(survey, "held", ())) > 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Statements & Documents
#
# MEASURED on a tester's checking account of four, a recording of
# 2026-10-15 (#27). The page lives under /edocs/ on connect.secure, and
# every signed-in address there carries a token of the session in its
# query. An address typed without one ended the tester's session, a 302 to
# a session timeout and then the sign-off page, so a signed-in tab is never
# sent to a typed address. The page is reached by its own Statements &
# Documents link.
#
# The statements sit in a section whose heading is a button, "Statements
# and Disclosures", pressed only when it says it is closed, since pressing
# an open one closes it. Inside is an account picker, a combobox whose
# entries read "<nickname> ...<last four>", the one shown with "Selected"
# after it. Each statement is a link with no address, "Statement 09/30/26
# (123K, PDF)", that opens the PDF in this same tab.
# ---------------------------------------------------------------------------
# The link's whole name, "Statements & Documents", or "View Statements &
# Documents" as the Accounts menu names it (#27).
DOCUMENTS_LINK_RE = re.compile(r"^\s*(?:view\s+)?statements?\s*(?:&|and)\s*documents\s*$", re.I)
STATEMENTS_SECTION_RE = re.compile(r"^\s*statements?\s*(?:&|and)\s*disclosures\s*$", re.I)
# The page's menu, a button named exactly Menu, opened only to show a
# Statements & Documents link it holds when none shows on the page (#27).
# A tester's run from the accounts summary found no such link to press,
# where a link drawn behind a menu would not show.
MENU_BUTTON_RE = re.compile(r"^\s*menu\s*$", re.I)
# The top bar's Accounts button, opened only when no Statements & Documents
# link shows and no Menu button shows. A tester's accounts summary
# draws the link only inside the menu this button opens, as View Statements
# & Documents, and builds that menu only when it is opened (#27). The same
# menu holds Close an Account, Stop Future Payments, overdraft services and
# more, and of it only the link, by its whole name, is ever pressed.
ACCOUNTS_BUTTON_RE = re.compile(r"^\s*accounts\s*$", re.I)
# How long a menu that was opened is given to show the link, in milliseconds.
_MENU_SHOW_MS = 5000
# How long the link's press is given to open the statements page, in
# milliseconds.
_OPEN_MS = 20000
# The roles the Statements & Documents control has been seen in, or could
# be drawn in, a link, a button or an entry of a menu.
_DOCUMENTS_ROLES = ("link", "button", "menuitem")

# An entry of the account picker, the nickname and the masked last four,
# and "Selected" after the one shown, read from its text, where a word
# drawn for a screen reader alone can come with no space before it.
ACCOUNT_OPTION_RE = re.compile(
    r"^\s*(?P<label>\S.{0,80}?(?:\.{3}|\*{3,4})\s?\d{4}\)?)(?:\s*selected)?\s*$", re.I)
_ACCOUNT_TAIL_RE = re.compile(r"(?:\.{3}|\*{3,4})\s?(\d{4})\)?\s*$")
_ACCOUNT_SHAPE_RE = re.compile(r"(?:\.{3}|\*{3,4})\s?\d{4}\b")
# Choosing an entry of the picker only changes which account's statements
# the section lists. An entry is still never pressed when it says any of
# this, though its shape is an account's.
ACCOUNT_OPTION_FORBIDDEN_RE = re.compile(
    r"transfer|zelle|\bwire\b|send\s+money|move\s+money|\bpay\b|payment|"
    r"open\s+(an?\s+)?(new\s+)?account|add\s+(an?\s+)?account|sign\s*(off|out)|log\s*(off|out)", re.I)

# How long the section's statements have to show once the page is open, and
# an account's once it is chosen, in milliseconds.
_SHOW_MS = 15000
# How long an account's list is given to draw once its answer came.
_SETTLE_MS = 1500
# How long between two looks at the period picker while it is waited for, in
# milliseconds. The tests shorten it.
_POLL_MS = 250


def account_label(name: str) -> str:
    """An entry of the account picker as the records keep it, its nickname
    and masked last four without "Selected", or "" for words that are not
    an account's."""
    m = ACCOUNT_OPTION_RE.match(" ".join((name or "").split()))
    return m.group("label").strip() if m else ""


def account_tail(label: str) -> str:
    """The masked last four an account's label ends with, or "" for a label
    that shows none."""
    m = _ACCOUNT_TAIL_RE.search(label or "")
    return m.group(1) if m else ""


def is_account_option(name: str) -> bool:
    name = " ".join((name or "").split())
    if not ACCOUNT_OPTION_RE.match(name):
        return False
    return not (ACCOUNT_OPTION_FORBIDDEN_RE.search(name) or AUTH_CONTROL_RE.search(name)
                or SETTINGS_CONTROL_RE.search(name))


def _signed_in_area(url: str) -> bool:
    return is_safe_url(url) and (urlsplit(url).hostname or "").lower() == SIGNED_IN_HOST


def _on_edocs(url: str) -> bool:
    path = urlsplit(url or "").path.lower()
    return _signed_in_area(url) and path.startswith("/edocs/") and not path.startswith("/edocs/support/")


def _shows_a_pdf(page) -> bool:
    try:
        return "pdf" in str(page.evaluate("() => document.contentType || ''") or "").lower()
    except Exception:
        return False


def _cannot_open(why: str, facts: Optional[dict] = None) -> pressing.Stop:
    return pressing.Stop("open the statements page", why, [
        "The run could not open Statements & Documents from the page the Wells Fargo window shows.",
        "Open Statements & Documents in that window yourself, then press Resume here.",
        "The run never types a Wells Fargo address into a signed-in window, since that "
        "ended a tester's session (#27)."], facts)


def _first_visible(loc, limit: int = 6):
    try:
        for i in range(min(loc.count(), limit)):
            el = loc.nth(i)
            if el.is_visible():
                return el
    except Exception:
        pass
    return None


def _label_of(el) -> str:
    try:
        return " ".join(((el.get_attribute("aria-label", timeout=_READ_MS) or "")
                         or (el.inner_text(timeout=_READ_MS) or "")).split())
    except Exception:
        return ""


# A control's own words, read six ways for the check before its press.
#
#   label     its aria-label
#   text      what it holds as text, innerText, which keeps words put there
#             for a screen reader alone and marks hidden from one
#   said      its text with every part hidden from a screen reader or not
#             drawn at all left out, the way its name is made from its text
#   labelled  the text of the parts aria-labelledby names, only when every
#             one of them is a drawn part of the control itself, else ""
#   seen      its text with every part not drawn, drawn under 2 pixels, cut
#             away, outside the control's own box, see-through or in a color
#             of no strength left out, the ways words are put there for a
#             screen reader alone
#   style     what its style draws before and after it and each of its parts,
#             read only for words the guard refuses
#
# A tester's View Statements & Documents in the Accounts menu was found by
# its name, and its text alone, read again, refused it in both runs (#27).
_OWN_WORDS_JS = r"""(el) => {
  const box = el.getBoundingClientRect();
  const notDrawn = (e) => {
    const s = getComputedStyle(e);
    return s.display === 'none' || s.visibility === 'hidden';
  };
  const unspoken = (e) => e.getAttribute('aria-hidden') === 'true' || notDrawn(e);
  const strength = (color) => {
    const m = /rgba?\(([^)]*)\)/.exec(color || '');
    const p = m ? m[1].split(/[\s,\/]+/).filter(Boolean) : [];
    return p.length > 3 ? parseFloat(p[3]) : 1;
  };
  // A color is passed down to every part, and see-through is not, so the
  // color is asked of the element holding a text, and see-through of each
  // part on the way down (unseen).
  const faint = (e) => strength(getComputedStyle(e).color) === 0;
  const unseen = (e) => {
    if (notDrawn(e)) return true;
    const s = getComputedStyle(e);
    if (parseFloat(s.opacity) === 0) return true;
    if (s.display === 'contents') return false;
    if ((s.clip && s.clip !== 'auto') || (s.clipPath && s.clipPath !== 'none')) return true;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return true;
    return r.right <= box.left || r.left >= box.right || r.bottom <= box.top || r.top >= box.bottom;
  };
  // `shown`, when given, is asked of the element holding a text before
  // that text is read.
  const read = (node, skip, shown) => {
    let out = '';
    const own = !shown || shown(node);
    for (const c of node.childNodes) {
      if (c.nodeType === Node.TEXT_NODE) { if (own) out += c.data; }
      else if (c.nodeType === Node.ELEMENT_NODE && !skip(c)) {
        const inline = getComputedStyle(c).display.startsWith('inline');
        const t = read(c, skip, shown);
        out += inline ? t : ' ' + t + ' ';
      }
    }
    return out;
  };
  const style = [el, ...el.querySelectorAll('*')].slice(0, 300)
    .flatMap((e) => ['::before', '::after'].map((p) => getComputedStyle(e, p).content))
    .filter((c) => c && c !== 'none' && c !== 'normal').join(' ');
  const ownPart = (p) => {
    if (!p || p === el || !el.contains(p)) return false;
    for (let e = p; e && e !== el; e = e.parentElement) if (unspoken(e)) return false;
    return true;
  };
  const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
  const root = el.getRootNode();
  const parts = ids.map((id) => (root.getElementById ? root.getElementById(id) : null));
  const own = parts.length > 0 && parts.every(ownPart);
  return {label: el.getAttribute('aria-label') || '', labelled_by: ids.length > 0,
          labelled: own ? parts.map((p) => read(p, unspoken)).join(' ') : '',
          text: el.innerText || '', said: read(el, unspoken),
          seen: read(el, unseen, (e) => !faint(e)), style: style,
          hidden_elements: el.querySelectorAll('[aria-hidden=true]').length};
}"""
_READINGS = ("label", "text", "said", "labelled", "seen", "style")
_STATEMENTS_WORD_RE = re.compile(r"\bstatements?\b", re.I)
_DOCUMENTS_WORD_RE = re.compile(r"\bdocuments?\b", re.I)
# A soft hyphen and the characters of no width, which a control's name
# leaves out and its text keeps, so a name that is whole reads whole.
_NO_WIDTH = dict.fromkeys((0x00AD, 0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF))


def _own_words(el) -> Optional[dict]:
    """A control's own words read six ways (_OWN_WORDS_JS), each with the
    characters of no width taken out and its spaces made single, or None
    when they cannot be read."""
    try:
        seen = el.evaluate(_OWN_WORDS_JS, timeout=_READ_MS) or {}
    except Exception:
        return None
    words = {k: " ".join(str(seen.get(k) or "").translate(_NO_WIDTH).split()) for k in _READINGS}
    words["labelled_by"] = bool(seen.get("labelled_by"))
    try:
        words["hidden_elements"] = int(seen.get("hidden_elements") or 0)
    except (TypeError, ValueError):
        words["hidden_elements"] = 0
    return words


def _whole(name: str) -> bool:
    return bool(DOCUMENTS_LINK_RE.match(name)) and is_safe_control(name)


def _seen_names_both(words: dict) -> bool:
    return bool(_STATEMENTS_WORD_RE.search(words["seen"]) and
                _DOCUMENTS_WORD_RE.search(words["seen"]))


def _reads_as_documents_link(words: Optional[dict]) -> bool:
    """Whether a control's own words (_own_words) are the Statements &
    Documents link's, refusing when unsure.

    No reading may say anything the guard refuses whatever else it says, so
    a label naming the link on a control holding or drawing Close an
    Account is refused. A control with a label takes its label, which has
    to be the link's whole name, as it always did, and one without takes
    its text when that is the whole name. Otherwise its name read the ways
    a screen reader makes it, said or labeled by its own parts, has to be
    the whole name, and what it shows has to name statements and documents,
    so a mark hidden from a screen reader or a word put there for one alone
    does not refuse the link, while a control that shows View Check Copies
    under a name put there for a screen reader alone, in the ways `seen`
    leaves out, is still never taken. A page that hides those words some
    other way, under a part of the control drawn over them say, is not
    read for it."""
    if not words or any(_refused(words[k]) for k in _READINGS):
        return False
    if words["label"]:
        return _whole(words["label"])
    if _whole(words["text"]):
        return True
    return (_whole(words["said"]) or _whole(words["labelled"])) and _seen_names_both(words)


def _how_the_link_read(words: Optional[dict]) -> dict:
    """What the check before the press found in the link's own words, for
    the failure file, in yes or no and counts, never the words."""
    if not words:
        return {"words_read": False}
    facts = {"words_read": True, "label_given": bool(words["label"]),
             "labelled_by": words["labelled_by"], "labelled_by_itself": bool(words["labelled"]),
             "style_given": bool(words["style"])}
    for k in ("label", "text", "said", "labelled"):
        facts["%s_is_whole" % k] = bool(DOCUMENTS_LINK_RE.match(words[k]))
    facts.update({"seen_names_both": _seen_names_both(words),
                  "words_refused": any(_refused(words[k]) for k in _READINGS),
                  "hidden_elements": words["hidden_elements"], "text_length": len(words["text"]),
                  "said_length": len(words["said"]), "seen_length": len(words["seen"]),
                  "taken": _reads_as_documents_link(words)})
    return facts


def open_statements(page, wait_ms: int = _SHOW_MS) -> bool:
    """Show the statements on the Statements & Documents page, whether
    any shows. The section's heading is pressed once, only when it says it
    is closed and only when no statement shows already."""
    with contextlib.ExitStack() as stack:
        pressed = False
        for _ in range(max(1, wait_ms // 500)):
            if _shows_documents(page):
                return True
            if not pressed:
                head = _first_visible(page.get_by_role("button", name=STATEMENTS_SECTION_RE))
                if head is not None and is_safe_control(_label_of(head)) and \
                        (head.get_attribute("aria-expanded") or "").lower() == "false":
                    _press_is_safe(head)
                    stack.enter_context(_StaysOnHost(page, list_post=True))
                    pressing.click(page, head, css=pressing.BUTTONS,
                                   what="the heading of the Statements and Disclosures section",
                                   words=_words(), step="open the statements section")
                    pressed = True
            page.wait_for_timeout(500)
        return _shows_documents(page)


def _documents_control(page):
    """The page's own Statements & Documents control as it shows, a link,
    a button or an entry of a menu, by its role and its whole name, or
    None. A locator by role reaches into an open shadow root too, and finds
    a link drawn as an <a role=link> with no address, the way Wells Fargo
    draws its links."""
    for role in _DOCUMENTS_ROLES:
        el = _first_visible(page.get_by_role(role, name=DOCUMENTS_LINK_RE))
        if el is not None:
            return el
    return None


def _documents_controls_hidden(page) -> int:
    """How many controls named Statements & Documents the page holds and
    does not show, a count for the failure file. One held hidden is one
    behind a menu or a section that is closed."""
    hidden = 0
    for role in _DOCUMENTS_ROLES:
        try:
            loc = page.get_by_role(role, name=DOCUMENTS_LINK_RE, include_hidden=True)
            for i in range(min(loc.count(), 20)):
                if not loc.nth(i).is_visible():
                    hidden += 1
        except Exception:
            pass
    return hidden


def is_menu_button(name: str) -> bool:
    """Whether a button's words are the page menu's, exactly Menu and
    nothing else."""
    return bool(MENU_BUTTON_RE.match(" ".join((name or "").split())))


def _menu_button(page):
    return _first_visible(page.get_by_role("button", name=MENU_BUTTON_RE))


def _open_menu(page):
    """Open the page's menu to show the Statements & Documents link it
    holds, the button pressed or None. Only a button whose whole name is
    Menu, read again before the press, and only while it does not say it is
    open, since pressing an open menu closes it."""
    menu = _menu_button(page)
    if menu is None or not is_menu_button(_label_of(menu)):
        return None
    try:
        if (menu.get_attribute("aria-expanded", timeout=_READ_MS) or "").lower() == "true":
            return None
    except Exception:
        return None
    _press_is_safe(menu)
    pressing.click(page, menu, css=pressing.BUTTONS, what="the page's Menu button",
                   words=_words(), step="open the menu")
    return menu


def _says_open(button) -> bool:
    """Whether a button that opened a menu still says its menu is open, no
    when that cannot be read."""
    try:
        return (button.get_attribute("aria-expanded", timeout=_READ_MS) or "").lower() == "true"
    except Exception:
        return False


def is_accounts_button(name: str) -> bool:
    """Whether a button's words are the top bar's Accounts button's,
    exactly Accounts and nothing else."""
    return bool(ACCOUNTS_BUTTON_RE.match(" ".join((name or "").split())))


def _accounts_buttons(page) -> list:
    """The buttons whose whole name is Accounts that show, none when they
    cannot be read."""
    loc = page.get_by_role("button", name=ACCOUNTS_BUTTON_RE)
    shown = []
    try:
        for i in range(min(loc.count(), 6)):
            if loc.nth(i).is_visible():
                shown.append(loc.nth(i))
    except Exception:
        return []
    return shown


# How many controls the page shows, and how many of them name statements or
# documents, counts only, for the failure file to say what an opened menu
# showed. An open shadow root is read too.
_CONTROLS_SHOWN_JS = r"""() => {
  const roots = [document];
  for (let i = 0; i < roots.length && roots.length < 200; i++)
    for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  let shown = 0, statements = 0, documents = 0;
  for (const root of roots)
    for (const el of root.querySelectorAll('a, button, [role=link], [role=button], [role=menuitem]')) {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      if (r.width < 1 || r.height < 1 || s.visibility === 'hidden' || s.opacity === '0') continue;
      shown += 1;
      const name = el.getAttribute('aria-label') || el.textContent || '';
      if (/\bstatements?\b/i.test(name)) statements += 1;
      if (/\bdocuments?\b/i.test(name)) documents += 1;
    }
  return {shown, statements, documents};
}"""


def _controls_shown(page) -> dict:
    try:
        seen = page.evaluate(_CONTROLS_SHOWN_JS) or {}
        return {k: int(seen.get(k) or 0) for k in ("shown", "statements", "documents")}
    except Exception:
        return {}


def _open_accounts_menu(page, way: dict):
    """Open the top bar's Accounts menu to show the Statements & Documents
    link it holds, the button pressed or None. Only when exactly one button
    whose whole name is Accounts shows, read again before the press, and
    only while it says it is closed, since pressing an open menu closes it.
    `way` is told how many such buttons showed, whether one was pressed,
    None while that is not known, and how many controls showed before the
    press."""
    buttons = _accounts_buttons(page)
    way["accounts_buttons_shown"] = len(buttons)
    way["accounts_menu_pressed"] = False
    if len(buttons) != 1:
        return None
    # Not the first of them by its place, which is found again at every read
    # and at the press, and could be another button by then. This one has
    # to be the only button of that name that shows, each time, or the read
    # or the press fails and nothing is pressed.
    button = page.get_by_role("button", name=ACCOUNTS_BUTTON_RE).filter(visible=True)
    if not is_accounts_button(_label_of(button)):
        return None
    try:
        if (button.get_attribute("aria-expanded", timeout=_READ_MS) or "").lower() != "false":
            return None
    except Exception:
        return None
    before = _controls_shown(page)
    _press_is_safe(button)
    # Not known while the press is under way, since a press can be made
    # and still stop the run.
    way["accounts_menu_pressed"] = None
    pressing.click(page, button, css=pressing.BUTTONS,
                   what="the Accounts button of the page's top bar",
                   words=_words(), step="open the accounts menu")
    way["accounts_menu_pressed"] = True
    if before:
        way["controls_shown_before"] = before["shown"]
    return button


def _what_the_menu_showed(page, button, way: dict) -> None:
    """What the opened Accounts menu showed, into `way` for the failure
    file, whether the button says its menu is open and how many controls
    show now, and of them how many name statements or documents. Nothing
    is pressed or closed."""
    try:
        way["accounts_menu_said_open"] = \
            (button.get_attribute("aria-expanded", timeout=_READ_MS) or "").lower() == "true"
    except Exception:
        way["accounts_menu_said_open"] = None
    after = _controls_shown(page)
    if after:
        way["controls_shown_after"] = after["shown"]
        way["statements_controls_shown"] = after["statements"]
        way["documents_controls_shown"] = after["documents"]


class SessionEnded(pressing.Stop):
    """The tab was sent to sign in again, or to a timeout page, when a page was
    opened again for a document. Nothing is recorded for the document."""

    def __init__(self):
        super().__init__("open the statements page", "the session ended", [
            "Wells Fargo signed the browser out, so nothing more was taken.",
            pressing.AGAIN])


class _SignedOut(Exception):
    """The tab was sent to sign in again while a cover over the link
    passed. goto_documents says so as it always did, with nothing pressed."""


def _documents_link_again(page, way: dict):
    """The Statements & Documents link found again by its role and whole
    name, before a press tried again once a cover has passed, or None. A
    tab sent to sign in again meanwhile raises _SignedOut."""
    if looks_signed_out(page):
        raise _SignedOut()
    link = _documents_control(page)
    way["documents_link_shown"] = link is not None
    if link is not None:
        _press_is_safe(link, page)
    return link


def _still_the_link(link, opener, way: dict) -> bool:
    """Whether the link found again may be pressed. The button that opened
    its menu, when one did, still says the menu is open, and the link's own
    words read again are the link's (_reads_as_documents_link). A button
    that says nothing of its menu is not taken for one that says it is
    open. `way` is told what was read, for the stop."""
    if opener is not None and not _says_open(opener):
        way["menu_still_open"] = False
        return False
    words = _own_words(link)
    way["documents_link_read"] = _how_the_link_read(words)
    return _reads_as_documents_link(words)


def goto_documents(page, way: Optional[dict] = None) -> bool:
    """Open Statements & Documents in this tab, False when Wells Fargo
    shows a signed-out page.

    A statement opened in this tab is left for the list it came from. A
    signed-in page that shows documents is where they are taken from, as
    it always was. Otherwise the page's own Statements & Documents control
    is pressed, a link, a button or an entry of a menu, and on the page the
    statements section is opened. When none shows, the page's Menu button
    is opened to show one, and on a page with no Menu button, the top bar's
    Accounts button, and nothing else is. A tab that is not on the
    signed-in site, or a signed-in page with no such control, stops the run
    with what to do, since the address is never typed.

    `way` is told which menu was opened, whether the link showed and how
    its own words read, the facts a stop here carries, for Diagnose to
    write down.

    A link that something covers before it is pressed, a menu still
    opening say, is waited for a few seconds (pressing.click_when_clear,
    #221). Before each later try it is found again by its role and whole
    name and its own words are read again, and the button that opened its
    menu has to still say the menu is open. Nothing else is pressed
    meanwhile, Escape included, and the button is never pressed again. A
    tab sent to sign in again meanwhile is said to be signed out."""
    way = {} if way is None else way
    dismiss_overlay(page)
    if _signed_in_area(page.url or "") and _shows_a_pdf(page):
        try:
            page.go_back(wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
        except Exception as e:
            log.info("could not go back from a statement: %s", type(e).__name__)
        dismiss_overlay(page)
    if looks_signed_out(page):
        return False
    url = page.url or ""
    if not _signed_in_area(url):
        raise _cannot_open("the tab is not on the signed in site")
    if _on_edocs(url):
        open_statements(page)
        return True
    if _shows_dated_documents(page):
        return True
    link = _documents_control(page)
    menu = None
    accounts = None
    if link is None:
        with _StaysOnHost(page):
            menu = _open_menu(page)
            # A Menu button that shows and was not pressed, one that says it
            # is open say, is a page this app does not know, so the Accounts
            # menu is tried only on a page with no Menu button at all.
            if menu is None and _menu_button(page) is None:
                accounts = _open_accounts_menu(page, way)
            # No control of the link's whole name showed before the press, so
            # one that shows now came with the menu that was opened.
            for _ in range(_MENU_SHOW_MS // 250 if menu is not None or accounts is not None else 0):
                page.wait_for_timeout(250)
                link = _documents_control(page)
                if link is not None:
                    break
    menu_pressed = menu is not None
    way["menu_pressed"] = menu_pressed
    way["documents_link_shown"] = link is not None
    # The link's own words are read again, and one reading of them must be
    # its whole name as well as words the guard lets through, with no
    # reading saying what the guard refuses (_reads_as_documents_link).
    words = _own_words(link) if link is not None else None
    if link is not None:
        way["documents_link_read"] = _how_the_link_read(words)
    if link is None or not _reads_as_documents_link(words):
        # The menu that was opened is left open and nothing more is
        # pressed, so the failure file counts what it shows.
        if accounts is not None:
            _what_the_menu_showed(page, accounts, way)
        raise _cannot_open(
            "the menu has no statements and documents link" if menu_pressed
            else "the accounts menu has no statements and documents link" if accounts is not None
            else "the page has no statements and documents link",
            {"menu_pressed": menu_pressed,
             "menu_button_shown": _menu_button(page) is not None,
             "hidden_documents_links": _documents_controls_hidden(page), **way})
    tabs_before = len(page.context.pages)
    address_before = page.url or ""
    # The button that opened the menu holding the link, None for a link
    # that showed already, which no menu has to say is open.
    opener = accounts if accounts is not None else menu
    try:
        _press_is_safe(link, page)
        with _StaysOnHost(page, document=True):
            # What the wait for a cover found is kept when the link is pressed
            # too, for Diagnose and a stop after the press.
            way.update(pressing.click_when_clear(
                page, link, lambda: _documents_link_again(page, way),
                check=lambda found: _still_the_link(found, opener, way), opener=opener,
                css="%s, %s, [role=menuitem]" % (pressing.LINKS, pressing.BUTTONS),
                what="the Statements & Documents link", words=_words(),
                step="open the statements page"))
            for _ in range(_OPEN_MS // 500):
                if _on_edocs(page.url or "") or looks_signed_out(page):
                    break
                page.wait_for_timeout(500)
    except _SignedOut:
        return False
    except pressing.Stop as stop:
        # The stop says how the link was reached and read as well as why
        # the press did not go through.
        stop.facts = {**way, **stop.facts}
        raise
    dismiss_overlay(page)
    if looks_signed_out(page):
        return False
    if not _on_edocs(page.url or ""):
        # Whether the press took this tab somewhere else or opened another
        # tab, never where, since the address carries the session.
        raise _cannot_open("the link did not open the statements page", {
            **way, "address_changed": (page.url or "") != address_before,
            "tabs_opened": max(0, len(page.context.pages) - tabs_before)})
    open_statements(page)
    return True


def _picker_words(page, box) -> str:
    """What an account picker says of itself, its own text and the label
    it names, for telling it from another picker before it is opened."""
    try:
        return " ".join(str(box.evaluate(
            """(el) => [el.innerText, el.getAttribute('aria-label'),
                ...(el.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean)
                   .map(id => (document.getElementById(id) || {}).innerText)]
               .filter(Boolean).join(' ')""", timeout=_READ_MS) or "").split())
    except Exception:
        return ""


def _options(page, box):
    """The entries of an open picker, its own first, else the list it
    controls."""
    own = box.locator("[role=option]")
    try:
        if own.count():
            return own
    except Exception:
        pass
    ids = (box.get_attribute("aria-controls") or "").split()
    if ids:
        return page.locator("[id='%s'] [role=option]" % ids[0].replace("'", ""))
    return page.get_by_role("listbox").get_by_role("option")


def _open_picker(page, box):
    """Open the account picker, or None when its entries did not show."""
    with _StaysOnHost(page):
        if (box.get_attribute("aria-expanded") or "").lower() != "true":
            _press_is_safe(box)
            pressing.click(page, box, css="[role=combobox]", what="the account picker",
                           words=_words(), step="open the account picker")
        for _ in range(10):
            opts = _options(page, box)
            if _first_visible(opts) is not None:
                return opts
            page.wait_for_timeout(300)
        return None


# What a closed picker says of the account it shows. The box's own text,
# read node by node in the live page, leaving out a list of entries it
# keeps inside itself (a listbox, its options, a select) and any part
# hidden by display, visibility or the hidden attribute, since a hidden
# list would name every account. Each piece is read apart, so a nickname
# and its masked digits drawn in two blocks are still both read.
_SHOWN_WORDS_JS = """(el) => {
  const left_out = (e) => {
    for (let n = e; n && n !== el.parentElement; n = n.parentElement) {
      if (n.matches('[role=listbox], [role=option], select, option, datalist, [hidden]')) return true;
      const cs = getComputedStyle(n);
      if (cs.display === 'none' || cs.visibility === 'hidden') return true;
    }
    return false;
  };
  const parts = [];
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let t = walk.nextNode(); t; t = walk.nextNode()) {
    if (t.parentElement && !left_out(t.parentElement)) parts.push(t.nodeValue);
  }
  const named = (el.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean)
    .map(id => (document.getElementById(id) || {}).textContent);
  return [parts.join(' '), el.getAttribute('aria-label'), ...named].filter(Boolean).join(' ');
}"""


def _plain(words: str) -> str:
    """Words compared with no spacing at all and in one case, so a label
    drawn in pieces, spaced or in capitals still reads as itself. Two
    labels that only spacing would tell apart end in the same last four,
    which discovery refuses before anything is chosen."""
    return "".join((words or "").split()).casefold()


def _picker_reading(page, box, labels):
    """What the closed picker shows, in fixed words, with the one of
    `labels` it shows or None. "open" for a picker left open, "no account"
    and "several accounts" for words naming none or more than one, read
    whatever their case and spacing (#221). Two labels one inside the other
    end in the same last four, which discovery refuses before anything is
    chosen."""
    try:
        if (box.get_attribute("aria-expanded") or "").lower() == "true":
            return "open", None
        said = _plain(box.evaluate(_SHOWN_WORDS_JS, timeout=_READ_MS) or "")
    except Exception:
        return "unread", None
    found = [label for label in labels if label and _plain(label) in said]
    if len(found) == 1:
        return "one account", found[0]
    return ("several accounts" if found else "no account"), None


def _shown_account(page, box, labels) -> Optional[str]:
    """Which of `labels` the closed picker shows as chosen, or None when it
    is open, could not be read or shows no one of them."""
    return _picker_reading(page, box, labels)[1]


def _let_go_of_focus(page) -> None:
    """Take the keyboard's focus off the picker, so a key the run sends
    later, End to reach the foot of the page, never moves the account a
    picker chooses, as End does in a select."""
    try:
        page.evaluate("() => { const el = document.activeElement;"
                      " if (el && el !== document.body && el.blur) el.blur(); }")
    except Exception:
        pass


def _close_picker(page, box) -> None:
    try:
        if (box.get_attribute("aria-expanded") or "").lower() == "true":
            with _StaysOnHost(page):
                box.press("Escape", timeout=2000)
    except Exception:
        pass
    _let_go_of_focus(page)


def _unproven(page, box, labels, label: str) -> str:
    """"" when the closed picker shows `label` as chosen, or when the page
    has no picker, else what it showed in fixed words, another account,
    no account, several accounts, open or unread. A picker that is open,
    or that shows no account's words, proves nothing, and the list it
    shows could be another account's (#221)."""
    if box is None:
        return ""
    state, shown = _picker_reading(page, box, labels)
    if shown == label:
        return ""
    return "another account" if shown else state


def _still_shows(page, box, labels, label: str) -> bool:
    """Whether the closed picker still shows `label` as chosen, True for a
    page with no picker."""
    return not _unproven(page, box, labels, label)


class PickerMoved(pressing.Stop):
    """The picker showed another account, or none, where the run had to
    know which account's list it was reading or taking a document from."""


def _picker_moved(showed: str, step: str = "read the accounts") -> PickerMoved:
    """The stop for a picker that did not show the account, with what it
    showed, from the reading that failed, in fixed words and never which
    account (#221)."""
    return PickerMoved(step, "the picker moved to another account", [
        "The Wells Fargo picker did not show the account whose statements were being "
        "read, so nothing of them was filed under the wrong account.",
        pressing.AGAIN], {"picker_showed": showed})


# The forms a last four may be written in for only_accounts, the masked
# digits alone or after three dots, an ellipsis, up to four stars or an x.
_ONLY_ACCOUNT_RE = re.compile(r"(?:(?:\.{3}|\u2026|\*{1,4}|[xX]) ?)?([0-9]{4})")


def only_account(value) -> str:
    """The four digits of one entry of only_accounts, or "" when it is not
    a last four in one of the forms it may be written in."""
    if not isinstance(value, str):
        return ""
    m = _ONLY_ACCOUNT_RE.fullmatch(value.strip(" "))
    return m.group(1) if m else ""


def account_picker(page):
    """The statements section's account picker and the labels of its
    entries, in their order, or (None, []) for a page with none. A picker
    is one that says it is an account's and whose every entry is one, so a
    picker of periods is never taken for it."""
    boxes = page.get_by_role("combobox")
    try:
        count = boxes.count()
    except Exception:
        return None, []
    for i in range(min(count, 6)):
        box = boxes.nth(i)
        try:
            if not box.is_visible():
                continue
        except Exception:
            continue
        said = _picker_words(page, box)
        if FORBIDDEN_CONTROL_RE.search(said) and not _ACCOUNT_SHAPE_RE.search(said):
            continue
        if not (_ACCOUNT_SHAPE_RE.search(said) or re.search(r"\baccounts?\b", said, re.I)):
            continue
        opts = _open_picker(page, box)
        if opts is None:
            continue
        try:
            names = [_label_of(opts.nth(j)) for j in range(min(opts.count(), 30))]
        except Exception:
            names = []
        _close_picker(page, box)
        labels = [account_label(n) for n in names]
        if labels and all(labels):
            return box, labels
        log.info("a picker whose entries are not all accounts was left alone")
    return None, []


def choose_account(page, label: str) -> bool:
    """Show the statements of the account `label`, True once they came.
    False when the page has no account picker or no entry of that label,
    and nothing was pressed then. An entry pressed whose statements did not
    come stops the run, since a list read then could be another account's."""
    box, labels = account_picker(page)
    if box is None or label not in labels:
        return False
    if _shown_account(page, box, labels) == label:
        return True
    opts = _open_picker(page, box)
    entry = None
    if opts is not None:
        for j in range(min(opts.count(), 30)):
            if account_label(_label_of(opts.nth(j))) == label:
                entry = opts.nth(j)
                break
    if entry is None or not is_account_option(_label_of(entry)):
        _close_picker(page, box)
        return False
    _press_is_safe(entry)
    # The list's answers, by their request, and which requests have been
    # read to their end. A response is heard once its headers come, before
    # the list it carries, so the list is waited for until its request ends.
    answers: dict = {}
    ended: list = []

    def _is_list(req) -> bool:
        return _is_list_post(req.url, req.method, page.url)

    def on_response(res):
        try:
            if _is_list(res.request):
                answers[id(res.request)] = res
        except Exception:
            pass

    def on_finished(req):
        try:
            if _is_list(req):
                ended.append(id(req))
        except Exception:
            pass

    def came() -> bool:
        return bool(ended) and set(ended) == answers.keys()

    page.on("response", on_response)
    page.on("requestfinished", on_finished)
    try:
        with _StaysOnHost(page, list_post=True):
            pressing.click(page, entry, css="[role=option]", what="an account in the picker",
                           words=_words(), step="choose the account")
            for _ in range(_SHOW_MS // 500):
                if came():
                    break
                page.wait_for_timeout(500)
            page.wait_for_timeout(_SETTLE_MS)
    finally:
        for event, handler in (("response", on_response), ("requestfinished", on_finished)):
            try:
                page.remove_listener(event, handler)
            except Exception:
                pass
    _let_go_of_focus(page)
    shown = _shown_account(page, box, labels)
    if not came() or not all(200 <= a.status < 300 and _list_loaded(a) for a in answers.values()) or \
            (shown is not None and shown != label):
        page._wellsfargo_period_unread = True
        raise pressing.no_answer("choose the account", "the account list had no answer",
                                 "Wells Fargo did not show the statements of the account "
                                 "chosen in the picker.")
    if shown == label:
        page._wellsfargo_period_unread = False
    return True


_PERIOD_PICKER = '[id="dropdown-time.period"]'
_PICKER_NAME_RE = re.compile(r"For\s+time\s+period", re.I)
_PERIOD_NAME_RE = re.compile(r"(Recent statements|(?:19|20)[0-9]{2})(?:\s*Selected)?", re.I)
_PERIOD_PICKER_RE = re.compile(
    r"For\s+time\s+period\s+(Recent statements|(?:19|20)[0-9]{2})", re.I)
_SPINNER = '[class*="WorkingOverlay__spinner"]:visible'
_RECENT = "Recent statements"
# How many reads, a quarter of a second apart, a menu of periods that does
# not state its own size must stay as it is: three seconds, once for each
# account. A menu that draws more options later than that is not seen, and
# every later opening waits for two reads only.
_QUIET_READS = 12


class PeriodNotRead(pressing.Stop):
    """Something about the time-period picker or a period could not be read,
    understood or timed. The period is counted as not read and the run goes
    on with what the page opened with, as it always did. It is a Stop only
    so that a caller that does not know of it still stops."""

    def __init__(self, reason: str):
        super().__init__("read the statement periods", reason,
                         ["A Wells Fargo statement period could not be read."], list_unread=True)


class PeriodUnsafe(pressing.Stop):
    """A press left the expected statements or document route, or the tab
    shows a sign-in page. This stops the run."""


class PeriodLoadFailed(PeriodNotRead):
    """The list answer or the statements section showed a load error."""

    def __init__(self, says):
        super().__init__("the statements section showed a load error")
        self.says = says


def _not_read(reason: str) -> PeriodNotRead:
    return PeriodNotRead(reason)


def _unsafe(reason: str) -> PeriodUnsafe:
    return PeriodUnsafe("read the statement periods", reason, [
        "A Wells Fargo statement control did something unexpected, so the run stopped. "
        "What was read is kept.",
        "Look at Statements & Documents in the browser, then check what's there again "
        "before continuing."], list_unread=True)


def _period_name(text: str) -> str:
    name = " ".join(text.split())
    match = _PERIOD_NAME_RE.fullmatch(name) if _passes_control_guards(name) else None
    if not match:
        raise _not_read("the time period option is not a statement period")
    return _RECENT if match[1].lower() == "recent statements" else match[1]


# Every name a control of the picker answers to: its own aria-label, the
# text of what aria-labelledby points at, its visible text and its title,
# and last the names of every control inside it.
_LABELS_JS = """(el) => {
  const named = (e) => (e.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean)
    .map(id => { const n = e.ownerDocument.getElementById(id); return n ? (n.textContent || '') : ''; })
    .join(' ');
  const inside = [...el.querySelectorAll(
    'button, a, input, select, textarea, [role=button], [role=link], [role=checkbox], '
    + '[role=menuitem], [role=switch], [tabindex]')]
    .filter(e => { const lb = e.closest('[role=listbox]'); return !(lb && el.contains(lb)); })
    .filter(e => !(['svg', 'span', 'i', 'img', 'path'].includes(e.tagName.toLowerCase())
                   && !e.getAttribute('role') && (e.getAttribute('tabindex') || '-1') === '-1'))
    .map(e => e.getAttribute('aria-label') || named(e) || e.innerText || e.title || '');
  return [[el.getAttribute('aria-label') || '', named(el), el.innerText || '',
           el.getAttribute('title') || ''], inside];
}"""


def _labels(el, nested: bool = False) -> list:
    own, inside = el.evaluate(_LABELS_JS, timeout=_READ_MS)
    return [" ".join(str(part or "").split()) for part in (own + inside if nested else own)]


def _period_in(label: str):
    found = re.findall(r"Recent statements|(?:19|20)[0-9]{2}", label, re.I)
    return found[0].lower() if len(found) == 1 else None


def _period_shown(box) -> str:
    labels = _labels(box)
    if len({p for p in map(_period_in, labels[:3]) if p}) > 1:
        raise _not_read("the statement time period picker names two periods")
    name = labels[0] or labels[1] or labels[2]
    match = _PERIOD_PICKER_RE.fullmatch(name)
    if box.get_attribute("role", timeout=_READ_MS) != "combobox" or \
            box.get_attribute("aria-expanded", timeout=_READ_MS) != "false" or \
            any(_refused(label) for label in labels) or \
            not _passes_control_guards(name) or not match:
        raise _not_read("the statement time period picker could not be verified")
    return _period_name(match[1])


def _period_option(entry) -> str:
    """The period an option names. Its aria-label, the words aria-labelledby
    points at and its visible text must each pass both guards and name the
    same period, and so must every control inside it."""
    labels = _labels(entry, nested=True)
    if any(_refused(label) for label in labels):
        raise _not_read("the statement time period option names a forbidden action")
    if not all(labels[4:]):
        raise _not_read("a control inside the statement time period option has no name")
    named = {_period_name(label) for label in labels[:3] + labels[4:] if label}
    if len(named) != 1:
        raise _not_read("the statement time period option does not name one period")
    return named.pop()


# What one press of a period control may do. A button of a form that is not
# typed a plain button, or an input that submits, sends the form, and so
# does one inside the control, where a click in the middle lands. A link
# goes to its address.
_PRESS_JS = """(el) => {
  const parts = [el.closest('button, input'),
                 ...el.querySelectorAll('button, input')].filter(Boolean);
  let submits = !!el.closest('[formaction]') || !!el.querySelector('[formaction]');
  for (const part of parts) {
    const type = (part.getAttribute('type') || '').toLowerCase();
    if (part.tagName.toLowerCase() === 'input') {
      submits = submits || ['submit', 'image', 'reset'].includes(type);
    } else {
      submits = submits || (type !== 'button' && !!part.form);
    }
  }
  const links = [el.closest('a[href], area[href]'),
                 ...el.querySelectorAll('a[href], area[href]')].filter(Boolean)
    .map(a => a.getAttribute('href'));
  return {submits: submits, links: links};
}"""


def _press_is_safe(el, page=None) -> None:
    """A picker or menu can have a bare "#" link. Pagination and document
    controls can link to Wells Fargo."""
    from playwright.sync_api import Locator

    wait = {"timeout": _READ_MS} if isinstance(el, Locator) else {}
    try:
        seen = el.evaluate(_PRESS_JS, **wait)
        submits, links = seen["submits"], seen["links"]
        if not isinstance(submits, bool) or not isinstance(links, list):
            raise ValueError
    except Exception:
        raise _not_read("a statement control could not be checked") from None
    if submits:
        raise _not_read("a statement control would send a form")
    for link in links:
        link = link.strip()
        if link == "#":
            continue
        if page is not None and (link.startswith("#") or link.lower().startswith("javascript:") or
                                 is_safe_url(_join_url(page.url, link))):
            continue
        raise _not_read("a statement control links to a page it cannot open safely")


# The page's ordinary assets can still load while a control is pressed.
# Service workers and sockets that were open already are outside this guard.
_PASSIVE_LOADS = frozenset(("Image", "Stylesheet", "Font", "Media", "Script"))
_LIST_PATH_RE = re.compile(r"/edocs/documents/statement/list"
                           r"(?:/account/[^/]+/period/(?:default|(?:19|20)[0-9]{2}))?")


def _is_list_post(url: str, method: str, page_url: str) -> bool:
    if method != "POST" or not is_safe_url(url):
        return False
    parts, origin = urlsplit(url), urlsplit(page_url)
    return (parts.scheme == origin.scheme and parts.hostname == origin.hostname
            and (parts.port or 443) == (origin.port or 443)
            and bool(_LIST_PATH_RE.fullmatch(parts.path)))


def _list_loaded(answer) -> bool:
    """A completed list request can report an error even with status 200.
    Never keep the response or include its message in a stop."""
    try:
        body = intake.json_of(answer)
    except Exception:
        return False
    return not (isinstance(body, dict) and
                (body.get("error") or body.get("errors") or body.get("success") is False))


# A list control has no reason to open a window. Stop it at the call,
# before even the new tab's own request handlers see its first address.
# The browser watch still covers links and redirects.
_NO_POPUPS_JS = """() => {
  const original = window.open;
  let tried = false;
  const block = () => { tried = true; return null; };
  window.open = block;
  if (window.open !== block) throw new Error();
  return () => {
    if (window.open === block) window.open = original;
    return tried;
  };
}"""


class _StaysOnHost:
    """Pause requests from the statements tab, including each redirect.
    A list press must stay on the page. A documents link can open the
    statements page or a PDF, by GET on Wells Fargo's hosts alone.

    A browser session watches every tab and frame this page opened, even
    through a preview and before a new tab's page event. Only opening the
    section or choosing an account or period can POST to a list endpoint
    on its own origin.
    New tabs a list press opens are closed before the watch is lifted.
    See Santander Bank's _Watched for the browser's target ids.
    """

    def __init__(self, page, document: bool = False, list_post: bool = False):
        self.page = page
        self.document = document
        self.list_post = list_post
        self.refused = []
        self._pending = 0
        self._pages = set()
        self._tabs = set()
        self._parents = {}
        self._cdp = self._browser = None

    def _paused(self, event: dict) -> None:
        self._pending += 1
        self._check_request(self._cdp, event, from_press=True)

    def _check_request(self, session, event, from_press: bool) -> None:
        request, kind = event["request"], event.get("resourceType") or ""
        url, method = request["url"], request.get("method")
        try:
            if kind == "Document":
                ok = ((self.document or not from_press) and method == "GET"
                      and is_safe_url(url.removeprefix("blob:")))
            elif method != "GET":
                ok = (from_press and self.list_post and kind in ("XHR", "Fetch")
                      and _is_list_post(url, method, self.page.url))
            else:
                ok = kind in _PASSIVE_LOADS or is_safe_url(url) or url.startswith(("data:", "blob:"))
        except Exception:
            ok = False
        if not ok:
            self.refused.append(kind)
        if self._answer(session, event, ok):
            self._pending -= 1

    def _answer(self, session, event, ok: bool) -> bool:
        """Whether the request is no longer paused."""
        asked = {"requestId": event["requestId"]}
        try:
            if ok:
                session.send("Fetch.continueRequest", asked)
            else:
                session.send("Fetch.failRequest", dict(asked, errorReason="Aborted"))
        except Exception as error:
            # Chromium has no such pause once a request is cancelled.
            return "Invalid InterceptionId" in str(error)
        return True

    def _read_tabs(self) -> None:
        for tab in self._browser.send("Target.getTargets")["targetInfos"]:
            self._remember(tab)

    def _remember(self, tab) -> None:
        target = tab["targetId"]
        if tab.get("type") == "page":
            self._tabs.add(target)
            self._parents[target] = self._parents.get(target) or tab.get("openerId")
        elif tab.get("type") == "iframe" and tab.get("parentId"):
            self._parents[target] = tab["parentId"]

    def _new_tab(self, event) -> None:
        self._remember(event["targetInfo"])

    def _ours(self, target) -> bool:
        # The browser can list a tab before the tab that opened it.
        while target and target != self._owner:
            target = self._parents.get(target)
        return target == self._owner

    def _watch_page(self, page) -> None:
        self._pages.add(page)
        page.on("popup", self._watch_page)

    def _read_tree(self, session, tab) -> None:
        pending = [session.send("Page.getFrameTree")["frameTree"]]
        while pending:
            node = pending.pop()
            frame = node["frame"]["id"]
            if frame != tab:
                self._parents[frame] = tab
            pending.extend(node.get("childFrames", []))

    def _read_frames(self, wanted) -> None:
        # A frame drawn in its parent's process has no target of its own.
        # Each process in the tab gives us its own part of the frame tree.
        context = self.page.context
        for page in context.pages:
            if page not in self._pages:
                continue
            for part in [page, *page.frames]:
                if part is page.main_frame:
                    continue
                try:
                    session = self._cdp if part is self.page else context.new_cdp_session(part)
                except _playwright_error():
                    if part is page:
                        raise
                    continue  # A frame in the parent's process has no separate session.
                try:
                    if part is page:
                        tab = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
                        if not self._ours(tab):
                            break
                    self._read_tree(session, tab)
                    if wanted in self._parents:
                        return
                finally:
                    if part is not self.page:
                        session.detach()

    def _browser_request(self, event) -> None:
        self._pending += 1
        # Chromium uses the tab's target id for its main frame. The first
        # request can be suspended before the page event arrives.
        frame = event.get("frameId")
        if frame not in self._parents:
            try:
                self._read_tabs()
                if frame not in self._parents:
                    self._read_frames(frame)
            except Exception:
                self.refused.append("Document")
                if self._answer(self._browser, event, False):
                    self._pending -= 1
                return
        if not self._ours(frame):
            self._pending -= 1  # Only our own tabs' requests can stop the run.
            self._answer(self._browser, event, True)
            return
        # A preview cannot borrow the statements page's list POST.
        navigation = event.get("resourceType") == "Document"
        from_press = frame == self._owner or (navigation and frame in self._tabs - self._before)
        self._check_request(self._browser, event, from_press)

    def __enter__(self):
        try:
            context = self.page.context
            self._cdp = context.new_cdp_session(self.page)
            self._owner = self._cdp.send("Target.getTargetInfo")["targetInfo"]["targetId"]
            self._browser = context.browser.new_browser_cdp_session()
            self._browser.on("Target.targetCreated", self._new_tab)
            self._browser.send("Target.setDiscoverTargets", {"discover": True})
            self._read_tabs()
            self._before = self._tabs.copy()
            # The page event already names the opener. Asking an unrelated
            # tab for its target id could stall a paused request.
            self._watch_page(self.page)
            for page in context.pages:
                if page not in self._pages and page.opener() in self._pages:
                    self._watch_page(page)
            self._browser.on("Fetch.requestPaused", self._browser_request)
            self._browser.send("Fetch.enable", {"patterns": [
                {"urlPattern": "http*", "resourceType": kind, "requestStage": "Request"}
                for kind in ("Document", "XHR", "Fetch", "Ping")]})
            self._cdp.on("Fetch.requestPaused", self._paused)
            self._cdp.send("Fetch.enable", {"patterns": [
                {"urlPattern": "*", "requestStage": "Request"}]})
            if not self.document:
                self._restore_open = self.page.evaluate_handle(_NO_POPUPS_JS)
        except Exception:
            self._leave()
            raise _not_read("the page could not be kept on Wells Fargo") from None
        return self

    def _leave(self) -> None:
        for page in self._pages:
            page.remove_listener("popup", self._watch_page)
        for session in (self._cdp, self._browser):
            if session is not None:
                try:
                    session.detach()
                except Exception:
                    pass

    def __exit__(self, kind, error, trace):
        try:
            try:
                if not self.document:
                    if self._restore_open.evaluate("restore => restore()") is True:
                        self.refused.append("Document")
                    self._restore_open.dispose()
            except Exception:
                self.refused.append("Document")
            try:
                self._read_tabs()
            except Exception:
                self.refused.append("Document")
            # A request can arrive while the tabs are read, and its answer
            # may still be on the way.
            try:
                for _ in range(20):
                    if not self._pending:
                        break
                    self.page.wait_for_timeout(100)
            except Exception:
                pass
            opened = {tab for tab in self._tabs - self._before if self._ours(tab)}
            if not self.document or "Document" in self.refused:
                for target in opened:
                    close_target(self._browser, target)
            if self._pending:
                raise _unsafe("a statement request was still paused") from None
        finally:
            self._leave()
        if opened and not self.document:
            raise _unsafe("a statement time period press opened another page") from None
        if "Document" in self.refused:
            raise _unsafe("a statement control tried to leave the page") from None
        if self.refused:
            # A control can disappear even when its request never went
            # through. Keep proven rows, but never call that list whole.
            docs = getattr(self.page, "_wellsfargo_listing", None)
            if not isinstance(docs, _Found):
                raise _unsafe("a statement control made a refused request") from None
            _tick(docs, "not_read")
        return False


def _find_picker(page):
    """The statement filter as the page shows it now, found by its id or by
    its role and its name, "For time period". None only when nothing of
    either is on the page, which is the page main read. Something there that
    cannot be used is not read, never taken for no picker."""
    from playwright.sync_api import Error as PlaywrightError

    try:
        combo = page.locator('[role="combobox"]')
        box = (page.locator(_PERIOD_PICKER)
               .or_(page.get_by_role("combobox", name=_PICKER_NAME_RE, include_hidden=True))
               .or_(combo.filter(has_text=_PICKER_NAME_RE)))
        count = box.count()
        if count == 0:
            section = _section(page)
            if section is not None and section.locator('[role="combobox"]').filter(
                    has_text=re.compile(r"Recent statements|\b(?:19|20)\d\d\b")).count():
                raise _not_read("a list of statement periods has another name than the picker's")
            return None
        if count > 1 or not box.is_visible():
            raise _not_read("the statement time period picker could not be read")
        _period_shown(box)
        return box
    except PlaywrightError as exc:
        raise _not_read("the statement time period picker could not be read") from exc


def _picker_showing(page, wanted: str):
    """The picker once no spinner shows and it names `wanted`, waiting for
    Wells Fargo to draw it again after a period, or PeriodNotRead."""
    for _ in range(max(1, _SHOW_MS // _POLL_MS)):
        try:
            if not page.locator(_SPINNER).count():
                box = _find_picker(page)
                if box is not None and _period_shown(box) == wanted:
                    return box
        except PeriodNotRead:
            pass
        page.wait_for_timeout(_POLL_MS)
    raise _not_read("the statement time period picker did not show the chosen period")


def _same_element(a, b) -> bool:
    return bool(a.evaluate("(x, y) => x === y", b.element_handle(timeout=_READ_MS),
                           timeout=_READ_MS))


def _period_listbox(page, box):
    """The one listbox the statement picker owns, nested in it or named by its
    aria-controls or aria-owns, or None while it is not drawn. Never a
    listbox of the page that the picker does not own."""
    found = []
    ids = " ".join((box.get_attribute(name, timeout=_READ_MS) or "")
                   for name in ("aria-controls", "aria-owns")).split()
    places = [box.locator("[role=listbox]")]
    for ident in dict.fromkeys(ids):
        quoted = ident.replace("\\", "").replace('"', "")
        places.append(page.locator('[id="%s"][role=listbox], [id="%s"] [role=listbox]'
                                   % (quoted, quoted)))
    for place in places:
        for i in range(place.count()):
            one = place.nth(i)
            if not any(_same_element(one, seen) for seen in found):
                found.append(one)
    if len(found) > 1:
        raise _not_read("more than one list belongs to the statement time period picker")
    return found[0] if found else None


class _Names(list):
    """The periods a menu offers that can be pressed. `hidden` is how many
    more options it holds that have no box to press."""
    hidden = 0


def _period_options(page, box, quiet: int = 2):
    """Open only the verified filter and read every option of the list it
    owns. The options are taken once the list has stayed as it was for
    `quiet` reads a quarter of a second apart, or two when they state their
    own size and it is the number there are. The press is watched until the
    options are read."""
    shown = _period_shown(box)
    _press_is_safe(box)
    for name in _labels(box, nested=True)[4:]:
        if not name or _refused(name) or not _passes_control_guards(name):
            raise _not_read("a control inside the statement time period picker is not safe to press")
    with _StaysOnHost(page):
        pressing.click(page, box, css='[role="combobox"]', what="the statement time period picker",
                       words=_words(), step="read the statement periods")
        listbox, last, same, stated = None, None, 0, False
        for _ in range(max(1, _SHOW_MS // _POLL_MS)):
            listbox = listbox or _period_listbox(page, box)
            names = None
            if listbox is not None and listbox.is_visible() and not page.locator(_SPINNER).count():
                everything = listbox.locator("[role=option]").count()
                options = listbox.locator("[role=option]:visible")
                names = _Names(_period_option(options.nth(i)) for i in range(options.count()))
                names.hidden = everything - len(names)      # never pressed, counted unread
                sizes = {options.nth(i).get_attribute("aria-setsize", timeout=_READ_MS)
                         for i in range(len(names))} - {None}
                if len(set(names)) != len(names) or (
                        sizes and sizes != {str(len(names) + names.hidden)}):
                    names = None
                stated = bool(sizes)
            same = same + 1 if names and names == last else 0
            last = names
            if same >= (2 if stated else quiet):
                break
            page.wait_for_timeout(_POLL_MS)
        else:
            raise _not_read("the statement time period options did not settle")
    if _RECENT not in names or shown not in names:
        raise _not_read("the statement time period options are not the picker's own")
    return options, names


def _rows_text(page):
    """The document rows of the statements section, each one's words and
    the path of its address, or None when the section cannot be told. What
    follows the path is left out, since a page may sign it anew."""
    section = _section(page)
    if section is None:
        return None
    controls = _controls_named(section, BILL_CONTROL_RE)
    return tuple((" ".join((controls.nth(i).inner_text(timeout=_READ_MS) or "").split()),
                  (controls.nth(i).get_attribute("href", timeout=_READ_MS) or "").split("?")[0])
                 for i in range(controls.count()))


def _rows_changed(page, before) -> bool:
    """Whether the document rows of the statements section are others than
    they were. Where the section could not be told both times this proves
    nothing, and only the period's own answer does."""
    now = _rows_text(page)
    return now is not None and before is not None and now != before


def _close_quietly(page) -> None:
    """A period press that did not go through leaves the picker's list open
    only until this, so what is read next sees the page as it was."""
    try:
        if page.locator('[role="combobox"][aria-expanded="true"]').count():
            with _StaysOnHost(page):
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)
    except (Exception, PeriodNotRead):
        pass


def _choose_period(page, wanted: str, account_box=None, labels=(), account: str = "",
                   then=None) -> list:
    """Choose a period, and say which periods the picker offered, [] when it
    already showed it. The view counts as loaded only once the period's own
    list answer has finished with a 200 or the rows have changed. An error
    answer or a section that shows a load error leaves the period unread.
    `then` reads the view with the answers still watched."""
    wanted = _period_name(wanted)
    showed = _unproven(page, account_box, labels, account)
    if showed:
        raise _picker_moved(showed)
    box = _find_picker(page)
    if box is None:
        raise _not_read("the statement time period picker disappeared")
    if _period_shown(box) == wanted:
        if _period_unread(page):
            raise _not_read("the statement period list did not load")
        return []
    options, names = _period_options(page, box)
    showed = _unproven(page, account_box, labels, account)
    if showed:
        raise _picker_moved(showed)
    if wanted not in names:
        _close_picker(page, box)
        raise _not_read("the requested statement period is not offered")
    entry = options.nth(names.index(wanted))
    if _period_option(entry) != wanted:
        raise _not_read("the statement time period option changed")
    _press_is_safe(entry)
    before = _rows_text(page)
    seen = {"ok": 0, "bad": 0, "failed": 0}
    pending = []

    def own(url: str) -> bool:
        # Only the list for this period proves it. Recent is the default.
        path = urlsplit(url).path
        return (is_safe_url(url) and bool(_LIST_PATH_RE.fullmatch(path))
                and path.endswith("/period/" + ("default" if wanted == _RECENT else wanted)))

    def begun(request) -> None:
        if own(request.url):
            pending.append(request)

    def finished(request) -> None:
        if request in pending:
            answer = request.response()
            if answer is None or answer.status != 200:
                seen["bad"] += 1
            else:
                seen["ok" if _list_loaded(answer) else "failed"] += 1
            pending.remove(request)

    def lost(request) -> None:
        if request in pending:
            seen["bad"] += 1
            pending.remove(request)

    def loaded() -> bool:
        return not pending and (seen["ok"] > 0 or _rows_changed(page, before))

    page.on("request", begun)
    page.on("requestfinished", finished)
    page.on("requestfailed", lost)
    try:
        with _StaysOnHost(page, list_post=True) as watch:
            # A caption can change without the old rows going away.
            was_unread = _period_unread(page)
            page._wellsfargo_period_unread = True
            try:
                pressing.click(page, entry, css="[role=option]", what="a statement time period",
                               words=_words(), step="choose the statement period")
            except pressing.Stop as exc:
                if not _is_hard(exc):
                    page._wellsfargo_period_unread = was_unread
                raise
            _picker_showing(page, wanted)
            page.wait_for_timeout(_SETTLE_MS)
            _picker_showing(page, wanted)
            _let_go_of_focus(page)
            showed = _unproven(page, account_box, labels, account)
            if showed:
                raise _picker_moved(showed)
            for _ in range(max(1, _SHOW_MS // 250)):
                if seen["bad"] or seen["failed"] or loaded():
                    break
                page.wait_for_timeout(250)
            _check_period_load(page, seen["failed"])
            if seen["bad"] or not loaded():
                raise _not_read("the statement period list did not load")
            watch.list_post = False
            if then is not None:
                then()
                if seen["failed"]:
                    _check_period_load(page, True)
                if seen["bad"] or pending:
                    raise _not_read("the statement period list had an error answer")
        page._wellsfargo_period_unread = False
    finally:
        page.remove_listener("request", begun)
        page.remove_listener("requestfinished", finished)
        page.remove_listener("requestfailed", lost)
    return names


def _period_unread(page) -> bool:
    return getattr(page, "_wellsfargo_period_unread", False) is True


def _show_view(page, view: str, box=None, labels=(), account: str = "", then=None):
    """Make the tab show the period `view`, the one switch discovery and a
    download share, a press only when the picker shows another. None when the
    page has no period picker, which has one view only. Otherwise the periods
    the picker offered when it was opened, [] when it already showed `view`."""
    if not view or _find_picker(page) is None:
        if _period_unread(page):
            raise _not_read("the statement period list did not load")
        return None
    return _choose_period(page, view, box, labels, account, then) or []


def scroll_full_page(page, rounds: int = 8, delay_ms: int = 600, watched: bool = False) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(delay_ms)
        with contextlib.nullcontext() if watched else _StaysOnHost(page):
            page.keyboard.press("End")
            page.wait_for_timeout(delay_ms)
    except Exception:
        pass


_MORE_RE = re.compile(r"^\s*(show|load|view|see)\s+(more|all|older)(\s+(bills?|statements?|documents?))?\s*$|"
                      r"^\s*(older|previous)\s+(bills?|statements?)\s*$", re.I)


def expand_all(page, watched: bool = False, before=None) -> bool:
    """Press each Show more that passes the checks. Every press is watched,
    in the opening view too. Return whether expansion reached its end."""
    whole = True
    dead, failures = set(), 0           # a role whose control did not go through
    for _ in range(30):
        clicked = False
        for role in ("button", "link"):
            if role in dead:
                continue
            try:
                loc = page.get_by_role(role, name=_MORE_RE)
                if not loc.count() or not loc.first.is_visible():
                    continue
                label = loc.first.inner_text(timeout=1000) or ""
                if not is_safe_control(label):
                    whole = False
                    continue
                if before is not None:
                    before()
                _press_is_safe(loc.first, page)
                with contextlib.nullcontext() if watched else _StaysOnHost(page):
                    loc.first.click()
                    page.wait_for_timeout(1500)
                clicked = True
                if failures < 3:
                    dead.clear()        # more came, perhaps with a new control
                break
            except PeriodUnsafe:
                raise
            except PeriodNotRead:
                whole = False
            except Exception:
                # Try the other role, and try this one again only after more came.
                whole = False
                dead.add(role)
                failures += 1
                continue
        if not clicked:
            return whole
    return False


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "doc"
    # How many rows of the page hold a document of this date and kind. Rows
    # past the first cannot be told apart from it, so the download refuses
    # the document rather than guess which one it is.
    rows: int = 1
    # The time period of the page this document was found in, verified when
    # it was read, "" for a page with no time-period picker. It is where the
    # download looks for the document, and it is no part of the document's key.
    period: str = ""
    # What ties the row to one document of the provider, kept for a second
    # look at the same date and kind (see _add_documents), never recorded.
    identity: frozenset = frozenset()


class _Found(list):
    """The documents discovery found, with counts of the document controls
    that would not answer and of those whose two readings disagree."""
    unread = 0
    unsure = 0


# What a document is, read from the control that fetches it. Discovery
# names a document by its date and kind, and the download finds its control
# again by the same reading, so the two cannot disagree about which document
# a control fetches. A statement and a 1099 of one day are two documents.
#
# Each control is read twice. Once the way this app always read it, its date
# from its name or else from the first date printed around it, and its kind
# from any tax word in its name or around it. And once with care, never
# taking a date printed in another control or in a list of rows, and taking
# its kind from its own words and then the nearest words around it that
# are not another control's (see _kind_of). A control is a document only
# where both readings agree on its date and its kind. Where they disagree,
# the page is one this app does not understand, and the control is counted
# and left alone, so nothing is filed under a kind or a date the old reading
# would not have given it either.
#
# The review of this reading's port to SBA found two more shapes it filed
# as the wrong kind, a statement of an account whose masked number ends in
# 1099, and a 1099 whose link names only its date with nothing around it to
# read. So the careful reading of a kind now takes a masked number's last
# digits for the account's, and a control with nothing around it reads the
# part of the page that holds it alone. Its kind is also read with care
# without those two rules, and a control is a document only where that
# reading agrees too. A fresh review of this port found that each rule
# alone filed documents the reading before it had left for a person, a
# 1099-B printed after a bullet as a statement among them. So the two rules
# only ever leave a control for a person. A second fresh review found that
# a control they leave for a person no longer stopped its twin, so a 5498
# read as a statement both ways was pressed for the day's statement. Such
# a control is still an entry of the date and kind it was filed as, and a
# twin it stopped is still refused.
#
# A tester's recording shows each statement's link naming its date and the
# size of its PDF, "Statement 09/30/26 (123K, PDF)" (#27), and a statement
# with check images can pass a megabyte. Both readings took a size of
# 1099K, 1098K or 5498K for that form, and the old reading took any size
# holding one of those numbers, so such a statement was filed as a Tax
# Document or left for a person. A size says how large the PDF is and
# nothing of what it is, so no reading reads it, the old one included.
# Left out of the careful reading alone, it would have left such a
# statement for a person every run, held as the tax form it was filed as
# before and so still the twin of the day's real 1099. Left out of every
# reading, the link reads as any other statement's does. The readings all
# leave out the same words, so a size never sets them apart, and the two
# rules still only ever leave a control for a person.
#
# A tax form, read with care, is 1099, 1098 or 5498 as a number of its own,
# 1099INT as much as 1099-INT, or the word tax on its own. Read the old way,
# it is any of them anywhere.
_TAX_RE = re.compile(r"(?<![$\d.,])\b(1099|1098|5498)(?![.,]?\d)|\btax\b", re.I)
_TAX_AS_BEFORE_RE = re.compile(r"1099|1098|5498|tax", re.I)
_STATEMENT_RE = re.compile(r"\bstatements?\b", re.I)
# A size is a number with K or M, or KB or MB, in parentheses before PDF.
# A form's own name is never one, 1099-K written 1099K among them. A bar
# takes its place, so the words on either side stay apart as the size kept
# them, which American Family's reading of "tax forms" needs and this
# reading is kept alike with.
_SIZE_RE = re.compile(r"\(\s*\d[\d,.]*\s*[KM]B?\s*,\s*PDF\s*\)", re.I)
# What comes just before the last digits of a masked account number,
# ****1099, the picker's three dots with a space after them, an ellipsis, a
# run of bullets, dots or x's, a number sign, "ending in" or "account
# ending". Those digits are that number's, never a form's, and a statement
# of an account ending 1099 was filed as a tax form (found by the review of
# this reading's port to SBA). A lone bullet or asterisk with a space after
# it is a separator between words, "ending" alone ends a period, as in
# "Year ending 12/31/2025", and dots right after a letter cut a name short,
# as in "Home Mortgage Lo... 1098", so none of them masks what follows. And
# a number with a form's letters after it, 1099-B or 1099INT, is a form's
# name whatever comes before it (fresh reviews of this port). Letters that
# are no form's run into the number from the next word, as in "Checking
# ****1099View statement" where two spans touch, and leave a mask a mask
# (fresh review of the port to SBA and American Family). So does a form's
# letter with a dash and a letter after it, as in "Checking
# ****1099E-Statement", which names an E-Statement and no form (fresh review
# of the port of SBA's fixes to this app).
_DOTS = chr(0x2022) + chr(0x25CF) + chr(0x00B7)
_DASHES = "".join(chr(c) for c in range(0x2010, 0x2016)) + r"\-"
_MASKED_RE = re.compile(
    r"(?:(?:[*%(dots)s]{2,}|#|(?<![a-z])(?:\.{3}|%(ellipsis)s)|x{2,})\s*[.%(dashes)s]?\s*|[*%(dots)s])$|"
    r"\b(?:account|acct|card|loan|number|no)\.?\s+(?:ending|ends)(?:\s+(?:in|with))?\s*[:%(dashes)s]?\s*$|"
    r"\b(?:ending|ends)\s+(?:in|with)\s*[:%(dashes)s]?\s*$|"
    r"\blast\s+(?:four|4)(?:\s+digits)?\s*[:%(dashes)s]?\s*$"
    % {"dots": _DOTS, "ellipsis": chr(0x2026), "dashes": _DASHES}, re.I)
_FORM_SUFFIXES = ("A", "B", "C", "CAP", "DA", "DIV", "E", "ESA", "F", "G", "H", "INT", "K", "LS", "LTC", "MA",
                  "MISC", "NEC", "OID", "PATR", "Q", "QA", "R", "S", "SA", "SB", "T")
_FORM_NAME_RE = re.compile(r"[%s]?(?:%s)(?![a-z]|[%s][a-z])" % (_DASHES, "|".join(_FORM_SUFFIXES), _DASHES),
                           re.I)


def _names_a_tax_form(words: str) -> bool:
    """Whether `words` name a tax form, read with care (_TAX_RE), never by
    the last digits of a masked number."""
    for m in _TAX_RE.finditer(words):
        if m.group(1) and not _FORM_NAME_RE.match(words, m.end()) and _MASKED_RE.search(words, 0, m.start()):
            continue
        return True
    return False


def _names_a_form_only_by_a_mask(words: str) -> bool:
    """Whether the only form `words` name is the last digits of a masked
    number, which _TAX_RE takes for a form and _names_a_tax_form does not."""
    return bool(_TAX_RE.search(words)) and not _names_a_tax_form(words)


def _reads_past_a_mask(own: str, chain) -> bool:
    """Whether the careful reading of a kind (_kind_of) meets words whose
    only form is a masked number's last digits, in the control's own words
    or around it, before or where it finds the words that decide the kind."""
    for words in [own, *chain]:
        if _names_a_form_only_by_a_mask(words):
            return True
        if _names_a_tax_form(words) or _STATEMENT_RE.search(words):
            return False
    return False


def _unsized(words: str) -> str:
    """`words` with every size printed in them left out (_SIZE_RE), and the
    words around it kept apart."""
    return _SIZE_RE.sub(" | ", words)


# The words a document's title starts with, by its kind. Discovery writes
# the title from these, and the download reads the kind back out of it.
KIND_TITLES = {"tax": "Tax Document", "statement": "Account Statement"}

# How long a control has to answer a read, in milliseconds.
_READ_MS = 2000


def kind_of_title(title: str) -> Optional[str]:
    """The kind of document a title written by collect_download_docs names,
    or None for a title it did not write."""
    for kind, words in KIND_TITLES.items():
        if (title or "").startswith(words + " - "):
            return kind
    return None


def _kind_of(own: str, chain, names_a_form=_names_a_tax_form) -> str:
    """Which kind of document a control fetches, read with care. What its
    own words name, a tax form or a statement. Otherwise the nearest words
    around it that name a kind, so an entry printing "Account statement" is
    a statement under a heading that says tax. `chain` is what each element
    around the control prints of its own, nearest first, with every other
    document control's part left out, so a 1099's link beside a statement's
    says nothing of the statement. With no such words it is a statement, as
    it always was. `names_a_form` says whether words name a tax form, by
    default never by a masked number's last digits."""
    if names_a_form(own):
        return "tax"
    if _STATEMENT_RE.search(own):
        return "statement"
    for words in chain:
        if names_a_form(words):
            return "tax"
        if _STATEMENT_RE.search(words):
            return "statement"
    return "statement"


# Where a control sits, read in the page.
#
# "rowText" is the text of the nearest element around the control that
# prints a date, the control itself first, up to six levels up, the way
# this app always read it. "date" is the same element read with care, never
# a list and never another control's words. An element holding another
# document control whose own date is printed nearer to it is a list or a
# section, and a date printed there belongs to something else. A control
# that prints its own date has its date printed in its row. A heading over
# entries that print no date of their own is their date.
#
# "row" numbers the entry the control belongs to, the same number for every
# control of one entry and a different one for any other, so two entries
# printing the same words are still two. An entry is the control's table or
# grid row. Without one it is the outermost part, inside the element that
# printed the date, that prints words of its own outside any part holding a
# document control, so a menu of View and Download is never an entry but
# each of two accounts under one date is. Without that it is the element
# that printed the date, and without a date around it the control's list
# item, or the control alone. "up" numbers what holds the entry, so a part
# of an entry is known to be inside it.
#
# "own" is the control's visible text. "chain" is what each element around
# it prints of its own, nearest first, up to the element that printed the
# date, leaving out any part that holds another document control and every
# date. They say what kind of document the control fetches. A control with
# no element around it that printed the date and no row or list item around
# it reads up to the part of the page that holds it and no other control or
# field drawn on the page, up to six levels up, so a form's name printed
# beside a link that names only its date says what the link fetches (found
# by the review of this reading's port to SBA). Tabs, menus and links drawn
# around it are never read, since "Tax forms" on a tab left a lone statement
# unsure (fresh review of this port). A control drawn as nothing, a hidden
# field of a form around a button or an empty anchor, does not stop it, and
# taken for a control it left a 1099-INT beside such a button filed as the
# statement (fresh review of the port to SBA and American Family). One drawn
# as nothing that still shows words, a tab with display contents, is read
# like any words around it. "bounded" counts the elements of the chain
# inside the element that printed the date or the row, all that was read
# before. The part read past them is never the control's entry. The core
# finds controls by their words when none is named for a document (#38),
# and this reading does not count one whose name says otherwise as another
# document control, so taken for their entry, that part would make two such
# statements of a day one document, and one of them would be pressed for
# both. The numbers are kept in a map on the page's window and nothing is
# written into the page.
#
# The page's document controls are its links and buttons, and its inputs of
# type button, submit, image or reset, which the core finds by their role as
# it finds a button. Counted as links and buttons alone, a document's button
# drawn as an input was no other document control to this reading. So two
# statements of a day drawn so under one date heading were one entry, and
# the first of them was pressed for both (found by the fresh review of this
# reading's port to SBA and American Family). The words of such a button's
# part were read as another control's too, so a View beside a 1099-INT drawn
# so was pressed for the 1099-INT, and a 1099-INT printing no date was filed
# under the date of a statement row drawn so.
_WHERE_JS = r"""(el, pattern) => {
  const dateRe = /(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\/\d{1,2}\/\d{2,4}|\d{4}-\d{2}-\d{2}/i;
  const everyDate = new RegExp(dateRe.source, 'gi');
  const bill = new RegExp(pattern, 'i');
  const key = Symbol.for('paperpull.rows');
  const store = window[key] || (window[key] = {ids: new WeakMap(), next: 1});
  const idOf = (n) => {
    if (!store.ids.has(n)) store.ids.set(n, store.next++);
    return store.ids.get(n);
  };
  const ROWS = 'tr, [role=row], li';
  const CONTROLS = 'a, button, [role=button], [role=link], input[type=button], input[type=submit], input[type=image], input[type=reset]';
  const ANY_CONTROL = CONTROLS + ', input, select, textarea, [role=tab], [role=menuitem], [role=option], [role=combobox], [role=listbox]';
  const isDoc = (c) => bill.test((c.getAttribute('aria-label') || c.innerText || '').replace(/\s+/g, ' ').trim());
  const docsIn = (n) => Array.from(n.querySelectorAll(CONTROLS)).filter(isDoc);
  const holding = new Map();
  const holdsDoc = (n) => {
    if (!holding.has(n)) holding.set(n, (n.matches(CONTROLS) && isDoc(n)) || docsIn(n).length > 0);
    return holding.get(n);
  };
  const datedAround = (c) => {
    for (let node = c, depth = 0; node && depth < 6; node = node.parentElement, depth++)
      if (dateRe.test(node.innerText || '')) return node;
    return null;
  };
  const datedRowOf = (c) => {
    const d = datedAround(c);
    return d === c ? (c.closest(ROWS) || c) : d;
  };
  const asBefore = datedAround(el);
  const rowText = asBefore ? (asBefore.innerText || '').trim().slice(0, 300) : '';
  let dated = asBefore;
  if (dated && docsIn(dated).some(c => {
    if (c === el || c.contains(el) || el.contains(c)) return false;
    const theirs = datedRowOf(c);
    return theirs !== null && theirs !== dated && dated.contains(theirs);
  })) dated = null;
  // The text an element shows outside every document control but this one.
  const outsideOthers = (a) => {
    const out = [];
    const walker = document.createTreeWalker(a, NodeFilter.SHOW_TEXT);
    for (let t = walker.nextNode(); t; t = walker.nextNode()) {
      const host = t.parentElement;
      if (!host || !host.getClientRects().length || getComputedStyle(host).visibility !== 'visible') continue;
      const control = host.closest(CONTROLS);
      if (control && control !== el && !control.contains(el) && a.contains(control) && isDoc(control)) continue;
      const s = (t.textContent || '').trim();
      if (s) out.push(s);
    }
    return out.join(' ');
  };
  const date = dated ? outsideOthers(dated).slice(0, 300) : '';
  const bound = dated && dated !== el ? dated : (el.closest(ROWS) || el);
  const drawn = (c) => {
    const r = c.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(c).visibility === 'visible';
  };
  const holdsAnother = (n) => Array.from(n.querySelectorAll(ANY_CONTROL)).some(c => c !== el && !c.contains(el) && !el.contains(c) && drawn(c));
  let reach = bound;
  if (bound === el)
    for (let n = el.parentElement, depth = 0; n && depth < 6 && !holdsAnother(n); n = n.parentElement, depth++)
      reach = n;
  const wordsOf = (a) => {
    const out = [];
    const walker = document.createTreeWalker(a, NodeFilter.SHOW_TEXT);
    for (let t = walker.nextNode(); t; t = walker.nextNode()) {
      const host = t.parentElement;
      if (!host || !host.getClientRects().length || getComputedStyle(host).visibility !== 'visible') continue;
      let held = false;
      for (let n = host; n && n !== a; n = n.parentElement) if (holdsDoc(n)) { held = true; break; }
      if (held) continue;
      const s = (t.textContent || '').replace(everyDate, ' ').replace(/\s+/g, ' ').trim();
      if (/[A-Za-z0-9]/.test(s)) out.push(s);
    }
    return out.join(' ');
  };
  const chain = [];
  let worded = null, bounded = 0;
  for (let n = el.parentElement; n && reach.contains(n); n = n.parentElement) {
    const w = wordsOf(n);
    chain.push(w.slice(0, 300));
    if (!bound.contains(n)) continue;
    bounded++;
    if (w) worded = n;
  }
  const table = el.closest('tr, [role=row]');
  const row = table && bound.contains(table) ? table : (worded || bound);
  const up = [];
  for (let n = row.parentElement; n; n = n.parentElement) up.push(idOf(n));
  return {rowText, date, own: (el.innerText || '').trim().slice(0, 300), chain, bounded, row: idOf(row), up};
}"""


@dataclass
class _Seen:
    """One document control, as a look at the page read it."""
    index: int      # its place among the page's document controls
    name: str       # its own words, the ones the guard passed
    href: str
    iso: str        # the date of the document it fetches
    kind: str       # "tax" or "statement"
    row: int        # the entry it belongs to, alike for every control of it
    up: tuple = ()  # what holds that entry, nearest first
    doubt: str = ""  # "date" or "kind" when its two readings disagree on it
    held: str = ""  # the kind it was filed as before the review's two rules, when only they doubt it


class _Survey(list):
    """Every document control a look at the page could read and file, with
    counts of the controls that would not answer and of those whose two
    readings disagree. `held` lists the controls only the review's two rules
    left unsure. Each is still an entry of the date and kind it was filed
    as before, so a twin it stopped from being guessed at is still stopped
    (second fresh review of this port)."""
    unread = 0
    unsure = 0
    held = ()


def _read_control(el, index: int, wait: Optional[int] = _READ_MS) -> Optional[_Seen]:
    """What one control fetches, or None when it is not a dated document
    control the guard lets through. Raises when the control would not
    answer, because a control that could not be read is not a control that
    is absent. `el` is a locator, read with a `wait`, or an element handle
    already found, read with none. The answer's `doubt` names what the two
    readings of it disagree on, and such a control is filed as nothing."""
    wait_for = {"timeout": wait} if wait else {}
    name = (el.get_attribute("aria-label", **wait_for)
            or el.inner_text(**wait_for) or "").strip()
    if not is_safe_control(name):
        return None
    where = el.evaluate(_WHERE_JS, BILL_CONTROL_RE.pattern, **wait_for) or {}
    row_text = str(where.get("rowText") or "")
    named = parse_date(name)
    iso = named or parse_date(str(where.get("date") or ""))
    iso_as_before = named or parse_date(row_text)
    if not iso and not iso_as_before:
        return None
    try:
        href = el.get_attribute("href", **wait_for) or ""
    except Exception:
        href = ""      # shown in a survey, never what decides anything
    # No reading reads a size printed among these words.
    words = _unsized(name + " " + str(where.get("own") or ""))
    chain = [_unsized(str(w)) for w in where.get("chain") or ()]
    kind = _kind_of(words, chain)
    # The same careful reading without the two rules the review of the SBA
    # port brought, every form's number a form and nothing read past the
    # element that dated the control or its row. Those rules only ever
    # leave a control for a person, never file one this reading would not.
    kind_near = _kind_of(words, chain[:int(where.get("bounded") or 0)], _TAX_RE.search)
    kind_as_before = "tax" if _TAX_AS_BEFORE_RE.search(_unsized(name + " " + ("" if named else row_text))) else "statement"
    # A masked number's last digits never decide a kind. Where the careful
    # reading reads past such digits to the words that decide it, the
    # readings without the rule for masked digits take them for a form, or
    # never read the words climbed to, so their agreeing says nothing. A
    # statement whose link names only the digits and its date was filed as a
    # Tax Document under a heading of statements and tax documents, and a
    # 1099 printed after a bullet beside a link naming only its date was
    # filed as a statement, as 0.58.0 filed both (fresh review of the port of
    # SBA's fixes to this app). So such a control is left for a person, and
    # held as the kind those readings filed it as.
    by_a_mask = _reads_past_a_mask(words, chain)
    doubt = "date" if iso != iso_as_before else (
        "kind" if by_a_mask or not kind == kind_near == kind_as_before else "")
    held = kind_near if doubt == "kind" and kind_near == kind_as_before else ""
    return _Seen(index, name, href, iso or iso_as_before, kind, int(where.get("row") or 0),
                 tuple(where.get("up") or ()), doubt, held)


def _rows_of(controls) -> set:
    """The entries a document's controls sit in that hold no other of them.
    A control in an entry and another in a part of it fetch one document,
    and two entries apart from each other hold two."""
    rows = {c.row for c in controls}
    return {r for r in rows if not any(r in c.up for c in controls)}


def _survey(page) -> _Survey:
    """Every document control on the page, read one at a time. Discovery
    names documents from this and the download finds its control again
    from it, so the two read a control the same way."""
    out = _Survey()
    out.held = []
    ctrls = _bill_controls(page)
    try:
        count = ctrls.count()
    except Exception:
        out.unread += 1
        return out
    for i in range(count):
        try:
            seen = _read_control(ctrls.nth(i), i)
        except Exception:
            out.unread += 1
            continue
        if seen is None:
            continue
        if seen.doubt:
            out.unsure += 1
            if seen.held:
                out.held.append(seen)
            continue
        out.append(seen)
    return out


def _held_as(survey: _Survey, iso: str, kind: str) -> list:
    """The controls only the review's two rules left unsure that were filed
    before as the document of date `iso` and kind `kind`."""
    return [c for c in survey.held if c.iso == iso and c.held == kind]


def collect_download_docs(page, only=()) -> List[RawDoc]:
    """Read every statement and tax document the page offers, one for each
    date and kind, so a statement and a 1099 of one day are both found.

    Two rows of one day holding the same kind cannot be told apart. That
    document is recorded once, with the number of its rows, and the
    download refuses it rather than guess. A control that would not answer
    is counted and left for the next run, and lends no other control its
    date or its kind. So is a control whose two readings disagree on its
    date or its kind, which is left for a person.

    With an account picker of more than one account, each account is
    chosen in turn and its documents carry its label (#27). With one, or
    none, they carry no account, as they always did, so the records of a
    sign-in of one account keep their keys. Each account's Recent
    statements and every offered year are read, without counting an
    overlapping document twice.

    `only` holds the last fours only_accounts names (#221), empty for
    every account. Then the picker is read first, before anything is
    expanded, scrolled or read, and only the entries it names are chosen,
    in the picker's order. An entry it does not name is never pressed and
    its list is never read, the account the page shows first among them."""
    docs = _Found()
    with _keeping(page, docs):
        box, labels = account_picker(page)
        _no_twins(labels)
        chosen = _chosen_accounts(labels, list(only)) if only else labels
        docs.accounts = {"only_accounts": bool(only), "picker_entries": len(labels),
                         "chosen": len(chosen)}
        if len(labels) <= 1:
            # A button may reveal another button or a link. Keep the latest
            # good look until expansion ends, then count rows just once.
            def remember():
                visible = _Found()
                shown = _opening_period(page, visible)
                _add_opening(page, visible, _survey(page), "", shown)
                if visible:
                    docs[:] = visible

            if expand_all(page, before=remember) is False:
                _tick(docs, "not_read")
            scroll_full_page(page)
            shown = _opening_period(page, docs)
            docs.clear()
            _add_opening(page, docs, _survey(page), "", shown)
            _read_extras(page, docs, box, labels, "", shown)
        else:
            for label in chosen:
                _choose(page, label)
                _read_account(page, docs, box, labels, label)
    _say_what_was_left(docs)
    return docs


@contextlib.contextmanager
def _keeping(page, docs):
    """Count refused requests throughout one listing, including the picker.
    A run that stops while it reads still hands over what it found."""
    page._wellsfargo_listing = docs
    try:
        yield
    except pressing.Stop as stop:
        stop.partial = docs
        raise
    finally:
        del page._wellsfargo_listing


def _no_twins(labels) -> None:
    tails = [account_tail(label) or label for label in labels]
    if len(set(tails)) < len(tails) or len(set(labels)) < len(labels):
        raise pressing.Stop("read the accounts", "two accounts end in the same last four", [
            "Two accounts in the Wells Fargo picker end in the same last four digits, and "
            "this app tells accounts apart by them, so it lists none of them rather than "
            "mix one account's statements with the other's.",
            "Please say so on GitHub issue #27, so that case can be built."])


def _choose(page, label: str) -> None:
    if not choose_account(page, label):
        raise pressing.Stop("read the accounts", "an account could not be chosen", [
            "An account in the Wells Fargo picker could not be chosen, so the list "
            "of statements was not read whole.",
            pressing.AGAIN])


# A message on its own, not a sentence that says what would be if there were
# none, and not the section's permanent help text.
_NO_STATEMENTS_RE = re.compile(
    r"(?:there\s+(?:are|is)\s+)?(?:no|zero)\s+(?:statements?|documents?)\s+(?:(?:are|is)\s+)?"
    r"(?:available|found|to\s+show)(?:\s+for\s+(?:this|the\s+selected)\s+(?:time\s+)?period)?\.?",
    re.I)
_LOAD_FAILED_RE = re.compile(
    r"\b(?:could\s*n[o']?t|unable to|failed to)\b|"
    r"^error\b|\berror (?:loading|retrieving|occurred)\b|\b(?:there was|encountered) an error\b|"
    r"\b(?:try again|went wrong|unavailable|not available right)\b", re.I)
# The only words of a message that go into a failure file, none of them a
# name, so a nickname or a number has nothing to pass through.
_SAFE_WORDS = frozenset((
    "no not none statement statements document documents available found results period "
    "year error unable load try again later").split())


def _tick(docs, name: str, by: int = 1) -> None:
    setattr(docs, name, getattr(docs, name, 0) + by)


def _section(page):
    section = page.get_by_role("region", name=STATEMENTS_SECTION_RE)
    return section if section.count() == 1 else None


def _says_so(page) -> Optional[dict]:
    """What the statements section says on its own, never the rest of the
    page: whether it has an alert, a message that is a statement of there
    being none, a message of an error, and how many words and which of the
    safe ones its messages hold."""
    section = _section(page)
    if section is None:
        return None
    texts = [" ".join(line.split()) for line in section.inner_text(timeout=_READ_MS).splitlines()]
    texts = [line for line in texts if line and not _PERIOD_PICKER_RE.fullmatch(line)]
    # The words of a document's own control are the document's, not a message.
    controls = _bill_controls(page)
    named = {" ".join((controls.nth(i).inner_text(timeout=_READ_MS) or "").split())
             for i in range(controls.count())} - {""}
    texts = [line for line in texts if not any(name in line for name in named)]
    alert = bool(section.locator("[role=alert]:visible").count())
    words = [w for text in texts for w in re.findall(r"[a-z']+", text.lower())]
    return {"alert": alert,
            "none": any(_NO_STATEMENTS_RE.fullmatch(text) for text in texts),
            "error": alert or any(_LOAD_FAILED_RE.search(text) for text in texts
                                  if not text.lower().startswith("if ")),
            "words": len(words), "kept": [w for w in words if w in _SAFE_WORDS][:20]}


def _check_period_load(page, failed=False) -> Optional[dict]:
    says = _says_so(page)
    if failed or (says and says["error"]):
        page._wellsfargo_period_unread = True
        raise PeriodLoadFailed(says)
    return says


def _keep_message(docs, says) -> None:
    if says:
        docs.evidence = (getattr(docs, "evidence", []) + [{
            "alert": says["alert"], "words": says["words"], "kept": says["kept"]}])[:5]


def unproven_periods(docs) -> tuple:
    """(periods that showed nothing with nothing saying they have none,
    periods that showed a sign of an error, periods not read). None keeps
    what was found from being downloaded, and a list with any is not known
    to be whole."""
    return tuple(int(getattr(docs, name, 0)) for name in ("empty", "failed", "not_read"))


def _is_hard(exc) -> bool:
    """A stop that ends the run. Whatever stopped before anything was pressed
    (a control turned off, covered, unread or unreadable) only leaves that
    period unread. A stop after a press stays, and so do the three that must:
    the tab leaving Wells Fargo, a sign-in page, a press that did something
    other than change the period."""
    if isinstance(exc, (PickerMoved, PeriodUnsafe)):
        return True
    if isinstance(exc, pressing.TurnedOff):
        return False                # nothing was pressed
    return isinstance(exc, pressing.Stop) and bool(exc.after_a_press)


def _playwright_error():
    from playwright.sync_api import Error
    return Error


def _soft(docs, exc) -> None:
    """A period that could not be read is counted and the run goes on, as
    anything about a period must. A press that did something else, a picker
    of another account and a press that went on after it began are not."""
    if _is_hard(exc):
        raise exc
    if isinstance(exc, PeriodLoadFailed):
        _tick(docs, "failed")
        _keep_message(docs, exc.says)
    else:
        _tick(docs, "not_read")
    log.info("a statement period was not read: %s", type(exc).__name__)


def _check_site(page) -> None:
    """Still Wells Fargo's page, and not its sign-in."""
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise _unsafe("the tab left the statements page")


def _add_view(page, docs, look, label, period) -> None:
    """Check the list before keeping even a single row. Without a period
    picker there need not be a statements section or an empty message."""
    says = _check_period_load(page)
    if _period_unread(page):
        raise _not_read("the statement period list did not load")
    _add_documents(docs, look, label, period)
    if not period:
        return
    if not says or look.unread or look.unsure or look.held:
        _tick(docs, "not_read")
        return
    handle = _section(page).element_handle(timeout=_READ_MS)
    controls = _bill_controls(page)
    if says["none"] or any(seen.kind == "statement"
                           and controls.nth(seen.index).evaluate("(el, sec) => sec.contains(el)", handle)
                           for seen in look):
        return
    _tick(docs, "empty")
    _keep_message(docs, says)


def _read_extras(page, docs, box, labels, label: str, shown: str) -> None:
    """The periods the page did not open with, each added to what the first
    look found and none replacing it. Whatever cannot be read is counted as
    not read and the rest goes on."""
    from playwright.sync_api import Error as PlaywrightError
    expected = label or (labels[0] if labels else "")
    soft = (PeriodNotRead, PlaywrightError, pressing.Stop)
    try:
        picker = _find_picker(page)
        if picker is None:
            return
        _opts, names = _period_options(page, picker, quiet=_QUIET_READS)
        _close_picker(page, picker)
        hidden = getattr(names, "hidden", 0)
        _tick(docs, "not_read", hidden)
    except soft as exc:
        _soft(docs, exc)
        _close_quietly(page)
        return
    for period in names:
        if period == shown:
            continue
        looked = []

        def read() -> None:
            if expand_all(page, True) is False:
                raise _not_read("a Show more in the period's view did not go through")
            scroll_full_page(page, watched=True)
            looked.append(_survey(page))
            showed = _unproven(page, box, labels, expected)
            if showed:
                raise _picker_moved(showed)
            _check_site(page)

        try:
            offered = _show_view(page, period, box, labels, expected, read)
            if offered is None:
                raise _not_read("the statement time period picker disappeared")
            names.extend(n for n in offered if n not in names)     # years that showed up late
            _tick(docs, "not_read", max(0, getattr(offered, "hidden", 0) - hidden))
            hidden = max(hidden, getattr(offered, "hidden", 0))
            look = looked[-1]
            if period != _RECENT and any(seen.kind == "statement"
                                         and not seen.iso.startswith(period + "-") for seen in look):
                raise _not_read("the statement dates do not match the chosen period")
            _add_view(page, docs, look, label, period)
        except soft as exc:
            _soft(docs, exc)
            _close_quietly(page)
    try:
        now = _find_picker(page)
        if shown and now is not None and _period_shown(now) != shown:
            offered = _show_view(page, shown, box, labels, expected) or ()
            for n in offered:
                if n not in names:
                    _tick(docs, "not_read")      # a year that only showed up now, left unread
            _tick(docs, "not_read", max(0, getattr(offered, "hidden", 0) - hidden))
    except soft as exc:
        _soft(docs, exc)
    _check_site(page)


def _read_account(page, docs: _Found, box, labels, label: str) -> None:
    """The list of the account `label`, just chosen, added to `docs`. The
    picker has to show that account before the list is expanded, before it
    is read and after, or nothing of that look is kept (#221). The view the
    page opened with comes first and is kept, the other periods add to it."""
    showed = _unproven(page, box, labels, label)
    if showed:
        raise _picker_moved(showed)
    if expand_all(page) is False:
        _tick(docs, "not_read")
    scroll_full_page(page)
    showed = _unproven(page, box, labels, label)
    if showed:
        raise _picker_moved(showed)
    shown = _opening_period(page, docs)
    look = _survey(page)
    showed = _unproven(page, box, labels, label)
    if showed:
        raise _picker_moved(showed)
    _add_opening(page, docs, look, label, shown)
    _read_extras(page, docs, box, labels, label, shown)


def _add_opening(page, docs, look, label, shown) -> None:
    try:
        _add_view(page, docs, look, label, shown)
    except (PeriodNotRead, _playwright_error()) as exc:
        _soft(docs, exc)


def _opening_period(page, docs) -> str:
    """The period the page opened with, "" for a page with no picker or one
    that cannot be read, which is then counted."""
    try:
        box = _find_picker(page)
        return _period_shown(box) if box is not None else ""
    except PeriodNotRead:
        _tick(docs, "not_read")
        return ""
    except Exception:
        return ""


def _chosen_accounts(labels, only: list) -> list:
    """Only the accounts named in only_accounts, in the picker's order.
    Every last four has to name exactly one entry before any is chosen."""
    if len(labels) <= 1:
        raise pressing.Stop("read the accounts", "the page showed no picker of several accounts", [
            "only_accounts in this app's config.json is set, and no account picker of "
            "several accounts could be read on the Wells Fargo page, so nothing was read.",
            "If the window shows several accounts, the picker could not be read, so look "
            "at the window and run this again. For a sign-in of one account, leave "
            "only_accounts empty, []."],
            {"picker_entries": len(labels)})
    tails = [account_tail(label) for label in labels]
    if any(tails.count(want) != 1 for want in only):
        raise pressing.Stop("read the accounts", "the picker has no account ending in a number given in the settings", [
            "only_accounts in this app's config.json names a last four that no account in "
            "the Wells Fargo picker ends in, so no account was chosen and nothing was read.",
            "Look at the picker in the browser window, put the last four digits of each "
            "account to read in only_accounts, then run this again."],
            {"picker_entries": len(labels), "only_accounts": len(only)})
    chosen = [label for label in labels if account_tail(label) in only]
    log.info("%d of %d accounts in the picker chosen by only_accounts", len(chosen), len(labels))
    return chosen


def _say_what_was_left(docs: _Found) -> None:
    if docs.unread:
        log.info("%d document controls would not answer, what they hold waits for the next run",
                 docs.unread)
    if docs.unsure:
        log.info("%d document controls read two ways disagree on their date or kind, and are left for a person",
                 docs.unsure)
    empty, failed, unread = unproven_periods(docs)
    if empty or failed or unread:
        log.info("%d statement periods showed nothing and nothing said they have none, %d showed "
                 "a sign of an error, %d were not read, so the list is not called whole",
                 empty, failed, unread)
    shared = sum(1 for d in docs if d.rows > 1)
    if shared:
        log.info("%d documents share their date and kind with another row, none of them is guessed at",
                 shared)


_SIGNING = re.compile(r"^(x-amz-.*|x-goog-.*|signature|sig|expires|token|awsaccesskeyid|"
                      r"key-pair-id|policy|hmac|se|sp|sv|sr|st)$", re.I)


def _identity_of(controls) -> frozenset:
    """What ties the controls of one date and kind to a document of the
    provider: the document id in an address when it has one, else the whole
    address without the parameters that only sign it, else the control's
    words. Any other difference makes it another document."""
    keys = set()
    for c in controls:
        href = c.href or ""
        if not href or href.lower().startswith(("javascript", "#")):
            keys.add("name:" + c.name)
            continue
        parts = urlsplit(href)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if not _SIGNING.match(k)]
        ids = [v for k, v in query if v and re.fullmatch(r"doc(?:ument)?_?id", k, re.I)]
        keys.add("id:" + ids[0] if ids else
                 "url:%s%s?%s" % (parts.netloc, parts.path, urlencode(sorted(query))))
    return frozenset(keys)


def _add_documents(docs: _Found, survey: _Survey, account: str, period: str = "") -> None:
    """One account's documents, from a look at its list, one for each date
    and kind, added to `docs` with what would not be read."""
    by_document: dict = {}
    for seen in survey:
        by_document.setdefault((seen.iso, seen.kind), []).append(seen)
    docs.unread += survey.unread
    docs.unsure += survey.unsure
    existing = {(d.account, d.date_text, d.kind): d for d in docs}
    for (iso, kind), controls in by_document.items():
        first = controls[0]
        disp = _human_date(iso)
        kind_title = KIND_TITLES[kind]
        rows = len(_rows_of(controls + _held_as(survey, iso, kind)))
        identity = _identity_of(controls)
        previous = existing.get((account, iso, kind))
        if previous is not None:
            # The same document shows in two periods only when it has the same
            # identity and row count. A corrected statement shares date and
            # kind with the original, and the key cannot hold both. Keep the
            # first with its own view and rows, and count the doubt.
            if previous.identity != identity or previous.rows != rows:
                _tick(docs, "not_read")
            continue
        docs.append(RawDoc(title=f"{kind_title} - {disp}", account=account, date_text=iso,
                           href=first.href if PDF_HREF_RE.search(first.href or "") else "",
                           text=f"Wells Fargo {kind_title} {disp}", row_index=first.index,
                           kind=kind, rows=rows, period=period, identity=identity))


# The refusals that say the row was not on the page.
_ABSENT = "no control of this date is this kind of document"

# Why the download pressed nothing, in the only words that may say so.
_REFUSALS = (
    "the title does not say which kind of document it is",
    "discovery found more than one row of this date holding this kind of document",
    "a document control on the page could not be read",
    "no control of this date is this kind of document",
    "more than one row of this date holds this kind of document",
    "the control was not the same when read again",
    "the document names no account and the page lists several",
    "the document's account is not in the picker",
    "the picker moved to another account",
    "the document account is not in the settings",
    "the statement time period changed",
)


def _refuse(trace: Optional[list], why: str, iso: str, survey=(), mine=()) -> None:
    """Write down why nothing was pressed, in fixed words and counts."""
    # Never the document's date, which is the person's own. `iso` is kept
    # for the callers that name it.
    log.info("pressed nothing, %s (controls %d, unread %d, unsure %d)",
             why if why in _REFUSALS else "unrecognized", len(survey),
             int(getattr(survey, "unread", 0)), int(getattr(survey, "unsure", 0)))
    if trace is not None:
        trace.append({"note": "nothing was pressed",
                      "why": why if why in _REFUSALS else "unrecognized",
                      "controls_read": len(survey),
                      "unread": int(getattr(survey, "unread", 0)),
                      "unsure": int(getattr(survey, "unsure", 0)),
                      "rows_of_this_date_and_kind": len(_rows_of(mine))})


def _control_for(page, iso: str, kind: Optional[str], trace: Optional[list] = None,
                 rows_found: int = 1):
    """The control for the document of date `iso` and kind `kind`, read the
    way discovery read it, or (None, "") with the reason written down.

    `rows_found` is how many rows of this date and kind discovery saw. More
    than one is refused at once, since a twin discovery scrolled into view
    may not be drawn when the download looks. Then the whole page is read.
    A control that would not answer could be this document's twin, and a
    second row of this date holding this kind is another document, so
    either means nothing is pressed. Of the one row's controls the first is
    taken, as it always was. It is found once more as an element, read
    again through that element, and that element is what is handed back,
    so the control pressed is the one that was read."""
    if kind not in KIND_TITLES:
        _refuse(trace, "the title does not say which kind of document it is", iso)
        return None, ""
    if rows_found > 1:
        _refuse(trace, "discovery found more than one row of this date holding this kind of document", iso)
        return None, ""
    survey = _survey(page)
    mine = [c for c in survey if c.iso == iso and c.kind == kind]
    kin = mine + _held_as(survey, iso, kind)
    rows = _rows_of(kin)
    if survey.unread:
        _refuse(trace, "a document control on the page could not be read", iso, survey, kin)
        return None, ""
    if not mine:
        _refuse(trace, "no control of this date is this kind of document", iso, survey, kin)
        return None, ""
    if len(rows) > 1:
        _refuse(trace, "more than one row of this date holds this kind of document", iso, survey, kin)
        return None, ""
    chosen = mine[0]
    try:
        el = _bill_controls(page).nth(chosen.index).element_handle(timeout=_READ_MS)
        again = _read_control(el, chosen.index, wait=None)
    except Exception:
        el, again = None, None
    if again is None or (again.name, again.iso, again.kind, again.row, again.doubt) != \
            (chosen.name, chosen.iso, chosen.kind, chosen.row, ""):
        _refuse(trace, "the control was not the same when read again", iso, survey, mine)
        return None, ""
    return el, chosen.name


def _fetch_pdf(page, href: str, zip_ok: bool = False) -> Optional[bytes]:
    """A PDF link fetched from inside the signed-in page, cookies and all.
    The fetching is the core's, the hosts are this app's."""
    return _core_fetch_pdf(page, href, is_safe_url, zip_ok=zip_ok)


def _take_same_tab(page, start_url: str, out_path: Path, trace) -> bool:
    """A PDF the click opened in this very tab. The core does the reading,
    this app's guard decides which addresses it may read."""
    return _core_take_same_tab(page, start_url, out_path, trace, is_safe_url)


_SECOND_STEP_RE = re.compile(
    r"^\s*(download|download\s+(pdf|now|file|statement|document)|save|save\s+(as\s+)?pdf|"
    r"(regular|standard|full|detailed)\s+pdf|pdf|view\s*/\s*print\s+pdf|print|open\s+pdf)\s*$", re.I)


def _second_step(page, appeared: set, place, trace: Optional[list] = None):
    """A control the click revealed whose text says it finishes a download,
    once it has passed the guard and sits where the press at `place` put
    it, or None. The choosing is the core's, the words this provider uses
    and the guard are this app's."""
    return _core_second_step(page, appeared, _SECOND_STEP_RE, is_safe_control, place, trace)


def _catch_pdf(page, el, label: str, out_path: Path, trace: Optional[list] = None,
               dl_dir=None) -> bool:
    """Click `el` and save whatever PDF the site produces, a file landing
    in `dl_dir`, a download event, a PDF response, a new tab, this tab
    moving to the document, or a second control the click revealed.
    `trace` collects what happened, the click's own outcome included."""
    ctx = page.context
    got: dict = {}
    downloads: list = []
    # Answers to a request this press made, from its tab or one it opened,
    # that called themselves a PDF and read empty. Asked for once more only
    # when nothing else brings the document (capture.ask_again).
    empty_answers: list = []
    made_here = _RequestsSince(page, ctx.pages)
    start_url = page.url or ""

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
                try:
                    body = intake.body(res)
                except intake.TooLarge:
                    # Larger than a document may be, and never asked again.
                    body = b""
                except Exception:
                    body = b""
                    got["refetch"] = url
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
        if got.get("body"):
            shared_folder.write_bytes(out_path, got["body"])
            return True
        if got.get("refetch"):
            try:
                # This address answered the press directly, so asking it
                # again needs no redirect, and one would take the
                # browser's cookies wherever it led.
                resp = page.context.request.get(got.pop("refetch"), max_redirects=0,
                                                timeout=60000)
                body = intake.body(resp) if resp.ok else b""
                if _is_document(body, zip_ok=True):
                    shared_folder.write_bytes(out_path, body)
                    return True
            except Exception:
                pass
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
            _press_is_safe(el, page)
        except PeriodNotRead:
            log.info("the document control could not be pressed safely")
            return False
        try:
            outcome = pressing.press_once(
                page, el, what="the control for this document", words=_words(),
                guard=is_safe_control, dl_dir=dl_dir,
                brought=lambda: bool(downloads or got or (_control_texts(page) - controls_before)))
        except pressing.TurnedOff:
            # The page has turned the control off, so nothing was pressed and
            # nothing this document brings can come. No second step is looked
            # for, and the document is left for review and the next run while
            # the run goes on (pressing.TurnedOff).
            if trace is not None:
                trace.append({"note": "the control is turned off on the page, so nothing was pressed"})
            return False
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
            return False
        if wait_for_pdf(10):
            return True
        if _take_same_tab(page, start_url, out_path, trace):
            return True
        if _take_new_tab(page, [p for p in ctx.pages if p not in before], out_path):
            return True
        # The press through the page raised, so it may have been made, and
        # nothing more is pressed (pressing.Pressed). No second step is
        # looked for, and what the press brought is still waited for.
        unsure_press = outcome.page_error is not None
        if unsure_press and trace is not None:
            trace.append({"note": "the press through the page raised, so nothing more is pressed"})
        appeared = _control_texts(page) - controls_before
        if trace is not None:
            trace.append({"note": "after the click", "url": redact(page.url or "")[:160],
                          "appeared": [redact(t) for t in sorted(appeared)[:15]],
                          "new_tabs": len([p for p in ctx.pages if p not in before])})
        step, step_label = (None, "") if unsure_press else _second_step(page, appeared, place, trace)
        if step is not None:
            try:
                _press_is_safe(step, page)
            except PeriodNotRead:
                log.info("the second document control could not be pressed safely")
                step = None
        if step is not None:
            try:
                step.click(timeout=8000)
                if trace is not None:
                    trace.append({"note": "second step clicked", "control": redact(step_label)[:60]})
            except Exception as e:
                if trace is not None:
                    trace.append({"note": "second step click failed", "control": redact(step_label)[:60],
                                  "error": str(e)[:160]})
            if wait_for_pdf(20):
                return True
            if _take_same_tab(page, start_url, out_path, trace) or \
                    _take_new_tab(page, [p for p in ctx.pages if p not in before], out_path):
                return True
        if wait_for_pdf(15):
            return True
        if _take_new_tab(page, [p for p in ctx.pages if p not in before], out_path):
            return True
        # Nothing else brought it, so the one answer that read empty is asked
        # for once more (capture.ask_again).
        if _ask_again(page, empty_answers, out_path, is_safe_url, zip_ok=True):
            return True
        log.info("a click on a document control produced no PDF")
        return False
    finally:
        made_here.stop()
        try:
            ctx.remove_listener("response", on_response)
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


def _account_shown(page, account: str, iso: str, trace: Optional[list]):
    """Whether the list shown is the document's account's, choosing it in
    the picker when the page lists several, with the picker and its labels
    for checking it again just before the press, or (False, None, []). A
    document of no account, kept from a page of one, is taken only from a
    page of one."""
    box, labels = account_picker(page)
    if not account:
        if len(labels) > 1:
            _refuse(trace, "the document names no account and the page lists several", iso)
            return False, None, []
        return True, None, []
    if account not in labels:
        _refuse(trace, "the document's account is not in the picker", iso)
        return False, None, []
    if len(labels) == 1:
        return True, None, []
    return choose_account(page, account), box, labels


def download_bill(page, dl_dir, iso_date: str, out_path, title: str = "",
                  trace: Optional[list] = None, rows: int = 1, account: str = "",
                  only=(), period: str = "") -> bool:
    """Save the document dated `iso_date` of the kind its `title` names,
    the title discovery wrote, of the account `account` discovery chose in
    the picker, "" for a page of one account. A PDF link on the row is
    fetched from inside the page. Otherwise the row's own control is
    clicked, once it has passed the guard, and whichever the site produces
    is caught, a download event or a PDF response, in this tab or one it
    opens.

    `dl_dir` is where the attached browser saves a download, watched
    after every click. `rows` is how many rows of the page discovery found
    holding a document of this date and kind.

    `only` holds the last fours only_accounts names, empty for every
    account. A document of another account, or of none, is refused before
    the page is touched (#221). The picker has to show the document's
    account once its list is expanded, and again just before its link is
    fetched and before its control is pressed, or nothing is taken and the
    run stops, since a picker that moved by itself makes every next press
    suspect (#221). `period` is the time period discovery found the document
    in, a statement's year when a record has none. It is chosen in the
    time-period picker when there is one, and must still show at every
    account check before the PDF is taken. When the document is not in it
    any more, the run stops before anything is recorded for the document."""
    if only and account_tail(account) not in only:
        _refuse(trace, "the document account is not in the settings", iso_date)
        return False
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not goto_documents(page):
        log.info("could not open the documents page")
        return False
    shown, box, labels = _account_shown(page, account, iso_date, trace)
    if not shown:
        return False
    _shows_still(page, box, labels, account, iso_date, trace)
    expand_all(page)
    _shows_still(page, box, labels, account, iso_date, trace)
    proof = trace if trace is not None else []
    kind = kind_of_title(title)
    # A record belongs to the one view it was found in. The tab is made to show
    # that view before the row is looked for, and the row is matched only in
    # it. A record from before views were kept has no view, so it is looked for
    # in the view the tab shows, as it always was, then in its year, then in
    # Recent statements.
    candidates = [period] if period else (
        [""] + ([iso_date[:4], _RECENT] if kind == "statement" else []))
    legacy = not period
    el, label, period = None, "", ""
    queue, reloaded = list(candidates), False
    while queue:
        candidate = queue.pop(0)
        failed = False
        try:
            offered = _show_view(page, candidate, box, labels, account)
            pressed = offered is not None
            if candidate and legacy and not pressed:
                break                      # no picker, so no other view to look in
            if pressed:
                expand_all(page)
            _shows_still(page, box, labels, account, iso_date, trace,
                         candidate if pressed else "")
            _check_period_load(page)
            el, label = _control_for(page, iso_date, kind, proof, rows)
        except (PeriodNotRead, _playwright_error()) as exc:
            log.info("a statement period could not be shown: %s", type(exc).__name__)
            failed = True
        except pressing.Stop as exc:
            if _is_hard(exc):
                raise
            failed = True
        if failed:
            _close_quietly(page)
            if candidate and not reloaded:
                # Once, the Statements page is opened again the way the app opens
                # it at the start, and the same view is tried again.
                reloaded = True
                loaded = True
                try:
                    page.reload(wait_until="domcontentloaded")
                except Exception:
                    loaded = False      # where it got to is still read
                # Where the tab landed is read first. Another site stops the run,
                # a sign-in or timeout page is the session's end. The redirect
                # itself is not prevented.
                if not is_safe_url(page.url or ""):
                    raise _unsafe("the tab left Wells Fargo when the page was opened again")
                if looks_signed_out(page):
                    raise SessionEnded()
                if not loaded:
                    break
                page._wellsfargo_period_unread = False
                if not goto_documents(page):
                    if looks_signed_out(page):
                        raise SessionEnded()
                    break
                shown, box, labels = _account_shown(page, account, iso_date, trace)
                if not shown:
                    return False
                expand_all(page)
                queue.insert(0, candidate)
            continue
        if el is not None:
            period = candidate if pressed else ""
            break
        if not (proof and proof[-1].get("why") == _ABSENT):
            break
    if el is None:
        return False
    if not is_safe_control(label):
        log.info("refusing an unsafe control")
        return False

    try:
        href = el.get_attribute("href") or ""
    except Exception:
        href = ""
    if href and not href.lower().startswith(("javascript", "#")):
        from paperpull_core.urls import join as join_url
        target = join_url(page.url, href)
        # A link on the provider's own hosts is fetched through the session
        # first. A PDF answer is the document. Anything else means the link
        # is a page or a handoff, and the click below follows it.
        if is_safe_url(target):
            _shows_still(page, box, labels, account, iso_date, trace, period)
            body = _fetch_pdf(page, target, zip_ok=True)
            if body:
                shared_folder.write_bytes(out_path, body)
                return True
            if trace is not None:
                trace.append({"note": "the control's own link did not answer with a PDF",
                              "url": redact(target)[:160]})
    _shows_still(page, box, labels, account, iso_date, trace, period)
    saved = False
    try:
        with _StaysOnHost(page, document=True):
            saved = _catch_pdf(page, el, label, out_path, trace, dl_dir)
    except PeriodUnsafe:
        # The watch can stop the run after capture but before the record.
        if saved:
            shared_folder.remove_unkept(out_path, missing_ok=True)
        raise
    return saved


def _shows_still(page, box, labels, account: str, iso: str, trace: Optional[list],
                 period: str = "") -> None:
    """Stop, with nothing taken, unless the picker shows the document's
    account, strictly. A page of one account has no picker to read."""
    showed = _unproven(page, box, labels, account) if account else ""
    if showed:
        _refuse(trace, "the picker moved to another account", iso)
        raise _picker_moved(showed, "take the document")
    if period:
        try:
            now = _find_picker(page)
            same = now is not None and _period_shown(now) == period
        except PeriodNotRead:
            same = False
        if not same:
            _refuse(trace, "the statement time period changed", iso)
            raise _unsafe("the statement period changed before the document was taken")


# ---------------------------------------------------------------------------
# Diagnose. A survey a tester can attach to an issue. No screenshot, since a
# bank page shows names, numbers and balances. Digit runs are masked and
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
    r"^\s*((see|view|show)\s+)?(statements?(\s+(and|&)\s+documents)?|documents|"
    r"tax\s+documents|statement\s+history)\s*$", re.I)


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
    """What the signed-in documents area looks like, without downloading
    anything. Records each page, its headings and controls with the
    guard's verdict on each, and every JSON or PDF response wellsfargo.com sends
    while the page settles. Then follows, one at a time and back again,
    the few links whose text is a documents word. No screenshot."""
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
                _press_is_safe(link, page)
                with _StaysOnHost(page, document=True):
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
ALLOWED_HOSTS = {"wellsfargo.com"}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)
