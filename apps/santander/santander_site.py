"""Read and download existing PDFs from the Santander Openbank Postbox."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from typing import List, Optional
from urllib.parse import urlsplit

from paperpull_core import pressing, receipt_pdf
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE, escape_for_locator
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.words import words_for
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("santander_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("meine.openbank.de",)

BASE = "https://meine.openbank.de"
LOGIN_URL_MARKERS = ["/olb/"]
URLS = {
    "home": BASE + "/olb/",
    "postbox": BASE + "/olb/#/communications/postbox",
    # login.bat opens this, the sign-in address the request names (#177).
    "login": BASE + "/olb/",
}


class ListStopped(RuntimeError):
    """The complete Postbox list could not be read safely."""


class SessionExpired(ListStopped):
    """The portal shows its sign-in page."""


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
    r"abrechnung|depotauszug|finanzreport|steuer|\btax\b|ertr(ae|ä)gnis|"
    r"verlustbescheinigung|kosteninformation|mitteilung|statement|"
    r"\bconfirmations?\b|\barchiv\b|mehr\s+(anzeigen|laden)|show\s+more|load\s+more)", re.I)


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

# The portal entry path may also host the signed-in application.
# The shared password selector identifies the sign-in form.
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
    if not is_safe_url(url):
        return True
    address = urlsplit(url)
    if address.path == LOGIN_URL_MARKERS[0] and not address.fragment:
        return True
    try:
        if page.locator(PASSWORD_FIELD).count() > 0:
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
    """Santander 1Plus Visa Card's sign-in form, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception:
        log.info("Could not load the sign-in page")
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


POSTBOX = 'main div[class*="MainPage__postboxMainWrapper___"]'
NAVIGATION = 'ul[class*="postboxNavigation__wrapper___"]'
ACTIVE = 'li[class*="postboxNavigation__isActive___"]'
GROUP = 'div[class*="postboxDateWrapper__group___"]'
DATE = 'p[class*="postboxDateWrapper__date___"]'
ROW = 'li[class*="postboxItem__wrapper___"]'
TITLE = 'p[class*="postboxItem__title___"]'
PRODUCT = 'div[class*="postboxItem__alephPostboxProductName___"]'
ACCOUNT = 'div[class*="postboxItem__alephPostboxIBAN___"]'
DOWNLOAD = 'div[class*="postboxItem__downloadIcon___"] > button'
ALL_DOCUMENTS = "Alle Dokumente"
# A control that would show more rows or a further page. This app presses
# none of them, so a Postbox that shows one is not read whole and the list
# stops, as ING's does. "Mehr", "Weitere Dokumente", "Ältere Dokumente",
# "Alle anzeigen", "Nächste Seite", and any of them with a count after it,
# as in "Mehr anzeigen (12)". After mehr, weitere or ältere only a word for
# documents may follow, so "Mehr erfahren", "Weitere Informationen" or
# "Mehr Optionen" on a banner or a menu is not one, and "Weiter" alone is
# not either. "Alle Dokumente", the Postbox's own tab, is not one.
MORE_WORDS = (r"(?:dokumente|nachrichten|eintr(?:ä|ae)ge|seiten|mitteilungen|"
              r"documents|messages|entries|items)")
MORE_LABEL = re.compile(
    r"^\s*(?:(?:mehr|weitere|(?:ä|ae)ltere)(?:\s+" + MORE_WORDS + r")?"
    r"(?:\s+(?:anzeigen|laden))?|"
    r"alle(?:\s+" + MORE_WORDS + r")?\s+(?:anzeigen|laden)|"
    r"(?:load|show)\s+(?:more|older|all)(?:\s+" + MORE_WORDS + r")?|"
    r"n(?:ä|ae)chste\s+seite|next\s+page)"
    r"(?:\s*\(\s*\d+\s*\))?\s*$", re.I)
PAGER = '[class*="pagination" i], nav[aria-label*="seite" i], nav[aria-label*="page" i]'
# The document row a control sits in, if it sits in one.
IN_A_ROW = 'xpath=ancestor::li[contains(@class, "postboxItem__wrapper___")]'
# Where a further page is looked for, the main area holding the Postbox, so a
# pager drawn just beside its wrapper is seen too.
POSTBOX_AREA = 'main:has(div[class*="MainPage__postboxMainWrapper___"])'
# What marks a row unread, by its class or label words only. Diagnose counts
# the rows that carry one, and no run skips on it, since the real marker has
# not been seen (#279).
UNREAD_LOOK = ('[class*="unread" i], [class*="ungelesen" i], [class*="isnew" i], '
               '[aria-label*="ungelesen" i], [aria-label*="unread" i], '
               '[title*="ungelesen" i], [title*="unread" i]')


def is_postbox(page) -> bool:
    url = urlsplit(page.url or "")
    return (url.scheme == "https" and url.netloc == "meine.openbank.de"
            and url.fragment.rstrip("/") == urlsplit(URLS["postbox"]).fragment)


