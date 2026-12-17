"""Republic Services' site, as far as one recording shows it.

When the site changes, repair this file only.

STATUS, built from crazyhorse90210's recording of 2026-12-08 (#286) and
updated from live runs. What the recording showed is marked RECORDED,
and what this app does where it showed nothing is marked NOT SHOWN.

RECORDED
  * The invoices are a table on a page of the signed-in site, inside an
    open shadow root, in the shown panel of a list of four tabs. Each row
    holds three cells. The first cell holds one control, a link drawn as a
    button, whose only words are the invoice number, four digits, a dash and
    nine digits (INVOICE_NUMBER_RE). The other two cells hold words the
    recording does not keep.
  * Pressing that control opens a new tab, and the tab goes to the invoice's
    PDF on Amazon S3, an address signed for a while (a presigned GET), of
    the shape
        https://<bucket>.s3.<region>.amazonaws.com/pdfs/<year>/<Month>/
            <folder>/<12 digits>_<13 digits>_<8 digits>.pdf?X-Amz-...
    where the bucket's name ends in twelve digits and that same region. The
    browser began a download of that address as well. Nothing on
    republicservices.com was asked by the press.
  * SEEN ON A LIVE RUN (0.75.0). The press first asks Republic Services'
    own payment service for the invoice's PDF and is answered with its
    address, and the tab then opens there. A browser that shows PDFs rather
    than downloading them draws it in its own PDF viewer, frames inside the
    tab at chrome-extension:// and at the PDF's address once more. Those
    frames are not where the tab went, so only the tab's own address is
    weighed, and the frames are counted for a failure file.
  * SEEN ON A LIVE RUN (0.76.0). A full run heard the payment service's
    GET for the invoice PDF, answered with data.invoiceNumber and data.url.
    A Pilot heard no request. The PDF shown in Chrome had a title without
    the invoice number, and the tab's address failed the recorded shape.
    An answer heard for the press can now identify another safe S3 PDF
    address by naming both the pressed invoice and the exact tab address.
  * SEEN ON A TESTER'S FAILURE FILES (0.77.0). A Resume run saw the same
    GET answered 200 with data.invoiceNumber and data.url, yet the run's own
    listener did not count it as vouching, and a Pilot again saw no request.
    Why is not shown. An answer from a frame inside the page or its tab is
    now counted (a guess, the page held one iframe), and a failure file
    says how far each answer got (_payment_check) and where it came from.
    An address only the payment answer vouched for is read from the
    browser's own answer once its request has finished, else asked once
    more, exactly that address, no redirect followed and only a body that
    starts as a PDF kept (_exactly, _pdf_bytes). Playwright's context request sends the
    context's cookies for that host only, none of Republic's.
  * SEEN ON A TESTER'S FAILURE FILE (0.79.0). A Pilot's tab went to one
    address on a host of the recorded shape, five path segments, a file name
    ending in .pdf that held the invoice number's digits, and a folder that
    does not begin /pdfs/<year>/<Month name>/. No payment answer was heard
    in ten seconds, so none could vouch for it. Such an address is now taken
    when its file name holds the pressed invoice's number whole, not marked
    by letters (a "-R" after it is another document), and no other invoice's
    number is in it (_named_pdf_url). That the number was whole there is NOT
    SHOWN, since that file's fact joined the digit groups. Nor is it shown
    that no payment request was made, since only answers were counted. One
    that was asked and is not answered in ten seconds stops the run, and a
    failure file now counts those asked and those not finished.
    A failure file now says how the name holds it and the shape of each
    path segment and of the file name, in fixed words and counts
    (_number_in_name, _path_shape, _name_shape).
  * The 13 digits are as many as the invoice number's own. That they ARE
    the invoice number without its dash is INFERRED, not shown, since the
    recording masks digits. This app reads them so (PDF_PATH_RE), and an
    address whose middle part is not the pressed invoice's number is never
    taken, so a wrong inference stops every invoice and saves nothing
    wrong. The tester is asked to confirm it on the first Pilot.
  * The bucket is matched by its shape, three words and twelve digits and
    the host's region, not by its name, since the recording masks it. Once
    a live run shows the twelve digits are Republic Services' own account,
    pin them here.

NOT SHOWN, and so refused or left alone
  * The page's address and the tab's name. Nothing is opened by address.
    The person leaves the invoices showing in the Republic Services tab
    and the run reads that tab.
  * The words of a row's other two cells. Exactly one of them has to read
    as a date (DATE_FORMS) and at most one as an amount, or the listing
    stops with nothing recorded.
  * Paging. A control for more, older, earlier, the next or the previous
    page, or a page number, shown beside the invoices, is never pressed.
    The invoices shown are listed and the listing is not noted whole, so
    a Resume after it stops and asks for a run that lists.
  * More than one service account. Nothing on a row says whose it is, so
    the invoice number is what keeps two apart. Which account an invoice
    belongs to is not said.
  * The PDF's own text. It is checked against every listed invoice
    (identity.distinguish), so a PDF that prints another listed invoice's
    number is refused.

A SESSION is proven by the list, at least one invoice row shown in the tab,
never by the absence of a sign-in page.

SAFETY. A waste and recycling hauler's account, with bill payments, autopay,
saved cards and bank accounts, pickups to schedule, containers to order and
service to start, change or stop.
  Strictly READ-ONLY. One control is ever pressed, an invoice's own link,
  checked by its own words to be exactly that invoice's number
  (is_invoice_button), through the core (pressing.click). Nothing is typed,
  selected, submitted or confirmed. Nothing is pressed unless the browser's
  downloads are pointed at this app's own folder, and a download the press
  begins is canceled and its file deleted. The PDF is read from the tab the
  press opened, or its exact address asked once more with no redirect
  followed, and only at an S3 PDF address of the recorded shape, one the
  payment service confirmed, or one whose file name holds the invoice's
  number whole. Pages are read only on republicservices.com and its
  subdomains (is_safe_url).
"""
from __future__ import annotations

import hashlib
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from typing import List, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from paperpull_core import intake, pressing, redirects
from paperpull_core.closing_tabs import close_tab
from paperpull_core.controls import SETTINGS_CONTROL_RE, AUTH_CONTROL_RE
from paperpull_core.dates import checked as _checked_date
# Everything on its way into a diagnostic file goes through here.
from paperpull_core.redact import redact, set_private_words  # noqa: F401
from paperpull_core.urls import host_of
from paperpull_core.urls import is_safe_url as _host_allows
from paperpull_core.words import words_for
# re-exported: the docs module calls it as site.set_download_dir
from paperpull_core.capture import set_download_dir  # noqa: F401

log = logging.getLogger("republicservices_docs.site")

# Every host this app will read a page from. Anything else is refused. The
# site the request names is www.republicservices.com, a subdomain, so it is
# in, and so is any other subdomain a sign-in hands over to.
ALLOWED_HOSTS = ("republicservices.com",)

BASE = "https://www.republicservices.com"
URLS = {
    "home": BASE + "/",
    # login.bat opens this, the sign-in address the request names (#286).
    "login": BASE + "/",
}

PROVIDER = "Republic Services"


class SessionExpired(RuntimeError):
    """Republic Services showed a sign-in page instead of the invoices."""


class ListStopped(RuntimeError):
    """The invoice list showed something this app cannot read whole, so
    nothing of it is recorded. In a download, the list read again did not
    show the invoice as it was listed, so the run stops with the list
    unread."""


class NoList(ListStopped):
    """The tab showed no invoice row within the wait, or is not on the
    site. Says nothing about whether there are invoices, and nothing about
    the session. A list that did not show, so a list stop."""


def is_safe_url(url: str) -> bool:
    """True only for an https URL on one of this provider's own hosts.

    The check itself lives in the core, so all of them answer the same way.
    This app keeps the hosts, which is the part that really is its own."""
    return _host_allows(url, ALLOWED_HOSTS)


def _words():
    return words_for(PROVIDER, sys.modules[__name__])


