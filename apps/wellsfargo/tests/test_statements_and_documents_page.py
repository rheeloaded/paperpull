"""Wells Fargo's Statements & Documents page as a tester's checking account
showed it, and the session a typed address ended (#27).

A recording on a checking account of four, 2026-10-15, showed the page the
app had only guessed at. The statements sit in a section whose heading is
a button, "Statements and Disclosures", and show once it is pressed. Inside
is an account picker, a combobox whose entries read "<nickname> ...<last
four>", the one shown with "Selected" after it, and choosing one lists that
account's statements. Each statement is a link with no address that opens
the PDF in the same tab.

The app had found none of it. Diagnose saw no statement on the page, typed
the statements address into the signed-in tab, and Wells Fargo answered
with a session timeout and the sign-off page, so the app had ended the
tester's session. A first survey had walked the same typed addresses and
ended on the accounts summary.

So the page is reached by its own link and never a typed address, the
section is opened only when it says it is closed, each account in the
picker is read in turn and its documents carry its label, and a download
chooses its document's account first. Tests use controlled pages and
responses to check account selection, document matching and downloads
without contacting the bank. All account and document data is invented.
"""
import json
import re
import sys
from html import escape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import wellsfargo_docs as app_mod
import wellsfargo_site as site
from paperpull_core import pressing, receipt_pdf
from paperpull_core.identity import date_variants, on_its_own
from paperpull_core.testkit import receipt_app, text_pdf

# The real scroll, which ends by pressing End, kept before the fixture
# below stands in for it.
REAL_SCROLL = site.scroll_full_page

SIGNED_IN = "https://connect.secure.wellsfargo.com"
SUMMARY = SIGNED_IN + "/accounts/start?_x=T0K3N"
EDOCS = SIGNED_IN + "/edocs/documents?_x=T0K3N"

MAIN = "Main ...1111"
SAVINGS = "Way2Save Savings ...2222"
CARD = "Active Cash Card ...3333"

RECENT = "Recent statements"
MAIN_PERIODS = (RECENT, "2031", "2030")
SAVINGS_PERIODS = (RECENT, "2031", "2029")
REWARDS_NOTICE = (
    "Go to the Wells Fargo Rewards\u00ae website to review your rewards program summary.")


def statement_dom(*, account=MAIN, period=RECENT, options=MAIN_PERIODS,
                  dates=(), opened=False, picker=True, spinner=False, notice="",
                  picker_words="For time period", expanded=True, picker_title="", option_title=""):
    """The statements page's shared markup, with invented account/document data."""
    entries = "".join(
        f'<li role="option" tabindex="-1" title="{escape(option_title)}">{escape(p)}'
        f'{" Selected" if p == period else ""}</li>' for p in options)
    control = (
        f'<div role="combobox" id="dropdown-time.period" tabindex="0" '
        f'aria-expanded="{str(opened).lower()}" title="{escape(picker_title)}"><span>{escape(picker_words)} '
        f'{escape(period)}</span><ul role="listbox" {"" if opened else "hidden"}>'
        f'{entries}</ul></div>') if picker and period is not None else ""
    documents = "".join(
        f'<div><a role="link" href="/statement-{i}.pdf">'
        f'Statement {escape(d)} (123K, PDF)</a></div>' for i, d in enumerate(dates))
    message = (
        f'<p class="CustomerMessage__message___fixture">{escape(notice)}</p>') if notice else ""
    loading = '<div class="WorkingOverlay__spinner___fixture">Loading</div>' if spinner else ""
    marker = '<input type="hidden" name="select.account.text">' if period is not None else ""
    return f"""<!doctype html><meta charset="utf-8"><title>Statements</title>
      <style>
        .sr{{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}}
        li{{padding:6px;list-style:none;cursor:pointer}}
        #box{{border:1px solid #888;padding:6px;width:320px}}
      </style><main>
      <div role="heading" aria-level="2"><div role="button" tabindex="0" id="head"
        aria-expanded="{str(expanded).lower()}" aria-controls="sec">Statements and Disclosures</div></div>
      <div role="region" id="sec" aria-labelledby="head" {"" if expanded else "hidden"}>
        {marker}<span id="lbl">Account</span>
        <div role="combobox" id="box" tabindex="0" aria-haspopup="listbox" aria-expanded="false"
          aria-labelledby="lbl"><span id="shown">{escape(account)}</span>
          <ul role="listbox" id="lst" aria-label="Accounts" style="display:none"></ul></div>
        {loading}{control}{message}
        <form id="docs" action="/edocs/documents/view" method="post"
          class="StatementsAndDisclosures__statementsAndDisclosuresContainer___fixture">{documents}</form>
      </div></main>"""


