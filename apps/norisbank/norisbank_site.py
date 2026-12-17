"""Read and download already-read documents from norisbank Nachrichten."""
from __future__ import annotations

from collections import Counter
import logging
import re
import time
from datetime import datetime
from typing import List, Optional
from urllib.parse import urlsplit

from paperpull_core import pressing, receipt_pdf
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.words import words_for
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("norisbank_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("meine.norisbank.de",)

BASE = "https://meine.norisbank.de"
LOGIN_URL_MARKERS = ["/login", "/anmelden", "/sign-in"]
URLS = {"home": BASE + "/", "login": BASE + "/",
        "documents": BASE + "/#/messages/postbox/dashboard"}

class ListStopped(RuntimeError):
    """The complete Postbox list could not be read safely."""

    def __init__(self, message: str, *, guard: str = "guard_not_named"):
        super().__init__(message)
        # A diagnostic key supplied by the app at the point where it stops.
        self.guard = guard


class SessionExpired(ListStopped):
    """The portal shows its sign-in page."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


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
    r"^(?:Herunterladen|Download|(?:Dokument)?aktionen|Dokumentaktion\s+Men(?:ue|ü))$", re.I)
# The icon-only button of a row names itself by this aria-label and says it
# opens a menu; under this label it counts only with that attribute.
ROW_MENU_LABEL_RE = re.compile(r"^Dokumentaktion\s+Men(?:ue|ü)$", re.I)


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
    route = address.fragment or address.path
    if route in ("", "/") or any(marker in route for marker in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator(PASSWORD_FIELD).count() > 0:
            return True
    except Exception:
        return True
    return False


def detect_security_challenge(page, whole: bool = False) -> Optional[str]:
    """Names the code, CAPTCHA or throttling prompt on screen, or None.
    Visible text only, and never a reason to think a session is signed in
    when it finds nothing. The first 2000 characters of the page are read,
    or all of it with `whole`, for the decision to move a tab."""
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        body = ""
    hay = title + "\n" + (body if whole else body[:2000])
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting detected: '{m}'"
    return None


def open_sign_in(page) -> bool:
    """norisbank's sign-in form, opened in a tab this run opened itself.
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


POSTBOX = "/messages/postbox/dashboard/"
ROWS = 'cirrus-file-row db-list-row:has(.file-row__title):visible'
DOWNLOAD_LABEL = "Herunterladen"

FALLBACK = {"document rows": ROWS}

# A control that would show more rows or a further page. This app presses
# none of them, so a Postfach that shows one is not read whole and the list
# stops, as Santander's does. After mehr, weitere or ältere only a word for
# documents may follow, so "Mehr erfahren" or "Weitere Informationen" on a
# banner is not one, and "Weiter" alone is not either.
MORE_WORDS = (r"(?:dokumente|nachrichten|eintr(?:ä|ae)ge|seiten|mitteilungen|"
              r"documents|messages|entries|items)")
MORE_LABEL = re.compile(
    r"^\s*(?:(?:mehr|weitere|(?:ä|ae)ltere)(?:\s+" + MORE_WORDS + r")?"
    r"(?:\s+(?:anzeigen|laden))?|"
    r"alle(?:\s+" + MORE_WORDS + r")?\s+(?:anzeigen|laden)|"
    r"(?:load|show)\s+(?:more|older|all)(?:\s+" + MORE_WORDS + r")?|"
    r"n(?:ä|ae)chste\s+seite|next\s+page)"
    r"(?:\s*\(\s*\d+\s*\))?\s*$", re.I)
PAGER = ('db-pagination, [class*="pagination" i], nav[aria-label*="seite" i], '
         'nav[aria-label*="page" i]')

# How many listed rows the last read left aside, by why. Counts only.
_left = {"unread": 0, "alike": 0}


def left_aside() -> dict:
    return dict(_left)


def _shows_more(page) -> bool:
    """True when the page shows a pager or a control for more rows outside
    a document row. A row's own menu says nothing of a further page."""
    more = [control for role in ("button", "link")
            for control in page.get_by_role(role, name=MORE_LABEL).all()
            if not control.locator("xpath=ancestor::cirrus-file-row").count()]
    return any(control.is_visible() for control in more + page.locator(PAGER).all())


def is_postbox(page):
    if not is_safe_url(page.url):
        return False
    route = urlsplit(page.url).fragment
    # The mailbox's own address has no slash at its end, and a row's page has more after it.
    return route == POSTBOX.rstrip("/") or route.startswith(POSTBOX)


NOT_THERE = "Open Nachrichten in the signed-in norisbank window."
# How long the mailbox may take to show its rows once it is asked for, and
# how long the count must then hold still before the list is read.
POSTBOX_WAIT_MS = 20000
SETTLE_MS = 3000
_POLL_MS = 250
# What keeps a tab where it is, an open dialog or a field for a code, and a
# request for a TAN or a code however it names the kind.
DIALOG = ('[role="dialog"]:visible, [role="alertdialog"]:visible, dialog[open]:visible, '
          'input[autocomplete="one-time-code"]:visible')
ASKS_FOR_A_CODE = re.compile(
    r"\bgeben\s+sie\b[^.!?]{0,60}(tan|code)\b|\b[\w-]*(tan|code)\s+(eingeben|eintippen|best(ä|ae)tigen)\b", re.I)


def _wait_for_rows(page) -> None:
    """Wait until the mailbox shows rows and their count has held still for
    SETTLE_MS, so a list still arriving is not read as whole. Ends at once
    on a sign-in page. With no rows at POSTBOX_WAIT_MS it returns, and
    list_documents says there are none."""
    deadline = time.monotonic() + POSTBOX_WAIT_MS / 1000
    seen, last, since = False, 0, 0.0
    while True:
        if looks_signed_out(page):
            raise ListStopped(NOT_THERE, guard="postbox_not_signed_in")
        now = time.monotonic()
        shown = page.locator(ROWS).count()
        if shown:
            if shown != last:
                if not seen:
                    # Rows first seen late still get their whole pause.
                    deadline = max(deadline, now + (SETTLE_MS + _POLL_MS) / 1000)
                seen, last, since = True, shown, now
            elif now - since >= SETTLE_MS / 1000:
                return
            if now >= deadline:
                raise ListStopped("The norisbank Postfach list kept changing, so it was not read.",
                                  guard="postbox_list_still_loading")
        elif now >= deadline:
            return
        else:
            # Rows that went away while the list refreshes count as new.
            last = 0
        page.wait_for_timeout(_POLL_MS)


def open_postbox(page, settle: bool = False) -> None:
    """Send a signed-in norisbank tab that is on the site but not on the
    mailbox to Nachrichten by its address, then wait for its rows. Nothing
    on the page is pressed and no document is opened, which would mark an
    unread one read. A tab off the site, showing a sign-in page, a password
    field, a dialog, or a code prompt anywhere in its text, is never moved,
    and the run stops as it did before. A tab already on the mailbox is
    left where it is, and its rows are waited for only with `settle`."""
    if is_postbox(page):
        if settle:
            _wait_for_rows(page)
        return
    try:
        dialog = page.locator(DIALOG).count()
    except Exception:
        dialog = 1
    if (looks_signed_out(page) or dialog
            or detect_security_challenge(page, whole=True)
            or ASKS_FOR_A_CODE.search(page.locator("body").inner_text(timeout=5000))):
        raise ListStopped(NOT_THERE, guard="postbox_not_signed_in")
    try:
        page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=15000)
    except Exception:
        raise ListStopped(NOT_THERE, guard="postbox_not_signed_in") from None
    # The route is in the address fragment, so this may have changed only
    # the hash, and the rows come after the page's own request.
    _wait_for_rows(page)
    if not is_postbox(page) or detect_security_challenge(page):
        raise ListStopped(NOT_THERE, guard="postbox_not_signed_in")


