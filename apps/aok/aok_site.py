"""AOK's postbox, read in the signed-in tab the person left open.

When the site changes, repair this file only.

STATUS (#303). Built from one recording of a tester's own click on a
document's file name in an opened message, and not yet run against the
live site. What the recording shows, and what this file holds to:
  - Meine AOK is on meine.aok.de. The postbox, the Postfach, is a page
    there whose address ends in /inbox. The person opens it. This app opens
    no page by its address and presses nothing to get there.
  - The page's data is not on meine.aok.de. Its own calls go to
    api.aok.de, under /in-and-outbox/. A message is
    GET /in-and-outbox/postbox-entries/<uuid>, which answers JSON with
    its id, its read time (readAt), its date (createdAt) and its
    attachments, each with an id, a file name, a content type, a size and a
    date. Clicking an attachment's file name made one more call,
    GET /in-and-outbox/attachments/<uuid>, which answered a PDF, and the
    page handed it on as a download. The attachment's own id, not the
    message's, is in that address.
  - So nothing is pressed. A document is an attachment, known by its
    attachment id. Its address is built from that id alone, checked exactly
    (document_address), and asked for once with the signed-in window's
    cookies, following no redirect.
What the recording does not show, and how each is handled:
  - How the list is delivered. The recording starts at one opened message,
    so the list call is not in it. This app reloads the postbox tab it was
    given, which is the page's own address and nothing else, and listens
    to what that page asks of GET /in-and-outbox/postbox-entries. That path
    is a guess from the one the recording shows, and the list's shape is
    read leniently and held to positive evidence (below). When no such
    answer is heard, the list stops with a guard word that says so.
  - Whether the list is whole. It is taken only when the answer itself says
    so, a total that is exactly the entries given, a last page, or no
    further page. A numbered list with a total is read page by page when
    the first call names the page field. The pages must agree on a second
    read. Before asking for an attachment, its page must still agree.
    A list that cannot be read whole stops.
  - Whether a message is read. Only an entry whose list answer carries a
    read time (readAt) that is filled is taken. An entry with it empty is
    left for the person, counted, never asked for, since AOK may mark a
    message read when its detail is asked for. A list that carries no read
    mark at all stops the run, since read is then not proven.
  - Where an entry's attachments are listed. When the list entry holds an
    attachments list the ids are taken from it, and otherwise the entry's own
    detail call, the one the recording shows, is asked for, only for an
    entry shown as read.
  - Whether api.aok.de takes the window's cookies. The recording shows the
    page's own call, not what it carried. A refusal stops the run with the
    guard download_refused, and Diagnose says how far a run got.
  - Whether one sign-in shows family members' documents, and the names of the
    entry's fields. Only id, readAt, createdAt, attachments, fileName,
    contentType and a subject, when there is one, are read, and no
    document is told by a person's name.

SAFETY. A statutory health insurer's portal, where a press can send a sick
note, submit a bill for a refund, apply for a benefit, a card or family
insurance, change a tariff, the bank details or the address, cancel a
membership, or grant someone access to the electronic patient record.
  Strictly READ-ONLY. Nothing on AOK's pages is pressed, typed into,
  selected or submitted. The navigations are opening Meine AOK in a tab
  this run opened itself, when no tab of the person's is on its site, and
  reloading the person's own postbox tab at its own address, which must
  end where it began. The requests are GETs for an address built by this
  file on api.aok.de exactly, never following a redirect. AOK's own
  scripts are trusted not to act against the person (SECURITY.md).
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from time import monotonic
from typing import List, Optional
from urllib.parse import parse_qsl, unquote, urldefrag, urlsplit

from paperpull_core import redirects
from paperpull_core import delivery, intake
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.words import _fixed_fields

log = logging.getLogger("aok_docs.site")

# The host of the pages, where the person signs in and the postbox is.
PAGE_HOST = "meine.aok.de"
# The host of the data, where the recording's message and PDF came from. It
# is asked of by address only, and no tab of the person's is taken there.
API_HOST = "api.aok.de"
# Every host an address of this app may be on, exactly. The rest of aok.de,
# the public pages of every regional AOK, is not.
ALLOWED_HOSTS = (PAGE_HOST, API_HOST)
API_BASE = "https://" + API_HOST + "/in-and-outbox"

BASE = "https://" + PAGE_HOST
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the address the request names (#303).
    "login": BASE + "/",
}


class ListStopped(RuntimeError):
    """The complete postbox list could not be read safely."""

    def __init__(self, message: str, *, guard: str = "guard_not_named"):
        super().__init__(message)
        # A diagnostic key supplied by the app at the point where it stops.
        self.guard = guard


class DownloadStopped(RuntimeError):
    """A document could not be asked for safely. Not a stop of the list: the
    listing is left as it was, and the run stops with this reason."""

    def __init__(self, message: str, *, guard: str = "guard_not_named"):
        super().__init__(message)
        self.guard = guard


class SessionExpired(ListStopped):
    """AOK shows its sign-in page."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on meine.aok.de or api.aok.de exactly.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a German statutory health insurer, whose
# pages may be in German or English, from CHECK24's guard for a portal of
# contracts. Never cancel a membership or revoke anything, never switch a
# tariff, never apply for, book, order or renew anything, never pay or
# change how contributions are paid, never send a sick note or submit a
# bill, never grant access to the patient record, never send, upload, print
# or share, never change a setting or the person's data, and never change a
# document's read mark, folder or presence.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # A health insurer's own, German. Submitting a sick note, a bill or a
    # form, passing anything on, signing a family member on or off, a
    # chosen tariff, an appointment, and anything that grants another
    # person or a practice access, the patient record (ePA) above all.
    r"einreich|(ue|ü)bermittel|\banmeld|\bummeld|\bkrankmeld(en|e)\b|"
    r"\bwahltarif|\btermin|\bpatientenakte|\bepa\b|\bberechtig|\bvollmacht|"
    r"\bvertret(er|ung)\b|\bzugriff|\bfoto\b|"
    # A bonus programme's notice is a document, its points and payouts are not.
    r"\bbonus\w*\s+(einl|anforder|auszahl|einreich|punkte|sammeln|aktivier|teilnehm)|"
    r"\bappointment|\bauthori[sz]|\bgrant\b|\bconsent|"
    # Canceling and revoking, German. A Kündigungsbestätigung is the
    # confirmation of a cancellation already made, a document the request
    # asks for, so only that one word is let past "kündig". "Widerruf" and
    # "widerrufen" revoke a contract, while a Widerrufsbelehrung is its
    # notice, a document. "kündig" anywhere in a word, so a glued
    # Vertragskündigung or Sonderkündigung is refused too (CHECK24's review, #290).
    r"(k(ue|ü)ndig(?!ungsbest(ae|ä)tigung)|\bwiderruf(en|e|s?formular)?\b|"
    r"widersprech|widerspruch|\bstornier|\bstorno\b|\bruhend|\bpausier|"
    # Ending, dissolving, closing, moving or resting a contract, German,
    # and asking for or making a document, which can start a paper copy or
    # a fee. A document's own name says none of these.
    r"beend|vertragsende|aufl(oe|ö)s|schlie(ss|ß)en\b|anforder|erstell|sichern\b|"
    r"(ue|ü)bertrag|\bruhen|begleich|"
    # Refunding, the verb. A Kostenerstattung or an Erstattung is a health
    # insurer's notice, a document, and applying for one is refused as
    # beantragen or einreichen.
    r"erstatt(?!ung)|"
    # Switching a tariff or a provider, German. A Wechselbestätigung is a
    # switch's confirmation, a document.
    r"wechsel(?!best(ae|ä)tigung)|\bumstell|\bumzug|\bumziehen|"
    # Taking out, buying, booking, ordering and renewing, German. The verb
    # only, so an Auftragsbestätigung, a Buchungsbestätigung and a
    # Bestellbestätigung stay documents.
    r"\babschlie(ss|ß)|\babschluss\b|\bkaufen\b|\bverkaufen\b|\bbuchen\b|"
    r"\bjetzt\s+(buchen|sichern|wechseln|abschlie|bestellen|beantragen|"
    r"anfragen|vergleichen|sparen|starten)|bestell(en|e|t)?\b|\bbeantrag|"
    r"\bantrag\b|\banfrag(en|e)\b|\bangebot\s+(annehmen|anfordern|einholen|sichern)|"
    r"\bannehm|verl(ae|ä)nger|\bupgrade|\boptimier|\bvertrag\s+(hinzuf(ue|ü)g|"
    r"erfassen|anlegen|importieren|eintragen)|\berfass|\bimportier|"
    r"verkn(ue|ü)pf|\bverbind(en|e)\b|"
    # Paying and how a contract is paid, German. A Zahlungsbestätigung or
    # a Zahlungsübersicht is a document, so only the payment's settings and
    # the verbs are refused.
    r"\bzahl(en|e)\b|\bbezahl|\bzahlungs(art|methode|mittel|daten|weise|plan)|"
    r"\bbankverbindung|\bbankdaten|\biban\b|\bsepa\b|lastschrift|\bmandat|"
    r"(ue|ü)berweis|\bauszahl|\beinzahl|\braten(zahlung|plan)|\bstund|"
    r"\beinl(oe|ö)s|\bpunkte\s+(einl|sammeln|nutzen)|"
    # Credit, German. "Kredit" alone and a Ratenkredit or a Sofortkredit
    # take one out, while a Kreditvertrag is a document.
    r"kredit\b|\bdispo|\bfinanzier(en|ung\s+anfragen)\b|"
    # Claims and contact, German.
    r"\bschaden(s)?\s*(melden|meldung)|\bschaden(s)?meldung|\bmelden\b|"
    r"\br(ue|ü)ckruf|\bkontakt\s*(aufnehmen|formular)|nachricht\s+(schreiben|senden)|"
    r"\bantworten\b|\bbewert(en|ung\s+abgeben)|empfehlen|"
    # Confirming, accepting and approving, German. The verb only, so a
    # Bestätigung stays a document.
    r"\bbest(ae|ä)tig(en|e|t)\b|\bfreigeb|\bfreigabe|\bzustimm|\bakzeptier|"
    r"\beinwillig|\bunterschreib|\bunterzeichn|\bsignier|\babsenden|"
    # The person's own data and settings, German. An Änderungsbestätigung
    # and its kin are an amendment's documents, which the request asks for.
    r"\b(ae|ä)nder(?!ungs(best(ae|ä)tigung|mitteilung|vertrag|vereinbarung|nachtrag))|\bbearbeit|\bl(oe|ö|o)sch|\bentfern|\barchivier|\beinricht|"
    r"\baktivier|deaktivier|\bhinzuf(ue|ü)g|\banlegen\b|\bhinterleg|"
    r"freischalt|aktualisier|hochlad|\bsenden\b|\bverschick|\bteilen\b|"
    r"drucken\b|\bdruck\b|\bper\s+post\b|\bpapier|duplikat|zweitschrift|"
    r"\babmeld|\bpasswort|\bkennwort|\bger(ae|ä)t|\badresse\b|\be-?mail\b|"
    r"\btelefon|\bhandynummer|pers(oe|ö)nliche\s+daten|\bkontaktdaten|"
    r"\beinstellung|\bbenachrichtigung|\bnewsletter|\bprofil\b|\bdatenschutz|"
    # A document's read mark, folder and whether it is shown are the
    # portal's state, so marking it read or unread, hiding it and moving it
    # are refused, beside a document's own word too (as comdirect's, #259).
    r"als\s+(un)?gelesen|(un)?gelesen\s+(markier|kennzeichn)|\bausblend|\bverberg|"
    r"\bverschieb|"
    # Canceling, switching, buying and paying, English. A cancellation
    # confirmation and an order confirmation are documents.
    r"\bcancel(?!l?ation\s+confirmations?\b)|\bterminat|\brevoke|\bwithdraw|"
    r"\bswitch|\brenew|\bupgrade|\bbuy\b|\bpurchase|\bbook\b|\bbook\s+now|"
    r"\border\b(?!\s+confirmations?\b)|\bsign\s*up|\bsubscribe|unsubscribe|\bend\b|\bclose\b|\bget\s+(a\s+)?quote|"
    r"\bpay\b|payment|\bbank\s+(details|account)|\bdirect\s+debit|\btransfer\b|"
    r"\bloans?\b|\bborrow|\bcredit\s+(line|limit|increase)|\bredeem|"
    r"\bclaims?\b|\breport\s+(a\s+)?(claim|damage|loss)|\bcontact\b|\breply\b|"
    # Sending, uploading, printing and the person's data, English
    r"\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bcop(y|ies)\b|\bduplicate|"
    r"\bsend\b|\bresend|\bforward\b|\bshare\b|\bprint|"
    # Word boundaries on both sides of the verb stems, so "Exchange" stays
    # allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\bdelet|\bremov(e|es|ed|ing|al)\b|\bsubmit|\bconfirm\b|\baccept\b|"
    r"\bmark\b.{0,40}?\b(un)?read\b|\bhide\b|\bmove\b|\barchive\b|log\s*out|logout|sign\s*out)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist.
