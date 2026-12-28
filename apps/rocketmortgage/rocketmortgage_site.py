"""Rocket Mortgage's site.

When the site changes, repair this file only.

STATUS (#387). Written from one recording and a person's description of the
page, and not yet run on an account.

  The list. Documents is rocket.com/mortgage/<area>/<number>/documents, one
  table with Name, Category and Date added, fifteen rows to a page. Beside it
  a nav holds arrows for the first, previous, next and last page, and the page
  says which rows it shows ("1-15 of 32"). No data request was seen, so the
  page itself is read. Every page is read and counted against that total, and
  a list that does not add up is no list.
  A document. Each name is a link that opens the PDF in a new tab, at an
  address of its own on the same site. The run asks for that address from the
  signed-in browser and opens no tab. Newer documents and older ones have
  addresses of two forms, and any other form stops the run. The address holds the loan number, so it
  is never saved, logged or said.
  Not known. What the arrows are called to a screen reader (the names below
  are the usual ones, and any other stops the run), and what an account with
  no documents or with two loans shows. Both stop.

  The way there. The site's own menu, on any signed-in page, has a link named
  Documents. When the person's tab is not on Documents, the run reads that
  link's address and opens it in a tab of its own. It never presses the link
  or moves their tab. Whether a new tab always shares the sign-in is not
  proved, and one that does not stops the run.

SAFETY. A mortgage account, with payments and loan settings.
  Strictly READ-ONLY. The one thing pressed is that table's own previous and
  next page arrow, found inside its nav, outside any form, and passed by the
  guard below on every label it carries. No document is pressed. No function
  here types, selects, submits a form or confirms a dialog. The only
  pages loaded are the front page and Documents, in a tab this run opened
  itself, and Documents again where it is already open. Every host outside the provider's
  own domains is refused.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import List, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import Error as BrowserError

from paperpull_core import intake, pdf_reader, redirects, refused, shared_folder
from paperpull_core.failure import error_kind
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE, control_labels
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows, sign_in_address

log = logging.getLogger("rocketmortgage_docs.site")

# The provider's own domains. Documents and its PDFs are on rocket.com.
ALLOWED_HOSTS = ("rocket.com", "rocketmortgage.com")

BASE = "https://www.rocket.com"
URLS = {
    "home": BASE + "/",
    # login.bat opens the site's own front page, and the person presses its
    # own Sign in link.
    "login": BASE + "/",
    # Where a loan's own pages are, for the panel to tell a finished sign-in
    # by (signin_watch). Never opened. On the host the sign-in starts at, so
    # that rocket.com's public pages are not taken for an account.
    "account": BASE + "/mortgage/servicing",
}

# Diagnose counts these in a failure file. Shapes only, never a word.
FALLBACK = {"doc_row": "main table tbody tr", "pager": "main nav"}


class SessionExpired(RuntimeError):
    """Rocket Mortgage needs the person to sign in again."""


class ListStopped(RuntimeError):
    """The Documents list could not be read whole. It carries no text, and
    last_stop() says why in our own words, never the page's."""

    def __init__(self, why: str = ""):
        super().__init__()
        _STOP["why"] = why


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
# HARD SAFETY GUARD. Tuned for a mortgage account.
# Never pay, move money, apply, refinance or change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving and paying
    r"(transfer|\bwire\b|\bpays?\b|payment|\bauto[ -]?pay|\bpayoff\b|"
    r"\bsend\b|\bdeposit|withdraw|\brefund|\breschedule|"
    # Loan actions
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
    r"(show|load|see|view)\s+(more|all|older)|"
    # The list's own arrows, and no other control that says "next".
    r"^\s*(?:go\s+to\s+)?(?:the\s+)?(?:next|previous|prev)(?:\s+page)?\s*$)", re.I)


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

# Lowercased route fragments of a sign-in page. The address of
# the sign-in is not known, so these are the routes sites commonly draw
# one on. The password field below notices any sign-in form these miss.
LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/",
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
# who is there: a CAPTCHA, a bot check or a sign-in. Its text is never read.
_CHECK_FRAME_WORDS = re.compile(
    r"captcha|challenge|arkose|funcaptcha|perimeterx|px-cdn|akamai|turnstile|"
    r"verif|otp|auth|login|logon|sign-?in|identity|mfa|2fa", re.I)


