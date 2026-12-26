"""comdirect's PostBox, read in the signed-in tab the person left open.

When the site changes, repair this file only.

STATUS (#259). Built from one recording of a tester's own trip to a
document, and not yet run against the live site. What the recording shows,
and what this file holds to:
  - The PostBox is reached from the top of a signed-in page, on
    kunde.comdirect.de. The person opens it. This app opens no page by its
    address and presses nothing to get there.
  - The list is one table. Each document is one row, a link with the
    document's title that opens it in a new tab, and in the row's last cell
    a menu button whose panel is already in the page, closed. The panel
    holds two links. One goes to a place on the PostBox page itself. The
    other is the document's own address on kunde.comdirect.de, a path of
    three words and then /id/ and a 32 character id, with one query
    parameter, and asking for it brought the PDF.
  - So nothing is pressed. Each row's document address is read from that
    link's href, chosen by its shape and never by its words, checked
    exactly (document_address), and asked for once with the signed-in
    session's cookies, following no redirect.
What the recording does not show, and how each is handled:
  - Which cell holds the date. A row is taken only when its shown cells
    beside the title hold exactly one date written dd.mm.yyyy, and
    otherwise the list stops.
  - How an unread document looks. A row whose label, class or shown words
    say unread or new, or whose title is drawn bold, is left for the person
    and counted, never asked for. A row that looks read is not proven read.
  - Whether there is a further page or the list shows a period only.
    Beside the above, a page that shows a pager, a control for more rows, or any count that is
    not exactly the rows shown, stops the list, as does a way back to an
    earlier page beside no count read whole, and a search or filter field
    with anything in it. A filter that shows less without any of those is
    not something this app can see.
  - The panel is a dialog beside the menu button, named for an id. The
    address is taken only from the dialog in the row whose aria-labelledby
    names the button's id, so a row with no such dialog stops the list, and
    Diagnose counts the rows that have one.
  - The query parameter's name, kept only as its shape. Only
    forceDownload is taken, a guess of that shape, and the link's own
    words must say it is a download, as a press would be held to.
  - Whether the PostBox says it is all there. The list is taken only when
    the page shows a count read whole of exactly its rows, or a pager
    that says it is the one page, and Diagnose says whether either shows.
  - Whether the title link carries the document's id. When it does, it
    must be the id of the row's document address. Either way no two rows
    may share an id.

SAFETY. A bank and a broker, with transfers, standing orders, direct debits,
buying and selling, savings plans, cards and credit.
  Strictly READ-ONLY. Nothing on comdirect's pages is pressed, typed into,
  selected or submitted. The one navigation is opening the sign-in page, in
  a tab this run opened itself, when no tab of the person's is on
  comdirect's site. The one request is a GET for a document address that
  passed document_address, on kunde.comdirect.de exactly, with no redirect
  followed. comdirect's own scripts are trusted not to act against the
  person (SECURITY.md).
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from typing import List, Optional
from urllib.parse import parse_qsl, urlsplit

from paperpull_core import delivery, intake
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.words import words_for
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("comdirect_docs.site")

# Every host a page of this app may be on, exactly: the PostBox's, where
# the recording's sign-in, PostBox and PDF all were, and comdirect's start
# page, where a sign-in may land.
ALLOWED_HOSTS = ("kunde.comdirect.de", "www.comdirect.de")
# The one host a document is ever asked of, the PostBox's.
DOCUMENT_HOST = "kunde.comdirect.de"

BASE = "https://kunde.comdirect.de"
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the sign-in address the request names (#259).
    "login": BASE + "/lp/wt/login",
}


class ListStopped(RuntimeError):
    """The complete PostBox list could not be read safely."""

    def __init__(self, message: str, *, guard: str = "guard_not_named", facts=None):
        super().__init__(message)
        # A diagnostic key supplied by the app at the point where it stops.
        self.guard = guard
        # Counts of what the page shows, no words, for the failure file.
        self.facts = dict(facts or {})


class SessionExpired(ListStopped):
    """comdirect shows its sign-in page."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on kunde.comdirect.de or www.comdirect.de.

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
    # A document's read mark, folder and whether it is shown are the
    # bank's state, so marking it read or unread, hiding it and moving it
    # are refused, beside a document's own word too (review of #259).
    r"als\s+(un)?gelesen|(un)?gelesen\s+(markier|kennzeichn)|\bausblend|\bverberg|"
    r"\bverschieb|\bfreistellungsauftrag\s+(erteilen|anlegen|(ae|ä)ndern)|"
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
    # A fee, said in any form, kostenpflichtig, Gebühr, gebührenpflichtig,
    # a fee or a charge, so a download that costs is never asked for
    # (review of db3c6d9e).
    r"kostenpflichtig|geb(ue|ü)hr|\bfees?\b|\bcharg(e|es|ed|ing)\b|entgelt|nachdruck|ersatz|"
    # Closing an account, a depot, a card or a contract, German. A dialog's
    # own Schließen is not refused.
    r"\b\w*(konto|depot|karte|vertrag)\w*\s+(\w+\s+)?schlie(ss|ß)|"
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
    r"\bmark\b.{0,40}?\b(un)?read\b|\bhide\b|\bmove\b|\barchive\b|log\s*out|logout|sign\s*out)",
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

# Lowercased address fragments of a sign-in page. The sign-in address the
# request names, which is all that is known of it. The password field below
# notices any sign-in form this misses.
LOGIN_URL_MARKERS = ["/lp/wt/login"]

RATE_LIMIT_MARKERS = ["zu viele anfragen", "später erneut", "too many requests",
                      "rate limit", "try again later", "temporarily unavailable",
                      "unusual traffic", "http error 429"]


_CHALLENGE_JS = r"""(body, markers) => {
  const title = (document.title || '').toLowerCase();
  const text = (body.innerText || '').toLowerCase().slice(0, 2000);
  return markers.findIndex(marker => title.includes(marker) || text.includes(marker));
}"""


def looks_signed_out(page) -> bool:
    """True where the page is a sign-in page by its address, shows a
    password field, or cannot say where it is."""
    try:
        url = (page.url or "").lower()
    except Exception:
        # A page that cannot say where it is is treated as signed out, the
        # safe answer.
        return True
    # A page off comdirect's own hosts is never a signed-in PostBox.
    if not is_safe_url(url) or any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator(PASSWORD_FIELD).count() > 0:
            return True
    except Exception:
        return True
    return False


def detect_security_challenge(page) -> Optional[str]:
    """Names the code, CAPTCHA or throttling prompt on screen, or None.
    Only a marker index leaves the browser. Finding nothing says nothing
    about whether the session is signed in."""
    markers = SECURITY_CHALLENGE_MARKERS + RATE_LIMIT_MARKERS
    try:
        found = page.locator("body").evaluate(_CHALLENGE_JS, markers, timeout=5000)
    except Exception:
        return None
    if type(found) is not int or not 0 <= found < len(markers):
        return None
    marker = markers[found]
    if found < len(SECURITY_CHALLENGE_MARKERS):
        return f"Security challenge detected: '{marker}'"
    return f"Possible rate limiting detected: '{marker}'"


