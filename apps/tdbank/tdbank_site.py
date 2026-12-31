"""ALL TD Bank selectors, addresses and page behavior live here.

When TD Bank changes its pages, repair this file only. The person signs in to
online banking. The app reads checking and savings statements there, opens the
mortgage from the accounts page, and reads the mortgage site's four Statements
tabs by their own addresses. It presses an account's name, its Statements &
Notices tab, a document's own View control, and Continue where the bank asks
before the mortgage opens. What was seen of the pages is written down above
each part below.
"""
from __future__ import annotations

import logging
import re
import sys
from typing import List, NamedTuple, Optional
from urllib.parse import parse_qs, urlsplit

from paperpull_core import intake, pressing, redirects, tabs
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE, control_labels
from paperpull_core.delivery import DocumentRequest
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.words import words_for as _words_for

log = logging.getLogger("tdbank_docs.site")

BANK_HOST = "onlinebanking.tdbank.com"
MORTGAGE_HOST = "my.homeloanservicing.td.com"
ALLOWED_HOSTS = (BANK_HOST, MORTGAGE_HOST)

BASE = "https://" + BANK_HOST
MORTGAGE_BASE = "https://" + MORTGAGE_HOST
URLS = {
    "home": BASE + "/",
    # The person signs in to the bank. The mortgage site has no sign-in of its
    # own that was seen. The bank opens it in a new tab, already signed in.
    "login": BASE + "/",
}


class SessionExpired(RuntimeError):
    """TD Bank answered with a sign-in page instead of a document.
    The engine stops a run on it."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS, subdomains=False)


def on_bank(url: str) -> bool:
    """True only for an address on the bank's own site."""
    return _host_allows(url, (BANK_HOST,), subdomains=False)


def on_mortgage(url: str) -> bool:
    """True only for an address on the mortgage site."""
    return _host_allows(url, (MORTGAGE_HOST,), subdomains=False)


# ---------------------------------------------------------------------------
# A document is taken by its row's View control, and every label it carries goes
# through is_safe_control first. The year menus are plain selects, set to a year
# and nothing else.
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
# person to one of these. On TD Bank none was seen, so these are the ones sites
# commonly use, and the ones Rushmore Servicing's copy of the mortgage site has.
LOGIN_URL_MARKERS = ["/sessions/", "/login", "/logon", "/signin", "/sign-in", "/sign_in", "/identity/"]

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
    """TD Bank's sign-in page, opened in a tab this run opened itself. Never in
    a tab of the person's, which is left where they put it. True when the
    tab ended on the site."""
    return redirects.open_sign_in(page, URLS["login"], is_safe_url)


# -- opening the mortgage from the bank ------------------------------------------
#
# The mortgage site is signed in only by the bank opening it. The accounts page
# lists the mortgage as a row whose first words are MORTGAGE, and pressing that
# opens the mortgage site in a new tab, seen both straight away and after a
# dialog whose button reads "Continue to" and one word of four letters.

ACCOUNT_SEL = "ngp-accounts-table tbody td span[aria-label]"
_MORTGAGE_ROW_RE = re.compile(r"\AMORTGAGE\Z", re.I)
DIALOG_BUTTON_SEL = "[role=dialog] button"
_CONTINUE_RE = re.compile(r"\AContinue to [a-z]{4}\Z", re.I)

# How long the mortgage site is given to open, in polls of a quarter second.
OPEN_POLLS = 120


def _showing_controls(page, css: str, words) -> list:
    """The showing controls of `css` whose every label is `words`."""
    found = []
    every = page.locator(css)
    for i in range(min(every.count(), 200)):
        el = every.nth(i)
        labels = control_labels(el)
        if labels and all(words.match(label) for label in labels) and el.is_visible():
            found.append(el)
    return found


# The bank draws a screen of its own over the whole page while it loads, seen
# over the Statements & Notices tab on the first live run.
LOADING_MS = 30000


def _press_when_loaded(page, control, *, css: str, what: str, step: str, check) -> None:
    """Press a control of the bank's once, waiting for its loading screen to
    pass first. `check(control)` is asked again after each wait, before the
    press. Whatever stays over the control stops the run, never pressed."""
    pressing.click_when_clear(page, control, lambda: control, limit_ms=LOADING_MS, css=css,
                              what=what, words=_words(), step=step, check=check)