SIGNED_OUT = ("Openbank shows its sign-in page. Sign in there yourself, keep the "
              "window open, and run this again.")
# How long the Postbox may take to show its dated groups once it is asked
# for, and how long its rows must then hold still before the list is read.
# The portal draws the Postbox before its documents arrive (#291).
POSTBOX_WAIT_MS = 20000
SETTLE_MS = 1000
_POLL_MS = 250


def open_postbox(page) -> None:
    """Send a signed-in Openbank tab to the Postbox by its fixed address on
    meine.openbank.de, the route a live run reached it by (#291).
    Nothing on the page is pressed, no link, menu, tab or filter. A tab already on the
    Postbox is left as it is. A signed-out tab, or one showing a code
    prompt, is left where it is and the run stops and says why."""
    if is_postbox(page):
        return
    if looks_signed_out(page):
        raise SessionExpired(SIGNED_OUT)
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Openbank prompt in the browser, then run this again.")
    address = URLS["postbox"]
    if not is_safe_url(address):
        raise ListStopped("The Postbox address is not on meine.openbank.de, so the tab "
                          "was not sent there.")
    try:
        page.goto(address, wait_until="domcontentloaded", timeout=15000)
    except Exception:
        raise ListStopped("Could not open the Openbank Postbox.") from None


def _shown(page) -> tuple:
    """How many dated groups and rows the Postbox shows now."""
    postbox = page.locator(POSTBOX + ":visible")
    return (postbox.locator(GROUP + ":visible").count(),
            postbox.locator(f"{GROUP}:visible {ROW}:visible").count())


def _wait_for_documents(page, settle: bool) -> None:
    """Wait until the Postbox shows its dated groups, and with `settle` until
    their rows have held still for SETTLE_MS, so a list still arriving is not
    read as whole. Ends on a sign-in page at once, and after POSTBOX_WAIT_MS
    with no groups, naming what is on screen in place of the list."""
    deadline = time.monotonic() + POSTBOX_WAIT_MS / 1000
    last, since = None, 0.0
    while True:
        if looks_signed_out(page):
            raise SessionExpired(SIGNED_OUT)
        if not is_postbox(page):
            raise ListStopped("Open Postbox in the signed-in Openbank window.")
        now = time.monotonic()
        shown = _shown(page)
        if shown[0]:
            if shown != last:
                if last is None:
                    # Groups first seen late still get their whole pause,
                    # so only a list that really changed is called changing.
                    deadline = max(deadline, now + (SETTLE_MS + _POLL_MS) / 1000)
                last, since = shown, now
            if not settle or now - since >= SETTLE_MS / 1000:
                return
            if now >= deadline:
                raise ListStopped("The Postbox list kept changing, so it was not read. "
                                  "Run this again once the page is still.")
        elif now >= deadline:
            break
        page.wait_for_timeout(_POLL_MS)
    # Nothing came. Say what is on screen in its place.
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Openbank prompt in the browser, then run this again.")
    postbox = page.locator(POSTBOX + ":visible")
    if not postbox.count():
        raise ListStopped("The Openbank Postbox did not load.")
    _check_all_documents(postbox)
    raise ListStopped("No dated document groups were visible. Clear any Postbox filters.")


def _check_all_documents(postbox) -> None:
    """The Postbox must read Alle Dokumente with no filter. The run does not
    press the tab or the filter, it stops and says what to choose."""
    active = postbox.locator(f"{NAVIGATION} {ACTIVE} > button")
    if active.count() != 1 or active.inner_text().strip() != ALL_DOCUMENTS:
        raise ListStopped("Select Alle Dokumente in Postbox and clear any filters, "
                          "then run this again.")
    if postbox.get_by_role("checkbox", checked=True).count():
        raise ListStopped("Clear the Postbox checkbox filter, then run this again.")


def _postbox(page, settle: bool = False):
    _wait_for_documents(page, settle)
    postbox = page.locator(POSTBOX + ":visible")
    _check_all_documents(postbox)
    area = page.locator(POSTBOX_AREA)
    # A control inside a document row belongs to that document, its own
    # menu say, and says nothing of a further page.
    more = [control for role in ("button", "link")
            for control in area.get_by_role(role, name=MORE_LABEL).all()
            if not control.locator(IN_A_ROW).count()]
    if any(control.is_visible() for control in more + area.locator(PAGER).all()):
        raise ListStopped("The Postbox shows a further page or a show-more control, "
                          "which this app does not press, so its list is not read whole.")
    return postbox