def open_sign_in(page) -> bool:
    """comdirect's sign-in page, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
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


# ---------------------------------------------------------------------------
# The PostBox list, as the tester's recording shows it (#259).
# ---------------------------------------------------------------------------
# A document's row. The recording shows a table row with a title link that
# opens the document in a new tab (href, target and aria-label) and, in its
# last cell, a button with the role of a combobox and aria-expanded. A row
# holding a row of its own is a table around the list, never a document.
ROWS = ('tr:not(:has(tr)):has(a[href][target][aria-label])'
        ':has([role="combobox"][aria-expanded])')
TITLE_LINK = "a[href][target][aria-label]"
ROW_MENU = '[role="combobox"][aria-expanded]'

POSTBOX_PATH = "/itx/posteingangsuche"
RUN_READY = {
    "url": BASE + POSTBOX_PATH,
    "selector": ROWS + ":visible",
    "dialog_selectors": [ROWS, ROW_MENU],
    "instruction": "After signing in, open the PostBox (Postfach, at the top right).",
}

FALLBACK = {"document rows": ROWS}

# An id in a title link's path, /id/ and the id.
ROW_ID_RE = re.compile(r"/id/([A-Za-z0-9_-]{8,})(?=[/?#]|$)")
# A document address as the recording shows it, three words of letters,
# /id/ and 32 letters and digits, with one query parameter, five letters
# and Download, whose value is four letters.
DOCUMENT_PATH_RE = re.compile(r"/[A-Za-z]{3}/[A-Za-z]{11}/[A-Za-z]{15}/id/([A-Za-z0-9]{32})")
# The recording keeps the parameter's name only as its shape, five letters
# and Download. This is the one name taken, a guess of that shape, so a
# document address named otherwise, orderDownload say, stops the row. It
# is not verified against the live site (README).
DOCUMENT_QUERY_KEY = "forceDownload"
DOCUMENT_QUERY_VALUE_RE = re.compile(r"[A-Za-z]{4}")

# A control that would show more rows or a further page. This app presses
# none of them, so a PostBox that shows one is not read whole and the list
# stops, as norisbank's and Santander's do. After mehr, weitere or ältere
# only a word for documents may follow, so "Mehr erfahren" or "Weitere
# Informationen" on a banner is not one. Weiter, Nächste and Next alone
# are, as is a link that says rel="next", since a list's own pager may say
# no more (review of #259).
MORE_WORDS = (r"(?:dokumente|nachrichten|eintr(?:ä|ae)ge|seiten|mitteilungen|"
              r"documents|messages|entries|items)")
MORE_LABEL = re.compile(
    r"^\s*(?:(?:mehr|weitere|(?:ä|ae)ltere)(?:\s+\S+){0,3}\s+(?:anzeigen|laden)|"
    r"(?:mehr|weitere|(?:ä|ae)ltere)(?:\s+" + MORE_WORDS + r")?"
    r"(?:\s+(?:anzeigen|laden))?|"
    r"alle(?:\s+" + MORE_WORDS + r")?\s+(?:anzeigen|laden)|"
    r"(?:load|show)\s+(?:more|older|all)(?:\s+" + MORE_WORDS + r")?|"
    r"n(?:ä|ae)chste(?:\s+seite)?|next(?:\s+page)?|weiter|vorw(?:ä|ae)rts|[»›>]+)"
    r"(?:\s*\(\s*\d+\s*\))?\s*$", re.I)
# A control back to an earlier page. The list may be a later page of
# several, so one stops the list unless a count read whole, or "Seite 1
# von 1", also shows (review of 8f4ae0ba).
PREV_LABEL = re.compile(
    r"^\s*(?:vorherige(?:\s+seite)?|zur(?:ü|ue)ck|previous(?:\s+page)?|prev|[«‹<]+)\s*$", re.I)
REL_PREV = '[rel~="prev" i], [rel~="previous" i]'
PAGER = ('[class*="pagination" i], [class*="pager" i], nav[aria-label*="seite" i], '
         'nav[aria-label*="page" i]')
# A link that says it leads to the next page, whatever its words.
REL_NEXT = '[rel~="next" i]'
# "1 - 9 von 23", a count of the list that says more rows than are shown,
# its numbers written whole or in groups of three, "1.234" or "1 234".
_COUNT = r"\d{1,3}(?:[.\u00a0\u2009\u202f ]\d{3})+|\d+"
OF_TOTAL = re.compile(r"(?<![\d.,])(%s)\s*(?:[-\u2010\u2011\u2012\u2013\u2014\u2015\u2212]|bis)\s*"
                      r"(%s)\s*(?:(?:von|of)\s+|/\s*)(%s)(?!\d)"
                      % (_COUNT, _COUNT, _COUNT), re.I)
# Two numbers with a slash between, "10 / 45", which is a count only inside
# one read whole.
_SLASHED = re.compile(r"\d\s*/\s*\d")
# A number of documents, "45 Dokumente", which must be the rows shown or be
# the total of a count read whole.
_COUNTED = re.compile(r"(?<![\d.,])(%s)\s*(?:[^\W\d_]+\s+)?(?:dokument\w*|documents?|nachricht\w*|messages?|"
                      r"mitteilung\w*|eintr(?:ä|ae)g\w*|entry|entries|items?|treffer|results?)\b"
                      % _COUNT, re.I)
# The words of the list's own table around its rows, its caption and foot.
# The PostBox around its table, the page's main part, or else its form, or
# else the table itself.
_REGION = "t => t.closest('main') || t.closest('form') || t"
# Parts left out when reading the list's words. A dialog can hold a code.
_DIALOG_PARTS = '[role="dialog"], [role="alertdialog"], dialog'
_UNREAD_PARTS = "script, style, template, noscript, " + _DIALOG_PARTS
# The shown words of that part outside every document row, its headings,
# the table's caption and foot among them.
_PART_WORDS_JS = r"""(sel) => {
  const row = document.querySelector(sel);
  const table = row && row.closest('table');
  if (!table) return '';
  const region = (%(part)s)(table);
  const out = [];
  const walk = document.createTreeWalker(region, NodeFilter.SHOW_TEXT, {acceptNode: n =>
    n.parentElement && n.parentElement.closest(%(skip)r) ? NodeFilter.FILTER_REJECT
      : NodeFilter.FILTER_ACCEPT});
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const p = n.parentElement;
    if (!p || p.closest(sel)) continue;
    if (p.checkVisibility && !p.checkVisibility({visibilityProperty: true})) continue;
    out.push(n.data);
  }
  return out.join(' ');
}"""
_REGION_WORDS_JS = _PART_WORDS_JS % {"skip": _UNREAD_PARTS, "part": _REGION}
# The shown words of the list's own part, where a sign it is whole is read:
# the table's caption and foot, and what follows the table's own container,
# the child of its form that holds it (or its parent), as the recording
# shows three divs after it. Nothing before the table, in the same form or
# not, is read (review of 2833a881).
_LIST_WORDS_JS = r"""(sel) => {
  const row = document.querySelector(sel);
  const table = row && row.closest('table');
  if (!table) return '';
  const form = table.closest('form');
  let box = table.parentElement || table;
  if (form) { box = table; while (box.parentElement && box.parentElement !== form) box = box.parentElement; }
  const roots = Array.from(table.querySelectorAll(':scope > caption, :scope > tfoot'));
  for (let next = box.nextElementSibling; next; next = next.nextElementSibling) roots.push(next);
  const out = [];
  for (const root of roots) {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {acceptNode: n =>
      n.parentElement && n.parentElement.closest(%(skip)r) ? NodeFilter.FILTER_REJECT
        : NodeFilter.FILTER_ACCEPT});
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      const p = n.parentElement;
      if (!p || p.closest(sel)) continue;
      if (p.checkVisibility && !p.checkVisibility({visibilityProperty: true})) continue;
      out.push(n.data);
    }
  }
  return out.join(' ');
}""" % {"skip": _UNREAD_PARTS}
# A number of documents written after its word, "Dokumente (45)" or
# "Dokumente: 45".
_COUNTED_AFTER = re.compile(r"(?:dokument\w*|documents?|nachricht\w*|messages?|mitteilung\w*|"
                            r"eintr(?:ä|ae)g\w*|entry|entries|items?|treffer|results?)"
                            r"\s*[:(]?\s*(%s)(?![\d.,]\d)" % _COUNT, re.I)
# A pager that says the list is its one page.
_ONE_PAGE = re.compile(r"\b(?:seite|page)\s+1\s+(?:von|of)\s+1(?!\d)", re.I)
# What may follow a total read whole: the end of the words, or a word that
# is no number. "1,234", "1.23" or "9 00" are numbers this app does not read.
_COUNT_ENDS = re.compile(r"\s*(?:$|[.,](?!\d)|[^\d\s.,\u00a0\u2009\u202f])")
# Any number after von or of outside the rows. Each must be the total of a
# count read whole, or the list stops.
_OF_A_NUMBER = re.compile(r"\b(?:von|of)\s+\d", re.I)
# The shown words of the page outside every document row, the count of the
# list among them and no row's own title.
_WORDS_OUTSIDE_ROWS_JS = r"""(sel) => {
  const out = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {acceptNode: n =>
    n.parentElement && n.parentElement.closest(%(skip)r) ? NodeFilter.FILTER_REJECT
      : NodeFilter.FILTER_ACCEPT});
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const p = n.parentElement;
    if (!p || p.closest(sel)) continue;
    if (p.checkVisibility && !p.checkVisibility({visibilityProperty: true})) continue;
    out.push(n.data);
  }
  return out.join(' ');
}""" % {"skip": _UNREAD_PARTS}
# The dialog guard and its failure counts use the same layout checks. The
# row's own menu panel is recognized by the name of its menu button.
_DIALOG_SHAPE_JS = r"""
  const shown = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
    && getComputedStyle(el).visibility !== 'hidden';
  const all = Array.from(document.body.querySelectorAll(
    '[role="dialog"], [role="alertdialog"], dialog[open]'));
  const rows = Array.from(document.querySelectorAll(sel)).filter(shown);
  const own = (d, row) => {
    const ids = (d.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    return !!row && d.getAttribute('role') === 'dialog' && d.tagName !== 'DIALOG'
      && Array.from(row.querySelectorAll(%(menu)s)).some(b => b.id && ids.includes(b.id));
  };
  const alert = d => d.getAttribute('role') === 'alertdialog';
  const modal = d => d.getAttribute('aria-modal') === 'true'
    || (d.tagName === 'DIALOG' && d.matches(':modal'));
  const fixed = d => getComputedStyle(d).position === 'fixed';
  const area = window.innerWidth * window.innerHeight;
  const overWindow = box => {
    const width = Math.max(0, Math.min(window.innerWidth, box.right) - Math.max(0, box.left));
    const height = Math.max(0, Math.min(window.innerHeight, box.bottom) - Math.max(0, box.top));
    return area > 0 && width * height >= area / 2;
  };
  // An inline panel may occupy part of its own row. Check its title and
  // menu for coverage, and the whole of each other row. Overlapping boxes
  // can also sit behind the list, so check what is on top at the overlap.
  const coversList = (d, box) => rows.some(row => {
    if (d.contains(row)) return false;
    const targets = row.contains(d) ? row.querySelectorAll(%(controls)s) : [row];
    return Array.from(targets).some(el => {
      if (!shown(el) || d.contains(el)) return false;
      const r = el.getBoundingClientRect();
      const left = Math.max(0, r.left, box.left);
      const top = Math.max(0, r.top, box.top);
      const right = Math.min(window.innerWidth, r.right, box.right);
      const bottom = Math.min(window.innerHeight, r.bottom, box.bottom);
      return left < right && top < bottom
        && d.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2));
    });
  });
