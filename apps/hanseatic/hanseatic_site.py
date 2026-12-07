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
import time
from datetime import datetime
from typing import Optional
from urllib.parse import urlsplit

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
    """The Postbox or a document could not be read unambiguously."""


class SessionExpired(RuntimeError):
    """The bank requires the user to restore access to the Postbox."""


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
    "window yourself. PaperPull presses nothing for it and waits up to three minutes.")
APPROVAL_BACK = "The Postbox is back. Carrying on."
APPROVAL_TIMED_OUT = (
    "The confirmation was not approved within three minutes, so the run stopped here. "
    "Everything saved is kept and is not downloaded again. Approve it in the browser, "
    "then press Resume to carry on from where this stopped.")


def wait_for_postbox_approval(page, timeout_seconds: Optional[float] = None) -> bool:
    """Wait for the user's approval and the visible Postbox to return."""
    if timeout_seconds is None:
        timeout_seconds = APPROVAL_WAIT_SECONDS
    deadline = time.monotonic() + timeout_seconds
    while not page.is_closed() and time.monotonic() < deadline:
        path = _bank_path(page)
        if not path:
            return False
        if looks_signed_out(page):
            return False
        try:
            if (POSTBOX_PATH.fullmatch(path)
                    and not postbox_approval_pending(page)
                    and not detect_security_challenge(page)
                    and page.get_by_role("tablist").first.is_visible()):
                return True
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
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log.info("sign-in page failed: %s", type(e).__name__)
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


SUBTITLE = '[data-test-id="list-entry-subtitle"]'
ROW = "a:has(%s)" % SUBTITLE
MORE = re.compile(r"^(?:Mehr anzeigen|Mehr laden|Weitere Nachrichten anzeigen)$", re.I)
ROW_DATE = re.compile(r"(?<!\d)\d{2}\.\d{2}\.\d{4}(?!\d)")
EMPTY = re.compile(r"^(?:Keine Nachrichten(?: vorhanden)?|Ihr Postfach ist leer)\.?$", re.I)


def _require_postbox(page):
    path = _bank_path(page)
    if not path or looks_signed_out(page):
        raise SessionExpired("Sign in to Hanseatic Bank in the browser.")
    if not POSTBOX_PATH.fullmatch(path):
        raise ListStopped("Open the Postbox in the Hanseatic Bank browser and run again.")


def await_approval(page) -> None:
    """Wait while the bank's verification prompt is up on the Postbox, for
    the person to approve it. Raises SessionExpired, saying to press Resume,
    when it is not approved in time or the Postbox does not come back."""
    if not postbox_approval_pending(page):
        return
    print(APPROVAL_ASKED, flush=True)
    if not wait_for_postbox_approval(page):
        raise SessionExpired(APPROVAL_TIMED_OUT)
    print(APPROVAL_BACK, flush=True)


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
        raise ListStopped("A Postbox link points outside the known document area.")
    words = re.sub(r"[/_.~-]+", " ", address.path)
    if FORBIDDEN_CONTROL_RE.search(words) or SETTINGS_CONTROL_RE.search(words):
        raise ListStopped("A Postbox link names an action rather than a document.")
    if row.evaluate("(a) => Boolean(a.closest('form'))"):
        raise ListStopped("A Postbox link sits inside a form.")
    return address


def _entry(page, row):
    """One row as (record, identity text). The identity is the link's path,
    the row's date and the text of its subtitle, never the whole row, whose
    text can carry a mark such as Neu that goes once it is opened."""
    text = " ".join(row.inner_text(timeout=3000).split())
    dates = list(ROW_DATE.finditer(text))
    if not dates:
        raise ListStopped("A Postbox entry has no recognizable date.")
    date_match = dates[-1]
    try:
        date = datetime.strptime(date_match.group(), "%d.%m.%Y").date().isoformat()
    except ValueError:
        raise ListStopped("A Postbox entry has an invalid date.") from None
    title = (text[:date_match.start()] + " " + text[date_match.end():]).strip()
    subtitle = " ".join(row.locator(SUBTITLE).first.inner_text(timeout=3000).split())
    if not title or not subtitle:
        raise ListStopped("A Postbox entry has no recognizable title.")
    address = _link_of(page, row)
    identity = hashlib.sha256(f"{address.path}\n{date}\n{subtitle}".encode()).hexdigest()
    return {"title": title, "date": date, "document_id": identity,
            "unread": _unread(row)}