def _says(words):
    """A check that every label of a control is `words`."""
    def check(control) -> bool:
        labels = control_labels(control)
        return bool(labels) and all(words.match(label) for label in labels)
    return check


def _reached(context, before: dict):
    """A tab the bank opened that has come to the mortgage site's own pages,
    one that was not open before, or one the bank took to another address."""
    for tab in list(context.pages):
        try:
            url = tab.url or ""
            if on_mortgage(url) and urlsplit(url).path.startswith("/servicing") and before.get(tab) != url:
                return tab
        except Exception:
            continue
    return None


def open_mortgage(page) -> tuple:
    """Press the mortgage on the bank's accounts page and wait for the tab it
    opens. That tab and "", or None and why not, in this module's words. The
    row is pressed once and the dialog's button once, never again."""
    if not on_bank(page.url or "") or not goto_accounts(page):
        return None, "TD Bank's accounts page did not show"
    rows = _showing_controls(page, ACCOUNT_SEL, _MORTGAGE_ROW_RE)
    if not rows:
        return None, "TD Bank's accounts page lists no mortgage"
    if len(rows) > 1:
        return None, "TD Bank lists more than one mortgage, and telling them apart is not built yet"
    before = {tab: tab.url for tab in page.context.pages}
    _press_when_loaded(page, rows[0], css=ACCOUNT_SEL, what="your mortgage on the accounts page",
                       step="open the mortgage", check=_says(_MORTGAGE_ROW_RE))
    went_on = False
    for _ in range(OPEN_POLLS):
        tab = _reached(page.context, before)
        if tab is not None:
            tab.wait_for_load_state("domcontentloaded", timeout=60000)
            return tab, ""
        if not went_on and on_bank(page.url or ""):
            buttons = _showing_controls(page, DIALOG_BUTTON_SEL, _CONTINUE_RE)
            if len(buttons) == 1:
                went_on = True
                _press_when_loaded(page, buttons[0], css=DIALOG_BUTTON_SEL, what="the Continue button",
                                   step="open the mortgage", check=_says(_CONTINUE_RE))
        page.wait_for_timeout(250)
    return None, "the mortgage site did not open"


# -- checking and savings statements --------------------------------------------
#
# Observed on one sign-in with one checking account and a mortgage, in a
# recording and masked outlines of the pages.
#
# The bank is one page that draws itself again, with its place after the # in
# the address. The accounts page (#/accounts) lists each account as a row with
# its name and a letter with four digits. Pressing the name leads to the
# account's page, and its "Statements & Notices" tab holds a year menu, a Show
# menu that starts on Statements, and one table with a row for each, dated
# "December 9, 2021", typed "Statement - December", with a View control.
#
# For each year chosen the page asks its own address ending in
# /documents/statement for the list, whose statementIds are the year's
# statements. Only how many there are is read from that answer, to hold the
# rows to it, and it alone says that a year has none. View brings the PDF as an
# ordinary download with a name that says nothing.
#
# NOT observed, so not read. Notices, whose list was empty, and the bank's own
# tax forms, whose page showed none. A savings account was not seen either and is
# taken to be drawn as a checking account is.

ACCOUNTS_URL = BASE + "/#/accounts"
_DEPOSIT_RE = re.compile(r"\b(checking|savings|money market)\b", re.I)
_LAST_FOUR_RE = re.compile(r"\A[A-Za-z]\d{4}\Z")
_KIND_RE = re.compile(r"\AStatement - (?:January|February|March|April|May|June|July|August|September|"
                      r"October|November|December)\Z", re.I)
TAB_SEL = "[role=tab]"
_STATEMENTS_TAB_RE = re.compile(r"\AStatements & Notices\Z", re.I)
VIEW_SEL = "ngp-account-document table tbody td a[role=button]"
BANK_YEAR_SEL = "ngp-account-document-toolbar select"
_LIST_PATH_RE = re.compile(r"/documents/statement\Z")


class Account(NamedTuple):
    name: str     # as its row writes it, for finding the row again
    number: str   # its letter and last four digits, as the row writes them

    @property
    def title(self) -> str:
        """What its statements are titled, "Checking Statement" say."""
        return "%s Statement" % _DEPOSIT_RE.search(self.name).group(1).title()


