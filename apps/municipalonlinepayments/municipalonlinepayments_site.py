"""Tyler Technologies' Municipal Online Services: utility bills from an
agency's Utility Billing portal, <agency>.municipalonlinepayments.com.

Every city or utility district on the platform has its own address, so the
agency's address is a setting (base_url), as UKG's tenant is. The person
signs in themselves (Tyler's identity service, on tylerportico.com). This
app presses nothing: it reads the bill rows of the Transactions page the
person left open, and fetches each bill's PDF inside that page.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional
from urllib.parse import urlparse

from paperpull_core import pressing, redirects
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import host_of, host_matches
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("municipalonlinepayments_docs.site")

DOMAIN = "municipalonlinepayments.com"
# Every agency is a name under Tyler's one domain, and the platform's own
# front page is on it too, so the domain and its names are the site.
ALLOWED_HOSTS = (DOMAIN,)

# Until base_url is set, the platform's front page, which says to use the
# agency's own address. configure() points these at the agency.
BASE = "https://www." + DOMAIN
URLS = {
    "home": BASE + "/",
    "login": BASE + "/",
}
AGENCY = ""

_AGENCY_RE = re.compile(r"\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def configure(base_url: str) -> bool:
    """Point this module at one agency's portal, from an address such as
    https://yourcity.municipalonlinepayments.com. The agency's name is the
    first label of the host, and its Utility Billing pages are under the
    same name (/<agency>/utilities). For an address that is not https on
    one name under the platform's domain, False, and the module is left
    pointing at no agency, so nothing is read until the address is fixed."""
    global BASE, URLS, AGENCY
    agency = _agency_of(base_url)
    if not agency:
        AGENCY, BASE = "", "https://www." + DOMAIN
        URLS = {"home": BASE + "/", "login": BASE + "/"}
        return False
    AGENCY = agency
    BASE = f"https://{agency}.{DOMAIN}"
    URLS = {
        "home": f"{BASE}/{agency}/utilities",
        "login": f"{BASE}/{agency}/utilities",
    }
    return True


def _agency_of(base_url: str) -> str:
    url = (base_url or "").strip()
    # The core's own check: https, no port, no user part, a plain name on
    # the platform's domain. Then exactly one name under it.
    if not _host_allows(url, ALLOWED_HOSTS, subdomains=True):
        return ""
    host = host_of(url)
    if not host or host_matches(host, ALLOWED_HOSTS, subdomains=False):
        return ""
    agency = host[: -len(DOMAIN) - 1]
    if "." in agency or agency == "www" or not _AGENCY_RE.match(agency):
        return ""
    return agency


def is_configured() -> bool:
    return bool(AGENCY)


def configuration_help() -> str:
    return ("No agency address is set.\n"
            'Open this account\'s config.json and set "base_url" to your city\'s or\n'
            "utility's Municipal Online Payments address, the part before the first\n"
            "slash, for example\n"
            "  https://yourcity.municipalonlinepayments.com")


class SessionExpired(RuntimeError):
    """The portal answered with a sign-in page instead of a bill."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on the platform's own domain.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the domain, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=True)


def on_agency(url: str) -> bool:
    """True for a page of the configured agency, its host and its own path,
    and never another agency's portal on the same platform."""
    if not AGENCY or not is_safe_url(url):
        return False
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return (host_of(url) == host_of(BASE)
            and (u.path + "/").lower().startswith(f"/{AGENCY}/"))


