"""ALL Santander Bank (United States) selectors, URLs and page behavior live here.

When Santander changes its online banking, repair this file only.

STATUS: built on 2026-12-15 from the account owner's description of the
signed-in pages, and run in full on that account the same day. Every mortgage
statement and tax form and every checking and savings statement listed was
saved, and a second run skipped them all. One account so far.

Two pages hold documents. A run opens each by its address (URLS) in the
signed-in tab, which the owner saw keeps the session.

THE MORTGAGE LIST (MORTGAGE)
  * /OnlineBanking/mortgages/statements/loans-tax-forms
  * One plain table headed STATUS, STATEMENT ID and STATEMENT DATE, with no
    account picker, date range or pages. A row reads "E-Statement" or "Tax
    Form", a number of digits and "Nov 30, 2026".
  * STATUS holds no text of its own. It is read by the label of what it holds.
  * The number is a link to "#", and pressing it begins the download.
  * The page fills the table from a GET to apiint.santanderbank.com,
    /santander-bank/internal-catalog/v1/mortgages/<id>/statements. This app
    does not ask it or listen to it.

THE BANK LIST (BANK), checking and savings
  * /OnlineBanking/statements-and-documents/statements, a table headed
    STATUS, DOCUMENTS, ACCOUNT, DATE SENT and ACTIONS. A row reads "DD
    Combined Statement status off", "DD Combined Statement" with "Document
    PDF" after it, "SIMPLY RIGHT CHECKING - *" and the account's last digits,
    and "12/01/2026".
  * ACTIONS holds two icons, one that downloads the PDF and one the TXT.
  * A filter stands at All. Twenty rows a page, and a small arrow at the
    bottom turns the page.
  * The icons are pdf-v2.svg and txt-v2.svg. While the page works it lays "In progress..."
    over everything, so a press waits for that to pass.
  * The PDF icon opens a new tab at an address on Santander's own hosts, and
    the browser's PDF viewer shows it there and does not hand the file back.
    So that tab's request is canceled as it leaves, and its address is asked
    for once from the statements page (_ask), whose answer is the PDF. Only
    the first request of a tab the browser says the statements tab opened is
    read at all (_NewTabs.asks).
    The tab it leaves is empty and Playwright never shows it, so it is
    closed by the browser's own name for it (_NewTabs). One left open stood
    in front once, and the next page took 48 seconds to show its list, until
    the owner closed that tab, so the statements tab is brought forward too.
  * Each icon and arrow is taken
    only when exactly one control names itself, by its words, its label or
    its icon's name (_READ_JS). Otherwise nothing is pressed.

THE SESSION belongs to the tab it was signed in with. A reload keeps it, and
the same address in a new tab of the same browser shows the sign-in page.

SAFETY (this is a BANK)
  Strictly READ-ONLY. Three controls are ever pressed. The link in a mortgage
  statement's own row whose whole text is that row's statement ID
  (is_statement_link), the PDF control in a bank statement's own row
  (is_pdf_control), and the bank list's own next and previous page arrows
  (is_page_turn). One that would submit a form is not pressed (_plain). The
  two pages are opened by address. Nothing here presses a menu, types,
  selects, submits or confirms.
"""
from __future__ import annotations

import base64
import logging
import re
import time
from datetime import datetime
from typing import List, Optional

from paperpull_core import intake, pressing, receipt_pdf, redirects, shared_folder
from paperpull_core.closing_tabs import close_tabs, close_target
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE, read_plain_press
from paperpull_core.dates import checked as _checked_date
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.words import words_for
from paperpull_core.urls import is_safe_url as _host_allows

log = logging.getLogger("santanderus_docs.site")

# Every host this app will read from. Anything else is refused.
ALLOWED_HOSTS = ("rolb.santanderbank.com", "apiint.santanderbank.com")

BASE = "https://rolb.santanderbank.com"
# Words a sign-in page's address commonly holds. Santander's own has not been
# written down, so the password field is the check that counts.
LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in"]
URLS = {
    "home": BASE + "/OnlineBanking/",
    "login": BASE + "/OnlineBanking/",
    "mortgage": BASE + "/OnlineBanking/mortgages/statements/loans-tax-forms",
    "bank": BASE + "/OnlineBanking/statements-and-documents/statements",
}


class ListStopped(RuntimeError):
    """The complete statements list could not be read safely. `reason` says
    which check failed, in this app's own lowercase words, for the failure
    file."""

    def __init__(self, said="", reason="the list stopped partway"):
        super().__init__(said)
        self.reason = reason


class NotReadWhole(ListStopped):
    """A part of the list that cannot be read, while the rest can. A listing
    keeps what it read, goes on and ends as not whole."""


class SessionExpired(ListStopped):
    """The bank shows its sign-in page."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a US bank and its mortgages. Never move money,
# never pay, never order or change anything.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving
    r"(transfer\b|\bwire\b|\bzelle\b|\bpay\b|\bpayments?\b|\bpayee|\bpay-?off\b|"
    r"\bauto-?pay\b|\bbill\s*pay|\bdeposit|\bwithdraw|\bsend\b|\bprincipal\b|"
    r"\bstop\s+payment|\bbuy\b|\bsell\b|\btrade\b|"
    # Loans, cards and accounts
    r"\bapply\b|\brefinanc|\bmodif|\bborrow|\boverdraft|"
    r"credit\s+(line|limit|increase)|\bcash\s+advance|\bbalance\s+transfer|\bredeem|"
    r"\bopen\s+(an?\s+|new\s+|another\s+)?(account|card|loan)|"
    r"\bclose\s+(my\s+|the\s+|this\s+|an?\s+)?(account|card|loan)|"
    r"\block\b|\bunlock|\bfreez|\breplac|\bactivat|\bdisput|"
    # Requesting, signing, enrolling and settings. Word boundaries on both
    # sides of the verb stems, so "Credit" is not refused by "edit".
    r"\brequest|\border\b|\bupload|\bsign\b|\be-?sign|\bpaper(less)?\b|\bturn\s+(on|off)\b|"
    r"\benrol|\bunenrol|\bmanage\b|\bpreferences?\b|"
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
    r"\badd(s|ed|ing)?\b|\bdelet|\bremov(e|es|ed|ing|al)\b|\bcancel|"
    r"\bsubmit|\bconfirm\b|\baccept\b|\bagree\b|"
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off)",
    re.I)

# What a document's own STATUS may read. It must match this AND not match the
# blocklist, or the row is left for the person.
SAFE_DOC_CONTROL_RE = re.compile(
    r"(\be?-?statements?\b|\btax\b|\b1098\b|\b1099(-\w+)?\b|\bescrow\s+analysis\b|"
    r"\bdownload\b|\bpdf\b)", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# A statement's ID as its link reads, digits and nothing else.
STATEMENT_ID_RE = re.compile(r"[0-9]{4,20}")


def is_statement_link(label, statement_id: str) -> bool:
    """Whether `label` is the link of exactly this statement, its ID and
    nothing else. A bare number says nothing of what it does, so the guard's
    word lists cannot pass it. Its row does, and its row's STATUS is asked
    of is_safe_control beside this."""
    text = " ".join(str(label or "").split())
    return bool(STATEMENT_ID_RE.fullmatch(text)) and text == statement_id


def is_pdf_control(marks: str) -> bool:
    """Whether a control of a bank statement's own row is its PDF and not its
    TXT, by its words, its label or its icon's name."""
    marks = " ".join(str(marks or "").split())
    return bool(re.search(r"pdf", marks, re.I)) and not re.search(
        r"\btxt\b|text[ -]?(file|version|format)", marks, re.I) and not (
        FORBIDDEN_CONTROL_RE.search(marks))