BANK_TITLES = ("Checking Statement", "Savings Statement", "Money Market Statement")


def is_bank_title(title: str) -> bool:
    """Whether documents of this title are taken on the bank's own site."""
    return title in BANK_TITLES


_READ_ACCOUNTS_JS = r"""(sel) => {
  const flat = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const rows = new Map();
  for (const e of document.querySelectorAll(sel)) {
    const row = e.closest('tr');
    if (!row || !e.getClientRects().length) continue;
    if (!rows.has(row)) rows.set(row, []);
    rows.get(row).push(flat(e.innerText));
  }
  return [...rows.values()];
}"""


def _account_rows(page) -> List[list]:
    try:
        return page.evaluate(_READ_ACCOUNTS_JS, ACCOUNT_SEL) or []
    except Exception:
        return []


def goto_accounts(page) -> bool:
    """The bank's accounts page, opened by its address unless it is showing.
    False when it lists no account, as after the bank has signed out."""
    if not _account_rows(page):
        page.goto(ACCOUNTS_URL, wait_until="domcontentloaded", timeout=60000)
    seen = None
    for _ in range(POLLS):
        rows = _account_rows(page)
        if rows and rows == seen:
            return True
        seen = rows
        if looks_signed_out(page):
            return False
        page.wait_for_timeout(250)
    return False


def bank_accounts(page) -> tuple:
    """The checking and savings accounts of the accounts page, how many
    mortgages it lists, and how many accounts of other kinds."""
    if not on_bank(page.url or "") or not goto_accounts(page):
        raise ListNotRead("TD Bank's accounts page did not show, and TD Bank may have signed you out")
    ours, mortgages, others = [], 0, 0
    for row in _account_rows(page):
        name, number = (row + ["", ""])[:2]
        if _MORTGAGE_ROW_RE.match(name):
            mortgages += 1
        elif not _DEPOSIT_RE.search(name):
            others += 1
        elif len(row) != 2 or not _LAST_FOUR_RE.match(number):
            raise ListNotRead("an account's row was not in the expected form")
        else:
            ours.append(Account(name, number))
    if len({(a.title, a.number) for a in ours}) != len(ours):
        raise ListNotRead("two accounts show the same last digits")
    return ours, mortgages, others


class Answers:
    """How many statements the bank's own page was told each year has. Reads
    nothing else of an answer, and never its address beyond the year."""

    def __init__(self, page):
        self._page, self._heard = page, []

    def __enter__(self):
        self._page.on("response", self._hear)
        return self

    def __exit__(self, *exc):
        self._page.remove_listener("response", self._hear)

    def _hear(self, response) -> None:
        self._heard.append(response)

    def count(self, year: str) -> Optional[int]:
        """The last answer for `year`, or None when none was heard."""
        for answer in reversed(self._heard):
            try:
                parts = urlsplit(answer.url)
                if not on_bank(answer.url) or not _LIST_PATH_RE.search(parts.path) \
                        or parse_qs(parts.query).get("stmtYear") != [year] or answer.status != 200:
                    continue
                listed = intake.json_of(answer).get("statementIds")
                return len(listed) if isinstance(listed, list) else None
            except Exception:
                continue
        return None


_READ_BANK_JS = r"""(sel) => {
  const flat = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const chosen = (m) => m && m.selectedIndex >= 0 ? flat(m.options[m.selectedIndex].text) : '';
  const out = {rows: [], years: [], year: '', show: '', tables: 0, account: '', index: []};
  out.account = chosen(document.querySelector('ngp-account-overview-dropdown select'));
  const menus = [...document.querySelectorAll(sel.year)];
  const years = menus.findIndex(m => m.options.length && [...m.options].every(o => /^20\d\d$/.test(flat(o.text))));
  out.menu = years;
  if (years >= 0) { out.years = [...menus[years].options].map(o => flat(o.text)); out.year = chosen(menus[years]); }
  out.show = menus.filter((m, i) => i !== years).map(chosen).join('|');
  const tables = [...document.querySelectorAll('ngp-account-document table')].filter(t => t.getClientRects().length);
  out.tables = tables.length;
  const links = [...document.querySelectorAll(sel.view)];
  for (const t of tables) for (const r of t.rows) {
    if (r.querySelector('th')) continue;
    const mine = [...r.querySelectorAll('a, button, [role=button]')];
    out.rows.push({cells: [...r.cells].slice(0, 2).map(c => flat(c.innerText)), width: r.cells.length,
                   controls: mine.length, index: mine.length === 1 ? links.indexOf(mine[0]) : -1});
  }
  return out;
}"""