# ---------------------------------------------------------------------------
# Labels only. This app presses nothing; the guard still says which labels
# would be a bill's own.
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, paying a bill
    r"(transfer|\bwire\b|\bpay\b|\bpays\b|\bpaid\b|payment|autopay|auto\s*pay|\bbill\s*pay|"
    r"quick\s*pay|\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bpremiums?\b|\bdue\b|"
    r"\bbalance\b|\bcheckout\b|\bcart\b|\bredeem|\bclose\s+(?:[\w'-]+\s+){0,3}?accounts?\b|"
    r"\bconvert|\bapply\b|\bapplication|\bbuy\b|\bsell\b|\bswitch\b|\bcompare|\bshop\b|\bagents?\b|"
    # Ordering, requesting, signing and uploading, and how documents arrive.
    r"\border\b|\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bpaperless|\be-?bill|\bgo\s+green|"
    r"\bmail\s+(me|it|my)|\bemail\s+(me|it|my)|\bduplicate|\breprint|\bdelivery\s+(preference|option)|"
    r"\badd\s+to\s+(wallet|apple|google)|\bwallet\b|\bapp\s+store|\bdownload\s+the\s+app|"
    # The account and the person's own data, and every way to change something
    r"\block\b|\bunlock|\bfreeze|\bunfreeze|\breplac|\bactivat|\bpin\b|\blost\b|\bstolen\b|"
    r"\bfraud\b|\bdispute|\balerts?\b|\bshut\s*off|\bstart\s+service|\bstop\s+service|"
    r"\bnotifications?\b|\benrol|\bregister|\bnickname|\bauthori[sz]|"
    r"\bpassword|\bpasscode|\busername|\bprofile\b|\bsettings?\b|\bpreferences?\b|"
    r"\baddress\b|\be-?mail\b|\bphone\b|contact\s+(info|information|details|us)|\bchat\b|"
    r"\badd\s+or\s+remove|\badd\s+(an\s+)?account|"
    # Word boundaries on both sides of the verb stems, so "Credit" stays
    # allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|\bmodif|"
    r"\bset\s+up\b|\bdelet|\bremov(e|es|ed|ing|al)\b|\bcancel|\bsubmit|\bconfirm\b|"
    r"\baccept\b|\bagree\b|\bmark\s+as\s+read\b|\barchive\b|"
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off)",
    re.I)

# What a bill's own control reads, on the view-bill page.
SAFE_DOC_CONTROL_RE = re.compile(r"\A(?:Download|Download Bill|View bill|(?:Utility )?Bill)\Z", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# The phrases of a prompt, never a bare product or menu name, which an
# ordinary signed-in page can show too. The view-bill page carries a
# reCAPTCHA frame of its own that asks nothing, so "captcha" alone is not one.
SECURITY_CHALLENGE_MARKERS = [
    "one-time code", "one time code", "one-time passcode", "enter the code",
    "verification code", "we sent a code", "are you a robot", "access denied",
    "press & hold", "press and hold", "verify you are human", "verify you are a human",
    "your session has expired", "session timed out", "too many attempts",
]

# Lowercased address fragments of a sign-in page. Tyler's identity service
# is on tylerportico.com, and the portal's own hand-off is AuthenticateTid.
LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/",
                     "signin=true", "/member/authenticatetid", "/member/sessionexpired",
                     "tylerportico.com"]

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


def looks_signed_out(page) -> bool:
    """True where the page is a sign-in page by its address, shows a
    password field, or cannot say where it is."""
    try:
        url = (page.url or "").lower()
    except Exception:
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
    """Names the code or throttling prompt on screen, or None. Visible text
    only, and never a reason to think a session is signed in when it finds
    nothing."""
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
    """The agency's Utility Billing page, opened in a tab this run opened
    itself. Never in a tab of the person's, which is left where they put it.
    True when the tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the bill rows and one bill's PDF -----------------------------------------
#
# Observed on the signed-in Transactions page (masked structure survey, never
# page values): /<agency>/utilities/accounts/transactionhistory/<account>
# holds a forge-table, #tbl_transaction_history_list, whose .data is the rows
# {Date: 'M/D/YYYY', Description: 'Bill' | 'Payment', Amount, Interest,
# RunningBalance}, and a page global tbl_transaction_history_list_urls maps
# each row's index to its own page: a bill's is
# /<agency>/utilities/accounts/viewbill/<account>/<bill>?tranId=<n>, a
# payment's a receipt page. A bill's page frames, and links as Download,
# /<agency>/utilities/accounts/bill/<account>-<bill>.pdf?tranId=<n>, served
# as application/pdf on the same host. The table shows the last 365 days, has
# no paging, and older rows sit behind a date filter this app does not use.
#
# This app presses nothing. It reads the rows, fetches a bill's page inside
# the page the person left open, takes the PDF's address from it, and fetches
# that, checking each address is the agency's own.

_TABLE_ID = "tbl_transaction_history_list"
_HISTORY_PATH_RE = re.compile(r"/utilities/accounts/transactionhistory/[^/?#]+\Z", re.I)
_VIEWBILL_RE = re.compile(
    r"\A/(?P<agency>[a-z0-9-]+)/utilities/accounts/viewbill/(?P<account>[0-9-]{3,40})/"
    r"(?P<bill>\d{1,20})\?tranId=(?P<tran>\d{1,20})\Z", re.I)
_DATE_RE = re.compile(r"\A(\d{1,2})/(\d{1,2})/(20\d\d)\Z")
_ISO_DATE_RE = re.compile(r"\A(20\d\d)-(\d\d)-(\d\d)(?:[TZ]|\Z)")


class ListStopped(Exception):
    """The bill list has a part this could not read, so what was read is
    not known to be all of it. Its words are this module's own, never the
    page's."""


