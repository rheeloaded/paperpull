"""Scalable Capital's site, as the tester's recording on #170 shows it.

When the site changes, repair this file only.

STATUS, BUILT FROM A RECORDING (#170). MelleD's first run of 0.74.0 on
2026-12-08 saved documents with the mailbox opened by hand. MelleD's
recording of 2026-12-02 kept the shapes of every call the mailbox makes and
never a value. What it shows, and all this file relies on:

  The mailbox is a page of its own on de.scalable.capital whose path ends in
  /mailbox. Loading it makes POSTs to a /graphql path on the same host, each
  a BATCH, a JSON list of {operationName, query, variables}, answered by a
  list in the same order. One of them is GetMailbox, whose answer holds
  data.documentMailbox.documents, every document of the account in one
  answer (204 of them in the recording, no cursor, page or total beside
  them), and data.account, the account the mailbox shows, its id and lists
  of its portfolios, each with an id.

  A document holds id, date, read (true or false), fileName, fileType,
  fileDownloadPath and portfolioId, and two fields whose names the
  recording kept only as shapes, which nothing here reads.

  Opening a document in the mailbox opens a tab of its own on the site, and
  the page then sends a call of its own whose name ends in Read, which marks
  the document read, even one already read. So opening a document changes
  the account. MelleD saw the unread mark go once a document was opened.

How this reads it. The person leaves a signed-in tab on the site. A tab
already on the mailbox is reloaded once, and any other is taken there by
the address of the site's own mailbox link (mailbox_address), and the
page's own GetMailbox answer is heard during that load, never asked for. A document is
taken only when its own row says read is true. An unread one is counted and
said as waiting to be opened in Scalable first, and is never fetched, since
whether fetching its file marks it read is not something the recording can
show. A row that says neither is not fetched either.

What the recording could not show, and is the likeliest reading, held to
the strictest form: how a document's PDF arrives. Its tab opened on the
site, so the file is asked for with a GET of the row's own fileDownloadPath
from inside the mailbox tab, on that tab's own host only, with no redirect
followed, and only PDF bytes within the core's size limit are kept. The
first Pilot proves or refutes it.

Trade confirmations are not in the mailbox. With read_trade_confirmations on,
and the tab on one portfolio's Transaktionen page, they are read from there
instead. See the section on the transactions below for what is known of it
and for the two read-only questions it asks, the only GraphQL calls ever sent
from here. No mutation ever is.

SAFETY. A broker, with buying and selling, savings plans, deposits and
withdrawals, a cash account and a paid subscription.
  Strictly READ-ONLY. No function here clicks, types, selects, submits a
  form or confirms a dialog. The navigations are opening the sign-in page,
  in a tab this run opened itself, when no tab of the person's is on
  Scalable Capital's site, loading the mailbox in the person's own
  signed-in tab by the address its own mailbox link gives, on that tab's
  host, and reloading that tab while it is on the mailbox or, with
  read_trade_confirmations on, on a portfolio's Transaktionen page, where
  the pointer is also passed over a few rows and nothing is pressed. A tab on a
  sign-in page or showing a check is never moved. The guard below is what Record marks each control a
  person pressed against. Every host but scalable.capital and its
  subdomains is refused, and a document's file is asked only of the
  mailbox tab's own host.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Optional
from urllib.parse import parse_qs, urlsplit, urlunsplit

from paperpull_core import intake, redirects
from paperpull_core.api_census import path_shape
from paperpull_core.characters import whole_json
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.urls import join as _join

log = logging.getLogger("scalable_docs.site")

# Every host this app will read from. Anything else is refused. The sign-in
# form is on secure.scalable.capital, a subdomain, so it is in.
ALLOWED_HOSTS = ("scalable.capital",)

BASE = "https://de.scalable.capital"
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the sign-in address the request names (#170).
    "login": BASE + "/secure-login",
}

# Built, so a survey file says it was made by a mapped app.
NOT_MAPPED = ""

# The mailbox, by the end of its path, the one part of it the recording
# kept as a word. The part before it is kept only as a shape, so the app
# never writes the mailbox's address down and reads it from the site's own
# mailbox link instead (mailbox_address).
MAILBOX_PATH_RE = re.compile(r"/mailbox/?$")
# The page's GraphQL calls, by the end of their path, on the mailbox tab's
# own host.
GRAPHQL_PATH_RE = re.compile(r"/graphql/?$")
# The one operation read. Every other one the page makes is left alone.
MAILBOX_OPERATION = "GetMailbox"
# What documentMailbox held beside its documents in the recording. Any
# other key may be a page, a cursor or a count of a list that goes on, so
# a mailbox with one is not called whole.
MAILBOX_KEYS = {"documents", "__typename"}
# How long the reloaded mailbox may take to answer.
HEAR_MS = 30000
# A mailbox heard longer ago than this is heard again before the next
# document, since a person may have opened one meanwhile.
FRESH_SECONDS = 300
# How long one transaction's document, and one question about one, may
# take from the asking to the last of its body. This app's own choice.
FILE_MS = 60000
ASK_MS = 30000

READ, UNREAD, UNSAID = "read", "unread", "unsaid"


class SessionExpired(RuntimeError):
    """Scalable Capital answered with a sign-in page or a refusal instead of
    the mailbox or a document. The engine stops a run on it."""


class NotThere(RuntimeError):
    """The tab is not on the mailbox, so nothing was asked of it."""


class ListStopped(RuntimeError):
    """The mailbox did not answer the way the recording showed, so it was
    not read whole and nothing was guessed. The message is fixed words and
    counts only, and `reason` the same in the failure file's own words."""

    def __init__(self, message: str, reason: str = ""):
        super().__init__(message)
        self.reason = reason or message


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a German broker, whose pages may be in German
# or English. Never buy, sell or place an order, never start, change or
# pause a savings plan, never move money in or out, never take out a loan,
# never sign up for or change a subscription, never open an account for
# anyone, never change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, German. "Übertrag" is a depot moved to another bank.
    r"((ue|ü)berweis|(ue|ü)bertrag|\bechtzeit|dauerauftr|lastschrift|\bumbuch|"
    r"\bsenden\b|\bzahl(en|ung)\b|\bbezahl|geld\s+(senden|anfordern)|\bauszahl|"
    r"\beinzahl|\babheb|\bempf(ae|ä)nger|\bzur(ue|ü)ckbuch|widersprech|widerspruch|"
    # Trading, German. Kaufen and Verkaufen are what a trade button says.
    # "Kauf" alone is in the name of every Wertpapierabrechnung, so only a
    # label that is nothing but that word is refused.
    r"\bkaufen\b|\bverkaufen\b|^\s*(ver)?kauf\s*$|\border\b|\bhandel|\bzeichn|"
    r"\blimit|\bstop\b|\bkurs\s*alarm|\bpreis\s*alarm|\bsparplan\s+"
    r"(anlegen|einrichten|erstellen|(ae|ä)ndern|pausieren|aussetzen|l(oe|ö)schen)|"
    # A loan of any kind, Wertpapierkredit included, while "Kreditkarte"
    # passes.
    r"kredit\b|\bhebel|\bderivat|"
    # The subscription, which costs money.
    r"\bupgrade|\bdowngrade|\babo\b|\babonn|\bmitgliedschaft|\btarif|\bprime\b|"
    # Accounts, children's included, and the person's own data, German.
    r"\ber(oe|ö)ffn|\bbeantrag|\bantrag\b|\bk(ue|ü)ndig|\bsperr|entsperr|\bpin\b|"
    r"\bfreigeb|\bfreigabe|\bbest(ae|ä)tig|\bzustimm|\bakzeptier|"
    r"\b(ae|ä)nder|\bbearbeit|\bl(oe|ö)sch|\bentfern|\barchivier|\beinricht|"
    r"\baktivier|deaktivier|\babschlie(ss|ß)|\bhinzuf(ue|ü)g|\banlegen\b|\beinladen|"
    r"als\s+gelesen|gelesen\s+markier|\bfreistellungsauftrag\s+(erteilen|anlegen|(ae|ä)ndern)|"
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
    r"\btrade\b|savings\s+plan|\bsubscri|\binvite|"
    r"\badd\s+(a\s+)?(child|account|depot|portfolio)|"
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
    r"postfach|mailbox|\binbox\b|dokument|document|kontoauszug|ausz(ue|ü)ge|"
    r"abrechnung|depotauszug|steuer|\btax\b|ertr(ae|ä)gnis|verlustbescheinigung|"
    r"kosteninformation|mitteilung|statement|\bconfirmations?\b|\barchiv\b|"
    r"mehr\s+(anzeigen|laden)|show\s+more|load\s+more)", re.I)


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
    "bestätigungscode", "sicherheitscode", "code eingeben", "gib den code ein",
    "geben sie den code ein", "zu viele versuche", "sitzung ist abgelaufen",
    "sitzung abgelaufen", "du wurdest abgemeldet", "sie wurden abgemeldet",
    # English
    "one-time code", "one time code", "enter the code", "verification code",
    "we sent a code", "are you a robot", "captcha", "access denied",
    "your session has expired", "session timed out",
]

# Lowercased address fragments of a sign-in page. The sign-in address the
# request names, and the host it hands over to, where the form asks for the
# e-mail address first and the password on a page of its own after it. The
# password field below notices any sign-in form these miss.
LOGIN_URL_MARKERS = ["/secure-login", "//secure.scalable.capital/"]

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
    """Scalable Capital's sign-in page, opened in a tab this run opened
    itself. Never in a tab of the person's, which is left where they put it.
    True when the tab ended on the site."""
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


# -- the mailbox -----------------------------------------------------------------

def on_mailbox(page) -> bool:
    """Whether the tab is on Scalable Capital's mailbox, by its address."""
    try:
        url = page.url or ""
    except Exception:
        return False
    if not is_safe_url(url):
        return False
    try:
        return bool(MAILBOX_PATH_RE.search(urlsplit(url).path or ""))
    except ValueError:
        return False


def _host(url: str) -> str:
    from paperpull_core.urls import host_of
    return host_of(url)