# ---------------------------------------------------------------------------
# HARD SAFETY GUARD. Tuned for a waste and recycling hauler's bills, in
# English. Never pay, never set up autopay or save a card or bank account,
# never schedule, add or change a pickup, never order or swap a container,
# never start, move, pause or stop service, never report or dispute
# anything, never switch how bills arrive, never change a setting.
# ---------------------------------------------------------------------------
FORBIDDEN_CONTROL_RE = re.compile(
    # Money moving. "Pay" at the start of a word, as in Paybills, and in
    # QuickPay and ePay, while a word that only ends in its letters,
    # Display, stays allowed.
    r"(transfer|\bwire\b|\bpay|quick\s*pay|\be-?pay|\bpaid\b|payment|autopay|auto\s*pay|"
    r"\bpayees?\b|\bdeposit|withdraw|\brefund|\bsend\b|\bstop\b|\bwallet\b|"
    r"\b(credit|debit)\s+cards?\b|\bbank\s+accounts?\b|\bsaved\s+(cards?|accounts?)\b|"
    r"\bpromise\s+to\s+pay|\bextension\b|\bbalance\s+due\b|"
    # Pickups, containers and service
    r"\bschedul|\bpick\s*-?\s*ups?\b|\bbulk\b|\bextra\b|\bspecial\s+collection|"
    r"\bcontainers?\b|\bcarts?\b|\bbins?\b|\bdumpsters?\b|\broll\s*-?\s*off|"
    r"\b(start|add|change|move|transfer|pause|suspend|resume|stop|cancel|new)\s+"
    r"(my\s+|your\s+|the\s+|a\s+)?services?\b|\bservice\s+requests?\b|"
    r"\bvacation\s+hold|\bhold\b|\bmoving\b|\bmissed\b|\breport\s+(a|an)\b|"
    r"\bdispute|\bclaim|\bfeedback|\bsurvey|\breview\b|\bquote\b|"
    r"\bapply\b|\bapplication|\bbuy\b|\bpurchase|\bshop\b|\bupgrade|\bdowngrade|"
    r"\boffers?\b|\bdeals?\b|\bpromo|"
    # Opening anything but a document, adding an account or a person,
    # closing. "Open" and "View" alone are a document's own button, and
    # beside an account's word they need an invoice, a bill or a document
    # after it.
    r"\bopen\b[\w\s-]{0,30}?\b(accounts?|services?)\b"
    r"(?!\s+(accounts?\s+)?(invoices?|bills?|statements?|documents?))|"
    r"\badd\b[\w\s-]{0,20}?\b(accounts?|users?|propert(y|ies)|address(es)?|locations?)\b|"
    r"\blink\s+(an?\s+|my\s+|your\s+)?(accounts?|propert(y|ies))\b|"
    r"\bclose\s+(my\s+|the\s+|this\s+|an?\s+)?account|"
    # Ordering, requesting, signing and uploading, and how bills arrive. A
    # paper bill or a copy can carry a fee, and a switch to or from
    # paperless billing changes how they arrive.
    r"\border\b|\brequest|\bupload|\bsign\b|\be-?sign|\bpaper\b|\bpaperless|\bcop(y|ies)\b|"
    r"\bduplicate|\breprint|\bswitch\s+to\b|delivery\s+(preference|option)|\bgo\s+green\b|"
    # eBill is as often the paperless sign-up as a document, so it is
    # refused alone and beside any other word.
    r"\be-?bills?\b|"
    # Printing opens the browser's own print dialog, and resending,
    # forwarding or sharing an invoice sends it somewhere.
    r"\bprint|\bre-?send|\bforward|\bshar(e|es|ed|ing)\b|"
    # The account and the person's own data
    r"\balerts?\b|\bnotifications?\b|\breminders?\b|\btext\s+(alerts?|messages?)\b|"
    r"\benrol|\bregister|\bnickname|\bauthori[sz]|"
    r"\bpassword|\bpasscode|\busername|\bprofile\b|\bsettings?\b|\bpreferences?\b|"
    r"\baddress\b|\be-?mail\b|\bphone\b|contact\s+(us|info|information|details)|\bchat\b|"
    # Word boundaries on both sides of the verb stems, so "Credit" stays
    # allowed.
    r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|\bmodif|"
    r"\bset\s+up\b|\bdelet|\bremov(e|es|ed|ing|al)\b|\bcancel|\bsubmit|\bconfirm\b|"
    r"\baccept\b|\bagree\b|\bmark\s+as\s+read\b|\barchive\b|"
    r"log\s*out|logout|log\s*off|sign\s*out|sign\s*off)",
    re.I)

# What a document control may look like. A control must match this AND not
# match the blocklist.
SAFE_DOC_CONTROL_RE = re.compile(
    # "Open" and "View" alone are a document's own button. Beside any other
    # word they need a document's word too, since "Open a new account"
    # opens one.
    r"(download|\bpdf\b|^\s*view\s*$|^\s*open\s*$|"
    r"invoices?\b|\bbills?\b|statements?\b|documents?\b|"
    r"\bbilling\s+(history|statements?|documents?)\b|"
    r"(show|load|see|view)\s+(more|all|older))", re.I)


def is_safe_control(name: str) -> bool:
    name = (name or "").strip()
    if not name:
        return False
    if (FORBIDDEN_CONTROL_RE.search(name) or SETTINGS_CONTROL_RE.search(name)
            or AUTH_CONTROL_RE.search(name)):
        return False
    return bool(SAFE_DOC_CONTROL_RE.search(name))


# An invoice's own link reads its number and nothing else (RECORDED).
INVOICE_NUMBER_RE = re.compile(r"[0-9]{4}-[0-9]{9}")


def is_invoice_button(label, number: str = "") -> bool:
    """Whether `label` is an invoice's own link, its number and nothing
    else, and with `number` that invoice's. The one control this app
    presses. Digits and a dash name nothing that pays or changes, and the
    guard above is asked as well."""
    if not isinstance(label, str):
        return False
    text = re.sub(r"\s+", " ", label).strip()
    if not INVOICE_NUMBER_RE.fullmatch(text):
        return False
    if number and text != number:
        return False
    return not (FORBIDDEN_CONTROL_RE.search(text) or SETTINGS_CONTROL_RE.search(text)
                or AUTH_CONTROL_RE.search(text))


PRESS_GUARDS = (is_invoice_button,)


# ---------------------------------------------------------------------------
# The invoice's PDF address (RECORDED shape)
# ---------------------------------------------------------------------------
_MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August",
                "September", "October", "November", "December")
# <bucket>.s3.<region>.amazonaws.com, the bucket's name ending in twelve
# digits and the host's own region, as recorded.
S3_HOST_RE = re.compile(
    r"(?P<bucket>[a-z][a-z0-9]*(?:-[a-z0-9]+)*-[0-9]{12}-(?P<region>us-[a-z]+-[0-9]))"
    r"\.s3\.(?P=region)\.amazonaws\.com")
PDF_PATH_PREFIX = r"/pdfs/(?P<year>[0-9]{4})/(?P<month>%s)/" % "|".join(_MONTH_NAMES)
PDF_PATH_RE = re.compile(
    PDF_PATH_PREFIX + r"[A-Za-z0-9_.-]{1,128}/"
    r"(?P<name>[0-9]{12}_(?P<number>[0-9]{13})_[0-9]{8}\.pdf)")
VOUCHED_PDF_PATH_RE = re.compile(
    r"/(?:(?!\.{1,2}/)[A-Za-z0-9_.-]+/){0,4}[A-Za-z0-9_.-]+\.pdf")
PAYMENT_PDF_PATH_RE = re.compile(r"/aa/payment/api/v1/accounts/[0-9]+/invoices/[0-9]+/pdf")


def _url_parts(url):
    if not isinstance(url, str) or not url:
        return None
    try:
        return urlsplit(url)
    except ValueError:
        return None


def _s3_pdf_path(url, *, recorded: bool = False) -> str:
    parts = _url_parts(url)
    if parts is None:
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    # urlsplit drops tabs and line breaks before it parses, so the path it
    # checks would not be the address that is then fetched.
    if re.search(r"[\s\\]", url):
        return ""
    if (parts.scheme != "https" or parts.username or parts.password
            or port not in (None, 443) or parts.fragment or "@" in parts.netloc):
        return ""
    host = (parts.hostname or "").lower()
    if not S3_HOST_RE.fullmatch(host) or host_of(url) != host:
        return ""
    if not recorded and (":" in parts.netloc or "#" in url):
        return ""
    return parts.path


