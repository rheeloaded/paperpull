"""ALL www.express-scripts.com selectors, addresses and page behavior live here.

When Express Scripts changes its member site, repair this file only. The
person signs in. The run opens Claim History by its address on the site
(the page's own route, #/prescription-claims-history), and hears the claims
list as the page itself asks for it, ten claims a page. It presses two
kinds of control: a page number under the list, and a claim's own "View
claim details" link, which opens its details on the same tab. The details
the page is answered with are drawn into a PDF. Nothing is asked of any
host by this app: every answer it reads is one the page asked for itself,
so no sign-in token is ever handled. What was seen of the site is written
down above the claim list below.
"""
from __future__ import annotations

import html as _html
import json
import logging
import re
import sys
from datetime import date as _date
from typing import Callable, List, Optional
from urllib.parse import urlsplit

from paperpull_core import pressing, redirects
from paperpull_core.characters import whole_json
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.words import words_for as _words_for

log = logging.getLogger("expressscripts_docs.site")

ALLOWED_HOSTS = ('www.express-scripts.com',)
# The member site's pages ask this host, Express Scripts' own, for their
# data. The app only reads the answers the page itself was given. It never
# asks this host anything and never sends a tab there.
DATA_HOST = "p-esrx.digitaledge.express-scripts.com"
# The site's sign-in (Okta) lives here. A tab on it is signed out.
LOGIN_HOST = "prod.login.express-scripts.com"

BASE = "https://www.express-scripts.com"
APP_PATH = "/frontend/consumer/"
CLAIMS_ROUTE = "#/prescription-claims-history"
DETAILS_ROUTE = CLAIMS_ROUTE + "/claims-details"
URLS = {
    "home": BASE + "/",
    # login.bat opens the site's own front page, and the person presses its
    # own Sign in link, which leads to the sign-in host.
    "login": BASE + "/",
    "claims": BASE + APP_PATH + CLAIMS_ROUTE,
}

SUMMARY_PATH = "/pbs/v1/claims/summary"
DETAILS_PATH = "/pbs/v1/claims/details"
MEMBER_PATH = "/pbs/v1/claims/member-details"


class SessionExpired(RuntimeError):
    """Express Scripts showed its sign-in, or refused the page's own request
    for claims as a signed-out one. The engine stops a run on it."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


def is_data_answer(url: str, path: str) -> bool:
    """True only for an https answer from the data host at exactly `path`,
    no user or port of its own."""
    try:
        u = urlsplit(url or "")
    except ValueError:
        return False
    return (u.scheme == "https" and (u.hostname or "") == DATA_HOST and u.port is None
            and not u.username and not u.password and u.path == path)


def _words():
    """The app's own words, for saying what covered a control."""
    return _words_for("Express Scripts", sys.modules[__name__])


# ---------------------------------------------------------------------------
# What may be pressed. The run presses two kinds of control, a page number
# under the claims list and a claim's "View claim details" link, and only
# after their words pass is_safe_control.
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, paying a bill
    r"(transfer|\bwire\b|\bpay\b|\bpays\b|\bpaid\b|payment|autopay|auto\s*pay|\bbill\s*pay|"
    r"\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bpremiums?\b|\bdue\b|\bbalance\b|"
    r"\bredeem|\bclose\s+(?:[\w'-]+\s+){0,3}?accounts?\b|"
    r"\bapply\b|\bapplication|\bbuy\b|\bsell\b|\bswitch\b|\bcompare|\bshop\b|\bagents?\b|"
    # Ordering, refilling, requesting, signing and uploading, and how
    # documents arrive. A refill or a reorder places a pharmacy order.
    r"\border\b|\breorder|\brefill|\brenew|\bcart\b|\bcheckout|"
    r"\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bpaperless|\bgo\s+green|"
    r"\bmail\s+(me|it|my)|\bemail\s+(me|it|my)|\bduplicate|\breprint|\bdelivery\s+(preference|option)|"
    r"\badd\s+to\s+(wallet|apple|google)|\bwallet\b|\bapp\s+store|\bdownload\s+the\s+app|"
    # A question opens the site's assistant or a form, and Print or
    # "Download page" opens the browser's print dialog.
    r"\bquestion|\bappeal|\bid\s+card|\bprint\b|\bdownload\s+page\b|\bassistant\b|"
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

