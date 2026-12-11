"""ALL Consorsbank page behavior lives here.

When the site changes, repair this file only.

STATUS, built 2026-12-07 from MelleD's recording of the Online-Archiv and
one direct download (#178), without an account. Not run against the bank
yet, so the first Pilot is the first time any of this meets it.

  THE ONLINE-ARCHIV. Mein Konto, then the Online-Archiv, opens a page whose
  own address names the account, a page size and number, the archive's
  filters and a date range. While it loads, the page asks the bank for the
  account's documents, one GET on https://www.consorsbank.de:

    list      /web-document-service/api/users/{user}/documents/
              account-documents/v1?pageSize&pageNo&backendOwnerNumber
              &accounts&dateFrom&dateTo&docTypeId, and two flags whose names
              the recording did not keep
              -> {size, totalSize, documents[] of {docId, docName,
                 docFileName, docStatus, docDate, docAccountDesc,
                 docReadTimestamp, docFirstReadTimestamp, postDate, ...}}
              ONE account a call, ISO dates in dateFrom and dateTo.
    download  /web-document-service/api/users/{user}/documents/
              downloads/v1?backendOwnerNumber&documents
              -> the PDF. The row's download button opens it in a tab
              that closes at once, a plain GET with the session cookies.
              The button also sends redirectOnError, whose value the
              recording did not keep, so it is not sent here.

  WHAT THIS APP DOES WITH IT. Nothing is pressed and no page is opened. The
  list call is read from the browser's own record of the calls the
  Consorsbank tab made (performance timing), so the app knows only what the
  page asked for. Each account whose Online-Archiv the tab has shown is read
  with every parameter the page set, its date range and filters included,
  and only pageNo moves, one page at a time from the page's own. A list is
  whole when its rows, told apart by docId, reach totalSize. Anything else
  stops the listing (ListStopped). The PDF is fetched by the download call
  above, from inside the page, so the session never leaves the browser.

  NOT KNOWN, and so not done. The values of the two flags and of
  redirectOnError, whether a larger page or a wider date range is accepted,
  the fields of an account in the accounts call (so the app cannot list the
  person's accounts by itself), whether either call needs a header beyond
  the cookies, the Persoenliche and Kostenausweise tabs, and whether a
  download marks an unread document read.

  READ OR UNREAD. The bank keeps when each document was first and last
  read. A document is fetched only when its row carries both, so a
  document nobody has opened stays unread at the bank. One with neither is
  unread and waits for the person to open it in the Online-Archiv. Any
  other shape waits too.

  IDENTITY. The account is the one the list call asked for, never read off
  a row. The day is the row's docDate. A download is asked for by docId,
  answered only from www.consorsbank.de with no redirect followed, must be
  a PDF, and when the answer names a file that name must be the row's
  docFileName. The run then checks the PDF's text for the account number
  (paperpull_core.identity), and one it cannot place goes to Manual Review.

SAFETY. A bank and a broker, with transfers, standing orders, direct
debits, buying and selling, savings plans, cards and credit.
  Strictly READ-ONLY, and nothing is pressed at all. No function here
  clicks, types, selects, submits a form or confirms a dialog. The one
  navigation is opening the sign-in form, in a tab this run opened itself,
  when no tab of the person's is on Consorsbank's site. Every request is a
  GET to one of the two calls above on www.consorsbank.de, checked here and
  again inside the page. Every page host but consorsbank.de and its
  subdomains is refused.
"""
from __future__ import annotations

import copy
import logging
import re
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from paperpull_core import intake, shared_folder
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("consorsbank_docs.site")

# Every host this app will read a page from. Anything else is refused.
ALLOWED_HOSTS = ("consorsbank.de",)

BASE = "https://www.consorsbank.de"
URLS = {
    "home": BASE + "/home",
    # login.bat opens this, the sign-in address the request names (#178).
    "login": BASE + "/home?showEVLoginForm=true",
}

# The one origin every request goes to, the host the recording named for
# both the list and the download (#178).
API_ORIGIN = BASE
_API_HOST = "www.consorsbank.de"
LIST_PATH_RE = re.compile(
    r"^/web-document-service/api/users/(\d{1,20})/documents/account-documents/v1$")
LIST_PATH = "/web-document-service/api/users/%s/documents/account-documents/v1"
DOWNLOAD_PATH = "/web-document-service/api/users/%s/documents/downloads/v1"

# The most pages one account's list is read to. The recording's account
# held 17 documents on one page.
MAX_PAGES = 200

# A user and an account are digits. A docId is letters, digits, minus,
# under line and period, and may run long: an account a tester read in
# 0.75.0 gave every document an id of more than 64 such characters (#178).
# Nothing else is taken, so an id can never carry a slash, a space or a
# character a query would have to read twice.
_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,1024}")
_DIGITS_RE = re.compile(r"\d{1,20}")
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class SessionExpired(RuntimeError):
    """Consorsbank answered the list as signed out, or the tab is not on a
    signed-in page. The engine stops a run on it."""


