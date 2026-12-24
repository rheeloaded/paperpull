"""ottonova's site. When the site changes, repair this file only.

The web app is www.ottonova.de/web-app, an Angular app that reads its own JSON
API under /api. Nothing here asks that API anything itself and nothing here
reads a token, a cookie or browser storage. The app opens the pages a person
would open and reads the answers the page itself receives:

* /web-app/document lists every document. The page asks
  /api/customer/customer/profiles/{profile}/documents (all of them in one
  answer, no paging) and /api/claim/customer/profiles/{profile}/claims.
* /web-app/document/{profile}/{document} shows one document. The page asks
  .../documents/{document}/aggregate-pdf, and that answer is the PDF.

A settlement is a document of category from_insurance and one of the types in
SETTLEMENT_TYPES, the three the site's own "Billing statements" filter shows.
A claim names the invoice it started from (initiating_document_id) and the
settlements that answered it (resolution_documents).

SAFETY. Read-only. No function here clicks, types, selects or submits. Every
write the page tries to send to ottonova, a read mark, a feedback answer, an
upload, is cut off before it leaves the browser, bar the one renewal of the
session the web app needs (block_writes). The guard is installed before the
tab's first page is opened. A tab sent to another site, by a first address or
by a redirect on the way, is never read, and nothing the page was answered
before it left is kept.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import parse_qsl, urlsplit

from paperpull_core import intake
from paperpull_core.characters import whole_json
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("ottonova_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("www.ottonova.de", "app.ottonova.de")

BASE = "https://www.ottonova.de"
URLS = {
    "home": BASE + "/web-app/timeline",
    "login": BASE + "/web-app/timeline",
    "documents": BASE + "/web-app/document",
}

# The kinds the site files under "Billing statements", and the words each
# one's file name carries.
SETTLEMENT_TYPES = {
    "STATEMENT": "Service settlement",
    "statement-adjustment.pdf": "Service settlement correction",
    "statement-cancellation.pdf": "Service settlement cancellation",
}

_ID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_ID_RE = re.compile(_ID + r"\Z")
_DOCUMENTS_PATH = re.compile(r"/api/customer/customer/profiles/(" + _ID + r")/documents\Z")
_CLAIMS_PATH = re.compile(r"/api/claim/customer/profiles/(" + _ID + r")/claims\Z")
_READS = ("GET", "HEAD", "OPTIONS")


class SessionExpired(RuntimeError):
    """ottonova answered with a sign-in page instead of a document."""


class ListStopped(Exception):
    """A read of the site's list that did not end whole."""


class ListUnread(ListStopped):
    """The documents page did not give a whole list. `kind` is one of a few
    fixed words, so the run can say in plain words what happened."""

    def __init__(self, reason: str = "", kind: str = "other"):
        super().__init__(reason)
        self.kind = kind


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts, exactly
    as listed. A host under one of them is not ottonova's own."""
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
# root of Meine ottonova, which says nothing, so these are the usual words of a
# sign-in address, not measured on ottonova's site. They only ever make a page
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
    if not url or any(m in url for m in LOGIN_URL_MARKERS):
        return True
    if url != "about:blank" and not is_safe_url(url):
        # A page of another site is never read, and is no signed-in page.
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
        if page.url and page.url != "about:blank" and not is_safe_url(page.url):
            return None     # a page of another site is not read
    except Exception:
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


def open_sign_in(page) -> bool:
    """The web app, opened in a tab this run opened itself. True when the tab
    ended on the site."""
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log.info("sign-in page failed: %s", type(e).__name__)
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


# -- keeping the page read-only --------------------------------------------

# The one write the web app is let make, renewing the session it is already
# signed in with. Anything else that is not a read is cut off, whatever its
# address, so a read mark, a feedback answer or an upload cannot be sent by
# an endpoint this app has never seen.
_ALLOWED_WRITES = frozenset({("POST", "/api/auth/token/refresh")})


def _renew(route) -> None:
    """Send the renewal once. The browser would follow a redirect without
    routing the next request, so it gets only a nonredirect answer."""
    try:
        response = route.fetch(max_redirects=0)
    except Exception:
        log.info("Session renewal could not be sent")
        route.abort()
        return
    try:
        if 300 <= response.status < 400:
            log.info("Stopped a session renewal redirect")
            route.abort()
        else:
            route.fulfill(response=response)
    finally:
        response.dispose()


