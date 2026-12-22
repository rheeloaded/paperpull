"""ALL ziplyfiber.com selectors, URLs, and page behavior live here.

When Ziply Fiber changes its site, repair this file only.

STATUS: built 2026-10-30 from a signed-in survey of a real account, with
nothing pressed by the app.

SEEN SIGNED IN, 2026-10-30 (shapes only, no values kept):

  * My Account's Billing page, https://ziplyfiber.com/myaccount/billing,
    asks POST /myapi, a GraphQL endpoint, with an `authorization` header
    (and a `requestid`) the page adds. On load it asks billingDetails with
    the account number among its variables.
  * Past bills asks billStatements(isCurrentBill: false, accountNumber,
    billsRequired: 5); its answer lists statements of {status, date
    (YYYY-MM-DD), amount_due, id, url}. Asked with billsRequired 100 it
    lists the whole history (17 seen, 2025 to 2026).
  * A statement's url is /api/myacc/billinginvoice?invoiceId=<id>, which
    answers a plain GET with the bill: application/pdf, a body starting
    %PDF, the session's cookies and nothing else. The page's View PDF link
    adds a token the GET does not need.
  * So a run opens Billing by its address, takes the account number and
    the two headers off the page's own billingDetails request, asks
    billStatements (the page's own query, more bills) from inside the page,
    and fetches each statement's PDF the same way. Nothing is clicked. The
    header values stay in memory and are never written. The list is read
    once a run and kept in memory, and read again only for a bill not in
    it.

KNOWN CEILINGS (left as they are until a run shows otherwise)
  * One account. Every account the page asks billingDetails about on load
    is heard, and more than one stops the list. A bill is known by its
    account's last four digits and its invoice id, so a bill listed under
    another account than the one the page asks about stops the run once,
    naming the account to choose. How My Account switches between accounts
    has not been seen.
  * Billing has been seen to stall partway, asking the account API about
    half of what a full load asks and never about the account (#251). A
    load that asks about no account is followed by one more load of Billing
    by its address, and the page's own billStatements names the account
    too. Two silent loads stop the list as Billing that did not finish
    loading, never as signed in.
  * The empty list has not been seen. A list with no bills stops, until a
    real empty history has been seen.
  * 100 bills are asked for and 17 were seen. A list as long as was asked
    for stops, since there may be more. A server that gives fewer than
    were asked for and no more would be read as whole.
  * The answer's APIStatus has been seen as 200 with no message. Any other
    status, an error, or a message that does not say success stops the
    list, and a 401 or 403 there, or words that say the session ended,
    stop the run as signed out.
  * A bill's PDF answered with a 401, a 403, a redirect or a page has the
    list read again. A list refused too stops the run as signed out, a list
    that does not answer, holds no bill or reaches a page that stops
    answering stops it with the list unread, and a list that still reads
    fails that bill alone. What Ziply answers a bill it will not give has
    not been seen.

Sign-in, with any verification code, is the account holder's own, in the
browser.

SAFETY (an account that can pay, enroll and change service):
  This module is strictly READ-ONLY. It presses nothing, fills nothing and
  submits nothing, and the only query it asks is the page's own bill list.
  It must NEVER activate any control that pays, sets up or cancels autopay,
  turns paperless on or off, changes a plan, schedules a visit, returns
  equipment, or signs out. FORBIDDEN_CONTROL_RE is the guard; a control
  must ALSO match one of the anchored document actions
  (SAFE_DOC_CONTROL_RES), and the shared core guards are consulted every
  time.
"""
from __future__ import annotations

import logging
import json
import re
import sys
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from paperpull_core import shared_folder
from paperpull_core import intake, refused
from paperpull_core.characters import whole_json
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.redact import private_words, redact, set_private_words  # noqa: F401  (re-exported)
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import checked as _checked_date
from paperpull_core.dates import full_year as _full_year
from paperpull_core.words import Fixed
from paperpull_core.words import shape as _shape
from paperpull_core.words import words_for as _words_for

log = logging.getLogger("ziply_docs.site")


def _words():
    """This app's own words for paperpull_core.words."""
    return _words_for("Ziply Fiber", sys.modules[__name__])


# ---------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------
BASE = "https://ziplyfiber.com"
API_URL = BASE + "/myapi"
DOCUMENTS_PATH = "/myaccount/billing"
DOCUMENTS_URL = BASE + DOCUMENTS_PATH
# What discovery records as every bill's href; the invoice id is the
# record's document_id and the PDF address is built from it, checked.
DOWNLOAD_PATH = "/api/myacc/billinginvoice"
# Where discovery records a bill's list as, its source_url.
BILLING_URL = DOCUMENTS_URL
URLS = {
    "home": f"{BASE}/myaccount",
    "login": f"{BASE}/myaccount",
    "documents": DOCUMENTS_URL,
    "statements": DOCUMENTS_URL,
}