def invoice_of_pdf_url(url) -> str:
    """The invoice digits from an S3 PDF address of the recorded shape."""
    m = PDF_PATH_RE.fullmatch(_s3_pdf_path(url, recorded=True))
    return m.group("number") if m else ""


def _vouched_pdf_url(url) -> bool:
    return bool(VOUCHED_PDF_PATH_RE.fullmatch(_s3_pdf_path(url)))


def _digits(number: str) -> str:
    return re.sub(r"[^0-9]", "", number)


def _marked(text: str, number: str) -> bool:
    """Whether `text`, a file name or a folder, holds the invoice's number
    marked by letters, which makes it another document (a reversal, a credit
    or an adjustment). A letter touches it, or a separator and a run of one
    to three letters follow it, as in "-R", "_CR" or "-ADJ2". The .pdf of a
    file name is no such run."""
    text = text[:-4] if text.lower().endswith(".pdf") else text
    forms = "|".join(re.escape(f) for f in (number, _digits(number)) if f)
    return bool(forms) and bool(re.search(
        r"[A-Za-z](?:%s)(?![0-9])"
        r"|(?<![0-9])(?:%s)(?:[A-Za-z]|[^0-9A-Za-z]+[A-Za-z]{1,3}(?![A-Za-z]))"
        % (forms, forms), text))


def _holds_another_number(text: str, number: str) -> bool:
    """Whether `text`, a path or a file name, holds anything else shaped like
    an invoice's number, listed or not: another group of exactly as many
    digits, or another number in the page's own dashed form."""
    digits = _digits(number)
    return (any(len(g) == len(digits) and g != digits for g in re.findall(r"[0-9]+", text))
            or any(n != number for n in re.findall(
                r"(?<![0-9])%s(?![0-9])" % INVOICE_NUMBER_RE.pattern, text)))


def _download_name_refused(url, number: str) -> bool:
    """Whether the file name a signed address asks S3 to give the download
    (response-content-disposition in its query) is another document's, by
    the rules of the path's own file name: the number marked by letters, or
    another invoice's number. One with no invoice number at all is fine. The
    name is weighed here and goes nowhere else."""
    parts = _url_parts(url)
    for key, value in parse_qsl(parts.query) if parts else ():
        if key.lower() != "response-content-disposition":
            continue
        names = re.findall(r"""filename[*0-9]*\s*=\s*("[^"]*|[^;]*)""", value, re.I)
        for name in names or [value]:
            # filename*=UTF-8''<name> is encoded once more.
            name = unquote(re.sub(r"^[\w-]*'[^']*'", "", name.strip(' "'))).strip()
            if _marked(name, number) or _holds_another_number(name, number):
                return True
    return False


def _number_in_name(url, number: str) -> dict:
    """How the file name of `url` holds the invoice's number, each a yes or
    no. "whole" is its digits as one complete group, "with_separator" the
    number as the page shows it, neither with a digit on either side.
    "marked_by_letters" is a number that is another document's (_marked).
    The other two name nothing, its digits inside a longer group of digits
    ("inside_a_group") and its digits found only when groups are joined
    ("only_together"). The words here and in the shapes below are ones the
    failure file's word list keeps."""
    parts = _url_parts(url)
    name = parts.path.rsplit("/", 1)[-1] if parts else ""
    digits = _digits(number)
    if not digits:
        return {"whole": False, "with_separator": False, "marked_by_letters": False,
                "inside_a_group": False, "only_together": False}

    def alone(text: str) -> bool:
        return bool(re.search(r"(?<![0-9])%s(?![0-9])" % re.escape(text), name))
    whole = alone(digits)
    with_dash = "-" in number and alone(number)
    inside = any(digits in g and g != digits for g in re.findall(r"[0-9]+", name))
    return {"whole": whole, "with_separator": with_dash,
            "marked_by_letters": _marked(name, number), "inside_a_group": inside,
            "only_together": digits in _digits(name) and not (whole or with_dash or inside)}


def _names_another(url, others) -> bool:
    """Whether the number of any invoice in `others` is in the path or the
    query of `url`, its digit groups joined, so that no way of writing it is
    missed. Reading too much here only refuses."""
    parts = _url_parts(url)
    if parts is None:
        return False
    held = _digits(unquote(parts.path + "?" + parts.query))
    return any(_digits(n) and _digits(n) in held for n in others)


def _named_pdf_url(url, number: str, others=()) -> bool:
    """A safe S3 PDF address (the rules of _vouched_pdf_url) whose file name
    holds the pressed invoice's number whole, with that number marked by
    letters nowhere in the path, nothing else shaped like an invoice's number
    in the path, no other listed invoice's number (`others`) anywhere in
    the address, and no file name for the download that is another document's
    (_download_name_refused) (#286)."""
    if not _vouched_pdf_url(url):
        return False
    held = _number_in_name(url, number)
    return ((held["whole"] or held["with_separator"])
            and not any(_marked(text, number) for text in urlsplit(url).path.split("/"))
            and not _holds_another_number(urlsplit(url).path, number)
            and not _download_name_refused(url, number)
            and not _names_another(url, others))


def is_invoice_pdf_url(url, number: str = "") -> bool:
    """An S3 address of the recorded shape, and with `number` one whose
    file name names that invoice (its digits without the dash)."""
    got = invoice_of_pdf_url(url)
    if not got:
        return False
    return not number or got == _digits(number)


# The phrases of a prompt, never a bare product or menu name, which an
# ordinary signed-in page can show too.
SECURITY_CHALLENGE_MARKERS = [
    "one-time code", "one time code", "one-time passcode", "enter the code",
    "verification code", "we sent a code", "are you a robot", "captcha", "access denied",
    "your session has expired", "session timed out", "too many attempts",
]

# Lowercased address fragments of a sign-in page. Not measured on this site.
# They only ever make a page read as signed out, and the password field
# below notices any sign-in form they miss.
LOGIN_URL_MARKERS = ["/login", "/log-in", "/signin", "/sign-in"]

RATE_LIMIT_MARKERS = ["too many requests", "rate limit", "try again later",
                      "temporarily unavailable", "unusual traffic", "http error 429"]