def _is_page_move(request, page) -> bool:
    """Whether the request moves the tab itself to another address, which no
    other request does."""
    try:
        return bool(request.is_navigation_request()) and request.frame == page.main_frame
    except Exception:
        return False


def _guard(page):
    def handle(route):
        request = route.request
        safe = is_safe_url(request.url)
        method = (request.method or "").upper()
        if method not in _READS:
            if safe and (method, urlsplit(request.url).path.rstrip("/")) in _ALLOWED_WRITES:
                _renew(route)
            else:
                log.info("Stopped a write the page tried to send")
                route.abort()
        elif _is_page_move(request, page) and not safe:
            # The first address of a move, never asked. A redirect on the
            # way is not routed by the browser, so reading refuses a tab
            # that went through one (Strays).
            log.info("Stopped the page being sent to another site")
            route.abort()
        else:
            route.fallback()
    return handle


def block_writes(page) -> None:
    """Cut off the page's own writes and its moves to other sites while this
    app drives it. Opening a document can make the page mark it read; it does
    not get to. Installed before the first page is opened."""
    page.route("**/*", _guard(page))


def lift_writes(page) -> None:
    """Take the guard off the tab, for the time the person signs in or passes
    a check in it themselves, which is a write of their own. Put back with
    block_writes before anything is opened again."""
    try:
        page.unroute_all(behavior="ignoreErrors")
    except Exception:
        pass


class Strays:
    """Every address the tab was sent to on another site, a redirect's hop
    included, while a read of the site lasted. The browser does not route a
    redirect's hop, so this is where one is heard, and a read that heard one
    keeps nothing it was answered."""

    def __init__(self, page):
        self._page = page
        self.hops = 0

    def _heard(self, request):
        try:
            if _is_page_move(request, self._page) and not is_safe_url(request.url):
                self.hops += 1
        except Exception:
            self.hops += 1

    def __enter__(self):
        self._page.on("request", self._heard)
        return self

    def __exit__(self, *_):
        try:
            self._page.remove_listener("request", self._heard)
        except Exception:
            pass

    def left(self) -> bool:
        """True when the tab went to another site, on the way or where it
        ended, asked without reading the page."""
        if self.hops:
            return True
        try:
            return not is_safe_url(self._page.url or "")
        except Exception:
            return True


# -- the list --------------------------------------------------------------

def _last_sunday(year: int, month: int) -> datetime:
    """01:00 UTC on the month's last Sunday, when German clocks change."""
    end = datetime(year, month, 31, 1, tzinfo=timezone.utc)
    return end - timedelta(days=(end.weekday() + 1) % 7)


def _in_germany(utc: datetime) -> datetime:
    """A UTC time on a German clock. Worked out here because Windows has no
    time zone data of its own."""
    summer = _last_sunday(utc.year, 3) <= utc < _last_sunday(utc.year, 10)
    return utc + timedelta(hours=2 if summer else 1)


def _day(created: str) -> str:
    """The German calendar day of a timestamp, YYYY-MM-DD, or ''."""
    text = str(created or "")
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if when.tzinfo:
        when = _in_germany(when.astimezone(timezone.utc))
    return when.date().isoformat()


# Types the site files under the insurer's documents that are not
# settlements, seen on the contributor's account. Any other type is
# unrecognized. The settlements around it are still taken, and it is counted
# so the list is not called whole.
OUT_OF_SCOPE_TYPES = frozenset({"endorsement.pdf", "promise.pdf"})


def _said_type(kind) -> str:
    """A document's type as a line on the person's own screen says it."""
    if kind is None or kind == "":
        return "(no type)"
    if not isinstance(kind, str):
        return "(not text)"
    return "".join(c if c.isprintable() else "?" for c in kind)[:60]