""" % {"menu": repr(ROW_MENU), "controls": repr(TITLE_LINK + ", " + ROW_MENU)}

# With no visible rows, a shown notice still gets the same PostBox and TAN
# guidance. A dialog can ask for a TAN in a plain input without marking it
# as a one-time code.
_DIALOG_JS = "(sel) => {" + _DIALOG_SHAPE_JS + r"""
  const panels = all.filter(d => shown(d) && !own(d, d.closest(sel)));
  if (panels.some(d => {
    if (!rows.length || alert(d) || modal(d) || fixed(d)
        || Array.from(d.querySelectorAll('input')).some(el => shown(el)
          && (el.matches('[autocomplete~="one-time-code" i]')
            || ['text', 'tel', 'number'].includes(el.type))))
      return true;
    const box = d.getBoundingClientRect();
    return overWindow(box) || coversList(d, box);
  })) return true;
  // An approval or photoTAN scan can ask for no input and sit beside the
  // list. Match the prompt in the browser and return only yes or no.
  return panels.some(d => {
    const text = (d.innerText || '').replace(/\s+/g, ' ').replace(/\u2011/g, '-');
    if (d.getAttribute('aria-label')?.trim().toLowerCase() === 'freigabe'
        && /\bbitte\s+freigeben\b/i.test(text))
      return true;
    if (/\bphoto[\s-]*tan\b/i.test(text)
        && /\b(?:scannen\s+sie|scan\s+(?:the|this))\b/i.test(text))
      return true;
    return /\bphoto[\s-]*tan[\s-]*(?:app|reader|lesegerät)\b/i.test(text)
      && /\b(?:freigeb|freigabe|best(?:ä|ae)tig|approv|confirm)|\bgeben\s+sie\b.*\bfrei\b/i.test(text);
  });
}"""


def dialog_shown(page) -> bool:
    """Whether comdirect shows a blocking dialog or a notice with no list.
    A page that cannot say is taken to show one."""
    try:
        return is_safe_url(page.url or "") and bool(page.evaluate(_DIALOG_JS, ROWS))
    except Exception:
        return True

# What the dialogs a stop is about look like, as counts and no word of them
# (#259). A tester's PostBox showed its rows and a dialog that was no row's
# own panel, and the failure file could not say which kind it was. These
# counts use its attributes and layout. Nothing is pressed.
_DIALOG_FACTS_JS = "(sel) => {" + _DIALOG_SHAPE_JS + r"""
  const out = {dialogs: all.length, dialogs_shown: 0, other: 0, other_in_a_row: 0,
    other_in_header: 0, other_in_main: 0, other_beside_main: 0, other_alert: 0,
    other_modal: 0, other_fixed: 0, other_over_the_window: 0, other_over_the_list: 0,
    other_with_a_field: 0, other_with_a_button: 0, other_with_a_link: 0,
    other_unnamed: 0};
  for (const d of all) {
    if (!shown(d)) continue;
    out.dialogs_shown += 1;
    const row = d.closest(sel);
    if (own(d, row)) continue;
    out.other += 1;
    const box = d.getBoundingClientRect();
    const add = (name, yes) => { if (yes) out[name] += 1; };
    add('other_in_a_row', !!row);
    add('other_in_header', !!d.closest('header, nav'));
    add('other_in_main', !!d.closest('main'));
    add('other_beside_main', !d.closest('main'));
    add('other_alert', alert(d));
    add('other_modal', modal(d));
    add('other_fixed', fixed(d));
    add('other_over_the_window', overWindow(box));
    add('other_over_the_list', coversList(d, box));
    add('other_with_a_field', !!d.querySelector('input, select, textarea'));
    add('other_with_a_button', !!d.querySelector('button, [role="button"]'));
    add('other_with_a_link', !!d.querySelector('a[href]'));
    add('other_unnamed', !d.getAttribute('aria-label') && !d.getAttribute('aria-labelledby'));
  }
  return out;
}"""


_DIALOG_FACT_KEYS = (
    "dialogs", "dialogs_shown", "other", "other_in_a_row", "other_in_header", "other_in_main",
    "other_beside_main", "other_alert", "other_modal", "other_fixed", "other_over_the_window",
    "other_over_the_list", "other_with_a_field", "other_with_a_button", "other_with_a_link",
    "other_unnamed")
_DIALOG_FACT_MAX = 1000


def dialog_facts(page) -> dict:
    """Counts of the dialogs on the page and how the ones that are no row's
    own panel are laid out, and nothing else of them. Empty when the page
    cannot say, and when the tab is not on comdirect's site before the
    count, after it, or moved during it."""
    try:
        before = page.url or ""
        if not is_safe_url(before):
            return {}
        got = page.evaluate(_DIALOG_FACTS_JS, ROWS)
        after = page.url or ""
        if after != before or not is_safe_url(after):
            return {}
        return _counts_of(got, _DIALOG_FACT_KEYS)
    except Exception:
        return {}


DATE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")

# Every row the selector finds, in its order, with what this app reads of
# it. Nothing is changed on the page. A cell or a panel that is not shown is
# not read.
_ROWS_JS = (r"""(sel) => {
  const shown = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
    && getComputedStyle(el).visibility !== 'hidden';
  // A blocking dialog stops the read before any row is read.
  if ((""" + _DIALOG_JS + r""")(sel))
    return {rows: [], tables: 0, strays: 0, busy: false, filtered: false, dialog: true,
            moreRows: false};
  const dialogPart = %(dialog)s;
  // A cell's date and status come from the row outside its inline panels.
  // Keep adjacent inline text together and preserve breaks between blocks.
  const outsidePanels = (el, omit = null, separator = '') => {
    if (el === omit) return ' ';
    const style = getComputedStyle(el);
    if (style.display === 'none') return '';
    const inline = style.display.startsWith('inline') || style.display === 'contents';
    if (el.matches(dialogPart)) return inline ? '' : ' ';
    if (el.tagName === 'BR') return ' ';
    const text = Array.from(el.childNodes).map(n => {
      if (n.nodeType === Node.ELEMENT_NODE) return outsidePanels(n, omit, separator);
      return n.nodeType === Node.TEXT_NODE && style.visibility === 'visible' ? n.data : '';
    }).join(separator);
    return inline ? text : ' ' + text + ' ';
  };
  const cellText = cell => {
    if (!cell.querySelector(dialogPart)) return cell.innerText || '';
    return outsidePanels(cell);
  };
  const all = Array.from(document.querySelectorAll(sel));
  const tables = [];
  const rows = all.map((row, index) => {
    // ROWS takes no row that holds a row, so every element in it is its own.
    const own = q => Array.from(row.querySelectorAll(q));
    const links = own(%(title)s).filter(a => !a.closest(dialogPart));
    const link = links.length === 1 ? links[0] : null;
    const titleCell = link ? link.closest('td,th') : null;
    const text = Array.from(row.cells).filter(c => c !== titleCell && shown(c))
      .map(cellText).join('\n');
    // Separate the shown words beside the title even when inline badges
    // touch. The title link itself is read as rendered.
    const beside = titleCell ? outsidePanels(titleCell, link, ' ') : '';
    const dates = Array.from(new Set(text.match(/\b\d{2}\.\d{2}\.\d{4}\b/g) || []));
    const menus = own(%(menu)s);
    // Every label, title and image text in the row, a status icon's
    // "Ungelesen" in a cell of its own among them. A control's own words
    // say what it does, "Als ungelesen markieren", not what the row is, so
    // only the title link's are read of those.
    // A word for unread, its German forms by their stem, "ungelesene" and
    // "Ungelesene Nachricht" among them, or neu or new as a word.
    const UNREAD_WORDS = /[a-zäöüß]*(?:ungelesen|unread|unseen)[a-zäöüß]*|\b(?:neu|new)\b|(?:noch\s+)?nicht\s+gelesen|\bnot\s+(?:yet\s+)?read\b/gi;
    const control = 'button, a, [role="button"], [role="link"], [role="combobox"], ' +
      '[role="menuitem"], [role="option"], input, select';
    const titleHref = link ? (link.getAttribute('href') || '') : '';
    // The panel the row's one menu button opens, as the recording shows
    // it, a dialog in the row whose aria-labelledby names the button's
    // id. A row with two menus, or a button with no id, has none, and so
    // does a row with two such dialogs.
    const menuId = menus.length === 1 ? (menus[0].id || '') : '';
    const dialogs = menuId ? own('[role="dialog"][aria-labelledby]').filter(d =>
      d.getAttribute('aria-labelledby').split(/\s+/).includes(menuId)
      && !(link && d.contains(link))) : [];
    const panel = dialogs.length === 1 ? dialogs[0] : null;
    // Every label, title and image text the row shows, a status button's
    // or an icon's among them, read and never pressed. Nothing hidden is
    // read, nor the menu button, its panel or any other dialog, so an
    // action that marks a document unread is no mark.
    const words = [row].concat(own('[aria-label], [title], [alt]').filter(el => shown(el)
        && !(panel && panel.contains(el)) && !menus.some(b => b.contains(el))
        && !el.closest(dialogPart)))
      .map(el => ['aria-label', 'title', 'alt'].map(a => el.getAttribute(a) || '').join(' '))
      .join(' ');
    // Every link in that panel whose address has /id/ in its path,
    // whatever its words and shown or not, as the panel is closed. A link
    // to a place on this page is none. Nothing else in the row is looked
    // at, so an attachment in another cell is never taken for it.
    // An address the browser cannot read is taken, so it is refused for
    // its row (document_address) and never passes for none.
    const idPath = a => { try { return /\/id\//.test(new URL(a.href).pathname); }
                          catch (e) { return true; } };
    const found = panel ? Array.from(panel.querySelectorAll('a[href]'))
      .filter(a => a !== link && idPath(a)) : [];
    const addresses = found.map(a => a.href);
    // What the chosen link says it does, its words, label and title, each
    // held to the same rule a press would be (is_safe_control).
    // The words of what its aria-labelledby and aria-describedby name are
    // its own too, a fee said beside it among them.
    // Each as its text and the alt, label and title of it and all inside
    // it, so a fee icon's alt is read (review of 00f6071d).
    const named = a => (found[0].getAttribute(a) || '').split(/\s+/).filter(Boolean)
      .map(id => { const el = document.getElementById(id); return el ? [el.textContent || '']
        .concat([el].concat(Array.from(el.querySelectorAll('*'))).flatMap(e =>
          ['alt', 'aria-label', 'title'].map(n => e.getAttribute(n) || ''))).join(' ') : ''; });
    const labels = found.length === 1 ? [found[0].textContent || '',
      found[0].getAttribute('aria-label') || '', found[0].getAttribute('title') || '']
      .concat(named('aria-labelledby'), named('aria-describedby'))
      .map(t => t.replace(/\s+/g, ' ').trim()) : [];
    // One the page has turned off, or set aside, is never asked for.
    // So is one whose row menu, the button that opens its panel, is.
    const off = '[aria-disabled="true"], [disabled], [hidden], [inert]';
    const turnedOff = found.some(a => a.closest(off)) || menus.some(b => b.closest(off));
    // A word for unread written in the title link, a badge in it, that its
    // own label and title do not hold, so a title "Neu: ..." is no mark.
    const said = link ? ((link.getAttribute('aria-label') || '') + ' ' +
                         (link.getAttribute('title') || '')) : '';
    const inTitle = link ? ((link.innerText || '').match(UNREAD_WORDS) || [])
      .some(w => !said.toLowerCase().includes(w.toLowerCase())) : false;
    // An image's alt, a label or a title of anything inside the title
    // link, an icon "Ungelesen" among them. The link's own label and
    // title are the document's title, and are not these.
    const inside = link ? Array.from(link.querySelectorAll('[alt], [aria-label], [title]'))
      .filter(shown).map(el => ['alt', 'aria-label', 'title'].map(a => el.getAttribute(a) || '').join(' '))
      .join(' ') : '';
    // The classes of what the row shows, and never of its menu button, the
    // panel it opens or the panel's actions, so a "mark-unread" action
    // there is no mark.
    const classes = [row].concat(own('[class]').filter(el => shown(el)
      && !(panel && panel.contains(el)) && !menus.some(b => b.contains(el))
      && !el.closest('[role="menu"], [role="listbox"], ' + dialogPart)))
      .map(el => el.getAttribute('class') || '').join(' ');
    const shownParts = own('*').filter(el => shown(el)
        && !(panel && panel.contains(el)) && !menus.some(b => b.contains(el))
        && !el.closest('[role="menu"], [role="listbox"], ' + dialogPart));
    // Adjacent badges can read as one word. Check the elements separately,
    // leaving out action labels and words already in the title's label.
    const titleMarks = (said.match(UNREAD_WORDS) || []).map(w => w.toLowerCase());
    const badge = shownParts.some(el => {
      const action = el.closest(control);
      if (action && (action !== link || el === link)) return false;
      const text = cellText(el).trim();
      if (!/^(neu|new|ungelesen|unread|unseen)$/i.test(text)) return false;
      if (!action) return true;
      const mark = text.toLowerCase();
      if (titleMarks.includes(mark)) return false;
      // A span may hold the start of "Neukunden" in the title's label,
      // with the rest in a text node or another span.
      if (mark !== 'neu') return true;
      const next = el.nextSibling;
      let continuation = '';
      if (next?.nodeType === Node.TEXT_NODE) continuation = next.data;
      if (next?.nodeType === Node.ELEMENT_NODE) continuation = outsidePanels(next);
      const tail = continuation.match(/^[a-zäöüß]+/i)?.[0];
      return !(tail && said.toLowerCase().includes(mark + tail.toLowerCase()));
    });
    // Words the page's style writes before or after what the row shows,
    // a status drawn from a data attribute among them (review of 2833a881).
    const drawn = [row].concat(shownParts)
      .flatMap(el => ['::before', '::after'].map(at => {
        const c = getComputedStyle(el, at).content || '';
        return c === 'none' || c === 'normal' ? '' : c.replace(/attr\(\s*([\w-]+)\s*\)/g,
          (m, name) => el.getAttribute(name) || '');
      })).join(' ');
    const isShown = shown(row);
    if (isShown && !tables.includes(row.closest('table'))) tables.push(row.closest('table'));
    const unread = /ungelesen|unread|unseen|\b(neu|new)\b|nicht\s+gelesen|\bnot\s+(yet\s+)?read\b/i;
    return {index, shown: isShown, links: links.length,
            title: link ? (link.innerText || '').replace(/\s+/g, ' ').trim() : '',
            dates, menus: menus.length,
            // A word for unread in a label, or written in a cell beside
            // the title. Also read a status word split across elements.
            marked: badge || unread.test(words + ' ' + text + ' ' + beside + ' ' + inside + ' ' + drawn)
              || (!!titleCell && unread.test(outsidePanels(titleCell, link))) || inTitle ||
              /ungelesen|unread|unseen|(^|[\s_-])(new|neu)([\s_-]|$)/i.test(classes),
            titleHref, addresses, turnedOff, panel: !!panel, labels,
            // The heaviest the title is drawn, its words in a strong or a
            // span of their own included.
            weight: link ? Math.max(...[link].concat(Array.from(link.querySelectorAll('*')).filter(shown))
              .map(el => parseInt(getComputedStyle(el).fontWeight, 10))) : NaN};
  });
  // Every table a shown date is written in, rows of another shape
  // included, so a second list of documents is never left unread.
  const dated = new Set();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {acceptNode: n =>
    n.parentElement && n.parentElement.closest('[role="dialog"], [role="alertdialog"], dialog')
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT});
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const at = node.parentElement;
    if (at && /\b\d{2}\.\d{2}\.\d{4}\b/.test(node.nodeValue) && at.closest('table') && shown(at))
      dated.add(at.closest('table'));
  }
  for (const table of tables) dated.delete(table);
  const listed = new Set(all);
  let strays = 0;
  for (const table of tables)
    for (const body of Array.from(table.tBodies))
      for (const r of Array.from(body.rows))
        if (!listed.has(r) && shown(r)) strays++;
  // A list still loading, said by aria-busy or a loading mark in or
  // around it.
  const region = tables.length ? (""" + _REGION + r""")(tables[0]) : null;
  const busy = !!region && (!!region.closest('[aria-busy="true"]') || Array.from(
    region.querySelectorAll('[aria-busy="true"], [role="progressbar"], [class*="spinner" i], ' +
                            '[class*="loading" i]')).some(shown));
  const dialog = false;
  // A set search or filter around the list can leave only matching rows.
  // A shown filter field in a panel stops the list, using its attributes
  // alone.
  const credential = /one-time-code|password|username|cc-|email|tel/i;
  const searchLike = /such|search|filter|query|^q$/i;
  const table = tables[0];
  const form = table ? table.closest('form') : null;
  const field = 'input, select, textarea';
  const fields = new Set(region ? region.querySelectorAll(field) : []);
  const pressed = '[aria-pressed="true"]';
  const chosen = pressed + ', [aria-selected="true"], ' +
    '[aria-current]:not([aria-current="false"]):not([aria-current=""])';
  const controls = new Set(region ? region.querySelectorAll(chosen) : []);
  // A sidebar control can be attached to the list by form or by the ID
  // of the part of the page it controls.
  if (form)
    for (const el of form.elements) {
      if (el.matches(field)) fields.add(el);
      if (el.matches(pressed)) controls.add(el);
    }
  if (table)
    for (const el of document.querySelectorAll(pressed + '[aria-controls]')) {
      const targets = el.getAttribute('aria-controls').split(/\s+/);
      if (targets.some(id => document.getElementById(id)?.contains(table)))
        controls.add(el);
    }
  const allChoice = t => /^(alle|alle dokumente|all|all documents)$/i.test(
    (t || '').replace(/\s+/g, ' ').trim());
  // A button, tab or link around the list that says it is pressed, chosen
  // or current is a filter unless it says all (review of 2833a881).
  // In a panel, the control's words are never read.
  const chosenControls = Array.from(controls).filter(el =>
      !el.closest(sel) && (el.closest(dialogPart) ? shown(el)
        : !allChoice(el.getAttribute('aria-label') || el.textContent || '')));
  // Keep the counts for a stop without returning any labels or values.
  const filterFacts = {filter_controls: chosenControls.length,
    filter_pressed_controls: chosenControls.filter(el => el.matches(pressed)).length,
    filter_controls_outside_list: chosenControls.filter(el => !region.contains(el)).length,
    filter_panel_fields: 0, filter_options: 0, filter_checked_fields: 0,
    filter_search_fields: 0, filter_date_fields: 0, filter_date_fields_at_default: 0};
  const fieldFilter = el => {
    if (el.closest(sel) || credential.test(el.getAttribute('autocomplete') || '')) return null;
    const inPanel = !!el.closest(dialogPart);
    if (inPanel && !shown(el)) return null;
    const type = (el.getAttribute('type') || 'text').toLowerCase();
    // A list box is taken for no filter only when its chosen option says
    // all, Alle, Alle Dokumente or All. Any other choice is a filter.
    if (el.tagName === 'SELECT') {
      if (inPanel) return 'filter_panel_fields';
      const choice = el.selectedIndex >= 0 ? el.options[el.selectedIndex].text : '';
      return allChoice(choice) ? null : 'filter_options';
    }
    // A chosen radio button is a filter unless its label says all.
    if (type === 'checkbox' || type === 'radio') {
      if (inPanel) return 'filter_panel_fields';
      if (!el.checked) return null;
      if (type === 'radio' && allChoice(
          (el.labels && el.labels.length ? el.labels[0].textContent : '')
          || el.getAttribute('aria-label') || '')) return null;
      return 'filter_checked_fields';
    }
    const named = [el.name, el.id, el.getAttribute('placeholder'), el.getAttribute('aria-label')]
      .some(n => searchLike.test(n || ''));
    const date = ['date', 'month', 'week'].includes(type);
    const typed = type === 'search' || el.getAttribute('role') === 'searchbox'
      || date
      || (['text', ''].includes(type) || el.tagName === 'TEXTAREA') && named;
    if (!typed) return null;
    if (inPanel) return 'filter_panel_fields';
    const value = el.value || '';
    if (!value.trim()) return null;
    // A match to the markup default is a clue about the field's initial state.
    if (date && value === el.defaultValue) filterFacts.filter_date_fields_at_default += 1;
    return date ? 'filter_date_fields' : 'filter_search_fields';
  };
  let filtered = chosenControls.length > 0;
  for (const el of fields) {
    const key = fieldFilter(el);
    if (!key) continue;
    filtered = true;
    filterFacts[key] += 1;
  }
  // A table that says it has more rows than it holds, as a list drawn a
  // part at a time does.
  const rowcount = tables.length ? tables[0].getAttribute('aria-rowcount') : null;
  const moreRows = rowcount !== null && !(parseInt(rowcount, 10) >= 0
    && parseInt(rowcount, 10) <= tables[0].rows.length);
  return {rows, tables: tables.length + dated.size, strays, busy, filtered, filterFacts,
          dialog, moreRows};
}""") % {"title": repr(TITLE_LINK), "menu": repr(ROW_MENU), "dialog": repr(_DIALOG_PARTS)}

_FILTER_FACT_KEYS = ("filter_controls", "filter_pressed_controls", "filter_controls_outside_list",
                     "filter_panel_fields", "filter_options", "filter_checked_fields",
                     "filter_search_fields", "filter_date_fields", "filter_date_fields_at_default")

# How many listed rows the last read left aside, by why. Counts only.
_left = {"unread": 0}


def left_aside() -> dict:
    return dict(_left)


# A title drawn this heavy or heavier, semibold and up, is taken for unread,
# whatever the other rows look like, so one unread row or a list of them
# all is never taken for read.
BOLD = 600


def _looks_unread(row) -> bool:
    weight = row["weight"]
    return bool(row["marked"] or not isinstance(weight, int) or weight >= BOLD)


def _row_ids(hrefs) -> set:
    try:
        paths = [urlsplit(href).path for href in hrefs]
    except ValueError:
        raise ListStopped("A comdirect row's title link cannot be read.",
                          guard="row_link_unreadable") from None
    return {m.group(1) for path in paths for m in ROW_ID_RE.finditer(path)}


def _read_rows(page) -> dict:
    seen = page.evaluate(_ROWS_JS, ROWS)
    seen["hidden"] = sum(1 for row in seen["rows"] if not row["shown"])
    seen["rows"] = [row for row in seen["rows"] if row["shown"]]
    return seen


# The pause between two reads of a list that is settling.
SETTLE_MS = 500
# How long the same rows, in the same order, must be read before the list
# is taken, two and a half seconds.
STEADY_MS = 2500
# The longest a list may take to settle before the run stops.
SETTLE_LIMIT_MS = 12000
# How long the page's own requests are waited for first.
IDLE_MS = 5000


# The page's own requests still out, by tab, heard from the moment the run
# took the tab (watch_requests).
_INFLIGHT = {}


def watch_requests(page) -> set:
    """The requests on comdirect's own hosts that page has asked and not had
    answered, kept from now on. Called when the run takes the tab, and again
    by each read of the list, which adds nothing to a tab already heard."""
    key = id(page)
    if key in _INFLIGHT and _INFLIGHT[key][0] is page:
        return _INFLIGHT[key][1]
    out = set()

    def asked(request):
        try:
            if is_safe_url(request.url or ""):
                out.add(request)
        except Exception:
            pass

    def answered(request):
        out.discard(request)
    try:
        page.on("request", asked)
        page.on("requestfinished", answered)
        page.on("requestfailed", answered)
    except Exception:
        pass
    _INFLIGHT[key] = (page, out)
    return out


def _row_key(row) -> tuple:
    return (row["title"], row["titleHref"], tuple(row["addresses"]), tuple(row["dates"]))


def _settled_rows(page) -> dict:
    """The rows once the page's requests are done, as far as the browser
    says, and reads SETTLE_MS apart have found the same rows in the same
    order for STEADY_MS with nothing saying the list is still loading, or a
    stop. A page whose requests never settle, and any read or wait that
    fails, a closed tab among them, stops the list and never fails a
    document."""
    try:
        page.wait_for_load_state("networkidle", timeout=IDLE_MS)
    except Exception:
        # A request still out may yet bring rows, so the list is not read
        # (review of db3c6d9e).
        raise ListStopped("The comdirect PostBox is still asking for its rows.",
                          guard="network_not_idle") from None
    inflight = watch_requests(page)
    last, steady = None, 0
    for _ in range(max(3, (SETTLE_LIMIT_MS + STEADY_MS) // SETTLE_MS)):
        try:
            seen = _read_rows(page)
        except Exception:
            raise ListStopped("The comdirect PostBox could not be read.",
                              guard="rows_unreadable") from None
        if seen.get("dialog"):
            # Nothing more is read of a page showing a blocking dialog.
            return seen
        # A request of the page's own still out resets the count, so the
        # rows are taken only when none was out for the whole while.
        now = (tuple(_row_key(row) for row in seen["rows"]), seen["hidden"], seen["strays"],
               bool(seen.get("filtered")), bool(inflight), bool(seen.get("busy")))
        steady = steady + 1 if now == last and not inflight else 0
        if steady >= 2 and steady * SETTLE_MS >= STEADY_MS and not now[-1]:
            return seen
        last = now
        try:
            page.wait_for_timeout(SETTLE_MS)
        except Exception:
            raise ListStopped("The comdirect PostBox could not be read.",
                              guard="rows_unreadable") from None
    if inflight:
        raise ListStopped("The comdirect PostBox is still asking for its rows.",
                          guard="network_not_idle")
    raise ListStopped("The comdirect PostBox is still loading.", guard="list_still_loading")


def _shows_more(page, shown: int) -> bool:
    """True when the page shows a pager, a count larger than the number of
    rows shown, or a control for more rows outside document rows and dialogs.
    A control in the table's foot or a row of its own counts too."""
    row_or_dialog = ROWS + ", " + _DIALOG_PARTS
    more = [control for role in ("button", "link")
            for control in page.get_by_role(role, name=MORE_LABEL).all()
            if not control.evaluate("(el, sel) => !!el.closest(sel)", row_or_dialog)]
    if any(control.is_visible() for control in more):
        return True
    # A pager stops the list, unless all it holds is a one-page pager's
    # words, "Seite 1 von 1", and no control.
    for pager in page.locator(PAGER).all():
        if pager.is_visible() and not _ONE_PAGE.fullmatch(" ".join(pager.evaluate(
                "el => el.querySelector('a, button, input, select, [role=\"button\"], "
                "[role=\"link\"], [tabindex]') ? '' : (el.innerText || '')").split())):
            return True
    # A link that says a next page follows, shown or not, a <link> in the
    # page's head among them.
    if any(not control.evaluate("(el, sel) => !!el.closest(sel)", ROWS)
           for control in page.locator(REL_NEXT).all()):
        return True
    try:
        text = page.evaluate(_WORDS_OUTSIDE_ROWS_JS, ROWS)
    except Exception:
        # A page whose words cannot be read cannot say it is whole.
        return True
    try:
        region = page.evaluate(_REGION_WORDS_JS, ROWS)
    except Exception:
        return True
    # A way back to an earlier page, shown, or marked rel="prev" whether
    # shown or not, says this may be a later page, unless a count read
    # whole or "Seite 1 von 1" says the list is its one page.
    back = [control for role in ("button", "link")
            for control in page.get_by_role(role, name=PREV_LABEL).all()
            if control.is_visible()] + page.locator(REL_PREV).all()
    # A way back excused only by a count read whole, "1 - 9 von 9", in the
    # table's caption or foot or in the pager that holds it, never by a
    # widget beside the list (review of 00f6071d).
    for control in back:
        if control.evaluate("(el, sel) => !!el.closest(sel)", row_or_dialog):
            continue
        try:
            near = control.evaluate(_BACK_WORDS_JS, [ROWS, PAGER])
        except Exception:
            return True
        if not any(_COUNT_ENDS.match(near, m.end()) and _range(m) == (1, shown, shown)
                   for m in OF_TOTAL.finditer(near)):
            return True
    # Around the list, every number must be a count of exactly the rows
    # shown, or say the list is its one page. Anything else fails closed.
    return not _counts_whole(text, shown, _OF_A_NUMBER, _SLASHED) \
        or not _counts_whole(region, shown, re.compile(r"\d"))


