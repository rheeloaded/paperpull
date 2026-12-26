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
    listens to the page's own request and never makes it.

THE BANK LIST (BANK), checking and savings
  * /OnlineBanking/statements-and-documents/statements, a table headed
    STATUS, DOCUMENTS, ACCOUNT, DATE SENT and ACTIONS. A row reads "DD
    Combined Statement status off", "DD Combined Statement" with "Document
    PDF" after it, "SIMPLY RIGHT CHECKING - *" and the account's last digits,
    and "12/01/2026".
  * ACTIONS holds two icons, one that downloads the PDF and one the TXT.
  * A filter stands at All. Twenty rows a page, and one bar below the list.
    The first page says "1 - 20 records" there and has one ">". The second
    says "21 - 24 records" and has "|<", the first page, and "<", with no ">"
    at all. No total is given, and no count shows anywhere else.
  * The icons are pdf-v2.svg and txt-v2.svg. While the page works it lays "In progress..."
    over everything, so a press waits for that to pass.
  * The PDF icon opens a new tab at an address on Santander's own hosts, and
    the browser's PDF viewer shows it there and does not hand the file back.
    So that tab's request is canceled as it leaves, and its address is asked
    for once from the statements page (_ask), whose answer is the PDF. The
    request is a POST of a form to the statements host, whose 13 field names
    are known and none of its values. It is made as it came, and so is a GET,
    a POST to the statements host alone and never one whose address or fields
    name an action (_acts, _why_not). Only the first request of the one
    tab the press opened is read at all (_Watched).
    The tab it leaves is empty and Playwright never shows it, so it is closed
    by the browser's own name for it. One left open stood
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
import secrets
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from paperpull_core import delivery, intake, pressing, redirects
from paperpull_core.api_census import path_shape
from paperpull_core.closing_tabs import close_target
from paperpull_core.controls import (AUTH_CONTROL_RE, MONEY_CONTROL_RE, SETTINGS_CONTROL_RE,
                                    read_plain_press)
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
    file. `twice` holds the statements the list showed two of."""

    def __init__(self, said="", reason="the list stopped partway", twice=()):
        super().__init__(said)
        self.reason = reason
        self.twice = twice


class NotReadWhole(ListStopped):
    """A part of the list that cannot be read, while the rest can. A listing
    keeps what it read, goes on and ends as not whole."""


class NoList(ListStopped):
    """A statements page opened, still signed in, and showed no list, as it
    may for somebody with no such account. A run goes on with the other."""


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


# What commits something, beside the core's own lists.
_COMMITS = re.compile(r"\b(confirm|submit|accept|agree\b|approv|cancel|enrol|sign\b|pay\b)", re.I)


def _apart(text: str) -> str:
    """`text` with words run together read apart."""
    return " ".join(re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", str(text or "")))


def names_action(text: str) -> bool:
    """Whether `text`, an address or a control's names say, holds the word of
    an action, pay, transfer, confirm or sign in say, by the lists the core
    keeps of them. Words run together are read apart."""
    return any(act.search(_apart(text)) for act in (
        MONEY_CONTROL_RE, AUTH_CONTROL_RE, SETTINGS_CONTROL_RE, _COMMITS))


_TURN = {"next": r"next|right|forward|[>›→]", "prev": r"prev(ious)?|left|back|[<‹←]"}
# What a page arrow may say beside the way it turns, and nothing else.
_TURN_WORDS = {"page", "pages", "go", "to", "the", "of", "arrow", "chevron", "icon", "button",
               "statements", "documents", "results", "rows"}


def is_page_turn(marks: str, way: str, icon: bool = False) -> bool:
    """Whether a control beside the list turns its page `way`, "next" or
    "prev", by its words or label, or with `icon` by its icon's name. Words
    have to say that and no more, so the Next step of a form is none."""
    marks = " ".join(str(marks or "").split())
    if not re.search(r"(?<![a-z])(%s)(?![a-z])" % _TURN[way], marks, re.I) or re.search(
            r"(?<![a-z])(first|last|double|month|year|step|slide)(?![a-z])|>>|<<|[»«|]", marks,
            re.I) or FORBIDDEN_CONTROL_RE.search(marks):
        return False
    return icon or all(word in _TURN_WORDS or re.fullmatch(_TURN[way], word)
                       for word in re.findall(r"[a-z]{2,}", marks.lower()))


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
  // The page a pager's control is for, by its words or by its label, "2",
  // "Go to page 2" or "Page 2 of 5", or null.
  const number = e => {
    for (const t of [words(e), e.getAttribute('aria-label'), e.getAttribute('title')]) {
      const m = /^\s*(\d{1,4})(\s*\(?current.*)?\s*$|(?<!per )\bpage (\d{1,4})\b/i.exec(t || '');
      if (m) return +(m[1] || m[3]);
    }
    return null;
  };
  const outermost = list => list.filter(e => !list.some(o => o !== e && o.contains(e)));
  // What a press of a control would do, its own link, form and kind, and
  // those of what holds it or is in it.
  const does = e => JSON.stringify([e, ...['a', 'button', 'form'].map(t => e.closest(t)),
      ...e.querySelectorAll('a, button, input')].map(x => x && [x.localName, x.getAttribute('type'),
      x.getAttribute('href'), x.getAttribute('target'), x.getAttribute('formaction'),
      x.hasAttribute('form'), !!(x.form || x.closest('form'))]));
  // Whether a press that lands on an element submits or empties a form.
  const submits = e => {
    const c = e.localName === 'label' ? e.control : e;
    return !!c && /^(button|input)$/.test(c.localName) && /^(submit|image|reset)$/.test(c.type) &&
      (c.localName === 'input' || !!c.form || c.hasAttribute('form'));
  };
  const shown = e => e.getClientRects().length > 0 &&
    getComputedStyle(e).visibility !== 'hidden';
  const off = e => e.closest(':disabled, [aria-disabled=true], [class*=disabled i]') !== null;
  const cellsOf = r => [...r.querySelectorAll(sel.cell)].filter(c => c.closest(sel.row) === r);
  const out = {tables: [], more: false, older: false, turns: [], filtered: false,
               picker: false, count: null, pages: [], page: null, further: false, bar: null,
               miscount: false};
  // A menu of the site's own, which says nothing of a list.
  const menu = e => e.closest('header, nav, footer, [role=banner], [role=navigation], ' +
                              '[role=contentinfo]') !== null;
  const PAGES = '[class*=pagin i], [class*=pager i], nav[aria-label*=pag i]';
  let foot = null, apart = null;
  const COUNT = /\b(\d+)\s*(?:to|-|–)\s*(\d+)\s+of\s+(\d+)\b/i;
  // Whether a table's own pager, or the text right below it, counts other
  // rows than the table shows, "1 - 7 of 7" over six say.
  const miscounts = (table, rows) => {
    const end = table.getBoundingClientRect().bottom;
    const said = [...document.querySelectorAll('body *')].filter(e => {
      if (e.contains(table) || table.contains(e) || /^(script|style)$/.test(e.localName) ||
          !COUNT.test(e.textContent) || !shown(e) || !COUNT.test(words(e))) return false;
      const y = e.getBoundingClientRect().top, pager = e.closest(PAGES);
      return pager ? !pager.contains(table) : y >= end - 2 && y <= end + 250 && !menu(e) &&
        !e.closest('dialog, [role=dialog]') && ![...document.querySelectorAll('h1, h2, h3, h4, h5, h6, [role=heading]')]
          .some(h => shown(h) && h.getBoundingClientRect().top >= end - 2 &&
                     h.getBoundingClientRect().top <= y);
    }).map(e => words(e).match(COUNT));
    return said.some(m => +m[1] > 0 && +m[2] <= +m[3] && +m[2] - +m[1] + 1 !== rows);
  };
  // The elements read, for a press of exactly one of them (_hold).
  const kept = {rows: {}, turns: [], does: does, submits: submits,
                within: e => [...inside(e), e.closest('label')].some(x => x && submits(x))};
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
        const free = outermost(all.filter(e => shown(e) &&
          cells.slice(Math.max(title, account, date) + 1).some(c => c.contains(e))));
        list.push({place: i, cells: cells.length, title: say(title), account: say(account),
                   date: say(date),
                   actions: free.map((e, n) => ({nth: n, tag: e.localName, off: off(e),
                                                 ...marks(e)}))});
        // The row itself, with how to read what it shows of its statement.
        // A name may show the words of its link under the pointer.
        const status = at(/^status\b/i);
        kept.rows[i] = {root: rows[i], controls: free, say: () => {
          const now = cellsOf(rows[i]);
          return JSON.stringify([status < 0 || !now[status] ? '' : label(now[status]),
            ...[title, account, date].map(k => now[k] ? words(now[k]) : null)])
            .replace(/\s*Document (PDF|TXT)"/i, '"');
        }};
      }
      if (miscounts(table, list.length)) out.miscount = true;
      out.tables.push({kind: 'bank', place: t, columns: names.length, has_status: true, rows: list});
      // What stands below the table or in a pager, for the page arrows.
      foot = table.getBoundingClientRect().bottom;
      const everything = [...document.querySelectorAll(sel.icon)];
      const top = e => e.getBoundingClientRect().top;
      // A form, a dialog or a set of steps that does not hold the table has a
      // Next of its own, and so does what stands under a further heading.
      apart = e => [e.form, e.closest('form'), e.closest('dialog, [role=dialog], [role=banner], ' +
          'header, [class*=step i], [class*=wizard i], [class*=carousel i], [class*=slide i]')]
        .some(f => f && !f.contains(table));
      const titles = [...document.querySelectorAll('h1, h2, h3, h4, h5, h6, [role=heading]')]
        .filter(h => shown(h) && !table.contains(h) && top(h) >= foot - 2);
      const foreign = e => apart(e) || !e.closest(PAGES) &&
        (titles.some(h => top(h) < top(e)) ||
         // Outside a pager only an arrow, or words that speak of a page.
         /[a-z]/i.test(words(e)) && !/\bpages?\b/i.test(marks(e).said));
      // What stands with an arrow outside a pager, the nearest part of the
      // page that holds a further control and not the table.
      const beside = e => {
        for (let p = e.parentElement; p && !p.contains(table); p = p.parentElement) {
          const others = outermost([...p.querySelectorAll(sel.icon)].filter(o => shown(o) &&
            o !== e && !o.contains(e) && !e.contains(o)));
          if (others.length) return {text: words(p), others: others.map(marks)};
        }
        return {text: e.parentElement.contains(table) ? '' : words(e.parentElement), others: []};
      };
      kept.turns = outermost(everything.filter(e => {
        if (!shown(e) || table.contains(e)) return false;
        const y = top(e);
        const where = e.getAttribute('href');
        return y >= foot - 2 && (where === null || /^(#|javascript:|$)/.test(where)) &&
          (y <= foot + 250 || e.closest(PAGES));
      }));
      out.turns = kept.turns.map((e, n) => ({at: n, tag: e.localName, off: off(e),
        foreign: foreign(e), id: e.id || '', beside: e.closest(PAGES) ? null : beside(e), ...marks(e)}));
      // What else a pager holds, and the plain numbers right below the table.
      const pager = e => e.closest(PAGES) && !e.closest(PAGES).contains(table);
      out.pages = outermost(everything.filter(e => shown(e) && !off(e) && !table.contains(e) &&
        (pager(e) || number(e) !== null && !apart(e) && top(e) >= foot - 2 && top(e) <= foot + 250)
      )).map(e => ({number: number(e), ...marks(e)}));
      out.page = [...document.querySelectorAll('[aria-current], [class*=active i], [class*=current i], ' +
          '[class*=selected i]')].filter(e => shown(e) && !table.contains(e) && !e.contains(table) &&
          number(e) !== null && (pager(e) || top(e) >= foot - 2 && top(e) <= foot + 250))
        .map(number)[0] || null;
      // "Page 1 of 2" or "1 / 2" in or below the pager, as text and not as a
      // control's, which says the page where no marked element does. How many
      // rows show of how many is no count of pages.
      const press = 'a, button, select, [role=button]';
      const stated = [...document.querySelectorAll('body *')].flatMap(e => {
        if (table.contains(e) || e.contains(table) || !(pager(e) || !apart(e) && top(e) >= foot - 2 && top(e) <= foot + 250)
            || !shown(e) || e.closest(press) && !e.hasAttribute('aria-current')) return [];
        const own = [...e.childNodes].map(n => n.nodeType === 3 ? n.data :
          n.nodeType === 1 && shown(n) && !n.matches(press) && !n.querySelector(press) ? words(n) : '').join(' ');
        return [own, e.getAttribute('aria-label'), e.getAttribute('title')].flatMap(t => {
          const said = (t || '').replace(/\s+/g, ' '), of = /(?<!per )\bpage (\d{1,3}) ?(?:of|\/) ?(\d{1,3})\b/i.exec(said);
          const m = of || /^\W*(\d{1,3}) ?(?:of|\/) ?(\d{1,3})\W*$/i.exec(said);
          return m && +m[1] > 0 && +m[1] <= +m[2] && (of || +m[1] === 1 || +m[1] !== list.length) ? [m] : [];
        });
      });
      out.further = stated.some(m => +m[1] < +m[2]);
      out.page = out.page || (stated.length ? +stated[0][1] : null);
      // "21 - 24 records", the bar's own count, which gives no total. Where it
      // is there no other count says where the list stands.
      const bars = [...document.querySelectorAll('body *')].filter(e => /record/i.test(e.textContent) &&
          !table.contains(e) && !e.contains(table) && shown(e) &&
          (pager(e) || !apart(e) && top(e) >= foot - 2 && top(e) <= foot + 250))
        .map(e => /(?<![\d.,])(\d+)\s*(?:to|-|–)\s*(\d+)\s+records?\b/i.exec(words(e))).filter(Boolean);
      if (bars.length) {
        out.bar = {first: +bars[0][1], last: +bars[0][2]};
        if (bars.some(m => +m[1] !== out.bar.first || +m[2] - +m[1] + 1 !== list.length)) out.miscount = true;
      }
      // "21 - 40 of 60", only where it counts the rows this table shows.
      if (!out.bar) for (const m of words(document.body).matchAll(/\b(\d+)\s*(?:to|-|–)\s*(\d+)\s+of\s+(\d+)\b/gi))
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
      kept.rows[i] = {root: rows[i], controls: links, say: () => {
        const now = cellsOf(rows[i]);
        return JSON.stringify([at.status < 0 || !now[at.status] ? '' : label(now[at.status]),
          ...[at.id, at.date].map(k => now[k] ? words(now[k]) : null)]);
      }};
    }
    if (miscounts(table, list.length)) out.miscount = true;
    out.tables.push({kind: 'mortgage', place: t, columns: names.length, has_status: at.status >= 0, rows: list});
  }
  // Anything that says the table is not the whole list. A control inside a
  // table belongs to it, a statement's own ID say.
  const free = [...document.querySelectorAll(sel.control)]
    .filter(e => shown(e) && !off(e) && !e.closest(sel.row));
  const MORE = /^\s*(show|load|view|see)\s+(more|older|all|previous)(\s+(statements?|documents?|results?|rows))?\s*(\(\s*\d+\s*\))?\s*$|^\s*(older|previous|more)\s+(statements?|documents?)\s*$/i;
  const name = e => words(e) || e.getAttribute('aria-label') || '';
  if (free.some(e => MORE.test(name(e)))) out.more = true;
  // Beside the bank list, one that names statements or stands right below
  // them, and that leads to no other page.
  if (foot !== null) out.older = free.some(e => {
    if (!MORE.test(name(e)) || menu(e)) return false;
    const where = e.getAttribute('href'), y = e.getBoundingClientRect().top;
    if (where !== null && !/^(#|javascript:|$)/.test(where) &&
        new URL(where, location.href).pathname !== location.pathname) return false;
    return /statement|document|result|row/i.test(name(e)) || (y >= foot - 2 && y <= foot + 250);
  });
  if (out.tables.length && free.some(e => e.closest(PAGES) && !e.closest(PAGES).querySelector(sel.row) &&
                                          !/^\s*1(\s+page)?\s*$/.test(name(e))))
    out.more = true;
  // A control that chooses which account, loan or time the list shows. A
  // dropdown of page sizes is not one, nor is one that stands at All. In the
  // site's own menus, where an Accounts menu is ordinary, only one that gives
  // the last digits of an account. Nothing is read of one on a page without a
  // statements table, a sign-in page say, and what is typed in one only where
  // it shows no words.
  const ACCOUNT = /\b(loans?|mortgages?|accounts?|property|checking|savings|money market)\b|[*x.•#-]\s*\d{3,}\s*$/i;
  const TIME = /\b(months?|years?|days|dates?|period|range)\b|\b20\d\d\b/i;
  const DIGITS = /([*x.•#-]|\b(loan|mortgage|account|checking|savings|ending( in)?))\s*\d{3,}\s*\)?\s*$/i;
  const listed = out.tables.flatMap(t => t.rows.map(r => r.account)).filter(Boolean);
  const called = e => [e.getAttribute('aria-label') || '', ...[...(e.labels || [])].map(words),
    ...(e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(i => document.getElementById(i)).filter(Boolean).map(words)].join(' ').trim();
  const names = t => ACCOUNT.test(t) || listed.includes(t);
  // The tabs of one strip by the mortgage list choose a loan, whatever they
  // are called, unless each names a part of the page, Tax forms say.
  const PART = /^((all|my|mortgage|loan|monthly|account) )?(statements?|e-?statements|documents?|tax( forms?| documents?)?|forms?|letters?|notices?|overview|details?|summary|payments?|payment history|activity|history|transactions?|escrow|messages?|alerts?|settings|profile|help|support|faqs?)$|^(statements?|loans?|documents?|letters?|notices?)( and | ?[&\/] ?)(tax forms?|documents?|statements?|notices?|letters?)$/i;
  const loans = e => {
    const strip = e.closest('[role=tablist]') || e.parentElement;
    const tabs = [...strip.querySelectorAll('[role=tab]')].filter(shown).map(t => words(t) || called(t));
    return tabs.length > 1 && !tabs.every(t => PART.test(t));
  };
  if (out.tables.length) out.picker = [...document.querySelectorAll(
      'select, [role=combobox], [aria-haspopup=listbox], [role=tab], [role=radio], [role=checkbox], ' +
      'input[type=radio], input[type=checkbox], [aria-pressed=true]')].some(e => {
    if (!(shown(e) || [...(e.labels || [])].some(shown)) || e.closest(sel.row)) return false;
    const role = e.getAttribute('role'), type = e.getAttribute('type');
    if (e.localName === 'select') {
      const texts = [...e.options].map(o => o.text.trim());
      const chosen = e.selectedOptions.length ? e.selectedOptions[0].text : '';
      if (texts.length < 2 || /^\s*all\b/i.test(chosen) || texts.every(t => /^\d{1,3}$/.test(t))) return false;
      if (menu(e)) return texts.filter(t => DIGITS.test(t)).length > 1;
      return foot === null || [called(e), ...texts].some(t => names(t) || TIME.test(t));
    }
    if (role === 'tab') return DIGITS.test(words(e)) ||
      foot === null && !e.closest('dialog, [role=dialog]') && loans(e);
    // A choice made among several, or a tick taken away from one.
    const on = e.checked === true || e.getAttribute('aria-checked') === 'true';
    if (e.hasAttribute('aria-pressed') || role === 'radio' || type === 'radio')
      return (on || e.hasAttribute('aria-pressed')) && !/^\s*all\b/i.test(words(e) || called(e)) &&
        names(words(e) || called(e));
    if (role === 'checkbox' || type === 'checkbox') return !on && names(words(e) || called(e));
    const text = words(e) || (e.localName === 'input' && /^(text|search)?$/.test(type || '') ? e.value : '') || '';
    if (/\ball\b/i.test(text) || /^\d{1,3}$/.test(text)) return false;
    return menu(e) ? DIGITS.test(text) : [text, called(e)].some(t => names(t) || TIME.test(t));
  });
  if (out.tables.length) {
    const said = words(document.body).match(/\b(\d+)\s*(?:to|-|–)\s*(\d+)\s+of\s+(\d+)\b/i);
    if (said && (+said[1] > 1 || +said[3] > +said[2])) out.more = true;
  }
  // What each row says and each control does in this same look, which a
  // press is held to.
  for (const k of Object.values(kept.rows)) { k.was = k.say(); k.acts = k.controls.map(does); }
  kept.acts = kept.turns.map(does);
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


# Looks at a press of one held control as it arrives, before the page does. One
# whose row is another row by then, shows something else or would do something
# else than in the look it was found in, or that lands on something that
# submits, is kept from the page.
_GUARD_JS = r"""(s, a) => {
  const k = a.row === null ? {root: document, controls: s.kept.turns, say: () => '', was: '', acts: s.kept.acts}
    : s.kept.rows[a.row];
  const control = k.controls[a.nth];
  const seen = [], times = {pointerdown: 0, mousedown: 0, click: 0}, off = new AbortController();
  // A press or a key since the run's own press is the person's.
  const other = e => {
    if (s.at !== undefined && e.isTrusted && (e.type !== 'keydown' || e.key === 'Enter' || e.key === ' ')) s.others = true;
  };
  const look = e => {
    const path = e.composedPath();
    if (!path.includes(control)) return other(e);
    if (e.isTrusted && times[e.type]++) other(e);
    const ok = !s.ended && path.includes(k.root) && k.say() === k.was &&
      s.kept.does(control) === k.acts[a.nth] && !path.some(x => x.localName && s.kept.submits(x));
    seen.push(ok);
    if (s.at === undefined) s.at = performance.now();
    if (!ok) { e.stopImmediatePropagation(); e.preventDefault(); }
  };
  const listen = (w, kind, f) => w.addEventListener(kind, f, {capture: true, signal: off.signal});
  for (const kind in times) listen(window, kind, look);
  listen(window, 'keydown', other);
  // A frame of another site cannot be listened in, but a press there takes
  // the focus from the page.
  listen(window, 'blur', e => {
    if (e.target === window && document.hasFocus() && /^i?frame$/i.test(document.activeElement?.localName)) other(e);
  });
  const within = w => {
    for (let i = 0; i < w.frames.length; i++) {
      try { for (const kind of ['keydown', ...Object.keys(times)]) listen(w.frames[i], kind, other); } catch { continue; }
      within(w.frames[i]);
    }
  };
  within(window);
  s.reached = () => seen.length > 0 && seen.every(Boolean);
  s.let_go = () => off.abort();
  return performance.now();
}"""


def _now() -> float:
    """The time a press and what it brings are told apart by. The monotonic
    clock moves about every 16 ms on Windows before Python 3.13, which put a
    tab before the press that opened it, so this is the finer one."""
    return time.perf_counter()


class _Held:
    """One control, of a statement's own row or with no row a page arrow, held
    as it was read, with its presses looked at (_GUARD_JS) until let_go."""

    def __init__(self, seen, row: Optional[int], nth: int, css: str, what: str):
        self.seen, self.css, self.what, self.was_reached = seen, css, what, False
        # When the press came, by this machine's clock and never later than
        # it was. The page's own clock is set against it at each look.
        self.at, self._ahead = float("inf"), float("-inf")
        at = {"row": row, "nth": nth}
        # Looked at first, so a control that becomes another after it is
        # found plain is seen to have.
        self._look(_GUARD_JS, at)
        self.control = seen.evaluate_handle(
            "(s, a) => (a.row === null ? s.kept.turns : s.kept.rows[a.row].controls)[a.nth]",
            at).as_element()

    def _look(self, js: str, arg=None) -> dict:
        asked = _now()
        said = self.seen.evaluate(js, arg)
        now = said["now"] if isinstance(said, dict) else said
        self._ahead = max(self._ahead, asked - now / 1000)
        return said

    def plain(self) -> bool:
        """Whether a press of it, or of anything in it, submits no form and
        leaves for no other site."""
        if _plain(self.control) and self.seen.evaluate(
                "(s, e) => s.kept.within(e)", self.control) is False:
            return True
        self.let_go()
        return False

    def reached(self) -> bool:
        """Whether a press has reached it, and each as it was read. A page
        that cannot say any more is taken as it last said."""
        try:
            said = self._look("(s) => ({ok: s.reached(), at: s.at ?? null, now: performance.now()})")
            self.was_reached = said["ok"] is True
            if said["at"] is not None:
                self.at = said["at"] / 1000 + self._ahead
        except Exception:
            pass
        return self.was_reached

    def alone(self) -> bool:
        """Whether nothing else was pressed in the tab or its frames since
        the press. A page that cannot say is one the press was not alone in."""
        try:
            return self.seen.evaluate("(s) => !s.others") is True
        except Exception:
            return False

    def end(self) -> None:
        """Keep every further press of it from the page."""
        try:
            self.seen.evaluate("(s) => { s.ended = true; }")
        except Exception:
            pass

    def let_go(self) -> None:
        try:
            self.seen.evaluate("(s) => s.let_go()")
        except Exception:
            pass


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


def _wait_for_table(page, settle: bool, heard=None) -> dict:
    """The table once it shows rows, and with `settle` once they have held
    still for SETTLE_MS. When a list request is still open, wait up to the
    same deadline before taking the rows that are already there."""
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
                     "picker": False, "count": None, "older": False, "pages": [], "page": None,
                     "bar": None, "miscount": False}
        now = time.monotonic()
        if any(t["rows"] for t in state["tables"]):
            if state != last:
                if last is None:
                    deadline = max(deadline, now + (SETTLE_MS + _POLL_MS) / 1000)
                last, since = state, now
            if not settle or now - since >= SETTLE_MS / 1000:
                if heard is None or not heard.pending:
                    return state
                if now >= deadline:
                    heard.timed_out = True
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
    if looks_signed_out(page):
        raise SessionExpired(SIGNED_OUT)
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Santander prompt in the browser, then run this again.")
    if which_list(page) == kind and not again:
        return
    address = URLS[kind]
    if not is_safe_url(address):
        raise ListStopped("The statements address is not Santander's, so it was not opened.")
    # A list request of the page being left is canceled as it is left.
    with _ListRequests(page, new_only=True) as heard:
        failed = _load_list(page, kind, address)
    if failed is None and not heard.failed:
        return
    if failed or heard.failed or heard.pending:
        raise ListStopped("The %s statements page opened and its list could not be read. Look at it "
                          "in the browser, then run this again." % FILED_UNDER[kind].lower(),
                          "the page could not be read")
    raise NoList(
        "The %s statements page opened and showed no list. If you have no such account, take "
        "\"%s\" out of \"statement_pages\" in config.json." % (FILED_UNDER[kind].lower(), kind),
        "the page showed no list")


# The address of one statement's PDF or document, under the list's own.
_ONE_STATEMENT = re.compile(r"/statements?/(?:[^/]*\d[^/]*/(?:pdf|documents?)|[^/]+\.pdf)/?$", re.I)


class _ListRequests:
    """The page's own requests for its list while it is opened or read, as a
    with block. Keep each request until it finishes or is lost, and remember
    an error even if a later request succeeds. With `new_only`, one that began
    before this listened is not heard."""

    def __init__(self, page, new_only: bool = False):
        self.page, self.failed, self.timed_out = page, False, False
        self.new_only, self.pending, self.seen = new_only, set(), set()
        self.started, self.overlapped_turn = 0, False
        # How many list requests each page turn made, in order.
        self.turns = []

    def __enter__(self):
        self.page.on("request", self._started)
        self.page.on("response", self._answered)
        self.page.on("requestfinished", self._finished)
        self.page.on("requestfailed", self._lost)
        return self

    def __exit__(self, *_):
        self.page.remove_listener("request", self._started)
        self.page.remove_listener("response", self._answered)
        self.page.remove_listener("requestfinished", self._finished)
        self.page.remove_listener("requestfailed", self._lost)

    @staticmethod
    def _is_list(request) -> bool:
        return (request.resource_type in ("xhr", "fetch") and is_safe_url(request.url)
                and re.search(r"/statements?(/|$)", urlsplit(request.url).path, re.I) is not None
                # One statement's own PDF or document is not the list.
                and not _ONE_STATEMENT.search(urlsplit(request.url).path))

    def _heard(self, request) -> bool:
        return self._is_list(request) and (not self.new_only or request in self.seen)

    def _started(self, request) -> None:
        if self._is_list(request):
            self.pending.add(request)
            self.seen.add(request)
            self.started += 1
        elif request.redirected_from and self._heard(request.redirected_from):
            # A redirect target comes in as a new request.
            self.failed = True

    def _answered(self, response) -> None:
        if response.status >= 400 and self._heard(response.request):
            self.failed = True

    def _finished(self, request) -> None:
        self.pending.discard(request)

    def _lost(self, request) -> None:
        self._finished(request)
        if self._heard(request):
            self.failed = True


def _load_list(page, kind: str, address: str) -> Optional[bool]:
    """None once the page at `address` shows its list, or whether it failed
    rather than show none."""
    try:
        # A page behind another tab may not draw itself until it is shown,
        # and Playwright calls every tab visible, so this is not asked first.
        page.bring_to_front()
        answer = page.goto(address, wait_until="domcontentloaded", timeout=45000)
        failed = answer is not None and answer.status >= 400
    except Exception:
        raise ListStopped("Could not open Santander's statements page.") from None
    shown, deadline = False, time.monotonic() + OPEN_WAIT_MS / 1000
    while time.monotonic() < deadline:
        shown = which_list(page) == kind
        if looks_signed_out(page):
            raise SessionExpired(SIGNED_OUT)
        if shown:
            break
        page.wait_for_timeout(_POLL_MS)
    if looks_signed_out(page):
        raise SessionExpired(SIGNED_OUT)
    if detect_security_challenge(page):
        raise ListStopped("Resolve the Santander prompt in the browser, then run this again.")
    if shown:
        return None
    try:
        # A list that is there and could not be told is not a missing one.
        return failed or any(t["kind"] == kind and t["rows"] for t in _read(page)["tables"])
    except Exception:
        return True


def _documents(page, settle: bool = False):
    """([(row place, document)], what _read read), or a stop. A row that does
    not read as expected stops the list rather than be passed over."""
    state = _wait_for_table(page, settle)
    return _documents_of(state), state


def _documents_of(state) -> list:
    tables = [t for t in state["tables"] if t["rows"]]
    if len(tables) != 1:
        raise ListStopped("The page shows more than one statements table, so it is not "
                          "known which to read.")
    table = tables[0]
    if table["kind"] == BANK:
        return _bank_documents(state, table)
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
        # One with no STATUS is no document yet, and collect_documents says so.
        if row["status"]:
            found.append((row["place"], {"title": row["status"], "date": date,
                                         "document_id": row["id"], "listed_account": ""}))
    return found


# What the bank list's link says after the document's own name.
_AFTER_TITLE = re.compile(r"\s*Document\s+(PDF|TXT)\s*$", re.I)


def _pdf_actions(row) -> list:
    """The row's PDF controls, those that say so before those whose icon's
    name does, and one the page has turned off only where no other is."""
    said = [a for a in row["actions"] if is_pdf_control(a["said"])]
    found = said or [a for a in row["actions"]
                     if not a["said"] and is_pdf_control(a["named"])]
    return [a for a in found if not a["off"]] or found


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
            raise ListStopped("Two statements have the same date, name and account.", twice=[document])
        seen.add(tuple(document.values()))
        found.append((row["place"], document))
    return found


def _arrow_acts(*names: str) -> bool:
    """Whether a page control names an action. That it is disabled is none."""
    return names_action(re.sub(r"(dis|en)abled", " ", " ".join(names), flags=re.I))


def _of_a_pager(mark) -> bool:
    """Whether a control says it belongs to a pager, an arrow either way, the
    first or last page or a number."""
    said = mark["said"] or mark["named"]
    return not _arrow_acts(mark["said"], mark["named"]) and (
        any(is_page_turn(said, way, icon=not mark["said"]) for way in _TURN)
        or bool(re.search(r"^\d+$|[»«|]|>>|<<|(?<![a-z])(first|last|double)(?![a-z])", said, re.I)))


def _arrows(state, way: str) -> list:
    """The controls that say they turn the page `way`, in a pager or an arrow
    of this table's own that stands with nothing but a pager's controls. None
    of them names an action in its words, its names or its icon's. Only
    exactly one is ever pressed."""
    turns = [t for t in state["turns"] if not t["foreign"]
             and not _arrow_acts(t["said"], t["named"], t["id"])
             and (t["beside"] is None or not _arrow_acts(t["beside"]["text"])
                  and all(_of_a_pager(o) for o in t["beside"]["others"]))]
    return [t for t in turns if is_page_turn(t["said"], way)] or [
        t for t in turns if not t["said"] and is_page_turn(t["named"], way, icon=True)]


def _pages_beyond(state) -> Optional[bool]:
    """Whether a pager gives a page after the one that shows, or None when it
    holds a control that is not understood, a number with no telling which
    page shows say. With no arrow back to press, the first page shows."""
    if state["further"]:
        return True
    numbers = [p["number"] for p in state["pages"] if p["number"] is not None]
    if state["page"]:
        if any(n > state["page"] for n in numbers):
            return True
    elif any(n > 1 for n in numbers):
        return None if any(not t["off"] for t in _arrows(state, "prev")) else True
    for p in state["pages"]:
        said = p["said"] or p["named"]
        if not (p["number"] is not None or is_page_turn(said, "prev", icon=not p["said"])
                or re.search(r"(?<![a-z])first(?![a-z])|«|<<|\|\s*[<‹]", said, re.I)):
            return None
    return False


def _turn(page, way: str, sure: bool = True, again: bool = False, heard=None) -> bool:
    """Turn the bank list one page `way`. False when there is no such page,
    which a shorter page, an arrow turned off or the list's own count says.
    Without `sure` a full page with no arrow to a next one is taken as the last,
    and so is one whose arrow does nothing while the page says it goes on.
    NotReadWhole when the list goes on, or may, and no one arrow leads there."""
    arrow, state, held = None, None, None

    def find():
        """The arrow as the page shows it now, or None."""
        nonlocal arrow, state, held
        _wait_for_table(page, settle=False)
        state, seen = _hold(page)
        now = _arrows(state, way)
        if len(now) != 1 or now[0]["off"] or (arrow and now[0]["tag"] != arrow["tag"]):
            return None
        arrow = now[0]
        if held:
            held.let_go()
        # By its own tag, since a link and the icon in it can share one box.
        held = _Held(seen, None, arrow["at"], arrow["tag"], "the list's own %s page arrow" % way)
        if not held.plain():
            raise NotReadWhole("The statements list's page arrow would submit a form or leave "
                               "Santander, so it was not pressed and the list is not read whole.",
                               "the page control is no plain control")
        return held.control

    control = find()
    rows = next((t["rows"] for t in state["tables"] if t["rows"]), None)
    if rows is None:
        raise ListStopped("The statements list went away while it was read.")
    count = state["count"]
    goes_on = bool(count) and (count["last"] < count["total"] if way == "next"
                               else count["first"] > 1)
    bar = state["bar"]
    if way == "prev" and bar and bar["first"] == 1:
        return False
    if way == "prev" and (bar["first"] if bar else state["page"] or 1) > 1:
        goes_on = True
    beyond = _pages_beyond(state) if way == "next" else False
    if control is None:
        these, other = _arrows(state, way), _arrows(state, "prev" if way == "next" else "next")
        if goes_on:
            raise NotReadWhole("The statements list says it has a further page, and no one arrow "
                               "leads to it, so the list is not read whole.",
                               "the count says there is another page")
        if beyond:
            raise NotReadWhole("The statements list gives a further page by its number, and no "
                               "arrow leads to it, so the list is not read whole.",
                               "the pages go on after this one")
        if len(these) == 1 or count and way == "next":
            return False        # turned off or counted, so the list ends here
        if beyond is None:
            raise NotReadWhole("The statements list has page controls that were not recognized, "
                               "so it is not known to be read whole. Run diagnose with this page "
                               "open, which writes how they are built.",
                               "the page controls were not recognized")
        # A short page is the last, and an arrow may be drawn only where it leads on.
        if len(rows) < PAGE_SIZE and (way == "next" or not these):
            return False
        if not these and (bar or len(other) == 1 and not other[0]["off"]):
            if not again:
                # It may not be drawn yet, so the page is read once more.
                _wait_for_table(page, settle=True)
                return _turn(page, way, sure, again=True, heard=heard)
            if way == "prev" or not sure or bar:
                return False    # the bar has an arrow to a next page where there is one
        raise NotReadWhole("The statements list may have a further page, and its arrow was not "
                           "recognized, so the list is not read whole. Run diagnose with this "
                           "page open, which writes how the arrow is built.",
                           "several next page controls" if these else "no next page control was known")
    before = [(r["title"], r["account"], r["date"]) for r in rows]
    started = heard.started if heard is not None else 0
    was_pending = heard is not None and bool(heard.pending)
    try:
        with _Watched(page, "page the table", own=lambda: held) as watched:
            pressing.click_when_clear(page, control, watched.until_ended(find), limit_ms=LOADING_MS, css=held.css,
                                      what=held.what, words=words_for("Santander Bank"),
                                      step="page the table")
            if not held.reached():
                raise pressing.no_answer(
                    "page the table", "the page control changed as it was pressed",
                    "The list's page arrow changed as it was pressed, so the press was kept from "
                    "the page.")
            deadline = time.monotonic() + LIST_WAIT_MS / 1000
            while time.monotonic() < deadline:
                page.wait_for_timeout(_POLL_MS)
                watched.stop_if_refused("The list's page arrow")
                now = _wait_for_table(page, settle=True)
                rows = [t for t in now["tables"] if t["rows"]][0]["rows"]
                if [(r["title"], r["account"], r["date"]) for r in rows] != before:
                    return True
    finally:
        held.let_go()
        # One request is the turn's own, where the bank pages its list, and
        # its failure is heard by itself. One open at the press or a second
        # one is a refresh. So is a turn that asks when another turn did
        # not: a list the bank pages asks on every turn and one the browser
        # pages on none, so a lone request on one turn of several is a
        # refresh, whichever page it changed (review). One the first page
        # shows is also told by reading it again at the end.
        if heard is not None:
            heard.turns.append(heard.started - started)
            if was_pending or heard.started - started > 1 or len(set(heard.turns)) > 1:
                heard.overlapped_turn = True
    if goes_on or beyond or bar:
        if not sure:
            return False
        raise NotReadWhole("The statements list says it has a further page, and its arrow did not "
                           "lead there, so the list is not read whole.",
                           "the list did not change its page")
    if way == "next" and len(before) < PAGE_SIZE:
        return False            # a short page is the last, its arrow drawn as if it were not
    raise ListStopped("The statements list did not turn its page.", "the list did not change its page")


def _to_first_page(page, heard=None) -> None:
    for _ in range(MAX_PAGES):
        if not _turn(page, "prev", heard=heard):
            return
    raise ListStopped("The statements list has more pages than expected.")


def _find(page, wanted: dict) -> None:
    """Show the page of the list that holds one document, turning the bank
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
            if sum(doc == wanted for _, doc in _documents(page)[0]) == 1:
                return
            # A page that may not be the last ends the search as the last does,
            # since the statement can be on one before it.
            if wanted["document_id"] or not _turn(page, "next", sure=False):
                break
        if wanted["document_id"]:
            break
    raise ListStopped("The statement is no longer in the list as it was read.")


