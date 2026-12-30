"""Read the BBVA web Postfach and existing PDF attachments."""
from __future__ import annotations

import logging
import random
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Optional
from urllib.parse import urlsplit


from paperpull_core import shared_folder
from paperpull_core import failure
from paperpull_core import intake
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.urls import join as _join
from paperpull_core.words import Fixed

log = logging.getLogger("bbva_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("www.bbva.de", "web.bbva.de")

BASE = "https://web.bbva.de"
URLS = {
    "home": BASE + "/index.html",
    "login": "https://www.bbva.de/nimbus/signin.html",
    "documents": BASE + "/index.html#inbox/messages",
}


class SessionExpired(RuntimeError):
    """The document API needs the user to sign in again."""


class ListStopped(RuntimeError):
    """A list could not be read whole. A run that reads the list again while
    it downloads stops once with the list unread
    (listing.read_again_stopped), since every document after it reads the
    same list.

    `code` names the check that stopped it, in fixed words of this file's own
    and never the page's, for the run to say and a failure file to carry
    (failure.list_code)."""

    def __init__(self, why: str = "", *, code: str = ""):
        super().__init__(why or code)
        self.code = code


class NoFile(RuntimeError):
    """The bank lists a document and gives no PDF for it, an HTTP error for
    that one file, no download ticket, or an answer that is not a PDF. Only
    that document fails, and the run goes on to the next, as DKB's does. It
    was ListStopped, which ended every run at the first such document, and
    since runs go newest first nothing older was ever saved."""


class NotToldApart(RuntimeError):
    """A fresh list cannot uniquely identify a document."""


class NotOpened(NotToldApart):
    """A document of a row the list does not show as read, so it is not
    opened, said in words of its own."""


# What a listed document not opened says, in its record's notes once.
NOT_OPENED_UNREAD = ("The Postfach now shows this message as unread, so it is not opened. "
                     "Open it first in the BBVA Postfach, then run again.")
NOT_OPENED_UNKNOWN = ("The Postfach list does not say this message is read, so it is not "
                      "opened. Open it first in the BBVA Postfach, then run again.")


class NoReadFlag(ListStopped):
    """No row of the Postfach list says whether it is read, so no message
    was opened. A list stop, so every reader of the list stops at it, and
    Discover says it in words of its own."""


# Whether a message is read, as its own list row says. Asking the bank for a
# message's detail or its PDF may mark it read, and PaperPull only reads,
# so a message is opened only when its row says the bank already shows it
# read (PR #218, the rule Scalable Capital got on 2026-11-17). Each name is
# compared whole and in any case, so readDate, isReadOnly or unreadCount
# are no flag at all.
READ = "read"
UNREAD = "unread"
UNKNOWN = "unknown"

# A field that is True when the message is read.
FLAG_READ = "read"
FLAG_IS_READ = "isread"
FLAG_READED = "readed"
FLAG_IS_READED = "isreaded"
FLAG_VIEWED = "viewed"
FLAG_SEEN = "seen"
FLAG_OPENED = "opened"
TRUE_MEANS_READ = frozenset((FLAG_READ, FLAG_IS_READ, FLAG_READED, FLAG_IS_READED,
                             FLAG_VIEWED, FLAG_SEEN, FLAG_OPENED))

# A field that is True when the message is unread.
FLAG_UNREAD = "unread"
FLAG_IS_UNREAD = "isunread"
TRUE_MEANS_UNREAD = frozenset((FLAG_UNREAD, FLAG_IS_UNREAD))

# A status field, read or unread only when its value is exactly one of the
# words below, in any case and with nothing around it.
FLAG_STATUS = "status"
FLAG_READ_STATUS = "readstatus"
STATUS_FIELDS = frozenset((FLAG_STATUS, FLAG_READ_STATUS))
# Opened and viewed are not read words. A status of OPENED, as against
# CLOSED, can be an open thread rather than a read message, so they fail
# closed, while the true or false fields of those names still count.
STATUS_READ = "read"
STATUS_SEEN = "seen"
READ_WORDS = frozenset((STATUS_READ, STATUS_SEEN))
STATUS_UNREAD = "unread"
# A message the bank calls new is one nobody has opened yet.
STATUS_NEW = "new"
STATUS_UNOPENED = "unopened"
STATUS_UNSEEN = "unseen"
UNREAD_WORDS = frozenset((STATUS_UNREAD, STATUS_NEW, STATUS_UNOPENED, STATUS_UNSEEN))

FLAG_NAMES = TRUE_MEANS_READ | TRUE_MEANS_UNREAD | STATUS_FIELDS

# The field names a read flag may go by, in English, Spanish and German,
# every name read_state reads among them. Diagnose writes each of these as
# itself (words.Fixed), with only the type of what a row holds under it
# and, for true or false, how many rows are each, never a value, since most
# of them are off the shared word list and list_fields shows them as their
# shape. Only the names read_state reads decide anything.
FLAG_CANDIDATES = (
    "read",
    "isRead",
    "readed",
    "isReaded",
    "viewed",
    "seen",
    "opened",
    "unread",
    "isUnread",
    "status",
    "readStatus",
    "isViewed",
    "isSeen",
    "isOpened",
    "readFlag",
    "readState",
    "readIndicator",
    "markRead",
    "markedRead",
    "isMarkedRead",
    "flagRead",
    "isNew",
    "new",
    "state",
    "messageStatus",
    "readDate",
    "readAt",
    "lastRead",
    "marked",
    "leido",
    "leida",
    "isLeido",
    "indLeido",
    "indicadorLeido",
    "noLeido",
    "visto",
    "isVisto",
    "lectura",
    "estado",
    "estadoLectura",
    "nuevo",
    "gelesen",
    "ungelesen",
    "istGelesen",
    "gelesenAm",
    "neu",
)

# The JSON types a candidate's value is written as.
_TYPES = ("boolean", "null", "number", "object", "string")


def read_state(fields) -> str:
    """READ, UNREAD or UNKNOWN for one list row's fields, a dict of its
    field names and values. Only a recognized name counts, and only with a
    boolean value (a status field, a word of READ_WORDS or UNREAD_WORDS).
    A recognized name with any other value, two flags that disagree, or no
    flag at all is UNKNOWN, and an UNKNOWN row is never opened. Never
    raises."""
    if not isinstance(fields, dict):
        return UNKNOWN
    said = set()
    for key, value in fields.items():
        if not isinstance(key, str) or not key.isascii():
            continue
        name = key.lower()
        if name in TRUE_MEANS_READ or name in TRUE_MEANS_UNREAD:
            if not isinstance(value, bool):
                return UNKNOWN
            said.add(READ if value is (name in TRUE_MEANS_READ) else UNREAD)
        elif name in STATUS_FIELDS:
            word = value.lower() if isinstance(value, str) and value.isascii() else None
            if word in READ_WORDS:
                said.add(READ)
            elif word in UNREAD_WORDS:
                said.add(UNREAD)
            else:
                return UNKNOWN
    return said.pop() if len(said) == 1 else UNKNOWN


def row_state(reads) -> str:
    """READ, UNREAD or UNKNOWN for one row over every read of the list in
    one run, each a dict of its flag fields. A row is READ or UNREAD only
    when every read says the same, so a message the person opened, or
    marked unread again, between two reads is not opened this run."""
    if not isinstance(reads, list) or not reads:
        return UNKNOWN
    states = {read_state(fields) for fields in reads}
    return states.pop() if len(states) == 1 else UNKNOWN


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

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
    r"als\s+gelesen|gelesen\s+markier|\bfreistellungsauftrag\s+(erteilen|anlegen|(ae|ä)ndern)|"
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

# Authentication and OAuth callback pages are never a document list.
LOGIN_URL_MARKERS = ["/nimbus/signin.html", "/login", "/logout"]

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
    if not is_safe_url(url) or any(m in url for m in LOGIN_URL_MARKERS):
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


def _page_summary(page) -> dict:
    out = {"url": "", "title": ""}
    try:
        url = page.url or ""
        out["on_site"] = is_safe_url(url)
        # The path only. A query string or a fragment can carry a session
        # or an account's id.
        out["url"] = (redact(re.split(r"[?#]", url, maxsplit=1)[0]) if out["on_site"]
                      else "(not on web.bbva.de)")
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
    report["listing_counts"] = dict(_summary)
    return report


_API_JS = r"""// Use the same client as the BBVA Postfach. Only GETs to the observed
// list, message and PDF endpoints are issued. Session headers stay here.
async (args) => {
  const portal = "https://web.bbva.de";
  const api = "https://de-net.bbva.com";
  const listPath = "/notifications/v0/virtual-mails";
  const stateKey = "__paperpullBBVAPostfachV1";
  // Set to the raised size on a page whose timing buffer PaperPull raised,
  // by _BUFFER_JS before a load or by a list read once its customers are
  // proven. _TIMINGS_FULL reads the same name.
  const bufferMark = "__paperpullBBVABuffer";
  // The page size asked for. A page with fewer rows than this and no next
  // page is the last, and a full page with no next page says nothing of
  // whether the list goes on, so the list is read again 19 a page (collect).
  const pageSize = 20;
  // An attachment named as one of these is another kind of file, counted
  // and left in the Postfach. Any other name is taken by its bytes.
  const otherFile = /\.(jpe?g|png|gif|bmp|tiff?|heic|webp|docx?|xlsx?|pptx?|odt|ods|rtf|txt|csv|xml|html?|zip|eml|msg)$/i;
  const segment = value => {
    if (typeof value !== "string" || !/^[A-Za-z0-9_-]{1,160}$/.test(value))
      throw new Error("Invalid document identifier");
    return value;
  };
  const fail = message => { throw new Error(message); };
  // The fields that may say whether a message is read, Python's own
  // FLAG_NAMES written out (test_read_flag holds the two equal). Of a row, only these fields' values are passed back, a
  // boolean or a short string as it is and anything else as a shape, and
  // Python alone says whether the row is read (bbva_site.read_state).
  const flagNames = new Set(["isread", "isreaded", "isunread", "opened", "read", "readed", "readstatus", "seen", "status", "unread", "viewed"]);
  const flagsOf = row => {
    const out = {};
    for (const [key, value] of Object.entries(row && typeof row === "object" ? row : {})) {
      if (!flagNames.has(key.toLowerCase())) continue;
      out[key] = typeof value === "boolean" || (typeof value === "string" && value.length <= 32)
        ? value : {shape: value === null ? "null" : typeof value};
    }
    return out;
  };
  // A message is opened, its detail or its PDF asked for, only once Python
  // has named it read (op open). Every other one is refused here too.
  const opened = id => window[stateKey]?.opened?.has(id) === true;
  try {
    if (location.origin !== portal || location.pathname !== "/index.html")
      fail("Open the signed-in BBVA portal");
    if (args.op === "open") {
      // Asked before the portal's client is set up, since it sends
      // nothing. The rows Python read as read, the only ones whose detail or PDF
      // may be asked for in this listing. Any id the list did not hold
      // stops, so nothing is opened by a name from elsewhere.
      const state = window[stateKey];
      if (!state || !Array.isArray(args.ids)) fail("List the Postfach again before downloading");
      for (const id of args.ids) {
        if (typeof id !== "string") fail("List the Postfach again before downloading");
        if (id.startsWith("document:") ? !state.items.has(id) : !state.messages.has(id))
          fail("List the Postfach again before downloading");
        state.opened.add(id);
      }
      return {ok: true};
    }
    // The customers the page's own list requests name, from its resource
    // timings. An entry lands only once its answer has drained, a moment
    // after the page's fetch resolves, so a second customer's entry can
    // land after the first has been seen. The set is taken only once it
    // has stayed the same for args.settle ms, looked at here without any
    // request, and a set that keeps changing past args.bound ms stops.
    const listCustomers = () => {
      const ids = new Set();
      for (const entry of performance.getEntriesByType("resource")) {
        let url;
        try { url = new URL(entry.name); } catch (error) { continue; }
        if (url.origin === api && url.pathname === listPath && !url.username && !url.password &&
            !url.hash && url.searchParams.has("customerId"))
          ids.add(url.searchParams.get("customerId"));
      }
      return [...ids].sort();
    };
    let settled = null;
    if (args.op === "collect" || args.op === "prove") {
      const settle = Number.isFinite(args.settle) && args.settle > 0 ? args.settle : 1500;
      const bound = Number.isFinite(args.bound) && args.bound > settle ? args.bound : settle * 8;
      const began = performance.now();
      let held = JSON.stringify(listCustomers());
      let since = began;
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, Math.min(100, settle)));
        const now = performance.now();
        const ids = listCustomers();
        const key = JSON.stringify(ids);
        if (key !== held) { held = key; since = now; }
        else if (now - since >= settle) { settled = ids; break; }
        if (now - began >= bound) fail("The Postfach list did not hold still on one customer");
      }
      // A page whose timings are full may have dropped a second customer's
      // entry, so its set proves nothing. Without the raised buffer the
      // browser stops at exactly 250, and with it at args.raised. A page
      // whose buffer is raised says so (bufferMark).
      const count = performance.getEntriesByType("resource").length;
      const raised = Number.isFinite(args.raised) && args.raised > 250 ? args.raised : 5000;
      const isRaised = window[bufferMark] === raised;
      if (count >= raised || (!isRaised && count === 250))
        fail("The page holds too many loaded files to count its customers");
      // The set is proven on a page that was not full. Its buffer is raised
      // here, which sends nothing, so the timings of this run's own list,
      // message and PDF requests can never fill it and read as full later.
      if (!isRaised) {
        performance.setResourceTimingBufferSize(raised);
        window[bufferMark] = raised;
      }
    }
    const assets = performance.getEntriesByType("resource").map(entry => new URL(entry.name));
    // The portal's own client is in a webpack chunk named /js/icon-<build
    // hash>.js (icon-gr<hash> on older builds), which exports its set-up as
    // i and the client as r. Current builds fill r only when i() runs, so a
    // chunk cannot be told by r's value before its set-up. Short names like
    // i and r are common in minified chunks, so the chunk is taken only
    // when exactly one of the page's icon chunks exports i as a function
    // and an export named r. A second one says the client is unavailable
    // rather than call another chunk's i(). The client is r.aso on older
    // builds and r itself on current ones.
    const candidates = [...new Set(assets.filter(url => url.origin === portal && !url.search &&
      /^\/js\/icon-[A-Za-z0-9_-]+\.js$/.test(url.pathname)).map(url => url.pathname))];
    const modules = [];
    for (const path of candidates) {
      let loaded = null;
      try { loaded = await import(path); } catch (error) { continue; }
      if (typeof loaded?.i === "function" && "r" in loaded) modules.push(loaded);
    }
    if (modules.length !== 1) fail("The BBVA portal client is unavailable");
    try { modules[0].i(); } catch (error) { fail("The BBVA portal client is unavailable"); }
    const client = modules[0].r;
    const requestClient = client?.aso ?? client;
    if (typeof requestClient?.request !== "function") fail("The BBVA portal client is unavailable");

    const allowed = url => url.origin === api && !url.username && !url.password && !url.hash &&
      (url.pathname === listPath ||
        (!url.search && /^\/(?:announcements\/V01\/[A-Za-z0-9_-]{1,160}\/(?:pdf\/)?|bankingVirtualMails\/V02\/[A-Za-z0-9_-]{1,160}\/bankingVirtualDocument\/)$/.test(url.pathname)));
    // A 401 or a 403 on the list is a sign-out. On one message or one PDF
    // it is that one's refusal, and Python reads the list again before it
    // lets that one fail alone (bbva_site.download_document), so a session
    // that ended shows there. Taken as a sign-out, a bank that refuses one
    // document ended every run at it, and nothing older was ever saved.
    const ask = async (url, isDownload = false, listing = false) => {
      if (!allowed(url)) fail("The Postfach request is outside the allowed endpoints");
      try {
        const answer = await requestClient.request({url: url.href, method: "GET", isDownload});
        // A dated window with no messages can return an empty HTTP 204.
        // On a continuation page it would leave the listing unproven.
        if (answer?.xhr?.status === 204 && listing && url.searchParams.has("fromSentDate") &&
            url.searchParams.get("paginationKey") === "000000000-0") return {data: []};
        if (answer?.xhr?.status !== 200) fail("The Postfach did not return the requested data");
        return answer.model;
      } catch (error) {
        if ([401, 403].includes(error?.xhr?.status))
          fail(listing ? "SESSION_EXPIRED" : "The Postfach refused this document");
        throw error;
      }
    };
    // Every customer the page's own list requests name, once that set has
    // held still (settled above). One sign-in may hold several, and only
    // one has been seen, so more than one is refused rather than read the
    // first alone, and an empty one is never asked for.
    const firstPage = (size = pageSize, period = null) => {
      const customers = settled || [];
      if (!customers.length) fail("Open the BBVA Postfach and wait for the list");
      if (customers.length > 1) fail("The sign-in shows more than one customer");
      if (!customers[0]) fail("Open the BBVA Postfach and wait for the list");
      const first = new URL(listPath, api);
      first.search = new URLSearchParams({customerId: customers[0],
        paginationKey: "000000000-0", pageSize: String(size)});
      // A period's sent dates and nothing else. A participant filter could
      // leave out what a co-holder or an authorized person was sent.
      if (period) {
        first.searchParams.set("fromSentDate", period[0]);
        first.searchParams.set("toSentDate", period[1]);
      }
      return first;
    };
    const readPdf = async model => {
      const blob = model instanceof Blob ? model : model?.tmpFile?.blob;
      if (!(blob instanceof Blob)) fail("The Postfach did not return a PDF");
      const bytes = await ppBlob(blob);
      if (String.fromCharCode(...bytes.subarray(0, 5)) !== "%PDF-")
        fail("The Postfach did not return a PDF");
      let binary = "";
      for (let at = 0; at < bytes.length; at += 32768)
        binary += String.fromCharCode(...bytes.subarray(at, at + 32768));
      return btoa(binary);
    };

    // A message PDF's link, resolved against the API's own origin the way
    // the portal's client resolves it, then checked, https on
    // de-net.bbva.com, its default port, no query or fragment, the path
    // /announcements/V01/<id>/pdf/, and kept as that one path. Any spelling
    // of that address is the same document, and any other stops the list.
    // The same rule as Python's canonical_file, so what the page takes is
    // what Python keeps.
    const filePath = /^\/announcements\/V01\/[A-Za-z0-9_-]{1,160}\/pdf\/$/;
    const canonical = file => {
      if (typeof file !== "string" || !file) fail("A listed PDF has an unexpected address");
      let url;
      try { url = new URL(file, api + "/"); } catch (error) { fail("A listed PDF has an unexpected address"); }
      if (url.protocol !== "https:" || url.hostname !== "de-net.bbva.com" || url.port !== "" ||
          url.username || url.password || url.search || url.hash || !filePath.test(url.pathname) ||
          !allowed(url))
        fail("A listed PDF has an unexpected address");
      return url.pathname;
    };
    const link = file => api + canonical(file);

    if (args.op === "download") {
      const item = window[stateKey]?.items?.get(args.id);
      if (!item) fail("List the Postfach again before downloading");
      const owner = String(args.id).startsWith("document:") ? String(args.id) : String(args.id).split(":")[1];
      if (!opened(owner)) fail("The Postfach does not show this message as read");
      if (item.refused) fail("The Postfach named no PDF for this message");
      if (item.message) {
        const detail = await ask(new URL("/announcements/V01/" + item.message + "/", api));
        const attachment = detail?.attachments?.[item.index];
        const data = attachment?.contentFile;
        if (attachment?.name !== item.name || typeof data !== "string" || !data.startsWith("JVBERi0"))
          fail("The Postfach did not return a PDF");
        if (data.length > Math.ceil(ppLimit / 3) * 4) throw ppOver(data.length);
        return {ok: true, data};
      }
      return {ok: true, data: await readPdf(await ask(new URL(item.url), true))};
    }
    if (args.op === "detail") {
      // One message's attachments, asked for only for a message this
      // install has not read before (bbva_site.listed_rows). Its PDFs, its
      // other files and anything that cannot be read are each said, never
      // left out quietly.
      const state = window[stateKey];
      const id = segment(args.id);
      if (!state?.messages?.has(id)) fail("List the Postfach again before downloading");
      if (!opened(id)) fail("The Postfach does not show this message as read");
      let detail;
      try {
        detail = await ask(new URL("/announcements/V01/" + id + "/", api));
      } catch (error) {
        if (ppRefused(error)) throw error;
        // A 404, a 500, a refusal or an answer that is not the detail. That
        // message is a row that fails, said, and asked for again next run,
        // and Python reads the list again (op prove) before the rest goes
        // on, so a session that ended shows as one.
        state.items.set("message:" + id, {refused: true});
        return {ok: true, refused: true, unanswered: true, attachments: []};
      }
      if (!detail || typeof detail !== "object") {
        state.items.set("message:" + id, {refused: true});
        return {ok: true, refused: true, unanswered: true, attachments: []};
      }
      // No attachments key at all could be a renamed field as well as a
      // message without one, so that message is a row that fails, said.
      // A key the bank sends as null says there is none.
      if (!("attachments" in detail)) {
        state.items.set("message:" + id, {refused: true});
        return {ok: true, refused: true, attachments: []};
      }
      if (detail.attachments !== null && !Array.isArray(detail.attachments))
        fail("The Postfach did not return the attachments");
      const out = [];
      for (const [index, attachment] of (detail.attachments || []).entries()) {
        const key = "message:" + id + ":" + index;
        const name = typeof attachment?.name === "string" ? attachment.name.trim() : "";
        const content = attachment?.contentFile;
        const inline = typeof content === "string" && content.length > 0;
        const file = typeof attachment?.file === "string" && attachment.file ? attachment.file : null;
        if (!name) {
          state.items.set(key, {refused: true});
          out.push({index, name: "", kind: "refused"});
        } else if (inline && content.startsWith("JVBERi0")) {
          state.items.set(key, {message: id, index, name: attachment.name});
          out.push({index, name: attachment.name, kind: "pdf", file: null});
        } else if (inline || (otherFile.test(name) && !/\.pdf$/i.test(name))) {
          // Inline bytes that are not a PDF, or a file named as another
          // kind. One named a PDF whose bytes are not one is refused.
          if (/\.pdf$/i.test(name)) {
            state.items.set(key, {refused: true});
            out.push({index, name: attachment.name, kind: "refused"});
          } else out.push({index, name: attachment.name, kind: "other"});
        } else if (file) {
          // A PDF by its name, or a name that says no kind, taken by its
          // bytes at download, which must start %PDF.
          const path = canonical(file);
          state.items.set(key, {url: api + path});
          out.push({index, name: attachment.name, kind: "pdf", file: path});
        } else if (/\.pdf$/i.test(name)) {
          fail("A listed PDF has no download");
        } else {
          state.items.set(key, {refused: true});
          out.push({index, name: attachment.name, kind: "refused"});
        }
      }
      return {ok: true, refused: false, attachments: out};
    }
    if (args.op === "prove") {
      // The list's first page, read to prove the session after one
      // document or one message was refused. What the page holds of the
      // list is left as it is.
      const model = await ask(firstPage(), false, true);
      if (!Array.isArray(model?.data)) fail("The Postfach did not return a complete list");
      return {ok: true};
    }
    if (args.op !== "collect") fail("Unknown Postfach operation");
    // The whole list read from its start, `size` messages a page, with
    // whether it ended on a page as full as asked (true) or a short one.
    const readList = async (size, period) => {
      const first = firstPage(size, period);
      let url = first;
      const seen = new Set();
      const found = new Map();
      for (let n = 0; ; n++) {
        if (n >= 500 || seen.has(url.href)) fail("The Postfach did not return a complete list");
        seen.add(url.href);
        const model = await ask(url, false, true);
        if (!Array.isArray(model?.data))
          fail("The Postfach did not return a complete list");
        // A page longer than asked for is not a page of this read at all,
        // so the bank did not page the way this read counts on.
        if (model.data.length > size) fail("The Postfach did not say whether its list goes on");
        for (const row of model.data) {
          const id = segment(row.id);
          if (found.has(id)) fail("The Postfach repeated a message");
          found.set(id, row);
        }
        const next = model.pagination?.nextPage;
        // Only a short page is known to be the last. A full one with no
        // next page could be a renamed field as well as the end.
        if (!next) return {found, full: model.data.length === size};
        const nextUrl = new URL(next, api);
        const cursor = nextUrl.searchParams.get("paginationKey");
        if (nextUrl.pathname !== listPath || !allowed(nextUrl) || !cursor ||
            nextUrl.searchParams.getAll("paginationKey").length !== 1 ||
            nextUrl.searchParams.get("customerId") !== first.searchParams.get("customerId") ||
            [...nextUrl.searchParams].some(([key, value]) => key !== "paginationKey" &&
              (nextUrl.searchParams.getAll(key).length !== 1 || first.searchParams.get(key) !== value)))
          fail("The next Postfach page has an unexpected address");
        // Some pagination links omit the active filters. Every request
        // after the first keeps the original query and changes only its cursor.
        url = new URL(first);
        url.searchParams.set("paginationKey", cursor);
      }
    };
    // The periods Python names (_archive_periods), newest first, each
    // [fromSentDate, toSentDate, retained]. An older period ends on the day
    // the newer one starts, so a message sent that day is read whatever
    // the bank takes toSentDate to mean. Every retained period, the bank's
    // five years, is read, an empty one too. The first period past them
    // that holds no message ends the read. One that holds messages says
    // the bank kept more than five years, so every period after it is read
    // too, an empty one as well, and messages in the oldest period named
    // stop the list, since what is older is unknown.
    const day = /^\d{4}-\d{2}-\d{2}$/;
    const periods = Array.isArray(args.periods) ? args.periods : [];
    if (!periods.length || periods.some(p => !Array.isArray(p) || p.length !== 3 ||
        !day.test(p[0]) || !day.test(p[1]) || typeof p[2] !== "boolean"))
      fail("The Postfach did not return a complete list");
    // BBVA refused a list request for a second half-year of 184 days and
    // read every first half-year of 181 (MelleD's #292), so no request
    // spans more than args.longest days. A longer period is read as two
    // windows, newer first, the older ending on the day the newer starts,
    // as two half-years meet. The period is called empty or not only after
    // both (last), so the rules below stay those of half-years.
    const longest = Number.isInteger(args.longest) && args.longest >= 2 ? args.longest : 181;
    const windows = periods.flatMap(period => {
      const start = Date.parse(period[0] + "T00:00:00Z");
      const end = Date.parse(period[1] + "T00:00:00Z");
      const days = Math.round((end - start) / 86400000);
      if (!(days >= 0)) fail("The Postfach did not return a complete list");
      if (days <= longest) return [{period, last: true}];
      if (days > 2 * longest) fail("The Postfach did not return a complete list");
      const middle = new Date(start + Math.floor(days / 2) * 86400000).toISOString().slice(0, 10);
      return [{period: [middle, period[1], period[2]], last: false},
              {period: [period[0], middle, period[2]], last: true}];
    });
    const messages = new Map();
    const flagsById = new Map();
    const periodOf = new Map();
    let reached = null;
    let older = false;
    // A wait of args.gap ms, a random time between its two ends, before
    // every window after the first, so the list is not asked for in one
    // burst. The pages of one window follow each other as before.
    const gap = Array.isArray(args.gap) && args.gap.length === 2 &&
      args.gap.every(ms => Number.isFinite(ms) && ms >= 0 && ms <= 10000) && args.gap[0] <= args.gap[1]
      ? args.gap : [1000, 2000];
    let fresh = 0;
    for (const [index, {period, last}] of windows.entries()) {
      if (index > 0 && gap[1] > 0)
        await new Promise(resolve => setTimeout(resolve, gap[0] + Math.random() * (gap[1] - gap[0])));
      const first = await readList(pageSize, period);
      let again = null;
      if (first.full) {
        // A last page of exactly 20 with no next page. The period is read
        // once more from its start, 19 a page, which ends on a short page
        // unless the period holds a multiple of 380. That short page is
        // the end, and only when the second read holds the very same
        // messages. A bank that ignores 19, a renamed next field and a
        // list that changed between the reads each stop.
        again = await readList(pageSize - 1, period);
        if (again.full) fail("The Postfach did not say whether its list goes on");
        if (again.found.size !== first.found.size ||
            [...first.found.keys()].some(id => !again.found.has(id)))
          fail("The Postfach list changed while it was read");
      }
      for (const [id, row] of first.found) {
        const reads = again ? [row, again.found.get(id)] : [row];
        if (messages.has(id)) {
          // Read again only on the day this period shares with the newer
          // one, give or take a day for the bank's time zone. Any other
          // repeat is a bank that did not filter by these dates.
          const sent = typeof row?.sendDate === "string" && day.test(row.sendDate.slice(0, 10))
            ? Date.parse(row.sendDate.slice(0, 10) + "T00:00:00Z") : NaN;
          const edge = Date.parse(period[1] + "T00:00:00Z");
          if (periodOf.get(id) !== index - 1 || !(Math.abs(sent - edge) <= 86400000))
            fail("The Postfach repeated a message");
          flagsById.get(id).push(...reads);
          continue;
        }
        messages.set(id, row);
        flagsById.set(id, reads);
        periodOf.set(id, index);
        fresh++;
      }
      if (!last) continue;
      if (!period[2]) {
        if (index === windows.length - 1) {
          if (!fresh) reached = period[0];
        } else if (fresh) older = true;
        else if (!older) { reached = period[0]; break; }
      }
      fresh = 0;
    }
    if (reached === null) fail("The Postfach goes back further than PaperPull reads");
    const items = new Map();
    const rows = [];
    const listed = [];
    const known = args.known && typeof args.known === "object" ? args.known : {};
    // Each row's flags from every read of the list, so Python opens only a
    // row every read says is read, and the names of the rows' fields, never
    // their values, for Diagnose.
    const fieldNames = new Set();
    for (const reads of flagsById.values())
      for (const row of reads)
        for (const key of Object.keys(row && typeof row === "object" ? row : {}))
          if (/^[A-Za-z0-9_]{1,64}$/.test(key) && fieldNames.size < 200) fieldNames.add(key);
    // Python's FLAG_CANDIDATES, in lower case (test_read_flag holds the two
    // equal). For each one a row of the first read holds, the JSON types
    // held under it and how many rows hold true and false, never a value
    // (bbva_site.candidate_answer is the same rule).
    const candidateNames = ["estado", "estadolectura", "flagread", "gelesen", "gelesenam", "indicadorleido", "indleido", "isleido", "ismarkedread", "isnew", "isopened", "isread", "isreaded", "isseen", "istgelesen", "isunread", "isviewed", "isvisto", "lastread", "lectura", "leida", "leido", "marked", "markedread", "markread", "messagestatus", "neu", "new", "noleido", "nuevo", "opened", "read", "readat", "readdate", "readed", "readflag", "readindicator", "readstate", "readstatus", "seen", "state", "status", "ungelesen", "unread", "viewed", "visto"];
    const flagSeen = {};
    for (const row of messages.values()) {
      // A row counts once under a name, true or false, however many of its
      // keys spell that name (leido and LEIDO).
      const counted = new Set();
      for (const [key, value] of Object.entries(row && typeof row === "object" ? row : {})) {
        const name = key.toLowerCase();
        if (!candidateNames.includes(name)) continue;
        const seen = flagSeen[name] || (flagSeen[name] = {types: [], true: 0, false: 0});
        const type = value === null ? "null" : typeof value === "boolean" ? "boolean" :
          typeof value === "number" ? "number" : typeof value === "string" ? "string" : "object";
        if (!seen.types.includes(type)) seen.types.push(type);
        if (typeof value === "boolean" && !counted.has(name + ":" + value)) {
          counted.add(name + ":" + value);
          if (value) seen.true++; else seen.false++;
        }
      }
    }
    // MARCONI rows, each by its date and subject, named for the person to
    // download by hand (bbva_docs discover).
    const byHand = [];
    for (const [id, row] of messages) {
      const flags = flagsById.get(id).map(flagsOf);
      if (row.origin === "CORRESPONDENCE") {
        const doc = segment(row.document?.id);
        const key = "document:" + doc;
        if (items.has(key)) {
          // A document another row names too. It is opened only when every
          // row naming it says read, so its flags are all of theirs.
          rows.find(r => r.item_id === key).flags.push(...flags);
          continue;
        }
        items.set(key, {url: api + "/bankingVirtualMails/V02/" + doc + "/bankingVirtualDocument/"});
        rows.push({item_id: key, title: row.subject, date: row.sendDate, flags});
      } else if (row.origin === "MARCONI") {
        // A kind of document with no PDF address PaperPull has seen work,
        // and a row of it may carry no document id. It is never asked for
        // and no address is guessed for it. It is named to the person to
        // download from the Postfach by hand, and opens nothing here.
        byHand.push({date: typeof row.sendDate === "string" ? row.sendDate : "",
                     title: typeof row.subject === "string" ? row.subject : ""});
      } else if (row.origin === "COMMUNICATION") {
        // A message's attachments are not asked for here. One read before
        // is taken from what this install kept of it (args.known), so its
        // detail is never asked for again, and any other is asked for one
        // at a time by the detail operation.
        for (const spec of Array.isArray(known[id]) ? known[id] : []) {
          if (!Number.isInteger(spec?.index) || typeof spec?.name !== "string")
            fail("The Postfach did not return the attachments");
          // Only the message id and attachment index for an inline PDF,
          // so the list does not hold the whole archive in memory.
          items.set("message:" + id + ":" + spec.index, spec.file ? {url: link(spec.file)} :
            {message: id, index: spec.index, name: spec.name});
        }
        listed.push({id, title: row.subject, date: row.sendDate, flags});
      } else {
        fail("The Postfach returned an unknown message type");
      }
    }
    window[stateKey] = {items, messages: new Set(listed.map(m => m.id)), opened: new Set()};
    return {ok: true, rows, messages: listed, fields: [...fieldNames].sort(), candidates: flagSeen,
      reached, byHand};
  } catch (error) {
    if (ppRefused(error)) throw error;
    const message = String(error?.message || "");
    const fixed = [
      "Invalid document identifier", "Open the signed-in BBVA portal", "The BBVA portal client is unavailable",
      "The Postfach request is outside the allowed endpoints", "The Postfach did not return the requested data",
      "The Postfach did not return a PDF", "List the Postfach again before downloading", "Unknown Postfach operation",
      "Open the BBVA Postfach and wait for the list", "The Postfach did not return a complete list",
      "The Postfach repeated a message", "The next Postfach page has an unexpected address",
      "The Postfach did not return the attachments", "A listed PDF has no download",
      "A listed PDF has an unexpected address", "The Postfach returned an unknown message type",
      "The Postfach named no PDF for this message", "The sign-in shows more than one customer",
      "The Postfach did not say whether its list goes on", "The Postfach refused this document",
      "The Postfach list changed while it was read", "The Postfach does not show this message as read",
      "The Postfach list did not hold still on one customer",
      "The page holds too many loaded files to count its customers",
      "The Postfach goes back further than PaperPull reads"
    ];
    return {ok: false, expired: message === "SESSION_EXPIRED",
      error: fixed.includes(message) ? message : "The BBVA Postfach request failed"};
  }
}
"""
# How long the customers the page's list requests name must stay the same
# before they are read, and how long they may keep changing before the list
# stops, in ms, measured on the page. A list request's timing entry lands a
# moment after its answer, so a second customer can show after the first
# has been seen (#218).
_SETTLE_MS = 1500
_SETTLE_BOUND_MS = 10000

_cache = None
_summary = {}
# The names of the list rows' fields at the last list read, never their
# values, for Diagnose (list_fields).
_fields = []
# What the last list read held under each flag candidate (candidate_answer).
_candidates = {}
# The rows of the last list read that were not opened, by "message:<id>" or
# "document:<doc>", UNREAD or UNKNOWN, so a document of theirs is said as
# such (resolve_item).
_not_opened = {}


# The years BBVA keeps the Postfach, every one of them read on every run,
# and the years back the read may go while older half-years still hold
# messages. An archive still holding messages that far back stops the list.
_RETAINED_YEARS = 5
_OLDEST_YEARS = 25
# The wait between two date windows of one list read, in ms, a random time
# between the two, measured on the page.
_PERIOD_GAP_MS = (1000, 2000)
# The most days one list request's dates may span. BBVA refused a second
# half-year of 184 days and read first half-years of 181 (#292), so a longer
# half-year, a leap year's first one of 182 too, is read as two windows on
# the page.
_LONGEST_DAYS = 181


def _half_start(day):
    return date(day.year, 1 if day.month <= 6 else 7, 1)


def _archive_periods(today=None):
    """The calendar half-years the Postfach is read in, newest first, each
    (fromSentDate, toSentDate, retained). The newest ends today, and each
    older one ends on the day the newer one starts, so a message sent that
    day is read whether the bank reads toSentDate as that whole day or as
    its midnight. Retained says the half-year reaches into the bank's five
    years. The half-years go back to 1 January twenty-five years ago.
    Today is the bank's, central European standard time, so a run in a time
    zone behind it does not end the newest half-year a day early."""
    today = today or (datetime.now(timezone.utc) + timedelta(hours=1)).date()
    oldest = date(today.year - _RETAINED_YEARS, today.month, 1)
    floor = date(today.year - _OLDEST_YEARS, 1, 1)
    start = _half_start(today)
    periods = [(start.isoformat(), today.isoformat(), True)]
    while start > floor:
        older = _half_start(start - timedelta(days=1))
        periods.append((older.isoformat(), start.isoformat(), start > oldest))
        start = older
    return periods


# Every reason the in-page script (_API_JS) fails with, a status left off.
_BRIDGE_WORDS = frozenset((
    "A listed PDF has an unexpected address",
    "A listed PDF has no download",
    "Invalid document identifier",
    "List the Postfach again before downloading",
    "Open the BBVA Postfach and wait for the list",
    "Open the signed-in BBVA portal",
    "The BBVA portal client is unavailable",
    "The Postfach did not return a PDF",
    "The Postfach did not return a complete list",
    "The Postfach did not return the attachments",
    "The Postfach did not return the requested data",
    "The Postfach did not say whether its list goes on",
    "The Postfach does not show this message as read",
    "The Postfach goes back further than PaperPull reads",
    "The Postfach list changed while it was read",
    "The Postfach list did not hold still on one customer",
    "The Postfach named no PDF for this message",
    "The Postfach repeated a message",
    "The Postfach request is outside the allowed endpoints",
    "The Postfach returned an unknown message type",
    "The next Postfach page has an unexpected address",
    "The page holds too many loaded files to count its customers",
    "The sign-in shows more than one customer",
    "Unknown Postfach operation",
))


def _bridge_stop(stop, why: str, code: str = ""):
    """`stop` for `why`, with its fixed words when it is a list stop."""
    return stop(why, code=code or why) if stop is ListStopped else stop(why)


def _execute(page, operation, stop=ListStopped, **values):
    """The in-page bridge's answer to one operation. A signed-out answer
    raises SessionExpired, and any other failure raises `stop`, ListStopped
    for the list and NoFile for one document's download."""
    if not is_safe_url(page.url or ""):
        raise SessionExpired("Open the signed-in BBVA tab.")
    if operation == "collect":
        values["periods"] = [list(period) for period in _archive_periods()]
        values["gap"] = list(_PERIOD_GAP_MS)
        values["longest"] = _LONGEST_DAYS
    try:
        result = intake.evaluate(page, _API_JS, {"op": operation, "settle": _SETTLE_MS,
                                                 "bound": _SETTLE_BOUND_MS, "raised": _RAISED_BUFFER,
                                                 **values})
    except intake.TooLarge:
        if stop is ListStopped:
            raise ListStopped(code="The Postfach list exceeded its size limit") from None
        raise
    except Exception:
        raise _bridge_stop(stop, "the in-page document request did not finish") from None
    if not isinstance(result, dict):
        raise _bridge_stop(stop, "the document API answered in an unexpected shape")
    if result.get("expired"):
        raise SessionExpired("Sign in to BBVA again.")
    if not result.get("ok"):
        why = str(result.get("error") or "the document API did not answer")
        # Only words the in-page script itself fails with name the check.
        said = re.sub(r"\s*\d+$", "", why)
        raise _bridge_stop(stop, why, said if said in _BRIDGE_WORDS else "the document API did not answer")
    return result


def is_portal(url: str) -> bool:
    return (is_safe_url(url) and urlsplit(url).hostname == "web.bbva.de"
            and urlsplit(url).path == "/index.html")


_READY_MS = 12000

# The browser keeps 250 resource timings by default, and the portal loads
# more than that before its list request, so the list request (and the
# page's own customerId in it) falls out of what the page can see. This
# raises the buffer on the portal's own origin only, so a frame or a page of
# another site in the same tab keeps the browser's default.
_RAISED_BUFFER = 5000
_BUFFER_JS = ('if (location.origin === "https://web.bbva.de") { '
              'performance.setResourceTimingBufferSize(%d); '
              'window.__paperpullBBVABuffer = %d; }' % (_RAISED_BUFFER, _RAISED_BUFFER))

# Whether the page's timings are full, so an entry after the last may have
# been dropped. The browser's own buffer stops at exactly 250 and the raised
# one at its size. A page PaperPull raised says so in __paperpullBBVABuffer,
# so its 250 is not full. One the portal raised itself holding exactly 250
# reads as full, which costs at most the one reload or a stop, never a list.
_TIMINGS_FULL = r"""
raised => {
  const count = performance.getEntriesByType("resource").length;
  return count >= raised || (window.__paperpullBBVABuffer !== raised && count === 250);
}
"""


def timings_full(page) -> bool:
    """Whether the page's resource timings are full (_TIMINGS_FULL), read
    without moving the page. A second customer's list entry may be among
    those dropped, so a full page does not prove its customers (#218)."""
    try:
        return page.evaluate(_TIMINGS_FULL, _RAISED_BUFFER) is True
    except Exception:
        return False

# The pages already reloaded once for the buffer in this run, by identity.
# A portal whose list still does not show is not reloaded again by any later
# call of the run. The init script lasts while the run is connected, so a
# later run on a tab the person reloaded or signed in again reloads it once
# more.
_reloaded = []


def goto_documents(page):
    """Use the signed-in BBVA tab. The list request proves the session.

    When the list request does not show among the page's resource timings
    in time, and the tab is still the signed-in portal, that one tab is
    reloaded once with a larger timing buffer (_BUFFER_JS). Never a tab of
    another site, never a signed-out one, never one showing a code prompt
    or throttling (detect_security_challenge), and at most once in a run.
    A list request that shows on a page whose timings are full is reloaded
    for the same way, since another customer's request may have been
    dropped. After that one reload the list read itself stops on a page
    still full."""
    try:
        if not is_portal(page.url) or looks_signed_out(page):
            return False
        current = page.url.split("#", 1)[0]
        if page.url.partition("#")[2] != "inbox/messages":
            page.goto(current + "#inbox/messages", wait_until="domcontentloaded", timeout=15000)
        try:
            page.wait_for_function(_MAILBOX_READY, timeout=_READY_MS)
            ready = True
        except Exception:
            ready = False
        if ready and timings_full(page) and not any(seen is page for seen in _reloaded):
            ready = False
        if not ready:
            if (any(seen is page for seen in _reloaded)
                    or not is_portal(page.url) or looks_signed_out(page)
                    or detect_security_challenge(page)):
                return False
            _reloaded.append(page)
            page.add_init_script(_BUFFER_JS)
            page.reload(wait_until="domcontentloaded", timeout=15000)
            page.wait_for_function(_MAILBOX_READY, timeout=_READY_MS)
        return not looks_signed_out(page)
    except Exception:
        return False


_MAILBOX_READY = r"""
() => performance.getEntriesByType("resource").some(entry => {
  const url = new URL(entry.name);
  return url.origin === "https://de-net.bbva.com" &&
    url.pathname === "/notifications/v0/virtual-mails" && url.searchParams.has("customerId");
})
"""


def list_in_view(page) -> bool:
    """Whether the page's own list request shows among its resource
    timings, read without moving the page. Diagnose asks, since it never
    reloads the tab, and a list past the browser's 250 timings is what a
    Login or a Discover reloads the tab for. A page whose timings are full
    does not show it either, since another customer's request may have
    been dropped."""
    try:
        # Nothing is read off a page of another site.
        if not is_portal(page.url):
            return False
        return bool(page.evaluate(_MAILBOX_READY)) and not timings_full(page)
    except Exception:
        return False


def ensure_statements(page):
    return goto_documents(page)


def answers_its_list(page):
    """Whether the Postfach answers its list, read whole, page by page. No
    message's detail is asked for, since the list alone proves the
    session."""
    result = _execute(page, "collect", known={})
    if not isinstance(result.get("rows"), list) or not isinstance(result.get("messages"), list):
        raise ListStopped(code="the document list could not be read")
    return True


def classify(kind, title=""):
    text = str(kind or "") + " " + str(title or "")
    for category, pattern in (
        ("Tax Document", r"steuer|tax|freistellung|verlustbescheinigung|ertr[aä]gnis"),
        ("Credit Card Statement", r"kreditkarte|credit.?card|\bvisa\b"),
        ("Securities Document", r"depot|wertpapier|dividend|fonds|securit"),
        ("Statement", r"kontoausz|statement|tagesgeld|festgeld|zinsabrechnung|rechnungsabschluss"),
        ("Contract Information", r"vertrag|bedingung|vereinbarung|kontoer[öo]ffnung|contract"),
        ("Message", r"mitteilung|nachricht|information|message"),
    ):
        if re.search(pattern, text, re.I):
            return category
    return "Other Document"


def filed_category(row):
    """The category a listed row's document is recorded under. The row's
    own, or the one its kind and title name, except that an Other Document
    whose title says it is a statement is recorded as one
    (bbva_docs._record_statement_doc), as DKB's is. Discover numbers the
    rows by it and a download finds its row by it, so the two read a row as
    the record holds it."""
    category = row.get("category") or classify(row.get("kind"), row.get("title"))
    title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip() or "Statement"
    if category == "Other Document" and re.search(r"statement|kontoauszug", title, re.I):
        return "Statement"
    return category


def title_category(title):
    """The category a listed title is recorded under, the title as the list
    gives it. The record (_normalize) and a Pilot's count (bbva_docs
    App._takes) both ask here, so the two never read one title two ways."""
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


def parse_date(value):
    """A day as the bank means it, YYYY-MM-DD, or "" when it names none.

    A message's receivedTimestamp is a UTC moment, and one received after
    midnight in Berlin is the day before in UTC, so a timestamp with a zone
    is read in Berlin time. A plain day is taken as it is."""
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
                         ("%d.%m.%Y", r"^\d{2}\.\d{2}\.\d{4}(?!\d)"),
                         ("%Y%m%d", r"^\d{8}(?!\d)")):
        match = re.match(pattern, value)
        if not match:
            continue
        try:
            return datetime.strptime(match.group(), fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _normalize(row):
    date = parse_date(row.get("date"))
    if not date or not row.get("title") or not row.get("item_id"):
        raise ListStopped(code="a listed document has no readable date, title or identity")
    account = re.sub(r"\W", "", str(row.get("account") or ""))[-4:]
    return {"title": re.sub(r"\s+", " ", row["title"]).strip(), "date": date,
            "account": "Konto " + account if account else "",
            "category": title_category(row["title"]), "item_id": row["item_id"],
            "client_id": "", "href": URLS["documents"]}


class _Remembered:
    """What this install read of each message's attachments, by message id,
    so a message's detail is asked for once and never again. The app puts
    its own store here (bbva_docs.App, message-attachments.json beside
    progress.json). Without one, nothing is kept past the process."""

    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def update(self, key, record, save=True):
        self.data[key] = dict(record)


_remembered = _Remembered()


def remember_in(store) -> None:
    """Keep what a message's detail named in `store` (a JsonStore)."""
    global _remembered
    _remembered = store


def _pause(config) -> None:
    """The wait between two message details, half the wait between two
    downloads, so a first run with many messages does not ask for them all
    at once."""
    config = config or {}
    try:
        low = float(config.get("delay_min_seconds", 2.5)) / 2
        high = float(config.get("delay_max_seconds", 5.0)) / 2
    except (TypeError, ValueError):
        low, high = 1.25, 2.5
    time.sleep(random.uniform(max(low, 0), max(high, low, 0)))


_FILE_PATH_RE = re.compile(r"/announcements/V01/[A-Za-z0-9_-]{1,160}/pdf/")


def canonical_file(file):
    """A message PDF's link as one path, /announcements/V01/<id>/pdf/, or
    None. Resolved against the API's origin, then checked, https on
    de-net.bbva.com in any case, its default port only, no user, query or
    fragment, the path whole (fullmatch, so a trailing newline is no
    match). Resolved through the core's join, which refuses a link a
    browser could resolve to another host. The page's canonical() is the same rule."""
    if not isinstance(file, str) or not file or any(c in file for c in "\r\n\t"):
        return None
    try:
        joined = _join("https://de-net.bbva.com/", file)
        if not joined:
            return None
        parts = urlsplit(joined)
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme != "https" or (parts.hostname or "") != "de-net.bbva.com"
            or port not in (None, 443) or parts.username or parts.password
            or parts.query or parts.fragment or not _FILE_PATH_RE.fullmatch(parts.path)):
        return None
    return parts.path


