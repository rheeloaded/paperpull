"""ALL Fidelity Investments selectors, URLs, and page behavior live here.

When fidelity.com changes, repair this file only.

STATUS, mapped 2026-09-18 against a signed-in session.

  Sign-in is on digital.fidelity.com. Documents live in the Document Access
  Hub, an Angular app at digitalservices.fidelity.com/navigate/
  ent-documentcenter/ with three tabs, statements, tax-forms and
  trade-confirmations, a year picker on each, and a Download Document link
  per row that the page turns into a blob. This app never clicks those. It
  makes the same API calls the page makes, from inside the signed-in page,
  so the session cookies never leave the browser.

  THE API, all POST with a JSON body, cookie session, plus four headers the
  page sends and the API refuses without (appid AP160308, appname
  "Document Access Hub", fid-originating-app-id, fid-originating-app-version):
    * accounts   dpservice.fidelity.com/ftgw/dp/customer-am-acctnxt/v2/accounts
                 -> acctDetails[] of {acctNum, acctType ("Brokerage", "WPS"),
                    preferenceDetail.name}. acctType goes into every download.
    * list       digitalservices.fidelity.com/ftgw/dp/retail-am-financialdoc/v1/
                 accounts/communications/financial-documents/statements
                 body {startDate, endDate, docType: "STMT" | "TC",
                       hasCryptoAccount, annuityAccountLookup}
                 -> statement.docDetails.docDetail[] of {id, type, acctNum,
                    periodStartDate, periodEndDate, generatedDate (epoch
                    seconds, midnight Eastern), formatTypes.formatType.isPDF}
                 A window wider than a year answers 400, so one call per year.
    * tax forms  dpservice.fidelity.com/.../financial-documents/taxform
                 body {taxYear} -> taxSeason.taxFormDetails.taxFormDetail[]
                 of {docName, acctDetails.acctDetail[] of {acctNum, acctType,
                 nickname}, docDetail {docId, docType, docPeriodStartDate,
                 docPeriodEndDate, docGeneratedDate}}. A contributor's Discover
                 listed forms in this shape (#144). The call goes by tax year,
                 and a form can be dated in the year after it.
    * download   .../financial-documents/download (v2)
                 body {id, formatType: "PDF", docType, acctType}
                 -> document.docDetail.{content (base64), contentType,
                    deflated}. The decoded content starts with %PDF even
                    when deflated says "Y". Both are handled.
                 A tax form goes to the v1 download on dpservice with docType
                 "TF", as the contributor reports (#145). UNVERIFIED. Nobody
                 has shown a form downloading that way yet, and its answer is
                 read as a statement's is.

  IDENTITY is kind + account + period end date, never the id. The id is
  stored as a hint and looked up fresh from a new listing at download time.
  Whether an id outlasts a session is not known. Documents sharing a title
  and a date are numbered across accounts (App._numbered), so the fresh
  listing is numbered the same way to find a document's own row.

  The workplace plan (a 401(k), acctType WPS) is listed by the accounts call
  but its statements are on NetBenefits, not in this document center, so
  they are not covered here.

SAFETY (this is a brokerage and retirement account):
  Strictly READ-ONLY. Fidelity can buy and sell securities, transfer and
  wire money, take distributions, change beneficiaries and change where
  money is sent. This app must NEVER activate a control that does any of
  those, never submits a form, never confirms a dialog, and never accepts
  terms on the user's behalf. An expired session raises SessionExpired so a
  run stops loudly rather than reporting an empty success.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import List, Optional

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.controls import escape_for_locator

# Everything on its way into a diagnostic file goes through here. It
# lives in core because seventeen apps each had their own copy and
# they drifted into three different versions.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.api_census import shape_of as _shape
from paperpull_core.dates import checked as _checked_date
from paperpull_core.characters import whole_json

log = logging.getLogger("fidelity_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("fidelity.com",)

BASE = "https://digital.fidelity.com"
DOC_CENTER = "https://digitalservices.fidelity.com/navigate/ent-documentcenter/statements?poe=fidcom"
URLS = {
    "home": f"{BASE}/ftgw/digital/portfolio/summary",
    "login": f"{BASE}/prgw/digital/login/full-page",
    "documents": DOC_CENTER,
}
API = {
    "accounts": "https://dpservice.fidelity.com/ftgw/dp/customer-am-acctnxt/v2/accounts",
    "list": "https://digitalservices.fidelity.com/ftgw/dp/retail-am-financialdoc/v1/accounts/communications/financial-documents/statements",
    "taxforms": "https://dpservice.fidelity.com/ftgw/dp/retail-am-financialdoc/v1/accounts/communications/financial-documents/taxform",
    "download": "https://digitalservices.fidelity.com/ftgw/dp/retail-am-financialdoc/v2/accounts/communications/financial-documents/download",
}
# A tax form's download sits beside the tax form list, on its host and its v1.
API["tax_download"] = API["taxforms"].rsplit("/", 1)[0] + "/download"
# The page's own app identity. Not a credential, the same for every
# customer, and the API answers 400 without it.
APP_HEADERS = {
    "appid": "AP160308",
    "appname": "Document Access Hub",
    "fid-originating-app-id": "AP160308",
    "fid-originating-app-version": "1",
}
# Kinds this app reads, the API's docType for each, and the category it
# files under. Tax forms have their own call and are listed separately.
KINDS = {
    "STMT": ("Statement", "Statement"),
    "TC": ("Trade Confirmation", "Trade Confirmation"),
}
FIRST_YEAR = 2016        # the oldest year the document center's picker offers

# The account of a statement covering several accounts, which the hub lists
# with no account number. Records from before this name keep no account.
COMBINED = "Combined"

LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/mfa",
                     "/verify", "/onboarding"]


class SessionExpired(RuntimeError):
    """Fidelity answered with a sign-in page instead of the thing asked for."""


class NotToldApart(Exception):
    """A fresh listing does not say which row is this document, so nothing
    is fetched for it. The run's loop fails that document and goes on."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a brokerage. Never trade, never move money,
