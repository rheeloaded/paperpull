"""Republic Services' site, as far as this first shell knows it.

When the site changes, repair this file only.

STATUS, NOT BUILT (#286). This is the shell a tester signs in with and
Records in. It opens Republic Services' site in a browser profile of its
own, the person signs in there themselves, and Record and Diagnose watch the
tab they leave open. Which page lists invoices, how two service accounts
under one sign-in are told apart, and how an invoice's PDF arrives are not
known, and nothing here guesses at them. Discover and every download raise
NotBuilt, which says to Record one trip to a document, since a recording is
what the real app is written from (docs/testing-a-provider.md).

What this shell does know is how to tell a sign-in page, by its address or a
password field. The request names only the site, www.republicservices.com,
so the sign-in window opens at its root and the person goes to sign in from
there. The address words below are the usual ones for a sign-in page, not
measured on this site, and only ever make a page read as signed out. The
password field notices any sign-in form they miss. It knows no shape of a
signed-in page, so it never says a session is signed in. That waits for the
recording.

SAFETY. A waste and recycling hauler's account, with bill payments, autopay,
saved cards and bank accounts, pickups to schedule, containers to order and
service to start, change or stop.
  Strictly READ-ONLY, and in this shell nothing is pressed at all. No
  function here clicks, types, selects, submits a form or confirms a
  dialog. The one navigation is opening the site, in a tab this run opened
  itself, when no tab of the person's is on Republic Services' site. The
  guard below is what Record marks each control a person pressed against,
  and what the real build will hold every press to. Every host but
  republicservices.com and its subdomains is refused.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.run_reporting import after_sign_in
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("republicservices_docs.site")

# Every host this app will read from. Anything else is refused. The site the
# request names is www.republicservices.com, a subdomain, so it is in, and so
# is any other subdomain a sign-in hands over to.
ALLOWED_HOSTS = ("republicservices.com",)

BASE = "https://www.republicservices.com"
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the sign-in address the request names (#286).
    "login": BASE + "/",
}

# Diagnose writes this down, so a survey file says it came from a shell.
NOT_MAPPED = ("Republic Services is not built yet. This first build only opens "
              "the site for a sign-in, and Record and Diagnose.")


def not_built_words() -> str:
    """What Discover, Pilot, Run All and every download say instead of
    guessing, in the words of where the run is. Plain words, no address,
    nothing from a page."""
    return (
        "Republic Services is not built yet, so this run lists and downloads "
        "nothing. This first build opens the site for you to sign in, and "
        f"nothing more. To help build it, sign in, then {after_sign_in(record=True)}, "
        "and click your way to one document the way you always do, then stop "
        "the recording. The recording.json it writes in this provider's "
        "Diagnostics folder is what the real app is built from. Read it "
        "through, then attach it to issue #286 on GitHub. Every run but the "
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
    """Republic Services answered with a sign-in page instead of a document.
    Nothing in this shell raises it yet. The engine stops a run on it."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a waste and recycling hauler's bills, in