SAFE_DOC_CONTROL_RE = re.compile(
    # "Open", "Öffnen", "View" and "Anzeigen" alone are a document's own
    # button. Beside any other word they need a document's word too, since
    # "Tarifrechner öffnen" opens no document.
    r"(herunterladen|download|\bpdf\b|^\s*anzeigen\s*$|^\s*(oe|ö)ffnen\s*$|"
    r"^\s*view\s*$|^\s*open\s*$|"
    r"postfach|posteingang|mailbox|\binbox\b|dokument|document|unterlagen|"
    r"vertr(ae|ä)g|vertrag|\bpolice\b|\bpolicen\b|versicherungsschein|"
    r"rechnung|beitragsrechnung|best(ae|ä)tigung|bescheinigung|nachweis|"
    r"kontoauszug|abrechnung|steuer|mitteilung|widerrufsbelehrung|"
    # A health insurer's postbox, its letters, notices and certificates.
    r"bescheid|\bbriefe?\b|\bschreiben\b|nachrichten|\bletters?\b|\bnotices?\b|"
    r"\binvoices?\b|\bbills?\b|\bpolic(y|ies)\b|\bcontracts?\b|statement|"
    r"\bconfirmations?\b|\barchiv\b|mehr\s+(anzeigen|laden)|show\s+more|load\s+more)", re.I)


def is_safe_control(name: str) -> bool:
    # An underscore joins words the way a space does, "Vertrag_kündigen",
    # and a word boundary would not see past it (CHECK24's review, #290).
    name = (name or "").replace("_", " ").strip()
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
    "code eingeben", "geben sie den code ein", "bestätigungscode", "sicherheitscode",
    "einmalcode", "zu viele versuche", "sitzung ist abgelaufen", "sitzung abgelaufen",
    "sie wurden abgemeldet", "aus sicherheitsgründen abgemeldet",
    "bitte bestätigen sie, dass sie kein roboter sind",
    # English
    "one-time code", "one time code", "enter the code", "verification code",
    "we sent a code", "are you a robot", "captcha", "access denied",
    "your session has expired", "session timed out",
]

# Lowercased address fragments of a sign-in page. The request names only the
# root of Meine AOK, which says nothing, so these are the usual words of a
# sign-in address, not measured on AOK's site. They only ever make a page
# read signed out, never signed in. The password field below notices any
# sign-in form they miss.
LOGIN_URL_MARKERS = ["/login", "/log-in", "/signin", "/sign-in", "/anmelden", "/anmeldung"]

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
    # A page off AOK's own hosts is never a signed-in postbox.
    if not url or not is_safe_url(url) or any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator(PASSWORD_FIELD).count() > 0:
            return True
    except Exception:
        return True
    return False


# A code being asked for in a field of the page: a visible input that says it
# takes a one-time code, the words of one (as whole words) in or beside a
# visible text, number or telephone field, or anywhere on the page a sentence
# that asks for one while such a field shows. A search box is no such field,
# and a message's own subject about a TAN asks for nothing. Nothing of the
# page is read out.
_CODE_JS = r"""() => {
  const shown = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
    && getComputedStyle(el).visibility !== 'hidden';
  const inputs = Array.from(document.querySelectorAll('input')).filter(i =>
    (i.getAttribute('type') || 'text').toLowerCase() !== 'hidden' && shown(i));
  if (inputs.some(i => (i.getAttribute('autocomplete') || '').toLowerCase()
      .split(/\s+/).includes('one-time-code'))) return 'one-time-code field';
  const word = /(^|[^\p{L}\p{N}])(tan|sms-code|sicherheitscode|bestätigungscode|einmalcode)(?![\p{L}\p{N}])/iu;
  const fields = inputs.filter(i => ['text', 'number', 'tel'].includes(
      (i.getAttribute('type') || 'text').toLowerCase()) && !i.closest('[role="search"], search'))
    .filter(i => !/(^|[^\p{L}])(such|search|filter)/iu.test(
      [i.placeholder, i.getAttribute('aria-label'), i.name, i.id,
       (i.labels && i.labels[0] ? i.labels[0].innerText : '')].join(' '))
      || word.test([i.placeholder, i.getAttribute('aria-label')].join(' ')));
  if (!fields.length) return '';
  // One box for each digit is how a code is asked for, whatever the words say.
  if (fields.filter(i => i.maxLength === 1).length >= 4) return 'one box for each digit';
  const named = i => [i.placeholder, i.getAttribute('aria-label'), i.title,
    (i.labels && i.labels[0] ? i.labels[0].innerText : ''),
    (i.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => {
      const el = document.getElementById(id); return el ? el.textContent : ''; }).join(' ')
  ].join(' ');
  const near = i => (i.parentElement && i.parentElement.parentElement
    && i.parentElement.parentElement !== document.body && i.parentElement.parentElement !== document.documentElement
    ? i.parentElement.parentElement.innerText || '' : '').slice(0, 600);
  const code = '(tan|sms-code|code|sicherheitscode|bestätigungscode|einmalcode)';
  const asks = new RegExp('(^|[^\\p{L}\\p{N}])' + code + '(?![\\p{L}\\p{N}])[^.!?\\n]{0,40}(eingeben|ein)(?![\\p{L}\\p{N}])'
    + '|(geben|gib)[^.!?\\n]{0,60}[^\\p{L}\\p{N}]' + code + '(?![\\p{L}\\p{N}])', 'iu');
  const text = document.body.innerText || '';
  // Beside a field shaped for a short code the words alone are enough. In doubt it is a code, since a false
  // alarm only asks the person to look and a missed one can spoil the code being entered.
  const digits = fields.some(i => ['number', 'tel'].includes((i.getAttribute('type') || '').toLowerCase())
    || ['numeric', 'tel', 'decimal'].includes((i.getAttribute('inputmode') || '').toLowerCase())
    || (i.maxLength >= 4 && i.maxLength <= 8)
    || /^\^?(\[0-9\]|\\d)/.test(i.getAttribute('pattern') || ''));
  if (asks.test(text) || (digits && word.test(text)) || fields.some(i => word.test(named(i)) || word.test(near(i))))
    return 'code word and a field';
  return '';
}"""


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
    try:
        found = page.evaluate(_CODE_JS)
    except Exception:
        found = ""
    if isinstance(found, str) and found:
        return f"Security challenge detected: '{found}'"
    return None


def open_sign_in(page) -> bool:
    """Meine AOK, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# ---------------------------------------------------------------------------
# The postbox, as the tester's recording shows it (#303).
# ---------------------------------------------------------------------------
# The postbox page, as the recording's survey shows it: one word of letters
# and then /inbox. Nothing else is taken for it, so a page of the person's
# data or settings on the same host is never read.
POSTBOX_PATH_RE = re.compile(r"/[A-Za-z-]{1,40}/inbox/?")
_POSTBOX_WORDS = ("inbox", "postfach")
# An id the recording shows, a UUID, for a message and for an attachment.
UUID_RE = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
# The path the page's list is guessed to come from, and the one message
# path and the attachment path the recording shows.
LIST_PATH = "/in-and-outbox/postbox-entries"
PDF_TYPES = ("application/pdf", "application/x-pdf")

# What the app would take for each part of a list answer. Names, never
# values, and the ones the recording's message shows or the usual pager's.
ITEM_KEYS = ("items", "content", "entries", "postboxEntries", "data", "results")
# "count" alone is the rows of this page, never a total, so it is not here.
TOTAL_KEYS = ("total", "totalElements", "totalCount", "totalItems")
MORE_KEYS = ("hasMore", "hasNext", "hasNextPage", "more")
LAST_KEYS = ("last", "isLast", "lastPage")
PAGES_KEYS = ("totalPages", "pageCount", "pages")
PAGING_BOXES = ("meta", "pagination", "page", "paging")
# Where a list says which page it is. Any of these not at the first page
# means the entries given are not the whole list.
INDEX_KEYS = ("page", "pageNumber", "number", "pageIndex", "currentPage")
# The query parameters of a list call this app can positively explain, by
# name in lower case and the value each may hold. A list call whose query is
# empty or holds only these may be its first page. A numbered list uses
# PAGE_PARAMS to advance, and checks its other parameters in _page_query.
SIZE_PARAMS = ("size", "pagesize", "limit", "perpage", "per_page", "page_size")
PAGE_PARAMS = ("page", "pagenumber", "pageindex", "page_number")
START_PARAMS = PAGE_PARAMS + ("offset", "skip", "start", "from")
SORT_PARAMS = ("sort", "orderby", "order", "direction")
SORT_VALUE_RE = re.compile(r"[A-Za-z0-9_.,:+ -]{1,40}")
# The list's sort in a tester's failure file is one date field and one
# direction with something else between them, and the file does not say what
# (#303). Up to three characters are taken there, no letter, digit or bracket.
SORT_PAIR_RE = re.compile(r"(?:createdAt|readAt)[^\w\[\](){}<>]{1,3}(?:asc|desc)", re.I)
# How long the tab is watched after it is loaded again, so a page that sends
# the tab on after a short while is held too.
SETTLE_AFTER_MS = 3000
SUBJECT_KEYS = ("subject", "title")

# The most entries one list may hold. No message is ever opened, so there is no
# detail call to pace.
MAX_ENTRIES = 1000
IDLE_MS = 8000
PAGING_SECONDS = 60
# How long a list call that has not finished is waited for, and the step it
# is looked at in.
PENDING_WAIT_MS = 5000
PENDING_STEP_MS = 250

# Counts and yes or no about the last read, for Diagnose. Never a word of
# the postbox.
_facts: dict = {}
# The attachment ids the last whole read of the list showed as read, or None
# when none was read in this run or the last one stopped. A document is asked
# for only while it is in it (download_document).
_SHOWN_READ: Optional[set] = None
# The tab and its address, its list calls and the page to check again for
# each attachment before asking for its PDF.
_BOUND: Optional[tuple] = None
# How many listed entries the last read left aside, by why. Counts only.
_left = {"unread": 0, "unclear": 0, "own_page": 0, "own_address": 0}


def reset() -> None:
    """Everything this file keeps of an earlier read, forgotten, as in a
    fresh process. A run starts from it, and so does each test."""
    global _SHOWN_READ, _BOUND
    _SHOWN_READ = _BOUND = None
    _facts.clear()
    _left.update(unread=0, unclear=0, own_page=0, own_address=0)
    _HEARD.clear()


def left_aside() -> dict:
    return dict(_left)


def leaves_alone(title):
    # Nothing is pressed for any document, so no title is left for the person.
    return False


def _halt(message: str, guard: str):
    """A stop of one document's request, never of the list."""
    return DownloadStopped(message, guard=guard)


