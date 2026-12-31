"""ALL American Express selectors, URLs, and page behavior live here.

When Amex changes its site, repair THIS file only.

SAFETY (this is a credit-card account):
  This module is strictly READ-ONLY. It navigates to the statements / documents
  / year-end-summary / tax areas, reads a list of documents, and downloads the
  PDFs Amex already generated. It must NEVER activate any control that pays a
  bill, transfers a balance, moves money, redeems rewards/points, applies for a
  card or product, disputes a charge, books travel, cancels a card, or changes
  any setting. FORBIDDEN_CONTROL_RE is the guard; a control must ALSO look like
  a document action (SAFE_DOC_CONTROL_RE) before it may be clicked. There is no
  code here that submits a form or confirms a dialog.

  Every press a run makes goes through paperpull_core.pressing, never
  forced. A control is brought to the middle of the window and pressed only
  when it is the thing on top there, and otherwise nothing is pressed and
  the run stops. A forced press once landed on a chat bubble over the last
  Download button, and the presses after it on the chat's suggested
  replies. next_page alone still presses through controls.click_next_page,
  unforced, and nothing calls it.

Amex is a heavy React SPA behind Akamai. The signed-in browser session (opened
by login.bat and attached over CDP) carries the auth, so this module only reads
and clicks document/download controls. Statement PDFs may be plain <a> download
links, may sit behind a period selector, or may be produced by a JSON/PDF
endpoint - collect_download_docs + download_named handle the link case and are
refined against the real DOM via paperpull amex diagnose.
"""
# Site layer verified working against the live site: 2026-08
from __future__ import annotations

import html as _html
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core import pressing
from paperpull_core.dates import last_day as _last_day
from paperpull_core.dates import human_date as _human_date
from paperpull_core.dates import checked as _checked_date
from paperpull_core.controls import click_next_page as _click_next_page
from paperpull_core.words import words_for as _words_for

log = logging.getLogger("amex_docs.site")


def _words():
    """This app's own words for paperpull_core.words, from what its source
    calls it, for saying what covered a control."""
    return _words_for("American Express", sys.modules[__name__])

BASE = "https://global.americanexpress.com"
URLS = {
    "home": "https://www.americanexpress.com/",
    "login": "https://www.americanexpress.com/en-us/account/login/",
    "dashboard": f"{BASE}/dashboard",
    # Document-area candidates (Amex moves these around). goto_documents tries
    # each; if none render a list, it uses whatever page is open.
    "statements": f"{BASE}/activity/statements",
    "documents": f"{BASE}/activity/document-center",
    "year_end": f"{BASE}/spending-report",
    "tax": f"{BASE}/activity/statements",
}

LOGIN_URL_MARKERS = ["/login", "/logon", "/signin", "/sign-in", "/auth",
                     "/mfa", "/verification", "/challenge", "myca/logon"]

# ---------------------------------------------------------------------------
# HARD SAFETY GUARD - never click anything matching this. Tuned for a
# credit-card account.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    r"(pay\b|pay\s+bill|make\s+a?\s*payment|autopay|auto\s*pay|"
    r"balance\s+transfer|transfer|withdraw|deposit|wire\b|move\s+money|"
    r"send\b|redeem|reward|points\b|membership\s+rewards|cash\s*back\b|"
    r"apply|apply\s+now|add\s+card|add\s+account|link\s+(bank|account)|"
    r"dispute|report\s+(fraud|lost|stolen)|book\b|travel\b|reservation|"
    r"cancel|close\s+account|activate|replace\s+card|lock\b|freeze\b|"
    r"enable|disable|\bchange\s+|\bedit\s+|\bupdate\s+|set\s+up|manage\b|"
    r"delete|remove|beneficiar|password|username|"
    r"enroll|subscribe|upgrade|offer\b|refer\b|"
    r"confirm|continue|next\b|agree|accept|authorize|submit)", re.I)

SAFE_DOC_CONTROL_RE = re.compile(
    r"(download|view|open|print|pdf|statement|document|summary|"
    r"year.?end|1099|1098|tax|export)", re.I)

SECURITY_CHALLENGE_MARKERS = [
    "enter the code", "verification code", "6-digit", "one-time code",
    "two-factor", "two-step", "authenticator", "confirm your identity",
    "verify your identity", "we sent a code", "we'll send", "check your email",
    "check your phone", "your session has expired", "log back in",
    "are you a robot", "captcha", "let's confirm it's you", "unusual activity",
]

RATE_LIMIT_MARKERS = [
    "too many requests", "rate limit", "try again later",
    "temporarily unavailable", "http error 429", "unusual traffic",
    "access denied", "reference #",
]

# ---------------------------------------------------------------------------
# Fallback selectors (repair after diagnose)
# ---------------------------------------------------------------------------
FALLBACK = {
    "doc_row": ("table tbody tr, [role='row'], [class*='statement-row'], "
                "[class*='StatementRow'], [class*='document'], "
                "[data-testid*='statement'], [data-testid*='document'], "
                "[data-test-id*='statement'], [data-test-id*='document'], "
                "li[class*='statement'], li[class*='document']"),
    "doc_link": ("a[href*='.pdf'], a[href*='statement'], a[href*='document'], "
                 "a[download], button[class*='download'], "
                 "button[aria-label*='download' i]"),
    "download_control": ("a[download], a[href$='.pdf'], "
                         "button:has-text('Download'), "
                         "[aria-label*='Download' i]"),
    "page_ready": ("table, [role='row'], [class*='statement'], "
                   "[class*='document'], main, [role='main']"),
    "next_page": ("a[aria-label*='Next' i], button[aria-label*='Next' i], "
                  "[class*='next']"),
    "period_select": ("select[name*='statement' i], select[name*='period' i], "
                      "select[aria-label*='statement' i], "
                      "[role='combobox'][aria-label*='statement' i]"),
}

# ---------------------------------------------------------------------------
# Date parsing (shared with the other projects)
# ---------------------------------------------------------------------------
DATE_PATTERNS = [
    (re.compile(r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
                r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
                r"Dec(?:ember)?)\.?\s+(\d{1,2}),?\s+(\d{4})", re.I), "mdY"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy_slash"),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?!\d)"), "iso"),
]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MONTH_YEAR_RE = re.compile(
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{4})", re.I)
QUARTER_RE = re.compile(r"\bQ([1-4])\s*[' ]?\s*(\d{4})\b", re.I)
YEAR_RE = re.compile(r"\b(19|20)(\d{2})\b")


def _parse_date_from_page(text: str) -> Optional[str]:
    if not text:
        return None
    for pattern, kind in DATE_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        try:
            if kind == "mdY":
                return f"{int(m.group(3)):04d}-{_MONTHS[m.group(1)[:3].lower()]:02d}-{int(m.group(2)):02d}"
            if kind == "mdy_slash":
                return f"{int(m.group(3)):04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
            if kind == "iso":
                return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        except (KeyError, ValueError):
            continue
    return None


def parse_date(text):
    """The date this provider's page is showing, as YYYY-MM-DD.

    The reading is below, unchanged. This only refuses to believe a result
    that names a day which does not exist, because a reference number is
    shaped like a date and used to be taken for one."""
    return _checked_date(_parse_date_from_page(text), None)


def parse_period_date(text: str) -> Tuple[Optional[str], str]:
    text = text or ""
    exact = parse_date(text)
    if exact:
        return exact, ""
    m = MONTH_YEAR_RE.search(text)
    if m:
        month = _MONTHS[m.group(1)[:3].lower()]
        year = int(m.group(2))
        return f"{year:04d}-{month:02d}-{_last_day(year, month):02d}", m.group(0)
    m = QUARTER_RE.search(text)
    if m:
        q, year = int(m.group(1)), int(m.group(2))
        month = q * 3
        return f"{year:04d}-{month:02d}-{_last_day(year, month):02d}", f"Q{q} {year}"
    m = YEAR_RE.search(text)
    if m:
        year = int(m.group(1) + m.group(2))
        return f"{year:04d}-12-31", str(year)
    return None, ""


# ---------------------------------------------------------------------------
# Session / safety
# ---------------------------------------------------------------------------

def looks_signed_out(page) -> bool:
    url = (page.url or "").lower()
    if any(m in url for m in LOGIN_URL_MARKERS):
        return True
    try:
        if page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        pass
    return False


def detect_security_challenge(page) -> Optional[str]:
    try:
        if page.locator(FALLBACK["doc_row"]).count() > 2:
            return None
    except Exception:
        pass
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    try:
        body = page.locator("body").inner_text(timeout=5000).lower()
    except Exception:
        body = ""
    hay = title + "\n" + body[:1500]
    for m in SECURITY_CHALLENGE_MARKERS:
        if m in hay:
            return f"Security challenge detected: '{m}'"
    for m in RATE_LIMIT_MARKERS:
        if m in hay:
            return f"Possible rate limiting / bot block detected: '{m}'"
    return None


def _forbidden(name: str) -> bool:
    """Whether a control's words say it does what this app never does."""
    if FORBIDDEN_CONTROL_RE.search(name):
        return True
    # The shared core guard is consulted as well as this app's own blocklist.
    # A repo-wide review found each app had drifted its own way and every one
    # of them let settings controls through ("Save Changes", "Document
    # Removal", "Turn off"). Centralizing it means the next gap is fixed once
    # rather than nineteen times.
    try:
        from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
        if SETTINGS_CONTROL_RE.search(name) or AUTH_CONTROL_RE.search(name):
            return True
    except Exception:
        pass
    return False


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if _forbidden(name):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# ---------------------------------------------------------------------------
# Documents page navigation
# ---------------------------------------------------------------------------

# Amex writes a control's test id as data-testid on some pages and as
# data-test-id on others, the PDF statements page of a German account among
# them (#107), so every test id is looked for under both names.
TEST_ID_ATTRS = ("data-testid", "data-test-id")