def looks_signed_out(page) -> bool:
    """True where the page is a sign-in page by its address, shows a
    password field, or cannot say where it is. Never the proof of a
    session, which is the list (shows_invoices)."""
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
    """Republic Services' site, opened in a tab this run opened itself.
    Never in a tab of the person's, which is left where they put it. True
    when the tab ended on the site."""
    if not is_safe_url(URLS["login"]):
        return False
    try:
        page.goto(URLS["login"], wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log.info("sign-in page failed: %s", type(e).__name__)
    try:
        return is_safe_url(page.url or "")
    except Exception:
        return False


# ---------------------------------------------------------------------------
# The invoice list
# ---------------------------------------------------------------------------
LIST_WAIT_MS = 20000
POLL_MS = 250

# The table read through every open shadow root. Shown elements only. A
# row is an invoice row when its first cell holds exactly one shown control
# whose words are exactly an invoice number. Counted beside them, rows of
# those tables with a data cell that are not invoice rows, how many shown
# tables hold invoice rows, and shown controls for more beside them, which
# are never pressed. Words of a row are handed back only for invoice rows.
_ROWS_JS = r"""() => {
  const NUMBER = /^[0-9]{4}-[0-9]{9}$/;
  // In the invoices' own panel: a page number, an arrow, or a control
  // whose whole words are a step through pages, or words about more of
  // the invoices or bills. A bare "more", as in "Learn more about AutoPay",
  // is not one.
  const PAGER = /^(?:[0-9]{1,3}|[<>‹›«»←→]+|next|previous|prev|older|newer|earlier|later|first|last|more|(?:go to )?(?:next|previous|prev|first|last) page|page [0-9]{1,3}|.*\b(?:next|previous) page\b.*|.*\b(?:load|show|view|see) more\b.*|.*\b(?:more|older|earlier|previous|all) (?:invoices|bills)\b.*)$/i;
  // Anywhere else on the page only words about paging through the invoices
  // or bills count, so a "Learn more", an "Invoice History" link or a "View
  // all alerts" never reads as a control for more.
  const MORE = /\b(?:(?:load|show|view|see) more (?:invoices|bills)|(?:more|older|earlier|previous) (?:invoices|bills)|(?:view|see|show) all (?:invoices|bills)|next page|previous page)\b/i;
  const CONTROLS = 'a, button, [role="button"], [role="link"], input[type="button"], input[type="submit"]';
  const roots = [];
  const visit = (root) => {
    roots.push(root);
    for (const e of root.querySelectorAll('*')) if (e.shadowRoot) visit(e.shadowRoot);
  };
  visit(document);
  const shown = (el) => {
    if (!el || !el.isConnected) return false;
    if (typeof el.checkVisibility === 'function'
        && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const words = (el) => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const label = (el) => [words(el), (el.getAttribute('aria-label') || '').trim(),
                         (el.getAttribute('title') || '').trim(), (el.value || '').toString().trim()]
                        .filter(Boolean);
  const tables = [];
  const rows = [];
  let odd = 0;
  let password = 0;
  for (const root of roots) {
    password += root.querySelectorAll('input[type="password"]').length;
    for (const tr of root.querySelectorAll('tr')) {
      if (!shown(tr)) continue;
      const cells = Array.from(tr.children).filter(c => c.tagName === 'TD' || c.tagName === 'TH');
      if (!cells.length) continue;
      const first = cells[0];
      const controls = Array.from(first.querySelectorAll(CONTROLS)).filter(shown);
      const number = controls.length === 1 ? words(controls[0]) : '';
      const table = tr.closest('table');
      if (controls.length === 1 && NUMBER.test(number) && words(first) === number) {
        if (table && !tables.includes(table)) tables.push(table);
        rows.push({number: number, cells: cells.slice(1).map(words), table: tables.indexOf(table)});
      } else {
        rows.push({other: cells.some(c => c.tagName === 'TD') && words(tr) !== '', table: table});
      }
    }
  }
  const kept = [];
  for (const r of rows) {
    if (r.number !== undefined) { kept.push(r); continue; }
    if (r.other && r.table && tables.includes(r.table)) odd += 1;
  }
  let pagers = 0;
  const counted = [];
  const seen = new Set();
  for (const table of tables) {
    const panel = table.closest('[role="tabpanel"]') || table.parentElement || table;
    for (const c of panel.querySelectorAll(CONTROLS)) {
      if (seen.has(c) || !shown(c)) continue;
      seen.add(c);
      const texts = label(c);
      if (texts.some(t => NUMBER.test(t))) continue;
      if (texts.some(t => PAGER.test(t))) { pagers += 1; counted.push(texts[0]); }
    }
  }
  if (tables.length) {
    for (const root of roots) {
      for (const c of root.querySelectorAll(CONTROLS)) {
        if (seen.has(c) || !shown(c)) continue;
        seen.add(c);
        const texts = label(c);
        if (texts.some(t => NUMBER.test(t))) continue;
        if (texts.some(t => MORE.test(t))) { pagers += 1; counted.push(texts[0]); }
      }
    }
  }
  return {rows: kept, tables: tables.length, odd: odd, pagers: pagers, password: password,
          pager_labels: counted.slice(0, 10).map(t => t.slice(0, 80))};
}"""

_MONTHS = {m.lower(): i + 1 for i, m in enumerate(_MONTH_NAMES)}
_MONTHS.update({m[:3].lower(): i + 1 for i, m in enumerate(_MONTH_NAMES)})
_MONTHS["sept"] = 9
DATE_FORMS = (
    re.compile(r"(?P<m>[0-9]{1,2})/(?P<d>[0-9]{1,2})/(?P<y>[0-9]{4})"),
    re.compile(r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})"),
    re.compile(r"(?P<mon>[A-Za-z]{3,9})\.? (?P<d>[0-9]{1,2}),? (?P<y>[0-9]{4})"),
)
AMOUNT_RE = re.compile(r"-?\$ ?-?[0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2}|-?[0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2}")


def cell_date(text) -> str:
    """A cell that is a date and nothing else, as YYYY-MM-DD, else ""."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    for form in DATE_FORMS:
        m = form.fullmatch(s)
        if not m:
            continue
        g = m.groupdict()
        month = int(g["m"]) if g.get("m") else _MONTHS.get((g.get("mon") or "").lower(), 0)
        if not month:
            return ""
        return _checked_date("%s-%02d-%02d" % (g["y"], month, int(g["d"])), "") or ""
    return ""


def cell_amount(text) -> str:
    """A cell that is an amount and nothing else, as printed, else ""."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s if AMOUNT_RE.fullmatch(s) else ""


@dataclass(frozen=True)
class Invoice:
    number: str
    date: str
    amount: str = ""


@dataclass
class Listing:
    invoices: List[Invoice]
    pager: bool = False


def invoices_of(state) -> Listing:
    """The invoices a read of the tab holds, or ListStopped for anything
    this app cannot read whole. Shapes only in the reason, never a value."""
    if not isinstance(state, dict):
        raise ListStopped("the invoice list could not be read")
    rows = state.get("rows")
    if not isinstance(rows, list):
        raise ListStopped("the invoice list could not be read")
    if int(state.get("tables") or 0) > 1:
        raise ListStopped("invoices show in more than one table")
    if int(state.get("odd") or 0):
        raise ListStopped("the invoice table holds a row that is not an invoice")
    out: List[Invoice] = []
    seen = set()
    for row in rows:
        number = str((row or {}).get("number") or "")
        cells = [str(c or "") for c in ((row or {}).get("cells") or [])]
        if not INVOICE_NUMBER_RE.fullmatch(number):
            raise ListStopped("an invoice's number could not be read")
        if number in seen:
            raise ListStopped("an invoice number shows twice")
        seen.add(number)
        dates = [d for d in (cell_date(c) for c in cells) if d]
        amounts = [a for a in (cell_amount(c) for c in cells) if a]
        if len(dates) != 1:
            raise ListStopped("an invoice row shows %s date this app reads"
                              % ("no" if not dates else "more than one"))
        if len(amounts) > 1:
            raise ListStopped("an invoice row shows more than one amount")
        out.append(Invoice(number, dates[0], amounts[0] if amounts else ""))
    return Listing(out, pager=bool(state.get("pagers")))


def cell_shapes(state) -> list:
    """For the failure file, each invoice row's other cells as the kinds
    of thing they hold, words of ours only."""
    out = []
    for row in (state or {}).get("rows") or []:
        kinds = []
        for c in (row or {}).get("cells") or []:
            c = str(c or "")
            kinds.append("date" if cell_date(c) else "amount" if cell_amount(c)
                         else "empty" if not c.strip() else
                         "digits" if re.search(r"[0-9]", c) else "words")
        out.append(kinds)
    return out[:40]


def _read(page) -> dict:
    try:
        state = page.evaluate(_ROWS_JS)
    except Exception as e:
        raise ListStopped("the invoice list could not be read (%s)" % type(e).__name__)
    if not isinstance(state, dict):
        raise ListStopped("the invoice list could not be read")
    return state


def _signed_out_now(page, state) -> bool:
    if int(state.get("password") or 0):
        return True
    try:
        url = (page.url or "").lower()
    except Exception:
        return True
    return not url or any(m in url for m in LOGIN_URL_MARKERS)


# The last listing's facts, for the run to say.
LAST = {"shown": 0, "pager": False, "shapes": []}


def read_listing(page, wait_ms: int = LIST_WAIT_MS) -> Listing:
    """The invoices the open tab shows, once at least one row shows.

    SessionExpired for a sign-in page or a password field, NoList when no
    row came within `wait_ms`, ListStopped for a list that cannot be read
    whole. A tab off republicservices.com is never read."""
    try:
        where = page.url or ""
    except Exception:
        where = ""
    if not is_safe_url(where):
        raise NoList("the tab is not on republicservices.com")
    waited = 0
    while True:
        state = _read(page)
        if _signed_out_now(page, state):
            raise SessionExpired("Republic Services shows a sign-in page")
        if state.get("rows"):
            LAST["shapes"] = cell_shapes(state)
            got = invoices_of(state)
            LAST["shown"], LAST["pager"] = len(got.invoices), got.pager
            return got
        if waited >= wait_ms:
            raise NoList("no invoice row showed")
        page.wait_for_timeout(POLL_MS)
        waited += POLL_MS