def _stop(message: str, guard: str):
    return ListStopped(message, guard=guard)


def is_postbox(page) -> bool:
    """A signed-in tab on meine.aok.de at the postbox's address."""
    try:
        parts = urlsplit(page.url or "")
        return (is_safe_url(page.url or "") and parts.hostname == PAGE_HOST
                and bool(POSTBOX_PATH_RE.fullmatch(parts.path))
                and not looks_signed_out(page))
    except Exception:
        return False


_DIALOG_JS = r"""() => Array.from(document.querySelectorAll(
    '[role="dialog"], [role="alertdialog"], dialog[open]')).some(d =>
  !!(d.offsetWidth || d.offsetHeight || d.getClientRects().length)
    && getComputedStyle(d).visibility !== 'hidden')"""


def _has_dialog(page) -> bool:
    if not is_safe_url(page.url or ""):
        return False
    if page.evaluate(_DIALOG_JS):
        return True
    main = page.main_frame
    for frame in page.frames:
        if frame == main or not frame.evaluate(_DIALOG_JS):
            continue
        # A dialog in a frame shows only if its enclosing frames show too.
        while frame.parent_frame and frame.frame_element().is_visible():
            frame = frame.parent_frame
        if frame == main:
            return True
    return False


def dialog_shown(page) -> bool:
    """Whether a page of AOK's shows a dialog, and nothing more of it. A
    page that cannot say is taken to show one."""
    try:
        return _has_dialog(page)
    except Exception:
        return True


# The list answers the page's own calls brought, by tab, heard from the
# moment the run took the tab (watch_requests).
_HEARD = {}


def _is_list_url(url: str) -> bool:
    try:
        parts = urlsplit(url or "")
        return (parts.scheme == "https" and parts.hostname == API_HOST and parts.port is None
                and not parts.username and parts.path.rstrip("/") == LIST_PATH)
    except ValueError:
        return False


def watch_requests(page) -> list:
    """The answers to the list calls the page makes, kept from now on, and
    the list calls it started, so one that has not answered is known. Called
    when the run takes the tab, and again by each read of the list, which
    adds nothing to a tab already heard."""
    key = id(page)
    if key in _HEARD and _HEARD[key][0] is page:
        return _HEARD[key][1]
    out: list = []
    started: list = []
    finished: dict = {}

    def heard(response):
        try:
            if (_is_list_url(response.url or "")
                    and response.request.method.upper() == "GET"):
                out.append(response)
                del out[:-20]
        except Exception:
            pass

    def began(request):
        try:
            if _is_list_url(request.url or "") and request.method.upper() == "GET":
                started.append(request)
                del started[:-20]
        except Exception:
            pass
    def done(request):
        # Kept for list calls alone, by the request, so other traffic never
        # pushes one out.
        if any(r is request for r in started):
            finished[id(request)] = request
    try:
        page.on("response", heard)
        page.on("request", began)
        page.on("requestfinished", done)
    except Exception:
        pass
    _HEARD[key] = (page, out, started, finished)
    return out


def list_calls_pending(page) -> int:
    """How many list calls the tab started that have not finished, a body
    still arriving among them. A call that failed never finishes, so it stays
    counted."""
    held = _HEARD.get(id(page))
    if not held or held[0] is not page:
        return 0
    return sum(1 for request in held[2] if id(request) not in held[3])


def _finished(page, response) -> bool:
    """Whether the request of an answer has finished, so its body can be read
    without waiting for it."""
    held = _HEARD.get(id(page))
    try:
        request = response.request
    except Exception:
        return False
    if not held or held[0] is not page:
        return True
    if not any(r is request for r in held[2]):
        return True
    return id(request) in held[3]


def _answer(response):
    """The JSON of one list answer, or a stop."""
    try:
        status = response.status
        kind = (response.headers.get("content-type") or "").lower()
    except Exception:
        raise _stop("AOK's list could not be read.", "list_unreadable") from None
    _facts["list_status"] = status if isinstance(status, int) else 0
    if status in (401, 403):
        raise SessionExpired("AOK refused its list. Sign in again and open the Postfach.",
                             guard="list_refused")
    if status != 200 or "json" not in kind:
        if 200 < _facts["list_status"] < 300:
            # A part of the list is not taken, and its shape is kept for the report.
            try:
                _remember_body(intake.json_of(response))
            except Exception:
                pass
        raise _stop("AOK's list was not answered with a list.", "list_not_json")
    try:
        return intake.json_of(response)
    except Exception:
        raise _stop("AOK's list could not be read.", "list_unreadable") from None


def _items_of(body):
    """The entries of a list answer, and the part of it that may tell
    whether it is whole, or a stop."""
    if isinstance(body, list):
        return body, [], False
    if not isinstance(body, dict):
        raise _stop("AOK's list has no shape this app reads.", "list_shape_unrecognized")
    found = [k for k in ITEM_KEYS if isinstance(body.get(k), list)]
    if len(found) != 1 or any(k in body and not isinstance(body[k], list) for k in ITEM_KEYS):
        # A key that names the entries and holds anything but a list is not
        # taken for absent.
        raise _stop("AOK's list has no one list of entries this app reads.",
                    "list_shape_unrecognized")
    for k in PAGING_BOXES:
        # "page" may be a page number, which _whole reads. Any other paging
        # object that is not an object is not understood.
        if k in body and not isinstance(body[k], dict) and not (k == "page" and _is_number(body[k])):
            _facts["list_values_not_understood"] = _facts.get("list_values_not_understood", 0) + 1
            raise _stop(_NOT_UNDERSTOOD, "list_keys_unknown")
    boxes = [body] + [body[k] for k in PAGING_BOXES if isinstance(body.get(k), dict)]
    return body[found[0]], boxes, True


