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
const TWICE_ROW = %(twice_row)s;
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
    if (TWICE && i === TWICE_ROW) setTimeout(() => deliver(i), TWICE);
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

        def make(rows=THREE, held="none", late=0, slow=0, twice=0, twice_row=0):
            state = {"rows": rows}

            def body():
                return PAGE % {"pdfs": json.dumps([base64.b64encode(p).decode() for p in PDFS]),
                               "rows": json.dumps(state["rows"]), "prompt": PROMPT,
                               "held": held, "late": late, "slow": slow,
                               "twice": twice, "twice_row": twice_row}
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


@pytest.fixture
def reasons(monkeypatch):
    """The reason and the fixed words of every list stop made in the test.
    The run says the words and never the reason, so it is read here."""
    made, real = [], site.ListStopped.__init__

    def init(self, why="", *, code=""):
        made.append((why or code, code))
        real(self, why, code=code)
    monkeypatch.setattr(site.ListStopped, "__init__", init)
    return made


def _stopped_for(reasons, words, said):
    code = [code for why, code in reasons if words in why][-1]
    assert "could not be read again whole (%s)" % code in said
    assert words not in said


def _each_file_holds_its_own_pdf(tmp_path):
    """The files kept as saved, each checked to hold its own row's PDF. A
    file set aside in Manual Review is not one of them."""
    saved = sorted(f for f in (tmp_path / "out").rglob("*.pdf")
                   if "Manual Review" not in f.parts)
    for f in saved:
        assert f.read_bytes() == PDFS[DAY[f.name[:10]]], f"{f.name} holds another row's PDF"
    return saved


def _set_aside(tmp_path):
    return sorted(f.name[:10] for f in (tmp_path / "out").rglob("*.pdf")
                  if "Manual Review" in f.parts)


def _completed(tmp_path):
    progress = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    return sorted(r["date"] for r in progress.values() if r.get("state") == "Completed")


def _stray_while_listening(monkeypatch, phase):
    run_phase = getattr(hanseatic_docs.App, phase)
    listen = site.Catcher.listen
    sent = False

    def with_stray(catcher, seconds, until=None):
        wait = catcher.page.wait_for_timeout

        def send_on_poll(ms):
            nonlocal sent
            # On the app's first poll while it listens, so it can never come
            # before the app listens, and the download event is handed to
            # the app before the poll returns, so no timing decides it. A
            # run that does not listen makes no poll and gets no stray.
            if not sent:
                sent = True
                with catcher.page.expect_download():
                    catcher.page.evaluate("deliver(1)")
            return wait(ms)

        # The app's own listen hears the download it starts.
        with monkeypatch.context() as during:
            during.setattr(catcher.page, "wait_for_timeout", send_on_poll)
            return listen(catcher, seconds, until=until)

    def in_phase(app, *args):
        with monkeypatch.context() as during:
            during.setattr(site.Catcher, "listen", with_stray)
            return run_phase(app, *args)

    monkeypatch.setattr(hanseatic_docs.App, phase, in_phase)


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
        bank, tmp_path, monkeypatch, capsys, reasons):
    """The second comes 300 ms after the first, well inside the settle, so
    which order the run meets them in does not matter."""
    page, _ = bank(twice=300, twice_row=0)
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert result != 0
    assert not list((tmp_path / "out").rglob("*.pdf"))
    assert page.evaluate("window.opens") == 1
    _stopped_for(reasons, "no open was waiting for", capsys.readouterr().out)


def _assert_copy_kept_nowhere(page, tmp_path, monkeypatch, capsys):
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert result not in (0, ("stopped", 2))
    kept = _each_file_holds_its_own_pdf(tmp_path)
    assert "2026-11-03" in [f.name[:10] for f in kept]
    assert "2026-11-01" not in [f.name[:10] for f in kept]
    assert "2026-11-01" not in _completed(tmp_path)
    out = capsys.readouterr().out
    # A copy taken for C is set aside in Manual Review, never kept as C's.
    under_c = [f for f in (tmp_path / "out").rglob("*.pdf") if f.name.startswith("2026-11-01")]
    for f in under_c:
        assert "Manual Review" in f.parts and f.read_bytes() == PDFS[1]
    assert ("byte for byte" in out and under_c) or (
        "Manual Review" in out and _set_aside(tmp_path) == ["2026-11-02"])