def _stop_for_a_twin(page, wanted: dict) -> None:
    """Stop when the next page or the one before shows the statement too, as
    one that came to the list since it was read can. Statements of one date
    stand together, so a page is turned only where the last or the first row
    has its date, and only by an arrow that can be pressed."""
    for way, back in (("next", "prev"), ("prev", "next")):
        found, state = _documents(page)
        if (wanted["document_id"] or found[-1 if way == "next" else 0][1]["date"] != wanted["date"]
                or [arrow["off"] for arrow in _arrows(state, way)] != [False]
                or not _turn(page, way, sure=False)):
            continue
        if any(doc == wanted for _, doc in _documents(page)[0]):
            raise ListStopped("Two statements have the same date, name and account.",
                              "a statement shows on two pages", [wanted])
        if not _turn(page, back, sure=False):
            raise ListStopped("The statements list did not turn back to its page.")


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
                      turn_pages: bool = True, asked=lambda date: True, heard=None) -> Listed:
    """_collect, with the page's own requests for its list heard to the end,
    as the rows settle and the pages turn."""
    with (nullcontext(heard) if heard is not None else _ListRequests(page)) as heard:
        out = _collect(page, keep, config, turn_pages, asked, heard)
        if heard.pending and not (out.unread or heard.failed or heard.timed_out):
            # A request made after the last read can still change the list.
            _wait_for_table(page, settle=True, heard=heard)
            if not (heard.failed or heard.timed_out):
                out = _collect(page, keep, config, turn_pages, asked, heard)
    if heard.failed:
        out.unread = out.unread or NotReadWhole(
            "The statements list asked Santander for its statements while it was read, and that "
            "request failed or went to another address, so the list is not read whole.",
            "the page could not be read")
    elif heard.timed_out or heard.pending:
        out.unread = out.unread or NotReadWhole(
            "Santander was still loading statements after the wait, so the list is not read whole.",
            "a request for the list was still open")
    elif heard.overlapped_turn:
        out.unread = out.unread or NotReadWhole(
            "Santander was loading statements while the list turned a page, so the list is not "
            "read whole. Run this again.", "the list was still loading when the page changed")
    return out