# never take a distribution, never change who gets the money.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(\btrade\b(?!\s*confirm)|\bbuy\b|\bsell\b|\border\b|\bexchange\b|\bquote\b|"
    r"transfer\b|\bwire\b|\bdeposit\b|\bwithdraw|distribution|\brmd\b|"
    r"required\s+minimum|rollover|roll\s+over|contribut|\bmove\s+money\b|"
    r"bill\s*pay|\bpay\b|payment|\bcheck\b|\bloan\b|borrow|margin|options?\s+trading|"
    r"beneficiar|\bconvert|recharacteriz|"
    r"direct\s+deposit|bank\s+account|financial\s+institution|routing|link\s+account|"
    # Word boundaries on both sides of the verb stems. "edit" inside
    # "Credit" and "chang" inside "Exchange" are the two that bit before.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\bset\s+up\b|enroll|enable|disable|\bdelet|\bremov(e|es|ed|ing|al)\b|"
    r"\bsubmit|\bconfirm\b|\bagree\b|\baccept\b|authoriz|\bapply\b|"
    r"request\b|\bstart\b|\bbegin\b|initiate|\bopen\s+an?\s+account\b|"
    r"log\s*out|logout|sign\s*out|password|username|"
    r"security\s+question|two-?step|contact\s+info|\baddress\b|\bemail\b|\bphone\b|"
    r"go\s+paperless|delivery\s+preferences|e-?delivery)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist.
SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|\bview\b|\bopen\b|\bprint\b|\bpdf\b|statement|document|"
    r"1099|5498|tax\s+form|tax\s+statement|tax\s+document|confirmation|"
    r"letter|notice|correspondence|history|annual|quarterly|monthly)", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# Links diagnose may follow while surveying. Narrower than the guard on
# purpose, since these are followed without a person choosing each one.
SURVEY_LINK_RE = re.compile(
    r"^(documents?|statements?|my\s+statements?|tax\s+(forms?|statements?|documents?)|"
    r"messages?|message\s+cent(er|re)|mailbox|inbox|correspondence|"
    r"document\s+history|account\s+history|history)$", re.I)


SECURITY_CHALLENGE_MARKERS = [
    "one-time passcode", "one time passcode", "enter the code", "verification code",
    "we sent a code", "text message", "authenticator", "confirm your identity",
    "verify your identity", "are you a robot", "captcha", "access denied",
    "your session has expired", "session timed out", "signed out",
]

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic"]