def test_a_late_second_download_taken_for_the_next_document_is_refused(
        bank, tmp_path, monkeypatch, capsys):
    """B's open delivers again 2.5 s later, while C's slow open waits (the
    round 3 review). Whether the copy lands before C's open (a stray after
    B's save, so B's file is set aside) or is taken for C (B's file byte for
    byte, refused), nothing is kept under C, no kept file holds another
    row's PDF, and the run does not end clean. The test asserts the rule,
    not which of the two the timing gives."""
    monkeypatch.setattr(site, "DELIVERY_WINDOW_SECONDS", 8)
    page, _ = bank(twice=2500, twice_row=1, slow=6000)
    _assert_copy_kept_nowhere(page, tmp_path, monkeypatch, capsys)


def test_a_download_after_the_last_save_sets_that_file_aside(
        bank, tmp_path, monkeypatch, capsys):
    """One row. A download of a document never saved arrives
    after A's save with no open waiting, so A's file may hold another
    document. It is set aside in Manual Review and not counted complete."""
    page, _ = bank(rows=[THREE[0]])
    _stray_while_listening(monkeypatch, "_after_last_open")
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert result == 1
    assert not _each_file_holds_its_own_pdf(tmp_path)
    assert _set_aside(tmp_path) == ["2026-11-03"]
    assert _completed(tmp_path) == []
    out = capsys.readouterr().out
    assert "Manual Review" in out and '"manual_review": 1' in out


def test_a_late_copy_that_is_the_next_documents_only_download_is_never_saved(
        bank, tmp_path, monkeypatch, capsys):
    """B's open delivers again 2.5 s later, while C waits, and C's own never
    comes. If the copy is taken for C it is byte for byte B's saved file and
    is refused, and if it lands first B's file is set aside, so nothing is
    ever saved under C."""
    page, _ = bank(twice=2500, twice_row=1, slow=600000)
    _assert_copy_kept_nowhere(page, tmp_path, monkeypatch, capsys)
    assert page.evaluate("window.delivered") == [0, 1, 1]


def test_a_held_open_that_lands_after_the_stop_never_reaches_resume(
        bank, tmp_path, monkeypatch, capsys, reasons):
    """B's held open is pressed again and saved, the run stops before C, and
    B's held open lands 11.5 s after approval, past the window the run waits
    for it after the second open. Resume must not take it for C (the round 3
    review), and it is B's own other copy, so B's file stays."""
    monkeypatch.setattr(site, "DELIVERY_WINDOW_SECONDS", 4)
    page, _ = bank(held="held", late=11500, slow=3000)
    first = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert first != 0
    _stopped_for(reasons, "may still send", capsys.readouterr().out)
    _run(page, tmp_path, monkeypatch, "--all", "--yes")
    _each_file_holds_its_own_pdf(tmp_path)
    assert "2026-11-01" in _completed(tmp_path)
    assert _set_aside(tmp_path) == []


def test_a_download_on_its_way_before_the_first_open_stops_the_run(
        bank, tmp_path, monkeypatch, capsys, reasons):
    """A download from before this run lands while the run listens before
    its first open. Nothing is opened or saved."""
    page, _ = bank()
    _stray_while_listening(monkeypatch, "_catcher")
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    assert result != 0
    assert page.evaluate("window.opens") == 0
    assert not list((tmp_path / "out").rglob("*.pdf"))
    _stopped_for(reasons, "no open was waiting for", capsys.readouterr().out)


def test_an_open_dropped_for_the_prompt_is_opened_once_more_and_then_the_run_stops(
        bank, tmp_path, monkeypatch, capsys, reasons):
    """The bank drops the open that brought the prompt up and delivers on the
    next. The first open could still arrive, so the run takes no further row
    and stops as a list stop, and the next run takes the rest."""
    page, _ = bank(held="drop")
    result = _run(page, tmp_path, monkeypatch, "--all", "--yes")
    # A list stop, not the exit of a session that ended (R3-M1).
    assert result not in (0, ("stopped", 2))
    out = capsys.readouterr().out
    _stopped_for(reasons, "may still send", out)
    assert '"list_not_read": 1' in out
    saved = _each_file_holds_its_own_pdf(tmp_path)
    assert [f.name[:10] for f in saved] == ["2026-11-02", "2026-11-03"]
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_each_file_holds_its_own_pdf(tmp_path)) == 3


