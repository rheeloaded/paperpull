"""ALL www.rushmoreservicing.com selectors, addresses and page behavior live here.

When Rushmore changes its pages, repair this file only. The person signs in.
The app opens the Statements page's four tabs by their own addresses, chooses
each year in the page's own year menu, reads the rows, and presses one row's
View link for each document. What was seen of the pages is written down above
the statement list below.
"""
from __future__ import annotations

import logging
import re
import sys
from typing import List, NamedTuple, Optional
from urllib.parse import urlsplit

from paperpull_core import pressing, redirects, tabs
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE, control_labels
from paperpull_core.delivery import DocumentRequest
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.words import words_for as _words_for

log = logging.getLogger("rushmoreservicing_docs.site")

ALLOWED_HOSTS = ('www.rushmoreservicing.com',)
# Where the sign-in form is. Never one of the hosts a run reads or presses on.
SIGN_IN_HOST = "account.rushmoreservicing.com"

BASE = "https://www.rushmoreservicing.com"
URLS = {
    "home": BASE + "/",
    # The site's own front page. It sends a person who is not signed in on to
    # the sign-in page, which is on SIGN_IN_HOST.
    "login": BASE + "/",
}

class SessionExpired(RuntimeError):
    """Rushmore Servicing answered with a sign-in page instead of a document.
    The engine stops a run on it."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


# ---------------------------------------------------------------------------
# The only control a run presses is a row's View link, and every label it
# carries goes through is_safe_control first. The year menu is a plain select,
# set to a year and nothing else (_choose_year).
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving, paying a bill
    r"(transfer|\bwire\b|\bpay\b|\bpays\b|\bpaid\b|payment|autopay|auto\s*pay|\bbill\s*pay|"
    r"\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bpremiums?\b|\bdue\b|\bbalance\b|"
    r"\bredeem|\bclose\s+(?:[\w'-]+\s+){0,3}?accounts?\b|"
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
# match the blocklist. A row's link reads "View", with words for a screen
# reader after it that own_label takes off once they are checked. One more
# word that names a document is allowed and any other is refused.
SAFE_DOC_CONTROL_RE = re.compile(r"\AView(?:\s+(?:View|Statement|Document|PDF))?\Z", re.I)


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

# Lowercased address fragments of a sign-in page. The site sends a signed-out
# person to /signin and on to the sign-in host, which comes back through
# /sessions/.
LOGIN_URL_MARKERS = ["//" + SIGN_IN_HOST, "/sessions/", "/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/"]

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
    when it finds nothing. With the statements page itself on screen there
    is no prompt, and a letter's type is never read as one."""
    if has_statement_list(page):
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
    """Rushmore Servicing's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- the statement tabs and one document's PDF -----------------------------------
#
# Observed on one signed-in account with one loan (a recording, screenshots and
# two checks in the browser console that printed shapes only).
#
# The Statements page has four tabs, each a page with an address of its own.
# Each draws a heading, a year menu (select#selected-year, labelled Statement
# Period) and one table. The table's rows are not table rows. They are nested
# blocks inside a single cell, each with a date such as "Dec 3, 2021" and a
# View link. The Miscellaneous tab's rows carry a type between the two. On the
# Monthly tab the link also holds words only a screen reader reads, "Internal
# Monthly Statement , Dec 3, 2021, opens PDF in new window", so a row shows its
# date twice and the two are held to each other. The other tabs' hidden words
# were not seen, and a link without any is taken by its row alone.
# Choosing a year asks the provider for nothing, so the rows of every year
# come with the page. No Next page control was seen.
#
# The View link's own address is the page it is on. Pressing it runs the page's
# script, which posts to the site for a code and then opens
# /servicing/statements/statement?statement=<code> in a new tab, and that
# address answers with the PDF. So the link has to be pressed, and
# delivery.deliver takes what the new tab brings and closes it. The code is
# never read, kept or logged here.
#
# The Escrow page in the left menu lists the Escrow tab's statements again, so
# it is never opened.
#
# NOT observed, so each one stops the list rather than be guessed. A tab or a
# year with no documents, and a sign-in with several loans.

class Tab(NamedTuple):
    name: str      # what a run calls it
    path: str
    heading: str   # the heading the tab draws once it is the one showing
    title: str     # what its documents are titled, "" where each row says


STATEMENTS_PATH = "/servicing/statements"
MISC_PREFIX = "Miscellaneous - "
ESCROW_TITLE = "Escrow Statement"
TABS = (
    Tab("Monthly", STATEMENTS_PATH, "Monthly Statements", "Monthly Statement"),
    Tab("Tax", STATEMENTS_PATH + "/tax", "Tax (1098/1099) Statements", "Tax Form 1098/1099"),
    Tab("Escrow", STATEMENTS_PATH + "/escrow", "Escrow Statements", ESCROW_TITLE),
    Tab("Miscellaneous", STATEMENTS_PATH + "/misc", "Miscellaneous Documents", ""),
)
URLS["documents"] = BASE + STATEMENTS_PATH

LINK_SEL = "main table tbody a"
YEAR_SEL = "main select#selected-year"
_YEAR_RE = re.compile(r"\A20\d\d\Z")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATE_RE = re.compile(r"\A([A-Za-z]{3,9})\.? (\d{1,2}), (20\d\d)\Z")

# How long a tab, or a year in it, is given to show, in polls of a quarter
# second.
POLLS = 60


class ListStopped(Exception):
    """The list has a part this could not read, so what was read is not known
    to be all of it. Its words are this module's own, never the page's."""


class ListNotRead(ListStopped):
    """A tab would not open, or showed something this app does not know."""


class SeveralLoans(ListStopped):
    """The sign-in shows more than one loan. Telling their documents apart has
    not been observed, so the run stops rather than guess."""


def _words():
    """This app's own words for paperpull_core.words."""
    return _words_for("Rushmore Servicing", sys.modules[__name__])


