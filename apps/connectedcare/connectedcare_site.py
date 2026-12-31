"""ALL www.connectedcarehealth.com selectors, addresses and page behavior live here.

When Connected Care changes its member portal, repair this file only. The
person signs in. The run opens Claims from the portal's own top menu when
another of its pages is showing, and reads the list off that page. For each
claim it presses the claim's own number, which opens the claim's details on
the same page. Those two are the only controls it presses. The details are
drawn into a PDF, and the original EOB, when the page offers one, is asked
for from the portal's document host. What was seen of the portal is written
down above the claim list below.
"""
from __future__ import annotations

import logging
import re
import sys
from datetime import date as _date
from typing import List, Optional
from urllib.parse import urlsplit

from paperpull_core import pressing, redirects, refused, urls
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.words import words_for as _words_for

log = logging.getLogger("connectedcare_docs.site")

ALLOWED_HOSTS = ('www.connectedcarehealth.com',)
# Where the portal keeps a claim's original EOB. Healthx runs the portal, and
# its Original EOB link leads here. Only a document is ever asked of this
# host, at this one path, and no tab is ever sent to it.
EOB_HOST = "secure.healthx.com"
EOB_PATH = "/v3app/Utils/SFile.ashx"

BASE = "https://www.connectedcarehealth.com"
URLS = {
    "home": BASE + "/",
    # The front page holds the sign-in form itself.
    "login": BASE + "/",
}


class SessionExpired(RuntimeError):
    """Connected Care answered with a sign-in page, or in a way only a
    session that has ended answers. The engine stops a run on it."""


class NoEOBAnswer(SessionExpired):
    """A claim's details opened, and the page never said whether the claim
    has an original EOB. The page asks the portal for that itself, and the
    question goes unanswered when the sign-in has ended, so the run stops."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


def is_eob_url(url: str) -> bool:
    """True only for the document host's EOB address, https, that host
    exactly, that path exactly, no user or port of its own."""
    try:
        u = urlsplit(url or "")
    except ValueError:
        return False
    return (u.scheme == "https" and (u.hostname or "") == EOB_HOST and u.port is None
            and not u.username and not u.password and u.path == EOB_PATH
            and bool(u.query) and not u.fragment)


def _words():
    """The app's own words, for saying what covered a control."""
    return _words_for("Connected Care", sys.modules[__name__])


# ---------------------------------------------------------------------------
# What may be pressed. The run presses two kinds of control, the top menu's
# Claims link and a claim's number in the Claims table, and only after their
# words pass is_safe_control.
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, paying a bill
    r"(transfer|\bwire\b|\bpay\b|\bpays\b|\bpaid\b|payment|autopay|auto\s*pay|\bbill\s*pay|"
    r"\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bpremiums?\b|\bdue\b|\bbalance\b|"
    r"\bredeem|\bclose\s+(?:[\w'-]+\s+){0,3}?accounts?\b|\binstamed\b|"
    r"\bapply\b|\bapplication|\bbuy\b|\bsell\b|\bswitch\b|\bcompare|\bshop\b|\bagents?\b|"
    # Ordering, requesting, signing and uploading, and how documents arrive.
    r"\border\b|\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bpaperless|\bgo\s+green|"
    r"\bmail\s+(me|it|my)|\bemail\s+(me|it|my)|\bduplicate|\breprint|\bdelivery\s+(preference|option)|"
    r"\badd\s+to\s+(wallet|apple|google)|\bwallet\b|\bapp\s+store|\bdownload\s+the\s+app|"
    # A question about a claim opens a form to the plan, and an ID card
    # can be ordered. Print opens the browser's print dialog.
    r"\bquestion|\bappeal|\bid\s+card|\bprint\b|"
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

# The two kinds of control the run presses: the top menu's Claims link, and
# a claim number as the Claims table shows it, digits, a dash, and a short
# suffix. Each whole, nothing else.
CLAIM_RE = re.compile(r"\A\d{6,12}-\d{1,3}\Z")
SAFE_DOC_CONTROL_RE = re.compile(r"\A(?:\d{6,12}-\d{1,3}|Claims)\Z", re.I)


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

