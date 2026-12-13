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

SAFETY. Read-only. No function here clicks, types, selects or submits. The
page's own writes to anything under a profile, a read mark, a feedback answer,
an upload, are cut off before they leave the browser (block_writes).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from paperpull_core import intake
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
    """The documents page did not give a whole list."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts."""
    return _host_allows(url, ALLOWED_HOSTS)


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

def _is_write(method: str, url: str) -> bool:
    """A request that changes something of the person's: anything but a read
    to an address under a profile. Signing in and renewing the session have
    no profile in their address and pass."""
    path = urlsplit(url or "").path
    return (method or "").upper() not in _READS and "/api/" in path and "/profiles/" in path


def _refuse_writes(route) -> None:
    request = route.request
    if _is_write(request.method, request.url):
        log.info("Stopped a %s the page tried to send", request.method)
        route.abort()
    else:
        route.continue_()


def block_writes(page) -> None:
    """Cut off the page's own writes while this app drives it. Opening a
    document can make the page mark it read; it does not get to."""
    page.route(re.compile(r"^https://(www|app)\.ottonova\.de/api/"), _refuse_writes)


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


def settlements(documents: List[dict]) -> List[dict]:
    """The settlements among the documents the site listed. One with no id or
    no date the app can read refuses the whole list rather than be left out."""
    found = []
    for doc in documents:
        if not isinstance(doc, dict):
            raise ListUnread("a listed document was not a record")
        if doc.get("category") != "from_insurance" or doc.get("type") not in SETTLEMENT_TYPES:
            continue
        ident = str(doc.get("id") or "")
        day = _day(doc.get("created"))
        if not _ID_RE.match(ident) or not day:
            raise ListUnread("a settlement had no id or date the app could read")
        found.append({"document_id": ident, "date": day,
                      "title": str(doc.get("name") or ""),
                      "kind_words": SETTLEMENT_TYPES[doc["type"]]})
    return found


def claim_links(claims: List[dict], documents: List[dict]) -> Dict[str, List[dict]]:
    """For each settlement, the claims it answered: the invoice each started
    from and the amounts, as the site gives them."""
    by_id = {str(d.get("id")): d for d in documents if isinstance(d, dict)}
    links: Dict[str, List[dict]] = {}
    for claim in claims:
        if not isinstance(claim, dict):
            continue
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
        for settlement in claim.get("resolution_documents") or []:
            links.setdefault(str(settlement), []).append(entry)
    return links


def read_listing(page, timeout_ms: int = 45000) -> dict:
    """Open the documents page and keep what it was answered. Returns
    {profile_id, documents, claims}."""
    seen: Dict[str, object] = {}
    refused = []

    def watch(response):
        try:
            url = response.url
            parts = urlsplit(url)
            if not is_safe_url(url) or parts.query or response.request.method != "GET":
                return
            for name, pattern in (("documents", _DOCUMENTS_PATH), ("claims", _CLAIMS_PATH)):
                match = pattern.search(parts.path)
                if match:
                    if response.status == 200:
                        seen[name] = (match.group(1), response)
                    else:
                        refused.append(response.status)
        except Exception:
            pass

    page.on("response", watch)
    try:
        page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=30000)
        waited = 0
        while len(seen) < 2 and waited < timeout_ms:
            page.wait_for_timeout(250)
            waited += 250
    finally:
        page.remove_listener("response", watch)
    if len(seen) < 2:
        # A session that has ended is sent off the documents page.
        here = urlsplit(page.url or "").path
        if (looks_signed_out(page) or not here.startswith("/web-app/document")
                or 401 in refused or 403 in refused):
            raise SessionExpired("signed out")
        raise ListUnread("the documents page did not answer with both lists")
    profile, documents = seen["documents"]
    documents = intake.json_of(documents)
    claims = intake.json_of(seen["claims"][1])
    if not isinstance(documents, list) or not isinstance(claims, list) or not documents:
        raise ListUnread("the documents page answered with something other than a list")
    return {"profile_id": profile, "documents": documents, "claims": claims}


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every settlement the site lists, newest first, with its claims. `keep`
    takes a date and says whether the run wants it."""
    listing = read_listing(page)
    links = claim_links(listing["claims"], listing["documents"])
    found = settlements(listing["documents"])
    for doc in found:
        doc["profile_id"] = listing["profile_id"]
        doc["claims"] = links.get(doc["document_id"], [])
    if keep is not None:
        found = [d for d in found if keep(d["date"])]
    return sorted(found, key=lambda d: (d["date"], d["document_id"]), reverse=True)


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
    wanted = f"/documents/{document_id}/aggregate-pdf"

    def is_the_pdf(response) -> bool:
        return (response.status == 200 and response.request.method == "GET"
                and is_safe_url(response.url)
                and urlsplit(response.url).path.endswith(wanted))

    try:
        with page.expect_response(is_the_pdf, timeout=timeout_ms) as answer:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        body = intake.body(answer.value)
    except Exception as e:
        if looks_signed_out(page):
            raise SessionExpired("signed out")
        log.info("no PDF for a document (%s)", type(e).__name__)
        return False
    if not body.startswith(b"%PDF"):
        return False
    delivery.place(body, out_path)
    return out_path.is_file()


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
                      else "(not on www.ottonova.de)")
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
    report = {"pages": [], "responses": [], "mapped": True}
    try:
        page.wait_for_timeout(dwell_ms)
    except Exception:
        pass
    report["pages"].append(_page_summary(page))
    return report
