"""Offline regression for a two-page BW-Bank Sammeldownload."""
from io import BytesIO
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP.parents[1] / "core"))

import bwbank_batch as site


def inbox(number):
    pages = "".join(
        f'<input type="submit" name="page" value="{n}" {"disabled" if n == number else ""}>'
        for n in (1, 2)
    )
    return f"""
    <form class="postfach" method="post" action="{site.INBOX}">
      <label for="select">Seite auswählen</label>
      <input id="select" type="checkbox" class="is-indeterminate-able"
        onclick="document.getElementById('row').checked = this.checked">
      <button type="submit" aria-label="Auswahl: Herunterladen" name="download" value="zip">
        Herunterladen
      </button>
      <table><tr class="postbox-message-row"><td>
        <input id="row" type="checkbox" name="selected" value="{number}">Document
      </td></tr></table>
      <div class="bpager"><div class="pagerbuttons">{pages}</div></div>
    </form>
    <script>
      document.querySelector('form').addEventListener('submit', event => {{
        if (event.submitter.name === 'download') {{
          event.preventDefault();
          if (document.getElementById('row').checked) location.href = '{site.BATCH}';
        }}
      }});
    </script>
    """


def test_all_closes_each_result_and_downloads_both_pages(tmp_path):
    saved = []
    current = 1

    def serve(route):
        nonlocal current
        path = urlsplit(route.request.url).path
        if path == site.INBOX:
            form = parse_qs(route.request.post_data or "")
            current = int(form.get("page", [current])[0])
            return route.fulfill(content_type="text/html; charset=utf-8", body=inbox(current))
        if path == site.BATCH:
            return route.fulfill(content_type="text/html; charset=utf-8", body=f"""
              <a class="nav-back nbf-guided-tour-navigation_close" title="Schließen"
                 href="{site.INBOX}">X</a>
              <script>setTimeout(() => location.href = '/documents.zip', 200)</script>
            """)
        if path == "/documents.zip":
            saved.append(current)
            data = BytesIO()
            with ZipFile(data, "w") as archive:
                archive.writestr(f"document-{current}.pdf", b"%PDF-1.7")
            return route.fulfill(body=data.getvalue(), headers={
                "Content-Type": "application/zip",
                "Content-Disposition": "attachment; filename=documents.zip",
            })
        return route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
        try:
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", serve)
            page.goto(site.BASE + site.INBOX)
            site.run(page, "all", tmp_path)
            assert page.url == site.BASE + site.INBOX
        finally:
            browser.close()

    assert saved == [1, 2]
    assert len(list(tmp_path.glob("*.zip"))) == 2


def _zip(tmp_path, names):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, b"%PDF-1.7")
    return path


def test_a_zip_is_counted_by_its_pdfs_and_other_files(tmp_path):
    assert site.check_zip(_zip(tmp_path, ["a.pdf", "sub/b.PDF", "note.txt"])) == (2, 1)


@pytest.mark.parametrize("names", [
    ["../a.pdf"], ["/a.pdf"], ["sub/../../a.pdf"], ["C:/a.pdf"], ["..\\a.pdf"],
    ["note.txt"], [],
])
def test_a_zip_that_could_write_elsewhere_or_holds_no_pdf_is_not_kept(tmp_path, names):
    with pytest.raises(site.PostboxError):
        site.check_zip(_zip(tmp_path, names))


def test_a_file_that_is_not_a_zip_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    path.write_bytes(b"PK\x03\x04 not really")
    with pytest.raises(site.PostboxError):
        site.check_zip(path)