# The words of a way back's own pager, if it is in one, and of the list's
# table's caption and foot.
_BACK_WORDS_JS = r"""(el, [sel, pager]) => {
  const own = el.closest(pager);
  const row = document.querySelector(sel);
  const table = row && row.closest('table');
  const parts = [own].concat(table ? Array.from(table.querySelectorAll(
    ':scope > caption, :scope > tfoot')) : []).filter(Boolean);
  return parts.map(p => p.innerText || '').join(' ');
}"""


def _whole_signals(page, shown: int) -> dict:
    """Which of the signs that the list is all there the page shows, each
    yes or no: a count read whole, "1 - 9 von 9", whose last row and total
    are the rows shown, or a pager that says it is the one page, "Seite 1
    von 1". The list is taken only with one of them (review of 2907d960),
    and only one in the PostBox's own part of the page, around its table, so
    another widget's pager says nothing of it (review of db3c6d9e)."""
    text = page.evaluate(_LIST_WORDS_JS, ROWS)
    full = any(_COUNT_ENDS.match(text, m.end()) and _range(m) == (1, shown, shown)
               for m in OF_TOTAL.finditer(text))
    return {"full_count_shown": bool(full), "one_page_shown": bool(_ONE_PAGE.search(text))}


def _range(m) -> tuple:
    """A count read whole as its first row, last row and total."""
    return tuple(int(re.sub(r"\D", "", group)) for group in m.groups())


