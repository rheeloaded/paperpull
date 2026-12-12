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
page's own GetMailbox answer is heard during that load, never asked for. No GraphQL call is ever sent from here, and no mutation. A document is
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

SAFETY. A broker, with buying and selling, savings plans, deposits and
withdrawals, a cash account and a paid subscription.
  Strictly READ-ONLY. No function here clicks, types, selects, submits a
  form or confirms a dialog. The navigations are opening the sign-in page,
  in a tab this run opened itself, when no tab of the person's is on
  Scalable Capital's site, loading the mailbox in the person's own
  signed-in tab by the address its own mailbox link gives, on that tab's
  host, and reloading that tab while it is on the mailbox. A tab on a
  sign-in page or showing a check is never moved. The guard below is what Record marks each control a
  person pressed against. Every host but scalable.capital and its
  subdomains is refused, and a document's file is asked only of the
  mailbox tab's own host.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import urlsplit, urlunsplit

from paperpull_core import intake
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
_FILE_JS = r"""async ([path, host]) => {
  const t = new URL(path, location.href);
  if (t.protocol !== 'https:' || t.hostname !== host || location.hostname !== host) {
    throw new Error('PaperPull refused an address off the mailbox host');
  }
  const r = await fetch(t.href, {credentials: 'include', redirect: 'manual', cache: 'no-store'});
  if (r.type === 'opaqueredirect' || (r.status >= 300 && r.status < 400)) {
    return {status: r.status, redirected: true, ct: '', b64: ''};
  }
  const ct = r.headers.get('content-type') || '';
  if (r.status !== 200) {
    try { if (r.body) await r.body.cancel(); } catch (e) {}
    return {status: r.status, redirected: false, ct: ct, b64: ''};
  }
  const bytes = await ppRead(r);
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


def _ask_file(page, url: str) -> dict:
    """One file asked from inside the tab. Raises SessionExpired on a 401, a
    403 or a redirect, which document_bytes weighs against the mailbox heard
    again, and intake.TooLarge for a file over the limit."""
    r = intake.evaluate(page, _FILE_JS, [url, _host(page.url or "")])
    if not isinstance(r, dict):
        return {"status": 0, "b64": ""}
    if r.get("redirected") or r.get("status") in (401, 403):
        raise SessionExpired("Scalable Capital answered %s" % r.get("status"))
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
    return Fetched(SAVED, data, days=row.get("days") or [row["date"]], form=row.get("form"))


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