def _by_test_id(op: str, value: str) -> str:
    """A selector for a test id under either of its names, `op` one of
    =, *=, $= or ^=."""
    return ", ".join("[%s%s'%s']" % (attr, op, value) for attr in TEST_ID_ATTRS)


def _test_ids_of(el) -> List[str]:
    """Every test id an element carries, under either name. An element can
    carry both, and only one of them need be the one looked for."""
    return [tid for tid in (el.get_attribute(attr) for attr in TEST_ID_ATTRS) if tid]


_PDF_LINK_SEL = ", ".join(_by_test_id("=", name) for name in ("goToPdfLinkLg", "goToPdfLinkSm"))
_ACTIVITY_WORDS = re.compile(r"statements?\s*&\s*activity", re.I)
_PDF_LINK_WORDS = re.compile(r"go to pdf statements", re.I)
# A page in another language names its links in its own words, "Kontobewegungen
# & Abrechnungen" and "PDF-Abrechnungen" on a German account, and their
# addresses are the same in every language, each with a query of its own
# (#107). They are looked for by address only where the English Statements &
# Activity link does not show, so an English page is reached as it always was,
# and a tile of the page before, still drawn while the next one loads, is not
# taken for the next page's own link.
_ACTIVITY_HREF = "a[href='/activity'], a[href^='/activity?']"
_STATEMENTS_HREF = "a[href^='/activity/statements']"
_DOWNLOAD_BUTTONS = _by_test_id("*=", "download-button")

_SWITCHER_COMBOBOX_SEL = _by_test_id("=", "simple_switcher_combobox")
_SWITCHER_OPTION_SEL = _by_test_id("^=", "simple_switcher_product_option_")
_SWITCHER_NAME_SEL = _by_test_id("=", "simple_switcher_display_name")
_SWITCHER_NUM_SEL = _by_test_id("=", "simple_switcher_display_number")
_SWITCHER_SELECTED_DISPLAY_SEL = _by_test_id("=", "simple_switcher_selected_option_display")

NO_STATEMENTS_RE = re.compile(
    r"(no\s+statements?\s+(available|found|to\s+display)|"
    r"there\s+are\s+no\s+statements?|"
    r"you\s+have\s+no\s+statements?|"
    r"no\s+documents?\s+available|"
    r"no\s+billing\s+statements?|"
    r"keine\s+(abrechnungen|dokumente|kontoausz[üu]ge)\s+(vorhanden|verf[üu]gbar|gefunden|anzuzeigen)|"
    r"es\s+liegen\s+keine\s+(abrechnungen|dokumente|kontoausz[üu]ge)\s+vor|"
    r"^\s*keine\s+(abrechnungen|dokumente|kontoausz[üu]ge)\s*[\.\!]?\s*$)", re.I)

_STATEMENTS_AREA_SEL = (
    "#table-area, #statements-list, "
    + _by_test_id("*=", "statement") + ", "
    + _by_test_id("*=", "empty") + ", "
    + _by_test_id("*=", "no-statement") + ", "
    + "[class*='empty'], [class*='no-statement'], section#table-area"
)


# A note that paper statements no longer come says nothing of the list on the
# page, in German or in English.
_BY_POST_RE = re.compile(r"\b(per\s+post|by\s+post|by\s+mail|in\s+the\s+mail)\b", re.I)


def _says_no_statements(el) -> bool:
    """Whether `el` shows and says the page has no statements. Words in a
    page's header or footer are about something else."""
    if not el.is_visible():
        return False
    if el.locator("xpath=ancestor::footer | ancestor::header | ancestor::*[@role='contentinfo']").count() > 0:
        return False
    txt = (el.inner_text() or "").strip()
    return bool(NO_STATEMENTS_RE.search(txt)) and not _BY_POST_RE.search(txt)


def _innermost_saying(el):
    """The innermost element of `el` that says there are no statements, or
    `el` when no element inside it does. The region around the words goes on
    showing whatever is drawn in it. The element that holds the words is the
    one that goes when another card's list or message comes."""
    inner = el.locator("xpath=.//*").filter(has_text=NO_STATEMENTS_RE)
    for i in range(min(inner.count(), 12) - 1, -1, -1):
        if _says_no_statements(inner.nth(i)):
            return inner.nth(i)
    return el


def _get_no_statements_element(page):
    """The innermost element that says the card has no statements, or None.
    Only the statements' own region is read, since a help line anywhere else
    on the page can use the same words with no list drawn at all."""
    try:
        for sel in (_STATEMENTS_AREA_SEL, "table tbody"):
            loc = page.locator(sel)
            for i in range(min(loc.count(), 5)):
                el = loc.nth(i)
                if _says_no_statements(el):
                    return _innermost_saying(el)
        return None
    except Exception:
        return None


def has_no_statements(page) -> bool:
    """Whether the page explicitly states there are no statements."""
    return _get_no_statements_element(page) is not None


def list_shows(page) -> bool:
    """Whether the statements page shows its list, a Download or its own
    words that there are none. Being at the page's address says neither,
    since a tab can sit there with nothing drawn."""
    return _safe_count(page.locator(_DOWNLOAD_BUTTONS)) > 0 or has_no_statements(page)

# How long the tab is given to show a press's page after the wait it was
# always given, LINK_WAIT_MS after the first link and PDF_LINK_WAIT_MS after
# Go to PDF Statements. A single page app can take its time, and a press it
# has not answered by then is not pressed again, nor anything after it.
LINK_WAIT_MS = 5000
PDF_LINK_WAIT_MS = 6000
ROUTE_MS = 20000
# How long the statements page is given to show its first Download.
LIST_WAIT_MS = 12000
# How long the card options are given to draw their card numbers once they
# show. American Express draws each option with its name first and its number
# part a moment later, a tenth of a second or so on a live account, so options
# read as soon as the first shows read as cards without a number, every one.
# Once some option shows a number, the rest are given NUMBERS_SETTLE_MS more,
# since an account without one, a line of credit, never draws one.
NUMBERS_WAIT_MS = 3000
NUMBERS_SETTLE_MS = 500


def _english_link(page):
    """The English Statements & Activity link when it shows, or None."""
    link = page.get_by_role("link", name=_ACTIVITY_WORDS)
    return link.first if link.count() and link.first.is_visible() else None


def _card_of(href: str) -> str:
    """The card a link's address names, its account_key, or ""."""
    from urllib.parse import parse_qs, urlsplit
    return ",".join(sorted(parse_qs(urlsplit(href).query).get("account_key", [])))


def _link_words(el) -> str:
    """What a link says, its text and its label, or "" when it cannot be read."""
    try:
        return " ".join([el.inner_text(timeout=2000) or "",
                         el.get_attribute("aria-label", timeout=2000) or "",
                         el.get_attribute("title", timeout=2000) or ""]).strip()
    except Exception:
        return ""


def _link_by_href(page, css: str):
    """The link of `css` a page in another language is reached by, or None.

    A link found by where it points has no English words to go by, so every
    link of `css` that shows is read. When they name more than one card by
    its account_key, which one this run is for cannot be told, and the run
    stops with nothing pressed. A link that names no card names no other
    one. A hidden copy is never taken, nor a link whose words say it does
    what this app never does, nor one that says nothing. A link that could
    not be read could be another card's, so the run stops then too, with
    nothing pressed."""
    loc = page.locator(css)
    shown = []
    for i in range(min(_safe_count(loc), 12)):
        el = loc.nth(i)
        try:
            if el.is_visible():
                shown.append((el, el.get_attribute("href", timeout=2000) or ""))
        except Exception:
            log.info("a link to the statements could not be read, so none is pressed")
            raise pressing.Stop("open the statements page",
                                "a link to the statements could not be read", [
                "A link to the statements could not be read, and it could be another "
                "card's, so none of them was pressed.",
                "Open the PDF statements of the card you want in the browser window, then "
                "press Resume here, or run this again."])
    cards = {_card_of(href) for _, href in shown} - {""}
    if len(cards) > 1:
        log.info("the page links to the statements of %d cards, so none is pressed", len(cards))
        raise pressing.Stop("open the statements page", "the page links to more than one card", [
            "The page links to the statements of more than one card, and which one this "
            "run is for could not be told, so none of them was pressed.",
            "Open the PDF statements of the card you want in the browser window, then "
            "press Resume here, or run this again."])
    for el, href in shown:
        words = _link_words(el)
        if href and words and not _forbidden(words):
            return el
    return None


def _href_of(el) -> str:
    try:
        return el.get_attribute("href", timeout=2000) or ""
    except Exception:
        return ""