def _counts_whole(text: str, shown: int, *loose) -> bool:
    """Whether every count in `text` says the list is the rows shown, and
    no number `loose` finds stands outside such a count. A count read
    whole, "1 - 9 von 9" or "1 - 9 / 9", names the last row shown and a
    total, and both must be the rows shown. Anything else fails closed."""
    totals = list(OF_TOTAL.finditer(text))
    # A number of documents beside no count read whole, "45 Dokumente",
    # must be the rows shown.
    # Its number is what is looked for in a count read whole, so the "1" of
    # "Dokumente 1 - 10 von 10" is that count's and no total of its own.
    counted = [m for pattern in (_COUNTED, _COUNTED_AFTER) for m in pattern.finditer(text)
               if not any(t.start() <= m.start(1) < t.end() for t in totals)]
    if any(int(re.sub(r"\D", "", m.group(1))) != shown for m in counted):
        return False
    whole = totals + counted + list(_ONE_PAGE.finditer(text))
    if any(not any(t.start() <= m.start() < t.end() for t in whole)
           for pattern in loose for m in pattern.finditer(text)):
        return False
    for m in totals:
        if not _COUNT_ENDS.match(text, m.end()):
            return False
        # "1 - 9 von 9" only. "8 - 10 von 10" is a later part of the list.
        if _range(m) != (1, shown, shown):
            return False
    return True