# The two kinds of control the run presses, each whole: a page number under
# the list, and the words a claim's link begins with. The link's label goes
# on to name the medication, which is never read into a guard or a log; the
# part before the comma is what is checked.
SAFE_DOC_CONTROL_RE = re.compile(r"\A(?:\d{1,3}|View claim details)\Z", re.I)
DETAILS_LINK_RE = re.compile(r"\A\s*View claim details\s*(?:,|\Z)", re.I)
# A claim id as the list answers it: digits only. Seventeen and eighteen
# were seen.
CLAIM_RE = re.compile(r"\A\d{8,24}\Z")
RX_RE = re.compile(r"\A\d{6,15}\Z")


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


def details_link_words(label: str) -> str:
    """The part of a claim link's label that is checked: the words before
    its first comma, "View claim details". '' for any other label."""
    label = re.sub(r"\s+", " ", label or "").strip()
    if not DETAILS_LINK_RE.match(label):
        return ""
    return label.split(",", 1)[0].strip()


# The phrases of a prompt, never a bare product or menu name, which an
# ordinary signed-in page can show too.
SECURITY_CHALLENGE_MARKERS = [
    "one-time code", "one time code", "one-time passcode", "enter the code",
    "verification code", "we sent a code", "are you a robot", "captcha", "access denied",
    "press & hold", "press and hold", "verify you are human", "verify you are a human",
    "your session has expired", "session timed out", "too many attempts",
]

# The site leaves a signed-out tab on /frontend/logout (seen live), so the
# signed-out page's address counts as signed out too.
LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/",
                     "/logout", "/logoff", "/signout", "/sign-out"]

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


def looks_signed_out(page) -> bool:
    """True where the page is on the sign-in host, a sign-in page by its
    address, shows a password field, or cannot say where it is."""
    try:
        url = (page.url or "").lower()
    except Exception:
        # A page that cannot say where it is is treated as signed out, the
        # safe answer.
        return True
    if not url:
        return True
    try:
        if (urlsplit(url).hostname or "") == LOGIN_HOST:
            return True
    except ValueError:
        return True
    if any(m in url.split("#", 1)[0] for m in LOGIN_URL_MARKERS):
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
    # A claim's details page shows the claim's own words, and a rejected
    # claim's can say "try again later", so only the title is read there.
    on_details = urlsplit(getattr(page, "url", "") or "").fragment.startswith(DETAILS_ROUTE[1:])
    try:
        body = "" if on_details else page.locator("body").inner_text(timeout=5000).lower()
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
    """Express Scripts's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


def on_member_site(page) -> bool:
    """Whether the tab is on the signed-in member site's pages, the ones
    under /frontend/consumer/. Reads nothing off the page."""
    try:
        return is_safe_url(page.url or "") and urlsplit(page.url or "").path == APP_PATH
    except Exception:
        return False


def has_claims_list(page) -> bool:
    """Whether the open tab, signed in, shows Claim History. Reads the
    address only and presses nothing."""
    try:
        return (on_member_site(page) and not looks_signed_out(page)
                and urlsplit(page.url or "").fragment == CLAIMS_ROUTE[1:])
    except Exception:
        return False


# -- the claim list -------------------------------------------------------------
#
# Observed on the signed-in site (masked structure surveys and a listener
# that printed only the shapes of answers, never their values, 2026-12-28).
# The member site is one page, /frontend/consumer/, drawn from Evernorth's
# "Leaf" web components, every part in a shadow root, with routes in the
# address's fragment. Claim History is #/prescription-claims-history. As it
# opens, the page asks the data host:
#   GET  /pbs/v1/claims/member-details -> {memberId, groupId, patients[...]}
#   POST /pbs/v1/claims/summary {..., limit: true, claimsOffset: "0",
#        medication: []} -> {totalClaims, pageNo, claims[10]}
# Each claim carries claimId (17 or 18 digits), dateOfService (MM/DD/YYYY),
# rxNumber (10 or 12 digits) and the medication, pharmacy and costs. A page
# number under the list (leaf-pagination, data-test-id paginator, with
# attributes currentpage and totalresults) asks again with claimsOffset 10,
# 20, ... Each row has one leaf-link "View claim details, <medication>". A
# date filter (leaf-radio-field-item 18-months, 12-, 6-, 3-months, custom)
# starts on 18 months, the longest of its fixed choices. Going back from a
# claim's details shows page 1 again. One person was on the account.

PAGE_SIZE = 10
ANSWER_WAIT_MS = 30000
FILTER_DEFAULT = "18-months"


class ListStopped(Exception):
    """The claim list has a part this could not read, so what was read is
    not known to be all of it. Its words are this module's own, never the
    page's."""