def _path(page) -> str:
    try:
        url = page.url or ""
    except Exception:
        return ""
    return urlsplit(url).path.rstrip("/") if is_safe_url(url) else ""


def parse_date(text: str) -> Optional[str]:
    """'Dec 3, 2021' -> '2021-12-03', or None for anything else."""
    m = _DATE_RE.match(re.sub(r"\s+", " ", text or "").strip())
    if not m or m.group(1).lower()[:3] not in _MONTHS:
        return None
    day = int(m.group(2))
    if not 1 <= day <= 31:
        return None
    return "%s-%02d-%02d" % (m.group(3), _MONTHS.index(m.group(1).lower()[:3]) + 1, day)


# What a View link says to a screen reader, whatever kind of document it names.
_SPOKEN_RE = re.compile(
    r"\AView\s*(?P<kind>\S.{0,120}?)\s*,\s*(?P<date>[A-Za-z]{3,9}\.? \d{1,2}, 20\d\d)\s*,"
    r"\s*opens PDF in new window\Z", re.I)


def own_label(label: str, date: str) -> str:
    """The label with the words for a screen reader taken off, for the guard.

    Those words name the document, and a letter's type can hold any word, a
    payment's or an address's, that would refuse a control which says it. They
    come off only in the one form seen, saying the link opens a PDF, and only
    with the row's own date in them. Anything else is left whole for the guard
    to refuse."""
    text = re.sub(r"\s+", " ", label or "").strip()
    m = _SPOKEN_RE.match(text)
    return "View" if m and date and parse_date(m.group("date")) == date else text