# One row as the list reads it, run on the row's own element.
READ_ROW = r"""row => {
        const text = sel => row.querySelector(sel)?.textContent?.trim() || "";
        return {title: text('[data-test="name"]'), date: text('[data-test="date"]'),
                category: text('[data-test="category"]'), account: text('[data-test="account"]'),
                unread: Boolean(row.querySelector('[data-test="unreadBadge"]')) ||
                  /\bungelesen\b/i.test(row.getAttribute('aria-label') || "")};
    }"""


def list_documents(page):
    if not is_postbox(page) or page.locator(PASSWORD_FIELD).count():
        raise ListStopped(NOT_THERE, guard="postbox_not_signed_in")
    records = page.locator(ROWS).evaluate_all("rows => rows.map(" + READ_ROW + ")")
    if not records:
        raise ListStopped("No visible norisbank Postfach rows were found.",
                          guard="no_visible_rows")
    if _shows_more(page):
        raise ListStopped("The norisbank Postfach shows a further page or a show-more control, "
                          "which this app does not press, so its list is not read whole.",
                          guard="further_page_shown")
    documents = []
    for row in records:
        if not row["title"]:
            raise ListStopped("A norisbank document does not have a recognizable title.",
                              guard="unrecognized_title")
        try:
            row["date"] = datetime.strptime(row["date"], "%d.%m.%Y").date().isoformat()
        except ValueError:
            raise ListStopped("A norisbank document does not have a recognizable date.",
                              guard="unrecognized_date") from None
        documents.append(row)
    return documents


