"""ING (ING-DiBa) page behavior.

Read-only reader of the signed-in Postbox, tested on one account. It reads the
rows the Postbox page shows, the same rows the account holder sees there,
and fetches each PDF from inside that page with the browser's own session.
It presses nothing: no filter, no menu, no further page, no button. A page
it does not recognize stops the list rather than being guessed at.

The addresses and selectors were first taken from public descriptions of
the ING Postbox, then checked on the contributor's own account. A run may
stop where another account's page differs. Diagnose and Record help map
the difference.

It never moves money, trades, changes settings, submits forms or confirms
dialogs. A row the Postbox marks unread is downloaded too unless
include_unread is false. One contributor reports that fetching a document
leaves it unread in ING (#169), not yet checked after a reload. Record observes the account holder's own
actions, and Diagnose is passive.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import logging
import re
import secrets
import time as _time
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from paperpull_core import shared_folder
from paperpull_core import intake, refused
from paperpull_core.redirects import leads_to
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.api_census import shape_of as _shape
from paperpull_core.dates import checked as _checked_date
from paperpull_core.words import Fixed

log = logging.getLogger("ing_docs.site")

# Every host this app will read from. Anything else is refused. Only the
# banking host itself: ING's sign-in and public pages live on other ing.de
# hosts, and a tab on one of those is not a signed-in banking page.
ALLOWED_HOSTS = ("banking.ing.de",)

BASE = "https://banking.ing.de"
# The one host a list or a document is read from.
HOST = "banking.ing.de"
URLS = {
    "home": f"{BASE}/app/obligo",
    "login": f"{BASE}/app/obligo",
    # The Postbox and its archive, as public descriptions of the page name
    # them and the contributor's own account showed them.
    "documents": f"{BASE}/app/postbox/postbox",
    "archive": f"{BASE}/app/postbox/postbox_archiv",
}

# The parts of the page this app looks for, named in a failure report.
FALLBACK = {
    "doc_row": ".ibbr-table-row",
    "doc_link": ".ibbr-table-row a[href]",
    "page_ready": ".ibbr-table-wrapper-postbox, .ibbr-table-body",
}

# The categories a row is filed under. Not every ING document type has been
# checked, so a row's category is read from its words (_KIND_RULES).
ACCOUNT = "Statement"
CARD = "Credit Card Statement"
SECURITIES = "Securities Document"
TAX = "Tax Document"
CONTRACT = "Contract Information"
MESSAGE = "Message"
OTHER = "Other Document"
ALL_CATEGORIES = [ACCOUNT, CARD, SECURITIES, TAX, CONTRACT, MESSAGE]

# A row's category, from the words of its document type and its subject
# (classify). Checked in order, the first that matches wins: a Steuer-
# bescheinigung for the depot is a tax document, a Kreditkartenabrechnung
# is not a Kontoauszug, and a Wertpapierabrechnung is not a statement.
# The words are matched loosely, in German and English. Not all ING document
# types have been checked.


_KIND_RULES = [
    (TAX, re.compile(r"tax|steuer|freistellung|verlustbescheinigung|"
                     r"jahresbescheinigung|\bertr(ae|ä)gnis", re.I)),
    (CARD, re.compile(r"credit\s*card|creditcard|kreditkarte|\bvisa\b", re.I)),
    (SECURITIES, re.compile(r"depot|securit|wertpapier|broker|ertragsabrechnung|"
                            r"dividend|aussch(ue|ü)ttung|\b(wertpapier)?(kauf|verkauf)\b|"
                            r"sparplan|kapitalma(ss|ß)nahme|hauptversammlung|"
                            r"kosteninformation|ex-?ante|ex-?post|fonds", re.I)),
    (ACCOUNT, re.compile(r"bank\s*account|bankaccount|account\s*statement|"
                         r"kontoauszug|girokonto|tagesgeld|rechnungsabschluss", re.I)),
    (CONTRACT, re.compile(r"contract|vertrag|bedingungen|preis-?\s*und\s*leistung|"
                          r"vereinbarung|kontoer(oe|ö)ffnung|terms", re.I)),
    (MESSAGE, re.compile(r"message|mitteilung|information|notice|schreiben|brief", re.I)),
]


# Common sign-out paths to reject. ING's expiry behavior is not mapped.
LOGIN_URL_MARKERS = ["/login", "/logout", "/timeout", "/anmeldung", "/abmeldung", "/session-expired"]


class SessionExpired(RuntimeError):
    """ING answered with a sign-in page or a 401 instead of the thing asked
    for. A document refused that way raises it only when its list, opened
    and read again, shows the sign-in page too (download_document)."""


class ListStopped(Exception):
    """The Postbox shows something this app does not read whole, so what it
    read is not called the whole list."""


class AccountListStopped(ListStopped):
    """One account's list cannot be reused safely. The other accounts'
    lists can still be read."""


class NotShownEmpty(ListStopped):
    """A list that shows only ING's notice that nothing matches, read as it
    stood rather than right after this app opened it by its own address.
    The notice is the same for a search or filter that finds nothing, and
    ING keeps a search or filter only on a page whose address carries the
    session id it adds (MelleD, #203), so the notice read any other way does
    not show the list empty."""


class NotToldApart(Exception):
    """A fresh listing does not say which row is this document, so nothing
    is fetched for it. The run's loop fails that document and goes on."""


class FetchFailed(RuntimeError):
    """The browser did not finish fetching a document: the connection
    failed, or the link led on to another host, which a same-origin fetch
    does not follow. The document fails, and the run goes on."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a German bank with a card and a depot. Never
# move money, never trade, never change a limit, a card or a setting.
# English words stay in, since parts of the page and its labels are English.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, German
    r"((ue|ü)berweis|\bechtzeit|dauerauftr|lastschrift|\bumbuch|\bsenden\b|"
    r"\bzahl(en|ung)\b|\bbezahl|geld\s+(senden|anfordern)|\bauszahl|\beinzahl|"
    r"\bvorlage|\bempf(ae|ä)nger|\bzur(ue|ü)ckbuch|widersprech|widerspruch|"
    # Trading, German
    # Kaufen and Verkaufen are what a trade button says. "Kauf" alone is in
    # the name of every Wertpapierabrechnung, so only a label that is
    # nothing but that word is refused.
    r"\bkaufen\b|\bverkaufen\b|^\s*(ver)?kauf\s*$|\border\b|\bsparplan\s+(anlegen|einrichten|(ae|ä)ndern)|"
    r"\bhandel|\bzeichn|"
    r"\blimit|\bstop\b|\bkurs\s*alarm|"
    # Cards and accounts, German
    r"\bsperr|entsperr|\bpin\b|\bk(ue|ü)ndig|\ber(oe|ö)ffn|\bbeantrag|\bantrag\b|"
    r"\bkredit\b|dispo|\bfreigeb|\bfreigabe|\bbest(ae|ä)tig|\bzustimm|\bakzeptier|"
    r"\b(ae|ä)nder|\bbearbeit|\bl(oe|ö)sch|\bentfern|\barchivier|\beinricht|"
    r"\baktivier|deaktivier|\babschlie(ss|ß)|"
    r"als\s+gelesen|gelesen\s+markier|"
    r"\babmeld|\bpasswort|\bkennwort|\bger(ae|ä)t|\badresse\b|\be-?mail\b|"
    r"\btelefon|\bhandynummer|\bpersönliche\s+daten|\bpersoenliche\s+daten|"
    # Money moving and trading, English
    r"transfer\b|\bwire\b|\bpay\b|payment|\bbuy\b|\bsell\b|\btrade\b|"
    # Word boundaries on both sides of the verb stems, so "Credit" and
    # "Exchange" stay allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\bdelet|\bremov(e|es|ed|ing|al)\b|\bsubmit|\bconfirm\b|\baccept\b|"
    r"\bmark\s+as\s+read\b|\barchive\b|log\s*out|logout|sign\s*out)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist.
SAFE_DOC_CONTROL_RE = re.compile(
    r"(herunterladen|download|\bpdf\b|\banzeigen\b|(oe|ö)ffnen|\bview\b|\bopen\b|"
    r"postfach|postbox|dokument|kontoauszug|ausz(ue|ü)ge|abrechnung|depotauszug|"
    r"steuerbescheinigung|mitteilung|statement|document)", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# Document navigation labels highlighted by the passive survey.
SURVEY_LINK_RE = re.compile(
    r"^(postfach|postbox|dokumente|kontoausz(ue|ü)ge|depotausz(ue|ü)ge|"
    r"steuerbescheinigungen?|mitteilungen|documents?|mailbox)$", re.I)


SECURITY_CHALLENGE_MARKERS = [
    # German
    # The phrases of a prompt, never a bare product name: "ING-App" is on
    # ordinary pages (the card settings name it), and stopped a run.
    "bestätige deine anmeldung", "in der ing-app bestätigen", "in deiner ing-app",
    "freigabe in der ing-app", "tan eingeben", "chiptan", "sicherheitscode", "bestätigungscode",
    "zu viele versuche", "sitzung ist abgelaufen", "sitzung abgelaufen",
    "du wurdest abgemeldet", "sie wurden abgemeldet",
    # English
    "verification code", "captcha", "access denied", "your session has expired",
]

RATE_LIMIT_MARKERS = ["zu viele anfragen", "später erneut", "too many requests",
                      "rate limit", "try again later", "temporarily unavailable"]


def looks_signed_out(page) -> bool:
    try:
        address = page.url or ""
        if not is_safe_url(address) or urlsplit(address).hostname != urlsplit(BASE).hostname:
            return True
        url = address.lower()
    except Exception:
        # A page that cannot say where it is is not a signed-in page.
        return True
    if any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        return True
    return False


def _refresh_shows_sign_in(page) -> bool:
    """True only on positive evidence of ING's sign-in during a refresh:
    the sign-in host, a sign-in or sign-out address on the bank, or a
    password field that was actually counted. The browser's own error page,
    a closed or crashed tab, or a probe that fails says nothing of the
    session, and the refresh stays a list that stopped (review)."""
    try:
        address = page.url or ""
        parts = urlsplit(address)
        host = parts.hostname
    except Exception:
        return False
    if address.startswith("chrome-error:"):
        return False
    if host == "access.ing.de":
        return True
    if host == urlsplit(BASE).hostname and any(m in address.lower() for m in LOGIN_URL_MARKERS):
        return True
    try:
        return page.locator("input[type='password']").count() > 0
    except Exception:
        return False


def _redirects_to_sign_in(address: str, status, headers) -> bool:
    """True for a redirect to ING's sign-in host or a sign-out path."""
    try:
        if not 300 <= status < 400:
            return False
        target = urlsplit(leads_to(address, headers or {}))
        return (target.hostname == "access.ing.de"
                or (target.hostname == urlsplit(BASE).hostname
                    and any(m in target.path.lower() for m in LOGIN_URL_MARKERS)))
    except (TypeError, ValueError):
        return False


def detect_security_challenge(page) -> Optional[str]:
    """Names the confirmation, CAPTCHA or throttling prompt on screen, or
    None. Visible text only. A sign-in page is not one: ING's carries a
    "Friendly Captcha" widget, and a tab signed out for inactivity was
    reported as a challenge rather than as signed out."""
    if looks_signed_out(page):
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
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting detected: '{m}'"
    return None


def on_documents_page(page) -> bool:
    """A potentially signed-in page on the exact banking host."""
    return not looks_signed_out(page)


def _list_area(address: str) -> Optional[str]:
    """Which list an address shows: "postbox", "archive", or None for any
    other page. Only https on the banking host itself counts. A session id
    in the path and the query say nothing of which page it is."""
    try:
        parts = urlsplit(address or "")
    except ValueError:
        return None
    if parts.scheme != "https" or parts.hostname != HOST or not is_safe_url(address):
        return None
    path = parts.path.split(";", 1)[0].rstrip("/")
    if path in ("/app/postbox", "/app/postbox/postbox"):
        return "postbox"
    if path == "/app/postbox/postbox_archiv":
        return "archive"
    return None


def goto_documents(page) -> bool:
    """Open the Postbox, unless one of its lists is on screen already. A
    sign-in page on ING's banking host is left where it is, for the person
    to sign in. Any other page, a blank tab of the run's own say, is sent to
    the Postbox by its address."""
    signed_out = looks_signed_out(page)
    try:
        address = page.url or ""
    except Exception:
        address = ""
    if not signed_out and _list_area(address):
        return True
    if signed_out and is_safe_url(address) and urlsplit(address).hostname == HOST:
        return False
    try:
        page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
    except Exception as e:
        log.info("the Postbox did not open: %s", type(e).__name__)
    return not looks_signed_out(page) and bool(_list_area(page.url or ""))


def ensure_statements(page) -> bool:
    return goto_documents(page)


def _open_area(page, source: str, again: bool = False) -> bool:
    """Have `source`'s list on screen, opening its own address when another
    page is shown, and always when `again`, and answer whether it opened it.
    A tab signed out raises SessionExpired, and an address that lands
    anywhere else ListStopped.

    The address is the list's own, with no session id and no query (_AREAS).
    Opened so, ING resets search and filters (MelleD, #203). Another
    account showed a shorter default period. The manual-period mode
    lets its holder apply the maximum period themselves."""
    if looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    opened = again or _list_area(page.url or "") != source
    if opened:
        try:
            page.goto(_AREAS[source], wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
        except Exception as e:
            log.info("the Postbox did not open: %s", type(e).__name__)
            if looks_signed_out(page):
                raise SessionExpired("ING shows its sign-in page") from None
            raise ListStopped("the Postbox did not open") from None
    if looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    if _list_area(page.url or "") != source:
        raise ListStopped("the Postbox address opened another page")
    return opened


# How long ING keeps an idle tab signed in is not measured yet. This app
# does not work around it either way: nothing renews the session, nothing
# reloads the page to keep it, nothing answers a prompt to stay signed in.
# A run that finds itself signed out stops, the person signs in again, and
# Resume carries on.


# -- dates --------------------------------------------------------------------

def _parse_date_from_page(text: str) -> str:
    """'2026-02-09', '2026-02-09T10:00:00Z' or '09.02.2026' -> '2026-02-09', else ''."""
    s = (text or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?!\d)", s)
    if m:
        return s[:10]
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", s)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1)))
    return ""


def parse_date(text):
    """The date this provider shows, as YYYY-MM-DD, or '' when it names a
    day that does not exist."""
    return _checked_date(_parse_date_from_page(text), "")


# -- kinds --------------------------------------------------------------------

def filed_category(row: dict) -> str:
    """The category a listed row's document is recorded under. The row's
    own, except that one of no known kind whose subject says it is a
    statement is recorded as one (ing_docs._record_statement_doc). Discover
    numbers the rows by it and a download finds its row by it, so the two
    read a row as the record holds it."""
    category = row.get("category") or ""
    title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip() or "Statement"
    if category == OTHER and re.search(r"statement|kontoauszug", title, re.I):
        return ACCOUNT
    return category


def classify(kind: str, subject: str = "") -> str:
    """The category a row is filed under. Its document type decides when it
    names one; a type that says only that it is a message, or nothing this
    app knows, leaves it to the type and the subject read together."""
    for category, rx in _KIND_RULES:
        if rx.search(kind or ""):
            if category != MESSAGE:
                return category
            break
    hay = " ".join(t for t in (kind, subject) if t)
    for category, rx in _KIND_RULES:
        if rx.search(hay):
            return category
    return OTHER


# -- the Postbox, as its page shows it ----------------------------------------

# The two lists this app reads, and the address of each.
_AREAS = {"postbox": URLS["documents"], "archive": URLS["archive"]}

# What a Postbox row and its parts look like, as public descriptions of the
# page give them. The first row selector that finds anything is the one read.
_PARTS = {
    "rowSelectors": [".ibbr-table-body .ibbr-table-row",
                     ".ibbr-table-wrapper-postbox .ibbr-table-row",
                     ".ibbr-table-row"],
    "header": ".ibbr-table-header",
    "wrapper": ".ibbr-table-wrapper-postbox, .ibbr-table-body",
    "kindCell": ".postbox-grid-left span:not(.postbox-indicator)",
    "subjectCell": ".postbox-grid-description",
    "dateCell": ".postbox-grid-right",
    "unread": "postbox-unread",
    # A download link is one whose words, label or title are only this.
    "linkLabel": r"^(?:download|herunterladen|pdf|pdf herunterladen|dokument herunterladen)$",
    # A control that would show more rows. This app presses none of them,
    # so a list that has one is not read whole, and stops. The words may
    # name what more there is, "Weitere Dokumente laden" or "Ältere
    # Nachrichten anzeigen".
    "pagerLabel": (r"^(?:next|next page|weiter|nächste|nächste seite|naechste|naechste seite|"
                   r"mehr anzeigen|mehr laden|weitere anzeigen|weitere laden|"
                   r"load more|show more|"
                   r"(?:mehr|weitere|ältere|aeltere)\s+(?:dokumente|nachrichten|einträge|"
                   r"eintraege|mitteilungen)\s+(?:anzeigen|laden)|"
                   r"(?:load|show)\s+(?:more|older)\s+(?:documents|messages))$"),
    "pagerBox": ('[class*="pagination"], .pager, nav[aria-label*="seite" i], '
                 'nav[aria-label*="page" i]'),
}
_ROW_LIMIT = 5000
_MAX_LINKS = 4
_READING = {
    # ING's notice that nothing matches, "Zu Ihrer Suche können keine
    # Dokumente angezeigt werden", or one like it, which stands for the
    # rows of a list that has none. It is read only inside the list's own
    # box (wrapper). A count or "keine neuen Nachrichten" elsewhere on the
    # page, such as a header's unread badge, says nothing of the list, and
    # no new documents is not no documents. The notice is the same for a
    # search or filter that finds nothing, so it shows a list empty only
    # right after this app opened the list by its own address (_read_area).
    "emptyText": (r"\bkeine\s+(?:dokumente|nachrichten|einträge|eintraege|mitteilungen)\s+"
                  r"(?:angezeigt|vorhanden|gefunden)|"
                  r"\b(?:postbox|postfach|archiv) ist leer|"
                  r"\bno (?:documents|messages) (?:to display|found|available)"),
    "busy": '[aria-busy="true"]',
    "rounds": 60, "waitRounds": 16, "stableRounds": 3, "pause": 500,
    "limit": _ROW_LIMIT, "maxLinks": _MAX_LINKS,
}

# Reads the Postbox rows in the page, and presses nothing. It waits until
# the rows stop changing and, when asked to, brings the last one into view,
# so a list that loads more as it is scrolled shows them all. Each row comes
# back as its document type, its subject, the one date its date cell shows,
# whether it is marked unread and the addresses of its download links.
_ROWS_JS = r"""async (a) => {
  const sleep = (ms) => new Promise(done => setTimeout(done, ms));
  const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const words = (node) => node ? flat(node.innerText || node.textContent || "") : "";
  const linkLabel = new RegExp(a.linkLabel, "i");
  const pagerLabel = new RegExp(a.pagerLabel, "i");
  const emptyText = new RegExp(a.emptyText, "i");
  const find = () => {
    for (const selector of a.rowSelectors) {
      const found = Array.from(document.querySelectorAll(selector))
        .filter(row => !row.closest(a.header));
      if (found.length) return found;
    }
    return [];
  };
  const names = (el) => [words(el), flat(el.getAttribute("aria-label")),
                         flat(el.getAttribute("title"))];
  const shown = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const isDownload = (el) => names(el).some(name => linkLabel.test(name));
  const busy = () => Array.from(document.querySelectorAll(a.busy)).some(shown);
  let settled = false, truncated = false, last = -1, steady = 0;
  for (let round = 0; round < a.rounds; round++) {
    const rows = find();
    const loading = busy();
    if (rows.length > a.limit) { truncated = true; break; }
    if (!rows.length) {
      if (round + 1 >= a.waitRounds) { settled = !loading; break; }
      await sleep(a.pause);
      continue;
    }
    if (rows.length === last && !loading) {
      steady += 1;
      if (steady >= a.stableRounds) { settled = true; break; }
    } else {
      steady = 0;
    }
    last = rows.length;
    if (a.scroll) rows[rows.length - 1].scrollIntoView({block: "end"});
    await sleep(a.pause);
  }
  const all = find();
  if (all.length > a.limit) truncated = true;
  const pagers = Array.from(document.querySelectorAll("a, button, [role=button]"))
    .filter(el => shown(el) && !el.disabled && el.getAttribute("aria-disabled") !== "true" &&
                  names(el).some(name => pagerLabel.test(name))).length;
  const boxes = Array.from(document.querySelectorAll(a.pagerBox))
    .filter(el => shown(el) && el.querySelectorAll("a, button").length > 1).length;
  const anyDownload = Array.from(document.querySelectorAll("a[href]")).some(isDownload);
  const empty = !all.length && !anyDownload &&
                Array.from(document.querySelectorAll(a.wrapper))
                  .some(box => emptyText.test(words(box).slice(0, 50000)));
  const dateOf = (text) => {
    const found = new Set();
    for (const m of text.matchAll(/(?<!\d)\d{1,2}\.\d{1,2}\.\d{4}(?!\d)/g)) found.add(m[0]);
    return found.size === 1 ? Array.from(found)[0] : "";
  };
  const rows = all.slice(0, a.limit).map(row => {
    const hrefs = [];
    const seen = new Set();
    for (const link of row.querySelectorAll("a[href]")) {
      if (!isDownload(link)) continue;
      const raw = flat(link.getAttribute("href"));
      if (!raw || raw.startsWith("#") || /^javascript:/i.test(raw)) continue;
      const href = String(link.href || "");
      if (!href || seen.has(href)) continue;
      seen.add(href);
      hrefs.push(href);
      if (hrefs.length > a.maxLinks) break;
    }
    return {
      kind: words(row.querySelector(a.kindCell)).slice(0, 200),
      subject: words(row.querySelector(a.subjectCell)).slice(0, 300),
      date: dateOf(words(row.querySelector(a.dateCell)).slice(0, 200)),
      unread: row.classList.contains(a.unread) || !!row.querySelector("." + a.unread),
      hrefs,
    };
  });
  return {table_present: !!document.querySelector(a.wrapper), settled, truncated,
          pagination: pagers + boxes, empty, rows};
}"""

_STRANGE = "the Postbox answered in a shape this app does not read"


# -- the account tabs (#169) --------------------------------------------------
#
# A sign-in that holds several accounts, a parent's own and a child's say,
# shows one tab per account above the list, in the Postbox and in its
# archive alike, in the same order every sign-in (MelleD, #169). Each tab
# is a plain link to the list's own page, with an opaque value in its
# query that changes on every page, and following it is the GET a click
# makes. The list's plain address, with no query, always opens the first
# account. So the tab selected there is the home account, read as this app
# always read the Postbox, and every other tab is followed by the link the
# page shows for it right then, never one kept from an earlier look.
#
# What a tab bar looks like was taken from MelleD's recordings: one box
# above the list whose children are all links, each with its own words,
# each to the list's own page with a query. How the selected tab is marked
# was not recorded. A mark in aria or a class word (_TAB_MARK) is read
# first, and with none, the one tab whose classes are the others' and more,
# the others all alike. Anything else is not told, and stops the list.
#
# ING draws its section switch, "Post-Box | Benachrichtigungen", the same
# way (OberstK, #169). So the script answers every such box, and a box with
# a label that is a section word (_SECTION_WORDS) is no account bar.

_MAX_TABS = 20
# The boxes of tab links read at most. More is read as more than one bar.
_MAX_BARS = 40
_TAB_MARK = (r"(?:^|[-_])(?:is-?)?(?:active|selected|current|checked|aktiv)(?:$|[-_])|"
             r"[a-z](?:Active|Selected|Current)$")
_TABS_JS = r"""(a) => {
  const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const shown = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const list = document.querySelector(a.wrapper);
  if (!list) return {list: false, loose: 0, found: 0, bars: []};
  const pathOf = (p) => String(p || "").split(";")[0].replace(/\/+$/, "");
  const here = pathOf(location.pathname);
  const sameList = (link) => {
    try {
      const u = new URL(link.href);
      return u.origin === location.origin && pathOf(u.pathname) === here && u.search.length > 1;
    } catch (e) { return false; }
  };
  const above = (el) => !!(el.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING);
  const rowSel = a.rows.join(", ");
  const outside = (el) => !el.closest(a.wrapper) && !el.closest(rowSel) && !el.closest(a.header);
  const mark = new RegExp(a.mark);
  const boxes = new Set();
  for (const link of document.querySelectorAll("a[href]")) {
    if (link.parentElement && outside(link) && above(link) && sameList(link)) {
      boxes.add(link.parentElement);
    }
  }
  const tabOf = (k) => {
    const current = (k.getAttribute("aria-current") || "").toLowerCase();
    return {
      label: flat(k.innerText || k.textContent).slice(0, 300),
      href: String(k.href || ""),
      marked: (current !== "" && current !== "false") ||
              k.getAttribute("aria-selected") === "true" ||
              k.getAttribute("aria-pressed") === "true" ||
              Array.from(k.classList).some(c => mark.test(c)),
      classes: Array.from(k.classList).slice(0, 40).map(c => String(c).slice(0, 100)),
    };
  };
  const bars = [];
  let loose = 0, found = 0;
  for (const box of boxes) {
    const kids = Array.from(box.children);
    const links = kids.filter(k => k.tagName === "A" && k.hasAttribute("href") && sameList(k));
    if (links.length < 2) continue;
    if (links.length === kids.length && kids.every(k => shown(k))) {
      found += 1;
      if (bars.length < a.maxBars) {
        bars.push({count: kids.length, tabs: kids.slice(0, a.maxTabs + 1).map(tabOf)});
      }
    } else {
      loose += 1;
    }
  }
  // Counted only, never read as tabs (#169). ING draws its section switch
  // with ing-button elements carrying an href, and delegate links to
  // javascript, which no row above holds. So a page whose account tabs
  // are drawn that way shows here rather than as no tabs at all.
  let buttons = 0, buttonRows = 0, scripts = 0;
  const buttonBoxes = new Map();
  // A count can never cost a read, so whatever goes wrong here leaves the
  // counts unanswered (null) and the bars as read above.
  try {
  for (const el of document.querySelectorAll("[href]")) {
    if (!outside(el) || !above(el)) continue;
    const raw = String(el.getAttribute("href") || "");
    // An icon's <use href="#..."> and any other link to a fragment.
    if (el.namespaceURI !== "http://www.w3.org/1999/xhtml" || raw.trim().startsWith("#")) {
      continue;
    }
    if (el.tagName === "A") {
      if (/^\s*javascript:/i.test(raw)) scripts += 1;
      continue;
    }
    if (["LINK", "AREA", "BASE"].includes(el.tagName)) continue;
    let u;
    try { u = new URL(raw, location.href); } catch (e) { continue; }
    if (u.origin !== location.origin || pathOf(u.pathname) !== here || u.search.length < 2) {
      continue;
    }
    buttons += 1;
    if (el.parentElement && shown(el)) {
      buttonBoxes.set(el.parentElement, (buttonBoxes.get(el.parentElement) || 0) + 1);
    }
  }
  for (const n of buttonBoxes.values()) if (n >= 2) buttonRows += 1;
  } catch (e) {
    return {list: true, loose, found, bars, buttons: null, buttonRows: null, scripts: null};
  }
  return {list: true, loose, found, bars, buttons, buttonRows, scripts};
}"""

# The words of ING's sections, which it draws as a row of links like the
# account tabs (OberstK, #169). A label holding one of them as a whole
# token, in any case, beside nothing but badges and state words, is a
# section's (is_section). Only a whole token, so a child named "Archivald"
# or "Ida Archiv-Muster" is still an account.
_SECTION_WORDS = ("Post-Box", "Postbox", "Post Box", "Postfach", "Posteingang",
                  "Postausgang", "Benachrichtigungen", "Mitteilungen", "Nachrichten",
                  "Archiv", "Dokumente", "Inbox", "Notifications", "Messages", "Archive",
                  "Documents")
_SECTION_TOKENS = frozenset(w.casefold() for w in _SECTION_WORDS if " " not in w)
_SECTION_PAIRS = frozenset(tuple(w.casefold().split()) for w in _SECTION_WORDS if " " in w)


# What a section's label may carry beside its word that is not a name, a
# badge count, a word saying it is unread or new, and a word saying it is
# selected or the page shown, as hidden screen reader text may say it.
# Nothing else, so "Postfach (Alex)" holds a name (_label_kind).
_SECTION_STATE = frozenset((
    "neu", "neue", "neuen", "new", "ungelesen", "ungelesene", "ungelesenen", "unread",
    "ausgewählt", "ausgewaehlt", "selected", "current", "active", "aktiv", "aktuell",
    "aktuelle", "aktuellen", "seite", "page"))
# Hyphens and dashes a page may draw in place of "-", and the soft hyphen,
# dropped, before a label is cut into tokens.
_HYPHENS = {**{c: "-" for c in range(0x2010, 0x2016)}, 0x2212: "-", 0x00AD: None}
# A token is a run of anything but spaces, brackets and marks that only
# part words. A hyphen joins, so "Post-Box" is one token.
_TOKEN = re.compile(r"[^\s()\[\]{}<>|/\\,;:.!?*\"'·•]+")

# A badge count, plain or capped as "99+".
_COUNT = re.compile(r"\d+\+?")

# What a label is to the section switch (_label_kind).
_NAME, _SECTION, _BOTH = "name", "section", "both"


def _label_kind(label: str) -> str:
    """_SECTION for a label holding a section word as a whole token beside
    only counts and state words, _NAME for one holding no section word, and
    _BOTH for a section word beside other words, which may be a name, so
    its row is never read as accounts and never dropped as a switch."""
    text = str(label or "").translate(_HYPHENS).casefold()
    tokens = [t.strip("-") for t in _TOKEN.findall(text)]
    tokens = [t for t in tokens if t]
    sections, other, i = 0, 0, 0
    while i < len(tokens):
        if tuple(tokens[i:i + 2]) in _SECTION_PAIRS:
            sections, i = sections + 1, i + 2
            continue
        t = tokens[i]
        if t in _SECTION_TOKENS:
            sections += 1
        elif not (_COUNT.fullmatch(t) or t in _SECTION_STATE):
            other += 1
        i += 1
    if not sections:
        return _NAME
    return _BOTH if other else _SECTION


def is_section(label: str) -> bool:
    """Whether a tab's label (tab_label) is one of ING's sections, a section
    word as a whole token beside nothing but a badge count or a state word,
    such as "2 Post-Box" or "Ungelesene Benachrichtigungen"."""
    return _label_kind(label) == _SECTION


def holds_section_word(label: str) -> bool:
    """Whether a tab's label holds a section word as a whole token at all,
    a section's label or one that also holds other words."""
    return _label_kind(label) != _NAME


def _section_digests(salt: str) -> set:
    """The digest of each section word as a page may spell it, as 0.71.0
    may have remembered one for the home account (_home_bar)."""
    spellings = {v for w in _SECTION_WORDS
                 for v in (w, w.lower(), w.upper(), w.title(), w.capitalize())}
    return {tab_digest(v, salt) for v in spellings}


# Words of a tab that offers to add or open an account, which is not one.
_TAB_REFUSED = re.compile(r"hinzuf(ue|ü)g|er(oe|ö)ffn|\bneu(es|en)?\b|\bnew\b|\badd\b|^\s*\+|"
                          r"log\s*out|logout|sign\s*out|abmeld", re.I)


# What a tab may show in brackets after its name that is not the name, an
# unread count such as "(2)" or "(ausgewählt)" on the selected one. Taken
# off, so a count that changes never makes the account another key and
# folder. Only in brackets, so a name ending "Inaktiv" or "Current" stays.
_TAB_NOISE = re.compile(r"\s*[(\[]\s*(?:\d+(?:\s*(?:neue?n?|ungelesene?n?|new|unread))?|"
                        r"ausgew(?:ä|ae)hlt|aktiv|selected|current)\s*[)\]]\s*$", re.I)


def tab_label(text: str) -> str:
    """A tab's name as the page shows it, without an unread count or a word
    saying it is selected after it (_TAB_NOISE)."""
    label = _flat(text)
    while True:
        shorter = _TAB_NOISE.sub("", label).strip()
        if shorter == label or not shorter:
            return label
        label = shorter


def tab_digest(label: str, salt: str = "") -> str:
    """What the home account is remembered by, never its label, which is a
    person's name. Salted with a value of the install's own (remember_home),
    so one fingerprint cannot be looked up across installs. The salt sits
    beside it, so a list of names tried against this one install's file
    can still find it."""
    return _digest("ing-tab", salt or _home["salt"], _flat(label))[:32]


# The home account's tab, as remembered from an earlier run ("stored") and
# as first seen in this one ("seen"), by tab_digest with "salt".
_home: dict = {"stored": "", "seen": "", "salt": "", "section": False}
# What kept this listing to the home account although tabs were shown.
_tabs_note: List[str] = []
# Rows of links passed over beside the account row chosen among several
# (_the_account_row), counted for Discover to say (rows_passed_over).
_passed: dict = {"rows": 0}
# Whether the person turned on read_marked_account_row (set_marked_row_opt_in),
# and whether a run saw a row it would have chosen with that off.
_marked_row: dict = {"on": False, "offered": False}
# The tab bars the last read found, as counts (_bar_facts), and the counts
# each why was noted with, for the failure file (tab_stop_facts).
_last_facts: dict = {}
_why_facts: Dict[str, dict] = {}


def remember_home(digest: str, salt: str = "") -> None:
    """The home account's tab a run starts from, as an earlier run saw it,
    or "" when none has been seen, and the install's salt for it."""
    _home["salt"] = salt or ""
    # 0.71.0 read a one-account page's section switch as its tabs, so it
    # may have remembered a section word as the home account (#169). A
    # section word is never an account, so that digest, and only one that
    # is provably a section word's, counts as none and is replaced.
    _home["section"] = bool(digest) and digest in _section_digests(_home["salt"])
    _home["stored"] = "" if _home["section"] else (digest or "")
    _home["seen"] = ""
    del _tabs_note[:]
    _passed["rows"] = 0
    _marked_row["on"] = False
    _marked_row["offered"] = False
    _last_facts.clear()
    _why_facts.clear()
    _listing.pop("manual_views", None)
    _listing.pop("page", None)


def tabs_not_read() -> List[str]:
    """Why the account tabs were left unread this run, so only the account
    the Postbox opens on was read. Names no tab."""
    return list(dict.fromkeys(_tabs_note))


def set_marked_row_opt_in(on) -> None:
    """Whether a Postbox showing several rows of links may be read by the one
    row that shows a selected link (read_marked_account_row, off by default,
    #169). Only a true boolean turns it on. Set once a run, after
    remember_home, which turns it off."""
    _marked_row["on"] = on is True


def marked_row_offered() -> bool:
    """Whether this run found, with the setting off, one row it would have
    read as the accounts, so Discover can say the setting exists. Names no
    tab."""
    return _marked_row["offered"]


def rows_passed_over() -> int:
    """How many rows of links beside the account tabs this run passed over
    as not an account's (_the_account_row), so Discover says so rather than
    leave a row of accounts unread in silence. 0 when there was one row."""
    return _passed["rows"]


def home_seen() -> str:
    """The home account's tab as this run saw it, or ""."""
    return _home["seen"]


def home_was_section() -> bool:
    """Whether the home remembered was a section word's digest, set aside
    by remember_home, so the next home seen replaces it."""
    return _home["section"]


# Why the account tabs were not read, as a fixed code a failure file keeps
# (paperpull_core.failure keeps only lower case words and spaces, and
# only words on the word list, as the keys of _bar_facts are).
_TABS_GONE = ("the Postbox showed no account tabs where it showed them before. "
              "When no account but your own is left in ING, take "
              "ing-accounts.json out of the output folder")
_HOME_MOVED = ("the Postbox opens on another account than it did before, so no "
               "account is read as the first. If you renamed that account in ING, "
               "take ing-accounts.json out of the output folder and run this again")
_NOT_TOLD = "which account tab is selected cannot be told"
_SECTION_MIXED = "a row of account tabs also holds a link to a Postbox section"
_TAB_WHY = {
    "the account tabs could not be read": "tabs not read",
    _STRANGE: "answer of another shape",
    "the Postbox shows more than one row of account tabs": "two rows of account tabs",
    "the Postbox shows more account tabs than this app reads": "more tabs than read",
    "an account tab carries no name this app reads": "a tab with no name",
    "the account tabs hold a link that is not an account's": "a tab not an account",
    "an account tab's name leaves no folder name": "a tab with no folder name",
    "two account tabs carry the same name": "two tabs with one name",
    _NOT_TOLD: "selected tab not known",
    _SECTION_MIXED: "a section link in a tab row",
    _TABS_GONE: "tabs gone",
    _HOME_MOVED: "home account changed",
    "the Postbox no longer shows the account tabs": "tabs gone on a tab",
    "the Postbox no longer shows that account's tab": "tab gone",
    "an account tab links to an address this app does not follow": "tab link not followed",
    "an account tab did not open": "tab did not open",
    "an account tab opened another page": "tab opened another page",
    "the account shown is not the one whose tab was followed": "another account shown",
}


def tab_stop_facts(why) -> dict:
    """What a failure file keeps of why the account tabs were not read, a
    fixed code and the bars counted, numbers only, or {} for a why that is
    not the tabs'. Names no tab."""
    code = _TAB_WHY.get(str(why))
    if not code:
        return {}
    return {"why": code, **_why_facts.get(str(why), _last_facts)}


def _noted(why: str) -> str:
    """`why`, with the bars counted when it was found kept for it."""
    _why_facts.setdefault(why, dict(_last_facts))
    return why


def _selected_of(tabs: list) -> Optional[int]:
    """Which tab is shown selected, or None when that cannot be told."""
    marked = [i for i, t in enumerate(tabs) if t["marked"]]
    if marked:
        return marked[0] if len(marked) == 1 else None
    sets = [frozenset(t["classes"]) for t in tabs]
    found = []
    for i, mine in enumerate(sets):
        rest = [s for j, s in enumerate(sets) if j != i]
        if rest and all(s == rest[0] for s in rest) and mine > rest[0]:
            found.append(i)
    return found[0] if len(found) == 1 else None


def tab_folder(label: str) -> str:
    """The folder a tab's documents are filed in, inside the folder of their
    kind, made safe by the same rule as a naming pattern's folders."""
    from paperpull_core.storage import account_folder_name
    return account_folder_name(label)


def folder_key(name: str) -> str:
    """Compare folder names, including canonically equivalent spellings on macOS.
    The spelling on disk and in document keys stays as it was."""
    return unicodedata.normalize("NFC", name).casefold()


def _whole(n) -> bool:
    return type(n) is int and n >= 0


def _read_bars(seen) -> Optional[dict]:
    """_TABS_JS's answer checked for shape, every bar's tabs labelled by
    tab_label and each bar told section switch or not, or None for an
    answer of any other shape, which is never partly trusted."""
    if (not isinstance(seen, dict) or not _whole(seen.get("found"))
            or not _whole(seen.get("loose")) or not isinstance(seen.get("bars"), list)
            or len(seen["bars"]) != min(seen["found"], _MAX_BARS)):
        return None
    bars = []
    for b in seen["bars"]:
        if (not isinstance(b, dict) or not _whole(b.get("count")) or b["count"] < 2
                or not isinstance(b.get("tabs"), list)
                or len(b["tabs"]) != min(b["count"], _MAX_TABS + 1)):
            return None
        tabs = []
        for t in b["tabs"]:
            if (not isinstance(t, dict) or type(t.get("label")) is not str
                    or type(t.get("href")) is not str or type(t.get("marked")) is not bool
                    or not isinstance(t.get("classes"), list)
                    or any(type(c) is not str for c in t["classes"])):
                return None
            tabs.append({"label": tab_label(t["label"]), "href": t["href"],
                         "marked": t["marked"], "classes": list(t["classes"])})
        kinds = [_label_kind(t["label"]) for t in tabs]
        held = sum(1 for k in kinds if k != _NAME)
        bars.append({"count": b["count"], "tabs": tabs, "section": held > 0,
                     "held": held,
                     # A section word beside a name, in one label or beside
                     # another, so maybe accounts, which are then not read
                     # (_SECTION_MIXED).
                     "mixed": held > 0 and any(k != _SECTION for k in kinds)})
    accounts = [b for b in bars if not b["section"]]
    return {"list": seen.get("list") is not False, "loose": seen["loose"],
            # Facts of every row read, for the failure file only, never a
            # decision (_row_facts), and the other links counted beside.
            "row_facts": _row_facts(bars),
            "buttons": _count_or_none(seen.get("buttons")),
            "button_rows": _count_or_none(seen.get("buttonRows")),
            "scripts": _count_or_none(seen.get("scripts")),
            "sections": len(bars) - len(accounts), "accounts": accounts,
            "mixed": sum(1 for b in bars if b["mixed"]),
            # Each row's labels holding a section word, in page order, and
            # the labels that are a section's alone, for _set_aside_home.
            "held": [b["held"] for b in bars],
            "section_labels": [t["label"] for b in bars for t in b["tabs"]
                               if is_section(t["label"])],
            # Bars past _MAX_BARS, not read, so maybe accounts.
            "bars": len(accounts) + seen["found"] - len(bars)}


# A label that is a badge count alone, "2", "99+" or "(3)".
_COUNT_LABEL = re.compile(r"[(\[]?\s*\d+\+?\s*[)\]]?")


def _count_or_none(n) -> Optional[int]:
    """A count the script answered, or None when it answered none, which
    leaves only that fact out and never the read."""
    return min(n, _CENSUS_LIMIT) if _whole(n) else None


def _row_facts(bars: list) -> List[dict]:
    """What each row read says of itself beside the others, in page order,
    as numbers only (#169). Its links, those marked, its labels that are
    empty or a badge count alone, its links and labels that another row
    also shows, and how many other rows share the classes all its links
    carry. Two rows of the same accounts, or a row of counts, then show
    for what they are without a word of the page."""
    shown = bars[:20]
    hrefs = [{t["href"] for t in b["tabs"] if t["href"]} for b in bars]
    labels = [{t["label"].casefold() for t in b["tabs"] if t["label"]} for b in bars]
    common = []
    for b in bars:
        sets = [frozenset(t["classes"]) for t in b["tabs"]]
        common.append(frozenset.intersection(*sets) if sets else frozenset())
    facts = []
    for i, b in enumerate(shown):
        others = [j for j in range(len(bars)) if j != i]
        other_hrefs = set().union(*(hrefs[j] for j in others)) if others else set()
        other_labels = set().union(*(labels[j] for j in others)) if others else set()
        facts.append({
            "links": min(b["count"], _CENSUS_LIMIT),
            "marked": sum(1 for t in b["tabs"] if t["marked"]),
            "empty": sum(1 for t in b["tabs"] if not t["label"]),
            "counts": sum(1 for t in b["tabs"] if _COUNT_LABEL.fullmatch(t["label"])),
            "repeated_links": sum(1 for t in b["tabs"] if t["href"] in other_hrefs),
            "repeated_labels": sum(1 for t in b["tabs"]
                                   if t["label"] and t["label"].casefold() in other_labels),
            "same_classes": sum(1 for j in others if common[i] and common[j] == common[i]),
        })
    return facts


def _bar_facts(read: dict) -> dict:
    """The bars of a read as counts only, for Diagnose and a failure file."""
    shown = read["accounts"][:20]
    return {"section_rows": min(read["sections"], _CENSUS_LIMIT),
            "section_rows_with_names": min(read["mixed"], _CENSUS_LIMIT),
            "rows": min(read["bars"], _CENSUS_LIMIT),
            "links_per_row": [min(b["count"], _CENSUS_LIMIT) for b in shown],
            "marked_per_row": [sum(1 for t in b["tabs"] if t["marked"]) for b in shown],
            # Every row read, section rows too, so a switch whose words are
            # not known shows as rows of noughts. Numbers only.
            "section_labels_per_row": [min(n, _CENSUS_LIMIT) for n in read["held"][:20]],
            # Every row read, section rows too, in page order (_row_facts).
            "rows_not_read": min(read["loose"], _CENSUS_LIMIT),
            **{f"{name}_in_each_row": [r[key] for r in read["row_facts"]]
               for name, key in (("links", "links"), ("marked", "marked"),
                                 ("empty_labels", "empty"), ("count_labels", "counts"),
                                 ("same_links", "repeated_links"),
                                 ("same_labels", "repeated_labels"),
                                 ("same_classes", "same_classes"))},
            "button_links": read["buttons"],
            "button_rows": read["button_rows"],
            "script_links": read["scripts"]}


def _set_aside_home(read: dict) -> None:
    """0.72.0 read a one-account page's switch whose labels held more than
    a section word, "2 Post-Box" say, as its tabs, so it may have
    remembered one as the home account (#169). A stored home whose digest
    is that of a section's label on the page now is set aside as
    remember_home sets aside a section word's, and never one by a guess."""
    stored = _home["stored"]
    if stored and any(tab_digest(label) == stored for label in read["section_labels"]):
        _home["stored"] = ""
        _home["section"] = True


def _evaluate_tabs(page):
    return page.evaluate(_TABS_JS, dict(wrapper=_PARTS["wrapper"], rows=_PARTS["rowSelectors"],
                                        header=_PARTS["header"], mark=_TAB_MARK,
                                        maxTabs=_MAX_TABS, maxBars=_MAX_BARS))


# What a row of links that filters or sorts one list says, rather than
# naming an account: state words, "all", "read", sort words, and counts and
# years (_COUNT). A row of several is never taken for the account row when
# a label holds nothing else (_is_filter_label).
_FILTER_WORDS = _SECTION_STATE | frozenset((
    "alle", "alles", "all", "aktuelles", "gelesen", "gelesene", "gelesenen", "read", "filter",
    "sortieren", "sortiert", "sort", "datum", "date", "neueste", "älteste",
    "aelteste", "newest", "oldest", "heute", "today", "woche", "week", "monat",
    "month", "jahr", "year", "zeitraum", "period", "letzte", "letzten", "letzter",
    "letztes", "vergangene", "vergangenen", "seit", "bis", "von", "ab", "tag", "tage",
    "tagen", "wochen", "monate", "monaten", "jahre", "jahren", "quartal", "quartale",
    "last", "past", "since", "from", "to", "days", "day", "weeks", "months", "years",
    "quarter", "quarters", "anzeigen", "zeigen", "nur", "ohne", "mit", "show", "only",
    "with", "without", "aufsteigend", "absteigend", "ascending", "descending",
    "zuerst", "first", "nach", "by"))
# Month names, a filter's only beside a year or a count ("Mai 2025"), since
# alone some are first names ("August", "Mai", "Jan").
_MONTH_WORDS = frozenset((
    "januar", "jänner", "februar", "märz", "maerz", "april", "mai", "juni", "juli",
    "august", "september", "oktober", "november", "dezember", "january", "february",
    "march", "may", "june", "july", "october", "december",
    "jan", "feb", "mär", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "okt", "oct",
    "nov", "dez", "dec"))


# A year range as a filter writes it, "2024-2025" or "24-25" (a slash splits
# tokens, so "2024/25" is two counts already).
_YEAR_RANGE = re.compile(r"\d{2,4}(?:-\d{2,4})+")


def _is_filter_label(label: str) -> bool:
    """Whether a label holds only filter words and counts (_FILTER_WORDS),
    so names no account, a month name counting only beside a year or a
    count (_MONTH_WORDS). A label with no token at all is one too."""
    text = str(label or "").translate(_HYPHENS).casefold()
    tokens = [t for t in (t.strip("-") for t in _TOKEN.findall(text)) if t]
    numbers = [t for t in tokens if _COUNT.fullmatch(t) or _YEAR_RANGE.fullmatch(t)]
    return all(t in numbers or t in _FILTER_WORDS or (numbers and t in _MONTH_WORDS)
               for t in tokens)


def _the_account_row(read: dict) -> Optional[dict]:
    """_chosen_row, and the rows passed over are counted for Discover to say
    (rows_passed_over). Only when the person turned the setting on."""
    bar = _chosen_row(read)
    if bar is not None:
        _passed["rows"] = max(_passed["rows"], len(read["accounts"]) - 1)
    return bar


def _chosen_row(read: dict) -> Optional[dict]:
    """Of several rows that are not section switches, the one row with at
    least two links and exactly one of them shown selected, by the same
    evidence _selected_of reads (a marker, else a class that alone sets one
    link apart), only when exactly one row is so (#169). None when a row was
    left unread or kept short of its links, or links lie outside the rows,
    since an unread one could be the switcher or hold more accounts. None
    too when a label of that row holds only filter words (_is_filter_label),
    since a filter's row marks its current link the way a switcher does
    and may stand beside an account row that marks none."""
    accounts = read["accounts"]
    if read["bars"] != len(accounts) or read["loose"]:
        return None
    # A row drawn as ing-buttons is counted apart (button_rows), never read,
    # and may be the switcher or hold more accounts, so a page showing one,
    # or one whose buttons were not counted, is not chosen from either.
    if read["button_rows"] != 0:
        return None
    if any(b["count"] != len(b["tabs"]) for b in accounts):
        return None
    found = [b for b in accounts
             if b["count"] >= 2 and _selected_of(b["tabs"]) is not None]
    if len(found) != 1:
        return None
    # Every other row shows no link marked at all, so a row whose selection
    # cannot be told (two marked, say) is never passed over as not one.
    if any(t["marked"] for b in accounts if b is not found[0] for t in b["tabs"]):
        return None
    if any(_is_filter_label(t["label"]) for t in found[0]["tabs"]):
        return None
    return found[0]


def _tabs_or_why(page) -> tuple:
    """The account tabs above the list on screen, as ({"labels", "hrefs",
    "selected", "list"}, ""), with no labels when the list shows no tab bar,
    or (None, why) for anything not read as one tab bar of accounts. ING's
    section switch is no tab bar (is_section). The why names no tab, since
    a tab's label is a person's name. A tab that ING answers as signed out
    raises SessionExpired."""
    _last_facts.clear()
    try:
        seen = _evaluate_tabs(page)
    except Exception as e:
        log.info("the account tabs could not be read: %s", type(e).__name__)
        if looks_signed_out(page):
            raise SessionExpired("ING shows its sign-in page") from None
        return None, _noted("the account tabs could not be read")
    read = _read_bars(seen)
    if read is None:
        return None, _noted(_STRANGE)
    _last_facts.update(_bar_facts(read))
    # Which list the bars were read on, a fixed word (_list_area).
    try:
        area = _list_area(page.url or "")
    except Exception:
        area = None
    _last_facts["read_on"] = Fixed(area or "other")
    _set_aside_home(read)
    if read["mixed"]:
        # Never read as accounts, a section link among them, and never
        # passed over in silence either.
        return None, _noted(_SECTION_MIXED)
    if read["bars"] == 0:
        return {"labels": [], "hrefs": [], "selected": None, "list": read["list"]}, ""
    if read["bars"] > 1:
        # Choosing one row among several is the person's to turn on
        # (read_marked_account_row), so with it off the page is refused as
        # ever, and said when a row would have been chosen.
        if not _marked_row["on"]:
            # Offered only for a row the setting would then read.
            offer = _chosen_row(read)
            if offer is not None and not _row_refusal(offer):
                _marked_row["offered"] = True
            return None, _noted("the Postbox shows more than one row of account tabs")
        bar = _the_account_row(read)
        if bar is None:
            return None, _noted("the Postbox shows more than one row of account tabs")
    else:
        bar = read["accounts"][0]
    why = _row_refusal(bar)
    if why:
        return None, _noted(why)
    tabs = bar["tabs"]
    return {"list": True, "labels": [t["label"] for t in tabs],
            "hrefs": [t["href"] for t in tabs], "selected": _selected_of(tabs)}, ""


def _row_refusal(bar: dict) -> str:
    """Why a row of tabs is not read as accounts, or "" when it is: too
    many tabs, a label with no readable name or one that is no account's,
    a name that leaves no folder, or two alike."""
    if bar["count"] > _MAX_TABS:
        return "the Postbox shows more account tabs than this app reads"
    labels = [t["label"] for t in bar["tabs"]]
    if any(not label or len(label) > 120 for label in labels):
        return "an account tab carries no name this app reads"
    if any(_TAB_REFUSED.search(label) for label in labels):
        return "the account tabs hold a link that is not an account's"
    folders = [tab_folder(label) for label in labels]
    # A folder the core takes as it stands, so a record keeps it for good
    # (storage._account_folder_of reads it again by the same rule).
    if any(not f or tab_folder(f) != f for f in folders):
        return "an account tab's name leaves no folder name"
    if (len({label.casefold() for label in labels}) != len(labels)
            or len({folder_key(f) for f in folders}) != len(folders)):
        return "two account tabs carry the same name"
    return ""


def survey_tab_facts(page) -> dict:
    """The tab facts a failure file keeps (_bar_facts and read_on), of the
    page on screen, for the support report Diagnose writes (#169). Numbers
    and fixed words only, under failure's twenty keys a level. Nothing is
    decided from them, and {} when the tabs cannot be read at all."""
    try:
        read = _read_bars(_evaluate_tabs(page))
    except Exception:
        return {}
    if read is None:
        return {}
    facts = _bar_facts(read)
    try:
        area = _list_area(page.url or "")
    except Exception:
        area = None
    facts["read_on"] = Fixed(area or "other")
    return facts


def account_tabs(page) -> dict:
    """The account tabs above the list on screen (_tabs_or_why). Raises
    ListStopped for anything not read as one tab bar of accounts."""
    bar, why = _tabs_or_why(page)
    if bar is None:
        raise ListStopped(why)
    return bar


def _check_home(label: str) -> None:
    """The tab the list's plain address opens on is the one it opened on
    before, in this run and the last. Another would have its documents
    filed as the home account's."""
    mine = tab_digest(label)
    expected = _home["stored"] or _home["seen"]
    if expected and mine != expected:
        raise ListStopped(_HOME_MOVED)
    _home["seen"] = _home["seen"] or mine


def _on_banking_host(url: str) -> bool:
    """Whether an address is https on the banking host itself, never one of
    its subdomains, as _list_area holds a page to."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname == HOST and is_safe_url(url)


def _safe_tab(href: str, source: str) -> bool:
    """Whether a tab's link is one to follow: https on the banking host, to
    the list's own page with a query, and with no word of an address that
    changes something (_safe_download)."""
    try:
        parts = urlsplit(href or "")
    except ValueError:
        return False
    return (_list_area(href) == source and bool(parts.query) and _safe_download(href))


def _home_bar(page, *, require_readable: bool = False) -> Optional[dict]:
    """The tabs on a list just opened by its plain address, the home account
    checked against the one remembered, or None when the tabs cannot be
    read.

    The plain address opens the first account (MelleD, #169). So while no
    account tab has ever been read, here or in an earlier run, tabs this
    app cannot read leave the home account read as it always was, and why
    is noted for Discover to say (tabs_not_read). Once one has been read, or
    this run has followed another account's tab, which the site may keep
    shown, tabs that cannot be read stop the list instead, since the page
    may show another account. So does a list shown with no tab bar at all,
    since a hidden tab or a bar drawn late reads as none, and the signed-in
    site may still show the account an earlier run followed. A named home
    folder also requires readable tabs: without them a child name cannot
    be ruled out. A list genuinely without tabs remains valid."""
    bar, why = _tabs_or_why(page)
    # A tab followed in this run was read first, so it is seen as well. Read
    # after the tabs, which may set aside a home that was a section's.
    known = bool(_home["stored"] or _home["seen"])
    if bar is None:
        if known or require_readable:
            raise ListStopped(why)
        _tabs_note.append(why)
        return None
    if not bar["labels"]:
        if not known:
            return bar
        raise ListStopped(_TABS_GONE)
    if bar["selected"] is None:
        if known or require_readable:
            raise ListStopped(_noted(_NOT_TOLD))
        _tabs_note.append(_noted(_NOT_TOLD))
        return None
    _check_home(bar["labels"][bar["selected"]])
    return bar


def _enter_account(page, source: str, tab: str, *, require_readable: bool = False) -> Optional[str]:
    """With `source`'s list opened by its plain address, have `tab`'s list
    on screen and return the query of the tab link followed, or None for
    the home account. The plain address opens the home account, and a tab
    followed lands with exactly that tab selected among the same tabs in the
    same order. Any other answer raises ListStopped before the list is read.
    For the home account, tabs that cannot be read leave it read as it
    always was unless a named home folder is required (_home_bar)."""
    if not tab:
        _home_bar(page, require_readable=require_readable)
        return None
    bar = account_tabs(page)
    if not bar["labels"]:
        raise ListStopped("the Postbox no longer shows the account tabs")
    if bar["selected"] is None:
        raise ListStopped("which account tab is selected cannot be told")
    _check_home(bar["labels"][bar["selected"]])
    mine = [i for i, label in enumerate(bar["labels"]) if label == tab]
    if len(mine) != 1 or mine[0] == bar["selected"]:
        raise ListStopped("the Postbox no longer shows that account's tab")
    href = bar["hrefs"][mine[0]]
    if not _safe_tab(href, source):
        raise ListStopped("an account tab links to an address this app does not follow")
    blocked = []

    def keep_on_host(route):
        # A navigation to another host that the page starts while the tab
        # opens, by a script or a meta refresh, is never requested. A server
        # redirect is not seen here: Playwright calls a route only for the
        # first address of a redirect chain, so a redirect is caught only by
        # the landing checks below, after it was followed, as for every
        # navigation of this app.
        # Only the tab's own page, never a frame inside it: a frame of
        # another host (a consent box, say) is the page's as ever, and the
        # landing checks below read only the page itself.
        request = route.request
        try:
            main = request.frame == page.main_frame
        except Exception:
            main = True
        if main and request.is_navigation_request() and not _on_banking_host(request.url):
            blocked.append(True)
            route.abort()
        else:
            # fallback, not continue_, so a route the context holds still answers
            route.fallback()

    try:
        page.route("**/*", keep_on_host)
    except Exception as e:
        log.info("an account tab could not be guarded: %s", type(e).__name__)
        raise ListStopped("an account tab did not open") from None
    try:
        try:
            page.goto(href, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
        except Exception as e:
            log.info("an account tab did not open: %s", type(e).__name__)
            if blocked:
                raise ListStopped("an account tab opened another page") from None
            if looks_signed_out(page):
                raise SessionExpired("ING shows its sign-in page") from None
            raise ListStopped("an account tab did not open") from None
    finally:
        try:
            page.unroute("**/*", keep_on_host)
        except Exception:
            pass
    if blocked:
        raise ListStopped("an account tab opened another page")
    if looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    if _list_area(page.url or "") != source:
        raise ListStopped("an account tab opened another page")
    now = account_tabs(page)
    if not now["labels"]:
        raise ListStopped("the Postbox no longer shows the account tabs")
    if now["labels"] != bar["labels"] or now["selected"] != mine[0]:
        raise ListStopped("the account shown is not the one whose tab was followed")
    return urlsplit(href).query


def _flat(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _look(page, scroll: bool) -> dict:
    """The rows on screen as _ROWS_JS reads them, checked for shape. A tab
    gone to sign-in raises SessionExpired, and an answer this app cannot
    read raises ListStopped."""
    try:
        seen = page.evaluate(_ROWS_JS, dict(_PARTS, **_READING, scroll=bool(scroll)))
    except Exception as e:
        log.info("the Postbox rows could not be read: %s", type(e).__name__)
        if looks_signed_out(page):
            raise SessionExpired("ING shows its sign-in page") from None
        raise ListStopped("the Postbox rows could not be read") from None
    flags = ("table_present", "settled", "truncated", "empty")
    if (not isinstance(seen, dict) or any(type(seen.get(k)) is not bool for k in flags)
            or type(seen.get("pagination")) is not int or seen["pagination"] < 0
            or not isinstance(seen.get("rows"), list) or len(seen["rows"]) > _ROW_LIMIT):
        raise ListStopped(_STRANGE)
    rows = []
    for r in seen["rows"]:
        if (not isinstance(r, dict)
                or any(type(r.get(k)) is not str for k in ("kind", "subject", "date"))
                or type(r.get("unread")) is not bool or not isinstance(r.get("hrefs"), list)
                or len(r["hrefs"]) > _MAX_LINKS + 1
                or any(type(h) is not str or not h or len(h) > 8192 for h in r["hrefs"])):
            raise ListStopped(_STRANGE)
        rows.append({"kind": _flat(r["kind"]), "subject": _flat(r["subject"]),
                     "date": _flat(r["date"]), "unread": r["unread"],
                     "hrefs": list(r["hrefs"])})
    out = {k: seen[k] for k in flags}
    out.update(pagination=seen["pagination"], rows=rows)
    return out


# Words an address that changes something would carry. A download link that
# carries any of them is not followed, whatever its label says.
_LINK_REFUSES = ("logout", "signout", "abmeld", "lösch", "loesch", "delete", "remove",
                 "entfern", "archivier", "verschieb", "moveto", "gelesen", "markier",
                 "markasread", "mark-as", "asread", "unread", "überweis", "ueberweis",
                 "transfer", "zahlung", "payment", "einstellung", "setting", "kündig",
                 "kuendig", "sperr")
# Words refused only where they stand alone, as "archive" in an action.
_LINK_REFUSES_ALONE = frozenset(("archive", "move", "read"))


def _safe_download(href: str) -> bool:
    """Whether a row's download address is one to fetch: https on the
    banking host, under /app/, with no word of an address that changes
    something in it, as written or decoded."""
    try:
        parts = urlsplit(href or "")
    except ValueError:
        return False
    if (parts.scheme != "https" or parts.hostname != HOST or parts.username
            or parts.password or not is_safe_url(href) or not parts.path.startswith("/app/")):
        return False
    said = parts.path + "?" + parts.query
    for text in (said, unquote(said)):
        low = text.lower()
        if any(word in low for word in _LINK_REFUSES):
            return False
        if _LINK_REFUSES_ALONE & set(re.split(r"[^a-z0-9]+", low)):
            return False
    return True


# Why a row that might be a document is passed over.
SKIPS = ("unread", "no_link", "unclear", "refused")


# The holder applies the maximum-period filter; we only observe its response.
def _manual_identity(page, tab: str, source: str = "postbox", *,
                     allow_other_view: bool = False) -> Optional[tuple]:
    if looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    if detect_security_challenge(page):
        raise ListStopped("ING shows a security challenge")
    if source not in _AREAS or _list_area(page.url or "") != source:
        if allow_other_view:
            return None
        raise ListStopped("the manual period needs the requested Postbox or archive on screen")
    bar = account_tabs(page)
    labels, selected = bar["labels"], bar["selected"]
    known = _home["stored"] or _home["seen"]
    if not labels:
        if known or tab:
            raise ListStopped(_TABS_GONE)
    else:
        if selected is None:
            raise ListStopped(_noted(_NOT_TOLD))
        if not known:
            raise ListStopped("the account selected for the manual period cannot be verified")
        homes = [i for i, label in enumerate(labels) if tab_digest(label) == known]
        if len(homes) != 1:
            raise ListStopped(_HOME_MOVED)
        if ((not tab and selected != homes[0])
                or (tab and (selected == homes[0] or labels[selected] != tab))):
            if allow_other_view:
                return None
            raise ListStopped("the account shown is not the one requested")
    return tuple(labels), selected


def _manual_view_matches(page, tab: str, source: str = "postbox") -> bool:
    if looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    if detect_security_challenge(page):
        raise ListStopped("ING shows a security challenge")
    # Without a known home, do not infer it from whatever child tab the
    # person happened to leave selected. Bootstrap through the plain URL.
    if not (_home["stored"] or _home["seen"]):
        return False
    # Only an ordinary other view may be reopened. An unreadable identity,
    # a missing remembered home or a security challenge stops the list.
    return _manual_identity(page, tab, source, allow_other_view=True) is not None


def _manual_filter_request_is_max(request, source: str) -> Optional[bool]:
    """Whether the mapped form asks for the full list, or None for other requests."""
    try:
        if (source not in _AREAS or request.method != "POST" or request.resource_type != "xhr"
                or _list_area(request.url) != source or not _safe_download(request.url)
                or request.redirected_from is not None):
            return None
        data = request.post_data or ""
        if len(data) > 4096:
            return None
        fields = parse_qs(data, keep_blank_values=True, strict_parsing=True)
        if fields.get("erweiterterFilter:filtern") != ["1"]:
            return None
        return fields == {
            "betreff": [""],
            "erweiterterFilter:zeitraum:zeitraum": ["MONATE120"],
            "erweiterterFilter:kontenFilter": ["0"],
            "erweiterterFilter:dokumentArten": ["0"],
            "erweiterterFilter:filtern": ["1"],
        }
    except Exception:
        return None


def _is_manual_filter_response(response, source: str) -> bool:
    try:
        return (_list_area(response.url) == source and _safe_download(response.url)
                and response.status == 200
                and "xml" in response.headers.get("content-type", "").lower())
    except Exception:
        return False


def _list_element(page):
    header = _PARTS["header"]
    rows = [f"{selector}:not({header}, {header} *)" for selector in _PARTS["rowSelectors"]]
    # An empty list has only its body to replace. The header can stay in place.
    for selector in (*rows, ".ibbr-table-body", _PARTS["wrapper"]):
        first = page.locator(selector).first
        if first.count():
            return first.element_handle(timeout=5000)
    return None


def _manual_refresh(page, tab: str, source: str, *, required: bool, scroll: bool) -> tuple:
    """Read the settled list after waiting for the holder's filter."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    identity = _manual_identity(page, tab, source)
    origin, address = _document_origin(page), page.url
    where = "Postbox archive" if source == "archive" else "Postbox"
    seconds = 120 if required else 15
    try:
        previous = _list_element(page)
        started, finished = {}, set()

        def note(request):
            is_max = _manual_filter_request_is_max(request, source)
            if is_max is not None and request.frame == page.main_frame:
                started[request] = is_max

        def done(request):
            if request in started:
                finished.add(request)

        def matching(response):
            return started.get(response.request, False) and _is_manual_filter_response(response, source)

        page.on("request", note)
        page.on("requestfinished", done)
        try:
            try:
                with page.expect_response(matching, timeout=seconds * 1000) as pending:
                    print(f"\nING: for ten years in the open {where}, clear search, choose all accounts")
                    print("and document types, select max. Zeitraum (10 Jahre), and press")
                    fallback = "" if required else " or leave the default range"
                    print(f"Filter anwenden yourself within {seconds} seconds{fallback}.", flush=True)
                response = pending.value
            except PlaywrightTimeout:
                if required:
                    raise
                if started:
                    raise ListStopped("the filter changed during the manual read")
                seen = _look(page, scroll)
                if started:
                    raise ListStopped("the filter changed during the manual read")
                return dict(identity=identity, origin=origin, page_url=address,
                            element=None, filtered=False), seen
            # The response event only tells us the headers arrived.
            deadline = _time.monotonic() + 15
            while response.request not in finished:
                if _time.monotonic() >= deadline:
                    raise ListStopped("the manually filtered list did not finish loading")
                page.wait_for_timeout(100)
            page.wait_for_timeout(1500)
            if previous is None or not previous.evaluate("el => !el.isConnected"):
                raise ListStopped(f"the old {where} table was not replaced by the manual response")
            element = _list_element(page)
            if element is None:
                raise ListStopped(f"the filtered {where} list could not be identified")
            view = dict(identity=identity, origin=origin, page_url=page.url, element=element, filtered=True)
            seen = _look(page, scroll)
            _check_manual_view(page, source, tab, view)
            if len(started) != 1:
                raise ListStopped("another filter request appeared during the manual read")
            return view, seen
        finally:
            page.remove_listener("requestfinished", done)
            page.remove_listener("request", note)
    except (ListStopped, SessionExpired):
        raise
    except Exception:
        if looks_signed_out(page):
            raise SessionExpired("ING shows its sign-in page") from None
        raise ListStopped(f"no confirmed manual maximum-period response arrived for the {where}") from None


# Pin the complete listing's account tabs and rows during grouped downloads.
# Only the active view can reuse a confirmed GET.
_guarded_batch = None
_FILTER_FIELDS = [
    ("betreff", ""),
    ("erweiterterFilter:zeitraum:zeitraum", "MONATE120"),
    ("erweiterterFilter:kontenFilter", "0"),
    ("erweiterterFilter:dokumentArten", "0"),
]
_FILTER_STATE_JS = r"""fields => fields.every(([name, expected]) => {
  const elements = Array.from(document.getElementsByName(name))
    .filter(el => el.tagName === 'SELECT' || el.tagName === 'INPUT');
  return elements.length === 1 && elements[0].value === expected;
})"""


def _view_key(page, source, tab, config):
    return page, source, tab, bool((config or {}).get("include_unread", True))


def _filter_is_max(page) -> bool:
    try:
        return page.evaluate(_FILTER_STATE_JS, _FILTER_FIELDS) is True
    except Exception:
        return False


# The period a list covers, as last-listing.json keeps it for Resume.
ONE_YEAR = "one_year"
TEN_YEARS = "ten_years"
UNKNOWN_PERIOD = "unknown"
_PERIOD_FIELD = "erweiterterFilter:zeitraum:zeitraum"
# ING's choices by their value and by their words. MONATE120 is mapped from
# the form (#403) and the words from its menu (#378). MONATE12 is taken from
# how ING writes the others.
_PERIODS = {"MONATE12": ONE_YEAR, "1 jahr": ONE_YEAR,
            "MONATE120": TEN_YEARS, "max. zeitraum (10 jahre)": TEN_YEARS}
# Reads the control and changes nothing. `loaded` says whether the choice is
# still the one the page came with.
_PERIOD_JS = r"""name => {
  const found = Array.from(document.getElementsByName(name));
  if (found.length !== 1 || found[0].tagName !== "SELECT" || found[0].multiple) return null;
  const options = Array.from(found[0].options);
  const now = options[found[0].selectedIndex];
  if (!now) return null;
  const marked = options.filter(o => o.defaultSelected);
  const first = marked.length ? marked[marked.length - 1] : options[0];
  return {value: now.value, label: now.textContent || "", loaded: now === first};
}"""


def period_shown(page, just_loaded: bool = False) -> str:
    """The period ING's own control shows as selected, ONE_YEAR, TEN_YEARS
    or UNKNOWN_PERIOD for any other, a control that is not there or one
    whose value and words disagree. Nothing is pressed or chosen.

    The control changes when the holder chooses, before they apply it. So
    for a list just opened (`just_loaded`) only the choice the page came
    with says what the rows cover. A filter the holder applied replaces the
    rows and not the page, so on a page as it stands ten years counts either
    way, and one year only as the page came. A year put back there may stand
    over ten years of rows."""
    try:
        seen = page.evaluate(_PERIOD_JS, _PERIOD_FIELD)
    except Exception as e:
        log.info("the period could not be read: %s", type(e).__name__)
        return UNKNOWN_PERIOD
    if (not isinstance(seen, dict) or type(seen.get("loaded")) is not bool
            or any(type(seen.get(k)) is not str for k in ("value", "label"))):
        return UNKNOWN_PERIOD
    said = {_PERIODS[k] for k in (seen["value"], _flat(seen["label"]).lower()) if k in _PERIODS}
    if len(said) != 1:
        return UNKNOWN_PERIOD
    period = said.pop()
    if not seen["loaded"] and (just_loaded or period != TEN_YEARS):
        return UNKNOWN_PERIOD
    return period


def _document_origin(page):
    v = page.evaluate("() => performance.timeOrigin")
    if type(v) not in (int, float) or not 0 < v < 1e15:
        raise ListStopped("the browser document could not be identified")
    return v


def _view_sample(area: dict) -> tuple:
    """Every candidate, including skipped rows and their order. No URL or
    account name is written outside this process."""
    candidates = area["candidates"]
    metadata = tuple((r["kind"], r["subject"], r["date_text"], r["date"],
                      r["unread"], r["skip"], r["sig"], r["rank"], r["group"],
                      len(r["hrefs"])) for r in candidates)
    links = {(r["sig"], r["rank"]): r["hrefs"][0] for r in area["rows"]}
    return metadata, links


def _check_new_view(before: tuple, after: tuple, read_row: Optional[int] = None) -> None:
    # A successful fetch may mark exactly its own row as read.
    expected = before[0]
    if expected != after[0]:
        if (read_row is not None and 0 <= read_row < len(expected)
                and expected[read_row][4] is True and expected[read_row][5] == ""):
            row = expected[read_row]
            expected = expected[:read_row] + (row[:4] + (False,) + row[5:],) + expected[read_row + 1:]
        if expected != after[0]:
            raise ListStopped("the filtered list changed. Run Discover again before downloading")


def _check_manual_view(page, source, tab, view):
    try:
        if (not view or page.url != view["page_url"]
                or _document_origin(page) != view["origin"]
                or (view["filtered"] and not _filter_is_max(page))
                or _manual_identity(page, tab, source) != view["identity"]
                or (view["element"] is not None and view["element"].evaluate("el => !el.isConnected"))):
            raise ListStopped("the account, filter or browser document changed during the manual read")
    except (ListStopped, SessionExpired):
        raise
    except Exception:
        raise ListStopped("the manually filtered view could not be checked") from None


def _safe_list_get(address, source):
    try:
        parts = urlsplit(address or "")
        return (source in _AREAS and len(address) <= 8192
                and parts.netloc == HOST and "#" not in address
                and _list_area(address) == source and _safe_download(address)
                and re.fullmatch(
                    r"/app/postbox(?:/postbox(?:_archiv)?)?/?(?:;jsessionid=[A-Za-z0-9._-]+)?",
                    parts.path) is not None
                and not any(ch.isspace() or ord(ch) < 32 for ch in address))
    except (TypeError, ValueError):
        return False


def _list_html(headers):
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    disposition = headers.get("content-disposition", "").split(";", 1)[0].strip().lower()
    return content_type == "text/html" and disposition in ("", "inline")


def _confirmed_list_response(page, response, address):
    request = response.request
    return (request.method == "GET" and request.resource_type == "document"
            and request.is_navigation_request() and request.frame == page.main_frame
            and request.url == response.url == address and request.redirected_from is None
            and request.post_data is None and response.status == 200
            and not response.from_service_worker and _list_html(response.headers))


def _read_get_view(page, source, tab, config, previous, address, scroll):
    view = dict(previous, page_url=address, origin=_document_origin(page),
                element=_list_element(page), address=address)
    if view["origin"] == previous["origin"] or view["element"] is None:
        raise ListStopped("the list GET did not open a new Postbox table")
    _check_manual_view(page, source, tab, view)
    area = _checked_area(_look(page, scroll), source, config, opened=True)
    _check_manual_view(page, source, tab, view)
    if any(address in row["hrefs"] for row in area["candidates"]):
        raise ListStopped("the list address also appeared as a document action")
    sample = _view_sample(area)
    _check_new_view(previous["sample"], sample, previous.get("read_row"))
    view["sample"] = sample
    view.pop("read_row", None)
    return view, area


def _confirm_list_get(page, source, tab, config, previous, scroll):
    """Observe a holder reload of the filtered list before replaying its GET."""
    address = previous["page_url"]
    if not _safe_list_get(address, source) or address in previous["sample"][1].values():
        raise ListStopped("the filtered list address was refused by the GET guard")
    query = urlsplit(address).query
    # A child tab's opaque callback can stay in the address bar.
    if tab and query and previous.get("account_query") in (None, query):
        raise AccountListStopped("the child account has no confirmed list address. "
                                 "Apply the maximum-period filter again on the next run")
    started, finished = set(), set()

    def note(request):
        if request.is_navigation_request() and request.frame == page.main_frame:
            started.add(request)

    def done(request):
        if request in started:
            finished.add(request)

    page.on("request", note)
    page.on("requestfinished", done)
    try:
        with page.expect_response(lambda response: response.request in started, timeout=120000) as pending:
            print("ING: to reuse this filter for the remaining downloads, press Ctrl+F5 yourself "
                  "in this view. Cancel any form resubmission prompt.", flush=True)
        response = pending.value
        if _redirects_to_sign_in(address, response.status, response.headers):
            raise SessionExpired("ING shows its sign-in page")
        if not _confirmed_list_response(page, response, address):
            raise ListStopped("the holder's reload did not return the filtered list as a GET")
        deadline = _time.monotonic() + 15
        while response.request not in finished:
            if _time.monotonic() >= deadline:
                raise ListStopped("the confirmed list GET did not finish loading")
            page.wait_for_timeout(100)
        page.wait_for_load_state("domcontentloaded", timeout=30000)
        view, _ = _read_get_view(page, source, tab, config, previous, address, scroll)
        if started != {response.request}:
            raise ListStopped("another list request appeared during GET confirmation")
        return view
    except SessionExpired:
        raise
    except Exception as e:
        if _refresh_shows_sign_in(page):
            raise SessionExpired("ING shows its sign-in page") from None
        if isinstance(e, ListStopped):
            raise
        raise ListStopped("the filtered list GET could not be confirmed") from None
    finally:
        page.remove_listener("requestfinished", done)
        page.remove_listener("request", note)


class _ExactListGet:
    """Allow one exact GET and reject redirects before the browser follows them."""
    def __init__(self, page, address):
        self.page, self.address = page, address
        self.session = None
        self.request_id = self.network_id = None
        self.accepted = self.fresh = self.refused = self.signed_out = False
        self.cached = set()
        self.closing = False

    def __enter__(self):
        self.session = self.page.context.new_cdp_session(self.page)
        try:
            self.frame = self.session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
            self.session.on("Fetch.requestPaused", self._paused)
            self.session.on("Network.responseReceived", self._response)
            self.session.on("Network.requestServedFromCache", self._cached)
            self.session.send("Network.enable")
            self.session.send("Network.setCacheDisabled", {"cacheDisabled": True})
            self.session.send("Network.setBypassServiceWorker", {"bypass": True})
            self.session.send("Fetch.enable", {"patterns": [
                {"urlPattern": "*", "requestStage": "Request"},
                {"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"},
            ]})
        except Exception:
            self.session.detach()
            raise
        return self

    def _paused(self, event):
        request = event["request"]
        request_id = event["requestId"]
        frame = event.get("frameId")
        if self.closing or event["resourceType"] != "Document" or (frame and frame != self.frame):
            # The refresh needs only the list itself. A frame embedded in the
            # list loads as a Document too. It is blocked like an image or a
            # script, and says nothing against the list around it.
            self._block(request_id)
            return
        exact = (frame == self.frame and request.get("method") == "GET"
                 and request.get("url") == self.address and not request.get("hasPostData")
                 and "postData" not in request and not event.get("redirectedRequestId"))
        network_id = event.get("networkId")
        if "responseStatusCode" in event or "responseErrorReason" in event:
            headers = {h["name"].lower(): h["value"] for h in event.get("responseHeaders", ())}
            if (exact and request_id == self.request_id and _redirects_to_sign_in(
                    self.address, event.get("responseStatusCode"), headers)):
                self.signed_out = True
            allowed = (exact and not self.accepted and request_id == self.request_id
                       and network_id == self.network_id and event.get("responseStatusCode") == 200
                       and not event.get("responseErrorReason") and _list_html(headers))
            self.accepted = allowed
        else:
            allowed = exact and self.request_id is None and bool(network_id)
            if allowed:
                self.request_id, self.network_id = request_id, network_id
        if allowed:
            try:
                self.session.send("Fetch.continueRequest", {"requestId": request_id})
            except Exception:
                self.refused = True
        else:
            self.refused = True
            self._block(request_id)

    def _block(self, request_id):
        """Refuse one paused request. It may be gone already, or the guard
        may be closing, and an event handler has no caller to tell. A block
        that fails for any other reason leaves the list unverified."""
        try:
            self.session.send("Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"})
        except Exception as e:
            if not self.closing and "Invalid InterceptionId" not in str(e):
                self.refused = True

    def _response(self, event):
        if event.get("requestId") != self.network_id:
            return
        response = event["response"]
        self.fresh = (response.get("url") == self.address and response.get("status") == 200
                      and not any(response.get(key) for key in
                                  ("fromDiskCache", "fromServiceWorker", "fromPrefetchCache")))

    def _cached(self, event):
        self.cached.add(event.get("requestId"))

    def verified(self):
        return self.accepted and self.fresh and not self.refused and self.network_id not in self.cached

    def __exit__(self, exc_type, _exc, _traceback):
        # Events already on their way still arrive below. The guard answers
        # none of them with a yes.
        self.closing = True
        try:
            if exc_type is not None or self.refused:
                self.session.send("Page.stopLoading")
            self.session.send("Fetch.disable")
            self.session.send("Network.setBypassServiceWorker", {"bypass": False})
            self.session.send("Network.setCacheDisabled", {"cacheDisabled": False})
            self.session.send("Network.disable")
        finally:
            self.session.detach()


def _refresh_confirmed_list(page, source, tab, config, previous, scroll):
    guard = None
    try:
        if "address" not in previous:
            previous = _confirm_list_get(page, source, tab, config, previous, scroll)
        address = previous["address"]
        if address != previous["page_url"] or not _safe_list_get(address, source):
            raise ListStopped("the confirmed list address was refused by the GET guard")
        with _ExactListGet(page, address) as guard:
            response = page.goto(address, wait_until="domcontentloaded", timeout=30000)
            if not guard.verified() or not _confirmed_list_response(page, response, address):
                raise ListStopped("the list GET did not return the confirmed Postbox page")
            view, area = _read_get_view(page, source, tab, config, previous, address, scroll)
            if not guard.verified():
                raise ListStopped("the exact list GET could not be verified")
        return view, area
    except SessionExpired:
        raise
    except Exception as e:
        if (guard is not None and guard.signed_out) or _refresh_shows_sign_in(page):
            raise SessionExpired("ING shows its sign-in page") from None
        if isinstance(e, ListStopped):
            raise
        raise ListStopped("the confirmed list GET was refused or could not be completed") from None


def _active_manual_view(page, source, tab, config):
    batch = _guarded_batch
    if batch and batch["active"] == _view_key(page, source, tab, config):
        return batch["view"]
    return None


def _assert_current_view(page, source, tab, config):
    view = _active_manual_view(page, source, tab, config)
    if view is not None:
        _check_manual_view(page, source, tab, view)


def manual_views_read() -> bool:
    return bool(_listing.get("manual_views"))


@contextmanager
def guarded_download_batch(page, config):
    """Keep whole-list numbering while downloading groups in this run."""
    global _guarded_batch
    if (_guarded_batch is not None
            or _listing.get("page") is not page or _listing.get("rows") is None
            or _listing.get("key") != _listing_key(config)):
        raise ListStopped("a complete current guarded discovery is required")
    snapshots = _listing.get("manual_views", {})
    rows = _listing["rows"]
    _guarded_batch = {"page": page, "key": _listing_key(config), "rows": rows,
                      "snapshots": snapshots, "active": None, "view": None,
                      "on_screen": _listing.get("manual_on_screen")}
    try:
        yield
    finally:
        _guarded_batch = None
        for key in ("rows", "page", "key", "at", "manual_views", "manual_on_screen"):
            _listing.pop(key, None)


def activate_guarded_download_area(page, source, tab, config):
    """Keep a confirmed filter on screen or ask again when changing lists."""
    key = _view_key(page, source, tab, config)
    batch = _guarded_batch
    if (not batch or batch["page"] is not page or batch["key"] != _listing_key(config)
            or not any((r["source"], r.get("tab") or "") == (source, tab) for r in batch["rows"])):
        raise ListStopped("the requested download list was not in discovery")
    batch.update(active=None, view=None)
    on_screen = batch.pop("on_screen", None)
    if on_screen is not None and on_screen[0] == key:
        view = on_screen[1]
        _check_manual_view(page, source, tab, view)
        batch.update(active=key, view=view)
    elif key in batch["snapshots"]:
        _read_area(page, source, config, again=True, tab=tab, manual=True)
    else:
        batch["active"] = key


def guarded_download_page(config):
    """The tab with a confirmed manual view for this download group."""
    batch = _guarded_batch
    if batch is None:
        return None
    if batch["active"] is None or batch["key"] != _listing_key(config):
        raise ListStopped("no active guarded download list")
    page, source, tab, _ = batch["active"]
    view = batch["view"]
    if view is None:
        return None
    _check_manual_view(page, source, tab, view)
    return page


def _rows_again(page, source: str, settings: Optional[dict], tab: str = "") -> list:
    """Read the whole list again after one of its documents was refused."""
    area = _read_area(page, source, settings, again=True, tab=tab)
    return area["rows"]


def _read_area(page, source: str, config: Optional[dict] = None, navigate: bool = True,
               scroll: bool = True, again: bool = False, tab: str = "",
               just_opened: bool = False, manual: bool = False) -> dict:
    """One list, "postbox" or "archive", read whole or not at all.

    Every row that might be a document comes back among the candidates,
    with why it is passed over if it is: marked unread, no download link,
    more than one, or a link this app does not follow. Rows alike in type,
    subject and date are told apart by their place among those alike
    (rank), which is all the page says of them. The rest, with a date,
    are its documents. Anything not read whole raises ListStopped. With
    `again`, the list is opened by its own address even when it is on
    screen already.

    A list with no rows that shows ING's notice that nothing matches is
    read as empty only after opening its own address or observing a
    successful verified maximum-period refresh. Read as it stood, the notice
    may be a filter that finds nothing, and raises NotShownEmpty.

    `tab` names the account tab whose list is read, "" for the home
    account, the one the plain address opens (_enter_account). With tabs
    shown, every read opens the plain address first and checks the tabs,
    so a list is never read as another account's."""
    opened, view = False, None
    key = _view_key(page, source, tab, config)
    batch = _guarded_batch
    if batch is not None and batch["active"] is not None:
        if not navigate or key != batch["active"]:
            raise ListStopped("download tried to leave its confirmed list")
        if key in batch["snapshots"]:
            previous = batch["view"]
            _check_manual_view(page, source, tab, previous)
            if previous["used"]:
                view, area = _refresh_confirmed_list(page, source, tab, config, previous, scroll)
                batch["view"] = view
                return area
            seen = _look(page, scroll)
            area = _checked_area(seen, source, config, opened=True)
            _check_manual_view(page, source, tab, previous)
            sample = _view_sample(area)
            if sample != previous["sample"]:
                raise ListStopped("the filtered list changed before the document lookup")
            previous["used"] = True
            return area
    seen, account_query = None, None
    if navigate:
        required = batch is not None and key in batch["snapshots"]
        if just_opened and not tab:
            # The plain address was just opened and its tabs read by _accounts.
            opened = True
            if _list_area(page.url or "") != source:
                raise ListStopped("the Postbox address opened another page")
        elif not required or not _manual_view_matches(page, tab, source):
            opened = _open_area(page, source, again=again or bool(tab))
            if not opened and account_tabs(page)["labels"]:
                opened = _open_area(page, source, again=True)
            account_query = _enter_account(
                page, source, tab, require_readable=bool((config or {}).get("home_account_folder")))
        if manual and not tabs_not_read():
            view, seen = _manual_refresh(page, tab, source, required=required, scroll=scroll)
    elif looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    elif _list_area(page.url or "") != source:
        raise ListStopped("the page on screen is not the Postbox")
    if seen is None:
        seen = _look(page, scroll)
    if view is not None:
        _check_manual_view(page, source, tab, view)
    filtered = view is not None and view["filtered"]
    area = _checked_area(seen, source, config, opened or filtered)
    if filtered:
        sample = _view_sample(area)
        snapshot = view["identity"], sample[0]
        if batch is not None:
            if snapshot != batch["snapshots"][key]:
                raise ListStopped("the account tabs or filtered list changed since discovery")
            batch.update(active=key, view=view)
        view.update(sample=sample, requested=set(), downloaded=set(), used=False,
                    account_query=account_query)
        area["manual_sample"] = snapshot
        area["manual_view"] = view
        where = "the Postbox archive" if source == "archive" else "the Postbox"
        print(f"ING: {where} shows {len(area['rows'])} dated downloadable rows after the manual filter.",
              flush=True)
    return area


def _checked_area(seen, source, config, opened):
    """The existing all-or-nothing row, date, skip and link checks."""
    where = "the Postbox archive" if source == "archive" else "the Postbox"
    if seen["truncated"]:
        raise ListStopped(f"{where} shows more rows than this app reads at once")
    if not seen["settled"]:
        raise ListStopped(f"{where} was still loading its rows")
    if seen["pagination"]:
        raise ListStopped(f"{where} has a further page or a show-more button, "
                          "which this app does not press")
    include_unread = bool((config or {}).get("include_unread", True))
    candidates = []
    for r in seen["rows"]:
        date = parse_date(r["date"]) if r["date"] else ""
        if not r["hrefs"] and not date:
            continue    # a heading, a spacer or a notice, not a document
        if r["unread"] and not include_unread:
            skip = "unread"
        elif not r["hrefs"]:
            skip = "no_link"
        elif len(r["hrefs"]) > 1:
            skip = "unclear"
        elif not _safe_download(r["hrefs"][0]):
            skip = "refused"
        else:
            skip = ""
        candidates.append(dict(r, date=date, date_text=r["date"], skip=skip,
                               sig=_digest(r["kind"], r["subject"], r["date"])[:16]))
    if not candidates and seen["empty"] and not opened:
        raise NotShownEmpty(f"{where} shows only ING's notice that nothing matches, which "
                            "shows the list empty only right after this app opens it")
    if not candidates and not seen["empty"]:
        raise ListStopped(f"{where} showed no rows this app reads"
                          + (" (read_archive: false leaves the archive out)"
                             if source == "archive" else ""))
    if candidates and not any(c["hrefs"] for c in candidates):
        raise ListStopped(f"{where} shows no download link in its rows, and the link may "
                          "sit in a menu, which this app does not open")
    groups: Dict[str, List[dict]] = {}
    for c in candidates:
        groups.setdefault(c["sig"], []).append(c)
    for alike in groups.values():
        for rank, c in enumerate(alike):
            c["rank"], c["group"] = rank, len(alike)
    passed = dict.fromkeys(SKIPS, 0)
    rows, undated_rows = [], 0
    for c in candidates:
        if c["skip"]:
            passed[c["skip"]] += 1
        elif not c["date"]:
            undated_rows += 1
        else:
            rows.append(c)
    return {"rows": rows, "candidates": candidates, "undated": undated_rows,
            "skipped": passed}


_IBAN_RE = re.compile(r"\bDE\d{2}(?:\s?\d){18}\b")
_MASKED_RE = re.compile(r"[*xX•]{4}[ *xX•]*(\d{4})\b")
_NUMBERED_RE = re.compile(r"(?:konto|depot|karten?)[\s-]*(?:(?:nummer|nr\.?)\s*:?\s*)?(\d{6,})\b",
                          re.I)


def _account(text: str) -> str:
    """The last four digits of the account, depot or card a row names, never
    the whole number, or "" when it names none."""
    m = _IBAN_RE.search(text or "")
    if m:
        return re.sub(r"\s", "", m.group(0))[-4:]
    m = _MASKED_RE.search(text or "")
    if m:
        return m.group(1)
    m = _NUMBERED_RE.search(text or "")
    return m.group(1)[-4:] if m else ""


def _accounts(page, source: str, *, require_readable: bool = False) -> List[str]:
    """The accounts `source`'s list is read for, "" for the home account
    first, then every other tab in the order the page shows them. Opens the
    list by its plain address."""
    _open_area(page, source, again=True)
    bar = _home_bar(page, require_readable=require_readable)
    if bar is not None and not bar["labels"]:
        # No row of account tabs at all, which Discover says rather than
        # pass over (no_account_tabs). Tabs seen and not read are noted
        # by why instead (tabs_not_read).
        _listing.setdefault("no_tabs", []).append(source)
    if not bar or not bar["labels"]:
        return [""]
    return [""] + [label for i, label in enumerate(bar["labels"]) if i != bar["selected"]]


def _row_of(c: dict, source: str, serial: str, tab: str = "") -> dict:
    """A document row as Discover records it. Its title is its subject, with
    its document type ahead of it where the subject does not say it.

    Its id names it within this one listing only. ING's links carry the
    page they were read from, so an id kept from one listing says nothing
    in the next (paperpull_core.keys.told_apart reads ids that way).

    `tab` is the account tab it was listed under, "" for the home account,
    whose rows are what they always were."""
    kind, subject = c["kind"], c["subject"]
    if kind and subject and kind.lower() not in subject.lower():
        title = f"{kind} - {subject}"
    else:
        title = subject or kind or "Dokument"
    said = (serial, source, kind, subject, c["date_text"], c["hrefs"][0])
    return {
        "title": title,
        "date": c["date"],
        "account": _account(f"{kind} {subject}"),
        "category": classify(kind, subject),
        "item_id": _digest(*(said + ((tab,) if tab else ())))[:32],
        "client_id": source,
        "tab": tab,
        "account_folder": tab_folder(tab) if tab else "",
        "href": _AREAS[source],
        "period_start": "",
        "created": "",
        # This app's own, to find the row again in a fresh look at its list.
        "source": source,
        "sig": c["sig"],
        "rank": c["rank"],
        "group": c["group"],
    }


# One listing serves a run's downloads for a while, rather than the whole
# Postbox and its archive being read again before every document.
LISTING_SECONDS = 600
_listing: dict = {}


def _listing_key(config):
    return (bool(config.get("include_unread", True)), bool(config.get("read_archive", True)),
            config.get("home_account_folder") or "")


def _all_rows(page, config: Optional[dict] = None, fresh: bool = False,
              navigate: bool = True, reserved_home_folders=()) -> List[dict]:
    """The Postbox, and its archive unless read_archive is false, read whole
    or not at all. A part that cannot be read raises ListStopped (or
    SessionExpired), so no listing missing a part is ever kept or called
    whole. With navigate false only the list on screen is read, as it
    stands, for Diagnose, and nothing is kept for a download.

    A row with no date this app can read cannot be keyed, so it is left out
    and counted (undated), for Discover to say, as are the rows passed over
    (skipped). A list where no row has a date is not read, and stops."""
    config = config or {}
    key = _listing_key(config)
    home_folder = config.get("home_account_folder") or ""
    reserved = set(reserved_home_folders)
    if _guarded_batch is not None:
        if (fresh or not navigate or page is not _guarded_batch["page"]
                or key != _guarded_batch["key"]):
            raise ListStopped("cannot replace the complete listing during guarded downloads")
        if reserved.intersection(_listing.get("account_folders", ())):
            raise ListStopped("another account's folder matches an earlier home account folder")
        return _guarded_batch["rows"]
    now = _time.monotonic()
    if (navigate and not fresh and _listing.get("rows") is not None
            and _listing.get("key") == key
            and _listing.get("reserved_home_folders") == reserved
            and _listing.get("page") is page
            and now - _listing.get("at", 0) < LISTING_SECONDS):
        return _listing["rows"]
    _listing.update(undated=0, skipped=dict.fromkeys(SKIPS, 0), accounts=[],
                    account_folders=(), no_tabs=[], periods=())
    if navigate:
        _listing.pop("rows", None)
        _listing.pop("page", None)
        _listing.pop("manual_views", None)
        _listing.pop("manual_on_screen", None)
        sources = ["postbox", "archive"] if key[1] else ["postbox"]
    else:
        if looks_signed_out(page):
            raise SessionExpired("ING shows its sign-in page")
        here = _list_area(page.url or "")
        if not here:
            raise ListStopped("the page on screen is not the Postbox")
        sources = [here]
    serial = secrets.token_hex(8)
    rows: List[dict] = []
    undated_rows = 0
    passed = dict.fromkeys(SKIPS, 0)
    counts: Dict[str, int] = {}
    periods = set()
    snapshots = {}
    on_screen = None
    for source in sources:
        # Start each list at its plain address, then read each account in
        # turn. Discover can use a matched filter response for that view.
        accounts = (_accounts(page, source, require_readable=bool(home_folder))
                    if navigate else [""])
        if home_folder and any(tab and folder_key(tab_folder(tab)) == folder_key(home_folder)
                               for tab in accounts):
            raise ListStopped("home_account_folder matches another account's folder")
        if any(tab and folder_key(tab_folder(tab)) in reserved for tab in accounts):
            raise ListStopped("another account's folder matches an earlier home account folder")
        for tab in accounts:
            area = _read_area(page, source, config, navigate=navigate, scroll=navigate,
                              again=navigate, tab=tab, just_opened=navigate and not tab,
                              manual=navigate and fresh)
            if "manual_sample" in area:
                view_key = _view_key(page, source, tab, config)
                snapshots[view_key] = area["manual_sample"]
                on_screen = (view_key, area["manual_view"])
                # The holder's ten-year filter, confirmed by its own request.
                periods.add(TEN_YEARS)
            else:
                on_screen = None
                if navigate:
                    periods.add(period_shown(page, just_loaded=True))
            rows += [_row_of(c, source, serial, tab) for c in area["rows"]]
            undated_rows += area["undated"]
            for k, n_passed in area["skipped"].items():
                passed[k] += n_passed
            counts[tab] = counts.get(tab, 0) + len(area["rows"])
    if undated_rows and not rows:
        raise ListStopped("no document in the list carries a date this app can read")
    if undated_rows:
        log.warning("%d document(s) carry no date this app can read, so they are left out",
                    undated_rows)
    # Per account, by its place, never its name (accounts_read).
    _listing.update(undated=undated_rows, skipped=passed, accounts=list(counts.values()),
                    account_folders=tuple(folder_key(tab_folder(tab)) for tab in counts if tab))
    if navigate:
        _listing.update(rows=rows, at=now, key=key, reserved_home_folders=reserved)
        _listing.update(page=page, manual_views=snapshots, manual_on_screen=on_screen,
                        periods=tuple(periods))
    return rows


def period_read() -> str:
    """The period every list of the last listing covered, UNKNOWN_PERIOD
    when one could not be told or they differ."""
    periods = _listing.get("periods") or ()
    return periods[0] if len(periods) == 1 else UNKNOWN_PERIOD


def undated() -> int:
    """How many documents the last listing left out for carrying no date
    this app can read."""
    return int(_listing.get("undated") or 0)


def accounts_read() -> List[int]:
    """How many documents the last listing read for each account, the home
    account first and then each tab in the order the page shows them. One
    number for a Postbox with no account tabs."""
    return [int(n) for n in (_listing.get("accounts") or [])]


def account_folders_read() -> tuple:
    """Local folder labels of all read tabs, including empty tabs; never reported."""
    return _listing.get("account_folders", ())


def no_account_tabs() -> List[str]:
    """The lists ("postbox", "archive") the last listing found no row of
    account tabs on at all, so only the account they open on was read
    there. A page with tabs this app could not read is not one of them."""
    return list(_listing.get("no_tabs") or [])


def skipped() -> dict:
    """How many rows the last listing passed over, by why: marked unread
    (include_unread), with no download link, with more than one, or with
    one this app does not follow."""
    return {Fixed(k): int(n) for k, n in (_listing.get("skipped") or {}).items()}


def _wanted(config: Optional[dict]) -> set:
    return set((config or {}).get("document_types") or ALL_CATEGORIES) | {OTHER}


def listed_rows(page, config: Optional[dict] = None, fresh: bool = False,
                navigate: bool = True, reserved_home_folders=()) -> List[dict]:
    """The rows of the kinds document_types keeps, in the listing's order.
    Discover numbers these, and so does each download's look at a recent
    listing, so the two agree on which row is which document."""
    wanted = _wanted(config)
    return [r for r in _all_rows(page, config, fresh=fresh, navigate=navigate,
                                     reserved_home_folders=reserved_home_folders)
            if r["category"] in wanted]


def collect_documents(page, keep=None, config: Optional[dict] = None,
                      navigate: bool = True, reserved_home_folders=()) -> List[dict]:
    """Every PDF the Postbox and its archive list, newest first. `keep` is
    the run's scope predicate over year labels. Which kinds are kept
    follows document_types in the config. With navigate false only the
    list on screen is read, as Diagnose reads it."""
    rows = [r for r in listed_rows(page, config, fresh=True, navigate=navigate,
                                    reserved_home_folders=reserved_home_folders)
            if keep is None or keep(r["date"][:4])]
    rows.sort(key=lambda r: r["date"], reverse=True)
    log.info("Postbox: %d PDF(s)", len(rows))
    return rows


def answers_its_list(page) -> bool:
    """Whether the Postbox shows its list, a table or the words of an empty
    one, so a banking address alone is never taken for a session that
    reads. SessionExpired when ING shows its sign-in page, and ListStopped
    when the Postbox shows neither."""
    if looks_signed_out(page):
        raise SessionExpired("ING shows its sign-in page")
    _open_area(page, "postbox")
    seen = _look(page, scroll=False)
    if seen["table_present"] or seen["empty"]:
        return True
    raise ListStopped("the Postbox showed no list this app knows")


def resolve_item(page, title: str, date: str, account: str, occurrence: int = 0,
                 item_id: str = "", *, category: str, number_rows, twins: int = 1,
                 config: Optional[dict] = None, tab: str = "",
                 reserved_home_folders=()) -> Optional[dict]:
    """The document's own row of a recent listing, or None when the listing
    no longer shows it.

    `number_rows` numbers the listing as Discover numbered it, the stored
    ids first, so a row answers to `occurrence` and no two documents can
    come to one row. Rows are numbered within their kind, so two documents
    alike in all but `category` can both be 0, and a row is its document's
    only when its kind (filed_category) is the document's too. A place
    among the rows alike says nothing once the list comes back in another
    order. A row found by its number and not by `item_id` is taken only
    when the listing shows as many documents alike as the app knows
    (`twins`). Anything less raises NotToldApart rather than guess. A row
    is its document's only under the same account tab (`tab`, "" for the
    home account)."""
    rows = listed_rows(page, config, reserved_home_folders=reserved_home_folders)
    numbers = number_rows(rows)
    alike = [i for i, r in enumerate(rows)
             if r["title"] == title and r["date"] == date and r["account"] == account
             and filed_category(r) == category and (r.get("tab") or "") == (tab or "")]
    mine = [i for i in alike if numbers[i][0] == occurrence]
    if not mine:
        # The stored id is left as the way to it, unless another document
        # holds that row now.
        if item_id and any(r["item_id"] == item_id for r in rows):
            raise NotToldApart("Its stored id is now another document's")
        return None
    row, sure = rows[mine[0]], numbers[mine[0]][1]
    if sum(r["item_id"] == row["item_id"] for r in rows) > 1:
        raise NotToldApart("Two rows of the list carry its id")
    if not sure or (row["item_id"] != item_id and len(alike) != twins):
        raise NotToldApart("The list does not say which of the documents alike this is")
    return row


# -- one document -------------------------------------------------------------

# What each reason a row is passed over says, when it is the row a download
# looks for.
_SKIP_SAID = {
    "unread": "the Postbox marks this document unread, and include_unread is false",
    "no_link": "the Postbox shows this document without a download link",
    "unclear": "the Postbox shows this document with more than one download link",
    "refused": "the Postbox links this document to an address this app does not follow",
}


def _fresh_href(page, row: dict, config: Optional[dict]) -> str:
    """The download address the Postbox shows now for the document of `row`.
    ING's links carry the page they were read from, so one read in an
    earlier look may no longer lead to the document. The row is found again
    by its type, subject and date and its place among the rows alike, and
    only where the list shows as many alike as it did.

    Normally the list is opened by its own address every time. A filtered
    lookup uses a fresh GET of the confirmed filtered list. A link may name
    its row by its place in the list as the server holds it, so
    a link read from a page minutes old, with a document come or gone since,
    can lead to its neighbor's PDF."""
    source, tab = row["source"], row.get("tab") or ""
    previous = _active_manual_view(page, source, tab, config)
    old_links = previous["sample"][1] if previous is not None and previous["used"] else {}
    area = _read_area(page, source, config, again=True, tab=tab)
    alike = [c for c in area["candidates"] if c["sig"] == row["sig"]]
    if not alike:
        raise RuntimeError("the Postbox no longer lists this document")
    if len(alike) != row["group"]:
        raise NotToldApart("The Postbox shows another number of documents alike now")
    mine = alike[row["rank"]]
    if mine["skip"]:
        raise RuntimeError(_SKIP_SAID[mine["skip"]])
    # Refreshed links and rank cannot distinguish rows that look alike.
    # The checked read flag can still separate a row from one already saved.
    if previous is not None and any(
            (r["sig"], r["rank"]) in previous["downloaded"] and r["unread"] == mine["unread"]
            for r in alike):
        raise ListStopped("the filtered list cannot distinguish this document from one already saved")
    href = mine["hrefs"][0]
    if href == old_links.get((mine["sig"], mine["rank"])):
        raise ListStopped("the list GET did not produce a new download link for this document")
    return href


# Fetches one document from inside the Postbox page, with the browser's own
# session, and only from the banking host the tab is on. Nothing else is
# sent: no form, no button. A PDF, or a ZIP holding one, comes back as its
# bytes. Anything else comes back as what it was, never its words.
_FETCH_JS = r"""async ({url, host}) => {
  if (location.hostname !== host) return {state: "elsewhere"};
  let target;
  try { target = new URL(url, location.href); } catch (e) { return {state: "refused"}; }
  if (target.protocol !== "https:" || target.hostname !== host || target.username ||
      target.password) return {state: "refused"};
  let r;
  try {
    r = await fetch(target.href, {method: "GET", mode: "same-origin",
                                  credentials: "same-origin", redirect: "follow",
                                  cache: "no-store"});
  } catch (e) {
    return {state: "failed"};
  }
  const drop = async () => { try { if (r.body) await r.body.cancel(); } catch (e) {} };
  let landed = "";
  try { landed = new URL(r.url || target.href).hostname; } catch (e) { landed = ""; }
  if (landed !== host) { await drop(); return {state: "moved"}; }
  if (r.status !== 200) { await drop(); return {state: "status", status: r.status}; }
  let bytes;
  try {
    bytes = await ppRead(r);
  } catch (e) {
    if (ppRefused(e)) throw e;
    return {state: "failed"};
  }
  const starts = (head) => bytes.length >= head.length && head.every((b, i) => bytes[i] === b);
  if (starts([0x25, 0x50, 0x44, 0x46]) || starts([0x50, 0x4b, 0x03, 0x04])) {
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    const b64 = btoa(s);
    return {state: "file", b64};
  }
  const text = new TextDecoder("utf-8").decode(bytes.subarray(0, 2000000)).toLowerCase();
  return {state: /<html|<!doctype html/.test(text.slice(0, 4096)) ? "page" : "other",
          password: /type\s*=\s*["']?password/.test(text)};
}"""

_FILE_STARTS = (b"%PDF", b"PK\x03\x04")


def _fetch(page, href: str) -> Optional[bytes]:
    """The document at `href`, fetched from inside the Postbox page, or None
    when ING answered with a page of its own, as it may for a link that has
    expired. A sign-in page, a 401 or a 403 raises SessionExpired, which
    download_document weighs against the list read again, a fetch the
    browser did not finish FetchFailed, an answer over the size limit
    intake.TooLarge, and any other answer RuntimeError."""
    try:
        got = intake.evaluate(page, _FETCH_JS, {"url": href, "host": HOST})
    except intake.TooLarge:
        raise
    except Exception as e:
        log.info("the document could not be fetched: %s", type(e).__name__)
        if looks_signed_out(page):
            raise SessionExpired("ING shows its sign-in page") from None
        raise RuntimeError("the page changed while the document was fetched") from None
    state = got.get("state") if isinstance(got, dict) else None
    if state == "file":
        try:
            data = intake.decode(got.get("b64") or "", validate=True)
        except intake.TooLarge:
            raise
        except Exception:
            raise RuntimeError("ING answered with a document this app could not read") from None
        if not data.startswith(_FILE_STARTS):
            raise RuntimeError("ING answered with a document this app could not read")
        return data
    if state == "elsewhere":
        raise SessionExpired("the ING tab is no longer on the banking site")
    if state == "status":
        status = got.get("status")
        if status in (401, 403):
            raise SessionExpired("ING answered as signed out")
        raise RuntimeError("ING answered with status %s"
                           % (status if type(status) is int else "unknown"))
    if state == "page":
        if got.get("password") is True or looks_signed_out(page):
            raise SessionExpired("ING answered with its sign-in page")
        return None
    if state == "failed":
        if looks_signed_out(page):
            raise SessionExpired("ING shows its sign-in page")
        raise FetchFailed("the document could not be fetched. The connection failed, "
                          "or ING sent its link on to another host, which this app "
                          "does not follow")
    if state == "moved":
        raise RuntimeError("ING sent the document link on to another host")
    if state == "refused":
        raise RuntimeError("the document link is not one this app follows")
    raise RuntimeError("ING answered with something other than a document")


def _note_downloaded_row(page, row, config):
    """Remember this save and permit its expected read flag change."""
    batch = _guarded_batch
    if not batch or batch["active"] != _view_key(page, row["source"], row.get("tab") or "", config):
        return
    view = batch["view"]
    if not view:
        return
    view["downloaded"].add((row["sig"], row["rank"]))
    for i, meta in enumerate(view["sample"][0]):
        # _fresh_href chose this same signature and occurrence from the
        # verified list, including any skipped candidates in its rank.
        if (meta[6:9] == (row["sig"], row["rank"], row["group"])
                and meta[4] is True and meta[5] == ""):
            view["read_row"] = i
            break


def download_document(page, title: str, date: str, out_path: Path, occurrence: int = 0,
                      item_hint: str = "", client_hint: str = "", account: str = "", *,
                      category: str, number_rows, twins: int = 1,
                      config: Optional[dict] = None, tab: str = "",
                      reserved_home_folders=()) -> str:
    """Save one document, and answer the id of the row it came from, or ""
    when nothing was saved for it, since it was over the size limit or was
    refused while the list still reads.

    Its row is found in a recent listing (resolve_item, which raises
    NotToldApart when that cannot be told), and its download link is read
    again from the Postbox, opened afresh by its address or refreshed by
    a guarded GET in manual-period mode. The PDF is fetched
    from inside the page. When ING answers with a page instead, or the fetch
    does not finish, the link is read and fetched again from a fresh list.
    Nothing is pressed.

    A document answered with a 401, a 403 or a sign-in page has its list
    opened afresh and read again, with the same call that reads it for a
    listing (paperpull_core.refused). A session that has ended shows ING's
    sign-in page there, and its SessionExpired stops the run. A list that
    does not open, cannot be read whole, or holds no document, though it
    listed this one, says neither, and raises ListStopped, which stops the
    run with the list unread. A list that still reads leaves the refusal
    this document's own, so it fails alone, since a stop here would stop
    every run at this document for good. The document is not asked for
    after the list is read again."""
    row = resolve_item(page, title, date, account, occurrence, item_id=item_hint,
                       category=category, number_rows=number_rows, twins=twins,
                       config=config, tab=tab, reserved_home_folders=reserved_home_folders)
    if row is None:
        raise RuntimeError("the Postbox no longer lists this document")
    for _attempt in range(2):
        href = _fresh_href(page, row, config)
        failed = None
        tab = row.get("tab") or ""
        view = _active_manual_view(page, row["source"], tab, config)
        _assert_current_view(page, row["source"], tab, config)
        if view is not None:
            if href == view["page_url"]:
                raise ListStopped("the list address also appeared as a document action")
            if href in view["requested"]:
                raise ListStopped("a download link was already requested in this filtered view")
            view["requested"].add(href)
        try:
            data = _fetch(page, href)
        except intake.TooLarge:
            log.warning("a document was over the size limit, so nothing was saved")
            return ""
        except FetchFailed as e:
            data, failed = None, e
        except SessionExpired:
            # A refusal may be the session ending or this one document. The
            # list is opened and read again, and a session that ended shows
            # there and stops the run. A list that does not answer, or holds
            # nothing, stops it with the list unread. One that still reads
            # leaves this document failed, so it never stops every later run
            # at the same document.
            refused.list_again(lambda: _rows_again(page, row["source"], config,
                                                   row.get("tab") or ""),
                               SessionExpired, ListStopped)
            log.info("a document was refused while the list still reads")
            return ""
        else:
            _assert_current_view(page, row["source"], tab, config)
        if data:
            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            shared_folder.write_bytes(out_path, data)
            _note_downloaded_row(page, row, config)
            return row["item_id"]
    if failed is not None:
        raise failed
    raise RuntimeError("ING answered with a page instead of the document, "
                       "so its link may have expired")


def _page_summary(page) -> dict:
    out = {"url": redact(page.url or ""), "title": ""}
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
                href = ""
                if role == "link":
                    try:
                        href = el.get_attribute("href") or ""
                    except Exception:
                        pass
                controls.append({"role": role, "text": redact(text)[:60],
                                 "href": redact(href)[:120],
                                 "safe": is_safe_control(text),
                                 "survey": bool(SURVEY_LINK_RE.match(text.strip()))})
        except Exception:
            pass
    out["controls"] = controls
    return out


# -- what Diagnose counts -----------------------------------------------------

_CENSUS_LIMIT = 10000
# Counts the Postbox rows the way _ROWS_JS reads them, and their kinds the
# way classify files them, so a count says what a run would find. Nothing
# from the page leaves it but numbers, and nothing is pressed.
_POSTBOX_CENSUS_JS = r"""(a) => {
  const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const words = (node) => node ? flat(node.innerText || node.textContent || "") : "";
  let found = [];
  for (const selector of a.rowSelectors) {
    found = Array.from(document.querySelectorAll(selector))
      .filter(row => !row.closest(a.header));
    if (found.length) break;
  }
  const rows = found.slice(0, a.limit);
  const linkLabel = new RegExp(a.linkLabel, "i");
  const pagerLabel = new RegExp(a.pagerLabel, "i");
  const rules = a.rules.map(([category, pattern]) => [category, new RegExp(pattern, "i")]);
  const names = (el) => [words(el), flat(el.getAttribute("aria-label")),
                         flat(el.getAttribute("title"))];
  const shown = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const has = (row, selector) => !!row.querySelector(selector);
  const kindOf = (row) => words(row.querySelector(a.kindCell)).slice(0, 200);
  const subjectOf = (row) => words(row.querySelector(a.subjectCell)).slice(0, 300);
  const classify = (kind, subject) => {
    const first = rules.find(([, rx]) => rx.test(kind));
    if (first && first[0] !== a.message) return first[0];
    const hay = [kind, subject].filter(Boolean).join(" ");
    const match = rules.find(([, rx]) => rx.test(hay));
    return match ? match[0] : a.other;
  };
  const realDay = (text) => {
    const m = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(text);
    if (!m) return false;
    const day = Number(m[1]), month = Number(m[2]), year = Number(m[3]);
    // The year range paperpull_core.dates accepts.
    if (year < 1900 || year > 2200 || month < 1 || month > 12 || day < 1 || day > 31)
      return false;
    const date = new Date(0);
    date.setUTCFullYear(year, month - 1, day);
    return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 &&
           date.getUTCDate() === day;
  };
  const readableDate = (row) => {
    const text = words(row.querySelector(a.dateCell)).slice(0, 200);
    const seen = new Set();
    for (const m of text.matchAll(/(?<!\d)\d{1,2}\.\d{1,2}\.\d{4}(?!\d)/g)) seen.add(m[0]);
    return seen.size === 1 && realDay(Array.from(seen)[0]);
  };
  const downloads = (row) => Array.from(row.querySelectorAll("a[href]")).some(link => {
    const raw = flat(link.getAttribute("href"));
    return raw && !raw.startsWith("#") && !/^javascript:/i.test(raw) &&
           names(link).some(name => linkLabel.test(name));
  });
  const pagers = Array.from(document.querySelectorAll("a, button, [role=button]"))
    .filter(el => shown(el) && !el.disabled && el.getAttribute("aria-disabled") !== "true" &&
                  names(el).some(name => pagerLabel.test(name))).length;
  const boxes = Array.from(document.querySelectorAll(a.pagerBox))
    .filter(el => shown(el) && el.querySelectorAll("a, button").length > 1).length;
  const categories = rows.map(row => classify(kindOf(row), subjectOf(row)));
  return {
    table_present: !!document.querySelector(a.wrapper),
    filter_present: !!document.querySelector(
      ".account-filters, select[name='erweiterterFilter:dokumentArten']"),
    rows: rows.length,
    truncated: found.length > a.limit,
    rows_with_kind: rows.filter(row => has(row, a.kindCell)).length,
    rows_with_subject: rows.filter(row => has(row, a.subjectCell)).length,
    rows_with_date: rows.filter(row => has(row, a.dateCell)).length,
    rows_with_parseable_date: rows.filter(row => has(row, a.dateCell) && readableDate(row)).length,
    rows_with_download: rows.filter(downloads).length,
    statement_candidates: categories.filter(value => value === a.statement).length,
    tax_candidates: categories.filter(value => value === a.tax).length,
    unread_rows: rows.filter(row => row.classList.contains(a.unread) ||
                                    !!row.querySelector("." + a.unread)).length,
    pagination_controls: Math.min(pagers + boxes, a.limit)
  };
}"""


def postbox_census(page) -> dict:
    """Count the Postbox shapes this app reads and the kinds of its rows,
    without exporting a value from the page or pressing anything.

    The counts describe only the page as it stands, not the whole mailbox.
    """
    address = page.url or ""
    parsed = urlsplit(address)
    if not is_safe_url(address) or parsed.hostname != HOST:
        raise SessionExpired("The Postbox census requires an ING banking page.")
    path = parsed.path.split(";", 1)[0]
    if path != "/app/postbox" and not path.startswith("/app/postbox/"):
        return {Fixed("inspected"): False}

    result = page.evaluate(_POSTBOX_CENSUS_JS, dict(
        _PARTS, limit=_CENSUS_LIMIT,
        rules=[(category, pattern.pattern) for category, pattern in _KIND_RULES],
        message=MESSAGE, other=OTHER, statement=ACCOUNT, tax=TAX))
    counts = ("rows", "rows_with_kind", "rows_with_subject", "rows_with_date",
              "rows_with_parseable_date", "rows_with_download", "statement_candidates",
              "tax_candidates", "unread_rows", "pagination_controls")
    flags = ("table_present", "filter_present", "truncated")
    if not isinstance(result, dict) or any(type(result.get(key)) is not bool for key in flags):
        raise RuntimeError("The Postbox structure could not be read.")
    if any(type(result.get(key)) is not int or not 0 <= result[key] <= _CENSUS_LIMIT
           for key in counts):
        raise RuntimeError("The Postbox structure returned invalid counts.")
    if (any(result[key] > result["rows"] for key in counts[1:-1])
            or result["rows_with_parseable_date"] > result["rows_with_date"]
            or result["statement_candidates"] + result["tax_candidates"] > result["rows"]):
        raise RuntimeError("The Postbox structure returned inconsistent row counts.")

    area = _list_area(address) or "other"
    out = {Fixed("inspected"): True, Fixed("area"): Fixed(area),
           **{Fixed(key): result[key] for key in flags + counts}}
    out.update(_tab_census(page))
    return out


def _tab_census(page) -> dict:
    """How many account tab bars, tabs and tabs marked selected the page
    shows, and whether the selected one can be told, numbers only (#169).
    A box of links that looks like a tab bar but is not read as one is
    counted too (account_tab_boxes_not_read), and so is ING's section
    switch (account_tab_section_bars), so a page whose tabs this app misses
    can be mapped."""
    try:
        read = _read_bars(_evaluate_tabs(page))
    except Exception:
        return {Fixed("account_tabs_read"): False}
    if read is None:
        return {Fixed("account_tabs_read"): False}
    facts = _bar_facts(read)
    if read["bars"] == 1:
        one = read["accounts"][0]
    elif read["bars"] > 1 and not read["mixed"]:
        # The row a run reads among several (_the_account_row), so the
        # census describes the page as the run reads it.
        one = _chosen_row(read) if _marked_row["on"] else None
        if one is not None and _row_refusal(one):
            # A row Discover would then refuse is no row it reads.
            one = None
    else:
        one = None
    told = None
    if one is not None and len(one["tabs"]) == one["count"]:
        told = _selected_of(one["tabs"]) is not None
    return {Fixed("account_tabs_read"): True,
            Fixed("account_tab_bars"): facts["rows"],
            Fixed("account_tab_section_bars"): facts["section_rows"],
            Fixed("account_tab_section_bars_with_names"): facts["section_rows_with_names"],
            Fixed("account_tab_boxes_not_read"): min(read["loose"], _CENSUS_LIMIT),
            Fixed("account_tab_links_per_bar"): facts["links_per_row"],
            Fixed("account_tab_marked_per_bar"): facts["marked_per_row"],
            Fixed("account_tab_section_labels_per_bar"): facts["section_labels_per_row"],
            **{Fixed("account_tab_" + key): facts[key] for key in (
                "links_in_each_row", "marked_in_each_row", "empty_labels_in_each_row",
                "count_labels_in_each_row", "same_links_in_each_row",
                "same_labels_in_each_row", "same_classes_in_each_row",
                "button_links", "button_rows", "script_links")},
            Fixed("account_tabs"): min(one["count"], _CENSUS_LIMIT) if one else 0,
            Fixed("account_tabs_marked"): (sum(1 for t in one["tabs"] if t["marked"])
                                           if one else 0),
            Fixed("account_tab_selected_told"): told}


def survey(page, dwell_ms: int = 4000) -> dict:
    """Survey the current page and its responses without clicking anything.

    Bodies are recorded as shape only, never values. No screenshot is taken,
    since a bank page shows balances.
    """
    seen: list = []

    def on_response(res):
        try:
            url = res.url or ""
            if not is_safe_url(url):
                return
            ct = (res.headers.get("content-type") or "").lower()
            if "json" not in ct and "pdf" not in ct:
                return
            entry = {"url": redact(url)[:200], "status": res.status, "type": ct[:40]}
            if "json" in ct:
                try:
                    body = intake.json_of(res)
                    entry["shape"] = _shape(body)
                except Exception:
                    entry["shape"] = "unreadable"
            seen.append(entry)
        except Exception:
            pass

    page.on("response", on_response)
    report = {"pages": [], "responses": seen}
    try:
        page.wait_for_timeout(dwell_ms)
        report["pages"].append(_page_summary(page))
        report[Fixed("postbox_structure")] = postbox_census(page)
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    return report
