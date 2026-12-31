"""Read the BW-Bank inbox and capture its native page-wide ZIP."""
from datetime import datetime
from pathlib import Path
import re
from urllib.parse import urlsplit

from paperpull_core import intake, pressing, receipt_pdf, shared_folder
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.words import words_for

BASE = "https://www.bw-bank.de"
LOGIN = BASE + "/de/home/login-online-banking.html"
POSTFACH = "/de/home/onlinebanking/e_postfach/"
INBOX = POSTFACH + "Posteingang.html"
BATCH = POSTFACH + "sammeldownload.html"
INBOX_LINKS = {INBOX, "/content/myif/bwbank/work/filiale" + INBOX}
FORM = "form.postfach"
ROWS = f"{FORM} tr.postbox-message-row:visible"
PAGER = f'{FORM} .bpager .pagerbuttons input[type="submit"]'
SELECT = f'{FORM} input[type="checkbox"].is-indeterminate-able'
DOWNLOAD = f'{FORM} button[aria-label="Auswahl: Herunterladen"]'
ACTIONS_LABEL = "Nachrichten auswählen, um Aktionen zu sehen"
ACTIONS = f'{FORM} button[type="button"][aria-label="{ACTIONS_LABEL}"]'
ALLOWED_CONTROLS = {"Seite auswählen", "Auswahl: Herunterladen", ACTIONS_LABEL, "Schließen"}


class PostboxError(RuntimeError):
    """The expected BW-Bank inbox controls could not be verified. `code` is
    the check that stopped it, in fixed words (failure.list_code)."""

    def __init__(self, why: str = "", *, code: str = ""):
        super().__init__(why or code)
        self.code = code


class ZipNotKept(PostboxError):
    """The bank's ZIP came and could not be kept. Signing in again and
    running again would meet the same ZIP."""


class TooManyPages(PostboxError):
    """The mailbox has more pages than a batch turns. Running again would
    stop at the same page."""


def _zip_code(why: str) -> str:
    """Fixed words for why list_zip would not open a ZIP."""
    return "the zip was too large" if "larger" in why or "too large" in why else "the zip could not be opened"


def check_zip(path):
    """The number of PDFs and of other files in a ZIP. It is kept only when
    it opens, holds a PDF and names no file outside the folder it would be
    unpacked to, so a ZIP that could write elsewhere is never kept."""
    # list_zip never raises, and says why in fixed words when it cannot read.
    names, why = receipt_pdf.list_zip(path)
    if why:
        raise ZipNotKept("BW-Bank's ZIP was not kept. %s." % why.replace(
            "The downloaded archive", "The ZIP").replace("downloaded archive", "ZIP"), code=_zip_code(why))
    for name in names:
        plain = name.replace("\\", "/")
        if plain.startswith("/") or ":" in plain or ".." in plain.split("/"):
            raise ZipNotKept(code="BW-Bank's ZIP names a file outside its own folder.")
    pdfs = sum(1 for name in names if name.lower().endswith(".pdf"))
    if not pdfs:
        raise ZipNotKept(code="BW-Bank's ZIP holds no PDF.")
    return pdfs, len(names) - pdfs


def is_safe_url(url):
    address = urlsplit(url)
    return address.scheme == "https" and address.netloc == "www.bw-bank.de"


def looks_signed_out(page):
    return not is_safe_url(page.url) or (
        urlsplit(page.url).path == urlsplit(LOGIN).path
        or page.locator(PASSWORD_FIELD).count() > 0
    )


def is_safe_control(label):
    return label in ALLOWED_CONTROLS or (label.isascii() and label.isdecimal())


def require_inbox(page):
    if looks_signed_out(page) or urlsplit(page.url).path != INBOX:
        raise PostboxError(code="Open the signed-in BW-Bank Posteingang first.")
    if page.locator(FORM).count() != 1:
        raise PostboxError(code="The BW-Bank Postfach form is missing or ambiguous.")


