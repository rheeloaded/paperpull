"""CHECK24's Kundenbereich, its activities and each contract's documents.

When the site changes, repair this file only.

STATUS (#290). Built from one recording of a tester's own trip to two
documents of one contract, and not yet run against the live site. Record
keeps only the words on PaperPull's own list and writes any other as its
shape, so several words of CHECK24's addresses are not known here, only how
long they are. What the recording shows, and what this file holds to:
  - The Kundenbereich's page of activities is /user/account/activities.html
    on a check24.de host with a name of 13 letters, which is how long
    kundenbereich is, the host the request names. It asks for
    /??/api/activities on its own host, where ?? is a word of two letters
    the recording does not name. The answer holds "activities", a list, each
    with an id, a date, a product (key, label, productGroupKey) and a link,
    whose own "link" is taken for the address of its page.
  - One activity's details opened a page on another check24.de host, at
    /??/<id>, again with a word of two letters. That page asked for its own
    address with /documents on the end, answered as {success, data: [{type,
    name, description, datetime_changed, download_url}]}, 11 of them.
  - Pressing two of them opened a tab each, which downloaded a PDF from
    /ajax/<7 letters>/document/<64 characters>/<32 characters>/<10 digits> on
    the contract page's own host.
  - So nothing is pressed. The activities page and then each activity's own
    link is opened by its address, in a tab of the run's own, the answer each
    page asks for itself is heard, and each document is asked for once at
    the address its own row gives, with the signed-in window's cookies.
What the recording does not show, and how each is handled:
  - The two-letter words and the 7-letter one. An address is told by its
    known words and its shape (ACTIVITIES_API_RE, CONTRACT_PATH_RE,
    DOCUMENT_PATH_RE), never by a guess at the missing one.
  - Other products. The recording opened one contract. A later failure file
    shows two more forms for travel and energy links, both without a query,
    and a travel redirect that drops the first path word and adds a small
    numeric query. The redirect must keep the host and remaining path. Other
    forms are passed over and counted by why and by the shape of the address.
    The run ends as one whose list was not read whole.
  - Whether the link in the list is the address the person's press opened. If
    it is another, the failure file shows its shape.
  - Whether a contract's page works without its query, which may name the
    session. It is kept as the activity gives it, names and values held to
    the recorded forms.
  - Whether a long list of documents comes in parts. The recording shows no
    sign of it. A question with a query, a part of the answer this file does
    not know or a control that brings more makes the list one not read whole.
  - How a date is written in datetime_changed. 2026-03-31 and 31.03.2026 are
    read, with or without a time. Otherwise the activity's own date stands.
  - Whether a document's address lasts. Its last part is ten digits, as a
    time is written, so an address read more than a few minutes ago is read
    again from its contract before it is used, and so is a refused one, once.
  - Whether the answer of activities is all of them. Nothing in it says how
    many there are, and any part of it this file does not know makes the list
    one that was not read whole.

How documents are told apart. A document is known by a hash of its
contract's key and its own row's type, name, description and datetime_changed.
A unique row on the short travel route keeps its id. Other travel rows also
use the PDF's id from its address, whose other parts can change between visits.
A row is only ever taken from the answer the contract's page asked for at
its own address, and its PDF only from that page's own host. Identical
documents on different routes to one contract are taken once, with the
short route's details and address. A different description is allowed
when both routes give the same address. Repeated rows are passed over and
counted, but a repeat on the deep route leaves a unique short-route row
usable. Other conflicting rows that give one address are passed over and
counted.

SAFETY. A portal of contracts, where a press can cancel a contract, switch a
tariff or a provider, take out a new contract, change how one is paid, or
report a claim.
  Strictly READ-ONLY. No function here clicks, types, selects, submits a
  form or confirms a dialog. Two kinds of page are opened, the activities and
  a contract's, each in a tab this run opened itself. Every page load of that
  tab, a redirect's next step too, is held until its address is found to be
  of a known form, and no contract but the one asked for
  (_Guard). No word of an action may be in it either, as a second check. The
  guard below is what Record marks each control a person pressed against.
  What a page does inside itself is CHECK24's own traffic (SECURITY.md).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import weakref
from collections import namedtuple
from typing import List, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from paperpull_core import delivery, intake, tabs
from paperpull_core.closing_tabs import close_tab
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.dates import checked
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.refused import list_again
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.urls import join as _join
from paperpull_core.urls import sign_in_address

log = logging.getLogger("check24_docs.site")

# Every host this app will read from. Anything else is refused. The
# Kundenbereich is on kundenbereich.check24.de, a subdomain, and each product
# keeps its contracts on a subdomain of its own, so they are in.
ALLOWED_HOSTS = ("check24.de",)

BASE = "https://www.check24.de"
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the address the request names (#290).
    "login": "https://kundenbereich.check24.de/",
}
# The page that lists the activities. Not among URLS, whose pages the panel's
# sign-in watch reads a sign-in by, since the Kundenbereich's root has not
# been seen to lead here.
ACTIVITIES_URL = "https://kundenbereich.check24.de/user/account/activities.html"


class ListStopped(RuntimeError):
    """The list of activities, or a contract read again, could not be read."""

    def __init__(self, message: str, *, guard: str = "contract_not_read_again"):
        super().__init__(message)
        # A diagnostic key supplied by the app at the point where it stops.
        # Only the core's list_again raises this without one, for a contract
        # read again that did not answer.
        self.guard = guard


class DownloadStopped(RuntimeError):
    """A document could not be asked for safely. Not a stop of the list: the
    listing is left as it was, and the run stops with this reason."""

    def __init__(self, message: str, *, guard: str = "guard_not_named"):
        super().__init__(message)
        self.guard = guard


class SessionExpired(ListStopped):
    """CHECK24 shows its sign-in page, or refuses as it would signed out."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a German portal of contracts, whose pages may
# be in German or English. Never cancel or revoke a contract, never switch a
# tariff or a provider, never take out, buy, book, order or renew anything,
# never pay or change how a contract is paid, never report a claim, never
# send, upload, print or share, never change a setting or the person's data,
# and never change a document's read mark, folder or presence.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Canceling and revoking, German. A Kündigungsbestätigung is the
    # confirmation of a cancellation already made, a document the request
    # asks for, so only that one word is let past "kündig". "Widerruf" and
    # "widerrufen" revoke a contract, while a Widerrufsbelehrung is its
    # notice, a document. "kündig" anywhere in a word, so a glued
    # Vertragskündigung or Sonderkündigung is refused too (review of #290).
    r"(k(ue|ü)ndig(?!ungsbest(ae|ä)tigung)|\bwiderruf(en|e|s?formular)?\b|"
    r"widersprech|widerspruch|\bstornier|\bstorno\b|\bruhend|\bpausier|"
    # Ending, dissolving, closing, moving or resting a contract, German,
    # and asking for or making a document, which can start a paper copy or
    # a fee. A document's own name says none of these.
    r"beend|vertragsende|aufl(oe|ö)s|schlie(ss|ß)en\b|anforder|erstell|sichern\b|"
    r"(ue|ü)bertrag|\bruhen|begleich|erstatt|"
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
    r"\bgenehmig(en|e|t)\b|\bapprov(e|es|ed|ing|al)\b|\bagree\b|"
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
    r"\binvoices?\b|\bbills?\b|\bpolic(y|ies)\b|\bcontracts?\b|statement|"
    r"\bconfirmations?\b|\barchiv\b|mehr\s+(anzeigen|laden)|show\s+more|load\s+more)", re.I)


def is_safe_control(name: str) -> bool:
    # An underscore joins words the way a space does, "Vertrag_kündigen",
    # and a word boundary would not see past it (review of #290).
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
# Kundenbereich's root, which says nothing, so these are the usual words of a
# sign-in address, not measured on CHECK24's site. They only ever make a page
# read signed out, never signed in. The password field below notices any
# sign-in form they miss.
LOGIN_URL_MARKERS = ["/login", "/log-in", "/signin", "/sign-in", "/anmelden", "/anmeldung"]

RATE_LIMIT_MARKERS = ["zu viele anfragen", "später erneut", "too many requests",
                      "rate limit", "try again later", "temporarily unavailable",
                      "unusual traffic", "http error 429"]


def _title(page) -> Optional[str]:
    """The page's title, or None for a page that does not answer in time.
    Asked before anything that has no time limit of its own, page.title() and
    a locator's count() say, since its time covers the script itself."""
    try:
        return page.wait_for_function("() => 'is ' + document.title", timeout=LOOK_MS,
                                      polling=100).json_value()[3:]
    except Exception as e:
        return None if type(e).__name__ == "TimeoutError" else ""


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
    if _title(page) is None:
        return True                 # no more can be told of it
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
    title = _title(page)
    if title is None:
        return None
    title = title.lower()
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