def _arrived(page, part: str, waited_ms: int, shown: str = "") -> bool:
    """Whether the tab's address holds `part`, or an element of `shown` is on
    the page, after `waited_ms` and then for up to ROUTE_MS more. A single
    page app moves the tab without loading a page, so the address is read
    every half second rather than waited on as a load."""
    page.wait_for_timeout(waited_ms)
    for i in range(ROUTE_MS // 500 + 1):
        if part in (page.url or "") or (shown and _safe_count(page.locator(shown))):
            return True
        if i < ROUTE_MS // 500:
            page.wait_for_timeout(500)
    return False


def goto_documents(page) -> bool:
    """Reach the PDF Statements page ('Statements and Year End Summaries') by
    CLICKING within the SPA. Amex holds the session in an in-memory token, so a
    hard page.goto drops the session and bounces to login - we never use it for
    authenticated pages. Arrival is told by the address, since a card with no
    statements has no Download to arrive by. Whether the list shows is for the
    caller to read (list_shows). If the overview offers only a numberless
    account, leave it there so discovery can count it as skipped.

    Each link on the way is pressed once. A press whose page does not come
    stops the run with nothing more pressed (pressing.no_answer), since every
    caller would otherwise come back here and press it again."""
    if looks_signed_out(page):
        return False
    try:
        url = page.url or ""
        if "/activity/statements" not in url:
            # Multi-card sign-ins frequently land on /overview rather than /dashboard.
            # /overview does not draw the 'Statements & Activity' top-nav link until
            # a specific card product is selected from the switcher. With that
            # link on show the switcher is left alone, since the link is the way
            # a person with one card has always gone.
            if "/overview" in (page.url or "") and _english_link(page) is None:
                cb = _shown_switcher(page)
                if cb is not None:
                    pressing.click(page, cb, css=_SWITCHER_COMBOBOX_SEL,
                                   what="the card switcher",
                                   words=_words(), step="open the card switcher")
                    if _wait_for_options(page) is None:
                        raise pressing.no_answer(
                            "open the card switcher", "the card options did not show",
                            "The card switcher on the overview page was opened and its options did not show.")
                    options = _shown_options(page)
                    for i, opt in enumerate(options):
                        card = _option_card(opt, i)
                        if card["digits"]:
                            break
                    else:
                        _close_switcher(page, cb)
                        if len(options) == 1 and card["label"]:
                            return True
                        raise pressing.no_answer(
                            "open the dashboard", "no numbered card showed",
                            "The card switcher on the overview page showed no numbered card.")
                    tid = card["tid"]
                    opt_css = _by_test_id("=", tid) if tid else _SWITCHER_OPTION_SEL
                    pressing.click(page, opt, css=opt_css,
                                   what="the card option",
                                   words=_words(), step="select card on overview")
                    if not _arrived(page, "/dashboard", LINK_WAIT_MS):
                        log.info("selected card on overview and dashboard did not come")
                        raise pressing.no_answer(
                            "open the dashboard", "the dashboard did not open",
                            "The card was selected on the overview page and the dashboard did not open.")
            pressed = ""
            if "/activity" not in (page.url or ""):
                link, want = _english_link(page), "/activity"
                if link is None:
                    # The PDF statements themselves, which a dashboard in
                    # another language links to, or else the activity page.
                    link, want = _link_by_href(page, _STATEMENTS_HREF), "/activity/statements"
                    if link is None:
                        link, want = _link_by_href(page, _ACTIVITY_HREF), "/activity"
                if link is not None:
                    pressed = _href_of(link)
                    pressing.click(page, link, css=pressing.LINKS,
                                   what="the Statements and Activity link",
                                   words=_words(), step="open the statements page")
                    if not _arrived(page, want, LINK_WAIT_MS):
                        log.info("the first link on the way to the statements was pressed "
                                 "and its page did not come")
                        raise pressing.no_answer(
                            "open the statements page", "the page did not open",
                            "The link on the way to the statements was pressed once and "
                            "the page it leads to did not open.")
            if "/activity/statements" not in (page.url or ""):
                pdf = page.locator(_PDF_LINK_SEL)
                if pdf.count() == 0:
                    pdf = page.get_by_role("link", name=_PDF_LINK_WORDS)
                pdf = pdf.first if pdf.count() and pdf.first.is_visible() else None
                if pdf is None and "/activity" in (page.url or "") and _english_link(page) is None:
                    pdf = _link_by_href(page, _STATEMENTS_HREF)
                if pdf is not None and pressed and _href_of(pdf) == pressed:
                    raise pressing.Stop("open the statements page", "the link was pressed already", [
                        "The link to the PDF statements is the one pressed on the way "
                        "there, which did not lead to them, so it was not pressed again.",
                        pressing.AGAIN])
                if pdf is not None:
                    pressing.click(page, pdf, css="%s, %s" % (_PDF_LINK_SEL, pressing.LINKS),
                                   what="the Go to PDF Statements link",
                                   words=_words(), step="open the statements page")
                    if not _arrived(page, "/activity/statements", PDF_LINK_WAIT_MS,
                                    _DOWNLOAD_BUTTONS):
                        log.info("the link to the PDF statements was pressed and they "
                                 "did not come")
                        raise pressing.no_answer(
                            "open the statements page", "the statements did not open",
                            "The Go to PDF Statements link was pressed once and the "
                            "statements did not open.")
        try:
            page.wait_for_selector(_DOWNLOAD_BUTTONS, timeout=LIST_WAIT_MS)
        except Exception:
            pass
        expand_sections(page)
        return "/activity/statements" in (page.url or "") or page.locator(_DOWNLOAD_BUTTONS).count() > 0
    except Exception as e:
        log.info("goto_documents (click-nav) failed: %s", type(e).__name__)
        return "/activity/statements" in (page.url or "") or page.locator(_DOWNLOAD_BUTTONS).count() > 0


def open_the_list(page) -> bool:
    """Whether the statements page opens and shows its list, for what says a
    person is signed in. goto_documents answers by the address, which is
    right for a card with no statements and says nothing of the list."""
    return goto_documents(page) and list_shows(page)


# The collapsible sections, each by its English words and then by the part
# it opens, which is the same in every language ("Vergangene Abrechnungen"
# heads the older statements on a German account, #107). Only the older
# statements' part has been seen by its name.
_SECTIONS = (
    ("Older Statements", r"older\s+statements", "[aria-controls='content-older-statements']"),
    ("Year End Summary", r"year.?end\s+summary", None),
)


def expand_sections(page) -> None:
    """Open the collapsible 'Older Statements' and 'Year End Summary' sections
    so their download buttons become clickable. 'Older Statements' is expanded
    by default; 'Year End Summary' is collapsed - only click a header whose
    aria-expanded is 'false' (clicking an open one would collapse it). A
    section's heading is found by its English words first, as it always was,
    then by the part it opens, whatever kind of element carries that, and
    only the first that shows is pressed or left as it is."""
    for name, label, css in _SECTIONS:
        try:
            found = [(page.get_by_role("button", name=re.compile(label, re.I)), pressing.BUTTONS)]
            if css:
                found.append((page.locator(css), css))
            el = kind = None
            for hdr, sel in found:
                for i in range(min(hdr.count(), 3)):
                    if hdr.nth(i).is_visible():
                        el, kind = hdr.nth(i), sel
                        break
                if el is not None:
                    break
            if el is None:
                continue
            if (el.get_attribute("aria-expanded") or "").lower() == "false":
                pressing.click(page, el, css=kind,
                               what="the heading of the %s section" % name,
                               words=_words(), step="open a section")
                page.wait_for_timeout(1500)
        except Exception:
            continue


def scroll_full_page(page, rounds: int = 8, delay_ms: int = 700) -> None:
    try:
        for _ in range(rounds):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(delay_ms)
        page.keyboard.press("End")
        page.wait_for_timeout(delay_ms)
    except Exception:
        pass


def expand_all(page) -> None:
    """Click 'View More' / 'Show more' / 'Load more' repeatedly until the full
    list loads. Amex uses both <button> and <a>, so both roles are tried."""
    pat = re.compile(
        r"^\s*(show|load|view|see)\s+more\s*$|^\s*view\s+all\s*$|"
        r"^\s*(show|see)\s+(all|older)\s*$|^\s*older\s*$", re.I)
    for _ in range(60):
        clicked = False
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=pat)
                if loc.count() > 0 and loc.first.is_visible():
                    label = loc.first.inner_text(timeout=1000) or ""
                    if not FORBIDDEN_CONTROL_RE.search(label):
                        pressing.click(page, loc.first,
                                       css="%s, %s" % (pressing.BUTTONS, pressing.LINKS),
                                       what="a control that shows more of the list",
                                       words=_words(), step="show more of the list")
                        page.wait_for_timeout(1600)
                        clicked = True
                        break
            except Exception:
                continue
        if not clicked:
            break


def next_page(page) -> bool:
    """One page forward, through a control that says it pages forward.

    Judged by an allowlist in the core rather than by FORBIDDEN_CONTROL_RE,
    because that blocklist refuses the word "next". Correctly, since "Next"
    is also what a wizard's commit button says, and fatally here, because it
    meant this could never page forward at all and the run reported success
    having seen only the first page.
    """
    return _click_next_page(page, FALLBACK["next_page"])


@dataclass
class RawDoc:
    title: str
    account: str = ""
    date_text: str = ""
    href: str = ""
    text: str = ""
    row_index: int = -1
    kind: str = "doc"


_ROW_JS = r"""() => {
  const out = [];
  for (const tr of document.querySelectorAll('table tr, [role=row]')) {
    const tds = [...tr.querySelectorAll('td, [role=cell]')].map(c => (c.innerText || '').trim());
    if (tds.length < 2) continue;
    const link = tr.querySelector("a[href]");
    out.push({cells: tds.slice(0, 6),
              href: link ? link.getAttribute('href') : ''});
  }
  return out;
}"""


def collect_documents(page) -> List[RawDoc]:
    """Scrape document rows from the visible table/list (diagnose + fallback)."""
    docs: List[RawDoc] = []
    seen = set()
    try:
        rows = page.evaluate(_ROW_JS)
    except Exception:
        rows = []
    for i, r in enumerate(rows):
        cells = [c for c in (r.get("cells") or []) if c]
        if not cells:
            continue
        text = " | ".join(cells)
        has_date = parse_date(text) or MONTH_YEAR_RE.search(text) or YEAR_RE.search(text)
        href = r.get("href", "")
        if not (has_date or href or "download" in text.lower()):
            continue
        title = _html.unescape(cells[0])
        date_text = next((c for c in cells if parse_date(c) or MONTH_YEAR_RE.search(c)), "")
        key = (title, date_text, href, text[:60])
        if key in seen:
            continue
        seen.add(key)
        docs.append(RawDoc(title=re.sub(r"\s+", " ", title)[:200], date_text=date_text,
                           href=href, text=text[:400], row_index=i))
    return docs