def shows_invoices(page) -> bool:
    """Login's proof of a session, at least one invoice row shown and read.
    Raises SessionExpired for a sign-in page."""
    try:
        return bool(read_listing(page).invoices)
    except (NoList, ListStopped):
        return False


TITLE = "Invoice"


def collect_documents(page, keep=None, config: Optional[dict] = None) -> List[dict]:
    """Every invoice the open tab shows, newest first as the page lists
    them. `keep` takes a year, as scope.period_filter gives it."""
    if page is None:
        raise NoList("no tab to read")
    got = read_listing(page)
    rows = []
    for inv in got.invoices:
        if keep is not None and not keep(inv.date[:4]):
            continue
        rows.append({"title": TITLE, "date": inv.date, "account": "",
                     "category": "Statement", "item_id": inv.number,
                     "amount": inv.amount, "href": ""})
    return rows


# ---------------------------------------------------------------------------
# One invoice's PDF
# ---------------------------------------------------------------------------
POPUP_WAIT_MS = 30000
SECOND_WAIT_MS = 1500

# sha256 of each PDF this process kept, with its invoice number. Bytes one
# invoice already gave are never kept for another.
_KEPT: dict = {}


def _stop(said: str, reason: str, facts: Optional[dict] = None):
    stop = pressing.no_answer("save the invoice", reason, said)
    stop.facts = dict(facts or {})
    return stop


# The browser's own PDF viewer, Chrome's and every browser built on it. It
# draws a PDF a tab opens in frames inside that tab (#286).
PDF_VIEWER_PREFIX = "chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/"


def address_kind(url) -> str:
    """What an address heard after the press is, in the app's own words,
    for the failure file. Never the address."""
    url = url if isinstance(url, str) else ""
    if invoice_of_pdf_url(url):
        return "invoice_pdf"
    if url.startswith(PDF_VIEWER_PREFIX):
        return "pdf_viewer"
    if is_safe_url(url):
        return "this_site"
    if url.lower().startswith(("https://", "http://")):
        return "other_web"
    return "other"


def _inner(frame) -> bool:
    """True for a frame inside a tab, never the tab's own page."""
    try:
        return frame.parent_frame is not None
    except Exception:
        return False


def _opener(p):
    try:
        return p.opener()
    except Exception:
        return None


def _status(response) -> int:
    try:
        return int(response.status)
    except Exception:
        return 0


def _close_all(pages: list) -> bool:
    ok = True
    for p in pages:
        try:
            if not p.is_closed():
                close_tab(p)
            if not p.is_closed():
                ok = False
        except Exception:
            ok = False
    return ok


# A file the browser is still writing.
_PARTIAL = (".crdownload", ".tmp", ".part")
COPY_WAIT_SECONDS = 5.0
# How long a download that began is waited for to show in the folder, and
# how long a file that will not delete is tried again.
LATE_SECONDS = 3.0
RETRY_SECONDS = 3.0


def _stamp(path):
    try:
        st = path.stat()
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _entries(dl_dir) -> dict:
    """Each file in the app's own download folder with its size and time,
    to tell later what a press wrote there."""
    if dl_dir is None:
        return {}
    try:
        return {p.name: _stamp(p) for p in sorted(Path(dl_dir).iterdir()) if p.is_file()}
    except OSError:
        return {}


def _drop_browser_copies(dl_dir, before: dict, data: bytes = b"", began: bool = False,
                         wait_seconds: float = COPY_WAIT_SECONDS) -> int:
    """Delete what the press made in the app's own download folder: every
    file new or changed since `before`, and any exact copy of `data`. The
    browser writes the download a press began there under the site's own
    name, which carries the invoice's numbers, and a cancel does not take
    that file away. A file still being written is waited for a moment and
    then deleted as it is, and where a download began (`began`) one is
    waited for a moment to show. Nothing else in the folder is touched.
    How many were deleted is returned."""
    if dl_dir is None:
        return 0
    folder = Path(dl_dir)
    started = monotonic()
    while True:
        try:
            here = [p for p in sorted(folder.iterdir()) if p.is_file()]
        except OSError:
            return 0
        made = [p for p in here if before.get(p.name, ()) != _stamp(p)]
        busy = any(p.name.lower().endswith(_PARTIAL) for p in made)
        waited = monotonic() - started
        if waited < wait_seconds and (busy or (began and not made and waited < LATE_SECONDS)):
            sleep(0.1)
            continue
        ours = []
        for p in here:
            mine = p in made
            if not mine and data:
                try:
                    mine = p.stat().st_size == len(data) and p.read_bytes() == data
                except OSError:
                    mine = False
            if mine:
                ours.append(p)
        dropped, left = 0, ours
        # A file the browser still holds open cannot be deleted on Windows,
        # so one that will not go is tried again for a moment.
        give_up = monotonic() + RETRY_SECONDS
        while left:
            held = []
            for p in left:
                try:
                    p.unlink()
                    dropped += 1
                except FileNotFoundError:
                    pass
                except OSError:
                    held.append(p)
            left = held
            if not left or monotonic() >= give_up:
                break
            sleep(0.2)
        if left:
            log.info("%d file(s) the browser wrote for the press could not be deleted", len(left))
        return dropped


def _payment_pdf_response(response) -> bool:
    return _payment_pdf_ask(response.request.method, response.url)


def _payment_pdf_ask(method: str, url: str) -> bool:
    if method != "GET" or not is_safe_url(url):
        return False
    parts = urlsplit(url)
    return "@" not in parts.netloc and bool(PAYMENT_PDF_PATH_RE.fullmatch(parts.path))


def _payment_check(answers: list, url: str, digits: str, finished=None, number: str = "") -> dict:
    """How far each payment answer got toward vouching for `url`, as counts
    only (#286): the answer, a 200, JSON, an object of the right shape, the
    invoice's digits, the tab's exact address, and the same address once
    its query is left off. "vouched" is True when one answer got all the
    way.

    Every count comes from one snapshot of `answers`, since the listener may
    add one while another is read. A body is read only once its request has
    finished (`finished`, a callable, None meaning all have), because
    Playwright's sync body read has no timeout and one that never finishes
    would hang the run. An answer not finished is counted "unread" and never
    vouches."""
    answers = list(answers)
    got = {"seen": len(answers), "ok_status": 0, "unread": 0, "readable": 0, "data": 0,
           "invoice_matches": 0, "invoice_same_number_other_form": 0,
           "address_matches": 0, "address_matches_without_query": 0,
           "names_another_invoice": 0, "vouched": False}
    for response in answers:
        if _status(response) != 200:
            continue
        got["ok_status"] += 1
        if finished is not None and not finished(response):
            got["unread"] += 1
            continue
        try:
            answer = intake.json_of(response)
        except Exception:
            continue
        got["readable"] += 1
        data = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(data, dict):
            continue
        got["data"] += 1
        invoice = data.get("invoiceNumber")
        said = data.get("url")
        # The number as the page shows it, or its digits alone, with any
        # space around it left off. Any other
        # spelling with the same digits ("-R", say) is another document.
        forms = {digits, number} if number else {digits}
        invoice_ok = isinstance(invoice, str) and invoice.strip() in forms
        if isinstance(invoice, str) and not invoice_ok and _digits(invoice) == digits:
            got["invoice_same_number_other_form"] += 1
        address_ok = isinstance(said, str) and said == url
        got["invoice_matches"] += invoice_ok
        got["address_matches"] += address_ok
        if isinstance(said, str) and said.split("?", 1)[0] == url.split("?", 1)[0]:
            got["address_matches_without_query"] += 1
        if isinstance(invoice, str):
            got["names_another_invoice"] += bool(invoice.strip()) and not invoice_ok
        elif isinstance(invoice, int) and not isinstance(invoice, bool):
            got["names_another_invoice"] += invoice != int(digits)
        if invoice_ok and address_ok:
            got["vouched"] = True
    return got


def _payment_vouches(answers: list, url: str, digits: str) -> bool:
    return _payment_check(answers, url, digits)["vouched"]


PAYMENT_FINISH_WAIT_MS = 10000
PDF_FINISH_WAIT_MS = 5000
PDF_LATE_WAIT_MS = 15000


def _counts(text: str) -> dict:
    digits = len(re.findall(r"[0-9]", text))
    letters = len(re.findall(r"[A-Za-z]", text))
    return {"length": len(text), "numbers": digits, "letters": letters,
            "other": len(text) - digits - letters}