def _forget(ident) -> None:
    """Forget what was kept of one message, so the next list asks for its
    detail again. A download of it failed, and what was kept may be what
    changed at the bank (a moved link, a renamed attachment)."""
    data = getattr(_remembered, "data", None)
    if not isinstance(data, dict) or ident not in data:
        return
    data.pop(ident, None)
    save = getattr(_remembered, "save", None)
    if callable(save):
        save()


def _specs(record):
    """The attachments a remembered message holds, or None when the record
    is not one this app wrote, a link among them included that is not the
    shape a message's PDF has, so such a message is asked for again rather
    than stop every list."""
    specs = (record or {}).get("attachments")
    if not isinstance(specs, list):
        return None
    out = []
    for spec in specs:
        if (not isinstance(spec, dict) or not isinstance(spec.get("index"), int)
                or isinstance(spec.get("index"), bool) or not isinstance(spec.get("name"), str)
                or spec.get("kind") not in ("pdf", "other")
                or not isinstance(spec.get("file"), (str, type(None)))
                or (spec.get("file") is not None
                    and canonical_file(spec["file"]) != spec["file"])):
            return None
        out.append({"index": spec["index"], "name": spec["name"], "kind": spec["kind"],
                    "file": spec.get("file")})
    return out


# What a list read is for. keep, the years a run asks for. most, the number
# of newest documents a Pilot takes. details, False where no detail may be
# asked (Diagnose). day, the one day a download looks its document up on.
# takes, whether a document of this title and day is one the run would
# take, so a Pilot counts only those.
FULL = {"keep": None, "most": None, "details": True, "day": None, "takes": None}
_scope = dict(FULL)