def settlements(documents: List[dict], report: Optional[dict] = None) -> List[dict]:
    """The settlements among the documents the site listed. A settlement with
    no id or no date the app can read refuses the whole list, since it cannot
    be told from another. A document of the insurer's of a type this app does
    not know, one with no type or category, or a settlement type filed under
    another category, is left out, counted in `report["unrecognized"]` and
    named in `report["types"]`, a count for each type, so the run can say so
    and the list is not called whole."""
    found = []
    types: Dict[str, int] = {}
    for doc in documents:
        if not isinstance(doc, dict):
            raise ListUnread("a listed document was not a record")
        category = doc.get("category")
        kind = doc.get("type")
        known = isinstance(kind, str) and kind in SETTLEMENT_TYPES
        if not isinstance(category, str) or not category:
            left = True
        elif category != "from_insurance":
            left = known
            if not known:
                continue
        elif not known:
            if isinstance(kind, str) and kind in OUT_OF_SCOPE_TYPES:
                continue
            left = True
        else:
            left = False
        if left:
            name = _said_type(kind)
            types[name] = types.get(name, 0) + 1
            continue
        ident = str(doc.get("id") or "")
        day = _day(doc.get("created"))
        if not _ID_RE.match(ident) or not day:
            raise ListUnread("a settlement had no id or date the app could read")
        found.append({"document_id": ident, "date": day,
                      "title": str(doc.get("name") or ""),
                      "kind_words": SETTLEMENT_TYPES[kind]})
    if report is not None:
        report["unrecognized"] = sum(types.values())
        report["types"] = types
    return found


def claim_links(claims: List[dict], documents: List[dict]) -> Dict[str, List[dict]]:
    """For each settlement, the claims it answered: the invoice each started
    from and the amounts, as the site gives them."""
    by_id = {str(d.get("id")): d for d in documents if isinstance(d, dict)}
    links: Dict[str, List[dict]] = {}
    for claim in claims:
        if not isinstance(claim, dict):
            raise ListUnread("a listed claim was not a record")
        resolved = claim.get("resolution_documents")
        if resolved is not None and not isinstance(resolved, list):
            raise ListUnread("a claim's settlements were not a list")
        detail = claim.get("resolution_document_details") or {}
        invoice = by_id.get(str(claim.get("initiating_document_id") or ""), {})
        entry = {
            "claim_id": str(claim.get("id") or ""),
            "status": str(claim.get("status") or ""),
            "invoice_amount": detail.get("invoice_amount", ""),
            "refund_amount": detail.get("refund_amount", ""),
            "disbursement_amount": detail.get("disbursement_amount", ""),
            "invoice_document_id": str(claim.get("initiating_document_id") or ""),
            "invoice_title": str(invoice.get("name") or ""),
            "invoice_uploaded": _day(invoice.get("created")),
        }
        for settlement in resolved or []:
            links.setdefault(str(settlement), []).append(entry)
    return links


# Answer headers that say there is more than the answer holds. A page of a
# list names the next one, or a total to count what came against.
_NEXT_LINK = re.compile(r"""rel\s*=\s*["']?[^"',;]*\bnext\b""", re.I)
_TOTALS = ("x-total-count", "x-total", "total-count", "x-total-items", "x-total-results")
_PAGE_COUNTS = ("x-total-pages", "x-page-count")
_CURRENT_PAGE = ("x-current-page", "x-page", "current-page")
_MORE = ("x-next-page", "x-next-cursor", "x-next-token", "next-page-token",
         "x-has-more", "x-more")
# A request for another part of a list says so in its query.
_PAGING = frozenset({"page", "p", "pagenumber", "page_number", "offset", "cursor", "skip",
                     "start", "after", "before", "from", "limit", "size", "page_size",
                     "pagesize", "per_page", "perpage", "take", "next", "token"})


def _pagination_whole(value: str, count: int) -> bool:
    """Whether an X-Pagination header, JSON as sites write it, proves the
    answer is the whole list. Anything it cannot read as that is not."""
    try:
        said = whole_json(json.loads(value))
    except ValueError:
        return False
    if not isinstance(said, dict):
        return False
    seen = {str(k).lower().replace("_", "").replace("-", ""): v for k, v in said.items()}
    pages = [seen[k] for k in ("totalpages", "pagecount", "pages") if k in seen]
    if not pages or any(isinstance(p, bool) or p not in (0, 1) for p in pages):
        return False
    if any(p == 0 and count for p in pages):
        return False
    for k in ("currentpage", "page", "pagenumber"):
        if k in seen and (isinstance(seen[k], bool) or not isinstance(seen[k], int)
                          or seen[k] > 1):
            return False
    for k in ("hasnext", "hasmore", "next", "nextpage", "nextcursor"):
        if seen.get(k) not in (None, False, 0, "", "0", "false"):
            return False
    for k in ("totalcount", "total", "totalitems", "totalresults"):
        if k in seen and seen[k] != count:
            return False
    return True


