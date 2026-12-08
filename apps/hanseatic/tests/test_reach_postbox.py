"""A run opens the Postbox itself (#277, MelleD on 0.74.0). After signing in,
and again after the bank's second confirmation, the bank shows a page that is
not the Postbox, and a run used to stop there until the person opened the
Postbox by hand and started it again. Only the page's own link to the Postbox
itself is pressed, on the bank's host, never a message's link, never a form.
Invented rows, offline browser, each address served its own page."""
import base64
import io
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Error, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hanseatic_docs
import hanseatic_site as site

PROMPT = "Bitte bestätigen Sie die Anmeldung in der App Hanseatic Bank Secure."

# Where the bank lands once the person approves: postbox, start or signin.
POSTBOX = """
<nav><a href="/de/start">Übersicht</a> <a href="/de/postbox">Postbox</a></nav>
<div role="tablist"><button role="tab" aria-selected="true">Alle</button></div>
<main id="rows"></main>
<script>
const PDF = "%(pdf)s";
const ASK = %(ask)s;
const AFTER = "%(after)s";
const store = window.sessionStorage;
function bump(name) { store[name] = String(Number(store[name] || 0) + 1); }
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
  bump('delivered');
}
function prompt() {
  if (document.querySelector('[role=dialog]')) return;
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  dialog.textContent = "%(prompt)s";
  document.body.append(dialog);
  // The person approves, and the bank leaves the Postbox.
  setTimeout(() => {
    dialog.remove();
    store.approved = '1';
    if (AFTER === 'start') location.href = '/de/start';
    if (AFTER === 'signin') location.href = '/de/register/sign-in';
  }, 600);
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
    bump('opens');
    // The bank asks again after the first document, and the open that
    // brings the prompt up delivers nothing.
    if (ASK && store.first && !store.approved) { prompt(); return; }
    deliver(title);
    store.first = '1';
  };
  document.querySelector('#rows').append(row);
}
append('Kontoauszug 10/2026', '03.11.2026');
append('Kontoauszug 09/2026', '03.10.2026');
</script>
"""

START = """
<header><a href="/de/start">Übersicht</a> <a href="%(link)s">%(label)s</a></header>
%(form)s
<h1>Willkommen</h1>
"""

# The person signs in again after a moment, and the bank shows its start page.
SIGN_IN = """
<form><input type="text" name="user"><input type="password" name="pw"></form>
<script>setTimeout(() => { location.href = '/de/start'; }, 800);</script>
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
    state = {"pdf": _pdf(), "ask": False, "after": "postbox", "link": "/de/postbox",
             "label": "Postbox", "form": "", "served": []}

    def serve(route):
        path = urlsplit(route.request.url).path
        state["served"].append(path)
        if path == "/de/postbox":
            body = POSTBOX % {"pdf": state["pdf"], "prompt": PROMPT,
                              "ask": "true" if state["ask"] else "false",
                              "after": state["after"]}
        elif path == "/de/register/sign-in":
            body = SIGN_IN
        else:
            body = START % state
        route.fulfill(content_type="text/html; charset=utf-8", body=body)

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
            page.route("**/*", serve)
            yield page, state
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


def _saved(tmp_path):
    return sorted((tmp_path / "out").rglob("*.pdf"))


def _opened(page) -> int:
    return int(page.evaluate("Number(sessionStorage.opens || 0)"))


def test_discover_opens_the_postbox_from_the_start_page(bank):
    page, _ = bank
    page.goto("https://meine.hanseaticbank.de/de/start")
    docs = site.collect_documents(page)
    assert [doc["date"] for doc in docs] == ["2026-11-03", "2026-10-03"]
    assert urlsplit(page.url).path == "/de/postbox"
    assert _opened(page) == 0


@pytest.mark.parametrize("link, label, form", [
    # A message's own address, whose open marks it read and downloads it.
    ("/de/postbox/4711", "Postbox", ""),
    # Another host, even with the Postbox's path.
    ("https://other.invalid/de/postbox", "Postbox", ""),
    # The Postbox's path with a query, which can name an action.
    ("/de/postbox?action=delete", "Postbox", ""),
    # A label the guard refuses.
    ("/de/postbox", "Postbox löschen", ""),
    # No link at all to the Postbox.
    ("/de/konto", "Konto", ""),
])
def test_only_the_postbox_itself_is_opened(bank, link, label, form):
    page, state = bank
    state.update(link=link, label=label, form=form)
    page.goto("https://meine.hanseaticbank.de/de/start")
    with pytest.raises(site.ListStopped, match="Open the Postbox"):
        site.collect_documents(page)
    assert urlsplit(page.url).path == "/de/start"
    assert state["served"] == ["/de/start"]


def test_a_postbox_link_inside_a_form_is_not_pressed(bank):
    page, state = bank
    state.update(link="/de/konto", label="Konto",
                 form='<form><a href="/de/postbox">Postbox</a></form>')
    page.goto("https://meine.hanseaticbank.de/de/start")
    with pytest.raises(site.ListStopped, match="Open the Postbox"):
        site.collect_documents(page)
    assert state["served"] == ["/de/start"]


def test_a_sign_in_page_is_never_moved(bank):
    page, state = bank
    page.goto("https://meine.hanseaticbank.de/de/register/sign-in")
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)
    assert state["served"] == ["/de/register/sign-in"]


@pytest.mark.parametrize("after", ["start", "signin"])
def test_a_run_carries_on_when_the_approval_leaves_the_postbox(bank, tmp_path, capsys,
                                                               monkeypatch, after):
    """The person approves the second confirmation, or signs in again, and
    the bank shows its start page. The run opens the Postbox itself and
    saves every document, with no Resume."""
    page, state = bank
    state.update(ask=True, after=after)
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    monkeypatch.setattr(site, "APPROVAL_WAIT_SECONDS", 20)
    page.goto("https://meine.hanseaticbank.de/de/start")

    assert hanseatic_docs.main(["--all", "--yes", "--config", str(_config(tmp_path))]) == 0
    said = capsys.readouterr().out
    assert "Hanseatic Bank Secure" in said and "presses nothing" in said
    saved = _saved(tmp_path)
    assert len(saved) == 2
    assert {p.read_bytes().rsplit(b"%", 1)[1].strip() for p in saved} == {
        b"Kontoauszug 10/2026", b"Kontoauszug 09/2026"}
    assert not list((tmp_path / "out").rglob("Manual Review/*.pdf"))
    # The held open died with its page, so the row was opened once more,
    # and nothing else was.
    assert _opened(page) == 3
    assert int(page.evaluate("Number(sessionStorage.delivered)")) == 2


def test_diagnose_presses_nothing_on_the_start_page(bank):
    """Diagnose reads the page the person left open, and a Postbox link is
    no exception."""
    page, state = bank
    page.goto("https://meine.hanseaticbank.de/de/start")
    with pytest.raises(site.ListStopped, match="Open the Postbox"):
        site.collect_documents(page, expand=False)
    assert state["served"] == ["/de/start"]
