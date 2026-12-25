"""ALL paypal.com selectors, URLs, and page behavior live here.

When PayPal changes its site, repair this file only.

STATUS: mapped 2026-09-25 against a signed-in personal account and
verified end to end (list, PDF).

HOW THE SITE WORKS
  Statements & Taxes is a React app under /myaccount/statements. Its
  "All transactions" tab (/myaccount/statements/monthly) lists a monthly
  statement for each of the past three years. The page gets that list from
  its own JSON endpoint and each Download asks another for the PDF. This
  app makes the same two requests from inside the signed-in page, so the
  session never leaves the browser and nothing on the page is clicked.

    list      GET /myaccount/statements/api/statements
              -> data.statements[] of {year, details[] of {month "August",
                 date "20260801", title, monthNumber, year}}
    pdf       GET /myaccount/statements/api/statements/download
                  ?monthList=20260801&reportType=standard
              -> application/pdf, attachment, the statement itself.

  The page's own code builds exactly that address (monthList is the
  month's date, reportType "standard"). IDENTITY is the month.

NOT COVERED
  Tax forms (1099-K, 1099-INT, 1099-MISC, crypto) sit on the Tax documents
  tab, fed by /myaccount/statements/api/tax-documents. The account this was
  built on had none, so their download was never seen and is not built.
  Custom date-range statements are a request PayPal prepares, and are
  never submitted. Statements older than three years are not online.

  PayPal's own page for a page it cannot load for now, seen in German on a
  personal account (#284), raises PageUnavailable, and the run stops once,
  says to open the statements by hand and writes a failure file. When the
  list answered that it is absent, the reports page is read first, and
  only statements found there carry the run past that page.

  Landing on any other PayPal page that is not a sign-in page or a
  security check raises SentElsewhere, and the run stops once and names the
  page. It used to call the page a sign-in page and load the statements
  address four times.

BUSINESS ACCOUNTS
  Asked for the statements address, PayPal sends a business account to its
  settings page, /businessmanage/account/accountAccess (#61). Its
  statements are under Activity, All Reports and then Statements, at
  /reports/accountStatements, which this app loads by its address. See the
  business section below for what one tester's recording showed of that
  page and what it did not.

SAFETY (this account moves money):
  Strictly READ-ONLY. For a personal account this module makes the two
  requests above and nothing else, and it clicks nothing. For a business
  account it loads the statements page, reads the answer the page itself
  gets for its list, and presses only a statement row's own Download
  control, read twice and passed by is_safe_control, and the list's own
  pagination controls. It never asks for the list itself, never requests,
  creates or schedules a report or a statement, and a CSV or any other
  kind of file is never pressed for. It never sends or requests money,
  transfers a balance, applies for credit, saves an offer, donates, or
  edits any setting. FORBIDDEN_CONTROL_RE and SAFE_DOC_CONTROL_RE are kept
  so the repo-wide guard tests cover this app the same as every other, and
  --diagnose uses them to grade the page's controls.
"""
from __future__ import annotations

import calendar
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import unquote, urlparse

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core import blob_capture
from paperpull_core import capture
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.controls import control_labels, is_next_control, read_plain_press
from paperpull_core.delivery import DOWNLOAD, DocumentRequest
from paperpull_core.identity import Identity, date_variants, on_its_own, period_variants
from paperpull_core.identity import month_on_its_own

# Everything on its way into a diagnostic file goes through here. It
# lives in core because seventeen apps each had their own copy and
# they drifted into three different versions.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.api_census import shape_of as _shape
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import checked as _checked_date
from paperpull_core.characters import whole_json

log = logging.getLogger("paypal_docs.site")

try:
    from playwright.sync_api import Error as PlaywrightError
except Exception:  # pragma: no cover, Playwright is always installed with the app
    class PlaywrightError(Exception):
        """Stands in when Playwright cannot be imported."""

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = {"paypal.com"}

BASE = "https://www.paypal.com"
STATEMENTS_PAGE = BASE + "/myaccount/statements/monthly"
LIST_API = BASE + "/myaccount/statements/api/statements"
DOWNLOAD_PATH = "/myaccount/statements/api/statements/download"
REPORT_TYPE = "standard"
# The answers that say a list is not there at all, as against one that failed.
LIST_ABSENT_STATUSES = (404, 410)
BILLING_URL = STATEMENTS_PAGE  # the orchestrator records it as each document's source
URLS = {
    "home": BASE + "/myaccount/summary",
    "login": BASE + "/signin",
    "documents": STATEMENTS_PAGE,
    "statements": STATEMENTS_PAGE,
}

LOGIN_URL_MARKERS = ["/signin", "/signout", "/login", "/authflow", "/checkpoint",
                     "/stepup", "/challenge"]

# Where PayPal keeps a business account's settings. A business account asked
# for the statements address is sent here (#61). It is not a sign-in page,
# and there is nothing on it for this app to read.
BUSINESS_PATHS = ("/businessmanage/",)

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a wallet that moves money. For a personal
# account this app clicks nothing, and for a business account it presses a
# statement row's Download control and the list's next-page control, each
# only once this guard has passed it.
#
# The reports page that holds a business account's statements is also
# where a report is asked for. A statement or report a control would
# create, generate, prepare, schedule, request, get or run is never pressed
# for, and neither is a file in any kind other than a PDF. "Statement" alone
# used to let "Create statement" through.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(\bsend\b|request\s+money|\brequest|transfer|withdraw|deposit|add\s+money|"
    r"\bpay\b|payment|pay\s+in\s+4|checkout|\bbuy\b|\bsell\b|crypto|"
    r"donate|charit|fundrais|reload\s+phone|xoom|"
    r"\bapply\b|credit\s+card|cashback|\bcards?\b|\bbanks?\b|link\s+a|"
    r"save\s+offer|\boffers?\b|rewards?\b|redeem|start\s+saving|savings|"
    r"enable|disable|change\b|edit\b|update\b|modify|manage\b|set\s+up|"
    r"delete|remove|cancel|close\s+account|dispute|report\s+a\s+problem|"
    r"custom\s+statement|file\s+taxes|"
    r"\bcreat|\bgenerat|\bprepar|\bschedul|\bget\b|\brun\b|\bnew\b|\bexport|"
    r"\bcustom|\bretry|\bresend|\bregenerat|"
    r"\bcsv\b|\bxlsx?\b|\bexcel\b|\btxt\b|\btext\s+file|tab[\s-]*delimited|"
    r"\bqif\b|\bqbo\b|\bofx\b|\biif\b|quicken|quickbooks|\bxml\b|\bjson\b|"
    r"password|passkey|\bpin\b|profile\b|settings|preferences|security|"
    r"notifications?\b|log\s*out|sign\s*out|"
    r"confirm|submit|save\b|agree|accept|authorize|\bchat\b|contact\s+us|"
    r"learn\s+more|dismiss)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|herunterladen|view|open|print|\bpdf\b|statement|document|all\s+transactions|"
    r"tax\s+(form|document)|1099|history|"
    r"see\s+(more|all|older)|show\s+(more|all|older)|load\s+more)", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "two-step",
    "two-factor", "authenticator", "confirm your identity", "verify your identity",
    "confirm it's you", "we sent a code", "are you a robot", "captcha",
    "security challenge", "check your email", "check your phone",
    "your session has expired", "log in again", "access denied",
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "http error 429", "unusual traffic",
]

# PayPal's own page for a page it could not load for now, with its button to
# load it again. It is not a sign-in page and not a security check, and
# nobody can answer it, so the run stops and says to open the statements by
# hand (#284). "temporarily unavailable" sat among the rate-limit words and
# made that page a check to wait at. The German is the sentence a tester's
# personal account showed. No other language is listed until PayPal's own
# words for it have been seen.
ERROR_PAGE_MARKERS = [
    "temporarily unavailable",
    "vorübergehend nicht geladen werden",
]

# What the statements page looks like, for --diagnose only.
FALLBACK = {
    "doc_row": ".statements-row",
    "doc_link": "[data-testid^='download-icon-']",
    "download_control": "[data-testid^='download-icon-']",
    "page_ready": "main, #root",
    "next_page": "[aria-label*='Next' i]",
}

# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------
_MONTH_NAMES = list(calendar.month_name)[1:]
_MONTHS = {m[:3].lower(): i + 1 for i, m in enumerate(_MONTH_NAMES)}
MONTH_YEAR_RE = re.compile(
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{4})", re.I)
ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?!\d)")
YEAR_RE = re.compile(r"\b(19|20)(\d{2})\b")
MONTH_KEY_RE = re.compile(r"^(\d{4})(\d{2})01$")


def parse_date(text):
    """An exact YYYY-MM-DD in the text, or None."""
    m = ISO_RE.search(text or "")
    if not m:
        return None
    return _checked_date(f"{m.group(1)}-{m.group(2)}-{m.group(3)}", None)


def parse_period_date(text: str) -> Tuple[Optional[str], str]:
    """A statement title's month as its last day. "Monthly Statement -
    August 2026" -> 2026-08-31."""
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


def month_of(key: str) -> Optional[Tuple[int, int]]:
    """(year, month) from the list's "20260801", or None for anything else."""
    m = MONTH_KEY_RE.match(key or "")
    if not m:
        return None
    year, month = int(m.group(1)), int(m.group(2))
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        return None
    return year, month


def month_end(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}-{_last_day(year, month):02d}"


def download_href(key: str) -> str:
    return f"{DOWNLOAD_PATH}?monthList={key}&reportType={REPORT_TYPE}"


def key_for(title: str) -> str:
    """The list's month key back from a title, for a record without a link."""
    m = MONTH_YEAR_RE.search(title or "")
    if not m:
        return ""
    return f"{int(m.group(2)):04d}{_MONTHS[m.group(1)[:3].lower()]:02d}01"


# ---------------------------------------------------------------------------
# Session / safety
# ---------------------------------------------------------------------------

def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