def _collect(page, keep, config, turn_pages, asked, heard) -> Listed:
    """Every statement of the list the tab shows, the bank list page by page,
    or with `turn_pages` false only the page that shows, with nothing
    pressed. A part that cannot be read is noted in `unread` and the rest is
    kept. A download reads the list again, and still stops when its row no
    longer matches. `keep` may go by whole years, and `asked` says whether a
    date is one asked for to the day."""
    out, totals = Listed(), set()
    # Told once the table holds still, since one drawn anew is empty a moment.
    bank = any(t["kind"] == BANK for t in _wait_for_table(page, settle=True)["tables"] if t["rows"])

    bars = []

    def astray(state) -> bool:
        """Whether the list counts other rows than it shows, or its bar does
        not go on from the page before."""
        bar = state["bar"]
        return state["miscount"] or turn_pages and (
            bar["first"] != len(out) + 1 if bar else any(bars))

    def blank(state) -> int:
        """How many mortgage rows of the dates asked for show no STATUS."""
        return sum(t["kind"] == MORTGAGE and not row["status"] and asked(parse_date(row["date"]))
                   for t in state["tables"] for row in t["rows"])

    def read() -> list:
        found, state = _documents(page, settle=True)
        if heard.pending and not heard.timed_out:
            _wait_for_table(page, settle=True, heard=heard)
            found, state = _documents(page, settle=True)
        deadline = time.monotonic() + LIST_WAIT_MS / 1000
        while blank(state) and time.monotonic() < deadline:
            # Its icon may still be on its way.
            found, state = _documents(page, settle=True)
        if astray(state):
            # A row may still be on its way, so the page is read once more.
            page.wait_for_timeout(SETTLE_MS)
            found, state = _documents(page, settle=True)
        bars.append(state["bar"])
        if blank(state):
            out.unread = NotReadWhole(
                "%d document(s) in the mortgage list show no STATUS this app can read, so they "
                "were left out and the list is not read whole." % blank(state),
                "a row showed no status")
        if astray(state):
            out.unread = out.unread or NotReadWhole(
                "The statements list counts other rows than it shows, so it is not read whole.",
                "the count says there are other statements")
        if state["count"]:
            totals.add(state["count"]["total"])
        if state["older"]:
            out.unread = out.unread or NotReadWhole(
                "The statements list has a show-more control, which this app does not press, so "
                "the list is not read whole.", "a control shows more statements")
        if bank and state["picker"]:
            out.unread = out.unread or NotReadWhole(
                "The statements list has a filter that does not stand at All, for an account or "
                "a time say, and this app does not press it, so the list is not read whole.",
                "the bank list has a filter")
        return [doc for _, doc in found]

    # The list's requests made so far. A later one came as the pages turned.
    heard_before = heard.started
    if bank and turn_pages:
        try:
            _to_first_page(page, heard=heard)
        except NotReadWhole as error:
            out.unread = error
    try:
        out += read()
    except NotReadWhole as error:
        out.unread, out.closed = error, True
        return out
    first = list(out)
    if bank and turn_pages:
        for _ in range(MAX_PAGES):
            try:
                if not _turn(page, "next", heard=heard):
                    break
            except NotReadWhole as error:
                out.unread = error
                break
            more = read()
            twice = [doc for doc in more if doc in out]
            if twice:
                raise ListStopped("A statement shows on two pages of the list, so it was not "
                                  "read whole. Run this again.", "a statement shows on two pages", twice)
            out += more
        else:
            raise ListStopped("The statements list has more pages than expected.")
        if totals - {len(out)} and not out.unread:
            # A page passed over, say, where an arrow turned two at once.
            out.unread = NotReadWhole(
                "The statements list counts other than the %d read, so the list is not read "
                "whole." % len(out), "the count says there are other statements")
        try:
            _to_first_page(page, heard=heard)
            if not out.unread and heard.started != heard_before:
                _wait_for_table(page, settle=True, heard=heard)
                if [doc for _, doc in _documents(page, settle=True)[0]] != first:
                    out.unread = NotReadWhole(
                        "The statements list changed while it was read, so it is not read whole. "
                        "Run this again.", "the first page changed")
        except NotReadWhole as error:
            out.unread = out.unread or error
    if keep is not None:
        out[:] = [doc for doc in out if keep(doc["date"])]
    return out