class Rows(dict):
    """The rows on the page by identity, each (record, position). `alike`
    holds the identities two or more rows share, with how many, rows that
    nothing tells apart and so are taken by none (#277)."""

    def __init__(self):
        super().__init__()
        self.alike = {}
        self.shown = 0


def _read_rows(page) -> Rows:
    found = Rows()
    seen = {}
    rows = page.locator(ROW + ":visible").all()
    found.shown = len(rows)
    for index, row in enumerate(rows):
        record = _entry(page, row)
        key = record["document_id"]
        seen.setdefault(key, []).append((record, index))
    for key, entries in seen.items():
        if len(entries) == 1:
            found[key] = entries[0]
        else:
            found.alike[key] = (entries[0][0], len(entries))
    return found


class Listed(list):
    """The listed records, and `alike`, {date: count} of the rows in scope
    that nothing tells apart and that no run takes."""

    def __init__(self, records, alike):
        super().__init__(records)
        self.alike = alike


def collect_documents(page, keep=None, config=None, *, expand=True):
    """Read the visible Postbox and expand its history when requested."""
    _require_postbox(page)
    if expand:
        await_approval(page)
    elif postbox_approval_pending(page):
        raise SessionExpired("Complete the Postbox verification in the browser.")
    words = words_for("Hanseatic Bank")
    previous = None
    for _ in range(100):
        _require_postbox(page)
        rows = _read_rows(page)
        if not rows.shown and not page.get_by_text(EMPTY).count():
            raise ListStopped("The Postbox document list is absent or unfamiliar.")
        if previous is not None and not (
                rows.shown > previous.shown
                and set(previous) | set(previous.alike) <= set(rows) | set(rows.alike)):
            raise ListStopped("The Postbox did not append older documents as expected.")
        more = page.get_by_role("button", name=MORE)
        if not expand or not more.count() or (more.count() == 1 and not more.is_visible()):
            wanted = (lambda r: keep is None or keep(r["date"]))
            alike = {}
            for record, n in rows.alike.values():
                if wanted(record):
                    alike[record["date"]] = alike.get(record["date"], 0) + n
            return Listed([record for record, _ in rows.values() if wanted(record)], alike)
        if more.count() != 1:
            raise ListStopped("The Postbox history control is ambiguous.")
        history_label = more.inner_text(timeout=3000)
        if not is_safe_control(history_label) or more.evaluate("(button) => Boolean(button.form)"):
            raise ListStopped("The Postbox history control could not be verified.")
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
            raise ListStopped("The Postbox did not append older documents.")
    raise ListStopped("The Postbox history did not finish loading.")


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
    the history is."""
    match = _read_rows(page).get(document_id)
    if match is None:
        collect_documents(page)
        match = _read_rows(page).get(document_id)
    if match is None:
        return None
    _record, index = match
    row = page.locator(ROW + ":visible").nth(index)
    # The row at that place must still be the one identified.
    if _entry(page, row)["document_id"] != document_id:
        raise ListStopped("The Postbox document changed before it could be opened.")
    return row


def download_document(page, document_id, path):
    """Open the currently matched document and accept its bank-origin blob.

    Hanseatic asks the person to confirm again after the first document, and
    the open that brought the prompt up delivers nothing. Once the person has
    approved it in time, the row is opened once more, and only once."""
    _require_postbox(page)
    await_approval(page)
    row = _row_now(page, document_id)
    if row is None:
        raise ListStopped("The previously listed document is missing from the Postbox.")
    downloads = []

    def on_download(download):
        intake.follow(download)
        downloads.append(download)

    page.on("download", on_download)
    try:
        if not _press_document(page, row):
            return False
        pressed_again = False
        deadline = time.monotonic() + 15
        while not downloads and time.monotonic() < deadline:
            _require_postbox(page)
            if postbox_approval_pending(page):
                await_approval(page)
                page.wait_for_timeout(500)
                if not downloads and not pressed_again:
                    pressed_again = True
                    row = _row_now(page, document_id)
                    if row is None:
                        raise ListStopped(
                            "The previously listed document is missing from the Postbox.")
                    if not _press_document(page, row):
                        return False
                deadline = time.monotonic() + 15
            page.wait_for_timeout(250)
        if (len(downloads) != 1
                or not downloads[0].url.startswith("blob:https://meine.hanseaticbank.de/")):
            raise ListStopped("The Postbox did not deliver a single bank PDF.")
        intake.save_download_as(downloads[0], path)
        return True
    finally:
        page.remove_listener("download", on_download)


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
