"""1&1's site, as far as this first shell knows it.

When the site changes, repair this file only.

STATUS (#306). Written from one tester's recording and never run on an
account. The recording hides every word it does not know, so what it hides is
read off the page itself or stops the run.

  The list. The invoice archive is invoice.html#/archive in the
  Control-Center. The page asks its own host for the invoices of a range of
  dates and gets them in JSON, with everything of that range in one answer.
  It asked for two ranges of twelve invoices each, and shows a button for
  more. The path has a word and the range has a name the recording hides, so
  the run opens the archive, notes the address the page asks, and asks that
  address again itself, a year at a time back to where nothing is left.
  A document. Each invoice carries a link to its PDF on the same host, with
  the invoice's number and date in it.
  Not known. Whether the PDF needs more than the session, how far back the
  site answers and what it says beyond that, how the dates and the links are
  written, and what more than one contract or customer number looks like.
  Each is read strictly, and anything else stops the run. In a year older
  than the page itself asks for it ends the list there, and the invoices
  read until then are kept.

The mailbox (dialogCenter.html) also has PDFs. It is not read, and no message
is opened.

SAFETY. A telecom account, with payments and contract settings.
  Strictly READ-ONLY, and nothing is pressed at all. No function here clicks,
  types, selects, submits a form or confirms a dialog. The pages loaded are
  the Control-Center, in a tab this run opened itself, and the invoice
  archive. The lists and the PDFs are asked for with GET from inside that
  page, only on control-center.1und1.de, following no redirect. Record uses
  the guard below to mark each control a person pressed. Every host outside
  the provider's own domain is refused.
"""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error as BrowserError

from paperpull_core import intake, redirects, refused, shared_folder
from paperpull_core.characters import whole_json
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.dates import checked as _checked_date
from paperpull_core.failure import error_kind
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows, sign_in_address

log = logging.getLogger("oneandone_docs.site")

# The provider's own domain.
ALLOWED_HOSTS = ("1und1.de",)

# The one host the lists and the PDFs are asked of.
CENTER_HOST = "control-center.1und1.de"
BASE = "https://" + CENTER_HOST
_ARCHIVE_PATH = "/invoice.html"
URLS = {
    "home": BASE + "/",
    # Open the Control-Center for the person to sign in.
    "login": BASE + "/",
    "documents": BASE + _ARCHIVE_PATH + "#/archive",
}

# Diagnose counts these in a failure file. Shapes only, never a word.
FALLBACK = {"archive_months": "[data-testid='archive-month-title']"}


class SessionExpired(RuntimeError):
    """1&1 needs the person to sign in again."""


class ListStopped(RuntimeError):
    """The invoice list could not be read whole. It carries no text, and
    last_stop() says why in our own words, never the site's."""

    def __init__(self, why: str = "", status: int = 0):
        super().__init__()
        _STOP.update(why=why, status=status)


# `status` is what the list's address answered, 0 for another kind of stop.
_STOP = {"why": "", "status": 0}


def last_stop() -> str:
    """Why the list last stopped, or ''."""
    return _STOP["why"]


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a telecom account.
# Never pay a bill, place an order, change a contract or change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving and paying
    r"(transfer|\bwire\b|\bpays?\b|payment|\bauto[ -]?pay|\bpayoff\b|"
    r"\bsend\b|\bdeposit|withdraw|\brefund|\breschedule|"
    # Paying, German.
    r"einreich|hochlad|freigeb|bezahl|begleich(?!ung)|\bzahlen\b|\bzahlung(?!s?beleg)|\büberweis|\bueberweis|lastschrift|"
    # Canceling, ending or changing a contract, German.
    r"k(ue|ü)ndig|widerruf|widersprech|widerspruch|stornier|\bstorno\b|"
    r"\babbrech|\babbruch|beend|vertragsende|aufl(oe|ö)s|schlie(ss|ß)en\b|"
    r"wechsel|\bumstell|\bpausier|\bruh(en|end)|verl(ae|ä)nger|"
    # Changing settings or personal data, German.
    r"(\b|vertrags|tarif)(ae|ä)nder|\bbearbeit|aktualisier|\beinstellung|"
    r"\bl(oe|ö)sch|\bentfern|\barchivier|\beinricht|\baktivier|deaktivier|"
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
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off|\babmelden\b)",
    re.I)

