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

# AFTER, where the bank lands once the person approves: postbox, start,
# signin, verify (a code page, then the start page) or route (the start page
# by the page's own router, no page loaded). DIRECT, where opening a row
# after the first sends the tab, with no prompt first: signin or verify.
POSTBOX = """
<div id="app"></div>
<script>
const PDF = "%(pdf)s";
const ASK = %(ask)s;
const AFTER = "%(after)s";
const DIRECT = "%(direct)s";
const ROWS = %(rows)s;
// LATE, ms after the prompt goes when the held open delivers after all, 0
// for never. DROP, a row whose open delivers nothing.
const LATE = %(late)s;
const DROP = "%(drop)s";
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
function showStart() {
  document.querySelector('#app').innerHTML =
    '<header><a href="/de/postbox" id="pb">Postbox</a></header><h1>Willkommen</h1>';
  document.querySelector('#pb').onclick = event => {
    event.preventDefault();
    history.pushState({}, '', '/de/postbox');
    showPostbox();
  };
}
function leave() {
  store.approved = '1';
  if (AFTER === 'start') location.href = '/de/start';
  if (AFTER === 'signin') location.href = '/de/register/sign-in';
  if (AFTER === 'verify') location.href = '/de/verify';
  if (AFTER === 'route') { history.pushState({}, '', '/de/start'); showStart(); }
}
function prompt(title) {
  // The bank builds each open's PDF afresh, so the late one is not the
  // same file byte for byte as the one opened again.
  if (LATE) setTimeout(() => deliver(title + ' (held)'), 600 + LATE);
  if (document.querySelector('[role=dialog]')) return;
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  dialog.textContent = "%(prompt)s";
  document.body.append(dialog);
  // The person approves, and the bank leaves the Postbox.
  setTimeout(() => { dialog.remove(); leave(); }, 600);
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
    // brings it up delivers nothing.
    if (store.first && !store.approved) {
      if (DIRECT === 'signin') { store.approved = '1'; location.href = '/de/register/sign-in'; return; }
      if (DIRECT === 'verify') { store.approved = '1'; location.href = '/de/verify'; return; }
      if (ASK) { prompt(title); return; }
    }
    if (title === DROP) return;
    deliver(title);
    store.first = '1';
  };
  document.querySelector('#rows').append(row);
}
function showPostbox() {
  document.querySelector('#app').innerHTML =
    '<nav><a href="/de/start">Übersicht</a> <a href="/de/postbox">Postbox</a></nav>' +
    '<div role="tablist"><button role="tab" aria-selected="true">Alle</button></div>' +
    '<main id="rows"></main>';
  ROWS.forEach(row => append(row[0], row[1]));
}
showPostbox();
</script>
"""

START = """
<header id="nav"><a href="/de/start">Übersicht</a></header>
%(form)s
<h1>Willkommen</h1>
<script>
// A start page whose menu is drawn a moment after the page, when SLOW.
function add() {
  const link = document.createElement('a');
  link.href = "%(link)s";
  link.textContent = "%(label)s";
  document.querySelector('#nav').append(' ', link);
}
if (%(slow)s) setTimeout(add, %(slow)s); else add();
</script>
"""

# The person signs in again after a moment, and the bank shows its start page.
SIGN_IN = """
<form><input type="text" name="user"><input type="password" name="pw"></form>
<script>if (%(forward)s) setTimeout(() => { location.href = '/de/start'; }, 800);</script>
"""