def open_activities(page) -> bool:
    """The Kundenbereich's page of activities, opened in a tab this run
    opened itself, each load of it checked as every other is (_Tab). Never in
    a tab of the person's, which is left where they put it. True when the tab
    is on the page. Signed out, CHECK24 sends it to a sign-in, which is
    refused before it is asked, so this is False. Asked to slow down, it
    raises that stop, so nothing more is asked."""
    if not tabs.is_own(page):
        return False
    try:
        with _Tab(page) as tab:
            return not tab.open(ACTIVITIES_URL)
    except ListStopped as stop:
        if stop.guard == "rate_limit":
            raise
        return False


# ---------------------------------------------------------------------------
# The addresses the recording shows, by their known words and their shape.
# ---------------------------------------------------------------------------
# The one call the activities page's list comes from, on the page's own host.
# The first part is a word of two letters in the recording, not known here.
ACTIVITIES_API_RE = re.compile(r"/[A-Za-z]{2,20}/api/activities/?")
# The contract page in the recording. Its host is one name of 9 letters
# under check24.de, and its path a word of two letters and an id of 18
# letters and digits, both among them, with nothing after it.
CONTRACT_HOST_RE = re.compile(r"[a-z]{9}\.check24\.de")
CONTRACT_ID_RE = re.compile(r"(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[0-9A-Za-z]{18}")
CONTRACT_PATH_RE = re.compile(r"/[A-Za-z]{2}/(" + CONTRACT_ID_RE.pattern + ")")
# The travel link in the failure file keeps that host form and has its id
# at the end of a deeper path. It may redirect to the same route without
# the first path word, with one short numeric query. Either may end in one
# slash, which contract_of leaves out.
TRAVEL_REDIRECT_PATH_RE = re.compile(r"/[A-Za-z]{7}/[A-Za-z]{4}/[A-Za-z]{7}/("
                                     + CONTRACT_ID_RE.pattern + ")/?")
TRAVEL_PATH_RE = re.compile(r"/[A-Za-z]{2}" + TRAVEL_REDIRECT_PATH_RE.pattern)
# Energy links have two labels before check24.de and eight digits between
# two path words. Both orders of the host labels are supported. The recorded
# page's address ends in a slash, and such a link is left unopened. A code
# asked for on a page stops every later contract, and what an energy page
# shows is not known.
ENERGY_HOST_RE = re.compile(
    r"(?:[a-z0-9_-]{13}\.[a-z0-9_-]+|[a-z0-9_-]{4}\.[a-z0-9_-]{13})\.check24\.de")
ENERGY_PATH_RE = re.compile(r"/[A-Za-z]{5}/([0-9]{8})/[A-Za-z]{7}")
# Its query has three names in the recording, one of 8 letters, one of 9 and
# one of 6 before _holding_session_id, with a digit, nothing and a digit. The
# page may not work without them, which the recording cannot tell, so they
# are kept as the activity gives them. Fewer are let through, and no other
# name, no name twice, and no value but digits.
QUERY_NAMES = (re.compile(r"[A-Za-z]{8}"), re.compile(r"[A-Za-z]{9}"),
               re.compile(r"[A-Za-z]{6}_holding_session_id"))
QUERY_VALUE_RE = re.compile(r"[0-9]{0,20}")
# A document's address, the word of 7 letters and the length of each part
# loosened a little, the kind of character not.
DOCUMENT_PATH_RE = re.compile(
    r"/ajax/[A-Za-z]{2,30}/document/(?P<pdf>[0-9A-Za-z]{16,128})/(?P<sign>[0-9A-Za-z]{8,128})"
    r"/[0-9]{1,20}/?")
# The fields of one document's row, all in the recording by name.
ROW_KEYS = ("type", "name", "description", "datetime_changed", "download_url")

# The words of an action in an address, a second check behind the shape of
# it. The long ones are looked for anywhere in a word, so a compound such as
# Vertragskuendigung is one too, and the short ones as whole words.
_ACTION_PARTS = (
    "kuendig", "kündig", "cancel", "storn", "widerruf", "wechsel", "abschliess", "abschließ",
    "abschluss", "beantrag", "bestellen", "buchen", "bezahl", "zahlen", "checkout", "delet",
    "loesch", "lösch", "remov", "logout", "logoff", "signout", "abmeld", "aender", "änder",
    "bearbeit", "verlaenger", "verlänger", "renew", "switch", "submit", "confirm", "bestaetigen",
    "bestätigen", "activat", "deactivat", "aktivier", "deaktivier", "subscrib", "unsubscrib",
    "upgrade", "archiv", "revoke", "terminat", "zahlung",
    # Approving and signing, as the control guard refuses them.
    "freigeb", "freigabe", "zustimm", "akzeptier", "einwillig", "unterschreib", "unterzeichn",
    "signier", "absenden", "genehmigen", "approv")
_ACTION_WORDS = ("pay", "payment", "edit", "update", "change", "buy", "book", "end",
                 "close", "hide", "sign", "accept", "anlegen", "order",
                 "agree", "bestaetige", "bestaetigt", "bestätige", "bestätigt", "genehmige",
                 "genehmigt")

# The most activities one list may hold.
MAX_ACTIVITIES = 400
LOAD_MS = 30000
# How long a page is given to ask for its own list and have it answered, and
# how long one that does not look like a contract's is given to become one.
ANSWER_MS = 15000
OTHER_PAGE_MS = 5000
# How long a page is given to draw its activities or its documents, to be
# looked at for a control that brings more of them.
DRAWN_MS = 2000
# The longest one look at a page may take, for a page that stopped answering.
LOOK_MS = 5000
STEP_MS = 250
# A pause between two contracts.
PAUSE_MS = 1000
# A document's address read longer ago than this is read again first.
FRESH_SECONDS = 240

PDF_TYPES = ("application/pdf", "application/x-pdf")

# One document this run's list holds, with its address, contract, time read
# and the identity used to match it when the contract is read again.
_Row = namedtuple("_Row", "address contract read_at identity", defaults=("",))

# This run's documents by id, or None when no list was read in this run.
_ROWS: Optional[dict] = None
# The link and activity date for each route read in this run, by contract.
_CONTRACTS: dict = {}
# Every document address each contract's rows gave in this run, by the
# contract, those of the rows that were not taken too.
_ADDRESSES: dict = {}
# Documents refused one after another, each right after its list was read
# again, with none taken between. At this many the run stops.
REFUSED_IN_A_ROW = 3
_refused_in_a_row = 0
# Counts and fixed words about the last read, for Diagnose and a failure
# file. Never a word of CHECK24's pages.
_facts: dict = {}


def reset() -> None:
    """Everything this file keeps of an earlier read, forgotten, as in a
    fresh process. A run starts from it, and so does each test."""
    global _ROWS, _refused_in_a_row
    _ROWS, _refused_in_a_row = None, 0
    _CONTRACTS.clear()
    _ADDRESSES.clear()
    _facts.clear()


def _count(part: str, word: str, n: int = 1) -> None:
    box = _facts.setdefault(part, {})
    box[word] = box.get(word, 0) + n


def _stop(message: str, guard: str) -> ListStopped:
    return ListStopped(message, guard=guard)


def _halt(message: str, guard: str) -> DownloadStopped:
    return DownloadStopped(message, guard=guard)


def facts() -> dict:
    """What the last read and the downloads since came to, as counts and
    this file's own words, for a failure file or Diagnose."""
    return {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in _facts.items()}


def list_is_whole() -> bool:
    """Whether the last read of the list passed over nothing."""
    return _ROWS is not None and not _facts.get("not_whole")


def passed_over() -> dict:
    """How many activities and documents the last read left, by what a
    person is told of them."""
    skipped = _facts.get("skipped", {})
    rows = _facts.get("rows", {})
    return {"activities": sum(skipped.values()),
            "no_list": skipped.get("no_documents_asked", 0) + skipped.get("another_page", 0),
            "sign_in": sum(skipped.get(k, 0) for k in _SIGN_IN + ("password_field",)),
            "after_code": skipped.get("not_opened_after_code", 0)
            + skipped.get("code_requested", 0),
            "alike": rows.get("same_rows", 0) + rows.get("address_shared", 0),
            "documents": sum(rows.get(k, 0) for k in _ROWS_LEFT)}