EDOCS_PAGE = statement_dom(account="", period=None, expanded=False) + """<script>
const CFG = __CFG__;
let current = 0;
window.pressed = []; window.headPresses = 0; window.lists = 0;
function render() {
  const acct = CFG.accounts[current];
  document.getElementById('shown').textContent = acct.label;
  const lst = document.getElementById('lst'); lst.innerHTML = '';
  CFG.accounts.forEach((a, i) => {
    const li = document.createElement('li'); li.setAttribute('role', 'option'); li.tabIndex = -1;
    li.dataset.i = i; li.textContent = a.label;
    if (i === current) { const s = document.createElement('span'); s.className = 'sr';
      s.textContent = 'Selected'; li.appendChild(s); }
    lst.appendChild(li);
  });
  const form = document.getElementById('docs'); form.innerHTML = '';
  acct.docs.forEach(d => {
    const div = document.createElement('div'); const a = document.createElement('a');
    a.setAttribute('role', 'link'); a.tabIndex = 0; a.dataset.doc = acct.id + ':' + d;
    a.textContent = 'Statement ' + d + ' (123K, PDF)'; div.appendChild(a); form.appendChild(div);
  });
}
async function list(path) {
  window.lists++;
  await fetch(path + '?F=J&_x=T0K3N', {method: 'POST', body: '{}'});
}
document.getElementById('head').addEventListener('click', async () => {
  window.headPresses++;
  const head = document.getElementById('head'), sec = document.getElementById('sec');
  if (head.getAttribute('aria-expanded') === 'true') {
    head.setAttribute('aria-expanded', 'false'); sec.hidden = true; return; }
  head.setAttribute('aria-expanded', 'true');
  await list('/edocs/documents/statement/list');
  render(); sec.hidden = false;
});
const box = document.getElementById('box');
function setOpen(o) { box.setAttribute('aria-expanded', o ? 'true' : 'false');
  document.getElementById('lst').style.display = o ? 'block' : 'none'; }
box.addEventListener('click', async (e) => {
  const li = e.target.closest('[role=option]');
  if (li) {
    setOpen(false);
    const i = +li.dataset.i, a = CFG.accounts[i];
    if (CFG.silent.includes(a.id)) return;
    await list('/edocs/documents/statement/list/account/' + a.id + '/period/default');
    await new Promise(r => setTimeout(r, 200));
    current = i; render(); return;
  }
  setOpen(box.getAttribute('aria-expanded') !== 'true');
});
box.addEventListener('keydown', e => {
  if (e.key === 'Escape') setOpen(false);
  // End in a closed picker chooses its last account, as it does in a select.
  if (e.key === 'End' && CFG.endChooses && box.getAttribute('aria-expanded') !== 'true') {
    current = CFG.accounts.length - 1; render(); }
});
document.getElementById('docs').addEventListener('click', e => {
  const a = e.target.closest('a[role=link]');
  if (a) { e.preventDefault(); window.pressed.push(a.dataset.doc); }
});
if (CFG.expanded) { document.getElementById('head').setAttribute('aria-expanded', 'true');
  render(); document.getElementById('sec').hidden = false; }
</script>"""

SUMMARY_PAGE = """<!doctype html><meta charset="utf-8"><title>Account Summary</title>
<main><h1>Account Summary</h1><p>Main ...1111</p>%s</main>"""
DOCUMENTS_LINK = '<a href="/edocs/documents?_x=T0K3N">Statements &amp; Documents</a>'


def _account(label, docs, ident=None):
    return {"id": ident or "a" + label[-4:], "label": label, "docs": list(docs)}


class Site:
    """Wells Fargo's addresses, served from here. Every address the tab is
    sent to is kept, so a typed one would show."""

    def __init__(self, accounts, expanded=False, silent=(), link=True, end_chooses=False):
        self.cfg = {"accounts": accounts, "expanded": expanded, "silent": list(silent),
                    "endChooses": end_chooses}
        self.link = link
        self.navigations = []
        self.posts = []

    def handle(self, route):
        req = route.request
        parts = urlsplit(req.url)
        if req.is_navigation_request():
            self.navigations.append(req.url)
        if parts.hostname not in ("connect.secure.wellsfargo.com", "www.wellsfargo.com"):
            return route.abort()
        if req.method == "POST":
            self.posts.append(parts.path)
            return route.fulfill(status=200, content_type="application/json", body='"ok"')
        if parts.path == "/accounts/start":
            return route.fulfill(content_type="text/html",
                                 body=SUMMARY_PAGE % (DOCUMENTS_LINK if self.link else ""))
        if parts.path == "/edocs/documents":
            return route.fulfill(content_type="text/html",
                                 body=EDOCS_PAGE.replace("__CFG__", json.dumps(self.cfg)))
        if parts.path.startswith("/edocs/documents/download/"):
            return route.fulfill(content_type="text/html", body="<p>the statement</p>")
        if parts.path == "/edocs/support/error/session_timeout":
            return route.fulfill(content_type="text/html", body="<p>Your session has ended</p>")
        return route.fulfill(content_type="text/html", body="<p>Wells Fargo</p>")


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    driver = pw.sync_playwright().start()
    try:
        b = driver.chromium.launch(headless=True)
    except Exception as e:                       # no browser on this machine
        driver.stop()
        pytest.skip("no browser to drive: %s" % e)
    yield b
    b.close()
    driver.stop()