def _is_number(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _plain_number(value: str) -> bool:
    """Whether a value is a run of the ASCII digits 0 to 9 and nothing else, no
    longer than the largest whole number a server keeps once its leading zeros
    are left out (2147483647 is a size for "all of them"). str.isdigit() also takes a superscript two, which
    int() refuses."""
    return value.isascii() and value.isdigit() and len(value.lstrip("0")) <= 19


def _number_of(value: str) -> int:
    """The number of a value that _plain_number took. The zeros before it are
    left out first, so a very long run of them is no longer than the number."""
    return int(value.lstrip("0") or "0")


def _explained(name: str, value: str) -> bool:
    """Whether one query parameter is positively explained, by its name in
    lower case and the value it may hold."""
    if name in SIZE_PARAMS and _plain_number(value) and _number_of(value) > 0:
        return True
    if name in START_PARAMS and value in ("0", ""):
        return True
    # The Postfach's own word under a name this app does not know says which
    # box is listed (#303). Under a name it does know, it may be a filter.
    if (value.lower() in _POSTBOX_WORDS
            and name not in NAMED_QUERY_PARAMS + SIZE_PARAMS + START_PARAMS):
        return True
    if name == "sort" and SORT_PAIR_RE.fullmatch(value):
        return True
    return name in SORT_PARAMS and bool(SORT_VALUE_RE.fullmatch(value))


def _query_facts(url: str) -> tuple:
    """How many of a list call's query parameters this app can positively
    explain, and how many it cannot. Names and values are never kept."""
    try:
        pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    except ValueError:
        return 0, 1
    explained = unexplained = 0
    for key, value in pairs:
        if _explained(key.lower(), value):
            explained += 1
        else:
            unexplained += 1
    return explained, unexplained


# What the app knows of a list answer, by exact name. A key of the answer or
# of its paging object that is not one of these is not understood, so the
# list is not called whole. That is expected on a first run.
HARMLESS_KEYS = ("size", "pageSize", "numberOfElements", "empty")
KNOWN_KEYS = (ITEM_KEYS + TOTAL_KEYS + MORE_KEYS + LAST_KEYS + PAGES_KEYS + INDEX_KEYS
              + PAGING_BOXES + HARMLESS_KEYS + ("first", "links", "_links"))


def _known_keys(boxes) -> None:
    """A stop unless every key of the answer, and of each paging object in
    it, is one this app knows, and no paging object holds another object."""
    for number, box in enumerate(boxes):
        for key, value in box.items():
            if key not in KNOWN_KEYS or (number and isinstance(value, (dict, list))
                                         and key not in ITEM_KEYS):
                _facts["unknown_list_keys"] = _facts.get("unknown_list_keys", 0) + 1
    if _facts.get("unknown_list_keys"):
        raise _stop("AOK's list has a part this app does not know yet, so it cannot be called "
                    "the whole list. That is expected on a first run. Please send the failure "
                    "file this run wrote, which says what the list looked like in counts "
                    "and types only.", "list_keys_unknown")


# Names a list call's query may hold that this app does not explain. A failure
# file says which one it was only by its place in this list, counted from 1
# (a file keeps a word off its own list as a row of letters), with the kind of
# its value and never the value. A name that is not on it is place 0, with the
# kind of its value, so the file still says how many there were and of what
# kind.
NAMED_QUERY_PARAMS = (
    "filter", "filters", "type", "types", "entrytype", "entry_type", "status", "read", "unread",
    "readstate", "read_state", "archived", "deleted", "folder", "box", "mailbox", "category",
    "search", "query", "q", "lang", "language", "locale", "year", "from", "to", "fromdate",
    "todate", "startdate", "enddate", "since", "until", "before", "after", "cursor", "token",
    "include", "expand", "fields", "sortby", "sort_by", "sortdirection", "sort_direction",
    "sort", "order", "orderby", "direction", "page", "pagenumber", "page_number", "pageindex",
    "size", "pagesize", "page_size", "limit", "offset", "tenant", "insurer", "insured", "person")


def _value_kind(value: str) -> str:
    """What kind of value a query parameter holds, as a fixed word."""
    if value == "":
        return "empty"
    if value.isascii() and value.isdigit():
        return "number"
    if value.lower() in ("true", "false"):
        return "yes or no"
    if UUID_RE.fullmatch(value):
        return "id code"
    if re.fullmatch(r"[A-Za-z_.,:+-]{1,40}", value):
        return "word"
    return "other"


MAX_NAMED = 20


def _answer_numbers(boxes) -> dict:
    """The page size and the page number the answer itself gives, as whole
    numbers, for a failure file to say a parameter's value is the same. Absent
    when the answer does not say."""
    out = {}
    for box in boxes or ():
        for key in ("size", "pageSize"):
            if _is_number(box.get(key)):
                out.setdefault("size", box[key])
        for key in INDEX_KEYS:
            if _is_number(box.get(key)):
                out.setdefault("page", box[key])
    return out


def _unexplained_names(url: str, boxes=None, *, all_fields=False) -> list:
    """The unexplained query parameters of a list call, as {"entry": its place
    in the fixed list of names counted from 1, or 0 for a name that is not on
    it, "kind": the kind of its value}, in the order of the call, one for each
    time a name is given.
    Never a name off the list and never a value. When the value is a number
    that is the answer's own page size or page number, the entry also says so,
    with "size" or "page" true. When the page field cannot be identified,
    the same shape is available for the entire query. Count known Postfach
    words and parts of an unexplained sort without keeping the expression."""
    try:
        pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    except ValueError:
        return []
    got = _answer_numbers(boxes)
    out = []
    for key, value in pairs:
        name = key.lower()
        if not all_fields and _explained(name, value):
            continue
        entry = {"entry": NAMED_QUERY_PARAMS.index(name) + 1 if name in NAMED_QUERY_PARAMS else 0,
                 "kind": _value_kind(value)}
        if _plain_number(value):
            for word in ("size", "page"):
                if word in got and got[word] == _number_of(value):
                    entry[word] = True
        if entry["entry"] == 0 and value.lower() in _POSTBOX_WORDS:
            entry["postbox_words"] = 1
        if name == "sort" and entry["kind"] == "other":
            words = re.findall(r"[A-Za-z0-9_]+", value.lower())
            fields = sum(word in ("createdat", "readat") for word in words)
            directions = sum(word in ("asc", "desc") for word in words)
            entry["sort_shape"] = _fixed_fields(fields=fields, directions=directions,
                                               other_words=len(words) - fields - directions,
                                               brackets=value.count("[") + value.count("]"))
        out.append(entry)
    return out


def _query_check(url: str, boxes=None) -> None:
    explained, unexplained = _query_facts(url)
    _facts.update(query_params=explained + unexplained, query_unexplained=unexplained)
    if unexplained:
        try:
            named = _unexplained_names(url, boxes)
        except Exception:
            # What is said about a parameter never takes the place of the stop.
            named = []
        # A failure file keeps 20 of a list, so the rest are counted.
        _facts["query_named"] = named[:MAX_NAMED]
        if len(named) > MAX_NAMED:
            _facts["query_named_left_out"] = len(named) - MAX_NAMED
        raise _stop("AOK's list was asked for with a parameter this app cannot explain.",
                    "list_query_unknown")


_NOT_UNDERSTOOD = ("AOK's list has a count or a flag this app does not understand yet, so it "
                   "cannot be called the whole list. That is expected on a first run. Please "
                   "send the failure file this run wrote, which says what the list looked "
                   "like in counts and types only.")
_NUMBER_KEYS = TOTAL_KEYS + PAGES_KEYS + INDEX_KEYS
_FLAG_KEYS = MORE_KEYS + LAST_KEYS + ("first",)


def _values_understood(boxes) -> None:
    """A stop for any of the list's own counts that is not a plain number
    and any of its flags that is not a plain boolean. Never skipped."""
    for box in boxes:
        for key, value in box.items():
            if ((key in _NUMBER_KEYS and not _is_number(value)
                 and not (key == "page" and isinstance(value, dict)))
                    or (key in _FLAG_KEYS and not isinstance(value, bool))):
                _facts["list_values_not_understood"] = _facts.get("list_values_not_understood", 0) + 1
    if _facts.get("list_values_not_understood"):
        raise _stop(_NOT_UNDERSTOOD, "list_keys_unknown")


# Headers that say something of paging, by a word in their name. Only two are
# understood, and only with a plain number that proves the one page.
_PAGING_WORDS = ("page", "pagin", "total", "next", "prev", "cursor", "offset", "range",
                 "count", "link", "more", "continu", "token")


def _headers_check(response, shown: int, *, numbered=False) -> None:
    """The paging headers understood here only prove a single page."""
    try:
        headers = {str(k).lower(): str(v) for k, v in dict(response.headers).items()}
    except Exception:
        raise _stop("AOK's list could not be read.", "list_unreadable") from None
    for name, value in headers.items():
        if name == "accept-ranges" or not any(w in name for w in _PAGING_WORDS):
            continue
        plain = value.strip().isascii() and value.strip().isdigit()
        if name == "link" and re.search(r"rel\s*=\s*[\"']?[^,;]*\bnext\b", value, re.I):
            raise _stop("AOK's list shows a next page or a cursor.", "further_page_shown")
        if not numbered and name == "x-total-pages" and plain and int(value) <= 1:
            continue
        if (not numbered and name in ("x-total-count", "x-total") and plain
                and int(value) == shown):
            continue
        _facts["list_headers_unexplained"] = _facts.get("list_headers_unexplained", 0) + 1
    if _facts.get("list_headers_unexplained"):
        raise _stop("AOK's list came with a paging header this app does not understand, so "
                    "it cannot be called the whole list. That is expected on a first run.",
                    "list_not_known_whole")


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _first_page(boxes) -> str:
    """"yes" when the list says it is its first page, "no" when it says it
    is not, and "" when it says nothing of it."""
    said = ""
    for box in boxes:
        for key in INDEX_KEYS:
            if key in box and _is_number(box[key]):
                if box[key] != 0:
                    return "no"
                said = "yes"
        if "first" in box and isinstance(box["first"], bool):
            if not box["first"]:
                return "no"
            said = "yes"
    return said


def _filled(value) -> bool:
    return not (value is None or value is False
                or (isinstance(value, (str, list, dict)) and not (
                    value.strip() if isinstance(value, str) else value)))


def _links_check(links) -> None:
    """A stop for any link relation other than self and first that holds a
    value. A next relation is a further page, and any other, a continuation
    or a cursor, means the list is not shown to be whole."""
    if links is None:
        return
    found = []
    if isinstance(links, dict):
        found = [(key, value) for key, value in links.items()]
    elif isinstance(links, list):
        for item in links:
            if isinstance(item, dict) and isinstance(item.get("rel"), str):
                # A relation named in a list is read whatever its href says.
                found.append((item["rel"], True))
            elif isinstance(item, dict) and isinstance(item.get("rel"), list):
                found.extend((str(r), True) for r in item["rel"])
            else:
                # A link with no relation named is not understood.
                found.append(("unknown", True))
    else:
        found = [("unknown", True)]
    for rel, value in found:
        rel = str(rel).strip().lower()
        if rel in ("self", "first") or not _filled(value):
            continue
        if "next" in rel:
            raise _stop("AOK's list shows a next page or a cursor.", "further_page_shown")
        raise _stop("AOK's list shows a link this app does not understand, so it cannot be "
                    "called the whole list. That is expected on a first run.",
                    "list_not_known_whole")


def _whole(boxes, shown: int, url: str = "") -> str:
    """What in the answer says the entries given are all there are, or a
    stop. A sign of a further page, a cursor or a next link, or a page that
    is not the first, is never whole, and signs that disagree stop it."""
    _query_check(url, boxes)
    _values_understood(boxes)
    for box in boxes:
        for key, value in box.items():
            if "next" in str(key).lower() and _truthy(value):
                raise _stop("AOK's list shows a next page or a cursor.", "further_page_shown")
        # Every link collection is looked at, never the first one found.
        for name in ("links", "_links"):
            _links_check(box.get(name))
    _known_keys(boxes)
    first = _first_page(boxes)
    if first == "no":
        raise _stop("AOK's list is not its first page.", "list_not_first_page")
    evidence = ""
    for box in boxes:
        for key in TOTAL_KEYS:
            if key in box and _is_number(box[key]):
                if box[key] != shown:
                    raise _stop("AOK's list says it holds more than it gave.",
                                "list_total_wrong")
                evidence = evidence or "total"
        for key in PAGES_KEYS:
            if key in box and _is_number(box[key]):
                if box[key] > 1:
                    raise _stop("AOK's list says it has more than one page.",
                                "further_page_shown")
                if box[key] == 1:
                    # Exactly one proves one page. Zero with entries and a
                    # negative, a total not yet counted, prove nothing.
                    evidence = evidence or "one_page"
                elif box[key] < 0 or shown:
                    raise _stop("AOK's list says a page count that proves nothing.",
                                "list_not_known_whole")
        for key in MORE_KEYS:
            if key in box and isinstance(box[key], bool):
                if box[key]:
                    raise _stop("AOK's list says it has a further page.",
                                "further_page_shown")
                # No further page proves nothing unless this is the first.
                if first == "yes":
                    evidence = evidence or "no_more"
        for key in LAST_KEYS:
            if key in box and isinstance(box[key], bool):
                if not box[key]:
                    raise _stop("AOK's list says it is not the last page.",
                                "further_page_shown")
                if first == "yes":
                    evidence = evidence or "last"
    if not evidence:
        raise _stop("AOK's list does not say it is the whole list.", "list_not_known_whole")
    return evidence


def _page_numbers(body):
    """The five fields of the numbered list seen in #303."""
    if not isinstance(body, dict) or len(body) != 5 or not isinstance(body.get("content"), list):
        return None
    numbers = (body.get("pageNumber", body.get("number")),
               body.get("pageSize", body.get("size")), body.get("totalPages"),
               body.get("totalElements"))
    return numbers if all(_is_number(n) for n in numbers) else None


def _page_query(url: str, size: int):
    """The first call with one page field to advance, keeping the rest as sent."""
    if not _is_list_url(url) or not is_safe_url(url):
        return None
    parts = urlsplit(url)
    fields = parts.query.split("&")
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    names = [name.lower() for name, _ in pairs]
    pages = [i for i, name in enumerate(names) if name in PAGE_PARAMS]
    if (len(pages) != 1 or len(fields) != len(names) or len(names) != len(set(names))
            or parts.fragment or any(name in START_PARAMS and name not in PAGE_PARAMS
                                     for name in names)):
        return None
    for name, (_, value) in zip(names, pairs):
        if not _explained(name, value) or (name in SIZE_PARAMS and _number_of(value) != size):
            return None
    return parts, fields, pages[0]


def _page_timeout(deadline: float) -> int:
    remaining = int((deadline - monotonic()) * 1000)
    if remaining <= 0:
        raise _stop("Reading the AOK Postfach pages took too long. Try running again.",
                    "list_paging_timeout") from None
    return min(IDLE_MS, remaining)


def _page_address(query, number):
    parts, fields, index = query
    if number == 0:
        return parts.geturl()
    key = fields[index].partition("=")[0]
    changed = fields[:index] + [f"{key}={number}"] + fields[index + 1:]
    return parts._replace(query="&".join(changed)).geturl()


def _get_list_page(page, address, expected, deadline):
    """One list answer from the page's own list address."""
    if not is_safe_url(address):
        raise _stop("AOK's list address could not be read safely.", "list_unreadable")
    timeout = _page_timeout(deadline)
    try:
        response = page.context.request.get(address, max_redirects=0, timeout=timeout)
    except Exception:
        _page_timeout(deadline)
        raise _stop("AOK's list page could not be read.", "list_unreadable") from None
    try:
        body = _answer(response)
        _remember_body(body, "list_page_shape")
        if expected is None:
            entries, boxes, _ = _items_of(body)
            _headers_check(response, len(entries))
            _whole(boxes, len(entries), address)
            _page_timeout(deadline)
            return entries
        numbers = _page_numbers(body)
        if numbers is not None:
            _headers_check(response, len(body["content"]), numbered=True)
        _page_timeout(deadline)
        if numbers != expected:
            raise _stop("AOK's next list page did not match the expected page and counts.",
                        "list_not_known_whole")
        number, size, _, total = expected
        entries = body["content"]
        if len(entries) != min(size, total - number * size):
            raise _stop("AOK's list page does not agree with its total.", "list_total_wrong")
        return entries
    finally:
        try:
            response.dispose()
        except Exception:
            pass


def _check_postbox(page, answers, *, single_page=False):
    _same_list_calls(page, answers, single_page=single_page)
    if dialog_shown(page):
        raise _stop("AOK shows a dialog over the Postfach. Answer or close it yourself, "
                    "then run again.", "dialog_shown")
    if detect_security_challenge(page):
        raise _stop("AOK is asking for a code or a check. Answer it yourself in the browser "
                    "window, open the Postfach, then run again.", "challenge_shown")


def _same_page(entries, original):
    # Keep the types of the read marks when comparing the replies.
    if json.dumps(entries, sort_keys=True) != json.dumps(original, sort_keys=True):
        raise _stop("The AOK Postfach changed while it was read. Refresh it and run again.",
                    "list_changed")


def _read_pages(page, guard, before, answers, query, numbers, entries, ids):
    _, size, pages, total = numbers
    if total > MAX_ENTRIES:
        raise _stop("The AOK Postfach holds more than this app reads.", "list_too_large")
    if size <= 0 or pages != (total + size - 1) // size or len(entries) != size:
        raise _stop("AOK's list page does not agree with its total.", "list_total_wrong")
    requests = [(_page_address(query, number), (number, size, pages, total))
                for number in range(pages)]
    deadline = monotonic() + PAGING_SECONDS

    def check_postbox():
        guard.confirm(before)
        _check_postbox(page, answers)

    def read(address, expected):
        check_postbox()
        return _get_list_page(page, address, expected, deadline)

    log.info("Reading the AOK Postfach pages")
    entries = list(entries)
    for address, expected in requests[1:]:
        more = read(address, expected)
        new_ids = _entry_ids(more)
        if ids & new_ids:
            raise _stop("Two AOK entries have the same id.", "entry_id_shared")
        ids.update(new_ids)
        entries.extend(more)

    # An entry can move across a page boundary while the total stays the same.
    log.info("Checking the AOK Postfach pages again")
    sources = []
    for number, (address, expected) in enumerate(requests):
        start = number * size
        original = entries[start:start + size]
        _same_page(read(address, expected), original)
        sources.append((address, expected, original))
    check_postbox()
    return entries, sources


# The only keys of an entry that are taken for a mark of read, by exact name,
# at the top of the entry. A time that is a real, plausible date says it was
# read, a flag says what it says, and a negated flag says the opposite. Any
# other key at any depth whose name looks like a mark of read, seen, new or a
# status is not understood, so the entry is left.
READ_TIME_KEYS = ("readAt",)
READ_FLAG_KEYS = ("read", "isRead")
UNREAD_FLAG_KEYS = ("unread", "isUnread")
MARK_WORDS = ("read", "seen", "new", "status", "state", "viewed", "opened")
_TIME_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?"
                      r"(?:Z|[+-]\d{2}:?\d{2})?)?")