# Reads the tab that is showing and changes nothing. A row is the smallest
# block around a link that holds a date outside the link's own words. `others` are the lines of a row that
# are neither its date nor its link.
_READ_TAB_JS = r"""(sel) => {
  const flat = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const lines = (el) => (el.innerText || '').split('\n').map(flat).filter(Boolean);
  const date = /\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}, 20\d\d\b/gi;
  const main = document.querySelector('main');
  const out = {tables: 0, dates: 0, rows: [], years: [], year: '', menus: 0,
               lines: main ? lines(main) : [], loans: 0};
  if (!main) return out;
  out.loans = [...main.querySelectorAll('a, button, h1, h2, h3, div, span, p')]
    .filter(e => !e.children.length && /^my loans$/i.test(flat(e.innerText))).length;
  const menus = document.querySelectorAll(sel.year);
  out.menus = menus.length;
  if (menus.length === 1) {
    out.years = [...menus[0].options].map(o => flat(o.text));
    const at = menus[0].selectedIndex;
    out.year = at < 0 ? '' : flat(menus[0].options[at].text);
  }
  const tables = main.querySelectorAll('table');
  out.tables = tables.length;
  if (tables.length !== 1) return out;
  const links = [...document.querySelectorAll(sel.link)];
  // The dates an element shows outside the words of the links in it.
  const shown = (el) => {
    let text = flat(el.innerText);
    for (const a of links) if (el.contains(a) && a.innerText) text = text.replace(flat(a.innerText), () => ' ');
    return text.match(date) || [];
  };
  for (const body of tables[0].tBodies) out.dates += shown(body).length;
  for (const a of links) {
    let row = a.parentElement;
    while (row !== tables[0] && !shown(row).length) row = row.parentElement;
    const label = flat(a.innerText);
    const found = row === tables[0] ? [] : shown(row);
    const own = lines(a);
    out.rows.push({label: label, dates: found, links: row.querySelectorAll('a, button').length,
                   here: new URL(a.href, location.href).href.split('#')[0] === location.href.split('#')[0],
                   others: lines(row).filter(l => !own.includes(l) && !found.includes(l))});
  }
  return out;
}"""


def _read(page) -> dict:
    try:
        return page.evaluate(_READ_TAB_JS, {"year": YEAR_SEL, "link": LINK_SEL}) or {}
    except Exception:
        # A page on its way to another, which has nothing to read yet.
        return {}


def _showing(got: dict, tab: Tab, year: str = "") -> bool:
    """Whether what was read is `tab`, finished, and of `year` when given. Its
    heading is drawn, and every row is dated in the year the menu says. A
    table still being drawn again holds the year before's rows."""
    if tab.heading not in (got.get("lines") or []) or not got.get("rows"):
        return False
    shown = got.get("year", "")
    if not _YEAR_RE.match(shown) or (year and shown != year):
        return False
    dates = [parse_date(d) for r in got["rows"] for d in r["dates"]]
    return bool(dates) and all((d or "").startswith(shown) for d in dates)


def _wait_for(page, tab: Tab, year: str = "") -> dict:
    """What the tab shows once it is finished, or the last thing it showed."""
    got: dict = {}
    for _ in range(POLLS):
        got = _read(page)
        if _path(page) == tab.path and _showing(got, tab, year):
            # Read once more, so a list still growing is not taken for whole.
            page.wait_for_timeout(250)
            again = _read(page)
            if again.get("rows") == got["rows"]:
                return again
        if looks_signed_out(page):
            break
        page.wait_for_timeout(250)
    return got


def _checked_rows(got: dict, tab: Tab) -> List[dict]:
    """The rows as {title, date, period, account, index}, or a stop for one
    this does not know. `index` is its link's place among the tab's links."""
    if got.get("loans"):
        raise SeveralLoans("more than one loan is listed")
    if got.get("tables") != 1:
        raise ListNotRead("the %s tab does not show one table" % tab.name)
    out = []
    for i, r in enumerate(got["rows"]):
        date = parse_date(r["dates"][0]) if len(r["dates"]) == 1 else None
        # Said in this module's own words, never the row's.
        wrong = ("it does not show one date" if not date
                 else "it holds more than one control" if r["links"] != 1
                 else "its link does not read View and its own date" if not is_safe_control(own_label(r["label"], date))
                 else "its link leads to another page" if not r["here"] else "")
        if wrong:
            raise ListNotRead("a row of the %s tab was not in the expected form (%s)" % (tab.name, wrong))
        title = tab.title
        if not title:
            kind = " ".join(r["others"]).strip()
            if not kind:
                raise ListNotRead("a row of the %s tab has no type" % tab.name)
            title = MISC_PREFIX + kind
        out.append({"title": title, "date": date, "period": date[:7], "account": "", "index": i})
    if got.get("dates") != len(out):
        # A dated row with no View link would otherwise be left out in silence.
        raise ListNotRead("the %s tab shows a date with no document" % tab.name)
    return out


def goto_tab(page, tab: Tab, again: bool = False) -> dict:
    """The tab opened by its own address, and what it shows."""
    if again or _path(page) != tab.path:
        page.goto(BASE + tab.path, wait_until="domcontentloaded", timeout=60000)
    return _wait_for(page, tab)