class ListNotRead(ListStopped):
    """The claims list did not answer, answered in a form this app does not
    know, or did not add up, so it is not known to be whole."""


class NotDefaultFilter(ListStopped):
    """Claim History is filtered to fewer months than its 18, a custom range
    or a medication, so the list is not all the site keeps."""


class SeveralPeople(ListStopped):
    """The account lists more than one person's claims. Not yet seen, so
    not yet read."""


class NotSaved(Exception):
    """One document was refused for a reason a person can act on, and the run
    goes on. Which reason is its kind, said in WHY_NOT_SAVED's words."""


class ClaimNotShown(NotSaved):
    """The claim was not on the list, or its details did not open."""


class WrongDocument(NotSaved):
    """The details the page was given are not this claim's."""


WHY_NOT_SAVED = {
    "ClaimNotShown": "The claim was not on Claim History, or its details did not open",
    "WrongDocument": "The details Express Scripts showed are not this claim's",
}
FAILURE_REASONS = {
    "ClaimNotShown": "the claim details did not open",
    "WrongDocument": "the details were not of this claim",
}

DETAILS = "Claim Details"


def _page_stopped(stop: ListStopped) -> pressing.Stop:
    """A stop of the list while a claim was sought, as a stop of the run that
    leaves the list unread, so the panel offers a run that reads it first
    rather than Continue, which would meet the same list."""
    return pressing.Stop("find the claim", "the claim list stopped", [
        "The claim list stopped before this claim was saved, since %s." % stop,
        "Nothing more was pressed, and the run stops here rather than meet the same page "
        "for the next claim."], list_unread=True)