@pytest.fixture
def open_site(browser):
    contexts = []

    def opener(fake: Site | None = None, url: str = EDOCS):
        ctx = browser.new_context()
        contexts.append(ctx)
        ctx.route("**/*", fake.handle if fake is not None else lambda route: route.abort())
        pg = ctx.new_page()
        if fake is None:
            pg.route(url, lambda route: route.fulfill(content_type="text/html", body="<main></main>"))
        pg.goto(url)
        if fake is not None:
            fake.navigations.clear()
        return pg
    yield opener
    for ctx in contexts:
        ctx.close()


@pytest.fixture
def page(open_site):
    return open_site()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Nothing to expand or scroll on these pages, and no overlay to put
    away."""
    monkeypatch.setattr(site, "expand_all", lambda pg: None)
    monkeypatch.setattr(site, "scroll_full_page", lambda pg, *a, **k: None)
    monkeypatch.setattr(site, "dismiss_overlay", lambda pg: None)
    monkeypatch.setattr(site, "_SHOW_MS", 4000)
    monkeypatch.setattr(site, "_SETTLE_MS", 300)


@pytest.fixture
def presses(monkeypatch):
    """Stands in for the catch. It presses the control the way the real
    catch does and saves a PDF naming the statement the press landed on."""
    def fake(pg, el, label, out_path, trace=None, dl_dir=None):
        before = len(pg.evaluate("window.pressed"))
        el.click(timeout=3000)
        landed = pg.evaluate("window.pressed")[before:]
        Path(out_path).write_bytes(b"%PDF-1.4\n% " + ",".join(landed).encode() + b"\n%%EOF\n")
        return bool(landed)
    monkeypatch.setattr(site, "_catch_pdf", fake)


def _pressed(pg):
    return pg.evaluate("window.pressed")


# -- reaching the page --------------------------------------------------------

def test_a_signed_in_page_is_left_by_its_own_link_never_a_typed_address(open_site):
    fake = Site([_account(MAIN, ["09/30/26"])])
    pg = open_site(fake, SUMMARY)
    assert site.goto_documents(pg) is True
    assert fake.navigations == [EDOCS], fake.navigations
    assert pg.evaluate("window.headPresses") == 1
    assert site._shows_documents(pg)


def test_the_statements_page_already_open_is_never_navigated(open_site):
    fake = Site([_account(MAIN, ["09/30/26", "08/31/26"])])
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg) is True
    assert fake.navigations == []
    assert pg.evaluate("window.headPresses") == 1
    assert pg.get_attribute("#head", "aria-expanded") == "true"


def test_a_section_that_says_it_is_open_is_never_pressed(open_site):
    """Pressing an open section closes it."""
    fake = Site([_account(MAIN, ["09/30/26"])], expanded=True)
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg) is True
    assert pg.evaluate("window.headPresses") == 0
    assert pg.get_attribute("#head", "aria-expanded") == "true"


def test_a_tab_off_the_signed_in_site_stops_with_what_to_do(open_site):
    fake = Site([_account(MAIN, ["09/30/26"])])
    pg = open_site(fake, "https://www.wellsfargo.com/help")
    with pytest.raises(pressing.Stop) as stop:
        site.goto_documents(pg)
    assert "yourself" in " ".join(stop.value.lines)
    assert fake.navigations == []


def test_a_signed_in_page_with_no_link_stops_rather_than_type_an_address(open_site):
    fake = Site([_account(MAIN, ["09/30/26"])], link=False)
    pg = open_site(fake, SUMMARY)
    with pytest.raises(pressing.Stop):
        site.goto_documents(pg)
    assert fake.navigations == []


def test_the_page_a_session_ended_on_reads_as_signed_out(open_site):
    fake = Site([_account(MAIN, ["09/30/26"])])
    pg = open_site(fake, SIGNED_IN + "/edocs/support/error/session_timeout")
    assert site.looks_signed_out(pg)
    assert site.goto_documents(pg) is False
    assert fake.navigations == []


def test_a_statement_left_open_in_the_tab_goes_back_to_its_list(open_site, monkeypatch):
    fake = Site([_account(MAIN, ["09/30/26"])])
    pg = open_site(fake, EDOCS)
    pg.goto(SIGNED_IN + "/edocs/documents/download/d1?_x=T0K3N")
    monkeypatch.setattr(site, "_shows_a_pdf", lambda p: "/download/" in (p.url or ""))
    assert site.goto_documents(pg) is True
    assert urlsplit(pg.url).path == "/edocs/documents"
    assert site._shows_documents(pg)


# -- the accounts ---------------------------------------------------------------

def test_an_entry_of_the_picker_reads_as_its_account():
    assert site.account_label("Main ...1111 Selected") == MAIN
    assert site.account_label("Main ...1111Selected") == MAIN
    assert site.account_label("Way2Save Savings ...2222") == SAVINGS
    assert site.account_label("Accounts") == ""
    assert site.account_tail(CARD) == "3333"
    assert site.is_account_option(CARD)
    for words in ("Transfer ...1234", "Pay bills ...1234", "Sign off ...1234", "Statements"):
        assert not site.is_account_option(words), words


def test_each_account_in_the_picker_is_read_with_its_label(open_site):
    fake = Site([_account(MAIN, ["09/30/26", "08/31/26"]),
                 _account(SAVINGS, ["09/30/26"]),
                 _account(CARD, ["09/15/26"])])
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg)
    docs = site.collect_download_docs(pg)
    got = sorted((d.account, d.date_text) for d in docs)
    assert got == sorted([(MAIN, "2026-09-30"), (MAIN, "2026-08-31"),
                          (SAVINGS, "2026-09-30"), (CARD, "2026-09-15")]), got
    keys = {app_mod.Document(category="Statement", date=d.date_text, title=d.title,
                             account=d.account).key for d in docs}
    assert len(keys) == 4


def test_one_account_in_the_picker_keeps_the_keys_records_have(open_site):
    fake = Site([_account(MAIN, ["09/30/26", "08/31/26"])])
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg)
    docs = site.collect_download_docs(pg)
    assert sorted(d.date_text for d in docs) == ["2026-08-31", "2026-09-30"]
    assert all(d.account == "" for d in docs)


def test_two_accounts_ending_in_the_same_digits_stop_the_list(open_site):
    fake = Site([_account(MAIN, ["09/30/26"], "a1"),
                 _account("Kids Savings ...1111", ["09/30/26"], "a2")])
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg)
    with pytest.raises(pressing.Stop):
        site.collect_download_docs(pg)


def test_an_account_whose_list_never_comes_stops_the_run(open_site):
    """Its statements read then would be another account's."""
    fake = Site([_account(MAIN, ["09/30/26"]), _account(SAVINGS, ["08/31/26"])],
                silent=["a2222"])
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg)
    with pytest.raises(pressing.NoAnswer):
        site.collect_download_docs(pg)