# Every page of the portal, the signed-out front page included, is drawn at
# /v3app/a/ with an opaque query, so no address tells a sign-in page apart.
# The password field below does. These are kept for a portal that one day
# moves its sign-in to a page of its own.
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
    """Connected Care's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the claim list ---------------------------------------------------------------
#
# Observed on the signed-in Claims page (masked structure survey, never page
# values). The portal is Healthx's, ASP.NET with jQuery, and the table is drawn
# in the browser from the claims it fetched. One table.resultsTable in #claimSearch holds
# tr.claimRow.resultsRow[data-claim-number] rows under the headers Claim Number,
# Member, Date of Service, Provider, Total Charge, Plan Paid and Your
# Responsibility. Each cell carries its header's words in front of its value
# (tablesaw's stacked labels), and the claim cell "Show details" after it.
# More claims load as the page scrolls, a hundred at a time, and the page's
# own Healthx.memberData.claimSearchDef says allRecordsFetched and
# totalRecords. A member picker, select#selectMember, starts on All. A claim
# number reads 99999999-99. About three years of claims were listed.
# The home page has a Recent Claims table of the same class outside
# #claimSearch, with no claim rows, which is never taken for the list.

class ListStopped(Exception):
    """The claim list has a part this could not read, so what was read is
    not known to be all of it. Its words are this module's own, never the
    page's."""


class ListNotRead(ListStopped):
    """The Claims table was not there, was not all fetched, or showed rows
    this app does not recognise, so the list is not known to be whole."""


class NoMenu(ListNotRead):
    """A page of the site with neither the Claims table nor the menu's
    Claims link. Seen when the portal's session had timed out and its page
    had not yet turned into the sign-in page."""


class OneMember(ListStopped):
    """The member picker shows one member's claims, not All."""


class NotSaved(Exception):
    """One document was refused for a reason a person can act on, and the run
    goes on. Which reason is its kind, said in WHY_NOT_SAVED's words."""


class NoEOB(NotSaved):
    """The portal says this claim has no original EOB. Pharmacy claims have
    none. Not a failure."""


class ClaimNotShown(NotSaved):
    """The claim's number was pressed and its details did not open."""


class NotAPDF(NotSaved):
    """The document host answered the EOB link with something not a PDF."""


class WrongDocument(NotSaved):
    """The PDF does not carry the claim's number, or carries another's."""


class OffSite(NotSaved):
    """The page offered an EOB link to an address other than the document
    host's EOB address, and it was not asked."""


class EOBRefused(NotSaved):
    """The document host refused this claim's EOB, and the claims list read
    again still read, so the refusal is this EOB's own."""


# What a person is told, and the short lowercase reason a failure file keeps
# (paperpull_core.failure), by the kind of refusal.
WHY_NOT_SAVED = {
    "NoEOB": "Connected Care shows no original EOB for this claim",
    "ClaimNotShown": "The claim's details did not open when its number was pressed",
    "NotAPDF": "Connected Care answered the EOB link with something that is not a PDF",
    "WrongDocument": "The PDF that came does not carry this claim's number",
    "OffSite": "The EOB link pointed somewhere other than Connected Care's document host, "
               "and PaperPull does not ask it",
    "EOBRefused": "Connected Care refused this claim's EOB while its claims list still read",
}
FAILURE_REASONS = {
    "NoEOB": "the claim has no original eob",
    "ClaimNotShown": "the claim details did not open",
    "NotAPDF": "the eob answer was not a pdf",
    "WrongDocument": "the pdf was not of this claim",
    "OffSite": "the eob link was off the document host",
    "EOBRefused": "the eob was refused while the list still read",
}

# The two documents each claim gives, by the title prefix this app makes.
DETAILS = "Claim Details"
EOB = "Original EOB"


def _page_stopped(stop: ListStopped) -> pressing.Stop:
    """A stop of the list while a claim was sought, as a stop of the run that
    leaves the list unread, so the panel offers a run that reads it first
    rather than Continue, which would meet the same list."""
    return pressing.Stop("find the claim", "the claim list stopped", [
        "The claim list stopped before this claim was saved, since %s." % stop,
        "Nothing more was pressed, and the run stops here rather than meet the same page "
        "for the next claim."], list_unread=True)