# What a document control may look like, after the blocklist has been checked.
SAFE_DOC_CONTROL_RE = re.compile(
    # Beside another word, "Open" and "View" need a document word too.
    r"(herunterladen|download|\bpdf\b|^\s*view\s*$|^\s*open\s*$|"
    r"\bstatements?\b|\bdocuments?\b|\btax\s+forms?\b|"
    r"(show|load|see|view)\s+(more|all|older))", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    # An underscore can join words, as in "Tarif_ändern".
    if (FORBIDDEN_CONTROL_RE.search(name.replace("_", " ")) or SETTINGS_CONTROL_RE.search(name)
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

# Lowercased route fragments of a sign-in page. The address of 1&1's
# sign-in is not known, so these are the routes sites commonly draw one on. The password field below notices any sign-in form these miss.
LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/",
                     "/oauth", "/authorize"]
# Route steps that ask for consent or a sign-in, wherever they sit.
AUTH_ROUTE_WORDS = frozenset(("oauth", "oauth2", "authorize", "login", "logon", "signin",
                              "sign-in", "sign_in", "log-in", "identity"))
SIGN_OUT_NAME = re.compile(r"^(?:(?:sign|log)[ -]?(?:out|off)|abmelden)$", re.I)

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
    r"\bconfirm\s+your\s+(identity|password)\b|"
    r"\b(?:sicherheitscode|bestätigungscode)\s+eingeben\b|"
    r"\bgeben\s+sie\s+(?:den|ihren)\s+(?:sicherheitscode|bestätigungscode)\s+ein\b", re.I)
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
    """1&1's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site. Each load is checked before the browser makes it,
    so a redirect off the allowed hosts is never asked."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the invoice archive ---------------------------------------------------------

# How long the archive may take to ask for its list, and how long after that
# it is listened to for a second range.
PAGE_WAIT_MS = 20000
SETTLE_MS = 1500


def is_archive_url(url: str) -> bool:
    if not is_safe_url(url):
        return False
    parts = urlsplit(url)
    return (parts.hostname == CENTER_HOST and parts.path == _ARCHIVE_PATH
            and re.match(r"/archive(?![^/?])", parts.fragment) is not None)


def on_archive(page) -> bool:
    """Whether the tab is on the invoice archive and not signed out. Whether
    the session holds is for the list itself to say."""
    try:
        return is_archive_url(page.url or "") and not looks_signed_out(page)
    except Exception:
        return False


# The address the archive asks its list at, /service/<word>/invoices with the
# range and the two kinds after semicolons.
_LIST_PATH = re.compile(r"(/service/[A-Za-z0-9_-]+)/invoices((?:;[A-Za-z_-]+=[A-Za-z0-9_-]+)+)")
_RANGE = re.compile(r"(\d{4}-\d\d-\d\d)_(\d{4}-\d\d-\d\d)")
_LIST_QUERY = re.compile(r"(?:per_page=(\d{1,6}))?")


def read_list_address(url: str) -> Optional[dict]:
    """The parts of an address the archive asked its invoices at, or None for
    any other request of the page's. `params` keep the page's own order, and
    `at` is where its range goes."""
    if not is_safe_url(url):
        return None
    parts = urlsplit(url)
    path, query = _LIST_PATH.fullmatch(parts.path), _LIST_QUERY.fullmatch(parts.query)
    if parts.hostname != CENTER_HOST or not path or not query:
        return None
    params = [tuple(p.split("=", 1)) for p in path[2].split(";")[1:]]
    ranges = [i for i, (_name, value) in enumerate(params) if _RANGE.fullmatch(value)]
    kinds = sorted(value for name, value in params if name == "type")
    # The overview's own requests ask for other kinds.
    if len(ranges) != 1 or kinds != ["SINGLE", "SUMMARY"] or len(params) != 3:
        return None
    first, last = _RANGE.fullmatch(params[ranges[0]][1]).groups()
    if not (_checked_date(first, None) and _checked_date(last, None)) or first > last:
        return None
    return {"service": path[1], "params": params, "at": ranges[0], "query": parts.query,
            "most": int(query[1]) if query[1] else 0,
            "first": date.fromisoformat(first), "last": date.fromisoformat(last)}


def _list_path(asked: dict, first: date, last: date) -> str:
    """That address again, for another range of dates."""
    params = list(asked["params"])
    params[asked["at"]] = (params[asked["at"]][0], "%s_%s" % (first, last))
    return "%s/invoices%s%s" % (asked["service"], "".join(";%s=%s" % p for p in params),
                                "?" + asked["query"] if asked["query"] else "")


# The address the archive asked when this run opened it, None when it asked
# none, and the tab it was opened in.
_ASKED: dict = {}


def open_archive(page) -> None:
    """Load the invoice archive by its address and note the address it asks
    its list at. The caller asks whether it arrived."""
    _ASKED.clear()
    heard = []

    def note(request):
        try:
            asked = read_list_address(request.url) if request.method == "GET" else None
            if asked:
                accept = str(request.headers.get("accept") or "")
                asked["accept"] = accept if re.fullmatch(r"[\x20-\x7e]{1,200}", accept) else "application/json"
                heard.append(asked)
        except Exception as e:
            log.info("a request of the page's could not be read (%s)", error_kind(e))

    page.on("request", note)
    try:
        there = urlsplit(page.url or "").path == _ARCHIVE_PATH
        page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=60000)
        if there:
            # Only the part after the # changed, which loads nothing.
            page.reload(wait_until="domcontentloaded", timeout=60000)
        for _ in range(PAGE_WAIT_MS // 250):
            if heard or looks_signed_out(page):
                break
            page.wait_for_timeout(250)
        if heard:
            page.wait_for_timeout(SETTLE_MS)
    except BrowserError as e:
        # Never the error's words, which may hold an address.
        log.info("The invoice archive did not load in time (%s)", error_kind(e))
    finally:
        page.remove_listener("request", note)
    _ASKED.update(page=page, asked={**heard[0], "first": min(h["first"] for h in heard),
                                    "last": max(h["last"] for h in heard)} if heard else None)


def _require_archive(page) -> None:
    if looks_signed_out(page):
        raise SessionExpired()
    if not is_archive_url(page.url or ""):
        raise ListStopped("The tab is not on 1&1's invoice archive.")


def _list_address(page) -> dict:
    """The address the archive asks its list at, opening the archive when
    this run has not opened it in this tab."""
    _require_archive(page)
    if _ASKED.get("page") is not page:
        open_archive(page)
        _require_archive(page)
    if not _ASKED.get("asked"):
        raise ListStopped("The invoice archive did not ask for its list the way it did before.")
    return _ASKED["asked"]


# -- the list ---------------------------------------------------------------------

# Only this host, only over https and only from its own page. A redirect is
# never followed, so nothing off this address is ever asked.
_TARGET = """
    const target = new URL(path, location.href);
    if (target.protocol !== 'https:' || target.hostname !== 'control-center.1und1.de'
            || target.username || target.password || (target.port && target.port !== '443')
            || target.origin !== location.origin)
        throw new Error('Refusing an off-host document request');
