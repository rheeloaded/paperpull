"""Read the norisbank Postfach and download already-read documents."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import hashlib
import re
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from paperpull_core import intake, pressing, receipt_pdf
from paperpull_core.recorder import PASSWORD_FIELD
from paperpull_core.storage import sanitize_component
from paperpull_core.words import words_for

BASE = "https://meine.norisbank.de"
POSTBOX = "/messages/postbox/dashboard/"
ROWS = 'cirrus-file-row db-list-row:has(.file-row__title):visible'
DOWNLOAD_LABEL = "Herunterladen"


class PostboxError(RuntimeError):
    """The document or a Postfach control could not be verified."""


@dataclass(frozen=True)
class Document:
    title: str
    date: str
    category: str
    account: str
    unread: bool

    @property
    def key(self):
        value = "\0".join((self.title, self.date, self.category, self.account))
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]

    @property
    def filename(self):
        return f"{self.date} norisbank {sanitize_component(self.title, max_len=80)} {self.key}.pdf"


def is_safe_url(url):
    address = urlsplit(url)
    return address.scheme == "https" and address.netloc == "meine.norisbank.de"


def is_postbox(page):
    return is_safe_url(page.url) and urlsplit(page.url).fragment.startswith(POSTBOX)


def list_documents(page):
    if not is_postbox(page) or page.locator(PASSWORD_FIELD).count():
        raise PostboxError("Open Nachrichten in the signed-in norisbank window.")
    records = page.locator(ROWS).evaluate_all(r"""rows => rows.map(row => {
        const text = sel => row.querySelector(sel)?.textContent?.trim() || "";
        return {title: text('[data-test="name"]'), date: text('[data-test="date"]'),
                category: text('[data-test="category"]'), account: text('[data-test="account"]'),
                unread: Boolean(row.querySelector('[data-test="unreadBadge"]')) ||
                  /\bungelesen\b/i.test(row.getAttribute('aria-label') || "")};
    })""")
    if not records:
        raise PostboxError("No visible norisbank Postfach rows were found.")
    documents = []
    for row in records:
        if not row["title"]:
            raise PostboxError("A norisbank document does not have a recognizable title.")
        try:
            row["date"] = datetime.strptime(row["date"], "%d.%m.%Y").date().isoformat()
        except ValueError:
            raise PostboxError("A norisbank document does not have a recognizable date.") from None
        documents.append(Document(**row))
    return documents


def candidates(page):
    documents = list_documents(page)
    counts = Counter(document.key for document in documents)
    return documents, [document for document in documents
                       if not document.unread and counts[document.key] == 1]


def download_document(page, document, target: Path):
    records = list_documents(page)
    matches = [index for index, row in enumerate(records)
               if row.key == document.key and not row.unread]
    if len(matches) != 1 or sum(row.key == document.key for row in records) != 1:
        raise PostboxError("The already-read norisbank row is missing or ambiguous.")
    row = page.locator(ROWS).nth(matches[0])
    menu = row.locator('[data-test="menu"] button')
    if menu.count() != 1 or not menu.is_visible() or not menu.is_enabled():
        raise PostboxError("The document's own norisbank menu is missing or unavailable.")
    words = words_for("norisbank")
    if menu.get_attribute("aria-expanded") != "true":
        pressing.click(page, menu, css="button", what="Open the document actions", words=words)
    if not is_postbox(page):
        raise PostboxError("The norisbank Postfach changed while opening the document menu.")
    menu_id = menu.get_attribute("aria-controls") or ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", menu_id):
        raise PostboxError("The selected document is not linked to its actions menu.")
    actions = page.locator(f'[role="menu"][id="{menu_id}"]:visible')
    actions.wait_for(timeout=5000)
    item = actions.get_by_role("menuitem", name=DOWNLOAD_LABEL, exact=True)
    if item.count() != 1:
        raise PostboxError("The row's Herunterladen menu entry is missing or ambiguous.")
    with page.expect_download(timeout=30000) as event:
        pressing.click(page, item, css='[role="menuitem"]', what="Download the document PDF",
                       words=words, timeout=30000)
    download = event.value
    if not is_safe_url(download.url.removeprefix("blob:")):
        raise PostboxError("The PDF download did not come from the norisbank portal.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".pdf", delete=False) as handle:
        scratch = Path(handle.name)
    try:
        download.save_as(scratch)
        if scratch.stat().st_size > intake.DOCUMENT_BYTES or not receipt_pdf.validate_pdf(scratch).ok:
            raise PostboxError("The norisbank download did not validate as a PDF.")
        scratch.replace(target)
    finally:
        scratch.unlink(missing_ok=True)