# Why an activity was passed over that says the sign-in is at fault.
_SIGN_IN = ("sign_in_page", "sent_to_a_sign_in", "documents_refused")
# The counts of a contract's rows that were not taken.
_ROWS_LEFT = ("not_readable", "no_name", "address_not_known", "no_date", "same_rows",
              "address_shared")


def _netloc(url: str) -> str:
    try:
        return (urlsplit(url or "").netloc or "").lower()
    except ValueError:
        return ""


def _path(url: str) -> str:
    try:
        return urlsplit(url or "").path
    except ValueError:
        return ""


def _action_in(url: str):
    """Where an address holds a word of an action and which entry of this
    file's lists it is, as (where, list, entry counted from 1), or None for no
    word. One that cannot be read is ("not readable", "no list", 0). Only
    this file's own words come out, never a word of the address, and they
    are spelled with a space between, which is how a failure file keeps a
    word of ours."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return "not readable", "no list", 0
    fields = [("path", parts.path)]
    for pair in parts.query.split("&"):
        name, _, value = pair.partition("=")
        fields += [("query name", name), ("query value", value)]
    fields.append(("fragment", parts.fragment))
    for where, text in fields:
        text = unquote(text)
        # changeTariff is two words, as change-tariff is.
        text = re.sub(r"(?<=[a-zäöüß])(?=[A-ZÄÖÜ])", " ", text)
        for word in re.split(r"[^0-9A-Za-zÄÖÜäöüß]+", text):
            word = word.lower()
            if word in _ACTION_WORDS:
                return where, "whole words", _ACTION_WORDS.index(word) + 1
            for index, part in enumerate(_ACTION_PARTS):
                if part in word:
                    return where, "in a word", index + 1
    return None


def names_an_action(url: str) -> bool:
    """Whether an address holds a word of an action, in its path, its query
    or its fragment. One that cannot be read does."""
    return _action_in(url) is not None


def _refused_load(url: str, method: str = "GET", asked: str = "") -> str:
    """Why a page load is not let go, in this file's own words, or "". Only
    two kinds of page are, the activities and a contract's, each of a known
    shape, and while the contract `asked` is opened no other
    contract's. Anything else is refused, whatever its words are."""
    if not is_safe_url(url):
        # CHECK24's sign-in may be on another site than check24.de.
        return "sent_to_a_sign_in" if sign_in_address(url) else "left_check24"
    if (method or "GET").upper() != "GET":
        return "not_a_plain_load"
    if names_an_action(url):
        return "names_an_action"
    if url == ACTIVITIES_URL:
        return ""
    contract = contract_of(url)
    if not contract or not _query_known(url) or "#" in url:
        return "sent_to_a_sign_in" if sign_in_address(url) else "another_address"
    # Only an activity link can ask for one of the newer forms.
    if not asked and not CONTRACT_PATH_RE.fullmatch(_path(url)):
        return "another_address"
    if asked and not _same_route(contract, asked):
        return "another_contract"
    return ""


def _query_known(url: str) -> bool:
    """Whether a contract's query fits its route, with each name at most once."""
    try:
        parts = urlsplit(url)
        query = parts.query
        if TRAVEL_REDIRECT_PATH_RE.fullmatch(parts.path):
            return bool(re.fullmatch(r"[A-Za-z]{7}=[0-9]", query))
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True) if query else []
    except ValueError:
        return False
    forms = [next((i for i, form in enumerate(QUERY_NAMES) if form.fullmatch(name)), None)
             if QUERY_VALUE_RE.fullmatch(value) else None for name, value in pairs]
    return None not in forms and len(set(forms)) == len(forms)


def contract_of(url: str) -> str:
    """The contract a page address is of, as its host and path without the
    slash a travel address may end in, or "" for an address that is not a
    contract's page."""
    if not is_safe_url(url):
        return ""
    host, path = _netloc(url), _path(url)
    recorded_host = CONTRACT_HOST_RE.fullmatch(host)
    if recorded_host and CONTRACT_PATH_RE.fullmatch(path):
        return host + path
    if "#" in url or sign_in_address(url):
        return ""
    if recorded_host and TRAVEL_REDIRECT_PATH_RE.fullmatch(path) and _query_known(url):
        return host + path.removesuffix("/")
    if "?" in url:
        return ""
    if ((recorded_host and TRAVEL_PATH_RE.fullmatch(path))
            or (ENERGY_HOST_RE.fullmatch(host) and ENERGY_PATH_RE.fullmatch(path))):
        return host + path.removesuffix("/")
    return ""


def _id_of(contract: str) -> str:
    energy = ENERGY_PATH_RE.fullmatch(_path("https://" + contract))
    return energy[1] if energy else contract.rsplit("/", 1)[-1]


def _route_of(contract: str) -> str:
    """The route the tab may load. The short form can change its two-letter prefix."""
    host, _, path = contract.partition("/")
    recorded = CONTRACT_PATH_RE.fullmatch("/" + path)
    return host + "/" + recorded[1] if recorded else contract


def _same_route(contract: str, asked: str) -> bool:
    """The requested route, including its travel redirect on the same host."""
    host, _, path = contract.partition("/")
    if TRAVEL_REDIRECT_PATH_RE.fullmatch("/" + path):
        asked_host, _, asked_path = asked.partition("/")
        return (host == asked_host and bool(TRAVEL_PATH_RE.fullmatch("/" + asked_path))
                and path == asked_path.partition("/")[2])
    return _route_of(contract) == asked


def _key_of(contract: str) -> str:
    """The contract key shared by short and deep travel links with the same host and id."""
    host, _, path = contract.partition("/")
    travel = TRAVEL_PATH_RE.fullmatch("/" + path) or TRAVEL_REDIRECT_PATH_RE.fullmatch("/" + path)
    return host + "/" + travel[1] if travel else _route_of(contract)


def address_shape(url: str) -> dict:
    """What an address looks like, as counts and this file's own words, so a
    failure file shows how another product's pages are addressed and holds
    nothing of the address itself."""
    try:
        parts = urlsplit(url or "")
        host = (parts.hostname or "").split(".")
        pairs = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return {"address_readable": False}
    path = [unquote(p) for p in parts.path.split("/") if p]
    found = _action_in(url)
    # Which of the recorded forms an address has, as yes or no, and which
    # path part, counting from 1, looks like a contract's id (0 for none), so
    # a failure file says which form a page lacks. A file keeps no number
    # below nought, and an entry of a list is counted from 1 for the same
    # reason. They are one record of their own, since a file keeps only the
    # first 20 fields of a record and a skipped link can reach that limit.
    forms = {"host_form": bool(CONTRACT_HOST_RE.fullmatch(parts.netloc.lower())),
             "path_form": bool(CONTRACT_PATH_RE.fullmatch(parts.path)),
             "query_form": _query_known(url),
             "id_at": next((i for i, p in enumerate(path, 1) if CONTRACT_ID_RE.fullmatch(p)), 0),
             "path_ends_with_separator": parts.path.endswith("/")}
    if pairs:
        forms["query_names_letters"] = all(re.fullmatch(r"[A-Za-z]+", n) for n, _ in pairs)
    if found:
        forms.update(action_in=found[0], action_list=found[1], action_entry=found[2])
    shape = {"on_site": is_safe_url(url), "host_labels": len(host),
             "host_length": len(host[0]), "path_fields": len(path),
             "path_length": [len(p) for p in path[:8]],
             "path_holds": [_holds(p) for p in path[:8]],
             "query_fields": len(pairs), "query_length": [len(n) for n, _ in pairs[:8]],
             "with_fragment": bool(parts.fragment), "names_an_action": found is not None,
             "forms": forms}
    if shape["on_site"] and len(host) == 4 and len(host[0]) in (4, 13):
        forms.update(energy_host_form=bool(ENERGY_HOST_RE.fullmatch(parts.netloc.lower())),
                     energy_path_form=bool(ENERGY_PATH_RE.fullmatch(parts.path)))
    if pairs and shape["on_site"] and not forms["query_form"] and not found:
        # A refused query may hold the contract's id. Keep only the shape
        # of its values in the same order as the lengths of the names.
        values = [value for _, value in pairs[:8]]
        shape["query_value_length"] = [len(value) for value in values]
        shape["query_value_holds"] = [_holds(value) if value else "empty" for value in values]
    return shape


def _holds(part: str) -> str:
    if re.fullmatch(r"[0-9]+", part):
        return "numbers"
    if re.fullmatch(r"[^\W\d_]+", part):
        return "letters"
    return "both" if re.fullmatch(r"[0-9A-Za-z]+", part) else "other"