def _documents(page, settle: bool = False):
    postbox = _postbox(page, settle)
    groups = postbox.locator(GROUP + ":visible")
    identities = set()
    for group in groups.all():
        date_node = group.locator(DATE)
        if date_node.count() != 1:
            raise ListStopped("The Postbox date group changed.")
        try:
            date = datetime.strptime(date_node.inner_text().strip(), "%d.%m.%Y").date().isoformat()
        except ValueError:
            raise ListStopped("The Postbox date format changed.") from None
        for row in group.locator(ROW + ":visible").all():
            title = " ".join(row.locator(TITLE).inner_text(timeout=3000).split())
            product = " ".join(" ".join(row.locator(PRODUCT).all_text_contents()).split())
            mask = " ".join(" ".join(row.locator(ACCOUNT).all_text_contents()).split())
            account = " ".join(part for part in (product, mask) if part)
            if not title or row.locator(DOWNLOAD).count() != 1:
                raise ListStopped("A Postbox row did not have its expected PDF button.")
            identity = (date, title, account)
            if identity in identities:
                raise ListStopped("Two Postbox documents have the same date, title and product.")
            identities.add(identity)
            yield row, dict(title=title, date=date, account=account)


def unread_rows(page) -> dict:
    """How many Postbox rows there are and how many look unread, by a class
    or label word of the row or anything in it, as numbers only. No title,
    date or card is kept. For Diagnose, so the marker can be learned before
    any run treats an unread row differently."""
    rows = page.locator(POSTBOX + " " + ROW)
    marked = page.locator(f"{POSTBOX} {ROW}:is({UNREAD_LOOK}), "
                          f"{POSTBOX} {ROW}:has({UNREAD_LOOK})")
    return {"rows": rows.count(), "unread": marked.count()}


def leaves_alone(title: str) -> bool:
    """Whether a document is left for the person to download by hand, as its
    title reads like an account action, "Änderung der Bedingungen" say. The
    row's own download button is never pressed for it. Decided from the
    title before any download, the same test download_document makes with
    the Alle Dokumente tab it requires."""
    return not is_safe_control(f"{ALL_DOCUMENTS} {title}")


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    # The list is read once its rows hold still. A download reads it again
    # without the pause, and still stops when its rows no longer match.
    return [document for _, document in _documents(page, settle=True)
            if keep is None or keep(document["date"])]


def _exact(value):
    return re.compile(r"^\s*" + r"\s+".join(map(escape_for_locator, value.split())) + r"\s*$")


def download_document(page, title, date, path, *, occurrence=0, account="") -> bool:
    matches = [
        row for row, document in _documents(page)
        if (document["title"], document["date"], document["account"]) == (title, date, account)
    ]
    if occurrence >= len(matches):
        raise ListStopped("The document is no longer in the Postbox list.")
    # Keep the locator tied to the date and row text if the DOM reorders.
    match = matches[occurrence]
    date_text = datetime.fromisoformat(date).strftime("%d.%m.%Y")
    postbox = _postbox(page)
    group = postbox.locator(GROUP + ":visible").filter(
        has=page.locator(DATE).filter(has_text=_exact(date_text)))
    rows = group.locator(ROW + ":visible").filter(
        has=page.locator(TITLE).filter(has_text=_exact(title)))
    for selector in (PRODUCT, ACCOUNT):
        text = " ".join(match.locator(selector).all_text_contents()).strip()
        if text:
            rows = rows.filter(has=page.locator(selector).filter(has_text=_exact(text)))
        else:
            rows = rows.filter(has_not=page.locator(selector + ":not(:empty)"))
    if rows.count() != len(matches):
        raise ListStopped("The document's Postbox row changed.")
    row = rows.nth(occurrence)
    # The portal's download button has only an icon. Its scope is the matched
    # row and the download-specific container observed in the recording.
    active_label = postbox.locator(f"{NAVIGATION} {ACTIVE} > button").inner_text()
    if not is_safe_control(f"{active_label} {title}"):
        # The run decides this before it asks (leaves_alone), so only a
        # caller that did not reaches here, and nothing is pressed.
        raise ListStopped("The Postbox row resembles an account action.")
    button = row.locator(DOWNLOAD + ":visible")
    if button.count() != 1 or not is_postbox(page):
        raise ListStopped("The document's download button changed.")
    downloads = []
    def on_download(download):
        downloads.append(download)

    page.on("download", on_download)
    try:
        try:
            pressing.click(page, button, css="button", what="Download the Postbox PDF",
                           words=words_for("Santander 1Plus Visa Card"))
        except pressing.TurnedOff:
            return False
        deadline = time.monotonic() + 20
        while not downloads and time.monotonic() < deadline:
            if not is_postbox(page):
                raise ListStopped("Openbank left the Postbox during the download.")
            page.wait_for_timeout(200)
        if len(downloads) != 1:
            raise ListStopped("Openbank did not deliver a single Postbox PDF.")
        download = downloads[0]
        if (not download.url.startswith(f"blob:{BASE}/")
                or not download.suggested_filename.lower().endswith(".pdf")):
            raise ListStopped("Openbank did not deliver a Postbox PDF.")
        receipt_pdf.save_download(download, path)
    finally:
        page.remove_listener("download", on_download)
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
                      else "(not on meine.openbank.de)")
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
        out["password_fields"] = page.locator(PASSWORD_FIELD).count()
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