def test_the_end_key_never_reaches_the_picker_while_an_account_is_read(open_site, monkeypatch):
    """The scroll to the foot of the page ends with End, and the picker
    held the focus its entry's press left. In a picker where End chooses
    the last account, as a select does, that account's statements were
    read under the account just chosen (a review of the first build)."""
    monkeypatch.setattr(site, "scroll_full_page",
                        lambda pg, *a, **k: REAL_SCROLL(pg, rounds=1, delay_ms=100))
    fake = Site([_account(MAIN, ["09/30/26"]), _account(SAVINGS, ["08/31/26"]),
                 _account(CARD, ["07/15/26"])], end_chooses=True)
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg)
    docs = site.collect_download_docs(pg)
    assert sorted((d.account, d.date_text) for d in docs) == sorted(
        [(MAIN, "2026-09-30"), (SAVINGS, "2026-08-31"), (CARD, "2026-07-15")])


def test_a_picker_that_moved_to_another_account_stops_the_list(open_site, monkeypatch):
    """Should the focus stay on the picker after all, the account it shows
    is read again before its statements are taken."""
    monkeypatch.setattr(site, "_let_go_of_focus", lambda pg: None)
    monkeypatch.setattr(site, "scroll_full_page",
                        lambda pg, *a, **k: REAL_SCROLL(pg, rounds=1, delay_ms=100))
    fake = Site([_account(MAIN, ["09/30/26"]), _account(SAVINGS, ["08/31/26"]),
                 _account(CARD, ["07/15/26"])], end_chooses=True)
    pg = open_site(fake, EDOCS)
    assert site.goto_documents(pg)
    with pytest.raises(pressing.Stop) as stop:
        site.collect_download_docs(pg)
    assert stop.value.reason == "the picker moved to another account"


def test_records_of_no_account_a_listing_of_several_replaces_are_dropped_unless_done():
    """Old records of no account would be refused on every run once the
    page lists several accounts. Those not done go, those done stay, and a
    statement of another day is not touched."""
    title = "Account Statement - September 30, 2026"
    old = {"category": "Statement", "date": "2026-09-30", "title": title, "account": ""}
    records = {
        "Statement:2026-09-30:%s:Unnamed" % title: dict(old),
        "kept-done": dict(old, downloaded_ok=True),
        "other-day": dict(old, date="2026-08-31"),
    }
    listed = [app_mod.Document(category="Statement", date="2026-09-30", title=title,
                               account=MAIN)]
    dropped = app_mod.drop_unaccounted(records, listed, lambda rec: bool(rec.get("downloaded_ok")))
    assert dropped == 1
    assert sorted(records) == ["kept-done", "other-day"]
    assert app_mod.drop_unaccounted(dict(records), [], lambda rec: False) == 0


def test_the_key_keeps_the_last_four_so_a_new_nickname_finds_its_records():
    one = app_mod.Document(category="Statement", date="2026-09-30",
                           title="Account Statement - September 30, 2026", account=MAIN)
    renamed = app_mod.Document(category="Statement", date="2026-09-30",
                               title="Account Statement - September 30, 2026",
                               account="Everyday Checking ...1111")
    assert one.key == renamed.key
    assert one.key.endswith(":1111")
    # A document of no account keeps the key every record had before #27.
    none = app_mod.Document(category="Statement", date="2026-09-30",
                            title="Account Statement - September 30, 2026")
    assert none.key == "Statement:2026-09-30:Account Statement - September 30, 2026:Unnamed"


# -- the download ---------------------------------------------------------------

def _download(pg, tmp_path, account, iso, trace):
    return site.download_bill(pg, tmp_path, iso, tmp_path / "out.pdf",
                              title="Account Statement - " + iso, trace=trace,
                              account=account)