def _verification_in_view(page) -> bool:
    """Whether any frame of the page asks for a code or shows a security
    check, by its words or by a field for a code. A frame of Rocket's own,
    or one with no address of its own, is read. Another site's frame is
    never read: its address alone decides. A frame that cannot be read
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
    """Rocket Mortgage's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the list -------------------------------------------------------------------

_DOCUMENTS_PATH = re.compile(r"/mortgage/[A-Za-z-]+/[0-9]+/documents/?")
_PDF_PATH = re.compile(r"/mortgage/servicing/documents/view/api/v1/download/loans/"
                       r"([A-Za-z0-9-]+)/documents/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+")
# The form older documents are listed at, a number and no query.
_OLD_PDF_PATH = re.compile(r"/mortgage/servicing/documents/view/api/v1/download/loans/"
                           r"([A-Za-z0-9-]+)/documents/DocumentsFileTransfer/[0-9]+")
_PDF_HOSTS = ("rocket.com", "www.rocket.com")
_RANGE = re.compile(r"([0-9]+)\s*[-–]\s*([0-9]+)\s+of\s+([0-9]+)")
_NEW_TAB = re.compile(r"\s*\(opens in (?:a )?new (?:tab|window)\)\s*$", re.I)
_NEXT = re.compile(r"(?:go to )?(?:the )?next(?: page)?", re.I)
_PREVIOUS = re.compile(r"(?:go to )?(?:the )?prev(?:ious)?(?: page)?", re.I)
_MAX_PAGES = 200
PAGE_WAIT_MS = 15000

# The one table with these columns, the nav beside it and the range the page
# shows. Null while any of them is missing or is there twice.
_FIND = r"""
    const visible = el => el.getClientRects().length > 0;
    const words = el => (el.innerText || '').replace(/\s+/g, ' ').trim();
    const heads = t => [...t.querySelectorAll('thead th, thead td')].map(h => words(h).toLowerCase());
    const column = (t, test) => heads(t).findIndex(h => test.test(h));
    const tables = [...document.querySelectorAll('table')].filter(t => visible(t)
        && column(t, /^name\b/) >= 0 && column(t, /^category\b/) >= 0 && column(t, /^date\b/) >= 0);
    if (tables.length !== 1) return null;
    const table = tables[0];
    let around = table.parentElement, navs = [];
    for (let up = 0; around && up < 4 && !navs.length; up++, around = around.parentElement) {
        navs = [...around.querySelectorAll('nav')].filter(visible);
    }
    if (navs.length !== 1) return null;
    const nav = navs[0];
"""
_READ = "() => {" + _FIND + r"""
    const scope = table.closest('main') || document.body;
    const said = [...scope.querySelectorAll('*')].filter(e => !table.contains(e) && visible(e))
        .map(words).filter(t => /^(?:showing )?\d+\s*[-–]\s*\d+ of \d+(?: \w+)?$/i.test(t));
    const ranges = [...new Set(said.map(t => t.replace(/^\D+/, '').replace(/ [a-z]\w*$/i, '')))];
    if (ranges.length !== 1) return null;
    const at = [/^name\b/, /^category\b/, /^date\b/].map(test => column(table, test));
    const rows = [...table.querySelectorAll('tbody tr')].filter(visible).map(tr => {
        const cells = [...tr.children];
        const links = cells[at[0]] ? [...cells[at[0]].querySelectorAll('a[href]')] : [];
        if (links.length !== 1) return null;
        const a = links[0];
        return [(a.getAttribute('aria-label') || words(a)).replace(/\s+/g, ' ').trim(),
                cells[at[1]] ? words(cells[at[1]]) : '', cells[at[2]] ? words(cells[at[2]]) : '', a.href];
    });
    return {range: ranges[0], rows};
}"""
# Read once the rows are as many as the range says and, after a press, once
# the range has moved.
_SETTLED = "before => { const got = (" + _READ + r""")();
    if (!got || got.range === before) return false;
    const n = /^(\d+)\s*[-–]\s*(\d+) of \d+$/.exec(got.range);
    return n && got.rows.length === Number(n[2]) - Number(n[1]) + 1 ? got : false;
}"""
_CONTROLS = "() => {" + _FIND + r"""
    return [...nav.querySelectorAll('button, a, [role=button]')].filter(visible);
}"""
# Whether an arrow does nothing but turn the page, a link only when it stays
# on this same page of the site.
_TURNS_A_PAGE = r"""e => {
    if (e.closest('form') || e.hasAttribute('formaction') || e.hasAttribute('form')) return false;
    if (e.disabled || e.getAttribute('aria-disabled') === 'true') return false;
    if (e.tagName !== 'A') return true;
    if (!e.hasAttribute('href') || (e.target && e.target !== '_self') || e.hasAttribute('download')) return false;
    return e.origin === location.origin && e.pathname === location.pathname;
}"""