# ---------------------------------------------------------------------------
# Downloadable-document collection (verified 2026-07 against the live site).
#
# On the "Statements and Year End Summaries" page every document is a
# <button> whose test id, data-testid or on some pages data-test-id (#107),
# encodes its category AND date, e.g.
#   myca-activity-statements/common/Table/recent-statements/2020-01-15/download-button
#   myca-activity-statements/common/Table/older-statements/2019-01-15/download-button
#   myca-activity-statements/common/Table/year-end-summary/2019/download-button
# (dates above are invented. A real testid carries a real closing date,
#  which would publish the account's billing-cycle day.)
# Each date appears twice (a desktop + a hidden mobile copy of the same
# testid), so results are de-duped by (category, date). page.evaluate is
# blocked by Amex (eval lockdown), so this uses locators only.
# ---------------------------------------------------------------------------
_STMT_TESTID_RE = re.compile(r"/(recent|older)-statements/(\d{4}-\d{2}-\d{2})/download-button")
_YE_TESTID_RE = re.compile(r"/year-end-summary/(\d{4})/download-button")


def clean_account_name(raw: str) -> str:
    """Strip trademark symbols and extra whitespace from account name."""
    s = re.sub(r"[®™]", "", raw or "")
    return re.sub(r"\s+", " ", s).strip()


def _option_card(opt, index: int) -> dict:
    """What a card option in the switcher says of its card."""
    tid = opt.get_attribute("data-testid") or opt.get_attribute("data-test-id") or ""
    name_el = opt.locator(_SWITCHER_NAME_SEL)
    num_el = opt.locator(_SWITCHER_NUM_SEL)
    name = clean_account_name(name_el.inner_text()) if name_el.count() else ""
    num = (num_el.inner_text() if num_el.count() else "").strip()
    digits = re.sub(r"\D", "", num)
    label = f"{name} ({digits})" if digits else name
    return {"index": index, "tid": tid, "label": label, "digits": digits, "name": name}


# Keep this for PDF validation after the switcher closes.
_NUMBERLESS_SWITCHERS: dict = {}

# The endings two or more cards in the switcher share, by page. On a card
# with one of these the digits say nothing of which card is on show, so the
# card is told by its whole label and chosen by its option's test id alone.
_SHARED_ENDINGS: dict = {}


def card_name_key(name: str) -> str:
    """A card's name as leave_out_cards matches it, the whole name the
    switcher shows, trademark signs, spaces and letter case aside."""
    return clean_account_name(name).casefold()


def _shared_endings(page) -> set:
    return _SHARED_ENDINGS.get(id(page), set())


def ending_is_shared(page, card: dict) -> bool:
    """Whether another card in the switcher ends in `card`'s digits."""
    return bool(card.get("digits")) and card["digits"] in _shared_endings(page)


def has_numberless_option(page) -> bool:
    return id(page) in _NUMBERLESS_SWITCHERS


def list_cards(page, leave_out=()) -> List[dict]:
    """List every card/account available in the switcher.

    Amex disables eval on its pages, so locators and attributes are used
    directly instead of page.evaluate(). Each card option in the switcher
    combobox provides a display name and the masked card number (e.g. ••••12345).
    The card label is formatted as '<name> (<last_digits>)' so cards of the
    same product type do not collide.

    Returns list of dicts: [{'index': int, 'tid': str, 'label': str, 'digits': str, 'name': str,
    'left_out': bool}]

    A card whose name `leave_out` holds, as card_name_key gives it, is
    marked left_out and never pressed. Two cards left in that share an
    ending stop the run, since their statements cannot be told apart, and
    so do two cards of one label, left out or not.

    An empty list means no switcher is in the page. None means which cards
    there are could not be read, from a switcher in the page that does not
    show, that the page has turned off, that something covers or that
    offered no card. Nothing pressed it before cards were told apart, so a
    person with one card has always gone on from here, and a caller goes on
    with the card on show, says so, and never takes that card for every card.
    """
    cb = _wait_to_show(page, _SWITCHER_COMBOBOX_SEL)
    if cb is None:
        if _safe_count(page.locator(_SWITCHER_COMBOBOX_SEL)) > 0:
            log.info("the card switcher is in the page and does not show, so no card was listed")
            return None
        return []
    if (cb.get_attribute("aria-expanded") or "").lower() != "true":
        try:
            pressing.click(page, cb, css=_SWITCHER_COMBOBOX_SEL,
                           what="the card switcher",
                           words=_words(), step="open the card switcher")
        except (pressing.TurnedOff, pressing.NotPressed, pressing.Covered, pressing.Unread) as stop:
            # A press that did not land, nothing else. Something that came over
            # the switcher as it was pressed may have taken the press.
            if stop.after_a_press and not isinstance(stop, pressing.NotPressed):
                raise
            log.info("the card switcher was not pressed, so no card was listed (%s)", type(stop).__name__)
            return None
    if _wait_for_options(page) is None:
        log.info("the card switcher offered no card")
        _close_switcher(page, cb)
        return None
    opts = page.locator(_SWITCHER_OPTION_SEL)
    read = [(_option_card(opts.nth(i), i), _shows(opts.nth(i))) for i in range(_safe_count(opts))]
    cards = [card for card, shows in read if shows]
    # A hidden numbered option that names another card may be in a collapsed
    # group. It goes first, so the run stops before reading any card if it
    # cannot be chosen. A hidden copy shares both the option id and label.
    known = {(c["tid"], c["label"]) for c in cards if c["tid"]}
    others = []
    for card, shows in read:
        key = card["tid"], card["label"]
        if not shows and key not in known:
            if card["tid"]:
                known.add(key)
            others.append(card)
    cards = others + cards
    _close_switcher(page, cb)
    labels = [c["label"] for c in cards if c["digits"]]
    if len(set(labels)) < len(labels):
        raise pressing.Stop(
            "read the card switcher", "two cards share a label",
            ["Two cards in the switcher share the same label, so their statements cannot be told apart.",
             pressing.AGAIN])
    left = {card_name_key(name) for name in leave_out}
    for c in cards:
        c["left_out"] = bool(left) and card_name_key(c["name"]) in left
    read = [c["digits"] for c in cards if c["digits"] and not c["left_out"]]
    if len(set(read)) < len(read):
        raise pressing.Stop(
            "read the card switcher", "two cards share an account ending",
            ["Two cards in the switcher share the same account ending, so their statements "
             "cannot be told apart.",
             "To read the others, name one of the two in leave_out_cards in this app's "
             "config.json, as the card switcher shows its name.", pressing.AGAIN])
    digits = [c["digits"] for c in cards if c["digits"]]
    shared = {d for d in digits if digits.count(d) > 1}
    if shared:
        _SHARED_ENDINGS[id(page)] = shared
    else:
        _SHARED_ENDINGS.pop(id(page), None)
    if len(digits) < len(cards):
        _NUMBERLESS_SWITCHERS[id(page)] = page
    return cards


def _shown_switcher(page):
    """The first copy of the card switcher that shows, or None. American
    Express keeps a hidden copy of a control for a narrow window, and either
    copy can come first in the page."""
    el = _first_visible(page.locator(_SWITCHER_COMBOBOX_SEL))
    return el if el is not None and _shows(el) else None


def _wait_to_show(page, css: str):
    """The first element of `css` to show within LINK_WAIT_MS, or None.
    page.wait_for_selector watches the first in the page alone, and that can
    be a hidden copy."""
    looks = LINK_WAIT_MS // 250
    for i in range(looks + 1):
        el = _first_visible(page.locator(css))
        if el is not None and _shows(el):
            return el
        if i < looks:
            page.wait_for_timeout(250)
    return None


def _option_has_number(opt) -> bool:
    """Whether a card option shows a digit in its number part yet."""
    try:
        num_el = opt.locator(_SWITCHER_NUM_SEL)
        return bool(num_el.count()) and bool(re.search(r"\d", num_el.inner_text() or ""))
    except Exception:
        return False


def _wait_for_options(page):
    """The first card option to show, or None, as _wait_to_show, returned once
    the options that show have drawn their card numbers. Every option with a
    number is waited for up to NUMBERS_WAIT_MS, and once one has drawn its
    number the others are given NUMBERS_SETTLE_MS, so an account that has no
    number costs the wait for one alone and never the whole wait. Whatever
    shows then is read as it is, and an option still without a number is one
    without a number, as before."""
    first = _wait_to_show(page, _SWITCHER_OPTION_SEL)
    if first is None:
        return None
    step = 100
    numbered_at = None
    for waited in range(0, NUMBERS_WAIT_MS + 1, step):
        have = [_option_has_number(opt) for opt in _shown_options(page)]
        if have and all(have):
            break
        if any(have):
            if numbered_at is None:
                numbered_at = waited
            elif waited - numbered_at >= NUMBERS_SETTLE_MS:
                break
        if waited < NUMBERS_WAIT_MS:
            page.wait_for_timeout(step)
    return first


def _shown_options(page) -> list:
    """The card options that show. A hidden copy of one would read as a second
    card of the same name."""
    opts = page.locator(_SWITCHER_OPTION_SEL)
    return [opts.nth(i) for i in range(_safe_count(opts)) if _shows(opts.nth(i))]


def _close_switcher(page, cb) -> None:
    """Close the copy of the card switcher that was opened, when it is open,
    since an open dropdown covers every press after it."""
    if (cb.get_attribute("aria-expanded") or "").lower() == "true":
        pressing.click(page, cb, css=_SWITCHER_COMBOBOX_SEL,
                       what="the card switcher",
                       words=_words(), step="close the card switcher")


def _switcher_selected_container(page):
    disp = _first_visible(page.locator(_SWITCHER_SELECTED_DISPLAY_SEL))
    if disp is not None and _shows(disp):
        return disp
    return _shown_switcher(page)


def _current_card_digits(page) -> str:
    container = _switcher_selected_container(page)
    if not container:
        return ""
    num_el = container.locator(_SWITCHER_NUM_SEL)
    if num_el.count() and num_el.first.is_visible():
        return re.sub(r"\D", "", num_el.first.inner_text())
    # A number outside the tagged name can be masked or on its own line.
    # Bare digits on the same line as an untagged name may be part of the name.
    txt = container.inner_text().strip()
    name_el = container.locator(_SWITCHER_NAME_SEL)
    if name_el.count() and name_el.first.is_visible():
        txt = txt.removeprefix(name_el.first.inner_text().strip()).strip()
    match = re.search(r"(?:^|\n\s*|[•*xX]{2,}\s*(?:-\s*)?)(\d{4,5})$", txt)
    return match.group(1) if match else ""


