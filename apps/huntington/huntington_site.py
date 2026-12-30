"""Huntington Bank's site.

When the site changes, repair this file only.

STATUS (#421). Written and run by a contributor on one sign-in with a checking
account and a mortgage.

  The list. Service Center > View Statements and Documents is at
  /rol/Retail/AccountServices/ViewStatements on onlinebanking.huntington.com.
  The page is a web component that asks two addresses of its own host, one for
  the accounts and one for each account's records, and both answer in JSON
  with everything they have. There are no pages to turn.
  A record. Its type is statement, taxDocument or correspondence. A monthly
  statement is titled by its period (05/14/2031 - 06/13/2031), and an escrow
  analysis is a statement titled with a date and those two words.
  A document. A third address on the same host answers with the PDF. The
  record id in it comes from the list already percent-encoded and is used as
  it came.
  Not known. What an account with no documents answers (an empty list is taken
  as one, anything else stops the run), and other kinds of account.

SAFETY. A bank account, with payments and transfers.
  Strictly READ-ONLY, and nothing is pressed at all. No function here clicks,
  types, selects, submits a form or confirms a dialog. The pages loaded are
  the front page, in a tab this run opened itself, and the documents page. The
  lists and the PDFs are asked for with GET from inside that page, only on
  onlinebanking.huntington.com, following no redirect. Record uses the guard
  below to mark each control a person pressed. Every host outside the
  provider's own domain is refused.
"""
from __future__ import annotations

import logging
import re
from hashlib import sha256
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error as BrowserError

from paperpull_core import intake, redirects, refused, shared_folder
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.dates import checked as _checked_date
from paperpull_core.failure import error_kind
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows, sign_in_address

log = logging.getLogger("huntington_docs.site")

# The provider's own domains.
ALLOWED_HOSTS = ("huntington.com",)

BASE = "https://www.huntington.com"
# The one host the lists and the PDFs are asked of.
BANKING_HOST = "onlinebanking.huntington.com"
BANKING = "https://" + BANKING_HOST
_DOCUMENTS_PATH = "/rol/Retail/AccountServices/ViewStatements"
URLS = {
    "home": BASE + "/",
    # login.bat opens the site's own front page, and the person signs in there.
    "login": BASE + "/",
    "documents": BANKING + _DOCUMENTS_PATH,
}
_ACCOUNTS = "/rol/Retail/api/documents/1.0/statements/accounts"

# Diagnose counts these in a failure file. Shapes only, never a word.
COMPONENT = "olb-feat-viewstatements"
FALLBACK = {"documents_page": COMPONENT}


class SessionExpired(RuntimeError):
    """Huntington Bank needs the person to sign in again."""


class ListStopped(RuntimeError):
    """The documents list could not be read whole. It carries no text, and
    last_stop() says why in our own words, never the site's."""

    def __init__(self, why: str = ""):
        super().__init__()
        _STOP["why"] = why


class Limited(RuntimeError):
    """The site is limiting requests, said in answer to a PDF. No
    ListStopped, since the list was read and is not in doubt."""