# The page's own links, read and never pressed, each as its resolved
# address and its words.
_LINKS_JS = r"""() => Array.from(document.querySelectorAll('a[href]')).slice(0, 3000).map(a => [
  String(a.href || ''),
  String(a.innerText || a.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120),
  String(a.getAttribute('aria-label') || '').trim().slice(0, 120)])"""


def _refused_words(name: str) -> bool:
    """Whether a link's words are ones the guard refuses to act on."""
    return bool(FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
                or AUTH_CONTROL_RE.search(name))


def mailbox_address(page) -> str:
    """The mailbox's address as the site's own navigation link gives it,
    read from the page and never pressed (#170).

    Every recording reached the mailbox by a link of the site's menu, an
    address on the same host whose path ends in /mailbox, that opened in the
    same tab. Its first part was kept only as a shape, so it is never written
    down here and is read from the link instead. Only an https address on
    the tab's own host, itself on scalable.capital, whose path ends in
    /mailbox, is taken, and not one whose words the guard refuses. Raises
    NotThere when the page links to no mailbox, or to more than one."""
    try:
        base = page.url or ""
    except Exception:
        raise NotThere("the tab could not say where it is") from None
    if not is_safe_url(base):
        raise NotThere("the tab is not on Scalable Capital's site")
    try:
        links = page.evaluate(_LINKS_JS)
    except Exception:
        links = []
    host = _host(base)
    found = []
    for item in links if isinstance(links, list) else []:
        if not isinstance(item, list) or len(item) != 3:
            continue
        href, words, label = (x if isinstance(x, str) else "" for x in item)
        if _refused_words(words) or _refused_words(label):
            continue
        # The mailbox by its own address alone. A link to the same mailbox
        # with a query or a fragment, a letter in it say, is the same
        # mailbox, and only the plain address is loaded.
        try:
            parts = urlsplit(href)
        except ValueError:
            continue
        address = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        if (not is_safe_url(address) or _host(address) != host
                or not MAILBOX_PATH_RE.search(parts.path or "")):
            continue
        if address not in found:
            found.append(address)
    if not found:
        raise NotThere("the page shows no link to the mailbox")
    if len(found) > 1:
        raise NotThere("the page links to more than one mailbox")
    return found[0]


def mailbox_items(body) -> List[int]:
    """Where in a GraphQL request body GetMailbox is asked, as places in its
    batch. A body that is one call, not a batch, is a batch of one."""
    items = body if isinstance(body, list) else [body]
    return [i for i, item in enumerate(items)
            if isinstance(item, dict) and item.get("operationName") == MAILBOX_OPERATION]


def read_state(row: dict) -> str:
    """READ only for a read field that is JSON true, UNREAD only for one
    that is JSON false, and UNSAID for anything else, a missing field, a
    string, a number or null among them."""
    value = row.get("read") if isinstance(row, dict) else None
    if value is True:
        return READ
    if value is False:
        return UNREAD
    return UNSAID


# A day may carry a zone after it, as "2026-03-04Z" does. A day with no
# time is that day wherever it was written, so the zone changes nothing.
_ISO_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:Z|[+-]\d{2}:?\d{2})?$")
_ISO_TIME = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?"
                       r"(Z|[+-]\d{2}:?\d{2})?$")


def _last_sunday(year: int, month: int) -> int:
    last = (datetime(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1))
    return last.day - (last.weekday() + 1) % 7


def _berlin(when: datetime) -> datetime:
    """A moment in UTC as the time in Germany, summer time from 01:00 UTC on
    the last Sunday of March to 01:00 UTC on the last Sunday of October."""
    y = when.year
    start = datetime(y, 3, _last_sunday(y, 3), 1, tzinfo=timezone.utc)
    end = datetime(y, 10, _last_sunday(y, 10), 1, tzinfo=timezone.utc)
    return when + timedelta(hours=2 if start <= when < end else 1)


def parse_date(value) -> str:
    """A row's date as an ISO day, or "" when it is not a form the app
    knows. A day alone, with a zone or not, or a time with no zone, keeps
    its own day. A time in UTC or with an offset is the day it was in
    Germany."""
    text = value.strip() if isinstance(value, str) else ""
    m = _ISO_DAY.match(text)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
        except ValueError:
            return ""
    m = _ISO_TIME.match(text)
    if not m:
        return ""
    try:
        when = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                        int(m.group(4)), int(m.group(5)), int(m.group(6) or 0))
    except ValueError:
        return ""
    zone = m.group(7)
    if not zone:
        return when.date().isoformat()
    if zone == "Z":
        offset = timedelta(0)
    else:
        sign = 1 if zone[0] == "+" else -1
        digits = zone[1:].replace(":", "")
        offset = sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    utc = (when - offset).replace(tzinfo=timezone.utc)
    return _berlin(utc).date().isoformat()


def row_days(value) -> list:
    """Every day a document of this row may print as its own, the day
    parse_date reads first, or [] for a date this app does not read.

    A day alone is that day only. A time is one moment, and a document made
    near midnight, as a night's run makes tax certificates and notices, can
    print the day that moment was in UTC rather than in Germany (#170). So a
    time with a zone is also the day it was in UTC, and a time with no zone,
    the day it says, is also the day it would be in Germany were it UTC. Two
    days at most, and the second only within two hours of midnight."""
    first = parse_date(value)
    if not first:
        return []
    text = value.strip()
    m = _ISO_TIME.match(text)
    if not m:
        return [first]
    when = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                    int(m.group(4)), int(m.group(5)), int(m.group(6) or 0))
    zone = m.group(7)
    if zone and zone != "Z":
        sign = 1 if zone[0] == "+" else -1
        digits = zone[1:].replace(":", "")
        when = when - sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    utc = when.replace(tzinfo=timezone.utc)
    other = utc.date().isoformat() if zone else _berlin(utc).date().isoformat()
    return list(dict.fromkeys([first, other]))


def date_form(value) -> dict:
    """What a row's date holds, as yes or no, for a failure file."""
    text = value.strip() if isinstance(value, str) else ""
    m = _ISO_TIME.match(text)
    return {"row_has_time": bool(m), "row_has_zone": bool(m and m.group(7))}


def title_of(file_name) -> str:
    """A document's title from its file name, the extension and the
    underscores gone."""
    name = file_name.strip() if isinstance(file_name, str) else ""
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip()


def account_label(account_id: str) -> str:
    """How an account is named in this install's own records, its index and
    an account folder, by the last four letters or digits of the id the
    mailbox answers for it. Never written to a file that leaves."""
    tail = re.sub(r"[^0-9A-Za-z]", "", account_id or "")[-4:]
    return "Account %s" % tail if tail else ""


def account_ref(account_id: str) -> str:
    """Which account a document is of, by the whole id the mailbox answers
    for it, as a hash. Two accounts whose ids end alike share a label but
    never a ref. Kept in this install's own records only."""
    if not account_id:
        return ""
    return hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:16]


class Mailbox:
    """The mailbox as one GetMailbox answer gave it. `rows` holds every
    document the answer named, as the app reads it. `counts` holds counts
    only, for the run's output, Diagnose and a failure file."""

    def __init__(self, account_id: str, portfolios: set, rows: List[dict], host: str):
        self.account_id = account_id
        self.account = account_label(account_id)
        self.account_ref = account_ref(account_id)
        self.portfolios = portfolios
        self.rows = rows
        self.host = host
        self.heard_at = time.monotonic()
        self.counts = {
            "documents": len(rows),
            "read": sum(1 for r in rows if r["state"] == READ),
            "unread": sum(1 for r in rows if r["state"] == UNREAD),
            "unsaid": sum(1 for r in rows if r["state"] == UNSAID),
            "other_portfolio": sum(1 for r in rows if r["other_portfolio"]),
            "portfolios": len(portfolios),
        }

    def row(self, document_id: str) -> Optional[dict]:
        found = [r for r in self.rows if r["document_id"] == document_id]
        return found[0] if len(found) == 1 else None


def _portfolio_ids(account: dict) -> set:
    """The id of every object in every list the account holds, the
    portfolios and savings accounts the recording showed under it."""
    ids = set()
    for value in account.values():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
                    ids.add(item["id"])
    return ids


def read_mailbox(item, host: str = "") -> Mailbox:
    """One GetMailbox answer, read whole, or ListStopped naming why not.

    Whole means data.documentMailbox holds documents, a list, and nothing
    the recording did not show beside it, the answer holds no errors, every
    row has an id of its own and a date this app reads, and data.account
    has an id. A portfolioId that is set and is none of the account's own is
    kept on its row as another portfolio's, and that row is never taken."""
    if not isinstance(item, dict):
        raise ListStopped("the mailbox answer was not an object", "the mailbox answer was not read")
    if item.get("errors"):
        raise ListStopped("the mailbox answered with an error", "the mailbox answered with an error")
    data = item.get("data")
    box = data.get("documentMailbox") if isinstance(data, dict) else None
    account = data.get("account") if isinstance(data, dict) else None
    if not isinstance(box, dict) or not isinstance(box.get("documents"), list):
        raise ListStopped("the mailbox answer held no list of documents",
                          "the mailbox answer held no list of documents")
    unknown = set(box) - MAILBOX_KEYS
    if unknown:
        raise ListStopped("the mailbox answer held %d field(s) beside its documents that may "
                          "page it" % len(unknown), "the mailbox may go on past this answer")
    if not isinstance(account, dict) or not isinstance(account.get("id"), str) or not account["id"]:
        raise ListStopped("the mailbox answer named no account", "the mailbox named no account")
    portfolios = _portfolio_ids(account)
    rows, seen, bad_dates, no_ids = [], set(), 0, 0
    for doc in box["documents"]:
        if not isinstance(doc, dict):
            no_ids += 1
            continue
        ident = doc.get("id")
        if not isinstance(ident, str) or not ident.strip() or ident in seen:
            no_ids += 1
            continue
        seen.add(ident)
        day = parse_date(doc.get("date"))
        if not day:
            bad_dates += 1
            continue
        portfolio = doc.get("portfolioId")
        portfolio = portfolio if isinstance(portfolio, str) else ""
        path = doc.get("fileDownloadPath")
        rows.append({
            "document_id": ident,
            "date": day,
            "days": row_days(doc.get("date")),
            "form": date_form(doc.get("date")),
            "title": title_of(doc.get("fileName")),
            "path": path if isinstance(path, str) else "",
            "state": read_state(doc),
            "portfolio": portfolio,
            "other_portfolio": bool(portfolio) and portfolio not in portfolios,
        })
    if no_ids:
        raise ListStopped("%d document(s) in the mailbox had no id of their own" % no_ids,
                          "a document in the mailbox had no id of its own")
    if bad_dates:
        raise ListStopped("%d document(s) in the mailbox had a date this app does not read"
                          % bad_dates, "a document in the mailbox had a date this app does not read")
    # Matching a row's portfolioId to the account's lists is this app's own
    # reading, never seen with real values. When no row naming a portfolio
    # names one of the account's own, that reading is likely wrong, so the
    # mailbox is not taken as a whole one that holds nothing to save.
    named = [r for r in rows if r["portfolio"]]
    if named and all(r["other_portfolio"] for r in named):
        raise ListStopped("none of the %d document(s) naming a portfolio names one of the "
                          "account's own" % len(named),
                          "no document in the mailbox named one of the account's own portfolios")
    return Mailbox(account["id"], portfolios, rows, host)