def _current_card_name(page) -> str:
    """The tagged name of the card on show, or ''. Untagged text is not
    read as a name here, since this tells apart cards whose digits match."""
    container = _switcher_selected_container(page)
    if not container:
        return ""
    try:
        name_el = container.locator(_SWITCHER_NAME_SEL)
        if name_el.count() and name_el.first.is_visible():
            return clean_account_name(name_el.first.inner_text())
    except Exception:
        pass
    return ""


def shows_card(page, card: dict) -> bool:
    """Whether the switcher shows `card`. By its digits, as always, and on an
    ending two cards share by its whole label, so one card is never taken
    for the other. A card on show whose name cannot be read is not taken for
    either."""
    digits = card.get("digits", "")
    if not digits or _current_card_digits(page) != digits:
        return False
    if digits not in _shared_endings(page):
        return True
    name = _current_card_name(page)
    return bool(name) and card_name_key(name) == card_name_key(card.get("name", ""))


def current_card_label(page) -> str:
    """The label of the currently selected card in the switcher, or ''."""
    container = _switcher_selected_container(page)
    if not container:
        return ""
    try:
        name_el = container.locator(_SWITCHER_NAME_SEL)
        num_el = container.locator(_SWITCHER_NUM_SEL)
        name = clean_account_name(name_el.first.inner_text()) if name_el.count() and name_el.first.is_visible() else ""
        num = num_el.first.inner_text() if num_el.count() and num_el.first.is_visible() else ""
        digits = re.sub(r"\D", "", num)
        if not name:
            txt = container.inner_text().strip()
            lines = [l.strip() for l in txt.splitlines() if l.strip()]
            if lines:
                name = clean_account_name(lines[0])
                num = lines[1] if len(lines) > 1 else ""
                digits = re.sub(r"\D", "", num)
        return f"{name} ({digits})" if digits else name
    except Exception:
        return ""


def _handle_shows(handle) -> bool:
    """Whether what `handle` holds shows. This read works with eval off, and
    one that fails says nothing about the page, so it never counts as the
    element having gone."""
    try:
        return bool(handle.is_visible())
    except Exception:
        return True


def _still_showing(page, handles) -> list:
    """Those of `handles` that still show after LINK_WAIT_MS, reading only the
    ones that have not stopped."""
    looks = LINK_WAIT_MS // 250
    still = list(handles)
    for i in range(looks + 1):
        still = [h for h in still if _handle_shows(h)]
        if not still:
            break
        if i < looks:
            page.wait_for_timeout(250)
    return still


def _shown_downloads(buttons) -> list:
    """Every Download that shows, each with its test ids as they are now. A
    list can redraw a part at a time, and a year-end summary read from what is
    left of the old list is saved as the new card's with nothing to show for
    it, so one button says nothing of the rest. A hidden copy is not held,
    since it reads as gone from the start."""
    held = []
    for i in range(_safe_count(buttons)):
        if _shows(buttons.nth(i)):
            handle = buttons.nth(i).element_handle()
            held.append((handle, _test_ids_of(handle)))
    return held


def _what_stayed(held: list, stayed: list) -> dict:
    """For the failure file, how the old list went, so one report says what the
    page does. Counts alone, since a test id holds a closing date. What stayed
    is counted by what it was when held, a year-end summary or a monthly
    statement, since a year-end summary's test id is the same on every card
    and a statement's only on cards that close on the same day."""
    renamed = year_end = statement = 0
    for handle, ids in held:
        if handle in stayed:
            if any(_YE_TESTID_RE.search(tid) for tid in ids):
                year_end += 1
            elif any(_STMT_TESTID_RE.search(tid) for tid in ids):
                statement += 1
            try:
                now = _test_ids_of(handle)
            except Exception:
                continue
            if now and now != ids:
                renamed += 1
    return {"downloads_shown": len(held), "downloads_gone": len(held) - len(stayed),
            "stayed_under_another_id": renamed, "stayed_year_end": year_end,
            "stayed_statement": statement}


def _kept_years(held: list, stayed: list) -> Optional[List[str]]:
    """The years of the year-end summaries whose rows stayed through a switch
    just as they were held, when nothing else of the old list stayed. None
    when anything else did, a monthly statement, a row under another test id
    or one whose test id cannot be read.

    A year-end summary's test id holds its year and nothing else, the same on
    every card with a summary of that year, so a page that keeps its rows by
    test id keeps that row through a switch. A tester's two cards kept two
    Downloads of 204 (#135). Whose PDF its Download then brings cannot be told
    from the page, so these rows are never read as the new card's."""
    years = set()
    for handle, ids in held:
        if handle not in stayed:
            continue
        try:
            now = _test_ids_of(handle)
        except Exception:
            return None
        if not now or now != ids:
            return None
        found = [_YE_TESTID_RE.search(tid) for tid in now]
        if not all(found):
            return None
        years.update(m.group(1) for m in found)
    return sorted(years)


def _year_end_css(year: str) -> str:
    return _by_test_id("$=", "/year-end-summary/%s/download-button" % year)


def _new_rows_come(page, years: List[str]) -> bool:
    """Whether a Download that shows, other than those of the year-end rows
    that stayed, comes within LIST_WAIT_MS, so the new card's own list is
    drawn. The rows that stayed say nothing of it."""
    css = _DOWNLOAD_BUTTONS
    if years:
        kept = "".join(":not(%s)" % sel for year in years
                       for sel in _year_end_css(year).split(", "))
        css = ", ".join(part + kept for part in _DOWNLOAD_BUTTONS.split(", "))
    loc = page.locator(css)
    for _ in range(int(LIST_WAIT_MS / 250)):
        if _shows(_first_visible(loc)):
            return True
        page.wait_for_timeout(250)
    return False


# For each page, by its id with the page itself kept beside it, the rows of
# the old list still on show after its last card switch. They are read again
# each time they are asked about, since a page that keeps a row can rename it
# later, and pressing one could bring the card before's PDF whatever it is
# named by then. A switch that keeps none leaves an empty list here.
_KEPT: dict = {}


def _note_kept(page, handles: list) -> None:
    _KEPT[id(page)] = (page, list(handles))


def _names(tids) -> set:
    """What a Download's test ids name, ("ye", year) or ("stmt", date)."""
    named = set()
    for tid in tids:
        m = _YE_TESTID_RE.search(tid)
        if m:
            named.add(("ye", m.group(1)))
        m = _STMT_TESTID_RE.search(tid)
        if m:
            named.add(("stmt", m.group(2)))
    return named


class KeptRow(Exception):
    """The Download of a document is a row that stayed on show through the
    last card switch, so it may bring the card before's PDF, and it was not
    pressed. The app leaves the document for review and goes on."""


def kept_on_show(page) -> Optional[set]:
    """What the rows that stayed through the last card switch on this page
    name now, as _names gives it, whether they show now or not. Empty when no
    switch was made on this page or none stayed, and None when one of them
    could not be read, so what it names could be anything. A row the page has
    taken away still reads, and what it names is refused all the same until
    the next switch."""
    entry = _KEPT.get(id(page))
    if entry is None or entry[0] is not page:
        return set()
    named = set()
    for handle in entry[1]:
        try:
            tids = _test_ids_of(handle)
        except Exception:
            return None
        if not tids:
            return None
        named |= _names(tids)
    return named


def name_of(category: str, date: str) -> tuple:
    """A document's name as _names gives it, from its record."""
    if category == "Year-End Summary":
        return ("ye", (date or "")[:4])
    return ("stmt", date or "")


def stayed_from_the_card_before(page, category: str, date: str) -> bool:
    """Whether this document's Download may be a row that stayed on show
    through the last card switch, so may bring the card before's PDF. One
    that could not be read could be any document's."""
    named = kept_on_show(page)
    return named is None or name_of(category, date) in named


def _switch_stopped(reason: str, facts: Optional[dict] = None) -> pressing.NoAnswer:
    """A card option was pressed and the card's list could not be told to have
    come, so the switcher may be ahead of the list on show. A Resume reads no
    list and would take the switcher's word for whose list it is, so this
    leaves the list unread, and the panel offers a run that lists (#124)."""
    return pressing.NoAnswer("switch card", reason, [
        "A card option was pressed and the card's statements did not open.",
        "Nothing more was pressed, and the run stops here rather than take a document "
        "from a list that may be another card's."], facts, after_a_press=True, list_unread=True)


def card_on_show_last(page, cards: List[dict]) -> List[dict]:
    """`cards` with the card the switcher shows moved to the end, so that card
    is read after a switch and its waits, and not on the switcher's word."""
    return sorted(cards, key=lambda c: shows_card(page, c))


def _list_comes(page) -> bool:
    """Whether a Download that shows, or the card's own words that it has
    none, comes within LIST_WAIT_MS. A list hidden while the next one loads
    is still in the page, so a button that does not show says nothing."""
    buttons = page.locator(_DOWNLOAD_BUTTONS)
    for _ in range(int(LIST_WAIT_MS / 250)):
        if _shows(_first_visible(buttons)) or has_no_statements(page):
            return True
        page.wait_for_timeout(250)
    return False


def _nothing_to_hold(what: str) -> pressing.Stop:
    """The card on show has nothing that shows to hold across a switch. Its
    list could then come after the press and read as the next card's, its
    year-end summary saved under that card's name for good, so the card is
    not switched."""
    return pressing.Stop("switch card", "no download button shows", [
        f"{what}, so when the next card's list came could not be told, and the card "
        "was not switched.", "Nothing more was pressed.", pressing.AGAIN])