# ---------------------------------------------------------------------------
# One statement's PDF
# ---------------------------------------------------------------------------
DOWNLOAD_WAIT_MS = 45000
# How long a press waits for the page to be still before it is made all the same.
STILL_WAIT_MS = 10000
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


def _link_of(page, wanted: dict, first: bool = True) -> Optional[_Held]:
    """The one control of one document on the page that shows, every check
    made, or None when it is turned off. Only the `first` look at it turns to
    the pages beside it."""
    _find(page, wanted)
    if first:
        _stop_for_a_twin(page, wanted)
    if not is_safe_control(wanted["title"]):
        raise ListStopped("The statement's row does not read like a statement.")
    # The row is found by what it says in the same look its control is taken
    # from, since the list can draw its rows in another order at any time.
    state, seen = _hold(page)
    places = ([place for place, doc in _documents_of(state) if doc == wanted]
              if any(t["rows"] for t in state["tables"]) else [])
    if len(places) != 1:
        raise ListStopped("The statement's row moved before it was pressed.",
                          "the row moved before the press")
    row = next(r for t in state["tables"] if t["rows"] for r in t["rows"]
               if r["place"] == places[0])
    if wanted["document_id"]:
        if not is_statement_link(row["id"], wanted["document_id"]):
            raise ListStopped("The statement's link changed.")
        return _plain_or_stop(_Held(seen, places[0], 0, CONTROL, "the statement's own ID"))
    actions = _pdf_actions(row)
    if len(actions) != 1 or actions[0]["off"]:
        return None
    # By its own tag, since a link and the icon in it can share one box.
    return _plain_or_stop(_Held(seen, places[0], actions[0]["nth"], actions[0]["tag"],
                                "the statement's own PDF icon"))