class NoPdf(RuntimeError):
    """One PDF did not come, though nothing says the session ended. `why` is
    one of REFUSALS."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


_STOP = {"why": ""}


def last_stop() -> str:
    """Why the list last stopped, or ''."""
    return _STOP["why"]


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a bank account.
# Never pay, move money, apply, refinance or change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving and paying
    r"(transfer|\bwire\b|\bpays?\b|payment|\bauto[ -]?pay|\bpayoff\b|"
    r"\bsend\b|\bdeposit|withdraw|\brefund|\breschedule|"
    # Requests and account changes
    r"\brefinanc|\bquote|\bforbearance\b|\bloss\s+mitigation\b|\bmodif|"
    r"\brequest|\bupload|\bsign\b|\be-?sign|\bpaperless|\bapprov|\baccept|\bagree|\bconsent|\backnowledg|\bconfirm|\border|\breorder|\bmail|\bprepa|\bprincipal\b|"
    # The account and the person's own data, and every way to change something
    r"\block\b|\bunlock|\bfreeze|\bunfreeze|\breplac|\bactivat|\bpin\b|\blost\b|\bstolen\b|"
    r"\bfraud\b|\bdispute|\balerts?\b|"
    r"\bnotifications?\b|\benrol|\bregister|\bnickname|\bauthori[sz]|"
    r"\bpassword|\bpasscode|\busername|\bprofile\b|\bsettings?\b|\bpreferences?\b|"
    r"\baddress\b|\be-?mail\b|\bphone\b|contact\s+(info|information|details)|\bchat\b|"
    r"\bcancel|\bsubmit|\bconfirm\b|"
    r"\baccept\b|\bagree\b|\bmark\s+as\s+read\b|\barchive\b|"
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off)",
    re.I)

# What a document control may look like, after the blocklist has been checked.
SAFE_DOC_CONTROL_RE = re.compile(
    # Beside another word, "Open" and "View" need a document word too.
    r"(download|\bpdf\b|^\s*view\s*$|^\s*open\s*$|"
    r"\bstatements?\b|\bdocuments?\b|\btax\s+forms?\b|"
    r"(show|load|see|view)\s+(more|all|older))", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# The phrases of a prompt, never a bare product or menu name, which an
# ordinary signed-in page can show too.
SECURITY_CHALLENGE_MARKERS = [
    "one-time code", "one time code", "one-time passcode", "enter the code",
    "verification code", "we sent a code", "are you a robot", "captcha", "access denied",
    "press & hold", "press and hold", "verify you are human", "verify you are a human",
    "your session has expired", "session timed out", "too many attempts",
]

# Lowercased route fragments of a sign-in page. The first is online banking's
# own, and the rest are the routes sites commonly draw one on. The password
# field below notices any sign-in form these miss.
LOGIN_URL_MARKERS = ["/rol/retail/auth/", "/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/",
                     "/oauth", "/authorize"]
# Route steps that ask for consent or a sign-in, wherever they sit.
AUTH_ROUTE_WORDS = frozenset(("oauth", "oauth2", "authorize", "login", "logon", "signin",
                              "sign-in", "sign_in", "log-in", "identity"))
SIGN_OUT_NAME = re.compile(r"^(?:sign|log)[ -]?(?:out|off)$", re.I)

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


def _decoded(text: str) -> str:
    """Text decoded until decoding changes nothing."""
    for _ in range(16):
        plain = unquote(text)
        if plain == text:
            break
        text = plain
    return text


def looks_signed_out(page) -> bool:
    """True where the page is a sign-in page by its address, shows a
    password field, or cannot say where it is."""
    try:
        url = page.url or ""
        if not is_safe_url(url):
            return True
        parts = urlsplit(url)
        # Read as the browser would, however many times it was encoded, so
        # "%2D" is the hyphen it stands for, and only then cut each route's
        # own query away. Both checks below read these same routes.
        # The shared check below tells words apart by their case too, as
        # "verifyOtp", so it reads them before they are lowered.
        # A path has no query of its own, since urlsplit took it away, so
        # only a fragment's is cut.
        cased = (_decoded(parts.path), _decoded(parts.fragment).partition("?")[0])
        if any(len(r) > 2000 or "%" in r for r in cased):
            return True
        routes = tuple(r.lower() for r in cased)
        if any(m in route for route in routes for m in LOGIN_URL_MARKERS):
            return True
        # A route may name its step without a leading slash, as "#oauth".
        words = {w for route in routes for w in re.split(r"[/?#&=.]+", route)}
        # The decoded path goes back with its "?" and "#" encoded, so the
        # shared check reads all of it as the path it is.
        path = cased[0].replace("%", "%25").replace("?", "%3F").replace("#", "%23")
        if words & AUTH_ROUTE_WORDS or sign_in_address("https://host%s#%s" % (path, cased[1])):
            return True
        return page.locator("input[type='password']").count() > 0
    except Exception:
        return True


def recording_refusal(page) -> Optional[str]:
    """Record needs a sign of an open account before it can start."""
    if looks_signed_out(page):
        return ("you are not signed in yet. Sign in, open the page with your "
                "documents on it, and start again")
    if detect_security_challenge(page, whole=True) or _verification_in_view(page):
        return ("the page is asking you to confirm it is you. Finish that, "
                "open the page with your documents on it, and start again")
    try:
        if any(page.get_by_role(role, name=SIGN_OUT_NAME).count()
               for role in ("button", "link", "menuitem")):
            return None
    except Exception:
        pass
    return ("this page does not show a sign-out control. Sign in and open "
            "your account menu so the control is visible, then start again")


# Any wording of a request for a code, in any frame. Wider than the prompts
# above, since Record would rather wait than start during one. Not the bare
# name of a second step, which a settings menu on any page may show.
_VERIFICATION_WORDS = re.compile(
    r"\b(security|verification|one[- ]?time|access|authentication|confirmation|"
    r"sms|text|email)\s+(pass)?code\b|\benter\s+((the|your|a)\s+)?([\w-]+\s+)?code\b|"
    r"\b(texted|sent|emailed|called)\s+(you\s+)?a\s+code\b|"
    r"\b(type|enter)\s+the\s+(\w+\s+)?digits\s+we\b|"
    r"\bcode\s+(we|was)\s+(just\s+)?sent\b|\bpasscode\b|"
    r"\b(receive|get|send|deliver|text|call)\s+(you\s+|me\s+)?(your|the|a)\s+([\w-]+\s+)?code\b|"
    r"\bverify\s+(it'?s|it\s+is)\s+you\b|\bverify\s+your\s+identity\b|"
    r"\bconfirm\s+your\s+(identity|password)\b", re.I)
# A field for a code, as pages commonly mark one, and only while it shows.
_CODE_FIELDS = ", ".join("input[%s]:visible" % a for a in (
    "autocomplete~='one-time-code' i", "name*='otp' i", "id*='otp' i",
    "name*='passcode' i", "id*='passcode' i", "name*='verification' i",
    "name='code' i", "id='code' i", "name^='digit' i", "id^='digit' i",
    "id*='verification' i"))
# Words in the address of another site's frame that mark it as a check of
# who is there, such as a CAPTCHA, a bot check or a sign-in. Its text is never read.
_CHECK_FRAME_WORDS = re.compile(
    r"captcha|challenge|arkose|funcaptcha|perimeterx|px-cdn|akamai|turnstile|"
    r"verif|otp|auth|login|logon|sign-?in|identity|mfa|2fa", re.I)


def _verification_in_view(page) -> bool:
    """Whether any frame of the page asks for a code or shows a security
    check, by its words or by a field for a code. A frame of the provider's own,
    or one with no address of its own, is read. Another site's frame is
    judged by its address alone. A frame that cannot be read
    counts as asking, so Record does not start beside it."""
    try:
        frames = list(getattr(page, "frames", None) or [page])
    except Exception:
        return True
    for frame in frames:
        url = str(getattr(frame, "url", "") or "")
        # A frame with no address of its own belongs to its parent's site.
        owner, seen = frame, 0
        while url.startswith(("about:", "data:")) and seen < 32:
            owner = getattr(owner, "parent_frame", None)
            if owner is None:
                break
            url, seen = str(getattr(owner, "url", "") or ""), seen + 1
        # The page's own address is judged before this, with its own message.
        top = frame is page or frame is getattr(page, "main_frame", None)
        if (not top and url and not url.startswith(("about:", "data:"))
                and is_safe_url(url) and looks_signed_out(owner)):
            return True
        if url and not url.startswith(("about:", "data:")) and not is_safe_url(url):
            # Its host and path only, since a query can carry any word.
            if _CHECK_FRAME_WORDS.search(url.split("?", 1)[0].split("#", 1)[0]):
                return True
            continue
        try:
            if frame.locator(_CODE_FIELDS).count() > 0:
                return True
            if frame.locator("input[type='password']").count() > 0:
                return True
            text = " ".join(frame.locator("body").inner_text(timeout=5000).split())
        except Exception:
            return True
        if _VERIFICATION_WORDS.search(text):
            return True
        lowered = text.lower()
        if any(marker in lowered for marker in SECURITY_CHALLENGE_MARKERS):
            return True
    return False


def detect_security_challenge(page, whole: bool = False) -> Optional[str]:
    """Names the code, CAPTCHA or throttling prompt on screen, or None.
    Visible text only, and never a reason to think a session is signed in
    when it finds nothing. Record asks for the whole page, since a prompt
    may sit below a long summary."""
    try:
        if not is_safe_url(page.url or ""):
            return None
    except Exception:
        return None
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        if whole:
            # Record cannot tell what the page asks, so it does not start.
            return "Security challenge not ruled out: the page could not be read"
        body = ""
    # A prompt may break its line anywhere, so every run of space is one.
    hay = " ".join((title + "\n" + (body if whole else body[:2000])).split())
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting detected: '{m}'"
    return None


def open_sign_in(page) -> bool:
    """Huntington Bank's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site. Each load is checked before the browser makes it,
    so a redirect off the allowed hosts is never asked."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the documents page ----------------------------------------------------------