def select_card(page, card: dict) -> bool:
    """Switch to the card in dict.
    Returns True if successfully switched or already on that card.

    False leaves the page on the card it was on. A card option the page has
    turned off also marks the card, card["turned_off"], since a canceled card
    must not cost a person their other cards. Anything else that goes wrong
    after the press stops the run."""
    cb = _shown_switcher(page)
    if cb is None:
        return False
    digits = card.get("digits", "")
    current_digits = _current_card_digits(page)
    if shows_card(page, card):
        return True

    # Wait for the old list so it can be held across the switch. A selected
    # account without a number can have no list at all. Confirm it against
    # the options before pressing a numbered card.
    old_buttons = page.locator(_DOWNLOAD_BUTTONS)
    numberless = ""
    if not _list_comes(page):
        if digits and not current_digits and old_buttons.count() == 0:
            numberless = current_card_label(page)
        if not numberless:
            log.info("the card on show drew no list to hold")
            raise _nothing_to_hold("The card on show drew no list")

    pressing.click(page, cb, css=_SWITCHER_COMBOBOX_SEL,
                   what="the card switcher",
                   words=_words(), step="open the card switcher")
    if _wait_for_options(page) is None:
        raise pressing.no_answer(
            "open the card switcher", "the card options did not show",
            "The card switcher was opened and its options did not show.")

    tid = card.get("tid", "")
    opt = None
    opt_css = _SWITCHER_OPTION_SEL
    if tid:
        # A hidden copy for a narrow window can come first in the page.
        shown = _first_visible(page.locator(_by_test_id("=", tid)))
        if shown is not None and _shows(shown):
            opt = shown
            opt_css = _by_test_id("=", tid)
    if not opt and digits in _shared_endings(page):
        # Another card ends in the same digits, so they cannot choose it.
        log.info("the option of a card whose ending another card shares is gone")
        _close_switcher(page, cb)
        raise pressing.Stop("switch card", "the card option is gone", [
            "Two cards in the switcher share an account ending, and the option of the card "
            "to read could not be found by its own id, so the card was not switched.",
            "Nothing more was pressed.", pressing.AGAIN])
    if not opt:
        for candidate in _shown_options(page):
            num_el = candidate.locator(_SWITCHER_NUM_SEL)
            opt_digits = re.sub(r"\D", "", num_el.inner_text() if num_el.count() else "")
            if digits and opt_digits == digits:
                opt = candidate
                cand_tid = candidate.get_attribute("data-testid") or candidate.get_attribute("data-test-id") or ""
                opt_css = _by_test_id("=", cand_tid) if cand_tid else _SWITCHER_OPTION_SEL
                break
    if not opt:
        _close_switcher(page, cb)
        return False

    # Every Download is on the page twice, a copy for a wide window and a
    # hidden one for a narrow window, and either can come first. What shows of
    # the old list is held, and the old list has gone once all of it has.
    held = _shown_downloads(old_buttons)
    old_empty = _get_no_statements_element(page) if not held else None
    old_empty_handle = old_empty.element_handle() if old_empty else None
    unheld = not held and old_empty_handle is None
    if unheld:
        options = [_option_card(option, i) for i, option in enumerate(_shown_options(page))] \
            if numberless and not old_buttons.count() else []
        if not any(c["label"] == numberless and not c["digits"] for c in options):
            log.info("nothing of the card on show shows")
            _close_switcher(page, cb)
            raise _nothing_to_hold("Nothing of the card on show shows")

    try:
        pressing.click(page, opt, css=opt_css,
                       what="the card option",
                       words=_words(), step="switch card")
    except pressing.TurnedOff:
        log.info("the card option is turned off on the page, so its card was not read")
        card["turned_off"] = True
        _close_switcher(page, cb)
        return False
    except pressing.Stop as stop:
        # The press may have reached the page, so the switcher may move.
        stop.list_unread = stop.list_unread or stop.after_a_press
        raise

    # Wait until the selected card display shows exactly that card, by its
    # digits and, on an ending two cards share, by its name as well.
    switched = False
    for _ in range(int(LINK_WAIT_MS / 250)):
        page.wait_for_timeout(250)
        if shows_card(page, card):
            switched = True
            break

    if not switched:
        log.info("the card option was pressed but the selected card display did not update")
        raise _switch_stopped("the card did not switch")

    # Wait until the previous card's statement buttons are gone / hidden. The
    # address says nothing here, since it never changes on this page, and nor
    # does a new test id on a button that stays, since rows can change one by
    # one. A stop beats a wrong PDF. Year-end rows that stay just as they were,
    # with the rest of the old list gone and the new card's own rows come, are
    # the one exception, and they are left out of the new card (_kept_years).
    stayed = _still_showing(page, [handle for handle, _ in held])
    if stayed:
        years = _kept_years(held, stayed)
        if years is None or not _new_rows_come(page, years):
            log.info("switched card option but old statements list never cleared")
            raise _switch_stopped("the statements did not switch", _what_stayed(held, stayed))
        log.info("the year-end rows of %d years stayed through the switch, so they are left out",
                 len(years))

    # Wait until the previous card's empty message is gone / hidden. That card
    # left no Download behind it, so one on the page now is the new card's.
    if old_empty_handle is not None and _still_showing(page, [old_empty_handle]) \
            and _safe_count(old_buttons) == 0:
        log.info("switched card option but old empty-statements message never cleared")
        raise _switch_stopped("the statements did not switch")

    # Wait for either a new Download that shows or a no-statements message.
    list_came = _list_comes(page)
    expand_sections(page)
    if unheld and not list_came \
            and not _shows(_first_visible(old_buttons)) and not has_no_statements(page):
        raise _switch_stopped("the statements did not switch")
    # A row of the old list hidden during the switch and shown again, by its
    # section opening say, is as much the card before's as one that stayed.
    back = [handle for handle, _ in held if handle not in stayed and _handle_shows(handle)]
    if back:
        on_show = stayed + back
        years = _kept_years(held, on_show)
        if years is None or not _new_rows_come(page, years):
            log.info("a row of the old list showed again after the switch")
            raise _switch_stopped("the statements did not switch", _what_stayed(held, on_show))
        stayed = on_show
    _note_kept(page, stayed)
    return True


def account_name(account: str) -> str:
    """The card name of a record's `account`, its ' (digits)' taken off."""
    return re.sub(r"\s*\(\d+\)\s*$", "", account or "")


def shows_left_out_card(page, leave_out) -> bool:
    """Whether the card on show may be one `leave_out` names: its name is
    one of them, or with any named, its name cannot be read."""
    if not leave_out:
        return False
    name = _current_card_name(page)
    return not name or card_name_key(name) in {card_name_key(n) for n in leave_out}


def card_digits(account: str) -> str:
    """The digits a record's `account` gives its card by."""
    m = re.search(r"\((\d+)\)", account or "")
    return m.group(1) if m else re.sub(r"\D", "", account or "")


def names_card(text: str, account: str, require_number_label: bool = False) -> bool:
    """Whether a PDF's text names the card of `account`, by the digits it
    ends in. A statement prints them after "Account Ending" on its first
    page, and a year-end summary beside its sections, as 127 statements and a
    summary of one account did. A full card number can have spaces, hyphens
    and line breaks between its digits."""
    digits = card_digits(account)
    if not digits:
        return False
    text = text or ""
    # A wrapped number takes up the whole next line. An amount may start
    # with digits too.
    space = r"[^\S\r\n]"
    separator = rf"(?:{space}|-)"
    numbers = [re.sub(r"\D", "", number) for number in re.findall(
        rf"\bcard number\s*:?\s*([\dx*•]+(?:{separator}+[\dx*•]+)*"
        rf"(?:{separator}*\r?\n{space}*\d+(?:{separator}+\d+)*{space}*(?=\r?\n|$))*)",
        text, re.I)
        if not re.search(r"[x*•]", number, re.I)]
    if numbers:
        # Four or five digits can be a printed ending on its own.
        return any(number == digits or (len(number) > 5 and number.endswith(digits))
                   for number in numbers)
    # A list from an account without a number can come late. Its PDF may
    # contain the same digits as a reference somewhere else on the page.
    if require_number_label:
        endings = re.findall(r"\b(?:account ending|card number|list of card)\s*:?\s*"
                             r"(?:[\dx*•]+[ \t]*-[ \t]*|[x*•]+[ \t]+)*[x*•]*(\d+)",
                             text, re.I)
        return digits in endings
    return re.search(re.escape(digits) + r"(?!\d)", text) is not None


def ensure_card(page, account: str, leave_out=()) -> bool:
    """Ensure that the page is on the card matching `account`. On an ending
    two cards share, only the card of that whole label is the one, and a
    card left out is never chosen."""
    if not account:
        return True
    digits = card_digits(account)
    if not digits:
        return False
    # Resume can start on a card whose ending is shared with another. The
    # switcher must establish that the ending is unique before using it.
    close_file_type_dialog(page, quiet=True)
    cards = list_cards(page, leave_out)
    if not cards:
        # No switcher, or one that lists no card, as with a single card.
        # The card on show is the one there is, as on main (list_cards). But
        # with a card left out, or on an ending two cards share, its digits
        # may be the left out card's, so it is taken only by its whole label.
        if _current_card_digits(page) != digits:
            return False
        if not leave_out and digits not in _shared_endings(page):
            return True
        name = _current_card_name(page)
        if not name or card_name_key(name) in {card_name_key(n) for n in leave_out}:
            return False
        return card_name_key(name) == card_name_key(account_name(account))
    shared = _shared_endings(page)
    for c in cards:
        if c.get("digits") == digits and not c.get("left_out") \
                and (digits not in shared or c["label"] == account):
            return shows_card(page, c) or select_card(page, c)
    log.info("card %s was not found in the switcher", account)
    print(f"Card {account} was not found in the switcher.")
    return False


