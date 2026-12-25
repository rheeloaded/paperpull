"""Atruvia OnlineBanking document adapter, version 0.4.2."""
from __future__ import annotations

import logging
import re
from typing import List, Optional
from urllib.parse import urlsplit

from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.run_reporting import after_sign_in
from paperpull_core.urls import is_safe_url as _host_allows, sign_in_address

log = logging.getLogger("atruvia_docs.site")

# Every installation chooses its own bank from a trusted local config.
# The origin is exact: no suffix wildcard, sibling bank or discovered host.
PORTAL_PATH = "/services_cloud/portal"
BASE = ""
ALLOWED_HOSTS = ()
URLS = {}


def configure(base_url: str) -> None:
    """Accept an explicit HTTPS bank origin (or its stable portal URL).

    The local user is responsible for choosing the genuine bank domain.
    On PaperPull Server, AppSpec.url_settings separately limits addresses
    to code-reviewed bank domains before configure() is called.
    """
    global BASE, ALLOWED_HOSTS, URLS, _mailbox
    BASE, ALLOWED_HOSTS, URLS = "", (), {}
    _mailbox = None
    if not isinstance(base_url, str):
        raise ValueError("Set base_url in the selected account's config JSON to your bank's HTTPS address.")
    addr = base_url.strip()
    try:
        parts = urlsplit(addr)
        host = parts.hostname or ""
        if (not re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/services_cloud/portal/?)?/?", addr)
                or parts.path.rstrip("/") not in ("", PORTAL_PATH)
                or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
                or not _host_allows(addr, (host,), subdomains=False)):
            raise ValueError
    except ValueError:
        raise ValueError("Set base_url in the selected account config to the genuine HTTPS bank origin, e.g. https://www.example-bank.de (replace this example). No sign-in parameters.") from None
    BASE = "https://" + host
    ALLOWED_HOSTS = (host,)
    URLS = {"home": BASE + PORTAL_PATH, "login": BASE + PORTAL_PATH}


ADAPTER_VERSION = "0.4.2"
RELEASE_CANDIDATE = "RC4"

class SessionExpired(RuntimeError):
    """The bank returned to sign-in instead of a document."""


def is_safe_url(url: str) -> bool:
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


# The shell never presses anything. These conservative labels are used
# only to annotate the human's recorded steps; future automation needs
# additional route, exact-control and document-identity checks.
FORBIDDEN_CONTROL_RE = re.compile(
    r"überweis|ueberweis|lastschrift|dauerauftrag|echtzeit|zahlung|"
    r"geld\s*(senden|anfordern|abheben|einzahlen)|umbuch|transfer|"
    r"\bpay\b|payment|withdraw|deposit|\bsend\b|"
    r"\bkauf(en)?\b|\bverkauf(en)?\b|wertpapierorder|order\s*(erteil|änder|lösch)|"
    r"bestell|beantrag|antrag|abschlie[ßs]|kündig|freigab|freigeb|"
    r"sperr|entsperr|aktivier|\bpin\b|\btan\b|securego|passwort|"
    r"einstell|profil|änder|aender|bearbeit|\bedit\b|\bupdate\b|"
    r"lösch|loesch|entfern|abmeld|\bdelete\b|\bremove\b|"
    r"bestätig|bestaetig|zustimm|akzeptier|unterschreib|signier|"
    r"hochlad|upload|nachricht\s*(schreib|send)|"
    r"als\s+(un)?gelesen|mark\s+as\s+(un)?read|archivier|verschieb|"
    r"\bconfirm\b|\bsubmit\b|\blog\s*out\b|\bsign\s*out\b", re.I
)
SAFE_DOC_CONTROL_RE = re.compile(
    r"^(?:postfach|posteingang|dokumente|kontoausz[üu]ge|"
    r"herunterladen|download|pdf herunterladen|pdf anzeigen|"
    r"weitere anzeigen|mehr anzeigen|alle anzeigen|filter|"
    r"filter anwenden|filtern|archiv|dokumente anzeigen|weiter|zurück)$", re.I
)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name or (FORBIDDEN_CONTROL_RE.search(name) or
                    SETTINGS_CONTROL_RE.search(name) or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.fullmatch(name))