class ListStopped(RuntimeError):
    """A list could not be read whole. A run that reads the list again while
    it downloads stops once with the list unread
    (listing.read_again_stopped), since every document after it reads the
    same list.

    `kind` names the check that stopped it in a few lowercase words of this
    file's own, which a failure file may carry (last_read)."""

    kind = "stopped"

    def __init__(self, message: str = "", *, kind: str = ""):
        super().__init__(message)
        if kind:
            self.kind = kind


class NoListCall(ListStopped):
    """The Consorsbank tab has made no list call this app can read, so
    there is nothing to read the list by. Discover says to open the
    Online-Archiv."""

    kind = "no list call"


class NoReadFlag(ListStopped):
    """No row of the list says whether it was read, so no document was
    opened. A list stop, so every reader of the list stops at it."""

    kind = "no read flag"


class NoFile(RuntimeError):
    """The bank lists a document and gives no PDF for it, an HTTP error for
    that one file, a redirect, or an answer that is not a PDF. Only that
    document fails, and the run goes on to the next."""


class NotToldApart(RuntimeError):
    """A fresh list cannot surely name the document, or the bank answered
    with another file, so nothing is saved for it."""


class NotOpened(NotToldApart):
    """A document whose row does not show it as read, so it is not fetched,
    said in words of its own."""


# What a listed document not opened says, in its record's notes once.
NOT_OPENED_UNREAD = ("The Online-Archiv shows this document as unread, so it is not opened. "
                     "Open it yourself in the Consorsbank Online-Archiv, then run again.")
NOT_OPENED_UNKNOWN = ("The Online-Archiv list does not say this document was read, so it is "
                      "not opened. Open it yourself in the Consorsbank Online-Archiv, then "
                      "run again.")
NOT_OPENED_NOT_SHOWN = ("The tab does not show the Online-Archiv of this document's account "
                        "this time, so it waits. Open that account's archive in the tab, "
                        "then run again.")
NOT_OPENED = (NOT_OPENED_UNREAD, NOT_OPENED_UNKNOWN, NOT_OPENED_NOT_SHOWN)

READ = "read"
UNREAD = "unread"
UNKNOWN = "unknown"

# The two fields that say when a document was first and last read.
FIRST_READ = "docFirstReadTimestamp"
LAST_READ = "docReadTimestamp"


def _stamp_set(value) -> Optional[bool]:
    """True for a time the bank wrote, False for none, None for anything
    this app cannot read as either."""
    if value is None:
        return False
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False
        return True if re.search(r"\d{4}", text) else None
    return None


def read_state(row) -> str:
    """READ, UNREAD or UNKNOWN for one row of the list. READ only when the
    bank wrote both when it was first read and when it was last read, and
    UNREAD only when it wrote neither and both fields are there. Never
    raises."""
    if not isinstance(row, dict) or FIRST_READ not in row or LAST_READ not in row:
        return UNKNOWN
    first, last = _stamp_set(row.get(FIRST_READ)), _stamp_set(row.get(LAST_READ))
    if first is True and last is True:
        return READ
    if first is False and last is False:
        return UNREAD
    return UNKNOWN


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


def is_api_url(url: str) -> bool:
    """True only for an https address on www.consorsbank.de itself, the one
    host the recording named for the list and the download."""
    return (_host_allows(url, (_API_HOST,), subdomains=False)
            and urlsplit(url).netloc.lower() == _API_HOST)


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
    r"als\s+gelesen|gelesen\s+markier|"
    # A document's read state, whether it is shown and where it is kept,
    # German and English, in any order and form. Marking anything is
    # refused, since a mark is a state the bank keeps.
    r"markier|kennzeichn|\b(un)?gelesen|\bunread\b|\bmark(s|ed|ing)?\b|"
    r"ausblend|\bhid(e|es|den|ing)\b|verschieb|\bmov(e|es|ed|ing)\b|"
    r"\bfreistellungsauftrag\s+(erteilen|anlegen|(ae|ä)ndern)|"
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

# Lowercased address fragments of a sign-in page. The form the request
# names is drawn over the home page when its address asks for it, which is
# all that is known of its address. Should the address keep asking once the
# person is signed in, the page reads as signed out, the safe answer, until
# they open another page. The password field below notices any sign-in form
# this misses.
LOGIN_URL_MARKERS = ["showevloginform=true"]