def looks_signed_out(page) -> bool:
    url = (page.url or "").lower()
    if any(m in urlparse(url).path for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        pass
    return False


def on_myaccount(page) -> bool:
    u = urlparse(page.url or "")
    return (is_safe_url(page.url or "") and u.hostname == "www.paypal.com"
            and u.path.startswith("/myaccount") and not looks_signed_out(page))


def _visible_text(page) -> str:
    """The tab's title and the first of its visible text, lowercased, read
    once for every marker list that is looked for in it."""
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        body = ""
    return title + "\n" + body[:1500]


def detect_security_challenge(page) -> Optional[str]:
    """Names the passcode, CAPTCHA or throttling prompt on screen, or None.
    Visible text only. A page's source can carry every string its scripts
    could ever show, "verification code" included, on a normal day."""
    return _challenge_in(_visible_text(page))


def _challenge_in(hay: str) -> Optional[str]:
    """detect_security_challenge's answer for text already read."""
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


class SessionExpired(RuntimeError):
    """PayPal answered with a sign-in page instead of the thing asked for."""


class ListRefused(SessionExpired):
    """The list's address answered with something other than the list, and
    not with a sign-in page or a 401 or 403. PayPal's own error page in the
    tab is the one known reason (#284). A SessionExpired still, so every
    place that stops on one stops on this too."""


class ListUnread(ListRefused):
    """The monthly list came, and some of it this app cannot read. It is
    never taken as the whole list, and never as an absent one, so the run
    stops (#284)."""


class ListAbsent(ListRefused):
    """The list's address answered that there is no such list, a 404 or a
    410, or a 403 that _get recognizes as an absent monthly list. Some personal
    accounts keep no monthly list and have their statements made on request
    on the reports page instead (#284). A ListRefused still, so PayPal's own
    error page in the tab, the one other reason for a refusal, is checked
    first (unavailable_from). One such account answered its list with a 403
    and showed that error page at the statements address, so with the page
    in the tab the reports page is still read, and only the statements it
    holds outweigh the page (reports_behind_error_page)."""


def unavailable_from(page, err) -> str:
    """Where PayPal's own error page is, as error_page() says it, when `err`
    from asking the list or a statement could be that page's doing, and ""
    when it could not. A sign-in answer, a 401 or 403 or a page off
    paypal.com is a session that ended and never the error page. A refused
    answer or a fetch that failed outright is put down to the error page
    only when the tab shows it."""
    if isinstance(err, SessionExpired) and not isinstance(err, ListRefused):
        return ""
    if not isinstance(err, (ListRefused, PlaywrightError)):
        return ""
    return error_page(page)


class SentElsewhere(RuntimeError):
    """PayPal sent the tab to one of its own pages that is neither the
    statements nor a sign-in page nor a security check. A business
    account's settings is the one seen (#61). Loading the statements
    address again lands there again, and signing in changes nothing, so
    the run stops and names the page. `where` is its address as
    page_named() gives it, and `business` says it is a business account's.
    `reports` says the business statements page was tried as well and did
    not open. `stayed` says the load of it failed and the tab never moved,
    which only the failure file's word for it goes by."""

    def __init__(self, where: str, business: bool = False, reports: bool = False,
                 stayed: bool = False):
        super().__init__("PayPal opened %s instead of the statements page" % where)
        self.where = where
        self.business = business
        self.reports = reports
        self.stayed = stayed


# One part of an address that is a plain word, "businessmanage" or
# "accountAccess". Anything else, a part with a digit in it above all, is
# where a site puts an account or a transaction, and is not repeated.
# The words of PayPal's own addresses a message may repeat. A check of each
# part's shape let any word through, a name in a vanity path among them, so
# only these are said and every other part is "..." (review of #61).
_SAYABLE_PARTS = frozenset({
    "myaccount", "businessmanage", "account", "accountaccess", "summary", "settings",
    "statements", "monthly", "custom", "reports", "accountstatements", "activity",
    "transactions", "details", "signin", "authflow", "checkpoint", "stepup",
    "challenge", "home", "business", "money", "wallet", "profile", "security",
    "notifications", "dashboard", "taxes", "tax", "webapps", "mep", "smarthelp", "help",
})


def page_named(url: str) -> str:
    """A page's address as a message may say it. The path only, and of that
    only the parts that are words of PayPal's own addresses, each other part
    as "...". The
    query is left off. A person may paste the message into a public issue,
    so it is built from what may be said rather than cleaned afterwards.
    The host is named only when it is not www.paypal.com."""
    try:
        u = urlparse(url or "")
        host = u.hostname or ""
    except ValueError:
        return "..."
    parts = [p if p.lower() in _SAYABLE_PARTS else "..." for p in u.path.split("/") if p]
    path = "/" + "/".join(parts)
    return path if host == "www.paypal.com" else "%s%s" % (host if is_safe_url(url) else "...", path)


def is_business_page(url: str) -> bool:
    """One of the pages where PayPal keeps a business account's settings."""
    try:
        path = urlparse(url or "").path.lower()
    except ValueError:
        return False
    return is_safe_url(url) and path.startswith(BUSINESS_PATHS)


def landed_elsewhere(page) -> str:
    """Where the tab is, as page_named() says it, when that is a PayPal page
    other than the statements and it is not a sign-in page or a security
    check. "" for anything else, so a sign-in or a check still goes to the
    person and a page off paypal.com is never named as PayPal's.

    Every page that was not the statements used to be called a sign-in
    page. A business account's settings was one, and the run went round the
    sign-in check and the statements address four times before it stopped
    with a traceback (#61)."""
    url = page.url or ""
    if not is_safe_url(url) or on_myaccount(page) or looks_signed_out(page):
        return ""
    if detect_security_challenge(page):
        return ""
    return page_named(url)


class PageUnavailable(RuntimeError):
    """PayPal showed its own page saying the page cannot be loaded for now
    (#284). Not a sign-in page and not a security check. `where` is its
    address as page_named() gives it, the shape of it only. `facts` is what
    the reports page said when it was tried behind this page, in words of
    this app's own and counts, for a failure file (reports_behind_error_page),
    and empty when it was not tried."""

    def __init__(self, where: str, facts: Optional[dict] = None):
        super().__init__("PayPal showed its own error page at %s instead of the statements"
                         % where)
        self.where = where
        self.facts = dict(facts or {})


def error_page(page) -> str:
    """Where the tab is, as page_named() says it, when it shows PayPal's own
    page for a page that could not be loaded, and "" for anything else. A
    sign-in page or a security check is never this page, and neither is a
    page off paypal.com. Visible text only, as detect_security_challenge
    reads it. The page's text is read once.

    A working statements page can carry these words in a notice. So this is
    asked only once a list or a statement did not come, and a statement is
    put down to it only when the list does not come either. It is never
    proof on its own that the page failed."""
    url = page.url or ""
    if not is_safe_url(url) or looks_signed_out(page):
        return ""
    hay = _visible_text(page)
    if _challenge_in(hay) or not any(m in hay for m in ERROR_PAGE_MARKERS):
        return ""
    return page_named(url)


# ---------------------------------------------------------------------------
# Requests, made from inside the signed-in page
# ---------------------------------------------------------------------------
_FETCH_JS = r"""async (url) => {
  const r = await fetch(url, {credentials: "include", headers: {accept: "application/json, application/pdf"}});
  const ct = r.headers.get("content-type") || "";
  if (ct.includes("json")) {
    let j = null;
    try { j = await r.json(); } catch (e) { j = null; }
    return {status: r.status, ct, url: r.url, json: j};
  }
  if (!ct.includes("pdf")) return {status: r.status, ct, url: r.url};
  const buf = await ppRead(r);
  let s = "";
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return {status: r.status, ct, url: r.url, b64: btoa(s)};
}"""


def _get(page, url: str, soft_403: bool = False) -> dict:
    """One GET from inside the page. A sign-in answer raises SessionExpired.
    With `soft_403` a 403 with an HTML body, answered on a signed-in
    paypal.com page that is not a sign-in page, is returned for the caller
    to read, since for the monthly list it says this account has none
    (#284). A 401, and a 403 that lands on a sign-in page or is anything
    else, is still a session that ended."""
    if not is_safe_url(url):
        raise ValueError("refusing to fetch off paypal.com: %r" % redact(url))
    if not on_myaccount(page):
        raise SessionExpired("the PayPal tab is not on a signed-in paypal.com page")
    r = intake.evaluate(page, _FETCH_JS, url)
    landed = urlparse(r.get("url") or url).path.lower()
    if (soft_403 and r.get("status") == 403 and r.get("json") is None
            and "text/html" in str(r.get("ct") or "").lower()
            and is_safe_url(r.get("url") or url)
            and not any(m in landed for m in LOGIN_URL_MARKERS)
            and on_myaccount(page) and not looks_signed_out(page)):
        return r
    if (r.get("status") in (401, 403) or not is_safe_url(r.get("url") or url)
            or any(m in landed for m in LOGIN_URL_MARKERS)):
        raise SessionExpired("PayPal answered %s, which means the session has ended"
                             % r.get("status"))
    return r


def goto_documents(page, fresh: bool = False) -> bool:
    """Be on the statements page. The requests are same-origin, so any
    signed-in page would serve them, and this is the one they come from.
    `fresh` loads it again even when the tab already shows it, because a
    tab left there still looks signed in after the session has timed out.
    A reload lands on the sign-in page, which the run can name."""
    try:
        if not fresh and on_myaccount(page) and "/myaccount/statements" in (page.url or ""):
            return True
        page.goto(STATEMENTS_PAGE, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
    except Exception as e:
        log.info("goto statements failed: %s", type(e).__name__)
    return on_myaccount(page)


def statements_in(answer: dict) -> List[dict]:
    """Every month the list answer holds, newest first, as {key, year,
    month, title, date, href}. A month whose key does not parse is
    dropped, one listed twice is kept once."""
    seen, out = set(), []
    years = ((answer or {}).get("data") or {}).get("statements") or []
    for y in years:
        for m in (y or {}).get("details") or []:
            got = month_of(str((m or {}).get("date") or ""))
            if not got or got in seen:
                continue
            seen.add(got)
            year, month = got
            key = f"{year:04d}{month:02d}01"
            out.append({"key": key, "year": year, "month": month,
                        "title": f"Monthly Statement - {_MONTH_NAMES[month - 1]} {year}",
                        "date": month_end(year, month), "href": download_href(key)})
    out.sort(key=lambda s: s["key"], reverse=True)
    return out


def unread_in(answer) -> int:
    """How many parts of a monthly list answer this app cannot read, a year
    or a month that is not an object, a year with no list of months (a
    missing or null one included), a field of the wrong type, a month whose
    date is not a month's key, or a list that is not one. A list that holds
    one is not known to be whole, so it is never read as the whole list
    (#284)."""
    data = (answer or {}).get("data")
    if not data:
        return 0
    if not isinstance(data, dict):
        return 1
    years = data.get("statements")
    if not isinstance(years, list):
        return 1
    bad = 0
    for y in years:
        if not isinstance(y, dict):
            bad += 1
            continue
        if not isinstance(y.get("year", ""), (str, int)):
            bad += 1
        months = y.get("details")
        if not isinstance(months, list):
            bad += 1
            continue
        for m in months:
            if (not isinstance(m, dict) or not isinstance(m.get("date"), str)
                    or not month_of(m["date"])):
                bad += 1
    return bad


def list_statements(page) -> List[dict]:
    return _statements_from_answer(_get(page, LIST_API, soft_403=True))


def _statements_from_answer(r) -> List[dict]:
    answer = r.get("json")
    status = r.get("status")
    if status in LIST_ABSENT_STATUSES or status == 403:
        raise ListAbsent("PayPal has no monthly statements list for this account")
    if isinstance(status, int) and not 200 <= status < 300:
        raise ListRefused("PayPal answered the statements list with an error")
    # Only a 404, a 410 and the 403 above say the list is absent. A good
    # answer with no statements field in it is one this app cannot read.
    if not isinstance(answer, dict) or "data" not in answer:
        raise ListRefused("PayPal answered the statements list with another page")
    if unread_in(answer):
        raise ListUnread("PayPal's monthly statements list holds a month this app could not read")
    return statements_in(answer)


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "statement"
    # The days a business statement covers, as the CSV's Period column
    # shows them. Empty for a personal account's month.
    period: str = ""


def _listed(page) -> List[RawDoc]:
    return _monthly_docs(list_statements(page))


def _monthly_docs(statements) -> List[RawDoc]:
    return [RawDoc(title=s["title"], date_text=s["date"], href=s["href"],
                   text=f"PayPal {s['title']}")
            for s in statements]


def collect_download_docs(page, page_forward: bool = True,
                          monthly: List[RawDoc] | ListRefused | None = None) -> List[RawDoc]:
    """Every monthly statement the site lists. `href` is the download
    address, built back from the month so nothing else rides along.

    The statements page is loaded once here. When it lands on a business
    account's settings page, the business statements page is loaded by its
    address instead and its own list is read (business_statements). Another
    PayPal page that is not a sign-in page or a security check raises
    SentElsewhere. A sign-in page, a check, or a page off paypal.com raises
    SessionExpired. Diagnose can pass the monthly list or its refusal."""
    if monthly is None and not goto_documents(page, fresh=True):
        if is_business_page(page.url or ""):
            return business_statements(page, landed=page.url or "", page_forward=page_forward)
        where = error_page(page)
        if where:
            raise PageUnavailable(where)
        where = landed_elsewhere(page)
        if where:
            raise SentElsewhere(where, business=is_business_page(page.url or ""))
        raise SessionExpired("PayPal showed a sign-in page" if looks_signed_out(page)
                             else "the PayPal statements page did not open")
    # The list is asked for even when the tab shows PayPal's error page, so
    # a page that drew a notice but whose list still comes is read as it
    # always was. Only a list that did not come is put down to that page.
    try:
        if isinstance(monthly, ListRefused):
            raise monthly
        found = _listed(page) if monthly is None else monthly
    except (SessionExpired, PlaywrightError) as e:
        where = unavailable_from(page, e)
        if where:
            return reports_behind_error_page(page, where, e, page_forward)
        if not isinstance(e, ListAbsent):
            raise
        return _from_reports_page(page, e, page_forward)
    return found or _from_reports_page(page, None, page_forward)


def reports_behind_error_page(page, where: str, err: Exception, page_forward: bool = True):
    """The reports page's statements, for a list that is absent while the tab
    shows PayPal's own error page at `where`, and PageUnavailable otherwise.

    A personal account that keeps its statements on the reports page
    answered its monthly list with a 403 and showed that error page at the
    statements address, and 0.76.0 stopped there without trying the
    reports page (#284). So an absent list (ListAbsent) has the reports
    page read as it is for an absent list on any other page, and nothing
    more is trusted of it. Only statements it holds are taken. A reports
    page that does not open, or whose list is not read, or that holds no
    statement, says nothing against the error page, and the run stops on
    PageUnavailable as it did, never as nothing found. A list refused for
    any other reason, a 5xx or another page or a list this app could not
    read, is the error page's doing and stops at once, as does a fetch
    that failed outright."""
    if not isinstance(err, ListAbsent):
        raise PageUnavailable(where) from None
    try:
        got = _from_reports_page(page, err, page_forward)
    except ReportsUnread as e:
        raise PageUnavailable(where, {
            "reports_page": "browser error" if getattr(e, "browser", False)
            else "list could not be read" if e.seen else "list never arrived",
            "answers_seen": e.seen}) from None
    except SentElsewhere as e:
        raise PageUnavailable(where, {
            "reports_page": "did not open" if e.stayed else "sent elsewhere"}) from None
    except SessionExpired:
        raise PageUnavailable(where, {"reports_page": "did not open"}) from None
    except PlaywrightError:
        raise PageUnavailable(where, {"reports_page": "browser error"}) from None
    got.behind_error_page = True
    if not got:
        if got.unread:
            # Reports came and none was a statement this app could take,
            # but some it could not read. That is not the error page's
            # doing and not an empty list either, so the list is handed
            # back for Discover to stop on a report it could not read,
            # with each one's kind in the failure file. Nothing is
            # recorded from it.
            return got
        raise PageUnavailable(where, reports_facts(got)) from None
    return got


def reports_facts(found: "Listing") -> dict:
    """What a reports page's list held, as counts and words of this app's
    own for a failure file, never a word, a day or an id of the page's."""
    facts = {"reports_page": "read", "rows": sum(found.counts.values()),
             "whole": found.whole,
             # Only PayPal's own hasMore of true says more follow. A list
             # that is not whole without it is merely not known to be.
             "has_more": getattr(found.view, "more", None) is True}
    for name, count in found.counts.items():
        facts[name.replace(" ", "_")] = count
    return facts


def _from_reports_page(page, absent: Optional[Exception] = None, page_forward: bool = True):
    """The statements a personal account keeps on the reports page, for an
    account whose monthly list is absent or empty (#284). PayPal makes them
    there on request, and this app never asks for one, so a page with none
    ready is nothing found and not a failure. A page that opened but whose
    list was not read, or any other page that does not answer, is never an
    empty list, since nothing then says the account has no statements. It
    raises what business_statements raises, and the run stops on it."""
    try:
        got = business_statements(page, page_forward=page_forward)
    except PlaywrightError:
        raise ReportsUnread(page_named(page.url or ""), browser=True) from None
    got.on_request = True
    return got


def parse_href(href: str) -> str:
    """The month key from a download address, or "" when it is not exactly
    one of this site's statement downloads."""
    u = urlparse(href or "")
    if u.scheme or u.netloc or u.path != DOWNLOAD_PATH:
        return ""
    m = re.fullmatch(r"monthList=(\d{8})&reportType=" + REPORT_TYPE, u.query or "")
    return m.group(1) if m and month_of(m.group(1)) else ""


def statement_key(iso_date: str, href: str = "", title: str = "") -> str:
    """The list's month key a record's statement is asked for by, or "" when
    the record cannot be asked for, no link and no month in its title, or a
    month that is not the record's date. A refusal here is this app's own
    and never the page's."""
    key = parse_href(href) if href else ""
    key = key or key_for(title)
    got = month_of(key)
    if not got:
        log.info("no download link for %s", iso_date)
        return ""
    if month_end(*got) != iso_date:
        log.info("link %s does not match the record's date %s", key, iso_date)
        return ""
    return key


def download_bill(page, dl_dir, iso_date: str, out_path, href: str = "",
                  title: str = "") -> bool:
    """Fetch one statement's PDF from inside the page and write it. A
    record with no link gets it back from its title. `dl_dir` is unused,
    kept for the orchestrator."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    key = statement_key(iso_date, href, title)
    if not key:
        return False
    if not goto_documents(page):
        return False
    r = _get(page, BASE + download_href(key))
    if "pdf" not in (r.get("ct") or "") or not r.get("b64"):
        log.info("no PDF for %s: status %s, %s", iso_date, r.get("status"), r.get("ct"))
        return False
    body = intake.decode(r["b64"])
    if body[:5] != b"%PDF-":
        return False
    shared_folder.write_bytes(out_path, body)
    return True


# ---------------------------------------------------------------------------
# Business accounts
#
# RECORDED on one tester's business account (Record, 0.43.0). Asked for the
# statements address, PayPal sends a business account to its settings
# page. Its statements are under Activity, All Reports and then the
# Statements card, at /reports/accountStatements. As that page loads it
# asks for its own list, a POST to /reports/apis/rux/reports/list, and the
# answer is a list of one object holding "reports" and "hasMore". Each
# report carries id, createdOn, duration, fileFormat, action, type and
# reportStatus, and the page drew a table row of six cells for each, the
# last holding a Download button. Pressed, the
# page's own script added a hidden link with a download mark and clicked
# it a fifth of a second later, and the browser downloaded the statement
# under a name holding what looks like the account's id and two stamps of
# fourteen digits. Nothing of PayPal's was asked for or waited on between.
#
# NOT KNOWN. A recording keeps no values, so what a status, a kind of file
# or a period looks like is not known, nor whether the link's address was
# the file's own or a blob the page built, nor whether the list's request
# carries a header the page adds. So the answer the page gets for its list
# is read as the page loads and this app never asks for the list itself. A
# row is taken only when its fileFormat reads as PDF, its reportStatus as
# ready and its duration as days this app can name, and anything it cannot
# read is refused and written down. The statement comes from the press a
# person would make, taken by the core's delivery and checked for its
# period in its own text. The downloaded file's own name is never kept,
# since it holds the account's id, and a report's id is never read.
# ---------------------------------------------------------------------------
REPORTS_PATH = "/reports/accountStatements"
REPORTS_PAGE = BASE + REPORTS_PATH
# Where on www.paypal.com a statement the page saved through a link of its
# own may be asked for again from, when no download arrived.
REPORTS_ROOT = "/reports/"
REPORTS_LIST_PATH = "/reports/apis/rux/reports/list"
# How long the business statements page has to hand over its list, and the
# moment more it is given once the list came, for the table to be drawn.
REPORTS_WAIT_MS = 30000
REPORTS_SETTLE_MS = 1500
# Pages of the list read at most, one press on its next-page control each.
REPORTS_MAX_PAGES = 20
# How long a press has for its statement to arrive. The tester's came in a
# fifth of a second.
BUSINESS_SETTLE_MS = 30000

# A row of the drawn list.
ROW_SELECTOR = "table tbody tr"

# What the business statements page looks like, for the journal and a
# failure file on a business account's run, in place of FALLBACK, which
# describes the personal statements page. Judged against this page those
# said the rows matched nothing and the selector was wrong. A next-page
# control is left out, since a list of one page has none.
BUSINESS_FALLBACK = {
    "doc_row": ROW_SELECTOR,
    "download_control": "table tbody tr button",
    "page_ready": "table",
}
# Where the list's own pagination controls would be, in the table's footer
# or a region marked as pagination.
PAGINATION_SELECTOR = ("table tfoot button, table tfoot a, table tfoot [role='button'], "
                       "[aria-label*='pagination' i] button, [aria-label*='pagination' i] a")
PREVIOUS_PAGE_RE = re.compile(
    r"^(?:(?:go to )?previous page|previous|<|‹|←)$", re.I)

# A control that downloads one statement, matched whole. The tester's said
# Download.
# A German account's said Herunterladen (#284).
DOWNLOAD_LABEL_RE = re.compile(
    r"^(?:download(?:\s+(?:pdf|statement|report|file))?|herunterladen)$", re.I)

# The words a row's status is read by. A status naming any word of the
# second set is not ready, whatever else it says, so NOT_READY is never
# read as ready. A status naming neither is one this app cannot read.
READY_WORDS = frozenset((
    "ready", "available", "complete", "completed", "success", "successful", "succeeded",
    "done", "generated", "finished", "downloadable"))
NOT_READY_WORDS = frozenset((
    "not", "pending", "progress", "processing", "queued", "requested", "request",
    "submitted", "scheduled", "generating", "preparing", "waiting", "running", "initiated",
    # What the list shows on a report made with Create Report until it can
    # be downloaded, as a tester saw (#61).
    "creating",
    "failed", "failure", "fail", "error", "errors", "expired", "cancelled", "canceled",
    "unavailable", "rejected", "deleted", "incomplete"))
# A kind of file other than a PDF, named in a row or a report's fileFormat.
OTHER_KIND_RE = re.compile(r"\b(csv|xlsx?|excel|txt|tab[\s-]*delimited|qif|qbo|ofx|iif|"
                           r"quicken|quickbooks|xml|json)\b", re.I)

# What a report of the list is read as.
READY = "ready"
NOT_READY = "not ready"
OTHER_TYPE = "other type"
UNREAD_TYPE = "unread type"
UNREAD_STATUS = "unread status"
UNREAD_PERIOD = "unread period"
# A second ready statement known only by the day it was made, the same day
# as one already taken, so which is which cannot be told.
UNREAD_SAME_DAY = "unread same day"
UNREAD_SAME_RANGE = "unread same period"

# Why a statement was not pressed for, in words of this app's own.
NOT_LISTED = "the list does not hold it as ready"
NO_ROWS = "no rows were shown"
NO_ROW = "no row names its period"
MANY_ROWS = "more than one row names its period"
NO_CONTROL = "its row has no download control"
MANY_CONTROLS = "its row has more than one download control"

# The keys a duration may name its first and last day by.
_START_KEYS = frozenset(("start", "startdate", "startdatetime", "starttime", "from",
                         "fromdate", "begin", "begindate", "periodstart"))
_END_KEYS = frozenset(("end", "enddate", "enddatetime", "endtime", "to", "todate",
                       "until", "periodend"))

_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
        r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
# A day, written any of the ways a list or a table might write one. ISO with
# or without a time after it, eight digits or a fourteen digit stamp,
# month/day/year with a four or a two digit year (read as 20YY), "Aug 31, 2031" and "31 Aug 2031",
# and day.month.year with a two or four digit year (a two digit one read as
# 20YY), always day first, as a German account writes 31.10.26 and a US one
# never does (#284). An ISO day may be followed by its time, so a range of
# two timestamps is two days like any other. A dash before the next ISO
# day starts the range separator. The dotted form needs no digit
# or point before it and none after it, so the date and time a created cell
# runs together, 08.12.202622:41:32, are not cut at 08.12.20.
_DAY_RE = re.compile(
    r"(?<!\d)(?P<iy>\d{4})-(?P<im>\d{2})-(?P<id>\d{2})"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:Z|(?!-\d{4}-\d{2}-\d{2})[+-]\d{2}:?\d{2})?)?(?!\d)"
    r"|(?<!\d)(?P<sy>\d{4})(?P<sm>\d{2})(?P<sd>\d{2})(?:\d{6})?(?!\d)"
    r"|(?<![\d/])(?P<um>\d{1,2})/(?P<ud>\d{1,2})/(?P<uy>\d{4})(?![\d/])"
    r"|(?<![\d/])(?P<tm>\d{1,2})/(?P<td>\d{1,2})/(?P<ty>\d{2})(?![\d/])"
    r"|(?<![\d./])(?P<gd>\d{1,2})\.(?P<gm>\d{1,2})\.(?P<gy>\d{4}|\d{2})(?!\d|\.\d)"
    r"|(?<![a-z])(?P<nm>" + _MON + r")\.?\s+(?P<nd>\d{1,2}),?\s+(?P<ny>\d{4})(?!\d)"
    r"|(?<!\d)(?P<dd>\d{1,2})\s+(?P<dm>" + _MON + r")\.?,?\s+(?P<dy>\d{4})(?!\d)",
    re.I)
# A month with its year and no day, "August 2031", "2031-08" or "08/2031".
_MONTH_ONLY_RE = re.compile(
    r"(?<![a-z])(?P<nm>" + _MON + r")\.?,?\s+(?P<ny>\d{4})(?!\d)"
    r"|(?<![\d-])(?P<iy>\d{4})-(?P<im>\d{2})(?![\d-])"
    r"|(?<![\d/])(?P<um>\d{1,2})/(?P<uy>\d{4})(?![\d/])",
    re.I)


def _day(year, month, day) -> Optional[str]:
    """YYYY-MM-DD for a day that exists in this century, or None."""
    try:
        y, m, d = int(year), int(month), int(day)
    except (TypeError, ValueError):
        return None
    if not 2000 <= y <= 2100:
        return None
    return _checked_date("%04d-%02d-%02d" % (y, m, d), None)


def days_in(text) -> List[str]:
    """Every day a string names, as YYYY-MM-DD, in the order it names them.
    Empty when any of them is a day that does not exist, since a value
    holding one is not read past."""
    out = []
    for m in _DAY_RE.finditer(str(text or "")):
        g = m.groupdict()
        if g["iy"]:
            day = _day(g["iy"], g["im"], g["id"])
        elif g["sy"]:
            day = _day(g["sy"], g["sm"], g["sd"])
        elif g["uy"]:
            day = _day(g["uy"], g["um"], g["ud"])
        elif g["ty"]:
            day = _day("20" + g["ty"], g["tm"], g["td"])
        elif g["gy"]:
            day = _day(g["gy"] if len(g["gy"]) == 4 else "20" + g["gy"], g["gm"], g["gd"])
        elif g["ny"]:
            day = _day(g["ny"], _MONTHS[g["nm"][:3].lower()], g["nd"])
        else:
            day = _day(g["dy"], _MONTHS[g["dm"][:3].lower()], g["dd"])
        if day is None:
            return []
        out.append(day)
    return out


def month_in(text) -> Optional[Tuple[int, int]]:
    """(year, month) when a string names one month with its year and no
    day, and None for anything else."""
    found = set()
    for m in _MONTH_ONLY_RE.finditer(str(text or "")):
        g = m.groupdict()
        if g["ny"]:
            year, month = int(g["ny"]), _MONTHS[g["nm"][:3].lower()]
        elif g["iy"]:
            year, month = int(g["iy"]), int(g["im"])
        else:
            year, month = int(g["uy"]), int(g["um"])
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            return None
        found.add((year, month))
    return found.pop() if len(found) == 1 else None


def _holds_digits(value) -> bool:
    """Whether a value has a digit in it anywhere, which is what a date or a
    count has and a word like Monthly does not."""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        return any(c.isdigit() for c in value)
    if isinstance(value, dict):
        return any(_holds_digits(v) for v in list(value.values())[:20])
    if isinstance(value, (list, tuple)):
        return any(_holds_digits(v) for v in list(value)[:20])
    return True


def _date_pair(value) -> tuple:
    if isinstance(value, dict):
        starts = [v for k, v in value.items() if str(k).lower() in _START_KEYS]
        ends = [v for k, v in value.items() if str(k).lower() in _END_KEYS]
        if len(starts) == 1 and len(ends) == 1:
            return starts[0], ends[0]
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        return tuple(value)
    return ()


def _days_of(value) -> List[str]:
    """The days a value of the list's answer names. A string is read for its
    dates. An object is read for one start and one end, by their keys, and
    a list of two for one day each. A number names none, since a count of
    milliseconds says a day only in a time zone the answer does not give."""
    if isinstance(value, str):
        return days_in(value)
    pair = _date_pair(value)
    if pair and all(isinstance(day, str) for day in pair):
        first, last = map(days_in, pair)
        if len(first) == 1 and len(last) == 1:
            return [first[0], last[0]]
    return []


def german_variants(iso: str) -> List[str]:
    """The ways a German account writes a day in a statement's row, day first,
    31.10.26 or 31.10.2026, and with no zero before a day or a month, 1.9.26
    (#284), which the list's own reading accepts too (_DAY_RE). Kept here and
    not in date_variants, which is American orderings only, since 01.02.26
    would name both January 2nd and February 1st to an app that read both."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    if not m:
        return []
    y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
    out = []
    for year in (y[2:], y):
        for day in ("%02d" % d, "%d" % d):
            for month in ("%02d" % mo, "%d" % mo):
                out.append("%s.%s.%s" % (day, month, year))
    return list(dict.fromkeys(out))


def paypal_variants(iso: str) -> List[str]:
    """The ways a day is printed, core's American ones with every dotted day
    read day first, never month first, whatever the account or the form the
    list sent its days in, since no American PayPal page shows a dotted day
    and 01.10.2026 is the 1st of October, not the 10th of January (#284)."""
    kept = [v for v in date_variants(iso) if not re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", v)]
    return list(dict.fromkeys(kept + german_variants(iso)))


class PayPalIdentity(Identity):
    """What a saved statement's text is checked against. Core's Identity
    reads a dotted day month first, so its first and last day are looked for
    by paypal_variants instead, and nothing else of Identity differs."""

    def strong(self) -> dict:
        out = super().strong()
        for name, iso in (("date", self.date), ("start", self.start)):
            if name in out:
                out[name] = paypal_variants(iso)
        return out


_RANGE_GAP_RE = re.compile(r"\s*(?:[-/\u2013\u2014]|\bto\b|\bbis\b)\s*", re.I)
_END_CLOCK = r"(?:[01]\d|2[0-3]):[0-5]\d"
_RANGE_TIME_RE = re.compile(
    r"\s*(?:bis\s+(?P<end_time>" + _END_CLOCK + r")(?![\d:])"
    r"|(?:until|bis)\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]\.?m\.?)?)", re.I)


def split_ranges(text: str) -> Tuple[List[Tuple[str, str, str]], str]:
    """A row's words as the period ranges they hold, each as its first and
    last day and any Bis end time, and the words with every range taken out.
    A made day is looked for only in what is left, and a period only in a
    range, so one is never taken for the other where they share a day."""
    text = str(text or "")
    found = list(_DAY_RE.finditer(text))
    ranges, cut, i = [], [], 0
    while i + 1 < len(found):
        a, b = found[i], found[i + 1]
        if _RANGE_GAP_RE.fullmatch(text[a.end():b.start()]):
            days = days_in(text[a.start():b.end()])
            end = b.end()
            t = _RANGE_TIME_RE.match(text, end)
            if t:
                end = t.end()
            if len(days) == 2:
                end_time = (t["end_time"] or "") if t else ""
                ranges.append((days[0], days[1], end_time))
            cut.append((a.start(), end))
            i += 2
        else:
            i += 1
    rest, at = [], 0
    for start, end in cut:
        rest.append(text[at:start])
        at = end
    rest.append(text[at:])
    return ranges, " | ".join(rest)


def _made_in(iso: str, low: str) -> bool:
    """Whether the words left of a row, once its ranges are out, hold the made
    day as a day of its own, in an American or an ISO writing. A dotted day is
    never a made day. A German row shows its made day beside its time in local
    time, 08.12.202622:41:32, while the list gives it in UTC, so near midnight
    it would name the row of the day before. Such a report is left for the
    person to save (#284)."""
    return any(on_its_own(v, low) for v in date_variants(iso)
               if not re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", v))


def matches_end_time(expected: str, times: set[str], others) -> bool:
    """A row or PDF must agree with a known cutoff. It can supply a
    missing one only if no other report for these days claims it."""
    return times == {expected} if expected else times.isdisjoint(others)


@dataclass(frozen=True)
class Period:
    """The first and last days of a business statement and any Bis end time,
    or only the day PayPal made it when the list names no period for it."""
    start: str = ""
    end: str = ""
    created: str = ""
    end_time: str = ""

    @property
    def date(self) -> str:
        """The day the statement is filed under, its last."""
        return self.end or self.created

    def month(self) -> Optional[Tuple[int, int]]:
        """(year, month) when the days are one whole calendar month."""
        if not (self.start and self.end) or self.start[8:] != "01":
            return None
        year, month = int(self.start[:4]), int(self.start[5:7])
        return (year, month) if self.end == month_end(year, month) else None

    def title(self) -> str:
        got = self.month()
        if got:
            title = f"Monthly Statement - {_MONTH_NAMES[got[1] - 1]} {got[0]}"
            return f"{title} {self.end_time}" if self.end_time else title
        if self.start:
            return f"Statement - {self.covers()}"
        return f"Statement - created {self.created}"

    def covers(self) -> str:
        """The period as the CSV shows it."""
        if not self.start:
            return f"created {self.created}"
        return f"{self.start} to {self.end}" + (f" {self.end_time}" if self.end_time else "")

    def href(self) -> str:
        """What a record keeps to find this statement again. The page and the
        period, never the report's id, which can carry the account's."""
        if self.start:
            time = f"T{self.end_time}" if self.end_time else ""
            return f"{REPORTS_PATH}#period={self.start}..{self.end}{time}"
        return f"{REPORTS_PATH}#created={self.created}"

    def identity(self) -> Optional[Identity]:
        """What the statement's own text is checked against, its first day
        and its last, the same two kinds of fact for every statement
        whatever days it covers. A month for a monthly one and nothing for a
        custom one meant a monthly ending on the same day kept its month
        once the shared day stopped counting, and a custom statement that
        mentioned that month was taken for the monthly. None for a statement
        known only by the day it was made, since nothing says a statement
        prints that."""
        if not self.start:
            return None
        return PayPalIdentity(date=self.end, start=self.start, kind="statement")

    def printed_end_times(self, text: str) -> set[str]:
        """The cutoffs printed with these dates in the statement's text."""
        ranges, _ = split_ranges(text)
        return {clock for start, end, clock in ranges
                if (start, end) == (self.start, self.end) and clock}

    def named_in(self, text: str, *, other_end_times=()) -> int:
        """How plainly a row names this period. 2 for the exact range or
        the month, 1 for the last day alone or a range with an extra end
        time, and 0 for no match. Each day is found only as a date of its own,
        so the 1st is not found inside the 11th. A month is looked for only
        by its name, August 2026 or Aug 2026, never as digits, since July
        written 07/2031 is found inside the September day 09/07/2031 and
        the ISO 2031-07 begins every ISO day of July."""
        ranges, rest = split_ranges(text)
        low = rest.lower()

        def has(variants):
            return any(on_its_own(v, low) for v in variants)

        def written(iso):
            return paypal_variants(iso)

        if not self.start:
            return 2 if _made_in(self.created, low) else 0
        if ranges or self.end_time:
            times = {t for a, b, t in ranges if (a, b) == (self.start, self.end)}
            if len(times) != 1 or not matches_end_time(self.end_time, times, other_end_times):
                return 0
            return 2 if self.end_time in times else 1
        got = self.month()
        named = [v for v in period_variants("%04d-%02d" % got) if any(c.isalpha() for c in v)] \
            if got else []
        if any(month_on_its_own(v, (text or "").lower()) for v in named):
            return 2
        # A day named outside a range names the period less plainly than a
        # range does, as it always did, and a range's own days are looked for
        # as a range's.
        last = has(written(self.end))
        if last and has(written(self.start)):
            return 2
        return 1 if last else 0


_REF_RE = re.compile(r"^" + re.escape(REPORTS_PATH) + r"#(?:period=(\d{4}-\d{2}-\d{2})\.\."
                     r"(\d{4}-\d{2}-\d{2})(?:T(?P<end_time>" + _END_CLOCK + r"))?"
                     r"|created=(?P<created>\d{4}-\d{2}-\d{2}))$")


def business_ref(href: str) -> Optional[Period]:
    """The period a record's link names when it is one of this app's business
    statements (Period.href), and None for anything else, a personal
    account's download address included."""
    m = _REF_RE.match(href or "")
    if not m:
        return None
    if m["created"]:
        made = _checked_date(m["created"], None)
        return Period(created=made) if made else None
    first, last = _checked_date(m.group(1), None), _checked_date(m.group(2), None)
    if first and last and first <= last:
        return Period(start=first, end=last, end_time=m["end_time"] or "")
    return None


def _words_of(value, depth: int = 0) -> str:
    """A value of the list's answer as lowercase words of letters, or ""
    when it holds none. A word joined to the next by a capital is two.
    An object or a list is read for its strings, one level down."""
    if isinstance(value, str):
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
        return " ".join(re.findall(r"[a-z]+", spaced.lower()))
    if depth == 0 and isinstance(value, dict):
        parts = [_words_of(v, 1) for v in list(value.values())[:10]]
    elif depth == 0 and isinstance(value, (list, tuple)):
        parts = [_words_of(v, 1) for v in list(value)[:10]]
    else:
        return ""
    return " ".join(p for p in parts if p)


def type_of(row: dict) -> str:
    """"pdf" when a report's fileFormat says PDF and no other kind of file,
    "other" when it says anything else, and "" when it says nothing."""
    words = _words_of(row.get("fileFormat"))
    if not words:
        return ""
    return "pdf" if "pdf" in words.split() and not OTHER_KIND_RE.search(words) else "other"


def status_of(row: dict) -> str:
    """READY or NOT_READY by a report's reportStatus, or "" when it names
    neither, a status this app cannot read."""
    words = set(_words_of(row.get("reportStatus")).split())
    if words & NOT_READY_WORDS:
        return NOT_READY
    if words & READY_WORDS:
        return READY
    return ""


def _plain(value):
    """What an object whose only key is "value" holds, which is how a
    tester's PayPal sent every field of a report (#224), and any other value
    as it is. Only that one key is opened, and only one level, so an object
    saying anything more is read as it always was."""
    if isinstance(value, dict) and list(value) == ["value"]:
        inner = value["value"]
        return inner if not isinstance(inner, (dict, list, tuple)) else value
    return value


def period_of(row: dict) -> Optional[Period]:
    """The days a report covers, by its duration. When the duration names no
    day at all, the day PayPal made it, by its createdOn. None when either
    holds something this app cannot read, which is refused rather than
    guessed past. Each is read the same whether it came as itself or held
    in an object of its value (_plain)."""
    duration = _plain(row.get("duration"))
    if _holds_digits(duration):
        days = _days_of(duration)
        if len(days) == 2 and days[0] <= days[1]:
            if isinstance(duration, str):
                ranges, _ = split_ranges(duration)
                end_time = ranges[0][2] if ranges else ""
            else:
                last = _date_pair(duration)[1]
                day = _DAY_RE.search(last)
                clock = _RANGE_TIME_RE.match(last, day.end())
                end_time = (clock["end_time"] or "") if clock else ""
            return Period(start=days[0], end=days[1], end_time=end_time)
        if not days and isinstance(duration, str):
            got = month_in(duration)
            if got:
                return Period(start="%04d-%02d-01" % got, end=month_end(*got))
        return None
    made = _days_of(_plain(row.get("createdOn")))
    return Period(created=made[0]) if len(made) == 1 else None


def read_row(row) -> Tuple[str, Optional[Period]]:
    """What a report of the list is, and its days when it is a ready PDF
    statement. Its kind of file is read first, so a CSV is left alone
    whatever its status, then its status, then its days."""
    if not isinstance(row, dict):
        return UNREAD_TYPE, None
    kind = type_of(row)
    if not kind:
        return UNREAD_TYPE, None
    if kind != "pdf":
        return OTHER_TYPE, None
    status = status_of(row)
    if not status:
        return UNREAD_STATUS, None
    if status != READY:
        return NOT_READY, None
    period = period_of(row)
    if period is None:
        return UNREAD_PERIOD, None
    return READY, period


def row_facts(row: dict, verdict: str) -> dict:
    """What a refused report may say in a failure file. What it was read as,
    its status and its kind of file as one of this app's own categories,
    and whether its duration held a date. Never a word the page supplied,
    its id or its days.""" 
    return {"reads_as": verdict,
            "status": status_of(row) or "unknown status",
            "type": type_of(row) or "unknown type",
            "period": "named" if _holds_digits(row.get("duration")) else "none"}


class ReportsUnread(RuntimeError):
    """The business statements page opened, and the list its page gets as it
    loads never came, or came in a shape this app does not read. `where` is
    the page as page_named() gives it and `seen` how many answers came.
    `browser` says the browser failed to load or read the page."""

    def __init__(self, where: str, seen: int = 0, browser: bool = False):
        super().__init__("PayPal's business statements page did not load" if browser else
                         "PayPal's business statements page did not hand over its list")
        self.where = where
        self.seen = seen
        self.browser = browser


class ReportsCutShort(ReportsUnread):
    """The reports list could not be read whole. `facts` holds only counts
    and this app's categories when it finds rows it cannot tell apart."""

    def __init__(self, where: str, seen: int = 0, facts: Optional[dict] = None):
        super().__init__(where, seen)
        self.facts = facts
        self.args = ("PayPal's statements list said more follows, and this app could "
                     "not page to it",)


def is_list_answer(url: str, method: str = "") -> bool:
    """Whether an answer is the business statements page's own list, a POST
    to that one address on www.paypal.com."""
    try:
        u = urlparse(url or "")
    except ValueError:
        return False
    return (is_safe_url(url) and u.hostname == "www.paypal.com"
            and u.path == REPORTS_LIST_PATH and str(method or "").upper() == "POST")


def reports_in(answer) -> Optional[Tuple[list, Optional[bool]]]:
    """The reports one list answer holds and whether PayPal says more
    follow, or None for an answer of another shape. The tester's answer was
    a list of one object holding both. hasMore is None when it is not a
    plain yes or no."""
    if isinstance(answer, list) and len(answer) == 1:
        answer = answer[0]
    if not isinstance(answer, dict):
        return None
    reports = answer.get("reports")
    if not isinstance(reports, list) or not all(isinstance(r, dict) for r in reports):
        return None
    more = answer.get("hasMore")
    return reports, (more if isinstance(more, bool) else None)


def _fingerprint(value) -> str:
    try:
        return json.dumps(value, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(value)


class _ListAnswers:
    """The page's own answers to its list request while this is attached,
    each as (status, body), the body None when it could not be read as
    JSON. Nothing is asked for here. Guarded whole, since it runs inside
    Playwright's event loop."""

    def __init__(self, page):
        self.page = page
        # Keep answers apart when the tab can load a new document.
        self.by_load = {}
        self.requested = False
        try:
            page.on("response", self._answered)
            page.on("request", self._requested)
        except Exception:
            pass

    @property
    def got(self) -> list:
        """The answers for the document the tab shows now."""
        if self.by_load:
            return self.by_load.get(_reports_load(self.page), [])
        return []

    def _requested(self, request):
        if is_list_answer(request.url, request.method):
            self.requested = True

    def _answered(self, response):
        try:
            if not is_list_answer(response.url, response.request.method):
                return
            load = _reports_load(self.page)
            if load is None:
                return
            got = self.by_load.setdefault(load, [])
            body = None
            kind = ((response.headers or {}).get("content-type") or "").lower()
            if response.status == 200 and "json" in kind:
                try:
                    body = whole_json(response.json())
                except Exception:
                    body = None
            got.append((response.status, body))
        except Exception:
            pass

    def stop(self) -> None:
        try:
            self.page.remove_listener("response", self._answered)
            self.page.remove_listener("request", self._requested)
        except Exception:
            pass


class Reports:
    """What the business statements page answered for its list while this
    app watched, in one tab. `pages` holds each answer it could read as
    (reports, has_more), and `current` points to the one the tab draws now. `seen`
    counts every answer and `unread` those it could not read. `forward`
    counts the presses on the list's next-page control."""

    def __init__(self, tab):
        self.tab = tab
        self.load = None
        self.pages: list = []
        self.current = 0
        self.first = None
        self.seen = 0
        self.unread = 0
        self.forward = 0
        self.checked_rows = {}
        # Set once the list this view holds has been paged to its end.
        self.verified = False
        # The pages to compare on a new load of a whole list with only Next.
        self.forward_pages = []
        # The load of the reports address failed and the tab stayed on the
        # page it was on, so it never went anywhere else.
        self.stayed_at = None

    @property
    def listed(self) -> bool:
        return bool(self.pages)

    @property
    def drawn(self) -> list:
        return self.pages[self.current][0] if self.pages else []

    @property
    def more(self) -> Optional[bool]:
        return self.pages[-1][1] if self.pages else None

    @property
    def whole(self) -> bool:
        """Every page of the list was read, the last saying no more follow."""
        return bool(self.pages) and self.more is False and self.unread == 0

    def on_load(self, page) -> bool:
        """Whether this is still the document that answered for the list."""
        return self.tab is page and self.load is not None and self.load == _reports_load(page)

    def require_load(self, page) -> None:
        if not self.on_load(page):
            if not on_reports(page):
                raise why_unlisted(page, self)
            raise ReportsCutShort(page_named(page.url or ""), seen=self.seen)

    def take(self, got) -> int:
        """Add the answers a listener kept, and say how many were new pages.
        An answer the same as the one before it is the page asking again,
        not another page."""
        added = 0
        for status, body in got:
            self.seen += 1
            read = reports_in(body) if status == 200 else None
            if read is None:
                self.unread += 1
                continue
            if self.first is None:
                self.first = body
            if self.pages and _fingerprint(self.pages[-1][0]) == _fingerprint(read[0]):
                self.pages[-1] = read
                continue
            self.pages.append(read)
            self.current = len(self.pages) - 1
            added += 1
        return added


def on_reports(page) -> bool:
    """Whether the tab shows the business statements page, signed in."""
    url = page.url or ""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return (is_safe_url(url) and u.hostname == "www.paypal.com"
            and (u.path == REPORTS_PATH or u.path.startswith(REPORTS_PATH + "/"))
            and not looks_signed_out(page))


def _reports_load(page) -> Optional[float]:
    if on_reports(page):
        try:
            return page.evaluate("performance.timeOrigin")
        except PlaywrightError:
            pass
    return None


def _pause(page, ms: int) -> bool:
    """A wait inside Playwright, so the answers it is listening for are
    heard. False when the tab will not wait, a closed one."""
    try:
        page.wait_for_timeout(ms)
        return True
    except Exception:
        return False


def _wait_for_list(page, listening, wait_ms: int, cached_rows=(), cached_load=None) -> bool:
    """Wait for the page's own list answer and give the table time to draw.
    Pagination in the same document can also draw checked rows from its
    cache without a request."""
    waited, step = 0, 500
    while waited < wait_ms:
        got = listening.got
        if got:
            _pause(page, REPORTS_SETTLE_MS)
            # A redirect can replace the document while it settles.
            if listening.got is got:
                return True
        if cached_rows and not listening.requested:
            if (_drawn_rows(page) == cached_rows and _reports_load(page) == cached_load
                    and not listening.requested and not listening.got):
                return True
        if waited % 2000 == 0 and (not on_reports(page) or detect_security_challenge(page)):
            return bool(listening.got)
        if not _pause(page, step):
            break
        waited += step
    return bool(listening.got)


def open_reports(page, wait_ms: Optional[int] = None) -> Reports:
    """Load the business statements page by its address, never through its
    menus, and keep the answer the page itself gets for its list. The list
    is never asked for here. A session is proven by that list, so this
    waits for it, and stops waiting at a sign-in page or a security check."""
    view = Reports(page)
    before = getattr(page, "url", "") or ""
    before_load = _reports_load(page)
    listening = _ListAnswers(page)
    try:
        try:
            page.goto(REPORTS_PAGE, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            log.info("goto business statements failed: %s", type(e).__name__)
            view.stayed_at = before
            # Chromium can finish showing its error page after goto fails.
            _pause(page, REPORTS_SETTLE_MS)
        _wait_for_list(page, listening, REPORTS_WAIT_MS if wait_ms is None else wait_ms)
    finally:
        listening.stop()
    load = _reports_load(page)
    # A navigation timeout can come after the new page has drawn its list.
    if view.stayed_at is None or load != before_load:
        view.load = load
        view.take(listening.by_load.get(view.load, ()))
    return view


def next_reports_page(page) -> bool:
    """Page the business statements list forward once, by the control whose
    labels say it pages forward and pass the guard."""
    return _press_pagination(page, is_next_page_control)


def _pagination_controls(page, allowed):
    try:
        loc = page.locator(PAGINATION_SELECTOR)
        count = loc.count()
    except Exception:
        return
    for i in range(min(count, 8)):
        try:
            el = loc.nth(i)
            if not (el.is_visible() and el.is_enabled()):
                continue
            if not allowed(*read_twice(el)):
                continue
            if not is_plain_press(el):
                continue
        except Exception:
            continue
        yield el


def _press_pagination(page, allowed) -> bool:
    for el in _pagination_controls(page, allowed):
        try:
            el.click()
            page.wait_for_timeout(500)
            return True
        except Exception:
            continue
    return False


def is_plain_press(el) -> bool:
    """Whether an ordinary press only moves about PayPal's own pages."""
    return read_plain_press(el, is_safe_url) is not None


def is_next_page_control(old, careful) -> bool:
    """Whether a control pages the list forward. What it says itself, its
    visible text, aria-label and title, read the old way and read with care
    (CAREFUL_JS), must each say a page forward and nothing more, so one that
    shows Next and is named Submit request is refused. No name it answers
    to, an icon's inside it included, may be one the guard forbids, but an
    icon's name need not say next. A control that says nothing of its own is
    refused."""
    return _is_pagination_control(old, careful, is_next_control)


def _is_previous_page_control(old, careful) -> bool:
    return _is_pagination_control(old, careful, PREVIOUS_PAGE_RE.fullmatch)


def has_previous_reports_page(page) -> bool:
    return next(_pagination_controls(page, _is_previous_page_control), None) is not None


def _is_pagination_control(old, careful, matches) -> bool:
    if not old or not careful:
        return False
    own = [str(n) for n in old if str(n).strip()]
    if careful.get("shows"):
        own.append(str(careful["shows"]))
    own = [n for n in own if n.strip()]
    if not own:
        return False
    named = [str(n) for n in careful.get("named") or []]
    return (all(matches(n) for n in own)
            and not any(_forbidden(n) for n in own + named))


def more_reports(page, view: Reports) -> bool:
    """The list's next page, by its own next-page control, added to `view`.
    True when a new page came and every answer could be read."""
    listening = _ListAnswers(page)
    try:
        if not view.on_load(page) or not next_reports_page(page):
            return False
        view.forward += 1
        _wait_for_list(page, listening, REPORTS_WAIT_MS)
    finally:
        listening.stop()
    load = _reports_load(page)
    if view.take(listening.by_load.get(load, ())) > 0 and not view.unread:
        view.load = load
        return True
    return False


def _wait_for_report_rows(page, load: float, before, checked) -> bool:
    """Wait for the table to replace the rows shown before the press."""
    waited = 0
    while load == _reports_load(page):
        rows = _drawn_rows(page)
        if rows and rows != before and (not checked or rows == checked):
            return True
        if waited >= REPORTS_WAIT_MS or not _pause(page, 500):
            break
        waited += 500
    return False


def show_report_page(page, view: Reports, target: int) -> bool:
    """Return to a page of the checked list using its own pagination.
    Either direction can redraw the checked rows from the page's cache."""
    if not view.on_load(page):
        return False
    if target == view.current:
        return True
    step = 1 if target > view.current else -1
    allowed = is_next_page_control if step == 1 else _is_previous_page_control
    listening = _ListAnswers(page)
    try:
        while view.current != target:
            listening.by_load.clear()
            listening.requested = False
            index = view.current + step
            before = _drawn_rows(page)
            cached_rows = view.checked_rows.get(index)
            if cached_rows == before:
                cached_rows = None
            if not _press_pagination(page, allowed) or not _wait_for_list(
                    page, listening, REPORTS_WAIT_MS, cached_rows=cached_rows, cached_load=view.load):
                return False
            load = _reports_load(page)
            if load is None:
                return False
            got = listening.by_load.get(load)
            if got:
                if not _wait_for_report_rows(page, load, before, cached_rows):
                    return False
                reread = Reports(page)
                reread.take(got)
                if reread.unread or reread.pages != [view.pages[index]]:
                    return False
            elif load != view.load or listening.requested:
                return False
            view.load = load
            view.current = index
    except PlaywrightError:
        return False
    finally:
        listening.stop()
    return True


class Listing(list):
    """A business account's statements, each a RawDoc, and what was left
    out. `whole` says every page of the list was read, `counts` how many
    reports were read as each kind (read_row), and `unread` the facts of
    each report refused because this app could not read it (row_facts).
    `view` is the list as the tab was left showing it."""

    def __init__(self, docs=(), whole=True, counts=None, unread=(), view=None):
        super().__init__(docs)
        self.whole = whole
        self.counts = dict(counts or {})
        self.unread = list(unread)
        self.view = view
        # Read from the reports page of a personal account whose monthly
        # list is absent or empty, where PayPal makes a statement on request.
        self.on_request = False


# A UTC time as the list may give it, to the minute.
_UTC_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[Tt ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?:[Zz]|\+00:?00)$")


def _made_maybe_running(created, last_day: str) -> bool:
    """Whether a report may have been made before its period's last day
    ended, in the account's time zone, which the list does not give. The
    list gives the made day, sometimes with a time, in UTC. The last day
    ends at the latest at noon UTC the day after (UTC-12), so a report made
    then or later was made after the period everywhere. Given only a day,
    one made by the day after the last day may still be from a running
    period. A made day this app cannot read counts as after, as before."""
    end = date.fromisoformat(last_day) + timedelta(days=1)
    plain = _plain(created)
    timed = _UTC_TIME.match(plain.strip()) if isinstance(plain, str) else None
    try:
        if timed:
            day = date.fromisoformat(timed.group(1))
            return (day, int(timed.group(2)), int(timed.group(3))) < (end, 12, 0)
        made = _days_of(plain)
        return len(made) == 1 and date.fromisoformat(made[0]) <= end
    except ValueError:
        return False


def listing_of(view: Reports) -> Listing:
    """The statements every page of the list read holds, newest first, each
    once. A report is kept by its days and any Bis end time. Extra reports
    that may have been made while a period was running or that name only
    the same made day count as reports this app could not tell apart."""
    rows, taken, docs, unread = set(), set(), [], []
    running, repeated = set(), []
    # The ids of the ready reports taken for each period, so one report the
    # list gives twice, with a field changed by a refresh, is not two copies.
    ids = {}
    counts = {k: 0 for k in (READY, NOT_READY, OTHER_TYPE, UNREAD_TYPE, UNREAD_STATUS,
                             UNREAD_PERIOD, UNREAD_SAME_DAY)}
    for reports, _more in view.pages:
        for row in reports:
            mark = _fingerprint(row)
            if mark in rows:
                continue
            rows.add(mark)
            verdict, period = read_row(row)
            if verdict == READY:
                if period.start:
                    if _made_maybe_running(row.get("createdOn"), period.end):
                        running.add(period)
                rid = _plain(row.get("id"))
                rid = rid if isinstance(rid, (str, int)) and rid != "" else None
                if rid is not None and rid in ids.get(period, ()):
                    continue
                if rid is not None:
                    ids.setdefault(period, set()).add(rid)
                if period in taken:
                    if period.start:
                        repeated.append((period, row))
                        continue
                    verdict = UNREAD_SAME_DAY
            counts[verdict] += 1
            if verdict == READY:
                taken.add(period)
                docs.append(RawDoc(title=period.title(), date_text=period.date,
                                   href=period.href(), text="PayPal " + period.title(),
                                   period=period.covers()))
            elif verdict.startswith("unread"):
                unread.append(row_facts(row, verdict))
    for period, row in repeated:
        if period in running:
            counts[UNREAD_SAME_RANGE] = counts.get(UNREAD_SAME_RANGE, 0) + 1
            unread.append(row_facts(row, UNREAD_SAME_RANGE))
        else:
            counts[READY] += 1
    docs.sort(key=lambda d: d.date_text, reverse=True)
    return Listing(docs, whole=view.whole, counts=counts, unread=unread, view=view)


def why_unlisted(page, view: Reports, landed: str = "") -> Exception:
    """Why the business statements list did not come, as the exception a run
    stops on. `landed` is the address the statements address landed on
    before, said when the business statements page did not open at all."""
    url = page.url or ""
    if not landed and (url == "about:blank" or url.startswith("chrome-error:")):
        return ReportsUnread(page_named(REPORTS_PAGE), seen=view.seen, browser=True)
    if looks_signed_out(page):
        return SessionExpired("PayPal showed a sign-in page")
    if detect_security_challenge(page):
        return SessionExpired("PayPal showed a security check")
    if on_reports(page):
        return ReportsUnread(page_named(page.url or ""), seen=view.seen)
    if not is_safe_url(url) and landed:
        # Where PayPal had sent the tab before is what can be said.
        url = landed
    if is_safe_url(url):
        return SentElsewhere(page_named(url), business=is_business_page(url), reports=True,
                             stayed=view.stayed_at == (page.url or ""))
    return SessionExpired("the PayPal business statements page did not open")


def read_through(page, view: Reports) -> bool:
    """Page `view` forward by the list's own next-page control until PayPal
    says no more follow, or none can be pressed. True when the whole list
    was read."""
    while view.more is True and not view.unread and len(view.pages) < REPORTS_MAX_PAGES:
        _remember_report_rows(page, view)
        if not more_reports(page, view):
            break
    if view.whole and view.forward:
        _remember_report_rows(page, view)
    return view.whole


def _remember_report_rows(page, view: Reports) -> None:
    rows = _drawn_rows(page)
    if rows:
        view.checked_rows[view.current] = rows


def business_statements(page, landed: str = "", page_forward: bool = True) -> Listing:
    """A business account's statements, from the answer its statements page
    gets for its list, every page of it, each later page by the list's own
    next-page control. Raises why_unlisted's exception when no list came."""
    view = open_reports(page)
    if not view.listed:
        raise why_unlisted(page, view, landed)
    if page_forward:
        read_through(page, view)
    return listing_of(view)


def _index_in(reports, ref: Period) -> int:
    """Where the ready statement `ref` names is in one page of the list, or
    -1 when it is not there as a ready PDF."""
    for i, row in enumerate(reports):
        verdict, period = read_row(row)
        if verdict == READY and period == ref:
            return i
    return -1


def periods_for_days(view: Reports, ref: Period) -> dict[Period, bool]:
    """Each PDF period covering these days and whether it is ready. An
    expired report can still be the one a previous run saw or saved."""
    periods = {}
    if not ref.start:
        return periods
    for rows, _ in view.forward_pages or view.pages:
        for row in rows:
            status, other = read_row(row)
            if status == NOT_READY:
                other = period_of(row)
            if other and (other.start, other.end) == (ref.start, ref.end):
                periods[other] = status == READY or periods.get(other, False)
    return periods


# The words of each row of the drawn list in order, read the way a person
# sees them.
ROWS_JS = r"""(sel) => [...document.querySelectorAll(sel)].map(
  (tr) => (tr.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 600))"""

# A control read with care. What it shows, its words as a person sees them,
# and every name it answers to, its own and those of anything inside it.
CAREFUL_JS = r"""(el) => {
  const tidy = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const named = [];
  const add = (v) => { v = tidy(v); if (v) named.push(v); };
  add(el.getAttribute('aria-label'));
  add(el.getAttribute('title'));
  const by = el.getAttribute('aria-labelledby');
  if (by) for (const id of by.split(/\s+/)) {
    const n = document.getElementById(id);
    if (n) add(n.innerText || n.textContent);
  }
  for (const inner of el.querySelectorAll('[aria-label], [title], img[alt]')) {
    add(inner.getAttribute('aria-label'));
    add(inner.getAttribute('title'));
    add(inner.getAttribute('alt'));
  }
  return {shows: tidy(el.innerText), named};
}"""


def _forbidden(label: str) -> bool:
    return bool(FORBIDDEN_CONTROL_RE.search(label) or SETTINGS_CONTROL_RE.search(label)
                or AUTH_CONTROL_RE.search(label))


def read_twice(el) -> Tuple[list, Optional[dict]]:
    """A control's labels read the old way, each label it carries
    (controls.control_labels), and read with care (CAREFUL_JS), None when it
    would not answer."""
    old = control_labels(el)
    try:
        careful = el.evaluate(CAREFUL_JS)
    except Exception:
        careful = None
    return old, careful if isinstance(careful, dict) else None


def is_download_control(old, careful) -> bool:
    """Whether a control is a statement's Download control by both of its
    readings. Read the old way, every label it carries passes the guard and
    one says Download. Read with care, what it shows says Download and
    passes the guard, and no name it answers to, its own or an icon's
    inside it, is one the guard forbids. A control that will not answer
    either way is not one."""
    if not old or careful is None:
        return False
    if not all(is_safe_control(label) for label in old):
        return False
    if not any(DOWNLOAD_LABEL_RE.match(label) for label in old):
        return False
    shows = str(careful.get("shows") or "")
    if not (DOWNLOAD_LABEL_RE.match(shows) and is_safe_control(shows)):
        return False
    return not any(_forbidden(str(name)) for name in careful.get("named") or [])


def _drawn_rows(page) -> List[str]:
    try:
        rows = page.evaluate(ROWS_JS, ROW_SELECTOR)
    except Exception:
        return []
    rows = [str(r or "") for r in rows] if isinstance(rows, list) else []
    # The list can answer while the table still shows a loading placeholder.
    if any(re.fullmatch(r"loading(?:\s*(?:\.\.\.|…))?", row, re.I) for row in rows):
        return []
    return rows


def _table_drawn(page, wait_ms: int = 10000) -> bool:
    try:
        page.locator(ROW_SELECTOR).first.wait_for(state="attached", timeout=wait_ms)
        return True
    except Exception:
        return False


def choose_row(rows, ref: Period, *, other_end_times=()) -> Tuple[int, int, str]:
    """Which drawn row is the statement's, as (its place among the rows, how
    plainly it names the days, why none is), found by the days the rows'
    words name and never by a position. A row naming a kind of file other
    than a PDF is never it. When more than one row names the days, the one
    naming them plainly, by its month's name or its first and last day, is
    it only when no other names them as plainly, and otherwise none is. The
    place a statement has in the list's answer decided between them once,
    and a table drawn in another order sent July's press to August's row."""
    named = [(i, ref.named_in(words, other_end_times=other_end_times)) for i, words in enumerate(rows)
             if not OTHER_KIND_RE.search(words)]
    named = [(i, level) for i, level in named if level]
    if len(named) > 1:
        plain = [(i, level) for i, level in named if level >= 2]
        if len(plain) != 1:
            return -1, 0, MANY_ROWS
        named = plain
    if not named:
        return -1, 0, NO_ROW
    return named[0][0], named[0][1], ""


@dataclass(frozen=True)
class ReportRequest(DocumentRequest):
    end_time: str = ""
    other_end_times: frozenset[str] = frozenset()


def statement_request(page, ref: Period, view: Reports,
                      rivals=()) -> Tuple[Optional[ReportRequest], str]:
    """Everything up to the press, for the business statement `ref` names,
    or None and why not, in words of this app's own.

    The statement is found in the checked list, and its page shown again
    when the tab is on another. A forward-only list is paged from its
    checked first page, comparing each later page as it comes. Its row is
    found in the drawn table by the days its words name (choose_row). In
    that row, the one control whose two readings both call it Download
    (is_download_control, which holds every label to is_safe_control) is
    the one pressed. At the moment of the press the rows are read again and
    the whole choice made again, and it has to come to the same row naming
    the days as plainly, and the control has to read the same."""
    if view.forward_pages:
        while _index_in(view.drawn, ref) < 0:
            if view.more is False:
                return None, NOT_LISTED
            if view.more is not True or len(view.pages) >= REPORTS_MAX_PAGES \
                    or not more_reports(page, view) \
                    or view.pages != view.forward_pages[:len(view.pages)]:
                raise ReportsCutShort(page_named(page.url or ""), seen=view.seen)
    else:
        target = next((i for i, (rows, _) in enumerate(view.pages) if _index_in(rows, ref) >= 0), None)
        if target is None:
            return None, NOT_LISTED
        if not show_report_page(page, view, target):
            if not on_reports(page):
                raise why_unlisted(page, view)
            raise ReportsCutShort(page_named(page.url or ""), seen=view.seen)
    rows = _drawn_rows(page) if _table_drawn(page) else []
    if not rows:
        return None, NO_ROWS
    others = frozenset(p.end_time for p in periods_for_days(view, ref) if p != ref)
    chosen, level, why = choose_row(rows, ref, other_end_times=others)
    if chosen < 0:
        return None, why
    clocks = ref.printed_end_times(rows[chosen]) if not ref.end_time else set()
    end_time = ref.end_time or next(iter(clocks), "")
    row = page.locator("table tbody tr").nth(chosen)
    controls = row.locator("button, a[href], [role='button'], [role='link']")
    try:
        count = min(controls.count(), 12)
    except Exception:
        count = 0
    found = [controls.nth(j) for j in range(count)
             if is_download_control(*read_twice(controls.nth(j)))
             and is_plain_press(controls.nth(j))]
    if len(found) != 1:
        return None, (NO_CONTROL if not found else MANY_CONTROLS)
    control = found[0]

    def press():
        # Armed first, so a PDF the page builds for this press is kept.
        blob_capture.arm(page)
        # The choice made again on the rows as they are drawn now. A row
        # drawn again since it was chosen can hold another statement in the
        # same place, one that ends on the same day included, and a control
        # can be given another label.
        current = _drawn_rows(page)
        if (choose_row(current, ref, other_end_times=others)[:2] != (chosen, level)
                or (not ref.end_time and ref.printed_end_times(current[chosen]) != clocks)):
            raise RuntimeError("the rows no longer choose this statement's row")
        if not is_download_control(*read_twice(control)) or not is_plain_press(control):
            raise RuntimeError("the control no longer reads as its Download")
        view.require_load(page)
        control.click(timeout=8000)

    return ReportRequest(trigger=press, expect=ref.identity(), rivals=tuple(rivals),
                         close_new_tabs=True, hints=(DOWNLOAD,), end_time=end_time,
                         other_end_times=others), ""


def is_reports_file(href: str) -> bool:
    """Whether an address is one the business statements page may have
    saved a statement from, a path under /reports/ on www.paypal.com, with
    no step back out of it. Anything else the page's link pointed at is
    never asked for, whatever the host."""
    try:
        u = urlparse(href or "")
    except ValueError:
        return False
    if not (is_safe_url(href) and u.hostname == "www.paypal.com"
            and u.path.startswith(REPORTS_ROOT)):
        return False
    return not any(unquote(part) in (".", "..") for part in u.path.split("/"))


def taken_from_the_page(page, out_path) -> Optional[bytes]:
    """The statement a press handed over, read from the page, for when no
    download arrived. Only when the page clicked exactly one link with a
    download mark since the press was armed. A blob it made is read from
    the page's own memory (blob_capture), and an address under /reports/ on
    www.paypal.com (is_reports_file) is asked for once more from inside the
    page, a GET that follows no redirect (capture.ask_again). Nothing else
    is asked for. Only a PDF is kept, and never the name the page gave it,
    which holds the account's id."""
    links = blob_capture.saved_links(page) or []
    if len(set(links)) != 1:
        return None
    href = links[0]
    if href.startswith("blob:"):
        kept = blob_capture.take(page, urls=[href])
        return kept[0] if kept else None
    if not is_reports_file(href):
        return None
    held = Path(out_path).parent / (Path(out_path).name + ".asking")
    try:
        if capture.ask_again(page, [("GET", href)], held, is_safe_url):
            data = held.read_bytes()
            return data if data[:5] == b"%PDF-" else None
    except OSError as e:
        log.info("could not read what was asked for again: %s", type(e).__name__)
    finally:
        try:
            held.unlink(missing_ok=True)
        except OSError:
            pass
    return None


# ---------------------------------------------------------------------------
# Diagnose. What the list answers, as counts and shapes, and the page's own
# controls with the guard's verdict on each. No screenshot, digits masked,
# nothing clicked and nothing downloaded.
# ---------------------------------------------------------------------------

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
    for role in ("link", "button", "tab"):
        try:
            loc = page.get_by_role(role)
            for i in range(min(loc.count(), 80)):
                el = loc.nth(i)
                try:
                    text = (el.inner_text(timeout=300) or "").strip() or \
                        (el.get_attribute("aria-label") or "").strip()
                except Exception:
                    text = ""
                if text:
                    controls.append({"role": role, "text": redact(text)[:60],
                                     "safe": is_safe_control(text)})
        except Exception:
            pass
    out["controls"] = controls
    return out


def survey(page, dwell_ms: int = 2000, max_follow: int = 0) -> Tuple[dict, List[RawDoc] | ListRefused | None]:
    """The statements page and what the list answers, without downloading
    anything. Diagnose reuses the monthly list or its refusal. Nothing
    is clicked."""
    report = {"page": _page_summary(page), "accounts": [], "api": {}}
    docs = None
    try:
        r = _get(page, LIST_API, soft_403=True)
        answer = r.get("json") if isinstance(r.get("json"), dict) else {}
        items = statements_in(answer)
        report["api"]["statements"] = {
            "status": r.get("status"), "months": len(items),
            "newest": items[0]["date"] if items else "",
            "oldest": items[-1]["date"] if items else "",
            "shape": _shape(answer.get("data") or {})}
        try:
            docs = _monthly_docs(_statements_from_answer(r))
        except ListRefused as e:
            docs = e
    except Exception as e:
        report["error"] = str(e)[:200]
    return report, docs


def _value_shape(value):
    """A value of the list's answer the way Diagnose keeps it, a string as
    it is and an object's strings by key, so the file it is written to
    shapes every word off the list and every digit. A number is said to be
    one and nothing more."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return value[:80]
    if isinstance(value, dict):
        return {str(k)[:40]: _value_shape(v) if not isinstance(v, (dict, list)) else "nested"
                for k, v in list(value.items())[:10]}
    if isinstance(value, list):
        return [_value_shape(v) if not isinstance(v, (dict, list)) else "nested"
                for v in value[:4]]
    return type(value).__name__


def _row_survey(row) -> dict:
    """One report of the list as Diagnose keeps it. What it reads as, its
    status and kind of file as this app's own categories, whether its type
    and action name anything, and its duration and createdOn as written,
    which the file keeps only as shapes and words on its fixed list. Never
    a word the page supplied beyond those, and never its id."""
    verdict, _period = read_row(row)
    row = row if isinstance(row, dict) else {}
    return {"reads_as": verdict,
            "status": status_of(row) or "unknown status",
            "type": type_of(row) or "unknown type",
            "kind": "named" if _words_of(row.get("type")) else "none",
            "action": "named" if _words_of(row.get("action")) else "none",
            "period": _value_shape(row.get("duration")),
            "created": _value_shape(row.get("createdOn"))}


# The drawn list's shape, and every link with a download mark on the page,
# by its address alone.
TABLE_JS = r"""(sel) => {
  const rows = [...document.querySelectorAll(sel)];
  return {tables: document.querySelectorAll('table').length,
          rows: rows.length,
          cells: rows.slice(0, 5).map((tr) => tr.children.length),
          links: [...document.querySelectorAll('a[download]')].slice(0, 5)
                   .map((a) => a.getAttribute('href') || '')};
}"""


def link_kind(href: str) -> dict:
    """What a link's address is, a blob of the page's own, a data address,
    an address of a site or one relative to the page, and its path when it
    has one. Never its query and never the name the link gives its file."""
    href = str(href or "")
    if not href:
        return {"kind": "none"}
    for kind in ("blob", "data"):
        if href.startswith(kind + ":"):
            return {"kind": kind}
    try:
        u = urlparse(href)
    except ValueError:
        return {"kind": "other"}
    if u.scheme in ("http", "https"):
        return {"kind": u.scheme, "on_paypal": is_safe_url(href), "path": u.path[:120]}
    if href.startswith("/"):
        return {"kind": "relative", "path": u.path[:120]}
    return {"kind": "other"}


def _control_survey(el) -> dict:
    old, careful = read_twice(el)
    return {"labels": old[:3],
            "shows": (careful or {}).get("shows", "")[:60] if careful else None,
            "named": ((careful or {}).get("named") or [])[:4] if careful else None,
            "safe": [is_safe_control(label) for label in old[:3]],
            "download": is_download_control(old, careful)}


def _ready_row_survey(page, view: Reports) -> dict:
    """For the first statement the list holds as ready, how many drawn rows
    name its days, what the first of those rows says, and what each control
    in it reads as, both ways. Nothing is pressed."""
    ref = None
    for row in view.drawn:
        verdict, period = read_row(row)
        if verdict == READY:
            ref = period
            break
    if ref is None:
        return {"found": False}
    rows = _drawn_rows(page)
    named = [i for i, words in enumerate(rows) if ref.named_in(words)]
    out = {"found": True, "monthly": ref.month() is not None, "rows_naming_it": len(named),
           "position": _index_in(view.drawn, ref)}
    if not named:
        return out
    out["row"] = rows[named[0]][:300]
    controls = page.locator(ROW_SELECTOR).nth(named[0]).locator(
        "button, a[href], [role='button'], [role='link']")
    try:
        count = min(controls.count(), 12)
    except Exception:
        count = 0
    out["controls"] = [_control_survey(controls.nth(j)) for j in range(count)]
    return out


def survey_business(page) -> dict:
    """The business statements page and what its list answers, for Diagnose,
    without pressing anything. The page is loaded by its address and its own
    list answer read as it loads. Kept are the answer's keys and types, how
    many reports came and whether more follow, each report's status, kind
    of file and days as written, how the drawn table is laid out, whether
    the page holds a link with a download mark and what kind of address it
    has, and for one ready statement what its Download control reads as,
    both ways. Never a report's id, and never a file's name. The file this
    goes into shapes every word off PaperPull's list and every digit."""
    view = open_reports(page)
    out = {"landed": page_named(page.url or ""), "on_statements_page": on_reports(page),
           "signed_out": looks_signed_out(page),
           "challenge": bool(detect_security_challenge(page)),
           "answers": view.seen, "answers_unread": view.unread, "listed": view.listed}
    if view.listed:
        out["answer"] = _shape(view.first)
        out["has_more"] = "unknown" if view.more is None else view.more
        out["rows"] = len(view.drawn)
        out["row_keys"] = sorted({str(k)[:40] for r in view.drawn for k in r})[:30]
        out["rows_read"] = [_row_survey(r) for r in view.drawn[:60]]
        out["counts"] = listing_of(view).counts
    try:
        table = page.evaluate(TABLE_JS, ROW_SELECTOR)
    except Exception:
        table = {}
    table = table if isinstance(table, dict) else {}
    out["table"] = {"tables": table.get("tables", 0), "rows": table.get("rows", 0),
                    "cells": table.get("cells", []),
                    "links": [link_kind(h) for h in table.get("links", [])]}
    try:
        nexts = page.locator(PAGINATION_SELECTOR)
        out["table"]["next_controls"] = [
            {"labels": control_labels(nexts.nth(i))[:2],
             "pages_forward": any(is_next_control(x) for x in control_labels(nexts.nth(i)))}
            for i in range(min(nexts.count(), 6))]
    except Exception:
        out["table"]["next_controls"] = []
    out["ready_row"] = _ready_row_survey(page, view)
    return out


def expand_all(page) -> None:
    """Nothing to expand. The list comes from the page's own endpoint."""


def scroll_full_page(page, rounds: int = 0, delay_ms: int = 0) -> None:
    """Nothing to scroll. The list comes from the page's own endpoint."""