def goto_statements(page) -> None:
    """The Statements page, opened by its address in a tab the run works in
    (tabs.on_its_site)."""
    try:
        goto_tab(page, TABS[0])
    except Exception as e:
        log.info("the statements page would not open: %s", type(e).__name__)


def open_in_own_tab(page) -> None:
    """Take a tab this run opened to the Statements page, for Diagnose to look
    at. A tab of the person's is never moved, wherever it is."""
    if not is_safe_url(page.url or "") and tabs.is_own(page):
        goto_statements(page)


def _choose_year(page, tab: Tab, year: str) -> dict:
    """The tab showing `year`. The menu is one select, found by its id, and
    is only ever set to a year it offers."""
    if not _YEAR_RE.match(year or ""):
        raise ListNotRead("the year menu offers something that is not a year")
    menu = page.locator(YEAR_SEL)
    if menu.count() != 1:
        raise ListNotRead("the year menu was not found")
    labels = control_labels(menu.first)
    if any(FORBIDDEN_CONTROL_RE.search(label) for label in labels):
        raise ListNotRead("the year menu carries words it should not")
    menu.first.select_option(label=year, timeout=8000)
    got = _wait_for(page, tab, year)
    if not _showing(got, tab, year):
        raise ListNotRead("a year of the %s tab did not show" % tab.name)
    return got


def _tab_list(page, tab: Tab, keep=None) -> List[dict]:
    got = goto_tab(page, tab)
    if not _showing(got, tab):
        # Left on another page or half drawn. Opened once more, by address.
        got = goto_tab(page, tab, again=True)
    if looks_signed_out(page):
        raise ListNotRead("Rushmore Servicing shows a sign-in page")
    if not _showing(got, tab):
        raise ListNotRead("the %s tab shows no documents this app can read" % tab.name)
    years = got.get("years") or []
    if got.get("menus") != 1 or not all(_YEAR_RE.match(y) for y in years) or len(set(years)) != len(years):
        raise ListNotRead("the year menu of the %s tab could not be read" % tab.name)
    docs = []
    for year in sorted(years, reverse=True):
        if keep is not None and not keep(year):
            continue
        if got.get("year") != year:
            got = _choose_year(page, tab, year)
        docs.extend(_checked_rows(got, tab))
    return docs


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every document of the four tabs and every year each offers, as {title,
    date, period, account}. Fails closed. A tab that will not show, a row it
    cannot read or a second loan stops the run, and a tab with nothing on it
    is never taken for one with no documents."""
    if page is None or not is_safe_url(page.url or "") or looks_signed_out(page):
        raise ListNotRead("no signed-in Rushmore Servicing page is open")
    docs: List[dict] = []
    for tab in TABS:
        try:
            docs.extend(_tab_list(page, tab, keep))
        except ListStopped:
            raise
        except Exception as e:
            log.info("the %s tab stopped (%s)", tab.name, type(e).__name__)
            raise ListNotRead("the %s tab would not open" % tab.name) from e
    for d in docs:
        d.pop("index", None)
    return docs


def tab_of(title: str) -> Optional[Tab]:
    """The tab that lists documents of this title."""
    if (title or "").startswith(MISC_PREFIX):
        return TABS[-1]
    return next((t for t in TABS if t.title and t.title == title), None)


# The date a Monthly or Escrow statement's PDF prints for itself. A year of
# two digits was not seen and is not read.
_STATEMENT_DATE_RE = re.compile(
    r"statement\s+date\W{0,4}(?:(\d{1,2})/(\d{1,2})/(20\d\d)\b|([A-Za-z]{3,9}\.? \d{1,2}, 20\d\d)\b)", re.I)


def statement_date(text: str) -> Optional[str]:
    """The statement date a PDF's text gives, or None when it gives none."""
    m = _STATEMENT_DATE_RE.search(re.sub(r"\s+", " ", text or ""))
    if not m:
        return None
    if m.group(4):
        return parse_date(m.group(4))
    month, day = int(m.group(1)), int(m.group(2))
    return "%s-%02d-%02d" % (m.group(3), month, day) if 1 <= month <= 12 and 1 <= day <= 31 else None