def is_page_turn(marks: str, way: str) -> bool:
    """Whether a control beside the list turns its page `way`, "next" or
    "prev", by its words, its label or its icon's name."""
    marks = " ".join(str(marks or "").split())
    word = {"next": r"next|right|forward|[>›→]", "prev": r"prev(ious)?|left|back|[<‹←]"}[way]
    return bool(re.search(r"(?<![a-z])(%s)(?![a-z])" % word, marks, re.I)) and not re.search(
        r"(?<![a-z])(first|last|double|month|year)(?![a-z])|>>|<<|[»«]", marks, re.I) and not (
        FORBIDDEN_CONTROL_RE.search(marks))


# The phrases of a prompt, never a bare product or menu name, which an
# ordinary signed-in page can show too.
SECURITY_CHALLENGE_MARKERS = [
    "one-time code", "one time code", "one-time passcode", "enter the code",
    "verification code", "we sent a code", "are you a robot", "captcha",
    "access denied", "your session has expired", "session timed out",
    "you have been logged out",
]
RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


def looks_signed_out(page) -> bool:
    """True where the tab is on another site, shows a password field, or
    cannot say where it is. The sign-in page's own address is not known, so
    false never means signed in. Only the statements table does."""
    try:
        url = (page.url or "").lower()
    except Exception:
        return True
    if not is_safe_url(url):
        return True
    if any(marker in url.split("?", 1)[0] for marker in LOGIN_URL_MARKERS):
        return True
    try:
        return page.locator(PASSWORD_FIELD).count() > 0
    except Exception:
        return True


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
    """Santander Bank's sign-in page, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception:
        log.info("Could not load the sign-in page")
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


# ---------------------------------------------------------------------------
# The statements table
# ---------------------------------------------------------------------------
MORTGAGE, BANK = "mortgage", "bank"
# The account each list's documents are filed under. A combined statement
# holds checking and savings in one PDF, so the bank list has one.
FILED_UNDER = {MORTGAGE: "Mortgage", BANK: "Checking and Savings"}
PAGE_SIZE = 20
# How long the page's own "In progress..." may stay over what is to be pressed.
LOADING_MS = 45000
MAX_PAGES = 60

TABLE = "table, [role=table], [role=grid]"
ROW = "tr, [role=row]"
CELL = "td, th, [role=cell], [role=gridcell], [role=columnheader], [role=rowheader]"
CONTROL = "a, button, [role=link], [role=button]"
# An icon can be pressed without a link or a button around it.
ICON = CONTROL + ", input[type=image], [onclick], img, svg, i, mat-icon"

# Playwright counts inside shadow roots and _READ_JS does not, so a control
# it found by its place is asked for outside them.
LIGHT = "css:light="

# Reads the statements table and presses nothing. A table counts by its
# headings, STATEMENT ID and STATEMENT DATE or DOCUMENTS, ACCOUNT and DATE
# SENT, never by a class name, since none has been seen. Each row keeps its place among the table's rows.
_READ_JS = r"""(sel) => {
  const words = e => (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim();
  // What a cell says when it holds no text of its own, an icon's label, the
  // text a style draws, or the text inside a component's shadow root.
  const inside = e => [e, ...(e.shadowRoot ? [...e.shadowRoot.children] : []), ...e.children]
    .flatMap((x, i) => i ? inside(x) : [x]);
  const drawn = (e, which) => {
    const c = getComputedStyle(e, which).content || '';
    return /^".*"$/.test(c) ? c.slice(1, -1) : '';
  };
  const label = cell => {
    const text = (cell.innerText || '').replace(/\s+/g, ' ').trim();
    // An icon font's glyph is text too, and says nothing a person reads.
    if (/[a-z0-9<>‹›«»←→]/i.test(text)) return text;
    const found = [];
    for (const e of inside(cell)) {
      if (/^(style|script)$/i.test(e.localName)) continue;
      const own = [...e.childNodes, ...(e.shadowRoot ? e.shadowRoot.childNodes : [])]
        .filter(n => n.nodeType === 3).map(n => n.data).join(' ');
      for (const said of [own, e.getAttribute('alt'), e.getAttribute('aria-label'),
                          e.getAttribute('title'), drawn(e, '::before'), drawn(e, '::after')]) {
        const t = (said || '').replace(/\s+/g, ' ').trim();
        if (/[a-z0-9]/i.test(t) && !found.includes(t)) found.push(t);
      }
    }
    return found.join(' ');
  };
  // The kinds of element a cell holds and the names of their attributes,
  // never a value, for a cell that still says nothing.
  const build = cell => inside(cell).slice(1, 9).map(e =>
    [e.localName, ...e.getAttributeNames()].join(' ') + (e.shadowRoot ? ' +shadow' : ''));
  // All a control says of itself, its words and labels, and the names an icon
  // goes by, its classes, its file and its symbol.
  const named = e => inside(e).slice(0, 8).map(x => [
      x.getAttribute('class'), x.getAttribute('data-icon'), x.getAttribute('name'),
      (x.getAttribute('src') || x.getAttribute('href') || x.getAttribute('xlink:href') || '')
        .replace(/^data:.*/, '').split(/[?]/)[0].split(/[\/#]/).pop(),
    ].filter(Boolean).join(' ')).join(' ');
  const marks = e => {
    const own = [e.getAttribute('aria-label'), e.getAttribute('title'), label(e)]
      .filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
    return {said: own, named: named(e).replace(/\s+/g, ' ').trim()};
  };
  const outermost = list => list.filter(e => !list.some(o => o !== e && o.contains(e)));
  const shown = e => e.getClientRects().length > 0 &&
    getComputedStyle(e).visibility !== 'hidden';
  const off = e => e.closest(':disabled, [aria-disabled=true], [class*=disabled i]') !== null;
  const cellsOf = r => [...r.querySelectorAll(sel.cell)].filter(c => c.closest(sel.row) === r);
  const out = {tables: [], more: false, turns: [], filtered: false, picker: false, count: null};
  // The elements read, for a press of exactly one of them (_hold).
  const kept = {rows: {}, turns: []};
  const all = [...document.querySelectorAll(sel.table)];
  for (let t = 0; t < all.length; t++) {
    const table = all[t];
    if (!shown(table)) continue;
    const rows = [...table.querySelectorAll(sel.row)].filter(r => r.closest(sel.table) === table);
    const heads = rows.findIndex(r => {
      const w = cellsOf(r).map(words);
      return w.some(x => /^statement id\b/i.test(x)) && w.some(x => /^statement date\b/i.test(x));
    });
    const bank = heads >= 0 ? -1 : rows.findIndex(r => {
      const w = cellsOf(r).map(words);
      return [/^documents?\b/i, /^account\b/i, /^date sent\b/i].every(h => w.some(x => h.test(x)));
    });
    if (bank >= 0) {
      const names = cellsOf(rows[bank]).map(words);
      const at = h => names.findIndex(x => h.test(x));
      const title = at(/^documents?\b/i), account = at(/^account\b/i), date = at(/^date sent\b/i);
      const list = [];
      for (let i = bank + 1; i < rows.length; i++) {
        if (!shown(rows[i])) continue;
        const cells = cellsOf(rows[i]);
        const say = k => cells[k] ? words(cells[k]) : '';
        // Every control of the row's other cells, by its place among the
        // row's own, ACTIONS being the last whatever its heading says.
        const all = [...rows[i].querySelectorAll(sel.icon)];
        const free = outermost(all.filter(e => shown(e) && !off(e) &&
          cells.slice(Math.max(title, account, date) + 1).some(c => c.contains(e))));
        list.push({place: i, cells: cells.length, title: say(title), account: say(account),
                   date: say(date),
                   actions: free.map((e, n) => ({nth: n, tag: e.localName, ...marks(e)}))});
        // The row itself, with the text of the cells that say which statement
        // it is, as textContent, which reads alike once a row has left the page.
        const at = [title, account, date];
        kept.rows[i] = {row: rows[i], cell: sel.cell, kind: sel.row, at: at, icons: free,
                        said: at.map(k => cells[k] ? cells[k].textContent : null)};
      }
      out.tables.push({kind: 'bank', place: t, columns: names.length, has_status: true, rows: list});
      // What stands below the table or in a pager, for the page arrows.
      const foot = table.getBoundingClientRect().bottom;
      const everything = [...document.querySelectorAll(sel.icon)];
      // A form that does not hold the table has a Next of its own.
      const foreign = e => { const f = e.form || e.closest('form'); return !!f && !f.contains(table); };
      kept.turns = outermost(everything.filter(e => {
        if (!shown(e) || table.contains(e)) return false;
        const y = e.getBoundingClientRect().top;
        const where = e.getAttribute('href');
        return y >= foot - 2 && (where === null || /^(#|javascript:|$)/.test(where)) &&
          (y <= foot + 250 || e.closest('[class*=pagin i], [class*=pager i], nav[aria-label*=pag i]'));
      }));
      out.turns = kept.turns.map((e, n) => ({at: n, tag: e.localName, off: off(e),
                                             foreign: foreign(e), ...marks(e)}));
      // "21 - 40 of 60", only where it counts the rows this table shows.
      for (const m of words(document.body).matchAll(/\b(\d+)\s*(?:to|-|–)\s*(\d+)\s+of\s+(\d+)\b/gi))
        if (!out.count && +m[1] > 0 && +m[2] <= +m[3] && +m[2] - +m[1] + 1 === list.length)
          out.count = {first: +m[1], last: +m[2], total: +m[3]};
      out.filtered = [...document.querySelectorAll('select')].some(e => shown(e) &&
        [...e.options].some(o => /^\s*all\b/i.test(o.text)) &&
        e.selectedOptions.length && !/^\s*all\b/i.test(e.selectedOptions[0].text));
      continue;
    }
    if (heads < 0) continue;
    const names = cellsOf(rows[heads]).map(words);
    const at = {status: names.findIndex(x => /^status\b/i.test(x)),
                id: names.findIndex(x => /^statement id\b/i.test(x)),
                date: names.findIndex(x => /^statement date\b/i.test(x))};
    const list = [];
    for (let i = heads + 1; i < rows.length; i++) {
      if (!shown(rows[i])) continue;
      const cells = cellsOf(rows[i]);
      const say = k => k >= 0 && cells[k] ? words(cells[k]) : '';
      const id = say(at.id);
      const links = [...rows[i].querySelectorAll(sel.control)].filter(shown)
        .filter(e => words(e) === id);
      list.push({place: i, cells: cells.length, status: at.status >= 0 && cells[at.status] ? label(cells[at.status]) : '',
                 built: at.status >= 0 && cells[at.status] && !label(cells[at.status])
                   ? build(cells[at.status]) : [], id: id,
                 date: say(at.date), links: links.length});
    }
    out.tables.push({kind: 'mortgage', place: t, columns: names.length, has_status: at.status >= 0, rows: list});
  }
  // Anything that says the table is not the whole list. A control inside a
  // table belongs to it, a statement's own ID say.
  const free = [...document.querySelectorAll(sel.control)]
    .filter(e => shown(e) && !off(e) && !e.closest(sel.row));
  const MORE = /^\s*(show|load|view|see)\s+(more|older|all|previous)(\s+(statements?|documents?|results?|rows))?\s*(\(\s*\d+\s*\))?\s*$|^\s*(older|previous|more)\s+(statements?|documents?)\s*$/i;
  const STEP = /^\s*(next|previous|prev|last|first|[0-9]+|[›»‹«<>]+)(\s+page)?\s*$/i;
  const PAGER = '[class*=pagination i], [class*=paginator i], [class*=pager i], nav[aria-label*=pag i]';
  const name = e => words(e) || e.getAttribute('aria-label') || '';
  if (free.some(e => MORE.test(name(e)))) out.more = true;
  if (free.some(e => e.closest(PAGER) && STEP.test(name(e)) &&
                     !(/^\s*1(\s+page)?\s*$/.test(name(e)))))
    out.more = true;
  // A control that chooses which loan the mortgage list shows, outside the
  // page's own header and menus. A dropdown of page sizes is not one, nor is
  // one that stands at All.
  const LOAN = /\b(loans?|mortgages?|accounts?|property)\b|[*x.•#-]\s*\d{3,}\s*$/i;
  out.picker = [...document.querySelectorAll(
      'select, [role=combobox], [aria-haspopup=listbox], [role=tab]')].some(e => {
    if (!shown(e) || e.closest(sel.row) || e.closest('header, nav, footer, [role=banner], ' +
        '[role=navigation], [role=contentinfo]')) return false;
    if (e.localName === 'select') {
      const texts = [...e.options].map(o => o.text.trim());
      const chosen = e.selectedOptions.length ? e.selectedOptions[0].text : '';
      return texts.length > 1 && !/^\s*all\b/i.test(chosen) && !texts.every(t => /^\d{1,3}$/.test(t));
    }
    const said = [words(e), e.value || '', e.getAttribute('aria-label') || ''].join(' ').trim();
    return e.getAttribute('role') === 'tab' ? /[*x.•#-]\s*\d{3,}\s*$/i.test(said) : LOAN.test(said);
  });
  if (out.tables.length) {
    const said = words(document.body).match(/\b(\d+)\s*(?:to|-|–)\s*(\d+)\s+of\s+(\d+)\b/i);
    if (said && (+said[1] > 1 || +said[3] > +said[2])) out.more = true;
  }
  return {out: out, kept: kept};
}"""

SIGNED_OUT = ("Santander shows its sign-in page. Sign in there yourself, open "
              "your statements, keep the window open, and run this again.")
OPEN_IT = ("No statements list is on the page. In the signed-in Santander window, open "
           "Statements & Documents, for the mortgage or for checking and savings, and "
           "leave it showing. Then run this again.")
# How long the table may take to show its rows, and how long they must then
# hold still before the list is read, as the page fills them in after it loads.
LIST_WAIT_MS = 20000
# How long a page just opened by its address may take to show its list, the
# whole web app loading again with it.
OPEN_WAIT_MS = 60000
SETTLE_MS = 1000
_POLL_MS = 250


_SELECTORS = {"table": TABLE, "row": ROW, "cell": CELL, "control": CONTROL, "icon": ICON}


def _read(page) -> dict:
    return page.evaluate("(sel) => (%s)(sel).out" % _READ_JS, _SELECTORS)


def _hold(page):
    """(what _read reads, the elements it read them from), both from one
    look at the page, so a control pressed is the one that was read and not
    whatever stands in its place by then."""
    seen = page.evaluate_handle("(sel) => (%s)(sel)" % _READ_JS, _SELECTORS)
    return seen.evaluate("(s) => s.out"), seen


# Whether a held row still says what it said when it was read, on the page or
# off it. A page that draws its rows anew can put another statement in it.
_SAME_ROW_JS = r"""(s, place) => {
  const k = s.kept.rows[place];
  const cells = [...k.row.querySelectorAll(k.cell)].filter(c => c.closest(k.kind) === k.row);
  return k.at.every((c, n) => !!cells[c] && cells[c].textContent === k.said[n]);
}"""


def _leads_nowhere_else(href: str) -> bool:
    """Whether a control's link stays on Santander's hosts, or is a script of
    the page's own that does not say it submits."""
    return is_safe_url(href) or bool(re.match(r"\s*javascript:(?!.*(submit|postback))",
                                              href, re.I | re.S))


def _plain(control) -> bool:
    """Whether pressing `control` submits no form and follows no link off
    Santander's hosts, read from the control itself."""
    return read_plain_press(control, _leads_nowhere_else) is not None


def shows_statements(page) -> bool:
    """Whether the tab shows the statements table with at least one row, the
    one proof of a signed-in session this app has. Never raises."""
    try:
        if not is_safe_url(page.url or ""):
            return False
        return any(t["rows"] for t in _read(page)["tables"])
    except Exception:
        return False


def which_list(page) -> str:
    """MORTGAGE or BANK, whichever list the tab shows, or "". Never raises."""
    try:
        kinds = {t["kind"] for t in _read(page)["tables"] if t["rows"]}
    except Exception:
        return ""
    return kinds.pop() if len(kinds) == 1 else ""


def parse_date(text: str) -> str:
    """A row's date as ISO, or "" when it is in no form known here."""
    text = " ".join((text or "").split())
    # A date with a time after it, as the bank's own list writes them.
    stamp = re.match(r"(\d{4}-\d{2}-\d{2})(?=$|T|Z|\s)", text)
    if stamp:
        return _checked_date(stamp.group(1), "")
    text = text.replace(".", "")
    for form in ("%b %d, %Y", "%B %d, %Y", "%m/%d/%Y"):
        try:
            return _checked_date(datetime.strptime(text, form).date().isoformat(), "")
        except ValueError:
            continue
    return ""


def _wait_for_table(page, settle: bool) -> dict:
    """The table once it shows rows, and with `settle` once they have held
    still for SETTLE_MS, so a list still arriving is not read as whole."""
    deadline = time.monotonic() + LIST_WAIT_MS / 1000
    last, since = None, 0.0
    while True:
        if looks_signed_out(page):
            raise SessionExpired(SIGNED_OUT)
        try:
            state = _read(page)
        except Exception:
            # The page is between two documents. Read it again.
            state = {"tables": [], "more": False, "turns": [], "filtered": False,
                     "picker": False, "count": None}
        now = time.monotonic()
        if any(t["rows"] for t in state["tables"]):
            if state != last:
                if last is None:
                    deadline = max(deadline, now + (SETTLE_MS + _POLL_MS) / 1000)
                last, since = state, now
            if not settle or now - since >= SETTLE_MS / 1000:
                return state
            if now >= deadline:
                raise ListStopped("The statements list kept changing, so it was not read. "
                                  "Run this again once the page is still.")
        elif now >= deadline:
            break
        page.wait_for_timeout(_POLL_MS)
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Santander prompt in the browser, then run this again.")
    if state["tables"]:
        raise ListStopped("The statements table shows no statements.")
    raise ListStopped(OPEN_IT)


def open_list(page, kind: str, again: bool = False) -> None:
    """Show one list, MORTGAGE or BANK, in the signed-in tab, by its own
    address. Nothing is pressed. A tab that shows it already is left as it
    is, unless `again` asks for it anew, and a signed-out one, or one with a
    code prompt, is left where it is and the run stops and says why."""
    if which_list(page) == kind and not again:
        return
    if looks_signed_out(page):
        raise SessionExpired(SIGNED_OUT)
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Santander prompt in the browser, then run this again.")
    address = URLS[kind]
    if not is_safe_url(address):
        raise ListStopped("The statements address is not Santander's, so it was not opened.")
    try:
        # A page behind another tab may not draw itself until it is shown,
        # and Playwright calls every tab visible, so this is not asked first.
        page.bring_to_front()
        page.goto(address, wait_until="domcontentloaded", timeout=45000)
    except Exception:
        raise ListStopped("Could not open Santander's statements page.") from None
    deadline = time.monotonic() + OPEN_WAIT_MS / 1000
    while time.monotonic() < deadline:
        if which_list(page) == kind:
            return
        if looks_signed_out(page):
            raise SessionExpired(SIGNED_OUT)
        page.wait_for_timeout(_POLL_MS)
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Santander prompt in the browser, then run this again.")
    raise ListStopped(
        "The %s statements page opened and showed no list. If you have no such account, take "
        "\"%s\" out of \"statement_pages\" in config.json." % (FILED_UNDER[kind].lower(), kind))


def _documents(page, settle: bool = False):
    """(the table's place, [(row place, document)]), or a stop. A row that
    does not read as expected stops the list rather than be passed over."""
    state = _wait_for_table(page, settle)
    tables = [t for t in state["tables"] if t["rows"]]
    if len(tables) != 1:
        raise ListStopped("The page shows more than one statements table, so it is not "
                          "known which to read.")
    table = tables[0]
    if table["kind"] == BANK:
        return table["place"], _bank_documents(state, table)
    if not table["has_status"]:
        raise ListStopped("The statements table has no STATUS column any more.")
    if state["picker"]:
        raise NotReadWhole("The mortgage page has a control that chooses what its list shows, a "
                           "loan say, and this app does not press it, so no mortgage document "
                           "was listed. To run without this page, take \"mortgage\" out of "
                           "\"statement_pages\" in config.json.",
                           "the mortgage list has a picker")
    if state["more"]:
        raise ListStopped("The page shows a further page or a show-more control, which "
                          "this app does not press, so its list is not read whole.")
    found, seen = [], set()
    for row in table["rows"]:
        if row["cells"] != table["columns"]:
            raise ListStopped("A row of the statements table has other columns than its "
                              "headings.")
        if not STATEMENT_ID_RE.fullmatch(row["id"]) or row["links"] != 1:
            raise ListStopped("A row of the statements table does not show one statement "
                              "ID to press.")
        date = parse_date(row["date"])
        if not date:
            raise ListStopped("A statement's date is in a form this app does not read.")
        if row["id"] in seen:
            raise ListStopped("A statement ID shows twice.")
        seen.add(row["id"])
        found.append((row["place"], {"title": row["status"] or "(no status)", "date": date,
                                     "document_id": row["id"], "listed_account": ""}))
    return table["place"], found


# What the bank list's link says after the document's own name.
_AFTER_TITLE = re.compile(r"\s*Document\s+(PDF|TXT)\s*$", re.I)


def _pdf_actions(row) -> list:
    """The row's PDF controls, those that say so before those whose icon's
    name does."""
    said = [a for a in row["actions"] if is_pdf_control(a["said"])]
    return said or [a for a in row["actions"]
                    if not a["said"] and is_pdf_control(a["named"])]


def _bank_documents(state, table) -> list:
    """The documents one page of the bank list shows."""
    if state["filtered"]:
        raise ListStopped("The statements list is filtered. Set its filter to All, then run "
                          "this again.")
    found, seen = [], set()
    for row in table["rows"]:
        title = _AFTER_TITLE.sub("", row["title"]).strip()
        if row["cells"] != table["columns"] or not title or not row["account"]:
            raise ListStopped("A row of the statements list does not read as expected.")
        date = parse_date(row["date"])
        if not date:
            raise ListStopped("A statement's date is in a form this app does not read.")
        if is_safe_control(title) and len(_pdf_actions(row)) != 1:
            raise ListStopped("A row of the statements list does not show one PDF control this "
                              "app knows. Run diagnose with this page open, which writes how "
                              "the row is built.")
        document = {"title": title, "date": date, "document_id": "",
                    "listed_account": row["account"]}
        if tuple(document.values()) in seen:
            raise ListStopped("Two statements have the same date, name and account.")
        seen.add(tuple(document.values()))
        found.append((row["place"], document))
    return found


def _arrows(state, way: str) -> list:
    """The controls that say they turn the page `way`, none of them in a
    form of its own. Only exactly one is ever pressed."""
    turns = [t for t in state["turns"] if not t["foreign"]]
    return [t for t in turns if is_page_turn(t["said"], way)] or [
        t for t in turns if not t["said"] and is_page_turn(t["named"], way)]


def _turn(page, way: str) -> bool:
    """Turn the bank list one page `way`. False when there is no such page.
    NotReadWhole when the list goes on, or may, and no one arrow can be
    pressed for it."""
    arrow, state = None, None

    def find():
        """The arrow as the page shows it now, or None."""
        nonlocal arrow, state
        _wait_for_table(page, settle=False)
        state, seen = _hold(page)
        now = _arrows(state, way)
        if len(now) != 1 or now[0]["off"] or (arrow and now[0]["tag"] != arrow["tag"]):
            return None
        arrow = now[0]
        control = seen.evaluate_handle("(s, n) => s.kept.turns[n]", arrow["at"]).as_element()
        if not _plain(control):
            raise NotReadWhole("The statements list's page arrow would submit a form or leave "
                               "Santander, so it was not pressed and the list is not read whole.",
                               "the page control is no plain control")
        return control

    control = find()
    rows = next((t["rows"] for t in state["tables"] if t["rows"]), None)
    if rows is None:
        raise ListStopped("The statements list went away while it was read.")
    count = state["count"]
    goes_on = bool(count) and (count["last"] < count["total"] if way == "next"
                               else count["first"] > 1)
    if control is None:
        these, other = _arrows(state, way), _arrows(state, "prev" if way == "next" else "next")
        if goes_on:
            raise NotReadWhole("The statements list says it has a further page, and no one arrow "
                               "leads to it, so the list is not read whole.",
                               "the count says there is another page")
        if len(these) == 1:
            return False        # turned off, so the list ends here
        # A short page is the last, and an arrow may be drawn only where it leads on.
        if len(rows) < PAGE_SIZE and (way == "next" or not these):
            return False
        if not these and len(other) == 1 and not other[0]["off"]:
            return False
        raise NotReadWhole("The statements list may have a further page, and its arrow was not "
                           "recognized, so the list is not read whole. Run diagnose with this "
                           "page open, which writes how the arrow is built.",
                           "several next page controls" if these else "no next page control was known")
    before = [(r["title"], r["account"], r["date"]) for r in rows]
    # By its own tag, since a link and the icon in it can share one box.
    pressing.click_when_clear(page, control, find, limit_ms=LOADING_MS, css=arrow["tag"], what="the list's own %s page arrow" % way,
                   words=words_for("Santander Bank"), step="page the table")
    deadline = time.monotonic() + LIST_WAIT_MS / 1000
    while time.monotonic() < deadline:
        page.wait_for_timeout(_POLL_MS)
        now = _wait_for_table(page, settle=True)
        rows = [t for t in now["tables"] if t["rows"]][0]["rows"]
        if [(r["title"], r["account"], r["date"]) for r in rows] != before:
            return True
    if way == "next" and len(before) < PAGE_SIZE and not goes_on:
        return False            # a short page is the last, its arrow drawn as if it were not
    raise ListStopped("The statements list did not turn its page.", "the list did not change its page")


def _to_first_page(page) -> None:
    for _ in range(MAX_PAGES):
        if not _turn(page, "prev"):
            return
    raise ListStopped("The statements list has more pages than expected.")


def _find(page, wanted: dict):
    """(the table's place, the row's place) of one document, turning the bank
    list's pages from the one it shows, then from the first."""
    kind = MORTGAGE if wanted["document_id"] else BANK
    if which_list(page) not in ("", kind):
        raise ListStopped("This document is on the other statements page. Open the one for %s, "
                          "leave it showing, and run this again."
                          % FILED_UNDER[kind].lower())
    for again in (False, True):
        if again:
            _to_first_page(page)
        for _ in range(MAX_PAGES):
            table_place, found = _documents(page)
            places = [place for place, doc in found if doc == wanted]
            if len(places) == 1:
                return table_place, places[0]
            if wanted["document_id"] or not _turn(page, "next"):
                break
        if wanted["document_id"]:
            break
    raise ListStopped("The statement is no longer in the list as it was read.")


def leaves_alone(title: str) -> bool:
    """Whether a document is left for the person to download by hand, as its
    STATUS is not one known to be a statement or a tax form, or reads like an
    account action. Its link is never pressed."""
    return not is_safe_control(title)


class Listed(list):
    """The documents read from one list. `unread` is the NotReadWhole that
    left a part of it out, or None, and `closed` is true when none of it
    could be read."""

    unread: Optional[NotReadWhole] = None
    closed = False


def collect_documents(page, keep=None, config: Optional[dict] = None,
                      turn_pages: bool = True) -> Listed:
    """Every statement of the list the tab shows, the bank list page by page,
    or with `turn_pages` false only the page that shows, with nothing
    pressed. A part that cannot be read is noted in `unread` and the rest is
    kept. A download reads the list again, and still stops when its row no
    longer matches."""
    out = Listed()
    bank = which_list(page) == BANK
    if bank and turn_pages:
        try:
            _to_first_page(page)
        except NotReadWhole as error:
            out.unread = error
    try:
        out += [doc for _, doc in _documents(page, settle=True)[1]]
    except NotReadWhole as error:
        out.unread, out.closed = error, True
        return out
    if bank and turn_pages:
        for _ in range(MAX_PAGES):
            try:
                if not _turn(page, "next"):
                    break
            except NotReadWhole as error:
                out.unread = error
                break
            more = [doc for _, doc in _documents(page, settle=True)[1]]
            if any(doc in out for doc in more):
                raise ListStopped("A statement shows on two pages of the list, so it was not "
                                  "read whole. Run this again.", "a statement shows on two pages")
            out += more
        else:
            raise ListStopped("The statements list has more pages than expected.")
        try:
            _to_first_page(page)
        except NotReadWhole as error:
            out.unread = out.unread or error
    if keep is not None:
        out[:] = [doc for doc in out if keep(doc["date"])]
    return out


# ---------------------------------------------------------------------------
# One statement's PDF
# ---------------------------------------------------------------------------
DOWNLOAD_WAIT_MS = 45000
SECOND_WAIT_MS = 500


def from_santander(url) -> bool:
    """Whether a download came from Santander's own page or hosts. A blob
    names the page that made it, and a data address is made by the page
    itself, so it is taken only as a file."""
    url = url if isinstance(url, str) else ""
    if url.startswith("blob:"):
        return url.startswith(f"blob:{BASE}/")
    if url.startswith("data:"):
        return bool(re.match(r"data:application/(pdf|octet-stream)[;,]", url, re.I))
    return is_safe_url(url)


def _link_of(page, wanted: dict):
    """(the control, a selector it matches, its name, whether its row still
    says the same) of one document on the page that shows, every check made,
    or None when it is turned off."""
    table_place, row_place = _find(page, wanted)
    title, document_id = wanted["title"], wanted["document_id"]
    if not is_safe_control(title):
        raise ListStopped("The statement's row does not read like a statement.")
    if document_id:
        row = page.locator(LIGHT + TABLE).nth(table_place).locator(LIGHT + ROW).nth(row_place)
        link = row.locator(CONTROL).filter(visible=True).filter(
            has_text=re.compile(r"^\s*%s\s*$" % document_id))
        if link.count() != 1 or not is_statement_link(link.inner_text(), document_id):
            raise ListStopped("The statement's link changed.")
        _refuse_unless_plain(link)
        # The locator holds the ID itself, so it can press no other row's.
        return link, CONTROL, "the statement's own ID", lambda: True
    # The row is found by what it says in the same look its icon is taken
    # from, since the list can draw its rows in another order at any time.
    state, seen = _hold(page)
    tables = [t for t in state["tables"] if t["rows"]]
    places = [place for place, doc in _bank_documents(state, tables[0]) if doc == wanted
              ] if len(tables) == 1 and tables[0]["kind"] == BANK else []
    if len(places) != 1:
        raise ListStopped("The statement's row moved before it was pressed.",
                          "the row moved before the press")
    actions = _pdf_actions(next(r for r in tables[0]["rows"] if r["place"] == places[0]))
    if len(actions) != 1:
        return None
    if not is_pdf_control(actions[0]["said"] or actions[0]["named"]):
        raise ListStopped("The statement's PDF icon changed.")
    icon = seen.evaluate_handle("(s, a) => s.kept.rows[a.row].icons[a.icon]",
                                {"row": places[0], "icon": actions[0]["nth"]}).as_element()
    _refuse_unless_plain(icon)

    def same_row() -> bool:
        try:
            return seen.evaluate(_SAME_ROW_JS, places[0]) is True
        except Exception:
            return False

    # By its own tag, since a link and the icon in it can share one box.
    return icon, actions[0]["tag"], "the statement's own PDF icon", same_row


def _refuse_unless_plain(control) -> None:
    if not _plain(control):
        raise ListStopped("The statement's control would submit a form or leave Santander, so it "
                          "was not pressed.", "the statement control is no plain control")


PDF = b"%PDF-"

# Asks for the PDF a new tab was going to, from the statements page. Only its
# own host is asked, with no redirect followed.
_ASK_JS = r"""async (a) => {
  const target = new URL(a.url);
  if (target.origin !== location.origin) return {status: 0, body: ''};
  const init = {method: a.method, credentials: 'same-origin', mode: 'same-origin',
                redirect: 'error'};
  if (a.method === 'POST') {
    init.body = Uint8Array.from(atob(a.body), c => c.charCodeAt(0));
    init.headers = {'Content-Type': a.type};
  }
  const timer = new AbortController();
  const limit = setTimeout(() => timer.abort(), a.limit);
  try {
    const r = await fetch(target.href, Object.assign(init, {signal: timer.signal}));
    const bytes = await ppRead(r);
    let out = '';
    for (let i = 0; i < bytes.length; i += 32768)
      out += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
    return {status: r.status, body: btoa(out)};
  } finally { clearTimeout(limit); }
}"""

# How long the answer may take, its body included.
ASK_MS = 60000


def _ask(page, held: dict):
    """(the bytes, the status) of the one request a new tab was about to
    make, made once. The statements page makes it when the address is on its
    own host, and the browser's own request context, for a GET on Santander's
    other host, which the page may not read."""
    try:
        if held["url"].startswith(BASE + "/"):
            answer = intake.evaluate(page, _ASK_JS, dict(held, limit=ASK_MS))
            return intake.decode(answer["body"]), int(answer["status"])
        if held["method"] != "GET":
            return b"", 0
        answer = redirects.get(page.context.request, held["url"], is_safe_url, hops=0,
                               timeout=30000)
        return intake.body(answer), int(answer.status)
    except intake.TooLarge:
        raise
    except Exception as e:
        log.info("asking for the statement's PDF failed (%s)", type(e).__name__)
        return b"", 0


def _host(url: str) -> str:
    m = re.match(r"(?:blob:)?https?://([^/:?#]+)", url or "")
    return m.group(1) if m else ""


class _NewTabs:
    """The tabs one press opens, by the browser's own list of them, which
    names the tab that opened each. A tab whose first request was canceled is
    empty and Playwright never hears of it, so it can only be found and
    closed here. Taken before the press. A tab counts as the press's only
    when it is new since and the statements tab opened it. Any other may be
    the person's, and is never read, held or closed."""

    def __init__(self, page):
        self.page, self.session, self.mine, self.before = page, None, "", set()
        try:
            self.session = page.context.browser.new_browser_cdp_session()
            self.before = {t["targetId"] for t in self._tabs()}
            own = page.context.new_cdp_session(page)
            try:
                self.mine = own.send("Target.getTargetInfo")["targetInfo"]["targetId"]
            finally:
                own.detach()
        except Exception as e:
            log.info("the browser's list of tabs could not be read (%s)", type(e).__name__)

    def _tabs(self) -> list:
        return [t for t in self.session.send("Target.getTargets")["targetInfos"]
                if t.get("type") == "page"]

    def _new(self) -> list:
        return [t for t in self._tabs() if t["targetId"] not in self.before]

    def opened(self, tab) -> bool:
        """Whether the statements tab opened `tab`."""
        try:
            return tab is not self.page and tab.opener() is self.page
        except Exception:
            return False

    def asks(self, request) -> Optional[bool]:
        """Whether a page request is the first one of a tab the press opened.
        False for any other tab's, and None when that cannot be told. Nothing
        of the request but its tab is read."""
        try:
            frame = request.frame
            tab = frame.page
        except Exception:
            # Asked before Playwright has the tab. The browser lists it with
            # no address yet, and with the tab that opened it.
            try:
                waiting = {t.get("openerId") == self.mine for t in self._new()
                           if t.get("url") in (None, "", "about:blank")}
            except Exception:
                return None
            return waiting.pop() if self.mine and len(waiting) == 1 else None
        if frame.parent_frame is not None or not self.opened(tab):
            return False
        return True if _url(tab) in ("", "about:blank") else None

    def sweep(self, page) -> None:
        """Close what the press left, waiting a moment for each to go."""
        if self.session is None:
            return
        try:
            if self.mine:
                for _ in range(10):
                    left = [t["targetId"] for t in self._new() if t.get("openerId") == self.mine]
                    if not left:
                        break
                    for target in left:
                        close_target(self.session, target)
                    page.wait_for_timeout(100)
        except Exception as e:
            log.info("a tab the press opened may be left (%s)", type(e).__name__)
        finally:
            try:
                self.session.detach()
            except Exception:
                pass


class _StaysOnSite:
    """While a press is made, the statements tab itself loads no page off
    Santander's hosts, a redirect's next address included, which Playwright's
    own routes are never asked about. What was refused is in `refused`."""

    def __init__(self, page):
        self.refused, self.session = [], None
        try:
            self.session = page.context.new_cdp_session(page)
            self.frame = self.session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
            self.session.on("Fetch.requestPaused", self._answer)
            self.session.send("Fetch.enable", {"patterns": [
                {"urlPattern": "http*", "resourceType": "Document"}]})
        except Exception as e:
            log.info("the statements tab's own loads are not watched (%s)", type(e).__name__)

    def _answer(self, event) -> None:
        url, asked = event["request"]["url"], event["requestId"]
        try:
            # A frame in the page, a chat window say, loads what it always did.
            if event.get("frameId") == self.frame and not is_safe_url(url):
                self.refused.append(url)
                self.session.send("Fetch.failRequest",
                                  {"requestId": asked, "errorReason": "Aborted"})
            else:
                self.session.send("Fetch.continueRequest", {"requestId": asked})
        except Exception as e:
            log.info("a load could not be answered (%s)", type(e).__name__)

    def end(self) -> None:
        try:
            self.session.detach()
        except Exception:
            pass


def download_document(page, title, date, path, *, document_id="", listed_account="") -> bool:
    """Press one statement's own ID, or its own PDF icon, once and save the
    PDF. A mortgage's ID begins a download. A bank statement's icon opens a
    new tab, whose request is canceled and made once from the list (_ask).
    False when the page has the control turned off. A press that does not
    bring exactly one PDF from Santander stops the run."""
    wanted = {"title": title, "date": date, "document_id": document_id,
              "listed_account": listed_account}
    first = _link_of(page, wanted)
    if first is None:
        return False        # the page has it turned off
    link, css, what, same_row = first
    context = page.context
    downloads, tabs, held, off_site, untold = [], [], [], [], []

    def on_download(download):
        downloads.append(download)

    def on_page(tab):
        tabs.append(tab)

    def hold(route):
        """Cancel the first request of a tab this press opened, and note it
        when it is for Santander's hosts. Everything else goes on as it was,
        unread, a form the person sends in another tab above all."""
        request = route.request
        ours = request.is_navigation_request() and new_tabs.asks(request)
        if ours is None:
            untold.append(1)
        if not ours:
            route.fallback()
        elif not is_safe_url(request.url):
            off_site.append(request.url)
            route.abort("aborted")
        elif document_id:
            route.fallback()        # a mortgage's download may begin in a tab of its own
        else:
            held.append({"url": request.url, "method": request.method,
                         "body": base64.b64encode(request.post_data_buffer or b"").decode(),
                         "type": (request.headers or {}).get("content-type", "")})
            route.abort("aborted")

    def find():
        nonlocal same_row
        again = _link_of(page, wanted)
        if again is None:
            return None
        same_row = again[3]
        return again[0]

    new_tabs, stays = _NewTabs(page), _StaysOnSite(page)
    page.on("download", on_download)
    context.on("page", on_page)
    context.route("**/*", hold)
    try:
        try:
            pressing.click_when_clear(page, link, find, css=css, what=what,
                                      words=words_for("Santander Bank"),
                                      step="save the statement", limit_ms=LOADING_MS)
        except pressing.TurnedOff:
            return False
        if not same_row():
            raise pressing.no_answer(
                "save the statement", "the row changed as it was pressed",
                "The statement's row changed as it was pressed, so another statement may have "
                "been asked for, and nothing was saved.")
        deadline = time.monotonic() + DOWNLOAD_WAIT_MS / 1000
        while not (downloads or held or off_site or stays.refused) and (
                time.monotonic() < deadline):
            page.wait_for_timeout(200)
        page.wait_for_timeout(SECOND_WAIT_MS)
        status = 0
        if len(downloads) + len(held) == 1:
            if downloads:
                if not from_santander(downloads[0].url):
                    raise pressing.no_answer(
                        "save the statement", "the download came from another site",
                        "The download came from %s and not from Santander, so it was not saved."
                        % (_host(downloads[0].url) or "an address of another kind"))
                receipt_pdf.save_download(downloads[0], path)
                return True
            data, status = _ask(page, held[0])
            if status == 200 and data[:5] == PDF:
                shared_folder.write_bytes(path, data)
                return True
        # What came instead is the one thing a repair needs, in counts for
        # the file, and the site's name for the person alone.
        off_site += stays.refused
        ours = [t for t in tabs if new_tabs.opened(t)]
        hosts = sorted({_host(u) for u in [h["url"] for h in held] + off_site
                        + [_url(t) for t in ours]} - {""})
        reason = "the press did not begin one download"
        if off_site:
            reason = "the press opened another site"
        elif untold and not (held or downloads):
            reason = "a new tab could not be matched to the press"
        stop = pressing.no_answer(
            "save the statement", reason,
            "Pressing the statement did not bring one PDF, so nothing was saved."
            + (" It opened a page on %s." % ", ".join(hosts) if hosts else "")
            + (" A new tab began to load, and it could not be told whether the statement opened "
               "it, so it was let alone." if untold else "")
            + (" That was answered %d." % status if status else ""))
        stop.facts = {"downloads": len(downloads), "new_tabs": max(len(ours), len(held)),
                      "dialogs": _dialogs(page), "status": status,
                      "off_site": len(off_site), "unknown_tabs": len(untold),
                      "post": any(h["method"] == "POST" for h in held)}
        raise stop
    finally:
        page.remove_listener("download", on_download)
        context.unroute("**/*", hold)
        context.remove_listener("page", on_page)
        stays.end()
        close_tabs([t for t in tabs if new_tabs.opened(t)])
        new_tabs.sweep(page)


def _url(tab) -> str:
    try:
        return tab.url or ""
    except Exception:
        return ""


def _dialogs(page) -> int:
    """How many dialogs the page shows. A count, and 0 when it cannot say."""
    try:
        return page.locator("dialog[open], [role=dialog]:visible, "
                            "[role=alertdialog]:visible").count()
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Diagnose survey. Read-only and on the page the person left open. Nothing
# is followed, pressed or downloaded, no screenshot is taken, and every word
# goes through the redactor and then the word list that writes the file.
# ---------------------------------------------------------------------------
def table_shape(page) -> dict:
    """The statements table as counts and yes or no, with no ID, date, account
    or status of any row. What a control calls itself is kept, since that is
    what a repair needs, and the word list that writes the file shapes it."""
    state = _read(page)
    tables = []
    for t in state["tables"]:
        shape = {"list": t["kind"], "columns": t["columns"], "rows": len(t["rows"]),
                 "dates_read": sum(bool(parse_date(r["date"])) for r in t["rows"])}
        if t["kind"] == BANK:
            first = t["rows"][0] if t["rows"] else {"actions": []}
            shape.update(
                rows_with_one_pdf=sum(len(_pdf_actions(r)) == 1 for r in t["rows"]),
                left_by_hand=sum(leaves_alone(_AFTER_TITLE.sub("", r["title"]))
                                 for r in t["rows"]),
                first_row_actions=[{"said": redact(a["said"])[:60], "icon": a["named"][:120]}
                                   for a in first["actions"][:6]])
        else:
            shape.update(
                has_status=t["has_status"],
                rows_with_one_link=sum(r["links"] == 1 for r in t["rows"]),
                status_unread=sum(not r["status"] for r in t["rows"]),
                status_cell=next((r["built"] for r in t["rows"] if r["built"]), []),
                left_by_hand=sum(leaves_alone(r["status"]) for r in t["rows"]))
        tables.append(shape)
    return {"more": state["more"], "filtered": state["filtered"], "picker": state["picker"],
            "count_read": state["count"] is not None,
            "next_known": len(_arrows(state, "next")) == 1,
            "below_the_list": [{"said": redact(t["said"])[:60], "icon": t["named"][:120],
                                "off": t["off"], "own_form": t["foreign"]} for t in state["turns"][:20]],
            "tables": tables}


def _page_summary(page) -> dict:
    out = {"url": "", "title": ""}
    try:
        url = page.url or ""
        out["on_site"] = is_safe_url(url)
        # The path only. A query string or a fragment can carry a session
        # or an account's id.
        out["url"] = (redact(re.split(r"[?#]", url, maxsplit=1)[0]) if out["on_site"]
                      else "(not on rolb.santanderbank.com)")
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
        out["password_fields"] = page.locator(PASSWORD_FIELD).count()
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
