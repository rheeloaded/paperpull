"""The recorded Postbox flow, using invented rows and an offline browser."""
import sys
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hanseatic_site as site

PAGE = """
<div role="tablist"><button role="tab" aria-selected="true">Alle</button></div>
<main id="rows"></main>
<button type="button" id="more">Mehr anzeigen</button>
<script>
function append(title, date) {
  const row = document.createElement('a');
  row.setAttribute('href', '#');
  const subtitle = document.createElement('span');
  subtitle.dataset.testId = 'list-entry-subtitle';
  subtitle.textContent = title;
  row.append(subtitle, ' ', date);
  row.onclick = event => {
    event.preventDefault();
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob(['%PDF-fixture'], {type: 'application/pdf'}));
    link.download = 'test.pdf';
    link.click();
  };
  document.querySelector('#rows').append(row);
}
append('Monatsabrechnung 2026/10 Karte A', '01.11.2026');
document.querySelector('#more').onclick = event => {
  append('Monatsabrechnung 2025/10 Karte B', '01.11.2025');
  event.target.remove();
};
</script>
"""


@pytest.fixture
def postbox():
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
            ])
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=PAGE))
            page.goto("https://meine.hanseaticbank.de/de/postbox")
            yield page
        finally:
            browser.close()


def test_discover_opens_postbox_from_account_overview(postbox):
    postbox.goto(site.BASE + "/de")
    docs = site.collect_documents(postbox)
    assert postbox.url == site.URLS["postbox"]
    assert [doc["date"] for doc in docs] == ["2026-11-01", "2025-11-01"]


def test_discover_does_not_navigate_away_from_sign_in(postbox):
    postbox.goto(site.URLS["login"])
    with pytest.raises(site.SessionExpired, match="Sign in"):
        site.collect_documents(postbox)
    assert postbox.url == site.URLS["login"]


def test_diagnose_reads_current_rows_without_expanding_history(postbox):
    docs = site.collect_documents(postbox, expand=False)
    assert [doc["date"] for doc in docs] == ["2026-11-01"]
    assert postbox.get_by_role("button", name="Mehr anzeigen").is_visible()


def test_discovers_older_rows_and_matches_the_pdf_by_identity(postbox, tmp_path):
    docs = site.collect_documents(postbox)
    assert [doc["date"] for doc in docs] == ["2026-11-01", "2025-11-01"]
    assert len({doc["document_id"] for doc in docs}) == 2

    postbox.reload()
    output = tmp_path / "older.pdf"
    assert site.download_document(postbox, docs[1]["document_id"], output)
    assert output.read_bytes() == b"%PDF-fixture"


def test_duplicate_rows_are_left_out_and_the_rest_listed(postbox):
    postbox.evaluate("append('Monatsabrechnung 2026/10 Karte A', '01.11.2026')")
    docs = site.collect_documents(postbox)
    assert [doc["date"] for doc in docs] == ["2025-11-01"]
    assert docs.alike == {"2026-11-01": 2}


def test_an_external_document_link_is_refused(postbox):
    postbox.locator(site.ROW).evaluate("(row) => row.href = 'https://other.invalid/postbox'")
    with pytest.raises(site.ListStopped, match="outside"):
        site.collect_documents(postbox)


def test_history_waits_for_manual_bank_approval(postbox):
    postbox.evaluate("""() => {
      const more = document.querySelector('#more');
      const appendOlder = more.onclick;
      more.onclick = () => {
        const dialog = document.createElement('div');
        dialog.setAttribute('role', 'dialog');
        dialog.textContent = 'Bitte bestätigen Sie in der App Hanseatic Bank Secure.';
        document.body.append(dialog);
        // Model the bank dismissing the prompt after the person approves.
        setTimeout(() => {
          dialog.remove();
          appendOlder({target: more});
        }, 600);
      };
    }""")
    assert len(site.collect_documents(postbox)) == 2


def test_pilot_validates_and_skips_a_document_already_saved(postbox, tmp_path, monkeypatch):
    import base64
    import io
    import json

    from pypdf import PdfWriter

    import hanseatic_docs

    pdf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(pdf)
    encoded = base64.b64encode(pdf.getvalue()).decode()
    postbox.evaluate("""encoded => {
      const row = document.querySelector('a');
      row.onclick = event => {
        event.preventDefault();
        const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
        const link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
        link.download = 'test.pdf';
        link.click();
      };
    }""", encoded)
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: postbox)
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0,
    }))
    args = ["--pilot", "--max-docs", "1", "--config", str(config_path)]
    assert hanseatic_docs.main(args) == 0
    files = list((tmp_path / "out").rglob("*.pdf"))
    assert len(files) == 1 and files[0].read_bytes() == pdf.getvalue()
    files[0].unlink()
    assert hanseatic_docs.main(args) == 0
    assert not list((tmp_path / "out").rglob("*.pdf"))