@pytest.mark.usefixtures("quick")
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
    assert '"alike": 1' in out
    assert page.evaluate("window.delivered") == [0, 2]


@pytest.mark.usefixtures("quick")
def test_a_row_both_plain_and_in_a_form_is_left_and_counted_once_each(
        bank, tmp_path, monkeypatch, capsys):
    """B and a copy of B inside a form share one identity. Neither is taken,
    and the run counts the two rows it left, not one taken and one left."""
    page, _ = bank()
    page.evaluate("""() => {
        const form = document.createElement('form');
        form.append(document.querySelectorAll('#rows a')[1].cloneNode(true));
        document.querySelector('#rows').append(form); }""")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    saved = _each_file_holds_its_own_pdf(tmp_path)
    assert [f.name[:10] for f in saved] == ["2026-11-01", "2026-11-03"]
    out = capsys.readouterr().out
    assert '"alike": 2' in out
    assert page.evaluate("window.delivered") == [0, 2]


@pytest.mark.usefixtures("quick")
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


@pytest.mark.usefixtures("quick")
def test_download_again_after_a_clean_run_saves_every_document_again(
        bank, tmp_path, monkeypatch, capsys):
    """A Download again fetches each document's own file once more. Its own
    record's file is the same bytes, and that is no copy of another (the
    round 5 review, MAJOR A)."""
    page, _ = bank()
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    capsys.readouterr()
    page.reload()
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes", "--redownload") == 0
    out = capsys.readouterr().out
    assert "byte for byte" not in out and '"new_files": 3' in out
    assert _set_aside(tmp_path) == []
    assert _completed(tmp_path) == ["2026-11-01", "2026-11-02", "2026-11-03"]
    # The reload set the count back, so these are the second run's opens.
    assert page.evaluate("window.opens") == 3


def test_two_documents_with_the_same_file_set_the_second_aside_and_go_on(
        bank, tmp_path, monkeypatch, capsys):
    """The bank attaches one PDF to two messages (the round 5 review, MAJOR
    B). The second is set aside in Manual Review with a note, never counted
    as downloaded, and the run goes on to the older document."""
    page, _ = bank()
    page.evaluate("PDFS[1] = PDFS[0]")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 1
    out = capsys.readouterr().out
    assert "byte for byte" in out and '"manual_review": 1' in out
    assert _completed(tmp_path) == ["2026-11-01", "2026-11-03"]
    assert _set_aside(tmp_path) == ["2026-11-02"]
    kept = sorted(f.name[:10] for f in (tmp_path / "out").rglob("*.pdf")
                  if "Manual Review" not in f.parts)
    assert kept == ["2026-11-01", "2026-11-03"]
    assert page.evaluate("window.opens") == 3
    progress = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    second = [r for r in progress.values() if r.get("date") == "2026-11-02"][0]
    assert not second["downloaded_ok"] and not second["pdf_sha256"]
    assert "byte for byte" in second["notes"]


def test_two_documents_sharing_the_last_saved_file_are_set_aside_once(
        bank, tmp_path, monkeypatch, capsys):
    """The oldest document C carries B's file, and B is a run's last saved
    file, so every later run meets C against B (the round 6 review). C is set
    aside once, and the next run's fresh open matching B again is saved as
    C's own, so no run after that sets it aside again."""
    results = []
    page, _ = bank()
    for n in range(3):
        if n:
            page.reload()
        page.evaluate("PDFS[2] = PDFS[1]")
        results.append(_run(page, tmp_path, monkeypatch, "--all", "--yes"))
    assert results == [1, 0, 0]
    progress = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    c = [r for r in progress.values() if r.get("date") == "2026-11-01"][0]
    assert c["downloaded_ok"] and c["state"] == "Completed"
    assert _set_aside(tmp_path) == ["2026-11-01"]