def _whole(headers, count: int) -> bool:
    """True when nothing in an answer's headers says there is more to the
    list than the `count` records it holds."""
    seen = {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
    if _NEXT_LINK.search(seen.get("link", "")):
        return False
    for name in _TOTALS:
        if name in seen:
            try:
                if int(seen[name].strip()) != count:
                    return False
            except ValueError:
                return False
    for name in _PAGE_COUNTS:
        if name in seen:
            try:
                # One page is the whole list, and none only for an empty one.
                pages = int(seen[name].strip())
            except ValueError:
                return False
            if pages != 1 and not (pages == 0 and count == 0):
                return False
    for name in _CURRENT_PAGE:
        if name in seen:
            try:
                if int(seen[name].strip()) > 1:
                    return False        # an answer that is not the first page
            except ValueError:
                return False
    if "x-pagination" in seen and not _pagination_whole(seen["x-pagination"], count):
        return False
    for name in _MORE:
        if seen.get(name, "").strip().lower() not in ("", "0", "false", "no"):
            return False
    return True


# Query words that never filter or part a list. A list asked with any other
# query may be a view of it, so it is not taken as the whole list.
_HARMLESS_QUERY = ("lang", "locale", "language")


def _is_plain(query: str) -> bool:
    """Whether a list request's query is one known not to filter."""
    return all(k.lower() in _HARMLESS_QUERY
               for k, _ in parse_qsl(query or "", keep_blank_values=True))


def _names_more(records, views) -> bool:
    """Whether an answer to a filtered request names a record the list taken
    does not hold, says there is more than it brought, or cannot be read to tell."""
    held = {str(r.get("id")) for r in records if isinstance(r, dict)}
    for view in views:
        try:
            body = intake.json_of(view)
        except Exception:
            return True
        if not isinstance(body, list) or not _whole(getattr(view, "headers", None), len(body)) or any(
                not isinstance(r, dict) or str(r.get("id")) not in held for r in body):
            return True
    return False


def _asks_for_a_part(query: str) -> bool:
    """Whether a query asks for a page, an offset or a cursor of a list."""
    return any(k.lower() in _PAGING for k, _ in parse_qsl(query, keep_blank_values=True))


# How long the page is listened to after the answers it needs, for the ones
# that come late, a dependent's list or a further page. It stops once nothing
# new has come for the quiet time and no request for a list is still open, and
# in any case at the most. A request still open then, or an answer later than
# that, is not waited for, and the list is then not called whole.
QUIET_MS = 5000
# What the last collect_documents found beside the settlements, for a caller
# that asks nothing more of it (Diagnose).
LAST_LISTING: Dict[str, object] = {}
MOST_MS = 15000


def _list_of(url: str):
    """(name, profile, query) for the address of a documents or claims list,
    or None."""
    parts = urlsplit(url or "")
    for name, pattern in (("documents", _DOCUMENTS_PATH), ("claims", _CLAIMS_PATH)):
        match = pattern.search(parts.path)
        if match:
            return name, match.group(1), parts.query
    return None


def read_listing(page, timeout_ms: int = 45000) -> dict:
    """Open the documents page and keep what it was answered. Returns
    {"profiles": [{profile_id, documents, claims}, ...], "problems": {...}}.

    Every profile whose documents and claims both arrived is returned, each
    address naming its own profile. Anything else, a profile with one list, a
    failed answer, a request still open, a sign of more pages, is counted in
    `problems` and never stops what is complete. Only a tab that left the
    site, a session that ended, or no complete profile at all raises."""
    answers: Dict[str, list] = {"documents": [], "claims": []}
    others: Dict[str, list] = {"documents": [], "claims": []}   # asked with a query that may filter
    refused = []
    problems: Dict[str, int] = {}
    good = set()            # (profile, list) that answered 200 without a query
    failed = set()          # (profile, list) that failed and has not answered since
    pending: Dict[int, tuple] = {}
    parted = [0]
    heard = [0]

    def asked(request):
        try:
            url = request.url
            if not is_safe_url(url) or request.method != "GET":
                return
            found = _list_of(url)
            if not found:
                return
            name, profile, query = found
            if query and _asks_for_a_part(query):
                parted[0] += 1
            pending[id(request)] = (profile, name)
            heard[0] += 1
        except Exception:
            pass

    def lost(request):
        try:
            mine = pending.pop(id(request), None)
            if mine and mine not in good:
                failed.add(mine)
        except Exception:
            pass

    def watch(response):
        try:
            url = response.url
            if not is_safe_url(url) or response.request.method != "GET":
                return
            found = _list_of(url)
            if not found:
                return
            name, profile, query = found
            pending.pop(id(response.request), None)
            if query and _asks_for_a_part(query):
                parted[0] += 1
                heard[0] += 1
            elif response.status == 200 and not _is_plain(query):
                others[name].append((profile, response))
                heard[0] += 1
            elif response.status == 200:
                answers[name].append((profile, response))
                good.add((profile, name))
                failed.discard((profile, name))
                heard[0] += 1
            else:
                refused.append(response.status)
                if (profile, name) not in good:
                    failed.add((profile, name))
        except Exception:
            pass

    with Strays(page) as strays:
        page.on("request", asked)
        page.on("requestfailed", lost)
        page.on("response", watch)
        try:
            page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=30000)
            waited = quiet = since = 0
            last = heard[0]
            while waited < timeout_ms and not strays.left():
                paired = bool((answers["documents"] or others["documents"])
                              and (answers["claims"] or others["claims"]))
                if paired and (since >= MOST_MS or (quiet >= QUIET_MS and not pending)):
                    break
                page.wait_for_timeout(250)
                waited += 250
                if paired:
                    since += 250
                if heard[0] != last:
                    last, quiet = heard[0], 0
                else:
                    quiet += 250
        except Exception:
            if not strays.left():
                raise
        finally:
            for event, fn in (("response", watch), ("requestfailed", lost), ("request", asked)):
                try:
                    page.remove_listener(event, fn)
                except Exception:
                    pass
        if strays.left():
            # Nothing it was answered is kept, and the page is not read.
            raise SessionExpired("the tab was sent to another site")
    # A list asked only with a query that may filter is used when no plain
    # answer came for it, and is then a problem, so the list is not whole.
    for name in answers:
        have = {p for p, _ in answers[name]}
        mine = {p for p, _ in others[name] if p not in have}
        for p, r in others[name]:
            if p in mine:
                answers[name].append((p, r))
        failed -= {(p, name) for p in mine}
        if mine:
            problems["pages"] = problems.get("pages", 0) + len(mine)
    if not (answers["documents"] or answers["claims"]):
        # A session that has ended is sent off the documents page.
        here = urlsplit(page.url or "").path
        if (looks_signed_out(page) or not here.startswith("/web-app/document")
                or 401 in refused or 403 in refused):
            raise SessionExpired("signed out")
        if not failed:
            raise ListUnread("the documents page answered with neither list", "slow")
    if 401 in refused or 403 in refused:
        if not (answers["documents"] and answers["claims"]):
            raise SessionExpired("signed out")

    def count(why, n=1):
        problems[why] = problems.get(why, 0) + n

    ids = {name: {p for p, _ in answers[name]} for name in answers}
    complete = ids["documents"] & ids["claims"]
    unpaired = (ids["documents"] | ids["claims"]) - complete
    if unpaired:
        count("profiles", len(unpaired))
    broken = {p for p, _ in failed}
    if broken:
        count("failed", len(broken))
        complete -= broken
    if pending:
        count("slow", len(pending))
    if parted[0]:
        count("pages", parted[0])
    profiles = []
    for profile in sorted(complete):
        one = {"profile_id": profile}
        usable = True
        for name in ("documents", "claims"):
            mine = [r for p, r in answers[name] if p == profile]
            try:
                bodies = [intake.json_of(r) for r in mine]
            except Exception:
                bodies = [None]
            if any(not isinstance(b, list) for b in bodies):
                # This profile's answer could not be read, and only it is left.
                count("other")
                usable = False
                break
            # An answer with records beats an empty one, which may be a retry
            # that went wrong. Then one whose own headers say it is whole beats
            # a partial one. Among equals the latest with the most records is kept.
            marks = [(bool(b), _whole(getattr(r, "headers", None), len(b)), len(b))
                     for r, b in zip(mine, bodies)]
            best = 0
            for i, mark in enumerate(marks):
                if mark >= marks[best]:
                    best = i
            if not all(m[1] for m in marks):
                count("pages")      # a sign of more, in any answer, is not cleared by a later one
            if any(b != bodies[best] for b in bodies):
                count("doubt")
            one[name] = bodies[best]
            if _names_more(one[name], [r for p, r in others[name] if p == profile and r not in mine]):
                count("pages")      # a view of the list holds what the list does not
        if usable and not one["documents"] and one["claims"]:
            count("other")
            usable = False
        if usable:
            profiles.append(one)
    if not any(p["documents"] for p in profiles):
        if not problems:
            raise ListUnread("both lists were empty", "empty")
        order = ("profiles", "failed", "slow", "pages", "other")
        why = next(k for k in order if k in problems)
        raise ListUnread("no profile gave a whole pair of lists",
                         {"profiles": "profiles", "failed": "slow", "slow": "slow",
                          "pages": "pages", "other": "other"}[why])
    return {"profiles": profiles, "problems": problems}


