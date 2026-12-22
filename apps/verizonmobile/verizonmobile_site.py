"""ALL verizon.com selectors, URLs, and page behavior live here, for the
WIRELESS side of My Verizon. The Fios side has its own app, apps/verizon.

When Verizon changes its site, repair this file only.

STATUS. CONFIRMED on a real account on 2026-10-29 (24 bills, issue #31),
with nothing pressed by the app. A signed-in survey showed what follows.

  * Bill & payment history, /digital/nsa/secure/ui/bill/history/, asks
    GET /digital/nsa/secure/gw/bill/billpaymenthistory/bill_history with
    headers of its own (channelId, session_id and others). The answer's
    body.billingHistory.billCycle lists every cycle My Verizon keeps (24),
    each with billEndDate (MM/DD/YYYY), though the page draws nine until
    Show more. Each cycle offers "Review bill" and "Review bill PDF". The
    answer's body.billingHistory.address names the account, its
    accountNumber among the rest.
  * "Review bill PDF" opens GET
    /digital/nsa/secure/gw/bill/billpaymenthistory/bill_pdfdoc?
    startMonthDate=<billEndDate>&channelId=<the page's channelId header>
    in a new tab, application/pdf, a body starting %PDF, with the
    session's cookies and nothing else. That address names no account, so
    it gives the bill of whichever account the session shows.
  * So a run opens the history page by its address, takes the page's own
    bill_history answer and channelId, and asks each cycle's bill_pdfdoc
    from inside the page. Nothing is clicked, and Diagnose follows nothing.
  * A bill is known by its account and its end date,
    bill-4321-00001-2026-10-11, the last four digits of the account number
    with the suffix after its hyphen, then the day. The history is read
    again for each bill, and a bill is asked for only when the account
    the history shows is the one it was listed under.
  * --login opens a real Edge or Chrome, since verizon.com runs bot
    protection that walls the Playwright build of Chromium.

SAFETY (this is a phone account with a card on file).
  This module is strictly READ-ONLY. It opens the bill history, reads the
  list of past bills, and saves the PDFs Verizon already generated. It
  activates no control at all, so it never pays a bill, enrolls in autopay
  or paperless, changes a plan, adds a line, upgrades or trades in a
  device, suspends or restores service, moves a number, or edits any
  setting. FORBIDDEN_CONTROL_RE and SAFE_DOC_CONTROL_RE stay for Diagnose,
  which says what the guard would make of each control it sees and
  presses none. There is no code here that submits a form or confirms a
  dialog.
"""
from __future__ import annotations

import logging
from datetime import date as _date
from urllib.parse import parse_qs, urlencode, urlsplit
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from paperpull_core import shared_folder
from paperpull_core import intake, refused
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE

# Everything on its way into a diagnostic file goes through here. It
# lives in core because seventeen apps each had their own copy and
# they drifted into three different versions.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.redact import private_words as _private_words
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.api_census import shape_of as _shape
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import checked as _checked_date
from paperpull_core.dates import full_year as _full_year
from paperpull_core.words import words_for as _words_for
from paperpull_core.characters import whole_json

log = logging.getLogger("verizonmobile_docs.site")


def _words():
    """This app's own words for paperpull_core.words, from what its source
    calls it, for saying what covered a control."""
    return _words_for("Verizon Mobile", sys.modules[__name__])


BASE = "https://www.verizon.com"
# The host the history answer and every bill's PDF come from.
HOST = "www.verizon.com"
HISTORY_PATH = "/digital/nsa/secure/ui/bill/history/"
HISTORY_URL = BASE + HISTORY_PATH
HISTORY_API_PATH = "/digital/nsa/secure/gw/bill/billpaymenthistory/bill_history"
PDF_PATH = "/digital/nsa/secure/gw/bill/billpaymenthistory/bill_pdfdoc"
BILLING_URL = HISTORY_URL
URLS = {
    "home": f"{BASE}/digital/nsa/secure/ui/",
    # Bill & payment history sends a signed-out person through Verizon's
    # sign-in and back.
    "login": HISTORY_URL,
    "documents": HISTORY_URL,
    "statements": HISTORY_URL,
}

