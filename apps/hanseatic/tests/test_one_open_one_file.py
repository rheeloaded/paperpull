"""Each saved file holds the PDF of the row that was opened for it (#277).

The bank may hold an open while it asks for a confirmation and finish it
late, or hand over one document twice. A download that no open is waiting
for stops the run and is never saved, and a run never opens the next row
while an earlier open may still deliver. Invented rows, offline browser."""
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
const PDFS = %(pdfs)s;
const ROWS = %(rows)s;
// held: the open that brings the prompt up is finished LATE ms after the
// person approves. drop: it is dropped, and the next open delivers.
const HELD = "%(held)s";
const LATE = %(late)s;
const SLOW = %(slow)s;
const TWICE = %(twice)s;
window.delivered = [];
window.opens = 0;
window.askAgain = false;
function deliver(i) {
  const bytes = Uint8Array.from(atob(PDFS[i]), c => c.charCodeAt(0));
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
  link.download = 'test.pdf';
  link.click();
  window.delivered.push(i);
}
function append(title, date, i) {
  const row = document.createElement('a');
  row.setAttribute('href', '#');
  const s = document.createElement('span');
  s.dataset.testId = 'list-entry-subtitle';
  s.textContent = title;
  row.append(s, ' ', date);
  row.onclick = ev => {
    ev.preventDefault();
    window.opens++;
    if (window.askAgain) {
      if (document.querySelector('[role=dialog]')) return;
      const d = document.createElement('div');
      d.setAttribute('role', 'dialog');
      d.textContent = "%(prompt)s";
      document.body.append(d);
      setTimeout(() => {
        d.remove();
        window.askAgain = false;
        if (HELD === 'held') setTimeout(() => deliver(i), LATE);
      }, 1000);
      return;
    }
    if (i === 2) { setTimeout(() => deliver(i), SLOW); } else { deliver(i); }
    if (TWICE && i === 0) setTimeout(() => deliver(i), 300);
    if (HELD !== 'none' && window.delivered.length === 1) window.askAgain = true;
  };
  document.querySelector('#rows').append(row);
}
ROWS.forEach(([title, date], i) => append(title, date, i));
</script>
"""

THREE = [["Kontoauszug A", "03.11.2026"], ["Kontoauszug B", "02.11.2026"],
         ["Kontoauszug C", "01.11.2026"]]
DAY = {"2026-11-03": 0, "2026-11-02": 1, "2026-11-01": 2}


def _pdf(width) -> bytes:
    from pypdf import PdfWriter
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=200)
    writer.write(out)
    return out.getvalue()


PDFS = [_pdf(100 + 50 * i) for i in range(3)]


@pytest.fixture
def bank():
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
            ])
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise

        def make(rows=THREE, held="none", late=0, slow=0, twice=False):
            state = {"rows": rows}

            def body():
                return PAGE % {"pdfs": json.dumps([base64.b64encode(p).decode() for p in PDFS]),
                               "rows": json.dumps(state["rows"]), "prompt": PROMPT,
                               "held": held, "late": late, "slow": slow,
                               "twice": "true" if twice else "false"}
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", lambda route: route.fulfill(
                content_type="text/html; charset=utf-8", body=body()))
            page.goto("https://meine.hanseaticbank.de/de/postbox")
            return page, state
        try:
            yield make
        finally:
            browser.close()


def _run(page, tmp_path, monkeypatch, *argv):
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0,
    }), encoding="utf-8")
    try:
        return hanseatic_docs.main([*argv, "--config", str(cfg)])
    except SystemExit as stop:
        return ("stopped", stop.code)


def _each_file_holds_its_own_pdf(tmp_path):
    saved = sorted((tmp_path / "out").rglob("*.pdf"))
    for f in saved:
        assert f.read_bytes() == PDFS[DAY[f.name[:10]]], f"{f.name} holds another row's PDF"
    return saved


@pytest.mark.parametrize("late,slow", [(800, 0), (2000, 1500)])
def test_an_open_the_bank_finishes_late_is_saved_once_and_as_its_own(
        bank, tmp_path, monkeypatch, late, slow):
    page, _ = bank(held="held", late=late, slow=slow)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_each_file_holds_its_own_pdf(tmp_path)) == 3
    # The row that brought the prompt up was not opened again.
    assert page.evaluate("window.opens") == 3
    assert page.evaluate("window.delivered") == [0, 1, 2]


def test_a_second_download_of_one_open_stops_the_run_and_is_never_saved(
        bank, tmp_path, monkeypatch, capsys):
    page, _ = bank(twice=True, slow=1500)
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert result != 0
    saved = _each_file_holds_its_own_pdf(tmp_path)
    assert [f.name[:10] for f in saved] == ["2026-11-03"]
    assert "no open was waiting for" in capsys.readouterr().out


def test_an_open_dropped_for_the_prompt_is_opened_once_more_and_then_the_run_stops(
        bank, tmp_path, monkeypatch, capsys):
    """The bank drops the open that brought the prompt up and delivers on the
    next. The first open could still arrive, so the run takes no further row
    and says to press Resume, and Resume takes the rest."""
    monkeypatch.setattr(site, "DELIVERY_WINDOW_SECONDS", 2, raising=False)
    page, _ = bank(held="drop")
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert result == ("stopped", 2)
    assert "Resume" in capsys.readouterr().out
    saved = _each_file_holds_its_own_pdf(tmp_path)
    assert [f.name[:10] for f in saved] == ["2026-11-02", "2026-11-03"]
    assert _run(page, tmp_path, monkeypatch, "--resume") == 0
    assert len(_each_file_holds_its_own_pdf(tmp_path)) == 3


def test_a_row_whose_link_names_an_action_is_left_and_the_rest_are_taken(
        bank, tmp_path, monkeypatch, capsys):
    page, _ = bank()
    page.locator(site.ROW).nth(1).evaluate(
        "(row) => row.setAttribute('href', '/de/postbox/archive/1234')")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    saved = _each_file_holds_its_own_pdf(tmp_path)
    assert [f.name[:10] for f in saved] == ["2026-11-01", "2026-11-03"]
    out = capsys.readouterr().out
    assert "2026-11-02" in out and "by hand" in out
    assert page.evaluate("window.delivered") == [0, 2]


def test_a_listed_document_that_gains_a_twin_is_left_not_missing(
        bank, tmp_path, monkeypatch, capsys):
    page, state = bank()
    assert _run(page, tmp_path, monkeypatch, "--discover") == 0
    # The next run finds a second entry that looks exactly like B.
    state["rows"] = THREE + [THREE[1]]
    page.reload()
    assert _run(page, tmp_path, monkeypatch, "--resume") == 0
    saved = _each_file_holds_its_own_pdf(tmp_path)
    assert [f.name[:10] for f in saved] == ["2026-11-01", "2026-11-03"]
    out = capsys.readouterr().out
    assert "2026-11-02" in out and "by hand" in out
