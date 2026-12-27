"""ALL estatements.welcomelink.com selectors, addresses and page behavior live here.

When WelcomeLink changes its portal, repair this file only. The person signs in
and leaves the page with the e-Statements panel open. The list is read off that
page and each PDF is fetched inside it, so nothing is ever pressed here. What
was seen of the portal is written down above the statement list below.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from paperpull_core import pressing, redirects
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("welcomelink_docs.site")

ALLOWED_HOSTS = ('estatements.welcomelink.com',)

BASE = "https://estatements.welcomelink.com"
URLS = {
    "home": BASE + "/",
    # The portal's front page signs in. A management company's branded
    # page (?b=<its code>) is on the same host, and the person may use it.
    "login": BASE + "/",
}

class SessionExpired(RuntimeError):
    """WelcomeLink answered with a sign-in page instead of a document.
    The engine stops a run on it."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


# ---------------------------------------------------------------------------
# Labels for the Diagnose survey only. This app never presses even a matching
# control. Review every label, surrounding action and destination, and tune the
# blocklist, before removing this app from CLICK_NOTHING.
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, paying a bill
    r"(transfer|\bwire\b|\bpay\b|\bpays\b|\bpaid\b|payment|autopay|auto\s*pay|\bbill\s*pay|"
    r"\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bpremiums?\b|\bdue\b|\bbalance\b|"
    r"\bredeem|\bclose\s+(?:[\w'-]+\s+){0,3}?accounts?\b|\bclickpay\b|\bconvert|"
    r"\bapply\b|\bapplication|\bbuy\b|\bsell\b|\bswitch\b|\bcompare|\bshop\b|\bagents?\b|"
    # Ordering, requesting, signing and uploading, and how documents arrive.
    # A mailed copy or a switch between paper and online can change what
    # the account holder gets.
    r"\border\b|\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bpaperless|\bgo\s+green|"
    r"\bmail\s+(me|it|my)|\bemail\s+(me|it|my)|\bduplicate|\breprint|\bdelivery\s+(preference|option)|"
    r"\badd\s+to\s+(wallet|apple|google)|\bwallet\b|\bapp\s+store|\bdownload\s+the\s+app|"
    # The account and the person's own data, and every way to change something
    r"\block\b|\bunlock|\bfreeze|\bunfreeze|\breplac|\bactivat|\bpin\b|\blost\b|\bstolen\b|"
    r"\bfraud\b|\bdispute|\balerts?\b|"
    r"\bnotifications?\b|\benrol|\bregister|\bnickname|\bauthori[sz]|"
    r"\bpassword|\bpasscode|\busername|\bprofile\b|\bsettings?\b|\bpreferences?\b|"
    r"\baddress\b|\be-?mail\b|\bphone\b|contact\s+(info|information|details)|\bchat\b|"
    # Word boundaries on both sides of the verb stems, so "Credit" stays
    # allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|\bmodif|"
    r"\bset\s+up\b|\bdelet|\bremov(e|es|ed|ing|al)\b|\bcancel|\bsubmit|\bconfirm\b|"
    r"\baccept\b|\bagree\b|\bmark\s+as\s+read\b|\barchive\b|"
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist. A statement row reads "YYYY Month - ... Statement".
# This app presses no control at all; the guard still says which labels
# would be a statement's own.
SAFE_DOC_CONTROL_RE = re.compile(
    r"\A(?:Download statement|"
    r"20\d\d\s+(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s*-\s*[A-Za-z ]{0,40}?Statement)\Z", re.I)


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
    "one-time code", "one time code", "one-time passcode", "enter the code",
    "verification code", "we sent a code", "are you a robot", "captcha", "access denied",
    "press & hold", "press and hold", "verify you are human", "verify you are a human",
    "your session has expired", "session timed out", "too many attempts",
]