def close_batch(page):
    if not is_safe_url(page.url) or urlsplit(page.url).path != BATCH:
        raise PostboxError(code="Open the BW-Bank Sammeldownload result first.")
    close = page.locator("a.nav-back.nbf-guided-tour-navigation_close:visible")
    if close.count() != 1 or not close.is_visible():
        raise PostboxError(code="The Sammeldownload close link is missing or ambiguous.")
    if not close.evaluate("""el => [el.title, el.getAttribute('aria-label'), el.innerText]
                               .some(value => value?.trim() === 'Schließen')"""):
        raise PostboxError(code="The Sammeldownload close label changed.")
    address = close.evaluate("el => el.href")
    if not is_safe_url(address) or urlsplit(address).path not in INBOX_LINKS:
        raise PostboxError(code="The Sammeldownload close link does not return to the inbox.")
    pressing.click(page, close, css="a", what="Close the BW-Bank batch result",
                   words=words_for("BW-Bank"), timeout=30000)
    page.locator(FORM).wait_for(timeout=15000)
    require_inbox(page)


def page_number(page):
    require_inbox(page)
    current = page.locator(PAGER + ':disabled')
    if not current.count():
        if page.locator(PAGER).count():
            raise PostboxError(code="The current Postfach page was not identified.")
        return 1
    numbers = [int(value) for button in current.all()
               if (value := button.get_attribute("value") or "").isascii() and value.isdecimal()]
    if len(numbers) != 1:
        raise PostboxError(code="The current Postfach page was not identified.")
    return numbers[0]


def verify_submit(control, page):
    require_inbox(page)
    if control.count() != 1 or not control.is_visible() or not control.is_enabled():
        raise PostboxError(code="The expected Postfach control is missing or disabled.")
    label = control.evaluate("el => el.getAttribute('aria-label') || el.value || ''")
    if not is_safe_control(label):
        raise PostboxError(code="The Postfach control label changed.")
    if not control.evaluate("""el => {
        const form = el.form;
        if (!form || !form.matches('form.postfach')) return false;
        const url = new URL(el.getAttribute('formaction') || form.action, location.href);
        const target = el.getAttribute('formtarget') || form.target;
        return url.origin === location.origin && url.pathname === location.pathname
            && (!target || target === '_self');
    }"""):
        raise PostboxError(code="The Postfach form action changed.")


def turn_to(page, number):
    button = page.locator(f'{PAGER}[value="{number}"]:enabled')
    if not button.count():
        return False
    if page.locator(f"{ROWS} input:checked").count():
        raise PostboxError(code="Clear the selected Postfach rows before changing pages.")
    verify_submit(button, page)
    pressing.click(page, button, css='input[type="submit"]', what="Open a Postfach page",
                   words=words_for("BW-Bank"), timeout=30000)
    page.locator(f'{PAGER}[value="{number}"]:disabled').wait_for(timeout=15000)
    if page_number(page) != number:
        raise PostboxError(code="BW-Bank did not confirm the requested Postfach page.")
    return True