def _path_shape(path: str, number: str) -> list:
    """Each folder of a path as one fixed word and counts, never its text,
    for a failure file. The file name is told by _name_shape."""
    months = [m.lower() for m in _MONTH_NAMES]
    out = []
    for text in path.split("/")[1:-1]:
        low = text.lower()
        if not text:
            kind = "empty"
        elif text == "pdfs":
            kind = "recorded word"
        elif text in (number, _digits(number)):
            kind = "invoice number"
        elif re.fullmatch(r"20[0-9]{2}", text):
            kind = "year"
        elif text in _MONTH_NAMES:
            kind = "month name"
        elif low in months:
            kind = "month name other letters"
        elif low in [m[:3] for m in months]:
            kind = "month in three letters"
        elif re.fullmatch(r"0?[1-9]|1[0-2]", text):
            kind = "month number"
        elif re.fullmatch(r"[0-9]+", text):
            kind = "number"
        elif re.fullmatch(r"[A-Za-z]+", text):
            kind = "letters"
        else:
            kind = "other"
        out.append(dict({"kind": kind}, **_counts(text)))
    return out[:20]


_MARKS = {"_": "underline", "-": "minus", ".": "point", "%": "percent"}


def _name_shape(name: str, digits: str) -> list:
    """A file name as its runs in order, each one fixed word and a length,
    never its text. A failure file keeps twenty."""
    out = []
    for text in re.findall(r"[0-9]+|[A-Za-z]+|[^0-9A-Za-z]", name):
        if text == digits:
            kind = "invoice number"
        elif re.fullmatch(r"[0-9]+", text):
            kind = "number"
        elif re.fullmatch(r"[A-Za-z]+", text):
            kind = "letters"
        else:
            kind = _MARKS.get(text, "other")
        out.append({"kind": kind, "length": len(text)})
    return out[:20]


def _pdf_address_facts(url: str, number: str, vouched: bool, payment: Optional[dict] = None,
                       heard: Optional[dict] = None, control: Optional[dict] = None,
                       others=(), asked: Optional[dict] = None) -> dict:
    """The address in yes or no, counts and fixed words, for a failure
    file. Never the address or any part of it."""
    digits = _digits(number)
    parts = _url_parts(url)
    path = parts.path if parts else ""
    name = path.rsplit("/", 1)[-1]
    return {
        "address_kind": {address_kind(url): True},
        "pdf_host_matches": bool(parts and S3_HOST_RE.fullmatch(parts.hostname or "")),
        "pdf_path_start_matches": bool(re.match(PDF_PATH_PREFIX, path)),
        "path_segments": sum(bool(segment) for segment in path.split("/")),
        "file_name_ends_pdf": name.endswith(".pdf"),
        "file_name_has_invoice_number": digits in _digits(name),
        "invoice_number_in_name": _number_in_name(url, number),
        "other_listed_invoice_in_address": _names_another(url, others),
        "other_invoice_number_in_address": _holds_another_number(path, number),
        "download_name_refused": _download_name_refused(url, number),
        "payment_requests": dict(asked or {}),
        "safe_address_shape": _vouched_pdf_url(url),
        "folder_shapes": _path_shape(path, number),
        "file_name_shape": _name_shape(name, digits),
        "payment_response_matches": vouched,
        "payment_answer": {k: v for k, v in (payment or {}).items() if k != "vouched"},
        "payment_requests_seen": dict(heard or {}),
        "control": dict(control or {}),
    }


def _exactly(want: str, matched: bool = False):
    """Allows only `want`, the one address the caller has matched to the
    invoice, and that only when it is of the recorded shape or, with
    `matched` (this press's payment answer named this invoice and exactly
    this address, or its file name holds this invoice's number whole,
    _named_pdf_url), a safe S3 PDF address. An S3-shaped address alone never
    gets here."""
    def guard(url) -> bool:
        return isinstance(url, str) and url == want and (
            bool(invoice_of_pdf_url(url)) or (matched and _vouched_pdf_url(url)))
    return guard


def _ask_again(page, url: str, matched: bool = False):
    """That exact address asked once more through the browser's own
    request context, with no redirect followed (hops=0)."""
    return redirects.get(page.context.request, url, _exactly(url, matched), hops=0,
                         timeout=60000)


def _pdf_bytes(page, url: str, heard: list, finished=None, matched: bool = False,
               ask: bool = True, before_ask=None) -> bytes:
    """The PDF at `url`: the body of the tab's own answer when Playwright
    can read it, else that exact address asked once more with no redirect
    followed (_ask_again), only for an address of the recorded shape or one
    the caller matched to this invoice (`matched`, set only after this
    press's payment answer named this invoice and exactly this address, or
    when the file name holds this invoice's number whole, _named_pdf_url).
    The address is the very one the person's browser already opened in the
    tab, and only a body that starts as a PDF is kept (delivery validates the
    file). Nothing is asked when `ask` is off, and `before_ask` is called
    right before it is, to stop the run by raising. Never the file of a download.
    b"" when none gives a PDF."""
    for r in heard:
        if _status(r) != 200:
            continue
        said = intake.declared(r)
        if said is not None and said > intake.DOCUMENT_BYTES:
            return b""
        # Playwright's sync body read has no timeout, so an answer whose
        # request has not finished is not read. For an address of the
        # recorded shape the fallback below still follows.
        if finished is not None and not finished(r):
            continue
        try:
            body = intake.body(r)
        except intake.TooLarge:
            return b""
        except Exception:
            body = b""
        if body[:5] == b"%PDF-":
            return body
    if not ask or not (invoice_of_pdf_url(url) or (matched and _vouched_pdf_url(url))):
        return b""
    if before_ask is not None:
        before_ask()
    try:
        resp = _ask_again(page, url, matched)
    except Exception as e:
        log.info("asking the invoice's address again failed (%s)", type(e).__name__)
        return b""
    if _status(resp) != 200:
        return b""
    try:
        body = intake.body(resp)
    except Exception:
        return b""
    return body if body[:5] == b"%PDF-" else b""


def _find(listing: Listing, number: str, date: str) -> Invoice:
    hits = [i for i in listing.invoices if i.number == number]
    if len(hits) != 1 or hits[0].date != date:
        raise ListStopped("the list the tab shows now does not show this invoice as it was listed")
    return hits[0]


def _control_facts(link) -> dict:
    """What kind of control the invoice's link is, as yes-or-no counts for a
    failure file: a link, a button, inside a form, of the submit type (a
    button with no type is one). Nothing of its words. {} when unread."""
    try:
        got = link.evaluate("el => [el.tagName, (el.getAttribute('type') || '').toLowerCase(),"
                            " !!el.closest('form')]")
        tag, kind, in_form = got
    except Exception:
        return {}
    return {"link": tag == "A", "button": tag == "BUTTON", "in_form": bool(in_form),
            "submit_type": kind == "submit" or (tag == "BUTTON" and kind == "")}