# Lowercased address fragments of a sign-in page. The address of a first
# shell's sign-in is not known, so these are the routes sites commonly draw
# one on. The password field below notices any sign-in form these miss.
LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/"]

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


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
    """WelcomeLink's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the statement list and one statement's PDF ----------------------------------
#
# Observed on the signed-in account page (masked structure survey, never page
# values): one panel, div.statement-list, holds ul.list-group > li > a rows.
# Each row is <a href="#" class="download-statement-..."
# data-statementguid="GUID">YYYY Month - ... Statement</a>, and the page's own
# downloadStatement(guid) opens view/statement.cfm?<session>&sg=GUID in a new
# tab, which ends on /minLib/couponPrototype/<digits>_<MM-DD-YY>.pdf served as
# application/pdf on this same host. No year menu, no paging.
#
# This app presses nothing. It reads the rows, and fetches a statement the way
# the page's own function asks for it, inside the page, so the session part of
# the address (the page's ftk) never leaves the page: not into Python, a log,
# a record or a file.

MONTHS = ("january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december")
_LABEL_RE = re.compile(r"\A\s*(20\d\d)\s+([A-Za-z]+)\s*-\s*([A-Za-z ]{0,40}?)\s*Statement\s*\Z", re.I)
_GUID_RE = re.compile(r"\A[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\Z")
STATEMENT_PATH = "/minLib/couponPrototype/"


class ListStopped(Exception):
    """The statement list has a part this could not read, so what was read
    is not known to be all of it. Its words are this module's own, never the
    page's."""


class SeveralAccounts(ListStopped):
    """The sign-in shows more than one property. Telling their statements
    apart has not been observed, so the run stops rather than guess."""


class ListNotRead(ListStopped):
    """The statement panel was not there, or showed rows this app does not
    recognise, so the list is not known to be whole."""


class NotSaved(Exception):
    """One statement was refused for a reason a person can act on, and the run
    goes on. Which reason is its kind, said in WHY_NOT_SAVED's words."""


class Redirected(NotSaved):
    """The portal answered with a redirect, which is never followed."""


class OtherMonth(NotSaved):
    """The PDF's own name is dated in another month than the month before
    the row's, the month its statement is dated in."""


class NotToldApart(NotSaved):
    """Several rows have the label and none has the id."""


# What a person is told, and the short lowercase reason a failure file keeps
# (paperpull_core.failure), by the kind of refusal.
WHY_NOT_SAVED = {
    "Redirected": "WelcomeLink sent the request for this statement on to another address, "
                  "and PaperPull does not follow it there",
    "OtherMonth": "WelcomeLink answered with a PDF not dated in the month before the one "
                  "the list shows, the month its statement is dated in",
    "NotToldApart": "The list shows more than one statement with this month and title, "
                    "and does not say which one this is",
}
FAILURE_REASONS = {
    "Redirected": "the request was redirected and not followed",
    "OtherMonth": "the pdf was not dated in the month before the listed one",
    "NotToldApart": "the list does not say which statement this is",
}


def _page_stopped(stop: ListStopped) -> pressing.Stop:
    """A stop of the list while a statement was sought, as a stop of the run
    that leaves the list unread, so the panel offers a run that reads it
    first rather than Continue, which would meet the same list."""
    return pressing.Stop("find the statement", "the statement list stopped", [
        "The statement list stopped before this statement was saved, since %s." % stop,
        "Nothing was pressed, and the run stops here rather than meet the same page "
        "for the next statement."], list_unread=True)


def parse_label(label: str) -> Optional[dict]:
    """'2026 October - Monthly Statement' -> date 2026-10-01, period 2026-10.
    None for any label that is not a year, a month name, and Statement."""
    m = _LABEL_RE.match(label or "")
    if not m:
        return None
    month = m.group(2).lower()
    if month not in MONTHS:
        return None
    mm = MONTHS.index(month) + 1
    return {"date": f"{m.group(1)}-{mm:02d}-01", "period": f"{m.group(1)}-{mm:02d}"}


_READ_LIST_JS = r"""() => {
  const panels = document.querySelectorAll('div.statement-list');
  const out = {panels: panels.length, accounts: document.querySelectorAll('.accountDiv').length,
               heading: '', rows: [], strays: 0};
  if (panels.length !== 1) return out;
  const p = panels[0];
  const h = p.querySelector('.panel-heading');
  out.heading = h ? (h.innerText || '') : '';
  for (const a of p.querySelectorAll('a')) {
    const guid = a.getAttribute('data-statementguid');
    if (!guid) { out.strays++; continue; }
    out.rows.push({label: (a.innerText || '').replace(/\s+/g, ' ').trim(), guid: guid});
  }
  return out;
}"""