"""
_JSON_JS = "async ([path, accept]) => {" + _TARGET + """
    const r = await fetch(target.href, {redirect: 'manual', credentials: 'same-origin',
        headers: {'Accept': accept}, signal: AbortSignal.timeout(30000)});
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

_BUSY = "1&1 is limiting requests. Try again later."
_OTHER_SHAPE = "The invoice list was not the list it was before."
_REQUEST_ANSWERED = "The invoice list request answered %d."


def _signed_out_answer(answer: dict) -> bool:
    """A sign-in where the answer should be, as a redirect, a refusal or a
    page."""
    return bool(answer.get("moved") or answer.get("html")
                or answer.get("status") in (401, 403))


def _ask_list(page, asked: dict, first: date, last: date) -> List[dict]:
    """The invoices 1&1 gives for a range of dates. An answer that is not
    that list never reads as an empty one."""
    try:
        answer = page.evaluate(_JSON_JS, [_list_path(asked, first, last), asked["accept"]]) or {}
    except BrowserError as e:
        log.info("the invoice list request got no answer (%s)", error_kind(e))
        raise ListStopped("The invoice list request got no answer.") from None
    status = int(answer.get("status") or 0)
    if _signed_out_answer(answer):
        refusal = status in (401, 403)
        _STOP.update(status=status if refusal else 0, why=_REQUEST_ANSWERED % status if refusal
                     else "The invoice list request answered with another page.")
        raise SessionExpired()
    if status == 429:
        raise ListStopped(_BUSY, status)
    if status != 200:
        raise ListStopped(_REQUEST_ANSWERED % status, status)
    body = whole_json(answer.get("body"))
    rows = body.get("invoice") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ListStopped(_OTHER_SHAPE)
    if asked["most"] and len(rows) >= asked["most"]:
        raise ListStopped("The invoice list had more than one page.")
    return rows