_heard: dict = {}


def forget() -> None:
    """Forget the mailbox heard, so the next ask hears it again."""
    _heard.clear()


def hear(page, wait_ms: Optional[int] = None, reach: bool = False) -> Mailbox:
    """Reload the person's mailbox tab and read the page's own GetMailbox
    answer. Nothing is pressed and nothing is sent from here. Raises
    NotThere, SessionExpired or ListStopped.

    A signed-in tab on another page of the site is taken to the mailbox
    with `reach`, by the address the page's own mailbox link gives
    (mailbox_address), loaded in that tab, and the list is heard during that
    one load (#170). Only the start of a Discover or a Resume asks for it. A
    list heard again during a run never moves a tab the person took
    elsewhere, it stops. A tab on a sign-in page, or one showing a code or a
    check, is never moved."""
    wait_ms = HEAR_MS if wait_ms is None else wait_ms
    if looks_signed_out(page):
        raise SessionExpired("the tab shows a sign-in page")
    address = ""
    if not on_mailbox(page):
        if not reach:
            raise NotThere("the tab is not on the mailbox")
        if detect_security_challenge(page):
            raise NotThere("the tab shows a check to answer first")
        address = mailbox_address(page)
    host = _host(address or page.url or "")
    got = {}

    def on_response(r):
        if "answer" in got or "refused" in got:
            return
        try:
            req = r.request
            if req.method != "POST" or not is_safe_url(r.url or ""):
                return
            if _host(r.url) != host or not GRAPHQL_PATH_RE.search(urlsplit(r.url).path or ""):
                return
            places = mailbox_items(whole_json(req.post_data_json))
        except Exception:
            return
        if not places:
            return
        if r.status in (401, 403):
            got["refused"] = r.status
            return
        if r.status != 200:
            got["status"] = r.status
            return
        try:
            body = whole_json(intake.json_of(r))
        except Exception as e:
            got["unread"] = type(e).__name__
            return
        batch = body if isinstance(body, list) else [body]
        sent = whole_json(req.post_data_json)
        if isinstance(sent, list) != isinstance(body, list) or places[0] >= len(batch):
            got["unread"] = "batch"
            return
        got["answer"] = batch[places[0]]

    page.on("response", on_response)
    try:
        try:
            if address:
                log.info("opening the mailbox by the page's own link")
                page.goto(address, wait_until="domcontentloaded", timeout=wait_ms)
            else:
                page.reload(wait_until="domcontentloaded", timeout=wait_ms)
        except Exception as e:
            log.info("the mailbox did not load: %s", type(e).__name__)
        waited = 0
        while waited < wait_ms and not any(k in got for k in ("answer", "refused", "status", "unread")):
            # A sign-in page in its place asks for nothing, so the wait ends.
            if looks_signed_out(page):
                break
            page.wait_for_timeout(250)
            waited += 250
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    if "refused" in got or looks_signed_out(page):
        raise SessionExpired("the mailbox answered with a refusal")
    if "answer" not in got:
        if "status" in got:
            raise ListStopped("the mailbox answered with status %s" % got["status"],
                              "the mailbox answered with another status")
        if "unread" in got:
            raise ListStopped("the mailbox answer could not be read",
                              "the mailbox answer could not be read")
        raise ListStopped("the mailbox did not ask for its documents within %d seconds"
                          % (wait_ms // 1000), "the mailbox did not ask for its documents")
    if not on_mailbox(page):
        raise NotThere("the tab left the mailbox")
    box = read_mailbox(got["answer"], host)
    _heard["box"] = box
    return box


def heard(page, fresh: bool = False) -> Mailbox:
    """The mailbox heard in this run, heard again when it is older than
    FRESH_SECONDS, when asked `fresh`, or when none was heard yet."""
    box = _heard.get("box")
    if fresh or box is None or time.monotonic() - box.heard_at > FRESH_SECONDS:
        return hear(page)
    return box


def collect_documents(page, keep=None, config: Optional[dict] = None,
                      none_off_the_mailbox: bool = False, reach: bool = False) -> List[dict]:
    """Every document of the account the mailbox shows that its own row says
    is read, within `keep`, a test of a year, when one is given. Unread
    documents and ones whose row does not say are left out and counted
    (last_counts), and so are another portfolio's. Raises NotThere,
    SessionExpired or ListStopped.

    With none_off_the_mailbox, as Diagnose asks, a tab that is not on the
    mailbox, a security check or any other page, finds nothing rather than
    raising NotThere, since there is no list there to read. A run leaves it
    off and stops there."""
    if none_off_the_mailbox and not on_mailbox(page):
        return []
    box = hear(page, reach=reach)
    out = []
    left_out = 0
    for r in box.rows:
        if r["state"] != READ or r["other_portfolio"]:
            continue
        if keep is not None and not keep(r["date"][:4]):
            left_out += 1
            continue
        out.append({"document_id": r["document_id"], "date": r["date"], "title": r["title"],
                    "account": box.account, "account_ref": box.account_ref})
    _heard["counts"] = dict(box.counts, out_of_scope=left_out, taken=len(out))
    return out


def listed_account() -> str:
    """The account the mailbox heard last answered for, as account_label
    names it, or "" when none was heard."""
    box = _heard.get("box")
    return box.account if box is not None else ""


def listed_account_ref() -> str:
    """The account the mailbox heard last answered for, as account_ref
    names it, or "" when none was heard."""
    box = _heard.get("box")
    return box.account_ref if box is not None else ""


def last_counts() -> dict:
    """What the last mailbox read counted, numbers only."""
    return dict(_heard.get("counts") or {})


# -- a document's file -----------------------------------------------------------

# A document's file asked from inside the mailbox tab, on that tab's own
# host, https, with the tab's own session and no redirect followed.
_FILE_JS = r"""async ([path, host, ms]) => {
  const t = new URL(path, location.href);
  if (t.protocol !== 'https:' || t.hostname !== host || location.hostname !== host) {
    throw new Error('PaperPull refused an address off the mailbox host');
  }
  // With a deadline, the one covers the answer and its whole body.
  const signal = ms ? AbortSignal.timeout(ms) : null;
  const late = {status: 0, timeout: true, redirected: false, ct: '', b64: ''};
  let r, bytes;
  try { r = await fetch(t.href, {credentials: 'include', redirect: 'manual', cache: 'no-store', signal: signal}); }
  catch (e) { if (signal && signal.aborted) return late; throw e; }
  if (r.type === 'opaqueredirect' || (r.status >= 300 && r.status < 400)) {
    return {status: r.status, redirected: true, ct: '', b64: ''};
  }
  const ct = r.headers.get('content-type') || '';
  if (r.status !== 200) {
    try { if (r.body) await r.body.cancel(); } catch (e) {}
    return {status: r.status, redirected: false, ct: ct, b64: ''};
  }
  try { bytes = await ppRead(r); } catch (e) { if (signal && signal.aborted) return late; throw e; }
  let bin = ''; const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
  }
  return {status: r.status, redirected: false, ct: ct, b64: btoa(bin)};
}"""

# What a document's fetch came to, besides its bytes.
SAVED, GONE, STILL_UNREAD, OTHER_ACCOUNT, OFF_HOST, REFUSED, TOO_LARGE, NOT_A_PDF, FAILED = (
    "saved", "gone", "still_unread", "other_account", "off_host", "refused", "too_large",
    "not_a_pdf", "failed")


class Fetched:
    """A fetch's outcome, its bytes, and for a file had the days its row's
    date may be printed as (row_days) and what that date held (date_form)."""

    def __init__(self, outcome: str, data: bytes = b"", days=(), form=None):
        self.outcome = outcome
        self.data = data
        self.days = list(days)
        self.form = dict(form or {})
        # The security a transaction's document is about, when it names one.
        self.isin = ""


def file_address(page, path: str) -> str:
    """A row's fileDownloadPath as an address on the mailbox tab's own host,
    or "" for one that would be anywhere else."""
    try:
        base = page.url or ""
    except Exception:
        return ""
    url = _join(base, path or "") if path else ""
    if not url or not is_safe_url(url) or _host(url) != _host(base):
        return ""
    return url


def _ask_file(page, url: str, wait_ms: int = 0, onward: Callable[[], str] = lambda: "") -> dict:
    """One file asked from inside the tab. Raises SessionExpired on a 401, a
    403 or a redirect, its second argument True for a redirect, which the
    caller weighs against its list heard again, and intake.TooLarge for a
    file over the limit. `wait_ms` is its deadline, 0 for none. After a
    redirect `onward` may give the one address to ask instead, or ""."""
    r = intake.evaluate(page, _FILE_JS, [url, _host(page.url or ""), wait_ms])
    if not isinstance(r, dict):
        return {"status": 0, "b64": ""}
    named = onward() if r.get("redirected") else ""
    if named:
        return _ask_file(page, named, wait_ms)
    if r.get("redirected") or r.get("status") in (401, 403):
        # What was answered, for a failure file's counts, which a caller that
        # only weighs the refusal does not look at.
        _heard["refused_answer"] = r
        raise SessionExpired("Scalable Capital answered %s" % r.get("status"),
                             bool(r.get("redirected")))
    return r


def document_bytes(page, *, document_id: str, date: str, account: str,
                   account_ref: str = "") -> Fetched:
    """One read document's file, asked for only while the mailbox heard in
    this run still lists it under its id, on its date, for its account, and
    says it is read. Raises NotThere, SessionExpired or ListStopped for the
    mailbox, which every later document reads too. The account is compared
    by `account_ref` when the record holds one, and by its label only for a
    record kept before refs were.

    A file refused with a 401, a 403 or a redirect has the mailbox heard
    again (paperpull_core.refused). A session that has ended is refused the
    mailbox too and stops the run. A mailbox that still reads leaves the
    refusal this document's own, and it fails alone."""
    from paperpull_core import refused
    box = heard(page)
    if (box.account_ref != account_ref) if account_ref else (box.account != account):
        return Fetched(OTHER_ACCOUNT)
    row = box.row(document_id)
    if row is None or row["date"] != date or row["other_portfolio"]:
        return Fetched(GONE)
    if row["state"] != READ:
        # Opened nowhere and asked for nothing. Its file may mark it read.
        return Fetched(STILL_UNREAD)
    url = file_address(page, row["path"])
    if not url:
        return Fetched(OFF_HOST)
    try:
        r = _ask_file(page, url)
    except intake.TooLarge:
        return Fetched(TOO_LARGE)
    except SessionExpired:
        refused.list_again(lambda: hear(page).rows, SessionExpired, ListStopped, stops=(NotThere,))
        log.info("a document was refused while the mailbox still reads")
        return Fetched(REFUSED)
    except Exception as e:
        log.info("a document could not be asked for: %s", type(e).__name__)
        return Fetched(FAILED)
    return _pdf_of(r, row.get("days") or [row["date"]], row.get("form"))


def _pdf_of(r: dict, days, form) -> Fetched:
    """What _ask_file answered, as the PDF it holds or why there is none."""
    if r.get("status") != 200 or not r.get("b64"):
        return Fetched(FAILED)
    try:
        data = intake.decode(r["b64"], validate=True)
    except intake.TooLarge:
        return Fetched(TOO_LARGE)
    except ValueError:
        return Fetched(FAILED)
    if not data.startswith(b"%PDF-"):
        return Fetched(NOT_A_PDF)
    return Fetched(SAVED, data, days=days, form=form)


# -- what a document says ----------------------------------------------------------

GERMAN_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
                 "September", "Oktober", "November", "Dezember")
# A month written short in a German letter, each with and without its point.
GERMAN_SHORT = (("Jan",), ("Feb", "Febr"), ("Mär", "Mrz"), ("Apr",), ("Mai",),
                ("Jun",), ("Jul",), ("Aug",), ("Sep", "Sept"), ("Okt",), ("Nov",), ("Dez",))
# An account kept in English may be written to in English. Named months
# only, never 03/04/2031, which reads as two days.
ENGLISH_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
                  "September", "October", "November", "December")