def document_address(raw, contract: str) -> str:
    """The address one row gives for its PDF, checked, or "" with why counted.
    https, the contract page's own host exactly, the recorded path, and no
    query or fragment."""
    if not isinstance(raw, str) or not raw.strip():
        _count("addresses", "missing")
        return ""
    address = _join("https://" + contract, raw.strip())
    if not is_safe_url(address):
        _count("addresses", "not_check24")
        return ""
    if _netloc(address) != contract.split("/", 1)[0]:
        _count("addresses", "another_host")
        return ""
    shaped = DOCUMENT_PATH_RE.fullmatch(_path(address))
    if not shaped:
        _count("addresses", "another_path")
        return ""
    if "?" in address or "#" in address:
        _count("addresses", "with_a_query")
        return ""
    # An id and a signature of the recorded lengths are opaque, and letters
    # in them are no word. Parts of any other length are read with the route.
    opaque = len(shaped["pdf"]) == 64 and len(shaped["sign"]) == 32
    if names_an_action(address[:address.index("/document/")] if opaque else address):
        _count("addresses", "names_an_action")
        return ""
    return address


# ---------------------------------------------------------------------------
# The tab of the run's own that pages are opened in.
# ---------------------------------------------------------------------------
class _Guard:
    """Holds each page load of one tab of the run's own until its address is
    checked.

    The browser asks this before every page load of the tab, the first, each
    redirect's next step, and any the page starts itself, and one that
    _refused_load names is ended there, before it is asked for. Frames inside
    the page and its background calls are the page's own and are not held."""

    def __init__(self, tab):
        # Why each load was refused and its address, and the contract the
        # tab is being opened at.
        self.refused, self.asked = [], ""
        self._session = tab.context.new_cdp_session(tab)
        self._session.on("Fetch.requestPaused", self._held)
        self.find_main()
        # A service worker can load a page without its request being held here.
        self._session.send("Network.enable")
        self._session.send("Network.setBypassServiceWorker", {"bypass": True})
        self._session.send("Fetch.enable", {"patterns": [
            {"urlPattern": "*", "resourceType": "Document", "requestStage": "Request"}]})

    def find_main(self) -> None:
        self._main = self._session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]

    def _held(self, event) -> None:
        held = {"requestId": event["requestId"]}
        why, url = "", ""
        if event.get("frameId") == self._main:
            request = event.get("request") or {}
            url = (request.get("url") or "") + (request.get("urlFragment") or "")
            why = _refused_load(url, request.get("method") or "GET", self.asked)
        try:
            if why:
                self.refused.append((why, url))
                self._session.send("Fetch.failRequest", {**held, "errorReason": "Aborted"})
            else:
                self._session.send("Fetch.continueRequest", held)
        except Exception:
            # Not let go, so the load never ends and the page is passed over.
            log.info("a held page load could not be let go")

    def stop_loading(self) -> None:
        # A page still loading is ended while it is held.
        self._session.send("Page.stopLoading")

    def let_go(self) -> None:
        self._session.detach()      # which ends the holding as well


# The guard of each tab the run keeps open, held for as long as the tab is,
# so a page left open in it cannot send it on unchecked either.
_KEPT = weakref.WeakKeyDictionary()


def leave_tab(tab, guard=None) -> None:
    """A tab of the run's own closed, each load of it still checked until it
    is gone. One that cannot be closed, the window's only tab say, is put on
    a blank page, so it holds nothing that could send it on, and stays
    checked for as long as the run is attached."""
    guard = guard or _KEPT.get(tab)
    if not close_tab(tab):
        if guard is not None:
            _KEPT[tab] = guard
        try:
            tab.goto("about:blank", timeout=LOOK_MS)
        except Exception as e:
            log.info("a tab left open could not be put on a blank page (%s)", type(e).__name__)
        return
    if guard is not None:
        try:
            guard.let_go()
        except Exception:
            pass                    # it went with the tab