def listed_date(printed: str, dates) -> Optional[str]:
    """Which of the listed dates a statement of this printed date is under.

    A row is dated when the statement was posted, some days after the date the
    PDF prints, 1 to 11 of them in the 28 seen, and the row's own date is on no
    PDF seen. So it is the first row on or after the printed date. Another
    row's date somewhere in the PDF says nothing. One statement mentioned the
    next row's date by chance."""
    return min((d for d in dates if d and d >= printed), default=None)


def _page_stopped(stop: ListStopped) -> pressing.Stop:
    """A stop of the list while a document was sought, as a stop of the run
    that leaves the list unread, so the panel offers a run that reads it
    first rather than Continue, which would meet the same page."""
    return pressing.Stop("find the document", "the document list stopped", [
        "The list stopped before this document was saved, since %s." % stop,
        "The run stops here rather than meet the same page for the next one."], list_unread=True)


def _press_link(page, link) -> bool:
    """Press a document's View link once, through pressing.click. False, with
    nothing pressed, when the page has turned the link off, so its document is
    left for the next run and the run goes on (pressing.TurnedOff). Anything
    over the link stops the run."""
    try:
        pressing.click(page, link, css=pressing.LINKS, what="a document's View link",
                       words=_words(), step="open a document")
    except pressing.TurnedOff:
        log.info("a document's link is turned off on the page, so nothing was pressed")
        return False
    return True


def document_request(page, title: str, date: str, occurrence: int = 0,
                     alike: int = 1) -> Optional[DocumentRequest]:
    """Everything up to the press, for the document of this title and date.

    Its tab is opened, its year chosen and its row found again. Then this
    stops and hands the press to delivery.deliver. `occurrence` is which of
    `alike` documents of one title and date it is, by the order the tab lists
    them. None, with nothing pressed, when the tab no longer lists that many."""
    tab = tab_of(title)
    if tab is None or not is_safe_url(page.url or ""):
        return None
    if looks_signed_out(page):
        raise SessionExpired()

    def find() -> Optional[dict]:
        rows = [r for r in _checked_rows(_read(page), tab) if (r["title"], r["date"]) == (title, date)]
        return rows[occurrence] if len(rows) == alike and occurrence < alike else None

    try:
        got = goto_tab(page, tab)
        if looks_signed_out(page):
            raise SessionExpired()
        if not _showing(got, tab):
            raise ListNotRead("the %s tab did not show" % tab.name)
        if got.get("year") != date[:4]:
            _choose_year(page, tab, date[:4])
        row = find()
    except ListStopped as stop:
        raise _page_stopped(stop) from stop
    if row is None:
        log.info("the document's row was not found again on its tab")
        return None
    link = page.locator(LINK_SEL).nth(row["index"])

    def press():
        # Read again at the press. A table drawn again since the row was
        # found can hold another document in the same place.
        labels = control_labels(link)
        if find() != row or not labels or not all(is_safe_control(own_label(label, date)) for label in labels):
            raise RuntimeError("the row no longer holds this document's link")
        if not _press_link(page, link):
            raise RuntimeError("the document's link is turned off on the page")

    return DocumentRequest(trigger=press, close_new_tabs=True)


def still_signed_in(page, title: str) -> bool:
    """Whether the document's tab still lists documents, asked once one did not
    arrive. A sign-in page there is an ended session. A tab that does not show
    says neither, so the run stops with the list unread."""
    tab = tab_of(title) or TABS[0]
    try:
        got = goto_tab(page, tab, again=True)
    except Exception as e:
        log.info("the %s tab would not open again (%s)", tab.name, type(e).__name__)
        got = {}
    if looks_signed_out(page):
        return False
    if not _showing(got, tab):
        raise _page_stopped(ListNotRead("the %s tab did not show again" % tab.name))
    return True


def has_statement_list(page) -> bool:
    """Whether the open tab is one of the four, on this site and not a sign-in
    page, with its documents showing. Reads the page and changes nothing."""
    try:
        if looks_signed_out(page):
            return False
        tab = next((t for t in TABS if t.path == _path(page)), None)
        return tab is not None and _showing(_read(page), tab)
    except Exception:
        return False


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
                      else "(not on www.rushmoreservicing.com)")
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
