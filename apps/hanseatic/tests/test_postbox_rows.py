"""What a Postbox row is and is not, with invented rows in an offline browser.

A row's identity must not change when it is opened, a document's title is
not a control's label, two rows nothing tells apart are left for the person
without stopping the rest, and only the bank's own prompt is a prompt (the
review of #277)."""
import base64
import io
import json
import sys
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hanseatic_docs
import hanseatic_site as site

PROMPT = "Bitte bestätigen Sie die Anmeldung in der App Hanseatic Bank Secure."

PAGE = """
<div role="tablist"><button role="tab" aria-selected="true">Alle</button></div>
<main id="rows"></main>
<script>
const PDF = "%(pdf)s";
const ROWS = %(rows)s;
const APPROVE = %(approve)s;
window.delivered = 0;
window.clicks = 0;
window.askAgain = false;
// Each document is a file of its own, as a bank's are, so its row's
// title is added after the PDF's end.
function deliver(tag) {
  const base = Uint8Array.from(atob(PDF), c => c.charCodeAt(0));
  const extra = new TextEncoder().encode(' %% ' + tag + ' ');
  const bytes = new Uint8Array(base.length + extra.length);
  bytes.set(base);
  bytes.set(extra, base.length);
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
  link.download = 'test.pdf';
  link.click();
  window.delivered++;
}
function append(title, date, unread) {
  const row = document.createElement('a');
  row.setAttribute('href', '#');
  const subtitle = document.createElement('span');
  subtitle.dataset.testId = 'list-entry-subtitle';
  subtitle.textContent = title;
  row.append(subtitle, ' ', date);
  if (unread) {
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.textContent = 'Neu';
    row.append(' ', badge);
  }
  row.onclick = event => {
    event.preventDefault();
    window.clicks++;
    // Opening a row takes its unread mark away.
    const badge = row.querySelector('.badge');
    if (badge) badge.remove();
    if (APPROVE && window.askAgain) {
      // The bank asks again and drops this open. Once the person has
      // approved, the next open delivers.
      const dialog = document.createElement('div');
      dialog.setAttribute('role', 'dialog');
      dialog.textContent = "%(prompt)s";
      document.body.append(dialog);
      setTimeout(() => { dialog.remove(); window.askAgain = false; }, 800);
      return;
    }
    deliver(title);
    if (APPROVE) window.askAgain = true;
  };
  document.querySelector('#rows').append(row);
}
for (const [title, date, unread] of ROWS) append(title, date, unread);
</script>
"""

TWO = [["Kontoauszug 10/2026", "01.11.2026", False],
       ["Kontoauszug 09/2026", "01.10.2026", False]]


def _pdf() -> str:
    from pypdf import PdfWriter
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(out)
    return base64.b64encode(out.getvalue()).decode()


@pytest.fixture
def bank():
    """Opens a Postbox of the rows given, the state kept so a reload shows
    the bank's next answer."""
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
            ])
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise

        def make(rows, approve=False):
            state = {"rows": rows, "approve": approve, "pdf": _pdf()}

            def body():
                return PAGE % {"pdf": state["pdf"], "prompt": PROMPT,
                               "rows": json.dumps(state["rows"]),
                               "approve": "true" if state["approve"] else "false"}
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", lambda route: route.fulfill(
                content_type="text/html; charset=utf-8", body=body()))
            page.goto("https://meine.hanseaticbank.de/de/postbox")
            return page, state
        try:
            yield make
        finally:
            browser.close()


def _config(tmp_path) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0,
    }), encoding="utf-8")
    return path


def _run(page, tmp_path, monkeypatch, *argv):
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    return hanseatic_docs.main([*argv, "--config", str(_config(tmp_path))])


def _saved(tmp_path):
    return sorted((tmp_path / "out").rglob("*.pdf"))


@pytest.mark.usefixtures("quick")
def test_a_row_whose_unread_mark_goes_is_not_downloaded_again(bank, tmp_path, monkeypatch):
    rows = [[t, d, True] for t, d, _ in TWO]
    page, state = bank(rows)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_saved(tmp_path)) == 2
    # The bank now shows both as read. The same two documents, the next run.
    state["rows"] = TWO
    page.reload()
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_saved(tmp_path)) == 2
    assert page.evaluate("window.clicks") == 0


@pytest.mark.parametrize("title", [
    "Jahreskontoauszug Ratenkredit", "Änderung der Allgemeinen Geschäftsbedingungen",
    "Ihre neue PIN", "Information zur Lastschrift", "Information zu Ihrer Zahlung",
])
@pytest.mark.usefixtures("quick")
def test_a_document_title_is_not_a_control_label(bank, tmp_path, monkeypatch, title):
    page, _ = bank([[title, "02.11.2026", False]] + TWO)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_saved(tmp_path)) == 3


def test_a_postbox_row_link_that_names_an_action_is_not_pressed(bank, tmp_path, monkeypatch):
    page, _ = bank(TWO)
    page.locator(site.ROW).first.evaluate(
        "(row) => row.setAttribute('href', '/de/postbox/loeschen')")
    docs = site.collect_documents(page)
    assert [doc["date"] for doc in docs] == ["2026-10-01"]
    assert docs.refused == {"2026-11-01": 1}
    assert page.evaluate("window.clicks") == 0


def test_two_rows_nothing_tells_apart_are_left_and_the_rest_are_taken(bank, tmp_path,
                                                                     monkeypatch, capsys):
    twin = ["Kontoauszug 08/2026", "01.09.2026", False]
    page, _ = bank(TWO + [twin, twin])
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_saved(tmp_path)) == 2
    out = capsys.readouterr().out
    assert '"alike": 2' in out
    assert "by hand" in out


def test_approved_in_time_opens_the_row_once_more(bank, tmp_path, monkeypatch):
    page, _ = bank(TWO, approve=True)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_saved(tmp_path)) == 2
    # The first, the one the bank dropped for its prompt, and once more.
    assert page.evaluate("window.clicks") == 3


def test_a_row_title_is_no_approval_prompt(bank, tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(site, "wait_for_postbox_approval",
                        lambda page, timeout_seconds=None, **kw: waits.append(1) or False)
    page, _ = bank([["Freigabe per Hanseatic Bank Secure, so geht es", "02.11.2026", False],
                    ["Bitte TAN eingeben, Hinweise zum Verfahren", "01.11.2026", False]])
    assert not site.postbox_approval_pending(page)
    assert len(site.collect_documents(page)) == 2
    assert not waits


def test_a_row_title_is_no_security_check_but_a_dialog_is(bank):
    page, _ = bank([["Ihr neuer Sicherheitscode, Bestätigungscode und TAN eingeben",
                     "02.11.2026", False]])
    assert site.detect_security_challenge(page) is None
    page.evaluate("""() => { const d = document.createElement('div');
        d.setAttribute('role', 'dialog'); d.textContent = 'Bitte Sicherheitscode eingeben';
        document.body.append(d); }""")
    assert site.detect_security_challenge(page)


def test_a_monthly_card_statement_files_as_a_card_statement(bank, tmp_path, monkeypatch):
    page, _ = bank([["Monatsabrechnung 2026/10 Karte A", "01.11.2026", False]])
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    [saved] = _saved(tmp_path)
    assert saved.parent.name == "Kreditkartenabrechnungen"
    assert "Monatsabrechnung" in saved.name