# The list this run read, by document id, and the page it read it on. It
# holds the PDFs' addresses, which carry the loan number, so it stays here.
_RUN: dict = {}
REFUSALS = ("refused", "unreadable", "wrong")
_REFUSAL = {"why": ""}


def forget_list() -> None:
    _RUN.clear()
    _REFUSAL["why"] = ""


def last_refusal() -> str:
    """Why the last download saved nothing, one of REFUSALS, or ''."""
    return _REFUSAL["why"]


def is_documents_url(url: str) -> bool:
    return is_safe_url(url) and bool(_DOCUMENTS_PATH.fullmatch(urlsplit(url).path))


# The addresses of the page's links named Documents, wherever they sit.
_DOCUMENTS_LINKS = r"""() => [...document.querySelectorAll('a[href]')].filter(a =>
    (a.getAttribute('aria-label') || a.textContent || '').replace(/\s+/g, ' ').trim().toLowerCase()
        === 'documents').map(a => a.href)"""


def documents_address(page) -> str:
    """Where the signed-in page's own Documents link leads, or '' when it has
    none or more than one. The link is read and never pressed. Waits a while
    for it, since a page just signed in to is still being drawn."""
    for look in range(max(1, PAGE_WAIT_MS // 500)):
        if look:
            page.wait_for_timeout(500)
        if not is_safe_url(page.url or ""):
            return ""
        if looks_signed_out(page):
            return ""
        try:
            links = page.evaluate(_DOCUMENTS_LINKS)
        except BrowserError:
            continue        # the page was replaced while it was read
        found = {re.split(r"[?#]", url, maxsplit=1)[0].rstrip("/")
                 for url in links if is_documents_url(url)}
        if found:
            return found.pop() if len(found) == 1 else ""
    return ""


def open_documents(tab, address: str = "") -> None:
    """Load Documents in `tab`, one this run opened itself. With no address
    the site's front page is opened there first, for its Documents link. The
    caller asks whether it arrived."""
    if not address and open_sign_in(tab):
        address = documents_address(tab)
    if not is_documents_url(address):
        return
    try:
        tab.goto(address, wait_until="domcontentloaded", timeout=30000)
    except BrowserError as e:
        # Never the error's words, which hold the address.
        log.info("Documents did not open (%s)", error_kind(e))


def _require_documents(page) -> None:
    if is_safe_url(page.url or "") and looks_signed_out(page):
        raise SessionExpired()
    if not is_documents_url(page.url or ""):
        raise ListStopped("Open Documents in the Rocket Mortgage sign-in window.")


def _date(text: str) -> str:
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _loan_of(url: str) -> str:
    """The loan a PDF's address names, or '' for any other address."""
    try:
        parts = urlsplit(url or "")
        if not (parts.scheme == "https" and parts.netloc in _PDF_HOSTS and is_safe_url(url)):
            return ""
        old = _OLD_PDF_PATH.fullmatch(parts.path)
        if old:
            return "" if parts.query or parts.fragment else old[1]
        path = _PDF_PATH.fullmatch(parts.path)
        return path[1] if path and parse_qs(parts.query).get("doc_guid") else ""
    except ValueError:
        return ""


# The words a document's address is known to hold. Any other is said by its
# kind alone.
_KNOWN_WORDS = frozenset("mortgage servicing documents view api v1 download loans statements".split())
_KNOWN_KEYS = frozenset(("doc_guid", "brand_name", "doc_name"))


def _shape(text: str) -> str:
    """What a text is made of, never what it says."""
    kinds = [name for test, name in ((r"[A-Za-z]", "letters"), (r"[0-9]", "digits"),
                                     (r"%", "percent"), (r"\s", "space"), (r"[-_]", "dash"),
                                     (r"[^A-Za-z0-9%\s_-]", "other")) if re.search(test, text)]
    return "<%s>" % "+".join(kinds or ["empty"])


def _link_shape(url: str) -> str:
    """A link's address with every part this app does not know masked."""
    try:
        parts = urlsplit(url or "")
        keys = parse_qs(parts.query, keep_blank_values=True)
    except ValueError:
        return "<not an address>"
    host = parts.netloc if parts.netloc in _PDF_HOSTS else "<another host>"
    path = "/".join(s if not s or s in _KNOWN_WORDS else _shape(s) for s in parts.path.split("/"))
    names = [k for k in sorted(keys) if k in _KNOWN_KEYS]
    others = len(keys) - len(names)
    return "%s%s with %s%s" % (host, path[:300], ", ".join(names) or "no known key",
                               " and %d other" % others if others else "")


def _unread(rows) -> str:
    """Which rows could not be read and what was wrong, in our own words.
    Each kind of trouble is said once, with the places it was at."""
    found = {}
    for place, row in rows:
        if row is None:
            why = "its name is not one link"
        elif not _NEW_TAB.sub("", row[0]):
            why = "it has no name"
        elif not _date(row[2]):
            why = "its date is written as " + _shape(row[2])
        else:
            why = "its link is " + _link_shape(row[3])
        found.setdefault(why, []).append(str(place))
    return " ".join("Row %s: %s." % (", ".join(places), why) for why, places in list(found.items())[:5])


def _view(page, before: str = "") -> dict:
    """The page of the list on screen, its rows as many as it says."""
    _require_documents(page)
    try:
        handle = page.wait_for_function(_SETTLED, arg=before, timeout=PAGE_WAIT_MS)
        try:
            raw = handle.json_value()
        finally:
            handle.dispose()
    except BrowserError:
        _require_documents(page)
        raise ListStopped("The Documents table did not show a whole page of documents.") from None
    first, last, total = map(int, _RANGE.fullmatch(raw["range"]).groups())
    if not 1 <= first <= last <= total:
        raise ListStopped("The Documents page numbers do not add up.")
    rows, unread = [], []
    for place, row in enumerate(raw["rows"], first):
        title, group, shown, url = row or ("", "", "", "")
        title, date = _NEW_TAB.sub("", title), _date(shown)
        if not title or not date or not _loan_of(url):
            unread.append((place, row))
        rows.append({"title": title, "group": group, "date": date, "url": url})
    if unread:
        raise ListStopped("%d of the %d rows on this page could not be read. %s"
                          % (len(unread), len(raw["rows"]), _unread(unread)))
    return {"range": raw["range"], "first": first, "last": last, "total": total, "rows": rows}


def _arrow(page, wanted):
    """The one arrow of the list's nav that is named `wanted`."""
    found = []
    controls = page.evaluate_handle(_CONTROLS)
    try:
        for handle in controls.get_properties().values():
            el = handle.as_element()
            if el is None:
                continue
            # A label with no letter in it is the arrow's own picture.
            labels = [t for t in control_labels(el) if re.search(r"\w", t)]
            if any(wanted.fullmatch(t) for t in labels):
                found.append((el, labels))
    finally:
        controls.dispose()
    if len(found) != 1:
        raise ListStopped("The arrow to another page of Documents was not found by its name.")
    el, labels = found[0]
    if not all(is_safe_control(t) for t in labels) or not el.evaluate(_TURNS_A_PAGE):
        raise ListStopped("The arrow to another page of Documents is not one this app presses.")
    return el


def _turn(page, now: dict, forward: bool) -> dict:
    """The next or previous page of the list, right beside this one."""
    _require_documents(page)
    try:
        _arrow(page, _NEXT if forward else _PREVIOUS).click(timeout=5000)
    except BrowserError:
        _require_documents(page)
        raise ListStopped("The arrow to another page of Documents did not answer.") from None
    then = _view(page, now["range"])
    beside = then["first"] == now["last"] + 1 if forward else then["last"] == now["first"] - 1
    if not beside or then["total"] != now["total"]:
        raise ListStopped("The Documents list changed while it was read.")
    return then


def collect_documents(page) -> List[dict]:
    """Every document of the list, as {title, group, date, account,
    document_id}. Raises rather than hand back a part of it."""
    forget_list()
    now = _view(page)
    for _ in range(_MAX_PAGES):
        if now["first"] == 1:
            break
        now = _turn(page, now, forward=False)
    rows = list(now["rows"])
    for _ in range(_MAX_PAGES):
        if now["last"] == now["total"]:
            break
        now = _turn(page, now, forward=True)
        rows += now["rows"]
    if now["last"] != now["total"] or len(rows) != now["total"]:
        raise ListStopped("The Documents list could not be read to its end.")
    if len({r["url"] for r in rows}) != len(rows):
        raise ListStopped("The Documents list showed one document twice.")
    loans = {_loan_of(r["url"]) for r in rows}
    if len(loans) != 1:
        raise ListStopped("The Documents list holds more than one loan, which this app cannot tell apart yet.")
    loan, = loans
    # A document is known by its loan, name and day, since nothing has shown
    # that the id in its address stays the same. Two of one name and day are
    # told apart by the file name the address gives, never by their place.
    docs, seen, found = [], {}, {}
    order = {r["url"]: i for i, r in enumerate(sorted(
        rows, key=lambda r: (parse_qs(urlsplit(r["url"]).query).get("doc_name", [""])[0], r["url"])))}
    for r in sorted(rows, key=lambda r: order[r["url"]]):
        same = (r["title"].casefold(), r["date"])
        seen[same] = seen.get(same, 0) + 1
        r["id"] = sha256("|".join(("rocketmortgage", loan, *same, str(seen[same]))).encode()).hexdigest()
    for r in rows:
        found[r["id"]] = r
        docs.append({"title": r["title"], "group": r["group"], "date": r["date"],
                     "account": "Loan " + loan[-4:], "document_id": r["id"]})
    _RUN.update(page=page, rows=found, loan=loan, files={})
    return docs


def list_ready(page) -> bool:
    try:
        _view(page)
    except (SessionExpired, ListStopped):
        return False
    return True


# -- one PDF --------------------------------------------------------------------

_LOAN_NUMBER = re.compile(r"\bloan\s*(?:number|no\.?|#)\s*[:#]?\s*([0-9xX*][0-9xX*\- ]{3,}[0-9])", re.I)


def _names_another_loan(data: bytes, loan: str) -> bool:
    """Whether the PDF prints a loan number and none it prints is this one.
    A mask counts by its last four digits. A PDF that prints none, a notice
    or a scan, says nothing either way."""
    try:
        text = "\n".join(pdf_reader.page_texts(data, pages=1) or ())
    except Exception:
        return False
    digits = [re.sub(r"[^0-9]", "", n) for n in _LOAN_NUMBER.findall(text)]
    return bool(digits) and not any(n[-4:] == loan[-4:] for n in digits)


def _fetch(page, url: str) -> bytes:
    """The bytes at a document's own address, b"" when it gave none."""
    _require_documents(page)
    if not _loan_of(url):
        raise ListStopped("A document's address is not one this app asks for.")
    response = None
    try:
        # No redirect is followed, so nothing off this address is asked.
        response = page.request.get(url, max_redirects=0, timeout=60000)
        kind = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        log.info("A document's address answered %d", response.status)
        if response.status == 429:
            raise ListStopped("Rocket Mortgage is limiting downloads. Try again later.")
        if response.status in (301, 302, 303, 307, 308, 401, 403) or (
                response.status == 200 and kind in ("text/html", "application/xhtml+xml")):
            raise SessionExpired()
        return intake.body(response) if response.status == 200 else b""
    except (BrowserError, intake.TooLarge):
        return b""
    finally:
        if response is not None:
            response.dispose()


def _read_again(page) -> List[dict]:
    _require_documents(page)
    page.reload(wait_until="domcontentloaded", timeout=30000)
    return collect_documents(page)


def download_document(page, document_id: str, out_path: Path) -> bool:
    """Save one document of the list. False when it alone could not be had,
    and last_refusal() says why."""
    _REFUSAL["why"] = ""
    if _RUN.get("page") is not page:
        collect_documents(page)
    row = _RUN["rows"].get(document_id)
    if row is None:
        raise ListStopped("The document is not in the Documents list any more.")
    try:
        data = _fetch(page, row["url"])
    except SessionExpired:
        # One refused document may be only that one. The list says whether
        # the session is gone.
        files = dict(_RUN["files"])
        refused.list_again(lambda: _read_again(page), SessionExpired, ListStopped)
        _RUN.setdefault("files", {}).update(files)
        _REFUSAL["why"] = "refused"
        return False
    if not data.startswith(b"%PDF-"):
        _REFUSAL["why"] = "unreadable" if data else "refused"
        return False
    # Two statements are never one file. A notice may be sent twice as it was.
    file = sha256(data).hexdigest()
    other = _RUN["files"].get(file)
    notice = row["group"].casefold().startswith("other")
    if _names_another_loan(data, _RUN["loan"]) or (other not in (None, document_id) and not notice):
        _REFUSAL["why"] = "wrong"
        return False
    shared_folder.write_bytes(out_path, data)
    _RUN["files"][file] = document_id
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