def capture_page(page, target: Path):
    require_inbox(page)
    rows = page.locator(ROWS)
    count = rows.count()
    if not count:
        raise PostboxError(code="The Posteingang contains no visible document rows.")
    checked = page.locator(f"{ROWS} input[type=checkbox]:checked")
    if 0 < checked.count() < count:
        raise PostboxError("Clear the partially selected Postfach rows before starting the batch.",
                           code="some rows on the page are selected")
    if not checked.count():
        select = page.locator(SELECT)
        if select.count() != 1 or not select.evaluate(
                """el => [...el.labels].some(label => label.textContent.trim() === 'Seite auswählen')"""):
            raise PostboxError(code="The Postfach page-selection control could not be verified.")
        label = page.locator(f"{FORM} label").filter(has_text=re.compile(r"^\s*Seite auswählen\s*$"))
        if label.count() != 1 or not label.evaluate(
                "el => el.control?.matches('input[type=checkbox].is-indeterminate-able')"):
            raise PostboxError(code="The Postfach page-selection label could not be verified.")
        label.evaluate("el => el.scrollIntoView({block: 'center'})")
        pressing.click(page, label, css="label", what="Select the current Postfach page",
                       words=words_for("BW-Bank"))
    if checked.count() != count:
        raise PostboxError("The page control did not select exactly the visible Postfach rows.",
                           code="the page control did not select just the visible rows")

    button = page.locator(DOWNLOAD)
    verify_submit(button, page)
    button.evaluate("el => el.scrollIntoView({block: 'center', inline: 'center'})")
    if not button.evaluate("""el => {
        const rect = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(rect.x + rect.width / 2,
                                                     rect.y + rect.height / 2));
    }"""):
        actions = page.locator(ACTIONS)
        if actions.count() != 1 or not actions.is_visible() or not actions.is_enabled():
            raise PostboxError(code="Could not verify the Postfach selection actions menu.")
        pressing.click(page, actions, css="button", what="Show the selected Postfach actions",
                       words=words_for("BW-Bank"))
    verify_submit(button, page)
    with page.expect_download(timeout=30000) as event:
        pressing.click(page, button, css="button", what="Download the selected Postfach documents",
                       words=words_for("BW-Bank"), timeout=30000)
    download = event.value
    if not is_safe_url(download.url) or not is_safe_url(page.url):
        raise PostboxError(code="The ZIP download did not come from BW-Bank.")
    temporary = target.with_suffix(".partial")
    try:
        try:
            receipt_pdf.save_download(download, temporary)
        except (intake.TooLarge, intake.TooSlow) as why:
            if isinstance(why, intake.TooSlow):
                # The next try may be quicker.
                raise PostboxError("The BW-Bank ZIP was not saved. %s" % why,
                                   code="the zip came too slowly") from None
            raise ZipNotKept("The BW-Bank ZIP was not saved. %s" % why, code="the zip was too large") from None
        if not receipt_pdf.is_zip(temporary):
            raise PostboxError(code="BW-Bank did not deliver a ZIP archive.")
        pdfs, others = check_zip(temporary)
        shared_folder.write_bytes(target, temporary.read_bytes())
    finally:
        temporary.unlink(missing_ok=True)
    if pdfs != count or others:
        print(f"  The ZIP holds {pdfs} PDF(s) and {others} other file(s) "
              f"for {count} selected row(s).", flush=True)
    return count


def inbox(page, *, first=False):
    if looks_signed_out(page):
        raise PostboxError(code="Sign in to BW-Bank in the browser first.")
    path = urlsplit(page.url).path
    if path == BATCH:
        close_batch(page)
    elif path != INBOX:
        page.goto(BASE + INBOX, wait_until="domcontentloaded", timeout=30000)
        page.locator(FORM).wait_for(timeout=15000)
    require_inbox(page)
    while first and (number := page_number(page)) > 1:
        if not turn_to(page, number - 1):
            raise PostboxError(code="The Postfach did not offer its previous page.")

def run(page, mode, output):
    inbox(page, first=mode != "pilot")
    run_name = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    total_rows = 0
    for _ in range(500):
        number = page_number(page)
        rows = page.locator(ROWS).count()
        total_rows += rows
        next_page = page.locator(f'{PAGER}[value="{number + 1}"]:enabled').count()
        print(f"Posteingang page {number}: {rows} visible rows", flush=True)
        if rows and mode != "discover":
            output.mkdir(parents=True, exist_ok=True)
            path = output / f"BW-Bank-Posteingang-{run_name}-page-{number:03d}.zip"
            documents = capture_page(page, path)
            print(f"Saved {path.name} for {documents} selected rows", flush=True)
        if rows and mode != "discover":
            inbox(page)
        if mode == "pilot" or not next_page:
            print(f"Finished. Read {total_rows} visible Posteingang rows.")
            return
        if mode != "discover":
            while (current := page_number(page)) != number:
                neighbor = current + 1 if current < number else current - 1
                if not turn_to(page, neighbor):
                    raise PostboxError("The previously downloaded Postfach page is no longer available.",
                                       code="the page downloaded before is gone")
        if not turn_to(page, number + 1):
            raise PostboxError(code="The next Postfach page is no longer available.")
    raise TooManyPages(code="The mailbox exceeded the page safety limit.")