def _plain_or_stop(held: _Held) -> _Held:
    if not held.plain():
        raise ListStopped("The statement's control would submit a form or leave Santander, so it "
                          "was not pressed.", "the statement control is no plain control")
    return held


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
        try:
            return intake.body(answer), int(answer.status)
        finally:
            answer.dispose()        # or the browser keeps every PDF
    except intake.TooLarge:
        raise
    except Exception as e:
        log.info("asking for the statement's PDF failed (%s)", type(e).__name__)
        return b"", 0


def _host(url: str) -> str:
    m = re.match(r"(?:blob:)?https?://([^/:?#]+)", url or "")
    return m.group(1) if m else ""


def _acts(url: str) -> bool:
    """Whether a form's address, in its path or its query, names an action. A long value with a digit in it is a token
    and is not read as words."""
    parts = re.sub(r"^\w+://[^/?#]*|#.*", "", url or "").split("?", 1)
    asked = [x for pair in parse_qsl("".join(parts[1:]), keep_blank_values=True) for x in pair
             if not (len(x) > 24 and re.search(r"\d", x))]
    return any(names_action(x) for x in [unquote(parts[0]), *asked])


# The two names in the form of the PDF icon that read like an action's and are
# none, as its first owner's run gave them (#354).
_NO_ACTION = {"authenticationType", "dse_applicationName"}
# The two fields that say what that form does, and why a word of moving money
# or of changing a setting in either refuses it.
_STEPS = {"dse_operationName": ("the operation of the form is about money",
                                "the operation of the form is about settings"),
          "dse_nextEventName": ("the next step of the form is about money",
                                "the next step of the form is about settings")}