def test_a_download_chooses_its_documents_account_first(open_site, presses, tmp_path):
    fake = Site([_account(MAIN, ["09/30/26"]), _account(SAVINGS, ["09/30/26"])])
    pg = open_site(fake, EDOCS)
    trace: list = []
    assert _download(pg, tmp_path, SAVINGS, "2026-09-30", trace) is True
    assert _pressed(pg) == ["a2222:09/30/26"]
    assert b"a2222:09/30/26" in (tmp_path / "out.pdf").read_bytes()


def test_a_document_of_no_account_on_a_page_of_several_is_refused(open_site, presses, tmp_path):
    fake = Site([_account(MAIN, ["09/30/26"]), _account(SAVINGS, ["09/30/26"])])
    pg = open_site(fake, EDOCS)
    trace: list = []
    assert _download(pg, tmp_path, "", "2026-09-30", trace) is False
    assert _pressed(pg) == []
    assert trace[-1]["why"] == "the document names no account and the page lists several"


def test_a_document_whose_account_left_the_picker_is_refused(open_site, presses, tmp_path):
    fake = Site([_account(MAIN, ["09/30/26"]), _account(SAVINGS, ["09/30/26"])])
    pg = open_site(fake, EDOCS)
    trace: list = []
    assert _download(pg, tmp_path, CARD, "2026-09-30", trace) is False
    assert _pressed(pg) == []
    assert trace[-1]["why"] == "the document's account is not in the picker"


def test_a_document_of_no_account_on_a_page_of_one_is_taken(open_site, presses, tmp_path):
    fake = Site([_account(MAIN, ["09/30/26"])])
    pg = open_site(fake, EDOCS)
    assert _download(pg, tmp_path, "", "2026-09-30", []) is True
    assert _pressed(pg) == ["a1111:09/30/26"]


@pytest.mark.parametrize("with_picker", [False, True])
def test_a_visible_spinner_prevents_accepting_an_unfinished_statement_view(page, monkeypatch, with_picker):
    page.set_content(statement_dom(picker=with_picker, spinner=True, notice=REWARDS_NOTICE))
    wait = Mock(side_effect=lambda _ms: page.set_content(statement_dom(period="2030")))
    monkeypatch.setattr(page, "wait_for_timeout", wait)
    box = site._period_picker(page)
    assert box is not None and site._period_shown(box) == "2030"
    wait.assert_called_once_with(250)


def test_a_filter_removed_during_loading_is_waited_for(page, monkeypatch):
    page.set_content(statement_dom(picker=False))
    wait = Mock(side_effect=lambda _ms: page.set_content(statement_dom()))
    monkeypatch.setattr(page, "wait_for_timeout", wait)
    assert site._period_picker(page) is not None
    wait.assert_called_once_with(250)


def test_a_completed_rewards_only_result_has_no_periods(page):
    page.set_content(statement_dom(account=CARD, picker=False, notice=REWARDS_NOTICE))
    assert site._rewards_only(page)
    assert site._period_picker(page) is None


@pytest.mark.parametrize("notice,dates", [
    ("The statement list could not be loaded.", ()),
    (REWARDS_NOTICE, ("08/31/2031",)),
])
def test_an_error_or_nonempty_list_is_not_a_completed_rewards_only_result(page, monkeypatch, notice, dates):
    page.set_content(statement_dom(picker=False, notice=notice, dates=dates))
    monkeypatch.setattr(page, "wait_for_timeout", Mock())
    assert not site._rewards_only(page)
    with pytest.raises(pressing.Stop) as stopped:
        site._period_picker(page)
    assert stopped.value.list_unread


@pytest.fixture
def selection(page, monkeypatch):
    """Mock only the action results and network events; read real DOM states."""
    page.set_content(statement_dom())
    states = [statement_dom(opened=True), statement_dom(period="2030")]
    click = Mock(side_effect=lambda *args, **kwargs: page.set_content(states.pop(0)))
    monkeypatch.setattr(site.pressing, "click", click)
    request = SimpleNamespace(
        url=SIGNED_IN + "/edocs/documents/statement/list/account/a1111/period/2030",
        method="POST")
    response = Mock(request=request, status=200)
    # Response.finished left unobserved background tasks on the live server.
    response.finished.side_effect = AssertionError("Use the completed-request event")
    finished, answered = MagicMock(), MagicMock()
    finished.__enter__.return_value = SimpleNamespace(value=request)
    answered.__enter__.return_value = SimpleNamespace(value=response)
    expect_finished, expect_response = Mock(return_value=finished), Mock(return_value=answered)
    monkeypatch.setattr(page, "expect_request_finished", expect_finished)
    monkeypatch.setattr(page, "expect_response", expect_response)
    return SimpleNamespace(
        page=page, states=states, click=click, request=request, response=response,
        finished=finished, answered=answered,
        expect_finished=expect_finished, expect_response=expect_response)