# The bank asks for a code, with no password field, and after the person
# types it, shows its start page.
VERIFY = """
<h1>Bitte geben Sie den Code ein</h1>
<input type="text" name="code">
<script>setTimeout(() => { location.href = '/de/start'; }, 1500);</script>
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
    state = {"pdf": _pdf(), "ask": False, "after": "postbox", "direct": "",
             "rows": [["Kontoauszug 10/2026", "03.11.2026"],
                      ["Kontoauszug 09/2026", "03.10.2026"]],
             "link": "/de/postbox", "label": "Postbox", "form": "", "slow": 0,
             "forward": True, "late": 0, "drop": "", "bounce": False, "served": []}

    def serve(route):
        path = urlsplit(route.request.url).path
        state["served"].append(path)
        if path == "/de/postbox" and state["bounce"]:
            # A Postbox link that only ever leads back to the start page,
            # under a new query each time.
            body = "<script>location.replace('/de/start?r=' + Date.now());</script>"
        elif path == "/de/postbox":
            body = POSTBOX % {"pdf": state["pdf"], "prompt": PROMPT,
                              "ask": "true" if state["ask"] else "false",
                              "after": state["after"], "direct": state["direct"],
                              "rows": json.dumps(state["rows"]),
                              "late": state["late"], "drop": state["drop"]}
        elif path == "/de/register/sign-in":
            body = SIGN_IN % {"forward": "true" if state["forward"] else "false"}
        elif path == "/de/verify":
            body = VERIFY
        else:
            # A slow menu only on a start page after the first, the one the
            # bank shows once the person has approved.
            later = state["served"].count(path) > 1
            body = START % dict(state, slow=state["slow"] if later else 0)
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


@pytest.mark.usefixtures("quick")
def test_discover_opens_the_postbox_from_the_start_page(bank):
    page, _ = bank
    page.goto("https://meine.hanseaticbank.de/de/start")
    docs = site.collect_documents(page)
    assert [doc["date"] for doc in docs] == ["2026-11-03", "2026-10-03"]
    assert urlsplit(page.url).path == "/de/postbox"
    assert _opened(page) == 0


@pytest.mark.usefixtures("quick")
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


@pytest.mark.usefixtures("quick")
def test_a_postbox_link_inside_a_form_is_not_pressed(bank):
    page, state = bank
    state.update(link="/de/konto", label="Konto",
                 form='<form><a href="/de/postbox">Postbox</a></form>')
    page.goto("https://meine.hanseaticbank.de/de/start")
    with pytest.raises(site.ListStopped, match="Open the Postbox"):
        site.collect_documents(page)
    assert state["served"] == ["/de/start"]


@pytest.mark.usefixtures("quick")
def test_a_sign_in_page_is_never_moved(bank):
    page, state = bank
    page.goto("https://meine.hanseaticbank.de/de/register/sign-in")
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)
    assert state["served"] == ["/de/register/sign-in"]


THREE = [["Kontoauszug 10/2026", "03.11.2026"], ["Kontoauszug 09/2026", "03.10.2026"],
         ["Kontoauszug 08/2026", "03.09.2026"]]


def _run_all(page, tmp_path, monkeypatch):
    monkeypatch.setattr(hanseatic_docs.App, "page", lambda self: page)
    monkeypatch.setattr(site, "APPROVAL_WAIT_SECONDS", 20)
    return hanseatic_docs.main(["--all", "--yes", "--config", str(_config(tmp_path))])


def _all_saved_once(page, tmp_path, rows):
    saved = _saved(tmp_path)
    assert len(saved) == len(rows)
    assert {p.read_bytes().rsplit(b"%", 1)[1].strip() for p in saved} == {
        r[0].encode() for r in rows}
    assert not list((tmp_path / "out").rglob("Manual Review/*.pdf"))
    # The held open died with its page, so its row was opened once more,
    # and nothing else was.
    assert _opened(page) == len(rows) + 1
    assert int(page.evaluate("Number(sessionStorage.delivered)")) == len(rows)


@pytest.mark.parametrize("after, slow", [
    ("start", 0),
    ("signin", 0),
    # A code page first, with no password field, then a start page whose
    # menu is drawn a moment late. Neither spends the one press.
    ("verify", 1200),
    # The start page by the page's own router, no page loaded, and the
    # Postbox by it again. The held open is gone all the same.
    ("route", 0),
])
def test_a_run_carries_on_when_the_approval_leaves_the_postbox(bank, tmp_path, capsys,
                                                               monkeypatch, after, slow):
    """The person approves the second confirmation, or signs in again, and
    the bank shows its start page. The run opens the Postbox itself and
    saves every document, with no Resume and no stop before the next."""
    page, state = bank
    state.update(ask=True, after=after, slow=slow, rows=THREE)
    page.goto("https://meine.hanseaticbank.de/de/start")
    assert _run_all(page, tmp_path, monkeypatch) == 0
    said = capsys.readouterr().out
    assert "Hanseatic Bank Secure" in said and "presses nothing" in said
    _all_saved_once(page, tmp_path, THREE)


@pytest.mark.parametrize("direct", ["signin", "verify"])
def test_an_open_that_goes_straight_to_a_sign_in_or_code_page_is_waited_for(
        bank, tmp_path, capsys, monkeypatch, direct):
    """Opening a row sends the tab to the bank's sign-in or a code page with
    no prompt on the Postbox first. The person is waited for, nothing is
    typed or pressed there, and the run goes on from the Postbox."""
    page, state = bank
    state.update(direct=direct, rows=THREE)
    page.goto("https://meine.hanseaticbank.de/de/postbox")
    assert _run_all(page, tmp_path, monkeypatch) == 0
    said = capsys.readouterr().out
    assert "presses nothing" in said
    _all_saved_once(page, tmp_path, THREE)


@pytest.mark.usefixtures("quick")
def test_a_run_that_starts_on_the_sign_in_page_stops_as_before(bank, tmp_path):
    page, state = bank
    state.update(forward=False)
    page.goto("https://meine.hanseaticbank.de/de/register/sign-in")
    with pytest.raises(site.SessionExpired):
        site.download_document(page, "any", tmp_path / "x.pdf")
    assert state["served"] == ["/de/register/sign-in"]
    assert not (tmp_path / "x.pdf").exists()


@pytest.mark.usefixtures("quick")
def test_two_service_notices_of_one_day_are_both_kept_without_their_numbers(
        bank, tmp_path, monkeypatch):
    page, state = bank
    rows = [["Servicemitteilung_31415926", "26.04.2023"],
            ["Servicemitteilung_27182818", "26.04.2023"]]
    state.update(rows=rows)
    page.goto("https://meine.hanseaticbank.de/de/postbox")
    assert _run_all(page, tmp_path, monkeypatch) == 0
    saved = _saved(tmp_path)
    assert len(saved) == 2 and len({p.name for p in saved}) == 2
    assert {p.parent.name for p in saved} == {"Mitteilungen"}
    for p in saved:
        assert p.name.startswith("2023-04-26 ") and "Servicemitteilung" in p.name
        assert "31415926" not in p.name and "27182818" not in p.name
    assert {p.read_bytes().rsplit(b"%", 1)[1].strip() for p in saved} == {
        r[0].encode() for r in rows}


@pytest.mark.usefixtures("quick")
def test_diagnose_presses_nothing_on_the_start_page(bank):
    """Diagnose reads the page the person left open, and a Postbox link is
    no exception."""
    page, state = bank
    page.goto("https://meine.hanseaticbank.de/de/start")
    with pytest.raises(site.ListStopped, match="Open the Postbox"):
        site.collect_documents(page, expand=False)
    assert state["served"] == ["/de/start"]


def test_a_held_open_left_by_a_route_still_owes_its_download(bank, tmp_path, monkeypatch):
    """The page routes to its start page and back after the approval, which
    ends no request, and the held open delivers after the row was opened
    again and saved. It is never taken for the next row, whose own open
    brings nothing here. The run stops, and the file saved last goes to
    Manual Review, since nothing tells which of the two it holds."""
    page, state = bank
    state.update(ask=True, after="route", rows=THREE, late=6500, drop=THREE[2][0])
    page.goto("https://meine.hanseaticbank.de/de/postbox")
    try:
        result = _run_all(page, tmp_path, monkeypatch)
    except SystemExit as stop:
        result = ("stopped", stop.code)
    assert result != 0
    out = tmp_path / "out"
    by_day = {"%s-%s-%s" % (d[6:], d[3:5], d[:2]): title for title, d in THREE}
    kept = [p for p in _saved(tmp_path) if "Manual Review" not in p.parts]
    for saved in kept:
        held = saved.read_bytes().rsplit(b"%", 1)[1].strip().decode()
        # Every file outside Manual Review holds its own row's document.
        assert held == by_day[saved.name[:10]], (saved.name, held)
    assert [p.name[:10] for p in kept] == ["2026-11-03"]
    assert list(out.rglob("Manual Review/*.pdf"))
    # The third row is never opened while the second's held open may come.
    assert _opened(page) == 3


def test_a_postbox_link_is_pressed_once_for_a_page_whatever_its_query(bank, monkeypatch):
    """A start page whose address changes its query on each visit is still
    one page, and its Postbox link is pressed once in a wait."""
    page, state = bank
    state.update(bounce=True)
    page.goto("https://meine.hanseaticbank.de/de/start?r=0")
    assert not site.wait_for_postbox_approval(page, timeout_seconds=9)
    assert state["served"].count("/de/postbox") == 1