_READ_LIST_JS = r"""() => {
  const out = {tables: document.querySelectorAll('#claimSearch table.resultsTable').length, def: false,
               all: null, total: null, picker: null, headers: [], rows: [], strays: 0};
  const d = window.Healthx && Healthx.memberData && Healthx.memberData.claimSearchDef;
  if (d && typeof d === 'object') {
    out.def = true; out.all = d.allRecordsFetched === true;
    out.total = typeof d.totalRecords === 'number' ? d.totalRecords : null;
  }
  const sel = document.getElementById('selectMember');
  if (sel && sel.selectedIndex >= 0) out.picker = (sel.options[sel.selectedIndex].text || '').trim();
  if (out.tables !== 1) return out;
  const t = document.querySelector('#claimSearch table.resultsTable');
  // textContent, not innerText: the page sets the headers in capitals with
  // CSS, which innerText reports.
  out.headers = [...t.querySelectorAll('thead th')].map(th => (th.textContent || '').replace(/\s+/g, ' ').trim());
  const strip = (text, head) => {
    let s = (text || '').replace(/\s+/g, ' ').trim();
    if (head && s.toLowerCase().startsWith(head.toLowerCase())) s = s.slice(head.length).trim();
    return s;
  };
  for (const tr of t.querySelectorAll('tbody tr')) {
    if (!tr.matches('tr.claimRow.resultsRow')) { out.strays++; continue; }
    const cells = [...tr.children];
    const heads = out.headers.map(h => h.toLowerCase());
    const at = (name) => { const i = heads.indexOf(name.toLowerCase()); return i >= 0 && cells[i] ? cells[i] : null; };
    const links = tr.querySelectorAll('a.claimRow');
    const member = at('Member'), dos = at('Date of Service');
    out.rows.push({claim: tr.getAttribute('data-claim-number') || '',
                   link: links.length === 1 ? (links[0].textContent || '').trim() : '',
                   links: links.length,
                   member: member ? strip(member.textContent, 'Member') : '',
                   dos: dos ? strip(dos.textContent, 'Date of Service') : ''});
  }
  return out;
}"""

NEEDED_HEADERS = ("Claim Number", "Member", "Date of Service")


def parse_service_date(text: str) -> str:
    """'3/7/2026' -> '2026-03-07'. '' for anything that is not one m/d/yyyy
    date that exists."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", (text or "").strip())
    if not m:
        return ""
    try:
        return _date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return ""


def read_claims(page) -> List[dict]:
    """Every claim on the Claims page, as {claim, member, date}. Fails
    closed: no table, a table not all fetched, a count that does not match
    the rows, a row it cannot read, a claim listed twice, one member picked
    rather than All, or no claims at all stops the run."""
    if page is None or not is_safe_url(page.url or "") or looks_signed_out(page):
        raise ListNotRead("no signed-in Connected Care page is open")
    try:
        page.wait_for_selector("#claimSearch table.resultsTable tr.claimRow", timeout=15000, state="attached")
    except Exception:
        pass
    got = page.evaluate(_READ_LIST_JS)
    if got.get("tables") != 1:
        raise ListNotRead("the Claims table was not found")
    if got.get("picker") not in (None, "All"):
        raise OneMember("the member picker is not on All")
    heads = [str(h).lower() for h in (got.get("headers") or [])]
    if not all(h.lower() in heads for h in NEEDED_HEADERS):
        raise ListNotRead("the Claims table does not have the expected columns")
    if not got.get("def") or got.get("all") is not True:
        raise ListNotRead("the Claims page has not fetched all of its claims")
    if got.get("strays"):
        raise ListNotRead("the Claims table holds a row this app does not know")
    rows = got.get("rows") or []
    if got.get("total") != len(rows):
        raise ListNotRead("the Claims page counts a different number of claims than it shows")
    if not rows:
        # An empty Claims page has not been observed, so it cannot be told
        # apart from one that has not loaded.
        raise ListNotRead("the Claims table shows no claims")
    claims, seen = [], set()
    for r in rows:
        claim, when, member = r.get("claim", ""), parse_service_date(r.get("dos", "")), r.get("member", "")
        if (not CLAIM_RE.match(claim) or r.get("links") != 1 or r.get("link") != claim
                or not when or not member):
            raise ListNotRead("a claim row was not in the expected form")
        if claim in seen:
            raise ListNotRead("a claim number is listed twice")
        seen.add(claim)
        claims.append({"claim": claim, "member": member, "date": when})
    return claims


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Two documents for every claim on the Claims page, its details and its
    original EOB, as {title, date, period, account, document_id}. The
    account is the claim's member, and the id its claim number. `keep`
    takes a year and says whether its claims are in scope."""
    docs = []
    for c in read_claims(page):
        if keep is not None and not keep(c["date"][:4]):
            continue
        for prefix in (DETAILS, EOB):
            docs.append({"title": f"{prefix} {c['claim']}", "date": c["date"],
                         "period": c["date"][:7], "account": c["member"],
                         "document_id": c["claim"]})
    return docs


