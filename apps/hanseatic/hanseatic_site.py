"""Hanseatic Bank's site, as far as this first shell knows it.

When the site changes, repair this file only.

The Postbox is read through the signed-in browser. The browser handles
all bank authentication and creates the PDF downloads. PaperPull opens
only document links and the Postbox's history control.
"""
from __future__ import annotations

import hashlib
import logging
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from paperpull_core import redirects
from paperpull_core import intake, pressing, recorder, urls
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.words import words_for
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("hanseatic_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("hanseaticbank.de",)

BASE = "https://meine.hanseaticbank.de"
URLS = {
    "home": BASE,
    # login.bat opens this, the sign-in address the request names (#176).
    "login": BASE + "/de/register/sign-in",
}

class ListStopped(RuntimeError):
    """The Postbox or a document could not be read unambiguously.

    `code` names the check that stopped it, in fixed words of this file's own
    and never the page's, for the run to say and a failure file to carry
    (failure.list_code)."""

    def __init__(self, why: str = "", *, code: str = ""):
        super().__init__(why or code)
        self.code = code


# The fixed words for the stops with a step of their own, and what the person
# does about each (next_step).
NOT_OPEN = "the postbox is not open"
STRAY_CODE = "a download came that no open asked for"
_NEXT_STEP = {
    NOT_OPEN: "Open the Postbox in the Hanseatic Bank browser and run again.",
    STRAY_CODE: "Any file set aside is in Manual Review.",
}


def next_step(stop) -> str:
    """What the person does about a list stop, in fixed words, or "" for one
    that has no step of its own. Never the stop's text."""
    return _NEXT_STEP.get(getattr(stop, "code", None), "")


class SessionExpired(RuntimeError):
    """The bank requires the user to restore access to the Postbox."""


class LeftForYou(RuntimeError):
    """One listed document this run does not take, said in a note naming
    its date, while the run goes on with the rest. Not a list stop. It is
    raised only for a row of a list read whole, whose own row now has a
    twin or a link that names an action, and every other row still reads.
    download_one handles it, so it never reaches the run's loop."""


class LookAlike(LeftForYou):
    """The document's row now has a twin on the page that nothing tells
    apart, so neither is taken."""


class LinkRefused(LeftForYou):
    """The row's link names an action rather than a document."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a German bank and broker, whose pages may be
# in German or English. Never move money, never pay, never buy, sell or
# place an order, never start, change or pause a savings plan, never open,
# close, lock or replace anything, never take out credit, never change a
# setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, German. "Übertrag" is a depot moved to another bank.
    r"((ue|ü)berweis|(ue|ü)bertrag|\bechtzeit|dauerauftr|lastschrift|\bumbuch|"
    r"\bsenden\b|\bzahl(en|ung)\b|\bbezahl|geld\s+(senden|anfordern)|\bauszahl|"
    r"\beinzahl|\babheb|\bvorlage|\bempf(ae|ä)nger|\bzur(ue|ü)ckbuch|"
    r"widersprech|widerspruch|"
    # Trading, German. Kaufen and Verkaufen are what a trade button says.
    # "Kauf" alone is in the name of every Wertpapierabrechnung, so only a
    # label that is nothing but that word is refused.
    r"\bkaufen\b|\bverkaufen\b|^\s*(ver)?kauf\s*$|\border\b|\bhandel|\bzeichn|"
    r"\blimit|\bstop\b|\bkurs\s*alarm|\bpreis\s*alarm|\bsparplan\s+"
    r"(anlegen|einrichten|erstellen|(ae|ä)ndern|pausieren|aussetzen|l(oe|ö)schen)|"
    # Credit of any kind, Ratenkredit, Wertpapierkredit and a Kreditrahmen
    # included, while "Kreditkarte" passes.
    r"r(ue|ü)ckzahlungsrate|referenzkonto|wunsch\s*-?pin|wunschkonto|"
    r"kredit\b|\bdispo|rahmen\b|\bhebel|\bderivat|\bupgrade|"
    # Cards, accounts and the person's own data, German.
    r"\ber(oe|ö)ffn|\bbeantrag|\bantrag\b|\bk(ue|ü)ndig|\bsperr|entsperr|\bpin\b|"
    r"\bfreigeb|\bfreigabe|\bbest(ae|ä)tig|\bzustimm|\bakzeptier|"
    r"\b(ae|ä)nder|\bbearbeit|\bl(oe|ö)sch|\bentfern|\barchivier|\beinricht|"
    r"\baktivier|deaktivier|\babschlie(ss|ß)|\bhinzuf(ue|ü)g|\banlegen\b|"
    r"als\s+gelesen|gelesen\s+markier|\bfreistellungsauftrag\s+(erteilen|anlegen|(ae|ä)ndern)|"
    r"\bkontowecker|\bbenachrichtigung|"
    r"\babmeld|\bpasswort|\bkennwort|\bger(ae|ä)t|\badresse\b|\be-?mail\b|"
    r"\btelefon|\bhandynummer|pers(oe|ö)nliche\s+daten|\beinstellung|"
    # Ordering, requesting, signing, uploading and entering data, German.
    # A loss certificate asked for closes the year's loss pot, and a paper
    # copy or a duplicate can carry a fee. "Papier" at a word's start only,
    # since every Wertpapierabrechnung holds it.
    r"anforder|bestell|unterschreib|unterzeichn|\bsignier|hochlad|aktualisier|"
    r"hinterleg|freischalt|\bbeauftrag|\bper\s+post\b|\bpapier|duplikat|\bkopie|"
    r"zweitschrift|\b\w*(konto|depot)\s+(er)?(oe|ö)ffnen|"
    # Opening anything but a document, requesting, signing, uploading,
    # paper and copies, credit and cards, English.
    r"\bopen\b[\w\s-]{0,30}?\b(accounts?|depots?|portfolios?|cards?|overdraft|"
    r"positions?|loans?|savings|investments?)\b(?!\s+(statements?|documents?))|"
    r"\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bcop(y|ies)\b|\bduplicate|"
    r"\block\b|\bunlock|\breplac|\bactivat|overdraft|credit\s+(line|limit|increase)|"
    r"\bloans?\b|\bborrow|\bmargin\b|"
    r"\bclose\s+(my\s+|the\s+|this\s+|an?\s+)?(account|depot|portfolio|card)|"
    # Money moving and trading, English
    r"transfer\b|\bwire\b|\bpay\b|payment|\bdeposit|withdraw|\bbuy\b|\bsell\b|"
    r"\btrade\b|savings\s+plan|\bstanding\s+order|direct\s+debit|"
    # Word boundaries on both sides of the verb stems, so "Credit" and
    # "Exchange" stay allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\bdelet|\bremov(e|es|ed|ing|al)\b|\bsubmit|\bconfirm\b|\baccept\b|"
    r"\bmark\s+as\s+read\b|\barchive\b|log\s*out|logout|sign\s*out)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist.
SAFE_DOC_CONTROL_RE = re.compile(
    # "Open", "Öffnen", "View" and "Anzeigen" alone are a document's own
    # button. Beside any other word they need a document's word too, since
    # "Kinderdepot öffnen" and "Open a child account" open an account.
    r"(herunterladen|download|\bpdf\b|^\s*anzeigen\s*$|^\s*(oe|ö)ffnen\s*$|"
    r"^\s*view\s*$|^\s*open\s*$|"
    r"postbox|postfach|mailbox|\binbox\b|dokument|document|kontoauszug|ausz(ue|ü)ge|"
    r"abrechnung|steuer|\btax\b|ertr(ae|ä)gnis|"
    r"verlustbescheinigung|kosteninformation|mitteilung|statement|"
    r"\bconfirmations?\b|\barchiv\b|mehr\s+(anzeigen|laden)|weitere nachrichten anzeigen|show\s+more|load\s+more)", re.I)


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
    # German
    "tan eingeben", "geben sie die tan ein", "bestätigungscode", "sicherheitscode",
    "code eingeben", "geben sie den code ein", "zu viele versuche",
    "sitzung ist abgelaufen", "sitzung abgelaufen", "sie wurden abgemeldet",
    "aus sicherheitsgründen abgemeldet",
    # English
    "one-time code", "one time code", "enter the code", "verification code",
    "we sent a code", "are you a robot", "captcha", "access denied",
    "your session has expired", "session timed out",
]

# The public sign-in route is known even before the form renders.
LOGIN_URL_MARKERS = ["/register/sign-in"]

RATE_LIMIT_MARKERS = ["zu viele anfragen", "später erneut", "too many requests",
                      "rate limit", "try again later", "temporarily unavailable",
                      "unusual traffic", "http error 429"]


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
        if page.locator(recorder.PASSWORD_FIELD).count() > 0:
            return True
    except Exception:
        return True
    return False


# Require approval language near the bank's app name, rather than matching
# incidental mentions of Secure in the site's navigation and help text.
SECURE_APPROVAL_TEXT = re.compile(
    r"(?:(?:bestätig|freigeb|freigabe|authentifizier).{0,120}hanseatic bank secure"
    r"|hanseatic bank secure.{0,120}(?:bestätig|freigeb|freigabe|authentifizier)"
    r"|(?:sms[ -]?tan|(?:sms[ -]?)?tan).{0,35}eingeben"
    r"|geben sie.{0,35}(?:sms[ -]?tan|tan) ein)", re.I | re.S,
)


def _bank_path(page) -> str:
    url = page.url or ""
    if not is_safe_url(url):
        return ""
    parsed = urlsplit(url)
    if parsed.hostname != "meine.hanseaticbank.de":
        return ""
    return parsed.path or "/"


POSTBOX_PATH = re.compile(r"/de/postbox(?:/.*)?")


def _dialog_texts(page) -> list:
    """The text of each dialog the page shows, never the page around them,
    whose Postbox rows are message titles."""
    dialogs = page.get_by_role("dialog")
    return dialogs.all_inner_texts() if dialogs.count() else []


def postbox_approval_pending(page) -> bool:
    """True when the bank's own verification dialog is up on the Postbox.
    Only a dialog is read, since a message title such as one about the
    Hanseatic Bank Secure app is no prompt."""
    if not POSTBOX_PATH.fullmatch(_bank_path(page)):
        return False
    try:
        text = _dialog_texts(page)
    except Exception:
        return False
    return any(SECURE_APPROVAL_TEXT.search(part) for part in text)


# How long a run waits for the person to approve the bank's second
# verification, which the bank asks for after the first document (#277).
APPROVAL_WAIT_SECONDS = 180

# What the run says while it waits, and when the wait runs out. The person
# approves it, PaperPull never answers a verification itself.
APPROVAL_ASKED = (
    "Hanseatic Bank asks you to confirm it is you again. Approve it in the "
    "Hanseatic Bank Secure app, or type the code the bank sends into the browser "
    "window yourself, and sign in again if the bank asks. PaperPull presses nothing "
    "for it and waits up to three minutes, then opens the Postbox again itself.")
APPROVAL_BACK = "The Postbox is back. Carrying on."
APPROVAL_TIMED_OUT = (
    "The confirmation was not approved within three minutes, so the run stopped here. "
    "Everything saved is kept and is not downloaded again. Approve it in the browser, "
    "then press Resume to carry on from where this stopped.")


def wait_for_postbox_approval(page, timeout_seconds: Optional[float] = None,
                              seen: Optional[dict] = None) -> bool:
    """Wait for the user's approval and the visible Postbox to return.

    The bank can leave the Postbox once the person approves, for its start
    page, for a page asking for a code, or for its sign-in page when it asks
    for a sign-in again (#277). A sign-in or code page is waited through,
    pressing and typing nothing, for the person to finish it within the same
    time. A signed-in page of the bank that is not the Postbox is taken to
    the Postbox by its own link (reach_postbox), pressed at most once for
    each address the tab shows, and else waited on for the person to open
    it. Off the bank's site the wait ends at once.

    `seen["left"]` is set once the wait sees the tab on any address other
    than the Postbox, a page loaded or one routed inside the page alike, so
    the caller knows the tab left the page an open was made on."""
    if timeout_seconds is None:
        timeout_seconds = APPROVAL_WAIT_SECONDS
    seen = {} if seen is None else seen
    deadline = time.monotonic() + timeout_seconds
    pressed_on = set()
    while not page.is_closed() and time.monotonic() < deadline:
        path = _bank_path(page)
        if not path:
            return False
        try:
            if not POSTBOX_PATH.fullmatch(path):
                seen["left"] = True
            if looks_signed_out(page):
                pass
            elif POSTBOX_PATH.fullmatch(path):
                if (not postbox_approval_pending(page)
                        and not detect_security_challenge(page)
                        and page.get_by_role("tablist").first.is_visible()):
                    return True
            elif path not in pressed_on:
                shown, pressed = _reach(page)
                if pressed:
                    # Only a press spends this page's one try, by its path,
                    # so a query or fragment that changes on each visit
                    # earns no other. A code page, or a start page whose
                    # links are not drawn yet, is tried again on the next
                    # look.
                    pressed_on.add(path)
                if shown:
                    continue
            page.wait_for_timeout(500)
        except pressing.Stop:
            raise
        except Exception:
            # A page in the middle of loading answers nothing for a moment.
            # The wait goes on, bound by its time, and presses nothing.
            try:
                page.wait_for_timeout(500)
            except Exception:
                return False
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
        if POSTBOX_PATH.fullmatch(_bank_path(page)) and page.locator(ROW + ":visible").count():
            # On a Postbox that shows its rows, the page's text is message
            # titles, so only its dialogs are read.
            body = "\n".join(_dialog_texts(page)).lower()
        else:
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
    """Hanseatic Bank's sign-in form, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


SUBTITLE = '[data-test-id="list-entry-subtitle"]'
ROW = "a:has(%s)" % SUBTITLE
MORE = re.compile(r"^(?:Mehr anzeigen|Mehr laden|Weitere Nachrichten anzeigen)$", re.I)
ROW_DATE = re.compile(r"(?<!\d)\d{2}\.\d{2}\.\d{4}(?!\d)")
# A period the row shows, two dates joined by a dash or "bis".
ROW_PERIOD = re.compile(r"(?<!\d)(\d{2}\.\d{2}\.\d{4})\s*(?:-|\u2013|\u2014|bis)\s*"
                        r"(\d{2}\.\d{2}\.\d{4})(?!\d)", re.I)
# A month a title names, as in a statement's "10/2026" or "2026/10".
TITLE_MONTH = re.compile(r"(?<![\d/.])(?:(0?[1-9]|1[0-2])/(\d{4})|(\d{4})/(0?[1-9]|1[0-2]))"
                         r"(?![\d/])")
EMPTY = re.compile(r"^(?:Keine Nachrichten(?: vorhanden)?|Ihr Postfach ist leer)\.?$", re.I)


def _require_postbox(page, reach: bool = True):
    """Stops unless the tab is the signed-in Postbox. A signed-in page of
    the bank is first taken to the Postbox (reach_postbox), except where
    `reach` is False, for Diagnose, which presses nothing."""
    path = _bank_path(page)
    if not path or looks_signed_out(page):
        raise SessionExpired("Sign in to Hanseatic Bank in the browser.")
    if not POSTBOX_PATH.fullmatch(path) and not (reach and reach_postbox(page)):
        raise ListStopped("Open the Postbox in the Hanseatic Bank browser and run again.", code=NOT_OPEN)


# The Postbox itself, the address its own link names, never a message's.
POSTBOX_HOME = re.compile(r"/de/postbox/?")
POSTBOX_SHOWN = "Opening the Postbox."


def _postbox_links(page) -> list:
    """The page's own links to the Postbox itself. Each is a link on the
    bank's host whose address is the Postbox and nothing more, no message
    under it and no query, that is no Postbox row, sits in no form, and
    whose label the guard passes."""
    found = []
    for link in page.locator('a[href*="postbox" i]:visible').all():
        try:
            href = link.get_attribute("href", timeout=3000) or ""
            address = urlsplit(urls.join(page.url, href))
            if (address.scheme != "https" or address.netloc != "meine.hanseaticbank.de"
                    or not POSTBOX_HOME.fullmatch(address.path) or address.query):
                continue
            if link.locator(SUBTITLE).count() or link.evaluate(
                    "(a) => Boolean(a.closest('form'))"):
                continue
            label = " ".join((link.inner_text(timeout=3000) or "").split()) or (
                link.get_attribute("aria-label", timeout=3000) or "").strip()
            if is_safe_control(label):
                found.append(link)
        except Exception:
            continue
    return found


def _postbox_shows(page) -> bool:
    try:
        return bool(POSTBOX_PATH.fullmatch(_bank_path(page)) and (
            page.locator(ROW + ":visible").count()
            or page.get_by_text(EMPTY).count()
            or page.get_by_role("tablist").first.is_visible()))
    except Exception:
        return False


def reach_postbox(page) -> bool:
    """Open the Postbox from a signed-in page of the bank that is not the
    Postbox, the bank's start page after a sign-in or after its second
    confirmation (#277). Only the page's own link to the Postbox itself is
    pressed (_postbox_links), through the app's guard, never on a sign-in
    page, a page with the bank's prompt up, a security check or another
    site, and never by its address. True once the Postbox shows. A page
    whose menu is not drawn yet is given LINK_WAIT_SECONDS for it."""
    return _reach(page, LINK_WAIT_SECONDS)[0]


# How long a page of the bank is given to draw its Postbox link.
LINK_WAIT_SECONDS = 3


def _reach(page, wait: float = 0):
    """reach_postbox, as (the Postbox shows, the link was pressed). `wait`,
    how long to look again for a link not drawn yet."""
    path = _bank_path(page)
    if not path or looks_signed_out(page):
        return False, False
    if POSTBOX_PATH.fullmatch(path):
        return True, False
    if postbox_approval_pending(page) or detect_security_challenge(page):
        return False, False
    links = _postbox_links(page)
    until = time.monotonic() + wait
    while not links and time.monotonic() < until and not page.is_closed():
        page.wait_for_timeout(250)
        if (_bank_path(page) != path or looks_signed_out(page)
                or postbox_approval_pending(page) or detect_security_challenge(page)):
            return False, False
        links = _postbox_links(page)
    if not links:
        return False, False
    print(POSTBOX_SHOWN, flush=True)
    # A turned off Postbox link stops the run, as any press that is no
    # document's own control does, since every document is behind it.
    pressing.click(page, links[0], css="a[href]", what="Open the Postbox",
                   words=words_for("Hanseatic Bank"), step="open the postbox")
    deadline = time.monotonic() + DELIVERY_WINDOW_SECONDS
    while time.monotonic() < deadline and not page.is_closed():
        if _postbox_shows(page):
            return True, True
        try:
            page.wait_for_timeout(250)
        except Exception:
            return False, True
    return False, True


def await_approval(page, seen: Optional[dict] = None, away: bool = False) -> None:
    """Wait while the bank's verification prompt is up on the Postbox, for
    the person to approve it, or with `away`, while an open has taken the
    tab to a sign-in or code page or another page of the bank. Raises
    SessionExpired, saying to press Resume, when it is not approved in time
    or the Postbox does not come back. `seen` as wait_for_postbox_approval
    fills it."""
    if not away and not postbox_approval_pending(page):
        return
    print(APPROVAL_ASKED, flush=True)
    if not wait_for_postbox_approval(page, seen=seen):
        raise SessionExpired(APPROVAL_TIMED_OUT)
    print(APPROVAL_BACK, flush=True)


def _on_the_postbox(page) -> bool:
    """The signed-in Postbox, by its address alone."""
    path = _bank_path(page)
    return bool(path and POSTBOX_PATH.fullmatch(path) and not looks_signed_out(page))


# A row the Postbox marks unread, by a selector inside the row, once a
# recording shows what Hanseatic draws for it. None means not known, and
# then every row is read alike. A row marked unread is told by _unread().
UNREAD_MARK = None


def _unread(row) -> Optional[bool]:
    """True or False when UNREAD_MARK says, None while it is not known."""
    if UNREAD_MARK is None:
        return None
    try:
        return row.locator(UNREAD_MARK).count() > 0
    except Exception:
        return None


def _link_of(page, row):
    """The row's own Postbox address, or ListStopped. A row is a document
    link when it is an https link on the bank's host inside the Postbox and
    its address names no action, which is what is checked instead of its
    title, since a document's title is no control's label (#277)."""
    href = row.get_attribute("href", timeout=3000) or ""
    address = urlsplit(urls.join(page.url, href))
    if (address.scheme != "https" or address.netloc != "meine.hanseaticbank.de"
            or not POSTBOX_PATH.fullmatch(address.path)):
        raise ListStopped(code="A Postbox link points outside the known document area.")
    words = re.sub(r"[/_.~-]+", " ", address.path)
    if (FORBIDDEN_CONTROL_RE.search(words) or SETTINGS_CONTROL_RE.search(words)
            or row.evaluate("(a) => Boolean(a.closest('form'))")):
        raise LinkRefused("names an action rather than a document")
    return address


def _entry(page, row):
    """One row as (record, identity text). The identity is the link's path,
    the row's date and the text of its subtitle, never the whole row, whose
    text can carry a mark such as Neu that goes once it is opened."""
    text = " ".join(row.inner_text(timeout=3000).split())
    dates = list(ROW_DATE.finditer(text))
    if not dates:
        raise ListStopped(code="A Postbox entry has no recognizable date.")
    date_match = dates[-1]
    try:
        row_dates = [_iso(m.group()) for m in dates]
    except ValueError:
        raise ListStopped(code="A Postbox entry has an invalid date.") from None
    # The identity keeps the last date, the day the row was posted.
    date = row_dates[-1]
    # A row that shows a period before that day is dated by the period's
    # end, the day the statement closes, and the period is kept.
    filed, period = date, ""
    for span in ROW_PERIOD.finditer(text[:date_match.start()]):
        start, end = _iso(span.group(1)), _iso(span.group(2))
        if start <= end <= date:
            filed, period = end, f"{start} to {end}"
    title = (text[:date_match.start()] + " " + text[date_match.end():]).strip()
    subtitle = " ".join(row.locator(SUBTITLE).first.inner_text(timeout=3000).split())
    if not title or not subtitle:
        raise ListStopped(code="A Postbox entry has no recognizable title.")
    refused = False
    try:
        address = _link_of(page, row)
    except LinkRefused:
        # This one row is left, with a note, and the list goes on.
        refused = True
        address = urlsplit(urls.join(page.url, row.get_attribute("href", timeout=3000) or ""))
    identity = hashlib.sha256(f"{address.path}\n{date}\n{subtitle}".encode()).hexdigest()
    return {"title": title, "date": filed, "period": period, "row_dates": row_dates,
            "document_id": identity, "unread": _unread(row), "refused": refused}


def _iso(day: str) -> str:
    """dd.mm.yyyy as an ISO date, or ValueError."""
    return datetime.strptime(day, "%d.%m.%Y").date().isoformat()


GERMAN_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
                 "August", "September", "Oktober", "November", "Dezember")


def german_date_variants(iso: str) -> list:
    """The ways a German document prints one day, day first. Never the
    American orders, where 03.11.2026 would be the 11th of March."""
    try:
        day = datetime.strptime(iso, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return []
    d, m, y = day.day, day.month, day.year
    name = GERMAN_MONTHS[m - 1]
    return list(dict.fromkeys([
        "%02d.%02d.%04d" % (d, m, y), "%d.%d.%04d" % (d, m, y),
        "%02d.%02d.%02d" % (d, m, y % 100),
        "%d. %s %04d" % (d, name, y), "%02d. %s %04d" % (d, name, y),
        "%04d-%02d-%02d" % (y, m, d)]))


def german_month_variants(month: int, year: int) -> list:
    name = GERMAN_MONTHS[month - 1]
    return list(dict.fromkeys(["%02d/%04d" % (month, year), "%d/%04d" % (month, year),
                               "%02d.%04d" % (month, year), "%04d/%02d" % (year, month),
                               "%s %04d" % (name, year)]))


# What a document's own PDF must print for its row, read from its text. A
# PDF with less text than this is a scan, and nothing is concluded.
DATE_CHECKED, DATE_REFUSED, DATE_UNREADABLE = "checked", "refused", "unreadable"


def dates_in_pdf(path, row_dates, title="", pages: int = 5) -> str:
    """Whether the saved PDF prints a date its row shows, or the month its
    title names (#277). DATE_REFUSED when its text is readable and prints
    none of them, DATE_UNREADABLE when it holds too little text to say.
    Never raises."""
    from paperpull_core import identity, pdf_reader
    try:
        text = "\n".join(pdf_reader.page_texts(path, pages))
    except Exception:
        text = ""
    if len(text) < identity.MIN_TEXT:
        return DATE_UNREADABLE
    for iso in row_dates or ():
        if identity.contains(text, german_date_variants(iso), fact="date"):
            return DATE_CHECKED
    for found in TITLE_MONTH.finditer(title or ""):
        month = int(found.group(1) or found.group(4))
        year = int(found.group(2) or found.group(3))
        if identity.contains(text, german_month_variants(month, year), fact="period"):
            return DATE_CHECKED
    return DATE_REFUSED


class Rows(dict):
    """The rows on the page by identity, each (record, position). `alike`
    holds the identities two or more rows share, with how many, rows that
    nothing tells apart and so are taken by none (#277)."""

    def __init__(self):
        super().__init__()
        self.alike = {}
        self.refused = {}
        self.shown = 0

    def every(self) -> set:
        return set(self) | set(self.alike) | set(self.refused)


def _read_rows(page) -> Rows:
    found = Rows()
    seen = {}
    rows = page.locator(ROW + ":visible").all()
    found.shown = len(rows)
    for index, row in enumerate(rows):
        record = _entry(page, row)
        key = record["document_id"]
        if record.pop("refused"):
            # {identity: [record, rows]}, every row of a refused identity.
            found.refused.setdefault(key, [record, 0])[1] += 1
            continue
        seen.setdefault(key, []).append((record, index))
    for key, entries in seen.items():
        if key in found.refused:
            # One of its rows links to an action, so none of them is taken,
            # and each is counted once, as refused.
            found.refused[key][1] += len(entries)
            continue
        if len(entries) == 1:
            found[key] = entries[0]
        else:
            found.alike[key] = (entries[0][0], len(entries))
    return found


class Listed(list):
    """The listed records, `alike`, {date: count} of the rows in scope that
    nothing tells apart and that no run takes, and `refused`, {date: count}
    of the rows whose link names an action, which no run opens."""

    def __init__(self, records, alike, refused=None):
        super().__init__(records)
        self.alike = alike
        self.refused = refused or {}


def collect_documents(page, keep=None, config=None, *, expand=True):
    """Read the visible Postbox and expand its history when requested.
    Without `expand`, as Diagnose reads it, nothing is pressed, the Postbox
    link included."""
    _require_postbox(page, reach=expand)
    if expand:
        await_approval(page)
    elif postbox_approval_pending(page):
        raise SessionExpired("Complete the Postbox verification in the browser.")
    words = words_for("Hanseatic Bank")
    previous = None
    for _ in range(100):
        _require_postbox(page, reach=expand)
        rows = _read_rows(page)
        if not rows.shown and not page.get_by_text(EMPTY).count():
            raise ListStopped(code="The Postbox document list is absent or unfamiliar.")
        if previous is not None and not (
                rows.shown > previous.shown
                and previous.every() <= rows.every()):
            raise ListStopped(code="The Postbox did not append older documents as expected.")
        more = page.get_by_role("button", name=MORE)
        if not expand or not more.count() or (more.count() == 1 and not more.is_visible()):
            wanted = (lambda r: keep is None or keep(r["date"]))
            alike = {}
            for record, n in rows.alike.values():
                if wanted(record):
                    alike[record["date"]] = alike.get(record["date"], 0) + n
            refused = {}
            for record, n in rows.refused.values():
                if wanted(record):
                    refused[record["date"]] = refused.get(record["date"], 0) + n
            return Listed([record for record, _ in rows.values() if wanted(record)],
                          alike, refused)
        if more.count() != 1:
            raise ListStopped(code="The Postbox history control is ambiguous.")
        history_label = more.inner_text(timeout=3000)
        if not is_safe_control(history_label) or more.evaluate("(button) => Boolean(button.form)"):
            raise ListStopped(code="The Postbox history control could not be verified.")
        previous = rows
        try:
            pressing.click(page, more, css="button", what="Show older Postbox documents",
                           words=words, step="show more documents")
        except pressing.Stop as stop:
            stop.list_unread = True
            raise
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            _require_postbox(page)
            if postbox_approval_pending(page):
                await_approval(page)
                deadline = time.monotonic() + 15
            if page.locator(ROW + ":visible").count() > previous.shown:
                break
            page.wait_for_timeout(250)
        else:
            raise ListStopped(code="The Postbox did not append older documents.")
    raise ListStopped(code="The Postbox history did not finish loading.")


def _press_document(page, row):
    try:
        pressing.click(page, row, css=ROW, what="Open the Postbox document",
                       words=words_for("Hanseatic Bank"))
    except pressing.TurnedOff:
        return False
    return True


def _row_now(page, document_id):
    """The one row on the page with this identity, read again just before it
    is pressed, or None. Resume can start on a fresh Postbox, before its
    history is expanded, so a row not shown is looked for once more after
    the history is. A row that now has a twin, or whose link now names an
    action, is left with a note (LeftForYou), never taken for missing."""
    rows = _read_rows(page)
    if document_id not in rows.every():
        collect_documents(page)
        rows = _read_rows(page)
    if document_id in rows.alike:
        raise LookAlike("now has an entry beside it that looks the same")
    if document_id in rows.refused:
        raise LinkRefused("names an action rather than a document")
    match = rows.get(document_id)
    if match is None:
        return None
    _record, index = match
    row = page.locator(ROW + ":visible").nth(index)
    # The row at that place must still be the one identified.
    if _entry(page, row)["document_id"] != document_id:
        raise ListStopped(code="The Postbox document changed before it could be opened.")
    return row


# How long an open is given to deliver its PDF, and, after the person
# approves the bank's prompt, how long the open the prompt held is given to
# finish before the row is opened once more. A run also listens this long
# before its first open and after its last, so a download still on its way
# from before is heard and never taken for a document of this run.
DELIVERY_WINDOW_SECONDS = 15

# How long a download that came is held before it is saved, so a second
# one for the same open is heard and neither is saved.
SETTLE_SECONDS = 3

STRAY = ("A download arrived from the Postbox that no open was waiting for, so the "
         "run stopped rather than save it under the wrong name. Everything saved is "
         "kept, apart from any file set aside in Manual Review.")
TWO = ("The Postbox sent two downloads for one open, and no open was waiting for the "
       "second, so neither is saved and the run stopped.")
HELD = ("Hanseatic Bank may still send the document it held for the confirmation, "
        "so the run stopped before opening another, to keep it from being saved "
        "under the wrong name. Everything saved is kept.")


class Catcher:
    """Every download the work page starts, for the whole run.

    Nothing a download carries names the document it is for (a blob address
    and a file name of the browser's), so it is bound to an open by time
    alone, and every rule here fails closed (#277).

    - A download is taken only while one open waits and none has come for
      it. Any other is a stray, never saved.
    - A download taken is held SETTLE_SECONDS before it is saved. A second
      one in that time means neither is saved and the run stops.
    - A stray heard after a save means the file saved last may hold another
      document, and the app sets it aside in Manual Review (strays counts
      them, the app compares).
    - The next row is never opened while an open is unanswered (HELD), and
      a run listens for one delivery window before its first open and after
      its last (listen).
    - A row opened again after an approval owes two downloads of the one
      document. The second of them is that document's other copy (spare),
      never saved, and no stray only when its bytes are the file saved for
      the row (check_copies). A copy that differs, and a third download,
      are strays.
    - A stray heard while an open settles belongs to that open (TWO), which
      saves nothing, so it is excused and never sets aside the file saved
      before it (loose).
    - The tab loading a new page (loads) ends every open of the page before
      it, so an open the bank held for its confirmation owes nothing once
      the bank has left that page, for its start page or a sign-in (#277).
      A route inside the page ends nothing, so such an open still owes its
      download, and the next row waits one whole delivery window after the
      save for it (routed_at). One that comes is a stray."""

    def __init__(self, page):
        self.page = page
        self.waiting = False
        self.taken = []
        self.unanswered = 0
        self.strays = 0
        self.spare = 0
        # Copies heard for a row opened again, not yet compared with the
        # file saved for it, and that file's sha256 once it is saved.
        self.copies = []
        self.copy_of = ""
        self.excused = 0
        # How many pages the tab has loaded, counted for its main frame only.
        self.loads = 0
        # When the last row whose held open was left only by a route inside
        # the page was saved, while that open may still deliver.
        self.routed_at = None
        page.on("download", self._heard)
        page.on("domcontentloaded", self._loaded)

    def _loaded(self, _page=None):
        self.loads += 1

    def _heard(self, download):
        owed = self.unanswered
        self.unanswered = max(0, owed - 1)
        if self.waiting and not self.taken:
            self.waiting = False
            intake.follow(download)
            self.taken.append(download)
            return
        if self.spare and owed:
            # The other open of a row opened again after an approval. Never
            # saved, and compared with the row's file before anything else
            # is opened or the run ends (check_copies).
            self.spare -= 1
            intake.follow(download)
            self.copies.append(download)
            return
        # Never saved. It is not cancelled either, since another listener
        # on the same tab may be the one waiting for it.
        self.strays += 1

    def check_copies(self) -> None:
        """Compare each copy heard with the file saved for its row. One whose
        bytes differ, or that cannot be read, counts as a stray, as any
        download no open was waiting for does. Never raises."""
        if not self.copies:
            return
        copies, self.copies = self.copies, []
        for download in copies:
            same = False
            try:
                with tempfile.TemporaryDirectory() as folder:
                    copy = Path(folder) / "copy.pdf"
                    intake.save_download_as(download, copy)
                    same = bool(self.copy_of) and intake.sha256_of(copy) == self.copy_of
            except Exception as e:
                log.info("could not compare a copy: %s", type(e).__name__)
            if not same:
                self.strays += 1

    @property
    def loose(self) -> int:
        """The strays no open accounts for, the ones that can mean the file
        saved last holds another document."""
        return self.strays - self.excused

    def ready(self):
        self.check_copies()
        if self.strays:
            raise ListStopped(STRAY, code=STRAY_CODE)
        if self.unanswered and self.routed_at is not None:
            # A held open whose page was left only by a route inside it may
            # still deliver. The next row is opened only once a whole
            # delivery window after the last save has passed with nothing
            # heard. A download in it is a stray, and the file saved last
            # is set aside for it.
            self.listen(max(0.0, self.routed_at + DELIVERY_WINDOW_SECONDS - time.monotonic()),
                        until=lambda: self.strays > 0)
            self.routed_at = None
            if self.strays:
                raise ListStopped(STRAY, code=STRAY_CODE)
            self.unanswered = 0
        if self.unanswered:
            raise ListStopped(HELD, code="a held document may still be sent")

    def expect(self):
        self.taken = []
        self.waiting = True

    def pressed(self):
        self.unanswered += 1

    def listen(self, seconds: float, until=None):
        """Wait with nothing open, so a download still on its way is heard.
        `until` ends the wait early once it holds."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.page.is_closed():
            if until is not None and until():
                return
            self.page.wait_for_timeout(250)


def download_document(page, document_id, path, catcher=None):
    """Open the currently matched document and accept its bank-origin blob.

    Hanseatic asks the person to confirm again after the first document.
    Once the person approves in time, the open the prompt held is given the
    whole delivery window to finish. Only when it has not is the row opened
    once more, once only. Both opens are then this document's, so the run
    waits one more window for the second copy before saving, and a copy
    that comes is never saved and stops nothing. When it does not come, the
    run stops before the next document, since the held open may still
    deliver (Catcher)."""
    catcher = catcher or Catcher(page)
    _require_postbox(page)
    catcher.ready()
    await_approval(page)
    row = _row_now(page, document_id)
    if row is None:
        raise ListStopped(code="The previously listed document is missing from the Postbox.")
    catcher.expect()
    try:
        # Counted before the press, since its download can arrive while the
        # press is still returning.
        catcher.pressed()
        if not _press_document(page, row):
            catcher.unanswered -= 1
            return False
        # opened_again, the row was opened once more after an approval.
        # pressed_again, that left two opens of it owed.
        approved = opened_again = pressed_again = routed = False
        loads = catcher.loads
        seen = {}
        deadline = time.monotonic() + DELIVERY_WINDOW_SECONDS
        while not catcher.taken:
            if not _bank_path(page):
                _require_postbox(page)
            if not _on_the_postbox(page):
                # The open took the tab to the bank's sign-in, a code page or
                # another of its pages, with no prompt on the Postbox first.
                # The person is waited for the same way, and nothing is
                # pressed or typed until the Postbox is reached again.
                seen["left"] = True
                await_approval(page, seen=seen, away=True)
                approved = True
                deadline = time.monotonic() + DELIVERY_WINDOW_SECONDS
            elif postbox_approval_pending(page):
                await_approval(page, seen=seen)
                approved = True
                deadline = time.monotonic() + DELIVERY_WINDOW_SECONDS
            elif time.monotonic() >= deadline:
                if not approved or opened_again:
                    break
                opened_again = True
                row = _row_now(page, document_id)
                if row is None:
                    raise ListStopped(
                        code="The previously listed document is missing from the Postbox.")
                if catcher.loads != loads:
                    # A page loaded since the held open was made, so its
                    # page is gone and it owes nothing, and this open alone
                    # is owed.
                    catcher.unanswered = 0
                elif seen.get("left"):
                    # The tab left the Postbox by a route inside the page,
                    # which ends no request the held open started. Its debt
                    # stays, and no download of it is taken for a copy. The
                    # next row waits a whole delivery window after this
                    # one's save (Catcher.ready).
                    routed = True
                else:
                    # Two opens of this one document are now owed, the held
                    # one and this, and whichever comes second is its other
                    # copy.
                    pressed_again = True
                    catcher.spare = 1
                    catcher.copy_of = ""
                catcher.pressed()
                if not _press_document(page, row):
                    catcher.unanswered -= 1
                    return False
                deadline = time.monotonic() + DELIVERY_WINDOW_SECONDS
                continue
            page.wait_for_timeout(250)
    finally:
        catcher.waiting = False
    if (len(catcher.taken) != 1
            or not catcher.taken[0].url.startswith("blob:https://meine.hanseaticbank.de/")):
        raise ListStopped(code="The Postbox did not deliver a single bank PDF.")
    strays = catcher.strays
    catcher.listen(SETTLE_SECONDS)
    if pressed_again and catcher.strays == strays:
        # The other open's copy, waited for here, so it never comes while
        # the next document's open waits.
        catcher.listen(DELIVERY_WINDOW_SECONDS, until=lambda: not catcher.unanswered)
    if catcher.strays != strays:
        # This open's own, and nothing of it is saved, so the file saved
        # before it is not suspected for them. A copy heard for it is
        # this row's too, and nothing is left to compare it with.
        catcher.excused += catcher.strays - strays
        catcher.copies = []
        raise ListStopped(TWO, code="two downloads came for one open")
    intake.save_download_as(catcher.taken[0], path)
    if routed and catcher.unanswered:
        catcher.routed_at = time.monotonic()
    if pressed_again:
        # The copy is this row's other copy only when it is this file byte
        # for byte. Otherwise it is a stray, and nothing of this row is kept.
        catcher.copy_of = intake.sha256_of(path)
        catcher.check_copies()
        if catcher.strays != strays:
            catcher.excused += catcher.strays - strays
            raise ListStopped(TWO, code="two downloads came for one open")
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
                      else "(not on hanseaticbank.de)")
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
        out["password_fields"] = page.locator(recorder.PASSWORD_FIELD).count()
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