def date_forms(iso: str) -> list:
    """The ways a German document prints one day, day first, lowercased."""
    try:
        day = datetime.strptime(iso, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return []
    month = GERMAN_MONTHS[day.month - 1]
    out = ["%02d.%02d.%04d" % (day.day, day.month, day.year),
           "%d.%d.%04d" % (day.day, day.month, day.year),
           "%02d.%02d.%02d" % (day.day, day.month, day.year % 100),
           day.isoformat(),
           "%d. %s %04d" % (day.day, month, day.year),
           "%02d. %s %04d" % (day.day, month, day.year)]
    if "ä" in month:
        out += [v.replace("ä", "ae") for v in out[4:6]]
    # A month written short, "4. Mär. 2031" or "04. Mrz 2031".
    for short in GERMAN_SHORT[day.month - 1]:
        for dot in (".", ""):
            out += ["%d. %s%s %04d" % (day.day, short, dot, day.year),
                    "%02d. %s%s %04d" % (day.day, short, dot, day.year)]
    # English, day first or month first, the month whole or short.
    english = ENGLISH_MONTHS[day.month - 1]
    for name in dict.fromkeys((english, english[:3])):
        out += ["%d %s %04d" % (day.day, name, day.year),
                "%02d %s %04d" % (day.day, name, day.year),
                "%s %d, %04d" % (name, day.day, day.year),
                "%s %02d, %04d" % (name, day.day, day.year)]
    return list(dict.fromkeys(v.lower() for v in out))


SHOWS_ITS_DAY, NOT_ITS_DAY, UNREADABLE = "shows_its_day", "not_its_day", "unreadable"
# A transaction's document that names another security (names_another_security).
NOT_ITS_SECURITY = "not_its_security"
# What only a transaction's document comes to. Its answer was not read, or
# its day is outside the dates asked for.
NOT_READ, OUT_OF_DATES = "not_read", "out_of_dates"

# A comma or point between a letter and a digit, as a letter's "München,
# 15.02.2026" reads when its text comes out of the PDF without the space.
# A date with a comma or point right before it is never taken as a date of
# its own (core identity.on_its_own), which keeps "1.23" out of "31.23", so
# the point or comma is set apart from the digit here, and only after a
# letter. "1,03.03.2031" stays a longer number.
_GLUED_AFTER_A_WORD = re.compile(r"(?<=[^\W\d_])([,.])(?=\d)")


def _text_of(data: bytes) -> Optional[str]:
    """A PDF's text, lowercased with a word's comma or point set apart from
    a digit after it, or None when too little of it can be read."""
    from paperpull_core import identity, pdf_reader
    from paperpull_core.characters import whole_characters
    try:
        text = whole_characters("\n".join(pdf_reader.page_texts(data, 5)))
    except Exception:
        return None
    low = (text or "").lower()
    if len(low.strip()) < identity.MIN_TEXT:
        return None
    return _GLUED_AFTER_A_WORD.sub(r"\1 ", low)


def _prints(low: str, iso: str) -> bool:
    from paperpull_core import identity
    return any(identity.on_its_own(v, low) for v in date_forms(iso))


def check_day(data: bytes, iso: str, also=()) -> str:
    """Whether the PDF prints the row's own day, `iso`, or one of the `also`
    days its row's moment may be printed as (row_days), as a date of its own
    and never month first. UNREADABLE for a PDF with too little text to
    tell."""
    low = _text_of(data)
    if low is None:
        return UNREADABLE
    if any(_prints(low, day) for day in dict.fromkeys([iso, *also])):
        return SHOWS_ITS_DAY
    return NOT_ITS_DAY


def day_report(data: bytes, iso: str, form=None) -> dict:
    """For the failure file of a document in Manual Review, yes or no only.
    Whether its text was read, whether it prints the day before or after
    its row's, and what the row's date held. Never a date or a word."""
    out = {"text_read": False, "prints_day_before": False, "prints_day_after": False}
    out.update(form or {})
    low = _text_of(data)
    try:
        day = datetime.strptime(iso, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return out
    if low is None:
        return out
    out["text_read"] = True
    out["prints_day_before"] = _prints(low, (day - timedelta(days=1)).isoformat())
    out["prints_day_after"] = _prints(low, (day + timedelta(days=1)).isoformat())
    return out


# -- the transactions of one portfolio (Transaktionen) ---------------------------

# Trade confirmations are in Scalable's Transaktionen view only, never in the
# mailbox (#170). This part runs only when read_trade_confirmations is on.
#
# What is known, from MelleD's recording of 2026-12-12 and the two questions
# he copied from the Network tab the same day. Each portfolio has a page of
# its own, whose path ends in /transactions and whose address carries
# ?portfolioId=. The page asks one address on its own host, a path ending in
# api/data, with the same batches as the mailbox's. moreTransactions answers
# data.account.brokerPortfolio.moreTransactions, a page of at most 50 rows
# with a total and the next page's cursor, null on the last. Its question
# carries type, status and searchTerm, the filters, all empty on a list that
# is not filtered. A row holds its id, its status and lastEventDateTime, and
# a cash movement is a row like any other, with a document or without one.
# getTransactionDetails answers one transaction, by the id it is asked with,
# with documents {id, url, label} and isPending. The page sends it when the
# pointer passes over a row. 366 rows scrolled by made it send 11, so
# scrolling alone never shows every transaction's documents.
#
# Why this asks, where the mailbox part only listens. A row on the page
# carries nothing known to say which transaction it is, the page keeps an
# answer and does not ask twice, and it draws rows as it is scrolled, so
# passing the pointer over every row could miss one and never know it. The
# same read-only question asked from inside the page, for one transaction id
# off the list, is answered for that id or not at all. So the list's first
# page is heard as the page loads, the rest is asked with the page's own
# question and the next cursor, and each transaction's documents are asked
# for by its id. Portland General's, Ziply's and Uber's apps ask the same
# way. The pointer is passed over a few rows once, pressing nothing, to
# hear the page's own details question, and that one is asked when it was
# heard. DETAILS_QUESTION, a shorter one written here, is asked otherwise.
# Nothing but these two questions can be sent (is_read_question).
TRANSACTIONS_PATH_RE = re.compile(r"/transactions/?$")
DATA_PATH_RE = re.compile(r"/(?:api/data|graphql)/?$")
LIST_OPERATION = "moreTransactions"
DETAILS_OPERATION = "getTransactionDetails"
# A details answer gives "./api/download?id=...", as MelleD's read (#170), and
# the browser's download history showed a file name after it.
DOWNLOAD_PATH = "/broker/api/download"
DOWNLOAD_PREFIX = DOWNLOAD_PATH + "/"
# Which list a document came from, in this install's own records.
TRADES = "transactions"
# How long the page may go on loading once its list came, so that a second
# list question, a filtered one beside the whole one say, is heard too.
LIST_SETTLE_MS = 1500
# How long the pointer rests at each place it passes over the rows.
HOVER_MS = 200
# The most pages a list may have before the run stops.
LIST_PAGES_MAX = 1000
# Transactions not read one after another before the run asks about no more.
UNREAD_IN_A_ROW = 3

DETAILS_QUESTION = """query getTransactionDetails($personId: ID!, $transactionId: ID!, $portfolioId: ID!) {
  account(id: $personId) {
    id
    brokerPortfolio(id: $portfolioId) {
      id
      transactionDetails(id: $transactionId) {
        id
        isPending
        isCancellation
        lastEventDateTime
        documents { id url label }
        security { isin }
        ... on BrokerSecurityTransaction { securityTransactionHistory: transactionHistory { timestamp } }
        ... on BrokerCashTransaction { cashTransactionHistory: transactionHistory { timestamp } }
      }
    }
  }
}"""

# Only the two questions, each a single query under its own name.
_OPERATIONS_RE = re.compile(r"(?:^|\})\s*(query|mutation|subscription)\b")


def _top_fields(text: str) -> set:
    """The fields a GraphQL text's first selection asks for, without what is
    inside them, their arguments or the variables."""
    text = re.sub(r'"(?:[^"\\]|\\.)*"|#[^\n]*', " ", text)
    depth = inside = 0
    top = []
    for c in text:
        if c in "()":
            inside += 1 if c == "(" else -1
        elif inside:
            continue
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if not depth:
                break
        elif depth == 1:
            top.append(c)
            continue
        top.append(" ")
    return set(re.findall(r"[^\s,]+", "".join(top)))


def is_read_question(text, name: str) -> bool:
    """Whether a GraphQL text is one query under this name, the list's or a
    transaction's details, holds no mutation or subscription, and asks for
    nothing beside the account at its top, as both pasted questions do."""
    if name not in (LIST_OPERATION, DETAILS_OPERATION) or not isinstance(text, str):
        return False
    text = text.strip()
    return (re.match(r"query\s+%s\s*[({]" % name, text) is not None
            and _OPERATIONS_RE.findall(text) == ["query"]
            and not re.search(r"\b(?:mutation|subscription)\b", text, re.I)
            and {"account"} <= _top_fields(text) <= {"account", "__typename"})


def portfolio_in(url: str) -> str:
    """The one portfolioId an address carries, or ""."""
    try:
        values = parse_qs(urlsplit(url or "").query).get("portfolioId") or []
    except ValueError:
        return ""
    value = values[0].strip() if len(values) == 1 else ""
    return value if 0 < len(value) <= 200 else ""


def on_transactions(page) -> bool:
    """Whether the tab is on one portfolio's Transaktionen page, by its
    address."""
    try:
        url = page.url or ""
        return (is_safe_url(url) and bool(TRANSACTIONS_PATH_RE.search(urlsplit(url).path or ""))
                and bool(portfolio_in(url)))
    except Exception:
        return False


def portfolio_label(portfolio_id: str) -> str:
    """How a portfolio is named in this install's own records and an account
    folder, by the last four letters or digits of its id."""
    tail = re.sub(r"[^0-9A-Za-z]", "", portfolio_id or "")[-4:]
    return "Portfolio %s" % tail if tail else ""


def portfolio_ref(portfolio_id: str) -> str:
    """Which portfolio a document is of, by the whole id, as a hash."""
    if not portfolio_id:
        return ""
    return hashlib.sha256(("portfolio/" + portfolio_id).encode("utf-8")).hexdigest()[:16]


def listed_portfolio(page) -> tuple:
    """The label and the ref of the portfolio the tab shows."""
    ident = portfolio_in(page.url or "") if on_transactions(page) else ""
    return portfolio_label(ident), portfolio_ref(ident)


class Trades:
    """What hear_trades took from the page: the list's question, where and
    with which headers the page asks, and the first page of rows. Kept in
    memory for one run, and never written down or said."""

    def __init__(self, host, portfolio, url, headers, item, answer):
        self.host = host
        self.portfolio = portfolio
        self.url = url
        self.headers = headers
        self.item = item
        self.person = item["variables"]["personId"]
        self.first = answer


def _tally() -> dict:
    """The counts of this run's transactions, numbers and yes or no only."""
    return _heard.setdefault("tally", {})


def _count(name: str, by: int = 1) -> None:
    tally = _tally()
    tally[name] = tally.get(name, 0) + by


def trade_counts() -> dict:
    """What the transactions read in this run came to, in fixed words, counts
    and the folders of one address, for the run's output and a failure file. In parts, since a
    failure file takes twenty names at a level."""
    tally = _tally()
    parts = {"list": {}, "details": {}, "files": {}, "answers": {}, "headers": {}}
    for key in sorted(tally):
        part, _, name = key.partition(".")
        if part in parts and name:
            parts[part][name] = tally[key]
    return parts


def _filters(item: dict) -> dict:
    """What the list's question asks for besides every transaction, by which
    of its fields. MelleD's question of an unfiltered list holds type and
    status, both [], searchTerm "", the page size, the cursor and
    includeReinvestmentSubtypes true. A field this app does not know that
    holds nothing filters nothing, and any other may be a date range."""
    variables = item.get("variables") if isinstance(item.get("variables"), dict) else {}
    asked = variables.get("input") if isinstance(variables.get("input"), dict) else {}
    known = {"pageSize", "type", "status", "searchTerm", "cursor", "includeReinvestmentSubtypes"}
    others = [v for k, v in asked.items() if k not in known]
    others += [v for k, v in variables.items() if k not in ("personId", "portfolioId", "input")]
    out = {"type": bool(asked.get("type")), "status": bool(asked.get("status")),
           "search": bool(asked.get("searchTerm")),
           "subtypes": asked.get("includeReinvestmentSubtypes", True) is not True,
           "other": sum(1 for v in others if v not in (None, "", [], {}, False))}
    return {k: v for k, v in out.items() if v}


def _portfolio_answer(item, portfolio: str, person: str, inner: str) -> dict:
    """What `inner` holds in one answer, bound to the account and the
    portfolio it was asked for, or ListStopped."""
    part = "list." if inner == LIST_OPERATION else "details."
    if not isinstance(item, dict) or item.get("errors"):
        _count(part + "answered_with_errors")
        raise ListStopped("the Transaktionen page's question was answered with an error",
                          "the transactions answered with an error")
    data = item.get("data")
    account = data.get("account") if isinstance(data, dict) else None
    held = account.get("brokerPortfolio") if isinstance(account, dict) else None
    found = held.get(inner) if isinstance(held, dict) else None
    if not isinstance(found, dict):
        _count(part + "unknown_shape")
        raise ListStopped("an answer of the Transaktionen page was not in the shape this app knows",
                          "a transactions answer was not in a known shape")
    if account.get("id") != person or held.get("id") != portfolio:
        _count(part + "of_another_account" if account.get("id") != person
               else part + "of_another_portfolio")
        raise ListStopped("an answer of the Transaktionen page was for another account or portfolio",
                          "a transactions answer was for another portfolio")
    return found


def read_list_page(item, portfolio: str, person: str) -> dict:
    """One page of the list, {rows, total, cursor, bad}. A row is {id, date,
    stamp, print}, its print a hash of what a change of it would change. A
    row with no id or no day this app reads is counted in `bad` and is never
    asked about. ListStopped for an answer that is no page of the list."""
    more = _portfolio_answer(item, portfolio, person, LIST_OPERATION)
    total, listed, cursor = more.get("total"), more.get("transactions"), more.get("cursor")
    if (isinstance(total, bool) or not isinstance(total, int) or not isinstance(listed, list)
            or "cursor" not in more or not (cursor is None or isinstance(cursor, str))):
        raise ListStopped("a page of transactions held no list, no total or no cursor",
                          "a page of transactions was not in a known shape")
    rows, bad = [], 0
    for t in listed:
        ident = t.get("id") if isinstance(t, dict) else None
        day = parse_date(t.get("lastEventDateTime")) if isinstance(t, dict) else ""
        if not isinstance(ident, str) or not ident.strip() or not day:
            bad += 1
            stamp = t.get("lastEventDateTime") if isinstance(t, dict) else None
            _count("list.without_date" if not stamp else "list.date_is_a_number"
                   if isinstance(stamp, int) or str(stamp).isdigit()
                   else "list.date_unknown_form" if not day else "list.without_id")
            continue
        marks = json.dumps([t.get("status"), t.get("lastEventDateTime"), t.get("isCancellation")],
                           default=str)
        rows.append({"id": ident, "date": day, "stamp": t["lastEventDateTime"],
                     "print": hashlib.sha256(marks.encode("utf-8", "replace")).hexdigest()[:16]})
    return {"rows": rows, "total": total, "cursor": cursor or None, "bad": bad}


# The only request headers taken from the page's own question, each with the
# word a failure file has for it. The values live in memory for the run, go
# to the tab's own host alone, and are never written down or logged.
_CARRIED_HEADERS = {"authorization": "authorization", "content-type": "content_type",
                    "accept": "accept", "apollographql-client-name": "client_name",
                    "apollographql-client-version": "client_version"}
# What the browser itself adds, so that only the page's own are counted.
_BROWSERS_OWN = ("cookie", "host", "content-length", "connection", "accept-encoding",
                 "accept-language", "user-agent", "referer", "origin", "pragma",
                 "cache-control", "priority", "dnt")


def _carried(headers: dict) -> dict:
    """The named headers of the page's own question, the only ones a question
    of ours takes from it. Playwright leaves cookies out of these."""
    return {k.lower(): v for k, v in (headers or {}).items()
            if k.lower() in _CARRIED_HEADERS and v}


def _tally_headers(headers: dict) -> None:
    """Which of the named headers the page sent, as yes or no, and how many
    others of its own, which are left out, so a refused question can be
    understood from the failure file."""
    names = {k.lower() for k in headers or {}}
    for name, word in _CARRIED_HEADERS.items():
        _tally()["headers." + word] = name in names
    _tally()["headers.others"] = sum(
        1 for n in names if n not in _CARRIED_HEADERS and n not in _BROWSERS_OWN
        and not n.startswith((":", "sec-")))


def _sent_items(request) -> list:
    sent = whole_json(request.post_data_json)
    return sent if isinstance(sent, list) else [sent]


class _Guard:
    """Every redirect of a page the tab loads, looked at before it is
    followed. A route sees only the first address of a chain, so this pauses
    the answer itself, in the browser. A redirect of the tab's own page that
    leads to a sign-in page or off the tab's host is failed, never followed."""

    def __init__(self, page, host: str):
        self.page, self.host = page, host
        self.sign_in = self.elsewhere = False
        self.session = None
        self.waiting = False

    def _loading(self, request):
        """Note a load of the tab's own page that has no answer yet."""
        try:
            if request.is_navigation_request() and request.frame == self.page.main_frame:
                self.waiting = True
        except Exception:
            self.waiting = True

    def _loaded(self, response):
        try:
            request = response.request
            if (request.is_navigation_request() and request.frame == self.page.main_frame
                    and not 300 <= response.status < 400):
                self.waiting = False
        except Exception:
            pass

    def __enter__(self):
        try:
            self.page.on("request", self._loading)
            self.page.on("response", self._loaded)
            self.session = self.page.context.new_cdp_session(self.page)
            self.frame = self.session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
            self.session.on("Fetch.requestPaused", self._paused)
            self.session.send("Fetch.enable", {"patterns": [
                {"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"}]})
        except Exception as e:
            log.info("the tab could not be guarded: %s", type(e).__name__)
            self.__exit__()
            raise ListStopped("the tab's redirects could not be watched",
                              "the redirects of the tab could not be checked") from None
        return self

    def _allowed(self, event: dict) -> bool:
        status = event.get("responseStatusCode")
        if event.get("frameId") != self.frame or not (
                isinstance(status, int) and 300 <= status < 400):
            return True
        onward = redirects.leads_to((event.get("request") or {}).get("url") or "",
                                    event.get("responseHeaders"))
        if any(m in onward.lower() for m in LOGIN_URL_MARKERS):
            self.sign_in = True
            return False
        if not onward or not is_safe_url(onward) or _host(onward) != self.host:
            self.elsewhere = True
            return False
        return True

    def _paused(self, event):
        try:
            allowed = self._allowed(event or {})
        except Exception:
            self.elsewhere, allowed = True, False
        ident = (event or {}).get("requestId")
        try:
            if allowed:
                self.session.send("Fetch.continueRequest", {"requestId": ident})
            else:
                self.session.send("Fetch.failRequest", {"requestId": ident,
                                                        "errorReason": "BlockedByClient"})
        except Exception as e:
            log.info("a page load could not be answered: %s", type(e).__name__)

    def __exit__(self, *_exc):
        closes = [lambda: self.page.remove_listener("request", self._loading),
                  lambda: self.page.remove_listener("response", self._loaded)]
        if self.session is not None:
            closes += [lambda: self.session.send("Fetch.disable"), self.session.detach]
            if self.waiting:
                # A load still unanswered is ended while it is held, so a late
                # redirect is never followed once the guard is gone.
                closes.insert(0, lambda: self.session.send("Page.stopLoading"))
        for close in closes:
            try:
                close()
            except Exception:
                pass


def _watch(page) -> None:
    """Note, for the rest of the run, any 429 the tab's own host answers,
    to a question of ours or of the page's own."""
    if _heard.get("watched") is page:
        return
    host = _host(page.url or "")

    def on_response(r):
        if r.status == 429 and _host(r.url or "") == host:
            _heard["slow_down"] = True

    page.on("response", on_response)
    _heard["watched"] = page


def _stop_if_slowed(part: str) -> None:
    if _heard.get("slow_down"):
        _count(part + "too_many_requests")
        raise TooMany(TOO_MANY, "the site answered too many requests")


def hear_trades(page, wait_ms: Optional[int] = None) -> Trades:
    """Reload the person's Transaktionen tab and hear its own list question
    and the first page of its answer. Nothing is pressed, and the tab is
    never taken to another page. Raises NotThere, SessionExpired or
    ListStopped, the last for a list the page filters too."""
    wait_ms = HEAR_MS if wait_ms is None else wait_ms
    if looks_signed_out(page):
        raise SessionExpired("the tab shows a sign-in page")
    if not on_transactions(page):
        raise NotThere("the tab is not on a portfolio's Transaktionen page")
    host, portfolio = _host(page.url), portfolio_in(page.url)
    _watch(page)
    lists, got = [], {}

    def on_response(r):
        try:
            req = r.request
            if (req.method != "POST" or not is_safe_url(r.url or "") or _host(r.url) != host
                    or not DATA_PATH_RE.search(urlsplit(r.url).path or "")):
                return
            items = _sent_items(req)
        except Exception:
            return
        for i, item in enumerate(items):
            if not isinstance(item, dict) or not isinstance(item.get("variables"), dict):
                continue
            variables = item["variables"]
            name = item.get("operationName")
            if variables.get("portfolioId") != portfolio:
                continue
            if (name == DETAILS_OPERATION and r.status == 200
                    and is_read_question(item.get("query"), name)):
                _heard["details_question"] = item["query"]
            if name != LIST_OPERATION:
                continue
            asked = variables.get("input")
            if not isinstance(asked, dict) or asked.get("cursor"):
                # A later page of the list, which this app asks for itself.
                _count("list.later_pages_heard")
                continue
            if r.status in (401, 403):
                got["refused"] = True
                return
            if r.status != 200:
                # No answer, so never taken for a list that still reads.
                got["unread"] = True
                _tally()["list.last_status"] = r.status
                return
            try:
                body = whole_json(intake.json_of(r))
                answers = body if isinstance(body, list) else [body]
                if len(answers) != len(items):
                    raise ValueError("batch")
                lists.append((item, answers[i], r.url, _carried(req.headers)))
                _tally_headers(req.headers)
            except Exception:
                got["unread"] = True

    page.on("response", on_response)
    try:
        with _Guard(page, host) as guard:
            try:
                page.reload(wait_until="domcontentloaded", timeout=wait_ms)
            except Exception as e:
                log.info("the transactions did not load: %s", type(e).__name__)
            waited = 0
            while waited < wait_ms and not lists and not (
                    got or _heard.get("slow_down") or guard.sign_in or guard.elsewhere or looks_signed_out(page)):
                page.wait_for_timeout(250)
                waited += 250
            if lists:
                page.wait_for_timeout(LIST_SETTLE_MS)
                if not (_heard.get("details_question") or _heard.get("slow_down")):
                    _pass_over_rows(page)
        signed_out = guard.sign_in or got.get("refused")
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    _stop_if_slowed("list.")
    if guard.elsewhere:
        raise ListStopped("the Transaktionen page was sent on to another address, which was not followed",
                          "the transactions page was redirected to another address")
    if signed_out or looks_signed_out(page):
        raise SessionExpired("the Transaktionen page answered with a refusal")
    if not on_transactions(page) or portfolio_in(page.url) != portfolio:
        raise NotThere("the tab left the portfolio's Transaktionen page")
    if not lists:
        if got.get("unread"):
            raise ListStopped("the list of transactions could not be read",
                              "the list of transactions could not be read")
        raise ListStopped("the page did not ask for its list of transactions within %d seconds"
                          % (wait_ms // 1000), "the page did not ask for its transactions")
    whole = [x for x in lists if not _filters(x[0])]
    if not whole:
        for field, value in _filters(lists[0][0]).items():
            _tally()["list.filter_" + field] = value
        raise ListStopped("the page asked for a filtered list. Clear every filter and the search "
                          "on it, then run this again", "the list of transactions is filtered")
    item, answer, url, headers = max(whole, key=lambda x: _page_size(x[0]))
    if (not is_read_question(item.get("query"), LIST_OPERATION)
            or not isinstance(item["variables"].get("personId"), str)
            or not item["variables"]["personId"]):
        raise ListStopped("the page's own list question was not one this app knows",
                          "the list question was not in a known shape")
    trades = Trades(host, portfolio, url, headers, item, answer)
    _tally()["details.question_from_page"] = bool(_heard.get("details_question"))
    _heard["trades"] = trades
    return trades


def _page_size(item: dict) -> int:
    size = item["variables"]["input"].get("pageSize")
    return size if isinstance(size, int) and not isinstance(size, bool) else 0


def _pass_over_rows(page) -> None:
    """Move the pointer down the middle of the page, pressing nothing, until
    the page has asked for a transaction's details of its own or the foot of
    the window is reached. Finding none is no failure."""
    try:
        wide, high = page.evaluate("() => [window.innerWidth, window.innerHeight]")
        for tenths in range(3, 10):
            page.mouse.move(wide / 2, high * tenths / 10)
            page.wait_for_timeout(HOVER_MS)
            if _heard.get("details_question") or _heard.get("slow_down"):
                return
    except Exception as e:
        log.info("the pointer could not be moved: %s", type(e).__name__)


# One of the two questions, asked from inside the tab at the address the page
# asks its own, on the tab's own host, with no redirect followed.
_ASK_JS = r"""async ([url, host, headers, body, ms]) => {
  const t = new URL(url);
  if (t.protocol !== 'https:' || t.hostname !== host || location.hostname !== host) {
    throw new Error('PaperPull refused an address off the page host');
  }
  // The one deadline covers the answer and its whole body.
  const signal = AbortSignal.timeout(ms);
  let r;
  try {
    r = await fetch(t.href, {method: 'POST', credentials: 'include', redirect: 'manual', signal: signal,
      headers: Object.assign({'content-type': 'application/json'}, headers), body: JSON.stringify(body)});
  } catch (e) { if (signal.aborted) return {status: 0, timeout: true}; throw e; }
  if (r.type === 'opaqueredirect' || r.redirected) return {status: 0, redirected: true};
  let data = null;
  if (r.status === 200) {
    try { data = await ppJson(r); } catch (e) {
      if (signal.aborted) return {status: 0, timeout: true};
      if (ppRefused(e)) throw e;
    }
  }
  return {status: r.status, redirected: false, data: data};
}"""


def _here(page, portfolio: str) -> None:
    """NotThere or SessionExpired unless the tab still shows the portfolio."""
    if looks_signed_out(page):
        raise SessionExpired("the tab shows a sign-in page")
    if not on_transactions(page) or portfolio_in(page.url) != portfolio:
        raise NotThere("the tab left the portfolio's Transaktionen page")


def _ask(page, trades: Trades, name: str, query: str, variables: dict):
    """One question's answer item. Raises SessionExpired on a 401, a 403 or a
    redirect, which the caller weighs against the list heard again, and
    ListStopped for anything else that is no answer."""
    _here(page, trades.portfolio)
    if not is_read_question(query, name):
        raise ListStopped("a question that is not a known read was not sent",
                          "a question that is not a known read was not sent")
    part = "list." if name == LIST_OPERATION else "details."
    _stop_if_slowed(part)
    body = [{"operationName": name, "variables": variables, "query": query}]
    try:
        r = intake.evaluate(page, _ASK_JS, [trades.url, trades.host, trades.headers, body, ASK_MS])
    except Exception as e:
        _here(page, trades.portfolio)
        _count(part + "no_answer")
        raise ListStopped("a question about the transactions got no answer (%s)" % type(e).__name__,
                          "a question about the transactions got no answer") from None
    r = r if isinstance(r, dict) else {}
    status = r.get("status")
    if r.get("timeout"):
        _count(part + "timeout")
        raise ListStopped("a question about the transactions got no answer in time",
                          "a question about the transactions got no answer in time")
    if r.get("redirected") or status in (401, 403):
        _count(part + ("redirected" if r.get("redirected") else "refused"))
        raise SessionExpired("Scalable Capital answered %s" % status)
    if status == 429:
        _heard["slow_down"] = True
        _stop_if_slowed(part)
    if status != 200:
        _count(part + "other_status")
        _tally()[part + "last_status"] = status if isinstance(status, int) else 0
        raise ListStopped("a question about the transactions was answered with status %s" % status,
                          "a question about the transactions was answered with another status")
    data = r.get("data")
    if not isinstance(data, list) or len(data) != 1:
        _count(part + "unknown_shape")
        raise ListStopped("a question about the transactions was answered in a shape this app does "
                          "not know", "a transactions answer was not in a known shape")
    return data[0]


TOO_MANY = "Scalable Capital asked for fewer requests"


class TooMany(ListStopped):
    """The site answered a question with 429. The run stops at the first."""


class FilesTooMany(RuntimeError):
    """The site answered a document's file with 429. The run stops at the
    first, and the list it read stays read."""

    reason = "the site answered too many requests"


class NotHeardAgain(ListStopped):
    """The list, heard again after a refusal, was not read. It says nothing
    of the one transaction or document that was refused, and every later one
    would meet the same, so the run stops."""


def _hear_again(page) -> list:
    """The first page of the list, heard again after a refusal, as rows that
    were really read from an answer of the known shape. That alone shows the
    session still holds. Not asked for once a request to slow down was heard."""
    _stop_if_slowed("list.")
    try:
        trades = hear_trades(page)
        return read_list_page(trades.first, trades.portfolio, trades.person)["rows"]
    except TooMany:
        raise
    except ListStopped as e:
        raise NotHeardAgain(str(e), e.reason) from None


def _ask_weighed(page, name: str, query: str, variables: dict):
    """_ask, and after a refusal once more with the page's list heard again,
    since a long run can outlive what the page signed its questions with. A
    session that has ended is refused the list too and stops the run."""
    from paperpull_core import refused
    trades = _heard.get("trades") or hear_trades(page)
    try:
        return _ask(page, trades, name, query, variables)
    except SessionExpired:
        _here(page, trades.portfolio)
        refused.list_again(lambda: _hear_again(page), SessionExpired, NotHeardAgain,
                           stops=(NotThere, TooMany))
    try:
        return _ask(page, _heard["trades"], name, query, variables)
    except SessionExpired:
        _here(page, trades.portfolio)
        raise ListStopped("a question about the transactions was refused while the list still reads",
                          "a question about the transactions was refused") from None


def list_trades(page, pause: Callable[[], None] = lambda: None) -> tuple:
    """Every row of the portfolio's list, newest first, and whether the list
    is whole. The first page is heard as the tab reloads (hear_trades) and
    each later one is asked with the page's own question, only its cursor
    changed, `pause` called before each. Whole means it ended with no cursor,
    every row was read and the totals agree. MelleD's list gives the number of
    rows on each page as its total and not that of the whole list (#170), so
    either meaning is taken, as long as every page keeps to it. A row listed
    twice may have pushed another off its page, so it leaves the list not
    whole whatever the totals say. Raises
    NotThere, SessionExpired or ListStopped."""
    trades = hear_trades(page)
    person, portfolio = trades.person, trades.portfolio
    one = read_list_page(trades.first, portfolio, person)
    total, rows, seen, cursors = one["total"], [], {}, set()
    bad = twice = again = 0
    pages, moved, by_page = 0, False, True
    while True:
        pages += 1
        bad += one["bad"]
        by_page = by_page and one["total"] == len(one["rows"]) + one["bad"]
        moved = moved or one["total"] != total
        fresh = 0
        for r in one["rows"]:
            if r["id"] not in seen:
                seen[r["id"]] = r
                rows.append(r)
                fresh += 1
            else:
                again += 1
                twice += seen[r["id"]]["date"] != r["date"]
        cursor = one["cursor"]
        if cursor is None:
            break
        if cursor in cursors or not (fresh or one["bad"]) or pages >= LIST_PAGES_MAX:
            _tally().update({"list.pages": pages, "list.rows": len(rows)})
            raise ListStopped("the list of transactions went round instead of ending",
                              "the list of transactions did not end")
        cursors.add(cursor)
        pause()
        variables = copy.deepcopy(trades.item["variables"])
        variables["input"]["cursor"] = cursor
        one = read_list_page(_ask_weighed(page, LIST_OPERATION, trades.item["query"], variables),
                             portfolio, person)
    if bad and not rows:
        raise ListStopped("no transaction on the list had an id and a date this app reads",
                          "no transaction had a date this app reads")
    whole = not bad and not again and (by_page or (not moved and len(rows) == total))
    _tally().update({"list.pages": pages, "list.rows": len(rows), "list.total": total,
                     "list.without_id_or_date": bad, "list.listed_twice": twice, "list.listed_again": again,
                     "list.total_changed": moved, "list.total_is_of_each_page": by_page,
                     "list.whole": whole})
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows, whole


def trades_look(page) -> dict:
    """What Diagnose says of a Transaktionen page, its first page heard as a
    run hears it, in counts. Nothing is asked."""
    trades = hear_trades(page)
    one = read_list_page(trades.first, trades.portfolio, trades.person)
    _tally().update({"list.rows": len(one["rows"]), "list.total": one["total"],
                     "list.without_id_or_date": one["bad"], "list.has_next": bool(one["cursor"])})
    return trade_counts()


def _document_url(url: str, tab_url: str) -> str:
    """A document's address against the tab's. The tab's path may end in a
    slash (TRANSACTIONS_PATH_RE) that a relative address does not count, so
    one that leads nowhere known with it is read without it."""
    full = _join(tab_url or "", url.strip())
    try:
        at = urlsplit(tab_url or "")
        if at.path.endswith("/") and not urlsplit(full).path.startswith(DOWNLOAD_PATH):
            return _join(urlunsplit((at.scheme, at.netloc, at.path.rstrip("/"), "", "")), url.strip())
    except ValueError:
        return ""
    return full


def download_path(url, tab_url: str) -> tuple:
    """A document's address as (path and query on the tab's own host, ""),
    or ("", why not) in a word of ours. Only https, the tab's own host and
    /broker/api/download with an id, or a path under it."""
    if not isinstance(url, str) or not url.strip():
        return "", "missing"
    full = _document_url(url, tab_url)
    try:
        parts = urlsplit(full)
    except ValueError:
        return "", "unknown"
    if not full or not is_safe_url(full) or _host(full) != _host(tab_url or ""):
        return "", "other_host"
    path = parts.path or ""
    if path == DOWNLOAD_PATH:
        # With no file name, the id is all that says which document.
        return (path + "?" + parts.query, "") if parse_qs(parts.query).get("id") else ("", "without_id")
    if (not path.startswith(DOWNLOAD_PREFIX) or len(path) <= len(DOWNLOAD_PREFIX)
            or re.search(r"(?:^|/)\.{1,2}(?:/|$)|\\|%2e|%2f|%5c|%00", path, re.I)):
        return "", "other_path"
    return path + ("?" + parts.query if parts.query else ""), ""


def _folders_of(url: str) -> list:
    """An address's path part by part, the one thing a repair needs. A part
    on the core's word list as itself, and "other" for any that is not."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    shapes = [p for p in path_shape(url).split("/") if p]
    return [s if s == p and s.isalpha() and s.islower() else "other"
            for s, p in zip(shapes, parts)]


def read_details(item, ident: str, portfolio: str, person: str, tab_url: str) -> dict:
    """One transaction's answer, bound to the id it was asked with, or
    ListStopped. {pending, documents, date, days, isin, whole}. `days` holds every
    day its history and its last event say, which its PDF may print, and
    `whole` is False when a document had no id, no address or one that is
    not on the site's own download path, each left out and counted."""
    found = _portfolio_answer(item, portfolio, person, "transactionDetails")
    if found.get("id") != ident:
        _count("details.of_another_transaction")
        raise ListStopped("an answer was for another transaction than the one asked about",
                          "a details answer was for another transaction")
    listed, pending = found.get("documents"), found.get("isPending")
    if not isinstance(listed, list) or not isinstance(pending, bool):
        _count("details.without_document_list" if not isinstance(listed, list)
               else "details.pending_not_said")
        raise ListStopped("a transaction's answer did not say its documents or whether it is pending",
                          "a details answer was not in a known shape")
    documents, whole = [], True
    for d in listed:
        doc_id = d.get("id") if isinstance(d, dict) else None
        if (not isinstance(doc_id, str) or not doc_id.strip()
                or doc_id in [x["id"] for x in documents]):
            whole = False
            _count("details.documents_without_id")
            continue
        path, why = download_path(d.get("url"), tab_url)
        if why:
            whole = False
            _count("details.address_" + why)
            if why == "other_path":
                _tally().setdefault("details.address_path",
                                    _folders_of(_document_url(d["url"], tab_url)))
            continue
        label = d.get("label")
        documents.append({"id": doc_id, "path": path,
                          "label": label if isinstance(label, str) else ""})
    days = row_days(found.get("lastEventDateTime"))
    for key, value in found.items():
        if key.lower().endswith("transactionhistory") and isinstance(value, list):
            for step in value[:50]:
                days += row_days(step.get("timestamp")) if isinstance(step, dict) else []
    security = found.get("security")
    isin = security.get("isin") if isinstance(security, dict) else ""
    return {"pending": pending, "documents": documents, "whole": whole,
            "cancelled": found.get("isCancellation") is True,
            "date": parse_date(found.get("lastEventDateTime")),
            "days": list(dict.fromkeys(days)), "isin": isin if isinstance(isin, str) else ""}


def trade_details(page, ident: str) -> Optional[dict]:
    """One transaction's documents, asked for by its id, or None when its
    answer could not be read, which is counted and leaves the list not
    whole. Raises NotThere or SessionExpired, and ListStopped when
    UNREAD_IN_A_ROW in a row could not be read, when the site answers 429
    (TooMany) and when the list heard again was not read (NotHeardAgain)."""
    trades = _heard.get("trades") or hear_trades(page)
    variables = {"personId": trades.person, "transactionId": ident, "portfolioId": trades.portfolio}
    _count("details.asked")
    try:
        item = _ask_weighed(page, DETAILS_OPERATION,
                            _heard.get("details_question") or DETAILS_QUESTION, variables)
        found = read_details(item, ident, trades.portfolio, trades.person, page.url or "")
    except (TooMany, NotHeardAgain):
        raise
    except ListStopped:
        _count("details.unread")
        _heard["unread_in_a_row"] = _heard.get("unread_in_a_row", 0) + 1
        if _heard["unread_in_a_row"] >= UNREAD_IN_A_ROW:
            _heard["unread_in_a_row"] = 0
            raise
        log.info("a transaction was not read")
        return None
    _heard["unread_in_a_row"] = 0
    _count("details.read")
    _count("details.pending", int(found["pending"]))
    _count("details.cancelled", int(found["cancelled"]))
    _count("details.documents", len(found["documents"]))
    _count("details.without_documents", int(not found["documents"]))
    _heard.setdefault("details", {})[ident] = found
    return found


def trade_document_bytes(page, *, transaction_id: str, document_id: str, account_ref: str,
                         wanted: Callable[[dict], bool] = lambda found: True) -> Fetched:
    """One transaction's document, at the address this run's own answer for
    that transaction gives it, never one an earlier run kept. `wanted` is
    asked with what that answer holds (read_details), before the file is. A
    redirect is followed once, and only to an address download_path takes with
    the same id, as the one with the file's name in it may be. Raises
    NotThere, SessionExpired or ListStopped. A file refused with a 401, a 403
    or any other redirect has the page's list heard again (paperpull_core.refused),
    and a list that still reads leaves the refusal this document's own. A 429
    is FilesTooMany, which stops the run as a question's does."""
    from paperpull_core import refused
    if looks_signed_out(page):
        raise SessionExpired("the tab shows a sign-in page")
    if not on_transactions(page):
        raise NotThere("the tab is not on a portfolio's Transaktionen page")
    if portfolio_ref(portfolio_in(page.url)) != account_ref:
        return Fetched(OTHER_ACCOUNT)
    found = (_heard.get("details") or {}).get(transaction_id) or trade_details(page, transaction_id)
    if found is None:
        _count("files.not_read")
        return Fetched(NOT_READ)
    if not wanted(found):
        return Fetched(OUT_OF_DATES)
    document = next((d for d in found["documents"] if d["id"] == document_id), None)
    if document is None and not found["whole"]:
        # A document the answer names was left out of it, for its address or
        # for its id, so this one is not known to be gone.
        _count("files.not_read")
        return Fetched(NOT_READ)
    if document is None or found["pending"]:
        _count("files.no_longer_listed")
        return Fetched(GONE)
    url = file_address(page, document["path"])
    if not url:
        return Fetched(OFF_HOST)
    if _heard.get("slow_down"):
        _count("files.too_many_requests")
        raise FilesTooMany(TOO_MANY)
    _count("files.asked")
    sent_on, named, asked = [], [], [url]
    seen = {}       # what the tab saw of the file's own response, for the counts only

    def onward():
        """The address to ask after a redirect, when it is the same
        document's and nothing has asked the run to slow down."""
        if not named or _heard.get("slow_down"):
            return ""
        _count("files.sent_on_to_a_file")
        asked.append(named[0])
        sent_on.clear()
        return named[0]

    def on_response(r):
        """Where a redirect points, as one word, and its address when it is
        this document's under the download path too."""
        try:
            if r.url == asked[-1] and isinstance(r.status, int):
                seen["status"] = r.status
                seen["ct"] = (r.headers or {}).get("content-type", "")
            if 300 <= r.status < 400 and r.url == asked[-1]:
                onward = redirects.leads_to(r.url, r.headers)
                ids = [parse_qs(urlsplit(u).query, keep_blank_values=True).get("id") for u in (url, onward)]
                if (not named and onward != url and ids[0] == ids[1] and len(ids[0] or ()) == 1
                        and download_path(onward, page.url or "")[0]):
                    named.append(onward)
                sent_on.append("sign_in" if any(m in onward.lower() for m in LOGIN_URL_MARKERS)
                               else "other_host" if not is_safe_url(onward)
                               else "same_host" if _host(onward) == _host(url) else "provider_host")
        except Exception:
            sent_on.append("unknown")

    page.on("response", on_response)
    try:
        r = _ask_file(page, url, FILE_MS, onward)
    except intake.TooLarge:
        return Fetched(TOO_LARGE)
    except SessionExpired as e:
        if e.args[1:] == (True,):
            _count("files.redirected_to_" + (sent_on[0] if sent_on else "unknown"))
        else:
            _count("files.refused")
        _count_answer(_as_seen(_heard.pop("refused_answer", None), seen))
        refused.list_again(lambda: _hear_again(page), SessionExpired, NotHeardAgain,
                           stops=(NotThere, TooMany))
        log.info("a document was refused while the transactions still read")
        return Fetched(REFUSED)
    except Exception as e:
        log.info("a document could not be asked for: %s", type(e).__name__)
        _count("files.failed")
        _count("answers.error_" + _error_word(e))
        return Fetched(FAILED)
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    if r.get("status") == 429:
        _count("files.too_many_requests")
        _count_answer(_as_seen(r, seen))
        raise FilesTooMany(TOO_MANY)
    if r.get("timeout"):
        _count("files.timeout")
    got = _pdf_of(r, found["days"], None)
    _count("files." + ("pdf" if got.outcome == SAVED else got.outcome))
    if got.outcome in (FAILED, NOT_A_PDF):
        _count_answer(_as_seen(r, seen))
    got.isin = found["isin"]
    return got


def _as_seen(answer, seen: dict):
    """An answer as the page's own request gave it, with the status and the
    content type the tab's listener saw for the file's response where the
    request gave none, as for a redirect it was told not to follow and for a
    body that never ended. Only their counted words are ever kept."""
    if not isinstance(answer, dict) or not seen:
        return answer
    out = dict(answer)
    if not out.get("status"):
        out["status"] = seen.get("status", 0)
    if not out.get("ct"):
        out["ct"] = seen.get("ct", "")
    return out


def _error_word(e: BaseException) -> str:
    """What kind of error stopped a file's question, as one of this file's
    words and never its class name or its message."""
    names = {c.__name__ for c in type(e).__mro__}
    return ("timeout" if "TimeoutError" in names
            else "closed" if any("Closed" in n for n in names)
            else "network" if "OSError" in names
            else "value" if names & {"ValueError", "TypeError", "KeyError"}
            else "other")


def _type_word(content_type) -> str:
    """A content type as one known word, never the header's own text."""
    t = str(content_type or "").split(";")[0].strip().lower()
    return ("none" if not t else "pdf" if t == "application/pdf"
            else "json" if t == "application/json" or t.endswith("+json")
            else "html" if t in ("text/html", "application/xhtml+xml")
            else "other")


def _count_answer(r) -> None:
    """What a file's answer that gave no PDF looked like, as counts of fixed
    words: its status as a number, its content type as a known word, and
    whether its body was empty or could not be decoded. Never an address,
    an id, a header's value or any text of the body. They are counted apart
    from the files' own, since a failure file takes twenty names at a level."""
    if not isinstance(r, dict):
        return
    status = r.get("status")
    # A number is a value here, since a failure file's names lose their digits.
    _tally()["answers.last_status"] = (
        status if isinstance(status, int) and not isinstance(status, bool) and 0 <= status <= 599
        else 0)
    _count("answers.type_" + _type_word(r.get("ct")))
    b64 = r.get("b64")
    if status == 200 and not r.get("timeout"):
        if not b64:
            _count("answers.body_empty")
        elif not isinstance(b64, str) or not _decodes(b64):
            _count("answers.body_invalid")


def _decodes(b64: str) -> bool:
    try:
        intake.decode(b64, validate=True)
    except intake.TooLarge:
        return True
    except ValueError:
        return False
    return True


_ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b")


def _is_isin(text: str) -> bool:
    """Whether twelve characters are an ISIN by their own check digit."""
    digits = "".join(str(int(c, 36)) for c in text)
    odd = digits[-1::-2]
    even = digits[-2::-2]
    return (sum(map(int, odd)) + sum(sum(divmod(2 * int(c), 10)) for c in even)) % 10 == 0


def names_another_security(data: bytes, isin: str) -> bool:
    """Whether a PDF prints an ISIN and never the transaction's own. A PDF
    that prints none, as a cash movement's does, says nothing either way."""
    text = (_text_of(data) or "").upper()
    printed = {m for m in _ISIN_RE.findall(text) if _is_isin(m)}
    return bool(isin and printed and isin.upper() not in printed)


def path_counts(page) -> dict:
    """How many read documents of the mailbox heard last have a file on the
    mailbox tab's own host, and how many elsewhere, for Diagnose."""
    box = _heard.get("box")
    if box is None:
        return {}
    paths = [r["path"] for r in box.rows if r["state"] == READ and not r["other_portfolio"]]
    on_host = sum(1 for p in paths if file_address(page, p))
    return {"paths_on_host": on_host, "paths_off_host": len(paths) - on_host,
            "account_named": bool(box.account)}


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
                      else "(not on scalable.capital)")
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