def collect_documents(page, keep=None, config: Optional[dict] = None,
                      report: Optional[dict] = None) -> List[dict]:
    """Every settlement the site lists, newest first, with its claims. `keep`
    takes a date and says whether the run wants it. With several profiles
    each one's documents are paired with its own claims only, and a document
    id seen under two profiles stays with the first and is counted as a doubt."""
    listing = read_listing(page)
    problems = dict(listing["problems"])
    found = []
    types: Dict[str, int] = {}
    read = []
    for profile in listing["profiles"]:
        # A broken record only ever costs its own profile.
        try:
            links = claim_links(profile["claims"], profile["documents"])
            one = {}
            mine = settlements(profile["documents"], one)
        except Exception as e:
            # Whatever is wrong in this person's own data costs this person only.
            log.warning("a profile's lists could not be read (%s)", type(e).__name__)
            problems["other"] = problems.get("other", 0) + 1
            continue
        read.append(profile)
        once, twice = set(), 0
        for doc in list(mine):
            if doc["document_id"] in once:
                mine.remove(doc)        # one record, its claims are the id's own
                twice += 1
            once.add(doc["document_id"])
        if twice:
            problems["doubt"] = problems.get("doubt", 0) + twice
        for name, n in (one.get("types") or {}).items():
            types[name] = types.get(name, 0) + n
        for doc in mine:
            doc["profile_id"] = profile["profile_id"]
            doc["claims"] = links.get(doc["document_id"], [])
            found.append(doc)
    if not read:
        raise ListUnread("no profile could be read", "other")
    listing["profiles"] = read
    said = {"unrecognized": sum(types.values()), "types": types,
            "profiles": len(listing["profiles"]), "problems": problems,
            "profile_ids": [p["profile_id"] for p in listing["profiles"]]}
    LAST_LISTING.clear()
    LAST_LISTING.update(said)
    if report is not None:
        report.update(said)
    if keep is not None:
        found = [d for d in found if keep(d["date"])]
    return sorted(found, key=lambda d: (d["date"], d["document_id"], d["profile_id"]), reverse=True)