# Sign-in is on secure.verizon.com, a subdomain, so it is inside the
# allowlist. A page whose path says sign-in is still treated as signed out.
LOGIN_URL_MARKERS = ["/login", "/signin", "/sign-in", "/auth", "/mfa",
                     "/verification", "/challenge", "/idp/", "/account/login"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a wireless carrier. Never pay, never change
# service, never touch a device or a number, never edit the account. Nothing
# in a run presses a control, so these say only, in Diagnose, what the guard
# would make of each control the page shows.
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
    r"(download|view|open|print|\bpdf\b|statement|document|\bbill\b|bills\b|"
    r"invoice|history|see\s+(more|all|older)|show\s+(more|all|older)|load\s+more)", re.I)

# The page's own controls for one cycle's bill, as the survey saw them.
# Diagnose marks them, and nothing presses them.
BILL_CONTROL_RE = re.compile(r"^\s*review\s+bill(\s+pdf)?\s*$", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "two-factor",
    "two-step", "authenticator", "confirm your identity", "verify your identity",
    "we sent a code", "device approval", "approve this login", "unusual",
    "are you a robot", "captcha", "let's verify", "check your email",
    "check your phone", "your session has expired", "log back in",
    "access denied", "reference #",   # the bot wall, when it fires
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
    from urllib.parse import parse_qsl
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
        if page.get_by_text(re.compile(r"^Review bill PDF$")).count() > 0:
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
# The bill history and each bill's PDF, asked the way the page asks them.
# ---------------------------------------------------------------------------
_END_DATE_RE = re.compile(r"([0-9]{2})/([0-9]{2})/([0-9]{4})")
_CHANNEL_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
# A wireless account number as the answer writes it, the account's digits
# and the suffix after its hyphen, "987654321-00001".
ACCOUNT_RE = re.compile(r"([0-9]{6,15})(?:-([0-9]{1,6}))?")
# A bill's id, its account's last four digits with the suffix, and its day.
BILL_ID_RE = re.compile(r"bill-([0-9]{4}(?:-[0-9]{1,6})?)-([0-9]{4}-[0-9]{2}-[0-9]{2})")
MAX_LIST_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 25 * 1024 * 1024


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
    # The cycle's bill end date as the API writes it, MM/DD/YYYY, which is
    # what a bill's PDF is asked for by. Not recorded.
    end_date: str = ""


class ListStopped(Exception):
    """The list has a part this could not read, so what was read is not all
    of it. `docs` holds what was read before it stopped."""

    def __init__(self, why: str, docs=None):
        super().__init__(why)
        self.docs = list(docs or [])


class SessionExpired(Exception):
    """Verizon answered as a signed-out session."""


class OtherAccountShown(Exception):
    """The bill history shows another account than the one a bill was
    listed under. A bill's PDF address names no account, so it would be
    that other account's bill. Every bill of the one wanted would meet the
    same, so the run stops once, naming both accounts by their ends."""

    def __init__(self, wanted: str, shown: str):
        super().__init__(f"the bill history shows the account ending {shown}, "
                         f"and the bill is of the one ending {wanted}")
        self.wanted, self.shown = wanted, shown


@dataclass
class _History:
    answer: dict
    # The channelId header the page's own request carried.
    channel_id: str


def _is_history_answer(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.netloc == HOST and parts.path == HISTORY_API_PATH


def _open(page, timeout_ms: int = 45000) -> _History:
    """Open Bill & payment history by its address and take the bill history
    the page itself asks for, with the channelId its own request carries.
    Raises SessionExpired when the site shows its sign-in and ListStopped
    when the page never asks. Nothing is pressed."""
    got = []

    def seen(resp):
        try:
            if not got and _is_history_answer(resp.url) and resp.request.method == "GET":
                got.append(resp)
        except Exception:
            pass

    page.on("response", seen)
    try:
        try:
            page.goto(HISTORY_URL, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            log.info("opening Bill & payment history failed (%s)", type(e).__name__)
        waited = 0
        while not got and waited < timeout_ms:
            page.wait_for_timeout(250)
            waited += 250
    finally:
        try:
            page.remove_listener("response", seen)
        except Exception:
            pass
    if looks_signed_out(page):
        raise SessionExpired("Verizon showed its sign-in page")
    if not got:
        raise ListStopped("Bill & payment history did not ask for its bills")
    resp = got[0]
    if resp.status in (401, 403):
        raise SessionExpired("Verizon refused the bill history")
    if resp.status != 200:
        raise ListStopped(f"the bill history was answered with {resp.status}")
    try:
        answer = intake.json_of(resp, MAX_LIST_BYTES)
        channel = resp.request.all_headers().get("channelid") or ""
    except intake.TooLarge:
        raise ListStopped("the bill history answer is larger than any history")
    except Exception as e:
        raise ListStopped(f"the bill history answer could not be read ({type(e).__name__})")
    if not _CHANNEL_RE.fullmatch(channel):
        raise ListStopped("the page's own bill history request carried no channel")
    _keep_private(answer)
    return _History(answer=answer, channel_id=channel)


def _address(answer) -> dict:
    if not isinstance(answer, dict):
        return {}
    found = ((answer.get("body") or {}).get("billingHistory") or {}).get("address")
    return found if isinstance(found, dict) else {}


# What names the account holder in the answer, the account number and the
# name on the account. The street, the city and the ZIP code are left out,
# since a part of them such as "Main" turned "Maintenance" into
# "[name]tenance" in what is said, and ZIP+4 digits masked other numbers.
_PRIVATE_FIELDS = ("accountNumber", "accountName")


def _keep_private(answer) -> None:
    """Register the account number and the name on the account as private
    words, part by part, so nothing said or written by the run carries
    them. A part of four characters or more, or one with a digit, since
    "Li" or "Jo" would turn every word holding them into "[name]"."""
    addr = _address(answer)
    found = [addr[k] for k in _PRIVATE_FIELDS if isinstance(addr.get(k), str)]
    parts = {part for w in found for part in re.split(r"[\s,.#/-]+", w)
             if len(part) >= 4 or re.search(r"[0-9]", part)}
    if parts - set(_private_words()):
        set_private_words(_private_words() + sorted(parts - set(_private_words())))


def account_of(answer) -> str:
    """What a bill's id names its account by, the last four digits of the
    account number the history answer is for, with the suffix after its
    hyphen when it has one, "4321-00001". A history that names no account
    number of that shape stops the list, since its bills could not be told
    from another account's."""
    number = _address(answer).get("accountNumber")
    m = ACCOUNT_RE.fullmatch(number.strip()) if isinstance(number, str) else None
    if not m:
        raise ListStopped("the bill history names no account number")
    return m.group(1)[-4:] + (f"-{m.group(2)}" if m.group(2) else "")


def account_in(document_id) -> str:
    """The account a bill's id names, "4321-00001", or "" for an id of
    another shape."""
    m = BILL_ID_RE.fullmatch(str(document_id or ""))
    return m.group(1) if m else ""


def recorded_bill(document_id, iso_date) -> str:
    """The account a record's bill id names, "4321-00001", when the id is
    one download_bill can ask for, of the shape BILL_ID_RE reads and of
    the record's own day. "" otherwise, as for a record a build before
    0.62.0 wrote with no id (#249). A run and download_bill both ask this,
    so they agree on which records are bills."""
    m = BILL_ID_RE.fullmatch(document_id if isinstance(document_id, str) else "")
    if not m or m.group(2) != (iso_date or ""):
        return ""
    return m.group(1)


def account_shown(page) -> str:
    """The account Bill & payment history shows, named the way a bill's id
    names it, from the page's own answer. Raises SessionExpired or
    ListStopped as a read of the list does. Nothing is pressed."""
    return account_of(_open(page).answer)


def end_day(text) -> Optional[str]:
    """A cycle's billEndDate, "10/21/2026", as YYYY-MM-DD, or None."""
    m = _END_DATE_RE.fullmatch(str(text or "").strip())
    if not m:
        return None
    try:
        return _date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def bills_of(answer) -> List[RawDoc]:
    """RawDocs from the bill history answer, one per billing cycle, known by
    the account and the bill's end date. An answer that is not a bill
    history, names no account number or lists no cycle, a cycle whose end
    date is not a calendar date, or two cycles of one end date stops the
    list, carrying what was read before it. An empty history is not taken
    for one with no bills, since nothing tells it from an answer cut
    short."""
    if not isinstance(answer, dict):
        raise ListStopped("the bill history answer is not an object")
    if (answer.get("responseInfo") or {}).get("responseCode") not in ("00", "0", None):
        raise ListStopped("Verizon answered the bill history with an error code")
    cycles = (((answer.get("body") or {}).get("billingHistory") or {}).get("billCycle"))
    if not isinstance(cycles, list):
        raise ListStopped("the bill history answer holds no billing cycles")
    account = account_of(answer)
    if not cycles:
        raise ListStopped("the bill history lists no bills")
    docs: List[RawDoc] = []
    dates = set()
    for c in cycles:
        end = (c or {}).get("billEndDate") if isinstance(c, dict) else None
        iso = end_day(end)
        if not iso:
            raise ListStopped("a bill's end date is not a calendar date", docs)
        if iso in dates:
            raise ListStopped("two bills carry one end date", docs)
        dates.add(iso)
        title = f"Verizon Mobile Bill {iso}"
        docs.append(RawDoc(title=title, date_text=iso, href=PDF_PATH, text=title,
                           row_index=len(docs), kind="statement",
                           document_id=f"bill-{account}-{iso}", end_date=str(end)))
    return docs


def pdf_url(end_date: str, channel: str) -> str:
    """The address a cycle's PDF is asked from, the one the page's own
    Review bill PDF opens, or "" when either part is not one."""
    if not _END_DATE_RE.fullmatch(end_date or "") or not _CHANNEL_RE.fullmatch(channel or ""):
        return ""
    url = f"{BASE}{PDF_PATH}?" + urlencode({"startMonthDate": end_date, "channelId": channel})
    return url if is_pdf_url(url) else ""


def is_pdf_url(url: str) -> bool:
    """True only for the bill PDF address on www.verizon.com with exactly
    its two parameters, each of the right shape."""
    if not is_safe_url(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    q = parse_qs(parts.query)
    return (parts.netloc == HOST and parts.path == PDF_PATH and not parts.fragment
            and set(q) == {"startMonthDate", "channelId"}
            and bool(_END_DATE_RE.fullmatch(q["startMonthDate"][0]))
            and bool(_CHANNEL_RE.fullmatch(q["channelId"][0])))


def goto_documents(page) -> bool:
    """Open Bill & payment history and take its bill list. False when it
    showed the sign-in page or never asked."""
    try:
        _open(page)
        return True
    except (SessionExpired, ListStopped) as e:
        log.info("Bill & payment history did not open: %s", type(e).__name__)
        return False


def bill_list_opens(page) -> bool:
    """Whether the bill history opened and could be read whole, which only
    a signed-in page allows."""
    try:
        collect_download_docs(page)
        return True
    except (SessionExpired, ListStopped) as e:
        log.info("the bill history could not be read: %s", type(e).__name__)
        return False


def scroll_full_page(page, rounds: int = 8, delay_ms: int = 600) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(delay_ms)
    except Exception:
        pass


def expand_all(page) -> None:
    """Nothing to press. The API's answer holds every cycle, even those the
    page shows only after Show more."""
    return None


def collect_download_docs(page) -> List[RawDoc]:
    """Every bill in the bill history, from the page's own answer. Nothing
    is pressed. A list that cannot be read whole raises ListStopped
    holding what was read, and a signed-out session raises SessionExpired,
    so the engine never takes a part of the history for all of it."""
    return bills_of(_open(page).answer)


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


def _fetch(page, url: str, out_path: Path, trace: Optional[list]) -> bool:
    """GET a bill's PDF address from inside the signed-in page, the way its
    Review bill PDF opens it, and keep the body only when it is a PDF. A
    401, a 403, a redirect, or a page or JSON where the PDF should be
    raises SessionExpired, for download_bill to tell a sign-out from this
    bill's refusal. Any other answer that is not a PDF is False."""
    if not is_pdf_url(url):
        if trace is not None:
            trace.append({"note": "no pdf address"})
        return False
    try:
        got = intake.evaluate(page, _PDF_JS, [url, MAX_PDF_BYTES], limit=MAX_PDF_BYTES) or {}
    except intake.TooLarge:
        if trace is not None:
            trace.append({"note": "too large for a bill"})
        return False
    except Exception as e:
        log.info("fetching the bill failed (%s)", type(e).__name__)
        if trace is not None:
            trace.append({"note": "fetch failed", "error": type(e).__name__})
        return False
    ctype = str(got.get("type") or "").split(";", 1)[0].strip().lower()
    if trace is not None:
        trace.append({"note": "fetched", "host": HOST, "status": got.get("status"), "type": ctype[:30]})
    if got.get("redirected") or got.get("status") in (401, 403):
        raise SessionExpired("Verizon refused the bill")
    if got.get("too_big"):
        if trace is not None:
            trace.append({"note": "too large for a bill"})
        return False
    if got.get("status") != 200 or not got.get("b64"):
        return False
    try:
        data = intake.decode(got["b64"], validate=True, limit=MAX_PDF_BYTES)
    except Exception:
        return False
    if data[:5] != b"%PDF-":
        if data.lstrip()[:1] in (b"<", b"{", b"["):
            raise SessionExpired("Verizon answered a bill with a page")
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shared_folder.write_bytes(out_path, data)
    return True


def download_bill(page, dl_dir, iso_date: str, out_path, title: str = "",
                  trace: Optional[list] = None, document_id: str = "") -> bool:
    """Save the bill discovery recorded as `document_id`, its account and
    its end date. The bill history is read again from the page, and the
    bill is fetched only when the history shows the account it was listed
    under and exactly one cycle there carries its id. A bill's PDF address
    names no account, so the history is read for each bill, right before
    its PDF is asked for, rather than once a run. `dl_dir` is unused,
    since nothing goes through the browser's downloads. Nothing is pressed.

    A history that shows another account raises OtherAccountShown. A
    history that cannot be read raises ListStopped or SessionExpired, since
    every bill after this one would read the same history. A PDF that is
    refused is asked about once more by reading the history again, so a
    sign-out stops the run, and a refusal of this one bill with the
    history still reading is that bill's alone. A history read again that
    does not answer, lists no bill, or reaches a page that stops answering
    raises ListStopped, since it says neither (refused.list_again)."""
    out_path = Path(out_path)
    wanted = recorded_bill(document_id, iso_date)
    if not wanted:
        log.info("no bill was recorded for this document")
        if trace is not None:
            trace.append({"note": "no recorded bill"})
        return False
    history = _open(page)
    shown = account_of(history.answer)
    if shown != wanted:
        raise OtherAccountShown(wanted, shown)
    found = [d for d in bills_of(history.answer) if d.document_id == document_id]
    if len(found) != 1:
        log.info("%d bills carry the id of the bill dated %s, none taken", len(found), iso_date)
        if trace is not None:
            trace.append({"note": "no single bill matches the record", "matches": len(found)})
        return False
    try:
        return _fetch(page, pdf_url(found[0].end_date, history.channel_id), out_path, trace)
    except SessionExpired:
        # A refusal may be the session ending or this one bill. The history
        # just read is read again, the way Discover reads it, and a session
        # that ended shows there and stops the run. A history that does not
        # answer, or lists no bill, stops it with the history unread, since
        # that says neither (refused.list_again). One that still reads
        # leaves this bill failed, so it never stops every later run at the
        # same bill.
        refused.list_again(lambda: collect_download_docs(page), SessionExpired, ListStopped)
        log.info("the bill dated %s was refused while the history still reads", iso_date)
        if trace is not None:
            trace.append({"note": "refused, the history still reads"})
        return False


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

# A link a survey marks as one to the bills. Diagnose follows none.
SURVEY_LINK_RE = re.compile(
    r"^\s*((see|view|show)\s+)?(bill(ing)?\s+)?(history|bills|statements|past\s+bills|"
    r"previous\s+bills|documents|billing)\s*$", re.I)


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


def survey(page, dwell_ms: int = 4000, max_follow: int = 0) -> dict:
    """What the signed-in billing area looks like, without downloading
    anything. Records the page, its headings and controls with the guard's
    verdict on each, and every JSON or PDF response verizon.com sends while
    the page settles. Follows nothing, since this app presses no control at
    all and a survey is not a reason to start. No screenshot."""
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
        report["pages"].append(_page_summary(page))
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
ALLOWED_HOSTS = {"verizon.com"}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)