def _why_not(kind: str, body: bytes) -> str:
    """Why a form is not let through, in this app's own words, or "". The
    names of its fields are read, and the values of the two in _STEPS, for a
    word of moving money or of changing a setting alone. The real ones are
    not known and may say submit or confirm, so those pass. No value is
    kept."""
    text = body.decode("utf-8", "replace")
    if "multipart/" in kind:
        fields = re.findall(r'(?im)^content-disposition:[^\r\n]*?\bname="([^"\r\n]*)"[^\r\n]*'
                            r'(?:(?:\r\n[^\r\n]+)*\r\n\r\n([^\r\n]*))?', text)
    elif "text/plain" in kind:
        fields = [line.partition("=")[::2] for line in text.splitlines()]
    else:
        fields = parse_qsl(text, keep_blank_values=True)
    # Unless both steps are there to look at, the two names are held to the
    # same as any.
    passed = _NO_ACTION if set(_STEPS) <= {name for name, _ in fields} else ()
    if any(names_action(name) for name, _ in fields if name not in passed):
        return "the press would send a form to an action"
    return next((why for name, value in fields if name in _STEPS
                 for act, why in zip((MONEY_CONTROL_RE, SETTINGS_CONTROL_RE), _STEPS[name])
                 if act.search(_apart(value))), "")