def parse_service_date(text: str) -> str:
    """'03/07/2026' -> '2026-03-07'. '' for anything that is not one
    mm/dd/yyyy date that exists."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", (text or "").strip())
    if not m:
        return ""
    try:
        return _date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return ""


def _int(text) -> Optional[int]:
    s = str(text if text is not None else "").strip()
    return int(s) if re.fullmatch(r"\d{1,6}", s) else None


def _offset(answer: dict) -> Optional[int]:
    sent = answer.get("request")
    return _int(sent.get("claimsOffset")) if isinstance(sent, dict) else None


class Heard:
    """The answers the page itself is given from the data host at one path,
    in order, as {status, body, request}. Attach with `with`."""

    def __init__(self, page, path: str):
        self.page, self.path, self.answers = page, path, []

    def _on(self, response):
        try:
            if not is_data_answer(response.url, self.path):
                return
            req = response.request
            if req.method not in ("GET", "POST"):
                return
            try:
                body = whole_json(response.json()) if response.status == 200 else None
            except Exception:
                body = None
            try:
                sent = whole_json(json.loads(req.post_data or "null"))
            except Exception:
                sent = None
            self.answers.append({"status": int(response.status), "body": body, "request": sent})
        except Exception as e:
            log.info("an answer could not be read (%s)", type(e).__name__)

    def __enter__(self):
        self.page.on("response", self._on)
        return self

    def __exit__(self, *exc):
        try:
            self.page.remove_listener("response", self._on)
        except Exception:
            pass
        return False

    def wait(self, ok: Callable[[dict], bool], timeout_ms: Optional[int] = None) -> dict:
        """The first answer `ok` accepts, waiting for it. A signed-out answer
        (401 or 403) or a tab on the sign-in raises SessionExpired, and none
        in time raises ListNotRead."""
        timeout_ms = ANSWER_WAIT_MS if timeout_ms is None else timeout_ms
        waited, seen = 0, 0
        while True:
            for a in self.answers[seen:]:
                seen += 1
                if a["status"] in (401, 403):
                    raise SessionExpired()
                if a["status"] == 200 and isinstance(a["body"], dict) and ok(a):
                    return a
            if looks_signed_out(self.page):
                raise SessionExpired()
            if waited >= timeout_ms:
                raise ListNotRead("the site did not answer the page's request in time")
            self.page.wait_for_timeout(250)
            waited += 250


def read_summary(answer: dict, offset: int) -> dict:
    """One page of the claims list, as {total, claims}, from the page's own
    answer for the rows from `offset`. Fails closed on anything unexpected:
    a filter applied, a count that does not add up, a row it cannot read."""
    sent, body = answer.get("request"), answer.get("body") or {}
    if not isinstance(sent, dict) or _int(sent.get("claimsOffset")) != offset:
        raise ListNotRead("the claims list answered for another page")
    if sent.get("medication") not in ([], None):
        raise NotDefaultFilter("Claim History is searched for a medication")
    total = _int(body.get("totalClaims"))
    rows = body.get("claims")
    if total is None or not isinstance(rows, list):
        raise ListNotRead("the claims list was not in the expected form")
    expect = max(0, min(PAGE_SIZE, total - offset))
    if len(rows) != expect:
        raise ListNotRead("a page of the claims list held a different number of claims than it counts")
    claims = []
    for r in rows:
        if not isinstance(r, dict):
            raise ListNotRead("a claim row was not in the expected form")
        claim = str(r.get("claimId") or "")
        rx = str(r.get("rxNumber") or "")
        when = parse_service_date(str(r.get("dateOfService") or ""))
        if not CLAIM_RE.match(claim) or not RX_RE.match(rx) or not when:
            raise ListNotRead("a claim row was not in the expected form")
        person = str(r.get("personNumber") or "").strip()
        claims.append({"claim": claim, "rx": rx, "date": when, "person": person})
    check_rows_people(claims)
    return {"total": total, "claims": claims}


def check_rows_people(claims: list) -> None:
    """One person across the rows, by each row's own person number. The
    member answer the page asks for can be cached and not asked again, so
    the rows are what is always read. A row with no number says nothing."""
    if len({c.get("person") for c in claims if c.get("person")}) > 1:
        raise SeveralPeople("the account lists more than one person's claims")


_PAGER_JS = r"""() => {
  const find = (root, sel, acc) => { root.querySelectorAll(sel).forEach(e => acc.push(e));
    root.querySelectorAll('*').forEach(e => e.shadowRoot && find(e.shadowRoot, sel, acc)); return acc; };
  const pag = find(document, 'leaf-pagination[data-test-id="paginator"]', []);
  const radios = find(document, 'leaf-radio-field-item', []);
  const checked = radios.filter(r => r.hasAttribute('checked')).map(r => r.getAttribute('data-test-id') || '');
  const links = find(document, 'leaf-link', []).filter(l => /^\s*view claim details\s*(,|$)/i.test(
      (l.getAttribute('aria-label') || l.textContent || '')));
  return {pagers: pag.length, current: pag.length === 1 ? pag[0].getAttribute('currentpage') : null,
          total: pag.length === 1 ? pag[0].getAttribute('totalresults') : null,
          radios: radios.length, checked, links: links.length};
}"""


def _pager(page) -> dict:
    return page.evaluate(_PAGER_JS) or {}


def check_filter(state: dict) -> None:
    """Claim History must be on its 18 months, the longest fixed range. A
    filter that cannot be seen is not taken to be on it."""
    if not state.get("radios"):
        raise ListNotRead("the Claim History date filter was not shown")
    if state.get("checked") != [FILTER_DEFAULT]:
        raise NotDefaultFilter("Claim History is not on its 18 months")


def _settled(page, ok, timeout_ms: int = 5000) -> dict:
    """The page's pager state once ok(state) holds, read every 250 ms, or
    the last state read when it never does in time."""
    waited, state = 0, _pager(page)
    while not ok(state) and waited < timeout_ms:
        page.wait_for_timeout(250)
        waited += 250
        state = _pager(page)
    return state


def check_people(answers: list) -> None:
    """One person on the account, as the page's member answer says. Several
    have not been seen, so they are refused rather than guessed at."""
    for a in answers:
        body = a.get("body") or {}
        if a.get("status") == 200 and isinstance(body, dict):
            people = body.get("patients")
            if isinstance(people, list) and len(people) > 1:
                raise SeveralPeople("the account lists more than one person")


def go_to_claims(page) -> dict:
    """Open Claim History by its address on the site and answer its first
    page, {total, claims}. Opened afresh even when showing, so the page asks
    for its list again and it is heard. Raises ListStopped or
    SessionExpired."""
    if page is None or not is_safe_url(page.url or ""):
        raise ListNotRead("no Express Scripts page is open")
    if looks_signed_out(page):
        raise SessionExpired()
    if not on_member_site(page):
        raise ListNotRead("the open tab is not on the member site's pages")
    # A route of the page's own, set in the address's fragment. The
    # dashboard first when Claim History is showing, so the page draws it
    # again and asks for its list. Nothing is listened for until then, so
    # whatever the dashboard asks for is never taken for the list.
    if urlsplit(page.url or "").fragment.startswith(CLAIMS_ROUTE[1:]):
        page.evaluate("() => { location.hash = '#/'; }")
        page.wait_for_timeout(1500)
    with Heard(page, SUMMARY_PATH) as summary, Heard(page, MEMBER_PATH) as member:
        page.evaluate("(r) => { location.hash = r; }", CLAIMS_ROUTE)
        got = summary.wait(lambda a: _offset(a) == 0)
        first = read_summary(got, 0)
        page.wait_for_timeout(1000)
        if not has_claims_list(page):
            raise ListNotRead("Claim History did not stay open")
        check_people(member.answers)
    check_filter(_settled(page, lambda s: bool(s.get("radios"))))
    return first


def _press_page(page, number: int) -> None:
    """Press the page number `number` under the list, the only page control
    pressed. It must be one, shown, and say just that number."""
    css = 'leaf-pagination[data-test-id="paginator"] button'
    button = page.locator(css).filter(has_text=re.compile(r"^\s*%d\s*$" % number))
    try:
        if button.count() != 1:
            raise ListNotRead("the page number to press was not shown once")
        words = (button.inner_text(timeout=3000) or "").strip()
    except ListNotRead:
        raise
    except Exception as e:
        raise ListNotRead("a page number could not be read (%s)" % type(e).__name__)
    if words != str(number) or not is_safe_control(words):
        raise ListNotRead("the guard refused a page number")
    # The buttons sit inside the paginator's shadow root, where a selector
    # naming the paginator cannot reach, so the press check finds the
    # button as a plain button at the box Playwright gives for it.
    pressing.click(page, button, css="button", what="a page number under the claims list",
                   words=_words(), step="open the claims")


def _turn_to(page, number: int, total: int) -> dict:
    """Press page `number` and answer it as read_summary does."""
    offset = (number - 1) * PAGE_SIZE
    with Heard(page, SUMMARY_PATH) as summary:
        _press_page(page, number)
        answer = summary.wait(lambda a: _offset(a) == offset)
    got = read_summary(answer, offset)
    if got["total"] != total:
        raise ListNotRead("the claims list changed while it was read")
    _check_shown(page, number, len(got["claims"]))
    return got


def _check_shown(page, number: int, rows: int) -> None:
    """The list on screen is page `number` with its `rows` links, waited
    for, so a row is never picked from the page that was showing before."""
    state = _settled(page, lambda s: s.get("current") == str(number) and s.get("links") == rows)
    if state.get("current") != str(number) or state.get("links") != rows:
        raise ListNotRead("the list on screen is not the page that was answered")


def read_claims(page) -> List[dict]:
    """Every claim on Claim History, page by page, as {claim, rx, date,
    page, row}. Fails closed: a count that does not add up, a claim listed
    twice, another filter, or no claims at all stops the run."""
    first = go_to_claims(page)
    total = first["total"]
    if total == 0:
        # An empty Claim History has not been observed, so it cannot be
        # told apart from one that has not loaded.
        raise ListNotRead("Claim History shows no claims")
    if _int(_pager(page).get("total")) not in (None, total):
        raise ListNotRead("the list counts a different number of claims than it was answered")
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    claims, seen, got = [], set(), first
    for number in range(1, pages + 1):
        if number > 1:
            got = _turn_to(page, number, total)
        for row, c in enumerate(got["claims"]):
            if c["claim"] in seen:
                raise ListNotRead("a claim is listed twice")
            seen.add(c["claim"])
            claims.append(dict(c, page=number, row=row))
    check_rows_people(claims)
    if len(claims) != total:
        raise ListNotRead("the claims list did not add up")
    return claims


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """One document for every claim on Claim History, its details, as
    {title, date, period, account, document_id}. The id is the claim id.
    `keep` takes a year and says whether its claims are in scope."""
    docs = []
    for c in read_claims(page):
        if keep is not None and not keep(c["date"][:4]):
            continue
        docs.append({"title": f"{DETAILS} {c['claim']}", "date": c["date"],
                     "period": c["date"][:7], "account": "",
                     "document_id": c["claim"]})
    return docs


# -- one claim's details ------------------------------------------------------------
#
# Pressing a claim's "View claim details" opens #/prescription-claims-history/
# claims-details on the same tab, with no claim id in the address, and the
# page asks POST /pbs/v1/claims/details {id, dos, rxNumber, ...}. Its answer
# holds the claim's status and type, dates, medication, quantity and days
# supply, pharmacy and its address, prescriber, costs, and what went to the
# deductible and out-of-pocket. The site's own Print prints the whole page,
# menus and all, and the shadow roots cannot be copied whole, so the details
# are drawn from that answer instead, with nothing able to run
# (receipt_pdf.inert_pdf_bytes).

_MARK_LINK_JS = r"""(row) => {
  const find = (root, sel, acc) => { root.querySelectorAll(sel).forEach(e => acc.push(e));
    root.querySelectorAll('*').forEach(e => e.shadowRoot && find(e.shadowRoot, sel, acc)); return acc; };
  const links = find(document, 'leaf-link', []).filter(l => /^\s*view claim details\s*(,|$)/i.test(
      (l.getAttribute('aria-label') || l.textContent || '')));
  links.forEach(l => l.removeAttribute('data-paperpull-row'));
  if (row < 0 || row >= links.length) return {count: links.length, label: ''};
  links[row].setAttribute('data-paperpull-row', 'pick');
  return {count: links.length, label: (links[row].getAttribute('aria-label') || links[row].textContent || '')};
}"""


def _locate(page, wanted: str) -> tuple:
    """The row and listed claim on Claim History now, read from page 1
    forward, where going back from a claim's details always leaves the list,
    stopping on the page that shows it. ClaimNotShown when no page does."""
    got = go_to_claims(page)
    total = got["total"]
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    for number in range(1, pages + 1):
        if number > 1:
            got = _turn_to(page, number, total)
        for row, c in enumerate(got["claims"]):
            if c["claim"] == wanted:
                _check_shown(page, number, len(got["claims"]))
                return row, c
    raise ClaimNotShown()


def open_claim(page, claim: str) -> dict:
    """Find the claim on Claim History, press its "View claim details", and
    answer the details the page was given, proven to be this claim's: the
    page asked for this claim id, and the answer carries the row's Rx number
    and date of service. Raises ClaimNotShown, WrongDocument, SessionExpired
    or a pressing.Stop when the list stopped."""
    if not CLAIM_RE.match(claim or ""):
        raise ClaimNotShown()
    try:
        row, listed = _locate(page, claim)
    except ListStopped as stop:
        raise _page_stopped(stop) from stop
    picked = page.evaluate(_MARK_LINK_JS, row) or {}
    words = details_link_words(picked.get("label", ""))
    if not words or not is_safe_control(words):
        raise _page_stopped(ListNotRead("the guard refused a claim's link"))
    css = "leaf-link[data-paperpull-row='pick']"
    with Heard(page, DETAILS_PATH) as details:
        pressing.click(page, page.locator(css), css=css, what="a claim's View claim details link",
                       words=_words(), step="open a claim")
        try:
            got = details.wait(lambda a: isinstance(a.get("request"), dict)
                               and str(a["request"].get("id") or "") == claim)
        except ListNotRead:
            raise ClaimNotShown()
    body = got["body"]
    # The list gives one Rx number; the details carry the plan's, the mail
    # order's and the pharmacy's, and which of them the list gave has been
    # seen only for retail claims. Any of them, with the id asked for and
    # the date of service, proves the claim.
    rx_numbers = {str(body.get(k) or "") for k in ("rxNumber", "mailRxNumber", "pharmacyRxNumber")}
    if (listed["rx"] not in rx_numbers
            or parse_service_date(str(body.get("dateOfService") or "")) != listed["date"]):
        raise WrongDocument()
    return body


def _cell(v) -> str:
    return _html.escape(re.sub(r"\s+", " ", str(v if v is not None else "")).strip())


def _money(v, credit: bool = False) -> str:
    """An amount the way the claim page shows it, $1,234.56, and an amount
    taken off the cost (plan paid, discounts) in brackets, ($1,234.56).
    Text that is not a plain amount is kept as it came."""
    s = str(v if v is not None else "").strip().replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d{1,2})?", s):
        return s
    n = float(s)
    shown = "${:,.2f}".format(abs(n))
    return "(%s)" % shown if credit or n < 0 else shown


def _some(v) -> bool:
    """Whether an amount is there and not zero."""
    try:
        return float(str(v).replace(",", "")) != 0
    except (TypeError, ValueError):
        return False


def _joined(sep: str, *parts) -> str:
    return sep.join(str(p).strip() for p in parts if p is not None and str(p).strip())


def _record(v) -> dict:
    """A nested part of the answer, or nothing when it is not a record."""
    return v if isinstance(v, dict) else {}


def details_html(claim: str, d: dict) -> str:
    """The claim's details, from the page's answer, as a plain document. Only
    words this app writes and the answer's values, each escaped."""
    med, ph, pr, product = (_record(d.get(k)) for k in ("medication", "pharmacy", "prescriber", "product"))
    addr = _record(ph.get("address"))
    discount = product.get("discount")
    raw_notes = d.get("notes")
    if isinstance(raw_notes, str):
        raw_notes = [raw_notes]
    if not isinstance(raw_notes, list):
        raw_notes = []
    notes = [n.strip() for n in raw_notes if isinstance(n, str) and n.strip()]
    sections = [
        ("Claim details", [
            ("Claim ID", claim), ("Status", d.get("status")), ("Status details", d.get("statusDetails")),
            ("Claim type", d.get("type")), ("Date of service", d.get("dateOfService")),
            ("Date received", d.get("receivedDate"))]),
        ("Prescription details", [
            ("Medication", _joined(" ", med.get("name"), med.get("strength"), med.get("form"))),
            ("NDC", med.get("ndc")), ("Rx number", d.get("rxNumber")),
            ("Mail order Rx number", d.get("mailRxNumber")), ("Pharmacy Rx number", d.get("pharmacyRxNumber")),
            ("Quantity", d.get("quantityDispensed")), ("Days supply", d.get("daysSupply")),
            ("Date written", d.get("rxDateWritten")), ("Expires", d.get("expirationDate"))]),
        ("Pharmacy details", [
            ("Pharmacy", ph.get("pharmacyName")),
            ("Address", _joined(", ", addr.get("street"), addr.get("city"),
                                _joined(" ", addr.get("state"), addr.get("zipcode")))),
            ("Phone", addr.get("phoneNumber"))]),
        ("Prescriber details", [
            ("Prescriber", _joined(" ", pr.get("firstName"), pr.get("lastName"))),
            ("Phone", pr.get("phoneNumber"))]),
        ("Cost summary", [
            ("Total cost", _money(d.get("totalCost"))), ("Plan paid", _money(d.get("planPay"), credit=True)),
            ("Discounts", _money(discount, credit=True) if _some(discount) else ""),
            ("You paid", _money(d.get("memberCost"))),
            ("Plan discounts applied", product.get("name") if _some(discount) else ""),
            ("Deductible applied", _money(d.get("deductibleApplied"))),
            ("Out-of-pocket applied", _money(d.get("outofpocketApplied"))),
            ("Penalty", _money(d.get("penaltyTotal")))]),
        ("Notes", [("Note", n) for n in notes]),
    ]
    parts = [f"<h1>Express Scripts prescription claim</h1><p class='id'>Claim {_cell(claim)}</p>"]
    for head, rows in sections:
        shown = [(k, v) for k, v in rows if str(v if v is not None else "").strip()]
        if not shown:
            continue
        parts.append(f"<h2>{_cell(head)}</h2><table>")
        parts.extend(f"<tr><th>{_cell(k)}</th><td>{_cell(v)}</td></tr>" for k, v in shown)
        parts.append("</table>")
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Claim Details</title>"
            # Kept to one letter page for a claim with every section filled.
            "<style>@page{size:letter;margin:0.5in}"
            "body{font-family:sans-serif;font-size:9.5pt;line-height:1.25}"
            "h1{font-size:14pt;margin:0 0 2px}h2{font-size:11pt;margin:10px 0 3px}"
            ".id{margin:0 0 6px;color:#333}table{border-collapse:collapse;width:100%}"
            "th,td{border:1px solid #bbb;padding:2px 6px;text-align:left;vertical-align:top}"
            "th{width:32%;font-weight:bold;background:#f3f3f3}</style></head>"
            f"<body>{''.join(parts)}</body></html>")