def looks_signed_out(page) -> bool:
    try:
        url = (page.url or "").lower()
    except Exception:
        # A page that cannot say where it is is not a signed-in page. This
        # answered False, which reads as "carry on", and it is the answer
        # safe_selects asks before deciding whether any control on the page
        # may be touched at all. The other forty-three apps let this raise,
        # which that treats as a refusal, so False was the odd answer and
        # the only unsafe one.
        return True
    if any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        pass
    return False


def detect_security_challenge(page) -> Optional[str]:
    """Names the passcode, CAPTCHA or throttling prompt on screen, or None.
    Visible text only. A page's source can carry every string its scripts
    could ever show, "verification code" included, on a normal day."""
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
    """The Document Access Hub. Any of its tabs will do for the API."""
    try:
        url = page.url or ""
        return (is_safe_url(url) and "ent-documentcenter" in url
                and not looks_signed_out(page))
    except Exception:
        return False


def goto_documents(page) -> bool:
    if on_documents_page(page):
        return True
    if URLS["documents"] and is_safe_url(URLS["documents"]):
        try:
            page.goto(URLS["documents"], wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            log.info("documents URL failed (%s)", type(e).__name__)
    return on_documents_page(page)


def ensure_statements(page) -> bool:
    return goto_documents(page)


# -- documents ----------------------------------------------------------------------

import zlib as _zlib
from datetime import datetime as _dt, timedelta as _td, timezone as _tz


def _parse_date_from_page(text: str) -> str:
    """'Feb 9, 2026', '02/09/2026' or '2026-02-09' -> '2026-02-09', else ''."""
    s = (text or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?!\d)", s)
    if m:
        return s[:10]
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    m = re.match(r"^([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}), (\d{4})$", s)
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    if m and m.group(1) in months:
        return "%s-%02d-%02d" % (m.group(3), months.index(m.group(1)) + 1, int(m.group(2)))
    return ""


def parse_date(text):
    """The date this provider's page is showing, as YYYY-MM-DD.

    The reading is below, unchanged. This only refuses to believe a result
    that names a day which does not exist, because a reference number is
    shaped like a date and used to be taken for one."""
    return _checked_date(_parse_date_from_page(text), "")


def epoch_date(value) -> str:
    """Fidelity's dates are epoch seconds at midnight Eastern. Twelve hours
    on, read as UTC, is that calendar day in either half of the year."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return ""
    if v > 10 ** 11:           # milliseconds
        v //= 1000
    if v <= 0:
        return ""
    return (_dt.fromtimestamp(v, _tz.utc) + _td(hours=12)).strftime("%Y-%m-%d")


# Runs inside the page. One POST with the page's own app headers and the
# session cookies the browser already holds. Returns status and the parsed
# body. Nothing about the session enters this process.
_POST_JS = """async ({url, body, headers}) => {
  const target = new URL(url, location.href);
  const host = target.hostname;
  if (target.protocol !== 'https:' || !(host === 'fidelity.com' || host.endsWith('.fidelity.com'))) {
    throw new Error('Refusing an off-host request');
  }
  const h = Object.assign({'Accept': 'application/json', 'Content-Type': 'application/json'}, headers);
  const r = await fetch(url, {method: 'POST', credentials: 'include', headers: h,
                              body: JSON.stringify(body), redirect: 'error'});
  const raw = await ppRead(r);
  let j = null;
  try { j = JSON.parse(new TextDecoder().decode(raw)); } catch (e) {}
  return {status: r.status, json: j};
}"""


def _post(page, url: str, body: dict) -> dict:
    if not is_safe_url(url):
        raise ValueError("refusing an off-host request")
    res = intake.evaluate(page, _POST_JS, {"url": url, "body": body, "headers": APP_HEADERS})
    status = res.get("status")
    if status in (401, 403):
        raise SessionExpired("Fidelity answered %s" % status)
    if status != 200:
        raise RuntimeError("Fidelity answered %s for %s" % (status, url.rsplit("/", 1)[-1]))
    return res.get("json") or {}


def list_accounts(page) -> dict:
    """acctNum -> {"type": acctType, "name": display name}."""
    body = {"acctCategory": "Brokerage,StockPlans,Annuity,Charitable,FidelityCreditCards,"
                            "InternalDigital,BrokerageLending,RegisteredStock,WorkplaceBenefits,"
                            "WorkplaceContributions",
            "filters": {"returnCustomerAttrDetail": True, "returnPreferenceDetail": True,
                        "returnAcctRelAttrDetail": True, "returnAcctIndDetail": True,
                        "returnOrderedAccounts": True, "returnAcctStateDetail": True}}
    j = _post(page, API["accounts"], body)
    out = {}
    for a in j.get("acctDetails") or []:
        num = str(a.get("acctNum") or "")
        if not num:
            continue
        pref = a.get("preferenceDetail") or {}
        name = pref.get("name") or pref.get("defaultAcctName") or a.get("acctSubTypeDesc") or a.get("acctType") or ""
        out[num] = {"type": a.get("acctType") or "Brokerage", "name": str(name).strip()}
    return out


def account_label(num: str, accounts: dict) -> str:
    """'BrokerageLink 1234', never the whole number."""
    info = accounts.get(num) or {}
    tail = num[-4:] if num else ""
    name = info.get("name") or ""
    return (name + " " + tail).strip() if name else tail


def list_kind(page, doc_type: str, year: int) -> List[dict]:
    """One year of one kind, as the API returns it."""
    body = {"startDate": "%d-01-01" % year, "endDate": "%d-12-31" % year,
            "docType": doc_type, "hasCryptoAccount": False,
            "annuityAccountLookup": doc_type == "STMT"}
    j = _post(page, API["list"], body)
    return ((j.get("statement") or {}).get("docDetails") or {}).get("docDetail") or []


def list_tax_year(page, year: int) -> List[dict]:
    j = _post(page, API["taxforms"], {"taxYear": str(year)})
    return ((j.get("taxSeason") or {}).get("taxFormDetails") or {}).get("taxFormDetail") or []


def _first(d: dict, *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return ""


def _row(kind: str, category: str, d: dict, accounts: dict, doc_type: str,
         year: Optional[int] = None) -> Optional[dict]:
    dd = d.get("docDetail") or {}
    acct_list = (d.get("acctDetails") or {}).get("acctDetail") or []
    first_acct = acct_list[0] if isinstance(acct_list, list) and acct_list else (acct_list if isinstance(acct_list, dict) else {})
    num = str(_first(d, "acctNum", "accountNumber", "accountNum", "acctNo") or first_acct.get("acctNum") or "")
    date = epoch_date(_first(d, "periodEndDate", "generatedDate", "availableDate", "date", "formDate", "issueDate") or dd.get("docPeriodEndDate") or dd.get("docGeneratedDate"))
    if not date:
        date = parse_date(str(_first(d, "periodEndDate", "generatedDate", "availableDate", "date", "formDate", "issueDate") or dd.get("docPeriodEndDate") or dd.get("docGeneratedDate")))
    if not date and doc_type == "TAX":
        ty = _first(d, "taxYear", "year") or (str(year) if year else "")
        if ty and str(ty).isdigit():
            date = f"{ty}-12-31"
    if not date:
        return None
    label = account_label(num, accounts)
    if not label:
        explicit_name = str(_first(d, "accountName", "accountDisplayName", "acctName") or first_acct.get("nickname") or "").strip()
        if explicit_name:
            label = explicit_name
        elif not num:
            label = COMBINED
        else:
            tail = num[-4:] if len(num) >= 4 else num
            label = f"Account {tail}"
    acct_type = (accounts.get(num) or {}).get("type") or first_acct.get("acctType") or "Brokerage"
    title = kind
    if doc_type == "STMT" and d.get("periodStartDate") and d.get("periodEndDate"):
        # The hub calls every one "PI Monthly/Quarterly Statement". The
        # period says which, and the filename should too.
        try:
            days = (int(d["periodEndDate"]) - int(d["periodStartDate"])) / 86400
            title = "Quarterly Statement" if days > 45 else "Monthly Statement"
        except (TypeError, ValueError):
            pass
    if doc_type == "TAX":
        name = str(_first(d, "docName", "formName", "taxFormName", "formType", "taxFormType",
                          "type", "description", "documentName") or "Tax Form")
        ty = _first(d, "taxYear", "year") or (str(year) if year else "")
        if ty and str(ty) not in name:
            title = f"{ty} {name}"
        else:
            title = name
    start = epoch_date(d.get("periodStartDate") or dd.get("docPeriodStartDate"))
    if not start and doc_type == "TAX":
        ty = _first(d, "taxYear", "year") or (str(year) if year else "")
        if ty and str(ty).isdigit():
            start = f"{ty}-01-01"
    is_tax = doc_type in ("TAX", "TF")
    # The year the hub lists it under, which its date may not be in.
    listed_year = str(_first(d, "taxYear", "year") or year or "") if is_tax else ""
    return {
        "title": title, "date": date, "account": label, "category": category,
        "tax_year": listed_year if listed_year.isdigit() else "",
        "item_id": str(_first(d, "id", "docId", "documentId", "taxFormId") or dd.get("docId") or ""),
        "client_id": ("TF|" if is_tax else doc_type + "|") + acct_type,        # what the download call needs
        "period_start": start, "href": API["tax_download"] if is_tax else API["download"],
    }


def tidy(text) -> str:
    """A name as a record keeps it, every run of spaces one space and none at
    either end. A fresh row is read through this too, or a name with a doubled
    space was never its own record's."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _rows_of(items: List[dict], kind: str, category: str, accounts: dict, doc_type: str,
             year: int) -> List[dict]:
    """The documents of one answer. Discover and a download's fresh listing
    both read an answer here, so both number the same rows."""
    rows = []
    for d in items:
        fmt = ((d.get("formatTypes") or {}).get("formatType") or {})
        if fmt and fmt.get("isPDF") is False:
            continue
        r = _row(kind, category, d, accounts, doc_type, year=year)
        if r:
            rows.append(r)
    return rows


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every statement, trade confirmation and tax form the hub lists, one
    year at a time, newest first. `keep` is the run's scope predicate over
    year labels, so a scoped run does not ask for years it will throw away.
    Which kinds are asked for follows document_types in the config. A year
    that will not answer raises, so the list is never noted as whole."""
    wanted = set((config or {}).get("document_types") or [c for _, c in KINDS.values()])
    accounts = list_accounts(page)
    this_year = _dt.now().year
    years = [y for y in range(this_year, FIRST_YEAR - 1, -1) if keep is None or keep(str(y))]
    rows: List[dict] = []
    for doc_type, (kind, category) in KINDS.items():
        if category not in wanted:
            continue
        for y in years:
            items = list_kind(page, doc_type, y)
            log.info("%s %d: %d", kind, y, len(items))
            rows.extend(_rows_of(items, kind, category, accounts, doc_type, y))
    if "Tax Document" in wanted:
        # A tax year is listed once it has ended, and its forms can be dated
        # in the next one, so a scope that holds a year asks the year before.
        # A form dated two or more years after its tax year is listed only by
        # a run with no scope.
        for y in range(this_year - 1, FIRST_YEAR - 1, -1):
            if keep is not None and not (keep(str(y)) or keep(str(y + 1))):
                continue
            items = list_tax_year(page, y)
            log.info("tax forms %d: %d", y, len(items))
            rows.extend(_rows_of(items, "Tax Form", "Tax Document", accounts, "TAX", y))
    return rows


def tax_year_of(title: str, listed="") -> int:
    """A tax form's tax year, from what the listing gave, or else the one
    year its title names that the hub could list. A form's number is shaped
    like a year, so "1099-R 2025" is 2025, never 1099. Zero when neither
    says."""
    if listed and str(listed).isdigit():
        return int(listed)
    named = {int(y) for y in re.findall(r"(?<!\d)\d{4}(?!\d)", title or "")}
    named = [y for y in named if FIRST_YEAR <= y < _dt.now().year]
    return named[0] if len(named) == 1 else 0


def resolve_item(page, title: str, date: str, account: str, occurrence: int = 0,
                 item_id: str = "", tax_year: int = 0, *, number_rows,
                 twins: int = 1) -> Optional[dict]:
    """The document's own row of a fresh listing of its year, or None when
    the listing no longer shows it.

    `number_rows` numbers the listing as Discover numbered it, the stored
    ids first, so a row answers to `occurrence` and no two documents can
    come to one row. `occurrence` counts across accounts and was never a
    place within one. An id may not outlast a session, so a row found by
    its number and not by `item_id` is taken only when the listing shows as
    many documents alike as the app knows (`twins`). Anything less raises
    NotToldApart rather than guess."""
    year = int(date[:4])
    accounts = list_accounts(page)
    doc_type = None if tax_year else next(
        (k for k, (kind, _) in KINDS.items()
         if kind == title or (k == "STMT" and title.endswith("Statement"))), None)
    if doc_type:
        items = list_kind(page, doc_type, year)
        kind, category = KINDS[doc_type]
    else:
        year = tax_year_of(title, tax_year) or year
        items = list_tax_year(page, year) if year < _dt.now().year else []
        doc_type, kind, category = "TAX", "Tax Form", "Tax Document"
    rows = _rows_of(items, kind, category, accounts, doc_type, year)
    numbers = number_rows(rows)
    alike = [i for i, r in enumerate(rows) if tidy(r["title"]) == title and r["date"] == date
             and tidy(r["account"]) == (account or COMBINED)]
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


def fetch_pdf(page, item_id: str, doc_type: str, acct_type: str) -> bytes:
    """The PDF bytes for one document, through the page."""
    is_tax = doc_type in ("TF", "TAX")
    url = API["tax_download"] if is_tax else API["download"]
    req_doc_type = "TF" if is_tax else doc_type
    j = _post(page, url, {"id": item_id, "formatType": "PDF",
                          "docType": req_doc_type, "acctType": acct_type})
    dd = (j.get("document") or {}).get("docDetail") or {}
    content = dd.get("content") or ""
    if not content:
        return b""
    try:
        raw = intake.decode(content)
        if raw[:4] != b"%PDF" and str(dd.get("deflated", "")).upper().startswith("Y"):
            for wbits in (15, -15, 31):
                try:
                    raw = intake.inflate(raw, wbits)
                    break
                except _zlib.error:
                    continue
    except intake.TooLarge:
        return b""
    return raw


def download_document(page, title: str, date: str, out_path: Path, occurrence: int = 0,
                      item_hint: str = "", client_hint: str = "", account: str = "",
                      tax_year: int = 0, *, number_rows, twins: int = 1) -> str:
    """Save one document, and answer the id its bytes came from, or "" when
    nothing was saved. Looks it up again by kind, account and date first,
    and falls back to the stored id only when the listing no longer shows
    it. Which row is its own is resolve_item's to say, and it raises
    NotToldApart when that cannot be told."""
    found = resolve_item(page, title, date, account, occurrence, item_id=item_hint,
                         tax_year=tax_year, number_rows=number_rows, twins=twins)
    item_id = (found or {}).get("item_id") or item_hint
    client = (found or {}).get("client_id") or client_hint or "STMT|Brokerage"
    if not item_id:
        log.warning("no id for %s %s", title, date)
        return ""
    doc_type, _, acct_type = client.partition("|")
    data = fetch_pdf(page, item_id, doc_type or "STMT", acct_type or "Brokerage")
    if not data.startswith(b"%PDF"):
        log.warning("not a PDF for %s %s (%d bytes)", title, date, len(data))
        return ""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shared_folder.write_bytes(out_path, data)
    return item_id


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


def survey(page, dwell_ms: int = 4000, max_follow: int = 6) -> dict:
    """What the signed-in Document Access Hub looks like, without downloading anything.

    Records the page, its headings and controls with the guard's verdict on
    each, and every JSON response fidelity.com sends while the page settles. Then
    follows, one at a time and back again, the few links whose text is
    exactly a document word, recording the same for each. Bodies
    are recorded as shape only, never values, and any run of six digits is
    masked. No screenshot, a retirement account page shows balances."""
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
                    body = whole_json(res.json())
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
        start = _page_summary(page)
        report["pages"].append(start)
        followed = 0
        for c in start["controls"]:
            if followed >= max_follow or c["role"] != "link" or not c["survey"]:
                continue
            if not is_safe_control(c["text"]):
                continue
            try:
                link = page.get_by_role("link", name=re.compile(
                    "^" + escape_for_locator(c["text"].replace("#", "")) + "$", re.I)).first
                if link.count() == 0:
                    continue
                before = page.url
                link.click(timeout=5000)
                page.wait_for_timeout(dwell_ms)
                if not is_safe_url(page.url or ""):
                    page.go_back()
                    continue
                summary = _page_summary(page)
                summary["followed_from"] = c["text"]
                report["pages"].append(summary)
                followed += 1
                if page.url != before:
                    page.go_back(wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(1500)
            except Exception as e:
                report.setdefault("notes", []).append(
                    "could not follow %r: %s" % (c["text"], str(e)[:120]))
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    return report
