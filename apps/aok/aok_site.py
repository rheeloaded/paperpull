"""AOK's site, as far as this first shell knows it.

When the site changes, repair this file only.

STATUS, NOT BUILT (#303). This is the shell a tester signs in with and
Records in. It opens Meine AOK, the online branch every regional AOK
shares, in a browser profile of its own, the person signs in there
themselves, and Record and Diagnose watch the tab they leave open. Which
page is the postbox, whether it pages, how a letter, a certificate and a
notice are told apart, whether one sign-in shows the documents of family
members too, and how a document's PDF arrives are not known, and nothing
here guesses at them. Discover and every download raise NotBuilt, which
says to Record one trip to a document, since a recording is what the real
app is written from (docs/testing-a-provider.md).

What this shell does know is how to tell a sign-in page, by the usual words
of a sign-in address or a password field. The request names only Meine
AOK's address, meine.aok.de, whose root shows a sign-in or the person's
overview alike and so says nothing by itself. It knows no shape of a
signed-in page, so it never says a session is signed in. That waits for
the recording.

SAFETY. A statutory health insurer's portal, where a press can send a sick
note, submit a bill for a refund, apply for a benefit, a card or family
insurance, change a tariff, the bank details or the address, cancel a
membership, or grant someone access to the electronic patient record.
  Strictly READ-ONLY, and in this shell nothing is pressed at all. No
  function here clicks, types, selects, submits a form or confirms a
  dialog. The one navigation is opening Meine AOK, in a tab this run
  opened itself, when no tab of the person's is on its site. The guard
  below is what Record marks each control a person pressed against, and
  what the real build will hold every press to. Every host but
  meine.aok.de and its subdomains is refused, so the regional AOKs' own
  public sites, www.aok.de among them, are not acted on.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.run_reporting import after_sign_in
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("aok_docs.site")

# Every host this app will read from. Anything else is refused. The
# request names meine.aok.de (#303), so it and its subdomains are in, and
# the rest of aok.de, the public pages of every regional AOK, is not.
ALLOWED_HOSTS = ("meine.aok.de",)

BASE = "https://meine.aok.de"
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the address the request names (#303).
    "login": BASE + "/",
}

# Diagnose writes this down, so a survey file says it came from a shell.
NOT_MAPPED = ("AOK is not built yet. This first build only opens "
              "the site for a sign-in, and Record and Diagnose.")


def not_built_words() -> str:
    """What Discover, Pilot, Run All and every download say instead of
    guessing, in the words of where the run is. Plain words, no address,
    nothing from a page."""
    return (
        "AOK is not built yet, so this run lists and downloads "
        "nothing. This first build opens the site for you to sign in, and "
        f"nothing more. To help build it, sign in, then {after_sign_in(record=True)}, "
        "and click your way to one document the way you always do, then stop "
        "the recording. The recording.json it writes in this provider's "
        "Diagnostics folder is what the real app is built from. Read it "
        "through, then attach it to issue #303 on GitHub. Every run but the "
        "sign-in, Record and the support report stops until it is built.")


# The words as a terminal reads them, for anything that wants them without
# asking where the run is.
NOT_BUILT = not_built_words()


class NotBuilt(RuntimeError):
    """Asked for a list or a document this first build cannot read."""

    def __init__(self, what: str = ""):
        super().__init__(not_built_words())
        self.what = what


class SessionExpired(RuntimeError):
    """AOK answered with a sign-in page instead of a document.
    Nothing in this shell raises it yet. The engine stops a run on it."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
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
    """Meine AOK, opened in a tab this run opened itself.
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


# -- what this first build cannot do yet ---------------------------------------

def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every document the postbox lists. Not built, so this refuses rather
    than read a page it does not know."""
    raise NotBuilt("the list of documents")


def download_document(page, *args, **kwargs) -> bool:
    """Save one document. Not built, so this refuses rather than press or
    fetch anything."""
    raise NotBuilt("a document's PDF")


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
                      else "(not on meine.aok.de)")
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