class ListNotRead(ListStopped):
    """The Transactions table was not there, or showed rows this app does
    not recognise, so the list is not known to be whole."""


def _page_stopped(stop: ListStopped) -> pressing.Stop:
    """A stop of the list while a bill was sought, as a stop of the run that
    leaves the list unread, so the panel offers a run that reads it first
    rather than Continue, which would meet the same list."""
    return pressing.Stop("find the bill", "the bill list stopped", [
        "The bill list stopped before this bill was saved, since %s." % stop,
        "Nothing was pressed, and the run stops here rather than meet the same page "
        "for the next bill."], list_unread=True)


def parse_date(text: str) -> str:
    """'10/2/2026', as the table shows a date, or an ISO date with or
    without a time after it -> '2026-10-02'. '' for anything else, a
    two-digit year included, which the table has not been seen to show."""
    text = (text or "").strip()
    m = _DATE_RE.match(text)
    if m:
        mm, dd, yyyy = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        m = _ISO_DATE_RE.match(text)
        if not m:
            return ""
        yyyy, mm, dd = m.group(1), int(m.group(2)), int(m.group(3))
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        return ""
    return f"{yyyy}-{mm:02d}-{dd:02d}"


_READ_LIST_JS = r"""(id) => {
  const t = document.getElementById(id);
  const urls = window[id + '_urls'];
  const out = {tables: document.querySelectorAll('#' + id).length,
               data: !!(t && Array.isArray(t.data)), urls: !!(urls && typeof urls === 'object'),
               rows: []};
  if (!out.data || !out.urls) return out;
  t.data.forEach((r, i) => out.rows.push({date: String(r.Date || ''),
    kind: String(r.Description || ''), url: String(urls[i] || '')}));
  return out;
}"""


def _account_tail(account: str) -> str:
    """The last four digits of the account number, and nothing else of it."""
    digits = re.sub(r"\D", "", account or "")
    return digits[-4:] if digits else ""