def _day(value) -> str:
    """A date of the site's own, 2031-06-13 with or without a time, or
    13.06.2031."""
    text = value.strip() if isinstance(value, str) else ""
    german = re.fullmatch(r"(\d\d)\.(\d\d)\.(\d{4})", text)
    if german:
        text = "-".join(reversed(german.groups()))
    m = re.fullmatch(r"(\d{4}-\d\d-\d\d)(?:[T ].*)?", text)
    return (_checked_date(m[1], None) or "") if m else ""


_NUMBER = re.compile(r"([A-Za-z0-9_-]+)\.pdf")


def read_document_link(link) -> Optional[Tuple[str, str]]:
    """(number, date) of the invoice PDF a link of the list points to, or
    None for a link that is not one. Only these two are taken from it, and
    the address asked is put together here."""
    values = [link.get("path"), link.get("href")] if isinstance(link, dict) else [link]
    found = set()
    for value in values:
        if not isinstance(value, str):
            continue
        try:
            parts = urlsplit(value)
        except ValueError:
            continue
        if (parts.scheme or parts.netloc) and not is_safe_url(value):
            continue
        name, *params = parts.path.rpartition("/")[2].split(";")
        said = dict(p.split("=", 1) for p in params if "=" in p)
        number = _NUMBER.fullmatch(said.get("id", ""))
        if (name == "documents" and len(params) == 3 and set(said) == {"type", "id", "date"}
                and said["type"] == "invoice" and number and _day(said["date"]) == said["date"]):
            found.add((number[1], said["date"]))
    return found.pop() if len(found) == 1 else None


def _year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:      # February 29
        return day.replace(year=day.year - 1, day=28)


# Reading back stops after this many years in a row with no invoice, and
# never before the oldest day the page itself asked for.
EMPTY_YEARS = 2
# Before 1&1 had any customer.
_OLDEST = date(1990, 1, 1)
# How far outside the dates asked for an invoice may be dated.
_SLACK = timedelta(days=62)

# The list this run read, by what an invoice is, and the page it read it on.
_RUN: dict = {}
REFUSALS = ("refused", "unreadable", "wrong", "gone", "unlisted")
_REFUSAL = {"why": ""}


def forget_list() -> None:
    _RUN.clear()
    _REFUSAL["why"] = ""


def last_refusal() -> str:
    """Why the last download saved nothing, one of REFUSALS, or ''."""
    return _REFUSAL["why"]


def without_pdf() -> int:
    """How many invoices of the list this run read had no PDF."""
    return _RUN.get("without", 0)


def cut_short() -> Optional[dict]:
    """Where the list this run read ended early, None when it did not. `first`
    and `last` are the years the unread range of dates begins and ends in,
    `why` our own words and `status` what 1&1 answered, 0 for no such answer."""
    return _RUN.get("short")


def _what(d: dict) -> tuple:
    return (str(d.get("document_id") or ""), str(d.get("filed") or ""))


def _read_row(row: dict) -> Tuple[str, Optional[dict]]:
    """An invoice's own id, and its document or None when it has no PDF."""
    rid, links = row.get("invoiceId"), row.get("links")
    if not (isinstance(rid, str) and rid.strip()) or not isinstance(links, dict):
        raise ListStopped(_OTHER_SHAPE)
    if links.get("invoice-document") is None:
        return rid, None
    said = read_document_link(links["invoice-document"])
    if said is None:
        raise ListStopped("An invoice's PDF is not at the address it was before.")
    number, filed = said
    return rid, {"document_id": number, "filed": filed, "date": _day(row.get("printDate")) or filed}


def _range_to(asked: dict, last: date) -> date:
    """The first day of the range asked for that ends on `last`, a year
    before it. No range holds both days the page itself asked for and older
    ones, so what an error is about is always known."""
    first = _year_before(last)
    return asked["first"] if first < asked["first"] < last else first