def _message_rows(page, messages, known, config, letters=(), scope=None):
    """The rows of the Postfach's messages, one per PDF attachment, and the
    counts of what was not a PDF. A message read before is taken from what
    was kept of it. Any other has its detail asked for, newest first, one at
    a time with a pause between, and is kept only when every attachment was
    read. A message the run does not need is not asked for, one outside the
    years asked for or the day looked up, one older than a Pilot's newest
    documents, and any at all under Diagnose. The kind of a message's PDF
    is read from its attachment's name, which only the detail holds, so
    kinds cannot narrow what is asked."""
    scope = dict(FULL, **(scope or {}))
    rows = []
    counts = {"text_only_messages": 0, "other_attachments": 0, "refused": 0, "unasked": 0}
    unasked_days = set()
    wanted = set((config or {}).get("document_types") or storage_categories())
    dated = []
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("id"), str):
            raise ListStopped(code="the document list could not be read")
        day = parse_date(message.get("date"))
        if not day or not message.get("title"):
            raise ListStopped(code="a listed document has no readable date, title or identity")
        if scope["keep"] is not None and not scope["keep"](day[:4]):
            unasked_days.add(day)
            continue
        if scope["day"] is not None and day != scope["day"] and message["id"] not in known:
            # A read for one day asks no detail of another, but keeps every
            # message already known, which needs none, so only a day with a
            # message not known is one this read did not see whole.
            unasked_days.add(day)
            continue
        dated.append((day, message))
    dated.sort(key=lambda pair: pair[0], reverse=True)
    # The days of the documents found so far that a run would take, the
    # bank's own letters first, since they need no detail.
    takes = scope["takes"] or (lambda title, day: (
        filed_category({"title": title}) in wanted
        and (scope["keep"] is None or scope["keep"](day[:4]))))
    found = [parse_date(r.get("date")) for r in letters
             if takes(r.get("title"), parse_date(r.get("date")))]
    asked = 0
    for day, message in dated:
        ident = message["id"]
        specs = known.get(ident)
        if specs is None:
            enough = (scope["most"] is not None
                      and sum(1 for d in found if d > day) >= scope["most"])
            if not scope["details"] or enough:
                counts["unasked"] += 1
                unasked_days.add(day)
                continue
            if asked:
                _pause(config)
            asked += 1
            detail = _execute(page, "detail", id=ident)
            if detail.get("refused"):
                # No list of attachments, or no detail at all. A row of its
                # own that fails at download, said, and asked for again
                # next run.
                if detail.get("unanswered"):
                    # It may be a session that ended. The list's first page
                    # says, before any other detail is asked, and a
                    # sign-out stops the run there.
                    _execute(page, "prove")
                counts["refused"] += 1
                rows.append({"item_id": "message:" + ident, "title": message.get("title"),
                             "date": message.get("date")})
                continue
            specs = detail.get("attachments")
            if not isinstance(specs, list) or not all(isinstance(s, dict) for s in specs):
                raise ListStopped(code="the document list could not be read")
            if all(s.get("kind") in ("pdf", "other") for s in specs):
                _remembered.update(ident, {"attachments": [
                    {"index": s.get("index"), "name": s.get("name"), "kind": s.get("kind"),
                     "file": s.get("file")} for s in specs]})
        pdfs = 0
        for spec in specs:
            kind = spec.get("kind")
            if kind == "other":
                counts["other_attachments"] += 1
                continue
            if kind not in ("pdf", "refused"):
                raise ListStopped(code="the document list could not be read")
            if kind == "refused":
                counts["refused"] += 1
            pdfs += 1
            name = spec.get("name") or "attachment %d" % (int(spec.get("index") or 0) + 1)
            row = {"item_id": "message:%s:%s" % (ident, spec.get("index")),
                   "title": "%s – %s" % (message.get("title") or "", name),
                   "date": message.get("date")}
            rows.append(row)
            if takes(row["title"], day):
                found.append(day)
        if not pdfs and not any(s.get("kind") == "other" for s in specs):
            counts["text_only_messages"] += 1
    return rows, counts, unasked_days