PAGE_WAIT_MS = 10000


def is_documents_url(url: str) -> bool:
    if not is_safe_url(url):
        return False
    parts = urlsplit(url)
    return (parts.hostname == BANKING_HOST
            and parts.path.rstrip("/").lower() == _DOCUMENTS_PATH.lower())


def on_documents(page) -> bool:
    """Whether the tab is on the documents page and not signed out. Whether
    the session holds is for the list itself to say."""
    try:
        return is_documents_url(page.url or "") and not looks_signed_out(page)
    except Exception:
        return False


def open_documents(page) -> None:
    """Load the documents page by its address and give its component a while
    to draw. The caller asks whether it arrived."""
    try:
        page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=60000)
        page.locator(COMPONENT).first.wait_for(state="attached", timeout=PAGE_WAIT_MS)
    except BrowserError as e:
        # Never the error's words, which may hold an address.
        log.info("The documents page was not drawn in time (%s)", error_kind(e))


def _require_documents(page) -> None:
    if looks_signed_out(page):
        raise SessionExpired()
    if not is_documents_url(page.url or ""):
        raise ListStopped("The tab is not on Huntington's statements page.")


# -- the list ---------------------------------------------------------------------

# Only this host, only over https and only from its own page. A redirect is
# never followed, so nothing off this address is ever asked.
_TARGET = """
    const target = new URL(path, location.href);
    if (target.protocol !== 'https:' || target.hostname !== 'onlinebanking.huntington.com'
            || target.username || target.password || (target.port && target.port !== '443')
            || target.origin !== location.origin)
        throw new Error('Refusing an off-host document request');
"""
_JSON_JS = "async path => {" + _TARGET + """
    const r = await fetch(target.href, {redirect: 'manual', credentials: 'same-origin',
        headers: {'Accept': 'application/json'}, signal: AbortSignal.timeout(30000)});
    const html = /^(text\\/html|application\\/xhtml)/i.test(r.headers.get('content-type') || '');
    let body = null;
    if (r.status === 200 && !html) {
        try { body = JSON.parse(await r.text()); } catch (e) { body = null; }
    }
    return {status: r.status, moved: r.type === 'opaqueredirect', html, body};
}"""
_PDF_JS = "async path => {" + _TARGET + """
    const r = await fetch(target.href, {redirect: 'manual', credentials: 'same-origin',
        signal: AbortSignal.timeout(60000)});
    const html = /^(text\\/html|application\\/xhtml)/i.test(r.headers.get('content-type') || '');
    const moved = r.type === 'opaqueredirect';
    if (r.status !== 200 || html) return {status: r.status, moved, html, b64: ''};
    const bytes = await ppRead(r);
    let s = '';
    for (let i = 0; i < bytes.length; i += 0x8000)
        s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return {status: r.status, moved, html, b64: btoa(s)};
}"""