def on_transactions(page) -> bool:
    try:
        url = page.url or ""
        return on_agency(url) and bool(_HISTORY_PATH_RE.search(urlparse(url).path))
    except Exception:
        return False


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every bill in the Transactions table, as {title, date, period,
    account, document_id, bill_page}, bill_page being the bill's own page,
    which holds the whole account number and so is never logged or kept. Fails closed: no table, a row it cannot read,
    a bill whose page is not the agency's own, or a table with no rows at
    all stops the run, and an empty table is never taken for 'no bills'."""
    if page is None or not on_agency(page.url or "") or looks_signed_out(page):
        raise ListNotRead("no signed-in page of the agency's portal is open")
    if not on_transactions(page):
        raise ListNotRead("the Transactions page is not open")
    try:
        page.wait_for_selector("#" + _TABLE_ID, timeout=15000)
    except Exception:
        pass
    got = page.evaluate(_READ_LIST_JS, _TABLE_ID)
    if got.get("tables") != 1 or not got.get("data") or not got.get("urls"):
        raise ListNotRead("the Transactions table was not found")
    rows = got.get("rows") or []
    if not rows:
        # An empty state has not been observed, so it cannot be told apart
        # from a table that has not loaded.
        raise ListNotRead("the Transactions table shows no rows")
    docs, seen = [], set()
    for r in rows:
        kind = (r.get("kind") or "").strip()
        if kind.lower() != "bill":
            continue
        when = parse_date(r.get("date", ""))
        m = _VIEWBILL_RE.match(r.get("url", ""))
        if not when or m is None or m.group("agency").lower() != AGENCY:
            raise ListNotRead("a bill row was not in the expected form")
        doc_id = f"{m.group('bill')}-{m.group('tran')}"
        if doc_id in seen:
            continue
        seen.add(doc_id)
        if keep is not None and not keep(when[:4]):
            continue
        docs.append({"title": "Bill", "date": when, "period": when[:7],
                     "account": _account_tail(m.group("account")), "document_id": doc_id,
                     "bill_page": BASE + m.group(0)})
    return docs


# Fetches the bill's own page inside the page the person left open, takes the
# address its frame shows the PDF at, and fetches that. Both must be the
# agency's own: this origin, the agency's path, a bill page and then a bill
# PDF. Otherwise nothing is returned.
_FETCH_JS = r"""async ([viewbill, agency]) => {
  const own = (u) => u.origin === location.origin && u.pathname.toLowerCase().startsWith('/' + agency + '/');
  const page = new URL(viewbill, location.href);
  if (!own(page) || !/\/utilities\/accounts\/viewbill\//i.test(page.pathname)) return {err: 'off-path'};
  const r = await fetch(page.href, {credentials: 'same-origin', redirect: 'follow'});
  if (!own(new URL(r.url))) return {err: 'off-site'};
  if (!r.ok) return {err: 'status', status: r.status};
  const html = await ppText(r);
  const m = html.match(/["'](\/[a-z0-9-]+\/utilities\/accounts\/bill\/[0-9-]+\.pdf\?tranId=\d+)["']/i);
  if (!m) return {err: 'no-pdf', status: r.status};
  const pdf = new URL(m[1], location.href);
  if (!own(pdf)) return {err: 'off-path'};
  const p = await fetch(pdf.href, {credentials: 'same-origin', redirect: 'follow'});
  const ct = (p.headers.get('content-type') || '').toLowerCase();
  if (!own(new URL(p.url))) return {err: 'off-site'};
  if (!p.ok) return {err: 'status', status: p.status};
  if (!ct.includes('pdf')) return {err: 'no-pdf', status: p.status};
  const buf = await ppRead(p);
  let s = '';
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return {b64: btoa(s), ct: ct};
}"""


# The fetch's own refusal codes, as the fixed words a log line may say.
_REFUSALS = {"off-site": "off site", "off-path": "off path", "no-pdf": "no PDF",
             "status": "status"}


def download_document(page, title, date, out_path, occurrence=0, account="",
                      document_id="", **kwargs) -> bool:
    """Save one bill to out_path. The row is found again on the open page by
    its bill and transaction numbers (and its date must still match), so a
    list that changed since Discover never saves the wrong bill."""
    from paperpull_core import intake, shared_folder
    if not on_agency(page.url or ""):
        return False
    if looks_signed_out(page):
        raise SessionExpired()
    try:
        rows = collect_documents(page)
    except ListStopped as stop:
        raise _page_stopped(stop) from stop
    match = [r for r in rows if r["document_id"] == document_id and r["date"] == date]
    if len(match) != 1 or (account and match[0]["account"] != account):
        log.info("bill row not found again on the page")
        return False
    try:
        got = intake.evaluate(page, _FETCH_JS, [match[0]["bill_page"], AGENCY])
    except Exception as e:
        log.info("bill fetch failed (%s)", type(e).__name__)
        return False
    if not got or got.get("err"):
        refusal = _REFUSALS.get((got or {}).get("err"), "nothing")
        log.info("bill fetch refused (%s)", refusal)
        if (got or {}).get("err") == "no-pdf" and looks_signed_out(page):
            raise SessionExpired()
        return False
    data = intake.decode(got["b64"])
    if b"%PDF-" not in data[:1024]:
        log.info("bill answer was not a PDF (%d bytes)", len(data))
        return False
    shared_folder.write_bytes(out_path, data)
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
        # The path only, through the redactor, which hides the account
        # number in it. A query string or a fragment can carry a session.
        out["url"] = (redact(re.split(r"[?#]", url, maxsplit=1)[0])
                      if out["on_site"] else "(not on municipalonlinepayments.com)")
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


def has_bill_list(page) -> bool:
    """Whether the open tab, on the agency's site and not a sign-in page,
    shows the Transactions table. Reads the page and presses nothing."""
    try:
        return on_transactions(page) and not looks_signed_out(page) \
            and page.locator("#" + _TABLE_ID).count() == 1
    except Exception:
        return False