def _account_tail(heading: str) -> str:
    """The last four digits of the account number the panel heading shows,
    and nothing else of it. '' when there is none."""
    digits = re.findall(r"\d{4,}", heading or "")
    return digits[-1][-4:] if digits else ""


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every statement in the panel, as {title, date, period, account,
    document_id}. Fails closed: no panel, more than one property, a row it
    cannot read, or an unknown link in the panel stops the run, and an empty
    panel is never taken for 'no statements'."""
    if page is None or not is_safe_url(page.url or "") or looks_signed_out(page):
        raise ListNotRead("no signed-in WelcomeLink page is open")
    try:
        page.wait_for_selector("div.statement-list", timeout=15000)
    except Exception:
        pass
    got = page.evaluate(_READ_LIST_JS)
    if got.get("accounts", 0) > 1:
        raise SeveralAccounts("more than one property is listed")
    if got.get("panels") != 1:
        raise ListNotRead("the statement panel was not found")
    if got.get("strays"):
        raise ListNotRead("the statement panel holds a link this app does not know")
    rows = got.get("rows") or []
    if not rows:
        # An empty state has not been observed, so it cannot be told apart
        # from a panel that has not loaded.
        raise ListNotRead("the statement panel shows no statements")
    account = _account_tail(got.get("heading", ""))
    docs, seen = [], set()
    for r in rows:
        when = parse_label(r.get("label", ""))
        guid = r.get("guid", "")
        if when is None or not _GUID_RE.match(guid):
            raise ListNotRead("a statement row was not in the expected form")
        if guid in seen:
            continue
        seen.add(guid)
        if keep is not None and not keep(when["date"][:4]):
            continue
        docs.append({"title": r["label"], "date": when["date"], "period": when["period"],
                     "account": account, "document_id": guid})
    return docs


# Fetches the statement the way the page's own downloadStatement asks for it,
# inside the page. statement.cfm first answers with a "Generating Document"
# page whose script, after a short delay, sends the window on to the next step
# of statement.cfm, which ends on the PDF. That hop is followed here, waiting
# the page's own delay, at most MAX_HOPS times, and only to statement.cfm on
# this page's own origin. The final address must be this origin and the
# statement path, and the answer a PDF; otherwise nothing is returned. The
# session part of each address stays in the page.
#
# An HTTP redirect is never followed. The browser would ask wherever it leads
# before this could see the address, a sign-out or a settings page included,
# and a page cannot read where an unfollowed one points. So each address is
# asked with redirect 'manual' and mode 'same-origin', and a redirect ends
# that statement. A page with a password field is the sign-in page, whatever
# its status, and ends the run.
MAX_HOPS = 4
_FETCH_JS = r"""async (guid) => {
  if (typeof ftk !== 'string' || !/^[0-9A-Fa-f-]{36}$/.test(guid)) return {err: 'no-route'};
  const ok = (u) => u.origin === location.origin && u.pathname.startsWith('/minLib/couponPrototype/')
                    && u.pathname.toLowerCase().endsWith('.pdf');
  const step = (u) => u.origin === location.origin && u.pathname === '/view/statement.cfm';
  let next = new URL('/view/statement.cfm?' + ftk + '&sg=' + encodeURIComponent(guid), location.origin);
  if (!step(next)) return {err: 'off-path'};
  for (let hop = 0; hop < 4; hop++) {
    const r = await fetch(next.href, {credentials: 'same-origin', mode: 'same-origin', redirect: 'manual'});
    if (r.type === 'opaqueredirect' || r.redirected) return {err: 'redirect'};
    const u = new URL(r.url);
    const ct = (r.headers.get('content-type') || '').toLowerCase();
    if (u.origin !== location.origin) return {err: 'off-site'};
    if (ct.includes('pdf')) {
      if (!ok(u)) return {err: 'off-path'};
      if (!r.ok) return {err: 'status', status: r.status};
      const buf = await ppRead(r);
      let s = '';
      for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
      return {b64: btoa(s), ct: ct, name: u.pathname.split('/').pop()};
    }
    const html = await ppText(r);
    if (new DOMParser().parseFromString(html, 'text/html').querySelector("input[type='password' i]")) {
      return {err: 'signed-out'};
    }
    if (!r.ok) return {err: 'status', status: r.status};
    // A direct link to the PDF, or the generating page's own next step.
    const pdf = html.match(/(?:https?:\/\/[^'"\s<>]+)?\/minLib\/couponPrototype\/[^'"\s<>?#]+\.pdf/i);
    const go = html.match(/location(?:\.href)?\s*=\s*['"]([^'"]+)['"]|location\.(?:replace|assign)\(\s*['"]([^'"]+)['"]/);
    if (pdf) { next = new URL(pdf[0], u.href); if (!ok(next)) return {err: 'off-path'}; continue; }
    if (!go) return {err: 'no-pdf', status: r.status};
    next = new URL(go[1] || go[2], u.href);
    if (!step(next)) return {err: 'off-path'};
    const wait = html.match(/Delay\s*=\s*(\d{1,5})\s*;/);
    await new Promise(res => setTimeout(res, Math.min(wait ? +wait[1] : 1000, 8000)));
  }
  return {err: 'too-many-steps'};
}"""


# The fetch's own refusal codes, as the fixed words a log line may say.
_REFUSALS = {"no-route": "no route", "off-site": "off site", "off-path": "off path",
             "redirect": "redirect", "signed-out": "signed out", "no-pdf": "no PDF",
             "status": "status", "too-many-steps": "too many steps"}


def month_before(period: str) -> str:
    """'2027-01' -> '2026-12'. The month a statement listed under `period`
    is dated in, since the list labels a statement by the month it is due."""
    year, month = int(period[:4]), int(period[5:7])
    return f"{year - 1}-12" if month == 1 else f"{year}-{month - 1:02d}"


def statement_date_from_name(name: str) -> str:
    """'<digits>_10-01-26.pdf' -> '2026-10-01', or '' when the name is not
    in that form. Only the date is ever read from the name."""
    m = re.search(r"_(\d{2})-(\d{2})-(\d{2})\.pdf\Z", name or "", re.I)
    if not m:
        return ""
    return f"20{m.group(3)}-{m.group(1)}-{m.group(2)}"


def _find_row(rows, title, account, document_id, alone) -> Optional[dict]:
    """The row of the statement wanted, or None when the list has none.

    By its id, and its label must still match. The portal can list the same
    statement under a new id. So with `alone`, when the app knows no other
    statement of this label, the one row that has the label is taken with
    the id it has now. With several of the label and none under the id
    nothing says which is which, and NotToldApart is raised."""
    alike = [r for r in rows if r["title"] == title
             and (not account or r["account"] == account)]
    match = [r for r in alike if document_id and r["document_id"] == document_id]
    if len(match) == 1:
        return match[0]
    if alone and len(alike) == 1:
        return alike[0]
    if len(alike) > 1:
        raise NotToldApart()
    return None


def download_document(page, title, date, out_path, occurrence=0, account="",
                      document_id="", alone=False, **kwargs) -> str:
    """Save one statement to out_path, and answer the id it was saved under,
    or "" when nothing was saved. The row is found again on the open page
    (_find_row), so a list that changed since Discover never saves the wrong
    statement. Raises NotSaved, whose kind is the reason."""
    from paperpull_core import intake, shared_folder
    if not is_safe_url(page.url or ""):
        return ""
    if looks_signed_out(page):
        raise SessionExpired()
    try:
        rows = collect_documents(page)
    except ListStopped as stop:
        raise _page_stopped(stop) from stop
    row = _find_row(rows, title, account, document_id, alone)
    if row is None:
        log.info("statement row not found again on the page")
        return ""
    try:
        got = intake.evaluate(page, _FETCH_JS, row["document_id"])
    except Exception as e:
        log.info("statement fetch failed (%s)", type(e).__name__)
        return ""
    if not got or got.get("err"):
        refusal = _REFUSALS.get((got or {}).get("err"), "nothing")
        log.info("statement fetch refused (%s)", refusal)
        err = (got or {}).get("err")
        if err == "signed-out" or (err == "no-pdf" and looks_signed_out(page)):
            raise SessionExpired()
        if err == "redirect":
            raise Redirected()
        return ""
    # The PDF's own name carries the statement's "As of" date, in the month
    # before the one the list labels it by, the month it is due. One of any
    # other month is not the statement asked for, and is never saved under
    # this month. A name with no date to read says nothing either way.
    named = statement_date_from_name(got.get("name", ""))
    if named and named[:7] != month_before(row["period"]):
        raise OtherMonth()
    data = intake.decode(got["b64"])
    if b"%PDF-" not in data[:1024]:
        log.info("statement answer was not a PDF (%d bytes)", len(data))
        return ""
    shared_folder.write_bytes(out_path, data)
    return row["document_id"]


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
                      else "(not on estatements.welcomelink.com)")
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


def has_statement_list(page) -> bool:
    """Whether the open tab, on this site and not a sign-in page, shows the
    e-Statements panel. Reads the page and presses nothing."""
    try:
        return (is_safe_url(page.url or "") and not looks_signed_out(page)
                and page.locator("div.statement-list").count() == 1)
    except Exception:
        return False