def _by_hand(found, scope):
    """The list's MARCONI rows as (day, subject), newest first, those of the
    years the run asks for, for the person to download by hand. A row with
    no date this app can read is named too. An answer that is not a list of
    rows stops the list, since a document would be left out unsaid."""
    if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
        raise ListStopped(code="the document list could not be read")
    out = []
    for row in found:
        day = parse_date(row.get("date")) or ""
        if day and scope["keep"] is not None and not scope["keep"](day[:4]):
            continue
        out.append((day, _printable(row.get("title"))))
    return sorted(out, reverse=True)


def _printable(text):
    """`text` on one line for the console, with control characters and
    format characters (the bidi overrides and zero-width ones among them)
    taken out, so a subject the bank sent cannot move the cursor, color the
    terminal or turn the line around."""
    kept = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c
                   for c in str(text or ""))
    return " ".join(kept.split())


def listed_rows(page, config=None, fresh=False, scope=None):
    """The listed rows of the kinds the config keeps. `scope` says what the
    list read is for (FULL by default), and a listing kept from a moment ago
    is used again when it holds every message of the day asked for."""
    global _cache, _summary, _fields, _candidates, _not_opened
    scope = dict(FULL, **(scope or {}))
    try:
        present = page.evaluate("Boolean(window.__paperpullBBVAPostfachV1)")
    except Exception:
        present = False
    stale = (fresh or not _cache or _cache[0] is not page or not present
             or time.monotonic() - _cache[1] > 120)
    # A day compared whole with each day left unasked, never looked for
    # inside another.
    if (not stale and scope["day"] is not None
            and any(day == scope["day"] for day in _cache[3])):
        stale = True
    if not stale and scope["day"] is None and _cache[3]:
        stale = True
    if stale:
        known = {}
        for ident in list(getattr(_remembered, "data", {}) or {}):
            specs = _specs(_remembered.get(ident))
            if specs is not None:
                known[ident] = specs
        # Only the PDFs go to the page, which makes their downloads ready.
        result = _execute(page, "collect", known={
            ident: [s for s in specs if s["kind"] == "pdf"] for ident, specs in known.items()})
        raw, messages = result.get("rows"), result.get("messages")
        if not isinstance(raw, list) or not isinstance(messages, list):
            raise ListStopped(code="the document list could not be read")
        if not all(isinstance(r, dict) for r in raw + messages):
            raise ListStopped(code="the document list could not be read")
        # How far back the list was read, where a half-year past the bank's
        # five years held no message (_archive_periods).
        reached = result.get("reached")
        if isinstance(reached, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", reached):
            log.info("The Postfach was read back to %s, where a half-year past BBVA's "
                     "five years held no message.", reached)
        names = result.get("fields")
        _fields = sorted({n for n in names if isinstance(n, str)}) if isinstance(names, list) else []
        _candidates = result.get("candidates") if isinstance(result.get("candidates"), dict) else {}
        # Only a row the bank already shows as read is opened (read_state).
        # An unread row, and one whose row does not say, is counted and
        # left in the Postfach, and nothing of it is asked for.
        state = {id(r): row_state(r.get("flags")) for r in raw + messages}
        told = {"unread": sum(1 for s in state.values() if s == UNREAD),
                "not_told_read": sum(1 for s in state.values() if s == UNKNOWN)}
        _not_opened = {**{r.get("item_id"): state[id(r)] for r in raw if state[id(r)] != READ},
                       **{"message:%s" % m.get("id"): state[id(m)] for m in messages
                          if state[id(m)] != READ}}
        if (raw or messages) and not any(s in (READ, UNREAD) for s in state.values()):
            _summary = dict(told)
            _cache = None
            raise NoReadFlag(code="the Postfach list did not say which messages are read")
        raw = [r for r in raw if state[id(r)] == READ]
        messages = [m for m in messages if state[id(m)] == READ]
        if raw or messages:
            _execute(page, "open", ids=[r.get("item_id") for r in raw]
                     + [m.get("id") for m in messages])
        more, counts, unasked_days = _message_rows(page, messages, known, config,
                                                   letters=raw, scope=scope)
        counts.update(told)
        counts["by_hand"] = _by_hand(result.get("byHand"), scope)
        rows = [_normalize(row) for row in raw + more]
        if len({r["item_id"] for r in rows}) != len(rows):
            raise ListStopped(code="the document list repeats an identity")
        _summary = counts
        _cache = (page, time.monotonic(), rows, unasked_days)
    wanted = set((config or {}).get("document_types") or storage_categories())
    return [dict(row) for row in _cache[2] if row["category"] in wanted]


def candidate_answer(rows):
    """What the page passes back of the flag candidates for `rows`, the
    list's rows as dicts, the page's own rule written in Python. For each
    candidate a row holds, by its lower-case name, the JSON types held
    under it and how many rows hold true and how many false, each row
    once."""
    names = {n.lower() for n in FLAG_CANDIDATES}
    out = {}
    for row in rows if isinstance(rows, list) else ():
        # A row counts once under a name, true or false, however many of
        # its keys spell that name.
        counted = set()
        for key, value in (row.items() if isinstance(row, dict) else ()):
            name = str(key).lower()
            if name not in names:
                continue
            seen = out.setdefault(name, {"types": [], "true": 0, "false": 0})
            kind = ("null" if value is None else "boolean" if isinstance(value, bool)
                    else "number" if isinstance(value, (int, float))
                    else "string" if isinstance(value, str) else "object")
            if kind not in seen["types"]:
                seen["types"].append(kind)
            if isinstance(value, bool) and (name, value) not in counted:
                counted.add((name, value))
                seen["true" if value else "false"] += 1
    return out


def last_candidates():
    """What the last list read held under each flag candidate."""
    return dict(_candidates)


def flag_candidates(answer):
    """Every flag candidate, by its own spelling as a words.Fixed key, with
    "absent", or the JSON types a row held under it and, when one is a
    boolean, how many rows were true and false. Only words of this file and
    counts, never a value. An answer of any other shape counts as absent."""
    answer = answer if isinstance(answer, dict) else {}
    out = {}
    for name in FLAG_CANDIDATES:
        seen = answer.get(name.lower())
        types = seen.get("types") if isinstance(seen, dict) else None
        if not isinstance(types, list) or not types or not all(t in _TYPES for t in types):
            out[Fixed(name)] = Fixed("absent")
            continue
        entry = {Fixed("type"): Fixed(", ".join(t for t in _TYPES if t in types))}
        if "boolean" in types:
            for side in ("true", "false"):
                count = seen.get(side)
                entry[Fixed(side + "_rows")] = (count if isinstance(count, int)
                                               and not isinstance(count, bool) and count >= 0 else 0)
        out[Fixed(name)] = entry
    return out


def list_fields():
    """The names of the list rows' fields at the last list read, sorted,
    never their values, so a Diagnose shows what a read flag is called."""
    return list(_fields)


def storage_categories():
    return ["Statement", "Credit Card Statement", "Securities Document", "Tax Document",
            "Contract Information", "Message", "Other Document"]


def collect_documents(page, keep=None, config=None, most=None, details=True, takes=None):
    """The documents in scope, newest first. `most` is a Pilot's count, so
    no message older than its newest documents has its detail asked for,
    and `details` False asks none (Diagnose)."""
    rows = listed_rows(page, config, fresh=True,
                       scope={"keep": keep, "most": most, "details": details,
                              "takes": takes})
    return sorted((r for r in rows if keep is None or keep(r["date"][:4])),
                  key=lambda row: row["date"], reverse=True)


def undated():
    # An unreadable date stops this provider's whole listing.
    return 0


def not_opened(page, item_id, date, config=None):
    """UNREAD or UNKNOWN when the list, read for `date` as a download reads
    it, holds the row of `item_id` and does not show it as read, else
    None. The same list read resolve_item makes, so nothing more is asked."""
    listed_rows(page, config, scope={"day": date})
    item_id = str(item_id or "")
    return _not_opened.get("message:%s" % item_id.split(":")[1]
                           if item_id.startswith("message:") else item_id)


def resolve_item(page, title, date, account, occurrence=0, item_id="", *,
                 category, number_rows, twins=1, config=None):
    """DKB's identity matching, without falling back to an unlisted id,
    since the page holds a download's tokens only for the rows it listed."""
    rows = listed_rows(page, config, scope={"day": date})
    numbers = number_rows(rows)
    alike = [i for i, row in enumerate(rows) if
             (row["title"], row["date"], row["account"], filed_category(row)) ==
             (title, date, account, category)]
    mine = [i for i in alike if numbers[i][0] == occurrence]
    if not mine:
        if item_id and any(row["item_id"] == item_id for row in rows):
            raise NotToldApart("Its stored id is now another document's.")
        held = _not_opened.get("message:%s" % item_id.split(":")[1]
                               if item_id.startswith("message:") else item_id)
        if held == UNREAD:
            raise NotOpened(NOT_OPENED_UNREAD)
        if held == UNKNOWN:
            raise NotOpened(NOT_OPENED_UNKNOWN)
        raise NotToldApart("The list no longer shows this document.")
    if len(mine) != 1:
        raise NotToldApart("The list does not uniquely identify this document.")
    index = mine[0]
    row = rows[index]
    if not numbers[index][1] or (row["item_id"] != item_id and len(alike) != twins):
        raise NotToldApart("Documents alike cannot be safely matched.")
    return row


def download_document(page, title, date, out_path, occurrence=0, item_hint="",
                      client_hint="", account="", *, category, number_rows,
                      twins=1, config=None):
    """Save one document, and answer the id its bytes came from, or "" when
    the bank gave no PDF for it, which fails that document alone. Which row
    is its own is resolve_item's to say. A signed-out answer raises
    SessionExpired and a list that cannot be read again ListStopped, since
    both hold for every document after it."""
    global _cache
    row = resolve_item(page, title, date, account, occurrence, item_id=item_hint,
                       category=category, number_rows=number_rows, twins=twins, config=config)
    try:
        result = _execute(page, "download", stop=NoFile, id=row["item_id"])
        data = intake.decode(result["data"], validate=True)
        why = "" if data.startswith(b"%PDF-") else "not a PDF (%d bytes)" % len(data)
    except (NoFile, intake.TooLarge, ValueError, KeyError, TypeError) as e:
        # By its type and kind, since what an answer or an error says can
        # carry the bank's words.
        why = "%s, %s" % (type(e).__name__, failure.error_kind(e))
    if why:
        log.warning("no PDF for one %s of %s: %s", category, date, why)
        # A sign-in page served in place of the PDF, or a redirect to one,
        # says nothing this app can tell from a file the bank will not give.
        # The list is the proof, so it is read again here, and an answer as
        # signed out (SessionExpired) or a list that stops (ListStopped) ends
        # the run with nothing recorded against this document. Only a list
        # that still answers makes this one document's failure.
        _cache = None
        _execute(page, "prove")
        if row["item_id"].startswith("message:"):
            _forget(row["item_id"].split(":")[1])
        return ""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shared_folder.write_bytes(out_path, data)
    return row["item_id"]