def on_a_document_page(url: str) -> bool:
    """Whether the address is one document's page, where the web app can
    mark that document read."""
    try:
        path = urlsplit(url or "").path.rstrip("/")
    except ValueError:
        return False
    return bool(is_safe_url(url) and _DOCUMENT_PAGE.match(path + "/"))


def leave_document(page, blank: bool = False) -> bool:
    """Send a tab that shows one document to the documents list, with the
    guard still on, so the document's page is not left open to send a read
    mark once the guard is off. With `blank`, a tab that would not leave is
    sent to a blank page. True when the tab no longer shows a document."""
    def still_there() -> bool:
        try:
            return on_a_document_page(page.url or "")
        except Exception:
            return True

    if not still_there():
        return True
    for where in ((URLS["documents"], "about:blank") if blank else (URLS["documents"],)):
        try:
            page.goto(where, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            log.info("a document page could not be left: %s", type(e).__name__)
        if not still_there():
            return True
    return False


# -- one document ----------------------------------------------------------

def document_url(profile_id: str, document_id: str) -> str:
    if not (_ID_RE.match(profile_id or "") and _ID_RE.match(document_id or "")):
        return ""
    return f"{URLS['documents']}/{profile_id}/{document_id}"


def download_document(page, profile_id: str, document_id: str, out_path,
                      timeout_ms: int = 45000) -> bool:
    """Open one document's page and save the PDF the page was answered with.
    False when no PDF came."""
    from paperpull_core import delivery

    url = document_url(profile_id, document_id)
    if not url:
        return False
    wanted = f"/profiles/{profile_id}/documents/{document_id}/aggregate-pdf"

    def is_the_pdf(response) -> bool:
        return (response.status == 200 and response.request.method == "GET"
                and is_safe_url(response.url)
                and urlsplit(response.url).path.endswith(wanted))

    with Strays(page) as strays:
        try:
            with page.expect_response(is_the_pdf, timeout=timeout_ms) as answer:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            body = None if strays.left() else intake.body(answer.value)
        except Exception as e:
            if strays.left():
                raise SessionExpired("the tab was sent to another site") from None
            if looks_signed_out(page):
                raise SessionExpired("signed out")
            log.info("no PDF for a document (%s)", type(e).__name__)
            return False
        if strays.left():
            # What it was answered before the tab left is not taken.
            raise SessionExpired("the tab was sent to another site")
    if not body.startswith(b"%PDF"):
        return False
    return delivery.place(body, out_path).ok


# ---------------------------------------------------------------------------
# Diagnose survey. Read-only and on the page the person left open. Nothing
# is followed, pressed or downloaded, no screenshot is taken. What it keeps
# is counts, yes-or-no flags and fixed labels, and no word the page shows:
# a heading or a control can be a family member's name, and a title, an id
# or an address can name a document.
# ---------------------------------------------------------------------------
_DOCUMENT_PAGE = re.compile(r"/web-app/document/" + _ID + "/" + _ID + r"/?\Z")


def _kind_of_page(url: str) -> str:
    """Which page of the web app this is, in a fixed label."""
    path = urlsplit(url or "").path.rstrip("/")
    if _DOCUMENT_PAGE.match(path + "/"):
        return "one document"
    if path == "/web-app/document":
        return "the documents list"
    if path == "/web-app/timeline":
        return "the timeline"
    return "another page of the site"


def _page_summary(page) -> dict:
    out = {"on_site": False, "page": "(not on ottonova's site)"}
    try:
        url = page.url or ""
        out["on_site"] = is_safe_url(url)
        if out["on_site"]:
            out["page"] = _kind_of_page(url)
    except Exception:
        out["on_site"] = False
    if not out["on_site"]:
        # Nothing is read off a page of another site.
        return out
    try:
        out["headings"] = len(page.locator("h1, h2, h3").all_inner_texts())
    except Exception:
        out["headings"] = 0
    controls = {}
    safe = 0
    for role in ("link", "button", "tab", "menuitem"):
        count = 0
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
                count += 1
                safe += 1 if is_safe_control(text) else 0
        except Exception:
            pass
        controls[role] = count
    out["controls"] = controls
    out["safe_controls"] = safe
    try:
        out["password_fields"] = page.locator("input[type='password']").count()
    except Exception:
        pass
    return out


def survey(page, dwell_ms: int = 2000) -> dict:
    """What the page the person left open looks like, without following,
    pressing or downloading anything, as counts and fixed labels."""
    report = {"pages": [], "responses": [], "mapped": True}
    try:
        page.wait_for_timeout(dwell_ms)
    except Exception:
        pass
    report["pages"].append(_page_summary(page))
    return report