# What an id of the site's may be made of, so that it stays one part of an
# address. The record ids come percent-encoded.
_ID = re.compile(r"[A-Za-z0-9%._~=+-]+")
BUSY = "Huntington is limiting requests. Try again later."


def _signed_out_answer(answer: dict) -> bool:
    """A sign-in where the answer should be, as a redirect, a refusal or a
    page."""
    return bool(answer.get("moved") or answer.get("html")
                or answer.get("status") in (401, 403))


def _ask_list(page, path: str, field: str, what: str) -> List[dict]:
    """The rows under `field` of one JSON answer. An answer that is not that
    list never reads as an empty one."""
    try:
        answer = page.evaluate(_JSON_JS, path) or {}
    except BrowserError as e:
        log.info("the %s request got no answer (%s)", what, error_kind(e))
        raise ListStopped("The %s request got no answer." % what) from None
    status = answer.get("status")
    # First, since a limit may be answered as a page, as a sign-in is.
    if status == 429:
        raise ListStopped(BUSY)
    if _signed_out_answer(answer):
        raise SessionExpired()
    if status != 200:
        raise ListStopped("The %s request answered %d." % (what, int(status or 0)))
    body = answer.get("body")
    rows = body.get(field) if isinstance(body, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ListStopped("The %s answer was not the list it was before." % what)
    return rows


def _tidy(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def account_label(nickname: str, last4: str) -> str:
    nickname, last4 = _tidy(nickname) or "Account", _tidy(last4)
    return f"{nickname} (...{last4})" if last4 else nickname


def list_accounts(page) -> List[dict]:
    """Every account the documents page has, as {account_id, label}."""
    out = []
    for row in _ask_list(page, _ACCOUNTS, "statementAccounts", "accounts"):
        account_id = _tidy(row.get("accountId"))
        if not _ID.fullmatch(account_id):
            raise ListStopped("An account in the list has no id this app can use.")
        out.append({"account_id": account_id,
                    "label": account_label(row.get("nickname") or row.get("productType"),
                                           row.get("accountNumberLastFour"))})
    if not out:
        raise ListStopped("The accounts list was empty.")
    # The name is part of what a document is known by, so two accounts of one
    # name would be taken for one.
    if len({a["label"].casefold() for a in out}) != len(out):
        raise ListStopped("Two accounts have the same name and last four digits.")
    return out


def list_records(page, account_id: str) -> List[dict]:
    rows = _ask_list(page, f"{_ACCOUNTS}/{account_id}/records", "records", "records")
    for row in rows:
        if not (_tidy(row.get("recordType")) and _ID.fullmatch(_tidy(row.get("recordId")))):
            raise ListStopped("A record in the list has no type or no id this app can use.")
    return rows


STATEMENT = "Statement"
ESCROW = "Escrow Analysis"
TAX = "Tax Document"
CORRESPONDENCE = "Correspondence"
OTHER = "Other Document"

_ESCROW_TITLE = re.compile(r"escrow\s+analysis", re.I)
_PERIOD_TITLE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}\s*-\s*\d{1,2}/\d{1,2}/\d{4}")
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")


def _title_date(title: str) -> str:
    m = _DATE.search(title)
    return (_checked_date("%s-%02d-%02d" % (m[3], int(m[1]), int(m[2])), None) or "") if m else ""


def _day(value) -> str:
    """A date of the site's own, 2031-06-13 with or without a time."""
    text = _tidy(value)[:10]
    return (_checked_date(text, None) or "") if re.fullmatch(r"\d{4}-\d\d-\d\d", text) else ""


def classify_record(rec: dict) -> Tuple[str, str, str, str]:
    """(category, date, period, title) of a record, by the type the site
    gives it."""
    kind, title = _tidy(rec.get("recordType")), _tidy(rec.get("title"))
    start, end = _day(rec.get("startDate")), _day(rec.get("endDate"))
    said = _title_date(title)
    if kind == "statement":
        if _ESCROW_TITLE.search(title):
            return ESCROW, said or start or end, "", title
        if _PERIOD_TITLE.fullmatch(title):
            # Filed on the day it closes.
            return STATEMENT, end or _title_date(title.partition("-")[2]), title, title
        return STATEMENT, end or said or start, "", title or "Statement"
    if kind == "taxDocument":
        m = _YEAR.search(title)
        year = m[1] if m else end[:4]
        return TAX, end or (f"{year}-12-31" if year else ""), year, title or "Tax Form"
    if kind == "correspondence":
        # The end is when it was put on the site, a few days after its date.
        return CORRESPONDENCE, said or start or end, "", title or "Correspondence"
    return OTHER, said or end or start, "", title or "Document"


# The list this run read, by what a document is, and the page it read it on.
_RUN: dict = {}
REFUSALS = ("refused", "unanswered", "error", "too_large", "unasked", "unreadable",
            "wrong", "gone", "alike")
_REFUSAL = {"why": ""}


def forget_list() -> None:
    _RUN.clear()
    _REFUSAL["why"] = ""


def last_refusal() -> str:
    """Why the last download saved nothing, one of REFUSALS, or ''."""
    return _REFUSAL["why"]


def _what(d: dict) -> tuple:
    return tuple(_tidy(d.get(k)) for k in ("account", "record_type", "title", "start", "end"))


def collect_documents(page) -> List[dict]:
    """Every record of every account. Raises rather than hand back a part of
    it."""
    forget_list()
    _require_documents(page)
    docs = []
    for account in list_accounts(page):
        for rec in list_records(page, account["account_id"]):
            category, date, period, title = classify_record(rec)
            docs.append({
                "account": account["label"], "account_id": account["account_id"],
                "record_type": _tidy(rec["recordType"]), "record_id": _tidy(rec["recordId"]),
                "title": title, "category": category, "date": date, "period": period,
                # As the site wrote them, since they are part of the key.
                "start": _tidy(rec.get("startDate"))[:10],
                "end": _tidy(rec.get("endDate"))[:10],
            })
    if len({(d["account_id"], d["record_id"]) for d in docs}) != len(docs):
        raise ListStopped("The list showed one record twice.")
    rows: dict = {}
    for d in docs:
        rows.setdefault(_what(d), []).append(d)
    _RUN.update(page=page, rows=rows, files={})
    return docs


def list_ready(page) -> bool:
    """Whether the accounts list answers."""
    try:
        _require_documents(page)
        return bool(list_accounts(page))
    except (SessionExpired, ListStopped):
        return False


# -- one PDF ------------------------------------------------------------------------

def _fetch(page, row: dict) -> bytes:
    """The bytes of one record. NoPdf says why it gave none."""
    _require_documents(page)
    if not re.fullmatch(r"[A-Za-z]+", row["record_type"]):
        raise NoPdf("unasked")
    path = "%s/%s/records/%s/view?type=%s" % (
        _ACCOUNTS, row["account_id"], row["record_id"], row["record_type"])
    try:
        answer = intake.evaluate(page, _PDF_JS, path) or {}
        status = int(answer.get("status") or 0)
        log.info("A document's address answered %d", status)
        # First, since a limit may be answered as a page, as a sign-in is.
        if status == 429:
            raise Limited()
        if _signed_out_answer(answer):
            raise SessionExpired()
        if status != 200:
            raise NoPdf("error")
        return intake.decode(answer.get("b64") or "")
    except intake.TooLarge as e:
        log.info("A document did not arrive (%s)", error_kind(e))
        raise NoPdf("too_large") from None
    except BrowserError as e:
        log.info("A document did not arrive (%s)", error_kind(e))
        raise NoPdf("unanswered") from None


def download_document(page, doc: dict, out_path: Path,
                      another: Callable[[str], bool] = lambda digest: False) -> bool:
    """Save one document of the list, `doc` being its record. False when it
    alone could not be had, and last_refusal() says why. `another` is asked
    whether a file of this SHA-256 was saved for another document by an
    earlier run."""
    _REFUSAL["why"] = ""
    if _RUN.get("page") is not page:
        collect_documents(page)
    alike = _RUN["rows"].get(_what(doc), [])
    named = [r for r in alike if r["record_id"] == doc.get("record_id")]
    if not alike:
        _REFUSAL["why"] = "gone"
        return False
    if not named and len(alike) > 1:
        # Several of one title and period, and none under the id kept for
        # this one. Refused rather than guessed.
        _REFUSAL["why"] = "alike"
        return False
    row = (named or alike)[0]
    try:
        data = _fetch(page, row)
    except SessionExpired:
        # One refused document may be only that one. The list says whether
        # the session is gone.
        files = dict(_RUN["files"])
        refused.list_again(lambda: collect_documents(page), SessionExpired, ListStopped)
        _RUN.setdefault("files", {}).update(files)
        _REFUSAL["why"] = "refused"
        return False
    except NoPdf as e:
        _REFUSAL["why"] = e.why
        return False
    if not data.startswith(b"%PDF-"):
        _REFUSAL["why"] = "unreadable"
        return False
    # Two statements are never one file. A letter may be sent twice as it was.
    file, this = sha256(data).hexdigest(), (row["account_id"], row["record_id"])
    if row["category"] != CORRESPONDENCE and (
            _RUN["files"].get(file, this) != this or another(file)):
        _REFUSAL["why"] = "wrong"
        return False
    shared_folder.write_new(out_path, data)
    _RUN["files"][file] = this
    return True


# ---------------------------------------------------------------------------
# Diagnose survey. Read-only and on the page the person left open. Nothing
# is followed, pressed or downloaded, no screenshot is taken, and every word
# goes through the redactor and then the word list that writes the file.
# ---------------------------------------------------------------------------
def _page_summary(page) -> dict:
    out = {"url": "", "title": ""}
    try:
        url = page.url or ""
        out["on_site"] = is_safe_url(url)
        # The path only. A query string or a fragment can carry a session
        # or an account's id.
        out["url"] = (redact(re.split(r"[?#]", url, maxsplit=1)[0]) if out["on_site"]
                      else "(not on the provider's site)")
    except Exception:
        out["on_site"] = False
    if not out["on_site"]:
        # Nothing is read off a page of another site.
        return out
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
            for i in range(min(loc.count(), 80)):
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
                controls.append({"role": role, "text": redact(text)[:60],
                                 "safe": is_safe_control(text)})
        except Exception:
            pass
    out["controls"] = controls
    try:
        out["password_fields"] = page.locator("input[type='password']").count()
    except Exception:
        pass
    return out


def survey(page, dwell_ms: int = 2000) -> dict:
    """What the page the person left open looks like, without following,
    pressing or downloading anything."""
    report = {"pages": [], "responses": [], "mapped": True}
    try:
        page.wait_for_timeout(dwell_ms)
    except Exception:
        pass
    report["pages"].append(_page_summary(page))
    return report