def _identity(claim: str):
    from paperpull_core.identity import Identity
    return Identity(number=claim, kind=DETAILS)


def save_details(page, claim: str, details: dict, out_path) -> str:
    """Draw the claim's details into a PDF at out_path. The drawing must carry
    the claim's id before it is kept (delivery.place)."""
    from paperpull_core import delivery, receipt_pdf
    doc = details_html(claim, details)
    try:
        data = receipt_pdf.inert_pdf_bytes(page, doc, base=URLS["home"])
    except Exception as e:
        log.info("claim details could not be drawn (%s)", type(e).__name__)
        return ""
    got = delivery.place(data, out_path, expect=_identity(claim))
    if got.outcome == delivery.WRONG:
        raise WrongDocument()
    return claim if got.ok else ""


def download_document(page, title, date, out_path, document_id="", **kwargs) -> str:
    """Save one claim's details and answer the claim id it was saved under,
    or "" when nothing was saved. Raises NotSaved, whose kind is the reason,
    SessionExpired, or a pressing.Stop."""
    claim = document_id
    if not CLAIM_RE.match(claim or "") or title != f"{DETAILS} {claim}":
        raise ClaimNotShown()
    details = open_claim(page, claim)
    return save_details(page, claim, details, out_path)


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
                      else "(not on www.express-scripts.com)")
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
                # A claim's link names its medication after the comma.
                shown = details_link_words(text) or text
                controls.append({"role": role, "text": redact(shown)[:60],
                                 "safe": is_safe_control(shown)})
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