class _Watched:
    """The pages the browser loads while one control is pressed, each paused
    by the browser and answered here, redirects too, which Playwright's own
    routes are never asked about. Used as a with block around the press, and
    for nothing slow, since every tab's next page waits for its answer.

    The browser gives each load the id of the tab that makes it, and gives
    each tab the tab that opened it. So a load is the press's own when the
    statements tab makes it, or a tab that is new since and that the
    statements tab opened once the press has reached its control.
    Those two go to Santander's hosts alone, and a form they send goes
    nowhere an action is named (_acts). What a form holds is read only for
    the one tab the press opened, and only the names of its fields and what
    two of them say the form does (_why_not). Every
    other load goes on as it was, and nothing of it is looked at but whose it
    is. The tabs the press opened are closed at the end, by the browser's own
    name for them, since Playwright never hears of one whose first load was
    canceled.

    Only the new tab could be paused instead, by attaching to each as it
    opens, and that missed its first load or a redirect in a third of the tries
    or more, in Chromium and in Edge.

    `own` gives the control as it is held (_Held). With `take` the first load
    of the one tab the press opened is canceled and kept in `held`. A tab
    that opened before the press is none of its own, however late it loads,
    and is let be. With two
    tabs it cannot be told which is the statement's, so both go on, and
    `unknown` counts them. `children` holds every tab the press opened, to
    the end of the cleanup.

    Every download of an address comes by here as a load too, a link's with
    a download attribute included. The browser does not say which load a
    download is of, so the answer to each load here that is no page is given
    a file name of its own, by the browser's id for the load, and the
    download says it back (`brought`)."""

    def __init__(self, page, step: str, own=None, take: bool = False):
        self.page, self.step, self.own, self.take = page, step, own, take
        self.children, self.ended = set(), False
        self.held, self.off_site, self.refused = [], [], []
        self.unknown = self.unanswered = 0
        self.session, self.mine, self.before = None, "", set()
        self.born, self.new = {}, []    # when each tab opened, and what it was
        self.sent, self.names = {}, {}  # when each load began, by its id and its file's name

    def __enter__(self):
        try:
            own = self.page.context.new_cdp_session(self.page)
            try:
                self.mine = own.send("Target.getTargetInfo")["targetInfo"]["targetId"]
            finally:
                own.detach()
            self.session = self.page.context.browser.new_browser_cdp_session()
            self.session.on("Target.targetCreated", self._born)
            self.session.send("Target.setDiscoverTargets", {"discover": True})
            self.before = {t["targetId"] for t in self._tabs()}
            self.session.on("Fetch.requestPaused", self._answer)
            self.session.send("Fetch.enable", {"patterns": [
                {"urlPattern": "http*", "resourceType": "Document"}]})
        except Exception as e:
            log.info("the browser's tabs could not be watched (%s)", type(e).__name__)
            self._detach()
            raise pressing.NotPressed(self.step, "the list of open tabs could not be read", [
                "The browser would not say which tab loads what, so nothing was pressed.",
                pressing.AGAIN]) from None
        return self

    def __exit__(self, kind, error, trace):
        try:
            for _ in range(10):
                left = self.opened()
                if not left:
                    break
                for tab in left:
                    close_target(self.session, tab["targetId"])
                self.page.wait_for_timeout(100)
        except Exception as e:
            log.info("a tab the press opened may be left (%s)", type(e).__name__)
        if self.ended and not isinstance(error, KeyboardInterrupt):
            raise pressing.no_answer(
                self.step, "a load could not be let go on",
                "A page of the browser could not be let go on, so the run stopped looking at "
                "its tabs at once and nothing was saved.")
        # Every tab would go on waiting for an answer, so the run ends with it.
        if not self._detach() and not isinstance(error, (SystemExit, KeyboardInterrupt)):
            raise pressing.no_answer(
                self.step, "the browser could not be let go",
                "The browser may still hold back the pages you open, so close its window and "
                "sign in again before the next run.")

    def _detach(self) -> bool:
        try:
            if self.session is not None:
                self.session.detach()
                self.session = None
            return True
        except Exception as e:
            log.info("the browser's session could not be ended (%s)", type(e).__name__)
            return False

    def _tabs(self) -> list:
        return [t for t in self.session.send("Target.getTargets")["targetInfos"]
                if t.get("type") == "page"]

    def opened(self) -> list:
        """The tabs the press opened, as the browser lists them."""
        if self.session is None:
            return []
        found = [t for t in self._tabs() if self._is_own(t)]
        self.children.update(t["targetId"] for t in found + self.new if self._is_own(t))
        return found

    def _born(self, event) -> None:
        self.born.setdefault(event["targetInfo"]["targetId"], _now())
        self.new += [event["targetInfo"]] * (event["targetInfo"].get("type") == "page")

    def _since(self) -> float:
        """When the press reached its control, or never."""
        if self.own is None:
            return float("-inf")
        held = self.own()
        return held.at if held.was_reached or held.reached() else float("inf")

    def _is_own(self, tab) -> bool:
        """Whether the statements tab opened this one, and after the press."""
        if tab["targetId"] in self.before or tab.get("openerId") != self.mine:
            return False
        return self.born.setdefault(tab["targetId"], _now()) >= self._since()

    def _note(self, event, came: float) -> None:
        """Keep when a load was asked for, a redirect's as its first one's,
        and as long ago when that one was not seen."""
        first = event.get("redirectedRequestId")
        self.sent[event["requestId"]] = self.sent.get(first, float("-inf")) if first else came

    def _give_name(self, event) -> None:
        """Let the answer to a load go on, with a file name of its own when it
        is no page. Whether it is shown or downloaded stays as it was."""
        asked, heads = {"requestId": event["requestId"]}, event.get("responseHeaders") or []
        said = {h["name"].lower(): h["value"] for h in heads}
        if event.get("responseStatusCode") == 200 and "html" not in said.get("content-type", "html"):
            name = "s" + secrets.token_hex(8)
            how = said.get("content-disposition", "").split(";")[0].strip() or "inline"
            try:
                self.session.send("Fetch.continueResponse", dict(asked, responseCode=200, responseHeaders=[
                    h for h in heads if h["name"].lower() != "content-disposition"] + [
                    {"name": "Content-Disposition", "value": '%s; filename="%s.pdf"' % (how, name)}]))
                self.names[name] = self.sent[event["requestId"]]
                return
            except Exception as e:
                log.info("an answer could not be given a name (%s)", type(e).__name__)
        self._go_on(asked, event.get("frameId"))

    def brought(self, download) -> bool:
        """Whether a download is of a load that began after the press."""
        name = (download.suggested_filename or "").rsplit(".", 1)[0]
        return self.names.get(name, float("-inf")) >= self._since()

    def until_ended(self, find):
        """`find`, which finds nothing more to press once the watch ended."""
        def again():
            found = None if self.ended else find()
            return None if self.ended else found
        return again

    def _end(self, frame) -> None:
        """End the watch at once, so no tab waits for it, and the press with
        it. A statements tab that is leaving its page cannot be asked."""
        self.ended = True
        self._detach()
        if self.own and frame != self.mine:
            self.own().end()

    def _answer(self, event) -> None:
        go_on, keep, came = True, None, _now()
        if "responseStatusCode" in event or "responseErrorReason" in event:
            self._give_name(event)
            return
        # A tab that was there before waits for nothing that is asked first.
        if event.get("frameId") == self.mine or event.get("frameId") not in self.before:
            try:
                go_on, keep = self._may_load(event, came)
            except Exception as e:
                self.unknown += 1
                log.info("a load could not be told from another (%s)", type(e).__name__)
        asked = {"requestId": event["requestId"]}
        if go_on:
            if event["requestId"] in self.sent:
                asked["interceptResponse"] = True
            self._go_on(asked, event.get("frameId"))
            return
        try:
            # Aborted leaves a tab on the page it shows.
            self.session.send("Fetch.failRequest", dict(asked, errorReason="Aborted"))
        except Exception as e:
            # It may have gone out, so it is never made a second time.
            self.unanswered += 1
            log.info("a load could not be canceled (%s)", type(e).__name__)
            return
        if keep:
            self.held.append(keep)

    def _go_on(self, asked: dict, frame) -> None:
        for _ in range(2):
            try:
                self.session.send("Fetch.continueRequest", asked)
                return
            except Exception as e:
                log.info("a load could not be let go on (%s)", type(e).__name__)
        self._end(frame)

    def _may_load(self, event, came: float) -> tuple:
        """(whether a paused load goes on, what to keep of it once it is
        canceled). Whose it is, when its tab opened and its address are
        looked at in that order, and what it holds only for the first load
        of the one new tab, where that is to be taken."""
        frame, tab = event.get("frameId"), None
        if frame != self.mine:
            tab = next((t for t in self._tabs() if t["targetId"] == frame), None)
            if tab is None:
                # A frame in a page, a chat window or a download's say.
                self._note(event, came)
                return True, None
            if not self._is_own(tab):
                return True, None
            self.opened()
        self._note(event, came)
        # The statements tab cannot be asked about the press while its own
        # load waits, so its loads are held to these two whenever they come.
        request = event["request"]
        url, method = request["url"], request["method"]
        if not is_safe_url(url):
            self.off_site.append(url)
            return False, None
        if method != "GET" and _acts(url):
            return self._refuse("the press would send a form to an action", url, method)
        if tab is None:
            return True, None
        if len(self.children) != 1 or self.held:
            self.unknown += 1
            return True, None
        if not self.take or tab.get("url") not in (None, "", "about:blank"):
            return True, None
        if method != "GET" and not (method == "POST" and url.startswith(BASE + "/")):
            return self._refuse("the press would send a form to another host", url, method)
        kind, body = "", b""
        if method != "GET":
            try:
                for part in request.get("postDataEntries") or []:
                    # What the parts hold together is held to the limit.
                    body += intake.decode(part.get("bytes"), limit=intake.DOCUMENT_BYTES - len(body))
            except Exception:
                body = b""      # refused below, where let through it would go unread
            kind = next((v for k, v in (request.get("headers") or {}).items()
                         if k.lower() == "content-type"), "")
            if request.get("hasPostData") and not body:
                return self._refuse("what the press would send could not be read", url, method)
            why = _why_not(kind, body)
            if why:
                return self._refuse(why, url, method)
        return False, {"url": url, "method": method, "type": kind,
                       "body": base64.b64encode(body).decode()}

    def _refuse(self, reason: str, url: str, method: str) -> tuple:
        self.refused.append({"reason": reason, "url": url, "method": method})
        return False, None

    def done(self) -> bool:
        """Whether a load came that ends the wait for one."""
        self.opened()
        return bool(self.held or self.off_site or self.refused or self.unknown
                    or self.unanswered or self.ended)

    def stop_if_refused(self, what: str) -> None:
        """Stop when a load of the press's own was refused."""
        if not (self.off_site or self.refused):
            return
        reason = "the press opened another site" if self.off_site else self.refused[0]["reason"]
        stop = pressing.no_answer(
            self.step, reason,
            what + (" led to %s, which was not loaded." % (_host(self.off_site[0]) or "another site")
                    if self.off_site else " would have sent a form, which was not let through."))
        stop.facts = self.facts()
        raise stop

    def facts(self) -> dict:
        """What the press asked for, as counts and the shape of one address."""
        first = (self.held + self.refused)[:1]
        return {"off_site": len(self.off_site), "unknown_tabs": self.unknown,
                "not_canceled": self.unanswered,
                "method": first[0]["method"].lower() if first else "",
                "path": path_shape(first[0]["url"]) if first else ""}