LOGIN_URL_MARKERS = ["/login", "/signin", "/sign-in", "/logout", "/auth/"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for an internet provider's account pages. Every
# stem anchored so "Bill" is not "billing plan" and "Download" is not "load".
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(\bpay\b|\bpaying\b|\bpayments?\b|\bpay\s*now\b|\bautopay\b|\bauto\s*-?\s*pay\b|\btext\s+to\s+pay\b|"
    r"\bguest\s+pay\b|\bbank|\barrangements?\b|\blevel\s+pay\b|\bbudget\s+billing\b|\bpricing\s+plans?\b|"
    r"\brate\s+plans?\b|\bbilling\s+plans?\b|\bchange\s+plan\b|\bpaperless\b|\benroll|\bunenroll|\bsign\s*up\b|"
    r"\bregist(er|ration)\b|\bstart\s+service\b|\bstop\s+service\b|\bmove\s+service\b|\bmove\s*-?\s*(in|out)\b|"
    r"\btransfer|\bnotifications?\b|\bsign\s*(out|off)\b|\blog\s*(out|off)\b|\blogout\b|\bletters?\b|"
    r"\bexcel\b|\bexport\b|\bcsv\b|\bhistory\b|\bextension\b|\bwallet\b|\bschedul(e|es|ed|ing)\b|\bdonat|"
    r"\bprograms?\b|\bprofile\b|\bsettings?\b|\bpreferences?\b|\bsave\b|\bsubmit\b|\bconfirm\b|\bcontinue\b|"
    r"\bdelet(e|es|ed|ing)\b|\bremov(e|es|ed|ing|al)\b|\bcancel\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\bchang(e|es|ed|ing)\b|\bmanage\b|\bturn\s+(on|off)\b|\bopt\s*-?\s*(in|out)\b|\bclose\b|\bupload\b|"
    r"\bemail\b|\bshare\b|\bchat\b|\bcontact\b|\brequest(s|ed|ing)?\b|\boutages?\b|\bbuy\b|\bsell\b|\border\b|"
    r"\bdeposit|\bwithdraw|\bagree\b|\baccept\b|\bauthori[sz]e\b|\bverify\b|\bpassword\b|\busername\b|"
    r"\bturn\s+off\b|\bupgrade\b|\breturn\s+equipment\b|\bvoice\b|\btrouble\s+ticket\b|"
    r"\brebalance\b|\bliquidate\b|\bdetails\b)", re.I)

# The links that lead to a bill, anchored whole, Billing's own "View PDF"
# and a "View Bill", "Download Bill" or "View Internet Bill", the name its
# rules give a bill, with nothing more. This app presses none of them. They
# are named here for the survey's verdicts.
SAFE_DOC_CONTROL_RES = (
    re.compile(r"^view\s+pdf$", re.I),
    re.compile(r"^(view|download)\s+(your\s+)?(detailed\s+)?(internet\s+)?bill(\s+\(?pdf\)?)?$", re.I),
)

BILL_CONTROL_RE = re.compile(r"^\s*view\s+pdf\s*$", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "7-digit", "two-factor",
    "two-step", "authenticator", "confirm your identity", "verify your identity",
    "we sent a code", "device approval", "approve this login",
    "are you a robot", "captcha", "let's verify", "check your email",
    "check your phone", "your session has expired", "log back in",
    "access denied",
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "temporarily unavailable", "http error 429", "unusual traffic",
]

# For Diagnose's counts only: the View PDF links the page draws.
BILL_ROW = "a[href*='/api/myacc/billinginvoice']"

FALLBACK = {
    "doc_row": BILL_ROW,
    "page_ready": "main",
}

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


# ---------------------------------------------------------------------------
# Session / safety
# ---------------------------------------------------------------------------

class SessionExpired(Exception):
    """ziplyfiber.com answered as a signed-out session, with its sign-in
    page, a redirect where a bill or the list was asked for, a 401 or 403,
    an answer from the account API that says the session ended, or a page
    where a bill's PDF was expected. The run stops for the account holder.
    A bill refused that way raises it only when the list, read again,
    refuses too (download_bill)."""


def looks_signed_out(page) -> bool:
    """The sign-in page by its address or a password field. A page whose
    address cannot be read raises, and is never called signed in."""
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
    Visible text only. A page that shows a bill row is not a challenge,
    whatever its text says further down."""
    try:
        if page.get_by_role("link", name=BILL_CONTROL_RE).count() > 0:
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
    """Deny by default: an unreadable label is refused, then this app's
    blocklist, then the shared core guards, and only then the anchored
    document actions."""
    name = re.sub(r"\s+", " ", name or "").strip()
    if not name:
        return False
    if FORBIDDEN_CONTROL_RE.search(name):
        return False
    if SETTINGS_CONTROL_RE.search(name) or AUTH_CONTROL_RE.search(name):
        return False
    return any(rx.match(name) for rx in SAFE_DOC_CONTROL_RES)


# ---------------------------------------------------------------------------
# Hosts. Exact, parsed, no subdomain wildcard, and a bill only from the one
# PDF address. The site and the account API its signed-in pages fetch from
# are one host (seen 2026-10-29). Analytics and cookie hosts are not allowed.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {"ziplyfiber.com"}
BILLS_ASKED = 100
# A statement's invoice id. On one account it is 4 to 12 digits, and on
# another it is capitals and digits (#251), 8 long on the one statement
# described, read here at 6 to 12. ASCII only, with no small letter, so no
# two ids differ only by case on a disk that ignores it, and no dash, dot,
# slash or space, since the id goes into the PDF address, the record's key
# and a file's name.
_INVOICE_ID = r"[0-9]{4,12}|[0-9A-Z]{6,12}"
INVOICE_ID_RE = re.compile(_INVOICE_ID)
# A bill's document_id, its account's last four digits and its invoice id.
BILL_ID_RE = re.compile(rf"bill-([0-9]{{4}})-({_INVOICE_ID})")
# The one key a bill's PDF address may carry besides invoiceId, seen on the
# account whose ids hold capitals (#251), and the value it may hold. A
# failure file writes a key's name in small letters, so the name is source
# in any case of its six ASCII letters (never by re.I, which would let a
# long s or a Kelvin sign through), and the page's own spelling is kept.
# The value was not seen, so it is held to letters, digits and the marks an
# address carries as they are, never %, +, &, #, /, = or a space.
SOURCE_KEY = "source"
SOURCE_NAME_RE = re.compile(r"[Ss][Oo][Uu][Rr][Cc][Ee]")
SOURCE_RE = re.compile(r"[A-Za-z0-9._~-]{1,64}")
_ISO_DAY_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_ACCOUNT_RE = re.compile(r"[0-9]{6,20}")
# How long Billing is given, once it has asked about one account, to ask
# about another, so a page showing two is heard as one that does.
ACCOUNTS_WAIT_MS = 2000
# How long Billing is given, each time it is loaded, to ask about its
# account, and how many times it is loaded. A load that stalls partway asks
# nothing, and the next one did (#251), so a silent Billing is loaded once
# more by its address before the list stops.
BILLING_WAIT_MS = 45000
BILLING_LOADS = 2
# The page's own requests that name the account, its billingDetails and its
# Past bills query.
_ACCOUNT_OPERATIONS = ("billingDetails", "billStatements")
# What an answer of the account API says when the session has ended.
_SIGNED_OUT_WORDS = ("unauthori", "unauthenticat", "not authenticated", "expired", "forbidden",
                     "invalid token", "jwt")
# A message beside a list that answered, which says it did.
_SUCCESS_RE = re.compile(r"(?:success(?:ful)?|ok)", re.I)
MAX_LIST_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 25 * 1024 * 1024
# The only request headers taken from the page's own call. The values live
# in memory for one run and are never written, logged or printed.
_CARRIED_HEADERS = ("authorization", "requestid")
# The page's own Past bills query, word for word, asked with more bills.
BILL_STATEMENTS_QUERY = (
    "query billStatements($isCurrentBill: Boolean, $accountNumber: String!, $billsRequired: Float) "
    "{ billStatements( isCurrentBill: $isCurrentBill accountNumber: $accountNumber "
    "billsRequired: $billsRequired ) { error APIStatus message billStatements "
    "{ status date amount_due id url __typename } __typename } }")


def is_safe_url(url: str) -> bool:
    """True only for an https URL on exactly ziplyfiber.com."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


def invoice_url(invoice_id: str, source: str = "", source_name: str = SOURCE_KEY) -> str:
    """A bill's own PDF address, with its source under the page's own
    spelling of its name when the list gave one, or "" when the id, the
    source or the name is not one."""
    if not INVOICE_ID_RE.fullmatch(invoice_id or ""):
        return ""
    if source and not (SOURCE_RE.fullmatch(source) and SOURCE_NAME_RE.fullmatch(source_name or "")):
        return ""
    url = f"{BASE}{DOWNLOAD_PATH}?invoiceId={invoice_id}"
    if source:
        url += f"&{source_name}={source}"
    return url if is_download_url(url) else ""


def _source_names(q: dict) -> list:
    """The names in a query that are source in some case."""
    return [k for k in q if SOURCE_NAME_RE.fullmatch(k)]


def is_download_url(url: str) -> bool:
    """True only for a bill's PDF address: this host, the invoice path, and
    a query that is exactly one invoiceId of the right shape, with at most
    one source beside it, every part written as name=value."""
    if not is_safe_url(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if "%" in parts.query or "+" in parts.query:
        # Neither an id nor a source is ever escaped, so one written escaped
        # is not this app's own address.
        return False
    if any(part.count("=") != 1 for part in parts.query.split("&")):
        return False
    q = parse_qs(parts.query, keep_blank_values=True)
    names = _source_names(q)
    if len(names) > 1 or any(not (len(q[n]) == 1 and SOURCE_RE.fullmatch(q[n][0])) for n in names):
        return False
    return (parts.netloc == "ziplyfiber.com" and parts.path == DOWNLOAD_PATH and not parts.fragment
            and set(q) == {"invoiceId", *names} and len(q["invoiceId"]) == 1
            and bool(INVOICE_ID_RE.fullmatch(q["invoiceId"][0])))


def _own_writings(invoice_id: str, source: str, source_name: str) -> tuple:
    """Every way this app takes a bill's own PDF address to be written, the
    source after or before the id, or () when the parts are not one."""
    own = invoice_url(invoice_id, source, source_name)
    if not own:
        return ()
    if not source:
        return (own,)
    return (own, f"{BASE}{DOWNLOAD_PATH}?{source_name}={source}&invoiceId={invoice_id}")


def listed_source(url, invoice_id: str):
    """The source a statement's address carries, as (name, value), ("", "")
    when it carries none, or None when the address is not that bill's own
    PDF. The address must be written as this app writes it, with the source
    after or before the id, so an escape, a fragment or another key is
    never taken."""
    url = str(url or "")
    if url and url == invoice_url(invoice_id):
        return ("", "")
    try:
        q = parse_qs(urlsplit(url).query, keep_blank_values=True)
    except ValueError:
        return None
    names = _source_names(q)
    if len(names) != 1 or len(q[names[0]]) != 1 or not q[names[0]][0]:
        return None
    name, source = names[0], q[names[0]][0]
    return (name, source) if url in _own_writings(invoice_id, source, name) else None


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "doc"
    document_id: str = ""
    # The source the bill's PDF address carries, "" for none, and the
    # page's spelling of its name (#251). In memory for the run only, never
    # recorded.
    source: str = ""
    source_name: str = SOURCE_KEY


# Words a failure file keeps as they are, lowercase letters and spaces
# (paperpull_core.failure._STEP_RE).
_PLAIN_WORDS_RE = re.compile(r"[a-z][a-z ]{2,60}")


class ListStopped(Exception):
    """The list has a part this could not read, so what was read is not all
    of it. `docs` holds what was read before it stopped. `facts` says which
    check stopped it, in this app's own words, with yes or no facts and
    counts only and nothing from the page, for the failure file (#251).
    A stop whose words are plain names its check by them."""

    def __init__(self, why: str, docs=None, facts=None):
        super().__init__(why)
        self.docs = list(docs or [])
        # Every key and word here is this module's own, so a file shaped
        # from them keeps them as written (words.Fixed).
        self.facts = {Fixed(k): Fixed(v) if isinstance(v, str) else v for k, v in (facts or {}).items()}
        plain = str(why).lower()
        if "check" not in self.facts and _PLAIN_WORDS_RE.fullmatch(plain):
            self.facts[Fixed("check")] = Fixed(plain)


class SeveralAccounts(ListStopped):
    """Billing asked about more than one account, and this app reads one."""

    def __init__(self, count: int):
        super().__init__(f"Billing asked about {count} accounts, and this app reads one", None,
                         {"check": "more than one account", "accounts": count})
        self.count = count


class BillingStalled(ListStopped):
    """Billing was loaded and loaded again, and neither load asked about
    its account. Not a sign-out, which the sign-in page or a password field
    shows, and never taken as signed in. `facts` holds how many loads there
    were, how many account API queries were heard and whether two of the
    page's own were among them, counts and yes or no only (#251)."""

    def __init__(self, loads: int, queries: int, contact: bool, statements: bool):
        super().__init__(f"Billing did not finish loading in {loads} loads", None, {
            "check": "billing did not finish loading", "times loaded": loads, "api requests seen": queries,
            "customer contact seen": bool(contact), "bill statements seen": bool(statements)})


class OtherAccountShown(Exception):
    """Billing asks about another account than the one a bill was listed
    under. Every bill of that account would meet the same, so the run stops
    once, naming the last four digits of the account it wants."""

    def __init__(self, wanted: str, shown: str):
        super().__init__(f"Billing shows the account ending {shown}, and the bill is of the one ending {wanted}")
        self.wanted, self.shown = wanted, shown


@dataclass
class _Session:
    account: str
    headers: dict


def _api_body(method: str, url: str, post_data: Optional[str]) -> Optional[dict]:
    """The JSON body of a POST of the page's own to /myapi, else None."""
    if (method or "").upper() != "POST" or url != API_URL:
        return None
    try:
        body = whole_json(json.loads(post_data or ""))
    except (TypeError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _account_request(method: str, url: str, post_data: Optional[str]) -> str:
    """The account number a request of the page's own carries, when it is
    the billingDetails query or the Past bills query (billStatements) to
    /myapi, else "". The Past bills query names it as a string."""
    body = _api_body(method, url, post_data)
    op = body.get("operationName") if body else None
    if op not in _ACCOUNT_OPERATIONS or not isinstance(body.get("variables"), dict):
        return ""
    raw = body["variables"].get("accountNumber")
    if op == "billStatements" and not isinstance(raw, str):
        return ""
    account = str(raw or "")
    return account if _ACCOUNT_RE.fullmatch(account) else ""


def _settled_here(page) -> bool:
    url = page.url or ""
    try:
        return is_safe_url(url) and urlsplit(url).path.rstrip("/") == DOCUMENTS_PATH
    except ValueError:
        return False


def _open(page, timeout_ms: Optional[int] = None) -> _Session:
    """Open Billing by its address and take the account number and the
    authorization the page's own billingDetails or billStatements query
    carries. Every account the page asks about is heard, and more than one
    raises SeveralAccounts. A load that asks about no account in
    `timeout_ms` (BILLING_WAIT_MS) and does not show the sign-in page is
    followed by one more load of Billing by its address (#251). Raises
    SessionExpired when the site shows its sign-in page, and BillingStalled
    when no load asks. Nothing is pressed."""
    wait_ms = BILLING_WAIT_MS if timeout_ms is None else timeout_ms
    got = []
    # What was heard of the account API, as a count and yes or no only.
    heard = {"queries": 0, "customerContact": False, "billStatements": False}

    def seen(req):
        try:
            method, url = req.method, req.url
            if (method or "").upper() != "POST" or url != API_URL:
                return
            heard["queries"] += 1
            data = req.post_data
            op = (_api_body(method, url, data) or {}).get("operationName")
            if op in ("customerContact", "billStatements"):
                heard[op] = True
            if len(got) < 20 and _account_request(method, url, data):
                got.append(req)
        except Exception:
            pass

    loads = 0
    gone = None
    page.on("request", seen)
    try:
        try:
            while not got and loads < BILLING_LOADS:
                # A sign-in page is not loaded past, it is the answer, and
                # neither is a security or throttling check, which loading
                # again could only make worse.
                if loads and (looks_signed_out(page) or detect_security_challenge(page)):
                    break
                loads += 1
                try:
                    page.goto(DOCUMENTS_URL, wait_until="domcontentloaded", timeout=60000)
                except Exception as e:
                    log.info("opening Billing failed (%s)", type(e).__name__)
                waited = 0
                while not got and waited < wait_ms:
                    page.wait_for_timeout(250)
                    waited += 250
                if not got and loads < BILLING_LOADS:
                    log.info("Billing asked about no account, so it is loaded once more")
            # A page that shows a second account asks about it soon after
            # the first, so it is given a moment more to be heard.
            waited = 0
            while got and waited < ACCOUNTS_WAIT_MS:
                page.wait_for_timeout(250)
                waited += 250
        except Exception as e:
            # The page stopped answering while it was waited for, closed
            # among the ways. Never a session.
            gone = e
    finally:
        try:
            page.remove_listener("request", seen)
        except Exception:
            pass
    if looks_signed_out(page):
        raise SessionExpired("ziplyfiber.com showed its sign-in page")
    if gone is not None:
        raise ListStopped(f"Billing stopped answering while it was waited for ({type(gone).__name__})", None,
                          {"check": "the billing page stopped answering", "error": type(gone).__name__.lower(),
                           "times loaded": loads})
    if not got:
        raise BillingStalled(loads, heard["queries"], heard["customerContact"], heard["billStatements"])
    if not _settled_here(page):
        raise ListStopped("Billing settled off its own address")
    accounts = sorted({_account_request(r.method, r.url, r.post_data) for r in got})
    _keep_private(accounts)
    if len(accounts) != 1:
        raise SeveralAccounts(len(accounts))
    # The headers of the first account request heard that carries the
    # authorization, since the page's billStatements may be heard before its
    # billingDetails and need not carry it.
    headers = {}
    for req in got:
        try:
            carried = {k: v for k, v in req.all_headers().items() if k.lower() in _CARRIED_HEADERS and v}
        except Exception as e:
            raise ListStopped(f"the page's own request could not be read ({type(e).__name__})", None,
                              {"check": "the page account request could not be read",
                               "error": type(e).__name__.lower()})
        if carried.get("authorization"):
            headers = carried
            break
    if not headers.get("authorization"):
        raise ListStopped("the page's own account request carried no authorization", None,
                          {"check": "the page account request carried no authorization"})
    return _Session(account=accounts[0], headers=headers)


def _keep_private(words) -> None:
    parts = {str(w) for w in words or [] if w and len(str(w)) >= 4}
    if parts - set(private_words()):
        set_private_words(private_words() + sorted(parts - set(private_words())))


_ASK_JS = r"""async ([url, headers, body]) => {
  let r;
  try {
    r = await fetch(url, {method: 'POST', credentials: 'include', redirect: 'manual',
                          headers: Object.assign({'content-type': 'application/json'}, headers),
                          body: JSON.stringify(body)});
  } catch (e) { return {status: 0, failed: true}; }
  if (r.type === 'opaqueredirect' || r.redirected) return {status: r.status, redirected: true};
  let data = null;
  try { data = await ppJson(r); } catch (e) { if (ppRefused(e)) throw e; data = null; }
  return {status: r.status, data: data};
}"""


def _ask_statements(page, session: _Session) -> dict:
    body = {"operationName": "billStatements", "query": BILL_STATEMENTS_QUERY,
            "variables": {"billsRequired": BILLS_ASKED, "isCurrentBill": False,
                          "accountNumber": session.account}}
    try:
        got = intake.evaluate(page, _ASK_JS, [API_URL, session.headers, body], limit=MAX_LIST_BYTES) or {}
    except intake.TooLarge:
        raise ListStopped("the bill list is larger than any history", None,
                          {"check": "the bill list is over the size limit"})
    except Exception as e:
        # The page went away under the script, a sign-out among the ways.
        if looks_signed_out(page):
            raise SessionExpired("ziplyfiber.com showed its sign-in page")
        raise ListStopped(f"the bill list could not be asked ({type(e).__name__})", None,
                          {"check": "the bill list could not be asked", "error": type(e).__name__.lower()})
    if got.get("redirected") or got.get("status") in (401, 403):
        raise SessionExpired("the account API refused the session")
    if got.get("status") != 200 or not isinstance(got.get("data"), dict):
        status = got.get("status")
        raise ListStopped(f"the bill list was answered with {status}", None, {
            "check": "the bill list was not answered with a list",
            "status": status if isinstance(status, int) and not isinstance(status, bool) else 0})
    return got["data"]


def bill_day(text) -> Optional[str]:
    m = _ISO_DAY_RE.fullmatch(str(text or "").strip())
    if not m:
        return None
    try:
        return _date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def _says_signed_out(value) -> bool:
    text = (value if isinstance(value, str) else json.dumps(value, default=str)).lower()
    return any(w in text for w in _SIGNED_OUT_WORDS)


# The checks one statement of the list is held to, in words a failure file
# keeps.
NOT_AN_OBJECT = "a statement that is not an object"
UNREADABLE_ID = "a statement id this cannot read"
NOT_ITS_PDF = "a statement address that is not its own pdf"
NOT_A_DAY = "a statement date that is not a calendar date"
ONE_ID_TWICE = "two statements with one id"
_YEAR_FIRST_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WITH_TIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]")
_MONTH_FIRST_RE = re.compile(r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4}")


# How many of a PDF address's other key names a stop carries. The count
# beside them says how many there were in all.
_NAMES_KEPT = 12


def _source_shape(q: dict) -> dict:
    """Whether an address carries a source, whether its name has capitals,
    and which kinds of character its one value holds, and its length, never
    the value (#251). No source, or more than one, holds none of them."""
    names = _source_names(q)
    got = q.get(names[0]) if len(names) == 1 else []
    value = got[0] if len(got) == 1 else ""
    return {Fixed("address has a source"): bool(names),
            Fixed("source name has letters not small"): len(names) == 1 and any(c.isupper() for c in names[0]),
            Fixed("source value length"): len(value),
            Fixed("source value has letters"): any(c.isalpha() for c in value),
            Fixed("source value has letters not small"): any(c.isupper() for c in value),
            Fixed("source value has small letters"): any(c.islower() for c in value),
            Fixed("source value is a number"): value.isascii() and value.isdigit(),
            Fixed("source value has other"): any(not (c.isascii() and c.isalnum()) for c in value)}


def _id_shape(value) -> dict:
    """Which kinds of character an id holds, yes or no each, never the id.
    An id that is neither text nor a number holds none of them."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        inv = ""
    else:
        inv = str(value)
    # In words already on the core list, so the file reads them plainly.
    # A capital is a letter not small, a dash a minus, an underscore an
    # under line.
    return {Fixed("id has letters"): any(c.isalpha() for c in inv),
            Fixed("id has letters not small"): any(c.isupper() for c in inv),
            Fixed("id has small letters"): any(c.islower() for c in inv),
            Fixed("id has a minus"): "-" in inv,
            Fixed("id has an under line"): "_" in inv}


def _key_names(q: dict, inv: str) -> dict:
    """The names of a PDF address's query keys besides invoiceId, each as
    the core word list writes it, so a name off the list leaves as its
    shape. A name that holds the id or a private word is shaped letter for
    letter whatever the list says. Each shape counts the names written as
    it, in a stable order, never a value. A blank name is left out."""
    hidden = {w.lower() for w in [inv] + list(private_words()) if w}
    got = {}
    for name in q:
        if not name or name == "invoiceId":
            continue
        if any(h in name.lower() for h in hidden):
            shaped = "".join("9" if c.isdigit() else "a" if c.isalpha() else "_" for c in name)
        else:
            shaped = _shape(name, _words())
        key = re.sub(r"[^a-z0-9]+", "_", shaped.lower())[:40] or "_"
        got[key] = got.get(key, 0) + 1
    return {k: got[k] for k in sorted(got)[:_NAMES_KEPT]}


def statement_facts(row, check: str, at: int, of: int) -> dict:
    """What one statement the list stopped on looks like, as yes or no and
    counts only, never its id, address, date or amount. `at` is its place
    in the list from 1, `of` the list's length. "address written otherwise"
    is an address whose parts are all right that still is not written as
    the bill's own PDF address, a fragment or an escape say. Every key is
    words a failure file keeps as they are (test_every_fact_and_check_comes_back_whole).

    "shape" says which kinds of character the id holds and how many other
    keys the PDF address carries, with their names masked by the word list
    (#251). It is one key, since a failure file keeps 20 keys of a dict."""
    facts = {"check": check, "statement": at, "statements": of}
    if not isinstance(row, dict):
        return facts
    inv = str(row.get("id") if row.get("id") is not None else "")
    digits = inv.isascii() and inv.isdigit()
    url = str(row.get("url") or "")
    try:
        parts = urlsplit(url)
        q = parse_qs(parts.query, keep_blank_values=True)
    except ValueError:
        parts, q = None, {}
    day = str(row.get("date") or "")
    facts.update({
        "has id": bool(inv), "id is a number": digits, "id length": len(inv),
        "has address": bool(url),
        "address is relative": url.startswith("/") and not url.startswith("//"),
        "address is https": bool(parts) and parts.scheme == "https",
        "address on this host": bool(parts) and parts.netloc == "ziplyfiber.com",
        "address is the invoice path": bool(parts) and parts.path == DOWNLOAD_PATH,
        "address query is only the invoice": set(q) == {"invoiceId"},
        "address names this id": bool(inv) and q.get("invoiceId") == [inv],
        "has date": bool(day), "date is year first": bool(_YEAR_FIRST_RE.match(day)),
        "date has a time": bool(_WITH_TIME_RE.match(day)),
        "date is month first": bool(_MONTH_FIRST_RE.match(day)),
    })
    # With a source, the address is written otherwise when its one source is
    # of a form this reads and the address is still none of the writings
    # this app takes, a trailing & or the source escaped say.
    names = _source_names(q)
    one = q.get(names[0]) if len(names) == 1 else None
    writings = (_own_writings(inv, one[0], names[0]) if one and len(one) == 1 and one[0]
                else () if names else _own_writings(inv, "", SOURCE_KEY))
    facts["address written otherwise"] = bool(
        parts and parts.scheme == "https" and parts.netloc == "ziplyfiber.com"
        and parts.path == DOWNLOAD_PATH and facts["address names this id"]
        and set(q) == {"invoiceId", *names} and writings and url not in writings)
    # The names come from the page, so they stay plain strings, never
    # Fixed, and every file shapes them again on the way out.
    names = _key_names(q, inv)
    shape = _id_shape(row.get("id"))
    shape[Fixed("other address keys")] = len({n for n in q if n and n != "invoiceId"})
    shape[Fixed("other address key names")] = names
    shape.update(_source_shape(q))
    facts["shape"] = shape
    return facts


def _row_stop(why: str, check: str, row, at: int, of: int, docs) -> ListStopped:
    """The stop for one statement, with its facts. Facts that cannot be
    taken leave the check alone, never another error in the stop's place."""
    try:
        facts = statement_facts(row, check, at, of)
    except Exception:
        facts = {"check": check, "statement": at, "statements": of}
    return ListStopped(why, docs, facts)


def bills_of(answer, account: str) -> List[RawDoc]:
    """RawDocs from a billStatements answer for `account`, one per
    statement, known by the account's last four digits and its invoice id
    and dated by its date. An answer with errors, an error or a status
    other than 200 or a message that does not say success in its block, a
    list with no bills, a statement whose id is not one, whose URL is not
    that id's PDF, whose date is not a calendar date, one id twice, or a
    list as long as was asked for (there may be more) stops the list,
    carrying what was read before it. A 401 or 403 in the block, or words
    that say the session ended, raise SessionExpired."""
    if not _ACCOUNT_RE.fullmatch(account or ""):
        raise ListStopped("the bill list names no account number")
    last4 = account[-4:]
    if not isinstance(answer, dict):
        raise ListStopped("the bill list answer is not an object")
    if answer.get("errors"):
        if _says_signed_out(answer.get("errors")):
            raise SessionExpired("the account API said the session has ended")
        raise ListStopped("the account API answered the bill list with errors")
    data = answer.get("data")
    block = data.get("billStatements") if isinstance(data, dict) else None
    if not isinstance(block, dict):
        raise ListStopped("the account API answered with no bill list")
    status, said = block.get("APIStatus"), block.get("message")
    if str(status) in ("401", "403") or (block.get("error") and _says_signed_out(said)):
        raise SessionExpired("the account API said the session has ended")
    if block.get("error"):
        raise ListStopped("the account API answered the bill list with an error")
    if str(status) != "200":
        shown = status if isinstance(status, int) and not isinstance(status, bool) else "that is not one"
        raise ListStopped(f"the account API answered the bill list with status {shown}", None, {
            "check": "the account api answered another status",
            "status": shown if isinstance(shown, int) else 0})
    if said not in (None, "") and not (isinstance(said, str) and _SUCCESS_RE.fullmatch(said.strip())):
        raise ListStopped("the account API answered the bill list with a message")
    rows = block.get("billStatements")
    if not isinstance(rows, list):
        raise ListStopped("the bill list holds no statements")
    if not rows:
        raise ListStopped("the bill list holds no bills, and a history with none has not been seen", None,
                          {"check": "a list with no bills"})
    docs: List[RawDoc] = []
    ids = set()
    for at, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            raise _row_stop("a statement is not an object", NOT_AN_OBJECT, r, at, len(rows), docs)
        inv = str(r.get("id") or "")
        if not INVOICE_ID_RE.fullmatch(inv):
            raise _row_stop("a statement's id is not one this can read", UNREADABLE_ID, r, at, len(rows), docs)
        listed = listed_source(r.get("url"), inv)
        if listed is None:
            raise _row_stop("a statement's address is not its own PDF", NOT_ITS_PDF, r, at, len(rows), docs)
        iso = bill_day(r.get("date"))
        if not iso:
            raise _row_stop("a statement's date is not a calendar date", NOT_A_DAY, r, at, len(rows), docs)
        if inv in ids:
            raise _row_stop("two statements carry one id", ONE_ID_TWICE, r, at, len(rows), docs)
        ids.add(inv)
        title = f"Ziply Fiber Bill {iso}"
        docs.append(RawDoc(title=title, account=f"XXXX-{last4}", date_text=iso, href=DOWNLOAD_PATH,
                           text=title, row_index=len(docs), kind="statement",
                           document_id=f"bill-{last4}-{inv}", source=listed[1],
                           source_name=listed[0] or SOURCE_KEY))
    if len(rows) >= BILLS_ASKED:
        raise ListStopped(f"the bill list holds all {BILLS_ASKED} asked for, so there may be more", docs,
                          {"check": "the list holds as many as were asked for", "statements": len(rows)})
    return docs


# Why Billing last did not open by goto_documents, the stop itself, kept
# for open_stop and never written to any file.
_last_open_stop = None


def goto_documents(page) -> bool:
    """Open Billing and take its account. False when it showed the sign-in
    page, settled elsewhere, or never asked. Why it did not open is kept for
    open_stop."""
    global _last_open_stop
    _last_open_stop = None
    try:
        _open(page)
        return True
    except (SessionExpired, ListStopped) as e:
        _last_open_stop = e
        log.info("Billing did not open: %s", type(e).__name__)
        return False


def open_stop():
    """The stop the last goto_documents ended on, or None."""
    return _last_open_stop


def bill_list_opens(page) -> bool:
    """Whether the bill list could be read whole, which only a signed-in
    page allows."""
    try:
        collect_download_docs(page)
        return True
    except (SessionExpired, ListStopped) as e:
        log.info("the bill list could not be read: %s", type(e).__name__)
        return False


def scroll_full_page(page, rounds: int = 8, delay_ms: int = 600) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(delay_ms)
    except Exception:
        pass


def expand_all(page) -> None:
    """Nothing to press: the bill list is asked for whole."""
    return None


# The list as this run last read it, with the session it was read with, so
# each bill is not a fresh reading of the whole list. In memory for the run
# only.
_RUN: dict = {}


def _read(page) -> List[RawDoc]:
    _RUN.clear()
    session = _open(page)
    bills = bills_of(_ask_statements(page, session), session.account)
    _RUN.update(session=session, bills=bills)
    return bills


def collect_download_docs(page) -> List[RawDoc]:
    """Every bill Ziply lists, kept for this run's downloads. Nothing is
    pressed. A list that cannot be read whole raises ListStopped holding
    what was read, and a signed-out session raises SessionExpired."""
    return _read(page)


_PDF_JS = r"""async ([url, limit]) => {
  let r;
  try { r = await fetch(url, {credentials: 'include', redirect: 'manual'}); }
  catch (e) { return {status: 0, failed: true}; }
  if (r.type === 'opaqueredirect' || r.redirected) return {status: r.status, redirected: true};
  const type = r.headers.get('content-type') || '';
  if (r.status !== 200) return {status: r.status, type: type};
  const buf = await ppRead(r);
  if (buf.length > limit) return {status: r.status, type: type, too_big: true};
  let s = '';
  for (let i = 0; i < buf.length; i += 0x8000) {
    s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  }
  return {status: r.status, type: type, b64: btoa(s)};
}"""


def _fetch(page, invoice_id: str, out_path: Path, trace: Optional[list], source: str = "",
           source_name: str = SOURCE_KEY) -> bool:
    """GET the bill's PDF address from inside the signed-in page, the way
    its View PDF link opens it, and keep the body only when it is a PDF. A
    401, a 403, a redirect or a page where the PDF should be raises
    SessionExpired, which download_bill weighs against the list read again.
    Any other answer that is not a PDF fails this bill alone."""
    url = invoice_url(invoice_id, source, source_name)
    if not url:
        return False
    try:
        got = intake.evaluate(page, _PDF_JS, [url, MAX_PDF_BYTES], limit=MAX_PDF_BYTES) or {}
    except intake.TooLarge:
        return False
    except Exception as e:
        log.info("fetching the bill failed (%s)", type(e).__name__)
        if trace is not None:
            trace.append({"note": "fetch failed", "error": type(e).__name__})
        return False
    ctype = str(got.get("type") or "").split(";", 1)[0].strip().lower()
    if trace is not None:
        trace.append({"note": "fetched", "host": "ziplyfiber.com", "status": got.get("status"), "type": ctype[:30]})
    if got.get("redirected") or got.get("status") in (401, 403):
        raise SessionExpired("ziplyfiber.com refused the bill")
    if got.get("status") != 200 or not got.get("b64"):
        return False
    try:
        data = intake.decode(got["b64"], validate=True, limit=MAX_PDF_BYTES)
    except Exception:
        return False
    if data[:5] != b"%PDF-":
        # The PDF is asked with the session's cookies alone, so a page in
        # its place reads as the sign-in page, until download_bill has read
        # the list again. A JSON answer is about this one bill, which fails
        # alone and is tried again on the next run.
        if data.lstrip()[:1] == b"<":
            raise SessionExpired("ziplyfiber.com answered a bill with a sign-in page")
        if trace is not None:
            trace.append({"note": "the answer is not a PDF"})
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shared_folder.write_bytes(out_path, data)
    return True


def download_bill(page, dl_dir, iso_date: str, out_path, title: str = "",
                  trace: Optional[list] = None, href: str = "",
                  document_id: str = "") -> bool:
    """Save the bill discovery recorded as `document_id`, its account's last
    four digits and its invoice id, dated `iso_date`. The list this run read
    is used when there is one, and it is read again when there is none or
    the bill is not in it. The bill is fetched only when exactly one
    statement there carries that id and date. A list for another account
    than the one the bill was recorded under raises OtherAccountShown, with
    no reread, since the account shown is the person's choice on the site.
    `dl_dir` is unused. Nothing is pressed. SessionExpired from reading the
    list propagates to the run, and so does ListStopped when the list cannot
    be read again, since every bill after this one would read the same list.

    A bill's PDF answered with a 401, a 403, a redirect or a page has the
    list read again, with the same call that proves a session. A session
    that has ended is refused the list too, and its SessionExpired stops the
    run there. A list that does not answer, holds no bill, or reaches a
    page that stops answering raises ListStopped, which stops the run with
    the list unread, since it says neither (refused.list_again). A list that
    still reads leaves the refusal this bill's own, so it fails alone,
    since a stop here would stop every run at this bill for good. The bill
    is not asked for a second time."""
    out_path = Path(out_path)
    m = BILL_ID_RE.fullmatch((document_id or "").strip())
    if href != DOWNLOAD_PATH or not m:
        log.info("no bill was recorded for this document")
        if trace is not None:
            trace.append({"note": "no recorded bill"})
        return False
    last4, inv = m.group(1), m.group(2)
    found: List[RawDoc] = []
    for fresh in ((False, True) if _RUN else (True,)):
        if fresh:
            _read(page)
        session, bills = _RUN["session"], _RUN["bills"]
        if session.account[-4:] != last4:
            raise OtherAccountShown(last4, session.account[-4:])
        found = [d for d in bills if d.document_id == m.group(0) and d.date_text == (iso_date or "")]
        if len(found) == 1:
            try:
                return _fetch(page, inv, out_path, trace, found[0].source, found[0].source_name)
            except SessionExpired:
                # A refusal may be the session ending or this one bill. The
                # list is read again, and a session that ended shows there
                # and stops the run. A list that does not answer, or holds
                # no bill, stops it with the list unread, since that says
                # neither (refused.list_again). One that still reads leaves
                # this bill failed, so it never stops every later run at the
                # same bill.
                refused.list_again(lambda: _read(page), SessionExpired, ListStopped)
                shown = _RUN["session"].account[-4:]
                if shown != last4:
                    raise OtherAccountShown(last4, shown)
                log.info("the bill dated %s was refused while the list still reads", iso_date)
                if trace is not None:
                    trace.append({"note": "refused, the list still reads"})
                return False
    log.info("%d statements match the recorded id and date %s, none taken", len(found), iso_date)
    if trace is not None:
        trace.append({"note": "no single statement matches the record", "matches": len(found)})
    return False


# ---------------------------------------------------------------------------
# Diagnose. Loose, redacted scrape and a survey of the signed-in page.
# No screenshot.
# ---------------------------------------------------------------------------
_ROW_JS = r"""() => {
  const out = [];
  for (const tr of document.querySelectorAll('table tr, [role=row]')) {
    const txt = (tr.innerText || '').trim();
    if (!txt) continue;
    const link = tr.querySelector("a[href]");
    out.push({text: txt.slice(0, 200), href: link ? link.getAttribute('href') : ''});
  }
  return out.slice(0, 200);
}"""

SURVEY_LINK_RE = re.compile(r"^\s*(billing\s+history|view\s+bill\s+history)\s*$", re.I)


def collect_documents(page) -> List[RawDoc]:
    """Loose row scrape used only by --diagnose, digits masked."""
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


def survey(page, dwell_ms: int = 4000, max_follow: int = 0) -> dict:
    """What the signed-in page looks like, without downloading anything.
    Records the page's headings and controls with the guard's verdict.
    Follows nothing and listens to nothing, since this app presses no
    control at all and a survey is not a reason to start. No screenshot."""
    report = {"pages": []}
    page.wait_for_timeout(dwell_ms)
    report["pages"].append(_page_summary(page))
    return report
