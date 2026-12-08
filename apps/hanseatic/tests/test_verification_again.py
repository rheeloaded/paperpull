"""The second verification Hanseatic Bank asks for after the first document
(#277), with invented rows in an offline browser. The person approves it,
PaperPull waits and presses nothing for it, and a wait that runs out stops
the run so that Resume carries on without taking a saved document again."""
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
<button type="button" id="more">Mehr anzeigen</button>
<script>
const PDF = "%(pdf)s";
const ASK_AGAIN = %(ask_again)s;
window.delivered = 0;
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
function prompt() {
  if (document.querySelector('[role=dialog]')) return;
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  dialog.textContent = "%(prompt)s";
  document.body.append(dialog);
}
function append(title, date) {
  const row = document.createElement('a');
  row.setAttribute('href', '#');
  const subtitle = document.createElement('span');
  subtitle.dataset.testId = 'list-entry-subtitle';
  subtitle.textContent = title;
  row.append(subtitle, ' ', date);
  row.onclick = event => {
    event.preventDefault();
    // The bank asks again after the first document, and until the person
    // approves it no document is delivered.
    if (window.askAgain) { prompt(); return; }
    deliver(title);
    if (ASK_AGAIN) window.askAgain = true;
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


def _pdf() -> str:
    from pypdf import PdfWriter
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(out)
    return base64.b64encode(out.getvalue()).decode()


@pytest.fixture
def bank():
    """The Postbox page, and a switch for whether it asks again after the
    first document."""
    state = {"ask_again": True, "pdf": _pdf()}

    def body():
        return PAGE % {"pdf": state["pdf"], "prompt": PROMPT,
                       "ask_again": "true" if state["ask_again"] else "false"}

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
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8",
                                                           body=body()))
            page.goto("https://meine.hanseaticbank.de/de/postbox")
            yield page, state
        finally:
            browser.close()


@pytest.fixture
def short_wait(monkeypatch):
    """The three minute wait cut to one second, through the one function
    every wait goes through."""
    waits = []
    real = site.wait_for_postbox_approval

    def wait(page, timeout_seconds=None):
        waits.append(timeout_seconds)
        return real(page, 1)
    monkeypatch.setattr(site, "wait_for_postbox_approval", wait)
    return waits


def _config(tmp_path) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0,
    }), encoding="utf-8")
    return path


def _saved(tmp_path):
    return sorted((tmp_path / "out").rglob("*.pdf"))


def test_a_verification_that_is_never_approved_stops_for_resume(bank, tmp_path, capsys,
                                                                 monkeypatch, short_wait):
    page, state = bank
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    cfg = _config(tmp_path)

    with pytest.raises(SystemExit) as stop:
        hanseatic_docs.main(["--all", "--yes", "--config", str(cfg)])
    assert stop.value.code == 2
    said = capsys.readouterr().out
    # What the person must do, that PaperPull does not do it for them, and
    # how to carry on.
    assert "Hanseatic Bank Secure" in said
    assert "presses nothing" in said
    assert "Resume" in said
    assert "run again" not in said
    assert short_wait, "the run never waited for the approval"
    # The first document is saved and the second is not, and nothing was
    # pressed while the prompt was up.
    first = _saved(tmp_path)
    assert len(first) == 1
    first_bytes = first[0].read_bytes()
    assert page.evaluate("window.delivered") == 1

    # The person approves. The Postbox comes back fresh, its history
    # folded again, and Resume takes only the document it did not have.
    state["ask_again"] = False
    page.reload()
    assert hanseatic_docs.main(["--resume", "--config", str(cfg)]) == 0
    assert page.evaluate("window.delivered") == 1
    saved = _saved(tmp_path)
    assert len(saved) == 2
    assert first[0] in saved and first[0].read_bytes() == first_bytes


def test_all_continues_after_approval_redirects_to_overview(bank, tmp_path, monkeypatch):
    page, state = bank
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    real_wait = site.wait_for_postbox_approval

    def approve_and_redirect(page, timeout_seconds=None):
        assert timeout_seconds is None
        assert site.APPROVAL_WAIT_SECONDS == 180
        state["ask_again"] = False
        page.evaluate("() => setTimeout(() => location.href = '/de', 150)")
        return real_wait(page, 5)

    monkeypatch.setattr(site, "wait_for_postbox_approval", approve_and_redirect)
    assert hanseatic_docs.main(["--all", "--yes", "--config", str(_config(tmp_path))]) == 0
    assert page.url == site.URLS["postbox"]
    assert page.evaluate("window.delivered") == 1
    assert len(_saved(tmp_path)) == 2


def test_a_prompt_already_up_stops_with_words_that_say_resume(bank, tmp_path, capsys,
                                                              monkeypatch, short_wait):
    page, _ = bank
    page.evaluate("prompt()")
    args = hanseatic_docs.build_parser().parse_args(["--all", "--config",
                                                     str(_config(tmp_path))])
    app = hanseatic_docs.App(args)
    with pytest.raises(site.SessionExpired) as stop:
        app.check_session(page)
    assert "Resume" in str(stop.value)
    said = capsys.readouterr().out
    assert "Hanseatic Bank Secure" in said and "presses nothing" in said
    assert page.evaluate("window.delivered") == 0


def test_download_all_asks_for_yes_first(bank, tmp_path, capsys, monkeypatch):
    page, state = bank
    state["ask_again"] = False
    page.reload()
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    assert hanseatic_docs.main(["--all", "--config", str(_config(tmp_path))]) == 0
    assert "Type YES" in capsys.readouterr().out
    assert page.evaluate("window.delivered") == 0
    assert not _saved(tmp_path)