def collect_documents(page, keep=None, config=None):
    rows = list_documents(page)
    counts = Counter((row["title"], row["date"], row["account"]) for row in rows)
    # A row without an unambiguous identity should never be opened.
    alike = [row for row in rows if counts[row["title"], row["date"], row["account"]] > 1]
    _left.update(unread=sum(1 for row in rows if row["unread"] and row not in alike),
                 alike=len(alike))
    return [row for row in rows if not row["unread"]
            and counts[row["title"], row["date"], row["account"]] == 1
            and (keep is None or keep(row["date"]))]


def unread_rows(page):
    rows = list_documents(page)
    return {"rows": len(rows), "unread": sum(row["unread"] for row in rows)}


def leaves_alone(title):
    # The allowlist applies to the actual menu item, not the document title.
    return False


def _is_still(row, pinned, identity, guard, *inside):
    """Stop unless `pinned`, the row element chosen, still reads as the same
    already-read document, `row` still points at it, and each locator in
    `inside` points inside it. Nothing about the place in the list is
    trusted, and nothing is pressed after a stop."""
    try:
        if not (pinned.evaluate("el => el.isConnected")
                and row.evaluate("(el, pinned) => el === pinned", pinned)
                and all(part.evaluate("(el, pinned) => pinned.contains(el)", pinned)
                        for part in inside)):
            raise ValueError
        now = pinned.evaluate(READ_ROW)
        date = datetime.strptime(now["date"], "%d.%m.%Y").date().isoformat()
        same = (now["title"], date, now["account"]) == identity and not now["unread"]
    except Exception:
        same = False
    if not same:
        raise ListStopped("The norisbank row changed, so nothing was pressed.", guard=guard)