LOGIN_URL_MARKERS = ["/services_auth/", "/portal-oauth/", "/login", "/logout"]
SECURITY_CHALLENGE_MARKERS = [
    "bitte bestätigen sie die anmeldung", "anmeldung bestätigen",
    "bitte geben sie die tan ein", "tan eingeben",
    "freigabe in der app erforderlich", "sitzung ist abgelaufen",
    "sitzung abgelaufen", "captcha", "enter the code", "verification code",
    "session timed out", "access denied",
]
RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "http error 429",
    "zu viele anfragen", "zu viele versuche",
]


def looks_signed_out(page) -> bool:
    try:
        url = page.url or ""
        if not is_safe_url(url):
            return True
        path = urlsplit(url).path.lower()
        if any(m in path for m in LOGIN_URL_MARKERS) or sign_in_address(url):
            return True
        if page.locator("input[type='password']").count() > 0:
            return True
        # A visible authentication or verification prompt is not a suitable
        # page to record even if it is displayed at a portal address.
        if detect_security_challenge(page):
            return True
    except Exception:
        return True
    return False


def detect_security_challenge(page) -> Optional[str]:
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
        body = ""
    hay = title + "\n" + body[:2000]
    for marker in SECURITY_CHALLENGE_MARKERS:
        if marker in hay:
            return f"Security challenge detected: '{marker}'"
    for marker in RATE_LIMIT_MARKERS:
        if marker in hay:
            return f"Possible rate limiting detected: '{marker}'"
    return None


def open_sign_in(page) -> bool:
    """Open the stable portal URL in a tab the orchestrator created."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception as exc:
        log.info("sign-in page failed: %s", type(exc).__name__)
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


from atruvia_mailbox import Mailbox, MailboxError

_mailbox = None


def mailbox(page, config=None):
    global _mailbox
    if _mailbox is None or _mailbox.page is not page:
        import sys
        _mailbox = Mailbox(page, sys.modules[__name__], config)
    elif config is not None:
        _mailbox.config = config
    return _mailbox


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    return mailbox(page, config).collect(keep)


def download_document(page, doc, out_path) -> bool:
    return mailbox(page).download(doc, out_path)


def _page_summary(page) -> dict:
    """Collect shaped diagnostic metadata only from the user's bank tab."""
    out = {"url": "", "title": "", "on_site": False}
    try:
        url = page.url or ""
        out["on_site"] = is_safe_url(url)
        if not out["on_site"]:
            return out
        # Leave query parameters and fragments out of the survey.
        out["url"] = redact(re.split(r"[?#]", url, maxsplit=1)[0])
        if looks_signed_out(page):
            out["signed_out"] = True
            return out
    except Exception:
        return out
    try:
        out["title"] = redact(page.title() or "")
        heads = page.locator("h1, h2, h3").all_inner_texts()
        out["headings"] = [redact(h.strip())[:80] for h in heads if h.strip()][:30]
    except Exception:
        pass
    controls = []
    for role in ("link", "button", "tab", "menuitem"):
        try:
            loc = page.get_by_role(role)
            for i in range(min(loc.count(), 80)):
                el = loc.nth(i)
                try:
                    label = (el.inner_text(timeout=300) or "").strip()
                except Exception:
                    label = ""
                if not label:
                    try:
                        label = (el.get_attribute("aria-label") or "").strip()
                    except Exception:
                        label = ""
                if label:
                    controls.append({"role": role, "text": redact(label)[:60],
                                     "safe": is_safe_control(label)})
        except Exception:
            pass
    out["controls"] = controls
    return out


def survey(page, dwell_ms: int = 2000) -> dict:
    try:
        page.wait_for_timeout(dwell_ms)
    except Exception:
        pass
    return {"pages": [_page_summary(page)], "responses": [], "mapped": True}