def _rows_shown(page) -> bool:
    """Whether the page shows a document row, which says nothing of what it
    holds. A page that cannot say is taken to show one, and so is a tab that
    is not on comdirect's site before and after the count, or that moved
    during it, so no claim is made of a page this app did not read."""
    try:
        before = page.url or ""
        if not is_safe_url(before):
            return True
        count = page.locator(ROWS + ":visible").count()
        after = page.url or ""
        if after != before or not is_safe_url(after):
            return True
        return count > 0
    except Exception:
        return True


# What a stop says when no document list shows. A tester's failure files
# (#259) show a run that began on comdirect's page after sign-in, with no
# document row on it and many dialog elements that are not row panels, and
# not on the PostBox. comdirect asks for a TAN when the PostBox is opened, not
# at sign-in, so the person is told to open it and answer that themselves. A
# notice is named only as a thing to close by hand, since nothing says that
# one is what stopped the run.
NO_LIST_WORDS = ("No document list is showing, so the PostBox is probably not open yet. In the "
                 "comdirect window, open the PostBox yourself and enter the TAN comdirect asks "
                 "for, then wait until your documents show. If a notice is also on the page, "
                 "close it yourself. Then run again.")
NO_ROWS_WORDS = ("No document list is showing, so the PostBox is probably not open yet. In the "
                 "comdirect window, open the PostBox yourself and enter the TAN comdirect asks "
                 "for, then wait until your documents show. Then run again.")

# The same stop when the tab is already at the PostBox's address. The page is
# open then, and it shows no documents, so it is not told to open it again.
OPEN_NO_LIST_WORDS = ("The PostBox page is open but shows no documents. Check that it has "
                      "finished loading and that you entered the TAN comdirect asked for. If a "
                      "notice is also on the page, close it yourself. Then run again.")
OPEN_NO_ROWS_WORDS = ("The PostBox page is open but shows no documents. Check that it has "
                      "finished loading and that you entered the TAN comdirect asked for. Then "
                      "run again.")