# The top menu (ul#hxUserMenu) holds one link whose words are CLAIMS, to an
# opaque address on this same host. Pressing it opens the Claims page, which
# draws its table from the claims it fetches, a hundred at a time, more as the
# window scrolls to its end.
_MENU_CSS = "#hxUserMenu a.m1-Shell-NavItemLink"
# Handed to the browser, whose regular expressions know ^ and $ but not \A
# and \Z. Its words are read again in Python before the press.
MENU_WORDS_RE = re.compile(r"^\s*claims\s*$", re.I)
_FETCHED_JS = r"""() => {
  const d = window.Healthx && Healthx.memberData && Healthx.memberData.claimSearchDef;
  return {all: !!(d && d.allRecordsFetched === true),
          rows: document.querySelectorAll('#claimSearch table.resultsTable tr.claimRow').length,
          loading: !![...document.querySelectorAll('.LoadingClaims')].find(e => e.offsetParent)};
}"""
SCROLLS = 40
CLAIMS_WAIT_MS = 30000


def go_to_claims(page) -> None:
    """The Claims page, opened from the portal's own top menu when another
    page of the portal is showing, with every claim fetched. Raises
    ListNotRead when the menu has no one Claims link of this site, or the
    table never loads whole, and SessionExpired on a sign-in page."""
    if page is None or not is_safe_url(page.url or ""):
        raise ListNotRead("no Connected Care page is open")
    if looks_signed_out(page):
        raise SessionExpired()
    if page.locator("#claimSearch table.resultsTable").count() != 1:
        _press_claims_menu(page)
    _fetch_every_claim(page)


def _press_claims_menu(page) -> None:
    menu = page.locator(_MENU_CSS).filter(has_text=MENU_WORDS_RE)
    try:
        found = menu.count()
        if found == 0:
            raise NoMenu("the page has no Claims link")
        if found != 1:
            raise ListNotRead("the menu has no one Claims link")
        words = (menu.inner_text(timeout=3000) or "").strip()
        href = menu.get_attribute("href") or ""
    except ListNotRead:
        raise
    except Exception as e:
        raise ListNotRead("the Claims link could not be read (%s)" % type(e).__name__)
    target = urls.join(page.url or "", href)
    if words.lower() != "claims" or not is_safe_control(words) or not is_safe_url(target):
        raise ListNotRead("the guard refused the Claims link")
    pressing.click(page, menu, css=_MENU_CSS, what="the Claims link in the menu",
                   words=_words(), step="open the claims")
    try:
        page.wait_for_selector("#claimSearch table.resultsTable tr.claimRow", timeout=CLAIMS_WAIT_MS,
                               state="attached")
    except Exception:
        pass
    if not is_safe_url(page.url or ""):
        raise ListNotRead("the Claims link led off the site")
    if looks_signed_out(page):
        raise SessionExpired()


def _fetch_every_claim(page) -> None:
    """Scroll the Claims page to its end until it says every claim is
    fetched. Only the window scrolls. A table that stops growing first is
    left for read_claims to refuse."""
    still = 0
    seen = -1
    for _ in range(SCROLLS):
        got = page.evaluate(_FETCHED_JS) or {}
        if got.get("all"):
            return
        if not got.get("loading"):
            still = still + 1 if got.get("rows") == seen else 0
            if still >= 3:
                return
            seen = got.get("rows")
            page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(1500)


def has_claims_menu(page) -> bool:
    """Whether the open tab, on this site and not a sign-in page, shows the
    portal's top menu with its one Claims link. Reads and presses nothing."""
    try:
        return (is_safe_url(page.url or "") and not looks_signed_out(page)
                and page.locator(_MENU_CSS).filter(
                    has_text=MENU_WORDS_RE).count() == 1)
    except Exception:
        return False


def has_claims_list(page) -> bool:
    """Whether the open tab, on this site and not a sign-in page, shows the
    Claims table. Reads the page and presses nothing."""
    try:
        return (is_safe_url(page.url or "") and not looks_signed_out(page)
                and page.locator("#claimSearch table.resultsTable").count() == 1)
    except Exception:
        return False