# The password fields that make a page a sign-in page, here and for the
# core's recorder. Consorsbank keeps its sign-in window in every page, the
# bank's own included, and draws it only when asked, so a field it never
# draws read each signed-in page as signed out and Record refused them all
# (#178). Only the fields the page draws count. The sign-in address is the
# marker above, so the form drawn late over it is still refused. The core
# takes this value and no other (recorder.DRAWN_PASSWORD_FIELD).
PASSWORD_FIELD = "input[type='password']:visible"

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
    """Consorsbank's sign-in form, opened in a tab this run opened itself.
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


# -- kinds and dates ------------------------------------------------------------

STATEMENT = "Statement"
CARD = "Credit Card Statement"
SECURITIES = "Securities Document"
TAX = "Tax Document"
CONTRACT = "Contract Information"
MESSAGE = "Message"
OTHER = "Other Document"
ALL_CATEGORIES = [STATEMENT, CARD, SECURITIES, TAX, CONTRACT, MESSAGE]

# Checked in order, the first that matches wins, over the document's name
# and file name. A Steuerbescheinigung for the depot is a tax document, a
# Kreditkartenabrechnung is not a Kontoauszug, and a Wertpapierabrechnung
# is not a statement. Finanzreport is Consorsbank's account statement.
_KIND_RULES = [
    (TAX, re.compile(r"steuer|\btax\b|freistellung|verlustbescheinigung|"
                     r"jahresbescheinigung|ertr(ae|ä)gnisaufstellung", re.I)),
    (CARD, re.compile(r"kreditkarte|credit\s*card|\bvisa\b", re.I)),
    (SECURITIES, re.compile(r"depot|wertpapier|dividend|aussch(ue|ü)ttung|ertragsabrechnung|"
                            r"\b(ver)?kauf\b|sparplan|kapitalma(ss|ß)nahme|"
                            r"kosteninformation|ex-?ante|ex-?post|fonds|securit", re.I)),
    (STATEMENT, re.compile(r"kontoausz|finanzreport|statement|tagesgeld|festgeld|"
                           r"zinsabrechnung|rechnungsabschluss", re.I)),
    (CONTRACT, re.compile(r"vertrag|bedingung|vereinbarung|kontoer(oe|ö)ffnung|"
                          r"preis-?\s*und\s*leistung|contract", re.I)),
    (MESSAGE, re.compile(r"mitteilung|nachricht|information|message", re.I)),
]


def classify(*texts: str) -> str:
    hay = " ".join(str(t or "") for t in texts)
    for category, rx in _KIND_RULES:
        if rx.search(hay):
            return category
    return OTHER


def filed_category(row: dict) -> str:
    """The category a listed row's document is recorded under. The row's
    own, or the one its title names, except that an Other Document whose
    title says it is a statement is recorded as one, as DKB's is. Discover
    numbers the rows by it and a download finds its row by it, so the two
    read a row as the record holds it."""
    category = row.get("category") or classify(row.get("title"))
    title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip() or "Statement"
    if category == OTHER and re.search(r"statement|kontoauszug|finanzreport", title, re.I):
        return STATEMENT
    return category


def title_category(title) -> str:
    """The category a listed title is recorded under."""
    return filed_category({"title": title})


def _last_sunday(year: int, month: int) -> int:
    day = 31
    while datetime(year, month, day).weekday() != 6:
        day -= 1
    return day


def _berlin(when):
    """A moment in Berlin time, by the EU rule, summer time from 01:00 UTC
    on the last Sunday of March to 01:00 UTC on the last Sunday of October.
    Worked out here because Windows' Python has no time zone data without
    an extra package (DKB's own)."""
    u = when.astimezone(timezone.utc)
    start = datetime(u.year, 3, _last_sunday(u.year, 3), 1, tzinfo=timezone.utc)
    end = datetime(u.year, 10, _last_sunday(u.year, 10), 1, tzinfo=timezone.utc)
    return u + timedelta(hours=2 if start <= u < end else 1)


_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[Tt ](\d{2}:\d{2}(?::\d{2})?)(\.\d+)?([Zz]|[+-]\d{2}:?\d{2})$")


def parse_date(value) -> str:
    """A day as the bank means it, YYYY-MM-DD, or "" when it names none.
    The recording kept docDate as a string and not its form, so the forms a
    German bank writes are read. A timestamp with a zone is read in Berlin
    time, and a plain day is taken as it is."""
    value = str(value or "").strip()
    stamp = _STAMP_RE.match(value)
    if stamp:
        zone = stamp.group(4)
        if zone in ("Z", "z"):
            zone = "+00:00"
        elif ":" not in zone:
            zone = zone[:3] + ":" + zone[3:]
        try:
            when = datetime.fromisoformat(stamp.group(1) + "T" + stamp.group(2) + zone)
            return _berlin(when).strftime("%Y-%m-%d")
        except (ValueError, OverflowError):
            return ""
    for fmt, pattern in (("%Y-%m-%d", r"^\d{4}-\d{2}-\d{2}(?!\d)"),
                         ("%d.%m.%Y", r"^\d{2}\.\d{2}\.\d{4}(?!\d)")):
        match = re.match(pattern, value)
        if not match:
            continue
        try:
            return datetime.strptime(match.group(), fmt).date().isoformat()
        except ValueError:
            continue
    return ""


# -- the page's own list calls ---------------------------------------------------

# The list calls the Online-Archiv made itself, read from the browser's own
# record of them. Nothing is pressed and nothing is guessed. A fetch the app
# makes from inside the page lands in the same record, so the app counts the
# addresses it fetched in the tab itself (_GET_JS), under a symbol no page
# script names, and those are taken off again here (_calls_in). A fetch is
# counted only when the record grew by its entry, since a full record adds
# none and the count would then take off one of the page's calls. The count
# lives as long as the record does, across runs, and goes with it when the
# tab loads another page.
_LIST_CALLS_JS = r"""() => {
  const own = window[Symbol.for('paperpull.consorsbank.own')] || {};
  const names = performance.getEntriesByType('resource')
    .map(entry => entry.name)
    .filter(name => typeof name === 'string'
      && name.startsWith('https://www.consorsbank.de/web-document-service/api/users/')
      && name.includes('/documents/account-documents/v1?'));
  return {names, own: Object.assign({}, own)};
}"""


def parse_list_call(url: str) -> dict:
    """One list call as {url, user, owner, account, page_no, pairs,
    date_from, date_to}, or ValueError saying what in it this app does not
    read. Every parameter is kept as the page sent it."""
    if not is_api_url(url):
        raise ValueError("a list call off www.consorsbank.de")
    parts = urlsplit(url)
    m = LIST_PATH_RE.match(parts.path)
    if not m or parts.fragment:
        raise ValueError("a list call of another shape")
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    names = [k for k, _ in pairs]
    if len(set(names)) != len(names):
        raise ValueError("a list call naming one parameter twice")
    q = dict(pairs)
    for name in ("pageNo", "pageSize", "backendOwnerNumber", "accounts"):
        if not _DIGITS_RE.fullmatch(q.get(name, "")):
            # Several accounts, or none, in one call is a shape the
            # recording did not show.
            raise ValueError("a list call whose %s this app does not read" % name)
    days = [q.get(k, "") for k in ("dateFrom", "dateTo")]
    return {"url": url, "user": m.group(1), "owner": q["backendOwnerNumber"],
            "account": q["accounts"], "page_no": int(q["pageNo"]), "pairs": pairs,
            "date_from": days[0] if _DAY_RE.fullmatch(days[0]) else "",
            "date_to": days[1] if _DAY_RE.fullmatch(days[1]) else ""}


def _calls_in(page) -> list:
    """The list calls in the tab's record, oldest first, less the ones the
    app made itself. Each address the app fetched takes off as many of its
    newest entries as the app fetched it."""
    try:
        got = page.evaluate(_LIST_CALLS_JS)
    except Exception as e:
        raise SessionExpired("the Consorsbank tab could not be read (%s)" % type(e).__name__) from None
    names = got.get("names") if isinstance(got, dict) else None
    own = got.get("own") if isinstance(got, dict) else None
    if not isinstance(names, list):
        return []
    left = {k: v for k, v in (own if isinstance(own, dict) else {}).items()
            if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v > 0}
    kept = []
    for name in reversed(names):
        if not isinstance(name, str):
            continue
        if left.get(name, 0) > 0:
            left[name] -= 1
            continue
        kept.append(name)
    kept.reverse()
    return kept


def has_list_call(page) -> bool:
    """Whether the tab's record holds a list call, without raising."""
    try:
        return bool(_calls_in(page))
    except Exception:
        return False


def _filters(call: dict) -> list:
    return [(k, v) for k, v in call["pairs"] if k != "pageNo"]


def list_calls(page) -> List[dict]:
    """The newest list call the tab made for each account, in the order the
    accounts were first shown, started at the lowest page the tab asked for
    with that call's filters. A person who paged forward in the archive is
    still read from its first page. NoListCall when there is none, and
    ListStopped when one is of a shape this app does not read, since the
    list would not be whole without it."""
    if not is_api_url(page.url or "") or looks_signed_out(page):
        raise SessionExpired("the Consorsbank tab is not on a signed-in www.consorsbank.de page")
    by_account: Dict[str, dict] = {}
    seen: List[dict] = []
    for url in _calls_in(page):
        try:
            call = parse_list_call(url)
        except ValueError as e:
            raise ListStopped("the Online-Archiv made %s" % e, kind="call shape not read") from None
        by_account[call["account"]] = call
        seen.append(call)
    for account, call in by_account.items():
        first = min(c["page_no"] for c in seen
                    if c["account"] == account and c["user"] == call["user"]
                    and _filters(c) == _filters(call))
        by_account[account] = dict(call, page_no=first)
    if not by_account:
        raise NoListCall("the Consorsbank tab has made no Online-Archiv list call")
    tails = [a[-4:] for a in by_account]
    if len(set(tails)) != len(tails):
        raise ListStopped("two accounts end in the same four digits, so their files "
                          "could not be told apart", kind="same last digits")
    return list(by_account.values())


def with_page(call: dict, n: int) -> str:
    """The call's address with only pageNo changed to n."""
    pairs = [(k, str(n) if k == "pageNo" else v) for k, v in call["pairs"]]
    return API_ORIGIN + LIST_PATH % call["user"] + "?" + urlencode(pairs)


# -- requests, from inside the page ----------------------------------------------

# Runs inside the page. One GET with the session cookies the browser already
# holds and no header of the page's. A redirect is not followed. JSON comes
# back parsed, a 200 of anything else as base64, read within the core's
# limit (intake.evaluate). Nothing about the session enters this process.
_GET_JS = r"""async ({url, accept}) => {
  const target = new URL(url);
  if (target.protocol !== 'https:' || target.host !== 'www.consorsbank.de') {
    throw new Error('Refusing an off-host request');
  }
  // This fetch is counted as the app's own only once the record holds one
  // more entry of its address than before it. A full record adds none, and
  // a count with no entry behind it would take off one of the page's.
  const before = performance.getEntriesByName(target.href).length;
  const counted = async () => {
    for (let i = 0; i < 3; i++) {
      if (performance.getEntriesByName(target.href).length > before) {
        const key = Symbol.for('paperpull.consorsbank.own');
        const own = window[key] || (window[key] = {});
        own[target.href] = (own[target.href] || 0) + 1;
        return;
      }
      await new Promise(done => setTimeout(done, 0));
    }
  };
  const r = await fetch(target.href, {method: 'GET', credentials: 'include',
                                      headers: {'Accept': accept}, redirect: 'manual'});
  if (r.type === 'opaqueredirect') {
    await counted();
    return {status: 0, redirected: true, ct: '', cd: ''};
  }
  const ct = r.headers.get('content-type') || '';
  const cd = r.headers.get('content-disposition') || '';
  if (r.status !== 200) {
    try { if (r.body) await r.body.cancel(); } catch (e) {}
    await counted();
    return {status: r.status, ct, cd};
  }
  const buf = await ppRead(r);
  await counted();
  if (ct.includes('json')) {
    let j = null;
    try { j = JSON.parse(new TextDecoder().decode(buf)); } catch (e) {}
    return {status: r.status, ct, cd, json: j};
  }
  let s = '';
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return {status: r.status, ct, cd, b64: btoa(s)};
}"""


def _get(page, url: str, accept: str) -> dict:
    """One GET from inside the tab, or ValueError for an address off
    www.consorsbank.de, which is never asked for. SessionExpired when the
    tab is not on a signed-in page there. intake.TooLarge for an answer
    over the core's limit."""
    if not is_api_url(url):
        raise ValueError("refusing an off-host request")
    if not is_api_url(page.url or "") or looks_signed_out(page):
        raise SessionExpired("the Consorsbank tab is not on a signed-in www.consorsbank.de page")
    res = intake.evaluate(page, _GET_JS, {"url": url, "accept": accept})
    return res if isinstance(res, dict) else {}


def _list_page(page, url: str, what: str):
    """(documents, totalSize, size) of one page of one account's list. A signed-
    out answer stops the run as one, anything else that is not that list
    stops the listing."""
    try:
        res = _get(page, url, "application/json")
    except SessionExpired:
        raise
    except Exception as e:
        raise ListStopped("%s could not be read (%s)" % (what, type(e).__name__),
                          kind="could not be read") from None
    status = res.get("status")
    ct = str(res.get("ct") or "").lower()
    if res.get("redirected") or status in (401, 403) or ct.startswith("text/html"):
        raise SessionExpired("Consorsbank answered %s as signed out (%s)" % (what, status))
    if status != 200:
        raise ListStopped("%s answered %s" % (what, status), kind="answered not ok")
    j = res.get("json")
    docs = j.get("documents") if isinstance(j, dict) else None
    total = j.get("totalSize") if isinstance(j, dict) else None
    if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
        raise ListStopped("%s holds no list this app can read" % what, kind="no readable list")
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        raise ListStopped("%s gives no total this app can read" % what, kind="no readable total")
    # The answer's own size, kept only as a count for a failure file. What
    # it means beside totalSize is not known (#178).
    size = j.get("size")
    size = size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None
    return docs, total, size


# What the last list read met, for a failure file (#178). Counts, and forms
# named in this file's own words, never a value of the list: no account, id,
# title or day. MelleD's first run stopped on its first page, and its
# failure file could not say which check refused it.
_read: dict = {}


def _reset_read() -> None:
    _read.clear()
    _read.update(stop="", accounts=0, pages=[], id_forms={}, date_forms={}, dates_read=0,
                 read_states={READ: 0, UNREAD: 0, UNKNOWN: 0})


def last_read() -> dict:
    """What the last list read met, as counts and words of this file's own.
    stop names the check that stopped it, "" when it was read whole."""
    return copy.deepcopy(_read) if _read else {}


def _tally(field: str, form: str) -> None:
    forms = _read.setdefault(field, {})
    forms[form] = forms.get(form, 0) + 1


def id_form(value) -> str:
    """The form of a docId, in words."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return "not_text"
    text = str(value)
    if not text:
        return "empty"
    if _ID_RE.fullmatch(text):
        return "letters_and_numbers"
    if re.fullmatch(r"[A-Za-z0-9_.-]+", text):
        return "too_many_characters"
    return "other_characters"


def date_form(value) -> str:
    """The form of a docDate, in words."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "empty"
    if not isinstance(value, str):
        return "not_text"
    text = value.strip()
    if _STAMP_RE.match(text):
        return "date_time_with_offset"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return "plain_date"
    if re.match(r"\d{4}-\d{2}-\d{2}[Tt ]", text):
        return "date_and_time"
    if re.match(r"\d{2}\.\d{2}\.\d{4}", text):
        return "day_first_date"
    if text.isdigit():
        return "numbers_only"
    return "other"


def _note_page(call: dict, account: int, n: int, docs: list, total, size,
               new_ids: int) -> None:
    """One page read. `account` is the account's place in the run's read,
    1 for the first, never a number of the bank's. The page read last is
    kept apart as well, since a failure file keeps only the first 20 pages
    and the last is the one a stop was on."""
    asked = dict(call["pairs"]).get("pageSize", "")
    entry = {"account": account, "page_no": n,
             "page_size": int(asked) if _DIGITS_RE.fullmatch(asked) else None,
             "documents": len(docs), "size": size, "total": total, "new_ids": new_ids}
    _read.setdefault("pages", []).append(entry)
    _read["last_page"] = dict(entry)


# The characters a document id or date of a form this app does not read is
# made of, by class, and its length in steps. Each name is a word the
# failure file keeps as written (paperpull_core.words), so a dot is a
# period, a slash a forward line, an equals sign a double line, a space a
# break between words, a dash a minus and an underscore an under line.
_CHARACTER_CLASSES = (
    ("period", "."), ("colon", ":"), ("forward_line", "/"), ("double_line", "="),
    ("plus", "+"), ("between_words", " "), ("minus", "-"), ("under_line", "_"),
    ("percent", "%"),
)
_LENGTHS = ((10, "one_to_ten"), (20, "eleven_to_twenty"), (40, "twenty_one_to_forty"),
            (64, "forty_one_to_sixty_four"))


def _note_characters(field: str, value) -> None:
    """How many values of a form not read hold each class of character,
    and how long they are, by class and by step, never the value."""
    text = str(value)
    found = {name for name, ch in _CHARACTER_CLASSES if ch in text}
    if any(c.isalpha() for c in text):
        found.add("letters")
    if any(c.isdigit() for c in text):
        found.add("numbers")
    known = {ch for _, ch in _CHARACTER_CLASSES}
    if any(not c.isalnum() and c not in known for c in text):
        found.add("other")
    for name in sorted(found):
        _tally(field + "_characters", name)
    length = next((name for most, name in _LENGTHS if len(text) <= most), "over_sixty_four")
    _tally(field + "_length", length)


def _note_rows(docs: list) -> None:
    states = _read.setdefault("read_states", {})
    for d in docs:
        ident, day = id_form(d.get("docId")), date_form(d.get("docDate"))
        _tally("id_forms", ident)
        _tally("date_forms", day)
        if ident in ("other_characters", "too_many_characters"):
            _note_characters("id", d.get("docId"))
        if day == "other":
            _note_characters("date", d.get("docDate"))
        if parse_date(d.get("docDate")):
            _read["dates_read"] = _read.get("dates_read", 0) + 1
        state = read_state(d)
        states[state] = states.get(state, 0) + 1


def read_account(page, call: dict, account: int = 1) -> List[dict]:
    """Every document of one account, from the page's own page on, one
    page at a time. Whole only when its rows, told apart by docId, reach the
    answer's total. A page that repeats every id, ends early, changes the
    total or passes it stops the listing (ListStopped)."""
    what = "the Online-Archiv list of one account"
    seen: Dict[str, dict] = {}
    total = None
    n = call["page_no"]
    for _ in range(MAX_PAGES):
        docs, t, size = _list_page(page, with_page(call, n), what)
        _note_rows(docs)
        _note_page(call, account, n, docs, t, size, len({str(d.get("docId")) for d in docs
                                          if id_form(d.get("docId")) == "letters_and_numbers"}
                                         - set(seen)))
        if total is None:
            total = t
        elif t != total:
            raise ListStopped("%s changed its total while it was read" % what, kind="total changed")
        fresh = 0
        for d in docs:
            ident = d.get("docId")
            ident = str(ident) if isinstance(ident, (str, int)) and not isinstance(ident, bool) else ""
            if not _ID_RE.fullmatch(ident):
                raise ListStopped("%s names a document by an id this app cannot read" % what,
                                  kind="id not read")
            if ident in seen:
                continue
            seen[ident] = d
            fresh += 1
        if len(seen) > total:
            raise ListStopped("%s held more documents than its total" % what,
                              kind="more documents than total")
        if len(seen) == total:
            return list(seen.values())
        if not docs:
            raise ListStopped("%s ended before its total" % what, kind="ended before total")
        if not fresh:
            raise ListStopped("%s gave a page it had given already" % what, kind="page repeated")
        n += 1
    raise ListStopped("%s ran past %d pages" % (what, MAX_PAGES), kind="too many pages")


def _text(value) -> str:
    return re.sub(r"\s+", " ", value).strip() if isinstance(value, str) else ""


def _row(d: dict, call: dict) -> dict:
    """One listed document as a row. The account is the call's, never read
    off the row. A row whose date cannot be read carries "" for it."""
    file_name = _text(d.get("docFileName"))
    title = _text(d.get("docName")) or re.sub(r"\.pdf$", "", file_name, flags=re.I).strip()
    title = title or "Dokument"
    return {
        "title": title, "date": parse_date(d.get("docDate")),
        "account": call["account"][-4:], "account_number": call["account"],
        "category": classify(title, file_name), "item_id": str(d.get("docId")),
        "file_name": file_name, "state": read_state(d),
        "user": call["user"], "owner": call["owner"], "href": "",
    }


# One listing serves a run's downloads for a while, rather than every list
# being asked for again before every document.
LISTING_SECONDS = 600
_listing: dict = {}
_summary: dict = {}


def _all_rows(page, fresh: bool = False) -> List[dict]:
    """Every account's rows, read whole or not at all. A row with no date
    this app can read is left out and counted (undated). A list where no
    row says whether it was read stops (NoReadFlag)."""
    now = _time.monotonic()
    if not fresh and _listing.get("rows") is not None and now - _listing.get("at", 0) < LISTING_SECONDS:
        return _listing["rows"]
    _reset_read()
    try:
        return _read_rows(page, now)
    except ListStopped as stop:
        _read["stop"] = stop.kind
        raise


def _read_rows(page, now: float) -> List[dict]:
    calls = list_calls(page)
    _read["accounts"] = len(calls)
    rows: List[dict] = []
    for place, call in enumerate(calls, 1):
        rows.extend(_row(d, call) for d in read_account(page, call, place))
    if rows and not any(r["state"] in (READ, UNREAD) for r in rows):
        raise NoReadFlag("no row of the Online-Archiv list says whether it was read")
    dated = [r for r in rows if r["date"]]
    if rows and not dated:
        raise ListStopped("no document in the list carries a date this app can read",
                          kind="no readable date")
    _summary.clear()
    _summary.update({
        "accounts": len(calls), "listed": len(dated), "undated": len(rows) - len(dated),
        "unread": sum(r["state"] == UNREAD for r in dated),
        "not_told_read": sum(r["state"] == UNKNOWN for r in dated),
        "ranges": [(c["account"][-4:], c["date_from"], c["date_to"]) for c in calls],
    })
    _listing.update(rows=dated, at=now)
    return dated


def summary() -> dict:
    """What the last listing read, as counts, the last four digits of each
    account and the date range the page asked for."""
    return dict(_summary)


def read_ids() -> set:
    """The docIds the last listing shows as read."""
    return {r["item_id"] for r in (_listing.get("rows") or []) if r["state"] == READ}


def undated() -> int:
    """How many documents the last listing left out for carrying no date
    this app can read."""
    return int(_summary.get("undated") or 0)


def _wanted(config: Optional[dict]) -> set:
    return set((config or {}).get("document_types") or ALL_CATEGORIES) | {OTHER}


def listed_rows(page, config: Optional[dict] = None, fresh: bool = False) -> List[dict]:
    """The rows of the kinds document_types keeps, in the listing's order.
    Discover numbers these, and so does each download's look at a recent
    listing, so the two agree on which row is which document."""
    wanted = _wanted(config)
    return [r for r in _all_rows(page, fresh=fresh) if filed_category(r) in wanted]


def answers_its_list(page) -> bool:
    """True when Consorsbank answers the first page of the tab's own list
    call as a list. That is what proves a session, never a page without a
    sign-in form."""
    call = list_calls(page)[0]
    _list_page(page, with_page(call, call["page_no"]), "the Online-Archiv list")
    return True


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every listed document, newest first. `keep` is the run's scope
    predicate over year labels. Which kinds are kept follows document_types
    in the config."""
    rows = [r for r in listed_rows(page, config, fresh=True)
            if keep is None or keep(r["date"][:4])]
    rows.sort(key=lambda r: r["date"], reverse=True)
    log.info("Online-Archiv: %d document(s)", len(rows))
    return rows


def resolve_item(page, title: str, date: str, account: str, occurrence: int = 0,
                 item_id: str = "", *, category: str, number_rows, twins: int = 1,
                 config: Optional[dict] = None) -> dict:
    """The document's own row of a recent listing. DKB's matching, without
    a fall back to a stored id, since only a listed row says whether it was
    read. NotToldApart when the listing does not surely name it."""
    rows = listed_rows(page, config)
    if account not in {tail for tail, _, _ in _summary.get("ranges") or []}:
        # An account not read this time is not a document gone from it.
        raise NotOpened(NOT_OPENED_NOT_SHOWN)
    numbers = number_rows(rows)
    alike = [i for i, r in enumerate(rows)
             if (r["title"], r["date"], r["account"], filed_category(r)) ==
             (title, date, account, category)]
    mine = [i for i in alike if numbers[i][0] == occurrence]
    if not mine:
        if item_id and any(r["item_id"] == item_id for r in rows):
            raise NotToldApart("Its stored id is now another document's.")
        raise NotToldApart("The Online-Archiv list no longer shows this document.")
    if len(mine) != 1:
        raise NotToldApart("The list does not uniquely identify this document.")
    row, sure = rows[mine[0]], numbers[mine[0]][1]
    if sum(r["item_id"] == row["item_id"] for r in rows) > 1:
        raise NotToldApart("Two rows of the list carry its id.")
    if not sure or (row["item_id"] != item_id and len(alike) != twins):
        raise NotToldApart("The list does not say which of the documents alike this is.")
    return row


_CD_STAR_RE = re.compile(r"filename\*\s*=\s*[A-Za-z0-9_-]*'[^']*'([^;]+)", re.I)
_CD_RE = re.compile(r'filename\s*=\s*(?:"([^"]*)"|([^;]+))', re.I)


def file_name_of(disposition: str) -> str:
    """The file name a Content-Disposition names, or ""."""
    from urllib.parse import unquote
    text = str(disposition or "")
    m = _CD_STAR_RE.search(text)
    if m:
        return unquote(m.group(1).strip())
    m = _CD_RE.search(text)
    if m:
        return (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    return ""


def download_url(row: dict) -> str:
    """The direct download address of one listed document."""
    user, owner, doc = str(row.get("user") or ""), str(row.get("owner") or ""), str(row.get("item_id") or "")
    if not (_DIGITS_RE.fullmatch(user) and _DIGITS_RE.fullmatch(owner) and _ID_RE.fullmatch(doc)):
        raise ValueError("refusing a document address this app cannot build")
    return (API_ORIGIN + DOWNLOAD_PATH % quote(user, safe="") + "?"
            + urlencode([("backendOwnerNumber", owner), ("documents", doc)]))


def fetch_pdf(page, row: dict):
    """(bytes, the file name the answer gives) of one document, through the
    page. (b"", "") when the bank gives no PDF for it or the answer was
    refused for its size."""
    try:
        res = _get(page, download_url(row), "application/pdf, application/octet-stream")
    except intake.TooLarge:
        return b"", ""
    if res.get("redirected") or res.get("status") != 200 or not res.get("b64"):
        log.info("no PDF for one document (status %s)", res.get("status"))
        return b"", ""
    try:
        data = intake.decode(res["b64"], validate=True)
    except (intake.TooLarge, ValueError):
        return b"", ""
    return data, file_name_of(res.get("cd") or "")


def download_document(page, title: str, date: str, out_path: Path, occurrence: int = 0,
                      item_hint: str = "", account: str = "", *, category: str,
                      number_rows, twins: int = 1, config: Optional[dict] = None):
    """Save one document, and answer its listed row, or None when the bank
    gave no PDF for it, which fails that document alone. Which row is its
    own is resolve_item's to say. A row the list does not show as read is
    never fetched (NotOpened). An answer naming another file than the row
    is refused (NotToldApart). A signed-out list raises SessionExpired and
    a list that cannot be read again ListStopped."""
    row = resolve_item(page, title, date, account, occurrence, item_id=item_hint,
                       category=category, number_rows=number_rows, twins=twins,
                       config=config)
    if row["state"] == UNREAD:
        raise NotOpened(NOT_OPENED_UNREAD)
    if row["state"] != READ:
        raise NotOpened(NOT_OPENED_UNKNOWN)
    data, name = fetch_pdf(page, row)
    if not data.startswith(b"%PDF"):
        # The list is the proof of a session, so it is read again, and an
        # answer as signed out or a list that stops ends the run with
        # nothing recorded against this document. Only a list that still
        # answers makes this one document's failure.
        answers_its_list(page)
        return None
    if name and row["file_name"] and name != row["file_name"]:
        raise NotToldApart("Consorsbank answered with another file than the one listed.")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shared_folder.write_bytes(out_path, data)
    return row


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
                      else "(not on consorsbank.de)")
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
        # Those the page draws, which is what looks_signed_out counts (#178).
        out["visible_password_fields"] = page.locator(PASSWORD_FIELD).count()
    except Exception:
        pass
    # How many list calls the tab's record holds, a count and nothing more.
    try:
        out["list_calls"] = len(_calls_in(page)) if out["on_site"] else 0
    except Exception:
        out["list_calls"] = 0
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
