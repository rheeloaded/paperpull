"""Offline regression for row-bound downloads and unread messages."""
from io import BytesIO
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright
from pypdf import PdfWriter

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP.parents[1] / "core"))

import norisbank_docs
import norisbank_site as site


def row(key, *, unread=False):
    badge = '<div data-test="unreadBadge">Ungelesen</div>' if unread else ""
    return f"""
    <cirrus-file-row><db-list-row>
      <div class="file-row__title" data-test="name">Kontoauszug {key}</div>
      <div data-test="date">01.11.2026</div>
      {badge}
      <div data-test="menu"><button type="button" aria-expanded="false"
        aria-controls="menu-{key}" onclick="openMenu(this, '{key}')">Aktionen</button></div>
    </db-list-row></cirrus-file-row>"""


def test_run_downloads_only_the_read_row_from_its_own_menu(tmp_path, monkeypatch):
    document = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(document)
    pdf = document.getvalue().ljust(4000, b" ")
    requests = []
    html = """
    <meta charset="utf-8">
    <script>
    function openMenu(button, key) {
      button.setAttribute('aria-expanded', 'true');
      const menu = document.createElement('div');
      menu.setAttribute('role', 'menu');
      menu.id = button.getAttribute('aria-controls');
      const download = document.createElement('button');
      download.setAttribute('role', 'menuitem');
      download.textContent = 'Herunterladen';
      download.onclick = () => {
        window.location.href = '/document-' + key + '.pdf';
        button.setAttribute('aria-expanded', 'false');
        menu.remove();
      };
      menu.append(download);
      document.body.append(menu);
    }
    </script>
    """ + row("unread", unread=True) + row("read")

    def serve(route):
        if route.request.url.endswith(".pdf"):
            requests.append(route.request.url)
            return route.fulfill(body=pdf, headers={
                "Content-Type": "application/pdf",
                "Content-Disposition": "attachment; filename=statement.pdf",
            })
        return route.fulfill(content_type="text/html; charset=utf-8", body=html)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
        try:
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", serve)
            page.goto(site.BASE + "/#" + site.POSTBOX + "test")
            cfg = tmp_path / "config.json"
            cfg.write_text(json.dumps({
                "owner": "Example", "output_dir": str(tmp_path),
                "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
                "delay_min_seconds": 0, "delay_max_seconds": 0,
            }), encoding="utf-8")
            monkeypatch.setattr(norisbank_docs.App, "page", lambda self: page)
            assert norisbank_docs.main(["--config", str(cfg), "--discover"]) == 0
            assert requests == []
            arguments = ["--config", str(cfg), "--all", "--yes"]
            assert norisbank_docs.main(arguments) == 0
            assert norisbank_docs.main(arguments) == 0
            assert page.locator('[data-test="unreadBadge"]').count() == 1
        finally:
            browser.close()

    assert requests == [site.BASE + "/document-read.pdf"]
    assert len(list(tmp_path.rglob("*.pdf"))) == 1