# -- one claim's details and its original EOB ---------------------------------------
#
# Pressing a claim's number runs the page's own claimClicked, which draws the
# claim's details into #claimDetails from the claims it already fetched, sets
# the address's fragment to #claim=<number>, and asks the portal for the
# claim's original EOB link. Then exactly one of .original_view_container
# (holding a.original_view_link to secure.healthx.com) and
# .original_view_unavailable shows. Setting the fragment alone shows an empty
# details panel, so the press is needed. Setting it back to #claims shows the
# table again, still loaded, and asks nothing of the portal.

_CLAIM_STATE_JS = r"""(claim) => {
  const heads = [...document.querySelectorAll('#claimDetails h3')].map(h => (h.innerText || '').trim());
  const ov = document.querySelector('.original_view_container');
  const un = document.querySelector('.original_view_unavailable');
  const shown = (el) => !!(el && el.offsetParent);
  const link = ov ? ov.querySelector('a.original_view_link') : null;
  return {head: heads.includes('Claim #' + claim), others: heads.filter(h => /^Claim #/.test(h) && h !== 'Claim #' + claim).length,
          eob: shown(ov), none: shown(un), href: shown(ov) && link ? link.href : '',
          password: !!document.querySelector("input[type='password' i]")};
}"""

# The claim's details as the page drew them, without the EOB link, its
# "not available" words, buttons or scripts. Drawn later with nothing able
# to run (receipt_pdf.inert_pdf_bytes).
# The claim's details as shown, for drawing. Walked beside the live page so
# that what it hides is left out: tablesaw keeps each column's name a second
# time in every header and cell, shown only on a narrow screen. Buttons, the
# "Return to Claim Search" and "I have a question about a claim" links among
# them, are dropped whole, and other links keep only their words.
_DETAILS_HTML_JS = r"""(claim) => {
  const box = document.getElementById('claimDetail');
  if (!box) return '';
  const copy = box.cloneNode(true);
  const live = [box, ...box.querySelectorAll('*')];
  const dead = [copy, ...copy.querySelectorAll('*')];
  const drop = [];
  if (live.length === dead.length) {
    live.forEach((el, i) => {
      const st = getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden') drop.push(dead[i]);
    });
  }
  drop.forEach(el => el.remove());
  copy.querySelectorAll('script, style, button, input, select, form, iframe, ' +
                        '.original_view_container, .original_view_unavailable, ' +
                        '#divDisplayOriginalView, .LoadingClaimsVO, .buttonParent, ' +
                        'a.button, .tablesaw-cell-label, .tablesaw-bar, .tablesaw-advance')
      .forEach(el => { const li = el.closest('li'); (li && copy.contains(li) ? li : el).remove(); });
  copy.querySelectorAll('ul, ol').forEach(el => { if (!el.textContent.trim()) el.remove(); });
  copy.querySelectorAll('a').forEach(a => a.replaceWith(document.createTextNode(a.textContent)));
  return copy.outerHTML;
}"""


DETAILS_WAIT_MS = 20000

# The page asks this, on its own host, whether a claim has an original EOB,
# and shows "Original EOB" or "Original Claim View Not Available" from the
# answer. A tab left showing the Claims table after its sign-in ended still
# drew "Not Available" for a claim that has one, before the page turned into
# the sign-in page (live, 2026-12-27). So the page's answer is believed only
# beside a 200 answer to this request for that claim. Signed in, a claim
# with no original EOB is answered 200 with an empty body and no content
# type (live, 2026-12-27).
EOB_ASK_PATH = "/api/ClaimsV1/JSON/Member/OriginalViewLink/"
SETTLE_MS = 2000


def _eob_answer(response, claim: str):
    """The status of the page's own EOB question for this claim, or None for
    any other response."""
    try:
        parts = urlsplit(response.url)
        if parts.hostname not in ALLOWED_HOSTS or parts.path != EOB_ASK_PATH + claim:
            return None
        return int(response.status)
    except Exception:
        return None


def _show_list(page) -> None:
    """The Claims table, shown again if a claim's details are open. Only the
    address's fragment changes, which the page answers itself."""
    try:
        if (page.evaluate("() => location.hash") or "").startswith("#claim="):
            page.evaluate("() => { location.hash = 'claims'; }")
            page.wait_for_selector("#claimSearch table.resultsTable tr.claimRow", timeout=10000, state="visible")
    except Exception:
        pass


