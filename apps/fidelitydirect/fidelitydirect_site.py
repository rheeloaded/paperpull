"""Read the German Fidelity Direct mailbox through its own browser API.

Search without date parameters is the portal's Unbegrenzt filter. The
download endpoint takes the document ID and the account’s passive flag.
Both requests use the session in the browser the user signed in to.
"""
from __future__ import annotations

from codecs import BOM_UTF8
import logging
import re
from datetime import date
from typing import Optional
from urllib.parse import urlencode

from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core import intake, shared_folder
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("fidelitydirect_docs.site")

ALLOWED_HOSTS = ("direct.fidelity.de",)
# The mailbox API the portal itself calls. Asked from inside a tab on
# direct.fidelity.de and never from anywhere else (_get_json).
API_HOSTS = ("xapi.direct.fidelity.de",)

BASE = "https://direct.fidelity.de"
URLS = {"home": BASE + "/", "login": BASE + "/secure/login",
        "documents": BASE + "/secure/postfach"}


API_HOST = "https://xapi.direct.fidelity.de"
API_BASE = API_HOST + "/api/account-mailbox"
SESSION_URL = API_HOST + "/api/auth/validate"


class MailboxUnread(RuntimeError):
    """The provider did not return a complete, usable mailbox response."""


class MailboxUnavailable(RuntimeError):
    """Fidelity Direct is temporarily unavailable or rate-limiting requests."""


class SessionExpired(RuntimeError):
    """The browser needs a new manual sign-in."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


def is_api_url(url: str) -> bool:
    """True only for an https URL on the mailbox API's own host."""
    return _host_allows(url, API_HOSTS, subdomains=False)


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
    # Accounts and the person's own data, German.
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