def _read_range(page, asked: dict, first: date, last: date) -> Tuple[dict, set]:
    """The invoices of a range by what each is, and the ids of those with no
    PDF."""
    rows, without = {}, set()
    for row in _ask_list(page, asked, first, last):
        rid, doc = _read_row(row)
        if doc is None:
            without.add(rid)
            continue
        if not first - _SLACK <= date.fromisoformat(doc["date"]) <= last + _SLACK:
            raise ListStopped("The invoice list was not for the dates asked for.")
        rows[_what(doc)] = doc
    return rows, without


def collect_documents(page) -> List[dict]:
    """The invoices of the archive, newest first, back to EMPTY_YEARS with
    none. Raises when a range the page itself asks for does not read. An
    older one that does not ends the list there, and cut_short() says where."""
    forget_list()
    asked = _list_address(page)
    rows, without, empty, short = {}, set(), 0, None
    newest = last = max(asked["last"], date.today())
    while last > _OLDEST and (empty < EMPTY_YEARS or last > asked["first"]):
        first = _range_to(asked, last)
        try:
            got, none = _read_range(page, asked, first, last)
        except (SessionExpired, ListStopped) as e:
            if last > asked["first"]:
                raise
            short = {"first": first.year, "last": last.year, **_STOP}
            if isinstance(e, SessionExpired):
                # Signed out only when the page's own newest range is
                # refused now too.
                _ask_list(page, asked, _range_to(asked, newest), newest)
            break
        if got or none:
            empty = 0
        elif first == _year_before(last):
            empty += 1
        # The day two years meet on is in both, so an invoice of it is
        # listed twice.
        rows = {**got, **rows}
        without |= none
        last = first
    if without and not rows:
        raise ListStopped("None of the invoices in the list had a PDF.")
    _RUN.update(page=page, rows=rows, files={}, without=len(without), short=short)
    return sorted(rows.values(), key=lambda d: (d["date"], d["document_id"]), reverse=True)


def list_ready(page) -> bool:
    """Whether the archive's list answers."""
    try:
        asked = _list_address(page)
        last = max(asked["last"], date.today())
        _ask_list(page, asked, _range_to(asked, last), last)
        return True
    except (SessionExpired, ListStopped):
        return False


# -- one PDF ------------------------------------------------------------------------

def _fetch(page, row: dict) -> bytes:
    """The bytes of one invoice, b"" when it gave none."""
    asked = _list_address(page)
    path = "%s/documents;type=invoice;id=%s.pdf;date=%s" % (asked["service"], row["document_id"], row["filed"])
    try:
        answer = intake.evaluate(page, _PDF_JS, path) or {}
        log.info("An invoice's address answered %d", int(answer.get("status") or 0))
        if _signed_out_answer(answer):
            raise SessionExpired()
        if answer.get("status") == 429:
            raise ListStopped(_BUSY)
        return intake.decode(answer.get("b64") or "")
    except (BrowserError, intake.TooLarge) as e:
        log.info("An invoice did not arrive (%s)", error_kind(e))
        return b""


def download_document(page, doc: dict, out_path: Path) -> bool:
    """Save one invoice of the list, `doc` being its record. False when it
    alone could not be had, and last_refusal() says why."""
    _REFUSAL["why"] = ""
    if _RUN.get("page") is not page:
        collect_documents(page)
    row = _RUN["rows"].get(_what(doc))
    if row is None:
        # A list that ended early says nothing of an invoice it lacks.
        _REFUSAL["why"] = "unlisted" if cut_short() else "gone"
        return False
    try:
        data = _fetch(page, row)
    except SessionExpired:
        # One refused invoice may be only that one. The list says whether
        # the session is gone.
        rows, files = _RUN["rows"], _RUN["files"]
        refused.list_again(lambda: collect_documents(page), SessionExpired, ListStopped)
        _RUN["files"].update(files)
        if cut_short():
            # What this run listed before stays listed.
            _RUN["rows"] = {**rows, **_RUN["rows"]}
        _REFUSAL["why"] = "refused"
        return False
    if not data.startswith(b"%PDF-"):
        _REFUSAL["why"] = "unreadable" if data else "refused"
        return False
    # Two invoices are never one file.
    file, this = sha256(data).hexdigest(), _what(row)
    if _RUN["files"].get(file, this) != this:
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