def download_document(page, title, date, path, *, occurrence=0, account=""):
    identity = (title, date, account)
    if occurrence:
        raise ListStopped("The document is not uniquely identified.",
                          guard="second_occurrence_refused")
    records = list_documents(page)
    matches = [index for index, row in enumerate(records)
               if (row["title"], row["date"], row["account"]) == identity and not row["unread"]]
    if len(matches) != 1 or sum((row["title"], row["date"], row["account"]) == identity for row in records) != 1:
        raise ListStopped("The already-read norisbank row is missing or ambiguous.",
                          guard="read_row_missing_or_ambiguous")
    row = page.locator(ROWS).nth(matches[0])
    # The one row element, held from here on. Its place in the list can change
    # as the list refreshes, so before each press the same element is read
    # again and the locator is shown to still point inside it.
    try:
        pinned = row.element_handle()
    except Exception:
        raise ListStopped("The already-read norisbank row went away.",
                          guard="row_changed_after_listing") from None
    _is_still(row, pinned, identity, "row_changed_after_listing")
    menu = row.locator('[data-test="menu"] button')
    if menu.count() != 1 or not menu.is_visible() or not menu.is_enabled():
        raise ListStopped("The document's own norisbank menu is missing or unavailable.",
                          guard="row_menu_unavailable")
    # The menu button is pressed only under a label the guard takes.
    label = (menu.get_attribute("aria-label") or menu.inner_text() or "").strip()
    if not is_safe_control(label):
        raise ListStopped("The document's own norisbank menu has a label this app does not press.",
                          guard="row_menu_label_refused")
    if ROW_MENU_LABEL_RE.search(label) and menu.get_attribute("aria-haspopup") != "menu":
        raise ListStopped("The document's own norisbank menu has a label this app does not press.",
                          guard="row_menu_label_refused")
    words = words_for("norisbank")
    if menu.get_attribute("aria-expanded") != "true":
        _is_still(row, pinned, identity, "row_changed_before_menu", menu)
        try:
            pressing.click(page, menu, css="button", what="Open the document actions", words=words)
        except pressing.TurnedOff:
            return False
    if not is_postbox(page):
        raise ListStopped("The norisbank Postfach changed while opening the document menu.",
                          guard="postbox_changed_opening_menu")
    _is_still(row, pinned, identity, "row_changed_before_download", menu)
    menu_id = menu.get_attribute("aria-controls") or ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", menu_id):
        raise ListStopped("The selected document is not linked to its actions menu.",
                          guard="row_menu_link_invalid")
    actions = page.locator(f'[role="menu"][id="{menu_id}"]:visible')
    try:
        actions.wait_for(timeout=5000)
    except Exception:
        raise ListStopped("The document's own norisbank menu did not open.",
                          guard="row_menu_did_not_open") from None
    item = actions.get_by_role("menuitem", name=DOWNLOAD_LABEL, exact=True)
    if item.count() != 1 or not is_safe_control(DOWNLOAD_LABEL):
        raise ListStopped("The row's Herunterladen menu entry is missing or ambiguous.",
                          guard="download_entry_refused")

    # The menu has to be shown to be this row's, as the list may have moved.
    if (menu.get_attribute("aria-expanded") != "true"
            or menu.get_attribute("aria-controls") != menu_id):
        raise ListStopped("The open norisbank menu is not shown to be the selected row's.",
                          guard="row_menu_not_that_rows")
    _is_still(row, pinned, identity, "row_changed_before_download", menu)

    downloads = []
    def on_download(download):
        downloads.append(download)

    page.on("download", on_download)
    try:
        try:
            pressing.click(page, item, css='[role="menuitem"]', what="Download the document PDF",
                           words=words)
        except pressing.TurnedOff:
            return False
        deadline = time.monotonic() + 20
        while not downloads and time.monotonic() < deadline:
            if not is_postbox(page):
                raise ListStopped("norisbank left the Postfach during the download.",
                                  guard="postbox_left_during_download")
            page.wait_for_timeout(200)
        if len(downloads) != 1:
            raise ListStopped("norisbank did not deliver a single PDF.",
                              guard="download_count_not_one")
        download = downloads[0]
        if (not is_safe_url(download.url.removeprefix("blob:"))
                or not download.suggested_filename.lower().endswith(".pdf")):
            raise ListStopped("The download did not come from the norisbank portal as a PDF.",
                              guard="download_source_or_type_refused")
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
                      else "(not on meine.norisbank.de)")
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