def open_claim(page, claim: str) -> dict:
    """Press the claim's number in the Claims table and wait for its details,
    and for the page to say whether it has an original EOB. Answers
    {eob, none, href}. Raises ClaimNotShown, SessionExpired or NoEOBAnswer,
    or a pressing.Stop when the list stopped."""
    if not CLAIM_RE.match(claim or ""):
        raise ClaimNotShown()
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise SessionExpired()
    _show_list(page)
    try:
        go_to_claims(page)
        read_claims(page)
    except ListStopped as stop:
        raise _page_stopped(stop) from stop
    css = "#claimSearch table.resultsTable tr.claimRow.resultsRow a.claimRow"
    link = page.locator(f"#claimSearch table.resultsTable tr.claimRow.resultsRow[data-claim-number='{claim}'] a.claimRow")
    try:
        if link.count() != 1:
            raise ClaimNotShown()
        words = (link.inner_text(timeout=3000) or "").strip()
    except ClaimNotShown:
        raise
    except Exception as e:
        log.info("claim number could not be read (%s)", type(e).__name__)
        raise ClaimNotShown()
    if words != claim or not is_safe_control(words):
        raise _page_stopped(ListNotRead("the guard refused a claim's number"))
    answers = []

    def heard(response):
        got = _eob_answer(response, claim)
        if got is not None:
            answers.append(got)

    page.on("response", heard)
    try:
        pressing.click(page, link, css=css, what="a claim's number in the Claims table",
                       words=_words(), step="open a claim")
        # The page's answer can arrive before its script redraws the EOB
        # boxes, and a box left from the claim opened before would then be
        # read as this one's. So the boxes are taken only when two reads in
        # a row agree after the answer came.
        state, waited, before = {}, 0, None
        while waited <= DETAILS_WAIT_MS:
            page.wait_for_timeout(500)
            waited += 500
            state = page.evaluate(_CLAIM_STATE_JS, claim)
            if state.get("password") or looks_signed_out(page):
                raise SessionExpired()
            ready = bool(state.get("head") and (state.get("eob") or state.get("none")) and answers)
            seen = (bool(state.get("eob")), bool(state.get("none")), state.get("href") or "")
            if ready and seen == before:
                break
            before = seen if ready else None
        if any(status != 200 for status in answers):
            raise NoEOBAnswer()
        if not state.get("head") or state.get("others"):
            raise ClaimNotShown()
        if not (state.get("eob") or state.get("none")) or not answers:
            raise NoEOBAnswer()
        if state.get("none"):
            # A sign-in that ended turns the page into the sign-in page a
            # moment after it draws Not Available. Not Available is believed
            # only when it still shows, for this claim, after that moment.
            page.wait_for_timeout(SETTLE_MS)
            again = page.evaluate(_CLAIM_STATE_JS, claim) or {}
            if looks_signed_out(page) or again.get("password"):
                raise SessionExpired()
            if not again.get("head") or again.get("others"):
                raise ClaimNotShown()
            if not (again.get("eob") or again.get("none")):
                raise NoEOBAnswer()
            state = again
    finally:
        try:
            page.remove_listener("response", heard)
        except Exception:
            pass
    return {"eob": bool(state.get("eob")) and not state.get("none"),
            "none": bool(state.get("none")), "href": state.get("href") or ""}


def _identity(claim: str, kind: str):
    from paperpull_core.identity import Identity
    return Identity(number=claim, kind=kind)


def save_details(page, claim: str, out_path) -> str:
    """Draw the open claim's details into a PDF at out_path. The drawing must
    carry the claim's number before it is kept (delivery.place)."""
    from paperpull_core import delivery, receipt_pdf
    html = page.evaluate(_DETAILS_HTML_JS, claim)
    if not html or ("Claim #" + claim) not in html:
        raise ClaimNotShown()
    doc = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Claim Details</title>"
           # Landscape, and tables held to the page's width: the claim lines
           # are eleven columns wide.
           "<style>@page{size:letter landscape;margin:0.4in}"
           "body{font-family:sans-serif;font-size:10pt}"
           "table{border-collapse:collapse;width:100%;table-layout:auto;margin:6px 0}"
           "td,th{border:1px solid #999;padding:3px 5px;text-align:left;vertical-align:top;"
           "overflow-wrap:anywhere;font-size:9pt}"
           # The member table's names (Member, Member ID, Date of Service, ...)
           # are td.label cells beside their values.
           "td.label,th{font-weight:bold}"
           "*{max-width:100%;box-sizing:border-box;float:none!important}"
           "</style></head>"
           f"<body>{html}</body></html>")
    try:
        data = receipt_pdf.inert_pdf_bytes(page, doc, base=URLS["home"])
    except Exception as e:
        log.info("claim details could not be drawn (%s)", type(e).__name__)
        return ""
    got = delivery.place(data, out_path, expect=_identity(claim, DETAILS))
    if got.outcome == delivery.WRONG:
        raise WrongDocument()
    return claim if got.ok else ""