def collect_download_docs(page, account: str = "") -> List[RawDoc]:
    """Every downloadable statement + year-end summary on the statements page,
    read from the download-button testids (deduped by category+date)."""
    docs: List[RawDoc] = []
    seen = set()
    loc = page.locator(_DOWNLOAD_BUTTONS)
    try:
        n = loc.count()
    except Exception:
        n = 0
    for i in range(n):
        try:
            tids = _test_ids_of(loc.nth(i))
        except Exception:
            continue
        # An element may carry both names, and either may be the document's
        # own (#107), so each is read. Two that name different documents
        # leave which one the button downloads untold.
        named = {}
        for tid in tids:
            m = _STMT_TESTID_RE.search(tid)
            if m:
                named.setdefault(("stmt", m.group(2)), tid)
                continue
            m = _YE_TESTID_RE.search(tid)
            if m:
                named.setdefault(("ye", m.group(1)), tid)
        if len(named) > 1:
            log.info("a Download button's two test ids name two documents")
            raise pressing.Stop("read the statements", "a download names two documents", [
                "A Download button on the statements page names two different documents, "
                "so which one it brings could not be told and the list was not read.",
                "Nothing was pressed.", pressing.AGAIN])
        for (kind, when), tid in named.items():
            if (kind, when) in seen:
                continue
            seen.add((kind, when))
            if kind == "stmt":
                human = _human_date(when)
                docs.append(RawDoc(title=f"Monthly Statement - {human}", date_text=when,
                                   href=tid, text=f"Monthly Statement {human}",
                                   kind="statement", account=account))
            else:
                docs.append(RawDoc(title=f"{when} Year-End Summary", date_text=f"{when}-12-31",
                                   href=tid, text=f"{when} Year-End Summary",
                                   kind="year-end", account=account))
    return docs


def _first_visible(loc):
    try:
        n = loc.count()
    except Exception:
        return None
    for i in range(n):
        el = loc.nth(i)
        try:
            if el.is_visible():
                return el
        except Exception:
            continue
    return loc.first if (n and loc.count()) else None


def _shows(el) -> bool:
    try:
        return bool(el.is_visible())
    except Exception:
        return False


def _last_visible(loc):
    """The last element of `loc` that shows, which for dialogs held one
    inside the other is the innermost, or None."""
    n = _safe_count(loc)
    for i in range(min(n, 12) - 1, -1, -1):
        if _shows(loc.nth(i)):
            return loc.nth(i)
    return None


def _pdf_radio(page):
    """The file-type dialog's plain PDF choice, never the one for a screen
    reader, statement_pdf before any other PDF and one that shows before one
    that does not. A radio button that does not show is drawn by its label
    alone, the way a styled one can be, and pressing.check checks it
    through that label. A dialog can draw its choices a moment after its
    Download, so they are looked for again for a few seconds. Only inside the
    file-type dialog's own element, so a PDF choice elsewhere on the page is
    never taken for its own, and with no such element there is none."""
    for _ in range(10):
        dialog = _file_type_dialog(page)
        if dialog is None:
            page.wait_for_timeout(500)
            continue
        for sel in ("input[type='radio'][value='statement_pdf']",
                    "input[type='radio'][value*='pdf' i]"):
            loc = dialog.locator(sel)
            found = []
            for i in range(min(_safe_count(loc), 12)):
                el = loc.nth(i)
                try:
                    v = (el.get_attribute("value", timeout=2000) or "").lower()
                except Exception:
                    continue
                if "accessible" in v or "screen" in v:
                    continue
                found.append(el)
            shown = [el for el in found if _shows(el)]
            if shown or found:
                return (shown or found)[0]
        page.wait_for_timeout(500)
    return None


def _choose_pdf(page, thing: str, words) -> None:
    """Choose the plain PDF in the open file-type dialog, or stop the run.
    The dialog's Download is never pressed with the PDF not chosen, since
    it would bring whichever kind of file was chosen before."""
    radio = _pdf_radio(page)
    if radio is None and _file_type_dialog(page) is None:
        raise pressing.Stop("choose the pdf", "the dialog was not found", [
            "The file type dialog for %s could not be told from the rest of the page, "
            "so nothing in it was pressed." % thing,
            "Nothing more was pressed.", pressing.AGAIN])
    if radio is None:
        raise pressing.Stop("choose the pdf", "the dialog offered no pdf", [
            "The file type dialog for %s opened without its plain PDF choice, "
            "so its Download was not pressed." % thing,
            "Nothing more was pressed.", pressing.AGAIN])
    pressing.check(page, radio, css="input[type='radio']",
                   what="the plain PDF choice in the file type dialog for %s" % thing,
                   words=words, step="choose the pdf")


# The "Select File Type" dialog's confirm button renders its label as an icon
# glyph (its accessible name is unreliable), but it carries a stable test id,
# matched by its own last words under either name (#107).
_DIALOG_CONFIRM_SEL = (
    "[data-test-id$='download-footer-download-confirm-anchor'], "
    "[data-testid$='download-footer-download-confirm-anchor'], "
    "[id*='download-confirm'][id$='-anchor']")
# The dialog's own controls, its PDF radio and its confirm button, looked for
# inside the dialog whenever it is found (_dialog_open).
_DIALOG_OPEN_SEL = "input[type='radio'][value*='pdf' i], " + _DIALOG_CONFIRM_SEL
# The file-type dialog itself, the dialog that holds its confirm button. Only
# its own Cancel or Close is ever pressed to close a dialog. A dialog, frame
# or widget of anything else on the page, a chat window among them, is left
# as it is.
_DIALOGS = "[role='dialog'], [role='alertdialog'], dialog, [aria-modal='true']"
_CLOSE_NAME = re.compile(r"^\s*(cancel|close)\s*$", re.I)


def _file_type_dialog(page):
    """The file-type dialog's own element, known by its own Download, whose
    test id nothing else on the page has, or None. A PDF choice alone does
    not make a dialog this one, since a setting elsewhere can offer a PDF."""
    return _last_visible(page.locator(_DIALOGS).filter(has=page.locator(_DIALOG_CONFIRM_SEL)))


def _dialog_scope(page):
    """Where the file-type dialog's own controls are looked for, inside the
    dialog whenever it is found, and on the page only when it is not."""
    dialog = _file_type_dialog(page)
    return dialog if dialog is not None else page


def _dialog_download_button(page, timeout: int = 8000):
    """The confirm 'Download' button INSIDE the file-type dialog, matched by its
    stable test id (not by accessible name, which is just an icon glyph)."""
    loc = _dialog_scope(page).locator(_DIALOG_CONFIRM_SEL)
    try:
        loc.first.wait_for(state="visible", timeout=timeout)
    except Exception:
        pass
    vb = _first_visible(loc)
    if vb is not None and _shows(vb):
        return vb
    # Last resort, a button named Download inside the file-type dialog itself
    # that is not a row's button. One anywhere else on the page belongs to
    # something else.
    dialog = _file_type_dialog(page)
    if dialog is None:
        return None
    cands = dialog.get_by_role("button", name=re.compile(r"^\s*download\s*$", re.I))
    for i in range(min(_safe_count(cands), 12)):
        el = cands.nth(i)
        try:
            tids = _test_ids_of(el)
            if el.is_visible() and not any(t.endswith("download-button") for t in tids):
                return el
        except Exception:
            continue
    return None


def _safe_count(loc) -> int:
    try:
        return loc.count()
    except Exception:
        return 0


def _dialog_open(page) -> bool:
    """Whether the file-type dialog shows, by its PDF choice or its
    Download inside the dialog whenever it is found, and by its Download
    alone when it is not, so a PDF choice elsewhere on the page never counts.
    A copy left hidden in the page does not count either."""
    dialog = _file_type_dialog(page)
    if dialog is not None:
        loc = dialog.locator(_DIALOG_OPEN_SEL)
    else:
        loc = page.locator(_DIALOG_CONFIRM_SEL)
    return any(_shows(loc.nth(i)) for i in range(min(_safe_count(loc), 12)))


def _wait_for_dialog(page, ms: int) -> bool:
    """Whether the file-type dialog shows within `ms`. Any of its controls
    that shows counts, where page.wait_for_selector looks at the first one
    in the page alone, a radio button that may be drawn by its label."""
    import time
    deadline = time.monotonic() + ms / 1000.0
    while True:
        if _dialog_open(page):
            return True
        if time.monotonic() >= deadline:
            return False
        page.wait_for_timeout(250)


def close_file_type_dialog(page, quiet: bool = False) -> None:
    """Close the file-type dialog when it shows, once, through its own
    Cancel or Close, or with Escape sent to one of its own controls that
    shows when it has neither. Both are looked for only inside the dialog
    itself, so with no dialog element of its own to look in nothing is
    sent at all. Nothing outside that dialog is pressed, so a chat window or
    a dialog of anything else is left as it is.

    The Cancel or Close goes through pressing.click like every press. A
    dialog that is still there afterwards stops the run, since every press
    after it would land on the dialog. Right after a document is saved and
    recorded this is `quiet`. A refusal made before anything was pressed
    then leaves the dialog for the next document, whose own close is the
    first press of its Cancel. A stop that came once the press was tried,
    one that may have gone to something else, stops the run there all the
    same, quiet or not."""
    if not _dialog_open(page):
        return
    try:
        dialog = _file_type_dialog(page)
        closer = own = None
        if dialog is not None:
            closer = _first_visible(dialog.get_by_role("button", name=_CLOSE_NAME))
            if closer is not None and not _shows(closer):
                closer = None
            if closer is None:
                own = _first_visible(dialog.locator(_DIALOG_OPEN_SEL))
                if own is not None and not _shows(own):
                    own = None
        if closer is not None:
            pressing.click(page, closer, css=pressing.BUTTONS,
                           what="the Cancel of the file type dialog", words=_words(),
                           step="close the file type dialog")
        elif own is not None:
            # A key goes to the element that has the focus. It is sent only
            # once one of the dialog's own controls holds the focus, never
            # to whatever else on the page has it.
            own.focus(timeout=3000)
            if _safe_count(dialog.locator(":focus")) == 1:
                own.press("Escape", timeout=3000)
        page.wait_for_timeout(700)
    except pressing.Stop as stop:
        if not quiet or stop.after_a_press:
            raise
        log.info("the file type dialog was left open (%s)", type(stop).__name__)
        return
    except Exception as e:
        log.info("the file type dialog could not be closed (%s)", type(e).__name__)
    if _dialog_open(page) and not quiet:
        raise pressing.Stop("close the file type dialog", "the dialog did not close", [
            "The file type dialog was open and would not close, so nothing was "
            "pressed for this document.",
            "Close it in the browser window, then press Resume here, or run this again."])