def test_selecting_a_year_waits_for_its_matching_completed_post_without_leaking_a_response_wait(selection):
    s = selection
    site._choose_period(s.page, "2030")
    assert site._period_shown(site._period_picker(s.page)) == "2030"
    assert s.click.call_count == 2
    s.finished.__enter__.assert_called_once()
    s.finished.__exit__.assert_called_once()
    s.response.finished.assert_not_called()
    request_matches = s.expect_finished.call_args.args[0]
    response_matches = s.expect_response.call_args.args[0]
    assert request_matches(s.request) and response_matches(s.response)
    for url, method in [
        (s.request.url, "GET"),
        (s.request.url.replace("/2030", "/2031"), "POST"),
        ("https://evil.test/edocs/documents/statement/list/account/a1111/period/2030", "POST"),
    ]:
        request = SimpleNamespace(url=url, method=method)
        assert not request_matches(request)
        assert not response_matches(SimpleNamespace(request=request))


def test_a_newer_year_can_be_selected_after_an_older_year(selection):
    s = selection
    site._choose_period(s.page, "2030")
    s.states.extend([statement_dom(period="2030", opened=True), statement_dom(period="2031")])
    s.request.url = s.request.url.replace("/2030", "/2031")
    site._choose_period(s.page, "2031")
    assert site._period_shown(site._period_picker(s.page)) == "2031"
    assert s.click.call_count == 4
    s.response.finished.assert_not_called()


@pytest.mark.parametrize("failure", ["http", "timeout", "different_request", "unchanged_period"])
def test_an_unsuccessful_or_incomplete_period_change_stops_even_if_the_page_responds(selection, failure):
    s = selection
    if failure == "http":
        s.response.status = 503
    elif failure == "timeout":
        from playwright.sync_api import TimeoutError
        s.answered.__exit__.side_effect = TimeoutError("The period request did not answer")
    elif failure == "different_request":
        s.finished.__enter__.return_value.value = SimpleNamespace(
            url=s.request.url, method=s.request.method)
    else:
        s.states[1] = statement_dom()
    with pytest.raises(pressing.Stop) as stopped:
        site._choose_period(s.page, "2030")
    assert stopped.value.list_unread
    s.response.finished.assert_not_called()


@pytest.mark.parametrize("options", [(RECENT, "2030", "Pay 2029"), (RECENT, "2030", "2030")])
def test_unknown_or_repeated_period_options_stop_before_a_year_is_pressed(selection, options):
    s = selection
    s.states[0] = statement_dom(opened=True, options=options)
    with pytest.raises(pressing.Stop):
        site._choose_period(s.page, "2030")
    assert s.click.call_count == 1
    s.expect_response.assert_not_called()


def test_a_forbidden_picker_label_is_refused_before_any_press(selection):
    s = selection
    s.page.set_content(statement_dom(picker_words="Change time period"))
    with pytest.raises(pressing.Stop):
        site._choose_period(s.page, "2030")
    s.click.assert_not_called()


@pytest.mark.parametrize("required_guard", ["FORBIDDEN_CONTROL_RE", "SAFE_DOC_CONTROL_RE"])
@pytest.mark.parametrize("control", ["picker", "option"])
def test_each_required_guard_can_block_a_period_control_before_it_is_pressed(
        selection, monkeypatch, required_guard, control):
    s = selection
    if required_guard == "FORBIDDEN_CONTROL_RE":
        pattern = r"For time period" if control == "picker" else r"2030"
    else:
        pattern = r"(?!)" if control == "picker" else r"statement"
    monkeypatch.setattr(site, required_guard, re.compile(pattern, re.I))
    with pytest.raises(pressing.Stop):
        site._period_options(s.page, s.page.locator(site._PERIOD_PICKER))
    assert s.click.call_count == (0 if control == "picker" else 1)
    s.expect_response.assert_not_called()


@pytest.mark.parametrize("control", ["picker", "option"])
@pytest.mark.parametrize("forbidden", ["Make a payment", "Change preferences"])
def test_a_forbidden_alternate_label_still_blocks_a_period_control(selection, control, forbidden):
    s = selection
    if control == "picker":
        s.page.set_content(statement_dom(picker_title=forbidden))
    else:
        s.states[0] = statement_dom(opened=True, option_title=forbidden)
    with pytest.raises(pressing.Stop):
        site._choose_period(s.page, "2030")
    assert s.click.call_count == (0 if control == "picker" else 1)
    s.expect_response.assert_not_called()


@pytest.mark.parametrize("label", ["2030", "2030Selected", "For time period 2030"])
def test_year_labels_are_not_general_document_actions(label):
    assert not site.is_safe_control(label)


def test_a_year_missing_from_the_picker_is_not_guessed(selection):
    s = selection
    with pytest.raises(pressing.Stop):
        site._choose_period(s.page, "2028")
    assert s.click.call_count == 1
    s.expect_response.assert_not_called()


@pytest.mark.parametrize("after_open", [True, False])
def test_an_account_that_moves_during_period_selection_stops_before_further_actions(selection, after_open):
    s = selection
    s.states[0 if after_open else 1] = statement_dom(
        account=SAVINGS, opened=after_open, period=RECENT if after_open else "2030")
    with pytest.raises(site.PickerMoved):
        site._choose_period(s.page, "2030", s.page.locator("#box"), [MAIN, SAVINGS], MAIN)
    assert s.click.call_count == (1 if after_open else 2)