def save_eob(page, claim: str, href: str, out_path) -> str:
    """Ask the document host for the claim's original EOB and keep it at
    out_path, only if it is a PDF that carries the claim's number. A
    redirect is never followed. A redirect, a 401 or 403, or a sign-in page
    where the PDF should be raises SessionExpired, which download_document
    weighs against the claims list read again."""
    from paperpull_core import delivery, intake
    if not is_eob_url(href):
        raise OffSite()
    try:
        resp = redirects.get(page.context.request, href, is_eob_url, hops=0, timeout=60000)
    except redirects.TooManyRedirects:
        raise SessionExpired()
    # The host answered every signed-in request with the PDF itself, so a
    # redirect, never followed, is refused as a sign-in that may have ended
    # and weighed against the claims list (download_document).
    if resp.status in redirects.REDIRECTS:
        raise SessionExpired()
    if resp.status in (401, 403):
        raise SessionExpired()
    ctype = (resp.headers.get("content-type") or "").lower()
    if resp.status != 200:
        log.info("eob answer had status %d", resp.status)
        return ""
    # Read through the document limit (intake.body), once.
    data = intake.body(resp)
    if "pdf" not in ctype:
        if re.search(rb"<input[^>]+type=['\"]?password", data[:200000], re.I):
            raise SessionExpired()
        raise NotAPDF()
    got = delivery.place(data, out_path, expect=_identity(claim, EOB))
    if got.outcome == delivery.WRONG:
        raise WrongDocument()
    if got.outcome == delivery.NOT_A_PDF:
        raise NotAPDF()
    return claim if got.ok else ""


def download_document(page, title, date, out_path, document_id="", **kwargs) -> str:
    """Save one document of a claim, its details or its original EOB by the
    title's prefix, and answer the claim number it was saved under, or ""
    when nothing was saved. Raises NotSaved, whose kind is the reason,
    SessionExpired, or a pressing.Stop."""
    claim = document_id
    if not CLAIM_RE.match(claim or "") or title not in (f"{DETAILS} {claim}", f"{EOB} {claim}"):
        raise ClaimNotShown()
    shown = open_claim(page, claim)
    try:
        if title.startswith(DETAILS):
            return save_details(page, claim, out_path)
        if shown["none"]:
            raise NoEOB()
        try:
            return save_eob(page, claim, shown["href"], out_path)
        except SessionExpired:
            # A refusal may be the sign-in ending or this one EOB. The claims
            # list is read again: a sign-in that ended shows there and stops
            # the run, and a list that does not answer stops it with the list
            # unread (ListStopped). One that still reads leaves this EOB
            # failed alone, so it never stops every later run at the same EOB.
            refused.list_again(lambda: _claims_again(page), SessionExpired, ListStopped)
            log.info("an eob was refused while the claims list still reads")
            raise EOBRefused()
    finally:
        _show_list(page)


def _claims_again(page) -> list:
    """The Claims table read again, after one EOB was refused. The tab is
    loaded again, so the portal answers again: going back to the table the
    page already holds would ask it nothing, and a sign-in that ended would
    not show. A tab that lands on a sign-in page, or off the site, has been
    signed out."""
    page.reload(wait_until="domcontentloaded", timeout=30000)
    try:
        page.wait_for_selector("#claimSearch table.resultsTable tr.claimRow, " + _MENU_CSS,
                               timeout=CLAIMS_WAIT_MS, state="attached")
    except Exception:
        pass
    if not is_safe_url(page.url or "") or looks_signed_out(page):
        raise SessionExpired()
    go_to_claims(page)
    return read_claims(page)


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
                      else "(not on www.connectedcarehealth.com)")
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