# How long the file-type dialog is given to open after its row's Download,
# and the dialog's Download is given to start its download.
DIALOG_WAIT_MS = 10000
DOWNLOAD_WAIT_MS = 45000


def download_document(page, category: str, date: str, out_path) -> bool:
    """Download one statement or year-end summary PDF. Its row's Download
    button is pressed once, the plain PDF is chosen in the Select File Type
    dialog, the dialog's own Download is pressed once, and the download
    event is saved.

    Every press goes through paperpull_core.pressing and none is forced, so
    a control with anything on top of it is never pressed and the run stops
    there. A press that does not bring what it should, the dialog after the
    row's button or a download after the dialog's, is not made again and
    the run stops (pressing.Stop). This used to try a second time and go on
    to the next document, so a press that had opened something else was
    followed by more presses, on whatever it had opened.

    False only when the row's button is not on the page or the page has it
    turned off, and then nothing was pressed for this document, or when the
    download came and could not be saved. A turned off button leaves its
    document for review and the next run, and the run goes on
    (pressing.TurnedOff). The dialog is left open once the statement is
    saved, for the app to close once it has recorded the statement as
    saved, so a stop at the close never loses a saved statement
    (close_file_type_dialog)."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    words = _words()
    if category == "Year-End Summary":
        sel = _by_test_id("$=", f"/year-end-summary/{date[:4]}/download-button")
        thing = "the %s year-end summary" % date[:4]
    else:
        sel = _by_test_id("$=", f"/{date}/download-button")
        thing = "the statement dated %s" % date
    button = "the Download button of %s" % thing

    close_file_type_dialog(page)   # one the document before left open
    expand_sections(page)          # Older Statements / Year End Summary open

    btn = _first_visible(page.locator(sel))
    if btn is None or not _shows(btn):
        log.info("row download button not found for %s %s (sel=%s)", category, date, sel)
        return False
    # Read at the last moment before the press, after the sections above
    # have opened and waited, since the page can rename a kept row meanwhile.
    if stayed_from_the_card_before(page, category, date):
        raise KeptRow(thing)
    try:
        pressing.click(page, btn, css=sel, what=button, words=words,
                       step="press a download button")
    except pressing.TurnedOff:
        log.info("%s is turned off on the page, so nothing was pressed and it is left for "
                 "review", button)
        return False

    if not _wait_for_dialog(page, DIALOG_WAIT_MS):
        log.info("file-type dialog did not open for %s %s", category, date)
        raise pressing.no_answer("open the file type dialog", "the dialog did not open",
                                 "%s was pressed once and the file type dialog did not "
                                 "open." % ("T" + button[1:]))

    _choose_pdf(page, thing, words)
    confirm = _dialog_download_button(page)
    if confirm is None:
        raise pressing.Stop("find the dialog download", "the dialog has no download", [
            "The file type dialog for %s showed no Download of its own, so "
            "nothing in it was pressed." % thing,
            "Nothing more was pressed.", pressing.AGAIN])

    from paperpull_core.receipt_pdf import save_download
    try:
        # The press is given as long as the download, since Playwright's
        # wait on what a press starts runs on the press's own time.
        with page.expect_download(timeout=DOWNLOAD_WAIT_MS) as dl:
            pressing.click(page, confirm, css="%s, %s" % (_DIALOG_CONFIRM_SEL, pressing.BUTTONS),
                           what="the Download of the file type dialog for %s" % thing,
                           words=words, step="press the dialog download",
                           timeout=DOWNLOAD_WAIT_MS)
        download = dl.value
    except Exception as e:
        log.info("no download came (%s)", type(e).__name__)
        raise pressing.no_answer("download from the dialog", "no download came",
                                 "The Download of the file type dialog for %s was pressed "
                                 "once and no download came." % thing)
    try:
        save_download(download, out_path)
    except Exception as e:
        log.info("the download could not be saved (%s)", type(e).__name__)
        return False
    return True


_BLOB_FETCH_JS = r"""async () => {
    const f = document.querySelector("iframe[src^='blob:'], embed[src^='blob:']");
    const src = f && f.src;
    if (!src) return null;
    const r = await fetch(src);
    const buf = await ppRead(r);
    let s = ''; for (let i = 0; i < buf.length; i++) s += String.fromCharCode(buf[i]);
    return btoa(s);
}"""


def download_by_url(page, url: str, out_path) -> bool:
    """Download a document PDF from a direct/API URL. Handles both a real file
    download and an inline blob-iframe render."""
    if not url:
        return False
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    full = url if url.startswith("http") else BASE + url
    # A stored record must not be able to steer this anywhere but the
    # provider's own site. Before this check the value went straight to
    # page.goto in the signed-in tab.
    if not is_safe_url(full):
        from paperpull_core.urls import where_it_leads
        log.error("refusing a URL that is not on this provider's host, at %s", where_it_leads(full))
        return False
    try:
        with page.expect_download(timeout=25000) as dl:
            try:
                page.goto(full)
            except Exception as e:
                if "download is starting" not in str(e).lower():
                    raise
        from paperpull_core.receipt_pdf import save_download
        save_download(dl.value, out_path)
        return True
    except Exception:
        pass
    try:
        page.wait_for_selector("iframe[src^='blob:'], embed[src^='blob:']", timeout=15000)
        page.wait_for_timeout(1200)
        b64 = intake.evaluate(page, _BLOB_FETCH_JS)
        if b64:
            data = intake.decode(b64)
            if b"%PDF-" in data[:1024]:
                shared_folder.write_bytes(out_path, data)
                return True
    except Exception as e:
        log.info("download_by_url blob fallback failed: %s", type(e).__name__)
    return False


def download_named(page, title: str, out_path) -> bool:
    """Click the download control for the document whose title/date matches, and
    capture the resulting download event to out_path. Falls back to a direct PDF
    href if clicking does not fire a download event."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    needle = re.sub(r"\s+", " ", title).strip()
    date_hint, _ = parse_period_date(title)

    control = None
    href_hit = ""
    try:
        loc = page.locator("a[download], a[href*='.pdf'], a, button, [role='button']")
        for i in range(min(loc.count(), 500)):
            el = loc.nth(i)
            try:
                own = (el.inner_text(timeout=400) or "") + " " + \
                    (el.get_attribute("aria-label") or "")
            except Exception:
                continue
            href = el.get_attribute("href") or ""
            has_dl_attr = el.get_attribute("download") is not None
            is_pdf_href = bool(re.search(r"\.pdf(\?|$)", href, re.I))
            says_dl = bool(re.search(r"download|\bpdf\b|save\s+pdf|view\s+pdf", own, re.I))
            if not (has_dl_attr or is_pdf_href or says_dl):
                continue
            if re.search(r"\b(csv|excel|xlsx?|ofx|qfx|qbo)\b", own, re.I):
                continue
            if FORBIDDEN_CONTROL_RE.search(own) and not (has_dl_attr or is_pdf_href):
                continue
            hay = own
            if needle.lower()[:30] not in hay.lower():
                try:
                    hay = el.evaluate(
                        "el => { let n = el; for (let i=0;i<8 && n;i++){ n=n.parentElement;"
                        " if(n && (n.innerText||'').length>8) return n.innerText; } return ''; }")
                except Exception:
                    hay = ""
            hay_l = (hay or "").lower()
            matched = needle.lower()[:30] in hay_l
            if not matched and date_hint:
                dm = MONTH_YEAR_RE.search(needle)
                if dm and dm.group(0).lower() in hay_l:
                    matched = True
            if matched:
                control = el
                href_hit = href if (is_pdf_href or has_dl_attr) else ""
                break
    except Exception:
        pass

    if control is None:
        log.info("download control not found for %r", title)
        return False

    from paperpull_core.receipt_pdf import save_download
    try:
        with page.expect_download(timeout=45000) as dl:
            pressing.click(page, control, css="a, button, [role=button]",
                           what="the download control for this document",
                           words=_words(), step="press a download control")
        save_download(dl.value, out_path)
        return True
    except Exception as e:
        log.info("download click did not fire an event: %s", type(e).__name__)
    if href_hit:
        return download_by_url(page, href_hit, out_path)
    return False


# ---------------------------------------------------------------------------
# Document source pages. document_source_urls() yields (url, label) pairs that
# cmd_discover scans. Repair the URLs after paperpull amex diagnose confirms the real ones.
# ---------------------------------------------------------------------------
STATEMENT_URLS = [
    URLS["statements"],
]
YEAR_END_URL = URLS["year_end"]
TAX_URL = URLS["tax"]


def document_source_urls() -> List[Tuple[str, str]]:
    """(url, source_label) pairs to scan for downloadable documents."""
    pairs = [(u, "statements") for u in STATEMENT_URLS]
    pairs.append((YEAR_END_URL, "year-end"))
    if TAX_URL not in [u for u, _ in pairs]:
        pairs.append((TAX_URL, "tax"))
    return pairs


# ---------------------------------------------------------------------------
# Host allowlist. Added repo-wide after a review found this app would fetch or
# navigate to whatever URL a stored record or a page attribute contained, using
# the live signed-in session. Parsed, never a string prefix, so a lookalike
# host cannot walk through.
# ---------------------------------------------------------------------------
ALLOWED_HOSTS = {'americanexpress.com'}


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    from paperpull_core.urls import is_safe_url as _host_allows
    return _host_allows(url, ALLOWED_HOSTS)