def _read_bank(page) -> dict:
    try:
        return page.evaluate(_READ_BANK_JS, {"year": BANK_YEAR_SEL, "view": VIEW_SEL}) or {}
    except Exception:
        return {}


def _bank_place(page) -> str:
    """The part of the address after the #, without the account's own id."""
    url = page.url or ""
    return re.sub(r"\A/accounts/[^/]+", "/accounts/*", urlsplit(url).fragment.split("?")[0]) if on_bank(url) else ""


def _is_accounts(got: dict, account: Account) -> bool:
    """Whether the page says it is this account's, by its last digits."""
    return got.get("account", "").endswith("(%s)" % account.number)


def _year_shown(got: dict, account: Account, year: str, count: Optional[int]) -> bool:
    """Whether the table is this account's and this year's, finished. With the
    bank's own count the rows are held to it. Without one, rows all of the
    year are taken, and no rows never are."""
    if not _is_accounts(got, account) or got.get("year") != year:
        return False
    rows = got.get("rows") or []
    if count is not None and len(rows) != count:
        return False
    if not rows:
        return count == 0
    return got.get("tables") == 1 and all((parse_date(r["cells"][0]) or "").startswith(year) for r in rows if r["cells"])


def _wait_for_year(page, account: Account, year: str, answers: Optional[Answers]) -> dict:
    """What the page shows of one year once it is finished. Raises when it
    does not come to show it."""
    for turn in range(POLLS):
        got = _read_bank(page)
        # An answer that never comes is waited for half of the time.
        count = answers.count(year) if answers else None
        if _year_shown(got, account, year, count) and (count is not None or answers is None or turn > POLLS // 2):
            page.wait_for_timeout(250)
            if _read_bank(page).get("rows") == got["rows"]:
                return got
        if looks_signed_out(page):
            break
        page.wait_for_timeout(250)
    raise ListNotRead("a year of an account's statements did not show whole")


def _press_one(page, css: str, words, what: str, index: Optional[int] = None) -> None:
    """Press the one showing control of `css` whose every label is `words`."""
    found = _showing_controls(page, css, words)
    if len(found) != 1:
        raise ListNotRead("%s was not found" % what)
    _press_when_loaded(page, found[0], css=css, what=what, step="open the statements", check=_says(words))


def _wait_for_place(page, place: str) -> None:
    for _ in range(POLLS):
        if _bank_place(page) == place:
            return
        if looks_signed_out(page):
            break
        page.wait_for_timeout(250)
    raise ListNotRead("an account's page did not open")


def open_statements(page, account: Account) -> None:
    """The account's Statements & Notices tab, from the accounts page. Presses
    the account's own name and that tab, which only lead to pages."""
    if not goto_accounts(page):
        raise ListNotRead("TD Bank's accounts page did not show, and TD Bank may have signed you out")
    at = [i for i, row in enumerate(_account_rows(page)) if tuple(row) == tuple(account)]
    rows = page.locator("ngp-accounts-table tbody tr").filter(has=page.locator("td span[aria-label]"))
    if len(at) != 1:
        raise ListNotRead("the account's row was not found again")
    name = rows.nth(at[0]).locator("td span[aria-label]").first

    def still_its_name(control) -> bool:
        return control_labels(control)[:1] == [account.name] and tuple(_account_rows(page)[at[0]]) == tuple(account)

    if not still_its_name(name):
        raise ListNotRead("the account's row was not found again")
    _press_when_loaded(page, name, css=ACCOUNT_SEL, what="an account's name",
                       step="open the statements", check=still_its_name)
    _wait_for_place(page, "/accounts/*/activity")
    for _ in range(POLLS):
        if _showing_controls(page, TAB_SEL, _STATEMENTS_TAB_RE):
            break
        page.wait_for_timeout(250)
    _press_one(page, TAB_SEL, _STATEMENTS_TAB_RE, "the Statements & Notices tab")
    _wait_for_place(page, "/accounts/*/statements")
    for _ in range(POLLS):
        got = _read_bank(page)
        if got.get("years") and _is_accounts(got, account):
            break
        page.wait_for_timeout(250)
    if not got.get("years") or not _is_accounts(got, account):
        raise ListNotRead("an account's statements did not show")
    if got["show"] != "Statements" or len(set(got["years"])) != len(got["years"]):
        raise ListNotRead("the menus of an account's statements were not in the expected form")


def _choose_bank_year(page, year: str) -> None:
    got = _read_bank(page)
    if got.get("year") == year:
        return
    if year not in (got.get("years") or []):
        raise ListNotRead("the year menu does not offer a year it did")
    page.locator(BANK_YEAR_SEL).nth(got["menu"]).select_option(label=year, timeout=8000)


def _bank_rows(got: dict, account: Account) -> List[dict]:
    """The rows as {title, date, period, account, index}, or a stop."""
    out = []
    for r in got["rows"]:
        date = parse_date(r["cells"][0]) if len(r["cells"]) == 2 else None
        wrong = ("it does not show a date" if not date
                 else "it is not named as a statement" if not _KIND_RE.match(r["cells"][1])
                 else "it does not hold one View control" if r["controls"] != 1 or r["index"] < 0 else "")
        if wrong:
            raise ListNotRead("a row of an account's statements was not in the expected form (%s)" % wrong)
        out.append({"title": account.title, "date": date, "period": date[:7],
                    "account": account.number, "index": r["index"]})
    return out


def _account_list(page, account: Account, keep=None) -> List[dict]:
    docs: List[dict] = []
    with Answers(page) as answers:
        open_statements(page, account)
        for year in sorted(_read_bank(page).get("years") or [], reverse=True):
            if keep is not None and not keep(year):
                continue
            _choose_bank_year(page, year)
            docs.extend(_bank_rows(_wait_for_year(page, account, year, answers), account))
    return docs


def collect_bank(page, accounts, keep=None) -> List[dict]:
    """Every statement of each account and every year it offers, as {title,
    date, period, account}. Fails closed."""
    docs: List[dict] = []
    for account in accounts:
        try:
            docs.extend(_account_list(page, account, keep))
        except ListStopped:
            raise
        except Exception as e:
            log.info("an account's statements stopped (%s)", type(e).__name__)
            raise ListNotRead("an account's statements would not open") from e
    for d in docs:
        d.pop("index", None)
    return docs


def bank_request(page, title: str, date: str, number: str, occurrence: int = 0,
                 alike: int = 1) -> Optional[DocumentRequest]:
    """Everything up to the press, for one statement of the account whose
    last digits are `number`. The press is handed to delivery.deliver. None,
    with nothing pressed, when the page no longer lists that many alike."""
    if not on_bank(page.url or ""):
        return None
    if looks_signed_out(page):
        raise SessionExpired()

    def here(account) -> bool:
        return _bank_place(page) == "/accounts/*/statements" and _is_accounts(_read_bank(page), account)

    # Its name is needed only to find its row, so the page it is on already
    # is used when that page says the same digits.
    account = Account(title, number)
    try:
        if not here(account):
            account = next((a for a in bank_accounts(page)[0] if (a.title, a.number) == (title, number)), None)
            if account is None:
                raise ListNotRead("the account is not on the accounts page")
            open_statements(page, account)
        _choose_bank_year(page, date[:4])

        def find() -> Optional[dict]:
            rows = [r for r in _bank_rows(_read_bank(page), account) if r["date"] == date]
            return rows[occurrence] if len(rows) == alike and occurrence < alike else None

        _wait_for_year(page, account, date[:4], None)
        row = find()
    except ListStopped as stop:
        if looks_signed_out(page):
            raise SessionExpired()
        raise _page_stopped(stop) from stop
    if row is None:
        log.info("the statement's row was not found again")
        return None
    control = page.locator(VIEW_SEL).nth(row["index"])

    def still_its_control(_=None) -> bool:
        labels = control_labels(control)
        return _is_accounts(_read_bank(page), account) and find() == row \
            and bool(labels) and all(is_safe_control(label) for label in labels)

    def press():
        if not still_its_control():
            raise RuntimeError("the row no longer holds this statement's control")
        if not _press_view(page, control, still_its_control):
            raise RuntimeError("the statement's control is turned off on the page")

    return DocumentRequest(trigger=press, close_new_tabs=True)


def _press_view(page, control, check=None) -> bool:
    """Press a statement's View control once. False, with nothing pressed,
    when the page has turned it off (pressing.TurnedOff)."""
    try:
        # Waits for the bank's loading screen, as _press_when_loaded does.
        pressing.click_when_clear(page, control, lambda: control, limit_ms=LOADING_MS, css=VIEW_SEL,
                                  what="a statement's View control", words=_words(),
                                  step="open a document", check=check)
    except pressing.TurnedOff:
        log.info("a statement's control is turned off on the page, so nothing was pressed")
        return False
    return True


def bank_still_signed_in(page) -> bool:
    """Asked once a statement did not arrive. The accounts page lists the
    accounts only while the bank is signed in."""
    try:
        return on_bank(page.url or "") and goto_accounts(page)
    except Exception as e:
        log.info("the accounts page would not open again (%s)", type(e).__name__)
        return False


# The period a bank statement prints for itself, "Statement Period: Nov 10
# 2021-Dec 09 2021" as TD Bank's statements are known to write it. Not checked
# against one here, so it only ever moves a file when it names another row.
_PERIOD_RE = re.compile(r"statement\s+period\W{0,4}[A-Za-z]{3,9}\.? \d{1,2},? 20\d\d\s*(?:-|\u2013|to|through)\s*"
                        r"([A-Za-z]{3,9})\.? (\d{1,2}),? (20\d\d)", re.I)


def period_end(text: str) -> Optional[str]:
    """The last day of the period a bank statement prints, or None."""
    m = _PERIOD_RE.search(re.sub(r"\s+", " ", text or ""))
    return parse_date("%s %s, %s" % m.groups()) if m else None


# -- the statement tabs and one document's PDF -----------------------------------
#
# TD Bank's mortgages are on a site of their own, MORTGAGE_HOST, which the bank
# opens in a new tab once the person has opened the mortgage and pressed
# Continue. Its Statements page is the one Rushmore Servicing's customers have,
# at the same addresses. What follows was observed there on one account with
# one loan. TD Bank's own site was read in a recording and a masked outline of
# the four tabs. It has the same addresses, year menu, rows and View links, and
# differs in these.
#
# Its headings write "Monthly statements" where the other writes "Monthly
# Statements", so headings are compared without regard to capitals.
#
# A tab with no documents draws its heading and one sentence, that from a date
# on "your new statements" will be "available" there, and a number to call,
# with no year menu and no table (_says_empty).
#
# The Monthly tab lists letters among the statements. Its rows show no type, so
# only the words for a screen reader tell them apart, "Internal Monthly
# Statement" for a statement and another name for a letter (_checked_rows).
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
# NOT observed, so never guessed. A tab or a year that shows neither rows nor
# that sentence, which leaves the list not whole, and a sign-in with several
# loans, which stops it.

class Tab(NamedTuple):
    name: str      # what a run calls it
    path: str
    heading: str   # the heading the tab draws once it is the one showing
    title: str     # what its documents are titled, "" where each row says


STATEMENTS_PATH = "/servicing/statements"
MISC_PREFIX = "Mortgage Letter - "
# What the Monthly tab lists beside its statements.
MONTHLY_LETTER_PREFIX = "Mortgage Monthly Tab - "
ESCROW_TITLE = "Mortgage Escrow Statement"
TABS = (
    Tab("Monthly", STATEMENTS_PATH, "Monthly statements", "Mortgage Statement"),
    Tab("Tax", STATEMENTS_PATH + "/tax", "Tax (1098/1099) statements", "Mortgage Tax Form 1098/1099"),
    Tab("Escrow", STATEMENTS_PATH + "/escrow", "Escrow statements", ESCROW_TITLE),
    Tab("Miscellaneous", STATEMENTS_PATH + "/misc", "Miscellaneous documents", ""),
)
URLS["documents"] = MORTGAGE_BASE + STATEMENTS_PATH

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
    to be all of it. last_stop() says why in this module's own words, never
    the page's."""

    def __init__(self, why: str = ""):
        super().__init__()
        _STOP["why"] = why


_STOP = {"why": ""}


def last_stop() -> str:
    """Why the list last stopped, or ""."""
    return _STOP["why"]


class ListNotRead(ListStopped):
    """A tab would not open, or showed something this app does not know."""


class SeveralLoans(ListStopped):
    """The sign-in shows more than one loan. Telling their documents apart has
    not been observed, so the run stops rather than guess."""


def _words():
    """This app's own words for paperpull_core.words."""
    return _words_for("TD Bank", sys.modules[__name__])


def _path(page) -> str:
    try:
        url = page.url or ""
    except Exception:
        return ""
    return urlsplit(url).path.rstrip("/") if on_mortgage(url) else ""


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
# block around a link that holds a date outside the link's own words. `others`
# are the lines of a row that are neither its date nor its link.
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


def spoken_kind(label: str, date: str) -> str:
    """The kind of document the words for a screen reader name, without the
    "Internal" the site puts first, or "" where the link has none."""
    m = _SPOKEN_RE.match(re.sub(r"\s+", " ", label or "").strip())
    if not m or not date or parse_date(m.group("date")) != date:
        return ""
    return re.sub(r"\AInternal\s+", "", m.group("kind"), flags=re.I).strip()


def _heading_drawn(got: dict, tab: Tab) -> bool:
    return tab.heading.casefold() in {line.casefold() for line in got.get("lines") or []}


def _showing(got: dict, tab: Tab, year: str = "") -> bool:
    """Whether what was read is `tab`, finished, and of `year` when given. Its
    heading is drawn, and every row is dated in the year the menu says. A
    table still being drawn again holds the year before's rows."""
    if not _heading_drawn(got, tab) or not got.get("rows"):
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
        if _path(page) == tab.path and (_showing(got, tab, year) or (not year and _says_empty(got, tab))):
            # Read once more, so a list still growing is not taken for whole.
            page.wait_for_timeout(250)
            again = _read(page)
            if again.get("rows") == got["rows"] and again.get("tables") == got["tables"]:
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
        elif tab is TABS[0]:
            kind = spoken_kind(r["label"], date)
            if kind and kind.casefold() != "monthly statement":
                title = MONTHLY_LETTER_PREFIX + kind
        out.append({"title": title, "date": date, "period": date[:7], "account": "", "index": i})
    if got.get("dates") != len(out):
        # A dated row with no View link would otherwise be left out in silence.
        raise ListNotRead("the %s tab shows a date with no document" % tab.name)
    return out


def goto_tab(page, tab: Tab, again: bool = False) -> dict:
    """The tab opened by its own address, and what it shows."""
    if again or _path(page) != tab.path:
        page.goto(MORTGAGE_BASE + tab.path, wait_until="domcontentloaded", timeout=60000)
    return _wait_for(page, tab)


def open_in_own_tab(page) -> None:
    """Take a tab this run opened to the bank's front page, for Diagnose to
    look at. A tab of the person's is never moved, wherever it is."""
    if not is_safe_url(page.url or "") and tabs.is_own(page):
        page.goto(URLS["home"], wait_until="domcontentloaded", timeout=60000)


def _choose_year(page, tab: Tab, year: str, empty_ok: bool = False) -> dict:
    """The tab showing `year`. The menu is one select, found by its id, and
    is only ever set to a year it offers. With `empty_ok` a year that shows no
    rows is handed back for the caller to name, rather than stopped on."""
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
    if not _showing(got, tab, year) and not (
            empty_ok and got.get("year") == year and _path(page) == tab.path and _nothing_shown(got, tab)):
        raise ListNotRead("a year of the %s tab did not show" % tab.name)
    return got


def _nothing_shown(got: dict, tab: Tab) -> bool:
    """Whether the tab drew its heading and neither a date nor a link under it.
    That may be a tab with no documents or one that failed to load them, and
    this cannot tell which."""
    return (_heading_drawn(got, tab) and not got.get("rows")
            and not got.get("dates") and got.get("tables", 0) <= 1 and not got.get("loans"))


_EMPTY_RE = re.compile(r"\byour new statements\b.{0,40}\bavailable\b", re.I)


def _says_empty(got: dict, tab: Tab) -> bool:
    """Whether the tab says itself that it has no documents yet, in the one
    sentence seen, with no year menu and no table beside it."""
    return (_nothing_shown(got, tab) and not got.get("menus") and not got.get("tables")
            and any(_EMPTY_RE.search(line) for line in got.get("lines") or []))


def _tab_list(page, tab: Tab, keep=None, unread: Optional[list] = None) -> List[dict]:
    """The rows of every year of one tab. A tab or a year that shows nothing
    is named in `unread` when that is given, and stops the list when not."""
    got = goto_tab(page, tab)
    if not _showing(got, tab) and not _nothing_shown(got, tab):
        # Left on another page or half drawn. Opened once more, by address.
        got = goto_tab(page, tab, again=True)
    if looks_signed_out(page):
        raise ListNotRead("the mortgage site shows a sign-in page")
    if _path(page) == tab.path and _says_empty(got, tab):
        return []
    bare = unread is not None and _path(page) == tab.path and _nothing_shown(got, tab)
    if not _showing(got, tab) and not bare:
        raise ListNotRead("the %s tab shows no documents this app can read" % tab.name)
    years = got.get("years") or []
    if bare and not years:
        unread.append("the %s tab shows no documents" % tab.name)
        return []
    if got.get("menus") != 1 or not all(_YEAR_RE.match(y) for y in years) or len(set(years)) != len(years):
        raise ListNotRead("the year menu of the %s tab could not be read" % tab.name)
    docs = []
    for year in sorted(years, reverse=True):
        if keep is not None and not keep(year):
            continue
        if got.get("year") != year:
            got = _choose_year(page, tab, year, empty_ok=unread is not None)
        if not got.get("rows"):
            unread.append("the %s tab shows no documents for %s" % (tab.name, year))
            continue
        docs.extend(_checked_rows(got, tab))
    return docs


def collect_documents(page, keep=None, config: Optional[dict] = None,
                      unread: Optional[list] = None) -> List[dict]:
    """Every document of the four tabs and every year each offers, as {title,
    date, period, account}. Fails closed. A tab that will not show, a row it
    cannot read or a second loan stops the run.

    What an empty tab says was not seen, so one that shows its heading and no
    rows is not taken for one with no documents. With `unread` given, it is
    named there and the other tabs are still read, and the caller never calls
    that list whole. Without it, or with nothing on any tab, the list stops."""
    if page is None or not on_mortgage(page.url or "") or looks_signed_out(page):
        raise ListNotRead("the mortgage site is not open and signed in")
    docs: List[dict] = []
    for tab in TABS:
        try:
            docs.extend(_tab_list(page, tab, keep, unread))
        except ListStopped:
            raise
        except Exception as e:
            log.info("the %s tab stopped (%s)", tab.name, type(e).__name__)
            raise ListNotRead("the %s tab would not open" % tab.name) from e
    if unread and not docs:
        raise ListNotRead("no tab shows a document this app can read")
    for d in docs:
        d.pop("index", None)
    return docs


def tab_of(title: str) -> Optional[Tab]:
    """The tab that lists documents of this title."""
    if (title or "").startswith(MISC_PREFIX):
        return TABS[-1]
    if (title or "").startswith(MONTHLY_LETTER_PREFIX):
        return TABS[0]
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
        "The list stopped before this document was saved, since %s." % last_stop(),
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
    if tab is None or not on_mortgage(page.url or ""):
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
        # The year the tab opens on may be an empty one, with this document
        # in another, which is chosen below.
        if not _showing(got, tab) and not (got.get("years") and _nothing_shown(got, tab)):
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
    if looks_signed_out(page) or not on_mortgage(page.url or ""):
        return False
    if not _showing(got, tab) and not (got.get("years") and _nothing_shown(got, tab)):
        raise _page_stopped(ListNotRead("the %s tab did not show again" % tab.name))
    return True


def mortgage_shows(page) -> bool:
    """Whether this tab is the mortgage site's and its first tab still shows
    what it lists. One signed out since does not."""
    if not on_mortgage(page.url or ""):
        return False
    try:
        got = goto_tab(page, TABS[0], again=not has_statement_list(page))
        return _path(page) == TABS[0].path and (_showing(got, TABS[0]) or _nothing_shown(got, TABS[0]))
    except Exception:
        return False


def has_accounts(page) -> bool:
    """Whether the open tab is the bank's accounts page, listing accounts."""
    try:
        return on_bank(page.url or "") and not looks_signed_out(page) and bool(_account_rows(page))
    except Exception:
        return False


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
                      else "(not on a TD Bank site this app reads)")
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