LOGIN_URL_MARKERS = ["/secure/login"]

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
    """Fidelity Direct's sign-in page, opened in a tab this run opened
    itself. Never in a tab of the person's, which is left where they put it.
    True when the tab ended on the site."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception:
        log.info("The sign-in page did not finish loading.")
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


_GET_JSON = """async ({url, origin, accountsOnly}) => {
    if (location.origin !== origin) {
        return {status: 401};
    }
    const response = await fetch(url, {
        credentials: 'include',
        redirect: 'error',
        signal: AbortSignal.timeout(30000),
        headers: {'Accept': 'application/json', 'Content-Type': 'application/json',
                  'Pragma': 'no-cache'}
    });
    let json = null;
    if (response.ok && response.headers.get('content-type')?.includes('json')) {
        json = JSON.parse(new TextDecoder().decode(await ppRead(response)));
        if (accountsOnly) {
            // Keep the remaining session profile in the user's browser.
            // What is not an account (a null, a string) is dropped here,
            // since taking it apart would throw on every document.
            const accounts = json?.accounts;
            json = {accounts: Array.isArray(accounts)
                ? accounts.filter((a) => a !== null && typeof a === 'object' && !Array.isArray(a))
                          .map(({accountId, accountType}) => ({accountId, accountType}))
                : null};
        }
    }
    // Only whether a paging header came, never its value. The API must
    // expose a header for the page to see it, so false can mean hidden.
    const paging = {link: response.headers.get('link') !== null,
                    total: response.headers.get('x-total-count') !== null};
    return {status: response.status, json, paging};
}"""


def _get_json(page, url: str, query=None) -> dict:
    if not is_api_url(url):
        raise MailboxUnread("A request to a host other than Fidelity Direct's own was refused.")
    if not is_safe_url(page.url) or looks_signed_out(page):
        raise SessionExpired("Sign in to Fidelity Direct in the browser window.")
    accounts_only = url == SESSION_URL
    is_list = url == API_BASE + "/search"
    if query:
        url += "?" + urlencode(query)
    result = intake.evaluate(page, _GET_JSON, {"url": url, "origin": BASE, "accountsOnly": accounts_only})
    if result["status"] in (401, 403):
        raise SessionExpired("Fidelity Direct needs a new sign-in.")
    if result["status"] == 429 or result["status"] >= 500:
        raise MailboxUnavailable("Fidelity Direct is temporarily unavailable.")
    if result["status"] != 200 or not isinstance(result["json"], dict):
        raise MailboxUnread("Fidelity Direct did not return a usable response.")
    if is_list:
        # A Link or X-Total-Count header says the list pages, and an
        # answer that does not say whether one came is not taken as whole.
        paging = result.get("paging")
        if not isinstance(paging, dict) or paging.get("link") is not False                 or paging.get("total") is not False:
            raise MailboxUnread("The Fidelity Direct mailbox answer may be one page of more.")
    return result["json"]


# What the search answer may hold beside its rows, and what each must say for
# the rows to be the whole mailbox. Any other key whose name speaks of paging,
# a page number, a cursor, a next link, an offset, stops the list, since the
# rows could then be one page of more and Resume would call a part the whole
# (#285 review). Any other key, a status or a timestamp, does not stop it, and
# Diagnose and a failure file name it as its shape (answer_shape).
LIST_KEY = "documents"
TOTAL_KEYS = ("total", "totalCount", "totalElements", "totalItems", "totalDocuments",
              "count", "numberOfElements")
MORE_KEYS = ("hasMore", "hasNext", "hasNextPage", "moreAvailable")
LAST_KEYS = ("last", "isLast", "lastPage")
PAGES_KEYS = ("totalPages",)
KNOWN_ANSWER_KEYS = frozenset((LIST_KEY,) + TOTAL_KEYS + MORE_KEYS + LAST_KEYS + PAGES_KEYS)
# Read in a key's name lowercased with only its letters kept, so
# next_page_token and nextPageToken read alike.
# "pag" for pagination and paging, "link" for a next link (HAL's _links).
PAGING_WORDS = ("pag", "next", "cursor", "more", "offset", "limit", "size", "total",
                "last", "continuation", "token", "scroll", "after", "before", "link",
                "skip", "startindex", "marker", "since", "seek")
# "count" only as a word of the name's own, count, itemCount or result_count,
# never inside accounts, accountId or discount. A count of unread or new
# messages counts messages, not pages.
NOT_A_PAGE_COUNT = {"unread", "read", "unseen", "new", "neu"}


def _words_of(key) -> list:
    return [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", str(key))]


# "last" before a word of when something was changed is a timestamp,
# lastUpdated or last_login, and "linked" is an account linked to another,
# linkedAccount. Only as words of the name's own, so lastupdated in one word
# still stops. Words such as seen, accessed or viewed are left out, since a
# lastSeenId is where a next page may start. A time word followed by one of
# CURSOR_WORDS, lastUpdatedId or lastLoginToken, still stops.
LAST_OF_A_TIME = {"updated", "modified", "changed", "login", "logon", "synced", "refreshed",
                  "edited"}
CURSOR_WORDS = {"id", "ids", "key", "keys", "token", "tokens", "marker", "cursor"}
NOT_A_LINK = {"linked"}


def _without_time_words(words: list) -> list:
    """The words of a key's name with a timestamp's "last" and its word
    taken out, and "linked"."""
    kept, i = [], 0
    while i < len(words):
        if (words[i] == "last" and i + 1 < len(words) and words[i + 1] in LAST_OF_A_TIME
                and not (i + 2 < len(words) and words[i + 2] in CURSOR_WORDS)):
            i += 2
            continue
        if words[i] not in NOT_A_LINK:
            kept.append(words[i])
        i += 1
    return kept


def _speaks_of_paging(key) -> bool:
    words = _words_of(key)
    letters = "".join(_without_time_words(words))
    if any(word in letters for word in PAGING_WORDS):
        return True
    return "count" in words and not NOT_A_PAGE_COUNT & set(words)

# A row field whose name says whether a message was read, for Diagnose only.
# Nothing is decided by it (see the app README, a download may mark a
# message read).
READ_FIELD_RE = re.compile(r"read|gelesen|seen|opened|^(is_?)?(new|neu)$", re.I)

# The names in the last search answer and its rows, never their values, so
# Diagnose and a failure file can say them as shapes (answer_shape).
_last_answer = {"answer_keys": [], "row_fields": [], "rows": 0, "rows_with_read_field": 0}


def _count(value) -> Optional[int]:
    """A count the answer gave, None when it gave none. Anything else that
    is not a whole number raises."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MailboxUnread("The Fidelity Direct mailbox answer has a count it cannot read.")
    return value


def _note_answer(response: dict) -> None:
    global _last_answer
    rows = response.get(LIST_KEY)
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    fields = sorted({str(k) for r in rows for k in r})
    _last_answer = {
        "answer_keys": sorted(str(k) for k in response),
        "row_fields": fields,
        "rows": len(rows),
        "rows_with_read_field": sum(1 for r in rows
                                    if any(READ_FIELD_RE.search(str(k)) for k in r)),
    }