def _plausible_time(value: str) -> bool:
    """A real date and time of this century, not later than this year."""
    found = _TIME_RE.fullmatch(value.strip())
    if not found:
        return False
    year, month, day = (int(found.group(n)) for n in (1, 2, 3))
    try:
        datetime(year, month, day)
    except ValueError:
        return False
    hour, minute, second = (int(found.group(n) or 0) for n in (4, 5, 6))
    return 2000 <= year <= datetime.now().year and hour < 24 and minute < 60 and second < 60


def _looks_like_mark(key) -> bool:
    return any(w in str(key).lower() for w in MARK_WORDS)


def _other_mark_keys(entry: dict) -> int:
    """How many keys of an entry, at any depth, look like a mark of read and
    are not one of the known marks at its top. A structure too deep to walk
    counts as one."""
    known = READ_TIME_KEYS + READ_FLAG_KEYS + UNREAD_FLAG_KEYS
    found = 0
    stack = [(entry, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 6:
            return found + 1
        if isinstance(node, dict):
            for key, value in node.items():
                if _looks_like_mark(key) and not (depth == 0 and key in known):
                    found += 1
                stack.append((value, depth + 1))
        elif isinstance(node, list):
            stack.extend((item, depth + 1) for item in node)
    return found


def _marks_of(entry: dict) -> list:
    """What each key of the entry that this app knows as a mark says: True
    for read, False for unread, and None for a value it does not understand,
    a date that is not real among them."""
    marks = []
    for key in READ_TIME_KEYS:
        if key in entry:
            value = entry[key]
            if isinstance(value, str) and not value.strip() or value is None:
                marks.append(False)
            elif isinstance(value, str) and _plausible_time(value):
                marks.append(True)
            else:
                marks.append(None)
    for key in READ_FLAG_KEYS:
        if key in entry:
            marks.append(entry[key] if isinstance(entry[key], bool) else None)
    for key in UNREAD_FLAG_KEYS:
        if key in entry:
            marks.append((not entry[key]) if isinstance(entry[key], bool) else None)
    return marks


def _read_state(entry: dict) -> str:
    """"unknown" when a known mark holds a value this app does not
    understand, and the list is then stopped. Otherwise "read" only when
    every known mark says read and no other key at any depth looks like a
    mark, "unread" when every mark says unread and none else does, and
    "unclear" for marks that disagree, no mark, or a key that looks like one.
    An outright unread mark (unread or isUnread true, read or isRead false)
    is "unread" whatever else the entry holds. Only "read" is ever asked for."""
    marks = _marks_of(entry)
    if None in marks:
        return "unknown"
    if (entry.get("unread") is True or entry.get("isUnread") is True
            or entry.get("read") is False or entry.get("isRead") is False):
        # Said outright, even next to an old readAt. Opening it clears it.
        return "unread"
    if _other_mark_keys(entry) or not marks:
        return "unclear"
    if all(marks):
        return "read"
    return "unread" if not any(marks) else "unclear"


def _day(value) -> str:
    """A date, YYYY-MM-DD, from the start of AOK's timestamp, or ''."""
    try:
        return datetime.strptime(str(value or "")[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        return ""


def _subject(entry: dict) -> str:
    for key in SUBJECT_KEYS:
        if isinstance(entry.get(key), str) and entry[key].strip():
            return re.sub(r"\s+", " ", entry[key]).strip()[:150]
    return ""


_ADDRESS_WORDS = ("url", "href", "link")
_ADDRESS_TEXT_WORDS = ("uri", "path", "location", "download", "endpoint")


def _names_an_address(key) -> bool:
    """Whether a part of the key ends with one of the words, as downloadUri
    and filePath do and securityClassification does not."""
    parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", str(key))
    whole = str(key).lower()
    return (any(part.lower().endswith(_ADDRESS_TEXT_WORDS) for part in parts)
            or ("download" in whole and "address" in whole))


def _is_an_address(value, key="") -> bool:
    """Whether a text is an address whatever its key is called: it starts with
    a slash or a scheme, or it holds a slash and no space and is no file
    type, such as application/pdf or any plain pair under a key for types."""
    text = value.strip()
    if re.match(r"/|[a-z][a-z0-9+.-]*://", text, re.I):
        return True
    if re.search(r"(type|mime)$", str(key), re.I) and re.fullmatch(r"[\w.+-]+/[\w.+-]+(;.*)?", text):
        return False
    return "/" in text and not re.search(r"\s", text) and not re.fullmatch(
        r"(application|image|text|audio|video|multipart|message|font|model)/[\w.+-]+(;.*)?",
        text, re.I)


def _looks_like_address(key) -> bool:
    return any(w in str(key).lower() for w in _ADDRESS_WORDS)


def _has_own_address(node, depth: int = 0) -> bool:
    """Whether an attachment holds, at any depth, a key that names an address
    and a value that is not empty, a text or what describes one, or a text
    that is an address by itself. A null, an empty string and an empty object
    are no address."""
    if depth > 6:
        return True
    if isinstance(node, str):
        return _is_an_address(node)
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str) and _is_an_address(value, key):
                return True
            if _names_an_address(key) and (value.strip() if isinstance(value, str)
                                           else isinstance(value, (dict, list)) and value):
                return True
            if _looks_like_address(key):
                if value is None or (isinstance(value, (str, list, dict)) and not (
                        value.strip() if isinstance(value, str) else value)):
                    continue
                return True
            if not isinstance(value, str) and _has_own_address(value, depth + 1):
                return True
    elif isinstance(node, list):
        return any(_has_own_address(v, depth + 1) for v in node)
    return False


def _attachments(entry: dict) -> list:
    """The attachments an entry holds as (id, name, kind, date), or a stop
    when one has no id this app takes."""
    out = []
    for item in entry.get("attachments") or []:
        ident = item.get("id") if isinstance(item, dict) else None
        if not isinstance(ident, str) or not UUID_RE.fullmatch(ident):
            raise _stop("An AOK attachment has no id this app takes.", "attachment_id_unrecognized")
        if _has_own_address(item):
            # The attachment carries an address of its own, which the page may
            # use instead of the recorded form. It is left, and nothing is
            # asked for it. _read_list has counted it.
            continue
        raw = item.get("contentType")
        if not isinstance(raw, str) or not raw.strip():
            # No type said is not taken for a PDF. It is asked for and kept
            # only when the answer is a whole one, and counted.
            _facts["attachments_untyped"] = _facts.get("attachments_untyped", 0) + 1
        kind = str(raw if isinstance(raw, str) else "").split(";", 1)[0].strip().lower()
        name = item.get("fileName") if isinstance(item.get("fileName"), str) else ""
        if not name.strip():
            _facts["attachments_unnamed"] = _facts.get("attachments_unnamed", 0) + 1
        out.append((ident.lower(), name, kind, _day(item.get("createdAt"))))
    return out


def _inline_complete(entry: dict, held: int) -> str:
    """Whether the attachments an entry lists are plainly all it has: "yes",
    "no" when something says otherwise, or a stop for a claim of a kind this
    app does not read. The only claims understood are attachmentCount, which
    must equal what is listed, and hasAttachments, true with some and false
    with none, at any depth of the entry. Any other key with attachment in its
    name at any depth, hasMoreAttachments among them, means the entry is
    left."""
    complete = "yes"
    stack = [(entry, 0, False)]
    while stack:
        node, depth, inside = stack.pop()
        if depth > 6:
            return "no"
        if isinstance(node, list):
            stack.extend((item, depth + 1, inside) for item in node)
            continue
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            if inside and _looks_like_address(key):
                # An address inside the attachments, which _attachments counts
                # and leaves, is not a claim about how many there are.
                stack.append((value, depth + 1, inside or (depth == 0 and key == "attachments")))
                continue
            if "attachment" in str(key).lower() and not (depth == 0 and key == "attachments"):
                if key == "attachmentCount":
                    if isinstance(value, bool) or not isinstance(value, int):
                        _facts["claims_not_understood"] = _facts.get("claims_not_understood", 0) + 1
                        raise _stop("An AOK entry's attachments could not be read.",
                                    "attachments_unrecognized")
                    if value != held:
                        complete = "no"
                elif key == "hasAttachments":
                    if not isinstance(value, bool):
                        _facts["claims_not_understood"] = _facts.get("claims_not_understood", 0) + 1
                        raise _stop("An AOK entry's attachments could not be read.",
                                    "attachments_unrecognized")
                    if value != (held > 0):
                        complete = "no"
                else:
                    _facts["entries_with_other_attachment_keys"] = (
                        _facts.get("entries_with_other_attachment_keys", 0) + 1)
                    complete = "no"
            stack.append((value, depth + 1, inside or (depth == 0 and key == "attachments")))
    return complete


# The types that are positively something other than a PDF, and are left.
# Every other type, a missing or generic one among them, is asked for.
NOT_PDF_PREFIXES = ("image/", "text/", "audio/", "video/", "font/")
# Office and OpenDocument types, by exact name. No other application/vnd. type
# is left: a vendor's own name for a PDF is asked for.
NOT_PDF_TYPES = ("application/zip", "application/x-zip-compressed", "application/gzip",
                 "application/x-tar", "application/msword", "application/rtf",
                 "application/json", "application/xml", "application/xhtml+xml",
                 "application/javascript", "application/vnd.ms-excel",
                 "application/vnd.ms-powerpoint",
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                 "application/vnd.oasis.opendocument.text",
                 "application/vnd.oasis.opendocument.spreadsheet",
                 "application/vnd.oasis.opendocument.presentation")


def _positively_not_pdf(kind: str) -> bool:
    return kind.startswith(NOT_PDF_PREFIXES) or kind in NOT_PDF_TYPES


def document_address(document_id: str) -> str:
    """The address of one attachment's PDF, built from its id alone, or a
    stop. https, api.aok.de exactly, the recorded path and a UUID."""
    if not isinstance(document_id, str) or not UUID_RE.fullmatch(document_id):
        raise _halt("An AOK document has no id this app takes.", "document_id_refused")
    return API_BASE + "/attachments/" + document_id.lower()


class _Guard:
    """Holds the tab's own navigation while the list is read, from the
    reload until the list is finished with, so the tab goes nowhere the app
    does not allow, however it is sent, at once or after a while.

    The browser loads the page itself, once, and only when it is a plain GET
    with no body to the one address expected, on the allowlist. Another
    method, host or address, or a body, is aborted before it is sent. The
    answer is looked at for its status alone before the browser takes it, and
    a redirect is aborted there, so where it points is never asked. Nothing
    the page does inside its page, its own calls, is touched."""

    def __init__(self, page, expected=None):
        self.page, self.stopped = page, []
        # How many navigations of the tab's own page were asked for. The
        # reload is the one, and any later is aborted before it is sent.
        self.navigations = 0
        # The address of the tab when it was asked to reload, set by _reload.
        # The one navigation is that address exactly, whatever order they come in.
        self.expected = expected
        self._session, self._main = None, ""
        self._waiting = False       # the one load was let out and is not answered
        self.main_status = None     # the status the one load was answered with

    def _answered(self, event) -> None:
        """One document the tab was answered with, held by the browser until
        this lets it go on or aborts it."""
        held, redirected = {"requestId": event["requestId"]}, False
        if event.get("frameId") == self._main:
            self._waiting = False
            self.main_status = event.get("responseStatusCode")
            if event.get("responseErrorReason"):
                if not self.stopped:        # not one this guard aborted itself
                    self.stopped.append("reload_refused")
            elif event.get("responseStatusCode") in (301, 302, 303, 307, 308):
                # Where it points is not read, since the tab is never sent on
                # and nothing is asked of wherever it was.
                self.stopped.append("reload_redirected")
                redirected = True
        try:
            if redirected:
                self._session.send("Fetch.failRequest", {**held, "errorReason": "Aborted"})
            else:
                self._session.send("Fetch.continueRequest", held)
        except Exception:
            # Not let go, so the load never ends and the run stops on that.
            log.info("the held answer could not be let go")

    def _route(self, route):
        request = route.request
        try:
            main = request.frame == self.page.main_frame and request.is_navigation_request()
        except Exception:
            main = True
        if not main:
            # fallback, not continue_, so a route the context holds still answers
            route.fallback()
            return
        if self.expected is None or urldefrag(request.url or "")[0] != urldefrag(
                self.expected)[0]:
            # While no address is expected, every navigation of the tab is held.
            # Not the address the reload was asked for, a sign-in page the
            # page's own timer sent the tab to say. It takes no place.
            self.stopped.append("postbox_moved")
            route.abort()
            return
        self.navigations += 1
        if self.navigations > 1:
            # The page sent its tab on after the reload, to a sign-in page of
            # the same site say. That is never asked for.
            self.stopped.append("postbox_moved")
            route.abort()
            return
        if not is_safe_url(request.url or ""):
            self.stopped.append("reload_off_site")
            route.abort()
            return
        try:
            plain = ((request.method or "GET").upper() == "GET"
                     and not request.post_data_buffer)
        except Exception:
            plain = False
        if not plain:
            # A load that would send a form again is never made.
            self.stopped.append("reload_not_get")
            route.abort()
            return
        # The browser asks for it itself. _answered holds what comes back.
        self._waiting = True
        route.fallback()

    def __enter__(self):
        try:
            self._session = self.page.context.new_cdp_session(self.page)
            self._main = self._session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
            self._session.on("Fetch.requestPaused", self._answered)
            self._session.send("Fetch.enable", {"patterns": [
                {"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"}]})
            self.page.route("**/*", self._route)
        except Exception:
            self.__exit__()
            raise _stop("The AOK postbox could not be guarded.", "reload_blocked") from None
        return self

    def __exit__(self, *exc):
        try:
            if self._waiting and self._session is not None:
                # A load still unanswered is ended while it is held, so a late
                # redirect is never followed once the guard is gone.
                self._session.send("Page.stopLoading")
        except Exception:
            pass
        try:
            self.page.unroute("**/*", self._route)
        except Exception:
            pass
        try:
            if self._session is not None:
                self._session.detach()      # which ends the holding as well
        except Exception:
            pass
        return False

    def confirm(self, before: str) -> None:
        """A stop for anything the guard held, or a tab that is not where it
        began. Asked again before anything is accepted."""
        if self.stopped:
            word = self.stopped[0]
            if word == "reload_refused":
                raise _stop("AOK could not be reached while the Postfach was loaded "
                            "again. Check the connection and run again.", word)
            if word == "reload_not_get":
                raise _stop("The open page was not a plain page load, so it was not loaded "
                            "again. Open the Postfach again from AOK's menu and run again.",
                            word)
            raise SessionExpired("AOK sent the Postfach somewhere else, perhaps its sign-in "
                                 "page. Sign in again, open the Postfach and run again.",
                                 guard=word)
        if (self.page.url or "") != before or not is_postbox(self.page):
            raise _stop("The AOK postbox moved away when it was loaded again.", "postbox_moved")


def _reload(page, guard, before: str) -> list:
    """The page's own list answers, heard while the open postbox tab is
    loaded again at the address it is on, and watched a while after."""
    # The one function that loads the tab again, so no command can miss it. A
    # code or a sign-in being asked for is never loaded again, since that may
    # send another code and spoil the one being entered.
    if looks_signed_out(page):
        raise _stop("Open the Postfach in the signed-in AOK window.", "postbox_not_signed_in")
    if detect_security_challenge(page):
        raise _stop("AOK is asking for a code or a check. Answer it yourself in the browser "
                    "window, open the Postfach, then run again.", "challenge_shown")
    guard.expected = before
    heard = watch_requests(page)
    del heard[:]
    del _HEARD[id(page)][2][:]
    _HEARD[id(page)][3].clear()
    try:
        page.reload(wait_until="domcontentloaded", timeout=30000)
        page.wait_for_load_state("networkidle", timeout=IDLE_MS)
        page.wait_for_timeout(SETTLE_AFTER_MS)
        # A list call that started and has not answered is waited for a
        # little, and then the list is not whole.
        for _ in range(PENDING_WAIT_MS // PENDING_STEP_MS):
            if not list_calls_pending(page):
                break
            page.wait_for_timeout(PENDING_STEP_MS)
    except Exception:
        if not guard.stopped:
            # What is known so far is kept before the stop: the list calls
            # still waiting and the shape of what has answered.
            _facts["list_calls_pending"] = list_calls_pending(page)
            _remember_finished(page, heard)
            # The page's own load was answered before the rest did not settle,
            # which is worth knowing when it stops here. When it was not, the
            # tab may still show the page from before, so nothing of it is
            # counted as the result of the reload.
            _facts["reload_answer"] = {_answer_word(guard.main_status): True}
            if _new_document(guard.main_status) and not heard:
                _facts["after_reload"] = _after_reload(page)
            raise _stop("The AOK postbox did not settle after it was loaded again.",
                        "network_not_idle") from None
    _facts["reload_answer"] = {_answer_word(guard.main_status): True}
    guard.confirm(before)
    if list_calls_pending(page):
        _remember_finished(page, heard)
    _no_list_pending(page)
    return list(heard)


def _new_document(status) -> bool:
    """Whether the reload's own answer brought a new document, which is when
    what the tab holds is the page the reload gave. An answer without one, a
    204 or an error, leaves the page from before in the tab."""
    return (isinstance(status, int) and not isinstance(status, bool)
            and ((200 <= status < 300 and status != 204) or 300 <= status < 400))


def _answer_word(status) -> str:
    """The kind of answer the page's own load had, as a fixed word."""
    if not isinstance(status, int) or isinstance(status, bool):
        return "not_seen"
    if 200 <= status < 300:
        return "ok"
    if 300 <= status < 400:
        return "redirect"
    if 400 <= status < 500:
        return "client_error"
    return "site_error" if 500 <= status < 600 else "other"


# What the page holds after it was loaded again, as counts only, for a run
# that heard no list call. Nothing of its words is read.
_AFTER_RELOAD_JS = r"""() => ({
  script: document.scripts.length,
  script_with_an_address: document.querySelectorAll('script[src]').length,
  style_links: document.querySelectorAll('link[rel~="stylesheet"]').length,
  images: document.images.length,
  headings: document.querySelectorAll('h1, h2, h3').length,
  forms: document.forms.length,
  frames: document.querySelectorAll('iframe, frame').length,
  body_children: document.body ? document.body.children.length : 0,
  title_has_words: !!(document.title || '').trim(),
  noscript_notice: !!document.querySelector('noscript')
})"""


_AFTER_RELOAD_KEYS = ("script", "script_with_an_address", "style_links", "images", "headings",
                      "forms", "frames", "body_children", "title_has_words", "noscript_notice")


def _after_reload(page) -> dict:
    """Counts of what the tab holds after the reload, and whether a dialog
    shows. Empty values where the page cannot say."""
    out = {}
    try:
        out["dialog_shown"] = _has_dialog(page)
    except Exception:
        # Not read, which is not the same as a dialog showing.
        out["page_not_readable"] = True
    try:
        got = page.evaluate(_AFTER_RELOAD_JS)
        if isinstance(got, dict) and is_safe_url(page.url or ""):
            for key in _AFTER_RELOAD_KEYS:
                value = got.get(key)
                if isinstance(value, (bool, int)):
                    out[key] = value
    except Exception:
        pass
    return out


def _remember_finished(page, heard) -> None:
    """The shape of the list answers that came whole, kept before a stop."""
    _facts["list_answers"] = len(heard)
    for number, answer in enumerate([h for h in heard if _finished(page, h)][:3]):
        try:
            # The first one refused says so by its status, and no other one hides it.
            if answer.status != 200 and _facts.get("list_status", 0) < 300 and (
                    answer.status >= 300 or "list_status" not in _facts):
                _facts["list_status"] = answer.status
            if answer.status >= 300:
                continue
            _remember_body(intake.json_of(answer), _SHAPE_NAMES[number])
        except Exception:
            pass


def _no_list_pending(page) -> None:
    """A stop while a list call the tab started has not answered, since the
    list it brings may be another part of the postbox."""
    waiting = list_calls_pending(page)
    if waiting:
        _facts["list_calls_pending"] = waiting
        raise _stop("The AOK Postfach was still asking for a list when it was read, so "
                    "what was read cannot be called the whole list.", "list_not_known_whole")


def _same_list_answer(answer, original) -> bool:
    def list_headers(response):
        # Only the headers that say what the list holds or how it was answered.
        headers = {name.lower(): value for name, value in response.headers.items()}
        return {name: value for name, value in headers.items()
                if name == "content-type" or (name != "accept-ranges"
                                              and any(w in name for w in _PAGING_WORDS))}

    def list_body(response):
        body = intake.json_of(response)
        # Only message order can change. Keep the envelope and every entry.
        for key in ITEM_KEYS:
            entries = body.get(key)
            if isinstance(entries, list):
                entries.sort(key=lambda entry: json.dumps(entry, sort_keys=True))
                break
        return json.dumps(body, sort_keys=True)

    try:
        return (answer.url == original.url and answer.status == original.status
                and list_headers(answer) == list_headers(original)
                and list_body(answer) == list_body(original))
    except Exception:
        return False


def _same_list_refreshes(page, heard, answers) -> bool:
    if heard[:len(answers)] != answers:
        return False
    refreshes = heard[len(answers):]
    try:
        for _ in range(PENDING_WAIT_MS // PENDING_STEP_MS):
            if heard != watch_requests(page):
                return False
            if all(_finished(page, answer) for answer in refreshes):
                break
            page.wait_for_timeout(PENDING_STEP_MS)
    except Exception:
        return False
    if heard != watch_requests(page) or not all(_finished(page, answer) for answer in refreshes):
        return False
    _no_list_pending(page)
    return (all(_same_list_answer(answer, answers[-1]) for answer in refreshes)
            and heard == watch_requests(page))


def _same_list_calls(page, answers, *, single_page=False) -> None:
    heard = list(watch_requests(page))
    if heard != answers and not (single_page and _same_list_refreshes(page, heard, answers)):
        _facts["list_answers"] = len(watch_requests(page))
        raise _stop("The AOK Postfach made another list call while it was read.",
                    "several_lists")
    _no_list_pending(page)


_KNOWN_BODY = (ITEM_KEYS + TOTAL_KEYS + MORE_KEYS + LAST_KEYS + PAGES_KEYS + INDEX_KEYS
               + PAGING_BOXES + ("first", "links", "_links"))
_KNOWN_ENTRY = ("id", "entryType", "createdAt", "readAt", "read", "isRead", "unread",
                "isUnread", "attachments", "subject", "title")


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _type_of(value) -> str:
    return ("null" if value is None else "bool" if isinstance(value, bool)
            else "int" if isinstance(value, int) else "float" if isinstance(value, float)
            else "str" if isinstance(value, str) else "list" if isinstance(value, list)
            else "object" if isinstance(value, dict) else "other")


_NAMED = _KNOWN_BODY + HARMLESS_KEYS


_SHAPE_NAMES = ("list_body_shape", "list_body_shape_second", "list_body_shape_third")


def _remember_body(body, name: str = "list_body_shape") -> None:
    """What the answer's envelope looked like, as types and counts, before
    anything can stop on it. A key is kept by name only when this file's own
    list names it, one level down as well. Every other key is only counted,
    with its type, since the shared word list holds first names and months.
    No value is kept."""
    shape = {"body": _type_of(body)}
    if isinstance(body, dict):
        shape["keys"] = len(body)
        other = {}

        def note(key, value, prefix):
            if key in _NAMED:
                shape[prefix + _snake(key)] = _type_of(value)
            else:
                name = "other_keys_" + _type_of(value)
                other[name] = other.get(name, 0) + 1
        for key, value in body.items():
            note(key, value, "key_")
            if isinstance(value, dict) and key in _NAMED:
                shape["inner_keys_" + _snake(key)] = len(value)
                for inner, inner_value in value.items():
                    note(inner, inner_value, "key_%s_" % _snake(key))
            elif isinstance(value, list) and key in _NAMED:
                shape["items_" + _snake(key)] = len(value)
        shape["other_keys"] = sum(other.values())
        shape.update(other)
    elif isinstance(body, list):
        shape["items"] = len(body)
    _facts[name] = dict(list(shape.items())[:40])


def _remember_shape(body, entries) -> None:
    """The entries' shape, as counts and types only."""
    counts, types = {}, {}
    if isinstance(entries, list):
        counts["entries"] = len(entries)
        dicts = [e for e in entries if isinstance(e, dict)]
        counts["not_objects"] = len(entries) - len(dicts)
        counts["most_other_keys"] = max([sum(1 for k in e if k not in _KNOWN_ENTRY)
                                         for e in dicts] or [0])
        counts["with_a_mark_like_key"] = sum(1 for e in dicts if _marks_of(e))
        for key in _KNOWN_ENTRY:
            have = [e[key] for e in dicts if key in e]
            if have:
                counts[_snake(key)] = len(have)
                types[_snake(key)] = _type_of(have[0])
                if key in READ_TIME_KEYS + READ_FLAG_KEYS + UNREAD_FLAG_KEYS:
                    # Each known mark: how many entries carry it, by the type of
                    # its value. Never the value.
                    for value in have:
                        name = "%s_%s" % (_snake(key), _type_of(value))
                        counts[name] = counts.get(name, 0) + 1
    _facts["list_entry_counts"] = dict(list(counts.items())[:50])
    _facts["list_entry_types"] = dict(list(types.items())[:50])


def shape_facts() -> dict:
    """The list's shape as the last read saw it, for a failure file."""
    return {k: v for k, v in _facts.items()
            if k in ("list_answers", "list_body_shape", "list_body_shape_second", "list_body_shape_third",
                     "list_entry_counts",
                     "list_entry_types", "query_params", "query_unexplained", "entries",
                     "unread_mark_unclear", "tab_path_segments", "tab_ends_in_inbox",
                     "tab_has_a_query", "tab_postbox_route_counts", "tab_postbox_headings",
                     "list_values_not_understood", "list_status",
                     "query_named", "query_named_left_out", "query_fields", "list_pages",
                     "list_page_shape",
                     "reload_answer", "after_reload",
                     "list_calls_pending", "entries_need_own_page", "read_values_unknown",
                     "entries_with_other_attachment_keys", "attachments_with_own_address",
                     "entries_only_own_address",
                     "list_headers_unexplained", "claims_not_understood",
                     "attachments_untyped", "attachments_unnamed", "dates_from_entry",
                     "entries_without_subject")}


def shown_read() -> Optional[set]:
    """The attachment ids the last whole read of the list showed as read, or
    None when no whole list was read in this run."""
    return None if _SHOWN_READ is None else set(_SHOWN_READ)


def _tab_facts(page) -> None:
    """How the tab's address looks when it is not the Postfach, as counts and
    yes or no and never a word of it, so a failure file says what page a run
    began on."""
    try:
        parts = urlsplit(page.url or "")
        segments = [x for x in parts.path.split("/") if x]
        _facts["tab_path_segments"] = min(len(segments), 20)
        _facts["tab_ends_in_inbox"] = segments[-1:] == ["inbox"]
        _facts["tab_has_a_query"] = bool(parts.query)
        routes = {"path": [unquote(parts.path)], "fragment": [unquote(parts.fragment)],
                  "query": [value for _, value in parse_qsl(parts.query)]}
        _facts["tab_postbox_route_counts"] = {
            key: sum(segment.lower() in _POSTBOX_WORDS for route in values
                     for segment in route.partition("?")[0].split("/"))
            for key, values in routes.items()
        }
        if parts.hostname == PAGE_HOST:
            _facts["tab_postbox_headings"] = page.get_by_role(
                "heading", name=re.compile(r"^Postfach$", re.IGNORECASE)).count()
    except Exception:
        pass


_NOT_OPEN = ("The AOK window is not on the Postfach. If a run has just ended, AOK's page may "
             "still be loading, so wait until the Postfach shows in the window, then run "
             "again. Otherwise open the Postfach yourself first.")


def list_documents(page) -> List[dict]:
    """Every document of the postbox, or a stop that names its guard. The
    list is read whole or not at all."""
    global _SHOWN_READ, _BOUND
    _SHOWN_READ = _BOUND = None
    _facts.clear()
    _left.update(unread=0, unclear=0, own_page=0, own_address=0)
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise _stop("Open the Postfach in the signed-in AOK window.", "postbox_not_signed_in")
    if not is_postbox(page):
        _tab_facts(page)
        raise _stop(_NOT_OPEN, "postbox_not_open")
    if dialog_shown(page):
        raise _stop("AOK shows a dialog over the Postfach. Answer or close it yourself, "
                    "then run again.", "dialog_shown")
    before = page.url or ""
    with _Guard(page, before) as guard:
        documents, answers, sources = _read_list(page, guard, before)
        # Asked again before anything is accepted, the tab having been held
        # the whole while.
        guard.confirm(before)
    _SHOWN_READ = {d["id"] for d in documents}
    _BOUND = (before, page, answers, sources)
    return documents


def _entry_ids(entries) -> set:
    if not all(isinstance(e, dict) for e in entries):
        raise _stop("AOK's list holds an entry this app does not read.", "entry_unrecognized")
    ids = [e.get("id") for e in entries]
    if not all(isinstance(i, str) and UUID_RE.fullmatch(i) for i in ids):
        raise _stop("AOK's list holds an entry with no id this app takes.", "entry_id_unrecognized")
    unique = {i.lower() for i in ids}
    if len(unique) != len(ids):
        raise _stop("Two AOK entries have the same id.", "entry_id_shared")
    return unique


def _read_list(page, guard, before: str) -> tuple:
    answers = _reload(page, guard, before)
    _facts["list_answers"] = len(answers)
    if not answers:
        # Heard nothing, so what the page holds is counted, which says whether
        # it is the postbox that drew no list or another page at its address.
        if _new_document(guard.main_status):
            _facts["after_reload"] = _after_reload(page)
        raise _stop("The AOK Postfach made no list call this app knows.", "list_not_found")
    # A refusal is told first, whatever else answered, since signing in again is
    # what helps then. It always stops, so the order of the bodies is theirs.
    if any(getattr(a, "status", 0) in (401, 403) for a in answers):
        _remember_finished(page, answers)
    bodies = [_answer(a) for a in sorted(
        answers, key=lambda a: getattr(a, "status", 0) not in (401, 403))]
    # What the envelope looked like is kept before anything can stop on it.
    _remember_body(bodies[-1])
    _facts["list_bodies_differ"] = any(b != bodies[0] for b in bodies)
    if _facts["list_bodies_differ"]:
        raise _stop("The AOK Postfach made list calls that answered differently.",
                    "several_lists")
    body = bodies[-1]
    entries, boxes, has_boxes = _items_of(body)
    _remember_shape(body, entries)
    _facts["entries"] = len(entries)
    if len(entries) > MAX_ENTRIES:
        raise _stop("The AOK Postfach holds more than this app reads.", "list_too_large")
    ids = _entry_ids(entries)
    if not has_boxes:
        raise _stop("AOK's list does not say it is the whole list.", "list_not_known_whole")
    numbers = _page_numbers(body)
    url = answers[-1].url or ""
    query = None
    if len(answers) == 1 and numbers is not None:
        number, size, pages, _ = numbers
        _facts["list_pages"] = pages
        if number == 0 and pages > 1:
            query = _page_query(url, size)
        if query is None and (pages > 1 or _query_facts(url)[1]):
            try:
                _facts["query_fields"] = _unexplained_names(url, boxes, all_fields=True)[:MAX_NAMED]
            except Exception:
                pass
    if query is None:
        for answer in answers:
            _query_check(answer.url or "", boxes)
            _headers_check(answer, len(entries))
        _facts["whole_by"] = {_whole(boxes, len(entries), url): True}
        size = len(entries)
        page_sources = [(url, None, entries)]
    else:
        _headers_check(answers[0], len(entries), numbered=True)
        entries, page_sources = _read_pages(page, guard, before, answers, query, numbers, entries, ids)
        _facts["whole_by"] = {"total": True}
        _facts["entries"] = len(entries)
        _remember_shape(body, entries)
    states = [_read_state(e) for e in entries]
    if "unknown" in states:
        # A mark of a kind this app does not read ("Y", "N", a date that is
        # not one) is not a reason to wait for the person to open anything.
        _facts["read_values_unknown"] = states.count("unknown")
        raise _stop("AOK's list marks messages as read in a way this app does not read yet. "
                    "That is expected on a first run. Please send the failure file this run "
                    "wrote, which says what the list looked like in counts and types only.",
                    "read_state_unknown")
    if entries and not any(_marks_of(e) for e in entries):
        raise _stop("AOK's list does not say which entries were read.", "read_state_unknown")
    marks = [state == "read" for state in states]
    # Clearly unread, which wait until opened, and unclear, which opening
    # would not change, are two counts.
    _left.update(unread=states.count("unread"), unclear=states.count("unclear"))
    _facts.update(read=marks.count(True), unread=states.count("unread"),
                  unread_mark_unclear=states.count("unclear"))
    documents, seen, pdfs, others, own_page = [], set(), 0, 0, 0
    sources = {}
    for index, (entry, read) in enumerate(zip(entries, marks)):
        if not read:
            continue
        # A message is never opened. Its attachments are taken from the list
        # itself, and only when nothing says there are more.
        if "attachments" not in entry:
            own_page += 1
            continue
        if not isinstance(entry["attachments"], list):
            raise _stop("An AOK entry's attachments could not be read.",
                        "attachments_unrecognized")
        # Addresses of their own are counted first, so the count is right
        # whatever the claims say.
        own = sum(1 for item in entry["attachments"] if isinstance(item, dict)
                  and _has_own_address(item))
        if own:
            _facts["attachments_with_own_address"] = (
                _facts.get("attachments_with_own_address", 0) + own)
        if _inline_complete(entry, len(entry["attachments"])) != "yes":
            own_page += 1
            continue
        subject = _subject(entry)
        if not subject:
            _facts["entries_without_subject"] = _facts.get("entries_without_subject", 0) + 1
        entry_day = _day(entry.get("createdAt"))
        listed = _attachments(entry)
        if not listed and own and own == len(entry["attachments"]):
            # Every attachment of it was left for its own address, which is not
            # the same as having none.
            _facts["entries_only_own_address"] = _facts.get("entries_only_own_address", 0) + 1
        elif not listed:
            # A message with no file is no document, and counted.
            _facts["without_attachments"] = _facts.get("without_attachments", 0) + 1
        for ident, name, kind, day in listed:
            if _positively_not_pdf(kind):
                # Only a type that is positively something else is left, and
                # counted. Anything else may be a PDF, so it is asked for and
                # kept only when the answer is a whole one.
                others += 1
                continue
            pdfs += 1
            date = day or entry_day
            if not day:
                # The attachment's own day is missing or not read, so the
                # entry's day stands, and it is counted.
                _facts["dates_from_entry"] = _facts.get("dates_from_entry", 0) + 1
            if not date:
                raise _stop("An AOK document has no date this app reads.", "unrecognized_date")
            if ident in seen:
                raise _stop("Two AOK documents have the same id.", "document_id_shared")
            seen.add(ident)
            title = subject or re.sub(r"\.pdf$", "", name, flags=re.I).strip() or "Document"
            documents.append({"title": title, "date": date, "category": "", "account": "",
                              "id": ident})
            sources[ident] = page_sources[index // size]
    _left.update(own_page=own_page, own_address=_facts.get("attachments_with_own_address", 0))
    _facts.update(pdf_attachments=pdfs, other_attachments=others, entries_need_own_page=own_page)
    # The listener has heard the tab the whole while, so a second list, or one
    # still asked for, is found now, before anything is kept.
    _same_list_calls(page, answers)
    return documents, answers, sources


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    rows = list_documents(page)
    # The attachment's id, so a document is known by it, and two of one day
    # and subject are told apart by their file names (unique_path's
    # distinguisher).
    return [{"title": row["title"], "date": row["date"], "category": row["category"],
             "account": row["account"], "document_id": row["id"]}
            for row in rows if keep is None or keep(row["date"])]


def postbox_facts(page) -> dict:
    """Counts and yes or no about the open page and the last read of its
    list, for Diagnose, so a second round can see where a run would stop
    without a word of the postbox. Nothing is pressed, and nothing is read
    of a page that is not AOK's."""
    on_site = is_safe_url(page.url or "")
    return {"postbox_open": bool(is_postbox(page)) if on_site else False,
            "dialog_shown": bool(dialog_shown(page)) if on_site else False,
            "list_calls_heard": len(watch_requests(page)) if on_site else 0,
            **dict(_facts)}


# What download_document gives for a document the current list does not show
# as read, whether it is unread now, gone, or not clear. It is left and
# counted, never asked for. NOT_LISTED is kept because the orchestrator names
# it, and is never given: an unread entry's attachments are not known, so
# gone and unread cannot be told apart.
LEFT_UNREAD = "left unread"
NOT_LISTED = "not listed"


def _confirm_source(page, before, answers, source):
    """Check the page that supplied an attachment just before asking for it."""
    global _SHOWN_READ, _BOUND
    address, expected, original = source
    single_page = expected is None
    try:
        _check_postbox(page, answers, single_page=single_page)
        entries = _get_list_page(page, address, expected, monotonic() + PAGING_SECONDS)
        _check_postbox(page, answers, single_page=single_page)
        if (page.url or "") != before or not is_postbox(page):
            raise _stop("The AOK postbox moved away while its list was read.", "postbox_moved")
        if single_page and len(entries) == len(original):
            # The whole inbox fits here. Its original ids are unique, so a
            # missing or duplicate id in the reread leaves a different set.
            entries = {e["id"]: e for e in entries
                       if isinstance(e, dict) and isinstance(e.get("id"), str)}
            original = {e["id"]: e for e in original}
        _same_page(entries, original)
    except ListStopped:
        _SHOWN_READ = _BOUND = None
        raise


def download_document(page, title, date, path, *, occurrence=0, account="",
                      document_id="") -> bool:
    """The PDF of the attachment whose id is `document_id`, asked for at its
    own address and saved at `path`. Nothing is pressed. False when this
    document alone could not be had, and a stop for anything that is
    not about this document alone."""
    if not document_id:
        raise _halt("No document id was recorded for this AOK document.",
                    "document_id_not_recorded")
    address = document_address(document_id)
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise SessionExpired("Open the Postfach in the signed-in AOK window.",
                             guard="postbox_not_signed_in")
    if _SHOWN_READ is None:
        # No whole list was read in this run, a Resume say, so one is read
        # now, and a saved entry is never asked for on an older list's word.
        list_documents(page)
    if _BOUND is None or _BOUND[1] is not page or (page.url or "") != _BOUND[0]:
        # The tab is another tab than the one the list was read from, or shows
        # another address than it was read at, another family member's say, or
        # the same page with another query. What was read says nothing of it.
        raise _halt("The AOK postbox shows another page than the one the list was read "
                    "from. Open the Postfach again and run again.", "postbox_moved")
    document_id = document_id.lower()
    if document_id not in (_SHOWN_READ or ()):
        _left["unread"] = _left.get("unread", 0) + 1
        return LEFT_UNREAD
    # A file is never written over. The caller names a path no file has.
    if os.path.exists(path):
        raise _halt("A file is already where the document would be saved.", "file_already_there")
    before, _, answers, sources = _BOUND
    _confirm_source(page, before, answers, sources[document_id])
    response = None
    try:
        response = page.context.request.get(address, max_redirects=0, timeout=60000)
        status = response.status
        kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        if 300 <= status < 400:
            raise _halt("AOK answered the document with a redirect, which is not followed.",
                        "download_redirected")
        if status in (401, 403):
            raise _halt("AOK refused the document. Sign in again and open the Postfach.",
                        "download_refused")
        if status == 429:
            # AOK asks for a pause, so no further document is asked.
            raise _halt("AOK asked PaperPull to slow down. Run again later.",
                        "download_rate_limit")
        if status != 200:
            # This document only, which the next run asks for again.
            log.info("the document was answered with status %s", status)
            return False
        if kind in ("text/html", "application/xhtml+xml"):
            raise _halt("AOK answered the document with a page, perhaps its sign-in page.",
                        "download_was_page")
        # A type that is positively something else is no document. Any other,
        # a generic one among them, is kept only if the body is a whole PDF.
        untyped = kind not in PDF_TYPES and not _positively_not_pdf(kind)
        if kind not in PDF_TYPES and not untyped:
            raise _halt("AOK's answer was not a PDF.", "download_not_pdf")
        try:
            data = intake.body(response)
        except intake.TooLarge:
            raise _halt("The document was larger than PaperPull takes in.",
                        "download_too_large") from None
        if data.startswith(b"%PDF") and b"%%EOF" not in data.rstrip()[-2048:]:
            # The start of a PDF that stops short. Nothing is saved, and the
            # next run asks again.
            log.info("a PDF came without its end")
            return False
        if not data.startswith(b"%PDF"):
            if untyped:
                # Its type said nothing, and it is no PDF. This one alone.
                log.info("an untyped attachment was not a PDF")
                return False
            raise _halt("AOK's answer was not a PDF.", "download_not_pdf")
        # The tab is looked at again before anything is saved. An answer that
        # came while it left AOK, or moved, is thrown away.
        if (page.url or "") != before or not is_postbox(page):
            data = b""
            raise _halt("The AOK postbox moved away while the document was asked for, so "
                        "it was not saved.", "postbox_moved")
    except (ListStopped, DownloadStopped):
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
    on the page, the person's or another's, cannot reach a file a
    tester sends."""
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