@pytest.fixture
def history(page, monkeypatch):
    """Explicit DOM outcomes at the account/period action boundaries."""
    snapshots = {
        (MAIN, RECENT): statement_dom(dates=("08/31/2031",)),
        (MAIN, "2031"): statement_dom(period="2031", dates=("08/31/2031", "02/28/2031")),
        (MAIN, "2030"): statement_dom(period="2030", dates=("07/31/2030",)),
        (SAVINGS, RECENT): statement_dom(
            account=SAVINGS, options=SAVINGS_PERIODS, dates=("09/30/2031",)),
        (SAVINGS, "2031"): statement_dom(
            account=SAVINGS, options=SAVINGS_PERIODS, period="2031", dates=("09/30/2031",)),
        (SAVINGS, "2029"): statement_dom(
            account=SAVINGS, options=SAVINGS_PERIODS, period="2029", dates=("06/30/2029",)),
        (CARD, RECENT): statement_dom(account=CARD, picker=False, notice=REWARDS_NOTICE),
    }
    page.set_content(snapshots[MAIN, RECENT])
    box = page.locator("#box")
    picker = Mock(return_value=(box, [MAIN, SAVINGS, CARD]))

    def account_result(_page, account):
        page.set_content(snapshots[account, RECENT])
        return True

    def period_result(_page, period, _box, _labels, account):
        page.set_content(snapshots[account, period])

    choose_account, choose_period = Mock(side_effect=account_result), Mock(side_effect=period_result)
    def menu(_page, _box):
        shown = page.evaluate("document.getElementById('shown').textContent")
        return Mock(), list(SAVINGS_PERIODS if SAVINGS in shown else MAIN_PERIODS)

    options = Mock(side_effect=menu)
    monkeypatch.setattr(site, "account_picker", picker)
    monkeypatch.setattr(site, "choose_account", choose_account)
    monkeypatch.setattr(site, "_choose_period", choose_period)
    monkeypatch.setattr(site, "_period_options", options)
    return SimpleNamespace(
        page=page, box=box, snapshots=snapshots, picker=picker, options=options,
        menu=menu, choose_account=choose_account, choose_period=choose_period)


def test_every_accounts_own_years_are_read_once_and_rewards_do_not_hide_other_history(history):
    h = history
    docs = site.collect_download_docs(h.page)
    assert sorted((d.account, d.date_text, d.rows) for d in docs) == sorted([
        (MAIN, "2031-08-31", 1), (MAIN, "2031-02-28", 1), (MAIN, "2030-07-31", 1),
        (SAVINGS, "2031-09-30", 1), (SAVINGS, "2029-06-30", 1)])
    assert [c.args[1] for c in h.choose_account.call_args_list] == [MAIN, SAVINGS, CARD]
    assert [(c.args[4], c.args[1]) for c in h.choose_period.call_args_list] == [
        (MAIN, RECENT), (MAIN, "2031"), (MAIN, "2030"), (MAIN, RECENT),
        (SAVINGS, RECENT), (SAVINGS, "2031"), (SAVINGS, "2029"), (SAVINGS, RECENT)]


@pytest.mark.parametrize("tail,account,expected", [
    ("2222", SAVINGS, ["2029-06-30", "2031-09-30"]),
    ("3333", CARD, []),
])
def test_only_accounts_never_reads_an_excluded_accounts_periods(history, tail, account, expected):
    h = history
    h.options.side_effect = None
    h.options.return_value = (Mock(), list(SAVINGS_PERIODS))
    docs = site.collect_download_docs(h.page, only=[tail])
    assert sorted(d.date_text for d in docs) == expected
    assert all(d.account == account for d in docs)
    h.choose_account.assert_called_once_with(h.page, account)
    assert all(c.args[4] == account for c in h.choose_period.call_args_list)
    if account == CARD:
        h.options.assert_not_called()


def test_a_single_accounts_history_keeps_its_existing_unaccounted_keys(history):
    h = history
    h.picker.return_value = (h.box, [MAIN])
    docs = site.collect_download_docs(h.page)
    assert sorted((d.account, d.date_text) for d in docs) == [
        ("", "2030-07-31"), ("", "2031-02-28"), ("", "2031-08-31")]
    h.choose_account.assert_not_called()


@pytest.mark.parametrize("empty_year", [False, True])
def test_overlapping_periods_preserve_duplicate_rows_and_do_not_hide_older_years(history, empty_year):
    h = history
    h.snapshots[MAIN, "2031"] = statement_dom(
        period="2031", dates=() if empty_year else ("08/31/2031", "08/31/2031"))
    docs = site.collect_download_docs(h.page)
    assert any(d.account == MAIN and d.date_text == "2030-07-31" for d in docs)
    assert [d.rows for d in docs if d.account == MAIN and d.date_text == "2031-08-31"] == [
        1 if empty_year else 2]


def test_a_year_whose_rows_belong_to_another_year_stops_discovery(history):
    h = history
    h.snapshots[MAIN, "2030"] = statement_dom(period="2030", dates=("07/31/2031",))
    with pytest.raises(pressing.Stop):
        site.collect_download_docs(h.page)