def _check_whole(response: dict, rows: int, inside: bool = False) -> None:
    """Raise unless nothing in the answer says there is more than its rows.
    An unknown key whose value is an object, or a list of objects, is read
    the same way one level down, since paging often sits in a pagination,
    meta or _links object."""
    for key in set(map(str, response)) - KNOWN_ANSWER_KEYS:
        if _speaks_of_paging(key):
            raise MailboxUnread("The Fidelity Direct mailbox answer holds a key that may name "
                                "a next page, so the list may be one page of more.")
        if inside:
            continue
        value = response.get(key)
        for held in (value if isinstance(value, list) else [value]):
            if isinstance(held, dict):
                _check_whole(held, rows, inside=True)
    for key in TOTAL_KEYS:
        n = _count(response.get(key))
        if n is not None and n > rows:
            raise MailboxUnread("The Fidelity Direct mailbox says it holds more documents "
                                "than it sent.")
    for key in PAGES_KEYS:
        n = _count(response.get(key))
        if n is not None and n > 1:
            raise MailboxUnread("The Fidelity Direct mailbox says it has more than one page.")
    for key in MORE_KEYS:
        value = response.get(key)
        if value is not None and value is not False:
            raise MailboxUnread("The Fidelity Direct mailbox says it has more documents.")
    for key in LAST_KEYS:
        value = response.get(key)
        if value is not None and value is not True:
            raise MailboxUnread("The Fidelity Direct mailbox says this is not its last page.")


def answer_shape(words=()) -> dict:
    """The last search answer's key names and its rows' field names as
    shapes, and whether the rows carry a field whose name speaks of being
    read, as a yes or no and a count. Never a value."""
    from paperpull_core.words import shape_label
    a = _last_answer
    return {
        "answer_keys": [shape_label(k, words) for k in a["answer_keys"]][:20],
        "row_fields": [shape_label(k, words) for k in a["row_fields"]][:40],
        "read_field": {"rows_have_one": a["rows_with_read_field"] > 0,
                       "rows_with_one": a["rows_with_read_field"], "rows": a["rows"]},
    }


def collect_documents(page, keep=None) -> list[dict]:
    """Read the entire mailbox and apply any date scope locally. Stops when
    the answer may be one page of more (_check_whole)."""
    response = _get_json(page, API_BASE + "/search")
    _note_answer(response)
    documents = response.get(LIST_KEY)
    if not isinstance(documents, list):
        raise MailboxUnread("The Fidelity Direct mailbox response has no document list.")
    _check_whole(response, len(documents))
    found = {}
    for item in documents:
        if not isinstance(item, dict):
            raise MailboxUnread("Fidelity Direct returned an invalid mailbox entry.")
        document_id, account, title, raw_date = (
            item.get(k) for k in ("documentId", "accountId", "documentName", "date"))
        if not all(isinstance(v, str) and v.strip() for v in (document_id, account, title, raw_date)):
            raise MailboxUnread("A Fidelity Direct mailbox entry is missing an identifier, title, or date.")
        try:
            day = date.fromisoformat(raw_date).isoformat()
        except ValueError:
            raise MailboxUnread("A Fidelity Direct mailbox entry has an invalid date.") from None
        if keep is None or keep(day):
            doc = {"document_id": document_id, "account": account, "title": title, "date": day}
            key = (account, document_id)
            if key in found and found[key] != doc:
                raise MailboxUnread("Fidelity Direct returned conflicting details for one document.")
            found[key] = doc
    return list(found.values())


def passive_accounts(page) -> set[str]:
    """The portal sends a separate download flag for passive accounts."""
    accounts = _get_json(page, SESSION_URL).get("accounts")
    if not isinstance(accounts, list):
        raise MailboxUnread("Fidelity Direct did not return the account types.")
    passive = set()
    for account in accounts:
        # An entry the run cannot read stops it once, rather than every
        # document failing on its own.
        if not isinstance(account, dict) or not isinstance(account.get("accountId"), str):
            raise MailboxUnread("Fidelity Direct returned an account without its id.")
        if account.get("accountType") == "PASSIV":
            # Spaced as the document's own record spaces its account
            # (fidelitydirect_docs._record_document), so the two compare.
            passive.add(re.sub(r"\s+", " ", account["accountId"]).strip())
    return passive


def download_document(page, document_id: str, is_passive: bool, out_path) -> bool:
    """Save only a PDF returned for this mailbox document."""
    if not document_id:
        return False
    response = _get_json(page, API_BASE + "/download",
                         {"id": document_id, "isPassive": "true" if is_passive else "false"})
    data = response.get("data")
    if not isinstance(data, str):
        return False
    try:
        # Held to the intake limit before it is decoded. TooLarge goes on
        # up and the document is counted as failed, with nothing written.
        # The JSON that carries it was read in the page under the same
        # limit, and base64 is four characters for three bytes, so a PDF
        # over about 75 MB is refused there already.
        pdf = intake.decode(data.removeprefix("data:application/pdf;base64,"), validate=True)
    except ValueError:
        return False
    pdf = pdf.removeprefix(BOM_UTF8)
    if not pdf.startswith(b"%PDF-"):
        return False
    shared_folder.write_bytes(out_path, pdf)
    return True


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
                      else "(not on direct.fidelity.de)")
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