def _no_list_words(facts: dict, notice: bool) -> str:
    """What a stop with no document row says, by whether the tab is at the
    PostBox's address and whether a dialog shows."""
    at = bool((facts or {}).get("on_postbox_address"))
    if at:
        return OPEN_NO_LIST_WORDS if notice else OPEN_NO_ROWS_WORDS
    return NO_LIST_WORDS if notice else NO_ROWS_WORDS


def dialog_block(page):
    """What stops the read, as (guard, words, counts), or None when the
    dialogs leave the list readable. With no document row showing it gives
    the PostBox guidance instead."""
    if not dialog_shown(page):
        return None
    if not _rows_shown(page):
        facts = shape_facts(page)
        return ("no_list_with_notice", _no_list_words(facts, True), facts)
    return ("dialog_shown", "comdirect shows a dialog. Answer or close it yourself.", {})


def is_postbox(page) -> bool:
    """A signed-in tab on kunde.comdirect.de that shows document rows."""
    try:
        return (is_safe_url(page.url or "") and not looks_signed_out(page)
                and page.locator(ROWS + ":visible").count() > 0)
    except Exception:
        return False


# What a page shows of the PostBox's shape, as counts only and no word of it
# (#259). They say what a page shows where no document row does. The page's
# own address, read in the same evaluation, must be comdirect's.
_SHAPE_JS = r"""(parts) => {
  const shown = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
    && getComputedStyle(el).visibility !== 'hidden';
  const n = sel => Array.from(document.querySelectorAll(sel)).filter(shown).length;
  // Only whether the tab is at the PostBox's address, a fixed path and never
  // a word of the page, so a failure file says which page a run began on.
  return {href: location.href, on_postbox_address:
            location.pathname === parts.path ? 1 : 0,
          tables_shown: n('table'), table_rows_shown: n('tr'),
          row_links_shown: n(parts.link), row_menus_shown: n(parts.menu),
          dialogs_shown: n('[role="dialog"], [role="alertdialog"], dialog[open]'),
          document_rows_hidden: Array.from(document.querySelectorAll(parts.row))
            .filter(el => !shown(el)).length};
}"""


_SHAPE_FACT_KEYS = ("on_postbox_address", "tables_shown", "table_rows_shown", "row_links_shown", "row_menus_shown",
                    "dialogs_shown", "document_rows_hidden")


def _counts_of(got, keys) -> dict:
    """Only the app's own keys, each read by name and kept when it is a whole
    number of 0 or more, at most 1000, so nothing else a page returns reaches
    a file and a large count still shows as a large one."""
    if not isinstance(got, dict):
        return {}
    return {k: min(got[k], _DIALOG_FACT_MAX) for k in keys
            if type(got.get(k)) is int and got[k] >= 0}


def shape_facts(page) -> dict:
    """Counts of the parts of a PostBox row that the page shows, and nothing
    else of it. Empty when the page cannot say, and when the tab is not on
    comdirect's site before the count, after it, or in the page the count
    was made in, or moved during it, so no count of another site is kept."""
    try:
        before = page.url or ""
        if not is_safe_url(before):
            return {}
        got = page.evaluate(_SHAPE_JS, {"row": ROWS, "link": TITLE_LINK, "menu": ROW_MENU,
                                        "path": POSTBOX_PATH})
        after = page.url or ""
        if after != before or not is_safe_url(after) or not is_safe_url(str(got.get("href"))):
            return {}
        return _counts_of(got, _SHAPE_FACT_KEYS)
    except Exception:
        return {}


def list_documents(page) -> List[dict]:
    """Every row of the PostBox, or a stop that names its guard. The list
    is read whole or not at all."""
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise ListStopped("Open the PostBox in the signed-in comdirect window.",
                          guard="postbox_not_signed_in")
    seen = _settled_rows(page)
    if seen.get("dialog") and not _rows_shown(page):
        # A dialog where no document row shows. That is a notice over the
        # PostBox, an empty one, or another page, and the stop says only
        # what is known.
        facts = shape_facts(page)
        raise ListStopped(_no_list_words(facts, True), guard="no_list_with_notice",
                          facts=facts)
    if seen.get("dialog"):
        # No dialog text is returned. A sign-in or a code asked again shows as one.
        raise ListStopped("comdirect shows a dialog over the PostBox. Answer or close it "
                          "yourself, then run again.", guard="dialog_shown",
                          facts=dialog_facts(page))
    rows = seen["rows"]
    if not rows:
        facts = shape_facts(page)
        raise ListStopped(_no_list_words(facts, False), guard="no_visible_rows", facts=facts)
    if seen["hidden"]:
        # A document row the page does not show may be one the list holds
        # and the person cannot see, so the list is not read without it.
        raise ListStopped("The comdirect PostBox holds a document row it does not show.",
                          guard="hidden_row_present")
    if seen["tables"] != 1:
        raise ListStopped("The comdirect PostBox rows are in more than one table.",
                          guard="rows_in_more_than_one_table")
    if seen["strays"]:
        raise ListStopped("The comdirect PostBox shows a row this app does not recognize, "
                          "so its list is not read whole.", guard="row_shape_unrecognized")
    if seen.get("moreRows"):
        raise ListStopped("The comdirect PostBox table says it has more rows than it shows.",
                          guard="table_says_more_rows")
    if seen.get("filtered"):
        facts = _counts_of(seen.get("filterFacts"), _FILTER_FACT_KEYS)
        raise ListStopped("The comdirect PostBox has a search or filter filled in, so its "
                          "rows may be only what it matched. Clear it and run again.",
                          guard="list_filtered", facts=facts)
    try:
        more = _shows_more(page, len(rows))
    except Exception:
        raise ListStopped("The comdirect PostBox could not be read.",
                          guard="rows_unreadable") from None
    if more:
        raise ListStopped("The comdirect PostBox shows a further page, a show-more control "
                          "or more documents than rows, which this app does not press, so "
                          "its list is not read whole.", guard="further_page_shown")
    try:
        signals = _whole_signals(page, len(rows))
    except Exception:
        raise ListStopped("The comdirect PostBox could not be read.",
                          guard="rows_unreadable") from None
    if not any(signals.values()):
        # Nothing on the page says the rows are all there is, so the list is
        # not taken, and nothing is recorded.
        raise ListStopped("The comdirect PostBox shows no count of its documents or one-page "
                          "pager, so it cannot be told to be the whole list.",
                          guard="list_not_shown_whole")
    documents = []
    for row in rows:
        if row["links"] != 1 or not row["title"]:
            raise ListStopped("A comdirect document does not have a recognizable title.",
                              guard="unrecognized_title")
        if not isinstance(row["weight"], int):
            raise ListStopped("A comdirect document's title does not say whether it is read.",
                              guard="unread_state_unknown")
        found = DATE.match(row["dates"][0]) if len(row["dates"]) == 1 else None
        try:
            date = datetime(int(found.group(3)), int(found.group(2)),
                            int(found.group(1))).date().isoformat()
        except (AttributeError, ValueError):
            raise ListStopped("A comdirect document does not have one recognizable date.",
                              guard="unrecognized_date") from None
        if not row["panel"]:
            raise ListStopped("A comdirect row's menu button names no panel of the row.",
                              guard="menu_panel_not_found")
        if len(row["addresses"]) != 1:
            raise ListStopped("A comdirect row does not have exactly one document address.",
                              guard="document_address_not_one")
        if row["turnedOff"]:
            raise ListStopped("A comdirect row's document address is turned off on the page.",
                              guard="document_address_turned_off")
        if not _says_download(row["labels"]):
            raise ListStopped("A comdirect row's document link does not say it is a download.",
                              guard="document_link_not_safe")
        own_id = document_address(row["addresses"][0])
        if _row_ids([row["titleHref"]]) - {own_id}:
            raise ListStopped("A comdirect row's title link names another id than its "
                              "document address.", guard="title_id_not_its_own")
        documents.append({"title": row["title"], "date": date, "category": "", "account": "",
                          "id": own_id, "address": row["addresses"][0],
                          "unread": _looks_unread(row)})
    if len({row["id"] for row in documents}) != len(documents):
        raise ListStopped("Two comdirect rows have the same document id.",
                          guard="document_id_shared")
    return documents


# An amount of money, a price said beside a download (review of 04075345).
MONEY = re.compile(r"€|\bEUR\b|\beuros?\b|\d[.,]\d{2}(?![\d.,])|\d\s*[.,]\s*[-\u2010-\u2015\u2212]", re.I)


