"""1&1's site, as far as this first shell knows it.

When the site changes, repair this file only.

STATUS, NOT BUILT (#306). This is the shell a tester signs in with and
Records in. It opens the 1&1 Control-Center in a browser profile of its own.
The person signs in themselves. Record and Diagnose watch the tab they leave
open. Where the documents are listed and how their PDFs arrive wait on the
recording. Discover and every download raise NotBuilt, which says to Record
one trip to a document, since a recording is what the real app is written
from (docs/testing-a-provider.md).

What this shell does know is how to tell a sign-in page, by its address or a
password field. Record also looks for a sign-out control before it starts.
The layout of the account pages waits for the recording. Every address it
acts on is on 1und1.de or a subdomain.

SAFETY. A telecom account, with payments and contract settings.
  Strictly READ-ONLY, and in this shell nothing is pressed at all. No
  function here clicks, types, selects, submits a form or confirms a dialog.
  The one navigation is opening the Control-Center, in a tab this run opened
  itself, when no tab of the person's is on 1&1's site. Record
  uses the guard below to mark each control a person pressed. Every host
  outside the provider's own domains is refused.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional
from urllib.parse import unquote, urlsplit

from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.run_reporting import after_sign_in
from paperpull_core.urls import is_safe_url as _host_allows, sign_in_address

log = logging.getLogger("oneandone_docs.site")

# The provider's own domain.
ALLOWED_HOSTS = ("1und1.de",)

BASE = "https://control-center.1und1.de"
URLS = {
    "home": BASE + "/",
    # Open the Control-Center for the person to sign in.
    "login": BASE + "/",
}

RECORDING_ADVICE = ("Then check the recording for private details and attach it "
                    "to issue #306.")

# Diagnose writes this down, so a survey file says it came from a shell.
NOT_MAPPED = ("1&1 is not built yet. This first build only opens "
              "the site for a sign-in, and Record and Diagnose. " + RECORDING_ADVICE)


def not_built_words() -> str:
    """What Discover, Pilot, Run All and every download say instead of
    guessing, in the words of where the run is. Plain words, no address,
    nothing from a page."""
    return (
        "1&1 is not built yet, so this run lists and downloads "
        "nothing. This first build opens the site for you to sign in, and "
        f"nothing more. To help build it, sign in, then {after_sign_in(record=True)}, "
        "and click your way to one document the way you always do, then stop "
        f"the recording. {RECORDING_ADVICE} Every run but the "
        "sign-in, Record and the support report stops until it is built.")


# The words as a terminal reads them, for anything that wants them without
# asking where the run is.
NOT_BUILT = not_built_words()


class NotBuilt(RuntimeError):
    """Asked for a list or a document this first build cannot read."""

    def __init__(self, what: str = ""):
        super().__init__(not_built_words())
        self.what = what


class SessionExpired(RuntimeError):
    """1&1 answered with a sign-in page instead of a document.
    Nothing in this shell raises it yet. The engine stops a run on it."""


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

# Lowercased route fragments of a sign-in page. The address of a first
# shell's sign-in is not known, so these are the routes sites commonly draw
# one on. The password field below notices any sign-in form these miss.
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
    tab ended on the site."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log.info("sign-in page failed (%s)", type(e).__name__)
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


# -- what this first build cannot do yet ---------------------------------------

def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """The list of documents, which this first build cannot read."""
    raise NotBuilt("the list of documents")


def download_document(page, *args, **kwargs) -> bool:
    """Save one document. Not built, so this refuses rather than press or
    fetch anything."""
    raise NotBuilt("a document's PDF")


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
    report = {"pages": [], "responses": [], "mapped": False}
    try:
        page.wait_for_timeout(dwell_ms)
    except Exception:
        pass
    report["pages"].append(_page_summary(page))
    return report