def take_invoice(page, number: str, date: str, *, staged: bool,
                 dl_dir=None) -> Optional[bytes]:
    """Press the invoice's own link once and take the PDF at the address of
    the tab it opens. The bytes, already checked to be a PDF of this
    invoice's address.

    The list is read again first and must show this invoice, by its number,
    with the date it was listed under (ListStopped otherwise, nothing
    pressed). Heard from the press on: every tab the run's page opens, every
    navigation request and answer of such a tab's own page (a frame inside
    it, such as the browser's PDF viewer, is counted and not weighed), and
    every browser download
    on the page or such a tab, which is observation only (counted, canceled
    and its file deleted, nothing of it read). Taken only when exactly one
    tab opened, at most one download began, every address heard is the
    same, and it is a recorded S3 address naming this invoice's number, a
    safe S3 PDF address named for this invoice by the payment service's
    answer to the press, or a safe S3 PDF address whose file name holds
    this invoice's number whole and which names no other listed invoice
    (_named_pdf_url). Where the press was heard to ask the payment service,
    such a name is not enough until every answer is in, and one that names
    another invoice, cannot be read or is not finished in time stops the
    run. The tab is closed before anything is kept, and everything is
    weighed once more after that. A payment request that first starts while
    the tab closes is not waited for. Anything else stops the run.

    Whatever the press wrote in the app's own download folder `dl_dir`, the
    browser's copy of the download, is deleted before this returns or stops,
    taken, refused or failed alike (_drop_browser_copies).

    None when the page has turned the link off: nothing was pressed, and
    the invoice is left for the next run while the run goes on."""
    if not staged:
        raise ListStopped("the browser's download folder could not be set, so nothing is pressed")
    listing = read_listing(page)
    _find(listing, number, date)
    others = tuple(i.number for i in listing.invoices if i.number != number)
    link = page.get_by_role("button", name=number, exact=True)
    try:
        if link.count() != 1 or not link.is_visible():
            raise ListStopped("the invoice's link is not one control on the page")
        text = link.inner_text(timeout=3000)
    except ListStopped:
        raise
    except Exception as e:
        raise ListStopped("the invoice's link could not be read (%s)" % type(e).__name__)
    if not is_invoice_button(text, number):
        raise ListStopped("the guard refused the invoice's link")
    control = _control_facts(link)

    popups: list = []
    data = b""
    before = _entries(dl_dir)
    addresses: list = []
    heard: list = []
    payment_answers: list = []
    payment_closed = [False]
    # The payment requests heard, answered or not, those that failed, and
    # the answers heard from no frame, which can speak against an address
    # and never for one.
    payment_asked: list = []
    payment_failed: list = []
    payment_unplaced: list = []
    finished_requests: list = []
    payment_heard = {"tab": 0, "inner_frame": 0, "elsewhere": 0, "unknown": 0}
    downloads: list = []
    # Navigations of frames inside the tab, the PDF viewer's own among them
    # (#286). They are not where the tab went, so they are counted for the
    # failure file and nothing more.
    inner: list = []
    armed = [False]

    # Observation only: a download the press began is counted and canceled,
    # and its file, if the browser had already written one, deleted. Nothing
    # of it is read or saved. The PDF is taken from the tab's address.
    def on_download(download):
        downloads.append(1)
        intake.discard(download)

    # Events of a tab that may be this press's own but whose "page" event
    # has not been heard yet, kept to be weighed once it is. A tab that the
    # page opened earlier, and never this press, stays here and is never
    # weighed.
    held: list = []

    def on_page(p):
        if not armed[0] or _opener(p) is not page:
            return
        popups.append(p)
        try:
            p.on("download", on_download)
        except Exception:
            pass
        again, held[:] = list(held), []
        for handler, event in again:
            handler(event)

    def settled(origin, handler, event) -> bool:
        """True when `origin` is a tab of this press. A tab the page opened
        that this press has not yet been told of is held, any other is
        not this press's and is dropped."""
        if origin is None or any(origin is p for p in popups):
            return True
        if origin is not page and _opener(origin) is page:
            held.append((handler, event))
        return False

    def on_response(response):
        if not armed[0]:
            return
        try:
            navigation = response.request.is_navigation_request()
        except Exception:
            navigation = True
        if not navigation:
            try:
                if _payment_pdf_response(response):
                    try:
                        frame = response.frame
                        origin = frame.page
                    except Exception:
                        # A service worker's answer has no frame. Counted, never vouching.
                        payment_heard["unknown"] += 1
                        payment_unplaced.append(response)
                        return
                    # Only this press's own tabs and the billing page may supply
                    # the answer, a frame inside one included, and only before
                    # the payment deadline (#286).
                    if origin is page or settled(origin, on_response, response):
                        if payment_closed[0]:
                            payment_heard["elsewhere"] += 1
                            return
                        payment_answers.append(response)
                        payment_heard["inner_frame" if _inner(frame) else "tab"] += 1
                    elif _opener(origin) is not page:
                        payment_heard["elsewhere"] += 1
            except Exception:
                pass
            return
        try:
            frame = response.frame
            origin = frame.page
        except Exception:
            frame = origin = None
        if origin is not page and settled(origin, on_response, response):
            if frame is not None and _inner(frame):
                return
            heard.append(response)

    def on_request(request):
        # Where a tab went, even when its answer became a download and the
        # tab itself stayed blank.
        if not armed[0]:
            return
        try:
            navigation = bool(request.is_navigation_request())
        except Exception:
            navigation = True
        try:
            frame = request.frame
            origin = frame.page
        except Exception:
            frame = origin = None
        if not navigation:
            try:
                if (_payment_pdf_ask(request.method, request.url)
                        and (origin is page or settled(origin, on_request, request))):
                    payment_asked.append(request)
            except Exception:
                pass
            return
        if origin is not page and settled(origin, on_request, request):
            if frame is not None and _inner(frame):
                try:
                    inner.append(address_kind(request.url))
                except Exception:
                    inner.append("other")
                return
            try:
                addresses.append(request.url or "")
            except Exception:
                addresses.append("")

    def on_finished(request):
        if armed[0]:
            finished_requests.append(request)

    def on_failed(request):
        if armed[0]:
            payment_failed.append(request)

    def payment_waiting() -> list:
        """The payment requests heard that have not finished."""
        done = list(finished_requests)
        return [r for r in list(payment_asked) if not any(r is d for d in done)]

    def payment_finished(response) -> bool:
        try:
            return any(response.request is r for r in list(finished_requests))
        except Exception:
            return False

    page.on("download", on_download)
    page.context.on("page", on_page)
    page.context.on("response", on_response)
    page.context.on("request", on_request)
    page.context.on("requestfinished", on_finished)
    page.context.on("requestfailed", on_failed)
    try:
        armed[0] = True
        try:
            pressing.click(page, link, css=pressing.BUTTONS, what="the invoice's own link",
                           words=_words(), step="save the invoice")
        except pressing.TurnedOff:
            log.info("the invoice's link is turned off on the page, and nothing was pressed")
            return None
        waited = 0
        while waited < POPUP_WAIT_MS:
            if len(popups) > 1:
                break
            if popups and (downloads or _landed(popups[0])
                           or any(a and a != "about:blank" for a in addresses)):
                break
            page.wait_for_timeout(POLL_MS)
            waited += POLL_MS
        page.wait_for_timeout(SECOND_WAIT_MS)
        digits = _digits(number)

        def judge(last: bool = False) -> tuple:
            """What the press did so far, weighed. Called before and after
            every wait, so what changes during a wait is weighed too. The
            address the tab went to and the recorded invoice of it. A
            payment answer against the address waits for one still to come
            that may vouch for it, unless this is the `last` look."""
            if len(popups) != 1:
                raise _stop("The invoice's link opened %d tabs, so nothing was taken."
                            % len(popups), "the press did not open one tab")
            if len(downloads) > 1:
                raise _stop("The invoice's link began more than one download, so nothing was "
                            "taken.", "the press began more than one download")
            seen_addresses = list(addresses)
            for p in popups:
                try:
                    seen_addresses.append(p.url or "")
                except Exception:
                    pass
            for r in list(heard):
                try:
                    seen_addresses.append(r.url or "")
                except Exception:
                    seen_addresses.append("")
            went = {a for a in seen_addresses if a and a != "about:blank"}
            if len(went) != 1:
                kinds: dict = {}
                for a in went:
                    kinds[address_kind(a)] = kinds.get(address_kind(a), 0) + 1
                framed: dict = {}
                for k in list(inner):
                    framed[k] = framed.get(k, 0) + 1
                raise _stop("The invoice's tab went to %s, so nothing was taken."
                            % ("no address" if not went else "more than one address"),
                            "the tab did not go to one address",
                            {"tab_addresses": kinds, "inner_frames": framed,
                         "control": control})
            there = next(iter(went))
            if is_safe_url(there) and any(m in there.lower() for m in LOGIN_URL_MARKERS):
                raise SessionExpired("the invoice's tab landed on the sign-in page")
            recorded = invoice_of_pdf_url(there)
            if recorded and recorded != digits:
                raise _stop("The invoice's tab is another invoice's PDF address, so nothing was "
                            "taken.", "the tab names another invoice")
            try:
                here = page.url or ""
                if not is_safe_url(here):
                    raise _stop("The invoices' tab left Republic Services after the press, so "
                                "nothing was taken.", "the tab left the site")
                if any(m in here.lower() for m in LOGIN_URL_MARKERS):
                    raise SessionExpired("the invoices' tab landed on the sign-in page")
            except (pressing.Stop, SessionExpired):
                raise
            except Exception:
                raise _stop("The invoices' tab could not be read after the press, so nothing "
                            "was taken.", "the tab could not be read")
            if not recorded and _named_pdf_url(there, number, others):
                # The name is enough without an answer, never against one.
                said = _payment_check(payment_answers, there, digits, payment_finished, number)
                to_come = (not last and payment_waiting()
                           and payment_waited[0] < PAYMENT_FINISH_WAIT_MS)
                if not said["vouched"] and not to_come:
                    asked = payment_requests(there)
                    if asked["names_another_invoice"]:
                        raise _stop("Republic Services' payment service named another invoice "
                                    "for the press, so nothing was taken.",
                                    "the payment answer names another invoice",
                                    address_facts(there, said))
                    if asked["unreadable"]:
                        raise _stop("Republic Services' payment service answered the press in a "
                                    "way that could not be read, so nothing was taken.",
                                    "the payment answer could not be read",
                                    address_facts(there, said))
            return there, recorded

        def payment_requests(there: str) -> dict:
            """The payment requests of the press and what their answers
            say, as counts, an answer heard from no frame among them. A
            redirect says nothing of the invoice, and where it led is not
            followed here, so it counts as unreadable."""
            got = [_payment_check(answers, there, digits, payment_finished, number)
                   for answers in (payment_answers, payment_unplaced)]
            waiting = payment_waiting()
            return {"seen": len(payment_asked), "not_finished": len(waiting),
                    "failed": sum(any(r is f for f in payment_failed) for r in waiting),
                    "names_another_invoice": sum(g["names_another_invoice"] for g in got),
                    "unreadable": sum(g["ok_status"] - g["unread"] - g["readable"]
                                      for g in got)
                    + sum(300 <= _status(r) < 400
                          for r in payment_answers + payment_unplaced)}

        payment_waited = [0]

        def judge_name() -> tuple:
            """judge() for an address taken on its file name, after every
            payment request heard so far has finished. They share one
            deadline for the whole press, and one that does not finish
            stops the run, unless another answer vouched for the address."""
            while True:
                while payment_waiting() and payment_waited[0] < PAYMENT_FINISH_WAIT_MS:
                    page.wait_for_timeout(POLL_MS)
                    payment_waited[0] += POLL_MS
                found = judge()
                if not payment_waiting():
                    return found
                if payment_waited[0] < PAYMENT_FINISH_WAIT_MS:
                    continue
                payment = _payment_check(payment_answers, found[0], digits, payment_finished,
                                         number)
                if payment["vouched"]:
                    return found
                raise _stop("Republic Services' payment service did not finish answering the "
                            "press, so nothing was taken.",
                            "the payment answer did not finish",
                            address_facts(found[0], payment))

        def address_facts(there: str, payment: dict) -> dict:
            held_payment = 0
            for handler, event in list(held):
                try:
                    held_payment += bool(_payment_pdf_response(event))
                except Exception:
                    pass
            return _pdf_address_facts(
                there, number, payment["vouched"], payment,
                dict(payment_heard, elsewhere=payment_heard["elsewhere"] + held_payment),
                control, others, payment_requests(there))

        url, recorded_invoice = judge()
        # The file name holds the number whole, so a payment answer is
        # waited for only where one was asked for, and weighed either way.
        named = not recorded_invoice and _named_pdf_url(url, number, others)
        if named:
            judge_name()
        vouched = False
        if not recorded_invoice and not named:
            # The payment service may answer after the tab has settled. One
            # deadline for it, and an answer heard after it does not count.
            waited_more = 0
            while (waited_more < PAYMENT_FINISH_WAIT_MS
                   and not _payment_check(payment_answers, url, digits, payment_finished,
                                          number)["vouched"]):
                page.wait_for_timeout(POLL_MS)
                waited_more += POLL_MS
            payment_closed[0] = True

        def own_answers() -> list:
            return [r for r in list(heard) if (r.url or "") == url]

        def wait_for_own(most: int) -> None:
            """The tab's own PDF answer is read only once it has finished."""
            waited_more = 0
            while (waited_more < most
                   and not all(payment_finished(r) for r in own_answers())):
                page.wait_for_timeout(POLL_MS)
                waited_more += POLL_MS

        # An answer the browser took as a download never finishes, so after a
        # download the address is asked again at once.
        if not downloads:
            wait_for_own(PDF_FINISH_WAIT_MS)
        def still_there() -> None:
            again, _ = judge_name() if named else judge()
            if again != url:
                raise _stop("The invoice's tab went to more than one address, so nothing was "
                            "taken.", "the tab did not go to one address")
        still_there()
        if not recorded_invoice and not named:
            payment = _payment_check(payment_answers, url, digits, payment_finished, number)
            vouched = payment["vouched"] and _vouched_pdf_url(url)
            if not vouched:
                raise _stop("The invoice's tab is not at an invoice PDF address this app knows, so "
                            "nothing was taken.", "the tab is not at a known pdf address",
                            address_facts(url, payment))
        data = _pdf_bytes(page, url, own_answers(), payment_finished, vouched or named,
                          before_ask=still_there)
        if not data:
            # Asking again gave nothing, as when the address has run out. The
            # tab may still be taking the first answer, or have just finished
            # it, so that one is given longer and read once more.
            wait_for_own(PDF_LATE_WAIT_MS)
            data = _pdf_bytes(page, url, own_answers(), payment_finished, ask=False)
        # Whatever changed while the body was read or the address asked again.
        after, _ = judge_name() if named else judge()
        if after != url:
            data = b""
            raise _stop("The invoice's tab went to more than one address, so nothing was "
                        "taken.", "the tab did not go to one address")
        if not _close_all(popups):
            raise _stop("The invoice's tab could not be closed, so nothing was taken.",
                        "the tab stayed open")
        # Whatever changed while the tab closed.
        after, _ = judge(last=True)
        if after != url:
            data = b""
            raise _stop("The invoice's tab went to more than one address, so nothing was "
                        "taken.", "the tab did not go to one address")
        if not data and not recorded_invoice:
            raise _stop("The invoice's PDF could not be read from the browser or asked for "
                        "again, so nothing was taken.",
                        "the answer the browser had could not be read")
        if not data:
            raise _stop("The invoice's address did not give a PDF, so nothing was taken.",
                        "the address held no pdf")
    finally:
        armed[0] = False
        for source, name, fn in ((page, "download", on_download), (page.context, "page", on_page),
                                 (page.context, "response", on_response),
                                 (page.context, "request", on_request),
                                 (page.context, "requestfinished", on_finished),
                                 (page.context, "requestfailed", on_failed)):
            try:
                source.remove_listener(name, fn)
            except Exception:
                pass
        _close_all(popups)
        dropped = _drop_browser_copies(dl_dir, before, data, began=bool(downloads))
        if dropped:
            log.info("deleted %d file(s) the browser wrote for the press", dropped)
    digest = hashlib.sha256(data).hexdigest()
    if _KEPT.get(digest, number) != number:
        raise _stop("The invoice's PDF is the same file another invoice gave, so it was not "
                    "kept.", "the pdf is another invoice's")
    _KEPT[digest] = number
    return data


def _landed(p) -> bool:
    try:
        url = p.url or ""
    except Exception:
        return True
    return bool(url) and url != "about:blank"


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
                      else "(not on republicservices.com)")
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
    pressing or downloading anything. The invoice rows are counted with the
    kinds of thing their cells hold, never their words."""
    report = {"pages": [], "responses": [], "mapped": True}
    try:
        page.wait_for_timeout(dwell_ms)
    except Exception:
        pass
    report["pages"].append(_page_summary(page))
    try:
        state = _read(page)
        report["invoice_rows"] = len(state.get("rows") or [])
        report["invoice_tables"] = int(state.get("tables") or 0)
        report["other_rows"] = int(state.get("odd") or 0)
        report["pagers"] = int(state.get("pagers") or 0)
        # The words of each control counted as one for more, so a control
        # misread as one can be named from one Diagnose. They are written
        # through the word list, as every word of the detailed file is.
        report["pager_labels"] = [str(t) for t in (state.get("pager_labels") or [])][:10]
        report["cells"] = cell_shapes(state)
    except Exception as e:
        report["rows_error"] = type(e).__name__
    return report