class _Answers:
    """The answers the page's own scripts get while a statement is pressed,
    for a PDF a script makes into a file, whose address says nothing of where
    it came from. Only when each was asked for and came is kept."""

    def __init__(self, page):
        self.page, self.asked, self.came, self.since = page, {}, {}, float("inf")

    def __enter__(self):
        self.since = _now()
        self.page.on("request", self._ask)
        self.page.on("requestfinished", self._come)
        return self

    def __exit__(self, *_):
        self.page.remove_listener("request", self._ask)
        self.page.remove_listener("requestfinished", self._come)

    def _ask(self, request) -> None:
        # A redirect was asked for when its first request was.
        first = request.redirected_from
        self.asked[request] = self.asked.get(first, float("-inf")) if first else _now()

    def _come(self, request) -> None:
        self.came[request] = _now()

    def still(self) -> bool:
        """Whether a press now would not be taken for one that came right
        after such an answer. A little over the second may_be_earlier looks
        back, since it takes the press for no later than it was. One that
        came before it began to listen is read from the page's own timings."""
        return not self.may_be_earlier(_now(), 1.3) and not self._came_unheard(1.3)

    def _came_unheard(self, seconds: float) -> bool:
        """Whether such an answer came in the last `seconds`, as the page's
        timings say. Where they are full, as they note no new one then, or
        cannot be read, as long a time since it began to listen is waited."""
        try:
            came = self.page.evaluate(_CAME_JS, seconds * 1000)
        except Exception:
            came = None
        if came is None:
            return _now() - self.since < seconds
        return any(is_safe_url(url) for url in came)

    def may_be_earlier(self, at: float, before: float = 1) -> bool:
        """Whether a file made since the press at `at` may hold what was asked
        for before it, as any data does that was still on its way then. What
        came in the second before the press counts, as a script may still be
        at it."""
        for request, came in list(self.came.items()):     # response() can bring another
            if (request.resource_type not in ("xhr", "fetch") or not is_safe_url(request.url)
                    or came < at - before or self.asked.get(request, float("-inf")) >= at):
                continue
            try:
                said = request.response()
                # A redirect is no page, whatever kind it gives.
                kind = "" if 300 <= said.status < 400 else (said.headers.get("content-type") or "").lower()
            except Exception:
                kind = ""
            if not re.search(r"html|javascript|css|image|font", kind):
                return True
        return False


# The data the page's own scripts were answered in the last `ms`, or null when
# the timings are full, 250 being the browser's own number.
_CAME_JS = """(ms) => {
  const all = performance.getEntriesByType('resource');
  if (all.length >= 250) return null;
  return all.filter(e => ['fetch', 'xmlhttprequest'].includes(e.initiatorType)
    && performance.now() - e.responseEnd < ms
    && !/html|javascript|css|image|font/i.test(e.contentType || '')).map(e => e.name);
}"""


def download_document(page, title, date, path, *, document_id="",
                      listed_account="") -> Optional[delivery.Delivery]:
    """Press one statement's own ID, or its own PDF icon, once and save the
    PDF. A mortgage's ID begins a download. A bank statement's icon opens a
    new tab, whose request is canceled and made once from the list (_ask).
    What came of putting it at `path` (delivery.place), which is never over a
    file there and may not be ok, or None when the page has the control turned
    off. A press that does not
    bring exactly one PDF from Santander stops the run, and so does anything
    the person presses in the tab meanwhile."""
    wanted = {"title": title, "date": date, "document_id": document_id,
              "listed_account": listed_account}
    own = _link_of(page, wanted)
    if own is None:
        return None         # the page has it turned off
    downloads = []

    def on_download(download):
        # Every one since the press, so a second stops the run.
        if own.reached():
            downloads.append(download)

    def find():
        nonlocal own
        own.let_go()
        again = _link_of(page, wanted, first=False)
        if again is None:
            return None
        own = again
        return own.control

    def still() -> bool:
        """Whether the page is done with its work. "In progress..." goes as
        the answer it waited for comes, and a press right then could not tell
        a file a script makes of that answer from the statement's. A bank
        statement's PDF is told by its tab."""
        return not document_id or (answers.still() and pressing.look(
            page, own.control, own.css).get("state") != "covered")

    def once_still(find):
        """`find`, its control found again after any wait for the page to be
        still. Past STILL_WAIT_MS it is pressed all the same, since a file
        with an address is told by its own load, and any other is judged as
        ever and not saved when it may be an earlier one."""
        deadline = time.monotonic() + STILL_WAIT_MS / 1000
        while True:
            while not still() and time.monotonic() < deadline:
                page.wait_for_timeout(_POLL_MS)
            found = find()
            if found is None or time.monotonic() >= deadline or still():
                return found

    # A mortgage's download may begin in a tab of its own, so that is let load.
    watched = _Watched(page, "save the statement", own=lambda: own, take=not document_id)
    try:
        page.on("download", on_download)
        try:
            with _Answers(page) as answers, watched:
                again = watched.until_ended(find)
                if not still() and once_still(again) is None:
                    return None
                try:
                    pressing.click_when_clear(page, own.control, lambda: once_still(again), css=own.css, what=own.what,
                                              words=words_for("Santander Bank"),
                                              step="save the statement", limit_ms=LOADING_MS)
                except pressing.TurnedOff:
                    return None
                if not own.reached():
                    raise pressing.no_answer(
                        "save the statement", "the row changed as it was pressed",
                        "The statement's row changed as it was pressed, so the press was kept from "
                        "the page and nothing was saved.")
                deadline = time.monotonic() + DOWNLOAD_WAIT_MS / 1000
                while not (downloads or watched.done()) and time.monotonic() < deadline:
                    page.wait_for_timeout(200)
                page.wait_for_timeout(SECOND_WAIT_MS)
                tabs = [t.get("url") for t in watched.opened()]
        finally:
            page.remove_listener("download", on_download)
        # Judged once, on all that came to the end of the cleanup, when nothing
        # more can come and no tab waits for an answer. One asked for before
        # the press is not the statement's, however late it comes. A file a
        # script made has no load to tell it by.
        stray = any(not watched.brought(d) if re.match(r"https?:", d.url or "")
                    else answers.may_be_earlier(own.at) for d in downloads)
        return _save(page, path, watched, downloads, stray, own.alone, tabs)
    finally:
        own.let_go()


def _save(page, path, watched, downloads, stray, alone, tabs) -> delivery.Delivery:
    """Save the one PDF a press brought, or stop and say what came instead."""
    status, held, used = 0, watched.held, not alone()
    if len(downloads) + len(held) == 1 and not (
            watched.off_site or watched.refused or watched.unknown or watched.unanswered
            or len(watched.children) > 1 or stray or used):
        if downloads:
            if not from_santander(downloads[0].url):
                raise pressing.no_answer(
                    "save the statement", "the download came from another site",
                    "The download came from %s and not from Santander, so it was not saved."
                    % (_host(downloads[0].url) or "an address of another kind"))
            with tempfile.TemporaryDirectory() as own:
                copy = Path(own) / "download"
                intake.save_download_as(downloads[0], copy)
                data = intake.read_file(copy)
            return delivery.place(data, path)
        data, status = _ask(page, held[0])
        used = not alone()      # the answer can take a minute
        if status == 200 and data[:5] == PDF and not used:
            # Not known yet, so the log of a run that works says it.
            log.info("the statement's PDF was asked for by %s", held[0]["method"])
            return delivery.place(data, path)
    # What came instead is the one thing a repair needs, in counts for the
    # file, and the site's name for the person alone.
    hosts = sorted({_host(u) for u in [h["url"] for h in held + watched.refused]
                    + watched.off_site + tabs} - {""})
    reason = "the press did not begin one download"
    if watched.off_site:
        reason = "the press opened another site"
    elif used:
        reason = "the page was pressed while a statement was saved"
    elif watched.refused:
        reason = watched.refused[0]["reason"]
    elif watched.unanswered:
        reason = "a new tab could not be canceled"
    elif watched.unknown or len(watched.children) > 1:
        reason = "a new tab could not be matched to the press"
    elif stray:
        reason = "a download could not be matched to the press"
    stop = pressing.no_answer(
        "save the statement", reason,
        ("Something else was pressed in the statements tab, or the tab left its page, while the "
         "statement was taken, so nothing was saved. Leave the window alone while a statement is "
         "taken, then run this again." if used else
         "Pressing the statement did not bring one PDF, so nothing was saved.")
        + (" It opened a page on %s." % ", ".join(hosts) if hosts else "")
        + (" It would have sent a form, which was not let through." if watched.refused else "")
        + (" A new tab began to load, and it could not be told whether it was the statement's, "
           "so it was let alone." if watched.unknown else "")
        + (" It opened %d tabs, and it could not be told which was the statement's."
           % len(watched.children) if len(watched.children) > 1 else "")
        + (" A download came that may have been asked for before this press, so it was not "
           "saved. Wait a moment, then run this again." if stray else "")
        + (" That was answered %d." % status if status else ""))
    stop.facts = {"downloads": len(downloads), "new_tabs": len(watched.children), "dialogs": _dialogs(page),
                  "status": status, **watched.facts()}
    raise stop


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
                left_by_hand=sum(bool(r["status"]) and leaves_alone(r["status"]) for r in t["rows"]))
        tables.append(shape)
    return {"more": state["more"], "filtered": state["filtered"], "picker": state["picker"],
            "count_read": state["count"] is not None or state["bar"] is not None,
            "next_known": len(_arrows(state, "next")) == 1, "page_shown": state["page"] is not None,
            "in_the_pager": len(state["pages"]),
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