def test_an_account_that_moves_before_a_period_is_read_stops_discovery(history):
    h = history
    h.snapshots[MAIN, "2030"] = statement_dom(
        account=SAVINGS, period="2030", dates=("07/31/2030",))
    with pytest.raises(site.PickerMoved):
        site.collect_download_docs(h.page, only=["1111"])
    h.choose_account.assert_called_once_with(h.page, MAIN)


def test_discovering_years_preserves_saved_history_and_is_idempotent(history, tmp_path, monkeypatch):
    h = history
    app = receipt_app(app_mod, tmp_path)
    monkeypatch.setattr(app, "page", lambda: h.page)
    saved = app_mod.Document(
        title="Account Statement - August 31, 2031", category="Statement", date="2031-08-31",
        account=MAIN, downloaded_ok=True, state="Completed")
    app.discovery.update(saved.key, saved.to_dict())
    app.progress.update(saved.key, saved.to_dict())
    before = dict(app.progress.data)
    assert app.cmd_discover(quiet=True) == 4
    h.options.side_effect = h.menu
    h.page.set_content(h.snapshots[MAIN, RECENT])
    assert app.cmd_discover(quiet=True) == 0
    assert len(app.discovery.data) == 5
    assert app.progress.data == before and app._already_done(saved)


def test_historical_and_newer_downloads_select_their_accounts_year_before_taking_a_pdf(
        history, tmp_path, monkeypatch):
    h = history
    fetch = Mock(side_effect=[
        text_pdf(["Account number ****2222", "Statement date June 30, 2029"]),
        text_pdf(["Account number ****2222", "Statement date September 30, 2031"]),
    ])
    monkeypatch.setattr(site, "_fetch_pdf", fetch)
    for date, title, year in [
        ("2029-06-30", "Account Statement - June 30, 2029", "2029"),
        ("2031-09-30", "Account Statement - September 30, 2031", "2031"),
    ]:
        output = tmp_path / (date + ".pdf")
        assert site.download_bill(h.page, tmp_path, date, output, title=title, account=SAVINGS)
        assert h.choose_account.call_args.args[1] == SAVINGS
        assert (h.choose_period.call_args.args[1], h.choose_period.call_args.args[4]) == (year, SAVINGS)
        text = receipt_pdf.pdf_text(output).lower()
        assert any(on_its_own(v, text) for v in date_variants(date))
        assert on_its_own("2222", text)
    assert fetch.call_count == 2


def test_a_historical_pdf_is_fetched_filed_and_matches_its_statement_date_and_account(page, tmp_path, monkeypatch):
    page.set_content(statement_dom(period="2030", dates=("07/31/2030", "08/31/2030")))
    box = page.locator("#box")
    monkeypatch.setattr(site, "account_picker", Mock(return_value=(box, [MAIN, SAVINGS])))
    documents = site._Found()
    site._add_documents(documents, site._survey(page), MAIN)
    app = receipt_app(app_mod, tmp_path)
    app._context, app._work_page, app._dl_dir = page.context, page, tmp_path / "downloads"
    for document in documents:
        app._record_rawdoc(document, EDOCS)
    doc = next(app_mod.Document.from_dict(r) for r in app.discovery.data.values()
               if r["date"] == "2030-07-31")
    pdfs = {
        "/statement-0.pdf": text_pdf(["Wells Fargo Account Statement", "Account number ****1111",
                                     "Statement date July 31, 2030"]),
        "/statement-1.pdf": text_pdf(["Wells Fargo Account Statement", "Account number ****2222",
                                     "Statement date August 31, 2030"]),
    }
    requested = []

    def pdf_response(route):
        path = urlsplit(route.request.url).path
        requested.append(path)
        route.fulfill(content_type="application/pdf", body=pdfs[path])

    page.route("**/*.pdf", pdf_response)
    app.download_one(page, doc, "historical-statement.pdf")
    assert requested == ["/statement-0.pdf"]
    record = app.progress.get(doc.key)
    assert record["state"] == "Completed" and record["downloaded_ok"]
    path = Path(record["pdf_path"])
    assert receipt_pdf.validate_pdf(path, 2000).ok
    text = receipt_pdf.pdf_text(path).lower()
    assert any(on_its_own(v, text) for v in date_variants(doc.date))
    assert on_its_own(site.account_tail(doc.account), text)


def test_a_period_that_moves_after_the_control_is_found_prevents_fetching_its_pdf(page, tmp_path, monkeypatch):
    page.set_content(statement_dom(period="2030", dates=("07/31/2030",)))
    monkeypatch.setattr(site, "account_picker", Mock(
        return_value=(page.locator("#box"), [MAIN, SAVINGS])))
    find = site._control_for

    def find_then_move(*args, **kwargs):
        found = find(*args, **kwargs)
        page.set_content(statement_dom(period="2031", dates=("07/31/2030",)))
        return found

    monkeypatch.setattr(site, "_control_for", find_then_move)
    fetch = Mock()
    monkeypatch.setattr(site, "_fetch_pdf", fetch)
    with pytest.raises(pressing.Stop):
        site.download_bill(page, tmp_path, "2030-07-31", tmp_path / "out.pdf",
                           title="Account Statement - July 31, 2030", account=MAIN)
    fetch.assert_not_called()