def _says_download(labels) -> bool:
    """Whether the link's words, label and title each say what a document's
    own control says, and none says anything forbidden, as a press would be
    held to. One of them at least must say it. The words of what its
    aria-labelledby and aria-describedby name must say nothing forbidden
    and no amount of money, nor may any of its own."""
    labels = list(labels or [])
    own, beside = [label for label in labels[:3] if label], [label for label in labels[3:] if label]
    # Each is held to the whole rule, the words named by aria-labelledby
    # and aria-describedby too (review of 2833a881).
    return (bool(own) and all(is_safe_control(label) for label in own + beside)
            and not any(MONEY.search(label) for label in own + beside))


def collect_documents(page, keep=None, config=None) -> List[dict]:
    rows = list_documents(page)
    _left.update(unread=sum(1 for row in rows if row["unread"]))
    # The row's id, so a document is known by it, and two of one day and
    # kind are told apart by their file names (unique_path's distinguisher).
    return [{"title": row["title"], "date": row["date"], "category": row["category"],
             "account": row["account"], "document_id": row["id"]}
            for row in rows if not row["unread"] and (keep is None or keep(row["date"]))]


def unread_rows(page) -> dict:
    rows = list_documents(page)
    return {"rows": len(rows), "unread": sum(row["unread"] for row in rows)}


def postbox_facts(page) -> dict:
    """Counts and yes or no about the open page's rows, for Diagnose, so a
    second round can see where a run would stop without a word of the
    page. Nothing is pressed, and nothing is read of a page that is not
    comdirect's, or that moved on to its sign-in."""
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise ListStopped("Open the PostBox in the signed-in comdirect window.",
                          guard="postbox_not_signed_in")
    seen = _read_rows(page)
    if seen.get("dialog"):
        # Nothing more is read of a page showing a blocking dialog.
        return {"dialog_shown": True}
    rows = seen["rows"]
    return {
        "rows": len(rows), "tables": seen["tables"], "other_rows": seen["strays"],
        "with_title": sum(1 for row in rows if row["links"] == 1 and row["title"]),
        "with_one_date": sum(1 for row in rows if len(row["dates"]) == 1
                             and DATE.match(row["dates"][0])),
        "with_id_in_title": sum(1 for row in rows if _row_ids([row["titleHref"]])),
        "with_one_menu": sum(1 for row in rows if row["menus"] == 1),
        "with_menu_panel": sum(1 for row in rows if row["panel"]),
        "with_safe_link_words": sum(1 for row in rows if _says_download(row["labels"])),
        "with_expected_query_key": sum(1 for row in rows if len(row["addresses"]) == 1
                                       and _query_keys(row["addresses"][0]) == [DOCUMENT_QUERY_KEY]),
        "with_document_address": sum(1 for row in rows if len(row["addresses"]) == 1
                                     and _address_id(row["addresses"][0])),
        "address_id_matches_title_id": sum(
            1 for row in rows if len(row["addresses"]) == 1
            and _row_ids([row["titleHref"]]) == {_address_id(row["addresses"][0])}),
        "with_two_or_more_addresses": sum(1 for row in rows if len(row["addresses"]) > 1),
        "unread": sum(1 for row in rows if _looks_unread(row)),
        "further_page_shown": bool(rows) and _shows_more(page, len(rows)),
        "search_filled": bool(seen.get("filtered")),
        "dialog_shown": bool(seen.get("dialog")),
        "table_says_more_rows": bool(seen.get("moreRows")),
        **(_whole_signals(page, len(rows)) if rows else
           {"full_count_shown": False, "one_page_shown": False}),
    }


def _query_keys(href: str) -> list:
    try:
        return [key for key, _ in parse_qsl(urlsplit(href).query, keep_blank_values=True)]
    except ValueError:
        return []


def _address_id(href: str) -> str:
    try:
        return document_address(href)
    except ListStopped:
        return ""


def leaves_alone(title):
    # Nothing is pressed for any row, so no title is left for the person.
    return False


def document_address(href: str) -> str:
    """The id of a row's document address, or a stop that names what was
    wrong with it. https, kunde.comdirect.de exactly with no user or port,
    the recording's path ending in /id/ and the id, and its one query
    parameter, and nothing else."""
    try:
        parts = urlsplit(href)
        port = parts.port
        pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        pairs, parts, port = None, None, None
    found = DOCUMENT_PATH_RE.fullmatch(parts.path) if parts else None
    if (parts is None or parts.scheme != "https" or parts.hostname != DOCUMENT_HOST
            or parts.netloc != DOCUMENT_HOST or port is not None or parts.fragment
            or not found or len(pairs) != 1
            or pairs[0][0] != DOCUMENT_QUERY_KEY
            or not DOCUMENT_QUERY_VALUE_RE.fullmatch(pairs[0][1])):
        raise ListStopped("A comdirect row's document address is not one this app takes.",
                          guard="document_address_refused")
    return found.group(1)


# What download_document gives for a row that looks unread when its turn
# comes, left for the person.
LEFT_UNREAD = "left unread"
# What it gives when no row of the list has the document's id now, a
# document comdirect took away or replaced. Not a failure.
NOT_LISTED = "not listed"


def _stop(message: str, guard: str):
    return ListStopped(message, guard=guard)


def download_document(page, title, date, path, *, occurrence=0, account="",
                      document_id="") -> bool:
    """The PDF of the row whose document id is `document_id`, asked for at
    its own document address and saved at `path`. Nothing is pressed. The
    list is read again whole first, so the address is the one the row holds
    now and passed document_address. NOT_LISTED when no row has that id
    now, LEFT_UNREAD when the row looks unread now, and False when this
    document alone could not be had."""
    if not document_id:
        raise _stop("No document id was recorded for this comdirect document.",
                    "document_id_not_recorded")
    found = [row for row in list_documents(page) if row["id"] == document_id]
    if not found:
        log.info("no row of the PostBox has this document's id now")
        return NOT_LISTED
    row = found[0]
    if row["unread"]:
        # Left for the person, as the list leaves it, with nothing recorded,
        # before its title is compared, as a badge that marks it may be in
        # the title's own words.
        return LEFT_UNREAD
    if (row["title"], row["date"]) != (title, date):
        raise _stop("A comdirect row's title or date changed since it was listed.",
                    "document_changed")
    # A file is never written over. The caller names a path no file has.
    if os.path.exists(path):
        raise _stop("A file is already where the document would be saved.",
                    "file_already_there")
    response = None
    try:
        response = page.context.request.get(row["address"], max_redirects=0,
                                            timeout=60000)
        status = response.status
        kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        if 300 <= status < 400:
            raise _stop("comdirect answered the document with a redirect, which is not "
                        "followed.", "download_redirected")
        if status in (401, 403):
            raise _stop("comdirect refused the document. Sign in again and open the "
                        "PostBox.", "download_refused")
        if status == 429:
            # comdirect asks for a pause, so no further document is asked.
            raise _stop("comdirect asked PaperPull to slow down. Run again later.",
                        "download_rate_limit")
        if status != 200:
            # This document only, which the next run asks for again.
            log.info("the document was answered with status %s", status)
            return False
        if kind in ("text/html", "application/xhtml+xml"):
            raise _stop("comdirect answered the document with a page, perhaps its "
                        "sign-in page.", "download_was_a_page")
        if kind not in ("application/pdf", "application/x-pdf"):
            raise _stop("comdirect's answer was not a PDF.", "download_not_a_pdf")
        try:
            data = intake.body(response)
        except intake.TooLarge:
            raise _stop("The document was larger than PaperPull takes in.",
                        "download_too_large") from None
        if not data.startswith(b"%PDF"):
            raise _stop("comdirect's answer was not a PDF.", "download_not_a_pdf")
    except ListStopped:
        raise
    except Exception as e:
        log.info("the document could not be asked for (%s)", type(e).__name__)
        return False
    finally:
        if response is not None:
            try:
                response.dispose()
            except Exception:
                pass
    return delivery.place(data, path).ok


# ---------------------------------------------------------------------------
# Diagnose survey. Read-only and on the page the person left open. Nothing
# is followed, pressed or downloaded, no screenshot is taken, and nothing
# of the page is written but counts and yes or no.
# ---------------------------------------------------------------------------
def _page_summary(page) -> dict:
    """The open page as counts and yes or no only. No address, title,
    heading or control's words are read into it, shaped or not, so a name
    on the page, the account holder's or another's, cannot reach a file a
    tester sends (review of 8f4ae0ba)."""
    out = {}
    try:
        out["on_site"] = is_safe_url(page.url or "")
    except Exception:
        out["on_site"] = False
    if not out["on_site"]:
        # Nothing is read off a page of another site.
        return out
    try:
        out["headings"] = page.locator("h1, h2, h3").count()
    except Exception:
        pass
    for role in ("link", "button", "tab", "menuitem"):
        try:
            out[role + "s"] = page.get_by_role(role).count()
        except Exception:
            pass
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