# English. Never pay, never set up autopay or save a card or bank account,
# never schedule, add or change a pickup, never order or swap a container,
# never start, move, pause or stop service, never report or dispute
# anything, never switch how bills arrive, never change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving. "Pay" at the start of a word, as in Paybills, and in
    # QuickPay and ePay, while a word that only ends in its letters,
    # Display, stays allowed.
    r"(transfer|\bwire\b|\bpay|quick\s*pay|\be-?pay|\bpaid\b|payment|autopay|auto\s*pay|"
    r"\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bstop\b|\bwallet\b|"
    r"\b(credit|debit)\s+cards?\b|\bbank\s+accounts?\b|\bsaved\s+(cards?|accounts?)\b|"
    r"\bpromise\s+to\s+pay|\bextension\b|\bbalance\s+due\b|"
    # Pickups, containers and service
    r"\bschedul|\bpick\s*-?\s*ups?\b|\bbulk\b|\bextra\b|\bspecial\s+collection|"
    r"\bcontainers?\b|\bcarts?\b|\bbins?\b|\bdumpsters?\b|\broll\s*-?\s*off|"
    r"\b(start|add|change|move|transfer|pause|suspend|resume|stop|cancel|new)\s+"
    r"(my\s+|your\s+|the\s+|a\s+)?services?\b|\bservice\s+requests?\b|"
    r"\bvacation\s+hold|\bhold\b|\bmoving\b|\bmissed\b|\breport\s+(a|an)\b|"
    r"\bdispute|\bclaim|\bfeedback|\bsurvey|\breview\b|\bquote\b|"
    r"\bapply\b|\bapplication|\bbuy\b|\bpurchase|\bshop\b|\bupgrade|\bdowngrade|"
    r"\boffers?\b|\bdeals?\b|\bpromo|"
    # Opening anything but a document, adding an account or a person,
    # closing. "Open" and "View" alone are a document's own button, and
    # beside an account's word they need an invoice, a bill or a document
    # after it.
    r"\bopen\b[\w\s-]{0,30}?\b(accounts?|services?)\b"
    r"(?!\s+(accounts?\s+)?(invoices?|bills?|statements?|documents?))|"
    r"\badd\b[\w\s-]{0,20}?\b(accounts?|users?|propert(y|ies)|address(es)?|locations?)\b|"
    r"\blink\s+(an?\s+|my\s+|your\s+)?(accounts?|propert(y|ies))\b|"
    r"\bclose\s+(my\s+|the\s+|this\s+|an?\s+)?account|"
    # Ordering, requesting, signing and uploading, and how bills arrive. A
    # paper bill or a copy can carry a fee, and a switch to or from
    # paperless billing changes how they arrive.
    r"\border\b|\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bpaperless|\bcop(y|ies)\b|"
    r"\bduplicate|\breprint|\bswitch\s+to\b|delivery\s+(preference|option)|\bgo\s+green\b|"
    # eBill is as often the paperless sign-up as a document, so it is
    # refused alone and beside any other word.
    r"\be-?bills?\b|"
    # Printing opens the browser's own print dialog, and resending,
    # forwarding or sharing an invoice sends it somewhere.
    r"\bprint|\bre-?send|\bforward|\bshar(e|es|ed|ing)\b|"
    # The account and the person's own data
    r"\balerts?\b|\bnotifications?\b|\breminders?\b|\btext\s+(alerts?|messages?)\b|"
    r"\benrol|\bregister|\bnickname|\bauthori[sz]|"
    r"\bpassword|\bpasscode|\busername|\bprofile\b|\bsettings?\b|\bpreferences?\b|"
    r"\baddress\b|\be-?mail\b|\bphone\b|contact\s+(us|info|information|details)|\bchat\b|"
    # Word boundaries on both sides of the verb stems, so "Credit" stays
    # allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|\bmodif|"
    r"\bset\s+up\b|\bdelet|\bremov(e|es|ed|ing|al)\b|\bcancel|\bsubmit|\bconfirm\b|"
    r"\baccept\b|\bagree\b|\bmark\s+as\s+read\b|\barchive\b|"
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist.
SAFE_DOC_CONTROL_RE = re.compile(
    # "Open" and "View" alone are a document's own button. Beside any other
    # word they need a document's word too, since "Open a new account"
    # opens one.
    r"(download|\bpdf\b|^\s*view\s*$|^\s*open\s*$|"
    r"invoices?\b|\bbills?\b|statements?\b|documents?\b|"
    r"\bbilling\s+(history|statements?|documents?)\b|"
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
    "your session has expired", "session timed out", "too many attempts",
]

# Lowercased address fragments of a sign-in page. The request names only the
# site, so these are the usual words of a sign-in address, not measured on
# this site. They only ever make a page read as signed out, and the password
# field below notices any sign-in form they miss.
LOGIN_URL_MARKERS = ["/login", "/log-in", "/signin", "/sign-in"]

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


def looks_signed_out(page) -> bool:
    """True where the page is a sign-in page by its address, shows a
    password field, or cannot say where it is."""
    try:
        url = (page.url or "").lower()
    except Exception:
        # A page that cannot say where it is is treated as signed out, the
        # safe answer.
        return True
    if not url or any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        return True
    return False


def detect_security_challenge(page) -> Optional[str]:
    """Names the code, CAPTCHA or throttling prompt on screen, or None.
    Visible text only, and never a reason to think a session is signed in
    when it finds nothing."""
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        body = ""
    hay = title + "\n" + body[:2000]
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting detected: '{m}'"
    return None


def open_sign_in(page) -> bool:
    """Republic Services' site, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log.info("sign-in page failed: %s", e)
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


# -- what this first build cannot do yet ---------------------------------------

def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every invoice the account lists. Not built, so this refuses rather
    than read a page it does not know."""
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
                      else "(not on republicservices.com)")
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