class _Tab:
    """A tab of this run's own, whose page loads are each checked (_Guard),
    and whose pages' own answers are heard. The person's own tabs are never
    loaded."""

    def __init__(self, page):
        self._page = page
        self.tab, self.guard, self.opened = None, None, False
        self._made, self._slow = False, False
        self._asked, self._answers, self._finished = [], [], []

    def __enter__(self):
        if tabs.is_own(self._page):
            self.tab = self._page
        else:
            self.tab = tabs.new_tab(self._page.context, background=True)
            self._made = True
        try:
            self.guard = None if self._made else _KEPT.get(self.tab)
            if self.guard is None:
                self.guard = _Guard(self.tab)
                if not self._made:
                    _KEPT[self.tab] = self.guard
            self.tab.on("request", self._began)
            self.tab.on("response", self._heard)
            self.tab.on("requestfinished", self._done)
        except Exception:
            self.__exit__()
            raise _stop("A tab for CHECK24's pages could not be guarded, so nothing was "
                        "opened in it.", "tab_not_checked") from None
        return self

    def __exit__(self, *exc):
        for name, handler in (("request", self._began), ("response", self._heard),
                              ("requestfinished", self._done)):
            try:
                self.tab.remove_listener(name, handler)
            except Exception:
                pass
        if self._made:
            if self.tab is not None:
                leave_tab(self.tab, self.guard)
            return False
        try:
            self.guard.stop_loading()
        except Exception:
            pass
        return False

    @property
    def refused(self) -> str:
        """Why the first load refused since the last open was, or ""."""
        return self.guard.refused[0][0] if self.guard.refused else ""

    def _began(self, request) -> None:
        self._asked.append(request)
        del self._asked[:-800]

    def _heard(self, response) -> None:
        try:
            if (response.status == 429 and response.request.is_navigation_request()
                    and response.frame.parent_frame is None):
                self._slow = True
            if response.request.method.upper() == "GET" and is_safe_url(response.url or ""):
                self._answers.append(response)
                del self._answers[:-400]
        except Exception:
            pass

    def _done(self, request) -> None:
        self._finished.append(request)
        del self._finished[:-800]

    def url(self) -> str:
        try:
            return self.tab.url or ""
        except Exception:
            return ""

    def stop_if_slow(self) -> None:
        """The stop for a page that was itself answered with a 429."""
        if self._slow:
            raise _stop("CHECK24 asked PaperPull to slow down. Run again later.", "rate_limit")

    def address(self) -> str:
        """Where the tab is, or was refused to go."""
        return self.guard.refused[0][1] if self.guard.refused else self.url()

    def open(self, address: str) -> str:
        """Open one address. "" once the page is there, or why it is not."""
        self.opened = False
        del self.guard.refused[:], self._asked[:], self._answers[:], self._finished[:]
        self.guard.asked = _route_of(contract_of(address))
        why = _refused_load(address, asked=self.guard.asked)
        if why:
            return why
        try:
            # The page before is left first, so nothing it still asks for can
            # be taken for an answer to this one.
            self.tab.goto("about:blank", timeout=LOAD_MS)
        except Exception:
            return "load_failed"
        del self.guard.refused[:], self._asked[:], self._answers[:], self._finished[:]
        self.opened = True
        try:
            self.guard.find_main()
            self.tab.goto(address, wait_until="domcontentloaded", timeout=LOAD_MS)
        except Exception as e:
            # A page that sends the tab on at once ends the first load with an
            # error too, so where the tab is says whether it is there.
            log.info("a page load ended early (%s)", type(e).__name__)
        self.stop_if_slow()
        if self.refused:
            return self.refused
        return "" if is_safe_url(self.url()) else "load_failed"

    def answers(self, wanted) -> list:
        """The finished answers whose address `wanted` takes."""
        return [a for a in self._answers if wanted(a.url or "")
                and any(r is a.request or r == a.request for r in self._finished)]

    def unfinished(self, wanted) -> bool:
        """Whether the page asked for something `wanted` takes whose answer
        has not come whole."""
        return any(q.method.upper() == "GET" and wanted(q.url or "")
                   and not any(r is q or r == q for r in self._finished) for q in self._asked)

    def wait_for(self, wanted, ms: int = 0) -> list:
        """The answers `wanted` takes, waited for, then a moment more for a
        second one. `wanted` is asked anew each time, since the tab may still
        be sent on. A tab on a page that is no contract's is given less time."""
        for step in range((ms or ANSWER_MS) // STEP_MS):
            self.stop_if_slow()
            if self.refused:
                return []
            if self.answers(wanted):
                self.tab.wait_for_timeout(2 * STEP_MS)
                return self.answers(wanted)
            if ms == 0 and step * STEP_MS >= OTHER_PAGE_MS and not contract_of(self.url()):
                return []
            self.tab.wait_for_timeout(STEP_MS)
        return []

    def json_answers(self) -> int:
        """How many of the page's own answers were JSON, a count only."""
        return sum(1 for a in self._answers if _kind(a) == "json")

    def document_answers(self) -> int:
        """How many of the page's own calls have a document's word in their
        path, a count only."""
        return sum(1 for a in self._answers if re.search(
            r"dokument|document|unterlagen|postfach|rechnung|invoice", _path(a.url or ""), re.I))


def _kind(response) -> str:
    """The kind of an answer, in this file's own words."""
    try:
        kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    except Exception:
        return "unreadable"
    if kind in PDF_TYPES:
        return "pdf"
    if "json" in kind:
        return "json"
    if kind in ("text/html", "application/xhtml+xml"):
        return "page"
    if not kind or kind in ("application/octet-stream", "binary/octet-stream",
                            "application/force-download", "application/download"):
        return "generic"
    return "other"


def _shows_sign_in(tab: "_Tab") -> bool:
    """Whether the run's tab is on a sign-in page, asked only once it did not
    bring what it was opened for."""
    return sign_in_address(tab.url()) or looks_signed_out(tab.tab)


# ---------------------------------------------------------------------------
# The activities, and each one's documents.
# ---------------------------------------------------------------------------
def _is_activities_call(url: str) -> bool:
    return (is_safe_url(url) and _netloc(url) == _netloc(ACTIVITIES_URL)
            and bool(ACTIVITIES_API_RE.fullmatch(_path(url))))


def _read_activities(tab: "_Tab") -> list:
    """The activities the Kundenbereich's own page asks for, or a stop."""
    why = tab.open(ACTIVITIES_URL)
    answers = [] if why else tab.wait_for(_is_activities_call, ANSWER_MS)
    why = why or tab.refused
    if why in ("sent_to_a_sign_in", "left_check24"):
        raise SessionExpired("CHECK24 sent its list of activities to another site, most likely "
                             "its sign-in. Sign in again in the window and run again.",
                             guard="activities_sent_elsewhere")
    if why:
        _count("opened", why)
        _facts["activities_page"] = address_shape(tab.address())
        raise _stop("CHECK24's list of activities did not open. If the window asks for a sign-in, "
                    "sign in again and run again.", "activities_did_not_open")
    if not answers:
        if _title(tab.tab) is None:
            raise _stop("CHECK24's page of activities stopped answering. Run again later.",
                        "page_not_readable")
        if detect_security_challenge(tab.tab):
            raise _stop("CHECK24 asks for a code or a check. Answer it yourself in the window, "
                        "then run again.", "challenge_shown")
        if _shows_sign_in(tab):
            raise SessionExpired("CHECK24 shows its sign-in page. Sign in again in the window "
                                 "and run again.", guard="activities_sign_in")
        _facts["activities_page"] = {"json_answers": tab.json_answers()}
        raise _stop("CHECK24's page of activities asked for no list this app knows.",
                    "activities_not_answered")
    if any(answer.status == 429 for answer in answers):
        raise _stop("CHECK24 asked PaperPull to slow down. Run again later.", "rate_limit")
    why, body = _activities_in(answers[-1])
    if why == "activities_refused":
        raise SessionExpired("CHECK24 refused its list of activities. Sign in again in the "
                             "window and run again.", guard=why)
    if why:
        raise _stop({
            "activities_not_a_list": "CHECK24's list of activities was not answered with a list.",
            "activities_unreadable": "CHECK24's list of activities could not be read.",
            "activities_shape_not_known":
                "CHECK24's list of activities has no shape this app reads."}[why], why)
    found = body["activities"]
    _count("activities", "listed", len(found))
    if len(found) > MAX_ACTIVITIES:
        raise _stop("CHECK24 lists more activities than this app reads.", "too_many_activities")
    return found


def _activities_in(answer) -> tuple:
    """One answer of the activities, as (why it is none, what it holds)."""
    if answer.status in (401, 403):
        return "activities_refused", {}
    if answer.status != 200 or _kind(answer) != "json":
        return "activities_not_a_list", {}
    try:
        body = intake.json_of(answer)
    except Exception:
        return "activities_unreadable", {}
    if not isinstance(body, dict) or not isinstance(body.get("activities"), list):
        return "activities_shape_not_known", {}
    return "", body


def _weigh_activities(tab: "_Tab", found: list) -> None:
    """Whether `found` is every activity there is, counted when it may not
    be. The page is looked at for a control that brings more of them, and
    every answer it had is weighed, not the one that was read alone."""
    paths = "|".join(form.pattern for form in (CONTRACT_PATH_RE, TRAVEL_PATH_RE, ENERGY_PATH_RE))
    drawn = _drawn(tab, "^(?:%s)$" % paths, next_anywhere=True)
    if drawn in ("paging", "not_readable"):
        _count("activities", "with_a_paging_control" if drawn == "paging" else "page_not_readable")
        _count("not_whole", "activities")
    answers = tab.answers(_is_activities_call)
    if any(answer.status == 429 for answer in answers):
        raise _stop("CHECK24 asked PaperPull to slow down. Run again later.", "rate_limit")
    if tab.unfinished(_is_activities_call):
        _count("activities", "still_answering")
        _count("not_whole", "activities")
    if drawn == "not_readable":
        return                      # nor are its answers asked of it again
    for answer in answers:
        if urlsplit(answer.url or "").query:
            _count("activities", "asked_with_a_query")
            _count("not_whole", "activities")
        _, body = _activities_in(answer)
        if _told(body.get("activities")) != _told(found):
            _count("activities", "answered_twice")
            _count("not_whole", "activities")
        # Beside them the recording shows one more list, of a key and a label
        # each, the page's own filter by its look. Its name is not known. Any
        # other part may be a count or a next page, so the list is not called
        # whole with one.
        for key, value in body.items():
            if key != "activities" and not (isinstance(value, list) and all(
                    isinstance(v, dict) and set(v) <= {"key", "label"} for v in value)):
                _count("activities", "fields_not_known")
                _count("not_whole", "activities")


def _told(activities) -> Optional[list]:
    """Which activities a list holds, by each one's id and link, without the
    link's query, since that carries an id of the session."""
    if not isinstance(activities, list):
        return None
    return sorted(repr((a.get("id"), _link_of(a).split("?")[0])) if isinstance(a, dict)
                  else repr(a) for a in activities)


# A product's kind for a failure file, in this file's own words and never
# CHECK24's, by what its key, group or label holds.
_PRODUCTS = (
    ("insurance", r"versicherung|insurance|haftpflicht|hausrat|rechtsschutz|\bkfz|krankenkasse"),
    ("energy", r"strom|\bgas|energ|power|oekostrom|heiz"),
    ("mobile", r"handy|mobil|\bsim\b|phone"),
    ("internet", r"internet|\bdsl|kabel|glasfaser|broadband"),
    ("loan", r"kredit|loan|finanz|\bbau"),
    ("bank", r"konto|\bbank|karte|tagesgeld|festgeld|depot"),
    ("travel", r"reise|flug|hotel|urlaub|mietwagen|travel|flight|ferien"),
    ("purchase", r"shopping|\bshop|kauf|bestell|produkt"),
)


def _product(activity: dict) -> str:
    product = activity.get("product")
    text = " ".join(str(product.get(k) or "") for k in ("key", "productGroupKey", "label")) \
        if isinstance(product, dict) else str(product or "")
    for word, pattern in _PRODUCTS:
        if re.search(pattern, text, re.I):
            return word
    return "other"


def _link_of(activity: dict) -> str:
    """The address of an activity's own page, resolved and not yet checked,
    or ""."""
    link = activity.get("link")
    link = link.get("link") if isinstance(link, dict) else link
    if not isinstance(link, str) or not link.strip():
        return ""
    return _join(ACTIVITIES_URL, link.strip())


_ISO_RE = re.compile(r"\s*(\d{4})-(\d{2})-(\d{2})(?!\d)")
_GERMAN_RE = re.compile(r"\s*(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")


def _day(value) -> str:
    """The day a date of CHECK24's begins with, or "". The two ways of
    writing one that are read are counted by the caller's own words."""
    if not isinstance(value, str):
        return ""
    found = _ISO_RE.match(value)
    if found:
        return checked("-".join(found.groups()), "")
    found = _GERMAN_RE.match(value)
    if found:
        day, month, year = found.groups()
        return checked("%s-%02d-%02d" % (year, int(month), int(day)), "")
    return ""


def _line(value, most: int = 200) -> str:
    return re.sub(r"\s+", " ", value).strip()[:most] if isinstance(value, str) else ""


def _account(activity: dict, contract: str) -> str:
    """The name a contract's documents are filed under, its product's label
    and the last four of its id, so two contracts of one product stay apart."""
    product = activity.get("product")
    label = _line(product.get("label"), 40) if isinstance(product, dict) else ""
    return "%s %s" % (label or "Vertrag", _id_of(contract)[-4:].upper())


def _document_id(contract: str, row: dict) -> str:
    """The hash of a document's contract id and row fields other than its address."""
    told = [_key_of(contract)] + [str(row.get(k) if row.get(k) is not None else "")
                         for k in ROW_KEYS if k != "download_url"]
    return hashlib.sha256("\x1f".join(told).encode("utf-8")).hexdigest()[:32]


def _rows_of(body, contract: str, activity: dict) -> Optional[list]:
    """The documents of one contract's answer, or None when the answer is not
    the known kind. Each gives the id, address, listed document and fields
    to compare when descriptions differ. A row that cannot be taken still
    gives its address, since another row with that address could be its PDF."""
    if not isinstance(body, dict) or body.get("success") is not True or not isinstance(
            body.get("data"), list):
        return None
    if set(body) - {"success", "data"}:
        # A part this app does not know may be a next page.
        _count("contracts", "with_fields_not_known")
        _count("not_whole", "contracts")
    out = []
    for row in body["data"]:
        _count("rows", "listed")
        if not isinstance(row, dict) or "download_url" not in row:
            _count("rows", "not_readable")
            continue
        address = document_address(row.get("download_url"), contract)
        if not address:
            _count("rows", "address_not_known")
            continue
        title = _line(row.get("name")) or _line(row.get("description"))
        if not title:
            _count("rows", "no_name")
            out.append(("", address, None, ()))
            continue
        date = _day(row.get("datetime_changed"))
        _count("dates", "from_the_document" if date else "document_date_not_read")
        if not date:
            date = _day(activity.get("date"))
            _count("dates", "from_the_activity" if date else "activity_date_not_read")
        if not date:
            _count("rows", "no_date")
            out.append(("", address, None, ()))
            continue
        details = tuple(str(row[k]) if row.get(k) is not None else ""
                        for k in ("type", "name", "datetime_changed"))
        out.append((_document_id(contract, row), address, {
            "title": title, "date": date, "category": "", "account": _account(activity, contract),
            "hints": [_line(row.get("description")), _line(row.get("type"))]}, details))
    return out


def _read_contract(tab: "_Tab", activity: dict, link: str) -> tuple:
    """One activity's page opened and its documents read, as (why it was
    passed over, its contract as _key_of has it, its rows). `why` is "" when
    it was read."""
    asked = _route_of(contract_of(link))
    why = tab.open(link)
    if why:
        return why, "", []

    def wanted(url):
        # The answer to the page's own address with /documents on its end.
        here = contract_of(tab.url())
        return (_same_route(here, asked) and is_safe_url(url)
                and _netloc(url) + _path(url) == here + "/documents")
    answers = tab.wait_for(wanted)
    if tab.refused:
        return tab.refused, "", []
    contract = contract_of(tab.url())
    if contract and not _same_route(contract, asked):
        # A page can change its own address without a load.
        return "another_contract", "", []
    if not answers:
        if _title(tab.tab) is None:
            return "page_not_readable", "", []
        if detect_security_challenge(tab.tab):
            return "code_requested", "", []
        if sign_in_address(tab.url()):
            return "sign_in_page", "", []
        if contract:
            return "no_documents_asked", "", []
        # A page may keep a sign-in form out of sight, so this is its own word
        # and proves no sign-out.
        return ("password_field" if looks_signed_out(tab.tab) else "another_page"), "", []
    read = [(answer,) + _documents_in(answer) for answer in answers]
    # More documents may wait behind a control, or behind a question that
    # names a page of them, and then these rows are not all.
    drawn = _drawn(tab, "/document/", next_anywhere=True)
    if tab.refused:
        return tab.refused, "", []
    if not contract or contract_of(tab.url()) != contract:
        return "page_moved", "", []
    # A page can change its own address to an action's without a load.
    if names_an_action(tab.url()):
        return "names_an_action", "", []
    # A page that asks for a code is not read, though its list was answered.
    if detect_security_challenge(tab.tab):
        return "code_requested", "", []
    if drawn in ("paging", "not_readable"):
        _count("contracts", "with_a_paging_control" if drawn == "paging" else "page_not_readable")
        _count("not_whole", "contracts")
    if drawn != "not_readable":
        # One more may have come while the page was looked at.
        read += [(answer,) + _documents_in(answer) for answer in tab.answers(wanted)
                 if not any(answer is earlier for earlier, _, _ in read)]
    why, body = read[-1][1:]
    if why:
        return why, "", []
    rows = _rows_of(body, contract, activity)
    if rows is None:
        return "documents_shape_not_known", "", []
    # Every answer is weighed, not the one that was read alone. Only the
    # addresses may differ from one to the next.
    if any(_told_rows(other) != _told_rows(body) for _, _, other in read):
        _count("contracts", "answered_twice")
        _count("not_whole", "contracts")
    if tab.unfinished(wanted):
        _count("contracts", "still_answering")
        _count("not_whole", "contracts")
    if any(urlsplit(answer.url or "").query for answer, _, _ in read):
        _count("contracts", "asked_with_a_query")
        _count("not_whole", "contracts")
    return "", _key_of(contract), rows


def _documents_in(answer) -> tuple:
    """One answer of a contract's documents, as (why it is none, its body),
    or the stop for one that asks to slow down."""
    if answer.status == 429:
        raise _stop("CHECK24 asked PaperPull to slow down. Run again later.", "rate_limit")
    if answer.status in (401, 403):
        return "documents_refused", None
    if answer.status != 200:
        return "documents_not_answered", None
    if _kind(answer) != "json":
        return "documents_not_json", None
    try:
        return "", intake.json_of(answer)
    except Exception:
        return "documents_unreadable", None


def _told_rows(body):
    """What an answer says but for the addresses, to be held against what
    another one says. The order of its rows is no difference."""
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return body
    rows = sorted(json.dumps(dict(row, download_url="") if isinstance(row, dict) else row,
                             sort_keys=True) for row in body["data"])
    return dict(body, data=rows)


# What a page shows beside its rows, the links whose path the pattern takes,
# "paging" for a control that brings more of them, "rows" for their links, or
# "nothing". Words that say it alone count anywhere on the page. One that
# only says more, or a number, counts beside the rows' own links. Next
# counts anywhere on either list. No word of the page leaves this.
_DRAWN_JS = r"""([pattern, nextAnywhere]) => {
  const all = [];
  const walk = (root) => { for (const e of root.querySelectorAll('*')) {
    all.push(e); if (e.shadowRoot) walk(e.shadowRoot); } };
  walk(document);
  const up = (e) => e.parentElement || (e.getRootNode().host || null);
  const chain = (e) => { const out = []; while (e) { out.push(e); e = up(e); } return out; };
  const shown = (e) => e.getClientRects().length > 0;
  const strong = new RegExp("(^|\\s)((mehr|weitere|alle|ältere)\\s+(\\d+\\s+)?((dokumente|unterlagen|"
    + "rechnungen|einträge|ergebnisse|dateien|aktivitäten|verträge)\\s+)?(laden|anzeigen|ansehen)|(load|show|view)\\s+"
    + "(more|all)|(nächste|vorherige|next|previous)\\s+(seite|page)|(seite|page)\\s+\\d+)", "i");
  // These are a control's whole words, with a count after them or not.
  const whole = new RegExp("^(weitere|((weitere|mehr|ältere|more)\\s+(\\d+\\s+)?(dokumente|"
    + "unterlagen|rechnungen|einträge|ergebnisse|dateien|aktivitäten|documents|files|results)))"
    + "\\s*(\\(?\\d+\\)?)?$", "i");
  const weak = /^(weiter|mehr|nächste|next|more|›|»|>|→|\d{1,3})$/i;
  const alone = /^(nächste|next)$/i;
  const row = new RegExp(pattern);
  const links = all.filter((e) => e.matches('a[href]') && row.test(String(e.pathname || '')));
  let beside = null;
  if (links.length) {
    const others = links.slice(1).map((e) => new Set(chain(e)));
    beside = chain(links[0]).slice(1).find((e) => others.every((o) => o.has(e))) || null;
    for (let i = 0; beside && i < 2; i++) {
      const above = up(beside);
      if (above && above !== document.body && above !== document.documentElement) beside = above;
    }
  }
  for (const e of all) {
    if (!e.matches('a, button, [role=button], [role=link], [onclick]') ||
        e.matches(':disabled') || e.getAttribute('aria-disabled') === 'true' || !shown(e)) continue;
    const words = [e.innerText || '', e.getAttribute('aria-label') || '', e.title || '']
      .map((w) => w.replace(/\s+/g, ' ').trim());
    if (words.some((w) => strong.test(w) || whole.test(w))) return 'paging';
    const over = chain(e);
    if (over.some((o) => o.matches('[rel~=next], [class*="pagin" i], [aria-label*="pagin" i]')))
      return 'paging';
    if (beside && over.includes(beside) && words.some((w) => weak.test(w))) return 'paging';
    if ((nextAnywhere || !links.length) && words.some((w) => alone.test(w))) return 'paging';
  }
  return links.length ? 'rows' : 'nothing';
}"""


def _drawn(tab: "_Tab", pattern: str, *, next_anywhere: bool = False) -> str:
    """What the page shows beside the rows whose links' path `pattern` takes,
    looked at until it has drawn them, and "not_readable" when the page
    cannot be looked at, or does not answer in time."""
    for _ in range(max(1, DRAWN_MS // STEP_MS)):
        try:
            # Its time covers the script itself, as evaluate's does not
            # (recorder._run_in). What it gives is never empty.
            got = tab.tab.wait_for_function(_DRAWN_JS, arg=[pattern, next_anywhere],
                                            timeout=LOOK_MS, polling=100).json_value()
        except Exception:
            return "not_readable"
        if got != "nothing":
            return got
        tab.tab.wait_for_timeout(STEP_MS)
    return "nothing"


def _note_skipped(tab: "_Tab", activity, why: str, link: str = "", read: bool = False) -> None:
    """Why one activity was passed over, for the failure file, as this
    file's own words and counts, enough to tell what its page was and how it
    is addressed. Those that read the same are one note, counted. `read` is
    for one whose link was handed to the tab just now."""
    _count("skipped", why)
    _count("not_whole", "activities")
    note = {"product": _product(activity) if isinstance(activity, dict) else "other",
            # A failure file keeps words with a space between and no other.
            "why": why.replace("_", " ")}
    opened = read and tab.opened
    if link:
        note.update(address_shape(tab.address() if opened else link))
    if opened:
        note.update(json_answers=tab.json_answers(), document_answers=tab.document_answers(),
                    page_known=bool(contract_of(tab.url())))
    each = _facts.setdefault("each_skipped", [])
    # Links of one shape are one entry, as they were before the forms were
    # told. The forms of the first are kept, and the others whose forms
    # differ are counted, so a later kind of skip still has its own entry.
    forms = note.pop("forms", None)
    for earlier in each:
        if {k: v for k, v in earlier.items()
            if k not in ("times", "forms", "other_forms")} == note:
            earlier["times"] += 1
            if forms != earlier.get("forms"):
                earlier["other_forms"] = earlier.get("other_forms", 0) + 1
            return
    if len(each) < 20:
        each.append(dict(note, times=1, **({"forms": forms} if forms is not None else {})))


def _keep_told_apart(found: list, links: dict) -> list:
    """Take a document once across routes, keeping a unique short-route row
    when the deep route repeats it. Leave rows that give an address another
    document gives, including unreadable rows that give an address."""
    # Only a deep travel route has a route key different from its contract key.
    travel = {contract for contract, routes in links.items() if any(route != contract for route in routes)}
    short_at = {(route, address, details): base for route, rows in found if route in travel
                for base, address, _, _, details in rows if base}
    read, repeated, addresses = [], {}, {}
    short_counts = {}
    for route, rows in found:
        seen = set()
        for base, address, document, row, details in rows:
            ident = base
            address_id = base
            if ident and row.contract in travel:
                pdf = DOCUMENT_PATH_RE.fullmatch(_path(address))["pdf"]
                ident = hashlib.sha256((ident + "\x1f" + pdf).encode("ascii")).hexdigest()[:32]
                if route == row.contract:
                    short_counts[base] = short_counts.get(base, 0) + 1
                else:
                    # The same signed address can carry another description on the deep route.
                    address_id = short_at.get((row.contract, address, details), base)
            if ident in seen:
                repeated.setdefault(ident, set()).add(route)
            seen.add(ident)
            addresses.setdefault(address, set()).add(address_id)
            read.append((route, base, ident, address, document, row, address_id))
    kept = {}
    for route, base, ident, address, document, row, address_id in read:
        if document is None:
            continue            # counted where it was read
        if ident in repeated and (route != row.contract or route in repeated[ident]):
            _count("rows", "same_rows")
            continue
        if len(addresses[address]) > 1:
            _count("rows", "address_shared")
            continue
        if route != row.contract and (address_id != base or ident in kept):
            continue
        # A deep row must never inherit a saved short-route id.
        if row.contract in travel and (route != row.contract or short_counts[base] != 1):
            base = ident
        kept[ident] = (base, address, document, row._replace(identity=ident))
    return list(kept.values())


def list_documents(page) -> List[dict]:
    """Every document of every activity's contract that can be read, or a
    stop when the activities themselves cannot be. What was passed over is
    counted, and list_is_whole says whether anything was."""
    global _ROWS
    reset()
    if not tabs.is_own(page):
        if not is_safe_url(page.url or ""):
            raise _stop("Open CHECK24 in the signed-in window.", "outside_check24")
        if detect_security_challenge(page):
            raise _stop("CHECK24 asks for a code or a check. Answer it yourself in the window, "
                        "then run again.", "challenge_shown")
        if looks_signed_out(page):
            raise SessionExpired("CHECK24 shows its sign-in page. Sign in again in the window "
                                 "and run again.", guard="signed_out")
    found, links, tried = [], {}, {}
    with _Tab(page) as tab:
        activities = _read_activities(tab)
        _weigh_activities(tab, activities)
        halted = False
        for activity in activities:
            if not isinstance(activity, dict):
                _note_skipped(tab, activity, "not_readable")
                continue
            link = _link_of(activity)
            if not link:
                _note_skipped(tab, activity, "no_link")
                continue
            candidate = contract_of(link)
            route = _route_of(candidate)
            if route in links.get(_key_of(candidate), {}):
                _count("contracts", "seen_again")
                continue
            if link in tried:
                _note_skipped(tab, activity, tried[link], link)
                continue
            if halted and not _refused_load(link, asked=route):
                _note_skipped(tab, activity, "not_opened_after_code", link)
                continue
            why, contract, rows = _read_contract(tab, activity, link)
            if why:
                tried[link] = why
                _note_skipped(tab, activity, why, link, read=True)
                # Another page could send another code, so no more are opened.
                halted = halted or why == "code_requested"
            else:
                if contract not in links:
                    _count("contracts", "read")
                    _count("contracts_read_by_product", _product(activity))
                    ident = _id_of(contract)
                    extra = [v for v in activity.values() if isinstance(v, dict)]
                    _count("contracts", "named_by_the_activity" if ident == activity.get("id") or any(
                        ident == e.get("orderId") for e in extra) else "not_named_by_the_activity")
                links.setdefault(contract, {})[route] = link, activity.get("date")
                read_at = time.monotonic()
                _ADDRESSES.setdefault(contract, set()).update(a for _, a, _, _ in rows)
                found.append((route, [(i, a, d, _Row(a, contract, read_at), details)
                                      for i, a, d, details in rows]))
            if tab.opened:
                tab.tab.wait_for_timeout(PAUSE_MS)
    skipped = _facts.get("skipped", {})
    if not links and skipped and set(skipped) <= set(_SIGN_IN):
        # Every page asked for a sign-in, though the list did not.
        raise SessionExpired("CHECK24 asks for a sign-in on each contract's page. Sign in again "
                             "in the window, open one contract, then run again.",
                             guard="contracts_sign_in")
    for held in _ADDRESSES.values():
        if not held:
            _count("contracts", "without_documents")
    kept = _keep_told_apart(found, links)
    if any(_facts.get("rows", {}).get(k) for k in _ROWS_LEFT):
        _count("not_whole", "documents")
    _count("rows", "taken", len(kept))
    _CONTRACTS.update(links)
    _ROWS = {ident: row for ident, _, _, row in kept}
    if not list_is_whole():
        log.info("contracts or documents this app could not read are left out of the list")
    return [dict(document, id=ident) for ident, _, document, _ in kept]


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    return [{"title": row["title"], "date": row["date"], "category": row["category"],
             "account": row["account"], "hints": row["hints"], "document_id": row["id"]}
            for row in list_documents(page) if keep is None or keep(row["date"])]


def shown() -> Optional[set]:
    """The ids of the documents this run's list holds, or None when no list
    was read in this run."""
    return None if _ROWS is None else set(_ROWS)


def _read_contract_again(page, contract: str, document_id: str) -> list:
    """One contract's documents, read again, since a document's address may
    not last. The activities are read first. They tell a session that ended
    from one contract's own trouble and give fresh links for the routes
    that were read. A link's query may carry an id of the session. The ids
    the contract holds now, or a stop. A failed deep route can leave a
    partial list if the short route still gives the requested document."""
    known = _CONTRACTS[contract]
    _count("downloads", "contract_read_again")
    with _Tab(page) as tab:
        # What was counted of the list stays as the list left it.
        kept = facts()
        try:
            routes = {}
            current = sorted({_link_of(activity) for activity in _read_activities(tab)
                              if isinstance(activity, dict)})
            for link in current:
                route = _route_of(contract_of(link))
                if route in known and (route not in routes or link == known[route][0]):
                    routes[route] = link, known[route][1]
            _facts.clear()
            found, why, deep_why = [], "", ""
            for route, (link, day) in (known | routes).items():
                if found or deep_why:
                    tab.tab.wait_for_timeout(PAUSE_MS)
                why, now, rows = _read_contract(tab, {"date": day}, link)
                if why or now != contract:
                    why = why or "page_moved"
                    if (route != contract and contract in known
                            and why not in ("sign_in_page", "sent_to_a_sign_in",
                                            "password_field", "code_requested")):
                        deep_why, why = why, ""
                        continue
                    break
                read_at = time.monotonic()
                found.append((route, [(i, a, d, _Row(a, contract, read_at), details)
                                      for i, a, d, details in rows]))
            candidates = _keep_told_apart(found, {contract: known})
            whole = not _facts.get("not_whole") and not any(
                _facts.get("rows", {}).get(k) for k in _ROWS_LEFT)
        finally:
            _facts.clear()
            _facts.update(kept)
    taken = {a for other, held in _ADDRESSES.items() if other != contract for a in held}
    fresh = [r for r in candidates if r[1] not in taken]
    if deep_why and why not in _SIGN_IN and why != "password_field":
        identity = _ROWS[document_id].identity
        if not why and any(row.identity == identity for _, _, _, row in fresh):
            _count("downloads", "contract_" + deep_why)
            whole = False
        else:
            why = deep_why
    if why in _SIGN_IN or why == "password_field":
        _count("downloads", "contract_" + why)
        raise SessionExpired("CHECK24 asks for a sign-in on a contract's page. Sign in again in "
                             "the window and run again.", guard="contract_sign_in")
    if why:
        _count("downloads", "contract_" + why)
        raise _stop("A contract's page did not show its documents when it was opened again.",
                    "contract_not_read_again")
    _ADDRESSES[contract].update(a for _, rows in found for _, a, _, _, _ in rows)
    # A PDF keeps the id it was listed under even if a matching row is gone.
    ids = {row.identity: ident for ident, row in _ROWS.items() if row.contract == contract}
    if whole and len(fresh) == len(candidates):
        # Every row of the contract is here, so one that is not is gone.
        for ident in ids.values():
            _ROWS[ident] = _ROWS[ident]._replace(address="")
    else:
        # A list that is not whole says nothing of the rows it does not
        # hold. They stay as they were, and the run ends as one that did not
        # read the whole list.
        _count("downloads", "contract_not_whole")
        _count("not_whole", "documents")
    for _, _, _, row in fresh:
        ident = ids.get(row.identity)
        if ident:
            _ROWS[ident] = row
        else:
            # A document the list did not have, one put in another's place
            # say. This run has no record of it, so it ends as one that did
            # not read the whole list, and the next one lists it.
            _count("downloads", "not_listed_before")
            _count("not_whole", "documents")
    return [ids.get(row.identity, ident) for ident, _, _, row in fresh]


# What download_document gives for a document the list does not hold now.
# After a list read whole it is gone. After one that was not it may be of a
# contract that was passed over, so nothing is said of it.
NOT_LISTED = "not listed"
NOT_SHOWN = "not shown this time"


def _fetch(page, address: str) -> Optional[bytes]:
    """The bytes of the PDF at one checked address, asked for once with the
    window's cookies, following no redirect. None when this document alone
    could not be had. SessionExpired for an answer that a sign-in that ended
    or an address that no longer holds would give."""
    response = None
    try:
        response = page.context.request.get(address, max_redirects=0, timeout=60000)
        status, kind = response.status, _kind(response)
        if status == 429:
            # CHECK24 asks for a pause, so no further document is asked.
            raise _halt("CHECK24 asked PaperPull to slow down. Run again later.",
                        "rate_limit")
        if 300 <= status < 400 or status in (401, 403, 404, 410) or kind == "page":
            _count("downloads", "answered_with_a_page" if kind == "page" and status == 200
                   else "sent_elsewhere" if 300 <= status < 400
                   else "not_there" if status in (404, 410) else "refused")
            raise SessionExpired("CHECK24 did not give a document. Sign in again in the window "
                                 "and run again.", guard="document_refused")
        if status != 200:
            _count("downloads", "another_status")
            return None
        if kind in ("json", "other"):
            _count("downloads", "not_a_pdf")
            return None
        try:
            data = intake.body(response)
        except intake.TooLarge:
            # Said by the core already. This document alone.
            _count("downloads", "too_large")
            return None
        if not data.startswith(b"%PDF"):
            _count("downloads", "not_a_pdf")
            return None
        if b"%%EOF" not in data.rstrip()[-2048:]:
            _count("downloads", "truncated")
            return None
        _count("downloads", "whole_pdf")
        return data
    except (ListStopped, DownloadStopped):
        raise
    except Exception as e:
        _count("downloads", "no_answer")
        log.info("the document could not be asked for (%s)", type(e).__name__)
        return None
    finally:
        if response is not None:
            try:
                response.dispose()
            except Exception:
                pass


def download_document(page, title, date, path, *, occurrence=0, account="",
                      document_id="", counts=True):
    """The PDF of the one document whose id is `document_id`, asked for at the
    address its own row gives and saved at `path`. Nothing is pressed. False
    when this document alone could not be had, NOT_LISTED or NOT_SHOWN when
    the list does not hold it, and a stop for anything that is not about this
    document alone. One that failed on an earlier run does not count
    (`counts`) toward the stop for documents refused one after another, so
    that stop never falls on the same few run after run."""
    global _refused_in_a_row
    if not document_id:
        raise _halt("No document id was recorded for this CHECK24 document.",
                    "document_id_not_recorded")
    if _ROWS is None:
        # No list was read in this run, a Resume say, so one is read now.
        list_documents(page)
    row = _ROWS.get(document_id)
    gone = NOT_LISTED if list_is_whole() else NOT_SHOWN
    if row is None:
        return gone
    # A file is never written over. The caller names a path no file has.
    if os.path.exists(path):
        raise _halt("A file is already where the document would be saved.", "file_already_there")

    data, refused = None, False
    old = not row.address or time.monotonic() - row.read_at > FRESH_SECONDS
    for fresh in ((True,) if old else (False, True)):
        if fresh:
            # Its address is old, or was refused. A sign-in that ended shows
            # on the activities or on the contract's page, and stops the run.
            list_again(lambda: _read_contract_again(page, row.contract, document_id), SessionExpired,
                       ListStopped)
            before, row = row, _ROWS[document_id]
            if not row.address:
                return gone
            if row == before:
                # The contract's list, not whole this time, does not hold it.
                return NOT_SHOWN
        try:
            data = _fetch(page, row.address)
            break
        except SessionExpired:
            # Refused right after its list answered, it is this document's
            # alone, until several are refused one after another.
            refused = fresh
    if refused:
        _count("downloads", "refused_again_though_listed")
        _refused_in_a_row += int(counts)
        if _refused_in_a_row >= REFUSED_IN_A_ROW:
            raise _halt("CHECK24 refused several documents one after another, so no more are "
                        "asked for.", "documents_refused_in_a_row")
    if data is None:
        return False
    _refused_in_a_row = 0
    return delivery.place(data, path).ok


# ---------------------------------------------------------------------------
# Diagnose survey. Read-only and on the page the person left open. Nothing
# is followed, pressed or downloaded, no screenshot is taken, and nothing
# of the page is written but counts and yes or no.
# ---------------------------------------------------------------------------
def _page_summary(page) -> dict:
    """The open page as counts and yes or no only. No address, title,
    heading or control's words are read into it, shaped or not, so a name
    on the page cannot reach a file a tester sends."""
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
        out["password_fields"] = page.locator("input[type='password']").count()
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
